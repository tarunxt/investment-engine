"""Continuously evaluate saved BFS queries without a browser or a strategy run."""
import ast
import asyncio
import json
import logging
import math
import os
from datetime import datetime, timedelta
from copy import deepcopy
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.domains.auth.models import User
from app.domains.zerodha.upstox_quote_guard import QuoteGuard, RELEASE, redis_client
from app.domains.zerodha.upstox_quotes import build_quote_request, configured_for, technical_instruments
from . import market, store, score_inputs, columns, display_worker
from .discovery import Discovery, INDEX_SIZES
from .cloud_score import finish_screen
from . import archive_calendar, closing_edition, closing_export, issuer_bulk, query_coverage
from .closing_inputs import ISSUER_FIELDS, SESSION_FIELDS, merge_issuer_cache, observation
from .issuer import issuer, IssuerRateLimited, IssuerRedirect
from .query import compile_query, evaluate, unresolved_fields
from .query_evidence import closing_quote, exchange_close, daily_closes, macd
from .review import candle_cutoff
from .worker import INDIA, owners

log = logging.getLogger(__name__)
LIVE = store.LIVE
LABEL_FIELDS = set(query_coverage.LABELS)


def listings(master):
    """Represent each ordinary company equity once, preferring the NSE listing."""
    result = {}
    for key in sorted(master, key=lambda k:(not k.startswith("NSE:"), k)):
        item = master[key]
        isin = item["isin"]
        if not isin.startswith("INE") or isin[7:9] != "01":
            continue
        if key.startswith("NSE:") and item["series"] != "EQ":
            continue
        if key.startswith(("NSE:", "BSE:")):
            result.setdefault(isin, key)
    return list(result.values())


async def quotes(client, guard, keys, stamp):
    result = {}
    deadline = asyncio.get_running_loop().time() + 35
    for start in range(0, len(keys), 200):
        if asyncio.get_running_loop().time() >= deadline:
            break
        batch = keys[start:start+200]
        if not await guard.admit():
            break
        try:
            async with asyncio.timeout(max(.01, deadline-asyncio.get_running_loop().time())):
                response = await client.send(build_quote_request(client, batch, os.environ["UPSTOX_ANALYTICS_TOKEN"]))
        except (httpx.HTTPError, TimeoutError):
            break  # Preserve earlier batches when a later request stalls.
        if response.status_code == 429:
            await guard.backoff(response.headers.get("Retry-After"))
            break
        response.raise_for_status()
        for q in response.json()["data"].values():
            token = q.get("instrument_token")
            if token not in batch or not q.get("last_trade_time"):
                continue
            traded = datetime.fromtimestamp(float(q["last_trade_time"])/1000, INDIA)
            price = q.get("last_price")
            now = datetime.now(INDIA)
            live_sample = 0 <= (now - stamp).total_seconds() < 300 and traded <= now
            if traded.date()!=stamp.date() or (traded > stamp and not live_sample) or not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0:
                continue
            values = {"price":price, "quote_observed_at":traded.isoformat()}
            volume=q.get("volume")
            if isinstance(volume,(int,float)) and math.isfinite(volume) and volume>=0:
                values["quote_volume"]=volume
            previous = (q.get("ohlc") or {}).get("close")
            if previous and previous>0:
                values["day_return"] = 100*(price/previous-1)
            result[token] = values
    return result


async def scan(client, cache, owner, settings, stamp, calendar, previous=None, *, background_display=False,
               screen_only=False, progress=None, edition=None):
    closing = closing_edition.at_close(stamp, calendar)
    if closing and not settings.get("closing_export"):
        shared = closing_edition.state_for(settings, stamp, edition)
        if screen_only:
            return shared
        master = await technical_instruments(client)
        instruments = {key: key[:3] + "_EQ|" + row["isin"] for key, row in master.items() if row.get("isin")}
        guard = QuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-cloud", [])
        scored = await finish_screen(client, cache, guard, instruments, settings, stamp, calendar,
                                     deepcopy(shared["original_results"]), previous or {}, cached_financials=True)
        scored.update(original_results=shared["original_results"], screen_status=shared["screen_status"])
        if shared["screen_status"] == "partial":
            scored["status"] = "partial"
        return scored
    async with asyncio.timeout(235):
        receipt = query_coverage.resumable_report(progress or previous, settings, stamp)
        report, instruments, guard = await query_matches(client, cache, owner, settings, stamp, calendar, receipt)
    options = {"screen_only": True} if screen_only else {}
    if closing:
        options["cached_financials"] = True
    state = await finish_screen(client, cache, guard, instruments, settings, stamp, calendar, report, previous or {}, **options)
    if closing:
        return state
    if not background_display:
        try:
            await columns.enrich(client, cache, guard, instruments, settings, stamp, calendar, report)
        except Exception:
            log.exception("Manual display column enrichment unavailable")
        return state
    report["column_names"] = settings.get("column_names", columns.DEFAULT)
    report["column_schema"] = 3
    report["history_day"] = max((day for day, close in calendar.items() if day < stamp.date().isoformat()
                                 or close and datetime.fromisoformat(close) <= stamp), default=stamp.date().isoformat())
    return state


async def query_context(client, cache, owner, *, closing_inputs=None):
    if closing_inputs:
        master = await closing_inputs.universe(lambda: technical_instruments(client))
    else:
        master = await technical_instruments(client)
    stocks = listings(master)
    if not stocks:
        raise ValueError("No verified equity listings available")
    instruments = {k:k[:3]+"_EQ|"+master[k]["isin"] for k in stocks}
    if benchmark := master.get(market.BENCH):
        instruments[market.BENCH] = "NSE_EQ|" + benchmark["isin"]
    guard = QuoteGuard(cache, os.getenv("UPSTOX_LTP_OWNER_USER_ID") or owner, "bottom-cloud", [])
    return master, stocks, instruments, guard


async def bulk_evidence(inputs, stamp, settings, calendar):
    if not inputs:
        return None, {}, False
    if inputs.replay:
        saved = inputs.replay.get("bulk", {})
        revision = saved.get("source_revision")
        if not revision or not saved.get("active") or os.getenv("BOTTOM_FISHING_ISSUER_BULK_ACTIVE") != "1":
            return None, {}, False
        pinned, payload = await issuer_bulk.read(inputs.sessions, stamp.date(), revision=revision)
        return pinned, payload, bool(pinned)
    revision, payload = await issuer_bulk.read(inputs.sessions, stamp.date())
    active = bool(revision) and await issuer_bulk.ready(
        inputs.sessions, stamp.date(), closing_edition.query_key(settings), payload["source"], calendar=calendar,
    )
    return revision, payload, active


async def query_matches(client, cache, owner, settings, stamp, calendar, prior=None, *,
                        closing_publication=False, closing_inputs=None):
    started = datetime.now(INDIA)
    rules = Discovery.model_validate(settings.get("discovery", {}))
    root = compile_query(settings["screen_query"])
    fields = {n.id[1:] for n in ast.walk(root) if isinstance(n,ast.Name)}
    context = {"closing_inputs": closing_inputs} if closing_inputs else {}
    master, stocks, instruments, guard = await query_context(client, cache, owner, **context)
    export = settings.get("closing_export")
    if (export and export["session"] == stamp.date().isoformat()
            and calendar.get(export["session"]) == stamp.isoformat() and closing_export.same_query(export, settings)):
        report = closing_export.reconcile(export, master, stocks, prior, rules)
        report.update(source="Cred-X cloud", at=datetime.now(INDIA).isoformat())
        return report, instruments, guard
    if closing_inputs and (prior or {}).get("manifest_revision") != closing_inputs.manifest_revision:
        prior = None
    replay = closing_inputs.replay if closing_inputs else {}
    bulk_revision, bulk, bulk_active = await bulk_evidence(closing_inputs, stamp, settings, calendar)
    shadow = (prior or {}).get("bulk_issuer_shadow", {})
    if bulk_revision and (bulk_revision != shadow.get("source_revision")
                          or shadow.get("parity_version") != issuer_bulk.PARITY_VERSION):
        prior = None
    if shadow.get("active") and not bulk_active:
        prior = None
    bulk_decisions = dict((prior or {}).get("bulk_issuer_decisions", {})) if bulk_revision else {}
    matches, pending, work, size = query_coverage.workset(set(stocks), master, prior or {}, retry_all=bool(closing_inputs))
    rejected = set((prior or {}).get("query_rejected", ()))
    # Rotate the initial market-wide pass as the five-minute cutoff moves.
    # Provider limits for quotes, issuer pages and daily history share this order.
    if work and not prior:
        offset = (int(stamp.timestamp()) // 300 * 41) % len(work)
        work = work[offset:] + work[:offset]
    previous_inputs = {key: pending.pop(key, {}) for key in work}
    eligible = []
    for key in work:
        record = previous_inputs[key]
        if key not in instruments or (record and record["isin"] != master[key]["isin"]):
            pending[key] = {**record, "missing": ["Listing identity"]}
        else:
            eligible.append(key)
    stocks = eligible
    quote_fields = {"price"} | (fields & {"day_return"})
    needs_quotes = [instruments[k] for k in stocks if not quote_fields <= previous_inputs[k].get("values", {}).keys()]
    at_close = calendar.get(stamp.date().isoformat()) == stamp.isoformat()
    prices = {}
    if at_close and needs_quotes:
        venues = sorted({k[:3] for k in needs_quotes})
        if closing_inputs:
            sources = [closing_inputs.venue(client, venue, {k: row["isin"] for k, row in master.items()
                                                            if k.startswith(venue + ":")})
                       for venue in venues]
        else:
            sources = [exchange_close(client, cache, venue, stamp.date().isoformat()) for venue in venues]
        for archived in await asyncio.gather(*sources):
            prices.update(archived)
    missing_quotes = [key for key in needs_quotes if key not in prices]
    if missing_quotes and not closing_inputs:
        try:
            prices.update(await quotes(client, guard, missing_quotes, stamp))
        except (httpx.HTTPError, TimeoutError):
            log.warning("Incomplete quotes for BFS cutoff %s", stamp)
    report = dict(at=datetime.now(INDIA).isoformat(), source="Cred-X cloud", rows=matches, universe_size=size,
                  unknown=0, complete=False)
    last_session = max(d for d in calendar if d<stamp.date().isoformat())
    technical = fields & {"macd", "previous_macd"}
    durable_history = {}
    if closing_inputs and technical and stocks:
        durable_history = await closing_inputs.history((instruments[k] for k in stocks), last_session)
    # Resolve decisions from saved market evidence before spending the issuer
    # request budget. Both the issuer queue and final evaluation use these values.
    market_values = {}
    for key in stocks:
        values = dict(previous_inputs[key].get("values", {}))
        if closing_inputs:
            # Pending decisions can outlive a new issuer filing. Rehydrate the
            # current coherent facts from their dated receipts on each pass.
            values = {field: value for field, value in values.items() if field not in ISSUER_FIELDS | SESSION_FIELDS}
        for field, value in prices.get(instruments[key], {}).items():
            values.setdefault(field, value)
        if technical - values.keys() and "price" in values and (history := durable_history.get(instruments[key])):
            values.update(macd(history, values["price"]))
        market_values[key] = values
    quarter = (stamp.replace(month=(stamp.month-1)//3*3+1,day=1)-timedelta(days=1)).strftime("%b %Y")
    facts_needed = settings.get("latest_results") or fields-{"price","day_return","macd","previous_macd"}
    facts_keys = ["bottom:cloud:issuer:"+master[k]["isin"] for k in stocks]
    # The current closing edition uses fundamentals observed at evaluation time,
    # separately from its frozen price candle. Historical editions still require
    # observations recorded by their cutoff; never backdate a newly fetched page.
    live_window = 0 <= (started - stamp).total_seconds() < 300
    closing_evidence = at_close and (closing_publication or started.date() == stamp.date())
    evidence_at = datetime.now(INDIA) if closing_evidence else stamp
    session_end = stamp.replace(hour=23, minute=59, second=59)
    verified_close = archive_calendar.official_close(stamp)
    if replay:
        evidence_at = min(datetime.fromisoformat(replay["issuer_as_of"]), session_end)
    elif closing_inputs:
        evidence_at = min(evidence_at, session_end)
    report["issuer_evidence_as_of"] = evidence_at.isoformat()
    def as_of(raw):
        if not raw:
            return {}
        try:
            obs = json.loads(raw)
            recorded = obs.get("_observed_at")
            if recorded and (datetime.fromisoformat(recorded) <= evidence_at or live_window):
                if closing_inputs and not verified_close <= datetime.fromisoformat(recorded) <= evidence_at:
                    return {field: value for field, value in obs.items() if field not in SESSION_FIELDS}
                return obs
            return obs if live_window and not recorded else {}
        except (TypeError, ValueError, AttributeError):
            return {}

    cached = await cache.mget(facts_keys) if facts_needed and stocks and not replay else [None]*len(stocks)
    # Ignore stale per-listing throttles and let corrupt cache entries recover.
    for index, raw in enumerate(cached):
        if raw:
            try:
                payload = json.loads(raw)
                if not isinstance(payload, dict) or payload.get("_issuer_error") == "HTTP 429":
                    cached[index] = None
            except (TypeError, ValueError):
                cached[index] = None
    durable = (await closing_inputs.issuers((master[k]["isin"] for k in stocks), evidence_at)
               if closing_inputs and facts_needed else {})

    def available_facts(k, raw):
        return merge_issuer_cache(durable.get(master[k]["isin"], {}), as_of(raw))

    required_facts = (fields & (ISSUER_FIELDS | SESSION_FIELDS)) | ({"quarter"} if settings.get("latest_results") else set())
    may_fetch_issuers = live_window or closing_evidence
    if closing_inputs:
        may_fetch_issuers = not replay and started.date() == stamp.date()
    # Cold data is filled in bounded batches; unresolved companies are counted.
    # Cache failures briefly so one missing issuer cannot starve later listings.
    warm = [(k,key,i) for i,(k,key,raw) in enumerate(zip(stocks,facts_keys,cached))
             if facts_needed and may_fetch_issuers
             and (not required_facts <= available_facts(k, raw).keys() if closing_inputs else raw is None)
             and evaluate(root, market_values[k]) is not False]
    def quote_missing(item):
        key = item[0]
        return not quote_fields <= market_values[key].keys()

    warm = sorted(warm, key=quote_missing)[:query_coverage.BATCH_SIZE]
    rate_limit = None
    issued = []
    retry_keys = [f"bottom:closing-issuer-attempt:v1:{key}:{stamp.date()}" for _, key, _ in warm]
    recent_attempts = await cache.mget(retry_keys) if closing_inputs and warm else [None] * len(warm)
    try:
        async with asyncio.timeout(45):
            for (listing, key, index), retry_key, recent in zip(warm, retry_keys, recent_attempts, strict=True):
                if recent:
                    continue
                try:
                    issuer_key = listing if listing.startswith("NSE:") else "BSE:" + master[listing]["exchange_token"]
                    published, score_facts = await issuer(client, cache, issuer_key, isin=master[listing]["isin"])
                except IssuerRateLimited as exc:
                    rate_limit = str(exc)
                    break
                except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                    if isinstance(exc, httpx.HTTPStatusError):
                        reason = f"HTTP {exc.response.status_code}"
                    else:
                        reason = str(exc) if isinstance(exc, IssuerRedirect) else type(exc).__name__
                    cached[index] = json.dumps({"_issuer_error": reason})
                    await cache.set(key, cached[index], ex=300)
                    if closing_inputs:
                        await cache.set(retry_key, "1", ex=900)
                    continue
                observed = {field: value for field, value in published.items() if field in LABEL_FIELDS and value is not None}
                if observed:
                    observed["_observed_at"] = (score_facts or {}).get("observed") or datetime.now(INDIA).isoformat()
                cached[index] = json.dumps(observed)
                await cache.set(key, cached[index], ex=86400 if observed else 1800)
                if closing_inputs:
                    await cache.set(retry_key, "1", ex=3600)
                    when = datetime.fromisoformat(observed["_observed_at"]) if observed else None
                    if when and (item := observation(
                        master[listing]["isin"], observed, when,
                        stamp.date() if verified_close <= when <= session_end else None,
                        (score_facts or {}).get("source") or "screener.in",
                    )):
                        issued.append(item)
    except TimeoutError:
        pass
    if issued:
        await closing_inputs.save_issuers(issued)
    if closing_evidence and not replay:
        latest_observation = datetime.now(INDIA)
        evidence_at = min(latest_observation, session_end) if closing_inputs else latest_observation
        report["issuer_evidence_as_of"] = evidence_at.isoformat()
    # Keep time for classifying and saving the remaining listings if a provider stalls.
    evidence_deadline = asyncio.get_running_loop().time() + 55
    # Read the two cache flags in one round trip per batch. Thousands of
    # sequential Redis calls used to consume the evidence deadline before the
    # later listings could use their already-cached daily closes.
    history_flags = {}
    if technical and not replay:
        needs_history = [key for key in stocks if technical - market_values[key].keys()
                         and instruments[key] not in durable_history]
        for start in range(0, len(needs_history), 250):
            batch = needs_history[start:start + 250]
            async with cache.pipeline(transaction=False) as pipe:
                for k in batch:
                    pipe.exists(f"bottom:query-closes:v1:{instruments[k]}:{last_session}")
                    pipe.exists(f"bottom:cloud:history-missing:{instruments[k]}:{last_session}")
                flags = await pipe.execute()
            history_flags.update(zip(batch, zip(flags[::2], flags[1::2])))
    # Spend scarce daily-history calls first where MACD can finish the query.
    prerequisites = (fields - technical) | {"price"} | ({"quarter"} if settings.get("latest_results") else set())
    def history_priority(item):
        key, _, raw = item
        available = market_values[key].keys() | available_facts(key, raw).keys()
        return not prerequisites <= available

    entries = list(zip(stocks, facts_keys, cached))
    if technical:
        entries.sort(key=history_priority)
    issuer_errors = {}
    archive_requests = 0
    history_requests = 0
    recovered_history = {}
    for k, _, raw in entries:
        values = market_values[k]
        matched = evaluate(root, values)
        if matched is not False and facts_needed:
            published = available_facts(k, raw)
            for field, value in published.items():
                values.setdefault(field, value)
            matched = evaluate(root,values)
        can_fetch = not replay and asyncio.get_running_loop().time() < evidence_deadline
        if (can_fetch and matched is None and at_close and archive_requests < 30 and
                (not values.get("price") or ("day_return" in fields and "day_return" not in values))):
            archive_requests += 1
            try:
                values.update(await closing_quote(client, cache, guard, instruments[k],
                                                  stamp.date().isoformat(), last_session))
            except (httpx.HTTPError, ValueError, KeyError):
                pass
            matched = evaluate(root, values)
        if matched is None and "price" in values and technical - values.keys():
            unavailable_key = f"bottom:cloud:history-missing:{instruments[k]}:{last_session}"
            cached_history, recently_missing = history_flags.get(k, (False, True))
            if history := durable_history.get(instruments[k]):
                values.update(macd(history, values["price"]))
            elif can_fetch and not recently_missing and (cached_history or history_requests < 30):
                history_requests += int(not cached_history)
                try:
                    history = await daily_closes(client,cache,guard,instruments[k],stamp,last_session,calendar)
                    values.update(macd(history, values["price"]))
                    if history and closing_inputs:
                        recovered_history[instruments[k]] = history
                    if not history:
                        await cache.set(unavailable_key,"1",ex=900)
                except (httpx.HTTPError, KeyError, ValueError):
                    await cache.set(unavailable_key,"1",ex=900)
            matched = evaluate(root,values)
        if settings.get("latest_results") and matched is not False and values.get("quarter")!=quarter:
            matched = False if values.get("quarter") else None
        if bulk_revision and required_facts:
            candidate_facts = bulk["rows"].get(master[k]["isin"], {})
            independent_values = {field: value for field, value in values.items() if field not in required_facts}
            candidate_values = {**independent_values, **candidate_facts}
            candidate = evaluate(root, candidate_values)
            if settings.get("latest_results") and candidate is not False and candidate_values.get("quarter") != quarter:
                candidate = False if candidate_values.get("quarter") else None
            independent = evaluate(root, independent_values) if matched is False and candidate is False else None
            bulk_decisions[k] = issuer_bulk.comparable(
                matched, candidate, required_facts, values, candidate_facts, independent_decision=independent,
            )
            if bulk_active and matched is None and candidate is not None and required_facts <= candidate_facts.keys():
                values, matched = candidate_values, candidate
        if matched is None:
            reason = json.loads(raw).get("_issuer_error") if raw else None
            missing_fields = unresolved_fields(root, values) if closing_inputs else fields
            if settings.get("latest_results") and not values.get("quarter"):
                missing_fields.add("quarter")
            reason = reason if missing_fields & required_facts else None
            if reason:
                issuer_errors[reason] = issuer_errors.get(reason, 0) + 1
            cause = reason or ("issuer_rate_limit" if rate_limit and missing_fields & required_facts
                               else "required_evidence_missing")
            pending[k] = {
                "isin": master[k]["isin"],
                "missing": query_coverage.missing_inputs(missing_fields, values, settings.get("latest_results")),
                **({"reason": cause} if closing_inputs else {}),
                "values": {field: values[field] for field in (fields | {"quarter", "price", "quote_volume", "quote_observed_at"})
                           if values.get(field) is not None},
            }
        if matched is True:
            report["rows"].append(dict(symbol=k.split(":",1)[1], exchange=k[:3], name=master[k]["name"] or k,
                                       isin=master[k]["isin"], listed_on=master[k].get("listed_on"), exchange_token=master[k].get("exchange_token"),
                                       session_volume=values.get("quote_volume"),
                                       columns={label:values[field] for field,label in (("price","Current price"),("day_return","Return over 1day"),("cap","Market Capitalization"),("roce","Return on capital employed"),("macd","MACD"),("previous_macd","MACD Previous Day")) if values.get(field) is not None},
                                       **({"universe":rules.check("universe",**{f"nifty_{n}_member":0 for n in INDEX_SIZES},nse_equity=0,isin_match=1)} if k.startswith("BSE:") else {})))
        if closing_inputs and matched is False:
            rejected.add(k)
    if prior and "pending_inputs" not in prior and prior.get("unknown"):
        report["rebuilt_from_legacy_unknown"] = prior["unknown"]
    if work and (prior or closing_inputs):
        report["last_examined"] = work[min(query_coverage.BATCH_SIZE, len(work)) - 1] if closing_inputs else work[-1]
    if issuer_errors:
        report["error"] = "Issuer lookups unavailable in this pass: " + ", ".join(
            f"{reason} ({count})" for reason, count in sorted(issuer_errors.items()))
    if recovered_history:
        await closing_inputs.save_histories(recovered_history, last_session)
    query_coverage.summarize(report, pending)
    if closing_inputs:
        report["manifest_revision"] = closing_inputs.manifest_revision
        report["market_revisions"] = {**(prior or {}).get("market_revisions", {}), **closing_inputs.market_revisions}
        query_coverage.audit(report, rejected)
    if bulk_revision and required_facts:
        report["bulk_issuer_decisions"] = bulk_decisions
        report["bulk_issuer_shadow"] = {
            **issuer_bulk.shadow_summary(bulk_decisions, size, bulk_revision),
            "source": bulk["source"], "active": bulk_active,
        }
    if rate_limit and not report["complete"]:
        report["error"] = " ".join(filter(None, (rate_limit, report.get("error"))))
    return report, instruments, guard


async def refresh(sessions,owner):
    from .store import latest
    async with sessions() as db:
        username = await db.scalar(select(User.username).where(User.id==owner))
        if not configured_for(owner,username):
            return
        version,settings = await store.read_settings(db, owner)
        previous_id, previous = await latest(db,owner,LIVE,{})
        column_version, display_names = await latest(db,owner,columns.PREF,columns.DEFAULT)
        inputs = await score_inputs.plan(db, owner, settings)
        fingerprint = inputs["fingerprint"] if inputs else ""
    now = datetime.now(INDIA)
    async with redis_client() as cache, httpx.AsyncClient(timeout=8,follow_redirects=False) as client:
        stamp, calendar = candle_cutoff(now, await market.calendar(client, cache, now, sessions=sessions))
        slot = f"bottom:cloud:scored:v4:{owner}:{version}:{fingerprint}:{stamp.isoformat()}"
        lease = f"bottom:cloud:lock:{owner}"
        token = uuid4().hex
        saved = previous.get("state", {})
        final_candle = closing_edition.at_close(stamp, calendar)
        async with sessions() as db:
            export_id, export = await store.closing_input(db, owner, settings, stamp, calendar)
        if export_id:
            slot += f":export:{export_id}"
        if final_candle and not export:
            return
        if (previous.get("closing_export_id", 0) == export_id and previous.get("version") == version
                and previous.get("input_fingerprint", "") == fingerprint
                and saved.get("market_as_of") == stamp.isoformat()):
            if final_candle and previous.get("final_candle_attempt"):
                return
            if saved.get("score_status") and saved.get("status") == "completed":
                return
        if await cache.exists(slot) or not await cache.set(lease,token,nx=True,ex=390):
            return
        state = dict(screen_query=dict(text=settings["screen_query"],latest_results=settings.get("latest_results",False)),
                     market_as_of=stamp.isoformat())
        try:
            try:
                screen_settings = {**settings, "score_inputs": inputs, "column_names": display_names, "closing_export": export}
                async with sessions() as db:
                    progress = await store.screen_progress(db, owner, screen_settings, stamp)
                state = await scan(client, cache, owner, screen_settings,
                                   stamp, calendar, previous.get("state") if previous.get("version") == version else None,
                                   background_display=True, progress=progress)
            except Exception as exc:
                log.exception("Cloud BFS scan failed")
                state.update(status="failed",error=f"Cloud refresh failed ({type(exc).__name__}).")
                same_receipt = previous.get("version") == version and saved.get("market_as_of") == stamp.isoformat()
                prior = saved.get("original_results", {}) if same_receipt else {}
                state["rows"] = []
                score_inputs.record_inputs(state, {**settings, "score_inputs": inputs}, score_inputs.listing_keys(prior),
                                           failure="Missing market evidence after a failed refresh")
            async with sessions() as db:
                await store.lock(db,owner)
                current,_ = await store.read_settings(db, owner)
                if current != version:
                    return
                latest_inputs = await score_inputs.plan(db, owner, settings)
                if (latest_inputs["fingerprint"] if latest_inputs else "") != fingerprint:
                    return
                latest_id, _ = await latest(db,owner,LIVE,{})
                current_export_id, _ = await store.closing_input(db, owner, settings, stamp, calendar)
                if latest_id != previous_id or current_export_id != export_id:
                    return
                output = dict(mode="Cloud screen",version=version,input_fingerprint=fingerprint,settings=settings,state=state,
                              column_version=column_version, closing_export_id=export_id,
                              final_candle_attempt=final_candle,
                              finished_at=datetime.now(INDIA).isoformat())
                store.append(db,owner,LIVE,output)
                await db.commit()
            await cache.set(slot,"1",ex=3*86400 if state["status"]=="completed" else 300)
        finally:
            await cache.eval(RELEASE,1,lease,token)


async def serve(sessions):
    from . import preparation

    await asyncio.gather(scan_loop(sessions), display_worker.serve(sessions), closing_edition.serve(sessions),
                         preparation.serve(sessions))


async def scan_loop(sessions):
    while True:
        try:
            if os.getenv("UPSTOX_ANALYTICS_TOKEN"):
                for owner in await owners(sessions):
                    await refresh(sessions,owner)
        except Exception:
            log.exception("Cloud BFS refresh unavailable")
        await asyncio.sleep(20)

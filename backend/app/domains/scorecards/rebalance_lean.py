"""One bounded Flash thesis pass over a frozen Rebalance assignment."""
from contextlib import closing
from dataclasses import replace
import json
from time import monotonic

from app.domains.ai_providers.base import AIProviderResponse
from app.domains.api_usage.recorder import provider_usage_phase
from app.domains.jobs.execution_claim import LostExecutionOwner
from app.domains.runs.spend_guard import SpendLimitError

from . import rebalance_output as output
from .rebalance_prompt_input import lean_evidence_packet
from .rebalance_rules import assess
from .rebalance_thesis_cache import ThesisCache, cache_key


LEAN_ROUTE = "lean-v1"
FLASH_MODEL = "deepseek-v4-flash"
CHALLENGER_MODEL = "deepseek-v4-pro"
DEFAULT_REQUEST_LIMIT = 12
MAX_REQUEST_LIMIT = 20
MAX_PAGE_LISTINGS = 12
MAX_PAGE_EVIDENCE_BYTES = 36_000
DISPATCH_SECONDS = 210


def _decision_sensitive(listing, packet, as_of, ref, currency):
    actions = {
        assess(packet, as_of, thesis={"score": score, "ref": ref, "why": "Decision boundary probe"},
               listing=listing, currency=currency)["action"]
        for score in (-3, 3)
    }
    return len(actions) > 1


def _horizon(batch, portfolio):
    horizon = batch.get("rebalance_horizon_weeks", portfolio.get("research_horizon_weeks"))
    if horizon is None:
        return list(output.SWING_HORIZON)
    if not isinstance(horizon, (list, tuple)) or len(horizon) != 2:
        raise ValueError("Invalid frozen Rebalance horizon")
    low, high = horizon
    if (type(low) not in (int, float) or not 0 <= low <= 520
            or high is not None and (type(high) not in (int, float) or not low <= high <= 520)):
        raise ValueError("Invalid frozen Rebalance horizon")
    return [low, high]


def _pages(listings, sizes):
    page, bytes_used = [], 0
    for listing in listings:
        size = sizes[listing]
        if page and (len(page) >= MAX_PAGE_LISTINGS or bytes_used + size > MAX_PAGE_EVIDENCE_BYTES):
            yield page
            page, bytes_used = [], 0
        page.append(listing)
        bytes_used += size
    if page:
        yield page


def _read_cached(cache, keys, packets):
    hits = {}
    for listing, value in cache.read(keys).items():
        thesis = output.field_value("cruxx", {"factors": {"cruxx": value}}, packets[listing])
        if (thesis and len(thesis["why"].split()) <= 20
                and packets[listing]["refs"][thesis["ref"]].get("kind") in {"results", "exchange_notice"}):
            hits[listing] = thesis
    return hits


def execute(provider, model, envelope, batch, save, previous, *, market, cache_factory=None):
    listings = envelope["listings"]
    if model != FLASH_MODEL or batch.get("repair_fields"):
        raise ValueError("Lean Rebalance requires the frozen Flash thesis protocol")
    request_limit = batch.get("rebalance_request_limit", DEFAULT_REQUEST_LIMIT)
    if type(request_limit) is not int or not 0 <= request_limit <= MAX_REQUEST_LIMIT:
        raise ValueError("Invalid frozen Rebalance request limit")
    challenger = batch.get("rebalance_challenger_model")
    if challenger not in (None, CHALLENGER_MODEL):
        raise ValueError("Invalid frozen Rebalance challenger")
    profile = batch.get("rebalance_profile") or "default"
    if not isinstance(profile, str) or len(profile) > 128:
        raise ValueError("Invalid frozen Rebalance profile")
    as_of = envelope["as_of"]
    portfolio = envelope.get("portfolio") or {}
    currency = portfolio.get("currency")
    horizon = _horizon(batch, portfolio)
    evidence = {key: lean_evidence_packet(packet) for key, packet in listings.items()}
    sizes = {key: len(json.dumps(value, ensure_ascii=False).encode()) for key, value in evidence.items()}
    eligible = [key for key in sorted(listings) if evidence[key]["allowed"]["cruxx"]]
    sizes_ok = [key for key in eligible if sizes[key] <= MAX_PAGE_EVIDENCE_BYTES]
    aliases = {key: f"L{index}" for index, key in enumerate(sorted(listings), 1)}
    prior_routing = previous.get("routing", {})
    if previous and prior_routing.get("mode") != LEAN_ROUTE:
        raise ValueError("Cannot resume a checkpoint under a different Rebalance route")
    rows = output.parse_page("", listings, thesis_only=True)[0]
    rows.update(previous.get("rows", {}))
    first_rows = dict(previous.get("first_rows", {}))
    receipts = list(previous.get("calls", []))
    attempted = {key for receipt in receipts if receipt.get("phase") == "initial" for key in receipt["listings"]}
    repair_rows = {key for receipt in receipts if receipt.get("phase") == "repair" for key in receipt["listings"]}
    cache_hits = set(prior_routing.get("cached_listings", []))
    last = AIProviderResponse("", 0, 0, 0, "deepseek", model)
    unconfirmed = prior_routing.get("unconfirmed_request")
    stop = "provider_outcome_unconfirmed" if prior_routing.get("stopped_reason") == "provider_outcome_unconfirmed" else None
    deadline = monotonic() + DISPATCH_SECONDS

    def snapshot():
        return {
            "version": 2, "rows": rows, "first_rows": first_rows, "calls": receipts,
            "missing": {key: ["cruxx"] for key in eligible if rows[key]["cruxx"] is None},
            "routing": {
                "mode": LEAN_ROUTE, "request_limit": request_limit, "paid_requests": len(receipts),
                "cache_hits": len(cache_hits), "cached_listings": sorted(cache_hits),
                "repair_rows": len(repair_rows), "challenger_model": challenger, "stopped_reason": stop,
                "eligible_listings": len(eligible),
                "unattempted": sum(key not in attempted and rows[key]["cruxx"] is None for key in eligible),
                "oversize_rows": len(eligible) - len(sizes_ok),
                "unconfirmed_request": unconfirmed,
            },
        }

    def can_dispatch():
        nonlocal stop
        if stop is not None:
            return False
        if len(receipts) >= request_limit:
            stop = "request_limit"
        elif monotonic() >= deadline:
            stop = "dispatch_deadline"
        return stop is None

    def generate(page, *, retry=False):
        nonlocal last, stop, unconfirmed
        local = {aliases[key]: key for key in page}
        model_packet = {
            "as_of": as_of,
            "context": {"research_horizon_weeks": horizon},
            "listings": {alias: evidence[key] for alias, key in local.items()},
        }
        requested = {alias: ["cruxx"] for alias in local} if retry else None
        target = challenger if retry and challenger else model
        started = monotonic()
        try:
            with provider_usage_phase("row_repair" if retry else "initial_generation"):
                last = provider.generate(
                    model=target,
                    prompt=output.instructions(batch["rebalance_v2"], model_packet, requested,
                                               market=market, thesis_only=True),
                )
        except SpendLimitError:
            stop = "workflow_budget"
            return {}
        except LostExecutionOwner:
            raise
        except Exception:
            stop = "provider_outcome_unconfirmed"
            unconfirmed = {"phase": "repair" if retry else "initial", "listings": page, "model": target}
            save(snapshot())
            raise
        seconds = round(monotonic() - started, 3)
        accepted, parsed, validation = output.parse_page(
            last.content, {alias: evidence[key] for alias, key in local.items()}, thesis_only=True,
        )
        patches = {}
        for alias, key in local.items():
            thesis = accepted[alias]["cruxx"]
            if thesis is not None:
                rows[key] = {**rows[key], "cruxx": thesis}
                patches[key] = thesis
            if not retry:
                first_rows[key] = dict(rows[key])
        (repair_rows if retry else attempted).update(page)
        receipts.append({
            "seconds": seconds, "phase": "repair" if retry else "initial", "listings": page,
            "parsed_listings": [local[key] for key in parsed],
            "requested": {key: ["cruxx"] for key in page} if retry else None,
            "validation": {**validation, **{
                field: {local[key]: reason for key, reason in validation.get(field, {}).items()}
                for field in ("records", "fields")
            }},
            "hash": output.digest_text(last.content or ""), "provider": last.provider,
            "model": target, "provider_model": getattr(last, "provider_model", None),
            "finish_reason": getattr(last, "finish_reason", None), "request_id": getattr(last, "request_id", None),
            "tokens_in": last.tokens_in, "tokens_out": last.tokens_out, "cost": last.cost,
            **{field: getattr(last, field, None) for field in (
                "cache_hit_tokens", "cache_miss_tokens", "reasoning_tokens", "billing_source",
            )},
        })
        save(snapshot())
        return patches

    # Preserve the full assigned universe before the first call so a failed or
    # ambiguous provider attempt cannot erase the deterministic candidate.
    save(snapshot())
    with closing((cache_factory or ThesisCache)()) as cache:
        keys = {key: cache_key(market=market, listing=key, as_of=as_of, profile=profile, horizon=horizon,
                               model=model, packet=listings[key], evidence=evidence[key])
                for key in eligible if rows[key]["cruxx"] is None}
        for key, thesis in _read_cached(cache, keys, listings).items():
            rows[key] = {**rows[key], "cruxx": thesis}
            first_rows[key] = dict(rows[key])
            cache_hits.add(key)
        if cache_hits:
            save(snapshot())
        fresh = [key for key in sizes_ok if key not in attempted and rows[key]["cruxx"] is None]
        for page in _pages(fresh, sizes):
            if not can_dispatch():
                break
            cache.write({keys[key]: thesis for key, thesis in generate(page).items()})
        if not repair_rows:
            # Only a missing thesis that can move an action across its fixed
            # decision boundary qualifies, and at most one additional page runs.
            pending = [key for key in sizes_ok if key in attempted and rows[key]["cruxx"] is None and
                       _decision_sensitive(key, listings[key], as_of, evidence[key]["allowed"]["cruxx"][0], currency)]
            page = next(_pages(pending, sizes), [])
            if page and can_dispatch():
                patches = generate(page, retry=True)
                if challenger is None:
                    cache.write({keys[key]: thesis for key, thesis in patches.items()})
    checkpoint = snapshot()
    save(checkpoint)
    return replace(last, content=output.render(rows, listings, model),
                   tokens_in=sum(row["tokens_in"] for row in receipts), tokens_out=sum(row["tokens_out"] for row in receipts),
                   cost=round(sum(row["cost"] for row in receipts), 6)), checkpoint

"""Paired forward evaluation on frozen Stage 2 dates. A missing label is never a loss or a win."""
import asyncio
import calendar
import random
from collections import Counter, defaultdict
from bisect import bisect_left
from datetime import date, datetime, time, timedelta, timezone
from math import isclose, isfinite, sqrt
from statistics import mean, median
from sqlalchemy import String, cast, select

from . import storage, technical_outcome_evidence as evidence
from .technical_outcome_models import TechnicalOutcomeBatch
from .storage import Stage
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow

NAMES=("candidate","legacy","momentum")


def mapping(value):
    return value if isinstance(value, dict) else {}


def number(value):
    try:
        return value if type(value) in (int, float) and isfinite(value) else None
    except OverflowError:
        return None


def valid_day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def ranks(values):
    order=sorted(range(len(values)),key=values.__getitem__)
    out=[0.]*len(values)
    left=0
    while left<len(order):
        right=left+1
        while right<len(order) and values[order[right]]==values[order[left]]:
            right+=1
        for i in order[left:right]:
            out[i]=(left+right-1)/2
        left=right
    return out


def correlation(x,y):
    a,b=ranks(x),ranks(y)
    center=(len(a)-1)/2
    den=sqrt(sum((v-center)**2 for v in a)*sum((v-center)**2 for v in b))
    return sum((v-center)*(w-center) for v,w in zip(a,b))/den if den else None


def interval(values, length):
    if len(values)<2*length:
        return None
    rng=random.Random(205003)
    sample=[]
    for _ in range(1000):
        draw=[]
        while len(draw)<len(values):
            i=rng.randrange(len(values)-length+1)
            draw.extend(values[i:i+length])
        sample.append(mean(draw[:len(values)]))
    sample.sort()
    return [sample[24],sample[974]]


def balanced(calls):
    positive=[p for p,y in calls if y]
    negative=[not p for p,y in calls if not y]
    return (mean(positive)+mean(negative))/2 if positive and negative else None


def report(cohorts, *, sensitivities=False):
    expected=scored=legacy_scored=labeled=0
    daily=[]
    momentum_daily=[]
    variant_ics=defaultdict(list)
    by_band=defaultdict(list)
    paired_calls={name:[] for name in ("candidate","legacy")}
    slices=defaultdict(list)
    directional=correct=unknown_calls=0
    for day,rows in sorted(cohorts.items()):
        unique={}
        for r in rows:
            expected+=1
            scored+=r["candidate"] is not None
            legacy_scored+=r["legacy"] is not None
            gain=r["outcome"]
            labeled+=gain is not None
            v=r["candidate"]
            if v is not None and (v>55 or v<45):
                directional+=1
                if gain is None:
                    unknown_calls+=1
                else:
                    correct+=(v>55)==(gain>0)
            if v is not None and gain is not None:
                by_band[r["direction"]].append(gain)
                for key in ("coverage","venue","regime","liquidity","corporate_actions","provider","volatility"):
                    slices[(key,r.get(key,"Unknown"))].append(gain)
            issuer=r.get("issuer")
            if issuer:
                old=unique.get(issuer)
                if not old or (-(r.get("turnover") or 0),r["listing"])<(-(old.get("turnover") or 0),old["listing"]):
                    unique[issuer]=r
        common=[r for r in unique.values() if r["outcome"] is not None and all(r[n] is not None for n in NAMES)]
        candidate_momentum = [r for r in unique.values() if r["outcome"] is not None
                              and r["candidate"] is not None and r["momentum"] is not None]
        if len(candidate_momentum) >= 5:
            labels = [r["outcome"] for r in candidate_momentum]
            pair = [correlation([r[name] for r in candidate_momentum], labels) for name in ("candidate", "momentum")]
            if None not in pair:
                momentum_daily.append(pair)
        if len(common)<5:
            continue
        gains=[r["outcome"] for r in common]
        ic={n:correlation([r[n] for r in common],gains) for n in NAMES}
        if sensitivities:
            for variant in sorted({v for r in common for v in r.get("sensitivities",{})}):
                sample=[r for r in common if r.get("sensitivities",{}).get(variant) is not None]
                if len(sample)<5:
                    continue
                outcomes=[r["outcome"] for r in sample]
                base=correlation([r["candidate"] for r in sample],outcomes)
                alt=correlation([r["sensitivities"][variant] for r in sample],outcomes)
                if base is not None and alt is not None:
                    variant_ics[variant].append(alt-base)
        if all(v is not None for v in ic.values()):
            daily.append({"date":day,**ic})
        for r in common:
            if all(r[n]<45 or r[n]>55 for n in paired_calls):
                for n in paired_calls:
                    paired_calls[n].append((r[n]>55,r["outcome"]>0))
    intervals={n:{str(b):interval([v["candidate"]-v[n] for v in daily],b) for b in (20,40)} for n in NAMES[1:]}
    accuracy={n:balanced(v) for n,v in paired_calls.items()}
    pair_report = {"qualifying_dates": len(momentum_daily),
                   "candidate_mean_rank_ic": mean(pair[0] for pair in momentum_daily) if momentum_daily else None,
                   "momentum_mean_rank_ic": mean(pair[1] for pair in momentum_daily) if momentum_daily else None}
    return {"expected":expected,"scored":scored,"legacy_scored":legacy_scored,"labeled":labeled,"unknown_outcomes":expected-labeled,
            "dates":len(cohorts),"qualifying_dates":len(daily),"omitted_dates":len(cohorts)-len(daily),
            "mean_rank_ic":{n:mean(v[n] for v in daily) if daily else None for n in NAMES},
            "candidate_vs_momentum": pair_report,
            "paired_lift_95":intervals,"balanced_accuracy":accuracy,"common_directional_calls":len(paired_calls["legacy"]),
            "always_up_balanced_accuracy":.5 if accuracy["legacy"] is not None else None,
            "directional_calls":directional,"hit_rate_bounds":[correct/directional,(correct+unknown_calls)/directional] if directional else None,
            "sensitivity_rank_ic_change":{k:{"paired_dates":len(v),"mean_change":mean(v)} for k,v in variant_ics.items()},
            "bands":{k:{"n":len(g),"up_rate":mean(v>0 for v in g),"median_return":median(g)} for k,g in by_band.items()},
            "slices":[{"by":k,"value":v,"n":len(g),"up_rate":mean(x>0 for x in g),"median_return":median(g)} for (k,v),g in slices.items()]}


def add_months(day, months):
    m=day.month-1+months
    y=day.year+m//12
    return date(y,m%12+1,min(day.day,calendar.monthrange(y,m%12+1)[1]))


def calibration(earlier, later):
    """Train monotonic pooled proportions on the validation block, then score the sealed test once."""
    def observations(block):
        data=[]
        for day,items in block.items():
            seen=set()
            for r in sorted(items,key=lambda r:(-(r.get("turnover") or 0),r["listing"])):
                issuer=r.get("issuer")
                if issuer and issuer not in seen:
                    seen.add(issuer)
                    if r["candidate"] is not None and r["outcome"] is not None:
                        data.append((day,r["candidate"],int(r["outcome"]>0)))
        return data
    train,test=observations(earlier),observations(later)
    result={"status":"Insufficient matured observations","training_rows":len(train),"test_rows":len(test),"bins":[]}
    if any(len({day for day,_,_ in block})<30 or len({y for _,_,y in block})<2 for block in (train,test)):
        return result
    groups=defaultdict(list)
    for _,score,y in train:
        groups[score].append(y)
    pools=[]
    for score,ys in sorted(groups.items()):
        pools.append((score,sum(ys),len(ys)))
        while len(pools)>1 and pools[-2][1]/pools[-2][2]>pools[-1][1]/pools[-1][2]:
            end,w,n=pools.pop()
            _,previous_w,previous_n=pools.pop()
            pools.append((end,w+previous_w,n+previous_n))
    ends=[v[0] for v in pools]
    prior=mean(y for _,_,y in train)
    errors=[]
    bins=defaultdict(list)
    for _,score,y in test:
        _,w,n=pools[min(bisect_left(ends,score),len(pools)-1)]
        probability=w/n
        errors.append((probability-y)**2)
        bins[min(9,int(probability*10))].append((probability,y))
    for bucket,items in sorted(bins.items()):
        n=len(items)
        observed=mean(y for _,y in items)
        z=1.96
        center=(observed+z*z/(2*n))/(1+z*z/n)
        radius=z*sqrt(observed*(1-observed)/n+z*z/(4*n*n))/(1+z*z/n)
        result["bins"].append({"decile":bucket,"n":n,"predicted":mean(p for p,_ in items),"observed":observed,
                               "wilson_95":[max(0.,center-radius),min(1.,center+radius)]})
    return {**result,"status":"Held-out evaluation","brier":mean(errors),"historical_up_rate":prior,
            "baseline_brier":mean((prior-y)**2 for _,_,y in test)}


def assessment(cohorts, as_of):
    # Fix the time blocks before outcomes mature. A rolling last-six-month "test" peeks on every run.
    first=date.fromisoformat(min(cohorts)) if cohorts else as_of
    validation_start=add_months(first,24)
    holdout=add_months(first,30)
    end=add_months(first,36)
    def block(start,stop):
        return {d:[r if r.get("label_end") and r["label_end"]<stop.isoformat() else {**r,"outcome":None}
                   for r in rows] for d,rows in cohorts.items() if start.isoformat()<=d<stop.isoformat()}
    development=block(first,validation_start)
    validation=block(validation_start,holdout)
    val=report(validation,sensitivities=True)
    # Reveal the reserved test only after its last twenty-session label can mature.
    mature=as_of>=end+timedelta(days=40)
    held=block(holdout,end) if mature else {}
    test=report(held)
    bounds=test["paired_lift_95"]
    acc=test["balanced_accuracy"]
    passed=(mature and test["qualifying_dates"]>=30 and test["scored"]>=test["legacy_scored"]
            and all(v and v[0]>0 for d in bounds.values() for v in d.values())
            and acc["legacy"] is not None and acc["candidate"] is not None and acc["candidate"]>=acc["legacy"])
    return {"version":3,"status":"Validated" if passed else "Unproven","promoted":bool(passed),
            "validation_start":str(validation_start),"holdout_start":str(holdout),"holdout_end_exclusive":str(end),
            "monitoring":report({d:rows for d,rows in cohorts.items() if d<holdout.isoformat()}),
            "development_sensitivities":report(development,sensitivities=True)["sensitivity_rank_ic_change"],
            "calibration":calibration(validation,held),"validation":val,"holdout":test,"holdout_open":mature}


def execution_review(cohorts, observations):
    """Long-only realised round trips with dated per-share costs and unadjusted fill prices."""
    remaining={(d,r["listing"]):r for d,rows in cohorts.items() for r in rows if r["candidate"] is not None and r["candidate"]>55}
    statuses=defaultdict(int)
    gains=[]
    slips=[]
    for o in observations:
        row=remaining.pop((o.decision.isoformat(),o.listing),None)
        if row is None:
            statuses["unmatched"]+=1
            continue
        if o.status!="filled":
            statuses[o.status]+=1
            continue
        # A recorded fill confirms execution. Require the prescribed dates and comparable share units.
        if not o.entry_session or not o.exit_session or o.entry_session.isoformat()!=row["entry_session"] or o.exit_session.isoformat()!=row["label_end"] or not row["share_multiplier"]:
            statuses["unverified"]+=1
            continue
        if any(v is None for v in (o.entry_fill,o.exit_fill,o.entry_reference,o.exit_reference,o.entry_fees_per_share,o.exit_fees_per_share)):
            statuses["unverified"]+=1
            continue
        ratio=row["share_multiplier"]
        gains.append((o.exit_fill-o.exit_fees_per_share)*ratio/(o.entry_fill+o.entry_fees_per_share)-1)
        slips.append(((o.entry_fill-o.entry_reference)+(o.exit_reference-o.exit_fill)*ratio)/o.entry_reference)
        statuses["filled"]+=1
    return {"eligible_long_signals":len(remaining)+sum(v for k,v in statuses.items() if k!="unmatched"),
            **{k:statuses[k] for k in ("filled","skipped","unfilled","unverified","unmatched")},
            "without_execution_record":len(remaining),"mean_net_return":mean(gains) if gains else None,
            "mean_slippage_fraction_of_entry":mean(slips) if slips else None}


def us_assessment(cohorts, vintage_coverage):
    """Report observed US quality independently of the India promotion protocol."""
    monitoring = report(cohorts, sensitivities=True)
    return {
        "version": 3, "portfolio": "indmoney_us", "status": "Monitoring", "promoted": False,
        "monitoring": monitoring, "vintage_coverage": dict(vintage_coverage),
        "validation_start": None, "holdout_start": None, "holdout_end_exclusive": None,
        "holdout_open": False, "holdout": report({}), "validation": report({}),
        "development_sensitivities": monitoring["sensitivity_rank_ic_change"],
        "calibration": calibration({}, {}),
    }


def observed_close(ledger, day, *, us):
    source = mapping(mapping(ledger.get("sources")).get("stock"))
    bar = mapping(source.get("last_bar"))
    close = number(bar.get("close"))
    timestamp = bar.get("as_of")
    instrument = source.get("instrument")
    if (
        not isinstance(timestamp, str) or timestamp[:10] != day
        or close is None or close <= 0
        or not evidence.positive(bar.get("volume")) or not isinstance(instrument, str) or not instrument
        or any(issue in str(ledger.get("reason") or "").lower() for issue in ("identity changed", "price basis unresolved"))
    ):
        return None
    if us:
        if not (
            isinstance(instrument, str) and instrument.startswith("us:")
            and bar.get("basis") in {"provider-split-adjusted", "nasdaq-continuous"}
        ):
            return None
    elif not source.get("action_url"):
        return None
    return close, source


def forward_outcome(day, ahead, cutoff, prices, *, us):
    if len(ahead) < 20 or ahead[19] > cutoff or day not in prices or ahead[19] not in prices:
        return None, None
    entry, meta, _ = prices[day]
    close, endmeta, exit_schedule = prices[ahead[19]]
    if day not in exit_schedule or meta["instrument"] != endmeta["instrument"]:
        return None, None
    start_index = exit_schedule.index(day)
    if exit_schedule[start_index + 1:start_index + 21] != ahead[:20]:
        return None, None
    if us:
        # The exit snapshot must corroborate the original decision close on its own basis.
        # A split, ticker reuse, stale snapshot or adjusted-history restatement cannot signal a loss.
        anchor = number(mapping(endmeta.get("validation_closes")).get(day))
        if anchor is None or not isclose(anchor, entry, rel_tol=1e-8, abs_tol=1e-6):
            return None, None
        return close / entry - 1, None
    multiplier = fill_multiplier = 1.
    actions = endmeta.get("actions") or ()
    if not isinstance(actions, (list, tuple)):
        return None, None
    for action in actions:
        effective = mapping(action).get("date")
        if not valid_day(effective):
            return None, None
        if day < effective <= ahead[19]:
            factor = number(action.get("multiplier"))
            if factor is None or factor <= 0:
                return None, None
            multiplier *= factor
            if effective > ahead[0]:
                fill_multiplier *= factor
    outcome = number(close * multiplier / entry - 1)
    return outcome, number(fill_multiplier)


def after_cost(cohorts, *, k=10, cost_bps_per_side=25):
    """Evaluate picks frozen before outcomes, requiring every pick on an included date."""
    cost = cost_bps_per_side / 10_000
    output = {"k": k, "cost_bps_per_side": cost_bps_per_side}
    for name in NAMES:
        selected = observed = 0
        daily = []
        for rows in cohorts.values():
            orders = sorted((r for r in rows if r.get("issuer") and r.get(name) is not None),
                            key=lambda r: (-r[name], -(r.get("turnover") or 0), r["listing"]))
            picks = {}
            for row in orders:
                picks.setdefault(row["issuer"], row)
                if len(picks) == k:
                    break
            returns = [r["next_open_return"] for r in picks.values() if r.get("next_open_return") is not None]
            selected += len(picks)
            observed += len(returns)
            if returns and len(returns) == len(picks):
                daily.append(mean((1 + value) * (1 - cost) / (1 + cost) - 1 for value in returns))
        output[name] = {"cohorts": len(daily), "selected": selected, "observed": observed,
                        "mean_net_return": mean(daily) if daily else None}
    return output


def saved_outcome(decision, record, as_of, cutoff):
    if not decision or not isinstance(record, dict):
        return None
    expected = {"decision_hash": decision.decision_hash, "decision_session": decision.day,
                "identity": decision.identity, "listing": decision.listing}
    if any(record.get(key) != value for key, value in expected.items()):
        return None
    receipt = evidence.instant(record.get("observed_at"))
    if not receipt or receipt > cutoff:
        return None
    try:
        entry, exit_day = (date.fromisoformat(record[key]) for key in ("entry_session", "exit_session"))
    except (KeyError, TypeError, ValueError):
        return None
    if not date.fromisoformat(decision.day) < entry < exit_day <= as_of:
        return None
    for key in ("decision_close_return", "next_open_return"):
        if number(record.get(key)) is None or record[key] <= -1:
            return None
    return record


def original_rows(rows):
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        ledger = row.get("technical_v3")
        if isinstance(ledger, dict):
            yield row, ledger


async def evaluate(db, owner, as_of, executions=None, *, portfolio="india", evidence_cutoff=None):
    def scoped(*cols):
        return select(*cols).select_from(Stage).join(Workflow).where(
            Workflow.user_id == owner, Workflow.portfolio == portfolio
        )

    us = portfolio == "indmoney_us"
    zone = evidence.NEW_YORK if us else evidence.INDIA
    observation_limit = evidence_cutoff or min(
        datetime.combine(as_of, time.max, zone), datetime.now(timezone.utc),
    )
    cutoff = as_of.isoformat()
    data = Stage.summary_json
    # Recoveries are new vintages and must never replace the original decision in a backtest.
    candidates = (await db.execute(scoped(Stage.id, data["result"], data["settings"]["packet_id"], data["technical_evidence_id"])
                  .where(storage.of_kind("attempt"), data["card"].as_string() == "technical",
                         cast(data["result"]["scoring_version"].as_string(), String) == "3",
                         data["recovered_from"].as_string().is_(None))
                  .order_by(Stage.id))).all()
    packet_ids = {packet for _, _, packet, parent in candidates if type(packet) is int and parent is None}
    packet_rows = (await db.execute(scoped(Stage.id, data["research"]["calendars"], data["research"]["calendar_events"])
                   .where(storage.of_kind("packet"), Stage.id.in_(packet_ids)))).all() if packet_ids else []
    packets = {packet: schedule for packet, schedule, _ in packet_rows if isinstance(schedule, dict)}
    events = list({
        day: event for _, _, calendar_events in packet_rows
        for day, event in evidence.technical_sources.verified_calendar_events(calendar_events).items()
    }.values())

    dates_by_venue = defaultdict(set)
    for schedules in packets.values():
        for venue, sessions in schedules.items():
            if isinstance(sessions, (list, dict)):
                dates_by_venue[venue].update(day for day in sessions if valid_day(day))

    prices = defaultdict(dict)
    prospective = {}
    vintage_coverage = Counter({"prospective": 0, "later reconstruction": 0, "unknown": 0})
    child_rows = []
    for attempt_id, result, packet_id, parent in candidates:
        if not isinstance(result, dict):
            continue
        rows = result.get("rows")
        if parent is not None:
            if type(parent) is int:
                timing = mapping(mapping(result.get("technical_counts")).get("timing"))
                receipt = evidence.instant(timing.get("commentary_observed_complete"))
                if receipt and receipt <= observation_limit:
                    child_rows.append((parent, rows, receipt))
            continue
        schedule = packets.get(packet_id) if type(packet_id) is int else {}
        schedule = schedule or {}
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            ledger = row.get("technical_v3") or {}
            if not isinstance(ledger, dict):
                continue
            day, listing = ledger.get("session"), row.get("listing")
            observed = evidence.instant(ledger.get("observed_at"))
            if isinstance(day, str) and (day > cutoff or evidence_cutoff is not None and observed and observed > evidence_cutoff):
                continue
            vintage = ledger.get("vintage") or "unknown"
            vintage_coverage[vintage if isinstance(vintage, str) and vintage in vintage_coverage else "unknown"] += 1
            if vintage != "prospective" or not valid_day(day) or not isinstance(listing, str) or not listing:
                continue
            prospective.setdefault((day, listing), (attempt_id, row, ledger))
            if captured := observed_close(ledger, day, us=us):
                venue_sessions = schedule.get(listing.partition(":")[0])
                if isinstance(venue_sessions, (dict, list)):
                    venue_sessions = sorted(sess for sess in venue_sessions if valid_day(sess))
                    prices[listing].setdefault(day, (*captured, venue_sessions))

    child_scores = {}
    for parent, rows, receipt in child_rows:
        for row, ledger in original_rows(rows):
            key = ledger.get("session"), row.get("listing")
            if not all(isinstance(value, str) for value in key):
                continue
            original = prospective.get(key)
            if not original or parent != original[0] or number(row.get("legacy_score")) is None:
                continue
            base = evidence.freeze(original[1], us=us)
            child = evidence.freeze(row, us=us)
            if base and child and base == child and receipt >= base.observed_at and original[1].get("legacy_score") is None:
                child_scores.setdefault(key, (row["legacy_score"], receipt))

    ids = {attempt_id for attempt_id, _, _ in prospective.values()}
    saved = {}
    if ids:
        # This join keeps labels owner and market scoped even if an unrelated stage index is corrupt.
        saved = dict((await db.execute(scoped(Stage.id, TechnicalOutcomeBatch.observations)
                     .join(TechnicalOutcomeBatch, TechnicalOutcomeBatch.attempt_id == Stage.id)
                     .where(Stage.id.in_(ids)))).all())

    schedules = {}
    counts = dict.fromkeys(("expected", "verified", "pending", "not_mature", "unverified", "rejected"), 0)
    cohorts = defaultdict(list)
    for (day, listing), (attempt_id, row, ledger) in prospective.items():
        venue = listing.partition(":")[0]
        ahead = sorted(d for d in dates_by_venue[venue] if d > day)
        gain, fill_multiplier = forward_outcome(day, ahead, cutoff, prices[listing], us=us)
        entry_session = ahead[0] if ahead else None
        label_end = ahead[19] if len(ahead) >= 20 else None
        decision = evidence.freeze(row, us=us)
        labels = mapping(saved.get(attempt_id))
        label = saved_outcome(decision, labels.get(listing), as_of, observation_limit)
        counts["expected"] += 1
        legacy_score = number(row.get("legacy_score"))
        next_open_return = None
        if label:
            counts["verified"] += 1
            if gain is None:
                gain = label["decision_close_return"]
            entry_session = label["entry_session"]
            label_end = label["exit_session"]
            fill_multiplier = label.get("share_multiplier")
            next_open_return = label["next_open_return"]
        elif not decision:
            counts["rejected"] += 1
        if decision:
            calendar_key = ("" if us else venue, day)
            if calendar_key not in schedules:
                schedules[calendar_key] = evidence.venue_calendar(day, venue, observation_limit, events, us=us)
            schedule = schedules[calendar_key]
            interval = evidence.horizon(decision, schedule)
            if not label:
                if interval:
                    counts["unverified" if attempt_id in saved else "pending"] += 1
                elif day in schedule:
                    counts["not_mature"] += 1
                else:
                    counts["unverified"] += 1
            child_score = child_scores.get((day, listing))
            if child_score:
                forward = {key: value for key, value in schedule.items() if key >= day}
                if len(forward) >= 2:
                    opening = time(9, 30) if us else evidence.regular_india_open(venue, forward, events) or time.min
                    entry_open = datetime.combine(date.fromisoformat(list(forward)[1]), opening, zone)
                    if child_score[1] < entry_open:
                        legacy_score = child_score[0]

        sources = mapping(ledger.get("sources"))
        stock = mapping(sources.get("stock"))
        benchmark = mapping(sources.get("benchmark"))
        momentum = mapping(mapping(ledger.get("factors")).get("Momentum"))
        scale = number(mapping(momentum.get("inputs")).get("raw_scale"))
        volatility = "Unknown" if scale is None else "Below 1%" if scale < .01 else "1–2%" if scale <= .02 else "Above 2%"
        instrument = stock.get("instrument")
        sensitivities = {key: number(value) for key, value in mapping(ledger.get("sensitivities")).items()}
        cohorts[day].append({"listing": listing, "issuer": instrument if isinstance(instrument, str) else None,
            "turnover": number(ledger.get("turnover")),
            "volatility": volatility, "sensitivities": sensitivities,
            "candidate": number(row.get("score")), "legacy": legacy_score, "momentum": number(ledger.get("momentum_baseline")),
            "outcome": gain, "entry_session": entry_session, "share_multiplier": fill_multiplier,
            "label_end": label_end, "next_open_return": next_open_return,
            "coverage": row.get("coverage", "Unknown"), "direction": ledger.get("direction", "Unknown"),
            "venue": venue, "regime": benchmark.get("regime", "Unknown"),
            "liquidity": "Review" if ledger.get("flags") else "Standard", "corporate_actions": bool(stock.get("actions")),
            "provider": stock.get("feed") or mapping(stock.get("last_bar")).get("basis", "Unknown")})
    if executions is not None:
        return execution_review(cohorts, executions)
    if us:
        result = await asyncio.to_thread(us_assessment, cohorts, vintage_coverage)
        development = cohorts
    else:
        result = await asyncio.to_thread(assessment, cohorts, as_of)
        development = {day: rows for day, rows in cohorts.items() if day < result["validation_start"]}
    return {**result, "independent_outcomes": {**counts, "after_cost": after_cost(development)}}


async def stage4_validated(db, owner, cutoff):
    from sqlalchemy import func
    first=await db.scalar(select(func.min(Stage.created_at)).join(Workflow).where(
        Workflow.user_id==owner, Workflow.portfolio=="india", storage.of_kind("attempt"),
        Stage.summary_json["card"].as_string()=="technical",
        cast(Stage.summary_json["result"]["scoring_version"].as_string(), String)=="3"))
    decision=date.fromisoformat(cutoff[:10])
    if not first or decision<add_months(first.date(),36)+timedelta(days=40):
        return False
    timestamp = evidence.instant(cutoff) or datetime.combine(decision, time.max, evidence.INDIA)
    return (await evaluate(db,owner,decision,evidence_cutoff=timestamp))["promoted"]

"""Forward-only strategy attribution with explicit price and execution coverage."""
from bisect import bisect_right
from collections import defaultdict, deque
from functools import lru_cache
from math import isfinite, sqrt
from statistics import mean, median


def number(value):
    return type(value) in (float, int) and isfinite(value)


def tags(row, jobs=()):
    result = {ref.split(":", 1)[0] for ref in row.get("screener_runs", []) if isinstance(ref, str)}
    if set(row.get("sources", [])) & set(jobs):
        result.add("swing")
    return sorted(result)


def canonical_tag(value):
    if value.lower().startswith("swing scan"):
        return "swing"
    return {
        "trend & pullback scan": "trend-pullback", "tight base scan": "tight-base",
        "base & reclaim scan": "base-reclaim", "csv screener": "csv",
        "bottom fishing": "bottom",
    }.get(value.lower(), value)


def outcome(listing, day, sessions, prices, benchmark, horizon, cutoff):
    days = sorted(d for d in sessions if d <= cutoff)
    return _outcome_for_sessions(listing, day, days, prices, benchmark, horizon)


def _outcome_for_sessions(listing, day, days, prices, benchmark, horizon):
    # No same-session open: publication might have occurred after it.
    start = bisect_right(days, day)
    window = days[start:start + horizon] if horizon else days[start:]
    if not window or horizon and len(window) != horizon:
        return None
    # Use the common evaluation window; never substitute an older security close.
    from datetime import date
    if (date.fromisoformat(window[0]) - date.fromisoformat(day)).days > 5:
        return None
    stock, base = prices.get(listing, {}), prices.get(benchmark, {})
    for series in (stock, base):
        bars = [series.get(d) for d in window]
        if any(not b or any(not number(b.get(k)) or b[k] <= 0 for k in ("open", "close")) for b in bars):
            return None
        if any(max(a["close"], b["open"]) / min(a["close"], b["open"]) > 1.45 for a, b in zip(bars, bars[1:])):
            return None
    gain = (stock[window[-1]]["close"] / stock[window[0]]["open"] - 1) * 100
    excess = gain - (base[window[-1]]["close"] / base[window[0]]["open"] - 1) * 100
    return {"return": gain, "excess": excess, "sessions": len(window)}


def average(values):
    return round(mean(values), 4) if values else None


def summarize(rows):
    valid = [r for r in rows if r is not None]
    gains = [r["return"] for r in valid]
    return {"signals": len(rows), "measured": len(valid), "missing": len(rows) - len(valid),
            "mean_return_pct": average(gains), "median_return_pct": round(median(gains), 4) if gains else None,
            "win_rate_pct": 100 * sum(g > 0 for g in gains) / len(gains) if gains else None,
            "mean_excess_pct": average([r["excess"] for r in valid])}


def _ranks(values):
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    start = 0
    while start < len(order):
        end = start + 1
        while end < len(order) and values[order[start]] == values[order[end]]:
            end += 1
        for index in order[start:end]:
            ranks[index] = (start + end - 1) / 2
        start = end
    return ranks


def spearman(pairs):
    if len(pairs) < 3:
        return None
    x, y = map(_ranks, zip(*pairs))
    mx, my = mean(x), mean(y)
    a, b = [v - mx for v in x], [v - my for v in y]
    denom = sqrt(sum(v*v for v in a) * sum(v*v for v in b))
    return sum(v*w for v, w in zip(a, b)) / denom if denom else None


def recommendation_report(cohorts, prices, benchmark, sessions, horizon, cutoff, executed, *, archive_outcomes=None):
    days = sorted(d for d in sessions if d <= cutoff)

    @lru_cache(maxsize=16384)
    def listing_outcome(listing, day, identity=None):
        if identity and archive_outcomes and (listing, day, identity) in archive_outcomes:
            return archive_outcomes[(listing, day, identity)]
        return _outcome_for_sessions(listing, day, days, prices, benchmark, horizon)

    screens = defaultdict(list)
    stages = defaultdict(list)
    actions = defaultdict(list)
    combos = defaultdict(list)
    cards = defaultdict(lambda: {"top": [], "bottom": [], "correlations": [], "scored": 0, "cohorts": 0})
    selection = defaultdict(list)
    # Each run uses only the original saved input and final pinned to it.
    for cohort in cohorts:
        revision = cohort.get("manifest") or {}
        final = cohort.get("final") or {}
        screen_day = cohort["screen_day"]
        final_day = cohort.get("final_day") or screen_day
        source_jobs = revision.get("swing_job_ids", [])
        found = {}
        # Retrospective archive prices are bound to the exact pinned security,
        # not reused across a recycled ticker or an unidentified cohort.
        identities = defaultdict(set)
        for stock in revision.get("stocks", []):
            if not isinstance(stock, dict):
                continue
            listing = stock.get("listing")
            if not isinstance(listing, str):
                continue
            identity = stock.get("isin") if listing.startswith(("NSE:", "BSE:")) else stock.get("identity")
            if isinstance(identity, str):
                identities[listing].add(identity)
        frozen = {key: next(iter(values)) for key, values in identities.items() if len(values) == 1}
        for row in revision.get("stocks", []):
            listing = row.get("listing")
            if not listing or listing in found:
                continue
            labels = tags(row, source_jobs)
            if not labels:
                continue
            found[listing] = labels
            result = listing_outcome(listing, screen_day, frozen.get(listing))
            if cohort.get("screen_in_range", True):
                stages["Stage 2 discoveries"].append(result)
                for label in labels:
                    screens[label].append(result)
        for ref in revision.get("screener_runs", {}):
            screens[ref.split(":", 1)[0]]  # include verified empty scans
        final_rows = [r for r in final.get("rows", []) if r.get("listing")]
        complete = [r for r in final_rows if r.get("status") == "Complete"]
        all_cards = sorted({c for r in final_rows for c in (r.get("scores") or {})})
        for card in all_cards:
            cards[card]  # distinguish empty/missing coverage from no strategy
        scored_rows = []
        for row in complete:
            listing = row["listing"]
            result = listing_outcome(listing, final_day, frozen.get(listing))
            stages["Stage 3 complete final input"].append(result)
            action = row.get("action")
            if action:
                # Gross underlying stock return, not a payoff for trim/sell.
                actions[action].append(result)
            if action in ("Buy New", "Add more"):
                stages["Stage 4 buy signals"].append(result)
                key = (cohort.get("final_id"), listing)
                selection["Verified linked buy" if key in executed else "No verified link"].append(result)
            scored_rows.append((row, result))
        # Common complete universe across all participating cards, within each run.
        comparable = [(r, result) for r, result in scored_rows if result is not None and all(
            number((r.get("scores") or {}).get(c)) and (r.get("coverage") or {}).get(c) == "Complete"
            for c in all_cards)]
        for card in all_cards:
            metric = cards[card]
            metric["scored"] += sum(number((r.get("scores") or {}).get(card)) for r in final_rows)
            if len(comparable) < 5:
                continue
            ranked = sorted(comparable, key=lambda p: (-p[0]["scores"][card], p[0]["listing"]))
            n = min(5, len(ranked) // 2)
            metric["top"].append(mean(v["return"] for _, v in ranked[:n]))
            metric["bottom"].append(mean(v["return"] for _, v in ranked[-n:]))
            correlation = spearman([(r["scores"][card], result["return"]) for r, result in ranked])
            if correlation is not None:
                metric["correlations"].append(correlation)
            metric["cohorts"] += 1
            for label in screens:
                members = [(r, v) for r, v in ranked if label in found.get(r["listing"], [])]
                if members:
                    combos[(label, card)].extend(v for _, v in members[:min(5, len(members))])
    def groups(values):
        return [{"name": name, **summarize(rows)} for name, rows in sorted(values.items())]
    return {"screeners": groups(screens), "stages": groups(stages), "actions": groups(actions),
            "selection": groups(selection), "scorecards": [
                {"name": card, "scored": m["scored"], "comparable_cohorts": m["cohorts"],
                 "top_mean_pct": average(m["top"]), "bottom_mean_pct": average(m["bottom"]),
                 "spearman": average(m["correlations"])} for card, m in sorted(cards.items())],
            "combinations": [{"screener": s, "scorecard": c, **summarize(rows)}
                             for (s, c), rows in sorted(combos.items())]}


def actual_report(fills, evidence, start, end):
    """Gross realised sell proceeds less FIFO cost; preserve unknown inventory.
    
    Only exact venue/symbol or verified ISIN matches are permitted. A date-only
    fill on an ambiguous same-day buy/sell sequence invalidates that identity.
    This is not a complete net return or an open-position mark.
    """
    by_asset = defaultdict(list)
    for f in fills:
        by_asset[f.get("identity") or f["listing"]].append(f)
    totals = defaultdict(lambda: {"buy_fills": 0, "buy_notional": 0.0, "realised_cost": 0.0,
                                  "realised_pnl": 0.0, "matched_sell_lots": 0, "winning_sell_lots": 0})
    unknown = 0
    for group in by_asset.values():
        days = defaultdict(set)
        for f in group:
            days[f["day"]].add(f["side"])
        ambiguous = {f["day"] for f in group if not f.get("at") and len(days[f["day"]]) > 1}
        queue = deque()
        tainted = False
        for f in sorted(group, key=lambda v: (v["day"], v.get("at") or "", v["id"])):
            if f["day"] > end:
                continue
            recent = start <= f["day"]
            labels = sorted(set(canonical_tag(x) for x in evidence.get(f["id"], {}).get("buy_screeners", []))) or ["unattributed"]
            if f["day"] in ambiguous:
                queue.clear()
                tainted = True
            if f["side"] == "BUY":
                if recent:
                    for label in ["ALL", *labels]:
                        totals[label]["buy_fills"] += 1
                        totals[label]["buy_notional"] += f["qty"] * f["price"]
                queue.append([f["qty"], f["price"], labels])
                continue
            left = f["qty"]
            while queue and left > 1e-9:
                lot = queue[0]
                qty = min(left, lot[0])
                if recent and not tainted:
                    for label in ["ALL", *lot[2]]:
                        item = totals[label]
                        item["realised_cost"] += qty * lot[1]
                        pnl = qty * (f["price"] - lot[1])
                        item["realised_pnl"] += pnl
                        item["matched_sell_lots"] += 1
                        item["winning_sell_lots"] += pnl > 0
                left -= qty
                lot[0] -= qty
                if lot[0] < 1e-9:
                    queue.popleft()
            if recent and (left > 1e-9 or tainted):
                unknown += 1
    return {"unmatched_or_ambiguous_sell_fills": unknown, "groups": [
        {"name": label, **row, "realised_return_pct": 100 * row["realised_pnl"] / row["realised_cost"]
          if row["realised_cost"] else None} for label, row in sorted(totals.items())]}

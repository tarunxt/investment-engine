"""Apply a frozen India discovery envelope, strict-first, after chart qualification."""
from . import csv_scorecard, csv_scorecard_schema, screener_queries
from .csv_import_format import columns_for, normalize
from .og_advice_sources import india_listing
from .og_chart_advice import TIGHT_BASE
from app.domains.bottom_fishing.query import evaluate

TARGET = screener_queries.PREFERRED_CANDIDATES


def query_inputs(cells, columns):
    raw, values = {}, dict.fromkeys(field for field, _, _ in csv_scorecard_schema.INPUTS)
    for (field, _, measure), col, cell in zip(csv_scorecard_schema.INPUTS, columns[4:], cells[4:], strict=True):
        value, _ = normalize(cell, col, "india")
        if isinstance(value, (int, float)):
            raw[screener_queries.US_FIELDS[field]] = value / 10_000_000 if measure == "amount" else value
            values[field] = value / 100 if measure == "%" else value
    return raw, values


def technical_rank(card, weights, values):
    scores = csv_scorecard.scores_from_parts(csv_scorecard.parts_for(card, values, 50_000_000))
    return -sum(weight * scores[factor] for factor, _, weight in weights)


def recovery_priority(scan, headers, rows, resolutions, request):
    """Visit likely setups first. Every unresolved listing remains eligible for a batch."""
    strict = request.get("strict_query")
    if not strict:
        return {}
    strict_rule = screener_queries.compile_us_query(strict)
    columns = columns_for(headers, "india", {})
    card = f"{scan}-scorecard"
    weights = csv_scorecard.factors_for(card)[:len(csv_scorecard.THEMES[card].technical_labels)]
    ranks = {}
    for (_, cells), (security, _, _) in zip(rows, resolutions, strict=True):
        if listing := india_listing(security):
            raw, values = query_inputs(cells, columns)
            rank = (evaluate(strict_rule, raw) is not True, technical_rank(card, weights, values))
            ranks[listing] = min(rank, ranks.get(listing, rank))
    return {key: index for index, key in enumerate(sorted(ranks, key=lambda key: (ranks[key], key)))}


def select(scan, charts, coverage, headers, rows, resolutions, request):
    # Custom source queries remain authoritative. They are never widened.
    strict_query, relaxed_query = request.get("strict_query"), request.get("relaxed_query")
    if not (strict_query and relaxed_query):
        return {key: {**chart, "match_tier": "strict"} for key, chart in charts.items()}, {
            **coverage, "selection": screener_queries.selection_summary(len(charts), 0, None)}
    strict_rule = screener_queries.compile_us_query(strict_query)
    relaxed_rule = screener_queries.compile_us_query(relaxed_query)
    columns = columns_for(headers, "india", {})
    strict, relaxed, uncertain = {}, {}, set()
    card = f"{scan}-scorecard"
    theme = csv_scorecard.THEMES[card]
    weights = csv_scorecard.factors_for(card)[:len(theme.technical_labels)]
    ranks = {}
    watchlist = set()
    watch_floor = screener_queries.compile_us_query(
        screener_queries.guarded_relaxed_query(scan, "Current price > 0", "india"))
    for (_, cells), (security, _, _) in zip(rows, resolutions, strict=True):
        key = india_listing(security)
        if key not in charts or key in strict or key in relaxed:
            continue
        raw, values = query_inputs(cells, columns)
        if evaluate(strict_rule, raw) is True:
            strict[key] = {**charts[key], "match_tier": "strict"}
        elif evaluate(relaxed_rule, raw) is True:
            relaxed[key] = {**charts[key], "match_tier": "relaxed"}
            if scan == TIGHT_BASE:
                values.update(csv_scorecard.channel_score_inputs(charts[key]))
            ranks[key] = technical_rank(card, weights, values)
        elif evaluate(relaxed_rule, raw) is None:
            uncertain.add(key)
        elif evaluate(strict_rule, raw) is False and evaluate(watch_floor, raw) is True:
            watchlist.add(key)
    selected = dict(strict)
    for key in sorted(relaxed, key=lambda key: (ranks[key], key))[:max(0, TARGET - len(strict))]:
        selected[key] = relaxed[key]
    coverage = {**coverage, "qualified": len(selected), "chart_qualified": len(charts),
                "query_unverified": len(uncertain - selected.keys()),
                "selection": screener_queries.selection_summary(len(strict),
                    len(selected) - len(strict), relaxed_query, watchlist - selected.keys())}
    return selected, coverage

"""Score frozen 33-input evidence for the merged workflow universe."""

from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite

from .csv_import_format import label
from .csv_scorecard_schema import INPUTS, REQUIRED_TECHNICAL_INPUTS, US_INPUTS
from .csv_scorecard_themes import (
    CHANNEL_CARD, CHANNEL_SCORE_FIELDS, CHANNEL_SCORE_VERSION, THEMES, channel_score_inputs, technical_parts,
)
from .og_chart_advice import TIGHT_BASE, TIGHT_BASE_CHANNEL_POLICY, eligible_tight_base_channel
from .run_parameter_coverage import unavailable_by_listing
from .universe_scope import full_universe

CHANNEL_FALLBACK_REASON = "Tight Base channel qualification is not verified; this score uses the separate CSV-only formula."

CARD = "csv-scorecard"
NAME = "CSV Scorecard"
SUMMARY = "Ranks active holdings and selected screener listings using 13 weighted technical and fundamental factors."
VERSION = "csv-reversal-v2"
US_TURNOVER_TARGET = 500_000
FACTORS = (
    ("pullback", "Pullback / proximity", 15), ("bounce", "Short-term bounce", 15),
    ("rsi", "RSI setup", 10), ("macd", "MACD improvement", 15),
    ("volume", "Liquidity / volume", 18), ("moving_average", "Moving average context", 7),
    ("capital_efficiency", "Capital efficiency", 4), ("balance_sheet", "Balance-sheet strength", 4),
    ("quarterly", "Quarterly performance", 4), ("cash_flow", "Operating cash flow", 3),
    ("growth", "Three-year growth", 2), ("valuation", "Relative valuation", 2),
    ("pledging", "Promoter pledging", 1),
)
DEFAULTS = {key: weight for key, _, weight in FACTORS}
COLUMNS = ("Rank", "Listing", "Company", "Universe", "Input source", "Score /100", "Classification", "Blank inputs", "Data as of",
           *(title for _, title, _ in FACTORS))
METHOD = """Scores use the Bottom Fishing workbook's 13 factors. A missing or undefined component receives 50 points. An entirely empty data row has no score. Results round to two decimals, and equal totals follow CSV row order.

Pullback: 60% proximity to the 52-week low (0–10% above), 40% drawdown (0–35%).
Bounce: 55% daily return (−1% to +3%), 30% weekly return (−3% to +6%), 15% monthly correction (0% to −15%).
RSI: full from 35 to 45, declining to zero at 20 and 65.
MACD: 45% MACD change / price (0 to 0.5%), 35% histogram change / price (−0.3% to +0.3%), 20% signal position (cross 100, above 80, otherwise 25).
Liquidity: 50% turnover (full at ₹5 cr in India and $500,000 in the US), 35% daily volume / monthly average (0.5–1.5×), 15% weekly / monthly averages (0.7–1.3×).
Moving averages: 60% price proximity to the 50 DMA (full within 3%, zero at 20%), 40% 50 DMA / 200 DMA (0.8–1×).
Balance sheet: 60% D/E (full at 0×, zero at 1×), 40% interest coverage (1–6×). ROCE scores over 10–25%.
Quarter: 45% sales YoY (0–20%), 30% profit YoY (0–35%), 25% net profit QoQ (−15% to +15%, with loss and zero-base rules).
Cash flow: 40% CFO / market cap (0–7%), 40% CFO / PBT (0–1×), 20% positive CFO in both years.
Growth: 60% sales (0–20%) and 40% profit (0–30%) over three years.
Valuation: equal comparisons of positive P/E with industry and 3-year historical P/E. Full points at a 30% discount and zero at a 30% premium. Pledging scores from full at zero to zero at 25%."""


def column_positions(columns, inputs=INPUTS):
    normalized = [label(column) for column in columns]
    counts = Counter(normalized)
    return {key: normalized.index(name) for key, header, _ in inputs
            if counts[name := label(header)] == 1}


def imported_values(row, positions, currency="INR"):
    accepted_units = {"price": {currency, "number"}, "amount": {currency, "number"}, "shares": {"shares", "number"},
                      "ratio": {"ratio", "number"}, "%": {"%"}, "number": {"number"}}
    values = {}
    for key, _, measure in INPUTS:
        pos = positions[key]
        value, unit = row["values"][pos], row["units"][pos]
        valid = type(value) in (int, float) and isfinite(value) and unit in accepted_units[measure]
        values[key] = (value / 100 if measure == "%" else value) if valid else None
    return values


def divide(a, b):
    return a / b if a is not None and b else None


def difference(a, b):
    return a - b if a is not None and b is not None else None


def linear(value, zero, full):
    return 50 if value is None else 100 * max(0, min(1, (value - zero) / (full - zero)))


def scaled(label, share, expression, keys, value, bounds, unit="ratio", *, rule=None, decision=None, points=None):
    return {"label": label, "share": share, "expression": expression, "keys": keys, "value": value,
            "bounds": bounds, "unit": unit, "rule": rule,
            "decision": " ".join(filter(None, (
                decision, "Missing or undefined input. Uses 50 points." if value is None and points is None else None,
            ))) or None,
            "score": linear(value, *bounds) if points is None else points}


def conditional(label, share, expression, keys, rule, decision, points, value=None):
    return {"label": label, "share": share, "expression": expression, "keys": keys, "value": value,
            "bounds": None, "unit": "number", "rule": rule, "decision": decision, "score": points}


def factor_parts(v, turnover_target):
    price, high, low = (v[key] for key in ("current price", "high price", "low price"))
    distance = difference(divide(price, low), 1)
    drawdown = difference(1, divide(price, high))
    rsi = v["rsi"]
    hist = difference(v["macd"], v["macd signal"])
    prior_hist = difference(v["macd previous day"], v["macd signal previous day"])
    if None in (hist, prior_hist):
        signal, signal_reason = 50, "One or both histograms are missing. Uses 50 points."
    elif hist <= 0:
        signal, signal_reason = 25, "Today's histogram is zero or negative."
    elif prior_hist <= 0:
        signal, signal_reason = 100, "Today's histogram is positive and yesterday's was zero or negative."
    else:
        signal, signal_reason = 80, "Both histograms are positive."
    signal_detail = (f"Today's histogram = {hist:.12g}. Yesterday's histogram = {prior_hist:.12g}. "
                     if None not in (hist, prior_hist) else "")
    monthly_volume = v["volume 1month average"]
    turnover = price * monthly_volume if None not in (price, monthly_volume) else None
    dma50, dma200 = v["dma 50"], v["dma 200"]
    dma_distance = difference(divide(price, dma50), 1)
    latest, prior = v["net profit latest quarter"], v["net profit preceding quarter"]
    profit_change, quarterly, quarter_reason = None, None, None
    if None in (latest, prior):
        quarterly, quarter_reason = 50, "A quarter's profit is missing. Uses 50 points."
    elif latest < 0:
        quarterly, quarter_reason = 0, "The latest quarter was loss-making."
    elif prior <= 0:
        quarterly = 100 if latest > 0 else 0
        quarter_reason = ("Profit turned positive after a loss or zero profit." if latest > 0
                          else "The latest profit was zero after a loss or zero profit.")
    else:
        profit_change = (latest - prior) / prior
    cfo, prior_cfo = v["cash from operations last year"], v["cash from operations preceding year"]
    pbt = v["profit before tax last year"]
    conversion_reason = "Profit before tax is zero or negative." if None not in (cfo, pbt) and pbt <= 0 else None
    if None in (cfo, prior_cfo):
        cfo_history, history_reason = 50, "Cash flow for one or both years is missing. Uses 50 points."
    elif cfo > 0 and prior_cfo > 0:
        cfo_history, history_reason = 100, "Cash flow was positive in both years."
    else:
        cfo_history, history_reason = 0, "Cash flow was zero or negative in at least one year."
    pe = v["price to earning"]

    def valuation(benchmark, title):
        baseline = v[benchmark]
        reason, override = None, None
        if pe is None:
            reason, override = "The stock P/E is missing. Uses 50 points.", 50
        elif pe <= 0:
            reason, override = "The stock P/E is zero or negative.", 0
        elif baseline is None or baseline <= 0:
            reason, override = "The comparison P/E is missing or non-positive. Uses 50 points.", 50
        return scaled(title, .5, f"Stock P/E ÷ {title}", ("price to earning", benchmark),
                      divide(pe, baseline) if baseline and baseline > 0 and pe and pe > 0 else None, (1.3, .7),
                      rule="A missing stock P/E gives 50. A zero or negative stock P/E gives 0. A missing or non-positive comparison gives 50.",
                      decision=reason, points=override)

    macd_keys = ("macd", "macd signal", "macd previous day", "macd signal previous day")
    quarter_keys = ("net profit latest quarter", "net profit preceding quarter")
    return {
        "pullback": [
            scaled("Proximity to the 52-week low", .60, "Price ÷ 52-week low − 1", ("current price", "low price"), distance, (.10, 0), "percent"),
            scaled("Drawdown from the 52-week high", .40, "1 − price ÷ 52-week high", ("current price", "high price"), drawdown, (0, .35), "percent"),
        ],
        "bounce": [
            scaled("Daily bounce", .55, "1-day return", ("return over 1day",), v["return over 1day"], (-.01, .03), "percent"),
            scaled("Weekly bounce", .30, "1-week return", ("return over 1week",), v["return over 1week"], (-.03, .06), "percent"),
            scaled("Monthly pullback", .15, "1-month return", ("return over 1month",), v["return over 1month"], (0, -.15), "percent"),
        ],
        "rsi": [conditional(
            "RSI setup", 1, "100 × max(0, min(1, (RSI − 20) ÷ 15, (65 − RSI) ÷ 20))", ("rsi",),
            "0 at 20 or below, rises to 100 at 35, stays at 100 through 45, falls to 0 at 65. Missing RSI gives 50.",
            "RSI is missing. Uses 50 points." if rsi is None else None,
            50 if rsi is None else 100 * max(0, min(1, (rsi - 20) / 15, (65 - rsi) / 20)), rsi,
        )],
        "macd": [
            scaled("MACD change", .45, "(Today's MACD − yesterday's MACD) ÷ price",
                   ("macd", "macd previous day", "current price"),
                   divide(difference(v["macd"], v["macd previous day"]), price), (0, .005), "percent"),
            scaled("Histogram change", .35, "(Today's histogram − yesterday's histogram) ÷ price",
                   (*macd_keys, "current price"), divide(difference(hist, prior_hist), price), (-.003, .003), "percent",
                   rule="Histogram = MACD − signal.", decision=signal_detail.strip() or None),
            conditional("Signal position", .20, "Histogram = MACD − signal", macd_keys,
                        "Cross from zero or negative to positive scores 100. Two positive histograms score 80. A current histogram at or below zero scores 25. A missing histogram scores 50.",
                        signal_detail + signal_reason, signal),
        ],
        "volume": [
            scaled("Turnover", .50, "Price × 1-month average volume", ("current price", "volume 1month average"),
                   turnover, (0, turnover_target), "currency"),
            scaled("Relative daily volume", .35, "Today's volume ÷ 1-month average volume",
                   ("volume", "volume 1month average"), divide(v["volume"], monthly_volume), (.5, 1.5)),
            scaled("Relative weekly volume", .15, "1-week average volume ÷ 1-month average volume",
                   ("volume 1week average", "volume 1month average"), divide(v["volume 1week average"], monthly_volume), (.7, 1.3)),
        ],
        "moving_average": [
            scaled("Distance from the 50 DMA", .60, "Absolute value of (price ÷ 50 DMA − 1)", ("current price", "dma 50"),
                   abs(dma_distance) if dma_distance is not None else None, (.20, .03), "percent"),
            scaled("Moving average alignment", .40, "50 DMA ÷ 200 DMA", ("dma 50", "dma 200"), divide(dma50, dma200), (.8, 1)),
        ],
        "capital_efficiency": [
            scaled("Return on capital employed", 1, "ROCE", ("return on capital employed",), v["return on capital employed"], (.10, .25), "percent"),
        ],
        "balance_sheet": [
            scaled("Debt to equity", .60, "Debt ÷ equity", ("debt to equity",), v["debt to equity"], (1, 0)),
            scaled("Interest coverage", .40, "Interest coverage ratio", ("interest coverage ratio",), v["interest coverage ratio"], (1, 6)),
        ],
        "quarterly": [
            scaled("Sales growth", .45, "Quarterly sales growth year over year", ("yoy quarterly sales growth",),
                   v["yoy quarterly sales growth"], (0, .20), "percent"),
            scaled("Net profit growth", .30, "Quarterly net profit growth year over year", ("yoy quarterly profit growth",),
                   v["yoy quarterly profit growth"], (0, .35), "percent"),
            scaled("Latest quarter versus preceding quarter", .25, "(Latest profit − preceding profit) ÷ preceding profit",
                   quarter_keys, profit_change, (-.15, .15), "percent",
                   rule="A missing quarter gives 50. A latest-quarter loss gives 0. After a non-positive preceding quarter, positive latest profit gives 100 and zero gives 0.",
                   decision=quarter_reason, points=quarterly),
        ],
        "cash_flow": [
            scaled("Cash flow yield", .40, "Last year's operating cash flow ÷ market cap",
                   ("cash from operations last year", "market capitalization"), divide(cfo, v["market capitalization"]), (0, .07), "percent"),
            scaled("Cash conversion", .40, "Last year's operating cash flow ÷ profit before tax",
                   ("cash from operations last year", "profit before tax last year"), divide(cfo, pbt) if pbt and pbt > 0 else None,
                   (0, 1), rule="Non-positive profit before tax gives 0 when both inputs are present.",
                   decision=conversion_reason, points=0 if conversion_reason else None),
            conditional("Cash flow history", .20, "Positive operating cash flow in both years",
                        ("cash from operations last year", "cash from operations preceding year"),
                        "Both years positive scores 100. A zero or negative year scores 0. A missing year scores 50.",
                        history_reason, cfo_history),
        ],
        "growth": [
            scaled("Sales growth", .60, "3-year sales growth", ("sales growth 3years",), v["sales growth 3years"], (0, .20), "percent"),
            scaled("Profit growth", .40, "3-year profit growth", ("profit growth 3years",), v["profit growth 3years"], (0, .30), "percent"),
        ],
        "valuation": [valuation("industry pe", "Industry P/E"), valuation("historical pe 3years", "Historical P/E 3 Years")],
        "pledging": [scaled("Promoter pledging", 1, "Pledged percentage", ("pledged percentage",), v["pledged percentage"], (.25, 0), "percent")],
    }


def scores_from_parts(parts):
    return {factor: sum(part["score"] * part["share"] for part in components) for factor, components in parts.items()}


def factors_for(card):
    theme = THEMES.get(card)
    if theme is None:
        return FACTORS
    labels = (*theme.technical_labels, *(title for _, title, _ in FACTORS[len(theme.technical_labels):]))
    return tuple((key, title, weight) for (key, _, _), title, weight in zip(FACTORS, labels, theme.weights, strict=True))


def parts_for(card, values, turnover_target):
    parts = factor_parts(values, turnover_target)
    if theme := THEMES.get(card):
        parts.update(technical_parts(theme.screener, values, parts))
    return parts


def channel_scoring(market, card, references):
    return market in ("us", "india") and card == CHANNEL_CARD and any(
        key.startswith(f"{TIGHT_BASE}:") and receipt.get("tight_base_policy") == TIGHT_BASE_CHANNEL_POLICY
        for key, receipt in references.items())


def channel_chart(stock, references):
    for key in stock.get("screener_runs", ()):
        if key.startswith(f"{TIGHT_BASE}:") and references.get(key, {}).get("tight_base_policy") == TIGHT_BASE_CHANNEL_POLICY:
            chart = stock.get("csv_inputs", {}).get(key, {}).get("tight_base_chart")
            if eligible_tight_base_channel(chart) and chart.get("listing", stock["listing"]) == stock["listing"]:
                return chart
    return None


def method_version(manifest, card):
    if channel_scoring(manifest.get("market"), card, manifest.get("screener_runs", {})):
        return CHANNEL_SCORE_VERSION
    return THEMES[card].version if card in THEMES else VERSION


def score_factors(v, *, turnover_target=50_000_000):
    return scores_from_parts(factor_parts(v, turnover_target))


def calculation_methods(market, card=CARD):
    fields = US_INPUTS if market == "indmoney_us" else INPUTS
    labels = {key: {"label": label, "unit": unit} for key, label, unit in fields}
    if card == CHANNEL_CARD:
        labels.update({key: {"label": label, "unit": unit} for key, (label, unit) in CHANNEL_SCORE_FIELDS.items()})
    target = US_TURNOVER_TARGET if market == "indmoney_us" else 50_000_000
    return {"fields": labels, "factors": {
        key: [{field: part[field] for field in ("label", "share", "expression", "keys", "bounds", "unit", "rule")}
              for part in parts]
        for key, parts in parts_for(card, dict.fromkeys(labels), target).items()
    }}


def round_score(score):
    return float(Decimal(str(score)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def classification(score):
    if score is None:
        return "Unavailable"
    return next(name for lower, name in ((85, "Very strong"), (75, "Strong"), (65, "Moderate"),
                                        (50, "Wait for confirmation"), (0, "Avoid")) if score >= lower)


def input_sources(manifest, card=CARD):
    from .screener_parameters import REFERENCE

    inputs = US_INPUTS if manifest.get("market") == "us" else INPUTS
    portfolio_csv = manifest.get("portfolio_csv_holdings")
    source = THEMES[card].screener if card in THEMES else "csv"
    references = {reference: info.get("csv") for reference, info in manifest.get("screener_runs", {}).items()
                  if reference.startswith(source + ":")}
    if portfolio_csv and portfolio_csv.get("reference"):
        references[portfolio_csv["reference"]] = portfolio_csv["csv"]
    sources = {}
    for reference, csv in references.items():
        if csv and csv.get("portfolio_upload_id"):
            positions = column_positions([column["name"] for column in csv["columns"]], inputs)
            if len(positions) == len(inputs):
                sources[reference] = positions
    if "run_parameters" in manifest:
        sources[REFERENCE] = {key: index for index, (key, _, _) in enumerate(inputs)}
    return sources


def scoring_inputs(manifest, sources, currency, card=CARD):
    from .screener_parameters import REFERENCE, roster

    if card in THEMES and not full_universe(manifest):
        theme = THEMES[card]
        from .screener_queries import NAMES

        parameters = manifest.get("run_parameters")
        title = NAMES[theme.screener]
        for stock in manifest["stocks"]:
            groups = []
            if stock.get("sources"):
                groups.append("Swing Scan")
            if any(ref.startswith(theme.screener + ":") for ref in stock.get("screener_runs", [])):
                groups.append(title)
            if not groups:
                continue
            if parameters is not None:
                row = parameters["rows"].get(stock["listing"])
                yield stock, REFERENCE if row else None, row, " + ".join(groups), (
                    "Run parameters CSV" if parameters.get("csv") else row.get("source") if row else None)
            else:
                ref, row = next(((ref, row) for ref, row in stock.get("csv_inputs", {}).items() if ref in sources), (None, None))
                yield stock, ref, row, " + ".join(groups), title if row else None
        return

    if (parameters := manifest.get("run_parameters")) is not None:
        titles = {"holdings": "Current Portfolio", **parameters["sources"]}
        for stock, groups in roster(manifest, parameters["sources"]):
            row = parameters["rows"].get(stock["listing"])
            title = "Run parameters CSV" if parameters.get("csv") else row.get("source") if row else None
            if row and (history := row.get("technical_backfill")):
                title = f"{title} + {history['source']}" if title else history["source"]
            yield stock, REFERENCE if row else None, row, " + ".join(titles[key] for key in groups) or "Merged Stage 2", title
        return

    portfolio_csv = manifest.get("portfolio_csv_holdings")
    if not sources and not portfolio_csv:
        raise ValueError("Publish 33-input holdings data or run CSV Screener with a 33-input Fresh Scan from Output 2.")
    for stock in manifest["stocks"]:
        held = stock.get("origin") in ("holding", "both") and (stock.get("units") or 0) > 0
        fresh = next(((ref, row) for ref, row in stock.get("csv_inputs", {}).items()
                      if ref.startswith("csv:") and ref in sources), (None, None))
        reference, row = fresh
        if held and portfolio_csv and (receipt := portfolio_csv.get("rows", {}).get(stock["listing"])):
            held_reference = portfolio_csv["reference"]
            held_values = imported_values(receipt, sources[held_reference], currency)
            if any(value is not None for value in held_values.values()):
                reference, row = held_reference, receipt
        if row is None and not (held and portfolio_csv):
            continue
        universe = "Current Portfolio + Fresh Scan" if held and fresh[0] else "Current Portfolio" if held else "Fresh Scan"
        title = ("Current Portfolio" if reference.startswith("holdings-csv:") else "Fresh Scan") if reference else None
        yield stock, reference, row, universe, title


def calculate(manifest, weights, card=CARD):
    if full_universe(manifest) and "run_parameters" not in manifest:
        from .screener_manifest import project

        manifest = project(manifest, card)
    us = manifest.get("market") == "us"
    inputs, currency = (US_INPUTS, "USD") if us else (INPUTS, "INR")
    sources = input_sources(manifest, card)
    columns = factors_for(card)
    target = US_TURNOVER_TARGET if us else 50_000_000
    channel = method_version(manifest, card) == CHANNEL_SCORE_VERSION
    unavailable = unavailable_by_listing(manifest)
    ranked = []
    for stock, reference, row, universe, title in scoring_inputs(manifest, sources, currency, card):
        chart = channel_chart(stock, manifest["screener_runs"]) if channel else None
        fallback = card == CHANNEL_CARD and not chart and full_universe(manifest)
        if channel and not chart and not fallback:
            continue
        values = imported_values(row, sources[reference], currency) if row else {}
        if chart:
            values.update(channel_score_inputs(chart))
        missing = [header for key, header, _ in inputs if values.get(key) is None]
        issue = unavailable.get(stock["listing"])
        if issue:
            missing = list(dict.fromkeys([*missing, *issue["missing"]]))
        factors = scores_from_parts(parts_for(card, values, target)) if not issue and len(missing) < len(inputs) else {}
        score = round_score(sum(factors[key] * weights[key] for key in weights) / 100) if factors else None
        output = {
            "Rank": None, "Listing": stock["listing"], "Company": stock["name"],
            "Universe": universe, "Input source": title or "Awaiting 33-input data",
            "Score /100": score, "Classification": classification(score),
            "Blank inputs": len(missing), "Data as of": row["as_of"] if row else None,
            **{title: round_score(factors[key]) if key in factors else None for key, title, _ in columns},
        }
        coverage = "Unassessed" if score is None else "Complete"
        if (score is not None and manifest.get("us_og_rule_capture") and
                any(values.get(key) is None for key in REQUIRED_TECHNICAL_INPUTS)):
            coverage = "Provisional"
        quality = {}
        if fallback:
            if score is not None:
                # Coverage describes this row's actual formula; it must not
                # imply that the strict Tight Base channel screen qualified.
                if any(values.get(key) is None for key in REQUIRED_TECHNICAL_INPUTS):
                    coverage = "Provisional"
                formula = "CSV formula" if row and row.get("technical_backfill") else "CSV-only"
                output["Input source"] += f" · {formula} (channel not verified)"
            quality = {"method": THEMES[card].version, "channel_verified": False,
                       "reason": CHANNEL_FALLBACK_REASON}
        elif channel and chart and full_universe(manifest):
            quality = {"method": CHANNEL_SCORE_VERSION, "channel_verified": True}
        if issue:
            quality["reason"] = issue["reason"] + " Missing: " + ", ".join(issue["missing"]) + "."
        ranked.append((row["line"] if row else 0, {"listing": stock["listing"], "score": score, "output": output,
                       "coverage": coverage,
                       "missing_inputs": missing, "csv_reference": reference, **quality}))
    ranked.sort(key=lambda pair: (pair[1]["score"] is None, -(pair[1]["score"] or 0), pair[0], pair[1]["listing"]))
    rows = [row for _, row in ranked]
    for rank, row in enumerate(rows, 1):
        if row["score"] is not None:
            row["output"]["Rank"] = rank
    return rows


def explain(manifest, result, saved_row, requested_factor=None):
    """Reconstruct a saved score using its frozen CSV row and saved weights."""
    us = manifest.get("market") == "us"
    fields, currency = (US_INPUTS, "USD") if us else (INPUTS, "INR")
    listing = saved_row["listing"]
    reference = saved_row.get("csv_reference")
    card = result.get("card", CARD)
    if full_universe(manifest) and "run_parameters" not in manifest:
        from .screener_manifest import project

        manifest = project(manifest, card)
    positions = input_sources(manifest, card).get(reference)
    stock = next((stock for stock in manifest["stocks"] if stock["listing"] == listing), None)
    holdings = manifest.get("portfolio_csv_holdings") or {}
    from .screener_parameters import REFERENCE

    if reference == REFERENCE:
        row = manifest["run_parameters"]["rows"].get(listing)
    elif reference and reference == holdings.get("reference"):
        row = holdings["rows"].get(listing)
    else:
        row = stock.get("csv_inputs", {}).get(reference) if stock else None
    weights = result.get("weights") or {}
    if not row or not positions or set(weights) != set(DEFAULTS):
        raise ValueError("The frozen inputs or saved weights for this score are unavailable.")
    values = imported_values(row, positions, currency)
    labels = {key: {"label": name, "unit": unit, "value": values[key]} for key, name, unit in fields}
    if saved_row.get("method", result.get("method")) == CHANNEL_SCORE_VERSION:
        chart = channel_chart(stock or {}, manifest.get("screener_runs", {}))
        if not chart:
            raise ValueError("The frozen Tight Base chart evidence is unavailable.")
        values.update(channel_score_inputs(chart))
        labels.update({key: {"label": name, "unit": unit, "value": values[key]}
                       for key, (name, unit) in CHANNEL_SCORE_FIELDS.items()})
    parts = parts_for(card, values, US_TURNOVER_TARGET if us else 50_000_000)
    scores = scores_from_parts(parts)
    columns = factors_for(card)
    total = sum(scores[key] * weights[key] for key in weights) / 100
    if round_score(total) != saved_row["score"] or any(
        round_score(scores[key]) != saved_row["output"].get(label) for key, label, _ in columns
    ):
        raise ValueError("The calculation could not be reconciled with the saved score.")
    included = [key for key in DEFAULTS if requested_factor is None or key == requested_factor]
    return {
        "listing": listing, "company": saved_row["output"].get("Company") or listing,
        "attempt_id": result["id"], "score": saved_row["score"], "unrounded_score": total, "currency": currency,
        "input_source": saved_row["output"]["Input source"],
        "data_as_of": row.get("as_of"),
        "factors": [{"id": key, "label": label, "score": scores[key], "weight": weights[key],
                     "contribution": scores[key] * weights[key] / 100,
                     **({"components": parts[key]} if requested_factor else {})}
                    for key, label, _ in columns if key in included],
        "inputs": labels if requested_factor else {},
    }

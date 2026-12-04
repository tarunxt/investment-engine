"""The India CSV scorecard uses only the 33 fields of a frozen CSV Screener input."""

from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite

from .csv_import_format import label
from .csv_scorecard_schema import INPUTS
from .csv_scorecard_schema import INPUTS

CARD = "csv-scorecard"
NAME = "CSV Scorecard"
SUMMARY = "Ranks India CSV Screener listings using 13 weighted technical and fundamental factors."
VERSION = "screener-in-reversal-v1"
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
COLUMNS = ("Rank", "Listing", "Company", "Score /100", "Classification", "Blank inputs", "Data as of",
           *(title for _, title, _ in FACTORS))
METHOD = """Scores use the Bottom Fishing workbook's 13 factors. A missing or undefined component receives 50 points. An entirely empty data row has no score. Results round to two decimals, and equal totals follow CSV row order.

Pullback: 60% proximity to the 52-week low (0–10% above), 40% drawdown (0–35%).
Bounce: 55% daily return (−1% to +3%), 30% weekly return (−3% to +6%), 15% monthly correction (0% to −15%).
RSI: full from 35 to 45, declining to zero at 20 and 65.
MACD: 45% MACD change / price (0 to 0.5%), 35% histogram change / price (−0.3% to +0.3%), 20% signal position (cross 100, above 80, otherwise 25).
Liquidity: 50% turnover (full at ₹5 cr), 35% daily volume / monthly average (0.5–1.5×), 15% weekly / monthly averages (0.7–1.3×).
Moving averages: 60% price proximity to the 50 DMA (full within 3%, zero at 20%), 40% 50 DMA / 200 DMA (0.8–1×).
Balance sheet: 60% D/E (full at 0×, zero at 1×), 40% interest coverage (1–6×). ROCE scores over 10–25%.
Quarter: 45% sales YoY (0–20%), 30% profit YoY (0–35%), 25% net profit QoQ (−15% to +15%, with loss and zero-base rules).
Cash flow: 40% CFO / market cap (0–7%), 40% CFO / PBT (0–1×), 20% positive CFO in both years.
Growth: 60% sales (0–20%) and 40% profit (0–30%) over three years.
Valuation: equal comparisons of positive P/E with industry and 3-year historical P/E. Full points at a 30% discount and zero at a 30% premium. Pledging scores from full at zero to zero at 25%."""


def column_positions(columns):
    normalized = [label(column) for column in columns]
    counts = Counter(normalized)
    return {key: normalized.index(name) for key, header, _ in INPUTS
            if counts[name := label(header)] == 1}


def imported_values(row, positions):
    accepted_units = {"price": {"INR", "number"}, "amount": {"INR", "number"}, "shares": {"shares", "number"},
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


def score_factors(v):
    price, high, low = (v[key] for key in ("current price", "high price", "low price"))
    distance = difference(divide(price, low), 1)
    drawdown = difference(1, divide(price, high))
    rsi = v["rsi"]
    hist = difference(v["macd"], v["macd signal"])
    prior_hist = difference(v["macd previous day"], v["macd signal previous day"])
    signal = 50 if None in (hist, prior_hist) else (100 if prior_hist <= 0 else 80) if hist > 0 else 25
    monthly_volume = v["volume 1month average"]
    turnover = price * monthly_volume / 10_000_000 if None not in (price, monthly_volume) else None
    dma50, dma200 = v["dma 50"], v["dma 200"]
    dma_distance = difference(divide(price, dma50), 1)
    latest, prior = v["net profit latest quarter"], v["net profit preceding quarter"]
    if None in (latest, prior):
        quarterly = 50
    elif latest < 0:
        quarterly = 0
    elif prior <= 0:
        quarterly = 100 if latest > 0 else 0
    else:
        quarterly = linear((latest - prior) / prior, -.15, .15)
    cfo, prior_cfo = v["cash from operations last year"], v["cash from operations preceding year"]
    pbt = v["profit before tax last year"]
    conversion = 50 if None in (cfo, pbt) else 0 if pbt <= 0 else linear(cfo / pbt, 0, 1)
    cfo_history = 50 if None in (cfo, prior_cfo) else 100 if cfo > 0 and prior_cfo > 0 else 0
    pe = v["price to earning"]
    def value_vs(benchmark):
        return linear(divide(pe, benchmark) if benchmark and benchmark > 0 else None, 1.3, .7)

    return {
        "pullback": .60 * linear(distance, .10, 0) + .40 * linear(drawdown, 0, .35),
        "bounce": (.55 * linear(v["return over 1day"], -.01, .03)
                   + .30 * linear(v["return over 1week"], -.03, .06) + .15 * linear(v["return over 1month"], 0, -.15)),
        "rsi": 50 if rsi is None else 100 * max(0, min(1, (rsi - 20) / 15, (65 - rsi) / 20)),
        "macd": (.45 * linear(divide(difference(v["macd"], v["macd previous day"]), price), 0, .005)
                 + .35 * linear(divide(difference(hist, prior_hist), price), -.003, .003) + .20 * signal),
        "volume": (.50 * linear(turnover, 0, 5) + .35 * linear(divide(v["volume"], monthly_volume), .5, 1.5)
                   + .15 * linear(divide(v["volume 1week average"], monthly_volume), .7, 1.3)),
        "moving_average": (.60 * linear(abs(dma_distance) if dma_distance is not None else None, .20, .03)
                           + .40 * linear(divide(dma50, dma200), .8, 1)),
        "capital_efficiency": linear(v["return on capital employed"], .10, .25),
        "balance_sheet": .60 * linear(v["debt to equity"], 1, 0) + .40 * linear(v["interest coverage ratio"], 1, 6),
        "quarterly": (.45 * linear(v["yoy quarterly sales growth"], 0, .20)
                      + .30 * linear(v["yoy quarterly profit growth"], 0, .35) + .25 * quarterly),
        "cash_flow": .40 * linear(divide(cfo, v["market capitalization"]), 0, .07) + .40 * conversion + .20 * cfo_history,
        "growth": .60 * linear(v["sales growth 3years"], 0, .20) + .40 * linear(v["profit growth 3years"], 0, .30),
        "valuation": (50 if pe is None else 0 if pe <= 0
                      else (value_vs(v["industry pe"]) + value_vs(v["historical pe 3years"])) / 2),
        "pledging": linear(v["pledged percentage"], .25, 0),
    }


def round_score(score):
    return float(Decimal(str(score)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def classification(score):
    if score is None:
        return "Unavailable"
    return next(name for lower, name in ((85, "Very strong"), (75, "Strong"), (65, "Moderate"),
                                        (50, "Wait for confirmation"), (0, "Avoid")) if score >= lower)


def calculate(manifest, weights):
    sources = {}
    for reference, info in manifest.get("screener_runs", {}).items():
        csv = info.get("csv")
        if not reference.startswith("csv:") or not csv or not csv.get("portfolio_upload_id"):
            continue
        positions = column_positions([column["name"] for column in csv["columns"]])
        if len(positions) == len(INPUTS):
            sources[reference] = positions
    if not sources:
        raise ValueError("Run CSV Screener with a complete 33-input CSV from GPT inject Screener output 2.")

    ranked = []
    for stock in manifest["stocks"]:
        for reference, row in stock.get("csv_inputs", {}).items():
            if reference not in sources:
                continue
            values = imported_values(row, sources[reference])
            missing = [header for key, header, _ in INPUTS if values[key] is None]
            factors = score_factors(values) if len(missing) < len(INPUTS) else {}
            score = round_score(sum(factors[k] * weights[k] for k in weights) / 100) if factors else None
            output = {"Rank": None, "Listing": stock["listing"], "Company": stock["name"], "Score /100": score,
                      "Classification": classification(score), "Blank inputs": len(missing), "Data as of": row["as_of"],
                      **{title: round_score(factors[key]) if key in factors else None for key, title, _ in FACTORS}}
            ranked.append((row["line"], {"listing": stock["listing"], "score": score, "output": output,
                                          "coverage": "Complete" if score is not None else "Unassessed",
                                          "missing_inputs": missing, "csv_reference": reference}))
            break  # A Stage 2 revision selects a single CSV edition for this card.
    ranked.sort(key=lambda pair: (pair[1]["score"] is None, -(pair[1]["score"] or 0), pair[0]))
    rows = [row for _, row in ranked]
    for rank, row in enumerate(rows, 1):
        if row["score"] is not None:
            row["output"]["Rank"] = rank
    return rows

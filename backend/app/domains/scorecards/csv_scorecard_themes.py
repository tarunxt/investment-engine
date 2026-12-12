"""Versioned technical factors for the three Screener.in playbooks."""

from dataclasses import dataclass
from typing import Literal

from .og_chart_advice import CHANNEL_BOTTOM_PERCENT, CHANNEL_SESSIONS

CsvCardId = Literal["csv-scorecard", "trend-pullback-scorecard", "tight-base-scorecard", "base-reclaim-scorecard"]
US_OG_CARDS = ("csv-scorecard", "trend-pullback-scorecard", "tight-base-scorecard", "base-reclaim-scorecard")
CHANNEL_CARD = "tight-base-scorecard"
CHANNEL_SCORE_VERSION = "csv-tight-base-v2"
CHANNEL_SCORE_FIELDS = {
    "channel position": (f"{CHANNEL_SESSIONS}-session channel position", "%"),
    "channel support": (f"{CHANNEL_SESSIONS}-session channel low", "currency"),
    "channel resistance": (f"{CHANNEL_SESSIONS}-session channel high", "currency"),
    "base width": ("7-session base width", "%"),
    "base range ratio": ("Recent versus prior 7-session range", "ratio"),
    "base true range ratio": ("Recent versus prior 7-session true range", "ratio"),
    "base volume ratio": ("7-session base volume versus preceding 20 sessions", "ratio"),
}


def channel_score_inputs(chart):
    metrics = chart["metrics"]
    return {
        "channel position": metrics["channel_position_pct"] / 100,
        "channel support": metrics["channel_low"],
        "channel resistance": metrics["channel_high"],
        "base width": metrics["width_pct"] / 100,
        "base range ratio": metrics["range_ratio"],
        "base true range ratio": metrics["true_range_ratio"],
        "base volume ratio": metrics["volume_ratio"],
    }


@dataclass(frozen=True)
class Theme:
    screener: str
    name: str
    summary: str
    technical_labels: tuple[str, ...]
    weights: tuple[int, ...]

    @property
    def version(self):
        return f"csv-{self.screener}-v1"


THEMES = {
    "trend-pullback-scorecard": Theme(
        "trend-pullback", "Trend & Pullback Scorecard",
        "Prioritises orderly pullbacks near the 50 DMA within an established uptrend.",
        ("Pullback entry", "Controlled returns", "RSI in trend", "MACD confirmation", "Liquidity / volume", "Trend alignment"),
        (19, 12, 8, 11, 10, 18, 5, 4, 4, 4, 2, 2, 1),
    ),
    "tight-base-scorecard": Theme(
        "tight-base", "Tight Base Scorecard",
        "Prioritises small recent price moves, contracting volume and support near the 50 DMA.",
        ("Price compression", "Base drift", "RSI in base", "Momentum stability", "Volume contraction", "Base support"),
        (24, 9, 7, 7, 17, 14, 5, 4, 4, 4, 2, 2, 1),
    ),
    "base-reclaim-scorecard": Theme(
        "base-reclaim", "Base & Reclaim Scorecard",
        "Prioritises early 50 DMA reclaims after a drawdown, confirmed by momentum and cash generation.",
        ("Base depth", "Rebound confirmation", "Reclaim RSI", "Momentum repair", "Reclaim participation", "Moving-average reclaim"),
        (14, 13, 8, 15, 10, 14, 4, 6, 4, 6, 2, 3, 1),
    ),
}


def band(label, share, expression, keys, value, limits, unit="percent"):
    from .csv_scorecard import conditional

    low, start, end, high = limits
    points = 50 if value is None else 100 * max(0, min(1, (value - low) / (start - low), (high - value) / (high - end)))
    low, start, end, high = (f"{x * 100:g}%" if unit == "percent" else f"{x:g}" for x in limits)
    rule = f"Full points from {start} to {end}. Tapers linearly to zero at {low} and {high}. Missing inputs give 50."
    detail = conditional(label, share, expression, keys, rule,
                         "Missing or undefined input. Uses 50 points." if value is None else None, points, value)
    return {**detail, "unit": unit}


def technical_parts(screener, v, parts):
    from .csv_scorecard import difference, divide, scaled

    price, dma50, dma200 = v["current price"], v["dma 50"], v["dma 200"]
    day, week, month = (v[key] for key in ("return over 1day", "return over 1week", "return over 1month"))
    distance = difference(divide(price, dma50), 1)
    ma_gap = difference(divide(dma50, dma200), 1)
    weekly_volume = divide(v["volume 1week average"], v["volume 1month average"])
    distance_keys = ("current price", "dma 50")
    weekly_keys = ("volume 1week average", "volume 1month average")

    if screener == "trend-pullback":
        return {
            "pullback": [band("Entry near the 50 DMA", 1, "Price ÷ 50 DMA − 1", distance_keys, distance, (-.08, 0, .04, .15))],
            "bounce": [
                band("Positive monthly trend", .60, "1-month return", ("return over 1month",), month, (-.10, .03, .16, .35)),
                band("Controlled weekly move", .40, "1-week return", ("return over 1week",), week, (-.10, -.02, .035, .10)),
            ],
            "rsi": [band("Trend RSI", 1, "RSI", ("rsi",), v["rsi"], (37, 50, 61, 74), "number")],
            "volume": [
                {**parts["volume"][0], "share": .65},
                band("Orderly pullback volume", .35, "1-week average volume ÷ 1-month average volume",
                     weekly_keys, weekly_volume, (.25, .65, 1.05, 1.65), "ratio"),
            ],
            "moving_average": [
                scaled("Bullish moving averages", .75, "50 DMA ÷ 200 DMA − 1", ("dma 50", "dma 200"), ma_gap, (-.05, .10), "percent"),
                scaled("Price above long-term support", .25, "Price ÷ 200 DMA − 1", ("current price", "dma 200"),
                       difference(divide(price, dma200), 1), (-.08, .08), "percent"),
            ],
        }

    if screener == "tight-base":
        result = {
            "pullback": [
                scaled(f"Absolute {period} return", share, f"Absolute {period} return", (key,),
                       abs(value) if value is not None else None, bounds, "percent")
                for period, share, key, value, bounds in (
                    ("1-day", .25, "return over 1day", day, (.05, .005)),
                    ("1-week", .45, "return over 1week", week, (.07, .01)),
                    ("1-month", .30, "return over 1month", month, (.14, .025)),
                )
            ],
            "bounce": [band("Stable to slightly rising base", 1, "1-month return", ("return over 1month",), month, (-.10, 0, .05, .16))],
            "rsi": [band("Base RSI", 1, "RSI", ("rsi",), v["rsi"], (38, 49, 61, 70), "number")],
            "macd": [
                band("Stable MACD histogram", .65, "(MACD − signal) ÷ price", ("macd", "macd signal", "current price"),
                     divide(difference(v["macd"], v["macd signal"]), price), (-.018, -.002, .007, .024)),
                {**parts["macd"][1], "share": .35},
            ],
            "volume": [
                {**parts["volume"][0], "share": .35},
                scaled("Weekly volume contraction", .65, "1-week average volume ÷ 1-month average volume",
                       weekly_keys, weekly_volume, (1.25, .65)),
            ],
            "moving_average": [
                band("Base above the 50 DMA", .65, "Price ÷ 50 DMA − 1", distance_keys, distance, (-.08, 0, .06, .18)),
                scaled("Long-term alignment", .35, "50 DMA ÷ 200 DMA − 1", ("dma 50", "dma 200"), ma_gap, (-.08, .06), "percent"),
            ],
        }
        if "channel position" in v:
            result["pullback"] = [
                scaled("Seven-session base width", .50, "(Highest high − Lowest low) ÷ Mean close",
                       ("base width",), v["base width"], (.08, .025), "percent"),
                scaled("Range contraction", .25, "Recent 7-session width ÷ Prior 7-session width",
                       ("base range ratio",), v["base range ratio"], (1, .60)),
                scaled("True-range contraction", .25, "Recent 7-session mean true range ÷ Prior 7-session mean true range",
                       ("base true range ratio",), v["base true range ratio"], (1, .60)),
            ]
            result["volume"][1] = scaled(
                "Base volume contraction", .65, "Base mean volume ÷ Preceding 20-session mean volume",
                ("base volume ratio",), v["base volume ratio"], (.95, .65))
            result["moving_average"][0] = scaled(
                "Close near channel support", .65, "(Close − Channel low) ÷ (Channel high − Channel low)",
                ("channel position", "channel support", "channel resistance"), v["channel position"],
                (CHANNEL_BOTTOM_PERCENT / 100, 0), "percent")
        return result

    drawdown = difference(1, divide(price, v["high price"]))
    recovery = difference(divide(price, v["low price"]), 1)
    return {
        "pullback": [
            band("Drawdown from 52-week high", .55, "1 − price ÷ 52-week high", ("current price", "high price"), drawdown, (.08, .20, .43, .72)),
            band("Lift from the 52-week low", .45, "Price ÷ 52-week low − 1", ("current price", "low price"), recovery, (-.02, .07, .24, .45)),
        ],
        "bounce": [
            band("Weekly rebound", .70, "1-week return", ("return over 1week",), week, (-.05, .025, .10, .23)),
            band("Daily confirmation", .30, "1-day return", ("return over 1day",), day, (-.05, .005, .035, .10)),
        ],
        "rsi": [band("Reclaim RSI", 1, "RSI", ("rsi",), v["rsi"], (33, 49, 59, 71), "number")],
        "volume": [
            {**parts["volume"][0], "share": .50},
            {**parts["volume"][1], "share": .50},
        ],
        "moving_average": [
            band("Just above the 50 DMA", .75, "Price ÷ 50 DMA − 1", distance_keys, distance, (-.12, .01, .07, .20)),
            scaled("Long-term damage", .25, "50 DMA ÷ 200 DMA − 1", ("dma 50", "dma 200"), ma_gap, (-.35, -.02), "percent"),
        ],
    }

"""Chart-only walk-forward diagnostics for verified series, not a trade simulator.

Caller supplies same-basis, contiguous, split-adjusted daily bars. A decision
uses only completed sessions through its date; entry is next session open.
Current-universe samples are subject to survivorship/selection bias.
"""
from statistics import mean, median

from .og_chart_advice import CHANNEL_HISTORY_SESSIONS
from .og_setup_gate import POLICY, SCANS, chart_gate

HORIZONS = (10, 20, 60)


def replay(series, scans=SCANS):
    samples = {scan: {days: [] for days in HORIZONS} for scan in scans}
    decisions = {scan: {"Fits": 0, "Does not fit": 0, "Unverified": 0} for scan in scans}
    coverage = 0
    for bars in series.values():
        if len(bars) <= CHANNEL_HISTORY_SESSIONS:
            continue
        coverage += 1
        for index in range(CHANNEL_HISTORY_SESSIONS - 1, len(bars) - 1):
            window = bars[index - CHANNEL_HISTORY_SESSIONS + 1:index + 1]
            for scan in scans:
                chart = chart_gate(scan, window)
                decisions[scan][chart["status"]] += 1
                if chart["status"] != "Fits":
                    continue
                entry = bars[index + 1][1][0]
                if entry <= 0:
                    continue
                for days in HORIZONS:
                    if index + days < len(bars):
                        samples[scan][days].append(100 * (bars[index + days][1][3] / entry - 1))
    def aggregate(values):
        return dict(observations=len(values), mean_pct=mean(values) if values else None,
                    median_pct=median(values) if values else None,
                    positive_pct=100 * sum(v > 0 for v in values) / len(values) if values else None)
    return dict(policy=POLICY, scope="chart_only", series_with_history=coverage,
                decisions=decisions, returns={scan: {str(days): aggregate(values)
                                                     for days, values in horizons.items()}
                                             for scan, horizons in samples.items()},
                limitations="Current-universe bias; repeated signals may overlap. No historical query/market-cap filter, transaction costs or risk exits.")

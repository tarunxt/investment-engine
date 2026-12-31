"""Progress for one frozen India chart capture, without retaining raw candles."""

from collections import Counter
from dataclasses import dataclass, field

from .og_chart_advice import (
    BASE_RECLAIM, CHANNEL_HISTORY_SESSIONS, TIGHT_BASE, eligible_tight_base_channel, exceeds_tight_base_width,
    tight_base, tight_base_channel,
)
from .og_setup_gate import TREND_PULLBACK, chart_gate, verified_reclaim_rejection, verified_trend_rejection

BATCH_SIZE = 100


@dataclass
class ChartRecovery:
    decisions: dict = field(default_factory=dict)
    selected: set = field(default_factory=set)
    batches: int = 0
    batch_size: int = 0

    @classmethod
    def restore(cls, state, charts):
        if state is None:
            return cls(decisions={listing: {"chart": chart} for listing, chart in charts.items()})
        return cls(state["decisions"], set(state["selected"]), state["batches"])

    def snapshot(self):
        return {"decisions": self.decisions, "selected": sorted(self.selected), "batches": self.batches}

    def next_batch(self, missing, priority):
        untried = missing.keys() - self.selected
        if not untried:
            self.selected.clear()
            untried = missing.keys()
        ordered = sorted(untried, key=lambda key: (priority.get(key, len(priority)), key))
        batch = {key: missing[key] for key in ordered[:BATCH_SIZE]}
        self.selected.update(batch)
        self.batch_size = len(batch)
        self.batches += bool(batch)
        return batch

    def record_windows(self, windows, setup, *, recover=False):
        reject = {BASE_RECLAIM: verified_reclaim_rejection}
        if recover:
            reject[TREND_PULLBACK] = verified_trend_rejection
        for listing, observation in windows.items():
            bars = observation["bars"]
            if setup:
                gate = chart_gate(setup, bars)
                if gate["status"] == "Fits":
                    chart = tight_base_channel(bars) if setup == TIGHT_BASE else gate
                    self.save_chart(listing, observation, {**chart, "setup_chart": gate})
                    continue
                if gate["status"] != "Unverified":
                    self.decisions[listing] = {"reasons": gate["reasons"]}
                    continue
                if setup in reject and len(bars) < CHANNEL_HISTORY_SESSIONS:
                    if rejection := reject[setup](bars):
                        self.decisions[listing] = {**rejection, "action_sources": [
                            {"url": url} for url in observation.get("action_sources", ())]}
                if setup != TIGHT_BASE or len(bars) >= CHANNEL_HISTORY_SESSIONS:
                    continue
            chart = tight_base_channel(bars)
            if chart is None:
                if len(bars) < CHANNEL_HISTORY_SESSIONS and (
                    exceeds_tight_base_width(bars) or tight_base(bars)["status"] in {"Partial", "Does not fit"}
                ):
                    self.decisions[listing] = {"short_rejection": True}
            elif eligible_tight_base_channel(chart):
                self.save_chart(listing, observation, chart)
            else:
                self.decisions[listing] = {}

    def save_chart(self, listing, observation, chart):
        self.decisions[listing] = {"chart": {**chart, "listing": listing,
                                           **{key: value for key, value in observation.items() if key != "bars"}}}

    def coverage(self, identities, excluded, setup):
        decisions = {key: value for key, value in self.decisions.items() if key in identities}
        charts = {key: value["chart"] for key, value in decisions.items() if "chart" in value}
        unresolved = identities.keys() - decisions.keys()
        coverage = {"candidates": len(identities) + excluded, "qualified": len(charts), "unverified": len(unresolved)}
        if setup:
            coverage.update(rejected_reasons=dict(Counter(reason for value in decisions.values()
                                                          for reason in value.get("reasons", ()))))
        for field, status in (("verified_short_window_rejections", "short_rejection"), ("history_ineligible", "too_new")):
            if count := sum(status in value for value in decisions.values()):
                coverage[field] = count
        if excluded:
            coverage["excluded"] = excluded
        if self.batches:
            coverage["recovery_batch"] = {"size": self.batch_size, "batches": self.batches,
                                          "remaining_in_sweep": len(unresolved - self.selected)}
        return charts, coverage, unresolved

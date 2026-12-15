from datetime import date
from typing import Literal

from pydantic import BaseModel, FiniteFloat

Range = Literal["7d", "30d", "3mo", "6mo", "1y"]
ObservationSource = Literal["broker", "estimate", "reconstructed"]


class PnlDay(BaseModel):
    day: date
    pnl: FiniteFloat | None = None
    cumulative: FiniteFloat | None = None
    source: ObservationSource | None = None
    market_value: FiniteFloat | None = None
    value_source: ObservationSource | None = None
    return_pct: FiniteFloat | None = None
    cumulative_pct: FiniteFloat | None = None


class IndexOption(BaseModel):
    key: str
    name: str
    symbol: str


class PnlBenchmark(BaseModel):
    key: str
    status: Literal["ready", "pending", "unavailable"]
    points: dict[date, FiniteFloat]


class PnlHistory(BaseModel):
    start: date
    end: date
    days: list[PnlDay]
    total: FiniteFloat | None
    broker_sessions: int
    estimated_sessions: int
    options: list[IndexOption]
    benchmarks: list[PnlBenchmark]
    total_return_pct: FiniteFloat | None = None
    return_sessions: int = 0
    backfilled_sessions: int = 0
    value_sessions: int = 0
    backfill_status: Literal["queued", "running", "complete", "partial", "failed"] | None = None
    backfill_message: str | None = None
    backfill_start: date | None = None
    backfill_end: date | None = None


class PnlBackfillRequest(BaseModel):
    start: date
    end: date
    automatic: bool = False

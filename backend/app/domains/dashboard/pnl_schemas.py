from datetime import date
from typing import Literal

from pydantic import BaseModel, FiniteFloat

Range = Literal["7d", "30d", "3mo", "6mo", "1y"]
ObservationSource = Literal["broker", "estimate"]


class PnlDay(BaseModel):
    day: date
    pnl: FiniteFloat | None = None
    cumulative: FiniteFloat | None = None
    source: ObservationSource | None = None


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

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat

Market = Literal["india", "us"]
Benchmark = Literal["nifty", "sensex", "nasdaq", "sp500", "dow", "nifty500", "bank", "fmcg", "it", "auto", "pharma", "metal", "energy", "infra", "psubank", "realty", "media", "nasdaq100", "russell2000", "nyse", "sp500it", "sp500finance", "sp500energy", "sp500health"]


class DashboardSectionMeta(BaseModel):
    status: Literal["ok", "unavailable"]
    duration_ms: float = Field(ge=0)
    fresh_at: datetime | None = None
    error: str | None = None


class DashboardFxRate(BaseModel):
    pair: Literal["USD/INR"] = "USD/INR"
    value: float | None = None
    source: str | None = None
    as_of: datetime | None = None
    age_seconds: int | None = Field(default=None, ge=0)
    stale_after_seconds: int = Field(gt=0)
    status: Literal["valid", "stale", "unavailable"]


class DashboardHistoryPoint(BaseModel):
    captured_at: datetime
    value: float


class DashboardPortfolioHistory(BaseModel):
    india: list[DashboardHistoryPoint] = Field(default_factory=list, max_length=400)
    indmoney: list[DashboardHistoryPoint] = Field(default_factory=list, max_length=400)
    bullpen: list[DashboardHistoryPoint] = Field(default_factory=list, max_length=400)
    combined: list[DashboardHistoryPoint] = Field(default_factory=list, max_length=400)


class DashboardHolding(BaseModel):
    symbol: str
    company_name: str | None = None
    current_value: float = 0
    invested_value: float = 0
    pnl: float = 0
    pnl_percent: float = 0
    weight_percent: float | None = None


class DashboardZerodhaSnapshot(BaseModel):
    snapshot_date: date
    captured_at: datetime
    source: str
    holdings_count: int
    holdings_market_value: float
    holdings_invested_value: float | None
    holdings_pnl: float
    holdings_day_change_value: float
    available_margin: float
    top_holdings: list[DashboardHolding] = Field(max_length=4)
    history: list[DashboardHistoryPoint] = Field(max_length=12)


class DashboardZerodhaSection(BaseModel):
    connected: bool
    login_time: datetime | None = None
    expires_at: datetime | None = None
    snapshot: DashboardZerodhaSnapshot | None = None


class DashboardIndMoneySnapshot(BaseModel):
    snapshot_date: date
    captured_at: datetime
    source: str
    parse_status: str
    holdings_count: int
    wallet_balance: float | None = None
    current_value: float | None = None
    invested_value: float | None = None
    day_return_value: float | None = None
    day_return_percent: float | None = None
    total_return_value: float | None = None
    total_return_percent: float | None = None
    top_holdings: list[DashboardHolding] = Field(max_length=4)
    history: list[DashboardHistoryPoint] = Field(max_length=12)


class DashboardIndMoneySection(BaseModel):
    snapshot: DashboardIndMoneySnapshot | None = None


class DashboardBullpenSection(BaseModel):
    active_count: int = 0
    claimable_count: int = 0
    claimable_value: float = 0
    cash_balance: float | None = None
    total_value: float | None = None
    unrealized_pnl: float | None = None
    wallet_value: float | None = None
    fetched_at: datetime | None = None
    source: Literal["redis-cache"] = "redis-cache"


class DashboardSummaryResponse(BaseModel):
    schema_version: Literal[1] = 1
    generated_at: datetime
    usd_inr_rate: float | None = None
    usd_inr_source: str | None = None
    usd_inr_as_of: datetime | None = None
    usd_inr_age_seconds: int | None = Field(default=None, ge=0)
    usd_inr_status: Literal["valid", "stale", "unavailable"] = "unavailable"
    fx: DashboardFxRate
    zerodha: DashboardZerodhaSection | None = None
    indmoney_us: DashboardIndMoneySection | None = None
    bullpen: DashboardBullpenSection | None = None
    portfolio_history: DashboardPortfolioHistory = Field(
        default_factory=DashboardPortfolioHistory
    )
    sections: dict[str, DashboardSectionMeta]


class DashboardMover(BaseModel):
    symbol: str
    name: str
    exchange: str
    change_pct: FiniteFloat


class DashboardPortfolioRevisions(BaseModel):
    kite_captured_at: datetime | None = None
    indmoney_snapshot_id: int | None = None


class DashboardMovers(BaseModel):
    captured_at: datetime
    gainers: list[DashboardMover] = Field(max_length=5)
    losers: list[DashboardMover] = Field(max_length=5)
    missing_changes: int = Field(ge=0)
    partial_holdings: bool


class DashboardUsPortfolioEstimate(BaseModel):
    snapshot_id: int = Field(gt=0)
    quantities_captured_at: datetime
    holdings_count: int = Field(gt=0)
    priced_count: int = Field(ge=0)
    market_value: FiniteFloat | None = None
    first_price_at: datetime | None = None
    last_price_at: datetime | None = None
    price_sources: list[Literal["yahoo_finance", "imported"]] = Field(default_factory=list)


class DashboardUsPriceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(pattern=r"^[A-Z0-9][A-Z0-9./-]{0,23}$")
    last_price: FiniteFloat = Field(gt=0)
    previous_close: FiniteFloat = Field(gt=0)
    traded_at: AwareDatetime


class DashboardUsPriceBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: int = Field(gt=0)
    prices: list[DashboardUsPriceInput] = Field(min_length=1, max_length=1000)


class DashboardSessionPerformance(BaseModel):
    day: date
    basis: Literal["close", "intraday"] = "close"
    portfolio_pct: FiniteFloat | None = None
    portfolio_day_pnl: FiniteFloat | None = None
    portfolio_captured_at: datetime | None = None
    benchmarks: dict[Benchmark, FiniteFloat] = Field(default_factory=dict)
    us_estimate: DashboardUsPortfolioEstimate | None = None


class DashboardPerformanceResponse(BaseModel):
    market: Market
    movers: DashboardMovers | None
    sessions: list[DashboardSessionPerformance] = Field(max_length=30)
    benchmark_status: Literal["pending", "ready", "unavailable"]


DashboardLiveSource = Literal["kite", "upstox", "alpaca_iex", "yahoo_finance"]


class DashboardLiveIndex(BaseModel):
    level: FiniteFloat
    change_pct: FiniteFloat | None = None
    as_of: AwareDatetime
    source: DashboardLiveSource


class DashboardLiveHolding(BaseModel):
    symbol: str
    exchange: str = ""
    quantity: FiniteFloat | None = None
    pending_quantity: FiniteFloat | None = None
    average: FiniteFloat | None = None
    price: FiniteFloat | None = None
    cost: FiniteFloat | None = None
    value: FiniteFloat | None = None
    pnl: FiniteFloat | None = None
    day_pnl: FiniteFloat | None = None
    day_pct: FiniteFloat | None = None
    as_of: AwareDatetime | None = None
    source: DashboardLiveSource | None = None


class DashboardLivePortfolio(BaseModel):
    as_of: AwareDatetime
    sources: list[DashboardLiveSource]
    market_value: FiniteFloat | None = None
    day_pnl: FiniteFloat | None = None
    day_pct: FiniteFloat | None = None
    partial_day_pnl: FiniteFloat | None = None
    partial_day_pct: FiniteFloat | None = None
    total_pnl: FiniteFloat | None = None
    total_pct: FiniteFloat | None = None
    holdings_as_of: AwareDatetime | None = None
    movers: DashboardMovers | None = None
    holdings: list[DashboardLiveHolding] | None = None


class DashboardLiveData(BaseModel):
    # Collection timestamp is distinct from each provider's observation time.
    refreshed_at: AwareDatetime | None = None
    refresh_lane: Literal["dedicated", "fallback"] | None = None
    indices: dict[Benchmark, DashboardLiveIndex] = Field(default_factory=dict)
    portfolio: DashboardLivePortfolio | None = None
    portfolio_status: Literal["waiting", "ready", "reconnect_kite", "import_holdings"] = "waiting"


class DashboardLivePerformance(DashboardLiveData):
    day: date | None = None
    market_open: bool = False
    regular_close: bool = False
    portfolio_intraday: bool = False
    checked_at: AwareDatetime

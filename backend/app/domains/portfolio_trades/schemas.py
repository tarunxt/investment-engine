from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Market = Literal["india", "us"]
Portfolio = Literal["india", "indmoney_us"]
Symbol = Annotated[str, Field(pattern=r"^[A-Z0-9&._-]{1,64}$")]
Exchange = Literal["NSE", "BSE", "NASDAQ", "NYSE", "NYSEARCA", "NYSEAMERICAN", "US"]
ISIN = Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")]
PositiveDecimal = Annotated[Decimal, Field(gt=0, max_digits=28, decimal_places=12)]


class Fill(BaseModel):
    trade_id: str = Field(min_length=1, max_length=128)
    symbol: Symbol
    exchange: Exchange
    isin: ISIN | None = None
    trade_date: date
    executed_at: datetime | None = None
    broker_order_id: str | None = Field(default=None, min_length=1, max_length=128)
    side: Literal["BUY", "SELL"]
    quantity: PositiveDecimal
    price: PositiveDecimal


class HoldingListing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: Symbol
    exchange: Exchange
    isin: ISIN | None = None
    aliases: list[Annotated[str, Field(pattern=r"^(NSE|BSE):[A-Z0-9&._-]{1,64}$")]] = Field(
        default_factory=list, max_length=4,
    )


class HistoryQuery(BaseModel):
    listings: list[HoldingListing] = Field(min_length=1, max_length=500)


class HistoryFill(BaseModel):
    id: str
    symbol: str
    exchange: str
    trade_date: date
    executed_at: datetime | None
    side: Literal["BUY", "SELL"]
    quantity: float
    price: float
    purchase_score: float | None
    purchase_score_count: int
    buy_screeners: list[str] = Field(default_factory=list)
    buy_signal_sequence: int | None = None
    buy_signal_at: datetime | None = None
    buy_screener_source: Literal["linked_order", "saved_buy_signal"] | None = None


class TradeImport(BaseModel):
    csv: str = Field(min_length=1, max_length=2_000_000)


class ImportResult(BaseModel):
    imported: int
    duplicates: int
    ignored: int

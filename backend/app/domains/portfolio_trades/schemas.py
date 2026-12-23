from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    as_of: datetime | None = None


class PurchaseEvidence(BaseModel):
    purchase_score: float | None = Field(default=None, ge=0, le=100)
    purchase_score_count: int = Field(default=0, ge=0)
    purchase_score_at: datetime | None = None
    buy_screeners: list[str] = Field(default_factory=list)
    buy_signal_sequence: int | None = None
    buy_signal_at: datetime | None = None
    buy_screener_source: Literal["linked_order", "saved_buy_signal", "prior_screener", "approved_basket"] | None = None
    purchase_final_score: float | None = Field(default=None, ge=0, le=100)
    purchase_approval_id: int | None = None
    purchase_workflow_final_id: int | None = None
    purchase_workflow_sequence: int | None = None
    purchase_score_window_days: int | None = None
    purchase_setup: dict | None = None


class ExecutionFill(BaseModel):
    id: str
    symbol: str
    exchange: str
    trade_date: date
    executed_at: datetime | None
    side: Literal["BUY", "SELL"]
    quantity: float
    price: float


class HistoryFill(ExecutionFill, PurchaseEvidence):
    # Raw quantity remains immutable; an adjusted quantity is available only
    # when an owner-scoped holdings snapshot corroborates delivery netting.
    delivery_quantity: float | None = None


class ExecutionCharge(BaseModel):
    receipt_id: int
    source: str
    charge_currency: Literal["INR", "USD"]
    order_charges: Decimal
    order_fill_count: int


class LedgerFill(ExecutionFill):
    charge: ExecutionCharge | None = None


class ExecutionPage(BaseModel):
    rows: list[LedgerFill]
    has_more: bool


class TradeImport(BaseModel):
    csv: str | None = Field(default=None, min_length=1, max_length=2_000_000)
    xlsx: str | None = Field(default=None, min_length=1, max_length=2_666_668)

    @model_validator(mode="after")
    def one_document(self):
        if (self.csv is None) == (self.xlsx is None):
            raise ValueError("Choose a single CSV or Excel trade report")
        return self


class ImportResult(BaseModel):
    imported: int
    duplicates: int
    ignored: int


class ReconciliationIssue(BaseModel):
    key: str
    listing: str | None = None
    reason: str
    held_quantity: Decimal | None = None
    open_quantity: Decimal | None = None
    held_cost: Decimal | None = None
    open_cost: Decimal | None = None
    first_seen: datetime | None = None


class DeliveryNetting(BaseModel):
    listing: str
    isin: str
    session: date
    fifo_average: Decimal
    delivery_average: Decimal
    quantities: dict[str, Decimal]
    fills_sha256: str


class ReconciliationStatus(BaseModel):
    checked_at: datetime
    snapshot_id: int | None = None
    snapshot_at: datetime | None = None
    holding_count: int = 0
    reconciled_count: int = 0
    repaired_executions: int = 0
    issues: list[ReconciliationIssue] = Field(default_factory=list)
    delivery_netting: list[DeliveryNetting] = Field(default_factory=list)

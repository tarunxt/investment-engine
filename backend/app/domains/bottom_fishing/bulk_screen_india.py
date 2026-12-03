"""Evaluate an entitled India closing snapshot without fetching market data."""

from collections import Counter
from datetime import date, datetime, timedelta
from math import isfinite
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from .closing_inputs import ISSUER_FIELDS, SESSION_FIELDS, issuer_values
from .discovery import Discovery, INDEX_SIZES, daily_pattern, passed, proximity, undecided
from .query import compile_query, evaluate as compare, unresolved_fields
from .query_coverage import LABELS, audit, missing_inputs, summarize
from .query_evidence import macd

INDIA = ZoneInfo("Asia/Kolkata")
VENUES = ("NSE", "BSE")
SOURCE = "Cred-X Bulk-data"

Exchange = Literal["NSE", "BSE"]
Symbol = Annotated[str, Field(pattern=r"^[A-Z0-9][A-Z0-9&._-]{0,63}$")]
Isin = Annotated[str, Field(pattern=r"^IN[A-Z0-9]{9}[0-9]$")]
Positive = Annotated[FiniteFloat, Field(strict=True, ge=1e-12, le=1e18)]
Nonnegative = Annotated[FiniteFloat, Field(strict=True, ge=0, le=1e18)]


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Listing(EvidenceModel):
    exchange: Exchange
    symbol: Symbol
    isin: Isin
    series: str = Field(min_length=1, max_length=12)
    name: str = Field(min_length=1, max_length=256)

    @property
    def key(self):
        return f"{self.exchange}:{self.symbol}"


class DailyBar(EvidenceModel):
    session: date
    open: Positive
    high: Positive
    low: Positive
    close: Positive
    volume: Nonnegative | None
    raw_close: Positive | None = None

    @model_validator(mode="after")
    def range_is_coherent(self):
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError("Inconsistent daily price range")
        return self


class Issuer(EvidenceModel):
    basis: Literal["consolidated"]
    published_at: AwareDatetime
    observed_at: AwareDatetime
    values: dict[str, Annotated[FiniteFloat, Field(strict=True)] | str]

    @model_validator(mode="after")
    def validate_filing(self):
        if self.observed_at < self.published_at:
            raise ValueError("Issuer observation predates filing publication")
        if not self.values or self.values.keys() - ISSUER_FIELDS or issuer_values(self.values) != self.values:
            raise ValueError("Expected finite issuer facts for the declared reporting basis")
        return self


class Observation(EvidenceModel):
    exchange: Exchange
    symbol: Symbol
    isin: Isin
    session: date
    price: Positive | None = None
    previous_close: Positive | None = None
    session_volume: Nonnegative | None = None
    discovery_close: Positive | None = None
    market_values: dict[str, Positive] = Field(default_factory=dict)
    issuer: Issuer | None = None
    history_basis: Literal["split_adjusted_to_session"] | None = None
    history: list[DailyBar] = Field(default_factory=list, max_length=400)
    index_membership: dict[Literal["50", "100", "200", "500"], bool] = Field(default_factory=dict)
    tick_size: Positive | None = None

    @property
    def key(self):
        return f"{self.exchange}:{self.symbol}"

    @model_validator(mode="after")
    def validate_history(self):
        if self.market_values.keys() - SESSION_FIELDS:
            raise ValueError("Unknown session-derived field")
        low, high = self.market_values.get("low_52w"), self.market_values.get("high_52w")
        if low is not None and high is not None and low > high:
            raise ValueError("52-week high is below low")
        days = [bar.session for bar in self.history]
        if days and (not self.history_basis or days != sorted(set(days)) or days[-1] >= self.session):
            raise ValueError("History must contain unique earlier sessions on a declared price basis")
        return self


class Snapshot(EvidenceModel):
    schema_version: Literal[1]
    market: Literal["india"]
    session: date
    market_as_of: AwareDatetime
    available_at: AwareDatetime
    source: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    universe: list[Listing] = Field(min_length=2, max_length=15000)
    venue_counts: dict[Exchange, Annotated[int, Field(strict=True, gt=0)]]
    rows: list[Observation] = Field(max_length=15000)
    prior_sessions: list[date] = Field(max_length=400)

    @model_validator(mode="after")
    def validate_snapshot(self):
        day = self.market_as_of.astimezone(INDIA).date()
        if day != self.session or self.available_at < self.market_as_of:
            raise ValueError("India delivery must identify a completed exchange session")
        expected = Counter(listing.exchange for listing in self.universe)
        if set(expected) != set(VENUES) or self.venue_counts != expected:
            raise ValueError("India universe does not reconcile to both venue totals")
        manifest = {listing.key: listing.isin for listing in self.universe}
        if len(manifest) != len(self.universe) or len({row.key for row in self.rows}) != len(self.rows):
            raise ValueError("Duplicate India listing in delivery")
        sessions = set(self.prior_sessions)
        if self.prior_sessions != sorted(sessions) or any(d >= self.session for d in sessions):
            raise ValueError("Invalid India historical session schedule")
        for row in self.rows:
            if row.session != self.session or manifest.get(row.key) != row.isin:
                raise ValueError("India observation does not match its manifest listing and session")
            if any(bar.session not in sessions for bar in row.history):
                raise ValueError("India history includes an undeclared exchange session")
        return self


def _eligible_listings(listings):
    # The current screen represents each ordinary company equity once, preferring NSE EQ.
    by_isin = {}
    for item in sorted(listings, key=lambda listing: (listing.exchange != "NSE", listing.key)):
        ordinary = item.isin.startswith("INE") and item.isin[7:9] == "01"
        if ordinary and (item.exchange != "NSE" or item.series == "EQ"):
            by_isin.setdefault(item.isin, item)
    return list(by_isin.values())


def _values(snapshot, row, macd_days):
    if row is None:
        return {}
    values = {**row.market_values, "price": row.price}
    if row.previous_close is not None and row.price is not None:
        returns = 100 * (row.price / row.previous_close - 1)
        if isfinite(returns):
            values["day_return"] = returns
    filing = row.issuer
    if filing and filing.published_at <= snapshot.market_as_of:
        earliest = snapshot.market_as_of - timedelta(days=7)
        if earliest <= filing.observed_at <= snapshot.available_at:
            values.update(filing.values)
    if row.price is not None and len(macd_days) >= 60:
        raw = {bar.session: bar.raw_close for bar in row.history if bar.raw_close is not None}
        if all(day in raw for day in macd_days):
            values.update(macd([raw[day] for day in macd_days], row.price))
    return values


def _discovery(listing, row, prior_sessions, rules):
    bse = listing.exchange == "BSE"
    flags = {
        f"nifty_{index}_member": 0 if bse else (row.index_membership.get(str(index)) if row else None)
        for index in INDEX_SIZES
    }
    membership = rules.check("universe", **flags, nse_equity=int(not bse), isin_match=1)
    result = dict(universe=membership, liquidity=None, touches=None, rebound=None, proximity=None)
    # The existing support-discovery series are NSE only. Custom rules can leave BSE unknown.
    latest = prior_sessions[-rules.lookback:]
    if bse or row is None or len(latest) != rules.lookback or not row.history:
        return result
    tail = row.history[-rules.lookback:]
    if [bar.session for bar in tail] != latest:
        return result
    bars = [
        dict(low=bar.low, high=bar.high, close=bar.close, volume=bar.volume,
             as_of=bar.session.isoformat())
        for bar in tail
    ]
    pattern, _ = daily_pattern(bars, row.tick_size, listing.isin, membership, rules)
    result.update(pattern)
    result["proximity"] = proximity({**pattern, "close_formula": rules.formulas["proximity"]},
                                    row.discovery_close)
    return result


def evaluate(document, settings, session: date, *, close: datetime | None = None):
    """Decide the canonical manifest. An unresolved query or setup keeps it review-only."""
    snapshot = Snapshot.model_validate(document)
    if snapshot.session != session or (close is not None and snapshot.market_as_of != close):
        raise ValueError("India snapshot does not match the requested closing edition")
    listings = _eligible_listings(snapshot.universe)
    if not listings:
        raise ValueError("India snapshot has no actionable ordinary equities")
    root = compile_query(settings["screen_query"])
    rules = Discovery.model_validate(settings.get("discovery", {}))
    latest_results = settings.get("latest_results", False)
    expected_quarter = (session.replace(month=(session.month - 1) // 3 * 3 + 1, day=1)
                        - timedelta(days=1)).strftime("%b %Y")
    observations = {row.key: row for row in snapshot.rows}
    macd_start = session - timedelta(days=370)
    macd_days = [day for day in snapshot.prior_sessions if day >= macd_start]
    available_at = snapshot.available_at.isoformat()
    report = dict(
        source=SOURCE, provider=snapshot.source, at=available_at, issuer_evidence_as_of=available_at,
        rows=[], universe_size=len(listings), minimum=rules.minimum, closing_edition=True,
    )
    rejected, pending = set(), {}
    discovery_counts = Counter(qualified=0, rejected=0, unresolved=0)
    for listing in listings:
        row = observations.get(listing.key)
        values = _values(snapshot, row, macd_days)
        decision = compare(root, values)
        if latest_results and decision is not False and values.get("quarter") != expected_quarter:
            decision = False if values.get("quarter") else None
        if decision is False:
            rejected.add(listing.key)
            continue
        if decision is None:
            pending[listing.key] = {
                "missing": missing_inputs(unresolved_fields(root, values), values, latest_results),
                "reason": "required_evidence_missing",
            }
            continue
        flags = _discovery(listing, row, snapshot.prior_sessions, rules)
        qualified = passed(flags, rules.minimum)
        outcome = "qualified" if qualified else "unresolved" if undecided(flags, rules.minimum) else "rejected"
        discovery_counts[outcome] += 1
        report["rows"].append(
            dict(symbol=listing.symbol, exchange=listing.exchange, isin=listing.isin, name=listing.name,
                 series=listing.series, close=values.get("price"),
                 session_volume=row.session_volume if row else None,
                 columns={label: values[field] for field, label in LABELS.items() if values.get(field) is not None},
                 identity_matches=True, qualified=qualified, **flags)
        )
    summarize(report, pending)
    audit(report, rejected)
    report.pop("pending_inputs")
    report.pop("query_rejected")
    report["discovery_coverage"] = dict(discovery_counts)
    report["discovery_undecided"] = discovery_counts["unresolved"]
    if discovery_counts["unresolved"]:
        report["reason_counts"]["discovery_evidence_missing"] = discovery_counts["unresolved"]
        report["complete"] = False
    report["qualified"] = discovery_counts["qualified"]
    return report

"""Combined private editions. V1 remains the canonical Indian market table contract."""

from datetime import date, time
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, HttpUrl, TypeAdapter, model_validator

from .market_review_schema import Edition, Impact, IST, StrictModel, Text

EditionSlot = Literal["morning", "evening"]
SEVERITY = ("Urgent", "High", "Watch", "Information")
US_GROUPS = ("indices", "macro", "global", "sectors", "stocks", "risks", "watchlist")


class Observation(StrictModel):
    impact: Impact | None = None
    subject: Text
    fact: Text
    interpretation: Text
    uncertainty: Text
    as_of: AwareDatetime
    sources: list[HttpUrl] = Field(min_length=1, max_length=8)


class PortfolioItem(Observation):
    severity: Literal["Urgent", "High", "Watch", "Information"]
    # Optional editorial assessment. Existing context observations and old editions
    # do not carry it; never infer immateriality from a missing impact or severity.
    materiality: Literal["material", "immaterial", "unresolved"] | None = None
    materiality_reason: Text | None = None

    @model_validator(mode="after")
    def validate_materiality(self):
        if (self.materiality is None) != (self.materiality_reason is None):
            raise ValueError("Materiality requires an explicit reason and classification")
        if self.materiality == "immaterial" and self.severity in ("Urgent", "High"):
            raise ValueError("High or urgent stored observations must remain visible")
        return self


class Feed(StrictModel):
    status: Text
    as_of: AwareDatetime | None
    detail: Text


class PartialCheck(StrictModel):
    sources: list[HttpUrl] = Field(min_length=1, max_length=12)
    gap: Text


class Portfolio(StrictModel):
    captured_at: AwareDatetime | None
    freshness: Literal["current", "stale", "unavailable"]
    holdings_count: int | None = Field(ge=0)
    listings: list[Text]
    # Per-listing evidence of issuer/regulator/news checks, including quiet issuers.
    checked: dict[str, list[HttpUrl]]
    partial_checks: dict[str, PartialCheck] = Field(default_factory=dict)
    coverage: Literal["verified", "partial", "unassessed"]
    coverage_note: Text
    notifications: Feed
    threats: Feed
    items: list[PortfolioItem]

    @model_validator(mode="after")
    def validate_membership(self):
        listings = set(self.listings)
        if (len(listings) != len(self.listings) or not set(self.checked) <= listings
                or not set(self.partial_checks) <= listings
                or set(self.checked) & set(self.partial_checks)):
            raise ValueError("Coverage must match unique saved listings")
        if any(not refs for refs in self.checked.values()) or any(
            i.subject not in listings for i in self.items
        ):
            raise ValueError(
                "A checked holding requires evidence and every item must belong to a saved listing"
            )
        if (
            self.holdings_count is not None
            and len(listings) > self.holdings_count
            or (self.captured_at is None) != (self.freshness == "unavailable")
        ):
            raise ValueError("Inconsistent holdings snapshot")
        if self.coverage == "verified" and (
            self.freshness != "current"
            or self.holdings_count != len(listings)
            or set(self.checked) != listings
            or self.notifications.as_of is None
            or self.threats.as_of is None
            or self.threats.status != "completed"
            or self.notifications.status != "checked"
        ):
            raise ValueError(
                "Complete coverage requires current reconciled membership, checked sources and feeds"
            )
        return self


class Portfolios(StrictModel):
    india: Portfolio
    us: Portfolio


class USMarket(StrictModel):
    session: date
    context: Text
    context_impact: Impact | None = None
    section_impacts: dict[str, Impact] = Field(default_factory=dict)
    sections: dict[str, list[Observation]]
    gaps: dict[str, Text]

    @model_validator(mode="after")
    def validate_sections(self):
        if not self.section_impacts.keys() <= set(US_GROUPS):
            raise ValueError("Impact labels must reference existing US sections")
        if set(self.sections) != set(US_GROUPS) or set(self.gaps) != {
            k for k, v in self.sections.items() if not v
        }:
            raise ValueError(
                "Every US section requires evidence or a named coverage gap"
            )
        return self


class CombinedEdition(StrictModel):
    version: Literal[2]
    date: date
    slot: EditionSlot
    cutoff: AwareDatetime
    portfolios: Portfolios
    india: Edition
    us: USMarket

    @model_validator(mode="after")
    def validate_cutoff(self):
        local = self.cutoff.astimezone(IST)
        if local.date() != self.date or local.time() != time(
            6 if self.slot == "morning" else 18
        ):
            raise ValueError(
                "Use the exact scheduled IST date and cutoff for this slot"
            )
        if (
            self.india.date != self.date
            or self.india.cutoff != self.cutoff
            or self.us.session > self.date
        ):
            raise ValueError("Market sections disagree with edition cutoff")
        dates = [r.as_of for rows in self.us.sections.values() for r in rows]
        for p in (self.portfolios.india, self.portfolios.us):
            dates.extend([p.captured_at, p.notifications.as_of, p.threats.as_of])
            dates.extend(i.as_of for i in p.items)
        if any(d and d > self.cutoff for d in dates):
            raise ValueError("Evidence exceeds edition cutoff")
        return self


Reports = TypeAdapter(
    Annotated[Edition | CombinedEdition, Field(discriminator="version")]
)


def slot_for(report):
    if isinstance(report, CombinedEdition):
        return report.slot
    return "early" if report.cutoff.astimezone(IST).hour < 6 else "daily"


def receipt_key(day, slot):
    return str(day) if slot == "daily" else f"{day}.{slot}"


def grant_digest(day, slot, key):
    return sha256(
        f"cred-x:market-review:v2:{day}:{slot}:{key}".encode("ascii")
    ).hexdigest()

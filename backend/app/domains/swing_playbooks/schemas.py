from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

HORIZON = "1 week–3 months"
PLAYBOOKS = frozenset({"Momentum", "Base Breakout", "Reversal"})

Amount = Annotated[float, Field(ge=0, le=10_000_000_000, allow_inf_nan=False)]
Share = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
Listing = Annotated[str, Field(pattern=r"^(NSE|BSE):[A-Z0-9&._-]{1,48}$")]
Stop = Annotated[float, Field(gt=0, le=10_000_000_000, allow_inf_nan=False)]


class RiskBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cashFloor: Amount
    maxIssuerValue: Amount
    maxSectorValue: Amount
    maxTotalRisk: Amount
    maxTradeRisk: Amount
    shares: dict[str, Share] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def validate_budget(self):
        if self.shares.keys() != PLAYBOOKS or abs(sum(self.shares.values()) - 100) >= 0.0001:
            raise ValueError("The three playbook risk shares must total 100%.")
        if self.maxTradeRisk > self.maxTotalRisk:
            raise ValueError("Maximum trade risk must fit within total portfolio risk.")
        return self


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(default=0, ge=0)
    horizon: Literal["1 week–3 months"] = HORIZON
    riskBudget: RiskBudget | None = None
    holdingStops: dict[Listing, Stop] = Field(default_factory=dict, max_length=500)
    evidenceReview: bool = True


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settingsRevision: int | None = Field(default=None, ge=0)


class RunSummary(BaseModel):
    id: str
    status: Literal["queued", "running", "completed", "failed"]
    stage: str
    createdAt: datetime
    updatedAt: datetime
    cutoff: datetime
    settings: Settings
    summary: dict | None
    error: str | None


class RunDetail(RunSummary):
    result: dict | None


class RunHistory(BaseModel):
    runs: list[RunSummary]


class Capabilities(BaseModel):
    universe: str = "Verified Screener.in India intake"
    prices: str = "Verified daily exchange history"
    portfolio: str = "Zerodha holdings and delivery cash"
    quotes: str = "Zerodha executable quote evidence"
    evidence: str = "Shortlisted issuer disclosures"
    orderSubmission: Literal[False] = False


class Bootstrap(BaseModel):
    settings: Settings
    latestRun: RunDetail | None
    capabilities: Capabilities

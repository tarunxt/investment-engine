"""Edition contract shared by the ChatGPT publisher and the read-only dashboard."""
from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_validator

IST = ZoneInfo("Asia/Kolkata")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
Impact = Literal["Bullish", "Bearish", "Neutral", "Mixed", "Unclassified"]
SECTORS = ("Banks", "NBFCs", "IT", "Pharma", "FMCG", "Auto", "Metals", "Oil & Gas", "Power",
           "Capital Goods", "Defence", "Infra", "Realty", "Chemicals", "Telecom", "Renewables", "Sugar", "Travel")
RATINGS = {"Strong Positive", "Positive", "Neutral", "Cautious", "Negative"}
COLUMNS = {
    "indices": ["Index", "Close · fact", "Change % · fact"],
    "flows": ["Period", "FII net ₹ crore · fact", "DII net ₹ crore · fact"],
    "macro": ["Indicator", "Reading · fact", "Market expectation", "India impact · inference"],
    "global": ["Market / event", "Fact", "Market expectation", "India impact · inference"],
    "events": ["When · IST", "Event", "India relevance", "Evidence type"],
    "levels": ["Index", "Support", "Resistance", "Breakout", "Breakdown"],
    "sectors": ["Sector", "Rating · inference", "Catalyst", "Main risk", "Stocks"],
    "stocks": ["Stock", "Development · fact", "Why it matters", "Bias", "Short-term impact"],
    "situations": ["Setup", "Stock / theme", "Evidence", "Risk / trigger"],
    "derivatives": ["Contract / expiry", "Metric", "Verified observation", "Interpretation"],
    "risks": ["Risk", "Escalation trigger", "Most exposed"],
    "watchlist": ["Theme / Stock", "Why on watch", "Bias", "Trigger", "Main risk"],
    "dashboard": ["Indicator", "View / level", "Reason / trigger"],
}
INDICES = {"Nifty 50", "Sensex", "Bank Nifty", "Midcap 100", "Smallcap 100"}
DASHBOARD = {"Largecaps", "Midcaps", "Smallcaps", "Banks", "NBFCs", "IT", "Pharma", "FMCG",
             "Metals", "Top themes", "Top risks", "Nifty level", "Bank Nifty level", "Macro variable"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(StrictModel):
    publisher: Text
    title: Text
    url: HttpUrl
    as_of: Text


class Row(StrictModel):
    impact: Impact | None = None
    cells: list[Text] = Field(min_length=2, max_length=6)
    sources: list[Annotated[int, Field(ge=1)]] = Field(max_length=12)


class Breadth(StrictModel):
    impact: Impact | None = None
    scope: Text
    advances: int | None = Field(ge=0)
    declines: int | None = Field(ge=0)
    sources: list[Annotated[int, Field(ge=1)]] = Field(min_length=1, max_length=12)


class Edition(StrictModel):
    version: Literal[1]
    date: date
    cutoff: AwareDatetime
    session: date
    bias: Literal["Bullish", "Neutral", "Cautious", "Bearish"]
    character: Text
    participation: Text
    fact: Text
    expectation: Text
    inference: Text
    breadth: Breadth
    headline_impacts: dict[Literal["character", "participation", "fact", "expectation", "inference"], Impact] = Field(default_factory=dict)
    section_impacts: dict[str, Impact] = Field(default_factory=dict)
    sources: list[Evidence] = Field(min_length=1, max_length=100)
    sections: dict[str, list[Row]]

    @model_validator(mode="after")
    def check_edition(self):
        if self.cutoff.astimezone(IST).date() != self.date or self.session > self.date:
            raise ValueError("Cutoff and cash session must match the edition's IST timeline")
        if not self.section_impacts.keys() <= COLUMNS.keys():
            raise ValueError("Impact labels must reference existing sections")
        if self.sections.keys() != COLUMNS.keys():
            raise ValueError("Provide every section listed in COLUMNS exactly once")
        refs = list(self.breadth.sources)
        for section, rows in self.sections.items():
            if not 1 <= len(rows) <= 60:
                raise ValueError(f"{section} requires 1–60 rows")
            for row in rows:
                if len(row.cells) != len(COLUMNS[section]):
                    raise ValueError(f"Wrong number of cells in {section}")
                if not row.sources and not any("unavailable" in cell.lower() for cell in row.cells):
                    raise ValueError(f"Missing evidence in {section}")
                refs.extend(row.sources)
        if any(ref > len(self.sources) for ref in refs):
            raise ValueError("Source number outside the evidence list")
        for key, required in (("indices", INDICES), ("levels", {"Nifty 50", "Bank Nifty"}),
                              ("sectors", set(SECTORS)), ("dashboard", DASHBOARD)):
            labels = [row.cells[0] for row in self.sections[key]]
            if set(labels) != required or len(labels) != len(required):
                raise ValueError(f"Invalid or missing {key} labels")
        if any(row.cells[1] not in RATINGS for row in self.sections["sectors"]):
            raise ValueError("Unknown sector rating")
        if not 5 <= len(self.sections["risks"]) <= 10:
            raise ValueError("Provide 5–10 ranked risks")
        return self

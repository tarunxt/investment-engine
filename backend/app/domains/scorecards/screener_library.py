"""Shared, account-owned Stage 2 screener definitions and per-strategy membership."""
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domains.auth.dependencies import get_current_user
from app.domains.bottom_fishing import store
from app.domains.bottom_fishing.upstox_runs import owner_access as upstox_owner_access
from app.domains.bottom_fishing.query import FIELDS, compile_query
from app.infrastructure.database.session import get_async_db
from .csv_import_format import CSV_NAME, CSV_SCREENER
from . import screener_queries

router = APIRouter(prefix="/runs/scorecards/india/screeners", tags=["equity-screeners"])
us_router = APIRouter(prefix="/runs/scorecards/indmoney_us/screeners", tags=["equity-screeners"])
screener_queries.register(router)
screener_queries.register(us_router, "us")
ACTION = "india.screener_library.v1"
US_ACTION = "indmoney_us.screener_library.v1"
BULK_SCREENER = "bottom-bulk"
BULK_NAME = "Bottom Fishing Screener 2"
UPSTOX_SCREENER = "bottom-upstox"
CSV_CARD = dict(id=CSV_SCREENER, name=CSV_NAME)
US_OG_SCREENERS = ("swing", *screener_queries.NAMES)
BUILTINS = [
    dict(id="swing", name="Swing Scan", summary="Find Indian swing-trade contenders using the configured research models and prompts."),
    dict(id="bottom", name="Bottom Fishing Screen", summary="Screen NSE and BSE equities with your saved query and inspect the bottom-fishing discovery filters."),
    dict(id=BULK_SCREENER, name=BULK_NAME, summary="Screen NSE and BSE equities using approved bulk closing evidence."),
    dict(id=UPSTOX_SCREENER, name="Bottom Fishing (Upstox)",
         summary="Run your saved Bottom Fishing query on demand using Upstox data."),
    dict(**CSV_CARD, summary="Import NSE and BSE candidates and their parameters from Screener.in, Chartink or another CSV export."),
    *(dict(id=key, name=name, summary=summary) for key, (name, summary) in screener_queries.PLAYBOOKS.items()),
]
Strategy = Literal["og", "bfs"]
STRATEGIES = ("og", "bfs")
CustomId = Annotated[str, Field(pattern=r"^custom-[a-f0-9]{32}$")]
RunnableScreener = Literal["bottom-upstox"] | CustomId
ScreenerId = Literal["swing", "bottom", "bottom-bulk"] | screener_queries.ScanId | RunnableScreener


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=320)
    query: str = Field(min_length=1, max_length=4000)
    latest_results: bool = False

    @field_validator("query")
    @classmethod
    def valid_query(cls, query):
        compile_query(query)
        return query


class AddScreener(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy: Strategy
    version: int = Field(ge=0)
    existing: ScreenerId | None = None
    definition: Definition | None = None

    @model_validator(mode="after")
    def one_source(self):
        if bool(self.existing) == bool(self.definition):
            raise ValueError("Choose one existing screener or enter a new definition.")
        return self


class AddUsScreener(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy: Strategy
    version: int = Field(ge=0)
    existing: Literal["swing", "bottom", "bottom-bulk"] | screener_queries.ScanId

    @model_validator(mode="after")
    def available_for_strategy(self):
        if self.strategy != "og" and self.existing not in (CSV_SCREENER, "bottom", BULK_SCREENER):
            raise ValueError("This screener is unavailable in the selected US strategy.")
        return self


class RemoveCsv(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy: Strategy
    version: int = Field(ge=0)


class RemoveScreener(RemoveCsv):
    id: ScreenerId


def us_standalone(strategy, key):
    return key == BULK_SCREENER or (strategy == "bfs" and key == "bottom")


def csv_defaults(data):
    assigned = data["assigned"]
    removed = set(data.get("csv_removed", []))
    for strategy in dict.fromkeys((*STRATEGIES, *assigned)):
        ids = assigned.setdefault(strategy, [])
        if strategy not in removed and CSV_SCREENER not in ids:
            ids.append(CSV_SCREENER)
    return data


def readd_csv(data, strategy, key):
    if key == CSV_SCREENER and strategy in data.get("csv_removed", []):
        data["csv_removed"].remove(strategy)


async def read_us_library(db, owner):
    version, data = await store.latest(db, owner, US_ACTION, {"assigned": {"og": ["swing", "bottom"], "bfs": []}})
    csv_defaults(data)
    if not data.get("og_parity"):
        data["assigned"]["og"] = list(US_OG_SCREENERS)
        data["og_parity"] = True
        data["csv_removed"] = [strategy for strategy in data.get("csv_removed", []) if strategy != "og"]
    return version, data


def present_us(version, data):
    from .us_bottom_screener import METHOD, SUMMARY

    screeners = [
        dict(id="swing", name="Swing Scan", summary="Find US swing-trade contenders with the configured research models and prompts."),
        dict(id="bottom", name="Bottom Fishing Screener", summary=SUMMARY, methodology=METHOD),
        dict(id=BULK_SCREENER, name=BULK_NAME, summary="Screen eligible US equities using approved bulk closing evidence."),
        dict(**CSV_CARD, summary="Scan verified US equities using daily prices and SEC filings. CSV imports are also available."),
        *(dict(id=key, name=name, summary=summary) for key, (name, summary) in screener_queries.PLAYBOOKS.items()),
    ]
    return dict(version=version, assigned=data["assigned"], screeners=screeners, fields=list(screener_queries.US_FIELDS),
                **({"hidden_tiles": data["hidden_tiles"]} if "hidden_tiles" in data else {}))


@us_router.get("")
async def us_library(db=Depends(get_async_db), user=Depends(get_current_user)):
    return present_us(*await read_us_library(db, user.id))


@us_router.post("")
async def add_us(body: AddUsScreener, db=Depends(get_async_db), user=Depends(get_current_user)):
    await store.lock(db, user.id)
    version, data = await read_us_library(db, user.id)
    if version != body.version:
        raise HTTPException(409, "Your screener library changed. Reload it and try again.")
    hidden = data.get("hidden_tiles", {}).get(body.strategy, [])
    assigned = data["assigned"][body.strategy]
    if body.existing in hidden:
        hidden.remove(body.existing)
    elif body.existing in assigned or (body.strategy == "bfs" and us_standalone(body.strategy, body.existing)):
        return present_us(version, data)
    else:
        assigned.append(body.existing)
        readd_csv(data, body.strategy, body.existing)
    record = store.append(db, user.id, US_ACTION, data)
    await db.flush()
    result = present_us(record.id, data)
    await db.commit()
    return result


async def read_library(db, owner):
    version, data = await store.latest(db, owner, ACTION, {
        "assigned": {"og": ["swing", "bottom"], "bfs": ["bottom"]}, "custom": [],
    })
    return version, csv_defaults(data)


def visible_cards(data, user):
    upstox = upstox_owner_access(user)
    return [card for card in BUILTINS if card["id"] != UPSTOX_SCREENER or upstox] + data["custom"]


def present(version, data, user):
    cards = visible_cards(data, user)
    visible = {card["id"] for card in cards}
    assigned = {strategy: [key for key in ids if key in visible] for strategy, ids in data["assigned"].items()}
    return dict(version=version, assigned=assigned, screeners=cards, fields=list(FIELDS))


@router.get("")
async def library(db=Depends(get_async_db), user=Depends(get_current_user)):
    return present(*await read_library(db, user.id), user)


@router.post("")
async def add(body: AddScreener, db=Depends(get_async_db), user=Depends(get_current_user)):
    await store.lock(db, user.id)
    version, data = await read_library(db, user.id)
    if body.version != version:
        raise HTTPException(409, "Your screener library changed. Reload it and try again.")
    cards = visible_cards(data, user)
    if body.definition:
        if any(card["name"].casefold() == body.definition.name.casefold() for card in cards):
            raise HTTPException(422, "A screener with that name already exists.")
        key = "custom-" + uuid4().hex
        data["custom"].append(dict(id=key, **body.definition.model_dump()))
    else:
        key = body.existing
        if not any(card["id"] == key for card in cards):
            raise HTTPException(404, "This screener is unavailable.")
    if body.strategy != "og" and key in screener_queries.PLAYBOOKS:
        raise HTTPException(422, "Add this Screener.in scan to the India OG Strategy.")
    assigned = data["assigned"][body.strategy]
    if key in assigned:
        return present(version, data, user)
    assigned.append(key)
    readd_csv(data, body.strategy, key)
    record = store.append(db, user.id, ACTION, data)
    await db.flush()
    result = present(record.id, data, user)
    await db.commit()
    return result


async def remove_assignment(db, user, body, key, *, us=False):
    await store.lock(db, user.id)
    version, data = await (read_us_library if us else read_library)(db, user.id)
    if body.version != version:
        raise HTTPException(409, "Your screener library changed. Reload it and try again.")
    result = present_us(version, data) if us else present(version, data, user)
    if not any(card["id"] == key for card in result["screeners"]):
        raise HTTPException(404, "This screener is unavailable.")
    ids = data["assigned"][body.strategy]
    standalone = us and us_standalone(body.strategy, key)
    hidden = data.setdefault("hidden_tiles", {}).setdefault(body.strategy, []) if standalone else []
    if key in ids or (standalone and key not in hidden):
        if key in ids:
            ids.remove(key)
        if standalone and key not in hidden:
            hidden.append(key)
        if key == CSV_SCREENER:
            data.setdefault("csv_removed", []).append(body.strategy)
        record = store.append(db, user.id, US_ACTION if us else ACTION, data)
        await db.flush()
        version = record.id
        await db.commit()
    return present_us(version, data) if us else present(version, data, user)


@router.post("/assignment/remove-csv")
async def remove_india_csv(body: RemoveCsv, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await remove_assignment(db, user, body, CSV_SCREENER)


@us_router.post("/assignment/remove-csv")
async def remove_us_csv(body: RemoveCsv, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await remove_assignment(db, user, body, CSV_SCREENER, us=True)


@router.post("/assignment/remove")
async def remove_india(body: RemoveScreener, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await remove_assignment(db, user, body, body.id)


@us_router.post("/assignment/remove")
async def remove_us(body: RemoveScreener, db=Depends(get_async_db), user=Depends(get_current_user)):
    return await remove_assignment(db, user, body, body.id, us=True)

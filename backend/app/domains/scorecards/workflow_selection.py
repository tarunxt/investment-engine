"""Account-owned next-run tile selections, independent of a saved workflow."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.domains.bottom_fishing import store

PREFIX = "scorecards.workflow_tile_selection.v1."
Tile = Annotated[str, StringConstraints(
    pattern=r"^(sync|swing|rebalance|technical|threats|pairwise|actionables|merge|parameters|(?:screen|card)/[a-z0-9-]{1,80})$",
)]


class EditSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tiles: list[Tile] = Field(min_length=1, max_length=100)
    selected: bool


async def read(db, user_id, portfolio):
    defaults = {"excluded": [], "wait_for_parameters": True} if portfolio == "indmoney_us" else []
    _, saved = await store.latest(db, user_id, PREFIX + portfolio, defaults)
    return {"excluded": saved} if isinstance(saved, list) else saved


async def update(db, user_id, portfolio, edit):
    await store.lock(db, user_id)
    previous = await read(db, user_id, portfolio)
    excluded = set(previous["excluded"])
    tiles = set(edit.tiles) - {"parameters"}
    if edit.selected:
        excluded.difference_update(tiles)
    else:
        excluded.update(tiles)
    wait = edit.selected if "parameters" in edit.tiles else previous.get("wait_for_parameters", False)
    result = {"excluded": sorted(excluded), **({"wait_for_parameters": True} if wait else {})}
    if result != previous:
        store.append(db, user_id, PREFIX + portfolio, result)
    await db.commit()
    return result

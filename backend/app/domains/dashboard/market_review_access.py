"""One owner, one edition, one short-lived credential for an unattended producer."""

import asyncio
from datetime import date, datetime, time, timedelta, timezone
import re
from secrets import compare_digest

import httpx

from fastapi import HTTPException
from sqlalchemy import select

from app.domains.auth.models import User
from app.domains.auth.sidebar_visibility import OWNER_EMAIL
from .market_review_schema import IST
from .market_review_v2 import grant_digest


def owner_matches(user):
    return bool(
        getattr(user, "is_verified", False)
        and getattr(user, "is_active", False)
        and user.email == OWNER_EMAIL
    )


async def owner_created_grant(path, expected):
    """Bind private reads to the repository owner's recorded push, not Git author text."""
    api = "https://api.github.com/repos/tarunxt/investment-engine"
    ref = "refs/heads/market-review-receipts"
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            commits, activity = await asyncio.gather(
                client.get(
                    api + "/commits",
                    params={
                        "sha": "market-review-receipts",
                        "path": path,
                        "per_page": 1,
                    },
                ),
                client.get(
                    api + "/activity",
                    params={"ref": ref, "actor": "tarunxt", "per_page": 100},
                ),
            )
            commits.raise_for_status()
            activity.raise_for_status()
            if not commits.json():
                return False
            commit = commits.json()[0]
            parents = [p["sha"] for p in commit["parents"]]
            pushed = any(
                a["actor"]["id"] == 37398213
                and a["ref"] == ref
                and a["activity_type"] == "push"
                and a["after"] == commit["sha"]
                and parents == [a["before"]]
                for a in activity.json()
            )
            if not pushed:
                return False
            change = await client.get(api + "/commits/" + commit["sha"])
            change.raise_for_status()
            files = change.json()["files"]
            return (
                len(files) == 1
                and files[0]["filename"] == path
                and files[0]["status"] == "added"
                and files[0].get("patch", "").splitlines()[1:] == ["+" + expected]
            )
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise HTTPException(
            503, "Could not confirm the owner-created publisher grant"
        ) from exc


async def worker_owner(db, day: date, slot, credential, lookup, *, publication=False):
    cutoff = datetime.combine(day, time(6 if slot == "morning" else 18), IST)
    now = datetime.now(timezone.utc)
    if now < cutoff or (not publication and now >= cutoff + timedelta(hours=12)):
        raise HTTPException(403, "Outside the scheduled worker window")
    key = (
        credential.removeprefix("Bearer ")
        if credential and credential.startswith("Bearer ")
        else ""
    )
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise HTTPException(401, "Scheduled publisher credential required")
    expected = await lookup(f"{day}.{slot}.worker")
    if not expected or not compare_digest(expected, grant_digest(day, slot, key)):
        raise HTTPException(403, "Publisher credential has no grant for this edition")
    if not publication and not await owner_created_grant(
        f"receipts/{day}.{slot}.worker.sha256", expected
    ):
        raise HTTPException(403, "Waiting for the owner-created grant activity")
    owner = await db.scalar(
        select(User).where(
            User.email == OWNER_EMAIL,
            User.is_verified.is_(True),
            User.is_active.is_(True),
        )
    )
    if not owner:
        raise HTTPException(403, "Verified publisher owner unavailable")
    return owner

#!/usr/bin/env python3
"""Operator-only free archive repair and immutable protective research publication.

Run in the backend runtime environment. No Run/Pause/Kill, scoring, provider
purchase, alert, stop admission or broker/order calls exist in this procedure.
"""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import app.models  # noqa: F401,E402
from app.infrastructure.database.session import AsyncSessionLocal  # noqa: E402
from app.domains.scorecards import protective_history_repair, protective_recovery, storage  # noqa: E402
from app.domains.scorecards.og_advice_sources import manifest_identity  # noqa: E402


async def run(args):
    async with AsyncSessionLocal() as db:
        revision = await storage.lookup(db, args.owner_id, args.portfolio, "revision", args.revision_id)
        if not revision:
            raise ValueError("Exact owned saved revision unavailable")
        manifest = revision.manifest
        stocks = sorted(manifest["stocks"], key=lambda row:row.get("origin") not in ("holding","both"))
        identities = {row["listing"]:manifest_identity(row, manifest["market"]) for row in stocks}
        repair = (await protective_history_repair.repair(db, manifest["market"], identities, manifest["as_of"])
                  if args.repair else {"requests":[],"archive_only":True})
        await protective_recovery.retain_capture_witnesses(db,revision,repair.get("capture_witnesses", []))
        receipt, reused = await protective_recovery.recover(db, owner=args.owner_id, portfolio=args.portfolio,
                                                           revision_id=args.revision_id)
        await db.commit()
        print(json.dumps({"receipt_id":receipt.id,"input_revision":args.revision_id,"reused":reused,
                          "coverage":receipt.data["coverage"],"repair":repair}, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-id", type=int, required=True)
    parser.add_argument("--portfolio", choices=("india","indmoney_us"), required=True)
    parser.add_argument("--revision-id", type=int, required=True)
    parser.add_argument("--repair", action="store_true")
    asyncio.run(run(parser.parse_args()))

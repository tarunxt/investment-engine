"""Report verified US Bottom Fishing archive coverage and optionally repair gaps."""

import argparse
import asyncio
from datetime import date, datetime
import json
from zoneinfo import ZoneInfo


async def run(args):
    import httpx

    import app.models  # noqa: F401 - register mapped relationship targets
    from app.domains.scorecards import us_archive_readiness, us_market
    from app.domains.zerodha.upstox_quote_guard import redis_client
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine

    try:
        report, plan = await us_archive_readiness.readiness(AsyncSessionLocal, args.through, datetime.now(us_market.NEW_YORK))
        if args.collect:
            async with redis_client() as cache, httpx.AsyncClient(
                    timeout=5, headers={"User-Agent": us_market.AGENT}, follow_redirects=False) as client:
                collection = await us_archive_readiness.catch_up(AsyncSessionLocal, client, cache, plan, args.collect)
            report, _ = await us_archive_readiness.readiness(AsyncSessionLocal, args.through, datetime.now(us_market.NEW_YORK))
            report["collection"] = collection
        return report
    finally:
        await async_engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, required=True, help="US exchange date, inclusive")
    parser.add_argument("--collect", type=int, default=0, metavar="N", help="Attempt a bounded batch of listings")
    parser.add_argument("--require-ready", action="store_true", help="Exit 2 when archive coverage is incomplete")
    args = parser.parse_args()
    if args.through > datetime.now(ZoneInfo("America/New_York")).date():
        parser.error("--through cannot be a future date")

    from app.domains.scorecards.us_archive_readiness import MAX_COLLECTION_ATTEMPTS

    if not 0 <= args.collect <= MAX_COLLECTION_ATTEMPTS:
        parser.error(f"--collect must be between 0 and {MAX_COLLECTION_ATTEMPTS}")
    report = asyncio.run(run(args))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 2 if args.require_ready and not report["archive_ready"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

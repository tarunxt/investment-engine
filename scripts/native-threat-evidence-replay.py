"""Queue one corrected native evidence request under existing relay admissions.

Run in the admitted backend environment with the exact original request UUID.
Never dispatch directly, edit historical reports, or write broker data.
"""
import argparse
import asyncio
from datetime import UTC, datetime
from uuid import UUID

# Register the same ORM metadata as the API/worker before the first session.
import app.models  # noqa: F401

from app.domains.portfolio_events.native_threat import enqueue_evidence_replay
from app.infrastructure.database.session import AsyncSessionLocal, async_engine


async def main(original):
    try:
        async with AsyncSessionLocal() as db:
            result = await enqueue_evidence_replay(db, str(original), datetime.now(UTC))
            await db.commit()
            print(result)
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_request", type=UUID)
    args = parser.parse_args()
    asyncio.run(main(args.original_request))

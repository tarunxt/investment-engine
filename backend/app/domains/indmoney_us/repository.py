from __future__ import annotations

from copy import deepcopy
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.indmoney_us.models import IndMoneyUsPortfolioSnapshot


class IndMoneyUsPortfolioSnapshotRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def create_snapshot(self, snapshot_data: dict) -> IndMoneyUsPortfolioSnapshot:
        snapshot = IndMoneyUsPortfolioSnapshot(**snapshot_data)
        self._db.add(snapshot)
        await self._db.flush()
        return snapshot

    async def get_latest_by_user(self, user_id: int) -> IndMoneyUsPortfolioSnapshot | None:
        result = await self._db.execute(
            select(IndMoneyUsPortfolioSnapshot)
            .where(IndMoneyUsPortfolioSnapshot.user_id == user_id)
            .order_by(
                IndMoneyUsPortfolioSnapshot.captured_at.desc(),
                IndMoneyUsPortfolioSnapshot.id.desc(),
            )
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def last_paste(self, user_id: int):
        model = IndMoneyUsPortfolioSnapshot
        result = await self._db.execute(
            select(model.raw_text, model.created_at)
            .where(model.user_id == user_id, model.source == "manual_paste")
            .order_by(model.created_at.desc(), model.id.desc())
            .limit(1)
        )
        return result.one_or_none()

    async def get_by_user_and_id(
        self,
        user_id: int,
        snapshot_id: int,
    ) -> IndMoneyUsPortfolioSnapshot | None:
        result = await self._db.execute(
            select(IndMoneyUsPortfolioSnapshot).where(
                IndMoneyUsPortfolioSnapshot.user_id == user_id,
                IndMoneyUsPortfolioSnapshot.id == snapshot_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_by_user(
        self,
        user_id: int,
        *,
        limit: int = 30,
    ) -> list[IndMoneyUsPortfolioSnapshot]:
        result = await self._db.execute(
            select(IndMoneyUsPortfolioSnapshot)
            .where(IndMoneyUsPortfolioSnapshot.user_id == user_id)
            .order_by(
                IndMoneyUsPortfolioSnapshot.captured_at.desc(),
                IndMoneyUsPortfolioSnapshot.id.desc(),
            )
            .limit(limit)
        )
        return list(result.scalars().all())

    async def confirm_session(self, user_id: int, snapshot_id: int, confirmed: date, raw_text: str):
        """Append an owner-attested session revision, retaining exact frozen source facts."""
        from app.domains.dashboard.market_sessions import indmoney_capture_session

        model = IndMoneyUsPortfolioSnapshot
        original = await self._db.scalar(select(model).where(
            model.user_id == user_id, model.id == snapshot_id,
        ).with_for_update())
        if original is None:
            return None
        if original.source != "manual_paste" or original.market_session_date is not None:
            raise ValueError("Only a manual capture with an unverified session can be confirmed")
        if original.raw_text != raw_text:
            raise ValueError("Source snapshot contents no longer match")
        if indmoney_capture_session(original.captured_at, confirmed) != confirmed:
            raise ValueError("The confirmed session must be a real US session started by the original capture time")
        marker = f"Market session {confirmed.isoformat()} attested by account owner for source snapshot #{snapshot_id}."
        revisions = (await self._db.scalars(select(model).where(
            model.user_id == user_id, model.captured_at == original.captured_at,
            model.market_session_date == confirmed, model.raw_text == original.raw_text,
        ).order_by(model.id.desc()))).all()
        for revision in revisions:
            if marker in (revision.parse_warnings or []):
                return revision
        # Copy the stored observations, not a fresh parse or a rounded client clock.
        excluded = {"id", "created_at", "updated_at", "market_session_date", "parse_warnings"}
        data = {column.key: deepcopy(getattr(original, column.key))
                for column in model.__table__.columns if column.key not in excluded}
        data["market_session_date"] = confirmed
        data["parse_warnings"] = [*(original.parse_warnings or []), marker]
        return await self.create_snapshot(data)

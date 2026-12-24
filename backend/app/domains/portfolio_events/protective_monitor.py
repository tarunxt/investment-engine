"""Bounded independent quote-cycle orchestration, not an active schedule.

Only trusted server-side qualified membership/policy/calendar inputs are
accepted. No user-facing price ingestion, no paid calls, no order dependency.
Production containment and unqualified activation are intentionally blocked.
"""
from dataclasses import dataclass
from datetime import UTC, datetime
import asyncio
import logging

from .protective_contract import Membership, QualifiedPolicy
from .protective_runtime import evaluate_trade, mark_unverified, position_for
from .protective_sources import SessionReceipt, source_trade, read_existing_quotes

log = logging.getLogger(__name__)
MAX_BATCH = 50


@dataclass(frozen=True)
class Target:
    membership: Membership
    policy: QualifiedPolicy
    session: SessionReceipt
    eligible_iex_conditions: tuple[str, ...] = ()


async def run_cycle(session_factory, targets, *, allowed, reader=read_existing_quotes, clock=lambda: datetime.now(UTC)):
    """One scheduled/stream-adapter cycle. Call only after explicit admission.

    No approved targets => no network. Bound provider call per owner+market;
    duplicate or missing rows fail closed. Persist every qualifying outcome
    outside the provider call, separate transactions so one error is visible.
    """
    now = clock()
    if allowed is not True:
        return {"checked": 0, "blocked": len(targets), "provider_batches": 0}
    # The production worker must also comply with global containment, not
    # override it by passing allowed=True.
    from app.core.recovery import recovery_mode
    if recovery_mode():
        return {"checked": 0, "blocked": len(targets), "provider_batches": 0}
    grouped = {}
    blocked = checked = batches = 0
    for target in targets:
        m, p = target.membership, target.policy
        if (not p.valid(m, now) or not target.session.valid(m, now)
                or (m.market == "us" and (p.feed != "alpaca-iex-trade" or not target.eligible_iex_conditions))):
            blocked += 1
            continue
        async with session_factory() as db:
            if not await position_for(db, m, lock=False):
                blocked += 1
                continue
        grouped.setdefault((m.owner, m.market), []).append(target)
    for (owner, market), group in grouped.items():
        for offset in range(0, len(group), MAX_BATCH):
            batch = group[offset:offset+MAX_BATCH]
            listings = sorted({t.membership.listing for t in batch})
            try:
                batches += 1
                async with asyncio.timeout(18):
                    rows = await reader(owner, market, listings)
            except Exception:
                log.warning("Independent protective quote batch unavailable for %s", market)
                rows = []
            for target in batch:
                m, p = target.membership, target.policy
                now = clock()
                matches = [r for r in rows if isinstance(r, dict) and r.get("instrument") == m.listing]
                try:
                    async with session_factory() as db:
                        receipt = source_trade(matches[0], membership=m, policy=p, session=target.session,
                            now=now, eligible_iex_conditions=target.eligible_iex_conditions) if len(matches) == 1 else None
                        if receipt:
                            await evaluate_trade(db, membership=m, policy=p, receipt=receipt, now=now)
                            checked += 1
                        else:
                            await mark_unverified(db, m, now, "Missing, delayed, conflicting or unqualified provider trade")
                            blocked += 1
                        await db.commit()
                except Exception:
                    blocked += 1
                    log.exception("Protective cycle persistence failed for %s", market)
    return {"checked": checked, "blocked": blocked, "provider_batches": batches}

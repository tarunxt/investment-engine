"""Compatibility for Technical evidence messages already published by earlier releases."""
import asyncio
import logging
from sqlalchemy import select

from app.core.recovery import TECHNICAL_OUTCOMES_TASK, THREATS_TASK, ANTI_CHURN_RISK_TASK
from app.infrastructure.messaging.celery_app import celery


log=logging.getLogger(__name__)


def _run_bottom(owner, attempt_id, revision_id, lease, portfolio):
    from app.infrastructure.database.session import async_engine
    from .bottom import execute

    async def run():
        try:
            await execute(owner, attempt_id, revision_id, lease, portfolio)
        finally:
            await async_engine.dispose()

    return asyncio.run(run())


@celery.task(soft_time_limit=245, time_limit=260, acks_late=True)
def run_us_bottom_scorecard(owner, attempt_id, revision_id, lease):
    return _run_bottom(owner, attempt_id, revision_id, lease, "indmoney_us")


@celery.task(soft_time_limit=245, time_limit=260, acks_late=True)
def run_india_bottom_scorecard(owner, attempt_id, revision_id, lease):
    return _run_bottom(owner, attempt_id, revision_id, lease, "india")


async def _recover(owner, output_id):
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    from . import storage, technical_queue
    try:
        async with AsyncSessionLocal() as db:
            source=await storage.lookup(db,owner,"india","attempt",output_id,lock=True)
            if not source or source.data.get("card")!="technical" or not source.result_json:
                return
            await technical_queue.enqueue(db,source,source.result_json,immediate=True)
            await db.commit()
    finally:
        await async_engine.dispose()


@celery.task(bind=True,max_retries=2,soft_time_limit=90,time_limit=110,acks_late=True)
def recover_technical_history(self,owner,output_id):
    try:
        return asyncio.run(_recover(owner,output_id))
    except Exception as exc:
        raise self.retry(exc=exc,countdown=90*(self.request.retries+1))


async def _pair_repair(owner,output_id):
    from app.infrastructure.database.session import AsyncSessionLocal,async_engine
    from app.domains.auth.models import User
    from . import storage, pair_evidence
    try:
        async with AsyncSessionLocal() as db:
            source=await storage.lookup(db,owner,"india","attempt",output_id)
            if not source or source.data.get("card")!="pairwise" or not source.result_json:
                return output_id,0
            username=await db.scalar(select(User.username).where(User.id==owner))
            result=await pair_evidence.repair(db,source,owner,username)
            counts=result["pair_counts"]
            return result["id"],result.get("retry_after",0) if counts["ready"]<counts["listings"] else 0
    finally:
        await async_engine.dispose()


@celery.task(bind=True,max_retries=2,soft_time_limit=90,time_limit=110,acks_late=True)
def recover_pair_history(self,owner,output_id):
    try:
        current,wait=asyncio.run(_pair_repair(owner,output_id))
    except Exception as exc:
        log.exception("Pairwise evidence recovery failed for output %s",output_id)
        raise self.retry(exc=exc,countdown=90*(self.request.retries+1))
    if wait and self.request.retries<self.max_retries:
        raise self.retry(args=(owner,current),countdown=max(30,wait))
    return {"output_id":current}


@celery.task(soft_time_limit=200,time_limit=220,acks_late=True)
def warm_rebalance_sources(owner, revision_id, portfolio="india"):
    """Start the public-data backfill at Stage 2. This task creates no model jobs."""
    async def run():
        from app.infrastructure.database.session import AsyncSessionLocal, async_engine
        from app.domains.auth.models import User
        from . import storage
        from .rebalance_readiness import prepare
        try:
            async with AsyncSessionLocal() as db:
                rev=await storage.lookup(db,owner,portfolio,"revision",revision_id,card="rebalance")
                if rev:
                    username=await db.scalar(select(User.username).where(User.id==owner))
                    packet=await prepare(db,rev,owner,username)
                    return packet.id
        finally:
            await async_engine.dispose()
    return asyncio.run(run())


@celery.task(bind=True, max_retries=2, soft_time_limit=40, time_limit=55, acks_late=True)
def publish_rebalance_result(self, owner, portfolio, sequence, run_id, revision_id):
    """Project the terminal run from paid checkpoints even if its UI is closed."""
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    from app.domains.auth.models import User
    from . import rebalance_progress, storage
    from .router import attempt_result

    async def run():
        try:
            async with AsyncSessionLocal() as db:
                stage = storage.Stage
                match = (await db.execute(select(stage.id, stage.workflow_id).join(storage.Workflow).where(
                    stage.run_id == run_id, storage.of_kind("attempt", revision_id),
                    stage.summary_json["card"].as_string() == "rebalance", storage.Workflow.user_id == owner,
                    storage.Workflow.portfolio == portfolio, storage.Workflow.sequence == sequence,
                ))).one_or_none()
                user = await db.get(User, owner) if match else None
                if user is None:
                    return
                result = await attempt_result(portfolio, match.id, db, user)
                if result["status"] != "processing":
                    await rebalance_progress.reconcile_pending_final(db, user, portfolio, match.workflow_id, revision_id)
                    await db.commit()
        finally:
            await async_engine.dispose()

    try:
        return asyncio.run(run())
    except Exception as exc:
        log.exception("Rebalance projection failed for run %s", run_id)
        raise self.retry(exc=exc, countdown=15 * (self.request.retries + 1))


async def _refresh_threat_archive(*, filings=False):
    """Collect public releases for the current Indian listing universe between runs."""
    from datetime import datetime, timezone
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
    from . import storage, threat_sources
    stage = storage.Stage
    try:
        async with AsyncSessionLocal() as db:
            latest = (select(Workflow.user_id, stage.id).join(stage, stage.workflow_id == Workflow.id)
                      .where(Workflow.portfolio == "india", storage.of_kind("revision"))
                      .distinct(Workflow.user_id).order_by(Workflow.user_id, Workflow.sequence.desc(), stage.id.desc()).subquery())
            manifests = (await db.scalars(select(stage.summary_json["manifest"]).join(latest, stage.id==latest.c.id))).all()
        stocks = {s["listing"]:s for manifest in manifests for s in manifest.get("stocks", [])}
        if stocks and filings:
            from .filing_archive import refresh
            return await refresh(list(stocks.values()))
        if stocks:
            packet = await threat_sources.collect({"stocks":list(stocks.values()), "as_of":datetime.now(timezone.utc).isoformat()},
                                                  None,{k:list(threat_sources.CATEGORIES[:-1]) for k in stocks})
            return len(packet["sources"])
        return 0
    finally:
        await async_engine.dispose()


@celery.task(soft_time_limit=90,time_limit=110)
def refresh_threat_archive():
    return asyncio.run(_refresh_threat_archive())


@celery.task(soft_time_limit=240,time_limit=270)
def refresh_rebalance_filing_archive():
    return asyncio.run(_refresh_threat_archive(filings=True))


@celery.task(name=THREATS_TASK, soft_time_limit=100, time_limit=115, acks_late=True)
def process_threat_work(attempt_id):
    async def run():
        from app.infrastructure.database.session import AsyncSessionLocal, async_engine
        from .threat_workflow import advance
        try:
            async with AsyncSessionLocal() as db:
                await advance(db, attempt_id)
        finally:
            await async_engine.dispose()
    return asyncio.run(run())


async def _backfill_technical_outcomes(kind="technical"):
    from redis.asyncio import Redis
    from app.core.config import settings
    from app.infrastructure.database.session import AsyncSessionLocal, async_engine
    from .technical_outcome_backfill import run_batch

    cache = Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)
    try:
        # Bound public feed traffic across workers and service restarts. A crashed
        # worker leaves its reservation to expire before the next scheduled scan.
        if kind == "strategy":
            from .strategy_outcome_backfill import run_batch as strategy_batch
            if not await cache.set("credx:strategy-outcomes:v1:scan", "1", nx=True, ex=840):
                return
            tick = await cache.incr("credx:strategy-outcomes:v1:cursor")
            return await strategy_batch(AsyncSessionLocal, tick - 1)
        if kind != "technical":
            raise ValueError("Unknown outcome collection mode")
        if not await cache.set("credx:technical-outcomes:v1:scan", "1", nx=True, ex=270):
            return
        return await run_batch(AsyncSessionLocal)
    finally:
        try:
            await cache.aclose()
        finally:
            await async_engine.dispose()


@celery.task(name=TECHNICAL_OUTCOMES_TASK, soft_time_limit=105, time_limit=120, acks_late=True, ignore_result=True)
def backfill_technical_outcomes(kind="technical"):
    """Collect one bounded batch of public, matured equity outcome evidence."""
    result = asyncio.run(_backfill_technical_outcomes(kind))
    if kind == "strategy" and result:
        logging.getLogger(__name__).info("Strategy outcome archive batch: %s", result)
    elif result and result["claimed"]:
        logging.getLogger(__name__).info("Technical outcome batch checked, %s newly verified", result["verified"])

@celery.task(name=ANTI_CHURN_RISK_TASK, soft_time_limit=45, time_limit=55, ignore_result=True)
def admit_anti_churning_risk():
    from app.domains.portfolio_trades.anti_churning_risk import scan_opted_in
    return asyncio.run(scan_opted_in())

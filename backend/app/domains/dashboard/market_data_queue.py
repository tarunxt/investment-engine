"""Isolated, read-only dashboard refresh lane, including contained recovery.

The Celery consumer owns an independent bounded async loop. Its Redis due set
is separate from the AI pool, and works without enabling Beat or any additional
financial task/transport in recovery mode. Only authenticated dashboard reads
register accounts; the worker rechecks active ownership before every refresh.
"""
import asyncio
from datetime import UTC, datetime, timedelta
import logging
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from celery import bootsteps
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.recovery import ANALYSIS_QUEUE, LIVE_PERFORMANCE_TASK, require_task_allowed, recovery_mode
from app.domains.auth.models import User
from app.domains.zerodha.upstox_quote_guard import RELEASE, redis_client

log = logging.getLogger(__name__)
PREFIX = "dashboard:market-data:v1"
HEARTBEAT = PREFIX + ":heartbeat"
LEASE = PREFIX + ":sweep"
MARKETS = ("india", "us")
POLL_SECONDS = 1
REFRESH_SECONDS = 15
CLOSE_REFRESH_SECONDS = 180
CLOSE_RETRY_WINDOW = timedelta(hours=1)
MAX_DUE_PER_MARKET = 1
LEASE_SECONDS = 45
REFRESH_BUDGET_SECONDS = 30


def due_key(market):
    if market not in MARKETS:
        raise ValueError("Unknown dashboard market")
    return PREFIX + ":due:" + market


async def register_market(cache, owner, market, now, *, request_close=False):
    # NX preserves fair ordering and avoids resetting a refresh on every poll.
    await cache.zadd(due_key(market), {str(owner): now.timestamp()}, nx=True)
    if request_close:
        await cache.set(f"{due_key(market)}:close:{owner}", "1", ex=300)


async def worker_available(cache):
    return bool(await cache.exists(HEARTBEAT))


def refresh_due(window, now, final_delay):
    if not window:
        return False
    return (window.opening <= now < window.close or
            window.close + final_delay <= now <= window.close + CLOSE_RETRY_WINDOW)


async def refresh_market(cache, session_factory, market, now):
    from .live_performance import latest_window, refresh_live_performance
    from .live_quotes import FINAL_CLOSE_DELAY
    from .pnl_benchmarks import current_holidays

    due = await cache.zrangebyscore(due_key(market), "-inf", now.timestamp(),
                                    start=0, num=MAX_DUE_PER_MARKET)
    if not due:
        return
    window = latest_window(market, now, await current_holidays(cache, market, now))
    for owner in due:
        # The queue contains only the authenticated owner ID, not credentials,
        # holdings, arbitrary query strings or instructions.
        try:
            owner_id = int(owner)
            if owner_id <= 0:
                raise ValueError()
        except (TypeError, ValueError):
            await cache.zrem(due_key(market), owner)
            continue
        close_requested = bool(window and now >= window.close + FINAL_CLOSE_DELAY
                               and await cache.exists(f"{due_key(market)}:close:{owner}"))
        if not refresh_due(window, now, FINAL_CLOSE_DELAY) and not close_requested:
            await cache.zadd(due_key(market), {owner: now.timestamp() + REFRESH_SECONDS}, xx=True)
            continue
        final_close = now >= window.close
        delay = CLOSE_REFRESH_SECONDS if final_close else REFRESH_SECONDS
        # Advance before I/O; a crash cannot cause an unbounded tight retry.
        await cache.zadd(due_key(market), {owner: now.timestamp() + delay}, xx=True)
        try:
            async with asyncio.timeout(REFRESH_BUDGET_SECONDS):
                async with session_factory() as db:
                    user = (await db.execute(select(User.id, User.username).where(
                        User.id == owner_id, User.is_active.is_(True)))).one_or_none()
                if user is None:
                    await cache.zrem(due_key(market), owner)
                    continue
                require_task_allowed(LIVE_PERFORMANCE_TASK)
                await refresh_live_performance(owner_id, user.username, market, window.day.isoformat(),
                                               session_factory=session_factory)
        except TimeoutError:
            log.warning("Dashboard %s dedicated refresh exceeded its deadline; next tick retries", market)
        except Exception:
            log.exception("Dashboard %s dedicated refresh failed; next tick retries", market)


async def refresh_pass(cache, session_factory, now):
    token = uuid4().hex
    if not await cache.set(LEASE, token, nx=True, ex=LEASE_SECONDS):
        return False
    try:
        # A failure in one market must not stop the other independent market.
        results = await asyncio.gather(*(refresh_market(cache, session_factory, market, now)
                                        for market in MARKETS), return_exceptions=True)
        for market, outcome in zip(MARKETS, results, strict=True):
            if isinstance(outcome, Exception):
                log.error("Dashboard %s queue sweep failed", market,
                          exc_info=(type(outcome), outcome, outcome.__traceback__))
        return True
    finally:
        await cache.eval(RELEASE, 1, LEASE, token)


async def run_relay(stopped, session_factory):
    async with redis_client() as cache:
        async def heartbeat():
            while not stopped.is_set():
                await cache.set(HEARTBEAT, "1", ex=10)
                await asyncio.sleep(3)

        heart = asyncio.create_task(heartbeat())
        try:
            while not stopped.is_set():
                start = monotonic()
                await refresh_pass(cache, session_factory, datetime.now(UTC))
                if heart.done():
                    heart.result()
                await asyncio.sleep(max(0, POLL_SECONDS - (monotonic() - start)))
        finally:
            heart.cancel()
            await asyncio.gather(heart, return_exceptions=True)


def eligible_consumer(app):
    queues = set(app.amqp.queues.consume_from)
    return ANALYSIS_QUEUE in queues if recovery_mode() else "ai" in queues


class MarketDataRelay(bootsteps.StartStopStep):
    """One bounded background lane per eligible worker, Redis lease across replicas."""
    requires = ("celery.worker.consumer.connection:Connection",)

    def start(self, consumer):
        if not eligible_consumer(consumer.app):
            return
        self.stopped = Event()

        def run():
            from app.infrastructure.database.session import async_engine

            async def service():
                # Parent-only unpooled engine. Never use the prefork task engine
                # or retain pooled DB sockets across replacement children.
                engine = create_async_engine(async_engine.url, poolclass=NullPool,
                                             connect_args={"timeout": 3, "command_timeout": 5})
                factory = async_sessionmaker(engine, expire_on_commit=False)
                try:
                    await run_relay(self.stopped, factory)
                finally:
                    await engine.dispose()

            while not self.stopped.is_set():
                try:
                    asyncio.run(service())
                except Exception:
                    log.exception("Dashboard market-data relay disconnected; retrying")
                    self.stopped.wait(3)

        self.thread = Thread(target=run, name="dashboard-market-data", daemon=True)
        self.thread.start()
        log.info("Started isolated read-only dashboard market-data relay")

    def stop(self, consumer):
        if hasattr(self, "stopped"):
            self.stopped.set()
            self.thread.join(timeout=2)

    shutdown = stop

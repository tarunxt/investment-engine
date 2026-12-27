"""Opt-in, disposable LOCAL PostgreSQL row-lock regression tests.

Set CREDX_AUDIT_TEST_DATABASE_URL to a localhost PostgreSQL database named
credx_audit_test_* and CREDX_AUDIT_TEST_DATABASE_ACK=disposable-local-only.
Only a fresh random schema is created/dropped. DATABASE_URL is never used as
an integration-test target. Absence of an explicit target skips this suite.
"""
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.schema import CreateSchema, DropSchema

import app.models  # noqa: F401
from app.domains.auth.models import ActivityLog, User
from app.domains.api_usage.models import ApiUsageAttemptEvent
from app.domains.jobs.models import Job
from app.domains.prompts.models import Prompt
from app.domains.runs import router as routes
from app.domains.runs.models import AutoRebalanceWorkflow, AutoRebalanceWorkflowEvent, AutoRebalanceWorkflowStage, Run, RunJob
from app.domains.runs.schemas import AutoRebalanceStageUpdateRequest
from app.infrastructure.database.base import Base

OWNER = SimpleNamespace(id=7)
START = datetime(2026, 1, 2, 8, 0, tzinfo=timezone.utc)
FINISH = datetime(2026, 1, 2, 8, 2, tzinfo=timezone.utc)
LATE = datetime(2026, 1, 2, 8, 5, tzinfo=timezone.utc)
TABLES = [model.__table__ for model in (
    User, Prompt, Job, Run, RunJob, AutoRebalanceWorkflow,
    AutoRebalanceWorkflowStage, AutoRebalanceWorkflowEvent, ActivityLog, ApiUsageAttemptEvent,
)]


def guarded_test_url(raw, acknowledgement):
    url = make_url(raw)
    if (
        acknowledgement != "disposable-local-only"
        or url.drivername not in {"postgresql", "postgresql+asyncpg"}
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or not (url.database or "").startswith("credx_audit_test_")
        or url.query
    ):
        raise ValueError("PostgreSQL audit tests require an explicitly acknowledged disposable local test database")
    return url.set(drivername="postgresql+asyncpg")


@pytest.mark.parametrize("raw,ack", [
    ("postgresql://test:test@remote.example/credx_audit_test_ci", "disposable-local-only"),
    ("postgresql://test:test@localhost/production", "disposable-local-only"),
    ("postgresql://test:test@localhost/credx_audit_test_ci", ""),
    ("postgresql://test:test@localhost/credx_audit_test_ci?host=remote.example", "disposable-local-only"),
    ("sqlite:///credx_audit_test_ci", "disposable-local-only"),
])
def test_guard_refuses_non_disposable_targets(raw, ack):
    with pytest.raises(ValueError, match="disposable local"):
        guarded_test_url(raw, ack)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def postgres_db(monkeypatch):
    raw = os.environ.get("CREDX_AUDIT_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("explicit disposable local PostgreSQL test URL not configured")
    url = guarded_test_url(raw, os.environ.get("CREDX_AUDIT_TEST_DATABASE_ACK"))
    dispatch = Mock()
    monkeypatch.setattr("app.domains.mails.tasks.deliver_completion_email.delay", dispatch)
    monkeypatch.setattr("app.domains.runs.tasks.send_auto_rebalance_success_email_task.delay", Mock())
    schema = "credx_audit_test_" + uuid.uuid4().hex
    engine = create_async_engine(
        url,
        pool_size=3,
        max_overflow=0,
        connect_args={"server_settings": {"search_path": schema, "statement_timeout": "10000"}},
    )
    created = False
    try:
        async with engine.begin() as connection:
            await connection.execute(CreateSchema(schema))
        created = True
        async with engine.begin() as connection:
            await connection.run_sync(lambda db: Base.metadata.create_all(db, tables=TABLES))
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(User(id=7, email="owner@example.test", username="owner", password_hash="unused"))
            await db.flush()
            db.add(AutoRebalanceWorkflow(id=7001, user_id=7, portfolio="india", sequence=42, label="India Run #42"))
            await db.commit()
        yield SimpleNamespace(engine=engine, sessions=sessions, dispatch=dispatch)
    finally:
        if created:
            async with engine.begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True))
        await engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_bottom_validation_archives_keep_labels_and_scope(postgres_db, portfolio, monkeypatch):
    from app.domains.scorecards import bottom_validation as validation
    from test_bottom_fishing_validation_roadmap import archive, observations

    receipt = observations(portfolio)
    end, packet = archive(portfolio, receipt)
    requested = set(receipt["stocks"])
    first = receipt["rows"][0]["listing"]
    outside = first.partition(":")[0] + ":OUTSIDE"
    first_benchmark = packet["technical"][first]["sources"]["benchmark"]
    packet["listings"][outside] = packet["listings"][first]
    packet["technical"] = {
        outside: {"sources": {"benchmark": first_benchmark}},
        **{key: {"sources": {**value["sources"], "benchmark": {"instrument": "wrong"}}}
           for key, value in packet["technical"].items()},
    }
    workflow, stage = validation.storage.Workflow, validation.storage.Stage

    def owner_scope(*columns):
        return (select(*columns).select_from(stage).join(workflow)
                .where(workflow.user_id == OWNER.id, workflow.portfolio == portfolio))

    def saved_packet(workflow_id, name, stamp, research):
        return stage(workflow_id=workflow_id, stage=f"sc1.p.{name}", status="completed",
                     created_at=stamp.astimezone(timezone.utc).replace(tzinfo=None), summary_json={"research": research})

    start_at = receipt["published"].astimezone(timezone.utc).replace(tzinfo=None)
    end_at = end.astimezone(timezone.utc).replace(tzinfo=None)
    other_market = "indmoney_us" if portfolio == "india" else "india"
    async with postgres_db.sessions() as db:
        owner_workflow = await db.get(workflow, 7001)
        owner_workflow.portfolio = portfolio
        db.add(User(id=8, email="validation-other@example.test", username="validation-other", password_hash="unused"))
        await db.flush()
        db.add_all([workflow(id=8001, user_id=8, portfolio=portfolio, sequence=51, label="Other owner"),
                    workflow(id=7002, user_id=7, portfolio=other_market, sequence=52, label="Other market")])
        await db.flush()
        db.add_all([saved_packet(7001, "earlier", end - timedelta(seconds=1), {"version": 3}),
                    saved_packet(7001, "target", end, packet),
                    saved_packet(8001, "owner", end, {"version": 3}),
                    saved_packet(7002, "market", end, {"version": 3})])
        await db.commit()

        archives, limited = await validation.read_archives(db, owner_scope, start_at, end_at, requested)
        assert not limited
        assert len(archives) == 1
        stamp, projected = archives[0]
        assert stamp == end
        assert set(projected["listings"]) == requested
        assert list(projected["technical"])[0] == outside
        assert projected["calendars"] == packet["calendars"]
        decision = validation.parse_receipt(receipt, portfolio)
        options = {"report_at": end, "portfolio": portfolio, "top": 1, "cost_bps": 10}
        broad = validation.statistics([decision], [(end, packet)], **options)
        assert broad["holdout", 5, "active"]
        assert validation.statistics([decision], archives, **options) == broad

        later = end + timedelta(days=1)
        db.add(saved_packet(7001, "later", later, {"version": 3}))
        await db.commit()
        monkeypatch.setattr(validation, "PACKET_LIMIT", 1)
        metadata, limited = await validation.read_archives(db, owner_scope, start_at, end_at + timedelta(days=1), set())
        assert metadata == [(stamp, {"version": 3})]
        assert limited


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio,listing,benchmark", [
    ("india", "NSE:ALPHA", "NSE:NIFTYBEES"),
    ("indmoney_us", "NASDAQ:ALPHA", "NYSEARCA:SPY"),
])
async def test_strategy_archive_projection_preserves_saved_evidence(postgres_db, portfolio, listing, benchmark):
    from app.domains.scorecards.evaluation import archived_market_data

    venue = benchmark.split(":", 1)[0]
    day = "2026-01-02"
    calendar_only_day = "2026-01-05"
    older = {"kind": "daily_bar", "as_of": f"{day}T15:00:00+00:00", "open": 100, "close": 102}
    newer = {**older, "close": 105}
    unrelated = f"{listing.split(':', 1)[0]}:OTHER"

    async with postgres_db.sessions() as db:
        workflow = await db.get(AutoRebalanceWorkflow, 7001)
        workflow.portfolio = portfolio
        db.add(User(id=8, email="other@example.test", username="other", password_hash="unused"))
        await db.flush()
        db.add(AutoRebalanceWorkflow(id=8001, user_id=8, portfolio=portfolio, sequence=1, label="Other owner"))
        await db.flush()
        packets = [
            (7001, {"version": 2, "benchmark_listing": benchmark, "benchmark": [older],
                    "listings": {listing: [older], unrelated: [older]}}),
            (7001, {"version": 2, "benchmark_listing": benchmark, "listings": ["malformed legacy value"]}),
            (7001, {"version": 2, **({"benchmark_listing": benchmark} if portfolio == "indmoney_us" else {}),
                    "listings": {listing: [newer]}}),
            (7001, {"version": 2, "benchmark_listing": None, "listings": {listing: [{**newer, "close": 300}]}}),
            (7001, {"version": 3, "benchmark_listing": benchmark, "calendars": {venue: {calendar_only_day: {}}},
                    "benchmark": [{**newer, "close": 400}], "listings": {listing: [{**newer, "close": 400}]}}),
            (8001, {"version": 2, "benchmark_listing": benchmark, "benchmark": [{**newer, "close": 500}]}),
        ]
        for index, (workflow_id, research) in enumerate(packets):
            db.add(AutoRebalanceWorkflowStage(workflow_id=workflow_id, stage=f"sc1.p.{index}",
                                             status="completed", summary_json={"research": research}))
        await db.commit()

        broad_benchmark, broad_zone, broad_prices, broad_calendar = await archived_market_data(db, OWNER.id, portfolio)
        scoped_benchmark, scoped_zone, scoped_prices, scoped_calendar = await archived_market_data(
            db, OWNER.id, portfolio, listings={listing},
        )
        assert (scoped_benchmark, scoped_zone, scoped_calendar) == (broad_benchmark, broad_zone, broad_calendar)
        assert scoped_calendar == {calendar_only_day}
        assert scoped_prices == {key: broad_prices[key] for key in (listing, benchmark)}
        assert scoped_prices[listing][day] == newer
        assert scoped_prices[benchmark][day] == older

        _, _, benchmark_only, retained_calendar = await archived_market_data(db, OWNER.id, portfolio, listings=set())
        assert benchmark_only == {benchmark: broad_prices[benchmark]}
        assert retained_calendar == scoped_calendar


@pytest.mark.anyio
@pytest.mark.parametrize("portfolio", ["india", "indmoney_us"])
async def test_screener_start_can_overlap_swing_insert(postgres_db, monkeypatch, portfolio):
    from app.domains.runs.run_identity import guard_workflow_dispatch
    from app.domains.scorecards import workflow_screeners

    async with postgres_db.sessions() as db:
        workflow = await db.get(AutoRebalanceWorkflow, 7001)
        workflow.portfolio = portfolio
        await db.commit()

    swing_locked_workflow = asyncio.Event()
    screener_locked_owner = asyncio.Event()
    wake = asyncio.Event()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(screener_wake=wake)))
    native_us = portfolio == "indmoney_us"
    screen_ids = ["csv", "trend-pullback", "tight-base", "base-reclaim"] if native_us else ["bottom"]

    async def screener_guard(*args):
        screener_locked_owner.set()
        await guard_workflow_dispatch(*args)

    monkeypatch.setattr(workflow_screeners, "guard_workflow_dispatch", screener_guard)

    async def start_screener():
        await swing_locked_workflow.wait()
        async with postgres_db.sessions() as db:
            return await workflow_screeners.start_workflow_runs(
                42, request, db, OWNER,
                workflow_screeners.ScreenSelection(screen_ids=screen_ids, us_rule_capture=native_us), portfolio,
            )

    async def create_swing():
        async with postgres_db.sessions() as db:
            await guard_workflow_dispatch(db, OWNER.id, portfolio, 42)
            swing_locked_workflow.set()
            await screener_locked_owner.wait()
            run = Run(user_id=OWNER.id, prompt="Swing Scan", prompt_preview="Swing Scan",
                      auto_rebalance_portfolio=portfolio, auto_rebalance_sequence=42)
            db.add(run)
            await db.commit()
            return run.id

    run_id, screens = await asyncio.wait_for(asyncio.gather(create_swing(), start_screener()), timeout=5)
    assert run_id is not None
    assert set(screens) == set(screen_ids)
    assert all(screen["status"] == "queued" for screen in screens.values())
    assert wake.is_set()


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["simultaneous_first_writes", "delayed_retry_after_completion"])
async def test_parent_lock_serializes_real_sessions_and_refreshes_stale_identity_map(postgres_db, case):
    first_locked = asyncio.Event()
    release_first = asyncio.Event()
    second_attempted = asyncio.Event()
    second_locked = asyncio.Event()

    class FirstSession(AsyncSession):
        async def execute(self, statement, *args, **kwargs):
            result = await super().execute(statement, *args, **kwargs)
            if getattr(statement, "_for_update_arg", None) is not None:
                first_locked.set()
                await asyncio.wait_for(release_first.wait(), timeout=5)
            return result

    class SecondSession(AsyncSession):
        async def execute(self, statement, *args, **kwargs):
            is_lock = getattr(statement, "_for_update_arg", None) is not None
            if is_lock:
                second_attempted.set()
            result = await super().execute(statement, *args, **kwargs)
            if is_lock:
                second_locked.set()
            return result

    async def write(db, stage, status, **fields):
        return await routes.update_auto_rebalance_stage(
            "india", 42, stage, AutoRebalanceStageUpdateRequest(status=status, **fields), db, OWNER,
        )

    if case == "delayed_retry_after_completion":
        async with postgres_db.sessions() as db:
            await write(db, "sync", "completed", completed_at=START)
            for stage in ("threats", "swing", "rebalance", "technical"):
                await write(db, stage, "skipped", completed_at=START)

    async with FirstSession(postgres_db.engine, expire_on_commit=False) as first, SecondSession(
        postgres_db.engine, expire_on_commit=False,
    ) as second:
        # Deliberately retain stale parent and relationship state. The locked
        # route read must refresh it after another session commits.
        stale = (await second.execute(select(AutoRebalanceWorkflow).options(
            selectinload(AutoRebalanceWorkflow.stages),
        ))).scalar_one()
        assert stale.status in {"queued", "processing"}
        if case == "simultaneous_first_writes":
            first_call = write(first, "sync", "processing", started_at=START)
            second_call = write(second, "sync", "completed", completed_at=FINISH)
        else:
            first_call = write(first, "actionables", "completed", completed_at=FINISH)
            second_call = write(second, "sync", "processing", completed_at=LATE, error_message="stale")
        first_task = asyncio.create_task(first_call)
        second_task = None
        try:
            await asyncio.wait_for(first_locked.wait(), timeout=5)
            second_task = asyncio.create_task(second_call)
            await asyncio.wait_for(second_attempted.wait(), timeout=5)
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(second_locked.wait(), timeout=0.15)
            release_first.set()
            results = await asyncio.wait_for(asyncio.gather(first_task, second_task), timeout=10)
        finally:
            release_first.set()
            if second_task is None:
                second_call.close()
            for task in (first_task, second_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(*(task for task in (first_task, second_task) if task is not None), return_exceptions=True)

    assert second_locked.is_set()
    assert results[1].status == "completed"
    async with postgres_db.sessions() as db:
        workflow = await db.get(AutoRebalanceWorkflow, 7001)
        sync = (await db.execute(select(AutoRebalanceWorkflowStage).where(
            AutoRebalanceWorkflowStage.stage == "sync",
        ))).scalar_one()
        count = await db.scalar(select(func.count()).select_from(AutoRebalanceWorkflowStage))
        events = await db.scalar(select(func.count()).select_from(ActivityLog))
        if case == "simultaneous_first_writes":
            assert (workflow.status, workflow.current_stage, count, events) == ("processing", "sync", 1, 1)
            assert sync.completed_at == FINISH
        else:
            assert (workflow.status, workflow.current_stage, count, events) == ("completed", "actionables", 6, 2)
            assert workflow.completed_at == FINISH
            assert sync.completed_at == START and sync.error_message is None
    assert postgres_db.dispatch.call_count == events


@pytest.mark.anyio
async def test_simultaneous_overall_email_requests_share_one_durable_outbox_event(postgres_db, monkeypatch):
    from app.domains.runs.schemas import AutoRebalanceCompletionEmailRequest

    class LegacyRedis:
        calls = 0

        async def get(self, key):
            self.calls += 1
            return None

        async def aclose(self):
            pass

    redis = LegacyRedis()
    monkeypatch.setattr(routes, "_get_redis", lambda: redis)
    async with postgres_db.sessions() as db:
        for stage in routes.AUTO_REBALANCE_STAGE_ORDER:
            await routes.update_auto_rebalance_stage(
                "india", 42, stage,
                AutoRebalanceStageUpdateRequest(status="completed" if stage == "actionables" else "skipped", completed_at=FINISH),
                db, OWNER,
            )
    body = AutoRebalanceCompletionEmailRequest(portfolio="india", sequence=42, label="client", completed_at=LATE)

    async def queue():
        async with postgres_db.sessions() as db:
            return await routes.queue_auto_rebalance_completion_email(body, OWNER, db)

    results = await asyncio.wait_for(asyncio.gather(queue(), queue()), timeout=10)
    assert sorted(result["status"] for result in results) == ["already_queued", "queued"]
    async with postgres_db.sessions() as db:
        rows = (await db.execute(select(ActivityLog).where(ActivityLog.resource_id == 7001))).scalars().all()
        assert len(rows) == 1 and rows[0].action == "completion.pending"
        event_id = rows[0].id
    assert [call.args for call in postgres_db.dispatch.call_args_list].count((event_id,)) == 1
    assert redis.calls == 1


@pytest.mark.anyio
async def test_india_basket_chart_reads_saved_calendar_with_aware_final(postgres_db, monkeypatch):
    """Exercise asyncpg's real naive-UTC Stage timestamp binding."""
    from fastapi import Response
    from app.domains.scorecards import og_advice_routes, storage

    manifest = {"as_of": START.isoformat(), "strategy": "og"}
    revision = SimpleNamespace(id=17, manifest=manifest, row=SimpleNamespace(workflow_id=7001))
    final = SimpleNamespace(data={"revision_id": 17}, row=SimpleNamespace(created_at=FINISH))
    calendar = [{"date": "2026-01-02"}]

    async def lookup(db, uid, portfolio, kind, record, *, sequence):
        assert (uid, portfolio, sequence) == (OWNER.id, "india", 42)
        return revision if kind == "revision" else final

    async def chart(db, portfolio, inputs, final_at, *, calendar_events=None):
        assert inputs is manifest and final_at == FINISH
        assert calendar_events == calendar
        return {"rows": {}}

    monkeypatch.setattr(og_advice_routes.storage, "lookup", lookup)
    monkeypatch.setattr(og_advice_routes, "basket_chart_reviews", chart)
    async with postgres_db.sessions() as db:
        db.add(AutoRebalanceWorkflowStage(workflow_id=7001,
            stage=storage.stage_key("packet", "technical-v3", revision.id), status="completed",
            created_at=START.replace(tzinfo=None), summary_json={"research": {"calendar_events": calendar}}))
        await db.commit()
        assert await og_advice_routes.basket_chart_review(
            "india", 42, revision.id, Response(), 99, db, OWNER
        ) == {"rows": {}}


@pytest.mark.anyio
async def test_postgres_rotation_retains_both_market_history_and_reverse_rollback(postgres_db, monkeypatch):
    from test_rebalance_workflow_events import test_rotation_preserves_hot_and_failed_runs_and_search
    await test_rotation_preserves_hot_and_failed_runs_and_search(postgres_db, monkeypatch)

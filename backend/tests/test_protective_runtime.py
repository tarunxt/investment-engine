from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from dataclasses import replace
import asyncio

import pytest
from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.infrastructure.database.base import Base
from app.domains.portfolio_events.protective_contract import Membership, QualifiedPolicy, TradeReceipt, plan_from_shadow
from app.domains.portfolio_events.protective_math import Calibration
from app.domains.portfolio_events.protective_models import (
    ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent, ProtectiveEventUpdate, ProtectiveMail)
from app.domains.portfolio_events.protective_runtime import activate, evaluate_trade, acknowledge, resolve
from app.domains.portfolio_events.protective_read import add_technical_runtime
from app.domains.portfolio_events.protective_mail import claim_one, finish, Delivery, message_for

AT = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
# All values, users, feeds and receipts are explicitly synthetic test fixtures.
TABLES = [ProtectivePosition.__table__, ProtectiveLevelRevision.__table__, ProtectiveEvent.__table__,
          ProtectiveEventUpdate.__table__, ProtectiveMail.__table__]


def fixture(market="india", feed=None):
    m = Membership(1, market, "NSE:FIXTURE" if market == "india" else "NASDAQ:FIXTURE",
        "test-identity", "test-lifecycle", "INR" if market == "india" else "USD",
        "split-basis-v1", D(10), "test-capture", AT-timedelta(days=2), AT+timedelta(hours=2), "test-holding")
    p = QualifiedPolicy(1, market, Calibration("fixture-k", D("1.5"), 1, D(".20")),
        "test-holdout", "test-entitlement", feed or ("upstox-exchange-trade" if market == "india" else "alpaca-sip-trade"),
        AT-timedelta(days=1), AT+timedelta(hours=1), timedelta(seconds=30), D(".02"))
    proposals = {"csv": {"market": market, "listing": m.listing, "identity": m.identity, "currency": m.currency,
        "status": "Shadow support", "applicability": "Applicable", "support": 100, "atr14": 2,
        "support_date": "fixture", "decision_at": (AT-timedelta(days=3)).isoformat(),
        "received_at": (AT-timedelta(days=2)).isoformat(), "basis": "fixture-adjusted",
        "source_url": "https://example.invalid/test-only"}}
    return m, p, proposals


def trade(m, p, seconds, price, ident=None):
    stamp = AT + timedelta(seconds=seconds)
    return TradeReceipt(m.listing, m.identity, m.denomination, m.currency, p.feed, p.entitlement_receipt,
        ident or f"test-{seconds}", stamp, stamp, D(price), AT-timedelta(hours=1),
        AT+timedelta(hours=1), "fixture-calendar", True)


async def create(db, m, p, props, now=AT):
    return await activate(db, membership=m, policy=p, proposals=props, selected_card="csv", input_revision=123,
        shadow_receipt=456, tick=D(".05"), baseline_kind="Reviewed current baseline",
        selection_reason="Synthetic fixture review only", now=now)


async def setup():
    # Import full model metadata in normal CI; allow standalone local fixture
    # without loading unrelated legacy modules.
    users = Base.metadata.tables.get("users")
    if users is None:
        users = Table("users", Base.metadata, Column("id", Integer, primary_key=True),
                      Column("email", String), Column("is_verified", Boolean), Column("is_active", Boolean))
        values = [{"id": 1, "email": "fixture@example.invalid", "is_verified": True, "is_active": True}]
    else:
        values = [{"id": 1, "email": "fixture@example.invalid", "username": "fixture", "password_hash": "fixture",
                   "role": "USER", "is_verified": True, "is_active": True}]
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all, tables=[users, *TABLES])
        await c.execute(users.insert(), values)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.parametrize("market,feed", [("india", "upstox-exchange-trade"), ("us", "alpaca-sip-trade"), ("us", "alpaca-iex-trade")])
def test_level_gap_event_replay_ack_recovery_outbox(market, feed):
    async def run():
        engine, factory = await setup()
        try:
            m, p, props = fixture(market, feed)
            async with factory() as db:
                level = await create(db, m, p, props)
                assert D(level.level) == D("97")
                weaker = {"csv": {**props["csv"], "support": 99}}
                old = await create(db, m, p, weaker, AT+timedelta(seconds=1))
                assert old.id == level.id
                await db.commit()
            async with factory() as db:
                first = trade(m, p, 2, 97)
                event = await evaluate_trade(db, membership=m, policy=p, receipt=first, now=first.received_at)
                assert event.state == "Active" and D(event.trigger["distance_percent"]) == 0
                eid = event.id
                await db.commit()
            async with factory() as db:
                assert await evaluate_trade(db, membership=m, policy=p, receipt=first, now=AT+timedelta(seconds=3)) is None
                gap = trade(m,p,4,90)
                second = await evaluate_trade(db, membership=m, policy=p, receipt=gap, now=gap.received_at)
                assert second.id == eid
                assert await db.scalar(select(func.count()).select_from(ProtectiveMail)) == 1
                assert await acknowledge(db, owner=2, market=market, event_id=eid, now=gap.received_at) is None
                ack = await acknowledge(db, owner=1, market=market, event_id=eid, now=gap.received_at)
                assert ack.acknowledged_at and ack.resolved_at is None
                recovered = trade(m,p,5,102)
                result = await evaluate_trade(db, membership=m, policy=p, receipt=recovered, now=recovered.received_at)
                assert result.id == eid and result.state == "Recovered" and result.resolved_at is None
                pos = await db.scalar(select(ProtectivePosition))
                if feed == "alpaca-iex-trade":
                    assert pos.status == "Coverage limited"
                row = await claim_one(db, owner=1, now=recovered.received_at)
                assert row.event_id == eid and row.attempts == 1
                msg = message_for(result,pos,"fixture@example.invalid","sender@example.invalid",row.message_id)
                assert eid in msg["Message-ID"] and "manual exit review" in msg.get_body(("plain",)).get_content()
                assert not await finish(db,event_id=eid,claim="wrong",delivery=Delivery("Accepted","OK"),now=recovered.received_at)
                assert await finish(db,event_id=eid,claim=row.claim,delivery=Delivery("Pending","PRE_SEND"),now=recovered.received_at)
                await db.commit()
            async with factory() as db:
                n=AT+timedelta(seconds=36)
                row=await claim_one(db,owner=1,now=n)
                assert row.attempts==2
                await finish(db,event_id=eid,claim=row.claim,delivery=Delivery("Ambiguous","UNKNOWN"),now=n)
                await db.commit()
            async with factory() as db:
                assert await claim_one(db,owner=1,now=AT+timedelta(minutes=10)) is None
                projection = {"capture_valid": True,"capture_key":m.capture_key,"captured_at":m.captured_at.isoformat(),
                    "technical": {}, "rows":[{"listing":m.listing,"identity":m.identity}]}
                projected=await add_technical_runtime(db,owner=1,market=market,projection=projection,now=AT+timedelta(seconds=40))
                assert projected["events"][0]["id"]==eid and projected["active_events"]==1 and projected["unread_events"]==0
                assert projected["rows"][0]["risk_exit_status"]=="Urgent Exit Review"
                assert projected["events"][0]["email_status"]=="Ambiguous"
                resolved=await resolve(db,owner=1,market=market,event_id=eid,reason="Synthetic manual decision",now=AT+timedelta(minutes=1))
                assert resolved.resolved_at and resolved.trigger["price"]=="97"
                await db.commit()
            async with factory() as db:
                assert await db.scalar(select(func.count()).select_from(ProtectiveEventUpdate)) == 4
        finally:
            await engine.dispose()
    asyncio.run(run())


@pytest.mark.parametrize("change", ["stale","identity","denomination","feed","session","membership","condition"])
def test_ineligible_data_cannot_emit_breach(change):
    async def run():
        engine,factory=await setup()
        try:
            m,p,props=fixture()
            async with factory() as db:
                await create(db,m,p,props)
                r=trade(m,p,2,90); now=r.received_at
                if change=="stale": now+=timedelta(seconds=31)
                elif change=="identity": r=replace(r,identity="different")
                elif change=="denomination": r=replace(r,denomination="split")
                elif change=="feed": r=replace(r,feed="display")
                elif change=="session": r=replace(r,session_open=now+timedelta(minutes=1))
                elif change=="membership": m=replace(m,valid_until=now)
                elif change=="condition": r=replace(r,condition_eligible=False)
                assert await evaluate_trade(db,membership=m,policy=p,receipt=r,now=now) is None
                assert await db.scalar(select(func.count()).select_from(ProtectiveEvent))==0
                await db.commit()
        finally: await engine.dispose()
    asyncio.run(run())


def test_no_default_policy_and_no_cross_venue_support():
    m,p,props=fixture()
    for policy,proposal in [(replace(p,validation_receipt=""),props), (p,{"csv":{**props["csv"],"listing":"BSE:FIXTURE"}})]:
        with pytest.raises(ValueError):
            plan_from_shadow(membership=m,policy=policy,proposals=proposal,card="csv",input_revision=1,receipt=2,
                tick=D(".05"),baseline_kind="Reviewed current baseline",selection_reason="fixture",now=AT)


def test_source_qualification_no_purchase_iex_is_limited_and_india_exact_venue():
    from app.domains.portfolio_events.protective_sources import SessionReceipt, source_trade
    m,p,_=fixture()
    now=AT+timedelta(seconds=5)
    session=SessionReceipt("india","NSE",AT-timedelta(hours=1),AT+timedelta(hours=1),"test-session",AT,True)
    india={"instrument":m.listing,"isin":m.identity,"currency":"INR","provider":"Upstox","price_kind":"last_trade",
           "instrument_token":"NSE_EQ|"+m.identity,"price":98,"as_of":now.isoformat(),"received_at":now.isoformat()}
    assert source_trade(india,membership=m,policy=p,session=session,now=now)
    assert not source_trade({**india,"instrument_token":"BSE_EQ|"+m.identity},membership=m,policy=p,session=session,now=now)
    assert not source_trade(india,membership=m,policy=p,session=replace(session,regular=False),now=now)
    m,p,_=fixture("us","alpaca-iex-trade")
    m=replace(m,identity='us:["SEC:1:FIXTURE","XNAS","FIXTURE"]')
    session=replace(session,market="us",listing_venue="NASDAQ")
    us={"instrument":m.listing,"security_id":"SEC:1:FIXTURE","listing_mic":"XNAS","share_class":"FIXTURE",
        "currency":"USD","provider":"Alpaca","feed":"iex","execution_venue":"V","trade_id":1,
        "trade_conditions":["@"],"price_kind":"last_trade","price":95,"as_of":now.isoformat(),"received_at":now.isoformat()}
    assert source_trade(us,membership=m,policy=p,session=session,now=now,eligible_iex_conditions=("@",))
    for patch in ({"price_kind":"bid_ask_midpoint"},{"execution_venue":"Q"},{"trade_conditions":["?" ]},
                  {"feed":"sip"},{"listing_mic":"XNYS"},{"trade_id":None}):
        assert not source_trade({**us,**patch},membership=m,policy=p,session=session,now=now,eligible_iex_conditions=("@",))
    assert not source_trade(us,membership=m,policy=p,session=session,now=now)


def test_expired_sending_claim_is_ambiguous_not_retried():
    async def run():
        engine,factory=await setup()
        try:
            m,p,props=fixture()
            async with factory() as db:
                await create(db,m,p,props)
                r=trade(m,p,2,90)
                evt=await evaluate_trade(db,membership=m,policy=p,receipt=r,now=r.received_at)
                assert evt.trigger["price"]=="90"
                mail=await claim_one(db,owner=1,now=r.received_at)
                key=mail.event_id
                await db.commit()
            async with factory() as db:
                assert await claim_one(db,owner=1,now=AT+timedelta(minutes=3)) is None
                mail=await db.get(ProtectiveMail,key)
                assert mail.state=="Ambiguous" and mail.attempts==1
                await db.commit()
        finally: await engine.dispose()
    asyncio.run(run())


def test_manual_resolution_does_not_realert_same_breach_until_verified_recovery():
    async def run():
        engine,factory=await setup()
        try:
            m,p,props=fixture()
            async with factory() as db:
                await create(db,m,p,props)
                r=trade(m,p,1,90)
                evt=await evaluate_trade(db,membership=m,policy=p,receipt=r,now=r.received_at)
                await resolve(db,owner=1,market=m.market,event_id=evt.id,reason="Synthetic review",now=r.received_at)
                r=trade(m,p,2,89)
                assert await evaluate_trade(db,membership=m,policy=p,receipt=r,now=r.received_at) is None
                r=trade(m,p,3,105)
                assert await evaluate_trade(db,membership=m,policy=p,receipt=r,now=r.received_at) is None
                r=trade(m,p,4,90)
                next_event=await evaluate_trade(db,membership=m,policy=p,receipt=r,now=r.received_at)
                assert next_event.id!=evt.id
                assert await db.scalar(select(func.count()).select_from(ProtectiveMail))==2
                await db.commit()
        finally: await engine.dispose()
    asyncio.run(run())


def test_unadmitted_monitor_never_calls_reader():
    from app.domains.portfolio_events.protective_monitor import run_cycle
    async def forbidden(*args):
        raise AssertionError("No provider dispatch permitted")
    result=asyncio.run(run_cycle(None,[object()],allowed=False,reader=forbidden))
    assert result=={"checked":0,"blocked":1,"provider_batches":0}

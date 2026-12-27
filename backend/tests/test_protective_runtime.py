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
    ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent, ProtectiveEventUpdate, ProtectiveMail, ProtectiveMailTest)
from app.domains.portfolio_events.protective_runtime import activate, evaluate_trade, acknowledge, resolve
from app.domains.portfolio_events.protective_read import add_technical_runtime
from app.domains.portfolio_events.protective_mail import claim_one, finish, Delivery, message_for

AT = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
# All values, users, feeds and receipts are explicitly synthetic test fixtures.
TABLES = [ProtectivePosition.__table__, ProtectiveLevelRevision.__table__, ProtectiveEvent.__table__,
          ProtectiveEventUpdate.__table__, ProtectiveMail.__table__, ProtectiveMailTest.__table__]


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
    from app.domains.portfolio_events.protective_sources import SessionReceipt
    session = SessionReceipt(m.market,m.listing.split(":")[0],AT-timedelta(hours=1),
        AT+timedelta(hours=1),"fixture-calendar",AT-timedelta(hours=2),True)
    return await activate(db, membership=m, policy=p, proposals=props, selected_card="csv", input_revision=123,
        shadow_receipt=456, tick=D(".05"), baseline_kind="Reviewed current baseline",
        selection_reason="Synthetic fixture review only", now=now, session=session,
        eligible_iex_conditions=("@",) if p.feed=="alpaca-iex-trade" else ())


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


@pytest.mark.parametrize("change", ["stale","identity","denomination","feed","session","membership","condition","capture","entitlement","calendar"])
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
                elif change=="capture": m=replace(m,capture_key="different")
                elif change=="entitlement": p=replace(p,entitlement_receipt="different"); r=replace(r,source_receipt="different")
                elif change=="calendar": r=replace(r,calendar_receipt="different")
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


def test_renew_reviewed_session_no_rebalance_or_level_movement():
    from app.domains.portfolio_events.protective_runtime import renew_runtime_admission
    from app.domains.portfolio_events.protective_sources import SessionReceipt
    async def run():
        engine,factory=await setup()
        try:
            m,p,props=fixture()
            # Synthetic policy spans multiple sessions.
            p=replace(p,valid_until=AT+timedelta(days=4))
            async with factory() as db:
                first=await create(db,m,p,props)
                event=await evaluate_trade(db,membership=m,policy=p,receipt=trade(m,p,2,90),now=AT+timedelta(seconds=2))
                eid,first_id=event.id,first.id
                await db.commit()
            async with factory() as db:
                tomorrow=AT+timedelta(days=3)
                member=replace(m,capture_key="second-verified-capture",captured_at=tomorrow-timedelta(hours=1),
                    valid_until=tomorrow+timedelta(hours=2),evidence_receipt="second-membership")
                session=SessionReceipt(m.market,m.listing.split(":")[0],tomorrow,
                    tomorrow+timedelta(hours=1),"next-calendar",tomorrow-timedelta(hours=1),True)
                kwargs=dict(membership=member,policy=p,session=session,now=tomorrow,
                    continuity_receipt="reviewed-unchanged-lifecycle",denomination_receipt="reviewed-same-basis")
                for patch in ({"membership":replace(member,denomination="split")},
                              {"session":replace(session,regular=False)},
                              {"continuity_receipt":""},
                              {"policy":replace(p,maximum_age=timedelta(seconds=40))}):
                    with pytest.raises(ValueError):
                        await renew_runtime_admission(db,**{**kwargs,**patch})
                updated=await renew_runtime_admission(db,**kwargs)
                repeat=await renew_runtime_admission(db,**kwargs)
                assert updated.id==repeat.id and updated.prior_id==first_id
                assert updated.revision==2 and D(updated.level)==D("97")
                r=replace(trade(member,p,2,90),observed_at=tomorrow+timedelta(seconds=2),
                          received_at=tomorrow+timedelta(seconds=2),session_open=session.opens,
                          session_close=session.closes,calendar_receipt=session.receipt)
                result=await evaluate_trade(db,membership=member,policy=p,receipt=r,now=r.received_at)
                assert result.id==eid
                assert await db.scalar(select(func.count()).select_from(ProtectiveMail))==1
                await db.commit()
        finally: await engine.dispose()
    asyncio.run(run())


def _replay_fixture(market, day, key, *, gap=False):
    from app.domains.portfolio_events.protective_replay import ReplayCase, ReplayBar
    t=AT+timedelta(days=day)
    a=t+timedelta(days=1); b=t+timedelta(days=2)
    currency="INR" if market=="india" else "USD"
    return ReplayCase(key,market,"NSE:FIXTURE" if market=="india" else "NASDAQ:FIXTURE",
        "fixture-identity",currency,"same-basis",t,t,D(100),D(2),D(".05"),D(105),D(10),
        "fixture-setup","fixture-entry","fixture-calendar","fixture-action-window",(a,b),
        (ReplayBar(a,a,D(90 if gap else 101),D(108),D(89 if gap else 96),D(103),
                   "fixture-bar-a","same-basis"),
         ReplayBar(b,b,D(102),D(110),D(100),D(109),"fixture-bar-b","same-basis")),
        D(2),D(3),"fixture-matched-charge-model")


def test_protective_after_cost_frozen_cohort_gap_and_no_lookahead():
    from app.domains.portfolio_events.protective_replay import compare_frozen_cohorts
    for market in ("india","us"):
        d=_replay_fixture(market,0,"dev")
        h=_replay_fixture(market,5,"holdout",gap=True)
        c=Calibration("fixture-k",D("1.5"),1,D(".2"))
        args=dict(market=market,development=[d],holdout=[h],candidates=[c],known_at=AT+timedelta(days=9))
        out=compare_frozen_cohorts(**args)
        assert out["status"]=="Review only" and out["activation_eligible"] is False
        assert out["frozen_digest"]==compare_frozen_cohorts(**args)["frozen_digest"]
        row=out["results"][0]["holdout"]["rows"][0]
        assert D(row["level"])==D("97") and row["kind"]=="Opening gap"
        assert D(row["lower_observed_mark"])==89 and D(row["upper_observed_mark"])==90
        assert D(row["lower_delta"]) < D(row["upper_delta"]) < 0
        for incomplete in (replace(h,charge_model_receipt=None),replace(h,bars=h.bars[:1]),
                           replace(h,support_received_at=h.decision_at+timedelta(seconds=1)),
                           replace(h,bars=(replace(h.bars[0],denomination="split"),h.bars[1]))):
            failed=compare_frozen_cohorts(**{**args,"holdout":[incomplete]})
            assert failed["status"]=="Evidence Pending"
            assert failed["results"][0]["holdout"]["assessed"]==0
            assert failed["results"][0]["holdout"]["equal_case_mean"] is None
        with pytest.raises(ValueError):
            compare_frozen_cohorts(**{**args,"holdout":[replace(h,decision_at=d.decision_at)]})


def test_reviewed_calendar_halfday_holiday_and_timezone():
    from datetime import date
    from zoneinfo import ZoneInfo
    from app.domains.portfolio_events.protective_sources import session_from_reviewed_schedule
    for market, venue, zone, start, end, day in (
        ("india", "NSE", "Asia/Kolkata", (9,15), (15,30), date(2026,12,28)),
        ("us", "NASDAQ", "America/New_York", (9,30), (13,0), date(2026,12,24)),
        ("us", "NYSE", "America/New_York", (9,30), (16,0), date(2026,7,6)),
    ):
        opens=datetime(day.year,day.month,day.day,*start,tzinfo=ZoneInfo(zone))
        closes=datetime(day.year,day.month,day.day,*end,tzinfo=ZoneInfo(zone))
        args=dict(market=market,venue=venue,local_date=day,state="Regular",opens=opens,
                  closes=closes,source_receipt="synthetic-review",known_at=opens-timedelta(days=1),now=opens)
        session=session_from_reviewed_schedule(**args)
        assert session and session.opens==opens and session.closes==closes
        for patch in ({"state":"Closed"},{"state":"Special"},{"source_receipt":""},
                      {"venue":"Other"},{"local_date":day+timedelta(days=1)},
                      {"opens":opens-timedelta(minutes=30)},{"known_at":opens+timedelta(minutes=1)},
                      {"now":closes}):
            assert session_from_reviewed_schedule(**{**args,**patch}) is None


def test_shadow_research_grid_exact_tick_and_no_active_selection():
    from app.domains.portfolio_events.protective_research import research_grid
    m,p,props=fixture()
    row = {**props["csv"], "bar_revision": "fixture-bar"}
    cutoff = m.captured_at.isoformat()
    tick = {"isin":m.identity,"tick":".05","observed_at":cutoff}
    result = research_grid(row, market=m.market, listing=m.listing, identity=m.identity,
                           cutoff=cutoff, master=tick, master_source="https://example.invalid/test")
    assert result["status"] == "Shadow scenarios"
    assert [D(s["rounded_shadow"]) for s in result["scenarios"]] == [D(99),D(98),D(97),D(96)]
    assert "active_level" not in result and "proposed_stop" not in result
    for wrong in [None, {**tick,"isin":"another"}, {**tick,"observed_at":AT.isoformat()},
                  {**tick,"observed_at":(m.captured_at-timedelta(days=2)).isoformat()}]:
        result = research_grid(row, market=m.market, listing=m.listing, identity=m.identity,
                               cutoff=cutoff, master=wrong, master_source="https://example.invalid/test")
        assert result["status"] == "Unrounded sensitivity only"
        assert all(s["rounded_shadow"] is None for s in result["scenarios"])
    for wrong in [{**row,"listing":"BSE:FIXTURE"}, {**row,"received_at":AT.isoformat()},
                  {**row,"atr14":"NaN"}, {**row,"currency":"USD"}]:
        result = research_grid(wrong, market=m.market, listing=m.listing, identity=m.identity,
                               cutoff=cutoff, master=tick, master_source="https://example.invalid/test")
        assert not result["scenarios"]


def test_current_capture_exact_lifecycle_membership_units():
    from types import SimpleNamespace
    from app.domains.portfolio_events.protective_research import exact_membership_units
    for market in ("india","us"):
        m,_,_=fixture(market)
        row=SimpleNamespace(listing=m.listing,identity=m.identity,units=10.0)
        assert exact_membership_units([row],[],m)
        assert not exact_membership_units([row,row],[],m)
        assert not exact_membership_units([],[],m)
        assert not exact_membership_units([row],[{"listing":m.listing}],m)
        assert not exact_membership_units([row],[],replace(m,units=D("9")))
        assert not exact_membership_units([row],[],replace(m,identity="another"))


def test_non_incident_mail_test_one_shot_owner_bound_and_retry():
    from types import SimpleNamespace
    from app.domains.portfolio_events.protective_mail_test import run_test, read_test, enqueue_test, APPROVAL_UNTIL
    async def run():
        engine,factory=await setup()
        at=datetime(2026,12,25,5,tzinfo=UTC)
        settings=SimpleNamespace(protective_mail_owner_id=1,protective_mail_recipient="fixture@example.invalid",
            smtp_host="fixture.example.invalid",smtp_port=587,smtp_user=None,smtp_password=None,
            smtp_from_email="sender@example.invalid")
        sent=[]
        def transport(msg):
            sent.append(msg)
            assert "TEST ONLY" in msg["Subject"]
            assert "No sell recommendation" in msg.get_body(("plain",)).get_content()
            return Delivery("Pending","SMTP_PRE_SEND_FAILURE") if len(sent)==1 else Delivery("Accepted","SMTP_ACCEPTED")
        try:
            async with factory() as db:
                r=await run_test(db,owner=2,settings=settings,now=at,transport=transport,clock=lambda:at)
                assert r["status"]=="Blocked" and not sent
            async with factory() as db:
                enqueued=await enqueue_test(db,owner=1,settings=settings,now=at)
                assert enqueued["status"]=="Pending" and enqueued["attempts"]==0 and not sent
            async with factory() as db:
                r=await run_test(db,owner=1,settings=settings,now=at,transport=transport,clock=lambda:at)
                assert r["test_id"]==enqueued["test_id"]
                assert r["status"]=="Pending" and r["attempts"]==1 and len(sent)==1
                assert [x["state"] for x in r["history"]]==["Pending","Sending","Pending"]
                test_id=r["test_id"]
            async with factory() as db:
                r=await run_test(db,owner=1,settings=settings,now=at+timedelta(seconds=5),transport=transport)
                assert r["test_id"]==test_id and len(sent)==1
            async with factory() as db:
                n=at+timedelta(seconds=31)
                r=await run_test(db,owner=1,settings=settings,now=n,transport=transport,clock=lambda:n)
                assert r["status"]=="Accepted" and r["attempts"]==2 and len(sent)==2
                assert sent[0]["Message-ID"]==sent[1]["Message-ID"]
                assert r["mailbox_delivery"].startswith("Unverified")
            async with factory() as db:
                r=await run_test(db,owner=1,settings=settings,now=at+timedelta(minutes=2),transport=transport)
                assert r["status"]=="Accepted" and len(sent)==2
                assert await db.scalar(select(func.count()).select_from(ProtectiveEvent))==0
                assert await db.scalar(select(func.count()).select_from(ProtectiveMail))==0
                r=await read_test(db,owner=1,settings=settings,now=APPROVAL_UNTIL)
                assert not r["can_attempt"] and "authorization window" in r["blocker"]
        finally: await engine.dispose()
    asyncio.run(run())


def test_recovery_mail_test_exact_narrow_route(monkeypatch):
    from app.core import recovery
    from app.core.recovery import recovery_http_allowed
    monkeypatch.setattr(recovery, "mail_test_authorized", lambda: True)
    assert recovery_http_allowed("GET","/portfolio-exit-scans/mail-test/receipt")
    assert recovery_http_allowed("POST","/portfolio-exit-scans/mail-test/receipt")
    assert not recovery_http_allowed("POST","/portfolio-exit-scans/mail-test/receipt/other")
    assert not recovery_http_allowed("PUT","/portfolio-exit-scans/mail-test/receipt")
    assert not recovery_http_allowed("POST","/portfolio-exit-scans/mail-test")
    monkeypatch.setattr(recovery, "mail_test_authorized", lambda: False)
    assert not recovery_http_allowed("POST","/portfolio-exit-scans/mail-test/receipt")
    assert recovery_http_allowed("GET","/portfolio-exit-scans/mail-test/receipt")


def test_non_incident_mail_test_designated_owner_when_unconfigured(monkeypatch):
    from types import SimpleNamespace
    from app.domains.portfolio_events import protective_mail_test as service
    monkeypatch.setattr(service, "OWNER_EMAIL", "fixture@example.invalid")
    async def run():
        engine, factory = await setup()
        settings = SimpleNamespace(protective_mail_owner_id=None, protective_mail_recipient=None,
            smtp_host="fixture.example.invalid", smtp_port=587, smtp_user=None, smtp_password=None,
            smtp_from_email="sender@example.invalid")
        try:
            async with factory() as db:
                recipient, blocker = await service.approved_user(db, owner=1, settings=settings)
                assert recipient == "fixture@example.invalid" and blocker is None
                assert (await service.approved_user(db, owner=2, settings=settings))[0] is None
                settings.protective_mail_owner_id = 1  # partial configuration fails closed
                assert (await service.approved_user(db, owner=1, settings=settings))[0] is None
                settings.protective_mail_owner_id = None
                users = Base.metadata.tables["users"]
                await db.execute(users.update().where(users.c.id == 1).values(is_verified=False))
                assert (await service.approved_user(db, owner=1, settings=settings))[0] is None
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_readiness_is_fail_closed_and_counts_observed_trades_only():
    from app.domains.portfolio_events.protective_readiness import observation_blocker, summarize
    from types import SimpleNamespace
    for market, feed in (("india", "upstox-exchange-trade"), ("us", "alpaca-iex-trade")):
        m, p, _ = fixture(market, feed)
        now = AT + timedelta(seconds=5)
        pos = SimpleNamespace(user_id=m.owner, market=market, capture_key=m.capture_key, captured_at=m.captured_at,
            membership_until=m.valid_until, last_observed_at=AT, last_checked_at=AT, last_valid_until=AT+timedelta(seconds=30),
            last_price="100", last_distance="3", last_trade_key="fixture", status="Coverage limited" if market=="us" else "Above level")
        admission = {"owner":m.owner, "capture_key":m.capture_key, "captured_at":m.captured_at.isoformat(),
            "membership_until":m.valid_until.isoformat(), "membership_receipt":"fixture", "units":"10",
            "valid_from":p.valid_from.isoformat(), "valid_until":p.valid_until.isoformat(), "feed":feed,
            "eligible_iex_conditions":["@"], "calendar_receipt":"fixture", "calendar_known_at":m.captured_at.isoformat(),
            "session_open":(AT-timedelta(hours=1)).isoformat(), "session_close":(AT+timedelta(hours=1)).isoformat(),
            "max_age_seconds":30}
        level = SimpleNamespace(evidence={"runtime_admission":admission, "validation_receipt":"fixture", "entitlement_receipt":"fixture"},
            policy_revision="fixture", level="97", effective_at=AT-timedelta(minutes=1))
        row={"identity":m.identity,"units":10}
        assert observation_blocker(pos,level,row,now,monitor_enabled=True,contained=False) is None
        assert observation_blocker(pos,level,row,now,monitor_enabled=False,contained=False)
        assert observation_blocker(pos,level,row,now,monitor_enabled=True,contained=True)
        assert observation_blocker(pos,level,{**row,"units":11},now,monitor_enabled=True,contained=False)
        assert observation_blocker(pos,level,row,AT+timedelta(seconds=31),monitor_enabled=True,contained=False)
        saved_feed=admission["feed"]
        admission["feed"]="display" if market=="india" else "alpaca-sip-trade"
        assert observation_blocker(pos,level,row,now,monitor_enabled=True,contained=False)
        admission["feed"]=saved_feed
        for count in (0,1):
            projection={"market":market,"capture_valid":True,"expected_holdings":2,"reconciled_holdings":1,"rows":[row],"technical":{}}
            summarize(projection,monitor_enabled=True,contained=False,current_levels=1,observations=count)
            info=projection["technical"]
            assert info["status"]==("Partial" if count else "Blocked") and info["assessed"]==count
            assert "1/2 holding identities unresolved" in info["blocker"] and "Continuous worker coverage" in info["blocker"]
            if market=="us":
                assert "do not establish consolidated" in info["blocker"]


@pytest.mark.parametrize("market,feed", [("india","upstox-exchange-trade"),("us","alpaca-iex-trade")])
def test_projection_withdraws_observations_when_contained_and_preserves_events(monkeypatch, market, feed):
    from app.domains.portfolio_events import protective_read
    monkeypatch.setattr(protective_read.settings,"protective_monitor_enabled",True)
    monkeypatch.setattr(protective_read,"recovery_mode",lambda:False)
    async def run():
        engine, factory = await setup()
        try:
            m,p,props=fixture(market,feed)
            async with factory() as db:
                await create(db,m,p,props)
                receipt=trade(m,p,2,96)
                event=await evaluate_trade(db,membership=m,policy=p,receipt=receipt,now=receipt.received_at)
                ident=event.id
                await db.commit()
            def projection():
                return {"market":market,"capture_valid":True,"capture_key":m.capture_key,
                    "captured_at":m.captured_at.isoformat(),"expected_holdings":1,"reconciled_holdings":1,
                    "technical":{},"rows":[{"listing":m.listing,"identity":m.identity,"units":10}]}
            async with factory() as db:
                result=await add_technical_runtime(db,owner=1,market=market,projection=projection(),now=AT+timedelta(seconds=3))
                assert result["technical"]["assessed"]==1 and result["technical"]["status"]=="Partial"
                assert result["rows"][0]["verified_ltp"]==96 and result["events"][0]["id"]==ident
                monkeypatch.setattr(protective_read,"recovery_mode",lambda:True)
                result=await add_technical_runtime(db,owner=1,market=market,projection=projection(),now=AT+timedelta(seconds=3))
                assert result["technical"]["assessed"]==0 and result["technical"]["status"]=="Blocked"
                assert result["rows"][0]["verified_ltp"] is None
                assert result["rows"][0]["risk_exit_status"]=="Urgent Exit Review"
                assert result["events"][0]["id"]==ident
                monkeypatch.setattr(protective_read,"recovery_mode",lambda:False)
                result=await add_technical_runtime(db,owner=1,market=market,projection=projection(),now=AT+timedelta(seconds=33))
                assert result["technical"]["assessed"]==0 and result["rows"][0]["verified_ltp"] is None
                changed=projection(); changed["capture_key"]="new-capture"
                result=await add_technical_runtime(db,owner=1,market=market,projection=changed,now=AT+timedelta(seconds=3))
                assert result["technical"]["current_reviewed_levels"]==0
                assert result["events"][0]["id"]==ident
        finally:
            await engine.dispose()
    asyncio.run(run())

"""Protection-specific archive invariants; synthetic SQLAlchemy archive only."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.domains.scorecards import market_archive as archive, protective_history as history
from app.domains.scorecards.market_archive_models import MarketActionWindow, MarketDailyBar
from app.domains.portfolio_events.protective_setups import CARDS, candidates

ISIN = "INE000A01010"
US_ID = 'us:["CUSIP:SYNTHETIC","XNAS","Common"]'
CUTOFF = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
RECEIVED = CUTOFF - timedelta(hours=1)
SCHEDULE = {(CUTOFF.date()-timedelta(days=80-i)).isoformat():
            (CUTOFF-timedelta(days=80-i)).replace(hour=10).isoformat() for i in range(80)}


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(MarketDailyBar.__table__.create)
        await conn.run_sync(MarketActionWindow.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


def bars(listing="NSE:TEST", identity=ISIN, *, received=RECEIVED, days=None):
    market = "us" if listing.startswith("NASDAQ:") else "india"
    result = {}
    for i, day in enumerate(days or SCHEDULE):
        price = 100+i%7
        result[day] = {"kind": "daily_bar", "as_of": SCHEDULE[day], "received_at": received.isoformat(),
            "open": price, "high": price+2, "low": price-2, "close": price+1, "volume": 100,
            "basis": "provider-split-adjusted" if market == "us" else "venue-raw",
            "url": ("https://query2.finance.yahoo.com/v8/finance/chart/TEST" if market == "us"
                    else archive.india_bar_url(listing.partition(":")[0], day)),
            "isin": identity, "listing": listing, "security_identity": identity, "feed": "yahoo-venue-chart"}
    return result


async def seed(db, listing="NSE:TEST", identity=ISIN, *, action_sessions=80, values=None, received=RECEIVED):
    values = values if values is not None else bars(listing, identity, received=received)
    await archive.store_bars(db, "us" if listing.startswith("NASDAQ:") else "india", {listing: identity}, {listing: values})
    if listing.startswith(("NSE:", "BSE:")) and action_sessions:
        days = list(SCHEDULE)[-action_sessions:]
        first, last = map(date.fromisoformat, (days[0], days[-1]))
        await archive.store_action_windows(db, {listing: identity}, days[0], days[-1], {identity: []},
                                           archive.nse_action_url(first, last), received.isoformat())
    await db.flush()


async def read(db, listing="NSE:TEST", identity=ISIN, known=CUTOFF, *, previous_session_reference=False):
    market = "us" if listing.startswith("NASDAQ:") else "india"
    return await history.read_history(db, market, {listing: identity}, CUTOFF, known,
                                      schedules={listing.partition(":")[0]: SCHEDULE},
                                      previous_session_reference=previous_session_reference)


@pytest.mark.asyncio
async def test_complete_sixty_suffix_survives_missing_older_action_coverage(db):
    await seed(db, action_sessions=60)
    observations, diagnostics = await read(db)
    assert len(observations["NSE:TEST"]["bars"]) == 60
    assert diagnostics["NSE:TEST"]["raw_count"] == 80
    assert diagnostics["NSE:TEST"]["reason"] is None
    proposals = candidates("india", "NSE:TEST", ISIN, observations["NSE:TEST"], cutoff=CUTOFF)
    assert all(row["atr14"] is not None for row in proposals.values())
    assert all(row["proposed_stop"] is None for row in proposals.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["missing", "stale", "invalid", "zero_volume", "short_listing", "actions"])
async def test_incomplete_history_stays_explicit(db, failure):
    values = bars()
    days = list(values)
    if failure == "missing":
        values.pop(days[-20])
    elif failure == "stale":
        values.pop(days[-1])
    elif failure == "invalid":
        values[days[-10]]["low"] = 1000
    elif failure == "zero_volume":
        values[days[-10]]["volume"] = 0
    elif failure == "short_listing":
        values = {day: values[day] for day in days[-59:]}
    await seed(db, values=values, action_sessions=0 if failure == "actions" else 80)
    observations, detail = await read(db)
    assert observations == {}
    assert detail["NSE:TEST"]["reason"]
    assert detail["NSE:TEST"]["accepted_count"] < 60


@pytest.mark.asyncio
@pytest.mark.parametrize(("listing", "identity"), [("NSE:TEST", ISIN), ("NASDAQ:TEST", US_ID)])
async def test_latest_missing_uses_only_previous_completed_window_for_review(db, listing, identity):
    days = list(SCHEDULE)
    prior_receipt = datetime.fromisoformat(SCHEDULE[days[-2]]) + timedelta(hours=1)
    await seed(db, listing, identity, received=prior_receipt, action_sessions=0,
               values=bars(listing, identity, received=prior_receipt, days=days[:-1]))
    if listing.startswith("NSE:"):
        source = archive.nse_action_url(date.fromisoformat(days[0]), date.fromisoformat(days[-2]))
        await archive.store_action_windows(db, {listing: identity}, days[0], days[-2], {identity: []},
                                           source, prior_receipt.isoformat())

    assert not (await read(db, listing, identity))[0]
    observations, diagnostics = await read(db, listing, identity, previous_session_reference=True)
    assert observations[listing]["session"] == days[-2]
    assert observations[listing]["decision_at"] == SCHEDULE[days[-2]]
    assert observations[listing]["received_at"] == prior_receipt.isoformat()
    assert diagnostics[listing]["expected_end"] == days[-1]
    assert diagnostics[listing]["previous_completed_session"] is True
    assert diagnostics[listing]["accepted_count"] >= 60

    await seed(db, listing, identity)
    observations, diagnostics = await read(db, listing, identity, previous_session_reference=True)
    assert observations[listing]["session"] == days[-1]
    assert "previous_completed_session" not in diagnostics[listing]


@pytest.mark.asyncio
async def test_previous_us_session_does_not_borrow_adjustment_from_missing_day(db):
    days = list(SCHEDULE)
    received_on_missing_day = datetime.fromisoformat(SCHEDULE[days[-1]]) + timedelta(hours=1)
    await seed(db, "NASDAQ:TEST", US_ID, received=received_on_missing_day,
               values=bars("NASDAQ:TEST", US_ID, received=received_on_missing_day, days=days[:-1]))

    observations, diagnostics = await read(db, "NASDAQ:TEST", US_ID, previous_session_reference=True)
    assert not observations
    assert diagnostics["NASDAQ:TEST"]["expected_end"] == days[-1]
    assert "previous_completed_session" not in diagnostics["NASDAQ:TEST"]


@pytest.mark.asyncio
async def test_exact_venue_and_isin_no_cross_exchange_substitution(db):
    await seed(db)
    assert (await read(db, "BSE:TEST"))[0] == {}
    assert (await read(db, identity="INE000A01011"))[0] == {}


@pytest.mark.asyncio
async def test_special_session_reparse_is_a_later_version_not_original_evidence(db):
    values = bars("BSE:TEST")
    day = list(values)[-30]
    values[day]["as_of"] = (datetime.fromisoformat(SCHEDULE[day])-timedelta(minutes=5)).isoformat()
    await seed(db, "BSE:TEST", values=values)
    assert (await read(db, "BSE:TEST"))[0] == {}
    later = CUTOFF+timedelta(hours=1)
    repaired = bars("BSE:TEST", received=later, days=[day])
    await archive.store_bars(db, "india", {"BSE:TEST":ISIN}, {"BSE:TEST":repaired})
    assert (await read(db, "BSE:TEST"))[0] == {}
    observations, _ = await read(db, "BSE:TEST", known=later)
    assert len(observations["BSE:TEST"]["bars"]) == 80
    assert observations["BSE:TEST"]["received_at"] == later.isoformat()


@pytest.mark.asyncio
async def test_us_new_short_refresh_does_not_fracture_complete_adjusted_capture(db):
    await seed(db, "NASDAQ:TEST", US_ID)
    await seed(db, "NASDAQ:TEST", US_ID, values=bars("NASDAQ:TEST", US_ID,
        days=list(SCHEDULE)[-21:], received=CUTOFF-timedelta(minutes=5)))
    observations, _ = await read(db, "NASDAQ:TEST", US_ID)
    assert len(observations["NASDAQ:TEST"]["bars"]) == 80
    assert observations["NASDAQ:TEST"]["received_at"] == RECEIVED.isoformat()


@pytest.mark.asyncio
async def test_us_broad_stale_captures_cannot_crowd_out_valid_recent_suffix(db):
    for offset in (5,4,3,2,1):
        await seed(db,"NASDAQ:TEST",US_ID,values=bars("NASDAQ:TEST",US_ID,
            days=list(SCHEDULE)[:-1],received=CUTOFF-timedelta(hours=offset)))
    latest=CUTOFF-timedelta(minutes=5)
    await seed(db,"NASDAQ:TEST",US_ID,values=bars("NASDAQ:TEST",US_ID,
        days=list(SCHEDULE)[-65:],received=latest))
    observations,_=await read(db,"NASDAQ:TEST",US_ID)
    assert len(observations["NASDAQ:TEST"]["bars"]) == 65
    assert observations["NASDAQ:TEST"]["received_at"] == latest.isoformat()


@pytest.mark.asyncio
async def test_us_conflicting_duplicate_same_capture_is_rejected(db):
    await seed(db, "NASDAQ:TEST", US_ID)
    day = list(SCHEDULE)[-25]
    bad = bars("NASDAQ:TEST", US_ID, days=[day])
    bad[day].update(open=300, high=302, low=298, close=301)
    await archive.store_bars(db, "us", {"NASDAQ:TEST":US_ID}, {"NASDAQ:TEST":bad})
    observations, diagnostic = await read(db, "NASDAQ:TEST", US_ID)
    assert not observations
    assert diagnostic["NASDAQ:TEST"]["reason"]


@pytest.mark.asyncio
async def test_valid_corporate_action_is_applied_once(db):
    await seed(db, action_sessions=0)
    days = list(SCHEDULE)
    action = {"date":days[-20], "kind":"split", "multiplier":2}
    await archive.store_action_windows(db, {"NSE:TEST":ISIN}, days[0], days[-1], {ISIN:[action]},
        archive.nse_action_url(date.fromisoformat(days[0]), date.fromisoformat(days[-1])), RECEIVED.isoformat())
    observations, _ = await read(db)
    assert observations["NSE:TEST"]["bars"][0][1][0] == 50
    assert observations["NSE:TEST"]["bars"][-1][1][0] == bars()[days[-1]]["open"]


def test_denominators_separate_na_and_unknown_and_held_contenders():
    from app.domains.scorecards.protective_recovery import coverage
    stocks = [{"protective_setup_proposals":{"proposals":{card:{"status":status,"holding_status":held}
               for card in CARDS}}} for status, held in [("Shadow support","Held"),("N/A","Held"),("Unverified","Contender")]]
    for result in coverage(stocks).values():
        assert result["total"] == 3 and result["held"] == 2 and result["contenders"] == 1
        assert result["held_statuses"] == {"Shadow support":1,"N/A":1}
        assert result["contender_statuses"] == {"Unverified":1}


@pytest.mark.asyncio
async def test_us_later_adjusted_vintage_cannot_rewrite_decision_basis(db):
    await seed(db, "NASDAQ:TEST", US_ID, received=CUTOFF+timedelta(hours=1))
    observations, detail = await read(db, "NASDAQ:TEST", US_ID, known=CUTOFF+timedelta(hours=2))
    assert observations == {}
    assert detail["NASDAQ:TEST"]["archive_known_at"] == CUTOFF.isoformat()


@pytest.mark.asyncio
async def test_later_research_requires_exact_complete_archived_capture_witness(db):
    later=CUTOFF+timedelta(hours=1)
    known=CUTOFF+timedelta(hours=2)
    values=bars("NASDAQ:TEST",US_ID,received=later)
    await seed(db,"NASDAQ:TEST",US_ID,values=values)
    witness={"listing":"NASDAQ:TEST","identity":US_ID,"input_cutoff":CUTOFF.isoformat(),
             "received_at":later.isoformat(),"validator":"us_market.chart_records/v1",
             "versions":[archive.normalized_bar("us","NASDAQ:TEST",US_ID,day,row)["version"]
                         for day,row in values.items()]}
    async def witnessed(proof):
        return await history.read_history(db,"us",{"NASDAQ:TEST":US_ID},CUTOFF,known,
                    schedules={"NASDAQ":SCHEDULE},us_witnesses=[proof])
    observed,detail=await witnessed(witness)
    assert len(observed["NASDAQ:TEST"]["bars"])==80
    assert detail["NASDAQ:TEST"]["retrospective_only"] is True
    assert observed["NASDAQ:TEST"]["received_at"]==later.isoformat()
    for change in ({"listing":"NYSE:TEST"},{"identity":"wrong"},{"validator":"unverified"},
                   {"input_cutoff":(CUTOFF-timedelta(days=1)).isoformat()},
                   {"received_at":(known+timedelta(hours=1)).isoformat()},
                   {"versions":witness["versions"][:59]},
                   {"versions":[*witness["versions"][:-1],"f"*64]}):
        assert (await witnessed({**witness,**change}))[0]=={}


@pytest.mark.asyncio
@pytest.mark.parametrize("portfolio,market,listing,identity", [
    ("india","india","NSE:TEST",ISIN),("indmoney_us","us","NASDAQ:TEST",US_ID)])
async def test_research_receipt_preserves_original_scores_and_deduplicates(monkeypatch, portfolio, market, listing, identity):
    from copy import deepcopy
    from types import SimpleNamespace
    from app.domains.scorecards import protective_recovery as recovery, storage
    from app.domains.portfolio_events.protective_setups import missing

    manifest = {"owner_id":2,"market":market,"as_of":CUTOFF.isoformat(),"snapshot_id":42,
                "snapshot_at":CUTOFF.isoformat(),"stocks":[{"listing":listing,"identity":identity,"isin":identity,"origin":"both"}]}
    document = SimpleNamespace(id=17,row=SimpleNamespace(workflow_id=12),manifest=manifest,digest="original-digest")
    source = SimpleNamespace(id=18,summary_json={"result":{"rows":[{"score":72.34,"listing":listing}]}})
    frozen_original = deepcopy((manifest,source.summary_json))
    monkeypatch.setattr(storage,"lookup",AsyncMock(return_value=document))
    monkeypatch.setattr(recovery,"capture_witnesses",AsyncMock(return_value=[]))
    proposals = {card:{**missing(card,listing,identity,"No setup"),"market":market,"currency":"INR" if market=="india" else "USD",
                       "holding_status":"Held","observation_cutoff":CUTOFF.isoformat()} for card in CARDS}
    monkeypatch.setattr(recovery,"freeze_shadow",AsyncMock(return_value=[{**manifest["stocks"][0],
        "protective_setup_proposals":{"proposals":proposals,"active_level":None}}]))
    monkeypatch.setattr(archive,"read_india_identities",AsyncMock(return_value={}))
    db = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda:[source])),
                         scalar=AsyncMock(return_value=SimpleNamespace(id=12)))
    ledger = {}
    async def append(db, workflow_id, kind, key, payload, **kwargs):
        ledger[key]=SimpleNamespace(id=30,data=payload)
        return ledger[key]
    async def by_key(db,kind,key,**kwargs):
        return ledger.get(key)
    monkeypatch.setattr(storage,"append",AsyncMock(side_effect=append))
    monkeypatch.setattr(storage,"by_key",AsyncMock(side_effect=by_key))
    first, reused = await recovery.recover(db,owner=2,portfolio=portfolio,revision_id=17,known_at=CUTOFF)
    second, repeated = await recovery.recover(db,owner=2,portfolio=portfolio,revision_id=17,known_at=CUTOFF+timedelta(minutes=1))
    assert first.id==second.id and not reused and repeated
    assert first.data["activation_eligible"] is False
    assert (manifest,source.summary_json) == frozen_original
    assert first.data["source_attempt_digests"] == {"18":archive.version(source.summary_json)}
    storage.append.assert_awaited_once()


@pytest.mark.asyncio
async def test_valid_history_but_unconfirmed_setup_is_na_not_missing_input(db,monkeypatch):
    from app.domains.scorecards import og_chart_advice
    await seed(db)
    observations,_ = await read(db)
    monkeypatch.setattr(og_chart_advice,"tight_base",lambda bars:{"status":"Partial","reasons":["Volume threshold not met"]})
    monkeypatch.setattr(og_chart_advice,"base_reclaim",lambda bars:{"status":"Reclaim in progress","reasons":["Wait for follow-through"]})
    results=candidates("india","NSE:TEST",ISIN,observations["NSE:TEST"],cutoff=CUTOFF)
    for card in CARDS[2:]:
        assert results[card]["status"] == "N/A"
        assert results[card]["atr14"] is not None

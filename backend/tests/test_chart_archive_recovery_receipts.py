import io
from zipfile import ZipFile

import httpx
import pytest

from app.domains.bottom_fishing import market
from app.domains.scorecards import technical_sources


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_nse_fallback_receipts_preserve_actual_http_endpoints(monkeypatch):
    async def fake_download(client, url, *, receipt=None, **kwargs):
        if receipt is not None:
            receipt["http_status"] = 503 if "https://archives." in url else 200
        if "https://archives." in url:
            raise httpx.HTTPStatusError("fixture", request=httpx.Request("GET", url),
                                        response=httpx.Response(503))
        return b"PK\x03\x04fixture"

    monkeypatch.setattr(market, "download", fake_download)
    attempts = []
    raw, source = await market.venue_archive_download(None, "NSE", "2026-12-24", attempts=attempts)
    assert raw.startswith(b"PK")
    assert source.startswith("https://nsearchives.")
    assert [row["http_status"] for row in attempts] == [503, 200]
    assert [row["status"] for row in attempts] == ["failed", "received"]


def archive(header, rows):
    value = io.BytesIO()
    with ZipFile(value, "w") as file:
        file.writestr("fixture.csv", header + "\n" + "\n".join(rows) + "\n")
    return value.getvalue()


def test_parser_discriminates_wrong_session_and_identity_from_empty_matches():
    header = "TradDt,ISIN,TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol"
    rows = ["2026-12-24,INE000B01010,AAA,EQ,10,12,9,11,100",
            "2026-12-24,INE000C01010,BBB,XX,10,12,9,11,100"]
    wanted = {"NSE:AAA": "INE000A01010", "NSE:BBB": "INE000C01010"}
    args = ("NSE", "2026-12-24", "2026-12-24T15:30:00+05:30", wanted,
            "https://archives.nseindia.com/content/cm/fixture.zip")
    diagnostics = {}
    assert not technical_sources.extract_archive(archive(header, rows), *args, diagnostics=diagnostics)
    assert diagnostics["session_rows"] == 2
    assert diagnostics["reasons"] == {"NSE:AAA": "isin_mismatch", "NSE:BBB": "unsupported_series"}
    with pytest.raises(ValueError, match="requested session"):
        technical_sources.extract_archive(archive(header, [r.replace("2026-12-24", "2026-12-23") for r in rows]),
                                          *args, diagnostics={})
    with pytest.raises(ValueError, match="columns"):
        technical_sources.extract_archive(archive("incorrect", ["empty"]), *args, diagnostics={})


@pytest.mark.anyio
async def test_kapston_verified_split_joins_only_exact_same_venue_isins(monkeypatch):
    from app.domains.scorecards import india_tight_base_identity as transitions
    listing = "NSE:KAPSTON"
    old, new = "INE542Z01028", "INE542Z01036"
    schedule = {"2026-12-09": None, "2026-12-10": None, "2026-12-11": None}

    async def read(db, market, identities, schedule, observed):
        assert market == "india"
        assert set(identities) == {listing}
        marker = identities[listing]
        # Both identities deliberately include an overlapping date: keep only
        # the identity valid on each side of the verified effective session.
        return {listing: {day: {"isin": marker} for day in schedule}}

    monkeypatch.setattr(transitions.market_archive, "read_bars", read)
    splits = transitions.split_transitions({listing: new}, schedule)
    assert transitions.split_transitions({listing: old}, schedule) == {}
    assert transitions.split_transitions({"BSE:KAPSTON": new}, schedule) == {}
    split = splits[listing]
    assert split.multiplier == 5
    assert len(split.sources) == 2
    bars = await transitions.read_bars(None, {listing: new}, schedule, None, splits)
    assert [bars[listing][day]["isin"] for day in schedule] == [old, new, new]
    ledger = split.adjust_ledger({"actions": [
        {"date": "2026-12-10", "kind": "sub-division", "multiplier": None}], "sources": []})
    assert ledger["actions"] == [{"date": "2026-12-10", "kind": "split", "multiplier": 5}]
    assert ledger["sources"] == list(split.sources)


def test_official_nse_exact_identity_fallback_no_conflict_or_broker_token():
    from datetime import datetime, timezone
    from app.domains.scorecards.csv_import_identity import (
        ListingIndex, OFFICIAL_NSE_RECOVERY, parse_official_nse_recovery,
    )
    header = "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER,DATE OF LISTING\n"
    exact = "MOTHERSON,Samvardhana Motherson International Limited,EQ,INE775A01035,14-AUG-1996\n"
    as_of = datetime(2026, 12, 24, tzinfo=timezone.utc)
    parsed = parse_official_nse_recovery((header + exact).encode(), OFFICIAL_NSE_RECOVERY, as_of)
    assert len(parsed) == 1
    assert parsed[0]["exchange_token"] is None
    actual, reported, error = ListingIndex(parsed, "india").resolve({"nse": "MOTHERSON", "name": "Samvardh. Mothe."})
    assert error is None and actual["isin"] == reported["isin"] == "INE775A01035"
    for invalid in (exact + exact, exact.replace(",EQ,", ",IV,"), exact.replace("INE775A01035", "INE775A01036"),
                    exact.replace("14-AUG-1996", "28-DEC-2026")):
        assert not parse_official_nse_recovery((header + invalid).encode(), OFFICIAL_NSE_RECOVERY, as_of)
    assert not parse_official_nse_recovery((header + exact).encode(), {}, as_of)
    # A genuinely conflicting supplied ISIN remains unverified.
    assert ListingIndex(parsed, "india").resolve({"nse": "MOTHERSON", "isin": "INE775A01036"})[0] is None


@pytest.mark.parametrize("listing,old,new,effective,ratio", [
    ("NSE:BANSALWIRE", "INE0B9K01025", "INE0B9K01033", "2026-10-16", 5),
    ("NSE:GNRL", "INE207H01018", "INE207H01026", "2026-11-05", 10),
    ("NSE:INTERARCH", "INE00M901018", "INE00M901026", "2026-11-30", 5),
    ("NSE:JLHL", "INE682M01012", "INE682M01020", "2026-07-24", 5),
    ("NSE:KRISHANA", "INE506W01012", "INE506W01020", "2026-07-03", 5),
    ("NSE:POCL", "INE063E01053", "INE063E01061", "2026-07-21", 2.5),
    ("NSE:TCC", "INE887D01016", "INE887D01024", "2026-09-04", 5),
    ("NSE:TDPOWERSYS", "INE419M01027", "INE419M01035", "2026-08-24", 2),
])
def test_verified_transition_requests_pre_split_isin_and_qualifies_no_missing_bars(listing, old, new, effective, ratio):
    from app.domains.scorecards import india_tight_base_identity as transitions, technical_v3
    schedule = {"2026-06-24": None, effective: None, "2026-12-24": None}
    split = transitions.split_transitions({listing: new}, schedule)[listing]
    assert split.isin_on("2026-06-24") == old
    assert split.isin_on(effective) == new
    assert split.multiplier == ratio and len(split.sources) == 2
    assert not transitions.split_transitions({listing: old}, schedule)
    assert not transitions.split_transitions({listing.replace("NSE:", "BSE:"): new}, schedule)
    # Synthetic unit input checks exact ratio and volume adjustment only;
    # no production candles, dates, or missing-session values are invented.
    a = split.adjust_ledger({"actions": [], "sources": []})
    prices, faults = technical_v3.normalise([{"kind": "daily_bar", "as_of": "2026-06-24T15:30:00+05:30",
        "basis": "venue-raw", "open": 100, "high": 105, "low": 95, "close": 100, "volume": 20}],
        list(schedule), a["actions"], "2026-12-24T15:30:00+05:30")
    assert not faults and set(prices) == {"2026-06-24"}
    assert prices["2026-06-24"][3:] == (100 / ratio, 20 * ratio)


def test_verified_new_bse_listing_is_exact_and_does_not_qualify_short_history():
    from app.domains.scorecards.india_tight_base_identity import verified_listing_starts
    from app.domains.scorecards.india_chart_recovery import ChartRecovery
    from app.domains.runs.log_safety import safe_details

    key, isin = "BSE:MILLWORKS", "INE1SRC01010"
    receipt = verified_listing_starts({key: isin})[key]
    assert receipt["listing_date"] == "2026-07-21"
    assert len(receipt["listing_sources"]) == 2
    assert verified_listing_starts({key: "INE1SRC01011", "NSE:MILLWORKS": isin}) == {}
    recovery = ChartRecovery(decisions={key: {"too_new": True}})
    charts, coverage, unresolved = recovery.coverage({key: isin}, 0, "trend-pullback")
    assert not charts and not unresolved
    assert coverage["qualified"] == 0 and coverage["history_ineligible"] == 1
    result = safe_details({"listing_date_receipts": [receipt]})
    assert result["listing_date_receipts"] == [receipt]
    assert "token=" not in str(safe_details({"url": receipt["listing_sources"][0]["url"] + "?token=secret"}))


def test_shared_archive_preparation_uses_exact_date_identity_only_in_chart_window():
    from app.domains.scorecards.india_tight_base_identity import archive_identities_on

    roster = {"NSE:KAPSTON": "INE542Z01036", "BSE:KAPSTON": "INE542Z01036",
              "NSE:GNRL": "INE000A01010"}
    # Deliberately unsorted, and exact venue/ISIN must both agree.
    window = {"2026-12-24": "", "2026-12-09": "", "2026-12-10": ""}
    previous = archive_identities_on(roster, window, "2026-12-09")
    assert previous["NSE:KAPSTON"] == "INE542Z01028"
    assert previous["BSE:KAPSTON"] == roster["BSE:KAPSTON"]
    assert previous["NSE:GNRL"] == roster["NSE:GNRL"]
    assert archive_identities_on(roster, window, "2026-12-10") == roster
    assert archive_identities_on(roster, window, "2026-06-23") == roster
    assert roster["NSE:KAPSTON"] == "INE542Z01036"

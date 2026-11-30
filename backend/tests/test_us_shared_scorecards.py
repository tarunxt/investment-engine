from datetime import datetime
from types import SimpleNamespace

import pytest

from app.domains.scorecards import prompts, threat_us, us_market
from app.domains.scorecards.threat_coverage import plan


def test_us_session_cutoff_uses_early_close():
    before = us_market.sessions(datetime.fromisoformat("2026-11-27T17:59:59+00:00"), 5)
    after = us_market.sessions(datetime.fromisoformat("2026-11-27T18:00:00+00:00"), 5)
    assert "2026-11-26" not in after
    assert "2026-11-27" not in before
    assert after["2026-11-27"] == "2026-11-27T13:00:00-05:00"


@pytest.mark.asyncio
async def test_us_threats_use_frozen_shared_contract(monkeypatch):
    stamp = "2026-11-25T15:00:00-05:00"
    filing = {"url": "https://www.sec.gov/Archives/issuer.htm", "as_of": stamp,
              "title": "10-Q", "excerpt": "The company's semiconductor business is subject to new export restrictions."}
    fed = {"kind": "official_release", "url": "https://www.federalreserve.gov/release.htm",
           "as_of": stamp, "title": "Release", "excerpt": "The committee set a new target range.", "categories": ["C2"]}

    async def issuers(*args, **kwargs):
        return {"NASDAQ:ONE": {"cik": 42, "documents": [filing]}}

    async def histories(*args, **kwargs):
        return {"2026-11-25": stamp}, {}

    async def releases(*args):
        return [fed]

    monkeypatch.setattr(us_market, "issuer_packets", issuers)
    monkeypatch.setattr(us_market, "histories", histories)
    monkeypatch.setattr(threat_us, "fed_releases", releases)
    manifest = {"market": "us", "as_of": "2026-11-27T18:00:00+00:00",
                "stocks": [{"listing": "NASDAQ:ONE"}, {"listing": "NYSE:TWO"}]}
    result = await threat_us.collect(manifest)
    assert set(plan(result)["NASDAQ:ONE"]) == {"C1", "C2", "C5", "C6"}
    assert "NYSE:TWO" not in plan(result)
    assert result["history_gaps"]["NYSE:TWO"]["missing_sessions"] == ["2026-11-25"]
    result["targets"] = plan(result)
    prompt = prompts.build_prompt(SimpleNamespace(id=7, digest="hash", manifest=manifest),
                                  "threats", ["NASDAQ:ONE"], [], result)
    assert prompt.startswith("[INDEPENDENT_SCORECARD:us:threats:7]")
    assert "[ENABLE_WEB_SEARCH]" not in prompt
    assert "exposure_quote" in prompt

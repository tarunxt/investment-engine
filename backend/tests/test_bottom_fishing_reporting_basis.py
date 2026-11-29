from unittest.mock import AsyncMock

import httpx
import pytest

from app.domains.bottom_fishing import issuer
from app.domains.bottom_fishing.actionables import summarize
from app.domains.bottom_fishing.strategy import evaluate, WEIGHTS


def table(section, headers, rows):
    headings = "".join(f"<th>{title}</th>" for title in headers)
    body = "".join("<tr><td>" + name + "</td>" +
                   "".join(f"<td>{v}</td>" for v in values) + "</tr>" for name, values in rows.items())
    return f'<section id="{section}"><table><thead><tr><th></th>{headings}</tr></thead><tbody>{body}</tbody></table></section>'


def statements(quarters, sales, profits, basis):
    return ('<a href="/company/PAGEIND/">Page Industries</a>' +
            table("quarters", quarters, {"Sales +": sales, "Net Profit +": profits}) +
            table("balance-sheet", ["Sep 2026" + basis],
                  {"Borrowings +": [396], "Equity Capital": [11], "Reserves": [1497]}) +
            table("ratios", ["Mar 2026" + basis], {"ROCE %": ["64%"]}))


@pytest.mark.parametrize("suffix,basis", [(" (S)", "standalone"), ("", "consolidated")])
def test_pageind_score_and_basket_receipt(suffix, basis):
    data = statements(["Sep 2025" + suffix, "Sep 2026" + suffix], [1291, 1440], [195, 203], suffix)
    facts = issuer.financials(data, "PAGEIND")
    assert facts["quarter"] == "Sep 2026" and facts["basis"] == basis
    assert facts["sales"] == pytest.approx(100 * (1440 / 1291 - 1))
    assert facts["profit"] == pytest.approx(100 * (203 / 195 - 1))
    assert (facts["roce"], facts["leverage"]) == (64, 396 / 1508)
    setup = dict(low=100, width=50, stop=95, target=145, breakout=120, tick=.05,
                 bounce=.2, discovery=107, previous=105)
    row = dict(symbol="NSE:PAGEIND", **evaluate(setup, 106, 105, 0, facts, WEIGHTS))
    assert len(row["points"]) == 8 and row["score"] is not None
    assert summarize([row]) == dict(status="completed", evaluated=1, sized=0, blocked=[])


def test_consolidated_preferred_and_other_basis_cannot_supply_missing_inputs():
    data = statements(["Sep 2025 (S)", "Sep 2026", "Sep 2026 (S)"],
                      [1291, 1400, 1440], [195, 195, 203], " (S)")
    facts = issuer.financials(data, "PAGEIND")
    assert facts["basis"] == "consolidated" and facts["quarter"] == "Sep 2026"
    assert all(field not in facts for field in ("sales", "profit", "roce", "leverage"))
    assert "Sep 2025 comparable consolidated quarter unavailable" in facts["error"]


@pytest.mark.asyncio
async def test_temporary_fetch_failure_is_retried_and_failure_keeps_the_source(monkeypatch):
    fetch = AsyncMock(side_effect=[httpx.ReadTimeout("read timeout"), ({}, {"roce": 0})])
    monkeypatch.setattr(issuer, "issuer", fetch)
    cache = AsyncMock()
    cache.get.return_value = None
    assert await issuer.facts(None, cache, "NSE:PAGEIND") == {"roce": 0}
    assert fetch.await_count == 2
    fetch.side_effect = ValueError("Issuer identity unavailable")
    failed = await issuer.facts(None, cache, "NSE:PAGEIND")
    assert failed["error"] == "Issuer identity unavailable"
    assert failed["source"].endswith("/PAGEIND/consolidated/")
    assert fetch.await_count == 3

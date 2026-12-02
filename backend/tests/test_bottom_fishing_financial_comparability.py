from copy import deepcopy
from datetime import datetime

import pytest

from app.domains.scorecards.financials_us import bottom_facts


CUTOFF = datetime.fromisoformat("2026-03-01T20:00:00+00:00")


def fact(start, end, filed, value, accession, form="10-Q"):
    return dict(start=start, end=end, filed=filed, val=value, accn=accession, form=form)


def packet(concepts, *, taxonomy="us-gaap", currency="USD"):
    return {
        "facts": {taxonomy: {name: {"units": {currency: rows}} for name, rows in concepts.items()}},
        "fact_acceptances": {row["accn"]: row["filed"] + "T20:00:00+00:00"
                             for rows in concepts.values() for row in rows},
    }


def trial(issuer):
    return bottom_facts(issuer, CUTOFF, evidence_version=2, comparability_trial=True)


@pytest.fixture
def fiscal_packet():
    return packet({"Revenues": [
        fact("2024-01-01", "2024-09-30", "2024-10-28", 310, "old-nine"),
        fact("2024-01-01", "2024-12-31", "2025-02-01", 410, "old-year", "10-K"),
        fact("2025-01-01", "2025-09-30", "2025-10-29", 375, "new-nine"),
        fact("2025-01-01", "2025-12-31", "2026-02-09", 500, "new-year", "10-K"),
    ]})


def test_q4_uses_verified_same_basis_inputs_only_in_shadow(fiscal_packet):
    assert "sales" not in bottom_facts(fiscal_packet, CUTOFF)
    assert "sales" not in bottom_facts(fiscal_packet, CUTOFF, evidence_version=2)
    scoring = trial(fiscal_packet)
    assert scoring["sales"] == 25
    assert scoring["accessions"]["sales"] == ["new-year", "new-nine", "old-year", "old-nine"]
    assert scoring["reporting_basis"] == {"taxonomy": "us-gaap", "currency": "USD"}
    new_q4 = scoring["derived_quarters"]["sales"][0]
    assert new_q4["period"] == ["2025-10-01", "2025-12-31"]
    assert new_q4["annual"]["accepted_at"] == "2026-02-09T20:00:00+00:00"
    assert new_q4["annual"]["value"] - new_q4["nine_month"]["value"] == 125


def test_direct_q4_takes_precedence_and_retains_prior_derivation(fiscal_packet):
    series = fiscal_packet["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    series.append(fact("2025-10-01", "2025-12-31", "2026-02-09", 130, "new-year", "10-K"))
    scoring = trial(fiscal_packet)
    assert scoring["sales"] == pytest.approx(30)
    assert scoring["accessions"]["sales"] == ["new-year", "old-year", "old-nine"]
    assert scoring["derived_quarters"]["sales"][0]["period"] == ["2024-10-01", "2024-12-31"]
    assert len(scoring["derived_quarters"]["sales"]) == 1


@pytest.mark.parametrize("defect", ["unknown_acceptance", "after_cutoff", "later_than_annual", "disagreeing_receipt", "mixed_period", "segmented", "ambiguous_values", "different_unit"])
def test_q4_rejects_unreconciled_statement_evidence(fiscal_packet, defect):
    sources = fiscal_packet["fact_acceptances"]
    units = fiscal_packet["facts"]["us-gaap"]["Revenues"]["units"]
    series = units["USD"]
    if defect == "unknown_acceptance":
        sources.pop("new-nine")
    elif defect == "after_cutoff":
        sources["new-year"] = "2026-03-01T21:00:00+00:00"
    elif defect == "later_than_annual":
        sources["new-nine"] = "2026-02-17T21:00:00+00:00"
    elif defect == "disagreeing_receipt":
        fiscal_packet["index"] = [{"accession": "new-nine", "as_of": "2025-10-29T19:00:00+00:00"}]
    elif defect == "mixed_period":
        series[2]["start"] = "2025-01-04"
    elif defect == "segmented":
        series[2]["dimensions"] = {"OperatingSegment": "Other"}
    elif defect == "ambiguous_values":
        series.append({**series[2], "val": 390})
    else:
        units["EUR"] = [series.pop(2)]
    scoring = trial(fiscal_packet)
    assert "sales" not in scoring and not scoring.get("derived_quarters")


def test_q4_accepts_a_verified_fiscal_53_week_year():
    issuer = packet({"Revenues": [
        fact("2023-12-31", "2024-09-28", "2024-10-28", 310, "old-nine"),
        fact("2023-12-31", "2024-12-28", "2025-02-01", 410, "old-year", "10-K"),
        fact("2024-12-29", "2025-09-27", "2025-10-29", 375, "new-nine"),
        fact("2024-12-29", "2026-01-03", "2026-02-09", 500, "new-year", "10-K"),
    ]})
    assert trial(issuer)["sales"] == 25


def test_amended_annual_requires_nine_month_restatement_in_same_filing(fiscal_packet):
    series = fiscal_packet["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    series.append(fact("2025-01-01", "2025-12-31", "2026-02-18", 520, "amended", "10-K/A"))
    fiscal_packet["fact_acceptances"]["amended"] = "2026-02-18T20:00:00+00:00"
    assert "sales" not in trial(fiscal_packet)
    series.append(fact("2025-01-01", "2025-09-30", "2026-02-18", 390, "amended", "10-K/A"))
    result = trial(fiscal_packet)
    assert result["sales"] == pytest.approx(30)
    assert result["accessions"]["sales"] == ["amended", "old-year", "old-nine"]


@pytest.fixture
def ifrs_packet():
    def closing_fact(value):
        return [fact(None, "2025-12-31", "2026-02-09", value, "year", "20-F")]

    return packet({
        "Revenue": [
            fact("2024-10-01", "2024-12-31", "2025-02-09", 100, "prior-year", "20-F"),
            fact("2025-10-01", "2025-12-31", "2026-02-09", 125, "year", "20-F"),
        ],
        "ProfitLoss": [
            fact("2024-10-01", "2024-12-31", "2025-02-09", 10, "prior-year", "20-F"),
            fact("2025-10-01", "2025-12-31", "2026-02-09", 12, "year", "20-F"),
        ],
        "ProfitLossFromOperatingActivities": [fact("2025-01-01", "2025-12-31", "2026-02-09", 120, "year", "20-F")],
        "Assets": closing_fact(1000), "CurrentLiabilities": closing_fact(200), "Equity": closing_fact(400),
        "CurrentBorrowings": closing_fact(0), "NoncurrentBorrowings": closing_fact(100),
    }, taxonomy="ifrs-full", currency="EUR")


def test_ifrs_percent_ratios_require_one_accepted_reporting_basis(ifrs_packet):
    assert "sales" not in bottom_facts(ifrs_packet, CUTOFF, evidence_version=2)
    result = trial(ifrs_packet)
    assert result["reporting_basis"] == {"taxonomy": "ifrs-full", "currency": "EUR"}
    assert result["sales"] == 25 and result["profit"] == pytest.approx(20)
    assert result["roce"] == 15 and result["leverage"] == .25
    assert result["accessions"]["leverage"] == ["year", "year", "year"]


def test_ifrs_never_crosses_currency_or_guesses_an_absent_debt_value(ifrs_packet):
    facts = ifrs_packet["facts"]["ifrs-full"]
    units = facts["Assets"]["units"]
    units["USD"] = units.pop("EUR")
    facts.pop("CurrentBorrowings")
    result = trial(ifrs_packet)
    assert result["reporting_basis"]["currency"] == "EUR" and result["sales"] == 25
    assert "roce" not in result and "leverage" not in result


def test_ifrs_does_not_choose_arbitrarily_between_reporting_bases(ifrs_packet):
    for concept in ifrs_packet["facts"]["ifrs-full"].values():
        concept["units"]["GBP"] = deepcopy(concept["units"]["EUR"])
    result = trial(ifrs_packet)
    assert result["basis_issue"] == "Ambiguous comparable reporting basis"
    assert "sales" not in result and "leverage" not in result


def test_ifrs_balance_sheet_ratio_requires_consistent_statement_vintage(ifrs_packet):
    ifrs_packet["facts"]["ifrs-full"]["NoncurrentBorrowings"]["units"]["EUR"][0]["accn"] = "other-year"
    ifrs_packet["fact_acceptances"]["other-year"] = "2026-02-09T21:00:00+00:00"
    result = trial(ifrs_packet)
    assert result["sales"] == 25 and "leverage" not in result

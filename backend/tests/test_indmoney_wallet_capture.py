"""Regression tests for the actual portfolio-header clipboard variants."""
from types import SimpleNamespace
from datetime import datetime, timezone

import pytest

from app.domains.indmoney_us.service import IndMoneyUsPortfolioService, WALLET_UNVERIFIED


@pytest.mark.parametrize(("header", "expected"), [
    ("My Portfolio\n$123.45\nAdd money", 123.45),
    ("My Portfolio\nWallet Balance\n$123.45\nAdd money", 123.45),
    ("Wallet Balance: $1,234.56\nGo to wallet $1,234.56", 1234.56),
    ("Go to wallet $0.00", 0.0),
    ("Wallet\n$25.50", 25.50),
    ("Wallet Balance: $12.00\nGo to wallet $13.00", None),
    ("Wallet Balance\nAdd money", None),
    ("Wallet History\n$50.00", None),
    ("Wallet Balance: Current Value $12.00", None),
])
def test_wallet_header_variants(header, expected):
    service = IndMoneyUsPortfolioService()
    lines = service._normalized_lines(header + "\nCurrent Value\n$900.00\nCurrent Holdings (1)\nWallet\n$400.00")
    assert service._parse_wallet_balance(lines) == expected


def test_saved_raw_capture_recovers_missing_wallet_without_changing_row():
    service = IndMoneyUsPortfolioService()
    now = datetime(2026, 12, 1, 17, tzinfo=timezone.utc)
    row = SimpleNamespace(
        id=1, snapshot_date=now.date(), market_session_date=now.date(),
        captured_at=now, source="manual_paste", parse_status="parsed",
        raw_text="My Portfolio\nWallet Balance\n$12.34\nCurrent Value\n$100.00",
        parse_warnings=[WALLET_UNVERIFIED], holdings_count=1, reported_holdings_count=1,
        indices_count=0, wallet_balance=None, current_value=100, invested_value=90,
        day_return_value=0, day_return_percent=0, total_return_value=10, total_return_percent=11.1,
    )
    serialized = service.serialize_summary(row)
    assert serialized["wallet_balance"] == 12.34
    assert WALLET_UNVERIFIED not in serialized["parse_warnings"]
    assert row.wallet_balance is None
    row.raw_text = "Wallet Balance\nAdd money\nCurrent Value\n$100.00"
    assert WALLET_UNVERIFIED in service.serialize_summary(row)["parse_warnings"]

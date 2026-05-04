"""Tests for data/congress.py — parsing, deduplication, age filtering."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from data.congress import (
    Disclosure,
    _make_uid,
    _parse_amount,
    _parse_date,
    _parse_house,
    _parse_senate,
    _valid_ticker,
    fetch_new_disclosures,
)


# ---------------------------------------------------------------------------
# _parse_amount
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("$1,001 - $15,000", (1001, 15000)),
    ("$15,001 - $50,000", (15001, 50000)),
    ("$250,001 - $500,000", (250001, 500000)),
    ("Over $5,000,000", (5000000, 50000000)),
    ("", (0, 0)),
    ("N/A", (0, 0)),
])
def test_parse_amount(raw, expected):
    assert _parse_amount(raw) == expected


# ---------------------------------------------------------------------------
# _parse_date
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("2024-03-15", date(2024, 3, 15)),
    ("03/15/2024", date(2024, 3, 15)),
    ("03/15/24", date(2024, 3, 15)),
    ("", None),
    ("not-a-date", None),
])
def test_parse_date(raw, expected):
    assert _parse_date(raw) == expected


# ---------------------------------------------------------------------------
# _valid_ticker
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ticker,valid", [
    ("NVDA", True),
    ("AAPL", True),
    ("SPY", True),
    ("A", True),
    ("GOOGL", True),
    ("NVDA240119C00500000", False),   # OCC symbol
    ("BRK.B", False),                 # dot
    ("123", False),                   # numbers
    ("", False),
    ("TOOLONG", False),               # 7 chars
])
def test_valid_ticker(ticker, valid):
    assert _valid_ticker(ticker) == valid


# ---------------------------------------------------------------------------
# _parse_house
# ---------------------------------------------------------------------------

def _house_row(**overrides):
    base = {
        "representative": "Nancy Pelosi",
        "ticker": "NVDA",
        "asset_description": "NVIDIA Corporation",
        "asset_type": "Stock",
        "type": "Purchase",
        "transaction_date": "2024-03-10",
        "disclosure_date": "2024-03-15",
        "amount": "$250,001 - $500,000",
        "ptr_link": "https://example.com/filing",
    }
    base.update(overrides)
    return base


def test_parse_house_basic():
    rows = [_house_row()]
    disclosures = _parse_house(rows)
    assert len(disclosures) == 1
    d = disclosures[0]
    assert d.member == "Nancy Pelosi"
    assert d.ticker == "NVDA"
    assert d.trade_type == "Purchase"
    assert d.amount_low == 250001
    assert d.amount_high == 500000
    assert d.chamber == "house"
    assert d.transaction_date == date(2024, 3, 10)


def test_parse_house_skips_invalid_ticker():
    rows = [_house_row(ticker="N/A"), _house_row(ticker="BRK.B"), _house_row()]
    disclosures = _parse_house(rows)
    assert len(disclosures) == 1
    assert disclosures[0].ticker == "NVDA"


def test_parse_house_skips_missing_ticker():
    rows = [_house_row(ticker=""), _house_row()]
    disclosures = _parse_house(rows)
    assert len(disclosures) == 1


# ---------------------------------------------------------------------------
# _parse_senate
# ---------------------------------------------------------------------------

def _senate_row(**overrides):
    base = {
        "senator": "Tommy Tuberville",
        "ticker": "XOM",
        "asset_description": "Exxon Mobil",
        "asset_type": "Stock",
        "type": "Purchase",
        "transaction_date": "2024-03-10",
        "disclosure_date": "2024-03-20",
        "amount": "$15,001 - $50,000",
    }
    base.update(overrides)
    return base


def test_parse_senate_basic():
    rows = [_senate_row()]
    disclosures = _parse_senate(rows)
    assert len(disclosures) == 1
    d = disclosures[0]
    assert d.member == "Tommy Tuberville"
    assert d.ticker == "XOM"
    assert d.chamber == "senate"


def test_parse_senate_first_last_name_fallback():
    row = _senate_row()
    del row["senator"]
    row["first_name"] = "Tommy"
    row["last_name"] = "Tuberville"
    disclosures = _parse_senate([row])
    assert disclosures[0].member == "Tommy Tuberville"


# ---------------------------------------------------------------------------
# fetch_new_disclosures — deduplication + age filtering
# ---------------------------------------------------------------------------

def _make_fresh_house_rows(n: int, days_ago: int = 3) -> list[dict]:
    tx = (date.today() - timedelta(days=days_ago)).isoformat()
    tickers = ["NVDA", "AAPL", "MSFT", "META", "GOOGL"]
    return [
        _house_row(ticker=tickers[i % len(tickers)], transaction_date=tx,
                   amount=f"${15001 + i} - ${50000 + i}")
        for i in range(n)
    ]


def test_fetch_new_disclosures_deduplication(tmp_path, monkeypatch):
    monkeypatch.setattr("data.congress.DATA_STORE", tmp_path)
    monkeypatch.setattr("data.congress.SEEN_FILE", tmp_path / "seen.json")

    rows = _make_fresh_house_rows(3)

    # _fetch is called twice per poll (house + senate); return rows for house, [] for senate
    with patch("data.congress._fetch", side_effect=[rows, []]) as _:
        first = fetch_new_disclosures()
    assert len(first) == 3

    # Second poll: same data → no new disclosures
    with patch("data.congress._fetch", side_effect=[rows, []]) as _:
        second = fetch_new_disclosures()
    assert len(second) == 0


def test_fetch_new_disclosures_age_filter(tmp_path, monkeypatch):
    monkeypatch.setattr("data.congress.DATA_STORE", tmp_path)
    monkeypatch.setattr("data.congress.SEEN_FILE", tmp_path / "seen.json")

    old_row = _house_row(
        ticker="TSLA",
        transaction_date=(date.today() - timedelta(days=60)).isoformat(),
    )
    fresh_row = _house_row(
        ticker="NVDA",
        transaction_date=(date.today() - timedelta(days=5)).isoformat(),
    )

    with patch("data.congress._fetch", side_effect=[[old_row, fresh_row], []]):
        result = fetch_new_disclosures()

    # Only the fresh row should be returned
    assert len(result) == 1
    assert result[0].ticker == "NVDA"


def test_uid_is_deterministic():
    uid1 = _make_uid("Nancy Pelosi", "NVDA", "Purchase", "2024-03-10", "$250,001 - $500,000")
    uid2 = _make_uid("nancy pelosi", "nvda", "Purchase", "2024-03-10", "$250,001 - $500,000")
    assert uid1 == uid2  # case-normalized in _make_uid

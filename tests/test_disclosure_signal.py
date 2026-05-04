"""Tests for signals/disclosure.py — member filter, direction, amount gate."""
from __future__ import annotations

from datetime import date

import pytest

from data.congress import Disclosure
from signals.disclosure import evaluate


def _disclosure(**overrides) -> Disclosure:
    base = dict(
        uid="abc123",
        member="Nancy Pelosi",
        chamber="house",
        ticker="NVDA",
        asset_description="NVIDIA Corporation",
        asset_type="Stock",
        trade_type="Purchase",
        transaction_date=date(2024, 3, 10),
        disclosure_date=date(2024, 3, 15),
        amount_low=250_001,
        amount_high=500_000,
        ptr_link="",
    )
    base.update(overrides)
    return Disclosure(**base)


# ---------------------------------------------------------------------------
# Member filter
# ---------------------------------------------------------------------------

def test_tracked_member_passes():
    sig = evaluate(_disclosure(member="Nancy Pelosi"))
    assert sig is not None
    assert sig.direction == "bull"


def test_untracked_member_filtered():
    sig = evaluate(_disclosure(member="John Smith"))
    assert sig is None


def test_member_match_is_case_insensitive():
    sig = evaluate(_disclosure(member="nancy pelosi"))
    assert sig is not None


def test_partial_name_match():
    # "Pelosi" is contained in "Nancy Pelosi" (in tracked_members_lower)
    sig = evaluate(_disclosure(member="Nancy Pelosi Jr."))
    assert sig is not None


# ---------------------------------------------------------------------------
# Trade direction
# ---------------------------------------------------------------------------

def test_purchase_is_bull():
    sig = evaluate(_disclosure(trade_type="Purchase"))
    assert sig is not None
    assert sig.direction == "bull"


def test_sale_is_bear():
    sig = evaluate(_disclosure(trade_type="Sale"))
    assert sig is not None
    assert sig.direction == "bear"


def test_sale_partial_is_bear():
    sig = evaluate(_disclosure(trade_type="Sale (Partial)"))
    assert sig is not None
    assert sig.direction == "bear"


def test_exchange_is_skipped():
    sig = evaluate(_disclosure(trade_type="Exchange"))
    assert sig is None


# ---------------------------------------------------------------------------
# Amount filter
# ---------------------------------------------------------------------------

def test_amount_below_threshold_skipped():
    sig = evaluate(_disclosure(amount_low=1_000))
    assert sig is None


def test_amount_at_threshold_passes():
    sig = evaluate(_disclosure(amount_low=15_000))
    assert sig is not None


# ---------------------------------------------------------------------------
# Asset type filter
# ---------------------------------------------------------------------------

def test_stock_option_passes():
    # Options disclosures still give us a tradeable underlying
    sig = evaluate(_disclosure(asset_type="Stock Option"))
    assert sig is not None


def test_mutual_fund_skipped():
    sig = evaluate(_disclosure(asset_type="Mutual Fund"))
    assert sig is None


def test_bond_skipped():
    sig = evaluate(_disclosure(asset_type="Bond"))
    assert sig is None


# ---------------------------------------------------------------------------
# Signal fields
# ---------------------------------------------------------------------------

def test_signal_ticker_matches_disclosure():
    sig = evaluate(_disclosure(ticker="NVDA"))
    assert sig is not None
    assert sig.ticker == "NVDA"


def test_signal_reason_contains_member_and_ticker():
    sig = evaluate(_disclosure(member="Nancy Pelosi", ticker="NVDA", trade_type="Purchase"))
    assert sig is not None
    assert "Nancy Pelosi" in sig.reason
    assert "NVDA" in sig.reason

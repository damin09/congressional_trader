"""Convert a congressional disclosure into a bull/bear trading signal.

Filters:
  - member must be in config.tracked_members (case-insensitive)
  - trade_type must be a Purchase or Sale variant
  - amount_low must meet min_trade_amount threshold
  - ticker must look like a real equity (validated upstream in congress.py)
  - skip non-equity asset types that can't be traded directly as spreads
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from config import config
from data.congress import Disclosure
from utils.logger import get

log = get("signals.disclosure")

# Trade types that produce a bull signal (member is buying)
_BULL_TYPES = {"purchase"}

# Trade types that produce a bear signal (member is selling)
_BEAR_TYPES = {"sale", "sale (partial)", "sale (full)"}

# Asset types we skip — can't build a spread on a bond, fund, or crypto
_SKIP_ASSET_TYPES = {
    "mutual fund", "bond", "etf", "cryptocurrency", "other securities",
}


@dataclass
class DisclosureSignal:
    disclosure: Disclosure
    direction: str      # "bull" | "bear"
    ticker: str
    reason: str


def evaluate(disclosure: Disclosure) -> Optional[DisclosureSignal]:
    """Return a DisclosureSignal if this disclosure passes all filters, else None."""
    member_lower = disclosure.member.lower()
    if not any(tracked in member_lower for tracked in config.tracked_members_lower):
        return None

    if disclosure.amount_low < config.min_trade_amount:
        log.debug(
            f"{disclosure.member} {disclosure.ticker}: "
            f"amount ${disclosure.amount_low:,} < threshold ${config.min_trade_amount:,}, skip"
        )
        return None

    asset_lower = disclosure.asset_type.lower()
    if any(skip in asset_lower for skip in _SKIP_ASSET_TYPES):
        log.debug(f"{disclosure.member} {disclosure.ticker}: asset_type={disclosure.asset_type!r}, skip")
        return None

    trade_lower = disclosure.trade_type.lower().strip()

    if trade_lower in _BULL_TYPES:
        direction = "bull"
        reason = (
            f"{disclosure.member} purchased {disclosure.ticker} "
            f"(${disclosure.amount_low:,}–${disclosure.amount_high:,})"
        )
    elif trade_lower in _BEAR_TYPES:
        direction = "bear"
        reason = (
            f"{disclosure.member} sold {disclosure.ticker} "
            f"(${disclosure.amount_low:,}–${disclosure.amount_high:,})"
        )
    else:
        log.debug(f"{disclosure.member} {disclosure.ticker}: trade_type={disclosure.trade_type!r}, skip")
        return None

    log.info(f"signal {direction.upper()}: {reason}")
    return DisclosureSignal(
        disclosure=disclosure,
        direction=direction,
        ticker=disclosure.ticker,
        reason=reason,
    )

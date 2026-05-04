"""Debit spread construction for congressional trades.

Identical logic to day_trader's _debit_builder but with wider DTE window
(21-60 days) and wider spread widths to suit longer-dated positions.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from data.options import OptionContract, find_at_offset, find_atm
from strategies.base import Leg, Trade
from utils.logger import get

log = get("strategies.debit")

MAX_RR = 5.0    # max_loss <= 5x max_profit


def _by_exp(contracts: list[OptionContract]) -> dict:
    g = defaultdict(list)
    for c in contracts:
        g[c.expiration].append(c)
    return g


def build_debit_spread(
    contracts: list[OptionContract],
    symbol: str,
    direction: str,
    underlying_price: float,
    widths: tuple[float, ...],
) -> Optional[Trade]:
    """direction='bull' → bull_call spread, 'bear' → bear_put spread."""
    side = "call" if direction == "bull" else "put"
    strategy = "bull_call" if direction == "bull" else "bear_put"
    kind = "congress"

    by_exp = _by_exp(contracts)
    if not by_exp:
        log.info(f"{symbol} {strategy}: empty chain")
        return None

    candidates: list[Trade] = []
    rejections: list[str] = []

    for exp, exp_contracts in by_exp.items():
        long_leg = find_atm([c for c in exp_contracts if c.side == side], side, underlying_price)
        if long_leg is None or long_leg.mid <= 0:
            rejections.append(f"{exp}: no ATM {side} with mid quote")
            continue

        for w in widths:
            short_dir = "above" if side == "call" else "below"
            short_leg = find_at_offset(exp_contracts, side, exp, long_leg.strike, w, short_dir)
            if short_leg is None or short_leg.mid <= 0:
                rejections.append(f"{exp} w={w}: no short leg quote")
                continue
            actual_width = abs(short_leg.strike - long_leg.strike)
            if actual_width < 0.5:
                rejections.append(f"{exp} w={w}: width too narrow")
                continue
            debit = long_leg.mid - short_leg.mid
            if debit <= 0:
                rejections.append(f"{exp} w={w}: non-positive debit {debit:.2f}")
                continue
            max_profit = (actual_width - debit) * 100
            max_loss = debit * 100
            if max_profit <= 0:
                rejections.append(f"{exp} w={w}: debit >= width")
                continue
            if max_loss > MAX_RR * max_profit:
                rejections.append(f"{exp} w={w}: R/R {max_loss/max_profit:.1f}:1 exceeds {MAX_RR}:1")
                continue

            breakeven = long_leg.strike + debit if side == "call" else long_leg.strike - debit
            candidates.append(Trade(
                symbol=symbol, strategy=strategy, kind=kind,
                legs=[Leg(long_leg, "buy"), Leg(short_leg, "sell")],
                expiration=exp, debit=debit,
                max_profit=max_profit, max_loss=max_loss,
                breakeven=round(breakeven, 2),
                rationale={
                    "width": actual_width,
                    "rr": max_profit / max(max_loss, 1e-9),
                    "long_strike": long_leg.strike,
                    "short_strike": short_leg.strike,
                    "exp_dte": (exp - __import__("datetime").date.today()).days,
                },
            ))

    if not candidates:
        sample = "; ".join(rejections[:3]) if rejections else "no expirations evaluated"
        log.info(f"{symbol} {strategy}: no acceptable spread ({len(rejections)} rejections). {sample}")
        return None

    # Prefer best reward-to-risk among candidates with the most DTE (let it run)
    candidates.sort(key=lambda t: (t.rationale["exp_dte"], t.rationale["rr"]), reverse=True)
    return candidates[0]

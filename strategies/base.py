"""Trade dataclass for congressional trader."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from data.options import OptionContract


@dataclass
class Leg:
    contract: OptionContract
    side: str       # "buy" | "sell"
    qty: int = 1


@dataclass
class Trade:
    symbol: str
    strategy: str   # "bull_call" | "bear_put"
    kind: str       # always "congress" for this bot
    legs: list[Leg]
    expiration: date
    debit: float    # per spread (always positive)
    max_profit: float
    max_loss: float
    breakeven: float
    contracts: int = 1
    rationale: dict = field(default_factory=dict)

    @property
    def total_max_loss(self) -> float:
        return self.max_loss * self.contracts

    @property
    def total_max_profit(self) -> float:
        return self.max_profit * self.contracts

    def limit_price(self) -> float:
        return self.debit

"""congressional_trader configuration. All tunable parameters live here."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).parent
DATA_STORE = PROJECT_ROOT / "data_store"
LOG_DIR = PROJECT_ROOT / os.getenv("CT_LOG_DIR", "logs")

for _p in (DATA_STORE, LOG_DIR):
    _p.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class Config:
    # Account & risk
    account_size: float = 25_000.0
    max_daily_loss: float = 500.0           # hard kill switch
    max_positions: int = 5
    per_trade_risk_pct: float = 0.02        # 2% = $500 max risk per trade
    max_daily_trades: int = 5

    # Tilt protection
    tilt_loss_streak: int = 3
    tilt_reduced_trades: int = 2
    tilt_size_factor: float = 0.5

    # Exits
    profit_target_pct: float = 0.50        # close at 50% gain on debit
    stop_loss_pct: float = 0.40            # close at 40% loss on debit
    close_days_before_exp: int = 7         # close 7 days before expiry

    # DTE window — 21-60 days out to absorb the disclosure delay
    dte_min: int = 21
    dte_max: int = 60

    # Spread construction
    spread_widths: tuple = (3.0, 5.0, 7.0, 10.0)

    # Congress members to follow (case-insensitive match against disclosure)
    tracked_members: List[str] = field(default_factory=lambda: [
        "Nancy Pelosi",
        "Dan Crenshaw",
        "Michael McCaul",
        "Josh Gottheimer",
        "Marjorie Taylor Greene",
        "Tommy Tuberville",
    ])

    # Minimum lower-bound of disclosed trade range to act on ($15k = meaningful)
    min_trade_amount: int = 15_000

    # How far back to look for "fresh" disclosures on each poll
    max_disclosure_age_days: int = 14

    # Liquidity filters
    min_open_interest: int = 100
    min_daily_volume: int = 50
    max_bid_ask_spread_pct: float = 0.15

    # Timing
    poll_interval_minutes: int = 15
    market_open: str = "09:30"
    market_close: str = "16:00"
    eod_summary_time: str = "16:05"
    timezone: str = "America/New_York"

    # Feature flags
    paper: bool = True

    # Secrets from env (separate keys from day_trader)
    alpaca_api_key: str = field(default_factory=lambda: os.getenv("CT_ALPACA_API_KEY", ""))
    alpaca_secret_key: str = field(default_factory=lambda: os.getenv("CT_ALPACA_SECRET_KEY", ""))
    fmp_api_key: str = field(default_factory=lambda: os.getenv("CT_FMP_API_KEY", ""))
    resend_api_key: str = field(default_factory=lambda: os.getenv("RESEND_API_KEY", ""))
    notify_email_from: str = field(default_factory=lambda: os.getenv("NOTIFY_EMAIL_FROM", ""))
    notify_email_to: str = field(default_factory=lambda: os.getenv("NOTIFY_EMAIL_TO", ""))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))

    @property
    def per_trade_risk_dollars(self) -> float:
        return self.account_size * self.per_trade_risk_pct

    @property
    def tracked_members_lower(self) -> list[str]:
        return [m.lower() for m in self.tracked_members]


config = Config()

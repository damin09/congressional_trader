"""Market clock helpers."""
from __future__ import annotations

from datetime import datetime, time

import pytz

from config import config

ET = pytz.timezone(config.timezone)


def now_et() -> datetime:
    return datetime.now(ET)


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def is_market_open(t: datetime | None = None) -> bool:
    t = t or now_et()
    if t.weekday() >= 5:
        return False
    return _hm(config.market_open) <= t.time() < _hm(config.market_close)


def is_trading_day(t: datetime | None = None) -> bool:
    t = t or now_et()
    return t.weekday() < 5

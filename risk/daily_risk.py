"""Per-day P&L state, trade counter, kill switch.

Persisted to JSON so a restart doesn't reset the kill switch mid-day.
State is keyed on the trading date (ET).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date

from config import DATA_STORE, config
from utils.clock import now_et
from utils.logger import get, trade_log

log = get("risk.daily")

STATE_FILE = DATA_STORE / "daily_state.json"


@dataclass
class DailyState:
    trade_date: str = ""
    trade_count: int = 0
    realized_pl: float = 0.0
    consecutive_losses: int = 0
    tilt_trades_remaining: int = 0
    kill_switch_active: bool = False
    closed_trade_pnls: list[float] = field(default_factory=list)


def _today() -> str:
    return now_et().date().isoformat()


def load() -> DailyState:
    today = _today()
    if not STATE_FILE.exists():
        s = DailyState(trade_date=today)
        save(s)
        return s
    try:
        raw = json.loads(STATE_FILE.read_text())
    except Exception:
        log.warning("daily_state.json unreadable, resetting")
        s = DailyState(trade_date=today)
        save(s)
        return s
    s = DailyState(**raw)
    if s.trade_date != today:
        prev_streak = s.consecutive_losses
        prev_tilt = s.tilt_trades_remaining
        s = DailyState(
            trade_date=today,
            consecutive_losses=prev_streak,
            tilt_trades_remaining=prev_tilt,
        )
        save(s)
        log.info(f"new trading day {today} — daily state reset (streak={prev_streak} preserved)")
    return s


def save(state: DailyState) -> None:
    STATE_FILE.write_text(json.dumps(asdict(state), indent=2))


def can_open_trade(state: DailyState) -> tuple[bool, str | None]:
    if state.kill_switch_active:
        return False, "kill switch active"
    if state.trade_count >= config.max_daily_trades:
        return False, f"max_daily_trades ({config.max_daily_trades}) reached"
    if state.realized_pl <= -config.max_daily_loss:
        return False, f"daily loss {state.realized_pl:.2f} <= -{config.max_daily_loss:.0f}"
    return True, None


def record_trade_open(state: DailyState) -> None:
    state.trade_count += 1
    if state.tilt_trades_remaining > 0:
        state.tilt_trades_remaining -= 1
    save(state)


def record_trade_close(state: DailyState, pnl: float) -> None:
    state.realized_pl += pnl
    state.closed_trade_pnls.append(pnl)
    if pnl < 0:
        state.consecutive_losses += 1
        if (state.consecutive_losses >= config.tilt_loss_streak
                and state.tilt_trades_remaining == 0):
            state.tilt_trades_remaining = config.tilt_reduced_trades
            log.warning(
                f"TILT: {state.consecutive_losses} consecutive losses → "
                f"next {config.tilt_reduced_trades} trades at {config.tilt_size_factor:.0%} size"
            )
            trade_log("tilt_engaged", streak=state.consecutive_losses)
    else:
        state.consecutive_losses = 0
    save(state)


def check_kill_switch(state: DailyState) -> bool:
    if state.kill_switch_active:
        return True
    if state.realized_pl <= -config.max_daily_loss:
        state.kill_switch_active = True
        save(state)
        log.error(
            f"DAILY KILL: realized P&L {state.realized_pl:.2f} <= -{config.max_daily_loss:.0f} "
            "→ closing all positions, halting until next trading day"
        )
        trade_log("daily_kill_switch", pl=state.realized_pl)
        return True
    return False


def position_size_factor(state: DailyState) -> float:
    if state.tilt_trades_remaining > 0:
        return config.tilt_size_factor
    return 1.0

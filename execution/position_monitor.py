"""Track open congressional-trader positions, mark-to-market, evaluate exit rules.

Persists to data_store/positions.json. Exits on:
  - profit_target_pct (50% gain on debit)
  - stop_loss_pct (40% loss on debit)
  - close_days_before_exp (7 days before expiration)
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path

from alpaca.data.requests import OptionSnapshotRequest

from config import DATA_STORE, config
from data.options import _client as options_data_client
from execution import order_manager
from risk import daily_risk
from utils.clock import now_et
from utils.logger import get, trade_log

log = get("execution.monitor")

POSITIONS_FILE = DATA_STORE / "positions.json"


@dataclass
class OpenPosition:
    trade_id: str
    symbol: str
    strategy: str           # bull_call | bear_put
    kind: str               # always "congress"
    expiration: str
    contracts: int
    entry_debit: float
    leg_symbols: list[str]
    leg_sides: list[str]
    max_loss: float
    max_profit: float
    opened_at: str
    member: str = ""        # congress member who triggered the trade
    closed: bool = False
    last_mark: float = 0.0
    unrealized_pl: float = 0.0


def load_positions() -> list[OpenPosition]:
    if not POSITIONS_FILE.exists():
        return []
    raw = json.loads(POSITIONS_FILE.read_text())
    return [OpenPosition(**r) for r in raw if not r.get("closed")]


def save_positions(positions: list[OpenPosition]) -> None:
    POSITIONS_FILE.write_text(json.dumps([asdict(p) for p in positions], indent=2))


def record_entry(trade, order_id: str, member: str = "") -> OpenPosition:
    pos = OpenPosition(
        trade_id=order_id,
        symbol=trade.symbol,
        strategy=trade.strategy,
        kind=trade.kind,
        expiration=trade.expiration.isoformat(),
        contracts=trade.contracts,
        entry_debit=trade.debit,
        leg_symbols=[l.contract.symbol for l in trade.legs],
        leg_sides=[l.side for l in trade.legs],
        max_loss=trade.max_loss,
        max_profit=trade.max_profit,
        opened_at=datetime.utcnow().isoformat(),
        member=member,
    )
    existing = load_positions()
    existing.append(pos)
    save_positions(existing)
    return pos


def _mark(pos: OpenPosition) -> None:
    try:
        req = OptionSnapshotRequest(symbol_or_symbols=pos.leg_symbols)
        snaps = options_data_client().get_option_snapshot(req)
    except Exception as e:
        log.warning(f"{pos.symbol}: snapshot fail: {e}")
        return

    spread_value = 0.0
    for sym, side in zip(pos.leg_symbols, pos.leg_sides):
        s = snaps.get(sym)
        if not s:
            continue
        q = getattr(s, "latest_quote", None)
        bid = float(getattr(q, "bid_price", 0.0) or 0.0) if q else 0.0
        ask = float(getattr(q, "ask_price", 0.0) or 0.0) if q else 0.0
        mid = (bid + ask) / 2 if bid and ask else 0.0
        sign = 1 if side == "buy" else -1
        spread_value += sign * mid

    pos.last_mark = spread_value
    pos.unrealized_pl = (spread_value - pos.entry_debit) * 100 * pos.contracts


def _exit_decision(pos: OpenPosition) -> tuple[bool, str | None]:
    pl_per_contract = pos.unrealized_pl / max(pos.contracts, 1)
    debit_dollars = pos.entry_debit * 100

    if pl_per_contract >= debit_dollars * config.profit_target_pct:
        return True, "profit_target"
    if pl_per_contract <= -debit_dollars * config.stop_loss_pct:
        return True, "stop_loss"

    exp = date.fromisoformat(pos.expiration)
    days_to_exp = (exp - date.today()).days
    if days_to_exp <= config.close_days_before_exp:
        return True, f"close_{config.close_days_before_exp}d_before_exp"

    return False, None


def _close(pos: OpenPosition, reason: str) -> None:
    _mark(pos)
    limit = max(pos.last_mark, 0.05)
    oid = order_manager.submit_close(
        pos.symbol, pos.leg_symbols, pos.leg_sides,
        pos.contracts, limit, reason,
    )
    pos.closed = True
    if oid:
        state = daily_risk.load()
        daily_risk.record_trade_close(state, pos.unrealized_pl)
        trade_log("position_closed", symbol=pos.symbol, kind=pos.kind,
                  reason=reason, pnl=pos.unrealized_pl, order_id=oid, member=pos.member)

        from utils import notifications
        notifications.notify_exit(pos, reason)


def evaluate_all() -> list[OpenPosition]:
    positions = load_positions()
    for pos in positions:
        try:
            _mark(pos)
            do_exit, reason = _exit_decision(pos)
            if do_exit:
                _close(pos, reason)
        except Exception as e:
            log.exception(f"evaluate {pos.symbol}: {e}")
    save_positions(positions)
    return positions


def open_count() -> int:
    return len([p for p in load_positions() if not p.closed])

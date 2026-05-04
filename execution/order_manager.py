"""Multi-leg order submission for congressional trader debit spreads."""
from __future__ import annotations

import time as _time
from datetime import date
from functools import lru_cache

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import (
    AssetClass,
    OrderClass,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionIntent,
    TimeInForce,
)
from alpaca.trading.requests import (
    ClosePositionRequest,
    LimitOrderRequest,
    OptionLegRequest,
)

from config import config
from strategies.base import Trade
from utils.logger import get, trade_log

log = get("execution.orders")


@lru_cache(maxsize=1)
def trading_client() -> TradingClient:
    return TradingClient(config.alpaca_api_key, config.alpaca_secret_key, paper=config.paper)


_skip_today: set[str] = set()
_skip_date: date | None = None


def _ensure_skip_fresh() -> None:
    global _skip_date
    today = date.today()
    if _skip_date != today:
        _skip_today.clear()
        _skip_date = today


def is_skipped(symbol: str) -> bool:
    _ensure_skip_fresh()
    return symbol in _skip_today


def skip_for_today(symbol: str, reason: str) -> None:
    _ensure_skip_fresh()
    _skip_today.add(symbol)
    log.warning(f"skipping {symbol} for today: {reason}")
    trade_log("skip_today", symbol=symbol, reason=reason)


_MLEG_BLOCK = (
    "not allowed for mleg",
    "not eligible for mleg",
    "mleg order is not allowed",
    "is not enabled for options",
)


def _is_mleg_block(err: Exception) -> bool:
    msg = str(err).lower()
    return any(p in msg for p in _MLEG_BLOCK)


def _open_leg(leg) -> OptionLegRequest:
    side = OrderSide.SELL if leg.side == "sell" else OrderSide.BUY
    intent = PositionIntent.SELL_TO_OPEN if leg.side == "sell" else PositionIntent.BUY_TO_OPEN
    return OptionLegRequest(symbol=leg.contract.symbol, side=side, ratio_qty=1, position_intent=intent)


def submit_open(trade: Trade) -> str | None:
    if trade.contracts < 1:
        return None
    limit = round(trade.limit_price(), 2)
    try:
        req = LimitOrderRequest(
            qty=trade.contracts,
            limit_price=limit,
            order_class=OrderClass.MLEG,
            time_in_force=TimeInForce.DAY,
            legs=[_open_leg(l) for l in trade.legs],
            type=OrderType.LIMIT,
        )
    except TypeError:
        req = LimitOrderRequest(
            symbol=trade.legs[0].contract.symbol,
            qty=trade.contracts,
            limit_price=limit,
            order_class=OrderClass.MLEG,
            time_in_force=TimeInForce.DAY,
            legs=[_open_leg(l) for l in trade.legs],
            type=OrderType.LIMIT,
        )
    try:
        order = trading_client().submit_order(req)
        oid = str(order.id)
        trade_log("submit_open",
                  symbol=trade.symbol, strategy=trade.strategy, kind=trade.kind,
                  contracts=trade.contracts, debit=limit,
                  exp=str(trade.expiration), max_loss=trade.total_max_loss,
                  max_profit=trade.total_max_profit, order_id=oid)
        return oid
    except Exception as e:
        if _is_mleg_block(e):
            skip_for_today(trade.symbol, f"mleg rejected: {e}")
        else:
            log.exception(f"submit failed {trade.symbol}: {e}")
        return None


def submit_close(symbol_underlying: str, leg_symbols: list[str], leg_sides: list[str],
                 contracts: int, limit_price: float, reason: str) -> str | None:
    legs = []
    for sym, side in zip(leg_symbols, leg_sides):
        was_short = side == "sell"
        legs.append(OptionLegRequest(
            symbol=sym,
            side=OrderSide.BUY if was_short else OrderSide.SELL,
            ratio_qty=1,
            position_intent=PositionIntent.BUY_TO_CLOSE if was_short else PositionIntent.SELL_TO_CLOSE,
        ))
    try:
        req = LimitOrderRequest(
            qty=contracts, limit_price=round(limit_price, 2),
            order_class=OrderClass.MLEG, time_in_force=TimeInForce.DAY,
            legs=legs, type=OrderType.LIMIT,
        )
    except TypeError:
        req = LimitOrderRequest(
            symbol=leg_symbols[0],
            qty=contracts, limit_price=round(limit_price, 2),
            order_class=OrderClass.MLEG, time_in_force=TimeInForce.DAY,
            legs=legs, type=OrderType.LIMIT,
        )
    try:
        order = trading_client().submit_order(req)
        oid = str(order.id)
        trade_log("submit_close",
                  symbol=symbol_underlying, contracts=contracts,
                  limit=limit_price, reason=reason, order_id=oid)
        return oid
    except Exception as e:
        log.exception(f"close submit failed {symbol_underlying}: {e}")
        return None


def wait_for_fill(order_id: str, timeout: int = 30) -> bool:
    deadline = _time.time() + timeout
    client = trading_client()
    while _time.time() < deadline:
        try:
            o = client.get_order_by_id(order_id)
            status = OrderStatus(o.status) if not isinstance(o.status, OrderStatus) else o.status
            if status == OrderStatus.FILLED:
                return True
            if status in (OrderStatus.REJECTED, OrderStatus.CANCELED, OrderStatus.EXPIRED):
                return False
        except Exception as e:
            log.warning(f"poll error {order_id}: {e}")
        _time.sleep(2)
    try:
        client.cancel_order_by_id(order_id)
    except Exception:
        pass
    return False


def get_open_option_positions():
    positions = trading_client().get_all_positions()
    return [p for p in positions if getattr(p, "asset_class", None) == AssetClass.US_OPTION]


def cancel_all_open_orders() -> None:
    try:
        trading_client().cancel_orders()
    except Exception as e:
        log.warning(f"cancel_orders: {e}")


def close_position_raw(occ_symbol: str, qty: int | None = None) -> bool:
    try:
        req = None if qty is None else ClosePositionRequest(qty=str(abs(qty)))
        trading_client().close_position(occ_symbol, req)
        trade_log("close_raw", symbol=occ_symbol, qty=qty)
        return True
    except Exception as e:
        log.exception(f"close failed {occ_symbol}: {e}")
        return False


def close_all() -> None:
    cancel_all_open_orders()
    for p in get_open_option_positions():
        close_position_raw(p.symbol)
    trade_log("close_all")

"""Position sizer with tilt-protection scaling."""
from __future__ import annotations

from config import config
from risk import daily_risk
from strategies.base import Trade
from utils.logger import get

log = get("risk.tilt")


def size_trade(trade: Trade, state: daily_risk.DailyState | None = None) -> Trade | None:
    """Set trade.contracts based on risk budget. Returns None if 1 contract exceeds budget."""
    state = state if state is not None else daily_risk.load()
    if trade.max_loss <= 0:
        return None
    budget = config.per_trade_risk_dollars
    base_contracts = int(budget // trade.max_loss)
    if base_contracts <= 0:
        log.info(
            f"{trade.symbol} {trade.strategy}: "
            f"1 contract risks ${trade.max_loss:.0f} > budget ${budget:.0f}"
        )
        return None
    factor = daily_risk.position_size_factor(state)
    contracts = max(int(base_contracts * factor), 1) if factor < 1.0 else base_contracts
    if factor < 1.0:
        log.info(
            f"{trade.symbol}: tilt sizing {factor:.0%} → "
            f"{base_contracts} → {contracts} contracts"
        )
    trade.contracts = contracts
    return trade

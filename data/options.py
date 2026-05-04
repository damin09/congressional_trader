"""Options chain fetching, OCC parser, liquidity filter."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Optional

from alpaca.data.historical.option import OptionHistoricalDataClient
from alpaca.data.requests import OptionChainRequest

from config import config
from utils.logger import get

log = get("data.options")


@dataclass
class OptionContract:
    symbol: str
    underlying: str
    expiration: date
    strike: float
    side: str
    bid: float = 0.0
    ask: float = 0.0
    mid: float = 0.0
    last: float = 0.0
    volume: int = 0
    open_interest: int = 0
    iv: float = 0.0
    delta: float = 0.0
    gamma: float = 0.0
    theta: float = 0.0
    vega: float = 0.0
    extra: dict = field(default_factory=dict)

    @property
    def spread_pct(self) -> float:
        if self.mid <= 0:
            return 1.0
        return (self.ask - self.bid) / self.mid


@lru_cache(maxsize=1)
def _client() -> OptionHistoricalDataClient:
    return OptionHistoricalDataClient(config.alpaca_api_key, config.alpaca_secret_key)


def parse_occ(occ: str) -> dict:
    if len(occ) < 16:
        raise ValueError(occ)
    strike_str = occ[-8:]
    side_char = occ[-9]
    date_str = occ[-15:-9]
    underlying = occ[:-15]
    expiration = datetime.strptime(date_str, "%y%m%d").date()
    strike = int(strike_str) / 1000.0
    side = "call" if side_char.upper() == "C" else "put"
    return {"underlying": underlying, "expiration": expiration, "strike": strike, "side": side}


def _to_contract(symbol: str, snap, underlying: str, expiration: date,
                 strike: float, side: str) -> OptionContract:
    quote = getattr(snap, "latest_quote", None)
    trade = getattr(snap, "latest_trade", None)
    greeks = getattr(snap, "greeks", None)
    iv = getattr(snap, "implied_volatility", 0.0) or 0.0

    bid = float(getattr(quote, "bid_price", 0.0) or 0.0) if quote else 0.0
    ask = float(getattr(quote, "ask_price", 0.0) or 0.0) if quote else 0.0
    mid = (bid + ask) / 2 if (bid > 0 and ask > 0) else float(getattr(trade, "price", 0.0) or 0.0)
    last = float(getattr(trade, "price", 0.0) or 0.0) if trade else 0.0

    return OptionContract(
        symbol=symbol, underlying=underlying, expiration=expiration,
        strike=float(strike), side=side, bid=bid, ask=ask, mid=mid, last=last,
        iv=float(iv) if iv else 0.0,
        delta=float(getattr(greeks, "delta", 0.0) or 0.0) if greeks else 0.0,
        gamma=float(getattr(greeks, "gamma", 0.0) or 0.0) if greeks else 0.0,
        theta=float(getattr(greeks, "theta", 0.0) or 0.0) if greeks else 0.0,
        vega=float(getattr(greeks, "vega", 0.0) or 0.0) if greeks else 0.0,
    )


def get_chain(underlying: str, dte_min: int, dte_max: int) -> list[OptionContract]:
    today = datetime.utcnow().date()
    exp_min = today + timedelta(days=dte_min)
    exp_max = today + timedelta(days=dte_max)
    try:
        snap_map = _client().get_option_chain(OptionChainRequest(underlying_symbol=underlying))
    except Exception as e:
        log.warning(f"{underlying}: chain fetch failed: {e}")
        return []

    contracts: list[OptionContract] = []
    for occ_symbol, snap in snap_map.items():
        try:
            p = parse_occ(occ_symbol)
        except Exception:
            continue
        if not (exp_min <= p["expiration"] <= exp_max):
            continue
        contracts.append(_to_contract(occ_symbol, snap, underlying,
                                      p["expiration"], p["strike"], p["side"]))
    return contracts


def filter_liquid(contracts: list[OptionContract]) -> list[OptionContract]:
    out = []
    for c in contracts:
        if c.mid <= 0:
            continue
        if c.spread_pct > config.max_bid_ask_spread_pct:
            continue
        if c.open_interest and c.open_interest < config.min_open_interest:
            continue
        if c.volume and c.volume < config.min_daily_volume:
            continue
        out.append(c)
    return out


def find_atm(contracts: list[OptionContract], side: str, price: float) -> Optional[OptionContract]:
    pool = [c for c in contracts if c.side == side and c.mid > 0]
    if not pool:
        return None
    return min(pool, key=lambda c: abs(c.strike - price))


def find_at_offset(contracts: list[OptionContract], side: str, exp: date,
                   reference: float, dollar_offset: float,
                   direction: str) -> Optional[OptionContract]:
    target = reference + dollar_offset if direction == "above" else reference - dollar_offset
    pool = [c for c in contracts if c.side == side and c.expiration == exp]
    if not pool:
        return None
    return min(pool, key=lambda c: abs(c.strike - target))

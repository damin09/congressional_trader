"""Entry point for congressional_trader.

Polls House and Senate Stock Watcher APIs every 15 minutes during market hours.
When a tracked member's new disclosure is found and passes filters:
  1. Evaluate as bull or bear signal
  2. Fetch Alpaca options chain (21-60 DTE)
  3. Build best-R/R debit spread
  4. Size within risk budget
  5. Submit MLEG limit order on Alpaca
"""
from __future__ import annotations

import argparse
import signal
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import config
from data import congress as congress_data
from data import options
from execution import order_manager, position_monitor
from risk import daily_risk
from risk.tilt_protection import size_trade
from signals.disclosure import evaluate
from strategies._debit_builder import build_debit_spread
from utils import notifications
from utils.clock import is_market_open
from utils.logger import get, setup as setup_logging, trade_log

log = get("main")


def _get_price(ticker: str) -> float | None:
    """Fetch current mid price from the ATM option chain as a proxy for underlying price."""
    try:
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockLatestTradeRequest
        client = StockHistoricalDataClient(config.alpaca_api_key, config.alpaca_secret_key)
        resp = client.get_stock_latest_trade(StockLatestTradeRequest(symbol_or_symbols=ticker))
        trade = resp.get(ticker)
        return float(trade.price) if trade else None
    except Exception as e:
        log.warning(f"{ticker}: price fetch failed: {e}")
        return None


def process_disclosure(disclosure) -> None:
    """Evaluate one disclosure and place a trade if all conditions are met."""
    sig = evaluate(disclosure)
    if sig is None:
        return

    if order_manager.is_skipped(sig.ticker):
        return

    state = daily_risk.load()
    can, reason = daily_risk.can_open_trade(state)
    if not can:
        log.info(f"no new trades ({reason}) — skipping {sig.ticker} signal")
        return

    if position_monitor.open_count() >= config.max_positions:
        log.info(f"max positions ({config.max_positions}) reached — skipping {sig.ticker}")
        return

    price = _get_price(sig.ticker)
    if price is None:
        log.info(f"{sig.ticker}: could not fetch price, skipping")
        return

    chain = options.filter_liquid(
        options.get_chain(sig.ticker, config.dte_min, config.dte_max)
    )
    if not chain:
        log.info(f"{sig.ticker}: no liquid {config.dte_min}-{config.dte_max} DTE chain")
        return

    trade = build_debit_spread(chain, sig.ticker, sig.direction, price, config.spread_widths)
    if trade is None:
        return

    sized = size_trade(trade, state)
    if sized is None:
        log.info(
            f"{sig.ticker}: sizing rejected "
            f"(1 contract risks ${trade.max_loss:.0f}, budget ${config.per_trade_risk_dollars:.0f})"
        )
        return

    log.info(
        f"placing {sized.strategy} on {sig.ticker} x{sized.contracts} — {sig.reason}"
    )
    notifications.notify_disclosure(disclosure, sig.direction)

    order_id = order_manager.submit_open(sized)
    if not order_id:
        return

    if order_manager.wait_for_fill(order_id):
        position_monitor.record_entry(sized, order_id, member=disclosure.member)
        daily_risk.record_trade_open(state)
        notifications.notify_entry(sized, disclosure)
        trade_log("trade_placed",
                  symbol=sig.ticker, strategy=sized.strategy,
                  member=disclosure.member, direction=sig.direction,
                  contracts=sized.contracts, debit=sized.debit,
                  exp=str(sized.expiration), order_id=order_id)
    else:
        log.info(f"{sig.ticker}: order {order_id} did not fill")


def poll_job() -> None:
    """Main poll job — runs every 15 minutes during market hours."""
    if not is_market_open():
        return
    log.info("== poll ==")
    try:
        position_monitor.evaluate_all()

        state = daily_risk.load()
        if daily_risk.check_kill_switch(state):
            order_manager.close_all()
            notifications.notify_kill_switch(state.realized_pl)
            return

        new_disclosures = congress_data.fetch_new_disclosures()
        for disclosure in new_disclosures:
            try:
                process_disclosure(disclosure)
            except Exception as e:
                log.exception(f"disclosure {disclosure.ticker} ({disclosure.member}): {e}")

    except Exception as e:
        log.exception(f"poll_job: {e}")


def eod_summary_job() -> None:
    log.info("== EOD summary ==")
    try:
        state = daily_risk.load()
        notifications.notify_daily_summary(state)
    except Exception as e:
        log.exception(f"eod_summary_job: {e}")


def run_once() -> None:
    setup_logging()
    log.info("== run_once ==")
    poll_job()


def run_scheduler() -> None:
    setup_logging()
    log.info(
        f"congressional_trader scheduler "
        f"tz={config.timezone} paper={config.paper} "
        f"poll_interval={config.poll_interval_minutes}m"
    )
    sched = BlockingScheduler(timezone=config.timezone)

    sched.add_job(
        poll_job,
        IntervalTrigger(minutes=config.poll_interval_minutes),
        id="poll",
        max_instances=1,
    )

    eod_h, eod_m = config.eod_summary_time.split(":")
    sched.add_job(
        eod_summary_job,
        CronTrigger(day_of_week="mon-fri", hour=int(eod_h), minute=int(eod_m)),
        id="eod",
    )

    def _shutdown(signum, frame):
        log.info(f"signal {signum} → shutdown")
        sched.shutdown(wait=False)
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)
    sched.start()


def main() -> None:
    p = argparse.ArgumentParser(description="Congressional trades follower")
    p.add_argument("--once", action="store_true", help="run a single poll and exit")
    p.add_argument(
        "--check-disclosures",
        action="store_true",
        help="fetch and print new disclosures without placing trades",
    )
    args = p.parse_args()

    if args.once:
        run_once()
    elif args.check_disclosures:
        setup_logging()
        disclosures = congress_data.fetch_new_disclosures()
        for d in disclosures:
            sig = evaluate(d)
            flag = f"[{sig.direction.upper()}]" if sig else "[skip]"
            print(
                f"{flag} {d.member:<30} {d.ticker:<6} "
                f"{d.trade_type:<20} ${d.amount_low:>10,} "
                f"tx={d.transaction_date}"
            )
        print(f"\n{len(disclosures)} new disclosures")
    else:
        run_scheduler()


if __name__ == "__main__":
    main()

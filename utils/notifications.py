"""Resend email notifications."""
from __future__ import annotations

from config import config
from utils.logger import get

log = get("utils.notify")
_resend_ready = False


def _client():
    global _resend_ready
    if not config.resend_api_key:
        return None
    import resend  # type: ignore
    if not _resend_ready:
        resend.api_key = config.resend_api_key
        _resend_ready = True
    return resend


def _send(subject: str, html: str) -> None:
    client = _client()
    if client is None or not config.notify_email_to:
        log.info(f"notify(skipped): {subject}")
        return
    try:
        client.Emails.send({
            "from": config.notify_email_from or "congress-trader@example.com",
            "to": [config.notify_email_to],
            "subject": subject,
            "html": html,
        })
    except Exception as e:
        log.warning(f"resend failed: {e}")


def notify_disclosure(disclosure, direction: str) -> None:
    arrow = "BULL" if direction == "bull" else "BEAR"
    color = "#2ecc71" if direction == "bull" else "#e74c3c"
    action = "Purchase" if direction == "bull" else "Sale"
    html = f"""
    <h3 style="color:{color}">[{arrow}] New Disclosure: {disclosure.ticker}</h3>
    <p><b>{disclosure.member}</b> ({disclosure.chamber.title()}) filed a <b>{action}</b></p>
    <ul>
      <li>Ticker: <b>{disclosure.ticker}</b> — {disclosure.asset_description}</li>
      <li>Asset type: {disclosure.asset_type}</li>
      <li>Amount: ${disclosure.amount_low:,} – ${disclosure.amount_high:,}</li>
      <li>Transaction date: {disclosure.transaction_date}</li>
      <li>Disclosure date: {disclosure.disclosure_date}</li>
    </ul>
    """
    _send(f"[CongressTrader] Disclosure {disclosure.ticker} ({arrow})", html)


def notify_entry(trade, disclosure) -> None:
    legs = "".join(
        f"<li>{l.side.upper()} {l.contract.symbol} mid=${l.contract.mid:.2f}</li>"
        for l in trade.legs
    )
    html = f"""
    <h3>Entry: {trade.symbol} {trade.strategy}</h3>
    <p>Triggered by <b>{disclosure.member}</b> ({disclosure.trade_type} ${disclosure.amount_low:,}+)</p>
    <p>Contracts: {trade.contracts} · Debit: ${trade.debit:.2f}
       · Max profit: ${trade.total_max_profit:.0f} · Max loss: ${trade.total_max_loss:.0f}</p>
    <p>Exp: {trade.expiration} · Breakeven: {trade.breakeven}</p>
    <ul>{legs}</ul>
    """
    _send(f"[CongressTrader] Entry {trade.symbol} {trade.strategy}", html)


def notify_exit(pos, reason: str) -> None:
    html = f"""
    <h3>Exit: {pos.symbol} {pos.strategy}</h3>
    <p>Reason: <b>{reason}</b> · P&L: ${pos.unrealized_pl:.2f} · Contracts: {pos.contracts}</p>
    """
    _send(f"[CongressTrader] Exit {pos.symbol} ({reason})", html)


def notify_kill_switch(realized_pl: float) -> None:
    html = f"""
    <h2 style="color:red">DAILY KILL SWITCH</h2>
    <p>Realized P&L ${realized_pl:.2f} hit the daily loss cap.
       All positions closed; halted until tomorrow.</p>
    """
    _send("[CongressTrader] DAILY KILL SWITCH", html)


def notify_daily_summary(state) -> None:
    pnls = state.closed_trade_pnls or []
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    avg_w = (sum(wins) / len(wins)) if wins else 0
    avg_l = (sum(losses) / len(losses)) if losses else 0
    win_rate = (len(wins) / len(pnls)) if pnls else 0
    html = f"""
    <h3>Daily Summary {state.trade_date}</h3>
    <p>Trades: {state.trade_count} · Realized P&L: ${state.realized_pl:.2f}
       · Win rate: {win_rate*100:.0f}% · Avg win: ${avg_w:.2f} · Avg loss: ${avg_l:.2f}</p>
    <p>Consecutive losses: {state.consecutive_losses}
       · Tilt trades remaining: {state.tilt_trades_remaining}
       · Kill switch: {state.kill_switch_active}</p>
    """
    _send(f"[CongressTrader] Daily Summary {state.trade_date}", html)

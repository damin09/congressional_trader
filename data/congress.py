"""Congressional trade disclosures from House and Senate Stock Watcher APIs.

House Stock Watcher: https://housestockwatcher.com/api/issuances/json
Senate Stock Watcher: https://senatestockwatcher.com/api/issuances/json

Both are free, no API key required. On first run, all existing disclosures within
max_disclosure_age_days are marked seen (no trades placed). Subsequent polls only
surface truly new filings.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

import requests

from config import DATA_STORE, config
from utils.logger import get

log = get("data.congress")

HOUSE_URL = "https://housestockwatcher.com/api/issuances/json"
SENATE_URL = "https://senatestockwatcher.com/api/issuances/json"

SEEN_FILE = DATA_STORE / "seen_disclosures.json"

_AMOUNT_RE = re.compile(r"[\d,]+")
# Valid stock tickers: 1-5 uppercase letters only (excludes OCC symbols, funds with numbers)
_TICKER_RE = re.compile(r"^[A-Z]{1,5}$")


@dataclass
class Disclosure:
    uid: str
    member: str
    chamber: str                    # "house" | "senate"
    ticker: str
    asset_description: str
    asset_type: str                 # "Stock" | "Stock Option" | etc.
    trade_type: str                 # "Purchase" | "Sale" | "Sale (Partial)"
    transaction_date: Optional[date]
    disclosure_date: Optional[date]
    amount_low: int                 # lower bound of reported range ($)
    amount_high: int                # upper bound of reported range ($)
    ptr_link: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_amount(raw: str) -> tuple[int, int]:
    """Parse '$15,001 - $50,000' → (15001, 50000). 'Over $X' → (X, X*10)."""
    if not raw:
        return 0, 0
    nums = [int(n.replace(",", "")) for n in _AMOUNT_RE.findall(raw)]
    if not nums:
        return 0, 0
    if len(nums) == 1:
        # "Over $5,000,000"
        return nums[0], nums[0] * 10
    return nums[0], nums[1]


def _parse_date(s: str) -> Optional[date]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _make_uid(member: str, ticker: str, trade_type: str,
              tx_date: str, amount: str) -> str:
    key = f"{member.lower()}|{ticker.upper()}|{trade_type}|{tx_date}|{amount}"
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def _valid_ticker(ticker: str) -> bool:
    return bool(ticker and _TICKER_RE.match(ticker))


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def _fetch(url: str, label: str) -> list[dict]:
    try:
        r = requests.get(url, timeout=30, headers={"User-Agent": "congressional-trader/1.0"})
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.warning(f"{label} fetch failed: {e}")
        return []


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _parse_house(rows: list[dict]) -> list[Disclosure]:
    out = []
    for row in rows:
        ticker = (row.get("ticker") or "").strip().upper()
        if not _valid_ticker(ticker):
            continue
        member = (row.get("representative") or "").strip()
        trade_type = (row.get("type") or "").strip()
        tx_date = row.get("transaction_date", "") or ""
        amount_raw = row.get("amount", "") or ""
        uid = _make_uid(member, ticker, trade_type, tx_date, amount_raw)
        lo, hi = _parse_amount(amount_raw)
        out.append(Disclosure(
            uid=uid,
            member=member,
            chamber="house",
            ticker=ticker,
            asset_description=row.get("asset_description", ""),
            asset_type=row.get("asset_type", "Stock"),
            trade_type=trade_type,
            transaction_date=_parse_date(tx_date),
            disclosure_date=_parse_date(row.get("disclosure_date", "") or ""),
            amount_low=lo,
            amount_high=hi,
            ptr_link=row.get("ptr_link", ""),
        ))
    return out


def _parse_senate(rows: list[dict]) -> list[Disclosure]:
    out = []
    for row in rows:
        ticker = (row.get("ticker") or "").strip().upper()
        if not _valid_ticker(ticker):
            continue
        # Senate watcher uses "senator" or first_name + last_name
        senator = row.get("senator") or ""
        if not senator:
            fn = row.get("first_name", "")
            ln = row.get("last_name", "")
            senator = f"{fn} {ln}".strip()
        member = senator.strip()
        trade_type = (row.get("type") or row.get("transaction_type") or "").strip()
        tx_date = row.get("transaction_date", "") or ""
        amount_raw = row.get("amount", "") or ""
        uid = _make_uid(member, ticker, trade_type, tx_date, amount_raw)
        lo, hi = _parse_amount(amount_raw)
        out.append(Disclosure(
            uid=uid,
            member=member,
            chamber="senate",
            ticker=ticker,
            asset_description=row.get("asset_description", ""),
            asset_type=row.get("asset_type", "Stock"),
            trade_type=trade_type,
            transaction_date=_parse_date(tx_date),
            disclosure_date=_parse_date(row.get("disclosure_date", "") or ""),
            amount_low=lo,
            amount_high=hi,
            ptr_link=row.get("ptr_link", ""),
        ))
    return out


# ---------------------------------------------------------------------------
# Seen-IDs store
# ---------------------------------------------------------------------------

def _load_seen() -> set[str]:
    if not SEEN_FILE.exists():
        return set()
    try:
        return set(json.loads(SEEN_FILE.read_text()))
    except Exception:
        return set()


def _save_seen(seen: set[str]) -> None:
    SEEN_FILE.write_text(json.dumps(sorted(seen), indent=2))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def fetch_new_disclosures() -> list[Disclosure]:
    """Return disclosures that are fresh (within max_disclosure_age_days) and not yet seen.

    All fresh disclosures — whether we trade on them or not — are added to the
    seen set so subsequent polls don't re-surface them.
    """
    seen = _load_seen()
    cutoff = date.today() - timedelta(days=config.max_disclosure_age_days)

    house_raw = _fetch(HOUSE_URL, "house")
    senate_raw = _fetch(SENATE_URL, "senate")
    all_disclosures = _parse_house(house_raw) + _parse_senate(senate_raw)

    # Only consider disclosures within the age window
    fresh = [
        d for d in all_disclosures
        if d.transaction_date and d.transaction_date >= cutoff
    ]

    new = [d for d in fresh if d.uid not in seen]

    # Mark all fresh ones as seen (prevents re-processing on next poll)
    seen.update(d.uid for d in fresh)
    _save_seen(seen)

    if new:
        log.info(
            f"disclosures: {len(new)} new | {len(fresh)} fresh | "
            f"{len(all_disclosures)} total fetched"
        )
    else:
        log.debug(
            f"disclosures: 0 new | {len(fresh)} fresh | "
            f"{len(all_disclosures)} total fetched"
        )

    return new

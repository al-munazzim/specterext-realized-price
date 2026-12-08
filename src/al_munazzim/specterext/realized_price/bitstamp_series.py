"""Offline Bitstamp BTC/USD candle ledger and calendar-gap planner.

This module has no HTTP client, wallet input, or UI integration. The provider
convention is deliberately NOT the user-imported UTC-close convention: the
published boundary has not yet been established as equivalent.
"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import sqlite3

from .rate_policy import MANUAL_SOURCE, RateKey

SOURCE = "bitstamp:btcusd:ohlc"
CURRENCY = "USD"
CONVENTION = "Bitstamp BTC/USD 86400-second OHLC candle close (boundary unverified)"
MAX_SPAN_DAYS = 36600


def _date(value):
    if not isinstance(value, str):
        raise ValueError("ISO calendar day required")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("invalid calendar day") from exc
    if parsed.isoformat() != value:
        raise ValueError("canonical ISO calendar day required")
    return parsed


def missing_days(conn: sqlite3.Connection, first: str, last: str) -> tuple[str, ...]:
    """Plan the entire explicitly supplied calendar span, including interior gaps.

    Never derive bounds from a wallet or assume the provider covers Bitcoin's
    whole history. No write occurs; a nonexistent provider ledger is empty.
    """
    start, end = _date(first), _date(last)
    span = (end - start).days
    if span < 0 or span > MAX_SPAN_DAYS:
        raise ValueError("invalid or excessive provider span")
    try:
        existing = {row[0] for row in conn.execute(
            "SELECT day FROM bitstamp_daily_candles WHERE day BETWEEN ? AND ?",
            (first, last))}
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        existing = set()
    return tuple((start + timedelta(days=i)).isoformat() for i in range(span + 1)
                 if (start + timedelta(days=i)).isoformat() not in existing)


def load_candles(conn: sqlite3.Connection, days) -> dict[RateKey, Decimal]:
    """Read the fixed provider identity; corrupt or mislabeled rows fail closed."""
    requested = set(days)
    for day in requested:
        _date(day)
    if not requested:
        return {}
    try:
        rows = conn.execute("SELECT day,close,source,currency,convention "
                            "FROM bitstamp_daily_candles").fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        return {}
    rates = {}
    for day, close, source, currency, convention in rows:
        if day not in requested:
            continue
        _date(day)
        if (source, currency, convention) != (SOURCE, CURRENCY, CONVENTION) or not isinstance(close, str):
            raise ValueError("invalid provider candle identity")
        try:
            rate = Decimal(close)
        except InvalidOperation as exc:
            raise ValueError("invalid provider close") from exc
        if not rate.is_finite() or rate <= 0:
            raise ValueError("invalid provider close")
        # The calculation core uses the manual-key interface for *already selected*
        # rates; the caller must never merge this map with imported/manual rows.
        rates[(MANUAL_SOURCE, CURRENCY, day)] = rate
    return rates


def store_candles(conn: sqlite3.Connection, candles: dict[str, str],
                  *, source: str = SOURCE, currency: str = CURRENCY,
                  convention: str = CONVENTION) -> None:
    """Atomically insert validated provider-owned candles; never overwrite.

    Caller must commit its connection. No imported history/manual table is read
    or modified. A different definition requires a separate adapter and table.
    """
    if (source, currency, convention) != (SOURCE, CURRENCY, CONVENTION):
        raise ValueError("incompatible provider series")
    if not isinstance(candles, dict) or not candles:
        raise ValueError("nonempty candle mapping required")
    validated = []
    for day, close in candles.items():
        _date(day)
        if not isinstance(close, str):
            raise ValueError("provider close must be a decimal string")
        try:
            rate = Decimal(close)
        except InvalidOperation as exc:
            raise ValueError("invalid provider close") from exc
        if not rate.is_finite() or rate <= 0:
            raise ValueError("positive finite provider close required")
        validated.append((day, str(rate)))
    conn.execute("SAVEPOINT bitstamp_candles")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS bitstamp_daily_candles ("
                     "day TEXT PRIMARY KEY, close TEXT NOT NULL, "
                     "source TEXT NOT NULL, currency TEXT NOT NULL, "
                     "convention TEXT NOT NULL, stored_at TEXT NOT NULL)")
        conn.executemany("INSERT INTO bitstamp_daily_candles VALUES "
                         "(?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                         ((day, rate, source, currency, convention) for day, rate in validated))
        conn.execute("RELEASE SAVEPOINT bitstamp_candles")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT bitstamp_candles")
        conn.execute("RELEASE SAVEPOINT bitstamp_candles")
        raise

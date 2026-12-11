"""Per-account, offline overrides for the *distinct* Bitstamp candle series.

The caller supplies an account-private SQLite connection. Never write to the
provider ledger or the generic manual UTC-close ledger. No network I/O.
"""
import sqlite3
from decimal import Decimal
from typing import Optional

from .bitstamp_series import _date, CURRENCY
from .manual_store import _rate
from .rate_policy import MANUAL_SOURCE


def _positive(value):
    rate = _rate(value)
    if rate <= 0:
        raise ValueError("Bitstamp correction must be positive")
    return rate


def overrides(conn: sqlite3.Connection, days):
    requested = {_date(day).isoformat() for day in days}
    if not requested:
        return {}
    try:
        rows = []
        ordered = sorted(requested)
        for offset in range(0, len(ordered), 900):
            chunk = ordered[offset:offset + 900]
            placeholders = ",".join("?" for _ in chunk)
            rows.extend(conn.execute("SELECT day,rate FROM bitstamp_manual_overrides "
                                     f"WHERE day IN ({placeholders})", chunk).fetchall())
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        return {}
    return {(MANUAL_SOURCE, CURRENCY, day): _positive(rate) for day, rate in rows}


def correction(conn: sqlite3.Connection, day: str, expected: Optional[str],
               proposed: str, base: Optional[str], actor: str, note: str,
               nonce: str) -> None:
    """Apply a single confirmed correction, compare against the previewed effective value.

    ``base`` is the current provider candle, checked by the route under the
    provider DB's read transaction; the caller must verify it still matches
    the preview before invoking this function. Nonces prevent token replay.
    Caller owns BEGIN IMMEDIATE and the commit/rollback.
    """
    day = _date(day).isoformat()
    new = _positive(proposed)
    old = _positive(expected) if expected is not None else None
    if not actor or len(actor) > 256 or not nonce or len(nonce) > 256 or len(note) > 500:
        raise ValueError("invalid audit metadata")
    conn.execute("SAVEPOINT bitstamp_correction")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS bitstamp_manual_overrides ("
                     "day TEXT PRIMARY KEY, rate TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS bitstamp_manual_audit ("
                     "id INTEGER PRIMARY KEY, day TEXT NOT NULL, old_rate TEXT, "
                     "new_rate TEXT NOT NULL, provider_close TEXT, actor TEXT NOT NULL, "
                     "note TEXT NOT NULL, nonce TEXT NOT NULL UNIQUE, "
                     "changed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))")
        row = conn.execute("SELECT rate FROM bitstamp_manual_overrides WHERE day=?", (day,)).fetchone()
        effective = _positive(row[0]) if row else (_positive(base) if base is not None else None)
        if effective != old or effective == new:
            raise ValueError("Bitstamp correction changed since preview or is unchanged")
        conn.execute("INSERT INTO bitstamp_manual_audit "
                     "(day,old_rate,new_rate,provider_close,actor,note,nonce) VALUES (?,?,?,?,?,?,?)",
                     (day, str(old) if old is not None else None, str(new), base,
                      actor, note, nonce))
        conn.execute("INSERT INTO bitstamp_manual_overrides(day,rate) VALUES (?,?) "
                     "ON CONFLICT(day) DO UPDATE SET rate=excluded.rate", (day, str(new)))
        conn.execute("RELEASE SAVEPOINT bitstamp_correction")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT bitstamp_correction")
        conn.execute("RELEASE SAVEPOINT bitstamp_correction")
        raise

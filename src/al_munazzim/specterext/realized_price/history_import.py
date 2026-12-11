"""Offline full-history daily series staging; no wallet access or network I/O.

A UTC-calendar-day close is a daily proxy for a UTXO's UTC block day, NOT
an intraday purchase price. Other observation conventions need separate importers.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
import sqlite3

from .manual_store import MAX_ROWS, _currency, _day, _rate, load_manual_rates
from .rate_policy import MANUAL_SOURCE

CONVENTION = "UTC calendar-day close (source-declared)"


def list_series(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    try:
        return conn.execute("SELECT source,currency,convention FROM history_series "
                            "ORDER BY source,currency,convention").fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        return []


def effective_rates(conn: sqlite3.Connection, series: tuple[str, str, str] | None,
                    days: list[str], currency: str, include_manual: bool = True) -> dict:
    """Selected UTC series plus manual-day overrides; never splice another source."""
    if series is not None and (len(series) != 3 or series[1] != currency or
                               series[2] != CONVENTION or series not in list_series(conn)):
        raise ValueError("selected history unavailable or incompatible")
    rates = {}
    if series is not None:
        for day in set(days):
            day = _day(day)
            row = conn.execute("SELECT rate FROM history_daily_rates WHERE "
                               "source=? AND currency=? AND convention=? AND day=?",
                               (*series, day)).fetchone()
            if row is not None:
                rates[(MANUAL_SOURCE, currency, day)] = _rate(row[0])
    if include_manual:
        try:
            rates.update(load_manual_rates(conn, currency, days))
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
    return rates


@dataclass(frozen=True)
class Preview:
    source: str
    currency: str
    convention: str
    first_day: str
    last_day: str
    rows: int
    gaps: tuple[str, ...]


def _metadata(source: str, provenance: str, license_note: str) -> None:
    if not all(isinstance(s, str) and s.strip() and len(s) <= 1000
               for s in (source, provenance, license_note)):
        raise ValueError("source, provenance and licensing note are required")
    if source == "manual":
        raise ValueError("manual corrections use a separate series")


def _parse(text: str) -> tuple[str, dict[str, Decimal]]:
    if not isinstance(text, str) or len(text.encode("utf-8")) > 8 * 1024 * 1024:
        raise ValueError("CSV must be UTF-8 text no larger than 8 MiB")
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    if reader.fieldnames != ["day", "currency", "rate"]:
        raise ValueError("expected header: day,currency,rate")
    currency = None
    rows: dict[str, Decimal] = {}
    try:
        for row in reader:
            if len(rows) >= MAX_ROWS or None in row or any(v is None for v in row.values()):
                raise ValueError("malformed or oversized CSV")
            day, quote = _day(row["day"]), _currency(row["currency"])
            if currency is not None and quote != currency:
                raise ValueError("mixed currencies")
            currency = quote
            if day in rows:
                raise ValueError("duplicate day requires explicit resolution")
            rows[day] = _rate(row["rate"])
    except csv.Error as exc:
        raise ValueError("malformed CSV") from exc
    if not rows or currency is None:
        raise ValueError("empty history")
    return currency, rows


def preview_history(text: str, source: str, provenance: str, license_note: str,
                    convention: str) -> Preview:
    _metadata(source, provenance, license_note)
    if convention != CONVENTION:
        raise ValueError("only explicitly declared UTC calendar-day close is supported")
    currency, rows = _parse(text)
    first, last = min(rows), max(rows)
    missing = []
    current, end = date.fromisoformat(first), date.fromisoformat(last)
    if (end - current).days > MAX_ROWS:
        raise ValueError("history date span exceeds supported preview size")
    while current <= end:
        if current.isoformat() not in rows:
            missing.append(current.isoformat())
        current += timedelta(days=1)
    return Preview(source, currency, convention, first, last, len(rows), tuple(missing))


def import_history(conn: sqlite3.Connection, text: str, source: str,
                   provenance: str, license_note: str, convention: str) -> Preview:
    """All-or-nothing import. Existing series cannot be silently replaced/spliced.

    Caller owns the private SQLite connection and must commit the transaction.
    Preview alone writes nothing; import revalidates the full input on confirmation.
    """
    preview = preview_history(text, source, provenance, license_note, convention)
    _, rows = _parse(text)
    conn.execute("SAVEPOINT history_import")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS history_series ("
                     "source TEXT NOT NULL, currency TEXT NOT NULL, convention TEXT NOT NULL, "
                     "provenance TEXT NOT NULL, license_note TEXT NOT NULL, "
                     "imported_at TEXT NOT NULL, version INTEGER NOT NULL, "
                     "PRIMARY KEY(source,currency,convention))")
        conn.execute("CREATE TABLE IF NOT EXISTS history_daily_rates ("
                     "source TEXT NOT NULL, currency TEXT NOT NULL, convention TEXT NOT NULL, "
                     "day TEXT NOT NULL, rate TEXT NOT NULL, "
                     "PRIMARY KEY(source,currency,convention,day))")
        if conn.execute("SELECT 1 FROM history_series WHERE source=? AND currency=? AND convention=?",
                        (source, preview.currency, convention)).fetchone():
            raise ValueError("series already imported; replacement requires explicit review")
        conn.execute("INSERT INTO history_series VALUES (?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'),1)",
                     (source, preview.currency, convention, provenance, license_note))
        conn.executemany("INSERT INTO history_daily_rates VALUES (?,?,?,?,?)",
                         ((source, preview.currency, convention, day, str(rate))
                          for day, rate in rows.items()))
        conn.execute("RELEASE SAVEPOINT history_import")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT history_import")
        conn.execute("RELEASE SAVEPOINT history_import")
        raise
    return preview

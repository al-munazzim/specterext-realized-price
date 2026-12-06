"""Offline manual daily rates in a caller-owned SQLite connection.

This module does not open files, inspect wallets, or make network requests.
The host chooses a private database location and controls its permissions.
"""

import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from io import StringIO
import sqlite3
from typing import Dict, Iterable

from .rate_policy import MANUAL_SOURCE, RateKey

SCHEMA_VERSION = 1
MAX_ROWS = 100_000


def _currency(value: str) -> str:
    if len(value) != 3 or not value.isascii() or not value.isalpha():
        raise ValueError("currency must be three ASCII letters")
    return value.upper()


def _day(value: str) -> str:
    try:
        if len(value) != 10 or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError as exc:
        raise ValueError("day must be a valid UTC YYYY-MM-DD date") from exc
    return value


def _rate(value: str) -> Decimal:
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("rate must be a decimal") from exc
    if not result.is_finite() or result < 0:
        raise ValueError("rate must be finite and nonnegative")
    return result


def parse_manual_csv(text: str) -> Dict[RateKey, Decimal]:
    """Validate complete UTF-8 CSV text before writing any rates.

    Header: currency,day,rate. Dates are UTC block days, prices fiat/BTC.
    Duplicate keys are rejected, even if they contain the same price.
    """
    if not isinstance(text, str):
        raise ValueError("CSV must be text")
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    if reader.fieldnames != ["currency", "day", "rate"]:
        raise ValueError("expected CSV header: currency,day,rate")
    result: Dict[RateKey, Decimal] = {}
    try:
        for row in reader:
            if len(result) >= MAX_ROWS:
                raise ValueError("too many rates")
            if None in row or any(value is None for value in row.values()):
                raise ValueError("malformed CSV row")
            key = (MANUAL_SOURCE, _currency(row["currency"]), _day(row["day"]))
            if key in result:
                raise ValueError("duplicate currency/day")
            result[key] = _rate(row["rate"])
    except csv.Error as exc:
        raise ValueError("malformed CSV") from exc
    return result


def import_manual_csv(conn: sqlite3.Connection, text: str) -> int:
    """Atomically upsert validated manual rates; return number of input rows.

    A savepoint preserves a caller's enclosing transaction on failure. SQLite
    connections are not shared across users without host-side access controls.
    """
    rates = parse_manual_csv(text)
    conn.execute("SAVEPOINT manual_rate_import")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS manual_daily_rates ("
                     "source TEXT NOT NULL, currency TEXT NOT NULL, day TEXT NOT NULL, "
                     "rate TEXT NOT NULL, schema_version INTEGER NOT NULL, "
                     "PRIMARY KEY (source, currency, day))")
        conn.executemany(
            "INSERT INTO manual_daily_rates (source, currency, day, rate, schema_version) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(source, currency, day) "
            "DO UPDATE SET rate=excluded.rate, schema_version=excluded.schema_version",
            [(source, currency, day, str(rate), SCHEMA_VERSION)
             for (source, currency, day), rate in rates.items()],
        )
        conn.execute("RELEASE SAVEPOINT manual_rate_import")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT manual_rate_import")
        conn.execute("RELEASE SAVEPOINT manual_rate_import")
        raise
    return len(rates)


def load_manual_rates(conn: sqlite3.Connection, currency: str, days: Iterable[str]) -> Dict[RateKey, Decimal]:
    """Load only requested days; no wallet identifier ever enters the store."""
    currency = _currency(currency)
    requested = {_day(day) for day in days}
    if not requested:
        return {}
    result: Dict[RateKey, Decimal] = {}
    for day in requested:
        for source, value, version in conn.execute(
            "SELECT source, rate, schema_version FROM manual_daily_rates "
            "WHERE source=? AND currency=? AND day=?",
            (MANUAL_SOURCE, currency, day),
        ):
            if version != SCHEMA_VERSION:
                raise ValueError("unsupported manual rate schema version")
            result[(source, currency, day)] = _rate(value)
    return result

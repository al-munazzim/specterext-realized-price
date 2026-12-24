"""Validate the pinned Coin Metrics full-history format and replace its base series.

Pure offline logic. The caller handles authenticated HTTP, Tor, consent, CSRF,
confirmation token and a private SQLite connection; never pass wallet dates here.
"""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
import sqlite3

from .history_import import CONVENTION, import_history
from .manual_store import _day, _rate

URL = "https://al-munazzim.github.io/btc-usd-data/btc-usd.csv"
SOURCE = "Coin Metrics PriceUSD"
PROVENANCE = URL + " (Coin Metrics Community API, UTC end-of-day)"
LICENSE = "Coin Metrics CC BY-NC 4.0; non-commercial use and attribution required"
SERIES = (SOURCE, "USD", CONVENTION)
MAX_BYTES = 8 * 1024 * 1024
FIRST_DAY = "2010-07-18"


def parse_csv(text: str, *, today: date | None = None) -> dict[str, Decimal]:
    """Reject partial, out-of-order, future, stale and invalid full-series data."""
    if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_BYTES:
        raise ValueError('Coin Metrics CSV too large or not UTF-8 text')
    today = today or datetime.now(timezone.utc).date()
    reader = csv.reader(StringIO(text, newline=''), strict=True)
    try:
        if next(reader, None) != ['time', 'PriceUSD']:
            raise ValueError('unexpected Coin Metrics header')
        rows = {}
        previous = None
        for row in reader:
            if len(row) != 2 or len(rows) >= 100_000:
                raise ValueError('invalid Coin Metrics row')
            day = _day(row[0])
            rate = _rate(row[1])
            if rate <= 0 or day >= today.isoformat():
                raise ValueError('nonpositive or unfinished UTC day')
            if previous is not None and date.fromisoformat(day) != date.fromisoformat(previous) + timedelta(days=1):
                raise ValueError('unordered, duplicate or missing UTC day')
            rows[day] = rate
            previous = day
    except csv.Error as exc:
        raise ValueError('malformed Coin Metrics CSV') from exc
    if previous is None or next(iter(rows)) != FIRST_DAY or date.fromisoformat(previous) < today - timedelta(days=3):
        raise ValueError('incomplete or stale Coin Metrics history')
    return rows


def _stored(conn: sqlite3.Connection) -> tuple[dict[str, Decimal], str | None]:
    # Read prices and their import time from the same SQLite snapshot.
    rates = {}
    imported_at = None
    try:
        for day, rate, imported_at in conn.execute(
                'SELECT day,rate,imported_at FROM history_daily_rates '
                'JOIN history_series USING (source,currency,convention) '
                'WHERE source=? AND currency=? AND convention=?', SERIES):
            rates[day] = _rate(rate)
    except sqlite3.OperationalError as exc:
        if 'no such table' not in str(exc):
            raise
    return rates, imported_at


def _digest(rows: dict[str, Decimal]) -> str:
    canonical = ''.join(f'{day},{rate}\n' for day, rate in sorted(rows.items()))
    return hashlib.sha256(canonical.encode('ascii')).hexdigest()


@dataclass(frozen=True)
class UpdatePreview:
    first_day: str
    last_day: str
    rows: int
    added: int
    changed: int
    removed: int
    unchanged: int
    digest: str  # binds the full proposed CSV AND the current base series
    last_imported_at: str | None
    revisions: tuple[tuple[str, Decimal, Decimal], ...]


def preview_update(conn: sqlite3.Connection, text: str, *, today: date | None = None) -> UpdatePreview:
    proposed = parse_csv(text, today=today)
    old, imported_at = _stored(conn)
    # A still-fresh but lagging publisher response must not erase known-good days.
    # This applies to previews and to apply_update's locked revalidation alike.
    if old and next(reversed(proposed)) < max(old):
        raise ValueError('Coin Metrics history ends before the stored last day')
    revisions = tuple((day, old[day], rate) for day, rate in proposed.items()
                      if day in old and old[day] != rate)
    return UpdatePreview(
        next(iter(proposed)), next(reversed(proposed)), len(proposed),
        len(proposed.keys() - old.keys()),
        len(revisions),
        len(old.keys() - proposed.keys()),
        sum(old[d] == value for d, value in proposed.items() if d in old),
        _digest(old) + ':' + _digest(proposed),
        imported_at,
        revisions,
    )


def apply_update(conn: sqlite3.Connection, text: str, expected_digest: str, *, today: date | None = None) -> bool:
    """Call after a user preview under BEGIN IMMEDIATE; savepoint protects outer work.

    Return False for unchanged content. Never alter other sources or manual rates.
    Revalidate under the write lock so a stale confirmation cannot overwrite a
    concurrently revised series. Caller commits only on success.
    """
    report = preview_update(conn, text, today=today)
    if report.digest != expected_digest:
        raise ValueError('series changed since preview')
    if report.added == report.changed == report.removed == 0:
        return False
    rows = parse_csv(text, today=today)
    conn.execute('SAVEPOINT coinmetrics_update')
    try:
        exists = conn.execute('SELECT 1 FROM sqlite_master WHERE type="table" AND name="history_series"').fetchone()
        if not exists or not conn.execute(
                'SELECT 1 FROM history_series WHERE source=? AND currency=? AND convention=?', SERIES).fetchone():
            converted = 'day,currency,rate\n' + ''.join(f'{d},USD,{v}\n' for d, v in rows.items())
            import_history(conn, converted, SOURCE, PROVENANCE, LICENSE, CONVENTION)
        else:
            conn.execute('DELETE FROM history_daily_rates WHERE source=? AND currency=? AND convention=?', SERIES)
            conn.executemany('INSERT INTO history_daily_rates VALUES (?,?,?,?,?)',
                             ((SOURCE, 'USD', CONVENTION, day, str(rate)) for day, rate in rows.items()))
            conn.execute('UPDATE history_series SET provenance=?,license_note=?, '
                         "imported_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),version=version+1 "
                         'WHERE source=? AND currency=? AND convention=?',
                         (PROVENANCE, LICENSE, *SERIES))
        conn.execute('RELEASE SAVEPOINT coinmetrics_update')
    except Exception:
        conn.execute('ROLLBACK TO SAVEPOINT coinmetrics_update')
        conn.execute('RELEASE SAVEPOINT coinmetrics_update')
        raise
    return True

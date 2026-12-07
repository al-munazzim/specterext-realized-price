"""Private, per-Specter-user/per-wallet display preference; never network consent."""

import os
import sqlite3
import stat


def _database(data_folder, create):
    directory = os.path.join(data_folder, "extensions", "realized_price", "display-consent")
    if create:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    if not os.path.exists(directory):
        return None
    info = os.stat(directory, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("private display directory required")
    path = os.path.join(directory, "consent.sqlite3")
    if not create and not os.path.lexists(path):
        return None
    flags = (os.O_RDWR if create else os.O_RDONLY) | getattr(os, "O_NOFOLLOW", 0)
    if create:
        flags |= os.O_CREAT
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError("private display file required")
    finally:
        os.close(fd)
    return path


def display_enabled(data_folder, user_id, wallet_alias):
    path = _database(data_folder, False)
    if path is None:
        return False
    # SQLite's URI read-only mode must never create a database on a GET.
    with sqlite3.connect("file:" + path + "?mode=ro", uri=True) as conn:
        try:
            row = conn.execute(
                "SELECT enabled FROM display_consent WHERE user_id=? AND wallet_alias=?",
                (str(user_id), wallet_alias),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return False
    return bool(row and row[0])


def set_display_enabled(data_folder, user_id, wallet_alias, enabled):
    path = _database(data_folder, True)
    assert path is not None
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS display_consent ("
                     "user_id TEXT NOT NULL, wallet_alias TEXT NOT NULL, "
                     "enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)), "
                     "PRIMARY KEY (user_id, wallet_alias))")
        conn.execute("INSERT INTO display_consent (user_id, wallet_alias, enabled) VALUES (?, ?, ?) "
                     "ON CONFLICT(user_id, wallet_alias) DO UPDATE SET enabled=excluded.enabled",
                     (str(user_id), wallet_alias, int(enabled)))


def selected_series(data_folder, user_id, wallet_alias):
    """None means manual-only; selection is independent of display consent."""
    path = _database(data_folder, False)
    if path is None:
        return None
    with sqlite3.connect("file:" + path + "?mode=ro", uri=True) as conn:
        try:
            row = conn.execute(
                "SELECT source,currency,convention FROM selected_history "
                "WHERE user_id=? AND wallet_alias=?", (str(user_id), wallet_alias),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return None
    return tuple(row) if row else None


def set_selected_series(data_folder, user_id, wallet_alias, series):
    path = _database(data_folder, True)
    assert path is not None
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS selected_history ("
                     "user_id TEXT NOT NULL, wallet_alias TEXT NOT NULL, "
                     "source TEXT NOT NULL, currency TEXT NOT NULL, convention TEXT NOT NULL, "
                     "PRIMARY KEY(user_id,wallet_alias))")
        if series is None:
            conn.execute("DELETE FROM selected_history WHERE user_id=? AND wallet_alias=?",
                         (str(user_id), wallet_alias))
        else:
            conn.execute("INSERT INTO selected_history VALUES (?,?,?,?,?) "
                         "ON CONFLICT(user_id,wallet_alias) DO UPDATE SET "
                         "source=excluded.source,currency=excluded.currency,convention=excluded.convention",
                         (str(user_id), wallet_alias, *series))


def provider_enabled(data_folder, user_id, wallet_alias):
    """Independent, off-by-default Bitstamp egress permission."""
    path = _database(data_folder, False)
    if path is None:
        return False
    with sqlite3.connect("file:" + path + "?mode=ro", uri=True) as conn:
        try:
            row = conn.execute(
                "SELECT enabled FROM provider_consent WHERE user_id=? AND wallet_alias=?",
                (str(user_id), wallet_alias),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return False
    return bool(row and row[0])


def set_provider_enabled(data_folder, user_id, wallet_alias, enabled):
    path = _database(data_folder, True)
    assert path is not None
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS provider_consent ("
                     "user_id TEXT NOT NULL, wallet_alias TEXT NOT NULL, "
                     "enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)), "
                     "PRIMARY KEY(user_id, wallet_alias))")
        conn.execute("INSERT INTO provider_consent VALUES (?,?,?) "
                     "ON CONFLICT(user_id,wallet_alias) DO UPDATE SET enabled=excluded.enabled",
                     (str(user_id), wallet_alias, int(enabled)))

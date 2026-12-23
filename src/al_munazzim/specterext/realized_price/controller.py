"""Authenticated wallet tab and offline rate import/series selection."""

import os
import hashlib
import json
import secrets
import sqlite3
import stat
from contextlib import closing
from decimal import Decimal
from datetime import datetime, timezone
from urllib.parse import quote

from flask import current_app, render_template, request
from flask_login import current_user, login_required
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from cryptoadvance.specter.services import callbacks

from .manual_store import import_manual_csv, parse_manual_csv, correct_manual_rate, _day, _rate
from .display_consent import display_enabled, set_display_enabled, selected_series, set_selected_series
from .history_import import CONVENTION, preview_history, import_history, list_series, effective_rates
from .rate_policy import utc_day
from .wallet_snapshot import snapshot
from .service import RealizedPriceExtension
from .account_rates import account_rate_db
from .manual_store import load_manual_rates
from .coinmetrics_series import URL as COINMETRICS_URL, LICENSE as COINMETRICS_LICENSE, SERIES as COINMETRICS_SERIES, preview_update, apply_update
from .coinmetrics_download import download as download_coinmetrics
import requests

realized_price_endpoint = RealizedPriceExtension.blueprint


@realized_price_endpoint.route("/", methods=["GET"])
@login_required
def index():
    return render_template("realized_price/index.jinja")


def _existing_rate_db(data_folder):
    """Only use an already existing, private local store for correction."""
    directory = os.path.join(data_folder, "extensions", RealizedPriceExtension.id, "manual-rates")
    db = os.path.join(directory, "rates.sqlite3")
    for path, kind in ((directory, stat.S_ISDIR), (db, stat.S_ISREG)):
        info = os.stat(path, follow_symlinks=False)
        if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError("private rate store required")
    return db


def _private_rate_db(data_folder):
    directory = os.path.join(data_folder, "extensions", RealizedPriceExtension.id, "manual-rates")
    os.makedirs(directory, mode=0o700, exist_ok=True)
    info = os.stat(directory, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("private rate directory required")
    db = os.path.join(directory, "rates.sqlite3")
    fd = os.open(db, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError("private rate file required")
    finally:
        os.close(fd)
    return db


def _account_db(data_folder, user_id, create=False):
    return account_rate_db(data_folder, RealizedPriceExtension.id, user_id, create=create)


@realized_price_endpoint.route("/wallet/<wallet_alias>/realized-price", methods=["GET", "POST"])
@login_required
def wallet_view(wallet_alias):
    # Check only aliases belonging to this user before accessing storage.
    manager = current_user.wallet_manager
    if not any(w and w.alias == wallet_alias for w in manager.wallets.values()):
        return "", 404
    wallet = manager.get_by_alias(wallet_alias)
    message, status, preview, history_preview, coinmetrics_preview = None, 200, None, None, None
    user_id = str(current_user.id)
    data_folder = current_app.specter.data_folder
    available_series = []
    try:
        db = _existing_rate_db(data_folder)
        with sqlite3.connect("file:" + quote(db) + "?mode=ro", uri=True) as conn:
            available_series = [tuple(s) for s in list_series(conn) if s[1] == "USD" and s[2] == CONVENTION]
    except FileNotFoundError:
        pass
    except (OSError, sqlite3.Error):
        message, status = "Local history unavailable.", 500
    if request.method == "POST" and request.form.get("action") in ("preview_coinmetrics", "confirm_coinmetrics"):
        action = request.form["action"]
        if request.content_length is None or request.content_length > 9 * 1024 * 1024:
            message, status = "Coin Metrics request too large.", 413
        else:
            try:
                signer = URLSafeTimedSerializer(current_app.secret_key, salt="realized-coinmetrics-v1")
                if action == "preview_coinmetrics":
                    # The only download entrypoint; GET, display and wallet changes stay offline.
                    text = download_coinmetrics(current_app.specter)
                else:
                    # Browsers serialize textarea line breaks as CRLF on form POST.
                    # The preview token hashes the downloaded LF text, so restore
                    # that representation before validating the signed digest.
                    text = request.form["coinmetrics_csv"].replace("\r\n", "\n")
                payload = None
                if action == "confirm_coinmetrics":
                    payload = signer.loads(request.form["coinmetrics_token"], max_age=600)
                    if not isinstance(payload, list) or len(payload) != 5 or payload[:2] != [user_id, wallet_alias] or payload[3] != hashlib.sha256(text.encode("utf-8")).hexdigest():
                        raise ValueError("changed preview")
                    db = _private_rate_db(data_folder)
                else:
                    try:
                        db = _existing_rate_db(data_folder)
                    except FileNotFoundError:
                        db = ":memory:"
                with closing(sqlite3.connect(db)) as conn, conn:
                    if action == "preview_coinmetrics":
                        report = preview_update(conn, text)
                        token = signer.dumps([user_id, wallet_alias, report.digest,
                                              hashlib.sha256(text.encode("utf-8")).hexdigest(), secrets.token_urlsafe(24)])
                        coinmetrics_preview = {"report": report, "csv": text, "token": token}
                        message = "Review the entire Coin Metrics series before confirming. Nothing imported yet."
                    else:
                        assert payload is not None
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute("CREATE TABLE IF NOT EXISTS coinmetrics_confirmations (nonce TEXT PRIMARY KEY)")
                        conn.execute("INSERT INTO coinmetrics_confirmations VALUES (?)", (payload[4],))
                        changed = apply_update(conn, text, payload[2])
                        message = "Coin Metrics base series updated; manual corrections unchanged." if changed else "Coin Metrics series unchanged; no update needed."
            except (BadSignature, SignatureExpired, KeyError, ValueError, UnicodeError, TypeError, sqlite3.IntegrityError):
                message, status = "Invalid or stale Coin Metrics preview; existing rates unchanged.", 409
            except (OSError, sqlite3.Error, requests.RequestException):
                message, status = "Coin Metrics download or local update unavailable; existing rates unchanged.", 503
    elif request.method == "POST" and request.form.get("action") in ("preview_history", "confirm_history"):
        if request.content_length is None or request.content_length > 9 * 1024 * 1024:
            message, status = "History request too large (maximum 8 MiB CSV).", 413
        else:
            try:
                text = request.form["history_csv"]
                source = request.form["history_source"].strip()
                provenance = request.form["history_provenance"].strip()
                license_note = request.form["history_license"].strip()
                convention = request.form["history_convention"]
                report = preview_history(text, source, provenance, license_note, convention)
                signer = URLSafeTimedSerializer(current_app.secret_key, salt="realized-history-v1")
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                if request.form["action"] == "preview_history":
                    token = signer.dumps([user_id, wallet_alias, source, provenance, license_note,
                                          convention, digest, secrets.token_urlsafe(24)])
                    history_preview = {"report": report, "csv": text, "source": source,
                                       "provenance": provenance, "license": license_note,
                                       "convention": convention, "token": token}
                    message = "Review the entire series before confirming. Nothing imported yet."
                else:
                    payload = signer.loads(request.form["history_token"], max_age=600)
                    if not isinstance(payload, list) or len(payload) != 8 or payload[:7] != [
                            user_id, wallet_alias, source, provenance, license_note, convention, digest]:
                        raise ValueError("stale or changed history preview")
                    db = _private_rate_db(data_folder)
                    with sqlite3.connect(db) as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute("CREATE TABLE IF NOT EXISTS history_confirmations (nonce TEXT PRIMARY KEY)")
                        conn.execute("INSERT INTO history_confirmations(nonce) VALUES (?)", (payload[7],))
                        import_history(conn, text, source, provenance, license_note, convention)
                    message = f"Imported {report.rows} historical days as a separate offline series. Display unchanged."
            except (BadSignature, SignatureExpired, KeyError, ValueError, UnicodeError, TypeError, sqlite3.IntegrityError):
                message, status = "Invalid, changed or previously imported history; no series imported. Preview again.", 409
            except (OSError, sqlite3.Error):
                message, status = "Local history import unavailable.", 500
    elif request.method == "POST" and request.form.get("action") == "display":
        value = request.form.get("enabled")
        if value not in ("on", "off"):
            message, status = "Invalid display preference.", 400
        else:
            try:
                set_display_enabled(data_folder, user_id, wallet_alias, value == "on")
                message = "Display preference saved. Offline rates only."
            except (OSError, sqlite3.Error):
                message, status = "Display preference unavailable.", 500
    elif request.method == "POST" and request.form.get("action") == "select_series":
        choice = request.form.get("series", "")
        try:
            if choice == "manual":
                chosen = None
            elif len(choice) <= 3200 and isinstance(json.loads(choice), list):
                chosen = tuple(json.loads(choice))
                if chosen not in available_series:
                    raise ValueError("unknown series")
            else:
                raise ValueError("unknown series")
            set_selected_series(data_folder, user_id, wallet_alias, chosen)
            message = "Valuation series selected; display unchanged. No request made."
        except (ValueError, TypeError):
            message, status = "Invalid or unavailable series.", 409
        except (OSError, sqlite3.Error):
            message, status = "Local series selection unavailable.", 500
    elif request.method == "POST" and request.form.get("action") in ("preview_correction", "confirm_correction"):
        if request.content_length is None or request.content_length > 4096:
            message, status = "Correction request too large.", 413
        else:
            try:
                db = _account_db(data_folder, user_id)
                signer = URLSafeTimedSerializer(current_app.secret_key, salt="realized-manual-correction-v1")
                if request.form["action"] == "preview_correction":
                    day = _day(request.form["day"])
                    proposed = str(_rate(request.form["rate"]))
                    note = request.form.get("note", "")
                    if len(note) > 500:
                        raise ValueError("note too long")
                    with sqlite3.connect("file:" + quote(db) + "?mode=ro", uri=True) as conn:
                        row = conn.execute(
                            "SELECT rate FROM manual_daily_rates WHERE source='manual' AND currency='USD' AND day=?",
                            (day,),
                        ).fetchone()
                    if row is None:
                        raise ValueError("existing rate required")
                    old = str(_rate(row[0]))
                    if Decimal(old) == Decimal(proposed):
                        raise ValueError("unchanged rate")
                    payload = [user_id, wallet_alias, "USD", day, old, proposed, note,
                               secrets.token_urlsafe(24)]
                    preview = {"day": day, "old": old, "new": proposed, "note": note,
                               "token": signer.dumps(payload)}
                    message = "Review the old and proposed rates before confirming. Nothing changed yet."
                else:
                    payload = signer.loads(request.form["correction_token"], max_age=600)
                    if not isinstance(payload, list) or len(payload) != 8 or payload[:2] != [user_id, wallet_alias] or payload[2] != "USD":
                        raise ValueError("invalid correction confirmation")
                    _, _, currency, day, old, proposed, note, nonce = payload
                    with sqlite3.connect(db) as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        correct_manual_rate(conn, currency, day, old, proposed, user_id, note, nonce=nonce)
                    message = "Manual rate corrected and audit entry saved."
            except (BadSignature, SignatureExpired, KeyError, ValueError, TypeError):
                message, status = "Correction unavailable or stale; preview again. No rate changed.", 409
            except FileNotFoundError:
                message, status = "No manual rate for this account; import one before correcting.", 409
            except (OSError, sqlite3.Error):
                message, status = "Local rate correction unavailable.", 500
    elif request.method == "POST" and request.form.get("action", "import") == "import":
        # Specter's Flask-WTF CSRFProtect checks POST before this handler.
        if request.content_length is None or request.content_length > 1024 * 1024:
            message, status = "CSV too large (maximum 1 MiB).", 413
        else:
            try:
                text = request.form["rates_csv"]
                if not text.strip():
                    raise ValueError("empty CSV")
                # Store rates without wallet identifiers. Restrict both directory
                # and SQLite file; do not follow a symlink or reuse a public file.
                db = _account_db(data_folder, user_id, create=True)
                # The CSV library supports explicit replacements, but this form
                # has no preview/confirmation. Refuse changes to existing days.
                rates = parse_manual_csv(text)
                with sqlite3.connect(db) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                    "AND name='manual_daily_rates'").fetchone():
                        for (source, currency, day), rate in rates.items():
                            existing = conn.execute(
                                "SELECT rate FROM manual_daily_rates "
                                "WHERE source=? AND currency=? AND day=?",
                                (source, currency, day),
                            ).fetchone()
                            if existing and Decimal(existing[0]) != rate:
                                raise ValueError("manual rate replacement requires confirmation")
                    count = import_manual_csv(conn, text)
                message = f"Imported {count} local daily rates. Display setting unchanged."
            except ValueError as exc:
                if str(exc) == "manual rate replacement requires confirmation":
                    message, status = "Existing rate differs; no rates imported. Use the separate correction preview and confirmation form.", 409
                else:
                    message, status = "Invalid CSV; no rates imported.", 400
            except (KeyError, UnicodeError):
                message, status = "Invalid CSV; no rates imported.", 400
            except (OSError, sqlite3.Error):
                message, status = "Local rate import unavailable.", 500
    elif request.method == "POST":
        message, status = "Invalid action.", 400
    try:
        enabled = display_enabled(data_folder, user_id, wallet_alias)
        selected = selected_series(data_folder, user_id, wallet_alias)
    except (OSError, sqlite3.Error, ValueError):
        enabled = False
        selected = None
        message, status = "Display preference unavailable.", 500
    result, details = None, []
    if enabled and status == 200:
        try:
            # Do not create a price database on page view. Open an existing private
            # store read-only, without allowing a symlink or permissive files.
            outputs = list(wallet.full_utxo)  # all outputs, including locked; never a paginated table
            base_rates, account_rates = {}, {}
            days = [utc_day(o["blocktime"]) for o in outputs
                    if o.get("confirmations", 0) > 0 and type(o.get("blocktime")) is int
                    and o["blocktime"] >= 0]
            try:
                db = _existing_rate_db(data_folder)
            except FileNotFoundError:
                if selected is not None:
                    raise ValueError("selected history missing")
            else:
                with sqlite3.connect("file:" + quote(db) + "?mode=ro", uri=True) as conn:
                    base_rates = effective_rates(conn, selected, days, "USD", include_manual=False)
            try:
                manual_db = _account_db(data_folder, user_id)
            except FileNotFoundError:
                pass
            else:
                with sqlite3.connect("file:" + quote(manual_db) + "?mode=ro", uri=True) as conn:
                    try:
                        account_rates = load_manual_rates(conn, "USD", days)
                    except sqlite3.OperationalError as exc:
                        if "no such table" not in str(exc):
                            raise
            source = None
            if selected is not None:
                source = "Coin Metrics" if selected == COINMETRICS_SERIES else f"Imported: {selected[0]}"
            result, details = snapshot(wallet_alias, outputs, account_rates, enabled=True,
                                       base_rates=base_rates, base_source=source,
                                       network=current_app.specter.chain or "mainnet", currency="USD")
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            message, status = "Local wallet valuation unavailable; no values shown.", 500
            result, details = None, []
    # A missing block timestamp cannot be repaired by downloading more rates.
    # Inspect only locally resolved UTC days; displaying a hint never fetches.
    today_utc = datetime.now(timezone.utc).date().isoformat()
    missing_days = {row["day"] for row in details
                    if row["status"] == "rate unavailable" and row["day"] is not None}
    return render_template(
        "realized_price/wallet.jinja",
        wallet=wallet,
        wallet_alias=wallet_alias,
        import_message=message,
        message_status=status,
        correction_preview=preview,
        history_preview=history_preview,
        coinmetrics_preview=coinmetrics_preview,
        coinmetrics_url=COINMETRICS_URL,
        coinmetrics_license=COINMETRICS_LICENSE,
        history_convention=CONVENTION,
        available_series=available_series,
        selected_series=selected,
        coinmetrics_selected=(selected == COINMETRICS_SERIES),
        missing_closed_days=any(day < today_utc for day in missing_days),
        missing_today=(today_utc in missing_days),
        valuation_label=("Manual UTC-day USD" if selected is None else
                         f"{selected[0]} — {selected[1]} — {selected[2]} + account manual UTC-day overrides"),
        display_enabled=enabled,
        result=result,
        details=details,
        ext_wallettabs=current_app.specter.service_manager.execute_ext_callbacks(
            callbacks.add_wallettabs
        ),
    ), status

"""Authenticated wallet tab and offline rate import/series selection."""

import os
import hashlib
import json
import secrets
import sqlite3
import stat
from contextlib import closing
from decimal import Decimal
from urllib.parse import quote

from flask import current_app, render_template, request
from flask_login import current_user, login_required
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from cryptoadvance.specter.services import callbacks

from .manual_store import import_manual_csv, parse_manual_csv, correct_manual_rate, _day, _rate
from .display_consent import display_enabled, set_display_enabled, selected_series, set_selected_series
from .display_consent import provider_enabled, set_provider_enabled
from .bitstamp_series import _date as provider_day, missing_days, load_candles
from .bitstamp_series import CONVENTION as BITSTAMP_CONVENTION
from .bitstamp_series import CURRENCY as BITSTAMP_CURRENCY
from .bitstamp_transport import fetch_missing
from datetime import datetime, timezone
from .history_import import CONVENTION, preview_history, import_history, list_series, effective_rates
from .rate_policy import utc_day, MANUAL_SOURCE
from .wallet_snapshot import snapshot
from .service import RealizedPriceExtension
from .account_rates import account_rate_db
from .manual_store import load_manual_rates
from .bitstamp_corrections import overrides as bitstamp_overrides, correction as correct_bitstamp, _positive as positive_bitstamp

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
    message, status, preview, history_preview = None, 200, None, None
    bitstamp_preview = None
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
    if request.method == "POST" and request.form.get("action") in ("preview_history", "confirm_history"):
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
                    message = f"Imported {report.rows} historical days as a separate offline series. Display and network consent unchanged."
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
    elif request.method == "POST" and request.form.get("action") == "provider_consent":
        value = request.form.get("enabled")
        if value not in ("on", "off"):
            message, status = "Invalid provider permission.", 400
        else:
            try:
                set_provider_enabled(data_folder, user_id, wallet_alias, value == "on")
                message = "Bitstamp network permission saved; no request made."
            except (OSError, sqlite3.Error):
                message, status = "Provider permission unavailable.", 500
    elif request.method == "POST" and request.form.get("action") == "refresh_bitstamp":
        # Wallet alias is authorization scope only; bounds come solely from this
        # explicit calendar form, never the wallet or imported UTC-close series.
        try:
            if request.content_length is None or request.content_length > 4096:
                raise ValueError("request too large")
            if not provider_enabled(data_folder, user_id, wallet_alias):
                raise PermissionError("provider permission missing")
            first, last = request.form["first_day"], request.form["last_day"]
            if ((provider_day(last) - provider_day(first)).days not in range(1001)
                    or provider_day(last) >= datetime.now(timezone.utc).date()):
                raise ValueError("invalid or incomplete day span")
            db = _private_rate_db(data_folder)
            with sqlite3.connect(db) as conn:
                gaps = missing_days(conn, first, last)
                if gaps:
                    specter = current_app.specter
                    tor_required = bool(specter.only_tor)
                    session = specter.requests_session(force_tor=tor_required)
                    try:
                        remaining = fetch_missing(conn, first, last, network_consent=True,
                                                  session=session, tor_required=tor_required)
                    finally:
                        session.close()
                else:
                    remaining = ()
            message = (f"Bitstamp refresh complete for {first}–{last}: "
                       f"{len(gaps) - len(remaining)} days added; {len(remaining)} still unavailable. "
                       "Provider series stays separate; refresh does not change valuation selection.")
        except (ValueError, KeyError, PermissionError):
            message, status = "Invalid span or provider permission missing; no request made.", 400
        except Exception:
            # Do not expose HTTP exceptions, URLs or proxy credentials to the view.
            message, status = "Provider unavailable; no new candles committed.", 503
    elif request.method == "POST" and request.form.get("action") == "select_series":
        choice = request.form.get("series", "")
        try:
            if choice == "manual":
                chosen = None
            elif choice == "bitstamp":
                if request.form.get("ack_bitstamp") != "yes":
                    raise ValueError("explicit Bitstamp acknowledgement required")
                chosen = "bitstamp"
            elif len(choice) <= 3200 and isinstance(json.loads(choice), list):
                chosen = tuple(json.loads(choice))
                if chosen not in available_series:
                    raise ValueError("unknown series")
            else:
                raise ValueError("unknown series")
            set_selected_series(data_folder, user_id, wallet_alias, chosen)
            message = "Valuation series selected; display and provider consent unchanged. No request made."
        except (ValueError, TypeError):
            message, status = "Invalid or unavailable series.", 409
        except (OSError, sqlite3.Error):
            message, status = "Local series selection unavailable.", 500
    elif request.method == "POST" and request.form.get("action") in ("preview_bitstamp", "confirm_bitstamp"):
        if request.content_length is None or request.content_length > 16384:
            message, status = "Bitstamp correction request too large.", 413
        else:
            try:
                signer = URLSafeTimedSerializer(current_app.secret_key, salt="realized-bitstamp-correction-v1")
                if request.form["action"] == "preview_bitstamp":
                    day = provider_day(request.form["day"]).isoformat()
                    if provider_day(day) >= datetime.now(timezone.utc).date():
                        raise ValueError("incomplete Bitstamp day")
                    try:
                        proposed = str(positive_bitstamp(request.form["rate"]))
                    except ValueError:
                        message, status = "A positive USD/BTC rate required.", 400
                        raise ValueError("invalid rate")
                    note = request.form.get("note", "")
                    if len(note) > 500:
                        raise ValueError("note too long")
                    try:
                        db = _existing_rate_db(data_folder)
                    except FileNotFoundError:
                        base = None
                    else:
                        with closing(sqlite3.connect("file:" + quote(db) + "?mode=ro", uri=True)) as conn:
                            base = load_candles(conn, [day]).get((MANUAL_SOURCE, BITSTAMP_CURRENCY, day))
                    try:
                        account_db = _account_db(data_folder, user_id)
                    except FileNotFoundError:
                        prior = None
                    else:
                        with closing(sqlite3.connect("file:" + quote(account_db) + "?mode=ro", uri=True)) as conn:
                            prior = bitstamp_overrides(conn, [day]).get((MANUAL_SOURCE, BITSTAMP_CURRENCY, day))
                    old = prior if prior is not None else base
                    if old == Decimal(proposed):
                        raise ValueError("unchanged rate")
                    payload = [user_id, wallet_alias, day, str(old) if old is not None else None,
                               proposed, str(base) if base is not None else None, note,
                               secrets.token_urlsafe(24)]
                    bitstamp_preview = {"day": day, "old": old, "new": proposed,
                                        "base": base, "note": note, "token": signer.dumps(payload)}
                    message = "Review the Bitstamp-only change; nothing saved yet."
                else:
                    payload = signer.loads(request.form["bitstamp_token"], max_age=600)
                    if (not isinstance(payload, list) or len(payload) != 8
                            or payload[:2] != [user_id, wallet_alias]):
                        raise ValueError("invalid confirmation")
                    _, _, day, old, proposed, base, note, nonce = payload
                    day = provider_day(day).isoformat()
                    if provider_day(day) >= datetime.now(timezone.utc).date():
                        raise ValueError("incomplete Bitstamp day")
                    # A provider writer must not insert a candle between this check
                    # and the account commit. Create an empty private ledger when
                    # missing so the same SQLite write lock protects that case.
                    db = _private_rate_db(data_folder)
                    with closing(sqlite3.connect(db)) as provider_conn, provider_conn:
                        provider_conn.execute("BEGIN IMMEDIATE")
                        current_base = load_candles(provider_conn, [day]).get((MANUAL_SOURCE, BITSTAMP_CURRENCY, day))
                        if current_base != (Decimal(base) if base is not None else None):
                            raise ValueError("provider candle changed since preview")
                        account_db = _account_db(data_folder, user_id, create=True)
                        with closing(sqlite3.connect(account_db)) as conn, conn:
                            conn.execute("BEGIN IMMEDIATE")
                            correct_bitstamp(conn, day, old, proposed, base, user_id, note, nonce)
                    message = "Bitstamp-only offline correction saved with audit; no network request."
            except (BadSignature, SignatureExpired, KeyError, ValueError, TypeError, sqlite3.IntegrityError):
                if status != 400:
                    message, status = "Bitstamp correction unavailable or stale; preview again.", 409
            except (OSError, sqlite3.Error):
                message, status = "Local Bitstamp correction unavailable.", 500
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
        provider_consent = provider_enabled(data_folder, user_id, wallet_alias)
    except (OSError, sqlite3.Error, ValueError):
        enabled = False
        selected = None
        provider_consent = False
        message, status = "Display preference unavailable.", 500
    result, details = None, []
    if enabled and status == 200:
        try:
            # Do not create a price database on page view. Open an existing private
            # store read-only, without allowing a symlink or permissive files.
            outputs = list(wallet.full_utxo)  # all outputs, including locked; never a paginated table
            rates = {}
            days = [utc_day(o["blocktime"]) for o in outputs
                    if o.get("confirmations", 0) > 0 and type(o.get("blocktime")) is int
                    and o["blocktime"] >= 0]
            try:
                db = _existing_rate_db(data_folder)
            except FileNotFoundError:
                if selected is not None and selected != "bitstamp":
                    raise ValueError("selected history missing")
            else:
                with sqlite3.connect("file:" + quote(db) + "?mode=ro", uri=True) as conn:
                    rates = (load_candles(conn, days) if selected == "bitstamp" else
                             effective_rates(conn, selected, days, "USD", include_manual=False))
            if selected != "bitstamp":
                try:
                    manual_db = _account_db(data_folder, user_id)
                except FileNotFoundError:
                    pass
                else:
                    with sqlite3.connect("file:" + quote(manual_db) + "?mode=ro", uri=True) as conn:
                        try:
                            rates.update(load_manual_rates(conn, "USD", days))
                        except sqlite3.OperationalError as exc:
                            if "no such table" not in str(exc):
                                raise
            else:
                try:
                    account_db = _account_db(data_folder, user_id)
                except FileNotFoundError:
                    pass
                else:
                    with closing(sqlite3.connect("file:" + quote(account_db) + "?mode=ro", uri=True)) as conn:
                        rates.update(bitstamp_overrides(conn, days))
            result, details = snapshot(wallet_alias, outputs, rates, enabled=True,
                                       network=current_app.specter.chain or "mainnet", currency="USD")
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            message, status = "Local wallet valuation unavailable; no values shown.", 500
            result, details = None, []
    return render_template(
        "realized_price/wallet.jinja",
        wallet=wallet,
        wallet_alias=wallet_alias,
        import_message=message,
        message_status=status,
        correction_preview=preview,
        bitstamp_preview=bitstamp_preview,
        history_preview=history_preview,
        history_convention=CONVENTION,
        available_series=available_series,
        selected_series=selected,
        valuation_label=(BITSTAMP_CONVENTION + " (provisional UTC-start day; account Bitstamp-only overrides)" if selected == "bitstamp"
                         else ("Manual UTC-day USD" if selected is None else
                               f"{selected[0]} — {selected[1]} — {selected[2]} + account manual UTC-day overrides")),
        display_enabled=enabled,
        provider_enabled=provider_consent,
        result=result,
        details=details,
        ext_wallettabs=current_app.specter.service_manager.execute_ext_callbacks(
            callbacks.add_wallettabs
        ),
    ), status

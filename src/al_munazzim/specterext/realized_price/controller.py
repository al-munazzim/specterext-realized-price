"""Authenticated wallet shell and local, manual-only rate import."""

import os
import sqlite3
import stat
from decimal import Decimal

from flask import current_app, render_template, request
from flask_login import current_user, login_required
from cryptoadvance.specter.services import callbacks

from .manual_store import import_manual_csv, parse_manual_csv
from .display_consent import display_enabled, set_display_enabled
from .service import RealizedPriceExtension

realized_price_endpoint = RealizedPriceExtension.blueprint


@realized_price_endpoint.route("/", methods=["GET"])
@login_required
def index():
    return render_template("realized_price/index.jinja")


@realized_price_endpoint.route("/wallet/<wallet_alias>/realized-price", methods=["GET", "POST"])
@login_required
def wallet_view(wallet_alias):
    # Check only aliases belonging to this user before accessing storage.
    manager = current_user.wallet_manager
    if not any(w and w.alias == wallet_alias for w in manager.wallets.values()):
        return "", 404
    wallet = manager.get_by_alias(wallet_alias)
    message, status = None, 200
    user_id = str(current_user.id)
    data_folder = current_app.specter.data_folder
    if request.method == "POST" and request.form.get("action") == "display":
        value = request.form.get("enabled")
        if value not in ("on", "off"):
            message, status = "Invalid display preference.", 400
        else:
            try:
                set_display_enabled(data_folder, user_id, wallet_alias, value == "on")
                message = "Display preference saved. Historical values are not available yet."
            except (OSError, sqlite3.Error):
                message, status = "Display preference unavailable.", 500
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
                root = os.path.join(current_app.specter.data_folder, "extensions", RealizedPriceExtension.id)
                directory = os.path.join(root, "manual-rates")
                os.makedirs(directory, mode=0o700, exist_ok=True)
                info = os.stat(directory, follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise OSError("private rate directory required")
                db = os.path.join(directory, "rates.sqlite3")
                flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(db, flags, 0o600)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                        raise OSError("private rate file required")
                finally:
                    os.close(fd)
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
                message = f"Imported {count} local daily rates. Display remains disabled."
            except ValueError as exc:
                if str(exc) == "manual rate replacement requires confirmation":
                    message, status = "Existing rate differs; no rates imported. Replacement requires a future confirmation flow.", 409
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
    except (OSError, sqlite3.Error):
        enabled = False
        message, status = "Display preference unavailable.", 500
    return render_template(
        "realized_price/wallet.jinja",
        wallet=wallet,
        wallet_alias=wallet_alias,
        import_message=message,
        display_enabled=enabled,
        ext_wallettabs=current_app.specter.service_manager.execute_ext_callbacks(
            callbacks.add_wallettabs
        ),
    ), status

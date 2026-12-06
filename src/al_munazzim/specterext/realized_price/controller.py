"""Authenticated wallet shell and local, manual-only rate import."""

import os
import sqlite3
import stat

from flask import current_app, render_template, request
from flask_login import current_user, login_required
from cryptoadvance.specter.services import callbacks

from .manual_store import import_manual_csv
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
    if request.method == "POST":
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
                with sqlite3.connect(db) as conn:
                    count = import_manual_csv(conn, text)
                message = f"Imported {count} local daily rates. Display remains disabled."
            except (KeyError, ValueError, UnicodeError):
                message, status = "Invalid CSV; no rates imported.", 400
            except (OSError, sqlite3.Error):
                message, status = "Local rate import unavailable.", 500
    return render_template(
        "realized_price/wallet.jinja",
        wallet=wallet,
        wallet_alias=wallet_alias,
        import_message=message,
        ext_wallettabs=current_app.specter.service_manager.execute_ext_callbacks(
            callbacks.add_wallettabs
        ),
    ), status

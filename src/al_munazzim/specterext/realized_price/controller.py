"""Read-only, authenticated extension routes; no wallet or price data is fetched."""

from flask import current_app, render_template
from flask_login import current_user, login_required

from cryptoadvance.specter.services import callbacks

from .service import RealizedPriceExtension

realized_price_endpoint = RealizedPriceExtension.blueprint


@realized_price_endpoint.route("/", methods=["GET"])
@login_required
def index():
    return render_template("realized_price/index.jinja")


@realized_price_endpoint.route("/wallet/<wallet_alias>/realized-price", methods=["GET"])
@login_required
def wallet_view(wallet_alias):
    # Resolve against this user's wallet manager, never the global Specter manager.
    wallet = current_user.wallet_manager.get_by_alias(wallet_alias)
    return render_template(
        "realized_price/wallet.jinja",
        wallet=wallet,
        wallet_alias=wallet_alias,
        ext_wallettabs=current_app.specter.service_manager.execute_ext_callbacks(
            callbacks.add_wallettabs
        ),
    )

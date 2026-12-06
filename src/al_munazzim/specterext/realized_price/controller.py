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
    # Resolve only aliases owned by this user. Specter's get_by_alias raises
    # SpecterError for an unknown alias; its global handler redirects and can
    # reveal details, so return a uniform 404 before invoking it.
    manager = current_user.wallet_manager
    # Specter's global NotFound handler returns HTTP 200 for JSON Accept;
    # respond directly so absent/foreign aliases consistently yield 404.
    if not any(w and w.alias == wallet_alias for w in manager.wallets.values()):
        return "", 404
    wallet = manager.get_by_alias(wallet_alias)
    return render_template(
        "realized_price/wallet.jinja",
        wallet=wallet,
        wallet_alias=wallet_alias,
        ext_wallettabs=current_app.specter.service_manager.execute_ext_callbacks(
            callbacks.add_wallettabs
        ),
    )

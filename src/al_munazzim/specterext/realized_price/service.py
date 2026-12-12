"""Specter extension registration. No price lookup or background jobs are installed."""

from cryptoadvance.specter.services.service import Extension, devstatus_alpha


class RealizedPriceExtension(Extension):
    id = "realized_price"
    name = "Realized Price (preview)"
    desc = "Wallet tab: UTXO value at confirmation-day USD rates (local CSV or manual)."
    has_blueprint = True
    blueprint_module = "al_munazzim.specterext.realized_price.controller"
    isolated_client = False
    devstatus = devstatus_alpha
    # Specter's plugin chooser (/services/choose) sorts by this; required.
    sort_priority = 2
    icon = "realized_price/img/logo.svg"  # also required by /services/choose

    def callback_add_wallettabs(self):
        return [{"title": "Realized Price", "endpoint": "wallet_view"}]

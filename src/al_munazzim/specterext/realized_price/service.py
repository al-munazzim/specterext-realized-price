"""Specter extension registration. No price lookup or background jobs are installed."""

from cryptoadvance.specter.services.service import Extension, devstatus_alpha


class RealizedPriceExtension(Extension):
    id = "realized_price"
    name = "Realized Price (preview)"
    desc = "Wallet-tab shell; historical price lookups are not available yet."
    has_blueprint = True
    blueprint_module = "al_munazzim.specterext.realized_price.controller"
    isolated_client = False
    devstatus = devstatus_alpha

    def callback_add_wallettabs(self):
        return [{"title": "Realized Price", "endpoint": "wallet_view"}]

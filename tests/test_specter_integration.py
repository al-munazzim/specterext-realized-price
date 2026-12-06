"""Run against installed Specter v2.4.0 with SPECTER_REAL_INTEGRATION=1.

Uses an isolated Specter data directory and an in-memory wallet stub; no Bitcoin
node or regtest UI is involved. Never use an existing wallet data directory.
"""

import os
import tempfile
import unittest
from types import SimpleNamespace


@unittest.skipUnless(os.environ.get("SPECTER_REAL_INTEGRATION") == "1", "requires installed Specter v2.4.0")
class SpecterIntegrationTests(unittest.TestCase):
    def test_discovery_auth_and_wallet_tab(self):
        from cryptoadvance.specter.config import DevelopmentConfig
        from cryptoadvance.specter.server import create_app, init_app

        with tempfile.TemporaryDirectory(prefix="realized-specter-") as data:
            class Config(DevelopmentConfig):
                SPECTER_DATA_FOLDER = data
                SERVICES_LOAD_FROM_CWD = False
                EXTENSION_LIST = ["al_munazzim.specterext.realized_price.service"]
                SERVICES_DEVSTATUS_THRESHOLD = "alpha"
                ENABLE_SCHEDULER = False
                SESSION_PROTECTION = None
                LOGIN_DISABLED = True

            # Specter's extension loader resolves the config by importable module name.
            globals()["Config"] = Config
            app = create_app(Config)
            with app.app_context():
                init_app(app)
            self.assertIn("realized_price", app.specter.service_manager.services)
            rule = app.url_map._rules_by_endpoint["realized_price_endpoint.wallet_view"][0]
            self.assertEqual(rule.rule, "/svc/realized_price/wallet/<wallet_alias>/realized-price")
            with app.test_client() as client:
                url = "/svc/realized_price/wallet/demo/realized-price"
                app.config["LOGIN_DISABLED"] = False
                response = client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/auth/login", response.location)
                app.config["LOGIN_DISABLED"] = True  # Specter's test-mode admin login
                for headers in ({}, {"Accept": "application/json"}):
                    for alias in ("demo", "foreign"):
                        self.assertEqual(
                            client.get(f"/svc/realized_price/wallet/{alias}/realized-price", headers=headers).status_code,
                            404,
                        )
                admin = app.specter.user_manager.get_user("admin")
                admin.wallet_manager.wallets["demo"] = SimpleNamespace(alias="demo", name="Demo")
                response = client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"Historical exchange rates", response.data)
                self.assertIn(b'type="checkbox" disabled', response.data)
                self.assertEqual(client.get("/svc/realized_price/wallet/foreign/realized-price").status_code, 404)


if __name__ == "__main__":
    unittest.main()

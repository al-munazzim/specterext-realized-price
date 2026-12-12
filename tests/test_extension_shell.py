"""Shell regression tests without installing Specter or making price requests."""

import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "src/al_munazzim/specterext/realized_price"


class ExtensionShellTests(unittest.TestCase):
    def test_registration_and_wallet_tab(self):
        tree = ast.parse((PKG / "service.py").read_text())
        extension = next(n for n in tree.body if isinstance(n, ast.ClassDef))
        self.assertEqual(extension.name, "RealizedPriceExtension")
        self.assertEqual(extension.bases[0].id, "Extension")
        attrs = {n.targets[0].id: n.value for n in extension.body
                 if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
        self.assertEqual(attrs["id"].value, "realized_price")
        self.assertFalse(attrs["isolated_client"].value)
        self.assertEqual(attrs["blueprint_module"].value,
                         "al_munazzim.specterext.realized_price.controller")
        callback = next(n for n in extension.body if isinstance(n, ast.FunctionDef)
                        and n.name == "callback_add_wallettabs")
        self.assertIn("wallet_view", ast.unparse(callback))

    def test_routes_are_authenticated(self):
        tree = ast.parse((PKG / "controller.py").read_text())
        routes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith('_')]
        self.assertEqual({n.name for n in routes}, {"index", "wallet_view"})
        for route in routes:
            self.assertIn("login_required", [ast.unparse(d) for d in route.decorator_list])
        self.assertIn("methods=['GET', 'POST']", ast.unparse(routes[1]))
        wallet = next(n for n in routes if n.name == "wallet_view")
        self.assertIn("current_user.wallet_manager", ast.unparse(wallet))
        self.assertIn("manager.get_by_alias(wallet_alias)", ast.unparse(wallet))
        self.assertIn("manager.wallets.values()", ast.unparse(wallet))
        self.assertIn("return ('', 404)", ast.unparse(wallet))
        self.assertNotIn("app.specter.wallet_manager.get_by_alias", ast.unparse(wallet))

    def test_display_is_disabled_by_default(self):
        html = (PKG / "templates/realized_price/wallet.jinja").read_text()
        self.assertIn("'off' if display_enabled else 'on'", html)
        self.assertIn('name="action" value="display"', html)
        self.assertNotIn('fetch(', html)
        self.assertNotIn('http', html)

    def test_only_local_import_and_manual_actions_are_exposed(self):
        html = (PKG / "templates/realized_price/wallet.jinja").read_text()
        controller = (PKG / "controller.py").read_text()
        for action in ("import", "preview_history", "confirm_history", "select_series",
                       "preview_correction", "confirm_correction"):
            self.assertIn(f'value="{action}"', html)
            self.assertIn(f'"{action}"', controller)
        for action in ("provider_consent", "refresh_bitstamp", "preview_bitstamp", "confirm_bitstamp"):
            self.assertNotIn(f'value="{action}"', html)
            self.assertNotIn(f'"{action}"', controller)
        self.assertNotIn('value="bitstamp"', html)
        self.assertNotIn('fetch_missing', controller)

    def test_obsolete_bitstamp_modules_are_not_shipped(self):
        for name in ("bitstamp_transport.py", "bitstamp_series.py", "bitstamp_corrections.py"):
            self.assertFalse((PKG / name).exists())
        for name in ("controller.py", "display_consent.py", "templates/realized_price/wallet.jinja"):
            self.assertNotIn("bitstamp", (PKG / name).read_text().lower())


if __name__ == "__main__":
    unittest.main()

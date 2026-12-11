"""Run against installed Specter v2.4.0 with SPECTER_REAL_INTEGRATION=1.

Uses an isolated Specter data directory and an in-memory wallet stub; no Bitcoin
node or regtest UI is involved. Never use an existing wallet data directory.
"""

import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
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
                # Plugin chooser needs sort_priority and icon on every extension.
                self.assertEqual(client.get("/services/choose").status_code, 200)
                for headers in ({}, {"Accept": "application/json"}):
                    for alias in ("demo", "foreign"):
                        self.assertEqual(
                            client.get(f"/svc/realized_price/wallet/{alias}/realized-price", headers=headers).status_code,
                            404,
                        )
                admin = app.specter.user_manager.get_user("admin")
                admin.wallet_manager.wallets["demo"] = SimpleNamespace(alias="demo", name="Demo", full_utxo=[])
                response = client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"Offline manual UTC-day rates", response.data)
                self.assertIn(b'Enable local display preference', response.data)
                self.assertEqual(client.get("/svc/realized_price/wallet/foreign/realized-price").status_code, 404)
                self.assertEqual(client.post(url, data={"rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n"}).status_code, 302)
                from al_munazzim.specterext.realized_price.account_rates import account_rate_db
                self.assertFalse((Path(data) / "extensions/realized_price/account-rates").exists())
                match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
                self.assertIsNotNone(match)
                csrf = match.group(1).decode()
                # Only completed UTC days may be corrected, including when a
                # previously signed preview is confirmed on a later day.
                from datetime import datetime, timezone, timedelta
                from itsdangerous import URLSafeTimedSerializer
                today = datetime.now(timezone.utc).date()
                for invalid_day in (today, today + timedelta(days=1)):
                    rejected = client.post(url, data={"csrf_token": csrf,
                        "action": "preview_bitstamp", "day": invalid_day.isoformat(), "rate": "50"})
                    self.assertEqual(rejected.status_code, 409)
                    self.assertNotIn(b'name="bitstamp_token"', rejected.data)
                    signed = URLSafeTimedSerializer(app.secret_key,
                        salt="realized-bitstamp-correction-v1").dumps(
                            [str(admin.id), "demo", invalid_day.isoformat(), None,
                             "50", None, "", "forged-future"])
                    self.assertEqual(client.post(url, data={"csrf_token": csrf,
                        "action": "confirm_bitstamp", "bitstamp_token": signed}).status_code, 409)
                bad_rate = client.post(url, data={"csrf_token": csrf,
                    "action": "preview_bitstamp", "day": "2023-01-01", "rate": "0"})
                self.assertEqual(bad_rate.status_code, 400)
                self.assertIn(b"positive USD/BTC rate required", bad_rate.data)
                long_note = client.post(url, data={"csrf_token": csrf,
                    "action": "preview_bitstamp", "day": "2023-01-01", "rate": "50",
                    "note": "漢" * 500})
                self.assertEqual(long_note.status_code, 200)
                self.assertIn(b'name="bitstamp_token"', long_note.data)
                # Regression: no provider DB at preview time. A competing writer
                # injected exactly during confirmation must wait for the account
                # audit commit; a candle present before confirmation is stale.
                from unittest.mock import patch
                from al_munazzim.specterext.realized_price.bitstamp_corrections import correction
                from al_munazzim.specterext.realized_price.bitstamp_series import store_candles
                provider_db = Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3"
                self.assertFalse(provider_db.exists())
                preview = client.post(url, data={"csrf_token": csrf, "action": "preview_bitstamp",
                    "day": "2023-01-01", "rate": "50"})
                self.assertEqual(preview.status_code, 200)
                token_match = re.search(rb'name="bitstamp_token" value="([^"]+)"', preview.data)
                self.assertIsNotNone(token_match)
                token = token_match.group(1).decode()
                def competing_writer(conn, *args):
                    with sqlite3.connect(provider_db, timeout=0) as writer:
                        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                            store_candles(writer, {"2023-01-01": "120"})
                    return correction(conn, *args)
                with patch("al_munazzim.specterext.realized_price.controller.correct_bitstamp",
                           side_effect=competing_writer) as intercepted:
                    self.assertEqual(client.post(url, data={"csrf_token": csrf,
                        "action": "confirm_bitstamp", "bitstamp_token": token}).status_code, 200)
                    intercepted.assert_called_once()
                with sqlite3.connect(provider_db) as conn:
                    self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master "
                        "WHERE name='bitstamp_daily_candles'").fetchone())
                    self.assertEqual(provider_db.stat().st_mode & 0o077, 0)
                    store_candles(conn, {"2023-01-01": "120"})
                account_db = account_rate_db(data, "realized_price", str(admin.id))
                with sqlite3.connect(account_db) as conn:
                    self.assertEqual(conn.execute("SELECT old_rate,new_rate,provider_close "
                        "FROM bitstamp_manual_audit WHERE day='2023-01-01'").fetchone(),
                        (None, "50", None))
                stale = client.post(url, data={"csrf_token": csrf, "action": "preview_bitstamp",
                    "day": "2023-01-02", "rate": "50"})
                self.assertEqual(stale.status_code, 200)
                stale_match = re.search(rb'name="bitstamp_token" value="([^"]+)"', stale.data)
                self.assertIsNotNone(stale_match)
                stale_token = stale_match.group(1).decode()
                with sqlite3.connect(provider_db) as conn:
                    store_candles(conn, {"2023-01-02": "120"})
                self.assertEqual(client.post(url, data={"csrf_token": csrf,
                    "action": "confirm_bitstamp", "bitstamp_token": stale_token}).status_code, 409)
                with sqlite3.connect(account_db) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM bitstamp_manual_audit "
                        "WHERE day='2023-01-02'").fetchone()[0], 0)
                    conn.execute("DELETE FROM bitstamp_manual_audit WHERE day='2023-01-01'")
                    conn.execute("DELETE FROM bitstamp_manual_overrides WHERE day='2023-01-01'")
                with sqlite3.connect(provider_db) as conn:
                    conn.execute("DELETE FROM bitstamp_daily_candles WHERE day IN ('2023-01-01','2023-01-02')")
                provider_db.unlink()
                self.assertEqual(client.post("/svc/realized_price/wallet/foreign/realized-price",
                                             data={"csrf_token": csrf, "rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n"}).status_code, 404)
                good = client.post(url, data={"csrf_token": csrf, "rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n"})
                self.assertEqual(good.status_code, 200)
                self.assertIn(b"Imported 1 local daily rates", good.data)
                self.assertIn(b'Enable local display preference', good.data)
                consent = Path(data) / "extensions/realized_price/display-consent/consent.sqlite3"
                self.assertFalse(consent.exists())
                self.assertEqual(client.post(url, data={"action": "display", "enabled": "on"}).status_code, 302)
                self.assertFalse(consent.exists())
                enabled = client.post(url, data={"csrf_token": csrf, "action": "display", "enabled": "on"})
                self.assertEqual(enabled.status_code, 200)
                self.assertIn(b'Disable local display preference', client.get(url).data)
                from datetime import datetime, timezone
                blocktime = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())
                admin.wallet_manager.wallets["demo"].full_utxo = [
                    {"txid": "funded", "vout": 0, "amount": 2.0, "confirmations": 1,
                     "blocktime": blocktime, "time": blocktime - 86400, "locked": True},
                    {"txid": "missing", "vout": 1, "amount": 1.0, "confirmations": 1,
                     "blocktime": blocktime + 86400, "locked": False},
                    {"txid": "pending", "vout": 0, "amount": 0.5, "confirmations": 0,
                     "time": blocktime, "locked": False},
                ]
                view = client.get(url)
                self.assertEqual(view.status_code, 200)
                self.assertIn(b"Partial realized value: 84 USD", view.data)
                self.assertIn(b"2 / 3 confirmed BTC", view.data)
                self.assertIn(b"rate unavailable", view.data)
                self.assertIn(b"(locked)", view.data)
                self.assertIn(b"Complete BTC-weighted rate: \xe2\x80\x94", view.data)
                self.assertEqual(consent.stat().st_mode & 0o077, 0)
                admin.wallet_manager.wallets["other"] = SimpleNamespace(alias="other", name="Other")
                self.assertIn(b'Enable local display preference', client.get(
                    "/svc/realized_price/wallet/other/realized-price").data)
                from al_munazzim.specterext.realized_price.display_consent import display_enabled
                self.assertFalse(display_enabled(data, "another-user", "demo"))
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "display", "enabled": "yes"}).status_code, 400)
                self.assertTrue(display_enabled(data, admin.id, "demo"))
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "display", "enabled": "off"}).status_code, 200)
                self.assertIn(b'Enable local display preference', client.get(url).data)
                db = Path(account_rate_db(data, "realized_price", str(admin.id)))
                self.assertEqual(db.stat().st_mode & 0o077, 0)
                self.assertEqual(db.parent.stat().st_mode & 0o077, 0)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT rate FROM manual_daily_rates").fetchall(), [("42",)])
                bad = client.post(url, data={"csrf_token": csrf, "rates_csv": "currency,day,rate\nUSD,2024-01-01,-1\n"})
                self.assertEqual(bad.status_code, 400)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT rate FROM manual_daily_rates").fetchall(), [("42",)])
                replacement = client.post(url, data={"csrf_token": csrf,
                    "rates_csv": "currency,day,rate\nUSD,2024-01-01,99\nUSD,2024-01-02,100\n"})
                self.assertEqual(replacement.status_code, 409)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT day, rate FROM manual_daily_rates").fetchall(),
                                     [("2024-01-01", "42")])
                same = client.post(url, data={"csrf_token": csrf,
                    "rates_csv": "currency,day,rate\nUSD,2024-01-01,42\nUSD,2024-01-02,100\n"})
                self.assertEqual(same.status_code, 200)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT day, rate FROM manual_daily_rates ORDER BY day").fetchall(),
                                     [("2024-01-01", "42"), ("2024-01-02", "100")])
                correction = client.post(url, data={"csrf_token": csrf, "action": "preview_correction",
                                                    "day": "2024-01-01", "rate": "99.25", "note": "own CSV"})
                self.assertEqual(correction.status_code, 200)
                self.assertIn(b"old 42 USD/BTC", correction.data)
                self.assertIn(b"proposed 99.25 USD/BTC", correction.data)
                token = re.search(rb'name="correction_token" value="([^"]+)"', correction.data).group(1).decode()
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT rate FROM manual_daily_rates WHERE day='2024-01-01'").fetchone()[0], "42")
                self.assertEqual(client.post(url, data={"action": "confirm_correction", "correction_token": token}).status_code, 302)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "confirm_correction",
                                                         "correction_token": token + "bad"}).status_code, 409)
                self.assertEqual(client.post("/svc/realized_price/wallet/other/realized-price",
                    data={"csrf_token": csrf, "action": "confirm_correction", "correction_token": token}).status_code, 409)
                confirmed = client.post(url, data={"csrf_token": csrf, "action": "confirm_correction",
                                                    "correction_token": token})
                self.assertEqual(confirmed.status_code, 200)
                self.assertIn(b"Manual rate corrected and audit entry saved", confirmed.data)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "confirm_correction",
                                                         "correction_token": token}).status_code, 409)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT rate FROM manual_daily_rates WHERE day='2024-01-01'").fetchone()[0], "99.25")
                    self.assertEqual(conn.execute("SELECT old_rate,new_rate,actor,note FROM manual_rate_audit").fetchall(),
                                     [("42", "99.25", str(admin.id), "own CSV")])
                reverse = client.post(url, data={"csrf_token": csrf, "action": "preview_correction",
                                                 "day": "2024-01-01", "rate": "42"})
                self.assertEqual(reverse.status_code, 200)
                reverse_match = re.search(rb'name="correction_token" value="([^"]+)"', reverse.data)
                if reverse_match is None:
                    self.fail("reverse correction preview lacks confirmation token")
                reverse_token = reverse_match.group(1).decode()
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "confirm_correction",
                                                         "correction_token": reverse_token}).status_code, 200)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "confirm_correction",
                                                         "correction_token": token}).status_code, 409)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT rate FROM manual_daily_rates WHERE day='2024-01-01'").fetchone()[0], "42")
                    self.assertEqual(conn.execute("SELECT count(*) FROM manual_rate_audit").fetchone()[0], 2)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "rates_csv":
                    "currency,day,rate\nUSD,2024-01-01,99.25\nUSD,2024-01-03,3\n"}).status_code, 409)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM manual_daily_rates").fetchone()[0], 2)
                from al_munazzim.specterext.realized_price.history_import import CONVENTION
                history = "day,currency,rate\n2011-01-01,USD,1\n2011-01-03,USD,3\n"
                fields = {"csrf_token": csrf, "history_csv": history,
                          "history_source": "own-archive", "history_provenance": "personal export v1",
                          "history_license": "check original license", "history_convention": CONVENTION}
                self.assertEqual(client.post(url, data={**fields, "action": "preview_history"},
                                             follow_redirects=False).status_code, 200)
                self.assertEqual(client.post(url, data={**fields, "action": "confirm_history"}).status_code, 409)
                self.assertFalse((Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3").exists())
                history_view = client.post(url, data={**fields, "action": "preview_history"})
                self.assertIn(b"2011-01-02", history_view.data)
                self.assertIn(b"missing days: 1", history_view.data)
                history_match = re.search(rb'name="history_token" value="([^"]+)"', history_view.data)
                if history_match is None:
                    self.fail("history preview lacks confirmation token")
                token = history_match.group(1).decode()
                self.assertEqual(client.post(url, data={**fields, "action": "confirm_history",
                                                         "history_token": token, "history_csv": history + "2011-01-04,USD,4\n"}).status_code, 409)
                self.assertFalse((Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3").exists())
                done = client.post(url, data={**fields, "action": "confirm_history", "history_token": token})
                self.assertEqual(done.status_code, 200)
                self.assertIn(b"Imported 2 historical days", done.data)
                self.assertEqual(client.post(url, data={**fields, "action": "confirm_history",
                                                         "history_token": token}).status_code, 409)
                with sqlite3.connect(Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3") as conn:
                    self.assertEqual(conn.execute("SELECT day,rate FROM history_daily_rates ORDER BY day").fetchall(),
                                     [("2011-01-01", "1"), ("2011-01-03", "3")])
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM manual_daily_rates").fetchone()[0], 2)
                from al_munazzim.specterext.realized_price.display_consent import selected_series
                import json
                series_choice = json.dumps(["own-archive", "USD", CONVENTION])
                self.assertIsNone(selected_series(data, admin.id, "demo"))
                self.assertEqual(client.post(url, data={"action": "select_series", "series": series_choice}).status_code, 302)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "select_series",
                                                         "series": "1"}).status_code, 409)
                self.assertIsNone(selected_series(data, admin.id, "demo"))
                chosen = client.post(url, data={"csrf_token": csrf, "action": "select_series", "series": series_choice})
                self.assertEqual(chosen.status_code, 200)
                self.assertEqual(selected_series(data, admin.id, "demo"), ("own-archive", "USD", CONVENTION))
                self.assertIsNone(selected_series(data, "another-user", "demo"))
                self.assertIsNone(selected_series(data, admin.id, "other"))
                self.assertIn(b'Enable local display preference', client.get(url).data)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "display", "enabled": "on"}).status_code, 200)
                from datetime import datetime, timezone
                day = int(datetime(2011, 1, 1, tzinfo=timezone.utc).timestamp())
                admin.wallet_manager.wallets["demo"].full_utxo = [
                    {"txid": "archived", "vout": 0, "amount": 2.0, "confirmations": 1,
                     "blocktime": day, "locked": True},
                    {"txid": "gap", "vout": 0, "amount": 1.0, "confirmations": 1,
                     "blocktime": day + 86400},
                    {"txid": "pending", "vout": 0, "amount": 1.0, "confirmations": 0},
                ]
                self.assertIn(b"2 / 3 confirmed BTC", client.get(url).data)
                self.assertIn(b"rate unavailable", client.get(url).data)
                self.assertIn(b"Partial realized value: 2 USD", client.get(url).data)
                override = client.post(url, data={"csrf_token": csrf, "rates_csv":
                    "currency,day,rate\nUSD,2011-01-01,10\nUSD,2011-01-02,4\n"})
                self.assertEqual(override.status_code, 200)
                self.assertIn(b"Partial realized value: 24 USD", client.get(url).data)
                self.assertIn(b"3 / 3 confirmed BTC", client.get(url).data)
                self.assertIn(b"partial weighted rate: 8 USD/BTC", client.get(url).data)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "select_series",
                                                         "series": "manual"}).status_code, 200)
                self.assertIsNone(selected_series(data, admin.id, "demo"))
                self.assertIn(b"Partial realized value: 24 USD", client.get(url).data)
                self.assertEqual(client.post("/svc/realized_price/wallet/other/realized-price",
                    data={**fields, "action": "confirm_history", "history_token": token}).status_code, 409)
                self.assertEqual(client.post(url, data={"csrf_token": csrf,
                                                    "rates_csv": "x" * (1024 * 1024)}).status_code, 413)
                # Provider permission never follows display/import selection and
                # only a CSRF-authenticated, explicit calendar POST can fetch.
                from unittest.mock import patch
                from al_munazzim.specterext.realized_price.display_consent import provider_enabled
                from al_munazzim.specterext.realized_price.bitstamp_series import missing_days
                self.assertFalse(provider_enabled(data, admin.id, "demo"))
                with patch("al_munazzim.specterext.realized_price.controller.fetch_missing") as fetch:
                    self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "refresh_bitstamp",
                        "first_day": "2024-01-01", "last_day": "2024-01-02"}).status_code, 400)
                    self.assertEqual(client.post(url, data={"action": "provider_consent", "enabled": "on"}).status_code, 302)
                    self.assertFalse(provider_enabled(data, admin.id, "demo"))
                    self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "provider_consent",
                        "enabled": "on"}).status_code, 200)
                    self.assertTrue(provider_enabled(data, admin.id, "demo"))
                    self.assertFalse(provider_enabled(data, admin.id, "other"))
                    self.assertFalse(provider_enabled(data, "another-user", "demo"))
                    self.assertIn(b"Request missing Bitstamp candles", client.get(url).data)
                    self.assertEqual(client.post(url, data={"action": "refresh_bitstamp",
                        "first_day": "2024-01-01", "last_day": "2024-01-02"}).status_code, 302)
                    self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "refresh_bitstamp",
                        "first_day": "2024-01-02", "last_day": "2024-01-01"}).status_code, 400)
                    fetch.assert_not_called()
                    fetch.return_value = ("2024-01-02",)
                    response = client.post(url, data={"csrf_token": csrf, "action": "refresh_bitstamp",
                        "first_day": "2024-01-01", "last_day": "2024-01-02"})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(b"1 still unavailable", response.data)
                    self.assertEqual(fetch.call_args.args[1:3], ("2024-01-01", "2024-01-02"))
                    self.assertTrue(fetch.call_args.kwargs["network_consent"])
                    self.assertEqual(missing_days(sqlite3.connect(Path(data) /
                        "extensions/realized_price/manual-rates/rates.sqlite3"), "2024-01-01", "2024-01-02"),
                        ("2024-01-01", "2024-01-02"))
                    self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "provider_consent",
                        "enabled": "off"}).status_code, 200)
                    self.assertFalse(provider_enabled(data, admin.id, "demo"))
                    self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "refresh_bitstamp",
                        "first_day": "2024-01-01", "last_day": "2024-01-02"}).status_code, 400)
                    self.assertEqual(fetch.call_count, 1)
                # Exercise the real transport through the route without egress.
                from datetime import datetime, timezone
                from unittest.mock import Mock
                from al_munazzim.specterext.realized_price.bitstamp_series import SOURCE
                day = "2024-01-03"
                stamp = str(int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()))
                reply = Mock()
                reply.json.return_value = {"data": {"ohlc": [{"timestamp": stamp, "close": "123.45"}]}}
                session = Mock(proxies={})
                session.get.return_value = reply
                with patch.object(app.specter, "requests_session", return_value=session):
                    client.post(url, data={"csrf_token": csrf, "action": "provider_consent", "enabled": "on"})
                    actual = client.post(url, data={"csrf_token": csrf, "action": "refresh_bitstamp",
                        "first_day": day, "last_day": day})
                    self.assertEqual(actual.status_code, 200)
                    self.assertEqual(session.get.call_count, 1)
                    self.assertEqual(session.get.call_args.args,
                        ("https://www.bitstamp.net/api/v2/ohlc/btcusd/",))
                    self.assertEqual(set(session.get.call_args.kwargs["params"]),
                        {"step", "limit", "start", "end", "exclude_current_candle"})
                with sqlite3.connect(Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3") as conn:
                    self.assertEqual(conn.execute("SELECT source,day,close FROM bitstamp_daily_candles").fetchall(),
                                     [(SOURCE, day, "123.45")])
                session.get.reset_mock()
                self.assertEqual(client.get(url).status_code, 200)
                session.get.assert_not_called()
                # Selection is independent of permission/display and never
                # blends generic account manual or imported UTC-close rates.
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "select_series",
                    "series": "bitstamp"}).status_code, 409)
                self.assertIsNone(selected_series(data, admin.id, "demo"))
                self.assertEqual(client.post(url, data={"action": "select_series", "series": "bitstamp",
                    "ack_bitstamp": "yes"}).status_code, 302)
                chosen = client.post(url, data={"csrf_token": csrf, "action": "select_series",
                    "series": "bitstamp", "ack_bitstamp": "yes"})
                self.assertEqual(chosen.status_code, 200)
                self.assertEqual(selected_series(data, admin.id, "demo"), "bitstamp")
                self.assertIsNone(selected_series(data, admin.id, "other"))
                self.assertIsNone(selected_series(data, "another-user", "demo"))
                self.assertTrue(provider_enabled(data, admin.id, "demo"))
                block = int(datetime(2024, 1, 3, tzinfo=timezone.utc).timestamp())
                admin.wallet_manager.wallets["demo"].full_utxo = [
                    {"txid": "provider", "vout": 0, "amount": 2.0, "confirmations": 1,
                     "blocktime": block, "locked": True},
                    {"txid": "no-provider", "vout": 1, "amount": 1.0, "confirmations": 1,
                     "blocktime": block + 86400},
                    {"txid": "pending", "vout": 0, "amount": 0.5, "confirmations": 0},
                ]
                client.post(url, data={"csrf_token": csrf, "rates_csv":
                    "currency,day,rate\nUSD,2024-01-03,999\nUSD,2024-01-04,888\n"})
                provider_view = client.get(url)
                self.assertEqual(provider_view.status_code, 200)
                self.assertIn(b"Partial realized value: 246.90 USD", provider_view.data)
                self.assertIn(b"2 / 3 confirmed BTC", provider_view.data)
                self.assertIn(b"rate unavailable", provider_view.data)
                self.assertIn(b"boundary unverified", provider_view.data)
                session.get.assert_not_called()
                # Offline missing-day entry and replacement require separate,
                # CSRF-protected previews; neither touches generic UTC rates.
                missing = client.post(url, data={"csrf_token": csrf, "action": "preview_bitstamp",
                    "day": "2024-01-04", "rate": "50", "note": "own Bitstamp archive"})
                self.assertEqual(missing.status_code, 200)
                self.assertIn(b"previous effective missing", missing.data)
                match = re.search(rb'name="bitstamp_token" value="([^"]+)"', missing.data)
                assert match is not None
                token = match.group(1).decode()
                self.assertEqual(client.post(url, data={"action": "confirm_bitstamp",
                    "bitstamp_token": token}).status_code, 302)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "confirm_bitstamp",
                    "bitstamp_token": token}).status_code, 200)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "confirm_bitstamp",
                    "bitstamp_token": token}).status_code, 409)
                self.assertIn(b"Partial realized value: 296.90 USD", client.get(url).data)
                correction = client.post(url, data={"csrf_token": csrf, "action": "preview_bitstamp",
                    "day": day, "rate": "200", "note": "corrected candle"})
                self.assertEqual(correction.status_code, 200)
                self.assertIn(b"previous effective 123.45 USD/BTC", correction.data)
                match = re.search(rb'name="bitstamp_token" value="([^"]+)"', correction.data)
                assert match is not None
                token2 = match.group(1).decode()
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "confirm_bitstamp",
                    "bitstamp_token": token2}).status_code, 200)
                self.assertIn(b"Partial realized value: 450 USD", client.get(url).data)
                from al_munazzim.specterext.realized_price.account_rates import account_rate_db
                with sqlite3.connect(account_rate_db(data, "realized_price", admin.id)) as conn:
                    self.assertEqual(conn.execute("SELECT day,old_rate,new_rate,provider_close,note "
                        "FROM bitstamp_manual_audit ORDER BY id").fetchall(),
                        [("2024-01-04", None, "50", None, "own Bitstamp archive"),
                         (day, "123.45", "200", "123.45", "corrected candle")])
                with sqlite3.connect(Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3") as conn:
                    self.assertEqual(conn.execute("SELECT close FROM bitstamp_daily_candles WHERE day=?",
                        (day,)).fetchone()[0], "123.45")
                client.post(url, data={"csrf_token": csrf, "action": "provider_consent", "enabled": "off"})
                self.assertFalse(provider_enabled(data, admin.id, "demo"))
                self.assertIn(b"Partial realized value: 450 USD", client.get(url).data)
                with sqlite3.connect(Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3") as conn:
                    conn.execute("UPDATE bitstamp_daily_candles SET close='NaN' WHERE day='2024-01-03'")
                self.assertEqual(client.get(url).status_code, 500)
                with sqlite3.connect(Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3") as conn:
                    conn.execute("UPDATE bitstamp_daily_candles SET close='123.45' WHERE day='2024-01-03'")
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "select_series",
                    "series": "manual"}).status_code, 200)
                self.assertIn(b"Partial realized value: 2886 USD", client.get(url).data)
                self.assertEqual(selected_series(data, admin.id, "demo"), None)
                session.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()

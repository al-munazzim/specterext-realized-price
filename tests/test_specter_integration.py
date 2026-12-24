"""Run against installed Specter v2.4.0 with SPECTER_REAL_INTEGRATION=1.

Uses an isolated Specter data directory and an in-memory wallet stub; no Bitcoin
node or regtest UI is involved. Never use an existing wallet data directory.
"""

import hashlib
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
                self.assertIn(b"Realized Price", response.data)
                self.assertIn(b'>Show valuation<', response.data)
                self.assertEqual(client.get("/svc/realized_price/wallet/foreign/realized-price").status_code, 404)
                self.assertEqual(client.post(url, data={"rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n"}).status_code, 302)
                from al_munazzim.specterext.realized_price.account_rates import account_rate_db
                self.assertFalse((Path(data) / "extensions/realized_price/account-rates").exists())
                match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
                self.assertIsNotNone(match)
                csrf = match.group(1).decode()
                self.assertEqual(client.post("/svc/realized_price/wallet/foreign/realized-price",
                                             data={"csrf_token": csrf, "rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n"}).status_code, 404)
                good = client.post(url, data={"csrf_token": csrf, "rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n"})
                self.assertEqual(good.status_code, 200)
                self.assertIn(b"Imported 1 local daily rates", good.data)
                self.assertIn(b'>Show valuation<', good.data)
                consent = Path(data) / "extensions/realized_price/display-consent/consent.sqlite3"
                self.assertFalse(consent.exists())
                self.assertEqual(client.post(url, data={"action": "display", "enabled": "on"}).status_code, 302)
                self.assertFalse(consent.exists())
                enabled = client.post(url, data={"csrf_token": csrf, "action": "display", "enabled": "on"})
                self.assertEqual(enabled.status_code, 200)
                self.assertIn(b'>Hide valuation<', client.get(url).data)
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
                self.assertIn(b'data-rp="value">84.00<', view.data)
                self.assertIn(b"2 of 3 confirmed BTC", view.data)
                self.assertIn(b">No rate<", view.data)
                self.assertIn(b">locked<", view.data)
                self.assertIn(b'data-rp-kind="partial"', view.data)
                self.assertEqual(consent.stat().st_mode & 0o077, 0)
                admin.wallet_manager.wallets["other"] = SimpleNamespace(alias="other", name="Other")
                self.assertIn(b'>Show valuation<', client.get(
                    "/svc/realized_price/wallet/other/realized-price").data)
                from al_munazzim.specterext.realized_price.display_consent import display_enabled
                self.assertFalse(display_enabled(data, "another-user", "demo"))
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "display", "enabled": "yes"}).status_code, 400)
                self.assertTrue(display_enabled(data, admin.id, "demo"))
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "display", "enabled": "off"}).status_code, 200)
                self.assertIn(b'>Show valuation<', client.get(url).data)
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
                self.assertIn(b'data-rp="old">42<', correction.data)
                self.assertIn(b'data-rp="new">99.25<', correction.data)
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
                self.assertIn(b'data-rp="gaps">1<', history_view.data)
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
                self.assertIn(b'>Show valuation<', client.get(url).data)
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
                self.assertIn(b"2 of 3 confirmed BTC", client.get(url).data)
                self.assertIn(b">No rate<", client.get(url).data)
                self.assertIn(b'data-rp="value">2.00<', client.get(url).data)
                def output_row(response, txid):
                    return response.data.split(b'title="' + txid + b':0"', 1)[1].split(b'</tr>', 1)[0]

                initial = client.get(url)
                self.assertIn(b'<small>Imported: own-archive</small>', output_row(initial, b'archived'))
                self.assertIn(b'>No rate<', output_row(initial, b'gap'))
                self.assertIn(b'>Pending<', output_row(initial, b'pending'))
                override = client.post(url, data={"csrf_token": csrf, "rates_csv":
                    "currency,day,rate\nUSD,2011-01-01,10\nUSD,2011-01-02,4\n"})
                self.assertEqual(override.status_code, 200)
                self.assertIn(b'<small>Manual override (Imported: own-archive: 1.00)</small>',
                              output_row(override, b'archived'))
                self.assertIn(b'<small>Manual</small>', output_row(override, b'gap'))
                self.assertIn(b'data-rp="value">24.00<', client.get(url).data)
                self.assertIn(b"3 of 3 confirmed BTC", client.get(url).data)
                self.assertIn(b'data-rp="price">8.00<', client.get(url).data)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "select_series",
                                                         "series": "manual"}).status_code, 200)
                self.assertIsNone(selected_series(data, admin.id, "demo"))
                self.assertIn(b'data-rp="value">24.00<', client.get(url).data)
                self.assertEqual(client.post("/svc/realized_price/wallet/other/realized-price",
                    data={**fields, "action": "confirm_history", "history_token": token}).status_code, 409)
                self.assertEqual(client.post(url, data={"csrf_token": csrf,
                                                    "rates_csv": "x" * (1024 * 1024)}).status_code, 413)
                self.assertNotIn(b'Bitstamp', client.get(url).data)
                for action in ("provider_consent", "refresh_bitstamp", "preview_bitstamp", "confirm_bitstamp"):
                    self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": action}).status_code, 400)
                self.assertEqual(client.post(url, data={"csrf_token": csrf, "action": "select_series",
                                                         "series": "bitstamp"}).status_code, 409)
                self.assertIsNone(selected_series(data, admin.id, "demo"))
                self.assertIn(b'data-rp="value">24.00<', client.get(url).data)
                from datetime import date, timedelta
                from unittest.mock import patch
                start = date(2010, 7, 18)
                csv = "time,PriceUSD\n" + "".join(
                    f"{start + timedelta(days=i)},2\n"
                    for i in range((datetime.now(timezone.utc).date() - start).days))
                with patch("al_munazzim.specterext.realized_price.controller.download_coinmetrics", return_value=csv) as fetch, \
                        patch("socket.socket.connect", side_effect=AssertionError("unexpected connection")) as connect:
                    self.assertEqual(client.get(url).status_code, 200)
                    def store_snapshot():
                        root = Path(data) / "extensions/realized_price"
                        return {p.relative_to(root): hashlib.sha256(p.read_bytes()).digest()
                                for p in root.rglob("*") if p.is_file()}

                    def assert_csrf_rejected(form):
                        before = store_snapshot()
                        calls = fetch.call_count
                        self.assertEqual(client.post(url, data=form).status_code, 302)
                        self.assertEqual(store_snapshot(), before)
                        self.assertEqual(fetch.call_count, calls)
                        connect.assert_not_called()

                    assert_csrf_rejected({"action": "preview_coinmetrics"})
                    assert_csrf_rejected({"action": "display", "enabled": "off"})
                    assert_csrf_rejected({"rates_csv": "currency,day,rate\nUSD,2024-01-03,3\n"})
                    fetch.assert_not_called()
                    first = client.post(url, data={"csrf_token": csrf, "action": "preview_coinmetrics"})
                    self.assertEqual(first.status_code, 200)
                    self.assertIn(b'data-rp="coinmetrics-diff"', first.data)
                    def assert_shared_warning(response):
                        html = response.get_data(as_text=True)
                        start = html.index("Confirm complete Coin Metrics base replacement?")
                        end = html.index("Confirm full-series update", start)
                        self.assertIn("This updates prices for everyone using this series.", html[start:end])
                        self.assertIn("It won’t change anyone’s manual rates or wallet settings.", html[start:end])

                    assert_shared_warning(first)
                    self.assertIn(b'Last shared update (UTC): Not yet imported', first.data)
                    self.assertEqual(fetch.call_count, 1)
                    token = re.search(rb'name="coinmetrics_token" value="([^"]+)"', first.data).group(1).decode()
                    fields = {"csrf_token": csrf, "action": "confirm_coinmetrics", "coinmetrics_token": token, "coinmetrics_csv": csv}
                    self.assertEqual(client.post(url, data={**fields, "coinmetrics_csv": csv + "x"}).status_code, 409)
                    # Real browsers submit textarea newlines as CRLF, unlike Flask's test client.
                    browser_fields = {**fields, "coinmetrics_csv": csv.replace("\n", "\r\n")}
                    # Keep the valid preview token and payload; vary only CSRF.
                    assert_csrf_rejected({k: v for k, v in browser_fields.items() if k != "csrf_token"})
                    assert_csrf_rejected({**browser_fields, "csrf_token": "invalid"})
                    self.assertEqual(client.post("/svc/realized_price/wallet/other/realized-price", data=fields).status_code, 409)
                    self.assertEqual(client.post(url, data=browser_fields).status_code, 200)
                    self.assertEqual(client.post(url, data=fields).status_code, 409)
                    self.assertEqual(fetch.call_count, 1)
                    with sqlite3.connect(Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3") as history_conn:
                        from al_munazzim.specterext.realized_price.coinmetrics_series import SERIES
                        imported_at = history_conn.execute(
                            "SELECT imported_at FROM history_series WHERE source=? AND currency=? AND convention=?",
                            SERIES).fetchone()[0]
                        self.assertEqual(history_conn.execute(
                            "SELECT rate FROM history_daily_rates WHERE source=? AND currency=? AND convention=? AND day='2011-01-01'", SERIES).fetchone(), ("2",))
                        self.assertEqual(history_conn.execute(
                            "SELECT rate FROM history_daily_rates WHERE source='own-archive' AND day='2011-01-01'").fetchone(), ("1",))
                    self.assertIn(b'data-rp="value">24.00<', client.get(url).data)
                    self.assertEqual(fetch.call_count, 1)
                    # Selecting the local series, viewing it, and receiving a new
                    # confirmed output on a covered UTC day never trigger a fetch.
                    self.assertEqual(client.post(url, data={"csrf_token": csrf,
                        "action": "select_series", "series": json.dumps(SERIES)}).status_code, 200)
                    wallet = admin.wallet_manager.wallets["demo"]
                    wallet.full_utxo = [{"txid": "covered", "vout": 0, "amount": 1.0,
                        "confirmations": 1, "blocktime": day}]
                    covered = client.get(url)
                    self.assertIn(b'data-rp="value">10.00<', covered.data)  # manual override wins
                    self.assertNotIn(b'manually download the full Coin Metrics CSV and preview an update', covered.data)
                    wallet.full_utxo.append({"txid": "new-covered", "vout": 1,
                        "amount": 2.0, "confirmations": 1, "blocktime": day + 86400})
                    self.assertIn(b'data-rp="value">18.00<', client.get(url).data)
                    # Jan 1 and 2 both have manual overrides. Jan 4 only has the CSV rate.
                    wallet.full_utxo.append({"txid": "csv-only", "vout": 0,
                        "amount": 3.0, "confirmations": 1, "blocktime": day + 3 * 86400})
                    csv_view = client.get(url)
                    self.assertIn(b'data-rp="value">24.00<', csv_view.data)
                    self.assertIn(b'<small>Coin Metrics</small>', output_row(csv_view, b'csv-only'))
                    self.assertNotIn(b'>No rate<', csv_view.data)
                    self.assertEqual(fetch.call_count, 1)
                    # A closed day outside the series gets No rate and a voluntary
                    # full-series action, not an implicit wallet-date request.
                    missing_day = int(datetime(2010, 7, 17, tzinfo=timezone.utc).timestamp())
                    wallet.full_utxo.append({"txid": "old-gap", "vout": 0,
                        "amount": 1.0, "confirmations": 1, "blocktime": missing_day})
                    gap_view = client.get(url)
                    self.assertIn(b'>No rate<', gap_view.data)
                    self.assertIn(b'manually download the full Coin Metrics CSV and preview an update', gap_view.data)
                    self.assertEqual(fetch.call_count, 1)
                    wallet.full_utxo = [{"txid": "today", "vout": 0,
                        "amount": 1.0, "confirmations": 1,
                        "blocktime": int(datetime.combine(datetime.now(timezone.utc).date(),
                            datetime.min.time(), tzinfo=timezone.utc).timestamp())}]
                    today_view = client.get(url)
                    self.assertIn(b'>No rate<', today_view.data)
                    self.assertIn(b"Today's UTC end-of-day price cannot exist", today_view.data)
                    self.assertNotIn(b'manually download the full Coin Metrics CSV and preview an update', today_view.data)
                    self.assertEqual(fetch.call_count, 1)
                    connect.assert_not_called()
                    again = client.post(url, data={"csrf_token": csrf, "action": "preview_coinmetrics"})
                    self.assertIn(b'Added 0', again.data)
                    self.assertIn(b'changed 0', again.data)
                    self.assertNotIn(b'coinmetrics-revisions', again.data)
                    assert_shared_warning(again)
                    again_token = re.search(rb'name="coinmetrics_token" value="([^"]+)"', again.data)
                    self.assertIsNotNone(again_token)
                    self.assertIn(b'no update needed', client.post(url, data={**fields,
                        "coinmetrics_token": again_token.group(1).decode()}).data)
                    self.assertEqual(fetch.call_count, 2)
                    fetch.return_value = csv.replace("2011-01-01,2", "2011-01-01,5")
                    revision = client.post(url, data={"csrf_token": csrf, "action": "preview_coinmetrics"})
                    self.assertIn(b'changed 1', revision.data)
                    details = revision.data.split(b'<details data-rp="coinmetrics-revisions">', 1)[1].split(b'</details>', 1)[0]
                    # Jan 1 has a private override of 10; compare only the shared bases.
                    self.assertEqual(re.findall(rb'<td>(.*?)</td>', details), [b'2011-01-01', b'2', b'5'])
                    self.assertIn(f'Last shared update (UTC): {imported_at}'.encode(), revision.data)
                    last_day = csv.splitlines()[-1].split(',')[0]
                    self.assertIn(f'Proposed price dates (UTC): {start} – {last_day}'.encode(), revision.data)


if __name__ == "__main__":
    unittest.main()

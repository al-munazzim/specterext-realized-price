"""Selection and isolated provider valuation without Specter or network."""
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from al_munazzim.specterext.realized_price.bitstamp_series import (
    SOURCE, CURRENCY, CONVENTION, load_candles, store_candles,
)
from al_munazzim.specterext.realized_price.display_consent import (
    selected_series, set_selected_series, provider_enabled, display_enabled,
)
from al_munazzim.specterext.realized_price.wallet_snapshot import snapshot


class IsolatedValuationTests(unittest.TestCase):
    def test_selection_is_typed_scoped_and_preserves_legacy(self):
        with tempfile.TemporaryDirectory() as data:
            path = Path(data) / "extensions/realized_price/display-consent/consent.sqlite3"
            path.parent.mkdir(parents=True, mode=0o700)
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE selected_history (user_id TEXT, wallet_alias TEXT, "
                             "source TEXT, currency TEXT, convention TEXT)")
                conn.execute("INSERT INTO selected_history VALUES ('a','wallet','archive','USD','UTC close')")
            os.chmod(path, 0o600)
            self.assertEqual(selected_series(data, "a", "wallet"), ("archive", "USD", "UTC close"))
            set_selected_series(data, "a", "wallet", "bitstamp")
            self.assertEqual(selected_series(data, "a", "wallet"), "bitstamp")
            self.assertIsNone(selected_series(data, "b", "wallet"))
            self.assertIsNone(selected_series(data, "a", "other"))
            self.assertFalse(provider_enabled(data, "a", "wallet"))
            self.assertFalse(display_enabled(data, "a", "wallet"))
            set_selected_series(data, "a", "wallet", None)
            self.assertIsNone(selected_series(data, "a", "wallet"))
            with self.assertRaises(ValueError):
                set_selected_series(data, "a", "wallet", ["unknown", "USD", "x"])
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute("SELECT source FROM selected_history").fetchone()[0], "archive")

    def test_coverage_no_fallback_pending_locked_and_bad_row(self):
        with sqlite3.connect(":memory:") as conn:
            store_candles(conn, {"2024-01-03": "123.45"})
            first = int(datetime(2024, 1, 3, tzinfo=timezone.utc).timestamp())
            outputs = [
                {"txid": "a", "vout": 0, "amount": 2, "confirmations": 1,
                 "blocktime": first + 86399, "locked": True},
                {"txid": "b", "vout": 0, "amount": 1, "confirmations": 1,
                 "blocktime": first + 86400},
                {"txid": "c", "vout": 0, "amount": 0.5, "confirmations": 0},
            ]
            rates = load_candles(conn, ["2024-01-03", "2024-01-04"])
            self.assertEqual(rates, {("manual", "USD", "2024-01-03"): Decimal("123.45")})
            result, details = snapshot("wallet", outputs, rates, enabled=True, network="regtest")
            self.assertEqual(result.valued_btc, Decimal("2"))
            self.assertEqual(result.confirmed_btc, Decimal("3"))
            self.assertEqual(result.partial_realized_value, Decimal("246.90"))
            self.assertIsNone(result.realized_price)
            self.assertEqual([row["status"] for row in details], ["valued", "rate unavailable", "pending"])
            self.assertTrue(details[0]["locked"])
            store_candles(conn, {"2024-01-04": "200"})
            result, _ = snapshot("wallet", outputs, load_candles(conn, ["2024-01-03", "2024-01-04"]),
                                 enabled=True, network="regtest")
            self.assertEqual(result.valued_btc, Decimal("3"))
            self.assertEqual(result.partial_realized_price, Decimal("446.90") / Decimal("3"))
            self.assertIsNone(result.realized_price)  # pending output prevents complete-wallet claim
            complete, _ = snapshot("wallet", outputs[:2], load_candles(conn, ["2024-01-03", "2024-01-04"]),
                                   enabled=True, network="regtest")
            self.assertEqual(complete.realized_price, Decimal("446.90") / Decimal("3"))
            conn.execute("UPDATE bitstamp_daily_candles SET convention='UTC close' WHERE day='2024-01-03'")
            with self.assertRaises(ValueError):
                load_candles(conn, ["2024-01-03"])
            conn.execute("UPDATE bitstamp_daily_candles SET convention=? WHERE day='2024-01-03'", (CONVENTION,))
            for invalid in ("NaN", "Infinity", "-1", "garbage"):
                conn.execute("UPDATE bitstamp_daily_candles SET close=? WHERE day='2024-01-03'", (invalid,))
                with self.assertRaises(ValueError):
                    load_candles(conn, ["2024-01-03"])
            self.assertEqual((SOURCE, CURRENCY), ("bitstamp:btcusd:ohlc", "USD"))


if __name__ == "__main__":
    unittest.main()

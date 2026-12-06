import sqlite3
import unittest
from decimal import Decimal

from al_munazzim.specterext.realized_price.manual_store import (
    import_manual_csv, load_manual_rates, parse_manual_csv, correct_manual_rate,
)
from al_munazzim.specterext.realized_price.rate_policy import manual_rates


class ManualStoreTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_round_trip_and_offline_policy(self):
        self.assertEqual(import_manual_csv(self.conn, "currency,day,rate\nusd,1970-01-01,123.456\nEUR,1970-01-01,4\n"), 2)
        rates = load_manual_rates(self.conn, "USD", ["1970-01-01", "1970-01-02"])
        self.assertEqual(rates, {("manual", "USD", "1970-01-01"): Decimal("123.456")})
        self.assertEqual(manual_rates([0, 86400, None], "USD", rates, display_enabled=True,
                                      network="regtest"), (Decimal("123.456"), None, None))
        self.assertEqual(manual_rates([0], "USD", rates), (None,))
        self.assertEqual(load_manual_rates(self.conn, "EUR", ["1970-01-01"]),
                         {("manual", "EUR", "1970-01-01"): Decimal("4")})
        with self.assertRaises(ValueError):
            import_manual_csv(self.conn, "currency,day,rate\nUSD,1970-01-01,7\n")
        correct_manual_rate(self.conn, "USD", "1970-01-01", "123.456", "7", "alice", "offline source")
        self.assertEqual(load_manual_rates(self.conn, "USD", ["1970-01-01"]),
                         {("manual", "USD", "1970-01-01"): Decimal("7")})
        self.assertEqual(self.conn.execute(
            "SELECT old_rate,new_rate,actor,note FROM manual_rate_audit").fetchall(),
            [("123.456", "7", "alice", "offline source")])
        with self.assertRaises(ValueError):
            correct_manual_rate(self.conn, "USD", "1970-01-01", "123.456", "8", "alice")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM manual_rate_audit").fetchone()[0], 1)
        with self.assertRaises(ValueError):
            import_manual_csv(self.conn, "currency,day,rate\nUSD,1970-01-01,8\nEUR,1970-01-02,2\n")
        self.assertEqual(load_manual_rates(self.conn, "EUR", ["1970-01-02"]), {})

    def test_correction_token_cannot_replay_after_rate_cycles_back(self):
        import_manual_csv(self.conn, "currency,day,rate\nUSD,1970-01-01,10\n")
        # Simulate the audit schema installed by the previous version.
        self.conn.execute("CREATE TABLE manual_rate_audit ("
                          "id INTEGER PRIMARY KEY, source TEXT NOT NULL, currency TEXT NOT NULL, "
                          "day TEXT NOT NULL, old_rate TEXT NOT NULL, new_rate TEXT NOT NULL, "
                          "actor TEXT NOT NULL, note TEXT NOT NULL, "
                          "changed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))")
        correct_manual_rate(self.conn, "USD", "1970-01-01", "10", "20", "alice", nonce="preview-one")
        correct_manual_rate(self.conn, "USD", "1970-01-01", "20", "10", "alice", nonce="preview-two")
        with self.assertRaisesRegex(ValueError, "already used"):
            correct_manual_rate(self.conn, "USD", "1970-01-01", "10", "20", "alice", nonce="preview-one")
        self.assertEqual(self.conn.execute("SELECT rate FROM manual_daily_rates").fetchone()[0], "10")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM manual_rate_audit").fetchone()[0], 2)

    def test_bad_csv_does_not_change_existing_data(self):
        import_manual_csv(self.conn, "currency,day,rate\nUSD,1970-01-01,9\n")
        bad = [
            "day,currency,rate\n1970-01-02,USD,4\n",
            "currency,day,rate\nUSD,1970-01-02,4\nUSD,1970-01-02,5\n",
            "currency,day,rate\nUSD,1970-01-02,4\nUSD,2025-02-29,5\n",
            "currency,day,rate\nUSD,1970-01-02,4\nUSD,1970-01-03,NaN\n",
            "currency,day,rate\nUSD,1970-01-02,4\nUSD,1970-01-03,-1\n",
            "currency,day,rate\nUSD,1970-01-02,4,extra\n",
            "currency,day,rate\nUSD,1970-01-02\n",
            "currency,day,rate\nÜSD,1970-01-02,4\n",
        ]
        for text in bad:
            with self.subTest(text=text), self.assertRaises(ValueError):
                import_manual_csv(self.conn, text)
            self.assertEqual(load_manual_rates(self.conn, "USD", ["1970-01-01", "1970-01-02"]),
                             {("manual", "USD", "1970-01-01"): Decimal("9")})

    def test_rollback_on_database_failure_preserves_transaction(self):
        import_manual_csv(self.conn, "currency,day,rate\nUSD,1970-01-01,9\n")
        self.conn.execute("CREATE TRIGGER reject_update BEFORE UPDATE ON manual_daily_rates "
                          "BEGIN SELECT RAISE(FAIL, 'reject'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            correct_manual_rate(self.conn, "USD", "1970-01-01", "9", "3", "alice")
        self.assertIsNone(self.conn.execute("SELECT name FROM sqlite_master WHERE name='manual_rate_audit'").fetchone())
        with self.assertRaises(ValueError):
            import_manual_csv(self.conn, "currency,day,rate\nUSD,1970-01-02,2\nUSD,1970-01-01,3\n")
        self.assertEqual(load_manual_rates(self.conn, "USD", ["1970-01-01", "1970-01-02"]),
                         {("manual", "USD", "1970-01-01"): Decimal("9")})

    def test_empty_and_invalid_day(self):
        self.assertEqual(parse_manual_csv("currency,day,rate\n"), {})
        self.assertEqual(load_manual_rates(self.conn, "USD", []), {})
        with self.assertRaises(ValueError):
            load_manual_rates(self.conn, "USD", ["2026-99-99"])


if __name__ == "__main__":
    unittest.main()

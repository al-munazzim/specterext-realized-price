import sqlite3
import unittest
from decimal import Decimal

from al_munazzim.specterext.realized_price.bitstamp_corrections import correction, overrides


class BitstampCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_missing_and_existing_candle_are_isolated_and_audited(self):
        day = "2024-01-01"
        correction(self.conn, day, None, "100", None, "alice", "offline archive", "one")
        self.assertEqual(overrides(self.conn, [day, "2024-01-02"]),
                         {("manual", "USD", day): Decimal("100")})
        correction(self.conn, day, "100", "200", "150", "alice", "repair", "two")
        self.assertEqual(overrides(self.conn, [day]), {("manual", "USD", day): Decimal("200")})
        self.assertEqual(self.conn.execute("SELECT old_rate,new_rate,provider_close,note "
                          "FROM bitstamp_manual_audit ORDER BY id").fetchall(),
                         [(None, "100", None, "offline archive"),
                          ("100", "200", "150", "repair")])
        with self.assertRaises(ValueError):
            correction(self.conn, day, "100", "300", "150", "alice", "stale", "three")
        correction(self.conn, day, "200", "100", "150", "alice", "reverse", "four")
        with self.assertRaises(sqlite3.IntegrityError):
            correction(self.conn, day, "100", "200", "150", "alice", "replay", "two")
        self.assertEqual(overrides(self.conn, [day]), {("manual", "USD", day): Decimal("100")})
        self.assertEqual(self.conn.execute("SELECT count(*) FROM bitstamp_manual_audit").fetchone()[0], 3)

    def test_bad_values_leave_no_override(self):
        for value in ("0", "-1", "NaN", "Infinity", "oops"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                correction(self.conn, "2024-01-01", None, value, None,
                           "alice", "", "nonce-" + value)
        self.assertEqual(overrides(self.conn, ["2024-01-01"]), {})

    def test_only_requested_days_are_read_in_bounded_batches(self):
        self.conn.execute("CREATE TABLE bitstamp_manual_overrides (day TEXT PRIMARY KEY, rate TEXT)")
        self.conn.execute("INSERT INTO bitstamp_manual_overrides VALUES ('2024-01-01', '100')")
        self.conn.execute("INSERT INTO bitstamp_manual_overrides VALUES ('2030-01-02', 'invalid')")
        from datetime import date, timedelta
        days = [(date(2024, 1, 1) + timedelta(days=n)).isoformat() for n in range(901)]
        self.assertEqual(overrides(self.conn, days),
                         {("manual", "USD", "2024-01-01"): Decimal("100")})
        self.assertEqual(overrides(self.conn, ["2024-01-03"]), {})


if __name__ == "__main__":
    unittest.main()

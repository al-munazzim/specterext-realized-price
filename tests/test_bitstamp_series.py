import sqlite3
import unittest
from decimal import Decimal

from al_munazzim.specterext.realized_price.bitstamp_series import (
    SOURCE, CURRENCY, CONVENTION, missing_days, store_candles,
)
from al_munazzim.specterext.realized_price.history_import import (
    CONVENTION as IMPORT_CONVENTION, import_history, effective_rates,
)


class BitstampLedgerTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_calendar_span_and_interior_gap_independent_of_wallet(self):
        self.assertEqual(missing_days(self.conn, "2024-01-01", "2024-01-05"),
                         tuple(f"2024-01-0{i}" for i in range(1, 6)))
        store_candles(self.conn, {"2024-01-02": "42000.01", "2024-01-04": "43000"})
        self.assertEqual(missing_days(self.conn, "2024-01-01", "2024-01-05"),
                         ("2024-01-01", "2024-01-03", "2024-01-05"))
        row = self.conn.execute("SELECT source,currency,convention,close FROM bitstamp_daily_candles WHERE day='2024-01-02'").fetchone()
        self.assertEqual(row, (SOURCE, CURRENCY, CONVENTION, "42000.01"))
        self.assertNotEqual(CONVENTION, IMPORT_CONVENTION)

    def test_import_never_spliced_and_manual_effective_policy_unchanged(self):
        import_history(self.conn, "day,currency,rate\n2024-01-02,USD,39999\n",
                       "user-file", "self provided", "review licensing", IMPORT_CONVENTION)
        store_candles(self.conn, {"2024-01-02": "42000"})
        self.assertEqual(effective_rates(self.conn, ("user-file", "USD", IMPORT_CONVENTION),
                                         ["2024-01-02"], "USD", include_manual=False),
                         {("manual", "USD", "2024-01-02"): Decimal("39999")})
        self.assertEqual(missing_days(self.conn, "2024-01-02", "2024-01-02"), ())
        with self.assertRaises(ValueError):
            store_candles(self.conn, {"2024-01-03": "1"}, convention=IMPORT_CONVENTION)

    def test_atomic_conflict_and_invalid_input(self):
        store_candles(self.conn, {"2024-01-02": "42000"})
        with self.assertRaises(sqlite3.IntegrityError):
            store_candles(self.conn, {"2024-01-03": "43000", "2024-01-02": "999"})
        self.assertEqual(missing_days(self.conn, "2024-01-03", "2024-01-03"), ("2024-01-03",))
        for close in ("NaN", "Infinity", "-1", "0", "oops"):
            with self.assertRaises(ValueError):
                store_candles(self.conn, {"2024-01-04": close})
        for first, last in (("2024-02-30", "2024-03-01"),
                            ("2024-01-02", "2024-01-01"),
                            ("2000-01-01", "2200-01-01")):
            with self.assertRaises(ValueError):
                missing_days(self.conn, first, last)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM bitstamp_daily_candles").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()

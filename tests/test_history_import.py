import sqlite3
import unittest
from decimal import Decimal
from al_munazzim.specterext.realized_price.history_import import (
    CONVENTION, import_history, preview_history, effective_rates,
)
from al_munazzim.specterext.realized_price.manual_store import import_manual_csv


class HistoryImportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.csv = "day,currency,rate\n2009-01-03,USD,0.01\n2009-01-05,USD,0.03\n"
        self.args = ("example-exchange", "User-provided example export, UTC close", "Review source license")

    def tearDown(self):
        self.db.close()

    def test_preview_gap_full_span_and_independent_series(self):
        p = preview_history(self.csv, *self.args, CONVENTION)
        self.assertEqual((p.first_day, p.last_day, p.rows, p.gaps),
                         ("2009-01-03", "2009-01-05", 2, ("2009-01-04",)))
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='history_series'").fetchone())
        self.assertEqual(import_history(self.db, self.csv, *self.args, CONVENTION), p)
        self.assertEqual(self.db.execute("SELECT day,rate FROM history_daily_rates ORDER BY day").fetchall(),
                         [("2009-01-03", "0.01"), ("2009-01-05", "0.03")])
        self.assertEqual(self.db.execute("SELECT provenance,license_note,version FROM history_series").fetchone(),
                         (self.args[1], self.args[2], 1))
        with self.assertRaises(ValueError):
            import_history(self.db, self.csv, *self.args, CONVENTION)
        self.assertEqual(self.db.execute("SELECT count(*) FROM history_daily_rates").fetchone()[0], 2)

    def test_invalid_inputs_are_atomic(self):
        bad = [
            "day,currency,rate\n2009-01-03,USD,1\n2009-01-04,EUR,2\n",
            "day,currency,rate\n2009-01-03,USD,1\n2009-01-03,USD,1\n",
            "day,currency,rate\n2009-01-03,USD,1\n2009-02-29,USD,2\n",
            "day,currency,rate\n2009-01-03,USD,1\n2009-01-04,USD,NaN\n",
            "day,currency,rate\n2009-01-03,USD,1\n2009-01-04,USD,-2\n",
            "day,currency,rate\n2009-01-03,USD,1,extra\n",
            "currency,day,rate\nUSD,2009-01-03,1\n",
        ]
        import_history(self.db, self.csv, *self.args, CONVENTION)
        for text in bad:
            with self.subTest(text=text), self.assertRaises(ValueError):
                import_history(self.db, text, "other", self.args[1], self.args[2], CONVENTION)
        self.assertEqual(self.db.execute("SELECT count(*) FROM history_series").fetchone()[0], 1)
        with self.assertRaises(ValueError):
            preview_history(self.csv, *self.args, "Pacific close")
        with self.assertRaises(ValueError):
            preview_history(self.csv, "manual", self.args[1], self.args[2], CONVENTION)

    def test_selected_series_missing_day_and_manual_override(self):
        series = (self.args[0], "USD", CONVENTION)
        import_history(self.db, self.csv, *self.args, CONVENTION)
        days = ["2009-01-03", "2009-01-04", "2009-01-05"]
        key = lambda day: ("manual", "USD", day)
        rates = effective_rates(self.db, series, days, "USD")
        self.assertEqual(rates, {key(days[0]): Decimal("0.01"), key(days[2]): Decimal("0.03")})
        import_manual_csv(self.db, "currency,day,rate\nUSD,2009-01-03,9\nUSD,2009-01-04,8\n")
        rates = effective_rates(self.db, series, days, "USD")
        self.assertEqual(rates, {key(days[0]): Decimal("9"), key(days[1]): Decimal("8"),
                                 key(days[2]): Decimal("0.03")})
        self.assertEqual(effective_rates(self.db, None, days, "USD"),
                         {key(days[0]): Decimal("9"), key(days[1]): Decimal("8")})
        with self.assertRaises(ValueError):
            effective_rates(self.db, ("another", "USD", CONVENTION), days, "USD")
        with self.assertRaises(ValueError):
            effective_rates(self.db, (self.args[0], "EUR", CONVENTION), days, "USD")
        with self.assertRaises(ValueError):
            effective_rates(self.db, (self.args[0], "USD", "Pacific close"), days, "USD")

    def test_database_failure_rolls_back_without_aborting_outer_transaction(self):
        self.db.execute("CREATE TABLE host_data (value TEXT)")
        self.db.execute("INSERT INTO host_data VALUES ('safe')")
        self.db.execute("CREATE TABLE history_daily_rates (source TEXT, currency TEXT, convention TEXT, day TEXT, rate TEXT)")
        self.db.execute("CREATE TRIGGER reject_rate BEFORE INSERT ON history_daily_rates "
                        "BEGIN SELECT RAISE(FAIL, 'reject'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            import_history(self.db, self.csv, *self.args, CONVENTION)
        self.assertIsNone(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='history_series'").fetchone())
        self.assertEqual(self.db.execute("SELECT count(*) FROM history_daily_rates").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT value FROM host_data").fetchone()[0], "safe")


if __name__ == "__main__":
    unittest.main()

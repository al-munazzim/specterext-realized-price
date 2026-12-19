"""Offline validation and atomic full-series replacement; no HTTP in these tests."""
import sqlite3
import unittest
from datetime import date
from decimal import Decimal

from al_munazzim.specterext.realized_price.coinmetrics_series import (
    SERIES, parse_csv, preview_update, apply_update,
)
from al_munazzim.specterext.realized_price.history_import import effective_rates
from al_munazzim.specterext.realized_price.manual_store import import_manual_csv


def csv(*rows):
    return 'time,PriceUSD\n' + ''.join(f'{day},{rate}\n' for day, rate in rows)


BASE = csv(('2010-07-18', '1'), ('2010-07-19', '2'), ('2010-07-20', '3'))
REVISED = csv(('2010-07-18', '1'), ('2010-07-19', '4'), ('2010-07-20', '3'), ('2010-07-21', '5'))
TODAY = date(2010, 7, 22)


class CoinMetricsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')

    def tearDown(self):
        self.db.close()

    def test_strict_full_csv_validation(self):
        self.assertEqual(len(parse_csv(REVISED, today=TODAY)), 4)
        invalid = [
            BASE.replace('time,PriceUSD', 'date,PriceUSD'),
            BASE.replace('2010-07-19,2\n', ''),
            BASE.replace('2010-07-20,3\n', '2010-07-19,3\n'),
            BASE.replace('2010-07-20,3\n', '2010-07-18,3\n'),
            BASE.replace('2010-07-20,3\n', '2010-07-22,3\n'),
            BASE.replace('2010-07-20,3\n', '2010-07-20,NaN\n'),
            BASE.replace('2010-07-20,3\n', '2010-07-20,0\n'),
            BASE.replace('2010-07-20,3\n', '2010-07-20,3,extra\n'),
            BASE.replace('2010-07-18,1\n', ''),
            'time,PriceUSD\n',
            BASE + 'x' * (8 * 1024 * 1024),
        ]
        for text in invalid:
            with self.subTest(text=text[:70]), self.assertRaises(ValueError):
                parse_csv(text, today=TODAY)
        with self.assertRaises(ValueError):
            parse_csv(BASE, today=date(2010, 7, 25))  # latest is >3 completed days behind

    def test_full_diff_noop_revision_and_manual_override(self):
        initial = preview_update(self.db, BASE, today=TODAY)
        self.assertEqual((initial.added, initial.changed, initial.removed, initial.unchanged), (3, 0, 0, 0))
        self.assertTrue(apply_update(self.db, BASE, initial.digest, today=TODAY))
        self.assertEqual(preview_update(self.db, BASE, today=TODAY).unchanged, 3)
        self.assertFalse(apply_update(self.db, BASE, preview_update(self.db, BASE, today=TODAY).digest, today=TODAY))
        import_manual_csv(self.db, 'currency,day,rate\nUSD,2010-07-19,9\n')
        new = preview_update(self.db, REVISED, today=TODAY)
        self.assertEqual((new.added, new.changed, new.removed, new.unchanged), (1, 1, 0, 2))
        self.assertTrue(apply_update(self.db, REVISED, new.digest, today=TODAY))
        key = ('manual', 'USD', '2010-07-19')
        self.assertEqual(effective_rates(self.db, SERIES, ['2010-07-19'], 'USD')[key], Decimal('9'))
        self.assertEqual(effective_rates(self.db, SERIES, ['2010-07-19'], 'USD', include_manual=False)[key], Decimal('4'))

    def test_fresh_truncated_publisher_response_keeps_last_known_day(self):
        initial = preview_update(self.db, BASE, today=TODAY)
        apply_update(self.db, BASE, initial.digest, today=TODAY)
        short = csv(('2010-07-18', '1'), ('2010-07-19', '2'))
        self.assertEqual(len(parse_csv(short, today=TODAY)), 2)  # independently fresh
        with self.assertRaisesRegex(ValueError, 'stored last day'):
            preview_update(self.db, short, today=TODAY)
        with self.assertRaisesRegex(ValueError, 'stored last day'):
            apply_update(self.db, short, initial.digest, today=TODAY)
        self.assertEqual(preview_update(self.db, BASE, today=TODAY).unchanged, 3)
        self.assertEqual(effective_rates(self.db, SERIES, ['2010-07-20'], 'USD', include_manual=False)
                         [('manual', 'USD', '2010-07-20')], Decimal('3'))

    def test_stale_preview_and_failed_write_keep_last_good(self):
        first = preview_update(self.db, BASE, today=TODAY)
        apply_update(self.db, BASE, first.digest, today=TODAY)
        new = preview_update(self.db, REVISED, today=TODAY)
        with self.assertRaises(ValueError):
            apply_update(self.db, REVISED, 'wrong digest', today=TODAY)
        self.db.execute("CREATE TRIGGER reject_update BEFORE INSERT ON history_daily_rates "
                        "WHEN NEW.day='2010-07-21' BEGIN SELECT RAISE(FAIL, 'write failed'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            apply_update(self.db, REVISED, new.digest, today=TODAY)
        self.assertEqual(preview_update(self.db, BASE, today=TODAY).unchanged, 3)
        self.db.execute('DROP TRIGGER reject_update')
        apply_update(self.db, REVISED, new.digest, today=TODAY)
        with self.assertRaises(ValueError):
            apply_update(self.db, BASE, first.digest, today=TODAY)  # old base fingerprint


if __name__ == '__main__':
    unittest.main()

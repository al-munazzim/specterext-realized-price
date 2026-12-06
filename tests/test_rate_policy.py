import unittest
from decimal import Decimal
from typing import Any, cast

from al_munazzim.specterext.realized_price.rate_policy import manual_rates, utc_day


class ExplodingCache(dict):
    def get(self, key, default=None):
        raise AssertionError("disabled display accessed price cache")


class RatePolicyTests(unittest.TestCase):
    def test_disabled_does_not_read_cache_or_validate_timestamp(self):
        self.assertEqual(manual_rates([0, None, -1], "USD", ExplodingCache()), (None, None, None))

    def test_utc_boundary_and_repeated_day_cache_key(self):
        rates = {("manual", "USD", "1970-01-01"): Decimal("100"),
                 ("manual", "USD", "1970-01-02"): Decimal("200")}
        self.assertEqual(manual_rates([0, 86399, 86400, None], "usd", rates, display_enabled=True),
                         (Decimal("100"), Decimal("100"), Decimal("200"), None))
        self.assertEqual(utc_day(86400), "1970-01-02")

    def test_currency_source_and_missing_date_are_isolated(self):
        rates = {("manual", "USD", "1970-01-01"): Decimal("100"),
                 ("other", "EUR", "1970-01-01"): Decimal("999")}
        self.assertEqual(manual_rates([0, 86400], "EUR", rates, display_enabled=True), (None, None))
        self.assertEqual(manual_rates([0, 86400], "USD", rates, display_enabled=True), (Decimal("100"), None))

    def test_regtest_never_invents_rates(self):
        self.assertEqual(manual_rates([0, None], "EUR", {}, display_enabled=True, network="regtest"),
                         (None, None))
        self.assertEqual(manual_rates([0], "EUR", {("manual", "EUR", "1970-01-01"): Decimal("3")},
                                      display_enabled=True, network="regtest"), (Decimal("3"),))

    def test_bad_inputs(self):
        for timestamp in (-1, 1.1, True, 10**30):
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                manual_rates([cast(Any, timestamp)], "USD", {}, display_enabled=True)
        for currency in ("US", "ÜSD", "123"):
            with self.subTest(currency=currency), self.assertRaises(ValueError):
                manual_rates([], currency, {}, display_enabled=True)
        for rate in (Decimal("NaN"), Decimal("Infinity"), Decimal("-1"), 4.2):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                manual_rates([0], "USD", {("manual", "USD", "1970-01-01"): cast(Any, rate)}, display_enabled=True)
        with self.assertRaises(ValueError):
            manual_rates([0], "USD", {}, display_enabled=True, network="liquid")


if __name__ == "__main__":
    unittest.main()

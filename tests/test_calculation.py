import unittest
from decimal import Decimal

from al_munazzim.specterext.realized_price.calculation import UtxoRate, calculate


def output(txid, sat, rate=None, confirmed=True, wallet="wallet"):
    return UtxoRate(wallet, txid, 0, sat, confirmed, rate)


class CalculationTests(unittest.TestCase):
    def test_weighted_price_and_exact_output_values(self):
        result = calculate([
            output("a", 100_000_000, Decimal("10000")),
            output("b", 300_000_000, Decimal("20000")),
        ], "usd")
        self.assertEqual(result.per_utxo_value, (Decimal("10000"), Decimal("60000")))
        self.assertEqual(result.partial_realized_value, Decimal("70000"))
        self.assertEqual(result.realized_price, Decimal("17500"))
        self.assertEqual(result.coverage, Decimal(1))
        self.assertEqual(result.currency, "USD")

    def test_change_is_valued_at_its_own_output_rate(self):
        result = calculate([output("change", 50_000_000, Decimal("42000"))], "EUR")
        self.assertEqual(result.realized_price, Decimal("42000"))
        self.assertEqual(result.partial_realized_value, Decimal("21000"))

    def test_missing_rate_does_not_make_complete_average(self):
        result = calculate([
            output("a", 100_000_000, Decimal("10000")),
            output("b", 300_000_000),
        ], "USD")
        self.assertEqual(result.partial_realized_price, Decimal("10000"))
        self.assertEqual(result.partial_realized_value, Decimal("10000"))
        self.assertIsNone(result.realized_price)
        self.assertEqual(result.coverage, Decimal("0.25"))
        self.assertEqual(result.missing_btc, Decimal(3))
        self.assertEqual(result.per_utxo_value, (Decimal("10000"), None))

    def test_pending_never_valued_even_with_rate(self):
        result = calculate([output("pending", 50_000_000, Decimal("10000"), False)], "USD")
        self.assertEqual(result.total_btc, Decimal("0.5"))
        self.assertEqual(result.pending_btc, Decimal("0.5"))
        self.assertIsNone(result.coverage)
        self.assertIsNone(result.realized_price)
        self.assertEqual(result.per_utxo_value, (None,))

    def test_pending_prevents_complete_wallet_price(self):
        result = calculate([
            output("confirmed", 100_000_000, Decimal("10000")),
            output("pending", 100_000_000, None, False),
        ], "USD")
        self.assertEqual(result.coverage, Decimal(1))
        self.assertIsNone(result.realized_price)

    def test_empty_and_no_valued(self):
        empty = calculate([], "USD")
        self.assertIsNone(empty.coverage)
        self.assertIsNone(empty.partial_realized_price)
        self.assertIsNone(empty.realized_price)
        missing = calculate([output("a", 1)], "USD")
        self.assertEqual(missing.coverage, Decimal(0))
        self.assertIsNone(missing.partial_realized_price)

    def test_exact_satoshi_and_unrounded_decimal(self):
        result = calculate([output("a", 1, Decimal("12345.67"))], "USD")
        self.assertEqual(result.partial_realized_value, Decimal("0.0001234567"))
        self.assertEqual(result.realized_price, Decimal("12345.67"))

    def test_same_txid_in_different_wallet_is_allowed(self):
        result = calculate([output("a", 1, Decimal(1)), output("a", 1, Decimal(1), wallet="other")], "USD")
        self.assertEqual(result.valued_btc, Decimal("0.00000002"))

    def test_invalid_inputs_are_rejected(self):
        a = output("a", 1, Decimal(1))
        cases = [
            [a, a], [output("a", 0)], [output("a", True)],
            [output("a", 1, float("nan"))], [output("a", 1, Decimal("NaN"))],
            [output("a", 1, Decimal("-1"))],
            [UtxoRate("wallet", "a", -1, 1, True)],
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                calculate(case, "USD")
        with self.assertRaises(ValueError):
            calculate([], "US Dollars")

    def test_snapshot_recomputed_after_spend_and_confirmation(self):
        before = calculate([output("old", 100_000_000, Decimal("10000")), output("new", 50_000_000, None, False)], "USD")
        after = calculate([output("new", 50_000_000, Decimal("40000"))], "USD")
        self.assertIsNone(before.realized_price)
        self.assertEqual(after.realized_price, Decimal("40000"))
        self.assertEqual(after.total_btc, Decimal("0.5"))


if __name__ == "__main__":
    unittest.main()

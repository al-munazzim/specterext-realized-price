import sqlite3
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

from al_munazzim.specterext.realized_price.bitstamp_series import missing_days, store_candles
from al_munazzim.specterext.realized_price.bitstamp_transport import fetch_missing, PAGE_DAYS, URL


def candle(day, close="42000.01"):
    return {"timestamp": str(int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())),
            "close": close}


class FakeResponse:
    def __init__(self, candles=(), status_error=None):
        self.candles = candles
        self.status_error = status_error

    def raise_for_status(self):
        if self.status_error:
            raise self.status_error

    def json(self):
        return {"data": {"ohlc": self.candles}}


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.session = Mock()
        self.session.proxies = {}
        self.now = datetime(2026, 12, 7, tzinfo=timezone.utc)

    def tearDown(self):
        self.conn.close()

    def run_fetch(self, first="2024-01-01", last="2024-01-04", **kwargs):
        return fetch_missing(self.conn, first, last, network_consent=True,
                             session=self.session, tor_required=False,
                             sleep=lambda _: None, now=self.now, **kwargs)

    def test_no_consent_no_network_and_tor_fail_closed(self):
        with self.assertRaises(PermissionError):
            fetch_missing(self.conn, "2024-01-01", "2024-01-04",
                          network_consent=False, session=self.session, tor_required=False)
        with self.assertRaises(PermissionError):
            fetch_missing(self.conn, "2024-01-01", "2024-01-04",
                          network_consent=True, session=self.session, tor_required=True)
        self.session.proxies = {"https": "socks5://127.0.0.1:9050"}
        with self.assertRaises(PermissionError):
            fetch_missing(self.conn, "2024-01-01", "2024-01-04",
                          network_consent=True, session=self.session, tor_required=True)
        self.session.get.assert_not_called()
        self.session.proxies = {"https": "socks5h://127.0.0.1:9050"}
        self.session.get.return_value = FakeResponse([candle("2024-01-01")])
        self.assertEqual(fetch_missing(self.conn, "2024-01-01", "2024-01-01",
                         network_consent=True, session=self.session, tor_required=True,
                         now=self.now), ())
        self.assertEqual(self.session.get.call_args.kwargs["proxies"],
                         {"https": "socks5h://127.0.0.1:9050"})

    def test_interior_gaps_and_wallet_free_params(self):
        store_candles(self.conn, {"2024-01-02": "40000", "2024-01-04": "44000"})
        self.session.get.side_effect = [FakeResponse([candle("2024-01-01")]), FakeResponse([])]
        self.assertEqual(self.run_fetch(), ("2024-01-03",))
        self.assertEqual(missing_days(self.conn, "2024-01-01", "2024-01-04"), ("2024-01-03",))
        args, kwargs = self.session.get.call_args
        self.assertEqual(args, (URL,))
        self.assertEqual(kwargs["params"]["limit"], 1)
        self.assertEqual(kwargs["timeout"], 15)
        self.assertEqual(set(kwargs["params"]), {"step", "limit", "start", "end", "exclude_current_candle"})

    def test_pagination_across_full_calendar_and_atomic_outage(self):
        self.session.get.side_effect = lambda _, *, params, timeout: FakeResponse([
            {"timestamp": str(params["start"]), "close": "123.45"}])
        gap = self.run_fetch("2024-01-01", "2025-06-01")
        self.assertTrue(gap)
        self.assertEqual(self.session.get.call_count, 2)
        self.assertEqual(self.session.get.call_args_list[0].kwargs["params"]["limit"], PAGE_DAYS)
        self.assertEqual(missing_days(self.conn, "2024-01-01", "2024-01-01"), ())
        conn = sqlite3.connect(":memory:")
        self.session.get.reset_mock()
        self.session.get.side_effect = [FakeResponse([candle("2024-01-01")]), TimeoutError("offline")]
        with self.assertRaises(TimeoutError):
            fetch_missing(conn, "2024-01-01", "2025-06-01", network_consent=True,
                          session=self.session, tor_required=False, sleep=lambda _: None, now=self.now)
        self.assertEqual(missing_days(conn, "2024-01-01", "2024-01-01"), ("2024-01-01",))
        conn.close()

    def test_http_errors_invalid_and_duplicate_rollback(self):
        for error in (RuntimeError("429"), RuntimeError("503")):
            self.session.get.return_value = FakeResponse(status_error=error)
            with self.assertRaises(RuntimeError):
                self.run_fetch()
        for candles in ([candle("2024-01-01", "NaN")],
                        [candle("2024-01-01"), candle("2024-01-01")],
                        [candle("2024-01-05")],
                        [{"timestamp": "1704067201", "close": "1"}]):
            self.session.get.return_value = FakeResponse(candles)
            with self.assertRaises(ValueError):
                self.run_fetch()
        self.assertEqual(missing_days(self.conn, "2024-01-01", "2024-01-04"),
                         ("2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"))
        self.session.get.assert_called()
        with self.assertRaises(ValueError):
            self.run_fetch("2026-12-07", "2026-12-07")


if __name__ == "__main__":
    unittest.main()

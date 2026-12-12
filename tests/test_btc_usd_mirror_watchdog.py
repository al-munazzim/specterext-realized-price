import importlib.util
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "btc_watchdog", Path(__file__).resolve().parents[1] / "scripts" / "check_btc_usd_mirror.py")
assert spec is not None and spec.loader is not None
watchdog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watchdog)
NOW = datetime(2026, 12, 13, 18, tzinfo=timezone.utc)


def fixture(*, event="schedule", conclusion="success", run_day="2026-12-13",
            latest="2026-12-12", header="time,PriceUSD"):
    runs = {"workflow_runs": [{"event": event, "conclusion": conclusion,
                               "created_at": run_day + "T13:17:00Z", "id": 123}]}
    csv_bytes = f"{header}\n2026-12-11,4\n{latest},5\n".encode()
    return lambda url, limit: json.dumps(runs).encode() if url == watchdog.RUNS_URL else csv_bytes


class MirrorWatchdogTests(unittest.TestCase):
    def test_fresh_scheduled_run(self):
        self.assertIn("2026-12-12", watchdog.check(NOW, fixture()))

    def test_manual_run_does_not_count(self):
        with self.assertRaisesRegex(ValueError, "no successful schedule"):
            watchdog.check(NOW, fixture(event="workflow_dispatch"))

    def test_failed_or_missing_run(self):
        for conclusion, day in [("failure", "2026-12-13"), ("success", "2026-12-12")]:
            with self.subTest(conclusion=conclusion, day=day):
                with self.assertRaisesRegex(ValueError, "no successful schedule"):
                    watchdog.check(NOW, fixture(conclusion=conclusion, run_day=day))

    def test_stale_and_future_csv(self):
        for day in ("2026-12-11", "2026-12-13"):
            with self.subTest(day=day):
                with self.assertRaisesRegex(ValueError, "Pages latest day"):
                    watchdog.check(NOW, fixture(latest=day))

    def test_invalid_csv(self):
        with self.assertRaisesRegex(ValueError, "header"):
            watchdog.check(NOW, fixture(header="bad,columns"))

    def test_reject_early_execution(self):
        with self.assertRaisesRegex(ValueError, "after 17"):
            watchdog.check(datetime(2026, 12, 13, 14, tzinfo=timezone.utc), fixture())


if __name__ == "__main__":
    unittest.main()

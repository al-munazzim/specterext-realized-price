"""Independent, read-only check of the Coin Metrics BTC/USD Pages mirror.

Exit nonzero if today's successful *scheduled* publisher run is absent or
Pages has not advanced to yesterday's completed UTC day. Run after 17:30 UTC.
"""

import csv
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

RUNS_URL = ("https://api.github.com/repos/al-munazzim/btc-usd-data/actions/"
            "workflows/update-btc-price.yml/runs?event=schedule&per_page=10")
CSV_URL = "https://al-munazzim.github.io/btc-usd-data/btc-usd.csv"
MAX_CSV_BYTES = 1_000_000


def fetch(url, limit):
    with urlopen(Request(url, headers={"User-Agent": "btc-usd-mirror-watchdog",
                                       "Accept": "application/vnd.github+json"}), timeout=20) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"oversized response: {url}")
    return data


def check(now, fetcher=fetch):
    if now.tzinfo is None:
        raise ValueError("now must be timezone aware")
    today = now.astimezone(timezone.utc).date()
    if now.astimezone(timezone.utc).hour < 17:
        raise ValueError("run after 17:00 UTC to allow the 13:17 schedule to complete")
    runs = json.loads(fetcher(RUNS_URL, 250_000))["workflow_runs"]
    today_runs = [run for run in runs
                  if run.get("event") == "schedule"
                  and datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")).date() == today]
    if not any(run.get("conclusion") == "success" for run in today_runs):
        raise ValueError(f"no successful schedule run on {today}: "
                         f"{[(r.get('id'), r.get('status'), r.get('conclusion')) for r in today_runs]}")
    rows = csv.reader(io.StringIO(fetcher(CSV_URL, MAX_CSV_BYTES).decode("utf-8-sig")))
    if next(rows, None) != ["time", "PriceUSD"]:
        raise ValueError("unexpected Pages CSV header")
    last = None
    for row in rows:
        if len(row) != 2:
            raise ValueError("malformed Pages CSV row")
        last = row
    if last is None:
        raise ValueError("empty Pages CSV")
    latest = datetime.strptime(last[0], "%Y-%m-%d").date()
    expected = today - timedelta(days=1)
    if latest != expected:
        raise ValueError(f"Pages latest day {latest}, expected {expected}")
    return f"OK: scheduled run and Pages latest day {latest}"


if __name__ == "__main__":
    try:
        print(check(datetime.now(timezone.utc)))
    except (ValueError, KeyError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"ALARM: {exc}", file=sys.stderr)
        sys.exit(1)

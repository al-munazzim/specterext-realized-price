# Live Bitstamp calendar probe (2026-12-07)

Scope: a deliberately chosen, wallet-independent BTC/USD historical span, **2024-01-01 through 2024-01-03 inclusive**. No account, wallet, address, txid or UTXO date was sent. This was an ordinary direct network request from a test host, **not** a consented Specter UI request or Tor test; nothing was written to a user's Specter data directory. No price data is bundled with the extension.

A direct HTTPS GET to `https://www.bitstamp.net/api/v2/ohlc/btcusd/` with `step=86400`, `limit=3`, `start=1704067200`, `end=1704240000`, `exclude_current_candle=true` returned HTTP 200 and exactly these three UTC-midnight-labeled candles:

- 2024-01-01T00:00:00Z: close `44187.00`
- 2024-01-02T00:00:00Z: close `44970.00`
- 2024-01-03T00:00:00Z: close `42865.00`

A separate real HTTPS call through the current `fetch_missing` adapter, using `requests.Session()`, explicit network consent and an in-memory SQLite ledger, returned no remaining gaps. The ledger had three rows for the same dates and closes, with source `bitstamp:btcusd:ohlc` and its own *boundary-unverified* convention. `missing_days` then returned an empty tuple. The adapter therefore covered this chosen span in this run; it did **not** establish Bitstamp's earliest available date, arbitrary-span completeness, stable historical data, or whether the timestamp labels an opening or closing boundary. Do not equate this provider-owned series to an imported UTC-close series or automatically use it for wallet valuation.

The host had no working local Tor service (`tor` command absent, `tor`/`tor@default` inactive, and no SOCKS listener on 9050/9150). Thus successful Specter only-Tor egress through a real proxy remains **unverified**. Earlier [instrumented regtest browser smoke](regtest-pr21-browser-smoke-2026-12-07.md) checked only fail-closed behavior with a missing SOCKS5h proxy, not actual routing. Next verification should use a functioning local Tor SOCKS5h proxy and a consented, user-entered historical span, while observing outbound routing and ensuring no fallback to clearnet.

Run against merged PR #21 (`6f3b83c1e28c1a619f5f37adad0d013fe6c24bb1`). `PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_bitstamp*.py' -v`: seven tests passed. A first test invocation without `PYTHONPATH=src` failed at import (`ModuleNotFoundError: al_munazzim`); this was an environment invocation error, not a failing test assertion.

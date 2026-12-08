# Bitstamp candle boundary and valuation decision (2026-12-08)

For [#1](https://github.com/al-munazzim/specterext-realized-price/issues/1): read-only, wallet-independent BTC/USD checks. No change to network consent, data model, valuation selector or user data. All prices below are *observed provider responses*, not a bundled dataset or a guarantee of future behavior.

## Documented contract versus observation

[Bitstamp's public OHLC API](https://www.bitstamp.net/api/#tag/Market-info/operation/GetOHLCData) calls the endpoint OHLC (Open High Low Close), permits `step=60` and `step=86400`, accepts Unix `start`/`end` and `limit=1..1000`, and says `exclude_current_candle=true` excludes the open candle. The published endpoint description does **not** explicitly promise that a daily candle's `timestamp` denotes the UTC opening boundary, identify the included/excluded endpoints of a daily interval, or define `close` as a specific last-trade/last-minute price. Thus `step=86400` and a midnight label alone are not a contract for an imported UTC-daily-close series.

Independent Python `datetime.fromtimestamp(..., timezone.utc)` conversion identifies `1796428800` as 2026-12-05 00:00 UTC, `1796515140` as 2026-12-05 23:59 UTC and `1796515200` as 2026-12-06 00:00 UTC. Direct HTTPS requests to `https://www.bitstamp.net/api/v2/ohlc/btcusd/` with `exclude_current_candle=true` returned HTTP 200 on this run:

- `step=86400&limit=3&end=1796515200`: daily label `1796428800` close `43025.04`, next label `1796515200` close `46405.63`.
- `step=60&limit=4&end=1796515260`: minute label `1796515140` (23:59 UTC) close `43025.04`, minute label `1796515200` (00:00 UTC) close `43039.03`. The previous day's daily close matches its 23:59 minute close, not the next day's 00:00 minute close.
- Separate check: `step=86400&limit=2&end=1796428800` returned daily label `1796342400` close `45413.76`; `step=60&limit=2&end=1796428740` returned the preceding 23:59 minute (`1796428740`) close `45413.76`.

These two historical boundary samples are consistent with UTC-start-labeled daily buckets and a close at the end of the labeled UTC day. They are **not independent market feeds** (both resolutions come from Bitstamp), do not establish a provider guarantee or arbitrary-day completeness, and do not establish equivalence to a user-supplied series merely labeled “UTC close” (exchange and trade/price definition also matter). No Tor egress was used in this direct probe; prior Tor exit attempts received HTTP 403 ([first](bitstamp-tor-smoke-2026-12-07.md), [second](bitstamp-second-tor-exit-2026-12-07.md)).

**Decision:** keep `bitstamp:btcusd:ohlc` as a separate, explicitly labeled boundary-unverified provider series and exclude it from the imported UTC-close wallet valuation path. Do not silently splice it into offline imports or enable provider selection from this observation. A future selection feature needs an explicit market/convention contract or deliberately user-approved separate-series semantics, coverage and manual-override rules, plus consented Tor-path verification where required. No dependency on an undocumented automatic provider match.

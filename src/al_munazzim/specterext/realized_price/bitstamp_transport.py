"""Opt-in, wallet-independent Bitstamp candle transport; no route invokes this yet.

The caller supplies Specter's requests_session(force_tor=tor_required) and a
separate explicit network-consent decision. Never pass wallet-derived bounds.
"""

from datetime import datetime, timezone
from itertools import groupby
from urllib.parse import urlparse
import time

from .bitstamp_series import missing_days, store_candles

URL = "https://www.bitstamp.net/api/v2/ohlc/btcusd/"
PAGE_DAYS = 500


def _pages(days):
    """Split sorted missing days into consecutive, bounded calendar pages."""
    from datetime import date
    for _, group in groupby(enumerate(days), lambda pair: date.fromisoformat(pair[1]).toordinal() - pair[0]):
        run = [day for _, day in group]
        for offset in range(0, len(run), PAGE_DAYS):
            yield run[offset:offset + PAGE_DAYS]


def fetch_missing(conn, first: str, last: str, *, network_consent: bool,
                  session, tor_required: bool, sleep=time.sleep,
                  now=None) -> tuple[str, ...]:
    """Fetch calendar gaps only; commit nothing if any page fails.

    Return still-missing days (the provider may lack candles). Caller owns
    consent persistence, session creation, transaction commit and UI wiring.
    No user, wallet or UTXO identifiers enter this API or any HTTP request.
    """
    if network_consent is not True:
        raise PermissionError("explicit provider network consent required")
    if session is None or not callable(getattr(session, "get", None)):
        raise ValueError("injected Specter HTTP session required")
    if not isinstance(tor_required, bool):
        raise ValueError("explicit Tor policy required")
    proxy = None
    if tor_required:
        proxy = (getattr(session, "proxies", None) or {}).get("https", "")
        parsed = urlparse(proxy)
        if parsed.scheme != "socks5h" or not parsed.hostname:
            raise PermissionError("Tor-required session must use remote-DNS SOCKS5h proxy")
    today = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    days = missing_days(conn, first, last)
    if any(day >= today.isoformat() for day in days):
        raise ValueError("current or future candle is incomplete")
    staged = {}
    for index, page in enumerate(_pages(days)):
        if index:
            sleep(0.25)
        start = int(datetime.fromisoformat(page[0]).replace(tzinfo=timezone.utc).timestamp())
        end = int(datetime.fromisoformat(page[-1]).replace(tzinfo=timezone.utc).timestamp())
        # requests' environment HTTPS_PROXY can override session.proxies.
        # Pin the checked proxy on the request so Tor-required never leaks direct.
        kwargs = {"proxies": {"https": proxy}} if tor_required else {}
        response = session.get(URL, params={"step": 86400, "limit": len(page),
                                            "start": start, "end": end,
                                            "exclude_current_candle": "true"}, timeout=15, **kwargs)
        response.raise_for_status()  # includes 429 and 5xx; no partial writes
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            raise ValueError("invalid Bitstamp response")
        candles = payload["data"].get("ohlc")
        if not isinstance(candles, list):
            raise ValueError("invalid Bitstamp candles")
        allowed = set(page)
        for candle in candles:
            if not isinstance(candle, dict) or not isinstance(candle.get("timestamp"), str):
                raise ValueError("invalid candle timestamp")
            try:
                stamp = int(candle["timestamp"])
                instant = datetime.fromtimestamp(stamp, tz=timezone.utc)
            except (ValueError, OverflowError) as exc:
                raise ValueError("invalid candle timestamp") from exc
            if instant.hour or instant.minute or instant.second or instant.microsecond:
                raise ValueError("unaligned daily candle")
            day = instant.date().isoformat()
            if day not in allowed or day in staged or day >= today.isoformat():
                raise ValueError("unexpected, duplicate or incomplete candle")
            close = candle.get("close")
            if not isinstance(close, str):
                raise ValueError("invalid candle close")
            staged[day] = close
    # One atomic store operation; store_candles validates all rates before writing.
    if staged:
        store_candles(conn, staged)
    return tuple(day for day in days if day not in staged)

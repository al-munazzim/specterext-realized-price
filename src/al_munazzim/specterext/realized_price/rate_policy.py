"""Offline-only daily historical-rate policy; no wallet identifiers or I/O.

This is not wired into the extension UI. A caller supplies confirmed block times
and a local, manually curated rate mapping; absent dates remain missing.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Mapping, Optional, Sequence, Tuple

RateKey = Tuple[str, str, str]  # (source, currency, UTC YYYY-MM-DD)
MANUAL_SOURCE = "manual"


def utc_day(block_timestamp: int) -> str:
    """Use confirmed block time (Unix seconds), not first-seen transaction time."""
    if type(block_timestamp) is not int or block_timestamp < 0:
        raise ValueError("confirmed block timestamp must be nonnegative integer seconds")
    try:
        return datetime.fromtimestamp(block_timestamp, timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError("invalid confirmed block timestamp") from exc


def manual_rates(
    block_timestamps: Sequence[Optional[int]],
    currency: str,
    daily_cache: Mapping[RateKey, Decimal],
    *,
    display_enabled: bool = False,
    network: str = "mainnet",
) -> Tuple[Optional[Decimal], ...]:
    """Return per-output rates only when display is explicitly enabled.

    ``None`` timestamp denotes a pending output; never infer its creation day.
    No request, wallet ID, txid or address is accepted or sent anywhere. The
    cache is caller-owned: persisted rates must be keyed by source/currency/day.
    All networks use manual data only; regtest has no automatic fiat history.
    """
    if not isinstance(display_enabled, bool):
        raise ValueError("display_enabled must be bool")
    if not isinstance(currency, str) or len(currency) != 3 or not currency.isascii() or not currency.isalpha():
        raise ValueError("currency must be three ASCII letters")
    if network not in ("mainnet", "testnet", "signet", "regtest"):
        raise ValueError("unsupported Bitcoin network")
    if not display_enabled:
        return tuple(None for _ in block_timestamps)
    results = []
    for timestamp in block_timestamps:
        if timestamp is None:
            results.append(None)
            continue
        key = (MANUAL_SOURCE, currency.upper(), utc_day(timestamp))
        rate = daily_cache.get(key)
        if rate is not None and (not isinstance(rate, Decimal) or not rate.is_finite() or rate < 0):
            raise ValueError("manual rate must be a nonnegative finite Decimal")
        results.append(rate)
    return tuple(results)

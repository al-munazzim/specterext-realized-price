"""Read-only Specter UTXO adapter; no price-provider calls or persistence."""

from decimal import Decimal

from .calculation import SATS_PER_BTC, UtxoRate, calculate
from .rate_policy import manual_rates, utc_day


def snapshot(wallet_alias, utxos, daily_rates, *, enabled=False, network="mainnet", currency="USD"):
    """Value the complete wallet.full_utxo snapshot against local UTC block-day rates.

    Never use transaction receive time for a confirmed output. A confirmed output
    lacking blocktime is treated as missing, rather than valued with a guessed day.
    """
    rows = []
    timestamps = []
    for output in utxos:
        amount = Decimal(str(output["amount"])) * SATS_PER_BTC
        if not amount.is_finite() or amount != amount.to_integral_value():
            raise ValueError("UTXO amount is not exact satoshis")
        confirmed = output.get("confirmations", 0) > 0
        blocktime = output.get("blocktime") if confirmed else None
        if type(blocktime) is not int or blocktime < 0:
            blocktime = None
        rows.append((output, int(amount), confirmed))
        timestamps.append(blocktime)
    rates = manual_rates(timestamps, currency, daily_rates, display_enabled=enabled, network=network)
    inputs = [
        UtxoRate(wallet_alias, output["txid"], output["vout"], amount, confirmed, rate)
        for (output, amount, confirmed), rate in zip(rows, rates)
    ]
    result = calculate(inputs, currency)
    details = [
        {"txid": output["txid"], "vout": output["vout"],
         "amount_btc": Decimal(amount) / SATS_PER_BTC, "locked": bool(output.get("locked")),
         "day": utc_day(timestamp) if timestamp is not None else None,
         "status": "pending" if not confirmed else ("valued" if rate is not None else "rate unavailable"),
         "rate": rate, "value": value}
        for (output, amount, confirmed), timestamp, rate, value in
        zip(rows, timestamps, rates, result.per_utxo_value)
    ]
    return result, details

"""Pure, offline Bitcoin UTXO realized-price calculations (not tax cost basis).

Callers must supply the historical fiat rate per BTC for each confirmed output.
No network calls, Specter integration, or persistence occur in this module.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional, Sequence, Tuple

SATS_PER_BTC = Decimal(100_000_000)


@dataclass(frozen=True)
class UtxoRate:
    wallet_alias: str
    txid: str
    vout: int
    amount_sat: int
    confirmed: bool
    rate_per_btc: Optional[Decimal] = None


@dataclass(frozen=True)
class WalletResult:
    currency: str
    total_btc: Decimal  # all unspent outputs, including pending and locked outputs
    confirmed_btc: Decimal
    pending_btc: Decimal
    valued_btc: Decimal
    missing_btc: Decimal
    coverage: Optional[Decimal]  # valued / confirmed; None for no confirmed BTC
    partial_realized_value: Decimal  # sum of only known confirmed output values
    partial_realized_price: Optional[Decimal]  # weighted rate for valued outputs only
    realized_price: Optional[Decimal]  # only when ALL outputs are confirmed and valued
    per_utxo_value: Tuple[Optional[Decimal], ...]  # same order as inputs


def calculate(utxos: Sequence[UtxoRate], currency: str) -> WalletResult:
    """Aggregate a complete, unpaginated wallet UTXO snapshot.

    Locked/frozen UTXOs are included. Pending outputs are counted in total BTC
    but never valued, even if a rate was supplied. Missing rates are not zero.
    Caller must invalidate/recompute the snapshot on confirmation, spend or reorg.
    Decimal results are deliberately unrounded; formatting is a UI responsibility.
    """
    if not currency or not currency.isalpha() or len(currency) != 3:
        raise ValueError("currency must be a three-letter code")
    seen = set()
    wallet_alias = None
    total_sat = confirmed_sat = pending_sat = valued_sat = 0
    values = []
    realized_value = Decimal(0)
    for utxo in utxos:
        key = (utxo.wallet_alias, utxo.txid, utxo.vout)
        if not utxo.wallet_alias or not utxo.txid or type(utxo.vout) is not int or utxo.vout < 0:
            raise ValueError("invalid UTXO identity")
        if wallet_alias is None:
            wallet_alias = utxo.wallet_alias
        elif utxo.wallet_alias != wallet_alias:
            raise ValueError("UTXOs from different wallets cannot be aggregated")
        if key in seen:
            raise ValueError("duplicate UTXO")
        seen.add(key)
        if type(utxo.amount_sat) is not int or utxo.amount_sat <= 0:
            raise ValueError("amount_sat must be a positive integer")
        if type(utxo.confirmed) is not bool:
            raise ValueError("confirmed must be bool")
        rate = utxo.rate_per_btc
        if rate is not None and (not isinstance(rate, Decimal) or not rate.is_finite() or rate < 0):
            raise ValueError("rate_per_btc must be a nonnegative finite Decimal")
        total_sat += utxo.amount_sat
        if not utxo.confirmed:
            pending_sat += utxo.amount_sat
            values.append(None)
            continue
        confirmed_sat += utxo.amount_sat
        if rate is None:
            values.append(None)
            continue
        valued_sat += utxo.amount_sat
        value = Decimal(utxo.amount_sat) / SATS_PER_BTC * rate
        realized_value += value
        values.append(value)

    confirmed_btc = Decimal(confirmed_sat) / SATS_PER_BTC
    valued_btc = Decimal(valued_sat) / SATS_PER_BTC
    partial_price = realized_value / valued_btc if valued_sat else None
    return WalletResult(
        currency=currency.upper(),
        total_btc=Decimal(total_sat) / SATS_PER_BTC,
        confirmed_btc=confirmed_btc,
        pending_btc=Decimal(pending_sat) / SATS_PER_BTC,
        valued_btc=valued_btc,
        missing_btc=Decimal(confirmed_sat - valued_sat) / SATS_PER_BTC,
        coverage=Decimal(valued_sat) / Decimal(confirmed_sat) if confirmed_sat else None,
        partial_realized_value=realized_value,
        partial_realized_price=partial_price,
        realized_price=partial_price if confirmed_sat == valued_sat and pending_sat == 0 else None,
        per_utxo_value=tuple(values),
    )

# specterext-realized-price

Early, **offline calculation core** for the [Specter Desktop realized-price plan](https://github.com/al-munazzim/specterext-realized-price/issues/1). This is **not yet an installable Specter extension**: no Extension class, Flask routes, wallet tab, price provider, opt-in settings, caching, or regtest UI integration exist. Installing this package alone does not change Specter.

The pure module `al_munazzim.specterext.realized_price.calculation` accepts a complete, unpaginated snapshot of currently unspent Bitcoin outputs and caller-supplied historical fiat rates **per BTC**, then returns per-output realized values and a BTC-weighted wallet rate. New change outputs use their own creation rate, not the original purchase cost. This is **not tax or purchase cost basis**. No addresses, txids, wallet IDs, or keys are transmitted; the core performs no I/O.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
```

Inputs: UTXO key `(wallet_alias, txid, vout)`, strictly positive integer satoshis, confirmed flag, optional finite nonnegative `Decimal` fiat rate, and a three-letter currency code. Callers must provide the rate corresponding to the **confirmed output's block time**, not the original acquisition date. Rate source/time granularity and cache version are *not implemented yet*. The calculator does not validate provider currencies or infer a rate from a timestamp. Supply one currency per calculation and do not mix rates from different currencies. Do not feed only the currently visible UTXO table page; include locked/frozen outputs. Use individual wallet snapshots; mixed wallet aliases are rejected rather than silently aggregated. Combined-wallet semantics are undecided.

Results include all UTXO BTC, confirmed BTC, pending BTC, valued BTC, missing confirmed BTC, coverage (`valued / confirmed`), partial realized fiat value, partial BTC-weighted rate, and a **complete** wallet rate only if every output is confirmed and valued. Pending outputs are never valued; even a 100% confirmed-output coverage figure is not a full wallet figure when pending BTC exists. An empty wallet has no rate or coverage; no valued BTC has no weighted rate. None should display as “—”; partial totals must be clearly labeled and not misrepresented as complete. Values are unrounded; UI must round/display deliberately.

Rebuild from the complete current UTXO snapshot on spends, new outputs, pending→confirmed transitions, reorgs, and replaced transactions. Bitcoin only; Liquid and non-mainnet provider behavior require separate decisions. The network lookup opt-in, provider privacy/Tor behavior, authenticated UI, persistence, route/CSRF tests, packaging against a compatible Specter version, and manual regtest smoke test remain future work under issue #1.

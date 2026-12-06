# specterext-realized-price

Early **offline calculation core and read-only Specter extension shell** for the [Specter Desktop realized-price plan](https://github.com/al-munazzim/specterext-realized-price/issues/1). The `al_munazzim.specterext.realized_price.service.RealizedPriceExtension` class registers an authenticated wallet tab with a disabled, unchecked display control. **No historical rates or calculated metrics appear in Specter yet.** No provider, opt-in settings, caching, or regtest UI integration exists. This shell does not query UTXOs or send network requests.

The pure module `al_munazzim.specterext.realized_price.calculation` accepts a complete, unpaginated snapshot of currently unspent Bitcoin outputs and caller-supplied historical fiat rates **per BTC**, then returns per-output realized values and a BTC-weighted wallet rate. New change outputs use their own creation rate, not the original purchase cost. This is **not tax or purchase cost basis**. No addresses, txids, wallet IDs, or keys are transmitted; the core performs no I/O.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
```

Inputs: UTXO key `(wallet_alias, txid, vout)`, strictly positive integer satoshis, confirmed flag, optional finite nonnegative `Decimal` fiat rate, and a three-letter currency code. Callers must provide the rate corresponding to the **confirmed output's block time**, not the original acquisition date. Rate source/time granularity and cache version are *not implemented yet*. The calculator does not validate provider currencies or infer a rate from a timestamp. Supply one currency per calculation and do not mix rates from different currencies. Do not feed only the currently visible UTXO table page; include locked/frozen outputs. Use individual wallet snapshots; mixed wallet aliases are rejected rather than silently aggregated. Combined-wallet semantics are undecided.

Results include all UTXO BTC, confirmed BTC, pending BTC, valued BTC, missing confirmed BTC, coverage (`valued / confirmed`), partial realized fiat value, partial BTC-weighted rate, and a **complete** wallet rate only if every output is confirmed and valued. Pending outputs are never valued; even a 100% confirmed-output coverage figure is not a full wallet figure when pending BTC exists. An empty wallet has no rate or coverage; no valued BTC has no weighted rate. None should display as “—”; partial totals must be clearly labeled and not misrepresented as complete. Values are unrounded; UI must round/display deliberately.

Rebuild from the complete current UTXO snapshot on spends, new outputs, pending→confirmed transitions, reorgs, and replaced transactions. Bitcoin only; Liquid and non-mainnet provider behavior require separate decisions. The network lookup opt-in, provider privacy/Tor behavior, persistence, real price display, route/CSRF integration tests, and manual regtest smoke test remain future work under issue #1.

## Extension shell: local development

Target: Specter Desktop **v2.4.0** (source API inspected; no live Specter/regtest smoke test performed). Python package/namespace: `al_munazzim.specterext.realized_price`; license: MIT. Install into the **same Python environment as Specter** (do not install an untrusted extension on a wallet holding real funds):

```sh
python3 -m pip install -e .
python3 -m cryptoadvance.specter server --config DevelopmentConfig --debug
```

In Specter's development config, enable external extension discovery using `SERVICES_LOAD_FROM_CWD` or add `al_munazzim.specterext.realized_price.service` to `EXTENSION_LIST`; activate the extension in Specter's plugin chooser and open the Realized Price wallet tab. The extension has `devstatus_alpha` and will **not load at the default production threshold**; production rollout requires separate testing and an explicit maturity/threshold decision. `config.py` includes DevelopmentConfig and ProductionConfig with no provider credentials or network behavior. Activation does not enable price retrieval. The tab uses the logged-in user's wallet manager, not the global manager. See the [Specter extension guide](https://docs.specter.solutions/desktop/extensions/intro/).

Build/package verification: `python3 -m pip wheel --no-deps --wheel-dir dist .`, inspect the wheel for `service.py`, `controller.py`, `config.py` and both `.jinja` files, then `python3 -m unittest discover -s tests -v`. For an **isolated Specter v2.4.0 integration test**, install the Specter v2.4.0 source and this package into a disposable Python environment and run `SPECTER_REAL_INTEGRATION=1 python3 -m unittest discover -s tests -v`. This starts a real Specter Flask app with a temporary data directory, verifies extension discovery and wallet-tab route, unauthenticated redirect, a user-owned wallet view, and 404 for absent/foreign aliases (including JSON Accept). Specter itself redirects on missing `WalletManager.get_by_alias` and its JSON NotFound handler returns HTTP 200; the extension therefore checks the current user's aliases and returns HTTP 404 directly. The integration test uses a stub wallet, not Bitcoin Core; a **regtest UI smoke test remains required** before release. Specter also overrides the response to unsupported POST methods via its global 405 handler; the extension registers only GET routes.

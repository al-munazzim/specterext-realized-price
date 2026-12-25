# Changelog

## Unreleased — alpha

- The [Realized Price wallet tab](README.md#try-the-alpha) values current Bitcoin outputs at UTC confirmation-day USD rates. It distinguishes pending outputs, missing rates and partial totals, and shows the rate source.
- Import a local CSV offline or explicitly download and preview the full Coin Metrics history. Confirming a Coin Metrics update replaces the shared series for all accounts using it. Display and source selection are per account and wallet; manual corrections are private to the account.
- Removed the experimental Bitstamp integration. There is no migration for its unreleased data. Before replacing a test installation, [back up the shared history](docs/shared-history-restore.md) and separately preserve account rates and wallet preferences.
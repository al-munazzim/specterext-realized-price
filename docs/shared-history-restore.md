# Undo a confirmed shared update (Linux, current alpha schema)

This restores **all shared history** from one trusted snapshot, not just
Coin Metrics. Only use it if the unwanted update is the only shared change
since that snapshot. Otherwise stop: newer local imports would also be lost.
Never restore the entire Specter directory, account databases or wallet
preferences for this purpose. No automatic snapshot is created.

1. As the Specter service user, stop all Specter workers. In the Specter data
   directory enter `extensions/realized_price/manual-rates`. Check that the
   directory (0700) and regular `rates.sqlite3` (0600) belong to that user;
   reject symlinks. Use a private 0700 backup directory outside the data tree.
2. **Before updating**, run `umask 077` and then
   `sqlite3 -readonly rates.sqlite3 '.backup /private/path/before.sqlite3'`
   using a fresh absolute filename in that directory. Check owner and mode
   (0600) and require `sqlite3 -readonly /private/path/before.sqlite3 'PRAGMA integrity_check;'`
   to return only `ok`. Keep it private: even old unused tables may contain
   sensitive data. Restart Specter to perform the update.
3. **To undo**, stop all workers again. Repeat step 2 with a different name
   to preserve the current state, without restarting. Verify the trusted
   pre-update snapshot, schema version compatibility and expected date range.
   Run `sqlite3 rates.sqlite3 '.restore /private/path/before.sqlite3'`.
   Recheck ownership, mode and integrity of the restored database. On any
   error keep workers stopped. Do not copy live files or delete SQLite journals.
4. The restore also rolls back consumed confirmation nonces. Keep workers
   stopped for more than 600 seconds from shutdown so old previews expire.
   Restart, discard open previews and check the prior dates and rates in both
   accounts, including private overrides, wallet selection and display settings.

`tests/two_user_isolation_probe.py` snapshots synthetic data between requests,
exits the Specter process, restores the shared database, then starts a fresh
Specter process on the same directory. Both accounts log in again; only the
synthetic wallet fixtures are recreated. This tests application persistence,
not a service manager, real wallet loading or the 600-second expiry interval.
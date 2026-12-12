"""Private display and local series preferences."""

import os
import tempfile
import unittest
from pathlib import Path

from al_munazzim.specterext.realized_price.display_consent import (
    display_enabled, set_display_enabled, selected_series, set_selected_series,
)


class DisplayConsentTests(unittest.TestCase):
    def test_only_manual_and_imported_series_can_be_selected(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(selected_series(root, "alice", "wallet"))
            with self.assertRaises(ValueError):
                set_selected_series(root, "alice", "wallet", "bitstamp")
            self.assertFalse((Path(root) / "extensions").exists())
            self.assertIsNone(selected_series(root, "bob", "wallet"))
            set_selected_series(root, "alice", "wallet", ("own-csv", "USD", "UTC calendar-day close (source-declared)"))
            self.assertEqual(selected_series(root, "alice", "wallet"),
                             ("own-csv", "USD", "UTC calendar-day close (source-declared)"))
            set_selected_series(root, "alice", "wallet", None)
            self.assertIsNone(selected_series(root, "alice", "wallet"))

    def test_isolation_and_default_without_read_side_effects(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertFalse(display_enabled(root, "alice", "wallet"))
            self.assertFalse((Path(root) / "extensions").exists())
            set_display_enabled(root, "alice", "wallet", True)
            self.assertTrue(display_enabled(root, "alice", "wallet"))
            self.assertFalse(display_enabled(root, "bob", "wallet"))
            self.assertFalse(display_enabled(root, "alice", "other"))
            db = Path(root) / "extensions/realized_price/display-consent/consent.sqlite3"
            self.assertEqual(db.stat().st_mode & 0o077, 0)
            set_display_enabled(root, "alice", "wallet", False)
            self.assertFalse(display_enabled(root, "alice", "wallet"))
            self.assertTrue(db.exists())

    def test_rejects_public_directory_and_symlink_database(self):
        with tempfile.TemporaryDirectory() as root:
            set_display_enabled(root, "alice", "wallet", True)
            directory = Path(root) / "extensions/realized_price/display-consent"
            os.chmod(directory, 0o755)
            with self.assertRaises(OSError):
                display_enabled(root, "alice", "wallet")
            os.chmod(directory, 0o700)
            db = directory / "consent.sqlite3"
            db.rename(directory / "original.sqlite3")
            db.symlink_to(directory / "original.sqlite3")
            with self.assertRaises(OSError):
                set_display_enabled(root, "alice", "wallet", True)


if __name__ == "__main__":
    unittest.main()

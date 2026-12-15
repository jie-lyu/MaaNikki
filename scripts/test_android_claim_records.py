"""agent/android/claim_records.py's PendingRecord: the checks of a record file before it decides anything (lead 126's
audit: no test gave it a file of another account): python scripts/test_android_claim_records.py
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import claim_records  # noqa: E402
from android.account_paths import record_path  # noqa: E402

KEY, OTHER = "0123456789abcdef", "fedcba9876543210"  # made-up account keys (never derived from a UID here)
BROKEN = "记录坏了"


class AccountTests(unittest.TestCase):
    def record(self, root, account):
        path = record_path(root, KEY, "pending.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": account,
                                    "pending": {"gift": {"sent_at": "2026-12-14T00:00:00+00:00"}}}), encoding="utf-8")
        return claim_records.PendingRecord(root, SimpleNamespace(key=KEY), "pending.json", {"gift"}, BROKEN)

    def test_a_file_in_this_accounts_folder_naming_another_account_is_broken(self):
        """The file's own "account" must be the binding's key: one naming another account raises RecordError with
        the fixed message (so the tap it would decide is not sent), and keys() never returns its entries."""
        with tempfile.TemporaryDirectory() as root:
            record = self.record(root, OTHER)
            with self.assertRaises(claim_records.RecordError) as caught:
                record.keys()
            self.assertEqual(str(caught.exception), BROKEN)

    def test_the_same_file_naming_this_account_is_read(self):
        """Control: with its own key the same file is read, so the refusal above is the account's."""
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.record(root, KEY).keys(), {"gift"})


if __name__ == "__main__":
    unittest.main()

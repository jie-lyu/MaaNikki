"""The copy of the old runner's per-account records (scripts/android/migrate_runner_records.py), on synthetic trees
only: python scripts/test_android_record_migration.py
"""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import migrate_runner_records as migration  # noqa: E402
from android import device  # noqa: E402

KEY = "0123456789abcdef"  # a made-up account key (the real ones are under the old .build/, never read here)


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def old_tree(root: Path) -> None:
    """A runner data root as the old stack leaves it: records, and what must never be copied."""
    write(root / "config/android/accounts" / KEY / "daily_pending.json", b'{"pending": {}}\n')
    write(root / "config/android/accounts" / KEY / "redeem_codes.json", '{"used": ["码"]}\n'.encode("utf-8"))
    write(root / "config/android/accounts" / KEY / "redeem_codes.lock", b"")  # a record's lock: left out
    write(root / "config/android/monthly_layer_tap.json", b"{}\n")
    write(root / "config/android/bell_attempts.json", b"{}\n")  # kept before the per-account split: left out
    write(root / "config/android-input/touch.json", b"{}")
    write(root / "config/android-input/owner.lock", b"")
    write(root / "logs/android-input.jsonl", b"{}\n")
    write(root / "debug/on_error/frame.png", b"not an image")
    write(root / "config/other.json", b"{}")


def fake_lock(taken):
    def take(path):
        taken.append(path)
        return SimpleNamespace(close=lambda: taken.append("closed"))
    return take


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()  # macOS: /var is a link to /private/var
        self.old, self.new = self.base / "old", self.base / "new"
        old_tree(self.old)

    def files(self, root: Path) -> dict:
        return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}

    def test_only_the_records_are_copied_byte_for_byte_under_the_destination_lock(self):
        before = self.files(self.old)
        taken = []
        result = migration.migrate(self.old, self.new, take_lock=fake_lock(taken))
        self.assertEqual(result, {"copied": 3, "identical": 0, "locks_left": 1, "legacy_left": 1})
        self.assertEqual(self.files(self.old), before)  # the source is only read
        copied = self.files(self.new)
        self.assertEqual(sorted(copied), ["config/android/accounts/" + KEY + "/daily_pending.json",
                                          "config/android/accounts/" + KEY + "/redeem_codes.json",
                                          "config/android/monthly_layer_tap.json"])
        self.assertTrue(all(copied[name] == before[name] for name in copied))
        self.assertEqual(taken, [self.new.joinpath(*device.ANDROID_INPUT_DIR, device.OWNER_LOCK), "closed"])
        self.assertEqual((migration.RECORDS, migration.INPUT_DIR), (device.ANDROID_CONFIG_DIR, device.ANDROID_INPUT_DIR))
        # Run again: everything is already there with the same bytes; nothing is written.
        self.assertEqual(migration.migrate(self.old, self.new, take_lock=fake_lock([])),
                         {"copied": 0, "identical": 3, "locks_left": 1, "legacy_left": 1})

    def test_a_different_destination_record_refuses_the_whole_copy(self):
        write(self.new / "config/android/monthly_layer_tap.json", b'{"newer": true}\n')
        with self.assertRaises(migration.MigrationError):
            migration.migrate(self.old, self.new, take_lock=fake_lock([]))
        self.assertEqual(self.files(self.new), {"config/android/monthly_layer_tap.json": b'{"newer": true}\n'})

    @unittest.skipIf(os.name == "nt", "creating a link needs a privilege on Windows")
    def test_a_link_in_the_source_refuses_the_whole_copy(self):
        (self.old / "config/android/accounts" / KEY / "monthly_pending.json").symlink_to(self.old / "config/other.json")
        with self.assertRaises(migration.MigrationError):
            migration.migrate(self.old, self.new, take_lock=fake_lock([]))
        self.assertFalse(self.new.exists())

    def test_a_held_destination_lock_copies_nothing(self):
        def held(path):
            raise device.UnsupportedInput("held")
        with self.assertRaises(migration.MigrationError):
            migration.migrate(self.old, self.new, take_lock=held)
        self.assertFalse((self.new / "config/android").exists())

    @unittest.skipIf(os.name == "nt", "no flock on Windows")
    def test_the_real_owner_lock_held_by_another_handle_refuses(self):
        handle = device.take_owner_lock(self.new.joinpath(*device.ANDROID_INPUT_DIR, device.OWNER_LOCK))
        try:
            with self.assertRaises(migration.MigrationError):
                migration.migrate(self.old, self.new)
        finally:
            handle.close()
        self.assertEqual(migration.migrate(self.old, self.new)["copied"], 3)

    def test_the_dry_run_counts_and_the_command_line_prints_counts_only(self):
        self.assertEqual(migration.migrate(self.old, self.new, dry_run=True),
                         {"would_copy": 3, "identical": 0, "locks_left": 1, "legacy_left": 1})
        self.assertFalse(self.new.exists())
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(migration, "migrate", wraps=migration.migrate) as run:
            self.assertEqual(migration.main(["--from", str(self.old), "--to", str(self.new), "--dry-run"]), 0)
        self.assertEqual(out.getvalue(), "would_copy: 3, identical: 0, locks_left: 1, legacy_left: 1\n")
        self.assertNotIn(KEY, out.getvalue())
        run.assert_called_once()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(migration.main(["--from", str(self.new / "missing"), "--to", str(self.new)]), 2)
            self.assertEqual(migration.main(["--from", str(self.old), "--to", str(self.old)]), 2)

    def test_anything_but_the_old_records_refuses_the_whole_copy(self):
        strays = ["config/android/frame.png", "config/android/agent.log",                    # a stray frame, a log
                  "config/android/accounts/" + KEY + "/daily_pending.json.abc.tmp",         # write_json's temporary
                  "config/android/accounts/" + KEY + "/notes.json",                         # an unknown name
                  "config/android/accounts/NOT-A-KEY/redeem_codes.json",                    # not an account key
                  "config/android/accounts/" + KEY + "/deeper/redeem_codes.json",           # a deeper folder
                  "config/android/accounts/redeem_codes.json",                              # no account folder
                  "config/android/other/monthly_layer_tap.json"]                            # another folder
        for stray in strays:
            with self.subTest(stray=stray), tempfile.TemporaryDirectory() as tmp:
                old, new = Path(tmp).resolve() / "old", Path(tmp).resolve() / "new"
                old_tree(old)
                write(old / stray, b"x")
                taken = []
                with self.assertRaises(migration.MigrationError):
                    migration.migrate(old, new, take_lock=fake_lock(taken))
                self.assertFalse(new.exists())
                self.assertEqual(taken, [])

    @unittest.skipIf(os.name == "nt", "creating a link needs a privilege on Windows")
    def test_a_link_anywhere_on_the_source_path_refuses(self):
        real = self.base / "real"
        (self.old / "config").rename(real)
        (self.old / "config").symlink_to(real, target_is_directory=True)  # config/ itself a link
        with self.assertRaises(migration.MigrationError):
            migration.migrate(self.old, self.new, take_lock=fake_lock([]))
        linked_root = self.base / "linked-root"
        linked_root.symlink_to(self.old, target_is_directory=True)
        with self.assertRaises(migration.MigrationError):
            migration.migrate(linked_root, self.new, take_lock=fake_lock([]))
        self.assertFalse(self.new.exists())

    def test_overlapping_data_roots_are_refused_before_the_lock(self):
        for destination in (self.old / "config/android/accounts" / KEY, self.old / "config/android", self.old,
                            self.old / "x" / ".."):
            taken = []
            with self.subTest(destination=str(destination)), self.assertRaises(migration.MigrationError):
                migration.migrate(self.old, destination, take_lock=fake_lock(taken))
            self.assertEqual(taken, [])
        taken = []
        with self.assertRaises(migration.MigrationError):  # the source inside the destination
            migration.migrate(self.old, self.base, take_lock=fake_lock(taken))
        self.assertEqual(taken, [])
        self.assertFalse((self.old / "config/android/accounts" / KEY / "config").exists())
        self.assertFalse((self.old / "config/android/config").exists())

    def snapshot(self, root: Path) -> dict:
        """Every path under ``root`` with its kind, bytes, mode and modification time."""
        found = {}
        for path in sorted(root.rglob("*")):
            info = path.lstat()
            found[path.relative_to(root).as_posix()] = (path.is_dir(), path.is_symlink(), info.st_mode, info.st_mtime_ns,
                                                  None if path.is_dir() or path.is_symlink() else path.read_bytes())
        return found

    def test_the_source_tree_is_preserved_byte_for_byte_whatever_happens(self):
        before = self.snapshot(self.old)
        migration.migrate(self.old, self.new, dry_run=True)
        migration.migrate(self.old, self.new, take_lock=fake_lock([]))
        if os.name != "nt":  # the real owner lock (no flock on Windows)
            migration.migrate(self.old, self.new)
        self.assertEqual(self.snapshot(self.old), before)
        for destination in (self.old, self.old / "config/android", self.old / "config/android/accounts" / KEY):
            with self.assertRaises(migration.MigrationError):
                migration.migrate(self.old, destination, take_lock=fake_lock([]))
        self.assertEqual(self.snapshot(self.old), before)

    def test_a_case_insensitive_alias_of_the_source_is_the_source(self):
        # Codex P3 narrow review 1: scripts and SCRIPTS name the same directory on a case-insensitive file system.
        source = self.base / "Runner-Data"
        old_tree(source)
        alias = self.base / "RUNNER-DATA"
        if not alias.exists():
            self.skipTest("a case-sensitive file system: no alias to test")
        before = self.snapshot(source)
        for destination in (alias, alias / "child", alias / "config" / "android" / "x"):
            taken = []
            with self.subTest(destination=destination.name), self.assertRaises(migration.MigrationError):
                migration.migrate(source, destination, take_lock=fake_lock(taken))
            self.assertEqual(taken, [])  # refused before the lock
        with self.assertRaises(migration.MigrationError):  # and the other way round
            migration.migrate(alias / "config" / ".." / ".." / "Runner-Data", self.base / "runner-data" / "..",
                              take_lock=fake_lock([]))
        self.assertEqual(self.snapshot(source), before)

    @unittest.skipIf(os.name == "nt", "creating a link needs a privilege on Windows")
    def test_a_link_above_either_root_or_on_the_lock_path_refuses_before_the_lock(self):
        real = self.base / "elsewhere"
        real.mkdir()
        (self.base / "link-up").symlink_to(self.base, target_is_directory=True)
        (self.base / "link-dest").symlink_to(real, target_is_directory=True)
        cases = {"above --from": (self.base / "link-up" / "old", self.new),
                 "above --to": (self.old, self.base / "link-dest" / "new")}
        lock_parent = self.base / "dest-with-linked-input"
        (lock_parent / "config").mkdir(parents=True)
        (lock_parent / "config" / "android-input").symlink_to(real, target_is_directory=True)
        cases["on the owner lock's path"] = (self.old, lock_parent)
        before = self.snapshot(self.old)
        for name, (source, destination) in cases.items():
            taken = []
            with self.subTest(case=name), self.assertRaises(migration.MigrationError):
                migration.migrate(source, destination, take_lock=fake_lock(taken))
            self.assertEqual(taken, [])
        self.assertEqual(list(real.iterdir()), [])  # nothing written through a link
        self.assertFalse(self.new.exists())
        self.assertEqual(self.snapshot(self.old), before)

    def test_a_left_staging_file_is_never_reused_or_overwritten(self):
        target = self.new / "config/android/monthly_layer_tap.json"
        staging = migration.staging_path(target)
        write(staging, b"left by someone")
        with self.assertRaises(migration.MigrationError):
            migration.migrate(self.old, self.new, take_lock=fake_lock([]))
        self.assertEqual(staging.read_bytes(), b"left by someone")
        self.assertFalse(target.exists())
        staging.unlink()
        # Created exclusively at copy time: one appearing between the plan and the copy stops the copy.
        real_open = os.open

        def racing(path, flags, *args):
            if str(path).endswith(".migrating") and not os.path.exists(path):
                Path(path).write_bytes(b"raced")
            return real_open(path, flags, *args)
        with patch.object(migration.os, "open", side_effect=racing), self.assertRaises(migration.MigrationError):
            migration.migrate(self.old, self.new, take_lock=fake_lock([]))

    def test_the_inventory_is_the_old_writers(self):
        self.assertEqual(migration.ACCOUNT_RECORDS,
                         {"daily_pending.json", "monthly_pending.json", "redeem_codes.json", "bell_attempts.json"})
        self.assertEqual(migration.ROOT_RECORDS, {"monthly_layer_tap.json"})
        self.assertEqual(migration.KEY_FORM.pattern, r"[0-9a-f]{16}")
        from android import account
        self.assertEqual(account.KEY_FORM.pattern, migration.KEY_FORM.pattern)
        self.assertEqual((migration.RECORDS, migration.ACCOUNTS), (device.ACCOUNTS_DIR[:2], device.ACCOUNTS_DIR[2]))

    def test_the_default_destination_is_the_runners_data_root(self):
        import runner
        self.assertEqual(migration.default_destination(), runner.DEFAULT_DATA)


if __name__ == "__main__":
    unittest.main()

"""The check tools themselves (scripts/android/check_seam.py, upstream_tests.py): python -B scripts/test_android_check_tools.py

A check tool that passes when it should fail is worse than none: renames out of protected paths, paths with spaces,
an explicit head, and comparisons where a test file ran nothing.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import check_seam  # noqa: E402
import upstream_tests  # noqa: E402


class ClassifyTests(unittest.TestCase):
    def test_groups(self):
        self.assertEqual(check_seam.classify("interface.json"), "protected")
        self.assertEqual(check_seam.classify("resource/pipeline/a.json"), "protected")
        self.assertEqual(check_seam.classify("tasks/Mailbox.json"), "protected")
        self.assertEqual(check_seam.classify("agent/main.py"), "shared")
        self.assertEqual(check_seam.classify("agent/android/runtime.py"), "android")
        self.assertEqual(check_seam.classify("resource_android/pipeline/a.json"), "android")
        self.assertEqual(check_seam.classify("agent/task_control.py"), "outside")
        self.assertEqual(check_seam.classify("agent/main.py agent/android/x.py"), "outside")
        self.assertEqual(len(check_seam.SHARED), 14)


@unittest.skipUnless(shutil.which("git"), "needs git")
class ChangedPathTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        (self.repo / "resource").mkdir()
        (self.repo / "resource" / "a.json").write_text("{}\n", encoding="utf-8")
        (self.repo / "agent").mkdir()
        (self.repo / "agent" / "main.py").write_text("pass\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "base")
        self.git("branch", "upstream-main")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def check(self, head="HEAD"):
        with patch.object(check_seam, "ROOT", self.repo):
            return check_seam.main(["--base", "upstream-main", "--head", head])

    def test_moving_a_protected_file_into_an_allowed_place_fails(self):
        (self.repo / "resource_android").mkdir()
        self.git("mv", "resource/a.json", "resource_android/a.json")
        self.git("commit", "-q", "-m", "move")
        self.assertEqual(self.check(), 1)

    def test_a_path_with_spaces_is_one_path(self):
        (self.repo / "agent" / "main.py agent").mkdir()
        (self.repo / "agent" / "main.py agent" / "android").mkdir()
        (self.repo / "agent" / "main.py agent" / "android" / "x.py").write_text("pass\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "odd path")
        self.assertEqual(self.check(), 1)

    def test_untracked_files_count_in_the_working_tree(self):
        (self.repo / "agent" / "elsewhere.py").write_text("pass\n", encoding="utf-8")
        self.assertEqual(self.check("WORKTREE"), 1)
        self.assertEqual(self.check("HEAD"), 0)

    def test_an_explicit_head_uses_its_own_merge_base(self):
        (self.repo / "agent" / "android").mkdir()
        (self.repo / "agent" / "android" / "x.py").write_text("pass\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "allowed")
        allowed = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True,
                                 text=True).stdout.strip()
        (self.repo / "agent" / "elsewhere.py").write_text("pass\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "outside")
        self.assertEqual(self.check(allowed), 0)
        self.assertEqual(self.check("HEAD"), 1)


class CompareTests(unittest.TestCase):
    def compare(self, base, head, require=()):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder, "a.json"), Path(folder, "b.json")
            a.write_text(json.dumps(base), encoding="ascii")
            b.write_text(json.dumps(head), encoding="ascii")
            return upstream_tests.compare(a, b, require)

    def test_identical_records_pass_and_any_difference_fails(self):
        record = {"scripts/t.py::<file>": "ran:2", "scripts/t.py::m.T.a": "ok", "scripts/t.py::<exit>": "0"}
        self.assertEqual(self.compare(record, dict(record)), 0)
        self.assertEqual(self.compare(record, {**record, "scripts/t.py::m.T.a": "fail"}), 1)
        self.assertEqual(self.compare(record, {**record, "scripts/t.py::<exit>": "1"}), 1)

    def test_a_required_file_that_ran_nothing_fails_even_when_both_sides_agree(self):
        record = {"scripts/x.cjs::<file>": "ran:0", "scripts/x.cjs::<exit>": "1"}
        self.assertEqual(self.compare(record, dict(record)), 0)
        self.assertEqual(self.compare(record, dict(record), ["scripts/x.cjs"]), 1)

    def test_tap_lines(self):
        self.assertEqual(upstream_tests.TAP_LINE.match("ok 3 - a name").group(3), "a name")
        self.assertEqual(upstream_tests.TAP_LINE.match("    not ok 4 - other # TODO").groups()[0], "not ")


if __name__ == "__main__":
    unittest.main()

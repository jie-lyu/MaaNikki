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
        self.assertEqual(check_seam.classify("scripts/test_android_cache/release.ps1"), "outside")
        self.assertEqual(check_seam.classify("scripts/test_android_x.py"), "android")
        self.assertEqual(check_seam.classify("scripts/sub/test_android_x.py"), "outside")
        self.assertEqual(check_seam.classify("agent/android_dispatch.py"), "android")
        self.assertEqual(check_seam.classify("agent/android_dispatch.py.bak"), "outside")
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
    def compare(self, base, head, require=(), clean=()):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder, "a.json"), Path(folder, "b.json")
            a.write_text(json.dumps(base), encoding="ascii")
            b.write_text(json.dumps(head), encoding="ascii")
            return upstream_tests.compare(a, b, require, clean)

    def test_identical_records_pass_and_any_difference_fails(self):
        record = {"scripts/t.py::<file>": "ran:2", "scripts/t.py::m.T.a": "ok", "scripts/t.py::<exit>": "0"}
        self.assertEqual(self.compare(record, dict(record)), 0)
        self.assertEqual(self.compare(record, {**record, "scripts/t.py::m.T.a": "fail"}), 1)
        self.assertEqual(self.compare(record, {**record, "scripts/t.py::<exit>": "1"}), 1)

    def test_a_required_file_that_ran_nothing_fails_even_when_both_sides_agree(self):
        record = {"scripts/x.cjs::<file>": "ran:0", "scripts/x.cjs::<exit>": "1"}
        self.assertEqual(self.compare(record, dict(record)), 0)
        self.assertEqual(self.compare(record, dict(record), ["scripts/x.cjs"]), 1)

    def test_empty_runs_count_as_parity_only_when_the_head_exited_cleanly(self):
        passed = {"rust::<file>": "ran:0", "rust::<exit>": "0"}
        failed_build = {"rust::<file>": "ran:0", "rust::<exit>": "101"}
        self.assertEqual(self.compare(passed, dict(passed), clean=["rust"]), 0)
        self.assertEqual(self.compare(failed_build, dict(failed_build)), 0)
        self.assertEqual(self.compare(failed_build, dict(failed_build), clean=["rust"]), 1)
        self.assertEqual(self.compare(passed, failed_build, clean=["rust"]), 1)
        ran = {"rust::<file>": "ran:3", "rust::a": "fail", "rust::<exit>": "101"}
        self.assertEqual(self.compare(ran, dict(ran), clean=["rust"]), 0)

    JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testcase name="passes" classname="test"/>
  <testcase name="fails" classname="test"><failure message="x"/></testcase>
  <testcase name="skipped" classname="test"><skipped type="skipped"/></testcase>
  <testcase name="passes" classname="test"/>
  <testsuite name="suite A"><testcase name="leaf" classname="test"/></testsuite>
  <testsuite name="suite B"><testcase name="leaf" classname="test"><failure message="y"/></testcase></testsuite>
  <testcase name="/abs/scripts/x.cjs" classname="test"><failure message="file"/></testcase>
</testsuites>"""

    def test_junit_outcomes(self):
        cases, ran = upstream_tests.junit_outcomes(self.JUNIT, {"/abs/scripts/x.cjs"})
        self.assertEqual(cases, {"passes": "ok", "fails": "fail", "skipped": "skip", "passes #2": "ok",
                                 "suite A > leaf": "ok", "suite B > leaf": "fail"})
        self.assertEqual(ran, 5)  # not the skip, not the file wrapper

    def test_only_skips_ran_nothing(self):
        _cases, ran = upstream_tests.junit_outcomes(
            '<testsuites><testcase name="a"><skipped/></testcase></testsuites>', set())
        self.assertEqual(ran, 0)

    def test_rust_should_panic_lines(self):
        self.assertEqual(upstream_tests.RUST_LINE.match("test m::t - should panic ... FAILED").group(1), "m::t")
        self.assertEqual(upstream_tests.RUST_LINE.match("test m::u ... ok").group(2), "ok")


DEMO_TEST = """import unittest
class Demo(unittest.TestCase):
    def test_passes(self):
        pass
    @unittest.skip("not today")
    def test_skipped(self):
        pass
    def test_subtests(self):
        for case in ("a", "b"):
            with self.subTest(case=case):
                if case == FAILING:
                    self.fail("x")
                else:
                    self.skipTest("y")
FAILING = "a"
if __name__ == "__main__":
    unittest.main()
"""


class RunTests(unittest.TestCase):
    def record(self, failing):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "scripts").mkdir()
            (root / "scripts" / "test_demo.py").write_text(DEMO_TEST.replace('FAILING = "a"', f'FAILING = "{failing}"'),
                                                           encoding="utf-8")
            out = root / "out.json"
            with patch.object(upstream_tests.shutil, "which", return_value=None):
                upstream_tests.run(root, out, sys.executable, 120)
            return json.loads(out.read_text(encoding="ascii"))

    def test_outcomes_ordinals_and_counts(self):
        record = self.record("a")
        prefix = "scripts/test_demo.py::upstream_test_module.Demo."
        self.assertEqual(record[prefix + "test_passes"], "ok")
        self.assertEqual(record[prefix + "test_skipped"], "skip")
        self.assertEqual(record[prefix + "test_subtests [subtest 1]"], "fail")
        self.assertEqual(record[prefix + "test_subtests [subtest 2]"], "skip")
        self.assertEqual(record["scripts/test_demo.py::<file>"], "ran:2")  # the skipped test did not run
        self.assertEqual(record["scripts/test_demo.py::<exit>"], "1")  # the suite failed

    def test_moving_a_failure_between_subtests_changes_the_record(self):
        self.assertNotEqual(self.record("a"), self.record("b"))

if __name__ == "__main__":
    unittest.main()

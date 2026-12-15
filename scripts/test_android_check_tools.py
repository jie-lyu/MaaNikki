"""The check tools themselves (scripts/android/check_seam.py, check_rust_cfg.py, upstream_tests.py, framework_state.py,
check_cpu_inference.py, ci_suites.py): python -B scripts/test_android_check_tools.py

A check tool that passes when it should fail is worse than none: renames out of protected paths, paths with spaces,
an explicit head, and comparisons where a test file ran nothing.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import check_cpu_inference  # noqa: E402
import ci_suites  # noqa: E402
import check_rust_cfg  # noqa: E402
import check_seam  # noqa: E402
import framework_state  # noqa: E402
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
        self.assertEqual(check_seam.classify("scripts/android_test_support/walk.py"), "android")
        self.assertEqual(check_seam.classify("scripts/sub/test_android_x.py"), "outside")
        self.assertEqual(check_seam.classify("agent/android_dispatch.py"), "android")
        self.assertEqual(check_seam.classify("agent/android_dispatch.py.bak"), "outside")
        self.assertEqual(len(check_seam.SHARED), 15)
        self.assertEqual(check_seam.classify("client/src/utils/useRunResultNotifier.ts"), "shared")
        self.assertEqual(check_seam.classify("client/src/utils/useExportLogs.ts"), "outside")
        self.assertEqual(check_seam.classify("scripts/test_android_frontend.cjs"), "android")


class RustCfgTests(unittest.TestCase):
    """check_rust_cfg: every added hunk of a shared Rust file is cfg(macos) items only."""

    CFG = '#[cfg(target_os = "macos")]'

    def test_gated_items_and_comments_pass(self):
        lines = ["    // why", f"    {self.CFG}", "    if a(b, &c) {", '        return Err("x;}".to_string());', "    }",
                 "", "    /// doc", f"    {self.CFG}", "    pub field: Slot,", f"    {self.CFG}",
                 "    let x = y", "        && z(\"(\");"]
        self.assertIsNone(check_rust_cfg.gated_items(lines))

    def test_ungated_or_unfinished_lines_fail(self):
        self.assertEqual(check_rust_cfg.gated_items(["    let x = 1;"]), "    let x = 1;")
        self.assertIsNotNone(check_rust_cfg.gated_items([f"    {self.CFG}", "    let x = 1;", "    let y = 2;"]))
        self.assertIsNotNone(check_rust_cfg.gated_items([f"    {self.CFG}", "    if a {"]))  # not closed
        self.assertIsNotNone(check_rust_cfg.gated_items(['    #[cfg(windows)]', "    let x = 1;"]))
        self.assertIsNotNone(check_rust_cfg.gated_items([f"    {self.CFG}", "    #[allow(x)]", "    let x = 1;"]))

    def test_hunks_report_removed_lines(self):
        diff = "@@ -3,0 +4,2 @@\n+a\n+b\n@@ -9 +11 @@\n-old\n+new\n"
        found, removed = check_rust_cfg.hunks(diff)
        self.assertEqual(found, [(4, ["a", "b"]), (11, ["new"])])
        self.assertEqual(removed, ["old"])

    def test_toml_table_of_a_line(self):
        text = "[dependencies]\na = 1\n" + check_rust_cfg.MACOS_TABLE + "\nb = 2\nc = 3\n[x]\n"
        self.assertEqual(check_rust_cfg.table_of(text, 2), "[dependencies]")
        self.assertEqual(check_rust_cfg.table_of(text, 5), check_rust_cfg.MACOS_TABLE)
        self.assertEqual(check_rust_cfg.table_of(text, 6), "[x]")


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
    def compare(self, base, head, require=(), clean=(), added=()):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder, "a.json"), Path(folder, "b.json")
            a.write_text(json.dumps(base), encoding="ascii")
            b.write_text(json.dumps(head), encoding="ascii")
            return upstream_tests.compare(a, b, require, clean, added)

    def test_added_tests_under_the_prefix_are_left_out_only_when_they_passed(self):
        base = {"rust::<file>": "ran:2", "rust::a": "ok", "rust::b": "fail", "rust::<exit>": "101"}
        head = {**base, "rust::<file>": "ran:4", "rust::commands::android_run::tests::x": "ok",
                "rust::commands::android_input::tests::y": "ok"}
        prefix = ["rust::commands::android_"]
        self.assertEqual(self.compare(base, head), 1)  # without the option, additions are differences
        self.assertEqual(self.compare(base, head, added=prefix), 0)
        self.assertEqual(self.compare(base, head, ["rust"], ["rust"], prefix), 0)
        # An added test that failed, an addition outside the prefix, a changed or missing upstream test, or a count
        # that does not match once the additions are taken out: all differences.
        self.assertEqual(self.compare(base, {**head, "rust::commands::android_run::tests::x": "fail"}, added=prefix), 1)
        self.assertEqual(self.compare(base, {**head, "rust::other": "ok", "rust::<file>": "ran:5"}, added=prefix), 1)
        self.assertEqual(self.compare(base, {**head, "rust::a": "fail"}, added=prefix), 1)
        missing = {k: v for k, v in head.items() if k != "rust::a"}
        self.assertEqual(self.compare(base, {**missing, "rust::<file>": "ran:3"}, added=prefix), 1)
        self.assertEqual(self.compare(base, {**head, "rust::<file>": "ran:5"}, added=prefix), 1)
        # A skipped addition does not count as run, and is a difference itself.
        skipped = {**head, "rust::commands::android_run::tests::x": "skip", "rust::<file>": "ran:3"}
        self.assertEqual(self.compare(base, skipped, added=prefix), 1)
        # An upstream test that only exists at the base is never excused by the prefix.
        self.assertEqual(self.compare({**base, "rust::commands::android_old": "ok"}, head, added=prefix), 1)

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

    def test_android_suites_are_not_upstream_tests(self):
        with tempfile.TemporaryDirectory() as folder:
            scripts = Path(folder) / "scripts"
            scripts.mkdir()
            for name in ("test_a.py", "test_android_x.py", "test_b.cjs", "test_android_frontend.cjs"):
                (scripts / name).write_text("", encoding="utf-8")
            python, node = upstream_tests.test_files(Path(folder))
            self.assertEqual([path.name for path in python], ["test_a.py"])
            self.assertEqual([path.name for path in node], ["test_b.cjs"])


class FrameworkStateTests(unittest.TestCase):
    """framework_state: the real-framework tests' failure messages; the reporter never changes the child's outcome."""

    def test_describe_takes_the_last_state_line(self):
        stderr = "noise\nFRAMEWORK_STATE {\"a\": 1}\nmore\nFRAMEWORK_STATE {\"b\": [2, true]}\n"
        self.assertEqual(framework_state.describe(stderr), 'framework state: {"b": [2, true]}')
        self.assertIn("no framework state", framework_state.describe("Traceback ...\n"))
        self.assertIn("no framework state", framework_state.describe(None))
        self.assertIn("unreadable", framework_state.describe("FRAMEWORK_STATE {oops\n"))

    def test_the_child_reports_bundles_and_ocr_files_on_stderr_only(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            ocr = repo / "resource" / "model" / "ocr"
            ocr.mkdir(parents=True)
            (ocr / "det.onnx").write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:0\n")
            (ocr / "keys.txt").write_bytes(b"a\nb\n")
            code = 'print("{\\"result\\": 1}")' + framework_state.CHILD
            completed = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(repo)], capture_output=True,
                                       text=True, encoding="utf-8", timeout=120, cwd=folder)
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        self.assertEqual(completed.stdout.strip().splitlines(), ['{"result": 1}'])
        text = framework_state.describe(completed.stderr)
        state = json.loads(text.split(": ", 1)[1])
        self.assertEqual(state["bundles"], {"resource": True, "resource_android": False})
        self.assertEqual(state["ocr"]["resource"]["det.onnx"][1], True)  # a Git LFS pointer, not a model
        self.assertEqual(state["ocr"]["resource"]["keys.txt"], [4, False])

    def test_the_child_never_calls_into_the_framework(self):
        # A native call on objects a test had already destroyed (the replay test frees its tasker, resource and
        # controller) hung a macOS CI run for an hour; the reporter reads files only.
        self.assertNotIn("maa", framework_state.CHILD.replace("MAAFW_BINARY_PATH", ""))
        self.assertNotIn("globals()", framework_state.CHILD)

    def test_a_closed_stderr_does_not_change_the_childs_exit(self):
        code = 'import sys; print("ok"); sys.stderr.close()' + framework_state.CHILD
        with tempfile.TemporaryDirectory() as folder:
            completed = subprocess.run([sys.executable, "-I", "-B", "-c", code, folder], capture_output=True,
                                       text=True, encoding="utf-8", timeout=120, cwd=folder)
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        self.assertEqual(completed.stdout.strip(), "ok")


    def select(self, frames, groups, run):
        code = (framework_state.SELECT + "import json, sys\nframes = dict.fromkeys(json.loads(sys.argv[1]))\n"
                "print(json.dumps(list(_selected(frames))))\n")
        with tempfile.TemporaryDirectory() as folder:
            return subprocess.run([sys.executable, "-I", "-B", "-c", code, json.dumps(frames),
                                   json.dumps({"groups": groups, "run": run})], capture_output=True, text=True,
                                  encoding="utf-8", timeout=120, cwd=folder)

    def test_a_group_child_judges_only_its_frames_in_the_scripts_order(self):
        completed = self.select(["a", "b", "c", "d"], {"one": ["c", "a"], "two": ["b", "d"]}, "one")
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        self.assertEqual(json.loads(completed.stdout), ["a", "c"])

    def test_groups_that_miss_or_repeat_a_frame_stop_the_child(self):
        for groups in ({"one": ["a"], "two": ["b"]}, {"one": ["a", "b", "c"], "two": ["c"]},
                       {"one": ["a", "b", "c", "x"]}):
            with self.subTest(groups=groups):
                completed = self.select(["a", "b", "c"], groups, "one")
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn("do not name every frame exactly once", completed.stderr)
                self.assertEqual(completed.stdout, "")


    def test_run_group_returns_the_groups_results_and_refuses_any_other_frame(self):
        check = ("import json, sys\nframes = {'a': 1, 'b': 2, 'c': 3}\nextra = sys.argv[2]\n"
                 "out = {name: [value, extra] for name, value in _selected(frames).items()}\n"
                 "out.update({'b': 0} if extra == 'more' else {})\nprint(json.dumps(out))\n")
        groups = {"one": ["a", "c"], "two": ["b"]}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "resource_android").mkdir()
            results, state = framework_state.run_group(self, root, check, groups, "one", "x")
            self.assertEqual(results, {"a": [1, "x"], "c": [3, "x"]})
            self.assertEqual(json.loads(state.split(": ", 1)[1])["bundles"],
                             {"resource": False, "resource_android": True})  # the child's own report
            with self.assertRaises(AssertionError):  # a frame of another group in the results
                framework_state.run_group(self, root, check, groups, "one", "more")
            (root / "resource_android").rmdir()
            self.assertIsNone(framework_state.run_group(self, root, check, groups, "one", "x"))  # no Git here
            (root / ".git").mkdir()
            with self.assertRaises(AssertionError):  # a checkout must have resource_android/
                framework_state.run_group(self, root, check, groups, "one", "x")


class CpuInferenceTests(unittest.TestCase):
    """check_cpu_inference: the tests' real-framework children run recognition on the CPU (a CI runner's virtual GPU
    once hung macOS CI unkillably, a hypothesis); device tools keep MaaFramework's default device."""

    CHILD_OK = ('CHECK = r"""\nfrom maa.resource import Resource\nimport probe, replay\nresource = Resource()\n'
                'resource.use_cpu()\nprobe.Recognizer(c, cpu=True)\nwith replay.Replay(cpu=True) as s:\n    pass\n"""\n')

    def problems(self, source: str, name: str = "test_android_x.py") -> list:
        return check_cpu_inference.test_file_problems(Path(name), source)

    def test_this_tree_passes(self):
        self.assertEqual(check_cpu_inference.problems(), [])

    def test_the_shared_test_support_is_read_too(self):
        # The framework children moved to scripts/android_test_support/ (refactor stage 1) stay under the rule.
        with tempfile.TemporaryDirectory() as folder:
            support = Path(folder) / "scripts" / "android_test_support"
            support.mkdir(parents=True)
            (support / "x_framework.py").write_text(self.CHILD_OK, encoding="utf-8")
            self.assertEqual(check_cpu_inference.problems(Path(folder)), [])
            (support / "x_framework.py").write_text(self.CHILD_OK.replace("resource.use_cpu()\n", ""),
                                                   encoding="utf-8")
            self.assertEqual(len(check_cpu_inference.problems(Path(folder))), 1)

    def test_a_child_that_asks_for_the_cpu_passes(self):
        self.assertEqual(self.problems(self.CHILD_OK), [])

    def test_a_resource_without_use_cpu_fails(self):
        for broken in (self.CHILD_OK.replace("resource.use_cpu()\n", ""),
                       self.CHILD_OK.replace("resource.use_cpu()", "other.use_cpu()"),
                       self.CHILD_OK.replace("resource = Resource()\nresource.use_cpu()", "bind(Resource())"),
                       self.CHILD_OK.replace("resource.use_cpu()\n", "x = 1\nresource.use_cpu()\n")):
            with self.subTest(broken=broken):
                self.assertEqual(len(self.problems(broken)), 1, broken)
        # in the test file's own code too, not only in its child scripts
        self.assertEqual(len(self.problems("from maa.resource import Resource\nr = Resource()\n")), 1)

    def test_a_recognizer_or_replay_in_a_child_without_cpu_true_fails(self):
        for old, new in (("probe.Recognizer(c, cpu=True)", "probe.Recognizer(c)"),
                         ("probe.Recognizer(c, cpu=True)", "probe.Recognizer(c, cpu=False)"),
                         ("replay.Replay(cpu=True)", "replay.Replay()")):
            with self.subTest(new=new):
                self.assertEqual(len(self.problems(self.CHILD_OK.replace(old, new))), 1)

    def test_imports_are_followed_under_any_alias(self):
        child = 'CHECK = r"""\n{}\n"""\n'
        for code, count in (("from replay import Replay\nwith Replay():\n    pass", 1),
                            ("from replay import Replay as R\nR(cpu=True)", 0),
                            ("import probe as p\np.Recognizer(c)", 1),
                            ("from maa.resource import Resource as R\nr = R()", 1),
                            ("import maa.resource\nr = maa.resource.Resource()\nr.use_cpu()", 0),
                            ("import maa.resource as m\nr = m.Resource()", 1),
                            ("from maa.tasker import Tasker\nclass Resource: pass\nr = Resource()", 0)):
            with self.subTest(code=code):
                self.assertEqual(len(self.problems(child.format(code))), count)

    def test_a_recognizer_built_through_tool_recognizer_is_checked_too(self):
        # Refactor stage 9 part 2: Recognizer lives in scripts/android/tool_recognizer.py (probe re-exports it); a child
        # that imports it from there is a framework child and passes cpu=True, as one built through probe does.
        child = 'CHECK = r"""\n{}\n"""\n'
        for code, count in (("import tool_recognizer\ntool_recognizer.Recognizer(c)", 1),
                            ("import tool_recognizer\ntool_recognizer.Recognizer(c, cpu=False)", 1),
                            ("import tool_recognizer as t\nt.Recognizer(c)", 1),
                            ("from tool_recognizer import Recognizer\nRecognizer(c)", 1),
                            ("from tool_recognizer import Recognizer as R\nR(c)", 1),
                            ("from tool_recognizer import Recognizer as R\nR(c, cpu=True)", 0),
                            ("import tool_recognizer\ntool_recognizer.Recognizer(c, cpu=True)", 0)):
            with self.subTest(code=code):
                self.assertEqual(len(self.problems(child.format(code))), count)
        builds = "from tool_recognizer import Recognizer\nrecognizer = Recognizer(c)\n"
        self.assertEqual(len(check_cpu_inference.tool_problems(Path("new_tool.py"), builds)), 1)  # unclassified
        self.assertEqual(len(check_cpu_inference.tool_problems(Path("parent_exit_probe.py"), builds)), 1)  # no cpu=
        # The module itself builds a Resource (MaaFramework's default device unless asked): a device tool by name,
        # reported under any other name.
        source = (ROOT / "scripts" / "android" / "tool_recognizer.py").read_text(encoding="utf-8")
        self.assertEqual(check_cpu_inference.tool_problems(Path("tool_recognizer.py"), source), [])
        self.assertEqual(len(check_cpu_inference.tool_problems(Path("new_tool.py"), source)), 1)

    def test_tools_are_classified_by_name(self):
        builds = "from maa.resource import Resource\nresource = Resource()\n"
        self.assertEqual(check_cpu_inference.tool_problems(Path("probe.py"), builds), [])  # a device tool
        self.assertEqual(len(check_cpu_inference.tool_problems(Path("new_tool.py"), builds)), 1)  # unclassified
        self.assertEqual(len(check_cpu_inference.tool_problems(Path("parent_exit_probe.py"), builds)), 1)
        self.assertEqual(check_cpu_inference.tool_problems(Path("parent_exit_probe.py"),
                                                           builds + "resource.use_cpu()\n"), [])
        self.assertEqual(check_cpu_inference.tool_problems(Path("new_tool.py"), "x = 1\n"), [])  # builds nothing
        self.assertEqual(check_cpu_inference.tool_problems(Path("new_tool.py"), "# Resource() Recognizer(\n"), [])
        for name in check_cpu_inference.DEVICE_TOOLS | check_cpu_inference.TEST_HELPERS:
            self.assertTrue((ROOT / "scripts" / "android" / name).is_file(), name)

    def test_the_probe_recognizer_keeps_its_default_device(self):
        sys.path.insert(0, str(ROOT / "agent"))
        import probe  # noqa: E402
        seen = []
        with patch.object(probe.Recognizer, "_build", lambda self, controller, layer, cpu=False: seen.append(cpu)):
            with patch.dict("os.environ", {}, clear=False) as environ:
                environ.pop(probe.Recognizer.CPU_ENV, None)
                probe.Recognizer(None)
                probe.Recognizer(None, cpu=True)
                environ[probe.Recognizer.CPU_ENV] = "1"
                probe.Recognizer(None)
                probe.Recognizer(None, cpu=False)
                environ[probe.Recognizer.CPU_ENV] = "0"
                probe.Recognizer(None)
        self.assertEqual(seen, [False, True, True, False, False])


@unittest.skipUnless(os.name == "posix", "ci_suites runs the macOS workflow's suites (process groups, ps)")
class CiSuitesTests(unittest.TestCase):
    """ci_suites: a file over its limit is stopped with its whole process group, a grandchild left behind by a passing
    file is killed, and each file's status lands in the summary."""

    def test_members_follow_a_worker_in_its_own_session(self):
        # (pid, ppid, pgid, rss, elapsed, command): the test 10, its child 11 in its group, the child's worker 12 in
        # a new session, the worker's child 13; 14 was seen earlier (same command) and is now reparented to launchd;
        # 15 has a pid seen earlier but another command (a reused pid), 16 is unrelated.
        rows = [(10, 1, 10, 0, "0", "t"), (11, 10, 10, 0, "0", "c"), (12, 11, 12, 0, "0", "w"),
                (13, 12, 12, 0, "0", "x"), (14, 1, 14, 0, "0", "s"), (15, 1, 15, 0, "0", "other"),
                (16, 1, 16, 0, "0", "u")]
        found = [row[0] for row in ci_suites.members(10, rows, known={14: "s", 15: "old"})]
        self.assertEqual(found, [10, 11, 12, 13, 14])

    def test_a_hang_and_a_leftover_grandchild(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            marker = f"ci-suites-test-{os.getpid()}"
            (folder / "test_leaves.py").write_text(
                "import subprocess, sys, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_a(self):\n"
                f"        subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)', '{marker}'])\n"
                "unittest.main()\n", encoding="utf-8")
            (folder / "test_hangs.py").write_text(
                "import subprocess, sys, time, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_a(self):\n"
                f"        subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)', '{marker}'])\n"
                "        time.sleep(120)\n"
                "unittest.main()\n", encoding="utf-8")
            with patch("sys.stdout", new_callable=io.StringIO):
                code = ci_suites.main(["--log-dir", str(folder / "logs"), "--timeout", "4", "--snapshot-after", "100",
                                       str(folder / "test_leaves.py"), str(folder / "test_hangs.py")])
            summary = (folder / "logs" / "summary.txt").read_text(encoding="utf-8")
            left = [row for row in ci_suites.processes() if marker in row[5]]
        self.assertEqual(code, 1)
        self.assertRegex(summary, r"ok \(1 leftover process\(es\)\)\s+\S*test_leaves.py")
        self.assertRegex(summary, r"timed out after 4s\s+\S*test_hangs.py")
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main()

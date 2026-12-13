"""The probe's tool modules (scripts/android/tool_runtime.py and tool_recognizer.py, refactor stage 9) and how probe.py,
replay.py and runner.py reach them: python/python.exe -B scripts/test_android_tool_runtime.py. No device, no adb; the
children (probe.py --help, which prints Chinese; an ASCII import check) run with -X utf8, output compared as bytes."""
from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts" / "android"
sys.path.insert(0, str(TOOLS))

import probe  # noqa: E402
import tool_recognizer  # noqa: E402
import tool_runtime  # noqa: E402

MOVED = ("ROOT", "AGENT", "RESOURCE", "ANDROID_RESOURCE", "DEFAULT_LOG", "DEFAULT_ADB", "DEFAULT_SERIAL", "GAME_PACKAGE",
         "FRAME", "INPUT_METHODS", "SCREENCAP_METHODS", "ProbeError", "DeadlineExpired", "JudgeFailed", "native_log_off",
         "focused_package", "MAX_DURATION_MS", "DIAGNOSTICS", "INPUT_STEP", "check_duration", "Device")
MOVED_RECOGNITION = ("Recognizer", "judged", "_find_error", "_jsonable", "_score", "full_roi_override", "_short",
                     "agent_recognitions", "read_frame", "frame_controller", "NATIVE_DESTROYED", "destroy_native",
                     "recognition_nodes")


def imported_modules(path) -> set:
    # Every module an import statement names, at any depth (function-local imports included).
    names = set()
    for node in ast.walk(ast.parse(Path(path).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


class ToolRuntimeTests(unittest.TestCase):
    def test_the_probe_re_exports_every_moved_name_as_the_same_object(self):
        for name in MOVED:
            self.assertIs(getattr(probe, name), getattr(tool_runtime, name), name)
        self.assertEqual(Path(probe.ROOT), ROOT)  # the same repository root from the module beside it

    def test_no_import_cycle_between_the_runner_and_the_probe(self):
        # runner.py takes native_log_off from tool_runtime (and imports neither probe nor replay);
        # tool_runtime imports neither probe nor runner.
        self.assertFalse({"probe", "replay"} & imported_modules(TOOLS / "runner.py"))
        self.assertIn("tool_runtime", imported_modules(TOOLS / "runner.py"))
        self.assertFalse({"probe", "runner", "replay"} & imported_modules(TOOLS / "tool_runtime.py"))


class ToolRecognizerTests(unittest.TestCase):
    def test_the_probe_re_exports_every_moved_recognition_name_as_the_same_object(self):
        for name in MOVED_RECOGNITION:
            self.assertIs(getattr(probe, name), getattr(tool_recognizer, name), name)
        self.assertIs(tool_recognizer.ProbeError, tool_runtime.ProbeError)

    def test_no_import_cycle_between_the_replay_and_the_probe(self):
        # replay.py takes the recognizer, the frame controller, the frame reader and destroy_native from tool_recognizer
        # and ProbeError from tool_runtime; it imports neither probe nor runner at any depth (a function-local import
        # would only hide the cycle). tool_recognizer imports none of probe, replay, runner. probe -> replay stays.
        self.assertFalse({"probe", "runner"} & imported_modules(TOOLS / "replay.py"))
        self.assertLessEqual({"tool_recognizer", "tool_runtime"}, imported_modules(TOOLS / "replay.py"))
        self.assertFalse({"probe", "replay", "runner"} & imported_modules(TOOLS / "tool_recognizer.py"))
        self.assertTrue(issubclass(probe._replay_module().ReplayLimit, probe.ProbeError))

    def test_importing_the_replay_loads_no_probe(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import replay; "
                "print(sorted(m for m in ('probe', 'runner', 'tool_recognizer', 'tool_runtime') if m in sys.modules))")
        child = subprocess.run([sys.executable, "-B", "-X", "utf8", "-I", "-c", code, str(TOOLS)],
                               capture_output=True, cwd=ROOT, timeout=120)
        self.assertEqual(child.returncode, 0, child.stderr.decode("utf-8", "replace")[-2000:])
        self.assertEqual(child.stdout.strip(), b"['tool_recognizer', 'tool_runtime']")


class ProbeAsScriptTests(unittest.TestCase):
    def test_the_probe_runs_as_an_isolated_script(self):
        # python -I leaves the script's own folder off sys.path; probe.py puts it there before importing its modules.
        child = subprocess.run([sys.executable, "-B", "-X", "utf8", "-I", str(TOOLS / "probe.py"), "--help"],
                               capture_output=True, cwd=ROOT, timeout=120)
        self.assertEqual(child.returncode, 0, child.stderr.decode("utf-8", "replace")[-2000:])
        self.assertIn(b"usage:", child.stdout)
        # The command line is a contract: every subcommand, in order.
        self.assertIn(b"{info,capture,tap,swipe,key,text,hudtap,pagetap,layertap,shell,steps,gesture,bgcheck,reco,"
                      b"screen,fix,reco-all}", child.stdout)


if __name__ == "__main__":
    unittest.main()

"""The agent's Android dispatch (agent/android_dispatch.py and its four lines in agent/main.py).

python -B scripts/test_android_dispatch.py

Desktop runs must take upstream's path unchanged: every controller other than Adb, a missing or malformed
PI_CONTROLLER, an unsupported host, and any run_name other than __main__ (scripts/release.py imports main.py as
maanikki_import_check). An Android run must reach android.agent_main before any other upstream module is loaded.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agent"
sys.path.insert(0, str(AGENT))

import android_dispatch  # noqa: E402

ADB = json.dumps({"name": "nikki_android", "type": "Adb"})
WIN32 = json.dumps({"name": "nikki_windows", "type": "Win32"})
MACOS = json.dumps({"name": "nikki_macos", "type": "MacOS"})


def upstream_modules():
    """Top-level names of the agent's own modules and packages, except the dispatch and the Android package."""
    names = {path.stem for path in AGENT.glob("*.py")} | {path.name for path in AGENT.iterdir()
                                                           if (path / "__init__.py").is_file()}
    return names - {"android_dispatch", "android", "main"}


# The child replaces android.agent_main with a stub, runs the real agent/main.py, and prints ASCII JSON only
# (memory: a child started with -I ignores PYTHONIOENCODING on Windows).
CHILD = r"""
import json, runpy, sys, types
agent, run_name, hosts = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
upstream = set(json.loads(sys.argv[4]))
sys.argv = [agent + "/main.py"]
sys.path.insert(0, agent)
import android_dispatch
if hosts is not None:
    android_dispatch.SUPPORTED_HOSTS = frozenset(hosts)
stub = types.ModuleType("android.agent_main")
def main():
    loaded = sorted(name for name in sys.modules if name.split(".")[0] in upstream)
    print(json.dumps({"android_main": True, "upstream_loaded": loaded}))
    return 7
stub.main = main
sys.modules["android.agent_main"] = stub
try:
    runpy.run_path(agent + "/main.py", run_name=run_name)
except SystemExit as exit:
    print(json.dumps({"exit": exit.code}))
    raise
print(json.dumps({"returned": True}))
"""


def run_main(pi_controller, *, run_name="__main__", hosts=None, timeout=180):
    env = {key: value for key, value in os.environ.items() if key != "PI_CONTROLLER"}
    if pi_controller is not None:
        env["PI_CONTROLLER"] = pi_controller
    result = subprocess.run(
        [sys.executable, "-B", "-c", CHILD, str(AGENT), run_name, json.dumps(hosts),
         json.dumps(sorted(upstream_modules()))],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    records = []
    for line in result.stdout.splitlines():
        if line.startswith("{"):
            try:
                records.append(json.loads(line))
            except ValueError:
                pass
    return result, records


class PredicateTests(unittest.TestCase):
    def test_only_a_submitted_adb_controller_on_a_supported_host_is_android(self):
        self.assertTrue(android_dispatch.android_target({"PI_CONTROLLER": ADB}, "darwin"))
        for environ in ({}, {"PI_CONTROLLER": WIN32}, {"PI_CONTROLLER": MACOS}, {"PI_CONTROLLER": ""},
                        {"PI_CONTROLLER": "not json"}, {"PI_CONTROLLER": '["Adb"]'},
                        {"PI_CONTROLLER": '{"type": 1}'}, {"PI_CONTROLLER": '{"name": "nikki_android"}'},
                        {"PI_CONTROLLER": '{"type": "adb"}'}):
            with self.subTest(environ=environ):
                self.assertFalse(android_dispatch.android_target(environ, "darwin"))

    def test_host_is_a_separate_condition(self):
        environ = {"PI_CONTROLLER": ADB}
        self.assertTrue(android_dispatch.controller_is_adb(environ))
        for platform in ("win32", "linux", "cygwin"):
            with self.subTest(platform=platform):
                self.assertFalse(android_dispatch.host_supported(platform))
                self.assertFalse(android_dispatch.android_target(environ, platform))
        self.assertEqual(android_dispatch.SUPPORTED_HOSTS, frozenset({"darwin"}))

    def test_reads_the_process_environment_by_default(self):
        saved = os.environ.get("PI_CONTROLLER")
        try:
            os.environ["PI_CONTROLLER"] = ADB
            self.assertEqual(android_dispatch.submitted_controller_type(), "Adb")
            os.environ.pop("PI_CONTROLLER")
            self.assertIsNone(android_dispatch.submitted_controller_type())
        finally:
            if saved is None:
                os.environ.pop("PI_CONTROLLER", None)
            else:
                os.environ["PI_CONTROLLER"] = saved


class MainSeamTests(unittest.TestCase):
    def test_dispatch_comes_before_every_other_import(self):
        tree = ast.parse((AGENT / "main.py").read_text(encoding="utf-8"))
        body = tree.body
        imports = [index for index, node in enumerate(body) if isinstance(node, (ast.Import, ast.ImportFrom))]
        dispatch_import = next(index for index in imports
                               if isinstance(body[index], ast.ImportFrom) and body[index].module == "android_dispatch")
        guard = body[dispatch_import + 1]
        self.assertIsInstance(guard, ast.If)
        self.assertIn("__name__ == '__main__'", ast.unparse(guard.test))
        self.assertIn("android_target()", ast.unparse(guard.test))
        self.assertIn("SystemExit", ast.unparse(guard))
        # Only os, sys and pathlib come before it.
        earlier = [ast.unparse(body[index]) for index in imports if index < dispatch_import]
        self.assertEqual(earlier, ["import os", "import sys", "from pathlib import Path"])

    def test_android_run_reaches_the_android_main_with_no_upstream_module_loaded(self):
        result, records = run_main(ADB, hosts=[sys.platform])
        self.assertEqual(result.returncode, 7, result.stderr[-2000:])
        self.assertEqual(records[0], {"android_main": True, "upstream_loaded": []})

    def test_adb_on_an_unsupported_host_is_a_desktop_run(self):
        result, records = run_main(ADB, hosts=[])
        self.assertNotIn(True, [record.get("android_main") for record in records])
        self.assertEqual(result.returncode, 1, result.stderr[-2000:])
        self.assertIn("Usage: python main.py <socket_id>", result.stdout)

    def test_this_host_follows_supported_hosts(self):
        result, records = run_main(ADB)
        diverted = any(record.get("android_main") for record in records)
        self.assertEqual(diverted, sys.platform == "darwin")

    def test_desktop_controllers_and_missing_controller_take_the_upstream_path(self):
        for pi_controller in (WIN32, MACOS, None, "not json"):
            with self.subTest(pi_controller=pi_controller):
                result, records = run_main(pi_controller, hosts=[sys.platform])
                self.assertNotIn(True, [record.get("android_main") for record in records])
                # Upstream's main(): every desktop module imported, then the usage message for a missing socket.
                self.assertEqual(result.returncode, 1, result.stderr[-2000:])
                self.assertIn("Usage: python main.py <socket_id>", result.stdout)

    def test_import_check_never_diverts(self):
        result, records = run_main(ADB, run_name="maanikki_import_check", hosts=[sys.platform])
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertEqual(records, [{"returned": True}])


class AndroidMainTests(unittest.TestCase):
    def test_registers_only_android_modules(self):
        from android import agent_main
        self.assertTrue(all(name.startswith("android.") for name in agent_main.ACTION_MODULES))

    def test_missing_socket_is_refused_before_any_framework_import(self):
        from android import agent_main
        before = set(sys.modules)
        self.assertEqual(agent_main.main(["main.py"]), 1)
        self.assertFalse({name for name in set(sys.modules) - before if name.split(".")[0] in {"maa", "runtime_threads"}})


if __name__ == "__main__":
    unittest.main()

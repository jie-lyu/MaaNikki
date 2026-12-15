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
import tempfile
import sys
import unittest
from unittest.mock import patch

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
def registrations():
    module = sys.modules.get("registration")
    if module is None:
        return None
    return {"actions": sorted(module._ACTION_TYPES), "recognitions": sorted(module._RECOGNITION_TYPES)}
try:
    runpy.run_path(agent + "/main.py", run_name=run_name)
except SystemExit as exit:
    print(json.dumps({"exit": exit.code, "registrations": registrations()}))
    raise
print(json.dumps({"returned": True, "registrations": registrations()}))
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
                        {"PI_CONTROLLER": '{"type": "adb"}'}, {"PI_CONTROLLER": "[" * 12000},
                        {"PI_CONTROLLER": '{"type": ' * 5000}):
            with self.subTest(environ=environ):
                self.assertFalse(android_dispatch.android_target(environ, "darwin"))

    def test_host_is_a_separate_condition(self):
        environ = {"PI_CONTROLLER": ADB}
        self.assertTrue(android_dispatch.controller_is_adb(environ))
        for platform in ("win32", "linux", "cygwin"):
            with self.subTest(platform=platform):
                self.assertFalse(android_dispatch.host_supported(platform))
                self.assertFalse(android_dispatch.android_target(environ, platform))
                # Not even parsed off a supported host.
                self.assertFalse(android_dispatch.android_target({"PI_CONTROLLER": "[" * 12000}, platform))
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
        # Every desktop action and recognition registers exactly as when release.py's import check loads main.py.
        _result, reference = run_main(None, run_name="maanikki_import_check", hosts=[sys.platform])
        expected = reference[-1]["registrations"]
        self.assertTrue(expected and expected["actions"] and expected["recognitions"])
        for pi_controller in (WIN32, MACOS, None, "not json", "[" * 12000):
            with self.subTest(pi_controller=(pi_controller or "")[:20]):
                result, records = run_main(pi_controller, hosts=[sys.platform])
                self.assertNotIn(True, [record.get("android_main") for record in records])
                # Upstream's main(): every desktop module imported, then the usage message for a missing socket.
                self.assertEqual(result.returncode, 1, result.stderr[-2000:])
                self.assertIn("Usage: python main.py <socket_id>", result.stdout)
                self.assertEqual(records[-1], {"exit": 1, "registrations": expected})

    def test_import_check_never_diverts(self):
        result, records = run_main(ADB, run_name="maanikki_import_check", hosts=[sys.platform])
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0]["returned"])
        self.assertTrue(records[0]["registrations"]["actions"])


SHELL_CHILD = r"""
import json, os, sys, types
agent, started = sys.argv[1], sys.argv[2] == "1"
sys.path.insert(0, agent)
os.environ["MAAFW_BINARY_PATH"] = os.path.join(os.path.dirname(agent), "maafw")  # as agent/main.py sets it
upstream = set(json.loads(sys.argv[3]))
mode = sys.argv[4] if len(sys.argv) > 4 else ""  # "raise_shutdown", "raise_startup": the agent's end goes wrong
calls, log_dirs = [], []
server = types.ModuleType("maa.agent.agent_server")
class AgentServer:
    @staticmethod
    def start_up(socket_id):
        calls.append(["start_up", socket_id])
        if mode == "raise_startup":
            raise RuntimeError("start_up failed")
        return started
    @staticmethod
    def join():
        calls.append(["join"])
    @staticmethod
    def shut_down():
        calls.append(["shut_down"])
        if mode == "raise_shutdown":
            raise RuntimeError("shut_down failed")
    @staticmethod
    def custom_action(name):
        calls.append(["custom_action", name]); return lambda cls: cls
    @staticmethod
    def custom_recognition(name):
        calls.append(["custom_recognition", name]); return lambda cls: cls
server.AgentServer = AgentServer
tasker = types.ModuleType("maa.tasker")
class Tasker:
    @staticmethod
    def set_log_dir(path):
        calls.append(["set_log_dir"])
        log_dirs.append(str(path))
tasker.Tasker = Tasker
import maa, maa.agent
sys.modules["maa.agent.agent_server"] = server
sys.modules["maa.tasker"] = tasker
from android import agent_main
code = agent_main.main(["main.py", "sock"])
loaded = sorted(name for name in sys.modules if name.split(".")[0] in upstream)
print(json.dumps({"code": code, "calls": calls, "upstream_loaded": loaded,
                  "modules": list(agent_main.ACTION_MODULES), "log_dirs": log_dirs}))
"""


def run_shell(started, data_dir=None, mode=""):
    env = {key: value for key, value in os.environ.items() if key not in ("PI_CONTROLLER", "MAANIKKI_CONFIG_DIR")}
    data_dir = data_dir or tempfile.mkdtemp(prefix="maanikki-dispatch-")
    env["MAANIKKI_DATA_DIR"] = data_dir  # the framework log directory is made there, never in the checkout
    result = subprocess.run([sys.executable, "-B", "-c", SHELL_CHILD, str(AGENT), "1" if started else "0",
                             json.dumps(sorted(upstream_modules())), mode], cwd=ROOT, env=env, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=180)
    lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
    return result, json.loads(lines[-1]) if lines else None


# The custom actions agent_main registers, in order (android.check_action, task_actions, dev_actions).
REGISTERED = [["custom_action", f"nikki.android.{name}"] for name in (
    "check", "mailbox", "monthly_pass", "weekly_free_gifts", "redeem_codes", "dig", "realm", "crown", "exchange", "zhaoxi", "xinghai", "crystals",
    "walk_probe",
    "crystal_route",
    "photo_shot")]


class AndroidMainTests(unittest.TestCase):
    def test_registers_only_android_modules(self):
        from android import agent_main
        self.assertTrue(all(name.startswith("android.") for name in agent_main.ACTION_MODULES))

    def test_the_real_shell_registers_the_android_actions_and_runs_the_server(self):
        result, record = run_shell(started=True)
        self.assertIsNotNone(record, result.stderr[-2000:])
        self.assertEqual(record["code"], 0)
        # P2: the read-only check; P4: the seven task actions and the two runner-only ones
        self.assertEqual(record["modules"], ["android.check_action", "android.task_actions", "android.dev_actions"])
        self.assertEqual(record["calls"], REGISTERED + [["set_log_dir"], ["start_up", "sock"], ["join"],
                                                        ["shut_down"]])
        # Host-level helpers and what the Android core uses (design 2.2(b); scripts/test_android_isolation.py drives
        # the core paths): no desktop task, input, window or overlay module.
        self.assertTrue(set(record["upstream_loaded"]) <= {
            "runtime_threads", "client_config", "message_log", "performance", "diagnostics", "file_io", "game_view",
            "navigation", "navigation.models"}, record["upstream_loaded"])

    def test_the_framework_log_is_outside_the_desktop_collectors_tree(self):
        # The desktop collector walks <data>/debug (client/src-tauri/src/commands/utils.rs get_logs_dir,
        # task_diagnostics.rs capture_task_start/discover_files): the Android agent's maafw.log goes elsewhere.
        data = tempfile.mkdtemp(prefix="maanikki-dispatch-")
        result, record = run_shell(started=True, data_dir=data)
        self.assertIsNotNone(record, result.stderr[-2000:])
        self.assertEqual([Path(path) for path in record["log_dirs"]],
                         [Path(data) / "logs" / "android" / "framework"])
        self.assertFalse((Path(data) / "debug").exists())

    def test_a_refused_socket_ends_the_process(self):
        result, record = run_shell(started=False)
        self.assertIsNotNone(record, result.stderr[-2000:])
        self.assertEqual(record["code"], 1)
        self.assertEqual(record["calls"], REGISTERED + [["set_log_dir"], ["start_up", "sock"]])
        self.assertIn("android isolation: no upstream platform module loaded\n", result.stderr)

    def test_the_isolation_check_is_logged_once_however_the_agent_ends(self):
        # android.isolation's line on stderr (the runner's agent.log, the client's logs/android/agent/), exactly once:
        # a normal end, a refused socket, an exception at startup and a raising shut-down
        for started, mode, code in ((True, "", 0), (False, "", 1), (True, "raise_startup", None),
                                    (True, "raise_shutdown", None)):
            with self.subTest(started=started, mode=mode):
                result, record = run_shell(started=started, mode=mode)
                if code is None:  # the exception ends the child before its record
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("RuntimeError", result.stderr)
                else:
                    self.assertIsNotNone(record, result.stderr[-2000:])
                    self.assertEqual(record["code"], code)
                self.assertEqual(result.stderr.count("android isolation: "), 1, result.stderr[-2000:])
                self.assertIn("android isolation: no upstream platform module loaded\n", result.stderr)


class ExitLineInProcessTests(unittest.TestCase):
    """agent_main writes the isolation line once on each way out (a fresh reporter per test)."""

    def setUp(self):
        import io
        from android import isolation
        self.out, reporter = io.StringIO(), isolation.Reporter()
        patcher = patch("android.isolation.report_isolation", side_effect=lambda stream=None: reporter.report(self.out))
        patcher.start()
        self.addCleanup(patcher.stop)

    def lines(self):
        return self.out.getvalue().count("android isolation: ")

    def test_a_missing_socket(self):
        from android import agent_main
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(agent_main.main(["main.py"]), 1)
        self.assertEqual(self.lines(), 1)

    def test_an_exception_at_startup(self):
        from android import agent_main
        with patch.object(agent_main, "_main", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            agent_main.main(["main.py", "sock"])
        self.assertEqual(self.lines(), 1)

    def test_the_watchdog_writes_before_its_teardown_and_main_then_writes_nothing(self):
        from android import agent_main
        order = []

        class Timer:
            def __init__(self, *args):
                self.daemon = False

            def start(self):
                pass
        with patch("android.registration.running_actions", return_value=0), \
                patch("android.device.device_input"):
            agent_main.parent_exited(lambda: order.append(self.lines()), exit_process=lambda code: order.append("exit"),
                                     timer=Timer)
        self.assertEqual(order, [1, "exit"])  # written before the shut-down
        with patch.object(agent_main, "_main", return_value=0):
            self.assertEqual(agent_main.main(["main.py", "sock"]), 0)
        self.assertEqual(self.lines(), 1)

    def test_missing_socket_is_refused_before_any_framework_import(self):
        from android import agent_main
        before = set(sys.modules)
        self.assertEqual(agent_main.main(["main.py"]), 1)
        self.assertFalse({name for name in set(sys.modules) - before if name.split(".")[0] in {"maa", "runtime_threads"}})



DISPATCH_BLOCK = (
    "\n"
    "from android_dispatch import android_target  # an Android emulator run loads no desktop module (agent/android)\n"
    "if __name__ == \"__main__\" and android_target():\n"
    "    from android.agent_main import main as android_main\n"
    "    raise SystemExit(android_main())\n"
)


def base_ref():
    """The upstream commit to compare with: $ANDROID_BASE_SHA (CI), else upstream/main or origin/main."""
    candidates = [os.environ.get("ANDROID_BASE_SHA"), "upstream/main", "origin/main"]
    for ref in filter(None, candidates):
        found = subprocess.run(["git", "merge-base", ref, "HEAD"], cwd=ROOT, capture_output=True, text=True)
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.strip()
    return None


class UpstreamMainTests(unittest.TestCase):
    def test_main_py_is_upstreams_plus_the_dispatch_block_only(self):
        base = base_ref()
        if base is None:
            self.skipTest("no upstream ref to compare with")
        upstream = subprocess.run(["git", "show", f"{base}:agent/main.py"], cwd=ROOT, capture_output=True,
                                  check=True).stdout.decode("utf-8")
        current = (AGENT / "main.py").read_text(encoding="utf-8")
        self.assertEqual(current.count(DISPATCH_BLOCK), 1)
        self.assertEqual(current.replace(DISPATCH_BLOCK, "", 1), upstream)


if __name__ == "__main__":
    unittest.main()

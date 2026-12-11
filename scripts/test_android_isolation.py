"""An Android run stays inside agent/android and the upstream modules it explicitly allows (docs/android-on-upstream-
design.md 2.2 and 2.3): python/python.exe -B scripts/test_android_isolation.py.

- A child interpreter started the way agent/main.py hands an Adb run over (PI_CONTROLLER of type Adb) registers the
  Android actions and drives the core paths with a fake controller: the read-only check (its main path and its
  duplicate-login failure path), a refused desktop connection (risk R7), a named tap after a focus pause, a gesture
  and a text input. Afterwards the upstream modules in sys.modules must be a subset of design 2.2(b)'s 18, and the
  forbidden ones (desktop input, windows, HUDs, tasks, upstream's action wrapper, telemetry and statistics upload)
  never appear.
- AST checks over agent/android/**: upstream modules are imported only from the whitelist and only the whitelisted
  names (design 2.2(c)); only runtime.py (and gesture.py's perform/lift, which AndroidRuntime.gesture calls) call a
  controller's input methods; target.py's shell reads are the only other controller call; pipeline actions are run
  only by AndroidRuntime's tap and swipe dispatch; the only task run is the message node.
- No Android code touches upstream's telemetry or diagnostic upload.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agent"
ANDROID = AGENT / "android"
sys.path.insert(0, str(AGENT))
# Upstream modules that must never be loaded by an Android run (design 2.2 and 2.3), telemetry and upload included:
# android.isolation's list, which the agent also checks at exit (one list, so the two cannot drift).
from android.isolation import FORBIDDEN_MODULES  # noqa: E402

# Design 2.2(b): the upstream modules an Android run may load (the closure of the allowed top-level imports).
ALLOWED_MODULES = frozenset({
    "account_state", "client_config", "diagnostics", "file_io", "game_view", "message_log", "navigation",
    "navigation.camera", "navigation.frames", "navigation.geometry", "navigation.heading", "navigation.matching",
    "navigation.models", "navigation.vision", "performance", "runtime_threads", "task_control", "vision",
})
# Upstream's telemetry and diagnostic upload (agent side): never imported by Android code.
TELEMETRY_MODULES = frozenset({"navigation.telemetry", "collection.statistics", "collection",
                               "navigation.gingerbread_pickup"})
# Design 2.2(c), the upstream names Android code may import, with what the port needed besides (game_view's frame
# check and navigation.models' exceptions, both reached by the old Android code through task_control; listed in
# docs/android-p2-method-map.md).
ALLOWED_NAMES = {
    "client_config": {"data_dir", "debug_dir", "parse_custom_param", "node_action_params"},
    # brief: the bounding AndroidEvidence applies; diagnostic_image: upstream's corner mask, whose applied box the
    # Android failure record lists (2026-12-07)
    "diagnostics": {"save_image", "FailureEvidence", "brief", "diagnostic_image"},
    # message_log: none since review round 1 (android.messages writes under logs/android/; upstream writes debug/)
    "performance": {"action_profile", "measure", "count"},
    "file_io": {"write_json"},
    # GAME_TIMEZONE: crystal_route's reset window and redeem_source's copied code list (step P4)
    "account_state": {"game_day", "GAME_TIMEZONE"},
    # the minimap's centre and radius: android.minimap (step P4; design 2.2(c) «navigation.models 的常量»)
    "navigation.models": {"NavigationError", "GameWindowClosed", "maps", "load_route", "MINIMAP_CENTER",
                          "MINIMAP_RADIUS"},
    "navigation.vision": {"Locator"},
    "navigation.camera": {"camera_heading"},
    "navigation.geometry": {"segment_distance"},
    # the Locator's own minimap sample and score surface, recomputed to measure its shape (android.minimap's ridge,
    # risk 501, 2026-12-10)
    "navigation.frames": {"minimap_sample"},
    "navigation.matching": {"correlation_rates"},
    "task_control": {"task_time"},
    "runtime_threads": {"configure_worker_threads", "cap_loaded_maafw_opencv", "start_parent_exit_watchdog"},
    "game_view": {"require_game_frame", "GameFrameSizeError"},
}


# Import roots Android code may use besides this package and the whitelisted upstream modules: the standard
# library, MaaFramework's binding, OpenCV and NumPy. Anything else (a telemetry SDK, agent/main.py) is refused.
EXTERNAL_ROOTS = frozenset(sys.stdlib_module_names) | {"__future__", "maa", "cv2", "numpy", "android"}


def upstream_tops() -> set[str]:
    """Top-level names of upstream's agent modules and packages (everything in agent/ but this work's)."""
    names = {path.stem for path in AGENT.glob("*.py")}
    names |= {path.name for path in AGENT.iterdir() if (path / "__init__.py").is_file()}
    return names - {"android", "android_dispatch", "main"}


def android_files():
    return sorted(ANDROID.rglob("*.py"))


CHILD = r"""
import json, os, sys, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

root, data = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(root / "agent"))
sys.path.insert(0, str(root / "scripts"))
os.environ["MAAFW_BINARY_PATH"] = str(root / "maafw")
os.environ["MAANIKKI_DATA_DIR"] = str(data)
os.environ["PI_CONTROLLER"] = json.dumps({"name": "nikki_android", "type": "Adb"})

from android_dispatch import controller_is_adb
assert controller_is_adb()  # agent/main.py's Android entry also needs a supported host (macOS); CI runs elsewhere too
import android.agent_main as agent_main
try:
    import fcntl  # noqa: F401
except ImportError:  # Windows CI: owner.lock is injected (as in test_android_backend.py); macOS takes the real lock
    patch("android.device.take_owner_lock", side_effect=lambda path: (
        path.parent.mkdir(parents=True, exist_ok=True), SimpleNamespace(close=lambda: None))[1]).start()
with patch("maa.agent.agent_server.AgentServer.register_custom_action", return_value=True):
    registered = agent_main.register_actions()
    from android.registration import android_action

import numpy as np
from test_android_actions import Scripted  # a scripted recogniser (test helper; agent/android modules only)
from test_android_backend import FOCUS_GAME, FOCUS_LAUNCHER, INFO, advancing_snapshots
os.environ["MAANIKKI_DATA_DIR"] = str(data)  # the test helpers point it elsewhere on import

# No Android path may reach upstream's writers (debug/messages, debug/on_error): any call is recorded.
import diagnostics
import message_log
upstream_writes = []


def upstream_writer(name):
    def record(*args, **kwargs):
        upstream_writes.append(name)
        raise AssertionError(f"upstream {name} reached from Android code")
    return record
message_log.write_message = upstream_writer("message_log.write_message")
diagnostics.write_message = upstream_writer("diagnostics.write_message")
for method in ("save", "republish"):
    setattr(diagnostics.FailureEvidence, method, upstream_writer(f"FailureEvidence.{method}"))
from android.target import AndroidTarget

state = SimpleNamespace(screen=None, lost=0, sent=[], texts=[], messages=[], touches=[])


class Job:
    job_id = 1
    status = SimpleNamespace(succeeded=True, pending=False, running=False)

    def wait(self):
        return SimpleNamespace(succeeded=True)


class Controller:
    def __init__(self, info):
        self.info = info

    def post_shell(self, command, timeout):
        if "mCurrentFocus" in command:
            focus = FOCUS_LAUNCHER if state.lost > 0 else FOCUS_GAME
            state.lost -= 1
            # The game's process as FOCUS_READING prints it (pidof and its stat line): the dispatch's last reading
            # must name it (android.runtime, Codex p7-confirm r1).
            stat = "4242 (com.papegames.infinitynikki) S " + " ".join(str(n) for n in range(1, 19)) + " 777 4096 512"
            output = focus + "__pidof=0:4242\n__stat=4242:" + stat + "\n"
        elif "pidof" in command:
            output = "4242\n__exit=0\n"
        else:
            output = None
        return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=output is not None, get=lambda: output))

    def post_screencap(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        return SimpleNamespace(wait=lambda: None, succeeded=True, get=lambda: frame)

    def post_touch_down(self, x, y, contact, pressure):
        state.touches.append("down")
        return Job()

    def post_touch_move(self, x, y, contact, pressure):
        state.touches.append("move")
        return Job()

    def post_touch_up(self, contact):
        state.touches.append("up")
        return Job()

    def post_input_text(self, text):
        state.texts.append(text)
        return Job()


def context_for(info):
    tasker = SimpleNamespace(controller=Controller(info), stopping=False, post_stop=Mock())
    return SimpleNamespace(
        tasker=tasker,
        run_recognition=lambda node, image, override=None: state.screen(node, (override or {}).get(node)),
        run_action_direct=lambda action, param: (state.sent.append(action), SimpleNamespace(success=True))[1],
        run_task=lambda entry, override: state.messages.append(
            (entry, override["MaaNikki_Daily_Message"]["focus"]["Node.Action.Starting"])))


snapshots = advancing_snapshots()
results = {"registered": registered}
argv = SimpleNamespace(node_name="MaaNikki_Android_Check", task_detail=SimpleNamespace(task_id=1),
                       custom_action_param="{}")
with patch.object(AndroidTarget, "touch_snapshot", side_effect=lambda timeout_s=None: next(snapshots)), \
        patch("time.sleep"):
    check = sys.modules["android.check_action"].AndroidCheckAction
    state.screen = Scripted(duck=True)
    results["check"] = check().run(context_for(INFO), argv)
    state.screen = Scripted(duplicate=True, duck=True)
    results["check on the duplicate login"] = check().run(context_for(INFO), argv)
    state.screen = Scripted(duck=True)
    results["check on a desktop connection"] = check().run(context_for({"type": "win32", "hwnd": 1}), argv)

    with patch("maa.agent.agent_server.AgentServer.register_custom_action", return_value=True):
        @android_action("test.android_isolation.paths")
        class Paths:
            def run(self, context, argv):
                from android import gesture, pages
                from android.runtime import AndroidRuntime
                rt = AndroidRuntime(context)
                state.lost = 2  # the first capture finds the launcher in front: the session pauses
                state.screen = Scripted(duck=True)
                out = {"menu": rt.key("menu", 0)}
                out["gesture"] = gesture.joystick_step(rt, rt.capture(), 270, 1, .2,
                                                       not_after=time.monotonic() + 60)
                out["text"] = pages.input_text_on_screen(rt, "ABC123", "a screen", lambda s, f, r: True)
                rt.evidence.republish([{"record": "on_error/x.json"}])  # declined: writes nothing
                return all(out.values()) and out
    results["paths"] = Paths().run(context_for(INFO), SimpleNamespace(node_name="MaaNikki_Android_Paths",
                                                                      task_detail=SimpleNamespace(task_id=2)))

results["sent"] = list(state.sent)
results["touches"] = state.touches
results["texts"] = state.texts
results["messages"] = list(state.messages)

# Every registered task action (step P4) through the wrapper, on the fake controller: its main path (the action's
# call reaching its flow with the real AndroidRuntime the action built: here a stand-in for the flow that taps the duck
# through that runtime) and a failure path (the real flow on the 「重复登录提醒」, a stop screen every flow recognises
# first: nothing sent, its frame saved). The dev actions with the runner's switch: crystal_route's real flow on the same
# screen, walk_probe's real flow with parameters it refuses; without the switch both are refused before their flow.
from importlib import import_module
import android.dev_actions as dev_actions
import android.task_actions as task_actions
FLOWS = {"MailboxAction": "mailbox", "MonthlyPassAction": "monthly", "WeeklyFreeGiftsAction": "shop",
         "RedeemCodesAction": "redeem", "DigAction": "dig", "ZhaoxiAction": "daily", "XinghaiAction": "daily",
         "WalkProbeAction": "walk_probe", "CrystalRouteAction": "crystal_route"}
DEV = {"WalkProbeAction": ("MaaNikki_AndroidWalkProbe", {"kind": "android_walk_probe", "map": "miraland",
                                                         "hint": [1, 2], "target": [3, 4], "timeout": 9999}),
       "CrystalRouteAction": ("MaaNikki_AndroidCrystalRoute", {"kind": "android_crystal_route"})}
task_results = {}
with patch.object(AndroidTarget, "touch_snapshot", side_effect=lambda timeout_s=None: next(snapshots)), \
        patch("time.sleep"):
    for number, (cls_name, module) in enumerate(FLOWS.items(), 10):
        cls = getattr(task_actions, cls_name, None) or getattr(dev_actions, cls_name)
        entry, param = DEV.get(cls_name, (f"MaaNikki_Android_{cls_name[:-6]}", {}))
        argv = SimpleNamespace(node_name=entry, custom_action_param=json.dumps(param),
                               task_detail=SimpleNamespace(task_id=number, entry=entry))
        env = {dev_actions.DEV_ENTRIES_ENV: entry} if cls_name in DEV else {}
        flow = import_module(f"android.{module}")
        seen = {}

        def stand_in(rt, *args, seen=seen):
            seen["runtime"] = type(rt).__name__
            state.screen = Scripted(duck=True)
            return rt.key("menu", 0)
        # The open world when the action starts: the previous action's failure path left the 「重复登录提醒」 up, on
        # which every task action now stops before its flow (android.signin.take's first look).
        state.screen = Scripted(duck=True)
        sent_before = len(state.sent)
        with patch.dict(os.environ, env), patch.object(flow, "run", stand_in):
            main = cls().run(context_for(INFO), argv)
        main_sent = len(state.sent) - sent_before
        state.screen = Scripted(duplicate=True, duck=True)
        sent_before, scenes_before = len(state.sent), len(list(data.rglob("on_error/*.json")))
        with patch.dict(os.environ, env):
            failed = cls().run(context_for(INFO), argv)
        record = {"main": main, "main runtime": seen.get("runtime"), "main sent": main_sent, "failure": failed,
                  "failure sent": len(state.sent) - sent_before,
                  "failure scenes": len(list(data.rglob("on_error/*.json"))) - scenes_before}
        if cls_name in DEV:
            with patch.dict(os.environ, {dev_actions.DEV_ENTRIES_ENV: ""}), \
                    patch.object(flow, "run", side_effect=AssertionError("ran without the switch")):
                record["without the switch"] = cls().run(context_for(INFO), argv)
        task_results[cls_name] = record
results["tasks"] = task_results

# Every import statement anywhere in agent/android (nested ones included) executed, so that the module check below
# covers what any path of any task could load.
import ast as _ast


def load(name):
    try:
        return import_module(name)
    except ModuleNotFoundError:
        if name.split(".")[0] in sys.stdlib_module_names:  # another host's module (msvcrt, fcntl): never this one's
            return None
        raise
for path in sorted((root / "agent" / "android").glob("*.py")):
    for node in _ast.walk(_ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, _ast.ImportFrom) and node.module and not node.level:
            module = load(node.module)
            for alias in node.names:
                if module is not None and not hasattr(module, alias.name):
                    load(f"{node.module}.{alias.name}")
        elif isinstance(node, _ast.Import):
            for alias in node.names:
                load(alias.name)
results["messages after tasks"] = [text for _entry, text in state.messages]
results["upstream writes"] = upstream_writes
results["data files"] = sorted(path.relative_to(data).as_posix() for path in data.rglob("*") if path.is_file())
tops = set(json.loads(sys.argv[3]))
results["upstream modules"] = sorted(name for name in sys.modules if name.split(".")[0] in tops)
from android.isolation import isolation_line
results["isolation line"] = isolation_line()  # what the agent logs at exit (android.agent_main)
print(json.dumps(results))
"""


class ChildRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = tempfile.TemporaryDirectory()
        cls.addClassCleanup(data.cleanup)
        env = {key: value for key, value in os.environ.items()
               if key not in ("PI_CONTROLLER", "MAANIKKI_DATA_DIR", "MAANIKKI_CONFIG_DIR")}
        env["MAAFW_BINARY_PATH"] = str(ROOT / "maafw")
        # -X utf8: -I ignores PYTHONUTF8, and Windows consoles default to cp1252 (the child prints ASCII JSON anyway).
        result = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", "-c", CHILD, str(ROOT), data.name,
             json.dumps(sorted(upstream_tops()))],
            capture_output=True, text=True, encoding="utf-8", timeout=180, env=env, cwd=tempfile.gettempdir())
        cls.result = result
        lines = result.stdout.strip().splitlines()
        cls.outcome = json.loads(lines[-1]) if result.returncode == 0 and lines else None

    def setUp(self):
        self.assertIsNotNone(self.outcome, self.result.stderr[-3000:])

    def test_the_core_paths_ran(self):
        self.assertEqual(self.outcome["registered"], ["android.check_action", "android.task_actions",
                                                     "android.dev_actions"])
        self.assertIs(self.outcome["check"], True)
        self.assertIs(self.outcome["check on the duplicate login"], False)
        self.assertIs(self.outcome["check on a desktop connection"], False)
        self.assertEqual(self.outcome["paths"], {"menu": True, "gesture": True, "text": True})
        self.assertEqual(self.outcome["sent"], ["Click"])  # the duck: one tap, nothing from the checks
        # the joystick: down, the ramp's moves (gesture.RAMP_MOVES, read from the source: this process imports no
        # agent module), up
        tree = ast.parse((AGENT / "android" / "gesture.py").read_text(encoding="utf-8"))
        moves = next(node.value.value for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], "id", None) == "RAMP_MOVES")
        self.assertEqual(self.outcome["touches"], ["down"] + ["move"] * moves + ["up"])
        self.assertEqual(self.outcome["texts"], ["ABC123"])
        notices = [text for _entry, text in self.outcome["messages"]]
        # The first capture of the paths found the launcher in front: the session paused and resumed.
        self.assertIn("游戏已离开前台，任务暂停；切回无限暖暖后自动继续。", notices)
        self.assertIn("游戏已回到前台，任务继续。", notices)
        self.assertTrue(any("当前连接不是安卓模拟器" in text for text in notices))  # the refused connection
        self.assertEqual({entry for entry, _text in self.outcome["messages"]}, {"MaaNikki_Daily_Message"})

    def test_every_task_action_ran_its_main_and_its_failure_path(self):
        tasks = self.outcome["tasks"]
        self.assertEqual(set(tasks), {"MailboxAction", "MonthlyPassAction", "WeeklyFreeGiftsAction",
                                      "RedeemCodesAction", "DigAction", "ZhaoxiAction", "XinghaiAction",
                                      "WalkProbeAction", "CrystalRouteAction"})
        for name, record in tasks.items():
            with self.subTest(action=name):
                # main: the flow got the real runtime and its one tap reached the fake controller
                self.assertEqual((record["main"], record["main runtime"], record["main sent"]),
                                 (True, "AndroidRuntime", 1))
                self.assertIs(record["failure"], False)
                self.assertEqual(record["failure sent"], 0)  # nothing sent on the failure path
                if name != "WalkProbeAction":  # (its refused parameters stop before any frame)
                    self.assertGreaterEqual(record["failure scenes"], 1)  # the frame saved (logs/android/on_error)
                if name in ("WalkProbeAction", "CrystalRouteAction"):
                    self.assertIs(record["without the switch"], False)
        notices = self.outcome["messages after tasks"]
        self.assertTrue(any("不在当前系统开放" in text for text in notices))  # the dev switch's refusal

    def test_only_the_allowed_upstream_modules_were_loaded(self):
        loaded = set(self.outcome["upstream modules"])
        self.assertTrue(loaded)  # the check did load some (it would be suspicious otherwise)
        self.assertLessEqual(loaded, ALLOWED_MODULES, sorted(loaded - ALLOWED_MODULES))
        self.assertEqual(loaded & FORBIDDEN_MODULES, set())
        self.assertEqual({name for name in loaded if name.split(".")[0] in ("daily", "action", "collection")}, set())

    def test_nothing_was_written_where_the_desktop_collector_looks(self):
        # client/src-tauri/src/commands/utils.rs get_logs_dir() = <data>/debug, walked by task_diagnostics.rs
        # capture_task_start/discover_files for log tails and on_error/ frames of a failed desktop task.
        files = self.outcome["data files"]
        self.assertTrue(any(name.startswith("logs/android/on_error/") for name in files), files)  # the check's scene
        self.assertTrue(any(name.startswith("logs/android/messages/") for name in files), files)
        self.assertEqual([name for name in files if name.split("/")[0].lower() == "debug"], [])
        self.assertEqual(self.outcome["upstream writes"], [])  # patched in the child to record and raise
        allowed = ("logs/android/", "logs/android-input.jsonl", "logs/performance/", "config/android-input/")
        self.assertEqual([name for name in files if not name.startswith(allowed)], [])

    def test_no_telemetry_or_upload_module_was_loaded(self):
        self.assertEqual(set(self.outcome["upstream modules"]) & TELEMETRY_MODULES, set())

    def test_the_exit_line_reports_the_same_check(self):
        from android import isolation
        self.assertEqual(self.outcome["isolation line"], isolation.CLEAN_LINE)


class ExitLineTests(unittest.TestCase):
    """android.isolation's line, which android.agent_main writes to the agent log once, however the agent ends."""

    def test_the_line_names_the_forbidden_modules_loaded(self):
        import io
        from android import isolation
        self.assertEqual(isolation.isolation_line(["android", "android.runtime", "diagnostics", "cv2"]),
                         "android isolation: no upstream platform module loaded")
        self.assertEqual(isolation.isolation_line(["android", "registration", "daily.runtime", "game_hud"]),
                         "android isolation: upstream platform module loaded: daily.runtime, game_hud, registration")
        self.assertTrue(TELEMETRY_MODULES <= FORBIDDEN_MODULES)
        out = io.StringIO()
        from unittest.mock import patch
        with patch.dict(sys.modules, {"tall_window": object()}):
            self.assertTrue(isolation.Reporter().report(out))
        self.assertEqual(out.getvalue(), "android isolation: upstream platform module loaded: tall_window\n")
        self.assertTrue(out.getvalue().isascii())

    def test_the_line_is_written_once_per_reporter(self):
        import io
        from android import isolation
        reporter, out = isolation.Reporter(), io.StringIO()
        self.assertEqual([reporter.report(out), reporter.report(out), reporter.report(out)], [True, False, False])
        self.assertEqual(out.getvalue().count("android isolation: "), 1)

    def test_a_file_descriptor_gets_the_line_directly(self):
        from android import isolation
        read_end, write_end = os.pipe()
        try:
            with os.fdopen(write_end, "w") as stream:  # closed before the read: a failed write gives EOF, no hang
                isolation.Reporter().report(stream, modules=["android", "game_hud"])
            with os.fdopen(read_end, "rb", closefd=False) as reader:
                written = reader.read()
            self.assertEqual(written, b"android isolation: upstream platform module loaded: game_hud\n")
        finally:
            os.close(read_end)

    def test_a_broken_or_stalled_stream_neither_raises_nor_blocks(self):
        import threading
        import time
        from android import isolation
        self.assertTrue(isolation.Reporter().report(_Broken()))
        released = threading.Event()
        stalled = _Stalled(released)
        started = time.monotonic()
        try:
            self.assertTrue(isolation.Reporter(timeout=0.2).report(stalled))
            self.assertLess(time.monotonic() - started, 5)  # bounded by the timeout, not by the stream
        finally:
            released.set()
        self.assertTrue(stalled.entered.wait(5))  # the worker may reach write() only after the 0.2 s join expired


class _Broken:
    def write(self, text):
        raise OSError("closed")


class _Stalled:
    """A stream whose write waits until released (a client that stopped reading stderr)."""

    def __init__(self, released):
        import threading
        self.released, self.entered = released, threading.Event()

    def write(self, text):
        self.entered.set()
        self.released.wait(30)

    def flush(self):
        pass


def imports(path):
    """(module, names or None for a plain import, line) of every import in ``path``, nested ones included."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, None, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                yield "." * node.level + (node.module or ""), [a.name for a in node.names], node.lineno
            else:
                yield node.module, [alias.name for alias in node.names], node.lineno


def calls(path):
    """(attribute name, enclosing function name, first argument node, line) of every ``x.attr(...)`` call."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                found.append((child.func.attr, function, child.args[0] if child.args else None, child.lineno))
            visit(child, name)
    visit(tree, None)
    return found


class StaticTests(unittest.TestCase):
    def test_android_code_imports_only_whitelisted_upstream_modules_and_names(self):
        tops = upstream_tops()
        problems = []
        for path in android_files():
            for module, names, line in imports(path):
                where = f"{path.relative_to(ROOT)}:{line}"
                if module.startswith("."):
                    problems.append(f"{where}: relative import {module}")
                    continue
                root = module.split(".")[0]
                if root == "main":
                    problems.append(f"{where}: import of agent/main.py")
                    continue
                if root not in tops:
                    if root not in EXTERNAL_ROOTS:
                        problems.append(f"{where}: {module} is neither upstream-whitelisted nor an allowed root")
                    continue  # this package, the standard library, maa, cv2, numpy
                if names is None:
                    problems.append(f"{where}: import {module} (only from-imports of whitelisted names)")
                elif module not in ALLOWED_MODULES or module not in ALLOWED_NAMES:
                    problems.append(f"{where}: from {module} import {names}")
                else:
                    extra = set(names) - ALLOWED_NAMES[module]
                    if extra:
                        problems.append(f"{where}: from {module} import {sorted(extra)}")
        self.assertEqual(problems, [])

    def test_no_android_code_imports_telemetry_or_upload(self):
        problems = []
        for path in android_files():
            for module, names, line in imports(path):
                if module in TELEMETRY_MODULES or module.split(".")[0] == "collection" or \
                        any(module == m.rsplit(".", 1)[0] and n == m.rsplit(".", 1)[1] for n in names or ()
                            for m in TELEMETRY_MODULES if "." in m):
                    problems.append(f"{path.relative_to(ROOT)}:{line}: {module} {names}")
            for attr, _function, _arg, line in calls(path):
                if attr in ("upload", "record_route_telemetry", "summarize_route_telemetry", "flush_route_telemetry"):
                    problems.append(f"{path.relative_to(ROOT)}:{line}: .{attr}(")
        self.assertEqual(problems, [])

    def test_only_the_runtime_sends_input_to_the_controller(self):
        # Every post_* call in agent/android, by file and function. Input: only runtime.py (taps and swipes go through
        # run_action_direct there; post_input_text in input_text; post_screencap in _capture) and gesture.py's perform
        # (its step sender _send_steps) and lift, which AndroidRuntime.gesture calls. target.py's post_shell is the
        # device read (focus, process, touch state), not input; post_stop is the tasker's (stopping the queue).
        allowed = {
            ("runtime.py", "post_input_text"): {"input_text"},
            ("runtime.py", "post_screencap"): {"_capture"},
            # every tasker stop goes through the queued-lift guard (review round 1 of P2, finding 2)
            ("device.py", "post_stop"): {"post_stop_unless_lift_queued"},
            # the steered hold (risk 805): its down in _steer_steps, its moves in _steer_move, its lift by lift()
            ("gesture.py", "post_touch_down"): {"_send_steps", "_steer_steps"},
            ("gesture.py", "post_touch_move"): {"_send_steps", "_steer_move"},
            ("gesture.py", "post_touch_up"): {"_send_steps", "post"},  # lift's inner post()
            ("target.py", "post_shell"): {"_shell"},
        }
        seen = {}
        for path in android_files():
            for attr, function, _arg, line in calls(path):
                if attr.startswith("post_"):
                    seen.setdefault((path.name, attr), set()).add(function)
        self.assertEqual(seen, allowed)
        # gesture.py's senders are reached only from perform and lift.
        source = (ANDROID / "gesture.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        self.assertIn("_send_steps", {n.func.id for n in ast.walk(functions["perform"])
                                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)})
        self.assertIn("post", {n.name for n in ast.walk(functions["lift"]) if isinstance(n, ast.FunctionDef)})
        callers = {name for name, node in functions.items()
                   if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_send_steps"
                          for n in ast.walk(node))}
        self.assertEqual(callers, {"perform"})
        for sender, caller in (("_steer_steps", "perform_steered"), ("_steer_move", "_steer_steps")):
            self.assertEqual({name for name, node in functions.items()
                              if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == sender
                                     for n in ast.walk(node))}, {caller})
        # perform and lift are reached from AndroidRuntime only: no other module imports them or calls
        # gesture.perform / gesture.lift (gesture.py itself calls lift from perform).
        importers = {path.name for path in android_files() for module, names, _l in imports(path)
                     if module == "android.gesture" and set(names or ()) & {"perform", "lift", "_send_steps", "perform_steered", "_steer_steps", "_steer_move"}}
        self.assertEqual(importers, {"runtime.py"})
        attribute_users = {path.name for path in android_files() for attr, _f, _a, _l in calls(path)
                           if attr in ("perform", "lift", "_send_steps", "perform_steered", "_steer_steps",
                                       "_steer_move")}
        self.assertEqual(attribute_users, set())

    def test_pipeline_actions_run_only_in_the_tap_dispatch_and_only_the_message_node_runs(self):
        problems = []
        for path in android_files():
            for attr, function, arg, line in calls(path):
                where = f"{path.relative_to(ROOT)}:{line}"
                if attr in ("run_action", "run_action_direct") and not (
                        path.name == "runtime.py" and function == "_android_dispatch" and attr == "run_action_direct"):
                    problems.append(f"{where}: {attr} in {function}")
                if attr == "run_task" and not (isinstance(arg, ast.Constant) and arg.value == "MaaNikki_Daily_Message"):
                    problems.append(f"{where}: run_task in {function}")
                if attr in ("clone",):
                    problems.append(f"{where}: {attr}")
        self.assertEqual(problems, [])

    def test_upstreams_foreground_input_and_task_session_are_never_named(self):
        for path in android_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | \
                {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            with self.subTest(path=path.name):
                self.assertFalse(names & {"ForegroundInput", "BackgroundInput", "task_session", "agent_action",
                                          "unhover", "ensure_hud"})


if __name__ == "__main__":
    unittest.main()

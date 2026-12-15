"""Headless Android runner (scripts/android/runner.py), offline parts: python scripts/test_android_runner.py

The device run itself is the P7 acceptance; here: the controller's masks, option resolution, the exact entry list, the
timeouts that end in the ADB restart advice, the agent's environment, the host-unique device lock, the agent's
message log and the framework-log summary.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import runner  # noqa: E402
from android import device  # noqa: E402


def own_signal_handlers(case):
    """SIGINT and SIGTERM set to the test's own handlers until it ends, so a restore check does not depend on what the
    process inherited (a background job of a non-interactive shell, nohup's included, starts Python with SIGINT
    ignored). Returns the handlers and the signals that reached them (none should: while the runner runs, its own
    handlers take every signal)."""
    import signal
    reached, handlers = [], {}
    for number in (signal.SIGINT, signal.SIGTERM):
        handlers[number] = lambda signum, _frame: reached.append(signum)
        case.addCleanup(signal.signal, number, signal.signal(number, handlers[number]))
    return handlers, reached


def signal_handlers():
    import signal
    return {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.interface = runner.android_interface()
        self.handlers, self.reached = own_signal_handlers(self)

    def test_the_overlay_masks_are_maatouch_and_raw_with_gzip(self):
        self.assertEqual(runner.masks(runner.controller_definition(self.interface)), (4, 4))
        for bad in ({"input": "Minitouch", "screencap": "RawByNetcat"}, {"input": "Maatouch"}, {}):
            with self.subTest(adb=bad), self.assertRaises(runner.RunnerError):
                runner.masks({"adb": bad})
        self.assertEqual(runner.masks({"adb": {"input": ["Maatouch", "AdbShell"], "screencap": "Encode"}}), (5, 2))

    def test_options_resolve_to_defaults_or_the_chosen_case(self):
        self.assertEqual(runner.task_override(self.interface, "MaaNikki_Android_Check", {}), [])
        with self.assertRaises(runner.RunnerError):
            runner.task_override(self.interface, "MaaNikki_Android_Check", {"Nope": "x"})
        with self.assertRaises(runner.RunnerError):
            runner.task_override(self.interface, "MaaNikki_DoesNotExist", {})
        interface = {"controller": [{"name": "nikki_android", "type": "Adb"}], "resource": [], "import": [],
                     "task": [{"entry": "E", "pipeline_override": {"E": {"x": 1}}, "option": ["Mode"]},
                              {"entry": "W", "controller": ["nikki_windows"]}],
                     "option": {"Mode": {"default_case": "A", "cases": [
                         {"name": "A", "pipeline_override": {"N": {"a": 1}}},
                         {"name": "B", "pipeline_override": {"N": {"b": 1}}}]}}}
        self.assertEqual(runner.task_override(interface, "E", {}), [{"E": {"x": 1}}, {"N": {"a": 1}}])
        self.assertEqual(runner.task_override(interface, "E", {"Mode": "B"}), [{"E": {"x": 1}}, {"N": {"b": 1}}])
        with self.assertRaises(runner.RunnerError):
            runner.task_override(interface, "E", {"Mode": "C"})
        with self.assertRaises(runner.RunnerError):
            runner.task_override(interface, "W", {})  # limited to another controller

    def test_a_blocking_step_that_overruns_ends_with_the_adb_advice(self):
        self.assertEqual(runner.within(1, "quick", lambda: 7), 7)
        release = threading.Event()
        try:
            with self.assertRaises(runner.RunnerError) as caught:
                runner.within(0.05, "连接模拟器", release.wait)  # cannot finish before the test releases it
        finally:
            release.set()
        self.assertIn("adb kill-server", str(caught.exception))
        with self.assertRaises(ValueError):
            runner.within(1, "raises", lambda: (_ for _ in ()).throw(ValueError("x")))

    def test_the_adb_check_has_a_timeout(self):
        with patch("runner.subprocess.run", side_effect=subprocess.TimeoutExpired("adb", 8)), \
                self.assertRaises(runner.RunnerError) as caught:
            runner.adb_alive("adb", "127.0.0.1:5555")
        self.assertIn("adb kill-server", str(caught.exception))
        done = subprocess.CompletedProcess([], 0, stdout="maanikki-ok\n", stderr="")
        with patch("runner.subprocess.run", return_value=done) as run:
            runner.adb_alive("adb", "127.0.0.1:5555")
        self.assertIn("timeout", run.call_args.kwargs)
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="error: closed")
        with patch("runner.subprocess.run", return_value=failed), self.assertRaises(runner.RunnerError):
            runner.adb_alive("adb", "127.0.0.1:5555")

    def test_the_agent_gets_the_controller_and_its_own_data_root(self):
        controller = runner.controller_definition(self.interface)
        with patch.dict("os.environ", {"pi_controller": "stale", "PI_CONTROLLER": "stale"}):
            env = runner.agent_environment(controller, Path("/tmp/runner-data"))
        self.assertEqual(json.loads(env["PI_CONTROLLER"])["type"], "Adb")
        self.assertNotIn("pi_controller", env)
        # str(Path(...)): Windows spells the same path with backslashes.
        self.assertEqual(env["MAANIKKI_DATA_DIR"], str(Path("/tmp/runner-data")))
        self.assertNotIn("MAANIKKI_RESOURCE_ROOT", env)  # the old stack's app_paths variable; nothing reads it

    def test_the_log_summary_quotes_the_method_lines(self):
        prefix = "[2026-11-25 22:40:14.177][INF][Px1][Tx2][InputAgent.cpp][L37][MaaNS::X]"
        log = "\n".join([prefix + ' [methods=4] [method_vector=["Maatouch"]]',
                         prefix + ' [methods=4] [method_set=["RawWithGzip"]]',
                         prefix + " Testing RawWithGzip ", prefix + " other line"])
        summary = runner.methods_in_log(log)
        self.assertEqual((summary["input"], summary["screencap_tested"]), (["Maatouch"], ["RawWithGzip"]))
        self.assertEqual((summary["maatouch"], summary["minitouch"]), (True, False))
        self.assertEqual(len(summary["lines"]), 3)

    def test_options_with_several_cases(self):
        interface = {"controller": [{"name": "nikki_android", "type": "Adb"}], "resource": [], "import": [],
                     "task": [{"entry": "E", "option": ["Pages"]}],
                     "option": {"Pages": {"type": "checkbox", "default_case": ["A", "B"], "cases": [
                         {"name": "A", "pipeline_override": {"N": {"a": 1}}},
                         {"name": "B", "pipeline_override": {"N": {"b": 1}}}]}}}
        self.assertEqual(runner.task_override(interface, "E", {}), [{"N": {"a": 1}}, {"N": {"b": 1}}])
        self.assertEqual(runner.task_override(interface, "E", {"Pages": "B"}), [{"N": {"b": 1}}])
        self.assertEqual(runner.task_override(interface, "E", {"Pages": "A,B"}), [{"N": {"a": 1}}, {"N": {"b": 1}}])
        single = {**interface, "option": {"Pages": {**interface["option"]["Pages"], "type": "switch",
                                                    "default_case": "A"}}}
        with self.assertRaises(runner.RunnerError):
            runner.task_override(single, "E", {"Pages": "A,B"})  # one case only
        switches = {"MaaNikki_Android_Dig": ["MaaNikki_Android_DigRepeat"],
                    "MaaNikki_Android_Realm": ["MaaNikki_Android_RealmSpend", "MaaNikki_Android_RealmLevelFuming"],
                    "MaaNikki_Android_Zhaoxi": ["MaaNikki_Android_ZhaoxiPhoto", "MaaNikki_Android_ZhaoxiMonster",
                                                "MaaNikki_Android_ZhaoxiJihua"],
                    "MaaNikki_Android_Xinghai": ["MaaNikki_Android_XinghaiPhoto", "MaaNikki_Android_XinghaiLike"],
                    "MaaNikki_Android_MonthlyExchange": ["MaaNikki_Android_ExchangeSpend"]}
        for entry in runner.PUBLIC_ENTRIES:  # the dig, the realm and the two daily tasks have options, each off by default
            expected = [{node: {"enabled": False}} for node in switches.get(entry, [])]
            self.assertEqual(runner.task_override(self.interface, entry, {}), expected)
        self.assertEqual(runner.task_override(self.interface, "MaaNikki_Android_Dig", {"AndroidDigRepeat": "Yes"}),
                         [{"MaaNikki_Android_DigRepeat": {"enabled": True}}])
        self.assertEqual(runner.task_override(self.interface, "MaaNikki_Android_Realm", {"AndroidRealmSpend": "Yes"}),
                         [{"MaaNikki_Android_RealmSpend": {"enabled": True}},
                          {"MaaNikki_Android_RealmLevelFuming": {"enabled": False}}])
        self.assertEqual(runner.task_override(self.interface, "MaaNikki_Android_Realm", {"AndroidRealmLevel": "Fuming"}),
                         [{"MaaNikki_Android_RealmSpend": {"enabled": False}},
                          {"MaaNikki_Android_RealmLevelFuming": {"enabled": True}}])
        for entry, option, node in (("MaaNikki_Android_Zhaoxi", "AndroidZhaoxiPhoto", "MaaNikki_Android_ZhaoxiPhoto"),
                                    ("MaaNikki_Android_Xinghai", "AndroidXinghaiPhoto", "MaaNikki_Android_XinghaiPhoto"),
                                    ("MaaNikki_Android_Xinghai", "AndroidXinghaiLike", "MaaNikki_Android_XinghaiLike"),
                                    ("MaaNikki_Android_Zhaoxi", "AndroidZhaoxiMonster", "MaaNikki_Android_ZhaoxiMonster"),
                                    ("MaaNikki_Android_Zhaoxi", "AndroidZhaoxiJihua", "MaaNikki_Android_ZhaoxiJihua"),
                                    ("MaaNikki_Android_MonthlyExchange", "AndroidExchangeSpend",
                                     "MaaNikki_Android_ExchangeSpend")):
            expected = [{n: {"enabled": n == node}} for n in switches[entry]]
            self.assertEqual(runner.task_override(self.interface, entry, {option: "Yes"}), expected)
        with self.assertRaises(runner.RunnerError):  # a desktop task is limited to the desktop controllers
            runner.task_override(self.interface, "MaaNikki_MonthlyPass", {})

    def test_tasks_lists_the_twelve_public_entries_and_no_desktop_task(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(runner.main(["tasks"]), 0)
        entries = [line.split("\t")[0] for line in out.getvalue().splitlines()]
        self.assertEqual(sorted(entries), sorted(runner.PUBLIC_ENTRIES))
        self.assertEqual(len(entries), 12)
        overlay = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(task["entry"] for task in overlay["task"]), sorted(runner.PUBLIC_ENTRIES))
        nodes = json.loads((ROOT / "resource_android/pipeline/android_entries.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(nodes), sorted(runner.PUBLIC_ENTRIES))
        self.assertFalse(set(runner.RUNNER_DEV_ENTRIES) & set(runner.PUBLIC_ENTRIES))

    def test_only_an_entry_of_the_exact_list_runs(self):
        for entry in ("MaaNikki_Mailbox", "MaaNikki_AndroidCheck", "MaaNikki_Android_HudDuck", "X"):
            with self.subTest(entry=entry), patch.object(runner, "take_device_lock") as lock, \
                    patch.object(runner, "_run") as run, self.assertRaises(runner.RunnerError):
                runner.run(runner.build_parser().parse_args(["run", entry, "--purpose", "t"]))
            lock.assert_not_called()  # refused before the device lock and before anything touches the device
            run.assert_not_called()
        for entry in (*runner.PUBLIC_ENTRIES, *runner.RUNNER_DEV_ENTRIES):
            handle = Mock()
            with self.subTest(entry=entry), patch.object(runner, "take_device_lock", return_value=handle), \
                    patch.object(runner, "_run", return_value=0) as run:
                self.assertEqual(runner.run(runner.build_parser().parse_args(["run", entry, "--purpose", "t"])), 0)
            run.assert_called_once()
            handle.close.assert_called_once()

    def test_the_dev_entries_get_their_own_override_and_the_switch_for_that_run_only(self):
        self.assertEqual(runner.dev_override(runner.CRYSTAL_ROUTE, {}),
                         [{runner.CRYSTAL_ROUTE: {"custom_action_param": {"kind": "android_crystal_route"}}}])
        param = runner.dev_override(runner.WALK_PROBE, {"hint": "1,2", "target": "3,4"})[0][runner.WALK_PROBE]
        self.assertEqual(param["custom_action_param"]["hint"], [1.0, 2.0])
        self.assertNotIn("jump", param["custom_action_param"])
        param = runner.dev_override(runner.WALK_PROBE, {"hint": "1,2", "target": "3,4", "jump": "single"})
        self.assertEqual(param[0][runner.WALK_PROBE]["custom_action_param"]["jump"], "single")
        param = runner.dev_override(runner.WALK_PROBE, {"hint": "1,2", "target": "3,4", "float": "3",
                                                        "float_at": "0.2", "observe": "8", "hold": "3"})
        self.assertEqual({k: param[0][runner.WALK_PROBE]["custom_action_param"][k] for k in ("float", "float_at",
                                                                                            "observe", "hold")},
                         {"float": 3, "float_at": 0.2, "observe": 8.0, "hold": 3.0})
        look = runner.dev_override(runner.CRYSTAL_ROUTE, {"look": "星梦群屿·主岛"})[0][runner.CRYSTAL_ROUTE]
        self.assertEqual(look["custom_action_param"], {"kind": "android_crystal_route", "look": "星梦群屿·主岛"})
        for mode in ("look", "collect", "walk"):
            tree = runner.dev_override(runner.CRYSTAL_ROUTE, {"tree": mode})[0][runner.CRYSTAL_ROUTE]
            self.assertEqual(tree["custom_action_param"], {"kind": "android_crystal_route", "tree": mode})
        for mode in ("card", "bell", "choose", "zoom", "view", "leave"):
            scan = runner.dev_override(runner.CRYSTAL_ROUTE, {"scan": mode})[0][runner.CRYSTAL_ROUTE]
            self.assertEqual(scan["custom_action_param"], {"kind": "android_crystal_route", "scan": mode})
        walk = runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": " 2:12 "})[0][runner.CRYSTAL_ROUTE]
        self.assertEqual(walk["custom_action_param"], {"kind": "android_crystal_route", "walk": "2:12"})
        walk = runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": "2:13-21"})[0][runner.CRYSTAL_ROUTE]  # lead 46
        self.assertEqual(walk["custom_action_param"], {"kind": "android_crystal_route", "walk": "2:13-21"})
        walk = runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": "3:31-33", "float_cap": " 2.85"})[0][runner.CRYSTAL_ROUTE]
        self.assertEqual(walk["custom_action_param"],  # lead 58: dev only, with walk only
                         {"kind": "android_crystal_route", "walk": "3:31-33", "float_cap": "2.85"})
        for bad in ({"float_cap": "2.85"}, {"route": "3", "float_cap": "2.85"}, {"walk": "3:33", "float_cap": "x"},
                    {"walk": "3:33", "float_cap": "-1"}):
            with self.assertRaises(runner.RunnerError):
                runner.dev_override(runner.CRYSTAL_ROUTE, bad)
        walk = runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": "2:49", "steer": " chain"})[0][runner.CRYSTAL_ROUTE]
        self.assertEqual(walk["custom_action_param"],  # lead 82 (risk 807): dev only, with walk only
                         {"kind": "android_crystal_route", "walk": "2:49", "steer": "chain"})
        for bad in ({"steer": "chain"}, {"route": "2", "steer": "chain"}, {"walk": "2:49", "steer": "leg"},
                    {"look": "无界枢纽", "steer": "chain"}):
            with self.subTest(steer=bad), self.assertRaises(runner.RunnerError):
                runner.dev_override(runner.CRYSTAL_ROUTE, bad)
        for bad in ("2", "2:x", "2:12:1", "", "123:1", "2:-3", "2:1-2-3"):
            with self.subTest(walk=bad), self.assertRaises(runner.RunnerError):
                runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": bad})
        with self.assertRaises(runner.RunnerError):
            runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": "2:12", "scan": "card"})
        for entry, chosen in ((runner.CRYSTAL_ROUTE, {"x": "1"}), (runner.CRYSTAL_ROUTE, {"look": " "}),
                              (runner.CRYSTAL_ROUTE, {"tree": "drain"}), (runner.CRYSTAL_ROUTE, {"scan": "route"}),
                              (runner.CRYSTAL_ROUTE, {"scan": "bell", "tree": "look"}),
                              (runner.CRYSTAL_ROUTE, {"tree": "look", "look": "无界枢纽"}),
                              (runner.CRYSTAL_ROUTE, {"look": "a", "x": "1"}), (runner.WALK_PROBE, {"hint": "1,2"}),
                              (runner.WALK_PROBE, {"hint": "1,2", "target": "3,4", "jump": "float"}),
                              (runner.WALK_PROBE, {"hint": "1,2", "target": "3,4", "jump": "1"}),
                              (runner.WALK_PROBE, {"hint": "1,2", "target": "3,4", "float": "two"}),
                              (runner.WALK_PROBE, {"hint": "1,2", "target": "3,4", "float": "2.5"}),
                              (runner.WALK_PROBE, {"hint": "a,b", "target": "1,2"}), ("MaaNikki_Android_Check", {})):
            with self.subTest(entry=entry, chosen=chosen), self.assertRaises(runner.RunnerError):
                runner.dev_override(entry, chosen)
        controller = runner.controller_definition(self.interface)
        with patch.dict("os.environ", {runner.DEV_ENTRIES_ENV: "stale"}):
            self.assertNotIn(runner.DEV_ENTRIES_ENV, runner.agent_environment(controller, Path("/tmp/d")))
            env = runner.agent_environment(controller, Path("/tmp/d"), runner.WALK_PROBE)
        self.assertEqual(env[runner.DEV_ENTRIES_ENV], runner.WALK_PROBE)

    def test_the_agent_messages_come_from_the_android_message_log(self):
        import datetime as dt
        import tempfile
        since = dt.datetime.fromisoformat("2026-12-04T10:00:00+09:00")
        rows = [{"timestamp": "2026-12-04T09:59:00+09:00", "message": "old", "display": "早于本次"},
                {"timestamp": "2026-12-04T10:00:01+09:00", "message": "m", "display": "领取了 3 封邮件"},
                {"timestamp": "2026-12-04T10:00:02+09:00", "message": "[[REPORT]]走到了 (1, 2)", "display": None},
                {"timestamp": "2026-12-04T10:00:03+09:00", "message": "细节\n[[REPORT]]结晶 2/3", "display": ""},
                {"timestamp": "2026-12-04T10:00:04+09:00", "message": "只有细节，可能引用识别文字", "display": None}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root.joinpath(*device.ANDROID_OUTPUT_DIR, device.MESSAGES_DIR)
            folder.mkdir(parents=True)
            (folder / "20261204-1.log").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                                                   encoding="utf-8")
            (root / "debug" / "messages").mkdir(parents=True)  # upstream's folder: never read for an Android run
            (root / "debug" / "messages" / "x.log").write_text(json.dumps(rows[1]) + "\n", encoding="utf-8")
            self.assertEqual(runner.agent_messages(root, since), ["领取了 3 封邮件", "走到了 (1, 2)", "结晶 2/3"])
        from android import messages
        self.assertEqual(runner.REPORT_MARK, "[[REPORT]]")
        self.assertIn("[[REPORT]]", Path(messages.__file__).read_text(encoding="utf-8"))

    def fake_framework(self, *, interrupt_runs=(), on_disconnect=None, child_waits=None):
        """Fake maa modules and agent child; returns (modules, calls, children, Child)."""
        import types
        calls = {"post_stop": 0, "runs": 0}

        class Job:
            def __init__(self, interrupt):
                self.interrupt, self.succeeded = interrupt, not interrupt

            def wait(self):
                if self.interrupt:
                    raise KeyboardInterrupt
                return self

            def get(self):
                return types.SimpleNamespace(nodes=[types.SimpleNamespace(name="MaaNikki_Android_Check")])

        class Tasker:
            @staticmethod
            def set_log_dir(path):
                calls.setdefault("native", {})["log_dir"] = path

            @staticmethod
            def set_stdout_level(level):
                calls.setdefault("native", {})["stdout_level"] = level

            @staticmethod
            def set_save_draw(value):
                calls.setdefault("native", {})["save_draw"] = value

            @staticmethod
            def set_save_on_error(value):
                calls.setdefault("native", {})["save_on_error"] = value

            @staticmethod
            def set_debug_mode(value):
                calls.setdefault("native", {})["debug_mode"] = value

            def bind(self, resource, controller):
                return True

            def post_task(self, entry, override):
                calls["runs"] += 1
                return Job(interrupt=calls["runs"] in interrupt_runs)

            def post_stop(self):
                calls["post_stop"] += 1
                if calls.get("data_root"):
                    request = Path(calls["data_root"]) / "config" / "android-input" / "stop.request"
                    calls.setdefault("stop_request_at_post_stop", []).append(request.exists())
                return types.SimpleNamespace(wait=lambda: None)

        class Controller:
            resolution = (1920, 1080)

            def __init__(self, *args, **kwargs):
                pass

            def set_screenshot_target_short_side(self, side):
                pass

            def post_connection(self):
                return types.SimpleNamespace(wait=lambda: types.SimpleNamespace(succeeded=True))

            post_screencap = post_connection

            def post_shell(self, command, timeout):
                calls.setdefault("shell", []).append((command, children[-1].calls.count("wait") if children else 0))
                return self.post_connection()

        class Resource:
            def post_bundle(self, path):
                return types.SimpleNamespace(wait=lambda: types.SimpleNamespace(succeeded=True))

        class Client:
            identifier = "test-socket"

            def bind(self, resource):
                return True

            def connect(self):
                return True

            def disconnect(self):
                if on_disconnect:
                    on_disconnect()
                return True

        children = []

        class Child:
            def __init__(self, *args, **kwargs):
                self.calls = []
                children.append(self)

            def wait(self, timeout=None):
                self.calls.append("wait")
                if child_waits and child_waits(self, len(children)):
                    raise subprocess.TimeoutExpired("agent", timeout)
                return 0

            def terminate(self):
                self.calls.append("terminate")

            def kill(self):
                self.calls.append("kill")
        modules = {"maa.agent_client": types.SimpleNamespace(AgentClient=Client),
                   "maa.controller": types.SimpleNamespace(AdbController=Controller),
                   "maa.resource": types.SimpleNamespace(Resource=Resource),
                   "maa.tasker": types.SimpleNamespace(Tasker=Tasker)}
        return modules, calls, children, Child

    def run_fakes(self, tmp, modules, Child, runs=1):
        from contextlib import ExitStack
        results, records = [], []
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, modules))
            stack.enter_context(patch.object(runner, "adb_alive"))
            stack.enter_context(patch.object(runner.subprocess, "Popen", Child))
            stack.enter_context(patch.object(runner, "LOG_ROOT", Path(tmp) / "logs"))
            stack.enter_context(patch.object(runner, "RUN_LOG", Path(tmp) / "runs.jsonl"))
            stack.enter_context(patch.object(device, "DEVICE_LOCK_PATH", Path(tmp) / "device.lock"))
            stack.enter_context(patch("builtins.print"))
            stack.enter_context(patch("sys.stderr"))
            if runner.os.name == "nt":  # no flock on Windows: inject the owner lock (the real one runs on macOS)
                from types import SimpleNamespace
                stack.enter_context(patch.object(device, "take_owner_lock",
                                                 return_value=SimpleNamespace(close=lambda: None)))
                stack.enter_context(patch.object(runner, "take_device_lock",
                                                 return_value=SimpleNamespace(close=lambda: None)))
            argv = ["run", "MaaNikki_Android_Check", "--purpose", "t", "--data-root", str(Path(tmp) / "data")]
            for index in range(runs):
                if index:
                    time.sleep(1.1)  # a new log directory name
                results.append(runner.main(argv))
        records = [json.loads(line) for line in (Path(tmp) / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
        return results, records

    def test_an_interrupted_run_stops_the_task_reaps_the_agent_and_the_next_run_works(self):
        import tempfile
        modules, calls, children, Child = self.fake_framework(
            interrupt_runs={1}, child_waits=lambda child, count: count == 1 and child.calls.count("wait") == 1)
        with tempfile.TemporaryDirectory() as tmp:
            calls["data_root"] = Path(tmp) / "data"
            results, records = self.run_fakes(tmp, modules, Child, runs=2)
        self.assertEqual(results, [2, 0])
        self.assertEqual((records[0]["status"], records[0]["stop_requested"]), ("interrupted", True))
        self.assertEqual(records[0]["touch_at_stop"], "clear")
        self.assertEqual(calls["post_stop"], 1)
        self.assertEqual(calls["stop_request_at_post_stop"], [True])  # the handshake came before the stop
        self.assertEqual(children[0].calls[:2], ["wait", "terminate"])  # reaped before the runner returned
        self.assertEqual(records[1]["status"], "succeeded")

    def test_the_stop_request_comes_first_and_a_reserved_touch_finishes_before_the_tasker_stops(self):
        import tempfile
        import threading
        order = []
        tasker = Mock()
        tasker.post_stop.side_effect = lambda: (order.append("post_stop"), Mock(wait=lambda: None))[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "config" / "android-input" / "touch.json"
            request = marker.parent / "stop.request"
            marker.parent.mkdir(parents=True)
            marker.write_text("{}")  # a touch reserved when the stop comes

            def agent():  # finishes its touch a little later
                deadline = time.monotonic() + 2
                while not request.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                order.append("request seen")
                time.sleep(0.2)
                order.append("touch released")
                marker.unlink()
            worker = threading.Thread(target=agent)
            worker.start()
            record = {}
            self.assertTrue(runner.stop_tasker(tasker, root, record))
            worker.join()
            self.assertEqual(order, ["request seen", "touch released", "post_stop"])
            self.assertEqual(record["touch_at_stop"], "clear")
            self.assertTrue(request.exists())  # left for the agent until the next run starts
            self.assertEqual(list(marker.parent.glob("*.tmp")), [])  # written atomically

            self.assertEqual(record["stop_path"], "post_stop")
        self.assertFalse(runner.stop_tasker(None, Path("/nonexistent"), {}))  # nothing to stop: no handshake

    class StoppingTasker:
        """A tasker whose task ends by itself once the agent child is killed (when ``ends`` is True); post_stop is
        counted, never expected on these paths."""

        def __init__(self, child, ends=True):
            self.child, self.ends, self.post_stops = child, ends, 0

        @property
        def running(self):
            return not (self.ends and self.child.killed)

        def post_stop(self):
            self.post_stops += 1
            return Mock(wait=lambda: None)

    class KillableChild:
        def __init__(self):
            self.killed = False
            self.calls = []

        def kill(self):
            self.killed = True
            self.calls.append("kill")

        def wait(self, timeout=None):
            self.calls.append("wait")
            return -9

    def test_a_touch_still_reserved_at_stop_kills_the_agent_and_never_calls_post_stop(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "config" / "android-input" / "touch.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("{}")  # never released: the touch may still be in flight
            child, client = self.KillableChild(), Mock()
            tasker = self.StoppingTasker(child)
            record = {}
            with patch.object(runner, "STOP_TOUCH_WAIT", 0.1), patch("sys.stderr"):
                self.assertTrue(runner.stop_tasker(tasker, root, record, child, client))
            self.assertEqual((record["touch_at_stop"], record["stop_path"]), ("still reserved", "agent terminated"))
            self.assertEqual(tasker.post_stops, 0)
            self.assertEqual(child.calls, ["kill", "wait"])
            client.set_timeout.assert_called_once_with(5000)
            self.assertTrue(marker.exists())  # left to block later touches until the recovery decides

            # The stop request cannot be written (its directory is a file): the same path, no post_stop.
            blocked = root / "blocked"
            blocked.write_text("")
            child = self.KillableChild()
            tasker = self.StoppingTasker(child)
            record = {}
            with patch("sys.stderr"):
                self.assertTrue(runner.stop_tasker(tasker, blocked, record, child, Mock()))
            self.assertTrue(record["touch_at_stop"].startswith("request not written"))
            self.assertEqual((record["stop_path"], tasker.post_stops, child.killed), ("agent terminated", 0, True))

    def test_a_reserved_touch_drains_the_controller_queue_before_teardown(self):
        # Gesture review round 3 finding 4: a lift queued behind a slow DOWN must run before the controller goes.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            marker = data / "config" / "android-input" / "touch.json"

            def leave_marker():  # the agent ended with a touch reserved
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("{}")
            modules, calls, children, Child = self.fake_framework(on_disconnect=leave_marker)
            results, records = self.run_fakes(tmp, modules, Child)
            self.assertEqual(records[0]["controller_drain"], "drained")
            self.assertEqual([command for command, _waits in calls["shell"]], ["true"])
            self.assertGreaterEqual(calls["shell"][0][1], 1)  # after the agent was reaped
            self.assertTrue(marker.exists())  # left for the recovery
            # Without a reserved touch nothing is posted; a job that never completes is bounded and recorded.
            record = {}
            controller = Mock()
            runner.drain_controller(controller, Path(tmp) / "elsewhere", record)
            controller.post_shell.assert_not_called()
            self.assertEqual(record, {})
            import threading
            stuck = threading.Event()
            controller.post_shell.return_value.wait.side_effect = lambda: stuck.wait(5)
            started = time.monotonic()
            runner.drain_controller(controller, data, record, seconds=0.2)
            stuck.set()
            self.assertLess(time.monotonic() - started, 2)
            self.assertTrue(record["controller_drain"].startswith("failed"))

    def test_a_task_that_keeps_running_after_the_agent_is_killed_is_waited_for_without_post_stop(self):
        import tempfile
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "config" / "android-input" / "touch.json"
            marker.parent.mkdir(parents=True)
            marker.write_text("{}")
            child = self.KillableChild()
            tasker = self.StoppingTasker(child, ends=False)  # a click stalled between DOWN and UP (ADB wedged)
            ended = []
            stderr = Mock()

            def write(text):  # the click finishes only after the runner has noticed twice: no thread, no sleep
                if "没有自己停下" in str(text) and sum("没有自己停下" in str(call) for call in stderr.write.call_args_list) >= 2:
                    ended.append(time.monotonic())
                    tasker.ends = True
            stderr.write.side_effect = write
            record = {}
            with patch.object(runner, "STOP_TOUCH_WAIT", 0.05), patch.object(runner, "STOP_TASKER_WAIT", 0.2), \
                    patch.object(runner, "STOP_TASKER_POLL", 0.01), patch.object(runner, "STOP_NOTICE_INTERVAL", 0.15), \
                    patch("sys.stderr", stderr):
                self.assertTrue(runner.stop_tasker(tasker, root, record, child, Mock()))
                returned = time.monotonic()
            self.assertGreaterEqual(returned, ended[0])  # never returned (so never exited) while the tasker ran
            self.assertEqual(record["stop_path"], "agent terminated; tasker stopped late")
            # It ended after the 0.2 s bound plus one 0.15 s notice interval, so the recorded duration is past the bound.
            self.assertGreater(record["tasker_stop_seconds"], 0.2)
            self.assertEqual((tasker.post_stops, child.killed), (0, True))
            notices = [call for call in stderr.write.call_args_list if "没有自己停下" in str(call)]
            self.assertGreaterEqual(len(notices), 2)  # a periodic notice while it waits

    def test_a_broken_stderr_never_ends_the_wait_while_the_task_runs(self):
        import tempfile
        import threading
        for error in (BrokenPipeError(32, "Broken pipe"), ValueError("I/O operation on closed file")):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                marker = root / "config" / "android-input" / "touch.json"
                marker.parent.mkdir(parents=True)
                marker.write_text("{}")
                child = self.KillableChild()
                tasker = self.StoppingTasker(child, ends=False)  # a click stalled between DOWN and UP
                ended = []

                notices = []

                def write(text):  # the reader of piped stderr has gone; the task ends after two failed notices
                    if "没有自己停下" in str(text):
                        notices.append(time.monotonic())
                        if len(notices) >= 2:
                            ended.append(notices[-1])
                            tasker.ends = True
                    raise error
                broken = Mock()
                broken.write.side_effect = write
                broken.flush.side_effect = error
                record = {}
                with patch.object(runner, "STOP_TOUCH_WAIT", 0.05), patch.object(runner, "STOP_TASKER_WAIT", 0.1), \
                        patch.object(runner, "STOP_TASKER_POLL", 0.01), patch.object(runner, "STOP_NOTICE_INTERVAL", 0.1), \
                        patch("sys.stderr", broken):
                    self.assertTrue(runner.stop_tasker(tasker, root, record, child, Mock()))
                    returned = time.monotonic()
                self.assertGreaterEqual(len(notices), 2)  # the notice kept failing, the wait went on
                self.assertGreaterEqual(returned, ended[0])  # never returned while the tasker ran
                self.assertEqual(record["stop_path"], "agent terminated; tasker stopped late")

    def test_a_stale_stop_request_is_removed_before_the_agent_starts(self):
        import tempfile
        modules, calls, children, Child = self.fake_framework()
        with tempfile.TemporaryDirectory() as tmp:
            request = Path(tmp) / "data" / "config" / "android-input" / "stop.request"
            request.parent.mkdir(parents=True)
            request.write_text("stop")
            seen = []
            original = Child.__init__

            def spawned(self, *args, **kwargs):
                seen.append(request.exists())
                original(self, *args, **kwargs)
            with patch.object(Child, "__init__", spawned):
                results, records = self.run_fakes(tmp, modules, Child)
        self.assertEqual(results, [0])
        self.assertEqual(seen, [False])

    def test_the_native_log_is_off_and_no_framework_log_file_is_written(self):
        # Risk 162: MaaFramework's file log records every OCR candidate's text (a UID in the HUD corner included);
        # the runner never sets a log directory, and turns stdout, draws, on_error images and debug mode off.
        import tempfile
        modules, calls, children, Child = self.fake_framework()
        with tempfile.TemporaryDirectory() as tmp:
            results, records = self.run_fakes(tmp, modules, Child)
            written = sorted(path.name for path in (Path(tmp) / "logs").rglob("*") if path.is_file())
        self.assertEqual(results, [0])
        self.assertEqual(calls["native"], {"stdout_level": 0, "save_draw": False, "save_on_error": False,
                                           "debug_mode": False})
        self.assertEqual(written, ["agent.log"])
        controller = runner.controller_definition(self.interface)["adb"]
        self.assertEqual((records[0]["methods"]["input"], records[0]["methods"]["screencap"]),
                         (controller["input"], controller["screencap"]))

    def test_a_ctrl_c_during_teardown_is_deferred_until_the_agent_is_reaped(self):
        import _thread
        import tempfile
        # interrupt_main raises SIGINT's handler in the main thread on every OS (os.kill(SIGINT) would terminate
        # the whole test process on Windows).
        modules, calls, children, Child = self.fake_framework(on_disconnect=_thread.interrupt_main)
        with tempfile.TemporaryDirectory() as tmp:
            results, records = self.run_fakes(tmp, modules, Child)
        self.assertEqual(results, [130])
        self.assertEqual(children[0].calls, ["wait"])  # still reaped
        self.assertIs(records[0]["interrupted_during_cleanup"], True)
        self.assertEqual(records[0]["agent_exit"], 0)
        self.assertEqual((signal_handlers(), self.reached), (self.handlers, []))  # restored

    def test_a_ctrl_c_while_the_record_is_collected_still_writes_it(self):
        import _thread
        import tempfile
        modules, calls, children, Child = self.fake_framework()
        original = runner.agent_messages

        def interrupted(*args):
            _thread.interrupt_main()  # Ctrl-C while the agent's messages are collected
            return original(*args)
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, "agent_messages", interrupted):
            results, records = self.run_fakes(tmp, modules, Child)
        self.assertEqual(results, [130])
        self.assertEqual(len(records), 1)
        self.assertIs(records[0]["interrupted_during_cleanup"], True)

    def test_a_second_signal_during_the_stop_handshake_does_not_end_the_runner(self):
        import _thread
        import signal
        # The first Ctrl-C interrupts the task; a second Ctrl-C and a SIGTERM arrive while the stop handshake is running
        # (interrupt_main delivers each to the main thread's Python handler on every OS).
        modules, calls, children, Child = self.fake_framework(interrupt_runs={1})
        tasker_class = modules["maa.tasker"].Tasker
        original = tasker_class.post_stop
        handshake = []

        def post_stop(self):
            _thread.interrupt_main(signal.SIGINT)
            _thread.interrupt_main(signal.SIGTERM)
            time.sleep(0.05)
            handshake.append("post_stop")
            return original(self)
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.object(tasker_class, "post_stop", post_stop):
            calls["data_root"] = Path(tmp) / "data"
            results, records = self.run_fakes(tmp, modules, Child)
        self.assertEqual(results, [2])  # the interrupted run's own error, not the signal's exit
        self.assertEqual(handshake, ["post_stop"])
        self.assertEqual((records[0]["status"], records[0]["stop_path"]), ("interrupted", "post_stop"))
        self.assertIs(records[0]["stop_requested"], True)
        self.assertIs(records[0]["interrupted_during_cleanup"], True)
        self.assertEqual(children[0].calls[:1], ["wait"])  # the agent is still reaped
        self.assertEqual((signal_handlers(), self.reached), (self.handlers, []))  # restored

    def test_a_sigterm_while_the_task_runs_stops_it_through_the_handshake(self):
        import _thread
        import signal
        import tempfile
        import types
        modules, calls, children, Child = self.fake_framework()
        tasker_class = modules["maa.tasker"].Tasker

        def post_task(self, entry, override):
            def wait():
                _thread.interrupt_main(signal.SIGTERM)  # delivered to the main thread while it waits for the task
                time.sleep(0.2)
                return job
            job = types.SimpleNamespace(succeeded=True, wait=wait, get=lambda: None)
            return job
        with tempfile.TemporaryDirectory() as tmp, patch.object(tasker_class, "post_task", post_task):
            calls["data_root"] = Path(tmp) / "data"
            results, records = self.run_fakes(tmp, modules, Child)
        self.assertEqual(results, [2])
        self.assertEqual((records[0]["status"], records[0]["stop_path"]), ("interrupted", "post_stop"))
        self.assertEqual(calls["stop_request_at_post_stop"], [True])
        self.assertEqual((signal_handlers(), self.reached), (self.handlers, []))  # restored

    def test_the_device_lock_is_the_host_unique_fixed_path_whatever_tmpdir_or_serial_says(self):
        import tempfile
        self.assertEqual(device.DEVICE_LOCK_PATH, Path("/tmp/maanikki-android.lock"))  # the client's too (P5)
        taken = []
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"TMPDIR": tmp}), \
                patch.object(tempfile, "tempdir", tmp), \
                patch.object(device, "take_device_lock", side_effect=lambda path=None: taken.append(path) or Mock()):
            runner.take_device_lock("127.0.0.1:5555")
            runner.take_device_lock("emulator-5554")
        self.assertEqual(taken, [None, None])  # device.take_device_lock's own DEVICE_LOCK_PATH, never per serial

    def test_a_device_another_process_drives_is_refused_before_the_runner_touches_it(self):
        import tempfile
        try:
            import fcntl
        except ImportError:  # no flock (Windows): the runner refuses rather than run unlocked
            with self.assertRaises(runner.RunnerError):
                runner.take_device_lock("127.0.0.1:5555")
            return
        modules, calls, children, Child = self.fake_framework()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "device.lock"
            holder = open(path, "a+b")  # the client (or another runner) drives the emulator
            fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            adb = Mock()
            with patch.object(runner, "adb_alive", adb), patch.object(device, "DEVICE_LOCK_PATH", path), \
                    patch.dict(sys.modules, modules), patch.object(runner.subprocess, "Popen", Child), \
                    patch.object(runner, "LOG_ROOT", Path(tmp) / "logs"), patch("sys.stderr") as stderr:
                result = runner.main(["run", "MaaNikki_Android_Check", "--purpose", "t",
                                      "--data-root", str(Path(tmp) / "data")])
            self.assertEqual(result, 2)
            self.assertIn("另一个 MaaNikki 进程正在驱动安卓模拟器", "".join(str(call) for call in stderr.write.call_args_list))
            adb.assert_not_called()  # nothing touches the device
            self.assertEqual(children, [])
            holder.close()
            # Free again: the run holds the lock while it runs and releases it when it returns.
            seen = []
            original = Child.__init__

            def spawned(child, *args, **kwargs):
                seen.append(self._locked(path))
                original(child, *args, **kwargs)
            with patch.object(Child, "__init__", spawned):
                results, _records = self.run_fakes(tmp, modules, Child)
            self.assertEqual((results, seen), ([0], [True]))
            self.assertFalse(self._locked(path))
            self.assertTrue(path.exists())  # never removed

    @staticmethod
    def _locked(path):
        import fcntl
        with open(path, "a+b") as probe:
            try:
                fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False

    def test_an_agent_that_cannot_be_reaped_fails_the_run(self):
        import tempfile
        modules, calls, children, Child = self.fake_framework(child_waits=lambda child, count: True)
        with tempfile.TemporaryDirectory() as tmp:
            results, records = self.run_fakes(tmp, modules, Child)
        self.assertEqual(results, [1])
        self.assertEqual(children[0].calls, ["wait", "terminate", "wait", "kill", "wait"])
        self.assertEqual((records[0]["status"], records[0]["agent_exit"]), ("error", "unreaped"))

    def test_a_left_unconfirmed_touch_stops_the_runner_until_cleared_by_its_fingerprint(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runner.check_unconfirmed(root, None)  # nothing left: fine
            marker = root / "config" / "android-input" / "touch.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(json.dumps({"pid": 1, "since": "2026-11-25T23:00:00+09:00"}))
            fingerprint = runner.marker_fingerprint(marker.read_bytes())
            with self.assertRaises(runner.RunnerError) as caught:
                runner.check_unconfirmed(root, None)
            self.assertIn(fingerprint, str(caught.exception))
            self.assertIn("需要人来决定", str(caught.exception))
            with self.assertRaises(runner.RunnerError):
                runner.check_unconfirmed(root, "000000000000")  # the wrong fingerprint
            self.assertTrue(marker.exists())
            if runner.os.name == "nt":
                return  # take_owner_lock needs fcntl
            # A later run's marker B replaced the inspected marker A: A's fingerprint does not clear B.
            marker.write_text(json.dumps({"pid": 2, "since": "2026-11-25T23:59:00+09:00"}))
            with self.assertRaises(runner.RunnerError):
                runner.check_unconfirmed(root, fingerprint)
            self.assertTrue(marker.exists())
            with patch("sys.stderr"):
                runner.check_unconfirmed(root, runner.marker_fingerprint(marker.read_bytes()))
            self.assertFalse(marker.exists())
            self.assertTrue((marker.parent / "owner.lock").exists())  # the lock file is kept
            # An empty marker (agent killed while creating it) has a stable fingerprint and can be cleared.
            marker.write_bytes(b"")
            empty = runner.marker_fingerprint(b"")
            with self.assertRaises(runner.RunnerError) as caught:
                runner.check_unconfirmed(root, None)
            self.assertIn(empty, str(caught.exception))
            with patch("sys.stderr"):
                runner.check_unconfirmed(root, empty)
            self.assertFalse(marker.exists())

    def test_a_left_marker_is_cleared_only_when_one_reading_shows_this_guest_settled(self):
        import tempfile
        serial = "127.0.0.1:5555"
        boot = "992f1bef-d353-4a1b-b401-b9867f884164"
        device = {"serial": serial, "boot_id": boot}
        settled = {"boot_id": boot, "state": "none", "queued": False, "maatouch": False}
        cases = (("settled", {"device": device}, settled, None, True),
                 ("still held", {"device": device}, {**settled, "state": "injected"}, None, False),
                 ("input still queued", {"device": device}, {**settled, "queued": True}, None, False),
                 ("a MaaTouch helper running", {"device": device}, {**settled, "maatouch": True}, None, False),
                 ("another guest behind the address", {"device": device}, {**settled, "boot_id": "0" * 8 + boot[8:]},
                  None, False),
                 ("unreadable", {"device": device}, None, None, False),
                 ("another serial", {"device": {**device, "serial": "emulator-5554"}}, settled, None, False),
                 ("old marker without a device", {"serial": serial}, settled, None, False),
                 ("empty", {}, settled, None, False),
                 ("a fingerprint that does not match", {"device": device}, settled, "000000000000", False))
        for name, content, reading, clear, cleared in cases:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                marker = root / "config" / "android-input" / "touch.json"
                marker.parent.mkdir(parents=True)
                marker.write_text(json.dumps({"pid": 1, "since": "2026-11-26T00:00:00+09:00", **content}))
                fingerprint = runner.marker_fingerprint(marker.read_bytes())
                read = Mock(return_value=reading)
                eligible = content.get("device", {}).get("serial") == serial and clear is None
                if runner.os.name == "nt" and eligible:
                    continue  # take_owner_lock needs fcntl
                if cleared:
                    with patch("sys.stderr"):
                        done = runner.check_unconfirmed(root, clear, read, serial)
                    self.assertTrue(done["cleared_by"].startswith("device reports this guest settled"))
                    log = (root / "logs" / "android-input.jsonl").read_text(encoding="utf-8").splitlines()
                    self.assertEqual([json.loads(line)["action"] for line in log], ["RecoverMarker"])
                else:
                    with self.assertRaises(runner.RunnerError) as caught:
                        runner.check_unconfirmed(root, clear, read, serial)
                    self.assertIn(fingerprint, str(caught.exception))
                    self.assertIn("需要人来决定", str(caught.exception))
                self.assertEqual(marker.exists(), not cleared)
                self.assertEqual(read.call_count, int(eligible))  # one reading, only for a marker naming the serial

    def test_a_recovery_that_cannot_be_logged_keeps_the_marker(self):
        import contextlib
        import tempfile
        from types import SimpleNamespace
        # Windows has no flock: inject the owner lock there (the real lock is exercised on macOS).
        lock = patch.object(device, "take_owner_lock", return_value=SimpleNamespace(close=lambda: None)) \
            if runner.os.name == "nt" else contextlib.nullcontext()
        identity = {"serial": "127.0.0.1:5555", "boot_id": "992f1bef-d353-4a1b-b401-b9867f884164"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "config" / "android-input" / "touch.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(json.dumps({"pid": 1, "device": identity}))
            (root / "logs").write_text("")  # a file where the log directory goes
            reading = {"boot_id": identity["boot_id"], "state": "none", "queued": False, "maatouch": False}
            with lock, self.assertRaises(runner.RunnerError):
                runner.check_unconfirmed(root, None, lambda: reading, identity["serial"])
            self.assertTrue(marker.exists())

    def test_a_malformed_touch_line_is_flagged_not_hiding_later_rows(self):
        import datetime as dt
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "logs" / "android-input.jsonl"
            log.parent.mkdir()
            log.write_text("not json\n" + json.dumps({"time": "2026-11-25T23:31:34+09:00", "action": "Click",
                                                       "outcome": "confirmed"}) + "\n")
            found = runner.touches(Path(tmp), dt.datetime.fromisoformat("2026-11-25T23:00:00+09:00"))
        self.assertEqual(found[0], {"audit": "incomplete: a malformed line was skipped"})
        self.assertEqual(found[1]["outcome"], "confirmed")

    def test_an_intent_without_an_outcome_is_flagged(self):
        import datetime as dt
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "logs" / "android-input.jsonl"
            log.parent.mkdir()
            rows = [{"time": "2026-11-25T23:31:34+09:00", "action": "Click", "outcome": "sending"},
                    {"time": "2026-11-25T23:31:35+09:00", "action": "Click", "outcome": "confirmed"},
                    {"time": "2026-11-25T23:31:36+09:00", "action": "Click", "outcome": "sending"}]
            log.write_text("".join(json.dumps(r) + "\n" for r in rows))
            found = runner.touches(Path(tmp), dt.datetime.fromisoformat("2026-11-25T23:00:00+09:00"))
        self.assertEqual(found[-1], {"audit": "incomplete: 1 intent(s) without an outcome"})

    def test_the_command_line(self):
        args = runner.build_parser().parse_args(["run", "MaaNikki_Android_Check", "--purpose", "t", "--option", "A=B"])
        self.assertEqual((args.entry, args.option, args.func), ("MaaNikki_Android_Check", ["A=B"], runner.run))
        with patch("builtins.print"), patch("sys.stderr"):
            self.assertEqual(runner.main(["run", "X", "--purpose", "t", "--option", "bad"]), 2)
        with self.assertRaises(SystemExit), patch("sys.stderr"):
            runner.build_parser().parse_args(["run", "X"])  # a purpose is required


class PhotoShotEntryTests(unittest.TestCase):
    """Risk 735's device test series: the dev-only MaaNikki_AndroidPhotoShot (agent/android/photo_shot.py), one guarded
    shutter press a run, through the runner only, bounded by its *.photo-shot-count file inside .build/ (a temporary
    stand-in for the checkout's: both sides' BUILD_ROOT patched, nothing of the real .build/ looked at)."""

    ENTRY = "MaaNikki_AndroidPhotoShot"

    def setUp(self):
        import tempfile
        from android import photo, photo_shot
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.build = self.top / ".build"
        self.build.mkdir()
        self.count = self.build / "series.photo-shot-count"
        self.photo, self.photo_shot = photo, photo_shot
        import runner_dev
        for patcher in (patch.object(photo_shot, "BUILD_ROOT", self.build), patch.object(runner_dev, "BUILD_ROOT",
                                                                                         self.build)):
            patcher.start()  # never the checkout's own .build/
            self.addCleanup(patcher.stop)

    def rt(self):
        return type("Rt", (), {"stopped": False, "logs": None, "key": Mock(side_effect=AssertionError("sent")),
                               "action": Mock(side_effect=AssertionError("sent")), "diagnostic": Mock()})()

    def shoot(self, rt, options=None, *, press=True):
        rt.logs = []
        rt.log = lambda text, **_kwargs: rt.logs.append(text)
        options = {"kind": self.photo_shot.KIND, "count_file": str(self.count)} if options is None else options
        with patch.object(self.photo, "open_camera", return_value=("camera", "frame", None)) as opened, \
                patch.object(self.photo, "press", return_value=press) as pressed, \
                patch.object(self.photo, "after_press", return_value=True) as after, \
                patch.object(self.photo, "PhotoRecord", side_effect=AssertionError("the photo record")):
            outcome = self.photo_shot.run(rt, options)
        return outcome, opened, pressed, after

    def test_one_shot_counts_before_the_camera_icon_and_uses_the_products_functions(self):
        rt, seen = self.rt(), []
        read = lambda *_args: seen.append(self.count.read_text()) or ("camera", "frame", None)  # noqa: E731
        with patch.object(self.photo, "open_camera", side_effect=read) as opened, \
                patch.object(self.photo, "press", side_effect=lambda *a: seen.append(self.count.read_text()) or True) \
                as pressed, patch.object(self.photo, "after_press", return_value=True) as after:
            rt.log = lambda text, **_kwargs: None
            self.assertTrue(self.photo_shot.run(rt, {"kind": self.photo_shot.KIND, "count_file": str(self.count)}))
        self.assertEqual(seen, ["1\n", "1\n"])  # no file: 0; count+1 written before the camera icon's tap
        opened.assert_called_once_with(rt)
        shot = pressed.call_args.args[1]
        self.assertIsInstance(shot, self.photo.Shot)
        self.assertEqual((shot.record, shot.binding, shot.written), (None, None, None))  # no record, no binding
        self.assertEqual(pressed.call_args.args[2:], (self.photo_shot.claim_records.sent_inputs,))  # no take-back
        self.assertIs(after.call_args.args[1], shot)
        self.assertEqual(sorted(path.name for path in self.top.rglob("*")), [".build", self.count.name])  # no temp left

    def test_the_shared_press_is_the_tasks_own_tap(self):
        """photo.press for the dev entry: the same tap_on_page call as take's (shot.accept, no retry, exact titles,
        the band), and the window opened after it."""
        from android import device, pages
        state = device.DeviceInputState(None)
        with patch.object(device, "device_input", return_value=state), \
                patch.object(pages, "tap_on_page", return_value=True) as tapped:
            shot = self.photo.Shot()
            self.assertTrue(self.photo.press(Mock(), shot, lambda: 1))
        self.assertEqual(tapped.call_args.args[1:], (self.photo.TITLES, self.photo.SHUTTER))
        self.assertEqual(tapped.call_args.kwargs, {"accept": shot.accept, "retry": False, "exact": True, "delay": 1.0,
                                                   "band": (self.photo.PRESS_GAP_S, shot.still_valid),
                                                   "quiet": self.photo.QUIET_AFTER_SHUTTER_S})
        self.assertGreater(state.quiet_left(), self.photo.QUIET_AFTER_SHUTTER_S - 1)

    def bad_count_files(self):
        """(case, count_file) pairs both sides refuse (review round 1, finding 3), with the links and the data
        directory they need set up: the data directory is self.build/"data" (DeviceInputState.root and the runner's
        data_root)."""
        outside = self.top / "elsewhere"
        outside.mkdir(exist_ok=True)
        (self.build / "linked").unlink(missing_ok=True)
        (self.build / "linked").symlink_to(outside, target_is_directory=True)
        (self.build / "link.photo-shot-count").unlink(missing_ok=True)
        (self.build / "link.photo-shot-count").symlink_to(outside / "target.photo-shot-count")
        for directory in (("android", "runner-data"), ("data",), ("config", "android", "accounts")):
            self.build.joinpath(*directory).mkdir(parents=True, exist_ok=True)  # only the namespace refuses them
        suffix = self.photo_shot.SUFFIX
        return (("outside .build", str(self.top / f"x{suffix}")), ("/tmp", f"/tmp/x{suffix}"),
                ("the .build itself", str(self.build)), ("up and out", str(self.build / ".." / f"x{suffix}")),
                ("another name", str(self.build / "photo-shots.txt")), ("the suffix alone", str(self.build / suffix)),
                ("relative", f"x{suffix}"), ("runner data", str(self.build / "android" / "runner-data" / f"x{suffix}")),
                ("this run's data", str(self.build / "data" / f"x{suffix}")),
                ("accounts", str(self.build / "config" / "android" / "accounts" / f"x{suffix}")),
                ("a linked directory", str(self.build / "linked" / f"x{suffix}")),
                ("a linked file", str(self.build / "link.photo-shot-count")))

    def test_refusals_send_nothing_and_leave_the_count(self):
        from android import device
        state = device.DeviceInputState(self.build / "data")
        cases = (("at the bound", "8\n", None), ("past the bound", "9", None), ("not a number", "x", None),
                 ("missing", None, {"kind": self.photo_shot.KIND}),
                 ("extra option", None, {"kind": self.photo_shot.KIND, "count_file": str(self.count), "x": "1"}))
        cases += tuple((name, None, {"kind": self.photo_shot.KIND, "count_file": value})
                       for name, value in self.bad_count_files())
        for name, text, options in cases:
            with self.subTest(case=name):
                if text is None:
                    self.count.unlink(missing_ok=True)
                else:
                    self.count.write_text(text, encoding="utf-8")
                rt = self.rt()
                with patch.object(device, "device_input", return_value=state):
                    outcome, opened, pressed, _after = self.shoot(rt, options)
                self.assertFalse(outcome)
                opened.assert_not_called()
                pressed.assert_not_called()
                self.assertEqual(self.count.read_text(encoding="utf-8") if self.count.exists() else None, text)
                self.assertEqual(list((self.top / "elsewhere").iterdir()), [])  # nothing through a link
                self.assertEqual(sorted(p.name for p in self.top.iterdir()), [".build", "elsewhere"])
                self.assertTrue(rt.logs and "什么都没有发送" in rt.logs[-1], rt.logs)

    def test_the_count_is_read_without_following_a_link_and_written_under_an_unpredictable_name(self):
        """read_count opens with O_NOFOLLOW (a link at the path reads as unreadable, even past count_path);
        write_count goes through tempfile.mkstemp in the same directory, so a planted link at a predictable
        temporary name is never written through."""
        import tempfile
        victim = self.top / "victim"
        victim.write_text("7", encoding="utf-8")
        link = self.build / "l.photo-shot-count"
        link.symlink_to(victim)
        self.assertIsNone(self.photo_shot.read_count(link))
        for planted in (self.count.with_name(self.count.name + ".tmp"), self.count.with_suffix(".tmp")):
            planted.symlink_to(victim)
        with patch.object(tempfile, "mkstemp", wraps=tempfile.mkstemp) as made:
            self.assertTrue(self.photo_shot.write_count(self.count, 5))
        self.assertEqual(made.call_args.kwargs["dir"], self.count.parent)
        self.assertEqual(victim.read_text(encoding="utf-8"), "7")
        self.assertEqual(self.photo_shot.read_count(self.count), 5)
        self.assertFalse(self.count.is_symlink())
        self.assertEqual(len(list(self.build.iterdir())), 4)  # the count, the three links: no temporary file left

    def test_a_stop_logs_and_saves_only_after_the_window(self):
        """photo_shot.run's own stop handling waits an open window out (photo.hold_quiet, the real one) before its
        diagnostic or log (rt.log may post a pipeline node; review round 1, finding 5)."""
        from android import device
        state, seen = device.DeviceInputState(None), []

        def press(*_args):
            state.begin_quiet(0.2)  # tap_on_page opened it right before a Click that was then refused
            raise self.photo.Stop("x", ["frame"])
        rt = self.rt()
        rt.log = lambda text, **_kwargs: seen.append(state.quiet_left())
        rt.diagnostic = lambda *_args, **_kwargs: seen.append(state.quiet_left())
        with patch.object(device, "device_input", return_value=state), \
                patch.object(self.photo, "open_camera", return_value=("camera", "frame", None)), \
                patch.object(self.photo, "press", side_effect=press):
            self.assertFalse(self.photo_shot.run(rt, {"kind": self.photo_shot.KIND, "count_file": str(self.count)}))
        self.assertEqual(len(seen), 3)  # the count line, the stop's frame, the stop line
        self.assertEqual(seen[1:], [0.0, 0.0])

    def test_a_count_that_cannot_be_written_sends_nothing(self):
        self.count.write_text("3", encoding="utf-8")
        with patch.object(self.photo_shot, "write_count", return_value=False):
            outcome, opened, pressed, _after = self.shoot(self.rt())
        self.assertFalse(outcome)
        opened.assert_not_called()
        pressed.assert_not_called()
        self.assertEqual(self.count.read_text(encoding="utf-8"), "3")
        self.assertTrue(self.photo_shot.write_count(self.count, 4))
        self.assertEqual(self.photo_shot.read_count(self.count), 4)

    def test_the_action_runs_only_when_the_runner_names_it(self):
        """nikki.android.photo_shot: in DEV_ENTRIES; without MAANIKKI_ANDROID_DEV_ENTRIES naming it (or with
        another entry or kind) it refuses before its flow: no key, no tap, no count written."""
        from types import SimpleNamespace
        from android import dev_actions
        self.assertIn(self.ENTRY, dev_actions.DEV_ENTRIES)
        rt = self.rt()
        rt.log = Mock()
        param = json.dumps({"kind": "android_photo_shot", "count_file": str(self.count)})

        def run(entry, raw, enabled):
            argv = SimpleNamespace(custom_action_param=raw, task_detail=SimpleNamespace(entry=entry))
            env = {k: v for k, v in os.environ.items() if k != dev_actions.DEV_ENTRIES_ENV}
            if enabled is not None:
                env[dev_actions.DEV_ENTRIES_ENV] = enabled
            with patch("android.runtime.AndroidRuntime", return_value=rt), patch.dict(os.environ, env, clear=True), \
                    patch.object(self.photo_shot, "run", return_value=True) as flow:
                return dev_actions.PhotoShotAction.run.__wrapped__(None, None, argv), flow
        result, flow = run(self.ENTRY, param, self.ENTRY)
        self.assertTrue(result)
        self.assertIs(flow.call_args.args[0], rt)
        for entry, raw, enabled in ((self.ENTRY, param, None), (self.ENTRY, param, ""),
                                    (self.ENTRY, param, "MaaNikki_AndroidCrystalRoute"),
                                    (self.ENTRY, json.dumps({"kind": "android_walk_probe"}), self.ENTRY),
                                    ("MaaNikki_Android_Zhaoxi", param, self.ENTRY)):
            with self.subTest(entry=entry, raw=raw, enabled=enabled):
                result, flow = run(entry, raw, enabled)
                self.assertFalse(result)
                flow.assert_not_called()
        rt.key.assert_not_called()
        rt.action.assert_not_called()
        self.assertFalse(self.count.exists())

    def test_no_interface_overlay_preset_or_client_list_offers_it(self):
        interface = runner.android_interface()  # as the runner (and the dev home) load it
        overlay = (ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8")
        presets = json.dumps(interface.get("preset", []), ensure_ascii=False)
        for name, text in (("interface", json.dumps(interface, ensure_ascii=False)), ("overlay", overlay),
                           ("presets", presets), ("interface.json", (ROOT / "interface.json").read_text("utf-8")),
                           ("client", (ROOT / "client/src-tauri/src/commands/android_run.rs").read_text("utf-8"))):
            with self.subTest(source=name):
                self.assertNotIn(self.ENTRY, text)
                self.assertNotIn("photo_shot", text)
        self.assertNotIn(self.ENTRY, runner.PUBLIC_ENTRIES)
        node = json.loads((ROOT / "resource_android/pipeline/android_photo_shot.json").read_text(encoding="utf-8"))
        self.assertEqual(node[self.ENTRY]["custom_action"], "nikki.android.photo_shot")

    def test_the_runner_takes_count_file_only_inside_build(self):
        """runner_dev.photo_shot_param refuses what the agent refuses (the same cases), and its namespace constants
        are the agent's; the runner's default data directory is the one it bars."""
        import runner_dev
        inside = self.build / "android" / "series.photo-shot-count"  # a path only: nothing is opened
        override = runner.dev_override(runner.PHOTO_SHOT, {"count_file": str(inside)}, self.build / "data")
        self.assertEqual(override, [{self.ENTRY: {"custom_action_param": {
            "kind": "android_photo_shot", "count_file": str(inside)}}}])
        self.assertIn(runner.PHOTO_SHOT, runner.RUNNER_DEV_ENTRIES)
        bad = [{}, {"count_file": ""}, {"count_file": str(inside), "other": "1"}]
        bad += [{"count_file": value} for _name, value in self.bad_count_files()]
        for options in bad:
            with self.subTest(options=options), self.assertRaises(runner.RunnerError):
                runner.dev_override(runner.PHOTO_SHOT, options, self.build / "data")
        self.assertEqual(runner.DEFAULT_DATA, runner_dev.ROOT / ".build" / Path(*runner_dev.RUNNER_DATA))
        self.assertEqual((runner_dev.PHOTO_SHOT_SUFFIX, runner_dev.ACCOUNTS),
                         (self.photo_shot.SUFFIX, self.photo_shot.ACCOUNTS))
        self.assertEqual(runner_dev.ROOT, Path(self.photo_shot.__file__).resolve().parents[2])
        controller = {"name": "nikki_android"}
        self.assertEqual(runner.agent_environment(controller, Path("/tmp/d"), self.ENTRY)[runner.DEV_ENTRIES_ENV],
                         self.ENTRY)

if __name__ == "__main__":
    unittest.main()

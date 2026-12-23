"""The Android task actions (agent/android/task_actions.py, dev_actions.py) and the task flows' behaviour around a
stop, offline: python/python.exe -B scripts/test_android_tasks.py

- Each nikki.android.* task action calls exactly the function its old nikki.gameplay kind / nikki.daily_tasks mode
  reached on the Android target (docs/android-p4-comparison.md), with the old action's result and exception handling.
- The entries of resource_android/pipeline/android_entries.json name exactly these actions, and agent_main registers
  them.
- Ported from the old stack's scripts/test_android_backend.py and test_android_actions.py (step P2 left them out: they
  needed the P4 modules): no failure scene or report after a user stop, the weekly frame kept under logs/android/ with
  both UIDs masked and not after a stop, the duplicate-login stop in the check, the account confirmation and the walk.
- Step P2's stricter frame rule as the task modules meet it (account.Binding.valid after an input).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402

from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()  # explicit since stage 1 (importing test_android_backend used to do it)
from android_test_support.backend import FreshAndroidState, android_run  # noqa: E402

from android import task_actions  # noqa: E402
from android.session import TaskStopped  # noqa: E402

# The action -> old function map (docs/android-p4-comparison.md): action, module, function, extra arguments.
TASKS = (
    ("MailboxAction", task_actions.MAILBOX_ACTION, "mailbox", ()),  # nikki.gameplay kind mailbox
    ("MonthlyPassAction", task_actions.MONTHLY_PASS_ACTION, "monthly", ()),  # kind monthly (Gameplay.monthly)
    ("WeeklyFreeGiftsAction", task_actions.WEEKLY_FREE_GIFTS_ACTION, "shop", ()),  # kind weekly_shop
    ("RedeemCodesAction", task_actions.REDEEM_CODES_ACTION, "redeem", ()),  # kind redeem_codes
    ("DigAction", task_actions.DIG_ACTION, "dig", ()),  # kind dig (Gameplay.dig)
    ("RealmAction", task_actions.REALM_ACTION, "realm", ()),
    ("CrownAction", task_actions.CROWN_ACTION, "crown", ()),  # new on Android (unit 2): handled as the five kinds
    ("ExchangeAction", task_actions.EXCHANGE_ACTION, "exchange", ()),  # new on Android (lead 52): likewise
    # 「星光结晶（预览）」 (page lead 57): the crystals flow without a dev option, as the runner's dev entry calls it
    ("CrystalsAction", task_actions.CRYSTALS_ACTION, "crystal_route", ({"kind": "android_crystal_route"},)),
    ("ZhaoxiAction", task_actions.ZHAOXI_ACTION, "daily", ("zhaoxi",)),  # nikki.daily_tasks mode zhaoxi
    ("XinghaiAction", task_actions.XINGHAI_ACTION, "daily", ("xinghai",)),  # nikki.daily_tasks mode xinghai
)
GAMEPLAY_KINDS = ("mailbox", "monthly", "shop", "redeem", "dig", "realm", "crown", "exchange", "crystal_route")  # the old nikki.gameplay exception handling


def call(cls_name, runtime):
    """The unwrapped action (android.registration's wrapper is tested in test_android_core.py) with ``runtime``."""
    action = getattr(task_actions, cls_name)
    argv = SimpleNamespace(node_name="n", custom_action_param="{}", task_detail=SimpleNamespace(task_id=1))
    with patch.object(task_actions, "_runtime", return_value=runtime):
        return action.run.__wrapped__(None, SimpleNamespace(), argv)


class ActionMapTests(unittest.TestCase):
    def setUp(self):
        # Each action first looks for the daily sign-in screen (android.signin.take, tested in test_android_signin.py,
        # which also holds every action to calling it first); here it lets the flow start.
        from android import signin
        patcher = patch.object(signin, "take", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_each_action_calls_exactly_its_old_function_with_the_runtime(self):
        from importlib import import_module
        for cls_name, _name, module, extra in TASKS:
            for outcome, stopped, expected in ((True, False, True), (False, False, False), (True, True, False)):
                with self.subTest(action=cls_name, outcome=outcome, stopped=stopped):
                    runtime = SimpleNamespace(stopped=stopped, log=Mock())
                    flow = import_module(f"android.{module}")
                    with patch.object(flow, "run", return_value=outcome) as run:
                        self.assertEqual(bool(call(cls_name, runtime)), expected)
                    run.assert_called_once_with(runtime, *extra)
                    runtime.log.assert_not_called()

    def test_the_old_gameplay_exception_handling_and_none_for_the_daily_entries(self):
        import cv2
        from importlib import import_module
        for cls_name, _name, module, _extra in TASKS:
            flow = import_module(f"android.{module}")
            for error in (OSError("adb"), ValueError("v"), KeyError("k"), TypeError("t"), RuntimeError("r"),
                          cv2.error("cv")):
                with self.subTest(action=cls_name, error=type(error).__name__):
                    runtime = SimpleNamespace(stopped=False, log=Mock())
                    with patch.object(flow, "run", side_effect=error), \
                            patch("android.device.android_user_stop", return_value=False):
                        if module in GAMEPLAY_KINDS:
                            self.assertIs(call(cls_name, runtime), False)
                            runtime.log.assert_called_once()
                            self.assertTrue(runtime.log.call_args.args[0].startswith("任务未完成："))
                        else:  # nikki.daily_tasks had no handling: the wrapper reports it
                            with self.assertRaises(type(error)):
                                call(cls_name, runtime)
                    if module in GAMEPLAY_KINDS:  # after a user stop: no failure line
                        runtime = SimpleNamespace(stopped=False, log=Mock())
                        with patch.object(flow, "run", side_effect=error), \
                                patch("android.device.android_user_stop", return_value=True):
                            self.assertIs(call(cls_name, runtime), False)
                        runtime.log.assert_not_called()
            with self.subTest(action=cls_name, error="TaskStopped"), \
                    patch.object(flow, "run", side_effect=TaskStopped("stop")), self.assertRaises(TaskStopped):
                call(cls_name, SimpleNamespace(stopped=False, log=Mock()))
            with self.subTest(action=cls_name, error="other"), \
                    patch.object(flow, "run", side_effect=LookupError("x")), self.assertRaises(LookupError):
                call(cls_name, SimpleNamespace(stopped=False, log=Mock()))  # never swallowed (as before)

    def test_the_parameter_is_never_read(self):
        runtime = SimpleNamespace(stopped=False, log=Mock())
        argv = SimpleNamespace(node_name="n", custom_action_param="not json", task_detail=None)
        from android import mailbox
        with patch.object(task_actions, "_runtime", return_value=runtime), \
                patch.object(mailbox, "run", return_value=True) as run:
            self.assertTrue(task_actions.MailboxAction.run.__wrapped__(None, None, argv))
        run.assert_called_once_with(runtime)

    def test_the_entries_name_exactly_the_registered_actions(self):
        from android import agent_main, dev_actions
        from android.check_action import CHECK_ACTION
        self.assertEqual(agent_main.ACTION_MODULES,
                         ("android.check_action", "android.task_actions", "android.dev_actions"))
        public = json.loads((ROOT / "resource_android/pipeline/android_entries.json").read_text(encoding="utf-8"))
        names = {name for _cls, name, _module, _extra in TASKS}
        self.assertEqual({node["custom_action"] for node in public.values()}, names | {CHECK_ACTION})
        dev = {}
        for name in ("android_walk_probe", "android_crystal_route", "android_photo_shot"):
            dev.update(json.loads((ROOT / f"resource_android/pipeline/{name}.json").read_text(encoding="utf-8")))
        self.assertEqual({entry: node["custom_action"] for entry, node in dev.items()},
                         {dev_actions.WALK_PROBE_ENTRY: dev_actions.WALK_PROBE_ACTION,
                          dev_actions.CRYSTAL_ROUTE_ENTRY: dev_actions.CRYSTAL_ROUTE_ACTION,
                          dev_actions.PHOTO_SHOT_ENTRY: dev_actions.PHOTO_SHOT_ACTION})
        self.assertEqual(dev_actions.DEV_ENTRIES, frozenset(dev))
        registered = []
        with patch("maa.agent.agent_server.AgentServer.register_custom_action",
                   side_effect=lambda name, action: registered.append(name) or True):
            import importlib
            for module in agent_main.ACTION_MODULES:
                importlib.reload(importlib.import_module(module))
        self.assertEqual(sorted(registered), sorted(names | {CHECK_ACTION, dev_actions.WALK_PROBE_ACTION,
                                                             dev_actions.CRYSTAL_ROUTE_ACTION,
                                                             dev_actions.PHOTO_SHOT_ACTION}))


class DevGateTests(unittest.TestCase):
    """nikki.android.walk_probe / crystal_route (the flows' own tests are in test_android_move_*.py and
    test_android_teleport_*.py): the switch first, then the entry and kind, then exactly the old call."""

    def run_dev(self, cls_name, entry, kind, enabled, module):
        from android import dev_actions
        from importlib import import_module
        runtime = SimpleNamespace(stopped=False, log=Mock())
        argv = SimpleNamespace(custom_action_param=json.dumps({"kind": kind}), task_detail=SimpleNamespace(entry=entry))
        flow = import_module(f"android.{module}")
        with patch("android.runtime.AndroidRuntime", return_value=runtime), \
                patch.dict(os.environ, {dev_actions.DEV_ENTRIES_ENV: enabled}), \
                patch.object(flow, "run", return_value=True) as run:
            result = getattr(dev_actions, cls_name).run.__wrapped__(None, None, argv)
        return result, run, runtime

    def test_refused_without_the_switch_with_the_old_admission_line(self):
        for cls_name, entry, kind, module in (
                ("WalkProbeAction", "MaaNikki_AndroidWalkProbe", "android_walk_probe", "walk_probe"),
                ("CrystalRouteAction", "MaaNikki_AndroidCrystalRoute", "android_crystal_route", "crystal_route"),
                ("PhotoShotAction", "MaaNikki_AndroidPhotoShot", "android_photo_shot", "photo_shot")):
            with self.subTest(action=cls_name):
                result, run, runtime = self.run_dev(cls_name, entry, kind, "", module)
                self.assertFalse(result)
                run.assert_not_called()
                self.assertEqual(runtime.log.call_args.args[0], f"{entry} 不在当前系统开放：安卓模拟器暂不开放这个任务，已跳过。")
                result, run, runtime = self.run_dev(cls_name, entry, kind, entry, module)
                self.assertTrue(result)
                run.assert_called_once_with(runtime, {"kind": kind})


class StopTests(FreshAndroidState):
    """No failure scene and no 本项未完成 after a user stop (the old test_android_backend.py tests)."""

    def request_stop(self):
        path = self.state.stop_request()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stop", encoding="utf-8")
        return path

    def monthly_runtime(self):
        from android.runtime import AndroidRuntime
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt._evidence, rt.log = Mock(), Mock()
        return rt

    def run_from_a_screen_it_will_not_leave(self, rt, flow):
        frame = np.zeros((720, 1280, 3), np.uint8)
        # monthly first looks at its start frame for its own reward layer: here it is something else.
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.monthly.look", return_value=("other", None, frame, None, None)), \
                patch("android.pages.to_hud",
                      side_effect=lambda rt, rejected, **kw: (rejected(frame, "奖励层"), False)[1]):
            self.assertFalse(flow.run(rt))

    def test_android_diagnostic_frames_are_not_saved_after_a_stop(self):
        from android import monthly, shop
        for flow, stage in ((monthly, "android_monthly_start"), (shop, "android_weekly_start")):
            with self.subTest(flow=flow.__name__):
                rt = self.monthly_runtime()
                self.run_from_a_screen_it_will_not_leave(rt, flow)  # no stop: the start frame is saved and reported
                self.assertEqual(rt._evidence.save.call_args.args[0], stage)
                self.assertIn("本项未完成", rt.log.call_args.args[0])
                rt = self.monthly_runtime()
                self.request_stop()
                self.run_from_a_screen_it_will_not_leave(rt, flow)
                rt._evidence.save.assert_not_called()
                rt.log.assert_not_called()
                self.state.stop_request().unlink()

    def test_the_weekly_frame_before_the_first_swipe_is_not_kept_after_a_stop(self):
        from android import shop
        frame = np.zeros((720, 1280, 3), np.uint8)
        with android_run(), patch("diagnostics.save_image", return_value="kept") as save:
            self.assertEqual(shop.keep_frame("before_first_swipe", frame), "kept")
            self.request_stop()
            self.assertIsNone(shop.keep_frame("before_first_swipe", frame))
        save.assert_called_once()

    def test_the_weekly_frame_is_kept_under_logs_android_with_both_uids_masked(self):
        # Intended difference 4 (docs/android-p4-comparison.md): not debug/android_weekly, which the desktop
        # collector's tree holds; the menu's UID masked too (android.session.masked_frame), the corner by upstream.
        import cv2
        from android import shop
        frame = np.full((720, 1280, 3), 200, np.uint8)
        with tempfile.TemporaryDirectory() as data, android_run(), \
                patch.dict(os.environ, {"MAANIKKI_DATA_DIR": data}):
            path = Path(shop.keep_frame("before_first_swipe", frame))
            files = [p.relative_to(data).as_posix() for p in Path(data).rglob("*") if p.is_file()]
            saved = cv2.imread(str(path))
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].startswith("logs/android/on_error/android_weekly/"), files)
        self.assertTrue(files[0].endswith("-before_first_swipe.jpg"), files)  # routine: JPEG (risk 713)
        self.assertLess(int(saved[312, 1000].max()), 30)  # the menu's UID (MENU_UID_ROI)
        self.assertLess(int(saved[710, 10].max()), 30)  # the HUD corner's (upstream's uid_roi)
        self.assertGreater(int(saved[360, 640].min()), 170)
        self.assertEqual(int(frame[312, 1000].min()), 200)  # the caller's frame is not changed

    def test_the_android_flows_report_no_failure_after_a_stop(self):
        from android import mailbox, monthly, shop
        for flow in (mailbox, monthly, shop):
            with self.subTest(flow=flow.__name__):
                rt = SimpleNamespace(stopped=False, log=Mock())
                with android_run():
                    self.assertFalse(flow.fail(rt, "没能回到大世界"))
                    rt.log.assert_called_once()
                    rt.log.reset_mock()
                    self.request_stop()
                    self.assertFalse(flow.fail(rt, "没能回到大世界"))
                    rt.log.assert_not_called()
                    self.state.stop_request().unlink()


class DuplicateLoginTests(unittest.TestCase):
    def test_the_check_the_account_confirmation_and_the_walk_stop_on_it(self):
        # The old test_android_actions.py test (it needed android.move, step P4).
        from android_test_support.screens import duplicate
        from android import account, actions, check, move, pages
        frame = object()
        dialog = duplicate(duck=True)
        runtime = SimpleNamespace(capture=Mock(return_value=frame), _recognizer_on=Mock(return_value=dialog),
                                  diagnostic=Mock(), log=Mock(), _device_focus_now=Mock(return_value=True),
                                  _frame_still_valid=Mock(return_value=True))
        self.assertFalse(check.check(runtime))  # a failed check, its frame saved
        self.assertIs(runtime.diagnostic.call_args.kwargs["image"], frame)
        self.assertIn(actions.DUPLICATE_LOGIN_STOP, runtime.log.call_args.args[0])
        with self.assertRaises(pages.DuplicateLogin) as caught:
            account.confirm_frame(runtime, account.Binding("key", frame), frame)
        self.assertIs(caught.exception.frame, frame)
        verdict = move.classify(actions.read_screen(duplicate(duck=True)), duplicate(duck=True))
        self.assertEqual((verdict.kind, verdict.reason), ("other", actions.DUPLICATE_LOGIN_STOP))


class RedeemSourceTests(unittest.TestCase):
    """agent/android/redeem_source.py holds copies of upstream's pure functions (intended difference 1): each copied
    definition is character for character upstream's, so an upstream change shows here."""

    COPIED = {
        "agent/daily/redeem_codes.py": ("BILIWIKI_REDEEM_URL", "QQBOT_REDEEM_URL", "_CODE_TOKEN_RE", "_SUBOBJECT_RE",
                                        "_COOLDOWN_RE", "_USED_RE", "_EXPIRED_RE", "_parse_expiry", "_fetch_json",
                                        "_fetch_biliwiki_codes", "_fetch_qqbot_codes", "_load_local_catalog_codes",
                                        "parse_extra_codes", "collect_candidate_codes", "_classify_hint"),
        "agent/data_paths.py": ("_SLOT_RE", "_REQUIRED_OVERLAY_FILES", "_slot_complete"),
    }
    # From the old stack's agent/data_paths.py (5fee6e53): the two-root resolver (P4 review round 1, finding 5).
    OLD_REV, OLD_COPIED = "5fee6e53", ("_roots", "active_overlay_dir", "data_path")
    OWN = {"ROOT"}  # None: data_path's two roots (the module's docstring)

    @staticmethod
    def definitions(path, source=None):
        import ast
        source = (ROOT / path).read_text(encoding="utf-8") if source is None else source
        found = {}
        for node in ast.parse(source).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                found[node.name] = ast.get_source_segment(source, node)
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                found[node.targets[0].id] = ast.get_source_segment(source, node)
        return found

    def test_every_copy_is_upstreams_and_nothing_else_is_defined(self):
        copy = self.definitions("agent/android/redeem_source.py")
        names = set()
        for path, wanted in self.COPIED.items():
            upstream = self.definitions(path)
            for name in wanted:
                with self.subTest(name=name):
                    self.assertEqual(copy.get(name), upstream[name])
            names |= set(wanted)
        self.assertEqual(set(copy), names | set(self.OLD_COPIED) | self.OWN)  # nothing else of its own
        self.assertIsNone(__import__("android.redeem_source", fromlist=["ROOT"]).ROOT)

    def old_data_paths(self):
        """The old stack's agent/data_paths.py from Git, or skip where the old commit is not in the repository."""
        import subprocess
        done = subprocess.run(["git", "-C", str(ROOT), "show", f"{self.OLD_REV}:agent/data_paths.py"],
                              capture_output=True, text=True, encoding="utf-8")
        if done.returncode != 0:
            self.skipTest(f"the old stack's commit {self.OLD_REV} is not in this repository")
        return done.stdout.replace("\r\n", "\n")

    def test_the_resolver_is_the_old_stacks(self):
        copy = self.definitions("agent/android/redeem_source.py")
        old = self.definitions("agent/data_paths.py", self.old_data_paths())
        for name in self.OLD_COPIED:
            with self.subTest(name=name):
                self.assertEqual(copy[name], old[name])

    def catalog(self, folder, code):
        path = Path(folder) / "resource/data/redeem_codes.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"codes": [{"code": code}]}), encoding="utf-8", newline="\n")

    def roots(self, tmp):
        """A writable data root with a complete active slot holding an overlay-only code, and a separate install root
        with the bundled catalog (P4 review round 1, finding 5's scenario)."""
        from android import redeem_source
        data, install = Path(tmp) / "data", Path(tmp) / "install"
        slot = data / "data_overlay" / "slots" / "s1"
        for name in redeem_source._REQUIRED_OVERLAY_FILES:
            (slot / name).parent.mkdir(parents=True, exist_ok=True)
            (slot / name).write_bytes(b"")
        (data / "data_overlay" / "active.json").write_text(json.dumps({"schema_version": 1, "slot": "s1"}),
                                                            encoding="utf-8", newline="\n")
        self.catalog(slot, "OVERLAY1")
        self.catalog(install, "BUNDLED1")
        return data, install

    def test_the_local_catalog_comes_from_the_slot_in_the_data_root(self):
        import datetime as dt
        from android import redeem_source
        env = {k: v for k, v in os.environ.items() if k != "PI_MAANIKKI_DATA_OVERLAY"}
        now = dt.datetime(2026, 12, 4, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env, clear=True):
            data, install = self.roots(tmp)
            with patch.object(redeem_source, "DATA_ROOT", data), patch.object(redeem_source, "RESOURCE_ROOT", install):
                self.assertEqual(redeem_source._load_local_catalog_codes(now, set()), ["OVERLAY1"])
                self.assertEqual(redeem_source.collect_candidate_codes(online=False, now=now), [("OVERLAY1", False)])
            # A slot only under the install root is not the data root's: the bundled catalog.
            with patch.object(redeem_source, "DATA_ROOT", Path(tmp) / "empty"), \
                    patch.object(redeem_source, "RESOURCE_ROOT", install):
                self.assertEqual(redeem_source._load_local_catalog_codes(now, set()), ["BUNDLED1"])

    def test_the_old_resolver_and_the_copy_pick_the_same_file(self):
        import sys as _sys
        import types
        source = self.old_data_paths()
        env = {k: v for k, v in os.environ.items() if k != "PI_MAANIKKI_DATA_OVERLAY"}
        from android import redeem_source
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env, clear=True):
            data, install = self.roots(tmp)
            for data_root in (data, Path(tmp) / "empty"):
                with self.subTest(data_root=data_root.name):
                    stub = types.ModuleType("app_paths")
                    stub.DATA_ROOT, stub.RESOURCE_ROOT = data_root, install
                    namespace = {"__name__": "old_data_paths"}
                    with patch.dict(_sys.modules, {"app_paths": stub}):
                        exec(compile(source, "old data_paths.py", "exec"), namespace)
                    old = namespace["data_path"]("resource/data/redeem_codes.json")  # the old redeem code list's call
                    with patch.object(redeem_source, "DATA_ROOT", data_root), \
                            patch.object(redeem_source, "RESOURCE_ROOT", install):
                        new = redeem_source.data_path("resource/data/redeem_codes.json", redeem_source.ROOT)
                    self.assertEqual(new, old)

    def test_the_module_loads_neither_upstream_module(self):
        import subprocess
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import android.redeem_source; "
                "print(sorted(m for m in ('daily', 'daily.redeem_codes', 'daily.runtime', 'data_paths') "
                "if m in sys.modules))")
        done = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c", code, str(ROOT / "agent")],
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.stdout.strip(), "[]", done.stderr[-2000:])

    def test_the_options_are_the_nodes_defaults_through_node_action_params(self):
        from android import redeem
        context = SimpleNamespace(get_node_data=Mock(return_value=None))  # an Android run's override is {}
        with patch("android.redeem_source.collect_candidate_codes", return_value=[]) as collect:
            redeem.candidates(SimpleNamespace(context=context, log=Mock()))
        self.assertEqual(collect.call_args.kwargs["online"], True)
        self.assertEqual(collect.call_args.kwargs["extra_raw"], "")
        self.assertEqual([c.args for c in context.get_node_data.call_args_list],
                         [("MaaNikki_RedeemCodes_Online",), ("MaaNikki_RedeemCodes_Extra",)])


class BindingHelpers:
    """A real runtime, a binding told on a marked frame, and a stand-in claim tap that records what reached it."""

    def runtime(self):
        from android.runtime import AndroidRuntime
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt._focus_generation = 0
        return rt

    def told(self):
        """A binding told on a frame marked under the current focus generation and epoch, before any input."""
        from android import account
        frame = np.zeros((4, 4, 3), np.uint8)
        self.state.mark(frame, 0, SimpleNamespace(state="none", boot_id="b", latest=1))
        return account.Binding("0123456789abcdef", frame)

    def reach(self, flow, call):
        """``call()`` with ``flow.pages.tap_on_page`` recording whether the claim tap was reached and the binding
        held there; the stand-in tap reports a stop before sending (nothing goes out)."""
        reached = []

        def tap_on_page(rt, title, node, **kwargs):
            reached.append((node, self.pending.binding.valid(rt), callable(kwargs.get("accept"))))
            return False
        with patch.object(flow.pages, "tap_on_page", tap_on_page):
            call()
        return reached


class BindingAfterInputTests(BindingHelpers, FreshAndroidState):
    """account.Binding.valid compares only the binding frame's focus generation and device epoch (step P4, approved:
    docs/android-p4-comparison.md section 2.4): inputs since do not void it, a focus or epoch change does. Step P2's
    rule (_frame_still_valid also requires no input since the frame) stays in force for every tap's own frames. On
    the real runtime (AndroidRuntime._frame_still_valid and the real input state, not the tests' always-valid stand-in)
    the 朝夕心愿 and 奇迹之旅 claims reach their claim tap after the taps from the HUD to their page."""

    def test_inputs_keep_the_binding_and_a_focus_or_epoch_change_voids_it(self):
        rt = self.runtime()
        binding = self.told()
        self.assertTrue(binding.valid(rt))
        for _tap in range(3):  # the taps from the HUD to the page (no focus change)
            self.state.sent_input()
        self.assertFalse(rt._frame_still_valid(binding.frame))  # P2's rule for a tap's frames: unchanged
        self.assertTrue(binding.valid(rt))
        rt._focus_generation = 1  # a focus change (a pause and resume)
        self.assertFalse(binding.valid(rt))
        rt._focus_generation = 0
        self.assertTrue(binding.valid(rt))
        self.state.observed_loss()  # a lost device: the epoch moves
        self.assertFalse(binding.valid(rt))
        unmarked = type(binding)(binding.key, np.zeros((4, 4, 3), np.uint8))
        self.assertFalse(unmarked.valid(rt))  # a frame without marks is never current

    def test_a_zhaoxi_claim_reaches_its_tap_after_the_taps_to_its_page(self):
        from android import daily
        rt = self.runtime()
        with tempfile.TemporaryDirectory() as root:
            self.pending = daily.PendingClaims(root, self.told())
            for _tap in range(3):  # duck/shortcut, card, tab
                self.state.sent_input()
            before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
            reached = self.reach(daily, lambda: self.assertIsNone(daily.claim(rt, daily.ZHAOXI, 0, before,
                                                                               self.pending)))
            self.assertEqual(reached, [(daily.CIRCLE_LIT, True, True)])
            self.assertEqual(self.pending.keys(), set())  # recorded before the tap, taken back: nothing went out
            rt._focus_generation = 1  # after a focus change the claim stops before its tap
            with self.assertRaises(daily.Stop):
                self.reach(daily, lambda: daily.claim(rt, daily.ZHAOXI, 0, before, self.pending))

    def test_a_monthly_claim_reaches_its_tap_after_the_taps_to_its_page(self):
        from android import monthly
        rt = self.runtime()
        frame = np.zeros((4, 4, 3), np.uint8)
        with tempfile.TemporaryDirectory() as root:
            self.pending = monthly.PendingClaims(root, self.told())
            for _tap in range(3):  # the shortcut, the tab
                self.state.sent_input()
            view = monthly.View(monthly.TASK, "enabled", .9)
            with patch.object(monthly, "look", return_value=("view", view, frame, None, None)):
                reached = self.reach(monthly, lambda: self.assertFalse(monthly.claim(rt, monthly.TASK,
                                                                                      self.pending)))
                self.assertEqual(reached, [(monthly.CLAIM_ALL, True, True)])
                self.assertEqual(self.pending.tabs(), set())
                rt._focus_generation = 1
                with self.assertRaises(monthly.Stop):
                    self.reach(monthly, lambda: monthly.claim(rt, monthly.TASK, self.pending))


class GameInstanceTests(BindingHelpers, FreshAndroidState):
    """A restart of the game (same package, another process: another account may be logged in) advances the device
    epoch on the focus reading that sees it (step P4, review round 1, finding 1; the reading names the process in the
    same shell call), so frames and account bindings from the old process are stale."""

    @staticmethod
    def stat(pid, start, name="(com.papegames.infinitynikki)"):
        """A /proc/<pid>/stat line: field 22 (the start time) is the 20th field after the name."""
        return f"{pid} {name} S " + " ".join(str(n) for n in range(1, 19)) + f" {start} 4096 512"

    @classmethod
    def focus(cls, pid, start, name="(com.papegames.infinitynikki)"):
        """What FOCUS_READING prints with the game in front and one process ``pid`` started at ``start``."""
        from android_test_support.backend import FOCUS_GAME
        return FOCUS_GAME + f"__pidof=0:{pid}\n__stat={pid}:{cls.stat(pid, start, name)}\n"

    def target(self, output):
        from android.target import AndroidTarget
        from android_test_support.backend import INFO, FakeShellController
        controller = FakeShellController({"mCurrentFocus": output})
        return AndroidTarget(INFO, controller), controller

    def test_the_reading_parses_the_instance(self):
        from android.target import FOCUS_READING, game_instance
        self.assertIn("mCurrentFocus", FOCUS_READING)
        self.assertIn("pidof com.papegames.infinitynikki", FOCUS_READING)
        two = f"__pidof=0:4321 1234\n__stat=4321:{self.stat(4321, 900)}\n__stat=1234:{self.stat(1234, 800)}\n"
        self.assertEqual(game_instance("x\n" + two), ((1234, 800), (4321, 900)))
        self.assertEqual(game_instance("__pidof=1:\n"), ())  # pidof ran and confirmed no match: no process
        # Narrow review, finding 1: a partial sample is no instance at all (None changes nothing).
        for unreadable in (None, "", "mCurrentFocus=x\n",
                           "__pidof=0:42\n__stat=42:\n",  # the stat read failed
                           "__pidof=0:42\n",  # no stat line
                           "__pidof=127:\n", "__pidof=0:\n", "__pidof=1:42\n",  # pidof missing, odd statuses
                           "__pidof=0:4a\n", f"__pidof=0:42 43\n__stat=42:{self.stat(42, 8)}\n",  # one pid unread
                           f"__pidof=0:42\n__stat=42:{self.stat(42, 'x')}\n",  # a start time that is no number
                           f"__pidof=0:42\n__stat=42:{self.stat(43, 8)}\n",  # another process's line
                           f"__pidof=0:42\n__stat=42:{self.stat(42, 8)}\n__stat=42:{self.stat(42, 8)}\n",
                           "__pidof=0:42\n__pidof=0:42\n"):
            with self.subTest(output=unreadable):
                self.assertIsNone(game_instance(unreadable))

    def test_the_start_time_is_read_after_the_names_last_parenthesis(self):
        # Narrow review, finding 2: spaces and parentheses in the process name do not shift field 22.
        from android.target import game_instance
        for name in ("(Game Worker)", "(a) b)", "(x (y) z)", "()"):
            with self.subTest(name=name):
                first = game_instance(f"__pidof=0:42\n__stat=42:{self.stat(42, 800, name)}\n")
                again = game_instance(f"__pidof=0:42\n__stat=42:{self.stat(42, 900, name)}\n")
                self.assertEqual((first, again), (((42, 800),), ((42, 900),)))

    def test_a_new_process_advances_the_epoch_and_nothing_else_does(self):
        target, controller = self.target(self.focus(1234, 800))
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.epoch, 1)  # the first sight of a running game
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.epoch, 1)  # the same process: unchanged
        from android_test_support.backend import FOCUS_GAME
        controller.outputs["mCurrentFocus"] = FOCUS_GAME  # no instance line (unreadable): unchanged
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.epoch, 1)
        controller.outputs["mCurrentFocus"] = FOCUS_GAME + "__pidof=0:1234\n__stat=1234:\n"  # partial: unchanged
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.epoch, 1)
        controller.outputs["mCurrentFocus"] = self.focus(1234, 800)  # good again, the same process: unchanged
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.epoch, 1)
        controller.outputs["mCurrentFocus"] = self.focus(1234, 801)  # pid reused, another start: another process
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.epoch, 2)
        controller.outputs["mCurrentFocus"] = self.focus(4321, 900)
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.epoch, 3)
        self.assertTrue(all("__pidof=" in command for command in controller.commands))  # one shell call per reading
        self.assertEqual(len(controller.commands), 7)

    def test_capture_settles_while_good_and_partial_readings_alternate(self):
        # Narrow review, finding 1: a partial reading of an unchanged process no longer advances the epoch, so the
        # capture loop keeps a frame (after the first sight's one discarded frame) instead of discarding forever.
        from android.runtime import AndroidRuntime
        from android_test_support.backend import FOCUS_GAME, SETTLED
        good, partial = self.focus(1234, 800), FOCUS_GAME + "__pidof=0:1234\n__stat=1234:\n"
        readings = iter([good, partial] * 20)

        class Controller:
            def post_shell(self, command, timeout):
                output = next(readings)
                return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=True, get=lambda: output))
        target = self.target(good)[0]
        target.controller = Controller()
        frames = iter([np.full((720, 1280, 3), value, np.uint8) for value in range(1, 9)])
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt.controller = SimpleNamespace(post_screencap=Mock(side_effect=lambda: SimpleNamespace(
            wait=lambda: None, succeeded=True, get=lambda frame=next(frames): frame)))
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.invalidate_frame, rt.validate_frame = Mock(), Mock(), Mock()
        rt.observation_generation = Mock(return_value=0)
        rt._evidence = SimpleNamespace(remember_frame=Mock())
        rt._active_inputs = Mock(return_value=SimpleNamespace(foreground=target.foreground, check=Mock(),
                                                               window_only=False))
        rt._device_target = SimpleNamespace(touch_snapshot=Mock(return_value=SETTLED))
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertIsNotNone(image)
        self.assertEqual(rt.controller.post_screencap.call_count, 2)  # one discarded at the first sight, one kept
        self.assertEqual(self.state.epoch, 1)


    def test_after_a_restart_the_old_binding_is_void_and_no_claim_tap_or_record_follows(self):
        from android import daily, monthly
        rt = self.runtime()
        target, controller = self.target(self.focus(1234, 800))
        self.assertTrue(target.foreground())  # account A's game process
        frame = np.zeros((4, 4, 3), np.uint8)
        with tempfile.TemporaryDirectory() as root:
            binding = self.told()  # A told on the HUD of that process
            self.state.sent_input()  # the taps to the page
            self.assertTrue(binding.valid(rt))
            controller.outputs["mCurrentFocus"] = self.focus(4321, 900)  # the game restarted (B may be logged in)
            self.assertTrue(target.foreground())  # still the game's package in front
            self.assertFalse(binding.valid(rt))
            self.pending = daily.PendingClaims(root, binding)
            before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
            self.pending = monthly.PendingClaims(root, binding)
            view = monthly.View(monthly.TASK, "enabled", .9)
            # A claim tap would raise AssertionError, which assertRaises(Stop) does not take.
            with patch.object(monthly, "look", return_value=("view", view, frame, None, None)), \
                    patch.object(monthly.pages, "tap_on_page", side_effect=AssertionError("claim tap")), \
                    patch.object(daily.pages, "tap_on_page", side_effect=AssertionError("claim tap")):
                with self.assertRaises(monthly.Stop):
                    monthly.claim(rt, monthly.TASK, self.pending)
                with self.assertRaises(daily.Stop):
                    daily.claim(rt, daily.ZHAOXI, 0, before, daily.PendingClaims(root, binding))
            self.assertEqual([p for p in Path(root).rglob("*") if p.is_file()], [])  # A's records untouched


class ClientRunFocusReadTests(BindingHelpers, FreshAndroidState):
    """The whole-preset client run of 2026-12-06 18:25: eight tasks in one agent process; task 5 (奇迹之旅) stopped
    before a lit claim with 「开始时认出游戏账号之后焦点变过」 while its stop record showed focus generation 0. The client's
    controller log holds exactly one failed shell call in the whole run: the focus reading posted at 18:28:07.400 (one
    of 1,445), between task 5's binding and its claim; the session's wait only read again (no pause, the generation
    stayed 0), but the failed reading had advanced the device epoch, which voided the binding. The state earlier tasks
    leave in the process was not at fault.

    Option C (orchestrator, 2026-12-06): a reading whose shell call failed is read again at once in the same locked
    step; a re-read naming the game and the same process instance keeps the binding (the frame epoch still moves);
    anything else is a loss as before. Each case runs with one device state for the process and a new session, target
    and runtime per task (as android.registration builds them)."""

    PID_OUTPUT = "1234\n__exit=0\n"

    class Controller:
        """FOCUS_READING answers from ``focus`` in order (None: the shell call fails, as the adb child's error return
        at 18:28:07.697 did); pidof (AndroidTarget.exists) always finds the game."""

        def __init__(self, focus):
            self.focus, self.failed, self.readings = iter(focus), 0, 0

        def post_shell(self, command, timeout):
            if "mCurrentFocus" in command:
                output = next(self.focus)
                self.readings += 1
            else:
                output = ClientRunFocusReadTests.PID_OUTPUT
            self.failed += output is None
            return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=output is not None, get=lambda: output))

    def run_task(self, root, focus):
        """One task: a wait (two readings), the binding told on a fresh frame, three taps each with a wait after it,
        then the 奇迹之旅 claim on a lit 一键领取 (the claim tap is a stand-in that sends nothing). ``focus`` scripts the
        task's focus readings in order. Returns what reached the claim tap (or the Stop), the session's generation,
        the failed shell calls and the readings taken."""
        from android import monthly
        from android.session import AndroidSession
        from android.target import AndroidTarget
        from android_test_support.backend import INFO
        controller = self.Controller(focus)
        target = AndroidTarget(INFO, controller)
        session = AndroidSession(SimpleNamespace(tasker=SimpleNamespace(stopping=False), run_task=Mock()))
        adapter = SimpleNamespace(target=target, foreground=target.foreground, stopped=lambda: False)
        rt = self.runtime()
        session.wait(adapter)
        self.pending = monthly.PendingClaims(root, self.told())
        for _tap in range(3):  # the shortcut, the card, the tab
            self.state.sent_input()
            session.wait(adapter)
        view = monthly.View(monthly.TASK, "enabled", .9)
        frame = np.zeros((4, 4, 3), np.uint8)
        with patch.object(monthly, "look", return_value=("view", view, frame, None, None)):
            try:
                reached = self.reach(monthly, lambda: monthly.claim(rt, monthly.TASK, self.pending))
            except monthly.Stop as stop:
                reached = stop
        session.context.run_task.assert_not_called()  # no pause notice: the session never paused
        self.assertIsNone(next(controller.focus, None))  # every scripted reading was taken
        return reached, session.generation, controller.failed, controller.readings

    @staticmethod
    def game(pid=1234, start=800):
        return GameInstanceTests.focus(pid, start)

    def four_tasks(self, root):
        for _task in range(4):
            self.run_task(root, [self.game()] * 8)

    def assert_claimed(self, outcome, failed, readings):
        from android import monthly
        self.assertEqual(outcome, ([(monthly.CLAIM_ALL, True, True)], 0, failed, readings))

    def assert_voided(self, outcome, failed, readings):
        from android import monthly
        reached, generation, failed_here, readings_here = outcome
        self.assertIsInstance(reached, monthly.Stop)
        self.assertTrue(str(reached).startswith("开始时认出游戏账号之后焦点变过"))
        self.assertEqual((generation, failed_here, readings_here), (0, failed, readings))
        self.assertEqual(self.pending.tabs(), set())  # nothing recorded, no claim tap reached

    def test_five_tasks_in_one_process_keep_each_binding_when_every_reading_is_good(self):
        with tempfile.TemporaryDirectory() as root:
            for task in range(5):
                with self.subTest(task=task + 1):
                    self.assert_claimed(self.run_task(root, [self.game()] * 8), 0, 8)
            self.assertEqual((self.state.epoch, self.state.account_epoch), (1, 1))  # the first sight, in task 1

    def test_one_failed_reading_after_the_binding_is_read_again_and_the_claim_tap_is_reached(self):
        with tempfile.TemporaryDirectory() as root, patch("android.target.count") as counted:
            self.four_tasks(root)
            # Task 5, the 18:28:07 case: the second reading of the wait after the first tap fails; its re-read
            # confirms the game and the process, so the wait returns with no further reading.
            self.assert_claimed(self.run_task(root, [self.game()] * 3 + [None] + [self.game()] * 5), 1, 9)
        self.assertEqual((self.state.epoch, self.state.account_epoch), (2, 1))  # frames stale, the account kept
        self.assertEqual(self.state.epoch_causes, {"instance_first": 1, "focus_reread": 1})
        self.assertEqual([c.args for c in counted.call_args_list], [("focus.reread",), ("focus.reread_confirmed",)])

    def test_two_failed_readings_in_a_row_void_the_binding(self):
        with tempfile.TemporaryDirectory() as root:
            self.four_tasks(root)
            # The re-read fails too: a loss as before; the wait reads twice more (both good) and returns.
            self.assert_voided(self.run_task(root, [self.game()] * 3 + [None, None] + [self.game()] * 6), 2, 11)
        self.assertEqual(self.state.epoch_causes, {"instance_first": 1, "focus_unreadable": 2})

    def test_the_stop_record_names_why_the_epoch_moved(self):
        from android.session import AndroidEvidence
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as data:
            self.four_tasks(root)
            reached, *_rest = self.run_task(root, [self.game()] * 3 + [None, None] + [self.game()] * 6)
            with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": data}):
                AndroidEvidence().save("android_monthly_stop_0", str(reached), image=np.zeros((720, 1280, 3), np.uint8))
            records = list(Path(data).rglob("*.json"))
            self.assertEqual(len(records), 1)
            epoch = json.loads(records[0].read_text(encoding="utf-8"))["device_epoch"]
        self.assertEqual({key: epoch[key] for key in ("epoch", "account_epoch", "causes")},
                         {"epoch": 3, "account_epoch": 3, "causes": {"instance_first": 1, "focus_unreadable": 2}})
        self.assertEqual([(entry["epoch"], entry["cause"]) for entry in epoch["recent"]],
                         [(1, "instance_first"), (2, "focus_unreadable"), (3, "focus_unreadable")])

    def test_a_reading_of_another_package_voids_the_binding_at_once_without_a_re_read(self):
        from android_test_support.backend import FOCUS_LAUNCHER
        launcher = FOCUS_LAUNCHER + "__pidof=0:1234\n__stat=1234:" + GameInstanceTests.stat(1234, 800) + "\n"
        with tempfile.TemporaryDirectory() as root, patch("android.target.count") as counted:
            self.four_tasks(root)
            self.assert_voided(self.run_task(root, [self.game()] * 3 + [launcher] + [self.game()] * 6), 0, 10)
        counted.assert_not_called()
        self.assertEqual(self.state.epoch_causes, {"instance_first": 1, "focus_other": 1})

    def test_a_re_read_that_does_not_confirm_the_same_process_voids_the_binding(self):
        from android_test_support.backend import FOCUS_GAME
        cases = (("another process", self.game(4321, 900), [self.game(4321, 900)] * 4,
                  {"instance_first": 1, "focus_unreadable": 1, "instance": 1}),
                 ("the same pid restarted", self.game(1234, 801), [self.game(1234, 801)] * 4,
                  {"instance_first": 1, "focus_unreadable": 1, "instance": 1}),
                 ("no instance line", FOCUS_GAME, [self.game()] * 4, {"instance_first": 1, "focus_unreadable": 1}),
                 ("another package", "  mCurrentFocus=null\n", [self.game()] * 6,
                  {"instance_first": 1, "focus_unreadable": 1, "focus_other": 1}))
        for name, again, rest, causes in cases:
            with self.subTest(name), tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as data:
                self.state = self.fresh_state(Path(data))  # a process of its own (its own owner lock)
                with patch("android.device._DEVICE_INPUT", self.state):
                    self.four_tasks(root)
                    outcome = self.run_task(root, [self.game()] * 3 + [None, again] + rest)
                    self.assert_voided(outcome, 1, 5 + len(rest))
                    self.assertEqual(self.state.epoch_causes, causes)

    def test_a_failed_reading_before_the_binding_or_in_an_earlier_task_changes_nothing_later(self):
        with tempfile.TemporaryDirectory() as root:
            for task, focus, failed, readings in ((1, [self.game()] * 8, 0, 8),
                                                  (2, [self.game(), None, None] + [self.game()] * 8, 2, 11),
                                                  (3, [self.game()] * 8, 0, 8)):
                with self.subTest(task=task):
                    self.assert_claimed(self.run_task(root, focus), failed, readings)

    def test_a_re_read_of_no_process_confirms_nothing(self):
        # Codex p8-unit5-r1, 1: with no game process last seen (pidof confirmed none, the instance ()), a re-read
        # naming the game window with no process again is not "the same instance": a loss as before.
        from android.target import AndroidTarget
        from android_test_support.backend import FOCUS_GAME, INFO
        none = FOCUS_GAME + "__pidof=1:\n"
        target = AndroidTarget(INFO, self.Controller([none, None, none]))
        self.assertTrue(target.foreground())
        self.assertEqual(self.state.game_instance, ())
        account = self.state.account_epoch
        with patch("android.target.count") as counted:
            self.assertTrue(target.foreground())  # the re-read names the game window: returned as before
        self.assertEqual([c.args for c in counted.call_args_list], [("focus.reread",)])
        self.assertEqual(self.state.account_epoch, account + 1)

    def test_no_re_read_after_the_users_stop(self):
        # The framework's stop fails controller reads (the 19:04 client run's 奇迹之旅 counted one re-read for it):
        # after a stop the failed reading is a loss as before, read once, nothing counted.
        from android.target import AndroidTarget
        from android_test_support.backend import INFO
        controller = self.Controller([self.game(), None, self.game()])
        target = AndroidTarget(INFO, controller)
        self.assertTrue(target.foreground())
        with patch("android.target.user_stop", return_value=True), patch("android.target.count") as counted:
            self.assertFalse(target.foreground())
        counted.assert_not_called()
        self.assertEqual((controller.readings, self.state.epoch, self.state.account_epoch), (2, 2, 2))
        self.assertEqual(self.state.epoch_causes, {"instance_first": 1, "focus_unreadable": 1})

    def test_a_confirmed_re_read_still_makes_earlier_frames_stale_for_taps(self):
        from android.target import AndroidTarget
        from android_test_support.backend import INFO
        target = AndroidTarget(INFO, self.Controller([self.game(), None, self.game()]))
        rt = self.runtime()
        self.assertTrue(target.foreground())  # the first sight of the game
        binding = self.told()
        self.assertTrue(rt._frame_still_valid(binding.frame))
        self.assertTrue(target.foreground())  # failed, re-read: the game, the same process
        self.assertTrue(binding.valid(rt))
        self.assertFalse(rt._frame_still_valid(binding.frame))  # the frame-and-touch side is as strict as before
        self.assertNotEqual(self.state.marks_of(binding.frame), (0, self.state.epoch))

    def test_a_frame_whose_capture_meets_a_confirmed_re_read_is_discarded(self):
        # The focus reading as the screencap completes fails and its re-read confirms the game: the frame is still
        # captured again (as for any failed reading before), only the account epoch is kept.
        from android.runtime import AndroidRuntime
        from android.target import AndroidTarget
        from android_test_support.backend import INFO, SETTLED
        good = self.game()
        # Per capture: the reading before it, the one as it completes, the one after it. Capture 1 is discarded by
        # the first sight of the game; capture 2's middle reading fails and is re-read; capture 3 is kept.
        target = AndroidTarget(INFO, self.Controller([good] * 3 + [good, None, good, good] + [good] * 3))
        frames = iter([np.full((720, 1280, 3), value, np.uint8) for value in range(1, 9)])
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt.controller = SimpleNamespace(post_screencap=Mock(side_effect=lambda: SimpleNamespace(
            wait=lambda: None, succeeded=True, get=lambda frame=next(frames): frame)))
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.invalidate_frame, rt.validate_frame = Mock(), Mock(), Mock()
        rt.observation_generation = Mock(return_value=0)
        rt._evidence = SimpleNamespace(remember_frame=Mock())
        rt._active_inputs = Mock(return_value=SimpleNamespace(foreground=target.foreground, check=Mock(),
                                                               window_only=False))
        rt._device_target = SimpleNamespace(touch_snapshot=Mock(return_value=SETTLED))
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(int(image[0, 0, 0]), 3)
        self.assertEqual(rt.controller.post_screencap.call_count, 3)
        self.assertEqual((self.state.epoch, self.state.account_epoch), (2, 1))
        self.assertIsNone(next(target.controller.focus, None))


class DeviceFocusReadingTests(unittest.TestCase):
    """The focus reading's real output, read once from the emulator (2026-12-04, BlueStacks Air, the game in front,
    one process; the only command run on the device: android.target.FOCUS_READING)."""

    def test_the_real_output_parses_to_the_game_and_one_instance(self):
        from android.target import focused_package, game_instance
        output = (ROOT / "scripts" / "fixtures" / "android" / "focus_reading_device.txt").read_text(encoding="utf-8")
        self.assertEqual(focused_package(output), "com.papegames.infinitynikki")
        self.assertEqual(game_instance(output), ((5809, 305887),))
        # The same process read again (other counters move, the start time does not) is the same instance.
        later = output.replace(" 10793413 ", " 10797474 ").replace(" 825577 ", " 825934 ")
        self.assertNotEqual(later, output)
        self.assertEqual(game_instance(later), game_instance(output))


class StatLineSetTests(unittest.TestCase):
    """A stat line must belong to a pid pidof reported (P4 narrow confirmation): otherwise the sample is unreadable."""

    def test_a_stat_line_for_an_unreported_pid_makes_the_sample_unreadable(self):
        from android.target import game_instance
        stat = GameInstanceTests.stat
        both = f"__pidof=0:42 43\n__stat=42:{stat(42, 800)}\n__stat=43:{stat(43, 900)}\n"
        self.assertEqual(game_instance(both), ((42, 800), (43, 900)))
        self.assertIsNone(game_instance(f"__pidof=0:42\n__stat=42:{stat(42, 800)}\n__stat=43:{stat(43, 900)}\n"))
        self.assertIsNone(game_instance(f"__pidof=1:\n__stat=43:{stat(43, 900)}\n"))
        self.assertEqual(game_instance("__pidof=1:\n"), ())


class FocusReadingShellTests(BindingHelpers, FreshAndroidState):
    """FOCUS_READING run by a POSIX shell (mksh-compatible syntax) with stand-in dumpsys, pidof and cat: the exit
    status, the pidof status and the stat lines reach the parser as the device's shell would give them."""

    def setUp(self):
        super().setUp()
        import shutil
        self.sh = shutil.which("sh")
        if os.name == "nt" or self.sh is None:
            self.skipTest("needs a POSIX sh (macOS, Linux)")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.focus_text = "  mCurrentFocus=Window{1 u0 com.papegames.infinitynikki/x.GameActivity}"
        self.pidof = ("42", 0)
        self.stats = {}

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)

    def run_reading(self, command):
        """(exit status, output) of ``command`` under sh with the stand-ins first on PATH."""
        import subprocess
        (self.tmp / "focus.txt").write_text(self.focus_text + "\n" if self.focus_text else "", encoding="utf-8",
                                            newline="\n")
        self.stub("dumpsys", f"cat '{self.tmp / 'focus.txt'}'")
        if self.pidof is None:
            (self.bin / "pidof").unlink(missing_ok=True)  # no pidof at all: the shell answers 127
        else:
            out, status = self.pidof
            self.stub("pidof", (f"echo {out}; " if out else "") + f"exit {status}")
        proc = self.tmp / "proc"
        import shutil
        shutil.rmtree(proc, ignore_errors=True)
        for pid, line in self.stats.items():
            (proc / pid).mkdir(parents=True, exist_ok=True)
            (proc / pid / "stat").write_text(line + "\n", encoding="utf-8", newline="\n")
        self.stub("cat", f'case "$1" in /proc/*) exec /bin/cat "{proc}${{1#/proc}}" ;; *) exec /bin/cat "$@" ;; esac')
        env = {"PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin", "LC_ALL": "C"}
        done = subprocess.run([self.sh, "-c", command], capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=30)
        return done.returncode, done.stdout

    def instance(self):
        from android.target import FOCUS_READING, game_instance
        status, output = self.run_reading(FOCUS_READING)
        self.assertEqual(status, 0)
        return game_instance(output)

    def test_the_instance_from_the_shell(self):
        self.stats = {"42": GameInstanceTests.stat(42, 800, "(Game Worker)")}
        self.assertEqual(self.instance(), ((42, 800),))
        self.stats = {"42": GameInstanceTests.stat(42, 900, "(Game Worker)")}
        self.assertEqual(self.instance(), ((42, 900),))  # PID reuse with a space in the name: another instance
        self.stats = {}  # the stat read fails (the process is gone, or not readable): no instance
        self.assertIsNone(self.instance())
        self.pidof = ("", 1)  # pidof ran and found nothing
        self.assertEqual(self.instance(), ())
        self.pidof = None  # no pidof: unreadable, not "no process"
        self.assertIsNone(self.instance())

    def test_a_failed_focus_query_fails_the_call_as_before(self):
        # Narrow review, finding 3: without an mCurrentFocus line the old command failed (grep's status), and three
        # failures in a row made the device unreachable; the combined command must do the same.
        from android.device import DeviceUnreachable
        from android.target import AndroidTarget, FOCUS_READING
        from android_test_support.backend import INFO
        self.focus_text = ""
        self.stats = {"42": GameInstanceTests.stat(42, 800)}
        test = self

        class Controller:
            def __init__(self, command):
                self.command = command

            def post_shell(self, _command, timeout):
                status, output = test.run_reading(self.command)
                return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=status == 0, get=lambda: output))
        for command in ("dumpsys window | grep mCurrentFocus", FOCUS_READING):  # before P4, now
            with self.subTest(command=command[:40]):
                self.assertNotEqual(self.run_reading(command)[0], 0)
                target = AndroidTarget(INFO, Controller(command))
                epoch = self.state.epoch
                # Two failed calls: the reading and its re-read (option C); the next reading's call is the third.
                self.assertFalse(target.foreground())
                with self.assertRaises(DeviceUnreachable):
                    target.foreground()
                self.assertGreater(self.state.epoch, epoch)


if __name__ == "__main__":
    unittest.main()

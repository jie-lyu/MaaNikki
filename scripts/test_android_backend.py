"""The Android core (agent/android: device, target, session, runtime, registration) with fakes:
python/python.exe -B scripts/test_android_backend.py.

Runs on any OS: the controller's ADB shell is scripted, no emulator or adb is needed. Ported from the old stack's
scripts/test_android_backend.py (step P2): patches retargeted from host/daily.runtime/task_control to
android.device/android.runtime/android.session; the desktop-only tests (task tiers, capabilities, desktop backends)
are gone with the code they tested.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))
# Whatever an Android test writes under the data root (logs/android/, logs/performance/) goes to a temporary
# directory, never into the checkout or the developer's own data directory.
os.environ["MAANIKKI_DATA_DIR"] = __import__("tempfile").mkdtemp(prefix="maanikki-android-tests-")

from android import device  # noqa: E402
from android.target import UnsupportedInput, connect_target  # noqa: E402
from android.target import (AndroidTarget, NoInput, TouchSnapshot, check_controller_info,  # noqa: E402
                                 focused_package, process_state, recent_events, recovery_reading, touch_snapshot,
                                 touch_state)
from navigation.models import NavigationError  # noqa: E402

ADB_CONTROLLER = {"name": "nikki_android", "type": "Adb", "display_short_side": 720}
INFO = {"type": "adb", "adb_serial": "127.0.0.1:5555", "adb_path": "/opt/homebrew/bin/adb",
        "input_methods": 4, "screencap_methods": 8}
FOCUS_GAME = "  mCurrentFocus=Window{fe7cc5b u0 com.papegames.infinitynikki/com.epicgames.unreal.GameActivity}\n"
# `dumpsys input` around the InputDispatcher's touch state, as read on BlueStacks Air (Android 13, 2026-11-26).
RECENT = ("  RecentQueue: length=3\n"
          "    KeyEvent(deviceId=-1, eventTime=47389000000000, source=KEYBOARD, displayId=-1, action=DOWN, "
          "flags=0x00000000), policyFlags=0x6b000000, age=2000ms\n"
          "    MotionEvent(deviceId=-1, eventTime=47558010000000, source=TOUCHSCREEN, displayId=0, action=DOWN, "
          "actionButton=0x00000000, pointers=[0: (1017.0, 1413.0)]), policyFlags=0x6b000000, age=1237ms\n"
          "    MotionEvent(deviceId=-1, eventTime=47558064000000, source=TOUCHSCREEN, displayId=0, action=UP, "
          "actionButton=0x00000000, pointers=[0: (1017.0, 1413.0)]), policyFlags=0x6b000000, age=1179ms\n"
          "  PendingEvent: <none>\n  InboundQueue: <empty>\n")
TOUCH_NONE = ("  Pointer Capture Requested: false\n  TouchStates: <no displays touched>\n  Display: 0\n"
              "    logicalSize=1920x1080\n")
TOUCH_HELD = ("  Pointer Capture Requested: false\n  TouchStatesByDisplay:\n"
              "    0: down=true, split=true, deviceId=-1, source=0x00001002\n      Windows:\n"
              "        0: name='fe7cc5b com.papegames.infinitynikki/com.epicgames.unreal.GameActivity', "
              "pointerIds=0x80000000, targetFlags=0x105\n  Display: 0\n    logicalSize=1920x1080\n")
FOCUS_LAUNCHER = "  mCurrentFocus=Window{1 u0 com.bluestacks.launcher/com.android.launcher3.Launcher}\n"


@contextmanager
def android_run():
    env = {k: v for k, v in os.environ.items() if k not in ("PI_CONTROLLER", "MAANIKKI_MACOS_EXTRA_TASKS")}
    env["PI_CONTROLLER"] = json.dumps(ADB_CONTROLLER)
    with patch.dict(os.environ, env, clear=True):
        yield


# Every input carries its deciding frame's deadline (time.monotonic); a finite one far ahead where the test is about
# something else.
LATER = 1e12
DEVICE = {"serial": "127.0.0.1:5555", "boot_id": "992f1bef-d353-4a1b-b401-b9867f884164"}
# The touch reading kept with a frame: nothing held, last event at 900, and the guest's boot id.
SETTLED = TouchSnapshot("none", 900, 900, DEVICE["boot_id"])


def advancing_snapshots():
    """A device on which every gesture is dispatched and lifted: each reading has a newer injected UP, nothing held."""
    import itertools
    return (TouchSnapshot("none", time, time) for time in itertools.count(1000, 10))


class FakeShellController:
    def __init__(self, outputs):
        self.outputs, self.commands = outputs, []

    def post_shell(self, command, timeout):
        self.commands.append(command)
        # The focus reading also runs pidof for the game's process instance (android.target.FOCUS_READING, step P4):
        # its scripted answer is the focus one (with no instance line: an unreadable instance, which changes nothing).
        keys = sorted(self.outputs, key=lambda key: key != "mCurrentFocus")
        output = next((self.outputs[key] for key in keys if key in command), None)
        return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=output is not None, get=lambda: output))


try:
    import fcntl  # noqa: F401
    HAS_FLOCK = True
except ImportError:
    HAS_FLOCK = False


REAL_TAKE_OWNER_LOCK = device.take_owner_lock


def injected_owner_lock(path):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise UnsupportedInput("cannot create the lock directory") from None
    return SimpleNamespace(close=lambda: None)


def fake_fcntl(flock):
    return SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=flock)


def register_probe(name, cls):
    """``cls`` wrapped by android.registration.android_action(name), without registering it with the AgentServer."""
    from android.registration import android_action
    with patch("maa.agent.agent_server.AgentServer.register_custom_action", return_value=True):
        return android_action(name)(cls)


class FreshAndroidState(unittest.TestCase):
    """Every test starts with fresh process-wide Android input state (halt flag, focus epoch, frame marks)."""

    def setUp(self):
        import tempfile
        import android.runtime as runtime_module
        self.runtime_module = runtime_module
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_root = Path(tmp.name)
        if not HAS_FLOCK:  # Windows CI: ownership is injected; the real lock is tested on macOS
            owner = patch.object(device, "take_owner_lock", side_effect=injected_owner_lock)
            owner.start()
            self.addCleanup(owner.stop)
        patcher = patch.object(device, "_DEVICE_INPUT", self.fresh_state())
        self.state = patcher.start()
        self.addCleanup(patcher.stop)

    def fresh_state(self, root=...):
        state = device.DeviceInputState(self.data_root if root is ... else root)
        self.addCleanup(lambda: state._owner.close() if state._owner is not None else None)
        return state


class TargetTests(FreshAndroidState):
    def test_focus_parsing_counts_only_the_current_focus(self):
        self.assertEqual(focused_package(FOCUS_GAME), "com.papegames.infinitynikki")
        self.assertEqual(focused_package(FOCUS_LAUNCHER), "com.bluestacks.launcher")
        self.assertIsNone(focused_package("  mCurrentFocus=null\n"))
        self.assertIsNone(focused_package(None))
        self.assertIsNone(focused_package(FOCUS_GAME + FOCUS_LAUNCHER))  # ambiguous

    def test_touch_state_reads_only_the_forms_seen_on_the_device(self):
        self.assertEqual(touch_state(TOUCH_NONE), "none")
        self.assertEqual(touch_state(TOUCH_HELD), "injected")
        self.assertEqual(touch_state(TOUCH_HELD.replace("deviceId=-1", "deviceId=7")), "other")
        two = TOUCH_HELD.replace("  Display: 0", "    1: down=true, split=true, deviceId=-1, source=0x00001002\n"
                                                 "  Display: 0")
        self.assertEqual(touch_state(two.replace("0: down=true, split=true, deviceId=-1",
                                                 "0: down=true, split=true, deviceId=7")), "injected")
        for output in (None, "", "  Display: 0\n",
                       TOUCH_HELD.replace("down=true", "down=false"),  # touched but nothing down: not seen
                       TOUCH_NONE + TOUCH_HELD,  # two touch states: ambiguous
                       "  TouchState: down=false, split=false, deviceId=0, source=0x00000000\n",  # older Android
                       "  TouchStatesByDisplay:\n  Display: 0\n",
                       "  TouchStates: <something else>\n"):
            with self.subTest(output=output):
                self.assertIsNone(touch_state(output))
        self.assertEqual(recent_events(RECENT), [(-1, 47558010000000, "DOWN"), (-1, 47558064000000, "UP")])
        self.assertEqual(recent_events("  RecentQueue: <empty>\n"), [])
        cut = RECENT.split("    MotionEvent(deviceId=-1, eventTime=47558064000000")[0]  # the newest entry missing
        inside = RECENT.split("eventTime=47558064000000")[0] + "\n  PendingEvent: <none>\n"  # cut inside it
        for output in (None, "", TOUCH_NONE, RECENT + RECENT, "  RecentQueue: something\n", cut, inside,
                       "  RecentQueue: length=10\n  PendingEvent: <none>\n"):
            with self.subTest(output=output):
                self.assertIsNone(recent_events(output))  # incl. a queue shorter than its advertised length
        snapshot = touch_snapshot(TOUCH_NONE + RECENT)
        self.assertEqual((snapshot.state, snapshot.latest, snapshot.injected_up),
                         ("none", 47558064000000, 47558064000000))
        self.assertTrue(snapshot.released_after(47558010000000))
        self.assertFalse(snapshot.released_after(47558064000000))  # no lift after the baseline
        self.assertFalse(touch_snapshot(TOUCH_HELD + RECENT).released_after(0))
        self.assertIsNone(touch_snapshot(TOUCH_NONE))  # no recent queue: cannot tie a lift to the gesture
        self.assertIsNone(touch_snapshot(RECENT))
        empty = touch_snapshot(TOUCH_NONE + "  RecentQueue: <empty>\n")
        self.assertEqual((empty.latest, empty.injected_up), (-1, None))
        boot = "992f1bef-d353-4a1b-b401-b9867f884164"
        controller = FakeShellController({"dumpsys input": f"{boot}\n__input__\n{TOUCH_HELD}{RECENT}"})
        target = AndroidTarget(INFO, controller)
        snapshot = target.touch_snapshot()
        self.assertEqual((snapshot.state, snapshot.boot_id), ("injected", boot))
        self.assertEqual(len(controller.commands), 1)  # boot id and dispatcher in one shell call
        self.assertIsNone(touch_snapshot(f"not a uuid\n__input__\n{TOUCH_NONE}{RECENT}").boot_id)

    def test_the_recovery_reading_needs_every_part_from_one_output(self):
        from android.target import RECOVERY_READING
        boot = "992f1bef-d353-4a1b-b401-b9867f884164"
        queues = "  PendingEvent: <none>\n  InboundQueue: <empty>\n"
        ps = "ARGS\ninit second_stage\n[kthreadd]\n" + "".join(f"[kworker/{n}]\n" for n in range(20)) + \
            f"sh -c {RECOVERY_READING}\n__rc=0\n"  # the reading's own command line, then ps's exit status
        helper = "/system/bin/app_process /data/local/tmp com.shxyke.MaaTouch.App\n"

        def reading(dump=TOUCH_NONE + queues, before=ps, after=ps, booted=boot):
            return recovery_reading(f"{booted}\n__ps__\n{before}__input__\n{dump}__ps__\n{after}")
        self.assertEqual(reading(), {"boot_id": boot, "state": "none", "queued": False, "maatouch": False})
        self.assertTrue(reading(before=ps.replace("__rc=0", helper + "__rc=0"))["maatouch"])  # a helper that exited while the dispatcher was read
        self.assertTrue(reading(after=ps.replace("__rc=0", "app_process /data/local/tmp com.shxyke.MaaTouch.App\n__rc=0"))["maatouch"])
        self.assertTrue(reading(dump=TOUCH_NONE + "  PendingEvent: <none>\n  InboundQueue: length=1\n"
                                     "    MotionEvent(deviceId=-1, eventTime=1, action=DOWN)\n")["queued"])
        self.assertTrue(reading(dump=TOUCH_NONE + "  PendingEvent:\n    MotionEvent(...)\n  InboundQueue: <empty>\n")
                        ["queued"])
        self.assertEqual(reading(dump=TOUCH_HELD + queues)["state"], "injected")
        for broken in (reading(booted="nope"), reading(dump=TOUCH_NONE), reading(dump="  Display: 0\n" + queues),
                       reading(before="ARGS\n__rc=0\n"), reading(after="ARGS\ninit second_stage\n__rc=0\n"),
                       reading(before=ps.replace("__rc=0", "__rc=1")),  # ps did not finish cleanly
                       reading(before=ps.replace("__rc=0\n", "")),  # no exit status: may be cut short
                       reading(before="".join(ps.splitlines(keepends=True)[:21]) + "__rc=0\n",
                               after=ps.replace("__rc=0\n", "".join(f"[proc{n}]\n" for n in range(40)) + "__rc=0\n")),
                       # each listing whole on its own (finished, header, init, 20+ rows), one far shorter than the other
                       reading(after=ps.replace("init second_stage", "zygote")), recovery_reading(None),
                       recovery_reading(f"{boot}\n__input__\n{TOUCH_NONE}{queues}__ps__\n{ps}")):
            self.assertIsNone(broken)

    def test_only_an_adb_connection_is_accepted(self):
        self.assertEqual(check_controller_info(INFO), "127.0.0.1:5555")
        for info in ({"type": "win32", "hwnd": 1}, {"type": "adb"}, {"type": "adb", "adb_serial": ""}, None, []):
            with self.subTest(info=info), self.assertRaises(NavigationError):
                check_controller_info(info)

    def test_process_state_needs_a_confirmed_answer(self):
        self.assertTrue(process_state("4242\n__exit=0\n"))
        self.assertTrue(process_state("4242 4243\n__exit=0\n"))
        self.assertFalse(process_state("__exit=1\n"))
        for output in (None, "", "__exit=0\n", "mCurrentFocus=x\n__exit=0\n", "4242\n", "4242\n__exit=1\n"):
            self.assertIsNone(process_state(output), output)

    def test_connect_target_reads_the_device(self):
        controller = FakeShellController({"mCurrentFocus": FOCUS_GAME, "pidof": "4242\n__exit=0\n"})
        controller.info = INFO
        with android_run():
            target = connect_target(controller)
        self.assertIsInstance(target, AndroidTarget)
        self.assertTrue(target.exists())
        self.assertTrue(target.foreground())
        self.assertFalse(target.minimized())
        self.assertFalse(target.hung())
        self.assertEqual(target.hung_details(), {"backend": "android", "serial": target.serial, "hung": False})
        self.assertFalse(target.bring_to_foreground(controller))
        self.assertEqual(target.focus_details()["focused_package"], "com.papegames.infinitynikki")
        self.assertTrue(target.capture_requires_foreground)  # another Android app in front is not the game
        self.assertTrue(target.release_ignores_focus)

    def test_a_dialog_or_launcher_in_front_is_not_the_game(self):
        for outputs in ({"mCurrentFocus": FOCUS_LAUNCHER, "pidof": "4242\n__exit=0\n"},
                        {"mCurrentFocus": "  mCurrentFocus=null\n", "pidof": "4242\n__exit=0\n"},
                        {}):  # shell failed
            target = AndroidTarget(INFO, FakeShellController(outputs))
            self.assertFalse(target.foreground(), outputs)
        self.assertFalse(AndroidTarget(INFO, FakeShellController({"pidof": "__exit=1\n"})).exists())
        self.assertTrue(AndroidTarget(INFO, FakeShellController({})).exists())  # unreadable is not "closed"

    def test_shell_requests_are_serialised_through_reading_the_result(self):
        import threading
        order, gate = [], threading.Event()

        class SharedOutputController:
            """Like MaaFramework: one shell output per controller, replaced by every request."""
            output = None

            def post_shell(self, command, timeout):
                order.append(("post", command))
                SharedOutputController.output = command

                def wait():
                    gate.wait(1)
                    return SimpleNamespace(succeeded=True, get=lambda: SharedOutputController.output)
                return SimpleNamespace(wait=wait)
        target = AndroidTarget(INFO, SharedOutputController())
        results = {}
        threads = [threading.Thread(target=lambda c=c: results.setdefault(c, target._shell(c))) for c in ("a", "b")]
        for thread in threads:
            thread.start()
        gate.set()
        for thread in threads:
            thread.join(2)
        self.assertEqual(results, {"a": "a", "b": "b"})

    def test_a_shell_result_that_raises_is_unreadable(self):
        class Raising:
            def post_shell(self, command, timeout):
                return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=True, get=Mock(side_effect=RuntimeError)))
        self.assertIsNone(AndroidTarget(INFO, Raising())._shell("x"))

    def test_input_primitives_send_nothing_and_there_is_no_window_geometry(self):
        target = AndroidTarget(INFO, FakeShellController({}))
        native = target.input()
        self.assertIsInstance(native, NoInput)
        self.assertIsNone(native.force_key_up(87))
        self.assertIsNone(native.force_mouse_up(1))
        self.assertFalse(native.supports_scene_buttons)
        with self.assertRaises(UnsupportedInput):
            native.press_mouse(1)
        self.assertFalse(native.post_window_key(87, down=True))
        with self.assertRaises(UnsupportedInput):
            native.relative_move(5, 5)
        with self.assertRaises(NavigationError):
            target.geometry()


class UnreachableDeviceTests(FreshAndroidState):
    def test_repeated_shell_failures_stop_with_adb_restart_advice(self):
        controller = FakeShellController({"mCurrentFocus": FOCUS_GAME})
        target = AndroidTarget(INFO, controller)
        self.assertTrue(target.foreground())
        controller.outputs.clear()  # the ADB server stops answering
        # The limit counts shell calls in a row; a failed focus reading is read again once at once (option C,
        # 2026-12-06), so the second reading's first call is the third failed call.
        self.assertFalse(target.foreground())
        self.assertEqual(len(controller.commands), 3)
        with self.assertRaises(device.DeviceUnreachable) as caught:
            target.foreground()
        self.assertEqual(len(controller.commands), 4)
        self.assertIn("adb kill-server", str(caught.exception))
        controller.outputs["mCurrentFocus"] = FOCUS_GAME
        self.assertTrue(target.foreground())  # a success starts the count again
        controller.outputs.clear()
        self.assertFalse(target.foreground())
        controller.outputs["mCurrentFocus"] = FOCUS_GAME
        self.assertTrue(target.foreground())

    def test_an_unreachable_device_makes_earlier_frames_stale(self):
        import numpy as np
        controller = FakeShellController({"mCurrentFocus": FOCUS_GAME})
        target = AndroidTarget(INFO, controller)
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(frame, 0, SETTLED)
        controller.outputs.clear()
        self.assertIs(target.exists(), True)  # unreadable is not "gone" (first failure)
        target.exists()                        # second failure
        with self.assertRaises(device.DeviceUnreachable):
            target.foreground()                # third: raised before any focus reading was recorded
        self.assertNotEqual(self.state.marks_of(frame), (0, self.state.epoch))  # the old frame no longer counts

    def test_shell_reads_hold_the_device_input_lock(self):
        owned = []

        class Device(FakeShellController):
            def post_shell(inner, command, timeout):
                owned.append(self.state.lock._is_owned())
                return super().post_shell(command, timeout)
        target = AndroidTarget(INFO, Device({"mCurrentFocus": FOCUS_GAME, "pidof": "4242\n__exit=0\n"}))
        target.exists()
        target.foreground()
        self.assertEqual(owned, [True, True])  # pidof as well as the focus read



class StopIsNotAnAdbFaultTests(FreshAndroidState):
    """A user stop (stop.request, then the framework's post_stop, which also stops controller operations) makes shell
    reads fail although ADB is fine: those failures end the run as stopped, not as an unreachable device."""

    def request_stop(self):
        path = self.state.stop_request()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stop", encoding="utf-8")
        return path

    def test_a_contact_read_as_held_stays_held_when_the_recent_queue_is_unreadable(self):
        truncated = RECENT.replace("length=3", "length=4")  # a cut-off queue: its events cannot be trusted
        held = touch_snapshot(TOUCH_HELD + truncated)
        self.assertEqual((held.state, held.latest, held.injected_up), ("injected", None, None))
        self.assertFalse(held.released_after(900))
        self.assertIsNone(touch_snapshot(TOUCH_NONE + truncated))  # nothing held: still unreadable as a whole
        self.assertEqual(touch_snapshot(TOUCH_HELD + RECENT).latest, 47558064000000)

    def test_failed_reads_after_a_stop_request_are_not_counted(self):
        controller = FakeShellController({"mCurrentFocus": FOCUS_GAME})
        target = AndroidTarget(INFO, controller)
        self.assertTrue(target.foreground())
        request = self.request_stop()
        controller.outputs.clear()  # the framework stopped: every controller operation fails
        for _ in range(3 * AndroidTarget.SHELL_FAILURE_LIMIT):
            self.assertFalse(target.foreground())        # focus not confirmed
            self.assertIs(target.exists(), True)          # unreadable is not "gone"
            self.assertIsNone(target.touch_snapshot())   # no touch state (an in-flight touch stays unconfirmed)
        request.unlink()  # without a stop the same failures are an unreachable device again, counted from zero
        target.exists()
        target.exists()
        with self.assertRaises(device.DeviceUnreachable) as caught:
            target.foreground()
        self.assertIn("没有回应 ADB 命令", str(caught.exception))

    def test_failed_reads_while_the_tasker_stops_are_not_counted(self):
        controller = FakeShellController({})
        target = AndroidTarget(INFO, controller)
        tasker = SimpleNamespace(stopping=True)
        session = SimpleNamespace(context=SimpleNamespace(tasker=tasker))
        with patch("android.session.active_session", return_value=session):
            for _ in range(3 * AndroidTarget.SHELL_FAILURE_LIMIT):
                self.assertFalse(target.foreground())
            tasker.stopping = False
            target.exists()
            target.exists()
            with self.assertRaises(device.DeviceUnreachable):
                target.foreground()

    def test_an_unknown_stop_state_still_reports_the_unreachable_device(self):
        class Tasker:
            @property
            def stopping(self):
                raise RuntimeError("agent channel closed")
        target = AndroidTarget(INFO, FakeShellController({}))
        session = SimpleNamespace(context=SimpleNamespace(tasker=Tasker()))
        with patch("android.session.active_session", return_value=session), \
                patch.object(self.state, "stop_request", return_value=None):  # no data directory to look in
            target.exists()
            target.exists()
            with self.assertRaises(device.DeviceUnreachable):
                target.exists()

    def test_a_stop_never_confirms_a_touch_it_cannot_read(self):
        from android.runtime import AndroidRuntime as Runtime
        self.request_stop()
        target = AndroidTarget(INFO, FakeShellController({}))
        rt = Runtime.__new__(Runtime)
        with patch("android.runtime.wall_time.sleep"):
            self.assertIsNone(rt._device_touch_released(target, 900))  # unreadable: the dispatch halts as before

    QUIET = ("任务暂停", "已停止导航", "ADB", "未完成")

    def run_check(self, *, stop, expire_cache=False, refuse=False, error=None):
        """The real nikki.android.check action (the Android wrapper: session, failure scenes) running the check, whose
        body here is: the game has focus, then the user stops (stop="request": only stop.request so far;
        "post_stop": the request, then the framework's stop, after which every controller operation fails) or the ADB
        server dies (stop=None), and the check goes on to its next capture's focus step (Runtime._device_focus_ready)
        on a stop answer cached from just before; with ``expire_cache`` that answer runs out during the focus reads.
        ``refuse``: the body returns False instead (e.g. the touch guard refused the tap after the request);
        ``error``: it raises this instead. Messages count both as shown and as only written to the log file."""
        from android import check_action
        from android.runtime import AndroidRuntime as Runtime
        from android.session import _SESSIONS, active_session
        clock = SimpleNamespace(now=0.0)

        class Device(FakeShellController):
            def post_shell(inner, command, timeout):
                if expire_cache:
                    clock.now += .1
                return super().post_shell(command, timeout)
        controller = Device({"mCurrentFocus": FOCUS_GAME, "pidof": "4242\n__exit=0\n"})
        controller.info = INFO
        tasker = SimpleNamespace(controller=controller, stopping=False)
        tasker.post_stop = lambda: setattr(tasker, "stopping", True)
        notices = []
        context = SimpleNamespace(tasker=tasker, run_recognition=Mock(), get_node_data=Mock(return_value={}),
                                  run_task=Mock(side_effect=lambda entry, override: notices.append(
                                      override["MaaNikki_Daily_Message"]["focus"]["Node.Action.Starting"])))
        rt = Runtime.__new__(Runtime)
        rt.context, rt.controller, rt.navigation_halted = context, controller, False

        def body(runtime):
            session = active_session()
            session.ensure_adapter().check()  # the game has focus on the device
            session.stopped()                 # the stop answer the next steps reuse
            if stop:
                self.request_stop()
            if stop == "post_stop":
                tasker.post_stop()
            if stop != "request":
                controller.outputs.clear()    # stopped framework, or a dead ADB server
            if refuse:
                return False
            if error is not None:
                raise error
            runtime._device_focus_ready()
            return True
        _SESSIONS.clear()
        saved = []

        def sleep(seconds):
            clock.now += max(seconds, 1e-9)
        argv = SimpleNamespace(task_detail=SimpleNamespace(task_id=41, entry="MaaNikki_Android_Check"),
                               node_name="MaaNikki_Android_Check", custom_action_param=json.dumps({"kind": "android_check"}))
        try:
            with android_run(), \
                    patch("android.registration._print_exc"), \
                    patch("android.runtime.AndroidRuntime", return_value=rt), \
                    patch("android.check.check", side_effect=body), \
                    patch("android.runtime.write_message",
                          side_effect=lambda text, display: (notices.append(text), True)[1]), \
                    patch("android.session.AndroidEvidence.save",
                          side_effect=lambda stage, reason, **kw: saved.append((stage, reason))), \
                    patch("android.session.wall_time.monotonic", side_effect=lambda: clock.now), \
                    patch("android.session.wall_time.sleep", side_effect=sleep):
                result = check_action.AndroidCheckAction().run(context, argv)
        finally:
            _SESSIONS.clear()
        return result, saved, notices

    def assert_quiet_stop(self, result, saved, notices):
        self.assertFalse(result)
        self.assertEqual(saved, [])  # no failure scene
        self.assertFalse([n for n in notices if any(word in n for word in self.QUIET)], notices)

    def test_a_user_stop_ends_the_action_quietly(self):
        self.assert_quiet_stop(*self.run_check(stop="post_stop"))

    def test_a_user_stop_whose_cached_answer_runs_out_during_the_focus_reads_ends_quietly(self):
        self.assert_quiet_stop(*self.run_check(stop="post_stop", expire_cache=True))

    def test_an_action_that_ends_between_the_stop_request_and_the_framework_stop_ends_quietly(self):
        self.assert_quiet_stop(*self.run_check(stop="request", refuse=True))  # the guard refused the tap
        result, saved, notices = self.run_check(stop="request")              # it completed: the result stands
        self.assertIs(result, True)
        self.assertEqual(saved, [])
        self.assertFalse([n for n in notices if any(word in n for word in self.QUIET)], notices)

    def test_an_unconfirmed_touch_raised_after_a_stop_is_saved_and_reported(self):
        result, saved, notices = self.run_check(stop="request", error=device.InputUnconfirmed("触摸没有确认"))
        self.assertFalse(result)
        self.assertEqual([stage for stage, _reason in saved], ["action_exception"])
        self.assertTrue(any("未完成：触摸没有确认" in n for n in notices), notices)

    def test_an_error_after_a_stop_ends_the_action_quietly(self):
        for error in (RuntimeError("截图失败"), UnsupportedInput("这一步暂不支持"), device.DeviceUnreachable("ADB")):
            with self.subTest(error=type(error).__name__):  # caught by the check action, or by the wrapper
                self.assert_quiet_stop(*self.run_check(stop="request", error=error))

    def test_a_failed_action_without_a_stop_still_saves_its_scene(self):
        result, saved, _notices = self.run_check(stop=None, refuse=True)
        self.assertFalse(result)
        self.assertEqual([stage for stage, _reason in saved], ["action_failed"])

    def test_a_dead_adb_server_without_a_stop_is_still_reported(self):
        result, saved, notices = self.run_check(stop=None)
        self.assertFalse(result)
        self.assertEqual([stage for stage, _reason in saved], ["action_exception"])
        self.assertIn("没有回应 ADB 命令", saved[0][1])
        self.assertTrue(any("连续 3 次没有回应 ADB 命令" in n and "adb kill-server" in n for n in notices), notices)

    def test_an_unconfirmed_touch_is_reported_even_after_a_stop(self):
        from android import registration
        self.request_stop()
        with android_run():
            self.assertTrue(registration._android_stopped(RuntimeError("x")))
            self.assertFalse(registration._android_stopped(device.InputUnconfirmed("x")))
            self.state.halted = True  # this process holds an unconfirmed touch
            self.assertFalse(registration._android_stopped(RuntimeError("x")))
            self.assertFalse(registration._android_stopped())

    def test_a_request_published_during_the_tasker_query_counts(self):
        from android.runtime import AndroidRuntime as Runtime
        request = self

        class Tasker:
            @property
            def stopping(self):
                request.request_stop()  # published while the client answers, which still says "not stopping"
                return False
        session = SimpleNamespace(context=SimpleNamespace(tasker=Tasker()))
        with android_run(), patch("android.session.active_session", return_value=session):
            self.assertTrue(device.android_user_stop())
            self.state.stop_request().unlink()
            rt = self.monthly_runtime()
            self.assertIsNone(rt.diagnostic("android_monthly_start", "x"))
            rt._evidence.save.assert_not_called()

    def test_a_stop_published_while_the_failure_scene_is_saved_posts_no_notice(self):
        class Probe:
            def run(self, context, argv):
                raise RuntimeError("截图失败")
        Probe = register_probe("test.android_backend.stop_during_scene_save", Probe)
        session = SimpleNamespace(evidence=SimpleNamespace(saved=0, save=Mock(side_effect=lambda *a, **k: self.request_stop())),
                                  stopped=lambda: False, generation=0, controller=SimpleNamespace(info=INFO))
        context = SimpleNamespace(run_task=Mock(), tasker=SimpleNamespace(stopping=False))
        with android_run(), patch("android.registration.android_session", return_value=nullcontext(session)), \
                patch("android.registration._print_exc"):
            self.assertFalse(Probe().run(context, SimpleNamespace(node_name="n")))
        session.evidence.save.assert_called_once()  # no stop when it was taken
        context.run_task.assert_not_called()         # the stop came before the notice

    def test_a_stop_published_while_a_pause_begins_gives_no_pause_notice(self):
        from android.session import AndroidSession as ForegroundSession, TaskStopped
        with android_run():
            session = ForegroundSession(SimpleNamespace(tasker=SimpleNamespace(stopping=False)))
            session.notify = Mock()
            class Held:
                def release(inner):
                    self.request_stop()  # the stop is published while held inputs are released
            held = Held()
            session.inputs.add(held)
            # The pause reads minimized() too (upstream v0.9.38); AndroidTarget.minimized() is always False.
            adapter = SimpleNamespace(stopped=lambda: False, hung=lambda: False,
                                      target=SimpleNamespace(exists=lambda: True, minimized=lambda: False))
            with patch("android.session.wall_time.sleep", side_effect=AssertionError), self.assertRaises(TaskStopped):
                session._wait_until(adapter, lambda: False, "游戏已离开前台，任务暂停", "继续")
            session.notify.assert_not_called()

    def test_a_stop_published_as_focus_returns_gives_no_resume_notice(self):
        from android.session import AndroidSession as ForegroundSession, TaskStopped
        clock = SimpleNamespace(now=0.0)

        def ready():
            if clock.now >= .2:
                self.request_stop()  # published during the last check before the pause would end
            return True
        with android_run():
            session = ForegroundSession(SimpleNamespace(tasker=SimpleNamespace(stopping=False),
                                                        get_node_data=Mock(return_value={})))
            session.notify = Mock()
            # The pause reads minimized() too (upstream v0.9.38); AndroidTarget.minimized() is always False.
            adapter = SimpleNamespace(stopped=lambda: False, hung=lambda: False,
                                      target=SimpleNamespace(exists=lambda: True, minimized=lambda: False))
            with patch("android.session.wall_time.monotonic", side_effect=lambda: clock.now), \
                    patch("android.session.wall_time.sleep", side_effect=lambda s: setattr(clock, "now", clock.now + .1)), \
                    self.assertRaises(TaskStopped):
                session._wait_until(adapter, ready, "游戏已离开前台，任务暂停", "游戏已回到前台，任务继续。")
            session.notify.assert_called_once_with("游戏已离开前台，任务暂停")

    def test_a_stop_during_a_focus_pause_ends_it_as_stopped(self):
        from android.session import AndroidInput as ForegroundInput
        from android.session import AndroidSession as ForegroundSession, TaskStopped
        with android_run():
            self.request_stop()
            with self.assertRaises(TaskStopped):  # not NavigationError 「已停止导航」
                ForegroundInput.check(SimpleNamespace(stopped=lambda: True))
            self.state.stop_request().unlink()
            session = ForegroundSession(SimpleNamespace(tasker=SimpleNamespace(stopping=False)))
            session.notify = Mock()
            # The pause reads minimized() too (upstream v0.9.38); AndroidTarget.minimized() is always False.
            adapter = SimpleNamespace(stopped=lambda: False, hung=lambda: False,
                                      target=SimpleNamespace(exists=lambda: True, minimized=lambda: False))
            sleeps = []

            def sleep(seconds):
                sleeps.append(seconds)
                if len(sleeps) == 2:
                    self.request_stop()  # the user stops while the run waits for the game to come back
                if len(sleeps) > 50:
                    raise AssertionError("the pause did not end")
            with patch("android.session.wall_time.sleep", side_effect=sleep), self.assertRaises(TaskStopped):
                session._wait_until(adapter, lambda: False, "游戏已离开前台，任务暂停", "继续")
            self.assertEqual(len(sleeps), 2)
            session.notify.assert_called_once_with("游戏已离开前台，任务暂停")  # before the stop: a real pause

    def monthly_runtime(self):
        from android.runtime import AndroidRuntime as Runtime
        rt = Runtime.__new__(Runtime)
        rt.context, rt.navigation_halted, rt._focus_generation = SimpleNamespace(tasker=SimpleNamespace(stopping=False)), False, 0
        rt._evidence, rt.log = Mock(), Mock()
        return rt

class SessionTests(FreshAndroidState):
    """The real task session with an Android target: waits for device focus and sends no key on its own."""

    def test_first_wait_with_the_launcher_in_front_sends_nothing_and_pauses_until_the_game_has_focus(self):
        from android.session import AndroidInput as ForegroundInput
        from android.session import android_session as task_session, _SESSIONS
        state = SimpleNamespace(now=0.0, focus=FOCUS_LAUNCHER)

        class Device(FakeShellController):
            def post_shell(self, command, timeout):
                self.outputs["mCurrentFocus"] = state.focus
                return super().post_shell(command, timeout)
        controller = Device({"pidof": "4242\n__exit=0\n"})
        controller.info = INFO
        controller.post_key_up = Mock()
        controller.post_key_down = Mock()
        controller.post_touch_up = Mock()
        controller.post_click_key = Mock()
        context = SimpleNamespace(tasker=SimpleNamespace(controller=controller, stopping=False), run_task=Mock(),
                                  run_recognition=Mock(), get_node_data=Mock(return_value={}))

        def sleep(seconds):
            state.now += max(seconds, 1e-9)
            if state.now >= 1:
                state.focus = FOCUS_GAME  # the player switches back to the game on the device
        _SESSIONS.clear()
        try:
            with android_run(), task_session(context, 31) as session, \
                    patch("android.session.wall_time.monotonic", side_effect=lambda: state.now), \
                    patch("android.session.wall_time.sleep", side_effect=sleep):
                inputs = ForegroundInput(controller, lambda: context.tasker.stopping)
                session.adapter = inputs
                inputs.check()  # first wait: requires the game in front
                self.assertGreaterEqual(state.now, 1)
                self.assertTrue(inputs.capturable())
        finally:
            _SESSIONS.clear()
        for method in (controller.post_key_up, controller.post_key_down, controller.post_touch_up,
                       controller.post_click_key):
            method.assert_not_called()
        self.assertTrue(all(c.startswith(("dumpsys window", "pidof")) for c in controller.commands))


class NoKeyboardOrMouseTests(FreshAndroidState):
    """No key code, mouse button or relative move reaches the device from an Android run."""

    def runtime(self):
        from android.runtime import AndroidRuntime as Runtime
        rt = Runtime.__new__(Runtime)
        rt.context = SimpleNamespace(run_action=Mock(), tasker=SimpleNamespace(stopping=False))
        rt.check_focus, rt.ensure_frame, rt.invalidate_frame = Mock(), Mock(return_value=True), Mock()
        rt._evidence = SimpleNamespace(observe=Mock(), remember_frame=Mock())
        rt.navigation_halted, rt._focus_generation = False, 0
        rt._active_inputs = Mock(return_value=None)
        return rt

    def test_integer_key_actions_are_refused_before_dispatch(self):
        rt = self.runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            for action, fields in (("ClickKey", {"key": 27}), ("KeyDown", {"key": 87}), ("LongPressKey", {"key": 70})):
                with self.subTest(action=action), self.assertRaises(UnsupportedInput):
                    rt.action(action, **fields, _not_after=LATER)
        rt.context.run_action.assert_not_called()

    def test_only_taps_and_swipes_are_dispatched_in_any_spelling(self):
        rt = self.runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            for action in ("Key", "clickkey", "KeyUp", "TouchDown", "TouchMove", "TouchUp", "Scroll", "InputText",
                           "StartApp", "click", "swipe"):
                with self.subTest(action=action), self.assertRaises(UnsupportedInput):
                    rt.action(action, key=27, target=[11, 21, 4, 4], contact=1, _not_after=LATER)
        rt.context.run_action.assert_not_called()

    def tap_runtime(self, *, focused=True, success=True):
        import numpy as np
        rt = self.runtime()
        rt.context.run_action_direct = Mock(return_value=SimpleNamespace(success=success))
        rt.context.tasker.post_stop = Mock()
        self.frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(self.frame, 0, SETTLED)  # the decision's frame, captured at focus generation 0
        rt.pause = Mock(return_value=True)
        rt._device_target = SimpleNamespace(foreground=Mock(return_value=focused), exists=Mock(return_value=True),
                                            serial=INFO["adb_serial"],
                                            touch_snapshot=Mock(side_effect=advancing_snapshots()))
        return rt

    def fresh(self):
        """A new decision frame captured now (one input per deciding frame: the next input needs one)."""
        import numpy as np
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(frame, 0, SETTLED)
        self.frames = getattr(self, "frames", []) + [frame]  # kept alive: marks are weak
        return frame

    def test_a_tap_is_dispatched_with_device_focus_confirmed_right_before(self):
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
        rt.context.run_action.assert_not_called()  # no pipeline node: nothing inherited
        action, param = rt.context.run_action_direct.call_args.args[:2]
        self.assertEqual(action, "Click")
        self.assertEqual((param.target, param.target_offset, param.contact), ([119, 209], (0, 0, 0, 0), 0))
        rt._device_target.foreground.assert_called()

    def test_a_swipe_is_sent_fully_specified(self):
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Swipe", begin=[100, 100], end=[300, 100], duration=300, source_frame=self.frame, _not_after=LATER))
        action, param = rt.context.run_action_direct.call_args.args[:2]
        self.assertEqual(action, "Swipe")
        self.assertEqual((param.begin, param.end, param.duration, param.only_hover, param.contact,
                          param.begin_offset, param.end_offset),
                         ([100, 100], [[300, 100]], [300], False, 0, (0, 0, 0, 0), [(0, 0, 0, 0)]))

    def test_swipe_rectangles_use_a_pixel_inside_them(self):
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Swipe", begin=[1270, 10, 10, 10], end=[1279, 719, 1, 1], duration=300,
                                      source_frame=self.frame, _not_after=LATER))
        param = rt.context.run_action_direct.call_args.args[1]
        self.assertEqual((param.begin, param.end), ([1274, 14], [[1279, 719]]))

    def test_each_touch_is_on_disk_before_it_is_sent_and_cleared_once_confirmed(self):
        rt = self.tap_runtime()
        marker = self.state.marker()
        seen = []
        rt.context.run_action_direct.side_effect = lambda *a: (seen.append(marker.is_file()),
                                                               SimpleNamespace(success=True))[1]
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.fresh(), _not_after=LATER))
        self.assertEqual(seen, [True, True])
        self.assertFalse(marker.exists())
        self.assertEqual(marker.parent, self.data_root / "config" / "android-input")  # not under the clearable cache

    def test_every_sent_touch_is_logged_with_its_outcome(self):
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
            self.assertTrue(rt.action("Swipe", begin=[100, 100], end=[300, 100], duration=300,
                                      source_frame=self.fresh(), _not_after=LATER))
        log = self.data_root / "logs" / "android-input.jsonl"
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(e["action"], e["outcome"]) for e in entries],
                         [("Click", "sending"), ("Click", "confirmed"), ("Swipe", "sending"), ("Swipe", "confirmed")])
        self.assertEqual(entries[0]["target"], [119, 209])  # the pixel actually tapped, logged before it was sent
        self.assertEqual((entries[3]["begin"], entries[3]["end"], entries[3]["duration"]), ([100, 100], [300, 100], 300))
        rt.context.run_action_direct.return_value = SimpleNamespace(success=False)
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(device.InputUnconfirmed):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.fresh(), _not_after=LATER)
        self.assertEqual(json.loads(log.read_text(encoding="utf-8").splitlines()[-1])["outcome"], "unconfirmed")

    def test_stop_or_focus_loss_during_the_intent_write_sends_nothing(self):
        for change in ("stopping", "focus"):
            with self.subTest(change=change):
                rt = self.tap_runtime()
                original = self.state.record_touch

                def record(action, fields, outcome, rt=rt, change=change, original=original):
                    if outcome == "sending":
                        if change == "stopping":
                            rt.context.tasker.stopping = True
                        else:
                            rt._device_target.foreground.return_value = False
                    return original(action, fields, outcome)
                with patch.object(self.state, "record_touch", side_effect=record), android_run(), \
                        patch("android.runtime.active_session", return_value=None):
                    try:
                        self.assertFalse(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
                    except Exception as error:  # focus loss raises ForegroundChanged
                        self.assertEqual(type(error).__name__, "ForegroundChanged")
                rt.context.run_action_direct.assert_not_called()
                self.assertFalse(self.state.marker().exists())
                log = (self.data_root / "logs" / "android-input.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(json.loads(log[-1])["outcome"], "cancelled")

    def test_a_stop_request_seen_with_the_touch_reserved_sends_nothing_and_frees_the_marker(self):
        # The request is there before the touch (a stopper already waiting), or appears while the touch is reserved
        # (during the intent write): either way the agent sees it with its marker on disk and sends nothing.
        for when in ("before", "reserved"):
            with self.subTest(when=when), \
                    patch.object(device, "_DEVICE_INPUT", self.fresh_state(self.data_root / when)) as state:
                self.state = state
                rt = self.tap_runtime()
                request = state.stop_request()
                request.parent.mkdir(parents=True, exist_ok=True)
                seen = []
                original = state.record_touch

                def record(action, fields, outcome, state=state, when=when, original=original):
                    if outcome == "sending":
                        seen.append(state.marker().is_file())
                        if when == "reserved":
                            state.stop_request().write_text("stop")
                    return original(action, fields, outcome)
                if when == "before":
                    request.write_text("stop")
                with patch.object(state, "record_touch", side_effect=record), android_run(), \
                        patch("android.runtime.active_session", return_value=None):
                    self.assertFalse(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
                rt.context.run_action_direct.assert_not_called()
                self.assertEqual(seen, [True])  # the check came with the reservation on disk
                self.assertFalse(state.marker().exists())
                self.assertFalse(state.halted)  # a requested stop is no unconfirmed touch
                log = (state.root / "logs" / "android-input.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(json.loads(log[-1])["outcome"], "cancelled")
                state._owner.close()

    def test_the_stop_request_lives_next_to_the_marker_and_unknown_means_requested(self):
        self.assertEqual(self.state.stop_request(), self.data_root / "config" / "android-input" / "stop.request")
        self.assertFalse(self.state.stop_requested())
        self.state.stop_request().parent.mkdir(parents=True)
        self.state.stop_request().write_text("x")
        self.assertTrue(self.state.stop_requested())
        self.assertTrue(device.DeviceInputState(None).stop_requested())  # no data root: nothing is sent anyway
        with patch("android.device.os.stat", side_effect=PermissionError):
            self.assertTrue(self.fresh_state(self.data_root / "other").stop_requested())

    def test_each_reservation_is_unique_and_written_whole(self):
        markers = []
        rt = self.tap_runtime()
        rt.context.run_action_direct.side_effect = lambda *a: (markers.append(self.state.marker().read_bytes()),
                                                               SimpleNamespace(success=True))[1]
        real_write = os.write
        # A device that writes one byte at a time: the loop still puts the whole payload down.
        with patch("android.device.os.write", side_effect=lambda fd, data: real_write(fd, data[:1])), android_run(), \
                patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.fresh(), _not_after=LATER))
        first, second = (json.loads(raw) for raw in markers)
        self.assertNotEqual(first["nonce"], second["nonce"])  # never byte-identical
        with patch("android.device.os.write", return_value=0), android_run(), \
                patch("android.runtime.active_session", return_value=None), self.assertRaises(UnsupportedInput):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.fresh(), _not_after=LATER)  # a write that makes no progress
        self.assertEqual(rt.context.run_action_direct.call_count, 2)
        self.assertFalse(self.state.marker().exists())

    def test_a_touch_whose_intent_cannot_be_logged_is_not_sent(self):
        (self.data_root / "logs").write_text("")  # a file where the log directory goes
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(UnsupportedInput):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.halted)
        self.assertFalse(self.state.marker().exists())  # the reservation was released: nothing was sent

    def test_an_unconfirmed_touch_halts_the_next_agent_process_under_any_serial(self):
        rt = self.tap_runtime(success=False)
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(device.InputUnconfirmed):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        self.assertTrue(self.state.marker().is_file())
        self.state._owner.close()  # this process exits
        for serial in ("127.0.0.1:5555", "emulator-5554"):  # one BlueStacks instance under two serials
            with self.subTest(serial=serial), patch.object(device, "_DEVICE_INPUT", self.fresh_state()) as state:
                self.state = state
                nxt = self.tap_runtime()
                nxt._device_target.serial = serial
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    with self.assertRaises(device.InputUnconfirmed):
                        nxt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                    self.assertTrue(state.halted)
                    self.assertTrue(nxt.stopped)
                nxt.context.run_action_direct.assert_not_called()
                nxt.context.tasker.post_stop.assert_called_once()
                self.assertTrue(state.marker().is_file())  # still there for the next one
                state._owner.close()

    def test_a_touch_counts_as_confirmed_only_once_the_device_shows_its_own_lift(self):
        # The framework reports the lift done once written to MaaTouch; the device's own state decides.
        before = TouchSnapshot("none", 500, 400, DEVICE["boot_id"])
        held, idle = TouchSnapshot("injected", 600, 400), TouchSnapshot("none", 500, 400)
        for index, (readings, outcome) in enumerate((
                ([held] * 6, "unconfirmed: device reports injected"),
                ([None] * 6, "unconfirmed: device reports nothing readable"),
                ([TouchSnapshot("other", 600, 400)] * 6, "unconfirmed: device reports other"),
                # an idle dispatcher whose last lift is older than the baseline: this touch's DOWN may still come
                ([idle] * 6, "unconfirmed: device reports no new lift"),
                ([idle, held, TouchSnapshot("none", 700, 700)], "confirmed"))):
            with self.subTest(outcome=outcome, index=index), \
                    patch.object(device, "_DEVICE_INPUT", self.fresh_state(self.data_root / str(index))) as state, \
                    patch("android.runtime.wall_time.sleep"):
                self.state = state
                rt = self.tap_runtime()
                state.mark(self.frame, 0, before)
                rt._device_target.touch_snapshot.side_effect = list(readings)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    if outcome == "confirmed":
                        self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
                    else:
                        with self.assertRaises(device.InputUnconfirmed):
                            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                self.assertEqual(rt._device_target.touch_snapshot.call_count, len(readings))
                self.assertEqual(state.marker().exists(), outcome != "confirmed")
                self.assertEqual(state.halted, outcome != "confirmed")
                log = state.root / "logs" / "android-input.jsonl"
                self.assertEqual(json.loads(log.read_text(encoding="utf-8").splitlines()[-1])["outcome"], outcome)
                marker = state.marker()
                if marker.exists():  # the reservation names the device it was made for
                    self.assertEqual(json.loads(marker.read_text())["device"], DEVICE)
                state._owner.close()

    def test_nothing_is_sent_on_a_frame_captured_while_a_contact_was_held_or_unreadable(self):
        for index, before in enumerate((TouchSnapshot("injected", 500, 400), TouchSnapshot("other", 500, 400), None)):
            with self.subTest(before=getattr(before, "state", None)), \
                    patch.object(device, "_DEVICE_INPUT", self.fresh_state(self.data_root / str(index))) as state:
                self.state = state
                rt = self.tap_runtime()
                state.mark(self.frame, 0, before)
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(device.InputUnconfirmed):
                    rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                rt.context.run_action_direct.assert_not_called()
                self.assertTrue(state.halted)
                self.assertFalse(state.marker().exists())  # nothing was sent: the reservation is released
                log = (state.root / "logs" / "android-input.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(json.loads(log[-1])["outcome"], "cancelled")
                state._owner.close()

    def test_a_stop_requested_while_a_touch_on_an_unreadable_frame_is_reserved_cancels_it_without_halting(self):
        # The frame's touch reading was unreadable (that alone would halt input), but the user's stop arrives during
        # the intent write: the unsent touch is a stop, not an unconfirmed touch.
        rt = self.tap_runtime()
        self.state.mark(self.frame, 0, None)
        original = self.state.record_touch

        def record(action, fields, outcome):
            if outcome == "sending":
                self.state.stop_request().parent.mkdir(parents=True, exist_ok=True)
                self.state.stop_request().write_text("stop")
            return original(action, fields, outcome)
        with patch.object(self.state, "record_touch", side_effect=record), android_run(), \
                patch("android.runtime.active_session", return_value=None):
            self.assertFalse(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.halted)
        self.assertFalse(self.state.marker().exists())
        log = (self.data_root / "logs" / "android-input.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(log[-1])["outcome"], "cancelled")

    def test_a_contact_seen_held_on_the_source_frame_is_reported_even_with_a_stop(self):
        cases = [(before, how) for before in (TouchSnapshot("injected", 500, 400), TouchSnapshot("other", 500, 400),
                                              TouchSnapshot("injected", None, None))  # queue unreadable, contact held
                 for how in ("request", "post_stop")]
        for index, (before, how) in enumerate(cases):
            with self.subTest(before=before.state, latest=before.latest, how=how), \
                    patch.object(device, "_DEVICE_INPUT", self.fresh_state(self.data_root / f"held{index}")) as state:
                self.state = state
                rt = self.tap_runtime()
                state.mark(self.frame, 0, before)
                original = state.record_touch

                def record(action, fields, outcome, state=state, original=original, how=how, rt=rt):
                    if outcome == "sending":  # the stop arrives during the intent write
                        if how == "request":
                            state.stop_request().parent.mkdir(parents=True, exist_ok=True)
                            state.stop_request().write_text("stop")
                        else:
                            rt.context.tasker.stopping = True
                    return original(action, fields, outcome)
                with patch.object(state, "record_touch", side_effect=record), android_run(), \
                        patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(device.InputUnconfirmed):
                    rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                rt.context.run_action_direct.assert_not_called()
                self.assertTrue(state.halted)
                self.assertFalse(state.marker().exists())  # nothing was sent: the reservation is released
                state._owner.close()

    def test_a_stop_published_during_the_intent_write_frees_the_reservation_before_any_device_query(self):
        rt = self.tap_runtime()
        original = self.state.record_touch
        markers = []

        def record(action, fields, outcome):
            if outcome == "sending":
                self.state.stop_request().parent.mkdir(parents=True, exist_ok=True)
                self.state.stop_request().write_text("stop")
            return original(action, fields, outcome)
        rt._device_target.foreground.side_effect = lambda: (markers.append(self.state.marker().exists()), True)[1]
        with patch.object(self.state, "record_touch", side_effect=record), android_run(), \
                patch("android.runtime.active_session", return_value=None):
            self.assertFalse(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
        self.assertEqual(markers, [])  # no focus query ran with the touch reserved
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)

    def test_a_sent_touch_whose_lift_is_unreadable_halts_and_keeps_the_marker_even_after_a_stop(self):
        rt = self.tap_runtime()

        def send(*args):
            self.state.stop_request().parent.mkdir(parents=True, exist_ok=True)
            self.state.stop_request().write_text("stop")  # the stop arrives while the gesture is in flight
            return SimpleNamespace(success=True)
        rt.context.run_action_direct.side_effect = send
        rt._device_target.touch_snapshot = Mock(return_value=None)  # the lift cannot be read
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.wall_time.sleep"), self.assertRaises(device.InputUnconfirmed):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        self.assertTrue(self.state.halted)
        self.assertTrue(self.state.marker().exists())

    def test_no_device_reading_comes_between_the_decision_and_the_send_but_the_focus_check(self):
        rt = self.tap_runtime()
        order = []
        snapshots = advancing_snapshots()
        rt._device_target.touch_snapshot.side_effect = lambda: (order.append("touch"), next(snapshots))[1]
        rt._device_target.foreground.side_effect = lambda: (order.append("focus"), True)[1]
        rt.context.run_action_direct.side_effect = lambda *a: (order.append("send"), SimpleNamespace(success=True))[1]
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
        self.assertNotIn("touch", order[:order.index("send")])
        self.assertEqual(order[order.index("send") - 1], "focus")
        self.assertEqual(order[order.index("send") + 1], "touch")  # the lift is read after the send

    def test_a_touch_whose_lift_check_raises_halts_and_keeps_the_marker(self):
        with patch.object(device, "_DEVICE_INPUT", self.fresh_state(self.data_root / "raised")) as state, \
                android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(device.InputUnconfirmed) as caught:
            self.state = state
            rt = self.tap_runtime()
            rt._device_target.touch_snapshot.side_effect = device.DeviceUnreachable("gone")
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        self.assertIsInstance(caught.exception.__cause__, device.DeviceUnreachable)
        self.assertTrue(state.halted)
        self.assertTrue(state.marker().exists())

    def test_a_sent_touch_that_raises_an_ordinary_error_after_a_stop_is_still_unconfirmed(self):
        for where in ("dispatch", "lift"):
            with self.subTest(where=where), \
                    patch.object(device, "_DEVICE_INPUT", self.fresh_state(self.data_root / where)) as state:
                self.state = state
                rt = self.tap_runtime()

                def stop_then_fail(*args, state=state):
                    state.stop_request().parent.mkdir(parents=True, exist_ok=True)
                    state.stop_request().write_text("stop")
                    raise RuntimeError("cut off")
                if where == "dispatch":
                    rt.context.run_action_direct.side_effect = stop_then_fail
                else:
                    rt._device_target.touch_snapshot = Mock(side_effect=stop_then_fail)
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(device.InputUnconfirmed) as caught:  # no RuntimeError a handler could swallow
                    rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                self.assertIsInstance(caught.exception.__cause__, RuntimeError)
                self.assertTrue(state.halted)
                self.assertTrue(state.marker().exists())
                state._owner.close()

    def test_a_left_marker_halts_the_agent_even_on_a_settled_device(self):
        # The agent never clears a marker itself (only the runner, before it connects, or MaaNikki's start).
        self.state.marker().parent.mkdir(parents=True)
        self.state.marker().write_text(json.dumps({"pid": 1, "since": "x", "device": DEVICE}))
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(device.InputUnconfirmed):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        rt.context.run_action_direct.assert_not_called()
        self.assertTrue(self.state.halted)
        self.assertTrue(self.state.marker().exists())

    @unittest.skipUnless(HAS_FLOCK, "flock is macOS/POSIX only; Android hosts are macOS for now")
    def test_only_one_agent_process_uses_android_input(self):
        import subprocess
        import textwrap
        lock = self.data_root / "config" / "android-input" / "owner.lock"
        lock.parent.mkdir(parents=True)
        holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
            import fcntl, sys
            handle = open({str(lock)!r}, "a+b")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            print("held", flush=True)
            sys.stdin.read()
        """)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.stdin.close)
        self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            with self.assertRaises(UnsupportedInput):
                rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
            with self.assertRaises(UnsupportedInput):
                self.state.claim()  # capture claims the same way
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)

    def test_a_touch_that_cannot_be_recorded_is_not_sent(self):
        import stat
        blocker = self.data_root / "blocker"
        blocker.write_text("")
        locked = self.data_root / "locked"
        for case in ("no data root", "data root is a file", "directory not writable", "write fails"):
            if case == "directory not writable" and os.name == "nt":
                continue  # a read-only attribute does not stop file creation in a Windows directory
            with self.subTest(case=case):
                root = {"no data root": None, "data root is a file": blocker}.get(case, self.data_root)
                if case == "directory not writable":
                    root = locked
                state = self.fresh_state(root)
                if case == "directory not writable":
                    state.claim()
                    state.directory().chmod(stat.S_IRUSR | stat.S_IXUSR)
                    self.addCleanup(state.directory().chmod, stat.S_IRWXU)
                with patch.object(device, "_DEVICE_INPUT", state):
                    self.state = state
                    rt = self.tap_runtime()
                    write = patch("android.device.os.write", side_effect=OSError(28, "No space left on device")) \
                        if case == "write fails" else nullcontext()
                    with android_run(), patch("android.runtime.active_session", return_value=None), write, \
                            self.assertRaises(UnsupportedInput):
                        rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                    rt.context.run_action_direct.assert_not_called()
                    self.assertFalse(state.halted)
                    if case == "write fails":
                        self.assertFalse(state.marker().exists())  # the partial reservation was removed
                        with android_run(), patch("android.runtime.active_session", return_value=None):
                            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
                if state._owner is not None:
                    state._owner.close()

    def test_owner_lock_failures_are_refusals(self):
        def contended(fd, flags):
            raise BlockingIOError(35, "Resource temporarily unavailable")
        lock = self.data_root / "elsewhere" / "owner.lock"
        cases = (("no fcntl", None, nullcontext()),
                 ("held elsewhere", fake_fcntl(contended), nullcontext()),
                 ("open fails", fake_fcntl(Mock()), patch("builtins.open", side_effect=BlockingIOError(35, "busy"))),
                 ("flock fails", fake_fcntl(Mock(side_effect=OSError(5, "I/O error"))), nullcontext()))
        for case, module, opening in cases:
            with self.subTest(case=case), patch.dict(sys.modules, {"fcntl": module}), opening, \
                    self.assertRaises(UnsupportedInput):
                REAL_TAKE_OWNER_LOCK(lock)

    def test_a_process_that_does_not_own_android_input_reads_no_focus(self):
        controller = FakeShellController({"mCurrentFocus": FOCUS_LAUNCHER})
        target = AndroidTarget(INFO, controller)
        with patch.object(device, "take_owner_lock", side_effect=UnsupportedInput("owned elsewhere")), \
                patch.object(device, "_DEVICE_INPUT", self.fresh_state()) as state:
            with self.assertRaises(UnsupportedInput):
                target.foreground()
            details = target.focus_details()
            self.assertIsNone(details["focused_package"])
            self.assertEqual(state.epoch, 0)  # no reading, so no loss recorded where the owner cannot see it
        self.assertFalse(any("mCurrentFocus" in command for command in controller.commands))

    def test_stop_pressed_during_the_final_focus_query_sends_nothing(self):
        rt = self.tap_runtime()

        def focus_while_stop_is_pressed():
            rt.context.tasker.stopping = True
            return True
        rt._device_target.foreground = focus_while_stop_is_pressed
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertFalse(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.marker().exists())
        session = Mock()
        session.stopped.side_effect = lambda fresh=False: fresh  # the cached answer is stale
        with android_run(), patch("android.runtime.active_session", return_value=session):
            self.assertTrue(self.tap_runtime()._stopped_now())
        session.stopped.assert_called_with(fresh=True)

    def test_the_last_checks_follow_the_reservation(self):
        from android.session import ForegroundChanged
        for change in ("focus", "stopping", "halted"):
            with self.subTest(change=change):
                rt = self.tap_runtime()
                original = self.state.begin_touch

                def begin_touch_while_something_changes(*args, change=change, rt=rt, original=original):
                    original(*args)
                    if change == "focus":
                        rt._device_target.foreground.return_value = False
                    elif change == "stopping":
                        rt.context.tasker.stopping = True
                    else:
                        self.state.halted = True
                with patch.object(self.state, "begin_touch", begin_touch_while_something_changes), \
                        android_run(), patch("android.runtime.active_session", return_value=None):
                    if change == "focus":
                        with self.assertRaises(ForegroundChanged):
                            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                    else:
                        self.assertFalse(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
                rt.context.run_action_direct.assert_not_called()
                self.assertFalse(self.state.marker().exists())  # nothing was sent: the reservation is released
                self.state.halted = False

    def test_without_a_chosen_data_root_android_input_is_refused(self):
        env = {k: v for k, v in os.environ.items() if k not in ("MAANIKKI_DATA_DIR", "MAANIKKI_CONFIG_DIR")}
        with patch.object(device, "_DEVICE_INPUT", None), patch.dict(os.environ, env, clear=True):
            state = device.device_input()
            self.assertIsNone(state.root)
            with self.assertRaises(UnsupportedInput):
                state.claim()
        with patch.object(device, "_DEVICE_INPUT", None), \
                patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(self.data_root)}):
            self.assertEqual(device.device_input().root, self.data_root)
        # A configuration directory alone (upstream's data_dir would take its parent) is no chosen data root, and
        # neither is a blank value: never the install directory.
        for env_extra in ({"MAANIKKI_CONFIG_DIR": str(self.data_root / "config")}, {"MAANIKKI_DATA_DIR": "  "}):
            with self.subTest(env=env_extra), patch.object(device, "_DEVICE_INPUT", None), \
                    patch.dict(os.environ, {**env, **env_extra}, clear=True):
                self.assertIsNone(device.device_input().root)

    def test_edge_rectangles_tap_a_pixel_inside_them(self):
        from android import touch_point
        self.assertEqual(touch_point([1279, 719, 1, 1]), [1279, 719])
        self.assertEqual(touch_point([1200, 200, 80, 20]), [1239, 209])
        self.assertEqual(touch_point([5, 6]), [5, 6])
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Click", target=[1279, 719, 1, 1], source_frame=self.frame, _not_after=LATER))
        self.assertEqual(rt.context.run_action_direct.call_args.args[1].target, [1279, 719])

    def test_focus_is_read_inside_the_dispatch_lock(self):
        from android.session import ForegroundChanged
        rt = self.tap_runtime()
        readings = []

        def foreground():
            readings.append(self.state.lock._is_owned())  # RLock: owned by this thread while reading
            return False
        rt._device_target.foreground = foreground
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(ForegroundChanged):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        self.assertEqual(readings, [True])
        rt.context.run_action_direct.assert_not_called()

    def test_a_taps_waits_all_read_and_its_last_focus_read_is_fresh(self):
        # Focus may leave and come back while the confirming frame is recognised and the tap is reserved (Codex
        # p7-confirm r1-r3): none of AndroidRuntime.action's or _dispatch_touch's waits reuses an earlier one, and
        # the device focus read under the input lock is always taken.
        rt = self.tap_runtime()
        readings = []
        rt._device_target.foreground = lambda: (readings.append(self.state.lock._is_owned()), True)[1]
        gate = SimpleNamespace(check=Mock(), foreground=rt._device_target.foreground)
        rt._active_inputs = Mock(return_value=gate)
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER))
        self.assertEqual(rt.check_focus.call_args_list, [call(), call()])  # action's first, the dispatch's
        self.assertEqual(gate.check.call_args_list, [call(), call()])
        self.assertEqual(readings, [True])
        rt.context.run_action_direct.assert_called_once()

    def test_a_last_focus_read_that_cannot_name_the_games_process_sends_nothing(self):
        # The game in front but its process unreadable (a pid without its stat line, e.g. a restart under way):
        # nothing is sent and the caller decides again (Codex p7-confirm r1, finding 2). A readable one is sent.
        from android.session import ForegroundChanged
        from android.target import AndroidTarget
        stat = "4242 (com.papegames.infinitynikki) S " + " ".join(str(n) for n in range(1, 19)) + " 777 4096 512"
        for output, sends in ((FOCUS_GAME + "__pidof=0:4242\n", False),
                              (FOCUS_GAME + "__pidof=1:\n", False),
                              (FOCUS_GAME + f"__pidof=0:4242\n__stat=4242:{stat}\n", True)):
            with self.subTest(output=output):
                rt = self.tap_runtime()
                target = AndroidTarget(INFO, FakeShellController({"mCurrentFocus": output}))
                target.touch_snapshot = rt._device_target.touch_snapshot
                rt._device_target = target
                if sends:  # the frame's marks name the instance this reading gives
                    target.foreground()
                    self.state.mark(self.frame, 0, SETTLED)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    if sends:
                        self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame,
                                                  _not_after=LATER))
                    else:
                        with self.assertRaises(ForegroundChanged):
                            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
                self.assertEqual(rt.context.run_action_direct.called, sends)

    def test_a_tap_needs_its_source_frame(self):
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(UnsupportedInput):
            rt.action("Click", target=[100, 200, 40, 20], _not_after=LATER)
        rt.context.run_action_direct.assert_not_called()

    def test_a_fresh_capture_does_not_authorise_a_target_from_an_older_frame(self):
        import numpy as np
        from android.session import ForegroundChanged
        rt = self.tap_runtime()
        old = self.frame
        self.state.observed_loss()                 # seen by any Runtime
        new = np.ones((720, 1280, 3), np.uint8)
        self.state.mark(new, 0, SETTLED)                     # captured after focus came back
        with android_run(), patch("android.runtime.active_session", return_value=None):
            with self.assertRaises(ForegroundChanged):
                rt.action("Click", target=[100, 200, 40, 20], source_frame=old, _not_after=LATER)
            self.assertTrue(rt.action("Click", target=[100, 200, 40, 20], source_frame=new, _not_after=LATER))
        self.assertEqual(rt.context.run_action_direct.call_count, 1)

    def test_a_focus_loss_seen_by_another_runtime_makes_frames_stale(self):
        from android.session import ForegroundChanged
        rt = self.tap_runtime()
        other = self.tap_runtime()
        other._device_target.foreground = Mock(return_value=False)
        frame = self.frame
        self.state.mark(frame, 0, SETTLED)
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertFalse(other._device_focus_now())
            with self.assertRaises(ForegroundChanged):
                rt.action("Click", target=[100, 200, 40, 20], source_frame=frame, _not_after=LATER)

    def test_a_focus_loss_observed_after_the_capture_cancels_a_tap_without_a_token(self):
        from android.session import ForegroundChanged
        rt = self.tap_runtime()
        readings = iter([False, True, True])  # lost, then back: the frame from before is stale
        rt._device_target.foreground = Mock(side_effect=lambda: next(readings))
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.wall_time.sleep"):
            self.assertFalse(rt._device_focus_ready())
            with self.assertRaises(ForegroundChanged):
                rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        rt.context.run_action_direct.assert_not_called()

    def test_a_tap_without_device_focus_or_on_an_old_frame_is_cancelled(self):
        from android.session import ForegroundChanged
        rt = self.tap_runtime(focused=False)
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(ForegroundChanged):
            rt.action("Click", target=[100, 200, 40, 20], source_frame=self.frame, _not_after=LATER)
        rt = self.tap_runtime()
        rt._focus_generation = 8  # the decision was made on generation 7
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(ForegroundChanged):
            rt.action("Click", target=[100, 200, 40, 20], focus_generation=7, source_frame=self.frame, _not_after=LATER)
        rt.context.run_action_direct.assert_not_called()

    def test_an_unconfirmed_tap_halts_every_runtime_and_the_queue(self):
        for failure in ("rejected", "raised"):
            with self.subTest(failure=failure), \
                    patch.object(device, "_DEVICE_INPUT", self.fresh_state(self.data_root / failure)) as state:
                self.state = state
                rt = self.tap_runtime(success=False)
                if failure == "raised":
                    rt.context.run_action_direct.side_effect = RuntimeError("result unreadable")
                other = self.tap_runtime()
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    with self.assertRaises((device.InputUnconfirmed, RuntimeError)):
                        rt.action("Swipe", begin=[100, 100], end=[300, 100], duration=300, source_frame=self.frame, _not_after=LATER)
                    self.assertTrue(state.halted)
                    self.assertTrue(rt.stopped)
                    self.assertTrue(other.stopped)  # another Runtime in the same process
                    self.assertFalse(other.action("Click", target=[10, 10, 4, 4], source_frame=self.frame, _not_after=LATER))
                rt.context.tasker.post_stop.assert_called_once()  # later tasks of the batch do not start
                other.context.run_action_direct.assert_not_called()
        session = SimpleNamespace(input_unconfirmed=False)
        rt = self.tap_runtime(success=False)
        with android_run(), patch("android.runtime.active_session", return_value=session):
            rt._halt_unconfirmed()
        self.assertTrue(session.input_unconfirmed)  # with a session, the whole run stops through it

    def test_only_plain_targets_inside_the_frame(self):
        rt = self.tap_runtime()
        with android_run(), patch("android.runtime.active_session", return_value=None):
            for action, fields in (("Click", {"target": [50, 50, 4, 4], "target_offset": [200, 100, 0, 0]}),
                                   ("Swipe", {"begin": [1, 1], "end": [5, 5], "only_hover": True}),
                                   ("Click", {"target": [50, 50], "contact": 1}),
                                   ("Click", {"target": [1270, 700, 40, 40]}),
                                   ("Click", {"target": [1280, 10]}),
                                   ("Click", {"target": [20, 720]}),
                                   ("Click", {"target": [5, 5, 0, 10]}),

                                   ("Click", {"target": [-1, 5]}),
                                   ("Click", {}),
                                   ("Swipe", {"begin": [1, 1], "end": [5, 5], "duration": -1})):
                with self.subTest(action=action, fields=fields), self.assertRaises(UnsupportedInput):
                    rt.action(action, source_frame=self.frame, **fields, _not_after=LATER)
        rt.context.run_action_direct.assert_not_called()

    def test_child_tasks_do_not_run(self):
        rt = self.runtime()
        rt.context.clone = Mock()
        with android_run():
            for override in (None, {}, {"X": {"next": []}}, {"X": {"action": "ClickKey", "key": 87}}):
                with self.subTest(override=override), self.assertRaises(UnsupportedInput):
                    rt.run("X", override)
        rt.context.clone.assert_not_called()

class SessionWaitReuseTests(FreshAndroidState):
    """AndroidSession.wait's ``reuse``: an exact repeat of a wait that confirmed focus takes no new readings while no
    input was sent, no capture taken and no loss, restart, pause or resume seen; anything else reads again."""

    def setUp(self):
        super().setUp()
        from android.session import AndroidSession, AndroidInput, _SESSIONS
        _SESSIONS.clear()
        self.addCleanup(_SESSIONS.clear)
        self.controller = FakeShellController({"mCurrentFocus": FOCUS_GAME, "pidof": "4242\n__exit=0\n"})
        self.controller.info = INFO
        self.stopping = False
        context = SimpleNamespace(tasker=SimpleNamespace(controller=self.controller, stopping=False))
        self.session = AndroidSession(context)
        self.session.stopped = lambda: self.stopping
        self.inputs = AndroidInput(self.controller, lambda: self.stopping)
        self.session.adapter = self.inputs

    def reads(self, action):
        before = len(self.controller.commands)
        with android_run():
            action()
        return self.controller.commands[before:]

    def test_a_repeat_right_after_a_confirmed_wait_reads_nothing(self):
        first = self.reads(lambda: self.session.wait(self.inputs))
        self.assertEqual(sum(c.startswith("dumpsys window") for c in first), 2)  # two positive readings, as before
        self.assertEqual(self.reads(lambda: self.session.wait(self.inputs, reuse=True)), [])
        self.assertEqual(self.reads(lambda: self.session.wait(self.inputs, reuse=True)), [])

    def test_a_wait_without_reuse_always_reads(self):
        self.reads(lambda: self.session.wait(self.inputs))
        self.assertTrue(self.reads(lambda: self.session.wait(self.inputs)))
        self.assertTrue(self.reads(lambda: self.session.wait(self.inputs)))

    def test_no_reuse_before_any_confirmed_wait(self):
        self.assertTrue(self.reads(lambda: self.session.wait(self.inputs, reuse=True)))

    def test_an_input_a_capture_a_loss_a_pause_or_a_halt_since_means_reading_again(self):
        changes = {"input": lambda: self.state.sent_input(), "capture": lambda: self.state.completed_capture(),
                   "loss": lambda: self.state.observed_loss(), "pause": lambda: self.session.bump_generation(),
                   "resume": lambda: self.session.bump_generation(paused=False)}
        for name, change in changes.items():
            with self.subTest(name):
                self.reads(lambda: self.session.wait(self.inputs))
                change()
                self.assertTrue(any(c.startswith("dumpsys window") for c in
                                    self.reads(lambda: self.session.wait(self.inputs, reuse=True))))
        self.reads(lambda: self.session.wait(self.inputs))
        self.state.halted = True
        self.assertTrue(self.reads(lambda: self.session.wait(self.inputs, reuse=True)))

    def test_a_change_during_the_readings_is_not_cached(self):
        # A capture completed by another callback between any two readings of the confirming turn (after the pidof
        # reads, between the focus reads) must not count as preceding them.
        for at in ("exists", "foreground"):
            with self.subTest(at=at):
                originals = self.inputs.target.exists, self.inputs.foreground
                calls = []

                def hooked(original, name):
                    def call_(*args):
                        result = original(*args)
                        calls.append(name)
                        if name == at and calls.count(name) == (2 if at == "exists" else 1):
                            self.state.completed_capture()
                        return result
                    return call_
                self.inputs.target.exists = hooked(originals[0], "exists")
                self.inputs.foreground = hooked(originals[1], "foreground")
                self.reads(lambda: self.session.wait(self.inputs))
                self.inputs.target.exists, self.inputs.foreground = originals
                self.assertTrue(self.reads(lambda: self.session.wait(self.inputs, reuse=True)))

    def test_a_stop_is_checked_before_the_reuse_comparison(self):
        from android.session import TaskStopped
        self.reads(lambda: self.session.wait(self.inputs))

        def stopping():
            self.state.completed_capture()  # whatever completes while the stop is polled
            return False
        self.session.stopped = stopping
        self.assertTrue(self.reads(lambda: self.session.wait(self.inputs, reuse=True)))
        self.session.stopped = lambda: True
        with android_run(), self.assertRaises(TaskStopped):
            self.session.wait(self.inputs, reuse=True)

    def test_a_reused_wait_still_stops(self):
        from android.session import TaskStopped
        self.reads(lambda: self.session.wait(self.inputs))
        self.stopping = True
        with android_run(), self.assertRaises(TaskStopped):
            self.session.wait(self.inputs, reuse=True)

    def test_the_input_gate_passes_reuse_to_the_session(self):
        with patch("android.session.active_session", return_value=self.session):
            self.reads(lambda: self.inputs.check())
            self.assertEqual(self.reads(lambda: self.inputs.check(reuse=True)), [])
            self.assertTrue(self.reads(lambda: self.inputs.check()))


class CaptureReadsWithASessionTests(FreshAndroidState):
    """With a real session: every frame still has a focus-and-process reading right before its touch reading and
    screencap and one as the screencap completes; only the input gate's and the loop's repeats are reused."""

    def test_each_frame_is_bracketed_by_fresh_focus_readings(self):
        import numpy as np
        from android.runtime import AndroidRuntime as Runtime
        from android.session import AndroidSession, AndroidInput, _SESSIONS
        log = []

        class Device(FakeShellController):
            def post_shell(self, command, timeout):
                log.append("focus" if command.startswith("dumpsys window") else "pidof" if command.startswith("pidof")
                           else "touch" if "dumpsys input" in command else command)
                return super().post_shell(command, timeout)
        controller = Device({"mCurrentFocus": FOCUS_GAME, "pidof": "4242\n__exit=0\n"})
        controller.info = INFO
        frames = iter([np.full((720, 1280, 3), value, np.uint8) for value in (1, 2)])

        def screencap():
            log.append("screencap")
            return SimpleNamespace(wait=lambda: None, succeeded=True, get=lambda frame=next(frames): frame)
        controller.post_screencap = screencap
        _SESSIONS.clear()
        self.addCleanup(_SESSIONS.clear)
        context = SimpleNamespace(tasker=SimpleNamespace(controller=controller, stopping=False))
        session = AndroidSession(context)
        session.stopped = lambda: False
        inputs = AndroidInput(controller, lambda: False)
        session.adapter = inputs
        rt = Runtime.__new__(Runtime)
        rt.controller, rt.context = controller, context
        rt.navigation_halted, rt._focus_generation, rt._pause_generation = False, 0, 0
        rt.invalidate_frame, rt.validate_frame = Mock(), Mock()
        rt.observation_generation = Mock(return_value=0)
        rt._evidence = SimpleNamespace(remember_frame=Mock())
        rt._active_inputs = Mock(return_value=inputs)
        rt._device_target = SimpleNamespace(touch_snapshot=lambda: (log.append("touch"), SETTLED)[1])
        with android_run(), patch("android.runtime.active_session", return_value=session), \
                patch("android.session.active_session", return_value=session):
            for _ in range(2):
                self.assertIsNotNone(rt._capture())
        for turn in range(2):
            at = [i for i, entry in enumerate(log) if entry == "screencap"][turn]
            self.assertEqual(log[at - 2:at], ["focus", "touch"])  # _device_focus_ready, then the touch reading
            self.assertEqual(log[at + 1], "focus")  # _device_focus_now as the screencap completes
        # Per frame: the first wait (pidof twice, focus twice), the reading before, the touch reading, the reading as
        # it completes, the wait after it and the reading after that; the input gate's and the loop's waits reused.
        first = log[:log.index("screencap") + 1 + 6]
        self.assertEqual(first, ["pidof", "pidof", "focus", "focus", "focus", "touch", "screencap", "focus",
                                 "pidof", "pidof", "focus", "focus", "focus"])


class DeviceFocusCaptureTests(FreshAndroidState):
    """Runtime keeps a frame only when the game had focus on the device right before and right after it."""

    def runtime(self, focus):
        import numpy as np
        from android.runtime import AndroidRuntime as Runtime
        rt = Runtime.__new__(Runtime)
        frames = iter([np.full((720, 1280, 3), value, np.uint8) for value in (1, 2, 3, 4)])
        rt.controller = SimpleNamespace(post_screencap=Mock(side_effect=lambda: SimpleNamespace(
            wait=lambda: None, succeeded=True, get=lambda frame=next(frames): frame)))
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.invalidate_frame, rt.validate_frame = Mock(), Mock(), Mock()
        rt.observation_generation = Mock(return_value=0)
        rt._evidence = SimpleNamespace(remember_frame=Mock())
        readings = iter(focus)
        inputs = SimpleNamespace(foreground=lambda: next(readings), check=Mock(), window_only=False)
        rt._active_inputs = Mock(return_value=inputs)
        rt._device_target = SimpleNamespace(touch_snapshot=Mock(return_value=SETTLED))
        return rt, inputs

    def capture(self, focus):
        rt, inputs = self.runtime(focus)
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        return image, rt, inputs

    def test_the_touch_reading_is_taken_right_before_the_capture_and_kept_with_the_frame(self):
        rt, inputs = self.runtime([True, True, True])
        order = []
        reading = TouchSnapshot("none", 4242, 4200)
        rt._device_target.touch_snapshot.side_effect = lambda: (order.append("touch"), reading)[1]
        post = rt.controller.post_screencap.side_effect
        rt.controller.post_screencap.side_effect = lambda: (order.append("capture"), post())[1]
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(order, ["touch", "capture"])
        self.assertIs(self.state.touch_of(image), reading)

    def test_the_frame_age_starts_at_the_screencap_dispatch_after_the_pre_capture_reads(self):
        """The orchestrator 2026-12-08: every decision deadline counts from the moment the screencap command is issued
        (the frame's FrameClock.dispatched), after the focus and touch reads; the capture call's start is kept as
        FrameClock.requested for the performance log. A slow pre-capture read (5 s) leaves the frame's decision valid;
        a slow screencap (2 s) expires it. Mutation checks: the clock started at the capture call fails the first,
        started at the screencap's end or at the frame's delivery fails the second."""
        import time as real_time
        from android.actions import CONFIRM_DEADLINE_S
        from android.device import decision_deadline, frame_dispatched
        for slow, expired in (("touch", False), ("screencap", True)):
            with self.subTest(slow=slow):
                rt, _inputs = self.runtime([True] * 3)
                now = [100.0]
                fake = SimpleNamespace(monotonic=lambda: now[0], perf_counter=real_time.perf_counter,
                                       sleep=Mock(side_effect=AssertionError("no sleep in a capture with focus")))

                def touch():
                    if slow == "touch":
                        now[0] += 5.0
                    return SETTLED
                rt._device_target.touch_snapshot.side_effect = touch
                post = rt.controller.post_screencap.side_effect

                def screencap():
                    now[0] += 0.01  # the command on its way: already counted
                    job = post()

                    def wait():
                        if slow == "screencap":
                            now[0] += 2.0
                    return SimpleNamespace(wait=wait, succeeded=True, get=job.get)
                rt.controller.post_screencap.side_effect = screencap
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        patch.object(self.runtime_module, "wall_time", fake):
                    image = rt.capture()
                now[0] += 0.3  # the transfer's rest, the recognition, the send path up to its last check
                clock = self.state.clock_of(image)
                self.assertEqual(clock.requested, 100.0)
                self.assertEqual(clock.dispatched, 105.0 if slow == "touch" else 100.0)
                self.assertEqual(frame_dispatched(image), clock.dispatched)
                self.assertEqual(now[0] > decision_deadline(image, CONFIRM_DEADLINE_S), expired)

    def test_a_frame_without_a_clock_has_no_decision_time(self):
        """A frame never accepted by the capture (no mark, or a mark without a clock): every deadline taken from it
        has passed, so nothing is ever sent on it."""
        import numpy as np
        import time as real_time
        from android.device import decision_deadline
        frame = np.zeros((4, 4, 3), np.uint8)
        self.assertLess(decision_deadline(frame, 1.8), real_time.monotonic())
        self.state.mark_if_unchanged(frame, 0, self.state.epoch, None)
        self.assertLess(decision_deadline(frame, 1.8), real_time.monotonic())

    def test_a_frame_with_focus_before_and_after_is_kept(self):
        image, rt, inputs = self.capture([True, True, True])
        self.assertEqual(int(image[0, 0, 0]), 1)
        # The input gate only (old: Runtime._check_inputs), an exact repeat of check_focus's wait: its readings reused.
        self.assertEqual(inputs.check.call_args_list, [call(reuse=True)])

    def test_without_focus_before_it_waits_and_captures_only_then(self):
        image, rt, inputs = self.capture([False, True, True, True])
        self.assertEqual(int(image[0, 0, 0]), 1)
        self.assertEqual(inputs.check.call_args_list, [call(reuse=True), call(require_foreground=True)])
        self.assertEqual(rt.controller.post_screencap.call_count, 1)

    def test_a_loss_observed_after_the_last_check_is_not_stamped_onto_the_frame(self):
        rt, inputs = self.runtime([True] * 6)  # each capture: before, as it completes, after
        calls = []

        def validate(image):
            if not calls:
                self.state.observed_loss()  # e.g. another caller sees the launcher while this frame is validated
            calls.append(image)
        rt.validate_frame = validate
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(int(image[0, 0, 0]), 2)  # the first frame was discarded, not marked with the new epoch
        self.assertIsNone(self.state.marks_of(calls[0]))

    def test_a_loss_between_the_focus_check_and_the_capture_discards_the_frame(self):
        rt, inputs = self.runtime([True] * 6)  # each capture: before, as it completes, after
        original = rt._device_focus_ready
        calls = []

        def ready():
            result = original()
            calls.append(result)
            if len(calls) == 1:
                self.state.observed_loss()  # another caller sees the launcher right after this positive reading
            return result
        rt._device_focus_ready = ready
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(int(image[0, 0, 0]), 2)
        self.assertEqual(rt.controller.post_screencap.call_count, 2)

    def test_validation_and_mark_are_one_locked_step(self):
        rt, inputs = self.runtime([True, True, True])
        owned = []
        rt.validate_frame = lambda image: owned.append(self.state.lock._is_owned())
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(owned, [True])  # no loss can be recorded between validating and marking
        self.assertEqual(self.state.marks_of(image), (0, self.state.epoch))

    def test_a_loss_before_validation_skips_the_validator(self):
        rt, inputs = self.runtime([True] * 6)  # each capture: before, as it completes, after
        validated = []
        rt.validate_frame = validated.append
        original = rt._device_focus_ready
        calls = []

        def ready():
            result = original()
            calls.append(result)
            if len(calls) == 2:
                self.state.observed_loss()  # after the post-capture check, before validation
            return result
        rt._device_focus_ready = ready
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(len(validated), 1)  # the first frame never reached the validator (nor its evidence)
        self.assertIs(validated[0], image)
        self.assertEqual(int(image[0, 0, 0]), 2)

    def test_only_an_accepted_frame_becomes_evidence(self):
        rt, inputs = self.runtime([True] * 6)  # each capture: before, as it completes, after
        rt.validate_frame = Mock(side_effect=lambda image: self.state.observed_loss()
                                 if rt.validate_frame.call_count == 1 else None)
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        frames = [c.args[0] for c in rt._evidence.remember_frame.call_args_list]
        self.assertEqual(len(frames), 1)
        self.assertIs(frames[0], image)

    def test_a_focus_loss_seen_elsewhere_during_the_capture_discards_the_frame(self):
        rt, inputs = self.runtime([True] * 6)  # each capture: before, as it completes, after
        original = rt.controller.post_screencap.side_effect

        def capture_while_another_runtime_sees_the_launcher():
            if rt.controller.post_screencap.call_count == 1:
                self.state.observed_loss()
            return original()
        rt.controller.post_screencap.side_effect = capture_while_another_runtime_sees_the_launcher
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(int(image[0, 0, 0]), 2)
        self.assertEqual(self.state.marks_of(image), (0, 1))

    def test_a_launcher_frame_is_discarded_before_its_pixels_even_if_the_game_returns_during_the_transfer(self):
        # Narrow review of P2 round 3 (Codex's timing): the launcher is in front as the screencap completes and the
        # game is back by the time a later reading is taken. The in-lock reading discards the frame before
        # result.get(); the next capture is the one returned.
        rt, inputs = self.runtime([True, False, True, True, True, True])
        transfers, jobs = [], []
        post = rt.controller.post_screencap.side_effect

        def screencap():
            job = post()
            jobs.append(job)
            get = job.get
            return SimpleNamespace(wait=job.wait, succeeded=True, get=lambda: (transfers.append(1), get())[1])
        rt.controller.post_screencap.side_effect = screencap
        with android_run(), patch("android.runtime.active_session", return_value=None):
            image = rt._capture()
        self.assertEqual(int(image[0, 0, 0]), 2)  # the launcher frame (1) was never transferred or marked
        self.assertEqual(len(transfers), 1)
        self.assertEqual(rt.controller.post_screencap.call_count, 2)
        self.assertEqual(self.state.epoch, 1)  # the negative reading made earlier frames stale too
        launcher = jobs[0].get()  # taken here by the test only
        self.assertIsNone(self.state.marks_of(launcher))  # it can authorise no tap (dispatch needs its mark)
        from android.session import ForegroundChanged
        tap = self.runtime([True])[0]
        tap.ensure_frame, tap.context.run_action_direct = Mock(return_value=True), Mock()
        tap._evidence.observe = Mock()
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(ForegroundChanged):
            tap.action("Click", target=[10, 10], source_frame=launcher, _not_after=LATER)
        tap.context.run_action_direct.assert_not_called()

    def test_a_frame_whose_focus_was_lost_by_the_end_is_discarded(self):
        image, rt, inputs = self.capture([True, True, False, True, True, True])
        self.assertEqual(int(image[0, 0, 0]), 2)  # the first frame was thrown away
        self.assertEqual(rt.controller.post_screencap.call_count, 2)


class DeviceInputStateTests(FreshAndroidState):
    def test_the_target_records_every_negative_reading(self):
        target = AndroidTarget(INFO, FakeShellController({"mCurrentFocus": FOCUS_LAUNCHER}))
        before = self.state.epoch
        self.assertFalse(target.foreground())
        self.assertFalse(target.foreground())
        self.assertEqual(self.state.epoch, before + 2)
        self.assertTrue(AndroidTarget(INFO, FakeShellController({"mCurrentFocus": FOCUS_GAME})).foreground())
        self.assertEqual(self.state.epoch, before + 2)

    def test_a_session_adapter_reading_makes_frames_stale(self):
        import numpy as np
        controller = FakeShellController({"mCurrentFocus": FOCUS_LAUNCHER, "pidof": "4242\n__exit=0\n"})
        controller.info = INFO
        from android.session import AndroidInput as ForegroundInput
        with android_run():
            inputs = ForegroundInput(controller, lambda: False)
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(frame, 0, SETTLED)
        self.assertFalse(inputs.capturable())
        self.assertNotEqual(self.state.marks_of(frame), (0, self.state.epoch))

    def test_focus_reads_and_loss_records_are_one_locked_step(self):
        owned = []

        class Device(FakeShellController):
            def post_shell(inner, command, timeout):
                owned.append(self.state.lock._is_owned())
                return super().post_shell(command, timeout)
        target = AndroidTarget(INFO, Device({"mCurrentFocus": FOCUS_LAUNCHER}))
        before = self.state.epoch
        self.assertFalse(target.foreground())
        self.assertEqual(target.focus_details()["focused_package"], "com.bluestacks.launcher")
        self.assertEqual(self.state.epoch, before + 2)  # the diagnostic reading counts too
        self.assertEqual(owned, [True, True])

    def test_the_state_is_created_once_across_threads(self):
        import threading
        import time
        seen = []
        original = device.DeviceInputState.__init__

        def slow_init(inner, root=None):
            time.sleep(0.05)
            original(inner, root)
        with patch.object(device, "_DEVICE_INPUT", None), patch.object(device.DeviceInputState, "__init__", slow_init):
            threads = [threading.Thread(target=lambda: seen.append(device.device_input())) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len({id(state) for state in seen}), 1)

class SessionlessCaptureTests(FreshAndroidState):
    def test_without_a_session_capture_still_needs_a_positive_focus_reading(self):
        import numpy as np
        from android.runtime import AndroidRuntime as Runtime
        state = SimpleNamespace(focus=[FOCUS_LAUNCHER, FOCUS_GAME, FOCUS_GAME])

        class Device(FakeShellController):
            def post_shell(self, command, timeout):
                if "mCurrentFocus" in command:
                    self.outputs["mCurrentFocus"] = state.focus.pop(0) if state.focus else FOCUS_GAME
                return super().post_shell(command, timeout)
        controller = Device({"pidof": "4242\n__exit=0\n"})
        controller.info = INFO
        frame = np.full((720, 1280, 3), 3, np.uint8)
        controller.post_screencap = Mock(return_value=SimpleNamespace(wait=lambda: None, succeeded=True,
                                                                     get=lambda: frame))
        rt = Runtime.__new__(Runtime)
        rt.controller, rt.context = controller, SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.invalidate_frame, rt.validate_frame = Mock(), Mock(), Mock()
        rt.observation_generation = Mock(return_value=0)
        rt._evidence = SimpleNamespace(remember_frame=Mock())
        rt._active_inputs = Mock(return_value=None)
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.wall_time.sleep") as sleep:
            self.assertIs(rt._capture(), frame)
        sleep.assert_called_once()  # the launcher reading waited instead of capturing
        self.assertEqual(controller.post_screencap.call_count, 1)
        self.assertGreaterEqual(sum("mCurrentFocus" in c for c in controller.commands), 3)


class SessionlessExitTests(FreshAndroidState):
    def test_sessionless_capture_ends_when_the_game_has_exited(self):
        from android.runtime import AndroidRuntime as Runtime
        from navigation.models import GameWindowClosed
        controller = FakeShellController({"mCurrentFocus": FOCUS_LAUNCHER, "pidof": "__exit=1\n"})
        controller.info = INFO
        controller.post_screencap = Mock()
        rt = Runtime.__new__(Runtime)
        rt.controller, rt.context = controller, SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.invalidate_frame = Mock(), Mock()
        rt.observation_generation = Mock(return_value=0)
        rt._active_inputs = Mock(return_value=None)
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.wall_time.sleep"), self.assertRaises(GameWindowClosed):
            rt._capture()
        controller.post_screencap.assert_not_called()


class MessageAndSessionTests(unittest.TestCase):
    def test_messages_pin_their_node_on_android(self):
        from android.session import message_override
        with android_run():
            node = message_override({"Node.Action.Starting": "x"})["MaaNikki_Daily_Message"]
        self.assertEqual(node, {"focus": {"Node.Action.Starting": "x"}, "recognition": "DirectHit",
                                "action": "DoNothing", "next": [], "on_error": []})

    def test_an_unconfirmed_touch_stops_the_session(self):
        from android.session import AndroidSession as ForegroundSession
        session = ForegroundSession(SimpleNamespace(tasker=SimpleNamespace(stopping=False)))
        self.assertFalse(session.stopped(fresh=True))
        session.input_unconfirmed = True
        self.assertTrue(session.stopped())


if __name__ == "__main__":
    unittest.main()

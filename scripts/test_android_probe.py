"""Offline tests of the Android probe (scripts/android/probe.py): python -I scripts/test_android_probe.py

No device, adb or game: the controller is a fake that records what the probe would send. Named test_android_* so the
fork workflows run it with the other Android suites; upstream_tests.py leaves test_android_* out of the upstream
comparison.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import re
import signal
import tempfile
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("android_probe", HERE / "android" / "probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


class Job:
    def __init__(self, ok, value=None, interrupt=False):
        self.succeeded, self.value, self.interrupt = ok, value, interrupt

    def wait(self):
        if self.interrupt:
            raise KeyboardInterrupt
        return self

    def get(self):
        return self.value


FOCUS_GAME = ("  mCurrentFocus=Window{fe7cc5b u0 com.papegames.infinitynikki/com.epicgames.unreal.GameActivity}\n"
              "  mFocusedApp=ActivityRecord{1 u0 com.papegames.infinitynikki/com.epicgames.unreal.GameActivity t5}\n")
FOCUS_LAUNCHER = "  mCurrentFocus=Window{1 u0 com.bluestacks.launcher/com.android.launcher3.Launcher}\n"
FOCUS_NULL_BUT_GAME_APP = ("  mCurrentFocus=null\n"
                           "  mFocusedApp=ActivityRecord{1 u0 com.papegames.infinitynikki/com.epicgames.unreal.GameActivity t5}\n")


class FakeController:
    def __init__(self, *, focus=FOCUS_GAME, fail=(), interrupt=()):
        self.events, self.focus = [], focus
        self.fail, self.interrupt = set(fail), set(interrupt)

    def _job(self, event):
        self.events.append(event)
        return Job(event[0] not in self.fail, interrupt=event[0] in self.interrupt)

    def post_shell(self, command, timeout):
        if "dumpsys window" in command:
            # the real command greps mCurrentFocus only
            return Job(True, "".join(l + "\n" for l in self.focus.splitlines() if "mCurrentFocus" in l))
        if "dumpsys input" in command:  # a touch reading: nothing held (touch_dump, below)
            return Job(True, touch_dump())
        return Job(True, "")

    def post_click(self, x, y, contact, pressure):
        return self._job(("click", x, y, contact))

    def post_swipe(self, x1, y1, x2, y2, ms, contact=0, pressure=1):
        return self._job(("swipe", x1, y1, x2, y2, ms, contact))

    def post_touch_down(self, x, y, contact, pressure):
        return self._job(("down", x, y, contact))

    def post_touch_move(self, x, y, contact, pressure):
        return self._job(("move", x, y, contact))

    def post_touch_up(self, contact):
        return self._job(("up", contact))

    def post_click_key(self, code):
        return self._job(("key", code))

    def post_input_text(self, text):
        return self._job(("text", text))

    def post_screencap(self):
        return Job(False)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self.tmp.name) / "log.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def device(self, **kwargs):
        controller = FakeController(**kwargs)
        return probe.Device(controller, probe.InputLog(self.log_path, "test purpose")), controller

    def records(self, phase="done"):
        records = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]
        return [r for r in records if phase is None or r.get("phase") == phase]

    def test_focused_package_reads_current_focus(self):
        self.assertEqual(probe.focused_package(lambda _: FOCUS_GAME), probe.GAME_PACKAGE)
        self.assertEqual(probe.focused_package(lambda _: FOCUS_LAUNCHER), "com.bluestacks.launcher")
        self.assertIsNone(probe.focused_package(lambda _: None))
        self.assertIsNone(probe.focused_package(lambda _: "mCurrentFocus=null"))
        # mFocusedApp still names the game while nothing (or a dialog) has focus; it must not count
        self.assertIsNone(probe.focused_package(lambda _: FOCUS_NULL_BUT_GAME_APP))

    def test_guard_refuses_input_when_the_game_is_not_focused(self):
        device, controller = self.device(focus=FOCUS_LAUNCHER)
        for send in (lambda: device.tap(1, 2), lambda: device.key(4), lambda: device.down(1, 2),
                     lambda: device.swipe(1, 2, 3, 4, 10), lambda: device.text("x")):
            with self.assertRaises(probe.ProbeError):
                send()
        self.assertEqual(controller.events, [])
        self.assertEqual(len(self.records(phase=None)), 5)  # every refusal is logged
        self.assertTrue(all(r["refused"] for r in self.records(phase=None)))

    def test_focus_is_checked_before_each_new_input_in_a_steps_file(self):
        device, controller = self.device()
        original = device.key

        def key_then_lose_focus(code):
            ok = original(code)
            controller.focus = FOCUS_LAUNCHER  # e.g. HOME: the launcher now has focus
            return ok
        device.key = key_then_lose_focus
        with self.assertRaises(probe.ProbeError):
            probe.run_steps(device, [{"key": 3}, {"tap": [1, 2]}], out=None)
        self.assertEqual(controller.events, [("key", 3)])

    def test_a_recent_focus_check_covers_the_moves_of_a_held_contact(self):
        device, controller = self.device()
        device.down(1, 2)
        controller.focus = FOCUS_LAUNCHER
        self.assertTrue(device.move(3, 4))
        self.assertTrue(device.up(0))
        self.assertEqual(controller.events, [("down", 1, 2, 0), ("move", 3, 4, 0), ("up", 0)])

    def test_failed_release_fails_the_run_and_keeps_the_contact_marked(self):
        device, controller = self.device(fail={"up"})
        with self.assertRaises(probe.ProbeError):
            probe.run_steps(device, [{"down": [1, 2]}], out=None)
        self.assertEqual(device.held, {0})
        self.assertEqual([e for e in controller.events if e[0] == "up"], [("up", 0), ("up", 0)])  # one retry

    def test_failed_click_or_swipe_sends_an_explicit_up(self):
        device, controller = self.device(fail={"click", "swipe"})
        self.assertFalse(device.tap(1, 2, contact=1))
        self.assertFalse(device.swipe(1, 2, 3, 4, 10, contact=2))
        self.assertIn(("up", 1), controller.events)
        self.assertIn(("up", 2), controller.events)
        self.assertEqual(device.held, set())

    def test_durations_are_validated_before_any_input(self):
        device, controller = self.device()
        for send in (lambda: device.swipe(1, 2, 3, 4, -1), lambda: device.tap(1, 2, hold_ms=-5),
                     lambda: device.drag(1, 2, 3, 4, 10 ** 9)):
            with self.assertRaises(probe.ProbeError):
                send()
        with self.assertRaises(probe.ProbeError):
            probe.run_steps(device, [{"wait": -1}], out=None)
        self.assertEqual(controller.events, [])

    def test_input_is_logged_before_it_is_sent(self):
        device, controller = self.device()
        self.log_path.mkdir()  # the log path is a directory: the intent cannot be written
        with self.assertRaises(OSError):
            device.tap(1, 2)
        self.assertEqual(controller.events, [])

    def test_swipe_step_passes_its_contact(self):
        device, controller = self.device()
        probe.run_steps(device, [{"swipe": [1, 2, 3, 4], "ms": 10, "contact": 1}], out=None)
        self.assertEqual(controller.events, [("swipe", 1, 2, 3, 4, 10, 1)])

    def test_recognition_error_fails_the_step_before_later_input(self):
        device, controller = self.device()

        class Recognizer:
            def run_many(self, names):
                return [{"node": n, "hit": False, "error": "capture failed"} for n in names]
        with self.assertRaises(probe.ProbeError):
            probe.run_steps(device, [{"reco": ["X"]}, {"tap": [1, 2]}], out=None, recognizer=Recognizer())
        self.assertEqual(controller.events, [])

    def test_shell_offers_only_fixed_diagnostics(self):
        parser = probe.build_parser()
        self.assertEqual(parser.parse_args(["shell", "focus", "--grep", "mCurrentFocus"]).name, "focus")
        for bad in ("input tap 1 2", "dumpsys batterystats --reset", "wm size 100x100"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                parser.parse_args(["shell", bad])
        self.assertTrue(all(" " not in c or c.split()[0] in {"dumpsys", "getevent", "wm", "ps", "cmd"}
                            for c in probe.DIAGNOSTICS.values()))

    def test_screen_reports_the_action_table_without_input(self):
        from types import SimpleNamespace
        hits = {"MaaNikki_Android_BackArrow": SimpleNamespace(hit=True, box=[37, 22, 40, 40], best_result=None),
                "MaaNikki_Android_BackArrowLit": SimpleNamespace(hit=True, box=[37, 22, 40, 40], best_result=None),
                "MaaNikki_Android_PageTitle": SimpleNamespace(hit=True, box=[96, 26, 80, 30],
                                                              best_result=SimpleNamespace(text="设置"))}
        miss = SimpleNamespace(hit=False, box=None, best_result=None)
        result = probe.android_screen(lambda node, override=None: hits.get(node, miss))
        self.assertEqual(result["screen"], "page")
        self.assertEqual(result["plans"]["leave"], {"tap": [37, 22, 40, 40], "key": "back", "completes": True})
        self.assertIn("refused", result["plans"]["menu"])
        self.assertIn("refused", result["plans"]["shop"])
        args = probe.build_parser().parse_args(["screen", "--frame", "a.png", "b.png"])
        self.assertEqual((args.func, args.frame), (probe.cmd_screen, ["a.png", "b.png"]))
        self.assertFalse(hasattr(args, "purpose"))  # read-only: nothing to log as input

    def test_input_step_allows_one_key_event_or_axis(self):
        for ok in ("gamepad keyevent KEYCODE_BUTTON_A", "dpad keyevent KEYCODE_DPAD_UP", "joystick motionevent MOVE 0 -1"):
            self.assertTrue(probe.INPUT_STEP.fullmatch(ok), ok)
        device, controller = self.device()
        for bad in ("motionevent DOWN 100 100", "keyevent 3 4", "touchscreen motionevent DOWN 1 2",
                    "gamepad keyevent KEYCODE_BUTTON_A KEYCODE_HOME", "joystick motionevent DOWN 0 0"):
            with self.assertRaises(probe.ProbeError, msg=bad):
                device.shell_input(bad)
        self.assertEqual(controller.events, [])

    def test_text_refuses_line_breaks(self):
        device, controller = self.device()
        for bad in ("a\nd 0 10 10 50", "x\ry", "tab\there"):
            with self.assertRaises(probe.ProbeError):
                device.text(bad)
        self.assertEqual(controller.events, [])

    def test_moves_and_ups_of_contacts_not_put_down_are_refused(self):
        device, controller = self.device()
        with self.assertRaises(probe.ProbeError):
            device.move(1, 2, contact=3)
        with self.assertRaises(probe.ProbeError):
            probe.run_steps(device, [{"up": 2}], out=None)
        self.assertEqual(controller.events, [])

    def test_long_gesture_rechecks_focus_before_moves(self):
        device, controller = self.device()
        device.down(1, 2)
        controller.focus = FOCUS_LAUNCHER
        device._focus_checked -= 1  # the last check is older than the recheck interval
        with self.assertRaises(probe.ProbeError):
            device.move(3, 4)
        self.assertEqual(device.release_all(), [])
        self.assertEqual(controller.events, [("down", 1, 2, 0), ("up", 0)])

    def test_interrupted_click_is_released(self):
        device, controller = self.device(interrupt={"click"})
        with self.assertRaises(KeyboardInterrupt):
            device.tap(1, 2, contact=1)
        self.assertEqual(device.held, {1})
        self.assertEqual(device.release_all(), [])
        self.assertEqual(controller.events[-1], ("up", 1))

    def test_release_proceeds_when_the_log_cannot_be_written(self):
        device, controller = self.device()
        device.down(1, 2)
        self.log_path.unlink()
        self.log_path.mkdir()  # every further log write fails
        self.assertEqual(device.release_all(), [])
        self.assertEqual(controller.events[-1], ("up", 0))

    def test_covered_fraction(self):
        self.assertEqual(probe.covered_fraction((0, 0, 80, 80), []), 0.0)
        self.assertEqual(probe.covered_fraction((0, 0, 80, 80), [(-10, -10, 200, 200)]), 1.0)
        self.assertAlmostEqual(probe.covered_fraction((0, 0, 80, 80), [(0, 0, 40, 80), (20, 0, 20, 80)]), 0.5)

    def _guarded(self, *results):
        """A stand-in for guarded_attempt (tested on its own in GuardedTapTests): returns ``results`` in turn, raising
        one that is an exception; the specs it was given are kept in ``self.attempts``."""
        self.attempts, results = [], list(results)

        def attempt(device, recognizer, spec, *, out, after_ms):
            self.attempts.append(spec)
            result = results.pop(0)
            if isinstance(result, BaseException):
                raise result
            return result
        return mock.patch.object(probe, "guarded_attempt", side_effect=attempt)

    OPENED = (0, {"outcome": "tapped; lift confirmed by the device", "screens": ["hud", "hud"]})
    CLOSED = (0, {"outcome": "tapped; lift confirmed by the device", "title_match": [True, True]})
    REFUSED = (1, {"outcome": "refused at decide: x", "title_match": [False]})
    UNCONFIRMED = (3, {"outcome": "sent: the device did not show this tap's lift", "title_match": [True, True]})

    def _background(self, *, hud=True, quit_dialog=False, calendar=True, fail=(), attempts=None):
        device, controller = self.device(fail=set(fail))
        frames = iter([np.zeros((720, 1280, 3), np.uint8), np.full((720, 1280, 3), 3, np.uint8)])
        device.capture = lambda: next(frames)

        class Recognizer:
            def run_many(self, names, adhoc=None):
                hits = {"AndroidProbe_HudLabels": (hud, [1204, 63, 37, 23]),
                        "AndroidProbe_QuitDialog": (quit_dialog, [585, 180, 110, 30]),
                        "AndroidProbe_QuitCancel": (quit_dialog, [466, 468, 60, 30])}
                out = []
                for n in names:
                    if n.startswith("AndroidProbe_CalendarLabel"):
                        out.append({"node": n, "hit": calendar, "box": [905, 65, 70, 18] if calendar else None,
                                    "detail": {"text": "奇想日历"}})
                    else:
                        out.append({"node": n, "hit": hits[n][0], "box": hits[n][1] if hits[n][0] else None,
                                    "detail": {}})
                return out
        with mock.patch.object(probe, "mac_window_state", return_value={"available": False}), \
                mock.patch.object(probe.time, "sleep"), self._guarded(*(attempts or (self.OPENED, self.CLOSED))):
            return probe.background_sample(device, Recognizer(), Path(self.tmp.name) / "frames"), controller

    def assert_calendar_specs(self, count):
        expected = [(probe.HudTap, {"action": "calendar"}),
                    (probe.PageTap, {"title": probe.CALENDAR_TITLE, "back": True})][:count]
        self.assertEqual([(type(spec), spec.args()) for spec in self.attempts], expected)

    def test_background_sample_opens_and_closes_the_calendar_by_guarded_taps(self):
        sample, controller = self._background()
        self.assert_calendar_specs(2)
        self.assertEqual(controller.events, [])  # no raw tap and no BACK key: only the guarded attempts
        self.assertTrue(sample["tap_ok"] and sample["back_ok"] and sample["calendar_opened"])
        self.assertEqual(sample["change_1s"], 3.0)
        for kwargs in ({"hud": False}, {"calendar": False}):
            sample, controller = self._background(**kwargs)
            self.assertEqual((controller.events, self.attempts), ([], []), kwargs)

    def test_background_sample_stops_when_a_guarded_tap_refuses(self):
        sample, controller = self._background(attempts=[self.REFUSED])
        self.assert_calendar_specs(1)
        self.assertTrue(sample["stop"])
        self.assertNotIn("tap_ok", sample)  # nothing was sent
        self.assertEqual(controller.events, [])
        sample, controller = self._background(attempts=[self.OPENED, self.REFUSED])
        self.assert_calendar_specs(2)
        self.assertTrue(sample["stop"])
        self.assertFalse(sample["calendar_opened"])
        self.assertNotIn("back_ok", sample)
        self.assertEqual(controller.events, [])  # no raw fallback

    def test_calendar_shortcut_needs_windows_that_agree(self):
        def recognizer(boxes):
            class Recognizer:
                def run_many(self, names, adhoc=None):
                    windows = iter(boxes)
                    out = []
                    for n in names:
                        box = next(windows, None) if n.startswith("AndroidProbe_CalendarLabel") else None
                        hit = n == "AndroidProbe_HudLabels" or box is not None
                        out.append({"node": n, "hit": hit, "box": box or ([1204, 63, 37, 23] if hit else None),
                                    "detail": {"text": "厅奇想日历" if box else ""}})
                    return out
            return Recognizer()
        # "厅奇想日历": the label starts one character in, so its centre is 3/5 of the way along the box
        state = probe.hud_state(recognizer([[880, 65, 100, 18], [885, 65, 100, 18]]))
        self.assertTrue(935 <= state["calendar_icon"][0] <= 945, state)
        self.assertNotIn("calendar_icon", probe.hud_state(recognizer([[880, 65, 100, 18], [1100, 65, 100, 18]])))
        self.assertNotIn("calendar_icon", probe.hud_state(recognizer([[880, 65, 100, 18]])))  # one window is not enough

    def test_background_sample_never_taps_the_quit_dialog(self):
        sample, controller = self._background(quit_dialog=True)  # the HUD labels show behind the dialog
        self.assertFalse(sample["hud"])
        self.assertTrue(sample["stop"])
        self.assertEqual((controller.events, self.attempts), ([], []))  # not even 取消
        self.assertNotIn("window_after", sample)

    def test_background_sample_stops_at_a_quit_dialog_after_the_close_and_keeps_its_frame(self):
        frames = Path(self.tmp.name) / "frames"
        sample, controller = self._sample_with_states([self.HUD, self.QUIT], last_frame=np.zeros((720, 1280, 3), np.uint8))
        self.assertTrue(sample["back_ok"] and sample["stop"])
        self.assertEqual(controller.events, [])
        self.assertIn("quit_dialog", sample["stop_frame"])
        self.assertTrue((frames / sample["stop_frame"]).is_file())

    def test_background_sample_captures_nothing_while_a_contact_is_held(self):
        device, controller = self.device()
        controller.post_shell = lambda command, timeout: Job(True, touch_dump(held=True))
        device.capture = mock.Mock()
        with mock.patch.object(probe, "mac_window_state", return_value={}), self._guarded():
            sample = probe.background_sample(device, mock.Mock(), Path(self.tmp.name) / "frames")
        self.assertTrue(sample["stop"])
        self.assertIn("contact held", sample["touch"])
        device.capture.assert_not_called()
        self.assertEqual(self.attempts, [])

    def test_a_failed_sampling_capture_stops_input(self):
        device, _controller = self.device()
        device.capture = lambda: None
        with mock.patch.object(probe, "mac_window_state", return_value={}), mock.patch.object(probe.time, "sleep"), \
                self._guarded():
            sample = probe.background_sample(device, mock.Mock(), Path(self.tmp.name) / "frames")
        self.assertEqual((sample["capture"], sample["stop"]), ("failed", True))

    def test_background_sample_stops_after_an_unconfirmed_tap(self):
        sample, controller = self._background(attempts=[self.UNCONFIRMED])
        self.assertFalse(sample["tap_ok"])
        self.assertTrue(sample["stop"])
        self.assert_calendar_specs(1)  # the close is never tried

    def _sample_with_states(self, states, *, attempts=None, fail=(), last_frame=None):
        device, controller = self.device(fail=set(fail))
        frames = iter([np.zeros((720, 1280, 3), np.uint8), np.full((720, 1280, 3), 3, np.uint8)])
        device.capture = lambda: next(frames)
        windows = iter(["before", "after"])
        with mock.patch.object(probe, "hud_state", side_effect=list(states)), \
                mock.patch.object(probe, "mac_window_state", side_effect=lambda: next(windows)), \
                mock.patch.object(probe.time, "sleep"), self._guarded(*(attempts or (self.OPENED, self.CLOSED))):
            return probe.background_sample(device, mock.Mock(last_frame=last_frame), Path(self.tmp.name) / "frames"), \
                controller

    HUD = {"hud": True, "quit_dialog": False, "calendar_icon": [940, 47]}
    QUIT = {"hud": False, "quit_dialog": True, "quit_cancel": [495, 481]}

    def test_quit_guard_fails_closed(self):
        class Recognizer:
            def __init__(self, title, cancel):
                self.title, self.cancel = title, cancel

            def run_many(self, names, adhoc=None):
                out = []
                for n in names:
                    if n == "AndroidProbe_HudLabels":
                        out.append({"hit": True, "box": [1204, 63, 37, 23], "detail": {}})
                    elif n == "AndroidProbe_QuitDialog":
                        out.append(self.title)
                    elif n == "AndroidProbe_QuitCancel":
                        out.append(self.cancel)
                    else:
                        out.append({"hit": True, "box": [905, 65, 70, 18], "detail": {"text": "奇想日历"}})
                return out
        miss = {"hit": False, "box": None, "detail": {}}
        error = {"hit": False, "box": None, "detail": {"error": "recognition did not start"}}
        cancel = {"hit": True, "box": [466, 468, 60, 30], "detail": {}}
        self.assertFalse(probe.hud_state(Recognizer(error, miss))["hud"])
        self.assertFalse(probe.hud_state(Recognizer(miss, cancel))["hud"])  # 取消 visible, title not read
        self.assertTrue(probe.hud_state(Recognizer(miss, miss))["hud"])
        sample, controller = self._sample_with_states([{"hud": False, "quit_dialog": False, "guard_error": "x"}])
        self.assertTrue(sample["stop"])
        self.assertEqual(controller.events, [])

    def test_unconfirmed_back_sends_nothing_more(self):
        sample, controller = self._sample_with_states([self.HUD], attempts=[self.OPENED, self.UNCONFIRMED])
        self.assertFalse(sample["back_ok"])
        self.assertTrue(sample["stop"])
        self.assertEqual(controller.events, [])  # no hud_state read after it either (one state given)
        self.assertEqual(sample["window_after"], "after")

    def test_error_after_an_input_keeps_the_sample(self):
        sample, controller = self._sample_with_states(
            [self.HUD], attempts=[self.OPENED, probe.ProbeError("the focused window is 'x', not the game")])
        self.assertTrue(sample["tap_ok"])
        self.assertIn("not the game", sample["error"])
        self.assertTrue(sample["stop"])
        self.assertEqual((sample["window"], sample["window_after"]), ("before", "after"))
        self.assertEqual(controller.events, [])

    def test_window_is_recorded_again_after_a_tap_that_did_not_open_the_calendar(self):
        sample, controller = self._sample_with_states([self.HUD], attempts=[self.OPENED, self.REFUSED])
        self.assertFalse(sample["calendar_opened"])
        self.assertEqual((sample["window"], sample["window_after"]), ("before", "after"))

    def test_bgcheck_fails_when_a_release_cannot_be_confirmed(self):
        device, controller = self.device(fail={"up"})

        def sample(device_, recognizer, frames):
            device_.held.add(0)  # e.g. an interrupted click
            return {"time": "t", "window": {}}
        args = probe.build_parser().parse_args(["bgcheck", "--purpose", "t", "--out", str(Path(self.tmp.name) / "b.jsonl"),
                                                "--samples", "3", "--interval", "0"])
        with mock.patch.object(probe, "connect", return_value=device), mock.patch.object(probe, "Recognizer"), \
                mock.patch.object(probe, "device_lock"), mock.patch.object(probe, "require_free_before_connecting"), \
                mock.patch.object(probe, "background_sample", side_effect=sample), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(probe.cmd_bgcheck(args), 2)
        self.assertEqual(len((Path(self.tmp.name) / "b.jsonl").read_text().splitlines()), 1)  # stopped after one

    def test_bgcheck_holds_the_device_lock_and_gives_the_guarded_taps_both_layers(self):
        out = Path(self.tmp.name) / "b.jsonl"
        args = probe.build_parser().parse_args(["--serial", "s", "bgcheck", "--purpose", "t", "--out", str(out)])
        seen = []
        device = mock.Mock(held=set(), release_all=mock.Mock(return_value=[]))
        with mock.patch.object(probe, "device_lock") as lock, \
                mock.patch.object(probe, "require_free_before_connecting") as free, \
                mock.patch.object(probe, "connect", return_value=device) as connect, \
                mock.patch.object(probe, "Recognizer") as make, \
                mock.patch.object(probe, "background_sample",
                                  side_effect=lambda d, r, frames: seen.append(frames) or {"stop": True}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(probe.cmd_bgcheck(args), 1)
        lock.assert_called_once_with("s")
        lock.return_value.close.assert_called_once()
        self.assertTrue(make.call_args.kwargs["android_layer"])
        self.assertEqual(seen, [out.parent / "b-frames"])
        connect.assert_called_once()
        free.assert_called_once()  # a touch reading through adb before connect() captures

    def test_bgcheck_refuses_raw_frames(self):
        args = probe.build_parser().parse_args(["--raw", "bgcheck", "--purpose", "t", "--out", "x"])
        with self.assertRaises(probe.ProbeError):
            probe.cmd_bgcheck(args)

    def test_custom_recognition_errors_are_kept(self):
        class Reco:
            hit, box, algorithm, best_result = False, None, "And", None
            all_results = []
            raw_detail = {"sub_results": [{"name": "x", "detail": {"all": [{"detail": {"error": "missing template"}}]}}]}
        result = probe.judged("N", Reco())
        self.assertEqual(result["detail"]["error"], "missing template")

    def test_drag_interpolates_and_stays_held(self):
        device, controller = self.device()
        self.assertTrue(device.drag(0, 0, 100, 50, 0, contact=2, steps=2))
        self.assertEqual(controller.events, [("down", 0, 0, 2), ("move", 50, 25, 2), ("move", 100, 50, 2)])
        self.assertEqual(device.held, {2})

    def test_hold_tap_is_down_then_up(self):
        device, controller = self.device()
        device.tap(5, 6, contact=1, hold_ms=1)
        self.assertEqual(controller.events, [("down", 5, 6, 1), ("up", 1)])
        self.assertEqual(device.held, set())

    def test_step_with_two_actions_is_rejected_before_input(self):
        device, controller = self.device()
        with self.assertRaises(probe.ProbeError):
            probe.run_steps(device, [{"tap": [1, 2], "key": 4}], out=None)
        self.assertEqual(controller.events, [])

    def test_shell_input_is_logged_and_checks_the_exit_status(self):
        device, controller = self.device()
        focus = controller.post_shell
        controller.post_shell = lambda command, timeout: (
            Job(True, "__exit=0\n") if command.startswith("input ") else focus(command, timeout))
        self.assertTrue(device.shell_input("gamepad keyevent KEYCODE_BUTTON_A"))
        controller.post_shell = lambda command, timeout: (
            Job(True, "Error: Unknown command\n__exit=1\n") if command.startswith("input ") else focus(command, timeout))
        self.assertFalse(device.shell_input("keyboard keyevent KEYCODE_BOGUS"))
        records = self.records()
        self.assertEqual([r["command"] for r in records], ["input", "input"])
        self.assertEqual([r["ok"] for r in records], [True, False])
        with self.assertRaises(probe.ProbeError):
            device.shell_input("keyboard keyevent KEYCODE_BACK; reboot")
        self.assertEqual(len(self.records()), 2)

    def test_full_roi_override(self):
        whole = [0, 0, 1280, 720]
        ocr = {"recognition": {"type": "OCR", "param": {"roi": [1, 2, 3, 4], "expected": ["x"]}}}
        self.assertEqual(probe.full_roi_override(ocr)["recognition"]["param"]["roi"], whole)
        custom = {"recognition": {"type": "Custom", "param": {
            "custom_recognition": "nikki.ui_template",
            "custom_recognition_param": {"roi": [1, 2, 3, 4], "fallback_all": [{"roi": [5, 6, 7, 8]}]}}}}
        self.assertEqual(probe.full_roi_override(ocr, 1600, 720)["recognition"]["param"]["roi"], [0, 0, 1600, 720])
        widened = probe.full_roi_override(custom)["recognition"]["param"]["custom_recognition_param"]
        self.assertEqual(widened["roi"], whole)
        self.assertEqual(widened["fallback_all"][0]["roi"], whole)
        # the node data itself is not modified
        self.assertEqual(custom["recognition"]["param"]["custom_recognition_param"]["roi"], [1, 2, 3, 4])
        self.assertEqual(probe.full_roi_override({"recognition": {"type": "And", "param": {}}}), {})

    def test_recognition_nodes_skip_direct_hit(self):
        names = probe.recognition_nodes("^MaaNikki_Mailbox")
        self.assertIn("MaaNikki_Mailbox_PageReady", names)
        self.assertNotIn("MaaNikki_Mailbox", names)


# ---------------------------------------------------------------- guarded taps (hudtap, pagetap)

BOOT = "0f0e0d0c-1111-2222-3333-444455556666"
TOUCH_NONE = "  Pointer Capture Requested: false\n  TouchStates: <no displays touched>\n  Display: 0\n"
TOUCH_HELD = ("  Pointer Capture Requested: false\n  TouchStatesByDisplay:\n"
              "    0: down=true, split=true, deviceId=-1, source=0x00001002\n  Display: 0\n")
EARLIER = (("DOWN", 1000), ("UP", 1050))  # an earlier touch's events: the baseline's latest is 1050
OWN_TAP = EARLIER + (("DOWN", 2000), ("UP", 2050))
HELD_AFTER = EARLIER + (("DOWN", 2000),)  # this tap's DOWN, no UP yet


def touch_dump(held=False, events=EARLIER, boot=BOOT):
    """A TOUCH_READING output in the form android.target reads (BlueStacks Air, Android 13)."""
    queue = f"  RecentQueue: length={len(events)}\n" + "".join(
        f"    MotionEvent(deviceId=-1, eventTime={time}, source=TOUCHSCREEN, displayId=0, action={action}, "
        f"actionButton=0x00000000, pointers=[0: (1.0, 2.0)]), policyFlags=0x6b000000, age=10ms\n"
        for action, time in events) if events else "  RecentQueue: <empty>\n"
    return f"{boot}\n__input__\n{TOUCH_HELD if held else TOUCH_NONE}{queue}  PendingEvent: <none>\n  InboundQueue: <empty>\n"


FREE = touch_dump()
LIFTED = touch_dump(events=OWN_TAP)
READINGS = (FREE, FREE, FREE, LIFTED)  # before deciding, before confirming, before the tap; then the lift


class TouchController(FakeController):
    """FakeController whose touch readings come from a list (the last one repeats; a callable is called for its
    reading, and may raise) and whose capture succeeds; ``slow_focus`` (seconds, reads): focus queries made after that
    many readings take that long. ``marker_at_click``: whether the touch marker existed at each click."""

    def __init__(self, readings, slow_focus=None, **kwargs):
        super().__init__(**kwargs)
        self.readings, self.reads, self.slow_focus = list(readings), 0, slow_focus

    def post_shell(self, command, timeout):
        if command == probe._android().target.TOUCH_READING:
            self.reads += 1
            reading = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
            return Job(True, reading() if callable(reading) else reading)
        if self.slow_focus and "dumpsys window" in command and self.reads >= self.slow_focus[1]:
            import time
            time.sleep(self.slow_focus[0])
        return super().post_shell(command, timeout)

    def post_screencap(self):
        self.events.append(("screencap",))
        return Job(True, np.zeros((720, 1280, 3), np.uint8))

    def post_click(self, x, y, contact, pressure):
        self.marker_at_click = getattr(self, "marker_at_click", []) + [importlib.import_module("probe_taps").TOUCH_MARKER.exists()]
        return super().post_click(x, y, contact, pressure)


class FakeFrame:
    """One captured frame as the guarded taps see it: the patched agent functions read its fields; called as
    ``recognize(node, override)`` it answers the text OCR (actions.EXPOSED_TEXT) with its blocks inside the roi, a
    SURVEY_NODES node with ``nodes``' box for it, an OCR node in ``rows`` with those (text, box) rows, a node in
    ``failed`` with None (the recognition could not run), and the tasks' state and word nodes (TASK_NODES) with a
    miss by default. ``image``: the captured pixels (FakeRecognizer's last_frame), when given."""

    def __init__(self, screen, *, exposed=None, duck=None, word=None, blocks=(), nodes=None, rows=None, failed=(),
                 image=None):
        self.screen, self.exposed, self.duck, self.word, self.blocks = screen, exposed, duck, word, list(blocks)
        self.nodes, self.rows, self.failed, self.image, self.rois = dict(nodes or {}), dict(rows or {}), set(failed), \
            image, []

    def __call__(self, node, override=None):
        from types import SimpleNamespace
        a = probe._android().actions
        # The probe-only survey recognitions are no pipeline nodes: read by name they would fail on the device.
        if node in probe.SURVEY_OCR:
            raise AssertionError(f"{node} is no pipeline node")
        # SURVEY_OCR_BASE with a SURVEY_OCR entry's roi and expected answers as that entry's name.
        survey = next((name for name, entry in probe.SURVEY_OCR.items()
                       if node == probe.SURVEY_OCR_BASE and override == entry), None)
        if survey is not None:
            node, override = survey, None
        if node in self.failed:
            return None
        if node == probe._android().pages.FORBIDDEN and override and "roi" in override:
            self.rois.append(list(override["roi"]))  # a guard read limited to a region (the 乐园构想 target's)
        if node == probe._android().pages.FORBIDDEN and node not in self.rows:
            # the shared forbidden words read anywhere on the frame (the guards themselves are patched to frame.word)
            rows = [SimpleNamespace(text=self.word, box=[900, 600, 120, 40])] if self.word else []
            return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                                   best_result=rows[0] if rows else None)
        if node == a.PAGE_TITLE and node not in self.rows:
            # the page title read beneath a layer (foreign_layer's ``over``): a page's own title, else nothing
            title = self.screen.title if self.screen.kind == "page" else ""
            rows = [SimpleNamespace(text=title, box=[94, 25, 140, 33])] if title else []
            return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                                   best_result=rows[0] if rows else None)
        if node in self.rows:
            rows = [SimpleNamespace(text=text, box=list(box)) for text, box in self.rows[node]]
            return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                                   best_result=rows[0] if rows else None)
        # also the quit and modal vetoes and the 重复登录 header confirm_shortcut runs on a shortcut's confirming frame
        # (a miss by default)
        if node in self.nodes or node in probe.SURVEY_NODES or node in task_nodes() \
                or node in (a.QUIT_TITLE, a.QUIT_CANCEL, a.MODAL_CLOSE, a.DUPLICATE_LOGIN):
            box = self.nodes.get(node)
            return SimpleNamespace(hit=box is not None, box=box, best_result=None)
        if node != probe._android().actions.EXPOSED_TEXT:
            raise AssertionError(f"unexpected recognition {node}")
        x, y, w, h = override["roi"]
        self.rois.append([x, y, w, h])
        rows = [SimpleNamespace(text=text, box=box) for text, box in self.blocks
                if x <= box[0] and y <= box[1] and box[0] + box[2] <= x + w and box[1] + box[3] <= y + h]
        return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                               best_result=rows[0] if rows else None)


def task_nodes():
    """The nodes the survey targets' task checks read besides the targets (probe.survey_check)."""
    m = probe._android()
    return (m.redeem.ROW_LABEL, m.redeem.IMAGE_CONTENT, m.dig.DIG_WORDS, m.reward_layer.LAYER_TITLE, m.reward_layer.LAYER_HINT,
            m.dig.QUEUE_HEADER, m.dig.QUEUE_COUNT, m.actions.BACK_ARROW, m.dig.HARVEST_LIKE, probe.DIG_GATHER_CONFIRM,
            probe.DIG_AGAIN, m.actions.REDEEM_TITLE)


class FakeRecognizer:
    def __init__(self, frames):
        self.frames, self.last_frame, self.judged = list(frames), None, 0

    def on_one_frame(self, function):
        frame = self.frames.pop(0)
        self.judged += 1
        self.last_frame = frame.image if getattr(frame, "image", None) is not None else \
            np.full((720, 1280, 3), self.judged, np.uint8)
        return function(frame)


SHOP_POINT = [797, 40]  # a shortcut's target: the point above its label
DUCK = [30, 20, 54, 54]
SECRET = "秘密文字"  # OCR text a fake frame reads: it must never reach a record, the input log or the output
TASK_TAB = [20, 310, 100, 30]  # 旅行任务 on the 奇迹之旅 page
# The survey targets' boxes on the saved frames (redeem.py, dig.py): the gear, the 其他 tab, the 兑换码 row's label and
# its 使用 (the section header 「兑换码」 58 px above), the 兑换奖励 modal's ✕, the menu's 「美鸭梨挖掘」 entry.
GEAR, OTHER_TAB = [610, 645, 46, 46], [82, 600, 55, 32]
ROW_LABEL, ROW_USE, ROW_HEADER = [289, 571, 77, 33], [949, 569, 79, 34], [289, 513, 77, 33]
MODAL_X, DIG_ENTRY = [929, 177, 36, 36], [326, 347, 108, 25]
# The dig page with finished digs (p7 survey frames): 「一键收获」's label as OCR reads it (「键收获」), the 挖掘 button's
# label. The choice modal (never seen on Android): 确认收获 left of 再次挖掘 on one row, as on PC.
HARVEST_LABEL, DIG_BUTTON = [1166, 661, 83, 35], [797, 639, 73, 39]
CHOICE_CONFIRM, CHOICE_AGAIN = [437, 557, 132, 40], [708, 559, 132, 38]  # device slot 1, 2026-12-05 21:46
CHOICE_TITLE = ("挖掘产出", [568, 165, 138, 40])
REALM_CANCEL_BOX, REALM_CONFIRM_BOX = [440, 520, 120, 40], [720, 520, 120, 40]
REALM_LABEL_BOX = [700, 640, 110, 30]


class _FrozenDatetime(dt.datetime):
    """datetime with now() fixed at 2027-02-02 02:02:02.222 local time (no digit run of the tests' OCR sentinels)."""

    @classmethod
    def now(cls, tz=None):
        fixed = dt.datetime(2027, 2, 2, 2, 2, 2, 222000)
        return fixed if tz is None else fixed.astimezone(tz)


FROZEN_DT = SimpleNamespace(**{**vars(dt), "datetime": _FrozenDatetime})


class GuardedTapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log_path, self.out = self.root / "log.jsonl", self.root / "out"
        m = probe._android()
        self.actions, self.pages = m.actions, m.pages
        self.real_guards = (m.pages.forbidden_word_near, m.pages._forbidden_near)
        self.marker = self.root / "marker.json"
        patches = [
            mock.patch.object(m.actions, "read_screen", side_effect=lambda frame: frame.screen),
            mock.patch.object(m.actions, "locate_shortcut", side_effect=lambda frame, label: (SHOP_POINT, 797)),
            mock.patch.object(m.actions, "shortcut_exposed",
                              side_effect=lambda frame, action, x: frame.exposed or (list(SHOP_POINT), None)),
            mock.patch.object(m.actions, "top_banner", side_effect=lambda frame: ""),  # confirm_shortcut's banner check
            mock.patch.object(m.actions, "duck_exposed", side_effect=lambda frame, duck: (None, frame.duck) if frame.duck
                              else ([duck[0] + (duck[2] - 1) // 2, duck[1] + (duck[3] - 1) // 2], None)),
            mock.patch.object(m.pages, "forbidden_word_near", side_effect=lambda frame, target: frame.word),
            mock.patch.object(m.pages, "_forbidden_near", side_effect=lambda frame, box, allowed=None: frame.word),
            mock.patch("probe_taps.RELEASE_PAUSE_S", 0),
            # A fixed wall clock: the tool writes the time into frame names and records, and the no-OCR-text checks
            # look for short numbers ("100", "1050") that a real time of day can contain (Windows CI, 10:06 UTC).
            mock.patch.object(probe, "dt", FROZEN_DT), mock.patch("probe_taps.dt", FROZEN_DT),
            mock.patch("probe_taps.TOUCH_MARKER", self.marker),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def hud(self, **kwargs):
        return FakeFrame(self.actions.Screen("hud", {"duck": list(DUCK)}), **kwargs)

    def page(self, title="奇迹之旅", back=(37, 22, 40, 40), **kwargs):
        return FakeFrame(self.actions.Screen("page", {"back": list(back)}, title=title), **kwargs)

    def run_tap(self, argv, spec, frames, readings, recognizer=None, **controller):
        controller = TouchController(readings, **controller)
        device = probe.Device(controller, probe.InputLog(self.log_path, "survey test"))
        device.serial = "127.0.0.1:5555"
        self.controller, self.recognizer = controller, (recognizer or FakeRecognizer)(frames)
        args = probe.build_parser().parse_args(argv + ["--purpose", "survey test", "--out", str(self.out),
                                                       "--after-ms", "0"])
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                return probe.guarded_tap(device, self.recognizer, args, spec)
        finally:
            self.stdout, self.stderr = stdout.getvalue(), stderr.getvalue()
            lines = (self.out / probe.ATTEMPTS_FILE).read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)  # one record per attempt
            self.record = json.loads(lines[0])

    def hudtap(self, frames, readings=READINGS, action="shop", **controller):
        return self.run_tap(["hudtap", action], probe.HudTap(action), frames, readings, **controller)

    def pagetap(self, frames, extra, readings=READINGS, title="奇迹之旅"):
        argv = ["pagetap", "--title", title, *extra]
        args = probe.build_parser().parse_args(argv + ["--purpose", "t", "--out", "x"])
        spec = probe.PageTap(args.title, args.back, args.text, args.roi, args.node)
        return self.run_tap(argv, spec, frames, readings)

    def clicks(self):
        return [event for event in self.controller.events if event[0] in ("click", "down", "up", "swipe")]

    def log_text(self):
        return self.log_path.read_text(encoding="utf-8") if self.log_path.exists() else ""

    def assert_no_ocr_text(self, *texts):
        written = self.stdout + self.stderr + self.log_text() + (self.out / probe.ATTEMPTS_FILE).read_text("utf-8")
        for text in (SECRET, *texts):
            self.assertNotIn(text, written)

    # -- hudtap

    def test_hudtap_refuses_when_the_deciding_frame_is_not_the_hud(self):
        unknown = FakeFrame(self.actions.Screen("unknown", reason="认不出当前画面"))
        status = self.hudtap([unknown, self.hud()])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.recognizer.judged, 1)  # no confirming frame either
        self.assertEqual((self.record["refused_at"], self.record["screens"]), ("decide", ["unknown"]))
        self.assertTrue((self.out / self.record["frames"]["decide"]).is_file())  # the refusing frame is kept
        self.assertTrue(json.loads(self.log_text().splitlines()[-1])["refused"])
        self.assertIn("not the HUD", self.stderr)

    def test_hudtap_refuses_when_the_control_is_exposed_on_the_deciding_frame_only(self):
        for action, refused in (("shop", self.hud(exposed=(None, "「商城」的图标被压暗了"))),
                                ("menu", self.hud(duck="鸭子图标被压暗了"))):
            with self.subTest(action=action):
                self.out = self.root / action
                status = self.hudtap([self.hud(), refused], action=action)
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual((self.record["refused_at"], self.record["screens"]), ("confirm", ["hud", "hud"]))
                self.assertEqual(set(self.record["frames"]), {"decide", "confirm"})
                self.assertIn("not exposed", self.record["outcome"])

    def test_hudtap_refuses_a_forbidden_word_on_the_confirming_frame(self):
        status = self.hudtap([self.hud(), self.hud(word=f"¥6 {SECRET}")])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["guard"], [None, "¥"])  # the word's label, not the line it was read in
        self.assertEqual(self.record["refused_at"], "confirm")
        self.assert_no_ocr_text("¥6")

    def test_hudtap_refuses_unless_every_reading_shows_nothing_held_and_no_new_input(self):
        cases = {"held before deciding": ([touch_dump(held=True)], "before_decide", 0),
                 "unreadable before deciding": (["no reading"], "before_decide", 0),
                 "no boot id": ([touch_dump(boot="not a boot id")], "before_decide", 0),
                 "held before confirming": ([FREE, touch_dump(held=True)], "before_confirm", 1),
                 "input while deciding": ([FREE, LIFTED], "before_confirm", 1),
                 "held before the tap": ([FREE, FREE, touch_dump(held=True)], "before_tap", 2),
                 "input while confirming": ([FREE, FREE, LIFTED], "before_tap", 2),
                 "another boot": ([FREE, FREE, touch_dump(boot=BOOT.replace("0f", "1f"))], "before_tap", 2)}
        for name, (readings, stage, frames) in cases.items():
            with self.subTest(name):
                self.out = self.root / name
                status = self.hudtap([self.hud(), self.hud()], readings=readings)
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual(self.record["refused_at"], stage)
                self.assertEqual(self.recognizer.judged, frames)  # no capture after a reading that refused
                if not frames:
                    self.assertIn("frames_note", self.record)

    def test_an_unconfirmed_lift_gets_an_explicit_up_then_the_marker(self):
        for name, after in (("no new UP", FREE), ("contact held", touch_dump(held=True, events=HELD_AFTER))):
            with self.subTest(name):
                self.out = self.root / name
                self.marker.unlink(missing_ok=True)
                status = self.hudtap([self.hud(), self.hud()], readings=[FREE, FREE, FREE, after])
                self.assertEqual(status, probe.STATUS_UNCONFIRMED)
                self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])  # the explicit UP
                self.assertEqual(self.controller.reads, 3 + 2 * probe.RELEASE_READS)  # read again after it
                self.assertEqual((self.record["touch"]["released_after"], self.record["touch"]["explicit_up"]),
                                 (False, True))
                self.assertNotIn("after", self.record["frames"])  # no capture while a contact may be down
                self.assertNotIn(("screencap",), self.controller.events)
                self.assertIn("touch marker written", self.record["outcome"])
                marker = json.loads(self.marker.read_text(encoding="utf-8"))
                self.assertEqual(marker["serial"], "127.0.0.1:5555")
                self.assertEqual(set(marker), {"serial", "time", "reason"})

    def test_an_explicit_up_that_the_device_confirms_resolves_the_tap(self):
        held = touch_dump(held=True, events=HELD_AFTER)
        readings = [FREE, FREE, FREE] + [held] * probe.RELEASE_READS + [touch_dump(events=HELD_AFTER + (("UP", 2100),))]
        status = self.hudtap([self.hud(), self.hud()], readings=readings)
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertTrue(self.record["touch"]["explicit_up"] and self.record["touch"]["released_after"])
        self.assertFalse(self.marker.exists())

    def test_hudtap_failed_tap_is_still_released(self):
        status = self.hudtap([self.hud(), self.hud()], fail={"click"})
        self.assertEqual(status, probe.STATUS_UNCONFIRMED)
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertIn("the tap failed", self.record["outcome"])

    def test_an_interrupted_tap_is_released_and_its_lift_read_from_the_device(self):
        with self.assertRaises(KeyboardInterrupt):
            self.hudtap([self.hud(), self.hud()], interrupt={"click"})
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertEqual(self.controller.reads, 4)  # the device was read in the cleanup path
        self.assertIn("interrupted after sending: lift confirmed", self.record["outcome"])

    def test_an_unwritable_input_log_sends_nothing(self):
        device = probe.Device(TouchController(READINGS), probe.InputLog(self.root / "missing" / "log.jsonl", "t"))
        with mock.patch.object(device.log, "write", side_effect=OSError("disk full")), self.assertRaises(OSError):
            device.tap(1, 2)
        self.assertEqual(device.controller.events, [])  # neither the click nor an unlogged UP
        self.assertEqual(device.held, set())

    def test_hudtap_success_taps_the_confirmed_point_and_records_no_ocr_text(self):
        status = self.hudtap([self.hud(), self.hud()], action="menu")
        self.assertEqual(status, 0, self.stderr)
        point = [DUCK[0] + (DUCK[2] - 1) // 2, DUCK[1] + (DUCK[3] - 1) // 2]  # touch_point of the duck's box
        self.assertEqual(self.clicks(), [("click", *point, 0)])
        record = self.record
        self.assertEqual((record["command"], record["args"], record["purpose"]),
                         ("hudtap", {"action": "menu"}, "survey test"))
        self.assertEqual((record["screens"], record["guard"], record["target"], record["point"]),
                         (["hud", "hud"], [None, None], point, point))
        self.assertEqual(record["touch"], {"before_decide": "none", "before_confirm": "none", "before_tap": "none",
                                           "after": "none", "released_after": True, "same_boot": True,
                                           "explicit_up": False, "release_failed": [], "interrupted": False})
        self.assertEqual(set(record["frames"]), {"decide", "confirm", "after"})
        for name in record["frames"].values():
            self.assertTrue((self.out / name).is_file())
        self.assertNotIn("1050", json.dumps(record))  # no raw event times either
        log = [json.loads(line) for line in self.log_text().splitlines()]
        self.assertEqual([(r["command"], r.get("phase")) for r in log],
                         [("tap", "sending"), ("tap", "done"), ("hudtap", None)])
        self.assertTrue(all(r["purpose"] == "survey test" for r in log))
        self.assertTrue(log[-1]["ok"])
        self.assert_no_ocr_text()

    def test_a_late_confirming_capture_cannot_extend_the_deadline(self):
        class Late(FakeRecognizer):
            def on_one_frame(self, function):
                if self.judged == 1:
                    time.sleep(.3)  # the confirming capture is delivered late (the deadline runs from its request)
                return super().on_one_frame(function)
        with mock.patch.object(probe, "CONFIRM_DEADLINE_S", .2):
            status = self.run_tap(["hudtap", "shop"], probe.HudTap("shop"), [self.hud(), self.hud()], READINGS,
                                  recognizer=Late)
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "deadline"))
        self.assertEqual(self.clicks(), [])
        # past the 200 ms deadline (not ">= 300": Windows' monotonic clock ticks every ~15.6 ms, so the 300 ms sleep
        # can read as a little less)
        self.assertGreater(self.record["confirm_to_send_ms"], 200)
        self.assertFalse(self.marker.exists())  # nothing was sent: the marker reserved for the tap is gone

    def test_the_marker_is_on_disk_from_before_the_tap_until_the_lift_is_confirmed(self):
        self.assertEqual(self.hudtap([self.hud(), self.hud()]), 0, self.stderr)
        self.assertEqual(self.controller.marker_at_click, [True])
        self.assertFalse(self.marker.exists())
        # a marker already there (another process, or a crash): nothing is sent
        self.marker.write_text("{}", encoding="utf-8")
        self.out = self.root / "held marker"
        status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "tap"))
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "{}")

    def test_an_interruption_during_the_lift_check_still_recovers_and_keeps_the_marker(self):
        held = touch_dump(held=True, events=HELD_AFTER)

        def interrupt():
            raise KeyboardInterrupt
        lifted = touch_dump(events=HELD_AFTER + (("UP", 2100),))
        for name, rest in (("still held", held), ("lifted after the UP", lifted)):
            with self.subTest(name):
                self.out = self.root / name
                self.marker.unlink(missing_ok=True)
                with self.assertRaises(KeyboardInterrupt):
                    self.hudtap([self.hud(), self.hud()], readings=[FREE, FREE, FREE, held, interrupt, rest])
                self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])  # the explicit UP still sent
                self.assertTrue(self.record["touch"]["interrupted"])
                self.assertEqual(self.marker.exists(), name == "still held")
                self.assertEqual(self.record["touch"]["released_after"], name != "still held")
                self.assertTrue(self.record["outcome"].startswith("interrupted after sending"))

    def test_sigterm_during_the_recovery_is_deferred_until_it_is_done(self):
        held = touch_dump(held=True, events=HELD_AFTER)

        def terminate():
            signal.raise_signal(signal.SIGTERM)  # as `timeout` sends it, in the middle of the release poll
            return held
        with probe.terminate_as_interrupt(), self.assertRaises(probe.Terminated):
            self.hudtap([self.hud(), self.hud()], readings=[FREE, FREE, FREE, terminate, held])
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertEqual(self.controller.reads, 3 + 2 * probe.RELEASE_READS)  # every read of the recovery ran
        self.assertTrue(self.marker.exists())
        self.assertTrue(self.record["touch"]["interrupted"])

    def test_sigterm_is_an_interrupt_while_the_probe_runs(self):
        before = signal.getsignal(signal.SIGTERM)
        with self.assertRaises(KeyboardInterrupt), probe.terminate_as_interrupt():
            signal.raise_signal(signal.SIGTERM)
            time.sleep(1)  # not reached
        self.assertIs(signal.getsignal(signal.SIGTERM), before)
        self.assertTrue(issubclass(probe.Terminated, KeyboardInterrupt))

    def test_reco_never_prints_a_uid_shaped_number(self):
        result = {"node": "MaaNikki_Android_DigWords", "hit": False, "detail": {"all": [{"text": "UID123456789"},
                                                                                         {"text": "１２３４５６７８９"}]}}
        out = io.StringIO()
        with mock.patch.object(probe, "frame_controller"), mock.patch.object(probe, "Recognizer") as recognizer, \
                contextlib.redirect_stdout(out):
            recognizer.return_value.run_many.return_value = [result]
            args = probe.build_parser().parse_args(["reco", "MaaNikki_Android_DigWords", "--frame", "f.png"])
            self.assertEqual(args.func(args), 0)
        self.assertNotIn("123456789", out.getvalue())
        self.assertNotIn("１２３４５６７８９", out.getvalue())
        self.assertIn("UID#", out.getvalue())
        self.assertEqual(probe.uid_masked("1234567 (4/4) 12345678"), "1234567 (4/4) #")

    def test_a_missing_after_frame_is_a_failure(self):
        with mock.patch.object(probe, "save_frame", side_effect=lambda out, name, frame:
                               None if name.endswith("after") else f"{name}.png"):
            status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual(status, probe.STATUS_NO_AFTER_FRAME)
        self.assertIn("after frame missing", self.record["outcome"])

    def test_a_deciding_frame_that_cannot_be_saved_refuses(self):
        with mock.patch.object(probe, "save_frame", return_value=None):
            status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "decide"))
        self.assertEqual(self.clicks(), [])

    def test_nothing_is_sent_past_the_confirmation_deadline(self):
        with mock.patch.object(probe, "CONFIRM_DEADLINE_S", -1):  # any wait is past it
            status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["refused_at"], "deadline")
        log = [json.loads(line) for line in self.log_text().splitlines()]
        self.assertEqual([r.get("phase") for r in log if r["command"] == "tap"], ["sending", "cancelled"])
        self.out = self.root / "in time"
        self.assertEqual(self.hudtap([self.hud(), self.hud()]), 0, self.stderr)
        self.assertLessEqual(self.record["confirm_to_send_ms"], probe.CONFIRM_DEADLINE_S * 1000)

    def test_the_deadline_is_checked_after_the_final_focus_query(self):
        with mock.patch.object(probe, "CONFIRM_DEADLINE_S", .1):
            status = self.hudtap([self.hud(), self.hud()], slow_focus=(.25, 3))  # only Device.tap's own focus query
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "deadline"))
        self.assertEqual(self.clicks(), [])
        self.assertGreaterEqual(self.record["confirm_to_send_ms"], 250)

    def test_bgcheck_sample_opens_and_closes_the_calendar_through_the_guarded_path(self):
        hud = {"hud": True, "quit_dialog": False, "calendar_icon": [940, 47]}
        frames = [self.hud(), self.hud(), self.page(title="奇想日历"), self.page(title="奇想日历")]
        controller = TouchController([FREE, FREE, FREE, FREE, LIFTED,  # the sample's reading, the open
                                      LIFTED, LIFTED, LIFTED, touch_dump(events=OWN_TAP + (("DOWN", 3000), ("UP", 3050)))])
        device = probe.Device(controller, probe.InputLog(self.log_path, "bgcheck test"))
        self.controller, recognizer = controller, FakeRecognizer(frames)
        with mock.patch.object(probe, "hud_state", side_effect=[hud, hud]), \
                mock.patch.object(probe, "mac_window_state", return_value={}), \
                mock.patch.object(probe.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            sample = probe.background_sample(device, recognizer, self.out)
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("click", 37 + 19, 22 + 19, 0)])
        self.assertTrue(sample["tap_ok"] and sample["back_ok"] and sample["calendar_opened"], sample)
        self.assertNotIn("stop", sample)
        records = [json.loads(line) for line in (self.out / probe.ATTEMPTS_FILE).read_text("utf-8").splitlines()]
        self.assertEqual([(r["command"], r["purpose"]) for r in records],
                         [("hudtap", "bgcheck test"), ("pagetap", "bgcheck test")])
        self.assertEqual(records[1]["args"], {"title": probe.CALENDAR_TITLE, "back": True})

    # -- pagetap

    def test_pagetap_refuses_a_title_that_differs_on_the_confirming_frame(self):
        for name, fresh in (("same prefix, other title", self.page(title="奇迹之旅 8/300")),
                            ("another page", self.page(title="其他页面")),
                            ("the HUD", self.hud())):
            with self.subTest(name):
                self.out = self.root / name
                status = self.pagetap([self.page(title="奇迹之旅 7/300"), fresh], ["--back"])
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual((self.record["refused_at"], self.record["title_match"]), ("confirm", [True, False]))
                self.assert_no_ocr_text("7/300", "8/300", "其他页面")

    def test_pagetap_text_takes_only_survey_labels_on_their_pages(self):
        for title, label in (("奇迹之旅", "领取"), ("商城", "旅行任务"), ("奇迹之旅", "一键领取")):
            with self.subTest(label=label), self.assertRaises(probe.ProbeError):
                probe.PageTap(title, False, label)
        for label, titles in probe.SURVEY_LABELS.items():
            if label != probe.RESONANCE_LABEL:  # the orchestrator's one exception (2026-12-10), its own test
                self.assertIsNone(re.search(self.pages.FORBIDDEN_WORDS, label), label)
            if label not in probe.EXCHANGE_LABELS:  # the 共鸣商店 page's survey labels: their own test
                self.assertIsNone(re.search("领取|购买|兑换|充值|抽|补签|一键", label), label)
            for title in titles:
                probe.PageTap(title, False, label)
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("美鸭梨挖掘", False, None, node="MaaNikki_Android_MenuMail")  # only on 美鸭梨

    def test_paradise_entry_is_read_alone_in_the_corner(self):
        label = ("乐园构想", [61, 637, 109, 36])  # where the 3.0 page shows it
        below = ("UID:123456789", [4, 700, 90, 14])  # where the page shows the UID: never read
        icon = ("22", [15, 644, 28, 28])  # the ⇌ icon as OCR reads it
        frames = [self.page(blocks=[label, below, icon]), self.page(blocks=[label, below])]
        status = self.pagetap(frames, ["--text", "乐园构想"])
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 61 + 54, 637 + 17, 0)])
        for frame in frames:  # no read, the forbidden-word guard's included, reaches the corner's UID row (y >= 692)
            self.assertEqual(len(frame.rois), 3)  # the corner's read and the guard's two regions
            for x, y, w, h in frame.rois:
                self.assertFalse(x < probe.UID_CORNER_X and y + h > 692, [x, y, w, h])
        self.assert_no_ocr_text("123456789")
        for word, refused in (("删除", True), (None, False)):  # the guard really runs (frame.word: at [900,600])
            with self.subTest(word=word):
                self.out = self.root / f"guard-{word}"
                near = ("乐园构想", [880, 590, 109, 36])  # pretend the label sits by the word, inside the read
                with mock.patch("probe_taps.PARADISE_READ", [800, 560, 300, 140]), \
                        mock.patch("probe_taps.PARADISE_PLACE", [800, 560, 300, 140]), \
                        mock.patch("probe_taps.PARADISE_ICON", [0, 0, 1, 1]):
                    status = self.pagetap([self.page(blocks=[near], word=word), self.page(blocks=[near], word=word)],
                                          ["--text", "乐园构想"])
                self.assertEqual(status == 0, not refused, self.stderr)
        uid = ("UID:123456789", [4, 664, 90, 14])  # UID-like digits inside the read (the real UID row is below it)
        cases = {
            "a UID in the corner": ([label, uid], [label], "decide"),
            "another label in the corner": ([label, (SECRET, [170, 640, 80, 24])], [label], "decide"),
            "the label read twice": ([label, ("乐园构想", [140, 655, 100, 30])], [label], "decide"),
            "three characters at the icon": ([label, ("123", [15, 644, 28, 28])], [label], "decide"),
            "the icon read beyond its place": ([label, ("22", [90, 650, 28, 28])], [label], "decide"),
            "two icon blocks": ([label, ("2", [8, 644, 14, 28]), ("2", [50, 650, 14, 28])], [label], "decide"),
            "outside upstream's place": ([("乐园构想", [10, 617, 92, 24])], [label], "decide"),
            "gone on the confirming frame": ([label], [], "confirm"),
            "a UID on the confirming frame": ([label], [label, uid], "confirm"),
        }
        for name, (first, second, stage) in cases.items():
            with self.subTest(name):
                self.out = self.root / name
                status = self.pagetap([self.page(blocks=first), self.page(blocks=second)], ["--text", "乐园构想"])
                self.assert_refused(status, stage)
                self.assert_no_ocr_text("123456789", "UID")
                if "UID" in name or "another label" in name or "icon" in name and "two" not in name:
                    self.assertIn("text other than the 乐园构想 label", self.record["outcome"])
        for title in ("奇迹之旅 7/300", "乐园构想"):  # only on the page titled exactly 奇迹之旅
            with self.subTest(title=title):
                self.out = self.root / title
                status = self.pagetap([self.page(title=title, blocks=[label]), self.page(title=title, blocks=[label])],
                                      ["--text", "乐园构想"], title="奇迹之旅")
                self.assert_refused(status, "decide")
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("奇迹之旅", False, "乐园构想", roi=[0, 600, 300, 120])
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("美鸭梨", False, "乐园构想")

    def test_paradise_label_counts_raw_reads_below_the_threshold(self):
        from types import SimpleNamespace
        a = probe._android().actions
        hit = SimpleNamespace(text="乐园构想", box=[61, 637, 109, 36])

        def recognize(raw):
            return lambda node, override=None: SimpleNamespace(
                hit=True, box=hit.box, best_result=hit, filtered_results=[hit], all_results=[hit, *raw])
        self.assertEqual(probe.paradise_label(recognize([]))[0], hit.box)
        faint_label = lambda node, override=None: SimpleNamespace(  # noqa: E731 - the label only below the threshold
            hit=False, box=None, best_result=None, filtered_results=[], all_results=[hit])
        self.assertIsNone(probe.paradise_label(faint_label)[0])
        faint_uid = SimpleNamespace(text="UID:123456789", box=[2, 672, 88, 12], score=.2)
        box, why = probe.paradise_label(recognize([faint_uid]))
        self.assertIsNone(box)
        self.assertNotIn("1234", why)
        self.assertEqual(probe.paradise_label(lambda node, override=None: None)[0], None)
        self.assertEqual(a.EXPOSED_TEXT, probe.SURVEY_OCR_BASE)

    def test_pagetap_refuses_a_label_that_is_not_unique_on_the_whole_frame(self):
        twice = [("旅行任务", TASK_TAB), ("旅行 任务", [900, 300, 90, 30]), (SECRET, [100, 100, 80, 30])]
        for name, extra in (("whole frame", []), ("roi around one", ["--roi", "0,280,200,80"])):
            with self.subTest(name):
                self.out = self.root / name
                status = self.pagetap([self.page(blocks=twice), self.page(blocks=twice)], ["--text", "旅行任务", *extra])
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual(self.record["refused_at"], "decide")
                self.assertIn("2 times", self.record["outcome"])
                self.assert_no_ocr_text()

    def test_pagetap_refuses_a_label_outside_the_roi(self):
        blocks = [("旅行任务", TASK_TAB)]
        status = self.pagetap([self.page(blocks=blocks), self.page(blocks=blocks)],
                              ["--text", "旅行任务", "--roi", "600,0,600,400"])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertIn("outside --roi", self.record["outcome"])

    def test_pagetap_refuses_a_label_that_moved_beyond_the_tolerance(self):
        first = self.page(blocks=[("旅行任务", TASK_TAB)])
        moved = self.page(blocks=[("旅行任务", [TASK_TAB[0] + self.actions.CONFIRM_TOLERANCE + 2, *TASK_TAB[1:]])])
        status = self.pagetap([first, moved], ["--text", "旅行任务"])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["refused_at"], "confirm")
        self.assertIn("moved", self.record["outcome"])

    def test_pagetap_taps_the_unique_label_and_never_reads_the_uid_corner(self):
        blocks = [("旅行任务", TASK_TAB), (SECRET, [100, 100, 80, 30])]
        frames = [self.page(title="奇迹之旅 7/300", blocks=blocks), self.page(title="奇迹之旅 7/300", blocks=blocks)]
        status = self.pagetap(frames, ["--text", "旅行任务"])
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", TASK_TAB[0] + 49, TASK_TAB[1] + 14, 0)])
        for frame in frames:
            self.assertTrue(frame.rois)
            for x, y, w, h in frame.rois:
                self.assertFalse(x < probe.UID_CORNER_X and y + h > probe.UID_CORNER_Y + 1, (x, y, w, h))
        self.assertEqual(self.record["args"], {"title": "奇迹之旅", "back": False, "text": "旅行任务", "roi": None})
        self.assert_no_ocr_text("7/300")

    def test_pagetap_node_on_its_exact_page(self):
        box = [480, 610, 60, 60]
        menu = {"MaaNikki_Android_MenuMail": box}
        status = self.pagetap([self.page(title="美鸭梨", nodes=menu), self.page(title="美鸭梨", nodes=menu)],
                              ["--node", "MaaNikki_Android_MenuMail"], title="美鸭梨")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 480 + 29, 610 + 29, 0)])
        self.out = self.root / "prefix"
        status = self.pagetap([self.page(title="美鸭梨挖掘", nodes=menu), self.page(title="美鸭梨挖掘", nodes=menu)],
                              ["--node", "MaaNikki_Android_MenuMail"], title="美鸭梨")
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "decide"))

    # -- the 兑换码 and 美鸭梨挖掘 survey targets

    def survey_targets(self):
        """Each new SURVEY_NODES target as (node, title, make, box): ``make(**kwargs)`` a frame of its screen as the
        task code taps it there (saved-frame boxes, redeem.py and dig.py)."""
        m = probe._android()
        redeem, dig = m.redeem, m.dig
        image = [270, 80, 100, 30]  # 「基础设置」

        def row(**kwargs):
            rows = {redeem.ROW_USE: [("使用", ROW_USE)], redeem.ROW_LABEL: [("兑换码", ROW_HEADER), ("兑换码", ROW_LABEL)]}
            return self.page(title="设置", rows={**rows, **kwargs.pop("rows", {})}, **kwargs)
        return (
            (redeem.MENU_SETTINGS, "美鸭梨", lambda **kw: self.page(title="美鸭梨", nodes={redeem.MENU_SETTINGS: GEAR}, **kw),
             GEAR),
            (redeem.OTHER_TAB, "设置", lambda **kw: self.page(
                title="设置", nodes={redeem.OTHER_TAB: OTHER_TAB, redeem.IMAGE_CONTENT: image, **kw.pop("nodes", {})},
                **kw), OTHER_TAB),
            (redeem.ROW_USE, "设置", row, ROW_USE),
            (m.actions.MODAL_CLOSE, "兑换奖励", lambda **kw: self.modal(**kw), MODAL_X),
            (dig.MENU_DIG, "美鸭梨", lambda **kw: self.page(title="美鸭梨", nodes={dig.MENU_DIG: DIG_ENTRY}, **kw),
             DIG_ENTRY),
        )

    def modal(self, **kwargs):
        nodes = {self.actions.MODAL_CLOSE: MODAL_X, **kwargs.pop("nodes", {})}
        return FakeFrame(self.actions.Screen("modal", {"close": list(MODAL_X)}, title="兑换奖励"), nodes=nodes, **kwargs)

    def node_tap(self, frames, node, title, name):
        self.out = self.root / name
        return self.pagetap(frames, ["--node", node], title=title)

    def assert_refused(self, status, stage, guard=None):
        self.assertEqual(status, probe.STATUS_REFUSED, self.stderr)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["refused_at"], stage)
        if guard is not None:
            self.assertEqual(self.record["guard"][-1], guard)

    def test_pagetap_nodes_are_the_tasks_own_each_only_on_its_screen(self):
        m = probe._android()
        redeem, dig = m.redeem, m.dig
        self.assertEqual(probe.SURVEY_NODES, {
            "MaaNikki_Android_MenuMail": "美鸭梨", redeem.MENU_SETTINGS: redeem.MENU, redeem.OTHER_TAB: redeem.SETTINGS,
            redeem.ROW_USE: redeem.SETTINGS, m.actions.MODAL_CLOSE: redeem.MODAL, dig.MENU_DIG: dig.MENU,
            probe.DIG_HARVEST_ALL: dig.DIG, probe.CROWN_SUMMIT_TAB: "奇迹之冠", probe.CROWN_AWARD_ICON: "奇迹之冠",
            probe.LOOKBOOK_LIKE: "星绘图册"})
        self.assertEqual(probe.SURVEY_MODALS, {m.actions.MODAL_CLOSE})
        titles = ("美鸭梨", "设置", "兑换奖励", "美鸭梨挖掘", "设置 其他", "奇迹之旅")
        for node, title in probe.SURVEY_NODES.items():
            probe.PageTap(title, False, None, node=node)
            for other in titles:
                if other != title:
                    with self.subTest(node=node, title=other), self.assertRaises(probe.ProbeError):
                        probe.PageTap(other, False, None, node=node)
        never = (redeem.USE, redeem.FIELD, redeem.CLEAR, redeem.PLACEHOLDER, redeem.BANNER, redeem.ROW_LABEL,
                 redeem.IMAGE_CONTENT, dig.QUEUE_HEADER, dig.QUEUE_COUNT, dig.DIG_WORDS, dig.HARVEST_LIKE,
                 m.actions.BACK_ARROW, m.actions.QUIT_CANCEL, probe.DIG_GATHER_CONFIRM, probe.DIG_AGAIN)
        for node in never:
            for title in titles:
                with self.subTest(node=node, title=title), self.assertRaises(probe.ProbeError):
                    probe.PageTap(title, False, None, node=node)
        help_text = probe.build_parser()._subparsers._group_actions[0].choices["pagetap"].format_help()
        for node in probe.SURVEY_NODES:
            self.assertIn(node, re.sub(r"\s", "", help_text))

    def test_pagetap_survey_targets_tap_on_their_screen(self):
        for node, title, make, (x, y, w, h) in self.survey_targets():
            with self.subTest(node):
                status = self.node_tap([make(), make()], node, title, node)
                self.assertEqual(status, 0, self.stderr)
                self.assertEqual(self.clicks(), [("click", x + (w - 1) // 2, y + (h - 1) // 2, 0)])
                self.assertEqual((self.record["args"]["node"], self.record["guard"]), (node, [None, None]))

    def test_pagetap_survey_targets_refused_on_another_screen(self):
        wrong = {"美鸭梨": "美鸭梨挖掘", "设置": "设置 控制"}
        for node, title, make, box in self.survey_targets():
            if title in wrong:
                other = self.page(title=wrong[title], nodes={node: box})
            else:  # the modal's close mark on a page titled like the modal
                other = self.page(title=title, nodes={node: box})
            for stage, frames in (("decide", [other, make()]), ("confirm", [make(), other])):
                with self.subTest(node=node, stage=stage):
                    self.assert_refused(self.node_tap(frames, node, title, f"{node}-{stage}"), stage)
                    self.assertFalse(self.record["title_match"][-1])
                    self.assert_no_ocr_text(wrong.get(title, title) if title in wrong else "控制")

    def test_pagetap_survey_targets_refused_by_a_forbidden_word_on_either_frame(self):
        for node, title, make, _box in self.survey_targets():
            for stage in ("decide", "confirm"):
                frames = [make(word=f"{SECRET}删除") if stage == "decide" else make(),
                          make(word=f"{SECRET}删除") if stage == "confirm" else make()]
                with self.subTest(node=node, stage=stage):
                    self.assert_refused(self.node_tap(frames, node, title, f"{node}-{stage}"), stage, "删除")
                    self.assert_no_ocr_text()

    def dig_page(self, title="美鸭梨挖掘", **kw):
        """The dig page as dig.dig_ready reads it: the 「挖掘队列」 header and its counter (saved-frame boxes)."""
        dig = probe._android().dig
        rows = {dig.QUEUE_HEADER: [("挖掘队列", [1153, 88, 80, 19])], dig.QUEUE_COUNT: [("(0/4)", [1162, 107, 62, 23])]}
        return self.page(title=title, rows={**rows, **kw.pop("rows", {})}, **kw)

    def test_dig_guard_on_the_dig_entry_and_both_back_arrows_of_the_dig_path(self):
        dig, reward_layer = probe._android().dig, probe._android().reward_layer
        near_entry = [DIG_ENTRY[0], DIG_ENTRY[1] + DIG_ENTRY[3] + 30, 90, 30]  # 30 px below: inside the margin
        near_back = [90, 25, 80, 30]
        far = [797, 639, 73, 39]  # the dig button's row on the saved frame

        def entry(**kw):
            return self.page(title="美鸭梨", nodes={dig.MENU_DIG: DIG_ENTRY, **kw.pop("nodes", {})}, **kw)

        def menu(**kw):
            return self.page(title="美鸭梨", **kw)
        cases = (("entry", ["--node", dig.MENU_DIG], "美鸭梨", entry, near_entry),
                 ("dig back", ["--back"], "美鸭梨挖掘", self.dig_page, near_back),
                 ("dig back by prefix", ["--back"], "美鸭梨", self.dig_page, near_back),
                 ("menu back", ["--back"], "美鸭梨", menu, near_back))
        for name, extra, title, make, near in cases:
            for word in ("再次挖掘", "领取"):
                for stage in ("decide", "confirm"):
                    words = {dig.DIG_WORDS: [(word, near)]}
                    frames = [make(rows=words) if stage == "decide" else make(),
                              make(rows=words) if stage == "confirm" else make()]
                    with self.subTest(name=name, word=word, stage=stage):
                        self.out = self.root / f"{name}-{word}-{stage}"
                        self.assert_refused(self.pagetap(frames, extra, title=title), stage, probe.DIG_GUARD)
                        self.assert_no_ocr_text(word)
            with self.subTest(name=name, case="unchecked"):
                self.out = self.root / f"{name}-unchecked"
                status = self.pagetap([make(failed={dig.DIG_WORDS}), make()], extra, title=title)
                self.assert_refused(status, "decide", "unchecked")
            for layer in (reward_layer.LAYER_TITLE, reward_layer.LAYER_HINT):
                for stage in ("decide", "confirm"):
                    layered = make(nodes={layer: [560, 180, 160, 40]})
                    frames = [layered, make()] if stage == "decide" else [make(), layered]
                    with self.subTest(name=name, layer=layer, stage=stage):
                        self.out = self.root / f"{name}-{layer}-{stage}"
                        self.assert_refused(self.pagetap(frames, extra, title=title), stage)
                        self.assertIn("reward layer", self.record["outcome"])
            with self.subTest(name=name, case="far"):
                self.out = self.root / f"{name}-far"
                words = {dig.DIG_WORDS: [("挖掘", far)]}
                self.assertEqual(self.pagetap([make(rows=words), make(rows=words)], extra, title=title), 0, self.stderr)
        # The dig page's back arrow only with its landmarks (dig.dig_ready) on both frames, only titled exactly so.
        for name, bad in (("no header", self.dig_page(rows={dig.QUEUE_HEADER: []})),
                          ("no counter", self.dig_page(rows={dig.QUEUE_COUNT: []})),
                          ("counter unreadable", self.dig_page(rows={dig.QUEUE_COUNT: [("(0/", [1162, 107, 62, 23])]}))):
            for stage, frames in (("decide", [bad, self.dig_page()]), ("confirm", [self.dig_page(), bad])):
                with self.subTest(case=name, stage=stage):
                    self.out = self.root / f"{name}-{stage}"
                    self.assert_refused(self.pagetap(frames, ["--back"], title="美鸭梨挖掘"), stage)
                    self.assertIn("queue header", self.record["outcome"])
        for title in ("美鸭梨", "美鸭梨挖掘"):
            with self.subTest(suffixed=title):
                self.out = self.root / f"suffixed-{title}"
                suffixed = [self.dig_page(title="美鸭梨挖掘 2"), self.dig_page(title="美鸭梨挖掘 2")]
                self.assert_refused(self.pagetap(suffixed, ["--back"], title=title), "decide")
                self.assertIn("not exactly", self.record["outcome"])
        # Pages outside both tasks keep the shared guard only.
        self.out = self.root / "other"
        words = {dig.DIG_WORDS: [("领取", near_back)]}
        frames = [self.page(rows=words), self.page(rows=words)]
        self.assertEqual(self.pagetap(frames, ["--back"]), 0, self.stderr)

    # -- the dig harvest survey: 一键收获, the 确认收获 choice, the reward layer's blank tap

    def harvest_page(self, count="(4/4)", label=HARVEST_LABEL, **kw):
        """The dig page with finished digs as on the saved frames (p7): the 一键收获 label, the queue header and
        counter, the harvest-like text being that label only, the dig words of the page (the 挖掘 button's row far)."""
        dig = probe._android().dig
        rows = {dig.QUEUE_HEADER: [("挖掘队列", [1153, 88, 80, 19])], dig.QUEUE_COUNT: [(count, [1162, 107, 61, 23])],
                dig.HARVEST_LIKE: [("键收获", label)],
                dig.DIG_WORDS: [("！选择物资", [780, 406, 109, 32]), ("挖掘", DIG_BUTTON), ("消耗", [813, 537, 47, 20]),
                                ("小时", [1053, 427, 28, 16]), ("键收获", [label[0], label[1] + 2, label[2], label[3] - 2])]}
        for node, extra in kw.pop("more", {}).items():
            rows[node] = rows.get(node, []) + extra
        rows.update(kw.pop("rows", {}))
        nodes = {probe.DIG_HARVEST_ALL: list(label), **kw.pop("nodes", {})}
        return self.page(title=kw.pop("title", "美鸭梨挖掘"), rows=rows, nodes=nodes, **kw)

    def harvest(self, frames, name):
        self.out = self.root / name
        return self.pagetap(frames, ["--node", probe.DIG_HARVEST_ALL], title="美鸭梨挖掘")

    def test_harvest_all_taps_the_icon_above_its_label(self):
        status = self.harvest([self.harvest_page(), self.harvest_page(label=[1166, 663, 83, 33])], "ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 1197, 636, 0)])  # the round icon's centre on the saved frames
        self.assertEqual((self.record["target"], self.record["point"], self.record["guard"]),
                         ([1197, 636, 1, 1], [1197, 636], [None, None]))
        self.assert_no_ocr_text("键收获", "选择物资")
        self.assertEqual(probe.harvest_aim([1146, 661, 103, 35])[0], [1197, 636, 1, 1])  # 「一键收获」 read whole
        for count in ("(1/4)", "（2／4）", "3/4"):
            with self.subTest(count=count):
                self.assertEqual(self.harvest([self.harvest_page(count), self.harvest_page(count)], count), 0)

    def run_refusals(self, make, run, cases, words):
        """Each case (name: (make's kwargs, the refusal's fixed reason, or a dict of it by stage, or ("guard", the
        guard label))) refused on the deciding frame and, the other frame plain, on the confirming one: nothing sent,
        no OCR text (``words``) in the output, the input log or the records."""
        for name, (kw, expected) in cases.items():
            for stage in ("decide", "confirm"):
                bad = make(**kw)
                frames = [bad, make()] if stage == "decide" else [make(), bad]
                with self.subTest(case=name, stage=stage):
                    status = run(frames, f"{name}-{stage}")
                    guard = expected[1] if isinstance(expected, tuple) else None
                    self.assert_refused(status, stage, guard)
                    if guard is None:
                        self.assertIn(expected[stage] if isinstance(expected, dict) else expected,
                                      self.record["outcome"])
                    self.assert_no_ocr_text(*words)

    def test_harvest_all_refused_on_either_frame(self):
        dig, reward_layer = probe._android().dig, probe._android().reward_layer
        near = [1100, 650, 40, 30]  # 26 px left of the label: inside the margin
        modal = "harvest-like text besides"
        counter = "does not read a finished or running dig"
        landmarks = "queue header and counter are not read"
        self.run_refusals(self.harvest_page, self.harvest, {
            "再次挖掘 anywhere": (dict(more={dig.HARVEST_LIKE: [("再次挖掘", [700, 500, 120, 40])]}), modal),
            "确认收获 anywhere": (dict(more={dig.HARVEST_LIKE: [("确认收获", [460, 500, 120, 40])]}), modal),
            "领取 anywhere": (dict(more={dig.HARVEST_LIKE: [("领取", [100, 100, 60, 30])]}), modal),
            "counter 0/4": (dict(count="(0/4)"), counter),
            "counter of another queue": (dict(count="(2/3)"), counter),
            "counter unreadable": (dict(count="(4/"), landmarks),
            "no counter": (dict(rows={dig.QUEUE_COUNT: []}), landmarks),
            "no header": (dict(rows={dig.QUEUE_HEADER: []}), landmarks),
            "label twice": (dict(rows={probe.DIG_HARVEST_ALL: [("键收获", HARVEST_LABEL), ("一键收获", [400, 300, 90, 30])]}),
                            "not read exactly once"),
            # on the confirming frame a label outside the region has also moved from the deciding frame's
            "outside the region": (dict(label=[1000, 661, 83, 35]), {"decide": "not where", "confirm": "moved"}),
            "harvest check failed": (dict(failed={dig.HARVEST_LIKE}), "check could not run"),
            "reward layer": (dict(nodes={reward_layer.LAYER_HINT: [569, 640, 140, 19]}), "reward layer"),
            "layer check failed": (dict(failed={reward_layer.LAYER_TITLE}), "reward layer"),
            "another title": (dict(title="美鸭梨挖掘 2"), {"decide": "not the page", "confirm": "not the same page"}),
            "挖掘 within the margin": (dict(rows={dig.DIG_WORDS: [("键收获", HARVEST_LABEL), ("挖掘", near)]}),
                                    ("guard", probe.DIG_GUARD)),
            "加速 over the icon": (dict(more={dig.DIG_WORDS: [("加速", [1180, 600, 40, 20])]}), ("guard", probe.DIG_GUARD)),
            "dig words unchecked": (dict(failed={dig.DIG_WORDS}), ("guard", "unchecked")),
            "forbidden word": (dict(word=f"{SECRET}购买"), ("guard", "购买")),
            # the label's own row only by its exact text and its box (Codex p7-probe-r1, 1)
            "a merged row over the icon": (dict(rows={dig.DIG_WORDS: [("消耗 键收获", [1120, 620, 129, 76])]}),
                                          ("guard", probe.DIG_GUARD)),
            "a merged harvest-like row": (dict(rows={dig.HARVEST_LIKE: [("消耗 键收获", [1120, 620, 129, 76])]}),
                                         "harvest-like text besides"),
            "the label's text on another box": (dict(rows={dig.DIG_WORDS: [("键收获", [1150, 640, 99, 56])]}),
                                                ("guard", probe.DIG_GUARD)),
            "a 消耗 box on the label": (dict(more={dig.DIG_WORDS: [("消耗", [1180, 665, 40, 25])]}),
                                     ("guard", probe.DIG_GUARD)),
        }, ("再次挖掘", "确认收获", "领取", "键收获", "消耗"))
        self.assert_refused(self.harvest([self.harvest_page(), self.harvest_page(label=[1180, 661, 83, 35])], "moved"),
                            "confirm")
        self.assertIn("moved", self.record["outcome"])

    def choice(self, confirm=CHOICE_CONFIRM, again=CHOICE_AGAIN, kind="unknown", title="", **kw):
        """The PC flow's choice modal as it might read on Android: 确认收获 left of 再次挖掘 on one row (``title``: of the
        page read beneath, with kind="page")."""
        dig = probe._android().dig
        rows = {probe.DIG_CHOICE_TEXT: [CHOICE_TITLE] + ([("确认收获", confirm)] if confirm else []),
                probe.DIG_GATHER_CONFIRM: [("确认收获", confirm)] if confirm else [],
                probe.DIG_AGAIN: [("再次挖掘", again)] if again else [],
                dig.DIG_WORDS: [(t, b) for t, b in (("确认收获", confirm), ("再次挖掘", again)) if b]}
        for node, extra in kw.pop("more", {}).items():
            rows[node] = rows.get(node, []) + extra
        rows.update(kw.pop("rows", {}))
        return FakeFrame(self.actions.Screen(kind, {}, title=title), rows=rows, **kw)

    def layertap(self, frames, extra, name, readings=READINGS):
        self.out = self.root / name
        argv = ["layertap", *extra]
        args = probe.build_parser().parse_args(argv + ["--purpose", "t", "--out", "x"])
        mode = ("dig-confirm" if args.dig_confirm else "realm-cancel" if args.realm_cancel
                else "realm-overflow" if args.realm_overflow else "signin" if args.signin else "detail-close" if args.detail_close
                else "crown-x" if args.crown_x else "reward")
        spec = probe.LayerTap(mode, args.point)
        return self.run_tap(argv, spec, frames, readings)

    # -- the daily sign-in screen (lead 32, 2026-12-07: one frame, game 3.0, 05:00:05)

    SIGNIN_ROW = ("点击领取今日奖励", [568, 571, 142, 23])
    SIGNIN_GRAPHIC = ("NNN", [730, 158, 100, 131])  # the large graphic's glyphs as OCR read them

    def signin_frame(self, kind="unknown", blocks=None, nodes=None, **kw):
        """The sign-in screen as the device frame read: the prompt at its place and the graphic's non-CJK glyphs."""
        a = self.actions
        shown = [self.SIGNIN_ROW, self.SIGNIN_GRAPHIC] if blocks is None else blocks
        return FakeFrame(a.Screen(kind, {}), blocks=shown, nodes={a.HUD_DUCK: None, **(nodes or {})}, **kw)

    def test_signin_taps_the_prompt(self):
        status = self.layertap([self.signin_frame(), self.signin_frame()], ["--signin"], "signin ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 568 + 70, 571 + 11, 0)])
        self.assertEqual((self.record["args"], self.record["guard"]), ({"mode": "signin"}, [None, None]))
        self.assert_no_ocr_text("点击领取今日奖励")
        # within the place tolerance on the confirming frame (OCR boxes vary by a few pixels)
        moved = self.signin_frame(blocks=[("点击领取今日奖励", [572, 569, 138, 25]), self.SIGNIN_GRAPHIC])
        self.assertEqual(self.layertap([self.signin_frame(), moved], ["--signin"], "signin moved a little"), 0,
                         self.stderr)

    def test_signin_refused_on_either_frame(self):
        a, reward_layer = self.actions, probe._android().reward_layer
        once = "not read exactly once at its place"
        row = self.SIGNIN_ROW
        self.run_refusals(self.signin_frame, lambda frames, name: self.layertap(frames, ["--signin"], name), {
            "no prompt": (dict(blocks=[self.SIGNIN_GRAPHIC]), once),
            "nothing read": (dict(blocks=[]), "could not run or read nothing"),
            "the prompt twice": (dict(blocks=[row, ("点击领取今日奖励", [568, 400, 142, 23])]), once),
            "the prompt elsewhere": (dict(blocks=[("点击领取今日奖励", [568, 620, 142, 23])]), once),
            "the prompt with more": (dict(blocks=[("点击领取今日奖励1", [568, 571, 150, 23])]), once),
            "a second day's text": (dict(blocks=[row, ("第2天", [600, 300, 60, 30])]), "other text is read"),
            "an offer": (dict(blocks=[row, ("限时礼包", [600, 300, 120, 30])]), "other text is read"),
            "the HUD": (dict(kind="hud"), "recognised as hud"),
            "a page": (dict(kind="page"), "recognised as page"),
            "a modal": (dict(kind="modal"), "recognised as modal"),
            "the duplicate-login screen": (dict(kind=a.DUPLICATE_LOGIN_KIND), "recognised as duplicate_login"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: [500, 150, 280, 40]}), "duplicate-login"),
            "a close mark": (dict(nodes={a.MODAL_CLOSE: [929, 177, 36, 36]}), a.MODAL_CLOSE),
            "a back arrow": (dict(nodes={a.BACK_ARROW: [37, 22, 40, 40]}), a.BACK_ARROW),
            "the duck": (dict(nodes={a.HUD_DUCK: DUCK}), a.HUD_DUCK),
            "the quit title": (dict(nodes={a.QUIT_TITLE: [560, 200, 160, 40]}), a.QUIT_TITLE),
            "the quit 取消": (dict(nodes={a.QUIT_CANCEL: [446, 483, 72, 41]}), a.QUIT_CANCEL),
            "the redeem modal": (dict(nodes={a.REDEEM_TITLE: [560, 160, 160, 40]}), a.REDEEM_TITLE),
            "a reward layer": (dict(nodes={reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            "购买 anywhere": (dict(word=f"{SECRET}购买"), "forbidden word"),
            "a check that could not run": (dict(failed={a.MODAL_CLOSE}), "could not run"),
            "the duplicate-login check could not run": (dict(failed={a.DUPLICATE_LOGIN}), "duplicate-login"),
            # far from the prompt: the guard around it is clear, the frame-wide check still refuses
            "a forbidden word far away": (dict(rows={probe._android().pages.FORBIDDEN: [("购买", [100, 100, 60, 30])]}),
                                          "forbidden word"),
        }, ("点击领取今日奖励", SECRET))

    # the second state after one tap on the prompt (05:05:34, four frames): the monthly subscription's daily return
    SIGNIN_OPENED = [("闪闪宝藏罐已开启", [462, 166, 484, 74]), ("90", [714, 345, 20, 11]),
                     ("满月回馈剩余58天", [620, 414, 178, 26]), ("点击领取今日奖励", [569, 573, 140, 18])]

    def signin_opened(self, change=None, drop=(), blocks=(), **kw):
        rows = {i: row for i, row in enumerate(self.SIGNIN_OPENED)}
        rows.update(change or {})
        shown = [row for i, row in rows.items() if i not in drop]
        return self.signin_frame(blocks=[*shown, *blocks], **kw)

    def test_signin_taps_the_prompt_on_the_opened_jar(self):
        frames = [self.signin_opened(), self.signin_opened(change={2: ("满月回馈剩余57天", [621, 413, 178, 26])})]
        self.assertEqual(self.layertap(frames, ["--signin"], "signin opened"), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 569 + 69, 573 + 8, 0)])
        self.assert_no_ocr_text("点击领取今日奖励", "闪闪宝藏罐已开启", "满月回馈")
        frame = self.signin_opened()
        self.assertEqual(probe._android().signin.read(frame.screen, frame)[0], "opened")
        frame = self.signin_frame()
        self.assertEqual(probe._android().signin.read(frame.screen, frame)[0], "closed")

    def test_signin_state_must_not_change_between_the_frames(self):
        # Codex p8-unit7-r1, finding 3: closed on the deciding frame, opened on the confirming one (the prompt within
        # tolerance): refused, nothing sent
        status = self.layertap([self.signin_frame(), self.signin_opened()], ["--signin"], "signin state changed")
        self.assert_refused(status, "confirm", None)
        self.assertIn("state changed", self.record["outcome"])
        self.assertEqual(self.clicks(), [])
        # both states come from one reading of each frame (Codex p8-unit7-r2): the signin_row result carries it
        frame = self.signin_opened()
        self.assertEqual(probe.signin_row(frame.screen, frame)[3], "opened")
        frame = self.signin_frame()
        self.assertEqual(probe.signin_row(frame.screen, frame)[3], "closed")
        frame = self.signin_frame(kind="hud")
        self.assertEqual(probe.signin_row(frame.screen, frame)[1:], ("the frame is recognised as hud", None, None))

    def test_signin_opened_refused_on_either_frame(self):
        once, place = "not read once each", "not at their places"
        self.run_refusals(self.signin_opened, lambda frames, name: self.layertap(frames, ["--signin"], name), {
            "no jar text": (dict(drop=(0,)), once),
            "no days text": (dict(drop=(2,)), once),
            "no number": (dict(drop=(1,)), once),
            "two numbers": (dict(blocks=[("30", [400, 345, 20, 11])]), once),
            "the jar text twice": (dict(blocks=[("闪闪宝藏罐已开启", [462, 300, 484, 74])]), once),
            "the days text twice": (dict(blocks=[("满月回馈剩余3天", [620, 470, 178, 26])]), once),
            "the jar text elsewhere": (dict(change={0: ("闪闪宝藏罐已开启", [462, 230, 484, 74])}), place),
            "the days text elsewhere": (dict(change={2: ("满月回馈剩余58天", [620, 470, 178, 26])}), place),
            "the number elsewhere": (dict(change={1: ("90", [714, 420, 20, 11])}), place),
            "the number not digits": (dict(change={1: ("90钻", [714, 345, 30, 11])}), once),
            "the days text other": (dict(change={2: ("满月回馈已结束", [620, 414, 178, 26])}), once),
            "the jar text with more": (dict(change={0: ("闪闪宝藏罐已开启了", [462, 166, 500, 74])}), once),
            "no prompt": (dict(drop=(3,)), "prompt is not read exactly once"),
            "a renewal offer": (dict(blocks=[("续费", [600, 480, 80, 30])]), "purchase, renewal or price"),
            "a subscription offer": (dict(blocks=[("开通满月回馈", [560, 480, 160, 30])]), "purchase, renewal or price"),
            "a price": (dict(blocks=[("¥30", [600, 480, 60, 30])]), "purchase, renewal or price"),
            "a price in 元": (dict(blocks=[("30元", [600, 480, 60, 30])]), "purchase, renewal or price"),
            "a top-up": (dict(blocks=[("充值", [600, 480, 60, 30])]), "purchase, renewal or price"),
            "other text": (dict(blocks=[("第2天", [600, 300, 60, 30])]), "other text is read"),
            "a close mark": (dict(nodes={self.actions.MODAL_CLOSE: [929, 177, 36, 36]}), self.actions.MODAL_CLOSE),
        }, ("点击领取今日奖励", "闪闪宝藏罐已开启", "满月回馈", SECRET))

    def test_signin_closed_refuses_purchase_wording(self):
        row = self.SIGNIN_ROW
        self.run_refusals(self.signin_frame, lambda frames, name: self.layertap(frames, ["--signin"], name), {
            "a renewal offer": (dict(blocks=[row, ("续费", [600, 480, 80, 30])]), "purchase, renewal or price"),
            "a price": (dict(blocks=[row, ("¥30", [600, 480, 60, 30])]), "purchase, renewal or price"),
        }, ("点击领取今日奖励", SECRET))

    # -- the weekly gift's 商品详情 popup's close mark (lead 32, 2026-12-07 05:25, one frame)

    DETAIL = [("商品详情", [581, 97, 111, 34]), ("虹迹赠礼", [328, 391, 104, 33]), ("免费", [350, 443, 63, 36]),
              ("合计0", [604, 506, 65, 31]), ("确认", [600, 546, 72, 40]), ("商城", [89, 23, 64, 36]),
              ("虹迹赠礼", [1073, 510, 88, 28])]

    def detail_popup(self, kind="unknown", rows=None, close=(1022, 96, 36, 36), nodes=None, **kw):
        a, shop = self.actions, probe._android().shop
        return FakeFrame(a.Screen(kind, {}, title="商城" if kind == "page" else ""),
                         rows={shop.DETAIL_TEXT: self.DETAIL if rows is None else rows},
                         nodes={a.MODAL_CLOSE: list(close) if close else None, **(nodes or {})}, **kw)

    def test_detail_close_taps_the_popups_close_mark(self):
        frames = [self.detail_popup(), self.detail_popup(close=(1024, 97, 36, 36))]
        self.assertEqual(self.layertap(frames, ["--detail-close"], "detail close"), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 1024 + 17, 97 + 17, 0)])
        self.assertEqual(self.record["args"], {"mode": "detail-close"})
        self.assert_no_ocr_text("商品详情", "虹迹赠礼")
        # over the 商城 page read beneath (its title and back arrow read through the dim)
        frames = [self.detail_popup(kind="page"), self.detail_popup(kind="page")]
        self.assertEqual(self.layertap(frames, ["--detail-close"], "detail close over the page"), 0, self.stderr)

    def test_detail_close_refused_on_either_frame(self):
        a, reward_layer = self.actions, probe._android().reward_layer
        title = "not read exactly once inside its panel"
        detail = self.DETAIL
        self.run_refusals(self.detail_popup, lambda frames, name: self.layertap(frames, ["--detail-close"], name), {
            "no title": (dict(rows=detail[1:]), title),
            "the title twice": (dict(rows=[*detail, ("商品详情", [581, 300, 111, 34])]), title),
            "the title outside the panel": (dict(rows=[("商品详情", [1000, 97, 111, 34]), *detail[1:]]), title),
            "no close mark": (dict(close=None), "close mark is not at its place"),
            "the close mark elsewhere": (dict(close=(929, 177, 36, 36)), "close mark is not at its place"),
            "the HUD": (dict(kind="hud"), "recognised as a hud"),
            "the quit dialog": (dict(kind="quit_dialog"), "recognised as a quit_dialog"),
            "the duplicate-login screen": (dict(kind=a.DUPLICATE_LOGIN_KIND), "recognised as a duplicate_login"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: [500, 150, 280, 40]}), "duplicate-login"),
            "the quit title": (dict(nodes={a.QUIT_TITLE: [560, 200, 160, 40]}), "quit dialog"),
            "the quit 取消": (dict(nodes={a.QUIT_CANCEL: [446, 483, 72, 41]}), "quit dialog"),
            "the redeem modal": (dict(nodes={a.REDEEM_TITLE: [560, 160, 160, 40]}), "redeem modal"),
            "a reward layer": (dict(nodes={reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            "the text check failed": (dict(failed={probe._android().shop.DETAIL_TEXT}), "could not run"),
            "a forbidden word by the mark": (dict(word=f"{SECRET}购买"), ("guard", "购买")),
        }, ("商品详情", "虹迹赠礼", SECRET))

    def test_dig_confirm_over_the_dig_page_itself(self):
        # The choice modal may read over the dig page titled exactly so (and nothing else).
        frames = [self.choice(kind="page", title="美鸭梨挖掘"), self.choice(kind="page", title="美 鸭梨挖掘")]
        self.assertEqual(self.layertap(frames, ["--dig-confirm"], "over the dig page"), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 437 + 65, 557 + 19, 0)])

    # -- the realm survey (lead 18)

    TRIAL = {"title": ("试炼奖励", [581, 163, 116, 35]), "line": ("注入活跃能量换取试炼奖励", [482, 225, 304, 28]),
             "count": ("换取次数", [590, 276, 102, 31]), "cost": ("消耗40活跃能量，领取奖励1次", [496, 422, 293, 28]),
             "badge": ("2倍", [896, 454, 49, 32]), "cancel": ("取消", [446, 483, 72, 41]),
             "commit": ("注入活跃能量", [697, 483, 188, 37])}

    def realm_dialog(self, kind="unknown", title="", drop=(), change=None, blocks=(), **kw):
        """The 试炼奖励 dialog as device slot 2 read it (12-06 00:32): ``drop`` leaves rows out, ``change`` replaces
        rows (name: (text, box)), ``blocks`` adds rows."""
        rows = {**self.TRIAL, **(change or {})}
        shown = [row for name, row in rows.items() if name not in drop]
        return FakeFrame(self.actions.Screen(kind, {}, title=title), blocks=[*shown, *blocks], **kw)

    def test_realm_cancel_taps_the_trial_dialogs_cancel(self):
        status = self.layertap([self.realm_dialog(), self.realm_dialog()], ["--realm-cancel"], "realm ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 446 + 35, 483 + 20, 0)])
        self.assertEqual((self.record["args"], self.record["guard"]), ({"mode": "realm-cancel"}, [None, None]))
        self.assert_no_ocr_text("取消", "试炼奖励", "注入活跃能量")
        # over its page; and the quit dialog's lone 取消 node matching this 取消 (device slot 2) does not veto it
        a = self.actions
        frames = [self.realm_dialog(kind="page", title="祝福闪光幻境"),
                  self.realm_dialog(nodes={a.QUIT_CANCEL: [446, 483, 72, 41]})]
        self.assertEqual(self.layertap(frames, ["--realm-cancel"], "over its page, the quit 取消 node"), 0, self.stderr)

    OVERFLOW = [("祝福闪光数量溢出", [527, 180, 222, 30]), ("当前祝福闪光数量已超过容量上限。", [437, 280, 392, 32]),
                ("容量：1043/1000", [540, 325, 199, 29]), ("是否前往消耗?", [549, 356, 167, 29]),
                ("取消", [460, 461, 72, 41]), ("确认", [745, 461, 72, 41]), ("快速挑战", [707, 648, 127, 34])]

    def overflow_dialog(self, blocks=(), drop=()):
        """The 祝福闪光数量溢出 dialog as the device read it 12-10 00:46."""
        a = self.actions
        shown = [row for row in self.OVERFLOW if row[0] not in drop]
        return FakeFrame(a.Screen("unknown", {}, reason=a.CONFIRM_LIKE), blocks=[*shown, *blocks])

    def test_realm_overflow_taps_its_cancel_and_never_confirm(self):
        status = self.layertap([self.overflow_dialog(), self.overflow_dialog()], ["--realm-overflow"], "overflow ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 460 + 35, 461 + 20, 0)])
        self.assertEqual((self.record["args"], self.record["guard"]), ({"mode": "realm-overflow"}, [None, None]))

    def test_realm_overflow_refused_on_either_frame(self):
        whole = "not recognised whole"
        self.run_refusals(self.overflow_dialog,
                          lambda frames, name: self.layertap(frames, ["--realm-overflow"], name), {
                              "no title": (dict(drop=("祝福闪光数量溢出",)), whole),
                              "no 确认": (dict(drop=("确认",)), whole),
                              "a second button row": (dict(blocks=[("确定", [600, 600, 60, 30])]), whole)},
                          ("祝福闪光数量溢出", "容量", "是否前往消耗"))

    def test_realm_cancel_refused_on_either_frame(self):
        a = self.actions
        near = [446, 540, 80, 24]  # 16 px below 取消: inside the margin
        own = "dialog's own rows are not each read once"
        other = "other dialog wording"
        self.run_refusals(self.realm_dialog, lambda frames, name: self.layertap(frames, ["--realm-cancel"], name), {
            "no title": (dict(drop=("title",)), own),
            "the title twice": (dict(blocks=[("试炼奖励", [581, 300, 116, 35])]), own),
            "the title elsewhere": (dict(change={"title": ("试炼奖励", [581, 200, 116, 35])}), own),
            "no line": (dict(drop=("line",)), own),
            "the line elsewhere": (dict(change={"line": ("注入活跃能量换取试炼奖励", [482, 260, 304, 28])}), own),
            "no 取消": (dict(drop=("cancel",)), own),
            "取消 twice": (dict(blocks=[("取消", [900, 300, 72, 41])]), own),
            "取消 elsewhere": (dict(change={"cancel": ("取消", [300, 483, 72, 41])}), own),
            "no commit": (dict(drop=("commit",)), own),
            "the commit twice": (dict(blocks=[("注入活跃能量", [697, 560, 188, 37])]), own),
            "the commit elsewhere": (dict(change={"commit": ("注入活跃能量", [760, 483, 188, 37])}), own),
            "a 确认 row": (dict(blocks=[("确认", [900, 560, 100, 40])]), other),
            "a 提示 title": (dict(blocks=[("提示", [600, 100, 80, 35])]), other),
            "取消 with more text": (dict(blocks=[("确认取消", [100, 560, 140, 40])]), other),
            "a second commit wording": (dict(blocks=[("注入", [100, 560, 60, 40])]), other),
            # each within its place, the centres 44 px apart vertically
            "not on one row": (dict(change={"cancel": ("取消", [446, 461, 72, 41]),
                                            "commit": ("注入活跃能量", [697, 505, 188, 37])}), "not on one row"),
            "a badge by 取消": (dict(change={"badge": ("2倍", [540, 460, 49, 32])}), "badge lies within 100 px"),
            "the quit dialog's title": (dict(nodes={a.QUIT_TITLE: [560, 200, 160, 40]}), "part of the quit dialog"),
            "the duplicate-login stop screen": (dict(kind="duplicate_login"), "recognised as a duplicate_login"),
            "nothing read": (dict(drop=tuple(self.TRIAL)), "read nothing"),
            "商城 beneath": (dict(rows={a.PAGE_TITLE: [("商城", [94, 25, 80, 33])]}), "another page's title"),
            "another page": (dict(kind="page", title="幻境挑战"), "recognised as a page"),
            "the HUD": (dict(kind="hud"), "recognised as a hud"),
            "购买 anywhere": (dict(word=f"{SECRET}购买"), "forbidden word is read on the frame"),
            "reward layer": (dict(nodes={probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            "the cost line moved": (dict(change={"cost": ("消耗40活跃能量，领取奖励1次", [496, 450, 293, 28])}),
                                    ("guard", probe.REALM_GUARD)),
            "the cost line with more": (dict(change={"cost": ("消耗40活跃能量，领取奖励1次钻石", [496, 422, 293, 28])}),
                                        ("guard", probe.REALM_GUARD)),
            # Codex p8-unit1-r1, 7: a second, different cost line by the first: neither is skipped
            "two cost lines": (dict(blocks=[("消耗80活跃能量，领取奖励2次", [496, 440, 293, 28])]),
                               ("guard", probe.REALM_GUARD)),
            "开始挑战 near": (dict(blocks=[("开始挑战", near)]), ("guard", probe.REALM_GUARD)),
            "补充能量 near": (dict(blocks=[("补充活跃能量", near)]), ("guard", probe.REALM_GUARD)),
        }, ("取消", "试炼奖励", "注入", "开始挑战", "消耗", "购买", "补充", "提示"))

    def realm_page(self, title="祝福闪光幻境", label=REALM_LABEL_BOX, blocks=(), **kw):
        own = [("快速挑战", label)] if label else []
        return self.page(title=title, blocks=[*own, ("活跃能量", [1000, 30, 120, 30]), *blocks], **kw)

    def test_realm_labels_refused_on_either_frame(self):
        right = [830, 640, 110, 30]  # 20 px right of the label
        self.run_refusals(self.realm_page, lambda frames, name: self.realm_pagetap(frames, name), {
            "开始挑战 near": (dict(blocks=[("开始挑战", right)]), ("guard", probe.REALM_GUARD)),
            # Codex p8-probe-r1, 1: a merged row over the label, a spaced word
            "merged 快速挑战 挑战": (dict(blocks=[("快速挑战 挑战", [700, 640, 160, 30])]), ("guard", probe.REALM_GUARD)),
            # the same merged text read in the label's own place: only the exact label there is its own
            "merged row in the label's place": (dict(blocks=[("快速挑战挑战", [701, 641, 112, 29])]),
                                               ("guard", probe.REALM_GUARD)),
            "spaced 确 认 near": (dict(blocks=[("确 认", right)]), "a dialog's button"),
            "spaced 开始 挑战 near": (dict(blocks=[("开始 挑战", right)]), ("guard", probe.REALM_GUARD)),
            "补充能量 near": (dict(blocks=[("补充能量", right)]), ("guard", probe.REALM_GUARD)),
            # the 3.0 calendar's refill timer is no control, but only as the whole row
            "恢复 with more text": (dict(blocks=[("10:49:12后全部恢复体力", right)]), ("guard", probe.REALM_GUARD)),
            # Codex p8-probe-r1, 2 and 4
            "nothing read but the label's own crop": (dict(blocks=(), label=None), "label is not read"),
            "the label by the UID corner": (dict(label=[262, 668, 110, 30]), {"decide": "UID corner", "confirm": "moved"}),
            "a dialog open (取消 and 确认)": (dict(blocks=[("取消", [440, 400, 120, 40]), ("确认", [720, 400, 120, 40])]),
                                          "a dialog's button"),
            "a 确定 alone": (dict(blocks=[("确定", [440, 400, 120, 40])]), "a dialog's button"),
            "a prefixed page": (dict(title="祝福闪光幻境商城"), {"decide": "not the page with that title",
                                                              "confirm": "not the same page"}),
            "reward layer": (dict(nodes={probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
        }, ("开始挑战", "确认", "补充", "取消", "确定"))

    def realm_pagetap(self, frames, name):
        self.out = self.root / f"realm-{name}"
        return self.pagetap(frames, ["--text", "快速挑战"], title="祝福闪光幻境")

    def test_realm_label_refused_when_the_whole_frame_read_is_empty(self):
        # the label found, the guard's own read empty (a failed inference reads as a miss): refused
        frame = self.realm_page()
        actions = self.actions
        calls = {"n": 0}
        original = frame.__call__

        class Empty(FakeFrame):
            def __call__(self, node, override=None):
                if node == actions.EXPOSED_TEXT:
                    calls["n"] += 1
                    if calls["n"] > len(probe.ocr_rects()):  # find_label's reads pass, the guard's are empty
                        from types import SimpleNamespace
                        return SimpleNamespace(hit=False, box=None, filtered_results=[], best_result=None)
                return original(node, override)
        empty = Empty(frame.screen, blocks=frame.blocks)
        self.assert_refused(self.realm_pagetap([empty, self.realm_page()], "empty"), "decide")
        self.assertIn("read nothing", self.record["outcome"])

    def test_realm_labels_are_guarded_by_the_realm_words(self):
        label = [700, 640, 110, 30]
        for name, blocks, guard in (
                ("clear", [], None),
                ("开始挑战 near", [("开始挑战", [830, 640, 110, 30])], probe.REALM_GUARD),  # 20 px right of it
                ("确认挑战 near", [("确认挑战", [700, 690, 100, 24])], probe.REALM_GUARD),
                ("开始挑战 far", [("开始挑战", [300, 640, 110, 30])], None),
                ("the refill timer right above (game 3.0 calendar)", [("10:49:12后全部恢复", [700, 607, 204, 27])], None)):
            with self.subTest(case=name):
                self.out = self.root / f"realm-label-{name}"
                frame = self.page(title="祝福闪光幻境", blocks=[("快速挑战", label), *blocks])
                status = self.pagetap([frame, frame], ["--text", "快速挑战"], title="祝福闪光幻境")
                if guard is None:
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", 700 + 54, 640 + 14, 0)])
                else:
                    self.assert_refused(status, "decide", guard)
                self.assert_no_ocr_text("开始挑战", "确认")  # the label itself is the command's argument
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("幻境挑战", False, "快速挑战")  # only on 祝福闪光幻境
        self.assertEqual(probe.REALM_LABELS, {label for label, titles in probe.SURVEY_LABELS.items()
                                              if any("幻境" in t for t in titles) or label == "幻境挑战"})

    def test_difficulty_tab_and_paradise_tab_are_danger_checked_on_their_exact_page(self):
        # lead 25: 普通 on 祝福闪光幻境 (risk 314's frames) and 乐园纪事 on 乐园构想 (its claims tab); the 构想契约 tab
        # beside it is a paid offer (「立即获得」 at ~[201,437], a price)
        normal, chronicle = [878, 335, 52, 26], [24, 291, 85, 28]
        for name, title, label, box, blocks, page, outcome in (
                ("普通 clear", "祝福闪光幻境", "普通", normal, [("困难", [1032, 335, 52, 26])], None, "tap"),
                ("普通 with 开始挑战 near", "祝福闪光幻境", "普通", normal, [("开始挑战", [878, 380, 110, 30])], None,
                 probe.REALM_GUARD),
                ("普通 on a prefixed page", "祝福闪光幻境", "普通", normal, [], "祝福闪光幻境商城", "title"),
                ("普通 with a dialog open", "祝福闪光幻境", "普通", normal, [("取消", [440, 400, 120, 40])], None, "dialog"),
                ("乐园纪事 clear", "乐园构想", "乐园纪事", chronicle,
                 [("构想契约", [26, 183, 83, 24]), ("构想百货", [25, 403, 85, 29]), ("立即获得", [201, 437, 120, 30]),
                  ("680", [300, 500, 60, 30])], None, "tap"),
                ("乐园纪事 with 立即获得 near", "乐园构想", "乐园纪事", chronicle, [("立即获得", [120, 291, 100, 28])],
                 None, probe.REALM_GUARD),
                ("乐园纪事 with 领取 near", "乐园构想", "乐园纪事", chronicle, [("一键领取", [24, 330, 100, 28])], None,
                 probe.REALM_GUARD),
                ("乐园纪事 with 购买等级 near", "乐园构想", "乐园纪事", chronicle, [("购买等级", [130, 300, 100, 28])], None,
                 probe.REALM_GUARD),
                ("乐园纪事 on a prefixed page", "乐园构想", "乐园纪事", chronicle, [], "乐园构想商城", "title"),
                ("乐园纪事 with a 确认 open", "乐园构想", "乐园纪事", chronicle, [("确认", [720, 400, 120, 40])], None,
                 "dialog"),
                ("乐园纪事 under a reward layer", "乐园构想", "乐园纪事", chronicle, [], None, "layer")):
            with self.subTest(case=name):
                self.out = self.root / f"tabs-{name}"
                nodes = {probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]} if outcome == "layer" else {}
                frame = self.page(title=page or title, blocks=[(label, box), *blocks], nodes=nodes)
                status = self.pagetap([frame, frame], ["--text", label], title=title)
                if outcome == "tap":
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", box[0] + (box[2] - 1) // 2, box[1] + (box[3] - 1) // 2, 0)])
                elif outcome in ("title", "dialog", "layer"):
                    self.assert_refused(status, "decide")
                    self.assertIn({"title": "not the page with that title", "dialog": "a dialog's button",
                                   "layer": "reward layer"}[outcome], self.record["outcome"])
                else:
                    self.assert_refused(status, "decide", outcome)
                self.assert_no_ocr_text("立即获得", "开始挑战", "领取", "购买", "680")
        for label, wrong in (("普通", "幻境挑战"), ("乐园纪事", "奇迹之旅"), ("乐园纪事", "乐园")):
            with self.subTest(label=label, title=wrong), self.assertRaises(probe.ProbeError):
                probe.PageTap(wrong, False, label)
        self.assertEqual(probe.DANGER_CHECKED, probe.REALM_LABELS | {"乐园纪事"} | probe.CROWN_LABELS)

    def test_resonance_shop_label_only_under_the_narrow_exception(self):
        # lead 52 (the orchestrator, 2026-12-10): 共鸣 stays a forbidden word except the 商城 page's left-column row that
        # reads exactly 共鸣商店 and is the tapped label itself; the gacha's 共鸣 anywhere near still refuses
        m = probe._android()
        forbidden = m.pages.FORBIDDEN
        label = [20, 386, 85, 26]
        guard = mock.patch.object(m.pages, "_forbidden_near", side_effect=self.real_guards[1])
        guard.start()
        self.addCleanup(guard.stop)
        for name, box, rows, page, outcome in (
                ("clear", label, [("共鸣商店", label)], None, "tap"),
                ("the label's own row read a few px off", label, [("共鸣商店", [22, 388, 84, 25])], None, "tap"),
                ("another 共鸣 row near", label, [("共鸣商店", label), ("共鸣", [20, 430, 60, 24])], None, "guard"),
                ("a 共鸣 row in the label's place but merged", label, [("共鸣商店 SHOP", label)], None, "guard"),
                ("a second 共鸣商店 row near, not the label", label,
                 [("共鸣商店", label), ("共鸣商店", [20, 420, 85, 26])], None, "guard"),
                ("another forbidden word near", label, [("共鸣商店", label), ("购买", [110, 386, 60, 26])], None,
                 "guard"),
                ("the label right of the rail", [60, 386, 85, 26], [("共鸣商店", [60, 386, 85, 26])], None, "rail"),
                ("the label below the tap zone", [20, 630, 85, 26], [("共鸣商店", [20, 630, 85, 26])], None, "zone"),
                ("a prefixed page", label, [("共鸣商店", label)], "商城共鸣", "title"),
                ("another page", label, [("共鸣商店", label)], "共鸣", "title")):
            with self.subTest(case=name):
                self.out = self.root / f"resonance-{name}"
                frame = self.page(title=page or "商城", blocks=[("共鸣商店", box), ("甄选礼包", [20, 295, 85, 26])],
                                  rows={forbidden: rows})
                status = self.pagetap([frame, frame], ["--text", "共鸣商店"], title="商城")
                if outcome == "tap":
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", box[0] + (box[2] - 1) // 2,
                                                      box[1] + (box[3] - 1) // 2, 0)])
                elif outcome == "guard":
                    self.assert_refused(status, "decide")
                    self.assertIn("forbidden word", self.record["outcome"])
                    self.assertEqual(self.clicks(), [])
                else:
                    self.assert_refused(status, "decide")
                    self.assertIn({"rail": "left column (x 0-130)", "zone": "tap zone",
                                   "title": "not the page with that title"}[outcome], self.record["outcome"])
                    self.assertEqual(self.clicks(), [])
        for wrong in ("美鸭梨", "奇迹之旅", "共鸣"):
            with self.subTest(title=wrong), self.assertRaises(probe.ProbeError):
                probe.PageTap(wrong, False, "共鸣商店")
        self.assertNotIn("共鸣商店", probe.DANGER_CHECKED)

    def test_resonance_shop_page_labels_only_with_the_tab_selected_and_no_surge_row_near(self):
        import numpy as np
        m = probe._android()
        rail = [8, 386, 100, 26]
        quiet = [150, 110, 120, 28]

        def frame(box, label, *, selected=True, extra=(), title="商城"):
            image = np.full((720, 1280, 3), 20, np.uint8)
            if selected:
                image[rail[1]:rail[1] + rail[3], rail[0]:rail[0] + rail[2]] = (60, 150, 210)  # gold (a selected 3.0 tab)
            return self.page(title=title, blocks=[(label, box), ("共鸣商店", rail), *extra],
                             rows={m.shop.RESONANCE_TAB: [("共鸣商店", rail)]}, image=image)
        for name, label, box, kwargs, outcome in (
                ("tab clear", "静谧水滴兑换", quiet, {"extra": [("澎湃浪花兑换", [150, 200, 120, 28])]}, "tap"),
                ("tab with the surge tab touching", "静谧水滴兑换", quiet,
                 {"extra": [("澎湃浪花兑换", [150, 145, 120, 28])]}, "SURGE"),
                ("tab not selected", "静谧水滴兑换", quiet, {"selected": False}, "selected tab"),
                ("tab on a prefixed page", "静谧水滴兑换", quiet, {"title": "商城活动"}, "not the page with that title"),
                ("tab out of place", "静谧水滴兑换", [600, 110, 120, 28], {}, "where the page shows it"),
                ("tab with a dialog open", "静谧水滴兑换", quiet, {"extra": [("确认", [700, 520, 80, 30])]},
                 "a dialog's button")):
            with self.subTest(case=name):
                self.out = self.root / f"exchange-{name}"
                shown = frame(box, label, **kwargs)
                status = self.pagetap([shown, shown], ["--text", label], title="商城")
                if outcome == "tap":
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", box[0] + (box[2] - 1) // 2,
                                                      box[1] + (box[3] - 1) // 2, 0)])
                elif outcome == "SURGE":
                    self.assert_refused(status, "decide", "SURGE")
                else:
                    self.assert_refused(status, "decide")
                    self.assertIn(outcome, self.record["outcome"])
        self.assertNotIn("澎湃浪花兑换", probe.SURVEY_LABELS)
        for card in ("启示水晶", "共鸣水晶"):
            with self.assertRaises(probe.ProbeError):
                probe.PageTap("商城", False, card)

    def test_crown_labels_lead_to_the_awards_list_reading_only(self):
        # lead 43: the 巅峰赛 survey. 奇迹之冠 on the menu (saved menu frames: [461,349,85,22]); the crown pages were never
        # seen on the phone, so their places here are upstream's PC ones. 开始挑战, 晶石兑换, 领取奖励 near a label refuse,
        # and so does a 速报 row anywhere (the 巅峰赛速报 layer: the survey stops there).
        menu, match, summit, award = [461, 349, 85, 22], [230, 410, 200, 30], [600, 20, 70, 28], [60, 580, 80, 24]
        match_point = (match[0] + (match[2] - 1) // 2, match[1] - probe.CROWN_MATCH_RISE)

        def centre(box):
            return box[0] + (box[2] - 1) // 2, box[1] + (box[3] - 1) // 2
        for name, title, page, label, box, blocks, outcome in (
                ("menu entry clear", "美鸭梨", "美鸭梨", "奇迹之冠", menu,
                 [("搭配势力", [338, 348, 86, 23]), ("美鸭梨挖掘", [572, 349, 104, 22]), ("共鸣", [114, 346, 47, 27])],
                 centre(menu)),
                ("menu entry on the dig page", "美鸭梨", "美鸭梨挖掘", "奇迹之冠", menu, [], "title"),
                ("menu entry with 前往 near", "美鸭梨", "美鸭梨", "奇迹之冠", menu, [("前往", [461, 380, 60, 24])],
                 probe.REALM_GUARD),
                ("match arena above its label", "奇迹之冠", "奇迹之冠", "奇迹之冠搭配赛", match,
                 [("奇迹之冠争锋赛", [880, 240, 200, 30])], match_point),
                ("match with 开始挑战 by the point above", "奇迹之冠", "奇迹之冠", "奇迹之冠搭配赛", match,
                 [("开始挑战", [match_point[0] + 20, match_point[1] - 10, 110, 30])], probe.REALM_GUARD),
                ("match on a page not titled 奇迹之冠", "奇迹之冠", "活动大厅", "奇迹之冠搭配赛", match, [], "title"),
                ("summit tab clear", "奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", summit, [("搭配赛", [480, 20, 70, 28])],
                 centre(summit)),
                ("summit tab with 开始挑战 near", "奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", summit,
                 [("开始挑战", [600, 60, 110, 30])], probe.REALM_GUARD),
                ("awards clear", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award, [("晶石兑换", [60, 480, 80, 24])],
                 centre(award)),
                ("awards with 晶石兑换 near", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award,
                 [("晶石兑换", [60, 545, 80, 24])], probe.REALM_GUARD),
                ("awards with 领取奖励 near", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award,
                 [("领取奖励", [150, 580, 100, 30])], probe.REALM_GUARD),
                ("awards under the 速报 layer", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award,
                 [("巅峰赛速报", [560, 170, 160, 40])], "report"),
                ("summit tab with a dialog open", "奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", summit,
                 [("确认", [720, 400, 120, 40])], "dialog"),
                ("awards under a reward layer", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award, [], "layer")):
            with self.subTest(case=name):
                self.out = self.root / f"crown-{name}"
                nodes = {probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]} if outcome == "layer" else {}
                frame = self.page(title=page, blocks=[(label, box), *blocks], nodes=nodes)
                status = self.pagetap([frame, frame], ["--text", label], title=title)
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                elif outcome in ("title", "dialog", "layer", "report"):
                    self.assert_refused(status, "decide")
                    self.assertIn({"title": "not the page with that title", "dialog": "a dialog's button",
                                   "layer": "reward layer", "report": "速报"}[outcome], self.record["outcome"])
                else:
                    self.assert_refused(status, "decide", outcome)
                self.assert_no_ocr_text("开始挑战", "晶石兑换", "领取奖励", "巅峰赛速报", "前往")
        for label, wrong in (("奇迹之冠", "奇想日历"), ("巅峰赛", "奇想日历"), ("赛事嘉奖", "美鸭梨"),
                             ("奇迹之冠搭配赛", "美鸭梨")):
            with self.subTest(label=label, title=wrong), self.assertRaises(probe.ProbeError):
                probe.PageTap(wrong, False, label)
        self.assertEqual(probe.CROWN_LABELS, {"奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", "赛事嘉奖"})
        self.assertLessEqual(probe.CROWN_LABELS, probe.DANGER_CHECKED)

    def test_crown_icon_targets_fitted_on_the_device(self):
        # 12-08 19:16-19:19: the 巅峰赛 tab is a crown icon in the 搭配赛 page's left column, the 赛事嘉奖 button the gift
        # icon above its caption, 29 px under the 晶石兑换 caption (the guard goes around the icon's centre)
        tab, icon, caption, exchange = [29, 444, 60, 60], [1187, 581, 40, 40], [1157, 632, 97, 28], [1160, 523, 96, 29]
        page = ("奇迹之冠", "西西亚·奇迹之冠巅峰赛", [216, 78, 313, 29])
        for name, node, box, blocks, title, outcome in (
                ("summit tab clear", probe.CROWN_SUMMIT_TAB, tab, [("搭配赛", [890, 600, 60, 20])], "奇迹之冠", (58, 473)),
                ("summit tab with 开始挑战 near", probe.CROWN_SUMMIT_TAB, tab, [("开始挑战", [95, 470, 110, 30])],
                 "奇迹之冠", probe.REALM_GUARD),
                ("summit tab under 速报", probe.CROWN_SUMMIT_TAB, tab, [("巅峰赛速报", [560, 170, 160, 40])], "奇迹之冠",
                 "速报"),
                ("summit tab on another page", probe.CROWN_SUMMIT_TAB, tab, [], "奇迹之冠商城", "title"),
                ("award icon clear", probe.CROWN_AWARD_ICON, icon, [("赛事嘉奖", caption), ("晶石兑换", exchange)],
                 "奇迹之冠", (1206, 600)),
                ("award icon without its caption", probe.CROWN_AWARD_ICON, icon, [("晶石兑换", exchange)], "奇迹之冠",
                 "caption"),
                ("award icon with the caption elsewhere", probe.CROWN_AWARD_ICON, icon,
                 [("赛事嘉奖", [1157, 690, 97, 28])], "奇迹之冠", "caption"),
                ("award icon with 晶石兑换 by its centre", probe.CROWN_AWARD_ICON, icon,
                 [("赛事嘉奖", caption), ("晶石兑换", [1160, 545, 96, 29])], "奇迹之冠", probe.REALM_GUARD),
                ("award icon with a dialog open", probe.CROWN_AWARD_ICON, icon,
                 [("赛事嘉奖", caption), ("确认", [720, 400, 120, 40])], "奇迹之冠", "dialog")):
            with self.subTest(case=name):
                self.out = self.root / f"crown-node-{name}"
                frame = self.page(title=title, blocks=[(page[1], page[2]), *blocks], nodes={node: box})
                status = self.pagetap([frame, frame], ["--node", node], title="奇迹之冠")
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                elif outcome in ("title", "caption", "dialog", "速报"):
                    self.assert_refused(status, "decide")
                    self.assertIn({"title": "not the page with that title", "caption": "caption",
                                   "dialog": "a dialog's button", "速报": "速报"}[outcome], self.record["outcome"])
                else:
                    self.assert_refused(status, "decide", outcome)
                self.assert_no_ocr_text("开始挑战", "晶石兑换", "巅峰赛速报")

    def test_lookbook_like_only_on_the_unliked_first_thumb_with_the_numbers_alike(self):
        # D (orchestrator 12-10): the task's rule (lookbook.view_refusal): 星绘图册 as it opens (首页推荐 and 绘色橱窗
        # gold), 「剩余投票次数」 (any N: a tripwire) and the card's count read once each, the first card's thumb not liked
        # yet (made-up veiled glyph) and not red, the same numbers on both frames
        # loaded by path: the Windows CI's embedded Python does not put scripts/ on sys.path
        spec = importlib.util.spec_from_file_location("test_android_lookbook",
                                                      Path(__file__).with_name("test_android_lookbook.py"))
        helpers = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helpers)
        red_thumb, veiled = helpers.red_thumb, helpers.veiled
        from android import lookbook
        like = probe.LOOKBOOK_LIKE
        thumb = [463, 134, 32, 30]
        votes, count = ("剩余投票次数：52", [1000, 20, 200, 30]), ("131", [425, 139, 30, 20])

        def image(tabs=tuple(lookbook.TABS), veil=.65, red=False):
            pixels = red_thumb(veiled("light", 1.0)) if red else veiled("light", veil)
            for name in tabs:
                x, y, w, h = {**lookbook.TABS, **lookbook.OTHER_TABS}[name]
                pixels[y:y + h, x:x + w] = (40, 180, 230)  # gold
            return pixels

        def page(blocks=(votes, count), img=None, box=thumb, title="星绘图册"):
            return self.page(title=title, blocks=list(blocks), nodes={like: box},
                             image=image() if img is None else img)
        zero = ("剩余投票次数：0", votes[1])
        for name, frames, stage, outcome in (
                ("clear", [page(), page()], None, (478, 148)),
                ("no votes left is no bar", [page(blocks=(zero, count))] * 2, None, (478, 148)),
                ("not exactly 星绘图册", [page(title="星绘图册 首页推荐")] * 2, "decide", "not the page with that title"),
                ("流光相簿 selected", [page(img=image(tabs=(*lookbook.TABS, "流光相簿")))] * 2, "decide", "页签"),
                ("绘色橱窗 not selected", [page(img=image(tabs=("首页推荐",)))] * 2, "decide", "页签"),
                ("no veiled thumb", [page(img=image(veil=1.0))] * 2, "decide", "拇指"),
                ("an opaque thumb", [page(img=image(veil=.3))] * 2, "decide", "拇指"),
                ("a red thumb", [page(img=image(red=True))] * 2, "decide", "已经点过赞"),
                ("the node elsewhere", [page(box=[467, 134, 32, 30])] * 2, "decide", "not the first card's"),
                ("votes read twice", [page(blocks=(votes, ("剩余投票次数：52", [1000, 60, 200, 30]), count))] * 2,
                 "decide", "剩余投票次数"),
                ("no votes", [page(blocks=(count,))] * 2, "decide", "剩余投票次数"),
                ("no count", [page(blocks=(votes,))] * 2, "decide", "点赞数"),
                ("two counts", [page(blocks=(votes, count, ("12", [410, 150, 20, 10])))] * 2, "decide", "点赞数"),
                ("a dialog", [page(blocks=(votes, count, ("确认", [720, 400, 120, 40])))] * 2, "decide", "对话框"),
                ("votes changed", [page(), page(blocks=(("剩余投票次数：51", votes[1]), count))], "confirm", "differ"),
                ("count changed", [page(), page(blocks=(votes, ("132", count[1])))], "confirm", "differ"),
                ("thumb changed", [page(), page(img=image(veil=1.0))], "confirm", "拇指")):
            with self.subTest(case=name):
                self.out = self.root / f"like-{name}"
                status = self.pagetap(frames, ["--node", like], title="星绘图册")
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                    self.assertEqual(len(self.record["like"]), 2)
                else:
                    self.assert_refused(status, stage)
                    self.assertIn(outcome, self.record["outcome"])

    def test_crown_list_closed_only_on_the_list(self):
        # 12-08 19:19-19:21: the 赛事嘉奖 list, a modal titled 「献予胜者的嘉奖」, closed by the x-shaped star at its corner
        import numpy as np
        image = np.zeros((720, 1280, 3), np.uint8)
        x, y, w, h = probe.CROWN_X_BOX
        image[y + 10:y + 30, x + 10:x + 30] = 255  # 400 bright pixels: the star
        title = [("献予胜者的嘉奖", list(probe.CROWN_LIST_PLACE)), ("24/24", [909, 147, 97, 29])]
        unknown = self.actions.Screen("unknown", reason="")
        for name, extra, blocks, img, outcome in (
                ("star", ["--crown-x"], title, image, (1064, 130)),
                ("star missing", ["--crown-x"], title, np.zeros((720, 1280, 3), np.uint8), "star"),
                ("star, title moved", ["--crown-x"], [("献予胜者的嘉奖", [522, 300, 182, 33])], image, "title"),
                ("star, text by it", ["--crown-x"], title + [("领取", [1040, 140, 40, 20])], image, "text"),
                ("star under 速报", ["--crown-x"], title + [("巅峰赛速报", [560, 400, 160, 40])], image, "速报"),
                ("star with a dialog button", ["--crown-x"], title + [("确定", [600, 500, 80, 30])], image, "速报")):
            with self.subTest(case=name):
                frame = FakeFrame(unknown, blocks=blocks, image=img)
                status = self.layertap([frame, frame], extra, f"crown-layer-{name}")
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                else:
                    self.assert_refused(status, "decide")
                    self.assertIn({"star": "star", "title": "title", "text": "near", "速报": "速报"}[outcome],
                                  self.record["outcome"])
        page = FakeFrame(self.actions.Screen("page", {"back": [37, 22, 40, 40]}, title="奇迹之冠"), blocks=title,
                         image=image)
        self.assert_refused(self.layertap([page, page], ["--crown-x"], "crown-layer-page"), "decide")

    def test_quick_challenge_passes_only_its_own_cost_label(self):
        # Device slot 1 (12-05): 快速挑战 at [706,648,129,34], 「收取奖励消耗：40」 at [805,603,196,27] above and right of it;
        # the maintainer allowed one look behind 快速挑战 (21:45). Only that one row, at that place, exactly so, passes.
        label, cost = [706, 648, 129, 34], [805, 603, 196, 27]
        moved = [cost[0] + 20, cost[1], cost[2], cost[3]]
        below = [cost[0], cost[1] + 90, cost[2], cost[3]]  # a second cost row under the button, inside the margin
        for name, target, blocks, guard in (
                ("its own cost label", "快速挑战", [("收取奖励消耗：40", cost)], None),
                ("an ASCII colon", "快速挑战", [("收取奖励消耗:40", cost)], None),
                ("the cost label and 开始挑战", "快速挑战", [("收取奖励消耗：40", cost), ("开始挑战", [850, 650, 110, 30])],
                 probe.REALM_GUARD),
                ("two cost rows", "快速挑战", [("收取奖励消耗：40", cost), ("收取奖励消耗：40", below)], probe.REALM_GUARD),
                # a second cost label anywhere else on the frame: a layout never seen, nothing is passed
                ("a second cost row far away", "快速挑战", [("收取奖励消耗：40", cost), ("收取奖励消耗：40", [100, 300, 196, 27])],
                 probe.REALM_GUARD),
                ("more text in the row", "快速挑战", [("收取奖励消耗：40钻石", cost)], probe.REALM_GUARD),
                ("the text split from its digits", "快速挑战", [("收取奖励消耗：", [805, 603, 160, 27]),
                                                         ("40", [968, 603, 30, 27])], probe.REALM_GUARD),
                ("four digits", "快速挑战", [("收取奖励消耗：4000", cost)], probe.REALM_GUARD),
                ("the row 20 px right", "快速挑战", [("收取奖励消耗：40", moved)], probe.REALM_GUARD),
                ("a row much wider", "快速挑战", [("收取奖励消耗：40", [805, 603, 260, 27])], probe.REALM_GUARD),
                ("another label (困难)", "困难", [("收取奖励消耗：40", cost)], probe.REALM_GUARD)):
            with self.subTest(case=name):
                self.out = self.root / f"realm-cost-{name}"
                frame = self.page(title="祝福闪光幻境", blocks=[(target, label), *blocks])
                status = self.pagetap([frame, frame], ["--text", target], title="祝福闪光幻境")
                if guard is None:
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", 770, 664, 0)])
                else:
                    self.assert_refused(status, "decide", guard)
                self.assert_no_ocr_text("收取奖励消耗")
        self.assertTrue(probe.cost_row_at(("收取奖励消耗：40", cost, [cost]), label))
        self.assertFalse(probe.cost_row_at(("收取奖励消耗：40", cost, [cost, moved]), label))  # every box counts

    def test_dig_confirm_never_reads_the_dimmed_title_of_an_unknown_frame(self):
        # tonight's frames: the dig page's title under the dim OCRs differently every time; it is not judged
        for read in ("美梨控掘", "美考梨控掘", "美的梨控掘", "anything"):
            with self.subTest(read=read):
                beneath = {"rows": {self.actions.PAGE_TITLE: [(read, [80, 15, 300, 55])]}}
                status = self.layertap([self.choice(**beneath), self.choice(**beneath)], ["--dig-confirm"], read)
                self.assertEqual(status, 0, self.stderr)

    def test_dig_confirm_taps_the_confirm_button_of_the_choice_modal(self):
        status = self.layertap([self.choice(), self.choice()], ["--dig-confirm"], "ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 437 + 65, 557 + 19, 0)])
        self.assertEqual((self.record["command"], self.record["args"], self.record["guard"]),
                         ("layertap", {"mode": "dig-confirm"}, [None, None]))
        self.assert_no_ocr_text("确认收获", "再次挖掘")
        # a whole-frame read of 确认收获 a few px off its own read is still its own row
        own = [CHOICE_CONFIRM[0] - 3, CHOICE_CONFIRM[1] + 2, CHOICE_CONFIRM[2] + 5, CHOICE_CONFIRM[3] - 4]
        frames = [self.choice(rows={probe._android().dig.DIG_WORDS: [("确认 收获", own)]})] * 2
        self.assertEqual(self.layertap(frames, ["--dig-confirm"], "own row"), 0, self.stderr)

    def test_dig_confirm_refused_on_either_frame(self):
        dig, a, reward_layer = probe._android().dig, self.actions, probe._android().reward_layer
        near = [CHOICE_CONFIRM[0], CHOICE_CONFIRM[1] + 60, 80, 24]  # 20 px below 确认收获: inside the margin
        hit = [500, 300, 200, 40]
        self.run_refusals(self.choice, lambda frames, name: self.layertap(frames, ["--dig-confirm"], name), {
            "only 确认收获": (dict(again=None), "again button is read 0 times"),
            "only 再次挖掘": (dict(confirm=None), "confirm button is read 0 times"),
            "neither": (dict(confirm=None, again=None), "read 0 times"),
            "确认收获 twice": (dict(more={probe.DIG_GATHER_CONFIRM: [("确认收获", [420, 300, 160, 40])]}),
                           "confirm button is read 2 times"),
            "再次挖掘 twice": (dict(more={probe.DIG_AGAIN: [("再次挖掘", [700, 300, 160, 40])]}), "again button is read 2 times"),
            # the buttons only at their places (a row apart or within 100 px of the point is then out of place too)
            "再次挖掘 a row below": (dict(again=[708, 620, 132, 38]), "not where the choice modal shows them"),
            "再次挖掘 under it": (dict(again=[437, 610, 132, 38]), "not where the choice modal shows them"),
            "再次挖掘 within 100 px": (dict(again=[580, 559, 132, 38]), "not where the choice modal shows them"),
            "确认收获 displaced": (dict(confirm=[437, 600, 132, 40]), "not where the choice modal shows them"),
            # the dialog's own title, once, in its place; no other dialog wording
            "no dialog title": (dict(rows={probe.DIG_CHOICE_TEXT: [("确认收获", CHOICE_CONFIRM)]}), "own title is not read"),
            "the title twice": (dict(more={probe.DIG_CHOICE_TEXT: [("挖掘产出", [568, 300, 138, 40])]}),
                                "own title is not read"),
            "the title displaced": (dict(rows={probe.DIG_CHOICE_TEXT: [("挖掘产出", [568, 230, 138, 40]),
                                                                       ("确认收获", CHOICE_CONFIRM)]}),
                                    "own title is not read"),
            "a 取消 row": (dict(more={probe.DIG_CHOICE_TEXT: [("取消", [500, 640, 60, 30])]}), "other dialog wording"),
            "a 确定 row": (dict(more={probe.DIG_CHOICE_TEXT: [("确定", [700, 640, 60, 30])]}), "other dialog wording"),
            "another 确认 row": (dict(more={probe.DIG_CHOICE_TEXT: [("确认购买", [500, 640, 120, 30])]}),
                                 "other dialog wording"),
            "dialog wording check failed": (dict(failed={probe.DIG_CHOICE_TEXT}), "dialog wording check could not run"),
            "reward layer": (dict(nodes={reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            # never another screen, whatever labels it shows (Codex p7-probe-r1, 2)
            "the HUD": (dict(kind="hud"), "recognised as a hud"),
            "the quit dialog": (dict(kind="quit_dialog"), "recognised as a quit_dialog"),
            "the duplicate-login stop screen": (dict(kind="duplicate_login"), "recognised as a duplicate_login"),
            "a page (another title than the dig page's)": (dict(kind="page"), "recognised as a page"),
            "a page titled like the dig page but not exactly": (dict(kind="page", title="美鸭梨挖掘 2"),
                                                               "recognised as a page"),
            "the redeem modal": (dict(kind="modal"), "recognised as a modal"),
            "商城 with 购买 and both labels": (dict(kind="page", word=f"{SECRET}购买"), "recognised as a page"),
            "购买 anywhere on an unknown frame": (dict(word=f"{SECRET}购买"), "forbidden word is read on the frame"),
            "退出游戏 with 取消 unread": (dict(nodes={a.QUIT_TITLE: hit}), "part of the quit dialog"),
            "取消 alone": (dict(nodes={a.QUIT_CANCEL: hit}), "part of the quit dialog"),
            "the redeem modal's title": (dict(nodes={a.REDEEM_TITLE: hit}), "part of the redeem modal"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: hit}), "duplicate-login stop screen"),
            "duplicate-login check failed": (dict(failed={a.DUPLICATE_LOGIN}), "duplicate-login check could not run"),
            "quit title check failed": (dict(failed={a.QUIT_TITLE}), "quit dialog check could not run"),
            "quit cancel check failed": (dict(failed={a.QUIT_CANCEL}), "quit dialog check could not run"),
            "redeem title check failed": (dict(failed={a.REDEEM_TITLE}), "redeem modal check could not run"),
            "forbidden-word check failed": (dict(failed={probe._android().pages.FORBIDDEN}),
                                            "forbidden-word check could not run"),
            "confirm check failed": (dict(failed={probe.DIG_GATHER_CONFIRM}), "confirm button's check could not run"),
            "again check failed": (dict(failed={probe.DIG_AGAIN}), "again button's check could not run"),
            "消耗 near": (dict(more={dig.DIG_WORDS: [("消耗", near)]}), ("guard", probe.DIG_GUARD)),
            "开始挖掘 near": (dict(more={dig.DIG_WORDS: [("开始挖掘", near)]}), ("guard", probe.DIG_GUARD)),
            # a 消耗 box over the confirm point, overlapping 确认收获's box (Codex p7-probe-r1, 1)
            "消耗 over the confirm point": (dict(more={dig.DIG_WORDS: [("消耗", [480, 562, 40, 24])]}),
                                       ("guard", probe.DIG_GUARD)),
            "a merged row over 确认收获": (dict(rows={dig.DIG_WORDS: [("消耗确认收获", [380, 557, 200, 40]),
                                                                ("再次挖掘", CHOICE_AGAIN)]}), ("guard", probe.DIG_GUARD)),
            "dig words unchecked": (dict(failed={dig.DIG_WORDS}), ("guard", "unchecked")),
        }, ("确认收获", "再次挖掘", "消耗", "购买"))
        status = self.layertap([self.choice(), self.choice(confirm=[449, 557, 132, 40], again=[720, 559, 132, 38])],
                               ["--dig-confirm"], "moved")
        self.assert_refused(status, "confirm")
        self.assertIn("moved", self.record["outcome"])
        # the shared forbidden-word guard near the target (frame.word also reads anywhere: patched here to near only)
        with mock.patch("probe_layers.foreign_layer", return_value=None):
            status = self.layertap([self.choice(word=f"{SECRET}充值"), self.choice()], ["--dig-confirm"], "near")
        self.assert_refused(status, "decide", "充值")

    def reward_layer(self, kind="unknown", layer=True, blocks=(), **kw):
        """The shared 「恭喜获得」 layer (its title and hint, as daily.is_reward_layer reads them; boxes as monthly's),
        on plain pixels unless ``image`` is given."""
        reward_layer = probe._android().reward_layer
        nodes = {reward_layer.LAYER_TITLE: [560, 160, 160, 40], reward_layer.LAYER_HINT: [569, 640, 140, 19]} if layer else {}
        nodes.update(kw.pop("nodes", {}))
        texts = [("恭喜获得", [560, 160, 160, 40]), ("点击空白区域继续", [569, 640, 140, 19]), (SECRET, [300, 400, 100, 30])]
        return FakeFrame(self.actions.Screen(kind, {}), nodes=nodes, blocks=[*texts, *blocks], **kw)

    def test_reward_layer_tap_on_blank_space(self):
        for extra, point in (([], [600, 705]), (["--point", "800,705"], [800, 705]),
                             (["--point", "480,660"], [480, 660]), (["--point", "602,703"], [602, 703])):
            with self.subTest(extra=extra):
                frames = [self.reward_layer(), self.reward_layer()]
                status = self.layertap(frames, ["--reward", *extra], str(point))
                self.assertEqual(status, 0, self.stderr)
                self.assertEqual(self.clicks(), [("click", *point, 0)])
                self.assertEqual(self.record["args"], {"mode": "reward", "point": point})
                self.assertEqual(self.record["patch"], [{"std": 0.0, "edges": 0}] * 2)
                self.assert_no_ocr_text("恭喜获得", "点击空白区域继续")
                for frame in frames:  # the blank check reads the whole frame but never the UID corner
                    self.assertEqual(frame.rois, probe.ocr_rects())
        self.assertEqual(probe.dismiss_points(), {"redeem": (600, 705), "daily": (800, 705), "monthly": (480, 660)})

    def test_reward_layer_tap_refused_on_either_frame(self):
        dig, a, reward_layer = probe._android().dig, self.actions, probe._android().reward_layer
        layer, text = "reward layer is not recognised", "text is read within the guard margin"
        hit = [500, 300, 200, 40]
        icon = np.full((720, 1280, 3), 40, np.uint8)
        cv2.circle(icon, (600, 705), 12, (230, 230, 230), -1)  # a solid icon drawn at the point (Codex p7-probe-r1, 3)
        outline = np.full((720, 1280, 3), 40, np.uint8)
        cv2.rectangle(outline, (585, 690), (640, 730), (110, 110, 110), 1)  # a dim button's outline over the point
        texture = np.random.default_rng(7).integers(0, 255, (720, 1280, 3), dtype=np.uint8)  # busy pixels
        self.run_refusals(self.reward_layer, lambda frames, name: self.layertap(frames, ["--reward"], name), {
            "no layer": (dict(layer=False), layer),
            "only the title": (dict(layer=False, nodes={reward_layer.LAYER_TITLE: [560, 160, 160, 40]}), layer),
            "a page": (dict(kind="page"), "recognised as a page"),
            "a modal": (dict(kind="modal"), "recognised as a modal"),
            "a quit dialog title": (dict(nodes={a.QUIT_TITLE: hit}), "part of the quit dialog"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: hit}), "duplicate-login stop screen"),
            "duplicate-login check failed": (dict(failed={a.DUPLICATE_LOGIN}), "duplicate-login check could not run"),
            "quit check failed": (dict(failed={a.QUIT_CANCEL}), "quit dialog check could not run"),
            "modal check failed": (dict(failed={a.MODAL_CLOSE}), layer),  # daily.is_reward_layer's own check
            "a solid icon at the point": (dict(image=icon), "pixels around the point are not plain"),
            "a button outline over the point": (dict(image=outline), "pixels around the point are not plain"),
            "busy pixels at the point": (dict(image=texture), "pixels around the point are not plain"),
            "text at the point": (dict(blocks=[("确定", [570, 690, 60, 30])]), text),
            "one character within the margin": (dict(blocks=[("1", [620, 670, 12, 20])]), text),
            "text check failed": (dict(failed={a.EXPOSED_TEXT}), "text check could not run"),
            "forbidden word": (dict(word=f"{SECRET}获取"), ("guard", "获取")),
            "dig word near": (dict(rows={dig.DIG_WORDS: [("领取", [630, 690, 40, 25])]}), ("guard", probe.DIG_GUARD)),
        }, ("确定", "领取"))
        # Text farther than the margin does not matter (the hint 46 px above the default point).
        self.assertEqual(self.layertap([self.reward_layer(blocks=[("1", [700, 690, 12, 20])])] * 2, ["--reward"], "far"),
                         0, self.stderr)
        self.assertTrue(probe.patch_plain(np.full((720, 1280, 3), 90, np.uint8), (600, 705))["plain"])
        gradient = np.tile(np.linspace(60, 110, 1280, dtype=np.uint8)[None, :, None], (720, 1, 3))  # a dimmed glow
        self.assertTrue(probe.patch_plain(gradient, (600, 705))["plain"])
        self.assertFalse(probe.patch_plain(None, (600, 705))["plain"])

    def test_survey_recognitions_read_the_generic_ocr_node_with_their_roi_and_expected(self):
        self.assertEqual(probe.SURVEY_OCR_BASE, self.actions.EXPOSED_TEXT)
        self.assertEqual(set(probe.SURVEY_OCR), {probe.DIG_HARVEST_ALL, probe.DIG_GATHER_CONFIRM, probe.DIG_AGAIN,
                                                 probe.DIG_CHOICE_TEXT})
        for name, entry in probe.SURVEY_OCR.items():
            with self.subTest(name):
                self.assertEqual(set(entry), {"roi", "expected"})
                calls = []
                probe.survey_recognize(lambda node, override=None: calls.append((node, override)), name)
                self.assertEqual(calls, [(probe.SURVEY_OCR_BASE, entry)])
        harvest_all = re.compile(probe.SURVEY_OCR[probe.DIG_HARVEST_ALL]["expected"])
        for text, hit in (("一键收获", True), ("键收获", True), ("确认收获", False), ("一键收获！", False)):
            self.assertEqual(bool(harvest_all.search(text)), hit, text)
        self.assertTrue(re.search(probe.SURVEY_OCR[probe.DIG_GATHER_CONFIRM]["expected"], "确认收获"))
        self.assertFalse(re.search(probe.SURVEY_OCR[probe.DIG_GATHER_CONFIRM]["expected"], "一键收获"))
        self.assertTrue(re.search(probe.SURVEY_OCR[probe.DIG_AGAIN]["expected"], "再次挖掘"))
        self.assertFalse(re.search(probe.SURVEY_OCR[probe.DIG_AGAIN]["expected"], "挖掘"))
        calls = []
        probe.survey_recognize(lambda node, override=None: calls.append((node, override)), "MaaNikki_Android_MenuDig")
        self.assertEqual(calls, [("MaaNikki_Android_MenuDig", None)])

    def test_reco_loads_the_android_layer(self):
        with mock.patch.object(probe, "frame_controller") as controller, \
                mock.patch.object(probe, "Recognizer") as recognizer, contextlib.redirect_stdout(io.StringIO()):
            recognizer.return_value.run_many.return_value = []
            args = probe.build_parser().parse_args(["reco", "MaaNikki_Android_DigQueueHeader", "--frame", "f.png"])
            self.assertEqual(args.func(args), 0)
        recognizer.assert_called_once_with(controller.return_value, android_layer=True)
        recognizer.return_value.run_many.assert_called_once_with(["MaaNikki_Android_DigQueueHeader"], any_roi=False)

    def test_layertap_points_and_modes_checked_before_connecting(self):
        for point in ([100, 700], [250, 650], [1000, 300], [1190, 330], [1200, 30], [1280, 10], [-1, 300], [600, 720],
                      [640, 350], [604, 705], [600, 709], [700, 705], [800, 600]):  # only the tasks' dismissal points
            with self.subTest(point=point), self.assertRaises(probe.ProbeError):
                probe.LayerTap("reward", point)
        for mode, point in (("dig-confirm", [600, 705]), ("claim", None)):
            with self.subTest(mode=mode), self.assertRaises(probe.ProbeError):
                probe.LayerTap(mode, point)
        parse = probe.build_parser().parse_args
        for argv in (["layertap", "--purpose", "p", "--out", "d"],
                     ["layertap", "--dig-confirm", "--reward", "--purpose", "p", "--out", "d"],
                     ["layertap", "--reward", "--point", "1,2,3", "--purpose", "p", "--out", "d"],
                     ["layertap", "--reward", "--point", "a,b", "--purpose", "p", "--out", "d"]):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parse(argv)
        for argv in (["layertap", "--reward", "--point", "100,700"], ["layertap", "--dig-confirm", "--point", "600,705"],
                     ["layertap", "--reward", "--point", "1200,40"], ["layertap", "--reward", "--point", "640,350"]):
            with self.subTest(argv), mock.patch.object(probe, "_runner_module") as runner, \
                    mock.patch.object(probe, "connect") as connect, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(probe.main(argv + ["--purpose", "survey", "--out", str(self.out)]), 2)
            connect.assert_not_called()
            runner.return_value.take_device_lock.assert_not_called()
        args = parse(["layertap", "--reward", "--purpose", "p", "--out", "d"])
        self.assertEqual((args.func, args.point, args.after_ms), (probe.cmd_layertap, None, 600))
        help_text = re.sub(r"\s", "", probe.build_parser()._subparsers._group_actions[0].choices["layertap"].format_help())
        for word in ("--dig-confirm", "--reward", "--point", "确认收获", "恭喜获得"):
            self.assertIn(word, help_text)

    def test_settings_back_arrow_only_from_the_other_tab(self):
        redeem = probe._android().redeem

        def other(title="设置", **kw):
            return self.page(title=title, nodes={redeem.ROW_LABEL: ROW_LABEL, **kw.pop("nodes", {})}, **kw)
        self.assertEqual(self.pagetap([other(), other()], ["--back"], title="设置"), 0, self.stderr)
        for name, bad in (("图像 tab", self.page(title="设置", nodes={redeem.IMAGE_CONTENT: [270, 80, 100, 30]})),
                          ("title with more", other(title="设置 控制")),
                          ("title not exactly", other(title="设 置"))):
            for stage, frames in (("decide", [bad, other()]), ("confirm", [other(), bad])):
                with self.subTest(case=name, stage=stage):
                    self.out = self.root / f"{name}-{stage}"
                    self.assert_refused(self.pagetap(frames, ["--back"], title="设置"), stage)

    def test_a_shop_like_back_arrow_needs_the_shop_price_check_on_the_observed_title(self):
        m = probe._android()
        shop = __import__("android.shop", fromlist=["shop"])
        arrow = {m.actions.BACK_ARROW: [37, 22, 40, 40]}

        def shop_page(title="美鸭梨商城", prices=(), **kw):
            return self.page(title=title, nodes=arrow, rows={shop.PRICE_GUARD: list(prices)}, **kw)
        price = [("100", [170, 86, 40, 20])]  # Codex sync review round 2: this price bands the arrow at (56,41)
        for given, title in (("美鸭梨", "美鸭梨商城"), ("美鸭梨商城", "美鸭梨商城"), ("商域", "商域")):
            for stage in ("decide", "confirm"):
                frames = [shop_page(title, price if stage == "decide" else ()),
                          shop_page(title, price if stage == "confirm" else ())]
                with self.subTest(given=given, title=title, stage=stage):
                    self.out = self.root / f"{given}-{title}-{stage}"
                    self.assert_refused(self.pagetap(frames, ["--back"], title=given), stage, probe.SHOP_GUARD)
                    self.assert_no_ocr_text("100")
        self.out = self.root / "unread"
        status = self.pagetap([shop_page(failed={shop.PRICE_GUARD}), shop_page()], ["--back"], title="美鸭梨")
        self.assert_refused(status, "decide", probe.SHOP_GUARD)
        self.out = self.root / "clear"
        self.assertEqual(self.pagetap([shop_page(), shop_page()], ["--back"], title="美鸭梨"), 0, self.stderr)

    def test_a_forbidden_word_is_judged_on_its_real_box_on_each_frame(self):
        """The shared guard unpatched: pages._forbidden_near over the 「全部恢复默认」 line read on each frame."""
        m = probe._android()
        redeem, real = m.redeem, self.real_guards[1]
        targets = {node: (title, make) for node, title, make, _box in self.survey_targets()}
        title, row = targets[redeem.ROW_USE]
        below = ROW_USE[1] + ROW_USE[3]
        clear = {m.pages.FORBIDDEN: [("全部恢复默认", [905, below + 45, 160, 30])]}  # 45 px below: outside the margin
        near = {m.pages.FORBIDDEN: [("全部恢复默认", [905, below + 30, 160, 30])]}  # 30 px below: inside it
        with mock.patch.object(m.pages, "_forbidden_near", side_effect=real):
            self.assertEqual(self.node_tap([row(rows=clear), row(rows=clear)], redeem.ROW_USE, title, "clear"), 0,
                             self.stderr)
            for stage, frames in (("decide", [row(rows=near), row(rows=clear)]),
                                  ("confirm", [row(rows=clear), row(rows=near)])):
                with self.subTest(stage=stage):
                    self.assert_refused(self.node_tap(frames, redeem.ROW_USE, title, f"near-{stage}"), stage,
                                        "恢复默认")
                    self.assert_no_ocr_text("全部恢复默认")

    def test_redeem_targets_take_the_tasks_page_state_on_both_frames(self):
        m = probe._android()
        redeem = m.redeem
        targets = {node: (title, make) for node, title, make, _box in self.survey_targets()}
        title, tab = targets[redeem.OTHER_TAB]
        on_other = {redeem.ROW_LABEL: ROW_LABEL}
        for name, bad in (("no image header", tab(nodes={redeem.IMAGE_CONTENT: None})),
                          ("already on 其他", tab(nodes=on_other)),
                          ("title not exactly 设置", self.page(title="设 置", nodes={  # redeem.settings_page
                              redeem.OTHER_TAB: OTHER_TAB, redeem.IMAGE_CONTENT: [270, 80, 100, 30]}))):
            for stage, frames in (("decide", [bad, tab()]), ("confirm", [tab(), bad])):
                with self.subTest(target="tab", case=name, stage=stage):
                    status = self.node_tap(frames, redeem.OTHER_TAB, title, f"tab-{name}-{stage}")
                    self.assert_refused(status, stage)
        title, row = targets[redeem.ROW_USE]
        faded = {redeem.ROW_LABEL: [("兑换码", ROW_HEADER)]}  # the row label cut by the fade: only the header reads
        for name, bad in (("faded row", row(rows=faded)),
                          ("two buttons", row(rows={redeem.ROW_USE: [("使用", ROW_USE), ("使用", [949, 300, 79, 34])]})),
                          ("no row label", row(rows={redeem.ROW_LABEL: []}))):
            for stage, frames in (("decide", [bad, row()]), ("confirm", [row(), bad])):
                with self.subTest(target="row", case=name, stage=stage):
                    status = self.node_tap(frames, redeem.ROW_USE, title, f"row-{name}-{stage}")
                    self.assertEqual(status, probe.STATUS_REFUSED, self.stderr)
                    self.assertEqual((self.clicks(), self.record["refused_at"]), ([], stage))
        title, modal = targets[m.actions.MODAL_CLOSE]
        banner = np.zeros((720, 1280, 3), np.uint8)
        x, y, w, h = redeem.BANNER_BAND
        pink = cv2.cvtColor(np.uint8([[[165, 100, 220]]]), cv2.COLOR_HSV2BGR)[0, 0]
        banner[y:y + h, x:x + w] = pink
        self.assertFalse(redeem.quiet(banner))
        def close_at(box):
            return FakeFrame(self.actions.Screen("modal", {"close": box}, title="兑换奖励"),
                             nodes={m.actions.MODAL_CLOSE: box})
        elsewhere = close_at([1100, 115, 36, 36])  # another popup's close mark, the modal's title still read behind it
        # The confirming box within the tolerance of the deciding one, which is itself just within the modal's ✕.
        edge, beyond = (close_at([MODAL_X[0] + d, *MODAL_X[1:]]) for d in (8, 16))
        for stage, frames in (("decide", [elsewhere, elsewhere]), ("confirm", [edge, beyond])):
            with self.subTest(target="close elsewhere", stage=stage):
                status = self.node_tap(frames, m.actions.MODAL_CLOSE, title, f"close-elsewhere-{stage}")
                self.assertEqual((status, self.clicks()), (probe.STATUS_REFUSED, []))
                self.assertEqual(self.record["refused_at"], stage)
        for stage, frames in (("decide", [modal(image=banner), modal()]), ("confirm", [modal(), modal(image=banner)])):
            with self.subTest(target="close", stage=stage):
                status = self.node_tap(frames, m.actions.MODAL_CLOSE, title, f"close-{stage}")
                self.assert_refused(status, stage)
                self.assertIn("banner", self.record["outcome"])

    def test_find_label_reads_a_bottom_row_whole_and_counts_a_block_once(self):
        bottom = [314, 655, 127, 27]  # a row right of the corner, crossing its top row
        frame = self.page(blocks=[("甄选礼包", bottom), ("旅行任务", [500, 300, 90, 30])])
        self.assertEqual(probe.find_label(frame, "甄选礼包"), (bottom, None))
        self.assertEqual(probe.find_label(frame, "旅行任务"), ([500, 300, 90, 30], None))  # read in both regions
        self.assertEqual(len(frame.rois), 4)

    def test_pagetap_back_arrow_is_compared_on_both_frames(self):
        status = self.pagetap([self.page(), self.page(back=(37, 40, 40, 40))], ["--back"])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertIn("moved", self.record["outcome"])
        self.out = self.root / "ok"
        self.assertEqual(self.pagetap([self.page(), self.page(back=(39, 23, 40, 40))], ["--back"]), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 39 + 19, 23 + 19, 0)])  # the confirming frame's box

    def test_ocr_rects_leave_out_the_uid_corner(self):
        self.assertEqual(probe.ocr_rects(), [[0, 0, 1280, 661], [260, 0, 1020, 720]])
        self.assertEqual(probe.ocr_rects([1000, 600, 280, 120]), [[1000, 600, 280, 120]])
        self.assertEqual(probe.ocr_rects([0, 0, 300, 100]), [[0, 0, 300, 100]])
        self.assertEqual(probe.ocr_rects([0, 600, 400, 120]), [[0, 600, 400, 61], [260, 600, 140, 120]])
        with self.assertRaises(probe.ProbeError):
            probe.ocr_rects([0, 680, 200, 40])  # wholly inside the corner

    def test_guard_label_names_the_word_never_the_line(self):
        self.assertIsNone(probe.guard_label(None))
        self.assertEqual(probe.guard_label(f"{SECRET}删除"), "删除")
        self.assertEqual(probe.guard_label(f"解锁{SECRET}颂歌"), "解锁.*颂歌")
        self.assertEqual(probe.guard_label("危险按钮"), "unnamed")
        for guard in self.real_guards:  # what the agent's guards return when their OCR could not run
            self.assertEqual(probe.guard_label(guard(lambda *_args: None, [1, 2, 3, 4])), "unchecked")

    # -- command line, lock and marker

    def test_command_line(self):
        parse = probe.build_parser().parse_args
        args = parse(["hudtap", "calendar", "--purpose", "p", "--out", "d"])
        self.assertEqual((args.func, args.action, args.after_ms), (probe.cmd_hudtap, "calendar", 600))
        for argv in (["hudtap", "map", "--purpose", "p", "--out", "d"],  # the minimap is not covered
                     ["pagetap", "--title", "t", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "t", "--back", "--text", "x", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "t", "--text", "x", "--roi", "1,2,3", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "t", "--text", "x", "--roi", "0,0,123456789,1", "--purpose", "p",
                      "--out", "d"],
                     ["pagetap", "--title", "t", "--text", "x", "--roi", "1200,0,100,10", "--purpose", "p", "--out", "d"],
                     ["hudtap", "menu", "--purpose", "p"]):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parse(argv)
        for argv in (["--raw", "hudtap", "menu", "--purpose", "p", "--out", "d"],
                     ["hudtap", "menu", "--purpose", "p", "--out", "d", "--after-ms", "-1"],
                     ["pagetap", "--title", "t", "--back", "--roi", "1,2,3,4", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "页面12345678", "--back", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", " ", "--back", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "奇迹之旅", "--text", "123456789", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "奇迹之旅", "--text", "领取", "--purpose", "p", "--out", "d"]):
            with self.subTest(argv), mock.patch.object(probe, "_runner_module") as runner, \
                    mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
                args = parse(argv)
                args.func(args)
            connect.assert_not_called()
            runner.return_value.take_device_lock.assert_not_called()

    def test_a_purpose_holding_eight_digits_is_refused_for_every_input_command(self):
        for argv in (["tap", "1", "2"], ["key", "4"], ["hudtap", "menu", "--out", "d"],
                     ["bgcheck", "--out", "b.jsonl"]):
            with self.subTest(argv), mock.patch.object(probe, "connect") as connect, \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(probe.main(argv + ["--purpose", "survey 12345678"]), 2)
            connect.assert_not_called()

    def test_the_touch_marker_blocks_every_input_command_until_cleared_on_a_free_reading(self):
        self.marker.write_text("{}", encoding="utf-8")
        target = probe._android().target
        with mock.patch.object(probe, "connect", side_effect=probe.ProbeError("connected")) as connect, \
                mock.patch("probe_taps.adb_touch_reading") as reading, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(probe.main(["tap", "1", "2", "--purpose", "p"]), 2)
            connect.assert_not_called()  # no flag: refused before connecting
            reading.return_value = target.touch_snapshot(touch_dump(held=True))
            self.assertEqual(probe.main(["--clear-touch-marker", "tap", "1", "2", "--purpose", "p"]), 2)
            connect.assert_not_called()
            self.assertTrue(self.marker.exists())  # still held: the marker stays
            reading.return_value = target.touch_snapshot(FREE)
            probe.main(["--clear-touch-marker", "tap", "1", "2", "--purpose", "p"])
            self.assertFalse(self.marker.exists())
            connect.assert_called_once()  # the command then runs
        self.marker.write_text("{}", encoding="utf-8")
        with mock.patch.object(probe, "connect", side_effect=probe.ProbeError("connected")) as connect, \
                contextlib.redirect_stderr(io.StringIO()):
            probe.main(["shell", "focus"])  # a read-only command (no --purpose) is not blocked
        connect.assert_called_once()

    def test_guarded_commands_hold_the_device_lock_and_read_the_device_before_connecting(self):
        order = []
        error = type("RunnerError", (Exception,), {})
        lock = mock.Mock(close=lambda: order.append("unlock"))
        runner = mock.Mock(take_device_lock=lambda serial: (order.append(("lock", serial)), lock)[1], RunnerError=error)
        recognizer = mock.Mock(release=lambda: order.append("release"))
        args = probe.build_parser().parse_args(["--serial", "s", "hudtap", "menu", "--purpose", "p", "--out", "d"])
        with mock.patch.object(probe, "_runner_module", return_value=runner), \
                mock.patch("probe_taps.adb_touch_reading",
                           side_effect=lambda a: order.append("read") or probe._android().target.touch_snapshot(FREE)), \
                mock.patch.object(probe, "connect", side_effect=lambda a: order.append("connect") or mock.Mock()), \
                mock.patch.object(probe, "Recognizer", return_value=recognizer) as make, \
                mock.patch.object(probe, "guarded_tap", side_effect=lambda *a: order.append("tap") or 0):
            self.assertEqual(probe.cmd_hudtap(args), 0)
        self.assertEqual(order, [("lock", "s"), "read", "connect", "tap", "release", "unlock"])
        self.assertTrue(make.call_args.kwargs["android_layer"])
        with mock.patch.object(probe, "_runner_module", return_value=runner), \
                mock.patch("probe_taps.adb_touch_reading",
                           return_value=probe._android().target.touch_snapshot(touch_dump(held=True))), \
                mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
            probe.cmd_hudtap(args)
        connect.assert_not_called()  # a held contact: no connection, so no sizing screenshot
        busy = mock.Mock(take_device_lock=mock.Mock(side_effect=error("busy")), RunnerError=error)
        with mock.patch.object(probe, "_runner_module", return_value=busy), \
                mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
            probe.cmd_hudtap(args)
        connect.assert_not_called()

    def test_frames_are_saved_under_a_non_ascii_folder_also_where_cv2_imwrite_cannot_open_it(self):
        # Windows CI (P4): OpenCV's imwrite opens the path with the narrow-character API and fails on a non-ASCII one
        # (it returns False), so every guarded tap whose --out held Chinese was refused at its deciding frame ("the
        # frame could not be saved"). Simulated here: imwrite refuses such paths; probe.save_frame still writes.
        real = cv2.imwrite
        frame = np.full((4, 6, 3), 7, np.uint8)
        folder = self.root / "设置 其他"
        folder.mkdir()
        with mock.patch.object(cv2, "imwrite", side_effect=lambda path, *a, **k: str(path).isascii() and real(
                path, *a, **k)):
            self.assertEqual(probe.save_frame(folder, "decide", frame), "decide.png")
        saved = cv2.imdecode(np.frombuffer((folder / "decide.png").read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        self.assertTrue(np.array_equal(saved, frame))  # lossless PNG
        self.assertIsNone(probe.save_frame(folder, "none", None))

    def test_the_runner_lock_is_the_one_the_client_takes(self):
        # The host-unique Android device lock (android.device.take_device_lock, DEVICE_LOCK_PATH; step P2), whatever
        # the serial: the old per-serial lock file name is gone (docs/android-on-upstream-design.md 3.2).
        runner = probe._runner_module()
        probe._android()  # agent/ on sys.path
        from android import device
        handle = object()
        with mock.patch.object(device, "take_device_lock", return_value=handle) as take:
            self.assertIs(runner.take_device_lock("127.0.0.1:5555"), handle)
            self.assertIs(runner.take_device_lock("emulator-5554"), handle)
        self.assertEqual([c.args for c in take.call_args_list], [(), ()])
        self.assertEqual(device.DEVICE_LOCK_PATH.as_posix(), "/tmp/maanikki-android.lock")
        self.assertFalse(hasattr(runner, "device_lock_path"))


if __name__ == "__main__":
    unittest.main()

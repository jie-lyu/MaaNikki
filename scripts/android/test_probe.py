"""Offline tests of the Android probe: python -I scripts/android/test_probe.py

No device, adb or game: the controller is a fake that records what the probe would send. Kept out
of scripts/test_*.py so the Windows offline gate (scripts/run_offline_tests.py) does not pick it up.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("android_probe", HERE / "probe.py")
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
    """A TOUCH_READING output in the form host.android.target reads (BlueStacks Air, Android 13)."""
    queue = f"  RecentQueue: length={len(events)}\n" + "".join(
        f"    MotionEvent(deviceId=-1, eventTime={time}, source=TOUCHSCREEN, displayId=0, action={action}, "
        f"actionButton=0x00000000, pointers=[0: (1.0, 2.0)]), policyFlags=0x6b000000, age=10ms\n"
        for action, time in events) if events else "  RecentQueue: <empty>\n"
    return f"{boot}\n__input__\n{TOUCH_HELD if held else TOUCH_NONE}{queue}  PendingEvent: <none>\n  InboundQueue: <empty>\n"


FREE = touch_dump()
LIFTED = touch_dump(events=OWN_TAP)
READINGS = (FREE, FREE, FREE, LIFTED)  # before deciding, before confirming, before the tap; then the lift


class TouchController(FakeController):
    """FakeController whose touch readings come from a list (the last one repeats) and whose capture succeeds;
    ``slow_focus`` (seconds, reads): focus queries made after that many readings take that long."""

    def __init__(self, readings, slow_focus=None, **kwargs):
        super().__init__(**kwargs)
        self.readings, self.reads, self.slow_focus = list(readings), 0, slow_focus

    def post_shell(self, command, timeout):
        if command == probe._android().target.TOUCH_READING:
            self.reads += 1
            return Job(True, self.readings.pop(0) if len(self.readings) > 1 else self.readings[0])
        if self.slow_focus and "dumpsys window" in command and self.reads >= self.slow_focus[1]:
            import time
            time.sleep(self.slow_focus[0])
        return super().post_shell(command, timeout)

    def post_screencap(self):
        self.events.append(("screencap",))
        return Job(True, np.zeros((720, 1280, 3), np.uint8))


class FakeFrame:
    """One captured frame as the guarded taps see it: the patched agent functions read its fields; called as
    ``recognize(node, override)`` it answers the text OCR (actions.EXPOSED_TEXT) with its blocks inside the roi, and
    a SURVEY_NODES node with ``nodes``' box for it."""

    def __init__(self, screen, *, exposed=None, duck=None, word=None, blocks=(), nodes=None):
        self.screen, self.exposed, self.duck, self.word, self.blocks = screen, exposed, duck, word, list(blocks)
        self.nodes, self.rois = dict(nodes or {}), []

    def __call__(self, node, override=None):
        from types import SimpleNamespace
        a = probe._android().actions
        # also the quit and modal vetoes confirm_shortcut runs on a shortcut's confirming frame (a miss by default)
        if node in self.nodes or node in probe.SURVEY_NODES or node in (a.QUIT_TITLE, a.QUIT_CANCEL, a.MODAL_CLOSE):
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


class FakeRecognizer:
    def __init__(self, frames):
        self.frames, self.last_frame, self.judged = list(frames), None, 0

    def on_one_frame(self, function):
        frame = self.frames.pop(0)
        self.judged += 1
        self.last_frame = np.full((720, 1280, 3), self.judged, np.uint8)
        return function(frame)


SHOP_POINT = [797, 40]  # a shortcut's target: the point above its label
DUCK = [30, 20, 54, 54]
SECRET = "秘密文字"  # OCR text a fake frame reads: it must never reach a record, the input log or the output
TASK_TAB = [20, 310, 100, 30]  # 旅行任务 on the 奇迹之旅 page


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
            mock.patch.object(m.pages, "_forbidden_near", side_effect=lambda frame, box: frame.word),
            mock.patch.object(probe, "RELEASE_PAUSE_S", 0),
            mock.patch.object(probe, "TOUCH_MARKER", self.marker),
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

    def run_tap(self, argv, spec, frames, readings, **controller):
        controller = TouchController(readings, **controller)
        device = probe.Device(controller, probe.InputLog(self.log_path, "survey test"))
        device.serial = "127.0.0.1:5555"
        self.controller, self.recognizer = controller, FakeRecognizer(frames)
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
                                           "explicit_up": False, "release_failed": []})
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
            self.assertIsNone(re.search(self.pages.FORBIDDEN_WORDS, label), label)
            self.assertIsNone(re.search("领取|购买|兑换|充值|抽|补签|一键", label), label)
            for title in titles:
                probe.PageTap(title, False, label)
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("美鸭梨挖掘", False, None, node="MaaNikki_Android_MenuMail")  # only on 美鸭梨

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
                mock.patch.object(probe, "adb_touch_reading") as reading, contextlib.redirect_stderr(io.StringIO()):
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
                mock.patch.object(probe, "adb_touch_reading",
                                  side_effect=lambda a: order.append("read") or probe._android().target.touch_snapshot(FREE)), \
                mock.patch.object(probe, "connect", side_effect=lambda a: order.append("connect") or mock.Mock()), \
                mock.patch.object(probe, "Recognizer", return_value=recognizer) as make, \
                mock.patch.object(probe, "guarded_tap", side_effect=lambda *a: order.append("tap") or 0):
            self.assertEqual(probe.cmd_hudtap(args), 0)
        self.assertEqual(order, [("lock", "s"), "read", "connect", "tap", "release", "unlock"])
        self.assertTrue(make.call_args.kwargs["android_layer"])
        with mock.patch.object(probe, "_runner_module", return_value=runner), \
                mock.patch.object(probe, "adb_touch_reading",
                                  return_value=probe._android().target.touch_snapshot(touch_dump(held=True))), \
                mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
            probe.cmd_hudtap(args)
        connect.assert_not_called()  # a held contact: no connection, so no sizing screenshot
        busy = mock.Mock(take_device_lock=mock.Mock(side_effect=error("busy")), RunnerError=error)
        with mock.patch.object(probe, "_runner_module", return_value=busy), \
                mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
            probe.cmd_hudtap(args)
        connect.assert_not_called()

    def test_the_runner_lock_is_the_one_the_client_takes(self):
        runner = probe._runner_module()
        self.assertTrue(callable(runner.take_device_lock))
        self.assertEqual(runner.device_lock_path("127.0.0.1:5555", Path("/x")).name, "maanikki-android-127.0.0.1_5555.lock")


if __name__ == "__main__":
    unittest.main()

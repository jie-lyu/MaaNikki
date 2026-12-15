"""Android 拍照 for 朝夕心愿 / 星海拾光 (agent/android/photo.py): python scripts/test_android_photo.py"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from android import actions, claim_records, daily, options, pages, photo, reward_layer  # noqa: E402
from android.actions import Screen  # noqa: E402
from android.claim_records import RecordError  # noqa: E402

HOLD = photo.hold_quiet  # the real one (TakeBase replaces it with a Mock)

NOW = datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc)  # 14:00 at UTC+8: the fake clock of the take tests
TODAY = "2026-12-12T04:12:27+00:00"  # 12:12 at UTC+8, the same game day as NOW
KEY = "0123456789abcdef"  # a made-up account key (never derived from a UID here)
CAMERA = Screen("page", {"back": [37, 22, 40, 40]}, title=photo.TITLE)
HUD = Screen("hud", {"duck": [24, 12, 66, 66]})
# risk 708: the title both stops of 2026-12-11 (12:48:46, 12:53:33) read, every other condition of ready holding
MODE = Screen("page", {"back": [37, 22, 40, 40]}, title="大喵相机·普通模式")
OTHER_MODE = Screen("page", {"back": [37, 22, 40, 40]}, title="大喵相机·人像模式")


def logger(rt):
    """``rt.log`` as AndroidRuntime.log takes it: the detail lines (daily.claim's claim reads, plan risk 703) kept apart
    in ``rt.details``, the shown lines in ``rt.logs`` as before."""
    rt.details = []
    return lambda text, *, detail=False, ui_text=None, live=False: (rt.details if detail else rt.logs).append(text)


def frame(disk=(215, 222, 226), background=(90, 70, 60)):
    """A 1280x720 BGR frame with the shutter's flat disk (radius 38) at its place over ``background``."""
    image = np.zeros((720, 1280, 3), np.uint8)
    image[:] = background
    yy, xx = np.mgrid[0:720, 0:1280]
    image[np.hypot(xx - photo.SHUTTER_CENTRE[0], yy - photo.SHUTTER_CENTRE[1]) <= 38] = disk
    return image


def result(hit, box=None, rows=()):
    rows = [SimpleNamespace(text=text, box=list(b)) for text, b in rows]
    return SimpleNamespace(hit=hit, box=box, best_result=rows[0] if rows else None, filtered_results=rows)


def recognizer(*, shutter=(1167, 337, 52, 52), forbidden=False, text=(), missing=()):
    """Node answers for a camera frame: the shutter's ColorMatch box (None: no hit), the shared FORBIDDEN read, OCR
    blocks over the shutter; ``missing``: nodes whose recognition could not run."""
    def recognize(node, override=None, image=None):
        if node in missing:
            return None
        if node == photo.SHUTTER:
            return result(shutter is not None, list(shutter) if shutter else None)
        if node == pages.FORBIDDEN:
            return result(forbidden, [600, 300, 60, 30] if forbidden else None)
        if node == actions.EXPOSED_TEXT:
            assert override == {"roi": list(photo.SHUTTER_CLEAR)}
            return result(bool(text), None, text)
        raise AssertionError(node)
    return recognize


class ShutterTests(unittest.TestCase):
    def test_the_flat_disk_is_lit(self):
        self.assertTrue(photo.shutter_lit(frame()))
        self.assertTrue(photo.shutter_lit(frame(disk=(213, 220, 223))))  # the device's second look
        self.assertTrue(photo.shutter_lit(frame(disk=(215, 227, 233))))  # and its first

    def test_a_dimmed_covered_or_uneven_disk_is_not(self):
        self.assertFalse(photo.shutter_lit(frame(disk=(150, 155, 158))))  # a dialog's dimming
        crossed = frame()
        crossed[355:371, 1150:1240] = (40, 40, 40)  # a bar across it
        self.assertFalse(photo.shutter_lit(crossed))
        speckled = frame()
        speckled[340:390:6, 1170:1220:6] = (60, 60, 60)  # text-like strokes
        self.assertFalse(photo.shutter_lit(speckled))
        self.assertFalse(photo.shutter_lit(frame(disk=(90, 70, 60))))  # no disk
        self.assertFalse(photo.shutter_lit(None))
        self.assertFalse(photo.shutter_lit(np.zeros((360, 640, 3), np.uint8)))

    def test_text_over_the_shutter(self):
        self.assertIsNone(photo.text_over_shutter(recognizer()))
        self.assertIsNone(photo.text_over_shutter(recognizer(text=[("O", (1180, 350, 20, 20))])))  # the disk's art
        self.assertEqual(photo.text_over_shutter(recognizer(text=[("确", (1180, 350, 20, 20))])), "text")
        self.assertEqual(photo.text_over_shutter(recognizer(text=[("OK", (1180, 350, 20, 20))])), "text")
        self.assertEqual(photo.text_over_shutter(recognizer(missing={actions.EXPOSED_TEXT})), "check")


class ReadyTests(unittest.TestCase):
    def test_the_camera_page_with_the_whole_state_is_ready(self):
        self.assertTrue(photo.ready(CAMERA, frame(), recognizer()))

    def test_anything_missing_is_not_ready(self):
        cases = {
            "the HUD": (HUD, frame(), recognizer()),
            "another page": (Screen("page", {}, title="大喵相机设置"), frame(), recognizer()),
            "no screen": (None, frame(), recognizer()),
            "the disk dimmed": (CAMERA, frame(disk=(150, 155, 158)), recognizer()),
            "no shutter match": (CAMERA, frame(), recognizer(shutter=None)),
            "the match elsewhere": (CAMERA, frame(), recognizer(shutter=(1120, 337, 52, 52))),
            "the match unread": (CAMERA, frame(), recognizer(missing={photo.SHUTTER})),
            "a forbidden word": (CAMERA, frame(), recognizer(forbidden=True)),
            "the forbidden read failed": (CAMERA, frame(), recognizer(missing={pages.FORBIDDEN})),
            "text over the shutter": (CAMERA, frame(), recognizer(text=[("确认", (1170, 350, 40, 20))])),
            "the text read failed": (CAMERA, frame(), recognizer(missing={actions.EXPOSED_TEXT})),
        }
        for name, (screen, image, recognize) in cases.items():
            with self.subTest(name):
                self.assertFalse(photo.ready(screen, image, recognize))

    def test_the_camera_titles(self):
        """Risk 708: exactly 「大喵相机」 or 「大喵相机·普通模式」 (whitespace aside); another suffix is another mode."""
        for title in ("大喵相机", "大喵相机·普通模式", "大喵相机 · 普通模式", "大喵相机· 普通模式", " 大喵相机·普通模式 "):
            with self.subTest(title):
                self.assertTrue(photo.ready(Screen("page", {"back": [37, 22, 40, 40]}, title=title), frame(),
                                            recognizer()))
        for title in ("大喵相机·人像模式", "大喵相机普通模式", "大喵相机・普通模式", "大喵相机·普通模式2", "大喵相机·",
                      "大喵相机·普通", "相机·普通模式", "大喵相机·普通模式·人像"):
            with self.subTest(title):
                self.assertFalse(photo.ready(Screen("page", {"back": [37, 22, 40, 40]}, title=title), frame(),
                                             recognizer()))
        self.assertFalse(photo.ready(Screen("unknown", {}, title="大喵相机·普通模式"), frame(), recognizer()))

    def test_the_mode_title_needs_the_whole_state_too(self):
        """Risk 708: nothing else of ready loosened for the mode title."""
        cases = {
            "the disk dimmed": (frame(disk=(150, 155, 158)), recognizer()),
            "no shutter match": (frame(), recognizer(shutter=None)),
            "the match elsewhere": (frame(), recognizer(shutter=(1120, 337, 52, 52))),
            "a forbidden word": (frame(), recognizer(forbidden=True)),
            "the forbidden read failed": (frame(), recognizer(missing={pages.FORBIDDEN})),
            "text over the shutter": (frame(), recognizer(text=[("确认", (1170, 350, 40, 20))])),
        }
        self.assertTrue(photo.ready(MODE, frame(), recognizer()))
        for name, (image, recognize) in cases.items():
            with self.subTest(name):
                self.assertFalse(photo.ready(MODE, image, recognize))

    def test_left_page_with_the_title_set(self):
        """Risk 708: after the camera's back arrow, either camera title is still the camera page (waited through);
        another page, another mode's title included, has left it."""
        self.assertTrue(pages.title_is("大喵相机 · 普通模式", photo.TITLES))
        self.assertFalse(pages.title_is("大喵相机·人像模式", photo.TITLES))
        self.assertEqual(pages.title_name(photo.TITLES), "大喵相机")
        for seen, expected in ((MODE, "timeout"), (CAMERA, "timeout"), (OTHER_MODE, "left"), (HUD, "left")):
            with self.subTest(seen.title):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=lambda _frame: True, pause=lambda _s: None)
                with patch.object(pages, "screen_now", return_value=(seen, "f", recognizer())):
                    outcome, _frame, _screen = pages.left_page(rt, photo.TITLES, seconds=0)
                self.assertEqual(outcome, expected)

    def test_accept_reads_the_screen_again(self):
        with patch.object(actions, "read_screen", return_value=CAMERA) as read:
            self.assertTrue(photo.accept(frame(), recognizer()))
        read.assert_called_once()
        with patch.object(actions, "read_screen", return_value=HUD):
            self.assertFalse(photo.accept(frame(), recognizer()))


class Binding:
    def __init__(self, valid=True):
        self.key, self.valid_ = KEY, valid

    def valid(self, _rt):
        return self.valid_


class TakeBase(unittest.TestCase):
    """photo.take with the pages helpers replaced: what is opened, tapped, recorded and ended (helpers only)."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.sent = 0
        self.taps = []
        self.ended = Mock()
        from android import device
        self.state, self.held = device.DeviceInputState(None), Mock()  # risk 735: the quiet window's own state
        for patcher in (patch.object(photo, "end_run", self.ended),
                        patch("android.realm.now", return_value=NOW),  # mid game day: no reset margin
                        patch.object(device, "device_input", return_value=self.state),
                        patch.object(photo, "hold_quiet", self.held)):
            patcher.start()
            self.addCleanup(patcher.stop)

    @property
    def record_file(self):
        from android.account import record_path
        return record_path(self.root, KEY, photo.RECORD_NAME)

    def record(self):
        return json.loads(self.record_file.read_text(encoding="utf-8"))["pending"] if self.record_file.exists() \
            else None

    def set_record(self, sent_at, **extra):
        self.record_file.parent.mkdir(parents=True, exist_ok=True)
        self.record_file.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                                "pending": {photo.KEY: {"sent_at": sent_at, **extra}}}),
                                    encoding="utf-8")

    def rt(self):
        rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), key=Mock(return_value=True))
        rt.log = logger(rt)
        return rt

    def tap(self, outcome=True, sends=True):
        def tap_on_page(rt, title, node, **kwargs):
            self.taps.append((title, node, {**kwargs, "quiet_left": self.state.quiet_left()}))
            if sends:
                self.sent += 1
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return tap_on_page

    def take(self, rt, *, tap=None, wait=(CAMERA, "f", None), binding=None, after=True, wish_open=False):
        def after_shutter(rt_, shot=None):
            if isinstance(after, BaseException):
                raise after
            rt_.stopped = getattr(rt_, "stopped_after", rt_.stopped) if after is False else rt_.stopped
            return after
        with patch.object(pages, "wait_screen", return_value=wait) as waited, \
                patch.object(pages, "tap_on_page", side_effect=tap or self.tap()), \
                patch.object(photo, "after_shutter", side_effect=after_shutter) as self.after:
            outcome = photo.take(rt, self.root, binding or Binding(), lambda: self.sent, wish_open)
        return outcome, waited


    def today(self):
        """The fake clock: the record's entry is of the current game day (NOW, set for every test in setUp)."""
        return patch.object(daily, "sent_on_earlier_day", return_value=False)


class TakeTests(TakeBase):
    """photo.take: the first press, its record and the ways it stops."""

    def test_one_shutter_then_back_to_the_hud(self):
        rt = self.rt()
        outcome, _waited = self.take(rt)
        self.assertTrue(outcome)
        rt.key.assert_called_once_with("camera")
        self.assertEqual(len(self.taps), 1)
        title, node, kwargs = self.taps[0]
        self.assertEqual((title, node), (photo.TITLES, photo.SHUTTER))
        self.assertEqual((kwargs["retry"], kwargs["exact"]), (False, True))
        self.assertIs(kwargs["accept"].__func__, photo.Shot.accept)  # photo.accept, keeping the tap frames
        self.assertIs(self.after.call_args.args[0], rt)
        self.assertIsInstance(self.after.call_args.args[1], photo.Shot)
        self.assertEqual(self.record()[photo.KEY]["presses"], 1)
        self.ended.assert_not_called()
        self.assertEqual(set(self.record()), {photo.KEY})  # kept: today's photo
        self.assertTrue(any("已回到大世界" in text for text in rt.logs), rt.logs)

    def test_an_unseen_screen_after_the_shutter_saves_its_frame_then_ends_the_run(self):
        rt = self.rt()
        order = []
        rt.diagnostic = Mock(side_effect=lambda *a, **k: order.append("saved"))
        self.ended.side_effect = lambda _rt: order.append("ended")
        with self.assertRaises(photo.Stop) as caught:
            self.take(rt, after=pages.FrameMismatch("按快门之后等照片预览时出现了不该出现的画面", HUD, "frame x", None))
        self.assertEqual(order, ["saved", "ended"])
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "frame x")
        self.assertIn("按了一次快门", str(caught.exception))
        self.assertTrue(any("不该出现的画面" in text for text in rt.logs), rt.logs)
        self.assertEqual(set(self.record()), {photo.KEY})
        self.record_file.unlink()  # a new game day for the next two
        rt = self.rt()
        rt.diagnostic = Mock()
        self.ended.reset_mock()
        with self.assertRaises(photo.Stop):
            self.take(rt, after=photo.Stop("x", ["a", "b"]))
        self.assertEqual([c.kwargs["image"] for c in rt.diagnostic.call_args_list], ["a", "b"])
        self.ended.assert_called_once_with(rt)
        self.ended.reset_mock()
        self.record_file.unlink()
        with self.assertRaises(RuntimeError):  # anything else after the shutter ends the run too
            self.take(self.rt(), after=RuntimeError("lost"))
        self.ended.assert_called_once()

    def test_a_stop_after_the_shutter_saves_the_tap_frames_and_every_waited_frame_once(self):
        rt = SimpleNamespace(diagnostic=Mock(), log=Mock())
        shot = photo.Shot()
        shot.before, shot.after = ["d", "c"], ["w1", "w2"]
        photo.stop_after_shutter(rt, "x", ["w2", "e"], shot)
        self.assertEqual([(c.args[0], c.kwargs["image"]) for c in rt.diagnostic.call_args_list],
                         [("android_photo_before_shutter_0", "d"), ("android_photo_before_shutter_1", "c"),
                          ("android_photo_after_shutter_0", "w1"), ("android_photo_after_shutter_1", "w2"),
                          ("android_photo_after_shutter_2", "e")])
        self.ended.assert_called_once_with(rt)

    def test_a_stop_after_the_shutter_returns_none_and_keeps_the_record(self):
        rt = self.rt()
        rt.stopped_after = True
        outcome, _waited = self.take(rt, after=False)
        self.assertIsNone(outcome)
        self.assertEqual(set(self.record()), {photo.KEY})

    def test_a_false_while_running_after_the_shutter_saves_and_ends_the_run(self):
        """Review r1, 6: after_shutter's False with the run still running (a capture that failed) is a failure
        after the shutter: the press's frames saved, the run ended, Stop."""
        rt = self.rt()
        rt.stopped_after = False
        rt.diagnostic = Mock()
        with self.assertRaises(photo.Stop) as caught:
            self.take(rt, after=False)
        self.assertIn("截不到画面", str(caught.exception))
        self.ended.assert_called_once_with(rt)
        rt = self.rt()
        rt.diagnostic = Mock()
        self.ended.reset_mock()
        self.record_file.unlink()
        with self.assertRaises(RuntimeError):
            self.take(rt, after=RuntimeError("lost"))
        self.ended.assert_called_once_with(rt)

    def test_the_camera_page_wait(self):
        rt = self.rt()
        with patch.object(pages, "wait_screen", return_value=None) as waited:
            self.assertIsNone(photo.open_camera(rt))
        args = waited.call_args.args
        self.assertIs(args[2], photo.ready)
        source = args[3]
        self.assertTrue(source(HUD, None, None))
        self.assertTrue(source(CAMERA, None, None))
        self.assertTrue(source(MODE, None, None))
        self.assertFalse(source(OTHER_MODE, None, None))
        self.assertFalse(source(Screen("page", {}, title="美鸭梨"), None, None))
        self.assertFalse(source(Screen("unknown", reason="x"), None, None))
        self.assertEqual(args[4], photo.OPEN_WAIT)

    def test_a_photo_recorded_today_is_not_taken_again(self):
        self.set_record("2026-12-12T04:12:27+00:00", presses=1)
        rt = self.rt()
        with self.today():
            outcome, _waited = self.take(rt, wish_open=True)
        self.assertTrue(outcome)
        rt.key.assert_not_called()
        self.assertEqual(self.taps, [])
        self.assertTrue(any("今天（游戏日）已经按过快门" in text for text in rt.logs), rt.logs)

    def test_an_earlier_days_record_is_cleared_and_todays_photo_taken(self):
        self.set_record((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds"))
        rt = self.rt()
        self.assertTrue(self.take(rt)[0])
        self.assertEqual(len(self.taps), 1)
        sent_at = datetime.fromisoformat(self.record()[photo.KEY]["sent_at"])
        self.assertLess(datetime.now(timezone.utc) - sent_at, timedelta(minutes=5))

    def test_an_earlier_days_record_on_a_void_binding_stops(self):
        self.set_record((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds"))
        rt = self.rt()
        with self.assertRaises(photo.Stop):
            self.take(rt, binding=Binding(valid=False))
        rt.key.assert_not_called()
        self.assertEqual(self.taps, [])

    def test_a_void_binding_after_opening_sends_no_shutter(self):
        rt = self.rt()
        with self.assertRaises(photo.Stop) as caught:
            self.take(rt, binding=Binding(valid=False))
        self.assertIn("没有按快门", str(caught.exception))
        self.assertEqual(self.taps, [])
        self.assertIsNone(self.record())
        self.ended.assert_not_called()

    def test_a_refused_shutter_takes_the_record_back(self):
        """Risk 709: a refused shutter, proven unsent and its record taken back, is StepNotDone with the refusal."""
        rt = self.rt()
        refusal = pages.FrameMismatch("x", CAMERA, "f", None)
        with self.assertRaises(claim_records.StepNotDone) as caught:
            self.take(rt, tap=self.tap(refusal, sends=False))
        self.assertIs(caught.exception.error, refusal)
        self.assertEqual(self.record(), {})
        self.ended.assert_not_called()

    def test_a_refusal_stays_final_unless_proven_unsent_and_unrecorded(self):
        """Risk 709, each condition of StepNotDone after the shutter's tap call: the count moved, the count
        unreadable, the record not taken back (its removal failed), the record unreadable, another error type."""
        refusal = pages.FrameMismatch("x", CAMERA, "f", None)
        with self.subTest("the count moved"):
            self.sent = 0
            with self.assertRaises(pages.FrameMismatch):
                self.take(self.rt(), tap=self.tap(refusal, sends=True))
            self.assertEqual(set(self.record()), {photo.KEY})
            self.ended.assert_called_once()
        self.record_file.unlink()
        self.ended.reset_mock()
        with self.subTest("the count unreadable"):
            with patch.object(pages, "wait_screen", return_value=(CAMERA, "f", None)), \
                    patch.object(pages, "tap_on_page", side_effect=refusal):
                with self.assertRaises(pages.FrameMismatch):
                    photo.take(self.rt(), self.root, Binding(), lambda: None)
            self.ended.assert_called_once()
        self.record_file.unlink()
        self.ended.reset_mock()
        with self.subTest("the record kept"):
            written = photo.PhotoRecord.put

            def put(record, entry):  # the press is written; its removal fails
                if entry is None:
                    raise RecordError("x")
                written(record, entry)
            with patch.object(photo.PhotoRecord, "put", put):
                with self.assertRaises(pages.FrameMismatch):
                    self.take(self.rt(), tap=self.tap(refusal, sends=False))
            self.assertEqual(set(self.record()), {photo.KEY})
            self.ended.assert_not_called()
        self.record_file.unlink()
        with self.subTest("the record unreadable"):
            with patch.object(claim_records, "not_recorded", return_value=False) as judged:
                with self.assertRaises(pages.FrameMismatch):
                    self.take(self.rt(), tap=self.tap(refusal, sends=False))
            self.assertEqual(judged.call_args.args[0], judged.call_args.args[1])  # the counts as read
            self.assertEqual(judged.call_args.args[3], photo.KEY)
        with self.subTest("another error"):
            with self.assertRaises(RuntimeError):
                self.take(self.rt(), tap=self.tap(RuntimeError("x"), sends=False))

    def test_not_recorded(self):
        """claim_records.not_recorded, a mutation per condition: both counts read and equal, the key absent on a
        fresh read; an unreadable record counts as recorded."""
        empty = SimpleNamespace(load=lambda: {"pending": {}})
        held = SimpleNamespace(load=lambda: {"pending": {photo.KEY: {"sent_at": "x"}}})

        def broken():
            raise RecordError("x")
        self.assertTrue(claim_records.not_recorded(3, 3, empty, photo.KEY))
        self.assertFalse(claim_records.not_recorded(3, 4, empty, photo.KEY))
        self.assertFalse(claim_records.not_recorded(None, 3, empty, photo.KEY))
        self.assertFalse(claim_records.not_recorded(3, None, empty, photo.KEY))
        self.assertFalse(claim_records.not_recorded(None, None, empty, photo.KEY))
        self.assertFalse(claim_records.not_recorded(3, 3, held, photo.KEY))
        self.assertFalse(claim_records.not_recorded(3, 3, SimpleNamespace(load=broken), photo.KEY))
        self.assertFalse(claim_records.not_recorded(3, 3, SimpleNamespace(load=lambda: {}), photo.KEY))

    def test_a_stop_on_the_way_to_the_camera_is_step_not_done(self):
        """Risk 709: a stop while the camera opens (nothing recorded yet) is StepNotDone; the account check is not."""
        mismatch = pages.FrameMismatch("打开相机时出现了不该出现的画面", MODE, "f", None)
        for error in (mismatch, photo.Stop("x", ["f"]), actions.ScreenUnrecognised("x")):
            with self.subTest(type(error).__name__):
                with patch.object(pages, "wait_screen", side_effect=error):
                    with self.assertRaises(claim_records.StepNotDone) as caught:
                        photo.take(self.rt(), self.root, Binding(), lambda: self.sent)
                self.assertIs(caught.exception.error, error)
                self.assertIsNone(self.record())
        with patch.object(pages, "wait_screen", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                photo.take(self.rt(), self.root, Binding(), lambda: self.sent)
        with self.assertRaises(photo.Stop) as caught:
            self.take(self.rt(), binding=Binding(valid=False))
        self.assertNotIsInstance(caught.exception, claim_records.StepNotDone)
        self.ended.assert_not_called()

    def test_a_stop_after_the_shutter_is_never_step_not_done(self):
        rt = self.rt()
        rt.diagnostic = Mock()
        with self.assertRaises(photo.Stop):
            self.take(rt, after=photo.Stop("x", ["f"]))
        self.assertEqual(set(self.record()), {photo.KEY})

    def test_a_stop_before_the_shutter_takes_the_record_back(self):
        rt = self.rt()
        outcome, _waited = self.take(rt, tap=self.tap(False, sends=False))
        self.assertIsNone(outcome)
        self.assertEqual(self.record(), {})
        self.ended.assert_not_called()

    def test_an_error_after_an_input_went_out_keeps_the_record_and_ends_the_run(self):
        rt = self.rt()
        with self.assertRaises(RuntimeError):
            self.take(rt, tap=self.tap(RuntimeError("lost"), sends=True))
        self.after.assert_not_called()
        self.assertEqual(set(self.record()), {photo.KEY})
        self.ended.assert_called_once_with(rt)

    def test_an_unreadable_input_count_keeps_the_record_and_ends_the_run(self):
        rt = self.rt()
        with patch.object(pages, "wait_screen", return_value=(CAMERA, "f", None)), \
                patch.object(pages, "tap_on_page", side_effect=RuntimeError("lost")):
            with self.assertRaises(RuntimeError):
                photo.take(rt, self.root, Binding(), lambda: None)
        self.assertEqual(set(self.record()), {photo.KEY})
        self.ended.assert_called_once_with(rt)

    def test_a_record_that_cannot_be_written_sends_no_shutter(self):
        rt = self.rt()
        with patch.object(photo.PhotoRecord, "put", side_effect=RecordError(photo.RECORD_BROKEN)):
            with self.assertRaises(RecordError):
                self.take(rt)
        self.assertEqual(self.taps, [])
        self.ended.assert_not_called()

    def test_a_broken_record_opens_nothing(self):
        self.record_file.parent.mkdir(parents=True, exist_ok=True)
        self.record_file.write_text("{", encoding="utf-8")
        rt = self.rt()
        with self.assertRaises(RecordError):
            self.take(rt)
        rt.key.assert_not_called()

    def test_a_camera_that_does_not_open_sends_nothing_more(self):
        rt = self.rt()
        rt.key = Mock(return_value=False)
        outcome, _waited = self.take(rt)
        self.assertIsNone(outcome)
        self.assertEqual(self.taps, [])
        self.assertIsNone(self.record())


def preview_recognizer(*, labels=None, arrow=(37, 22, 40, 40), lit=True, missing=(), dialog=None, forbidden=False,
                       duplicate=False, layer=False):
    """Node answers for the page after the shutter (03:09 frame): the four labels in place, the arrow lit."""
    labels = dict(photo.PREVIEW_LABELS, **{"16/100": (1053, 655, 69, 20)}) if labels is None else labels

    def recognize(node, override=None, image=None):
        if node in missing:
            return None
        if node == actions.EXPOSED_TEXT:
            assert override == {"roi": list(photo.PREVIEW_READ)}
            return result(bool(labels), None, list(labels.items() if isinstance(labels, dict) else labels))
        if node == actions.BACK_ARROW:
            return result(arrow is not None, list(arrow) if arrow else None)
        if node == actions.BACK_ARROW_LIT:
            return result(lit, list(arrow) if lit else None)
        if node == pages.FORBIDDEN:
            return result(forbidden, [600, 300, 60, 30] if forbidden else None)
        if node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
            return result(node == dialog, [500, 300, 40, 40] if node == dialog else None)
        if node in (reward_layer.LAYER_TITLE, reward_layer.LAYER_HINT):
            return result(layer, [560, 80, 160, 40] if layer else None)
        raise AssertionError(node)
    recognize.duplicate = duplicate
    return recognize


# Risk 711: the labels as the 12-11 13:25:36 stop frame (after the shutter) read offline, where preview_back passes:
# that frame is the preview arriving late; the frame before it, the same with the labels not drawn yet.
LATE_LABELS = [("趣拼海报", (810, 651, 86, 26)), ("编辑照片", (923, 651, 86, 26)), ("16/100", (1042, 654, 79, 21)),
               ("投稿", (1057, 626, 48, 28)), ("20/100", (1174, 656, 67, 19)), ("留影", (1179, 628, 46, 25))]


UNTITLED = Screen("unknown", reason="看到了返回箭头，但读不出页面标题（文字识别可能不可用）")


class RetakeTests(TakeBase):
    """Risk 722: a press observed without its preview, taken again while the wish has progress left."""

    def test_a_press_observed_without_preview_is_taken_again_while_the_wish_has_progress_left(self):
        """Risk 722: pressed, the preview observed not seen (12-12: the picture froze), the wish read with progress
        left: a second press, recorded as such (a new entry: no marker until its own wait ends without it)."""
        self.set_record(TODAY, presses=1, preview=photo.NOT_SEEN)
        rt = self.rt()
        with self.today():
            self.assertTrue(self.take(rt, wish_open=True)[0])
        self.assertEqual(len(self.taps), 1)
        self.assertEqual(set(self.record()[photo.KEY]), {"sent_at", "presses"})
        self.assertEqual(self.record()[photo.KEY]["presses"], 2)
        self.assertTrue(any("今天第 2 次" in text for text in rt.logs), rt.logs)

    def test_no_retake_without_the_marker_the_wish_or_with_two_presses(self):
        """Review r2, 3: only exactly sent_at (aware, today's game day), presses (int 1) and the marker."""
        seen = {"preview": photo.NOT_SEEN, "presses": 1}
        for name, sent_at, extra, wish_open, said in (
                ("old form (no marker)", "2026-12-12T04:12:27+00:00", {}, True, "已经按过快门"),
                ("another marker", "2026-12-12T04:12:27+00:00", {"preview": "seen"}, True, "已经按过快门"),
                ("no progress left read", "2026-12-12T04:12:27+00:00", seen, False, "没有读到还有进度"),
                ("two presses", "2026-12-12T04:12:27+00:00", {**seen, "presses": 2}, True, "已经按了 2 次快门"),
                ("unreadable presses", "2026-12-12T04:12:27+00:00", {**seen, "presses": True}, True, "已经按了 2 次"),
                ("unreadable press time", "broken", seen, True, "这次不再拍"),
                ("no press count", TODAY, {**seen, "presses": None}, True, "这次不再拍"),
                ("a confirmation beside", TODAY, {**seen, "confirmed": True}, True, "这次不再拍"),
                ("a naive press time", "2026-12-12T12:12:27", seen, True, "这次不再拍"),
                ("a later game day", "2026-12-13T04:12:27+00:00", seen, True, "这次不再拍")):
            with self.subTest(case=name):
                self.taps.clear()
                self.set_record(sent_at, **{k: v for k, v in extra.items() if v is not None})
                rt = self.rt()
                with self.today():
                    self.assertTrue(self.take(rt, wish_open=wish_open)[0])
                self.assertEqual(self.taps, [])
                rt.key.assert_not_called()
                self.assertTrue(any(said in text for text in rt.logs), rt.logs)

    def test_a_refused_retake_puts_the_first_press_back(self):
        """Risk 722: a retake proven unsent leaves the day's first press on record (never cleared), so the stop
        stays final."""
        self.set_record(TODAY, presses=1, preview=photo.NOT_SEEN)
        refusal = pages.FrameMismatch("x", CAMERA, "f", None)
        with self.today(), self.assertRaises(pages.FrameMismatch):
            self.take(self.rt(), tap=self.tap(refusal, sends=False), wish_open=True)
        self.assertEqual(self.record(), {photo.KEY: {"sent_at": TODAY, "presses": 1, "preview": photo.NOT_SEEN}})
        self.ended.assert_not_called()

    def test_a_retake_stopping_on_the_way_to_the_camera_stays_final(self):
        """Review r1, 5: the day's earlier press is on record, so this is never StepNotDone."""
        self.set_record(TODAY, presses=1, preview=photo.NOT_SEEN)
        refusal = pages.FrameMismatch("x", HUD, "f", None)
        with self.today(), patch.object(pages, "wait_screen", side_effect=refusal), \
                self.assertRaises(pages.FrameMismatch):
            photo.take(self.rt(), self.root, Binding(), lambda: self.sent, True)
        self.assertEqual(self.taps, [])

    def test_the_not_seen_marker_goes_only_on_the_entry_written_for_this_press(self):
        written = {"sent_at": "2026-12-12T04:12:27+00:00", "presses": 1}
        self.set_record(**written)
        record = photo.PhotoRecord(self.root, Binding())
        photo.Shot(record, written={**written, "presses": 2}).not_seen()  # another entry: unchanged
        self.assertEqual(self.record()[photo.KEY], written)
        photo.Shot(record, written=written).not_seen()
        self.assertEqual(self.record()[photo.KEY], {**written, "preview": photo.NOT_SEEN})
        self.set_record(**written)
        with patch.object(photo.PhotoRecord, "_change", side_effect=RecordError("x")):
            photo.Shot(record, written=written).not_seen()  # a failed write stays not retakable, silently
        self.assertEqual(self.record()[photo.KEY], written)
        with self.today():
            self.assertTrue(self.take(self.rt(), wish_open=True)[0])
        self.assertEqual(self.taps, [])

    def test_the_shot_keeps_the_last_two_accepted_tap_frames(self):
        shot = photo.Shot()
        with patch.object(photo, "accept", side_effect=[True, False, True, True]):
            self.assertEqual([shot.accept(name, None) for name in "abcd"], [True, False, True, True])
        self.assertEqual(shot.before, ["c", "d"])

    def test_each_tap_frame_needs_the_account_and_the_game_day(self):
        """Review r1, 1: a focus change or the game day's reset between the record and the press refuses the tap
        frame (pages.tap_on_page then raises: nothing sent)."""
        written = {"sent_at": "2026-12-12T04:12:27+00:00", "presses": 1}
        near = datetime(2026, 12, 11, 19, 55, tzinfo=timezone.utc)  # 03:55 at UTC+8: 5 minutes before the reset
        for name, binding, earlier, now, expected in (("all hold", Binding(), False, NOW, True),
                                                      ("the account void", Binding(valid=False), False, NOW, False),
                                                      ("a new game day", Binding(), True, NOW, False),
                                                      ("the reset near", Binding(), False, near, False)):
            with self.subTest(case=name), patch.object(photo, "accept", return_value=True), \
                    patch.object(daily, "sent_on_earlier_day", return_value=earlier), \
                    patch("android.realm.now", return_value=now):
                self.assertIs(photo.Shot(None, self.rt(), binding, written).accept("f", None), expected)

    def test_no_shutter_near_the_game_days_reset(self):
        """Review r2, 2: within realm.SPEND_MARGIN before the reset nothing is opened or pressed."""
        rt = self.rt()
        with patch("android.realm.now", return_value=datetime(2026, 12, 11, 19, 55, tzinfo=timezone.utc)):
            self.assertTrue(self.take(rt, wish_open=True)[0])
        self.assertEqual(self.taps, [])
        rt.key.assert_not_called()
        self.assertIsNone(self.record())
        self.assertTrue(any("重置不到 10 分钟" in text for text in rt.logs), rt.logs)


class PreviewTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(actions, "duplicate_login", side_effect=lambda r: r.duplicate)
        patcher.start()
        self.addCleanup(patcher.stop)

    def recognize(self, duplicate=False, **kwargs):
        r = preview_recognizer(**kwargs)
        r.duplicate = duplicate
        return r

    def test_the_preview_is_left_by_its_back_arrow(self):
        self.assertEqual(photo.preview_back(UNTITLED, self.recognize()), ([37, 22, 40, 40], None))
        self.assertTrue(photo.preview_labels(self.recognize()))

    def test_anything_else_refuses(self):
        moved = dict(photo.PREVIEW_LABELS, 投稿=(1058, 660, 46, 28))
        twice = list(photo.PREVIEW_LABELS.items()) + [("留影", (900, 610, 46, 29))]
        cases = {
            "the HUD": (HUD, {}), "a page": (CAMERA, {}), "no screen": (None, {}),
            "a duplicate login": (UNTITLED, {"duplicate": True}),
            "its check failed": (UNTITLED, {"duplicate": None}),
            "the quit dialog": (UNTITLED, {"dialog": actions.QUIT_TITLE}),
            "a modal": (UNTITLED, {"dialog": actions.MODAL_CLOSE}),
            "a dialog check failed": (UNTITLED, {"missing": {actions.MODAL_CLOSE}}),
            "no arrow": (UNTITLED, {"arrow": None}),
            "the arrow elsewhere": (UNTITLED, {"arrow": (80, 22, 40, 40)}),
            "the arrow dim": (UNTITLED, {"lit": False}),
            "a label missing": (UNTITLED, {"labels": {k: v for k, v in photo.PREVIEW_LABELS.items() if k != "留影"}}),
            "a label moved": (UNTITLED, {"labels": moved}),
            "the label OCR failed": (UNTITLED, {"missing": {actions.EXPOSED_TEXT}}),
            "a forbidden word": (UNTITLED, {"forbidden": True}),
            "the forbidden read failed": (UNTITLED, {"missing": {pages.FORBIDDEN}}),
        }
        for name, (screen, kwargs) in cases.items():
            with self.subTest(name):
                self.assertIsNone(photo.preview_back(screen, self.recognize(**kwargs))[0])
        r = preview_recognizer(labels={})
        with patch.object(actions, "_blocks", return_value=twice):
            self.assertFalse(photo.preview_labels(r))  # a label read twice


    def test_the_probe_target_is_the_same_rule_with_the_guard_around_the_arrow(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import probe
        with patch.object(pages, "_forbidden_near", return_value=None) as near:
            self.assertEqual(probe.photo_back(UNTITLED, self.recognize()), ([37, 22, 40, 40], None, None))
        self.assertEqual(near.call_args.args[1], [37, 22, 40, 40])
        with patch.object(pages, "_forbidden_near", return_value="删除"):
            self.assertEqual(probe.photo_back(UNTITLED, self.recognize())[2], "删除")
        self.assertIsNone(probe.photo_back(CAMERA, self.recognize())[0])
        self.assertIn("photo-back", probe.LayerTap.MODES)


class AfterShutterTests(unittest.TestCase):
    """photo.after_shutter with the pages helpers replaced."""

    def run_after(self, *, preview=(UNTITLED, "p", None), layer=True, camera=(CAMERA, "c", None), back=True,
                  left=("left", "h", HUD)):
        rt = SimpleNamespace(stopped=False)
        waits = iter([preview, camera])
        with patch.object(pages, "wait_screen", side_effect=lambda *a, **k: next(waits)) as waited, \
                patch.object(pages, "tap_on_layer", return_value=layer) as tapped, \
                patch.object(pages, "tap_on_page", return_value=back) as backed, \
                patch.object(pages, "left_page", return_value=left) as self.left:
            self.shot = photo.Shot(Mock())
            outcome = photo.after_shutter(rt, self.shot)
        return outcome, waited, tapped, backed

    def test_preview_back_camera_back_hud(self):
        outcome, waited, tapped, backed = self.run_after()
        self.assertTrue(outcome)
        self.shot.record.not_seen.assert_not_called()  # the preview seen: no marker
        first, second = waited.call_args_list
        with patch.object(actions, "duplicate_login", side_effect=lambda r: r.duplicate):
            self.assertTrue(first.args[2](UNTITLED, None, preview_recognizer()))
            self.assertFalse(first.args[2](UNTITLED, None, preview_recognizer(labels={})))
        self.assertTrue(first.args[3](CAMERA, None, None))  # the camera page still showing is waited through
        self.assertTrue(first.args[3](MODE, None, None))
        self.assertFalse(first.args[3](HUD, None, None))
        self.assertEqual(first.args[4], photo.AFTER_WAIT)
        self.assertEqual(first.kwargs.get("fade", 0), 0)
        self.assertTrue(second.args[2](CAMERA, None, None))
        self.assertFalse(second.args[2](HUD, None, None))
        self.assertIs(second.args[3], photo.preview_seen)
        _rt, _what, accept, point = tapped.call_args.args
        self.assertEqual(point, [56, 41])
        locate = tapped.call_args.kwargs["locate"]
        with patch.object(photo, "preview_back", return_value=([37, 22, 40, 40], None)):
            self.assertTrue(accept(UNTITLED, None))
            self.assertEqual(locate(UNTITLED, None), [56, 41])
        with patch.object(photo, "preview_back", return_value=(None, "x")):
            self.assertFalse(accept(UNTITLED, None))
            self.assertIsNone(locate(UNTITLED, None))
        self.assertEqual(backed.call_args.args[1:], (photo.TITLES, actions.BACK_ARROW))
        self.assertEqual(self.left.call_args.args[1], photo.TITLES)
        self.assertTrue(second.args[2](MODE, None, None))  # risk 708: the mode suffix on the way back too
        self.assertFalse(second.args[2](OTHER_MODE, None, None))
        self.assertEqual((backed.call_args.kwargs["retry"], backed.call_args.kwargs["exact"]), (False, True))

    def test_a_wait_ending_on_still_frames_says_the_picture_did_not_change(self):
        """Risk 721: the preview wait's stop on STILL_FRAMES identical frames (outside the UID corner and the ping)
        says 「画面没有变化」; a changing picture keeps the timeout's own stop. The waited frames are kept."""
        still = frame()
        moving = [frame(background=(90, 70, 61 + i)) for i in range(3)]
        pinged = still.copy()
        pinged[705, 150] = 255  # the ping's place, inside the masked corner
        for name, frames, expected in (("still", [moving[0], still, still.copy(), pinged], photo.Stop),
                                       ("two still", [moving[0], moving[1], still, still.copy()], pages.FrameMismatch),
                                       ("moving", moving, pages.FrameMismatch)):
            with self.subTest(case=name):
                rt = SimpleNamespace(stopped=False, log=lambda *a, **k: None)
                shot = photo.Shot()

                def wait(rt_, what, done, waiting, seconds, frames=frames):
                    for image in frames:
                        done(UNTITLED, image, preview_recognizer(labels=[]))
                    raise pages.FrameMismatch(f"{what}超时", UNTITLED, frames[-1], None)
                with patch.object(pages, "wait_screen", side_effect=wait), \
                        patch.object(actions, "duplicate_login", return_value=False), \
                        self.assertRaises(expected) as caught:
                    photo.after_shutter(rt, shot)
                self.assertEqual(len(shot.after), len(frames))
                if expected is photo.Stop:
                    self.assertIn("画面没有变化", str(caught.exception))
                    self.assertIn("最后 3 张", str(caught.exception))
                    self.assertIn("按快门之后等照片预览超时", str(caught.exception))  # the wait's own reason kept
        self.assertEqual(photo.still_run([]), 0)
        still = frame()
        self.assertEqual(photo.still_run([still, still, None, still]), 1)  # a missing frame breaks the run
        self.assertEqual(photo.still_run([still, still, still, None]), 0)
        self.assertEqual(photo.still_run([frame()[:700], still, still]), 2)  # another shape breaks it
        menu = still.copy()
        menu[300, 1000] = 255  # inside the 美鸭梨 menu's UID panel: masked
        self.assertEqual(photo.still_run([still, menu, still]), 3)

    def test_only_a_wait_that_saw_nothing_but_the_camera_page_marks_the_press_not_seen(self):
        """Risk 722, review r2, 1: every frame judged after the press the camera page and the wait ran out on it;
        an untitled frame on the way (a preview read partly, a harmless frame) or another last screen: no marker."""
        for name, screens, marked in (("camera only", [CAMERA, MODE, CAMERA], True),
                                      ("an untitled frame between", [CAMERA, UNTITLED, CAMERA], False),
                                      ("an untitled last frame", [CAMERA, UNTITLED], False),
                                      ("the HUD last", [CAMERA, HUD], False),
                                      ("no frame judged", [], False)):
            with self.subTest(case=name):
                rt = SimpleNamespace(stopped=False, log=lambda *a, **k: None)
                shot = photo.Shot(Mock(), written={"presses": 1})
                images = [frame(background=(90, 70, 61 + i)) for i in range(len(screens))]

                def wait(rt_, what, done, waiting, seconds, screens=screens, images=images):
                    for screen, image in zip(screens, images):
                        done(screen, image, preview_recognizer(labels=[]))
                    raise pages.FrameMismatch(f"{what}超时", screens[-1] if screens else CAMERA,
                                              images[-1] if images else frame(), None)
                with patch.object(pages, "wait_screen", side_effect=wait), \
                        patch.object(actions, "duplicate_login", return_value=False), \
                        self.assertRaises(pages.FrameMismatch):
                    photo.after_shutter(rt, shot)
                self.assertEqual(shot.record.not_seen.called, marked)

    def test_the_preview_arriving_late_is_waited_for(self):
        """Risk 711: frames after the shutter that are not the preview yet and show nothing dangerous are waited
        through (today's 13:25:36 stop frame is the preview arriving late); each frame's verdict is a detail line."""
        rt = SimpleNamespace(stopped=False, logs=[], details=[])
        rt.log = lambda text, detail=False: (rt.details if detail else rt.logs).append(text)
        with patch.object(pages, "wait_screen", return_value=None) as waited:
            self.assertFalse(photo.after_shutter(rt))
        _rt, _what, done, waiting, seconds = waited.call_args.args
        self.assertEqual(seconds, photo.AFTER_WAIT)
        early = preview_recognizer(labels=[])
        late = preview_recognizer(labels=LATE_LABELS)
        with patch.object(actions, "duplicate_login", side_effect=lambda r: r.duplicate):
            self.assertFalse(done(UNTITLED, None, early))
            self.assertTrue(waiting(UNTITLED, None, early))
            self.assertTrue(done(UNTITLED, None, late))
            unread_arrow = preview_recognizer(labels=[], arrow=None)
            self.assertFalse(done(UNTITLED, None, unread_arrow))
            self.assertTrue(waiting(UNTITLED, None, unread_arrow))
        verdicts = [json.loads(line[len("photo preview read "):]) for line in rt.details]
        self.assertEqual([v["verdict"] for v in verdicts],
                         ["the preview's four labels are not read in place", "preview", "the back arrow is not at its place"])
        self.assertEqual([v["waited"] for v in verdicts], [True, False, True])
        self.assertEqual(rt.logs, [])

    def test_a_dangerous_frame_after_the_shutter_still_stops_at_once(self):
        """Risk 711, a mutation per condition of preview_pending: another kind of screen, a duplicate login (or its
        check failing), a dialog part (or its check failing), a reward layer (or its check failing), a forbidden word
        (or its read failing)."""
        hud_like = {"the HUD": HUD, "another page": Screen("page", {}, title="美鸭梨"), "no screen": None}
        with patch.object(actions, "duplicate_login", side_effect=lambda r: r.duplicate):
            self.assertTrue(photo.preview_pending(UNTITLED, preview_recognizer(labels=[])))
            for name, screen in hud_like.items():
                with self.subTest(name):
                    self.assertFalse(photo.preview_pending(screen, preview_recognizer(labels=[])))
            cases = {
                "a duplicate login": {"duplicate": True}, "its check failed": {"duplicate": None},
                "the quit dialog": {"dialog": actions.QUIT_TITLE}, "its cancel": {"dialog": actions.QUIT_CANCEL},
                "a modal": {"dialog": actions.MODAL_CLOSE},
                "a dialog check failed": {"missing": {actions.QUIT_CANCEL}},
                "a reward layer": {"layer": True}, "the layer check failed": {"missing": {reward_layer.LAYER_HINT}},
                "a forbidden word": {"forbidden": True}, "the forbidden read failed": {"missing": {pages.FORBIDDEN}},
            }
            for name, kwargs in cases.items():
                with self.subTest(name):
                    self.assertFalse(photo.preview_pending(UNTITLED, preview_recognizer(labels=[], **kwargs)))

    def test_the_way_back_must_end_on_the_hud(self):
        with self.assertRaises(photo.Stop) as caught:
            self.run_after(left=("left", "m", Screen("page", {}, title="美鸭梨")))
        self.assertEqual(caught.exception.frames, ["m"])
        with self.assertRaises(photo.Stop):
            self.run_after(left=("other", "q", Screen("quit_dialog", {})))
        with self.assertRaises(photo.Stop):
            self.run_after(left=("timeout", "c", CAMERA))

    def test_a_stop_on_the_way_sends_nothing_more(self):
        outcome, _w, tapped, _b = self.run_after(preview=None)
        self.assertFalse(outcome)
        tapped.assert_not_called()
        outcome, _w, _t, backed = self.run_after(layer=False)
        self.assertFalse(outcome)
        backed.assert_not_called()
        outcome, _w, _t, backed = self.run_after(camera=None)
        self.assertFalse(outcome)
        backed.assert_not_called()
        self.assertFalse(self.run_after(back=False)[0])
        self.assertFalse(self.run_after(left=(None, None, None))[0])


class QuietWindowTests(TakeBase):
    """Risk 735: the shutter's band (PRESS_GAP_S, before the press) and quiet window (QUIET_AFTER_SHUTTER_S, from the
    tap call's return), opened by photo.press as soon as the tap may have gone out."""

    def test_the_shutter_is_pressed_with_the_band_and_opens_the_window_after_its_call(self):
        outcome, _waited = self.take(self.rt())
        self.assertTrue(outcome)
        kwargs = self.taps[0][2]
        self.assertEqual((kwargs["band"][0], kwargs["quiet"]), (photo.PRESS_GAP_S, photo.QUIET_AFTER_SHUTTER_S))
        self.assertEqual(kwargs["band"][1].__func__, photo.Shot.still_valid)  # the shot's own clock checks
        self.assertEqual((photo.PRESS_GAP_S, photo.QUIET_AFTER_SHUTTER_S), (0.8, 8))
        self.assertEqual(kwargs["delay"], 1.0)  # the tap's own pause: the window counts from after it
        self.assertEqual(kwargs["quiet_left"], 0.0)  # tap_on_page opens it right before its Click (not this fake)
        self.assertGreater(self.state.quiet_left(), photo.QUIET_AFTER_SHUTTER_S - 1)
        self.held.assert_called_once_with()  # after_press's last step (a no-op once after_shutter waited it out)
        self.ended.assert_not_called()

    def test_an_uncertain_send_opens_the_window_ends_the_run_and_waits_it_out(self):
        for name, tap, counts in (("error after a send", self.tap(RuntimeError("lost")), None),
                                  ("stop after a send", self.tap(False), None),
                                  ("unreadable count", self.tap(RuntimeError("lost"), sends=False), lambda: None)):
            with self.subTest(case=name):
                self.state.quiet_until, self.taps[:] = 0.0, []
                self.record_file.unlink(missing_ok=True)  # each case its first press of the day
                self.ended.reset_mock()
                self.held.reset_mock()
                rt = self.rt()
                with patch.object(pages, "wait_screen", return_value=(CAMERA, "f", None)), \
                        patch.object(pages, "tap_on_page", side_effect=tap):
                    try:
                        photo.take(rt, self.root, Binding(), counts or (lambda: self.sent))
                    except RuntimeError:
                        pass
                self.assertGreater(self.state.quiet_left(), photo.QUIET_AFTER_SHUTTER_S - 1)
                self.ended.assert_called_once()
                self.held.assert_called_once_with()
                self.assertEqual(len(self.taps), 1)
                self.assertEqual(self.record()[photo.KEY]["presses"], 1)  # kept: the shutter may have gone out

    def test_a_tap_proven_unsent_opens_no_window(self):
        refusal = pages.FrameMismatch("x", CAMERA, "f", None)
        with self.assertRaises(claim_records.StepNotDone):
            self.take(self.rt(), tap=self.tap(refusal, sends=False))
        self.assertEqual(self.state.quiet_left(), 0.0)
        self.held.assert_called_once_with()  # press waits out what a refused Click left open (none here)

    def test_the_preview_wait_starts_after_the_window_with_its_whole_time(self):
        """after_shutter waits the window out first (no capture: pages.wait_screen is the first frame), so the
        preview's AFTER_WAIT counts from the window's end; a stop inside the window captures nothing."""
        import time
        self.state.begin_quiet(0.3)
        end, called = self.state.quiet_until, []

        def wait_screen(_rt, what, _done, _source, seconds, **_kwargs):
            called.append((time.monotonic(), what, seconds))
            raise pages.FrameMismatch("stop here", UNTITLED, "f", None)
        with patch.object(pages, "wait_screen", side_effect=wait_screen), self.assertRaises(pages.FrameMismatch):
            photo.after_shutter(SimpleNamespace(stopped=False), photo.Shot())
        self.assertGreaterEqual(called[0][0], end)
        self.assertEqual(called[0][2], photo.AFTER_WAIT)
        self.state.begin_quiet(5)
        with patch.object(pages, "wait_screen", side_effect=AssertionError("captured")):
            self.assertFalse(photo.after_shutter(SimpleNamespace(stopped=True), photo.Shot()))

    def test_after_the_press_only_a_parent_death_ends_the_wait_early(self):
        """photo.hold_quiet (the real one, DeviceInputState.hold_quiet; review round 1, finding 1): after_press does
        not return inside the window, whatever ended the wait for the preview, a client's Stop included
        (mark_client_stop: parent_exited and client_stopped; the client waits up to 10 s for the tasker first); only a
        parent death (parent_exited alone) returns at once."""
        import time
        rt = self.rt()
        rt.diagnostic = Mock()
        for case, waits in (("running", True), ("client stop", True), ("parent death", False)):
            with self.subTest(case=case):
                self.state.quiet_until, self.state.parent_exited, self.state.client_stopped = 0.0, False, False
                if case == "client stop":
                    self.state.mark_client_stop()
                elif case == "parent death":
                    self.state.mark_parent_exited()
                self.state.begin_quiet(0.3)
                with patch.object(photo, "hold_quiet", HOLD), \
                        patch.object(photo, "after_shutter", side_effect=photo.Stop("x")), \
                        self.assertRaises(photo.Stop):
                    photo.after_press(rt, photo.Shot())
                self.assertEqual(time.monotonic() >= self.state.quiet_until, waits)

    def test_nothing_is_logged_saved_or_stopped_inside_the_window_after_the_press(self):
        """Review round 1, finding 5: rt.log may post a pipeline node (AndroidRuntime.log runs a task), so on every
        path after the press each rt.log, rt.diagnostic and end_run comes after the window, and take returns or
        raises only then (the real hold_quiet; a 0.2 s window stands for the 8 s one; the fake tap opens it as
        tap_on_page's ``quiet`` does right before its Click, also when the Click is then refused unsent)."""
        refusal = pages.FrameMismatch("x", CAMERA, "f", None)
        cases = (("taken", self.tap(), True), ("stop after", self.tap(), photo.Stop("x")),
                 ("page error after", self.tap(), pages.PageMismatch("x")),
                 ("other error after", self.tap(), RuntimeError("x")), ("no frame after", self.tap(), False),
                 ("error after a send", self.tap(RuntimeError("lost")), True),
                 ("stop after a send", self.tap(False), True), ("refused unsent", self.tap(refusal, sends=False), True))
        for name, tap, after in cases:
            with self.subTest(case=name):
                self.state.quiet_until, seen, rt = 0.0, [], self.rt()
                self.record_file.unlink(missing_ok=True)  # each case its first press of the day
                rt.log = lambda text, **_kwargs: seen.append(("log", self.state.quiet_left()))
                rt.diagnostic = lambda *_args, **_kwargs: seen.append(("diagnostic", self.state.quiet_left()))
                self.ended.side_effect = lambda _rt: seen.append(("end", self.state.quiet_left()))

                def opening(rt_, title, node, tap=tap, **kwargs):
                    self.state.begin_quiet(kwargs["quiet"])
                    return tap(rt_, title, node, **kwargs)
                with patch.object(photo, "hold_quiet", HOLD), patch.object(photo, "QUIET_AFTER_SHUTTER_S", 0.2):
                    try:
                        self.take(rt, tap=opening, after=after)
                    except (photo.Stop, pages.PageMismatch, RuntimeError, claim_records.StepNotDone):
                        pass
                    left = self.state.quiet_left()
                self.assertTrue(seen or name == "refused unsent")
                self.assertEqual([moment for _what, moment in seen], [0.0] * len(seen), seen)
                self.assertEqual(left, 0.0)

    def test_press_reopens_admission_whatever_the_tap_did(self):
        """photo.press's finally (review round 3, finding 2): admission closed by tap_on_page's Click is reopened even
        when the tap call raised (here a refusal proven unsent, after it closed), with no window then; a sent tap
        reopens it with the whole window."""
        refusal = pages.FrameMismatch("x", CAMERA, "f", None)
        for name, outcome, sends, window in (("refused unsent", refusal, False, False), ("sent", True, True, True)):
            with self.subTest(case=name):
                self.state.quiet_until, self.state.pending_until = 0.0, 0.0
                self.record_file.unlink(missing_ok=True)
                tap = self.tap(outcome, sends=sends)

                def closing(rt_, title, node, tap=tap, **kwargs):
                    self.state.close_pending()  # as tap_on_page's Click does
                    return tap(rt_, title, node, **kwargs)
                try:
                    self.take(self.rt(), tap=closing)
                except claim_records.StepNotDone:
                    pass
                self.assertEqual(self.state.pending_left(), 0.0)
                self.assertEqual(self.state.quiet_left() > photo.QUIET_AFTER_SHUTTER_S - 1, window)

    def test_still_valid_is_accepts_clock_and_record_part(self):
        """Shot.still_valid (risk 735, review round 2, finding 1): the written entry of today's game day and no reset
        within the margin, nothing else (no frame, no binding); accept asks it too."""
        earlier = {"sent_at": "2000-01-01T12:00:00+08:00"}
        for written, near, valid in ((None, False, True), (earlier, False, False), (None, True, False)):
            with self.subTest(written=written, near=near), patch("android.realm.near_reset", return_value=near):
                shot = photo.Shot(binding=Binding(valid=False), written=written)  # the binding is not asked
                self.assertEqual(shot.still_valid(), valid)
                with patch.object(photo, "accept", return_value=True):
                    self.assertEqual(photo.Shot(written=written, binding=Binding()).accept("f", None), valid)

    def test_every_message_post_waits_the_window_out_first(self):
        """session.message_override, which every run_task of the Android package builds its override with (pinned
        below), waits an open window out (DeviceInputState.hold_quiet) before the node is posted."""
        import re
        import time
        from android import session
        self.state.begin_quiet(0.3)
        end = self.state.quiet_until
        session.message_override({"Node.Action.Starting": "x"})
        self.assertGreaterEqual(time.monotonic(), end)
        posts = [line for path in (ROOT / "agent" / "android").rglob("*.py")
                 for line in path.read_text(encoding="utf-8").splitlines() if re.search(r"\brun_task\(", line)]
        self.assertGreaterEqual(len(posts), 5)
        self.assertTrue(all("message_override(" in line for line in posts), posts)


class SwitchTests(unittest.TestCase):
    def test_the_daily_task_takes_the_photo_only_with_its_switch_on(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = logger(rt)
        binding = Binding()
        for mode, node in ((daily.ZHAOXI, options.ZHAOXI_PHOTO), (daily.XINGHAI, options.XINGHAI_PHOTO)):
            with self.subTest(mode=mode):
                with patch.object(options, "switch_on", return_value=False) as switch, \
                        patch.object(photo, "take") as take:
                    self.assertTrue(daily.photo_first(rt, mode, binding))
                switch.assert_called_once_with(rt, node)
                take.assert_not_called()
                with patch.object(options, "switch_on", return_value=True), \
                        patch.object(photo, "take", return_value=True) as take:
                    self.assertTrue(daily.photo_first(rt, mode, binding))
                take.assert_called_once()
                self.assertIs(take.call_args.args[2], binding)
                self.assertFalse(take.call_args.args[4])  # no wish reading: never a retake
                with patch.object(options, "switch_on", return_value=True), \
                        patch.object(photo, "take", return_value=True) as take, \
                        patch("android.wish_scan.open_wishes", return_value=["an open photo wish"]) as wishes:
                    self.assertTrue(daily.photo_first(rt, mode, binding, "reading"))
                self.assertEqual(wishes.call_args.args, ("reading", "C"))
                self.assertTrue(take.call_args.args[4])
                self.assertEqual(wishes.call_args.kwargs, {"known": True})
                with patch.object(options, "switch_on", return_value=True), \
                        patch.object(photo, "take", return_value=None):
                    self.assertFalse(daily.photo_first(rt, mode, binding))

    def test_unknown_progress_is_not_an_open_wish_for_a_retake(self):
        """Review r1, 3: a photo wish whose progress left was not read (None) counts for the first press (wanted, as
        before) but not for a retake (known)."""
        from android import wish_scan
        reading = SimpleNamespace(mode=daily.ZHAOXI, entries=[
            SimpleNamespace(card=SimpleNamespace(remaining=value)) for value in (None, 0, 1, True)])
        with patch.object(wish_scan, "capability", return_value=("C", "")):
            self.assertEqual([e.card.remaining for e in wish_scan.open_wishes(reading, "C")], [None, 1, True])
            self.assertEqual([e.card.remaining for e in wish_scan.open_wishes(reading, "C", known=True)], [1])
            reading.entries = reading.entries[:2]
            self.assertEqual(wish_scan.open_wishes(reading, "C", known=True), [])

    def test_the_designed_stop_fails_the_task_with_its_frames(self):
        rt = SimpleNamespace(stopped=False, logs=[], diagnostic=Mock())
        rt.log = logger(rt)
        with patch.object(daily, "collect", side_effect=photo.Stop("按了一次快门", ["a", "b"])), \
                patch("android.device.android_user_stop", return_value=False):
            self.assertFalse(daily.run(rt, daily.ZHAOXI))
        self.assertEqual([c.kwargs["image"] for c in rt.diagnostic.call_args_list], ["a", "b"])
        self.assertTrue(any("按了一次快门" in text and "本项未完成" in text for text in rt.logs), rt.logs)

    def test_the_nodes(self):
        nodes = json.loads((ROOT / "resource_android/pipeline/android_daily.json").read_text(encoding="utf-8"))
        shutter = nodes[photo.SHUTTER]
        self.assertEqual(shutter["recognition"], "ColorMatch")
        x, y, w, h = shutter["roi"]
        self.assertEqual((x + w / 2, y + h / 2), photo.SHUTTER_CENTRE)  # its box's middle is the tap point
        self.assertLessEqual(np.hypot(w / 2, h / 2), 38)  # inside the disk on both looks
        self.assertGreaterEqual(shutter["count"], 0.95 * w * h)
        self.assertNotIn("next", shutter)


if __name__ == "__main__":
    unittest.main()

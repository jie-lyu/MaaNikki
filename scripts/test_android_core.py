"""What step P2 added or changed around the moved Android core (agent/android), with fakes:
python/python.exe -B scripts/test_android_core.py.

- AndroidRuntime.input_text, the only place text is sent, and pages.input_text_on_screen / send_text routed through it
  (deliberate difference 2: the confirming frame's deadline checked right before the text is posted). The other
  send_text checks are ported from the old stack's scripts/test_android_redeem.py (TextInputTests).
- Redaction at every boundary an Android run writes or shows (ported from the old stack's test_android_account.py
  ScrubTests and ExceptionOutputTests, Android side only), now done in the Android package before upstream's
  message_log and diagnostics are called.
- The Android action wrapper: the ADB check of Controller.info before any action code (risk R7), report lines, the
  performance profile ``record`` writes to.
- The Android session: device focus loss always pauses (never brings anything forward, never sends a key), the input
  gate, the session lifecycle and active time.
- The data-root layout, the host-unique device lock, the record lock and the resource lookup.

The fake game UID of these tests is 123456789 (never a real one).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time as real_time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402

from android import account, device, pages  # noqa: E402
from android.gesture import DecisionExpired  # noqa: E402
from android.runtime import AndroidRuntime  # noqa: E402
from android.session import ForegroundChanged  # noqa: E402
from android.target import UnsupportedInput  # noqa: E402
from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()  # explicit since stage 1 (importing test_android_backend used to do it)
from android_test_support.backend import (FOCUS_GAME, FOCUS_LAUNCHER, HAS_FLOCK, INFO, LATER,  # noqa: E402
                                         FakeShellController, FreshAndroidState, QuietTimer, android_run,
                                         register_probe)

UID = "123456789"  # the tests' fake game UID


class TextInputTests(FreshAndroidState):
    """AndroidRuntime.input_text (through pages.send_text): the last checks, the log, the reservation and the deadline
    around Controller.post_input_text."""

    def setUp(self):
        super().setUp()
        self.frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(self.frame, 0, SimpleNamespace(state="none", boot_id="boot", latest=1))
        self.posted, self.succeeded = [], True
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, post_stop=Mock()))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus = Mock()
        rt._device_target = SimpleNamespace(serial=INFO["adb_serial"], foreground=Mock(return_value=True),
                                            exists=Mock(return_value=True))
        rt.controller = SimpleNamespace(post_input_text=lambda text: self.posted.append(text) or SimpleNamespace(
            wait=lambda: SimpleNamespace(succeeded=self.succeeded)))
        self.rt = rt
        session = patch("android.runtime.active_session", return_value=None)
        session.start()
        self.addCleanup(session.stop)
        self.later = real_time.monotonic() + 60

    def send(self, text="ABC123", frame=None, not_after=None):
        return pages.send_text(self.rt, text, self.frame if frame is None else frame,
                               not_after=self.later if not_after is None else not_after)

    def log(self):
        path = self.data_root / "logs/android-input.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [(entry["action"], entry.get("text"), entry["outcome"]) for entry in map(json.loads, lines)]

    def test_the_intent_is_logged_before_and_the_outcome_after(self):
        self.assertTrue(self.send())
        self.assertEqual(self.posted, ["ABC123"])
        self.assertEqual(self.log(), [("InputText", "ABC123", "sending"), ("InputText", "ABC123", "sent")])
        self.assertFalse(self.state.marker().exists())
        self.assertEqual(self.state.inputs, 1)

    def test_a_stop_request_cancels_the_input_after_the_intent(self):
        self.state.stop_request().parent.mkdir(parents=True, exist_ok=True)
        self.state.stop_request().write_text("")
        self.assertFalse(self.send())
        self.assertEqual(self.posted, [])
        self.assertEqual(self.log(), [("InputText", "ABC123", "sending"), ("InputText", "ABC123", "cancelled")])
        self.assertFalse(self.state.marker().exists())

    def test_nothing_is_sent_or_logged_when_input_is_halted_or_the_run_stopped(self):
        self.rt.context.tasker.stopping = True
        self.assertFalse(self.send())
        self.rt.context.tasker.stopping = False
        self.state.halt()
        self.assertFalse(self.send())
        self.assertEqual((self.posted, self.log()), ([], []))

    def test_a_uid_shaped_text_is_refused_before_the_journal(self):
        for text in ("UID" + UID, UID, "D" + UID):
            with self.subTest(text=len(text)), patch.object(self.rt, "input_text") as dispatch:
                with self.assertRaises(UnsupportedInput):
                    self.send(text)
                dispatch.assert_not_called()  # refused in pages.send_text, before AndroidRuntime.input_text
                self.assertEqual((self.posted, self.log()), ([], []))
                self.assertFalse(self.state.marker().exists())

    def test_the_runtime_method_itself_refuses_uid_shaped_text_first(self):
        # Review round 1 of P2, finding 5: AndroidRuntime.input_text, called directly (not through pages.send_text).
        for text in ("UID" + UID, UID, "D" + UID, f"code {UID}"):
            with self.subTest(text=len(text)), self.assertRaises(UnsupportedInput):
                self.rt.input_text(text, source_frame=self.frame, not_after=self.later)
        self.assertEqual((self.posted, self.log()), ([], []))
        self.assertFalse(self.state.marker().exists())
        self.rt.check_focus.assert_not_called()  # refused before anything else

    def test_a_text_input_after_another_input_on_the_same_frame_is_refused_without_a_trace(self):
        # Deliberate difference 5: one input per deciding frame (the old rule let text follow a tap on one frame).
        self.assertTrue(self.send())
        before = self.log()
        with self.assertRaises(DecisionExpired):  # FramePredatesInput: the caller decides again on a fresh frame
            self.send("XYZ789")
        self.assertEqual((self.posted, self.log()), (["ABC123"], before))
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)

    def test_a_stale_frame_or_a_held_contact_sends_nothing(self):
        self.state.observed_loss()
        with self.assertRaises(ForegroundChanged):
            self.send()
        held = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(held, 0, SimpleNamespace(state="injected", boot_id="boot", latest=1))
        with self.assertRaises(device.InputUnconfirmed):
            self.send(frame=held)
        self.assertEqual(self.posted, [])
        self.assertTrue(self.state.halted)
        self.rt.context.tasker.post_stop.assert_called_once()

    def test_a_user_stop_cancels_the_input_also_with_an_unreadable_touch_reading(self):
        unread = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(unread, 0, None)  # the touch reading before the frame could not be read
        self.state.stop_request().parent.mkdir(parents=True, exist_ok=True)
        self.state.stop_request().write_text("stop")
        self.assertFalse(self.send(frame=unread))
        self.assertEqual(self.posted, [])
        self.assertFalse(self.state.halted)  # a stop, not an unconfirmed contact
        self.assertEqual(self.log(), [("InputText", "ABC123", "sending"), ("InputText", "ABC123", "cancelled")])
        self.state.stop_request().unlink()
        with self.assertRaises(device.InputUnconfirmed):  # without a stop the unreadable reading halts all input
            self.send(frame=unread)
        self.assertTrue(self.state.halted)

    def test_an_exception_after_the_send_is_an_unconfirmed_input(self):
        error = OSError("adb pipe")
        self.rt.controller = SimpleNamespace(post_input_text=lambda text: SimpleNamespace(wait=Mock(side_effect=error)))
        with self.assertRaises(device.InputUnconfirmed) as caught:
            self.send()
        self.assertIs(caught.exception.__cause__, error)
        self.assertTrue(self.state.halted and self.state.marker().exists())
        self.assertEqual(self.log()[-1], ("InputText", "ABC123", "raised OSError"))

    def test_a_failed_input_halts_all_input_and_keeps_the_reservation(self):
        self.succeeded = False
        with self.assertRaises(device.InputUnconfirmed):
            self.send()
        self.assertEqual(self.log()[-1], ("InputText", "ABC123", "failed"))
        self.assertTrue(self.state.halted and self.state.marker().exists())

    # Deliberate difference 2: the deciding frame's deadline.

    def test_an_expired_confirmation_sends_nothing_frees_the_reservation_and_halts_nothing(self):
        with self.assertRaises(DecisionExpired):
            self.send(not_after=real_time.monotonic() - 1)
        self.assertEqual(self.posted, [])
        self.assertEqual(self.log(), [("InputText", "ABC123", "sending"), ("InputText", "ABC123", "cancelled")])
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)
        self.assertEqual(self.state.inputs, 0)  # never counted as sent
        self.assertTrue(self.send())  # a new decision on a valid deadline goes through

    def test_the_deadline_is_the_last_check_after_the_focus_read(self):
        def slow_focus():  # the deadline passes while the device answers the final focus read
            end = real_time.monotonic() + 0.1
            while real_time.monotonic() < end:
                pass
            return True
        self.rt._device_target.foreground = Mock(side_effect=slow_focus)
        with self.assertRaises(DecisionExpired) as caught:
            self.send(not_after=real_time.monotonic() + 0.05)
        # its age at that check, from the frame's screencap dispatch, for the stop message (Codex p8-clock-r1, 3)
        self.assertGreater(caught.exception.age, 0.05)
        self.assertLess(caught.exception.age, 30)
        self.assertEqual(self.posted, [])
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)

    def test_a_deadline_is_required_and_must_be_a_finite_time(self):
        for bad in (None, float("nan"), float("inf"), "soon"):
            with self.subTest(bad=bad), self.assertRaises(UnsupportedInput):
                self.rt.input_text("ABC123", source_frame=self.frame, not_after=bad)
        with self.assertRaises(TypeError):
            self.rt.input_text("ABC123", source_frame=self.frame)  # no deadline at all
        self.assertEqual((self.posted, self.log()), ([], []))

    def test_the_input_is_decided_and_confirmed_on_two_frames_and_carries_the_confirming_deadline(self):
        from android import actions
        modal = SimpleNamespace(kind="modal", title="兑换奖励", reason="")
        frames = [(modal, np.zeros((2, 2, 3), np.uint8), None) for _ in range(2)]
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _frame_still_valid=Mock(return_value=True))
        from android.device import FrameClock
        clocks = {id(frames[0][1]): FrameClock(90.0, 90.4), id(frames[1][1]): FrameClock(99.6, 100.0)}
        state = SimpleNamespace(clock_of=lambda frame: clocks.get(id(frame)))
        with patch.object(pages, "screen_now", side_effect=frames), \
                patch("android.device.device_input", return_value=state), \
                patch.object(pages, "send_text", return_value=True) as send:
            self.assertTrue(pages.input_text_on_screen(rt, "X1", "输入框", lambda s, f, r: True))
        # The deadline: the confirming frame's screencap dispatch + CONFIRM_DEADLINE_S, as for a tap (2026-12-08).
        send.assert_called_once_with(rt, "X1", frames[1][1], not_after=100.0 + actions.CONFIRM_DEADLINE_S)
        refused = [(modal, np.zeros((2, 2, 3), np.uint8), None),
                   (SimpleNamespace(kind="unknown", title="", reason="x"), np.ones((2, 2, 3), np.uint8), None)]
        with patch.object(pages, "screen_now", side_effect=refused), patch.object(pages, "send_text") as send:
            with self.assertRaises(pages.FrameMismatch) as caught:
                pages.input_text_on_screen(rt, "X1", "输入框", lambda s, f, r: s.kind == "modal")
        send.assert_not_called()
        self.assertIs(caught.exception.frame, refused[1][1])

    def test_an_expired_confirmation_is_decided_again_on_new_frames(self):
        modal = SimpleNamespace(kind="modal", title="兑换奖励", reason="")
        frames = [(modal, np.zeros((2, 2, 3), np.uint8), None) for _ in range(6)]
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _frame_still_valid=Mock(return_value=True))
        with patch.object(pages, "screen_now", side_effect=frames), \
                patch.object(pages, "send_text", side_effect=[DecisionExpired("late"), True]) as send:
            self.assertTrue(pages.input_text_on_screen(rt, "X1", "输入框", lambda s, f, r: True))
        self.assertEqual([c.args[2] for c in send.call_args_list], [frames[1][1], frames[3][1]])
        frames = [(modal, np.zeros((2, 2, 3), np.uint8), None) for _ in range(6)]
        with patch.object(pages, "screen_now", side_effect=frames), \
                patch.object(pages, "send_text", side_effect=DecisionExpired("late")) as send, \
                self.assertRaises(pages.PageMismatch):
            pages.input_text_on_screen(rt, "X1", "输入框", lambda s, f, r: True)
        self.assertEqual(send.call_count, 3)

    def test_the_whole_path_on_a_real_runtime_sends_once(self):
        modal = SimpleNamespace(kind="modal", title="兑换奖励", reason="")
        confirming = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(confirming, 0, SimpleNamespace(state="none", boot_id="boot", latest=1))
        self.rt._frame_still_valid = Mock(return_value=True)
        with patch.object(pages, "screen_now", side_effect=[(modal, self.frame, None), (modal, confirming, None)]):
            self.assertTrue(pages.input_text_on_screen(self.rt, "ABC123", "输入框", lambda s, f, r: True))
        self.assertEqual(self.posted, ["ABC123"])


class RedactionTests(FreshAndroidState):
    """Nothing an Android run writes (message log, failure scenes) or shows holds a UID: everything is redacted in the
    Android package before upstream's message_log.write_message or diagnostics.FailureEvidence.save sees it."""

    TEXTS = (f"UID {UID}", f"账号：{UID}", f"/logs/uid{UID}/scene.json", f"UID_{UID}", f"d{UID}", f"UID _{UID}")

    def boundaries(self, uid_text):
        from android import registration
        from android.session import AndroidEvidence
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        shown = []
        evidence = AndroidEvidence()
        evidence.observe("recognition", node="X", results=[{"text": uid_text, "score": 0.99}])
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt._evidence, rt._focus_generation, rt.navigation_halted = evidence, 0, False
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False),
                                     run_task=lambda node, override: shown.append(json.dumps(override,
                                                                                             ensure_ascii=False)))
        frame = np.full((720, 1280, 3), 120, np.uint8)
        with patch("android.runtime.active_session", return_value=None), \
                patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(root)}):
            evidence.save("action_exception", f"异常：页面标题「{uid_text}」", details={"row": uid_text,
                                                                                  "traceback": uid_text})
            rt.diagnostic("android_test_stop_0", f"守卫拦下了一行「{uid_text}」", image=frame, details={"digits": UID})
            registration.write_message(f"详细：{uid_text}", uid_text, report=uid_text)
            rt.log(f"读到 {uid_text}", live=True)
            with patch("android.runtime.write_message", return_value=False):
                rt.log(f"读到 {uid_text}")  # the message file failed: the text itself is displayed
            shown.append(registration._android_redacted(f"probe 未完成：{uid_text}。"))
        written = [path.read_text(encoding="utf-8") for path in root.rglob("*") if path.suffix in (".json", ".log")]
        # Everything lands under logs/android/, nothing under the debug/ tree the desktop collector uploads.
        self.assertTrue(all(path.is_relative_to(root / "logs" / "android") for path in root.rglob("*") if path.is_file()))
        return written, shown

    def test_android_writes_and_shows_no_uid_at_any_boundary(self):
        for uid_text in self.TEXTS:
            with self.subTest(text=len(uid_text)):
                written, shown = self.boundaries(uid_text)
                self.assertEqual(len([text for text in written if text.lstrip().startswith("{\n")]), 2)  # 2 scenes
                self.assertTrue(written and len(shown) == 3)  # two log displays and the failure line
                for text in (*written, *shown):
                    self.assertNotIn(UID[:5], text)
                self.assertTrue(all(account.UID_MASK in text for text in written))
                self.assertTrue(any("[[LIVE]]" in text for text in shown))

    def test_a_report_is_kept_in_the_text_of_upstreams_record(self):
        from android import registration
        root = Path(tempfile.mkdtemp())
        with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(root)}):
            registration.write_message("路线完成", None, report="路线完成")
            registration.write_message("走路探针", "显示", report="到了")
        lines = [json.loads(line) for path in (root / "logs/android/messages").glob("*.log")
                 for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(line["message"], line["display"]) for line in lines],
                         [("[[REPORT]]路线完成", None), ("走路探针\n[[REPORT]]到了", "显示")])
        self.assertTrue(all(set(line) == {"timestamp", "pid", "action", "message", "display"} for line in lines))

    def test_an_exception_trace_is_masked_on_stderr(self):
        from android import registration
        try:
            raise PermissionError(13, "Permission denied", f"/logs/UID_{UID}/scene.json")
        except PermissionError:
            with patch.object(sys, "stderr") as stderr:
                registration._print_exc()
        written = "".join(c.args[0] for c in stderr.write.call_args_list)
        self.assertIn("PermissionError", written)
        self.assertNotIn(UID[:5], written)

    def test_time_stamps_file_names_and_other_numbers_are_kept(self):
        for kept in ("2026-11-27T10:15:30.123+08:00", "on_error/20261127-101530-123456-action_exception-ab12cd34.jpg",
                     "46ms", "1049米", "¥648", "valid 2024", "squid-1234"):
            with self.subTest(text=kept):
                self.assertEqual(account.scrub(kept), kept)


class WrapperTests(FreshAndroidState):
    def context(self, info):
        notices = []
        controller = SimpleNamespace(info=info)
        tasker = SimpleNamespace(controller=controller, stopping=False, post_stop=Mock())
        return SimpleNamespace(tasker=tasker, run_task=Mock(side_effect=lambda entry, override: notices.append(
            override["MaaNikki_Daily_Message"]["focus"]["Node.Action.Starting"]))), notices

    def run_probe(self, info, run):
        from android.session import _SESSIONS

        class Probe:
            pass
        Probe.run = lambda self, context, argv: run(context)
        Probe = register_probe("test.android_core.probe", Probe)
        context, notices = self.context(info)
        saved = []
        _SESSIONS.clear()
        try:
            with android_run(), patch("android.registration._print_exc"), \
                    patch("android.session.AndroidEvidence.save", side_effect=lambda stage, reason, **kw: saved.append(
                        (stage, reason))):
                result = Probe().run(context, SimpleNamespace(node_name="MaaNikki_Android_Probe",
                                                              task_detail=SimpleNamespace(task_id=7)))
        finally:
            _SESSIONS.clear()
        return result, notices, saved

    def test_a_desktop_connection_is_refused_before_any_action_code(self):
        # Risk R7: PI_CONTROLLER said Adb, but the controller this run is bound to is not an ADB connection.
        for info in ({"type": "win32", "hwnd": 1}, {"type": "macos"}, {"type": "adb"}, None):
            with self.subTest(info=info):
                body = Mock(return_value=True)
                result, notices, saved = self.run_probe(info, body)
                self.assertFalse(result)
                body.assert_not_called()
                self.assertEqual([stage for stage, _r in saved], ["action_exception"])
                self.assertTrue(any("当前连接不是安卓模拟器" in n for n in notices), notices)

    def test_an_adb_connection_runs_the_action_in_an_android_session(self):
        from android.session import AndroidSession, active_session
        seen = []
        result, notices, saved = self.run_probe(INFO, lambda context: (seen.append(active_session()), True)[1])
        self.assertTrue(result)
        self.assertIsInstance(seen[0], AndroidSession)
        self.assertEqual((notices, saved), ([], []))

    def test_record_writes_to_the_running_actions_profile_only(self):
        from android import runtime
        profiles = []

        def body(context):
            runtime.record("confirm.elapsed", .25)
            profiles.append(runtime._PROFILE.get())
            return True
        with patch("client_config.logs_dir", lambda _root: Path(tempfile.mkdtemp())):
            result, _notices, _saved = self.run_probe(INFO, body)
        self.assertTrue(result)
        stages = profiles[0].snapshot()["stages"]
        self.assertEqual(stages["confirm.elapsed"]["count"], 1)
        self.assertIsNone(runtime._PROFILE.get())  # nothing outside an action
        runtime.record("confirm.elapsed", .25)  # outside an action: nowhere, no error


class ReviewRound1Tests(FreshAndroidState):
    """Codex review round 1 of P2: queued lifts survive every stop, deadlines are required and checked last, the
    Android output stays outside the desktop collector's tree."""

    def tap_runtime(self):
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, post_stop=Mock()),
                                     run_action_direct=Mock(return_value=SimpleNamespace(success=True)))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.ensure_frame, rt.invalidate_frame = Mock(), Mock(return_value=True), Mock()
        rt._evidence = SimpleNamespace(observe=Mock(), remember_frame=Mock())
        rt.pause = Mock(return_value=True)
        from android_test_support.backend import advancing_snapshots
        rt._device_target = SimpleNamespace(foreground=Mock(return_value=True), exists=Mock(return_value=True),
                                            serial=INFO["adb_serial"],
                                            touch_snapshot=Mock(side_effect=advancing_snapshots()))
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(frame, 0, SimpleNamespace(state="none", boot_id=None, latest=900))
        return rt, frame

    def test_no_session_stop_clears_a_queued_lift(self):
        from android.session import AndroidSession, TaskStopped
        from navigation.models import GameWindowClosed
        self.state.lifts_outstanding = True
        context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, post_stop=Mock()), run_task=Mock())
        session = AndroidSession(context)
        session.evidence.save = Mock()
        with self.assertRaises(TaskStopped):
            session.validate_frame(np.zeros((960, 1280, 3), np.uint8))
        with self.assertRaises(GameWindowClosed):
            session.window_closed()
        context.tasker.post_stop.assert_not_called()
        self.state.lifts_outstanding = False
        with self.assertRaises(GameWindowClosed):
            AndroidSession(context).window_closed()
        context.tasker.post_stop.assert_called_once_with()

    def test_a_late_wrong_size_frame_is_not_validated_once_input_halted(self):
        # A capture paused before its final locked step, while a gesture ended with its lift still queued and input
        # halted: the frame is dropped under the lock, never validated (which would stop the tasker).
        rt = AndroidRuntime.__new__(AndroidRuntime)
        frame = np.zeros((960, 1280, 3), np.uint8)
        rt.controller = SimpleNamespace(post_screencap=lambda: SimpleNamespace(wait=lambda: None, succeeded=True,
                                                                               get=lambda: frame))
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, post_stop=Mock()))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.invalidate_frame, rt.validate_frame = Mock(), Mock(), Mock()
        rt._evidence = SimpleNamespace(remember_frame=Mock())
        rt._active_inputs = Mock(return_value=None)
        rt._device_target = SimpleNamespace(touch_snapshot=Mock(return_value=None), foreground=lambda: True)
        readings = iter([True, True])

        def ready():
            result = next(readings)
            if result and rt._device_target.touch_snapshot.call_count:  # the post-capture check, then the halt
                self.state.lifts_outstanding = True
                self.state.halt()
            return result
        rt._device_focus_ready = ready
        with patch("android.runtime.active_session", return_value=None):
            self.assertIsNone(rt._capture())
        rt.validate_frame.assert_not_called()
        rt.context.tasker.post_stop.assert_not_called()

    def test_every_input_needs_a_finite_deadline(self):
        from android import gesture as g
        rt, frame = self.tap_runtime()
        with patch("android.runtime.active_session", return_value=None):
            for bad in ({}, {"_not_after": None}, {"_not_after": float("inf")}):
                with self.subTest(bad=bad), self.assertRaises(UnsupportedInput):
                    rt.action("Click", target=[10, 10], source_frame=frame, **bad)
            with self.assertRaises(UnsupportedInput):
                rt.gesture(g.joystick(270, 1, .5), source_frame=frame, not_after=None)
            for call in (lambda: rt.gesture(g.joystick(270, 1, .5), source_frame=frame),
                         lambda: g.joystick_step(rt, frame, 270, 1, .5),
                         lambda: g.bell_step(rt, frame, (616, 612), 4.0),
                         lambda: g.camera_drag(rt, frame, (640, 300), (840, 300), .4)):
                with self.assertRaises(TypeError):  # no default: the keyword is required
                    call()
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.marker().exists())

    def test_the_deadline_is_checked_after_the_parameter_is_prepared(self):
        import android.runtime as runtime_module
        rt, frame = self.tap_runtime()
        deadline = real_time.monotonic() + 0.05
        prepare = runtime_module._android_parameters

        def slow_preparation(action, fields):  # the frame ages out while the Maa parameter is built
            end = real_time.monotonic() + 0.1
            while real_time.monotonic() < end:
                pass
            return prepare(action, fields)
        with patch("android.runtime.active_session", return_value=None), \
                patch.object(runtime_module, "_android_parameters", side_effect=slow_preparation), \
                self.assertRaises(DecisionExpired):
            rt.action("Click", target=[10, 10], source_frame=frame, _not_after=deadline)
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)

    def test_entering_the_profiling_block_cannot_push_a_tap_past_its_deadline(self):
        # Review round 2 of P2, finding 3 (Codex's case): the clock advances 0.05 s on entry to the input.action
        # profiling block; with the old order run_action_direct got a click at 1.05 against a 1.00 deadline.
        from contextlib import contextmanager
        clock = SimpleNamespace(now=0.97)

        @contextmanager
        def measure(name):
            if name == "input.action":
                clock.now += 0.05
            yield
        for deadline, sent in ((1.00, False), (1.10, True)):
            with self.subTest(deadline=deadline):
                rt, frame = self.tap_runtime()
                clock.now = 0.97
                with patch("android.runtime.active_session", return_value=None), \
                        patch("android.runtime.measure", measure), \
                        patch("android.runtime.wall_time.monotonic", side_effect=lambda: clock.now):
                    if sent:
                        self.assertTrue(rt.action("Click", target=[10, 10], source_frame=frame, _not_after=deadline))
                    else:
                        with self.assertRaises(DecisionExpired):
                            rt.action("Click", target=[10, 10], source_frame=frame, _not_after=deadline)
                self.assertEqual(rt.context.run_action_direct.called, sent)
                self.assertFalse(self.state.marker().exists())
                self.assertFalse(self.state.halted)
                self.assertEqual(self.state.inputs, 1 if sent else 0)  # an unsent tap is not counted
                self.state = self.fresh_state(Path(tempfile.mkdtemp()))
                patcher = patch.object(device, "_DEVICE_INPUT", self.state)
                patcher.start()
                self.addCleanup(patcher.stop)

    def test_a_camera_drag_past_its_frames_deadline_is_not_sent(self):
        # Codex's case: the same frame, focus unchanged, 60 s later.
        from android import gesture as g
        rt, frame = self.tap_runtime()
        decided = real_time.monotonic()
        with patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.wall_time.monotonic", return_value=decided + 60), \
                self.assertRaises(DecisionExpired):
            g.camera_drag(rt, frame, (640, 300), (840, 300), .4, not_after=decided + 1.0)
        rt.context.run_action_direct.assert_not_called()

    def test_the_android_output_is_outside_the_desktop_collectors_tree(self):
        # client/src-tauri/src/commands/utils.rs get_logs_dir() is <data>/debug; telemetry.rs passes it to
        # task_diagnostics.rs capture_task_start(), whose discover_files() walks it for *.log tails and on_error/
        # frames. Android writes under <data>/logs/android/ only.
        from android import paths
        data = Path(tempfile.mkdtemp())
        with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(data)}):
            for part in (device.FRAMEWORK_LOG_DIR, device.MESSAGES_DIR, device.EVIDENCE_DIR):
                path = paths.android_output_dir(part)
                self.assertTrue(path.is_relative_to(data / "logs" / "android"))
                self.assertFalse(path.is_relative_to(data / "debug"))
        self.assertNotEqual(device.ANDROID_OUTPUT_DIR[0].lower(), "debug")

    def test_observations_are_scrubbed_in_their_bounded_form_and_kind(self):
        from android.session import AndroidEvidence

        class Row:
            def __str__(self):
                return f"row UID {UID}"
        evidence = AndroidEvidence()
        evidence.observe(f"kind UID {UID}", row=Row(), nested={"deep": [[[[[[f"UID {UID}"]]]]]]})
        text = json.dumps(list(evidence.observations), ensure_ascii=False)
        self.assertNotIn(UID[:5], text)
        self.assertIn(account.UID_MASK, text)

    def test_the_evidence_frame_is_remembered_and_released_under_the_save_lock(self):
        from android.session import AndroidEvidence
        evidence = AndroidEvidence()
        frame = np.zeros((720, 1280, 3), np.uint8)
        done = threading.Event()
        with evidence._lock:
            thread = threading.Thread(target=lambda: (evidence.remember_frame(frame, 0), evidence.release_frame(),
                                                      done.set()))
            thread.start()
            self.assertFalse(done.wait(0.2))  # waits while a save holds the lock
        thread.join(2)
        self.assertTrue(done.is_set())


class SavedFrameMaskTests(FreshAndroidState):
    """Every frame an Android failure scene saves has both UID places blacked out, and its record lists both boxes as
    applied (2026-12-07: the record named upstream's corner mask but listed only the menu panel's box)."""

    def test_both_uid_places_are_black_and_recorded(self):
        import cv2
        from android import account
        from android.session import AndroidEvidence, MENU_UID_ROI
        data = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(data, ignore_errors=True))
        frame = np.full((720, 1280, 3), 200, np.uint8)
        # a made-up UID where the device frames show it (account.SLOT) and one on the menu's profile panel
        cv2.putText(frame, f"UID {UID}", (1, 713), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (30, 30, 30), 1, cv2.LINE_AA)
        cv2.putText(frame, UID, (950, 318), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (30, 30, 30), 1, cv2.LINE_AA)
        with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(data)}):
            reference = AndroidEvidence().save("android_test_stop_0", "x", image=frame)
        record = json.loads((data / "logs" / "android" / reference["record"]).read_text(encoding="utf-8"))
        image_path = data / "logs" / "android" / reference["image"]
        saved = cv2.imdecode(np.frombuffer(image_path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)  # any path's characters
        corner = json.loads((ROOT / "resource/data/diagnostic_images.json").read_text(encoding="utf-8"))["uid_roi"]
        self.assertEqual(record["masked"], ["uid_roi (resource/data/diagnostic_images.json)", corner,
                                            "menu profile panel (android.session.MENU_UID_ROI)", list(MENU_UID_ROI)])
        x0, y0, x1, y1 = account.SLOT
        cx, cy, cw, ch = corner
        self.assertTrue(cx <= x0 and x1 <= cx + cw and cy <= y0 and y1 <= cy + ch)  # the slot lies under the mask
        for x, y, w, h in (corner, MENU_UID_ROI):
            self.assertLessEqual(int(saved[y:y + h, x:x + w].max()), 16)  # black (JPEG noise only)
        self.assertGreater(int(saved[360, 640].min()), 180)  # the rest kept
        # the caller's frame is not changed: both made-up UIDs still drawn on it
        self.assertLess(int(frame[695:716, 0:90].min()), 100)
        self.assertLess(int(frame[300:325, 940:1135].min()), 100)


    def test_a_frame_of_another_size_is_not_saved(self):
        # Plan risk 179 (Codex p8-account-gate-r1, finding 2): a letterboxed capture's UID places are not known.
        from android.session import AndroidEvidence
        data = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(data, ignore_errors=True))
        for shape in ((960, 1280, 3), (720, 1600, 3), (360, 640, 3)):
            with self.subTest(shape=shape), patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(data)}):
                reference = AndroidEvidence().save("frame_size", f"x{shape}", image=np.full(shape, 200, np.uint8))
                record = json.loads((data / "logs" / "android" / reference["record"]).read_text(encoding="utf-8"))
                self.assertEqual((reference["image"], reference["image_status"]), (None, "withheld"))
                self.assertEqual((record["image_status"], record["frame_size"]), ("withheld", [shape[1], shape[0]]))
                self.assertNotIn("image", record)
        self.assertEqual([p for p in data.rglob("*") if p.suffix in (".jpg", ".png")], [])


class ReviewRound2Tests(FreshAndroidState):
    def test_republish_is_declined_and_writes_nothing(self):
        # Codex round 2, finding 4: upstream's republish looks under debug/on_error/ and logs through upstream's writer.
        import diagnostics
        import message_log
        from android.session import AndroidEvidence
        data = Path(tempfile.mkdtemp())
        evidence = AndroidEvidence()
        upstream = Mock(side_effect=AssertionError("upstream writer"))
        with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(data)}), \
                patch.object(message_log, "write_message", upstream), patch.object(diagnostics, "write_message", upstream):
            reference = evidence.save("android_stage", "x", image=np.full((720, 1280, 3), 90, np.uint8))
            files = sorted(path.relative_to(data).as_posix() for path in data.rglob("*") if path.is_file())
            self.assertIsNone(evidence.republish([reference, {"record": "on_error/x.json"}]))
        upstream.assert_not_called()
        self.assertEqual(sorted(path.relative_to(data).as_posix() for path in data.rglob("*") if path.is_file()), files)
        self.assertFalse((data / "debug").exists())

    def test_a_nested_callback_without_a_tasker_does_not_inherit_the_outer_session(self):
        from android.session import _SESSIONS, android_session
        outer = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()))
        _SESSIONS.clear()
        try:
            with android_session(outer, 1) as session:
                self.assertIsNotNone(session)
                with android_session(SimpleNamespace(tasker=None), 1) as nested:
                    self.assertIsNone(nested)  # the wrapper then refuses it (R7 cannot be skipped)
            # Through the wrapper: the nested action's code never runs.
            body = Mock(return_value=True)

            class Inner:
                pass
            Inner.run = lambda self, context, argv: body()
            Inner = register_probe("test.android_core.nested_inner", Inner)

            class Outer:
                pass
            Outer.run = lambda self, context, argv: Inner().run(SimpleNamespace(tasker=None, run_task=Mock()),
                                                                  SimpleNamespace(node_name="inner"))
            Outer = register_probe("test.android_core.nested_outer", Outer)
            context = SimpleNamespace(run_task=Mock(), tasker=SimpleNamespace(
                controller=SimpleNamespace(info=INFO), stopping=False, post_stop=Mock()))
            with patch("android.registration._print_exc"), patch("android.session.AndroidEvidence.save"):
                self.assertFalse(Outer().run(context, SimpleNamespace(node_name="outer",
                                                                      task_detail=SimpleNamespace(task_id=2))))
            body.assert_not_called()
        finally:
            _SESSIONS.clear()

    def test_the_scoped_action_name_is_redacted_in_the_message_record(self):
        from android import messages
        data = Path(tempfile.mkdtemp())
        with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(data)}), messages.message_scope(f"Node_UID {UID}"):
            self.assertTrue(messages.write_message("x", None))
        text = "".join(path.read_text(encoding="utf-8") for path in (data / "logs/android/messages").glob("*.log"))
        self.assertNotIn(UID[:5], text)
        self.assertIn(account.UID_MASK, json.loads(text.splitlines()[0])["action"])


class ReviewRound3Tests(FreshAndroidState):
    def test_a_window_closed_stop_is_not_kept_waiting_by_a_capture_that_loses_focus(self):
        # Codex round 3: callback A sees the game exit and posts the queue stop (under the input lock) while callback
        # B's screencap is in flight and the device loses focus. B used to enter the focus pause holding the lock,
        # polling a tasker that could never be stopped. Now the stop is posted and both callbacks end.
        from android.session import AndroidSession, TaskStopped, _SESSIONS, android_session
        from navigation.models import GameWindowClosed
        focus = SimpleNamespace(game=True)
        in_screencap, release_screencap = threading.Event(), threading.Event()
        tasker = SimpleNamespace(stopping=False)
        tasker.post_stop = Mock(side_effect=lambda: setattr(tasker, "stopping", True))
        frame = np.zeros((720, 1280, 3), np.uint8)

        def screencap():
            def wait():
                focus.game = False  # the device shows something else from now on
                in_screencap.set()
                release_screencap.wait(5)
            return SimpleNamespace(wait=wait, succeeded=True, get=lambda: frame)
        controller = SimpleNamespace(info=INFO, post_screencap=screencap)
        tasker.controller = controller
        paused = threading.Event()  # B has entered the focus pause (its pause notice), outside the input lock

        def run_task(entry, override):
            if "任务暂停" in override["MaaNikki_Daily_Message"]["focus"]["Node.Action.Starting"]:
                paused.set()
        context = SimpleNamespace(tasker=tasker, run_task=Mock(side_effect=run_task))
        gate = SimpleNamespace(foreground=lambda: focus.game, check=Mock(), stopped=lambda: tasker.stopping,
                               release=Mock(), target=SimpleNamespace(exists=lambda: True, minimized=lambda: False))
        outcome = {}

        def capture():
            try:
                with android_session(context, 4) as session:
                    session.adapter = gate
                    rt = AndroidRuntime(context)
                    rt._device_target = SimpleNamespace(touch_snapshot=lambda: SimpleNamespace(
                        state="none", boot_id=None, latest=1))
                    outcome["capture"] = rt.capture()
            except BaseException as error:  # noqa: BLE001 - reported below
                outcome["capture"] = error

        def window_closed():
            try:
                AndroidSession(context).window_closed()
            except BaseException as error:  # noqa: BLE001
                outcome["closed"] = error
        _SESSIONS.clear()
        b = threading.Thread(target=capture, daemon=True)
        a = threading.Thread(target=window_closed, daemon=True)
        try:
            b.start()
            self.assertTrue(in_screencap.wait(5))
            release_screencap.set()
            self.assertTrue(paused.wait(5))  # deterministic order: the stop comes while B waits for the game
            a.start()
            a.join(5)
            b.join(5)
            alive = (a.is_alive(), b.is_alive())
        finally:
            tasker.stopping = True  # frees a thread left behind by a regression
            release_screencap.set()
            _SESSIONS.clear()
        self.assertEqual(alive, (False, False))
        tasker.post_stop.assert_called_once_with()
        self.assertIsInstance(outcome["closed"], GameWindowClosed)
        self.assertIsInstance(outcome["capture"], TaskStopped)  # the focus pause ended with the stop


class ParentExitTests(FreshAndroidState):
    """Deliberate difference 3 (risk 177): when the agent's parent is gone, an Android stop, a bounded grace for the
    running actions, then the AgentServer shut down and the process ended (fakes only: nothing is killed here)."""

    def test_the_watchdog_fires_once_when_the_process_is_reparented(self):
        from android import agent_main
        on_exit, sleep = Mock(), Mock()
        agent_main.watch_parent(on_exit, getppid=Mock(side_effect=[500, 500, 500, 1]), sleep=sleep, poll=1.0)
        on_exit.assert_called_once_with()
        self.assertEqual(sleep.call_args_list, [unittest.mock.call(1.0)] * 3)
        on_exit.reset_mock()
        sleep.reset_mock()
        agent_main.watch_parent(on_exit, getppid=Mock(return_value=1), sleep=sleep)  # orphaned before it started
        on_exit.assert_called_once_with()
        sleep.assert_not_called()

    def test_the_stop_is_honoured_and_nothing_on_disk_changes(self):
        from android import agent_main
        from android.session import AndroidInput, AndroidSession, TaskStopped, _ACTIVE
        marker = self.state.marker()
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{"unconfirmed": true}')  # a touch left unconfirmed: its marker stays as it is
        order = []
        with patch("android.registration.running_actions", side_effect=[1, 1, 0]), \
                patch("time.sleep"), \
                patch("android.isolation.report_isolation", side_effect=lambda: order.append("isolation line")):
            agent_main.parent_exited(lambda: order.append("shut_down"), exit_process=lambda code: order.append(code),
                                     timer=QuietTimer)
        self.assertEqual(order, ["isolation line", "shut_down", 0])  # the isolation line before the teardown
        self.assertTrue(self.state.parent_exited)
        self.assertEqual(marker.read_text(), '{"unconfirmed": true}')
        self.assertFalse(self.state.stop_request().exists())  # no stop request written
        self.assertFalse(self.state.halted)
        self.assertFalse(device.android_user_stop(ask_tasker=False))  # not a user stop
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt.navigation_halted, rt.context = False, SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        with patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.stopped)
            self.assertTrue(rt._stopped_now())
        session = AndroidSession(SimpleNamespace(tasker=SimpleNamespace(stopping=False)))
        self.assertTrue(session.stopped(fresh=True))
        token = _ACTIVE.set(session)
        try:
            gate = AndroidInput.__new__(AndroidInput)
            gate.stopped = session.stopped
            with self.assertRaises(TaskStopped):  # ends as stopped, not as 已停止导航
                gate.check()
        finally:
            _ACTIVE.reset(token)

    def test_a_tap_after_the_parent_exit_is_not_sent_or_reserved(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(frame, 0, SimpleNamespace(state="none", boot_id="boot", latest=1))
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False), run_action_direct=Mock())
        rt.navigation_halted, rt._focus_generation, rt._evidence = False, 0, SimpleNamespace(observe=Mock())
        rt.check_focus, rt.ensure_frame, rt.invalidate_frame = Mock(), Mock(return_value=True), Mock()
        self.state.mark_parent_exited()
        with patch("android.runtime.active_session", return_value=None):
            self.assertFalse(rt.action("Click", target=[10, 10], source_frame=frame, _not_after=LATER))
        rt.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)

    def test_the_grace_is_bounded_and_a_failed_shut_down_still_exits(self):
        from android import agent_main
        clock = SimpleNamespace(now=0.0)
        exits = []

        def sleep(seconds):
            clock.now += seconds
        with patch("android.registration.running_actions", return_value=1):  # an action that never returns
            agent_main.parent_exited(Mock(side_effect=RuntimeError("gone")), exit_process=exits.append,
                                     monotonic=lambda: clock.now, sleep=sleep, timer=QuietTimer)
        self.assertEqual(exits, [0])
        self.assertGreaterEqual(clock.now, agent_main.PARENT_EXIT_GRACE_S)
        self.assertLess(clock.now, agent_main.PARENT_EXIT_GRACE_S + 0.1)

    def test_a_forced_exit_timer_is_armed_after_the_grace_and_before_the_teardown(self):
        from android import agent_main
        order = []

        class Timer:
            def __init__(self, interval, function, args):
                self.interval, self.function, self.args, self.daemon = interval, function, args, False

            def start(self):
                order.append(("timer", self.interval, self.daemon))
                self.armed = self
        with patch("android.registration.running_actions", return_value=0):
            agent_main.parent_exited(lambda: order.append("shut_down"), exit_process=lambda code: order.append(code),
                                     timer=Timer)
        self.assertEqual(order, [("timer", agent_main.FORCED_EXIT_S, True), "shut_down", 0])

    def test_the_watchdog_runs_everywhere_but_windows(self):
        from android import agent_main
        self.assertFalse(agent_main.parent_watch_host("win32"))
        self.assertTrue(agent_main.parent_watch_host("darwin"))
        watch = Mock()
        self.assertIsNone(agent_main.start_parent_watch(Mock(), platform="win32", watch=watch))
        watch.assert_not_called()
        exited, shut_down = Mock(), Mock()
        thread = agent_main.start_parent_watch(shut_down, platform="darwin",
                                               watch=lambda on_exit: on_exit(), exited=exited)
        thread.join(2)
        self.assertTrue(thread.daemon)
        exited.assert_called_once_with(shut_down)

    def test_the_clients_stop_pipe_sets_the_stop_every_action_honours(self):
        """P5 review round 1, finding 1: the client's stop that needs no data directory."""
        import io
        from android import agent_main
        from android.device import device_input
        on_stop = Mock()
        self.assertTrue(agent_main.watch_stop_pipe(on_stop, io.StringIO("noise\n  stop \nstop\n")))
        on_stop.assert_called_once_with()
        later = Mock()
        self.assertFalse(agent_main.watch_stop_pipe(later, io.StringIO("stopped\n")))  # end of stream: no stop
        later.assert_not_called()
        # Only when the client asked for it: stdin is not read otherwise.
        self.assertIsNone(agent_main.start_stop_pipe_watch({}, io.StringIO("stop\n"), on_stop=Mock()))
        self.assertIsNone(agent_main.start_stop_pipe_watch({"MAANIKKI_ANDROID_STOP_PIPE": "1"}, io.StringIO("stop\n"),
                                                           on_stop=Mock()))
        self.assertFalse(device_input().parent_exited)
        from android.device import android_user_stop
        self.assertFalse(android_user_stop(ask_tasker=False))
        thread = agent_main.start_stop_pipe_watch({"MAANIKKI_ANDROID_STOP_PIPE": "stdin"}, io.StringIO("stop\n"))
        thread.join(2)
        self.assertTrue(thread.daemon)
        self.assertTrue(device_input().parent_exited)  # every stop check honours it
        # P5 round 2, finding 6: a user stop (no 任务未完成 for it), unlike a real parent exit.
        self.assertTrue(device_input().client_stopped)
        self.assertTrue(android_user_stop(ask_tasker=False))
        self.assertTrue(device_input().stop_requested())

    def test_a_parent_exit_is_no_user_stop_but_the_pipe_stop_is(self):
        from android.device import android_user_stop, device_input
        device_input().mark_parent_exited()
        self.assertFalse(device_input().client_stopped)
        self.assertFalse(android_user_stop(ask_tasker=False))

    def test_a_closed_or_missing_stdin_ends_the_reader_quietly(self):
        import io
        from android import agent_main
        on_stop = Mock()
        closed = io.StringIO("stop\n")
        closed.close()
        self.assertFalse(agent_main.watch_stop_pipe(on_stop, closed))
        with patch.object(agent_main.sys, "stdin", None):
            self.assertFalse(agent_main.watch_stop_pipe(on_stop))
        on_stop.assert_not_called()

    def test_a_user_cancellation_through_the_pipe_ends_an_action_without_a_failure_message(self):
        from android import task_actions
        from android.device import device_input
        logged = []

        class Runtime:
            stopped = False

            def log(self, text):
                logged.append(text)
        from android import signin
        device_input().mark_client_stop()
        # the flow's own exception handling (the sign-in look before it has its tests in test_android_signin.py)
        with patch.object(task_actions, "_runtime", return_value=Runtime()), \
                patch.object(signin, "take", return_value=True):
            self.assertFalse(task_actions._gameplay(object(), Mock(side_effect=RuntimeError("cut"))))
        self.assertEqual(logged, [])

    def test_running_actions_are_counted_also_when_they_raise(self):
        from android import registration
        seen = []

        class Probe:
            def run(self, context, argv):
                seen.append(registration.running_actions())
                raise RuntimeError("x")
        Probe = register_probe("test.android_core.counted", Probe)
        context = SimpleNamespace(run_task=Mock(), tasker=SimpleNamespace(
            controller=SimpleNamespace(info=INFO), stopping=False, post_stop=Mock()))  # a valid fake Adb connection
        from android.session import _SESSIONS
        _SESSIONS.clear()
        try:
            with patch("android.registration._print_exc"), patch("android.session.AndroidEvidence.save"):
                self.assertFalse(Probe().run(context, SimpleNamespace(node_name="n", task_detail=SimpleNamespace(
                    task_id=5))))
        finally:
            _SESSIONS.clear()
        self.assertEqual((seen, registration.running_actions()), ([1], 0))

    def test_an_action_without_a_tasker_is_refused_before_its_code(self):
        # R7 cannot be skipped: no tasker means no controller to check, so no action code runs.
        body = Mock(return_value=True)

        class Probe:
            pass
        Probe.run = lambda self, context, argv: body()
        Probe = register_probe("test.android_core.no_tasker", Probe)
        context = SimpleNamespace(run_task=Mock(), tasker=None)
        with patch("android.registration._print_exc"):
            self.assertFalse(Probe().run(context, SimpleNamespace(node_name="n")))
        body.assert_not_called()


class SwipeParameterTests(unittest.TestCase):
    def test_a_swipe_holds_still_at_its_end_only_when_asked(self):
        # the map's drags hold 300 ms before the lift (game 3.0's map slides on after a moving lift); other swipes not
        import android.runtime as runtime_module
        _name, held = runtime_module._android_parameters("Swipe", {"begin": [10, 20], "end": [30, 40], "duration": 500,
                                                                   "end_hold": 300})
        _name, plain = runtime_module._android_parameters("Swipe", {"begin": [10, 20], "end": [30, 40], "duration": 500})
        self.assertEqual((list(held.end_hold), list(plain.end_hold)), ([300], [0]))
        self.assertEqual(list(held.duration), [500])
        from android import check_touch_fields
        from android.target import UnsupportedInput
        check_touch_fields("Swipe", {"begin": [10, 20], "end": [30, 40], "duration": 500, "end_hold": 300})
        for hold in (-1, 1001, 1.5, "300"):
            with self.subTest(hold=hold), self.assertRaises(UnsupportedInput):
                check_touch_fields("Swipe", {"begin": [10, 20], "end": [30, 40], "duration": 500, "end_hold": hold})
        with self.assertRaises(UnsupportedInput):
            check_touch_fields("Click", {"target": [10, 20], "end_hold": 300})


class MenuUidMaskTests(unittest.TestCase):
    """Deliberate difference 4: every frame Android saves also has the 美鸭梨 menu's UID panel blacked out."""

    def frame(self, value=200, size=(720, 1280)):
        return np.full((*size, 3), value, np.uint8)

    def test_the_panel_is_blacked_out_on_a_copy(self):
        from android.session import masked_frame
        frame = self.frame()
        masked = masked_frame(frame)
        self.assertTrue((masked[290:335, 900:1180] == 0).all())
        self.assertTrue((masked[289, 900:1180] == 200).all() and (masked[335, 900:1180] == 200).all())
        self.assertTrue((masked[290:335, 899] == 200).all() and (masked[290:335, 1180] == 200).all())
        self.assertTrue((frame == 200).all())  # the frame itself is untouched
        big = masked_frame(self.frame(size=(1440, 2560)))  # scaled like the corner mask
        self.assertTrue((big[580:670, 1800:2360] == 0).all() and (big[579, 1800:2360] == 200).all())

    def saved(self, save):
        import cv2
        data = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(data, ignore_errors=True))
        with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(data)}):
            reference = save()
        root = data / "logs" / "android"
        self.assertFalse((data / "debug").exists())
        records = sorted((root / "on_error").glob("*.json"))
        images = [cv2.imread(str(path)) for path in sorted((root / "on_error").glob("*"))
                  if path.suffix in (".jpg", ".png")]
        return reference, [json.loads(path.read_text(encoding="utf-8")) for path in records], images

    def assert_masked(self, image):
        self.assertLess(image[295:330, 905:1175].max(), 20)  # the menu's UID panel (near black on a JPEG)
        self.assertLess(image[685:715, 5:205].max(), 20)      # upstream's HUD corner, still masked
        self.assertGreater(image[100:200, 300:600].min(), 180)  # the rest kept

    def test_a_provided_and_the_last_observed_frame_are_both_saved_masked(self):
        from android.session import AndroidEvidence
        evidence = AndroidEvidence()
        provided = self.frame()
        _ref, records, images = self.saved(lambda: evidence.save("android_stage", "x", image=provided))
        self.assertEqual(len(images), 1)
        self.assert_masked(images[0])
        self.assertEqual(records[0]["frame_source"], "provided")
        self.assertTrue((provided == 200).all())
        observed = self.frame()
        evidence.remember_frame(observed, 0)
        _ref, records, images = self.saved(lambda: evidence.save("android_stage", "y"))
        self.assert_masked(images[0])
        self.assertEqual(records[0]["frame_source"], "last_observed")  # still recorded as upstream does
        self.assertIs(evidence.frame, observed)  # put back
        self.assertTrue((observed == 200).all())
        # Upstream's dedupe still sees one frame (one masked copy per frame): the same scene is not saved twice.
        reference, records, images = self.saved(lambda: evidence.save("android_stage", "y"))
        self.assertIsNone(reference)
        self.assertEqual(images, [])

    def test_a_stop_frame_is_saved_lossless_and_a_routine_one_as_jpeg(self):
        """Risk 713: the frames of a stop are PNG, pixel for pixel the judged frame outside the two masked UID places;
        the routine stages (the walker's shadow and float-air frames) stay JPEG."""
        from android.session import AndroidEvidence, ROUTINE_STAGES, masked_frame
        from diagnostics import diagnostic_image
        frame = np.random.default_rng(7).integers(0, 256, (720, 1280, 3), dtype=np.uint8)
        expected, _corner = diagnostic_image(masked_frame(frame))
        for stage in ("android_daily_stop_0", "android_move_screen", "action_failed", "android_move_silent"):
            evidence = AndroidEvidence()
            reference, records, images = self.saved(lambda: evidence.save(stage, "x", image=frame))
            self.assertTrue(reference["image"].endswith(".png"), (stage, reference))
            self.assertTrue(records[0]["image"].endswith(".png"))
            self.assertTrue((images[0] == expected).all(), stage)  # lossless: the judged image, masks aside
            self.assertEqual(int(images[0][295:330, 905:1175].max()), 0)  # the menu's UID panel
            self.assertEqual(int(images[0][685:715, 5:205].max()), 0)  # the HUD corner's
        self.assertEqual(ROUTINE_STAGES, {"android_move_shadow", "android_move_float_air"})
        for stage in sorted(ROUTINE_STAGES):
            evidence = AndroidEvidence()
            reference, _records, images = self.saved(lambda: evidence.save(stage, "x", image=frame))
            self.assertTrue(reference["image"].endswith(".jpg"), (stage, reference))
            self.assertLess(int(images[0][300:325, 910:1170].max()), 40)  # still masked (JPEG: near black)
            self.assertFalse((images[0] == expected).all())  # JPEG: not the same pixels

    def test_the_runtime_s_diagnostic_saves_it_masked(self):
        from android.session import AndroidEvidence
        rt = AndroidRuntime.__new__(AndroidRuntime)
        rt._evidence, rt._focus_generation = AndroidEvidence(), 0
        with patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.android_user_stop", return_value=False):
            _ref, _records, images = self.saved(lambda: rt.diagnostic("android_stage", "x", image=self.frame()))
        self.assert_masked(images[0])

class AndroidSessionTests(FreshAndroidState):
    def device(self, focus):
        state = SimpleNamespace(focus=focus)

        class Device(FakeShellController):
            def post_shell(inner, command, timeout):
                inner.outputs["mCurrentFocus"] = state.focus
                return super().post_shell(command, timeout)
        controller = Device({"pidof": "4242\n__exit=0\n"})
        controller.info = INFO
        for name in ("post_key_up", "post_key_down", "post_click_key", "post_touch_down", "post_touch_up",
                     "post_touch_move", "post_click", "post_start_app"):
            setattr(controller, name, Mock())
        return controller, state

    def test_a_lost_focus_always_pauses_and_brings_nothing_forward(self):
        from android.session import _SESSIONS, android_session
        controller, focus = self.device(FOCUS_LAUNCHER)
        # The desktop's lost-focus setting says "return to the game" or "background": an Android run never reads it.
        context = SimpleNamespace(tasker=SimpleNamespace(controller=controller, stopping=False), run_task=Mock(),
                                  get_node_data=Mock(return_value={"action": {"param": {
                                      "custom_action_param": {"mode": "return"}}}}))
        clock = SimpleNamespace(now=0.0)

        def sleep(seconds):
            clock.now += max(seconds, 1e-9)
            if clock.now >= 1:
                focus.focus = FOCUS_GAME  # the player switches back to the game on the device
        _SESSIONS.clear()
        try:
            with android_run(), android_session(context, 9) as session, \
                    patch("android.session.wall_time.monotonic", side_effect=lambda: clock.now), \
                    patch("android.session.wall_time.sleep", side_effect=sleep), \
                    patch("android.target.AndroidTarget.bring_to_foreground", side_effect=AssertionError):
                session.wait()
                self.assertEqual(session.generation, 1)  # resumed: frames from before are stale
                self.assertGreater(session.paused_seconds, 0)
        finally:
            _SESSIONS.clear()
        notices = [c.args[1]["MaaNikki_Daily_Message"]["focus"]["Node.Action.Starting"]
                   for c in context.run_task.call_args_list]
        self.assertEqual(notices, ["游戏已离开前台，任务暂停；切回无限暖暖后自动继续。", "游戏已回到前台，任务继续。"])
        context.get_node_data.assert_not_called()  # the lost-focus mode is not even read
        for name in ("post_key_up", "post_key_down", "post_click_key", "post_touch_down", "post_touch_up",
                     "post_touch_move", "post_click", "post_start_app"):
            getattr(controller, name).assert_not_called()
        self.assertTrue(all(c.startswith(("dumpsys window", "pidof")) for c in controller.commands))

    def test_the_input_gate_holds_nothing_and_a_user_stop_ends_as_stopped(self):
        from android.session import AndroidInput, TaskStopped
        from navigation.models import NavigationError
        controller, _focus = self.device(FOCUS_GAME)
        with android_run():
            gate = AndroidInput(controller, lambda: True)
            self.assertIsNone(gate.release())
            for name in ("hold", "key_down", "click_mouse", "native", "face_camera"):
                self.assertFalse(hasattr(gate, name), name)
            with self.assertRaises(NavigationError) as caught:  # stopped without a user stop: 已停止导航
                gate.check()
            self.assertNotIsInstance(caught.exception, TaskStopped)
            self.state.stop_request().parent.mkdir(parents=True, exist_ok=True)
            self.state.stop_request().write_text("stop")
            with self.assertRaises(TaskStopped):
                gate.check()
        self.assertEqual(controller.commands, [])

    def test_a_wrong_size_frame_stops_the_queue_once(self):
        from android.session import AndroidSession, TaskStopped
        context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, post_stop=Mock()), run_task=Mock())
        session = AndroidSession(context)
        session.evidence.save = Mock()
        with self.assertRaises(TaskStopped):
            session.validate_frame(np.zeros((1080, 1920, 3), np.uint8))
        with self.assertRaises(TaskStopped):
            session.validate_frame(np.zeros((720, 1280, 3), np.uint8))  # the failure stands
        context.tasker.post_stop.assert_called_once()
        session.evidence.save.assert_called_once()
        self.assertTrue(session.stopped())
        fresh = AndroidSession(context)
        fresh.validate_frame(np.zeros((720, 1280, 3), np.uint8))
        self.assertTrue(fresh.frame_validated)

    def test_the_session_is_shared_by_nested_actions_and_cleared_after(self):
        from android.session import _RUNNING, _SESSIONS, active_session, android_session
        context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()))
        _SESSIONS.clear()
        try:
            with android_session(context, 3) as outer:
                outer.adapter = object()
                with android_session(context, 3) as inner:
                    self.assertIs(inner, outer)
                self.assertIs(active_session(), outer)
            self.assertIsNone(active_session())
            self.assertIsNone(outer.adapter)
            self.assertEqual(_RUNNING, {})
            self.assertIn(outer, _SESSIONS.values())  # pause accounting carries over to the task's next node
            context.tasker.stopping = True
            with android_session(context, 3):
                pass
            self.assertNotIn(outer, _SESSIONS.values())  # a stopping task forgets its session
        finally:
            _SESSIONS.clear()

    def test_active_time_does_not_count_a_pause_and_ends_on_a_stop(self):
        from android.session import AndroidSession, TaskStopped, _ACTIVE, android_time
        context = SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        session = AndroidSession(context)
        session.wait = Mock()
        session.paused_seconds = 5.0
        token = _ACTIVE.set(session)
        try:
            with patch("android.session.wall_time.monotonic", return_value=105.0):
                self.assertEqual(android_time.monotonic(), 100.0)
            ticks, clock = [], SimpleNamespace(now=200.0)

            def sleep(seconds):
                ticks.append(seconds)
                clock.now += seconds
                if len(ticks) == 2:
                    context.tasker.stopping = True
            with patch("android.session.wall_time.monotonic", side_effect=lambda: clock.now), \
                    patch("android.session.wall_time.sleep", side_effect=sleep), self.assertRaises(TaskStopped):
                android_time.sleep_for(10)
        finally:
            _ACTIVE.reset(token)
        self.assertLessEqual(len(ticks), 3)  # the stop is seen within the stop poll's reuse interval
        self.assertLess(clock.now - 200.0, 1)


class LayoutAndLockTests(FreshAndroidState):
    def test_the_data_root_layout_is_unchanged(self):
        root = self.data_root
        self.assertEqual(self.state.directory(), root / "config" / "android-input")
        self.assertEqual(self.state.marker(), root / "config" / "android-input" / "touch.json")
        self.assertEqual(self.state.stop_request(), root / "config" / "android-input" / "stop.request")
        self.state.claim()
        if HAS_FLOCK:  # elsewhere (Windows CI) the owner lock is injected and no file is made
            self.assertTrue((root / "config" / "android-input" / "owner.lock").is_file())
        self.assertTrue(self.state.record_touch("Click", {"target": [1, 2]}, "sending"))
        self.assertTrue((root / "logs" / "android-input.jsonl").is_file())
        self.assertEqual(device.ACCOUNTS_DIR, ("config", "android", "accounts"))
        self.assertEqual(account.ACCOUNTS_DIR, device.ACCOUNTS_DIR)  # android.account keeps its own copy
        self.assertEqual(account.record_path(root, "0123456789abcdef", "r.json"),
                         root / "config/android/accounts/0123456789abcdef/r.json")
        self.assertEqual(device.ANDROID_CONFIG_DIR, ("config", "android"))

    @unittest.skipUnless(HAS_FLOCK, "flock is macOS/POSIX only; Android hosts are macOS for now")
    def test_the_device_lock_is_one_fixed_host_path_whatever_the_environment(self):
        self.assertEqual(device.DEVICE_LOCK_PATH, Path("/tmp/maanikki-android.lock"))
        lock = self.data_root / "device.lock"
        with patch.object(device, "DEVICE_LOCK_PATH", lock), \
                patch.dict(os.environ, {"TMPDIR": str(self.data_root / "tmp"), "MAANIKKI_DATA_DIR": "/elsewhere"}):
            held = device.take_device_lock()
            try:
                with self.assertRaises(UnsupportedInput):
                    device.take_device_lock()  # another driver of the emulator is refused
            finally:
                held.close()
            device.take_device_lock().close()
        self.assertTrue(lock.exists())  # never removed

    def test_the_agent_never_takes_the_device_lock(self):
        # Its parent (the client's run slot, the runner) holds it for the whole run.
        with patch.object(device, "take_device_lock", side_effect=AssertionError("agent took the device lock")):
            self.state.claim()
            controller, _focus = AndroidSessionTests.device(self, FOCUS_GAME)
            from android.target import AndroidTarget
            self.assertTrue(AndroidTarget(INFO, controller).foreground())

    @unittest.skipIf(os.name == "nt", "the record lock's flock path; Windows uses msvcrt")
    def test_the_record_lock_is_exclusive_across_handles(self):
        path = self.data_root / "records" / "x.lock"
        order = []
        with device.exclusive_file_lock(path):
            self.assertEqual(path.read_bytes(), b"0")

            def other():
                with device.exclusive_file_lock(path):
                    order.append("other")
            thread = threading.Thread(target=other)
            thread.start()
            thread.join(0.2)
            order.append("first done")
        thread.join(2)
        self.assertEqual(order, ["first done", "other"])


class PathsTests(unittest.TestCase):
    def test_resources_look_in_resource_android_first(self):
        from android import paths
        base = Path(tempfile.mkdtemp())
        (base / "resource/image/a").mkdir(parents=True)
        (base / "resource_android/image/a").mkdir(parents=True)
        (base / "resource/image/a/x.png").write_bytes(b"pc")
        (base / "resource/image/a/y.png").write_bytes(b"pc")
        (base / "resource_android/image/a/x.png").write_bytes(b"phone")
        self.assertEqual(paths.resource_layers(base / "resource"), (base / "resource", base / "resource_android"))
        self.assertEqual(paths.resolve_resource_image("a/x.png", base / "resource").read_bytes(), b"phone")
        self.assertEqual(paths.resolve_resource_image("a/y.png", base / "resource").read_bytes(), b"pc")
        self.assertIsNone(paths.resolve_resource_image("../../etc/passwd", base / "resource"))
        self.assertEqual(paths.RESOURCE_ROOT, ROOT)

    def test_the_data_root_is_upstreams_data_dir(self):
        from android import paths
        with patch.dict(os.environ, {"MAANIKKI_DATA_DIR": "/data/mxu"}):
            self.assertEqual(paths.data_root(), Path("/data/mxu"))
            self.assertEqual(paths.chosen_data_root(), Path("/data/mxu"))
        env = {k: v for k, v in os.environ.items() if k not in ("MAANIKKI_DATA_DIR", "MAANIKKI_CONFIG_DIR")}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(paths.data_root(), ROOT)
            self.assertIsNone(paths.chosen_data_root())


if __name__ == "__main__":
    unittest.main()

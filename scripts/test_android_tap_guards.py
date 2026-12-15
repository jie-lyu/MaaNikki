"""The shared page-tap guards (agent/android/pages.py) that only a planted fault showed untested (lead 126's audit;
test_android_actions.py is at its size budget): python scripts/test_android_tap_guards.py
"""
from __future__ import annotations
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import actions, pages  # noqa: E402
from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()
from android_test_support.screens import Scripted, StopRt  # noqa: E402
from android_test_support.backend import INFO, FreshAndroidState  # noqa: E402

POINT = [640, 483]
NEAR = ("购买", [630, 478, 40, 20])  # a forbidden word within pages.FORBIDDEN_MARGIN of POINT


class LayerGuardTests(unittest.TestCase):
    def test_a_forbidden_word_only_on_the_confirming_frame_refuses_the_layer_tap(self):
        """tap_on_layer's default guard on the confirming frame: the deciding frame is clean and accepted, the
        confirming frame shows 购买 by the point; GuardRefusal with that frame and that word, nothing sent."""
        clean, near = Scripted(arrow=True), Scripted(arrow=True, forbidden=[NEAR])
        rt = StopRt([clean, near])
        with self.assertRaises(pages.GuardRefusal) as caught:
            pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT)
        self.assertIs(caught.exception.frame, near)
        self.assertEqual(caught.exception.row, "购买")
        self.assertEqual(rt.clicks, [])
        self.assertEqual(rt.served, [clean, near])  # refused on the confirming frame, not before

    def test_a_callers_guard_answering_only_on_the_confirming_frame_refuses(self):
        """The same check with the caller's ``guard`` (realm's commit, dig's choice, crown's rows pass one)."""
        frames = [Scripted(arrow=True), Scripted(arrow=True)]
        rt = StopRt(frames)
        with self.assertRaises(pages.GuardRefusal) as caught:
            pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT, guard=lambda s, r: "确认" if rt.served[-1] is frames[1] else None)
        self.assertIs(caught.exception.frame, frames[1])
        self.assertEqual(caught.exception.row, "确认")
        self.assertEqual(rt.clicks, [])

    def test_located_points_each_near_the_point_but_apart_from_each_other_send_nothing(self):
        """tap_on_layer's agreement of the two frames' located points (``locate``): each lies CONFIRM_TOLERANCE from
        ``point`` on either side, so each alone passes, but they lie twice that apart: LayerMismatch on the confirming
        frame, nothing sent; points that agree are tapped at the confirming frame's."""
        t = actions.CONFIRM_TOLERANCE
        for located, sent in (([[POINT[0] - t, POINT[1]], [POINT[0] + t, POINT[1]]], False),
                              ([[POINT[0] + t - 1, POINT[1]], [POINT[0] + t, POINT[1]]], True)):
            with self.subTest(located=located):
                answers = iter(located)
                frames = [Scripted(arrow=True), Scripted(arrow=True)]
                rt = StopRt(frames)

                def tap():
                    return pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT,
                                              locate=lambda s, r: next(answers))
                if sent:
                    self.assertTrue(tap())
                    self.assertEqual(rt.clicks, [("Click", located[1])])
                    continue
                with self.assertRaises(pages.LayerMismatch) as caught:
                    tap()
                self.assertIs(caught.exception.frame, frames[1])
                self.assertEqual(rt.clicks, [])

    def test_the_same_frames_without_the_word_are_tapped(self):
        """Control: the clean frames alone pass, so the refusals above come from the word."""
        rt = StopRt([Scripted(arrow=True)])
        self.assertTrue(pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT))
        self.assertEqual(rt.clicks, [("Click", POINT)])


class VoidedAfterItsFirstCheck(StopRt):
    """StopRt whose frames are each valid when first asked about and void afterwards (a focus change while the tap
    frames were judged): every earlier check of a frame passes, the one of both frames just before the Click fails."""

    def __init__(self, frames):
        super().__init__(frames)
        self.asked = []

    def _frame_still_valid(self, frame):
        first = not any(frame is seen for seen in self.asked)
        self.asked.append(frame)
        return first


class LastValidityTests(unittest.TestCase):
    """The validity check of both tap frames just before the Click (lead 126's audit: no test voided a frame
    between the confirming read and the send; the dispatch's own check under its lock is the next layer)."""

    def test_a_page_tap_whose_frames_were_voided_before_the_click_sends_nothing(self):
        rt = VoidedAfterItsFirstCheck([Scripted(arrow=True), Scripted(arrow=True)])
        with self.assertRaises(pages.PageMismatch):
            pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False)
        self.assertEqual(rt.clicks, [])
        self.assertGreaterEqual(len(rt.served), 2)  # the confirming frame was read and judged first

    def test_a_layer_tap_whose_frames_were_voided_before_the_click_sends_nothing(self):
        rt = VoidedAfterItsFirstCheck([Scripted(arrow=True), Scripted(arrow=True)])
        with self.assertRaises(pages.PageMismatch):
            pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT)
        self.assertEqual(rt.clicks, [])
        self.assertGreaterEqual(len(rt.served), 2)

    def test_each_frame_alone_voided_before_the_click_sends_nothing_on_that_pair(self):
        """Each operand of the last check on its own (review r1, 3): the deciding frame A or the confirming frame B
        voided after the checks it passed earlier (tap_on_page asks about B once after reading it, tap_on_layer
        never before the last check); the other stays valid. No Click goes out on the pair A, B; a later attempt
        decides afresh on later frames (the last frame repeats) and may tap there."""
        cases = (("page", lambda rt: pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False), (1, 1)),
                 ("layer", lambda rt: pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT), (1, 0)))
        for path, tap, allowed in cases:
            for voided in (0, 1):
                with self.subTest(path=path, voided=("deciding", "confirming")[voided]):
                    frames = [Scripted(arrow=True), Scripted(arrow=True), Scripted(arrow=True)]
                    rt, asked, sent_after = StopRt(frames), [], []

                    def valid(frame, target=frames[voided], limit=allowed[voided]):
                        asked.append(frame)
                        return frame is not target or sum(seen is frame for seen in asked) - 1 < limit

                    def action(name, target, source_frame, **_fields):
                        sent_after.append(len(rt.served))
                        return StopRt.action(rt, name, target, source_frame)
                    rt._frame_still_valid, rt.action = valid, action
                    try:
                        tap(rt)
                    except pages.PageMismatch:
                        pass
                    self.assertTrue(all(count > 2 for count in sent_after), sent_after)

    def test_valid_frames_are_tapped(self):
        """Control: the same frames, all valid, are tapped once each way."""
        rt = StopRt([Scripted(arrow=True)])
        self.assertTrue(pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False))
        self.assertTrue(pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT))
        self.assertEqual(len(rt.clicks), 2)

class ShutterBandTests(FreshAndroidState):
    """Risk 735's band and quiet window (pages.tap_on_page's ``band`` and ``quiet``, only the shutter's
    photo.PRESS_GAP_S with Shot.still_valid and photo.QUIET_AFTER_SHUTTER_S, host monotonic): the band is waited after
    every check of the confirming frame, then (only when it slept) still_valid is asked; the window opens right before
    the Click. The Click goes through the real
    AndroidRuntime.action and its _dispatch_touch deadline check (review round 1, finding 6), on served frames marked
    with their FrameClock; other callers wait for nothing and open nothing."""

    def rt(self, dispatched):
        """StopRt whose frames were each dispatched at ``dispatched`` and whose action is the real one (the fixture
        of test_android_core's tap_runtime: a device that confirms the lift), recording each call's time, deadline
        and the window then; ``accepted`` records when each accept ran."""
        import time
        from types import SimpleNamespace
        from unittest.mock import Mock
        from android.device import FrameClock
        from android.runtime import AndroidRuntime
        from android_test_support.backend import advancing_snapshots
        real = AndroidRuntime.__new__(AndroidRuntime)
        real.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, post_stop=Mock()),
                                       run_action_direct=Mock(return_value=SimpleNamespace(success=True)))
        real.navigation_halted, real._focus_generation = False, 0
        real.check_focus, real.ensure_frame, real.invalidate_frame = Mock(), Mock(return_value=True), Mock()
        real._evidence = SimpleNamespace(observe=Mock(), remember_frame=Mock())
        real._device_target = SimpleNamespace(foreground=Mock(return_value=True), exists=Mock(return_value=True),
                                              serial=INFO["adb_serial"],
                                              touch_snapshot=Mock(side_effect=advancing_snapshots()))
        rt, calls, served = StopRt([Scripted(arrow=True), Scripted(arrow=True)]), [], []  # two distinct captures
        serve = rt._fresh_device_frame

        def fresh():  # each capture its own clock: ``dispatched`` + 1 ms per capture served before it
            frame = serve()
            at = dispatched + len(served) / 1000
            self.state.mark(frame, 0, SimpleNamespace(state="none", boot_id=None, latest=900),
                            clock=FrameClock(at, at))
            served.append(frame)
            return frame

        def action(name, target, source_frame, **fields):
            calls.append((time.monotonic(), fields.get("_not_after"), self.state.quiet_left(), self.state.quiet_until,
                          self.state.pending_left()))
            rt.during_click()
            with patch("android.runtime.active_session", return_value=None):
                sent = real.action(name, target=target, source_frame=source_frame, **fields)
            if sent:
                rt.clicks.append((name, target))
            return sent
        rt._fresh_device_frame, rt.action, rt.calls, rt.real, rt.accepted = fresh, action, calls, real, []
        rt.during_click = lambda: None  # what a test runs inside the Click, before the real runtime's
        return rt

    def accept(self, rt):
        """accept recording which frame it judged and when."""
        import time
        return lambda frame, recognize: rt.accepted.append((frame, time.monotonic())) or True

    def still(self, answer=True):
        """A band's still_valid recording when it was asked."""
        import time
        asked = []
        return asked, lambda: asked.append(time.monotonic()) or answer

    def test_an_early_shutter_waits_for_the_gap_after_the_checks_then_asks_still_valid(self):
        import time
        from android import photo
        now = time.monotonic()
        self.state.last_dispatch = now  # a capture dispatched just now (the confirming frame's, here)
        rt, (asked, still) = self.rt(now), self.still()
        opened = lambda: asked.append(self.state.quiet_left()) or True  # noqa: E731
        self.assertTrue(pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False, accept=self.accept(rt),
                                          band=(photo.PRESS_GAP_S, lambda: still() and opened()), quiet=5))
        self.assertEqual(photo.PRESS_GAP_S, 0.8)
        self.assertEqual(len(rt.clicks), 1)
        rt.real.context.run_action_direct.assert_called_once()
        sent_at, not_after, *_window = rt.calls[0]
        self.assertGreaterEqual(sent_at - now, photo.PRESS_GAP_S)
        self.assertEqual(not_after, now + 0.001 + actions.CONFIRM_DEADLINE_S)  # the confirming capture's, unchanged
        self.assertEqual([frame for frame, _at in rt.accepted], rt.served[:2])  # deciding, then confirming capture ...
        self.assertLess(rt.accepted[1][1] - now, 0.5)  # ... before the band (review round 2: the checks keep their time)
        self.assertEqual(len(asked), 2)
        self.assertGreaterEqual(asked[0] - now, photo.PRESS_GAP_S)  # the clock checks again, after the band ...
        self.assertGreater(asked[1], 4)  # ... whose end already opened the window (the gap and it in one step)
        self.assertIsNot(rt.served[0], rt.served[1])  # two distinct captures, with their own clocks
        self.assertLess(self.state.clock_of(rt.served[0]).dispatched, self.state.clock_of(rt.served[1]).dispatched)

    def test_a_gap_already_past_sends_at_once_and_other_callers_wait_for_nothing(self):
        """A band that does not sleep asks nothing more; without a band (the default) nothing waits."""
        import time
        for band, last in ((0.8, time.monotonic() - 1.0), (None, time.monotonic())):
            with self.subTest(band=band):
                self.state.last_dispatch = last
                rt, (asked, still) = self.rt(time.monotonic()), self.still(False)
                started = time.monotonic()
                kwargs = {"band": (band, still)} if band else {}
                self.assertTrue(pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False, **kwargs))
                self.assertLess(rt.calls[0][0] - started, 0.3)
                self.assertEqual(asked, [])
                self.assertEqual((rt.calls[0][2], self.state.quiet_left()), (0.0, 0.0))  # no window by default

    def test_still_valid_failing_after_the_band_refuses_as_a_failed_accept(self):
        """The game-day reset margin reached while the band slept (photo.Shot.still_valid, realm.near_reset):
        FrameMismatch on the confirming frame as for a failed accept, no Click; the window the band's end opened
        stays (photo.press waits it out)."""
        import time
        from android import photo
        for written, near in ((None, True), ({"sent_at": "2000-01-01T12:00:00+08:00"}, False)):
            with self.subTest(near_reset=near):
                self.state.last_dispatch, self.state.quiet_until = time.monotonic(), 0.0
                rt, shot = self.rt(time.monotonic()), photo.Shot(written=written)
                with patch("android.realm.near_reset", return_value=near), \
                        self.assertRaises(pages.FrameMismatch) as caught:
                    pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False, band=(0.3, shot.still_valid),
                                      quiet=photo.QUIET_AFTER_SHUTTER_S)
                self.assertIn("状态不对", str(caught.exception))
                self.assertEqual((rt.calls, rt.clicks), ([], []))
                self.assertGreater(self.state.quiet_left(), photo.QUIET_AFTER_SHUTTER_S - 1)
                rt.real.context.run_action_direct.assert_not_called()

    def test_a_band_that_runs_past_the_deadline_is_refused_by_the_real_dispatch(self):
        """The confirming frames were dispatched 1.5 s ago and a capture 0.0 s ago: the band ends after the 1.8 s
        deadline, so each attempt is DecisionExpired at AndroidRuntime._dispatch_touch's last check (expiries.note,
        decided again, the same bounded attempts), and the stop says so; nothing reaches the framework."""
        import time
        now = time.monotonic()
        self.state.last_dispatch = now
        rt = self.rt(now - 1.5)
        with self.assertRaises(pages.PageMismatch) as caught:
            pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False, band=(0.8, lambda: True))
        self.assertEqual(rt.clicks, [])
        rt.real.context.run_action_direct.assert_not_called()
        self.assertFalse(self.state.halted)
        self.assertEqual(len(rt.calls), rt.TOUCH_KEY_ATTEMPTS)
        self.assertIn("来不及发出", str(caught.exception))
        self.assertIn("什么都没有发出去", str(caught.exception))

    def test_admission_is_closed_through_the_click_and_the_window_opens_when_it_returns(self):
        """``quiet``: no window during the checks; admission closed (close_pending) when the Click is handed to the
        runtime; the timed window opened only once the Click returned, also when the runtime refused it unsent (its
        frame check fails here), so the next attempt's captures wait it out (AndroidRuntime._capture's wait). "Once
        it returned" is the order of the calls, not two clock readings (Windows CI 12-15 read the same millisecond
        at the Click and at the window's opening)."""
        import time
        from android import photo
        for refused in (False, True):
            with self.subTest(refused=refused):
                self.state.quiet_until = self.state.pending_until = 0.0
                rt, events = self.rt(time.monotonic()), []
                rt.real.ensure_frame.return_value = not refused
                click, opened = rt.action, self.state.open_after_click

                def action(*args, **kwargs):
                    events.append("click")
                    try:
                        return click(*args, **kwargs)
                    finally:
                        events.append("returned")

                def open_after_click(quiet_s):
                    events.append(("open", quiet_s, self.state.pending_left() > 30))
                    opened(quiet_s)
                rt.action = action
                windows = []
                accept = lambda frame, recognize: windows.append(self.state.quiet_left()) or True  # noqa: E731
                with patch.object(self.state, "open_after_click", side_effect=open_after_click):
                    sent = pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False, accept=accept,
                                             quiet=photo.QUIET_AFTER_SHUTTER_S)
                returned = time.monotonic()
                self.assertEqual(sent, not refused)
                self.assertEqual(windows, [0.0, 0.0])  # both frames judged before anything closed
                self.assertGreater(rt.calls[0][4], 30)  # admission closed during the Click
                self.assertEqual(rt.real.context.run_action_direct.called, not refused)
                self.assertEqual(self.state.pending_left(), 0.0)  # reopened ...
                self.assertEqual(events, ["click", "returned", ("open", photo.QUIET_AFTER_SHUTTER_S, True)])  # after it
                self.assertGreaterEqual(self.state.quiet_until, rt.calls[0][0] + photo.QUIET_AFTER_SHUTTER_S)
                self.assertGreater(self.state.quiet_left(), photo.QUIET_AFTER_SHUTTER_S - 2)
                self.assertLess(returned - rt.calls[0][0], 2)
                with self.state.dispatching() as admitted:
                    self.assertFalse(admitted)  # no capture before it ends

    def test_a_click_slower_than_the_window_admits_no_capture_until_the_window_after_it(self):
        """Review round 3, finding 2: a Click that takes longer than the window (0.6 s against 0.3 s here, the 8 s
        against up to 30 s of lift reads on the device): a capture attempted from another thread during it, waiting
        as AndroidRuntime._capture does, is admitted only a whole window after the Click returned."""
        import threading
        import time
        rt, admitted_at = self.rt(time.monotonic()), []

        def capture():
            while True:
                self.state.wait_quiet(lambda: False, pending=True)
                with self.state.dispatching() as admitted:
                    if admitted:
                        admitted_at.append(time.monotonic())
                        return

        def slow_click():
            threading.Thread(target=capture, daemon=True).start()
            time.sleep(0.6)
        rt.during_click = slow_click
        self.assertTrue(pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False, quiet=0.3, delay=0))
        returned = time.monotonic()
        deadline = returned + 3
        while not admitted_at and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(admitted_at), 1)
        self.assertGreaterEqual(admitted_at[0], rt.calls[0][0] + 0.6 + 0.3)

    def test_a_message_posted_inside_the_click_does_not_wait_for_it(self):
        """hold_quiet and session.message_override's hold wait for the timed window only, never for the closed
        admission: a notification fired from inside the Click returns at once (no self-deadlock)."""
        import time
        from android import session
        rt, inside = self.rt(time.monotonic()), []
        self.state.PENDING_BOUND_S = 3  # a hold that waited for it would show as 3 s, not hang the suite

        def notify():
            started = time.monotonic()
            session.message_override({"Node.Action.Starting": "x"})
            self.state.hold_quiet()
            inside.append((self.state.pending_left(), time.monotonic() - started))
        rt.during_click = notify
        self.assertTrue(pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False, quiet=5, delay=0))
        self.assertGreater(inside[0][0], 2)  # admission was closed then ...
        self.assertLess(inside[0][1], 0.2)  # ... and the message did not wait for it


class DuplicateUncheckedTests(unittest.TestCase):
    """Risk 726 (lead 128, review claim 30): a frame whose 「重复登录提醒」 check could not run (the recognition
    returned None) reads as an ordinary unknown screen, which a layer's reader (exchange.detail_text,
    shop.detail_confirm, a reward layer) may accept. Every classified frame of a task stops instead: screen_now refuses
    it with that frame, so no reader before a tap ever sees it."""

    def test_screen_now_refuses_a_frame_whose_duplicate_login_check_could_not_run(self):
        frame = Scripted(arrow=True, errors={actions.DUPLICATE_LOGIN})
        with self.assertRaises(pages.GuardRefusal) as caught:
            pages.screen_now(StopRt([frame]))
        self.assertIsInstance(caught.exception, pages.DuplicateLogin)  # stopped as the dialog is, its own message
        self.assertIs(caught.exception.frame, frame)
        self.assertEqual(str(caught.exception), actions.DUPLICATE_UNCHECKED_STOP)
        screen, shown, _recognize = pages.screen_now(StopRt([Scripted(arrow=True)]))  # control: the check ran
        self.assertEqual(screen.kind, "page")

    def test_a_layer_tap_accepting_any_unknown_screen_sends_nothing_on_either_frame(self):
        """The deciding or only the confirming frame unchecked; the accept takes any screen (as the detail readers
        take an unknown one). Nothing sent; the clean pair is tapped."""
        for unchecked in (0, 1):
            with self.subTest(unchecked=("deciding", "confirming")[unchecked]):
                frames = [Scripted(), Scripted()]
                frames[unchecked] = Scripted(errors={actions.DUPLICATE_LOGIN})
                rt = StopRt(frames)
                with self.assertRaises(pages.GuardRefusal) as caught:
                    pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT)
                self.assertIs(caught.exception.frame, frames[unchecked])
                self.assertEqual(rt.clicks, [])
        rt = StopRt([Scripted()])
        self.assertTrue(pages.tap_on_layer(rt, "任何画面", lambda s, r: s.kind == "unknown", POINT))
        self.assertEqual(rt.clicks, [("Click", POINT)])

    def test_the_sign_in_look_stops_on_it_with_its_own_message(self):
        """signin.take's first look: the task stops with that frame and the unchecked message (review r1, 4: it was
        a refusal the first look let the task start past)."""
        from android import signin
        frame = Scripted(errors={actions.DUPLICATE_LOGIN})
        rt = StopRt([frame])
        self.assertFalse(signin.take(rt))
        self.assertEqual(rt.logs, [f"{actions.DUPLICATE_UNCHECKED_STOP}，本项未完成。"])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], frame)
        self.assertEqual(rt.clicks, [])

    def test_an_optional_step_stopped_by_it_is_final_with_no_way_back(self):
        """daily.optional_step (review r1, 3): a step that stopped before its tap on the 「重复登录提醒」 or on its check
        not run is not walked back from (no back arrow, no next step); any other such stop still is."""
        from unittest.mock import patch
        from android import claim_records, daily
        def refused(screen):
            try:
                pages.refuse_duplicate_login(screen, "f")
            except pages.GuardRefusal as error:
                return error
        unchecked = refused(actions.Screen("unknown", reason=actions.DUPLICATE_UNCHECKED_STOP))
        seen = refused(actions.Screen(actions.DUPLICATE_LOGIN_KIND))
        for error, final in ((unchecked, True), (seen, True), (pages.GuardRefusal("x", "f"), False)):
            with self.subTest(error=str(error)[:12]):
                def step(error=error):
                    raise claim_records.StepNotDone(error)
                rt = StopRt([Scripted()])
                with patch.object(daily, "step_back", return_value=True) as back:
                    if final:
                        with self.assertRaises(pages.GuardRefusal) as caught:
                            daily.optional_step(rt, daily.XINGHAI, "点赞", step, [])
                        self.assertIs(caught.exception, error)
                    else:
                        self.assertTrue(daily.optional_step(rt, daily.XINGHAI, "点赞", step, []))
                self.assertEqual(back.called, not final)


if __name__ == "__main__":
    unittest.main()

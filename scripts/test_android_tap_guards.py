"""The shared page-tap guards (agent/android/pages.py) that only a planted fault showed untested (lead 126's audit;
test_android_actions.py is at its size budget): python scripts/test_android_tap_guards.py
"""
from __future__ import annotations
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import actions, pages  # noqa: E402
from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()
from android_test_support.screens import Scripted, StopRt  # noqa: E402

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

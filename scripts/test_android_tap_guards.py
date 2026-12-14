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
        answers = iter([None, "确认"])
        frames = [Scripted(arrow=True), Scripted(arrow=True)]
        rt = StopRt(frames)
        with self.assertRaises(pages.GuardRefusal) as caught:
            pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT, guard=lambda s, r: next(answers))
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

    def test_valid_frames_are_tapped(self):
        """Control: the same frames, all valid, are tapped once each way."""
        rt = StopRt([Scripted(arrow=True)])
        self.assertTrue(pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False))
        self.assertTrue(pages.tap_on_layer(rt, "任何画面", lambda s, r: True, POINT))
        self.assertEqual(len(rt.clicks), 2)


if __name__ == "__main__":
    unittest.main()

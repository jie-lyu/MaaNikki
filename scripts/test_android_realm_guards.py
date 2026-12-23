"""Android 幻境 task (agent/android/realm.py): guards before 注入活跃能量 that only a planted fault showed untested
(lead 126's audit; test_android_realm.py is at its size budget): python scripts/test_android_realm_guards.py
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

from android_test_support.realm import Game, play, record_file, setUpModule, tearDownModule  # noqa: E402,F401

TO_DIALOG = ["calendar", "card", "bless", "hard", "quick"]
HOME = ["back", "back", "back"]


class SpendRecordGuardTests(unittest.TestCase):
    def test_a_spend_recorded_after_the_flow_looked_cancels_the_dialog_with_no_commit(self):
        """spend's own SpendRecord.spent_today (the second read, after run's opening read found nothing): a record of
        today written while the task walked to the dialog (another run) cancels the dialog; neither Max nor the
        commit is sent and the record is the other run's, unchanged."""
        first = Game()
        play(first, spend=True)  # one whole spend writes today's record
        written = record_file(first).read_text(encoding="utf-8")
        game = Game()

        def appears(what):
            if what == "quick":  # the last tap before the dialog: the opening read is long past
                path = record_file(game)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(written, encoding="utf-8")
        game.on_tap = appears
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)
        self.assertNotIn("commit", game.touches)
        self.assertIn("今天已经点过一次「注入活跃能量」（之后的画面没有确认过）", rt.logs[-1])
        self.assertEqual(record_file(game).read_text(encoding="utf-8"), written)


class OverflowCancelGuardTests(unittest.TestCase):
    PAGE_ENERGY = ("227/350+", [1119, 27, 113, 26])

    def run_overflow(self, box):
        game = Game(after="overflow", extra={"bless": [self.PAGE_ENERGY], "overflow": [("前往", box)]})
        outcome, rt = play(game, spend=True)
        return game, rt

    def test_a_danger_row_below_the_panel_but_within_the_margin_of_cancel_refuses_it(self):
        """overflow_guard's danger_near around 取消 (lead 126's audit: the existing case lies inside OVERFLOW_PANEL,
        where overflow_dialog refuses first). 前往 at y 541 (30 high): its centre y 556 is below the panel's 165 + 390,
        so overflow_dialog takes the dialog, and its top lies within pages.FORBIDDEN_MARGIN of 取消's bottom (461 + 41
        + 40 = 542): the guard refuses; nothing after the commit is sent and the run ends."""
        game, rt = self.run_overflow([466, 541, 60, 30])
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])
        game.post_stop.assert_called_once_with(game.tasker)

    def test_the_same_row_beyond_the_margin_lets_cancel_be_tapped(self):
        """Control: two pixels lower (top 543) the row is neither in the panel nor within the margin; 取消 is tapped,
        so the refusal above is the margin's."""
        game, rt = self.run_overflow([466, 543, 60, 30])
        self.assertIn("ov-cancel", game.touches)


if __name__ == "__main__":
    unittest.main()

"""朝夕心愿's 魔物试炼 step, agent/android/monster.py, on a scripted game: python scripts/test_android_monster.py

The rows are the OCR rows of the survey frames of 2026-12-11 16:26-16:32 (幻境挑战, 魔物试炼幻境 with 「攀越」 selected,
the 「试炼奖励」 dialog over it); the nodes answer through their own ROI and pattern in resource_android (the scripted
game of scripts/test_android_realm.py, with 魔物试炼幻境 in place of 祝福闪光幻境).
"""
from __future__ import annotations

import itertools
import os
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android_test_support import realm as tr  # noqa: E402  (the scripted realm game)
from android import actions, claim_records, monster, pages, realm, redeem, touch_point, wish_rules, wish_scan  # noqa: E402
from android.actions import Screen  # noqa: E402

setUpModule = tr.setUpModule
tearDownModule = tr.tearDownModule

MON_CARD = [122, 278, 126, 24]
ROW_BOX = [161, 508, 211, 20]
HEADING = ("挑战幻象贪婪囚鸟·攀越", [686, 141, 359, 33])
MON_ROWS = [("魔物试炼幻境", [93, 27, 159, 29]), ("挑战幻象巨石岩仔·抛掷", [161, 123, 212, 24]),
            ("挑战幻象巨石岩仔·坠落", [162, 202, 210, 19]), ("贪婪囚鸟", [89, 412, 93, 32]),
            ("产出：心愿原野焕新素材", [92, 438, 154, 18]), ("挑战幻象贪婪囚鸟·攀越", ROW_BOX),
            ("挑战幻象贪婪囚鸟·震荡", [162, 587, 210, 19]), ("收取奖励消耗：40", [805, 603, 195, 28]),
            ("快速挑战", tr.QUICK), ("挑战", [997, 643, 72, 41])]
TITLES = {"calendar": realm.CALENDAR, "hub": realm.HUB, "mon": monster.PAGE}
BACK_TO = {"mon": "hub", "hub": "calendar", "calendar": "hud"}


def dialog_rows(count, energy, cost=None):
    cost = 40 * count if cost is None else cost
    return [("魔物试炼幻境", [90, 24, 163, 33]), (f"{energy}/350+", [845, 90, 147, 33]), ("试炼奖励", [581, 163, 116, 35]),
            ("注入活跃能量换取试炼奖励", [484, 225, 302, 28]), ("换取次数", [592, 277, 100, 31]),
            (str(count), [632, 342, 13, 20]), (f"消耗{cost}活跃能量，领取奖励{count}次", [497, 424, 291, 24]),
            ("取消", tr.CANCEL), ("注入活跃能量", tr.COMMIT), ("贪婪囚鸟", [90, 415, 91, 29]),
            ("收取奖励消耗：40", [805, 603, 195, 28]), ("快速挑战", tr.QUICK)]


class Game(tr.Game):
    """HUD -> 奇想日历 -> 幻境挑战 -> 魔物试炼幻境 -> the dialog. ``selected``: 「攀越」 selected on the page (else its
    row only, or nothing with ``row=False``); ``cost``: the dialog's cost line; ``page_energy``: the page's energy
    after the challenge (default: the dialog's minus 40); ``title``: the page title read under the dialog."""

    def __init__(self, *, selected=True, row=True, cost=None, page_energy=None, title=monster.PAGE, **kwargs):
        kwargs.setdefault("energy", 189)
        kwargs.setdefault("dialog_energy", 189)
        super().__init__(**kwargs)
        self.selected, self.row, self.cost, self.title = selected, row, cost, title
        self.page_energy, self.done = page_energy, False

    def rows(self, where):
        if where == "mon":
            energy = (self.dialog_energy - 40 if self.page_energy is None else self.page_energy) if self.done \
                else self.dialog_energy
            base = MON_ROWS + [(f"{energy}/350+", [1120, 27, 112, 25])] + ([HEADING] if self.selected else [])
            if not self.row:
                base = [r for r in base if r[1] != ROW_BOX]
        elif where == "dialog":
            base = dialog_rows(self.count, self.dialog_energy, self.cost)
        elif where in ("calendar", "hub", "layer"):
            return super().rows(where)
        else:
            base = []
        return [r for r in base if r[0] not in self.drop.get(where, ())] + list(self.extra.get(where, ())) \
            + list(self.extra.get("all", ()))

    def snapshot(self, where):
        if where == "mon":
            return Screen("page", {"back": tr.BACK}, title=monster.PAGE), self.paint(where), \
                lambda node, override=None: self.recognize(where, node, override)
        return super().snapshot(where)

    def recognize(self, where, node, override, fixed=None, hard=None):
        if node == actions.PAGE_TITLE and not (override or {}).get("roi"):
            title = TITLES.get(where, self.title if where == "dialog" else None)
            return tr.result([tr.row(title, [92, 24, 164, 33])]) if title else tr.MISS
        if node in (actions.BACK_ARROW, actions.BACK_ARROW_LIT):
            return tr.result([tr.row("", tr.BACK)]) if where in TITLES or where == "dialog" else tr.MISS
        return super().recognize(where, node, override, fixed, hard)

    def action(self, name, target=None, source_frame=None, **fields):
        assert source_frame is self.last_frame
        assert name == "Click"
        target = list(target)
        self.sends.append(target)
        moves = {("calendar", tuple(tr.CARD)): ("card", "hub"), ("hub", tuple(MON_CARD)): ("monster", "mon"),
                 ("mon", tuple(ROW_BOX)): ("row", "mon"), ("mon", tuple(tr.QUICK)): ("quick", "dialog"),
                 ("dialog", tuple(touch_point(tr.CANCEL))): ("cancel", "mon"),
                 ("dialog", tuple(touch_point(tr.COMMIT))): ("commit", self.after),
                 ("layer", tuple(redeem.DISMISS_POINT)): ("close", "mon")}
        if target == tr.BACK and self.where in BACK_TO:
            what, where = "back", BACK_TO[self.where]
        elif (self.where, tuple(target)) in moves:
            what, where = moves[(self.where, tuple(target))]
        else:
            raise AssertionError(f"unexpected tap {target} on {self.where}")
        if what == "row":
            self.selected = True
        if what == "commit":
            self.done = True
        self.tap(what, where)
        return True


def play(game, binding=None, dev_day=None):
    rt = tr.runtime(game)
    binding = binding or tr.account.Binding(tr.KEY, tr.np.zeros((1, 1, 3), tr.np.uint8))
    outcome = error = None
    with ExitStack() as stack:
        for patcher in (patch.object(pages, "screen_now", side_effect=game.screen_now),
                        patch.object(pages, "tap_shortcut", side_effect=game.shortcut),
                        patch("android.device.android_user_stop", lambda **_kwargs: False),
                        patch("android.device.post_stop_unless_lift_queued", game.post_stop),
                        patch.object(realm, "halt_inputs", game.device.halt),
                        patch("time.monotonic", side_effect=itertools.count(0, .25).__next__),
                        patch.object(realm, "data_root", return_value=game.root),
                        patch.object(monster, "sent_inputs", side_effect=lambda: game.sent),
                        patch.object(realm, "now", side_effect=lambda: game.now),
                        patch.object(binding, "valid", return_value=True),
                        patch("android.claim_records.now_text", return_value=game.now.isoformat())):
            stack.enter_context(patcher)
        try:
            outcome = monster.challenge(rt, binding)
        except Exception as raised:  # noqa: BLE001 - the test looks at it
            error = raised
    return outcome, error, rt


def recorded(game):
    from android.account import record_path
    path = record_path(game.root, tr.KEY, monster.RECORD_NAME)
    return path.exists() and monster.KEY in path.read_text(encoding="utf-8")


TO_DIALOG = ["calendar", "card", "monster", "quick"]
HOME = ["back", "back", "back"]


class ChallengeTests(unittest.TestCase):
    def test_one_challenge_at_quantity_one_and_40_then_the_layer_and_the_way_home(self):
        game = Game(after="layer")
        outcome, error, rt = play(game)
        self.assertIsNone(error)
        self.assertTrue(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["commit", "close"] + HOME)
        self.assertTrue(recorded(game))
        self.assertIn("活跃能量 189 → 149", rt.logs[-1])
        game.post_stop.assert_not_called()

    def test_a_second_run_the_same_day_is_refused_by_the_record_with_nothing_sent(self):
        game = Game(after="layer")
        play(game)
        again = Game(after="layer")
        again.root = game.root
        outcome, error, rt = play(again)
        self.assertIsNone(error)
        self.assertTrue(outcome)
        self.assertEqual(again.touches, [])
        self.assertIn("今天已经挑战过一次", rt.logs[-1])

    def test_a_record_of_an_earlier_game_day_is_cleared(self):
        game = Game(after="layer")
        game.now = datetime.fromisoformat(tr.NOON) - timedelta(days=1)
        play(game)
        again = Game(after="layer")
        again.root = game.root
        outcome, error, _rt = play(again)
        self.assertIsNone(error)
        self.assertEqual(again.touches, TO_DIALOG + ["commit", "close"] + HOME)

    def test_the_row_is_selected_when_the_heading_is_not_read(self):
        game = Game(after="layer", selected=False)
        outcome, error, _rt = play(game)
        self.assertIsNone(error)
        self.assertEqual(game.touches, ["calendar", "card", "monster", "row", "quick", "commit", "close"] + HOME)

    def test_the_level_neither_selected_nor_on_the_list_is_not_done_with_nothing_sent(self):
        game = Game(selected=False, row=False)
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, claim_records.StepNotDone)
        self.assertIn("没有选中", str(error))
        self.assertEqual(game.touches, ["calendar", "card", "monster"])
        self.assertFalse(recorded(game))

    def test_low_energy_on_the_calendar_is_not_done_without_opening_the_realm(self):
        game = Game(energy=39)
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, claim_records.StepNotDone)
        self.assertEqual(game.touches, ["calendar"])

    def test_a_dialog_other_than_quantity_one_and_40_is_cancelled_and_not_done(self):
        for changes in ({"count": 2}, {"cost": 20, "count": 1}, {"dialog_energy": 39}):
            with self.subTest(**changes):
                game = Game(**changes)
                _outcome, error, _rt = play(game)
                self.assertIsInstance(error, claim_records.StepNotDone)
                self.assertEqual(game.touches, TO_DIALOG + ["cancel"])
                self.assertFalse(recorded(game))

    def test_the_dialog_over_another_page_is_never_this_steps(self):
        game = Game(title=realm.BLESS)
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, claim_records.StepNotDone)
        self.assertNotIn("commit", game.touches)

    def test_near_the_daily_reset_it_cancels(self):
        game = Game()
        game.now = datetime.fromisoformat("2026-12-06T19:55:00+00:00")  # 03:55 at UTC+8
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, claim_records.StepNotDone)
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"])

    def test_a_confirming_frame_with_another_quantity_sends_no_commit_and_takes_the_record_back(self):
        game = Game(after="layer")
        changed = game.frozen("dialog", count=2)
        game.screens = {4: ["dialog", "dialog", "dialog", "dialog", changed]}
        _outcome, error, _rt = play(game)
        self.assertNotIn("commit", game.touches)
        self.assertFalse(recorded(game))
        self.assertIsInstance(error, claim_records.StepNotDone)

    def test_a_danger_row_beside_the_commit_refuses_it_and_takes_the_record_back(self):
        game = Game(extra={"dialog": [("购买", [700, 530, 60, 30])]})
        _outcome, error, _rt = play(game)
        self.assertNotIn("commit", game.touches)
        self.assertFalse(recorded(game))

    def test_the_energy_after_not_lower_by_exactly_40_stops_and_keeps_the_record(self):
        game = Game(after="layer", page_energy=150)
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, realm.Stop)
        self.assertIn("不是 189 减去 40", str(error))
        self.assertTrue(recorded(game))
        game.post_stop.assert_called_once()

    def test_an_unknown_screen_after_the_commit_stops_and_ends_the_run(self):
        game = Game(after="elsewhere")
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, realm.Stop)
        self.assertEqual(game.touches, TO_DIALOG + ["commit"])
        self.assertTrue(recorded(game))
        game.post_stop.assert_called_once()

    def test_the_quick_challenge_needs_the_level_heading_on_its_tap_frames(self):
        game = Game()
        bare = game.frozen("mon", selected=False)
        game.screens = {3: ["mon", "mon", "mon", bare, bare, bare, bare]}  # the wait, the settled read, then the tap frames
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, claim_records.StepNotDone)
        self.assertEqual(game.touches, ["calendar", "card", "monster"])

    def test_a_danger_row_beside_the_quick_challenge_is_a_guard_refusal_before_anything_is_spent(self):
        game = Game(extra={"mon": [("扫荡", [700, 600, 60, 30])]})  # REALM_DANGER, not a shared forbidden word
        _outcome, error, _rt = play(game)
        self.assertIsInstance(error, claim_records.StepNotDone)
        self.assertIsInstance(error.error, pages.GuardRefusal)
        self.assertEqual(game.touches, ["calendar", "card", "monster"])


Z = "zhaoxi"
MONSTER = "挑战1次魔物试炼幻境（0/1）"
DONE = "挑战1次魔物试炼幻境（1/1）"
ENERGY = "消耗活跃能量（0/300）"


def entries(*texts):
    return [wish_scan.Entry(200, wish_rules.classify(Z, text, 0)) for text in texts]


class WantedTests(unittest.TestCase):
    def test_only_an_unfinished_wish_read_acts(self):
        act, line = wish_scan.wanted(wish_scan.Reading(Z, 100, entries(ENERGY, MONSTER)), "M")
        self.assertTrue(act)
        self.assertIn("今天有需要魔物试炼的心愿（「魔物试炼」）", line)
        self.assertFalse(wish_scan.wanted(wish_scan.Reading(Z, 100, entries(ENERGY, DONE)), "M")[0])
        self.assertFalse(wish_scan.wanted(wish_scan.Reading(Z, 100, entries(ENERGY)), "M")[0])

    def test_an_unread_wish_is_no_reason_to_spend(self):
        reading = wish_scan.Reading(Z, 100, entries(ENERGY), unread=["100 分的标签（要点的时候没读到）"])
        act, line = wish_scan.wanted(reading, "M")
        self.assertFalse(act)
        self.assertIn("只在读到需要它的心愿时做", line)
        self.assertTrue(wish_scan.wanted(reading, "C")[0])  # the photo still acts as before

    def test_the_dev_override_holds_only_on_its_day(self):
        with patch.object(realm, "now", return_value=datetime.fromisoformat(tr.NOON)):
            from account_state import game_day
            today = str(game_day(datetime.fromisoformat(tr.NOON)))
            with patch.dict(os.environ, {monster.DEV_ENV: today}):
                self.assertTrue(monster.dev_forced())
            with patch.dict(os.environ, {monster.DEV_ENV: "2026-12-01"}):
                self.assertFalse(monster.dev_forced())
            with patch.dict(os.environ, {monster.DEV_ENV: ""}):
                self.assertFalse(monster.dev_forced())


if __name__ == "__main__":
    unittest.main()

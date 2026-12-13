"""Android 美鸭梨挖掘 flow (agent/android/dig.py) offline: the harvest choice and 再次挖掘 (the spending tap, its record and its
checks) and the p7-dig review rounds.
python/python.exe -B scripts/test_android_dig_choice.py

Split by test class from test_android_dig.py (refactor lead 124); the frame positions, the scripted games and
the play helpers these files share are in android_test_support/dig_game.py.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import account, actions, dig, pages  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.dig_game import (AGAIN_BOX, BACK, CAPTION, CHOICE, CLOSE, CONFIRM_BOX, DUCK,  # noqa: E402
                                           FINISHED, HARVEST_TAP, HUD, INTO, KEY, MISS, RUNNING, TIMERS,
                                           TITLE_BOX, UNKNOWN, WAY, ChoiceGame, Game, pending_file, play,
                                           play_fitted, result, row, stops)


class ChoiceTests(unittest.TestCase):
    def test_fitted_on_device_slot_1_and_unfitted_it_still_stops_right_after_the_harvest_tap(self):
        self.assertTrue(dig.CHOICE_FITTED)
        game = ChoiceGame()
        with patch.object(dig, "CHOICE_FITTED", False):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])

    def test_the_device_path_confirms_and_reads_the_empty_queue_without_a_layer(self):
        # device slot 1: 确认收获 led straight back to the dig page, the queue (0/4)
        game = ChoiceGame(layer=False)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])
        self.assertIn("美鸭梨挖掘：收获了挖掘（点了「一键收获」和「确认收获」）。挖掘队列现在是空的。", rt.logs)
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_the_default_confirms_closes_the_layer_reads_the_empty_queue_and_clears_the_record(self):
        game = ChoiceGame()
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm", "dismiss"] + WAY[2:])
        self.assertIn("美鸭梨挖掘：收获了挖掘（点了「一键收获」和「确认收获」）。挖掘队列现在是空的。", rt.logs)
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})
        self.assertEqual(stops(rt), [])

    def test_without_a_layer_the_dig_page_after_the_confirm_is_read_too(self):
        game = ChoiceGame(layer=False)
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])

    def test_the_switch_on_taps_again_once_recorded_first_and_reads_the_queue_digging(self):
        game = ChoiceGame()
        outcome, rt = play_fitted(game, repeat=True)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "again"] + WAY[2:])
        self.assertEqual(dict(game.recorded)["again"], [dig.AGAIN_KEY, dig.HARVEST_KEY])  # written before the tap
        self.assertTrue(any("收获并再次挖掘了" in line and "19:10:52" in line for line in rt.logs), rt.logs)
        game.end_run.assert_not_called()
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_an_again_that_leaves_the_queue_empty_keeps_its_record_and_fails(self):
        game = ChoiceGame(again_lands=False)
        outcome, rt = play_fitted(game, repeat=True)
        self.assertFalse(outcome)
        self.assertEqual(list(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]), [dig.AGAIN_KEY])

    def test_an_again_followed_by_a_digging_queue_that_is_not_the_harvested_one_keeps_its_record(self):
        # Codex p8-spend-r1, finding 2: one job started by hand (1 of 4) is not this dispatch's queue (4 of 4).
        for name, queue in (("another count", ("(1/4)", TIMERS[:1], (1,))),
                            ("other slots", ("(4/4)", TIMERS, (1, 2, 3)))):
            with self.subTest(name):
                game = ChoiceGame(again_lands=queue)
                outcome, rt = play_fitted(game, repeat=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest", "again"])  # stops on the dig page
                self.assertIn(dig.AGAIN_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
                self.assertTrue(any("对不上" in line for line in rt.logs), rt.logs)
                game.end_run.assert_called_once()  # Codex p8-spend-r2, 4: no later task starts from the dig page

    def test_round_3_the_mismatch_report_failing_still_ends_the_run(self):
        # Codex p8-spend-r3, 3: the stop is in a finally after the report.
        game = ChoiceGame(again_lands=("(1/4)", TIMERS[:1], (1,)))
        with patch.object(dig, "fail", side_effect=RuntimeError("delivery")):
            with self.assertRaises(RuntimeError):
                play_fitted(game, repeat=True)
        self.assertEqual(game.touches, INTO + ["harvest", "again"])
        game.end_run.assert_called_once()

    def test_round_3_after_again_other_busy_slots_on_the_way_back_contradict_the_settled_queue(self):
        # Codex p8-spend-r3, 2: after 再次挖掘 the busy slots are part of the result; elsewhere they are not.
        game = Game(**RUNNING)
        settled = dig.read_view(*game.snapshot("dig", count="(1/4)", timers=TIMERS[:1], busy_slots=(1,)))
        self.assertEqual((settled.kind, settled.busy_slots), (dig.RUNNING, (1,)))
        _screen, frame, recognize = game.snapshot("dig", count="(1/4)", timers=TIMERS[1:2], busy_slots=(2,))
        self.assertIsNone(dig.contradiction(settled, frame, recognize))
        self.assertIsNone(dig.contradiction(settled, frame, recognize, slots=False, exact=True))
        self.assertIsNotNone(dig.contradiction(settled, frame, recognize, exact=True))
        _s, same, same_recognize = game.snapshot("dig", count="(1/4)", timers=TIMERS[:1], busy_slots=(1,))
        self.assertIsNone(dig.contradiction(settled, same, same_recognize, exact=True))
        with patch.object(dig, "save_queue", return_value=True):
            later = dig.Later(None, settled, exact=True)
            later(frame, recognize)
        self.assertIs(later.frame, frame)

    def test_risk_382_after_again_a_frame_with_other_slots_between_the_reads_is_not_waited_through(self):
        # Codex p8-spend-r4, 2: the countdowns unread and other busy slots between the two reads of the digging queue
        game = ChoiceGame()
        good = game.snapshot("dig", count="(4/4)", timers=TIMERS, busy_slots=(1, 2, 4), button=None)
        between = game.snapshot("dig", count="(4/4)", timers=(), busy_slots=(1, 2, 3), button=None)
        game.screens = {4: [good, between]}  # after 再次挖掘 (touch 4): the first read, then the frame between
        outcome, rt = play_fitted(game, repeat=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "again"])
        self.assertIn(dig.AGAIN_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
        game.end_run.assert_called()

    def test_risk_381_after_again_a_way_back_that_fails_or_raises_ends_the_run(self):
        # Codex p8-spend-r4, 1: the queue read digging, then the way back to the HUD does not get there
        real = dig.to_hud
        for name, outcome_of in (("fails", lambda: False), ("stops", lambda: (_ for _ in ()).throw(dig.Stop("x", []))),
                                 ("raises", lambda: (_ for _ in ()).throw(RuntimeError("delivery")))):
            with self.subTest(name):
                calls = []

                def to_hud(rt, what, **kwargs):
                    calls.append(what)
                    return real(rt, what, **kwargs) if len(calls) == 1 else outcome_of()
                game = ChoiceGame()
                with patch.object(dig, "to_hud", side_effect=to_hud):
                    if name == "raises":
                        with self.assertRaises(RuntimeError):
                            play_fitted(game, repeat=True)
                    else:
                        outcome, _rt = play_fitted(game, repeat=True)
                        self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest", "again"])
                game.end_run.assert_called_once()
        game = ChoiceGame()  # the confirm path's failing way back does not end the run
        calls = []
        with patch.object(dig, "to_hud", side_effect=lambda rt, what, **kw: calls.append(what) or (
                real(rt, what, **kw) if len(calls) == 1 else False)):
            outcome, _rt = play_fitted(game)
        self.assertFalse(outcome)
        game.end_run.assert_not_called()

    def test_again_needs_its_choice_recognised_positively(self):
        # Codex p8-spend-r1, finding 1: each veto alone keeps 再次挖掘 from being tapped (the record taken back).
        class Odd(ChoiceGame):
            nodes = {}

            def recognize(self, where, state, node):
                if where == "choice" and node in self.nodes:
                    return self.nodes[node]
                return super().recognize(where, state, node)
        cases = {
            "another unknown screen": {"choice_screen": Screen("unknown", reason=actions.CONFIRM_LIKE)},
            "an offer word away from the buttons": {"choice_words": [("使用花露", [1000, 300, 120, 30])]},
            "a danger row away from the buttons": {"choice_words": [("前往", [1000, 300, 60, 30])]},
            "a close mark": {"nodes": {actions.MODAL_CLOSE: result([row("", [1000, 120, 40, 40])])}},
            "the close-mark check not run": {"nodes": {actions.MODAL_CLOSE: None}},
            "the duplicate-login check not run": {"nodes": {actions.DUPLICATE_LOGIN: None}},
            "the duck matched (with the arrow: the same reason)": {"nodes": {actions.HUD_DUCK: result([row("", DUCK)])}},
            "the back arrow matched": {"nodes": {actions.BACK_ARROW: result([row("", BACK)])}},
            # Codex p8-spend-r3, 1: a shared forbidden word the whole-frame rows read and the FORBIDDEN read missed
            "a forbidden word only the rows read": {"choice_words": [("删除", [1000, 300, 60, 30])],
                                                   "nodes": {pages.FORBIDDEN: result([])}},
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                nodes = kwargs.pop("nodes", {})
                game = Odd(**kwargs)
                game.nodes = nodes
                outcome, _rt = play_fitted(game, repeat=True)
                self.assertFalse(outcome)
                self.assertNotIn("again", game.touches)
                pending = json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]
                self.assertNotIn(dig.AGAIN_KEY, pending)

    def test_with_again_to_follow_the_harvest_tap_frames_must_read_the_inspected_queue(self):
        # Codex p8-spend-r2, 5: the count of total on both tap frames (the slots: tap_on_layer's verify).
        game = ChoiceGame()
        screen, _frame, recognize = game.snapshot("dig")
        binding = SimpleNamespace(valid=lambda rt: True)
        self.assertTrue(dig.harvest_ready(None, binding)(screen, recognize))
        self.assertTrue(dig.harvest_ready(None, binding, (4, 4, (1, 2, 4)))(screen, recognize))
        self.assertFalse(dig.harvest_ready(None, binding, (1, 4, (1,)))(screen, recognize))

    def test_a_later_run_clears_an_again_record_only_on_an_empty_queue(self):
        for name, state, kept in (("digging", RUNNING, True), ("empty", {}, False)):
            with self.subTest(name):
                game = Game(**state)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                            "pending": {dig.AGAIN_KEY: {"sent_at": "x"}}}), encoding="utf-8")
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                pending = json.loads(path.read_text(encoding="utf-8"))["pending"]
                self.assertEqual(dig.AGAIN_KEY in pending, kept)

    def test_a_choice_that_does_not_read_whole_is_never_tapped(self):
        title = ("挖掘产出", TITLE_BOX)
        cases = {
            "only 确认收获": [title, ("确认收获", CONFIRM_BOX)],
            "only 再次挖掘": [title, ("再次挖掘", AGAIN_BOX)],
            "确认收获 twice": [*CHOICE, ("确认收获", [437, 600, 132, 40])],
            "a merged row": [*CHOICE, ("确认收获再次挖掘", [437, 620, 400, 36])],
            "no title": [("确认收获", CONFIRM_BOX), ("再次挖掘", AGAIN_BOX)],
            "the title twice": [*CHOICE, ("挖掘产出", [568, 300, 138, 40])],
            "the title elsewhere": [("挖掘产出", [568, 230, 138, 40]), ("确认收获", CONFIRM_BOX), ("再次挖掘", AGAIN_BOX)],
            "the title with more text": [("挖掘产出预览", TITLE_BOX), ("确认收获", CONFIRM_BOX), ("再次挖掘", AGAIN_BOX)],
            "a 取消 row": [*CHOICE, ("取消", [300, 450, 100, 36])],
            "a 确定 row": [*CHOICE, ("确定", [800, 450, 100, 36])],
            "another 确认 row": [*CHOICE, ("确认", [600, 450, 100, 36])],
            "确认收获 out of place": [title, ("确认收获", [437, 520, 132, 40]), ("再次挖掘", AGAIN_BOX)],
            "再次挖掘 out of place": [title, ("确认收获", CONFIRM_BOX), ("再次挖掘", [740, 559, 132, 38])],
            "确认收获 narrower": [title, ("确认收获", [437, 557, 100, 40]), ("再次挖掘", AGAIN_BOX)],
            # the same button read twice at its place (two overlapping boxes): read once only
            "确认收获 twice at its place": [*CHOICE, ("确认收获", [440, 560, 128, 38])],
            # each within its place, yet the centres 41 px apart vertically: not one row
            "not on one row": [title, ("确认收获", [437, 537, 132, 40]), ("再次挖掘", [708, 579, 132, 38])],
        }
        for what, rows in cases.items():
            for repeat in (False, True):
                with self.subTest(what, repeat=repeat):
                    game = ChoiceGame(choice_rows=rows)
                    outcome, rt = play_fitted(game, repeat=repeat)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO + ["harvest"])
                    self.assertEqual(len(stops(rt)), 1)
                    if pending_file(game).exists():  # the again record never written
                        self.assertNotIn(dig.AGAIN_KEY,
                                         json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_the_choice_is_read_only_on_an_unknown_frame_or_over_the_dig_page(self):
        for name, screen, tapped in (
                ("over the dig page", Screen("page", {"back": BACK}, title="美鸭梨挖掘"), True),
                ("a modal", Screen("modal", {"close": CLOSE}, title="兑换奖励"), False),
                ("another page", Screen("page", {"back": BACK}, title="美鸭梨挖掘商城"), False),
                ("the HUD", HUD, False),
                ("the quit dialog", Screen("quit_dialog", {"cancel": [440, 400, 120, 40]}), False)):
            with self.subTest(name):
                game = ChoiceGame(layer=False, choice_screen=screen)
                outcome, rt = play_fitted(game)
                if tapped:
                    self.assertTrue(outcome, rt.logs)
                    self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])
                else:
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO + ["harvest"])

    def test_a_forbidden_word_anywhere_on_the_choice_refuses_it(self):
        game = ChoiceGame(forbidden=True)
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])

    def test_an_unrecognised_queue_after_the_harvest_stops_on_the_dig_page(self):
        # plan risk 302: after the harvest only an empty or a digging queue goes back; nothing more is tapped
        game = ChoiceGame(layer=False)
        original = game.action

        def confirm_then_odd(name, target=None, source_frame=None, **fields):
            sent = original(name, target=target, source_frame=source_frame, **fields)
            if game.touches[-1] == "confirm":
                game.count, game.busy_slots = "(2/4)", ()  # a counter and slots that disagree
            return sent
        game.action = confirm_then_odd
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])  # no back arrow
        self.assertTrue(any("收获之后认不出挖掘队列的状态" in line for line in rt.logs), rt.logs)
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
        self.assertTrue(any(call.args[0] == "android_dig_queue" for call in rt.diagnostic.call_args_list))

    def test_a_cost_or_danger_word_by_the_button_refuses_it(self):
        for words, repeat in (([("消耗", [700, 545, 60, 24])], True), ([("消耗", [460, 545, 60, 24])], False),
                              ([("小时", [830, 505, 30, 20])], True)):
            with self.subTest(words=words, repeat=repeat):
                game = ChoiceGame(choice_words=words)
                outcome, rt = play_fitted(game, repeat=repeat)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                pending = json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]
                self.assertNotIn(dig.AGAIN_KEY, pending)  # taken back: nothing went down

    def test_an_again_recorded_and_not_seen_to_land_is_never_sent_again(self):
        game = ChoiceGame()
        pending = dig.PendingHarvest(game.root, account.Binding(KEY, None))
        pending.mark(dig.AGAIN_KEY)
        outcome, rt = play_fitted(game, repeat=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])

    def test_an_unexpected_screen_after_the_harvest_stops_there(self):
        for shown in ("popup", "layer", "quit"):
            with self.subTest(shown):
                game = ChoiceGame()
                game.screens = {3: [game.snapshot(shown)]}
                outcome, rt = play_fitted(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(len(stops(rt)), 1)


class ReviewRound1Tests(unittest.TestCase):
    """Codex p7-dig round 1."""

    def record(self, game):
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                           "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
        path.write_text(text, encoding="utf-8")
        return path, text

    def test_the_caption_between_two_digging_reads_stops_and_keeps_the_record(self):
        game = Game(**RUNNING)
        path, text = self.record(game)
        between = game.snapshot("dig", count=None, button=CAPTION)
        game.screens = {2: [game.snapshot("dig"), between, game.snapshot("dig")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertIs(stops(rt)[0].kwargs["image"], between[1])
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_the_counter_and_the_countdowns_must_agree(self):
        game = Game(**{**RUNNING, "count": "(1/4)"})  # four countdowns for one dig
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertIn("认不出挖掘队列的状态", rt.logs[0])
        game = Game(**RUNNING)  # the counter changes between the two reads
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", count="(3/4)", timers=TIMERS[:3])]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertIn("认不出挖掘队列的状态", rt.logs[0])
        for name, changes in (("a countdown out of place", {"timers": [("19:10:52", [1159, 251, 76, 21])]}),
                              ("another counter", {"count": "(3/4)", "timers": TIMERS[:3]})):
            with self.subTest(name):  # on the way back: overturns, and the record stays
                game = Game(**RUNNING)
                path, text = self.record(game)
                game.screens = {2: [game.snapshot("dig"), game.snapshot("dig"), game.snapshot("dig", **changes)]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_a_harvest_choice_on_screen_is_never_tapped_through(self):
        for name, words in (("both", ("确认收获", "再次挖掘")), ("one", ("确认收获",)), ("the other", ("再次挖掘",))):
            with self.subTest(name):  # what a run stopped after the tap may leave over the dig page
                game = Game(start="dig", harvest=words)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, [])
                self.assertEqual(len(stops(rt)), 1)

    def test_a_stop_requested_while_the_record_is_cleared_reports_nothing(self):
        game = Game(**RUNNING)
        self.record(game)
        original = dig.PendingHarvest.clear

        def clear(pending, key):
            original(pending, key)
            game.requested = True
        with patch.object(dig.PendingHarvest, "clear", clear):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(rt.logs, [])

    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_a_sent_harvest_is_reported_even_when_no_frame_follows(self):
        game = Game(**FINISHED)
        game.screens = {3: [(None, None, None)]}  # the first capture after the tap fails, no stop
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(rt.logs), 1)
        self.assertIn("已点了一次「一键收获」", rt.logs[0])
        self.assertIn("之后的画面没能保存", rt.logs[0])

    def test_the_harvest_tap_carries_the_confirming_frame_and_a_finite_deadline(self):
        import math
        game = Game(**FINISHED)
        play(game)
        target, latest, deadline = game.sends[-1]
        self.assertEqual(target, HARVEST_TAP)
        self.assertTrue(latest)
        self.assertTrue(isinstance(deadline, float) and math.isfinite(deadline))


class ReviewRound2Tests(unittest.TestCase):
    """Codex p7-dig round 2."""

    def test_an_unsettled_frame_between_the_reads_that_contradicts_the_first_stops(self):
        cases = (("caption read only in its own roi", RUNNING, {"count": None, "button": CAPTION, "caption_full": False}),
                 ("a countdown between empty reads", {}, {"count": None, "timers": TIMERS[:1]}),
                 ("a countdown out of place", RUNNING, {"count": None, "timers": [("19:10:52", [1159, 251, 76, 21])]}))
        for name, start, between in cases:
            with self.subTest(name):
                game = Game(**start)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                   "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
                path.write_text(text, encoding="utf-8")
                odd = game.snapshot("dig", **between)
                game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])
                self.assertEqual(path.read_text(encoding="utf-8"), text)
        # Nothing contradicting on an unsettled frame (the counter not read yet): waited through as before.
        game = Game(**RUNNING)
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", count=None), game.snapshot("dig")]}
        self.assertTrue(play(game)[0])

    def test_a_harvest_choice_on_any_frame_of_the_way_stops_there(self):
        # on the start look only (the tap frames would not show it), on the duck tap frames (after the start look and
        # tap_duck's own look), while waiting
        for name, start, at, index in (("start look", "dig", 0, 0), ("duck deciding frame", "hud", 0, 2),
                                       ("duck confirming frame", "hud", 0, 3), ("menu wait", "hud", 1, 0)):
            with self.subTest(name):
                game = Game(start=start)
                where = "menu" if name == "menu wait" else start
                odd = game.snapshot(where, choice=True)
                game.screens = {at: [game.snapshot(where) for _ in range(index)] + [odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck"] if at == 1 else [])
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])


def bare(shown):
    """``shown`` (a dig-page snapshot) as a frame on which nothing is recognised (no title, no back arrow) while its
    queue evidence still reads."""
    _screen, frame, recognize = shown
    return UNKNOWN, frame, lambda node, override=None: MISS if node == actions.BACK_ARROW else recognize(node)


class ReviewRound3Tests(unittest.TestCase):
    """Codex p7-dig round 3."""

    def record(self, game):
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                           "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
        path.write_text(text, encoding="utf-8")
        return path, text

    def test_two_different_counters_are_no_counter_and_contradict(self):
        for order in (["(4/4)", "(0/4)"], ["(0/4)", "(4/4)"]):
            with self.subTest(order=order):
                game = Game(**FINISHED)  # a clean first read, then tap frames with both counters: no harvest
                odd = game.snapshot("dig", counts=order)
                game.screens = {2: [game.snapshot("dig"), odd, odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])
                game = Game()  # an empty first read, then such a frame between the reads: stops, the record stays
                path, text = self.record(game)
                odd = game.snapshot("dig", counts=order)
                game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_queue_evidence_on_a_frame_with_nothing_recognised_is_not_waited_past(self):
        cases = (("caption in its roi", RUNNING, {"count": None, "button": CAPTION, "caption_full": False}),
                 ("a countdown on empty", {}, {"count": None, "timers": TIMERS[:1]}),
                 ("a countdown out of place", RUNNING, {"count": None, "timers": [("19:10:52", [1159, 251, 76, 21])]}),
                 ("another counter", RUNNING, {"count": "(2/4)", "timers": TIMERS[:2]}))
        for name, start, changes in cases:
            for where in ("between the reads", "after the back arrow"):
                with self.subTest(name=name, where=where):
                    game = Game(**start)
                    path, text = self.record(game)
                    odd = bare(game.snapshot("dig", **changes))
                    if where == "between the reads":
                        game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]}
                    else:
                        game.screens = {3: [odd]}  # right after the dig page's back arrow
                    outcome, rt = play(game)
                    self.assertFalse(outcome)
                    images = [c.kwargs["image"] for c in rt.diagnostic.call_args_list]
                    self.assertTrue(any(image is odd[1] for image in images))
                    self.assertEqual(path.read_text(encoding="utf-8"), text)
        # A bare frame without queue evidence is a transition as before, also for an empty result (no slot check).
        game = Game(**RUNNING)
        game.screens = {3: [bare(game.snapshot("dig", count=None, timers=()))]}
        self.assertTrue(play(game)[0])

    def test_the_duck_first_look_is_checked_too(self):
        for name, changes in (("harvest choice", {"choice": True}), ("reward layer", {"layer": True})):
            with self.subTest(name):
                game = Game()
                odd = game.snapshot("hud", **changes)
                game.screens = {0: [game.snapshot("hud"), odd]}  # the start look, then tap_duck's own look
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, [])
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_a_displaced_or_doubled_caption_is_evidence_even_while_opening(self):
        game = Game(**FINISHED)
        for name, rows in (("doubled", [CAPTION, ("一键收获", [1168, 630, 81, 30])]),
                           ("displaced", [("键收获", [1100, 664, 81, 30])])):
            with self.subTest(name):
                _screen, _frame, recognize = game.snapshot("dig", caption_full=False)
                fake = lambda node, override=None, r=recognize, rows=rows: (  # noqa: E731
                    result([row(*item) for item in rows]) if node == dig.HARVEST_ALL else r(node))
                self.assertTrue(dig.evidence(fake, caption=True))
        _screen, _frame, recognize = game.snapshot("dig", caption_full=False)
        self.assertFalse(dig.evidence(recognize, caption=True))  # once, in its place: the page's own
        self.assertTrue(dig.evidence(recognize))


class NarrowReviewTests(unittest.TestCase):
    """Codex p7-dig narrow review (after round 3)."""

    def test_two_counters_on_the_opening_frame_stop_there(self):
        for order in (["(4/4)", "(0/4)"], ["(0/4)", "(4/4)"]):
            with self.subTest(order=order):
                game = Game()
                odd = game.snapshot("dig", counts=order)
                game.screens = {2: [odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_a_plausible_other_counter_beside_a_junk_row_contradicts(self):
        for where in ("between the reads", "on the way back"):
            with self.subTest(where):
                game = Game(**RUNNING)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                   "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
                path.write_text(text, encoding="utf-8")
                odd = game.snapshot("dig", counts=["(2/4)", "(9/4)"], timers=TIMERS[:2])
                game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]} if where.startswith("between") \
                    else {2: [game.snapshot("dig"), game.snapshot("dig"), odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertTrue(any(c.kwargs["image"] is odd[1] for c in rt.diagnostic.call_args_list))
                self.assertEqual(path.read_text(encoding="utf-8"), text)


if __name__ == "__main__":
    unittest.main()

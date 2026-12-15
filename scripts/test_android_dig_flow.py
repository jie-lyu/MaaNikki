"""Android 美鸭梨挖掘 flow (agent/android/dig.py) offline: the run over the scripted game (entry, a queue still digging, the
一键收获 harvest tap and its records).
python/python.exe -B scripts/test_android_dig_flow.py

Split by test class from test_android_dig.py (refactor lead 124); the frame positions, the scripted games and
the play helpers these files share are in android_test_support/dig_game.py.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402
from android import account, actions, dig, pages  # noqa: E402
from android_test_support.dig_game import (BACK, CAPTION, FINISHED, HARVEST_TAP, INTO, KEY, MISS, RUNNING,  # noqa: E402
                                           RUNNING_LOG, TIMERS, UNKNOWN, WAY, Game, patched, pending_file,
                                           play, result, row, runtime, stops)


class FlowTests(unittest.TestCase):
    def test_an_empty_queue_succeeds_with_its_message_after_the_way_back(self):
        game = Game()
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.where, "hud")
        self.assertEqual(rt.logs, ["美鸭梨挖掘：没有可收获的挖掘。"])
        rt.diagnostic.assert_not_called()
        rt.key.assert_not_called()

    def test_a_non_empty_queue_sends_no_harvest_tap_and_reports_after_the_way_back(self):
        for name, changes in (("count", {"count": "(1/4)"}), ("harvest word", {"harvest": ("一键收获",)}),
                              ("bright slot", {"busy_slots": (2,)})):
            with self.subTest(name):
                game = Game(**changes)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)  # in, the page's back arrow, the menu's back arrow: nothing else
                self.assertEqual(game.where, "hud")
                queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
                self.assertEqual(len(queue), 1)
                self.assertIsNotNone(queue[0].kwargs["image"])
                self.assertEqual(stops(rt), [])
                self.assertEqual(len(rt.logs), 1)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertNotIn("没有可收获的挖掘", rt.logs[0])

    def test_an_empty_first_read_needs_a_second_empty_read(self):
        game = Game()
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", count="(1/4)")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("队列 1/4", rt.logs[0])
        rt.pause.assert_any_call(dig.SETTLE_SECONDS)

    def test_the_start_goes_back_from_any_page_first(self):
        for start, back in (("dig", ["back", "back"]), ("mail", ["back"]), ("menu", ["back"])):
            with self.subTest(start):
                game = Game(start=start)
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                self.assertEqual(game.touches, back + WAY)

    def test_recognised_unexpected_screens_stop_with_the_frame_and_send_nothing_more(self):
        cases = {
            "quit dialog at the start": (Game(start="quit"), []),
            "popup after the entry": (None, ["duck", "entry"]),
            "menu opened on page 2": (Game(menu="menu2"), ["duck"]),
            "another page after the entry": (None, ["duck", "entry"]),
        }
        popup = Game()
        popup.screens = {2: [popup.snapshot("popup")] * 3}
        cases["popup after the entry"] = (popup, ["duck", "entry"])
        other = Game()
        other.screens = {2: [other.snapshot("mail")] * 3}
        cases["another page after the entry"] = (other, ["duck", "entry"])
        for name, (game, touches) in cases.items():
            with self.subTest(name):
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, touches)
                self.assertEqual(len(stops(rt)), 1)
                self.assertIsNotNone(stops(rt)[0].kwargs["image"])
                self.assertTrue(rt.logs and rt.logs[-1].endswith("本项未完成。"), rt.logs)

    def test_a_dig_page_that_never_settles_stops_without_the_way_back(self):
        game = Game(count=None)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(len(stops(rt)), 1)

    def test_frames_with_nothing_recognised_yet_are_forgiven_briefly(self):
        game = Game()
        blank = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
        game.screens = {2: [blank, game.snapshot("dig", count=None)]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)

    def test_a_page_that_does_not_go_after_its_back_arrow_stops(self):
        game = Game()
        original = game.action

        def action(name, target=None, source_frame=None, **fields):
            if game.where == "dig" and list(target) == BACK:
                game.where = "stuck"
                game.touches.append("back")
                return True
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = action
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        self.assertEqual(len(stops(rt)), 1)
        self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))

    def test_a_dig_word_near_a_target_refuses_it_on_either_tap_frame(self):
        near_back = ("再次挖掘", [80, 50, 90, 30])
        near_entry = ("选择物资", [330, 380, 100, 30])
        for name, words, touches in (("back arrow of the dig page", {"dig": [near_back]}, ["duck", "entry"]),
                                     ("the menu entry", {"menu": [near_entry]}, ["duck"]),
                                     ("the menu's back arrow", {"menu": [("消耗", [40, 70, 50, 26])]},
                                      ["duck", "entry", "back"])):
            with self.subTest(name):
                game = Game(words=words)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, touches)
                self.assertTrue(any("没有点，任务停止" in line for line in rt.logs), rt.logs)
                self.assertEqual(len(stops(rt)), 1)  # the refusing frame is saved
        # Only on the confirming frame: decided on a clean frame, refused on the second.
        game = Game()
        clean, dirty = game.snapshot("dig"), Game(words={"dig": [near_back]}).snapshot("dig")
        # Two reads of the queue, the way back's look, the back arrow's deciding frame, then its confirming frame.
        game.screens = {2: [clean, clean, clean, clean, dirty]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(game.screens[2], [])  # refused on the fifth frame, the confirming one
        self.assertIs(stops(rt)[0].kwargs["image"], dirty[1])

    def test_a_dig_word_near_the_whole_duck_refuses_it(self):
        # Within the margin of the duck's box, not of the tap point: the duck is checked as the shared tap reads it.
        game = Game(words={"hud": [("加速", [40, 100, 60, 26])]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        self.assertEqual(len(stops(rt)), 1)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])

    def test_a_quit_dialog_on_a_duck_tap_frame_stops_with_that_frame(self):
        for name, before in (("the duck's own look", 1), ("deciding", 2), ("confirming", 3)):
            with self.subTest(name):
                game = Game()
                quit_ = game.snapshot("quit")
                # The start's look, the duck's own look, then its deciding and confirming frames.
                game.screens = {0: [game.snapshot("hud")] * before + [quit_]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.screens[0], [])  # the quit frame was read where it was meant to be
                self.assertEqual(game.touches, [])
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], quit_[1])
                self.assertTrue(rt.logs[-1].endswith("本项未完成。"), rt.logs)

    def test_titles_are_compared_whole_with_whitespace_aside(self):
        game = Game(titles={"dig": "美鸭梨 挖掘", "menu": "美 鸭梨"})
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        # The page that is still there with other spacing after its back arrow has not gone: it stops, no second tap.
        game = Game(titles={"stuck": "美鸭梨 挖掘"})
        original = game.action

        def action(name, target=None, source_frame=None, **fields):
            if game.where == "dig" and list(target) == BACK:
                game.where = "stuck"
                game.touches.append("back")
                return True
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = action
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        self.assertEqual(len(stops(rt)), 1)

    def test_no_user_message_carries_ocr_text(self):
        # A refusing label: the fixed text for the user, the label in the saved diagnostic.
        game = Game(words={"dig": [("再次挖掘吧", [80, 50, 90, 30])]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])
        self.assertIn("再次挖掘吧", stops(rt)[0].args[1])
        # Harvest-like words: named in the diagnostic, not in the report.
        game = Game(harvest=("一键收获",))
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("一键收获", " ".join(rt.logs))
        self.assertIn("读到像收获的文字", rt.logs[0])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIn("一键收获", queue[0].args[1])
        # A page observed at the start, by its title: neither when it does not go nor when it is not safe to leave.
        game = Game(start="mail")
        original = game.action

        def stay(name, target=None, source_frame=None, **fields):
            if game.where == "mail" and list(target) == BACK:
                game.touches.append("back")
                return True
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = stay
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["back"])
        self.assertEqual(len(stops(rt)), 1)
        game_after = Game()
        game_after.screens = {2: [game_after.snapshot("mail")] * 3}
        outcome, rt_after = play(game_after)
        self.assertFalse(outcome)
        for logs in (rt.logs, rt_after.logs):
            self.assertTrue(logs and logs[-1].endswith("本项未完成。"), logs)
            self.assertNotIn("邮件", " ".join(logs))
            self.assertNotIn("8/300", " ".join(logs))

    def test_a_requested_stop_before_the_tasker_stops_reports_nothing(self):
        # stop.request is published before post_stop: rt.stopped (the tasker) is still False meanwhile.
        for name, changes, linger in (("empty", {}, False), ("busy", {"count": "(1/4)"}, False),
                                      ("empty, menu still shown", {}, True), ("busy, menu still shown",
                                                                              {"count": "(1/4)"}, True)):
            with self.subTest(name):
                game = Game(request_after=4, **changes)
                if linger:
                    game.screens = {4: [game.snapshot("menu")] * 3}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)  # nothing more sent
                self.assertFalse(rt.stopped)
                self.assertEqual(rt.logs, [])  # neither 「没有可收获的挖掘」 nor 「本项未完成」
                self.assertEqual(stops(rt), [])
        # Requested after the entry: the queue is not reported either, nor the way back sent.
        game = Game(request_after=2)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(rt.logs, [])

    def test_the_frame_a_back_arrow_leads_to_decides_the_next_step(self):
        # 美鸭梨挖掘 -> 邮件 for one frame -> 美鸭梨: stops with the 邮件 frame, no back arrow on the menu.
        game = Game()
        mail = game.snapshot("mail")
        game.screens = {3: [mail]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        self.assertEqual(len(stops(rt)), 1)
        self.assertIs(stops(rt)[0].kwargs["image"], mail[1])
        self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))
        # 美鸭梨 -> the dig page again: not the HUD, stops with that frame.
        game = Game()
        again = game.snapshot("dig")
        game.screens = {4: [again]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIs(stops(rt)[0].kwargs["image"], again[1])

    def test_positive_evidence_is_no_transition(self):
        game = Game()
        layer = game.snapshot("layer")
        game.screens = {2: [layer, game.snapshot("dig")]}
        harvest = Game()
        revealing = harvest.snapshot("dig", count=None, harvest=("确认收获",))
        harvest.screens = {2: [revealing, harvest.snapshot("dig")]}
        for name, game_, frame in (("reward layer", game, layer[1]), ("harvest text, unreadable counter", harvest,
                                                                       revealing[1])):
            with self.subTest(name):
                outcome, rt = play(game_)
                self.assertFalse(outcome)
                self.assertEqual(game_.touches, ["duck", "entry"])
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], frame)
                self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))

    def test_queue_evidence_on_the_way_back_overturns_an_empty_read(self):
        clean = Game().snapshot("dig")
        # Two empty reads, then the way back's deciding frame; or a frame waited through after the back arrow.
        for name, at, changes in (("deciding frame, counter", 2, {"count": "(1/4)"}),
                                  ("deciding frame, occupied slot", 2, {"busy_slots": (1,)}),
                                  ("deciding frame, another total", 2, {"count": "(0/8)"}),
                                  ("tap frame, harvest text", 2, {"harvest": ("可收获",)}),
                                  ("frame waited through", 3, {"count": "(1/4)"})):
            with self.subTest(name):
                game = Game()
                busy = game.snapshot("dig", **changes)
                game.screens = {2: [clean, clean, clean, busy]} if name.startswith("tap") else \
                    {2: [clean, clean, busy]} if at == 2 else {3: [busy]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                self.assertEqual(stops(rt), [])
                queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
                self.assertEqual(len(queue), 1)
                self.assertIs(queue[0].kwargs["image"], busy[1])
                self.assertEqual(len(rt.logs), 1)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertIn("画面已保存", rt.logs[0])
                self.assertNotIn("没有可收获的挖掘", rt.logs[0])
                self.assertNotIn("可收获", rt.logs[0])

    def test_only_the_surveyed_four_slot_queue_reads_empty(self):
        game = Game(count="(0/8)")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("队列 0/8", rt.logs[0])
        self.assertNotIn("没有可收获的挖掘", rt.logs[0])

    def test_the_report_says_saved_only_when_the_frame_was_saved(self):
        for reference, words in (({"image_status": "saved"}, "画面已保存"), ({"image_status": "save_failed"}, "画面没能保存"),
                                 (None, "画面没能保存")):
            with self.subTest(str(reference)):
                game = Game(count="(1/4)")
                rt = runtime(game)
                rt.diagnostic.return_value = reference
                with patched(game):
                    self.assertFalse(dig.run(rt))
                self.assertEqual(len(rt.logs), 1)
                self.assertIn(words, rt.logs[0])
                self.assertNotIn("画面已保存" if words != "画面已保存" else "画面没能保存", rt.logs[0])

    def test_a_reward_layer_over_a_readable_screen_is_neither_accepted_nor_tapped(self):
        game = Game()
        hud, menu = game.snapshot("hud"), game.snapshot("menu")
        cases = {  # touches before, the frames shown then, the touches expected
            "the duck's confirming frame": (0, [hud, hud, hud], []),
            "the menu awaited after the duck": (1, [], ["duck"]),
            "the entry's confirming frame": (1, [menu, menu], ["duck"]),
            "the dig page's back arrow": (2, [game.snapshot("dig")] * 4, ["duck", "entry"]),
            "the HUD reached at the end": (4, [], WAY),
        }
        for name, (at, before, touches) in cases.items():
            with self.subTest(name):
                game = Game()
                where = {0: "hud", 1: "menu", 2: "dig", 4: "hud"}[at]
                layered = game.snapshot(where, layer=True)
                game.screens = {at: [*before, layered]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.screens[at], [])
                self.assertEqual(game.touches, touches)
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], layered[1])
                self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))
                self.assertTrue(rt.logs and rt.logs[-1].endswith("本项未完成。"), rt.logs)

    def test_later_evidence_is_saved_when_seen_even_if_the_way_back_then_fails(self):
        game = Game()
        clean, busy, mail = game.snapshot("dig"), game.snapshot("dig", count="(1/4)"), game.snapshot("mail")
        game.screens = {2: [clean, clean, busy], 3: [mail]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertEqual(len(queue), 1)
        self.assertIs(queue[0].kwargs["image"], busy[1])
        self.assertEqual(len(stops(rt)), 1)
        self.assertIs(stops(rt)[0].kwargs["image"], mail[1])
        self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))

    def test_the_dig_words_check_that_cannot_run_refuses(self):
        game = Game()
        _screen, frame, recognize = game.snapshot("dig")
        broken = lambda node, override=None: None if node == dig.DIG_WORDS else recognize(node)  # noqa: E731
        with self.assertRaises(pages.GuardRefusal):
            dig.guarded(actions.BACK_ARROW)(frame, broken)

    def test_a_user_stop_sends_nothing_more_and_reports_no_failure(self):
        game = Game(stop_on="entry")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(rt.logs, [])


def after_frames(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_dig_after_harvest_")]


def refused(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_dig_harvest_refused_")]


class RunningTests(unittest.TestCase):
    def test_a_queue_still_digging_is_a_success_with_the_time_left(self):
        game = Game(**RUNNING)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.where, "hud")
        self.assertEqual(rt.logs, [RUNNING_LOG])
        rt.diagnostic.assert_not_called()
        self.assertEqual(list(game.root.iterdir()), [])  # no record and no lock file written without a harvest

    def test_the_longest_time_left_is_reported(self):
        timers = [("0:59:09", TIMERS[0][1]), ("12:00:00", TIMERS[2][1])]
        outcome, rt = play(Game(**{**RUNNING, "count": "(2/4)", "timers": timers}))
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.logs, ["美鸭梨挖掘：挖掘队列还在进行（队列 2/4），约 12:00:00 后挖完。"])

    def test_only_the_whole_evidence_reads_digging(self):
        moved = [("19:10:52", [1159, 251, 76, 21])]  # 54 px below slot 1: under no slot
        cases = {
            "no countdown": {"timers": ()},
            "countdown under no slot": {"timers": moved},
            "two countdowns under one slot": {"timers": [TIMERS[0], ("19:10:50", [1159, 225, 76, 21])]},
            "a countdown that is no time": {"timers": [("19:70:52", TIMERS[0][1])]},
            "a countdown beside the harvest button": {"button": CAPTION},
            "harvest-like text": {"harvest": ("可收获",)},
            "a counter at 0": {"count": "(0/4)"},
            "another total": {"count": "(4/8)"},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                game = Game(**{**RUNNING, **changes})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)  # never a harvest tap either
                self.assertEqual(len(rt.logs), 1)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertEqual([c.args[0] for c in rt.diagnostic.call_args_list], ["android_dig_queue"])

    def test_digging_must_be_read_twice(self):
        # Then empty: another outcome, decided at once by that second frame.
        game = Game(**RUNNING)
        deciding = game.snapshot("dig", count="(0/4)", timers=(), busy_slots=())
        game.screens = {2: [game.snapshot("dig"), deciding]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("认不出挖掘队列的状态", rt.logs[-1])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertEqual(len(queue), 1)
        self.assertIs(queue[0].kwargs["image"], deciding[1])
        # Then unknown (the countdowns no longer read) for the whole wait: the last unknown read decides.
        game = Game(**{**RUNNING, "timers": ()})
        first = game.snapshot("dig", timers=TIMERS)
        game.screens = {2: [first]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("认不出挖掘队列的状态", rt.logs[-1])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertEqual(len(queue), 1)
        self.assertIsNot(queue[0].kwargs["image"], first[1])

    def test_harvest_evidence_on_the_way_back_overturns_digging(self):
        for name, changes in (("caption", {"button": CAPTION}), ("harvest text", {"harvest": ("可收获",)}),
                              ("counter", {"count": "(0/4)"})):
            with self.subTest(name):
                game = Game(**RUNNING)
                clean, busy = game.snapshot("dig"), game.snapshot("dig", **changes)
                game.screens = {2: [clean, clean, busy]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
                self.assertEqual(len(queue), 1)
                self.assertIs(queue[0].kwargs["image"], busy[1])
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
        # A countdown seen on the way back is no evidence against digging; it is against an empty read.
        game = Game(**RUNNING)
        game.screens = {2: [game.snapshot("dig")] * 3}
        self.assertTrue(play(game)[0])
        game = Game()
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig"), game.snapshot("dig", timers=TIMERS[:1])]}
        self.assertFalse(play(game)[0])

    def test_an_empty_or_digging_queue_clears_a_recorded_harvest(self):
        for name, changes in (("empty", {}), ("digging", RUNNING)):
            with self.subTest(name):
                game = Game(**changes)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                            "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}}), encoding="utf-8")
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["pending"], {})

    def test_the_record_is_kept_when_the_account_is_not_told_and_a_broken_one_fails(self):
        game = Game(**RUNNING)
        game.identify.side_effect = account.Unidentified("左下角没有读到 UID", [np.zeros((720, 1280, 3), np.uint8)])
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        recorded = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                               "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
        path.write_text(recorded, encoding="utf-8")
        outcome, rt = play(game)
        self.assertTrue(outcome)  # the queue is still read and reported without the account
        self.assertEqual(rt.logs, [RUNNING_LOG])
        self.assertEqual(path.read_text(encoding="utf-8"), recorded)
        game = Game(**RUNNING)
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{dig.PENDING_BROKEN}，本项未完成。"])


class HarvestTests(unittest.TestCase):
    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_a_finished_queue_gets_one_harvest_tap_recorded_before_it_then_the_task_stops(self):
        game = Game(**FINISHED)
        seen = []
        game.on_tap = lambda what: seen.append((what, pending_file(game).exists() and dig.HARVEST_KEY in
                                                json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]))
        outcome, rt = play(game)
        self.assertFalse(outcome)  # unfinished by design: what follows has never been seen
        self.assertEqual(game.touches, INTO + ["harvest"])  # no way back, nothing after the harvest tap
        self.assertEqual(seen[-1], ("harvest", True))
        self.assertEqual(game.where, "after")
        self.assertEqual(len(after_frames(rt)), len(dig.AFTER_HARVEST_GAPS))
        self.assertEqual(stops(rt), [])
        self.assertEqual(len(rt.logs), 1)
        self.assertIn("已点了一次「一键收获」", rt.logs[0])
        self.assertIn("之后的画面已保存", rt.logs[0])
        self.assertIn("本项未完成", rt.logs[0])
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
        game.identify.assert_called_once()

    def test_a_recorded_harvest_is_not_sent_again(self):
        game = Game(**FINISHED)
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                    "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}}), encoding="utf-8")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(len(refused(rt)), 1)
        self.assertIn("之前点过一次「一键收获」", rt.logs[0])

    def test_no_harvest_without_the_account(self):
        told = np.zeros((720, 1280, 3), np.uint8)
        game = Game(**FINISHED)
        game.identify.side_effect = account.Unidentified("左下角没有读到 UID", [told])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        frames = [c.kwargs["image"] for c in refused(rt)]
        self.assertEqual(len(frames), 2)
        self.assertIs(frames[1], told)
        self.assertEqual(len(rt.logs), 1)
        self.assertIn("认不出现在登录的是哪个游戏账号", rt.logs[0])
        self.assertIn("没有点「一键收获」", rt.logs[0])
        self.assertFalse(pending_file(game).exists())

    def test_no_harvest_after_a_focus_change_since_the_account_was_told(self):
        class Void(account.Binding):
            def valid(self, rt):
                return False
        game = Game(**FINISHED)
        game.identify.side_effect = lambda rt: Void(KEY, np.zeros((1, 1, 3), np.uint8))
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("焦点变过", rt.logs[0])
        self.assertFalse(pending_file(game).exists())

    def test_a_record_that_cannot_be_written_sends_nothing(self):
        game = Game(**FINISHED)
        with patch.object(dig.PendingHarvest, "mark", side_effect=dig.RecordError(dig.PENDING_BROKEN)):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{dig.PENDING_BROKEN}，本项未完成。"])

    def test_a_danger_word_near_the_button_refuses_it_and_takes_the_record_back(self):
        for name, at in (("deciding", 0), ("confirming", 1)):
            for word, box in (("再次挖掘", [1100, 610, 70, 30]), ("挖掘", [1180, 700, 40, 18]),
                              ("选择物资", [1150, 560, 90, 30]), ("键收获 消耗", [1166, 661, 120, 35])):
                with self.subTest(name=name, word=word):
                    game = Game(**FINISHED)
                    clean = game.snapshot("dig")
                    near = Game(**FINISHED, words={"dig": [(word, box)]}).snapshot("dig")
                    # the first read, then the two tap frames (only one of them with the word)
                    game.screens = {2: [clean, *([near, clean] if at == 0 else [clean, near])]}
                    outcome, rt = play(game)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO)
                    self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])
                    self.assertIs(stops(rt)[0].kwargs["image"], near[1])
                    self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_a_shared_forbidden_word_near_the_button_refuses_it(self):
        game = Game(**FINISHED)
        original = game.recognize

        def recognize(where, state, node):
            if node == pages.FORBIDDEN and where == "dig":
                return result([row("购买", [1150, 580, 50, 20])])
            return original(where, state, node)
        game.recognize = recognize
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])

    def test_a_tap_frame_that_is_not_the_finished_queue_stops_without_the_tap(self):
        cases = {
            "a countdown": {"timers": TIMERS[:1]},
            "another harvest word": {"harvest": ("确认收获",)},
            "a reward layer": {"layer": True},
            "the queue read empty": {"count": "(0/4)", "button": None, "busy_slots": ()},
            "the queue read digging": {"timers": TIMERS, "button": None},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                game = Game(**FINISHED)
                clean, other = game.snapshot("dig"), game.snapshot("dig", **changes)
                game.screens = {2: [clean, clean, other]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], other[1])
                self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})
                self.assertTrue(rt.logs[0].endswith("本项未完成。"))
        # The caption gone or moved on every tap frame of the wait (not read once in its place: not settled yet, read
        # again within OPEN_WAIT; a few such frames: SettleTests): no tap, the record taken back.
        for name, button in (("caption gone", None), ("caption moved", ("键收获", [1100, 664, 81, 30]))):
            with self.subTest(name):
                game = Game(**FINISHED)
                game.screens = {2: [game.snapshot("dig")]}  # the first read: finished
                game.button = button  # every later frame
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(stops(rt)), 1)
                self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_only_the_whole_evidence_reads_harvestable(self):
        for name, changes in (("caption twice", {"harvest": ("一键收获",)}), ("a counter at 0", {"count": "(0/4)"}),
                              ("caption out of place", {"button": ("键收获", [1168, 600, 81, 30])}),
                              ("another total", {"count": "(4/8)"})):
            with self.subTest(name):
                game = Game(**{**FINISHED, **changes})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])

    def test_a_stop_at_the_harvest_tap_reports_nothing_and_keeps_the_record(self):
        game = Game(**FINISHED, stop_on="harvest")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])
        self.assertEqual(rt.logs, [])
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_a_tap_call_that_sent_nothing_takes_the_record_back(self):
        game = Game(**FINISHED)
        original = game.action

        def unsent(name, target=None, source_frame=None, **fields):  # the runtime stopped before the contact went down
            if list(target) == HARVEST_TAP:
                game.rt.stopped = True
                return False
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = unsent
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(rt.logs, [])
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})
        # The same with the count unreadable: the record stays (the tap may have gone out).
        game = Game(**FINISHED)
        original_b = game.action
        game.action = lambda name, target=None, source_frame=None, **fields: (
            setattr(game.rt, "stopped", True) or setattr(game, "sent", None) or False) \
            if list(target) == HARVEST_TAP else original_b(name, target=target, source_frame=source_frame, **fields)
        play(game)
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_the_report_after_the_tap_says_whether_the_frames_were_saved(self):
        game = Game(**FINISHED)
        rt = runtime(game)
        rt.diagnostic.return_value = {"image_status": "save_failed"}
        with patched(game):
            self.assertFalse(dig.run(rt))
        self.assertIn("之后的画面没能保存", rt.logs[0])


if __name__ == "__main__":
    unittest.main()

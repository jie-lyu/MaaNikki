"""Android 美鸭梨挖掘 flow (agent/android/dig.py) offline: reading again within a step's own wait (unread or fading frames)
while every tap still needs both of its frames.
python/python.exe -B scripts/test_android_dig_settle.py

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
from android import actions, dig, pages, reward_layer  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.dig_game import (AGAIN_BOX, BACK, CLOSE, CONFIRM_BOX, FINISHED, INTO, MISS,  # noqa: E402
                                           RUNNING, RUNNING_LOG, TIMERS, TITLE_BOX, UNKNOWN, WAY,
                                           ChoiceGame, Game, pending_file, play, play_fitted, result, row,
                                           stops)


def masked(shown, *nodes):
    """``shown`` with ``nodes`` not read on it (OCR flicker beside a scene particle)."""
    screen, frame, recognize = shown
    return screen, frame, lambda node, override=None: MISS if node in nodes else recognize(node, override)


def titled(shown, screen):
    """``shown`` classified as ``screen`` instead (a title not read, or read as another one)."""
    return screen, shown[1], shown[2]


TITLE_UNREAD = Screen("unknown", reason=actions.TITLE_UNREAD)
HUD_UNREAD = Screen("unknown", reason=actions.HUD_TEXT_UNREAD)
FADING = Screen("unknown", reason="返回箭头被压暗了，前面可能有认不出的弹窗")


def fading_page(harvest=()):
    """A page fading in (pages.fading): only the back arrow matched, dimmed (its lit check misses); ``harvest``:
    harvest-like texts read on it too."""
    def recognize(node, override=None):
        if node == dig.HARVEST_LIKE:
            return result([row(text, [1150, 200, 90, 30]) for text in harvest])
        return result([row("", BACK)]) if node == actions.BACK_ARROW else MISS
    return FADING, np.zeros((720, 1280, 3), np.uint8), recognize


def moved(shown, node, box):
    """``shown`` with ``node`` read at ``box`` instead."""
    screen, frame, recognize = shown
    return screen, frame, lambda n, override=None: result([row("美鸭梨挖掘", box)]) if n == node \
        else recognize(n, override)


def choice_frame(game, rows):
    """A frame of ``game``'s choice on which only ``rows`` (of the choice's wording) are read, the dig page's back
    arrow matched beneath it (dimmed: something is recognised, so the frame is no mere transition)."""
    screen, frame, recognize = game.snapshot("choice")

    def read(node, override=None):
        if node == actions.BACK_ARROW:
            return result([row("", BACK)])
        saved, game.choice_rows = game.choice_rows, list(rows)
        try:
            return recognize(node, override)
        finally:
            game.choice_rows = saved
    return screen, frame, read


class SettleTests(unittest.TestCase):
    """A frame on which what a step needs is not read (OCR flicker beside a scene particle, a page fading in) is read
    again within the step's own wait; a tap still needs everything on both of its own frames; another screen, a layer,
    a harvest choice, a contradicting read or a guard refusal still stops at once; a flicker that outlasts the wait
    stops with nothing sent. 再次挖掘 (it spends) stays as strict as before."""

    def test_the_menu_fading_in_or_its_title_unread_is_waited_through(self):
        game = Game()
        menu = game.snapshot("menu")
        # at touch 1 (after the duck): the menu's wait, then the entry's tap frames
        game.screens = {1: [fading_page(), titled(menu, TITLE_UNREAD), titled(game.snapshot("hud"), HUD_UNREAD), menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[1], [])

    def test_a_page_fading_past_the_allowance_stops(self):
        game = Game()
        game.screens = {1: [fading_page() for _ in range(12)] + [game.snapshot("menu")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck"])
        self.assertEqual(len(stops(rt)), 1)
        self.assertTrue(game.screens[1])
        game = Game()  # with harvest-like text on it (positive evidence): no transition, it stops at once
        odd = fading_page(("可收获",))
        game.screens = {1: [odd, game.snapshot("menu")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck"])
        self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_entry_unread_on_tap_frames_is_read_again_and_tapped_on_two_frames_that_read_it(self):
        game = Game()
        menu = game.snapshot("menu")
        flicker = masked(menu, dig.MENU_DIG)
        # the menu's wait; a deciding frame without the entry; a confirming one without it; then both with it
        game.screens = {1: [menu, flicker, menu, flicker, menu, menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[1], [])

    def test_another_screen_layer_or_guard_while_the_entry_is_unread_stops_at_once(self):
        cases = {"another page": lambda g: g.snapshot("mail"), "a layer": lambda g: g.snapshot("menu", layer=True),
                 "a harvest choice": lambda g: g.snapshot("menu", choice=True),
                 "a dig word by the entry": lambda g: Game(words={"menu": [("选择物资", [330, 380, 100, 30])]})
                 .snapshot("menu")}
        for name, odd in cases.items():
            with self.subTest(name):
                game = Game()
                menu = game.snapshot("menu")
                game.screens = {1: [menu, masked(menu, dig.MENU_DIG), odd(game)] + [menu] * 4}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck"])
                self.assertEqual(len(game.screens[1]), 4)  # stopped on that frame
                self.assertEqual(len(stops(rt)), 1)

    def test_a_layer_or_harvest_choice_with_the_entry_unread_stops_at_once(self):
        # The entry unread on that frame too: only the layer or the choice tells it from a flicker.
        for name, changes in (("a layer", {"layer": True}), ("a harvest choice", {"choice": True})):
            with self.subTest(name):
                game = Game()
                menu = game.snapshot("menu")
                odd = masked(game.snapshot("menu", **changes), dig.MENU_DIG)
                game.screens = {1: [menu, odd] + [menu] * 4}  # the menu's wait, then the entry's deciding frame
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck"])
                self.assertEqual(len(game.screens[1]), 4)  # stopped on that frame, no tap on the good ones after
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_entry_read_out_of_place_on_its_confirming_frame_is_no_flicker(self):
        game = Game()
        menu = game.snapshot("menu")
        game.screens = {1: [menu, menu, moved(menu, dig.MENU_DIG, [326, 420, 108, 25])] + [menu] * 4}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck"])
        self.assertEqual(len(game.screens[1]), 4)

    def test_the_dig_page_whose_queue_or_title_is_not_read_yet_is_waited_through_while_opening(self):
        game = Game()
        unsettled = game.snapshot("dig", count=None)
        # past TRANSITION_ALLOWANCE: the dig page without its counter, and with its title not read
        game.screens = {2: [unsettled] * 6 + [titled(unsettled, TITLE_UNREAD)] * 2}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        # With harvest-like text on it (evidence), such a frame stops with that frame.
        game = Game()
        odd = game.snapshot("dig", count=None, harvest=("可收获",))
        game.screens = {2: [game.snapshot("dig", count=None), odd] + [game.snapshot("dig")] * 3}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_an_unknown_first_read_is_read_again(self):
        game = Game()  # a bright slot beside the empty counter on the first frame: unknown, then empty twice
        game.screens = {2: [game.snapshot("dig", busy_slots=(2,))]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.logs, ["美鸭梨挖掘：没有可收获的挖掘。"])
        rt.diagnostic.assert_not_called()

    def test_an_unknown_second_read_that_agrees_is_read_again_and_one_that_differs_decides(self):
        game = Game(**RUNNING)  # a countdown not read on the second frame
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", timers=TIMERS[:0])]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.logs, [RUNNING_LOG])
        game = Game(**RUNNING)  # another counter: decided at once by that frame, as unknown
        odd = game.snapshot("dig", count="(3/4)", timers=TIMERS[:3])
        game.screens = {2: [game.snapshot("dig"), odd]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIs(queue[0].kwargs["image"], odd[1])

    def test_the_dig_page_back_arrow_unread_landmarks_are_read_again(self):
        game = Game()
        clean, flicker = game.snapshot("dig"), game.snapshot("dig", count=None)
        # two reads, the way back's look, a deciding frame without the counter, a confirming one without it, then two
        game.screens = {2: [clean, clean, clean, flicker, clean, flicker, clean, clean]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[2], [])
        game = Game()  # the menu's back arrow not read on its deciding frame
        menu = game.snapshot("menu")
        game.screens = {3: [menu, masked(menu, actions.BACK_ARROW), menu, menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[3], [])

    def test_a_back_arrow_out_of_place_is_read_again_on_the_menu_only(self):
        # The dig page with its landmarks read: no flicker, it stops; the menu (no landmarks): read again.
        game = Game()
        clean = game.snapshot("dig")
        game.screens = {2: [clean] * 4 + [moved(clean, actions.BACK_ARROW, [37, 90, 40, 40])] + [clean] * 4}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(len(game.screens[2]), 4)
        game = Game()
        menu = game.snapshot("menu")
        game.screens = {3: [menu, menu, moved(menu, actions.BACK_ARROW, [37, 90, 40, 40]), menu, menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[3], [])

    def test_a_layer_or_harvest_choice_with_the_dig_landmarks_unread_stops_the_back_arrow(self):
        # The counter unread on that frame too: only the layer or the choice tells it from a flicker.
        for name, changes in (("a layer", {"layer": True}), ("a harvest choice", {"choice": True})):
            with self.subTest(name):
                game = Game()
                clean = game.snapshot("dig")
                odd = game.snapshot("dig", count=None, **changes)
                # two reads, the way back's look, then the back arrow's deciding frame
                game.screens = {2: [clean, clean, clean, odd] + [clean] * 4}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(game.screens[2]), 4)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_dig_page_landmarks_never_read_stop_the_way_back_with_nothing_sent(self):
        game = Game()
        clean = game.snapshot("dig")
        game.screens = {2: [clean, clean, clean] + [game.snapshot("dig", count=None) for _ in range(60)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertTrue(game.screens[2])
        self.assertEqual(len(stops(rt)), 1)

    def test_a_contradicting_frame_while_the_back_arrow_is_read_again_still_overturns_or_stops(self):
        game = Game()
        clean = game.snapshot("dig")
        busy = game.snapshot("dig", count=None, harvest=("可收获",))  # Later sees it on the refusing frame
        game.screens = {2: [clean, clean, clean, busy, clean, clean]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIs(queue[0].kwargs["image"], busy[1])
        game = Game()
        game.screens = {2: [clean, clean, clean, game.snapshot("dig", count=None), game.snapshot("dig", choice=True)]
                        + [clean] * 4}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(len(game.screens[2]), 4)

    def test_after_a_back_arrow_frames_whose_title_flickered_are_waited_through(self):
        game = Game()
        dig_page = game.snapshot("dig")
        misread = titled(dig_page, Screen("page", {"back": BACK}, title="美鸭梨挖"))
        menu, hud = game.snapshot("menu"), game.snapshot("hud")
        game.screens = {3: [misread, titled(dig_page, TITLE_UNREAD), titled(menu, TITLE_UNREAD), menu],
                        4: [titled(hud, HUD_UNREAD), hud]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens, {3: [], 4: []})

    def test_a_dig_page_with_its_title_misread_after_its_back_arrow_is_still_queue_evidence(self):
        game = Game()
        busy = titled(game.snapshot("dig", count="(1/4)"), Screen("page", {"back": BACK}, title="美鸭梨挖"))
        game.screens = {3: [busy]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIs(queue[0].kwargs["image"], busy[1])
        self.assertIn("认不出挖掘队列的状态", rt.logs[0])

    def test_after_a_back_arrow_a_title_misread_without_the_dig_header_stops(self):
        for name, title in (("the menu misread", "美鸭梨。"), ("another page", "邮件8/300")):
            with self.subTest(name):
                game = Game()
                odd = titled(game.snapshot("menu"), Screen("page", {"back": BACK}, title=title))
                game.screens = {3: [odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck", "entry", "back"])
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_the_harvest_caption_unread_on_tap_frames_is_read_again_and_tapped_on_two_frames(self):
        game = Game(**FINISHED)
        clean = game.snapshot("dig")
        cases = {"caption": game.snapshot("dig", button=None), "counter": game.snapshot("dig", count=None)}
        for name, flicker in cases.items():
            with self.subTest(name):
                game = Game(**FINISHED)
                # the first read, a deciding frame without it, a confirming one without it, then two frames with it
                game.screens = {2: [clean, flicker, clean, flicker, clean, clean]}
                outcome, rt = play(game)
                self.assertFalse(outcome)  # unfinished by design after the tap
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(game.screens[2], [])
                self.assertEqual(stops(rt), [])
                self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_another_screen_or_a_layer_on_a_harvest_tap_frame_stops_at_once(self):
        for name, odd in (("another page", lambda g: g.snapshot("mail")),
                          ("a layer over an unsettled queue", lambda g: g.snapshot("dig", count=None, layer=True))):
            with self.subTest(name):
                game = Game(**FINISHED)
                clean = game.snapshot("dig")
                game.screens = {2: [clean, clean, odd(game)] + [clean] * 4}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(game.screens[2]), 4)
                self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_the_harvest_choice_not_read_whole_is_waited_through_and_confirmed_on_two_whole_frames(self):
        game = ChoiceGame(layer=False)
        title, confirm = ("挖掘产出", TITLE_BOX), ("确认收获", CONFIRM_BOX)
        part, part2 = choice_frame(game, [title, confirm]), choice_frame(game, [confirm])
        full = game.snapshot("choice")
        game.screens = {3: [part, part2, full,  # the choice's wait (after 一键收获)
                            part, full,  # 确认收获's first look, read again
                            part2,  # a deciding frame not read whole
                            full, part,  # a confirming frame not read whole
                            full, full],  # both tap frames whole: 确认收获
                        4: [part2, game.snapshot("dig", count="(0/4)", button=None, busy_slots=())]}
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])
        self.assertEqual(game.screens, {3: [], 4: []})

    def test_the_choice_never_read_whole_stops_without_the_confirm(self):
        game = ChoiceGame(layer=False)
        part = choice_frame(game, [("挖掘产出", TITLE_BOX), ("确认收获", CONFIRM_BOX)])
        game.screens = {3: [game.snapshot("choice")] + [part] * 60}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])
        self.assertTrue(game.screens[3])
        self.assertEqual(len(stops(rt)), 1)

    def test_choice_wording_over_another_screen_or_beside_a_forbidden_word_stops_the_choice_wait(self):
        for name in ("over a modal", "beside a forbidden word"):
            with self.subTest(name):
                game = ChoiceGame(layer=False)
                full, part = game.snapshot("choice"), choice_frame(game, [("确认收获", CONFIRM_BOX)])
                if name == "over a modal":
                    odd = titled(part, Screen("modal", {"close": CLOSE}, title="兑换奖励"))
                else:
                    odd = (part[0], part[1], lambda node, override=None, r=part[2]: (
                        result([row("购买", [600, 300, 60, 30])]) if node == pages.FORBIDDEN else r(node, override)))
                game.screens = {3: [odd] + [full] * 4}  # the choice's wait right after 一键收获
                outcome, rt = play_fitted(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(len(game.screens[3]), 4)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_again_is_as_strict_as_before(self):
        # 再次挖掘 spends: a first look or a deciding frame not read whole stops at once, the record taken back
        for name, before in (("first look", 1), ("deciding frame", 2)):
            with self.subTest(name):
                game = ChoiceGame()
                full = game.snapshot("choice")
                part = choice_frame(game, [("挖掘产出", TITLE_BOX), ("再次挖掘", AGAIN_BOX)])
                game.screens = {3: [full] * before + [part] + [full] * 4}
                outcome, rt = play_fitted(game, repeat=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(len(game.screens[3]), 4)  # stopped on that frame
                self.assertNotIn(dig.AGAIN_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_another_dialog_while_the_choice_is_not_read_whole_still_stops_at_once(self):
        for name, rows in (("a 取消 row", [("确认收获", CONFIRM_BOX), ("取消", [300, 450, 100, 36])]),
                           ("a row out of place", [("确认收获", [437, 500, 132, 40])]), ("no wording at all", [])):
            for when in ("wait", "first look"):
                with self.subTest(name, when=when):
                    game = ChoiceGame(layer=False)
                    full, part = game.snapshot("choice"), choice_frame(game, [("确认收获", CONFIRM_BOX)])
                    lead = [part] if when == "wait" else [full, part]
                    game.screens = {3: lead + [choice_frame(game, rows)] + [full] * 4}
                    outcome, rt = play_fitted(game)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO + ["harvest"])
                    self.assertEqual(len(game.screens[3]), 4)

    def test_after_the_confirm_the_choice_leaving_is_waited_through_and_a_choice_over_the_page_stops(self):
        game = ChoiceGame(layer=False)
        game.screens = {4: [choice_frame(game, [("确认收获", CONFIRM_BOX)])]}
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        game = ChoiceGame(layer=False)  # the queue readable beneath, but a harvest choice on the frame: not read
        odd = game.snapshot("dig", count="(0/4)", button=None, busy_slots=(), choice=True)
        game.screens = {4: [odd]}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])
        self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_layer_leaving_after_it_was_closed_is_waited_through_but_not_before(self):
        game = ChoiceGame()
        leaving = game.snapshot("dig", count="(0/4)", button=None, busy_slots=(), layer=True)
        game.screens = {5: [leaving, leaving]}  # after the dismiss
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm", "dismiss"] + WAY[2:])
        game = ChoiceGame()  # right after 确认收获 (the layer may come): the page with the layer's texts stops
        game.screens = {4: [leaving]}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])

    def test_the_layer_not_read_whole_on_tap_frames_is_read_again_before_its_dismiss(self):
        game = ChoiceGame()
        layer = game.snapshot("layer")
        part = masked(layer, reward_layer.LAYER_HINT)
        # settle_dig's frame (the layer), a deciding frame not whole, a confirming one not whole, then two whole
        game.screens = {4: [layer, part, layer, part, layer, layer]}
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm", "dismiss"] + WAY[2:])
        self.assertEqual(game.screens[4], [])
        game = ChoiceGame()  # never whole: no dismiss
        game.screens = {4: [layer] + [part] * 60}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])
        self.assertTrue(game.screens[4])
        game = ChoiceGame()  # no layer text at all on a tap frame: another screen, stops at once
        blank = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
        game.screens = {4: [layer, blank] + [layer] * 4}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(len(game.screens[4]), 4)
        game = ChoiceGame()  # the whole layer with something at the point: no flicker, stops at once
        screen, frame, recognize = layer
        busy = (screen, frame, lambda node, override=None: result([row("前往", [600, 600, 60, 30])])
                if node == actions.PAGE_TITLE else recognize(node, override))
        game.screens = {4: [layer, busy] + [layer] * 4}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])
        self.assertEqual(len(game.screens[4]), 4)


if __name__ == "__main__":
    unittest.main()

"""Android 每周免费礼包 (agent/android/shop.py, pages.swipe_on_page) offline: the run over the scripted shop (sold-out weeks,
the stops), game 3.0's way in (dimmed HUD, loading, the column swiped to 甄选礼包), the shortcut and the way back to the
HUD.
python/python.exe -B scripts/test_android_weekly_flow.py

Split by test class from test_android_weekly.py (refactor lead 124); the scripted shop is in
android_test_support/weekly.py, the few cases and helpers these files share in weekly_parts.py.
"""
from __future__ import annotations

import itertools
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
# The entry test imports the gameplay action (agent registration imports maa); Windows CI's embedded Python has the
# maa package without its bin folder, so the runtime is taken from ./maafw, as in test_android_backend.py.
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402
from android import actions, pages, shop  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.weekly import (BACK_BOX, HUD, MISS, SHOP, TAB_BOX, Game, column_frame, gift,  # noqa: E402
                                         list_frame, play, result, row, sold_out_week, unknown_frame)
from android_test_support.weekly_parts import ALL_VISIBLE, QUIT, column_swipes, stop_diagnostics  # noqa: E402


# A popup's close mark on an otherwise unrecognised frame (e.g. an unseen dialog over the shop).
POPUP = unknown_frame({actions.MODAL_CLOSE: result([row("", [929, 177, 36, 36])])})
# Something recognised on an otherwise unrecognised frame (an unseen page's back arrow, the duck), or a check that
# could not run there: not a screen in transition (pages.nothing_recognised), so not waited through.
BACK_ONLY = unknown_frame({actions.BACK_ARROW: result([row("", BACK_BOX)])})
DUCK_ONLY = unknown_frame({actions.HUD_DUCK: result([row("", [30, 18, 54, 54])])})
CHECK_FAILED = unknown_frame({actions.QUIT_TITLE: None})


class FlowTests(unittest.TestCase):
    def test_a_sold_out_week_is_read_to_the_end_and_left_by_the_back_arrow(self):
        game = Game()
        outcome, rt = play(game)
        self.assertTrue(outcome)
        swipes = [t for t in game.touches if t != "tab" and t != "back"]
        self.assertEqual(game.touches[0], "tab")  # the left tab list is never swiped (3.0 safe-stop)
        self.assertEqual(game.touches[-1], "back")
        for touch in swipes:
            _kind, begin, end, ms = touch
            self.assertEqual((begin[1] - end[1], ms), (shop.SWIPE_DISTANCE, shop.SWIPE_MS))
            self.assertEqual(begin[0], end[0])
        self.assertEqual(game.offset, game.end)
        for name in shop.GIFTS:
            self.assertIn(f"每周免费礼包：「{name}」本周已领取（已售罄，本周限购 0/1）。", rt.logs)
        moved = [line for line in rt.logs if "次滑动礼包列表" in line]
        self.assertEqual(len(moved), game.swipes)  # the movement is logged after every list swipe
        self.assertIn("列表移动 300 像素", moved[0])
        self.assertEqual(rt.diagnostic.call_args_list, [])  # no failure evidence on a run that goes well
        (name, _frame), = [c.args for c in rt.kept.call_args_list]  # the frame before the first list swipe is kept
        self.assertEqual(name, "before_first_swipe")
        self.assertEqual(game.shortcuts, 1)
        self.assertEqual(rt.key.call_count, 0)  # never the named action, which would cancel a quit dialog

    def test_the_counter_alone_or_the_pill_alone_means_sold_out(self):
        gifts = sold_out_week()
        gifts["虹迹赠礼"] = gift(1200, 839, pill=False, counter="本周限购0/1")
        gifts["星实置业之礼"] = gift(2017, 377, pill=True, counter="")
        outcome, rt = play(Game(gifts))
        self.assertTrue(outcome)
        self.assertIn("每周免费礼包：「星实置业之礼」本周已领取（已售罄，限购数没读出）。", rt.logs)

    def test_a_card_that_cannot_be_read_stops_with_nothing_more_sent(self):
        for changed, words in ((gift(1200, 839, pill=False, counter=""), "认不出是否已售罄"),
                               (gift(1200, 839, band="8060", pill=False, counter="本周限购1/1"), "价格栏不是「免费」"),
                               (gift(1200, 839, band="免费 ¥6"), "价格栏不是「免费」")):
            with self.subTest(changed=changed):
                gifts = sold_out_week()
                gifts["虹迹赠礼"] = changed
                game = Game(gifts)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertNotIn("back", game.touches)
                self.assertTrue(any(words in line for line in rt.logs), rt.logs)
                self.assertEqual(len(stop_diagnostics(rt)), 1)
                # What the band read is in the saved scene only (review d2-mailstart-r2, 4).
                band = changed["band"].replace(" ", "")  # the band is read with its spaces removed
                self.assertFalse(any(f"价格栏「{band}」" in line for line in rt.logs), rt.logs)
                self.assertIn(f"价格栏「{band}」", stop_diagnostics(rt)[0].args[1])

    def test_a_list_that_stops_moving_before_every_gift_was_seen_stops(self):
        game = Game({"虹迹赠礼": gift(1200, 839), "芳馨赠礼": gift(1700, 839)}, end=700)  # 星实置业之礼 missing
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("back", game.touches)
        self.assertTrue(any("连续两次滑不动" in line and "芳馨赠礼" in line and "星实置业之礼" in line
                            for line in rt.logs), rt.logs)
        list_swipes = [t for t in game.touches if isinstance(t, tuple) and t[1][0] >= shop.LIST[0]]
        self.assertNotEqual(list_swipes[-1][1], list_swipes[-2][1])  # the retry starts somewhere else

    def test_the_number_of_swipes_is_bounded(self):
        game = Game(step=40)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, shop.MAX_SWIPES)
        self.assertTrue(any(f"滑了 {shop.MAX_SWIPES} 次" in line for line in rt.logs))

    def test_an_unrecognised_screen_during_the_scan_stops_with_nothing_more_sent(self):
        game = Game(screens={4: [unknown_frame()] * 40})  # after list swipe 2 (shortcut, tab, swipe 1, swipe 2)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 2)
        self.assertNotIn("back", game.touches)
        self.assertEqual(len(stop_diagnostics(rt)), 1)
        self.assertTrue(any("第 2 次滑动礼包列表" in line and "没有停稳" in line for line in rt.logs), rt.logs)

    def test_one_positively_other_frame_after_a_swipe_stops_with_that_frame(self):
        # Review round 1 replay: one quit-dialog frame (or a popup's close mark) right after list swipe 2; the same for
        # an unrecognised frame showing a back arrow or the duck, or one whose checks could not run.
        for label, other in (("quit", QUIT), ("popup", POPUP), ("back arrow", BACK_ONLY), ("duck", DUCK_ONLY),
                             ("check failed", CHECK_FAILED)):
            with self.subTest(kind=label):
                game = Game(screens={4: [other]})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.swipes, 2)
                self.assertNotIn("back", game.touches)
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], other[1])
                self.assertTrue(any("不该出现的画面" in line for line in rt.logs), rt.logs)

    def test_one_frame_not_recognised_yet_is_waited_through(self):
        # Nothing recognisable (no page, dialog or popup mark) for one frame: only that is forgiven, briefly.
        game = Game(screens={4: [unknown_frame()]})
        outcome, rt = play(game)
        self.assertTrue(outcome)
        self.assertEqual(stop_diagnostics(rt), [])

    def test_a_mismatch_on_a_swipe_frame_stops_with_that_frame(self):
        # The confirming frame of list swipe 2 shows another 商城 tab: no retry, that frame saved.
        game = Game()
        unselected = (SHOP, list_frame(300, selected=False), game.recognize)
        settle = [(SHOP, list_frame(300), game.recognize)] * 2
        game.screens = {3: settle + [(SHOP, list_frame(300), game.recognize), unselected]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 1)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], unselected[1])

    def test_a_forbidden_word_on_a_swipe_confirming_frame_saves_that_frame(self):
        # Review round 2 finding 4: the refusal carries its frame; not the next clean one.
        game = Game()
        settle = [(SHOP, list_frame(300), game.recognize)] * 3  # settled (two frames), the deciding frame
        image = list_frame(300)
        words = lambda node, override=None: result([row("购买", [shop.LIST[0], 120, shop.LIST[2], 580])]) \
            if node == pages.FORBIDDEN else game.recognize(node, override)  # noqa: E731
        game.screens = {3: settle + [(SHOP, image, words)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 1)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], image)

    def test_leaving_needs_the_gifts_tab_still_selected(self):
        game = Game(ALL_VISIBLE)
        gifts = (SHOP, list_frame(0), game.recognize)
        unselected = (SHOP, list_frame(0, selected=False), game.recognize)
        # Settled after the tab tap and again for the scan (two frames each), then another tab before leaving.
        game.screens = {2: [gifts] * 4 + [unselected]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("back", game.touches)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], unselected[1])
        self.assertTrue(any("离开之前确认商城" in line for line in rt.logs), rt.logs)

    def test_a_mismatch_on_a_back_arrow_tap_frame_stops_with_that_frame(self):
        # The confirming frame of the back-arrow tap shows another 商城 tab: no second attempt, that frame saved.
        game = Game(ALL_VISIBLE)
        gifts = (SHOP, list_frame(0), game.recognize)
        unselected = (SHOP, list_frame(0, selected=False), game.recognize)
        game.screens = {2: [gifts] * 6 + [unselected]}  # settled twice, the check before leaving, the deciding frame
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches.count("back"), 0)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], unselected[1])
        self.assertTrue(any("离开商城时" in line for line in rt.logs), rt.logs)

    def test_a_mismatch_on_a_tab_tap_frame_stops_with_that_frame(self):
        # After the shortcut: the tab is unselected on the frame waited for and on the deciding frame, but already
        # selected on the confirming frame. No second attempt (retry=False), that frame saved.
        game = Game()
        left = (SHOP, list_frame(0, selected=False), game.recognize)
        selected = (SHOP, list_frame(0), game.recognize)
        game.screens = {1: [left, left, left, selected]}  # settled (two), the deciding frame, the confirming one
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))  # the shortcut only: no tab tap, nothing after it
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], selected[1])

    def test_a_merged_price_box_by_the_gifts_tab_refuses_the_tab_tap(self):
        # Codex sync review round 2, finding 2: OCR reads the first card's 「100」 (centred at x 235) and the next
        # card's 「200」 as one box. Banded from that box's centre, the zone started at x 185 and the tab at (129,348)
        # (2.11's tab list; the label now sits in the 3.0 rail, TAB_BOX, still inside the first card's band)
        # was tapped; now the tab's label lies in the first card's band on the deciding frame: nothing but the
        # shortcut is sent, that frame saved.
        for label, prices in (("merged", [row("100 200", [225, 340, 240, 20])]),
                              ("separate", [row("100", [225, 340, 20, 20]), row("200", [445, 340, 20, 20])])):
            with self.subTest(label):
                game = Game(prices=prices)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertEqual(saved.kwargs["image"].shape, (720, 1280, 3))

    def test_a_price_by_the_back_arrow_refuses_the_way_back_on_either_frame(self):
        # Codex sync review round 2, finding 2: a recognised currency price 「100」 at [170,86,40,20] bands the back
        # arrow (centre (56,41)). The way back after the scan refuses it on the deciding frame and on the confirming
        # frame alone, with that frame saved and a reason; a price check that could not run refuses too.
        price = row("100", [170, 86, 40, 20])
        self.assertTrue(any(shop._overlaps([56, 41, 1, 1], zone)
                            for zone in shop.price_zones(lambda node, override=None: result([price]))))
        for label, where, reason in (("deciding", "all", shop.ARROW_IN_PRICE_ZONE),
                                     ("confirming", "confirming", shop.ARROW_IN_PRICE_ZONE),
                                     ("unread", "unread", shop.ARROW_PRICES_UNREAD)):
            with self.subTest(label):
                game = Game(ALL_VISIBLE)
                gifts = (SHOP, list_frame(0), game.recognize)

                def priced(node, override=None, unread=where == "unread"):
                    if node == shop.PRICE_GUARD:
                        return None if unread else result([price])
                    return game.recognize(node, override)
                last = (SHOP, list_frame(0), priced)
                if where == "all":
                    game.prices = [price]  # clear of the tab's label: only the arrow is in a zone
                    game.screens = {}
                else:  # settled twice, the check before leaving, the deciding frame, then the confirming frame
                    game.screens = {2: [gifts] * 6 + [last]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["tab"])
                saved, = stop_diagnostics(rt)
                self.assertEqual(saved.args[1], reason)
                if where != "all":
                    self.assertIs(saved.kwargs["image"], last[1])
                self.assertTrue(any(reason in line for line in rt.logs), rt.logs)

    def test_a_card_read_that_stops_saves_the_frame_it_was_read_on(self):
        game = Game(ALL_VISIBLE)
        frames = [(SHOP, list_frame(0), game.recognize) for _ in range(4)]
        game.screens = {2: list(frames)}
        with patch.object(shop, "read_gifts", side_effect=shop.Stop("同一张画面上同一个礼包的名字出现了两次")):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("back", game.touches)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], frames[3][1])  # the scan's settled frame, the one read

    def test_an_unexpected_frame_after_the_back_arrow_is_saved(self):
        game = Game()
        game.screens = {}
        outcome, rt = play(game)  # the plain run, to count its touches
        count = len(game.touches) + game.shortcuts
        game = Game(screens={count: [POPUP]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "back")
        names = [c.args[0] for c in rt.diagnostic.call_args_list]
        self.assertEqual(names, ["android_weekly_stop_0"])
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], POPUP[1])

    def test_an_absent_gifts_tab_on_a_column_without_dark_gaps_sends_nothing_more(self):
        # 甄选礼包 out of view on a left list that is not game 3.0's dark column (2.11's beige list): no gap passes
        # gap_clear, so the list is not swiped (the 2.x client's (130,600)->(130,250) is gone); only the shortcut.
        game = Game(opening="event")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        saved, = stop_diagnostics(rt)
        self.assertIn("暗色空隙", saved.args[1])
        self.assertIn("没有滑动", saved.args[1])
        self.assertEqual(saved.kwargs["image"].shape, (720, 1280, 3))
        self.assertTrue(any("暗色空隙" in line for line in rt.logs), rt.logs)

    def test_a_tab_recognition_that_could_not_run_allows_no_sidebar_swipe(self):
        game = Game(tab_error=True)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        self.assertEqual(len(stop_diagnostics(rt)), 1)  # waited through briefly as not recognised yet, then stopped

    def test_no_safe_place_to_start_a_swipe_sends_nothing(self):
        # A forbidden word next to every candidate column: the list is not swiped at all.
        words = [row("购买", [shop.LIST[0], 120, shop.LIST[2], 580])]  # clear of the shortcut, the tab and the left list
        game = Game(forbidden=words)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 0)
        self.assertTrue(any("找不到可以安全开始滑动的空白处" in line for line in rt.logs))

    def test_a_modal_at_the_start_sends_nothing(self):
        modal = Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励")
        game = Game(start="modal")
        image = np.zeros((720, 1280, 3), np.uint8)
        game.screen_now = lambda rt: (modal, image, game.recognize)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        saved, = rt.diagnostic.call_args_list  # the screen it would not start from
        self.assertEqual(saved.args[0], "android_weekly_start")
        self.assertIs(saved.kwargs["image"], image)

    def test_the_tab_already_selected_is_not_tapped_again(self):
        game = Game(start="hud")
        game.key = lambda name: setattr(game, "where", "gifts") or True
        outcome, _rt = play(game)
        self.assertTrue(outcome)
        self.assertNotIn("tab", game.touches)
        self.assertFalse(any(t[1][0] < shop.LIST[0] for t in game.touches if isinstance(t, tuple)))


# A dimmed HUD (pages.fading: the duck matched but not lit, nothing else) and the HUD itself, as game 3.0 shows them
# right after the 商城 shortcut tap (session 2: dimmed at +0.6 s, the loading picture at +3 s, the shop at +13 s).
DIMMED = DUCK_ONLY
LOADING = unknown_frame()  # nothing at all recognised on the loading picture (session 2's frame at +3 s)


class OpeningTests(unittest.TestCase):
    """Game 3.0's way into 甄选礼包: the dimmed HUD and the loading screen waited through, the left column swiped on
    its dark gaps until 甄选礼包 can be tapped. Each scripted frame is requested 0.25 s after the previous one."""

    def hud(self):
        return HUD, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS

    def test_the_dimmed_hud_and_the_loading_screen_are_waited_through_then_the_column_is_swiped(self):
        game = Game(opening="column")
        # HUD 0.5 s, dimmed 1 s, loading 10 s, all after the shortcut (then the shop as the state shows it).
        game.screens = {1: [self.hud()] * 2 + [DIMMED] * 4 + [LOADING] * 40}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        (_kind, begin, end, ms), = column_swipes(game)
        self.assertEqual((begin, end, ms), ((shop.COLUMN_X, 543), (shop.COLUMN_X, 361), shop.COLUMN_SWIPE_MS))
        self.assertEqual(game.touches[1], "tab")  # tapped once 甄选礼包 was in reach, after the one column swipe
        self.assertEqual(game.touches[-1], "back")
        self.assertIn("每周免费礼包：第 1 次滑动商城左栏 (60, 543)→(60, 361)，左栏移动 200 像素。", rt.logs)
        self.assertEqual(rt.diagnostic.call_args_list, [])
        self.assertEqual([c.args[0] for c in rt.kept.call_args_list][:1], ["before_first_column_swipe"])

    def test_a_loading_screen_longer_than_the_allowance_stops_with_that_frame(self):
        game = Game(opening="column")
        frames = [unknown_frame() for _ in range(80)]  # 20 s of frames on which nothing is recognised
        game.screens = {1: list(frames)}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        saved, = stop_diagnostics(rt)
        self.assertIn("加载太久", saved.args[1])
        index = next(i for i, shown in enumerate(frames) if shown[1] is saved.kwargs["image"])
        self.assertTrue(shop.LOADING_WAIT <= (index + 1) * .25 <= shop.LOADING_WAIT + 1, index)

    def test_a_dimmed_or_unchanged_hud_past_the_fade_allowance_stops(self):
        dimmed = lambda: unknown_frame({actions.HUD_DUCK: result([row("", [30, 18, 54, 54])])})  # noqa: E731
        for label, shown, words in (("dimmed", dimmed, "不该出现的画面"), ("hud", self.hud, "仍然没有离开")):
            with self.subTest(label):
                game = Game(opening="column")
                frames = [shown() for _ in range(30)]
                game.screens = {1: list(frames)}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertIn(words, saved.args[1])
                index = next(i for i, f in enumerate(frames) if f[1] is saved.kwargs["image"])
                self.assertTrue(shop.OPENING_FADE <= (index + 1) * .25 <= shop.OPENING_FADE + 1, index)

    def test_a_page_fading_in_after_the_loading_is_waited_through(self):
        # A dimmed back arrow alone (a page fading in, pages.fading) at +10 s: waited through within LOADING_WAIT.
        game = Game(opening="column")
        game.screens = {1: [LOADING] * 38 + [BACK_ONLY] * 2}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        game = Game(opening="column")
        game.screens = {1: [LOADING] * 10 + [BACK_ONLY] * 70}  # still fading past LOADING_WAIT: stops
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], BACK_ONLY[1])

    def test_a_positively_other_screen_while_loading_stops_at_once(self):
        lit_arrow = unknown_frame({actions.BACK_ARROW: result([row("", BACK_BOX)]),
                                   actions.BACK_ARROW_LIT: result([row("", BACK_BOX)])})
        for label, other in (("quit", QUIT), ("popup", POPUP), ("lit back arrow", lit_arrow),
                             ("check failed", CHECK_FAILED),
                             ("another page", (Screen("page", {"back": BACK_BOX}, title="奇迹之旅"),
                                               np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS))):
            with self.subTest(label):
                game = Game(opening="column")
                game.screens = {1: [LOADING] * 8 + [other]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], other[1])
        # The HUD, lit or dimmed, after OPENING_FADE, between loading frames: positively something else.
        for shown in (DIMMED, self.hud()):
            game = Game(opening="column")
            game.screens = {1: [LOADING] * 20 + [shown]}
            outcome, rt = play(game)
            self.assertFalse(outcome)
            self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], shown[1])

    def test_the_column_swipes_are_bounded(self):
        # The column moves 20 px a stroke: 甄选礼包 never comes into reach within MAX_COLUMN_SWIPES strokes.
        game = Game(opening="column", column_step=20)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(column_swipes(game)), shop.MAX_COLUMN_SWIPES)
        self.assertNotIn("tab", game.touches)
        saved, = stop_diagnostics(rt)
        self.assertIn(f"滑了 {shop.MAX_COLUMN_SWIPES} 次", saved.args[1])
        for _kind, begin, end, ms in column_swipes(game):
            stroke = begin[1] - end[1]
            self.assertTrue(any(abs(stroke - s) <= shop.COLUMN_STROKE_SLACK for s in shop.COLUMN_STROKES), stroke)
            self.assertEqual(ms, shop.COLUMN_SWIPE_MS)

    def test_a_column_that_does_not_move_stops_after_two_strokes(self):
        game = Game(opening="column", column_end=0)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(column_swipes(game)), 2)
        saved, = stop_diagnostics(rt)
        self.assertIn("连续两次滑不动", saved.args[1])
        self.assertEqual(sum("左栏没有移动" in line for line in rt.logs), 2)

    def test_a_tab_below_the_tap_zone_is_brought_up_first(self):
        # One stroke brings 甄选礼包 to y 650-676: read, but below TAB_TAP_ZONE, so a second stroke, then the tap.
        game = Game(opening="column", column_step=100)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(len(column_swipes(game)), 2)
        self.assertEqual(game.touches[2], "tab")

    def test_a_label_in_the_gap_on_a_swipe_frame_stops_with_that_frame(self):
        # The column settled, then from the confirming swipe frame on a bright line crosses the begin's gap and stays:
        # decided again within the settle wait (2026-12-10, the sparkle ruling), then no swipe, that frame saved.
        game = Game(opening="column")
        image = column_frame(0)
        image[538:548, 30:100] = 220
        settled = [(SHOP, column_frame(0), game.recognize)] * 3  # two to settle, then the deciding frame
        game.screens = {1: settled + [(SHOP, image, game.recognize)] * 80}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], image)

    def test_a_forbidden_word_by_a_column_point_refuses(self):
        # A forbidden word within the margin of every gap: no stroke fits, nothing sent.
        words = [row("购买", [95, 100, 10, 520])]
        game = Game(opening="column", forbidden=words)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("暗色空隙", stop_diagnostics(rt)[0].args[1])

    def test_the_label_read_twice_stops(self):
        game = Game(opening="column", column_step=200)
        original = game.recognize

        def twice(node, override=None):
            if node == shop.GIFTS_TAB and game.column_swipes:
                return result([row("甄选礼包", game.column_tab()), row("甄选礼包", [300, 200, 80, 26])])
            return original(node, override)
        game.recognize = twice
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("tab", game.touches)
        self.assertIn("不该出现的画面", stop_diagnostics(rt)[0].args[1])  # read twice: positively not the expected

    def test_a_tab_that_turns_selected_after_a_column_swipe_stops(self):
        game = Game(opening="column")
        original = game.screen_now

        def screen_now(rt):
            screen, frame, recognize = original(rt)
            if game.where == "column" and game.column_swipes:
                frame = column_frame(game.column, selected="甄选礼包")
            return screen, frame, recognize
        game.screen_now = screen_now
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("tab", game.touches)
        self.assertIn("成了选中的页签", stop_diagnostics(rt)[0].args[1])


class EntryRecoveryTests(unittest.TestCase):
    """The way into the shop (review round 2): the HUD shortcut only from the HUD, one attempt; the way back to the
    HUD before the task taps each back arrow once and waits for the page to go."""

    def hud(self, game, recognize=None, image=None):
        return HUD, np.zeros((720, 1280, 3), np.uint8) if image is None else image, recognize or game.recognize

    def test_the_shortcut_never_cancels_a_quit_dialog_or_passes_a_modal(self):
        modal = (Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"), np.full((720, 1280, 3), 9, np.uint8),
                 lambda node, override=None: MISS)
        for label, frames in (("quit on the deciding frame", lambda g: [self.hud(g), QUIT]),
                              ("quit on the confirming frame", lambda g: [self.hud(g), self.hud(g), QUIT]),
                              ("modal on the confirming frame", lambda g: [self.hud(g), self.hud(g), modal])):
            with self.subTest(label):
                game = Game()
                shown = frames(game)
                game.screens = {0: list(shown)}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 0))  # neither 取消 nor the shortcut
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], shown[-1][1])

    def test_a_forbidden_word_by_the_shortcut_saves_the_refusing_frame(self):
        game = Game()
        image = np.full((720, 1280, 3), 5, np.uint8)
        words = lambda node, override=None: result([row("购买", [640, 70, 40, 20])]) \
            if node == pages.FORBIDDEN else game.recognize(node, override)  # noqa: E731
        game.screens = {0: [self.hud(game), self.hud(game), self.hud(game, words, image)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.shortcuts, 0)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], image)

    def test_a_restart_in_the_open_shop_taps_back_once_then_runs(self):
        game = Game(start="gifts")
        outcome, rt = play(game)
        self.assertTrue(outcome)
        self.assertEqual(game.touches[0], "back")
        self.assertEqual(game.touches.count("back"), 2)  # the recovery and the way back after the scan
        self.assertEqual(game.shortcuts, 1)

    def test_a_shop_still_showing_after_its_back_arrow_is_not_tapped_again(self):
        # Review round 2 replay: the first back arrow did not take (yet); the next check still sees the shop.
        game = Game(start="gifts")
        still = [(SHOP, list_frame(0), game.recognize) for _ in range(60)]
        game.screens = {1: list(still)}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["back"])
        saved, = rt.diagnostic.call_args_list
        self.assertEqual(saved.args[0], "android_weekly_start")
        self.assertTrue(any(saved.kwargs["image"] is frame[1] for frame in still))

    def test_a_modal_on_a_back_arrow_tap_frame_stops_with_that_frame(self):
        game = Game(start="gifts")
        modal = (Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"), np.full((720, 1280, 3), 9, np.uint8),
                 lambda node, override=None: MISS)
        shop_frame = (SHOP, list_frame(0), game.recognize)
        game.screens = {0: [shop_frame, shop_frame, modal]}  # to_hud's look, the deciding frame, the confirming one
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        saved, = rt.diagnostic.call_args_list
        self.assertEqual(saved.args[0], "android_weekly_start")
        self.assertIs(saved.kwargs["image"], modal[1])

    def test_a_price_by_the_back_arrow_refuses_the_recovery_tap_on_either_frame(self):
        # Codex sync review round 2, finding 2: from an already-open shop, the recovery back arrow is refused when a
        # recognised price 「100」 at [170,86,40,20] bands it (centre (56,41)), on the deciding frame or on the
        # confirming frame alone, and when the price check could not run: nothing is sent, that frame saved.
        price = row("100", [170, 86, 40, 20])
        for label, where, reason in (("deciding", "all", shop.ARROW_IN_PRICE_ZONE),
                                     ("confirming", "confirming", shop.ARROW_IN_PRICE_ZONE),
                                     ("unread", "unread", shop.ARROW_PRICES_UNREAD)):
            with self.subTest(label):
                game = Game(start="gifts")
                shop_frame = (SHOP, list_frame(0), game.recognize)

                def priced(node, override=None, unread=where == "unread"):
                    if node == shop.PRICE_GUARD:
                        return None if unread else result([price])
                    return game.recognize(node, override)
                last = (SHOP, list_frame(0), priced)
                if where == "all":
                    game.prices = [price]
                else:  # to_hud's look, the deciding frame, the confirming one
                    game.screens = {0: [shop_frame, shop_frame, last]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 0))
                saved, = stop_diagnostics(rt)
                self.assertEqual(saved.args[1], reason)
                if where != "all":
                    self.assertIs(saved.kwargs["image"], last[1])
        # Every page's back arrow is checked against prices, whatever its title reads (a misread 商城 included);
        # an unreadable price check stops on any page.
        failed = lambda node, override=None: None  # noqa: E731
        for title in ("邮件 7/300", "商 城", "商域", "·商城", ""):
            with self.assertRaises(shop.Stop):
                shop.recovery_arrow_clear(title, None, failed)

    def test_without_single_to_hud_keeps_its_old_behaviour(self):
        # The default (the mailbox): back arrows with the retrying tap, no wait for the page to go; the page is left
        # by its whole observed title (exact, whitespace aside) and named without it in messages.
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True))
        frames = iter([(SHOP, "a", None), (HUD, "b", None)])
        with patch.object(pages, "screen_now", side_effect=lambda rt: next(frames)), \
                patch.object(pages, "tap_on_page", return_value=True) as tap, \
                patch.object(pages, "left_page") as left:
            self.assertTrue(pages.to_hud(rt))
        tap.assert_called_once_with(rt, "商城", actions.BACK_ARROW, retry=True, exact=True, place=pages.LEAVING)
        left.assert_not_called()


class ToHudSingleTests(unittest.TestCase):
    """pages.to_hud(single=True) on a scripted stack of screens (review round 3)."""

    @staticmethod
    def page(title):
        return Screen("page", {"back": BACK_BOX}, title=title)

    def run_stack(self, stack, inserts=None, attempts=4):
        """``stack``: screens from the top (shown) down; a back-arrow tap pops the top one. ``inserts``: frames shown
        instead, keyed by the number of taps sent (one per capture)."""
        stack, inserts, sent, rejected = list(stack), dict(inserts or {}), [], []
        images = {}

        def recognize(node, override=None):
            return result([row("", BACK_BOX)]) if node == actions.BACK_ARROW else MISS

        def screen_now(rt):
            if inserts.get(len(sent)):
                return inserts[len(sent)].pop(0)
            top = stack[0]
            image = images.setdefault(id(top), np.full((720, 1280, 3), len(images) + 1, np.uint8))
            return top, image, recognize

        def action(name, target=None, source_frame=None, **fields):
            assert name == "Click" and target == BACK_BOX and source_frame is not None
            sent.append(stack[0].title)
            stack.pop(0)
            return True
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=action)
        with patch.object(pages, "screen_now", side_effect=screen_now), \
                patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
            outcome = pages.to_hud(rt, attempts, rejected=lambda frame, reason: rejected.append((frame, reason)),
                                   single=True)
        return outcome, sent, rejected

    def test_reaching_the_hud_after_the_last_allowed_back_arrow_is_success(self):
        stack = [self.page(t) for t in ("一", "二", "三", "四")] + [HUD]
        outcome, sent, rejected = self.run_stack(stack, attempts=4)
        self.assertTrue(outcome)
        self.assertEqual(sent, ["一", "二", "三", "四"])
        self.assertEqual(rejected, [])

    def test_a_dialog_or_popup_after_a_back_arrow_stops_with_that_frame(self):
        modal = (Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"), np.full((720, 1280, 3), 9, np.uint8),
                 lambda node, override=None: MISS)
        for label, other in (("quit", QUIT), ("modal", modal), ("popup", POPUP)):
            with self.subTest(label):
                # Review round 3 replay: one Back, the dialog for one poll, then the same page again.
                shop_page = self.page("商城")
                again = (shop_page, np.full((720, 1280, 3), 4, np.uint8),
                         lambda node, override=None: result([row("", BACK_BOX)])
                         if node == actions.BACK_ARROW else MISS)
                outcome, sent, rejected = self.run_stack([shop_page, shop_page, HUD], {1: [other] + [again] * 10})
                self.assertFalse(outcome)
                self.assertEqual(sent, ["商城"])  # never a second Back
                (frame, _reason), = rejected
                self.assertIs(frame, other[1])

    def test_titles_must_match_exactly(self):
        # Review round 3 replay: the look sees 美鸭梨, the tap frames show 美鸭梨挖掘 (the same prefix): no tap.
        dig = (self.page("美鸭梨挖掘"), np.full((720, 1280, 3), 6, np.uint8),
               lambda node, override=None: result([row("", BACK_BOX)]) if node == actions.BACK_ARROW else MISS)
        outcome, sent, rejected = self.run_stack([self.page("美鸭梨"), HUD], {0: [(self.page("美鸭梨"), np.zeros(
            (720, 1280, 3), np.uint8), dig[2]), dig, dig, dig]})
        self.assertFalse(outcome)
        self.assertEqual(sent, [])
        (frame, _reason), = rejected
        self.assertIs(frame, dig[1])

    def test_the_wait_is_for_the_page_that_was_tapped(self):
        # 美鸭梨挖掘 tapped (its exact title on both tap frames), still showing afterwards: not "another page".
        stack = [self.page("美鸭梨挖掘"), HUD]
        dig = stack[0]
        outcome, sent, rejected = self.run_stack(stack, {1: [(dig, np.full((720, 1280, 3), 6, np.uint8),
                                                              lambda node, override=None: MISS)] * 40})
        self.assertFalse(outcome)
        self.assertEqual(sent, ["美鸭梨挖掘"])
        self.assertEqual(len(rejected), 1)
        self.assertIn("一直没有离开", rejected[0][1])


class TabTests(unittest.TestCase):
    def test_a_recognition_that_could_not_run_is_not_an_absent_tab(self):
        frame = list_frame(0)
        self.assertIsNone(shop.tab_state(frame, lambda node, override=None: None))
        self.assertEqual(shop.tab_state(frame, lambda node, override=None: MISS), "absent")
        found = lambda node, override=None: result([row("甄选礼包", TAB_BOX)])  # noqa: E731
        self.assertEqual(shop.tab_state(frame, found), "selected")
        self.assertEqual(shop.tab_state(list_frame(0, selected=False), found), "unselected")
        # Only a completed recognition without the label lets the sidebar be swiped.
        self.assertEqual(shop.shop_view(SHOP, frame, lambda node, override=None: None), "pending")
        self.assertEqual(shop.shop_view(SHOP, frame, lambda node, override=None: MISS), "absent")
        self.assertEqual(shop.shop_view(*QUIT), "other")
        self.assertEqual(shop.shop_view(*POPUP), "other")
        self.assertEqual(shop.shop_view(*unknown_frame()), "pending")
        for other in (BACK_ONLY, DUCK_ONLY, CHECK_FAILED):
            self.assertEqual(shop.shop_view(*other), "other")
        self.assertEqual(shop.shop_view(Screen("page", {"back": BACK_BOX}, title="奇迹之旅"), frame,
                                        lambda node, override=None: MISS), "other")


if __name__ == "__main__":
    unittest.main()

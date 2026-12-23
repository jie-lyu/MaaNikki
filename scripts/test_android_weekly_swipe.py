"""Android 每周免费礼包 (agent/android/shop.py, pages.swipe_on_page) offline: the swipe begin and end points (gaps, price
bands), pages.swipe_on_page, the review round 1 refusals and the resource nodes.
python/python.exe -B scripts/test_android_weekly_swipe.py

Split by test class from test_android_weekly.py (refactor lead 124); the scripted shop is in
android_test_support/weekly.py, the few cases and helpers these files share in weekly_parts.py.
"""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import re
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
from android_test_support.overlay import overlay_task  # noqa: E402
from android_test_support.weekly import (BACKGROUND, BACK_BOX, COLUMN_DARK, HUD, MISS, SHOP, TAB_BOX,  # noqa: E402
                                         Game, column_boxes, column_frame, column_top, list_frame, play,
                                         result, row)
from android_test_support.weekly_parts import stop_diagnostics  # noqa: E402


class ReviewRound1Tests(unittest.TestCase):
    """Codex weekly review round 1 (e9db212e): its fake-recognition paths, now refused with nothing more sent."""

    def test_a_failed_tab_read_on_a_swipe_frame_refuses_the_column_swipe(self):
        # Finding 1: the opening establishes 甄选礼包 absent; a tab read that fails on the deciding or the confirming
        # swipe frame is no state at all (never None == None): no swipe, that frame saved.
        for label, at in (("deciding", 2), ("confirming", 3)):
            with self.subTest(label):
                game = Game(opening="column")

                def failing(node, override=None):
                    return None if node == shop.GIFTS_TAB else game.recognize(node, override)
                frames = [(SHOP, column_frame(0), game.recognize) for _ in range(at)]
                bad = (SHOP, column_frame(0), failing)
                game.screens = {1: frames + [bad]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], bad[1])

    def test_a_label_outside_the_rail_is_never_tapped(self):
        # Finding 2: a single 甄选礼包 read in the merchandise area (x 150-238) with a price lower on its card.
        game = Game(opening="column", prices=[row("¥68", [170, 420, 40, 20])])
        original = game.recognize

        def merchandise(node, override=None):
            if node == shop.GIFTS_TAB:
                return result([row("甄选礼包", [150, 300, 88, 26])])
            return original(node, override)
        game.recognize = merchandise
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("不在商城左栏里", stop_diagnostics(rt)[0].args[1])
        self.assertFalse(shop.tab_reachable([150, 300, 88, 26]))
        self.assertFalse(shop.in_rail([100, 300, 40, 26]))
        self.assertTrue(shop.tab_reachable([30, 300, 80, 26]))

    def test_a_title_that_only_starts_with_the_shop_s_is_another_page(self):
        # Finding 3: 「商城充值」 (a test input, not a known game title) is not the shop, in the opening wait and on a
        # confirming swipe frame.
        other = Screen("page", {"back": BACK_BOX}, title="商城充值")
        game = Game(opening="column")
        image = column_frame(0)
        game.screens = {1: [(other, image, game.recognize)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], image)
        game = Game(opening="column")
        image = column_frame(0)
        game.screens = {1: [(SHOP, column_frame(0), game.recognize)] * 3 + [(other, image, game.recognize)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], image)
        self.assertTrue(shop.shop_view(Screen("page", {"back": BACK_BOX}, title="商 城"), column_frame(0),
                                       lambda node, override=None: MISS) == "absent")

    def test_dark_artwork_without_a_rail_is_never_swiped(self):
        # Finding 4: the 商城 page, nothing read in the column, flat dark areas and a price between them.
        game = Game(opening="column", prices=[row("100", [150, 440, 30, 16])])
        original = game.recognize
        game.recognize = lambda node, override=None: MISS if node == shop.COLUMN_TEXT else original(node, override)
        frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
        game.screen_now = lambda rt: (SHOP, frame, game.recognize) if game.where == "column" \
            else Game.screen_now(game, rt)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("暗色空隙", stop_diagnostics(rt)[0].args[1])

    def test_nothing_requested_after_the_deadline_is_accepted(self):
        # Round 1's record: two equal shop frames requested at 17.75 s and 18 s do not end the opening (the column
        # changes on every frame before them), and frames voided by focus changes stop at the deadline too.
        game = Game(opening="column")
        a, b = column_frame(0), column_frame(40)
        frames = [(SHOP, a if k % 2 else b, game.recognize) for k in range(1, 72)]  # 0.25 s apart, until 17.75 s
        game.screens = {1: frames + [(SHOP, a, game.recognize)] * 3}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("超时", stop_diagnostics(rt)[0].args[1])
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=False), pause=Mock())
        voided = (SHOP, column_frame(0), MISS)
        with patch.object(pages, "screen_now", return_value=voided), \
                patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
            with self.assertRaises(shop.Stop) as stop:
                shop.watch(rt, "打开商城", shop.SHOP_VIEWS, seconds=5)
        self.assertIn("超时", str(stop.exception))


class GapTests(unittest.TestCase):
    """gap_clear, the start (and end) test of a 3.0 column stroke, on synthetic columns."""

    def texts(self, offset=0):
        return [(text, box) for label, label_box, english in column_boxes(offset)
                for text, box in ((label, label_box), ("[SPRAZS.NEOLE]", english))]

    def test_the_gaps_between_rows_pass_and_nothing_else(self):
        frame, texts = column_frame(0), self.texts()
        self.assertEqual(shop.column_gaps(frame, texts), [543, 452, 361, 270, 179])
        for y in range(95, 660):
            ok = shop.gap_clear(frame, (shop.COLUMN_X, y), texts)
            in_gap = any(0 <= y - (column_top(i, 0) + 63) <= 6 for i in range(5))  # a read label below each
            self.assertEqual(ok, in_gap, y)
        for _label, (x, y, w, h), _english in column_boxes(0):
            self.assertFalse(shop.gap_clear(frame, (60, y + h // 2), texts))  # on a label
            self.assertFalse(shop.gap_clear(frame, (133, y - 2), texts))  # on its red dot
        self.assertFalse(shop.gap_clear(frame, (142, 270), texts))  # on the divider
        self.assertFalse(shop.gap_clear(frame, (60, 270), None))  # the column text could not be read

    def test_a_gap_needs_dark_flat_and_no_text_near(self):
        texts = self.texts()
        for label, paint in (("bright", lambda f: f.__setitem__((slice(250, 290), slice(20, 100)), 120)),
                             ("not flat", lambda f: f.__setitem__((slice(262, 278, 2), slice(30, 90)), 70)),
                             ("text near", lambda f: f.__setitem__((slice(252, 255), slice(40, 80)), 160)),
                             ("specks", lambda f: [f.__setitem__((250 + 3 * i, 20 + 7 * i), 200) for i in range(5)])):
            with self.subTest(label):
                frame = column_frame(0)
                paint(frame)
                self.assertFalse(shop.gap_clear(frame, (60, 270), texts))
        frame = column_frame(0)
        for i in range(shop.GAP_SPECKS):  # a few stars drifting over the column do not count
            frame[250 + 3 * i, 20 + 7 * i] = 200
        self.assertTrue(shop.gap_clear(frame, (60, 270), texts))
        # A text box read within GAP_TEXT_CLEAR of the patch refuses, even where the pixels are dark.
        self.assertFalse(shop.gap_clear(column_frame(0), (60, 270), texts + [("·", [40, 290, 20, 4])]))
        self.assertTrue(shop.gap_clear(column_frame(0), (60, 270), texts + [("·", [40, 293, 20, 4])]))

    def test_a_point_whose_window_leaves_the_column_is_refused(self):
        frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
        rail = [("当季新选", [8, 250, 100, 26]), ("心享好礼", [8, 341, 100, 26])]  # read labels only: dark pixels
        self.assertTrue(shop.gap_clear(frame, (shop.COLUMN_X, 300), rail))
        self.assertTrue(shop.gap_clear(frame, (75, 300), rail))
        for point in ((51, 300), (76, 300)):
            self.assertFalse(shop.gap_clear(frame, point, rail), point)
        for point in ((60, 116), (60, 634)):
            self.assertFalse(shop.gap_clear(frame, point, [("周年盛惠", [8, point[1] - 60, 100, 26]),
                                                           ("臻享累赠", [8, point[1] + 31, 100, 26])]), point)

    def test_a_gap_needs_two_rail_labels_around_it(self):
        # Codex weekly review round 1, finding 4: flat dark artwork with no rail around it is no gap.
        frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
        point = (shop.COLUMN_X, 300)
        for label, rows in (("no text", []),
                            ("one label", [("当季新选", [8, 250, 100, 26])]),
                            ("labels too far apart", [("当季新选", [8, 230, 100, 26]), ("心享好礼", [8, 361, 100, 26])]),
                            ("not labels", [("[SRAO]", [8, 250, 100, 26]), ("8060", [8, 341, 100, 26])]),
                            ("right of the rail", [("当季新选", [60, 250, 100, 26]), ("心享好礼", [60, 341, 100, 26])]),
                            ("both above", [("当季新选", [8, 159, 100, 26]), ("心享好礼", [8, 250, 100, 26])])):
            with self.subTest(label):
                self.assertFalse(shop.gap_clear(frame, point, rows))
        self.assertEqual(shop.column_gaps(frame, []), [])
        self.assertIsNone(shop.choose_column_swipe(frame, lambda node, override=None: MISS))

    def test_the_stroke_prefers_two_row_pitches_and_falls_back_to_one(self):
        recognize = lambda node, override=None: MISS  # noqa: E731
        texts = lambda offset: (lambda node, override=None: result(  # noqa: E731
            row(text, box) for text, box in self.texts(offset)) if node == shop.COLUMN_TEXT else MISS)
        self.assertEqual(shop.choose_column_swipe(column_frame(0), texts(0)), ((60, 543), (60, 361)))
        frame = column_frame(0)
        frame[340:380, 20:100] = 120  # the gap at 361 lost: 543 has no partner two pitches up, 452 has (270)
        self.assertEqual(shop.choose_column_swipe(frame, texts(0)), ((60, 452), (60, 270)))
        frame[160:200, 20:100] = frame[250:290, 20:100] = 120  # 179 and 270 lost too: one pitch from the lowest
        self.assertEqual(shop.choose_column_swipe(frame, texts(0)), ((60, 543), (60, 452)))
        self.assertIsNone(shop.choose_column_swipe(column_frame(0), lambda node, override=None: None))
        self.assertIsNone(shop.choose_column_swipe(np.full((720, 1280, 3), 230, np.uint8), recognize))
        # A price band over the lower gap: the next pair up.
        priced = lambda node, override=None: result([row("100", [150, 535, 30, 16])]) \
            if node == shop.PRICE_GUARD else texts(0)(node, override)  # noqa: E731
        self.assertEqual(shop.choose_column_swipe(column_frame(0), priced), ((60, 452), (60, 270)))

    def test_the_selected_look_is_gold_or_violet(self):
        found = lambda node, override=None: result([row("甄选礼包", [8, 295, 100, 26])])  # noqa: E731
        self.assertEqual(shop.tab_state(column_frame(0), found), "unselected")
        self.assertEqual(shop.tab_state(column_frame(0, selected="当季新选"), found), "selected")
        twice = lambda node, override=None: result([row("甄选礼包", [8, 295, 100, 26]),  # noqa: E731
                                                    row("甄选礼包", [300, 200, 80, 26])])
        self.assertEqual(shop.tab_state(column_frame(0), twice), "twice")
        self.assertIsNone(shop.gifts_tab(twice))
        self.assertEqual(shop.shop_view(SHOP, column_frame(0), twice), "other")
        self.assertTrue(shop.tab_reachable([8, 600, 100, 26]))
        self.assertFalse(shop.tab_reachable([8, 630, 100, 26]))


class SwipePointTests(unittest.TestCase):
    def test_a_price_band_excludes_the_whole_band_and_the_top_button_is_avoided(self):
        frame = list_frame(0)
        # 「免费」 text centred at x 840: a point 60 px right of the text is on the band, so it is excluded.
        prices = shop.price_zones(lambda node, override=None: result([row("免费", [812, 491, 57, 35])]))
        self.assertFalse(shop.points_clear(frame, None, (1060, 640), (900, 500), prices))
        self.assertTrue(shop.points_clear(frame, None, (1060, 640), (1060, 390), prices))
        self.assertFalse(shop.points_clear(frame, None, (1100, 640), (1100, 390), prices))  # 回到顶部
        # Left of the 2.x list edge too (a red dot on a left tab read as 「8」), the whole band is excluded now
        # (safe-stop until the 3.0 re-survey): only a wider no-touch zone.
        left = shop.price_zones(lambda node, override=None: result([row("8", [16, 222, 12, 16])]))
        self.assertTrue(any(shop._overlaps([22 + shop.BAND_HALF_WIDTH, 230, 1, 1], zone) for zone in left))

    def test_every_price_gets_its_whole_band_whatever_its_x(self):
        # Codex sync review round 1, finding 2: upstream's 3.0 PC grid starts at x 140 (2.x: 270). A price centred at
        # x 235 used to protect only its text; its whole card band (and the margin) is a no-touch zone now.
        zones = shop.price_zones(lambda node, override=None: result([row("¥68", [215, 400, 40, 24])]))
        for x in (235 - shop.BAND_HALF_WIDTH, 235 + shop.BAND_HALF_WIDTH, 235 + shop.BAND_HALF_WIDTH + 30):
            self.assertTrue(any(shop._overlaps([x, 412, 1, 1], zone) for zone in zones), x)
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        self.assertFalse(shop.points_clear(frame, None, (330, 412), (330, 300), zones))  # on the band, beyond the text
        for centre in (70, 140, 235, 270, 600):  # the band is the same wherever the price is
            band = shop.price_zones(lambda node, override=None, c=centre: result([row("免费", [c - 20, 300, 40, 24])]))
            # Round 2: from BAND_HALF_WIDTH left of the box's left edge to BAND_HALF_WIDTH right of its right edge.
            self.assertEqual(band[0][2], 40 + 2 * shop.BAND_HALF_WIDTH + 2 * shop.MARGIN, centre)

    def test_the_begin_point_must_be_empty_background(self):
        frame = list_frame(0)
        frame[520:700, 950:1120] = (250, 250, 250)  # a card's white panel over the lower empty column
        recognize = lambda node, override=None: MISS  # noqa: E731
        self.assertFalse(shop.blank(frame, (1060, 640)))
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertTrue(shop.blank(frame, begin) and shop.blank(frame, end))
        self.assertFalse(950 - 30 < begin[0] < 1120 + 30 and begin[1] > 520 - shop.BLANK_HALF, begin)  # not on it
        frame[60:720, 240:1240] = BACKGROUND  # an empty list: the lowest begin right of centre, clear of 回到顶部
        self.assertEqual(shop.choose_swipe(frame, recognize), ((1060, 640), (1060, 390)))
        self.assertEqual(shop.choose_swipe(frame, recognize, avoid=(1060, 640)), ((1000, 640), (1000, 390)))
        # Empty background only near the top (device run 1): the stroke must still end inside the list.
        frame[340:720, 240:1240] = (250, 250, 250)  # the begin's 60 px patch fits only at y 310 and above
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual((begin[1], end[1]), (shop.LIST_TOP + shop.SWIPE_DISTANCE, shop.LIST_TOP))
        # Not tall enough for a full stroke: a shorter one, at the same speed.
        frame[330:720, 240:1240] = (250, 250, 250)
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual((begin, end), ((1150, 300), (1150, 100)))
        self.assertEqual(shop.stroke_ms(begin, end), 800)
        frame[160:720, 240:1240] = (250, 250, 250)  # no room even for the shortest stroke
        self.assertIsNone(shop.choose_swipe(frame, recognize))

    def test_an_end_on_empty_background_is_preferred(self):
        # Review round 2: when a stroke with both ends on empty background fits, one is used.
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        frame[330:450, 300:1240] = (250, 250, 250)  # a row of cards above the empty lower part of the list
        recognize = lambda node, override=None: MISS  # noqa: E731
        self.assertFalse(shop.points_clear(frame, recognize, (1060, 640), (1060, 390), []))
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual(begin[1] - end[1], shop.SWIPE_DISTANCE)
        for point in (begin, end):
            self.assertTrue(shop.blank(frame, point), point)
            self.assertFalse(330 - shop.BLANK_HALF < point[1] < 450 + shop.BLANK_HALF, point)

    def test_the_end_falls_back_to_a_card_only_when_no_blank_stroke_fits(self):
        # Device run 2 (839474c8): cards everywhere above y ~560, empty background only below. The press stays on
        # empty background; the lift may then lie on a card's illustration (still clear of price zones and words).
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        frame[60:600, 270:1180] = (250, 250, 250)
        recognize = lambda node, override=None: MISS  # noqa: E731
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual((begin, end), ((1060, 640), (1060, 390)))
        self.assertTrue(shop.blank(frame, begin))
        self.assertFalse(shop.blank(frame, end))
        self.assertTrue(shop.points_clear(frame, recognize, begin, end, [], end_blank=False))
        self.assertFalse(shop.points_clear(frame, recognize, begin, end, []))  # a blank-end choice would not hold
        # A price band where the lift would be: that end is never used; the press is never on a card.
        band = lambda node, override=None: result([row("¥98", [1000, 380, 60, 24])]) \
            if node == shop.PRICE_GUARD else MISS  # noqa: E731
        choice = shop.choose_swipe(frame, band)
        self.assertNotEqual(choice[1], (1060, 390))
        self.assertTrue(shop.blank(frame, choice[0]))
        frame[60:720, 270:1180] = (250, 250, 250)  # no empty background for the press at all
        self.assertIsNone(shop.choose_swipe(frame, recognize))

    def test_low_begins_are_tried_when_the_empty_strip_is_below_the_band_margin(self):
        # The client run of 4a4be7cc: a row's price band margin reaches y ~645, empty background only below it.
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        frame[60:615, 270:1180] = (250, 250, 250)
        band = [row("¥198", [1010, 572, 120, 24])]
        recognize = lambda node, override=None: result(band) if node == shop.PRICE_GUARD else MISS  # noqa: E731
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertIn(begin[1], shop.SWIPE_LOW_BEGIN_YS)
        self.assertTrue(shop.blank(frame, begin))
        self.assertLessEqual(begin[1] + shop.BLANK_HALF, shop.LIST[1] + shop.LIST[3])  # its patch inside the list
        self.assertTrue(shop.points_clear(frame, recognize, begin, end, end_blank=False))

    def test_a_merged_price_box_keeps_its_full_extent(self):
        # OCR reading four prices of a row as one box: the whole box is excluded, not only ~290 px around its centre.
        zones = shop.price_zones(lambda node, override=None: result([row("¥3 ¥6 ¥12 ¥30", [300, 270, 860, 26])]))
        for x in (300, 600, 1100, 1159):
            self.assertTrue(any(shop._overlaps([x, 283, 1, 1], zone) for zone in zones), x)
        single = shop.price_zones(lambda node, override=None: result([row("¥30", [1050, 270, 60, 26])]))
        self.assertTrue(any(shop._overlaps([1080 - shop.BAND_HALF_WIDTH, 283, 1, 1], zone) for zone in single))

    def test_a_merged_price_box_protects_the_whole_band_of_its_outer_cards(self):
        # Codex sync review round 2, finding 2: 「100」 centred at x 235 and 「200」 one card to its right, read as one
        # box. Separately, the first card's band (and margin) starts at x 90; banded from the merged box's centre it
        # started at x 185. Now each card whose price lies inside the box is covered whole, whichever card it is.
        merged = shop.price_zones(lambda node, override=None: result([row("100 200", [225, 340, 240, 20])]))
        separate = shop.price_zones(lambda node, override=None: result([row("100", [225, 340, 20, 20]),
                                                                        row("200", [445, 340, 20, 20])]))
        for x in (235 - shop.BAND_HALF_WIDTH - shop.MARGIN, 129, 455 + shop.BAND_HALF_WIDTH + shop.MARGIN - 1):
            self.assertTrue(any(shop._overlaps([x, 350, 1, 1], zone) for zone in separate), x)
            self.assertTrue(any(shop._overlaps([x, 350, 1, 1], zone) for zone in merged), x)
        self.assertTrue(any(shop._overlaps(TAB_BOX, zone) for zone in merged))  # the 甄选礼包 label

    def test_a_failed_check_offers_no_swipe(self):
        self.assertIsNone(shop.choose_swipe(list_frame(0), lambda node, override=None: None))


class SwipeOnPageTests(unittest.TestCase):
    def rt(self, frames):
        sent = []
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _frame_still_valid=Mock(return_value=True),
                             pause=Mock(return_value=True), sent=sent,
                             action=lambda name, **fields: sent.append((name, fields)) or True)
        return rt, patch.object(pages, "screen_now", side_effect=frames)

    def frame(self, words=(), screen=SHOP, tag=0):
        image = np.full((720, 1280, 3), tag, np.uint8)
        return screen, image, lambda node, override=None: result(words) if node == pages.FORBIDDEN else MISS

    def test_the_swipe_is_sent_on_the_confirming_frame_through_the_touch_path(self):
        deciding, confirming = self.frame(tag=1), self.frame(tag=2)
        rt, frames = self.rt([deciding, confirming])
        with frames:
            self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                                accept=lambda frame, recognize: True))
        (name, fields), = rt.sent
        self.assertEqual(name, "Swipe")
        self.assertEqual((fields["begin"], fields["end"], fields["duration"]), ([1070, 640], [1070, 390], 1000))
        self.assertIs(fields["source_frame"], confirming[1])

    def test_a_forbidden_word_near_either_point_refuses_on_either_frame(self):
        near_end = [row("¥6", [1050, 370, 40, 27])]
        for frames in ([self.frame(near_end)], [self.frame(), self.frame(near_end)]):
            rt, patched = self.rt(frames)
            with patched, self.assertRaises(pages.GuardRefusal):
                pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                    accept=lambda frame, recognize: True)
            self.assertEqual(rt.sent, [])

    def test_the_page_and_accept_must_hold_on_both_frames(self):
        rt, patched = self.rt([self.frame(screen=HUD)])
        with patched, self.assertRaises(pages.PageMismatch):
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: True)
        rt, patched = self.rt([self.frame(tag=1)])
        with patched, self.assertRaises(pages.PageMismatch):
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: False)
        # accept fails on the confirming frame: not decided again; that frame goes back with the refusal.
        frames = [self.frame(tag=1), self.frame(tag=2), self.frame(tag=1), self.frame(tag=1)]
        rt, patched = self.rt(frames)
        with patched, self.assertRaises(pages.SwipeMismatch) as raised:
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                accept=lambda frame, recognize: frame[0, 0, 0] == 1)
        self.assertEqual(raised.exception.frame[0, 0, 0], 2)
        self.assertIsInstance(raised.exception, pages.FrameMismatch)  # the run's FrameMismatch path saves it too
        self.assertEqual(rt.sent, [])
        # Another page on the confirming frame: the same.
        rt, patched = self.rt([self.frame(tag=1), self.frame(screen=HUD, tag=3)])
        with patched, self.assertRaises(pages.SwipeMismatch) as raised:
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: True)
        self.assertEqual(raised.exception.frame[0, 0, 0], 3)
        self.assertEqual(rt.sent, [])

    def test_each_recognition_runs_once_per_swipe_frame(self):
        # Device session 3e: two list swipes expired before sending. The guard's OCR serves both points, and what the
        # caller's accept reads twice is read once; every check still runs on each frame.
        calls = []

        def counted(tag):
            def recognize(node, override=None):
                calls.append((tag, node, json.dumps(override, sort_keys=True) if override else None))
                return MISS
            return recognize
        frames = [(SHOP, np.full((720, 1280, 3), tag, np.uint8), counted(tag)) for tag in (1, 2)]
        rt, patched = self.rt(frames)

        def accept(frame, recognize):
            for _ in range(2):
                recognize(shop.GIFTS_TAB)
                recognize(shop.CARD_TEXT, {"roi": [1, 2, 3, 4]})
            recognize(shop.CARD_TEXT, {"roi": [5, 6, 7, 8]})
            return True
        with patched:
            self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=accept))
        for tag in (1, 2):
            made = [call[1:] for call in calls if call[0] == tag]
            self.assertEqual(len(made), len(set(made)), made)
            self.assertEqual(sorted(made, key=str), sorted([
                (pages.FORBIDDEN, None), (shop.GIFTS_TAB, None), (shop.CARD_TEXT, '{"roi": [1, 2, 3, 4]}'),
                (shop.CARD_TEXT, '{"roi": [5, 6, 7, 8]}')], key=str))
        self.assertEqual(len(rt.sent), 1)

    def test_a_guard_that_could_not_run_still_refuses_with_the_shared_read(self):
        unread = (SHOP, np.full((720, 1280, 3), 2, np.uint8),
                  lambda node, override=None: None if node == pages.FORBIDDEN else MISS)
        for frames in ([unread], [self.frame(tag=1), unread]):
            rt, patched = self.rt(frames)
            with patched, self.assertRaises(pages.GuardRefusal) as raised:
                pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: True)
            self.assertIs(raised.exception.frame, frames[-1][1])
            self.assertEqual(rt.sent, [])

    def test_only_the_shop_s_swipes_take_the_longer_deadline_and_the_confirming_side_is_recorded(self):
        self.assertEqual(actions.CONFIRM_DEADLINE_S, 1.8)  # taps and every other swipe: unchanged
        self.assertGreater(actions.SWIPE_CONFIRM_DEADLINE_S, actions.CONFIRM_DEADLINE_S)
        self.assertLessEqual(actions.SWIPE_CONFIRM_DEADLINE_S, 2.5)
        # Counted from the confirming frame's screencap dispatch (2026-12-08), here 100.0.
        # A caller that does not opt in (e.g. 兑换码's list swipe, redeem.open_modal) keeps CONFIRM_DEADLINE_S.
        for deadline, kwargs in ((actions.CONFIRM_DEADLINE_S, {}),
                                 (actions.SWIPE_CONFIRM_DEADLINE_S, {"deadline": actions.SWIPE_CONFIRM_DEADLINE_S})):
            rt, patched = self.rt([self.frame(tag=1), self.frame(tag=2)])
            with patched, patch("android.device.frame_dispatched", return_value=100.0), patch("android.runtime.record") as record:
                self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                                    accept=lambda f, r: True, **kwargs))
            (_name, fields), = rt.sent
            self.assertAlmostEqual(fields["_not_after"], 100.0 + deadline)
            (name, seconds), = [c.args for c in record.call_args_list]
            self.assertEqual(name, "confirm.swipe")
            self.assertGreaterEqual(seconds, 0)
        # The shop's list and column swipes (shop.swipe) opt in: their accept checks the start pixels on both frames.
        with patch.object(pages, "swipe_on_page", return_value=True) as swipe:
            self.assertTrue(shop.swipe(SimpleNamespace(), (1060, 640), (1060, 390), 1000, lambda f, r: True))
        self.assertEqual(swipe.call_args.kwargs["deadline"], actions.SWIPE_CONFIRM_DEADLINE_S)
        # A tap's confirmation keeps CONFIRM_DEADLINE_S.
        taps = []
        tap_rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _frame_still_valid=Mock(return_value=True),
                                 pause=Mock(return_value=True),
                                 action=lambda name, **fields: taps.append(fields) or True)
        page = (Screen("page", {"back": BACK_BOX}, title="邮件"), np.zeros((720, 1280, 3), np.uint8),
                lambda node, override=None: result([row("", BACK_BOX)]) if node == actions.BACK_ARROW else MISS)
        with patch.object(pages, "screen_now", side_effect=[page, page]), patch("android.device.frame_dispatched", return_value=100.0):
            self.assertTrue(pages.tap_on_page(tap_rt, "邮件", actions.BACK_ARROW, retry=False))
        (fields,) = taps
        self.assertAlmostEqual(fields["_not_after"], 100.0 + actions.CONFIRM_DEADLINE_S)

    def test_a_focus_change_at_dispatch_is_decided_again(self):
        from android.session import ForegroundChanged
        frames = [self.frame(tag=1), self.frame(tag=2), self.frame(tag=3), self.frame(tag=4)]
        rt, patched = self.rt(frames)
        calls = []

        def action(name, **fields):
            calls.append(fields["source_frame"][0, 0, 0])
            if len(calls) == 1:
                raise ForegroundChanged("lost")
            return True
        rt.action = action
        with patched:
            self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                                accept=lambda f, r: True))
        self.assertEqual(calls, [2, 4])


class ResourceTests(unittest.TestCase):
    def test_nodes_tier_and_guard_words(self):
        task = overlay_task("MaaNikki_Android_WeeklyFreeGifts")
        self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
        note = task["description"]
        # The claim ran on the phone once (2026-12-07, all three gifts): the note says so and that another screen stops.
        self.assertTrue(note.startswith("领取虹迹赠礼、芳馨赠礼、星实置业之礼"), note)
        for words in ("合计0", "2026-12-07 三个礼包都真的领到了", "会停下", "不点任何价格或购买按钮"):
            self.assertIn(words, note)
        self.assertTrue(task["label"].endswith("（预览）"))  # verified only after device runs
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_shop.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), {shop.GIFTS_TAB, shop.GIFT_TITLE, shop.CARD_TEXT, shop.SOLD_OUT,
                                      shop.WEEKLY_LIMIT, shop.PRICE_GUARD, shop.COLUMN_TEXT, shop.DETAIL_TEXT,
                                      shop.RESONANCE_TAB})
        resonance = re.compile(nodes[shop.RESONANCE_TAB]["expected"])  # exactly the label (the 共鸣 exception's row)
        self.assertEqual(nodes[shop.RESONANCE_TAB]["roi"], nodes[shop.GIFTS_TAB]["roi"])
        for text, hit in (("共鸣商店", True), ("共 鸣 商 店", True), ("共鸣", False), ("共鸣商店SHOP", False),
                          ("前往共鸣商店", False), ("共鸣水晶", False)):
            self.assertEqual(bool(resonance.search(text)), hit, text)
        self.assertLessEqual(sum(nodes[shop.COLUMN_TEXT]["roi"][1::2]), 655)  # above the corner that may show the UID
        title = re.compile(nodes[shop.GIFT_TITLE]["expected"])
        for name in shop.GIFTS:
            self.assertTrue(title.search(name))
        for text in ("虹迹赠礼·一", "斑斓虹染礼包·二", "芳馨", "星实置业之礼包"):
            self.assertFalse(title.search(text), text)
        price = re.compile(nodes[shop.PRICE_GUARD]["expected"])
        for text in ("¥6", "￥396¥298", "¥61¥6", "8060", "18560", "100", "免费", "购买", "4365"):
            self.assertTrue(price.search(text), text)
        for text in ("本周限购0/1", "剩余限购1/1", "虹迹赠礼", "x80", "X10000", "-25%", "4日", "甄选礼包", "UID 123456789"):
            self.assertFalse(price.search(text), text)
        limit = re.compile(nodes[shop.WEEKLY_LIMIT]["expected"])
        self.assertTrue(limit.search("本周限购0/1") and limit.search("本周限购 10/10"))
        self.assertFalse(limit.search("剩余限购1/1"))
        forbidden = re.compile(json.loads((ROOT / "resource_android/pipeline/android_mailbox.json")
                                          .read_text(encoding="utf-8"))[pages.FORBIDDEN]["expected"])
        for text in ("¥6", "￥124￥45", "购买", "星石获取", "共鸣商店"):
            self.assertTrue(forbidden.search(text), text)
        for text in ("甄选礼包", "免费", "已售罄", "本周限购0/1", "购物车", "商城"):
            self.assertFalse(forbidden.search(text), text)


if __name__ == "__main__":
    unittest.main()

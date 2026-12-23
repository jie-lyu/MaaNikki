"""Android 每周免费礼包 (agent/android/shop.py, pages.swipe_on_page) offline: the card readings (states, the device's 商品详情 and
claimable card, game 3.0's gift list).
python/python.exe -B scripts/test_android_weekly_cards.py

Split by test class from test_android_weekly.py (refactor lead 124); the scripted shop is in
android_test_support/weekly.py, the few cases and helpers these files share in weekly_parts.py.
"""
from __future__ import annotations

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
from android import actions, pages, shop, touch_point  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.weekly import BACKGROUND, HUD, MISS, Game, gift, result, row  # noqa: E402
from android_test_support.weekly_parts import on_card  # noqa: E402


class CardTests(unittest.TestCase):
    def read(self, card, title_y=450):
        game = Game({"虹迹赠礼": {**card, "y": title_y}})
        return shop.read_card(game.recognize, "虹迹赠礼", game.titles()["虹迹赠礼"])

    def test_states(self):
        self.assertEqual(self.read(gift(0, 839)).state, "sold_out")
        self.assertEqual(self.read(gift(0, 839, pill=False, counter="本周限购1/1")).state, "claimable")
        # the pill with a counter left contradict each other: unknown, so one such read never clears a claim record
        self.assertEqual(self.read(gift(0, 839, pill=True, counter="本周限购1/1")).state, "unknown")
        self.assertEqual(self.read(gift(0, 839, pill=True, counter="")).state, "sold_out")  # the pill alone
        self.assertEqual(self.read(gift(0, 839, pill=False, counter="")).state, "unknown")
        self.assertEqual(self.read(gift(0, 839, band="7260", pill=False, counter="本周限购10/10")).state, "not_free")
        self.assertEqual(self.read(gift(0, 839)).limit, (0, 1))
        for impossible in ("本周限购1/0", "本周限购2/1", "本周限购0/0"):  # misreads: neither sold out nor claimable
            self.assertEqual(self.read(gift(0, 839, pill=False, counter=impossible)).state, "unknown", impossible)
            self.assertEqual(self.read(gift(0, 839, pill=True, counter=impossible)).state, "unknown", impossible)

    def test_a_card_not_wholly_in_the_list_is_not_read(self):
        self.assertIsNone(self.read(gift(0, 839), title_y=240))  # the counter is under the top bar
        self.assertIsNone(self.read(gift(0, 839), title_y=640))  # the band is below the frame
        self.assertIsNotNone(self.read(gift(0, 839), title_y=598))  # 星实置业之礼 at the list's end

    def test_the_same_gift_twice_on_one_frame_stops(self):
        twice = lambda node, override=None: result([row("芳馨赠礼", [794, 281, 90, 28]),  # noqa: E731
                                                    row("芳馨赠礼", [313, 598, 90, 28])]) \
            if node == shop.GIFT_TITLE else MISS
        with self.assertRaises(shop.Stop):
            shop.read_gifts(twice)


class DetailPanelTests(unittest.TestCase):
    """The first 商品详情 seen on the phone (2026-12-07 05:25, 虹迹赠礼, the runner's stop frame, rows as OCR read
    them on the whole frame, the currency counters and the left rail's English lines left out): the popup's own rows
    inside DETAIL_PANEL, the shop beneath showing through left and right of it."""

    POPUP = [("商品详情", [581, 97, 111, 34]), ("本周限购1/1", [373, 161, 117, 24]),
             ("映射虹光的礼包，内含服装虹染道具。", [520, 161, 293, 22]), ("6日", [438, 187, 59, 24]),
             ("3", [608, 300, 18, 18]), ("3", [726, 300, 18, 18]), ("虹迹赠礼", [328, 391, 104, 33]),
             ("免费", [350, 443, 63, 36]), ("合计0", [604, 506, 65, 31]), ("确认", [600, 546, 72, 40])]
    BENEATH = [("商城", [89, 23, 64, 36]), ("购物车", [254, 25, 87, 27]), ("当季新选", [9, 88, 99, 24]),
               ("晶", [186, 223, 30, 21]), ("67%", [154, 235, 58, 44]), ("本周限购1/", [1102, 369, 98, 22]),
               ("6日", [1162, 394, 47, 24]), ("虹迹赠礼", [1073, 510, 88, 28]), ("50%", [156, 528, 57, 41]),
               ("甄选礼包", [25, 540, 84, 27]), ("免费", [1093, 547, 52, 31]), ("不", [1172, 620, 41, 43])]

    def confirm(self, popup=None, beneath=None):
        rows = [*(self.POPUP if popup is None else popup), *(self.BENEATH if beneath is None else beneath)]

        def recognize(node, override=None):
            if node == shop.DETAIL_TEXT:
                found = result(row(t, b) for t, b in rows)
                found.all_results = [SimpleNamespace(text=t, box=list(b)) for t, b in rows]
                return found
            return MISS  # no reward layer
        return shop.detail_confirm(Screen("unknown", reason="认不出当前画面"), recognize, "虹迹赠礼")

    def test_the_device_reading_confirms(self):
        self.assertEqual(self.confirm(), [600, 546, 72, 40])
        self.assertEqual(self.confirm(beneath=[]), [600, 546, 72, 40])

    def test_what_still_refuses(self):
        popup, beneath = self.POPUP, self.BENEATH
        cases = {
            "a second 免费 in the popup": dict(popup=[*popup, ("免费", [600, 443, 63, 36])]),
            "a second name in the popup": dict(popup=[*popup, ("虹迹赠礼", [600, 391, 104, 33])]),
            "the name only beneath": dict(popup=[r for r in popup if r[0] != "虹迹赠礼"]),
            "免费 only beneath": dict(popup=[r for r in popup if r[0] != "免费"]),
            "the title beneath only": dict(popup=[r for r in popup if r[0] != "商品详情"],
                                           beneath=[*beneath, ("商品详情", [1000, 97, 111, 34])]),
            "确认 outside the panel": dict(popup=[r for r in popup if r[0] != "确认"],
                                         beneath=[*beneath, ("确认", [1000, 546, 72, 40])]),
            "a price beneath": dict(beneath=[*beneath, ("¥30", [1100, 620, 49, 26])]),
            "a purchase word beneath": dict(beneath=[*beneath, ("购买", [1100, 450, 60, 26])]),
            "a total not 0 beneath": dict(beneath=[*beneath, ("合计30", [1100, 450, 80, 26])]),
            "a total not 0 in the popup": dict(popup=[*[r for r in popup if r[0] != "合计0"], ("合计30", [604, 506, 80, 31])]),
            "a second total beneath": dict(beneath=[*beneath, ("合计0", [1100, 450, 70, 26])]),
            "a second title beneath": dict(beneath=[*beneath, ("商品详情", [1000, 97, 111, 34])]),
            "a second 确认 beneath": dict(beneath=[*beneath, ("确认", [1100, 600, 72, 40])]),
            "a row just over the panel's edge": dict(popup=[*[r for r in popup if r[0] != "免费"],
                                                            ("免费", [290, 443, 63, 36])]),
        }
        for name, kw in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(self.confirm(**kw))


class ClaimableCardTests(unittest.TestCase):
    """The first claimable card seen on the phone (2026-12-07 05:10, 虹迹赠礼, the runner's stop frame, read with the
    product's nodes): the band read 「免费」 and a low-score glyph at the card's corner, the counter only as the raw
    candidate 「本周限购1/」."""

    TITLE = [1074, 582, 85, 25]
    FREE, GLYPH = ("免费", [1091, 617, 57, 31]), ("天", [1162, 618, 52, 40])
    CUT = ("本周限购1/", [1099, 437, 108, 25])

    def read(self, band=None, limit=None, raw=None, pill=False):
        band = [self.FREE, self.GLYPH] if band is None else band
        raw = [self.CUT] if raw is None else raw

        def recognize(node, override=None):
            if node == shop.CARD_TEXT:
                return result(row(t, b) for t, b in band)
            if node == shop.SOLD_OUT:
                return result([row("已售罄", [1090, 515, 65, 27])] if pill else [])
            if node == shop.WEEKLY_LIMIT:
                found = result(row(t, b) for t, b in (limit or []))
                found.all_results = [SimpleNamespace(text=t, box=list(b), score=1.0) for t, b in [*(limit or []), *raw]]
                return found
            raise AssertionError(node)
        return shop.read_card(recognize, "虹迹赠礼", self.TITLE)

    def test_the_device_reading_is_claimable(self):
        card = self.read()
        self.assertEqual((card.state, card.band, card.limit), ("claimable", "免费", (1, None)))
        self.assertIn("1/?", self.report_line(card))

    def report_line(self, card):
        lines = []
        rt = SimpleNamespace(log=lines.append)
        others = {name: shop.Card(name, "sold_out", "免费", True, (0, 1)) for name in shop.GIFTS}
        shop.report(rt, {**others, "虹迹赠礼": shop.Card("虹迹赠礼", "sold_out", "免费", False, card.limit)})
        return " ".join(lines)

    def test_the_corner_glyph_is_left_out_only_so(self):
        free, glyph = self.FREE, self.GLYPH
        cases = {
            "a digit": [free, ("1", glyph[1])],
            "a price": [free, ("¥", glyph[1])],
            "元": [free, ("元", glyph[1])],
            "钻": [free, ("钻", glyph[1])],
            "two characters": [free, ("天天", glyph[1])],
            "latin": [free, ("x", glyph[1])],
            "overlapping 免费": [free, ("天", [1140, 618, 52, 40])],
            "left of 免费": [("天", [1020, 618, 52, 40]), free],
            "another row": [free, ("天", [1162, 660, 52, 40])],
            "two glyphs": [free, glyph, ("天", [1200, 618, 10, 40])],
            "no 免费": [("免", [1091, 617, 30, 31]), glyph],
            "免费 twice": [free, ("免费", [1162, 618, 52, 40])],
        }
        for name, band in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.read(band=band).state, "not_free")
        self.assertEqual(self.read(band=[free]).state, "claimable")

    def test_the_glyph_only_inside_the_top_buttons_place(self):
        # the same band moved left of 回到顶部 (title, 免费 and glyph shifted 200 px): the glyph is no longer the
        # button's icon, so the band is not free
        def shift(box):
            return [box[0] - 200, *box[1:]]
        title = shift(self.TITLE)

        def recognize(node, override=None):
            if node == shop.CARD_TEXT:
                return result(row(t, shift(b)) for t, b in (self.FREE, self.GLYPH))
            if node == shop.SOLD_OUT:
                return MISS
            if node == shop.WEEKLY_LIMIT:
                found = MISS
                return SimpleNamespace(**vars(found), all_results=[SimpleNamespace(text=self.CUT[0], box=shift(self.CUT[1]))])
            raise AssertionError(node)
        self.assertEqual(shop.read_card(recognize, "虹迹赠礼", title).state, "not_free")

    def test_the_tap_aims_at_the_card_art_clear_of_both_zones(self):
        # run 2's stop frame (05:15:53): the title under 回到顶部's zone and the paid neighbour's 「¥298￥396+」 zone
        title = [1074, 587, 86, 26]
        neighbour = [852, 626, 138, 25]
        recognize = lambda node, override=None: result([row("免费", [1091, 622, 57, 31]), row("¥298￥396+", neighbour)]) \
            if node == shop.PRICE_GUARD else MISS  # noqa: E731
        zones = shop.card_zones(recognize, title)
        self.assertTrue(any(shop._overlaps([*touch_point(title), 1, 1], zone) for zone in zones))  # its middle is not
        point = shop.card_point(title, zones)
        self.assertEqual(point, [1082, 570])
        self.assertTrue(on_card([*point, 1, 1], title))
        for zone in zones:
            self.assertFalse(shop._overlaps([*point, 1, 1], shop._grow(list(zone), shop.CARD_AIM_CLEAR)))
        # outside upstream's card click box nothing is chosen: a title whose whole box is covered
        covered = [*zones, [1000, 500, 300, 200]]
        self.assertIsNone(shop.card_point(title, covered))
        # a price read without the card's own 免费 (it may have missed the neighbour too): no zones, no point
        no_own = lambda node, override=None: result([row("¥298￥396+", neighbour)]) \
            if node == shop.PRICE_GUARD else MISS  # noqa: E731
        self.assertIsNone(shop.card_zones(no_own, title))
        self.assertIsNone(shop.card_aim("虹迹赠礼")(None, no_own, title))
        empty = lambda node, override=None: MISS  # noqa: E731
        self.assertIsNone(shop.card_zones(empty, title))
        # below the list's tap bottom or left of the rail: none
        self.assertIsNone(shop.card_point([1074, 700, 86, 26], []))
        self.assertIsNone(shop.card_point([60, 300, 80, 26], []))

    def test_the_cut_counter(self):
        self.assertEqual(self.read(raw=[("本周限购0/", self.CUT[1])]).state, "sold_out")
        self.assertEqual(self.read(raw=[("本周限购2/", self.CUT[1])]).state, "unknown")  # above the weekly limit
        self.assertEqual(self.read(raw=[]).state, "unknown")
        self.assertEqual(self.read(raw=[self.CUT, ("本周限购1/", [1099, 470, 108, 25])]).state, "unknown")  # twice
        self.assertEqual(self.read(raw=[("本周限购1/9", self.CUT[1])]).state, "unknown")  # not whole: no cut
        self.assertEqual(self.read(raw=[("x本周限购1/", self.CUT[1])]).state, "unknown")
        self.assertEqual(self.read(pill=True).state, "unknown")  # the pill and one left contradict
        # a whole counter read wins over a cut one
        self.assertEqual(self.read(limit=[("本周限购0/1", self.CUT[1])]).limit, (0, 1))


# Game 3.0's 甄选礼包 list at its end, as OCR read it on device session 3e's after-capture (2026-12-01; recorded with
# scripts/android/replay.py, the bottom-left corner left out): the 花露礼包 row (100 and 150 diamonds, 芳馨赠礼 sold out)
# and 支援礼包's one card (星实置业之礼 sold out, a faint large 「x 10000」 behind its pill, read as 「XT0000」), the
# currency counters at the top right, and the back arrow.
S3E_TEXTS = [("芳馨赠礼", [649, 289, 84, 26]), ("已售罄", [658, 239, 65, 27]), ("免费", [668, 324, 48, 30]),
             ("本周限购0/1", [676, 144, 104, 26]), ("5日", [734, 171, 47, 24]),
             ("星实置业之礼", [203, 581, 124, 25]), ("已售罄", [231, 530, 67, 26]), ("XT0000", [231, 546, 114, 35]),
             ("免费", [240, 618, 49, 28]), ("本周限购0/1", [251, 437, 105, 23]), ("5日", [308, 463, 48, 23]),
             ("100", [232, 329, 69, 28]), ("150", [444, 329, 72, 28]), ("6040", [978, 19, 51, 26]),
             ("82900", [1138, 19, 62, 24])]
S3E_BACK = [37, 22, 40, 40]
S3E_TITLE = [96, 28, 56, 30]  # where read_screen read 「商城」 (approximate box; only its text decides)
S3E_TOP_BUTTON = [1163, 613, 61, 49]  # 回到顶部's dark pixels on the same frame


# The card nodes of resource_android/pipeline/android_shop.json, as the recorded-read tests use them (kept equal to
# the pipeline by test_the_title_roi_...; written out so these tests also run from the release's source ZIP, which
# does not ship resource_android/).
S3E_NODES = {
    shop.GIFT_TITLE: {"roi": [150, 60, 1100, 600], "expected": "^(虹迹赠礼|芳馨赠礼|星实置业之礼)$"},
    shop.CARD_TEXT: {"roi": [260, 60, 990, 650], "expected": ".+"},
    shop.SOLD_OUT: {"roi": [260, 60, 990, 650], "expected": "^已售罄$"},
    shop.WEEKLY_LIMIT: {"roi": [260, 60, 990, 650], "expected": "^本周限购\\s*\\d+\\s*/\\s*\\d+$"},
    shop.PRICE_GUARD: {"roi": [0, 0, 1280, 720], "expected": "^\\s*[¥￥]|^[\\d\\s]+$|^免费$|购买"},
}
# The four cards on the frame (x, y, w, h).
S3E_CARDS = ([170, 145, 188, 217], [384, 145, 188, 217], [597, 145, 188, 217], [172, 437, 186, 218])


def s3e_recognize(texts=S3E_TEXTS):
    """The recorded session 3e reads as OCR nodes: a node (its roi, or the override's) returns the recorded texts whose
    box lies wholly inside the roi and that match its expected pattern, as an OCR crop would."""
    nodes = S3E_NODES

    def recognize(node, override=None):
        if node == actions.BACK_ARROW or node == actions.BACK_ARROW_LIT:
            return result([row("", S3E_BACK)])
        if node == actions.PAGE_TITLE:
            return result([row("商城", S3E_TITLE)])
        if node not in nodes:
            return MISS  # the quit dialog, a popup's close mark, the duck, the forbidden words: none on this frame
        roi = (override or {}).get("roi", nodes[node]["roi"])
        expected = (override or {}).get("expected", nodes[node]["expected"])
        return result(row(text, box) for text, box in texts
                      if shop._overlaps(box, roi) and roi[0] <= box[0] and box[0] + box[2] <= roi[0] + roi[2]
                      and roi[1] <= box[1] and box[1] + box[3] <= roi[1] + roi[3] and re.search(expected, text))
    return recognize


class ThreeZeroListTests(unittest.TestCase):
    """The 3.0 gift list on device session 3e's recorded reads (shop.py's 3.0 note)."""

    def test_both_sold_out_cards_of_the_3_0_list_end_are_read(self):
        # 3e stopped with 星实置业之礼 unread: GIFT_TITLE read from x 260, its title starts at x 203; and 2.11's counter
        # window cut off both 3.0 counters (the pills alone said sold out).
        cards = shop.read_gifts(s3e_recognize())
        self.assertEqual(cards, {name: shop.Card(name, "sold_out", "免费", True, (0, 1))
                                 for name in ("芳馨赠礼", "星实置业之礼")})
        old_limit = (-20, -185, 150, 50)
        for name, counter in (("芳馨赠礼", [676, 144, 104, 26]), ("星实置业之礼", [251, 437, 105, 23])):
            title = dict(S3E_TEXTS)[name]
            x, y, w, h = shop._region(title, old_limit)
            self.assertGreater(counter[1] + counter[3], y + h, name)  # 2.11's window: the counter cut off
            region = shop._region(title, shop.LIMIT)
            self.assertTrue(region[1] <= counter[1] and counter[1] + counter[3] <= region[1] + region[3], name)

    def test_the_title_roi_takes_the_3_0_first_column_but_not_the_rail_or_the_uid_corner(self):
        x, y, w, h = S3E_NODES[shop.GIFT_TITLE]["roi"]
        self.assertGreaterEqual(x, shop.RAIL_RIGHT + 17)  # right of the divider (x ~128-145)
        self.assertLessEqual(y + h, 660)  # the bottom-left corner (x < 260, y > 660) may show the UID
        for name in ("芳馨赠礼", "星实置业之礼"):
            bx, by, bw, bh = dict(S3E_TEXTS)[name]
            self.assertTrue(x <= bx and bx + bw <= x + w and y <= by and by + bh <= y + h, name)
        # The faint 「x 10000」 matches none of the card's nodes (and is no price).
        for node in (shop.GIFT_TITLE, shop.SOLD_OUT, shop.WEEKLY_LIMIT, shop.PRICE_GUARD):
            self.assertIsNone(re.search(S3E_NODES[node]["expected"], "XT0000"), node)
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        pipeline = json.loads((ROOT / "resource_android/pipeline/android_shop.json").read_text(encoding="utf-8"))
        for node, fields in S3E_NODES.items():
            self.assertEqual({key: pipeline[node][key] for key in fields}, fields, node)

    def test_every_3_0_card_band_is_a_no_touch_zone_and_the_top_button_is_covered(self):
        zones = shop.price_zones(s3e_recognize())
        # The price bands of the four cards on the frame (x 170-358, 384-572, 597-785; the bands y ~322-362 and the
        # 星实置业之礼 card's y ~612-652), the 3.0 first column outside LIST included.
        for left, top in ((172, 322), (386, 322), (599, 322), (172, 612)):
            for px in range(left, left + 187, 6):
                for py in range(top, top + 41, 5):
                    self.assertTrue(any(shop._overlaps([px, py, 1, 1], zone) for zone in zones), (px, py))
        x, y, w, h = shop.TOP_BUTTON
        bx, by, bw, bh = S3E_TOP_BUTTON
        self.assertTrue(x <= bx and bx + bw <= x + w and y <= by and by + bh <= y + h)
        self.assertTrue(x <= 1160 and 1225 <= x + w and y <= 610 and 675 <= y + h)  # its whole circle

    def test_a_swipe_on_the_3_0_list_starts_on_blank_background_clear_of_every_band(self):
        # Swipe candidates reach into the 3.0 first column (x 310 and 340 lie within its cards, x 172-358): what keeps
        # a swipe off its cards is the blank start and the price zones, not the grid.
        frame = np.full((720, 1280, 3), BACKGROUND, np.uint8)
        rng = np.random.default_rng(3)
        for x, y, w, h in S3E_CARDS:
            frame[y:y + h, x:x + w] = rng.integers(60, 250, (h, w, 3), dtype=np.uint8)
        recognize = s3e_recognize()
        zones = shop.price_zones(recognize)
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertTrue(shop.blank(frame, begin))
        self.assertFalse(any(shop._overlaps([px, py, 1, 1], zone) for px, py in (begin, end) for zone in zones))
        cx, cy, cw, ch = S3E_CARDS[3]
        for x in (x for x in shop.SWIPE_XS if cx <= x < cx + cw):
            for y in range(cy, cy + ch, 10):
                self.assertFalse(shop.points_clear(frame, recognize, (x, y), (x, y - 100), zones, end_blank=False),
                                 (x, y))

    def test_the_next_run_goes_back_from_the_3_0_shop_by_its_back_arrow(self):
        # The game was left on 甄选礼包 with the list at its end: run's to_hud (single, recovery_arrow_clear) taps the
        # back arrow once, confirmed on a fresh frame, the arrow clear of every price zone and forbidden word.
        recognize = s3e_recognize()
        frames = [np.full((720, 1280, 3), tag, np.uint8) for tag in (1, 2, 3)]
        shown = iter(frames)
        sent = []

        def screen_now(rt):
            frame = next(shown)
            return actions.read_screen(recognize), frame, recognize

        def action(name, target=None, source_frame=None, **fields):
            sent.append((name, target, source_frame))
            return True
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=action)
        with patch.object(pages, "screen_now", side_effect=screen_now), \
                patch.object(pages, "left_page", return_value=("left", frames[2], HUD)):
            self.assertTrue(pages.to_hud(rt, rejected=Mock(side_effect=AssertionError("rejected")), single=True,
                                         accept=shop.recovery_arrow_clear))
        (name, target, source), = sent
        self.assertEqual((name, target), ("Click", S3E_BACK))
        self.assertIs(source, frames[2])  # to_hud's look, the deciding frame, then the confirming frame
        self.assertTrue(shop.arrow_clear(frames[2], recognize))
        self.assertIsNone(pages._forbidden_near(recognize, S3E_BACK))


if __name__ == "__main__":
    unittest.main()

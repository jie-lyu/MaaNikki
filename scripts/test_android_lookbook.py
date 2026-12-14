"""Android 星绘图册 like (agent/android/lookbook.py): python scripts/test_android_lookbook.py

The thumb's frames here are made up: a smooth background with the glyph (lookbook.GLYPH) veiled on it, never a
saved frame (other players' photos lie under the real thumbs)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from android import actions, claim_records, daily, lookbook, options, pages  # noqa: E402
from android.actions import Screen  # noqa: E402
from android.claim_records import RecordError  # noqa: E402

KEY = "0123456789abcdef"  # a made-up account key (never derived from a UID here)
RED = (105, 101, 239)  # the liked thumb's BGR (12-10 07:26)


def logger(rt):
    """``rt.log`` as AndroidRuntime.log takes it: the detail lines (daily.claim's claim reads, plan risk 703) kept apart
    in ``rt.details``, the shown lines in ``rt.logs`` as before."""
    rt.details = []
    return lambda text, *, detail=False, ui_text=None, live=False: (rt.details if detail else rt.logs).append(text)


def background(kind="flat"):
    """A 1280x720 BGR frame: flat, dark, light, a gradient across the slot, or a smooth noisy photo."""
    frame = np.zeros((720, 1280, 3), np.float32)
    if kind == "flat":
        frame[:] = (170, 140, 150)
    elif kind == "dark":
        frame[:] = (90, 60, 45)
    elif kind == "light":
        frame[:] = (225, 212, 218)
    elif kind == "gradient":
        frame[:] = np.linspace(110, 220, 1280, dtype=np.float32)[None, :, None] * np.array([1.0, .9, .95])
    elif kind == "vertical":
        frame[:] = np.linspace(80, 210, 720, dtype=np.float32)[:, None, None] * np.array([.95, 1.0, .9])
    elif kind == "noisy":
        import cv2
        rng = np.random.default_rng(7)
        noise = cv2.GaussianBlur(rng.normal(0, 30, (720, 1280, 3)).astype(np.float32), (0, 0), 3)
        frame[:] = np.clip(np.array([150, 160, 175], np.float32) + noise, 0, 255)
    return frame


def veiled(kind="flat", factor=.65, tint=(1.0, 1.0, 1.0), place=lookbook.THUMB_PLACE, glyph=None):
    """``background(kind)`` with the glyph darkened by ``factor`` (times ``tint`` per B, G, R channel) at ``place``."""
    frame = background(kind)
    glyph = lookbook.GLYPH if glyph is None else glyph
    x, y = place
    h, w = glyph.shape
    region = frame[y:y + h, x:x + w]
    region[glyph > 0] = region[glyph > 0] * factor * np.array(tint, np.float32)
    return np.clip(frame, 0, 255).astype(np.uint8)


def red_thumb(frame, place=(468, 124), color=RED, glyph=None):
    """``frame`` with the glyph painted solid ``color`` with its box at ``place`` (the palm lands at (479, 130), where
    the liked palm lay, the cuff left of it)."""
    frame = frame.copy()
    glyph = lookbook.GLYPH if glyph is None else glyph
    x, y = place
    h, w = glyph.shape
    frame[y:y + h, x:x + w][glyph > 0] = color
    return frame


def without(rows, cols):
    """The glyph with the given part (rows, columns of its box) left out."""
    glyph = lookbook.GLYPH.copy()
    glyph[rows[0]:rows[1], cols[0]:cols[1]] = 0
    return glyph


class ThumbTests(unittest.TestCase):
    def assertRefused(self, frame, start):
        box, why = lookbook.thumb_unliked(frame)
        self.assertIsNone(box)
        self.assertTrue(why.startswith(start), why)

    def test_the_veiled_thumb_passes_on_any_photo_under_it(self):
        for kind in ("flat", "dark", "light", "gradient", "vertical", "noisy"):
            for factor in (.55, .65, .75):
                with self.subTest(kind=kind, factor=factor):
                    box, why = lookbook.thumb_unliked(veiled(kind, factor))
                    self.assertIsNone(why)
                    self.assertEqual(box, [*lookbook.THUMB_PLACE, 32, 30])

    def test_the_glyph_is_found_within_the_slot_and_not_beyond(self):
        x, y = lookbook.THUMB_PLACE
        for dx, dy in ((6, 0), (-6, 4), (0, -6), (5, 5)):
            box, why = lookbook.thumb_unliked(veiled("gradient", place=(x + dx, y + dy)))
            self.assertIsNone(why)
            self.assertEqual(box[:2], [x + dx, y + dy])
        self.assertRefused(veiled("gradient", place=(x + 12, y)), "拇指形状 ")
        self.assertRefused(veiled("gradient", place=(x, y - 14)), "拇指形状 ")

    def test_no_glyph_or_a_dark_block_is_no_thumb(self):
        self.assertRefused(veiled("flat", factor=1.0), "拇指形状 ")
        block = np.zeros_like(lookbook.GLYPH)
        block[2:28, 3:30] = 1
        self.assertRefused(veiled("noisy", glyph=block), "拇指形状 ")

    def test_an_opaque_or_a_faint_or_a_light_glyph_is_not_the_veil(self):
        for factor in (.3, .88):
            with self.subTest(factor=factor):
                self.assertRefused(veiled("light", factor), "拇指处变暗 ")
        self.assertRefused(veiled("dark", 1.4), "拇指形状 ")  # lighter than the ring: the shape inverted

    def test_a_tinted_glyph_is_not_the_grey_veil(self):
        # a gold fill (a guess at the liked look, NEVER SEEN): blue darkened much more than red
        self.assertRefused(veiled("light", 1.0, tint=(.35, .7, .95)), "拇指色差 ")

    def test_each_part_must_be_veiled(self):
        for name, ((r0, r1), (c0, c1), _sides) in lookbook.PARTS.items():
            with self.subTest(part=name):
                self.assertRefused(veiled("gradient", glyph=without((r0, r1), (c0, c1))), f"拇指{lookbook.PART_NAMES[name]} ")

    def test_a_missing_frame_or_a_slot_off_the_frame_is_refused(self):
        self.assertRefused(None, "没有画面")
        self.assertRefused(np.zeros((720, 1280), np.uint8), "没有画面")
        self.assertIsNone(lookbook.thumb_look(veiled(), place=(1270, 134)))

    def test_the_fitted_bounds(self):
        self.assertEqual((lookbook.THUMB_PLACE, lookbook.THUMB_SLOT, lookbook.SHAPE_MIN), ((463, 134), 6, .75))
        self.assertEqual((lookbook.DARK_RANGE, lookbook.SPREAD_MAX, lookbook.PART_RANGE), ((.45, .80), .25, (.45, .80)))
        self.assertEqual(lookbook.GLYPH.shape, (30, 32))


class RedTests(unittest.TestCase):
    def test_the_red_thumb_is_liked_and_never_unliked(self):
        for kind in ("light", "gradient", "dark"):
            with self.subTest(kind=kind):
                frame = red_thumb(veiled(kind, 1.0))
                box, why = lookbook.thumb_red(frame)
                self.assertIsNone(why)
                self.assertEqual(box, [479, 130, 16, 20])
                self.assertEqual(lookbook.thumb_state(frame), (lookbook.LIKED, None))
        # a red thumb that would also pass as veiled is still liked (red first)
        with patch.object(lookbook, "thumb_unliked", return_value=([463, 134, 32, 30], None)):
            self.assertEqual(lookbook.thumb_state(red_thumb(veiled("light", 1.0)))[0], lookbook.LIKED)

    def test_the_grey_thumb_and_a_red_photo_under_it_are_not_red(self):
        self.assertEqual(lookbook.thumb_red(veiled("light"))[1], "no red in the first card's corner")
        red_photo = veiled("flat", 1.0).astype(np.float32)
        red_photo[100:200, 420:540] = (60, 60, 230)
        frame = red_photo.astype(np.uint8)
        frame[134:164, 463:495][lookbook.GLYPH > 0] = (frame[134:164, 463:495][lookbook.GLYPH > 0] * .65).astype(np.uint8)
        self.assertIsNone(lookbook.thumb_red(frame)[0])
        self.assertEqual(lookbook.thumb_state(frame), (lookbook.UNLIKED, None))

    def test_each_red_bound(self):
        light = veiled("light", 1.0)
        big = np.zeros((30, 32), np.uint8)
        big[2:30, 2:30] = 1
        self.assertTrue(lookbook.thumb_red(red_thumb(light, glyph=big))[1].startswith("the red is not a thumb's palm"))
        self.assertIn("cuff", lookbook.thumb_red(red_thumb(light, glyph=without((0, 30), (7, 9))))[1])
        moved = lookbook.GLYPH.copy()
        moved[:, 2:4], moved[:, 7:9] = moved[:, 7:9], 0  # the cuff 7 px left of the palm (6 allowed)
        self.assertIn("cuff", lookbook.thumb_red(red_thumb(light, glyph=moved))[1])
        stray = red_thumb(light)
        stray[110:116, 500:510] = RED
        self.assertIn("other red", lookbook.thumb_red(stray)[1])
        self.assertIn("no red", lookbook.thumb_red(red_thumb(light, color=(150, 150, 200)))[1])  # pale: not red
        self.assertEqual(lookbook.thumb_red(None), (None, "the frame is missing"))


GOLD = (40, 180, 230)


def page_frame(thumb="unliked", tabs=tuple(lookbook.TABS)):
    frame = red_thumb(veiled("light", 1.0)) if thumb == "liked" else veiled("light", .65 if thumb else 1.0)
    for name in tabs:
        x, y, w, h = {**lookbook.TABS, **lookbook.OTHER_TABS}[name]
        frame[y:y + h, x:x + w] = GOLD
    return frame


PAGE = Screen("page", {"back": [37, 22, 40, 40]}, title=lookbook.TITLE)
VOTES = ("剩余投票次数：52", [1000, 20, 200, 30])
COUNT = ("131", [425, 139, 30, 20])


def rows(*extra, votes=VOTES, count=COUNT):
    return [(text, box, [box]) for text, box in [r for r in (votes, count, *extra) if r is not None]]


class ViewTests(unittest.TestCase):
    def view(self, screen=PAGE, frame=None, found=None, layer=False, place=lookbook.COUNT_PLACE):
        frame = page_frame() if frame is None else frame
        with patch("android.screen_rows.frame_rows", return_value=rows() if found is None else found), \
                patch("android.reward_layer.layer_evidence", return_value=layer):
            return lookbook.view_refusal(screen, frame, None, place)

    def test_the_page_as_it_opens(self):
        self.assertEqual(self.view()[0], lookbook.View(52, 131, lookbook.UNLIKED))
        self.assertEqual(self.view(frame=page_frame("liked"))[0], lookbook.View(52, 131, lookbook.LIKED))
        self.assertEqual(self.view(found=rows(votes=("剩余投票次数：0", VOTES[1])))[0].votes, 0)  # any N

    def test_each_refusal(self):
        lifted = ("117", [430, 127, 64, 28])  # the count after the like (the selection frame lifts it)
        for name, kwargs, start in (
                ("another page", {"screen": Screen("page", {}, title="星绘图册 我的作品")}, "不是「星绘图册」"),
                ("the HUD", {"screen": Screen("hud", {})}, "不是「星绘图册」"),
                ("流光相簿 selected", {"frame": page_frame(tabs=(*lookbook.TABS, "流光相簿"))}, "「首页推荐」"),
                ("首页推荐 not selected", {"frame": page_frame(tabs=("绘色橱窗",))}, "「首页推荐」"),
                ("a layer", {"layer": True}, "画面上有奖励层"),
                ("no text", {"found": []}, "整个画面的文字"),
                ("a dialog", {"found": rows(("取消", [500, 500, 80, 30]))}, "画面上有对话框"),
                ("votes twice", {"found": rows(("剩余投票次数：52", [1000, 60, 200, 30]))}, "「剩余投票次数」"),
                ("no votes", {"found": rows(votes=None)}, "「剩余投票次数」"),
                ("no count", {"found": rows(count=None)}, "第一张卡的点赞数"),
                ("two counts", {"found": rows(("9", [410, 150, 10, 10]))}, "第一张卡的点赞数"),
                ("the thumb read into a count", {"found": rows(("1311", [425, 139, 60, 24]))}, "第一张卡的点赞数"),
                ("a row half on the thumb", {"found": rows(("0", [452, 143, 13, 15]))}, "第一张卡的点赞数"),
                ("the lifted count before", {"found": rows(count=lifted)}, "第一张卡的点赞数"),
                ("no thumb", {"frame": page_frame(thumb=None)}, "第一张卡的拇指")):
            with self.subTest(case=name):
                view, why = self.view(**kwargs)
                self.assertIsNone(view)
                self.assertTrue(why.startswith(start), why)
        self.assertEqual(self.view(found=rows(count=lifted), place=lookbook.COUNT_PLACE_AFTER)[0].count, 117)

    def test_a_row_wholly_on_the_thumb_is_the_glyph_not_a_count(self):
        """Risk 719: the glyph read as 1-2 digits (12-12: "0" at [464, 143, 13, 15], score 0.34) lies wholly in the
        thumb's slot (LIKE_ROI at that card); the count is still read once."""
        for fragment in (("0", [464, 143, 13, 15]), ("10", [458, 130, 36, 38])):
            self.assertEqual(self.view(found=rows(fragment))[0], lookbook.View(52, 131, lookbook.UNLIKED))
        merged = ("0", [458, 142, 16, 17], [[455, 143, 13, 15], [458, 142, 16, 17]])  # one box leaves the slot
        for name, found in (("a merged row partly outside", [*rows(), merged]),
                            ("three digits in the slot", rows(("100", [458, 140, 36, 20]))),
                            ("the glyph alone", rows(count=("0", [464, 143, 13, 15]))),
                            ("three digits alone in the slot", rows(count=("100", [458, 140, 36, 20]))),
                            ("a merged row alone", [*rows(count=None), merged])):
            with self.subTest(case=name):  # review r2, 4: nothing in the slot is ever the count
                self.assertTrue(self.view(found=found)[1].startswith("第一张卡的点赞数"))
        found = rows(*counts(131, 285, 404), ("1", [1146, 145, 15, 13]), ("0", [804, 143, 16, 16]), count=None)
        self.assertEqual([lookbook._counts(found, lookbook.COUNT_PLACE, card) for card in range(3)],
                         [[131], [285], [404]])

    def test_the_thumb_refusal_names_the_measure_and_its_number(self):
        """Risk 710 (c): the thumb's line says which measure refused, its value and its bound."""
        _view, why = self.view(frame=page_frame(thumb=None))
        self.assertRegex(why, r"^第一张卡的拇指既不是没点过的样子，也不是点过的样子（拇指形状 -?\d\.\d\d，要 ≥ 0\.75）$")
        look = {"box": [463, 134, 32, 30], "shape": .9, "dark": .6, "spread": .1, "parts": {"cuff": .6, "tip": .6}}
        self.assertIsNone(lookbook.thumb_refusal(look))
        for change, text in (({"shape": .535}, "拇指形状 0.54，要 ≥ 0.75"), ({"dark": .83}, "拇指处变暗 0.83，要在 0.45–0.80"),
                             ({"spread": .31}, "拇指色差 0.31，要 ≤ 0.25"),
                             ({"parts": {"cuff": .6, "tip": .9}}, "拇指指尖 0.90，要在 0.45–0.80"),
                             ({"parts": {"cuff": .3, "tip": .6}}, "拇指袖口 0.30，要在 0.45–0.80")):
            with self.subTest(change=change):
                self.assertEqual(lookbook.thumb_refusal({**look, **change}), text)
        self.assertEqual(lookbook.thumb_refusal(None), "没有画面")


class SettledViewTests(unittest.TestCase):
    """Risk 710 (c): a first card that never settles stops with the last frame's refusal, not 「一直读不稳」, when that
    frame was refused; with views read but not alike on two frames the old text stays."""

    def settle(self, frame, found):
        from android import realm

        def settled(_rt, what, read, key):
            read(PAGE, frame, None)
            raise realm.Stop(f"{what}一直读不稳", [frame])
        with patch("android.realm.settled", side_effect=settled), \
                patch("android.screen_rows.frame_rows", return_value=found), \
                patch("android.reward_layer.layer_evidence", return_value=False):
            with self.assertRaises(lookbook.Stop) as caught:
                lookbook.settled_view(SimpleNamespace(), "第一张卡")
        return caught.exception

    def test_the_stop_says_why_the_last_frame_was_refused(self):
        frame = page_frame(thumb=None)
        stop = self.settle(frame, rows())
        self.assertRegex(str(stop), r"^第一张卡读不出（最后一帧：上面一行三张卡的拇指都既不是没点过的样子，也不是点过的样子（卡 1：拇指形状 ")
        self.assertNotIn("一直读不稳", str(stop))
        self.assertEqual(stop.frames, [frame])
        self.assertEqual(str(self.settle(page_frame(), rows(count=None))),
                         "第一张卡读不出（最后一帧：第一张卡的点赞数没有正好读到一次）")

    def test_views_read_but_unlike_keep_the_old_text(self):
        self.assertEqual(str(self.settle(page_frame(), rows())), "第一张卡一直读不稳")


def row_frame(*states, kind="light"):
    """A 星绘图册 frame (tabs as opened) with the top row's thumbs: per card (left to right) "unliked" (the veiled
    glyph), "liked" (the red thumb), "opaque" (a glyph too dark: darkening 0.30) or None (no glyph)."""
    frame = veiled(kind, 1.0)
    for card, state in enumerate(states):
        if state == "liked":
            frame = red_thumb(frame, place=lookbook.at_card((468, 124), card))
        elif state in ("unliked", "opaque"):
            x, y = lookbook.at_card(lookbook.THUMB_PLACE, card)
            region = frame[y:y + 30, x:x + 32].astype(np.float32)
            region[lookbook.GLYPH > 0] *= .65 if state == "unliked" else .3
            frame[y:y + 30, x:x + 32] = np.clip(region, 0, 255).astype(np.uint8)
    for name in lookbook.TABS:
        x, y, w, h = lookbook.TABS[name]
        frame[y:y + h, x:x + w] = GOLD
    return frame


def counts(*values, lifted=False):
    """The top row's count rows, card by card (None: not read); for rows(..., count=None)."""
    x, y, w, h = (430, 127, 30, 20) if lifted else COUNT[1]
    return [(str(value), [lookbook.at_card((x, y), card)[0], y, w, h]) for card, value in enumerate(values)
            if value is not None]


class RowTests(unittest.TestCase):
    """Risk 714: the top row left to right, each card by the first card's strict rule, the first card whose thumb is
    either look decides; a first card that passes decides exactly as before."""

    def row(self, frame, found=None, screen=PAGE):
        found = rows(*counts(131, 285, 404)[1:]) if found is None else found
        with patch("android.screen_rows.frame_rows", return_value=found), \
                patch("android.reward_layer.layer_evidence", return_value=False):
            return lookbook.row_refusal(screen, frame, None), lookbook.view_refusal(screen, frame, None)

    def test_a_first_card_that_passes_or_is_red_decides_exactly_as_before(self):
        for first in ("unliked", "liked"):
            for rest in ((None, None), ("unliked", "unliked"), ("liked", "opaque"), (None, "liked")):
                for found in (None, rows(*counts(None, 285, 404), count=None),
                              rows(*counts(131, 285), ("9", [470, 150, 10, 10]), count=None)):
                    with self.subTest(first=first, rest=rest, found=found is None):
                        new, old = self.row(row_frame(first, *rest), found)
                        self.assertEqual(new, old)
                        if new[0] is not None:
                            self.assertEqual((new[0].card, new[0].thumb, new[0].count), (0, first, 131))
                        else:
                            self.assertEqual(new[1], "第一张卡的点赞数没有正好读到一次")

    def test_a_first_card_neither_look_hands_over_to_the_second_then_the_third(self):
        (view, why), (_old, old_why) = self.row(row_frame(None, "unliked", "unliked"))
        self.assertIsNone(why)
        self.assertEqual(view, lookbook.View(52, 285, lookbook.UNLIKED, 1))
        self.assertTrue(old_why.startswith("第一张卡的拇指既不是"))  # the first card alone: refused, as before
        (view, why), _ = self.row(row_frame("opaque", None, "unliked"))
        self.assertEqual(view, lookbook.View(52, 404, lookbook.UNLIKED, 2))
        self.assertNotEqual(view, lookbook.View(52, 404, lookbook.UNLIKED, 0))  # the card is part of the view

    def test_a_red_thumb_decides_and_is_never_passed_over(self):
        for states, card in (((None, "liked", "unliked"), 1), (("opaque", None, "liked"), 2)):
            with self.subTest(states=states):
                (view, why), _ = self.row(row_frame(*states))
                self.assertIsNone(why)
                self.assertEqual((view.card, view.thumb), (card, lookbook.LIKED))
        (view, _why), _ = self.row(row_frame("liked", "unliked", "unliked"))
        self.assertEqual((view.card, view.thumb), (0, lookbook.LIKED))

    def test_the_deciding_cards_count_must_read_once_or_the_frame_is_refused(self):
        frame = row_frame(None, "unliked", "unliked")
        for name, found in (("missing", rows(*counts(131, None, 404), count=None)),
                            ("twice", rows(*counts(131, 285, 404), ("9", [752, 150, 10, 10]), count=None)),
                            ("lifted", rows(*counts(131, 285, 404, lifted=True), count=None))):
            with self.subTest(count=name):
                (view, why), _ = self.row(frame, found)
                self.assertIsNone(view)  # never the third card instead
                self.assertRegex(why, r"^卡 1：拇指形状 -?\d\.\d\d，要 ≥ 0\.75；上面一行第二张卡的点赞数没有正好读到一次$")
        (view, why), _ = self.row(row_frame(None, None, "unliked"), rows(*counts(131, 285), count=None))
        self.assertRegex(why, r"^卡 1：.*；卡 2：.*；上面一行第三张卡的点赞数没有正好读到一次$")

    def test_none_passing_names_each_cards_refusing_measure(self):
        (view, why), _ = self.row(row_frame(None, "opaque", None))
        self.assertIsNone(view)
        self.assertRegex(why, r"^上面一行三张卡的拇指都既不是没点过的样子，也不是点过的样子（卡 1：拇指形状 -?\d\.\d\d，要 ≥ 0\.75；"
                              r"卡 2：拇指处变暗 0\.\d\d，要在 0\.45–0\.80；卡 3：拇指形状 -?\d\.\d\d，要 ≥ 0\.75）$")

    def test_the_page_refusals_come_first(self):
        found = rows(*counts(131, 285), votes=None, count=None)
        (view, why), (_old, old_why) = self.row(row_frame(None, "unliked"), found)
        self.assertIsNone(view)
        self.assertEqual(why, old_why)
        self.assertEqual(why, "「剩余投票次数」没有正好读到一次")
        (view, why), _ = self.row(row_frame(None, "unliked"), screen=Screen("hud", {}))
        self.assertEqual(why, "不是「星绘图册」页面")

    def test_the_after_view_reads_the_tapped_card(self):
        frame = row_frame(None, "liked", None)
        with patch("android.screen_rows.frame_rows", return_value=rows(*counts(132, 286, 405, lifted=True), count=None)), \
                patch("android.reward_layer.layer_evidence", return_value=False):
            self.assertEqual(lookbook.after_view(PAGE, frame, None, 1), lookbook.View(52, 286, lookbook.LIKED, 1))
            self.assertIsNone(lookbook.after_view(PAGE, frame, None, 0))
            self.assertIsNone(lookbook.after_view(PAGE, frame, None, 2))

    def test_each_cards_places(self):
        frame = row_frame(None, "unliked", "liked")
        self.assertEqual(lookbook.thumb_unliked(frame, 1), ([805, 134, 32, 30], None))
        self.assertIsNone(lookbook.thumb_unliked(frame, 0)[0])
        self.assertEqual(lookbook.thumb_red(frame, 2), ([479 + 685, 130, 16, 20], None))
        self.assertEqual(lookbook.thumb_red(frame, 1)[1], "no red in the second card's corner")
        self.assertEqual(lookbook.thumb_state(frame, 2), (lookbook.LIKED, None))
        found = rows(*counts(131, 285, 404), count=None)
        for card, value in enumerate((131, 285, 404)):
            self.assertEqual(lookbook._counts(found, lookbook.COUNT_PLACE, card), [value])
        lifted = rows(*counts(132, 286, 405, lifted=True), count=None)
        self.assertEqual([lookbook._counts(lifted, lookbook.COUNT_PLACE_AFTER, card) for card in range(3)],
                         [[132], [286], [405]])
        photo = background("noisy").astype(np.uint8)
        for card in (1, 2):  # the same picture moved to the card's place hashes the same
            moved = np.roll(photo, lookbook.CARD_SHIFT[card], axis=1)
            self.assertEqual(lookbook.card_hash(moved, card), lookbook.card_hash(photo))
            self.assertNotEqual(lookbook.card_hash(moved), lookbook.card_hash(photo))
        self.assertIsNone(lookbook.like_override(0))
        self.assertEqual(lookbook.like_override(1), {"roi": [799, 128, 44, 42]})
        self.assertEqual(lookbook.like_override(2), {"roi": [1142, 128, 44, 42]})


class LoadingTests(unittest.TestCase):
    """Risk 714: pictures still loading (uniform placeholders: every thumb passes, 12-10's kept frames) decide on the
    first card, as before; two frames settle only on the same card, so a loading frame never settles with a loaded one
    that decides on another card."""

    LOADING = row_frame("unliked", "unliked", "unliked", kind="flat")
    LOADED = row_frame(None, "unliked", "unliked")

    def settle(self, frames, pauses=8):
        from android import realm
        frames = list(frames)
        rt = SimpleNamespace(stopped=False, _frame_still_valid=lambda _frame: True)
        left = [pauses]

        def pause(_seconds):
            left[0] -= 1
            return left[0] > 0
        rt.pause = pause
        with patch.object(pages, "screen_now", side_effect=lambda _rt: (PAGE, frames.pop(0), None)), \
                patch("android.screen_rows.frame_rows", return_value=rows(*counts(131, 131, 404), count=None)), \
                patch("android.reward_layer.layer_evidence", return_value=False), patch.object(realm, "OPEN_WAIT", 60.0):
            return lookbook.settled_view(rt, "上面一行")

    def test_a_loading_frame_decides_on_the_first_card(self):
        with patch("android.screen_rows.frame_rows", return_value=rows(*counts(131, 285, 404)[1:])), \
                patch("android.reward_layer.layer_evidence", return_value=False):
            view = lookbook.row_refusal(PAGE, self.LOADING, None)[0]
        self.assertEqual(view, lookbook.View(52, 131, lookbook.UNLIKED))

    def test_a_loading_frame_never_settles_with_a_loaded_one_on_another_card(self):
        # the first two cards' counts alike here: only the card in the view keeps the two frames apart
        self.assertIsNone(self.settle([self.LOADING, self.LOADED] * 4))  # alternating: never two alike
        view, frame = self.settle([self.LOADING, self.LOADED, self.LOADED])
        self.assertEqual(view.card, 1)
        self.assertIs(frame, self.LOADED)


class Binding:
    def __init__(self, valid=True):
        self.key, self.valid_ = KEY, valid

    def valid(self, _rt):
        return self.valid_


BEFORE = lookbook.View(52, 116, lookbook.UNLIKED)
F0, F1 = page_frame(), page_frame("liked")  # made-up frames (no photo)
AFTER = lookbook.View(52, 117, lookbook.LIKED)


class LikeTests(unittest.TestCase):
    """lookbook.like with the pages helpers replaced: what is opened, tapped, recorded and ended."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.sent, self.taps = 0, []
        for name, value in (("end_run", Mock()), ("open_lookbook", Mock(return_value=True))):
            patcher = patch.object(lookbook, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ended, self.opened = lookbook.end_run, lookbook.open_lookbook
        self.to_hud = Mock(return_value=True)
        patcher = patch.object(pages, "to_hud", self.to_hud)
        patcher.start()
        self.addCleanup(patcher.stop)

    @property
    def record_file(self):
        from android.account import record_path
        return record_path(self.root, KEY, lookbook.RECORD_NAME)

    def record(self):
        return json.loads(self.record_file.read_text(encoding="utf-8"))["pending"] if self.record_file.exists() \
            else None

    def set_record(self, sent_at, **extra):
        self.record_file.parent.mkdir(parents=True, exist_ok=True)
        self.record_file.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                                "pending": {lookbook.KEY: {"sent_at": sent_at, **extra}}}),
                                    encoding="utf-8")

    def rt(self):
        rt = SimpleNamespace(stopped=False, logs=[], diagnostic=Mock())
        rt.log = logger(rt)
        return rt

    def tap(self, outcome=True, sends=True):
        def tap_on_page(rt, title, node, **kwargs):
            self.taps.append((title, node, kwargs))
            self.sent += bool(sends)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return tap_on_page

    def like(self, rt, *, tap=None, views=((BEFORE, F0), (AFTER, F1)), binding=None, screen=PAGE):
        views = list(views)

        def settled(_rt, _what, *_place, **_card):
            value = views.pop(0)
            if isinstance(value, BaseException):
                raise value
            return value
        with patch.object(pages, "tap_on_page", side_effect=tap or self.tap()), \
                patch.object(lookbook, "settled_view", side_effect=settled), \
                patch.object(pages, "screen_now", return_value=(screen, "fx", None)):
            return lookbook.like(rt, self.root, binding or Binding(), lambda: self.sent)

    def test_one_like_then_back_to_the_hud(self):
        rt = self.rt()
        self.assertTrue(self.like(rt))
        self.assertEqual(len(self.taps), 1)
        title, node, kwargs = self.taps[0]
        self.assertEqual((title, node, kwargs["retry"], kwargs["exact"]), (lookbook.TITLE, lookbook.LIKE, False, True))
        self.assertEqual(set(self.record()), {lookbook.KEY})  # kept: today's like
        self.to_hud.assert_called_once_with(rt, single=True)
        self.ended.assert_not_called()
        line = next(text for text in rt.logs if "点了一个赞" in text)
        self.assertIn("「星绘图册」", line)
        self.assertIn("116 → 117", line)
        self.assertIn("没有用投票次数（剩余投票次数 52）", line)

    def test_the_second_card_is_tapped_recorded_kept_and_checked_by_itself(self):
        """Risk 714: the card that decided is the one tapped (its node moved to its slot), named in the day's record
        and the card file (place and hash), and checked after the tap (its own count, its own thumb)."""
        rt = self.rt()
        before, after = lookbook.View(57, 195, lookbook.UNLIKED, 1), lookbook.View(57, 196, lookbook.LIKED, 1)
        photo = background("noisy").astype(np.uint8)  # the cards' pictures differ
        self.assertNotEqual(lookbook.card_hash(photo, 1), lookbook.card_hash(photo))
        calls = []

        def settled(_rt, what, *place):
            calls.append(place)
            return [(before, photo), (after, F1)][len(calls) - 1]
        with patch.object(pages, "tap_on_page", side_effect=self.tap()), \
                patch.object(lookbook, "settled_view", side_effect=settled):
            self.assertTrue(lookbook.like(rt, self.root, Binding(), lambda: self.sent))
        self.assertEqual(calls, [(), (lookbook.COUNT_PLACE_AFTER, 1)])
        self.assertEqual(len(self.taps), 1)
        _title, node, kwargs = self.taps[0]
        self.assertEqual((node, kwargs["override"]), (lookbook.LIKE, {"roi": [799, 128, 44, 42]}))
        entry = self.record()[lookbook.KEY]
        self.assertEqual((entry["card"], entry["hash"]), (2, lookbook.card_hash(photo, 1)))
        kept = json.loads(lookbook.card_path(self.root, Binding()).read_text("utf-8"))
        self.assertEqual((kept["card"], kept["hash"]), (2, lookbook.card_hash(photo, 1)))
        line = next(text for text in rt.logs if "点了一个赞" in text)
        self.assertIn("第一屏上面一行第二张卡点了一个赞（点赞数 195 → 196）", line)

    def test_the_first_cards_tap_is_as_before(self):
        self.assertTrue(self.like(self.rt()))
        _title, _node, kwargs = self.taps[0]
        self.assertIsNone(kwargs["override"])
        entry = self.record()[lookbook.KEY]
        self.assertEqual((entry["card"], entry["hash"]), (1, lookbook.card_hash(F0)))

    def test_a_red_second_card_that_decides_is_reported_and_never_tapped(self):
        rt = self.rt()
        self.assertTrue(self.like(rt, views=[(lookbook.View(57, 195, lookbook.LIKED, 1), F0)]))
        self.assertEqual(self.taps, [])
        self.assertIsNone(self.record())
        self.assertTrue(any("上面一行第二张卡已经点过赞" in text and "分不清是谁点的" in text for text in rt.logs), rt.logs)

    def test_the_card_liked_last_time_shown_grey_in_another_place_is_never_tapped(self):
        """Risk 704 with risk 714: the hash compared is the deciding card's, wherever it was tapped last time."""
        photo = background("noisy").astype(np.uint8)
        self.assertTrue(self.like(self.rt(), views=[(BEFORE, photo), (AFTER, F1)]))  # the first card, day 1
        self.record_file.unlink()
        moved = np.roll(photo, lookbook.CARD_SHIFT[2], axis=1)  # day 2: the same picture as the third card
        with self.assertRaises(claim_records.StepNotDone) as caught:
            self.like(self.rt(), views=[(lookbook.View(52, 116, lookbook.UNLIKED, 2), moved)])
        self.assertIn("第一屏上面一行第三张卡看起来就是上次点过赞的那张", str(caught.exception.error))
        self.assertEqual(len(self.taps), 1)
        # the first card of that frame is another picture: deciding there is no stop
        self.assertTrue(self.like(self.rt(), views=[(BEFORE, moved), (AFTER, F1)]))
        self.assertEqual(len(self.taps), 2)

    def test_the_tap_on_the_second_card_checks_its_own_glyph_and_its_own_slot(self):
        expected = lookbook.View(57, 195, lookbook.UNLIKED, 1)
        accept = lookbook.like_accept(expected)
        asked, judged = [], []

        def recognize(*args):
            asked.append(args)
            return SimpleNamespace(hit=True, box=[806, 135, 32, 30])

        def unliked(_frame, card=0):
            judged.append(card)
            return [805, 134, 32, 30], None
        with patch.object(lookbook, "page_view", return_value=expected), \
                patch.object(lookbook, "thumb_unliked", side_effect=unliked), \
                patch.object(actions, "read_screen", return_value=PAGE):
            self.assertTrue(accept(F0, recognize))
            self.assertEqual((asked, judged), ([(lookbook.LIKE, {"roi": [799, 128, 44, 42]})], [1]))
            with patch.object(lookbook, "page_view", return_value=lookbook.View(57, 195, lookbook.UNLIKED, 2)):
                self.assertFalse(accept(F0, recognize))  # another card decided on this frame
            self.assertFalse(lookbook.like_accept(lookbook.View(57, 195, lookbook.UNLIKED, 0))(F0, recognize))

    def test_the_tap_accepts_only_the_settled_unliked_view_with_the_node_on_the_glyph(self):
        accept = lookbook.like_accept(lookbook.View(52, 131, lookbook.UNLIKED))
        frame = page_frame()
        hit = SimpleNamespace(hit=True, box=[464, 135, 32, 30])

        def run(view, node=hit, box=([463, 134, 32, 30], None)):
            with patch.object(lookbook, "page_view", return_value=view), \
                    patch.object(lookbook, "thumb_unliked", return_value=box), \
                    patch.object(actions, "read_screen", return_value=PAGE):
                return accept(frame, lambda name: node)
        self.assertTrue(run(lookbook.View(52, 131, lookbook.UNLIKED)))
        self.assertFalse(run(lookbook.View(51, 131, lookbook.UNLIKED)))
        self.assertFalse(run(lookbook.View(52, 132, lookbook.UNLIKED)))
        self.assertFalse(run(lookbook.View(52, 131, lookbook.LIKED)))
        self.assertFalse(run(None))
        self.assertFalse(run(lookbook.View(52, 131, lookbook.UNLIKED), node=SimpleNamespace(hit=True, box=[468, 135, 32, 30])))
        self.assertFalse(run(lookbook.View(52, 131, lookbook.UNLIKED), node=SimpleNamespace(hit=False, box=None)))
        self.assertFalse(run(lookbook.View(52, 131, lookbook.UNLIKED), box=(None, "x")))

    def test_the_tap_frame_refuses_a_liked_view_even_when_it_is_the_expected_one(self):
        """Defence in depth (lead 126's audit): like() builds like_accept only from a settled view whose thumb is
        UNLIKED (the red-thumb tests above), so ``view == expected`` already implies UNLIKED there; the thumb's own
        check is pinned with an expected view that is LIKED, the node on the glyph and the glyph judged as before."""
        liked = lookbook.View(52, 131, lookbook.LIKED)
        with patch.object(lookbook, "page_view", return_value=liked), \
                patch.object(lookbook, "thumb_unliked", return_value=([463, 134, 32, 30], None)), \
                patch.object(actions, "read_screen", return_value=PAGE):
            hit = SimpleNamespace(hit=True, box=[464, 135, 32, 30])
            self.assertFalse(lookbook.like_accept(liked)(page_frame(), lambda name: hit))

    def test_an_already_liked_first_card_is_reported_and_never_tapped(self):
        rt = self.rt()
        self.assertTrue(self.like(rt, views=[(lookbook.View(52, 117, lookbook.LIKED), F0)]))
        self.assertEqual(self.taps, [])
        self.assertIsNone(self.record())
        self.assertTrue(any("已经点过赞" in text and "没有换别的卡" in text for text in rt.logs), rt.logs)
        self.to_hud.assert_called_once()

    def test_each_outcome_after_the_tap_other_than_success_is_the_designed_stop(self):
        for name, after, words in (
                ("votes down", lookbook.View(51, 117, lookbook.LIKED), "剩余投票次数变了"),
                ("votes up", lookbook.View(53, 117, lookbook.LIKED), "剩余投票次数变了"),
                ("thumb not red", lookbook.View(52, 117, lookbook.UNLIKED), "拇指没有变成"),
                ("count unchanged", lookbook.View(52, 116, lookbook.LIKED), "点赞数不是正好多 1"),
                ("count down", lookbook.View(52, 115, lookbook.LIKED), "点赞数不是正好多 1"),
                ("count up 2", lookbook.View(52, 118, lookbook.LIKED), "点赞数不是正好多 1")):
            with self.subTest(case=name):
                self.setUp()
                rt = self.rt()
                order = []
                rt.diagnostic = Mock(side_effect=lambda *a, **k: order.append("saved"))
                self.ended.side_effect = lambda _rt: order.append("ended")
                with self.assertRaises(lookbook.Stop) as caught:
                    self.like(rt, views=[(BEFORE, F0), (after, F1)])
                self.assertIn(words, str(caught.exception))
                self.assertEqual(order, ["saved", "ended"])
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], F1)
                self.assertEqual(len(self.taps), 1)  # no second tap, ever
                self.assertEqual(set(self.record()), {lookbook.KEY})
                self.to_hud.assert_called_once_with(rt, single=True)  # 星绘图册's own back arrow

    def test_after_the_tap_an_unsettled_or_other_screen_stops_without_the_way_back(self):
        rt = self.rt()
        with self.assertRaises(lookbook.Stop):
            self.like(rt, views=[(BEFORE, F0), lookbook.Stop("点赞之后的星绘图册一直读不稳", ["fz"])],
                      screen=Screen("unknown", {}))
        self.to_hud.assert_not_called()  # not on 星绘图册: nothing tapped
        self.ended.assert_called_once_with(rt)
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "fz")
        self.setUp()
        rt = self.rt()
        with self.assertRaises(RuntimeError):
            self.like(rt, views=[(BEFORE, F0), RuntimeError("lost")])
        self.ended.assert_called_once_with(rt)

    def test_the_tapped_card_is_kept_and_the_same_card_shown_grey_is_never_tapped(self):
        self.assertTrue(self.like(self.rt()))
        kept = json.loads(lookbook.card_path(self.root, Binding()).read_text("utf-8"))["hash"]
        self.assertEqual(kept, lookbook.card_hash(F0))
        self.record_file.unlink()  # a new game day
        rt = self.rt()
        with self.assertRaises(claim_records.StepNotDone) as caught:
            self.like(rt)  # the same picture, grey again: before the tap, the task may walk back (risk 709)
        self.assertIsInstance(caught.exception.error, lookbook.Stop)
        self.assertIn("上次点过赞的那张", str(caught.exception.error))
        self.assertIs(caught.exception.error.frames[0], F0)
        self.assertEqual(len(self.taps), 1)
        self.assertIsNone(self.record())  # nothing written either
        other = F0.copy()
        other[175:245, 200:330] = (30, 30, 30)  # another picture
        self.assertFalse(lookbook.same_card(kept, lookbook.card_hash(other)))
        self.assertTrue(self.like(self.rt(), views=[(BEFORE, other), (AFTER, F1)]))
        self.assertEqual(len(self.taps), 2)

    def test_the_same_card_lifted_a_few_px_is_still_the_same(self):
        photo = background("noisy").astype(np.uint8)
        lifted = np.roll(photo, -4, axis=0)  # the selection frame lifts the card (12-10: the count row 12 px)
        a, b = lookbook.card_hash(photo), lookbook.card_hash(lifted)
        self.assertNotEqual(a, b)
        self.assertTrue(lookbook.same_card(a, b))
        self.assertFalse(lookbook.same_card(a, lookbook.card_hash(np.roll(photo, 60, axis=1))))

    def test_an_unreadable_card_file_does_not_block_the_like(self):
        path = lookbook.card_path(self.root, Binding())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json", encoding="utf-8")
        self.assertTrue(self.like(self.rt()))
        self.assertEqual(len(self.taps), 1)

    def test_a_like_recorded_today_is_not_given_again(self):
        self.set_record(datetime.now(timezone.utc).isoformat(timespec="seconds"))
        rt = self.rt()
        self.assertTrue(self.like(rt))
        self.opened.assert_not_called()
        self.assertEqual(self.taps, [])

    def test_an_earlier_days_record_is_cleared_and_todays_like_given(self):
        self.set_record((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds"))
        self.assertTrue(self.like(self.rt()))
        self.assertEqual(len(self.taps), 1)
        self.assertNotIn("dev", self.record()[lookbook.KEY])

    def test_the_dev_override_lets_one_run_past_today_only_on_that_game_day(self):
        from account_state import game_day
        today = str(game_day())
        self.set_record(datetime.now(timezone.utc).isoformat(timespec="seconds"))
        with patch.dict(os.environ, {lookbook.DEV_AGAIN_ENV: "2001-01-01"}):
            self.assertTrue(self.like(self.rt()))
        self.assertEqual(self.taps, [])  # another day's value: no override
        with patch.dict(os.environ, {lookbook.DEV_AGAIN_ENV: today}):
            self.assertTrue(self.like(self.rt()))
            self.assertEqual(len(self.taps), 1)
            self.assertTrue(self.record()[lookbook.KEY]["dev"])
            self.assertTrue(self.like(self.rt()))  # the dev run's own mark: refused again
            self.assertEqual(len(self.taps), 1)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(lookbook.DEV_AGAIN_ENV, None)
            self.assertTrue(self.like(self.rt()))
        self.assertEqual(len(self.taps), 1)

    def test_a_void_binding_after_opening_sends_nothing(self):
        with self.assertRaises(lookbook.Stop):
            self.like(self.rt(), binding=Binding(valid=False))
        self.assertEqual(self.taps, [])
        self.assertIsNone(self.record())

    def test_a_refused_tap_takes_the_record_back(self):
        self.assertIsNone(self.like(self.rt(), tap=self.tap(False, sends=False)))
        self.assertEqual(self.record(), {})
        self.ended.assert_not_called()

    def test_a_refusal_proven_unsent_and_taken_back_is_step_not_done(self):
        """Risk 709: a refused like tap (nothing sent, its record taken back) is StepNotDone; a moved count, a kept
        record or another error stays final."""
        refusal = pages.FrameMismatch("x", PAGE, "f", None)
        with self.assertRaises(claim_records.StepNotDone) as caught:
            self.like(self.rt(), tap=self.tap(refusal, sends=False))
        self.assertIs(caught.exception.error, refusal)
        self.assertEqual(self.record(), {})
        self.assertFalse(lookbook.card_path(self.root, Binding()).exists())  # the card file taken back too
        self.ended.assert_not_called()
        with self.subTest("the count moved"):
            with self.assertRaises(pages.FrameMismatch):
                self.like(self.rt(), tap=self.tap(refusal, sends=True))
            self.assertEqual(set(self.record()), {lookbook.KEY})
            self.ended.assert_called_once()
        self.record_file.unlink()
        lookbook.card_path(self.root, Binding()).unlink()
        self.ended.reset_mock()
        with self.subTest("the record kept"):
            with patch.object(lookbook.LikeRecord, "clear", side_effect=RecordError("x")):
                with self.assertRaises(pages.FrameMismatch):
                    self.like(self.rt(), tap=self.tap(refusal, sends=False))
            self.ended.assert_not_called()
        self.record_file.unlink()
        lookbook.card_path(self.root, Binding()).unlink(missing_ok=True)
        with self.subTest("another error"):
            with self.assertRaises(RuntimeError):
                self.like(self.rt(), tap=self.tap(RuntimeError("x"), sends=False))

    def test_a_stop_on_the_way_to_the_card_is_step_not_done(self):
        """Risk 709: the first card never reading steadily (12-11 13:06), or the page not opening as expected, is
        StepNotDone with nothing recorded; the account check is final."""
        unsteady = lookbook.Stop("星绘图册第一张卡（投票次数、点赞数、拇指）一直读不稳", ["f"])
        with self.assertRaises(claim_records.StepNotDone) as caught:
            self.like(self.rt(), views=[unsteady])
        self.assertIs(caught.exception.error, unsteady)
        self.assertIsNone(self.record())
        mismatch = pages.FrameMismatch("x", PAGE, "f", None)
        self.opened.side_effect = mismatch
        with self.assertRaises(claim_records.StepNotDone):
            self.like(self.rt())
        self.opened.side_effect = RuntimeError("x")
        with self.assertRaises(RuntimeError):
            self.like(self.rt())
        self.opened.side_effect = None
        with self.assertRaises(lookbook.Stop) as caught:
            self.like(self.rt(), binding=Binding(valid=False))
        self.assertNotIsInstance(caught.exception, claim_records.StepNotDone)
        self.assertEqual(self.taps, [])

    def test_a_like_taken_back_restores_the_card_kept_before(self):
        path = lookbook.card_path(self.root, Binding())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"hash": "ab", "at": "x"}', encoding="utf-8")
        with self.assertRaises(claim_records.StepNotDone):
            self.like(self.rt(), tap=self.tap(pages.FrameMismatch("x", PAGE, "f", None), sends=False))
        self.assertEqual(path.read_text(encoding="utf-8"), '{"hash": "ab", "at": "x"}')

    def test_a_stop_after_the_tap_is_never_step_not_done(self):
        rt = self.rt()
        with self.assertRaises(lookbook.Stop) as caught:
            self.like(rt, views=[(BEFORE, F0), lookbook.Stop("x", ["g"])])
        self.assertIn("点了一次赞之后", str(caught.exception))
        self.ended.assert_called()

    def test_an_error_after_an_input_went_out_keeps_the_record_and_ends_the_run(self):
        rt = self.rt()
        with self.assertRaises(RuntimeError):
            self.like(rt, tap=self.tap(RuntimeError("lost"), sends=True))
        self.assertEqual(set(self.record()), {lookbook.KEY})
        self.ended.assert_called_once_with(rt)

    def test_a_record_that_cannot_be_written_sends_nothing(self):
        with patch.object(lookbook.LikeRecord, "mark_card", side_effect=RecordError("x")):
            with self.assertRaises(RecordError):
                self.like(self.rt())
        self.assertEqual(self.taps, [])

    def test_a_page_that_does_not_open_sends_nothing_more(self):
        self.opened.return_value = False
        self.assertIsNone(self.like(self.rt()))
        self.assertEqual(self.taps, [])
        self.assertIsNone(self.record())


class LikeBindingTests(unittest.TestCase):
    """lookbook.like's tap with LikeTests' helpers (that class is at its size limit)."""
    setUp, record_file, record, rt, like = LikeTests.setUp, LikeTests.record_file, LikeTests.record, LikeTests.rt, \
        LikeTests.like
    set_record, tap = LikeTests.set_record, LikeTests.tap

    def test_a_stop_screen_after_the_like_ends_the_run_without_a_back_arrow(self):
        """Review r2, 3: after the tap, the 「重复登录提醒」 (or its check not run) on the way to the after-view: the
        frame saved, the run ended, and no way back is tapped even though 星绘图册 reads again (other stops after the
        tap still go back by the page's own arrow)."""
        from android import actions as android_actions
        for error, back in ((pages.DuplicateLogin("f"), False),
                            (pages.DuplicateLogin("f", android_actions.DUPLICATE_UNCHECKED_STOP), False),
                            (pages.FrameMismatch("x", PAGE, "f", None), True)):
            with self.subTest(error=str(error)[:12]):
                self.to_hud.reset_mock()
                self.ended.reset_mock()
                self.record_file.unlink(missing_ok=True)
                lookbook.card_path(self.root, Binding()).unlink(missing_ok=True)
                with self.assertRaises(lookbook.Stop):
                    self.like(self.rt(), views=[(BEFORE, F0), error])
                self.assertEqual(self.to_hud.called, back)
                self.ended.assert_called()

    def test_a_refused_dev_override_tap_puts_todays_entry_back(self):
        """Risk 730 (lead 128, review claim 32): the dev override (DEV_AGAIN_ENV) lets a run past today's like and
        its mark replaces today's entry; a refused tap proven unsent takes the mark back by putting today's entry
        back, never by removing it, so a later ordinary run still finds today's like and taps nothing. The day's
        predicates are pinned (no host clock)."""
        self.set_record("2026-12-14T01:00:00+00:00", card=1, hash="ab")
        original = self.record()
        with patch.object(lookbook, "dev_again", return_value=True), \
                patch("android.daily.sent_on_earlier_day", return_value=False):
            self.assertIsNone(self.like(self.rt(), tap=self.tap(False, sends=False)))
            self.assertEqual(self.record(), original)
        with patch("android.daily.sent_on_earlier_day", return_value=False):
            self.assertTrue(self.like(self.rt()))  # an ordinary run afterwards: today's like found
        self.assertEqual(len(self.taps), 1)  # only the refused dev run's attempt

    def test_a_focus_change_before_the_like_tap_voids_the_account_and_sends_nothing(self):
        """Risk 728 (lead 128, review claim 29): the account told at the start is checked before the record; a focus
        change after it voids the binding, and tap_on_page then decides again on new frames. The thumb's accept wants
        the binding still held on each tap frame: nothing sent, the record taken back, and the stop final (review r1,
        2: no StepNotDone, so the wish task does not walk on with the account void)."""
        binding, hit = Binding(), SimpleNamespace(hit=True, box=[464, 135, 32, 30])

        def tap_on_page(rt, title, node, **kwargs):  # the new round after the focus change, on a frame that fits
            binding.valid_ = False
            with patch.object(lookbook, "page_view", return_value=BEFORE), \
                    patch.object(lookbook, "thumb_unliked", return_value=([463, 134, 32, 30], None)), \
                    patch.object(actions, "read_screen", return_value=PAGE):
                binding.valid_ = True
                self.assertTrue(kwargs["accept"](F0, lambda *_args: hit))  # control: the same frame, the account held
                binding.valid_ = False
                if not kwargs["accept"](F0, lambda *_args: hit):
                    raise pages.FrameMismatch("x", PAGE, F0, None)
            self.sent += 1
            return True
        with self.assertRaises(pages.FrameMismatch):
            self.like(self.rt(), tap=tap_on_page, binding=binding)
        self.assertEqual(self.sent, 0)
        self.assertEqual(self.record(), {})


class SwitchTests(unittest.TestCase):
    def test_only_xinghai_and_only_with_its_switch_on(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = logger(rt)
        binding = Binding()
        with patch.object(options, "switch_on", return_value=True) as switch, patch.object(lookbook, "like") as like:
            self.assertTrue(daily.like_first(rt, daily.ZHAOXI, binding))
        switch.assert_not_called()
        like.assert_not_called()
        with patch.object(options, "switch_on", return_value=False) as switch, patch.object(lookbook, "like") as like:
            self.assertTrue(daily.like_first(rt, daily.XINGHAI, binding))
        switch.assert_called_once_with(rt, options.XINGHAI_LIKE)
        like.assert_not_called()
        with patch.object(options, "switch_on", return_value=True), \
                patch.object(lookbook, "like", return_value=True) as like:
            self.assertTrue(daily.like_first(rt, daily.XINGHAI, binding))
        self.assertIs(like.call_args.args[2], binding)
        with patch.object(options, "switch_on", return_value=True), patch.object(lookbook, "like", return_value=None):
            self.assertFalse(daily.like_first(rt, daily.XINGHAI, binding))

    def test_the_designed_stop_fails_the_task_with_its_frames(self):
        rt = SimpleNamespace(stopped=False, logs=[], diagnostic=Mock())
        rt.log = logger(rt)
        with patch.object(daily, "collect", side_effect=lookbook.Stop("点了一次赞之后", ["a"])), \
                patch("android.device.android_user_stop", return_value=False):
            self.assertFalse(daily.run(rt, daily.XINGHAI))
        self.assertEqual([c.kwargs["image"] for c in rt.diagnostic.call_args_list], ["a"])
        self.assertTrue(any("点了一次赞之后" in text and "本项未完成" in text for text in rt.logs), rt.logs)

    def test_the_switch_and_the_nodes(self):
        self.assertIn(options.XINGHAI_LIKE, options.SWITCHES)
        node = json.loads((ROOT / "resource_android/pipeline/android_options.json").read_text("utf-8"))[
            options.XINGHAI_LIKE]
        self.assertEqual((node["recognition"], node["action"], node["enabled"]), ("DirectHit", "DoNothing", False))
        nodes = json.loads((ROOT / "resource_android/pipeline/android_lookbook.json").read_text("utf-8"))
        self.assertEqual(nodes[lookbook.MENU_LOOKBOOK]["expected"], "^星绘图册$")
        like = nodes[lookbook.LIKE]
        self.assertEqual(tuple(like["roi"]), lookbook.LIKE_ROI)
        x, y, w, h = like["roi"]
        px, py = lookbook.THUMB_PLACE
        self.assertEqual((x, y, x + w, y + h), (px - 6, py - 6, px + 32 + 6, py + 30 + 6))  # the slot exactly


if __name__ == "__main__":
    unittest.main()

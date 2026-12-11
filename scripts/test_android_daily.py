"""Android 朝夕心愿 / 星海拾光 rewards (agent/host/android/daily.py): python scripts/test_android_daily.py"""
from __future__ import annotations

import itertools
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

from android import actions, daily, pages  # noqa: E402
from android.actions import Screen  # noqa: E402

FIXTURES = ROOT / "scripts/fixtures/android"
# Composing a 1280x720 frame from UID-free crops of the device frames, each put back where it was cut. Shared with the
# framework check below (run in a fresh interpreter), hence a source string.
COMPOSE = r'''
import cv2
import numpy as np

PLACES = {"daily_title.png": (0, 0), "daily_tabs_zhaoxi.jpg": (15, 100), "daily_tabs_xinghai.jpg": (15, 100),
          "daily_refresh.png": (1095, 45), "daily_circles_lit.png": (1162, 115),
          "daily_circles_claimed.png": (1162, 115), "daily_circles_locked.png": (1162, 115),
          "daily_left_zhaoxi.jpg": (15, 585), "daily_left_xinghai.jpg": (15, 585),
          "daily_right_zhaoxi_check.jpg": (700, 585), "daily_right_zhaoxi_go.jpg": (700, 585),
          "daily_right_xinghai.jpg": (700, 585), "calendar_title.png": (0, 0), "calendar_cards.jpg": (140, 340),
          "daily_layer_tabs_zhaoxi.jpg": (15, 100), "daily_layer_tabs_xinghai.jpg": (15, 100),
          "daily_layer_column_zhaoxi.jpg": (1160, 100), "daily_layer_column_xinghai.jpg": (1160, 100),
          "monthly_layer_tabs.jpg": (15, 100), "monthly_layer_column.jpg": (1160, 100),
          "reward_layer_title.png": (540, 140), "reward_layer_hint.png": (520, 620),
          "redeem_success_layer.jpg": (230, 140),
          "daily_xinghai_open_tabs.jpg": (15, 100), "daily_xinghai_open_left.jpg": (15, 585),
          "daily_xinghai_open_right.jpg": (700, 585), "daily_xinghai_open_circles.png": (1162, 115),
          "daily_column_zhaoxi_30.png": (1086, 100), "daily_column_xinghai_30.png": (1086, 100),
          "daily_column_xinghai_2nd.png": (1086, 100),
          "daily_circle0_claimed.png": (1173, 404), "daily_title_fading_30.png": (0, 0),
          "daily_column_zhaoxi_30_claimed_preview.png": (880, 340),
          "daily_column_xinghai_claimed_preview.png": (880, 340),
          "daily_column_zhaoxi_200_label_a.png": (1040, 100), "daily_column_zhaoxi_200_label_b.png": (1040, 100)}
# The reward column is game 3.0's (device session 2: 朝夕心愿 at 100 with the 100 circle lit and the score pointer
# beside it, 星海拾光 at 0 with no pointer; the band x < 1181, y 285-340 blacked out of the crops); the tabs and the
# description panel are 2.11 crops, which read the same as on the 3.0 frames. "zhaoxi claimed" puts device run 2's
# claimed 100 circle (the 2.11 look, which 3.0 showed the same in device session 3c) into the 3.0 column with the
# pointer beside it (3.0 has not shown that: 每日灵感 reopened after a claim). "zhaoxi claimed preview" is session 3c's
# real 3.0 column after the claim and the layer (x 880-1280, y 340-560 of the after-capture): the claimed 100 circle
# with its reward preview open over the score's digits and pointer. "xinghai 500" is device session 7's 星海拾光 column
# (2026-12-05, the same place and blacked-out band): every circle claimed, 「500」 beside the 500 circle with 星海拾光's
# own pointer (a white and lavender four-point sparkle, not 朝夕心愿's gold star; daily_score_pointer_xinghai.png).
# "xinghai claimed preview" is the whole-preset client run's failure record (2026-12-06 19:04, x 880-1280, y 340-500 of
# the JPEG, below its masked band): 星海拾光's claimed 100 circle with a two-tile reward preview open over the pointer,
# 14 px higher than session 3c's three-tile one. "zhaoxi lit 200 a/b" are the two stop frames of risk 398 (2026-12-10
# 05:03:35 and 05:04:38, x 1040-1240, y 100-480, the same band blacked out): 朝夕心愿 at 200 with the 100 and 200
# circles lit and the 200 wish bottle's 「★200」 drifted beside the score, the OCR reading 「2200」 and 「20200」 there.
PAGES = {
    # session 2 (100 lit), device run 1 (the 立即前往 wish selected), the claimed circle (composed), 星海拾光 at 0
    "zhaoxi lit": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png", "daily_left_zhaoxi.jpg",
                   "daily_right_zhaoxi_check.jpg"),
    "zhaoxi lit go": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png", "daily_left_zhaoxi.jpg",
                      "daily_right_zhaoxi_go.jpg"),
    "zhaoxi lit 200 a": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_200_label_a.png", "daily_left_zhaoxi.jpg",
                         "daily_right_zhaoxi_check.jpg"),
    "zhaoxi lit 200 b": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_200_label_b.png", "daily_left_zhaoxi.jpg",
                         "daily_right_zhaoxi_check.jpg"),
    "zhaoxi claimed": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png", "daily_circle0_claimed.png",
                       "daily_left_zhaoxi.jpg", "daily_right_zhaoxi_go.jpg"),
    "zhaoxi claimed preview": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png",
                               "daily_column_zhaoxi_30_claimed_preview.png", "daily_left_zhaoxi.jpg",
                               "daily_right_zhaoxi_go.jpg"),
    "xinghai": ("daily_tabs_xinghai.jpg", "daily_column_xinghai_30.png", "daily_left_xinghai.jpg",
                "daily_right_xinghai.jpg"),
    "xinghai 500": ("daily_tabs_xinghai.jpg", "daily_column_xinghai_2nd.png", "daily_left_xinghai.jpg",
                    "daily_right_xinghai.jpg"),
    "xinghai claimed preview": ("daily_tabs_xinghai.jpg", "daily_column_xinghai_30.png",
                                "daily_column_xinghai_claimed_preview.png", "daily_left_xinghai.jpg",
                                "daily_right_xinghai.jpg"),
    # Codex p7-fit review round 1, finding 1: 朝夕心愿's tab and panel over 星海拾光's 500 column (a switch half drawn):
    # 星海拾光's pointer in the column: no score and no view for 朝夕心愿 (classify: "mixed")
    "zhaoxi over xinghai 500": ("daily_tabs_zhaoxi.jpg", "daily_column_xinghai_2nd.png", "daily_left_zhaoxi.jpg",
                                "daily_right_zhaoxi_go.jpg"),
    # 朝夕心愿 at 0 (composed: 朝夕心愿's tabs and panel, 星海拾光's 3.0 column at 0, no pointer): nothing reached
    "zhaoxi none": ("daily_tabs_zhaoxi.jpg", "daily_column_xinghai_30.png", "daily_left_zhaoxi.jpg",
                    "daily_right_zhaoxi_go.jpg"),
    # the 朝夕心愿 tab over 星海拾光's content (a tab switch half done): no view
    "mixed": ("daily_tabs_zhaoxi.jpg", "daily_column_xinghai_30.png", "daily_left_xinghai.jpg",
              "daily_right_xinghai.jpg"),
}


def logger(rt):
    """``rt.log`` as AndroidRuntime.log takes it: the detail lines (daily.claim's claim reads, plan risk 703) kept apart
    in ``rt.details``, the shown lines in ``rt.logs`` as before."""
    rt.details = []
    return lambda text, *, detail=False, ui_text=None, live=False: (rt.details if detail else rt.logs).append(text)


def compose(fixtures, names, background=(60, 40, 45)):
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[:] = background
    for name in names:
        image = cv2.imread(str(fixtures / name))
        x, y = PLACES[name]
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame


def page(fixtures, name):
    return compose(fixtures, ("daily_title.png", "daily_refresh.png", *PAGES[name]))


# The 「恭喜获得」 layer. No layer over 每日灵感 was saved on the device: daily_layer_* are the device frames of
# 朝夕心愿 (device run 2, after the claim) and 星海拾光 put under the blur and dim fitted on 奇迹之旅 device run 1
# (daily.UNDER_CELLS); monthly_layer_* are crops of that run's real layer frame over 奇迹之旅, and
# redeem_success_layer.jpg the real layer after a redeemed code (redeem device run 2): layers over other pages.
LAYERS = {"zhaoxi": ("daily_layer_tabs_zhaoxi.jpg", "daily_layer_column_zhaoxi.jpg"),
          "xinghai": ("daily_layer_tabs_xinghai.jpg", "daily_layer_column_xinghai.jpg"),
          "monthly": ("monthly_layer_tabs.jpg", "monthly_layer_column.jpg")}


def xinghai_open(fixtures):
    # d-xinghai-open-0.png (2.11 survey): 星海拾光 settled, its score under the circles read 「0.」 (a sparkle beside the
    # 0); 3.0 reads no score there (no pointer: 0).
    return compose(fixtures, ("daily_title.png", "daily_refresh.png", "daily_xinghai_open_tabs.jpg",
                              "daily_xinghai_open_left.jpg", "daily_xinghai_open_right.jpg",
                              "daily_xinghai_open_circles.png"))


def layer(fixtures, name):
    if name == "redeem":
        return compose(fixtures, ("redeem_success_layer.jpg",), background=(40, 35, 45))
    return compose(fixtures, (*LAYERS[name], "reward_layer_title.png", "reward_layer_hint.png"), background=(30, 28, 36))
'''
exec(COMPOSE)


def hit(box, text=""):
    return SimpleNamespace(hit=True, box=box, best_result=SimpleNamespace(text=text, box=box))


def rows(*items):
    found = [SimpleNamespace(text=text, box=box) for text, box in items]
    return SimpleNamespace(hit=True, box=found[0].box, best_result=found[0], filtered_results=found)


MISS = SimpleNamespace(hit=False, box=None, best_result=None)
BACK = [37, 22, 40, 40]
TAB_BOXES = {daily.ZHAOXI: [44, 182, 88, 28], daily.XINGHAI: [45, 317, 88, 28]}
CARD_BOXES = {daily.ZHAOXI: [178, 366, 91, 28], daily.XINGHAI: [178, 645, 92, 30]}
LIT_BOX = [1174, 406, 47, 49]  # where the real ColorMatch finds the lit 100 circle
GO = ("立即前往", [1076, 678, 104, 28])
FRAMES = {name: page(FIXTURES, name) for name in PAGES}
HUD = Screen("hud", {"duck": [30, 18, 54, 54]})
HUD_SCREEN = (HUD, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
UNKNOWN = Screen("unknown", reason="认不出当前画面")


def page_recognizer(name, score, *, words=(), lit=None, pointer=None, refresh=True, digits=None):
    """``recognize`` for the composed page ``name``: the OCR nodes as the real framework reads them there. The score
    as game 3.0 shows it: no pointer at 0; else the pointer beside the circle the score names (beside the 100 circle
    for a text that is no score, e.g. 「1OO」) and ``score`` read as its digits. The pointer is the page's own tab's
    unless ``pointer`` names the tab whose pointer the column shows; ``digits``: the score's OCR text, when not
    ``score`` itself."""
    tab = daily.XINGHAI if name in ("xinghai", "xinghai 500", "xinghai claimed preview", "xinghai lit") else daily.ZHAOXI
    lit = (name.startswith("zhaoxi lit")) if lit is None else lit
    row = daily.CIRCLE_YS[score // 100 - 1] if isinstance(score, int) and 100 <= score <= 500 else daily.CIRCLE_YS[0]
    nodes = {actions.BACK_ARROW: hit(BACK), **{node: hit(TAB_BOXES[mode]) for mode, node in daily.TAB_NODES.items()}}
    if refresh:
        nodes[daily.REFRESH] = hit([1115, 55, 103, 23], "每日4点刷新")
    if score != 0:
        nodes[daily.POINTERS[pointer or tab]] = hit([1138, row - 15, 32, 32])
        nodes[daily.SCORE] = hit([1094, row - 14, 42, 28], digits or str(score))
    if name in ("xinghai", "xinghai 500", "xinghai claimed preview", "xinghai lit", "mixed"):
        nodes[daily.SHOP_LABEL] = hit([37, 668, 75, 22], "星光小铺")
    if words:
        nodes[daily.DAILY_WORDS] = rows(*words)

    def recognize(node, override=None):
        if node == daily.CIRCLE_LIT:
            return hit(LIT_BOX) if lit and override == {"roi": daily.circle_roi(0)} else MISS
        return nodes.get(node, MISS)
    return recognize


def daily_page(name, score, **kwargs):
    return Screen("page", {"back": BACK}, title=daily.TITLE), FRAMES[name], page_recognizer(name, score, **kwargs)


PREVIEW_PAGE = daily_page("zhaoxi claimed preview", 0)  # no pointer found (under the preview)
XINGHAI_PREVIEW_PAGE = daily_page("xinghai claimed preview", 0)
# 星海拾光 at 100 with the 100 circle lit (never seen on the device: composed, 朝夕心愿's lit circle put into 星海拾光's
# column, the sparkle pointer beside it); the claim's page before the tap.
FRAMES["xinghai lit"] = FRAMES["xinghai"].copy()
FRAMES["xinghai lit"][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27, daily.CIRCLE_X - 26:daily.CIRCLE_X + 27] = \
    FRAMES["zhaoxi lit"][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27, daily.CIRCLE_X - 26:daily.CIRCLE_X + 27]
XINGHAI_LIT_PAGE = (Screen("page", {"back": BACK}, title=daily.TITLE), FRAMES["xinghai lit"],
                    page_recognizer("xinghai lit", 100, lit=True))
# 朝夕心愿's tab and panel over 星海拾光's 500 column, its sparkle found (Codex p7-fit review rounds 1 and 2)
MIXED = daily_page("zhaoxi over xinghai 500", 500, pointer=daily.XINGHAI)
# Review round 3: 星海拾光's tab over navy circles with 朝夕心愿's pointer; the claimed 100 circle's preview over the
# pointer place with 星海拾光's pointer at 500; the mixed frame with its refresh label not read.
MIXED_PAGES = (MIXED, daily_page("xinghai", 100, pointer=daily.ZHAOXI),
               daily_page("zhaoxi claimed preview", 500, pointer=daily.XINGHAI),
               daily_page("zhaoxi over xinghai 500", 500, pointer=daily.XINGHAI, refresh=False))
CLAIMED_PAGE = daily_page("zhaoxi claimed", 100)


# 星海拾光 with its score unreadable (the pointer found, its digits read 「0.」).
XINGHAI_OPEN = (Screen("page", {"back": BACK}, title=daily.TITLE), xinghai_open(FIXTURES),
                page_recognizer("xinghai", "0.", lit=False))
CALENDAR = (Screen("page", {"back": BACK}, title=daily.CALENDAR), np.zeros((720, 1280, 3), np.uint8),
            lambda node, override=None: {actions.BACK_ARROW: hit(BACK),
                                         **{n: hit(CARD_BOXES[m]) for m, n in daily.CARD_NODES.items()}}.get(node, MISS))
LAYER_TEXTS = {daily.LAYER_TITLE: hit([570, 165, 136, 42], "恭喜获得"),
               daily.LAYER_HINT: hit([569, 640, 140, 19], "点击空白区域继续")}
LAYER_FRAMES = {name: layer(FIXTURES, name) for name in (*LAYERS, "redeem")}
# The layer's texts read on each of them (the framework check below reads them for real).
LAYER_SCREENS = {name: (UNKNOWN, frame, lambda node, override=None: LAYER_TEXTS.get(node, MISS))
                 for name, frame in LAYER_FRAMES.items()}
LAYER = LAYER_SCREENS["zhaoxi"]
SHOP = (Screen("page", {"back": BACK}, title="商城"), np.zeros((720, 1280, 3), np.uint8),
        lambda node, override=None: hit(BACK) if node == actions.BACK_ARROW else MISS)
BLANK = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
# 每日灵感 fading in (game 3.0, session 2: ~0.6 s after the card tap): its back arrow matched but dimmed, nothing else.
FADING = (Screen("unknown", reason="返回箭头被压暗了"), np.zeros((720, 1280, 3), np.uint8),
          lambda node, override=None: hit(BACK) if node == actions.BACK_ARROW else MISS)


def overlay_task(entry):
    """The Android task ``entry`` of build/android/interface-overlay.json: the old task list (agent/host/android/
    tasks.json, gone with the port) became these preview tasks, its notes their descriptions (step P3)."""
    data = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
    return next(task for task in data["task"] if task["entry"] == entry)


class Game:
    """The 奇想日历 -> 每日灵感 screens, reacting to the taps the real pages helpers send. ``pages``: per tab, the
    page shown (a ``daily_page`` tuple); ``after_claim``: the frames shown after the claim tap, one per capture, before
    the claimed page ("layer": the layer over this tab stays until the blank tap); ``claimed``: the page after the
    claim; ``dismiss_closes``: whether the blank tap closes the layer; ``after_card``: frames before the page opens;
    ``after_back``: frames shown after the first back arrow, one per capture, before the page it leads to;
    ``after_dismiss``: frames shown after the blank tap, one per capture, before the page (or the layer) again;
    ``after_shortcut``: frames shown after the 奇想日历 shortcut, one per capture, before 奇想日历. ``sources``: the
    frame each tap was sent with (its confirming frame).
    The page after the claim is session 3c's by default: the claimed circle with its preview over the pointer."""

    def __init__(self, tab=daily.ZHAOXI, *, page=None, claimed=None, after_claim=(), dismiss_closes=True,
                 after_card=(), start=None, opens_on=None, after_back=None, after_dismiss=(), after_shortcut=()):
        self.where, self.tab, self.taps, self.sources = "hud", tab, [], []
        self.after_shortcut = list(after_shortcut)
        self.page = page or daily_page("zhaoxi lit", 100)
        self.claimed = claimed or PREVIEW_PAGE
        self.other = daily_page("xinghai", 0) if tab == daily.ZHAOXI else daily_page("zhaoxi none", 0)
        self.opens_on = opens_on or tab
        self.after_claim, self.after_card, self.dismiss_closes = list(after_claim), list(after_card), dismiss_closes
        self.after_back, self.after_dismiss = after_back, list(after_dismiss)
        self.queue = [start] if start else []
        self.sent = 0

    def screen_now(self, rt):
        if self.queue:
            item = self.queue.pop(0)
            if item == "layer":
                self.where = "layer"
            else:
                return item
        return {"hud": (HUD, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS),
                "calendar": CALENDAR, "layer": LAYER_SCREENS[self.tab], "page": self.page,
                "other": self.other}[self.where]

    def shortcut(self, rt, action, words=None):
        assert action == "calendar" and self.where == "hud" and words == daily.DAILY_PATTERN
        self.taps.append("calendar")
        self.where = "calendar"
        if self.after_shortcut:
            self.queue = list(self.after_shortcut)
        return True

    def click(self, name, target, source_frame, _not_after=None):  # _not_after: the confirmation's deadline
        assert name == "Click"
        self.sent += 1  # the input count (host.DeviceInputState.inputs) moves with every tap sent
        self.sources.append(source_frame)
        if target == list(daily.DISMISS_POINT):
            self.taps.append("dismiss")
            if self.dismiss_closes:
                self.where = "page"
            self.queue = list(self.after_dismiss)
            return True
        if target == BACK:
            self.taps.append("back")
            self.where = {"page": "calendar", "other": "calendar", "calendar": "hud"}[self.where]
            if self.after_back is not None:
                self.queue, self.after_back = list(self.after_back), None
            return True
        if target == LIT_BOX:
            self.taps.append("claim")
            self.page = self.claimed
            self.queue = list(self.after_claim)
            return True
        for mode, box in CARD_BOXES.items():
            if target == box and self.where == "calendar":
                self.taps.append(f"card {mode}")
                self.where = "page" if self.opens_on == self.tab else "other"
                self.queue = list(self.after_card)
                return True
        for mode, box in TAB_BOXES.items():
            if target == box:
                self.taps.append(f"tab {mode}")
                self.where = "page" if mode == self.tab else "other"
                return True
        raise AssertionError(f"unexpected tap {target}")


def empty_scan(rt, mode, view, binding):
    """android.wish_scan.scan reading nothing (scripts/test_android_wish_scan.py tests the reading itself)."""
    from android import wish_scan
    return wish_scan.Reading(mode, view.score)


KEY = "0123456789abcdef"  # a made-up account key (never derived from a UID here)
CURRENT = []  # the Game being played: its input count is what daily.sent_inputs reads


def play(game, mode=None, fresh=True):
    """daily.run over ``game``; ``fresh``: as a first run (no claim pending: RecordsMixin's record removed)."""
    CURRENT[:] = [game]
    if fresh:
        from android.account import record_path
        record_path(daily.data_root(), KEY, daily.PENDING_NAME).unlink(missing_ok=True)
    rt = SimpleNamespace(stopped=False, logs=[], _frame_still_valid=Mock(return_value=True),
                         pause=Mock(return_value=True), diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3, action=game.click)
    rt.log = logger(rt)
    with patch.object(pages, "screen_now", side_effect=game.screen_now), \
            patch.object(pages, "tap_shortcut", side_effect=game.shortcut), \
            patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
            patch("android.wish_scan.scan", side_effect=empty_scan):
        result = daily.run(rt, mode or game.tab)
    return result, rt


def saved(rt):
    return [call.kwargs["image"] for call in rt.diagnostic.call_args_list]


class LookTests(unittest.TestCase):
    """The colour checks on the device crops (no framework needed)."""

    def test_circle_looks_on_the_device_crops(self):
        lit, claimed, xinghai = FRAMES["zhaoxi lit"], FRAMES["zhaoxi claimed"], FRAMES["xinghai"]
        self.assertEqual([daily.circle_look(lit, i) for i in range(5)], [daily.LIT] + [daily.LOCKED] * 4)
        self.assertEqual([daily.circle_look(claimed, i) for i in range(5)], [daily.CLAIMED] + [daily.LOCKED] * 4)
        self.assertEqual([daily.circle_look(xinghai, i) for i in range(5)], [daily.LOCKED] * 5)
        # Game 3.0 (session 3c): the claimed 100 circle beside its open preview reads claimed.
        self.assertEqual([daily.circle_look(FRAMES["zhaoxi claimed preview"], i) for i in range(5)],
                         [daily.CLAIMED] + [daily.LOCKED] * 4)

    def test_the_reward_preview_is_told_by_its_frame(self):
        # Session 3c: the preview's frame beside the claimed 100 circle (top, bottom and right lines); no preview on
        # any other page, beside any circle.
        frame = FRAMES["zhaoxi claimed preview"]
        top, bottom, right = daily.preview_measures(frame, 0)
        self.assertGreaterEqual(min(top, bottom, right), .75, (top, bottom, right))
        self.assertTrue(daily.preview_open(frame, 0))
        self.assertEqual([daily.preview_open(frame, i) for i in range(1, 5)], [False] * 4)
        for name, other in FRAMES.items():
            if name not in ("zhaoxi claimed preview", "xinghai claimed preview"):
                with self.subTest(page=name):
                    self.assertEqual([daily.preview_open(other, i) for i in range(5)], [False] * 5)
        self.assertFalse(daily.preview_open(XINGHAI_OPEN[1], 0))
        # The client run of 2026-12-06 19:04: 星海拾光's two-tile preview, 14 px higher, read by the same check (its
        # top line 2 px off a bright background); its view's score is covered, not 0.
        xinghai = FRAMES["xinghai claimed preview"]
        top, bottom, right = daily.preview_measures(xinghai, 0)
        self.assertGreaterEqual(min(top, bottom, right), .75, (top, bottom, right))
        self.assertEqual([daily.preview_open(xinghai, i) for i in range(5)], [True] + [False] * 4)
        self.assertEqual(daily.read_view(xinghai, XINGHAI_PREVIEW_PAGE[2]),
                         daily.View(daily.XINGHAI, None, (daily.CLAIMED,) + (daily.LOCKED,) * 4, 0))
        # Each of the three lines is needed: the same frame with one of them painted over is no preview.
        for line, (y0, y1, x0, x1) in {"top": (382, 390, 990, 1180), "bottom": (468, 477, 990, 1180),
                                       "right": (380, 480, 1164, 1175)}.items():
            with self.subTest(painted=line):
                painted = xinghai.copy()
                painted[y0:y1, x0:x1] = painted[y0 - 12:y0 - 12 + (y1 - y0), x0:x1] if line != "right" else \
                    painted[y0:y1, x0 - 30:x0 - 30 + (x1 - x0)]
                self.assertFalse(daily.preview_open(painted, 0), daily.preview_measures(painted, 0))
        # No pointer found under it: the score is covered (None), not 0, and such a view never agrees.
        view = daily.read_view(frame, PREVIEW_PAGE[2])
        self.assertEqual(view, daily.View(daily.ZHAOXI, None, (daily.CLAIMED,) + (daily.LOCKED,) * 4, 0))
        self.assertFalse(view.consistent())
        self.assertIn("100 分的奖励预览开着", view.describe())
        # The pointer read beside another circle: the score is read whatever preview is open.
        self.assertEqual(daily.read_view(frame, page_recognizer("zhaoxi claimed preview", 200)).score, 200)
        # Without a preview, a missing pointer still reads 0.
        self.assertEqual(daily.read_view(FRAMES["zhaoxi claimed"], page_recognizer("zhaoxi claimed", 0)).score, 0)

    def test_anything_else_is_unknown(self):
        frame = FRAMES["zhaoxi lit"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)  # grey
        self.assertEqual(daily.circle_look(frame, 0), daily.UNKNOWN)
        frame[y - 22:y + 23, x - 22:x + 23] = (0, 0, 0)  # nothing there
        self.assertEqual(daily.circle_look(frame, 0), daily.UNKNOWN)
        dimmed = (FRAMES["zhaoxi lit"] * .45).astype(np.uint8)  # under a layer
        self.assertEqual(daily.circle_look(dimmed, 0), daily.UNKNOWN)

    def test_tabs_and_content(self):
        for name, mode in (("zhaoxi lit", daily.ZHAOXI), ("zhaoxi lit go", daily.ZHAOXI), ("xinghai", daily.XINGHAI)):
            with self.subTest(name=name):
                view = daily.read_view(FRAMES[name], page_recognizer(name, 100 if mode == daily.ZHAOXI else 0))
                self.assertEqual(view.tab, mode)
                self.assertTrue(view.consistent())
        self.assertIsNone(daily.read_view(FRAMES["mixed"], page_recognizer("mixed", 0)))
        # Review round 3: the tab is told without the score (d-xinghai-open-0: 星海拾光, score read 「0.」).
        self.assertIsNone(daily.read_view(XINGHAI_OPEN[1], XINGHAI_OPEN[2]))
        self.assertEqual(daily.shown_tab(XINGHAI_OPEN[1], XINGHAI_OPEN[2]), daily.XINGHAI)
        # 星光小铺 not read on 星海拾光 (or read on 朝夕心愿), the score unread, the tabs dimmed: no view.
        recognize = page_recognizer("xinghai", 0)
        self.assertIsNone(daily.read_view(FRAMES["xinghai"], lambda node, override=None: MISS
                                          if node == daily.SHOP_LABEL else recognize(node, override)))
        recognize = page_recognizer("zhaoxi lit", 100)
        self.assertIsNone(daily.read_view(FRAMES["zhaoxi lit"], lambda node, override=None: hit([37, 668, 75, 22])
                                          if node == daily.SHOP_LABEL else recognize(node, override)))
        self.assertIsNone(daily.read_view(FRAMES["zhaoxi lit"], page_recognizer("zhaoxi lit", "1OO")))
        self.assertIsNone(daily.read_view((FRAMES["zhaoxi lit"] * .45).astype(np.uint8),
                                          page_recognizer("zhaoxi lit", 100)))

    def test_the_page_beneath_the_layer(self):
        # Review round 1: only 每日灵感 on the expected tab beneath the layer lets the dismissal tap through.
        expected = {"zhaoxi": {daily.ZHAOXI}, "xinghai": {daily.XINGHAI}, "monthly": set(), "redeem": set()}
        for name, frame in LAYER_FRAMES.items():
            with self.subTest(layer=name):
                self.assertEqual({mode for mode in daily.MODES if daily.layer_over_tab(frame, mode)}, expected[name])
        self.assertFalse(daily.layer_over_tab(np.zeros((720, 1280, 3), np.uint8), daily.ZHAOXI))
        # The 500 and 400 circles glow whatever they show: here lit and claimed (the 100 circle's crops moved up),
        # under the fitted blur and dim (above the band: ~0.33 x + 20).
        import cv2
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        for name in ("zhaoxi lit", "zhaoxi claimed"):
            with self.subTest(circles=name):
                frame = FRAMES[name].copy()
                for index in (3, 4):
                    top = daily.CIRCLE_YS[index]
                    frame[top - 30:top + 30, x - 30:x + 30] = FRAMES[name][y - 30:y + 30, x - 30:x + 30]
                under = (cv2.GaussianBlur(frame, (0, 0), 4) * .33 + 20).astype(np.uint8)
                self.assertTrue(all(daily.gift_glow(under, index) >= daily.UNDER_GLOW for index in (3, 4)))

    def test_the_score_must_agree_with_the_circles(self):
        view = daily.View
        L, C, N, U = daily.LIT, daily.CLAIMED, daily.LOCKED, daily.UNKNOWN
        self.assertTrue(view("zhaoxi", 0, (N,) * 5).consistent())
        self.assertTrue(view("zhaoxi", 300, (L, L, L, N, N)).consistent())
        # Claimed is reached (3.0 showed the 2.11 claimed look in device session 3c).
        self.assertTrue(view("zhaoxi", 300, (C, L, C, N, N)).consistent())
        self.assertTrue(view("zhaoxi", 500, (C,) * 5).consistent())
        self.assertTrue(view("zhaoxi", 100, (C, N, N, N, N)).consistent())
        self.assertFalse(view("zhaoxi", 0, (C, N, N, N, N)).consistent())  # session 3c's reading, no preview told
        # A score covered by a preview never agrees, whatever the circles (only a claim explains it).
        self.assertFalse(view("zhaoxi", None, (C, N, N, N, N), 0).consistent())
        self.assertFalse(view("zhaoxi", None, (N,) * 5, 0).consistent())
        self.assertFalse(view("zhaoxi", 100, (N,) * 5).consistent())  # the survey's frame mid-animation
        self.assertFalse(view("zhaoxi", 0, (L, N, N, N, N)).consistent())
        self.assertFalse(view("zhaoxi", 200, (C, U, N, N, N)).consistent())
        self.assertFalse(view("zhaoxi", 100, (C, L, N, N, N)).consistent())


class ScoreTests(unittest.TestCase):
    """read_score on game 3.0's reward column (fakes; the framework check below reads the real crops)."""

    def recognize(self, pointer=None, digits=None, node=daily.SCORE_POINTER):
        nodes, calls = {}, []
        if pointer is not None:
            nodes[node] = hit(pointer)
        if digits is not None:
            nodes[daily.SCORE] = hit([1094, 415, 42, 28], digits)

        def recognize(node, override=None):
            calls.append((node, override))
            return nodes.get(node, MISS)
        return recognize, calls

    def test_the_digits_just_left_of_the_pointer(self):
        recognize, calls = self.recognize([1138, 414, 32, 32], "100")  # session 2: beside the 100 circle
        self.assertEqual(daily.read_score(recognize, daily.ZHAOXI), 100)
        self.assertIn((daily.SCORE, {"roi": [1086, 414, 56, 32]}), calls)
        # Session 7: 星海拾光's own pointer (the sparkle) beside the 500 circle.
        recognize, calls = self.recognize([1136, 135, 32, 32], "500", daily.SCORE_POINTER_XINGHAI)
        self.assertEqual(daily.read_score(recognize, daily.XINGHAI), 500)
        self.assertIn((daily.SCORE, {"roi": [1086, 135, 54, 32]}), calls)

    def test_the_other_tabs_pointer_is_no_score(self):
        # Codex p7-fit review rounds 1-3: a column showing the other tab's pointer is not this tab's: no score at all
        # (not 0, which navy circles or an open preview could explain), and no back arrow on that frame.
        for mode, node in ((daily.ZHAOXI, daily.SCORE_POINTER_XINGHAI), (daily.XINGHAI, daily.SCORE_POINTER)):
            with self.subTest(mode=mode):
                recognize, _calls = self.recognize([1136, 135, 32, 32], "500", node)
                self.assertIsNone(daily.read_score(recognize, mode))
                self.assertTrue(daily.other_pointer(recognize, mode))
                own, _calls = self.recognize([1136, 135, 32, 32], "500", daily.POINTERS[mode])
                self.assertFalse(daily.other_pointer(own, mode))
                self.assertIsNone(daily.other_pointer(lambda node, override=None: None, mode))
        # Both pointers found (never seen): not this tab's column either, whatever the digits say.
        both = {node: hit([1136, 135, 32, 32]) for node in daily.POINTERS.values()}
        both[daily.SCORE] = hit([1094, 135, 42, 28], "500")
        for mode in daily.MODES:
            self.assertIsNone(daily.read_score(lambda node, override=None: both.get(node, MISS), mode))
        # Either pointer check that could not run is no score either.
        for missing in daily.POINTERS.values():
            with self.subTest(missing=missing):
                self.assertIsNone(daily.read_score(lambda node, override=None: None if node == missing else MISS,
                                                   daily.ZHAOXI))

    def test_no_pointer_is_zero_and_a_check_that_could_not_run_is_no_score(self):
        recognize, _calls = self.recognize()
        for mode in daily.MODES:
            self.assertEqual(daily.read_score(recognize, mode), 0)  # session 2: 星海拾光 at 0 draws no pointer
            self.assertIsNone(daily.read_score(lambda node, override=None: None, mode))

    def test_a_bottle_label_run_into_the_score_is_left_out(self):
        # Risk 398 (12-10 05:03-05:04): the 200 bottle's 「★200」 drifted beside the score 「200」 at 200 points and the
        # OCR read one row 「2200」 or 「20200」; the last three digits still name the circle beside the pointer.
        beside_200 = [1138, 344, 32, 32]
        for digits in ("2200", "20200", "100200", "200"):
            with self.subTest(digits=digits):
                recognize, _calls = self.recognize(beside_200, digits)
                self.assertEqual(daily.read_score(recognize, daily.ZHAOXI), 200)
        # The last three still decide: beside the 200 circle these are no score.
        for digits in ("2100", "20100", "2280", "1200200", "2002", "x200", "200 200"):
            with self.subTest(digits=digits):
                recognize, _calls = self.recognize(beside_200, digits)
                self.assertIsNone(daily.read_score(recognize, daily.ZHAOXI))

    def test_digits_that_do_not_fit_the_pointer_are_no_score(self):
        beside_100 = [1138, 414, 32, 32]
        for pointer, digits in ((beside_100, "200"), (beside_100, "1OO"), (beside_100, "0"), (beside_100, "600"),
                                (beside_100, "2200"), (beside_100, None),
                                ([1138, 380, 32, 32], "100")):  # the last: between two circles
            with self.subTest(pointer=pointer, digits=digits):
                recognize, _calls = self.recognize(pointer, digits)
                self.assertIsNone(daily.read_score(recognize, daily.ZHAOXI))


class RecordsMixin:
    """A fresh data folder per test (daily.data_root), the account told as KEY (account.identify, nothing captured)
    and the input count of the Game being played (daily.sent_inputs)."""

    def setUp(self):
        from android import account
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.identify = Mock(side_effect=lambda rt: account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))
        for patcher in (patch.object(daily, "data_root", return_value=self.root),
                        patch.object(account, "identify", self.identify),
                        patch.object(daily, "sent_inputs", side_effect=lambda: CURRENT[0].sent if CURRENT else 0)):
            patcher.start()
            self.addCleanup(patcher.stop)

    @property
    def pending_file(self):
        from android.account import record_path
        return record_path(self.root, KEY, daily.PENDING_NAME)

    def pending(self):
        return set(json.loads(self.pending_file.read_text(encoding="utf-8"))["pending"]) \
            if self.pending_file.exists() else set()

    def set_pending(self, *keys, sent_at="x"):
        self.pending_file.parent.mkdir(parents=True, exist_ok=True)
        self.pending_file.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account",
                                                 "account": KEY, "pending": {k: {"sent_at": sent_at} for k in keys}}),
                                     encoding="utf-8")


class FlowTests(RecordsMixin, unittest.TestCase):
    """daily.run with the real pages helpers over a Game."""

    def assert_claimed(self, result, rt, game, taps=None):
        """The claim succeeded (the claimed look settled, the score explained), then both back arrows, nothing
        saved."""
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps[-2:] if taps is None else game.taps, ["back", "back"] if taps is None else taps)
        self.assertEqual(game.taps.count("claim"), 1)
        self.assertTrue(any("朝夕心愿 100 分的奖励已领取" in text for text in rt.logs), rt.logs)
        self.assertTrue(any("领取了 1 个奖励" in text for text in rt.logs), rt.logs)
        rt.diagnostic.assert_not_called()

    def test_a_lit_circle_is_claimed_and_the_layer_closed(self):
        # Device session 3c (game 3.0): the claim, the layer over 朝夕心愿, its one blank tap, then the claimed circle
        # with its preview over the pointer (score covered, the pointer was beside this circle at 100): success, and
        # the way back by the back arrows with the preview open.
        game = Game(after_claim=[BLANK, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
        # The claimed circle with the pointer still read beside it (no preview): the same.
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
        # The preview showing while the circle is still lit (not landed yet) is waited through.
        lit_preview = (PREVIEW_PAGE[0], FRAMES["zhaoxi claimed preview"].copy(), PREVIEW_PAGE[2])
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        lit_preview[1][y - 22:y + 23, x - 22:x + 23] = FRAMES["zhaoxi lit"][y - 22:y + 23, x - 22:x + 23]
        self.assertEqual(daily.read_view(lit_preview[1], lit_preview[2]),
                         daily.View(daily.ZHAOXI, None, (daily.LIT,) + (daily.LOCKED,) * 4, 0))
        game = Game(after_claim=[lit_preview, lit_preview, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)

    def test_a_xinghai_claim_lands_with_its_preview_open(self):
        # The client run of 2026-12-06 19:04 stopped here: after the claim on 星海拾光 (the layer, its one blank tap) the
        # claimed 100 circle showed its two-tile preview over the pointer, read then as score 0. It is the claim landed.
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
        self.assertTrue(any("星海拾光 100 分的奖励已领取" in text for text in rt.logs), rt.logs)
        rt.diagnostic.assert_not_called()
        from android.account import record_path
        record = json.loads(record_path(daily.data_root(), KEY, daily.PENDING_NAME).read_text(encoding="utf-8"))
        self.assertEqual(record["pending"], {})  # seen landed: the claim's record cleared

    def test_the_stopped_xinghai_claim_is_cleared_on_the_next_run_and_not_sent_again(self):
        # What the 19:04 stop left: 「xinghai:0」 pending. The next run finds the circle claimed: the record is cleared,
        # nothing is tapped on the page.
        from android.account import record_path
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        play(game)
        path = record_path(daily.data_root(), KEY, daily.PENDING_NAME)
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")),
                                    "pending": {"xinghai:0": {"sent_at": "2026-12-06T10:04:12+00:00"}}}),
                        encoding="utf-8")
        claimed = (XINGHAI_PREVIEW_PAGE[0], FRAMES["xinghai"].copy(), page_recognizer("xinghai claimed preview", 100))
        # reopened: no preview, the claimed circle with the pointer beside it
        claimed[1][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27, daily.CIRCLE_X - 26:daily.CIRCLE_X + 27] = \
            FRAMES["zhaoxi claimed"][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27,
                                     daily.CIRCLE_X - 26:daily.CIRCLE_X + 27]
        game = Game(daily.XINGHAI, page=claimed)
        result, rt = play(game, fresh=False)
        self.assertTrue(result, rt.logs)
        self.assertNotIn("claim", game.taps)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["pending"], {})

    def test_one_tap_claiming_every_lit_circle_lands(self):
        # Device 2026-12-10 06:03: 朝夕心愿 at 200 (the bottle's label run into the score: 「2200」), the 100 and 200
        # circles lit; the one tap on the 100 circle claimed both. Success after that one tap, nothing more tapped.
        def circles(name, looks):
            frame = FRAMES[name].copy()
            for index, source in looks.items():
                y = daily.CIRCLE_YS[index]
                frame[y - 26:y + 27, daily.CIRCLE_X - 26:daily.CIRCLE_X + 27] = \
                    FRAMES[source][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27,
                                   daily.CIRCLE_X - 26:daily.CIRCLE_X + 27]
            return frame
        L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED
        lit = daily_page("zhaoxi lit 200 a", 200, digits="2200")
        self.assertEqual(daily.read_view(lit[1], lit[2]), daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)))
        both = (lit[0], circles("zhaoxi lit 200 a", {0: "zhaoxi claimed", 1: "zhaoxi claimed"}),
                page_recognizer("zhaoxi claimed 200", 200, lit=False))
        first = (lit[0], circles("zhaoxi lit 200 a", {0: "zhaoxi claimed"}), both[2])
        self.assertEqual(daily.read_view(both[1], both[2]), daily.View(daily.ZHAOXI, 200, (C, C, N, N, N)))
        self.assertEqual(daily.read_view(first[1], first[2]), daily.View(daily.ZHAOXI, 200, (C, L, N, N, N)))
        # The 200 circle turning claimed a frame after the 100 one: the settle starts over on the new reading.
        for after_dismiss in ((), (first,)):
            with self.subTest(after_dismiss=len(after_dismiss)):
                game = Game(page=lit, claimed=both, after_claim=[BLANK, "layer"], after_dismiss=after_dismiss)
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
                self.assertTrue(any("100 分的奖励已领取（同一下也领取了 200 分的奖励）" in text for text in rt.logs),
                                rt.logs)
                self.assertTrue(any("领取了 2 个奖励（点了 1 次）" in text for text in rt.logs), rt.logs)
                rt.diagnostic.assert_not_called()
        # A claimed reading must hold on two frames: one frame of both claimed right after one of the 100 alone, then
        # anything else, is not landed (here the 300 circle claimed: stop).
        odd = (lit[0], circles("zhaoxi lit 200 a", {0: "zhaoxi claimed", 1: "zhaoxi claimed", 2: "zhaoxi claimed"}),
               both[2])
        game = Game(page=lit, claimed=odd, after_claim=[BLANK, "layer"], after_dismiss=(first, both))
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], odd[1])
        # Only a circle lit before may turn claimed: the 200 circle locked, or the 300 circle claimed, after the tap
        # stops with that frame, no back arrow.
        # The 200 circle claimed while the tapped 100 circle still reads lit: not "not landed yet" either.
        for looks in ({0: "zhaoxi claimed", 1: "zhaoxi none"}, {0: "zhaoxi claimed", 1: "zhaoxi claimed",
                                                                  2: "zhaoxi claimed"}, {1: "zhaoxi claimed"}):
            with self.subTest(looks=looks):
                odd = (lit[0], circles("zhaoxi lit 200 a", looks), both[2])
                game = Game(page=lit, claimed=odd, after_claim=[BLANK, "layer"])
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
                self.assertIs(saved(rt)[0], odd[1])
                self.assertTrue(any("不该出现的画面" in text for text in rt.logs), rt.logs)

    def test_an_unexplained_score_after_the_claim_stops(self):
        # Session 3c's stop, now only without a preview: the claimed circle with no pointer and nothing covering its
        # place (score 0 after 100) stops with that frame, no back arrow; so does the pointer read at another score.
        for claimed, shown in ((daily_page("zhaoxi claimed", 0), "积分 0"), (daily_page("zhaoxi claimed", 200), "积分")):
            with self.subTest(case=claimed[2](daily.SCORE).hit):
                game = Game(after_claim=[BLANK, "layer"], claimed=claimed)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
                self.assertIs(saved(rt)[0], claimed[1])
                self.assertTrue(any("不该出现" in text and shown in text for text in rt.logs), rt.logs)
        # The preview open but another circle changed too (the 200 circle no longer navy): stop.
        frame = FRAMES["zhaoxi claimed preview"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[1]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)
        odd = (PREVIEW_PAGE[0], frame, PREVIEW_PAGE[2])
        game = Game(after_claim=[BLANK, "layer"], claimed=odd)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], frame)

    def test_a_rerun_on_the_claimed_state_claims_nothing(self):
        # The 100 circle claimed, the rest not reached, the pointer beside it: nothing claimed, both back arrows.
        game = Game(page=CLAIMED_PAGE)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back", "back"])
        self.assertTrue(any("没有可领取的奖励（已领取 1 个，积分 100）" in text for text in rt.logs), rt.logs)
        # Reopened with the preview still over the pointer (not seen): the score is not explained there, so the page
        # never settles; stop with the frame, no back arrow.
        game = Game(page=PREVIEW_PAGE)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi claimed preview"])
        self.assertTrue(any("对不上或认不出（积分 被奖励预览挡住" in text for text in rt.logs), rt.logs)

    def test_no_second_claim_while_a_preview_is_open(self):
        # Two lit circles (never seen): after the first claim with its preview open, the next is not tapped.
        L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED
        frame = np.zeros((720, 1280, 3), np.uint8)
        after = daily.View(daily.ZHAOXI, 200, (C, L, N, N, N), 0)
        rt = SimpleNamespace(stopped=False, log=Mock())
        records = Mock(keys=Mock(return_value=set()), load=Mock(return_value={"pending": {}}))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", return_value=(after, frame)) as claim, \
                patch.object(daily, "back_home") as back, self.assertRaises(daily.Stop) as caught:
            daily.collect(rt, daily.ZHAOXI)
        claim.assert_called_once()
        back.assert_not_called()
        self.assertIs(caught.exception.frames[0], frame)
        self.assertIn("预览还开着", str(caught.exception))
        # Without a preview the next lit circle is claimed from that view.
        plain = daily.View(daily.ZHAOXI, 200, (C, L, N, N, N))
        done = daily.View(daily.ZHAOXI, 200, (C, C, N, N, N))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", side_effect=[(plain, frame), (done, frame)]) as claim, \
                patch.object(daily, "back_home", return_value=True):
            self.assertTrue(daily.collect(rt, daily.ZHAOXI))
        self.assertEqual(claim.call_args_list[1].args[2:], (1, plain, records))
        # One claim that turned both claimed (device 2026-12-10 06:03): no second tap.
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", return_value=(daily.View(daily.ZHAOXI, 200, (C, C, N, N, N), 0), frame)) \
                as claim, patch.object(daily, "back_home", return_value=True):
            self.assertTrue(daily.collect(rt, daily.ZHAOXI))
        claim.assert_called_once()
        self.assertEqual(claim.call_args.args[2], 0)
        # Never more taps than circles lit at the start: a circle still lit after them stops with the last frame.
        still = daily.View(daily.ZHAOXI, 200, (C, L, N, N, N))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", side_effect=[(still, frame)] * 3) as claim, \
                patch.object(daily, "back_home") as back, self.assertRaises(daily.Stop) as caught:
            daily.collect(rt, daily.ZHAOXI)
        self.assertEqual(claim.call_count, 2)
        back.assert_not_called()
        self.assertIn("仍有可领取", str(caught.exception))

    def test_nothing_lit_taps_only_the_way_there_and_back(self):
        for game in (Game(page=daily_page("zhaoxi none", 0)),
                     Game(daily.XINGHAI, page=daily_page("xinghai", 0))):
            with self.subTest(tab=game.tab):
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {game.tab}", "back", "back"])
                self.assertTrue(any("没有可领取的奖励" in text for text in rt.logs))

    def test_the_page_opening_on_the_other_tab_switches_once(self):
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", f"tab {daily.XINGHAI}", "back", "back"])

    def test_no_tab_switch_from_a_view_whose_score_disagrees_with_its_circles(self):
        # Codex refit review round 1, finding 3: 星海拾光 asked, 每日灵感 opening on 朝夕心愿 with the 100 circle lit but
        # the pointer missed (score read 0): the 星海拾光 tab is not tapped; that tap frame is saved.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        game.other = daily_page("zhaoxi lit", 0)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi lit"])

    def test_no_tab_switch_from_a_column_showing_the_other_tabs_pointer(self):
        # Codex p7-fit review round 1, finding 1: 星海拾光 asked, 每日灵感 showing 朝夕心愿's tab and panel over 星海拾光's
        # 500 column (its sparkle beside the 500 circle, every circle claimed) all along: no view while the page opens,
        # no tab tap; that frame saved when the opening allowance runs out.
        game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500), opens_on=daily.ZHAOXI)
        game.other = MIXED
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[-1], MIXED[1])
        # Review rounds 2-3 (record): through the real helpers, a settled 朝夕心愿 page decides the tab tap and the
        # mixed frame is its deciding (2 clean frames first) or its confirming frame (3): no tab tap, that frame saved.
        # One mixed frame while the page is confirmed before the switch is waited through (1): the tab tap goes out
        # on clean frames.
        none = daily_page("zhaoxi none", 0)
        for clean, taps in ((1, ["tab xinghai", "back", "back"]), (2, []), (3, [])):
            with self.subTest(clean=clean):
                game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500), opens_on=daily.ZHAOXI,
                            after_card=[none] * clean + [MIXED])
                result, rt = play(game)
                self.assertEqual(result, bool(taps))
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", *taps])
                self.assertEqual([frame is MIXED[1] for frame in saved(rt)], [] if taps else [True])

    def test_mixed_columns_are_their_own_kind(self):
        # Codex p7-fit review round 3, findings 1-3: the other tab's pointer in the column makes a "mixed" frame
        # whatever the circles (navy), a preview over this tab's pointer place or a missing refresh label show.
        rt = SimpleNamespace(_frame_still_valid=Mock(return_value=True))
        for at, page_ in enumerate(MIXED_PAGES):
            with self.subTest(frame=at):
                self.assertEqual(daily.classify(rt, *page_), ("mixed", None))
                self.assertTrue(daily.mixed_column(page_[1], page_[2]))
        for name, score in (("zhaoxi lit", 100), ("xinghai 500", 500), ("xinghai", 0), ("zhaoxi claimed preview", 0)):
            with self.subTest(name=name):
                self.assertEqual(daily.classify(rt, *daily_page(name, score))[0], "view")

    def test_a_column_showing_the_other_tabs_pointer_stops_where_no_transition_is_expected(self):
        # Codex p7-fit review rounds 2 and 3: after the claim tap (before the layer, or as the claimed page with the
        # preview open) and while 奇想日历 should open, a mixed frame stops with that frame saved; no dismissal, no
        # card tap, the claim's record kept.
        for at, page_ in enumerate(MIXED_PAGES):
            for claimed in (False, True):
                with self.subTest(frame=at, claimed=claimed):
                    game = Game(claimed=page_) if claimed else Game(after_claim=[page_, "layer"])
                    result, rt = play(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                    self.assertIs(saved(rt)[0], page_[1])
                    self.assertFalse(any("已领取。" in text for text in rt.logs), rt.logs)
                    self.assertEqual(self.pending(), {"zhaoxi:0"})  # the claim is still pending
            with self.subTest(frame=at, calendar=True):
                game = Game()
                shortcut = game.shortcut

                def opened_on_mixed(rt_, action, words=None, game=game, shortcut=shortcut, page_=page_):
                    done = shortcut(rt_, action, words)
                    game.queue = [page_]
                    return done
                game.shortcut = opened_on_mixed
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar"])
                self.assertIs(saved(rt)[0], page_[1])

    def test_mixed_frames_while_the_page_opens_are_waited_through(self):
        # Codex p7-fit review round 3, finding 5: two mixed frames after the 星海拾光 card, then its clean page: done.
        game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500), after_card=[MIXED, MIXED])
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])

    def test_a_mixed_frame_while_the_back_arrow_takes_effect_stops(self):
        # Codex p7-fit review round 3, finding 4: 每日灵感's arrow sent, then the mixed frame: no 奇想日历 arrow.
        none = daily_page("zhaoxi none", 0)
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        with patch.object(pages, "screen_now", side_effect=[none] * 3 + [MIXED] + [CALENDAR] * 5), \
                self.assertRaises(daily.Stop) as caught:
            daily.back_home(rt, daily.ZHAOXI)
        self.assertIs(caught.exception.frames[0], MIXED[1])
        self.assertEqual(rt.action.call_count, 1)
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        rejected = []
        with patch.object(pages, "screen_now", side_effect=[none] * 3 + [MIXED] + [CALENDAR] * 5):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertIs(rejected[0][0], MIXED[1])
        self.assertEqual(rt.action.call_count, 1)
        # Narrow review: a start on 商城, its arrow, then the mixed frame: rejected there, no other arrow.
        shop = (Screen("page", {"back": BACK}, title="商城"), np.zeros((720, 1280, 3), np.uint8), page_recognizer(
            "zhaoxi none", 0))
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        rejected = []
        with patch.object(pages, "screen_now", side_effect=[shop] * 3 + [MIXED] + [none] * 8):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertIs(rejected[0][0], MIXED[1])
        self.assertEqual(rt.action.call_count, 1)

    def test_no_back_arrow_on_a_column_showing_the_other_tabs_pointer(self):
        # Codex p7-fit review round 2, finding 1: the way back (deciding frame, either tap frame) and the start's way
        # back refuse the mixed frame: nothing sent, that frame saved or rejected.
        for frames in ([MIXED], [daily_page("zhaoxi none", 0), MIXED], [daily_page("zhaoxi none", 0)] * 2 + [MIXED]):
            with self.subTest(at=len(frames)):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                with patch.object(pages, "screen_now", side_effect=frames + [CALENDAR] * 5):
                    try:
                        daily.back_home(rt, daily.ZHAOXI)
                    except (daily.Stop, pages.FrameMismatch) as error:
                        frame = error.frames[0] if isinstance(error, daily.Stop) else error.frame
                        self.assertIs(frame, MIXED[1])
                    else:
                        self.fail("the mixed frame was not refused")
                rt.action.assert_not_called()
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [CALENDAR] * 5):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], MIXED[1])
                rt.action.assert_not_called()

    def test_xinghai_at_500_with_everything_claimed_is_done(self):
        # Device session 7: 星海拾光 read with its own pointer, 500 and five claimed circles: nothing to claim.
        game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500))
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])
        self.assertTrue(any("没有可领取的奖励" in text and "积分 500" in text for text in rt.logs), rt.logs)

    def test_a_circle_that_is_not_claimed_after_the_tap_stops_without_a_second_tap(self):
        for claimed, words in ((daily_page("zhaoxi lit", 100), "没有看到它变成已领取"),
                               (daily_page("xinghai", 0), "不该出现"), (SHOP, "不该出现")):
            with self.subTest(words=words, title=claimed[0].title):
                game = Game(claimed=claimed)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertTrue(any(words in text for text in rt.logs), rt.logs)
                self.assertEqual(len(saved(rt)), 1)

    def test_a_circle_of_an_unknown_look_after_the_claim_stops_at_once(self):
        # Codex refit review round 2, finding 1: the first frame with the tapped circle in an unknown look stops
        # (saved); a reward layer after it gets no dismissal tap.
        frame = FRAMES["zhaoxi lit"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)
        odd = (Screen("page", {"back": BACK}, title=daily.TITLE), frame, page_recognizer("zhaoxi lit", 100, lit=False))
        for after in ((), (odd, "layer")):
            with self.subTest(layer_after=bool(after)):
                game = Game(claimed=odd, after_claim=after)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertTrue(any("样子认不出" in text for text in rt.logs), rt.logs)
                self.assertIs(saved(rt)[0], frame)
                self.assertEqual(len(saved(rt)), 1)

    def test_a_layer_back_after_it_went_without_a_tap_is_reported_as_such(self):
        # Review round 3, finding 4: the layer, the claimed page on the dismissal's deciding frame (no tap), the layer
        # again: it is not tapped a second time, and the stop does not claim a blank tap was sent.
        game = Game(after_claim=[LAYER, PREVIEW_PAGE] + [LAYER] * 30)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertTrue(any("在点之前消失、又出现了" in text for text in rt.logs), rt.logs)
        with patch.object(daily, "layer_limit", return_value=2):  # risk 712: only a tapped layer has a next one
            game = Game(after_claim=[LAYER, PREVIEW_PAGE] + [LAYER] * 30)
            result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])

    def test_a_layer_still_there_after_one_tap_stops(self):
        game = Game(after_claim=["layer"], dismiss_closes=False)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
        self.assertTrue(any("仍然没有关闭" in text for text in rt.logs), rt.logs)

    def test_a_reward_layer_over_another_page_is_not_tapped(self):
        # Review round 1: the redeem success layer, the 奇迹之旅 layer and the layer over the other tab (title, hint
        # and blank point all as here): the first frame showing one stops, with that frame, before any dismissal tap.
        for name in ("redeem", "monthly", "xinghai"):
            with self.subTest(layer=name):
                game = Game(after_claim=[LAYER_SCREENS[name]])
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertIs(saved(rt)[0], LAYER_FRAMES[name])
                self.assertEqual(len(saved(rt)), 1)
                self.assertTrue(any("认不出每日灵感的「朝夕心愿」页签" in text for text in rt.logs), rt.logs)

    def test_a_reward_layer_over_another_page_on_a_tap_frame_is_not_tapped(self):
        # The layer over 朝夕心愿 first, then another page's layer on the deciding or on the confirming frame.
        for frames in ([LAYER, LAYER_SCREENS["redeem"]], [LAYER, LAYER, LAYER_SCREENS["redeem"]],
                       [LAYER, LAYER, LAYER_SCREENS["monthly"]]):
            with self.subTest(frames=len(frames), last=frames[-1][1] is LAYER_FRAMES["redeem"]):
                game = Game(after_claim=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertIs(saved(rt)[0], frames[-1][1])
                self.assertTrue(any("认不出每日灵感" in text for text in rt.logs), rt.logs)

    def test_a_reward_layer_over_another_page_after_the_dismissal_stops(self):
        # Review round 2: the real 奇迹之旅 layer frame right after the dismissal tap, then the claimed page: that
        # frame stops the task (saved), no back arrow is tapped.
        game = Game(after_claim=["layer"], after_dismiss=[LAYER_SCREENS["monthly"]])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], LAYER_FRAMES["monthly"])
        self.assertEqual(len(saved(rt)), 1)
        self.assertTrue(any("认不出每日灵感的「朝夕心愿」页签" in text for text in rt.logs), rt.logs)
        # The layer over 朝夕心愿 still showing after the tap is waited for (the page follows): success.
        game = Game(after_claim=["layer"], after_dismiss=[LAYER, LAYER])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])

    def test_a_frame_shown_while_the_back_arrow_takes_effect_is_checked(self):
        # Review round 2: after the 朝夕心愿 back arrow, one capture of the 星海拾光 page (still titled 每日灵感) or of
        # the 奇迹之旅 layer (its texts read, nothing else recognised), then 奇想日历: that capture stops (saved), no
        # calendar back arrow.
        for frames, stop in (([daily_page("xinghai", 0), CALENDAR], FRAMES["xinghai"]),
                             ([LAYER_SCREENS["monthly"], CALENDAR], LAYER_FRAMES["monthly"])):
            with self.subTest(first=frames[0][0].kind):
                game = Game(page=daily_page("zhaoxi none", 0), after_back=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back"])
                self.assertIs(saved(rt)[0], stop)
                self.assertEqual(len(saved(rt)), 1)
        # 每日灵感 on 朝夕心愿 or not settled on a tab (a blank frame too) is waited through: success.
        unsettled = (Screen("page", {"back": BACK}, title=daily.TITLE), FRAMES["mixed"], page_recognizer("mixed", 0))
        game = Game(page=daily_page("zhaoxi none", 0),
                    after_back=[daily_page("zhaoxi none", 0), unsettled, BLANK, CALENDAR])
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back", "back"])

    def test_the_frame_the_back_arrow_leads_to_is_checked(self):
        # Review round 1: 商城 on the frame that shows 每日灵感 gone stops with that frame (no second back arrow), and
        # so does 每日灵感 again once 奇想日历 showed.
        for frames, stop in (([SHOP], SHOP[1]), ([CALENDAR, daily_page("zhaoxi none", 0)],
                                                 FRAMES["zhaoxi none"])):
            with self.subTest(first=frames[0][0].title):
                game = Game(page=daily_page("zhaoxi none", 0), after_back=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back"])
                self.assertIs(saved(rt)[0], stop)
                self.assertEqual(len(saved(rt)), 1)
                self.assertTrue(any("不该出现" in text for text in rt.logs), rt.logs)

    def test_the_other_tab_does_not_authorise_the_daily_back_arrow(self):
        # Review round 1: the way back starts on 朝夕心愿, but a tap frame of the back arrow shows 星海拾光.
        zhaoxi, xinghai = daily_page("zhaoxi none", 0), daily_page("xinghai", 0)

        def runtime():
            return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                   pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        for frames in ([zhaoxi, xinghai, xinghai], [zhaoxi, zhaoxi, xinghai]):
            with self.subTest(deciding=frames[1] is xinghai):
                rt = runtime()
                with patch.object(pages, "screen_now", side_effect=frames + [zhaoxi] * 5), \
                        self.assertRaises(pages.FrameMismatch) as caught:
                    daily.back_home(rt, daily.ZHAOXI)
                self.assertIs(caught.exception.frame, xinghai[1])
                rt.action.assert_not_called()
        # Review round 2: the frame that decides the way back already shows 星海拾光: stop with it, no tap.
        rt = runtime()
        with patch.object(pages, "screen_now", side_effect=[xinghai] + [zhaoxi] * 5), \
                self.assertRaises(daily.Stop) as caught:
            daily.back_home(rt, daily.ZHAOXI)
        self.assertIs(caught.exception.frames[0], xinghai[1])
        rt.action.assert_not_called()
        # The expected tab on both tap frames: both arrows are tapped.
        rt, hud = runtime(), (HUD, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
        with patch.object(pages, "screen_now", side_effect=[zhaoxi] * 3 + [CALENDAR] * 4 + [hud]):
            self.assertTrue(daily.back_home(rt, daily.ZHAOXI))
        self.assertEqual(rt.action.call_count, 2)

    def test_a_layer_over_text_at_the_dismissal_point_is_not_tapped(self):
        text = (UNKNOWN, LAYER[1],
                lambda node, override=None: rows(("——满载而归的搭配师", [700, 680, 200, 25]))
                if node == actions.PAGE_TITLE else LAYER[2](node, override))
        game = Game(after_claim=[text] * 30)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertIs(saved(rt)[0], text[1])
        # Risk 712: a refusing tap frame that is still the whole layer is decided again (nothing sent; at most
        # LAYER_REDECIDE times); the page that follows the three text frames is the claim landed, no tap at the text.
        game = Game(after_claim=[text, text, text])
        result, rt = play(game)
        self.assertNotIn("dismiss", game.taps)
        self.assertTrue(result, rt.logs)

    def test_a_tap_frame_that_differs_but_is_still_the_layer_is_decided_again(self):
        """Risk 712 (12-11 13:29:27): the deciding frame the layer, the confirming frame the layer that refused (here
        text at the point), then two clean layer frames: decided again and tapped once; the claim lands."""
        text = (UNKNOWN, LAYER[1],
                lambda node, override=None: rows(("——满载而归的搭配师", [700, 680, 200, 25]))
                if node == actions.PAGE_TITLE else LAYER[2](node, override))
        game = Game(after_claim=[LAYER, LAYER, text, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
        details = [c.args[0] for c in rt.log.call_args_list if c.kwargs.get("detail")] if isinstance(rt.log, Mock) \
            else []
        self.assertTrue(any("dismiss layer redecide 1" in str(d) for d in details) or not isinstance(rt.log, Mock))
        # More refusals than LAYER_REDECIDE: the stop as before, nothing tapped.
        game = Game(after_claim=[LAYER, text, LAYER, text, LAYER, text] + ["layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertNotIn("dismiss", game.taps)
        self.assertTrue(any("在点之前变了" in text_ for text_ in rt.logs), rt.logs)

    def test_a_refusing_tap_frame_that_is_not_the_layer_stops_at_once(self):
        game = Game(after_claim=[LAYER, LAYER, CALENDAR, "layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertNotIn("dismiss", game.taps)
        self.assertIs(saved(rt)[0], CALENDAR[1])
        self.assertTrue(any("在点之前变了" in text for text in rt.logs), rt.logs)

    def test_a_refusing_layer_frame_with_a_forbidden_word_at_the_point_stops(self):
        bad = (UNKNOWN, LAYER[1],
               lambda node, override=None: rows(("立即前往", [770, 690, 70, 25]))
               if node in (actions.PAGE_TITLE, pages.FORBIDDEN) else LAYER[2](node, override))
        game = Game(after_claim=[LAYER, LAYER, bad, "layer"])
        with patch.object(daily, "daily_word_near", return_value=None):
            result, rt = play(game)
        self.assertFalse(result)
        self.assertNotIn("dismiss", game.taps)
        self.assertIs(saved(rt)[0], bad[1])

    def test_the_next_tiers_layer_after_a_tap_is_dismissed_too(self):
        """Risk 712: two tiers lit, one tap claims both, their layers one after another: one dismiss tap each (the
        second only LAYER_AGAIN after the first), then the page; never more taps than tiers lit."""
        class Tiers(Game):  # the next tier's layer shows once, after the first dismiss tap only
            def click(self, name, target, source_frame, _not_after=None):
                done = super().click(name, target, source_frame, _not_after)
                if target == list(daily.DISMISS_POINT):
                    self.after_dismiss = []
                return done
        with patch.object(daily, "layer_limit", return_value=2):
            game = Tiers(after_claim=["layer"], after_dismiss=[LAYER] * 3)
            result, rt = play(game)
        self.assert_claimed(result, rt, game,
                            ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "dismiss", "back", "back"])
        with patch.object(daily, "layer_limit", return_value=2):
            game = Game(after_claim=["layer"], dismiss_closes=False)
            result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps.count("dismiss"), 2)
        self.assertTrue(any("仍然没有关闭" in text for text in rt.logs), rt.logs)
        # A layer seen again before LAYER_AGAIN has passed is the same layer closing: not tapped again.
        with patch.object(daily, "layer_limit", return_value=2), patch.object(daily, "LAYER_AGAIN", 100):
            game = Tiers(after_claim=["layer"], after_dismiss=[LAYER] * 3)
            result, rt = play(game)
        self.assertEqual(game.taps.count("dismiss"), 1)  # (the fixture's clock then ends the wait: not judged here)

    def test_layer_limit(self):
        L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 100, (L, N, N, N, N))), 1)
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N))), 2)
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 500, (C, L, L, L, L))), 4)
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 0, (N, N, N, N, N))), 1)

    def test_a_view_that_never_agrees_with_its_score_is_not_acted_on(self):
        # The survey's frame: score 100 with every circle navy (mid-animation); it never settles here.
        game = Game(page=daily_page("xinghai", 100), tab=daily.XINGHAI)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertTrue(any("对不上或认不出" in text for text in rt.logs), rt.logs)
        self.assertEqual(len(saved(rt)), 1)

    def test_a_brief_animation_is_waited_through(self):
        # The page opens with the score not counted up yet: those frames are waited through, then the claim.
        early = daily_page("zhaoxi lit", 0)
        game = Game(after_card=[BLANK, early, early])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)

    def test_the_page_fading_in_after_the_card_tap_is_waited_through_briefly(self):
        # Game 3.0 (session 2): ~0.6 s after the card tap 每日灵感 was still fading in, its back arrow dimmed.
        game = Game(after_card=[FADING, FADING])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)
        game = Game(after_card=[FADING] * 6)  # still dimmed past TRANSITION_ALLOWANCE: maybe a dialog, stop
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertIs(saved(rt)[0], FADING[1])

    def test_an_unexpected_screen_while_opening_stops_with_that_frame(self):
        for after in ([SHOP], [BLANK] * 12):
            with self.subTest(frames=len(after)):
                game = Game(after_card=after)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
                self.assertEqual(len(saved(rt)), 1)

    def test_another_tab_with_an_unreadable_score_stops_where_the_tab_is_required(self):
        # Review round 3 (risk 79 on a device frame): d-xinghai-open-0 (星海拾光, score read 「0.」) right after the
        # 朝夕心愿 claim, and while 朝夕心愿 settles: that frame stops (saved), nothing more is tapped.
        game = Game(after_claim=[XINGHAI_OPEN, "layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertIs(saved(rt)[0], XINGHAI_OPEN[1])
        self.assertTrue(any("另一个页签" in text for text in rt.logs), rt.logs)
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True))
        with patch.object(pages, "screen_now", side_effect=[daily_page("zhaoxi lit", 100), XINGHAI_OPEN]), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                self.assertRaises(daily.Stop) as caught:
            daily.settle(rt, daily.ZHAOXI)
        self.assertIs(caught.exception.frames[0], XINGHAI_OPEN[1])
        # A 每日灵感 frame not settled on a tab (no tab told) is still waited through.
        unsettled = (Screen("page", {"back": BACK}, title=daily.TITLE), FRAMES["mixed"], page_recognizer("mixed", 0))
        game = Game(after_claim=[unsettled, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])

    def test_the_way_back_at_the_start_keeps_to_the_tab_it_saw(self):
        # Review round 3: restarted on 每日灵感. The back arrow is bound to the tab the start frame showed: the other
        # tab on a tap frame stops with that frame, no tap; the 奇迹之旅 layer while the arrow takes effect stops
        # with that frame, no calendar arrow; a start on either tab otherwise goes back (whichever task this is).
        zhaoxi, xinghai = daily_page("zhaoxi none", 0), daily_page("xinghai", 0)
        monthly = LAYER_SCREENS["monthly"]
        for frames, stop, taps in (([zhaoxi, zhaoxi, xinghai], xinghai[1], 0), ([zhaoxi, xinghai], xinghai[1], 0),
                                   ([zhaoxi] * 3 + [monthly, CALENDAR], monthly[1], 1),
                                   ([xinghai] * 3 + [zhaoxi], zhaoxi[1], 1)):
            with self.subTest(frames=len(frames), taps=taps):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [CALENDAR] * 5):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], stop)
                self.assertEqual(rt.action.call_count, taps)
        for start in (zhaoxi, xinghai):
            with self.subTest(start=start[1] is xinghai[1]):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                with patch.object(pages, "screen_now", side_effect=[start] * 3 + [CALENDAR] * 4 + [HUD_SCREEN]):
                    self.assertTrue(daily.to_hud(rt, Mock()))
                self.assertEqual(rt.action.call_count, 2)
        # Through daily.run: the start frame of the stop is saved and nothing else is tapped.
        game = Game(start=zhaoxi)
        game.queue = [zhaoxi, zhaoxi, xinghai]
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(saved(rt)[0], xinghai[1])

    def test_a_start_on_the_page_with_the_preview_open_goes_back_or_refuses(self):
        # Session 3c left the game on 朝夕心愿 with the claimed circle's preview open (score covered). The start goes
        # back by the 每日灵感 arrow bound to that tab (decided and confirmed on fresh frames), then 奇想日历's arrow.
        def runtime():
            return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                   pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        rt = runtime()
        with patch.object(pages, "screen_now", side_effect=[PREVIEW_PAGE] * 3 + [CALENDAR] * 4 + [HUD_SCREEN]):
            self.assertTrue(daily.to_hud(rt, Mock()))
        self.assertEqual([call.kwargs["target"] for call in rt.action.call_args_list], [BACK, BACK])
        # The page still there after that one arrow (say it only closed the preview): refused with the last frame, no
        # second arrow.
        rt, rejected = runtime(), []
        with patch.object(pages, "screen_now", side_effect=[PREVIEW_PAGE] * 3 + [CLAIMED_PAGE] * 40), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertEqual(rt.action.call_count, 1)
        self.assertIs(rejected[0][0], FRAMES["zhaoxi claimed"])
        self.assertIn("页面一直没有离开", rejected[0][1])
        # Through daily.run: back to the HUD, then the task on the reopened page (claimed, pointer beside it): nothing
        # claimed, success.
        game = Game(page=PREVIEW_PAGE)
        game.where = "page"
        tap = game.click

        def click(name, **kwargs):
            result = tap(name, **kwargs)
            if kwargs["target"] == BACK:
                game.page = CLAIMED_PAGE
            return result
        game.click = click
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["back", "back", "calendar", f"card {daily.ZHAOXI}", "back", "back"])
        self.assertTrue(any("没有可领取的奖励（已领取 1 个，积分 100）" in text for text in rt.logs), rt.logs)

    def test_the_way_back_after_the_claim_stops_when_the_page_stays(self):
        # The arrow with the preview open, the page still there afterwards: stop with that frame, nothing more.
        game = Game(after_claim=[BLANK, "layer"], after_back=[PREVIEW_PAGE] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi claimed preview"])
        self.assertTrue(any("页面一直没有离开" in text for text in rt.logs), rt.logs)

    # Review p7-daily-r1, 1: a claim sent and not seen to land survives a stop (daily_pending.json per account).
    def odd_claimed(self):
        frame = FRAMES["zhaoxi lit"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)
        return (Screen("page", {"back": BACK}, title=daily.TITLE), frame, page_recognizer("zhaoxi lit", 100, lit=False))

    def test_a_claim_sent_and_not_seen_to_land_is_not_sent_again(self):
        # Start, stop after the claim went out (the circle in an unknown look), start: the circle still lit is not
        # tapped again (stop, frame saved, the message says to claim it by hand once); seen claimed, the record clears.
        game = Game(claimed=self.odd_claimed())
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertEqual(self.pending(), {"zhaoxi:0"})
        game = Game()
        result, rt = play(game, fresh=False)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi lit"])
        self.assertTrue(any("为免重复领取，没有再点" in text and "请手动领取一次" in text for text in rt.logs), rt.logs)
        self.assertEqual(self.pending(), {"zhaoxi:0"})
        game = Game(page=CLAIMED_PAGE)
        result, rt = play(game, fresh=False)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back", "back"])
        self.assertEqual(self.pending(), set())
        # Not reached, sent on an earlier game day (the day was reset): cleared; the other tab's record is left
        # alone. Sent the same game day, or at a time that cannot be read: kept (review p7-daily-r2, 2).
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        for sent_at, kept in (((now - timedelta(days=2)).isoformat(), set()), (now.isoformat(), {"zhaoxi:0"}),
                              ("x", {"zhaoxi:0"})):
            with self.subTest(sent_at=sent_at):
                self.set_pending("zhaoxi:0", "xinghai:0", sent_at=sent_at)
                result, rt = play(Game(page=daily_page("zhaoxi none", 0)), fresh=False)
                self.assertTrue(result, rt.logs)
                self.assertEqual(self.pending(), kept | {"xinghai:0"})
        tz8 = timezone(timedelta(hours=8))
        self.assertTrue(daily.sent_on_earlier_day({"sent_at": "2026-12-01T03:59:00+08:00"},
                                                  datetime(2026, 12, 1, 4, 1, tzinfo=tz8)))
        self.assertFalse(daily.sent_on_earlier_day({"sent_at": "2026-12-01T04:01:00+08:00"},
                                                   datetime(2026, 12, 2, 3, 59, tzinfo=tz8)))
        self.assertFalse(daily.sent_on_earlier_day({"sent_at": "2026-11-01T04:01:00"}))  # no time zone
        self.set_pending()
        # A claim seen to land leaves no record.
        game = Game(after_claim=[BLANK, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)
        self.assertEqual(self.pending(), set())

    def test_the_record_is_written_before_the_tap_and_taken_back_only_when_nothing_went_out(self):
        from android import account
        frame = FRAMES["zhaoxi lit"]
        before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
        mismatch = pages.FrameMismatch("确认时画面已经不是每日灵感", None, frame, None)
        count = {"sent": 3}
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             log=Mock())

        def records():
            self.pending_file.unlink(missing_ok=True)
            return daily.PendingClaims(self.root, account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))

        def sends_then(error):
            def tap(*args, **kwargs):
                self.assertEqual(self.pending(), {"zhaoxi:0"})  # written before the tap call
                count["sent"] += 1
                raise error
            return tap

        def unsent(error):
            def tap(*args, **kwargs):
                self.assertEqual(self.pending(), {"zhaoxi:0"})
                if isinstance(error, BaseException):
                    raise error
                return error
            return tap
        with patch.object(daily, "sent_inputs", side_effect=lambda: count["sent"]):
            # Stop before the dispatch (a confirming frame that did not match, the run stopped): taken back.
            for tap, raised in ((unsent(mismatch), pages.FrameMismatch), (unsent(False), None)):
                with self.subTest(before_dispatch=raised), patch.object(pages, "tap_on_page", side_effect=tap):
                    pending = records()
                    if raised:
                        with self.assertRaises(raised):
                            daily.claim(rt, daily.ZHAOXI, 0, before, pending)
                    else:
                        self.assertIsNone(daily.claim(rt, daily.ZHAOXI, 0, before, pending))
                    self.assertEqual(self.pending(), set())
            # Stop after the dispatch (the count moved: a device error after the touch went down): kept.
            with patch.object(pages, "tap_on_page", side_effect=sends_then(RuntimeError("设备没有回应"))):
                pending = records()
                with self.assertRaises(RuntimeError):
                    daily.claim(rt, daily.ZHAOXI, 0, before, pending)
                self.assertEqual(self.pending(), {"zhaoxi:0"})
        # The count unreadable: kept.
        with patch.object(daily, "sent_inputs", return_value=None), \
                patch.object(pages, "tap_on_page", side_effect=unsent(False)):
            pending = records()
            self.assertIsNone(daily.claim(rt, daily.ZHAOXI, 0, before, pending))
            self.assertEqual(self.pending(), {"zhaoxi:0"})
        # A record that cannot be written: no tap at all (through daily.run: the task fails, nothing claimed).
        with patch.object(daily.PendingClaims, "mark", side_effect=daily.RecordError(daily.PENDING_BROKEN)):
            game = Game()
            result, rt_ = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertTrue(any("daily_pending.json" in text for text in rt_.logs), rt_.logs)

    def test_the_account_must_hold_on_both_claim_tap_frames(self):
        from android import account
        # Told on the HUD; a focus change since (the binding's frame void): no claim, nothing recorded.
        binding_frame = np.zeros((1, 1, 3), np.uint8)
        self.identify.side_effect = lambda rt_: account.Binding(KEY, binding_frame)
        game = Game()
        CURRENT[:] = [game]
        rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), diagnostic=Mock(),
                             TOUCH_KEY_ATTEMPTS=3, action=game.click,
                             _frame_still_valid=Mock(side_effect=lambda frame: frame is not binding_frame))
        rt.log = logger(rt)
        with patch.object(pages, "screen_now", side_effect=game.screen_now), \
                patch.object(pages, "tap_shortcut", side_effect=game.shortcut), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.run(rt, daily.ZHAOXI))
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertEqual(self.pending(), set())
        self.assertTrue(any("焦点变过" in text for text in rt.logs), rt.logs)
        # The binding void by the time of a tap frame: the claim's accept refuses that frame.
        valid = {"now": True}
        pending = daily.PendingClaims(self.root, account.Binding(KEY, binding_frame))
        rt = SimpleNamespace(stopped=False, _frame_still_valid=lambda frame: valid["now"] or frame is not binding_frame,
                             pause=Mock(return_value=True), log=Mock())
        accepts = []

        def tap(*args, **kwargs):
            accepts.append(kwargs["accept"])
            return False
        before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
        with patch.object(pages, "tap_on_page", side_effect=tap):
            daily.claim(rt, daily.ZHAOXI, 0, before, pending)
        screen, frame, recognize = daily_page("zhaoxi lit", 100)
        self.assertTrue(accepts[0](frame, recognize))
        valid["now"] = False
        self.assertFalse(accepts[0](frame, recognize))

    def test_an_account_that_cannot_be_told_stops_before_any_input(self):
        from android import account
        frame = np.ones((720, 1280, 3), np.uint8)
        self.identify.side_effect = account.Unidentified("两张截图上读到的 UID 不一样", [frame])
        game = Game()
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(saved(rt)[0], frame)
        self.assertTrue(any("认不出现在登录的是哪个游戏账号" in text for text in rt.logs), rt.logs)

    def test_the_claimed_look_must_hold_on_captures_a_second_apart(self):
        # Review p7-daily-r1 (record): two claimed frames captured 0.46 s apart, the second read slowly (0.70 s),
        # are not enough; a third frame captured later is.
        from android import account
        clock = {"now": 0.}
        claimed_view = daily.View(daily.ZHAOXI, 100, (daily.CLAIMED,) + (daily.LOCKED,) * 4)
        before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
        reads = iter([.06, .70, .06, .06])
        looks = []

        def look(rt):
            looks.append(clock["now"])
            clock["now"] += next(reads)
            return "view", claimed_view, FRAMES["zhaoxi claimed"], None, None

        def pause(seconds):
            clock["now"] += seconds
            return True
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=pause, log=Mock())
        pending = daily.PendingClaims(self.root, account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))
        with patch.object(pages, "tap_on_page", return_value=True), patch.object(daily, "look", side_effect=look), \
                patch("time.monotonic", side_effect=lambda: clock["now"]):
            view, _frame = daily.claim(rt, daily.ZHAOXI, 0, before, pending)
        self.assertEqual(view, claimed_view)
        self.assertEqual(len(looks), 3)
        self.assertGreaterEqual(looks[2] - (looks[0] + .06), daily.SETTLE_SECONDS)

    # Review p7-daily-r1, 2: this task's own danger words guard the back arrows (and the shortcut: Game.shortcut).
    def test_the_daily_words_guard_both_back_arrows_on_either_frame(self):
        near = (("升级", [79, 30, 40, 20]),)  # 2 px right of the arrow box [37,22,40,40]
        plain, worded = daily_page("zhaoxi none", 0), daily_page("zhaoxi none", 0, words=near)
        calendar_worded = (CALENDAR[0], CALENDAR[1], lambda node, override=None: rows(*near)
                           if node == daily.DAILY_WORDS else CALENDAR[2](node, override))

        def runtime():
            return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                   pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        cases = {"daily deciding": [plain, worded, plain], "daily confirming": [plain, plain, worded],
                 "calendar deciding": [plain] * 3 + [CALENDAR, CALENDAR, calendar_worded, CALENDAR],
                 "calendar confirming": [plain] * 3 + [CALENDAR, CALENDAR, CALENDAR, calendar_worded]}
        for name, frames in cases.items():
            for how in ("back_home", "to_hud"):
                with self.subTest(case=name, how=how):
                    rt = runtime()
                    with patch.object(pages, "screen_now", side_effect=frames + [frames[-1]] * 10), \
                            self.assertRaises(pages.GuardRefusal) as caught:
                        if how == "back_home":
                            daily.back_home(rt, daily.ZHAOXI)
                        else:
                            daily.to_hud(rt, Mock())
                    self.assertIn("升级", str(caught.exception))
                    self.assertEqual(rt.action.call_count, 1 if name.startswith("calendar") else 0)

    # Review p7-daily-r1, 3: once recovery left 每日灵感, the way on is back_home's.
    def test_the_way_back_at_the_start_keeps_to_the_daily_destinations(self):
        zhaoxi = daily_page("zhaoxi none", 0)
        for frames, stop, taps in (([zhaoxi] * 3 + [SHOP], SHOP[1], 1),
                                   ([zhaoxi] * 3 + [CALENDAR] * 4 + [zhaoxi], FRAMES["zhaoxi none"], 2),
                                   ([zhaoxi] * 3 + [CALENDAR] * 4 + [SHOP], SHOP[1], 2)):
            with self.subTest(taps=taps, last=frames[-1][0].title):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [frames[-1]] * 10):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], stop)
                self.assertIn("不该出现的页面", rejected[0][1])
                self.assertEqual(rt.action.call_count, taps)
        # Review p7-daily-r2, 1: a run that stopped right after 每日灵感's arrow left 奇想日历; the next start there
        # still needs the HUD after 奇想日历's arrow (商城 there: rejected with that frame, its arrow not tapped).
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                             pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        with patch.object(pages, "screen_now", side_effect=[zhaoxi] * 3 + [CALENDAR, (None, None, None)]):
            self.assertFalse(daily.to_hud(rt, Mock()))
        self.assertEqual(rt.action.call_count, 1)
        for after, done in ((SHOP, False), (HUD_SCREEN, True)):
            with self.subTest(restart_then=after[0].kind):
                rejected = []
                with patch.object(pages, "screen_now", side_effect=[CALENDAR] * 3 + [after] * 10):
                    self.assertEqual(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))), done)
                self.assertEqual([frame for frame, _ in rejected], [] if done else [SHOP[1]])
        self.assertEqual(rt.action.call_count, 3)
        # Review p7-daily-r3: the same with the title read 「奇想 日历」 (an OCR space): still 奇想日历, so 商城 after its
        # arrow is rejected (no shop arrow), and 奇想日历 read without the space afterwards is the page still open (no
        # second calendar arrow: the wait runs out and the start is refused). 每日灵感 read 「每日 灵感」 likewise.
        spaced = (Screen("page", {"back": BACK}, title="奇想 日历"), CALENDAR[1], CALENDAR[2])
        daily_spaced = (Screen("page", {"back": BACK}, title="每日 灵感"), zhaoxi[1], zhaoxi[2])
        for frames, stop, taps in (([spaced] * 3 + [SHOP], SHOP[1], 1), ([spaced] * 3 + [CALENDAR], CALENDAR[1], 1),
                                   ([daily_spaced] * 3 + [SHOP], SHOP[1], 1),
                                   ([daily_spaced] * 3 + [zhaoxi], zhaoxi[1], 1)):
            with self.subTest(start=frames[0][0].title, then=frames[-1][0].title):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [frames[-1]] * 40), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], stop)
                self.assertEqual(rt.action.call_count, taps)
        # Through daily.run: that frame saved, nothing more tapped.
        game = Game(start=zhaoxi)
        game.where, game.queue = "page", [zhaoxi] * 3 + [SHOP]
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], SHOP[1])

    def test_a_start_screen_that_is_not_safe_to_leave_stops_with_that_frame(self):
        popup = (UNKNOWN, np.ones((720, 1280, 3), np.uint8),
                 lambda node, override=None: hit([900, 100, 40, 40]) if node == actions.MODAL_CLOSE else MISS)
        game = Game(start=popup)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(saved(rt)[0], popup[1])

    def test_no_tap_next_to_a_daily_word(self):
        # 立即前往 within the margin of the circle's point (a layout that moved): a guard refusal, no tap.
        near = ("立即前往", [1150, 440, 100, 28])
        game = Game(page=daily_page("zhaoxi lit", 100, words=(near,)))
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertTrue(any("立即前往" in text for text in rt.logs), rt.logs)
        # Where it is on the device frames, it is far from every target.
        game = Game(page=daily_page("zhaoxi lit go", 100, words=(GO,)))
        result, rt = play(game)
        self.assert_claimed(result, rt, game)

    def test_a_user_stop_ends_the_task_without_a_failure_line(self):
        rt = SimpleNamespace(stopped=False, log=Mock())
        self.assertFalse(daily.fail(rt, daily.ZHAOXI, "没能回到大世界"))
        rt.log.assert_called_once()
        rt.log.reset_mock()
        with patch("android.device.android_user_stop", return_value=True):
            self.assertFalse(daily.fail(rt, daily.ZHAOXI, "没能回到大世界"))
        rt.log.assert_not_called()


def unread(page_, *nodes):
    """``page_`` (a screen tuple) with ``nodes`` not read on a copy of its frame: the same page in the same state with
    some text OCR flickered on (a scene particle beside it; client run 5, 2026-12-07)."""
    screen, frame, recognize = page_
    return screen, frame.copy(), lambda node, override=None: MISS if node in nodes else recognize(node, override)


def queued(game, name, frames):
    """Patch daily.``name`` so that ``frames`` are the next captures right after it returns."""
    real = getattr(daily, name)

    def wrapper(*args, **kwargs):
        result = real(*args, **kwargs)
        game.queue = list(frames)
        return result
    return patch.object(daily, name, wrapper)


class ClaimReadTests(RecordsMixin, unittest.TestCase):
    """Plan risk 703: every post-tap frame of a claim is logged as one detail line of data (claim_reads), never shown,
    never deciding anything."""

    @staticmethod
    def reads(rt):
        rows = [json.loads(text[len("claim read "):]) for text in rt.details if text.startswith("claim read ")]
        assert len(rows) == len(rt.details), rt.details
        return rows

    def test_each_post_tap_frame_of_a_landed_claim_is_logged_as_data(self):
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        rows = self.reads(rt)
        self.assertGreaterEqual(len(rows), 3)  # the blank frame, the layer, the claimed frames
        self.assertFalse(any(text.startswith("claim read") for text in rt.logs))  # data, not a shown line
        for row in rows:
            self.assertEqual((row["mode"], row["circle"]), (daily.ZHAOXI, 100))
            self.assertIsInstance(row["t"], float)
            self.assertLess(len(json.dumps(row, ensure_ascii=False)), 2000)  # numbers and labels, no pixels
        kinds = [row["kind"] for row in rows]
        self.assertIn("layer", kinds)
        layer = rows[kinds.index("layer")]
        self.assertEqual(layer["layer"]["recognised"], True)
        self.assertIsNone(layer["failed"])  # asked of views only
        last = rows[-1]
        self.assertEqual((last["kind"], last["failed"], last["tab"], last["refresh"], last["pointer"]),
                         ("view", None, daily.ZHAOXI, True, True))
        self.assertEqual([circle[0] for circle in last["circles"]], [daily.CLAIMED] + [daily.LOCKED] * 4)
        self.assertEqual(len(last["circles"][0]), 5)  # the look and its four colour shares
        self.assertEqual(len(last["preview_lines"]), 5)
        self.assertEqual((last["score"], last["digits"], last["view"]["score"]), (100, "100", 100))
        self.assertIn("pointer_box", last)

    def test_the_failed_condition_is_named_on_each_frame_of_a_claim_that_does_not_land(self):
        game = Game(claimed=daily_page("zhaoxi lit", 100))
        result, rt = play(game)
        self.assertFalse(result)
        self.assertTrue(any("没有看到它变成已领取" in text for text in rt.logs), rt.logs)
        rows = self.reads(rt)
        self.assertGreater(len(rows), 1)
        self.assertEqual({row["failed"] for row in rows}, {"tapped circle lit"})
        # The unexplained score (one tap on 100 at 200: the score read 300) names the score.
        game = Game(page=daily_page("zhaoxi lit", 100), claimed=daily_page("zhaoxi claimed", 200))
        result, rt = play(game)
        self.assertFalse(result)
        failed = [row["failed"] for row in self.reads(rt) if row["kind"] == "view"]
        self.assertTrue(failed and failed[-1].startswith("score 200 (before 100"), failed)

    def test_a_read_that_raises_is_logged_and_changes_nothing(self):
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        with patch.object(daily, "claim_reads", side_effect=ValueError("x")):
            result, rt = play(game)
        self.assertTrue(result, rt.logs)
        rows = self.reads(rt)
        self.assertTrue(rows and all(row["read_error"] == "ValueError" for row in rows), rows)
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        with patch.object(daily, "claim_reads", side_effect=LookupError("x")), self.assertRaises(LookupError):
            play(game)  # not one of the listed errors: raised, never swallowed

    def test_a_covered_pointer_reads_none_and_no_digits(self):
        frame, recognize = XINGHAI_PREVIEW_PAGE[1], XINGHAI_PREVIEW_PAGE[2]
        reads = daily.claim_reads(daily.XINGHAI, "view", daily.read_view(frame, recognize), frame,
                                  XINGHAI_PREVIEW_PAGE[0], recognize)
        self.assertEqual((reads["pointer"], reads["score"], reads["preview"]), (False, 0, 0))
        self.assertNotIn("digits", reads)
        self.assertEqual(reads["view"]["score"], None)


class SettleTests(RecordsMixin, unittest.TestCase):
    """A frame of the expected page with the needed text unread is not settled yet: each tap is decided again on
    fresh frames within its own wait and still goes out only on two frames that read everything; a flicker that
    outlasts the wait stops with nothing sent; another screen stops at once (client run 5, 2026-12-07)."""

    def runtime(self, valid=True):
        return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=valid),
                               pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))

    def test_the_card_label_unread_on_a_tap_frame_is_read_again(self):
        flicker = unread(CALENDAR, daily.CARD_NODES[daily.XINGHAI])
        for frames in ([CALENDAR, flicker, flicker], [CALENDAR, CALENDAR, flicker],
                       [CALENDAR, flicker, CALENDAR, flicker]):
            with self.subTest(frames=len(frames), confirming=frames[1] is CALENDAR):
                game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_shortcut=frames)
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])
                self.assertIs(game.sources[0], CALENDAR[1])
        # Unread for longer than OPEN_WAIT: no card tap, the last refusing frame saved.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_shortcut=[CALENDAR] + [flicker] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar"])
        self.assertIs(saved(rt)[0], flicker[1])
        # Another page on a tap frame stops at once, though the calendar would follow.
        for frames in ([CALENDAR, flicker, SHOP], [CALENDAR, CALENDAR, SHOP]):
            with self.subTest(other_at=len(frames)):
                game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_shortcut=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar"])
                self.assertIs(saved(rt)[0], SHOP[1])

    def test_the_tab_label_or_reading_unread_on_a_tap_frame_is_read_again(self):
        # 星海拾光 asked, 每日灵感 opening on 朝夕心愿 (game.other): the 星海拾光 label unread, or the score's digits read
        # 「1OO」, on the tab tap's deciding or confirming frame.
        none = daily_page("zhaoxi none", 0)
        label = unread(none, daily.TAB_NODES[daily.XINGHAI])
        score = (none[0], FRAMES["zhaoxi none"].copy(), page_recognizer("zhaoxi none", "1OO"))
        self.assertEqual(daily.classify(SimpleNamespace(_frame_still_valid=lambda f: True), *score)[0], "unsettled")
        for frames in ([label], [none, label], [score], [none, score], [label, none, score]):
            with self.subTest(frames=len(frames), first=frames[0] is none):
                game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
                game.other = none
                with queued(game, "open_page", frames):
                    result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", f"tab {daily.XINGHAI}", "back",
                                             "back"])
                self.assertIs(game.sources[1], FRAMES["zhaoxi none"])
        # The reading unread through more than TRANSITION_ALLOWANCE of the wait before the tab tap: waited through.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        game.other = none
        with queued(game, "open_page", [score] * 6):
            result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps[2], f"tab {daily.XINGHAI}")
        # Unread past OPEN_WAIT: no tab tap, that frame saved.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        game.other = none
        with queued(game, "open_page", [none] + [label] * 40):
            result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], label[1])
        # The page already showing the asked tab, or another page, on a tap frame stops at once.
        for other, stop in ((daily_page("xinghai", 0), FRAMES["xinghai"]), (SHOP, SHOP[1])):
            for frames in ([label, other], [none, other]):
                with self.subTest(other=stop is SHOP[1], confirming=frames[0] is none):
                    game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
                    game.other = none
                    with queued(game, "open_page", frames):
                        result, rt = play(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
                    self.assertIs(saved(rt)[0], stop)

    def test_the_reading_unread_while_the_page_opens_is_waited_through(self):
        score = (daily_page("xinghai", 0)[0], FRAMES["xinghai"].copy(), page_recognizer("xinghai", "1OO"))
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_card=[score] * 6)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_card=[score] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], score[1])
        self.assertTrue(any("超时" in text for text in rt.logs), rt.logs)
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_card=[score, score, SHOP])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], SHOP[1])

    def claim_game(self, frames):
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        return game, queued(game, "settle", frames)

    def test_the_reading_or_the_lit_face_unread_on_a_claim_tap_frame_is_read_again(self):
        lit = XINGHAI_LIT_PAGE
        score = (lit[0], FRAMES["xinghai lit"].copy(), page_recognizer("xinghai lit", "1OO", lit=True))
        face = unread(lit, daily.CIRCLE_LIT)
        for frames in ([score], [lit, score], [face], [lit, face], [score, lit, face]):
            with self.subTest(frames=len(frames), face=frames[-1] is face):
                game, patcher = self.claim_game(frames)
                with patcher:
                    result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
                self.assertIs(game.sources[1], FRAMES["xinghai lit"])
                self.assertEqual(self.pending(), set())
        # Unread past OPEN_WAIT: no claim, the record taken back, that frame saved.
        for flicker in (score, face):
            with self.subTest(persistent=flicker is face):
                game, patcher = self.claim_game([flicker] * 40)
                with patcher:
                    result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
                self.assertIs(saved(rt)[0], flicker[1])
                self.assertEqual(self.pending(), set())
        # A reading that differs from the settled one (claimed elsewhere: the claimed circle with its preview), the
        # other tab or another page on a tap frame stops at once, though the lit page would follow.
        for other, stop in ((XINGHAI_PREVIEW_PAGE, FRAMES["xinghai claimed preview"]),
                            (daily_page("zhaoxi none", 0), FRAMES["zhaoxi none"]), (SHOP, SHOP[1])):
            for frames in ([score, other], [lit, other]):
                with self.subTest(stop=other[0].title, confirming=frames[0] is lit):
                    game, patcher = self.claim_game(frames)
                    with patcher:
                        result, rt = play(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
                    self.assertIs(saved(rt)[0], stop)
                    self.assertEqual(self.pending(), set())
        # The account binding void (a focus change right after the record was written) on a frame of the flicker:
        # stop at once with that frame, no claim, nothing read again.
        from android import account
        binding_frame = np.zeros((1, 1, 3), np.uint8)
        valid = {"binding": True}
        self.identify.side_effect = lambda rt_: account.Binding(KEY, binding_frame)
        original_mark = daily.PendingClaims.mark

        def mark_then_focus_change(record, key):
            original_mark(record, key)
            valid["binding"] = False
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        CURRENT[:] = [game]
        rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), diagnostic=Mock(),
                             TOUCH_KEY_ATTEMPTS=3, action=game.click,
                             _frame_still_valid=lambda frame: valid["binding"] or frame is not binding_frame)
        rt.log = logger(rt)
        with queued(game, "settle", [score, lit, lit]), \
                patch.object(daily.PendingClaims, "mark", mark_then_focus_change), \
                patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(pages, "screen_now", side_effect=game.screen_now), \
                patch.object(pages, "tap_shortcut", side_effect=game.shortcut), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.run(rt, daily.XINGHAI))
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], score[1])
        self.assertEqual(self.pending(), set())  # nothing went out: taken back

    def test_a_layer_text_unread_is_waited_through_and_never_tapped_on(self):
        layer_ = LAYER_SCREENS["xinghai"]
        title_only, hint_only = unread(layer_, daily.LAYER_HINT), unread(layer_, daily.LAYER_TITLE)
        for frames in ([title_only], [hint_only]):
            self.assertTrue(daily.partial_layer(*frames[0], daily.XINGHAI))
        self.assertFalse(daily.partial_layer(*layer_, daily.XINGHAI))  # both read: the layer itself
        self.assertFalse(daily.partial_layer(*unread(LAYER_SCREENS["monthly"], daily.LAYER_HINT), daily.XINGHAI))
        self.assertFalse(daily.partial_layer(*unread(layer_, daily.LAYER_HINT), daily.ZHAOXI))
        for node, result in ((actions.MODAL_CLOSE, hit([929, 177, 36, 36])), (actions.QUIT_TITLE, None)):
            changed = (lambda node_, override=None, node=node, result=result:
                       result if node_ == node else title_only[2](node_, override))
            self.assertFalse(daily.partial_layer(title_only[0], title_only[1], changed, daily.XINGHAI))
        cases = {"deciding": ([layer_, hint_only, "layer"], ()), "confirming": ([layer_, layer_, title_only, "layer"], ()),
                 "both": ([layer_, title_only, layer_, hint_only, "layer"], ()),
                 "before the tap": ([title_only, hint_only, title_only, "layer"], ()),
                 "after the tap": (["layer"], [hint_only, title_only, hint_only])}
        for name, (after_claim, after_dismiss) in cases.items():
            with self.subTest(case=name):
                game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=after_claim,
                            after_dismiss=after_dismiss)
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
                self.assertIs(game.sources[2], layer_[1])
        # Unread past the dismissal's wait: no blank tap, the claim's record kept, that frame saved; and past the
        # claim's wait before any layer showed whole.
        for after_claim, words in (([layer_] + [hint_only] * 40, "在点之前变了"), ([hint_only] * 40, "没有看到它变成已领取")):
            with self.subTest(words=words):
                game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=after_claim)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim"])
                self.assertIs(saved(rt)[0], hint_only[1])
                self.assertTrue(any(words in text for text in rt.logs), rt.logs)
                self.assertEqual(self.pending(), {"xinghai:0"})
        # Another screen (nothing of the layer over the tab) on a tap frame stops at once.
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE,
                    after_claim=[layer_, hint_only, SHOP, "layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim"])
        self.assertIs(saved(rt)[0], SHOP[1])

    def test_the_page_unsettled_after_the_claim_is_waited_for_until_the_deadline(self):
        # The claimed page with its score's digits read 「1OO」 on two frames (past TRANSITION_ALLOWANCE on the test
        # clock, within AFTER_DISMISS_WAIT): waited for.
        claimed = (XINGHAI_PREVIEW_PAGE[0], FRAMES["xinghai claimed preview"].copy(),
                   page_recognizer("xinghai claimed preview", "1OO"))
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[claimed] * 2)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[claimed] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], claimed[1])
        self.assertTrue(any("没有看到它变成已领取" in text for text in rt.logs), rt.logs)
        self.assertEqual(self.pending(), {"xinghai:0"})
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[claimed, claimed, SHOP])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], SHOP[1])
        # Such a frame starts the settling over: claimed, unsettled, claimed is not yet two settled frames.
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[XINGHAI_PREVIEW_PAGE, claimed, XINGHAI_PREVIEW_PAGE, SHOP])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], SHOP[1])

    def test_the_tab_unread_at_the_start_is_read_again(self):
        # Codex p8-unit6-r1, 2: a run started where a stopped one left 每日灵感 (to_hud before the task).
        zhaoxi = daily_page("zhaoxi none", 0)
        flicker = unread(zhaoxi, daily.TAB_NODES[daily.ZHAOXI])
        rest = [CALENDAR] * 4 + [HUD_SCREEN]
        for frames in ([flicker, flicker] + [zhaoxi] * 3, [zhaoxi, flicker, zhaoxi, zhaoxi],
                       [zhaoxi, zhaoxi, flicker, zhaoxi, zhaoxi]):
            with self.subTest(frames=len(frames), first=frames[0] is zhaoxi):
                rt, rejected = self.runtime(), []
                with patch.object(pages, "screen_now", side_effect=frames + rest), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertTrue(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertEqual((rt.action.call_count, rejected), (2, []))
                self.assertIs(rt.action.call_args_list[0].kwargs["source_frame"], zhaoxi[1])
        for frames in ([flicker] * 40, [zhaoxi] + [flicker] * 40):  # unread past OPEN_WAIT: refused, no arrow
            with self.subTest(persistent=len(frames)):
                rt, rejected = self.runtime(), []
                with patch.object(pages, "screen_now", side_effect=frames), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                rt.action.assert_not_called()
                self.assertIs(rejected[0][0], flicker[1])
        # Once 每日灵感 was left (奇想日历 after its arrow), 每日灵感 again with its tab unread is refused at once
        # (Codex p8-unit6-r2, 1), even with the HUD next.
        rt, rejected = self.runtime(), []
        with patch.object(pages, "screen_now", side_effect=[zhaoxi, zhaoxi, zhaoxi, CALENDAR, flicker, HUD_SCREEN]), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertEqual(rt.action.call_count, 1)
        self.assertIs(rejected[0][0], flicker[1])
        rt, rejected = self.runtime(), []  # another page on a tap frame still refuses at once
        with patch.object(pages, "screen_now", side_effect=[zhaoxi, flicker, SHOP] + [zhaoxi] * 10 + rest), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        rt.action.assert_not_called()
        self.assertIs(rejected[0][0], SHOP[1])

    def test_the_tab_unread_on_the_way_back_is_read_again(self):
        zhaoxi = daily_page("zhaoxi none", 0)
        flicker = unread(zhaoxi, daily.TAB_NODES[daily.ZHAOXI])  # no tab told
        rest = [CALENDAR] * 4 + [HUD_SCREEN]
        for frames in ([flicker, flicker] + [zhaoxi] * 3, [zhaoxi, flicker, zhaoxi, zhaoxi],
                       [zhaoxi, zhaoxi, flicker, zhaoxi, zhaoxi], [flicker, zhaoxi, flicker, zhaoxi, zhaoxi]):
            with self.subTest(frames=len(frames), first=frames[0] is zhaoxi):
                rt = self.runtime()
                with patch.object(pages, "screen_now", side_effect=frames + rest), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertTrue(daily.back_home(rt, daily.ZHAOXI))
                self.assertEqual(rt.action.call_count, 2)
                self.assertIs(rt.action.call_args_list[0].kwargs["source_frame"], zhaoxi[1])
        # Unread past OPEN_WAIT on the first look or on a tap frame: no arrow, that frame kept.
        for frames, raised in (([flicker] * 40, daily.Stop), ([zhaoxi] + [flicker] * 40, pages.FrameMismatch)):
            with self.subTest(raised=raised.__name__):
                rt = self.runtime()
                with patch.object(pages, "screen_now", side_effect=frames), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                        self.assertRaises(raised) as caught:
                    daily.back_home(rt, daily.ZHAOXI)
                error = caught.exception
                self.assertIs(error.frames[0] if raised is daily.Stop else error.frame, flicker[1])
                rt.action.assert_not_called()
        # The other tab after a flicker stops at once (first look, or a tap frame).
        xinghai = daily_page("xinghai", 0)
        for frames in ([flicker, xinghai], [zhaoxi, flicker, xinghai], [zhaoxi, zhaoxi, xinghai]):
            with self.subTest(other_at=len(frames)):
                rt = self.runtime()
                with patch.object(pages, "screen_now", side_effect=frames + [zhaoxi] * 10 + rest), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                        self.assertRaises((daily.Stop, pages.FrameMismatch)) as caught:
                    daily.back_home(rt, daily.ZHAOXI)
                error = caught.exception
                self.assertIs(error.frames[0] if isinstance(error, daily.Stop) else error.frame, xinghai[1])
                rt.action.assert_not_called()
        # Frames voided by focus changes spend the attempts: no endless look, no arrow.
        rt = self.runtime(valid=False)
        with patch.object(pages, "screen_now", side_effect=[zhaoxi] * 10), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                self.assertRaises(daily.Stop) as caught:
            daily.back_home(rt, daily.ZHAOXI)
        self.assertIn("返回次数用完了", str(caught.exception))
        rt.action.assert_not_called()


class EntryTests(unittest.TestCase):

    def test_the_nodes_and_the_task_list(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_daily.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), set(daily.NODES))
        for entry in ("MaaNikki_Android_Zhaoxi", "MaaNikki_Android_Xinghai"):
            task = overlay_task(entry)
            self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
            self.assertTrue(task["description"])  # the old note
        import re
        for text in ("立即前往", "星光小铺", "购买", "升级"):
            self.assertTrue(re.search(nodes[daily.DAILY_WORDS]["expected"], text), text)
        self.assertEqual(nodes[daily.DAILY_WORDS]["expected"], daily.DAILY_PATTERN)  # the shortcut's words
        for text in ("朝夕心愿", "星海拾光", "每日灵感", "每日4点刷新", "100", "奇想日历"):
            self.assertFalse(re.search(nodes[daily.DAILY_WORDS]["expected"], text), text)


class OptionalStepTests(unittest.TestCase):
    """Risk 709: an optional step (C 拍照, D 点赞) that stops before its own tap on a page it recognises is walked
    back from, noted and the task goes on; every other stop stays final."""
    L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED

    def collect(self, *, photo_step=True, like_step=True, back=True, mode=daily.XINGHAI, monster_step=True):
        from android import options, wish_scan
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.frame = frame
        rt = SimpleNamespace(stopped=False, logs=[], diagnostic=Mock())
        rt.log = lambda text: rt.logs.append(text)
        records = Mock(keys=Mock(return_value=set()), load=Mock(return_value={"pending": {}}), binding="b")
        self.calls, self.walks = [], []

        def step(name, outcome):
            def run(*_args):
                self.calls.append(name)
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome
            return run

        def walked(rt_, rejected, attempts=daily.STEP_BACK_ATTEMPTS, accept=daily.step_page):
            self.calls.append("step_back")
            self.walks.append((attempts, accept))
            if back is True:
                return True
            rejected("refused frame", "画面不对")
            return False
        done = daily.View(mode, 200, (self.C, self.N, self.N, self.N, self.N))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(mode, 200, (self.L, self.N, self.N, self.N,
                                                                                    self.N)), frame)), \
                patch.object(daily, "open_record", return_value=records), \
                patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(wish_scan, "wanted", return_value=(True, "要做")), \
                patch.object(options, "switch_on", side_effect=lambda rt, node: node != options.ZHAOXI_JIHUA), \
                patch.object(daily, "photo_first", side_effect=step("photo", photo_step)), \
                patch.object(daily, "like_first", side_effect=step("like", like_step)), \
                patch.object(daily, "monster_first", side_effect=step("monster", monster_step)), \
                patch.object(daily, "step_back", side_effect=walked), \
                patch.object(daily, "claim", return_value=(done, frame)) as self.claim, \
                patch.object(daily, "back_home", return_value=True) as self.home, \
                patch("android.device.android_user_stop", return_value=False):
            result = daily.collect(rt, mode)
        return result, rt

    def test_the_monster_step_follows_the_photo_on_zhaoxi_and_walks_back_by_its_own_pages(self):
        from android import claim_records
        result, rt = self.collect(mode=daily.ZHAOXI)
        self.assertTrue(result)
        self.assertEqual(self.calls, ["photo", "monster"])  # no like on 朝夕心愿
        stop = pages.FrameMismatch("弹窗不对", None, "dlg", None)
        result, rt = self.collect(mode=daily.ZHAOXI, monster_step=claim_records.StepNotDone(stop))
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo", "monster", "step_back"])
        self.assertEqual(self.walks, [(daily.MONSTER_BACK_ATTEMPTS, daily.monster_page)])
        self.assertIn("拍照做完了；魔物试炼没有做完（弹窗不对）", rt.logs[-1])
        self.assertTrue(all(daily.monster_page(title, "f", "r") for title in ("魔物试炼幻境", "幻境挑战", "奇想日历")))
        self.assertFalse(any(daily.monster_page(title, "f", "r") for title in ("祝福闪光幻境", "星绘图册", "美鸭梨")))

    def test_no_stop_is_as_before(self):
        result, rt = self.collect()
        self.assertTrue(result)
        self.assertEqual(self.calls, ["photo", "like"])
        self.claim.assert_called_once()
        self.assertFalse(any("本项未完成" in text or "没有做完" in text for text in rt.logs), rt.logs)
        rt.diagnostic.assert_not_called()

    def test_a_photo_stop_before_its_tap_is_walked_back_and_the_task_goes_on(self):
        from android import claim_records, photo
        stop = pages.FrameMismatch("打开相机时出现了不该出现的画面", None, "cam", None)
        result, rt = self.collect(photo_step=claim_records.StepNotDone(stop))
        self.assertFalse(result)  # a due step not done: the task is not succeeded
        self.assertEqual(self.calls, ["photo", "step_back", "like"])
        self.claim.assert_called_once()  # the claims still made
        self.assertEqual(self.home.call_count, 2)  # before the steps, after the claims
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "cam")
        final = rt.logs[-1]
        self.assertIn("拍照没有做完（打开相机时出现了不该出现的画面）", final)
        self.assertIn("点赞做完了", final)
        self.assertIn("领取照常做完", final)
        self.assertIn("本项未完成", final)
        self.assertTrue(any("今天的记录没有写" in text for text in rt.logs), rt.logs)
        # the same with photo.Stop's frames
        result, rt = self.collect(like_step=claim_records.StepNotDone(photo.Stop("x", ["a", "b"])))
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo", "like", "step_back"])
        self.assertEqual([c.kwargs["image"] for c in rt.diagnostic.call_args_list], ["a", "b"])
        self.assertIn("拍照做完了；点赞没有做完（x）", rt.logs[-1])

    def test_both_steps_stopping_still_claim(self):
        from android import claim_records, lookbook
        result, rt = self.collect(photo_step=claim_records.StepNotDone(lookbook.Stop("p")),
                                  like_step=claim_records.StepNotDone(lookbook.Stop("q")))
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo", "step_back", "like", "step_back"])
        self.claim.assert_called_once()
        self.assertIn("拍照没有做完（p）；点赞没有做完（q）", rt.logs[-1])

    def test_a_way_back_that_does_not_arrive_is_final(self):
        from android import claim_records, lookbook
        with self.assertRaises(daily.Stop) as caught:
            self.collect(photo_step=claim_records.StepNotDone(lookbook.Stop("p")), back=False)
        self.assertEqual(caught.exception.frames, ["refused frame"])
        self.assertEqual(self.calls, ["photo", "step_back"])
        self.claim.assert_not_called()

    def test_a_final_stop_of_a_step_ends_the_task(self):
        from android import photo
        for error in (photo.Stop("按了一次快门之后"), pages.FrameMismatch("x", None, "f", None), RuntimeError("x")):
            with self.subTest(type(error).__name__):
                with self.assertRaises(type(error)):
                    self.collect(photo_step=error)
                self.assertEqual(self.calls, ["photo"])
                self.claim.assert_not_called()

    def test_a_step_that_stops_the_run(self):
        result, _rt = self.collect(photo_step=False)
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo"])
        self.claim.assert_not_called()


class StepBackTests(unittest.TestCase):
    """Risk 709: the way back after a step's stop: only the pages the steps go through, then the HUD twice."""

    def test_step_page(self):
        from android import dig
        for title in ("大喵相机", "大喵相机·普通模式", "大喵相机 · 普通模式", "星绘图册"):
            with self.subTest(title):
                self.assertTrue(daily.step_page(title, "f", None))
        with patch.object(dig, "guarded", return_value=Mock(return_value=True)) as guarded:
            self.assertTrue(daily.step_page("美鸭梨", "f", "r"))
        guarded.assert_called_once_with(actions.BACK_ARROW)
        guarded.return_value.assert_called_once_with("f", "r")
        with patch.object(dig, "guarded", return_value=Mock(return_value=False)):
            self.assertFalse(daily.step_page("美鸭梨", "f", "r"))
        with patch.object(dig, "guarded", return_value=Mock(return_value=True)):
            for title in ("大喵相机·人像模式", "美鸭梨挖掘", "星绘图册设置", "奇想日历", "每日灵感", "商城", ""):
                with self.subTest(title):
                    self.assertFalse(daily.step_page(title, "f", "r"))

    def walk(self, *, home=True, looks=None):
        hud = Screen("hud", {"duck": [24, 12, 66, 66]})
        looks = list(looks if looks is not None else [(hud, "h1", None), (hud, "h2", None)])
        rt = SimpleNamespace(stopped=False, _frame_still_valid=lambda frame: frame != "void")
        refused = []
        with patch.object(pages, "to_hud", return_value=home) as to_hud, \
                patch.object(pages, "screen_now", side_effect=looks):
            result = daily.step_back(rt, lambda frame, why: refused.append(frame))
        return result, to_hud, refused

    def test_step_back(self):
        result, to_hud, refused = self.walk()
        self.assertTrue(result)
        self.assertEqual(to_hud.call_args.args[1], daily.STEP_BACK_ATTEMPTS)
        self.assertEqual(daily.STEP_BACK_ATTEMPTS, 2)
        self.assertIs(to_hud.call_args.kwargs["accept"], daily.step_page)
        self.assertTrue(to_hud.call_args.kwargs["single"])
        self.assertEqual(refused, [])
        result, _to_hud, _refused = self.walk(home=False)
        self.assertFalse(result)
        hud = Screen("hud", {"duck": [24, 12, 66, 66]})
        page = Screen("page", {}, title="大喵相机")
        for name, looks, frame in (("a page", [(hud, "h1", None), (page, "p", None)], "p"),
                                   ("a void frame", [(hud, "void", None)], "void"),
                                   ("no screen", [(None, "n", None)], "n")):
            with self.subTest(name):
                result, _to_hud, refused = self.walk(looks=looks)
                self.assertFalse(result)
                self.assertEqual(refused, [frame])
        result, _to_hud, refused = self.walk(looks=[(None, None, None)])
        self.assertFalse(result)
        self.assertEqual(refused, [])


if __name__ == "__main__":
    unittest.main()

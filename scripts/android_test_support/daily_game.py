"""The composed 每日灵感 pages, the scripted game, the play helper and the records mixin the daily test files
(scripts/test_android_daily_*.py) share: moved verbatim from test_android_daily.py (refactor lead 122). The
names exec(COMPOSE) binds here (page, layer, logger, ...) are imported from this module where a test file reads
them; CURRENT is one list, mutated in place by play()."""
from __future__ import annotations

import itertools
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from android import actions, daily, pages
from android.actions import Screen

ROOT = Path(__file__).resolve().parents[2]

FIXTURES = ROOT / "scripts/fixtures/android"


from android_test_support.daily_frames import COMPOSE  # noqa: E402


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


SHOP = (Screen("page", {"back": BACK}, title="商城"), np.zeros((720, 1280, 3), np.uint8),
        lambda node, override=None: hit(BACK) if node == actions.BACK_ARROW else MISS)


BLANK = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)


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

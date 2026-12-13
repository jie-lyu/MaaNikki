"""The scripted weekly-gift shop (moved verbatim from test_android_weekly.py): the gift list frames, the shortcut
plans, ``Game`` reacting to the taps and ``play``, used by the test_android_weekly_*.py files and
test_android_exchange."""
from __future__ import annotations

import itertools
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from android import actions, pages, shop
from android.actions import Screen


BACKGROUND = (193, 226, 238)  # BGR of the empty gift list (saved frames)


GOLD = (70, 150, 200)


TAB_BOX = [8, 335, 100, 28]  # in the 3.0 left rail (x 0-128)


BACK_BOX = [37, 22, 40, 40]


HUD = Screen("hud", {"duck": [30, 18, 54, 54]})


SHORTCUT = [655, 48]  # the 商城 shortcut on the HUD


SHORTCUT_MARK = "test:shortcut"  # answered only by a frame of the scripted HUD with the shortcut in place


SHOP = Screen("page", {"back": BACK_BOX}, title="商城")


def row(text, box):
    return SimpleNamespace(text=text, box=list(box))


def result(rows):
    rows = list(rows)
    if not rows:
        return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[])
    return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows)


MISS = result([])


def gift(content_y, centre, band="免费", pill=True, counter="本周限购0/1"):
    return {"y": content_y, "x": centre, "band": band, "pill": pill, "counter": counter}


def sold_out_week():
    """The three gifts where survey c3 found them: 虹迹赠礼 mid-list, 芳馨赠礼 and 星实置业之礼 at the end (content y)."""
    return {"虹迹赠礼": gift(1200, 839), "芳馨赠礼": gift(1700, 839), "星实置业之礼": gift(2017, 377)}


# The 3.0 left column as session 2 showed it, scrolled by ``offset``: label tops 91 px apart (周年盛惠 at 113), the
# labels inferred below the first screen (闪闪宝藏罐, then 甄选礼包 near y 750) after 美鸭梨优选.
COLUMN_LABELS = ("周年盛惠", "臻享累赠", "当季新选", "心享好礼", "收藏家之函", "美鸭梨优选", "闪闪宝藏罐", "甄选礼包")


COLUMN_DARK = (24, 16, 20)  # BGR of the dark gaps (V ~24)


def column_top(index, offset):
    return 113 + 91 * index - offset


def column_boxes(offset):
    """``(label, label box, English line box)`` of every row wholly in the column (y 95-655) at ``offset``."""
    rows = []
    for index, label in enumerate(COLUMN_LABELS):
        top = column_top(index, offset)
        if 95 <= top and top + 41 <= 655:
            rows.append((label, [8, top, 100, 26], [22, top + 27, 104, 14]))
    return rows


def column_frame(offset, *, selected=None):
    """A 3.0 shop frame's left column: bright label bars, dimmer English lines, a red dot above each label at x 133, the
    divider at x 141-144, on the dark column; ``selected``: that label's box violet (a selected 3.0 tab)."""
    frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
    frame[:, 141:145] = (60, 50, 55)
    for label, (x, y, w, h), (ex, ey, ew, eh) in column_boxes(offset):
        index = COLUMN_LABELS.index(label)
        if label == selected:
            frame[y - 6:y + h + 6, 0:128] = (200, 60, 140)  # violet (H ~150)
        frame[y + 6:y + h - 4, x + 22:x + 22 + 8 * len(label) + 3 * index] = (210, 210, 210)  # thin, as strokes
        frame[ey + 3:ey + eh - 3, ex:ex + ew] = (80, 110, 130)
        frame[max(0, y - 10):y + 6, 126:141] = (80, 80, 240)
    frame[700:720, :] = 0  # below the column (y >= 655 is never looked at)
    return frame


def list_frame(offset, *, selected=True):
    """The gift list at ``offset``: non-periodic bars in the card columns move with the list; the column at x ~960-1110
    stays empty background (where the swipes start)."""
    frame = np.full((720, 1280, 3), BACKGROUND, np.uint8)
    rng = np.random.default_rng(7)
    for content_y in np.cumsum(rng.integers(30, 90, 80)):
        y = int(content_y) - offset + shop.LIST_TOP
        if shop.LIST_TOP <= y < 700:
            frame[y:y + 12, 290:950] = frame[y:y + 12, 1120:1180] = (60, 90, 120)
    if selected:
        x, y, w, h = TAB_BOX
        frame[y:y + h, x:x + w] = GOLD
    return frame


class Game:
    """A scripted 商城: the HUD, the shop as the shortcut opens it (``opening``: "left", the tab in view, unselected;
    "event", the opening event tab with 甄选礼包 out of view), then the gift list, moved ``step`` px per list swipe up
    to ``end`` (``stuck``: swipes do nothing). The left tab list is never swiped (safe-stop until the 3.0 re-survey).
    ``screens``: frames shown instead of the state, one per capture, once the given number of touches (the shortcut
    tap included) has been sent. ``tab_error``: the 甄选礼包 recognition cannot run. ``opening="column"``: game 3.0's
    shop, the left column with 甄选礼包 below its first screen, moved ``column_step`` px per column swipe up to
    ``column_end``."""

    def __init__(self, gifts=None, *, step=300, end=None, stuck=False, start="hud", screens=None,
                 forbidden=(), prices=(), tab_error=False, opening="left", column_step=200, column_end=400):
        self.gifts = gifts if gifts is not None else sold_out_week()
        last = max(g["y"] for g in self.gifts.values()) if self.gifts else 1400
        self.step, self.end = step, end if end is not None else last - 598
        self.stuck, self.where, self.offset = stuck, start, 0
        self.screens, self.forbidden, self.prices = dict(screens or {}), list(forbidden), list(prices)
        self.touches, self.swipes, self.tab_error = [], 0, tab_error
        self.shortcuts = 0  # shortcut taps (kept out of ``touches``; ``screens`` counts both)
        self.opening = opening
        self.column, self.column_step, self.column_end, self.column_swipes = 0, column_step, column_end, 0

    def column_tab(self):
        """The 甄选礼包 label's box when it is in the column's OCR area (GIFTS_TAB: y 100-675)."""
        top = column_top(COLUMN_LABELS.index("甄选礼包"), self.column)
        return [30, top, 80, 26] if 95 <= top and top + 26 <= 655 else None  # GIFTS_TAB reads y 95-655

    def titles(self):
        return {name: [g["x"] - 45, g["y"] - self.offset, 90, 28] for name, g in self.gifts.items()
                if shop.LIST_TOP <= g["y"] - self.offset <= 700}

    def recognize(self, node, override=None):
        if node == SHORTCUT_MARK:
            return result([row("商城", SHORTCUT + [1, 1])]) if self.where == "hud" else MISS
        if node == pages.FORBIDDEN:
            return result(self.forbidden)
        if node == shop.PRICE_GUARD:
            return result(self.prices)
        if node == shop.GIFTS_TAB:
            if self.tab_error:
                return None
            if self.where == "column":
                box = self.column_tab()
                return result([row("甄选礼包", box)]) if box else MISS
            return result([row("甄选礼包", TAB_BOX)]) if self.where in ("left", "gifts") else MISS
        if node == shop.COLUMN_TEXT:
            if self.where != "column":
                return MISS
            return result(row(text, box) for label, label_box, english in column_boxes(self.column)
                          for text, box in ((label, label_box), ("[SPRAZS.NEOLE]", english)))
        if node == actions.BACK_ARROW:
            return result([row("", BACK_BOX)])
        titles = self.titles()
        if node == shop.GIFT_TITLE:
            return result(row(name, box) for name, box in titles.items())
        offsets = {shop.CARD_TEXT: shop.BAND, shop.SOLD_OUT: shop.PILL, shop.WEEKLY_LIMIT: shop.LIMIT}
        if node in offsets:
            for name, box in titles.items():
                region = shop._region(box, offsets[node])
                if override and override.get("roi") == region:
                    card = self.gifts[name]
                    text = {shop.CARD_TEXT: card["band"], shop.SOLD_OUT: "已售罄" if card["pill"] else "",
                            shop.WEEKLY_LIMIT: card["counter"]}[node]
                    return result([row(text, region)] if text else [])
            return MISS
        return MISS

    def screen_now(self, rt):
        if self.screens.get(len(self.touches) + self.shortcuts):
            return self.screens[len(self.touches) + self.shortcuts].pop(0)
        if self.where == "hud":
            return HUD, np.zeros((720, 1280, 3), np.uint8), self.recognize
        if self.where == "column":
            return SHOP, column_frame(self.column), self.recognize
        if self.where in ("event", "left"):
            return SHOP, list_frame(0, selected=False), self.recognize
        return SHOP, list_frame(self.offset), self.recognize

    def key(self, name):
        assert name == "shop" and self.where == "hud"
        self.where = self.opening
        return True

    def action(self, name, source_frame=None, **fields):
        assert source_frame is not None
        assert type(fields.pop("_not_after")) is float  # every strict tap and swipe carries its deadline
        if name == "Swipe":
            assert set(fields) == {"begin", "end", "duration"} and type(fields["duration"]) is int
            self.touches.append(("swipe", tuple(fields["begin"]), tuple(fields["end"]), fields["duration"]))
            if fields["begin"][0] < shop.LIST[0]:  # the 3.0 left column, only on its dark gaps
                assert self.where == "column", "the left column is swiped only on game 3.0's column"
                assert fields["begin"][0] == fields["end"][0] == shop.COLUMN_X
                self.column_swipes += 1
                self.column = min(self.column_end, self.column + self.column_step)
                return True
            assert self.where == "gifts"
            self.swipes += 1
            if not self.stuck:
                self.offset = min(self.end, self.offset + self.step)
            return True
        target = fields["target"]
        if target == SHORTCUT:
            assert self.where == "hud"
            self.shortcuts += 1
            return self.key("shop")
        if target == TAB_BOX or (self.where == "column" and target == self.column_tab()):
            self.touches.append("tab")
            self.where = "gifts"
            return True
        if target == BACK_BOX:
            self.touches.append("back")
            self.where = "hud"
            return True
        raise AssertionError(f"unexpected tap {target}")


def unknown_frame(nodes=None):
    nodes = nodes or {}
    return (Screen("unknown", reason="认不出当前画面"), np.zeros((720, 1280, 3), np.uint8),
            lambda node, override=None: nodes.get(node, MISS))


def plan_shortcut(action, screen, recognize):
    """actions.plan_tap for the scripted HUD: the shortcut where the frame says it is."""
    assert action == "shop" and screen.kind == "hud"
    found = recognize(SHORTCUT_MARK)
    if not actions._hit(found):
        raise actions.ScreenUnrecognised("大世界的快捷栏上找不到「商城」")
    return actions.Plan(list(found.box[:2]), "label", True, "商城", SHORTCUT[0])


def confirm_shortcut(plan, recognize):
    """actions.confirm_shortcut for the scripted HUD: only a frame that shows the shortcut in the same place."""
    found = recognize(SHORTCUT_MARK)
    if actions._hit(found) and list(found.box[:2]) == plan.target:
        return list(found.box[:2]), None
    return None, "「商城」的标签不在原位，没有点"


ACCOUNT_KEY = "0123456789abcdef"


def play(game, *, told=None, root=None):
    """shop.run on ``game``; the account told at the start is ``told`` (default: a Binding that holds), its records
    under ``root`` (default: a fresh temporary folder, removed afterwards)."""
    from android import account
    if root is None:
        with tempfile.TemporaryDirectory() as tmp:
            return play(game, told=told, root=Path(tmp))
    if told is None:
        told = account.Binding(ACCOUNT_KEY, np.zeros((1, 1, 3), np.uint8))
    with patch.object(shop, "tell_account", return_value=told), patch.object(shop, "data_root", return_value=root), \
            patch.object(shop, "sent_inputs", side_effect=lambda: len(game.touches) + game.shortcuts):
        return _play(game)


def _play(game):
    rt = SimpleNamespace(stopped=False, logs=[], key=Mock(side_effect=AssertionError("no named action")),
                         _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                         diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3, action=game.action)
    rt.log = rt.logs.append
    game.rt = rt
    # pages.tap_shortcut captures its confirming frame without reading the screen: the next scripted frame, recognised
    # by its own recogniser (its screen is not looked at).
    captured = []

    def capture():
        _screen, frame, recognize = game.screen_now(rt)
        captured.append((frame, recognize))
        return frame
    rt._fresh_device_frame = capture
    rt._recognizer_on = lambda frame: next(recognize for shown, recognize in reversed(captured) if shown is frame)
    with patch.object(pages, "screen_now", side_effect=game.screen_now), \
            patch.object(actions, "plan_tap", side_effect=plan_shortcut), \
            patch.object(actions, "confirm_shortcut", side_effect=confirm_shortcut), \
            patch.object(shop, "keep_frame") as kept, \
            patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
        outcome = shop.run(rt)
    rt.kept = kept
    return outcome, rt


LAYER_FRAME = np.full((720, 1280, 3), 40, np.uint8)  # dimmed and flat around redeem.DISMISS_POINT

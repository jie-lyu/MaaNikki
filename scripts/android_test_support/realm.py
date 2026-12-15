"""The scripted 心之突破 realm game (moved verbatim from test_android_realm.py): its rows, dialogs and ``Game``, the
checkout's resource_android/ module check and the temporary folders' cleanup; used by test_android_realm and
test_android_monster."""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime
import itertools
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from android import account, actions, options, pages, realm, redeem, reward_layer, touch_point
from android.actions import Screen

ROOT = Path(__file__).resolve().parents[2]


LAYER = ROOT / "resource_android"


NODES = json.loads((LAYER / "pipeline/android_realm.json").read_text(encoding="utf-8")) if LAYER.is_dir() else {}


NOON = "2026-12-06T06:00:00+00:00"  # 14:00 at UTC+8: far from the game's 04:00 reset (realm.SPEND_MARGIN)


def setUpModule():
    """resource_android/ is required in a checkout; the release source archive does not list it (plan risk 13)."""
    if not LAYER.is_dir():
        if (ROOT / ".git").exists():
            raise AssertionError("resource_android/ is missing from the checkout")
        raise unittest.SkipTest("no resource_android/ (the release source archive)")


KEY = "0123456789abcdef"  # a made-up account key


BACK = [37, 22, 40, 40]


DUCK = [30, 18, 54, 54]


CARD, BLESS_CARD = [601, 224, 120, 34], [248, 519, 134, 31]


HARD, QUICK = [1032, 347, 46, 26], [706, 648, 129, 34]


CANCEL, COMMIT = [446, 483, 72, 41], [697, 483, 188, 37]


CAL_ROWS = [("奇想日历", [92, 23, 112, 34]), ("每日灵感", [282, 96, 119, 34]), ("2倍", [886, 97, 34, 26]),
            ("13:07:38后全部恢复", [601, 191, 204, 27]), ("幻境挑战", CARD), ("朝夕心愿", [190, 366, 92, 29])]


HUB_ROWS = [("幻境挑战", [92, 24, 112, 33]), ("魔物试炼幻境", [122, 278, 126, 24]), ("2倍", [390, 481, 28, 23]),
            ("祝福闪光幻境", BLESS_CARD), ("素材激化幻境", [898, 528, 127, 24])]


PAGE_ROWS = [("今日剩余高倍次数：3/3", [884, 28, 188, 24]), ("心愿原野", [90, 112, 90, 25]),
             ("福鸣之井试炼", [161, 203, 119, 24]), ("愿望梦境仓库试炼", [164, 283, 152, 19]),
             ("收取奖励消耗：40", [805, 603, 196, 27]), ("快速挑战", QUICK), ("挑战", [997, 643, 72, 41])]


BLESS_ROWS = [("祝福闪光幻境", [92, 24, 164, 33]), ("福鸣之井试炼", [684, 139, 200, 38]), ("简单", [724, 347, 45, 26]),
              ("普通", [878, 347, 46, 26]), ("困难", HARD), ("最佳时间记录：02:41.157", [778, 426, 230, 24])] + PAGE_ROWS


OV_CANCEL, OV_CONFIRM = [460, 461, 72, 41], [745, 461, 72, 41]


# The 祝福闪光数量溢出 dialog as the device read it 12-10 00:46 (over the trial dialog's top bar and the page).
OVERFLOW_ROWS = [("祝福闪光幻境", [92, 27, 162, 29]), ("222/350+", [1090, 26, 142, 27]),
                 ("今日剩余高倍次数：3/3", [534, 93, 242, 28]), ("祝福闪光数量溢出", [527, 180, 222, 30]),
                 ("当前祝福闪光数量已超过容量上限。", [437, 280, 392, 32]), ("容量：1043/1000", [540, 325, 199, 29]),
                 ("是否前往消耗?", [549, 356, 167, 29]), ("取消", OV_CANCEL), ("确认", OV_CONFIRM),
                 ("收取奖励消耗：40", [805, 603, 195, 27]), ("挑战", [1000, 647, 70, 36]), ("快速挑战", [707, 648, 127, 34])]


# The 「恭喜获得」 layer after the commit as the device read it 12-10 01:24 (five rewards, the bottom hint).
LAYER_ROWS = [("恭喜获得", [569, 165, 137, 40]), ("额外获得", [172, 289, 68, 29]), ("额外获得", [312, 291, 66, 25]),
              ("6000", [225, 386, 56, 27]), ("点击空白区域继续", [567, 637, 143, 21])]


# The level list's last entry (the option's default), as the device read 祝福闪光幻境 12-10 00:52 (lead 47's survey,
# .build/l47/sv/lv-*): at the list's end (END_LIST) and scrolled up about 430 px (UP_LIST, a group header across
# (85,455)); the heading on the right reads the selected level.
LAST_NAME = [170, 633, 148, 27]


LAST_HEADING = ("“理想之城”试炼", [708, 139, 241, 37])


OLD_HEADING = ("福鸣之井试炼", [684, 139, 200, 38])


END_LIST = [("X", [118, 100, 35, 22]), ("炼", [260, 100, 21, 26]), ("母菇梦境试炼", [161, 101, 119, 24]),
            ("试炼", [260, 175, 40, 26]), ("伊闪闪宝库试炼", [162, 176, 136, 23]), ("X", [121, 179, 20, 17]),
            ("炼", [260, 251, 22, 26]), ("X", [121, 254, 20, 18]), ("巨兽堡垒试炼", [164, 254, 114, 20]),
            ("炼", [260, 327, 21, 26]), ("甜霜梦屿试炼", [161, 329, 119, 23]), ("灵魂大潮试炼", [161, 402, 119, 27]),
            ("炼", [260, 403, 21, 26]), ("丰登庆典试炼", [116, 479, 164, 27]), ("炼", [260, 480, 21, 25]),
            ("西西亚", [90, 543, 72, 29]), ("F", [452, 561, 14, 13]), ("产出：西西亚祝福闪光", [90, 565, 146, 25]),
            ("”试炼", [260, 631, 60, 31]), ("“理想之城”试炼", LAST_NAME), ("X", [121, 638, 20, 18])]


UP_LIST = [("美妆工坊试炼", [116, 141, 165, 28]), ("炼", [260, 144, 21, 25]), ("王行宫遗迹试炼", [260, 220, 132, 23]),
           ("X", [120, 221, 34, 21]), ("菲洛米亚女王行宫遗迹试炼", [161, 221, 229, 19]), ("试炼", [260, 295, 40, 26]),
           ("古铸剑遗址试炼", [161, 296, 137, 23]), ("X", [121, 298, 21, 18]), ("炼", [260, 371, 21, 26]),
           ("巨蛇遗迹试炼", [162, 373, 118, 23]), ("伊赞之土", [93, 437, 87, 25]),
           ("产出：伊赞之土祝福闪光", [93, 462, 155, 18]), ("母菇梦境试炼", [162, 528, 118, 24]),
           ("炼", [260, 528, 21, 25]), ("X", [120, 530, 21, 19]), ("试炼", [260, 604, 40, 26]),
           ("X", [120, 607, 21, 18]), ("伊闪闪宝库试炼", [164, 607, 133, 19])]


LAST_PAGE = [("祝福闪光幻境", [90, 24, 164, 33]), ("223/350+", [1119, 27, 113, 26]),
             ("今日剩余高倍次数：3/3", [884, 28, 189, 24]),
             ("灵光的馈赠将降临世间，祝福那进入试炼幻境，拨动停滞机芯、", [620, 202, 550, 29]),
             ("聆听自由颂歌之人。", [620, 228, 174, 28]), ("普通", [878, 345, 47, 28]), ("简单", [724, 347, 45, 26]),
             ("困难", HARD), ("最佳时间记录：03:10.218", [780, 426, 229, 22]), ("收取奖励消耗：40", [805, 603, 196, 27]),
             ("挑战", [997, 643, 72, 41]), ("快速挑战", QUICK)]


SELECTED_BGR, ROW_BGR, HEADER_BGR = (181, 220, 243), (49, 57, 73), (92, 120, 161)


def shifted(rows, dy):
    return [(text, [box[0], box[1] + dy, box[2], box[3]]) for text, box in rows]


def dialog_rows(count, energy):
    return [("祝福闪光幻境", [90, 24, 164, 33]), ("今日剩余高倍次数：3/3", [536, 97, 238, 24]),
            (f"{energy}/350+", [844, 92, 149, 33]), ("试炼奖励", [581, 163, 116, 35]),
            ("注入活跃能量换取试炼奖励", [482, 225, 304, 28]), ("换取次数", [590, 276, 102, 31]), ("+", [732, 338, 33, 29]),
            (str(count), [632, 342, 13, 20]), (f"消耗{40 * count}活跃能量，领取奖励{count}次", [496, 422, 293, 28]),
            ("2倍", [896, 454, 49, 32]), ("取消", CANCEL), ("注入活跃能量", COMMIT)] + PAGE_ROWS


def row(text, box):
    return SimpleNamespace(text=text, box=list(box))


def result(rows):
    rows = list(rows)
    if not rows:
        return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[], all_results=[])
    return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows, all_results=rows)


MISS = result([])


FOLDERS = []


def tearDownModule():
    for folder in FOLDERS:
        folder.cleanup()


TITLES = {"calendar": realm.CALENDAR, "hub": realm.HUB, "bless": realm.BLESS}


BACK_TO = {"bless": "hub", "hub": "calendar", "calendar": "hud"}


def inside(box, roi):
    return roi[0] <= box[0] and roi[1] <= box[1] and box[0] + box[2] <= roi[0] + roi[2] \
        and box[1] + box[3] <= roi[1] + roi[3]


class Game:
    """A scripted game: HUD -> 奇想日历 -> 幻境挑战 -> 祝福闪光幻境 -> the 「试炼奖励」 dialog. ``energy``: the calendar's,
    ``dialog_energy``: the dialog's, ``count``: the stepper's, ``max_count``: what >| sets, ``extra``: rows added per
    place (or "all"), ``drop``: texts removed per place, ``hits``: node -> places where it hits (QUIT_TITLE, ...),
    ``level``: whether the level heading reads, ``hard``: whether 困难 shows selected on the page, ``selects``: whether
    a 困难 tap selects it, ``screens``: frames shown instead, keyed by the touch count."""

    def __init__(self, *, energy=192, dialog_energy=227, count=1, max_count=None, extra=None, drop=None, hits=None,
                 level=True, hard=True, selects=True, screens=None, stop_on=None, after="after", mode="fuming",
                 scroll="end", picked=True, quick=True, strip_lit=False, endless=False, end_list=None, heading=None):
        self.where, self.energy, self.dialog_energy, self.count = "hud", energy, dialog_energy, count
        self.max_count = dialog_energy // 40 if max_count is None else max_count
        self.extra, self.drop, self.hits = dict(extra or {}), dict(drop or {}), dict(hits or {})
        self.level, self.screens, self.stop_on = level, dict(screens or {}), stop_on
        self.hard, self.selects, self.after = hard, selects, after
        self.touches, self.sends, self.sent, self.rt, self.last_frame = [], [], 0, None, None
        self.on_tap, self.max_box = None, list(realm.MAX_BOX)
        self.now = datetime.fromisoformat(NOON)
        self.folder = tempfile.TemporaryDirectory()
        FOLDERS.append(self.folder)
        self.root = Path(self.folder.name)
        self.identify = Mock(side_effect=lambda rt: account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))
        self.tasker, self.post_stop, self.device = object(), Mock(return_value=True), Mock()
        # The level option: "fuming" (福鸣之井试炼 already selected, BLESS_ROWS) or "last" (LAST_PAGE with the list at
        # ``scroll`` "end" or "up", the last entry ``picked`` or not; ``heading``: the heading's row once picked).
        self.mode, self.scroll, self.picked, self.quick, self.strip_lit = mode, scroll, picked, quick, strip_lit
        self.endless, self.end_list, self.swipes = endless, end_list, []
        self.heading = LAST_HEADING if heading is None else heading

    def list_rows(self):
        if self.scroll == "end":
            return list(END_LIST if self.end_list is None else self.end_list)
        return shifted(UP_LIST, -10 * len(self.swipes) if self.endless else 0)

    def paint(self, where):
        """The frame's pixels the level checks read (the last mode only): the blank strip dark, a group header lit
        across it when scrolled up, the last entry's row light when picked (else dark brown)."""
        frame = np.zeros((720, 1280, 3), np.uint8)
        if self.mode != "last" or where not in ("bless", "dialog", "overflow"):
            return frame
        if self.scroll == "end":
            frame[535:600, 70:500] = HEADER_BGR
            frame[617:679, 100:497] = SELECTED_BGR if self.picked else ROW_BGR
        else:
            top = 430 - (10 * len(self.swipes) if self.endless else 0)
            frame[top:top + 60, 70:500] = HEADER_BGR
        if self.strip_lit:
            frame[300:600, 70:100] = HEADER_BGR
        return frame
    def rows(self, where):
        base = {"calendar": CAL_ROWS + [(f"{self.energy}/350", [602, 97, 102, 25])], "hub": HUB_ROWS,
                "bless": BLESS_ROWS, "dialog": dialog_rows(self.count, self.dialog_energy),
                "overflow": OVERFLOW_ROWS, "layer": LAYER_ROWS}.get(where, [])
        if where == "bless" and not self.level:
            base = [r for r in base if r[1] != [684, 139, 200, 38]]
        if where == "bless" and self.mode == "last":
            base = LAST_PAGE + [self.heading if self.picked else OLD_HEADING] + self.list_rows()
            if not self.quick:
                base = [r for r in base if r[0] != "快速挑战"]
        rows = [r for r in base if r[0] not in self.drop.get(where, ())] + list(self.extra.get(where, ())) \
            + list(self.extra.get("all", ()))
        return rows

    def snapshot(self, where):
        if where == "hud":
            screen = Screen("hud", {"duck": DUCK})
        elif where in TITLES:
            screen = Screen("page", {"back": BACK}, title=TITLES[where])
        else:
            screen = Screen("unknown", reason="画面上像是有确认框，但不是认得的退出确认框")
        frame = self.paint(where)
        return screen, frame, lambda node, override=None: self.recognize(where, node, override)

    def frozen(self, where, **changes):
        """A frame of ``where`` whose rows are fixed now, with ``count``/``dialog_energy`` changed if given (a capture
        is one immutable image: later changes to the game do not reach it)."""
        saved = {key: getattr(self, key) for key in changes}
        for key, value in changes.items():
            setattr(self, key, value)
        rows, hard = self.rows(where), self.hard
        screen, frame, _recognize = self.snapshot(where)
        for key, value in saved.items():
            setattr(self, key, value)
        return screen, frame, lambda node, override=None: self.recognize(where, node, override, rows, hard)

    def recognize(self, where, node, override, fixed=None, hard=None):
        rows_of = (lambda _where: fixed) if fixed is not None else self.rows
        if node == realm.BLESS_HARD_SELECTED:  # a ColorMatch: the lit 困难 tile, on the page only
            lit = self.hard if hard is None else hard
            return result([row("", [1012, 316, 92, 90])]) if where == "bless" and lit else MISS
        if node in self.hits:
            return result([row("x", [500, 200, 100, 40])]) if where in self.hits[node] or "all" in self.hits[node] \
                else MISS
        if node == actions.QUIT_CANCEL:  # the dialog's 取消 sits where the quit dialog's would
            return result([row("取消", CANCEL)]) if where == "dialog" else MISS
        if node in (reward_layer.LAYER_TITLE, reward_layer.LAYER_HINT) and where == "layer":  # the layer's title and hint, in place
            wanted = "恭喜获得" if node == reward_layer.LAYER_TITLE else "点击空白区域继续"
            return result([row(*r) for r in rows_of(where) if r[0] == wanted])
        if node in (actions.QUIT_TITLE, actions.MODAL_CLOSE, actions.REDEEM_TITLE, actions.DUPLICATE_LOGIN,
                    pages.FORBIDDEN, reward_layer.LAYER_TITLE, reward_layer.LAYER_HINT):
            rows = [r for r in rows_of(where) if node == pages.FORBIDDEN and re.search(pages.FORBIDDEN_WORDS, r[0])]
            return result([row(*r) for r in rows])
        if node in (actions.HUD_DUCK, actions.HUD_DUCK_LIT):
            return result([row("", DUCK)]) if where == "hud" else MISS
        if node in (actions.BACK_ARROW, actions.BACK_ARROW_LIT):
            return result([row("", BACK)]) if where in TITLES or where == "dialog" else MISS
        if node == actions.PAGE_TITLE and (override or {}).get("roi"):  # a read of a region (the layer's close point)
            return result([row(*r) for r in rows_of(where) if inside(r[1], override["roi"])])
        if node == actions.PAGE_TITLE:
            title = TITLES.get(where, realm.BLESS if where in ("dialog", "overflow") else None)
            return result([row(title, [92, 24, 164, 33])]) if title else MISS
        if node == actions.EXPOSED_TEXT:
            roi = (override or {}).get("roi")
            return result([row(*r) for r in rows_of(where) if inside(r[1], roi)])
        if node == realm.TRIAL_MAX:  # >| by its pixels: in the dialog, at self.max_box
            return result([row("", self.max_box)]) if where == "dialog" and self.max_box else MISS
        if node in NODES:
            data = NODES[node]
            return result([row(*r) for r in rows_of(where)
                           if inside(r[1], data["roi"]) and re.search(data["expected"], r[0])])
        return MISS

    def screen_now(self, rt):
        if rt.stopped:
            return None, None, None
        if self.screens.get(len(self.touches)):
            shown = self.screens[len(self.touches)].pop(0)
            shown = self.snapshot(shown) if isinstance(shown, str) else shown
        else:
            shown = self.snapshot(self.where)
        self.last_frame = shown[1]
        return shown

    def tap(self, what, where):
        if self.on_tap is not None:
            self.on_tap(what)
        self.touches.append(what)
        self.sent += 1
        if what == "hard" and self.selects:
            self.hard = True
        self.where = where
        if self.stop_on == what:
            self.rt.stopped = True

    def shortcut(self, rt, action, **_kwargs):
        assert action == "calendar" and self.where == "hud", (action, self.where)
        self.tap("calendar", "calendar")
        return True

    def action(self, name, target=None, source_frame=None, **fields):
        assert source_frame is self.last_frame
        if name == "Swipe":  # up the level list
            assert self.where == "bless" and self.mode == "last", self.where
            self.swipes.append((list(fields["begin"]), list(fields["end"]), fields["duration"]))
            if not self.endless:
                self.scroll = "end"
            self.tap("swipe", "bless")
            return True
        assert name == "Click"
        target = list(target)
        if self.mode == "last" and self.where == "bless" and self.scroll == "end" \
                and target == [*touch_point(LAST_NAME), 1, 1]:
            self.picked = True
            self.tap("entry", "bless")
            return True
        self.sends.append(target)
        moves = {("calendar", tuple(CARD)): ("card", "hub"), ("hub", tuple(BLESS_CARD)): ("bless", "bless"),
                 ("bless", tuple(HARD)): ("hard", "bless"), ("bless", tuple(QUICK)): ("quick", "dialog"),
                 ("dialog", tuple(touch_point(CANCEL))): ("cancel", "bless"),
                 ("dialog", tuple(realm.MAX_POINT)): ("max", "dialog"),
                 ("dialog", tuple(touch_point(COMMIT))): ("commit", self.after),
                 ("overflow", tuple(touch_point(OV_CANCEL))): ("ov-cancel", "dialog"),
                 ("layer", tuple(redeem.DISMISS_POINT)): ("close", "bless")}
        if target == BACK and self.where in BACK_TO:
            what, where = "back", BACK_TO[self.where]
        elif (self.where, tuple(target)) in moves:
            what, where = moves[(self.where, tuple(target))]
        else:
            raise AssertionError(f"unexpected tap {target} on {self.where}")
        if what == "max":
            self.count = self.max_count
        self.tap(what, where)
        return True


def runtime(game, spend=False):
    def node_data(node):
        if node == options.REALM_SPEND:
            return {"enabled": spend}
        if node == options.REALM_LEVEL_FUMING:  # the level option follows the scripted game's mode
            return {"enabled": game.mode == "fuming"}
        return {}
    rt = SimpleNamespace(stopped=False, logs=[], _frame_still_valid=Mock(return_value=True),
                         pause=Mock(return_value=True), diagnostic=Mock(return_value={"image_status": "saved"}),
                         TOUCH_KEY_ATTEMPTS=3, action=game.action,
                         context=SimpleNamespace(get_node_data=node_data, tasker=game.tasker))
    rt.log = lambda text, **kwargs: rt.logs.append(text)
    game.rt = rt
    return rt


def play(game, spend=False):
    rt = runtime(game, spend)
    with ExitStack() as stack:
        for patcher in (patch.object(pages, "screen_now", side_effect=game.screen_now),
                        patch.object(pages, "tap_shortcut", side_effect=game.shortcut),
                        patch("android.device.android_user_stop", lambda **_kwargs: False),
                        patch("android.device.post_stop_unless_lift_queued", game.post_stop),
                        patch.object(realm, "halt_inputs", game.device.halt),
                        patch("time.monotonic", side_effect=itertools.count(0, .25).__next__),
                        patch.object(account, "identify", game.identify),
                        patch.object(realm, "data_root", return_value=game.root),
                        patch.object(realm, "sent_inputs", side_effect=lambda: game.sent),
                        patch.object(realm, "now", side_effect=lambda: game.now),
                        patch("android.claim_records.now_text", return_value=game.now.isoformat())):
            stack.enter_context(patcher)
        outcome = realm.run(rt)
    return outcome, rt


def record_file(game):
    from android.account import record_path
    return record_path(game.root, KEY, realm.PENDING_NAME)

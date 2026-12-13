"""The scripted big-map teleport game (moved verbatim from test_android_teleport.py): box constants, the fake worlds,
the scripted runtime and its HUD reader, used by the test_android_teleport_*.py files and test_android_far_bar."""
from __future__ import annotations

import contextlib
import itertools
import math
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from android import actions, move, pages, teleport
from android.actions import Screen
from android.teleport import Pose, Stop

ROOT = Path(__file__).resolve().parents[2]


MAIN = {"name": "星梦群屿·主岛", "province": "星海", "region": "星海", "x": 1433.676, "y": 997.388}


HUB = {"name": "无界枢纽", "province": "星海", "region": "星海", "x": 834.327, "y": 1019.073}


def hit(box, text=""):
    return SimpleNamespace(hit=True, box=box, best_result=SimpleNamespace(text=text, box=box))


def rows(*items):
    found = [SimpleNamespace(text=text, box=box) for text, box in items]
    return SimpleNamespace(hit=True, box=found[0].box, best_result=found[0], filtered_results=found)


MISS = SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[])


def Row(text, box, score=0.99):
    return SimpleNamespace(text=text, box=box, score=score)


BACK = [37, 22, 40, 40]


TITLE_BOX = [1070, 84, 50, 27]


DROPDOWN_BOX = [1199, 90, 25, 22]


COLLAPSE_BOX = [1205, 105, 27, 21]


STARSEA_BOX = [888, 100, 57, 32]


ZOOM_BOX = [356, 659, 18, 18]


ZOOM_OUT_BOX = [19, 651, 33, 33]


ZOOM_RIGHT = {"max": 333, "below": 248, "min": 160}  # the zoom bar's orange segment's right end per level


CLOSE_BOX = [1067, 466, 51, 51]


TELEPORT_BOX = [1000, 637, 70, 40]


DETAIL_BOX = [766, 639, 74, 39]


BUTTON_BOXES = {"详情": DETAIL_BOX, "传送": TELEPORT_BOX, "立即前往": [1000, 637, 140, 40], "OK": [500, 640, 40, 30],
                "追踪": [1000, 637, 70, 40]}


NOT_RUNG = ("今日尚未进行召唤摇铃", "快前往流转之枢吧")


HUD = Screen("hud", {"duck": [30, 18, 54, 54]})


PROMPT_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="prompt")  # the stub classifier reads a prompt on it


TRACKER_PROMPT_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="tracker prompt")


MISREAD_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="misread")


TEXT_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="text")  # text beyond the HUD, of the text class


TRANSITION_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="transition")  # the HUD not fully exposed


LOADING = Screen("unknown", reason="认不出当前画面")


class Frame(SimpleNamespace):
    pass


class FakeWorld:
    sea = None  # (x0, x1): views centred between them are open sea, untextured and never recognised (risk 527)

    def __init__(self, blank=True):
        self.blank = blank

    def at_sea(self, x):
        return self.sea is not None and self.sea[0] <= x <= self.sea[1]

    def view_texture(self, pose):
        return 0.0 if self.at_sea(pose.x) else 0.5

    def locate(self, frame, scale=teleport.MAX_ZOOM_SCALE, roi=None):
        if self.at_sea(frame.view[0]):
            return Pose(frame.view[0] + 11, frame.view[1], .457, .331, scale)
        return Pose(frame.view[0], frame.view[1], .98, .7, scale)

    def residual(self, frame, pose):
        return np.zeros((720, 1280), np.float32) if self.blank else np.full((720, 1280), 255, np.float32)

    def locate_near(self, frame, near, radius):
        """The true view when it lies within ``radius`` world px of ``near`` (scoring near_score), else a poor match."""
        x, y = frame.view
        if math.hypot(x - near.x, y - near.y) <= radius:
            return Pose(x, y, getattr(self, "near_score", .98), -1.0, near.scale)
        if self.at_sea(x):
            return Pose(x, y, .3, -1.0, near.scale)
        return Pose(near.x, near.y, .05, -1.0, near.scale)


def stub_classify(screen, recognize, frame=None):
    if screen.kind == "unknown" and screen.reason in move.NOTICE_SCREENS \
            and str(getattr(frame, "where", "")).startswith("notice"):
        return move.Verdict(move.NOTICE, move.NOTICE_REASON)
    if screen.reason == "prompt":
        return move.Verdict("other", "大世界以外的文字（可能是提示、横幅、任务或交互按钮）")
    if screen.reason == "misread":  # a permanent-HUD block read otherwise (one OCR flicker)
        return move.Verdict("misread", "大世界常驻界面的文字没有按原样读出", ("登上鸣鸣列车",), ())
    if screen.reason == "text":  # classify's text-class "other" (Verdict.text set)
        return move.Verdict("other", "大世界以外的文字（可能是提示、横幅、任务或交互按钮）", ("登上鸣鸣列车",), (),
                            text=(("直亮", [353, 187, 25, 18]),))
    if screen.reason == "transition":  # the HUD not fully exposed (the 2026-12-07 rule)
        return move.Verdict(move.TRANSITION, move.HUD_HIDDEN + "（duck）", ("登上鸣鸣列车",), ())
    if screen.reason == "short":  # a tracker the walker refuses (an instruction word, too short), the HUD clean
        return move.Verdict("hud", "", ("交谈",), (), True)
    if screen.reason == "banner":  # the arrival's place-name banner: world text, logged (the 2026-12-07 rule)
        return move.Verdict("hud", "", ("登上鸣鸣列车",), (), True, world=((MAIN["name"], [556, 141, 168, 28]),))
    if screen.reason == "tracker prompt":  # a tracker reading 点击继续 (the walker refuses it)
        return move.Verdict("hud", "", ("点击继续",), (), False)
    return move.Verdict("hud", "", ("登上鸣鸣列车",), (), True)


class Game:
    """The map screens of one teleport, reacting to the taps and swipes the real flow sends."""

    def __init__(self, *, where="hud", region="星海", zoom="below", view=(1230.5, 987.4), collapses_needed=1,
                 panel_title=None, buttons=("详情", "传送"), card=NOT_RUNG, title="地图",
                 after_teleport=("loading", "loading", "hud"), menu_has_chevron=True, pillar_shift=(0, 0),
                 region_text=None, back_word=False, narrow_box=None, drag_gain=teleport.DRAG_GAIN):
        self.where, self.region, self.zoom, self.view = where, region, zoom, view
        self.views = []  # every view a drag left (risk 527)
        self.drag_gain = drag_gain
        self.collapses_needed, self.collapses = collapses_needed, 0
        self.panel_title, self.buttons, self.card, self.title = panel_title, buttons, card, title
        self.after_teleport, self.menu_has_chevron = list(after_teleport), menu_has_chevron
        self.pillar_shift, self.region_text, self.back_word = pillar_shift, region_text, back_word
        self.narrow_box = narrow_box or TELEPORT_BOX
        self.taps, self.queue, self.calls = [], [], []
        self.shown_title, self.expire, self.after_back = None, 0, []

    @property
    def collapsed(self):
        return self.collapses >= self.collapses_needed

    def pillar_box(self, checkpoint):
        pose = Pose(self.view[0], self.view[1], .98, .7)
        x, y = teleport.pillar_expected(pose, checkpoint["x"], checkpoint["y"])
        x, y = x + self.pillar_shift[0], y + self.pillar_shift[1]
        return [round(x) - 14, round(y) - 20, 29, 40]

    def recognize_for(self, where):
        def recognize(node, override=None):
            if node == actions.BACK_ARROW:
                return hit(BACK) if where in ("map", "menu", "panel") else MISS
            if node == teleport.MAP_WORDS and where == "map" and self.back_word:
                return rows(("立即前往", [60, 70, 90, 30]))  # inside the back arrow's margin
            if where in ("map", "panel"):
                if node == teleport.CARD_DROPDOWN:
                    return hit(DROPDOWN_BOX)
                if node == teleport.REGION_NAME:
                    return hit(TITLE_BOX, self.region_text or self.region)
                if node == teleport.CARD_TEXT and self.region == "星海":
                    return rows(*[(t, [1024, 136 + 28 * i, 177, 22]) for i, t in enumerate(self.card)])
            if where == "map":
                if node == teleport.ZOOM_IN:
                    return hit(ZOOM_BOX)
                if node == teleport.ZOOM_OUT:
                    return hit(ZOOM_OUT_BOX)
                if node == teleport.MAP_WORDS and getattr(self, "minus_word", False):
                    return rows(("追踪", [60, 650, 50, 30]))  # beside the "−"
                if node == teleport.PILLAR:
                    for checkpoint in (MAIN, HUB):
                        box = self.pillar_box(checkpoint)
                        x, y, w, h = override["roi"]
                        if x <= box[0] + 14 <= x + w and y <= box[1] + 20 <= y + h:
                            return hit(box)
                    return MISS
            if where == "menu":
                if node == teleport.REGION_MENU:
                    return hit([824, 18, 92, 29], "地图切换")
                if node == teleport.MENU_STARSEA and self.collapsed:
                    return hit(STARSEA_BOX, "星海")
                if node == teleport.MENU_COLLAPSE and not self.collapsed and self.menu_has_chevron:
                    return hit([COLLAPSE_BOX[0], COLLAPSE_BOX[1] + 90 * self.collapses, 27, 21])
            if where == "panel":
                if node == teleport.PANEL_CLOSE:
                    return hit(CLOSE_BOX)
                if node == teleport.PANEL_TITLE:
                    return rows((self.shown_title, [177, 481, 177, 28]))
                if node == teleport.PANEL_BUTTONS:
                    return rows(*[(b, BUTTON_BOXES[b]) for b in self.buttons])
                if node == teleport.TELEPORT and "传送" in self.buttons:
                    return hit(self.narrow_box, "传送")
                if node == teleport.MAP_WORDS and "立即前往" in self.buttons:
                    return rows(("立即前往", BUTTON_BOXES["立即前往"]))
            if where == "loading text" and node == move.SCREEN_TEXT:
                return rows(("星海的风景图", [400, 650, 300, 30]))
            if where == "loading prompt" and node == move.SCREEN_TEXT:
                return rows(("点击继续", [560, 650, 160, 30]))
            return MISS
        return recognize

    def screen_now(self, rt):
        where = self.queue.pop(0) if self.queue else self.where
        if where == "panel lingering":
            where, self.shown_title = "panel", MAIN["name"]
        if where == "wrong panel":
            where, self.shown_title = "panel", "星梦群屿·海滩"
        frame = Frame(view=self.view, zoom=None if where == "panel" else self.zoom, where=where)
        if where == "banner":  # 3.0's arrival banner (the destination's name, top centre) over the HUD
            banner = Row(MAIN["name"], [556, 141, 168, 28])
            result = SimpleNamespace(hit=True, box=banner.box, best_result=banner, filtered_results=[banner],
                                     all_results=[banner])
            # (world text under the 2026-12-07 rule: stub_classify gives the HUD with it in Verdict.world)
            return Screen("hud", {"duck": [30, 18, 54, 54]}, reason="banner"), frame, \
                lambda node, override=None: result if node == move.SCREEN_TEXT else MISS
        if where in ("notice dim", "notice glow"):  # 3.0's 星忆晶树 toast over the arrival (12-10 03:23, 02:45)
            dim = where == "notice dim"
            toast = Row("星忆晶树暂无可凝结的星光结晶", [444, 111, 356, 30])
            words = SimpleNamespace(hit=True, box=toast.box, best_result=toast, filtered_results=[toast],
                                    all_results=[toast, Row("交互", [800, 330, 50, 25])])

            def noticed(node, override=None):
                if node == move.SCREEN_TEXT:
                    return words
                return hit([30, 18, 54, 54]) if dim and node == actions.HUD_DUCK else MISS
            return Screen("unknown", reason=move.NOTICE_SCREENS[0 if dim else 1]), frame, noticed
        if where == "short":
            return Screen("hud", {"duck": [30, 18, 54, 54]}, reason="short"), frame, lambda node, override=None: MISS
        if where in ("hud", "prompt", "tracker prompt", "misread", "text", "transition"):
            return {"hud": HUD, "prompt": PROMPT_HUD, "tracker prompt": TRACKER_PROMPT_HUD,
                    "misread": MISREAD_HUD, "text": TEXT_HUD, "transition": TRANSITION_HUD}[where], frame, \
                lambda node, override=None: MISS
        if where in ("loading", "loading text", "loading prompt"):
            return LOADING, frame, self.recognize_for(where)
        if where.startswith("fade"):  # 3.0's cross-fade after 传送 (12-06 17:36): page title gone, panel fading
            title = "星梦群屿·海滩" if "wrong" in where else MAIN["name"]

            def fading(node, override=None):
                if node == actions.BACK_ARROW:
                    return hit(BACK)
                if node == teleport.PANEL_CLOSE and where != "fade no close":
                    return hit(CLOSE_BOX)
                if node == teleport.PANEL_TITLE:
                    return rows((title, [177, 481, 177, 28]))
                if node == teleport.PANEL_BUTTONS:
                    return rows(("传送", BUTTON_BOXES["传送"]), ("冈", [330, 655, 22, 22]), ("详情", BUTTON_BOXES["详情"]))
                if node == teleport.MAP_WORDS and where.endswith("word"):
                    return rows(("立即前往", BUTTON_BOXES["立即前往"]))
                return MISS
            if "titled" in where:  # 12-10: the page title 地图 still read over the fading panel
                return Screen("page", {"back": BACK}, title=teleport.MAP_TITLE), frame, fading
            return Screen("unknown", reason=""), frame, fading
        if where == "dark":  # 3.0's fade into the world (12-11 16:48): almost black, one stray character read
            return Screen("unknown", reason=""), frame, \
                lambda node, override=None: rows(("金", [0, 0, 1280, 720])) if node == move.SCREEN_TEXT else \
                hit([30, 18, 54, 54]) if node == actions.HUD_DUCK else MISS  # something faint recognised: "other"
        if where == "other":
            return Screen("unknown", reason="画面上有弹窗"), frame, \
                lambda node, override=None: hit([900, 100, 40, 40]) if node == actions.MODAL_CLOSE else MISS
        return Screen("page", {"back": BACK}, title=self.title), frame, self.recognize_for(where)

    def action(self, name, target=None, begin=None, end=None, duration=None, source_frame=None, _movement=False,
               _not_after=None, end_hold=None):
        self.calls.append({"name": name, "movement": _movement, "source": source_frame, "not_after": _not_after,
                           "end_hold": end_hold})
        if self.expire:
            self.expire -= 1
            from android.gesture import DecisionExpired
            raise DecisionExpired("aged out inside dispatch")
        if name == "Swipe":
            self.taps.append(("swipe", tuple(begin), tuple(end)))
            s = teleport.MAX_ZOOM_SCALE * self.drag_gain  # 3.0's map slides on after the lift
            self.view = (self.view[0] - (end[0] - begin[0]) * s, self.view[1] - (end[1] - begin[1]) * s)
            self.views.append(self.view)
            return True
        target = list(target)
        if self.where == "hud" and target == [159, 104]:
            self.taps.append("minimap")
            self.where = "map"
        elif target == TITLE_BOX:
            self.taps.append("card title")
            self.where = "menu"
        elif self.where == "menu" and target[0] == COLLAPSE_BOX[0]:
            self.taps.append("collapse")
            self.collapses += 1
        elif target == STARSEA_BOX:
            self.taps.append("starsea")
            self.where, self.region = "map", "星海"
        elif target == ZOOM_BOX:
            self.taps.append("zoom")
            self.zoom = "max" if self.zoom in ("max", "below") else "below"
        elif target == ZOOM_OUT_BOX:
            self.taps.append("zoom out")
            if not getattr(self, "minus_ignored", False):
                self.zoom = {"max": "below"}.get(self.zoom, "min")
        elif target == CLOSE_BOX:
            self.taps.append("close")
            self.where = "map"
        elif target == TELEPORT_BOX:
            self.taps.append("teleport")
            self.queue = list(self.after_teleport)
            self.where = self.queue[-1] if self.queue else "map"
        elif target == BACK:
            self.taps.append("back")
            self.where = "hud"
            self.queue = list(self.after_back)
        elif self.where == "map" and target in (self.pillar_box(MAIN), self.pillar_box(HUB)):
            main = target == self.pillar_box(MAIN)
            self.taps.append("pillar " + ("main" if main else "hub"))
            self.where = "panel"
            self.shown_title = self.panel_title or (MAIN if main else HUB)["name"]
        else:
            raise AssertionError(f"unexpected tap {target} on {self.where}")
        return True


class HudIo:
    """move.RuntimeIo stand-in: each observation a HUD frame of ``kinds`` (then clean HUD frames), stamped with the
    (patched) clock; ``regions``: the tracker each shows."""

    def __init__(self, kinds=(), regions=None, prompts=None, name_only=None, fragments=None, distances=None,
                 confirms=None):
        self.kinds, self.regions, self.prompts = list(kinds), list(regions or []), list(prompts or [])
        self.confirms = list(confirms or [])  # confirm_capture per call: (valid, touch_clear, frame present)
        self.distances = list(distances or [])  # Verdict.quest_distance per frame (default None)
        self.ledger = SimpleNamespace()  # move.bar_ledger's run history, applied as RuntimeIo.observe does
        self.fragments = list(fragments or [])
        self.name_only = list(name_only or [])  # per frame; default: a name-only tracker shows its evidence
        self.frames = []

    def observe(self):
        import time
        kind = self.kinds.pop(0) if self.kinds else "hud"
        region = self.regions.pop(0) if self.regions else ("登上鸣鸣列车", "#")
        prompts = self.prompts.pop(0) if self.prompts else ()
        fragments = self.fragments.pop(0) if self.fragments else ()
        distance = self.distances.pop(0) if self.distances else None
        evidence = self.name_only.pop(0) if self.name_only else region == ("登上鸣鸣列车",)
        frame = Frame(view=None, zoom=None, where="hud", index=len(self.frames))
        self.frames.append(frame)
        return move.bar_ledger(self.ledger, move.Observation(
            frame, kind, time.monotonic(), "提示" if kind != "hud" else "", regions=region,
            blocks=(("labels", 600, 1270, 75, False),), name_only=kind in move.MOVE_KINDS and evidence,
            prompts=prompts, fragments=fragments, quest_distance=distance))

    def confirm_capture(self):
        import time
        entry = self.confirms.pop(0) if self.confirms else (True, True, True)
        valid, touch_clear, present = entry[:3]  # a fourth item: the HUD elements hidden on it (walk_hud.missing)
        at = time.monotonic()
        frame = Frame(view=None, zoom=None, where="hud", index=len(self.frames), confirming=True,
                      hidden=tuple(entry[3]) if len(entry) > 3 else ()) if present else None
        if frame is not None:
            self.frames.append(frame)
        return at, time.monotonic(), frame, valid, touch_clear


READER = SimpleNamespace(present=lambda frame: True)


def scripted_rt(game):
    rt = SimpleNamespace(stopped=False, logs=[], _frame_still_valid=Mock(return_value=True),
                         pause=Mock(return_value=True),
                         diagnostic=Mock(return_value={"image_status": "saved"}), TOUCH_KEY_ATTEMPTS=3, action=game.action,
                         _recognizer_on=lambda frame: (lambda node, override=None: MISS))
    rt.log = lambda text, detail=False: rt.logs.append(text)
    rt.android_bar_glyph = object()  # the start burst's glyph reference: inert on frames without pixels
    return rt


def patched(game, step=.25):
    stack = contextlib.ExitStack()
    stack.enter_context(patch.object(pages, "screen_now", side_effect=game.screen_now))
    stack.enter_context(patch.object(teleport, "zoom_state",
                                     side_effect=lambda frame: "below" if frame.zoom == "min" else frame.zoom))
    stack.enter_context(patch.object(teleport, "zoom_right",
                                     side_effect=lambda frame: ZOOM_RIGHT.get(frame.zoom)))
    stack.enter_context(patch("android.move.classify", side_effect=stub_classify))
    stack.enter_context(patch("android.paths.RESOURCE_ROOT", ROOT))
    stack.enter_context(patch("time.monotonic", side_effect=itertools.count(0, step).__next__))
    # The fake frames carry no FrameClock: each is taken as dispatched when the capture returns (on the fake clock).
    stack.enter_context(patch("android.device.frame_dispatched", side_effect=lambda frame: time.monotonic()))
    return stack


def teleporter(rt, world_=None, io=None, reader=READER):
    return teleport.Teleport(rt, world_ or FakeWorld(), io=io or HudIo(), reader=reader)


def transport(game, checkpoint=MAIN, world_=None, io=None, reader=READER, step=.25):
    rt = scripted_rt(game)
    with patched(game, step):
        tp = teleporter(rt, world_, io, reader)
        try:
            return tp.transport(checkpoint), rt, None
        except (Stop, pages.FrameMismatch, pages.GuardRefusal) as error:
            return None, rt, error

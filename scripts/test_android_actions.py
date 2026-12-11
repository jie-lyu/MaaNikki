"""Android action table (agent/android/actions.py), the page helpers (agent/android/pages.py) and their AndroidRuntime
hook: python scripts/test_android_actions.py

Screen classification, the quit guard, the HUD shortcut search and the taps AndroidRuntime.key sends, with a scripted
recogniser. Ported from the old stack's scripts/test_android_actions.py (step P2); its checks of the pipeline nodes
and templates in resource_android/ with MaaFramework itself come back with resource_android/ (step P3).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import actions, device, pages  # noqa: E402
from android.target import TouchSnapshot, UnsupportedInput  # noqa: E402
from test_android_backend import LATER, FreshAndroidState, advancing_snapshots, android_run  # noqa: E402


def hit(box, text=""):
    return SimpleNamespace(hit=True, box=box, best_result=SimpleNamespace(text=text))


MISS = SimpleNamespace(hit=False, box=None, best_result=None)
BANNER_TEXT = "检测到您在该引导停留过长时间，是否跳过该引导？"  # game 3.0's skip-tutorial banner (upstream tutorial.py)
FORBIDDEN = "MaaNikki_Android_Forbidden"
# read_screen's first vetoes (the 重复登录提醒 header, the quit dialog, its 取消, a modal's close mark), which a shortcut's
# confirming frame keeps, and what else read_screen asks for on a HUD frame (the duck, the back arrow, the duck's
# brightness), which it drops.
VETOES = {actions.DUPLICATE_LOGIN, actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE}
DROPPED = {actions.HUD_DUCK, actions.BACK_ARROW, actions.HUD_DUCK_LIT, actions.REDEEM_TITLE}
READ_SCREEN_HUD = VETOES | {actions.HUD_DUCK, actions.BACK_ARROW, actions.HUD_DUCK_LIT}

# The label row of the observed HUD: label -> (centre x, width), text top at y=64.
LABELS = {"商城": (657, 36), "共鸣": (727, 36), "奇迹之旅": (798, 70), "活动大厅": (868, 70), "奇想日历": (939, 70),
          "无限之心": (1010, 70), "任务": (1081, 36), "设计图": (1152, 54), "换装": (1222, 36)}


def tap_region(action, labels=None):
    """Where Scripted shows ``action``'s tap region (the duck's in its 54x54 box at (30,18), a shortcut's in its 50x50
    icon whose top is 51 px above the label text at y=64), or None without that label."""
    labels = LABELS if labels is None else labels
    if action == "menu":
        x, y = 30, 18
        dx, dy = actions.DUCK.tap_at
    elif action == "camera":  # its icon at its fixed place
        x, y = actions.CAMERA_BOX[:2]
        dx, dy = actions.CAMERA.tap_at
    else:
        label = actions.HUD_SHORTCUTS[action]
        if label not in labels:
            return None
        x, y = round(labels[label][0]) - 25, 64 - 51
        dx, dy = actions.SHORTCUT_ICONS[action].tap_at
    return [x + dx, y + dy, *actions.TAP_SIZE]


def tap_point(action, labels=None):
    x, y, w, h = tap_region(action, labels)
    return [x + w // 2, y + h // 2]


class Scripted:
    """A recogniser over a described screen: fixed nodes hit or miss; the label OCR reads every label that lies
    wholly inside its region (as one merged box, like the real OCR). ``ocr=False`` models an OCR engine that cannot
    run: every OCR node reports an ordinary miss (what MaaFramework 5.16.1 does without its model). ``banner``:
    ``(text, box)`` of a banner over the top of the screen (game 3.0's skip-tutorial prompt), read by the label OCR
    in any region that overlaps its box. The HUD's controls are exposed (their icons in place above their labels,
    the duck in its corner, the camera at its place, lit, no other text) unless ``covered`` names icon nodes that do not match there,
    ``dim_icons`` dims the shortcut icons, ``texts`` adds ``(text, box)`` blocks that the exposure OCR reads in any
    region that overlaps them, or ``veiled`` takes the tint of every tap region (a translucent layer over them). A tap
    region (TAPS, covered like an icon) sits at its place in its icon."""

    OCR_NODES = {actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.REDEEM_TITLE, actions.HUD_LABEL, actions.PAGE_TITLE,
                 FORBIDDEN, actions.EXPOSED_TEXT, actions.DUPLICATE_LOGIN}
    ICONS = {icon.node: actions.HUD_SHORTCUTS[action] for action, icon in actions.SHORTCUT_ICONS.items()}
    TAPS = {icon.tap: action for action, icon in actions.SHORTCUT_ICONS.items()} | {actions.DUCK.tap: "menu",
                                                                                  actions.CAMERA.tap: "camera"}

    def __init__(self, *, quit=False, cancel=False, modal=False, redeem=True, duck=False, arrow=False, lit=None,
                 title="设置", labels=LABELS, ocr=True, errors=(), forbidden=None, glyphs=None, banner=None,
                 covered=(), dim_icons=False, texts=(), veiled=False, duplicate=False):
        # A dialog dims what is behind it; without one the HUD and page icons are at full brightness.
        lit = not (quit or modal) if lit is None else lit
        # ``duplicate``: the 「重复登录提醒」 over the screen (its title box as read on the device frame of session 3f),
        # with its ✕ where the modal close mark matched there (the 兑换奖励 modal's place).
        self.fixed = {actions.DUPLICATE_LOGIN: duplicate and hit([555, 179, 168, 32], "重复登录提醒"),
                      actions.QUIT_TITLE: quit and hit([560, 180, 160, 40], "退出游戏"),
                      actions.QUIT_CANCEL: cancel and hit([459, 461, 72, 40], "取消"),
                      actions.MODAL_CLOSE: (modal or quit or duplicate) and hit([929, 177, 36, 36]),
                      actions.REDEEM_TITLE: modal and redeem and hit([580, 176, 118, 38], "兑换奖励"),
                      actions.HUD_DUCK: duck and hit([30, 18, 54, 54]),
                      actions.HUD_DUCK_LIT: duck and lit and hit([30, 18, 54, 54]),
                      actions.BACK_ARROW: arrow and hit([37, 22, 40, 40]),
                      actions.BACK_ARROW_LIT: arrow and lit and hit([37, 22, 40, 40]),
                      actions.PAGE_TITLE: arrow and title and hit([96, 26, 30 * len(title), 30], title)}
        # The forbidden words read on the full frame: by default the HUD's own 共鸣 label, as on the device.
        if forbidden is None:
            forbidden = [("共鸣", [709, 64, 36, 22])] if duck and "共鸣" in labels else []
        rows = [SimpleNamespace(text=text, box=box) for text, box in forbidden]
        self.fixed[FORBIDDEN] = rows and SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0],
                                                         filtered_results=rows)
        # What OCR reads in a window (a re-read of part of a line): each text where its glyphs are, cut to the
        # window when the window cuts it (as OCR may still read a cut word). By default the full-frame lines.
        self.glyphs = forbidden if glyphs is None else glyphs
        self.labels, self.ocr, self.errors, self.calls = labels, ocr, set(errors), []
        self.banner = banner
        self.covered, self.dim_icons, self.texts, self.veiled = set(covered), dim_icons, list(texts), veiled

    def exposure(self, node, override):
        """The exposed-control nodes (actions.shortcut_exposed, actions.duck_exposed) on the described HUD."""
        if not self.fixed[actions.HUD_DUCK] or node in self.covered:
            return MISS
        if node == actions.DUCK_EXPOSED:
            return hit([30, 18, 54, 54])
        if node == actions.CAMERA.node:
            return hit(list(actions.CAMERA_BOX))
        x, y, w, h = override["roi"]
        if node == actions.ICON_LIT:
            return MISS if self.dim_icons else hit([x, y, w, h])
        if node == actions.TAP_TINT:
            return MISS if self.veiled else hit([x, y, w, h])
        if node in self.TAPS:  # the tap region at its place in the icon matched there
            region = tap_region(self.TAPS[node], self.labels)
            inside = region and x <= region[0] and region[0] + region[2] <= x + w and y <= region[1] \
                and region[1] + region[3] <= y + h
            return hit(region) if inside else MISS
        if node == actions.EXPOSED_TEXT:  # every label wholly inside, each its own block, and the added blocks
            rows = [SimpleNamespace(text=label, box=[round(cx - width / 2), 64, width, 22])
                    for label, (cx, width) in sorted(self.labels.items(), key=lambda item: item[1][0])
                    if x <= cx - width / 2 and cx + width / 2 <= x + w and y <= 64 and 64 + 22 <= y + h]
            for text, (bx, by, bw, bh) in self.texts:
                left, right, top, bottom = max(x, bx), min(x + w, bx + bw), max(y, by), min(y + h, by + bh)
                if right > left and bottom > top:
                    rows.append(SimpleNamespace(text=text, box=[left, top, right - left, bottom - top]))
            return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows) \
                if rows else MISS
        label = self.ICONS[node]  # a shortcut's icon: 50x50, its top 51 px above the label's text
        if label not in self.labels:
            return MISS
        icon = [round(self.labels[label][0]) - 25, 64 - 51, 50, 50]
        inside = x <= icon[0] and icon[0] + 50 <= x + w and y <= icon[1] and icon[1] + 50 <= y + h
        return hit(icon) if inside else MISS

    def window(self, roi):
        x, y, w, h = roi
        rows = []
        for text, (gx, gy, gw, gh) in self.glyphs:
            left, right = max(x, gx), min(x + w, gx + gw)
            if right > left and gy < y + h and y < gy + gh:
                rows.append(SimpleNamespace(text=text, box=[left, gy, right - left, gh]))
        return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows) if rows else MISS

    def __call__(self, node, override=None):
        self.calls.append((node, override))
        if node in self.errors:
            return None
        if node in self.OCR_NODES and not self.ocr:
            return MISS
        if node == FORBIDDEN and override and "roi" in override:
            return self.window(override["roi"])
        if node == FORBIDDEN:  # the full-frame lines that match its expected (a task's words may widen it)
            import re
            rows = [row for row in (self.fixed[FORBIDDEN] and self.fixed[FORBIDDEN].filtered_results or [])
                    if re.search((override or {}).get("expected", pages.FORBIDDEN_WORDS), row.text)]
            return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows) \
                if rows else MISS
        if node == actions.HUD_DUCK_LIT and override:  # the duck's brightness on its box, or its tap region's tint
            if "count" in override and self.veiled:
                return MISS
            return hit(override["roi"]) if self.fixed[node] and node not in self.covered else MISS
        if node in self.ICONS or node in self.TAPS or node in (actions.DUCK_EXPOSED, actions.ICON_LIT,
                                                               actions.CAMERA.node, actions.EXPOSED_TEXT,
                                                               actions.TAP_TINT):
            return self.exposure(node, override)
        if node != actions.HUD_LABEL:
            return self.fixed[node] or MISS
        if not self.fixed[actions.HUD_DUCK]:
            return MISS  # the label row only shows with the HUD
        x, y, w, h = (override or {}).get("roi", actions.LABEL_ROW)
        expected = override["expected"]
        if self.banner:
            text, (bx, by, bw, bh) = self.banner
            if bx < x + w and x < bx + bw and by < y + h and y < by + bh \
                    and any(part in text for part in expected.split("|")):
                return hit([bx, by, bw, bh], text)
        inside = sorted((cx, label, width) for label, (cx, width) in self.labels.items()
                        if x <= cx - width / 2 and cx + width / 2 <= x + w)
        text = "".join(label for _cx, label, _w in inside)
        if not inside or not any(part in text for part in expected.split("|")):
            return MISS
        left = inside[0][0] - inside[0][2] / 2
        right = inside[-1][0] + inside[-1][2] / 2
        return hit([round(left), 64, round(right - left), 22], text)


class ScreenTests(unittest.TestCase):
    def test_screens(self):
        cases = {"quit_dialog": Scripted(quit=True, cancel=True, duck=True),  # the HUD shows behind the dialog
                 "modal": Scripted(modal=True, arrow=True),
                 "hud": Scripted(duck=True),
                 "page": Scripted(arrow=True)}
        for kind, recognize in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(actions.read_screen(recognize).kind, kind)

    def test_anything_uncertain_is_unknown(self):
        cases = {"quit title alone": Scripted(quit=True, duck=True),
                 "a 取消 alone": Scripted(cancel=True, arrow=True),
                 "quit check failed": Scripted(duck=True, errors={actions.QUIT_TITLE}),
                 "cancel check failed": Scripted(duck=True, errors={actions.QUIT_CANCEL}),
                 "modal check failed": Scripted(duck=True, errors={actions.MODAL_CLOSE}),
                 "duck check failed": Scripted(duck=True, errors={actions.HUD_DUCK}),
                 "arrow check failed": Scripted(duck=True, errors={actions.BACK_ARROW}),
                 "duck and arrow": Scripted(duck=True, arrow=True),
                 "HUD without readable labels": Scripted(duck=True, labels={}),
                 "page without a readable title": Scripted(arrow=True, title=""),
                 "page title not text": Scripted(arrow=True, title="L6"),
                 "a modal that is not identified": Scripted(modal=True, redeem=False, arrow=True),
                 "a dimmed HUD (an unrecognised dialog)": Scripted(duck=True, lit=False),
                 "a dimmed page (an unrecognised dialog)": Scripted(arrow=True, lit=False),
                 "nothing": Scripted()}
        for case, recognize in cases.items():
            with self.subTest(case=case):
                screen = actions.read_screen(recognize)
                self.assertEqual(screen.kind, "unknown")
                self.assertTrue(screen.reason)

    def test_without_ocr_the_quit_confirmation_is_never_the_hud(self):
        recognize = Scripted(quit=True, cancel=True, duck=True, ocr=False)
        screen = actions.read_screen(recognize)
        self.assertEqual(screen.kind, "unknown")  # a close mark, but no identified modal: nothing is tapped
        for action in sorted(actions.ACTIONS):
            with self.subTest(action=action), self.assertRaises(actions.ScreenUnrecognised):
                actions.plan_tap(action, screen, recognize)
        # Even with the dialog's texts and close mark hidden, the dimmed duck keeps it from being the HUD.
        masked = Scripted(duck=True, lit=False)
        self.assertEqual(actions.read_screen(masked).kind, "unknown")
        for screen in (Scripted(duck=True, ocr=False), Scripted(arrow=True, ocr=False)):
            self.assertEqual(actions.read_screen(screen).kind, "unknown")

    def test_brightness_is_checked_on_the_matched_icon(self):
        for kind, icon, lit, box in (("hud", "duck", actions.HUD_DUCK_LIT, [44, 30, 54, 54]),
                                     ("page", "arrow", actions.BACK_ARROW_LIT, [60, 40, 40, 40])):
            with self.subTest(kind=kind):
                recognize = Scripted(**{icon: True})
                recognize.fixed[actions.HUD_DUCK if icon == "duck" else actions.BACK_ARROW] = hit(box)
                self.assertEqual(actions.read_screen(recognize).kind, kind)
                self.assertIn((lit, {"roi": box}), recognize.calls)  # not a fixed rectangle

    def test_a_top_banner_over_the_hud_is_not_the_hud(self):
        # Codex sync review round 1, finding 1: game 3.0's skip-tutorial banner, undimmed, over the HUD with the duck
        # lit and the labels readable. Wherever in the top strip it is read (the PC's place, centred over the
        # shortcuts, lower over their icons, the traditional wording, OCR's 路过 for 跳过), the frame is not the HUD.
        for text, box in ((BANNER_TEXT, [350, 4, 520, 52]), (BANNER_TEXT, [560, 20, 660, 40]),
                          ("是否跳过该引导", [700, 30, 300, 30]), ("是否跳過該引導", [300, 4, 400, 40]),
                          ("在该引导停留过长时间", [0, 0, 400, 40]), ("是否路过该引导", [700, 60, 300, 30])):
            with self.subTest(text=text, box=box):
                recognize = Scripted(duck=True, banner=(text, box))
                screen = actions.read_screen(recognize)
                self.assertEqual(screen.kind, "unknown")
                self.assertIn("横幅", screen.reason)
                for action in sorted(actions.ACTIONS):
                    with self.assertRaises(actions.ScreenUnrecognised):
                        actions.plan_tap(action, screen, recognize)
        # The check reads the whole strip the HUD taps land in, with plain alternatives only.
        recognize = Scripted(duck=True)
        self.assertEqual(actions.read_screen(recognize).kind, "hud")
        self.assertIn((actions.HUD_LABEL, {"roi": [0, 0, 1280, 100], "expected": actions.TOP_BANNER_TEXT}),
                      recognize.calls)
        self.assertNotIn("[", actions.TOP_BANNER_TEXT)
        for label, _x in actions.HUD_LABEL_ROW:  # the HUD's own labels never trip it
            self.assertFalse(any(word in label for word in actions.TOP_BANNER_TEXT.split("|")), label)
        # Text below the strip, or text in the strip without the banner's words, leaves the HUD as it was.
        for banner in ((BANNER_TEXT, [350, 110, 520, 40]), ("限时活动", [350, 4, 300, 40])):
            with self.subTest(banner=banner):
                self.assertEqual(actions.read_screen(Scripted(duck=True, banner=banner)).kind, "hud")

        # A banner check that could not run is no HUD either.
        class BannerCheckFails(Scripted):
            def __call__(self, node, override=None):
                if override and override.get("expected") == actions.TOP_BANNER_TEXT:
                    return None
                return super().__call__(node, override)
        screen = actions.read_screen(BannerCheckFails(duck=True))
        self.assertEqual(screen.kind, "unknown")
        self.assertIn("横幅", screen.reason)

    def test_the_quit_guard_is_checked_before_anything_else(self):
        recognize = Scripted(quit=True, cancel=True, duck=True)
        actions.read_screen(recognize)
        # Only the 「重复登录提醒」 check comes before it (it wins over everything, the quit dialog included).
        self.assertEqual([node for node, _ in recognize.calls],
                         [actions.DUPLICATE_LOGIN, actions.QUIT_TITLE, actions.QUIT_CANCEL])


class PlanTests(unittest.TestCase):
    def plan(self, action, recognize):
        return actions.plan_tap(action, actions.read_screen(recognize), recognize)

    def test_the_quit_guard_cancels_whatever_was_asked(self):
        for action in sorted(actions.ACTIONS):
            with self.subTest(action=action):
                plan = self.plan(action, Scripted(quit=True, cancel=True, duck=True))
                self.assertEqual((plan.target, plan.key), ([459, 461, 72, 40], "cancel"))
                self.assertEqual(plan.completes, action == "leave")

    def test_menu_only_opens_and_leave_only_leaves(self):
        self.assertEqual(self.plan("menu", Scripted(duck=True)).target, tap_point("menu"))  # on its verified artwork
        for screen in (Scripted(arrow=True), Scripted(modal=True, arrow=True)):
            with self.assertRaises(actions.ScreenUnrecognised):
                self.plan("menu", screen)  # never "the menu key" on a page: that intent is leave
        self.assertEqual(self.plan("leave", Scripted(arrow=True)).target, [37, 22, 40, 40])
        self.assertEqual(self.plan("leave", Scripted(modal=True, arrow=True)).target, [929, 177, 36, 36])
        plan = self.plan("leave", Scripted(duck=True))
        self.assertEqual((plan.target, plan.completes), (None, True))  # already in the open world: no tap

    def test_hud_shortcuts_tap_the_icon_above_their_label(self):
        # The point is the centre of the tap region of the icon matched above the label (review p1-exposed r1, 1).
        expected = {"shop": 657, "monthly": 798, "calendar": 939, "dress": 1222}
        for action, x in expected.items():
            with self.subTest(action=action):
                plan = self.plan(action, Scripted(duck=True))
                self.assertTrue(plan.completes)
                self.assertEqual(plan.target, tap_point(action))
                self.assertLessEqual(abs(plan.target[0] - x), 25)  # inside the icon above the label
                self.assertTrue(64 - 51 <= plan.target[1] < 64 - 51 + 31)  # in the icon's upper part
        self.assertEqual(self.plan("map", Scripted(duck=True)).target, actions.MINIMAP)

    def test_hud_actions_are_refused_off_the_hud(self):
        for action in ("menu", "map", "camera", "shop", "monthly", "calendar", "dress"):
            for screen in (Scripted(arrow=True), Scripted(modal=True, arrow=True)):
                with self.subTest(action=action), self.assertRaises(actions.ScreenUnrecognised):
                    self.plan(action, screen)

    def test_an_unknown_screen_gets_no_tap(self):
        for action in sorted(actions.ACTIONS):
            with self.subTest(action=action), self.assertRaises(actions.ScreenUnrecognised):
                self.plan(action, Scripted(duck=True, arrow=True))

    def test_a_shortcut_that_cannot_be_placed_is_refused(self):
        moved = dict(LABELS)
        del moved["商城"]
        with self.assertRaises(actions.ScreenUnrecognised):
            self.plan("shop", Scripted(duck=True, labels=moved))  # customised HUD: no fallback position

    def test_windows_that_disagree_or_a_failed_confirmation_refuse(self):
        recognize = Scripted(duck=True)
        original = recognize.__call__

        def drifting(node, override=None):
            result = original(node, override)
            if node == actions.HUD_LABEL and result.hit and override["roi"][0] == 620:
                return hit([700, 64, 36, 22], "商城")  # one window places the label 40 px away
            return result
        self.assertIsNone(actions.locate_shortcut(drifting, "商城"))
        checks = []

        def unconfirmed(node, override=None):
            result = original(node, override)
            if node == actions.HUD_LABEL and override["roi"][2] == 18 * 2 + 24:
                checks.append(override["roi"])
                return MISS  # the centred window does not read the label
            return result
        self.assertIsNone(actions.locate_shortcut(unconfirmed, "商城"))
        self.assertEqual(len(checks), 1)
        self.assertLessEqual(abs(checks[0][0] + checks[0][2] / 2 - 657), 3)

    def test_the_tap_is_confirmed_on_a_fresh_frame(self):
        decided = Scripted(duck=True)
        screen = actions.read_screen(decided)
        shop = actions.plan_tap("shop", screen, decided)
        self.assertEqual(actions.confirm_tap(shop, screen, Scripted(duck=True)), shop.target)
        self.assertIsNone(actions.confirm_tap(shop, screen, Scripted(arrow=True)))  # now a page
        moved = {**LABELS, "商城": (727, 36), "共鸣": (657, 36)}
        self.assertIsNone(actions.confirm_tap(shop, screen, Scripted(duck=True, labels=moved)))
        lower = {label: (cx, width) for label, (cx, width) in LABELS.items()}

        class Lowered(Scripted):
            def __call__(inner, node, override=None):  # the label strip 16 px lower: the label reads, elsewhere
                result = Scripted.__call__(inner, node, override)
                if node == actions.HUD_LABEL and result.hit:
                    return hit([result.box[0], result.box[1] + 16, result.box[2], result.box[3]],
                               result.best_result.text)
                return result
        self.assertIsNone(actions.confirm_tap(shop, screen, Lowered(duck=True, labels=lower)))
        page = Scripted(arrow=True)
        back = actions.plan_tap("leave", actions.read_screen(page), page)
        self.assertEqual(actions.confirm_tap(back, actions.read_screen(page), Scripted(arrow=True)), back.target)
        self.assertIsNone(actions.confirm_tap(back, actions.read_screen(page), Scripted(modal=True, arrow=True)))
        self.assertIsNone(actions.confirm_tap(back, actions.read_screen(page), Scripted(arrow=True, title="地图")))

    def test_an_unchanged_strip_confirms_even_when_ocr_reads_by_window_position(self):
        # cam360/c05 with the real OCR: the scan put 奇想日历 at x=943; the window centred there read it at 933, and a
        # window centred at 933 read it at 942 (9 px from the plan). Confirming must reuse the deciding window.
        def reading(window_centre):
            return round(933 - 0.9 * (window_centre - 943))

        class C05(Scripted):
            def __call__(inner, node, override=None):
                result = Scripted.__call__(inner, node, override)
                width = 18 * len("奇想日历") + 24
                if node == actions.HUD_LABEL and result.hit and override and "roi" in override \
                        and override["expected"] == "奇想日历" and override["roi"][2] == width:
                    centre = reading(override["roi"][0] + width / 2)
                    return hit([centre - 35, *result.box[1:3], result.box[3]], "奇想日历")
                return result
        labels = {**LABELS, "奇想日历": (943, 70)}
        decided = C05(duck=True, labels=labels)
        screen = actions.read_screen(decided)
        plan = actions.plan_tap("calendar", screen, decided)
        self.assertEqual(plan.target, tap_point("calendar", labels))
        self.assertEqual(actions.confirm_tap(plan, screen, C05(duck=True, labels=labels)), plan.target)
        self.assertEqual(plan.window_x, 943)
        self.assertEqual(reading(933), 942)  # what re-centring on the target would have read: refused at 8 px

    def test_boxes_are_compared_where_they_would_be_tapped(self):
        quit = Scripted(quit=True, cancel=True, duck=True)
        screen = actions.read_screen(quit)
        plan = actions.plan_tap("leave", screen, quit)
        wider = Scripted(quit=True, cancel=True, duck=True)
        wider.fixed[actions.QUIT_CANCEL] = hit([467, 461, 98, 40], "取消")  # corner 8 px away, centre 21 px away
        self.assertIsNone(actions.confirm_tap(plan, screen, wider))
        nudged = Scripted(quit=True, cancel=True, duck=True)
        nudged.fixed[actions.QUIT_CANCEL] = hit([463, 463, 72, 40], "取消")
        self.assertEqual(actions.confirm_tap(plan, screen, nudged), [463, 463, 72, 40])

    def test_unknown_actions_are_not_planned(self):
        with self.assertRaises(ValueError):
            actions.plan_tap("jump", actions.read_screen(Scripted(duck=True)), Scripted(duck=True))


SHORTCUT_NAMES = {"shop": "商城", "monthly": "奇迹之旅", "calendar": "奇想日历", "dress": "换装"}


def icon_box(action):
    """Where Scripted shows a shortcut's icon: 50x50, its top 51 px above the label text at y=64."""
    return [round(LABELS[SHORTCUT_NAMES[action]][0]) - 25, 13, 50, 50]


class ExposedTests(unittest.TestCase):
    """The positive check that the control a HUD tap aims at is exposed (plan risk 158), on the deciding frame
    (plan_tap) and on the confirming frame (confirm_tap), for the duck and each shortcut."""

    def refusals(self, action):
        """(case, Scripted keyword arguments, words the reason must hold) for each way ``action``'s control can fail
        to be exposed on a HUD that is otherwise recognised."""
        tap = {"menu": actions.DUCK.tap, "camera": actions.CAMERA.tap}.get(action) \
            or actions.SHORTCUT_ICONS.get(action, actions.DUCK).tap
        taps = [("tap point covered", {"covered": {tap}}, "要点的位置和图标对不上"),  # review p1-exposed r1, 1-3
                ("tap point veiled", {"veiled": True}, "要点的位置颜色变淡"),
                ("tap check failed", {"errors": {tap}}, "没能完成")]
        return taps + self._refusals(action)

    def _refusals(self, action):
        if action == "camera":  # page track lead 49: the camera icon at its fixed place right of the minimap
            node = actions.CAMERA.node
            return [("icon covered", {"covered": {node}}, "不完整或不在原位"),
                    ("icon dimmed", {"dim_icons": True}, "压暗"),
                    ("text in the icon box", {"texts": [("限时活动", [265, 30, 40, 20])]}, "框里有不属于它的文字"),
                    ("three letters in the icon box", {"texts": [("NEW", [262, 22, 30, 14])]}, "框里有不属于它的文字"),
                    ("icon check failed", {"errors": {node}}, "没能完成"),
                    ("brightness check failed", {"errors": {actions.ICON_LIT}}, "没能完成"),
                    ("text check failed", {"errors": {actions.EXPOSED_TEXT}}, "没能完成")]
        if action == "menu":
            node = actions.DUCK_EXPOSED
            return [("icon covered", {"covered": {node}}, "不完整或不在原位"),
                    ("text in the icon box", {"texts": [("限时活动", [40, 50, 60, 20])]}, "框里有不属于它的文字"),
                    ("three letters in the icon box", {"texts": [("NEW", [40, 30, 30, 14])]}, "框里有不属于它的文字"),
                    ("icon check failed", {"errors": {node}}, "没能完成"),
                    ("text check failed", {"errors": {actions.EXPOSED_TEXT}}, "没能完成")]
        node, (x, y, w, h) = actions.SHORTCUT_ICONS[action].node, icon_box(action)
        cx = round(LABELS[SHORTCUT_NAMES[action]][0])
        return [("icon covered", {"covered": {node}}, "图标不在标签上方的原位"),
                ("icon dimmed", {"dim_icons": True}, "压暗"),
                ("text in the icon box", {"texts": [("限时活动", [x + 2, y + 15, w - 4, 20])]}, "图标框里有不属于它的文字"),
                ("Latin text in the icon box", {"texts": [("NEW", [x, y + 25, 30, 14])]}, "图标框里有不属于它的文字"),
                ("two characters in the icon box", {"texts": [("限时", [x + 5, y + 5, 30, 16])]}, "图标框里有不属于它的文字"),
                ("text in the label box", {"texts": [("领取", [cx - 10, 66, 20, 18])]}, "标签框里有不属于它的文字"),
                ("label run into other text", {"texts": [("活动" + SHORTCUT_NAMES[action] + "开启", [cx - 50, 64, 100, 22])]},
                 "标签框里有不属于它的文字"),
                ("icon check failed", {"errors": {node}}, "没能完成"),
                ("brightness check failed", {"errors": {actions.ICON_LIT}}, "没能完成"),
                ("text check failed", {"errors": {actions.EXPOSED_TEXT}}, "没能完成")]

    def test_every_hud_tap_is_refused_on_a_deciding_frame_where_its_control_is_not_exposed(self):
        for action in ("menu", "camera", *SHORTCUT_NAMES):
            name = SHORTCUT_NAMES.get(action, {"menu": "鸭子", "camera": "拍照"}.get(action))
            for case, options, words in self.refusals(action):
                with self.subTest(action=action, case=case):
                    recognize = Scripted(duck=True, **options)
                    screen = actions.read_screen(recognize)
                    self.assertEqual(screen.kind, "hud")
                    with self.assertRaises(actions.ScreenUnrecognised) as caught:
                        actions.plan_tap(action, screen, recognize)
                    reason = str(caught.exception)
                    self.assertIn(name, reason)
                    self.assertIn(words, reason)
                    for text, _box in options.get("texts", ()):
                        self.assertNotIn(text, reason)  # never the OCR'd text

    def test_every_hud_tap_is_refused_on_a_confirming_frame_where_its_control_is_not_exposed(self):
        for action in ("menu", "camera", *SHORTCUT_NAMES):
            decided = Scripted(duck=True)
            screen = actions.read_screen(decided)
            plan = actions.plan_tap(action, screen, decided)
            self.assertEqual(actions.confirm_tap(plan, screen, Scripted(duck=True)), plan.target)
            for case, options, _words in self.refusals(action):
                with self.subTest(action=action, case=case):
                    self.assertIsNone(actions.confirm_tap(plan, screen, Scripted(duck=True, **options)))

    def test_the_camera_is_tapped_on_its_lens_only_at_its_fixed_place(self):
        # Page track lead 49: the tap region's centre (the tan lens), on the HUD only; its own icon matched beyond
        # CONFIRM_TOLERANCE of CAMERA_BOX refuses; on the confirming frame its point may move at most CAMERA_STILL.
        recognize = Scripted(duck=True)
        screen = actions.read_screen(recognize)
        plan = actions.plan_tap("camera", screen, recognize)
        self.assertEqual((plan.target, plan.key, plan.completes), ([284, 46], "camera", True))
        self.assertEqual(plan.target, tap_point("camera"))
        self.assertIn((actions.ICON_LIT, {"roi": list(actions.CAMERA_BOX), "count": actions.CAMERA.lit}),
                      recognize.calls)  # the brightness on the matched icon with the camera's own count

        class Moved(Scripted):
            def __init__(self, dx, **options):
                super().__init__(**options)
                self.dx = dx

            def __call__(self, node, override=None):
                if node == actions.CAMERA.node:
                    self.calls.append((node, override))
                    x, y, w, h = actions.CAMERA_BOX
                    return hit([x + self.dx, y, w, h])
                if node == actions.CAMERA.tap:  # the whole icon moved: its tap region with it
                    self.calls.append((node, override))
                    x, y, w, h = tap_point("camera")[0] - 10 + self.dx, tap_point("camera")[1] - 8, 20, 16
                    rx, ry, rw, rh = override["roi"]
                    return hit([x, y, w, h]) if rx <= x and x + w <= rx + rw and ry <= y and y + h <= ry + rh \
                        else MISS
                return super().__call__(node, override)
        for dx, decides in ((actions.CONFIRM_TOLERANCE, True), (actions.CONFIRM_TOLERANCE + 1, False),
                            (-actions.CONFIRM_TOLERANCE - 1, False)):
            with self.subTest(dx=dx):
                moved = Moved(dx, duck=True)
                if decides:
                    self.assertEqual(actions.plan_tap("camera", screen, moved).target, [284 + dx, 46])
                else:
                    with self.assertRaises(actions.ScreenUnrecognised) as caught:
                        actions.plan_tap("camera", screen, moved)
                    self.assertIn("拍照图标不完整或不在原位", str(caught.exception))
        for dx, confirms in ((actions.CAMERA_STILL, True), (actions.CAMERA_STILL + 1, False),
                             (-actions.CAMERA_STILL - 1, False)):
            with self.subTest(confirm_dx=dx):
                found = actions.confirm_tap(plan, screen, Moved(dx, duck=True))
                self.assertEqual(found, [284 + dx, 46] if confirms else None)
        for other in (Scripted(arrow=True), Scripted(duck=True, arrow=True)):  # a page, an unknown screen
            self.assertIsNone(actions.confirm_tap(plan, screen, other))

    def test_a_dimmed_duck_is_refused_by_its_own_check_too(self):
        # read_screen already refuses a dimmed duck; the duck's own check reads the same node on its box.
        recognize = Scripted(duck=True, covered={actions.HUD_DUCK_LIT})
        screen = actions.Screen("hud", {"duck": [30, 18, 54, 54]})
        with self.assertRaises(actions.ScreenUnrecognised) as caught:
            actions.plan_tap("menu", screen, recognize)
        self.assertIn("鸭子图标被压暗", str(caught.exception))
        self.assertIn((actions.HUD_DUCK_LIT, {"roi": [30, 18, 54, 54]}), recognize.calls)
        far = actions.Screen("hud", {"duck": [60, 40, 54, 54]})  # the duck's own template matched elsewhere
        with self.assertRaises(actions.ScreenUnrecognised):
            actions.plan_tap("menu", far, Scripted(duck=True))

    def test_what_the_check_lets_through(self):
        # OCR reads icon art as one glyph (the book as 日, the cart as SN, the duck's cheek as 2), a badge in its
        # corner (商城's 「2ND」 quarter, a red dot's corner), and a glyph of the neighbouring label clipped at the
        # label window's side: none of them is another text. Text beside the control, outside both boxes, is not
        # looked at.
        x, y, _w, _h = icon_box("shop")
        cases = {"shop": [("SN", [x, y + 2, 46, 38]), ("2ND", [x + 22, y + 30, 26, 18]), ("新", [x + 37, y, 12, 18]),
                          ("1日", [x + 5, y + 6, 39, 36])],
                 "calendar": [("日", icon_box("calendar")), ("厅", [896, 64, 10, 22]), ("T", [892, 64, 8, 22])],
                 "monthly": [("奇迹之旅活", [762, 64, 86, 22])],
                 "dress": [("限时活动", [1100, 20, 60, 20]), ("衣", icon_box("dress"))],
                 "menu": [("2", [41, 37, 14, 11]), ("8", [28, 16, 58, 58])]}
        for action, texts in cases.items():
            with self.subTest(action=action):
                recognize = Scripted(duck=True, texts=texts)
                screen = actions.read_screen(recognize)
                plan = actions.plan_tap(action, screen, recognize)
                self.assertEqual(actions.confirm_tap(plan, screen, Scripted(duck=True, texts=texts)), plan.target)
        # The neighbour's glyph only counts at a side that has a neighbour and only at the window's side: 商城 is
        # first in the row, and one character in the middle of the window is another text.
        for action, texts in (("shop", [("币", [626, 64, 8, 22])]), ("calendar", [("活", [930, 66, 14, 18])])):
            with self.subTest(action=action, texts=texts), self.assertRaises(actions.ScreenUnrecognised):
                recognize = Scripted(duck=True, texts=texts)
                actions.plan_tap(action, actions.read_screen(recognize), recognize)

    def test_the_icon_is_looked_for_just_above_the_label_as_located(self):
        recognize = Scripted(duck=True)
        actions.plan_tap("calendar", actions.read_screen(recognize), recognize)
        node = actions.SHORTCUT_ICONS["calendar"].node
        rois = [override["roi"] for called, override in recognize.calls if called == node]
        self.assertTrue(rois)
        for x, y, w, h in rois:
            self.assertEqual((w, h), (50 + 2 * actions.ICON_SLACK_X, 50 + 2 * actions.ICON_SLACK_Y))
            self.assertLessEqual(abs(x + w / 2 - 939), 3)
            self.assertEqual(y, 64 - actions.ICON_TOP_ABOVE_LABEL - actions.ICON_SLACK_Y)
        lit = [override for called, override in recognize.calls if called == actions.ICON_LIT]
        self.assertEqual({o["count"] for o in lit}, {actions.SHORTCUT_ICONS["calendar"].lit})
        self.assertEqual({tuple(o["roi"]) for o in lit}, {tuple(icon_box("calendar"))})

    def test_a_task_s_own_words_guard_the_shortcut_on_either_frame(self):
        # Review p7-daily-r1, 2: pages.tap_shortcut(words=...) refuses a task's danger word near the shortcut on the
        # deciding or only on the confirming frame, read in the same full-frame OCR as the shared list (FORBIDDEN
        # with its expected widened, no second recognition); without ``words`` that word is not the shared list's.
        words = [("共鸣", [709, 64, 36, 22]), ("升级", [960, 20, 40, 22])]  # 33 px right of the point (927,34)
        for frames in ([Scripted(duck=True, forbidden=words)],
                       [Scripted(duck=True), Scripted(duck=True, forbidden=words)]):
            with self.subTest(frames=len(frames)):
                rt = FrameRt(frames)
                with self.assertRaises(pages.GuardRefusal) as caught:
                    pages.tap_shortcut(rt, "calendar", words="前往|小铺|购买|升级")
                self.assertEqual(caught.exception.row, "升级")
                self.assertEqual(rt.clicks, [])
                calls = [call for frame in rt.served for call in frame.calls if call[0] == FORBIDDEN]
                self.assertTrue(all(override and "前往|小铺|购买|升级" in override["expected"]
                                    for _node, override in calls if not (override and "roi" in override)))
                self.assertEqual(sum(1 for frame in rt.served[-1:] for call in frame.calls
                                     if call[0] == FORBIDDEN and not (call[1] and "roi" in call[1])), 1)
                rt = FrameRt(frames)
                self.assertTrue(pages.tap_shortcut(rt, "calendar"))
                self.assertEqual(rt.clicks, [("Click", [927, 34])])

    def test_a_confirmed_tap_carries_its_deadline_and_an_expired_one_is_decided_again(self):
        # Review p1-exposed r1, 5: the strict paths send with _not_after; an expiry at the dispatch (DecisionExpired)
        # sends nothing and decides again. The orchestrator 2026-12-08: the deadline is the confirming frame's
        # screencap dispatch (its FrameClock) + CONFIRM_DEADLINE_S, whenever the helper asked for the frame: here
        # every frame was dispatched long before (1000 + n), so a deadline counted from the helper's own clock fails.
        from android.device import FrameClock
        from android.gesture import DecisionExpired
        for helper in ("duck", "shortcut"):
            with self.subTest(helper=helper):
                rt = FrameRt([Scripted(duck=True) for _ in range(8)])
                clocks = {}
                serve = rt._fresh_device_frame

                def fresh():
                    frame = serve()
                    clocks[id(frame)] = FrameClock(990.0 + len(clocks), 1000.0 + len(clocks))
                    return frame
                rt._fresh_device_frame = fresh
                answers = [DecisionExpired("late"), True]

                def action(name, target, source_frame, _not_after=None, **_fields):
                    self.assertIs(source_frame, rt.served[-1])  # the confirming frame: the last one captured
                    rt.deadlines.append((_not_after, source_frame))
                    answer = answers.pop(0)
                    if isinstance(answer, Exception):
                        raise answer
                    rt.clicks.append((name, target))
                    return answer
                rt.deadlines, rt.action = [], action
                state = SimpleNamespace(clock_of=lambda frame: clocks.get(id(frame)))
                with patch("android.device.device_input", return_value=state):
                    self.assertTrue(pages.tap_duck(rt) if helper == "duck" else pages.tap_shortcut(rt, "monthly"))
                self.assertEqual(len(rt.clicks), 1)
                self.assertEqual(len(rt.deadlines), 2)  # decided again after the expiry
                for deadline, source in rt.deadlines:  # each from its own confirming frame, never the deciding one
                    self.assertEqual(deadline, clocks[id(source)].dispatched + actions.CONFIRM_DEADLINE_S)
                first, second = (rt.served.index(source) for _d, source in rt.deadlines)
                self.assertGreater(second, first)

    def test_always_late_stops_with_the_measured_age_not_a_focus_change(self):
        # Risk 369: three expiries in a row stop with what happened (the confirming frame's age against the limit,
        # nothing sent), never "焦点在变"; a voided frame among them keeps the focus wording.
        from android.gesture import DecisionExpired
        from android.runtime import FramePredatesInput

        def late(age):
            error = DecisionExpired("late")
            error.age = age
            return error
        for helper in ("duck", "shortcut"):
            with self.subTest(helper=helper):
                rt = FrameRt([Scripted(duck=True)])
                rt.action = Mock(side_effect=[late(1.9), late(2.37), late(1.85)])
                with self.assertRaises(pages.PageMismatch) as caught:  # always late: stops, nothing sent
                    pages.tap_duck(rt) if helper == "duck" else pages.tap_shortcut(rt, "monthly")
                self.assertEqual(rt.action.call_count, rt.TOUCH_KEY_ATTEMPTS)
                text = str(caught.exception)
                self.assertIn("来不及发出", text)
                self.assertIn("2.37 秒", text)
                self.assertIn("1.8 秒的期限", text)
                self.assertIn("什么都没有发出去", text)
                self.assertNotIn("焦点在变", text)
                rt = FrameRt([Scripted(duck=True)])  # one voided frame (an input since): not all late
                rt.action = Mock(side_effect=[late(1.9), FramePredatesInput("before"), late(2.0)])
                with self.assertRaises(pages.PageMismatch) as caught:
                    pages.tap_duck(rt) if helper == "duck" else pages.tap_shortcut(rt, "monthly")
                text = str(caught.exception)
                self.assertIn("2 次是决定之后来不及发出", text)
                self.assertIn("另外 1 次依据的截图失效了", text)
                self.assertIn("2.00 秒", text)
                self.assertNotIn("焦点在变", text)

    def test_the_strict_duck_tap_sends_the_point_verified_on_the_confirming_frame(self):
        # Review p1-exposed r2: the duck 2 px up and left on the confirming frame (its verified point (68,56)): the tap
        # goes there, not to the preliminary (70,58), which a tab may cover. Review r3: the duck is a fixed element, so
        # points more than DUCK_STILL apart refuse (4 px here), in the strict helper and in the named action.
        class ShiftedDuck(Scripted):
            def __init__(self, shift):
                super().__init__(duck=True)
                self.shift = shift
                self.fixed[actions.HUD_DUCK] = hit([30 - shift, 18 - shift, 54, 54])
                self.fixed[actions.HUD_DUCK_LIT] = hit([30 - shift, 18 - shift, 54, 54])

            def __call__(self, node, override=None):
                if node == actions.DUCK_EXPOSED:
                    self.calls.append((node, override))
                    return hit([30 - self.shift, 18 - self.shift, 54, 54])
                if node == actions.DUCK.tap:
                    self.calls.append((node, override))
                    x, y, w, h = tap_region("menu")
                    region = [x - self.shift, y - self.shift, w, h]
                    return hit(region) if override["roi"] == region else MISS  # anchored exactly, no search
                return super().__call__(node, override)
        rt = FrameRt([Scripted(duck=True), Scripted(duck=True), ShiftedDuck(2)])
        self.assertTrue(pages.tap_duck(rt))
        self.assertEqual(rt.clicks, [("Click", [68, 56])])
        self.assertNotEqual(tap_point("menu"), [68, 56])
        steady = Scripted(duck=True)
        plan = actions.plan_tap("menu", actions.read_screen(steady), steady)
        self.assertEqual(actions.confirm_tap(plan, actions.read_screen(steady), ShiftedDuck(2)), [68, 56])
        self.assertIsNone(actions.confirm_tap(plan, actions.read_screen(steady), ShiftedDuck(4)))
        rt = FrameRt([Scripted(duck=True), Scripted(duck=True), ShiftedDuck(4)])
        with self.assertRaises(pages.LayerMismatch) as caught, patch.object(pages, "SETTLE_LOOK", 0):
            pages.tap_duck(rt)  # one attempt: the duck moved between its tap frames
        self.assertEqual(rt.clicks, [])
        self.assertIs(caught.exception.frame, rt.served[-1])
        rt = FrameRt([Scripted(duck=True), Scripted(duck=True), ShiftedDuck(4)])
        self.assertTrue(pages.tap_duck(rt))  # within SETTLE_LOOK: decided afresh where it now stays, on three frames
        self.assertEqual(len(rt.clicks), 1)
        self.assertGreaterEqual(len(rt.served), 6)

    def test_the_map_is_not_covered(self):
        # The minimap tap is still under risk 158: a covered duck or shortcut does not change it.
        recognize = Scripted(duck=True, covered=set(Scripted.ICONS) | {actions.DUCK_EXPOSED})
        screen = actions.read_screen(recognize)
        plan = actions.plan_tap("map", screen, recognize)
        self.assertEqual(plan.target, actions.MINIMAP)
        self.assertEqual(actions.confirm_tap(plan, screen, recognize), actions.MINIMAP)

    def test_hud_taps_through_the_strict_helpers_refuse_on_either_frame(self):
        # pages.tap_duck and pages.tap_shortcut: the control not exposed on the deciding or on the confirming frame
        # stops with that frame, nothing sent.
        for helper, action, options in (("duck", "menu", {"covered": {actions.DUCK_EXPOSED}}),
                                        ("duck", "menu", {"texts": [("限时活动", [40, 50, 60, 20])]}),
                                        ("shortcut", "monthly", {"covered": {actions.SHORTCUT_ICONS["monthly"].node}}),
                                        ("shortcut", "calendar", {"dim_icons": True}),
                                        ("shortcut", "shop", {"texts": [("领取", [647, 66, 20, 18])]})):
            for refusing in (0, 1):
                with self.subTest(helper=helper, options=options, refusing=refusing), \
                        patch.object(pages, "SETTLE_LOOK", .2):  # read again until then (the refusal repeats)
                    frames = [Scripted(duck=True)] * refusing + [Scripted(duck=True, **options)]
                    if helper == "duck":
                        frames.insert(0, Scripted(duck=True))  # tap_duck's own first look
                    rt = FrameRt(frames)
                    with self.assertRaises(pages.FrameMismatch) as caught:
                        pages.tap_duck(rt) if helper == "duck" else pages.tap_shortcut(rt, action)
                    self.assertEqual(rt.clicks, [])
                    self.assertIs(caught.exception.frame, rt.served[-1])
        for helper in ("duck", "shortcut"):
            rt = FrameRt([Scripted(duck=True)])
            self.assertTrue(pages.tap_duck(rt) if helper == "duck" else pages.tap_shortcut(rt, "dress"))
            self.assertEqual(len(rt.clicks), 1)


class SettleTests(unittest.TestCase):
    """The shared steps read a frame again while its HUD row, page title or control flickered (pages.half_read, the
    duck or shortcut not found exposed on a HUD frame) within SETTLE_LOOK; nothing is sent on such a frame and both
    tap frames still need everything (client run 5, 2026-12-07: OCR flicker beside a scene particle)."""

    def test_a_hud_control_unread_once_is_tapped_on_the_next_two_frames(self):
        for helper, action, options in (("duck", "menu", {"covered": {actions.DUCK_EXPOSED}}),
                                        ("duck", "menu", {"labels": {}}),  # the HUD row unread: half_read
                                        ("shortcut", "monthly", {"covered": {actions.SHORTCUT_ICONS["monthly"].node}}),
                                        ("shortcut", "monthly", {"labels": {}})):
            for refusing in (0, 1):  # the deciding or the confirming frame
                with self.subTest(helper=helper, options=options, refusing=refusing):
                    frames = [Scripted(duck=True)] * refusing + [Scripted(duck=True, **options), Scripted(duck=True)]
                    if helper == "duck":
                        frames.insert(0, Scripted(duck=True))
                    rt = FrameRt(frames)
                    self.assertTrue(pages.tap_duck(rt) if helper == "duck" else pages.tap_shortcut(rt, action))
                    self.assertEqual(len(rt.clicks), 1)

    def test_another_screen_still_refuses_at_once(self):
        for helper in ("duck", "shortcut"):
            for other in (Scripted(arrow=True), Scripted(quit=True, cancel=True, duck=True)):
                with self.subTest(helper=helper, other=other.fixed[actions.PAGE_TITLE]):
                    frames = [other, Scripted(duck=True)]
                    rt = FrameRt(frames)
                    with self.assertRaises(pages.FrameMismatch):
                        pages.tap_duck(rt) if helper == "duck" else pages.tap_shortcut(rt, "monthly")
                    self.assertEqual((rt.clicks, len(rt.served)), ([], 1))

    def test_to_hud_reads_an_unread_title_or_a_transition_again_before_the_back_arrow(self):
        page = Scripted(arrow=True, title="美鸭梨")
        for first, then, clicks in ((Scripted(arrow=True, title=""), [page, page, page], 1), (Scripted(), [page] * 3, 1),
                                    (Scripted(duck=True, labels={}), [], 0)):
            with self.subTest(first=first.fixed[actions.BACK_ARROW], clicks=clicks):
                rt = StopRt([first, *then, Scripted(duck=True)])
                self.assertTrue(pages.to_hud(rt, single=True))
                self.assertEqual(len(rt.clicks), clicks)

    def test_to_hud_rejects_what_stays_unread_and_a_dimmed_page_at_once(self):
        with patch.object(pages, "SETTLE_LOOK", .2):
            rt, rejected = StopRt([Scripted(arrow=True, title="")]), Mock()
            self.assertFalse(pages.to_hud(rt, rejected=rejected, single=True))
            self.assertEqual(rt.clicks, [])
            rejected.assert_called_once()
        rt, rejected = StopRt([Scripted(arrow=True, lit=False), Scripted(duck=True)]), Mock()
        self.assertFalse(pages.to_hud(rt, rejected=rejected, single=True))
        self.assertEqual((rt.clicks, len(rt.served)), ([], 1))

    def test_a_back_arrow_tap_frame_with_the_title_unread_is_decided_again(self):
        page, unread = Scripted(arrow=True, title="美鸭梨"), Scripted(arrow=True, title="")
        for frames in ([page, unread, page, page], [page, page, unread, page, page]):  # deciding / confirming
            with self.subTest(frames=len(frames)):
                rt = StopRt(frames + [Scripted(duck=True)])
                self.assertTrue(pages.to_hud(rt, single=True))
                self.assertEqual(len(rt.clicks), 1)
        rt, rejected = StopRt([page, Scripted(arrow=True, title="商城"), page, page]), Mock()  # another title
        self.assertFalse(pages.to_hud(rt, rejected=rejected, single=True))
        self.assertEqual(rt.clicks, [])

    def test_left_page_waits_through_unread_text(self):
        rt = StopRt([Scripted(arrow=True, title=""), Scripted(duck=True, labels={}), Scripted(duck=True)])
        state, _frame, screen = pages.left_page(rt, "美鸭梨", seconds=60)
        self.assertEqual((state, screen.kind), ("left", "hud"))
        rt = StopRt([Scripted(arrow=True, title=""), Scripted(modal=True, arrow=True)])
        self.assertEqual(pages.left_page(rt, "美鸭梨", seconds=60)[0], "other")

    def test_back_through_reads_an_unread_title_again(self):
        page = Scripted(arrow=True, title="奇迹之旅")
        rt = StopRt([Scripted(arrow=True, title=""), page, Scripted(arrow=True, title=""), page, page,
                     Scripted(duck=True)])
        self.assertTrue(pages.back_through(rt, ("奇迹之旅",)))
        self.assertEqual(len(rt.clicks), 1)


class ShortcutConfirmTests(unittest.TestCase):
    """actions.confirm_shortcut: a shortcut's confirming frame runs only what the tap needs (read_screen's quit dialog
    and modal vetoes, the top-banner OCR and shortcut_exposed in the deciding window), not the rest of read_screen, so
    the confirming side fits CONFIRM_DEADLINE_S."""

    def plan(self, action="monthly"):
        decided = Scripted(duck=True)
        return actions.plan_tap(action, actions.read_screen(decided), decided)

    @staticmethod
    def dialogs():
        """(case, a confirming frame with a dialog over a HUD whose shortcut stays bright and exposed, words of the
        reason): Codex refit review round 1 reproduced a tap on 奇迹之旅 through such a quit dialog and such a 兑换奖励
        modal; and each veto check that could not run."""
        return (("quit dialog", Scripted(quit=True, cancel=True, duck=True), "退出确认框"),
                ("quit title only", Scripted(quit=True, duck=True), "退出确认框"),
                ("a 取消 only", Scripted(cancel=True, duck=True), "确认框"),
                ("redeem modal", Scripted(modal=True, duck=True), "弹窗"),
                ("unnamed modal", Scripted(modal=True, redeem=False, duck=True), "弹窗"),
                *((f"{node} check failed", Scripted(duck=True, errors={node}), "检查没能完成")
                  for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE)))

    def test_the_dialogs_used_here_leave_the_shortcut_exposed(self):
        # Without the vetoes the counterexamples would be tapped: the shortcut is exposed where it was decided.
        plan = self.plan()
        for case, recognize, _words in self.dialogs():
            with self.subTest(case=case):
                self.assertEqual(actions.shortcut_exposed(recognize, "monthly", plan.window_x), (plan.target, None))

    def test_the_confirming_frame_runs_only_what_the_tap_needs(self):
        # 奇迹之旅 through pages.tap_shortcut: on the confirming frame the four vetoes (the 重复登录提醒 header first), the
        # banner OCR, the seven exposed-control calls and the guard's full-frame OCR (13; before: read_screen twice, 16,
        # then the same 8: 24). The deciding frame still classifies the screen.
        deciding, confirming = Scripted(duck=True), Scripted(duck=True)
        rt = FrameRt([deciding, confirming])
        self.assertTrue(pages.tap_shortcut(rt, "monthly"))
        self.assertEqual(len(rt.clicks), 1)
        nodes = [node for node, _override in confirming.calls]
        self.assertEqual(len(nodes), 13)
        self.assertEqual(nodes[:4], [actions.DUPLICATE_LOGIN, actions.QUIT_TITLE, actions.QUIT_CANCEL,
                                     actions.MODAL_CLOSE])
        self.assertEqual(confirming.calls[4], (actions.HUD_LABEL, {"roi": list(actions.TOP_BANNER_ROI),
                                                                   "expected": actions.TOP_BANNER_TEXT}))
        self.assertFalse(DROPPED & set(nodes))
        self.assertNotIn((actions.HUD_LABEL, {"expected": actions.HUD_ROW_TEXT}), confirming.calls)
        self.assertEqual(nodes.count(FORBIDDEN), 1)
        self.assertTrue(READ_SCREEN_HUD <= {node for node, _override in deciding.calls})

    def test_each_shortcut_confirms_where_it_was_decided(self):
        for action in SHORTCUT_NAMES:
            with self.subTest(action=action):
                plan = self.plan(action)
                recognize = Scripted(duck=True)
                self.assertEqual(actions.confirm_shortcut(plan, recognize), (plan.target, None))
                self.assertEqual(actions.confirm_tap(plan, actions.Screen("hud"), Scripted(duck=True)), plan.target)
                self.assertEqual(len(recognize.calls), 12)

    def test_a_quit_dialog_or_a_modal_refuses_even_with_the_shortcut_bright(self):
        plan = self.plan()
        for case, recognize, words in self.dialogs():
            with self.subTest(case=case):
                target, reason = actions.confirm_shortcut(plan, recognize)
                self.assertIsNone(target)
                self.assertIn(words, reason)
                self.assertLessEqual(len(recognize.calls), 4)  # refused by the vetoes, before anything else
                self.assertIsNone(actions.confirm_tap(plan, actions.Screen("hud"), recognize))
        for case, recognize, _words in self.dialogs():  # the strict helper: stops with that frame, nothing sent
            with self.subTest(helper="tap_shortcut", case=case):
                rt = FrameRt([Scripted(duck=True), recognize])
                with self.assertRaises(pages.FrameMismatch) as caught:
                    pages.tap_shortcut(rt, "monthly")
                self.assertEqual(rt.clicks, [])
                self.assertIs(caught.exception.frame, recognize)
                self.assertNotIn("退出游戏", str(caught.exception))  # never the OCR'd text

    def test_it_refuses_a_banner_an_unread_banner_an_unexposed_control_or_a_moved_one(self):
        plan = self.plan()

        class Unread(Scripted):  # the banner OCR alone cannot run
            def __call__(inner, node, override=None):
                if node == actions.HUD_LABEL and (override or {}).get("roi") == list(actions.TOP_BANNER_ROI):
                    inner.calls.append((node, override))
                    return None
                return Scripted.__call__(inner, node, override)
        moved = {**LABELS, "奇迹之旅": (810, 70)}  # 12 px right: still read in the deciding window, still exposed
        cases = (("banner", Scripted(duck=True, banner=(BANNER_TEXT, [350, 4, 520, 52])), "横幅"),
                 ("banner check failed", Unread(duck=True), "横幅的检查没能完成"),
                 ("icon covered", Scripted(duck=True, covered={actions.SHORTCUT_ICONS["monthly"].node}), "不在标签上方"),
                 ("dimmed by a dialog", Scripted(duck=True, dim_icons=True), "压暗"),
                 ("text in the label box", Scripted(duck=True, texts=[("领取", [788, 66, 20, 18])]), "标签框里"),
                 ("a page", Scripted(arrow=True), "标签不在原位"),
                 ("moved", Scripted(duck=True, labels=moved), "不在同一个地方"))
        for case, recognize, words in cases:
            with self.subTest(case=case):
                target, reason = actions.confirm_shortcut(plan, recognize)
                self.assertIsNone(target)
                self.assertIn(words, reason)
                self.assertNotIn(BANNER_TEXT, reason)
                self.assertNotIn("领取", reason)  # never the OCR'd text
                if case.startswith("banner"):
                    self.assertEqual(len(recognize.calls), 5)  # the vetoes, then the banner: refused there
                self.assertIsNone(actions.confirm_tap(plan, actions.Screen("hud"), recognize))
        self.assertEqual(actions.shortcut_exposed(Scripted(duck=True, labels=moved), "monthly", plan.window_x)[1],
                         None)

    def test_the_duck_and_the_other_taps_still_read_the_screen(self):
        decided = Scripted(duck=True)
        screen = actions.read_screen(decided)
        plan = actions.plan_tap("menu", screen, decided)
        recognize = Scripted(duck=True)
        self.assertEqual(actions.confirm_tap(plan, screen, recognize), plan.target)
        self.assertTrue(READ_SCREEN_HUD <= {node for node, _override in recognize.calls})
        quit = Scripted(quit=True, cancel=True, duck=True, lit=True)  # the quit dialog read first refuses the duck
        self.assertIsNone(actions.confirm_tap(plan, screen, quit))
        self.assertEqual([node for node, _override in quit.calls],
                         [actions.DUPLICATE_LOGIN, actions.QUIT_TITLE, actions.QUIT_CANCEL])
        with self.assertRaises(pages.LayerMismatch):  # the strict duck tap: unchanged, a quit frame stops it
            pages.tap_duck(FrameRt([Scripted(duck=True), Scripted(duck=True), quit]))


class FrameRt:
    """A runtime whose frames are Scripted recognisers (the last one repeats); taps are recorded."""
    TOUCH_KEY_ATTEMPTS = 3

    def __init__(self, frames):
        self.frames, self.clicks, self.served = list(frames), [], []

    def _fresh_device_frame(self):
        frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        self.served.append(frame)
        return frame

    def _recognizer_on(self, frame):
        return frame

    def _frame_still_valid(self, frame):
        return True

    def action(self, name, target, source_frame, **_fields):
        self.clicks.append((name, target))
        return True

    def pause(self, seconds):
        return True


class StopRt(FrameRt):
    """FrameRt with what the waits and the stop reports read (a run that is not stopping; saved scenes and logs)."""
    stopped = False

    def __init__(self, frames):
        super().__init__(frames)
        self.diagnostic, self.logs = Mock(), []

    def log(self, text, **_kwargs):
        self.logs.append(text)


class AimTests(unittest.TestCase):
    """tap_on_page's ``aim`` (lead 32, the weekly gift card's tap point): the point inside the target found on each tap
    frame; both must exist and agree within actions.CONFIRM_TOLERANCE; the tap goes to the confirming frame's."""

    def run_tap(self, aims, retry=False):
        page = Scripted(arrow=True)
        rt, seen = StopRt([page]), []

        def aim(frame, recognize, box):
            seen.append(list(box))
            return aims[min(len(seen) - 1, len(aims) - 1)]
        return rt, seen, (lambda: pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=retry, aim=aim))

    def test_the_tap_goes_to_the_confirming_frames_point(self):
        rt, seen, tap = self.run_tap([[50, 40], [52, 41]])
        self.assertTrue(tap())
        self.assertEqual(rt.clicks, [("Click", [52, 41, 1, 1])])
        self.assertEqual(seen, [[37, 22, 40, 40], [37, 22, 40, 40]])  # each frame's own box of the target

    def test_a_forbidden_word_by_the_aimed_point_refuses(self):
        # Codex p8-unit7-r1, finding 1: the point the tap goes to is guarded too, not only the target's box
        for stage, words in (("deciding", ["购买", None]), ("confirming", [None, "购买"])):
            with self.subTest(stage=stage):
                rt, _seen, tap = self.run_tap([[50, 90], [50, 90]])
                calls = iter(words)

                def near(recognize, box, allowed=None):  # allowed: pages._forbidden_near's own allowance (unused)
                    return next(calls) if box == [50, 90, 1, 1] else None
                with patch.object(pages, "_forbidden_near", near), self.assertRaises(pages.GuardRefusal):
                    tap()
                self.assertEqual(rt.clicks, [])

    def test_without_aim_the_box_is_tapped_as_before(self):
        rt = StopRt([Scripted(arrow=True)])
        self.assertTrue(pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=False))
        self.assertEqual(rt.clicks, [("Click", [37, 22, 40, 40])])

    def test_no_point_or_points_apart_send_nothing(self):
        far = actions.CONFIRM_TOLERANCE + 2
        for case, aims in (("none on the deciding frame", [None, [50, 40]]),
                           ("none on the confirming frame", [[50, 40], None]),
                           ("points apart", [[50, 40], [50 + far, 40]])):
            for retry in (False, True):
                with self.subTest(case=case, retry=retry):
                    rt, _seen, tap = self.run_tap(aims * 8, retry=retry)  # each attempt decides and confirms so
                    with self.assertRaises(pages.FrameMismatch):
                        tap()
                    self.assertEqual(rt.clicks, [])


def duplicate(**options):
    """The game's 「重复登录提醒」 over a screen (device session 3f: over the dimmed 商城 page), with its ✕ where the modal
    close mark matched on that frame."""
    return Scripted(duplicate=True, **options)


class DuplicateLoginTests(unittest.TestCase):
    """The 「重复登录提醒」 (the account logged in on another client; the emulator's session disconnected) is a screen of
    its own, recognised before anything else: every path that classifies a frame stops on it at once with that frame
    (pages.DuplicateLogin, a guard refusal), sends nothing and never taps its ✕ or its 确认."""

    def test_it_is_its_own_screen_over_anything_and_refuses_every_action(self):
        for case, options in (("over a page", {"arrow": True}), ("over the hud", {"duck": True}),
                              ("over the quit dialog", {"quit": True, "cancel": True, "duck": True}),
                              ("over the redeem modal", {"modal": True, "arrow": True})):
            with self.subTest(case=case):
                recognize = duplicate(**options)
                screen = actions.read_screen(recognize)
                self.assertEqual((screen.kind, screen.reason, screen.targets),
                                 (actions.DUPLICATE_LOGIN_KIND, actions.DUPLICATE_LOGIN_STOP, {}))
                self.assertEqual([node for node, _o in recognize.calls], [actions.DUPLICATE_LOGIN])  # first, alone
                for action in sorted(actions.ACTIONS):
                    with self.assertRaises(actions.ScreenUnrecognised) as caught:
                        actions.plan_tap(action, screen, recognize)
                    self.assertEqual(str(caught.exception), actions.DUPLICATE_LOGIN_STOP)

    def test_the_message_quotes_no_ocr_and_no_digits(self):
        message = actions.DUPLICATE_LOGIN_STOP
        self.assertNotRegex(message, r"\d")
        for read in ("重复登录提醒", "连接已断开。", "检查到您的账号"):  # what OCR reads on the dialog
            self.assertNotIn(read, message)
        self.assertIn("本次没有再操作", message)

    def test_a_check_that_cannot_run_leaves_the_frame_unknown(self):
        recognize = Scripted(arrow=True, errors={actions.DUPLICATE_LOGIN})
        screen = actions.read_screen(recognize)
        self.assertEqual(screen.kind, "unknown")
        with self.assertRaises(actions.ScreenUnrecognised):
            actions.plan_tap("leave", screen, recognize)

    def test_frames_without_it_are_classified_as_before(self):
        for options, kind in (({"arrow": True}, "page"), ({"duck": True}, "hud"), ({}, "unknown"),
                              ({"quit": True, "cancel": True, "duck": True}, "quit_dialog"),
                              ({"modal": True, "arrow": True}, "modal"),
                              ({"modal": True, "redeem": False, "arrow": True}, "unknown")):
            with self.subTest(options=options):
                recognize = Scripted(**options)
                screen = actions.read_screen(recognize)
                self.assertEqual(screen.kind, kind)
                self.assertEqual(recognize.calls[0][0], actions.DUPLICATE_LOGIN)
                self.assertNotIn(actions.DUPLICATE_LOGIN, [node for node, _o in recognize.calls[1:]])

    def stops(self, call, rt, frame):
        """``call()`` raises DuplicateLogin with ``frame`` and the fixed message; nothing was tapped."""
        with self.assertRaises(pages.DuplicateLogin) as caught:
            call()
        self.assertIs(caught.exception.frame, frame)
        self.assertEqual(str(caught.exception), actions.DUPLICATE_LOGIN_STOP)
        self.assertEqual(pages.diagnostic_reason(caught.exception), actions.DUPLICATE_LOGIN_STOP)
        self.assertIsInstance(caught.exception, pages.GuardRefusal)  # every task's stop handler: saved, no way back
        self.assertNotIsInstance(caught.exception, pages.FrameMismatch)  # no caller decides on it
        self.assertEqual(rt.clicks, [])
        return caught.exception

    def test_screen_now_stops_with_the_frame(self):
        dialog = duplicate(arrow=True)
        rt = StopRt([dialog])
        self.stops(lambda: pages.screen_now(rt), rt, dialog)

    def test_to_hud_stops_at_its_start_without_a_tap(self):
        for case in ("its own look", "the caller's first look"):
            with self.subTest(case=case):
                dialog = duplicate(arrow=True)
                rt, rejected = StopRt([dialog, Scripted(duck=True)]), Mock()
                first = (actions.read_screen(dialog), dialog, dialog) if case != "its own look" else None
                self.stops(lambda: pages.to_hud(rt, rejected=rejected, single=True, first=first), rt, dialog)
                rejected.assert_not_called()  # a stop of its own, not a quiet refusal of the start
                self.assertEqual(len(rt.served), 0 if first else 1)

    def test_a_wait_stops_at_once_whatever_it_forgives(self):
        # Even a wait that takes every other frame as the screen being left (and forgives fading for a minute) stops
        # on the first frame of the dialog: no tolerance window sees it.
        dialog = duplicate(arrow=True)
        rt = StopRt([Scripted(arrow=True), dialog, Scripted(duck=True)])
        self.stops(lambda: pages.wait_screen(rt, "等页面", lambda s, f, r: s.kind == "hud", lambda s, f, r: True, 60,
                                             fade=60), rt, dialog)
        self.assertEqual(len(rt.served), 2)
        rt = StopRt([Scripted(arrow=True), dialog, Scripted(duck=True)])  # after a back arrow (left_page)
        self.stops(lambda: pages.left_page(rt, "设置", seconds=60), rt, dialog)

    def test_a_page_tap_stops_on_its_deciding_or_confirming_frame(self):
        page = Scripted(arrow=True)
        for case, frames in (("deciding", [duplicate(arrow=True)]), ("confirming", [page, duplicate(arrow=True)])):
            for retry in (True, False):
                with self.subTest(case=case, retry=retry):
                    rt = StopRt(frames)
                    self.stops(lambda: pages.tap_on_page(rt, "设置", actions.BACK_ARROW, retry=retry), rt, frames[-1])
        # The 兑换奖励 modal's own ✕ sits where the dialog's ✕ matches: the modal's tap stops on it, also with the
        # modal's title read under it.
        modal = Scripted(modal=True, arrow=True)
        for over in (duplicate(arrow=True), duplicate(modal=True, arrow=True)):
            rt = StopRt([modal, over])
            self.stops(lambda: pages.tap_on_page(rt, "兑换奖励", actions.MODAL_CLOSE, kind="modal"), rt, over)

    def test_layer_duck_swipe_and_text_input_stop_on_it(self):
        # tap_on_layer even with an accept that takes any screen: the dialog never reaches it.
        for frames in ([duplicate(arrow=True)], [Scripted(arrow=True), duplicate(arrow=True)]):
            rt = StopRt(frames)
            self.stops(lambda: pages.tap_on_layer(rt, "任何画面", lambda s, r: True, [640, 483]), rt, frames[-1])
        for frames in ([duplicate(duck=True)], [Scripted(duck=True), duplicate(duck=True)]):
            rt = StopRt(frames)
            self.stops(lambda: pages.tap_duck(rt), rt, frames[-1])
        for frames in ([duplicate(arrow=True)], [Scripted(arrow=True), duplicate(arrow=True)]):
            rt = StopRt(frames)
            self.stops(lambda: pages.swipe_on_page(rt, "设置", (640, 400), (640, 300), duration=300,
                                                   accept=lambda f, r: True), rt, frames[-1])
        for frames in ([duplicate(arrow=True)], [Scripted(arrow=True), duplicate(arrow=True)]):
            rt = StopRt(frames)
            with patch.object(pages, "send_text") as send:
                self.stops(lambda: pages.input_text_on_screen(rt, "CODE", "输入框", lambda s, f, r: True), rt,
                           frames[-1])
            send.assert_not_called()

    def test_a_shortcut_s_confirming_frame_reads_the_header_before_any_target(self):
        # The confirming frame of a shortcut is not classified again (CONFIRM_DEADLINE_S), but it reads the dialog's
        # header first (one ROI-limited OCR), so a frame whose ✕ the close-mark template misses (Codex p10-dup round 1,
        # finding 1), with the shortcut still bright and exposed behind, gives no target and stops on that frame.
        class NoMark(Scripted):  # the header readable, the ✕ template missing
            def __call__(inner, node, override=None):
                if node == actions.MODAL_CLOSE:
                    inner.calls.append((node, override))
                    return MISS
                return Scripted.__call__(inner, node, override)
        plan = ShortcutConfirmTests().plan()
        for case, recognize in (("with its close mark", duplicate(duck=True)), ("without it", NoMark(duplicate=True,
                                                                                                  duck=True))):
            with self.subTest(case=case):
                self.assertEqual(actions.confirm_shortcut(plan, recognize), (None, actions.DUPLICATE_LOGIN_STOP))
                self.assertEqual([node for node, _o in recognize.calls], [actions.DUPLICATE_LOGIN])
                dialog = NoMark(duplicate=True, duck=True) if case == "without it" else duplicate(duck=True)
                rt = StopRt([Scripted(duck=True), dialog])
                self.stops(lambda: pages.tap_shortcut(rt, "monthly"), rt, dialog)
        # The header check that cannot run on the confirming frame refuses: no tap (a frame mismatch, not this stop).
        unread = Scripted(duck=True, errors={actions.DUPLICATE_LOGIN})
        target, reason = actions.confirm_shortcut(plan, unread)
        self.assertIsNone(target)
        self.assertIn("检查没能完成", reason)
        rt = StopRt([Scripted(duck=True), unread])
        with self.assertRaises(pages.FrameMismatch) as caught:
            pages.tap_shortcut(rt, "monthly")
        self.assertIs(caught.exception.frame, unread)
        self.assertEqual(rt.clicks, [])
        rt = StopRt([duplicate(duck=True)])  # on its deciding frame
        self.stops(lambda: pages.tap_shortcut(rt, "monthly"), rt, rt.frames[0])

    def test_the_check_and_the_account_confirmation_stop_on_it(self):
        # (The walk's classification, android.move, comes with the tasks in step P4.)
        from android import account, check
        frame = object()
        dialog = duplicate(duck=True)
        runtime = SimpleNamespace(capture=Mock(return_value=frame), _recognizer_on=Mock(return_value=dialog),
                                  diagnostic=Mock(), log=Mock(), _device_focus_now=Mock(return_value=True),
                                  _frame_still_valid=Mock(return_value=True))
        self.assertFalse(check.check(runtime))  # a failed check, its frame saved
        self.assertIs(runtime.diagnostic.call_args.kwargs["image"], frame)
        self.assertIn(actions.DUPLICATE_LOGIN_STOP, runtime.log.call_args.args[0])
        with self.assertRaises(pages.DuplicateLogin) as caught:
            account.confirm_frame(runtime, account.Binding("key", frame), frame)
        self.assertIs(caught.exception.frame, frame)


class RuntimeKeyTests(FreshAndroidState):
    def runtime(self, screens):
        import numpy as np
        from android.runtime import AndroidRuntime as Runtime
        rt = Runtime.__new__(Runtime)
        rt.context = SimpleNamespace(run_action=Mock(), tasker=SimpleNamespace(stopping=False, post_stop=Mock()))
        rt.context.run_action_direct = Mock(return_value=SimpleNamespace(success=True))
        rt.navigation_halted, rt._focus_generation = False, 0
        rt.check_focus, rt.invalidate_frame, rt.ensure_frame = Mock(), Mock(), Mock(return_value=True)
        rt._evidence = SimpleNamespace(observe=Mock(), remember_frame=Mock())
        rt._active_inputs = Mock(return_value=None)
        rt.pause = Mock(return_value=True)
        rt._device_target = SimpleNamespace(foreground=Mock(return_value=True), exists=Mock(return_value=True),
                                            serial="127.0.0.1:5555", identity=Mock(return_value=None),
                                            touch_snapshot=Mock(side_effect=advancing_snapshots()))
        screens = list(screens)
        self.frames = []

        def capture():
            frame = np.zeros((720, 1280, 3), np.uint8)
            self.state.mark(frame, rt._focus_generation, TouchSnapshot("none", 900, 900))
            self.frames.append((frame, screens.pop(0)))
            return frame
        rt.capture = Mock(side_effect=capture)

        def run_recognition(node, image, override=None):
            for frame, screen in self.frames:
                if frame is image:
                    return screen(node, (override or {}).get(node))
            raise AssertionError("recognised on a frame that was not captured for this decision")
        rt.context.run_recognition = Mock(side_effect=run_recognition)
        return rt

    def sent(self, rt):
        return [(call.args[0], call.args[1].target) for call in rt.context.run_action_direct.call_args_list]

    def fresh_device(self):
        """Fresh device input state in its own data root, for a subtest that sends again (its own last confirmed UP
        and owner lock)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return self.fresh_state(Path(tmp.name))

    def test_menu_on_the_hud_taps_the_duck_confirmed_on_a_fresh_frame(self):
        rt = self.runtime([Scripted(duck=True), Scripted(duck=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.key("menu"))
        self.assertEqual(self.sent(rt), [("Click", tap_point("menu"))])
        self.assertLessEqual(rt.check_focus.call_count, 2)  # at dispatch only, not once per recognition

    def test_the_named_actions_never_tap_the_duplicate_login_dialog(self):
        # rt.key / leave_page (no Android task uses them): the 「重复登录提醒」 on the deciding frame refuses every
        # action (not even the quit guard's 取消 or the modal close), on the confirming frame it is decided again and
        # stops there; nothing is sent, the fixed message is the stop's.
        from navigation.models import NavigationError
        for action, decided in (("leave", duplicate(arrow=True)),
                                ("leave", duplicate(quit=True, cancel=True, duck=True)),
                                ("menu", duplicate(duck=True)), ("shop", duplicate(duck=True))):
            with self.subTest(action=action, deciding=True):
                rt = self.runtime([decided])
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(NavigationError) as caught:
                    rt.key(action)
                rt.context.run_action_direct.assert_not_called()
                self.assertIn(actions.DUPLICATE_LOGIN_STOP, str(caught.exception))
        for action, base in (("leave", {"arrow": True}), ("menu", {"duck": True}), ("shop", {"duck": True})):
            with self.subTest(action=action, deciding=False):
                rt = self.runtime([Scripted(**base)] + [duplicate(**base)] * 2)
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(NavigationError) as caught:
                    rt.key(action)
                rt.context.run_action_direct.assert_not_called()
                self.assertIn(actions.DUPLICATE_LOGIN_STOP, str(caught.exception))
                self.assertEqual(rt.capture.call_count, 3)  # the confirming frame, then one deciding frame

    def test_named_hud_taps_need_the_control_exposed_on_both_frames(self):
        # The named action (Runtime.key) decides with plan_tap and confirms with confirm_tap: the duck or a shortcut
        # not exposed on the deciding frame stops at once; on the confirming frames it is decided again and stops
        # after TOUCH_KEY_ATTEMPTS. Nothing is sent either way.
        from navigation.models import NavigationError
        for action, options in (("menu", {"covered": {actions.DUCK_EXPOSED}}),
                                ("shop", {"covered": {actions.SHORTCUT_ICONS["shop"].node}}),
                                ("calendar", {"dim_icons": True}),
                                ("dress", {"texts": [("限时活动", [1199, 30, 46, 20])]})):
            for confirming in (False, True):
                with self.subTest(action=action, options=options, confirming=confirming):
                    covered = Scripted(duck=True, **options)
                    screens = [Scripted(duck=True), covered] * 4 if confirming else [covered]
                    rt = self.runtime(screens)
                    with android_run(), patch("android.runtime.active_session", return_value=None):
                        with self.assertRaises(NavigationError):
                            rt.key(action)
                    rt.context.run_action_direct.assert_not_called()

    def test_a_named_hud_tap_whose_confirmation_expired_sends_nothing(self):
        # Review p1-exposed r1, 5: past CONFIRM_DEADLINE_S from the confirming capture's request, the dispatch's last
        # check (under the input lock) refuses the tap; the named action decides again and, always late, stops.
        from navigation.models import NavigationError
        rt = self.runtime([Scripted(duck=True)] * 6)
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch.object(actions, "CONFIRM_DEADLINE_S", -1.0):
            with self.assertRaises(NavigationError):
                rt.key("calendar")
        rt.context.run_action_direct.assert_not_called()
        self.assertEqual(rt.capture.call_count, 2 * rt.TOUCH_KEY_ATTEMPTS)
        rt = self.runtime([Scripted(duck=True)] * 2)
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.key("calendar"))  # in time: sent with the confirming frame
        self.assertEqual(self.sent(rt), [("Click", tap_point("calendar"))])

    def test_a_screen_that_changed_after_the_decision_is_not_tapped(self):
        rt = self.runtime([Scripted(duck=True), Scripted(arrow=True),   # HUD decided, a page by confirmation time
                           Scripted(arrow=True), Scripted(arrow=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.AndroidRuntime._dispatch_touch", wraps=rt._dispatch_touch) as dispatch:
            from navigation.models import NavigationError
            with self.assertRaises(NavigationError):
                rt.key("shop")  # the second decision sees a page, where 商城 means nothing
        rt.context.run_action_direct.assert_not_called()
        dispatch.assert_not_called()

    def test_no_named_tap_next_to_a_forbidden_word_on_either_frame(self):
        # Review round 2 (monthly): 「解锁悠远颂歌」 over the 奇迹之旅 shortcut, on the deciding or only on the confirming
        # frame: refused, nothing sent. The HUD's own 共鸣 (on its own or merged into the label row) is not refused.
        from navigation.models import NavigationError
        paid = [("共鸣", [709, 64, 36, 22]), ("解锁悠远颂歌", [710, 14, 187, 37])]
        for screens in ([Scripted(duck=True, forbidden=paid)],
                        [Scripted(duck=True), Scripted(duck=True, forbidden=paid)]):
            with self.subTest(frames=len(screens)):
                rt = self.runtime(screens)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    with self.assertRaises(NavigationError) as caught:
                        rt.key("monthly")
                self.assertIn("解锁悠远颂歌", str(caught.exception))
                rt.context.run_action_direct.assert_not_called()
        # Review round 3: a standalone paid label is never shrunk (read wider than the original: [540,23,264,32]).
        rt = self.runtime([Scripted(duck=True, forbidden=[("解锁悠远颂歌", [540, 23, 264, 32])])])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            with self.assertRaises(NavigationError):
                rt.key("monthly")
        rt.context.run_action_direct.assert_not_called()
        # 共鸣 merged into the label row, or padded into its neighbour: allowed when a window reads it on its own and
        # it clears the margin; refused when it is really within the margin, or cannot be read on its own.
        glyphs = [("共鸣", [708, 64, 38, 19]), ("奇迹之旅活动大厅", [762, 64, 150, 19])]
        merged = [("共鸣 奇迹之旅活动大厅奇想日历无限之心", [705, 64, 340, 19])]
        padded = [("共鸣", [706, 64, 60, 19])]
        moved = [("共鸣", [731, 64, 38, 19]), ("奇迹之旅活动大厅", [772, 64, 150, 19])]  # visible edge 769
        for forbidden, glyph, allowed in ((None, None, True), (merged, glyphs, True), (padded, glyphs, True),
                                          (merged, moved, False), (padded, moved, False), (merged, merged, False)):
            with self.subTest(forbidden=forbidden, glyphs=glyph):
                rt = self.runtime([Scripted(duck=True, forbidden=forbidden, glyphs=glyph)] * 2)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    if allowed:
                        self.assertTrue(rt.key("monthly"))
                    else:
                        with self.assertRaises(NavigationError) as caught:
                            rt.key("monthly")
                        self.assertIn("共鸣", str(caught.exception))
                self.assertEqual(len(self.sent(rt)), int(allowed))

    def test_the_named_duck_tap_guards_the_whole_duck_box(self):
        # The duck is tapped on a point of its artwork, but the danger-word guard still covers its whole box (as
        # pages.tap_duck): a word within the margin of the box and beyond it from the tap point refuses, on the
        # deciding frame or only on the confirming frame.
        from navigation.models import NavigationError
        paid = [("购买", [0, 100, 25, 20])]  # 5 px left of and 28 px below the box [30,18,54,54]; 45 px from x 70
        for screens in ([Scripted(duck=True, forbidden=paid)],
                        [Scripted(duck=True), Scripted(duck=True, forbidden=paid)]):
            with self.subTest(frames=len(screens)):
                rt = self.runtime(screens)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    with self.assertRaises(NavigationError) as caught:
                        rt.key("menu")
                self.assertIn("购买", str(caught.exception))
                self.assertEqual(self.sent(rt), [])

    def test_the_named_camera_tap_guards_the_whole_camera_box(self):
        # Page track lead 49: as the duck, the guard covers the camera's whole box (CAMERA_BOX), not only its lens: a
        # word within the margin of the box and beyond it from the tap point refuses, on either frame.
        from navigation.models import NavigationError
        rt = self.runtime([Scripted(duck=True), Scripted(duck=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.key("camera"))
        self.assertEqual(self.sent(rt), [("Click", [284, 46])])
        paid = [("购买", [325, 70, 25, 20])]  # 16 px right of and 8 px below the box [261,20,48,42]; 41 px from x 284
        for screens in ([Scripted(duck=True, forbidden=paid)],
                        [Scripted(duck=True), Scripted(duck=True, forbidden=paid)]):
            with self.subTest(frames=len(screens)):
                rt = self.runtime(screens)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    with self.assertRaises(NavigationError) as caught:
                        rt.key("camera")
                self.assertIn("购买", str(caught.exception))
                self.assertEqual(self.sent(rt), [])

    def test_the_tap_carries_the_confirming_frame(self):
        rt = self.runtime([Scripted(duck=True), Scripted(duck=True)])
        sources = []
        original = rt._dispatch_touch
        rt._dispatch_touch = lambda action, fields, generation, source, **rest: (
            sources.append(source), original(action, fields, generation, source, **rest))[1]
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.key("calendar"))
        self.assertIs(sources[0], self.frames[1][0])

    def test_the_quit_guard_cancels_then_decides_again(self):
        rt = self.runtime([Scripted(quit=True, cancel=True, duck=True)] * 2 + [Scripted(duck=True)] * 2)
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.key("calendar"))
        sent = self.sent(rt)
        self.assertEqual(sent[0], ("Click", [494, 480]))  # 取消, never 确认
        self.assertEqual(sent[1], ("Click", tap_point("calendar")))
        self.assertEqual(rt.capture.call_count, 4)

    def test_no_shortcut_is_tapped_under_a_top_banner_on_either_frame(self):
        # Codex sync review round 1, finding 1: a probe emitted Click [797, 40] (奇迹之旅) with the banner up. The
        # banner on the deciding frame refuses at once; on the confirming frame only, the confirmation fails and
        # the next decision (banner still up) refuses. Nothing is sent either way.
        from navigation.models import NavigationError
        banner = Scripted(duck=True, banner=(BANNER_TEXT, [350, 4, 520, 52]))
        for screens in ([banner], [Scripted(duck=True), banner, banner]):
            with self.subTest(frames=len(screens)):
                rt = self.runtime(screens)
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(NavigationError) as caught:
                    rt.key("monthly")
                self.assertIn("横幅", str(caught.exception))
                self.assertIn("没有发送任何输入", str(caught.exception))
                rt.context.run_action_direct.assert_not_called()
                self.assertEqual(rt.capture.call_count, len(screens))

    def test_the_strict_shortcut_tap_stops_under_a_top_banner_on_either_frame(self):
        # pages.tap_shortcut (MonthlyPass, WeeklyFreeGifts): the banner on the deciding or only on the confirming
        # frame stops with that frame, nothing sent; the plain HUD still gets its one tap above 奇迹之旅. The deciding
        # frame's screen says why; the confirming frame is classified only after its refusal (actions.confirm_shortcut
        # decides the tap; the screen read afterwards lets tap_shortcut tell a flicker from another screen).
        banner = Scripted(duck=True, banner=(BANNER_TEXT, [350, 4, 520, 52]))
        for screens, refusing in (([banner], 0), ([Scripted(duck=True), banner], 1)):
            with self.subTest(refusing=refusing):
                rt = self.runtime(screens)
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(pages.FrameMismatch) as caught:
                    pages.tap_shortcut(rt, "monthly")
                rt.context.run_action_direct.assert_not_called()
                self.assertIs(caught.exception.frame, self.frames[refusing][0])
                if refusing:
                    self.assertEqual(caught.exception.screen.kind, "unknown")  # not the HUD: no second decision
                    self.assertIn("横幅", str(caught.exception))
                    self.assertNotIn(BANNER_TEXT, str(caught.exception))
                else:
                    self.assertIn("横幅", caught.exception.screen.reason)
        rt = self.runtime([Scripted(duck=True), Scripted(duck=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(pages.tap_shortcut(rt, "monthly"))
        (name, target), = self.sent(rt)
        self.assertEqual(name, "Click")
        self.assertLessEqual(abs(target[0] - 798), 3)

    def test_a_named_shortcut_is_confirmed_without_reading_the_screen_again(self):
        # Device session 3: the confirming side expired on all three 奇迹之旅 attempts. Runtime.key confirms a shortcut
        # by actions.confirm_shortcut alone (the 重复登录提醒 header, the quit and modal vetoes, the banner OCR, the
        # exposed-control check: 12 calls) plus the guard's full-frame OCR; before, that frame also ran read_screen
        # (8 more, 3 of them the vetoes). The duck still reads the screen.
        for name, screens in (("monthly", [Scripted(duck=True), Scripted(duck=True)]),
                              ("menu", [Scripted(duck=True), Scripted(duck=True)])):
            with self.subTest(name=name):
                rt = self.runtime(screens)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    self.assertTrue(rt.key(name))
                self.assertEqual(len(self.sent(rt)), 1)
                deciding, confirming = (screen.calls for screen in screens)
                self.assertIn(actions.QUIT_TITLE, [node for node, _o in deciding])
                if name == "monthly":
                    self.assertEqual(len(confirming), 13)
                    self.assertFalse(DROPPED & {node for node, _o in confirming})
                    self.assertTrue(VETOES <= {node for node, _o in confirming})
                else:
                    self.assertTrue(READ_SCREEN_HUD <= {node for node, _o in confirming})

    def test_a_named_shortcut_is_never_tapped_through_a_dialog_on_its_confirming_frame(self):
        # Codex refit review round 1: a quit dialog (退出游戏 and 取消 readable) or a modal's close mark on the
        # confirming frame, the shortcut still bright and exposed, the guard clear: not confirmed; the named action
        # decides again (here on the plain HUD) and taps the shortcut once, on a frame without the dialog. The same
        # when one of those checks cannot run.
        for case, dialog, _words in ShortcutConfirmTests.dialogs():
            with self.subTest(case=case), patch.object(device, "_DEVICE_INPUT", self.fresh_device()) as state:
                self.state = state  # each subtest's device input from scratch (its last confirmed UP)
                rt = self.runtime([Scripted(duck=True), dialog, Scripted(duck=True), Scripted(duck=True)])
                sources = []
                original = rt._dispatch_touch
                rt._dispatch_touch = lambda action, fields, generation, source, **rest: (
                    sources.append(source), original(action, fields, generation, source, **rest))[1]
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    self.assertTrue(rt.key("monthly"))
                self.assertEqual(self.sent(rt), [("Click", tap_point("monthly"))])
                self.assertEqual(rt.capture.call_count, 4)
                self.assertEqual(sources, [self.frames[3][0]])  # never the dialog's frame
                self.assertLessEqual({node for node, _o in dialog.calls}, VETOES)  # refused by the vetoes alone

    def test_the_strict_shortcut_tap_stops_on_a_dialog_on_its_confirming_frame(self):
        for case, dialog, _words in ShortcutConfirmTests.dialogs():
            with self.subTest(case=case):
                rt = self.runtime([Scripted(duck=True), dialog])
                with android_run(), patch("android.runtime.active_session", return_value=None), \
                        self.assertRaises(pages.FrameMismatch) as caught:
                    pages.tap_shortcut(rt, "monthly")
                rt.context.run_action_direct.assert_not_called()
                self.assertIs(caught.exception.frame, self.frames[1][0])

    def test_the_confirming_side_is_measured_for_the_lead(self):
        # The runner's performance JSON: "confirm.shortcut" from the confirming capture's request to the dispatch call
        # (shortcuts only, in Runtime.key and pages.tap_shortcut, for attempts that reach that call),
        # "confirm.elapsed" from that request to the dispatch's last check for every tap confirmed against
        # CONFIRM_DEADLINE_S (the duck's too). An attempt refused on its confirming frame adds no sample.
        from android import runtime as runtime_module
        import performance
        quit = Scripted(quit=True, cancel=True, duck=True)
        for helper, name, screens in (("key", "monthly", 2), ("key", "menu", 2), ("strict", "monthly", 2),
                                      ("key", "monthly", [Scripted(duck=True), quit] + [Scripted(duck=True)] * 2)):
            with self.subTest(helper=helper, name=name, refused_first=screens != 2), \
                    patch.object(device, "_DEVICE_INPUT", self.fresh_device()) as state:
                self.state = state
                rt = self.runtime([Scripted(duck=True) for _ in range(screens)] if screens == 2 else screens)
                profile = performance.Performance("test", tempfile.gettempdir())
                token = runtime_module._PROFILE.set(profile)
                try:
                    with android_run(), patch("android.runtime.active_session", return_value=None):
                        self.assertTrue(rt.key(name) if helper == "key" else pages.tap_shortcut(rt, name))
                finally:
                    runtime_module._PROFILE.reset(token)
                stages = profile.snapshot()["stages"]
                self.assertEqual(stages["confirm.elapsed"]["count"], 1)
                self.assertLess(stages["confirm.elapsed"]["max_ms"], actions.CONFIRM_DEADLINE_S * 1000)
                if name == "menu":
                    self.assertNotIn("confirm.shortcut", stages)
                else:
                    self.assertEqual(stages["confirm.shortcut"]["count"], 1)
        # A tap that expires at the dispatch still records its confirm.elapsed (past the deadline); nothing is sent.
        from navigation.models import NavigationError
        self.state = self.fresh_device()
        rt = self.runtime([Scripted(duck=True)] * 6)
        profile = performance.Performance("test", tempfile.gettempdir())
        token = runtime_module._PROFILE.set(profile)
        try:
            with android_run(), patch("android.runtime.active_session", return_value=None), \
                    patch.object(device, "_DEVICE_INPUT", self.state), \
                    patch.object(actions, "CONFIRM_DEADLINE_S", -1.0), self.assertRaises(NavigationError):
                rt.key("calendar")
        finally:
            runtime_module._PROFILE.reset(token)
        rt.context.run_action_direct.assert_not_called()
        self.assertEqual(profile.snapshot()["stages"]["confirm.elapsed"]["count"], rt.TOUCH_KEY_ATTEMPTS)

    def test_telemetry_cannot_push_a_send_past_its_deadline(self):
        # Codex refit review round 1, finding 3: the deadline's clock sample is the last thing before the send, and
        # confirm.elapsed is recorded from it only after the send. A recording that takes 10 s (a fake clock) comes
        # after the dispatch, which happens at or before not_after.
        import time as real_time
        offset, events, deadlines = [0.0], [], []
        clock = lambda: real_time.perf_counter() + offset[0]  # noqa: E731

        def slow_record(name, seconds):
            events.append(("record", name, clock()))
            offset[0] += 10.0
        rt = self.runtime([Scripted(duck=True), Scripted(duck=True)])
        original = rt._dispatch_touch

        def dispatch(action, fields, generation, source, **rest):
            deadlines.append(rest["not_after"])
            return original(action, fields, generation, source, **rest)
        rt._dispatch_touch = dispatch
        rt.context.run_action_direct.side_effect = lambda *a, **k: (
            events.append(("send", None, clock())), SimpleNamespace(success=True))[1]
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.wall_time.monotonic", side_effect=clock), \
                patch("android.runtime.record", side_effect=slow_record):
            self.assertTrue(rt.key("monthly"))
        sends = [at for kind, _name, at in events if kind == "send"]
        self.assertEqual(len(sends), 1)
        self.assertLessEqual(sends[0], deadlines[0])
        elapsed = [index for index, (kind, name, _at) in enumerate(events) if name == "confirm.elapsed"]
        self.assertEqual(len(elapsed), 1)
        self.assertGreater(elapsed[0], events.index(next(e for e in events if e[0] == "send")))

    def test_an_unknown_screen_sends_nothing_and_says_so(self):
        from navigation.models import NavigationError
        rt = self.runtime([Scripted(duck=True, arrow=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(NavigationError) as caught:
            rt.key("menu")
        self.assertIn("没有发送任何输入", str(caught.exception))
        rt.context.run_action_direct.assert_not_called()

    def test_a_guard_tap_already_sent_is_reported(self):
        from navigation.models import NavigationError
        rt = self.runtime([Scripted(quit=True, cancel=True, duck=True)] * 2 + [Scripted(duck=True, arrow=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                self.assertRaises(NavigationError) as caught:
            rt.key("map")
        self.assertIn("已点过 1 次退出确认框的「取消」", str(caught.exception))
        self.assertEqual(len(self.sent(rt)), 1)

    def test_a_focus_loss_while_confirming_means_deciding_again(self):
        rt = self.runtime([Scripted(duck=True)] * 4)
        original = rt.context.run_recognition.side_effect
        lost = []

        def recognize(node, image, override=None):
            if image is self.frames[-1][0] and len(self.frames) == 2 and not lost:
                lost.append(node)
                self.state.observed_loss()  # focus lost while the confirming frame is being recognised
            return original(node, image, override)
        rt.context.run_recognition.side_effect = recognize
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.key("menu"))
        self.assertEqual(rt.capture.call_count, 4)  # decide, confirm (stale), decide, confirm
        self.assertEqual(len(self.sent(rt)), 1)

    def test_a_focus_loss_while_deciding_voids_the_decision(self):
        for name, screens in (("shop", [Scripted(duck=True)] * 4), ("leave", [Scripted(duck=True)] * 2)):
            with self.subTest(name=name):
                rt = self.runtime(screens)
                original = rt.context.run_recognition.side_effect
                lost = []

                def recognize(node, image, override=None, rt=rt, original=original, lost=lost):
                    if len(self.frames) == 1 and not lost:
                        lost.append(node)
                        self.state.observed_loss()  # while the deciding frame is being recognised
                    return original(node, image, override)
                rt.context.run_recognition.side_effect = recognize
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    self.assertTrue(rt.leave_page() if name == "leave" else rt.key(name))
                # The first decision was discarded: a second frame was decided on (and, for shop, confirmed).
                self.assertEqual(rt.capture.call_count, 2 if name == "leave" else 3)
                self.assertEqual(len(self.sent(rt)), 0 if name == "leave" else 1)
                if name == "shop":
                    source = rt.context.run_action_direct.call_args
                    self.assertIsNotNone(source)

    def test_focus_lost_at_dispatch_is_decided_again_within_the_limit(self):
        rt = self.runtime([Scripted(duck=True)] * 4)
        rt._device_target.foreground = Mock(side_effect=[False, True, True, True])
        with android_run(), patch("android.runtime.active_session", return_value=None), \
                patch("android.runtime.wall_time.sleep"):
            self.assertTrue(rt.key("menu"))
        self.assertEqual(len(self.sent(rt)), 1)
        self.assertEqual(rt.capture.call_count, 4)

    def test_leave_page(self):
        rt = self.runtime([Scripted(arrow=True), Scripted(arrow=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.leave_page())
        self.assertEqual(self.sent(rt), [("Click", [56, 41])])
        rt = self.runtime([Scripted(duck=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.leave_page())  # already in the open world
        rt.context.run_action_direct.assert_not_called()
        self.assertEqual(rt.capture.call_count, 1)

    def test_other_named_actions_and_holds_are_refused(self):
        rt = self.runtime([])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            for name in ("jump", "interact", "skip", "exit", "backpack", "Leave", "MENU"):
                with self.subTest(name=name), self.assertRaises(UnsupportedInput):
                    rt.key(name)
            with self.assertRaises(UnsupportedInput):
                rt.hold("forward", 1)
        rt.capture.assert_not_called()
        rt.context.run_action_direct.assert_not_called()


class NoPointerAfterTapTests(FreshAndroidState):
    """Deliberate difference 1 of step P2 (docs/android-p2-method-map.md): the old Runtime called GameUI.unhover()
    after a successful tap (on Android it only answered "not stopped"; upstream's unhover moves a pointer).
    AndroidRuntime settles for 0.1 s and checks the stop instead: no pointer or hover event of any kind follows."""
    runtime, sent, fresh_device = RuntimeKeyTests.runtime, RuntimeKeyTests.sent, RuntimeKeyTests.fresh_device

    def recording_runtime(self, screens):
        from maa.controller import Controller
        rt = self.runtime(screens)
        events = []
        # Every controller method (post_touch_move, post_click, post_swipe, ...) is recorded; none may be called.
        rt.controller = Mock(spec=Controller)
        send = rt.context.run_action_direct

        def dispatched(*args):
            events.append(("send", args[0]))
            return send(*args)
        rt.context.run_action_direct = Mock(side_effect=dispatched)
        reads = rt._device_target.touch_snapshot.side_effect
        rt._device_target.touch_snapshot = Mock(side_effect=lambda *a, **k: (events.append(("read",)), next(reads))[1])
        rt.pause = Mock(side_effect=lambda seconds: (events.append(("pause", seconds)), True)[1])
        return rt, events

    def test_no_pointer_or_hover_event_of_any_kind_follows_a_successful_menu_tap(self):
        rt, events = self.recording_runtime([Scripted(duck=True), Scripted(duck=True)])
        with android_run(), patch("android.runtime.active_session", return_value=None):
            self.assertTrue(rt.key("menu", .35))
        self.assertEqual(self.sent(rt), [("Click", tap_point("menu"))])
        after = events[events.index(("send", "Click")) + 1:]
        # The lift confirmation (device reads), then the 0.1 s settle that replaced unhover, then the action's delay.
        self.assertEqual([e for e in after if e[0] != "read"], [("pause", .1), ("pause", .35)])
        self.assertEqual(rt.controller.method_calls, [])  # no post_touch_move, post_click, ... of any kind
        self.assertFalse(hasattr(rt, "ui"))  # no GameUI: nothing could unhover

    def test_a_stop_during_or_right_after_the_settle_ends_the_tap_as_stopped(self):
        import numpy as np
        for case in ("during the settle", "right after it"):
            with self.subTest(case=case), patch.object(device, "_DEVICE_INPUT", self.fresh_device()) as state:
                self.state = state
                rt, events = self.recording_runtime([])
                frame = np.zeros((720, 1280, 3), np.uint8)
                state.mark(frame, 0, TouchSnapshot("none", 900, 900))

                def settle(seconds, rt=rt, case=case):
                    events.append(("pause", seconds))
                    rt.context.tasker.stopping = True  # the user stops while the tap settles
                    return case == "right after it"
                rt.pause = Mock(side_effect=settle)
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    self.assertFalse(rt.action("Click", target=[100, 200, 40, 20], source_frame=frame, _not_after=LATER))
                self.assertEqual(events[-1], ("pause", .1))
                self.assertEqual(rt.controller.method_calls, [])
                self.assertFalse(state.marker().exists())  # the tap itself was confirmed and released


class InterveningInputTests(FreshAndroidState):
    """Review round 2 of P2, finding 2: an input sent between the deciding and the confirming capture voids the
    deciding frame too (AndroidRuntime._frame_still_valid compares the input count), so the decision is made again
    on two frames that both follow it; the shortcut's abbreviated confirmation never rests on a pre-input HUD."""
    runtime, sent = RuntimeKeyTests.runtime, RuntimeKeyTests.sent

    def test_the_shortcut_is_decided_again_after_an_input_between_its_two_frames(self):
        for helper in ("strict", "named"):
            with self.subTest(helper=helper):
                rt = self.runtime([Scripted(duck=True)] * 4)
                capture = rt.capture.side_effect
                calls = []

                def capture_with_an_input_before_the_second(calls=calls, capture=capture):
                    calls.append(1)
                    if len(calls) == 2:
                        self.state.sent_input()  # e.g. another Runtime's tap completed meanwhile
                    return capture()
                rt.capture.side_effect = capture_with_an_input_before_the_second
                sources = []
                original = rt._dispatch_touch
                rt._dispatch_touch = lambda action, fields, generation, source, **rest: (
                    sources.append(source), original(action, fields, generation, source, **rest))[1]
                with android_run(), patch("android.runtime.active_session", return_value=None):
                    self.assertTrue(pages.tap_shortcut(rt, "monthly") if helper == "strict" else rt.key("monthly"))
                self.assertEqual(rt.capture.call_count, 4)  # the first pair voided, decided again
                self.assertEqual(sources, [self.frames[3][0]])
                self.assertEqual(self.sent(rt), [("Click", tap_point("monthly"))])
                self.state = self.fresh_state(Path(tempfile.mkdtemp()))
                patcher = patch.object(device, "_DEVICE_INPUT", self.state)
                patcher.start()
                self.addCleanup(patcher.stop)


# The exposed-control check of the HUD shortcuts with the real nodes and templates (plan risk 158; page track lead 22,
# 2026-12-05): two HUD top strips (the top 95 rows of game 3.0 frames, no UID there): the dark scenery of
# hud_top_strip_30.png and the light, textured scenery of device slot 1 (21:15, hud_top_strip_light_30.png), where the
# 奇想日历 tap region scored 0.9944 against the old template (the scene shows through the book's left edge) and every
# tap was refused for 40 minutes. The templates now keep only each icon's own opaque pixels. On both strips: the
# clean HUD exposes 商城, 奇迹之旅 and 奇想日历; a 10% darkening, a dialog's dim, a white veil, a reward layer, a bar
# across the icons, an opaque patch on each tap point (white, tan, a red badge, grey), a bar over the upper half of
# each icon and the neighbouring icon's artwork in its place (its label left in place) each refuse.
EXPOSURE_CHECK = r"""
import json, sys
from pathlib import Path
import cv2
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

cv2.setNumThreads(2)
repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import actions

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
strips = {name: crop(file) for name, file in (("dark", "hud_top_strip_30.png"), ("light", "hud_top_strip_light_30.png"))
          if name == sys.argv[2]}  # one strip per child: each child stays under two minutes
layer_title = crop("reward_layer_title.png")  # 「恭喜获得」, device run 1
CENTRE = {"shop": 656, "monthly": 797, "calendar": 938}       # the labels' centres in the row
NEIGHBOUR = {"shop": 727, "monthly": 868, "calendar": 1008}   # 共鸣, 活动大厅, 无限之心
POINT = {"shop": (655, 32), "monthly": (798, 27), "calendar": (926, 33)}  # the tap points on the clean strips
# A patch of the artwork's own colour on the artwork cannot be told from it (商城's white basket, 奇想日历's tan book:
# the tap region scored 0.9998 and 0.9983 with the old templates too): not a cover, left out.
CAMOUFLAGE = {("shop", "white"), ("calendar", "tan")}

def hud(strip):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[0:95] = strip
    return frame

frames = {}
for name, strip in strips.items():
    base = hud(strip).astype(np.float32)
    frames[(name, "clean")] = hud(strip)
    frames[(name, "dimmed 10%")] = (base * 0.9).astype(np.uint8)
    frames[(name, "dialog dim")] = (base * 0.45).astype(np.uint8)
    frames[(name, "white veil")] = (base * 0.75 + 255 * 0.25).astype(np.uint8)
    layer = (base * 0.45).astype(np.uint8)
    layer[140:140 + layer_title.shape[0], 540:540 + layer_title.shape[1]] = layer_title
    frames[(name, "reward layer")] = layer
    frame = hud(strip)
    frame[8:30, 600:1280] = (200, 200, 205)
    frames[(name, "bar across the icons")] = frame
    for action, (px, py) in POINT.items():
        for colour_name, colour in (("white", (240, 242, 245)), ("tan", (150, 190, 225)), ("red", (60, 60, 230)),
                                    ("grey", (200, 200, 205))):
            if (action, colour_name) in CAMOUFLAGE:
                continue
            frame = hud(strip)
            frame[py - 4:py + 4, px - 4:px + 4] = colour
            frames[(name, f"{action} {colour_name} patch")] = frame
        frame = hud(strip)  # only the tap region a little darker: the icon and its brightness still pass
        region = frame[py - 8:py + 8, px - 10:px + 10].astype(np.float32)
        frame[py - 8:py + 8, px - 10:px + 10] = (region * 0.85).astype(np.uint8)
        frames[(name, f"{action} tap region dimmed")] = frame
        cx, nx = CENTRE[action], NEIGHBOUR[action]
        frame = hud(strip)
        frame[4:30, cx - 28:cx + 28] = (200, 200, 205)
        frames[(name, f"{action} half bar")] = frame
        frame = hud(strip)
        frame[0:54, cx - 30:cx + 30] = strip[0:54, nx - 30:nx + 30]
        frames[(name, f"{action} neighbour icon")] = frame
CHECKS = (("要点的位置和图标对不上", "tap"), ("颜色变淡", "tint"), ("标签不在原位", "label"), ("图标不在标签上方", "icon"),
          ("图标被压暗了", "lit"), ("图标框里有不属于", "icon text"), ("标签框里有不属于", "label text"), ("没能完成", "check"))
current, results, windows = {}, {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-exposure-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        out = {}
        for action in POINT:
            # The label window is located once, on the strip's clean frame (the first one judged), and every other
            # condition is judged in that window: locate_shortcut's sliding OCR on every frame took the file past
            # the CI limit (420 s) on the macOS runner.
            if action not in windows:
                found = actions.locate_shortcut(recognize, actions.HUD_SHORTCUTS[action])
                assert found is not None and current["name"][1] == "clean", (action, current["name"])
                windows[action] = found[1]
            target, reason = actions.shortcut_exposed(recognize, action, windows[action])
            out[action] = list(target) if target else next((k for t, k in CHECKS if t in reason), reason)
        results[" / ".join(current["name"])] = out
        return CustomAction.RunResult(success=True)

resource = Resource()
resource.use_cpu()
for bundle in (repo / "resource", repo / "resource_android"):
    assert resource.post_bundle(bundle).wait().succeeded, bundle
action = Judge()
assert resource.register_custom_action("judge", action)
controller = Frame()
assert controller.post_connection().wait().succeeded
tasker = Tasker()
assert tasker.bind(resource, controller)
entry = {"Judge": {"recognition": "DirectHit", "action": "Custom", "custom_action": "judge", "next": []}}
for name, frame in frames.items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=False))
"""
EXPOSURE_POINTS = {"shop": [655, 32], "monthly": [798, 27], "calendar": [926, 33]}
# The check that refuses each condition, per strip and shortcut (every condition refuses the shortcut it covers; a
# per-shortcut cover leaves the other two exposed). The condition names are the child's.
ALL_THREE = {"dimmed 10%": "tap", "dialog dim": "lit", "reward layer": "lit", "bar across the icons": "icon",
             "white veil": {"shop": "tint", "monthly": "tint", "calendar": "tap"}}
SHOP_COVERS = {cover: "icon" for cover in ("tan patch", "red patch", "grey patch", "half bar", "neighbour icon",
                                           "tap region dimmed")}
CALENDAR_COVERS = {"white patch": "icon", "red patch": "icon", "grey patch": "tap", "half bar": "icon",
                   "neighbour icon": "icon", "tap region dimmed": "tap"}


def _refusals(monthly):
    table = {name: (check if isinstance(check, dict) else dict.fromkeys(EXPOSURE_POINTS, check))
             for name, check in ALL_THREE.items()}
    for action, covers in (("shop", SHOP_COVERS), ("monthly", monthly), ("calendar", CALENDAR_COVERS)):
        table.update({f"{action} {cover}": {action: check} for cover, check in covers.items()})
    return table


# 奇迹之旅's white and grey patches fail its tap region on the dark strip and its icon match on the light one.
MONTHLY_COVERS = {"tan patch": "tap", "red patch": "icon", "half bar": "icon", "neighbour icon": "icon",
                  "tap region dimmed": "icon"}
EXPOSURE_REFUSALS = {"dark": _refusals({**MONTHLY_COVERS, "white patch": "tap", "grey patch": "tap"}),
                     "light": _refusals({**MONTHLY_COVERS, "white patch": "icon", "grey patch": "icon"})}


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class ExposureFrameworkTests(unittest.TestCase):
    """The exposed-control check with the real nodes, templates and OCR (both layers) on HUD strips of dark and light
    scenery, in a fresh interpreter (heavy: run it under the machine's heavy-job lock, see the plan doc)."""

    def test_on_dark_scenery(self):
        self.check("dark")

    def test_on_light_textured_scenery(self):
        self.check("light")

    def check(self, strip):
        import subprocess
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw"), "OMP_NUM_THREADS": "2"}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        # -X utf8: the child prints Chinese text, and -I ignores PYTHONUTF8 (Windows consoles default to cp1252).
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 EXPOSURE_CHECK + framework_state.CHILD, str(ROOT), strip],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        clean = outcome.pop(f"{strip} / clean")
        for action, point in EXPOSURE_POINTS.items():
            self.assertIsInstance(clean[action], list, (strip, action, clean[action], state))
            self.assertLessEqual(max(abs(a - b) for a, b in zip(clean[action], point)), 2, (strip, action))
        expected = {f"{strip} / {condition}": {action: refused.get(action, point)
                                               for action, point in EXPOSURE_POINTS.items()}
                    for condition, refused in EXPOSURE_REFUSALS[strip].items()}
        self.assertEqual(outcome, expected, state)


# The camera icon's exposed check with the real nodes, templates and OCR (page track lead 49, 2026-12-10), on the three
# HUD top strips (dark and light 3.0 scenery, the 2.x strip of 2026-12-05; no UID in the top 95 rows): the clean HUD
# exposes it at its lens; a 10% darkening, a dialog's dim, a white veil, a grey bar across it, an opaque patch on the
# lens (white, red, grey), only the tap region a little darker and the neighbouring album icon in its place each refuse.
CAMERA_CHECK = EXPOSURE_CHECK.split("strips = {", 1)[0] + r"""
strips = {name: crop(file) for name, file in (("dark", "hud_top_strip_30.png"), ("light", "hud_top_strip_light_30.png"),
                                             ("2nd", "hud_top_strip_2nd.png"))}
px, py = 284, 46  # the lens: the tap point on the clean strips

def hud(strip):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[0:95] = strip
    return frame

frames = {}
for name, strip in strips.items():
    base = hud(strip).astype(np.float32)
    frames[(name, "clean")] = hud(strip)
    frames[(name, "dimmed 10%")] = (base * 0.9).astype(np.uint8)
    frames[(name, "dialog dim")] = (base * 0.45).astype(np.uint8)
    frames[(name, "white veil")] = (base * 0.75 + 255 * 0.25).astype(np.uint8)
    frame = hud(strip)
    frame[24:40, 250:330] = (200, 200, 205)
    frames[(name, "bar across it")] = frame
    for colour_name, colour in (("white", (240, 242, 245)), ("red", (60, 60, 230)), ("grey", (200, 200, 205))):
        frame = hud(strip)
        frame[py - 4:py + 4, px - 4:px + 4] = colour
        frames[(name, f"{colour_name} patch")] = frame
    frame = hud(strip)
    region = frame[py - 8:py + 8, px - 10:px + 10].astype(np.float32)
    frame[py - 8:py + 8, px - 10:px + 10] = (region * 0.85).astype(np.uint8)
    frames[(name, "tap region dimmed")] = frame
    frame = hud(strip)
    frame[14:68, 255:315] = strip[14:68, 327:387]  # the album icon right of it
    frames[(name, "neighbour icon")] = frame
CHECKS = (("要点的位置和图标对不上", "tap"), ("颜色变淡", "tint"), ("不完整或不在原位", "icon"), ("压暗", "lit"),
          ("框里有不属于", "icon text"), ("没能完成", "check"))
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-camera-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        point, reason = actions.camera_exposed(recognize)
        results[" / ".join(current["name"])] = list(point) if point else next((k for t, k in CHECKS if t in reason),
                                                                               reason)
        return CustomAction.RunResult(success=True)
""" + EXPOSURE_CHECK.split("resource = Resource()", 1)[1].join(["resource = Resource()", ""])
# The check that refuses each condition (the same on every strip): a patch of the lens's own tan is no cover (left out).
CAMERA_REFUSED = {"dimmed 10%": "tap", "dialog dim": "lit", "white veil": "tint", "bar across it": "icon",
                  "white patch": "icon", "red patch": "icon", "grey patch": "tap", "tap region dimmed": "tap",
                  "neighbour icon": "icon"}
CAMERA_REFUSALS = {f"{strip} / {condition}": check for strip in ("dark", "light", "2nd")
                   for condition, check in CAMERA_REFUSED.items()}


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class CameraFrameworkTests(unittest.TestCase):
    """The camera icon's exposed check with the real nodes, templates and OCR, in a fresh interpreter (heavy: run it
    under the machine's heavy-job lock, see the plan doc)."""

    def test_on_three_strips(self):
        import subprocess
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw"), "OMP_NUM_THREADS": "2"}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 CAMERA_CHECK + framework_state.CHILD, str(ROOT)],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        for strip in ("dark", "light", "2nd"):
            clean = outcome.pop(f"{strip} / clean")
            self.assertIsInstance(clean, list, (strip, clean, state))
            self.assertLessEqual(max(abs(a - b) for a, b in zip(clean, (284, 46))), 2, (strip, clean))
        self.assertEqual(outcome, CAMERA_REFUSALS, state)


class ForbiddenWordTests(unittest.TestCase):
    def test_only_lines_of_hud_labels_are_read_again(self):
        from android import pages
        self.assertTrue(pages.hud_label_row("共鸣"))
        self.assertTrue(pages.hud_label_row("共鸣 奇迹之旅活动大厅奇想日历 无限之心 任务"))
        for text in ("解锁悠远颂歌", "购买等级", "¥6", "共鸣商店", "共鸣解锁悠远颂歌", ""):
            self.assertFalse(pages.hud_label_row(text), text)

    def test_a_label_row_whose_last_label_is_cut_counts_only_in_the_band_and_in_order(self):
        """Risk 716: the FORBIDDEN lines of the stop frame of 2026-12-11 16:53 (the 「心」 not read) and of four frames
        that read normally (16:26, 16:32, 16:52, 17:00), as the real recognizer read them; then synthetic lines."""
        from android import pages
        kept = ("共鸣 奇迹之旅活动大厅奇想日历无限之", [708, 64, 324, 19])
        self.assertTrue(pages.hud_label_row(*kept))
        self.assertFalse(pages.hud_label_row(kept[0]))  # without its box: today's verdict
        for box in ([708, 64, 38, 20], [709, 66, 35, 16], [709, 66, 35, 16], [708, 64, 58, 19]):
            self.assertTrue(pages.hud_label_row("共鸣", box))
        band = [708, 64, 324, 19]
        for text in ("共鸣奇迹之旅活动大厅奇想日历无限之", "活动大厅奇想日历无限之心任务设计", "任务设计图换装"):
            self.assertTrue(pages.hud_label_row(text, band), text)
        for text, box in (
                (kept[0], [708, 50, 324, 19]),  # reaching above the band
                (kept[0], [590, 64, 324, 19]),  # reaching left of it
                (kept[0], [708, 64, 600, 19]),  # reaching right of it
                ("奇迹之旅共鸣活动大厅无限之", band),  # out of order
                ("共鸣奇迹之旅奇想日历无限之", band),  # a label skipped
                ("共鸣奇迹之活动大厅奇想日历", band),  # cut in the middle
                ("共鸣奇迹之旅活动大厅奇想日历无", band),  # a cut of one character
                ("共鸣奇迹之旅活动大厅奇想日历无限之心任务设计图换装", band),  # whole: the old rule's (True), not here
                ("奇想日", band),  # only a cut piece
                ("共鸣奇迹之旅活动大厅奇想日历购买", band),  # a danger word after the labels
                ("共鸣奇迹之旅活动大厅奇想日历无限之购买", band),
                ("共鸣奇迹之旅活动大厅奇想日历充值", band)):
            expected = text == "共鸣奇迹之旅活动大厅奇想日历无限之心任务设计图换装"
            self.assertEqual(pages.hud_label_row(text, box), expected, (text, box))
        self.assertFalse(pages.cut_label_row("共鸣奇迹之旅活动大厅奇想日历无限之心任务设计图换装", band))
        self.assertFalse(pages.hud_label_row("共鸣奇迹之旅活动大厅奇想日历限之", band))  # not a prefix of the next
        # A cut piece holding a forbidden word refuses (no label of today's row has one in a proper prefix: a made-up
        # row whose next label starts with 共鸣).
        with patch.object(actions, "HUD_LABEL_ROW", (("商城", 656.5), ("共鸣之间", 727.0))):
            self.assertFalse(pages.cut_label_row("商城共鸣之", band))

    def test_the_calendar_shortcut_passes_the_kept_line_only_with_its_box_in_the_band(self):
        from android import pages
        line = SimpleNamespace(text="共鸣 奇迹之旅活动大厅奇想日历无限之", box=[708, 64, 324, 19])

        def recognize(node, override=None):
            assert node == pages.FORBIDDEN, node
            return SimpleNamespace(hit=True, box=line.box, best_result=line, filtered_results=[line], all_results=[line])
        with patch.object(pages, "locate_word", return_value=[709, 66, 35, 16]):
            self.assertIsNone(pages.forbidden_word_near(recognize, [926, 33]))
            line.box = [708, 50, 324, 19]  # reaching above the band: the whole line counts, as before 716
            self.assertEqual(pages.forbidden_word_near(recognize, [926, 33]), line.text)

if __name__ == "__main__":
    unittest.main()

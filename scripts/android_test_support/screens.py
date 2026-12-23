"""The scripted recogniser of the Android screen tests (moved verbatim from test_android_actions.py): ``Scripted``
answers read_screen's nodes for a HUD, a page, banners and dialogs; ``duplicate`` is the 重复登录提醒 over a screen;
``FrameRt``/``StopRt`` (moved verbatim from there too) serve such frames to the page taps and record the taps."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from android import actions, pages


def hit(box, text=""):
    return SimpleNamespace(hit=True, box=box, best_result=SimpleNamespace(text=text))


MISS = SimpleNamespace(hit=False, box=None, best_result=None)


BANNER_TEXT = "检测到您在该引导停留过长时间，是否跳过该引导？"  # game 3.0's skip-tutorial banner (upstream tutorial.py)


FORBIDDEN = "MaaNikki_Android_Forbidden"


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


def duplicate(**options):
    """The game's 「重复登录提醒」 over a screen (device session 3f: over the dimmed 商城 page), with its ✕ where the modal
    close mark matched on that frame."""
    return Scripted(duplicate=True, **options)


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

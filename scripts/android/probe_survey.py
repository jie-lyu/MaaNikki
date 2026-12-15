"""The checks of particular pages and features behind pagetap/layertap (refactor stage 9 part 3, moved verbatim from
scripts/android/probe.py, which re-exports every name): TapRefused, survey_check and its page checks (like, resonance,
exchange, realm, crown and its icon, dig and back checks, the 一键收获 harvest), the 计划站 checks (prompt, station
label and back, box close, materials, final) and the crown list's close.

Where a new check belongs: a check of one page or feature goes here, its own layers included; what every page shares
(reading a frame's rows, the layer and guard helpers, the UID corner) is in probe_layers.py. This module may import
probe_layers, probe_words, probe_geometry and tool_runtime of the probe's modules; only probe.py and probe_taps.py
import it (scripts/test_android_probe_split.py pins the direction)."""
from __future__ import annotations

from tool_runtime import ROOT, ProbeError
from probe_geometry import (
    _overlap, _point_box, _box_distance, _union, _inside,
)
from probe_words import (
    PARADISE_LABEL, CROWN_LABELS, CROWN_MATCH, CROWN_MATCH_RISE, CROWN_REPORT, CROWN_SUMMIT_TAB, CROWN_AWARD_ICON,
    CROWN_AWARD_CAPTION, CROWN_CAPTION_BELOW, DANGER_CHECKED, RESONANCE_LABEL, EXCHANGE_LABELS, EXCHANGE_SURGE,
    EXCHANGE_SURGE_CLEAR, REALM_GUARD, REALM_COST_LABEL, REALM_COST, REALM_COST_OFFSET, REALM_COST_SIZE,
    REALM_COST_SLACK, REALM_COST_SIZE_SLACK, DIALOG_BUTTON, DIG_HARVEST_ALL, CHOICE_PLACE_TOLERANCE, SURVEY_OCR,
    HARVEST_ICON_FROM_LABEL, HARVEST_ICON_HALF, HARVEST_POINT_REGION, DIG_GUARD, SHOP_GUARD, GUARD_UNCHECKED,
    LOOKBOOK_LIKE,
)
from probe_layers import (
    _android, guard_label, frame_rows, danger_near, near_uid_corner, survey_recognize, _ocr_boxes, own_row,
    _other_word_near,
)


class TapRefused(ProbeError):
    """A guarded tap refused before anything was sent; ``stage`` names the step that refused."""

    def __init__(self, reason: str, stage: str):
        super().__init__(reason)
        self.stage = stage


def survey_check(node: str | None, screen, image, recognize, target, *, back: bool = False,
                 label: str | None = None) -> tuple[str | None, str | None]:
    """``(refusal, guard)`` of the task's own rule for a pagetap target on one frame (``node``, or ``back`` for the back
    arrow), as the task code checks it on both tap frames: a fixed refusal reason, or a guard label (DIG_GUARD,
    SHOP_GUARD, "unchecked") for the task's own guard; (None, None) when clear.

    redeem.OTHER_TAB only on 设置 (titled exactly that) showing 图像 (redeem.image_view, as open_other taps it);
    redeem.ROW_USE only on 其他 with the 兑换码 row whole, its 使用 lined up with its label (redeem.other_view,
    redeem.row_use: a row cut by the list's fade is refused, never swiped here); the 兑换奖励 modal's ✕ only where that
    modal's ✕ matches (redeem.MODAL_CLOSE_BOX, as redeem.foreign tells another popup's close mark) and with no result
    banner (redeem.quiet, as to_hud closes it); dig.MENU_DIG as dig.guarded taps it (dig_guard); DIG_HARVEST_ALL
    by harvest_check (``target``: its label box); a DANGER_CHECKED ``label`` by realm_check. A back arrow: back_check."""
    m = _android()
    redeem, dig = m.redeem, m.dig
    if back:
        return back_check(screen, image, recognize, target)
    if label == m.pages.JIHUA_GO_LABEL and not m.pages.jihua_go_row(screen, label, target):
        return "前往 is not the 素材激化幻境 page's button at its place (risk 717)", None
    if label in CROWN_LABELS:
        return crown_check(recognize, label, target)
    if label in DANGER_CHECKED:
        return realm_check(recognize, label, target)
    if label == RESONANCE_LABEL:
        return resonance_check(screen, target)
    if label in EXCHANGE_LABELS:
        return exchange_check(screen, image, recognize, label, target)
    if label == PARADISE_LABEL and m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    if node == redeem.OTHER_TAB and not redeem.image_view(screen, recognize):
        return "the settings page is not titled exactly so or does not show its image tab", None
    if node == redeem.ROW_USE and not (redeem.other_view(screen, recognize) and redeem.row_use(recognize) is not None):
        return "the redeem-code row is not whole on the other tab (its button not lined up with its label)", None
    if node == m.actions.MODAL_CLOSE:
        if not m.actions._near(target, list(redeem.MODAL_CLOSE_BOX)):
            return "the close mark is not where the redeem modal's is (another popup's?)", None
        if image is None or not redeem.quiet(image):
            return "a result banner shows over the modal (or the frame is missing)", None
    if node == dig.MENU_DIG:
        return dig_guard(recognize, target)
    if node == DIG_HARVEST_ALL:
        return harvest_check(recognize, target)
    if node == CROWN_SUMMIT_TAB:
        return crown_check(recognize, None, target)
    if node == CROWN_AWARD_ICON:
        return crown_icon_check(recognize, target)
    if node == LOOKBOOK_LIKE:
        return like_check(screen, image, recognize, target)
    return None, None


def like_check(screen, image, recognize, target) -> tuple[str | None, str | None]:
    """The like thumb's rule on one frame (see LOOKBOOK_LIKE); fixed reasons only."""
    from android import lookbook
    view, why = lookbook.view_refusal(screen, image, recognize)
    if view is None:
        return why, None
    if view.thumb != lookbook.UNLIKED:
        return "第一张卡已经点过赞（红色拇指），不点", None
    thumb, _why = lookbook.thumb_unliked(image)
    if target is None or thumb is None \
            or any(abs(a - b) > lookbook.NODE_AGREE for a, b in zip(list(target)[:2], thumb[:2])):
        return "the thumb found is not the first card's", None
    return None, None


def like_numbers(rows) -> tuple[list[int], list[int]]:
    """``(votes, counts)`` read on a frame's rows (lookbook.numbers)."""
    from android import lookbook
    return lookbook.numbers(rows)


def resonance_check(screen, target) -> tuple[str | None, str | None]:
    """The 共鸣商店 label's own rule on one frame: the page titled exactly 商城, the label's whole box in the left rail
    and inside shop.TAB_TAP_ZONE (as shop.tab_reachable)."""
    m = _android()
    if not m.pages.is_exactly(screen, m.pages.RESONANCE_SHOP_TITLE):
        return "the page is not titled exactly 商城", None
    box = list(target) if target is not None else None
    if box is None or len(box) != 4 or box[0] < 0 or box[0] + box[2] > m.pages.RESONANCE_SHOP_RIGHT:
        return "the label is not wholly in the left column (x 0-130)", None
    if not m.shop.tab_reachable(box):
        return "the label is outside the left column's tap zone", None
    return None, None


def exchange_check(screen, image, recognize, label, target) -> tuple[str | None, str | None]:
    """A 共鸣商店 page survey label on one frame (see EXCHANGE_LABELS)."""
    m = _android()
    if not m.pages.is_exactly(screen, m.shop.TITLE):
        return "the page is not titled exactly 商城", None
    if image is None or m.shop.tab_state(image, recognize, m.shop.RESONANCE_TAB) != "selected":
        return "共鸣商店 is not the selected tab of the left column (or the frame is missing)", None
    if target is None or not _inside(list(target), EXCHANGE_LABELS[label]):
        return "the label is not where the page shows it", None
    if m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    rows = frame_rows(recognize)
    if not rows:
        return "the whole-frame text check could not run or read nothing", None
    if any(DIALOG_BUTTON.match(text) for text, _box in rows):
        return "a dialog's button is read on the frame (a dialog is open)", None
    x, y, w, h = target
    clear = [x - EXCHANGE_SURGE_CLEAR, y - EXCHANGE_SURGE_CLEAR, w + 2 * EXCHANGE_SURGE_CLEAR,
             h + 2 * EXCHANGE_SURGE_CLEAR]
    if any(EXCHANGE_SURGE.search(text) and _overlap(box, clear) for text, box in rows):
        return None, "SURGE"
    return None, None


def realm_check(recognize, label, target, rows=None) -> tuple[str | None, str | None]:
    """A realm survey label on one frame: no reward layer read (reward_layer.layer_evidence; a check that could not run counts);
    the whole frame's rows read (frame_rows: a read that could not run, or that read no row at all, refuses: these
    pages always show text, so an empty read is a failed one); no dialog button (取消, 确认, 确定 as a whole row) read
    anywhere (a dialog is open over the page); and, as the guard, no REALM_DANGER row within pages.FORBIDDEN_MARGIN of
    ``target`` but the label's own (danger_near)."""
    m = _android()
    if m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    if rows is None:  # ``rows``: frame_rows(boxes=True) already read on this frame by the caller (crown_check)
        rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return "the whole-frame text check could not run", None
    if not rows:
        return "the whole-frame text check read nothing (taken as a failed read)", None
    if any(DIALOG_BUTTON.match(row[0]) for row in rows):
        return "a dialog's button is read on the frame (a dialog is open)", None
    if near_uid_corner(target):
        return "the label lies at the edge of the unread UID corner", None
    if label == REALM_COST_LABEL:
        rows = without_cost_row(rows, target)
    return (None, REALM_GUARD) if danger_near(rows, target, target, label) else (None, None)


def crown_check(recognize, label, target, rows=None) -> tuple[str | None, str | None]:
    """A crown survey label on one frame: realm_check (no reward layer, the whole frame read, no dialog button, the
    UID corner's edge, no REALM_DANGER row within the margin of ``target`` but the label's own), and no row holding
    速报 anywhere (the 巅峰赛速报 layer: the survey stops there, nothing tapped). For 奇迹之冠搭配赛 ``target`` is the
    label's box; the guard covers the label and the tap point above it (crown_aim)."""
    # The whole frame is read once (realm_check takes the rows): a second read pushed the confirming frame past
    # actions.CONFIRM_DEADLINE_S on the device (12-08 19:15, nothing sent).
    if rows is None:
        rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return "the whole-frame text check could not run", None
    if any(CROWN_REPORT.search(row[0]) for row in rows):
        return "a 速报 row is read on the frame (the summit report layer: nothing is tapped)", None
    # No crown label holds a REALM_DANGER word, so the own-row exception (the label's box) is not needed when the
    # guard box is the label and the point above it together.
    return realm_check(recognize, label, crown_aim(target)[1] if label == CROWN_MATCH else target, rows)


def crown_icon_check(recognize, icon) -> tuple[str | None, str | None]:
    """The 赛事嘉奖 icon on one frame: crown_check around the tap point (the icon's centre, crown_icon_aim), and the
    caption 「赛事嘉奖」 read once on the whole frame, its top within CROWN_CAPTION_BELOW px under the icon's bottom and
    its centre within the icon's width."""
    rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return "the whole-frame text check could not run", None
    captions = [row[1] for row in rows if row[0] == CROWN_AWARD_CAPTION]
    x, y, w, h = icon
    if len(captions) != 1 or not (0 <= captions[0][1] - (y + h) <= CROWN_CAPTION_BELOW
                                  and x <= captions[0][0] + captions[0][2] / 2 <= x + w):
        return "the 赛事嘉奖 caption is not read once right under the icon", None
    return crown_check(recognize, None, crown_icon_aim(icon)[0], rows)


def crown_icon_aim(icon) -> tuple[list[int], list[int]]:
    """``(tap box, guard box)`` for the 赛事嘉奖 icon box: its centre pixel, both."""
    x, y, w, h = icon
    point = _point_box((x + (w - 1) // 2, y + (h - 1) // 2))
    return point, point


def crown_aim(label) -> tuple[list[int], list[int]]:
    """``(tap box, guard box)`` for the 奇迹之冠搭配赛 label box: a one-pixel box CROWN_MATCH_RISE px above the label's
    top at its centre (upstream taps the arena above the label), and the label joined with that point."""
    x, y, w, h = label
    point = (x + (w - 1) // 2, max(0, y - CROWN_MATCH_RISE))
    return _point_box(point), _union(label, _point_box(point))


def cost_row_at(row, target) -> bool:
    """Whether ``row`` (text, box, every box) is 快速挑战's own cost label at its place relative to ``target`` (the
    label's box): exactly REALM_COST, every observed box within REALM_COST_SLACK of REALM_COST_OFFSET from the
    label's top-left and of REALM_COST_SIZE within REALM_COST_SIZE_SLACK."""
    text, every = row[0], (row[2] if len(row) > 2 else [row[1]])
    if not REALM_COST.match(text):
        return False
    (dx, dy), (w, h) = REALM_COST_OFFSET, REALM_COST_SIZE
    return all(abs(box[0] - target[0] - dx) <= REALM_COST_SLACK and abs(box[1] - target[1] - dy) <= REALM_COST_SLACK
               and abs(box[2] - w) <= REALM_COST_SIZE_SLACK[0] and abs(box[3] - h) <= REALM_COST_SIZE_SLACK[1]
               for box in every)


def without_cost_row(rows, target) -> list:
    """``rows`` without 快速挑战's own cost label when exactly one row reads as REALM_COST and it is at its place
    (cost_row_at); otherwise ``rows`` unchanged (two cost rows, or one elsewhere, stay and refuse)."""
    costs = [row for row in rows if REALM_COST.match(row[0])]
    if len(costs) != 1 or not cost_row_at(costs[0], target):
        return rows
    return [row for row in rows if row is not costs[0]]


def dig_guard(recognize, target) -> tuple[str | None, str | None]:
    """dig.guarded on one frame: no reward layer read (reward_layer.layer_evidence; a check that could not run counts) and no
    dig.DIG_WORDS label within pages.FORBIDDEN_MARGIN of ``target`` (dig.dig_word_near)."""
    dig = _android().dig
    if _android().reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    found = dig.dig_word_near(recognize, target)
    return (None, "unchecked" if found == GUARD_UNCHECKED else DIG_GUARD) if found else (None, None)


def back_check(screen, image, recognize, target) -> tuple[str | None, str | None]:
    """The task code's rule for the back arrow of the page observed on this frame (its own title, whatever --title
    prefix was given): a 商城-like title (pages.shop_like) needs the shop's price check (pages.shop_arrow_clear, as
    every task's back arrow on such a page); a title starting with 设置 is left only titled exactly 「设置」 on its 其他
    tab (redeem.other_view, as redeem.to_hud); a title starting with 美鸭梨挖掘 only exactly that, with the queue header
    and counter read (dig.dig_ready) and dig_guard, and 美鸭梨 with dig_guard (dig.to_hud on both pages)."""
    m = _android()
    pages, redeem, dig = m.pages, m.redeem, m.dig
    if pages.shop_like(screen.title):
        try:
            if not pages.shop_arrow_clear(image, recognize):
                return "the shop's back arrow is not recognised for its price check", None
        except pages.GuardRefusal:  # a price zone over the arrow, or the price check could not run
            return None, SHOP_GUARD
    if pages.is_page(screen, redeem.SETTINGS) and not redeem.other_view(screen, recognize):
        return "settings is left only titled exactly so on its other tab (the redeem-code row read)", None
    if pages.is_page(screen, dig.DIG):
        if not pages.is_exactly(screen, dig.DIG):
            return "the page's title starts like the dig page's but is not exactly it", None
        if not dig.dig_ready(image, recognize):
            return "the dig page's queue header and counter are not read", None
        return dig_guard(recognize, target)
    if pages.is_exactly(screen, dig.MENU):
        return dig_guard(recognize, target)
    return None, None


def harvest_aim(label) -> tuple[list[int], list[int]]:
    """``(tap box, guard box)`` for the 一键收获 label box: a one-pixel box on the round icon above the label
    (HARVEST_ICON_FROM_LABEL from the label box's bottom-right corner), and the icon's square joined with the label
    box, around which no forbidden or dig word may lie."""
    x, y, w, h = label
    px, py = x + w - HARVEST_ICON_FROM_LABEL[0], y + h - HARVEST_ICON_FROM_LABEL[1]
    half = HARVEST_ICON_HALF
    return _point_box((px, py)), _union(label, [px - half, py - half, 2 * half + 1, 2 * half + 1])


def harvest_check(recognize, label) -> tuple[str | None, str | None]:
    """The 一键收获 button on one frame (``label``: DIG_HARVEST_ALL's box; the caller has checked the page's whole
    title, 美鸭梨挖掘): that label read exactly once; the tap point (harvest_aim) within HARVEST_POINT_REGION; no reward
    layer read (reward_layer.layer_evidence); the queue header read and the counter reading n of 4 with n > 0 (dig.read_count,
    the surveyed four-slot layout); no harvest-like text (dig.HARVEST_LIKE: 确认收获, 再次挖掘, 领取, ...) anywhere but
    the label's own row (own_row; else a modal or another layer is up); and, as the guard, no dig.DIG_WORDS row
    within pages.FORBIDDEN_MARGIN of the button (icon and label) but the label's own row."""
    m = _android()
    dig, pattern = m.dig, SURVEY_OCR[DIG_HARVEST_ALL]["expected"]
    boxes = _ocr_boxes(survey_recognize(recognize, DIG_HARVEST_ALL))
    if not boxes or len(boxes) != 1:
        return "the harvest button's label is not read exactly once", None
    tap, around = harvest_aim(label)
    x0, y0, x1, y1 = HARVEST_POINT_REGION
    if not (x0 <= tap[0] <= x1 and y0 <= tap[1] <= y1):
        return "the harvest button is not where the dig page's is", None
    if m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    counted = dig.read_count(recognize) if m.actions._hit(recognize(dig.QUEUE_HEADER)) else None
    if counted is None:
        return "the dig page's queue header and counter are not read", None
    if counted[1] != len(dig.SLOTS) or counted[0] == 0:
        return "the queue counter does not read a finished or running dig of the four-slot queue", None
    harvest = recognize(dig.HARVEST_LIKE)
    if harvest is None:
        return "the harvest-like text check could not run", None
    if any(not own_row(text, box, pattern, label) for text, box in m.actions._blocks(harvest)):
        return "harvest-like text besides the button's label is read (a modal or another layer?)", None
    return None, _other_word_near(recognize, dig.DIG_WORDS, label, pattern, around)


JIHUA_PROMPT = "打开素材激化台"  # the phone's prompt (survey 17:38; PC upstream reads 素材激化台)


def jihua_prompt(screen, recognize):
    """``(target, refusal, guard)``: the 素材激化 realm's interaction prompt (survey, lead 79): every text row whose
    centre lies in move.PROMPT_COLUMN; exactly one, reading exactly JIHUA_PROMPT; no dialog button on the frame; the
    shared forbidden words around its box."""
    m = _android()
    from android import move
    if screen.kind in ("page", "modal"):
        return None, f"the screen is a {screen.kind}", None
    rows = frame_rows(recognize)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    if any(DIALOG_BUTTON.match(text) for text, _box in rows):
        return None, "a dialog's button is read on the frame", None
    x0, y0, x1, y1 = move.PROMPT_COLUMN
    column = [(text, box) for text, box in rows
              if x0 <= box[0] + box[2] / 2 <= x1 and y0 <= box[1] + box[3] / 2 <= y1]
    if len(column) != 1:
        return None, f"{len(column)} rows in the prompt column (one wanted)", None
    text, box = column[0]
    if text != JIHUA_PROMPT:
        return None, "the prompt is not exactly 打开素材激化台", None
    return list(box), None, guard_label(m.pages.forbidden_word_near(recognize, list(box)))


# The 素材激化 station (survey, lead 79, 17:39): untitled for read_screen (unknown), its own title 「素材激化」 at
# [76,17,92,29]; 选择产物 lists 噗灵, 丝线 and 闪亮泡泡 (upstream's default product). Selecting is no spend.
JIHUA_STATION_TITLE, JIHUA_STATION_TITLE_BOX = "素材激化", (76, 17, 92, 29)
JIHUA_STATION_LABELS = ("闪亮泡泡",)


JIHUA_MATERIALS = {"星荧草": "T_Icon_item_INS0038", "纽扣松果": "T_Icon_item_INS0028", "小绵菊": "T_Icon_item_INS0029"}
JIHUA_GRID = (51, 75, 628, 529)  # upstream AreaJihuaCostSelect's roi
JIHUA_ICON_SCALES, JIHUA_ICON_MIN = (0.39, 0.40, 0.41, 0.42), 0.9


def jihua_icon(image, name):
    """``(score, box)`` of upstream's icon of ``name`` in the grid (masked TM_CCOEFF_NORMED over JIHUA_ICON_SCALES)."""
    import cv2
    import numpy as np
    x, y, w, h = JIHUA_GRID
    roi = image[y:y + h, x:x + w]
    icon = cv2.imread(str(ROOT / "resource" / "image" / "game" / "ui" / (JIHUA_MATERIALS[name] + ".png")),
                      cv2.IMREAD_UNCHANGED)
    best = (-1.0, None)
    for scale in JIHUA_ICON_SCALES:
        small = cv2.resize(icon, None, fx=scale, fy=scale)
        mask = (small[:, :, 3] > 128).astype(np.uint8) * 255
        result = cv2.matchTemplate(roi, small[:, :, :3], cv2.TM_CCOEFF_NORMED, mask=mask)
        result[~np.isfinite(result)] = -1
        _, top, _, at = cv2.minMaxLoc(result)
        if top > best[0]:
            best = (float(top), [at[0] + x, at[1] + y, small.shape[1], small.shape[0]])
    return best


JIHUA_BOX = {"选择材料": (582, 173), "清空": (461, 504), "确认": (740, 505)}
JIHUA_BOX_CLOSE = [948, 173, 24, 24]  # the star-shaped close mark right of the title bar (survey 17:45)


JIHUA_STATION_BACK = [32, 20, 28, 26]  # the arrow left of the title (survey 17:39)


def jihua_station_back(recognize):
    _box, refusal, _guard = jihua_station_label(recognize, None)
    if refusal:
        return None, refusal, None
    rows = frame_rows(recognize)
    if any(t in ("选择材料", "清空", "确认", "最终确认") for t, _b in rows or []):
        return None, "a box is open over the station", None
    return list(JIHUA_STATION_BACK), None, guard_label(_android().pages.forbidden_word_near(recognize,
                                                                                            JIHUA_STATION_BACK))


def jihua_box_close(recognize):
    rows = frame_rows(recognize)
    if not rows:
        return None, "the whole-frame text check could not run", None
    for text, place in JIHUA_BOX.items():
        own = [box for t, box in rows if t == text]
        if len(own) != 1 or abs(own[0][0] - place[0]) > 16 or abs(own[0][1] - place[1]) > 16:
            return None, f"{text} not read once at its place", None
    confirm = [box for t, box in rows if t == "确认"][0]
    if abs(confirm[0] - JIHUA_BOX_CLOSE[0]) < 150 and abs(confirm[1] - JIHUA_BOX_CLOSE[1]) < 150:
        return None, "确认 too close", None
    return list(JIHUA_BOX_CLOSE), None, guard_label(_android().pages.forbidden_word_near(recognize, JIHUA_BOX_CLOSE))


def jihua_material(image, recognize, name):
    """``(target, refusal, guard)``: the grid cell holding ``name``'s icon (score >= JIHUA_ICON_MIN, wholly inside the
    grid), on the station (its title in place, no dialog button)."""
    if image is None:
        return None, "no frame", None
    box, refusal, _guard = jihua_station_label(recognize, None)
    if refusal:
        return None, refusal, None
    score, icon = jihua_icon(image, name)
    if score < JIHUA_ICON_MIN or icon is None:
        return None, f"{name}'s icon not found (best {score:.3f})", None
    gx, gy, gw, gh = JIHUA_GRID
    if icon[1] < gy + 10 or icon[1] + icon[3] > gy + gh - 10:
        return None, "the icon is cut by the grid's edge", None
    return icon, None, guard_label(_android().pages.forbidden_word_near(recognize, icon))


def jihua_final(image, recognize, spec):
    """``(target, refusal, guard)``: the station's 「激化材料」 (the final confirmation) only where the agent's
    jihua.final_ready holds on this frame for the material's cell (its icon) and the owned count read before."""
    jihua = _android().jihua
    name, _sep, count = spec.partition(":")
    if image is None:
        return None, "no frame", None
    rows = frame_rows(recognize, boxes=True)
    if not rows:
        return None, "the whole-frame text check could not run", None
    _score, cell = jihua.icon_cell(image, name)
    if cell is None:
        return None, f"{name}'s icon not found on the grid", None
    if not jihua.final_ready(rows, cell, int(count)):
        return None, "the filled slot is not as read before (jihua.final_ready)", None
    box = list(jihua.FINAL_BOX)
    return box, None, guard_label(_android().pages.forbidden_word_near(recognize, box))


def jihua_station_label(recognize, label):
    """``(target, refusal, guard)`` for a station label (see JIHUA_STATION_LABELS)."""
    m = _android()
    rows = frame_rows(recognize, boxes=True)
    if not rows:
        return None, "the whole-frame text check could not run or read nothing", None
    titles = [row for row in rows if row[0] == JIHUA_STATION_TITLE]
    if len(titles) != 1 or any(abs(a - b) > 16 for a, b in zip(titles[0][1][:2], JIHUA_STATION_TITLE_BOX[:2])):
        return None, "the station's title 素材激化 is not read once at its place", None
    if any(DIALOG_BUTTON.match(row[0]) for row in rows):
        return None, "a dialog's button is read on the frame", None
    if label is None:
        return None, None, None
    own = [row for row in rows if row[0] == label]
    if len(own) != 1:
        return None, f"{label} read {len(own)} times (once wanted)", None
    box = list(own[0][1])
    if danger_near(rows, box, box, label):
        return None, "a danger word is read near the label", None
    return box, None, guard_label(m.pages.forbidden_word_near(recognize, box))


# The 赛事嘉奖 list (12-08 19:19, one frame): a modal titled 「献予胜者的嘉奖」 at [522,143,182,33], 「24/24」 right of
# it, read_screen "unknown". A tap on the blurred background right of the panel (1180,300) did not close it (19:20);
# the x-shaped star at the panel's top-right corner did (19:21: layertap --crown-x).
CROWN_LIST_TITLE, CROWN_LIST_PLACE = "献予胜者的嘉奖", (522, 143, 182, 33)
CROWN_X_CLEAR = 40  # no text row within this many px of the star's centre


# layertap --crown-x: the ×-shaped star at the list panel's top-right corner (12-08 19:20: blank space beside the panel
# did not close it; the star's bright pixels (grey > CROWN_X_BRIGHT) 65 in [1048..1064]x[114..130]), tapped at its
# centre when at least CROWN_X_MIN bright pixels lie in CROWN_X_BOX on the frame.
CROWN_X_POINT, CROWN_X_BOX, CROWN_X_BRIGHT, CROWN_X_MIN = (1064, 130), (1040, 106, 50, 50), 215, 40


def crown_x(screen, image, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """crown_list's checks on the frame (the list's title in place, no text near the star, ...) and the star's bright
    pixels in CROWN_X_BOX."""
    import cv2
    target, refusal, guard = crown_list(screen, recognize, CROWN_X_POINT)
    if refusal:
        return None, refusal, None
    if image is None:
        return None, "the frame is missing", None
    x, y, w, h = CROWN_X_BOX
    grey = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    if int((grey > CROWN_X_BRIGHT).sum()) < CROWN_X_MIN:
        return None, "the star at the panel's corner is not seen", None
    return target, None, guard


def crown_list(screen, recognize, point) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for ``point`` on the 赛事嘉奖 list on one frame: read_screen does not take the
    frame for the HUD, a page, the quit dialog or the 重复登录提醒; no reward layer, no 速报, no dialog button; the
    list's title read exactly once within CHOICE_PLACE_TOLERANCE of CROWN_LIST_PLACE; no text row within
    CROWN_X_CLEAR px of the point. The guard: no shared forbidden word near the point."""
    m = _android()
    a = m.actions
    if screen.kind in ("hud", "page", "quit_dialog", a.DUPLICATE_LOGIN_KIND):
        return None, f"the frame is recognised as a {screen.kind}", None
    if a.duplicate_login(recognize) is not False:
        return None, "the duplicate-login stop screen is read (or its check could not run)", None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    if any(CROWN_REPORT.search(row[0]) or DIALOG_BUTTON.match(row[0]) for row in rows):
        return None, "a 速报 row or a dialog button is read on the frame", None
    titles = [row for row in rows if row[0] == CROWN_LIST_TITLE]
    if len(titles) != 1 or not all(abs(a_ - b_) <= CHOICE_PLACE_TOLERANCE
                                   for box in titles[0][2] for a_, b_ in zip(box, CROWN_LIST_PLACE)):
        return None, "the 赛事嘉奖 list's title is not read once at its place", None
    point = list(point)
    if any(_box_distance(point, box) < CROWN_X_CLEAR for row in rows for box in row[2]):
        return None, "text is read near the blank point", None
    target = _point_box(point)
    return target, None, guard_label(m.pages._forbidden_near(recognize, target))

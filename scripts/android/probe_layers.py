"""The checks every guarded tap shares (refactor stage 9 part 3, moved verbatim from scripts/android/probe.py, which
re-exports every name): the agent's modules the guards read (_android), the forbidden-word guard's label, reading a
frame's text rows outside the UID corner (ocr_rects, frame_rows, in_uid_corner, near_uid_corner), the danger words near
a row, the foreign-layer reading, and the checks of the layers a layertap reaches over a page (the dig choice, the
realm's cancel and overflow dialogs, the sign-in row, the detail close, the photo back, the reward layer's dismiss
points and blank patches).

Where a new check belongs: here only what every page shares (reading a frame's rows, the layer and guard helpers, the
UID corner); a new check of one page or feature, its own layers included (as the 计划站 box and the crown list's close
are), goes into probe_survey.py, which may read this module, never the reverse. The layer checks above came here with
the helpers they share in stage 9 and stay; a helper a survey check and a layer check both need belongs here. Imports
only probe_words, probe_geometry and tool_runtime of the probe's modules (scripts/test_android_probe_split.py pins the
direction)."""
from __future__ import annotations

import re
import sys

from tool_runtime import AGENT, FRAME, ProbeError
from probe_geometry import (
    _point_box, _box_distance, _edges, _same_block,
)
from probe_words import (
    UID_CORNER_X, UID_CORNER_Y, REALM_DANGER, REALM_GUARD, REALM_INERT, REALM_CONFIRM_CLEAR, TRIAL_CANCEL,
    TRIAL_COMMIT, TRIAL_ROWS, TRIAL_TOLERANCE, TRIAL_OTHER, TRIAL_BADGE, TRIAL_COST, TRIAL_COST_PLACE,
    DIG_PAGE_TITLE, BLESS_PAGE_TITLE, MONSTER_PAGE_TITLE, DIG_GATHER_CONFIRM, DIG_AGAIN, DIG_CHOICE_TEXT,
    CHOICE_TITLE_TEXT, CHOICE_TITLE_BOX, CHOICE_CONFIRM_BOX, CHOICE_AGAIN_BOX, CHOICE_PLACE_TOLERANCE,
    SURVEY_OCR_BASE, SURVEY_OCR, CHOICE_ROW_DY, CHOICE_AGAIN_CLEAR, OWN_ROW_EDGE, DISMISS_POINT_TOLERANCE,
    PATCH_HALF, PATCH_CANNY, PATCH_MAX_STD, PATCH_MAX_EDGES, UID_REGIONS, DIG_GUARD, GUARD_UNCHECKED,
)


def _android():
    """The agent's Android modules the guarded taps share with the agent (imported on first use)."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    from types import SimpleNamespace

    from android import (actions, daily, dig, jihua, monthly, pages, photo, realm, redeem, reward_layer, shop, signin,
                         target, touch_point)
    return SimpleNamespace(actions=actions, daily=daily, dig=dig, jihua=jihua, monthly=monthly, pages=pages, photo=photo,
                           realm=realm, redeem=redeem, reward_layer=reward_layer, shop=shop, signin=signin,
                           target=target, touch_point=touch_point)


def guard_label(found) -> str | None:
    """The forbidden-word guard's finding as a fixed label, never the OCR'd line it read: the pattern of
    pages.FORBIDDEN_WORDS that the finding matches, "unchecked" when the guard's OCR could not run, "unnamed" for
    anything else; None when nothing was found."""
    if not found:
        return None
    if found == GUARD_UNCHECKED:
        return "unchecked"
    for word in _android().pages.FORBIDDEN_WORDS.split("|"):
        if re.search(word, found):
            return word
    return "unnamed"


def frame_rows(recognize, boxes: bool = False) -> list | None:
    """Every text row read on the whole frame minus the UID corner (ocr_rects, as find_label reads: the generic text
    OCR with no expected of its own), each ``(text without whitespace, box)`` with the larger box of a row read in two
    overlapping regions (the same text in the same place: another text is another row, even overlapping, so a spaced
    确 认 inside 取消's box is a second row); with ``boxes`` each ``(text, box, every box it was read at)``, for the
    checks that must hold against every observed box (a clearance, a margin). None when a read could not run. The texts
    stay in memory only."""
    actions = _android().actions
    rows = []
    for rect in ocr_rects():
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return None
        for text, box in actions._blocks(result):
            if in_uid_corner(box):
                continue
            same = next((index for index, (seen_text, seen, _all) in enumerate(rows)
                         if seen_text == text and _same_block(seen, box)), None)
            if same is None:
                rows.append((text, box, [box]))
                continue
            seen_text, seen, every = rows[same]
            every.append(box)
            if box[2] * box[3] > seen[2] * seen[3]:
                rows[same] = (text, box, every)
    return rows if boxes else [(text, box) for text, box, _all in rows]


def danger_near(rows, around, own=None, label=None) -> bool:
    """A row within pages.FORBIDDEN_MARGIN of ``around`` holding a REALM_DANGER word, other than ``own`` (the target's
    own row: exactly ``label`` in its own place, own_row) and other than a REALM_INERT row (the refill timer). ``rows``
    may carry every observed box of a row (frame_rows(boxes=True)): each counts."""
    pages = _android().pages
    pattern = None if label is None else "^" + re.escape(label) + "$"
    for row in rows:
        text, every = row[0], (row[2] if len(row) > 2 else [row[1]])
        if not REALM_DANGER.search(text) or REALM_INERT.match(text):
            continue
        for box in every:
            # an icon target (label None) has no own row: every danger row within the margin counts
            if pages._within_margin(box, around) and not (own is not None and pattern is not None
                                                           and own_row(text, box, pattern, own)):
                return True
    return False


def near_uid_corner(box) -> bool:
    """Whether ``box`` lies within pages.FORBIDDEN_MARGIN of the UID corner that is never read: a label there may be
    the readable part of a longer one (「确认取消」 cut to 「取消」), and its surroundings cannot all be checked."""
    margin = _android().pages.FORBIDDEN_MARGIN
    x, y, w, h = box
    return x < UID_CORNER_X + margin and y + h > UID_CORNER_Y - margin


# ---- the dig harvest survey targets (pagetap --node DIG_HARVEST_ALL, layertap --dig-confirm, layertap --reward)

def survey_recognize(recognize, node):
    """``node`` recognised on this frame: a SURVEY_OCR name as SURVEY_OCR_BASE with that entry's roi and expected,
    any other name as the pipeline node it is."""
    if node in SURVEY_OCR:
        return recognize(SURVEY_OCR_BASE, dict(SURVEY_OCR[node]))
    return recognize(node)


def _ocr_boxes(result) -> list | None:
    """The boxes of every row an OCR node read (its filtered results, else its one hit), never their text; None when
    the recognition could not run."""
    if result is None:
        return None
    rows = list(getattr(result, "filtered_results", None) or [])
    if rows:
        return [[int(v) for v in row.box] for row in rows if getattr(row, "box", None) is not None]
    return [[int(v) for v in result.box]] if _android().actions._hit(result) else []


def own_row(text: str, box, pattern: str, own) -> bool:
    """Whether an OCR row is the target's own label: its text (whitespace stripped) is wholly the intended label
    (``pattern``, the target's SURVEY_OCR expected) and its box is the target's ``own`` box (every edge within
    OWN_ROW_EDGE px: a whole-frame read and the target's own read of one label differ by a few px). A merged row
    (「消耗 键收获」) or another word's box over the label is never the target's own."""
    return re.fullmatch(pattern, re.sub(r"\s", "", text)) is not None \
        and all(abs(a - b) <= OWN_ROW_EDGE for a, b in zip(_edges(box), _edges(own)))


def _other_word_near(recognize, node, own, pattern, around) -> str | None:
    """``node`` (an OCR word list, read on the whole frame) as a guard label: DIG_GUARD for a row within
    pages.FORBIDDEN_MARGIN of ``around`` that is not the target's own label (own_row), "unchecked" when the
    recognition could not run; None when clear. The rows' text is compared in memory only."""
    m = _android()
    result = recognize(node)
    if result is None:
        return "unchecked"
    for text, box in m.actions._blocks(result):
        if m.pages._within_margin(box, around) and not own_row(text, box, pattern, own):
            return DIG_GUARD
    return None


def foreign_layer(screen, recognize, *, paid: bool = False, over: str | None = None,
                  read_beneath: bool = True, quit_by_title: bool = False) -> str | None:
    """Why this frame is not a bare layer (the choice modal, the reward layer), or None: read_screen must classify it
    "unknown" (never a page: any page title read refuses, also the dig page's read through a modal's dim, a
    deliberate refusal until the device shows how the modal reads; never the HUD, the quit dialog, the 重复登录提醒
    or the 兑换奖励 modal), and the checks behind that must have run and missed on this frame: the 重复登录提醒
    (actions.duplicate_login), both quit-dialog checks (a 退出游戏 title with its 取消 unread reads "unknown" too),
    the 兑换奖励 modal's title. ``paid``: no shared forbidden word (pages.FORBIDDEN: 购买, 充值, ...) anywhere on the
    frame either, the evidence of a paid screen under or around the labels. ``over``: a page whose whole title is
    exactly this (pages.is_exactly) may be read under the layer too (the modal over its own page); any other page,
    the HUD and the rest still refuse. ``read_beneath=False`` (a dialog that identifies itself, the dig choice): the
    title an "unknown" frame may show through the dim is not read at all. ``quit_by_title`` (a dialog that identifies
    itself and has a 取消 of its own where the quit dialog's is, the 试炼奖励 dialog): the quit dialog counts only by
    its own title (actions.QUIT_TITLE), not by a lone 取消 in its place (actions.QUIT_CANCEL)."""
    m = _android()
    a = m.actions
    beneath = over is not None and screen.kind == "page" and m.pages.is_exactly(screen, over)
    if screen.kind != "unknown" and not beneath:
        return f"the frame is recognised as a {screen.kind} (no layer)"
    if over is not None and read_beneath:
        # An "unknown" frame may still show a readable page title under a dimmed arrow (actions.read_screen returns
        # before reading it): any title read there must be exactly ``over``.
        title = recognize(a.PAGE_TITLE)
        if title is None:
            return "the page title check could not run"
        wanted = re.sub(r"\s", "", over)
        if any(text != wanted for text, _box in a._blocks(title)):  # every row read there, not only the best one
            return "another page's title is read beneath the layer"
    seen = a.duplicate_login(recognize)
    if seen is None:
        return "the duplicate-login check could not run"
    if seen:
        return "the duplicate-login stop screen is read"
    quit_nodes = ((a.QUIT_TITLE, "quit dialog"),) if quit_by_title else \
        ((a.QUIT_TITLE, "quit dialog"), (a.QUIT_CANCEL, "quit dialog"))
    for node, name in (*quit_nodes, (a.REDEEM_TITLE, "redeem modal")):
        result = recognize(node)
        if result is None:
            return f"the {name} check could not run"
        if a._hit(result):
            return f"part of the {name} is read"
    if paid:
        result = recognize(m.pages.FORBIDDEN)
        if result is None:
            return "the forbidden-word check could not run"
        if getattr(result, "hit", False):
            return "a forbidden word is read on the frame (a paid screen?)"
    return None


def _at_place(box, place) -> bool:
    return all(abs(int(a) - int(b)) <= CHOICE_PLACE_TOLERANCE for a, b in zip(box, place))


def dig_choice(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the choice modal's 确认收获 on one frame. The dialog identifies itself
    (orchestrator 12-05 21:57): a bare layer (foreign_layer with the paid-screen check: read as "unknown", or as the
    page titled exactly 美鸭梨挖掘, the 重复登录提醒, quit-dialog and 兑换奖励 checks run and missed, no shared
    forbidden word anywhere; the dimmed title of an "unknown" frame not read); no reward layer
    read; among the whole frame's dialog wording (DIG_CHOICE_TEXT) exactly one row, reading exactly 「挖掘产出」, at
    CHOICE_TITLE_BOX, and no 取消 or 确定 row and no row holding 确认 but 确认收获's own (a second dialog or button row);
    「确认收获」 and 「再次挖掘」 each read exactly once, at CHOICE_CONFIRM_BOX and CHOICE_AGAIN_BOX, their centres
    less than CHOICE_ROW_DY apart vertically, 再次挖掘's box at least CHOICE_AGAIN_CLEAR from the tap point
    (确认收获's centre). The dimmed page beneath is not read. The guard: no shared forbidden word (pages._forbidden_near)
    and no dig.DIG_WORDS row but 确认收获's own (own_row) within pages.FORBIDDEN_MARGIN of 确认收获's box."""
    m = _android()
    foreign = foreign_layer(screen, recognize, paid=True, over=DIG_PAGE_TITLE, read_beneath=False)
    if foreign:
        return None, foreign, None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    found = {}
    for name, node in (("confirm", DIG_GATHER_CONFIRM), ("again", DIG_AGAIN)):
        boxes = _ocr_boxes(survey_recognize(recognize, node))
        if boxes is None:
            return None, f"the {name} button's check could not run", None
        if len(boxes) != 1:
            return None, f"the {name} button is read {len(boxes)} times (the choice modal shows each once)", None
        found[name] = boxes[0]
    confirm, again = found["confirm"], found["again"]
    if not (_at_place(confirm, CHOICE_CONFIRM_BOX) and _at_place(again, CHOICE_AGAIN_BOX)):
        return None, "the confirm and again buttons are not where the choice modal shows them", None
    wording = survey_recognize(recognize, DIG_CHOICE_TEXT)
    if wording is None:
        return None, "the dialog wording check could not run", None
    titles, others = [], 0
    for text, box in m.actions._blocks(wording):
        if text == CHOICE_TITLE_TEXT:
            titles.append(box)
        elif not (text == "确认收获" and _at_place(box, CHOICE_CONFIRM_BOX)):
            others += 1  # 取消, 确定, another 确认 row, a title merged with something else
    if len(titles) != 1 or not _at_place(titles[0], CHOICE_TITLE_BOX):
        return None, "the choice modal's own title is not read once in its place", None
    if others:
        return None, "other dialog wording is read on the frame (a second dialog or button row?)", None
    point = m.touch_point(confirm)
    if abs(point[1] - m.touch_point(again)[1]) >= CHOICE_ROW_DY:
        return None, "the confirm and again buttons are not on one row", None
    if _box_distance(point, again) < CHOICE_AGAIN_CLEAR:
        return None, f"the again button lies within {CHOICE_AGAIN_CLEAR} px of the tap point", None
    guard = guard_label(m.pages._forbidden_near(recognize, confirm)) \
        or _other_word_near(recognize, m.dig.DIG_WORDS, confirm, SURVEY_OCR[DIG_GATHER_CONFIRM]["expected"], confirm)
    return confirm, None, guard


def _trial_at(box, place) -> bool:
    return all(abs(int(v) - int(w)) <= TRIAL_TOLERANCE for v, w in zip(box, place))


def realm_cancel(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the 试炼奖励 dialog's 取消 (the dialog 快速挑战 opens) on one frame. The dialog
    identifies itself: a bare layer, or one over the page titled exactly 祝福闪光幻境 (foreign_layer with the
    paid-screen check, the title beneath, and the quit dialog only by its own title; the 重复登录提醒 first); no reward
    layer read; among all rows read on the whole frame (frame_rows; a failed or empty read refuses) each TRIAL_ROWS
    text exactly once with every box at its place, and no other row holding TRIAL_OTHER wording; 取消 and 注入活跃能量
    on one row (CHOICE_ROW_DY), the tap point (取消's centre) at least REALM_CONFIRM_CLEAR from every box of the commit
    button and of any 「N倍」 badge. The guard: no shared forbidden word and no REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of 取消's box but the dialog's own cost line (exactly TRIAL_COST at TRIAL_COST_PLACE)."""
    m = _android()
    # The same 试炼奖励 dialog opens over 魔物试炼幻境 (lead 76, 2026-12-11 16:30, 攀越: 「消耗40活跃能量，领取奖励1次」).
    # Either page may lie beneath; the dialog's own rows below are the same.
    foreign = foreign_layer(screen, recognize, paid=True, over=BLESS_PAGE_TITLE, quit_by_title=True)
    if foreign:
        foreign = foreign_layer(screen, recognize, paid=True, over=MONSTER_PAGE_TITLE, quit_by_title=True)
    if foreign:
        return None, foreign, None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    if not rows:
        return None, "the whole-frame text check read nothing (taken as a failed read)", None
    found = {}
    for text, place in TRIAL_ROWS.items():
        same = [row for row in rows if row[0] == text]
        if len(same) != 1 or not all(_trial_at(box, place) for box in same[0][2]):
            return None, "the trial dialog's own rows are not each read once in their places", None
        found[text] = same[0]
    own = {id(row) for row in found.values()}
    if any(id(row) not in own and TRIAL_OTHER.search(row[0]) for row in rows):
        return None, "other dialog wording is read on the frame (a second dialog or button row?)", None
    cancel = found[TRIAL_CANCEL][1]
    if any(near_uid_corner(box) for box in found[TRIAL_CANCEL][2]):
        return None, "the cancel button lies at the edge of the unread UID corner", None
    point = m.touch_point(cancel)
    for box in found[TRIAL_COMMIT][2]:
        if abs(point[1] - m.touch_point(box)[1]) >= CHOICE_ROW_DY:
            return None, "the cancel and commit buttons are not on one row", None
        if _box_distance(point, box) < REALM_CONFIRM_CLEAR:
            return None, f"the commit button lies within {REALM_CONFIRM_CLEAR} px of the tap point", None
    for row in rows:
        if TRIAL_BADGE.match(row[0]) and any(_box_distance(point, box) < REALM_CONFIRM_CLEAR for box in row[2]):
            return None, f"a badge lies within {REALM_CONFIRM_CLEAR} px of the tap point", None
    costs = [row for row in rows if TRIAL_COST.match(row[0])]  # skipped only when it is the one cost line, in place
    skip = costs[0] if len(costs) == 1 and all(_trial_at(box, TRIAL_COST_PLACE) for box in costs[0][2]) else None
    guarded = [row for row in rows if row is not skip]
    guard = None
    for box in found[TRIAL_CANCEL][2]:
        guard = guard or guard_label(m.pages._forbidden_near(recognize, box))
        if not guard and danger_near(guarded, box):
            guard = REALM_GUARD
    return cancel, None, guard


def realm_overflow(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the 「祝福闪光数量溢出」 dialog's 取消 (what 注入活跃能量 opened on 12-10 with the
    祝福闪光 over capacity) on one frame, from the product's own recognition (android.realm.overflow_dialog: title,
    capacity line, question, 取消 and 确认 each exactly once at their places and on one row, the tap at least
    TRIAL_CLEAR from 确认, no other dialog wording, stop screen, layer, other close mark or danger word but its own);
    the guard: android.realm.overflow_guard (a forbidden or realm word near 取消). Never 确认, never the ✕."""
    m = _android()
    found = m.realm.overflow_dialog(screen, recognize)
    if found is None:
        return None, "the blessing-overflow dialog is not recognised whole (or a check could not run)", None
    return found.cancel, None, REALM_GUARD if m.realm.overflow_guard(screen, recognize) else None


def signin_row(screen, recognize):
    """``(target, refusal, guard, state)`` for the daily sign-in screen's prompt on one frame, from one
    android.signin.read (the product's own recognition: the state and the box come from the same reading, Codex
    p8-unit7-r2), the forbidden-word guard around the prompt's box; the state is a fixed label (STATES)."""
    m = _android()
    state, box, refusal = m.signin.read(screen, recognize)
    if refusal or state not in m.signin.STATES:
        return None, refusal or "no sign-in state read", None, None
    if near_uid_corner(box):
        return None, "the prompt lies at the edge of the unread UID corner", None, None
    return box, None, guard_label(m.pages._forbidden_near(recognize, box)), state


# The 商品详情 popup's close mark as seen on the phone (2026-12-07 05:25, one frame): ModalClose at [1022,96,36,36]
# (0.97), right of the title 「商品详情」 [581,97,111,34] on its row.
DETAIL_CLOSE_PLACE = (1022, 96, 36, 36)


def detail_close(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the 商品详情 popup's close mark on one frame: read_screen does not take the
    frame for the HUD, the quit dialog or the 重复登录提醒; the 重复登录提醒, the quit dialog (title or 取消), the
    兑换奖励 modal and the reward layer are not read; 「商品详情」 is read exactly once on the whole frame, inside
    shop.DETAIL_PANEL; ModalClose is hit within CHOICE_PLACE_TOLERANCE of DETAIL_CLOSE_PLACE. The guard: no shared
    forbidden word near the close mark."""
    m = _android()
    a = m.actions
    if screen.kind in ("hud", "quit_dialog", a.DUPLICATE_LOGIN_KIND):
        return None, f"the frame is recognised as a {screen.kind}", None
    seen = a.duplicate_login(recognize)
    if seen is not False:
        return None, "the duplicate-login stop screen is read (or its check could not run)", None
    for node, name in ((a.QUIT_TITLE, "quit dialog"), (a.QUIT_CANCEL, "quit dialog"), (a.REDEEM_TITLE, "redeem modal")):
        result = recognize(node)
        if result is None or a._hit(result):
            return None, f"part of the {name} is read (or its check could not run)", None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    rows = m.shop.detail_rows(recognize)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    titles = [box for text, box in rows if text == m.shop.DETAIL_TITLE]
    px, py, pw, ph = m.shop.DETAIL_PANEL
    if len(titles) != 1 or not (px <= titles[0][0] and titles[0][0] + titles[0][2] <= px + pw
                                and py <= titles[0][1] and titles[0][1] + titles[0][3] <= py + ph):
        return None, "the detail popup's title is not read exactly once inside its panel", None
    close = recognize(a.MODAL_CLOSE)
    if close is None or not a._hit(close) or not _at_place(list(close.box), DETAIL_CLOSE_PLACE):
        return None, "the popup's close mark is not at its place", None
    box = list(close.box)
    return box, None, guard_label(m.pages._forbidden_near(recognize, box))


def photo_back(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the back arrow of the camera's page after the shutter (photo.preview_back: an
    untitled frame with the back arrow in place and lit, the labels 趣拼海报, 编辑照片, 投稿 and 留影 each read once in
    place, no dialog, no shared forbidden word). The guard: no shared forbidden word near the arrow. The page's other
    controls (share, rotate, the editors, 投稿, 留影) are never targets."""
    m = _android()
    target, refusal = m.photo.preview_back(screen, recognize)
    if refusal:
        return None, refusal, None
    return target, None, guard_label(m.pages._forbidden_near(recognize, target))


def dismiss_points() -> dict:
    """The tasks' verified dismissal points on the 「恭喜获得」 layer, by task: the only places layertap --reward taps
    (within DISMISS_POINT_TOLERANCE)."""
    m = _android()
    return {"redeem": tuple(m.redeem.DISMISS_POINT), "daily": tuple(m.daily.DISMISS_POINT),
            "monthly": tuple(m.monthly.DISMISS_POINT)}


def reward_point_problem(point) -> str | None:
    """Why ``point`` may not take a layertap --reward tap whatever the frame shows: not within
    DISMISS_POINT_TOLERANCE px of one of the tasks' dismissal points (dismiss_points), outside the frame, or within
    pages.FORBIDDEN_MARGIN of a UID region (UID_REGIONS); None when it may."""
    x, y = point
    if not any(abs(x - px) <= DISMISS_POINT_TOLERANCE and abs(y - py) <= DISMISS_POINT_TOLERANCE
               for px, py in dismiss_points().values()):
        return "--point must be one of the tasks' dismissal points: " + ", ".join(
            f"{x},{y} ({task})" for task, (x, y) in dismiss_points().items())
    if not (0 <= x < FRAME[0] and 0 <= y < FRAME[1]):
        return "--point must lie inside the 1280x720 frame"
    if any(_android().pages._within_margin(region, _point_box(point)) for region in UID_REGIONS):
        return "--point lies in or near a region that shows the UID (the HUD's corner, the menu's profile panel, " \
               "the top-right counter row)"
    return None


def patch_plain(image, point) -> dict:
    """The pixels around ``point`` (a square of 2 * PATCH_HALF + 1, clipped to the frame): ``plain`` when the grey
    levels' standard deviation is at most PATCH_MAX_STD and at most PATCH_MAX_EDGES Canny edge pixels lie in it
    (PATCH_CANNY): no icon, button or text drawn there. ``std``/``edges`` are recorded (numbers, no pixels)."""
    import cv2
    import numpy as np

    if image is None or getattr(image, "ndim", 0) != 3:
        return {"plain": False, "std": None, "edges": None}
    x, y = point
    h, w = image.shape[:2]
    patch = image[max(0, y - PATCH_HALF):min(h, y + PATCH_HALF + 1), max(0, x - PATCH_HALF):min(w, x + PATCH_HALF + 1)]
    grey = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    std = round(float(np.std(grey)), 2)
    edges = int(np.count_nonzero(cv2.Canny(grey, *PATCH_CANNY)))
    return {"plain": std <= PATCH_MAX_STD and edges <= PATCH_MAX_EDGES, "std": std, "edges": edges}


def text_near(recognize, point) -> str | None:
    """Why ``point`` is not blank on this frame: an OCR block (any text, a single character too; read on the whole
    frame minus the UID corner, ocr_rects) within pages.FORBIDDEN_MARGIN of it, or the text check not running. Every
    block's text is dropped, never kept or shown."""
    m = _android()
    for rect in ocr_rects():
        result = recognize(m.actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return "the text check could not run"
        if any(m.pages._within_margin(box, _point_box(point)) for _text, box in m.actions._blocks(result)):
            return "text is read within the guard margin of the point (not blank space)"
    return None


def reward_blank(screen, image, recognize, point) -> tuple[str | None, str | None, dict | None]:
    """``(refusal, guard, patch)`` for a blank tap at ``point`` on the shared 「恭喜获得」 layer, on one frame: a bare
    layer (foreign_layer), the layer as the tasks recognise it (daily.is_reward_layer: no page, HUD, modal or quit
    dialog, the layer's title and hint read), the pixels around the point plain (patch_plain), no OCR block within
    the margin of the point (text_near); the guard: no shared forbidden word and no dig.DIG_WORDS row within
    pages.FORBIDDEN_MARGIN of it."""
    m = _android()
    foreign = foreign_layer(screen, recognize)
    if foreign:
        return foreign, None, None
    if not m.daily.is_reward_layer(screen, recognize):
        return "the shared reward layer is not recognised (its title and hint, nothing else)", None, None
    patch = patch_plain(image, point)
    if not patch["plain"]:
        return "the pixels around the point are not plain (something is drawn there, or no frame)", None, patch
    blank = text_near(recognize, point)
    if blank:
        return blank, None, patch
    found = m.pages._forbidden_near(recognize, _point_box(point))
    if found:
        return None, guard_label(found), patch
    word = m.dig.dig_word_near(recognize, _point_box(point))
    return None, ("unchecked" if word == GUARD_UNCHECKED else DIG_GUARD) if word else None, patch


def ocr_rects(roi=None) -> list[list[int]]:
    """The regions pagetap --text reads: ``roi`` (default the whole 1280x720 frame) clipped to the frame, minus the
    UID corner (x < UID_CORNER_X and y > UID_CORNER_Y). When the roi takes in part of the corner it is read as two
    overlapping rectangles, the part above the corner and the part right of it (full height), so a bottom button row
    right of the corner or a line crossing x = UID_CORNER_X above it is read whole in one of them (find_label counts a
    block read in both once)."""
    x, y, w, h = roi if roi is not None else (0, 0, *FRAME)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(FRAME[0], x + w), min(FRAME[1], y + h)
    if x1 <= x0 or y1 <= y0:
        raise ProbeError("--roi lies outside the 1280x720 frame")
    split = UID_CORNER_Y + 1  # the first row of the corner
    if x0 >= UID_CORNER_X or y1 <= split:
        return [[x0, y0, x1 - x0, y1 - y0]]
    rects = []
    if split > y0:
        rects.append([x0, y0, x1 - x0, split - y0])
    if x1 > UID_CORNER_X:
        rects.append([UID_CORNER_X, y0, x1 - UID_CORNER_X, y1 - y0])
    if not rects:
        raise ProbeError("--roi lies inside the bottom-left UID corner, which is never read")
    return rects


def in_uid_corner(box) -> bool:
    x, y, _w, h = box
    return x < UID_CORNER_X and y + h > UID_CORNER_Y + 1

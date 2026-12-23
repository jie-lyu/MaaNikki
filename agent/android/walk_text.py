"""The walker's HUD text (moved from android.move verbatim): the full-frame OCR node and its score floors, what counts
as text, the quest tracker's name and the quest bar's geometry, the HUD's own text regions, ambient narration, world
labels and pickup notices, the top notice (the 星忆晶树 toast) and its split-off dots, and how adjacent OCR fragments
are grouped. Recognition only: no walker state, nothing that sends input; from android it imports only the leaf
hud_layout (the label row, the UID text's form) (android.move re-exports every name it or its callers read)."""

from __future__ import annotations

import re

from android.hud_layout import HUD_LABEL_ROW, UID_DIGITS, UID_PREFIX


SCREEN_TEXT = "MaaNikki_Android_ScreenText"  # full-frame OCR (android_move.json)
# OCR rows read below these are ignored. On the 492 saved open-world frames (threshold 0.5): rows with CJK or a glyph
# outside the HUD's regions under 0.6 were single characters; ASCII-only rows outside them all read under 0.8 (the
# jump button as 2A1 at 0.79), real text at 0.9-1.0.
TEXT_SCORE = 0.6
ASCII_SCORE = 0.8
# A tap or continue marker, an arrow: never part of the plain HUD. Checked on the raw OCR text, before anything is
# normalised. (◆ is not one: the quest tracker's marker icon reads as ◆ before its distance, 「◆1048米」.)
OVERLAY_GLYPHS = "▼▽▶▷►▲△◀◁★☆→←↑↓…"


def _cjk(text: str) -> int:
    return sum("一" <= ch <= "鿿" for ch in text)


def _alnum(text: str) -> int:
    return sum(ch.isascii() and ch.isalnum() for ch in text)


def _glyph(text: str) -> bool:
    return any(ch in OVERLAY_GLYPHS for ch in text)


def counts_as_text(text: str) -> bool:
    """A row worth judging: an overlay glyph, two CJK characters, or three CJK and ASCII letters/digits together
    (``Lv. 40``); single characters (口, G, K on icons; 2A, 41 on textures) are icon or texture noise."""
    return _glyph(text) or _cjk(text) >= 2 or _cjk(text) + _alnum(text) >= 3


def tracker_name(text: str) -> str:
    """A quest name row as compared between frames: its CJK characters and letters/digits (the leading · and spaces
    dropped), with OCR's one observed flip 呜 → 鸣."""
    return "".join(ch for ch in text if _cjk(ch) or (ch.isascii() and ch.isalnum())).replace("呜", "鸣")


TRACKER_DISTANCE = "#"  # how a distance row appears in Verdict.regions

# The quest bar's own structure (quest_bar), positively recognised: one name line, or a name wrapped onto a second line,
# at the bar's place, and right under the last name line one distance line in the bar's format (digits then 米). Seen
# on game 3.0.1 (12-05, account 2, 「·前往银岸沙滩了解大喵的神秘」 over 「计划」 over 「8791米」..「8943米」, 49 frames):
# first line x0 132-142, y0 228-234, right edge 373-376 (the bar's wrap width); second line x0 130-142, y0 250-251, its
# top 1-4 px above the first line's bottom; distance x0 128-140, its top 0-1 px above the last name line's bottom. On
# 2.11 (one line): name x0 ~140, y0 ~231; distance x0 129-146, its top ~1 px below the name's bottom.
BAR_NAME_X0 = (120, 152)
# A one-row name-only bar's left edge (name_only_tracker): the name's OCR box starts later on a bright, busy
# background (12-06 17:56 by 无界枢纽 in daylight: 153 on the walk's second frame, where the walk had started on
# 144-146; 129 with the bar's icon read in). Wider than BAR_NAME_X0 for this evidence only; the far bar's
# structure (quest_bar, whose name skips the deny list) keeps BAR_NAME_X0.
NAME_ONLY_X0 = (120, 158)
BAR_NAME_Y0 = (222, 242)
BAR_WRAP_RIGHT = (360, 392)  # a wrapped name's first line ends within this (seen 373-376)
BAR_WRAP_X0 = 14  # the second line's left edge within this of the first's
BAR_LINE_GAP = (-8, 6)  # a line's top minus the line above's bottom (seen: wrap -4..-1, distance -1..+1)
BAR_DISTANCE_X0 = (-18, 14)  # the distance line's left edge minus the first name line's (seen -14..+6)
BAR_DISTANCE_FORM = re.compile(r"◆?(\d{1,5})米")
BAR_DISTANCE_RIGHT_MAX = 260  # the distance line's right edge (seen 208-226)
# Every line's height (name lines seen 19-27, distance lines 18-25 over the saved frames' recognised bars; lead 21's
# pass, 2026-12-05): with the left edge, the top, the right edges and the line gaps above, each line is bounded on
# all four sides.
BAR_LINE_H = (14, 32)


# The HUD's own text regions (box centres; x0, y0, x1, y1), from full-frame OCR over the saved open-world frames, each
# with what it may show there; text anywhere else (the icon badges' corner included: nothing was ever read there) is
# judged as overlay text.
HUD_REGIONS = (
    ("labels", (540, 0, 1280, 100)),
    ("tracker", (0, 180, 340, 300)),
    ("hearts", (420, 630, 780, 720)),
    ("uid", (0, 660, 260, 720)),
)
TRACKER_AREA = dict(HUD_REGIONS)["tracker"]
# Ambient narration on the saved frames (「暖暖」 over 「起风了——大喵小心，别被吹跑啦。」, m2-goto1; 「大喵」 over
# 「暖暖，星之铃似乎在闪烁呢！摇动它试试吧？」, phase0/hud-1280x720.png): a known companion's label centred around
# (638, 521) and one line centred around y 570, split by OCR at most into adjacent pieces.
AMBIENT_SPEAKERS = frozenset({"暖暖", "大喵"})
SUBTITLE_BAND = (240, 495, 1040, 600)
LINE_Y = (545, 600)
LABEL_ZONE = (540, 495, 740, 548)
LINE_MERGE_PX = 10
LINE_GAP_PX = 24  # pieces of one line touch or overlap (the saved split: -8 px); choices stand apart
LINE_MAX_CHARS = 26
# A line with any of these is no ambient remark: a tap prompt, dialogue, a quest, an interaction, a reward, combat,
# or an instruction to go somewhere or do something.
NARRATION_DENY = ("点击", "点按", "继续", "跳过", "任务", "对话", "选择", "前往", "交互", "领取", "战斗", "开始", "完成",
                  "获得", "奖励", "解锁", "挑战", "拾取", "查看", "采集", "确认", "取消", "按住", "长按", "滑动",
                  "触摸", "提交", "传送", "进入", "打开", "失败", "胜利", "击败", "教程", "提示", "去", "找", "跟上",
                  "跟着", "过来", "快来", "帮我", "帮忙", "请", "交谈")

# Move review round 1, item 1 (text in the tracker region that is no quest name stops) is narrowed deliberately, and
# only here (the fourth and final form, orchestrator 2026-12-05 21:45; it replaces the 「前往」-only exception): the
# name of a quest bar recognised by its own structure exactly as fitted (quest_bar: the name line or lines at the
# bar's place, directly under them the distance line in the bar's format, every line bounded on all four sides by
# the walk_text BAR_* places, and no other OCR row at any score over the bar's box) whose distance is at least
# QUEST_MIN_DISTANCE_M is quest text, not prompt text: its words are not judged at all (tracker_name_denied). NARRATION_DENY
# holds single characters (找, 去, 请), so most quest names hold one; the guard exists for narration or an instruction
# appearing where the bar is, and such text breaks the structure. The guard's purpose, never walking into a quest's
# trigger, is kept by the distance: for a name with such a word it is read on the deciding frame of every step, never
# under QUEST_MIN_DISTANCE_M, and never changing by more than a step explains (QUEST_DISTANCE_STEP_M; bar_ledger). A
# nearer bar, a bar not of this structure, text at the bar's place outside a recognised bar and anything outside the
# bar are judged by the words as before.
QUEST_MIN_DISTANCE_M = 200


# A world label (a deliberate exception to "text outside the HUD stops", orchestrator 2026-12-06 00:45, fitted on that
# night's frames only): game 3.0 draws a small 「点亮」 over something in the scene on 星海, what it labels not
# established (by 无界枢纽 at (585,271) 31x16 px, read on some frames only; by 星梦群屿·主岛 at (957,209) 29x17 px,
# steady). Exactly that text, one block of at most WORLD_LABEL_MAX px, outside the HUD regions and the prompt column:
# never tapped, it may appear, vanish and move; a gesture or tap whose control lies within the clearance of it does
# not go out (contacts_clear, android.teleport.prompt_clear); two of them, or one with any other text beyond the HUD
# but one ambient remark (classify: that pauses as the remark alone does), stop.
WORLD_LABEL = "点亮"
# Its readings taken as the label: the text and the OCR misreading seen on the device (12-06 18:33 by the 星忆晶树:
# 「直亮」 [941,135,27,14] on one capture of three, 「点亮」 or nothing on the others); same size and place rules.
WORLD_LABEL_READINGS = (WORLD_LABEL, "直亮")
WORLD_LABEL_MAX = (40, 24)  # w, h
# Up to this many world labels on one frame (orchestrator 12-06 18:4x, A: around 无界枢纽 and the 星忆晶树 several
# crystal figures carry one each); every one within the size rule and kept for the contact clearances; more stops.
WORLD_LABELS_MAX = 3


# A pickup notice (12-06 00:56, walking the 星忆晶树 approach: 「星光结晶×1」 [66,508,99,22] at the bottom left, the
# joystick's clearance reaching it): an item's name and its count, in its place, up to PICKUP_MAX rows (stacked). It
# fades by itself; walking pauses while it shows (classify calls such a frame "narration": no gesture goes out with
# text near the joystick), never taps it, and goes on when it is gone; with anything else beyond the HUD but one
# ambient remark or one world label, the frame stops.
# 12-10 05:25 (route 3): three stacked rows at y 508, 543 and 577, the third's bottom at 603 (risk 507)
PICKUP_ZONE = (20, 380, 380, 610)  # x0, y0, x1, y1: the notice row inside entirely
PICKUP_FORM = re.compile(r"[\u4e00-\u9fff·]{2,10}[×xX]\d{1,3}")
PICKUP_MAX = 3
PICKUP_NAME = re.compile(r"[\u4e00-\u9fff·]{2,10}")
PICKUP_COLUMN_PX = 4
PICKUP_PITCH_PX = 34.5  # 12-10: stacked rows at y 508, 543, 577
# Two more rows of the pickup stack (walking lead 54, route 3's frames of 12-10; orchestrator 12-10, decision 2), each
# only at a stack slot (its left edge PICKUP_LEFT, its top within PICKUP_SLOT_PX of PICKUP_SLOTS_Y):
# - the count-change notice 「[icon] 28 → 3」 (05:44:42, read '283' [64,506,78,23], its arrow read as an overlay glyph on
#   the device, which stopped the walk as a tap marker; 05:49 「26 → 1」 read '26' [69,509,24,17]): digits with at most
#   one arrow between two digit groups (COUNT_CHANGE_FORM), COUNT_CHANGE_H high, its right edge at most
#   COUNT_CHANGE_RIGHT; a glyph anywhere else, next to CJK or alone is no such row;
# - the day's cap notice 「今日星光微尘已达上限：100」 (05:49:15, [69,546,208,19], beside a 星光微尘×1 row over the faded
#   HUD): CAP_FORM, its right edge at most CAP_RIGHT.
PICKUP_SLOTS_Y = (508.0, 542.5, 577.0)
PICKUP_SLOT_PX = 4
PICKUP_LEFT = (62, 72)
COUNT_CHANGE_FORM = re.compile(r"\d{1,4}(?:[→►▶>]\d{1,4})?")
COUNT_CHANGE_H = (15, 26)
COUNT_CHANGE_RIGHT = 170
CAP_FORM = re.compile(r"今日[\u4e00-\u9fff]{2,6}已达上限[:：]\d{1,4}")
CAP_RIGHT = 290


def _stack_slot(box, right) -> bool:
    x, y, w, _h = box
    return PICKUP_LEFT[0] <= x <= PICKUP_LEFT[1] and x + w <= right \
        and any(abs(y - slot) <= PICKUP_SLOT_PX for slot in PICKUP_SLOTS_Y)


def pickup_notice(squashed: str, box) -> bool:
    """A row of the pickup stack in the lower left: an item's name and count in PICKUP_ZONE, or at a stack slot the
    count-change notice or the day's cap notice (see PICKUP_SLOTS_Y)."""
    x, y, w, h = box
    if PICKUP_FORM.fullmatch(squashed) and PICKUP_ZONE[0] <= x and PICKUP_ZONE[1] <= y \
            and x + w <= PICKUP_ZONE[2] and y + h <= PICKUP_ZONE[3]:
        return True
    if COUNT_CHANGE_FORM.fullmatch(squashed) and COUNT_CHANGE_H[0] <= h <= COUNT_CHANGE_H[1]:
        return _stack_slot(box, COUNT_CHANGE_RIGHT)
    return bool(CAP_FORM.fullmatch(squashed)) and _stack_slot(box, CAP_RIGHT)


def world_label(squashed: str, box) -> bool:
    return squashed in WORLD_LABEL_READINGS and box[2] <= WORLD_LABEL_MAX[0] and box[3] <= WORLD_LABEL_MAX[1]


def merge_fragments(rows) -> tuple:
    """OCR rows [(text, [x, y, w, h])] as ((x0, y0, x1, y1), text) groups, adjacent ones judged together: rows on one
    line (their boxes' rows overlap) with at most LINE_GAP_PX between them merge into one extent, their texts joined
    left to right (确 + 认 over a button: one group reading 确认)."""
    pieces = sorted(((b[0], b[1], b[0] + b[2], b[1] + b[3]), re.sub(r"\s", "", text))
                    for text, b in rows if len(b) == 4)
    merged = []
    for extent, text in pieces:
        for index, (other, joined) in enumerate(merged):
            if extent[1] < other[3] and other[1] < extent[3] and extent[0] - other[2] <= LINE_GAP_PX \
                    and other[0] - extent[2] <= LINE_GAP_PX:
                merged[index] = ((min(other[0], extent[0]), min(other[1], extent[1]), max(other[2], extent[2]),
                                  max(other[3], extent[3])), joined + text)
                break
        else:
            merged.append((extent, text))
    return tuple(merged)


# The label row's labels and their x centres on the 1280x720 frame: android.actions.HUD_LABEL_ROW, the one place
# the HUD label set is kept (account-specific; extend it there).
LABEL_CENTRES = HUD_LABEL_ROW
LABEL_HALF_CHAR_PX = 9  # half a label character's width: a run spans its labels' centres +- this x their length
LABEL_EDGE_PX = 40  # box edges vs. that span (saved rows: within -33..+30 px)
MIN_LABELS = 7  # labels the full-frame pass must read in place (saved frames: 7-9 of 9, 466 of 492 all 9)


def label_span(text: str, box):
    """``(i, j)``: the indices into LABEL_CENTRES of the first and last label when ``text`` is exactly a contiguous
    run of the fixed labels (spaces aside) whose box lies where those labels are; None otherwise."""
    row = re.sub(r"\s", "", text)
    for i in range(len(LABEL_CENTRES)):
        for j in range(i, len(LABEL_CENTRES)):
            if "".join(label for label, _x in LABEL_CENTRES[i:j + 1]) == row:
                first, last = LABEL_CENTRES[i], LABEL_CENTRES[j]
                lo, hi = first[1] - len(first[0]) * LABEL_HALF_CHAR_PX, last[1] + len(last[0]) * LABEL_HALF_CHAR_PX
                if abs(box[0] - lo) <= LABEL_EDGE_PX and abs(box[0] + box[2] - hi) <= LABEL_EDGE_PX:
                    return i, j
    return None


# The other HUD text regions' exact observed forms (every form read there on the saved frames, threshold 0.5):
# 心誓5 / 心誓5×1 and its hearts (❤ ♡ や ゃ ～, or 3s with an occasional 0 or 8: 33333×1, 心誓530333, 38333);
# the UID by its shape, for any account (android.account.UID_PREFIX: 「UID 」, 「UID-」, misread 「LID」 or 「D」,
# then its digits, also cut short to as few as 3: the walker only judges the layout here, while the account reader
# needs all UID_DIGITS), accepted only in the left-anchored UID slot (android.account.in_slot) and only once
# (account review round 2, finding 7: another UID-shaped block in the corner is foreign text, Rows.foreign_uid), and
# the ping (46ms, 46m, 45mm: PING_FORM, accepted only at PING_PLACE).
HEARTS_FORM = re.compile(r"(?:心?誓5?)?[308❤♡やゃ～]*(?:[×x]1?)?")
UID_FORM = re.compile(rf"{UID_PREFIX}\d{{3,{UID_DIGITS[1]}}}")
TRACKER_DISTANCE_FORM = re.compile(r"◆?\d{1,5}米?")  # 1049米, ◆1048米, 1046 (without 米)


# The top-notification place (orchestrator 12-06 18:4x, B): one example seen, 12-06 18:36 on landing at 无界枢纽 with
# nothing to collect: 「星忆晶树暂无可凝结的星光结晶……」 [444,111,356,30] (the dots not read), centred under the
# shortcut bar. Exactly that notice there is waited through (a pause, never decided on); anything else there stops.
# (Moved from android.move verbatim with risk 558's split dots below.)
TOP_NOTICE_TEXT = "星忆晶树暂无可凝结的星光结晶"
TOP_NOTICE_ZONE = (400, 95, 880, 155)  # x0, y0, x1, y1; centred within 40 px of x 640
TOP_NOTICE_DOTS = "…．.。·"
# Risk 558 (12-14, 11:3x and 12:03): OCR split the notice's trailing 「……」 into a row of its own on its right, on the
# notice's line: notice [444,111,356,30] + dots 「………」 [801,121,29,15]; notice [444,111,361,30] + dots [796,121,34,15].
# One glyph of the notice is its width / 14 (25.4-25.8 px). The dots' left edge was 1 px right of the notice's right
# edge and 9 px inside it; their bottom 5 px above the notice box's bottom, top 10 px below its top; height 0.5 of it.
# Tolerances: left edge within [-0.5, +1] glyph of the notice's right edge; width at most 2.5 glyphs; top not above the
# notice's top, bottom not below it, bottom at most 10 px above it (the dots sit on the notice's baseline); height
# 0.3-0.8 of the notice's.
TOP_DOTS_LEFT_GLYPHS = (-0.5, 1.0)
TOP_DOTS_WIDTH_GLYPHS = 2.5
TOP_DOTS_BASELINE_PX = 10
TOP_DOTS_HEIGHT = (0.3, 0.8)


def top_notice(text, box) -> bool:
    x, y, w, h = box
    x0, y0, x1, y1 = TOP_NOTICE_ZONE
    return re.sub(r"\s", "", str(text)).rstrip(TOP_NOTICE_DOTS) == TOP_NOTICE_TEXT and x0 <= x and y0 <= y \
        and x + w <= x1 and y + h <= y1 and abs(x + w / 2 - 640) <= 40


def notice_dots(text, box, notice_box) -> bool:
    """Whether row (``text``, ``box``) is the top notice's own trailing dots split off by OCR (risk 558): only dot
    characters (TOP_NOTICE_DOTS), inside TOP_NOTICE_ZONE, directly right of the notice at ``notice_box`` on its line
    (TOP_DOTS_* above). Anything else (another character, elsewhere, below, left, a gap) is not."""
    chars = re.sub(r"\s", "", str(text))
    x, y, w, h = box
    nx, ny, nw, nh = notice_box
    glyph = nw / len(TOP_NOTICE_TEXT)
    x0, y0, x1, y1 = TOP_NOTICE_ZONE
    gap = x - (nx + nw)
    return bool(chars) and all(ch in TOP_NOTICE_DOTS for ch in chars) \
        and x0 <= x and y0 <= y and x + w <= x1 and y + h <= y1 \
        and TOP_DOTS_LEFT_GLYPHS[0] * glyph <= gap <= TOP_DOTS_LEFT_GLYPHS[1] * glyph \
        and w <= TOP_DOTS_WIDTH_GLYPHS * glyph \
        and ny <= y and y + h <= ny + nh and ny + nh - (y + h) <= TOP_DOTS_BASELINE_PX \
        and TOP_DOTS_HEIGHT[0] * nh <= h <= TOP_DOTS_HEIGHT[1] * nh


def without_top_notice(outside):
    """``outside`` less its first top notice (top_notice) and, with it, the first row of its own split-off dots
    (notice_dots, risk 558); any further row, a second notice or a second dots row included, stays (and stops the
    frame: classify). Without the notice no dots row is taken away."""
    notice = next((row for row in outside if top_notice(*row)), None)
    dots = next((row for row in outside if row is not notice and notice_dots(*row, notice[1])), None) \
        if notice is not None else None
    return [row for row in outside if row is not notice and row is not dots]

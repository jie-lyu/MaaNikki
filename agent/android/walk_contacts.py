"""The walker's contact clearance (refactor stage 4): what lies on or next to a control a gesture touches.

The interaction-prompt column (where the prompt row lies, its icon and gold line on the pixels: prompt_verdict), the
controls' discs and the clearance around them (clear_of, controls_clear, the joystick's travel), and the HUD's own
readings that a contact may lie on (the control icons' noise, a piece of the UID line). Recognition and geometry only:
no walker state, no input, no clock; imports only the leaf modules screen_size and walk_text, never move or a task.
Also the decision over a frame's fragments (fragments_clear, contacts_clear) with the permanent text's fixed slots
(HUD_SLOTS, BLOCK_PX, under their long comment above PING_FORM with the ping's form and place, PING_FORM, PING_PLACE,
BLOCK_REGIONS, and _inside, which android.account reads too). android.move re-exports every name (the same objects);
the joystick's reach per direction (joystick_reach, which keeps clear of android.minimap's disc) stays in move."""
from __future__ import annotations

import math
import re
import unicodedata

from android.screen_size import DEFAULT_LAYOUT
from android.walk_text import LABEL_CENTRES, LABEL_HALF_CHAR_PX, _cjk


# ---- the interaction-prompt column ----
# The game's interaction prompt (查看, 拾取; an NPC's name and other labels appear in the same place) on the 11 saved
# frames that show one (phase-e-measure m2-rl10 t00-b-hud, t00-b, t01-a, t04-b-hud, t04-b, t05-a; m2-rl10b t14-b-hud,
# t14-b; m4-jump4 t00-b-hud, t00-b; phase-e-walk2's stop frame on_error/...-3bdb0f67.jpg) is always one row at the
# same place: a thin gold line on row 323-324 from x 747-748 to x 995-1023 (one warm run with gaps of up to 6 px
# bridged; it fades out to the right), a white hexagon icon under it (bright low-saturation blob, box x 767-768,
# y 337-338, 23-24 x 19-20 px, 322-343 px, fill 0.70-0.78) and the label right of the icon (full-frame OCR box x0
# 790-794, y0 326-329, height 31-35, right edge 849-852). The column is judged like the HUD's other fixed text
# regions, by position and shape only, never by its words. Every count below has margin around those measurements;
# anything else in the column stops. Over the 630 saved 1280x720 frames (.build/android, without the walk runs) the
# icon and the line are found together on exactly the 10 prompt frames; the line alone on 6 others (sandy paving and
# settings pages), the icon alone on none. OCR's box for the label is stable on the full device frames but depends on
# the surroundings: with the same prompt pasted into other frames (the test composites) the detector also boxed the
# icon and the bar with it (x0 737-793, y0 308-329, height 31-74, right edge up to 984). So the block is judged by
# where it lies (inside the prompt's row, starting no later than the label, centred on the row), the shape by the
# icon and the line on the pixels.
PROMPT_COLUMN = (735, 305, 1030, 385)  # x0, y0, x1, y1: the prompt's row; an OCR row centred here must lie inside it
PROMPT_TEXT_X0_MAX = 800  # the block starts no later than the label (saved: 790-794; with the icon boxed: 737-764)
PROMPT_TEXT_CY = (335, 355)  # its centre y (saved: 343.5-344.5; composites 340-348)
PROMPT_ICON_AREA = (752, 326, 793, 366)  # where the icon is looked for (x0, y0, x1, y1)
PROMPT_ICON_X0, PROMPT_ICON_Y0 = (763, 773), (333, 343)
PROMPT_ICON_W, PROMPT_ICON_H = (22, 25), (18, 21)  # saved: 23-24 x 19-20
PROMPT_ICON_SOLIDITY = 0.92  # contour area / its convex hull's (saved hexagons 0.951-0.971; an L or a ring far less)
PROMPT_ICON_VERTICES = (5, 7)  # corners of its contour simplified to 4 % of its perimeter (saved: 6 on all 11)
PROMPT_ICON_PIXELS = (260, 400)
PROMPT_ICON_FILL = (0.6, 0.9)  # pixels / box area (a hexagon is ~0.75)
PROMPT_LINE_ROWS = (320, 329)  # the gold line's rows (y0, y1)
PROMPT_LINE_X = (740, 1040)
PROMPT_LINE_SPAN = (756, 940)  # one warm run (gaps up to PROMPT_LINE_GAP px bridged) covers at least these x
PROMPT_LINE_GAP = 6
PROMPT_LINE_WARMTH, PROMPT_LINE_RED = 35, 140  # a gold pixel: red - blue above the first, red above the second
# The line is thin: averaged over PROMPT_LINE_SPAN, the brightness (max channel) peaks on its rows in
# PROMPT_LINE_ROWS and stands at least PROMPT_LINE_CONTRAST above the rows 5 px above and below it, and at most
# PROMPT_LINE_MAX_ROWS rows lie within half that contrast of the peak (saved prompts: rows 323-324, 2-3 rows,
# contrast 11.6-107 above and 75-122 below; a 29 px panel header is flat: route review round 3, finding 2).
PROMPT_LINE_MAX_ROWS = 3
PROMPT_LINE_CONTRAST = 6.0
# A gesture contact stays this far from any prompt's extent (on top of the control's own radius).
CONTROL_CLEAR_PX = 40
JUMP_RADIUS_PX = 60  # the jump button's drawn radius around Layout.jump (~55 px on the saved frames)
BELL_RADIUS_PX = 30


def _rect_disk_distance(extent, centre) -> float:
    x0, y0, x1, y1 = extent
    dx, dy = max(x0 - centre[0], 0, centre[0] - x1), max(y0 - centre[1], 0, centre[1] - y1)
    return math.hypot(dx, dy)


def clear_of(extent, centre, radius) -> bool:
    """Whether a prompt's ``extent`` (x0, y0, x1, y1) keeps CONTROL_CLEAR_PX away from a control drawn as a disc of
    ``radius`` around ``centre`` (the same rule as controls_clear; android.teleport's minimap tap and bell)."""
    return _rect_disk_distance(extent, centre) > radius + CONTROL_CLEAR_PX


def controls_clear(extent, *, jump=False, bell=None, layout=DEFAULT_LAYOUT) -> bool:
    """Whether a prompt's ``extent`` (x0, y0, x1, y1) keeps CONTROL_CLEAR_PX away from every control a gesture
    touches: the joystick's whole travel (its centre and every pushed point lie within joystick_travel_px of it), the
    jump button when the step jumps, the bell point when it is pressed."""
    controls = [(layout.joystick, joystick_travel_px(layout))]
    if jump:
        controls.append((layout.jump, JUMP_RADIUS_PX))
    if bell is not None:
        controls.append((tuple(bell), BELL_RADIUS_PX))
    return all(clear_of(extent, centre, radius) for centre, radius in controls)


# The HUD's control icons, where full-frame OCR reads noise on the saved frames (dropped by the noise filters): on the
# jump button's figure 2, 2A1, 245, 2AF, 7, L, 口, 以, 之 and on the gold diamond badge on its rim (m2-fb05) L, 7, 口; on
# the bell Q, A, +, X, 口; on the sprint button's shoe right of the jump button K (move_frames.py --all-frames,
# text_by_a_contact: 175 of the 483 hud/hud_prompt frames before these). A dropped group lying inside one of these
# boxes with at most ICON_NOISE_MAX_CJK CJK character is taken for the icon's own reading; two or more (确认: a button
# over the control) stop, and so does anything elsewhere in a contact's clearance. x0, y0, x1, y1.
HUD_ICONS = {"jump": ((925, 478, 1005, 597), (893, 481, 937, 525)), "bell": ((586, 582, 647, 643),),
             # sprint: the gold ring and figure read '華' [1045,565,1118,643] / '茶' [1026,550,1137,653] (12-10 05:37,
             # route 3, an unstuck jump's clearance): widened from (1050, 565, 1125, 650) by lead 54
             "sprint": ((1020, 545, 1150, 665),),
             # inside the joystick's over-travel clearance (walking lead 39, 149 unmasked pre-flight frames of
             # leads 31-38): the bottom-left strip with the UID row and the ping readout (read as G, Hms, the UID),
             # and the red notification badge above it (read as Q)
             "corner": ((0, 688, 300, 720),), "badge": ((36, 615, 90, 690),),
             # the day/night widget left of the minimap: its sun read as 「O」 [50,157,69,178] at the hub, which refused
             # the minimap tap (12-10 09:12, walking lead 56; the disc spans about x 37-80, y 145-188)
             "daynight": ((36, 144, 84, 192),)}
ICON_NOISE_MAX_CJK = 1
# The corner's and the badge's readings were only ever Latin letters and digits (G, Hms, Q, the UID row): there a
# reading counts as the HUD's only when it is nothing else (ICON_LATIN, no CJK character, no punctuation but the UID
# row's colon), so a dropped CJK glyph a dialogue, a prompt or a notice puts in that corner (a 「跳」, 「继续」's piece)
# still stops (walking lead 40). The day/night widget's likewise (its sun reads 「O」; walking lead 56).
ICON_LATIN_ONLY = ("corner", "badge", "daynight")
ICON_LATIN = re.compile(r"[0-9A-Za-z:：]+")
# Risk 550 (the orchestrator 12-11 21:0x; walking lead 81's record, lead 82's fix): on the controller frames after two
# steered pushes at the hub (12-11 19:12, 19:13) OCR dropped one group, [120,697,170,717], inside the UID line's known
# box, x0, y0, x1, y1 ([0,678,210,42] as x, y, w, h), whose text the corner's Latin-only rule refused (the text is not
# recorded: the logs keep extents only), and contacts_clear refused the next push. A dropped group lying wholly inside
# this box whose text is a piece of a UID line is the HUD's own: non-empty, ASCII only, made of digits, the letters of
# "UID", colons and spaces, with at most UID_LINE_STRAYS other ASCII character (the loading screen's LOADING_UID rule
# of risk 549 is the model). A CJK character, an empty reading, anything else there, or a group reaching out of the
# box is judged as before (the corner's Latin-only rule, then the clearance); prompts, world labels and the
# classifier's rows there are not affected.
UID_LINE_BOX = (0, 678, 210, 720)
UID_LINE_CHARS = "UID:："
UID_LINE_STRAYS = 1
# Risk 562 (the orchestrator 12-14 18:33; walking lead 136's wait records): on dark ground at night the ping's line
# reads with its wifi icon as one leading "@" (PING_ICON; page risk 733 saw the same at x 120-170), which neither the
# corner's Latin-only rule nor the UID line's (550) takes, so the walker waited on every such frame (13 of 13 recorded
# joystick text frames on 12-14: that one group, [120,697,170,717], corner luminance 46-51). For the joystick's
# clearance only (fragments_clear's ``ping_icon``, which contacts_clear sets for the joystick's disc and nothing else:
# a tap target's guard never takes it) one such group per frame is the HUD's own: its box wholly at PING_PLACE (the
# block layout's test) and its NFKC text, whitespace removed, exactly PING_ICON then a full PING_FORM. Two of them on
# a frame, any other leading glyph, a letter among the digits, or a box reaching out of the place: judged as before.
PING_ICON = "@"

# ---- the joystick's reach ----
# Over-travel (the orchestrator's decision of 2026-12-07 21:1x after walking lead 39's experiment O): the S ramp ends
# at JOYSTICK_REACH x the ring's radius, not at the ring, for walking and floating, so that an origin the game takes
# somewhere along the ramp still leaves full deflection (six floats at 1.8 x landed 9.31-9.88 u, the eleven at the ring
# 6.96-9.88 u, five under 8.5). A direction whose end point would leave the screen (REACH_EDGE_PX inside it) or come
# within CONTROL_CLEAR_PX of another control (the jump button's disc, the bell's and the sprint button's boxes, the
# minimap) uses the largest reach (in REACH_STEP steps) that does not, never less than the ring itself; every step
# logs its reach. With the default layout every direction gets the full reach: the end points lie on x 81-343,
# y 441-703, open ground except the bottom-left corner's text (the UID row, y 640-720), on which a held contact's
# move lands for pushes downwards as the ring's own edge already did (a move of a held contact is the joystick's,
# never a tap). The clearance rule's joystick disc is the whole travel (joystick_travel_px).
JOYSTICK_REACH = 1.8


def joystick_travel_px(layout=DEFAULT_LAYOUT) -> float:
    """The joystick contact's farthest point from the centre: the clearance rule's joystick disc."""
    return layout.ring * JOYSTICK_REACH


def _within(extent, area) -> bool:
    return area[0] <= extent[0] and area[1] <= extent[1] and extent[2] <= area[2] and extent[3] <= area[3]


def icon_reading(extent, text) -> bool:
    """A dropped group that is a HUD icon's own reading: inside one of HUD_ICONS' boxes, at most ICON_NOISE_MAX_CJK
    CJK character; in the bottom-left corner's and the badge's boxes (ICON_LATIN_ONLY) Latin letters and digits only
    (ICON_LATIN)."""
    for name, boxes in HUD_ICONS.items():
        if not any(_within(extent, box) for box in boxes):
            continue
        if name in ICON_LATIN_ONLY:
            if ICON_LATIN.fullmatch(text.replace(" ", "")):
                return True
        elif _cjk(text) <= ICON_NOISE_MAX_CJK:
            return True
    return False


def uid_line_piece(extent, text) -> bool:
    """Risk 550: a dropped group wholly inside UID_LINE_BOX reading a piece of the UID line (see UID_LINE_BOX)."""
    if not _within(extent, UID_LINE_BOX):
        return False
    text = text.replace(" ", "")
    if not text:
        return False
    if not all("!" <= ch <= "~" or ch == "：" for ch in text):  # ASCII only (and the full-width colon)
        return False
    strays = sum(1 for ch in text if not ("0" <= ch <= "9" or ch in UID_LINE_CHARS))
    return strays <= UID_LINE_STRAYS


def _usable(frame) -> bool:
    shape = getattr(frame, "shape", None)
    return shape is not None and tuple(shape) == (720, 1280, 3)


def prompt_icon(frame):
    """The prompt's hexagon icon on ``frame``: (x, y, w, h) of the one bright low-saturation blob in
    PROMPT_ICON_AREA with the measured position, size, pixel count and fill; None without exactly one."""
    import cv2
    import numpy as np
    if not _usable(frame):
        return None
    x0, y0, x1, y1 = PROMPT_ICON_AREA
    hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mask = ((hsv[..., 2] >= 200) & (hsv[..., 1] <= 60)).astype(np.uint8)
    _count, labels, stats, _centroids = cv2.connectedComponentsWithStats(mask)
    found = []
    for index, (x, y, w, h, pixels) in enumerate(stats[1:], 1):
        x, y = int(x) + x0, int(y) + y0
        if PROMPT_ICON_X0[0] <= x <= PROMPT_ICON_X0[1] and PROMPT_ICON_Y0[0] <= y <= PROMPT_ICON_Y0[1] \
                and PROMPT_ICON_W[0] <= w <= PROMPT_ICON_W[1] and PROMPT_ICON_H[0] <= h <= PROMPT_ICON_H[1] \
                and PROMPT_ICON_PIXELS[0] <= pixels <= PROMPT_ICON_PIXELS[1] \
                and PROMPT_ICON_FILL[0] <= pixels / (w * h) <= PROMPT_ICON_FILL[1] \
                and _hexagon((labels == index).astype(np.uint8)):
            found.append((x, y, int(w), int(h)))
    return found[0] if len(found) == 1 else None


def _hexagon(mask) -> bool:
    """The blob's outer contour is convex and hexagon-like: solidity at least PROMPT_ICON_SOLIDITY and
    PROMPT_ICON_VERTICES corners (route review round 3, finding 2: a white L passed size and fill)."""
    import cv2
    contours, _hierarchy = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) != 1:
        return False
    contour = contours[0]
    hull = cv2.contourArea(cv2.convexHull(contour))
    if hull <= 0 or cv2.contourArea(contour) / hull < PROMPT_ICON_SOLIDITY:
        return False
    corners = len(cv2.approxPolyDP(contour, 0.04 * cv2.arcLength(contour, True), True))
    return PROMPT_ICON_VERTICES[0] <= corners <= PROMPT_ICON_VERTICES[1]


def prompt_line(frame):
    """The prompt's gold line on ``frame``: (x, y, length) of the longest warm run (gaps up to PROMPT_LINE_GAP px
    bridged) over PROMPT_LINE_ROWS, when it covers PROMPT_LINE_SPAN (a warm background may extend it; the icon and
    the label are checked separately); else None."""
    import numpy as np
    if not _usable(frame):
        return None
    patch = frame[PROMPT_LINE_ROWS[0]:PROMPT_LINE_ROWS[1], PROMPT_LINE_X[0]:PROMPT_LINE_X[1]].astype(int)
    gold = ((patch[..., 2] - patch[..., 0]) > PROMPT_LINE_WARMTH) & (patch[..., 2] > PROMPT_LINE_RED)
    best = None
    for row, line in enumerate(gold):
        xs = np.flatnonzero(line)
        if not len(xs):
            continue
        for run in np.split(xs, np.flatnonzero(np.diff(xs) > PROMPT_LINE_GAP + 1) + 1):
            length = int(run[-1] - run[0] + 1)
            if best is None or length > best[2]:
                best = (int(run[0]) + PROMPT_LINE_X[0], row + PROMPT_LINE_ROWS[0], length)
    if best is None or best[0] > PROMPT_LINE_SPAN[0] or best[0] + best[2] - 1 < PROMPT_LINE_SPAN[1]:
        return None
    return best if line_thin(frame) else None


def line_thin(frame) -> bool:
    """The gold line's thickness (see PROMPT_LINE_MAX_ROWS): a thin bright ridge in PROMPT_LINE_ROWS."""
    import numpy as np
    top = PROMPT_LINE_ROWS[0] - 10
    profile = frame[top:PROMPT_LINE_ROWS[1] + 10, PROMPT_LINE_SPAN[0]:PROMPT_LINE_SPAN[1] + 1].max(axis=2) \
        .astype(float).mean(axis=1)
    peak = 10 + int(np.argmax(profile[10:10 + PROMPT_LINE_ROWS[1] - PROMPT_LINE_ROWS[0]]))
    side = min(profile[peak] - profile[peak - 5], profile[peak] - profile[peak + 5])
    if side < PROMPT_LINE_CONTRAST:
        return False
    floor = profile[peak] - side / 2
    rows, y = 1, peak - 1
    while y >= 0 and profile[y] >= floor:
        rows, y = rows + 1, y - 1
    y = peak + 1
    while y < len(profile) and profile[y] >= floor:
        rows, y = rows + 1, y + 1
    return rows <= PROMPT_LINE_MAX_ROWS


def prompt_verdict(column, frame):
    """(why, extents) for the OCR rows centred in PROMPT_COLUMN (``column``: [(text, box)], at least one): why is ""
    when they are one interaction prompt with the shape seen on the saved frames (one block inside the row, starting
    no later than the label and centred on the row; the hexagon icon and the gold line on ``frame``), else a fixed
    Chinese text; extents: that prompt's (x0, y0, x1, y1). Its words are never looked at."""
    if not _usable(frame):
        return "交互提示的位置上有文字，但没有画面可以核对它的形状", ()
    if len(column) != 1:
        return "交互提示的位置上有不止一行文字（没见过的形状）", ()
    _text, (x, y, w, h) = column[0]
    x0, y0, x1, y1 = PROMPT_COLUMN
    if not (x0 <= x and y0 <= y and x + w <= x1 and y + h <= y1 and x <= PROMPT_TEXT_X0_MAX
            and PROMPT_TEXT_CY[0] <= y + h / 2 <= PROMPT_TEXT_CY[1]):
        return "交互提示的位置上有文字，但位置或大小和见过的交互提示不一样", ()
    icon, line = prompt_icon(frame), prompt_line(frame)
    if icon is None or line is None:
        return "交互提示的位置上有文字，但没有交互提示的图标和横线（没见过的形状）", ()
    extent = (min(icon[0], line[0], x), min(icon[1], line[1], y), max(x + w, line[0] + line[2]),
              max(icon[1] + icon[3], y + h))
    return "", (extent,)


def in_hearts_slot(extent) -> bool:
    """A dropped piece of the 心誓 bar: in its fixed slot (HUD_SLOTS' hearts row, centre within BLOCK_PX of it); on
    the saved frames OCR drops 3, 33, 333 and ×1 there, next to the bell's clearance."""
    _region, x0, x1, cy, _ping = next(slot for slot in HUD_SLOTS if slot[0] == "hearts")
    return x0 <= extent[0] and extent[2] <= x1 and abs((extent[1] + extent[3]) / 2 - cy) <= BLOCK_PX


def ping_icon_piece(extent, text) -> bool:
    """Risk 562: a dropped group (x0, y0, x1, y1) wholly at PING_PLACE reading exactly PING_ICON + PING_FORM."""
    normal = "".join(unicodedata.normalize("NFKC", str(text or "")).split())
    if not normal.isascii() or not normal.startswith(PING_ICON) or not PING_FORM.fullmatch(normal[len(PING_ICON):]):
        return False  # ASCII after NFKC: \d alone would take Arabic-Indic digits
    return extent[0] < extent[2] and extent[1] < extent[3] and extent[0] >= PING_PLACE[0] \
        and extent[2] <= PING_PLACE[1] and PING_PLACE[2] <= (extent[1] + extent[3]) / 2 <= PING_PLACE[3]


def fragments_clear(fragments, controls, *, ping_icon=False) -> bool:
    """Whether no dropped text group (Observation.fragments: (extent, text)) lies within CONTROL_CLEAR_PX of a
    control in ``controls`` ((centre, radius)), except the 心誓 bar's own pieces (in_hearts_slot) and the HUD icons'
    own readings (icon_reading) and a piece of the UID line wholly inside its box (uid_line_piece, risk 550); with
    ``ping_icon`` (the joystick's disc only) also the frame's one icon-form ping (ping_icon_piece, risk 562)."""
    fragments = list(fragments)
    pings = [i for i, (extent, text) in enumerate(fragments) if ping_icon and ping_icon_piece(extent, text)]
    for i, (extent, text) in enumerate(fragments):
        if in_hearts_slot(extent) or icon_reading(extent, text) or uid_line_piece(extent, text):  # risk 550
            continue
        if pings == [i]:  # risk 562: exactly one on the frame
            continue
        if not all(clear_of(extent, centre, radius) for centre, radius in controls):
            return False
    return True


def contacts_clear(obs, *, jump=False, bell=None, layout=DEFAULT_LAYOUT) -> bool:
    """Whether nothing on ``obs`` lies on or next to a control the gesture touches (controls_clear): no interaction
    prompt (Observation.prompts), and no text the noise filters dropped (Observation.fragments: single characters
    and low-score rows, adjacent ones judged together; route review round 3, finding 2: 「确」「认」 over the jump
    button were dropped one by one) beyond the HUD's own readings there (fragments_clear)."""
    controls = []
    if jump:
        controls.append((layout.jump, JUMP_RADIUS_PX))
    if bell is not None:
        controls.append((tuple(bell), BELL_RADIUS_PX))
    fragments = tuple(getattr(obs, "fragments", ()) or ())  # judged twice: never a one-shot iterator
    return all(controls_clear(extent, jump=jump, bell=bell, layout=layout)
               for extent in (*obs.prompts, *getattr(obs, "world_labels", ()))) \
        and fragments_clear(fragments, [(layout.joystick, joystick_travel_px(layout))], ping_icon=True) \
        and fragments_clear(fragments, controls)  # risk 562: the icon-form ping only for the joystick's disc


def _inside(box, region) -> bool:
    x, y, w, h = box
    cx, cy = x + w / 2, y + h / 2
    return region[0] <= cx < region[2] and region[1] <= cy < region[3]


# Every frame's permanent-HUD text blocks must lie where the walk's first frame had a block, or in that region's own
# fixed slot (HUD_SLOTS: each label's place, the 心誓 bar, the UID text): each overlaps one of those in the same region
# (x ranges sharing at least a pixel, centres within BLOCK_PX vertically). The ping in the UID corner, read on only
# some frames, may appear at its place (PING_PLACE) in its observed forms only (46ms, 47m, 45mm). Any other block
# stops the walk. Why the slots and not the first frame's blocks alone: one frame reads the permanent text
# incompletely (a label, the 心誓 bar's ×1, the ping missing), and on the saved sequences (397 frames after their
# run's first clean one) the first frame's blocks alone stopped 23 clean frames, with the label and 心誓 slots 10
# (all pings read as 47m or 45mm), with the observed ping forms too 0.
PING_FORM = re.compile(r"\d{1,4}m{1,2}s?")
PING_PLACE = (110, 192, 700, 716)  # its box's left edge >= 110, right edge <= 192, centre y 700-716 (saved: 118-184)
BLOCK_REGIONS = ("labels", "hearts", "uid")  # the regions whose block layout a misread frame must keep
# The permanent-HUD block tolerance: see the block-layout comment above PING_FORM.
BLOCK_PX = 12


def _slots():
    labels = tuple(("labels", x - len(label) * LABEL_HALF_CHAR_PX - BLOCK_PX, x + len(label) * LABEL_HALF_CHAR_PX
                    + BLOCK_PX, 73.5, False) for label, x in LABEL_CENTRES)
    return labels + (("hearts", 500, 735, 679.0, False), ("uid", 0, 92, 708.0, False))


HUD_SLOTS = _slots()  # (region, x0, x1, cy, False): where the permanent text always is on the saved frames

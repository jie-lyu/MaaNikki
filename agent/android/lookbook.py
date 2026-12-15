"""星绘图册 on the Android client: the like (D; the maintainer approved one like on 2026-12-09, the orchestrator set
its bounds on 2026-12-10; page track leads 53 and 55).

The thumb's judgement, ``thumb_unliked``: the like thumb at the top right of the first card of the first screen, as
it shows on a card not liked yet. The thumb is translucent: a dark glyph laid over the card's photo, so its colours
follow the photo (12-10 06:41 dark blue on a dark photo, 07:09 grey on a light one; a template cut from one frame's
colours scored 0.83 on the other). What stays is how it darkens what lies under it: on log luminance the glyph is
a fixed amount darker than a ring around it (an offset that a correlation coefficient ignores), by about the same
factor on each colour channel (a grey veil keeps the photo's hue). So the thumb is told by
- the shape: the normalised correlation of log luminance with GLYPH (inside dark, ring light, the gap between the
  cuff and the palm light) at least SHAPE_MIN at its best place within the first card's slot (THUMB_SLOT);
- the darkening: the inside's mean luminance over the ring's within DARK_RANGE (seen 0.52-0.73);
- the veil's neutrality: the spread of that factor over B, G and R at most SPREAD_MAX (seen 0.003-0.20; non-thumb
  places that pass the first two: 0.35);
- the parts: the cuff bar and the thumb's tip each darker than the pixels beside them within PART_RANGE.
Fitted on two frames (12-10), every card's thumb on them: 10 of 11 pass (one across a photo's edge, shape 0.74), no
other place passes (best other shapes 0.74-0.77 with a darkening of 0.73-0.99 or a spread of 0.08-0.35); cards fading
in (darkening 0.83-0.87) are refused; on 31 frames of other pages no place passes (four passed all but the parts).

The liked look, ``thumb_red`` (seen 12-10): a solid salmon red thumb (BGR ~105/101/239) and a cream selection frame
lifting the card a few px (count row y 139 -> 127); found as red pixels (RED_*) in RED_REGION: the palm and, left of
it, the cuff bar as two components (no such pixel near the not-yet-liked thumbs of the four 12-10 frames).

The task step, ``like`` (星海拾光's switch options.XINGHAI_LIKE, off by default; the orchestrator's bounds of 12-10):
HUD -> the duck -> 美鸭梨 -> 「星绘图册」 (MENU_LOOKBOOK) -> 星绘图册 as it opens, read the same on two frames
(page_view: titled exactly so, 首页推荐 and 绘色橱窗 the selected tabs and no other, no reward layer, no dialog button,
「剩余投票次数：N」 read once (any N: a tripwire, the like costs no vote), the first card's count read once beside its
thumb, the thumb not liked yet (thumb_unliked and not thumb_red) or liked (thumb_red)). A liked first card is
reported and nothing is tapped (a second tap would take the like back), no other card is tried. Otherwise the record
(once per game day per account, LikeRecord) is written, then one tap on the thumb (pages.tap_on_page, no retry; the
same view on both tap frames). Success, on two settled frames after it: the votes the same, the count up by exactly
1, the thumb red. Anything else is the designed stop: its frames saved, nothing tapped but the page's own back arrow
when 星绘图册 is still recognised, and the run ends (end_run). Back on the HUD by the back arrows (pages.to_hud).

The top row, cards 1 -> 2 -> 3 (risk 714): a first card whose thumb is neither not-liked nor liked no longer ends the
step there. ``row_refusal`` reads the top row left to right, each card by the same strict rule as the first (the thumb at
THUMB_PLACE, the count in COUNT_PLACE, the red in RED_REGION and the picture in CARD_AREA, all moved right by
CARD_SHIFT: the same grid on all 24 kept frames); the first card whose thumb is either look decides the frame, and
only a card whose thumb is neither lets the next one be read. So a first card that passes decides exactly as before
(its count then read once or the frame refused), a red thumb is never passed over, and the view carries the card:
the settling, the tap, its node, the success check, the record and the card file all concern that card.
"""
from __future__ import annotations

import re

import numpy as np

from android import actions, claim_records, pages, reward_layer, screen_rows
from android.account_paths import record_path

# The glyph's box on the 1280x720 frame (32 x 30, the template lookbook_like.png's own pixels, '#' the glyph), its
# top-left at (463, 134) on the first card on both frames; the empty rows and columns hold the ring around it.
GLYPH_ROWS = (
    "................................",
    "................................",
    "................................",
    "................................",
    "................................",
    "................................",
    "................##..............",
    "...............####.............",
    "...............####.............",
    "...............####.............",
    "...............####.............",
    "...............####.............",
    "...............###..............",
    "..............###...............",
    "............######..............",
    ".......##..##########...........",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..###############......",
    "................................",
    "................................",
    "................................",
    "................................",
)
THUMB_PLACE = (463, 134)  # where the glyph box lay on the first card on both frames
# The top row's three cards (risk 714): each one's thumb, count row, red corner and picture lie this many px right of
# the first card's (thumb boxes at x 463 / 805 / 1148, y 134 and counts at x ~425 / 768 / 1108 on all 24 kept
# frames of 12-10 and 12-11; the gutters between the cards' pictures at x 502-520 and 844-862, the third ending at
# ~1186, so CARD_AREA moved stays inside each picture). The lower rows are staggered, not a grid: never read.
CARD_SHIFT = (0, 342, 685)
CARD_WORDS = ("第一张卡", "上面一行第二张卡", "上面一行第三张卡")  # the user's words, as the stops have always named the first
CARD_EN = ("the first card", "the second card", "the third card")


def at_card(box, card):
    """``box`` (x, y[, w, h]) of the first card moved to card ``card`` (0-2) of the top row."""
    return (box[0] + CARD_SHIFT[card], *box[1:])
THUMB_SLOT = 6  # px the glyph may lie off THUMB_PLACE either way
SHAPE_MIN = .75
DARK_RANGE = (.45, .80)
SPREAD_MAX = .25
# Two thin parts of the glyph, each darker than the light pixels right beside it by the same veil (the cuff bar and
# the thumb's tip; rows, columns of the glyph's box): seen 0.51-0.74 and 0.61-0.66 on thumbs, 0.90-1.06 at the
# places of other pages that pass the shape (12-10 camera, exchange and photo frames; one place on a 星绘图册 photo).
PARTS = {"cuff": ((16, 25), (7, 9), ((5, 6), (9, 11))), "tip": ((7, 12), (15, 19), ((13, 14), (20, 21)))}
PART_RANGE = DARK_RANGE
LOG_OFFSET = 8.0  # log(value + 8): dark photos do not blow the ratios up


def _masks():
    import cv2
    glyph = np.array([[c == "#" for c in row] for row in GLYPH_ROWS], dtype=np.uint8)
    k3 = np.ones((3, 3), np.uint8)
    inner = cv2.erode(glyph, k3)
    ring = cv2.dilate(glyph, k3, iterations=2) - glyph
    return glyph, inner, ring


GLYPH, INNER, RING = _masks()


def _measure(crop, inner, ring):
    """(darkening, spread) of a glyph-sized BGR crop: inside over ring on luminance, and the spread of the per-channel
    factors (log space)."""
    import cv2
    grey = np.log(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32) + LOG_OFFSET)
    dark = float(np.exp(grey[inner > 0].mean() - grey[ring > 0].mean()))
    channels = np.log(crop.astype(np.float32) + LOG_OFFSET)
    factors = channels[inner > 0].mean(0) - channels[ring > 0].mean(0)
    return dark, float(factors.max() - factors.min())


def thumb_look(frame, place=THUMB_PLACE, slot=THUMB_SLOT):
    """The thumb's measures in the slot around ``place`` (the glyph box's top-left): a dict with
    ``box`` (the glyph's box [x, y, w, h] at the best shape), ``shape``, ``dark`` and ``spread``; None when the frame
    is missing or the slot leaves it."""
    import cv2
    if frame is None or getattr(frame, "ndim", 0) != 3:
        return None
    h, w = GLYPH.shape
    x0, y0 = place[0] - slot, place[1] - slot
    x1, y1 = x0 + w + 2 * slot, y0 + h + 2 * slot
    if x0 < 0 or y0 < 0 or y1 > frame.shape[0] or x1 > frame.shape[1]:
        return None
    window = frame[y0:y1, x0:x1]
    grey = np.log(cv2.cvtColor(window, cv2.COLOR_BGR2GRAY).astype(np.float32) + LOG_OFFSET)
    support = ((INNER | RING) * 255).astype(np.uint8)
    scores = cv2.matchTemplate(grey, RING.astype(np.float32), cv2.TM_CCOEFF_NORMED, mask=support)
    scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _low, shape, _at_low, (dx, dy) = cv2.minMaxLoc(scores)
    crop = window[dy:dy + h, dx:dx + w]
    dark, spread = _measure(crop, INNER, RING)
    return {"box": [x0 + dx, y0 + dy, w, h], "shape": float(shape), "dark": dark, "spread": spread,
            "parts": _parts(crop)}


def _parts(crop) -> dict:
    """Each of PARTS' luminance over the mean of its two side bands (log space, as the darkening)."""
    import cv2
    grey = np.log(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32) + LOG_OFFSET)
    out = {}
    for name, ((r0, r1), (c0, c1), sides) in PARTS.items():
        side = np.concatenate([grey[r0:r1, a:b].ravel() for a, b in sides])
        out[name] = float(np.exp(grey[r0:r1, c0:c1].mean() - side.mean()))
    return out


PART_NAMES = {"cuff": "袖口", "tip": "指尖"}


def thumb_refusal(look) -> str | None:
    """Why ``look`` (thumb_look) is not the not-yet-liked thumb, or None when it is: the measure that refused, its
    value and its bound, in the user's words (risk 710: the stop said 「一直读不稳」 where every frame gave the same
    refusal)."""
    if look is None:
        return "没有画面"
    if look["shape"] < SHAPE_MIN:
        return f"拇指形状 {look['shape']:.2f}，要 ≥ {SHAPE_MIN:.2f}"
    if not DARK_RANGE[0] <= look["dark"] <= DARK_RANGE[1]:
        return f"拇指处变暗 {look['dark']:.2f}，要在 {DARK_RANGE[0]:.2f}–{DARK_RANGE[1]:.2f}"
    if look["spread"] > SPREAD_MAX:
        return f"拇指色差 {look['spread']:.2f}，要 ≤ {SPREAD_MAX:.2f}"
    for name, value in look["parts"].items():
        if not PART_RANGE[0] <= value <= PART_RANGE[1]:
            return f"拇指{PART_NAMES.get(name, name)} {value:.2f}，要在 {PART_RANGE[0]:.2f}–{PART_RANGE[1]:.2f}"
    return None


def thumb_unliked(frame, card=0):
    """``(box, refusal)``: card ``card``'s thumb (the first by default) as not liked yet (its glyph box, refusal
    None), or (None, why not)."""
    look = thumb_look(frame, at_card(THUMB_PLACE, card))
    refusal = thumb_refusal(look)
    return (look["box"], None) if refusal is None else (None, refusal)


# ---- the liked look (seen once, 12-10 07:26) ----

RED_REGION = (440, 108, 90, 70)  # the first card's corner, the selection frame's lift included
RED_HUE, RED_S, RED_V = 8, 120, 150  # hue within 8 of red (OpenCV's 0-180), saturation and value at least
PALM_W, PALM_H, PALM_AREA, PALM_FILL = (14, 24), (17, 27), (180, 420), (.55, .85)  # seen 18, 22, 276, 0.70
CUFF_AREA, CUFF_H, CUFF_W_MAX, CUFF_GAP = (15, 80), (8, 20), 6, 6  # seen 37 px, 13 tall, 3 wide, 2 px left of the palm
RED_STRAY_MAX = 20  # red pixels in RED_REGION besides the palm and the cuff (seen 0)


def red_mask(frame, region=RED_REGION):
    import cv2
    x, y, w, h = region
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    hue = hsv[..., 0]
    return (((hue <= RED_HUE) | (hue >= 180 - RED_HUE)) & (hsv[..., 1] >= RED_S) & (hsv[..., 2] >= RED_V)).astype(
        np.uint8)


def thumb_red(frame, card=0):
    """``(box, refusal)``: card ``card``'s thumb (the first by default) in the liked look (the palm's box on the
    frame), or (None, why not)."""
    import cv2
    region = at_card(RED_REGION, card)
    if frame is None or getattr(frame, "ndim", 0) != 3 or frame.shape[0] < 200 \
            or frame.shape[1] < 560 + CARD_SHIFT[card]:
        return None, "the frame is missing"
    mask = red_mask(frame, region)
    count, _labels, stats, _centres = cv2.connectedComponentsWithStats(mask, connectivity=8)
    parts = sorted((tuple(int(v) for v in row) for row in stats[1:]), key=lambda row: -row[4])
    if not parts:
        return None, f"no red in {CARD_EN[card]}'s corner"
    px, py, pw, ph, parea = parts[0]
    if not (PALM_W[0] <= pw <= PALM_W[1] and PALM_H[0] <= ph <= PALM_H[1] and PALM_AREA[0] <= parea <= PALM_AREA[1]
            and PALM_FILL[0] <= parea / (pw * ph) <= PALM_FILL[1]):
        return None, f"the red is not a thumb's palm ({pw}x{ph}, {parea} px)"
    cuffs = [row for row in parts[1:] if CUFF_AREA[0] <= row[4] <= CUFF_AREA[1] and CUFF_H[0] <= row[3] <= CUFF_H[1]
             and row[2] <= CUFF_W_MAX and px - CUFF_GAP <= row[0] + row[2] <= px
             and abs((row[1] + row[3]) - (py + ph)) <= 4]
    if len(cuffs) != 1:
        return None, "the red thumb's cuff is not found once left of its palm"
    stray = int(mask.sum()) - parea - cuffs[0][4]
    if stray > RED_STRAY_MAX:
        return None, f"other red lies in {CARD_EN[card]}'s corner ({stray} px)"
    return [region[0] + px, region[1] + py, pw, ph], None


def thumb_state(frame, card=0) -> tuple[str | None, str | None]:
    """``("unliked" | "liked", None)`` or ``(None, why neither)`` for card ``card`` (the first by default): never both
    (a red thumb is never taken as not liked)."""
    red, _why_red = thumb_red(frame, card)
    if red is not None:
        return LIKED, None
    box, why = thumb_unliked(frame, card)
    return (UNLIKED, None) if box is not None else (None, why)


# ---- the page and its view ----

TASK = "星绘图册点赞"
MENU = "美鸭梨"
TITLE = "星绘图册"
MENU_LOOKBOOK = "MaaNikki_Android_MenuLookbook"  # OCR 「星绘图册」 on the 美鸭梨 menu (the first row's 4th, (502,199))
LIKE = "MaaNikki_Android_LookbookLike"  # places the thumb (template, threshold 0.6 in the first card's slot)
LIKE_ROI = (457, 128, 44, 42)  # LIKE's own roi (android_lookbook.json): THUMB_PLACE +- THUMB_SLOT
LIKED, UNLIKED = "liked", "unliked"
# 首页推荐 (left column) and 绘色橱窗 (top) selected: their gold shares 0.48 and 0.81-0.84 on every 星绘图册 frame of
# 12-10, the other four tabs 0.00.
TABS = {"首页推荐": (8, 100, 120, 105), "绘色橱窗": (180, 72, 225, 42)}
OTHER_TABS = {"好友分享": (8, 215, 120, 85), "个人收藏": (8, 325, 120, 85), "我的作品": (8, 435, 120, 85),
              "流光相簿": (410, 72, 225, 42)}
SELECTED, OFF = .3, .05
VOTES = re.compile(r"^剩余投票次数[:：]?(\d{1,4})$")
COUNT_PLACE = (405, 128, 90, 42)  # the first card's count row before the like (read [425-431,139,59-60,23-24])
COUNT_PLACE_AFTER = (400, 112, 110, 60)  # after it the selection frame lifts the row (read [430,127,64,28])
NODE_AGREE = 3  # px the like node's box and the judged glyph's may differ
DIALOG_BUTTON = re.compile("^(取消|确认|确定)$")
OPEN_WAIT = 6.0
RECORD_NAME = "like_record.json"
KEY = "like"
RECORD_BROKEN = ("星绘图册点赞的安卓记录（数据目录里的 config/android/accounts/<账号>/like_record.json）读不出或写不进，"
                 "没有点赞")
# The tapped card, kept locally (the account's folder, CARD_NAME; never in fixtures, commits or reports): an 8x8
# average hash of the first card's picture (CARD_AREA, inside the card below its count row). Whether a liked card shows
# its red thumb again after the page is reopened has never been seen (risk 704); if the next run's first card is the
# card tapped last time (CARD_SAME bits or fewer differ) but shows grey, nothing is tapped and the run stops.
CARD_AREA = (200, 175, 260, 140)
CARD_NAME = "like_card.json"
CARD_SAME = 6
# Development only: a device run of the task step on a game day whose like the probe gave already (the
# orchestrator 12-10). Set to that game day (YYYY-MM-DD) it lets one run past today's record, once: the run's mark
# carries "dev" and a later run that day is refused again. Never set by the client or the package.
DEV_AGAIN_ENV = "MAANIKKI_ANDROID_DEV_LIKE_AGAIN"


class Stop(Exception):
    """Something unexpected, or the designed stop after the like: report it and send nothing more. ``frames`` are
    saved."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


def gold(frame, box) -> float:
    import cv2
    x, y, w, h = box
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    return float(((hsv[..., 0] >= 10) & (hsv[..., 0] <= 35) & (hsv[..., 1] >= 60) & (hsv[..., 2] >= 120)).mean())


def tabs_as_opened(frame) -> bool:
    return frame is not None and all(gold(frame, box) >= SELECTED for box in TABS.values()) \
        and all(gold(frame, box) <= OFF for box in OTHER_TABS.values())


def _inside(box, roi) -> bool:
    x, y, w, h = box
    rx, ry, rw, rh = roi
    return x >= rx and y >= ry and x + w <= rx + rw and y + h <= ry + rh


def numbers(rows, count_place=COUNT_PLACE, slot=LIKE_ROI) -> tuple[list[int], list[int]]:
    """``(votes, counts)``: every 「剩余投票次数：N」 and the number rows inside ``count_place``. With a row starting left
    of the thumb's ``slot`` (counts start >= 26 px left of it), rows of 1-2 digits read only inside the slot (every
    box) are the glyph and left out (risk 719); with none, every row is given twice (never a count read once)."""
    votes = [VOTES.match(row[0]) for row in rows]
    found = [row for row in rows if re.fullmatch(r"\d{1,6}", row[0]) and _inside(list(row[1]), count_place)]
    glyph = [row for row in found if len(row[0]) <= 2 and all(_inside(list(box), slot) for box in row[2])]
    placed = any(row not in glyph and row[1][0] < slot[0] for row in found)
    counts = [int(row[0]) for row in found if not (placed and row in glyph)] * (1 if placed else 2)
    return [int(v.group(1)) for v in votes if v], counts


class View:
    """A card of the top row as read on one frame: ``votes``, ``count``, ``thumb`` (LIKED or UNLIKED) and ``card``
    (0-2, left to right; the first by default). Two views are the same only on the same card."""

    def __init__(self, votes, count, thumb, card=0):
        self.votes, self.count, self.thumb, self.card = votes, count, thumb, card

    def key(self):
        return self.votes, self.count, self.thumb, self.card

    def __eq__(self, other):
        return isinstance(other, View) and self.key() == other.key()

    def __repr__(self):
        return f"View(votes={self.votes}, count={self.count}, thumb={self.thumb}, card={self.card})"


def _page_refusal(screen, frame, recognize):
    """``(votes, rows, None)`` for 星绘图册 as it opens (title, tabs, no layer, text read, no dialog button, the votes
    read once), or ``(None, None, why not)``."""
    if not pages.is_exactly(screen, TITLE):
        return None, None, "不是「星绘图册」页面"
    if not tabs_as_opened(frame):
        return None, None, "「首页推荐」和「绘色橱窗」不是选中的页签"
    if reward_layer.layer_evidence(recognize):
        return None, None, "画面上有奖励层（或者检查不了）"
    rows = screen_rows.frame_rows(recognize)
    if not rows:
        return None, None, "整个画面的文字读不出"
    if any(DIALOG_BUTTON.match(row[0]) for row in rows):
        return None, None, "画面上有对话框的按钮"
    votes, _counts = numbers(rows)
    if len(votes) != 1:
        return None, None, "「剩余投票次数」没有正好读到一次"
    return votes[0], rows, None


def _counts(rows, count_place, card):
    return numbers(rows, at_card(count_place, card), at_card(LIKE_ROI, card))[1]


def view_refusal(screen, frame, recognize, count_place=COUNT_PLACE, card=0):
    """``(View, None)`` for 星绘图册 as it opens with card ``card`` (the first by default) read whole: its count once
    in ``count_place`` moved to it, its thumb either look; or ``(None, why not)`` (fixed reasons, no OCR text)."""
    votes, rows, why = _page_refusal(screen, frame, recognize)
    if why is not None:
        return None, why
    counts = _counts(rows, count_place, card)
    if len(counts) != 1:
        return None, f"{CARD_WORDS[card]}的点赞数没有正好读到一次"
    thumb, why = thumb_state(frame, card)
    if thumb is None:
        return None, f"{CARD_WORDS[card]}的拇指既不是没点过的样子，也不是点过的样子（{why}）"
    return View(votes, counts[0], thumb, card), None


def row_refusal(screen, frame, recognize):
    """The top row left to right (risk 714): ``(View, None)`` of the first card whose thumb is either look (not liked
    yet, or red), its count then read once in its COUNT_PLACE (else the frame is refused, as the first card's always
    was); ``(None, why not)`` naming each card's refusing measure when no card's thumb is either look. A card whose
    thumb is red decides the frame like a grey one: it is never passed over for the next card."""
    votes, rows, why = _page_refusal(screen, frame, recognize)
    if why is not None:
        return None, why
    passed = []
    for card in range(len(CARD_SHIFT)):
        thumb, why = thumb_state(frame, card)
        if thumb is None:
            passed.append(f"卡 {card + 1}：{why}")
            continue
        before = "".join(f"{text}；" for text in passed)
        counts = _counts(rows, COUNT_PLACE, card)
        if len(counts) != 1:
            return None, f"{before}{CARD_WORDS[card]}的点赞数没有正好读到一次"
        return View(votes, counts[0], thumb, card), None
    return None, f"上面一行三张卡的拇指都既不是没点过的样子，也不是点过的样子（{'；'.join(passed)}）"


def page_view(screen, frame, recognize):
    return row_refusal(screen, frame, recognize)[0]


def after_view(screen, frame, recognize, card=0):
    return view_refusal(screen, frame, recognize, COUNT_PLACE_AFTER, card)[0]


def like_override(card):
    """LIKE's override for card ``card``: its roi moved there; None for the first card (the node as it stands)."""
    return {"roi": list(at_card(LIKE_ROI, card))} if card else None


def like_accept(expected, bound=lambda: True):  # bound(): the account told still held (risk 728)
    """tap_on_page's accept for the thumb: the frame's view is ``expected`` (not liked; the top row read as by
    row_refusal, so the same card decides) and the like node's box, in that card's slot, lies on the judged glyph."""
    def accept(frame, recognize):
        view = page_view(actions.read_screen(recognize), frame, recognize)
        if view != expected or view.thumb != UNLIKED or not bound():
            return False
        box, _why = thumb_unliked(frame, expected.card)
        override = like_override(expected.card)
        result = recognize(LIKE, override) if override else recognize(LIKE)
        if box is None or not actions._hit(result):
            return False
        node = list(actions._box(result))
        return all(abs(a - b) <= NODE_AGREE for a, b in zip(node[:2], box[:2]))
    return accept


# ---- the record ----

class LikeRecord(claim_records.PendingRecord):
    def __init__(self, root, binding):
        super().__init__(root, binding, RECORD_NAME, {KEY}, RECORD_BROKEN)

    def mark_card(self, card, picture, dev=False):
        """Today's like, before its tap: when, the card (1-3, the top row left to right) and its picture's hash
        (card_hash); ``dev``: the dev override's run (DEV_AGAIN_ENV)."""
        entry = {"sent_at": claim_records.now_text(), "card": card + 1, "hash": picture}
        if dev:
            entry["dev"] = True
        return self.replace(KEY, entry)  # the entry it replaced: put back if the tap is taken back


def dev_again(entry, now=None) -> bool:
    """Whether DEV_AGAIN_ENV lets this run past today's ``entry``: set to today's game day, and today's mark not
    itself a dev run's."""
    import os
    from account_state import game_day
    wanted = os.environ.get(DEV_AGAIN_ENV, "").strip()
    return bool(wanted) and wanted == str(game_day(now)) and not entry.get("dev")


def today_done(record, rt) -> tuple[bool, bool]:
    """``(done, dev)``: whether today's like is recorded (or its tap may have gone out), and whether the dev override
    let this run past it. One of an earlier game day is cleared first (the account told at the start still valid)."""
    from android.daily import sent_on_earlier_day
    entries = record.load()["pending"]
    if KEY not in entries:
        return False, False
    if not sent_on_earlier_day(entries[KEY]):
        if dev_again(entries[KEY]):
            return False, True
        return True, False
    if not record.binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有点赞，记录也没有改")
    record.clear(KEY)
    return False, False


def card_hash(frame, card=0) -> str:
    """The 8x8 average hash of CARD_AREA (moved to card ``card``) as 16 hex digits."""
    import cv2
    x, y, w, h = at_card(CARD_AREA, card)
    small = cv2.resize(cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY), (8, 8),
                       interpolation=cv2.INTER_AREA).astype(np.float32)
    bits = (small > small.mean()).ravel()
    return f"{int(''.join('1' if bit else '0' for bit in bits), 2):016x}"


def same_card(a: str, b: str) -> bool:
    return bin(int(a, 16) ^ int(b, 16)).count("1") <= CARD_SAME


def card_path(root, binding):
    return record_path(root, binding.key, CARD_NAME)


def last_card(root, binding) -> str | None:
    """The hash of the card tapped last time, or None (none kept, or unreadable: the guard is best effort; the
    once-per-game-day record is what bounds the like)."""
    import json
    try:
        value = json.loads(card_path(root, binding).read_text(encoding="utf-8")).get("hash")
        int(value, 16)
        return value
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def keep_card(root, binding, frame, card=0) -> None:
    from file_io import write_json
    try:
        write_json(card_path(root, binding), {"hash": card_hash(frame, card), "card": card + 1,
                                              "at": claim_records.now_text()})
    except (OSError, ValueError):
        pass  # best effort (see last_card)


def card_backup(root, binding) -> bytes | None:
    """The card file as it is before keep_card (None: no file, or unreadable), for restore_card."""
    try:
        return card_path(root, binding).read_bytes()
    except OSError:
        return None


def restore_card(root, binding, backup) -> None:
    """A like taken back unsent (risk 709): the card file as it was before keep_card (none: removed), so that a card
    never liked is not taken for the one liked last time. Best effort, as keep_card."""
    try:
        path = card_path(root, binding)
        if backup is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(backup)
    except OSError:
        pass


# ---- the step ----

def open_lookbook(rt):
    """HUD -> the duck -> 美鸭梨 -> 「星绘图册」 -> the page. True, or False when the run stopped (FrameMismatch on
    anything else)."""
    from android import realm
    if not pages.tap_duck(rt, check=lambda _screen, recognize: not reward_layer.layer_evidence(recognize)):
        return False
    if pages.wait_screen(rt, "打开美鸭梨菜单", screen_rows.titled(MENU),
                         lambda s, f, r: s.kind == "hud" or pages.half_read(s), 5, fade=pages.FADE_ALLOWANCE) is None:
        return False
    if not pages.until_settled(rt, lambda: pages.tap_on_page(rt, MENU, MENU_LOOKBOOK, retry=False, exact=True),
                               screen_rows.label_unsettled(MENU), OPEN_WAIT) or rt.stopped:
        return False
    return realm.wait(rt, "打开星绘图册", screen_rows.titled(TITLE), screen_rows.titled(MENU)) is not None and not rt.stopped


def settled_view(rt, what, count_place=COUNT_PLACE, card=None):
    """realm.settled with View.key: two fresh frames realm.SETTLE_GAP apart with the same view (the top row by
    row_refusal; given ``card``, that card by view_refusal with ``count_place``), within realm.OPEN_WAIT:
    ``(view, frame)``, None when the run stopped; Stop with the last frame when none settles, saying why that frame was
    refused when it was (risk 710), else realm's 「…一直读不稳」 (views read but not the same on two frames)."""
    from android import realm
    last = {}

    def read(screen, frame, recognize):
        view, last["why"] = row_refusal(screen, frame, recognize) if card is None else \
            view_refusal(screen, frame, recognize, count_place, card)
        return view
    try:
        return realm.settled(rt, what, read, key=lambda view: view.key())
    except realm.Stop as error:
        why = last.get("why")
        raise Stop(f"{what}读不出（最后一帧：{why}）" if why else str(error), getattr(error, "frames", ())) from None


def like(rt, root, binding, sent_inputs) -> bool | None:
    """Today's one like for the account ``binding`` (told on the HUD, which the run is on), back on the HUD after it:
    True when given (or already recorded today, or the first card already liked: nothing sent), None when the run
    stopped before the tap, Stop or a pages error otherwise. After the tap any failure saves its frames, ends the run
    (end_run) and raises. ``sent_inputs()``: the process's input count (claim_records.sent_inputs)."""
    record = LikeRecord(root, binding)
    done, dev = today_done(record, rt)
    if done:
        rt.log("星绘图册点赞：这个游戏账号今天（游戏日）已经点过一个赞（或者点了还没确认），这次不再点。")
        return True
    if dev:
        rt.log("星绘图册点赞：开发开关放行了今天的第二次（只这一次）。")
    try:
        if not open_lookbook(rt):
            return None
        settled = settled_view(rt, "星绘图册上面一行的卡（投票次数、点赞数、拇指）")
        if settled is None or rt.stopped:
            return None
        before, before_frame = settled
        if before.thumb == LIKED:
            # A red thumb on the card that decides (on the first card exactly as before; on the second or third only
            # when every card left of it is neither look) ends the step with nothing tapped: one like per game day,
            # and a red thumb cannot tell whose like it is (this run's account on another client, an earlier day), so
            # going on to the next card could give a second like today.
            rt.log("星绘图册点赞：「星绘图册」第一屏第一张卡已经点过赞，没有点（再点会取消），也没有换别的卡。" if not before.card
                   else f"星绘图册点赞：「星绘图册」第一屏{CARD_WORDS[before.card]}已经点过赞（左边的卡拇指认不出），没有点"
                        "（再点会取消），也没有换别的卡（一天只点一个，红拇指分不清是谁点的）。")
            return bool(pages.to_hud(rt, single=True)) or None
        picture = card_hash(before_frame, before.card)
        last = last_card(root, binding)
        if last is not None and same_card(last, picture):
            raise Stop(f"第一屏{CARD_WORDS[before.card]}看起来就是上次点过赞的那张，却显示没点过的灰色拇指，没有点"
                       "（可能会取消点赞），请告诉开发者", [before_frame])
    except STEP_ERRORS as error:  # risk 709: before the like, nothing recorded: the task may walk back
        raise claim_records.StepNotDone(error) from error
    if not binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有点赞")
    start = sent_inputs()
    previous = record.mark_card(before.card, picture, dev)  # RecordError: no tap
    backup = card_backup(root, binding)
    keep_card(root, binding, before_frame, before.card)
    sent, now = False, None
    try:
        try:
            if not pages.tap_on_page(rt, TITLE, LIKE, override=like_override(before.card), retry=False, exact=True,
                                     accept=like_accept(before, lambda: binding.valid(rt)), delay=1.0):
                return None
            sent = True
        finally:
            now = sent_inputs()
            if not sent and (now is None or start is None or now != start):
                end_run(rt)  # the tap may have gone out: no later task starts from what follows it
            elif not sent:
                claim_records.take_back_if_unsent(
                    start, now, lambda: (record.put_back(KEY, previous), restore_card(root, binding, backup)))
    except STEP_ERRORS as error:  # risk 709: a refused like, proven unsent and its record taken back
        if not sent and binding.valid(rt) and claim_records.not_recorded(start, now, record, KEY):  # 728: void: final
            raise claim_records.StepNotDone(error) from error
        raise
    try:
        after, frame = after_like(rt, before)
    except (Stop, pages.PageMismatch) as error:
        stop_after_like(rt, str(error), getattr(error, "frames", None) or [getattr(error, "frame", None)], error)
        raise Stop(f"点了一次赞之后：{error}") from None
    except BaseException:
        end_run(rt)
        raise
    if after is None:
        return None
    rt.log(f"星绘图册点赞：在「星绘图册」首页推荐第一屏{CARD_WORDS[before.card]}点了一个赞"
           f"（点赞数 {before.count} → {after.count}），"
           f"没有用投票次数（剩余投票次数 {after.votes}）。")
    try:
        back = pages.to_hud(rt, single=True)
    except BaseException:
        end_run(rt)
        raise
    return bool(back) or None


def after_like(rt, before):
    """The tap went out: two settled frames of 星绘图册 (after_view: the tapped card, ``before.card``) within
    realm.OPEN_WAIT, judged against ``before``: ``(view, frame)`` on success (the votes the same, the count up by
    exactly 1, the thumb red); Stop otherwise."""
    settled = settled_view(rt, "点赞之后的星绘图册", COUNT_PLACE_AFTER, before.card)
    if settled is None:
        return None, None
    after, frame = settled
    if after.votes != before.votes:
        raise Stop(f"剩余投票次数变了（{before.votes} → {after.votes}）", [frame])
    if after.thumb != LIKED:
        raise Stop("拇指没有变成点过的红色", [frame])
    if after.count != before.count + 1:
        raise Stop(f"点赞数不是正好多 1（{before.count} → {after.count}）", [frame])
    return after, frame


def stop_after_like(rt, reason, frames, error=None) -> None:
    """After the tap, the designed stop: its frames saved and the reason logged, then only 星绘图册's own back arrow
    while the page is still recognised (pages.to_hud, single; never after the 「重复登录提醒」 or its check not run:
    ``error`` a pages.DuplicateLogin, risk 726), and the run ends (end_run)."""
    try:
        for index, frame in enumerate(frame for frame in frames if frame is not None):
            rt.diagnostic(f"android_like_after_tap_{index}", reason, image=frame)
        rt.log(f"星绘图册点赞：点了一次赞之后{reason}，没有再点赞；这一轮后面的任务不再开始，请在游戏里看一下。")
        if not isinstance(error, pages.DuplicateLogin) and pages.is_exactly(pages.screen_now(rt)[0], TITLE):
            pages.to_hud(rt, single=True)
    except Exception as error:  # noqa: BLE001 - the stop itself stands; the way back is best effort
        rt.log(f"星绘图册点赞：停下以后没能回到大世界（{type(error).__name__}），请在游戏里看一下。")
    finally:
        end_run(rt)


# The stops of the way to the like (risk 709): this module's own and any page error (pages.PageMismatch and its kin
# are actions.ScreenUnrecognised). Before the like they become claim_records.StepNotDone; the account check and a
# record that cannot be written stay final.
STEP_ERRORS = (Stop, actions.ScreenUnrecognised)


def end_run(rt) -> None:
    """realm.end_run (here, so that the tests can see it)."""
    from android.realm import end_run as end
    end(rt)

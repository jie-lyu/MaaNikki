"""每周免费礼包 (MaaNikki_WeeklyFreeGifts) on the Android client: read the three free weekly gifts in 商城 -> 甄选礼包,
claim each one still claimable, and report each one.

HUD -> 商城 shortcut -> (game 3.0: the dimmed HUD and the loading screen waited through, then the left column swiped
in guarded steps until 甄选礼包 is in view, see the 3.0 note below) -> 甄选礼包 tab -> the gift list read frame by
frame, swiped down in small guarded steps, until 虹迹赠礼, 芳馨赠礼 and 星实置业之礼 have each been read on a settled
frame -> back arrow to the HUD. The PC task's account state (UID, weekly record) is not used; the game account is
told on the HUD at the start (nothing sent) and a claim keeps its own per-account record (PendingGift), as the mail
claim does.

The claim (claim_gift, written from upstream's WeeklyShop.claim; on the phone it has never run, see the claim
section below): a card read claimable (「免费」 band, a counter of at least 1 left, no 已售罄 pill) on a settled frame
is opened by a guarded tap on its title; 商品详情 must read whole (the title, the gift's name, 「免费」, 「合计0」, one
「确认」, no ¥ or purchase word) on two fresh frames, the record is written, 确认 is tapped once; the 「恭喜获得」
layer is closed as the mail claim closes it; the card must then read sold out twice before the record is cleared and
the claim reported. The first screen that does not read so stops, with its frame saved and nothing more sent.

What the saved frames show (1280x720, survey c3 of 2026-11-26, game 2.11): the three gifts are the last cards of
甄选礼包 (虹迹赠礼 in 虹染礼包, 芳馨赠礼 in 花露礼包, 星实置业之礼 alone in 支援礼包, the last card). A card's title is
OCR'd exactly; its price band ~41 px below reads 「免费」 (also when sold out); a sold-out card shows the pill 「已售罄」
~57 px above the title and 「本周限购0/1」 at its top right. The counter is what is left of the weekly limit: unbought
cards read 「本周限购10/10」 and 「本周限购20/20」. Paid cards read ¥ prices, game-currency cards bare digits (「8060」, 「100」).
All three gifts were sold out in that week, so a claimable card and the claim popup (商品详情) have never been seen
(nor in any later week the account was looked at).

Every touch is a guarded tap or swipe decided and confirmed on fresh frames (pages.tap_shortcut from the HUD only,
pages.tap_on_page, pages.swipe_on_page): never next to a forbidden word (购买, ¥, 共鸣, 获取 ...), and both swipe
points also never on or next to a price band (¥, bare digits, 免费: the whole band of the card, not only its text) or
on the 回到顶部 button; the press is always on empty list background, the lift preferably too (else on a card's
illustration, see SWIPE_DISTANCES): a swipe started in the narrow gap between two card columns once did not
scroll, swipes started on empty background always did. The survey's 400 px swipes scrolled the list 480-670 px (it
keeps moving after the lift), more than a card's height plus the visible list allows without skipping a card; these
swipes are at most 250 px over 1 s (device run 1, 2026-11-26: one such swipe moved the list ~315 px, estimated from
the frames, and its lift was confirmed on the device), shorter at the same speed when that is the longest stroke
with both ends on empty background, and the list's measured movement is logged after every swipe; the frame the
first list swipe was decided on is kept (keep_frame).

The way to the HUD before the task taps each back arrow once and waits for that page to go before another
(pages.to_hud with single=True). On the 商城 page, that back arrow and the one of the way back are tapped only when
the arrow is clear of every price zone on both tap frames (arrow_clear), like the shop's other taps.

Waits forgive only frames that show nothing recognisable yet (pages.nothing_recognised, as in the monthly pass), and
only briefly (TRANSITION_ALLOWANCE in a row; the shop's loading screen up to LOADING_WAIT); a positively recognised
other screen (the quit dialog, a popup's close mark, a back arrow or the duck on an unrecognised screen, the HUD,
another page, another 商城 tab) stops at once, and so does a tap or swipe whose deciding or confirming frame is not the
expected state (no tap or swipe is tried twice; the way back is the on-screen back arrow, never the BACK key).
A card that cannot be read (an impossible counter included), a gift not seen by the list's end, or a shop no longer
on 甄选礼包 before leaving stops too. Every stop saves the frame it stopped on and sends nothing more; the way back
is taken only after all three gifts were read, from 甄选礼包, and must reach the HUD.

Game 3.0 (device session 2 of 2026-12-01, frames fitted offline; the 甄选礼包 page and its list from session 3e's
frames, the same day):
- Opening: ~0.6 s after the shortcut tap the HUD is dimmed (pages.fading), then a full-screen loading picture (a cat,
  a gift box and the duck in a shopping cart, on which nothing is recognised) shows for 3 s or more (a frame at +3 s
  still loading, one at +13 s already the shop). The opening (open_gifts) waits through the HUD and its fading only
  within OPENING_FADE of the tap, frames that show nothing recognisable and a page fading in within LOADING_WAIT of
  it, measured on the capture requests; a single loading frame gives no landmark known to be stable (the picture is
  animated), so the loading screen is not recognised positively. Anything else positively recognised stops at once.
- The shop opens on 「周年盛惠」; 甄选礼包 is not in the left column's first screen (labels x 7-126, divider x ~128-145
  with a red dot at x ~133 above each label, rows ~91 px apart, label tops y 113/203/295/386/476/568; inferred from
  2.11's order to sit near y 750). The column is swiped up (swipe_column) at most MAX_COLUMN_SWIPES times, one
  stroke at a time, the column re-read after each: both ends at x COLUMN_X in a dark gap between two rows (gap_clear:
  dark, flat, no text near, inside the label column, between two rail labels read RAIL_PITCH apart) on the frame it
  is decided on and on both swipe frames, two row pitches apart, else one (COLUMN_STROKES), over COLUMN_SWIPE_MS;
  each swipe frame must positively show the state the stroke was decided on (column_state). 甄选礼包 is tapped only
  when it is read exactly once on the frame, unselected, in the rail (x 0-RAIL_RIGHT) inside TAB_TAP_ZONE and clear
  of every price zone (on both tap frames). The shop is the page titled 商城 exactly (whitespace aside) in every wait
  and on every touch frame. 2.11's tab list geometry is no longer supported.
- A selected 3.0 tab is a violet box (周年盛惠 on the session 2 frames: 0.84 of its label box violet, every other label
  and the dark column 0.00; gold 0.005), not 2.11's gold: either look counts as selected (tab_look). Session 3e showed
  the selected 甄选礼包 gold-orange instead (after-capture: 0.56 of its label box gold, violet 0.00; unselected labels
  0.02-0.03 gold): it counts by the gold look. A selected look neither gold nor violet leaves the task waiting for
  the tab after its tap, and it stops with that frame saved.
- The gift list (device session 3e, game 3.0.1: the list read and swiped to its end, 7 strokes moved it 156-326 px):
  the grid starts at x ~170 (cards ~188 px wide, ~213 apart), not 2.11's 270. 星实置业之礼, the first card of its row at
  x 172-358, was never read in 3e: GIFT_TITLE read only from x 260 and its title starts at x ~203; GIFT_TITLE now
  reads from x 150 (right of the rail) to y 660 (above the corner that may show the UID). The 3.0 counter sits closer
  to the title than on 2.11 (LIMIT covers both). Swipe points stay right of x 300 (SWIPE_XS, inside LIST), so the 3.0
  first column is never one; every recognised price gets its card's whole band as a no-touch zone wherever it is
  (the 3.0 first column's 「免费」 at x ~240 included), and a box that OCR merged from several prices gets the band of
  every card it could cover (round 2, price_zones). 回到顶部 moved to x ~1160-1225, y ~610-675 (TOP_BUTTON covers both
  places). A faint large 「x 10000」 behind 星实置业之礼's pill is read as its own line and matches none of the card's
  nodes. An unseen layout still stops by design (a card that does not read as 「免费」 with a counter or pill, no flat
  beige background for a list swipe, a list that does not settle), always with the frame saved.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

import cv2
import numpy as np

from android import actions, claim_records, pages, touch_point
from android.claim_records import RecordError

TITLE = "商城"
GIFTS = ("虹迹赠礼", "芳馨赠礼", "星实置业之礼")
GIFTS_TAB = "MaaNikki_Android_ShopGiftsTab"
# The monthly exchange's way in (page track lead 52; android.exchange): the left column's 「共鸣商店」, read in the same
# place as 甄选礼包 (x 0-130, y 95-655) and tapped only under the orchestrator's narrow exception to the 共鸣 danger word
# (pages.resonance_shop_row). The column helpers below take the tab's node (``tab``), 甄选礼包 by default.
RESONANCE_TAB = "MaaNikki_Android_ShopResonanceTab"
TAB_NAMES = {GIFTS_TAB: "甄选礼包", RESONANCE_TAB: "共鸣商店"}
GIFT_TITLE = "MaaNikki_Android_ShopGiftTitle"
CARD_TEXT = "MaaNikki_Android_ShopCardText"
SOLD_OUT = "MaaNikki_Android_ShopSoldOut"
WEEKLY_LIMIT = "MaaNikki_Android_ShopWeeklyLimit"
PRICE_GUARD = "MaaNikki_Android_ShopPriceGuard"

COLUMN_TEXT = "MaaNikki_Android_ShopColumnText"

# The 甄选礼包 label's box is gold when the tab is selected on 2.11 (saved frames: 0.772 selected, 0.011 and 0.000 not);
# a selected 3.0 tab is violet (周年盛惠 on the session 2 frames: 0.841, every unselected label 0.000). Either counts.
TAB_SELECTED = .45
GOLD = ((10, 85, 130), (35, 255, 255))
VIOLET = ((115, 50, 90), (165, 255, 255))
# Where the 甄选礼包 label's box must lie to be tapped: in the 3.0 left rail (x 0-RAIL_RIGHT, left of the divider at
# x ~128-145; GIFTS_TAB reads only x 0-130, y 95-655) and (top, bottom) within TAB_TAP_ZONE, below the top bar and
# above the bottom-left corner. 2.11's tab list (labels x ~82-177) is no longer supported: the game is on 3.0.
RAIL_RIGHT = 128
TAB_TAP_ZONE = (95, 645)
LEAVE_WAIT = 10  # seconds the 商城 page may stay after its back arrow was tapped
# Opening the shop on game 3.0 (session 2): the HUD dimmed ~0.6 s after the shortcut tap, the loading picture at +3 s,
# the shop at +13 s. The HUD, lit or dimmed (pages.fading with the duck), is waited through only within OPENING_FADE
# of the tap (gone before the loading picture at +3 s); frames showing nothing recognisable, and a page fading in
# (pages.fading with a back arrow: the shop after its loading, as the 美鸭梨 menu and 每日灵感 fade in on 3.0; unseen
# for the shop), within LOADING_WAIT of it. Nothing is decided on any of them. OPENING_WAIT bounds the whole opening
# (the shop's column must also settle).
OPENING_FADE = 3.0
LOADING_WAIT = 15.0
OPENING_WAIT = 18.0

# The 3.0 left column (session 2 frames). COLUMN (x, y, w, h): the label column (labels x 7-126) left of the red dots
# (x >= 125), from below the top bar to above the bottom-left corner, where frames may show the UID (y >= 655).
COLUMN = (7, 95, 113, 560)
# A column swipe point: x COLUMN_X, in a dark gap between two rows. gap_clear on a frame: the GAP_HALF patch (60x20)
# around it is flat and dark (largest BGR channel std <= GAP_STD, mean V <= GAP_MEAN_V, at most GAP_SPECKS pixels
# above GAP_MAX_V), the GAP_NEAR window (90x44) holds at most GAP_SPECKS pixels brighter than GAP_NEAR_V (a label
# line has hundreds, one of the small English lines under the labels 15-65, a red dot ~200; the 1-2 px stars that
# drift over the column do not count), no text read in the column (COLUMN_TEXT) comes within GAP_TEXT_CLEAR of the
# patch, and the window lies inside COLUMN (so never on the divider or a red dot at x >= 125). The gaps are V 22-57
# with a violet glow up to 66. On the four session 2 shop frames gap_clear passes at x 60 on 26-27 rows each, in
# three gaps with their middles at y 269, 360 and 541 (under 臻享累赠, 当季新选 and 收藏家之函), never nearer than 12 px to a
# text box; refused: the gap under 心享好礼 (its violet glow, std 9.6), the one under 周年盛惠 (臻享累赠's text box within
# GAP_TEXT_CLEAR), all 7 label rows, all 5 red dots and the divider at every gap.
COLUMN_X = 60
GAP_HALF, GAP_NEAR = (30, 10), (45, 22)
GAP_STD, GAP_MEAN_V, GAP_MAX_V, GAP_NEAR_V, GAP_SPECKS = 8, 55, 75, 85, 4
GAP_TEXT_CLEAR = 12
GAP_RUN = 6  # a gap counts only where gap_clear passes for this many consecutive rows; its point is their middle
# Evidence of the rail around a gap: two labels read in the column (COLUMN_TEXT rows with at least two CJK characters,
# 18-34 px tall, starting at x <= 40 and ending at x <= RAIL_RIGHT), one above and the next one below the gap, their
# tops RAIL_PITCH apart within RAIL_PITCH_SLACK (session 2: label tops 111/203/295/386/476/567, 90-92 apart).
RAIL_PITCH, RAIL_PITCH_SLACK = 91, 12
LABEL_TEXT = re.compile(r"[\u4e00-\u9fff].*[\u4e00-\u9fff]")
# One column stroke: straight up from the lowest gap to the gap two row pitches (2 x 91 px) above, else to the gap
# one pitch above, within the slack (session 2: (60,541) -> (60,360)), over COLUMN_SWIPE_MS; MAX_COLUMN_SWIPES strokes
# at most, each decided again on the column as it settled after the previous one.
COLUMN_STROKES, COLUMN_STROKE_SLACK = (182, 91), 15
COLUMN_SWIPE_MS = 1000
MAX_COLUMN_SWIPES = 4
COLUMN_STRIP = 60  # rows of the column looked for in the later frame to measure a column swipe's movement

# The gift list (x, y, w, h): cards scroll under the top bar at y 60. Swipe points stay inside it (in_list) and the
# list's movement is measured in it; the 3.0 grid starts further left (cards x 170-358, 384-572, 597-785, 810-998 on
# the session 3e frames), and its first column, outside LIST, is never a swipe point. Where a gift's title is read is
# GIFT_TITLE's roi (x 150-1250, y 60-660: the 3.0 first column included, the left rail and the bottom-left corner
# that may show the UID not).
LIST = (270, 60, 910, 640)
LIST_TOP = 60
# Regions of a card relative to its title box (x, y, w, h), as (dx from the title's centre, dy from its top, w, h):
# the price band, the 已售罄 pill and the weekly counter. Measured on c3-shop-gifts-05/06 (all three gifts, 2.11).
# Game 3.0 (session 3e's stop frame and after-capture, 芳馨赠礼 and 星实置业之礼, both sold out): the band's 「免费」
# 36-66 px below the title's top, the pill 22-51 px above it, the counter 「本周限购0/1」 118-144 px above it (2.11's
# window, 135-185 px above, cut it off: the counter was not read and the pill alone said sold out). LIMIT covers both
# games' counters (110-190 px above the title).
BAND = (-100, 28, 200, 58)
PILL = (-80, -85, 160, 65)
LIMIT = (-20, -190, 150, 80)
LIMIT_TEXT = re.compile(r"本周限购\s*(\d+)\s*/\s*(\d+)")
# Game 3.0, 2026-12-07 05:10 (the first claimable card seen on the phone, 虹迹赠礼 in the last row's fifth column,
# two runs' frames): its band reaches under the 回到顶部 floating button, whose icon the band's OCR reads as one
# low-score glyph (「天」 at [1162,618,52,40] beside 「免费」 at [1091,617,57,31]; inside TOP_BUTTON), and the weekly
# counter reads 「本周限购1/」 with its denominator cut (a raw candidate only, so no hit of WEEKLY_LIMIT).
# band_text leaves one such glyph out (corner_glyph: one CJK character, no price character, wholly inside TOP_BUTTON,
# right of the only 「免费」 by CORNER_GAP and on its row); a counter cut so (COUNTER_CUT, read exactly once among the
# raw candidates when no whole counter is read) gives (n, None), and n above WEEKLY_MAX reads as impossible. Every
# other band text still makes the card not free; claiming still needs the whole 商品详情 with 「免费」 and 「合计0」.
CORNER_GAP = 8
PRICE_CHARS = re.compile(r"[\d¥￥$元币钻券折购买]")
COUNTER_CUT = re.compile(r"本周限购(\d+)/")
WEEKLY_MAX = 1  # each free gift's weekly limit (本周限购 n/1)

# Swipe candidates: begin points on a grid over the whole list, lowest first and right to left within a row, each
# swiped straight up by one of SWIPE_DISTANCES. The begin (the finger-down point) must always be empty list background
# (blank) on both tap frames. The end (the lift) must be inside the list, clear of every price zone (the whole price
# band of a card, 购买), the 回到顶部 button and the forbidden-word margin on both frames, and is preferably empty
# background too: candidates with both ends blank come first (longest stroke first), and only when none fits does
# the end fall back to any other point that passes those checks, e.g. a card's illustration. Why a lift on a card is
# accepted: a press belongs to the widget under the finger-down point, so a stroke that starts on empty background is
# not expected to activate a card when it lifts there (inferred from Unreal UMG touch handling, not proven); device run
# 1 (5652a22d) sent (1150,490)->(1150,240), which ends inside the ¥68 card on that layout, and nothing opened; any
# popup after a swipe stops the task anyway. Requiring both ends blank stopped device run 2 (839474c8) on a real layout
# with two full rows of paid cards above a row of one (empty background only at x ~500-1230, y ~575-720), and on
# saved frame c3-shop-gifts-02 no fully blank stroke fits either. A full SWIPE_DISTANCE stroke with both ends blank
# needs empty background ~310 px tall; shorter strokes keep the same speed (SWIPE_MS per SWIPE_DISTANCE).
# Begin rows below y 640 (SWIPE_LOW_BEGIN_YS) are tried only in the fallback, after the others: the client run of
# 4a4be7cc stopped on the same two-full-rows layout ~40 px lower, where the empty strip (x ~500-1230) starts below the
# second row's price band margin (~y 645). The lowest begin, 670, keeps its 60 px blank patch inside the list
# (y < 700) and 50 px above the screen's bottom edge (system gestures start at the edge); 回到顶部 is excluded by its
# zone as everywhere. The fallback (end not blank) tries every stroke length from 250 down to 80 px in 10 px steps so
# that some end clears the price bands between rows; strokes stay at most SWIPE_DISTANCE so the list does not skip
# a card.
SWIPE_XS = tuple(range(1150, 299, -30))
SWIPE_LOW_BEGIN_YS = (650, 660, 670)
SWIPE_BEGIN_YS = tuple(range(640, 79, -10))
SWIPE_DISTANCE = 250
SWIPE_DISTANCES = (250, 200, 150, 100, 80)
FALLBACK_DISTANCES = tuple(range(SWIPE_DISTANCE, 79, -10))
SWIPE_MS = 1000
MAX_SWIPES = 20
# Empty list background around a swipe point: a flat beige patch (saved frames: std of S and V <= 2, mean V ~235,
# mean S 36-80; cards, card images, edges and texts are far from flat).
BLANK_HALF, BLANK_STD, BLANK_VALUE, BLANK_SATURATION = 30, 8, 190, 25
# A price row excludes its card's whole band (cards are ~205 px wide, the text sits in the middle), plus the margin.
BAND_HALF_WIDTH = 105
MARGIN = pages.FORBIDDEN_MARGIN
# 回到顶部, an icon without text, once the list is scrolled: 2.11's place (x 1130-1205, y 585-660) and game 3.0's (the
# session 3e frames: x ~1160-1225, y ~610-675) in one box.
TOP_BUTTON = (1130, 585, 100, 95)
# The list counts as unchanged below this mean grey difference (saved frames: 0.24 and 0.69 for frames of the same
# list position with its animations, >= 20 after any scroll).
UNCHANGED_DIFF = 3.0
SETTLE_SECONDS = 5
# How long frames that show nothing recognisable yet (no page, HUD, dialog or popup mark; the 甄选礼包 label not read)
# are waited through, counted from the first of them in a row. A positively recognised other screen (the quit
# dialog, a popup's close mark, the HUD, another page, another 商城 tab) stops at once with that frame saved.
TRANSITION_ALLOWANCE = 2.0
SHIFT_STRIP = (520, 640)  # rows of the earlier frame looked for in the later one to measure a swipe's movement
# OCR flicker (the whole-preset client run 5 of 2026-12-07: a label not read beside a scene particle). A tap or swipe
# on the 商城 page whose own frame is the page titled exactly 商城 with everything it needs but the 甄选礼包 label read
# (tab_state "absent") is decided again on fresh frames within UNREAD_WAIT (pages.until_settled); both of its frames
# still need everything. A card read "unknown" on a settled frame (its counter not read) is read again on up to
# UNKNOWN_REREADS more settled frames before it stops the task; a card read "not_free" stops at once.
UNREAD_WAIT = 3.0
UNKNOWN_REREADS = 3


class Stop(Exception):
    """Something unexpected: report it and send nothing more (not even the way back). ``frames`` are saved. The
    message reaches the user and never quotes OCR'd text; ``read`` (what was read) goes to the saved scene only."""

    def __init__(self, reason, frames=(), read=None):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]
        self.read = read
        self.detail = f"{reason}（读到 {read}）" if read else reason


class LabelReached(Exception):
    """swipe_column: the tab's label read in reach on a swipe frame of the unchanged column; nothing was sent."""

    def __init__(self, frame, recognize):
        super().__init__("label reached")
        self.frame, self.recognize = frame, recognize


@dataclass(frozen=True)
class Card:
    """One free gift's card read on one frame. state: "sold_out", "claimable", "unknown" (counter unreadable and no
    pill, or a counter that cannot be: n/0 or n > m) or "not_free" (the price band is not exactly 「免费」); "claimed"
    only in scan's result, for a card this run claimed."""
    name: str
    state: str
    band: str
    sold_out_pill: bool
    limit: tuple | None


def _rows(result):
    if result is None or not getattr(result, "hit", False):
        return []
    rows = list(getattr(result, "filtered_results", None) or []) or [getattr(result, "best_result", None)]
    return [(str(getattr(row, "text", "") or ""), [int(v) for v in getattr(row, "box", None) or []])
            for row in rows if row is not None and len(getattr(row, "box", None) or []) == 4]


def _overlaps(box, zone) -> bool:
    x, y, w, h = box
    zx, zy, zw, zh = zone
    return x < zx + zw and zx < x + w and y < zy + zh and zy < y + h


def _grow(box, margin):
    x, y, w, h = box
    return [x - margin, y - margin, w + 2 * margin, h + 2 * margin]


def _tab_rows(recognize, tab=GIFTS_TAB):
    """The boxes of every ``tab`` label (甄选礼包 by default) read on this frame, or None when the recognition could not
    run."""
    result = recognize(tab)
    if result is None:
        return None
    return [box for _text, box in _rows(result)] if actions._hit(result) else []


def gifts_tab(recognize, tab=GIFTS_TAB):
    """The 甄选礼包 (``tab``) label's box when it is read exactly once on this frame, else None."""
    boxes = _tab_rows(recognize, tab)
    return boxes[0] if boxes is not None and len(boxes) == 1 else None


def _share(frame, box, colours) -> float:
    x, y, w, h = box
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    return cv2.countNonZero(cv2.inRange(hsv, *colours)) / max(1, w * h)


def tab_gold(frame, box) -> float:
    return _share(frame, box, GOLD)


def tab_violet(frame, box) -> float:
    return _share(frame, box, VIOLET)


def tab_look(frame, box) -> bool:
    """Whether the label's box shows a selected tab: 2.11's gold or 3.0's violet (see TAB_SELECTED)."""
    return tab_gold(frame, box) >= TAB_SELECTED or tab_violet(frame, box) >= TAB_SELECTED


def tab_state(frame, recognize, tab=GIFTS_TAB):
    """"selected", "unselected", "absent" (the recognition ran and found no 甄选礼包 in the left list), "twice" (read
    more than once: which one is the tab is not known) or None (the recognition could not run: that says nothing
    about the list). ``tab``: another left-column label's node (RESONANCE_TAB) instead of 甄选礼包."""
    boxes = _tab_rows(recognize, tab)
    if boxes is None:
        return None
    if not boxes:
        return "absent"
    if len(boxes) > 1:
        return "twice"
    return "selected" if tab_look(frame, boxes[0]) else "unselected"


def label_unread(screen, frame, recognize, tab=GIFTS_TAB) -> bool:
    """A frame of the page titled exactly 商城 on which the 甄选礼包 label is not read (the recognition ran and found
    none, tab_state "absent"): on 甄选礼包 itself, OCR flicker; never tapped or swiped on, read again (until_settled)."""
    return pages.is_exactly(screen, TITLE) and tab_state(frame, recognize, tab) == "absent"


def in_rail(box) -> bool:
    """The label's whole box in the 3.0 left rail's width (x 0-RAIL_RIGHT)."""
    return box is not None and 0 <= box[0] and box[0] + box[2] <= RAIL_RIGHT


def tab_reachable(box) -> bool:
    """The label's whole box in the rail and inside TAB_TAP_ZONE (after a column swipe it may sit at the column's
    lower edge)."""
    top, bottom = TAB_TAP_ZONE
    return in_rail(box) and top <= box[1] and box[1] + box[3] <= bottom


def column_state(frame, recognize, tab=GIFTS_TAB):
    """What a column swipe may start from, read positively on this frame: "absent" (the recognition ran and found no
    甄选礼包), "below" (read exactly once, unselected, in the rail but outside TAB_TAP_ZONE), else None (a failed
    read, the label read twice, selected, reachable or outside the rail)."""
    state = tab_state(frame, recognize, tab)
    if state == "absent":
        return "absent"
    if state == "unselected":
        box = gifts_tab(recognize, tab)
        if in_rail(box) and not tab_reachable(box):
            return "below"
    return None


def price_zones(recognize):
    """Where no touch point may be: every price text (¥, bare digits, 免费, 购买) as the whole band of every card it
    could belong to grown by the margin, and the 回到顶部 button grown by the margin. None when the check could not
    run. Every price gets the whole band, wherever it is: upstream's 3.0 PC grid starts at x 140, left of the 2.x list
    edge (LIST, x 270), and the phone's 3.0 grid edge is not surveyed (safe-stop until the 3.0 re-survey). Text that
    only looks like a price (a red dot on a left tab read as 「8」) is then also banded: a wider no-touch zone, never a
    new touch.

    A box runs from BAND_HALF_WIDTH left of its left edge to BAND_HALF_WIDTH right of its right edge (Codex sync
    review round 2, finding 2). A price text sits in the middle of its card, so each price inside the box has its
    centre within the box and its card's band within that span: OCR merging the prices of several cards into one box
    (「100 200」) still protects the outer cards whole. Banding from the box's centre instead let a merged box whose
    first price was centred at x 235 start its zone at x 185, and the 甄选礼包 tab at (129,348) was tapped."""
    result = recognize(PRICE_GUARD)
    if result is None:
        return None
    zones = []
    for _text, (x, y, w, h) in _rows(result):
        left, right = x - BAND_HALF_WIDTH, x + w + BAND_HALF_WIDTH
        zones.append(_grow([left, y - 8, right - left, h + 16], MARGIN))
    zones.append(_grow(list(TOP_BUTTON), MARGIN))
    return zones


ARROW_IN_PRICE_ZONE = "商城的返回箭头在价格旁边的禁点范围里，没有点，任务停止"
ARROW_PRICES_UNREAD = "商城价格的禁点范围没能读出，没有点返回箭头，任务停止"


def arrow_clear(frame, recognize) -> bool:
    """For a tap on the 商城 back arrow, on each tap frame (deciding and confirming): True when the arrow's whole box
    is clear of every price zone read on this frame; False when the arrow is not found on it. Raises Stop with this
    frame when the arrow's box comes into a price zone or the price check could not run: the arrow is not tapped
    (Codex sync review round 2, finding 2: a recognised price 「100」 at [170,86,40,20] bands the arrow at (56,41)).
    The whole box, not only its centre: a tap may land anywhere in the box."""
    zones = price_zones(recognize)
    if zones is None:
        raise Stop(ARROW_PRICES_UNREAD, [frame])
    found = recognize(actions.BACK_ARROW)
    if not actions._hit(found):
        return False
    box = actions._box(found)
    if any(_overlaps(box, zone) for zone in zones):
        raise Stop(ARROW_IN_PRICE_ZONE, [frame])
    return True


def recovery_arrow_clear(title, frame, recognize) -> bool:
    """pages.to_hud's ``accept`` before the task: arrow_clear on both tap frames of every page's back arrow, whatever
    its title reads (an OCR misread of 商城 such as 商域 must not skip the price check). On another page bare digits
    (e.g. 邮件 7/300) can put the arrow in a price zone; that stops the task with nothing tapped (safe-stop until the
    3.0 re-survey)."""
    return arrow_clear(frame, recognize)


def forbidden_zones(recognize):
    result = recognize(pages.FORBIDDEN)
    if result is None:
        return None
    return [_grow(box, MARGIN) for _text, box in _rows(result)]


def blank(frame, point) -> bool:
    x, y = point
    patch = frame[y - BLANK_HALF:y + BLANK_HALF, x - BLANK_HALF:x + BLANK_HALF]
    if patch.shape[:2] != (2 * BLANK_HALF, 2 * BLANK_HALF):
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float32)
    mean, std = hsv.mean(0), hsv.std(0)
    return bool(std[1] <= BLANK_STD and std[2] <= BLANK_STD and mean[2] >= BLANK_VALUE
                and mean[1] >= BLANK_SATURATION)


def points_clear(frame, recognize, begin, end, zones=None, *, end_blank=True) -> bool:
    """The begin on empty list background (not on or within BLANK_HALF of a card), with ``end_blank`` the end too,
    and neither point in a price zone (zones read on this frame)."""
    zones = price_zones(recognize) if zones is None else zones
    if zones is None or not blank(frame, begin) or (end_blank and not blank(frame, end)):
        return False
    return not any(_overlaps([px, py, 1, 1], zone) for px, py in (begin, end) for zone in zones)


def in_list(point) -> bool:
    x, y = point
    lx, ly, lw, lh = LIST
    return lx <= x < lx + lw and ly <= y < ly + lh


def choose_swipe(frame, recognize, avoid=None):
    """``(begin, end)`` of the first candidate whose points are both inside the list and clear of every price zone
    and forbidden label on this frame, with the begin on empty background: first those whose end is empty background
    too (longest stroke first), then any other (``avoid``: a begin point not to use again, nor anything within 60 px
    of it); None when there is none."""
    prices, forbidden = price_zones(recognize), forbidden_zones(recognize)
    if prices is None or forbidden is None:
        return None
    for end_blank, distances, ys in ((True, SWIPE_DISTANCES, SWIPE_BEGIN_YS),
                                     (False, FALLBACK_DISTANCES, SWIPE_BEGIN_YS + SWIPE_LOW_BEGIN_YS)):
        for distance in distances:
            for y in ys:
                for x in SWIPE_XS:
                    begin, end = (x, y), (x, y - distance)
                    if not (in_list(begin) and in_list(end)):
                        continue
                    if avoid is not None and abs(x - avoid[0]) < 60 and abs(y - avoid[1]) < 60:
                        continue
                    if not points_clear(frame, recognize, begin, end, prices, end_blank=end_blank):
                        continue
                    if any(_overlaps([px, py, 1, 1], zone) for px, py in (begin, end) for zone in forbidden):
                        continue
                    return begin, end
    return None


def stroke_ms(begin, end) -> int:
    """The duration of a list stroke: SWIPE_MS per SWIPE_DISTANCE (the speed device run 1 confirmed)."""
    return round(SWIPE_MS * abs(begin[1] - end[1]) / SWIPE_DISTANCE)


def _grey(frame):
    x, y, w, h = LIST
    return cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)


def list_diff(a, b) -> float:
    return float(np.abs(_grey(a).astype(np.int16) - _grey(b).astype(np.int16)).mean())


def movement(before, after):
    """How far the list content moved up between two frames (pixels), or None when the strip was not found (it
    moved more than ~460 px, or the content changed)."""
    x, _y, w, _h = LIST
    top, bottom = SHIFT_STRIP
    strip = cv2.cvtColor(before[top:bottom, x:x + w], cv2.COLOR_BGR2GRAY)
    area = cv2.cvtColor(after[LIST_TOP:720, x:x + w], cv2.COLOR_BGR2GRAY)
    _low, best, _at, (_left, found) = cv2.minMaxLoc(cv2.matchTemplate(area, strip, cv2.TM_CCOEFF_NORMED))
    return top - (LIST_TOP + found) if best >= .8 else None


def column_texts(recognize):
    """``(text, box)`` of every text read in the 3.0 left column (labels, their small English lines, badges), or None
    when the recognition could not run."""
    result = recognize(COLUMN_TEXT)
    if result is None:
        return None
    return _rows(result)


def rail_label(text, box) -> bool:
    """A label of the 3.0 left rail as read by COLUMN_TEXT (see RAIL_PITCH)."""
    x, _y, w, h = box
    return bool(LABEL_TEXT.search(re.sub(r"\s", "", text))) and 18 <= h <= 34 and x <= 40 and x + w <= RAIL_RIGHT


def between_labels(y, texts) -> bool:
    """Whether ``y`` lies between two labels read one after the other in the rail, RAIL_PITCH apart."""
    tops = sorted(box[1] for text, box in texts if rail_label(text, box))
    return any(above < y < below and abs(below - above - RAIL_PITCH) <= RAIL_PITCH_SLACK
               for above, below in zip(tops, tops[1:]))


def gap_clear(frame, point, texts) -> bool:
    """Whether ``point`` is in a dark gap of the 3.0 left column on this frame (see COLUMN_X): the GAP_NEAR window
    inside COLUMN, the GAP_HALF patch flat and dark, nothing bright in the window, no text of ``texts`` (column_texts
    on this frame; None refuses) within GAP_TEXT_CLEAR of the patch, and the point between two rail labels read on
    this frame (between_labels: flat dark artwork with no rail around it is no gap)."""
    if texts is None or not between_labels(point[1], texts):
        return False
    x, y = point
    cx, cy, cw, ch = COLUMN
    (hw, hh), (nw, nh) = GAP_HALF, GAP_NEAR
    if not (cx <= x - nw and x + nw <= cx + cw and cy <= y - nh and y + nh <= cy + ch):
        return False
    patch = frame[y - hh:y + hh, x - hw:x + hw]
    near = cv2.cvtColor(frame[y - nh:y + nh, x - nw:x + nw], cv2.COLOR_BGR2HSV)[:, :, 2]
    value = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[:, :, 2]
    if patch.reshape(-1, 3).astype(np.float32).std(0).max() > GAP_STD or value.mean() > GAP_MEAN_V \
            or int((value > GAP_MAX_V).sum()) > GAP_SPECKS or int((near > GAP_NEAR_V).sum()) > GAP_SPECKS:
        return False
    clear = _grow([x - hw, y - hh, 2 * hw, 2 * hh], GAP_TEXT_CLEAR)
    return not any(_overlaps(box, clear) for _text, box in texts)


def column_gaps(frame, texts) -> list:
    """The middles (y) of the dark gaps at COLUMN_X on this frame, lowest first: runs of at least GAP_RUN rows on
    which gap_clear passes."""
    runs, start = [], None
    top, bottom = COLUMN[1] + GAP_NEAR[1], COLUMN[1] + COLUMN[3] - GAP_NEAR[1]
    for y in range(top, bottom + 2):
        ok = y <= bottom and gap_clear(frame, (COLUMN_X, y), texts)
        if ok and start is None:
            start = y
        elif not ok and start is not None:
            if y - start >= GAP_RUN:
                runs.append((start + y - 1) // 2)
            start = None
    return sorted(runs, reverse=True)


def column_points_clear(frame, recognize, begin, end, zones=None) -> bool:
    """Both ends of a column stroke in a dark gap on this frame (gap_clear) and outside every price zone."""
    texts = column_texts(recognize)
    zones = price_zones(recognize) if zones is None else zones
    if zones is None or not (gap_clear(frame, begin, texts) and gap_clear(frame, end, texts)):
        return False
    return not any(_overlaps([px, py, 1, 1], zone) for px, py in (begin, end) for zone in zones)


def choose_column_swipe(frame, recognize):
    """``(begin, end)`` of a column stroke on this frame, or None: for each stroke of COLUMN_STROKES (longest first),
    the lowest gap whose partner gap lies that far above it (within COLUMN_STROKE_SLACK; the nearest such), both ends
    clear of every price zone and of every forbidden label's margin."""
    texts, prices, forbidden = column_texts(recognize), price_zones(recognize), forbidden_zones(recognize)
    if texts is None or prices is None or forbidden is None:
        return None
    gaps = column_gaps(frame, texts)
    for stroke in COLUMN_STROKES:
        for low in gaps:
            for high in sorted(gaps, key=lambda y: abs(low - stroke - y)):
                if abs(low - stroke - high) > COLUMN_STROKE_SLACK:
                    break
                begin, end = (COLUMN_X, low), (COLUMN_X, high)
                if any(_overlaps([px, py, 1, 1], zone) for px, py in (begin, end) for zone in prices + forbidden):
                    continue
                return begin, end
    return None


def _column_grey(frame):
    x, y, w, h = COLUMN
    return cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)


def column_diff(a, b) -> float:
    return float(np.abs(_column_grey(a).astype(np.int16) - _column_grey(b).astype(np.int16)).mean())


def column_movement(before, after):
    """How far the column moved up between two frames (pixels), or None when its lower strip was not found."""
    grey_before, grey_after = _column_grey(before), _column_grey(after)
    strip = grey_before[-COLUMN_STRIP - 40:-40]
    _low, best, _at, (_left, found) = cv2.minMaxLoc(cv2.matchTemplate(grey_after, strip, cv2.TM_CCOEFF_NORMED))
    return (grey_before.shape[0] - COLUMN_STRIP - 40) - found if best >= .8 else None


def _region(title_box, offset):
    x, y, w, _h = title_box
    dx, dy, rw, rh = offset
    return [x + w // 2 + dx, y + dy, rw, rh]


def _inside(region) -> bool:
    x, y, w, h = region
    return 0 <= x and x + w <= 1280 and LIST_TOP <= y and y + h <= 720


def read_card(recognize, name, title_box):
    """The card under ``title_box`` (its title read exactly as ``name``), or None when the card is not wholly in the
    list on this frame (its counter, pill or band cut off)."""
    band_roi, pill_roi, limit_roi = (_region(title_box, offset) for offset in (BAND, PILL, LIMIT))
    if not all(_inside(region) for region in (band_roi, pill_roi, limit_roi)):
        return None
    band, pill, limit = (recognize(CARD_TEXT, {"roi": band_roi}), recognize(SOLD_OUT, {"roi": pill_roi}),
                         recognize(WEEKLY_LIMIT, {"roi": limit_roi}))
    if band is None or pill is None or limit is None:
        raise Stop(f"「{name}」这张卡片的文字识别没能完成")
    band_text = band_reading(_rows(band))
    sold = actions._hit(pill)
    match = next((LIMIT_TEXT.search(text) for text, _box in _rows(limit) if LIMIT_TEXT.search(text)), None)
    counter = (int(match.group(1)), int(match.group(2))) if match else cut_counter(limit)
    impossible = counter is not None and (
        counter[0] > WEEKLY_MAX if counter[1] is None else (counter[1] == 0 or counter[0] > counter[1]))
    if band_text != "免费":
        state = "not_free"
    elif impossible:  # e.g. 「本周限购1/0」: a misread, which says nothing either way
        state = "unknown"
    elif sold and counter is not None and counter[0] >= 1:  # the pill and a counter left: they contradict (review
        state = "unknown"  # p8-unit3-r1, finding 8: one such read must not clear a claim's record)
    elif sold or (counter is not None and counter[0] == 0):
        state = "sold_out"
    elif counter is not None and counter[0] >= 1:
        state = "claimable"
    else:
        state = "unknown"
    return Card(name, state, band_text, sold, counter)


def corner_glyph(row, free_box) -> bool:
    """The claimable card's corner icon as OCR reads it in the band (see CORNER_GAP)."""
    text, (x, y, w, h) = row
    fx, fy, fw, fh = free_box
    bx, by, bw, bh = TOP_BUTTON
    return (len(text) == 1 and bool(re.match(r"[\u4e00-\u9fff]", text)) and not PRICE_CHARS.search(text)
            and bx <= x and x + w <= bx + bw and by <= y and y + h <= by + bh
            and x >= fx + fw + CORNER_GAP and abs((y + h / 2) - (fy + fh / 2)) <= max(h, fh) / 2)


def band_reading(rows) -> str:
    """The price band's text, left to right without whitespace, with the corner icon's glyph left out when the band
    reads exactly 「免费」 and that one glyph."""
    rows = sorted(((re.sub(r"\s+", "", text), box) for text, box in rows), key=lambda row: row[1][0])
    frees = [row for row in rows if row[0] == FREE_LABEL]
    if len(rows) == 2 and len(frees) == 1:
        other = rows[1] if rows[0] is frees[0] else rows[0]
        if corner_glyph(other, frees[0][1]):
            return FREE_LABEL
    return "".join(text for text, _box in rows)


def cut_counter(result):
    """``(n, None)`` from the weekly counter read with its denominator cut (COUNTER_CUT, whole, exactly once among
    the raw candidates), else None."""
    texts = [re.sub(r"\s+", "", str(getattr(row, "text", "") or "")) for row in getattr(result, "all_results", None) or []]
    cuts = [COUNTER_CUT.fullmatch(text) for text in texts]
    cuts = [match for match in cuts if match]
    return (int(cuts[0].group(1)), None) if len(cuts) == 1 else None


def read_gifts(recognize) -> dict:
    """The free gifts wholly in the list on one frame, by name."""
    rows = [(text, box) for text, box in _rows(recognize(GIFT_TITLE)) if text in GIFTS]
    names = [text for text, _box in rows]
    if len(set(names)) != len(names):
        raise Stop("同一张画面上同一个礼包的名字出现了两次")
    cards = {}
    for name, box in rows:
        card = read_card(recognize, name, box)
        if card is not None:
            cards[name] = card
    return cards


def on_gifts(frame, recognize) -> bool:
    return tab_state(frame, recognize) == "selected"


def keep_frame(name, frame):
    """Keep ``frame`` for a later look (UID masked) under logs/android/on_error/android_weekly, with no message and
    outside the failure records (on_error's scenes), as it is taken on runs that go well too; nothing after a user
    stop. Never raises."""
    from android.device import android_user_stop
    if android_user_stop():
        return None
    try:
        from datetime import datetime
        from android.device import EVIDENCE_DIR
        from android.paths import android_output_dir
        from android.session import masked_frame
        from diagnostics import save_image
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        return save_image(android_output_dir(EVIDENCE_DIR, "android_weekly") / f"{stamp}-{name}.jpg",
                          masked_frame(frame))
    except Exception:
        return None


def frame_now(rt):
    """A fresh frame to save with a failure (no input); None when the run stopped."""
    _screen, frame, _recognize = pages.screen_now(rt)
    return frame


def shop_view(screen, frame, recognize, tab=GIFTS_TAB):
    """What one valid frame shows, for the waits: "gifts" (the 商城 page on 甄选礼包), "unselected" (the 商城 page on
    another tab, 甄选礼包 in the left list), "absent" (the 商城 page, 甄选礼包 not in the left list), "hud", "pending"
    (nothing recognisable yet: an unknown screen on which nothing at all was recognised, pages.nothing_recognised, or
    the 甄选礼包 recognition could not run) or "other" (anything else: the quit dialog, a popup's close mark, a back
    arrow or the duck on an unrecognised screen, a dimmed page or HUD (pages.fading, forgiven only by the opening),
    another page, 甄选礼包 read twice, a check that could not run on an unknown screen). ``tab``: the views are those of
    another left-column label (RESONANCE_TAB) instead of 甄选礼包 ("gifts" then means that tab selected)."""
    if pages.is_exactly(screen, TITLE):  # 商城 exactly (whitespace aside), not any title starting with it
        state = tab_state(frame, recognize, tab)
        return {"selected": "gifts", "unselected": "unselected", "absent": "absent", "twice": "other"}.get(
            state, "pending")
    if screen.kind == "hud":
        return "hud"
    if pages.nothing_recognised(screen, recognize):
        return "pending"
    return "other"


SHOP_VIEWS = ("gifts", "unselected", "absent")


def watch(rt, what, done, source=(), seconds=SETTLE_SECONDS, settle=None, *, fade=0.0, source_until=None,
          loading=0.0, page_fade=None, half_read=False, tab=GIFTS_TAB):
    """Poll fresh frames until one shows a view in ``done`` (with ``settle``, a function of two frames such as
    list_diff: two in a row that differ by less than UNCHANGED_DIFF) and return ``(frame, recognize)``. Times are
    taken when a frame is requested (it is captured after that), from the start of the wait; a frame requested at or
    after ``seconds`` stops the wait whatever it shows. Views in ``source``
    (the state being left) are waited through up to ``source_until`` (default: ``seconds``); frames of a page or the
    HUD fading (pages.fading) only within ``fade``, those of a page fading (a back arrow, no duck) within ``page_fade``
    when given; "pending" frames, and "absent" ones (the 商城 page with its 甄选礼包 label not read) when not
    expected, only within TRANSITION_ALLOWANCE in a row, or with ``loading`` within that many seconds of the start
    (the shop's loading screen); any other frame, or the time running out, stops with that frame saved. With
    ``half_read``, a lit HUD whose shortcut row is not read or a lit back arrow whose title is not read
    (pages.half_read: OCR flicker, neither the HUD nor another page yet) counts as "pending" too. ``tab``: the views
    of another left-column label (shop_view). ``(None, None)`` when the run stopped."""
    start, pending_since, previous = time.monotonic(), None, None
    while not rt.stopped:
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None, None
        elapsed = requested - start
        if elapsed >= seconds:  # a frame requested after the deadline counts for nothing, settled or voided alike
            raise Stop(f"{what}之后画面没有停在预期的地方（超时）", [frame])
        if rt._frame_still_valid(frame):  # a frame voided by a focus change shows nothing either way
            view = shop_view(screen, frame, recognize, tab)
            if view == "absent" and view not in done and view not in source:
                view = "pending"
            if view == "other" and half_read and pages.half_read(screen):
                view = "pending"
            if view == "other" and elapsed <= max(fade, page_fade or 0) and pages.fading(screen, recognize) and (
                    elapsed <= fade or not actions._hit(recognize(actions.HUD_DUCK))):
                view = "fading"
            pending_since = (requested if pending_since is None else pending_since) if view == "pending" else None
            if view in done:
                if settle is None or (previous is not None and settle(previous, frame) < UNCHANGED_DIFF):
                    return frame, recognize
                previous = frame
            else:
                previous = None
                if view == "pending":
                    if loading and elapsed > loading:
                        raise Stop(f"{what}之后 {loading:g} 秒画面仍然认不出（加载太久）", [frame])
                    if not loading and requested - pending_since > TRANSITION_ALLOWANCE:
                        raise Stop(f"{what}之后画面一直认不出", [frame])
                elif view == "fading":
                    pass
                elif view not in source:
                    raise Stop(f"{what}之后出现了不该出现的画面", [frame])
                elif source_until is not None and elapsed > source_until:
                    raise Stop(f"{what}之后 {source_until:g} 秒画面仍然没有离开", [frame])
        rt.pause(.3)
    return None, None


def settled(rt, what, source=()):
    """``(frame, recognize)`` of the 商城 page on 甄选礼包 once two fresh valid frames in a row show the list in the
    same place (watch)."""
    return watch(rt, what, ("gifts",), source, SETTLE_SECONDS, settle=list_diff)


def swipe(rt, begin, end, ms, accept, unsettled=None) -> bool:
    """pages.swipe_on_page on the 商城 page; a tap frame that is not the expected state stops with that frame. Both
    callers' ``accept`` check the start point's pixels on both frames (blank list background, a dark column gap), so
    the swipe takes actions.SWIPE_CONFIRM_DEADLINE_S. ``unsettled(screen, frame, recognize)``, when given: a refusing
    swipe frame it takes is not settled yet and the swipe is decided again on fresh frames within UNREAD_WAIT
    (pages.until_settled); any other refusal still stops at once."""
    def attempt():
        return pages.swipe_on_page(rt, TITLE, begin, end, duration=ms, accept=accept, exact=True,
                                   deadline=actions.SWIPE_CONFIRM_DEADLINE_S)
    try:
        return pages.until_settled(rt, attempt, unsettled or (lambda screen, frame, recognize: False), UNREAD_WAIT)
    except pages.SwipeMismatch as error:
        raise Stop(str(error), [error.frame]) from error


def swipe_column(rt, frame, recognize, number, state, tab=GIFTS_TAB, task="每周免费礼包"):
    """One stroke up the 3.0 left column, decided on ``frame`` (choose_column_swipe) and sent by swipe_on_page with
    both swipe frames positively showing ``state`` (column_state, as the caller validated it on ``frame``: "absent" or
    "below"; a failed read refuses) and the column in the same place as ``frame``, both ends still in a dark gap
    between rail labels and clear of every price zone (column_points_clear; forbidden words, the exact 商城 title:
    swipe_on_page). ``tab``: the left-column label looked for (RESONANCE_TAB for the monthly exchange), ``task`` the
    run's name in the log. Returns ``(frame, recognize, moved)`` once the column settled again (two frames in a row in the same place), or None when the run
    stopped; Stop with the frame when no stroke fits."""
    choice = choose_column_swipe(frame, recognize)
    if choice is None:
        raise Stop("商城左栏上找不到可以安全开始滑动的暗色空隙，没有滑动", [frame])
    if state not in ("absent", "below") or column_state(frame, recognize, tab) != state:
        raise Stop("商城左栏的状态没能确认，没有滑动", [frame])
    begin, end = choice
    reference = frame
    if number == 1:  # the column as the first stroke found it, for checking the points afterwards
        keep_frame("before_first_column_swipe", frame)

    def same_column(frame, recognize):
        return (column_state(frame, recognize, tab) == state and column_diff(reference, frame) < UNCHANGED_DIFF
                and column_points_clear(frame, recognize, begin, end))

    def label_flicker(screen, frame, recognize):
        if pages.is_exactly(screen, TITLE) and column_diff(reference, frame) < UNCHANGED_DIFF \
                and tab_state(frame, recognize, tab) == "unselected" and tab_reachable(gifts_tab(recognize, tab)):
            # The label read in reach on a swipe frame of the same column (it was not read, or read lower, on the
            # frame the stroke was decided on; device 2026-12-10 03:49): no stroke, the caller taps it.
            raise LabelReached(frame, recognize)
        # A refusing swipe frame of the 商城 page showing the column in the same place as the frame the stroke was
        # decided on, the label in the state it was decided on (or, from "below", not read: OCR flicker): not settled
        # yet, decided again on fresh frames within UNREAD_WAIT (every check runs again there). A drifting sparkle
        # over a gap point refused the first stroke on the device (2026-12-10 03:34, the gap check at the start point,
        # nothing sent); a column that moved, another tab state or another screen still stops at once.
        return (pages.is_exactly(screen, TITLE) and column_diff(reference, frame) < UNCHANGED_DIFF
                and (column_state(frame, recognize, tab) == state or label_unread(screen, frame, recognize, tab)))
    try:
        if not swipe(rt, begin, end, COLUMN_SWIPE_MS, same_column, label_flicker):
            return None
    except LabelReached as reached:
        rt.log(f"{task}：商城左栏没有滑：「{TAB_NAMES[tab]}」已经在可以点的地方。")
        return reached.frame, reached.recognize, False
    frame, recognize = watch(rt, "滑动商城左栏", SHOP_VIEWS, seconds=SETTLE_SECONDS, settle=column_diff, tab=tab)
    if frame is None:
        return None
    moved = column_diff(reference, frame) >= UNCHANGED_DIFF
    shift = column_movement(reference, frame) if moved else 0
    result = ("左栏没有移动。" if not moved else "左栏移动太多或没量出。" if shift is None
              else f"左栏移动 {shift} 像素。")
    rt.log(f"{task}：第 {number} 次滑动商城左栏 {begin}→{end}，{result}")
    return frame, recognize, moved


def open_gifts(rt) -> bool:
    """From the HUD shortcut tap to the 甄选礼包 tab (open_tab)."""
    return open_tab(rt)


def open_tab(rt, tab=GIFTS_TAB, task="每周免费礼包") -> bool:
    """From the HUD shortcut tap to the left-column tab ``tab`` (甄选礼包 by default; RESONANCE_TAB, 共鸣商店, for the
    monthly exchange). The opening waits through the HUD and its fading within OPENING_FADE, the loading screen
    (nothing recognisable) and a page fading in within LOADING_WAIT, until the 商城 page's column settled; anything
    else positively recognised stops. While the label is not in the left column (or below TAB_TAP_ZONE), the column is
    swiped up (swipe_column) at most MAX_COLUMN_SWIPES times, and two strokes in a row that do not move it stop; a
    label read outside the rail stops. Then a guarded tap on its label (the page titled 商城 exactly, the label read
    once, unselected, in the rail inside TAB_TAP_ZONE and clear of every price zone on both tap frames; a tap frame
    that is not raises pages.FrameMismatch with that frame, no second attempt). 共鸣商店's own row is let through the
    forbidden-word check only under pages.resonance_shop_row (the page titled exactly 商城, the row exactly 共鸣商店 in
    x 0-130, the tapped label itself); every other 共鸣 still refuses. ``task`` names the run in the log."""
    name = TAB_NAMES[tab]
    frame, recognize = watch(rt, "打开商城", SHOP_VIEWS, ("hud",), OPENING_WAIT, settle=column_diff,
                             fade=OPENING_FADE, source_until=OPENING_FADE, loading=LOADING_WAIT,
                             page_fade=LOADING_WAIT, tab=tab)
    if frame is None:
        return False
    swipes, unchanged = 0, 0
    while True:
        state = tab_state(frame, recognize, tab)
        if state == "selected":
            if swipes:  # a stroke from gap to gap is not expected to select any tab
                raise Stop(f"滑动商城左栏之后「{name}」成了选中的页签，任务停止", [frame])
            return True
        if state not in ("absent", "unselected"):  # the waits return no other state; never decided past
            raise Stop(f"商城左侧「{name}」的识别没能完成", [frame])
        if state == "unselected" and not in_rail(gifts_tab(recognize, tab)):
            raise Stop(f"读到的「{name}」不在商城左栏里，没有点", [frame])
        if state == "unselected" and tab_reachable(gifts_tab(recognize, tab)):
            break
        if swipes >= MAX_COLUMN_SWIPES:
            raise Stop(f"商城左栏滑了 {MAX_COLUMN_SWIPES} 次仍没有看到可以点的「{name}」", [frame])
        swiped = swipe_column(rt, frame, recognize, swipes + 1, "absent" if state == "absent" else "below", tab, task)
        if swiped is None:
            return False
        frame, recognize, moved = swiped
        swipes, unchanged = swipes + 1, 0 if moved else unchanged + 1
        if unchanged >= 2:
            raise Stop(f"商城左栏连续两次滑不动，仍没有看到可以点的「{name}」", [frame])

    def unselected(frame, recognize):
        box, zones = gifts_tab(recognize, tab), price_zones(recognize)
        return (box is not None and not tab_look(frame, box) and tab_reachable(box) and zones is not None
                and not any(_overlaps(box, zone) for zone in zones))

    def unread(screen, frame, recognize):
        return label_unread(screen, frame, recognize, tab)
    allowed = pages.resonance_shop_row if tab == RESONANCE_TAB else None
    # A tap frame of the 商城 page with the label not read (label_unread) is decided again within UNREAD_WAIT.
    if not pages.until_settled(rt, lambda: pages.tap_on_page(rt, TITLE, tab, accept=unselected, retry=False,
                                                             exact=True, allowed_row=allowed), unread, UNREAD_WAIT):
        return False
    if tab == GIFTS_TAB:
        frame, _recognize = settled(rt, "点了「甄选礼包」", source=("unselected",))
    else:
        frame, _recognize = watch(rt, f"点了「{name}」", ("gifts",), ("unselected",), SETTLE_SECONDS,
                                  settle=list_diff, tab=tab)
    return frame is not None


def leave(rt) -> bool:
    """Back to the HUD: only from a fresh frame of the 商城 page still on 甄选礼包, by the back arrow (both tap frames
    on 甄选礼包 with the arrow clear of every price zone, arrow_clear; no second attempt), then the HUD must follow
    (watch; a fading page or HUD forgiven within pages.FADE_ALLOWANCE, and a HUD or page whose text is not read yet,
    pages.half_read, as a frame not recognised yet); anything else stops with that frame saved. A tap frame of the
    商城 page with the 甄选礼包 label not read (label_unread) is decided again within UNREAD_WAIT; a price zone by the
    arrow still stops at once (arrow_clear)."""
    frame, _recognize = watch(rt, "离开之前确认商城", ("gifts",), seconds=TRANSITION_ALLOWANCE)
    if frame is None:
        return False
    try:
        if not pages.until_settled(rt, lambda: pages.tap_on_page(
                rt, TITLE, actions.BACK_ARROW, accept=lambda frame, recognize: (
                    on_gifts(frame, recognize) and arrow_clear(frame, recognize)), retry=False, exact=True),
                label_unread, UNREAD_WAIT):
            return False
    except pages.FrameMismatch as error:  # the tap frame that was not the 商城 page on 甄选礼包
        raise Stop(f"离开商城时：{error}", [error.frame]) from error
    except pages.GuardRefusal:
        raise
    except pages.PageMismatch as error:  # no stable frame (the focus kept changing): no frame decided anything
        raise Stop(f"离开商城时：{error}", [frame_now(rt)]) from error
    frame, _recognize = watch(rt, "点了商城的返回箭头", ("hud",), source=("gifts",), seconds=LEAVE_WAIT,
                              fade=pages.FADE_ALLOWANCE, half_read=True)
    return frame is not None


def scan(rt, told=None):
    """Each free gift's card as first read wholly on a settled frame, by name; a claimable one claimed there and then
    (claim_gift: its Card then has the state "claimed"), the list read again on the frame it settled on after the
    claim. A sold-out card clears a claim recorded for it (clear_landed). A frame on which a card not yet decided
    reads "unknown" (its counter not read, say) is replaced by the next settled frame, at most UNKNOWN_REREADS times
    in a row; a card read "not_free" stops at once. None when the run stopped."""
    frame, recognize = settled(rt, "打开「甄选礼包」")
    if frame is None:
        return None
    cards, swipes, unchanged, last_begin, rereads = {}, 0, 0, None, 0
    while True:
        try:
            gifts = read_gifts(recognize)
        except Stop as error:  # read on this frame
            raise Stop(str(error), error.frames or [frame], error.read) from error
        fresh = {name: card for name, card in gifts.items() if name not in cards}
        for name, card in fresh.items():
            if card.state == "not_free":  # a price band that is not 「免费」: never read again
                raise Stop(f"「{name}」的卡片价格栏不是「免费」", [frame],
                           f"价格栏「{card.band}」，已售罄标记 {card.sold_out_pill}，本周限购 {card.limit}")
        if rereads < UNKNOWN_REREADS and any(card.state not in ("sold_out", "claimable") for card in fresh.values()):
            rereads += 1  # nothing was decided on this frame: the next settled one is read instead
            frame, recognize = settled(rt, "再读一次礼包卡片")
            if frame is None:
                return None
            continue
        rereads = 0
        claimed = False
        for name, card in gifts.items():
            if name in cards:
                continue
            if card.state not in ("sold_out", "claimable"):
                raise Stop(f"「{name}」的卡片认不出是否已售罄", [frame],
                           f"价格栏「{card.band}」，已售罄标记 {card.sold_out_pill}，本周限购 {card.limit}")
            if card.state == "sold_out":
                clear_landed(rt, told, name)
                cards[name] = card
                continue
            after = claim_gift(rt, frame, name, told)
            if after is None:
                return None
            frame, recognize = after
            cards[name] = Card(name, "claimed", card.band, card.sold_out_pill, card.limit)
            claimed = True
            break  # every other box was read on the frame before the claim
        if claimed:
            continue
        if len(cards) == len(GIFTS):
            return cards
        missing = "、".join(name for name in GIFTS if name not in cards)
        if swipes >= MAX_SWIPES:
            raise Stop(f"礼包列表滑了 {MAX_SWIPES} 次仍没有看到：{missing}", [frame])
        choice = choose_swipe(frame, recognize, avoid=last_begin if unchanged else None)
        if choice is None:
            raise Stop("礼包列表上找不到可以安全开始滑动的空白处", [frame])
        begin, end = choice
        end_blank = blank(frame, end)  # kept on the confirming frames: a blank end must still be blank
        reference = frame
        if swipes == 0:  # the list as the first swipe found it, for checking the points afterwards
            keep_frame("before_first_swipe", frame)

        def same_list(frame, recognize, reference=reference, begin=begin, end=end, end_blank=end_blank):
            return (on_gifts(frame, recognize) and list_diff(reference, frame) < UNCHANGED_DIFF
                    and points_clear(frame, recognize, begin, end, end_blank=end_blank))

        def label_flicker(screen, frame, recognize, reference=reference, begin=begin, end=end, end_blank=end_blank):
            # Everything same_list needs but the 甄选礼包 label read: OCR flicker, decided again (price zones strict).
            return (label_unread(screen, frame, recognize) and list_diff(reference, frame) < UNCHANGED_DIFF
                    and points_clear(frame, recognize, begin, end, end_blank=end_blank))
        if not swipe(rt, begin, end, stroke_ms(begin, end), same_list, label_flicker):
            return None
        swipes, last_begin = swipes + 1, begin
        what = f"每周免费礼包：第 {swipes} 次滑动礼包列表 {begin}→{end}" + ("" if end_blank else "（终点不在空白处）")
        try:
            frame, recognize = settled(rt, "滑动礼包列表")
        except Stop:
            from android.device import android_user_stop
            if not android_user_stop():  # a user stop is no failure
                rt.log(f"{what}，之后列表没有停稳，没量出移动。")
            raise
        if frame is None:
            return None
        if list_diff(reference, frame) < UNCHANGED_DIFF:
            rt.log(f"{what}，列表没有移动。")
            unchanged += 1
            if unchanged >= 2:
                raise Stop(f"礼包列表连续两次滑不动（可能已经到底），仍没有看到：{missing}", [frame])
        else:
            unchanged = 0
            moved = movement(reference, frame)
            rt.log(f"{what}，列表移动 {moved} 像素。" if moved is not None
                   else f"{what}，列表移动超过约 460 像素或没量出。")


# ---------------------------------------------------------------- the claim (written from upstream, never seen)
#
# Upstream's WeeklyShop.claim (agent/daily/shop.py): the card opens 商品详情; the gift's name, 「免费」, 「合计0」 and the
# 确认 button must all show on one fresh frame before 确认 is clicked; the reward layer is skipped; the list must come
# back with the card sold out. No phone frame of 商品详情, of the layer over the shop or of the list after a claim
# exists (every week the account was looked at, all three gifts were already sold out), so on the phone this part has
# never run: it is fitted to the texts upstream reads, located by reading the whole frame rather than at upstream's PC
# positions, and the first screen that does not read exactly so stops with its frame saved and nothing more sent.
DETAIL_TEXT = "MaaNikki_Android_ShopDetailText"
DETAIL_TITLE = "商品详情"
CONFIRM_LABEL = "确认"
FREE_LABEL = "免费"
TOTAL_ZERO = re.compile(r"合计[0０]")
# Anywhere on a 商品详情 frame, what says the item is no free gift (a ¥ price, a purchase or top-up prompt) refuses
# the 确认; a total that is not 0 refuses through TOTAL_ZERO (a 合计 row must be exactly 「合计0」).
DETAIL_DANGER = re.compile("[¥￥]|充值|购买|开通")
# Where 确认's tap point may lie (x0, y0, x1, y1): the middle of the screen, clear of the bottom-left corner that may
# show the UID and of the screen edges (upstream's PC 确认: [505,495,275,70]).
CONFIRM_REGION = (300, 250, 980, 680)
# The 商品详情 popup's panel (x, y, w, h), game 3.0 (2026-12-07 05:25, the first one seen on the phone, 虹迹赠礼, one
# frame): the popup's rows lay within x 328-813, y 97-586 (商品详情, 本周限购1/1 and the description, the item counts,
# the gift's name, 「免费」, 「合计0」, 「确认」), and the shop beneath showed through left and right of it (the left
# rail, and the claimed card's own 「虹迹赠礼」 and 「免费」 at x 1073-1145). The popup's own texts are counted only
# inside this panel; the danger words and every 合计 row are still checked on the whole frame (detail_refused).
DETAIL_PANEL = (300, 85, 680, 530)
# The card tap: on the gift's title, read exactly once; the point inside the list area right of the rail and above the
# bottom-left corner (x >= 150, LIST_TOP < y <= CARD_TAP_BOTTOM).
CARD_TAP_LEFT, CARD_TAP_BOTTOM = 150, 640
DETAIL_WAIT = 5.0  # seconds after the card tap for 商品详情 to read whole
AFTER_CLAIM_WAIT = 10.0  # seconds after 确认 for the reward layer or the list
AFTER_LAYER_WAIT = 5.0  # seconds after closing the reward layer for the list
SOLD_AGAIN_S = 1.0  # the sold-out card read again this much later before the claim counts and its record is cleared
# Per game account (android.account.record_path): a 确认 sent for a gift and not yet seen to have landed (its card read
# sold out). Written right before the tap (RecordError: no tap); a later run that reads the card sold out clears it,
# one that reads it claimable again sends nothing for it.
PENDING_NAME = "weekly_gift_pending.json"
GIFT_KEYS = {"虹迹赠礼": "hongji", "芳馨赠礼": "fangxin", "星实置业之礼": "xingshi"}
PENDING_BROKEN = ("每周免费礼包的安卓领取记录（数据目录里的 config/android/accounts/<账号>/weekly_gift_pending.json）读不出或"
                  "写不进去；确认游戏里这周的礼包已经领过之后，删掉这个文件就会重置")
ACCOUNT_VOID = "开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有领取"


class PendingGift(claim_records.PendingRecord):
    """The 确认 taps sent for one game account and not yet seen to have landed (PENDING_NAME, keys GIFT_KEYS)."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME, GIFT_KEYS.values(), PENDING_BROKEN)


def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


def sent_inputs():
    """claim_records.sent_inputs (here, so that the tests can count this task's inputs)."""
    return claim_records.sent_inputs()


def tell_account(rt):
    """The game account on the HUD (account.identify, nothing sent): a Binding, the account.Unidentified that says why
    it cannot be told (only a claim needs it), or None when the run stopped."""
    from android import account
    try:
        return account.identify(rt)
    except account.Unidentified as error:
        return error


def is_stopped(rt) -> bool:
    from android.device import android_user_stop
    return rt.stopped or android_user_stop()


def bound(rt, told) -> bool:
    from android import account
    return isinstance(told, account.Binding) and told.valid(rt)


def pending_keys(rt, told) -> set:
    """The gifts recorded as sent for the account told at the start (none when it was not told or no longer holds:
    then nothing is claimed either); RecordError when the record cannot be read."""
    if not bound(rt, told):
        return set()
    pending = PendingGift(data_root(), told)
    try:
        exists = pending.path.exists()
    except OSError as error:
        raise RecordError(PENDING_BROKEN) from error
    return pending.keys() if exists else set()


def clear_landed(rt, told, name) -> None:
    """The card of ``name`` read sold out with a claim recorded for it: the record cleared, under its lock, only while
    the run is not stopped and the account told at the start still holds."""
    key = GIFT_KEYS[name]
    if key in pending_keys(rt, told):
        PendingGift(data_root(), told).clear(key, when=lambda: not is_stopped(rt) and told.valid(rt))


def detail_rows(recognize, raw=False):
    """Every text row read on the whole frame, ``(text without whitespace, box)``, or None when the read could not
    run; with ``raw`` the candidates below the hit threshold too (all_results: for the danger words, review
    p8-unit3-r1, finding 5)."""
    result = recognize(DETAIL_TEXT)
    if result is None:
        return None
    rows = [(re.sub(r"\s", "", text), box) for text, box in _rows(result)]
    if raw:
        for row in getattr(result, "all_results", None) or []:
            box = getattr(row, "box", None)
            if box is not None and len(box) == 4:
                rows.append((re.sub(r"\s", "", str(getattr(row, "text", "") or "")), [int(v) for v in box]))
    return rows


def detail_refused(recognize) -> bool:
    """A 商品详情 frame that says the item is no free gift whatever else it reads: a DETAIL_DANGER word on any row,
    raw candidates included, or a 合计 row that is not exactly 「合计0」. Such a frame stops at once, never waited past
    (review p8-unit3-r1, finding 4)."""
    rows = detail_rows(recognize, raw=True)
    return rows is None or any(DETAIL_DANGER.search(text) or (text.startswith("合计") and not TOTAL_ZERO.fullmatch(text))
                               for text, _box in rows)


def _below(box, other) -> bool:
    return box[1] >= other[1] + other[3] - 4


def detail_confirm(screen, recognize, name):
    """The 确认 box of 「name」's 商品详情 read whole on this frame, else None: the screen neither the HUD nor the quit
    dialog, no reward layer, nothing detail_refused on the whole frame, and among all rows read on the whole frame
    exactly one 「商品详情」 (wholly inside DETAIL_PANEL), exactly one 「name」 below it and exactly one 「免费」 below
    it among the rows wholly inside DETAIL_PANEL (the shop beneath shows both too), every 合计 row exactly 「合计0」 and exactly one of them, below the name,
    exactly one row holding 确认 and it exactly 「确认」, below the total, its centre inside CONFIRM_REGION, and no
    DETAIL_DANGER word on any row."""
    from android import mailbox
    if screen is None or screen.kind in ("hud", "quit_dialog") or mailbox.layer_seen(recognize):
        return None
    rows = detail_rows(recognize)
    if not rows or detail_refused(recognize):
        return None
    px, py, pw, ph = DETAIL_PANEL

    def in_panel(box):
        return px <= box[0] and box[0] + box[2] <= px + pw and py <= box[1] and box[1] + box[3] <= py + ph
    titles = [box for text, box in rows if text == DETAIL_TITLE]
    if len(titles) != 1 or not in_panel(titles[0]):
        return None
    title = titles[0]
    # Only the gift's name and 「免费」 also show on the shop beneath: those two are counted inside the panel.
    names = [box for text, box in rows if text == name and _below(box, title) and in_panel(box)]
    frees = [box for text, box in rows if text == FREE_LABEL and _below(box, title) and in_panel(box)]
    totals = [(text, box) for text, box in rows if text.startswith("合计")]
    confirms = [(text, box) for text, box in rows if CONFIRM_LABEL in text]
    if len(names) != 1 or len(frees) != 1 or len(totals) != 1 or len(confirms) != 1:
        return None
    (total_text, total), (confirm_text, confirm) = totals[0], confirms[0]
    if not TOTAL_ZERO.fullmatch(total_text) or confirm_text != CONFIRM_LABEL:
        return None
    if not (_below(total, names[0]) and _below(confirm, total)):
        return None
    x, y = touch_point(confirm)
    x0, y0, x1, y1 = CONFIRM_REGION
    return confirm if x0 <= x <= x1 and y0 <= y <= y1 else None


def detail_started(recognize) -> bool:
    """The 商品详情 title read somewhere on the frame (the popup, whole or not yet; None reads as not)."""
    rows = detail_rows(recognize)
    return bool(rows) and any(text == DETAIL_TITLE for text, _box in rows)


def own_band_row(text, box, title_box) -> bool:
    """The card's own 「免费」 in its own price band (a price row the card tap may sit next to)."""
    bx, by, bw, bh = _region(title_box, BAND)
    x, y, w, h = box
    return re.sub(r"\s", "", text) == FREE_LABEL and bx <= x and x + w <= bx + bw and by <= y and y + h <= by + bh


def card_box(recognize, name):
    """The box of 「name」's title when it is read exactly once among the gift titles on this frame, else None."""
    boxes = [box for text, box in _rows(recognize(GIFT_TITLE)) if text == name]
    return boxes[0] if len(boxes) == 1 else None


# Where a card is tapped (2026-12-07 05:15: 虹迹赠礼's title middle lay inside both the 回到顶部 zone and the zone of
# the paid card beside it, whose price read 「¥298￥396+」, 138 px wide): the point nearest the title's middle that
# clears every zone, inside upstream's own card click box (daily/shop.py card_click_box: from CARD_AIM_ABOVE above the
# title's top through the title, the card's art above it), at least CARD_AIM_INSET from its edges and CARD_AIM_CLEAR
# outside every zone, on a CARD_AIM_STEP grid. The zones themselves are unchanged (price_zones' rule: each price box BAND_HALF_WIDTH beyond both of its
# edges, and 回到顶部, grown by the margin).
CARD_AIM_INSET, CARD_AIM_STEP, CARD_AIM_ABOVE, CARD_AIM_CLEAR = 6, 2, 55, 6


def card_zones(recognize, box):
    """The no-touch zones for a tap on the card titled at ``box``: 回到顶部 and every price row but the card's own
    「免费」, as price_zones bands them; None when the price check could not run or did not read the card's own
    「免费」 (a read that missed it may have missed the prices beside it too, and a later read of the same frame could
    then band differently: Codex p8-unit7-r1, finding 1)."""
    prices = recognize(PRICE_GUARD)
    if prices is None:
        return None
    zones, own = [_grow(list(TOP_BUTTON), MARGIN)], False
    for text, (px, py, pw, ph) in _rows(prices):
        if own_band_row(text, [px, py, pw, ph], box):
            own = True
            continue
        left, right = px - BAND_HALF_WIDTH, px + pw + BAND_HALF_WIDTH
        zones.append(_grow([left, py - 8, right - left, ph + 16], MARGIN))
    return zones if own else None


def card_point(box, zones):
    """The tap point for the card titled at ``box`` (see CARD_AIM_ABOVE), or None when no point of that box clears
    every zone and lies in the list right of the rail and above the bottom-left corner."""
    x, y, w, h = box
    x0, y0 = touch_point(box)
    left, right = x + CARD_AIM_INSET, x + w - 1 - CARD_AIM_INSET
    top, bottom = y - CARD_AIM_ABOVE + CARD_AIM_INSET, y + h - 1 - CARD_AIM_INSET
    points = [(px, py) for px in range(left, right + 1, CARD_AIM_STEP) for py in range(top, bottom + 1, CARD_AIM_STEP)]
    points.append((x0, y0))
    for px, py in sorted(set(points), key=lambda p: ((p[0] - x0) ** 2 + (p[1] - y0) ** 2, -p[1], p[0])):
        if CARD_TAP_LEFT <= px and LIST_TOP < py <= CARD_TAP_BOTTOM and \
                not any(_overlaps([px, py, 1, 1], _grow(list(zone), CARD_AIM_CLEAR)) for zone in zones):
            return [px, py]
    return None


def card_ready(rt, name, told):
    """tap_on_page's ``accept`` for the tap on a claimable card, on both tap frames: the 商城 page on 甄选礼包, the
    card read whole and claimable (read_card), its title read exactly once, a tap point on it (card_point: in the list
    right of the rail and above the bottom-left corner, clear of every price zone but the card's own 「免费」 band),
    and the account told at the start still holding. Opening the card claims nothing: 商品详情 asks for 确认."""
    def accept(frame, recognize):
        box = card_box(recognize, name)
        if box is None or not on_gifts(frame, recognize) or not bound(rt, told):
            return False
        card = read_card(recognize, name, box)
        if card is None or card.state != "claimable":
            return False
        zones = card_zones(recognize, box)
        return zones is not None and card_point(box, zones) is not None
    return accept


def card_aim(name):
    """tap_on_page's ``aim`` for the card tap: card_point on that frame's reading of the title (None: refuse)."""
    def aim(_frame, recognize, box):
        zones = card_zones(recognize, box)
        return card_point(box, zones) if zones is not None else None
    return aim


def wait_detail(rt, name):
    """After the card tap: fresh frames until one reads 「name」's 商品详情 whole (detail_confirm). The gift list
    (the state being left), frames on which nothing is recognised and frames that read the 商品详情 title without the
    rest yet are waited through within DETAIL_WAIT; anything else stops at once, and a 商品详情 that never reads whole
    stops at the deadline, with that frame saved (the popup is left open: nothing is tapped on it)."""
    start = time.monotonic()
    while not rt.stopped:
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        late = requested - start >= DETAIL_WAIT
        if rt._frame_still_valid(frame):
            if detail_confirm(screen, recognize, name) is not None:
                return frame
            if detail_started(recognize):
                if detail_refused(recognize):
                    raise Stop(f"「{name}」的商品详情上有价格或购买的字样（或合计不是 0），没有点「确认」；弹窗还开着，"
                               "请手动关掉", [frame])
                if late:
                    raise Stop(f"「{name}」的商品详情和上游电脑版读到的不一样（手机上还没见过这个画面），没有点「确认」；"
                               "弹窗还开着，请手动关掉", [frame])
            elif late:
                raise Stop(f"点了「{name}」之后 {DETAIL_WAIT:g} 秒没有出现商品详情", [frame])
            elif not (shop_view(screen, frame, recognize) in ("gifts", "pending")):
                raise Stop(f"点了「{name}」之后出现了不该出现的画面（手机上还没见过领取的画面）", [frame])
        rt.pause(.3)
    return None


def partial_layer(screen, recognize) -> bool:
    """A frame of the 「恭喜获得」 layer with only part of it read (OCR flicker): unrecognised, no 「重复登录提醒」, the
    quit-title, 取消, modal-close, duck and back-arrow checks all ran and found nothing, one or both of the layer's title
    and hint read, but not the whole layer (mailbox.is_claim_layer). A whole layer refused for anything else (text
    around the point, the input strip, the account) is no such frame."""
    from android import mailbox
    if screen is None or screen.kind != "unknown" or actions.duplicate_login(recognize) is not False:
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, actions.HUD_DUCK, actions.BACK_ARROW):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    read = [actions._hit(recognize(node)) for node in (mailbox.LAYER_TITLE, mailbox.LAYER_HINT)]
    return any(read) and not all(read)


def after_claim(rt, name, told):
    """After 确认: the 「恭喜获得」 layer (mailbox.is_claim_layer) closed with one tap at redeem.DISMISS_POINT on two
    tap frames that both show the layer, nothing read around the point, its pixels plain, no input strip, the account
    still holding (as the mail claim closes it); or the list back without a layer (upstream skips a layer only when
    one shows). 商品详情 still showing and frames with nothing recognised are waited through within the waits; anything
    else stops with that frame. Returns ``(frame, recognize)`` of the settled list, or None when the run stopped."""
    from android import mailbox, redeem
    start, layer = time.monotonic(), False
    while not rt.stopped:
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if requested - start >= AFTER_CLAIM_WAIT:
            raise Stop(f"点了「{name}」的「确认」之后画面没有停在预期的地方（超时）", [frame])
        if rt._frame_still_valid(frame):
            if mailbox.is_claim_layer(screen, recognize):
                layer = True
                break
            view = shop_view(screen, frame, recognize)
            if view == "gifts":
                break
            # "absent": the 商城 page with the 甄选礼包 label not read (OCR flicker), waited through like "pending".
            if view not in ("pending", "absent") and not detail_started(recognize):
                raise Stop(f"点了「{name}」的「确认」之后出现了不该出现的画面（手机上还没见过）", [frame])
        rt.pause(.3)
    if rt.stopped:
        return None
    if layer:
        def accept(screen, recognize):
            return mailbox.is_claim_layer(screen, recognize) and mailbox.blank_at_point(recognize) and told.valid(rt)

        def dismiss():
            return pages.tap_on_layer(rt, f"领取「{name}」后的「恭喜获得」奖励层", accept, redeem.DISMISS_POINT,
                                      verify=lambda frame: not redeem.strip_open(frame) and mailbox.point_plain(frame))
        try:
            # A tap frame showing only part of the layer (partial_layer) with the account still told is decided again.
            if not pages.until_settled(rt, dismiss, lambda screen, frame, recognize: (
                    partial_layer(screen, recognize) and told.valid(rt)), UNREAD_WAIT):
                return None
        except pages.FrameMismatch as error:
            raise Stop(f"领取「{name}」之后：{error}", [error.frame]) from error
        return watch(rt, f"关掉领取「{name}」后的奖励层", ("gifts",), seconds=AFTER_LAYER_WAIT, settle=list_diff,
                     source=("pending",))
    return settled(rt, f"领取「{name}」")


def claim_gift(rt, frame, name, told):
    """「name」 read claimable on ``frame`` (the settled list): opened and claimed with one 确认 for the account told at
    the start, then seen sold out twice. Refused with nothing sent (Stop with ``frame``): an account that could not be
    told or no longer holds, a record that cannot be read (RecordError), a claim already recorded for this gift and
    not seen to land since. The card tap (navigation: 商品详情 asks for 确认) is a guarded tap_on_page on its title
    (card_ready on both frames, no second attempt). 确认 is tapped once, through pages.tap_on_layer on two fresh frames
    that both read the whole 商品详情 (detail_confirm, the point where each reads 确认, within tolerance) with no
    forbidden label near it and the account still holding; the record (PendingGift) is written before it and taken back
    only when the input count proves nothing went down. Returns ``(frame, recognize)`` of the list with the card sold
    out (the record cleared), or None when the run stopped."""
    from android import account
    if isinstance(told, account.Unidentified):
        raise Stop(f"{account.refusal(told)}，不知道是哪个账号的领取记录，没有领取「{name}」", [frame, *told.frames])
    if not bound(rt, told):
        raise Stop(ACCOUNT_VOID, [frame])
    key = GIFT_KEYS[name]
    pending = PendingGift(data_root(), told)
    if key in pending_keys(rt, told):
        raise Stop(f"之前点过一次「{name}」的「确认」，之后没有看到它售罄；为免重复，这次没有再点。如果其实没有领到，"
                   "请在游戏里手动领取一次，之后会自动恢复", [frame])
    try:
        if not pages.tap_on_page(rt, TITLE, GIFT_TITLE, override={"expected": f"^{re.escape(name)}$"},
                                 accept=card_ready(rt, name, told), retry=False, exact=True, aim=card_aim(name)):
            return None
    except pages.FrameMismatch as error:
        raise Stop(f"打开「{name}」时：{error}", [error.frame]) from error
    if wait_detail(rt, name) is None:
        return None

    def locate(screen, recognize):
        box = detail_confirm(screen, recognize, name)
        return touch_point(box) if box is not None and told.valid(rt) else None

    def accept(screen, recognize):
        return locate(screen, recognize) is not None
    screen, decided, recognize = pages.screen_now(rt)
    if decided is None:
        return None
    point = locate(screen, recognize)
    if point is None:
        raise Stop(f"「{name}」的商品详情没有停稳，没有点「确认」", [decided])
    pending.mark(key)  # before the tap: a record that cannot be written sends nothing
    before = sent_inputs()
    try:
        # The guard around the first point and around the whole 确认 box as read on each tap frame (review
        # p8-unit3-r1, finding 7: the tap goes to the point located on the confirming frame; fix check: keep both).
        def guard(screen, recognize):
            box = detail_confirm(screen, recognize, name)
            return pages._forbidden_near(recognize, [point[0], point[1], 1, 1]) or (
                pages._forbidden_near(recognize, box) if box is not None else "检查不了要点的地方附近有没有危险按钮")
        sent = pages.tap_on_layer(rt, f"「{name}」的商品详情", accept, point, locate=locate, guard=guard)
    except BaseException:  # a mismatch, a guard refusal, a stop, a device error: kept unless provably unsent
        claim_records.take_back_if_unsent(before, sent_inputs(), lambda: pending.clear(key))
        raise
    if not sent:
        claim_records.take_back_if_unsent(before, sent_inputs(), lambda: pending.clear(key))
        return None
    if is_stopped(rt):
        return None
    after = after_claim(rt, name, told)  # None or (None, None) when the run stopped (review p8-unit3-r1, finding 3)
    frame, recognize = after if after else (None, None)
    if frame is None:
        return None
    # The first read after the claim waits through the card still claimable (the list not updated yet) or not read
    # whole (its title or counter not read: card None or "unknown") on fresh settled frames within AFTER_LAYER_WAIT;
    # the second, a confirmation of a sold-out card, waits through an unread card only: claimable there contradicts it.
    for again, waiting in ((False, (None, "unknown", "claimable")), (True, (None, "unknown"))):
        if again:
            if not rt.pause(SOLD_AGAIN_S):
                return None
            frame, recognize = settled(rt, f"领取「{name}」之后再看一次")
            if frame is None:
                return None
        deadline = time.monotonic() + AFTER_LAYER_WAIT
        while True:
            box = card_box(recognize, name)
            card = read_card(recognize, name, box) if box is not None else None
            state = card.state if card is not None else None
            if state == "sold_out":
                break
            if state not in waiting or time.monotonic() >= deadline:
                raise Stop(f"领取「{name}」之后没有看到它售罄，没有再点", [frame])
            frame, recognize = settled(rt, f"领取「{name}」之后等它售罄")
            if frame is None:
                return None
    if not told.valid(rt):
        raise Stop("领取之后焦点变过，没法确认还是同一个账号", [frame])
    clear_landed(rt, told, name)
    return frame, recognize


def report(rt, cards) -> None:
    """One line per gift."""
    for name in GIFTS:
        card = cards[name]
        counter = (f"本周限购 {card.limit[0]}/{'?' if card.limit[1] is None else card.limit[1]}" if card.limit
                   else "限购数没读出")
        if card.state == "claimed":
            rt.log(f"每周免费礼包：领取了「{name}」（点了一次「确认」，之后看到它已售罄）。")
        else:
            rt.log(f"每周免费礼包：「{name}」本周已领取（已售罄，{counter}）。")


def run(rt) -> bool:
    from navigation.models import NavigationError
    cards = None
    try:
        start = []
        if not pages.to_hud(rt, rejected=lambda frame, reason: start.append((frame, reason)), single=True,
                            accept=recovery_arrow_clear):
            for frame, reason in start:  # the screen the task would not start from (e.g. a popup)
                rt.diagnostic("android_weekly_start", f"开始时不在大世界，也没法安全地回去：{reason}", image=frame)
            return fail(rt, "没能回到大世界")
        # The account on the HUD, nothing sent: only a claim needs it (a sold-out week is read and reported anyway).
        told = tell_account(rt)
        if told is None or rt.stopped:
            return False
        # HUD only, one attempt: a quit dialog, a modal or any other screen on either tap frame stops (FrameMismatch,
        # that frame saved); the named action (rt.key) would cancel a quit dialog and decide again.
        if not pages.tap_shortcut(rt, "shop"):
            return False
        if not open_gifts(rt):
            return False
        cards = scan(rt, told)
        if cards is None or rt.stopped:
            return False
        # The way back only after every gift was read: after a stop, a guard refusal or a fatal error (raised past
        # this point, e.g. the device stopped answering) nothing more is sent.
        if not leave(rt):
            return False
        if is_stopped(rt):
            return False
        report(rt, cards)  # only now, after the way back
    except RecordError as error:
        return fail(rt, str(error))
    except Stop as error:
        return stopped(rt, str(error), error.frames, detail=error.detail)
    except pages.FrameMismatch as error:  # a tap or swipe frame that was not the expected state: no retry
        return stopped(rt, str(error), [error.frame])
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError) as error:
        # The refusing frame when the refusal carries it, else a fresh one (saved here, not left to the generic
        # failure capture).
        frame = getattr(error, "frame", None)
        return stopped(rt, str(error), [frame] if frame is not None else [frame_now(rt)] if not rt.stopped else [],
                       detail=pages.diagnostic_reason(error))
    return True


def stopped(rt, reason, frames, detail=None) -> bool:
    """``reason`` for the user; ``detail`` (e.g. a guard refusal's OCR'd row) only in the saved failure scene."""
    for index, frame in enumerate(frame for frame in frames if frame is not None):
        rt.diagnostic(f"android_weekly_stop_{index}", detail or reason, image=frame)
    return fail(rt, reason)


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"每周免费礼包：{reason}，本项未完成。")
    return False

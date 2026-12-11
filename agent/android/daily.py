"""每日灵感 rewards on the Android client: 朝夕心愿 (MaaNikki_Zhaoxi) and 星海拾光 (MaaNikki_Xinghai) read the score and claim
the gift circles of the reward column that are lit, and nothing else.

HUD (the game account told there, account.identify: nothing sent) -> 奇想日历 shortcut (pages.tap_shortcut, this task's
danger words read with the shared ones) -> the card's label on 奇想日历 -> 每日灵感 on that card's tab -> the score and
the five circles read the same on settled frames -> each lit circle, from the bottom, one tap -> the 「恭喜获得」 layer
closed by one tap on blank space -> back to the HUD by the back arrows of 每日灵感 and 奇想日历 only.

Both tasks first read every wish whose value label can be read (android.wish_scan: one tap per label only selects
that wish, the panel shows its description; classified with upstream's rules copied as wish_rules) and report a plan:
what each wish is, what this run's switches do for it, which switch would add what, what Android cannot do yet. No
wish is done by that reading, and 立即前往, 星光小铺, the green check at the bottom right of
朝夕心愿, the realm challenge, ability plans and every other subtask of the PC task are never touched (they spend,
commit or need open-world navigation). The PC task's options are not read (an Android start submits none).

What the device frames show (1280x720, survey of 2026-11-26): 奇想日历 has the 朝夕心愿 card's label ~[178,366,91,28] and
the 星海拾光 card's label ~[178,645,92,30]; a tap on either label opens 每日灵感 on that tab. 每日灵感: left tabs 朝夕心愿
~[44,182,88,28] and 星海拾光 ~[45,317,88,28], the selected one on a gold cell (0.44-0.49 of the label box gold, the other
0.000); 「每日4点刷新」 ~[1115,55,103,23]; the reward column's five circles at x ~1198, y ~429/359/289/219/149 (100 to 500
points, from the bottom). Game 3.0 (device session 2, 2026-12-01: the rest of this paragraph holds there, the calendar
labels sit ~13 px further right) moved the score: no longer under the circles (that place shows a ticket counter, e.g.
「6/1」) but drawn as 「100」 and a four-point star (the pointer) just left of the circle it has reached (digits
~[1094,415,42,28], pointer ~[1138,414,32,32] beside the 100 circle), and not at all at 0 (星海拾光 at 0: no pointer,
every circle navy; upstream's PC 3.0 reader, agent/daily/score.py, describes the same); read_score has the rules. The
description panel at the bottom belongs to the selected wish: its button at the bottom right is a green check
~(1170,680) for some wishes of 朝夕心愿 and 「立即前往」 ~[1076,678,104,28] for others and on 星海拾光 (never tapped;
DAILY_WORDS blocks a tap near 立即前往); 星海拾光 also shows 「星光小铺」 ~[37,668,75,22] (never tapped). Which tab's
content shows is told by 星光小铺 and the colour of the panel's large star icon (STAR_BOX).

The circles: not yet reached, a navy face with a white gift; reached and not claimed (seen once, 100 on 朝夕心愿), a
larger peach face with a gold rim and a white gift, joined to the score star by a gold line; claimed (device run 2, the
same circle after its claim; game 3.0, device session 3c, the same look), a bronze face with a cream check mark over
the faded gift (circle_look has the numbers). Device run 2 and session 3c (3.0): the tap on the lit circle brought up
the 「恭喜获得」 layer, closed by the one tap at DISMISS_POINT; the circle then read claimed, with its reward preview
(three item tiles in a dark frame, ~[925,399,245,88], left of the circle) left open beside it (2.11: a back arrow then
left the page as usual, run 3; not yet seen on 3.0). On 3.0 that preview covers the score's digits and pointer (the
pointer is not found: preview_open, read_view). Never seen: two or more lit circles at once (whether a tap on the next
circle claims it while a preview is open: the task stops after the first claim when a preview is open), 星海拾光 with
anything lit, and 每日灵感 reopened after a claim on 3.0 (the claimed circle with the pointer beside it).
The score agrees with the circles: the circles up to score/100 are reached (lit or claimed), the rest are not; a view
that disagrees, has its score covered by a preview, or shows a circle of any other look is not acted on (it stops,
with the frame, once the page has had time to settle). After a claim only, a score covered by the preview of the
claimed circle is explained when the score before the claim put the pointer beside that very circle (claim).

Every tap is decided and confirmed on two fresh focus-confirmed frames showing the whole expected state (pages
helpers with retry=False), never next to a forbidden word (pages.FORBIDDEN) or a DAILY_WORDS word; a claim tap is
never repeated. After a claim, the frames must show the same view with that circle still lit (not yet), that circle
claimed (success once settled; the score read as before or covered by that circle's preview), the 「恭喜获得」
layer with 每日灵感 on that tab beneath it (one tap at DISMISS_POINT; layer_over_tab on every frame that shows the layer, before and after that tap, and on both tap frames) or, briefly,
nothing recognised; the first frame that is anything else (a reward layer over anything else among them) stops the
task with that frame saved and nothing more sent. On the way back, the 每日灵感 back arrow needs that tab on the frame
that decides and on both tap frames; while it takes effect, another tab or a reward layer stops; and the frame that
shows the page gone must itself be 奇想日历 or the HUD. A start on 每日灵感 goes back by the arrow bound to the tab the
start frame showed, with the same wait (to_hud): also with a reward preview open (shown_tab does not read the score;
session 3c left the game there), and a page that does not leave after that one arrow is refused with its frame.
Wherever a tab is required (settling, after a claim), a frame of 每日灵感 showing another tab stops even when its
score cannot be read (shown_tab does not need the score); a frame showing the tab with the other tab's score pointer
in its column ("mixed", classify) makes settling start over and stops after a claim. Every back arrow (the way back and the start's) is also
guarded by DAILY_WORDS on both tap frames, and a start that left 每日灵感 may only go on to 奇想日历 and the HUD.

A frame of the expected page whose needed text OCR did not read (a scene particle beside it: client run 5,
2026-12-07, on the redeem row) is not settled yet, never a wrong screen: the card, tab, claim, dismissal and back arrow
taps are decided again on fresh frames within their own wait (pages.until_settled; both tap frames still need the whole
state), and the waits read 每日灵感 not settled, or the layer with one of its texts unread (partial_layer), until their
deadline. Another page, a popup, another tab, a mixed column or a reading other than the one decided on stop at once.

With the task's photo switch on (options.DAILY_PHOTO, off by default), today's one photo is taken from the HUD
after the wishes are read, then 奇想日历 opens again (android.photo: once a game day per account, shared by both tasks).
With 星海拾光's like switch on (options.XINGHAI_LIKE, off by default), today's one like on 星绘图册's first card is
given from the HUD after that (android.lookbook: once a game day per account; it costs no vote). Since 12-10 a switch
that is on acts only when an unfinished wish it fulfils was read on this page, or some wish could not be read (the
switch is the user's consent); a finished one read, or every wish read and none asking, skips it
(android.wish_scan.wanted, one report line either way).

A claim sent and not yet seen to land survives a stop (PENDING_NAME per game account, claim_records): a circle found
lit while its claim is pending is not tapped again (review p7-daily-r1, 1).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import re
import time

import cv2
import numpy as np

from android import actions, claim_records, lookbook, pages, photo
from android.claim_records import RecordError

TITLE, CALENDAR = "每日灵感", "奇想日历"
ZHAOXI, XINGHAI = "zhaoxi", "xinghai"
MODES = (ZHAOXI, XINGHAI)
NAMES = {ZHAOXI: "朝夕心愿", XINGHAI: "星海拾光"}
CARD_NODES = {ZHAOXI: "MaaNikki_Android_CalendarZhaoxiCard", XINGHAI: "MaaNikki_Android_CalendarXinghaiCard"}
TAB_NODES = {ZHAOXI: "MaaNikki_Android_DailyZhaoxiTab", XINGHAI: "MaaNikki_Android_DailyXinghaiTab"}
REFRESH = "MaaNikki_Android_DailyRefresh"
SCORE = "MaaNikki_Android_DailyScore"
SCORE_POINTER = "MaaNikki_Android_DailyScorePointer"  # 朝夕心愿's star left of the reached circle (game 3.0)
SCORE_POINTER_XINGHAI = "MaaNikki_Android_DailyScorePointerXinghai"  # 星海拾光's sparkle there (2026-12-05)
CIRCLE_LIT = "MaaNikki_Android_DailyCircleLit"  # the lit face by colour: 1048-1285 px on lit circles, <= 363 claimed
SHOP_LABEL = "MaaNikki_Android_XinghaiShop"
DAILY_WORDS = "MaaNikki_Android_DailyWords"  # 立即前往, 星光小铺 (seen), 购买, 升级 (not seen on these pages)
DAILY_PATTERN = "前往|小铺|购买|升级"  # DAILY_WORDS' expected, for the HUD shortcut's single OCR (pages.tap_shortcut)
LAYER_TITLE = "MaaNikki_Android_RewardLayerTitle"  # android_monthly.json: 「恭喜获得」
LAYER_HINT = "MaaNikki_Android_RewardLayerHint"  # 「点击空白区域继续」
WISH_LABEL = "MaaNikki_Android_DailyWishLabel"  # a wish's value label 「100」/「200」/「300」 (android.wish_scan; roi overridden)
NODES = (*CARD_NODES.values(), *TAB_NODES.values(), REFRESH, SCORE, SCORE_POINTER, SCORE_POINTER_XINGHAI, CIRCLE_LIT,
         SHOP_LABEL, DAILY_WORDS, WISH_LABEL, photo.SHUTTER)

POINTERS = {ZHAOXI: SCORE_POINTER, XINGHAI: SCORE_POINTER_XINGHAI}

TAB_LABELS = {ZHAOXI: (44, 182, 88, 28), XINGHAI: (45, 317, 88, 28)}
TAB_SELECTED, TAB_OFF = .3, .05
# The large star icon at the bottom left of the description panel: gold on 朝夕心愿 (0.22-0.24 of STAR_BOX, lavender
# 0.03-0.04), white and lavender on 星海拾光 (lavender 0.58, gold 0.07), whichever wish is selected.
STAR_BOX = (190, 610, 70, 60)
STAR_GOLD, STAR_LAVENDER, STAR_OTHER = .15, .4, .12
CIRCLE_X = 1198
CIRCLE_YS = (429, 359, 289, 219, 149)  # 100, 200, 300, 400, 500 points
CIRCLE_HALF = 26  # CIRCLE_LIT's region around a circle's centre
# The score's digits are read from SCORE_DIGITS_LEFT to the pointer's left edge (plus a few pixels), 32 px tall around
# its centre; the pointer's centre must lie within POINTER_ROW_SLACK of the circle the digits name (3.0 frames: the
# pointer's centre at y 430 beside the 100 circle at 429). A wish bottle's own value label (a star, then 「100」) can
# hang right beside a circle (3.0 frames: 「100」 at y ~362, next to the 200 circle), hence the pointer first.
# Each tab draws its own pointer: 朝夕心愿 a gold star, 星海拾光 a white and lavender four-point sparkle (device session 7,
# 2026-12-05: 星海拾光 at 500, the sparkle's box [1136,135,32,32] beside the 500 circle; the gold star's template scores
# 0.43-0.44 on it). Each has its own node (POINTERS) at the same region and threshold, and a tab's score is read only
# with its own pointer: the other tab's pointer found in the column means the column is not this tab's (a tab switch
# half drawn: Codex p7-fit review round 1, finding 1): such a frame has no score and no view, whatever its circles
# or a preview show; classify calls it "mixed", which only the waits for a page opening or a tab switch take as a
# transition (wait_state's ``mixed``; settle starts over after it), everything else stops on it (the claim, the
# dismissal, the calendar wait, left_page), and no back arrow is tapped on it (on_own_column; review rounds 2-3).
# In the region, on the 1,124 saved frames,
# the sparkle's template scores at most 0.69 where no sparkle is (0.69 on the gold star), the star's at most 0.47 where
# no star is. Only the 500 place has shown the sparkle so far.
# The digits right before the pointer are the score: a wish bottle's value label drifting beside the score (12-10
# 05:03-05:04, the 200 bottle's 「★200」 up to ~15 px above-left of the score 「200」 at 200 points) runs into the box,
# and the OCR reads one row 「2200」 or 「20200」 (risk 398: no score on most frames, so neither the settle nor the claim's
# tap frames held). At most SCORE_PREFIX_MAX stray digits before the last three are left out; the last three must
# still name the circle beside the pointer.
SCORE_DIGITS_LEFT = 1086
SCORE_PREFIX_MAX = 3
SCORE_TEXT = re.compile(r"[0-9]{0,%d}([1-5]00)" % SCORE_PREFIX_MAX)
POINTER_ROW_SLACK = 10
# The reward preview a tap on a circle opens left of it, its item tiles in a dark frame, left open after the claim and
# the layer. Seen twice: game 3.0 device session 3c (朝夕心愿, three tiles, ~[925,399,245,88] beside the claimed 100
# circle at y 429: the top at circle - 30) and the whole-preset client run of 2026-12-06 19:04 (星海拾光, two tiles,
# ~[1000,385,170,88] beside the claimed 100 circle: the top at circle - 44). The same height and right edge; the top at
# another offset and the left edge by the number of tiles. Its frame is told by three thin light lines, each pixel
# PREVIEW_LINE brighter than both pixels PREVIEW_GAP px away across the line (2: above the 19:04 preview the background
# is bright 3 px out, but the line's own dark rim lies 1-2 px either side): the top, searched at every y from circle +
# PREVIEW_TOPS[0] to circle + PREVIEW_TOPS[1], and the bottom PREVIEW_HEIGHT below it (PREVIEW_SLACK px either way),
# both along x PREVIEW_SPAN (the part both previews cover); the right (x PREVIEW_RIGHT, PREVIEW_SLACK either way) along
# y top + 5 to bottom - 4. Session 3c's crop: top 1.00 (y 398), bottom 1.00 (486), right 0.97; the 19:04 frame (a JPEG
# failure record): top 0.78 (386), bottom 1.00 (472), right 1.00 (the left sides show the background through and are
# not used). Only the 100
# circle's preview has been seen; the others are assumed at the same offsets.
PREVIEW_TOPS, PREVIEW_HEIGHT, PREVIEW_RIGHT, PREVIEW_SPAN = (-50, -24), 87, 1169, (1012, 1160)
PREVIEW_LINE, PREVIEW_SHARE, PREVIEW_SLACK, PREVIEW_GAP = 25, .6, 2, 2
LOCKED, LIT, CLAIMED, UNKNOWN = "locked", "lit", "claimed", "unknown"
# The card scan (朝夕心愿 only; upstream DailyRun.scan reads each card's description by clicking the card and reading
# detail_roi [350,595,685,75], classified by agent/daily/planner.py, copied as wish_rules). On the phone the panel shows
# the selected wish's description only (device slot 1, 2026-12-05 21:37: two lines at [365,599,467,23] and
# [364,627,634,24] on 朝夕心愿, [349,597,824,28] and [350,627,374,24] on 星海拾光; the quote's author at y ~680 and 立即前往
# at y ~678 lie below WISH_DETAIL); the five wish bottles show only their points (「100」, 「200」), drifting as they
# float.
# selected here); since 12-10 each wish is selected by its value label (android.wish_scan).
WISH_DETAIL = [340, 588, 880, 72]
# A description no rule classifies keeps one frame as a local failure record (UIDs masked; risk 320).
WISH_UNKNOWN_STAGE = "android_wish_unknown_0"
# A claim sent and not yet seen to land survives a stop (review p7-daily-r1, 1; claim_records): per game account
# (told on the HUD before the shortcut), the keys "<tab>:<circle index>" in PENDING_NAME, written right before the
# claim tap, taken back only when the input count proves the tap did not go out, cleared when that circle is seen
# claimed (or not reached, when it was sent on an earlier game day) on the account told at the start. A circle found
# lit while its claim is pending stops without a tap.
PENDING_NAME = "daily_pending.json"
PENDING_BROKEN = ("朝夕心愿/星海拾光的安卓领取记录（数据目录里的 config/android/accounts/<账号>/daily_pending.json）读不出或写不进去；"
                  "确认游戏里两个页签已达成的奖励都领过之后，删掉这个文件就会重置")
LOOK_NAMES = {LOCKED: "未达成", LIT: "可领取", CLAIMED: "已领取", UNKNOWN: "认不出"}
SETTLE_SECONDS = 1.0
OPEN_WAIT = 6
TRANSITION_ALLOWANCE = 1.5
CLAIM_WAIT = 8
AFTER_DISMISS_WAIT = 5
# The reward layer's dismissal tap: in the layer's blank bottom band (as (600,705) in the monthly and redeem tasks)
# and, on the saved 每日灵感 frames of both tabs, >= 50 px below the description's last line, >= 240 px right of the
# quote's author (whose length varies: 「——满载而归的搭配师」 ends at x ~555, too close to (600,705)) and >= 240 px
# left of 立即前往.
LAYER_REDECIDE = 2  # risk 712: a dismiss tap refused on a frame that is still the whole layer, decided again
LAYER_AGAIN = 1.5  # risk 712: seconds after a dismiss tap before a reward layer seen again is the next tier's
DISMISS_POINT = (800, 705)
DISMISS_CLEAR = [690, 662, 220, 58]  # no text may be read here on either tap frame
# Beneath the 「恭喜获得」 layer the page is blurred (Gaussian, sigma ~4) and dimmed: per channel ~0.33 x + 8-37 above
# y 240, ~0.14-0.26 x + 35-75 in the layer's band (y 240-460), as fitted on 奇迹之旅 device run 1 (the layer frame against
# the page frame: mean error ~1 level above the band, 2-3.5 in it). No layer over 每日灵感 has been saved (device run 2
# closed it without a frame), so these thresholds come from the 每日灵感 device frames put under that fit
# (scripts/fixtures/android/daily_layer_*.jpg): the selected tab's gold cell (UNDER_CELLS, hue 8-30, saturation >= 60)
# 0.82 warm on 朝夕心愿, 0.36-0.72 on 星海拾光 (in the band; three fits of the band), the other cell 0.00-0.12; the
# 500 and 400 gift circles of the reward column glow (gift_glow: centre minus ring brightness) 30-46 on both tabs,
# whatever the circles show. On the 奇迹之旅 layer frame the cells read 0.84 / 0.36 and the glow -9 / 9 (its gold
# chest frame there), on the redeem success layer the glow 6-7.
UNDER_CELLS = {ZHAOXI: (40, 120, 110, 95), XINGHAI: (40, 255, 110, 95)}
UNDER_ON, UNDER_OFF = {ZHAOXI: .5, XINGHAI: .2}, {ZHAOXI: .25, XINGHAI: .1}  # the expected cell; the other cell
UNDER_GLOW = 15
_YY, _XX = np.mgrid[-22:23, -22:23]
_RADIUS = np.hypot(_XX, _YY)
_CENTRE, _INNER, _OUTER = _RADIUS < 7, (_RADIUS >= 10) & (_RADIUS <= 16), (_RADIUS >= 13) & (_RADIUS <= 19)
_GY, _GX = np.mgrid[-34:35, -34:35]
_GLOW_RADIUS = np.hypot(_GX, _GY)
_GLOW_CENTRE, _GLOW_RING = _GLOW_RADIUS <= 8, (_GLOW_RADIUS >= 28) & (_GLOW_RADIUS <= 34)


def _fraction(frame, box, lower, upper) -> float:
    x, y, w, h = box
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    return cv2.countNonZero(cv2.inRange(hsv, lower, upper)) / (w * h)


def tab_gold(frame, mode) -> float:
    return _fraction(frame, TAB_LABELS[mode], (10, 40, 100), (35, 200, 255))


def star_colours(frame):
    """``(gold, lavender)`` shares of STAR_BOX."""
    return (_fraction(frame, STAR_BOX, (10, 60, 120), (35, 255, 255)),
            _fraction(frame, STAR_BOX, (120, 20, 150), (160, 255, 255)))


def warm_share(frame, box) -> float:
    return _fraction(frame, box, (8, 60, 0), (30, 255, 255))


def gift_glow(frame, index) -> float:
    """How much brighter the centre of circle ``index`` is than a ring around it (beneath the layer the white gift
    is a blurred glow)."""
    x, y = CIRCLE_X, CIRCLE_YS[index]
    value = cv2.cvtColor(frame[y - 34:y + 35, x - 34:x + 35], cv2.COLOR_BGR2HSV)[..., 2].astype(float)
    return float(value[_GLOW_CENTRE].mean() - value[_GLOW_RING].mean())


def layer_over_tab(frame, mode) -> bool:
    """每日灵感 on ``mode``'s tab beneath the reward layer, positively: ``mode``'s tab cell gold and the other tab's
    cell not, and the 500 and 400 gift circles glowing in the reward column (UNDER_CELLS has the numbers)."""
    if not all(gift_glow(frame, index) >= UNDER_GLOW for index in (3, 4)):
        return False
    return all(warm_share(frame, UNDER_CELLS[tab]) >= UNDER_ON[mode] if tab == mode else
               warm_share(frame, UNDER_CELLS[tab]) <= UNDER_OFF[mode] for tab in MODES)


def circle_measures(frame, index):
    """``(white, navy, warm, bronze)``: the white share of the circle's centre (the gift), the navy share of its inner
    ring, the warm (peach and gold) share of its outer ring, the bronze share of its inner ring."""
    x, y = CIRCLE_X, CIRCLE_YS[index]
    hsv = cv2.cvtColor(frame[y - 22:y + 23, x - 22:x + 23], cv2.COLOR_BGR2HSV)
    h, s, v = (hsv[..., k].astype(int) for k in range(3))
    white = ((s <= 60) & (v >= 190))[_CENTRE].mean()
    navy = ((h >= 105) & (h <= 135) & (s >= 50) & (v >= 40) & (v <= 170))[_INNER].mean()
    warm = ((h <= 30) & (s >= 35) & (v >= 120))[_OUTER].mean()
    bronze = ((h >= 5) & (h <= 25) & (s >= 50) & (v >= 85) & (v <= 170))[_INNER].mean()
    return float(white), float(navy), float(warm), float(bronze)


def circle_look(frame, index) -> str:
    """LOCKED (navy face, white gift: inner ring 0.99 navy, centre 0.74-0.84 white on the device frames), LIT (peach
    face, gold rim, white gift: outer ring 0.84-0.98 warm, centre 1.00 white, no navy), CLAIMED (bronze face, the
    gift faded under a cream check mark: inner ring 0.92-0.99 bronze, centre 0.39-0.40 white, no navy; a lit circle
    reads 0.19-0.31 bronze) or UNKNOWN (anything else)."""
    white, navy, warm, bronze = circle_measures(frame, index)
    if white >= .5 and navy >= .9 and warm <= .02:
        return LOCKED
    if white >= .5 and warm >= .7 and navy <= .02:
        return LIT
    if white <= .6 and bronze >= .7 and navy <= .02:
        return CLAIMED
    return UNKNOWN


def _line_share(value, horizontal, at, span, slack=PREVIEW_SLACK) -> float:
    """The best share, within ``slack`` of ``at``, of a line's pixels brighter by PREVIEW_LINE than both pixels
    PREVIEW_GAP px away across it (a row at y ``at`` over x ``span``, or a column at x ``at`` over y ``span``)."""
    best = 0.
    for pos in range(at - slack, at + slack + 1):
        if horizontal:
            line, before, after = (value[y, span[0]:span[1]] for y in (pos, pos - PREVIEW_GAP, pos + PREVIEW_GAP))
        else:
            line, before, after = (value[span[0]:span[1], x] for x in (pos, pos - PREVIEW_GAP, pos + PREVIEW_GAP))
        best = max(best, float((line - np.maximum(before, after) >= PREVIEW_LINE).mean()))
    return best


def preview_measures(frame, index):
    """``(top, bottom, right)``: the shares of the reward preview's frame lines beside circle ``index``, for the top
    line's position (searched over PREVIEW_TOPS) where the weaker of top and bottom is strongest."""
    y = CIRCLE_YS[index]
    first, last = y + PREVIEW_TOPS[0], y + PREVIEW_TOPS[1]
    y0, x0 = first - PREVIEW_SLACK - 3, PREVIEW_SPAN[0]  # a band around the frame lines, in its own coordinates
    band = frame[y0:last + PREVIEW_HEIGHT + PREVIEW_SLACK + 4, x0:PREVIEW_RIGHT + PREVIEW_SLACK + 4]
    value = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)[..., 2].astype(int)
    span = (0, PREVIEW_SPAN[1] - x0)
    best = None
    for top in range(first - y0, last - y0 + 1):
        lines = (_line_share(value, True, top, span, slack=0), _line_share(value, True, top + PREVIEW_HEIGHT, span))
        if best is None or min(lines) > min(best[1]):
            best = (top, lines)
    top, (top_share, bottom_share) = best
    right = _line_share(value, False, PREVIEW_RIGHT - x0, (top + 5, top + PREVIEW_HEIGHT - 4))
    return top_share, bottom_share, right


def preview_open(frame, index) -> bool:
    """The reward preview of circle ``index`` open beside it, positively (all three frame lines)."""
    return all(share >= PREVIEW_SHARE for share in preview_measures(frame, index))


def circle_roi(index):
    return [CIRCLE_X - CIRCLE_HALF, CIRCLE_YS[index] - CIRCLE_HALF, 2 * CIRCLE_HALF, 2 * CIRCLE_HALF]


@dataclass(frozen=True)
class View:
    """One frame of 每日灵感 settled on one tab: the tab, the score, the five circles' looks (index 0: 100 points) and
    the circle whose reward preview is open (None: none). The score is None when no pointer was found while a preview
    is open: it may be under the preview (session 3c), so it is not read as 0."""
    tab: str
    score: int | None
    circles: tuple
    preview: int | None = None

    def consistent(self) -> bool:
        """The circles agree with the score: the first score/100 reached (lit, or claimed: the 2.11 look, which game
        3.0 showed the same in device session 3c), the rest not reached. A covered score never agrees: such a view
        never settles, authorizes no claim and no tab switch."""
        if self.score is None:
            return False
        reached = self.score // 100
        return all(look in (LIT, CLAIMED) for look in self.circles[:reached]) \
            and all(look == LOCKED for look in self.circles[reached:])

    def score_text(self) -> str:
        return "被奖励预览挡住" if self.score is None else str(self.score)

    def describe(self) -> str:
        text = "、".join(f"{(index + 1) * 100} 分{LOOK_NAMES[look]}" for index, look in enumerate(self.circles))
        return text if self.preview is None else f"{text}（{(self.preview + 1) * 100} 分的奖励预览开着）"


def other_pointer(recognize, mode):
    """Whether the other tab's pointer is in the reward column (None: the check could not run)."""
    result = recognize(POINTERS[XINGHAI if mode == ZHAOXI else ZHAOXI])
    return None if result is None else actions._hit(result)


def on_own_column(frame, recognize, mode) -> bool:
    """``mode``'s tab shown (shown_tab) and the other tab's pointer positively not in the reward column: a frame a
    back arrow bound to ``mode`` may be tapped on (Codex p7-fit review round 2, finding 1)."""
    return shown_tab(frame, recognize) == mode and other_pointer(recognize, mode) is False


def mixed_column(frame, recognize) -> bool:
    """A frame of 每日灵感 showing one tab (shown_tab) with the other tab's pointer positively in the reward column."""
    mode = shown_tab(frame, recognize)
    return mode is not None and other_pointer(recognize, mode) is True


def read_score(recognize, mode):
    """The score of ``mode``'s tab as game 3.0 shows it: 0 when neither tab's pointer is in the reward column (both
    checks ran and found none: 3.0 draws nothing at 0); else the digits read just left of ``mode``'s own pointer, whose
    last three (SCORE_TEXT) must be 100-500 and name the circle the pointer sits beside. None when a check could not
    run, the other tab's pointer is in the column (not this tab's column: Codex p7-fit review rounds 1-3) or the
    digits do not fit (unreadable, more than SCORE_PREFIX_MAX digits before the last three, or beside another
    circle). A pointer missed while circles are reached reads 0 and View.consistent
    refuses it."""
    pointer, other = recognize(POINTERS[mode]), other_pointer(recognize, mode)
    if pointer is None or other is None or other:
        return None
    if not actions._hit(pointer):
        return 0
    x, y, _w, h = actions._box(pointer)
    centre = y + h / 2
    result = recognize(SCORE, {"roi": [SCORE_DIGITS_LEFT, round(centre) - 16, max(1, x + 4 - SCORE_DIGITS_LEFT), 32]})
    if not actions._hit(result):
        return None
    match = SCORE_TEXT.fullmatch(actions._text(result).strip())
    if match is None:
        return None
    score = int(match.group(1))
    return score if abs(CIRCLE_YS[score // 100 - 1] - centre) <= POINTER_ROW_SLACK else None


def shown_tab(frame, recognize) -> str | None:
    """The tab a frame already recognised as 每日灵感 shows: exactly one tab selected and that tab's content showing,
    else None."""
    selected = [mode for mode in MODES
                if actions._hit(recognize(TAB_NODES[mode])) and tab_gold(frame, mode) >= TAB_SELECTED]
    if len(selected) != 1 or any(tab_gold(frame, mode) > TAB_OFF for mode in MODES if mode != selected[0]):
        return None
    mode = selected[0]
    shop, (gold, lavender) = actions._hit(recognize(SHOP_LABEL)), star_colours(frame)
    content = (not shop and gold >= STAR_GOLD and lavender <= STAR_OTHER) if mode == ZHAOXI else \
        (shop and lavender >= STAR_LAVENDER and gold <= STAR_OTHER)
    return mode if content else None


def read_view(frame, recognize) -> View | None:
    """The page's state on a frame already recognised as 每日灵感, or None when it is not settled on exactly one tab
    with that tab's content, the reward column's label and a score showing (or, with a preview open, neither pointer
    found: score None, View has the rule)."""
    mode = shown_tab(frame, recognize)
    if mode is None or not actions._hit(recognize(REFRESH)):
        return None
    score = read_score(recognize, mode)
    if score is None:
        return None
    preview = next((index for index in range(len(CIRCLE_YS)) if preview_open(frame, index)), None)
    return View(mode, None if score == 0 and preview is not None else score,
                tuple(circle_look(frame, index) for index in range(len(CIRCLE_YS))), preview)


def daily_word_near(recognize, box) -> str | None:
    """A DAILY_WORDS label (full OCR box on the whole frame) within pages.FORBIDDEN_MARGIN of ``box``."""
    result = recognize(DAILY_WORDS)
    if result is None:
        return "检查不了要点的地方附近有没有危险按钮"
    if not getattr(result, "hit", False):
        return None
    for row in pages._rows(result):
        if pages._within_margin([int(v) for v in getattr(row, "box", None) or []], [int(v) for v in box]):
            return str(getattr(row, "text", "") or "危险按钮")
    return None


def guarded_accept(node, check=None, override=None):
    """``accept(frame, recognize)`` for pages.tap_on_page: no DAILY_WORDS label near the target ``node`` (refused as
    a guard, with that frame) and, when given, ``check(frame, recognize)``."""
    def accept(frame, recognize):
        result = recognize(node, override) if override else recognize(node)
        if not actions._hit(result):
            return False
        word = daily_word_near(recognize, actions._box(result))
        if word:
            raise pages.GuardRefusal(f"要点的地方旁边有「{word}」，没有点，任务停止", frame)
        return check is None or bool(check(frame, recognize))
    return accept


def is_reward_layer(screen, recognize) -> bool:
    """The 「恭喜获得」 layer's texts, positively: no page, HUD, modal or quit dialog recognised, the quit and modal
    checks ran and found nothing, the layer's title and its bottom hint read. Over any page: whether 每日灵感 is
    beneath it is layer_over_tab's question, asked before the layer is tapped."""
    if screen is None or screen.kind != "unknown":
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    return actions._hit(recognize(LAYER_TITLE)) and actions._hit(recognize(LAYER_HINT))


def blank_at_dismiss(recognize) -> bool:
    """No text read around DISMISS_POINT and no DAILY_WORDS label near it (both checks ran). A single character is
    the OCR's reading of empty background, not a label (as in redeem.blank_at_dismiss)."""
    result = recognize(actions.PAGE_TITLE, {"roi": DISMISS_CLEAR, "expected": ".+"})
    if result is None or daily_word_near(recognize, [*DISMISS_POINT, 1, 1]):
        return False
    rows = pages._rows(result) if getattr(result, "hit", False) else []
    return not any(len(str(getattr(row, "text", "") or "").strip()) >= 2 for row in rows if row is not None)


def partial_layer(screen, frame, recognize, mode) -> bool:
    """A frame of the 「恭喜获得」 layer over ``mode``'s tab (layer_over_tab) on which only one of its two texts is
    read (OCR flicker): no page, HUD, modal or quit dialog recognised. Waited through, never tapped on."""
    if screen is None or screen.kind != "unknown" or not layer_over_tab(frame, mode):
        return False
    for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):
        result = recognize(node)
        if result is None or actions._hit(result):
            return False
    return actions._hit(recognize(LAYER_TITLE)) != actions._hit(recognize(LAYER_HINT))


def titled(screen, title) -> bool:
    """A page whose OCR'd title is ``title``, whitespace aside (actions.same_title: 「奇想 日历」 is 奇想日历; review
    p7-daily-r3). Every title comparison of this task goes through it or same_title."""
    return screen is not None and screen.kind == "page" and actions.same_title(screen.title, title)


def classify(rt, screen, frame, recognize):
    """``(kind, view)`` for one frame: "view" (每日灵感 settled on a tab), "mixed" (每日灵感 on one tab with the other
    tab's pointer in its reward column: mixed_column), "unsettled" (每日灵感 otherwise), "calendar" (奇想日历), "layer"
    (the reward layer), "invalid" (voided by a focus change) or "other"."""
    if not rt._frame_still_valid(frame):
        return "invalid", None
    if titled(screen, TITLE):
        view = read_view(frame, recognize)
        if view is not None:
            return "view", view
        return ("mixed" if mixed_column(frame, recognize) else "unsettled"), None
    if titled(screen, CALENDAR):
        return "calendar", None
    return ("layer" if is_reward_layer(screen, recognize) else "other"), None


def look(rt):
    """``(kind, view, frame, screen, recognize)`` from one fresh frame; kind None when the run stopped."""
    screen, frame, recognize = pages.screen_now(rt)
    if frame is None:
        return None, None, None, None, None
    kind, view = classify(rt, screen, frame, recognize)
    return kind, view, frame, screen, recognize


def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


def pending_key(mode, index) -> str:
    return f"{mode}:{index}"


class PendingClaims(claim_records.PendingRecord):
    """The circles of one game account whose claim was sent and not seen to land since (PENDING_NAME)."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME,
                         {pending_key(mode, index) for mode in MODES for index in range(len(CIRCLE_YS))}, PENDING_BROKEN)


def sent_inputs():
    """claim_records.sent_inputs (here, so that the tests can count this task's inputs)."""
    return claim_records.sent_inputs()


def take_back_if_unsent(before, clear):
    claim_records.take_back_if_unsent(before, sent_inputs(), clear)


class Stop(Exception):
    """Something unexpected: report it and send nothing more (not even the way back). ``frames`` are saved."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


def wait_state(rt, what, done, source, seconds=OPEN_WAIT, fade=False, mixed=False):
    """Poll fresh frames until ``done(kind, view)`` holds; returns that view (or True when it has none). Frames for
    which ``source(screen, kind, view)`` holds are waited through up to ``seconds``, and so are frames of 每日灵感 not
    settled ("unsettled": the page titled exactly so with some of its reading not read yet, e.g. OCR flicker on the
    score or a tab label); a frame on which nothing is recognised yet only within TRANSITION_ALLOWANCE; with ``fade``,
    so is a page fading in (pages.fading), and with ``mixed`` a "mixed" frame (classify: waits for a page opening or a
    tab switch); any other frame, or the time running out, saves that frame and stops. None when the run stopped."""
    start = time.monotonic()
    while not rt.stopped:
        kind, view, frame, screen, recognize = look(rt)
        if kind is None:
            return None
        if kind != "invalid":
            if done(kind, view):
                return view if view is not None else True
            elapsed = time.monotonic() - start
            transition = (mixed and kind == "mixed") or (kind == "other" and (
                pages.nothing_recognised(screen, recognize) or (fade and pages.fading(screen, recognize))))
            if not (source(screen, kind, view) or kind == "unsettled"
                    or (transition and elapsed <= TRANSITION_ALLOWANCE)):
                raise Stop(f"{what}时出现了不该出现的画面", [frame])
            if elapsed >= seconds:
                raise Stop(f"{what}超时", [frame])
        rt.pause(.4)
    return None


def bound(rt, pending, what, frame=None):
    """Stop (any pending claim kept) unless the account told at the start still holds: no focus change since."""
    if not pending.binding.valid(rt):
        raise Stop(f"开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，{what}没有领取，记录也没有改",
                   [frame] if frame is not None else [])


def open_page(rt, mode) -> bool:
    """HUD -> 奇想日历 (the shortcut guarded by this task's danger words too) -> the card of ``mode`` -> 每日灵感
    settled on a tab."""
    if not pages.tap_shortcut(rt, "calendar", words=DAILY_PATTERN):
        return False
    if wait_state(rt, "打开奇想日历", lambda kind, v: kind == "calendar",
                  lambda screen, kind, v: screen is not None and screen.kind == "hud") is None:
        return False
    # The calendar with the card's label not read yet is not settled: read again within OPEN_WAIT.
    if not pages.until_settled(rt, lambda: pages.tap_on_page(rt, CALENDAR, CARD_NODES[mode],
                                                             accept=guarded_accept(CARD_NODES[mode]), retry=False,
                                                             exact=True),
                               lambda s, f, r: titled(s, CALENDAR), OPEN_WAIT):
        return False
    # Game 3.0: ~0.6 s after the card tap 每日灵感 may still be fading in (its arrow dimmed; device session 2).
    return wait_state(rt, f"打开{NAMES[mode]}", lambda kind, v: kind == "view",
                      lambda screen, kind, v: kind == "calendar", fade=True, mixed=True) is not None and not rt.stopped


def open_tab(rt, mode) -> bool:
    """Select ``mode``'s tab: unless it is already selected, one guarded tap on its label (both tap frames the
    settled page on the other tab), then wait for it to settle."""
    view = wait_state(rt, f"切换到「{NAMES[mode]}」之前确认页面", lambda kind, v: kind == "view",
                      lambda screen, kind, v: False, mixed=True)
    if view is None or rt.stopped:
        return False
    if view.tab == mode:
        return True
    source = view.tab

    def on_source(frame, recognize):  # the score must agree with the circles too (Codex refit review round 1, 3)
        current = read_view(frame, recognize)
        return current is not None and current.tab == source and current.consistent()
    # 每日灵感 still on the source tab (or no tab read) with its label or reading not read: read again.
    if not pages.until_settled(rt, lambda: pages.tap_on_page(rt, TITLE, TAB_NODES[mode],
                                                             accept=guarded_accept(TAB_NODES[mode], on_source),
                                                             retry=False, exact=True),
                               lambda s, f, r: titled(s, TITLE) and not mixed_column(f, r)
                               and shown_tab(f, r) in (None, source), OPEN_WAIT):
        return False
    return wait_state(rt, f"切换到「{NAMES[mode]}」", lambda kind, v: kind == "view" and v.tab == mode,
                      lambda screen, kind, v: kind == "view" and v.tab == source, mixed=True) is not None \
        and not rt.stopped


def settle(rt, mode):
    """``(view, frame)``: the view of ``mode``'s tab once it reads the same, and agrees with the score, on at least
    two fresh frames captured SETTLE_SECONDS apart (the page's opening animation can light circles or count the score
    up; the interval from the end of the first frame's reading to the request of the later one, so it never counts
    recognition time). Frames of the page in between (another reading, not settled) are waited through up to
    OPEN_WAIT; anything else stops at once, and so does a view that never settles (with the last frame and what it
    showed). None when the run stopped."""
    start, stable, since, count, frame = time.monotonic(), None, None, 0, None
    while not rt.stopped:
        requested = time.monotonic()
        kind, view, frame, screen, recognize = look(rt)
        if kind is None:
            return None
        if kind == "view" and view.tab == mode:
            if view == stable:
                count += 1
                if view.consistent() and count >= 2 and requested - since >= SETTLE_SECONDS:
                    return view, frame
            else:
                stable, since, count = view, time.monotonic(), 1
        elif kind == "unsettled" and shown_tab(frame, recognize) not in (None, mode):
            raise Stop(f"读取{NAMES[mode]}的奖励时每日灵感显示的是另一个页签（积分读不出）", [frame])
        elif kind == "mixed":
            stable, since, count = None, None, 0  # the other tab's column: the reading starts over
        elif kind not in ("invalid", "unsettled"):
            raise Stop(f"读取{NAMES[mode]}的奖励时出现了不该出现的画面", [frame])
        if time.monotonic() - start >= OPEN_WAIT:
            if stable is None:
                raise Stop(f"{NAMES[mode]}页面一直没有停稳", [frame])
            raise Stop(f"{NAMES[mode]}的积分和奖励圆圈对不上或认不出（积分 {stable.score_text()}；{stable.describe()}）",
                       [frame])
        rt.pause(.4)
    return None


def dismiss_layer(rt, mode, expected):
    """One guarded tap on blank space of the reward layer (pages.tap_on_layer: the layer recognised with nothing
    read around the point and 每日灵感 on ``mode``'s tab beneath it, on both tap frames): "tapped". A tap frame that
    is not that layer decides: the page back on ``mode`` with a view for which ``expected(view)`` holds continues,
    "gone" (nothing was
    sent); anything else, a reward layer over anything else among them, saves it and stops. False when the run
    stopped."""
    def tap():
        return pages.tap_on_layer(rt, f"「{NAMES[mode]}」上的「恭喜获得」奖励层",
                                  lambda screen, recognize: is_reward_layer(screen, recognize)
                                  and blank_at_dismiss(recognize), DISMISS_POINT,
                                  verify=lambda frame: layer_over_tab(frame, mode))
    for attempt in range(LAYER_REDECIDE + 1):
        try:
            # A layer frame over this tab with one of its two texts not read yet: read again (partial_layer).
            return "tapped" if pages.until_settled(rt, tap, lambda s, f, r: partial_layer(s, f, r, mode),
                                                   AFTER_DISMISS_WAIT) else False
        except pages.LayerMismatch as mismatch:
            if rt.stopped:
                return False
            kind, view = classify(rt, mismatch.screen, mismatch.frame, mismatch.recognize)
            if kind == "view" and expected(view):
                return "gone"
            if kind == "layer" and not layer_over_tab(mismatch.frame, mode):
                raise Stop(f"「恭喜获得」奖励层下面认不出每日灵感的「{NAMES[mode]}」页签，没有点", [mismatch.frame]) from None
            if kind == "layer" and attempt < LAYER_REDECIDE \
                    and pages._forbidden_near(mismatch.recognize, [*DISMISS_POINT, 1, 1]) is None:
                # Risk 712: the refusing tap frame is still a whole reward layer over this tab (both texts, no
                # dialog, no forbidden word at the point; e.g. the next tier's layer, or a reading that differed on
                # one frame, 12-11 13:29:27): nothing was sent; decided again on two fresh frames.
                rt.log(f"dismiss layer redecide {attempt + 1}: {mismatch}", detail=True)
                continue
            raise Stop("「恭喜获得」奖励层在点之前变了，但画面没有回到每日灵感", [mismatch.frame]) from None
    return False


def score_reads(recognize, mode) -> dict:
    """read_score's intermediate results on one frame (the per-frame recognizer answers repeats from its cache): the
    own pointer (hit, box), the other tab's pointer (hit; None: the check could not run), the digits read left of the
    own pointer (at most 12 characters) and their row's centre. Data for the claim log only (plan risk 703)."""
    pointer, other = recognize(POINTERS[mode]), other_pointer(recognize, mode)
    reads = {"pointer": None if pointer is None else actions._hit(pointer), "other_pointer": other}
    if pointer is not None and actions._hit(pointer):
        x, y, w, h = actions._box(pointer)
        reads["pointer_box"] = [int(x), int(y), int(w), int(h)]
        centre = y + h / 2
        reads["pointer_centre"] = round(centre, 1)
        result = recognize(SCORE, {"roi": [SCORE_DIGITS_LEFT, round(centre) - 16,
                                           max(1, x + 4 - SCORE_DIGITS_LEFT), 32]})
        reads["digits"] = None if result is None else (actions._text(result).strip()[:12]
                                                       if actions._hit(result) else "")
    return reads


def claim_reads(mode, kind, view, frame, screen, recognize) -> dict:
    """What one post-tap frame of a claim read, as data (plan risk 703: 星海拾光's 200 claim on 2026-12-10 07:3x ended
    with 「没有看到它变成已领取」 and the saved frame could not tell why): the frame's kind, the page title, the shown
    tab and both tab cells' gold, the refresh label, the pointers and the score digits (score_reads), the score
    read_score makes of them, each circle's look and its four colour shares, each circle's preview-line shares and
    which preview is open, and the reward layer's texts and whether 每日灵感 is beneath it. Numbers and short labels
    only: no pixels, no free OCR text beyond the score digits."""
    title = getattr(screen, "title", None) if getattr(screen, "kind", None) == "page" else None
    reads = {"kind": kind, "title": None if title is None else str(title)[:20],
             "screen": getattr(screen, "kind", None)}
    if kind == "invalid" or frame is None:
        return reads
    reads["tab"] = shown_tab(frame, recognize)
    reads["tab_gold"] = {tab: round(tab_gold(frame, tab), 3) for tab in MODES}
    refresh = recognize(REFRESH)
    reads["refresh"] = None if refresh is None else actions._hit(refresh)
    reads.update(score_reads(recognize, mode))
    reads["score"] = read_score(recognize, mode)
    reads["circles"] = [[circle_look(frame, i), *(round(v, 3) for v in circle_measures(frame, i))]
                        for i in range(len(CIRCLE_YS))]
    reads["preview_lines"] = [[round(v, 3) for v in preview_measures(frame, i)] for i in range(len(CIRCLE_YS))]
    reads["preview"] = next((i for i in range(len(CIRCLE_YS)) if preview_open(frame, i)), None)
    layer_title, hint = recognize(LAYER_TITLE), recognize(LAYER_HINT)
    reads["layer"] = {"title": None if layer_title is None else actions._hit(layer_title),
                      "hint": None if hint is None else actions._hit(hint),
                      "recognised": is_reward_layer(screen, recognize), "over_tab": layer_over_tab(frame, mode)}
    if view is not None:
        reads["view"] = {"tab": view.tab, "score": view.score, "circles": list(view.circles), "preview": view.preview}
    return reads


def log_claim_read(rt, mode, index, elapsed, kind, view, frame, screen, recognize, failed):
    """One detail line (the task's message file, not shown) per post-tap frame of a claim: claim_reads plus the
    first condition of the claimed reading that failed. A read that raises is logged as such and never changes the
    claim's decision."""
    try:
        reads = claim_reads(mode, kind, view, frame, screen, recognize)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, IndexError, AttributeError, cv2.error) as error:
        # diagnostics never decide the claim (a stop or anything else raised is not theirs to swallow)
        reads = {"kind": kind, "read_error": type(error).__name__}
    reads.update(mode=mode, circle=(index + 1) * 100, t=round(elapsed, 2), failed=failed)
    rt.log("claim read " + json.dumps(reads, ensure_ascii=False, default=str), detail=True)


def claim(rt, mode, index, before, pending):
    """Claim the lit circle ``index`` of ``before`` (the settled view): one tap, decided and confirmed on frames that
    show exactly ``before``. Returns ``(view, frame)`` once the frames show that circle claimed and every other circle
    as before (a circle lit before may read claimed too: one tap claims them all), the same reading on ``mode``'s tab
    on two frames at least SETTLE_SECONDS apart; the score read as before, or covered:
    no pointer found while the preview of this very circle is open and the score before put the pointer beside it
    (session 3c: score 100, the 100 circle claimed and its preview over the pointer). None when the run stopped; Stop
    on anything else (the first frame with the tapped circle in an unknown look stops at once: Codex refit review
    round 2, finding 1). The claim is recorded in ``pending`` (PendingClaims) before the tap (RecordError: no tap),
    with the account told at the start still valid on both tap frames; taken back only when the input count proves
    the tap did not go out; cleared once the claimed look settled (the account still valid). The two settled frames
    are SETTLE_SECONDS apart as captured (from the end of the first one's reading to the request of the later one)."""
    points = (index + 1) * 100
    what = f"{NAMES[mode]} {points} 分的奖励"
    lit = before.circles[index]

    def same(frame, recognize):
        return read_view(frame, recognize) == before

    def landed(view, look_):
        return landed_reason(view, look_) is None

    def landed_reason(view, look_):
        """None when ``view`` is ``before`` with circle ``index`` in ``look_`` and the score explained; with ``look_``
        CLAIMED, the other circles lit before may read claimed too (one tap claims every lit circle: device 2026-12-10
        06:03, 朝夕心愿 at 200, the tap on the 100 circle claimed the 200 one as well). Otherwise the first condition
        that failed (logged as data by claim_reads, plan risk 703)."""
        if view is None:
            return "no view"
        if view.tab != mode:
            return "tab"
        if len(view.circles) != len(before.circles):
            return "circle count"
        if view.circles[index] != look_:
            return f"tapped circle {view.circles[index]}"
        for position, (now, then) in enumerate(zip(view.circles, before.circles)):
            if position != index and now != then and not (look_ == CLAIMED and then == LIT and now == CLAIMED):
                return f"circle {(position + 1) * 100} {then}->{now}"
        if view.score == before.score or (view.score is None and view.preview == index
                                          and before.score // 100 - 1 == index):
            return None
        return f"score {view.score} (before {before.score}, preview {view.preview})"
    roi = {"roi": circle_roi(index)}
    key = pending_key(mode, index)
    bound(rt, pending, what)
    pending.mark(key)  # before the tap: a record that cannot be written sends nothing (RecordError)
    before_inputs = sent_inputs()
    try:
        # 每日灵感 on this tab whose reading is not read yet (OCR flicker on the score or the tab), or reading exactly
        # ``before`` with the lit face's colour match missed (a particle over the circle), is not settled: read again
        # within OPEN_WAIT (client run 5, 2026-12-07). A reading that differs from ``before`` (a claim from another
        # client), another tab, a mixed column or a void account binding still stops at once.
        def unsettled(s, f, r):
            if not (titled(s, TITLE) and pending.binding.valid(rt)):
                return False
            current = read_view(f, r)
            return current == before if current is not None else \
                not mixed_column(f, r) and shown_tab(f, r) in (None, mode)
        sent = pages.until_settled(rt, lambda: pages.tap_on_page(
            rt, TITLE, CIRCLE_LIT, override=roi, retry=False, exact=True, accept=guarded_accept(
                CIRCLE_LIT, lambda frame_, recognize_: pending.binding.valid(rt) and same(frame_, recognize_), roi)),
            unsettled, OPEN_WAIT)
    except BaseException:  # a mismatch, a guard refusal, a stop, a device error: kept unless provably unsent
        take_back_if_unsent(before_inputs, lambda: pending.clear(key))
        raise
    if not sent:  # the run stopped: before or after the send
        take_back_if_unsent(before_inputs, lambda: pending.clear(key))
        return None
    marked = time.monotonic()
    deadline, settled_at, settled_frames, dismissed, frame, kind = marked + CLAIM_WAIT, None, 0, False, None, None
    settled_view = None  # the claimed reading the settled frames must all show
    tapped = False  # whether the one dismissal was a tap ("tapped") or the layer went before it ("gone")
    # Risk 712: one tap may claim several tiers, each with its own reward layer, one after another: at most one
    # dismiss tap per circle lit before the claim (the page's five at most).
    layers, limit = 0, layer_limit(before)
    while not rt.stopped and time.monotonic() < deadline:
        requested = time.monotonic()
        kind, view, frame, screen, recognize = look(rt)
        if kind is None:
            return None
        log_claim_read(rt, mode, index, requested - marked, kind, view, frame, screen, recognize,
                       landed_reason(view, CLAIMED) if kind == "view" else None)
        if kind == "view" and landed(view, CLAIMED):
            if view != settled_view:  # another claimed reading (a further circle turned claimed): from this frame
                settled_view, settled_at, settled_frames = view, None, 0
            settled_frames += 1
            if settled_at is None:
                settled_at = time.monotonic()  # the end of this frame's reading: it was captured before
            elif requested - settled_at >= SETTLE_SECONDS:
                bound(rt, pending, what, frame)  # seen claimed for the account told at the start, else kept
                pending.clear(key)
                also = [(position + 1) * 100 for position, (now, then) in enumerate(zip(view.circles, before.circles))
                        if position != index and now != then]
                rt.log(f"{what}已领取" + (f"（同一下也领取了 {'、'.join(map(str, also))} 分的奖励）。" if also else "。"))
                return view, frame
        elif kind == "view" and landed(view, lit):
            settled_view, settled_at, settled_frames = None, None, 0  # not landed yet
        elif kind == "view" and landed(view, UNKNOWN):
            # The tapped circle in a look neither lit nor claimed: stop on this first frame, nothing more sent (no
            # dismissal of a layer that may follow).
            raise Stop(f"领取{what}之后，这个奖励圆圈的样子认不出（既不是可领取也不是已领取），任务停止", [frame])
        elif kind == "layer":
            settled_view, settled_at, settled_frames = None, None, 0
            if not layer_over_tab(frame, mode):  # every layer frame, before and after the one tap
                raise Stop(f"领取{what}之后出现的「恭喜获得」奖励层下面认不出每日灵感的「{NAMES[mode]}」页签"
                           + ("" if tapped else "，没有点"), [frame])
            if dismissed and not (tapped and layers < limit and time.monotonic() - marked >= LAYER_AGAIN):
                pass  # still the layer after the tap (or after it went by itself): waited for until the deadline
            else:
                dismissed, layers = True, layers + 1
                outcome = dismiss_layer(rt, mode, lambda view_: landed(view_, lit) or landed(view_, CLAIMED))
                if not outcome:
                    return None
                tapped = outcome == "tapped"
                marked = time.monotonic()
                deadline = max(deadline, marked + AFTER_DISMISS_WAIT)
                continue
        elif kind == "unsettled" and shown_tab(frame, recognize) not in (None, mode):
            raise Stop(f"领取{what}之后每日灵感显示的是另一个页签（积分读不出）", [frame])
        elif kind == "unsettled" or (kind == "other" and partial_layer(screen, frame, recognize, mode)):
            settled_view, settled_at, settled_frames = None, None, 0  # not settled (some reading or a layer text unread): until deadline
        elif kind == "invalid" or (kind == "other" and pages.nothing_recognised(screen, recognize)
                                   and time.monotonic() - marked <= TRANSITION_ALLOWANCE):
            pass
        else:
            shown = (f"积分 {view.score_text()}；{view.describe()}" if kind == "view" else
                     "每日灵感的积分列是另一个页签的" if kind == "mixed" else
                     "不是每日灵感，也不是奖励层" if kind != "unsettled" else "每日灵感没有停稳")
            raise Stop(f"领取{what}之后出现了不该出现的画面（{shown}）", [frame])
        rt.pause(.4)
    if rt.stopped:
        return None
    if kind == "layer":
        raise Stop(f"领取{what}后的「恭喜获得」奖励层" + (
            "点了一次空白处仍然没有关闭" if tapped else "在点之前消失、又出现了，没有再点" if dismissed else "没有关闭"),
                   [frame])
    raise Stop(f"领取{what}之后没有看到它变成已领取", [frame])


def layer_limit(before) -> int:
    """Risk 712: the most dismiss taps one claim may send: one per circle lit before it (each claimed tier may bring
    its own reward layer, one after another), at least one."""
    return max(1, sum(look_ == LIT for look_ in before.circles))


def left_page(rt, mode, title, seconds: float = pages.LEAVE_PAGE_WAIT, step: float = .3):
    """pages.left_page for this task's back arrows, with more positive mismatches: a frame of 每日灵感 showing another
    tab than ``mode``'s or the other tab's pointer in its column (mixed_column), and the 「恭喜获得」 layer's texts (over
    any page), are ``("other", frame, screen)``
    at once instead of frames waited through. ``("left", frame, screen)`` on the first valid frame that shows the HUD
    or a page with another title; frames of the page still showing (每日灵感 on ``mode``'s tab or not settled on a
    tab) and frames on which nothing at all is recognised are waited through; ``("timeout", frame, screen)`` with
    the last valid frame; ``(None, None, None)`` when the run stopped."""
    deadline, last = time.monotonic() + seconds, (None, None)
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None, None, None
        if rt._frame_still_valid(frame):
            last = frame, screen
            # A mixed 每日灵感 frame, whichever page the arrow was on (Codex p7-fit narrow review: a start on 商城)
            if titled(screen, TITLE) and mixed_column(frame, recognize):
                return "other", frame, screen
            if screen.kind == "hud" or (screen.kind == "page" and not actions.same_title(screen.title, title)):
                return "left", frame, screen
            if screen.kind == "page":
                if actions.same_title(title, TITLE) and shown_tab(frame, recognize) not in (None, mode):
                    return "other", frame, screen
            elif is_reward_layer(screen, recognize) or not pages.nothing_recognised(screen, recognize):
                return "other", frame, screen
        if time.monotonic() >= deadline:
            return ("timeout", *last) if last[0] is not None else ("timeout", frame, screen)
        rt.pause(step)
    return None, None, None


def back_home(rt, mode, attempts: int = 3) -> bool:
    """The way back after the task: the back arrow, one attempt each, only on a page titled exactly 每日灵感 showing
    ``mode``'s tab with its own column (on_own_column, on the frame that decides which page this is and on both tap frames) or 奇想日历
    (tap_on_page with retry=False: a tap frame that is not raises FrameMismatch with that frame), and no other back
    arrow until fresh frames show that page gone (left_page: another tab or a reward layer meanwhile stops). The very
    frame that shows it gone must be the HUD or, after 每日灵感, 奇想日历; any other page there (商城, ...), 每日灵感
    again once it was left, or anything else stops with that frame. Both arrows are also guarded by this task's
    danger words (guarded_accept: a DAILY_WORDS label near the arrow on either tap frame refuses, GuardRefusal)."""
    titles = (TITLE, CALENDAR)

    def on_tab(frame_, recognize_):
        return on_own_column(frame_, recognize_, mode)
    def unsettled(screen_, frame_, recognize_):  # 每日灵感 with no tab (or this tab's column) read yet
        return titled(screen_, TITLE) and not mixed_column(frame_, recognize_) \
            and shown_tab(frame_, recognize_) in (None, mode)
    for _ in range(attempts):
        start = time.monotonic()
        while True:  # the first look: 每日灵感 not settled on this tab is read again within OPEN_WAIT
            screen, frame, _recognize = pages.screen_now(rt)
            if frame is None:
                return False
            if not (rt._frame_still_valid(frame) and titled(screen, TITLE)
                    and not on_own_column(frame, _recognize, mode) and unsettled(screen, frame, _recognize)
                    and time.monotonic() - start < OPEN_WAIT):
                break
            if not rt.pause(.4):
                return False
        if not rt._frame_still_valid(frame):  # a focus change: this attempt is spent (never an endless look)
            continue
        if screen.kind == "hud":
            return True
        if not any(titled(screen, name) for name in titles):
            raise Stop("回大世界时出现了不该出现的画面", [frame])
        title, daily_page = screen.title, titled(screen, TITLE)
        if daily_page and not on_own_column(frame, _recognize, mode):
            raise Stop(f"回大世界时每日灵感不在「{NAMES[mode]}」页签上", [frame])
        if not pages.until_settled(rt, lambda: pages.tap_on_page(
                rt, title, actions.BACK_ARROW, retry=False, exact=True,
                accept=guarded_accept(actions.BACK_ARROW, on_tab if daily_page else None)),
                unsettled if daily_page else (lambda s, f, r: False), OPEN_WAIT):
            return False
        state, frame, after = left_page(rt, mode, title)
        if state is None:
            return False
        if state != "left":
            raise Stop(f"点了「{title}」的返回箭头之后" + ("页面一直没有离开" if state == "timeout" else "出现了不该出现的画面"),
                       [frame])
        if after.kind == "hud":
            return True
        if not (daily_page and titled(after, CALENDAR)):
            raise Stop(f"点了「{title}」的返回箭头之后出现了不该出现的页面（{after.title}）", [frame])
        titles = (CALENDAR,)
    raise Stop("回大世界时返回次数用完了", [])


def to_hud(rt, rejected, attempts: int = 4) -> bool:
    """Back to the HUD before the task, as pages.to_hud(single=True) (each back arrow one attempt on the page with
    exactly the title it was decided for, no other until fresh frames show that page gone; the HUD done; a modal,
    the quit dialog or an unrecognised screen ``rejected(frame, reason)`` without a tap), with this task's checks: on
    每日灵感 the arrow is bound to the tab that page showed when it was decided (shown_tab, with its own column: on_own_column;
    both tap frames must show that same tab, whichever task this is, else FrameMismatch goes to ``rejected`` with that frame; not settled on a
    tab: rejected), and the wait for the arrow to take effect is left_page above (another tab or a reward layer
    meanwhile: rejected with that frame). Every arrow is also guarded by this task's danger words on both tap frames
    (guarded_accept: GuardRefusal, nothing sent). Once 每日灵感 was left, the way on is back_home's: the frame that
    shows it gone must be 奇想日历 or the HUD, and after 奇想日历's arrow (also on a start there) the HUD; anything else
    is rejected with that first frame (reviews p7-daily-r1, 3 and r2, 1)."""
    expected = None  # once 每日灵感 was left: the page titles the way back may still show (the HUD always)

    def unread_tab(screen_, frame_, recognize_):  # 每日灵感 with no tab read yet, not mixed (Codex p8-unit6-r1, 2)
        return titled(screen_, TITLE) and not mixed_column(frame_, recognize_) and shown_tab(frame_, recognize_) is None
    for _ in range(attempts):
        settle_until = time.monotonic() + OPEN_WAIT
        while True:  # the look: a half-read page or 每日灵感 with its tab unread is read again within OPEN_WAIT
            screen, frame, recognize = pages.screen_now(rt)
            if frame is None:
                return False
            if not (rt._frame_still_valid(frame) and time.monotonic() < settle_until
                    and (pages.half_read(screen) or (expected is None and unread_tab(screen, frame, recognize)))):
                # (once 每日灵感 was left it may not show again: such a frame goes to the checks below at once)
                break
            if not rt.pause(.4):
                return False
        tab = None
        if not rt._frame_still_valid(frame):
            reason = "焦点变了，这张截图作废"
        elif screen.kind == "hud":
            return True
        elif expected is not None and not any(titled(screen, name) for name in expected):
            reason = "从每日灵感回大世界的路上出现了不该出现的画面"
        elif titled(screen, TITLE) and ((tab := shown_tab(frame, recognize)) is None
                                        or not on_own_column(frame, recognize, tab)):
            reason = "每日灵感没有停在一个页签上"
        elif screen.kind == "page":
            title = screen.title

            def on_tab(frame_, recognize_, tab=tab):
                return on_own_column(frame_, recognize_, tab)
            def unsettled(screen_, frame_, recognize_, tab=tab):  # the same tab not read on a tap frame
                return tab is not None and titled(screen_, TITLE) and not mixed_column(frame_, recognize_) \
                    and shown_tab(frame_, recognize_) in (None, tab)
            try:
                if not pages.until_settled(rt, lambda title=title, on_tab=on_tab, tab=tab: pages.tap_on_page(
                        rt, title, actions.BACK_ARROW, retry=False, exact=True,
                        accept=guarded_accept(actions.BACK_ARROW, on_tab if tab else None)), unsettled, OPEN_WAIT):
                    return False
            except pages.FrameMismatch as error:
                frame, reason = error.frame, str(error)
            else:
                state, frame, after = left_page(rt, tab, title)
                if state is None:
                    return False
                if state == "left":
                    if after.kind == "hud":
                        return True
                    if titled(screen, TITLE) or titled(screen, CALENDAR) or expected is not None:
                        # From 每日灵感 only 奇想日历 may follow; from 奇想日历 (on that way, or where a stopped run
                        # left it: review p7-daily-r2, 1), only the HUD.
                        if not (titled(screen, TITLE) and titled(after, CALENDAR)):
                            rejected(frame, f"点了「{title}」的返回箭头之后出现了不该出现的页面（{after.title}）")
                            return False
                        expected = (CALENDAR,)
                    continue
                shown = ("每日灵感的另一个页签" if titled(after, TITLE) else
                         after.reason or after.title or after.kind)
                reason = (f"点了「{title}」的返回箭头之后，页面一直没有离开" if state == "timeout" else
                          f"点了「{title}」的返回箭头之后出现了{shown}")
        else:
            reason = screen.reason or f"当前画面是{screen.kind}"
        rejected(frame, reason)
        return False
    return False


def open_record(rt):
    """On the HUD: the account told (account.identify, nothing sent; one that cannot be told stops before any input)
    and its PendingClaims read (unreadable: RecordError, before any input). None when the run stopped."""
    from android import account
    try:
        binding = account.identify(rt)
    except account.Unidentified as error:
        raise Stop(f"{account.refusal(error)}，不知道是哪个账号的领取记录，没有开始", error.frames) from None
    if binding is None or rt.stopped:
        return None
    pending = PendingClaims(data_root(), binding)
    pending.load()
    return pending


def sent_on_earlier_day(entry, now=None) -> bool:
    """Whether a record entry's ``sent_at`` lies in an earlier game day than ``now`` (account_state.game_day: the
    04:00 boundary at UTC+8); an entry without a readable time is not."""
    from account_state import game_day
    try:
        sent = datetime.fromisoformat(str(entry.get("sent_at")))
    except (TypeError, ValueError, AttributeError):
        return False
    if sent.tzinfo is None:
        return False
    return game_day(sent) < game_day(now)


def reconcile(rt, mode, view, frame, pending):
    """The settled ``view`` against the claims pending on ``mode``'s tab: a pending circle seen claimed is cleared;
    one seen not reached only when its claim was sent on an earlier game day (the day was reset; a same-day reading
    of it as not reached keeps the record: review p7-daily-r2, 2), both with the account told at the start still
    valid; one seen lit stops without a tap (the claim may have gone out and not shown yet)."""
    for index, look_ in enumerate(view.circles):
        key = pending_key(mode, index)
        entries = pending.load()["pending"]
        if key not in entries:
            continue
        what = f"{NAMES[mode]} {(index + 1) * 100} 分的奖励"
        if look_ == LIT:
            raise Stop(f"之前领取过{what}，但没有看到它变成已领取，现在它仍可领取；为免重复领取，没有再点。"
                       "如果其实没有领到，请手动领取一次，之后会自动恢复", [frame])
        if look_ == CLAIMED or (look_ == LOCKED and sent_on_earlier_day(entries[key])):
            bound(rt, pending, what, frame)
            pending.clear(key)


def read_wish(recognize):
    """The selected wish's description on this frame: the rows read in WISH_DETAIL, top to bottom, joined (no
    whitespace), or None when the read could not run or read nothing. Kept in memory only (not logged)."""
    result = recognize(actions.EXPOSED_TEXT, {"roi": list(WISH_DETAIL)})
    if result is None:
        return None
    blocks = sorted(actions._blocks(result), key=lambda block: (block[1][1] // 20, block[1][0]))
    text = "".join(text for text, _box in blocks)
    return text or None


def collect(rt, mode) -> bool:
    name = NAMES[mode]
    start = []
    if not to_hud(rt, lambda frame, reason: start.append((frame, reason))):
        if start:
            raise Stop(f"开始时不在大世界，也没法安全地回去：{start[0][1]}", [start[0][0]])
        return False
    pending = open_record(rt)
    if pending is None:
        return False
    from android import options, wish_scan
    photo_on = options.switch_on(rt, options.DAILY_PHOTO[mode])
    like_on = mode == XINGHAI and options.switch_on(rt, options.XINGHAI_LIKE)
    monster_on = mode == ZHAOXI and options.switch_on(rt, options.ZHAOXI_MONSTER)
    jihua_on = mode == ZHAOXI and options.switch_on(rt, options.ZHAOXI_JIHUA)
    if not (open_page(rt, mode) and open_tab(rt, mode)):
        return False
    settled = settle(rt, mode)
    if settled is None:
        return False
    # The wishes are read before anything is done for one (android.wish_scan); a switch that is on then acts only
    # when the wishes ask for it or one was not read (wish_scan.wanted, orchestrator 12-10).
    reading = wish_scan.scan(rt, mode, settled[0], pending.binding)
    if reading is None or rt.stopped:
        return False
    for line in wish_scan.report(reading, lambda node: options.switch_on(rt, node)):
        rt.log(line)
    photo_go = like_go = monster_go = jihua_go = False
    if photo_on:
        photo_go, line = wish_scan.wanted(reading, "C")
        rt.log(line)
    if like_on:
        like_go, line = wish_scan.wanted(reading, "D")
        rt.log(line)
    if monster_on:
        from android import monster
        monster_go, line = wish_scan.wanted(reading, "M")
        if not monster_go and monster.dev_forced():
            monster_go, line = True, line + f"（开发开关 {monster.DEV_ENV} 设成了今天：照样做一次）"
        rt.log(line)
    if jihua_on:
        from android import jihua
        jihua_go, line = wish_scan.wanted(reading, "J")
        if not jihua_go and jihua.dev_forced():
            jihua_go, line = True, line + f"（开发开关 {jihua.DEV_ENV} 设成了今天：照样做一次）"
        rt.log(line)
    not_done = []  # risk 709: the optional steps that stopped before their own tap and were walked back from
    if photo_go or like_go or monster_go or jihua_go:
        if not back_home(rt, mode):
            return False
        if photo_go and not optional_step(rt, mode, "拍照", lambda: photo_first(rt, mode, pending.binding), not_done):
            return False
        if like_go and not optional_step(rt, mode, "点赞", lambda: like_first(rt, mode, pending.binding), not_done):
            return False
        if monster_go and not optional_step(rt, mode, "魔物试炼", lambda: monster_first(rt, mode, pending.binding),
                                            not_done, MONSTER_BACK_ATTEMPTS, monster_page):
            return False
        if jihua_go and not optional_step(rt, mode, "素材激化", lambda: jihua_first(rt, mode, pending.binding),
                                          not_done, JIHUA_BACK_ATTEMPTS, jihua_page):
            return False
        if not (open_page(rt, mode) and open_tab(rt, mode)):
            return False
        settled = settle(rt, mode)
        if settled is None:
            return False
    view, frame = settled
    reconcile(rt, mode, view, frame, pending)
    lit = [index for index, look_ in enumerate(view.circles) if look_ == LIT]
    rt.log(f"{name}当前积分 {view.score}（{view.describe()}）。")
    taps = 0
    # What is left lit is read again after each claim: one tap claims every lit circle (device 2026-12-10 06:03), or
    # (as 2.11 did) only the tapped one. At most one tap per circle lit at the start.
    while (left := [index for index, look_ in enumerate(view.circles) if look_ == LIT]) and taps < len(lit):
        if taps and view.preview is not None:
            # A tap on the next lit circle while the last claim's preview is open has not been seen (game 3.0).
            raise Stop(f"{name}领取了 {taps} 次；还有可领取的圆圈，但上一个奖励的预览还开着（游戏 3.0 上没见过），"
                       "没有继续领取", [frame])
        claimed_ = claim(rt, mode, left[0], view, pending)
        if claimed_ is None:
            return False
        view, frame = claimed_
        taps += 1
    if any(look_ == LIT for look_ in view.circles):
        raise Stop(f"{name}点了 {taps} 次领取，仍有可领取的圆圈，没有继续领取", [frame])
    claimed = sum(look_ == CLAIMED for look_ in view.circles)
    rt.log(f"{name}：领取了 {len(lit)} 个奖励（点了 {taps} 次）。" if lit else
           f"{name}：没有可领取的奖励（已领取 {claimed} 个，积分 {view.score}）。")
    home = back_home(rt, mode)
    if home and not_done and not rt.stopped:
        steps = [*not_done]
        if photo_go and not any(line.startswith("拍照") for line in not_done):
            steps.insert(0, "拍照做完了")
        if like_go and not any(line.startswith("点赞") for line in not_done):
            steps.append("点赞做完了")
        if monster_go and not any(line.startswith("魔物试炼") for line in not_done):
            steps.append("魔物试炼做完了")
        if jihua_go and not any(line.startswith("素材激化") for line in not_done):
            steps.append("素材激化做完了")
        return fail(rt, mode, "；".join(steps) + "；领取照常做完、已回到大世界")
    return home


STEP_BACK_ATTEMPTS = 2  # back arrows after a step's stop: 星绘图册, then 美鸭梨 (the camera page alone needs one)
MONSTER_BACK_ATTEMPTS = 3  # 魔物试炼幻境, 幻境挑战, 奇想日历 (android.monster.TITLES)
JIHUA_BACK_ATTEMPTS = 3  # 素材激化幻境, 幻境挑战, 奇想日历 (android.jihua.TITLES)


def step_page(title, frame, recognize) -> bool:
    """to_hud's ``accept`` after an optional step's stop (risk 709): the page left must be one the steps go through,
    by its whole observed title: the camera (photo.TITLES), 星绘图册 or the 美鸭梨 menu, the last with dig.guarded's
    checks on its back arrow (no reward layer, no harvest choice, no dig word near the arrow), as the probe's
    guarded back does there. Any other page is refused (nothing sent)."""
    from android import dig
    if pages.title_is(title, photo.TITLES) or pages.title_is(title, lookbook.TITLE):
        return True
    return pages.title_is(title, lookbook.MENU) and dig.guarded(actions.BACK_ARROW)(frame, recognize)


def monster_page(title, _frame, _recognize) -> bool:
    """step_back's ``accept`` after the 魔物试炼 step's stop: the pages it goes through only (monster.TITLES: 魔物试炼幻境,
    幻境挑战, 奇想日历), by the whole observed title."""
    from android import monster
    return pages.title_is(title, monster.TITLES)


def jihua_page(title, _frame, _recognize) -> bool:
    """step_back's ``accept`` after the 素材激化 step's stop before 「前往」 (or after the realm was left and the open world
    proven): the pages it goes through only (jihua.TITLES: 素材激化幻境, 幻境挑战, 奇想日历), by the whole observed title."""
    from android import jihua
    return pages.title_is(title, jihua.TITLES)


def step_back(rt, rejected, attempts=STEP_BACK_ATTEMPTS, accept=step_page) -> bool:
    """After an optional step's stop before its own tap (risk 709): back to the HUD by the back arrows of the pages
    the step goes through only (pages.to_hud single, step_page: two fresh frames per tap, the usual guards, one tap
    per page, each lift device-confirmed, the page seen gone before the next), then the HUD on two more fresh valid
    frames. False when the run stopped or anything else showed (``rejected(frame, reason)`` receives it)."""
    if not pages.to_hud(rt, attempts, rejected=rejected, single=True, accept=accept):
        return False
    for _ in range(2):
        screen, frame, _recognize = pages.screen_now(rt)
        if frame is None:
            return False
        if not rt._frame_still_valid(frame) or screen is None or screen.kind != "hud":
            rejected(frame, "回去以后再看一眼，画面不是大世界")
            return False
    return True


def optional_step(rt, mode, name, step, not_done, attempts=STEP_BACK_ATTEMPTS, accept=step_page) -> bool:
    """One optional step of the wish task (C 拍照, D 点赞; ``step()``: photo_first or like_first) from the HUD (risk
    709). Its own result when it completes or stops the run. When it stops before its own tap
    (claim_records.StepNotDone: nothing of that tap sent, its day record not kept): the stop's frames saved, the way
    back (step_back) and the step noted in ``not_done`` with its reason; True to go on with the remaining steps. A
    way back that does not arrive is a final Stop with that frame (nothing more sent)."""
    try:
        return step()
    except claim_records.StepNotDone as stopped:
        error = stopped.error
        reason = str(error)
        frames = list(getattr(error, "frames", None) or [])
        if not frames and getattr(error, "frame", None) is not None:
            frames = [error.frame]
        for index, frame in enumerate(frames):
            rt.diagnostic(f"android_daily_step_{index}", reason, image=frame)
        if rt.stopped:
            return False
        refused = []
        if not step_back(rt, lambda frame, why: refused.append((frame, why)), attempts, accept):
            if refused:
                raise Stop(f"{name}在按下之前停下了（{reason}），之后没能安全地回到大世界：{refused[0][1]}，没有再点",
                           [refused[0][0]]) from None
            return False
        not_done.append(f"{name}没有做完（{reason}）")
        rt.log(f"{NAMES[mode]}：{name}在按下之前停下了（{reason}），什么都没有按下，今天的记录没有写；"
               "已经回到大世界，接着做后面的。")
        return not rt.stopped


def photo_first(rt, mode, binding) -> bool:
    """With the task's photo switch on (options.DAILY_PHOTO, off by default): today's one photo (android.photo.take)
    from the HUD before the page opens, so the score read afterwards shows what it did. False when the run stopped;
    photo.Stop otherwise (after the shutter: the designed stop for now)."""
    from android import options
    if not options.switch_on(rt, options.DAILY_PHOTO[mode]):
        return True
    rt.log(f"{NAMES[mode]}：拍照开关已开启，先拍今天的一张照片（存进相册，不删除）。")
    return bool(photo.take(rt, data_root(), binding, sent_inputs)) and not rt.stopped


def like_first(rt, mode, binding) -> bool:
    """星海拾光 with its like switch on (options.XINGHAI_LIKE, off by default): today's one like on 星绘图册
    (android.lookbook.like) from the HUD before the page opens, so the score read afterwards shows it. False when the
    run stopped; lookbook.Stop otherwise (after the tap: the designed stop)."""
    from android import options
    if mode != XINGHAI or not options.switch_on(rt, options.XINGHAI_LIKE):
        return True
    rt.log(f"{NAMES[mode]}：点赞开关已开启，先在星绘图册第一屏上面一行从左到右给第一张拇指认得出的卡点一个赞（不用投票次数）。")
    return bool(lookbook.like(rt, data_root(), binding, sent_inputs)) and not rt.stopped


def jihua_first(rt, mode, binding) -> bool:
    """朝夕心愿 with its 素材激化 switch on (options.ZHAOXI_JIHUA, off by default) and a wish asking for it (or the dev
    override): one portion of 「闪亮泡泡」 (android.jihua) from the HUD before the page opens again. False when the run
    stopped; jihua.Stop when it cannot finish safely."""
    from android import jihua, options
    if mode != ZHAOXI or not options.switch_on(rt, options.ZHAOXI_JIHUA):
        return True
    rt.log(f"{NAMES[mode]}：素材激化开关已开启，先在素材激化幻境激化一份「{jihua.PRODUCT}」（{jihua.COST} 活跃能量 + 一个纽扣松果或小绵菊）。")
    return jihua.run_step(rt, binding)


def monster_first(rt, mode, binding) -> bool:
    """朝夕心愿 with its 魔物试炼 switch on (options.ZHAOXI_MONSTER, off by default) and a wish asking for it (or the
    dev override): one quick challenge of 「攀越」 (android.monster) from the HUD before the page opens again, so the
    score read afterwards shows it. False when the run stopped; monster.Stop after the commit."""
    from android import monster, options
    if mode != ZHAOXI or not options.switch_on(rt, options.ZHAOXI_MONSTER):
        return True
    rt.log(f"{NAMES[mode]}：魔物试炼开关已开启，先在魔物试炼幻境快速挑战「{monster.LEVEL}」一次（{monster.COST} 活跃能量）。")
    return monster.run_step(rt, binding)


def run(rt, mode) -> bool:
    from navigation.models import NavigationError
    if mode not in MODES:
        return False
    rt.log(f"{NAMES[mode]}（安卓）：读今天的心愿、领取已达成的奖励；心愿只读不做（拍照、点赞、魔物试炼、素材激化只在开关打开、心愿需要时做）。")
    from android import realm, wish_scan
    try:
        return bool(collect(rt, mode)) and not rt.stopped
    except wish_scan.WishStop as error:  # after a selection tap: the designed stop, then the page's own way back
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_daily_stop_{index}", str(error), image=frame)
        fail(rt, mode, str(error) + ("" if leave_after_stop(rt, mode) else "；没能安全地回到大世界，画面留在原处"))
    except (Stop, photo.Stop, lookbook.Stop, realm.Stop) as error:  # realm.Stop: android.monster's (after its commit)
        for index, frame in enumerate(error.frames):
            rt.diagnostic(f"android_daily_stop_{index}", str(error), image=frame)
        fail(rt, mode, str(error))
    except pages.FrameMismatch as error:  # a tap frame that was not the expected state: no retry
        rt.diagnostic("android_daily_stop_0", str(error), image=error.frame)
        fail(rt, mode, str(error))
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError) as error:
        frame = getattr(error, "frame", None)
        if frame is not None:
            rt.diagnostic("android_daily_stop_0", str(error), image=frame)
        fail(rt, mode, str(error))
    except RecordError as error:  # the tap it guards was not sent
        fail(rt, mode, str(error))
    return False


def leave_after_stop(rt, mode) -> bool:
    """After the wish reading's designed stop (android.wish_scan.WishStop): back to the HUD by back_home only (the
    back arrows of 每日灵感 on this tab's own column and of 奇想日历, each on its guarded two frames). True once the HUD
    shows; False when the run stopped or back_home refused or stopped (nothing else is tapped)."""
    from navigation.models import NavigationError
    if rt.stopped:
        return False
    try:
        return bool(back_home(rt, mode)) and not rt.stopped
    except (Stop, pages.PageMismatch, actions.ScreenUnrecognised, NavigationError) as error:
        frame = getattr(error, "frame", None)
        if frame is None and getattr(error, "frames", None):
            frame = error.frames[0]
        if frame is not None:
            rt.diagnostic("android_daily_stop_back", str(error), image=frame)
        return False


def fail(rt, mode, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"{NAMES[mode]}：{reason}，本项未完成。")
    return False

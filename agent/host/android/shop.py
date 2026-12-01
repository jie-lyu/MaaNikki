"""每周免费礼包 (MaaNikki_WeeklyFreeGifts) on the Android client: read the three free weekly gifts in 商城 -> 甄选礼包
and report each one. This version claims nothing.

HUD -> 商城 shortcut -> 甄选礼包 tab (when it is not in view in the left tab list, the task stops: see the 3.0 note
below) -> the gift list read frame by frame, swiped down in small guarded steps, until 虹迹赠礼, 芳馨赠礼 and 星实置业之礼 have each been read on a
settled frame -> back arrow to the HUD. The PC task's account state (UID, weekly record) is not used: nothing is
claimed, so nothing is recorded.

What the saved frames show (1280x720, survey c3 of 2026-11-26): the three gifts are the last cards of 甄选礼包 (虹迹赠礼
in 虹染礼包, 芳馨赠礼 in 花露礼包, 星实置业之礼 alone in 支援礼包, the last card). A card's title is OCR'd exactly; its
price band ~41 px below reads 「免费」 (also when sold out); a sold-out card shows the pill 「已售罄」 ~57 px above the
title and 「本周限购0/1」 at its top right. The counter is what is left of the weekly limit: unbought cards read
「本周限购10/10」 and 「本周限购20/20」. Paid cards read ¥ prices, game-currency cards bare digits (「8060」, 「100」).
All three gifts were sold out in that week, so a claimable card and the claim popup (商品详情) have never been seen:
a claimable gift is only reported, never tapped.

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
only briefly (TRANSITION_ALLOWANCE in a row); a positively recognised other screen (the quit dialog, a popup's close
mark, a back arrow or the duck on an unrecognised screen, the HUD, another page, another 商城 tab) stops at once, and
so does a tap or swipe whose deciding or confirming frame is not the expected state (no tap or swipe is tried twice;
the way back is the on-screen back arrow, never the BACK key).
A card that cannot be read (an impossible counter included), a gift not seen by the list's end, or a shop no longer
on 甄选礼包 before leaving stops too. Every stop saves the frame it stopped on and sends nothing more; the way back
is taken only after all three gifts were read, from 甄选礼包, and must reach the HUD.

Game 3.0 (safe-stop until the 3.0 re-survey; Codex sync review round 1, finding 2): upstream's PC 商城 moved its
grid's left edge from x 270 to 140 and its left tab rail to x 15-115 (agent/daily/shop.py). The phone's 3.0 layout
is not surveyed, so (1) the left tab list is never swiped: 甄选礼包 not in view stops the task with that frame (the 2.x
client swiped it from (130,600) to (130,250), a stroke that may now run over the grid), and (2) every recognised
price gets its card's whole band as a no-touch zone wherever it is, not only right of the old grid edge; a box that
OCR merged from several prices gets the band of every card it could cover (round 2, price_zones).
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

import cv2
import numpy as np

from host.android import actions, pages

TITLE = "商城"
GIFTS = ("虹迹赠礼", "芳馨赠礼", "星实置业之礼")
GIFTS_TAB = "MaaNikki_Android_ShopGiftsTab"
GIFT_TITLE = "MaaNikki_Android_ShopGiftTitle"
CARD_TEXT = "MaaNikki_Android_ShopCardText"
SOLD_OUT = "MaaNikki_Android_ShopSoldOut"
WEEKLY_LIMIT = "MaaNikki_Android_ShopWeeklyLimit"
PRICE_GUARD = "MaaNikki_Android_ShopPriceGuard"

# The 甄选礼包 label's box is gold when the tab is selected (saved frames: 0.772 selected, 0.011 and 0.000 not).
TAB_SELECTED = .45
# The 2.x survey swiped the left tab list ((130,600) -> (130,250)) to bring 甄选礼包 into view from the opening event
# tab. Not on 3.0 until the phone's tab rail is positively identified on a survey: an absent tab stops instead.
OPEN_WAIT = 10

# The gift list (x, y, w, h): cards scroll under the top bar at y 60.
LIST = (270, 60, 910, 640)
LIST_TOP = 60
# Regions of a card relative to its title box (x, y, w, h), as (dx from the title's centre, dy from its top, w, h):
# the price band, the 已售罄 pill and the weekly counter. Measured on c3-shop-gifts-05/06 (all three gifts).
BAND = (-100, 28, 200, 58)
PILL = (-80, -85, 160, 65)
LIMIT = (-20, -185, 150, 50)
LIMIT_TEXT = re.compile(r"本周限购\s*(\d+)\s*/\s*(\d+)")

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
TOP_BUTTON = (1130, 585, 75, 75)  # 回到顶部, an icon without text, once the list is scrolled
# The list counts as unchanged below this mean grey difference (saved frames: 0.24 and 0.69 for frames of the same
# list position with its animations, >= 20 after any scroll).
UNCHANGED_DIFF = 3.0
SETTLE_SECONDS = 5
# How long frames that show nothing recognisable yet (no page, HUD, dialog or popup mark; the 甄选礼包 label not read)
# are waited through, counted from the first of them in a row. A positively recognised other screen (the quit
# dialog, a popup's close mark, the HUD, another page, another 商城 tab) stops at once with that frame saved.
TRANSITION_ALLOWANCE = 2.0
SHIFT_STRIP = (520, 640)  # rows of the earlier frame looked for in the later one to measure a swipe's movement


class Stop(Exception):
    """Something unexpected: report it and send nothing more (not even the way back). ``frames`` are saved. The
    message reaches the user and never quotes OCR'd text; ``read`` (what was read) goes to the saved scene only."""

    def __init__(self, reason, frames=(), read=None):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]
        self.read = read
        self.detail = f"{reason}（读到 {read}）" if read else reason


@dataclass(frozen=True)
class Card:
    """One free gift's card read on one frame. state: "sold_out", "claimable", "unknown" (counter unreadable and no
    pill, or a counter that cannot be: n/0 or n > m) or "not_free" (the price band is not exactly 「免费」)."""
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


def gifts_tab(recognize):
    result = recognize(GIFTS_TAB)
    return actions._box(result) if actions._hit(result) else None


def _tab_box(recognize):
    """``(ran, box)``: whether the 甄选礼包 recognition ran at all, and the label's box when it was found."""
    result = recognize(GIFTS_TAB)
    if result is None:
        return False, None
    return True, (actions._box(result) if actions._hit(result) else None)


def tab_gold(frame, box) -> float:
    x, y, w, h = box
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    return cv2.countNonZero(cv2.inRange(hsv, (10, 85, 130), (35, 255, 255))) / max(1, w * h)


def tab_state(frame, recognize):
    """"selected", "unselected", "absent" (the recognition ran and found no 甄选礼包 in the left list) or None (the
    recognition could not run: that says nothing about the list)."""
    ran, box = _tab_box(recognize)
    if not ran:
        return None
    if box is None:
        return "absent"
    return "selected" if tab_gold(frame, box) >= TAB_SELECTED else "unselected"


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
    band_text = "".join(text for text, _box in sorted(_rows(band), key=lambda row: row[1][0]))
    band_text = re.sub(r"\s+", "", band_text)
    sold = actions._hit(pill)
    match = next((LIMIT_TEXT.search(text) for text, _box in _rows(limit) if LIMIT_TEXT.search(text)), None)
    counter = (int(match.group(1)), int(match.group(2))) if match else None
    impossible = counter is not None and (counter[1] == 0 or counter[0] > counter[1])
    if band_text != "免费":
        state = "not_free"
    elif impossible:  # e.g. 「本周限购1/0」: a misread, which says nothing either way
        state = "unknown"
    elif sold or (counter is not None and counter[0] == 0):
        state = "sold_out"
    elif counter is not None and counter[0] >= 1:
        state = "claimable"
    else:
        state = "unknown"
    return Card(name, state, band_text, sold, counter)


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
    """Keep ``frame`` for a later look (UID masked) under debug/android_weekly, with no message and outside the
    failure evidence (on_error), as it is taken on runs that go well too; nothing after a user stop. Never raises."""
    from host import android_user_stop
    if android_user_stop():
        return None
    try:
        from datetime import datetime
        from app_paths import DATA_ROOT
        from diagnostics import save_image
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        return save_image(DATA_ROOT / "debug/android_weekly" / f"{stamp}-{name}.jpg", frame)
    except Exception:
        return None


def frame_now(rt):
    """A fresh frame to save with a failure (no input); None when the run stopped."""
    _screen, frame, _recognize = pages.screen_now(rt)
    return frame


def shop_view(screen, frame, recognize):
    """What one valid frame shows, for the waits: "gifts" (the 商城 page on 甄选礼包), "unselected" (the 商城 page on
    another tab, 甄选礼包 in the left list), "absent" (the 商城 page, 甄选礼包 not in the left list), "hud", "pending"
    (nothing recognisable yet: an unknown screen on which nothing at all was recognised, pages.nothing_recognised, or
    the 甄选礼包 recognition could not run) or "other" (anything else: the quit dialog, a popup's close mark, a back
    arrow or the duck on an unrecognised screen, another page, a check that could not run on an unknown screen)."""
    if pages.is_page(screen, TITLE):
        state = tab_state(frame, recognize)
        return {"selected": "gifts", "unselected": "unselected", "absent": "absent"}.get(state, "pending")
    if screen.kind == "hud":
        return "hud"
    if pages.nothing_recognised(screen, recognize):
        return "pending"
    return "other"


def watch(rt, what, done, source=(), seconds=SETTLE_SECONDS, settle=False):
    """Poll fresh frames until one shows a view in ``done`` (with ``settle``, two in a row with the list in the same
    place) and return ``(frame, recognize)``. Views in ``source`` (the state being left) are waited through up to
    ``seconds``; "pending" frames, and "absent" ones (the 商城 page with its 甄选礼包 label not read) when not
    expected, only within TRANSITION_ALLOWANCE in a row; any other frame, or the time running out, stops with that
    frame saved. ``(None, None)`` when the run stopped."""
    start, pending_since, previous = time.monotonic(), None, None
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None, None
        now = time.monotonic()
        if rt._frame_still_valid(frame):  # a frame voided by a focus change shows nothing either way
            view = shop_view(screen, frame, recognize)
            if view == "absent" and view not in done and view not in source:
                view = "pending"
            pending_since = (pending_since or now) if view == "pending" else None
            if view in done:
                if not settle or (previous is not None and list_diff(previous, frame) < UNCHANGED_DIFF):
                    return frame, recognize
                previous = frame
            else:
                previous = None
                if view == "pending":
                    if now - pending_since > TRANSITION_ALLOWANCE:
                        raise Stop(f"{what}之后画面一直认不出", [frame])
                elif view not in source:
                    raise Stop(f"{what}之后出现了不该出现的画面", [frame])
            if now - start >= seconds:
                raise Stop(f"{what}之后画面没有停在预期的地方（超时）", [frame])
        rt.pause(.3)
    return None, None


def settled(rt, what, source=()):
    """``(frame, recognize)`` of the 商城 page on 甄选礼包 once two fresh valid frames in a row show the list in the
    same place (watch)."""
    return watch(rt, what, ("gifts",), source, SETTLE_SECONDS, settle=True)


def swipe(rt, begin, end, ms, accept) -> bool:
    """pages.swipe_on_page on the 商城 page; a tap frame that is not the expected state stops with that frame."""
    try:
        return pages.swipe_on_page(rt, TITLE, begin, end, duration=ms, accept=accept)
    except pages.SwipeMismatch as error:
        raise Stop(str(error), [error.frame]) from error


def open_gifts(rt) -> bool:
    """From the 商城 page to the 甄选礼包 tab: a guarded tap on its label (unselected on both tap frames; a tap frame
    that is not raises pages.FrameMismatch with that frame, no second attempt). When the label is positively not in
    the left tab list, the task stops with that frame and nothing is sent: the list is not swiped (safe-stop until
    the 3.0 re-survey identifies the phone's tab rail; see the module note)."""
    frame, recognize = watch(rt, "打开商城", ("gifts", "unselected", "absent"), ("hud",), OPEN_WAIT)
    if frame is None:
        return False
    state = tab_state(frame, recognize)
    if state == "selected":
        return True
    if state is None:
        raise Stop("商城左侧「甄选礼包」的识别没能完成", [frame])
    if state == "absent":
        raise Stop("商城左侧的页签列表里找不到「甄选礼包」；游戏 3.0 的手机商城页签栏还没有重新调查，"
                   "没有滑动页签列表", [frame])

    def unselected(frame, recognize):
        box, zones = gifts_tab(recognize), price_zones(recognize)
        return (box is not None and tab_gold(frame, box) < TAB_SELECTED and zones is not None
                and not any(_overlaps(box, zone) for zone in zones))
    if not pages.tap_on_page(rt, TITLE, GIFTS_TAB, accept=unselected, retry=False):
        return False
    frame, _recognize = settled(rt, "点了「甄选礼包」", source=("unselected",))
    return frame is not None


def leave(rt) -> bool:
    """Back to the HUD: only from a fresh frame of the 商城 page still on 甄选礼包, by the back arrow (both tap frames
    on 甄选礼包 with the arrow clear of every price zone, arrow_clear; no second attempt), then the HUD must follow
    (watch); anything else stops with that frame saved."""
    frame, _recognize = watch(rt, "离开之前确认商城", ("gifts",), seconds=TRANSITION_ALLOWANCE)
    if frame is None:
        return False
    try:
        if not pages.tap_on_page(rt, TITLE, actions.BACK_ARROW, accept=lambda frame, recognize: (
                on_gifts(frame, recognize) and arrow_clear(frame, recognize)), retry=False):
            return False
    except pages.FrameMismatch as error:  # the tap frame that was not the 商城 page on 甄选礼包
        raise Stop(f"离开商城时：{error}", [error.frame]) from error
    except pages.GuardRefusal:
        raise
    except pages.PageMismatch as error:  # no stable frame (the focus kept changing): no frame decided anything
        raise Stop(f"离开商城时：{error}", [frame_now(rt)]) from error
    frame, _recognize = watch(rt, "点了商城的返回箭头", ("hud",), source=("gifts",), seconds=OPEN_WAIT)
    return frame is not None


def scan(rt):
    """Each free gift's card as first read wholly on a settled frame, by name; None when the run stopped."""
    frame, recognize = settled(rt, "打开「甄选礼包」")
    if frame is None:
        return None
    cards, swipes, unchanged, last_begin = {}, 0, 0, None
    while True:
        try:
            gifts = read_gifts(recognize)
        except Stop as error:  # read on this frame
            raise Stop(str(error), error.frames or [frame], error.read) from error
        for name, card in gifts.items():
            if name in cards:
                continue
            if card.state not in ("sold_out", "claimable"):
                what = "价格栏不是「免费」" if card.state == "not_free" else "认不出是否已售罄"
                raise Stop(f"「{name}」的卡片{what}", [frame],
                           f"价格栏「{card.band}」，已售罄标记 {card.sold_out_pill}，本周限购 {card.limit}")
            cards[name] = card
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
        if not swipe(rt, begin, end, stroke_ms(begin, end), same_list):
            return None
        swipes, last_begin = swipes + 1, begin
        what = f"每周免费礼包：第 {swipes} 次滑动礼包列表 {begin}→{end}" + ("" if end_blank else "（终点不在空白处）")
        try:
            frame, recognize = settled(rt, "滑动礼包列表")
        except Stop:
            from host import android_user_stop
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


def report(rt, cards) -> list:
    """One line per gift; the names of the claimable ones."""
    claimable = []
    for name in GIFTS:
        card = cards[name]
        counter = f"本周限购 {card.limit[0]}/{card.limit[1]}" if card.limit else "限购数没读出"
        if card.state == "sold_out":
            rt.log(f"每周免费礼包：「{name}」本周已领取（已售罄，{counter}）。")
        else:
            claimable.append(name)
            rt.log(f"每周免费礼包「{name}」可以领取，但领取的画面还没在设备上见过，本次没有点；请手动领取或等下一版。")
    return claimable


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
        # HUD only, one attempt: a quit dialog, a modal or any other screen on either tap frame stops (FrameMismatch,
        # that frame saved); the named action (rt.key) would cancel a quit dialog and decide again.
        if not pages.tap_shortcut(rt, "shop"):
            return False
        if not open_gifts(rt):
            return False
        cards = scan(rt)
        if cards is None or rt.stopped:
            return False
        claimable = report(rt, cards)
        # The way back only after every gift was read: after a stop, a guard refusal or a fatal error (raised past
        # this point, e.g. the device stopped answering) nothing more is sent.
        if not leave(rt):
            return False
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
    if claimable:
        return fail(rt, f"「{'」「'.join(claimable)}」没有领取")
    return True


def stopped(rt, reason, frames, detail=None) -> bool:
    """``reason`` for the user; ``detail`` (e.g. a guard refusal's OCR'd row) only in the saved failure scene."""
    for index, frame in enumerate(frame for frame in frames if frame is not None):
        rt.diagnostic(f"android_weekly_stop_{index}", detail or reason, image=frame)
    return fail(rt, reason)


def fail(rt, reason) -> bool:
    from host import android_user_stop
    if not rt.stopped and not android_user_stop():  # a user stop is no failure
        rt.log(f"每周免费礼包：{reason}，本项未完成。")
    return False

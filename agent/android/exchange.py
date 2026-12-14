"""每月五抽兑换 (upstream MaaNikki_MonthlyCrystalExchange, agent/daily/monthly_exchange.py) on the Android client:
in 商城 -> 共鸣商店 -> 静谧水滴兑换, exchange 静谧水滴 for this month's limited 启示水晶 and 共鸣水晶 (five each).

The maintainer approved the exchange on 2026-12-09 (「都可以」, the monthly exchange among five spending taps); it stays
behind the off-by-default switch AndroidExchangeSpend (options.EXCHANGE_SPEND). The orchestrator (2026-12-10) allowed
one narrow exception to the 共鸣 danger word for the way in: the left column's 「共鸣商店」 row on the page titled exactly
商城 (pages.resonance_shop_row); 共鸣 anywhere else stays a danger word and the gacha page is never entered. 澎湃浪花兑换
(another currency) is never tapped.

HUD -> 商城 shortcut -> the left column swiped as the weekly gifts swipe it, 共鸣商店 tapped (shop.open_tab with
shop.RESONANCE_TAB) -> the 共鸣商店 page, which opens on 澎湃浪花兑换 (device survey 2026-12-10 03:36: the same two
crystals sold there for 澎湃浪花, 20 each) -> 静谧水滴兑换 tapped -> the cards read on settled frames, the list swiped up
(grid_swipe) until both crystals were read or the list ends -> the report -> the back arrow to the HUD.

What the survey showed (frames of 03:36:34 and 03:36:53, game 3.0.1): the two sub-tabs are tiles right of the rail
(澎湃浪花兑换's label ~[161,153,107,23], 静谧水滴兑换's ~[156,247,114,23]); the selected tile is drawn larger with a lit
label band (tab_look). On 静谧水滴兑换 the first card is 共鸣水晶 (name [370,242,85,26], 「本月限购5/5」 [400,99,104,21]
above it, the price 40 next to the struck original 100, read by OCR as 「40100」, and a 「-60%」 badge left of it); the
grid shows 噗灵, 纯真丝线, 闪亮泡泡, 万象星实 and the 棱镜 (upstream's QuietGridAnchor), 启示水晶 is not in the first
rows. A price's currency is its icon: 静谧水滴's is blue (110-150 pixels with B-R > 40 in its box), 澎湃浪花's pink (0).
The balances sit top right: 澎湃浪花 ~[1050,19], 静谧水滴 ~[1173,19].

Every tap from the sub-tab onward needs on both of its frames: the page titled exactly 商城, 共鸣商店 selected in the
left column, and for every tap after the sub-tab's, 静谧水滴兑换 positively selected (tab_look "quiet": its band lit,
澎湃浪花兑换's not, its tile at its larger place) with the grid showing 静谧水滴's goods and none of 澎湃浪花's only
goods (quiet_grid); a selected state that cannot be read sends nothing. A card counts only read whole: its name
exactly once in the grid, its 「本月限购 a/5」 above it, its price below it with a blue currency icon, the amount read
(with a discount badge 「-N%」 the read digits must split into the price and the struck original that agree with N).

The 共鸣水晶 card's name holds 共鸣: under the orchestrator's second narrow exception (2026-12-10) its row is let
through the forbidden-word check only on such a frame, in the card area (x 300-1160), read exactly 共鸣水晶 and the
tapped name itself (pages.crystal_card_row). With the switch on, the first exchangeable card on the first screen is
opened by a tap on its name, then its 商品详情 (fitted from the frames of 2026-12-10 03:56 and 03:58, the 共鸣水晶 card:
read_detail) as upstream does it: the stepper's >| (the maximum count: upstream's MaaNikki_Shop_ExchangeMax) when the
count is not yet the card's monthly limit left, the count and the total read again, the per-account monthly record
(ExchangeRecord) marked, one 确认; every one of these taps decided and confirmed on two frames that read the dialog
whole with the card's name, limit, price and 静谧水滴 icon as on the card and the total equal to count x price. What
follows the 确认 (device 04:12:53): the 「恭喜获得」 layer, closed by one guarded tap on its blank space (after_confirm, as
the weekly gifts close it), then the list with the card 已售罄 0/5: the record cleared, the scan goes on and the way back
follows. Anything else after the 确认 keeps the record and stops, its frames saved, no later task starting. Upstream
does not scroll for the crystals (MAX_GRID_SWIPES 0): a card not seen on the first screen is reported as not seen on
this page (never as exchanged). With the switch off nothing is opened."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import re
import time

import cv2
import numpy as np

from android import actions, claim_records, options, pages, shop

TASK = "每月五抽兑换"
AFTER_CONFIRM_S = 1.5
DETAIL_WAIT_S = 6.0

QUIET_TAB = "MaaNikki_Android_ExchangeQuietTab"
SURGE_TAB = "MaaNikki_Android_ExchangeSurgeTab"
CARD_NAME = "MaaNikki_Android_ExchangeCardName"
ITEMS = ("共鸣水晶", "启示水晶")
LIMIT_MAX = 5
# The card area (x 300-1160, y 85-655): the second exception's x range, above the corner that may show the UID.
GRID = (300, 85, 860, 570)
# upstream's SurgeOnlyItems (无敌碎星闪粉 is sold on both tabs: 200 静谧水滴, device 2026-12-10 03:48)
SURGE_ONLY = re.compile("慢慢恢复花露|缓速花露|眩晕花露")
LIMIT_TEXT = re.compile(r"^本月限购(\d+)/(\d+)$")
# 「已售罄」 over a sold-out card (device 04:13:15: [380,191,67,26] over the name [370,242,85,25], the price
# [374,282,88,25] greyed): its centre within LIMIT_DX of the name's, its top SOLD_DY above the name's top.
SOLD_TEXT, SOLD_DY = "已售罄", (30, 80)
DISCOUNT_TEXT = re.compile(r"^-(\d{1,2})%$")
# Where a card's parts lie relative to its name's box (survey: name [370,242,85,26], limit [400,99,104,21], price
# [376,280,86,27], badge [305,259,56,38]): the limit's centre within LIMIT_DX of the name's centre and its top
# LIMIT_DY above the name's; the price's centre within PRICE_DX, its top PRICE_DY below; the badge left of the name.
LIMIT_DX, LIMIT_DY = 70, (125, 165)
PRICE_DX, PRICE_DY = 60, (25, 60)
BADGE_DX, BADGE_DY = (-100, 0), (-10, 50)
# A price's currency icon, left of its digits or at the left end of the read box (OCR read 「40100」 from the icon on,
# [376,280,86,27], the icon at x ~378-400; 「4」 [632,284,18,20] with its icon at x ~605-630): [x - ICON_LEFT, y - 4,
# ICON_W, h + 8]; 静谧水滴's when at least ICON_BLUE pixels have B - R > 40 (survey: 109-152; 澎湃浪花's: 0).
ICON_LEFT, ICON_W, ICON_BLUE = 40, 70, 60
# tab_look: the sub-tab label bands (survey: their non-text pixels' mean V: 静谧 selected 199 / not 170, 澎湃 selected
# 205-207 / not 187) and the selected 静谧 tile's left edge (155 at rows 200-258; 162 when not selected).
QUIET_BAND, SURGE_BAND = (152, 242, 122, 32), (158, 148, 115, 32)
BAND_LIT, BAND_DIM, BAND_GAP = 190, 195, 5
SURGE_LIT, QUIET_DIM = 197, 182
QUIET_EDGE_ROWS, QUIET_EDGE_MAX = (200, 230, 258), 158
# The list swipe: both ends at GRID_SWIPE_X on the flat strip right of the cards (survey: std <= 6, V 214-240 at
# x 1170-1215, y 110-590), GRID_STROKE px up over GRID_SWIPE_MS.
GRID_SWIPE_X, GRID_SWIPE_YS, GRID_STROKE, GRID_SWIPE_MS = 1192, (560, 540, 520, 580), 230, 1000
STRIP_HALF, STRIP_STD, STRIP_V, STRIP_TEXT_CLEAR = (12, 10), 8, 200, 12
# Upstream does not scroll the list for the crystals (its LIST_ROI is the first screen), and neither does this task:
# 14 strokes did not reach the list's end on 2026-12-10 03:48, and on 04:20 a second stroke flung the list several
# rows on and did not settle within WAIT_S. grid_swipe stays (the tests run it with a bound above 0).
MAX_GRID_SWIPES = 0
MIN_PRICES = 2
PRICE_MIN_H = 18  # a price's digits are 24-27 px tall on the survey frames; a cut 「1」 of a limit 14
WAIT_S = 6.0

# ---- 商品详情 (fitted from the frames of 2026-12-10 03:56:05 (two) and 03:58:09, the 共鸣水晶 card opened, count 1)
COUNT = "MaaNikki_Android_ExchangeCount"  # the stepper's number (read 「1」; on the shop beneath it reads other digits)
# 「回到顶部」, the round button the card list shows once it is scrolled (device 04:20: the list kept the position a
# fling left it in and the next run read a screen without either crystal: risk 396). exchange_top.png is cut from the
# 04:20 stop frame (inside the button's dark disc, x 1174-1213, y 620-659); on the saved 720p frames it scores 0.95-1.0
# on the same button over the weekly gifts' list (2.11 and 3.0 places) and at most 0.58 anywhere else (threshold 0.8).
TOP_MARK = "MaaNikki_Android_ExchangeTop"
MAX_MARK = "MaaNikki_Android_ExchangeMax"  # the stepper's >|, by its pixels (exchange_max.png, cut from 03:58:09)
# The popup's rows lie within DETAIL_PANEL (x 240-1050, y 85-605); the shop beneath shows right of it (x >= 1053).
DETAIL_PANEL = (240, 85, 810, 520)
# Each part at its place (within PLACE_SLACK): 「商品详情」 [581,96,111,33]; the name 「共鸣水晶」 (read 「|共鸣水晶」 too)
# [516,156,126,33]; 「本月限购5/5」 [373,161,120,24]; the price 「40100」 [329,446,109,31] (its icon at x ~336-356) and
# its badge 「60%」 [246,423,59,41] (the minus not read); 「合计」 [742,506,80,30] and its digits right of it on its line
# (「10040」 [828,506,82,28]: the struck total and the total, its icon between); 「确认」 [789,546,72,40].
TITLE_PLACE, NAME_PLACE, LIMIT_PLACE = (581, 96, 111, 33), (516, 156, 126, 33), (373, 161, 120, 24)
PRICE_PLACE, BADGE_PLACE = (329, 446, 109, 31), (246, 423, 59, 41)
TOTAL_LABEL_PLACE, CONFIRM_PLACE = (742, 506, 80, 30), (789, 546, 72, 40)
PLACE_SLACK = 14
# The total's digits on 「合计」's line (tops within TOTAL_LINE_DY), right of it: their box may start up to TOTAL_OVERLAP
# px inside 「合计」's (count 5, 04:10:32: 「合计」 [734,504,88,33], 「500200」 [820,506,96,28]), their centre right of it.
TOTAL_LINE_DY, TOTAL_RIGHT, TOTAL_OVERLAP = 10, 1040, 12
DETAIL_BADGE = re.compile(r"^-?(\d{1,2})%$")
# Anywhere in the panel (raw candidates included): what says the price is not 静谧水滴 or the item is not this one.
DETAIL_DANGER = re.compile("[¥￥]|充值|购买|开通|钻石|星石|澎湃|浪花")
MAX_BOX, MAX_SLACK = (559, 518, 36, 31), 6
MAX_POINT = (577, 533)
# The total's 静谧水滴 icon lies at the right end of 「合计」's read box (x ~804-824 of [742,506,80,30]): at least
# TOTAL_ICON_BLUE pixels with B - R > 40 from TOTAL_ICON_IN px inside that box's right end to 6 px into the digits'
# (03:56:05 / 03:58:09: 202 / 237; the price icon's zone 100 / 130; the pink badge's 0).
TOTAL_ICON_BLUE, TOTAL_ICON_IN = 60, 24

PENDING_NAME = "exchange_pending.json"
PENDING_BROKEN = ("每月五抽兑换的安卓兑换记录（数据目录里的 config/android/accounts/<账号>/exchange_pending.json）读不出或"
                  "写不进去；为免重复兑换，没有点「确认」")
SPEND_MARGIN_MINUTES = 10  # no 确认 within this of a game day's end (the record's month is the game day's)


def run(rt) -> bool:
    from navigation.models import NavigationError
    try:
        start = []
        if not pages.to_hud(rt, rejected=lambda frame, reason: start.append((frame, reason)), single=True,
                            accept=shop.recovery_arrow_clear):
            for frame, reason in start:
                rt.diagnostic("android_exchange_start", f"开始时不在大世界，也没法安全地回去：{reason}", image=frame)
            return fail(rt, "没能回到大世界")
        told = shop.tell_account(rt)
        if told is None or rt.stopped:
            return False
        if not pages.tap_shortcut(rt, "shop"):
            return False
        if not shop.open_tab(rt, shop.RESONANCE_TAB, task=TASK):
            return False
        if not open_quiet(rt):
            return False
        spend = options.switch_on(rt, options.EXCHANGE_SPEND)
        cards = scan(rt, spend, told)
        if cards is None:
            return False
        if not leave(rt):
            return False
        report(rt, cards)
        return True
    except claim_records.RecordError as error:
        return stopped(rt, str(error), [shop.frame_now(rt)] if not rt.stopped else [])
    except pages.LayerMismatch as error:
        return stopped(rt, str(error), [error.frame])
    except shop.Stop as error:
        return stopped(rt, str(error), error.frames, detail=error.detail)
    except pages.FrameMismatch as error:
        return stopped(rt, str(error), [error.frame])
    except (pages.GuardRefusal, actions.ScreenUnrecognised, NavigationError) as error:
        frame = getattr(error, "frame", None)
        return stopped(rt, str(error), [frame] if frame is not None else [shop.frame_now(rt)] if not rt.stopped
                       else [], detail=pages.diagnostic_reason(error))


def stopped(rt, reason, frames, detail=None) -> bool:
    """``reason`` for the user; ``detail`` only in the saved failure scene. Frames are saved first."""
    for index, frame in enumerate(frame for frame in frames if frame is not None):
        rt.diagnostic(f"android_exchange_stop_{index}", detail or reason, image=frame)
    return fail(rt, reason)


def fail(rt, reason) -> bool:
    from android.device import android_user_stop
    if not rt.stopped and not android_user_stop():
        rt.log(f"{TASK}：{reason}，本项未完成。")
    return False


# ---------------------------------------------------------------- the 静谧水滴兑换 page (fitted from the 03:36 survey)


@dataclass(frozen=True)
class Card:
    name: str
    box: tuple
    limit: tuple | None  # (left, max) of 「本月限购 left/max」
    price: int | None
    quiet: bool  # the price's currency icon is 静谧水滴's
    sold: bool = False  # 「已售罄」 read over the card

    @property
    def state(self) -> str:
        """"sold_out": 「本月限购0/5」 with 「已售罄」 over the card (its price greyed, its icon not read as blue: device
        04:13); "open": a limit left above 0, no 「已售罄」, the price read with 静谧水滴's icon; else "unknown"."""
        if self.limit is None or self.limit[1] != LIMIT_MAX or self.limit[0] > self.limit[1]:
            return "unknown"
        if self.limit[0] == 0 or self.sold:
            return "sold_out" if self.limit[0] == 0 and self.sold else "unknown"
        return "open" if self.price is not None and self.quiet else "unknown"


def _squash(text) -> str:
    return re.sub(r"\s", "", str(text or ""))


def _rows(recognize, node):
    result = recognize(node)
    if result is None:
        return None
    return [(_squash(row.text), [int(v) for v in row.box]) for row in pages._rows(result)
            if getattr(row, "box", None) is not None and len(row.box) == 4] if actions._hit(result) else []


def _in_grid(box) -> bool:
    x, y, w, h = GRID
    return x <= box[0] and box[0] + box[2] <= x + w and y <= box[1] and box[1] + box[3] <= y + h


def band_v(frame, band) -> float:
    x, y, w, h = band
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    v = hsv[:, :, 2].astype(np.float32)
    rest = v[v < 225]
    return float(rest.mean()) if rest.size else 255.0


def quiet_edge(frame) -> int:
    """The leftmost x (from 140) with V > 195 over QUIET_EDGE_ROWS (the largest of the rows), 999 when none."""
    value = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 2]
    edges = []
    for y in QUIET_EDGE_ROWS:
        xs = np.where(value[y, 140:210] > 195)[0]
        edges.append(140 + int(xs[0]) if xs.size else 999)
    return max(edges)


def tab_look(frame, recognize):
    """"quiet" (静谧水滴兑换 positively selected), "surge" (澎湃浪花兑换 positively selected) or None (not readable:
    each label not read exactly once, or the looks in between). See QUIET_BAND."""
    quiet, surge = _rows(recognize, QUIET_TAB), _rows(recognize, SURGE_TAB)
    if not quiet or not surge or len(quiet) != 1 or len(surge) != 1 or not surge[0][1][1] < quiet[0][1][1]:
        return None
    vq, vs = band_v(frame, QUIET_BAND), band_v(frame, SURGE_BAND)
    if vq >= BAND_LIT and vs <= BAND_DIM and vq - vs >= BAND_GAP and quiet_edge(frame) <= QUIET_EDGE_MAX:
        return "quiet"
    if vs >= SURGE_LIT and vq <= QUIET_DIM and quiet_edge(frame) > QUIET_EDGE_MAX:
        return "surge"
    return None


def grid_rows(recognize):
    rows = _rows(recognize, shop.CARD_TEXT)
    return None if rows is None else [(text, box) for text, box in rows if _in_grid(box)]


def quiet_grid(frame, recognize) -> bool:
    """The grid shows 静谧水滴's prices: at least MIN_PRICES amounts read in it and every one with 静谧水滴's blue icon
    (on 澎湃浪花兑换 every icon is pink), and none of 澎湃浪花's only goods (upstream's SurgeOnlyItems). Upstream's
    QuietGridAnchor names are only on the list's first screens (device 03:48: the lower rows sell cloth and 花露)."""
    rows = grid_rows(recognize)
    if rows is None or any(SURGE_ONLY.search(text) for text, _box in rows):
        return False
    prices = [box for text, box in rows if re.fullmatch(r"\d{1,5}", text) and box[3] >= PRICE_MIN_H
              and not under_sold(rows, box)]
    return len(prices) >= MIN_PRICES and all(icon_quiet(frame, box) for box in prices)


def under_sold(rows, price) -> bool:
    """``price`` belongs to a sold-out card: 「已售罄」 read above it (centre within LIMIT_DX, its top SOLD_DY plus the
    name-to-price gap PRICE_DY above the price's top). Such a price is greyed (its icon no longer blue)."""
    cx = price[0] + price[2] / 2
    return any(text == SOLD_TEXT and abs(box[0] + box[2] / 2 - cx) <= LIMIT_DX
               and SOLD_DY[0] + PRICE_DY[0] <= price[1] - box[1] <= SOLD_DY[1] + PRICE_DY[1] for text, box in rows)


def resonance_selected(frame, recognize) -> bool:
    return shop.tab_state(frame, recognize, shop.RESONANCE_TAB) == "selected"


def on_resonance(screen, frame, recognize) -> bool:
    return pages.is_exactly(screen, shop.TITLE) and resonance_selected(frame, recognize)


def quiet_frame(frame, recognize) -> bool:
    """静谧水滴兑换 positively selected with 共鸣商店 selected (see the module's notes); the exact 商城 title is checked
    beside it (a tap's or swipe's own exact title on both frames, or on_resonance)."""
    return resonance_selected(frame, recognize) and tab_look(frame, recognize) == "quiet" and quiet_grid(frame, recognize)


def quiet_state(screen, frame, recognize) -> bool:
    return pages.is_exactly(screen, shop.TITLE) and quiet_frame(frame, recognize)


def icon_quiet(frame, box) -> bool:
    x, y, w, h = box
    patch = frame[max(0, y - 4):y + h + 4, max(0, x - ICON_LEFT):max(0, x - ICON_LEFT) + ICON_W].astype(np.int16)
    return patch.size > 0 and int(((patch[:, :, 0] - patch[:, :, 2]) > 40).sum()) >= ICON_BLUE


def read_price(text, badge):
    """The amount from the price row's digits (None when it cannot be told): plain digits without a badge; with a
    badge 「-N%」 the digits must split into the price and the struck original with price == original*(100-N)/100."""
    if not re.fullmatch(r"\d{1,5}", text or ""):
        return None
    if badge is None:
        return int(text)
    off = int(badge)
    found = [int(text[:i]) for i in range(1, len(text)) if text[i] != "0"
             and int(text[i:]) * (100 - off) == int(text[:i]) * 100]
    return found[0] if len(found) == 1 else None


def read_total(text, badge):
    """The total from 「合计」's digits (None when it cannot be told): plain digits without a badge; with a badge
    「-N%」 the struck total comes first here (「10040」: 100 struck, 40), so the digits must split into the struck total
    and the total with total == struck*(100-N)/100."""
    if not re.fullmatch(r"\d{1,7}", text or ""):
        return None
    if badge is None:
        return int(text)
    off = int(badge)
    found = [int(text[i:]) for i in range(1, len(text)) if text[i] != "0"
             and int(text[i:]) * 100 == int(text[:i]) * (100 - off)]
    return found[0] if len(found) == 1 else None


def read_card(frame, rows, name, box) -> Card:
    cx = box[0] + box[2] / 2
    limits = [LIMIT_TEXT.match(text) for text, other in rows
              if abs(other[0] + other[2] / 2 - cx) <= LIMIT_DX and LIMIT_DY[0] <= box[1] - other[1] <= LIMIT_DY[1]
              and LIMIT_TEXT.match(text)]
    prices = [(text, other) for text, other in rows if re.fullmatch(r"\d{1,5}", text)
              and abs(other[0] + other[2] / 2 - cx) <= PRICE_DX and PRICE_DY[0] <= other[1] - box[1] <= PRICE_DY[1]]
    badges = [DISCOUNT_TEXT.match(text).group(1) for text, other in rows if DISCOUNT_TEXT.match(text)
              and BADGE_DX[0] <= other[0] - box[0] <= BADGE_DX[1] and BADGE_DY[0] <= other[1] - box[1] <= BADGE_DY[1]]
    sold = any(text == SOLD_TEXT and abs(other[0] + other[2] / 2 - cx) <= LIMIT_DX
               and SOLD_DY[0] <= box[1] - other[1] <= SOLD_DY[1] for text, other in rows)
    limit = (int(limits[0].group(1)), int(limits[0].group(2))) if len(limits) == 1 else None
    price, quiet = None, False
    if len(prices) == 1 and len(badges) <= 1:
        price = read_price(prices[0][0], badges[0] if badges else None)
        quiet = icon_quiet(frame, prices[0][1])
    return Card(name, tuple(box), limit, price, quiet, sold)


def read_cards(frame, recognize) -> dict | None:
    """Each crystal read whole on this frame, by name (absent ones missing); None when the read could not run or a
    name is read more than once."""
    rows = grid_rows(recognize)
    if rows is None:
        return None
    cards = {}
    for name in ITEMS:
        boxes = [box for text, box in rows if text == name]
        if len(boxes) > 1:
            return None
        if boxes:
            cards[name] = read_card(frame, rows, name, boxes[0])
    return cards


def grid_grey(frame):
    x, y, w, h = GRID
    return cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY).astype(np.int16)


def grid_diff(a, b) -> float:
    return float(np.abs(grid_grey(a) - grid_grey(b)).mean())


def view(screen, frame, recognize, layer_fades=False) -> str:
    """``layer_fades``: a frame with part of the 「恭喜获得」 layer read is "pending" (the layer fading out)."""
    if layer_fades:
        from android import mailbox
        if mailbox.layer_seen(recognize):
            return "pending"
    if on_resonance(screen, frame, recognize):
        look = tab_look(frame, recognize)
        if look == "quiet":
            return "quiet" if quiet_grid(frame, recognize) else "pending"
        return look or "pending"
    if pages.nothing_recognised(screen, recognize):
        return "pending"
    return "other"


def wait_view(rt, what, want, source=(), seconds=WAIT_S, layer_fades=False):
    """Fresh frames until two in a row show ``want`` (a view or a tuple of views; the two the same) with the grid in the same place; views in ``source`` and
    "pending" ones are waited through until ``seconds`` (measured on the capture requests); anything else stops with
    its frame. ``(frame, recognize)``, or (None, None) when the run stopped."""
    start, previous = time.monotonic(), None
    while not rt.stopped:
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None, None
        if requested - start >= seconds:
            raise shop.Stop(f"{what}之后画面没有停在预期的地方（超时）", [frame])
        if rt._frame_still_valid(frame):
            seen = view(screen, frame, recognize, layer_fades)
            if seen in (want if isinstance(want, tuple) else (want,)):
                if previous is not None and previous[1] == seen and grid_diff(previous[0], frame) < shop.UNCHANGED_DIFF:
                    return frame, recognize
                previous = (frame, seen)
            else:
                previous = None
                if seen not in source and seen != "pending":
                    raise shop.Stop(f"{what}之后出现了不该出现的画面", [frame])
        rt.pause(.3)
    return None, None


def open_quiet(rt) -> bool:
    """From the 共鸣商店 page as it opened to 静谧水滴兑换: already selected, nothing sent; on 澎湃浪花兑换 one guarded tap on
    the 静谧水滴兑换 label (both tap frames: 共鸣商店 selected, 澎湃浪花兑换 positively selected, the label read once),
    then 静谧水滴兑换 positively selected on two settled frames."""
    frame, recognize = wait_view(rt, "打开共鸣商店", ("surge", "quiet"))
    if frame is None:
        return False
    if quiet_frame(frame, recognize):  # the wait's frame: the exact 商城 title already seen there (view)
        return True

    def on_surge(frame, recognize):  # the exact 商城 title: tap_on_page's own check on both frames
        return resonance_selected(frame, recognize) and tab_look(frame, recognize) == "surge"
    if not pages.tap_on_page(rt, shop.TITLE, QUIET_TAB, accept=on_surge, retry=False, exact=True):
        return False
    frame, _recognize = wait_view(rt, "点了「静谧水滴兑换」", "quiet", source=("surge",))
    return frame is not None


def strip_clear(frame, point, rows) -> bool:
    x, y = point
    hw, hh = STRIP_HALF
    patch = frame[y - hh:y + hh, x - hw:x + hw]
    if patch.size == 0 or patch.reshape(-1, 3).astype(np.float32).std(0).max() > STRIP_STD:
        return False
    if cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[:, :, 2].mean() < STRIP_V:
        return False
    clear = [x - hw - STRIP_TEXT_CLEAR, y - hh - STRIP_TEXT_CLEAR, 2 * (hw + STRIP_TEXT_CLEAR),
             2 * (hh + STRIP_TEXT_CLEAR)]
    return not any(shop._overlaps(box, clear) for _text, box in rows)


def choose_grid_swipe(frame, recognize):
    rows = _rows(recognize, shop.CARD_TEXT)
    if rows is None:
        return None
    for y in GRID_SWIPE_YS:
        begin, end = (GRID_SWIPE_X, y), (GRID_SWIPE_X, y - GRID_STROKE)
        if strip_clear(frame, begin, rows) and strip_clear(frame, end, rows):
            return begin, end
    return None


def grid_swipe(rt, frame, recognize, number):
    """One stroke up the card list from the flat strip right of the cards, both swipe frames on 静谧水滴兑换 (quiet_state)
    with the list where it was decided and both ends still clear; ``(frame, recognize, moved)`` once settled."""
    choice = choose_grid_swipe(frame, recognize)
    if choice is None:
        raise shop.Stop("卡片列表右边找不到可以安全开始滑动的空白处，没有滑动", [frame])
    begin, end = choice
    reference = frame

    def same(frame, recognize):
        rows = _rows(recognize, shop.CARD_TEXT)
        return (rows is not None and quiet_frame(frame, recognize)
                and grid_diff(reference, frame) < shop.UNCHANGED_DIFF and strip_clear(frame, begin, rows)
                and strip_clear(frame, end, rows))

    def unsettled(screen, frame, recognize):
        return on_resonance(screen, frame, recognize) and grid_diff(reference, frame) < shop.UNCHANGED_DIFF

    def attempt():
        return pages.swipe_on_page(rt, shop.TITLE, begin, end, duration=GRID_SWIPE_MS, accept=same, exact=True,
                                   deadline=actions.SWIPE_CONFIRM_DEADLINE_S)
    try:
        if not pages.until_settled(rt, attempt, unsettled, shop.UNREAD_WAIT):
            return None
    except pages.SwipeMismatch as error:
        raise shop.Stop(str(error), [error.frame]) from error
    frame, recognize = wait_view(rt, "滑动卡片列表", "quiet")
    if frame is None:
        return None
    moved = grid_diff(reference, frame) >= shop.UNCHANGED_DIFF
    rt.log(f"{TASK}：第 {number} 次滑动卡片列表 {begin}→{end}，" + ("列表动了。" if moved else "列表没有动。"))
    return frame, recognize, moved


def top_shown(recognize) -> bool:
    """「回到顶部」 matched (TOP_MARK); a check that could not run stops (the list's position cannot be told)."""
    result = recognize(TOP_MARK)
    if result is None:
        raise shop.Stop("检查不了卡片列表是不是在顶部（「回到顶部」按钮）", [])
    return actions._hit(result)


def to_top(rt, frame, recognize):
    """The card list at its top before it is read: with 「回到顶部」 shown (the list scrolled, kept from an earlier
    visit), one guarded tap on that button (a navigation tap: both tap frames on 静谧水滴兑换, quiet_frame, the button
    matched in the same place, no forbidden word near it), then two settled frames of 静谧水滴兑换 without the button.
    ``(frame, recognize)`` to read; (None, None) when the run stopped."""
    if not top_shown(recognize):
        return frame, recognize

    def attempt():
        return pages.tap_on_page(rt, shop.TITLE, TOP_MARK, accept=quiet_frame, retry=False, exact=True)
    if not pages.until_settled(rt, attempt, lambda s, f, r: quiet_state(s, f, r), shop.UNREAD_WAIT):
        return None, None
    frame, recognize = wait_view(rt, "点了「回到顶部」", "quiet")
    if frame is None:
        return None, None
    if top_shown(recognize):
        raise shop.Stop("点了「回到顶部」以后列表仍然不在顶部", [frame])
    rt.log(f"{TASK}：卡片列表停在上次的位置，点了一次「回到顶部」。")
    return frame, recognize


def scan(rt, spend, told=None):
    """The two crystals as first read whole on settled frames of 静谧水滴兑换, by name; with ``spend``, the first card
    read open on the first screen, not recorded as sent this month, is exchanged (exchange: a stop by design after its
    确认, None). A card read but not whole on UNKNOWN_REREADS frames in a row stops; the list is swiped until both were
    read, it stops moving twice or MAX_GRID_SWIPES were made. ``cards["_exchanged"]``: the crystals exchanged here."""
    frame, recognize = wait_view(rt, "确认静谧水滴兑换", "quiet")
    if frame is None:
        return None
    frame, recognize = to_top(rt, frame, recognize)
    if frame is None:
        return None
    cards, swipes, unchanged, rereads, exchanged = {}, 0, 0, 0, set()
    while True:
        read = read_cards(frame, recognize)
        if read is None:
            raise shop.Stop("卡片列表读不出（或同一种水晶读到两次）", [frame])
        fresh = {name: card for name, card in read.items() if name not in cards}
        if any(card.state == "unknown" for card in fresh.values()):
            rereads += 1
            if rereads > shop.UNKNOWN_REREADS:
                bad = next(card for card in fresh.values() if card.state == "unknown")
                raise shop.Stop(f"「{bad.name}」的卡片读不全（限购、价格或价格的货币）", [frame],
                                f"限购 {bad.limit}，价格 {bad.price}，静谧水滴图标 {bad.quiet}")
            frame, recognize = wait_view(rt, "再读一次卡片", "quiet")
            if frame is None:
                return None
            continue
        rereads = 0
        cards.update(fresh)
        if spend and swipes == 0:
            done = None
            for name in ITEMS:
                if name in cards and cards[name].state == "open" and name not in exchanged:
                    exchanged.add(name)
                    if ExchangeRecord(data_root(), bound_account(rt, told)).sent_this_month(name):
                        rt.log(f"{TASK}：这个月已经点过一次「{name}」的「确认」（之后的画面没有确认过），为免重复，这次没有再兑换。")
                        continue
                    done = exchange(rt, told, cards[name])
                    if done is None:
                        return None
                    frame, recognize, cards[name] = done
                    cards.setdefault("_exchanged", []).append(name)
                    break
            if done is not None:
                continue
        if all(name in cards for name in ITEMS) or swipes >= MAX_GRID_SWIPES or unchanged >= 2:
            cards["_spend"], cards["_frame"] = spend, frame
            return cards
        swiped = grid_swipe(rt, frame, recognize, swipes + 1)
        if swiped is None:
            return None
        frame, recognize, moved = swiped
        swipes, unchanged = swipes + 1, 0 if moved else unchanged + 1


def card_tap_accept(card):
    def accept(frame, recognize):
        if not quiet_frame(frame, recognize):
            return False
        read = read_cards(frame, recognize)
        now = None if read is None else read.get(card.name)
        return now is not None and now.state == "open" and now.limit == card.limit and now.price == card.price \
            and actions._near(list(now.box), list(card.box))
    return accept


def bound_account(rt, told):
    """The Binding told at the start while it still holds, else RecordError (no spend without the account)."""
    if not shop.bound(rt, told):
        raise claim_records.RecordError("开始时认不出游戏账号（或之后切换过窗口），没有兑换")
    return told


def data_root():
    from android.paths import DATA_ROOT
    return DATA_ROOT


def now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def month_of(moment) -> str:
    from account_state import game_day
    return f"{game_day(moment):%Y-%m}"


class ExchangeRecord(claim_records.PendingRecord):
    """The crystals whose 确认 was sent for one game account in a game month (account_state.game_day's month, the
    shop's monthly limit): no second 确认 for that crystal that month, whether or not it was seen to land; an entry of
    an earlier month is cleared."""

    def __init__(self, root, binding):
        super().__init__(root, binding, PENDING_NAME, ITEMS, PENDING_BROKEN)

    def sent_this_month(self, name) -> bool:
        try:
            exists = self.path.exists()
        except OSError as error:
            raise claim_records.RecordError(PENDING_BROKEN) from error
        if not exists:
            return False
        entry = self.load()["pending"].get(name)
        if entry is None:
            return False
        from datetime import datetime
        try:
            sent = datetime.fromisoformat(str(entry.get("sent_at")))
        except (TypeError, ValueError):
            return True  # unreadable: kept, it only refuses
        if sent.tzinfo is not None and month_of(sent) < month_of(now()):
            self.clear(name)
            return False
        return True


@dataclass(frozen=True)
class Detail:
    count: int
    total: int  # the total in 静谧水滴 (the struck total split off)
    confirm: tuple  # 「确认」's box
    price_box: tuple
    total_box: tuple  # the total's digits
    label_box: tuple  # 「合计」


def _at_place(box, place, slack=PLACE_SLACK) -> bool:
    return all(abs(box[i] - place[i]) <= slack for i in range(4))


def _in_panel(box) -> bool:
    x, y, w, h = DETAIL_PANEL
    return x <= box[0] and box[0] + box[2] <= x + w and y <= box[1] and box[1] + box[3] <= y + h


def detail_text(screen, recognize, card):
    """The 商品详情 of ``card`` read on one frame from its text alone (Detail), else None: the screen neither the HUD
    nor the quit dialog nor a reward layer, no DETAIL_DANGER word in the panel (raw candidates too), and in the panel
    exactly one 「商品详情」, one name row reading the card's name (a leading 「|」 aside), one 「本月限购a/b」 equal to
    the card's, one price whose amount (its badge read with it) is the card's, one 「合计」 with its digits on its
    line right of it, one 「确认」 exactly, each at its place; the count read (COUNT) and the total equal to count x
    price. The currency icons are checked by detail_pixels."""
    from android import mailbox
    if screen is None or screen.kind in ("hud", "quit_dialog") or mailbox.layer_seen(recognize):
        return None
    raw = shop.detail_rows(recognize, raw=True)
    rows = shop.detail_rows(recognize)
    if not raw or not rows or any(DETAIL_DANGER.search(text) for text, box in raw if _in_panel(box)):
        return None
    rows = [(text, box) for text, box in rows if _in_panel(box)]

    def one(test):
        found = [(text, box) for text, box in rows if test(text, box)]
        return found[0] if len(found) == 1 else None
    title = one(lambda text, box: text == shop.DETAIL_TITLE)
    name = one(lambda text, box: text.lstrip("|｜丨") == card.name and box[0] >= 480)
    limit = one(lambda text, box: LIMIT_TEXT.match(text) is not None)
    price = one(lambda text, box: re.fullmatch(r"\d{1,6}", text) is not None and _at_place(box, PRICE_PLACE))
    badge = one(lambda text, box: DETAIL_BADGE.match(text) is not None)
    label = one(lambda text, box: text == "合计")
    confirms = [(text, box) for text, box in rows if shop.CONFIRM_LABEL in text]
    if None in (title, name, limit, price, label) or len(confirms) != 1 or confirms[0][0] != shop.CONFIRM_LABEL:
        return None
    confirm = confirms[0]
    if not (_at_place(title[1], TITLE_PLACE) and _at_place(name[1], NAME_PLACE) and _at_place(limit[1], LIMIT_PLACE)
            and _at_place(label[1], TOTAL_LABEL_PLACE) and _at_place(confirm[1], CONFIRM_PLACE)):
        return None
    if badge is not None and not _at_place(badge[1], BADGE_PLACE):
        return None
    got = LIMIT_TEXT.match(limit[0])
    off = DETAIL_BADGE.match(badge[0]).group(1) if badge is not None else None
    if (int(got.group(1)), int(got.group(2))) != card.limit or read_price(price[0], off) != card.price:
        return None
    lx, ly, lw, lh = label[1]
    digits = [(text, box) for text, box in rows if re.fullmatch(r"\d{1,7}", text) and abs(box[1] - ly) <= TOTAL_LINE_DY
              and box[0] >= lx + lw - TOTAL_OVERLAP and box[0] + box[2] / 2 > lx + lw and box[0] + box[2] <= TOTAL_RIGHT]
    if len(digits) != 1:
        return None
    total = read_total(digits[0][0], off)
    counted = _rows(recognize, COUNT)
    if total is None or not counted or len(counted) != 1 or not counted[0][0].isdigit():
        return None
    count = int(counted[0][0])
    if count < 1 or total != count * card.price:
        return None
    return Detail(count, total, tuple(confirm[1]), tuple(price[1]), tuple(digits[0][1]), tuple(label[1]))


def detail_pixels(frame, detail) -> bool:
    """The detail's currency icons are 静谧水滴's: the price's (icon_quiet) and the total's, between 「合计」 and its
    digits (at least TOTAL_ICON_BLUE pixels with B - R > 40)."""
    if frame is None or not icon_quiet(frame, list(detail.price_box)):
        return False
    lx, ly, lw, lh = detail.label_box
    x0, x1 = lx + lw - TOTAL_ICON_IN, detail.total_box[0] + 6
    if x1 - x0 < 12:
        return False
    patch = frame[max(0, ly - 6):ly + lh + 6, x0:x1].astype(np.int16)
    return patch.size > 0 and int(((patch[:, :, 0] - patch[:, :, 2]) > 40).sum()) >= TOTAL_ICON_BLUE


class DetailCheck:
    """tap_on_layer's locate / accept / verify for one tap on the 商品详情: locate reads the text (detail_text; it runs
    first on each tap frame) and gives ``point(detail)``, accept wants that read to pass ``want(detail)`` with the account
    told still holding, verify checks the same frame's icons (detail_pixels)."""

    def __init__(self, rt, told, card, want, point):
        self.rt, self.told, self.card, self.want, self.point, self.seen = rt, told, card, want, point, None

    def locate(self, screen, recognize):
        detail = detail_text(screen, recognize, self.card)
        self.seen = detail if detail is not None and self.want(detail) else None
        return None if self.seen is None else self.point(self.seen)

    def accept(self, _screen, _recognize):
        return self.seen is not None and shop.bound(self.rt, self.told)

    def verify(self, frame):
        return self.seen is not None and detail_pixels(frame, self.seen)


def max_guard(screen, recognize) -> str | None:
    """The guard for the stepper's >|: >| matched (MAX_MARK) within MAX_SLACK of MAX_BOX, no shared forbidden word
    within pages.FORBIDDEN_MARGIN of the point."""
    found = recognize(MAX_MARK)
    if found is None:
        return "检查不了要点的地方附近有没有危险按钮"
    if not actions._hit(found) or not _at_place(list(actions._box(found)), MAX_BOX, MAX_SLACK):
        return "数量控件不在原处"
    return pages._forbidden_near(recognize, [MAX_POINT[0], MAX_POINT[1], 1, 1])


def confirm_guard(screen, recognize) -> str | None:
    return pages._forbidden_near(recognize, list(CONFIRM_PLACE))


def centre(box):
    return [box[0] + box[2] // 2, box[1] + box[3] // 2]


def wait_detail(rt, what, card, want, seconds=DETAIL_WAIT_S):
    """Fresh frames until two in a row read the card's 商品详情 whole (text and icons) passing ``want`` with the same
    count and total; frames of the shop beneath (on_resonance) or nothing recognised are waited through until
    ``seconds``; a frame with a DETAIL_DANGER word or anything else stops. The Detail, or None when the run stopped."""
    start, previous = time.monotonic(), None
    while not rt.stopped:
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if requested - start >= seconds:
            raise shop.Stop(f"{what}之后商品详情没有停在预期的样子（超时）", [frame])
        if rt._frame_still_valid(frame):
            detail = detail_text(screen, recognize, card)
            if detail is not None and detail_pixels(frame, detail) and want(detail):
                if previous is not None and (previous.count, previous.total) == (detail.count, detail.total):
                    return detail
                previous = detail
            else:
                previous = None
                raw = shop.detail_rows(recognize, raw=True)
                if raw is None or any(DETAIL_DANGER.search(text) for text, box in raw if _in_panel(box)):
                    raise shop.Stop(f"{what}之后的画面上有不该有的字（或读不出），没有再点", [frame])
                titled = any(text == shop.DETAIL_TITLE for text, box in raw if _in_panel(box))
                if not titled and not on_resonance(screen, frame, recognize) \
                        and not pages.nothing_recognised(screen, recognize):
                    raise shop.Stop(f"{what}之后出现了不该出现的画面", [frame])
        rt.pause(.3)
    return None


def exchange(rt, told, card):
    """Exchange ``card`` (an open card on 静谧水滴兑换) as upstream does: its name tapped (both tap frames: quiet_state,
    the card read whole and the same; for 共鸣水晶 the second exception's allowance), its 商品详情 read whole on two
    frames, >| once when the count is below the monthly limit left (upstream sets the maximum), the count read equal
    to the limit left and the total to count x price on two frames, the record marked, one 确认 (its two tap frames
    reading the same), then 恭喜获得 closed and the list read again (after_confirm). Returns ``(frame, recognize, card)``
    of that list when the exchange is seen to land (the record cleared); None otherwise, and the run is stopped
    (end_run) once 确认 may have been sent without the exchange seen to land."""
    left = card.limit[0]
    record = ExchangeRecord(data_root(), bound_account(rt, told))
    override = {"expected": f"^{card.name}$"}
    allowed = pages.crystal_card_row if card.name == "共鸣水晶" else None
    if not pages.tap_on_page(rt, shop.TITLE, CARD_NAME, override=override, accept=card_tap_accept(card), retry=False,
                             exact=True, allowed_row=allowed):
        return None
    detail = wait_detail(rt, f"点了「{card.name}」", card, lambda d: d.count <= left)
    if detail is None or rt.stopped:
        return None
    if detail.count != left:
        check = DetailCheck(rt, told, card, lambda d: d.count == detail.count, lambda d: list(MAX_POINT))
        if not pages.tap_on_layer(rt, "商品详情（数量控件）", check.accept, MAX_POINT, guard=max_guard,
                                  locate=check.locate, verify=check.verify):
            return None
        detail = wait_detail(rt, "点了数量控件", card, lambda d: d.count == left)
        if detail is None or rt.stopped:
            return None
    expected = (left, left * card.price)
    if (detail.count, detail.total) != expected:
        raise shop.Stop(f"「{card.name}」的数量或合计不对，没有确认", [shop.frame_now(rt)],
                        f"数量 {detail.count}，合计 {detail.total}，应为 {expected}")
    if month_of(now()) != month_of(now() + timedelta(minutes=SPEND_MARGIN_MINUTES)):
        raise shop.Stop("离这个月的限购刷新不到十分钟，为免记录算错月份，没有确认", [shop.frame_now(rt)])
    month = month_of(now())  # each tap frame of the 确认 too must lie SPEND_MARGIN_MINUTES before its end (risk 727)
    check = DetailCheck(rt, told, card, lambda d: (d.count, d.total) == expected and month_of(
        now() + timedelta(minutes=SPEND_MARGIN_MINUTES)) == month, lambda d: centre(d.confirm))
    record.mark(card.name)  # before the tap: a record that cannot be written sends nothing
    before = claim_records.sent_inputs()
    try:
        sent = pages.tap_on_layer(rt, "商品详情（确认）", check.accept, centre(CONFIRM_PLACE), guard=confirm_guard,
                                  locate=check.locate, verify=check.verify)
    except BaseException:
        after = claim_records.sent_inputs()
        claim_records.take_back_if_unsent(before, after, lambda: record.clear(card.name))
        if before is None or after != before:
            end_run(rt)
        raise
    if not sent:
        after = claim_records.sent_inputs()
        claim_records.take_back_if_unsent(before, after, lambda: record.clear(card.name))
        if before is None or after != before:
            end_run(rt)
        return None
    landed = False
    try:
        if rt.stopped:
            return None
        after = after_confirm(rt, told, card, left)
        if after is None or rt.stopped:
            return None
        frame, recognize, now_card = after
        record.clear(card.name, when=lambda: not shop.is_stopped(rt) and shop.bound(rt, told))
        landed = True
        rt.log(f"{TASK}：用 {left * card.price} 静谧水滴兑换了 {left} 个「{card.name}」（点了一次「确认」，关掉了「恭喜获得」，"
               f"回到列表看到它{'已售罄' if now_card.state == 'sold_out' else f'还剩 {now_card.limit[0]} 个'}）。")
        return frame, recognize, now_card
    finally:
        if not landed:
            end_run(rt)


def after_confirm(rt, told, card, count):
    """What follows the 确认 (device 2026-12-10 04:12:53): the 「恭喜获得」 layer over the shop, closed by one guarded tap
    on its blank space as the weekly gifts close it (mailbox.is_claim_layer with nothing read around redeem.DISMISS_POINT
    and the account still told, on both tap frames; the point plain, no input strip); then 静谧水滴兑换 settled again with
    the card read sold out (「已售罄」, 0/5) or with fewer left than before. ``(frame, recognize, card now)``; anything
    else stops with its frames saved (the record kept, the run ended by the caller); None when the run stopped."""
    from android import mailbox, redeem
    what = f"兑换「{card.name}」"
    start = time.monotonic()
    while not rt.stopped:  # the layer, or the list back without one
        requested = time.monotonic()
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if requested - start >= shop.AFTER_LAYER_WAIT + AFTER_CONFIRM_S:
            keep_after(rt, what, frame)
            return None
        if rt._frame_still_valid(frame):
            if mailbox.is_claim_layer(screen, recognize):
                break
            if view(screen, frame, recognize) == "quiet":
                break
        rt.pause(.3)
    if rt.stopped:
        return None
    if mailbox.is_claim_layer(screen, recognize):
        def accept(screen_, recognize_):
            return mailbox.is_claim_layer(screen_, recognize_) and mailbox.blank_at_point(recognize_) \
                and shop.bound(rt, told)

        def dismiss():
            return pages.tap_on_layer(rt, f"{what}后的「恭喜获得」奖励层", accept, redeem.DISMISS_POINT,
                                      verify=lambda frame_: not redeem.strip_open(frame_) and mailbox.point_plain(frame_))
        try:
            if not pages.until_settled(rt, dismiss, lambda screen_, frame_, recognize_: (
                    shop.partial_layer(screen_, recognize_) and shop.bound(rt, told)), shop.UNREAD_WAIT):
                return None
        except pages.FrameMismatch as error:
            keep_after(rt, what, error.frame, str(error))
            return None
    for _attempt in range(shop.UNKNOWN_REREADS + 1):
        frame, recognize = wait_view(rt, f"{what}后关掉奖励层", "quiet", source=("pending",),
                                     seconds=shop.AFTER_LAYER_WAIT, layer_fades=True)
        if frame is None:
            return None
        read = read_cards(frame, recognize)
        now_card = None if read is None else read.get(card.name)
        if now_card is None or now_card.state == "unknown":
            continue
        if now_card.state == "sold_out" or (now_card.limit[0] < card.limit[0]):
            return frame, recognize, now_card
        break
    keep_after(rt, what, frame, "回到列表后这张卡既没有已售罄、剩下的也没有变少")
    return None


def keep_after(rt, what, frame, why="之后出现的画面没有认出来"):
    """Stop after the 确认 went out: the frame saved first, the record kept (it only refuses), the run ended by the
    caller."""
    stopped(rt, f"{what}点了一次「确认」之后：{why}；兑换记录留着（这个月不会再点这一张），存下截图后停下，不再点别的；"
                "这一轮后面的任务也不再开始，请在游戏里看一下", [frame] if frame is not None else [])


def end_run(rt) -> None:
    """After the 确认 went out (or may have): no later task of the batch starts (realm.end_run)."""
    from android import realm
    realm.end_run(rt)


def leave(rt) -> bool:
    """The back arrow from the 共鸣商店 page (both tap frames on it, the arrow clear of every price zone), then the HUD."""
    try:
        if not pages.tap_on_page(rt, shop.TITLE, actions.BACK_ARROW, accept=lambda frame, recognize: (
                resonance_selected(frame, recognize) and shop.arrow_clear(frame, recognize)), retry=False, exact=True):
            return False
    except pages.PageMismatch as error:
        raise shop.Stop(f"离开商城时：{error}", [shop.frame_now(rt)]) from error
    frame, _recognize = shop.watch(rt, "点了商城的返回箭头", ("hud",), source=shop.SHOP_VIEWS,
                                   seconds=shop.LEAVE_WAIT, fade=pages.FADE_ALLOWANCE, half_read=True)
    return frame is not None


UNSEEN_STAGE = "android_exchange_unseen"


def report(rt, cards) -> None:
    """The crystals as read; a crystal not seen keeps the screen read last as a local failure record (UIDs masked, as
    every diagnostic image) so that where the list stood can be checked (risks 393, 396)."""
    unseen = [name for name in ITEMS if cards.get(name) is None]
    if unseen and cards.get("_frame") is not None:
        rt.diagnostic(UNSEEN_STAGE, f"这一页没有看到「{'」「'.join(unseen)}」", image=cards["_frame"])
    for name in ITEMS:
        card = cards.get(name)
        if card is None:
            # 12-10 06:22: the list at its top after 共鸣水晶 sold out (04:13) began with 噗灵; at 03:36, still open, it
            # was the first card: a card sold out this month moves down the list (seen once).
            rt.log(f"{TASK}：这一页没有看到「{name}」，没有兑换（本月已兑换完的卡片会移到列表后面，可能已经兑换完）。")
        elif name in cards.get("_exchanged", ()):
            continue
        else:
            left = "本月已兑换完" if card.state == "sold_out" else f"本月还能兑换 {card.limit[0]} 个"
            why = "开关关着" if not cards.get("_spend") else "这次没有兑换"
            rt.log(f"{TASK}：「{name}」{left}（本月限购 {card.limit[0]}/{card.limit[1]}）" +
                   (f"，每个 {card.price} 静谧水滴；没有兑换（{why}）。" if card.state == "open" else "。"))

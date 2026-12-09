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
opened by a tap on its name; its 商品详情 has never been seen on the phone: the task stops by design with its frames
saved (STOP_DETAIL_UNFITTED), nothing more sent, until the dialog is fitted (upstream: the maximum count, then one
confirm). With the switch off nothing is opened.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

import cv2
import numpy as np

from android import actions, options, pages, shop

TASK = "每月五抽兑换"
STOP_DETAIL_UNFITTED = ("商品详情在手机上还没有拟合过：点开了卡片的详情，存下截图后照设计停下，没有点数量、没有确认，"
                        "什么都没有兑换；详情框还开着，请在游戏里关掉")
SURVEY_FRAMES = 2  # frames of an unseen screen saved before the stop
SURVEY_GAP_S = 1.0
DETAIL_WAIT_S = 1.5

QUIET_TAB = "MaaNikki_Android_ExchangeQuietTab"
SURGE_TAB = "MaaNikki_Android_ExchangeSurgeTab"
CARD_NAME = "MaaNikki_Android_ExchangeCardName"
ITEMS = ("共鸣水晶", "启示水晶")
LIMIT_MAX = 5
# The card area (x 300-1160, y 85-655): the second exception's x range, above the corner that may show the UID.
GRID = (300, 85, 860, 570)
QUIET_ANCHORS = re.compile("噗灵|纯真丝线|闪亮泡泡|万象星实|棱镜")
SURGE_ONLY = re.compile("慢慢恢复花露|缓速花露|眩晕花露|无敌碎星闪粉")
LIMIT_TEXT = re.compile(r"^本月限购(\d+)/(\d+)$")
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
MAX_GRID_SWIPES = 6
WAIT_S = 6.0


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
        cards = scan(rt, spend)
        if cards is None:
            return False
        if not leave(rt):
            return False
        report(rt, cards)
        return True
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

    @property
    def state(self) -> str:
        if self.limit is None or self.price is None or not self.quiet or self.limit[1] != LIMIT_MAX \
                or self.limit[0] > self.limit[1]:
            return "unknown"
        return "sold_out" if self.limit[0] == 0 else "open"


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


def quiet_grid(recognize) -> bool:
    """The grid shows 静谧水滴's goods (two of upstream's QuietGridAnchor names) and none of 澎湃浪花's only goods."""
    rows = grid_rows(recognize)
    if rows is None:
        return False
    anchors = {QUIET_ANCHORS.search(text).group(0) for text, _box in rows if QUIET_ANCHORS.search(text)}
    return len(anchors) >= 2 and not any(SURGE_ONLY.search(text) for text, _box in rows)


def resonance_selected(frame, recognize) -> bool:
    return shop.tab_state(frame, recognize, shop.RESONANCE_TAB) == "selected"


def on_resonance(screen, frame, recognize) -> bool:
    return pages.is_exactly(screen, shop.TITLE) and resonance_selected(frame, recognize)


def quiet_frame(frame, recognize) -> bool:
    """静谧水滴兑换 positively selected with 共鸣商店 selected (see the module's notes); the exact 商城 title is checked
    beside it (a tap's or swipe's own exact title on both frames, or on_resonance)."""
    return resonance_selected(frame, recognize) and tab_look(frame, recognize) == "quiet" and quiet_grid(recognize)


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


def read_card(frame, rows, name, box) -> Card:
    cx = box[0] + box[2] / 2
    limits = [LIMIT_TEXT.match(text) for text, other in rows
              if abs(other[0] + other[2] / 2 - cx) <= LIMIT_DX and LIMIT_DY[0] <= box[1] - other[1] <= LIMIT_DY[1]
              and LIMIT_TEXT.match(text)]
    prices = [(text, other) for text, other in rows if re.fullmatch(r"\d{1,5}", text)
              and abs(other[0] + other[2] / 2 - cx) <= PRICE_DX and PRICE_DY[0] <= other[1] - box[1] <= PRICE_DY[1]]
    badges = [DISCOUNT_TEXT.match(text).group(1) for text, other in rows if DISCOUNT_TEXT.match(text)
              and BADGE_DX[0] <= other[0] - box[0] <= BADGE_DX[1] and BADGE_DY[0] <= other[1] - box[1] <= BADGE_DY[1]]
    limit = (int(limits[0].group(1)), int(limits[0].group(2))) if len(limits) == 1 else None
    price, quiet = None, False
    if len(prices) == 1 and len(badges) <= 1:
        price = read_price(prices[0][0], badges[0] if badges else None)
        quiet = icon_quiet(frame, prices[0][1])
    return Card(name, tuple(box), limit, price, quiet)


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


def view(screen, frame, recognize) -> str:
    if on_resonance(screen, frame, recognize):
        look = tab_look(frame, recognize)
        if look == "quiet":
            return "quiet" if quiet_grid(recognize) else "pending"
        return look or "pending"
    if pages.nothing_recognised(screen, recognize):
        return "pending"
    return "other"


def wait_view(rt, what, want, source=(), seconds=WAIT_S):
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
            seen = view(screen, frame, recognize)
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


def scan(rt, spend):
    """The two crystals as first read whole on settled frames of 静谧水滴兑换, by name; with ``spend``, the first card
    read open on the first screen is opened (open_detail: a stop by design). A card read but not whole on
    MAX_REREADS frames in a row stops; the list is swiped until both were read or it stops moving twice."""
    frame, recognize = wait_view(rt, "确认静谧水滴兑换", "quiet")
    if frame is None:
        return None
    cards, swipes, unchanged, rereads = {}, 0, 0, 0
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
            for name in ITEMS:
                if name in cards and cards[name].state == "open":
                    return open_detail(rt, frame, cards[name])
        if len(cards) == len(ITEMS):
            return cards
        if swipes >= MAX_GRID_SWIPES or unchanged >= 2:
            return cards  # the list's end (or the bound): the rest is reported as not on this page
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


def open_detail(rt, frame, card):
    """One guarded tap on the card's name (both tap frames: quiet_state, the card read whole and the same; for
    共鸣水晶 the second exception's allowance), then the unseen 商品详情: its frames saved, a stop by design."""
    override = {"expected": f"^{card.name}$"}
    allowed = pages.crystal_card_row if card.name == "共鸣水晶" else None
    if not pages.tap_on_page(rt, shop.TITLE, CARD_NAME, override=override, accept=card_tap_accept(card), retry=False,
                             exact=True, allowed_row=allowed):
        return None
    frames = []
    rt.pause(DETAIL_WAIT_S)
    for index in range(SURVEY_FRAMES):
        if index:
            rt.pause(SURVEY_GAP_S)
        shot = shop.frame_now(rt)
        if shot is None:
            return None
        frames.append(shot)
    stopped(rt, STOP_DETAIL_UNFITTED, frames, detail=f"{card.name}：限购 {card.limit}，价格 {card.price}")
    return None


def leave(rt) -> bool:
    """The back arrow from the 共鸣商店 page (both tap frames on it, the arrow clear of every price zone), then the HUD."""
    try:
        if not pages.tap_on_page(rt, shop.TITLE, actions.BACK_ARROW, accept=lambda frame, recognize: (
                resonance_selected(frame, recognize) and shop.arrow_clear(frame, recognize)),
                retry=False, exact=True):
            return False
    except pages.PageMismatch as error:
        raise shop.Stop(f"离开商城时：{error}", [shop.frame_now(rt)]) from error
    frame, _recognize = shop.watch(rt, "点了商城的返回箭头", ("hud",), source=shop.SHOP_VIEWS,
                                   seconds=shop.LEAVE_WAIT, fade=pages.FADE_ALLOWANCE, half_read=True)
    return frame is not None


def report(rt, cards) -> None:
    for name in ITEMS:
        card = cards.get(name)
        if card is None:
            rt.log(f"{TASK}：静谧水滴兑换里没有看到「{name}」（列表滑到底也没有）。")
        else:
            left = "本月已兑换完" if card.state == "sold_out" else f"本月还能兑换 {card.limit[0]} 个"
            rt.log(f"{TASK}：「{name}」{left}（本月限购 {card.limit[0]}/{card.limit[1]}），每个 {card.price} 静谧水滴；"
                   "没有兑换（开关关着）。")

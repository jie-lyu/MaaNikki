"""朝夕心愿's 素材激化 step (risk 718): the frame readers (page track lead 79, 2026-12-11) and the step (lead 80, below
"the step"; the maintainer 12-11: 「按照windows版逻辑做，允许各跑1次任务」).

Proven on the device 2026-12-11 18:04-18:11 (account entry 2): the task's dev run from the HUD through 「前往」, the
loading screen, two forward pushes, the prompt, the station, 闪亮泡泡, 纽扣松果's cell and box, the box's 确认 and the
filled slot (DEV_STOP_ENV=slot); the final confirmation 「激化材料」 then sent once by the probe on final_ready, the
screens after it, the reward layer, the way out and the proof done by guarded probe taps. The code after the final
confirmation (commit, watch_final, after_final, the way out after it) is proven by tests only (its first live run is a
later approved one).

Upstream (agent/daily/gameplay.py jihua, jihua_stage_materials, jihua_leave): 奇想日历 -> 幻境挑战 -> 「素材激化幻境」 ->
「前往」 (MaaNikki_Jihua_Go) -> the realm -> the prompt, else the stick forward 0.5 s at a time, at most 5 times -> the
interact key -> the station -> the product 「闪亮泡泡」 -> a material cell (preferred 星荧草, 纽扣松果, 小绵菊, searched
through the scrolled grid by icon) -> the quantity box at the game's default quantity -> its 「确认」 (into the slot) ->
「最终确认」 -> the animation skipped -> the reward layer -> back to the realm view -> the stick back 3 s through the portal
-> the open world, proven by the calendar's 幻境挑战 entry opening (the ordinary HUD shows inside the realm too).

On the phone (survey 2026-12-11 17:34-17:49, account entry 2):
- 素材激化幻境: 「前往」 alone under 奖励预览 (pages.jihua_go_row, risk 717). ~10 s loading (a quote and a percentage).
- The realm's view reads as the open-world ``hud`` (shortcut row, quest bar, minimap); two forward pushes of 0.5 s
  brought the prompt 「打开素材激化台」 (the only row in move.PROMPT_COLUMN; upstream's keyword is 素材激化台).
- The station: title 「素材激化」 at STATION_TITLE_BOX with its back arrow left of it; read_screen says ``unknown``.
  选择产物 shows 噗灵, 丝线, 闪亮泡泡; once 闪亮泡泡 is chosen the right panel shows 预计获得 闪亮泡泡, 消耗材料 with five
  empty slots, 「消耗：0」 and the button 「激化材料」; the left grid shows icons and owned counts only, no names.
- A cell opens the box 「选择材料」: 「请选择放入<name>的数量」, a stepper at 1, 预计获得 <n>, 需消耗 <energy> (the blue
  活跃能量 icon), 清空 and 确认, a star-shaped close mark at its top right (closes it, nothing put in).
  One portion: 星荧草 30 活跃能量 for 300 泡泡; 纽扣松果 and 小绵菊 10 for 100.
- The way out: the station's back arrow -> the realm view with the prompt; one back push of 1.5 s reached the portal
  (a 星海 loading screen), then the 星海 open world.

Departure from upstream's order (the orchestrator 12-11 17:50, decision (1)): only a material whose one portion costs
exactly COST (10 活跃能量) is used: 纽扣松果 first, 小绵菊 when 纽扣松果's cell is not found or its owned count is 0;
星荧草 (30 a portion: above what the maintainer was told) is never used, and the grid is never scrolled (a new gesture
for no gain: the yield per energy is the same). The icon only proposes a cell; the material is confirmed by the name
read in the box (exactly 「请选择放入<name>的数量」 on both frames) with quantity 1, 需消耗 COST on the energy icon and
预计获得 GAIN; anything else: the star close, "not done".
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass

from android import actions, claim_records, pages, realm, reward_layer, screen_rows
from android.claim_records import RecordError

GO_TITLE = "素材激化幻境"  # the realm page (pages.JIHUA_GO_TITLE); its 「前往」: pages.jihua_go_row (risk 717)
PROMPT = "打开素材激化台"
STATION_TITLE, STATION_TITLE_BOX = "素材激化", (76, 17, 92, 29)
STATION_BACK = (32, 20, 28, 26)  # the arrow left of the title
PRODUCT = "闪亮泡泡"  # upstream JihuaTarget default Bubble
PRODUCT_BOX = (954, 417, 119, 38)  # on 选择产物
CHOSEN_ROWS = {"预计获得": (753, 106), "消耗材料": (792, 417)}  # the right panel once a product is chosen
CHOSEN_PRODUCT_BOX = (970, 154, 98, 30)  # 闪亮泡泡 under 预计获得
STAGE_BUTTON = "激化材料"
STAGE_COST = re.compile(r"^消耗[：:](\d{1,4})$")  # 「消耗：0」 above 激化材料, the staged energy
PLACE_SLACK = 16
COST, GAIN, COUNT = 10, 100, 1
MATERIALS = ("纽扣松果", "小绵菊")  # the order used; 星荧草 never (see above)
ICONS = {"纽扣松果": "T_Icon_item_INS0028", "小绵菊": "T_Icon_item_INS0029"}  # upstream catalog game_img
GRID = (51, 75, 628, 529)  # upstream AreaJihuaCostSelect's roi
ICON_SCALES, ICON_MIN = (0.39, 0.40, 0.41, 0.42), 0.9  # survey: 0.92 and 0.94 on their cells, others below 0.6
COUNT_BAND = 50  # the owned count's centre within this many px above the cell's bottom (survey: 193 at 23 px)
BOX_ROWS = {"选择材料": (582, 173), "清空": (461, 504), "确认": (740, 505)}
BOX_NAME = re.compile(r"^请选择放入(.+)的数量$")
BOX_COUNT_AT, BOX_GAIN_AT, BOX_COST_AT = (631, 280), (736, 396), (746, 435)  # the digits' top-left (survey)
BOX_LABELS = {"预计获得": (480, 395), "需消耗": (480, 436)}
BOX_CLOSE = (948, 173, 24, 24)
ENERGY_ICON = (746, 433, 22, 28)  # the blue 活跃能量 icon left of 需消耗's number
ENERGY_HUE, ENERGY_MIN_PIXELS = (95, 115), 40  # survey: hue 104, 85 px; the gain row's icon: 3 px


def _pairs(rows):
    """``(text, box)`` of screen_rows.frame_rows' rows (which also carry every box a row was read at)."""
    return [(row[0], list(row[1])) for row in rows or ()]


def _at(box, place, slack=PLACE_SLACK) -> bool:
    return abs(box[0] - place[0]) <= slack and abs(box[1] - place[1]) <= slack


def _one_at(rows, text, place):
    """``text`` read exactly once near ``place`` (it may also show elsewhere: 预计获得 under the box)."""
    own = [box for row_text, box in rows if row_text == text and _at(box, place)]
    return own[0] if len(own) == 1 else None


def _once(rows, text, place):
    own = [box for row_text, box in rows if row_text == text]
    return own[0] if len(own) == 1 and _at(own[0], place) else None


def prompt_box(rows):
    """``(box, reason)``: the realm's prompt: the rows centred in move.PROMPT_COLUMN are exactly one, reading exactly
    PROMPT (orchestrator 17:39); else (None, why)."""
    rows = _pairs(rows)
    from android import move
    x0, y0, x1, y1 = move.PROMPT_COLUMN
    column = [(text, box) for text, box in rows
              if x0 <= box[0] + box[2] / 2 <= x1 and y0 <= box[1] + box[3] / 2 <= y1]
    if not column:
        return None, "提示栏里没有文字"
    if len(column) != 1:
        return None, f"提示栏里有 {len(column)} 行文字"
    if column[0][0] != PROMPT:
        return None, "提示栏里的文字不是「打开素材激化台」"
    return list(column[0][1]), None


def on_station(rows) -> bool:
    """The station: its title read once at its place, no box open over it."""
    rows = _pairs(rows)
    return _once(rows, STATION_TITLE, STATION_TITLE_BOX) is not None and not any(
        text in BOX_ROWS or text == "最终确认" for text, _box in rows)


def product_chosen(rows) -> bool:
    """The station with PRODUCT chosen: 预计获得 and 消耗材料 at their places, PRODUCT once under 预计获得."""
    rows = _pairs(rows)
    return (on_station(rows) and all(_once(rows, text, place) is not None for text, place in CHOSEN_ROWS.items())
            and _once(rows, PRODUCT, CHOSEN_PRODUCT_BOX) is not None)


def staged_cost(rows):
    """The staged energy 「消耗：N」 above 激化材料 (N), or None when not read exactly once."""
    rows = _pairs(rows)
    found = [int(m.group(1)) for text, _box in rows for m in [STAGE_COST.match(text)] if m]
    return found[0] if len(found) == 1 else None


def icon_cell(image, name):
    """``(score, box)``: upstream's icon of ``name`` in GRID (masked TM_CCOEFF_NORMED over ICON_SCALES); box None
    below ICON_MIN or cut by the grid's edge. The grid is not scrolled: a material not in the first view is absent."""
    import cv2
    import numpy as np
    from android.paths import RESOURCE_ROOT
    x, y, w, h = GRID
    roi = image[y:y + h, x:x + w]
    icon = cv2.imread(str(RESOURCE_ROOT / "resource" / "image" / "game" / "ui" / (ICONS[name] + ".png")),
                      cv2.IMREAD_UNCHANGED)
    if icon is None:
        return -1.0, None
    best = (-1.0, None)
    for scale in ICON_SCALES:
        small = cv2.resize(icon, None, fx=scale, fy=scale)
        mask = (small[:, :, 3] > 128).astype(np.uint8) * 255
        result = cv2.matchTemplate(roi, small[:, :, :3], cv2.TM_CCOEFF_NORMED, mask=mask)
        result[~np.isfinite(result)] = -1
        _, top, _, at = cv2.minMaxLoc(result)
        if top > best[0]:
            best = (float(top), [at[0] + x, at[1] + y, small.shape[1], small.shape[0]])
    score, box = best
    if box is None or score < ICON_MIN or box[1] < y + 10 or box[1] + box[3] > y + h - 10:
        return score, None
    return score, box


def owned(rows, cell):
    """The owned count printed in ``cell``'s lower part (one digits row centred there), or None."""
    rows = _pairs(rows)
    x, y, w, h = cell
    found = [int(text) for text, box in rows if text.isdigit()
             and x <= box[0] + box[2] / 2 <= x + w and y + h - COUNT_BAND <= box[1] + box[3] / 2 <= y + h + 10]
    return found[0] if len(found) == 1 else None


@dataclass(frozen=True)
class Box:
    name: str | None
    count: int | None
    gain: int | None
    cost: int | None
    energy_icon: bool


def _digits_at(rows, place, slack=PLACE_SLACK):
    found = [int(text) for text, box in rows if text.isdigit() and _at(box, place, slack)]
    return found[0] if len(found) == 1 else None


def energy_icon(image) -> bool:
    import cv2
    import numpy as np
    x, y, w, h = ENERGY_ICON
    hsv = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    lit = (hsv[:, 1] > 60) & (hsv[:, 2] > 120) & (hsv[:, 0] >= ENERGY_HUE[0]) & (hsv[:, 0] <= ENERGY_HUE[1])
    return int(np.count_nonzero(lit)) >= ENERGY_MIN_PIXELS


def read_box(rows, image):
    """The 「选择材料」 box (its title, 清空, 确认 and both labels once at their places), else None."""
    rows = _pairs(rows)
    if any(_once(rows, text, place) is None for text, place in BOX_ROWS.items()) \
            or any(_one_at(rows, text, place) is None for text, place in BOX_LABELS.items()):
        return None
    names = [m.group(1) for text, _box in rows for m in [BOX_NAME.match(text)] if m]
    return Box(names[0] if len(names) == 1 else None, _digits_at(rows, BOX_COUNT_AT), _digits_at(rows, BOX_GAIN_AT),
               _digits_at(rows, BOX_COST_AT), image is not None and energy_icon(image))


def box_numbers_fit(box, name) -> bool:
    """The box's texts the material goes in on: ``name`` read, quantity COUNT, GAIN, COST (the icon aside)."""
    return (box is not None and box.name == name and box.count == COUNT and box.gain == GAIN and box.cost == COST)


def box_fits(box, name) -> bool:
    """The box the material goes in on: ``name`` read, quantity COUNT, GAIN, COST on the energy icon."""
    return box_numbers_fit(box, name) and box.energy_icon



# The filled slot (the first device run, 2026-12-11 18:06, account entry 2: after the box's 确认 with 纽扣松果): the
# station with 闪亮泡泡 chosen, 「消耗：10」 at the staged cost's place, 预计获得's number 100 at FILLED_GAIN_AT, the
# used cell's count read 「1/193」 (put in / owned) where the owned count was, the button 「激化材料」 at FINAL_BOX and the
# energy 「168/350+」 at the top right. That button is upstream's final confirmation (MaaNikki_Jihua_FinalConfirm).
FINAL_BOX = (952, 608, 130, 38)
FILLED_GAIN_AT = (995, 331)
SLOT_COUNT = re.compile(r"^(\d{1,3})/(\d{1,5})$")


def final_ready(rows, cell, owned_before):
    """The filled slot the final confirmation is sent on (both tap frames): PRODUCT chosen (product_chosen), the staged
    cost exactly COST, 预计获得 GAIN, 「激化材料」 once at FINAL_BOX, exactly one 「N/M」 count on the grid and it is
    COUNT/``owned_before`` inside ``cell``'s lower part, and the energy at the top right (realm.PAGE_ENERGY_AREA) read
    and at least COST. ``rows``: screen_rows.frame_rows' rows (text, box, every box)."""
    pairs = _pairs(rows)
    if not product_chosen(pairs) or staged_cost(pairs) != COST or _digits_at(pairs, FILLED_GAIN_AT) != GAIN \
            or _once(pairs, STAGE_BUTTON, FINAL_BOX) is None:
        return False
    gx, gy, gw, gh = GRID
    counts = [(m, box) for text, box in pairs for m in [SLOT_COUNT.match(text)]
              if m and gx <= box[0] + box[2] / 2 <= gx + gw and gy <= box[1] + box[3] / 2 <= gy + gh]
    if len(counts) != 1:
        return False
    found, box = counts[0]
    x, y, w, h = cell
    if (int(found.group(1)), int(found.group(2))) != (COUNT, owned_before) \
            or not (x <= box[0] + box[2] / 2 <= x + w and y + h - COUNT_BAND <= box[1] + box[3] / 2 <= y + h + 10):
        return False
    energy = realm.area_energy(list(rows), realm.PAGE_ENERGY_AREA)
    return energy is not None and energy[0] >= COST

# ---- the step (page track lead 80, 2026-12-11) ----
#
# 朝夕心愿's step (daily.jihua_first, switch options.ZHAOXI_JIHUA, off by default; only on an unfinished 素材激化 wish
# read today, wish_scan code J, strict; or DEV_ENV for the one approved run). Once a game day per account (JihuaRecord,
# written before the final confirmation). Before 「前往」 any stop is "not done" (StepNotDone: daily walks back by the
# pages' back arrows, risk 709). The realm's view reads as the open-world ``hud``, so the realm is known only
# positively: 「前往」 sent, a loading screen seen after it, then the HUD; from then on the step is "in the realm" until
# the way out is proven (a loading screen after a back push, the HUD, then the calendar's 幻境挑战 page opening, as
# upstream jihua_leave proves it). Nothing of the open world is done in the realm; a stop in it ends the run
# (realm.end_run) with the character where it is, unless the way out was walked and proven first.

PAGE = GO_TITLE
TITLES = (realm.CALENDAR, realm.HUB, PAGE)
CARD = "MaaNikki_Android_RealmJihuaCard"  # 「素材激化幻境」 on 幻境挑战 (survey [846,510,185,68])
GO = "MaaNikki_Android_JihuaGo"  # 「前往」 on 素材激化幻境 (pages.jihua_go_row, risk 717)
KEY = "jihua"
RECORD_NAME = "jihua_record.json"
RECORD_BROKEN = ("素材激化的安卓记录（数据目录里的 config/android/accounts/<账号>/jihua_record.json）读不出或写不进去；"
                 "为免重复激化，这次没有激化")
NAME = "朝夕心愿 · 素材激化"
# The dev override (the orchestrator 12-11: one real run allowed): set to today's game day, the step runs with the
# switch on whatever the wish list says. Today's record still refuses a second portion. Never set by the client.
DEV_ENV = "MAANIKKI_ANDROID_DEV_JIHUA"
# Dev only: "slot" stops the step on the filled-slot view after the box's 确认 (the record written: the final
# confirmation is then sent by hand, the first live run of 12-11), frame kept. Never set by the client.
DEV_STOP_ENV = "MAANIKKI_ANDROID_DEV_JIHUA_STOP"
LOADING_AREA = (1140, 595, 140, 70)  # the percentage at the bottom right (survey: 「0%」 [1192,625,40,30], 「100%」 [1182,625])
LOADING_PCT = re.compile(r"^\d{1,3}%$")
FORWARD_ANGLE, FORWARD_S, FORWARD_MAX = 270, 0.5, 5  # upstream: forward 0.5 s at a time, at most 5 times
BACK_ANGLE, BACK_S, BACK_MAX = 90, 1.5, 2  # upstream: back 3 s; android.gesture.GESTURE_MAX_S 1.5 s a push
ENTER_WAIT, LEAVE_WAIT = 40.0, 30.0  # 「前往」 / the portal to the HUD (survey: ~10 s of loading)
LOADING_SHOW_WAIT = 20.0  # 「前往」 to its loading screen
PUSH_WATCH = 4.0  # after a push: its loading screen or two settled realm frames within this


class Stop(realm.Stop):
    pass


class NotDone(Exception):
    """Nothing of the portion put in yet: the step is not done (the realm left first when it was entered)."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = list(frames)


STEP_ERRORS = (Stop, realm.Stop, NotDone, pages.FrameMismatch, pages.GuardRefusal, actions.ScreenUnrecognised)
TAP_ERRORS = (realm.Stop, pages.FrameMismatch, pages.GuardRefusal, actions.ScreenUnrecognised)


def data_root():
    return realm.data_root()


def sent_inputs():
    return claim_records.sent_inputs()


def dev_forced() -> bool:
    """DEV_ENV set to today's game day."""
    from account_state import game_day
    wanted = os.environ.get(DEV_ENV, "").strip()
    return bool(wanted) and wanted == str(game_day(realm.now()))


def dev_stop() -> str:
    return os.environ.get(DEV_STOP_ENV, "").strip() if dev_forced() else ""


class JihuaRecord(claim_records.PendingRecord):
    """The final confirmation sent for one game account on a game day (KEY): no second portion that game day."""

    def __init__(self, root, binding):
        super().__init__(root, binding, RECORD_NAME, (KEY,), RECORD_BROKEN)

    def done_today(self) -> bool:
        from android.daily import sent_on_earlier_day
        entry = self.load()["pending"].get(KEY)
        if entry is None:
            return False
        if sent_on_earlier_day(entry, realm.now()):
            self.clear(KEY)
            return False
        return True


# ---- frame predicates (rows: screen_rows.frame_rows) ----

def loading(screen, rows) -> bool:
    """A loading screen: not the HUD, a percentage alone at LOADING_AREA (the 大喵 / 旅者 quotes vary)."""
    if screen is not None and screen.kind == "hud":
        return False
    x, y, w, h = LOADING_AREA
    return any(LOADING_PCT.match(text) and x <= box[0] + box[2] / 2 <= x + w and y <= box[1] + box[3] / 2 <= y + h
               for text, box in _pairs(rows))


def realm_view(screen, rows) -> bool:
    """The walkable view (inside the realm known from the way in): read_screen's ``hud`` (never a loading screen,
    which loading() never takes for the HUD). ``rows`` for the callers' symmetry."""
    return screen is not None and screen.kind == "hud"


def prompt_empty(rows) -> bool:
    return prompt_box(rows)[1] == "提示栏里没有文字"


def centre(box):
    return [int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)]


def pick(image, rows):
    """The material used and its cell: ``(name, cell, owned)`` for the first of MATERIALS whose icon cell is found with
    an owned count above 0 (纽扣松果, else 小绵菊); ``(name, None, None)`` when a found cell's count is not read (that
    material is neither absent nor 0: nothing chosen); None when neither is there to use."""
    for name in MATERIALS:
        _score, cell = icon_cell(image, name)
        if cell is None:
            continue
        count = owned(rows, cell)
        if count is None:
            return name, None, None
        if count > 0:
            return name, cell, count
    return None


# ---- the way in ----

def card_guard(frame, recognize):
    """tap_on_page's ``accept`` for CARD on 幻境挑战 (as monster.label_guard): no reward layer, rows read, no dialog
    button, its own row exactly 「素材激化幻境」; GuardRefusal on a realm danger word near it."""
    return _label_accept(CARD, PAGE, frame, recognize)


def go_guard(frame, recognize):
    """tap_on_page's ``accept`` for GO: as card_guard, and the row is the page's 「前往」 at its place
    (pages.jihua_go_row, risk 717) on this frame."""
    return _label_accept(GO, pages.JIHUA_GO_LABEL, frame, recognize, go=True)


def _label_accept(node, label, frame, recognize, go=False):
    result = recognize(node)
    if not actions._hit(result) or reward_layer.layer_evidence(recognize):
        return False
    target = actions._box(result)
    rows = screen_rows.frame_rows(recognize)
    if not rows or any(screen_rows.DIALOG_BUTTON.match(row[0]) for row in rows) or screen_rows.in_uid_corner(target):
        return False
    own = [row for row in rows if row[0] == label and any(screen_rows.same_block(box, target) for box in row[2])]
    if len(own) != 1:
        return False
    if go and not pages.jihua_go_row(actions.read_screen(recognize), label, own[0][1]):
        return False
    word = realm.danger_near(rows, target, own)
    if word:
        raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)
    return True


def open_page(rt):
    """HUD -> 奇想日历 (energy) -> 幻境挑战 -> 素材激化幻境 (its energy). ``("low", (energy, cap))`` below COST;
    ``("open", (energy, cap))`` on the page; None when the run stopped."""
    if not pages.tap_shortcut(rt, "calendar") or rt.stopped:
        return None
    if realm.wait(rt, "打开奇想日历", screen_rows.titled(realm.CALENDAR),
                  lambda s, f, r: s is not None and s.kind == "hud") is None:
        return None
    read = realm.settled(rt, "奇想日历上的活跃能量", lambda s, f, r: realm.node_energy(r, realm.CALENDAR_ENERGY)
                         if pages.is_exactly(s, realm.CALENDAR) else None)
    if read is None:
        return None
    if read[0][0] < COST:
        return "low", read[0]
    for page, node, then, guard in ((realm.CALENDAR, realm.CALENDAR_CARD, realm.HUB,
                                     realm.label_guard(realm.CALENDAR_CARD)), (realm.HUB, CARD, PAGE, card_guard)):
        if not pages.until_settled(rt, lambda page=page, node=node, guard=guard: pages.tap_on_page(
                rt, page, node, accept=guard, retry=False, exact=True), screen_rows.label_unsettled(page),
                realm.OPEN_WAIT) or rt.stopped:
            return None
        if realm.wait(rt, f"打开{then}", screen_rows.titled(then), screen_rows.titled(page)) is None:
            return None
    read = realm.settled(rt, "素材激化幻境上的活跃能量",
                         lambda s, f, r: realm.page_energy(r) if pages.is_exactly(s, PAGE) else None)
    if read is None:
        return None
    return ("low" if read[0][0] < COST else "open"), read[0]


def tap_go(rt) -> bool:
    return pages.until_settled(rt, lambda: pages.tap_on_page(rt, PAGE, GO, accept=go_guard, retry=False, exact=True),
                               screen_rows.label_unsettled(PAGE), realm.OPEN_WAIT)


def _watch(rt, what, seconds, step=.4):
    """Fresh valid frames as ``(screen, frame, rows)`` until ``seconds``; yields None once at the time out."""
    start = time.monotonic()
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return
        if rt._frame_still_valid(frame):
            yield screen, frame, screen_rows.frame_rows(recognize) or [], recognize
            if time.monotonic() - start >= seconds:
                yield None
                return
        if not rt.pause(step):
            return


def through_loading(rt, what, seen=False, seconds=ENTER_WAIT):
    """After 「前往」 (or a back push that brought a loading screen: ``seen``): a loading screen seen, then the HUD on two
    frames in a row. Before the loading screen: the page fading, frames with nothing recognised, ``unknown`` frames
    and the HUD (the open world before the load) are waited through for LOADING_SHOW_WAIT; after it, loading and
    ``unknown`` frames. Anything else, or the time out: Stop with its frame. The last frame when through; None when
    the run stopped."""
    start, hud, last = time.monotonic(), 0, None
    for item in _watch(rt, what, seconds):
        if item is None:
            raise Stop(f"{what}：{'加载之后' if seen else '加载画面'}一直没有出现（超时），停在这里，什么都不再点", [last])
        screen, frame, rows, recognize = item
        last = frame
        if loading(screen, rows):
            seen, hud = True, 0
            continue
        if seen and realm_view(screen, rows):
            hud += 1
            if hud >= 2:
                return frame
            continue
        hud = 0
        quiet = screen is None or screen.kind == "unknown" or pages.nothing_recognised(screen, recognize)
        if seen and quiet:
            continue
        if not seen and (quiet or pages.is_exactly(screen, PAGE) or pages.fading(screen, recognize)
                         or (screen is not None and screen.kind == "hud")):
            if time.monotonic() - start >= LOADING_SHOW_WAIT:
                raise Stop(f"{what}：加载画面一直没有出现，停在这里，什么都不再点", [frame])
            continue
        raise Stop(f"{what}：出现了认不出的画面，停在这里，什么都不再点", [frame])
    return None


# ---- in the realm ----

def push(rt, angle, seconds, ready) -> bool | None:
    """One joystick push (gesture.joystick_step as it is) decided on a fresh frame on which ``ready(screen, rows)``
    holds; a frame voided by a focus change or a decision that expired is decided again (nothing was sent). False
    when the frame is not ready (nothing sent); None when the run stopped; True when the push ran whole."""
    from android import gesture
    from android.device import decision_deadline
    from android.session import ForegroundChanged
    for _attempt in range(rt.TOUCH_KEY_ATTEMPTS):
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if not rt._frame_still_valid(frame):
            continue
        if not ready(screen, screen_rows.frame_rows(recognize) or []):
            return False
        try:
            done = gesture.joystick_step(rt, frame, angle, 1.0, seconds,
                                         not_after=decision_deadline(frame, actions.CONFIRM_DEADLINE_S))
        except (ForegroundChanged, gesture.DecisionExpired):
            continue
        return True if done else None
    raise Stop("幻境里连续几次没能在稳定的画面上推摇杆（焦点在变），停在这里")


def find_prompt(rt):
    """The prompt (prompt_box) read the same on two settled realm frames: its box. With the prompt bar empty on them, a
    forward push decided on a fresh realm frame with the bar still empty, at most FORWARD_MAX. Another text in the bar,
    or no prompt after the pushes: Stop (in the realm: an NPC, a dialogue or another station is never touched)."""
    pushes = 0
    while True:
        def read(screen, _frame, recognize):
            rows = screen_rows.frame_rows(recognize) or []
            if not realm_view(screen, rows):
                return None
            box, why = prompt_box(rows)
            return ("prompt", box) if box is not None else ("empty" if why == "提示栏里没有文字" else "other", why)
        found = realm.settled(rt, "幻境里的提示栏", read, key=lambda v: v[0],
                              timeout="幻境里一直读不稳画面（不是幻境的画面）")
        if found is None or rt.stopped:
            return None
        (kind, value), frame = found
        if kind == "prompt":
            return value
        if kind == "other":
            raise Stop(f"幻境里的提示不是只有一行「{PROMPT}」（{value}），什么都没点，停在幻境里", [frame])
        if pushes >= FORWARD_MAX:
            raise Stop(f"幻境里往前推了 {FORWARD_MAX} 次也没有看到「{PROMPT}」，停在幻境里", [frame])
        sent = push(rt, FORWARD_ANGLE, FORWARD_S, lambda s, rows: realm_view(s, rows) and prompt_empty(rows))
        if sent is None or rt.stopped:
            return None
        if sent:
            pushes += 1
            rt.log(f"{NAME}：幻境里提示栏是空的，往前推了 {FORWARD_S} 秒（第 {pushes} 次）。")


def _prompt_accept(screen, recognize):
    rows = screen_rows.frame_rows(recognize) or []
    return realm_view(screen, rows) and prompt_box(rows)[0] is not None


def _prompt_point(screen, recognize):
    rows = screen_rows.frame_rows(recognize) or []
    box = prompt_box(rows)[0] if realm_view(screen, rows) else None
    return None if box is None else centre(box)


def open_station(rt, box):
    """The prompt tapped (both tap frames the realm with exactly that prompt, the point each frame's), then the station
    seen (on_station) within OPEN_WAIT."""
    if not pages.tap_on_layer(rt, f"幻境里的「{PROMPT}」提示", _prompt_accept, centre(box), locate=_prompt_point) \
            or rt.stopped:
        return None
    return realm.wait(rt, "打开素材激化台", lambda s, f, r: on_station(screen_rows.frame_rows(r) or []),
                      lambda s, f, r: _prompt_accept(s, r) or s is None or s.kind == "unknown")


def _rows_of(recognize):
    return screen_rows.frame_rows(recognize) or []


def choose_product(rt):
    """PRODUCT chosen (product_chosen) with nothing staged (staged_cost 0) on two settled frames: True. PRODUCT not
    chosen yet: its label at PRODUCT_BOX tapped once. Anything else: NotDone."""
    def read(screen, _frame, recognize):
        rows = _rows_of(recognize)
        if not on_station(rows):
            return None
        if product_chosen(rows):
            return "chosen" if staged_cost(rows) == 0 else "staged"
        return "choose" if _once(_pairs(rows), PRODUCT, PRODUCT_BOX) is not None else "other"
    found = realm.settled(rt, "激化台上的产物", read)
    if found is None or rt.stopped:
        return None
    if found[0] == "staged":
        raise NotDone("激化台上已经放着别的材料（「消耗」不是 0），没有动", [found[1]])
    if found[0] == "other":
        raise NotDone(f"激化台上没有看到产物「{PRODUCT}」", [found[1]])
    if found[0] == "choose":
        if not pages.tap_on_layer(rt, f"激化台上的产物「{PRODUCT}」", lambda s, r: (
                on_station(_rows_of(r)) and _once(_pairs(_rows_of(r)), PRODUCT, PRODUCT_BOX) is not None
                and not product_chosen(_rows_of(r))), centre(PRODUCT_BOX)) or rt.stopped:
            return None
        if realm.wait(rt, f"选中「{PRODUCT}」", lambda s, f, r: product_chosen(_rows_of(r)) and staged_cost(_rows_of(r)) == 0,
                      lambda s, f, r: on_station(_rows_of(r))) is None:
            return None
    return True


def choose_material(rt):
    """The material (pick) read the same on two settled frames, its cell tapped once (both tap frames: PRODUCT chosen,
    nothing staged, the icon still at the cell), the 「选择材料」 box then read whole on two settled frames.
    ``(name, owned, Box, frame)``; NotDone when there is nothing to use or the count is not read."""
    def read(screen, frame, recognize):
        rows = _rows_of(recognize)
        if not (product_chosen(rows) and staged_cost(rows) == 0):
            return None
        return pick(frame, rows) or ("none", None, None)
    found = realm.settled(rt, "激化台上的材料", read,
                          same=lambda a, b: a[0] == b[0] and a[2] == b[2] and (
                              a[1] is None) == (b[1] is None) and (a[1] is None or actions._near(a[1][:2], b[1][:2])))
    if found is None or rt.stopped:
        return None
    (name, cell, count), frame = found
    if name == "none":
        raise NotDone(f"激化台第一屏没有可用的{'或'.join(MATERIALS)}（没有滚动材料格子）", [frame])
    if cell is None:
        raise NotDone(f"激化台上{name}的拥有数读不出", [frame])
    point = centre(cell)

    def verify(image):
        return actions._near(centre(icon_cell(image, name)[1] or [-99, -99, 0, 0]), point)
    if not pages.tap_on_layer(rt, f"激化台上{name}的格子", lambda s, r: product_chosen(_rows_of(r))
                              and staged_cost(_rows_of(r)) == 0, point, verify=verify) or rt.stopped:
        return None
    box = realm.settled(rt, "「选择材料」框", lambda s, f, r: read_box(_rows_of(r), f))
    if box is None or rt.stopped:
        return None
    return name, count, box[0], box[1], cell


def close_box(rt) -> bool:
    if not pages.tap_on_layer(rt, "「选择材料」框的关闭", lambda s, r: read_box(_rows_of(r), None) is not None,
                              centre(BOX_CLOSE)) or rt.stopped:
        return False
    return realm.wait(rt, "关掉「选择材料」框", lambda s, f, r: on_station(_rows_of(r)),
                      lambda s, f, r: s is None or s.kind == "unknown") is not None


def confirm_box(rt, name, binding) -> bool:
    """The box's 「确认」 (the material into the slot, nothing spent yet): both tap frames read the box fitting
    (box_numbers_fit by their rows, the energy icon by their pixels), the account told still held (risk 728)."""
    return pages.tap_on_layer(rt, f"「选择材料」框里放入{name}的「确认」",
                              lambda s, r: binding.valid(rt) and box_numbers_fit(read_box(_rows_of(r), None), name),
                              centre((740, 505, 74, 43)), verify=energy_icon)


def slot_read(rt):
    """After the box's 「确认」: the station without the box, its staged cost (staged_cost) and energy
    (realm.PAGE_ENERGY_AREA, None when not read) the same on two settled frames: ``((staged, energy), frame)``."""
    def read(screen, _frame, recognize):
        rows = _rows_of(recognize)
        return (staged_cost(rows), realm.area_energy(rows, realm.PAGE_ENERGY_AREA)) if product_chosen(rows) else None
    return realm.settled(rt, "放入材料之后的激化台", read)


# After the final confirmation (the first device run, 2026-12-11 18:07:37-18:08:32; these frames only, the code below
# proven by tests only that day): within 0.5 s the station showed the energy lower by 10 and the cell's count lower by
# 1 with 「消耗：0」; then an animation reading only 「跳过全部」 at ANIMATION_SKIP_BOX (not tapped: it ended by itself
# within ~25 s); then the 「恭喜获得」 layer (one item ×100, 「点击空白区域继续」), closed by the probe's reward tap at
# redeem.DISMISS_POINT as realm.close_layer closes it; then the station again.
ANIMATION_SKIP, ANIMATION_SKIP_BOX = "跳过全部", (1135, 27, 114, 35)
AFTER_WAIT = 45.0


def animation(screen, rows) -> bool:
    """The animation after the final confirmation: an ``unknown`` frame whose only text is 「跳过全部」 at its place (or
    nothing read yet)."""
    if screen is None or screen.kind != "unknown":
        return False
    pairs = _pairs(rows)
    return all(text == ANIMATION_SKIP and _at(box, ANIMATION_SKIP_BOX) for text, box in pairs)


def tap_final(rt, binding, name, cell, owned_before, day) -> bool:
    """「激化材料」 once: both tap frames final_ready for ``cell`` and ``owned_before``, the icon still at the cell, the
    account told at the start holding, still before the day's end by realm.SPEND_MARGIN."""
    from account_state import game_day
    point = centre(cell)

    def accept(_screen, recognize):
        return (final_ready(_rows_of(recognize), cell, owned_before) and binding.valid(rt)
                and game_day(realm.now() + realm.SPEND_MARGIN) == day)

    def verify(image):
        return actions._near(centre(icon_cell(image, name)[1] or [-99, -99, 0, 0]), point)
    return pages.tap_on_layer(rt, f"激化台的「{STAGE_BUTTON}」（最终确认）", accept, centre(FINAL_BOX), verify=verify)


def watch_final(rt):
    """After 「激化材料」: fresh frames within AFTER_WAIT while the station, the animation (nothing tapped) or the
    reward layer drawing in shows; the reward layer whole (mailbox.is_claim_layer): True. Anything else, or the time
    out: Stop with that frame (the record kept)."""
    from android import mailbox
    last = None
    for item in _watch(rt, "激化之后", AFTER_WAIT, step=.5):
        if item is None:
            raise Stop("点了「激化材料」之后一直没有出现「恭喜获得」奖励层（超时），停在这里，什么都不再点；今天的记录留着", [last])
        screen, frame, rows, recognize = item
        last = frame
        if mailbox.is_claim_layer(screen, recognize):
            return True
        if on_station(rows) or animation(screen, rows) or (
                screen is not None and screen.kind == "unknown" and reward_layer.layer_evidence(recognize)):
            continue
        raise Stop("点了「激化材料」之后出现了认不出的画面，停在这里，什么都不再点；今天的记录留着", [frame])
    return None


def after_final(rt, binding, name, cell, owned_before, energy_before):
    """The reward layer closed (realm.close_layer), then the station read the same on two frames: nothing staged, the
    energy exactly COST lower, the cell's count exactly COUNT lower; else Stop (the record kept). ``(energy, owned)``
    after; None when the run stopped."""
    if not realm.close_layer(rt, binding) or rt.stopped:
        return None

    def read(_screen, _frame, recognize):
        rows = _rows_of(recognize)
        if not on_station(rows) or staged_cost(rows) != 0:
            return None
        energy = realm.area_energy(rows, realm.PAGE_ENERGY_AREA)
        return None if energy is None else (energy[0], owned(rows, cell))
    found = realm.settled(rt, "激化之后的激化台", read)
    if found is None or rt.stopped:
        return None
    (energy, left), frame = found
    if energy != energy_before - COST or left != owned_before - COUNT:
        raise Stop(f"激化之后激化台上读到活跃能量 {energy}、{name} {left}，不是 {energy_before} 减 {COST}、{owned_before} 减 "
                   f"{COUNT}，没法确认激化了几份；今天的记录留着，停在激化台上，请在游戏里看一下", [frame])
    return energy, left


def commit(rt, record, binding, name, cell, owned_before, energy, frame):
    """The final confirmation and what follows it (the record written before the tap; taken back only when the tap is
    proven unsent), then the way out. True when the HUD is reached with the open world proven."""
    from account_state import game_day
    if energy is None or energy[0] < COST:
        raise Stop(f"放入{name}之后激化台上的活跃能量读不到或不够 {COST}，没有点「{STAGE_BUTTON}」，停在激化台上", [frame])
    if realm.near_reset(realm.now()):
        raise Stop(f"离游戏每天 4 点的刷新不到 {realm.SPEND_MARGIN.seconds // 60} 分钟，没有点「{STAGE_BUTTON}」，停在激化台上"
                   "（材料放在槽里）", [frame])
    day = game_day(realm.now())
    rt.log(f"{NAME}：激化台上「消耗：{COST}」、{name} 1/{owned_before}、活跃能量 {energy[0]}/{energy[1]}；点一次「{STAGE_BUTTON}」。")
    record.mark(KEY)  # before the tap: a record that cannot be written sends nothing
    start, sent = sent_inputs(), False
    try:
        sent = bool(tap_final(rt, binding, name, cell, owned_before, day))
    finally:
        now = sent_inputs()
        if not sent and realm.provably_unsent(start, now):
            claim_records.take_back_if_unsent(start, now, lambda: record.clear(KEY))
    if not sent or rt.stopped:
        return None
    if not watch_final(rt) or rt.stopped:
        return None
    done = after_final(rt, binding, name, cell, owned_before, energy[0])
    if done is None or rt.stopped:
        return None
    if not walk_out(rt, True):
        return None
    rt.log(f"{NAME}：激化了一份「{PRODUCT}」（{name} {owned_before} → {done[1]}，活跃能量 {energy[0]} → {done[0]}），"
           "关掉了「恭喜获得」奖励层，走出了幻境，回到了大世界。")
    return True


# ---- the way out ----

def leave_station(rt) -> bool:
    """The station's back arrow (both tap frames the station without a box), then the realm's view."""
    if not pages.tap_on_layer(rt, "激化台的返回箭头", lambda s, r: on_station(_rows_of(r)), centre(STATION_BACK)) \
            or rt.stopped:
        return False
    return realm.wait(rt, "离开激化台", lambda s, f, r: realm_view(s, _rows_of(r)),
                      lambda s, f, r: on_station(_rows_of(r)) or s is None or s.kind == "unknown") is not None


def leave_realm(rt) -> bool:
    """Back pushes of BACK_S, each decided on a fresh realm frame after two settled realm frames (never onto a
    loading screen), at most BACK_MAX; a loading screen seen after a push, then the HUD (through_loading), then the
    open world proven (prove_open_world). Stop when any of it is not so."""
    pushes, seen = 0, False
    while not seen:
        found = realm.settled(rt, "幻境里往后推之前的画面",
                              lambda s, f, r: "realm" if realm_view(s, _rows_of(r)) else
                              ("loading" if loading(s, _rows_of(r)) else None),
                              timeout="走出幻境时一直读不稳画面")
        if found is None or rt.stopped:
            return False
        if found[0] == "loading":
            if pushes == 0:
                raise Stop("还没往后推就看到了加载画面（不是走出幻境的路），停在这里，什么都不再点", [found[1]])
            break
        if pushes >= BACK_MAX:
            raise Stop(f"往后推了 {BACK_MAX} 次还在幻境的画面上，没有看到加载画面，停在幻境里", [found[1]])
        on_loading = []

        def ready(screen, rows):
            if pushes and loading(screen, rows):
                on_loading.append(True)
            return realm_view(screen, rows)
        sent = push(rt, BACK_ANGLE, BACK_S, ready)
        if sent is None or rt.stopped:
            return False
        if sent is False:
            seen = bool(on_loading)  # the previous push's loading screen began: never a push onto it
            continue
        pushes += 1
        rt.log(f"{NAME}：往后推了 {BACK_S} 秒（第 {pushes} 次），要穿过幻境的出口。")
        for item in _watch(rt, "往后推之后", PUSH_WATCH):
            if item is None:
                break
            if loading(item[0], item[2]):
                seen = True
                break
    if through_loading(rt, "走出幻境", seen=True, seconds=LEAVE_WAIT) is None or rt.stopped:
        return False
    return prove_open_world(rt)


def prove_open_world(rt) -> bool:
    """Upstream jihua_leave's proof: 奇想日历 opens, its 幻境挑战 page opens, then the back arrows to the HUD."""
    if not pages.tap_shortcut(rt, "calendar") or rt.stopped:
        return False
    if realm.wait(rt, "走出幻境后打开奇想日历", screen_rows.titled(realm.CALENDAR),
                  lambda s, f, r: s is not None and s.kind == "hud") is None:
        return False
    if not pages.until_settled(rt, lambda: pages.tap_on_page(
            rt, realm.CALENDAR, realm.CALENDAR_CARD, accept=realm.label_guard(realm.CALENDAR_CARD), retry=False,
            exact=True), screen_rows.label_unsettled(realm.CALENDAR), realm.OPEN_WAIT) or rt.stopped:
        return False
    if realm.wait(rt, "走出幻境后打开幻境挑战", screen_rows.titled(realm.HUB), screen_rows.titled(realm.CALENDAR)) is None:
        return False
    return back_home(rt)


def back_home(rt) -> bool:
    stopped_on = []
    if pages.to_hud(rt, 4, single=True, accept=lambda title, _f, _r: pages.title_is(title, TITLES),
                    rejected=lambda frame, reason: stopped_on.append((frame, reason))):
        return True
    if stopped_on and not rt.stopped:
        raise Stop(f"返回大世界时停下了：{stopped_on[0][1]}", [stopped_on[0][0]])
    return False


def walk_out(rt, from_station) -> bool:
    """The way out from the station (its back arrow first) or the realm's view."""
    if from_station and not leave_station(rt):
        return False
    return leave_realm(rt) and not rt.stopped


# ---- the step ----

def inside(rt, record, binding, before):
    """In the realm, through loading: the prompt, the station, the product, the material, the box. NotDone before the
    box's 「确认」 (the caller walks out); after it Stop (the slot is filled: never seen how leaving treats it)."""
    box = find_prompt(rt)
    if box is None or rt.stopped:
        return None
    if open_station(rt, box) is None or rt.stopped:
        return None
    if not choose_product(rt) or rt.stopped:
        return None
    chosen = choose_material(rt)
    if chosen is None or rt.stopped:
        return None
    name, count, read, frame, cell = chosen
    if not box_fits(read, name):
        if not close_box(rt) or rt.stopped:
            return None
        raise NotDone(f"「选择材料」框读到 {read.name}、数量 {read.count}、预计获得 {read.gain}、需消耗 {read.cost}"
                      f"{'（活跃能量图标）' if read.energy_icon else '（没看到活跃能量图标）'}，不是 {name}、数量 {COUNT}、"
                      f"{GAIN}、{COST} 活跃能量，已关掉框", [frame])
    if realm.near_reset(realm.now()):
        if not close_box(rt) or rt.stopped:
            return None
        raise NotDone(f"离游戏每天 4 点的刷新不到 {realm.SPEND_MARGIN.seconds // 60} 分钟，为免记录算到前一天，已关掉框")
    if not binding.valid(rt):
        raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，停在激化台上（「选择材料」框开着）", [frame])
    rt.log(f"{NAME}：产物「{PRODUCT}」，材料{name}（拥有 {count}），「选择材料」框：数量 {read.count}、预计获得 {read.gain}、"
           f"需消耗 {read.cost} 活跃能量；点框里的「确认」放进去。")
    if not confirm_box(rt, name, binding) or rt.stopped:
        return None
    slot = slot_read(rt)
    if slot is None or rt.stopped:
        return None
    (staged, energy), frame = slot
    rt.diagnostic("android_jihua_slot", f"放入{name}之后的激化台（「消耗：{staged}」）", image=frame)
    if staged != COST:
        raise Stop(f"放入{name}之后激化台上的「消耗」读到 {staged}，不是 {COST}，什么都没有再点，停在激化台上", [frame])
    if dev_stop() == "slot":
        record.mark(KEY)  # the final confirmation is sent by hand next (the first live run): no second portion today
        raise Stop(f"开发开关 {DEV_STOP_ENV}=slot：放入{name}之后按设计停在激化台上（「消耗：{staged}」），"
                   "今天的记录已写；「最终确认」由开发者照着这一帧手动点", [frame])
    return commit(rt, record, binding, name, cell, count, energy, frame)


def run(rt, binding) -> bool:
    """The step from the HUD (daily.optional_step). True when done or skipped by today's record; False when the run
    stopped; StepNotDone when nothing was spent and the HUD was reached (before 「前往」, or after the realm was
    walked out of and the open world proven); Stop otherwise (the run ends: realm.end_run)."""
    record = JihuaRecord(data_root(), binding)
    if record.done_today():
        rt.log(f"{NAME}：今天已经激化过一份「{PRODUCT}」（记录在数据目录里），为免重复，这次没有进幻境。")
        return True
    try:
        opened = open_page(rt)
        if opened is None or rt.stopped:
            return False
        if opened[0] == "low":
            raise NotDone(f"活跃能量 {opened[1][0]}/{opened[1][1]}，不够激化一份（{COST}）")
        if realm.near_reset(realm.now()):
            raise NotDone(f"离游戏每天 4 点的刷新不到 {realm.SPEND_MARGIN.seconds // 60} 分钟，没有进幻境")
        if not binding.valid(rt):
            raise Stop("开始时认出游戏账号之后焦点变过，没法确认还是同一个账号，没有进幻境")
    except STEP_ERRORS as error:
        raise claim_records.StepNotDone(error) from error
    before = opened[1]
    rt.log(f"{NAME}：素材激化幻境上活跃能量 {before[0]}/{before[1]}；点「前往」进幻境。")
    start = sent_inputs()
    try:
        sent = tap_go(rt)
    except TAP_ERRORS as error:
        if realm.provably_unsent(start, sent_inputs()):
            raise claim_records.StepNotDone(error) from error
        realm.end_run(rt)
        raise Stop(f"点「前往」时停下了，而且没法确认有没有点出去：{error}", list(getattr(error, "frames", []) or [])) from None
    if not sent or rt.stopped:
        return False
    home = False
    try:
        if through_loading(rt, "进素材激化幻境") is None or rt.stopped:
            return False
        rt.log(f"{NAME}：看到了加载画面，进了幻境。")
        station = False
        try:
            done = inside(rt, record, binding, before)
            if done is None or rt.stopped:
                return False
        except NotDone as error:
            station = on_station(_rows_of(pages.screen_now(rt)[2] or (lambda *_a, **_k: None)))
            rt.log(f"{NAME}：没有激化（{error}）；走出幻境。")
            if not walk_out(rt, station):
                return False
            home = True
            raise claim_records.StepNotDone(error) from error
        home = True
        return True
    finally:
        if not home:
            realm.end_run(rt)


def run_step(rt, binding) -> bool:
    """daily's wrapper: the step with RecordError (nothing sent) as a Stop."""
    try:
        return bool(run(rt, binding)) and not rt.stopped
    except RecordError as error:
        raise Stop(str(error)) from None

"""朝夕心愿's 素材激化 step: the frame readers (page track lead 79, 2026-12-11; the maintainer 12-11: 「按照windows版逻辑做，
允许各跑1次任务」). The flow (not built yet) is in docs/android-handover-pages.md; the survey in .build/l79/survey.md.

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

import re
from dataclasses import dataclass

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
    """``(text, box)`` of realm.frame_rows' rows (which also carry every box a row was read at)."""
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
               _digits_at(rows, BOX_COST_AT), energy_icon(image))


def box_fits(box, name) -> bool:
    """The box the material goes in on: ``name`` read, quantity COUNT, GAIN, COST on the energy icon."""
    return (box is not None and box.name == name and box.count == COUNT and box.gain == GAIN and box.cost == COST
            and box.energy_icon)

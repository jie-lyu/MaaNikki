"""Big-map teleport on the Android client (phase E): from the open-world HUD to a teleport point of 星海.

HUD -> the minimap tapped (the big map opens on the page titled 地图) -> the region card read; another region: its title
tapped, 星海 chosen in 地图切换 (an expanded province collapsed first when 星海 is scrolled out of the list) -> "+"
tapped until the zoom bar shows the maximum -> the map frame located on the world map (navigation maps/starsea.png at
MAX_ZOOM_SCALE world px per screen px) -> drags that start and end on blank terrain until the point lies in
TARGET_ZONE -> the point's pillar icon tapped -> the point panel: its title exactly the point's name, its buttons
exactly 详情 and 传送 -> 传送 tapped once (found by OCR) -> loading -> the open-world HUD, clean, and the point's world
coordinates returned (the walker's position hint).

Rules (docs/android-support-plan.md, 阶段 E and decision 2): every touch is decided on a fresh focus-confirmed frame that
shows the whole expected state and confirmed on the next fresh frame (Teleport.send; on the HUD, hud_pair with the
walker's clean-HUD checks), sent from that confirming frame only while it is the latest capture (the gesture
freshness rule, ``_movement``) and younger than MAP_INPUT_AGE_S, never within pages.FORBIDDEN_MARGIN of a
forbidden label (MaaNikki_Android_Forbidden) or of a map word (MAP_WORDS: 前往 as in 立即前往, 追踪, 导航, 解锁, ...;
full OCR boxes on both frames). 立即前往 is never tapped: a panel with another title, or any text in its button band
but exactly 详情 and 传送, stops the task at once with that frame, nothing tapped. The 传送 tap is never repeated; no
BACK key is sent; any screen that is not the expected one stops the task with that frame saved (Stop).

What the device frames show (1280x720, .build/android/map-survey, 2026-11-26, only opened, looked at and closed):
- the map page: back arrow ~(57,43), title 「地图」; the region card ~x 985-1240, y 78-215 with the region's name
  (星海 [1070,84,50,27]; elsewhere the region, e.g. 纪念山地) and, on 星海 before the bell, 「今日尚未进行召唤摇铃」 /
  「快前往流转之枢吧」; zoom bar y ~669 with "−" ~(47,668) and "+" ~(365,668): 星海 has three levels, the orange segment
  x 163-248 by default and x 251-332 at the maximum (one tap); the bottom-left round buttons, 标记点筛选 at the bottom
  right and the stamina 「350/350 +」 at the top right are never tapped;
- 地图切换 (a tap on the card's title): a right-hand list of province headers and region rows that opens scrolled to the
  current region; 星海 is a single-region province listed first, so from 心愿原野 it is above the visible rows; a tap on
  the expanded province's 「^」 collapsed it and showed 星海 [888,100,57,32]; a tap on 星海 switched the map and closed
  the list by itself;
- drags are 1:1 (no inertia at 500 ms); the max zoom is ~0.4655 world px per screen px (measured 1.452x the default
  ~0.676; ~0.375 on game 3.0, MAX_ZOOM_SCALE); every teleport pillar is the same constant-size icon (template map_pillar.png scores 0.91-1.00 on every
  pillar seen, <= 0.54 elsewhere);
- the point panel of 星梦群屿·主岛: title [177,481,177,28], buttons 「详情」 [766,639,74,39] and 「传送」 [1000,637,70,40]
  (button frames ~20 px apart), a round ✕ ~(1092,491) that closed it; no 立即前往, 追踪 or candidate list.
Not seen yet: the 无界枢纽 panel, the teleport loading screen, the arrival, a list with more provinces above 星海.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import math
import re
import time
import unicodedata

import cv2
import numpy as np

from android import actions, pages
from android.far_bar import CICIA_REGIONS

# How old the frame confirming a tap may be (from its screencap's dispatch to submission; the minimap tap alone from its
# capture call, move.RuntimeIo.confirm_capture, risk 374) for the minimap tap and the map page's inputs
# (Teleport.open_map and every Teleport.send: the region card, 地图切换 and its collapse, zoom, the drag, the point's icon,
# 传送, the back arrow; the 星忆晶树 marker and its panel's ✕): the bound the reviews settled for a
# tap's confirming frame, actions.CONFIRM_DEADLINE_S itself, not a number of its own (orchestrator 2026-12-05 22:58,
# risk 285: these are taps on the open-world HUD and on pages, the class of the duck and shortcut taps). 1.2 s until
# 22:15 (November's ~0.25 s night-time capture), then 1.6 s; on game 3.0 the minimap tap's confirming frame measured
# 1.70-1.73 s to the send path's last check at host load 8-9 (capture ~0.74 s, its full-frame recognition and
# danger-word pass to ~1.17 s, the send path's reads ~0.53 s). The walker's gesture age stays move.MAX_DECISION_AGE_S.
MAP_INPUT_AGE_S = actions.CONFIRM_DEADLINE_S

MAP_TITLE = "地图"
STARSEA = "星海"
STARSEA_MAP = "starsea"  # the navigation map id of 星海 (move.NAME_ONLY_MAPS)
REGION_NAME = "MaaNikki_Android_MapRegionName"
CARD_TEXT = "MaaNikki_Android_MapCardText"
REGION_MENU = "MaaNikki_Android_MapRegionMenu"
MENU_STARSEA = "MaaNikki_Android_MapMenuStarsea"
MENU_COLLAPSE = "MaaNikki_Android_MapMenuCollapse"
ZOOM_IN = "MaaNikki_Android_MapZoomIn"
ZOOM_OUT = "MaaNikki_Android_MapZoomOut"  # the zoom bar's "−" (~(35, 667); template from 12-09 frames, lead 46)
PILLAR = "MaaNikki_Android_MapPillar"
PANEL_TITLE = "MaaNikki_Android_MapPanelTitle"
PANEL_BUTTONS = "MaaNikki_Android_MapPanelButtons"
TELEPORT = "MaaNikki_Android_MapTeleport"
PANEL_CLOSE = "MaaNikki_Android_MapPanelClose"
MAP_WORDS = "MaaNikki_Android_MapWords"
SCREEN_TEXT_NODE = "MaaNikki_Android_ScreenText"  # move.SCREEN_TEXT (full-frame OCR)
HUD_BELL = "MaaNikki_Android_HudBell"
CARD_DROPDOWN = "MaaNikki_Android_MapCardDropdown"
NODES = (REGION_NAME, CARD_DROPDOWN, CARD_TEXT, REGION_MENU, MENU_STARSEA, MENU_COLLAPSE, ZOOM_IN, ZOOM_OUT, PILLAR,
         PANEL_TITLE, PANEL_BUTTONS, TELEPORT, PANEL_CLOSE, MAP_WORDS, HUD_BELL)

# ---- the world map ----
# World px per screen px at the maximum zoom: 0.4655 (map survey 2026-11-26, 1.452 x the default ~0.676), confirmed on
# game 3.0 (12-05, with the masked match below: the views with land in them score best at 0.46, and the first drag
# moved the map 264/41 world px for a 560/-87 px drag, 1:1). An unmasked match had made 0.375 look better that evening
# (a view by the map's edge penalised more at the larger scale) and a 1.45x drag gain with it; both are withdrawn.
MAX_ZOOM_SCALE = 0.4655
LOCATE_ROI = (250, 110, 700, 350)  # terrain only: clear of the back arrow, the card, the bottom buttons and a panel
# The match ignores the world map's no-data area (masked: only pixels where the world map has terrain count, at least
# LOCATE_COVER of the patch). Its best score: the 2.x survey's max-zoom frames 0.97-0.99; game 3.0 (12-05): 0.87-0.92
# out at sea, 0.78 for the view by the map's western edge that opens centred on the character at 无界枢纽, 0.81 for the
# view after switching to 星海 from 西西亚城; the 2.x crop at the default zoom's scale 0.757 (refused: under the floor).
LOCATE_MIN = 0.76
# Over the best match at another place, beyond LOCATE_SUPPRESS world px (3.0's peaks are broad, ~80 px): the 2.x survey
# 0.40 (0.69-0.75 over 40 px), the 3.0 views with the masked match 0.145-0.18.
LOCATE_MARGIN = 0.12
LOCATE_COVER = 0.6
LOCATE_SUPPRESS = 160  # world px around the best match left out when looking for the runner-up
# A view the whole-map match cannot tell apart from a look-alike elsewhere (the margin under LOCATE_MARGIN) is taken
# when its best match lies where the run's own last located view predicts it (the pose before a drag moved by the
# drag, or the same pose with no input since), within DRAG_TOLERANCE screen px, with at least this score. On the
# device (2026-12-05 22:18, 星海 at the maximum zoom after the first drag toward 无界枢纽, a view mostly of open sea):
# best 0.79-0.83, the runner-up 0.78-0.81 some 900 world px away; the sea half fit the map to a residual of ~1.
LOCATE_PRIOR_MIN = 0.75
# A view by the world map's edge (risk 495): the map opens centred on the character, and north of 无界枢纽 most of the
# view is land the world map has no data for (on the device, 2026-12-10 01:37 and 01:38, the character at (830.9,
# 936.0) by the minimap: 48 % of LOCATE_ROI on terrain at the true pose, so LOCATE_COVER left that pose out and the
# best match fell 60 px away at 0.427, runner-up 0.406). When the whole-map match is not trusted, it is taken again
# counting poses with at least EDGE_COVER of the patch on terrain; its best is an edge pose (Pose.edge) when it scores
# at least EDGE_MIN and leads the runner-up by EDGE_MARGIN (on those frames: 0.624 at (831.5, 937.4), 1.5 px from the
# minimap's position, runner-up 0.406). The smaller patch asks a larger lead than LOCATE_MARGIN. An edge pose is
# followed into later frames (the drag's frames, the view after it) with the same cover and EDGE_PRIOR_MIN in place
# of LOCATE_PRIOR_MIN. A wrong one cannot teleport anywhere: the drag needs blank terrain at both ends on its
# residual, and the point's panel must read the point's name before 传送.
EDGE_COVER = 0.45
EDGE_MIN = 0.58
EDGE_MARGIN = 0.18
EDGE_PRIOR_MIN = 0.55
# ---- blank terrain: the frame against the world map rendered at the located pose ----
FIT_ZONE = (260, 130, 940, 470)  # where the brightness fit is taken (x0, y0, x1, y1): no fixed control, no panel
RESIDUAL_BLUR = 9
BLANK_RADIUS = 24  # px around a drag end that must be blank
BLANK_MAX = 12.0  # survey 05b: bare sea 2-8, land 6; a pillar ~60, a label ~54, the card ~65, a round button ~100
# ---- drags and the target zone ----
DRAG_ZONE = (260, 140, 940, 470)  # both ends of every drag (x0, y0, x1, y1)
TARGET_ZONE = (340, 180, 860, 430)  # where the point must lie before its pillar is tapped
TARGET_POINT = (600, 300)
DRAG_MAX = (560, 300)
DRAG_MIN = 60
DRAG_STEP = 20  # the grid of candidate drag starts
DRAG_MS = 500
# The contact held still at the drag's end before it lifts (JSwipe end_hold): game 3.0's map slides on after a moving
# lift (12-05 23:52: a 560 px drag moved it 1.22x, the same drag at 23:00 0.99x, a 280 px one 0.94x); held still, the
# lift carries no velocity.
DRAG_HOLD_MS = 300
DRAG_TOLERANCE = 40  # px between the expected and the observed map shift after a drag
# How far the map moves per px of a DRAG_MS drag: 1 on 2.x (map survey) and on 3.0 (12-05 23:00, the first drag at
# MAX_ZOOM_SCALE located with the masked match: 264/41 world px for 560/-87 px). Kept as a constant for the tests'
# fake map; 1.45 for a few runs that evening came from the withdrawn 0.375 scale.
DRAG_GAIN = 1.0
# The slide's time to come to rest is not measured; the frame taken right after a drag on 12-05 23:18 matched its
# predicted view at 0.73, at the window's edge (frames of the settled view: 0.87-0.92). So a drag is followed by this
# pause before the frame that is located.
DRAG_SETTLE_S = 1.0
MAX_DRAGS = 8
# A view of open sea is not recognised (risk 527; 12-10 10:00 and 10:01, from 星梦群屿·主岛 towards 无界枢纽: the first
# drag shortened by the blank-end rule to 188 world px, the second left the view centred at (1103, 1077), all sea, best
# match 0.457; at 09:26 the same start with full drags left views at x 1288, 1037 and 859, recognised at 0.90-0.98).
# So before a drag the view it should leave is rendered from the world map and its texture measured: the share of
# LOCATE_ROI whose local spread (VIEW_TEXTURE_WINDOW px, standard deviation) exceeds VIEW_TEXTURE_SPREAD. Rendered:
# 0.000 for x 1100-1200 on that line, 0.041 at x 1040, 0.10 at 1280; the real frames: 0.010 for the failed view, 0.069
# and 0.124 for the recognised ones. A drag whose view would fall under VIEW_TEXTURE_MIN is not sent; plan_drag tries
# the shorter ones (DRAG_SHRINKS) and the planned drag is the longest whose view keeps enough texture.
VIEW_TEXTURE_WINDOW = 15
VIEW_TEXTURE_SPREAD = 6.0
VIEW_TEXTURE_MIN = 0.03
DRAG_SHRINKS = (1.0, .9, .75, .6, .5, .35)
POSE_TOLERANCE = 8  # px between the deciding frame's and the confirming frame's located views
# ---- the pillar ----
PILLAR_ABOVE_U = 4.7  # world px from a checkpoint up to its icon's centre (survey: 4.6 at max zoom, 4.7 by default)
PILLAR_TOLERANCE = 18  # px (the 无界枢纽 checkpoint sits ~5 px off its icon at the default zoom)
PILLAR_WINDOW = (40, 55, 80, 90)  # search window: left/up from the expected icon centre, width, height
# ---- the zoom bar ----
ZOOM_BAND = (60, 664, 290, 11)  # x, y, w, h
ZOOM_MAX_RIGHT = 320  # the orange segment ends here or further right at the maximum (survey: x 332; default 248)
# ---- the panel ----
PANEL_ZONE = (100, 466, 1100, 240)
PANEL_BUTTON_NAMES = ("传送", "详情")
TELEPORT_AGREE_PX = 8  # the two 传送 readings' centres agree within this on each axis (actions.CONFIRM_TOLERANCE)
DOTS = "·•・‧∙⋅."
# ---- the card ----
NOT_RUNG_MESSAGE = ("今日尚未进行召唤摇铃", "快前往流转之枢吧")  # survey 03-06: the card's two rows, top to bottom
# region cards seen on the device whose region checkpoints.json does not list: 纪念山地 (11-26), and 3.0's 西西亚
# regions (upstream's list, android.far_bar.CICIA_REGIONS; 西西亚城 seen 12-05 22:09)
SURVEY_REGIONS = ("纪念山地", *CICIA_REGIONS)
COUNTER = re.compile(r"^([0-9]{1,3})[/／]([0-9]{1,3})$")
TOTALS = (3, 30, 100)  # 星之魄, 星光结晶, 星光微尘 (the PC card's counters)
CRYSTAL_TOTAL = 30
# ---- waits (seconds) ----
OPEN_WAIT = 8
MENU_WAIT = 5
SWITCH_WAIT = 10  # 6 s on game 2.x (2026-11-26); 10 s since risk 549 (3.0 not measured; a passive wait, nothing sent)
ZOOM_WAIT = 3
PANEL_WAIT = 4
CARD_WAIT = 4  # for two agreeing positive readings; the unknown frames' time not counted (risk 540)
CARD_UNKNOWN_READS = 3  # risk 540: a card frame read "unknown" is read again on a fresh capture; the third ends it
CARD_REREAD_S = 0.8
CARD_UNREAD = "读不出地图卡片上今天是否已经召唤摇铃（不是认得的未摇铃提示，也不是认得的已摇铃状态）"
ARRIVE_WAIT = 60
# A teleport from a map of another region (the crystals task's travel to 星海, risk 549): the scene is loaded anew, so
# the loading frames may last longer than within 星海. No 3.0 measurement yet: twice ARRIVE_WAIT, the same frame rules
# (no input while waiting; running out stops with the frame, 传送 is never sent again).
ARRIVE_CROSS_WAIT = 120
MAP_LINGER = 10  # the map may stay up this long after 传送 before something else must show
CLEAN_HUD_WAIT = 15
UNKNOWN_WAIT = 20  # a frame with nothing recognised but text (not a known loading frame) may last this long
MAX_COLLAPSES = 3
STEP = .4


MAP_CLOSED = "（停下之前已点地图左上角的返回箭头关掉了地图）"


class Stop(Exception):
    """Something unexpected: report it and send nothing more. ``frames`` are saved; the message is fixed text (it
    reaches the user), never what OCR read."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = [frame for frame in frames if frame is not None]


def squash(text) -> str:
    return re.sub(r"\s", "", str(text or ""))


def point_name(text) -> str:
    """A point name as compared: whitespace aside, every middle dot as 「·」."""
    return "".join("·" if ch in DOTS else ch for ch in squash(text))


def _cjk(text) -> int:
    return sum("一" <= ch <= "鿿" for ch in text)


def _rows(result):
    if result is None or not getattr(result, "hit", False):
        return []
    return [(str(getattr(row, "text", "") or ""), [int(v) for v in getattr(row, "box", None) or []])
            for row in pages._rows(result) if row is not None]


def _centre(box):
    return box[0] + box[2] / 2, box[1] + box[3] / 2


# ---- the world map ----

@dataclass(frozen=True)
class Pose:
    """Where a map frame shows the world: the world point under the screen centre (640, 360), the match score, the
    best score elsewhere and the scale (world px per screen px)."""
    x: float
    y: float
    score: float
    second: float
    scale: float = MAX_ZOOM_SCALE
    edge: bool = False  # located with EDGE_COVER (a view by the world map's edge, EDGE_COVER's note)

    @property
    def trusted(self) -> bool:
        if self.edge:
            return self.score >= EDGE_MIN and self.score - self.second >= EDGE_MARGIN
        return self.score >= LOCATE_MIN and self.score - self.second >= LOCATE_MARGIN

    @property
    def cover(self) -> float:
        return EDGE_COVER if self.edge else LOCATE_COVER

    @property
    def prior_min(self) -> float:
        return EDGE_PRIOR_MIN if self.edge else LOCATE_PRIOR_MIN

    def to_screen(self, x, y):
        return 640 + (x - self.x) / self.scale, 360 + (y - self.y) / self.scale

    def log(self) -> dict:
        return {"x": round(self.x, 1), "y": round(self.y, 1), "score": round(self.score, 3),
                "second": round(self.second, 3), **({"edge": True} if self.edge else {})}


def _resource():
    from android.paths import RESOURCE_ROOT
    return RESOURCE_ROOT / "resource"


class WorldMap:
    """The world map of one navigation map (luma, as the map page draws it: on the survey frames a fitted gain of
    1.01 and offset of -1 to 0). Loading it reads the image once; keep one per run."""

    def __init__(self, map_id: str = "starsea", resource=None, *, image=None):
        if image is None:
            if resource is None:
                raise TypeError("WorldMap needs the resource directory (resource=) or the image (image=)")
            from navigation.models import NavigationError, maps
            spec = maps(resource).get(map_id)
            if spec is None:
                raise NavigationError("没有这张地图的资源，不能在安卓模拟器上传送。")
            image = cv2.imread(str(spec.image), cv2.IMREAD_UNCHANGED)
            if image is None:
                raise NavigationError("地图图片无法读取，不能在安卓模拟器上传送。")
        if image.ndim == 3:
            image = cv2.cvtColor(image[..., :3], cv2.COLOR_BGR2GRAY)
        self.image = np.ascontiguousarray(image, dtype=np.uint8)

    def _prepared(self):
        """The arrays the masked match correlates, over the world map's terrain box (cropped: most of the map image
        is no data), computed once: (left, top, world, valid, world squared)."""
        if getattr(self, "_arrays", None) is None:
            ys, xs = np.nonzero(self.image)
            if len(xs) == 0:
                left = top = 0
                crop = self.image
            else:
                # wider than any patch and its search window at the zooms used: LOCATE_ROI reaches 390 px left of
                # the screen centre, plus DRAG_TOLERANCE, at the lowest level's scale 1.056 (crystal_markers
                # SCAN_SCALE): 454 world px (340 before: at that scale locate_near by the map's western edge scored -1,
                # device 12-10 03:00)
                pad = 480
                left, top = max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad)
                crop = self.image[top:int(ys.max()) + pad + 1, left:int(xs.max()) + pad + 1]
            world = crop.astype(np.float32)
            self._arrays = (left, top, world, (crop > 0).astype(np.float32), world * world)
        return self._arrays

    @staticmethod
    def _patch(frame, scale, roi=LOCATE_ROI):
        x0, y0, w, h = roi
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        return cv2.resize(gray[y0:y0 + h, x0:x0 + w], None, fx=scale, fy=scale,
                          interpolation=cv2.INTER_AREA).astype(np.float32)

    @staticmethod
    def _masked_rates(world, valid, world2, patch, cover=LOCATE_COVER):
        """TM_CCOEFF_NORMED of ``patch`` over ``world`` counting only the pixels where ``valid`` (the world map has
        terrain there); -1 where fewer than ``cover`` of the patch lie on terrain or nothing varies."""
        ones = np.ones_like(patch)
        n = cv2.matchTemplate(valid, ones, cv2.TM_CCORR)
        sp = cv2.matchTemplate(valid, patch, cv2.TM_CCORR)
        sp2 = cv2.matchTemplate(valid, patch * patch, cv2.TM_CCORR)
        sw = cv2.matchTemplate(world, ones, cv2.TM_CCORR)
        sw2 = cv2.matchTemplate(world2, ones, cv2.TM_CCORR)
        spw = cv2.matchTemplate(world, patch, cv2.TM_CCORR)
        safe = np.maximum(n, 1.0)
        var_p, var_w = sp2 - sp * sp / safe, sw2 - sw * sw / safe
        rates = (spw - sp * sw / safe) / np.sqrt(np.maximum(var_p, 1e-6) * np.maximum(var_w, 1e-6))
        rates[(n < cover * patch.size) | (var_p <= 1.0) | (var_w <= 1.0)] = -1.0
        return np.nan_to_num(rates, nan=-1, posinf=-1, neginf=-1)

    def locate(self, frame, scale: float = MAX_ZOOM_SCALE, roi=LOCATE_ROI) -> Pose:
        """The pose of a map frame: LOCATE_ROI scaled to world px and matched on the world map's terrain only
        (masked TM_CCOEFF_NORMED, _masked_rates), with the best score more than LOCATE_SUPPRESS world px away as
        ``second``. When that is not trusted, the match taken again with EDGE_COVER: its best when the first left that
        place out (under LOCATE_COVER on terrain) and it is trusted as an edge pose (EDGE_COVER's note), else the
        first."""
        x0, y0, _w, _h = roi
        left, top, world, valid, world2 = self._prepared()
        patch = self._patch(frame, scale, roi)
        if patch.shape[0] > world.shape[0] or patch.shape[1] > world.shape[1]:
            return Pose(0.0, 0.0, -1.0, -1.0, scale)
        first = None
        for edge in (False, True):
            rates = self._masked_rates(world, valid, world2, patch, EDGE_COVER if edge else LOCATE_COVER)
            _, score, _, (lx, ly) = cv2.minMaxLoc(rates)
            rest = rates.copy()
            cv2.circle(rest, (lx, ly), LOCATE_SUPPRESS, -1.0, -1)
            found = Pose(left + lx + (640 - x0) * scale, top + ly + (360 - y0) * scale, float(score),
                         float(rest.max()), scale, edge)
            if not edge:
                if found.trusted:
                    return found
                first, first_rates = found, rates
            elif first_rates[ly, lx] == -1.0 and found.trusted:
                return found
        return first

    def locate_near(self, frame, near: Pose, radius: float) -> Pose:
        """The best match of ``frame``'s LOCATE_ROI (at ``near``'s scale, masked as locate) within ``radius`` world
        px of ``near`` (the run's own predicted view), its score; ``second`` -1 (no runner-up is looked for). A window
        reaching past the terrain box scores -1. An edge ``near`` is matched with its cover and gives an edge pose."""
        x0, y0, _w, _h = LOCATE_ROI
        scale = near.scale
        left0, top0, world, valid, world2 = self._prepared()
        patch = self._patch(frame, scale)
        tx = near.x - (640 - x0) * scale - left0  # the patch's top-left in the terrain box
        ty = near.y - (360 - y0) * scale - top0
        r = int(math.ceil(radius))
        left, top = int(round(tx)) - r, int(round(ty)) - r
        right, bottom = left + 2 * r + patch.shape[1], top + 2 * r + patch.shape[0]
        if left < 0 or top < 0 or right > world.shape[1] or bottom > world.shape[0]:
            return Pose(near.x, near.y, -1.0, -1.0, scale, near.edge)
        rates = self._masked_rates(world[top:bottom, left:right], valid[top:bottom, left:right],
                                   world2[top:bottom, left:right], patch, near.cover)
        _, score, _, (lx, ly) = cv2.minMaxLoc(rates)
        return Pose(left0 + left + lx + (640 - x0) * scale, top0 + top + ly + (360 - y0) * scale, float(score), -1.0,
                    scale, near.edge)

    def rendered(self, pose: Pose):
        """The world map drawn into screen space at ``pose`` (float32, 0 where the world map has no data)."""
        s = pose.scale
        transform = np.float32([[s, 0, pose.x - 640 * s], [0, s, pose.y - 360 * s]])
        return cv2.warpAffine(self.image.astype(np.float32), transform, (1280, 720),
                              flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR, borderValue=0)

    def view_texture(self, pose: Pose) -> float:
        """The share of LOCATE_ROI with texture on the world map rendered at ``pose`` (VIEW_TEXTURE_MIN)."""
        return texture_share(self.rendered(pose))

    def residual(self, frame, pose: Pose):
        """Per pixel, how far the frame is from bare terrain: |luma - (gain x world + offset)|, the fit taken over
        FIT_ZONE (twice, the second time without the pixels the first fit missed by more than 20), blurred; 255
        where the world map has no data. Icons, labels, panels and fixed controls stand out (BLANK_MAX)."""
        gray = (cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame).astype(np.float32)
        world = self.rendered(pose)
        x0, y0, x1, y1 = FIT_ZONE
        g, w = gray[y0:y1, x0:x1].ravel(), world[y0:y1, x0:x1].ravel()
        keep = w > 0
        gain, offset = 1.0, 0.0
        for _ in range(2):
            if keep.sum() < 100:
                break
            a = np.stack([w[keep], np.ones(int(keep.sum()), np.float32)], 1)
            gain, offset = np.linalg.lstsq(a, g[keep], rcond=None)[0]
            keep = (w > 0) & (np.abs(g - (gain * w + offset)) <= 20)
        residual = cv2.blur(np.abs(gray - (gain * world + offset)), (RESIDUAL_BLUR, RESIDUAL_BLUR))
        residual[cv2.erode((world > 0).astype(np.uint8), np.ones((7, 7), np.uint8)) == 0] = 255
        return residual


def texture_share(gray) -> float:
    """The share of LOCATE_ROI on ``gray`` (a frame or a rendered view) whose local standard deviation over
    VIEW_TEXTURE_WINDOW px exceeds VIEW_TEXTURE_SPREAD (VIEW_TEXTURE_MIN's note)."""
    g = (cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY) if gray.ndim == 3 else gray).astype(np.float32)
    k = (VIEW_TEXTURE_WINDOW, VIEW_TEXTURE_WINDOW)
    mean = cv2.blur(g, k)
    spread = np.sqrt(np.maximum(cv2.blur(g * g, k) - mean * mean, 0.0))
    x0, y0, w, h = LOCATE_ROI
    return float((spread[y0:y0 + h, x0:x0 + w] > VIEW_TEXTURE_SPREAD).mean())


def agrees(pose: Pose, expected: Pose) -> bool:
    """``pose`` (a whole-map best match) lies where ``expected`` predicts, within DRAG_TOLERANCE screen px, with a
    score of at least LOCATE_PRIOR_MIN (LOCATE_PRIOR_MIN's note; EDGE_PRIOR_MIN when either is an edge pose)."""
    return pose.score >= (EDGE_PRIOR_MIN if pose.edge or expected.edge else LOCATE_PRIOR_MIN) \
        and math.hypot(pose.x - expected.x, pose.y - expected.y) / expected.scale <= DRAG_TOLERANCE


def blank_at(residual, point) -> bool:
    """Bare terrain within BLANK_RADIUS of ``point`` (and the point in DRAG_ZONE): no icon, label or control."""
    x, y = int(round(point[0])), int(round(point[1]))
    x0, y0, x1, y1 = DRAG_ZONE
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    r = BLANK_RADIUS
    return float(residual[y - r:y + r + 1, x - r:x + r + 1].max()) <= BLANK_MAX


def in_zone(point, zone) -> bool:
    return zone[0] <= point[0] <= zone[2] and zone[1] <= point[1] <= zone[3]


def plan_drag(residual, current, desired=TARGET_POINT, viewable=None):
    """``(begin, end)`` of a drag that moves the map point at ``current`` (screen) toward ``desired``: at most
    DRAG_MAX per axis, both ends in DRAG_ZONE and on blank terrain (blank_at), the begin nearest to the zone's middle;
    shortened step by step (DRAG_SHRINKS) when no such pair exists or when ``viewable((dx, dy))`` says the view the
    drag leaves would not be recognised (VIEW_TEXTURE_MIN); None when none of at least DRAG_MIN does."""
    dx, dy = desired[0] - current[0], desired[1] - current[1]
    factor = min(1.0, DRAG_MAX[0] / max(abs(dx), 1e-6), DRAG_MAX[1] / max(abs(dy), 1e-6))
    dx, dy = dx * factor, dy * factor
    x0, y0, x1, y1 = DRAG_ZONE
    middle = ((x0 + x1) / 2, (y0 + y1) / 2)
    for shrink in DRAG_SHRINKS:
        vx, vy = round(dx * shrink), round(dy * shrink)
        if math.hypot(vx, vy) < DRAG_MIN:
            break
        if viewable is not None and not viewable((vx, vy)):
            continue
        best = None
        for bx in range(x0, x1 + 1, DRAG_STEP):
            for by in range(y0, y1 + 1, DRAG_STEP):
                end = (bx + vx, by + vy)
                if not in_zone(end, DRAG_ZONE) or not blank_at(residual, (bx, by)) or not blank_at(residual, end):
                    continue
                cost = math.hypot(bx + vx / 2 - middle[0], by + vy / 2 - middle[1])
                if best is None or cost < best[0]:
                    best = (cost, (bx, by), end)
        if best is not None:
            return best[1], best[2]
    return None


def pillar_expected(pose: Pose, x, y):
    """Where the pillar icon of the checkpoint at world (x, y) should be on a frame at ``pose``."""
    sx, sy = pose.to_screen(x, y)
    return sx, sy - PILLAR_ABOVE_U / pose.scale


def pillar_window(expected):
    left, up, w, h = PILLAR_WINDOW
    x, y = int(round(expected[0])) - left, int(round(expected[1])) - up
    x, y = max(0, min(1280 - w, x)), max(0, min(720 - h, y))
    return [x, y, w, h]


# ---- reading the screens ----

def zoom_state(frame):
    """"max" when the zoom bar's orange segment ends at its right end, "below" when it ends further left, None when
    no orange segment is seen (the bar covered, e.g. by a panel)."""
    right = zoom_right(frame)
    if right is None:
        return None
    return "max" if right >= ZOOM_MAX_RIGHT else "below"


def zoom_right(frame):
    """The right end of the zoom bar's orange segment, or None when there is no such segment."""
    x, y, w, h = ZOOM_BAND
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    orange = (hsv[..., 0] >= 10) & (hsv[..., 0] <= 25) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 150)
    columns = np.where(orange.mean(0) > .5)[0]
    if len(columns) < 30 or columns.max() - columns.min() > 130:
        return None
    return int(columns.max()) + x


def hit(recognize, node, override=None) -> bool:
    return actions._hit(recognize(node, override) if override else recognize(node))


def known_regions() -> frozenset:
    """Region names a region card may show: every region of resource/navigation/checkpoints.json and the regions seen
    on the device (SURVEY_REGIONS)."""
    import json
    from android.paths import RESOURCE_ROOT
    data = json.loads((RESOURCE_ROOT / "resource" / "navigation" / "checkpoints.json").read_text(encoding="utf-8"))
    return frozenset({record["region"] for points in data["maps"].values() for record in points} | set(SURVEY_REGIONS))


def region_card(recognize) -> str | None:
    """The region card's name, positively: the card's dropdown chevron in its place and its title reading exactly a
    known region name (known_regions); None otherwise (e.g. a button's text read where the title should be)."""
    if not hit(recognize, CARD_DROPDOWN):
        return None
    result = recognize(REGION_NAME)
    name = squash(actions._text(result)) if actions._hit(result) else ""
    return name if name in known_regions() else None


def region_name(recognize) -> str:
    return region_card(recognize) or ""


def map_state(rt, screen, frame, recognize) -> str:
    """One frame: "invalid" (voided by a focus change), "hud", "menu" (地图切换 open), "panel" (a point panel: its ✕),
    "map" (the page titled exactly 地图 with its zoom bar and nothing over it), "transition" (nothing at all
    recognised) or "other" (anything else, the map page with something unknown over it included)."""
    if not rt._frame_still_valid(frame):
        return "invalid"
    if screen is not None and screen.kind == "hud":
        return "hud"
    if pages.is_exactly(screen, MAP_TITLE):
        if hit(recognize, REGION_MENU):
            return "menu"
        if hit(recognize, PANEL_CLOSE):
            return "panel"
        return "map" if zoom_state(frame) is not None else "other"
    if pages.nothing_recognised(screen, recognize):
        return "transition"
    return "other"



@dataclass(frozen=True)
class Card:
    """The 星海 card: "not_rung" (exactly the observed daily message NOT_RUNG_MESSAGE), "rung" (exactly the PC card's
    three counters n/3, n/30, n/100, nothing else) or "unknown"; ``crystals``: 星光结晶's n of n/30."""
    kind: str
    crystals: int | None = None
    counters: tuple = ()


MESSAGE_PUNCTUATION = "，。！、,.!"  # the only characters message_text drops besides whitespace (the observed variants)
COUNTER_MARKS = "/／"


def message_text(text) -> str | None:
    """A card row as compared with NOT_RUNG_MESSAGE: whitespace and MESSAGE_PUNCTUATION dropped, nothing else; None
    for a row holding a digit (any script) or a slash, which no message row has (a counter must never be normalised
    into the message)."""
    text = str(text or "")
    if any(ch.isdigit() or unicodedata.numeric(ch, None) is not None or ch in COUNTER_MARKS for ch in text):
        return None
    return "".join(ch for ch in text if not ch.isspace() and ch not in MESSAGE_PUNCTUATION)


# CARD_TEXT reads the card's whole height (to y 300) since 12-06: the rung card on 3.0 (18:57, after the day's bell)
# has three counter rows and a tree-status row 「星忆晶树寻回中」 (y 223-284) under the not-rung message's place.
CARD_MESSAGE_BOTTOM = 212  # the not-rung message's rows lie above this (CARD_TEXT's old bottom edge)
CARD_TREE_ROWS = ("星忆晶树寻回中",)
CARD_ICON_X = (985, 1075)  # the rows' icons: a single character read there is the icon (seen 「资」 「養」 「米」 at
#   x 1024-1066 by the counters, 「s」 [992,250,41,40] by the tree-status row; 12-06 18:57 and 19:08)


def card_icon(text, box) -> bool:
    return len(text) == 1 and CARD_ICON_X[0] <= box[0] and box[0] + box[2] <= CARD_ICON_X[1]


# Risk 540 (12-10 16:46:08, the 3/3 card): the 星之魄 row's box widened to [1025,127,117,38] and a stray 「10」
# [1094,120,24,16] read above it, in the counters' column (the icon's own reading); the four other frames of the day
# read no such row. A pure-digit row of at most CARD_STRAY_DIGITS ASCII digits, at most CARD_STRAY_PX wide and high,
# inside CARD_COUNT_X, centred above the one 星之魄 counter row (n/3), is dropped; nothing else is.
CARD_COUNT_X = (1060, 1170)  # 12-10: 3/3 at x 1091-1140, 30/30 1080-1152, 100/100 1067-1166
CARD_STRAY_PX = 30
CARD_STRAY_DIGITS = 2


def soul_icon_digits(rows):
    """``rows`` ((squashed text, box), icons dropped) less the stray digits above the 星之魄 counter (risk 540)."""
    souls = [box for text, box in rows if (match := COUNTER.fullmatch(text)) and int(match.group(2)) == TOTALS[0]]
    if not souls:
        return rows
    soul_centre = souls[0][1] + souls[0][3] / 2

    def stray(text, box):
        x, y, w, h = box
        return text.isascii() and text.isdigit() and len(text) <= CARD_STRAY_DIGITS and w <= CARD_STRAY_PX \
            and h <= CARD_STRAY_PX and CARD_COUNT_X[0] <= x and x + w <= CARD_COUNT_X[1] and y + h / 2 < soul_centre
    return [(text, box) for text, box in rows if not stray(text, box)]


def card_state(recognize) -> Card:
    """The card's state, positively both ways and from the card's whole message area: every row read there must
    belong to one known state. "not_rung": exactly the two rows of NOT_RUNG_MESSAGE, top to bottom, no digit or slash
    in either; "rung": exactly three rows, the counters of 星之魄 (/3), 星光结晶 (/30) and 星光微尘 (/100) in ASCII digits
    once each (the PC card; on 3.0 also a tree-status row and the icons read as single characters, see CARD_TREE_ROWS);
    any other text, a contradictory row, a misread counter or a row missing: "unknown"."""
    result = recognize(CARD_TEXT)
    if result is None:
        return Card("unknown")
    rows = [(squash(text), box) for text, box in sorted(_rows(result), key=lambda row: (row[1][1:2], row[1][:1]))
            if squash(text)]
    # the not-rung message: judged on the card's upper part only, as before CARD_TEXT grew (map text may lie below)
    if [message_text(text) for text, box in rows if box[1] + box[3] / 2 < CARD_MESSAGE_BOTTOM] \
            == list(NOT_RUNG_MESSAGE):
        return Card("not_rung")
    # rung (3.0, 12-06 18:57): the three counters, at most one tree-status row exactly CARD_TREE_ROWS', and
    # single-character readings of the counters' own icons in their column; anything else: unknown
    rows = soul_icon_digits([(text, box) for text, box in rows if not card_icon(text, box)])
    status = [text for text, _box in rows if text in CARD_TREE_ROWS]
    texts = [text for text, _box in rows if text not in CARD_TREE_ROWS]
    if len(status) > 1:
        return Card("unknown")
    counters = [COUNTER.fullmatch(text) for text in texts]
    if len(texts) == len(TOTALS) and all(counters):
        values = {int(match.group(2)): int(match.group(1)) for match in counters}
        if sorted(values) == sorted(TOTALS) and all(have <= total for total, have in values.items()):
            return Card("rung", values[CRYSTAL_TOTAL], tuple(sorted(values.items())))
    return Card("unknown")


def word_near(recognize, box) -> str | None:
    """A MAP_WORDS label (full OCR box, whole frame) within pages.FORBIDDEN_MARGIN of ``box``; a check that could
    not run refuses too."""
    result = recognize(MAP_WORDS)
    if result is None:
        return "检查不了要点的地方附近有没有危险按钮"
    for text, found in _rows(result):
        if pages._within_margin(found, [int(v) for v in box]):
            return text or "危险按钮"
    return None


def guard(recognize, box, frame):
    """Raise GuardRefusal when a shared forbidden label (MaaNikki_Android_Forbidden) or a map word lies within
    pages.FORBIDDEN_MARGIN of ``box`` on ``frame`` (full OCR boxes, whole frame)."""
    box = [int(v) for v in box]
    word = pages._forbidden_near(recognize, box) or word_near(recognize, box)
    if word:
        raise pages.GuardRefusal(pages.GUARD_TAP, frame, word)


@dataclass(frozen=True)
class Panel:
    title: str
    buttons: tuple  # every text read in the button band, sorted
    words: tuple  # map words read inside the panel
    teleport: list | None  # the 传送 box of the button band's full pass
    detail: list | None  # the 详情 box of the same pass
    agree: bool = False  # the narrower 传送 pass (TELEPORT) read the same label where the band's did (readings_agree)
    narrow: list | None = None  # the narrower pass's 传送 box


def _contains(box, point) -> bool:
    """``point`` lies inside the box [x, y, w, h] (half-open)."""
    return box[0] <= point[0] < box[0] + box[2] and box[1] <= point[1] < box[1] + box[3]


def readings_agree(band, narrow) -> bool:
    """The two 传送 readings say the same place: the point the tap uses (the band box's touch point) lies inside
    both boxes and their centres agree within TELEPORT_AGREE_PX on each axis (route review round 3, finding 1: two
    readings sharing one pixel while disagreeing about the tap point put it on 详情's edge)."""
    from android import touch_point
    if band is None or narrow is None or len(band) != 4 or len(narrow) != 4:
        return False
    point = touch_point(list(band))
    (bx, by), (nx, ny) = _centre(band), _centre(narrow)
    return _contains(band, point) and _contains(narrow, point) and abs(bx - nx) <= TELEPORT_AGREE_PX \
        and abs(by - ny) <= TELEPORT_AGREE_PX


def read_panel(recognize) -> Panel:
    title = point_name("".join(text for text, _box in _rows(recognize(PANEL_TITLE))))
    rows = [(squash(text), box) for text, box in _rows(recognize(PANEL_BUTTONS)) if squash(text)]
    x, y, w, h = PANEL_ZONE
    words = tuple(sorted(squash(text) for text, box in _rows(recognize(MAP_WORDS))
                         if len(box) == 4 and x <= _centre(box)[0] <= x + w and y <= _centre(box)[1] <= y + h))
    teleports = [box for text, box in rows if text == "传送"]
    teleport = teleports[0] if len(teleports) == 1 and len(teleports[0]) == 4 else None
    detail = next((box for text, box in rows if text == "详情"), None)
    narrow = recognize(TELEPORT)
    narrow_box = actions._box(narrow) if actions._hit(narrow) and squash(actions._text(narrow)) == "传送" else None
    agree = readings_agree(teleport, narrow_box)
    return Panel(title, tuple(sorted(text for text, _box in rows)), words, teleport, detail, agree, narrow_box)


def panel_ok(panel: Panel, name: str) -> bool:
    """The panel of ``name`` with exactly the buttons 详情 and 传送 (every text read in the button band accounted for),
    the narrower 传送 pass agreeing with the band's (readings_agree), no map word on it, 详情 clear of 传送's margin."""
    return (panel.title == point_name(name) and panel.buttons == tuple(sorted(PANEL_BUTTON_NAMES))
            and not panel.words and panel.teleport is not None and panel.detail is not None and panel.agree
            and readings_agree(panel.teleport, panel.narrow)
            and not pages._within_margin(panel.detail, panel.teleport))


def fading_panel(recognize, name) -> bool:
    """A frame of 3.0's cross-fade after 传送 (12-06 17:36, the teleport to 无界枢纽 from another map): the map page
    and the point panel fading out over the destination's scene, so the page title is not read and the panel's
    buttons read with strays (「冈」), yet its ✕ is found, its title reads exactly ``name`` and no map word is on it.
    Waited through inside the arrival wait's MAP_LINGER only (Teleport.await_hud), never decided on."""
    return actions._hit(recognize(PANEL_CLOSE)) and read_panel(recognize).title == point_name(name) \
        and not read_panel(recognize).words


def province_header(box) -> bool:
    """A province header's name (星海 [888,100,57,32]; 心愿原野 [886,97], 伊赞之土 [888,620]) rather than a region
    row's (纪念山地 [841,161], 花愿镇 [842,252]): the headers' names start ~45 px further right, after their emblem."""
    return 865 <= box[0] <= 915


def minimap_disc():
    """The minimap as a control for prompt_clear: centred on the point its tap uses (actions.MINIMAP's touch point),
    with the minimap's radius on the frame (android.minimap.RADIUS)."""
    from android import touch_point
    from android.minimap import RADIUS
    return tuple(touch_point(list(actions.MINIMAP))), RADIUS


# The tracked quest's pointer on the minimap's rim (risk 502): a cyan diamond OCR reads as 「#」 (the tracker's own diamond
# reads so too). On the device (2026-12-10 02:41, a town of another map after the maintainer's play, a quest 8068 m
# away): 「#」 [224,63,13,13], its centre 79.4 px from the minimap tap point (minimap.RADIUS 83.25). For the minimap tap
# alone (the target is minimap_disc()), world text reading exactly 「#」, at most RIM_POINTER_PX on each side, whose
# centre lies within RIM_POINTER_BAND of the rim is the pointer, not a prompt.
RIM_POINTER_TEXT = "#"
RIM_POINTER_PX = 20
RIM_POINTER_BAND = (-12, 6)  # px from the minimap's radius (inside, outside)


def rim_pointer(extent, text, centre, radius) -> bool:
    """``extent`` (x0, y0, x1, y1) reading ``text`` is the tracked quest's pointer on the minimap's rim (risk 502)."""
    if text != RIM_POINTER_TEXT or (tuple(centre), radius) != minimap_disc():
        return False
    x0, y0, x1, y1 = extent
    if x1 - x0 > RIM_POINTER_PX or y1 - y0 > RIM_POINTER_PX:
        return False
    offset = math.hypot((x0 + x1) / 2 - centre[0], (y0 + y1) / 2 - centre[1]) - radius
    return RIM_POINTER_BAND[0] <= offset <= RIM_POINTER_BAND[1]


# A marker drawn on the minimap itself (walking lead 56): 12-10 09:22 at route 3's end the icon at the disc's top read
# 「T」 [165,41,177,48] (67 px from the centre) and refused the card read's minimap tap. For the minimap tap alone,
# world text of one or two Latin letters or digits, at most MINIMAP_ICON_PX on each side, lying wholly inside the disc
# MINIMAP_ICON_INSET px within its rim is the minimap's own drawing; CJK text there (a prompt's or a dialogue's) refuses.
MINIMAP_ICON_PX = 20
MINIMAP_ICON_INSET = 4
MINIMAP_ICON_TEXT = re.compile(r"[0-9A-Za-z]{1,2}")


def minimap_icon(extent, text, centre, radius) -> bool:
    """``extent`` (x0, y0, x1, y1) reading ``text`` is a marker drawn on the minimap (see MINIMAP_ICON_PX)."""
    if not MINIMAP_ICON_TEXT.fullmatch(text or "") or (tuple(centre), radius) != minimap_disc():
        return False
    x0, y0, x1, y1 = extent
    if x1 - x0 > MINIMAP_ICON_PX or y1 - y0 > MINIMAP_ICON_PX:
        return False
    return all(math.hypot(x - centre[0], y - centre[1]) <= radius - MINIMAP_ICON_INSET
               for x in (x0, x1) for y in (y0, y1))


def prompt_clear(obs, centre, radius, *, contact=None) -> bool:
    """No interaction prompt of a "hud_prompt" frame and no world text the screen rule let through (move.classify's
    Verdict.world: counted rows beyond the HUD regions, which the old rule stopped on anywhere) within
    move.CONTROL_CLEAR_PX of a target drawn as a disc of ``radius`` around ``centre`` (move.clear_of: the walker's
    rule for its own controls); with ``contact`` (the name of the gesture's control: "bell"), nothing readable there
    at all beyond the HUD's own text (move.fragments_clear over Verdict.fragments, as move.contacts_clear)."""
    return not prompt_blockers(obs, centre, radius, contact=contact)


# Risk 547 (the orchestrator 12-10 20:1x, lead 70), for the minimap tap alone (the target is minimap_disc()), two rules
# by construction rather than by the text read: 12-10 20:02:53 the day/night widget's sun read 「à」 [46,154,70,180]
# (09:12 「O」), and the minimap's own drawing read 「中」 [152,46,178,70] (07:33, 07:34) and 「X」 [114,58,152,96]
# (17:28, 17:31), each refusing the tap with nothing near it a player could interact with.
# (a) daynight_glyph: one character of any script lying wholly inside move.HUD_ICONS["daynight"] is the widget's reading.
# (b) minimap_drawing: on a frame whose minimap is recognised by its pixels (minimap.chevron_at_pivot), at most
#     MINIMAP_DRAWING_CHARS characters lying wholly inside the minimap's circle (minimap.CENTER, minimap.RADIUS less
#     MINIMAP_DRAWING_INSET px) are the map's drawing. No chevron: no allowance.
MINIMAP_DRAWING_CHARS = 2
MINIMAP_DRAWING_INSET = 4


def _chars(text) -> str:
    return "".join(str(text or "").split())


def daynight_glyph(extent, text, centre, radius) -> bool:
    """Risk 547 (a): ``extent`` (x0, y0, x1, y1) reading ``text`` is the day/night widget's own reading."""
    from android.move import HUD_ICONS, _within
    if (tuple(centre), radius) != minimap_disc() or len(_chars(text)) != 1:
        return False
    return any(_within(extent, box) for box in HUD_ICONS["daynight"])


def minimap_drawing(extent, text, centre, radius, frame) -> bool:
    """Risk 547 (b): ``extent`` reading ``text`` is the minimap's own drawing on ``frame``."""
    from android import minimap
    if (tuple(centre), radius) != minimap_disc() or not 1 <= len(_chars(text)) <= MINIMAP_DRAWING_CHARS:
        return False
    cx, cy = minimap.CENTER
    x0, y0, x1, y1 = extent
    if not all(math.hypot(x - cx, y - cy) <= minimap.RADIUS - MINIMAP_DRAWING_INSET for x in (x0, x1) for y in (y0, y1)):
        return False
    return minimap.chevron_at_pivot(frame)


def world_readings(obs, centre, radius) -> tuple:
    """``(kept, left)``: the frame's world text (Verdict.world) as ``[(extent, text)]`` that prompt_blockers judges, and
    ``[(rule, extent, text)]`` it leaves out as the HUD's or the minimap's own readings (logged: prompt_left_out)."""
    from android.move import icon_reading
    kept, left = [], []
    for text, b in getattr(obs, "world", ()) or ():
        extent = (b[0], b[1], b[0] + b[2], b[1] + b[3])
        if icon_reading(extent, text):  # the bell's own 「Q」 (Codex p7-float-u4-r1 finding 6)
            rule = "icon"
        elif rim_pointer(extent, text, centre, radius):  # the quest's pointer on the minimap's rim
            rule = "rim_pointer"
        elif minimap_icon(extent, text, centre, radius):  # a marker on the minimap itself
            rule = "minimap_icon"
        elif daynight_glyph(extent, text, centre, radius):  # risk 547 (a)
            rule = "daynight"
        elif minimap_drawing(extent, text, centre, radius, getattr(obs, "frame", None)):  # risk 547 (b)
            rule = "minimap_drawing"
        else:
            kept.append((extent, text))
            continue
        left.append((rule, extent, text))
    return kept, left


def prompt_left_out(obs, centre, radius) -> list:
    """The world text prompt_blockers left out, ``[(rule, extent, text)]`` (digits masked), for the detail log."""
    import re
    return [(rule, tuple(extent), re.sub(r"[0-9]", "#", text)) for rule, extent, text in
            world_readings(obs, centre, radius)[1]]


def prompt_blockers(obs, centre, radius, *, contact=None) -> list:
    """What makes prompt_clear refuse: ``[(kind, extent, text)]`` with kind "prompt", "label", "world" or "fragment"
    (text "" where the source has none; digits masked), for the refusal's detail log (walking lead 42: a refusal
    next to the minimap on 12-08 the saved frame did not reproduce offline)."""
    import re
    from android.move import clear_of, fragments_clear
    world = world_readings(obs, centre, radius)[0]
    found = [(kind, tuple(extent), re.sub(r"[0-9]", "#", text)) for kind, extent, text in
             (*(("prompt", e, "") for e in obs.prompts), *(("label", e, "") for e in getattr(obs, "world_labels", ())),
              *(("world", e, t) for e, t in world)) if not clear_of(extent, centre, radius)]
    if contact is not None:
        found += [("fragment", tuple(extent), re.sub(r"[0-9]", "#", text)) for extent, text in
                  getattr(obs, "fragments", ()) or () if not fragments_clear([(extent, text)], [(centre, radius)])]
    return found


def observation(look, verdict):
    """A move.Observation of a Look classified by move.classify (for move.first_frame_rule on frames the map flow
    captured)."""
    from android.move import observation_of
    return observation_of(look.frame, look.at, verdict)


def _recorded(rt, map_id, map_unknown_ok):
    """The account's far-bar record for first_frame_rule, only for a decision with the map not known (the tap that
    opens the map, android.far_bar.unknown_map_bar); None otherwise."""
    if map_id is not None or not map_unknown_ok:
        return None
    from android import far_bar
    return far_bar.unknown_map_bar(rt)


def _utc_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def stopping(rt) -> bool:
    """The run stopped or the Android stop published (checked before anything reaches the user)."""
    from android.device import android_user_stop
    return bool(rt.stopped or android_user_stop())


def say(rt, text, *, detail=False) -> bool:
    """Log ``text`` unless the run is stopping (a published stop included); False when it was not logged."""
    if stopping(rt):
        return False
    rt.log(text, detail=detail)
    return True


def announce(rt, text) -> bool:
    """Android only: a result the user is shown (the route's count, the walk's arrival). Written to the message file
    first without a display text (marked as a report for the dev runner), the published stop asked again after that
    blocking write, and only then displayed (Runtime.log's display step alone). Not Runtime.log, whose stop answer is
    taken before its write and which Windows and native macOS share (route review round 3, finding 10). False when
    it was not displayed."""
    if stopping(rt):
        return False
    from android.registration import write_message
    write_message(text, None, report=text)
    if stopping(rt):
        return False
    show(rt, text)
    return True


def show(rt, text):
    """Display an already logged text (Runtime.log's display step, without writing the message file again)."""
    from android.session import message_override
    rt.context.run_task("MaaNikki_Daily_Message", message_override({"Node.Action.Starting": text}))


@dataclass
@dataclass(frozen=True)
class Confirming:
    """The minimap tap's confirming frame (Teleport.confirm_minimap): its capture call's start (the frame clock's one
    exception, move.RuntimeIo.confirm_capture, risk 374) and return times, the
    frame, and whether its focus mark was still current."""
    at: float
    captured: float
    frame: object
    valid: bool


def minimap_vetoes(recognize) -> str:
    """"" when none of the stop screens that veto any tap shows, else why not (actions.confirm_shortcut's first
    vetoes, in its order: the 「重复登录提醒」 header, the quit dialog's title, its 取消, a modal's close mark, then the
    top banner; a check that could not run refuses too). The duplicate-login reason is exactly
    actions.DUPLICATE_LOGIN_STOP."""
    seen = actions.duplicate_login(recognize)
    if seen is None:
        return "重复登录提醒的检查没能完成，没有点"
    if seen:
        return actions.DUPLICATE_LOGIN_STOP
    for node, text in MINIMAP_VETOES:
        result = recognize(node)
        if result is None:
            return "确认框和弹窗的检查没能完成，没有点"
        if actions._hit(result):
            return f"{text}，没有点小地图"
    return actions.top_banner(recognize)


MINIMAP_VETOES = ((actions.QUIT_TITLE, "画面上有退出确认框"), (actions.QUIT_CANCEL, "画面上像是有确认框"),
                  (actions.MODAL_CLOSE, "画面上有弹窗"))


@dataclass(frozen=True)
class Look:
    """One fresh frame: ``at`` the clock before its capture was requested (its age counts from there)."""
    at: float
    screen: object
    frame: object
    recognize: object
    state: str


def _same_fields(first, second) -> bool:
    for name in ("target", "begin", "end"):
        if (name in first) != (name in second):
            return False
        if name in first and not actions._near(first[name], second[name]):
            return False
    return first.get("duration") == second.get("duration")


# ---- the flow ----

class Teleport:
    """The map flow on the agent's Runtime ``rt``. ``world``: a WorldMap, ``io``: a move.RuntimeIo, ``reader``: a
    minimap.MinimapReader (each built on first use)."""

    def __init__(self, rt, world=None, *, io=None, reader=None, now=None):
        self.rt = rt
        self._world, self._io, self._reader = world, io, reader
        self.now = now or _utc_now  # wall clock (UTC) for the card's game day
        self.card_frame = None  # the frame the last card reading was taken on
        self.card_day = None  # the game day of the last card reading: both its captures' own times (card)
        self.last_state = None  # the state of the last frame capture() read (transport's close after a stop)

    @property
    def world(self):
        if self._world is None:
            self._world = WorldMap(resource=_resource())
        return self._world

    @property
    def io(self):
        if self._io is None:
            from android.move import RuntimeIo
            self._io = RuntimeIo(self.rt)
        return self._io

    @property
    def reader(self):
        if self._reader is None:
            from android.minimap import MinimapReader
            self._reader = MinimapReader("starsea")
        return self._reader

    # -- looking --

    def capture(self) -> Look | None:
        from android.device import frame_dispatched
        screen, frame, recognize = pages.screen_now(self.rt)
        if frame is None:
            return None
        # Look.at: the frame's screencap dispatch, the origin of every input deadline taken from it (MAP_INPUT_AGE_S,
        # move.MAX_DECISION_AGE_S)
        look = Look(frame_dispatched(frame), screen, frame, recognize, map_state(self.rt, screen, frame, recognize))
        self.last_state = look.state  # transport: the state of the last frame read before a stop
        return look

    def look(self):
        """``(state, screen, frame, recognize)`` on a fresh frame; state None when the run stopped."""
        found = self.capture()
        if found is None:
            return None, None, None, None
        return found.state, found.screen, found.frame, found.recognize

    def wait(self, what, done, allowed, seconds, check=None):
        """Fresh frames until ``done(state, frame, recognize)`` holds: returns ``(state, screen, frame,
        recognize)`` of that frame. Frames whose state is in ``allowed`` (or voided by a focus change) are waited
        through up to ``seconds``; any other frame stops at once, and so does the time running out (with that
        frame). ``check(state, frame, recognize)``: called on each frame waited through, may raise Stop. None when
        the run stopped."""
        start = time.monotonic()
        while not self.rt.stopped:
            state, screen, frame, recognize = self.look()
            if state is None:
                return None
            if state != "invalid":
                if done(state, frame, recognize):
                    return state, screen, frame, recognize
                if check is not None and state in allowed:
                    check(state, frame, recognize)
                if state not in allowed:
                    raise Stop(f"{what}时出现了不该出现的画面", [frame])
                if time.monotonic() - start >= seconds:
                    raise Stop(f"{what}超时", [frame])
            self.rt.pause(STEP)
        return None

    @staticmethod
    def _no_prompt(state, frame, recognize):
        """A frame with nothing recognised that reads as an instruction or a tap marker (transition_text: 点击继续)
        stops with that frame (route review round 3, finding 4)."""
        if state == "transition" and transition_text(recognize) == "prompt":
            raise Stop("打开大地图时出现了像是要点击或指引的文字", [frame])

    def map_frame(self, what):
        """A fresh frame of the map page with nothing over it, else Stop with it."""
        return self.wait(what, lambda state, f, r: state == "map", (), 0)

    def located(self, frame, what, expected=None, scale=MAX_ZOOM_SCALE):
        """The trusted pose of ``frame``: by the whole-map match's margin, or, given ``expected`` (the pose the run's
        own last located view predicts for this frame), by agreeing with it (agrees); else Stop with the frame.
        ``scale``: the zoom level's (world px per screen px; ``expected``'s when given)."""
        pose = self.world.locate(frame, expected.scale if expected is not None else scale)
        if pose.trusted or (expected is not None and agrees(pose, expected)):
            return pose
        if expected is not None:
            near = self.world.locate_near(frame, expected, DRAG_TOLERANCE * expected.scale)
            if near.score >= expected.prior_min:
                return near  # the predicted view, matched in its window (the whole-map best fell on a look-alike)
        raise Stop(f"{what}时认不出大地图显示的是哪里", [frame])

    def view_of(self, frame, pose):
        """``frame``'s located view when it shows ``pose``'s within POSE_TOLERANCE screen px, else None: the best
        masked match within DRAG_TOLERANCE of ``pose`` (WorldMap.locate_near, a few ms; the whole-map match takes
        ~0.4 s, too long for a tap's confirming frame), scoring at least LOCATE_PRIOR_MIN. Kept per frame (the
        same-view check and the residual ask twice)."""
        cache = getattr(self, "_views", None)
        key = (id(frame), pose)
        if cache is not None and cache[0] == key:
            return cache[1]
        near = self.world.locate_near(frame, pose, DRAG_TOLERANCE * pose.scale)
        found = near if near.score >= pose.prior_min \
            and math.hypot(near.x - pose.x, near.y - pose.y) / pose.scale <= POSE_TOLERANCE else None
        self._views = (key, found, frame)  # the frame kept so its id is not reused while cached
        return found

    # -- touches --

    def send(self, what, decide, action="Click", delay=.5) -> bool:
        """One tap (or swipe) on the map: ``decide(look)`` returns its fields (target, or begin/end/duration) when a
        frame shows the whole expected state and None when it does not (a guard raises GuardRefusal itself). Decided
        on a fresh frame, confirmed on the next (same fields within actions.CONFIRM_TOLERANCE), sent with that second
        frame with the gesture freshness rule (``_movement``: refused when captured before the last input or
        superseded by a later capture) and its expiry (``_not_after``: its screencap dispatch + MAP_INPUT_AGE_S,
        checked by Runtime._dispatch_touch right before submission). A frame that is not the state stops with it (no
        second attempt); only a focus change or an expired confirmation decides again. False when the run stopped."""
        from android.gesture import DecisionExpired
        from android.session import ForegroundChanged
        last = None
        for _attempt in range(self.rt.TOUCH_KEY_ATTEMPTS):
            first = self.capture()
            if first is None:
                return False
            if first.state == "invalid":
                continue
            fields = decide(first)
            if fields is None:
                raise Stop(f"要{what}时画面不是预期的样子，没有点", [first.frame])
            second = self.capture()
            if second is None:
                return False
            if second.state == "invalid" or not self.rt._frame_still_valid(first.frame):
                continue
            again = decide(second)
            if again is None or not _same_fields(fields, again):
                raise Stop(f"确认{what}时画面变了，没有点", [second.frame])
            last = second
            not_after = second.at + MAP_INPUT_AGE_S
            if time.monotonic() > not_after:
                continue  # already too old to stand for the screen: decided again on new frames
            if not (self.rt._frame_still_valid(first.frame) and self.rt._frame_still_valid(second.frame)):
                continue
            try:
                sent = self.rt.action(action, **again, source_frame=second.frame, _movement=True,
                                      _not_after=not_after)
            except (ForegroundChanged, DecisionExpired):
                continue
            return bool(sent) and bool(self.rt.pause(delay))
        raise Stop(f"连续 {self.rt.TOUCH_KEY_ATTEMPTS} 次没能在新的截图上及时确认{what}",
                   [last.frame] if last is not None else [])

    def clean_hud(self, what, map_id, disc, *, map_unknown_ok=False, contact=None, bar=True):
        """``(obs, shape)``: a frame to decide a touch on the open world by the walker's first-frame rule
        (move.first_frame_rule on ``map_id``: a name-only tracker only on 星海), with no interaction prompt near the
        target (``disc``: its centre and radius; prompt_clear). Frames the rule waits through are waited through
        without input up to move.STARTUP_WAIT_S; a frame it refuses, or a prompt near the target, stops with that
        frame. ``map_unknown_ok``: move.first_frame_rule's; ``bar`` False: move.map_input_rule instead of the
        first-frame rule, no start burst (the minimap tap: the bar's name gates joystick gestures and the bell only,
        the maintainer 2026-12-07); ``contact``: the target is a gesture's
        control ("bell"): no dropped text near it either beyond its own icon's reading (prompt_clear). None when the run stopped."""
        from android.move import (MOVE_KINDS, NO_QUEST_TRACKED, START_FRAMES, STARTUP_WAIT_S, first_frame_rule,
                                  linked_bar, settle_start, start_expected, start_read)
        from android.move import map_input_rule
        start, burst = time.monotonic(), []

        def rule(seen):
            if not bar:  # the minimap tap (the supplement, adopted 12-07): the bar's name gates joystick gestures and the bell only
                return map_input_rule(seen, self.reader)
            return first_frame_rule(seen, self.reader, map_id, map_unknown_ok=map_unknown_ok,
                                    linked=linked_bar(self.rt, map_id),
                                    recorded=_recorded(self.rt, map_id, map_unknown_ok))
        while not self.rt.stopped:
            obs = self.io.observe()
            if obs is None:
                return None
            unconfirmed = None
            if bar:  # a ledger refusal for another name only is an unconfirmed read of the start burst
                obs, unconfirmed = start_read(self.rt, obs)
            judged = unconfirmed or rule(obs)
            # the run's start (no glyph reference of the quest bar yet): START_FRAMES frames, move.settle_start
            if bar and getattr(self.rt, "android_bar_glyph", None) is None and obs.kind in MOVE_KINDS:
                burst.append((obs, judged))
                if len(burst) < START_FRAMES:
                    if not self.rt.pause(STEP):
                        return None
                    continue
                expected = start_expected(self.rt, map_id, map_unknown_ok, linked_bar(self.rt, map_id),
                                          _recorded(self.rt, map_id, map_unknown_ok))
                obs, judged = settle_start(self.rt, burst, rule, expected)
                burst = []
            verdict, reason, shape = judged
            if verdict == "ok" and prompt_left_out(obs, *disc):
                self.rt.log(f"{what}：没有算作提示的文字 {prompt_left_out(obs, *disc)}", detail=True)
            if verdict == "ok" and not prompt_clear(obs, *disc, contact=contact):
                self.rt.log(f"{what}：旁边的提示 {prompt_blockers(obs, *disc, contact=contact)}", detail=True)
                raise Stop(f"要{what}时要点的地方旁边有交互提示，没有点", [obs.frame])
            if verdict == "ok":
                return obs, shape
            if verdict == "stop":
                raise Stop(f"要{what}时画面不是干净的大世界（{reason}）", [obs.frame])
            if time.monotonic() - start >= STARTUP_WAIT_S:
                if reason == NO_QUEST_TRACKED:
                    raise Stop(f"要{what}时{NO_QUEST_TRACKED}", [obs.frame])
                raise Stop(f"要{what}时一直没有等到干净的大世界画面，没有点", [obs.frame])
            if not self.rt.pause(STEP):
                return None
        return None

    def minimap_pair(self, map_id):
        """``(first, second, box)`` for the minimap tap: decided on a frame read in full (clean_hud with bar=False:
        move.map_input_rule, the quest bar's name not judged; no interaction prompt near the minimap;
        then the danger-word guard around it), confirmed on the next frame by only what this tap needs
        (confirm_minimap), on lead 16's pattern for the duck and shortcut taps (actions.confirm_shortcut). None when
        the run stopped."""
        what = "点小地图打开大地图"
        box = list(actions.MINIMAP)
        found = self.clean_hud(what, map_id, minimap_disc(), map_unknown_ok=map_id is None, bar=False)
        if found is None:
            return None
        first, _shape = found
        guard(self.rt._recognizer_on(first.frame), box, first.frame)
        second = self.confirm_minimap(what, box)
        return None if second is None else (first, second, box)

    def confirm_minimap(self, what, box):
        """The minimap tap's confirming frame (orchestrator 2026-12-05 23:10; on game 3.0 the full reading took the
        confirmation to 1.87-1.89 s at host load 8-9): a fresh capture with the touch reading clear (nothing held),
        the stop screens that veto any tap (minimap_vetoes: the 「重复登录提醒」 header, the quit dialog's title and 取消,
        a modal's close mark, the top banner), the minimap's chevron at its pivot (MinimapReader.present: a dialogue,
        a cutscene or anything over the HUD's corner removes it) and the danger-word guard around the tap point
        (guard, full OCR boxes, whole frame). Not read again here, still covered: the HUD label row and the
        permanent-HUD text blocks, the quest tracker and its far-bar reading, ambient narration and the
        interaction-prompt column (all read in full on the deciding frame a moment before; the tap commits nothing,
        and the map it opens is judged on its own frames, every later open-world frame by the full rules and
        move.bar_ledger; an interaction prompt only ever appears in its column, far from the minimap). ``Confirming``
        (valid False when a focus change voided the frame: decide again); Stop on anything refused; None when the
        run stopped."""
        at, captured, frame, valid, touch_clear = self.io.confirm_capture()
        if frame is None:
            return None if self.rt.stopped else Confirming(at, captured, None, False)
        if not valid:
            return Confirming(at, captured, frame, False)
        if not touch_clear:
            raise Stop(f"确认{what}时设备上有按住的触点，或读不出触摸状态，没有点", [frame])
        recognize = self.rt._recognizer_on(frame)
        why = minimap_vetoes(recognize)
        if why:
            raise Stop(f"确认{what}时{why}", [frame])
        if not self.reader.present(frame):
            raise Stop(f"确认{what}时小地图不在默认位置（可能有东西挡住了大世界），没有点", [frame])
        from android import walk_hud
        hidden = walk_hud.missing(frame)
        if hidden:
            # the HUD's templates must pass on the confirming frame too (the 2026-12-07 screen rule; Codex
            # p7-float-u4-r1 finding 1): a transition here voids the pair, decided again on new frames (open_map's
            # attempts; clean_hud waits through transitions)
            self.rt.log(f"确认{what}时大世界的界面没有完整露出（{'、'.join(hidden)}），重新判断", detail=True)
            return Confirming(at, captured, frame, False)
        guard(recognize, box, frame)
        return Confirming(at, captured, frame, True)

    def hud_pair(self, what, locate, map_id, disc, *, map_unknown_ok=False, contact=None):
        """A touch on the open world decided on a frame that passes the walker's first-frame rule (clean_hud) and
        confirmed on the next by its later-frame rule against the first (move.later_frame_rule): a frame a step could
        be decided on (MOVE_KINDS) with no prompt near the target confirms; ambient narration (or a blank capture)
        starts the pair again once it clears, within move.NARRATION_MAX_S; anything else stops with that frame (a
        misread included: a touch is never decided on its recapture). ``locate(obs)`` returns the target box (raising
        Stop or GuardRefusal itself). Returns ``(first, second, target)``, the target as found on the second. None
        when the run stopped."""
        from android.move import HUD_WAIT_S, MOVE_KINDS, NARRATION_MAX_S, TRANSITION, later_frame_rule
        start = time.monotonic()  # a far quest bar's distance history across restarts: move.bar_ledger (the io's)
        transition_since = None
        while not self.rt.stopped:
            found = self.clean_hud(what, map_id, disc, map_unknown_ok=map_unknown_ok, contact=contact)
            if found is None:
                return None
            first, shape = found
            target = locate(first)
            second = self.io.observe()
            if second is None:
                return None
            verdict, reason = later_frame_rule(second, self.reader, shape)
            if verdict == "stop":
                raise Stop(f"确认{what}时画面变了（{reason}）", [second.frame])
            if second.kind == TRANSITION:  # the HUD not fully exposed (move.classify): the pair starts again
                transition_since = transition_since or time.monotonic()
                if time.monotonic() - transition_since >= HUD_WAIT_S:
                    raise Stop(f"确认{what}时大世界的界面 {HUD_WAIT_S:.0f} 秒没有完整露出，没有点", [second.frame])
                if not self.rt.pause(STEP):
                    return None
                continue
            transition_since = None
            if second.kind == "blank":  # a capture that returned no image (no "narration" from classify any more)
                if time.monotonic() - start >= NARRATION_MAX_S:
                    raise Stop(f"确认{what}时一直没有拿到截图，没有点", [second.frame])
                if not self.rt.pause(STEP):
                    return None
                continue
            if second.kind not in MOVE_KINDS:
                raise Stop(f"确认{what}时画面不是干净的大世界（{second.reason or '认不出的画面'}），没有点", [second.frame])
            if prompt_left_out(second, *disc):
                self.rt.log(f"确认{what}：没有算作提示的文字 {prompt_left_out(second, *disc)}", detail=True)
            if not prompt_clear(second, *disc, contact=contact):
                self.rt.log(f"确认{what}：旁边的提示 {prompt_blockers(second, *disc, contact=contact)}", detail=True)
                raise Stop(f"确认{what}时要点的地方旁边有交互提示，没有点", [second.frame])
            again = locate(second)
            if not actions._near(again, target):
                raise Stop(f"确认{what}时目标的位置变了，没有点", [second.frame])
            return first, second, again
        return None

    # -- open, region, zoom --

    def open_map(self, map_id=None):
        """From the open world (both tap frames by the walker's rules on ``map_id``; the minimap chevron at its
        default pivot so the minimap is where its tap point is; no interaction prompt near the minimap): one tap on
        the minimap, then the map. With ``map_id`` None (the map not known yet, e.g. a restart on 星海) the tap, which
        commits nothing, is decided by move.map_input_rule (the HUD, the minimap and no tap prompt in the tracker; the
        bar's name gates joystick gestures and the bell only: the maintainer 2026-12-07, "(ii) 加补充").
        On the way to the map, a frame with nothing recognised that reads as a prompt (transition_text) stops with
        that frame. Returns the first Look of the map page (the map or 地图切换), carried into the next step; None
        when the run stopped."""
        from android import touch_point
        from android.gesture import DecisionExpired
        from android.session import ForegroundChanged

        for _attempt in range(self.rt.TOUCH_KEY_ATTEMPTS):
            pair = self.minimap_pair(map_id)
            if pair is None:
                return None
            first, second, box = pair
            if not second.valid:
                continue  # no image, or a focus change observed since the capture: decide again on new frames
            not_after = second.at + MAP_INPUT_AGE_S
            decided = time.monotonic()
            timing = {"captured": round(getattr(second, "captured", second.at) - second.at, 3),
                      "decided": round(decided - second.at, 3)}
            if decided > not_after:
                self.rt.log(f"点小地图：确认帧在判断完时已过有效时间 {json.dumps(timing)}", detail=True)
                continue
            if not (self.rt._frame_still_valid(first.frame) and self.rt._frame_still_valid(second.frame)):
                continue
            try:
                sent = self.rt.action("Click", target=touch_point(box), source_frame=second.frame, _movement=True,
                                      _not_after=not_after)
            except (ForegroundChanged, DecisionExpired) as error:
                timing["raised"] = round(time.monotonic() - second.at, 3)
                self.rt.log(f"点小地图：{type(error).__name__} {json.dumps(timing)}", detail=True)
                continue
            timing["returned"] = round(time.monotonic() - second.at, 3)
            self.rt.log(f"点小地图：发出 {json.dumps(timing)}", detail=True)
            if not (sent and self.rt.pause(.5)):
                return None
            found = self.wait("打开大地图", lambda state, f, r: state in ("map", "menu"), ("hud", "transition"),
                              OPEN_WAIT, check=self._no_prompt)
            if found is None:
                return None
            entry = Look(time.monotonic(), found[1], found[2], found[3], found[0])
            if entry.state == "map":  # opened from the open world on the region the character is in
                from android import far_bar
                where = far_bar.region_map(region_card(entry.recognize))
                if where is not None:
                    far_bar.note_map(self.rt, where)  # a far bar kept in this stay is recorded for that map
            return entry
        raise Stop(f"连续 {self.rt.TOUCH_KEY_ATTEMPTS} 次没能在新的截图上及时确认要点的小地图", [])


    def _menu_target(self, node):
        """decide for a tap in 地图切换: the list open (its title read) on the page titled exactly 地图, the target
        there (星海 as a province header; the collapse chevron only while 星海 is not in the list), guarded."""
        def decide(look):
            if look.state != "menu" or not pages.is_exactly(look.screen, MAP_TITLE):
                return None
            result = look.recognize(node)
            if not actions._hit(result):
                return None
            box = actions._box(result)
            if node == MENU_STARSEA and not province_header(box):
                return None
            if node == MENU_COLLAPSE and hit(look.recognize, MENU_STARSEA):
                return None
            guard(look.recognize, box, look.frame)
            return {"target": box}
        return decide

    def region(self, name: str = STARSEA, entry=None) -> bool:
        """The map showing ``name``: read on the card (region_card); otherwise 地图切换 opened by the card's title (a
        positively read region card of another region), the row tapped (expanded provinces collapsed first while
        the row is not in the list, the list read once more after the last collapse), and the card read again.
        ``entry``: the frame the caller already has (open_map's first map frame), judged first: anything but the map
        or 地图切换 stops with it."""
        if entry is None:
            found = self.wait("读取地图区域", lambda state, f, r: state in ("map", "menu"), (), 0)
            if found is None:
                return False
            entry = Look(time.monotonic(), found[1], found[2], found[3], found[0])
        if entry.state not in ("map", "menu"):
            raise Stop("读取地图区域时出现了不该出现的画面", [entry.frame])
        state, frame, recognize = entry.state, entry.frame, entry.recognize
        if state == "map" and region_card(recognize) == name:
            return True
        if state == "map":
            def card_title(look):
                if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE):
                    return None
                current = region_card(look.recognize)
                if current is None or current == name:
                    return None
                box = actions._box(look.recognize(REGION_NAME))
                guard(look.recognize, box, look.frame)
                return {"target": box}
            if not self.send("点地图卡片的区域名", card_title):
                return False
            if self.wait("打开地图切换", lambda state_, f, r: state_ == "menu", ("map", "transition"),
                         MENU_WAIT) is None:
                return False
        for collapses in range(MAX_COLLAPSES + 1):
            found = self.wait("读取地图切换列表", lambda state_, f, r: state_ == "menu", (), 0)
            if found is None:
                return False
            _state, _screen, frame, recognize = found
            row = recognize(MENU_STARSEA)
            if actions._hit(row) and name == STARSEA and province_header(actions._box(row)):
                if not self.send(f"点地图切换里的{name}", self._menu_target(MENU_STARSEA)):
                    return False
                done = self.wait(f"切换到{name}", lambda s, f, r: s == "map" and region_card(r) == name,
                                 ("menu", "transition", "map"), SWITCH_WAIT)
                return done is not None
            if collapses == MAX_COLLAPSES:
                break
            if not hit(recognize, MENU_COLLAPSE):
                raise Stop(f"地图切换列表里找不到「{name}」，也没有可以折叠的省份，没有滑动列表", [frame])
            before = actions._box(recognize(MENU_COLLAPSE))
            if not self.send("折叠地图切换列表里的省份", self._menu_target(MENU_COLLAPSE)):
                return False

            def changed(state_, frame_, recognize_):
                if state_ != "menu":
                    return False
                if actions._hit(recognize_(MENU_STARSEA)):
                    return True
                again = recognize_(MENU_COLLAPSE)
                return not actions._hit(again) or not actions._near(actions._box(again), before)
            if self.wait("折叠地图切换列表里的省份", changed, ("menu", "transition"), MENU_WAIT) is None:
                return False
        raise Stop(f"折叠省份之后地图切换列表里仍然找不到「{name}」", [frame])

    def zoom(self) -> bool:
        """The maximum zoom: "+" tapped (at most twice) while the zoom bar shows less, each tap seen to take effect."""
        def below(look):
            if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE) or zoom_state(look.frame) != "below":
                return None
            result = look.recognize(ZOOM_IN)
            if not actions._hit(result):
                return None
            guard(look.recognize, actions._box(result), look.frame)
            return {"target": actions._box(result)}
        frame = None
        for taps in range(3):
            found = self.map_frame("放大地图")
            if found is None:
                return False
            frame = found[2]
            if zoom_state(frame) == "max":
                return True
            if taps == 2:
                break
            right = zoom_right(frame)
            if not self.send("点地图的放大按钮", below):
                return False
            if self.wait("放大地图", lambda state_, f, r: state_ == "map" and zoom_right(f) != right,
                         ("map", "transition"), ZOOM_WAIT) is None:
                return False
        raise Stop("点了两次「+」地图仍然没有放到最大", [frame])

    def zoom_out(self):
        """One tap on the zoom bar's "−" (decided and confirmed like every map tap: the map page titled exactly 地图
        with nothing over it, the zoom bar's orange segment read, the "−" recognised, guarded), then fresh frames until
        the segment's right end moves left (ZOOM_WAIT). Returns that new right end (zoom_right); Stop when the bar does
        not change (the minimum, or the tap not taken); None when the run stopped. Never more than one tap a call."""
        def minus(look):
            if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE) or zoom_right(look.frame) is None:
                return None
            result = look.recognize(ZOOM_OUT)
            if not actions._hit(result):
                return None
            guard(look.recognize, actions._box(result), look.frame)
            return {"target": actions._box(result)}
        found = self.map_frame("缩小地图")
        if found is None:
            return None
        right = zoom_right(found[2])
        if right is None:
            raise Stop("缩小地图前读不出缩放条", [found[2]])
        if not self.send("点地图的缩小按钮", minus):
            return None
        try:
            done = self.wait("缩小地图", lambda state_, f, r: state_ == "map" and zoom_right(f) is not None
                             and zoom_right(f) < right, ("map", "transition"), ZOOM_WAIT)
        except Stop as error:
            raise Stop(f"点了「−」缩放条没有变小（{error}）", error.frames) from None
        return None if done is None else zoom_right(done[2])

    # -- drag and select --

    def _same_view(self, frame, pose) -> bool:
        """``frame`` shows the view of ``pose`` (a located one) within POSE_TOLERANCE: its whole-map best match there
        and trusted, by its margin or by agreeing with ``pose`` (agrees)."""
        return self.view_of(frame, pose) is not None

    def center(self, name, x, y):
        """Drag the map until the point at world (x, y) lies in TARGET_ZONE; returns the pose of the last frame."""
        frame, prior = None, None  # prior: the last located view (no input sent since)
        for drags in range(MAX_DRAGS + 1):
            found = self.map_frame(f"把「{name}」拖进画面")
            if found is None:
                return None
            frame = found[2]
            pose = self.located(frame, "拖动地图", prior)
            here = pose.to_screen(x, y)
            if in_zone(here, TARGET_ZONE):
                return pose
            if drags == MAX_DRAGS:
                break
            def viewable(move, pose=pose):  # the view the drag should leave keeps enough texture (VIEW_TEXTURE_MIN)
                left = replace(pose, x=pose.x - move[0] * DRAG_GAIN * pose.scale,
                               y=pose.y - move[1] * DRAG_GAIN * pose.scale)
                return self.world.view_texture(left) >= VIEW_TEXTURE_MIN
            plan = plan_drag(self.world.residual(frame, pose), here, viewable=viewable)
            if plan is None:
                raise Stop("地图上找不到两端都是空白地形、拖完画面也认得出（不全是海）的拖动位置，没有拖动", [frame])
            begin, end = [list(point) for point in plan]

            def drag(look, pose=pose, begin=begin, end=end):
                if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE) \
                        or not self._same_view(look.frame, pose):
                    return None
                residual = self.world.residual(look.frame, self.view_of(look.frame, pose))
                if not all(blank_at(residual, point) for point in (begin, end)):
                    return None
                for point in (begin, end):
                    guard(look.recognize, [*point, 1, 1], look.frame)
                return {"begin": begin, "end": end, "duration": DRAG_MS, "end_hold": DRAG_HOLD_MS}
            if not self.send("拖动地图", drag, action="Swipe") or not self.rt.pause(DRAG_SETTLE_S):
                return None
            moved = self.wait("拖动地图", lambda state_, f, r: state_ == "map", ("map", "transition"), ZOOM_WAIT)
            if moved is None:
                return None
            moves = ((end[0] - begin[0]) * DRAG_GAIN, (end[1] - begin[1]) * DRAG_GAIN)
            expected = replace(pose, x=pose.x - moves[0] * pose.scale, y=pose.y - moves[1] * pose.scale)
            after = self.located(moved[2], "拖动地图", expected)
            # A view trusted on its own (its margin over any other place) stands for itself, wherever the drag left
            # it; one taken through the prediction (agrees, or the window around it) lies within DRAG_TOLERANCE of
            # where the drag should have moved the map by construction. The next drag is planned from it.
            prior = after
        raise Stop(f"拖动 {MAX_DRAGS} 次后「{name}」仍然不在画面中间", [frame])

    def select(self, name, x, y, pose):
        """Tap the pillar of the point at world (x, y): on both tap frames the map with nothing over it at ``pose``,
        the pillar found within PILLAR_TOLERANCE of where the point's icon should be, guarded. Returns the first frame
        that shows a panel (validated by confirm, never replaced by a later capture); None when the run stopped."""
        expected = pillar_expected(pose, x, y)
        window = {"roi": pillar_window(expected)}

        def pillar(look):
            if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE) \
                    or not self._same_view(look.frame, pose):
                return None
            result = look.recognize(PILLAR, window)
            if not actions._hit(result) or math.dist(_centre(actions._box(result)), expected) > PILLAR_TOLERANCE:
                return None
            guard(look.recognize, actions._box(result), look.frame)
            return {"target": actions._box(result)}
        if not self.send(f"点「{name}」的传送点图标", pillar):
            return None
        found = self.wait(f"打开「{name}」的详情", lambda state, f, r: state == "panel", ("map", "transition"),
                          PANEL_WAIT)
        return None if found is None else Look(time.monotonic(), found[1], found[2], found[3], found[0])

    def confirm(self, name, panel_look) -> bool:
        """On the point panel: ``panel_look`` (the first frame that showed a panel) must already be exactly the panel
        of ``name`` (title, the buttons 详情 and 传送 and nothing else read in the button band, the two 传送 passes
        agreeing, no map word), else it is saved and the task stops, nothing tapped (not even its ✕). Then one tap on
        传送 (the band's OCR box), decided and confirmed on fresh frames held to the same check."""
        if not pages.is_exactly(panel_look.screen, MAP_TITLE):
            raise Stop(f"打开「{name}」的详情时出现了不该出现的画面", [panel_look.frame])
        reject(panel_look.recognize, panel_look.frame, name)

        def teleport(look):
            if look.state != "panel" or not pages.is_exactly(look.screen, MAP_TITLE):
                return None
            panel = reject(look.recognize, look.frame, name)
            guard(look.recognize, panel.teleport, look.frame)
            return {"target": panel.teleport}
        if not self.send(f"点「{name}」的传送", teleport):
            return False
        say(self.rt, f"已点「{name}」的传送。", detail=True)
        return True

    # -- arrival --

    def hud_verdict(self, look, what, map_id=STARSEA_MAP, *, map_unknown_ok=False, verdict=None, bar=True):
        """A HUD Look on 星海 judged by the walker: ``"ok"`` when it passes the walker's first-frame rule (classify with
        the frame, then move.first_frame_rule on 星海), ``"wait"`` for what the walker waits through; anything it refuses stops here with
        that frame (a prompt, a tracker with 点击继续, a misread before a clean frame, ...). ``verdict``: classify's
        on this very Look when the caller already has it (not classified twice)."""
        from android.move import (HUD_WAIT_S, TRANSITION, bar_glyph, bar_ledger, classify, confirm_link,
                                  first_frame_rule, linked_bar, note_shadow)
        confirm_link(self.rt, map_id, look.frame, self.reader)  # the run's own teleport to map_id, its arrival
        verdict = verdict or classify(look.screen, look.recognize, look.frame)
        note_shadow(self.rt, look.frame, verdict, "hud_verdict")
        obs = bar_ledger(self.rt, bar_glyph(self.rt, observation(look, verdict)))  # the run's readings kept either way
        if not bar:  # the map flow's waits (the supplement, adopted 12-07): the bar's name is the walk's and the bell's to judge
            from android.move import map_input_rule
            result, reason, _shape = map_input_rule(obs, self.reader)
            obs = replace(obs, kind=obs.bar_refused or obs.kind)
        else:
            result, reason, _shape = first_frame_rule(
                obs, self.reader,
                map_id, map_unknown_ok=map_unknown_ok, linked=linked_bar(self.rt, map_id),
                recorded=_recorded(self.rt, map_id, map_unknown_ok))
        # the 星忆晶树's toast (move.NOTICE, risk 496; by 无界枢纽 it greets the arrival, 2026-12-10 01:55) is waited
        # through, nothing sent, up to move.NOTICE_WAIT_S from its first frame in a row, as the walker does
        from android.move import NOTICE, NOTICE_STOP, NOTICE_WAIT_S
        if obs.kind == NOTICE:
            since = getattr(self, "_notice", None)
            since = look.at if since is None else since
            self._notice = since
            if look.at - since >= NOTICE_WAIT_S:
                raise Stop(f"{what}{NOTICE_STOP}", [look.frame])
            return "wait"
        self._notice = None
        if result == "stop":
            raise Stop(f"{what}大世界上{reason}", [look.frame])
        # a transition (the HUD not fully exposed) is waited through up to move.HUD_WAIT_S from its first frame in a row
        # (a row: the caller's wait, await_hud or leave, from its first transition frame until any other frame; Codex
        # p7-float-u4-r1 finding 7: no gap rule)
        if obs.kind == TRANSITION:
            since = getattr(self, "_transition", None)
            since = look.at if since is None else since
            self._transition = since
            if look.at - since >= HUD_WAIT_S:
                raise Stop(f"{what}大世界的界面 {HUD_WAIT_S:.0f} 秒没有完整露出", [look.frame])
        else:
            self._transition = None
        return result

    def await_hud(self, what, seconds, destination=None):
        """Wait, without input, for a HUD frame the walker would start on (hud_verdict) after 传送 (``destination``:
        the point's name) or after the bell. On the way: loading frames (nothing recognised, no text: loading_frame)
        up to ``seconds``; frames with nothing recognised but plain text up to UNKNOWN_WAIT; after 传送, up to
        MAP_LINGER, the map and the destination's own panel; HUD frames the walker waits through (an ambient remark,
        the tracker's distance not yet settled). Anything else stops with that frame on first sight: a dialog, a
        popup, another page or panel, a HUD the walker refuses, and text that reads as a prompt (a NARRATION_DENY
        word or an overlay glyph) on a frame with nothing recognised. Returns that HUD Look; None when stopped."""
        start, unknown_since = time.monotonic(), None
        self._transition = self._notice = None
        # dark frames waited on only after 传送 and only until the world first shows (the first HUD frame): the map,
        # the panel's cross-fade and the loading screen come before the fade; any other lit frame is judged as before
        fading = destination is not None
        while not self.rt.stopped:
            look = self.capture()
            if look is None:
                return None
            elapsed = time.monotonic() - start
            dark = fading and look.state == "other" and dark_frame(look.frame)
            if look.state == "hud":
                fading = False
            if look.state != "hud":
                self._transition = None  # a transition row ends on any other frame
            if look.state in ("other", "transition") and self.arrival_notice(look, what):
                pass  # the 星忆晶树's toast over the arrival, the HUD dimmed by its glow (risk 505): waited through
            elif look.state == "hud":  # a place-name banner is world text (Codex p7-float-u4-r1 finding 8)
                if self.hud_verdict(look, what, bar=False) == "ok":
                    return look
            elif look.state in ("map", "panel") and destination is not None and elapsed <= MAP_LINGER:
                # the destination's panel fading with the map, the page title still read (12-10 00:59: a stray 「区」
                # from the scene among its buttons): waited through like the untitled cross-fade below (risk 498)
                if look.state == "panel" and not panel_ok(read_panel(look.recognize), destination) \
                        and not fading_panel(look.recognize, destination):
                    raise Stop(f"{what}出现了别的地点的详情", [look.frame])
            elif look.state == "other" and destination is not None and elapsed <= MAP_LINGER \
                    and fading_panel(look.recognize, destination):
                pass  # 3.0's cross-fade from the map into the destination: waited through, nothing decided on it
            elif dark:
                pass  # 3.0's fade from the loading screen into the world (DARK_MEAN): waited, up to ``seconds``
            elif look.state == "transition":
                kind = transition_text(look.recognize)
                if kind == "prompt":
                    result = look.recognize(SCREEN_TEXT_NODE)
                    self.rt.log(f"{what}的文字（只记在详细日志里）：{json.dumps(_rows(result), ensure_ascii=False)}",
                                detail=True)
                    raise Stop(f"{what}出现了像是要点击或指引的文字", [look.frame])
                if kind == "text":
                    unknown_since = time.monotonic() if unknown_since is None else unknown_since
                    if time.monotonic() - unknown_since >= UNKNOWN_WAIT:
                        raise Stop(f"{what}出现了认不出的画面，等了 {UNKNOWN_WAIT} 秒没有变化", [look.frame])
            elif look.state != "invalid":
                raise Stop(f"{what}出现了不该出现的画面", [look.frame])
            if elapsed >= seconds:
                raise Stop(f"{what} {seconds} 秒内没有回到干净的大世界", [look.frame])
            self.rt.pause(STEP)
        return None

    def arrival_notice(self, look, what) -> bool:
        """``look`` (not the HUD by map_state) is the 星忆晶树's toast by the walker's own rule (move.classify: the
        open world not seen for one of move.NOTICE_SCREENS' reasons, the toast exactly in its place): True, to be
        waited through on the same bound as hud_verdict's (move.NOTICE_WAIT_S from its first frame in a row, then
        Stop). On the device (2026-12-10 03:23, risk 505) the arrival at 无界枢纽 showed the toast with the HUD's duck
        dimmed by its glow: read_screen saw no open world, so hud_verdict's wait never ran and the arrival stopped."""
        from android.move import NOTICE, NOTICE_STOP, NOTICE_WAIT_S, classify
        if classify(look.screen, look.recognize, look.frame).kind != NOTICE:
            self._notice = None
            return False
        since = getattr(self, "_notice", None)
        since = look.at if since is None else since
        self._notice = since
        if look.at - since >= NOTICE_WAIT_S:
            raise Stop(f"{what}{NOTICE_STOP}", [look.frame])
        return True

    # -- the whole teleport --

    def transport(self, checkpoint, entry=None, *, start_region=None):
        """Teleport to ``checkpoint`` (_transport; ``start_region``: see there). A stop (Stop) raised on a frame of the map page (the last frame
        read was the map) closes the map by its own guarded back arrow before it ends (leave, its own rules on fresh
        frames; the orchestrator 12-10 07:5x, after a stop at the hub's icon left the map open) and says so in the
        stop's message. A stop on any other frame (a prompt, a stop screen, a frame in hand that was not read here),
        a user stop or a failed close: nothing more is tapped and the stop reported stays the one that counts."""
        self.last_state = None
        try:
            return self._transport(checkpoint, entry, start_region)
        except Stop as error:
            if stopping(self.rt) or self.last_state != "map":
                raise
            try:
                closed = self.leave(map_unknown_ok=True) is not None
            except Exception as failure:  # the stop being reported stays the one that counts
                self.rt.log(f"停下以后关地图没有成功：{failure}", detail=True)
                closed = False
            if not closed:
                raise
            raise Stop(f"{error}{MAP_CLOSED}", error.frames) from error

    def _transport(self, checkpoint, entry=None, start_region=None):
        """Teleport to ``checkpoint`` (a checkpoints.json record of 星海: name, x, y) from the HUD or from the map page
        of 星海; returns ``(x, y)``, the walker's position hint, once a HUD the walker would start on shows. ``entry``:
        the frame the caller already has of the map (carried, not replaced); without it the first frame captured here
        must be the HUD or the map (anything else stops with it at once). ``start_region``: the region the map showed
        before the caller switched it to 星海 itself (crystal_scan's travel, risk 549), standing for the card read
        here (the far bar's linkage, note_teleport, and the arrival's bound, ARRIVE_CROSS_WAIT); None: the card the
        first map frame here shows. None when the run stopped."""
        name, x, y = checkpoint["name"], float(checkpoint["x"]), float(checkpoint["y"])
        if entry is None:
            entry = self.capture()
            if entry is None:
                return None
            while entry.state == "invalid" and not self.rt.stopped:
                entry = self.capture()
                if entry is None:
                    return None
            if entry.state == "hud":
                # the frame in hand is judged first (route review round 3, finding 4): a HUD the walker refuses (a
                # tracker with 点击继续, a popup, ...) stops with it; the map is not known here (open_map's rule).
                # Before the run has a glyph reference of the quest bar its name is not judged on this one frame:
                # open_map's start burst reads it on three (move.settle_start, with the stored glyph as fallback;
                # Codex p7-float-u4-r1 finding 5); stop screens and blocking structure still stop here.
                self.hud_verdict(entry, f"要传送到「{name}」时", None, map_unknown_ok=True, bar=False)
                entry = self.open_map()
                if entry is None:
                    return None
        if entry.state not in ("map", "menu"):
            raise Stop(f"要传送到「{name}」时画面不是大地图", [entry.frame])
        # the region the map showed before any switch: the run's far quest bar links to 星海 only from another map
        if start_region is None:
            start_region = region_card(entry.recognize) if entry.state == "map" else None
        cross = start_region is not None and start_region != STARSEA
        if not (self.region(STARSEA, entry) and self.zoom()):
            return None
        pose = self.center(name, x, y)
        if pose is None:
            return None
        panel = self.select(name, x, y, pose)
        if panel is None or not self.confirm(name, panel):
            return None
        from android.move import note_teleport
        note_teleport(self.rt, STARSEA_MAP, (x, y), start_region, STARSEA)  # 传送 went out: the linkage, unconfirmed
        try:
            arrived = self.await_hud(f"传送到「{name}」时", ARRIVE_CROSS_WAIT if cross else ARRIVE_WAIT,
                                     destination=name)
        finally:
            from android.move import drop_pending_link  # the linkage is confirmed only inside this arrival wait
            drop_pending_link(self.rt)
        if arrived is None:
            return None
        say(self.rt, f"已传送到「{name}」。")
        return x, y

    def card(self, *, unknown_ok=False) -> Card | None:
        """The 星海 card read the same on two consecutive frames of the map (rung or not rung); a reading that flips
        between the two, or nothing positive within CARD_WAIT, stops with the frame. ``card_day``: the game day of
        that evidence, from the captures' own times (the clock before the first frame's capture was requested and
        after the second's returned, both the same game day, else stop): never the time the reading is used at
        (route review round 3, finding 6)."""
        from account_state import game_day
        start, last, last_before, unknowns, unknown_s = time.monotonic(), None, None, 0, 0.0
        self.card_day = None
        while not self.rt.stopped:
            read_at = time.monotonic()
            before = self.now()
            found = self.map_frame("读取星海地图卡片")
            if found is None:
                return None
            after = self.now()
            _state, _screen, frame, recognize = found
            self.card_frame = frame
            if region_card(recognize) != STARSEA:
                raise Stop("读取地图卡片时地图不是星海", [frame])
            card = card_state(recognize)
            if card.kind == "unknown":  # risk 540: read again on fresh captures; only CARD_UNKNOWN_READS end the read
                unknowns += 1
                if unknowns >= CARD_UNKNOWN_READS:
                    if unknown_ok:
                        return card  # the caller keeps what it read before (crystal_scan's read after a drag)
                    raise Stop(CARD_UNREAD, [frame])
                self.rt.pause(CARD_REREAD_S)
                unknown_s += time.monotonic() - read_at  # its time is not counted against CARD_WAIT
                continue
            if card.kind != "unknown" and last is not None and last.kind != "unknown" and card.kind != last.kind:
                raise Stop("地图卡片上的摇铃状态前后读得不一样", [frame])
            if card.kind != "unknown" and card == last:
                if game_day(last_before) != game_day(after):
                    raise Stop("读地图卡片的两张截图之间跨过了每日 4 点重置，读数不能代表某一天", [frame])
                self.card_day = game_day(after)
                return card
            last, last_before = card, before
            if time.monotonic() - start - unknown_s >= CARD_WAIT:
                raise Stop(CARD_UNREAD, [frame])
            self.rt.pause(STEP)
        return None

    def leave(self, map_id=STARSEA_MAP, *, map_unknown_ok=False):
        """The map page left by its back arrow (one tap: the map with nothing over it on both tap frames, the arrow
        guarded by full OCR boxes). Frames of the map page and loading frames are waited through up to
        pages.LEAVE_PAGE_WAIT; the very first frame that is anything else must be a HUD the walker would start on
        (hud_verdict on ``map_id``, with ``map_unknown_ok``; a transition is waited through, up to move.HUD_WAIT_S in a
        row and CLEAN_HUD_WAIT in all), else it is saved and the task stops. Returns the HUD Look; None when
        the run stopped."""
        def back(look):
            if look.state != "map" or not pages.is_exactly(look.screen, MAP_TITLE):
                return None
            result = look.recognize(actions.BACK_ARROW)
            if not actions._hit(result):
                return None
            guard(look.recognize, actions._box(result), look.frame)
            return {"target": actions._box(result)}
        if not self.send("点地图的返回箭头", back):
            return None
        start, left = time.monotonic(), False
        self._transition = None
        while not self.rt.stopped:
            look = self.capture()
            if look is None:
                return None
            elapsed = time.monotonic() - start
            if look.state != "hud":
                self._transition = None  # a transition row ends on any other frame
            if look.state == "hud":
                left = True
                if self.hud_verdict(look, "离开地图后", map_id, map_unknown_ok=map_unknown_ok, bar=False) == "ok":
                    return look
            elif look.state != "invalid":
                waiting = not left and (look.state == "map" or (
                    look.state == "transition" and transition_text(look.recognize) == "none"))
                if not waiting:
                    raise Stop("点了地图的返回箭头之后没有回到干净的大世界", [look.frame])
            if elapsed >= (CLEAN_HUD_WAIT if left else pages.LEAVE_PAGE_WAIT):
                raise Stop("点了地图的返回箭头之后没有回到干净的大世界", [look.frame])
            self.rt.pause(STEP)
        return None


# Game 3.0's loading screen after 传送 (12-05 23:23, the arrival on 星海): a gameplay tip of one or two lines at the
# bottom left (「牵手后，双方可以共同移动、共享收获的采集物，还可以一起收集未」 [34,608,530,23] over 「收集过的奇想星、宝箱和露珠。」
# [37,632,236,19]), the progress 「16%」 [1189,627,48,26] at the bottom right and a large glyph above it (「2」
# [1190,549,43,61]). The tip's words are not instructions (it holds 采集); recognised by place: every row in one of
# these zones, the percentage present.
# 12-07 12:32 (the arrival on 无界枢纽 from 西西亚城): the UID label read in its slot too (「UID …」 [0,698,89,19]); one
# such row is allowed (loading_screen), its text never logged here.
# x0, y0, x1, y1: a tip row lies inside entirely (12-06 00:24: a tip headed 「旅者」 [34,579,50,31] over its two lines)
LOADING_TIP_ZONE = (20, 570, 660, 670)
LOADING_PERCENT_ZONE = (1150, 600, 1275, 670)
LOADING_PERCENT = re.compile(r"\d{1,3}\s*[%％]")
LOADING_GLYPH_ZONE = (1150, 520, 1275, 625)
LOADING_UID = re.compile(r"(?:UID|LID|D)[\x21-\x2f\x3a-\x7e]\d{3,9}")  # UID_PREFIX, one stray ASCII non-digit
LOADING_GLYPH = re.compile(r"\S|[0-9A-Za-z]{2}")  # one character of any kind, or two letters or digits (12-06: 「2」, 「8」)


# Game 3.0's place-name banner on arriving by 传送 (12-06 00:02, 星梦群屿·主岛: 「星梦群屿·主岛」 [556,141,168,28] over the
# HUD, with 大喵's bell remark under it; gone a few seconds later).
ARRIVAL_BANNER_ZONE = (440, 110, 840, 200)  # x0, y0, x1, y1: the banner row inside, its centre within 40 px of x 640


def place_names() -> frozenset:
    """Every point name of resource/navigation/checkpoints.json (point_name), the names a place-name banner shows."""
    from android.paths import RESOURCE_ROOT
    data = json.loads((RESOURCE_ROOT / "resource" / "navigation" / "checkpoints.json").read_text(encoding="utf-8"))
    return frozenset(point_name(record["name"]) for points in data["maps"].values() for record in points)


def banner_row(box) -> bool:
    """``box`` lies inside ARRIVAL_BANNER_ZONE, centred on the screen (within 40 px of x 640)."""
    x0, y0, x1, y1 = ARRIVAL_BANNER_ZONE
    x, y, w, h = box
    return x0 <= x and y0 <= y and x + w <= x1 and y + h <= y1 and abs(x + w / 2 - 640) <= 40




# 3.0's fade from the loading screen into the world (12-11 16:48, the arrival on 星梦群屿·主岛 after the day's first bell,
# risk 549): a frame almost black (gray mean 11.3, 99th percentile 16; the HUD 167) on which OCR read one stray
# character, so map_state called it "other" and the arrival stopped on first sight. Such a frame shows nothing that
# could be read or tapped: waited through like a loading frame, inside the arrival's own bound, nothing sent, only after
# 传送 and only until the world first shows (the orchestrator 12-11 16:5x; Teleport.await_hud).
DARK_MEAN = 20  # below (strictly)
DARK_P99 = 40  # below (strictly): any bright UI (a dialog, a banner, the HUD's icons) lies above


def dark_frame(frame) -> bool:
    """``frame`` (BGR or gray image) is almost black: gray mean under DARK_MEAN and its 99th percentile under DARK_P99
    (a dialog, a banner or the HUD's own bright icons over it are above). False for anything not an image."""
    if not isinstance(frame, np.ndarray) or frame.size == 0:
        return False
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    return float(gray.mean()) < DARK_MEAN and float(np.percentile(gray, 99)) < DARK_P99


def loading_screen(rows) -> bool:
    """``rows`` ((text, box) of a frame with nothing recognised) are 3.0's loading screen: its percentage or the glyph
    above it in place (at 「0%」 the percentage may not be read: 12-06 00:13, the arrival on 无界枢纽), and every row a
    tip line in the tip zone, the percentage or that short glyph (LOADING_TIP_ZONE's note)."""
    def inside(box, zone):
        return len(box) == 4 and zone[0] <= box[0] and zone[1] <= box[1] and box[0] + box[2] <= zone[2] \
            and box[1] + box[3] <= zone[3]

    def percent(text, box):
        return bool(LOADING_PERCENT.fullmatch(text.strip())) and inside(box, LOADING_PERCENT_ZONE)

    def glyph(text, box):
        return bool(LOADING_GLYPH.fullmatch(text.strip())) and inside(box, LOADING_GLYPH_ZONE)
    def uid(text, box):  # the UID label in its slot (12-07 12:32, the arrival on 无界枢纽 from 西西亚城); on this
        # screen only, one stray non-digit after the prefix too (12-11 16:42, the arrival from 纪念山地: the prefix
        # read with a letter after it, risk 549): LOADING_UID
        from android.account import in_slot
        from android.move import UID_FORM
        text = text.strip()
        return len(box) == 4 and bool(UID_FORM.fullmatch(text) or LOADING_UID.fullmatch(text)) and in_slot(box)
    marks = [(text, box) for text, box in rows if percent(text, box) or glyph(text, box)]
    if not marks or sum(percent(*row) for row in marks) > 1 or sum(uid(*row) for row in rows) > 1:
        return False
    return all(inside(box, LOADING_TIP_ZONE) or (text, box) in marks or uid(text, box) for text, box in rows)


def transition_text(recognize) -> str:
    """What a frame with nothing recognised reads (full-frame OCR): "prompt" (a NARRATION_DENY word or an overlay
    glyph: an instruction or a tap marker), "text" (other text of two or more CJK characters) or "none" (a loading
    frame, loading_frame; 3.0's loading screen with its tip and percentage, loading_screen)."""
    from android.move import NARRATION_DENY, SCREEN_TEXT, TAP_WORDS, _glyph, read_rows
    result = recognize(SCREEN_TEXT)
    if result is None:
        return "text"
    rows = _rows(result)
    if rows and loading_screen(rows):
        return "none"
    # Rows read as the HUD's own text in its form (read_rows' hud_own: the shortcut labels, 心誓, the UID, ...) and the
    # quest bar's rows without a tap word or glyph are not judged: the HUD fading in on arrival (12-07 12:38, risk 409:
    # 「前往…」 on the bar and the label 「任务」 read as prompts). Every other row is, at any score, as before. Nothing
    # is ever decided on such a frame (await_hud waits, then stops).
    sorted_rows = read_rows(result)
    own = {tuple(int(v) for v in box) for box in sorted_rows.hud_own}  # (the tracker's counted rows among them)
    parts = sorted_rows.tracker_raw_boxes or tuple((box,) for _entry, box in sorted_rows.tracker_rows)
    own -= {tuple(int(v) for v in box) for (entry, _box), boxes in zip(sorted_rows.tracker_rows, parts)
            if _glyph(str(entry)) or any(word in str(entry) for word in TAP_WORDS) for box in boxes}
    texts = [text for text, box in rows if tuple(box) not in own]
    if any(_glyph(text) or any(word in text for word in NARRATION_DENY) for text in texts):
        return "prompt"
    return "text" if any(_cjk(text) >= 2 for text in texts) else "none"


def reject(recognize, frame, name) -> Panel:
    """The panel on ``frame`` when it is exactly the panel of ``name``; any other panel stops with that frame."""
    panel = read_panel(recognize)
    if panel_ok(panel, name):
        return panel
    raise Stop(f"点开的不是「{name}」的详情，没有点任何按钮" if panel.title != point_name(name) else
               f"「{name}」的详情上有预期以外的按钮或文字，没有点任何按钮", [frame])

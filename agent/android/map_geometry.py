"""The big map's geometry (refactor stage 5): where a map frame shows the world and how to drag it.

The world map of a navigation map and the masked template match that locates a map frame on it (Pose, WorldMap: score
surfaces, the edge poses by the world map's no-data area, the view rendered at a pose, the residual against bare
terrain), the texture of a view, whether a located view agrees with a predicted one, blank terrain at a point, and
the drag that brings a point toward the target (plan_drag), the trusted pose of a frame and its view near a
located one (whole_map_pose, window_pose, view_near: the reading halves of Teleport.located / view_of), where a
checkpoint's pillar icon should be (pillar_expected, pillar_window). Measuring and planning only: no input, no
clock, no recognition node, no task; imports no android module. The caller passes the resource directory
(WorldMap). Every decision to send a tap or a drag, and the two-frame contract (Teleport.send), stay in
android.teleport, which re-exports every name here (the same objects)."""
from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np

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
# ---- drags (plan_drag, agrees) ----
DRAG_ZONE = (260, 140, 940, 470)  # both ends of every drag (x0, y0, x1, y1)
TARGET_POINT = (600, 300)
DRAG_MAX = (560, 300)
DRAG_MIN = 60
DRAG_STEP = 20  # the grid of candidate drag starts
DRAG_TOLERANCE = 40  # px between the expected and the observed map shift after a drag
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


# ---- the located view and the pillar (lifted from android.teleport, lead 123) ----
POSE_TOLERANCE = 8  # px between the deciding frame's and the confirming frame's located views
PILLAR_ABOVE_U = 4.7  # world px from a checkpoint up to its icon's centre (survey: 4.6 at max zoom, 4.7 by default)
PILLAR_WINDOW = (40, 55, 80, 90)  # search window: left/up from the expected icon centre, width, height


def whole_map_pose(world, frame, expected=None, scale=MAX_ZOOM_SCALE):
    """The whole-map match of ``frame`` on ``world`` (a WorldMap) when it is trusted by its margin or, given
    ``expected`` (the pose the run's own last located view predicts for this frame), agrees with it; else None.
    ``scale``: the zoom level's (world px per screen px; ``expected``'s when given). The first half of
    Teleport.located."""
    pose = world.locate(frame, expected.scale if expected is not None else scale)
    if pose.trusted or (expected is not None and agrees(pose, expected)):
        return pose
    return None


def window_pose(world, frame, expected):
    """The predicted view ``expected`` matched in its window on ``world`` (the whole-map best fell on a look-alike)
    when it scores at least its prior_min, else None. The second half of Teleport.located."""
    near = world.locate_near(frame, expected, DRAG_TOLERANCE * expected.scale)
    if near.score >= expected.prior_min:
        return near
    return None


def view_near(world, frame, pose):
    """``frame``'s view on ``world`` when it shows ``pose``'s within POSE_TOLERANCE screen px, else None: the best
    masked match within DRAG_TOLERANCE of ``pose`` scoring at least its prior_min (Teleport.view_of keeps it per
    frame)."""
    near = world.locate_near(frame, pose, DRAG_TOLERANCE * pose.scale)
    found = near if near.score >= pose.prior_min \
        and math.hypot(near.x - pose.x, near.y - pose.y) / pose.scale <= POSE_TOLERANCE else None
    return found


def pillar_expected(pose: Pose, x, y):
    """Where the pillar icon of the checkpoint at world (x, y) should be on a frame at ``pose``."""
    sx, sy = pose.to_screen(x, y)
    return sx, sy - PILLAR_ABOVE_U / pose.scale


def pillar_window(expected):
    left, up, w, h = PILLAR_WINDOW
    x, y = int(round(expected[0])) - left, int(round(expected[1])) - up
    x, y = max(0, min(1280 - w, x)), max(0, min(720 - h, y))
    return [x, y, w, h]

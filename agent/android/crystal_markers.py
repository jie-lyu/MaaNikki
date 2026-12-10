"""The crystals task's marker reading and route choice on the phone (walking lead 41; the plan and the orchestrator's
decisions in docs/android-support-plan.md «走路线：第三十六任», the facts of its session (b)). Pure functions and one
state object (Choice); the device flow that feeds them is android.crystal_scan's scan=choose.

What the bell shows on the map (upstream agent/daily/starsea.py, Starsea.boxes / crystal_markers / locate_crystals;
the Android process may not import agent.daily.*, so the parts used are copied here and marked):
- every route marker, and every edge indicator pointing at a marker off the screen, carries the star artwork
  T_UI_map_img_icon_star_02 (matched at 2/3 scale with its alpha mask, TM_CCOEFF_NORMED);
- an edge indicator is the star inside a dark round badge with an arrow, drawn at the screen's edge
  (upstream crystal_border) and recognised by the annulus template crystal_edge_ring (>= 0.6). On the phone it is
  never tapped (the orchestrator, 12-07 14:3x): its direction only steers the drags.
- a marker's map coordinates: the located map pose (android.teleport.Pose) plus its offset from the screen centre.

Fitted on the phone (session (b), 12-07 14:31, 28 frames of the map at the hub's view at the maximum zoom, two edge
indicators and nothing else; lead 41's tools .build/tools/l41/scales.py and choice_frames.py):
- scale: the indicators peak at 0.633-0.70 of the template (0.903 / 0.708), 2/3 gives 0.894 / 0.654: kept at 2/3;
- threshold: upstream's 0.75 caught one of the two indicators; the best score anywhere else on the 28 frames was 0.514
  (and the card's own 星之魄 / 星光结晶 icons ~0.52, inside the card's zone anyway): STAR_MIN 0.6. No real marker on the
  screen has been seen on the phone yet (risk 475): the threshold for those rests on the same artwork;
- ring: 0.929 / 0.812 on the two indicators.

Markers fade 12.2-12.9 s after the bell's lift even with the map open (session (b)); the map's first frame came 4.5 s
after the lift: about 7.6 s to read. A frame counts for markers (and for the area it shows having been looked at)
only when its capture ended before VISIBLE_S after the lift.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

import cv2
import numpy as np

STAR_TEMPLATE = ("image", "game", "ui", "T_UI_map_img_icon_star_02.png")
RING_TEMPLATE = ("image", "nikki", "common", "crystal_edge_ring.png")
STAR_SCALE = 2 / 3
STAR_ROI = (20, 80, 1240, 620)  # upstream Starsea.boxes
STAR_MIN = 0.6
STAR_COUNT = 8  # upstream: at most 8 boxes looked at
RING_MIN = 0.6  # upstream crystal_markers
RING_PATCH = 30  # px around a box's centre the ring is looked for (upstream)
# Upstream crystal_border: a box whose centre lies this close to an edge may be an edge indicator.
BORDER = (80, 140, 1200, 655)  # x <= 80, y <= 140, x >= 1200, y >= 655
# The map page's fixed controls on the phone (session (b)'s frames, the map survey): a hit whose centre lies in one is
# the control's own artwork (the card's counter icons score ~0.52) or something it covers; it is neither a marker nor
# an indicator. The card's right edge stops short of the indicator column (indicators are drawn over its corner).
FIXED_ZONES = (
    (0, 0, 210, 95),  # back arrow and the title 地图
    (1060, 0, 1260, 64),  # stamina 「n/350 +」
    (975, 64, 1196, 302),  # the region card (rung: three counters and 星忆晶树寻回中 ⓘ, to y ~294)
    (0, 548, 392, 720),  # the round buttons and the zoom bar
    (1040, 618, 1250, 700),  # 标记点筛选
)
# The map's zoom levels on 星海 (walking lead 50, scan=zoom on the device 12-10 02:46; scales fitted offline on its
# frames with the masked match): the zoom bar's orange segment ends at x 320 (the maximum, 0.466 world px per screen px,
# MAX_ZOOM_SCALE), 235 (0.676) and 148 (1.056); the map keeps its zoom between openings. The scan reads markers at the
# lowest level. The map opens centred on the character (at the hub the western edge holds it at (875.8, 1018.0)) and
# does not keep a dragged view between openings (03:02), so the scan stands where one view shows the routes:
# SCAN_POINT. Centred there, the whole frame spans about x 760-2110, y 615-1375, every route's extent (x 804-1676,
# y 697-1271) included, so no marker lies off the screen and the edge band is not used (classify band=False, ZOOMED_BOX):
# the share of each route's points inside ZOOMED_BOX and outside the fixed controls (lead 50's offline count) is 100 %
# for routes 1, 2, 3, 5, 6, 7, 8 and 67 % for route 4 (its northern end lies under y 100). The other 星海 teleport points
# show less (无界枢纽: routes 1 and 6 0 %; 繁星之滨: routes 1 and 2 0 %; 晶簇之谷: route 1 0 %; 海滩: routes 2, 4, 8 0 %).
SCAN_ZOOM_RIGHT = 148
SCAN_SCALE = 1.056
ZOOM_RIGHT_TOLERANCE = 8  # px: the levels' right ends lie 85+ px apart
SCAN_OUT_TAPS = 2  # "−" taps from the maximum to SCAN_ZOOM_RIGHT
SCAN_POINT = "星梦群屿·主岛"  # the teleport point the zoomed scan rings at (the orchestrator 12-10 03:1x)
# Where a star hit counts at the scan level: STAR_ROI less half the star template (40 px at STAR_SCALE) on each side.
ZOOMED_BOX = (40, 100, 1240, 680)
SCAN_CENTRE = (1400.0, 940.0)  # scan=view's dragged view (dev only): the centre whose frame sees the most of every route
SCAN_CENTRE_PX = 60  # the view counts as prepared when SCAN_CENTRE lies this close to the screen centre on each axis
# The upstream route views (CRYSTAL_VIEWS, map coordinates): together they show every route's markers.
VIEWS = ((1164.5, 767.0), (1530.0, 1080.0), (839.5, 1000.0))
ROUTE_ORDER = (3, 5, 6, 2, 4, 1, 7, 8)  # upstream CRYSTAL_ROUTE_ORDER: the fixed tie order
DUPLICATE_RADIUS = 6.0  # upstream CRYSTAL_DUPLICATE_RADIUS (map units)
SELECT_MAX = 25.0  # upstream: the chosen route's worst marker distance must be under this
# A walked route covers a marker within this distance of its path (the orchestrator's 3 units of 12-10 09:5x: the
# choice has no marker-to-route covering number of its own, SELECT_MAX is the acceptance of the nearest route; 12-10's
# three markers lay 0.07-1.37 u from route 3).
COVER_U = 3.0
MAX_MARKERS = 3  # 星之魄 n/3: never more markers than this (upstream raises)
VISIBLE_S = 12.0  # after the lift: markers counted only on frames captured before (fade 12.2-12.9 s, risk 464)
# Where a frame shows the map well enough to count as looked at: inside the border band and outside fixed controls.
SEEN_BOX = (BORDER[0], BORDER[1], BORDER[2], BORDER[3])
# Drags of the scan (map page): both ends inside the free area (the screen inside the border band, outside the fixed
# controls and their margins), on blank terrain (android.teleport.blank_at on the residual), and at least
# DRAG_CLEAR px from every star hit (a marker or an indicator under a contact could open its panel).
SCAN_DRAG_ZONE = (110, 150, 1170, 640)
SCAN_DRAG_KEEP_OUT = (
    (950, 40, 1280, 330),  # the card and the indicator column beside it, with a margin
    (0, 520, 420, 720),  # round buttons and zoom bar
    (1010, 590, 1280, 720),  # 标记点筛选
)
SCAN_DRAG_MAX = (760.0, 420.0)  # px per axis (the teleport's verified drags are up to 560 x 300; see risk 476)
SCAN_DRAG_MIN = 120.0
DRAG_CLEAR = 60.0
DRAG_GRID = 20


def _in(point, box) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def centre(box):
    return box[0] + box[2] / 2, box[1] + box[3] / 2


# ---- templates ----

@dataclass(frozen=True)
class Template:
    image: np.ndarray
    mask: np.ndarray | None


def load_template(path, scale=1.0) -> Template:
    """The BGR artwork and its alpha mask (> 128), resized by ``scale`` (as upstream vision.prepared_template)."""
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED) if data.size else None
    if image is None:
        raise ValueError("结晶标记的模板图片无法读取。")
    mask = None
    if image.ndim == 3 and image.shape[2] == 4:
        mask = (image[:, :, 3] > 128).astype(np.uint8) * 255
        image = image[:, :, :3]
    if scale != 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        if mask is not None:
            mask = cv2.resize(mask, (image.shape[1], image.shape[0]), interpolation=cv2.INTER_NEAREST)
    return Template(np.ascontiguousarray(image), mask)


def templates(resource=None) -> tuple[Template, Template]:
    """(star at STAR_SCALE, ring) from the resource folder (android.paths: RESOURCE_ROOT/resource)."""
    if resource is None:
        from android.paths import RESOURCE_ROOT
        resource = RESOURCE_ROOT / "resource"
    return (load_template(resource.joinpath(*STAR_TEMPLATE), STAR_SCALE),
            load_template(resource.joinpath(*RING_TEMPLATE)))


def _rates(image, template: Template):
    rates = cv2.matchTemplate(image, template.image, cv2.TM_CCOEFF_NORMED, mask=template.mask)
    return np.nan_to_num(rates, copy=False, nan=-1, posinf=-1, neginf=-1)


# ---- one frame ----

@dataclass(frozen=True)
class Hit:
    """One star-artwork match: its box (x, y, w, h), score, the ring's score around it and what it is taken for:
    "marker" (inside the border band), "edge" (an edge indicator: in the band with the ring), "uncertain" (in the band
    without the ring: neither, upstream's ambiguous border glyph), "fixed" (on a fixed control: ignored)."""
    box: tuple
    score: float
    ring: float | None
    kind: str

    @property
    def centre(self):
        return centre(self.box)

    def log(self) -> dict:
        return {"box": list(self.box), "score": round(self.score, 3),
                "ring": None if self.ring is None else round(self.ring, 3), "kind": self.kind}


def star_hits(frame, star: Template, *, threshold=STAR_MIN, count=STAR_COUNT):
    """``[(box, score)]``: the best matches of the star in STAR_ROI at or above ``threshold``, strongest first, each
    suppressing the matches overlapping it by more than half (upstream asset_boxes)."""
    x, y, w, h = STAR_ROI
    target = frame[y:y + h, x:x + w]
    th, tw = star.image.shape[:2]
    if target.shape[0] < th or target.shape[1] < tw:
        return []
    rates = _rates(target, star)
    found = []
    for _ in range(count):
        _, score, _, (px, py) = cv2.minMaxLoc(rates)
        if score < threshold:
            break
        found.append(((x + px, y + py, tw, th), float(score)))
        top, left = max(0, py - th), max(0, px - tw)
        bottom, right = min(rates.shape[0], py + th + 1), min(rates.shape[1], px + tw + 1)
        yy, xx = np.indices((bottom - top, right - left))
        overlap = np.maximum(0, tw - np.abs(xx + left - px)) * np.maximum(0, th - np.abs(yy + top - py))
        rates[top:bottom, left:right][overlap > tw * th * .5] = -1
    return found


def ring_score(frame, box, ring: Template):
    """The ring's best score within RING_PATCH px of the box's centre (upstream crystal_markers); None when the patch
    is smaller than the ring (at the frame's edge) or nothing varies."""
    cx, cy = (round(v) for v in centre(box))
    r = RING_PATCH
    patch = frame[max(0, cy - r):cy + r, max(0, cx - r):cx + r]
    if patch.shape[0] < ring.image.shape[0] or patch.shape[1] < ring.image.shape[1]:
        return None
    _, score, _, _ = cv2.minMaxLoc(_rates(patch, ring))
    return float(score) if math.isfinite(score) else None


def in_border(point) -> bool:
    x, y = point
    return x <= BORDER[0] or y <= BORDER[1] or x >= BORDER[2] or y >= BORDER[3]


def fixed(point) -> bool:
    return any(_in(point, zone) for zone in FIXED_ZONES)


def classify(frame, star: Template, ring: Template, *, threshold=STAR_MIN, band=True):
    """Every star hit of ``frame`` as a Hit (see Hit.kind). ``band`` False (the zoomed scan, whose view holds every
    route: no marker off the screen): a hit in the border band is an edge indicator by the ring as before, else a
    marker (not "uncertain")."""
    hits = []
    for box, score in star_hits(frame, star, threshold=threshold):
        point = centre(box)
        if fixed(point):
            hits.append(Hit(box, score, None, "fixed"))
        elif not in_border(point):
            hits.append(Hit(box, score, None, "marker"))
        else:
            value = ring_score(frame, box, ring)
            ringed = value is not None and value >= RING_MIN
            hits.append(Hit(box, score, value, "edge" if ringed else "uncertain" if band else "marker"))
    return hits


# ---- map coordinates ----

def marker_location(pose, box):
    """Upstream marker_location for one box: the pose's point under the screen centre plus the box centre's offset
    times the pose's scale (map units per screen px)."""
    x, y = centre(box)
    return pose.x + (x - 640) * pose.scale, pose.y + (y - 360) * pose.scale


def merge_locations(known, locations) -> int:
    """Upstream merge_crystal_locations: one-to-one association within DUPLICATE_RADIUS, the rest appended to ``known``;
    returns how many were new."""
    pairs = sorted((math.dist(a, b), i, j) for i, a in enumerate(known) for j, b in enumerate(locations))
    used_known, used_new = set(), set()
    for distance, i, j in pairs:
        if distance <= DUPLICATE_RADIUS and i not in used_known and j not in used_new:
            used_known.add(i)
            used_new.add(j)
    new = [location for j, location in enumerate(locations) if j not in used_new]
    known.extend(new)
    return len(new)


def seen_box(pose):
    """The map rectangle (x0, y0, x1, y1) a frame at ``pose`` shows inside the border band."""
    x0, y0, x1, y1 = SEEN_BOX
    return (pose.x + (x0 - 640) * pose.scale, pose.y + (y0 - 360) * pose.scale,
            pose.x + (x1 - 640) * pose.scale, pose.y + (y1 - 360) * pose.scale)


def seen_at(pose, point, band=True) -> bool:
    """``point`` (map) lies where a frame at ``pose`` shows the map: inside the border band (``band`` False: inside
    ZOOMED_BOX), outside fixed controls."""
    sx, sy = pose.to_screen(*point)
    return _in((sx, sy), SEEN_BOX if band else ZOOMED_BOX) and not fixed((sx, sy))


# ---- routes ----

def route_points(route):
    """The route's points as navigation.geometry wants them (a teleport breaks the polyline)."""
    return list(route.points)


class _XY:  # what navigation.geometry.segment_distance expects: .x and .y
    __slots__ = ("x", "y")

    def __init__(self, xy):
        self.x, self.y = float(xy[0]), float(xy[1])


def route_distance(location, points) -> float:
    """Upstream navigation.geometry.route_distance (copied: the Android code imports only segment_distance from it):
    the least distance from ``location`` to the route's polyline, a teleport breaking it."""
    from navigation.geometry import segment_distance
    point = _XY(location)
    return min((segment_distance(point, points[max(0, i - 1)] if end.action != "teleport" else end, end)
                for i, end in enumerate(points)), default=math.inf)


def select_route(locations, routes, walked=()):
    """Upstream select_crystal_route_by_path: per route the worst and mean distance of the markers to its path; the
    route with the smallest worst distance (then mean, then the fixed order) is chosen when that is under SELECT_MAX.
    ``routes``: [(number, route)] in ROUTE_ORDER. With ``walked`` (the route numbers the task walks): when the
    upstream choice is not among them but a walked route has every marker within COVER_U of its path, that route is
    chosen instead (the orchestrator 12-10 09:5x; routes 5 and 6 share ~80 % of their paths). Returns (chosen or None,
    candidates)."""
    candidates = []
    for number, route in routes:
        distances = [route_distance(location, route.points) for location in locations]
        candidates.append({"route": number, "distance": max(distances), "mean_distance": sum(distances) / len(distances),
                           "marker_distances": distances})
    candidates.sort(key=lambda item: (item["distance"], item["mean_distance"]))
    chosen = candidates[0] if candidates and candidates[0]["distance"] < SELECT_MAX else None
    if chosen is not None and walked and chosen["route"] not in walked:
        chosen = next((c for c in candidates if c["route"] in walked and c["distance"] <= COVER_U), chosen)
    return chosen, candidates


def on_walked(locations, routes, walked) -> int:
    """How many of ``locations`` lie within COVER_U of a walked route's path (data for a later decision on partial
    collection; nothing walks them partially)."""
    paths = [route.points for number, route in routes if number in walked]
    return sum(1 for location in locations if any(route_distance(location, path) <= COVER_U for path in paths))


def load_routes(resource=None):
    """[(number, route)] of the eight crystal routes in ROUTE_ORDER; raises NavigationError when one cannot be read."""
    from navigation.models import NavigationError, load_route
    if resource is None:
        from android.paths import RESOURCE_ROOT
        resource = RESOURCE_ROOT / "resource"
    routes = []
    for number in ROUTE_ORDER:
        route = load_route(resource, f"xinghai_crystal_{number}")
        if route is None:
            raise NavigationError("星光结晶的路线读不出来。")
        routes.append((number, route))
    return routes


def float_refusal(route) -> str | None:
    """The walker's whole-route float check (android.move.float_plan) for ``route``: None when every float fits."""
    from android.move import float_plan, route_goals
    return float_plan(route_goals(route))


# ---- where to look next ----

def bearing(vector) -> float:
    """Screen degrees of a screen vector: 0 right, 90 down."""
    return math.degrees(math.atan2(vector[1], vector[0])) % 360


def _angle(a, b) -> float:
    return abs((a - b + 180) % 360 - 180)


VIEW_CONE_DEG = 35.0  # an indicator steers toward a view whose bearing lies this close to its own


def steer(pose, edges, served):
    """The view (index into VIEWS) the next drags go toward: among the views not in ``served`` and not the one shown
    (within 30 screen px), the one most edge indicators point at (each indicator votes for the view whose bearing
    from the screen centre lies nearest its own, when within VIEW_CONE_DEG; ties: VIEWS order); with no indicator
    pointing at any, the first such view; None when none is left."""
    left = [index for index in range(len(VIEWS)) if index not in served
            and math.hypot(*(v - c for v, c in zip(pose.to_screen(*VIEWS[index]), (640, 360)))) > 30]
    if not left:
        return None
    views = {}
    for index in left:
        sx, sy = pose.to_screen(*VIEWS[index])
        views[index] = bearing((sx - 640, sy - 360))
    votes = dict.fromkeys(left, 0)
    for hit in edges:
        angle = bearing((hit.centre[0] - 640, hit.centre[1] - 360))
        nearest = min(left, key=lambda index: _angle(views[index], angle))
        if _angle(views[nearest], angle) <= VIEW_CONE_DEG:
            votes[nearest] += 1
    return max(left, key=lambda index: (votes[index], -left.index(index)))


def plan_drag(residual, pose, target, hits):
    """``(begin, end)`` of a drag moving the map point ``target`` (map) toward the screen centre: the vector capped
    at SCAN_DRAG_MAX per axis; both ends in SCAN_DRAG_ZONE, outside SCAN_DRAG_KEEP_OUT, on blank terrain
    (blank) and at least DRAG_CLEAR px from every star hit; the pair whose middle lies
    nearest the screen centre; shortened step by step when no pair fits; None when none of SCAN_DRAG_MIN does."""
    sx, sy = pose.to_screen(*target)
    dx, dy = 640 - sx, 360 - sy
    factor = min(1.0, SCAN_DRAG_MAX[0] / max(abs(dx), 1e-6), SCAN_DRAG_MAX[1] / max(abs(dy), 1e-6))
    dx, dy = dx * factor, dy * factor
    points = [hit.centre for hit in hits]
    x0, y0, x1, y1 = SCAN_DRAG_ZONE

    def free(point) -> bool:
        if not _in(point, SCAN_DRAG_ZONE) or any(_in(point, box) for box in SCAN_DRAG_KEEP_OUT):
            return False
        if any(math.dist(point, other) < DRAG_CLEAR for other in points):
            return False
        return blank(residual, point)
    for shrink in (1.0, .8, .6, .45, .3):
        vx, vy = round(dx * shrink), round(dy * shrink)
        if math.hypot(vx, vy) < SCAN_DRAG_MIN:
            break
        best = None
        for bx in range(x0, x1 + 1, DRAG_GRID):
            for by in range(y0, y1 + 1, DRAG_GRID):
                end = (bx + vx, by + vy)
                if not free((bx, by)) or not free(end):
                    continue
                cost = math.hypot(bx + vx / 2 - 640, by + vy / 2 - 360)
                if best is None or cost < best[0]:
                    best = (cost, (bx, by), end)
        if best is not None:
            return best[1], best[2]
    return None


def blank(residual, point) -> bool:
    """Bare terrain within the teleport's BLANK_RADIUS of ``point`` (android.teleport.blank_at without its zone)."""
    from android.teleport import BLANK_MAX, BLANK_RADIUS
    x, y = int(round(point[0])), int(round(point[1]))
    r = BLANK_RADIUS
    if x - r < 0 or y - r < 0 or x + r >= residual.shape[1] or y + r >= residual.shape[0]:
        return False
    return float(residual[y - r:y + r + 1, x - r:x + r + 1].max()) <= BLANK_MAX


# ---- the state of one choice ----

ALREADY, SELECTED, PARTIAL, NOTHING, INCOMPLETE = "already", "selected", "partial", "nothing", "incomplete"


@dataclass
class Choice:
    """Everything the bells of one run have shown: the markers' map coordinates (merged across frames and bells),
    the route points seen on frames while markers were visible, the views each bell went toward, the edge
    indicators of the last frame. ``remaining``: 3 minus 星之魄 on the rung card (None until read)."""
    routes: list
    remaining: int | None = None
    locations: list = field(default_factory=list)
    seen: dict = field(default_factory=dict)  # route number -> set of point indexes seen
    served: set = field(default_factory=set)  # view indexes a bell went toward
    shown: set = field(default_factory=set)  # view indexes a counted frame showed near its centre
    edges_at_open: list = field(default_factory=list)  # the edge indicators where the last bell's map opened
    edges: list = field(default_factory=list)  # the edge indicators of the last counted frame
    frames: int = 0
    max_markers: int = 0
    band: bool = True  # False: the zoomed scan (classify's and seen_at's band)
    walked: tuple = ()  # the route numbers the task walks (select_route prefers one that covers every marker)

    def add(self, pose, hits) -> dict:
        """One counted frame (captured while markers were visible, at a located pose): its markers merged, the route
        points it shows marked seen. Returns the frame's record; raises ValueError when more markers are known than
        MAX_MARKERS or than ``remaining`` (a conflict: the card and the map disagree)."""
        markers = [hit for hit in hits if hit.kind == "marker"]
        locations = [marker_location(pose, hit.box) for hit in markers]
        new = merge_locations(self.locations, locations)
        self.frames += 1
        self.max_markers = max(self.max_markers, len(markers))
        self.edges = [hit for hit in hits if hit.kind == "edge"]
        for number, route in self.routes:
            seen = self.seen.setdefault(number, set())
            for index, point in enumerate(route.points):
                if index not in seen and seen_at(pose, (point.x, point.y), self.band):
                    seen.add(index)
        limit = MAX_MARKERS if self.remaining is None else self.remaining
        if len(self.locations) > limit:
            raise ValueError(f"地图上认出的结晶标记（{len(self.locations)} 个）比应有的多（最多 {limit} 个）")
        return {"pose": pose.log(), "hits": [hit.log() for hit in hits],
                "locations": [[round(v, 1) for v in p] for p in locations], "new": new,
                "known": [[round(v, 1) for v in p] for p in self.locations]}

    def unseen_centre(self):
        """The mean map position of the route points no counted frame showed, None when every point was seen."""
        left = [(point.x, point.y) for number, route in self.routes for index, point in enumerate(route.points)
                if index not in self.seen.get(number, ())]
        if not left:
            return None
        return sum(x for x, _y in left) / len(left), sum(y for _x, y in left) / len(left)

    def covered(self) -> bool:
        """Every point of every route seen on a counted frame."""
        return all(len(self.seen.get(number, ())) == len(route.points) for number, route in self.routes)

    def complete(self) -> bool:
        target = MAX_MARKERS if self.remaining is None else self.remaining
        return bool(self.locations) and len(self.locations) == target

    def outcome(self):
        """(kind, chosen, candidates): ALREADY (星之魄 3/3), SELECTED (all markers, a route under SELECT_MAX), PARTIAL
        (fewer markers than remaining, at least two, a route under SELECT_MAX: upstream's fallback), NOTHING (no
        marker while every route point was seen), INCOMPLETE (anything else: no route)."""
        if self.remaining == 0:
            return ALREADY, None, []
        if not self.locations:
            return (NOTHING if self.covered() else INCOMPLETE), None, []
        chosen, candidates = select_route(self.locations, self.routes, self.walked)
        if self.complete():
            return (SELECTED if chosen else INCOMPLETE), chosen, candidates
        if len(self.locations) >= 2 and chosen is not None:
            return PARTIAL, chosen, candidates
        return INCOMPLETE, None, candidates

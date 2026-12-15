"""Android: position and camera heading from the phone HUD's minimap (phase E movement).

The phone minimap is a soft-edged disc about 1.25x the PC's. The frame is scaled about the phone pivot so the disc
lands on the PC pivot and radius (navigation.models.MINIMAP_CENTER / MINIMAP_RADIUS), and the shared
navigation.vision.Locator then runs unchanged: map correlation for the position, the minimap's camera cone
(navigation.camera) for the camera yaw. Only the matched ring is narrowed (MASK), to keep the soft rim and the HUD icons
that sit on it out of the correlation; the cone keeps the full PC geometry.

Numbers (offline sweep over saved device frames, .build/android/minimap-offline: refine.json, summary.json; device
measurements, .build/android/phase-e-measure): pivot (159.6, 110.8) and phone radius 83.25 (scale 0.801) maximise the
match score; mask 0.85; scores 0.68-0.82 with a position hint, static spread 0.03 map units. Without a hint the coarse
search found the right place on only 9 of 57 frames, so this module never searches without one (MinimapReader.fix needs
a hint) and callers refuse to start without a caller-supplied first position.

Cost: building the Locator loads the whole map image (about 0.45 s for miraland); one match is about 10 ms. Build one
MinimapReader per walk and keep it: that, not the search radius, is the speed win (the Locator's window is never
smaller than about +-45 map units around the hint, bounded by the sampled patch, whatever ``search_radius`` says).

Along a featureless shore the match tells where the character is across the shore line but not along it (walking
lead 48, route 2 points 37-42 on 星海, the walks of 12-10 00:36 and 00:38): the score surface is a ridge 10-31 u long
and about 4 u wide within RIDGE_DELTA of its top, and the full-ring (luma) top slid 5-13 u along it while the outside-
cone match stayed with the commanded steps (along-step -0.4..+1.4 u on all twelve beach steps). A reading on such a
ridge is never reliable by itself (Fix.ridge; callers that only check ``reliable`` stop there): it carries the outside-
cone top as Fix.ridge_candidate, which only the walker, holding a prediction from its last trusted fix and the step
just made, may accept (move.Walker._fix_on).

Not here: recognising a moved minimap. The player can rearrange the HUD; this reader only checks that the cyan player
chevron sits at the default pivot (chevron_at_pivot) and the walk refuses when it does not.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

import cv2
import numpy as np

from navigation.camera import camera_heading
from navigation.frames import minimap_sample
from navigation.matching import correlation_rates
from navigation.models import MINIMAP_CENTER, MINIMAP_RADIUS, NavigationError, maps
from navigation.vision import Locator

CENTER = (159.6, 110.8)  # the minimap pivot on the 1280x720 phone frame (pixel-edge coordinates, as the PC constants)
RADIUS = 83.25  # the phone radius that corresponds to the PC's MINIMAP_RADIUS
MASK = 0.85  # the matched ring's radius, as a fraction of the PC radius
SCORE_FLOOR = 0.55  # every map, also those whose catalog entry has no floor (miraland: a wrong 0.38 peak is "reliable")
CHEVRON_SEARCH = 22  # pixels around CENTER searched for the cyan chevron
CHEVRON_TOLERANCE = 4.0  # its centroid must lie this close to CENTER (rotating it moves the centroid ~1-2 px)
CHEVRON_MIN_AREA = 30
CHEVRON_OPENING = 3  # the square kernel of the account gate's opened reading (chevron_at_pivot(opened=True), risk 734)
# The ridge test (module docstring): the candidates within RIDGE_DELTA of a surface's top, their long axis (4 sigma)
# at least RIDGE_LONG_U and RIDGE_ASPECT times the short one. On the saved frames: the ridge readings 10.4-31.2 u long,
# all others (route 2 points 32-36, open ground) at most 4.0 u.
RIDGE_DELTA = 0.01
RIDGE_LONG_U = 8.0
RIDGE_ASPECT = 2.5
RIDGE_CANDIDATE_SCORE = 0.65  # the outside-cone top's own floor (upstream's cone_floor, navigation.vision)
# The surfaces are recomputed as navigation.vision.Locator.locate builds them (its window, ring and outside-cone masks);
# RealFrameTests check that their tops land on the locator's own candidates.
CONE_RING = (16, 96)
CONE_HALF_ANGLE = 55
FULL_RING_INNER = 13


@dataclass(frozen=True)
class Fix:
    """One minimap reading: map position, match score, camera yaw (degrees, 0 = map up, clockwise; None when the
    cone could not be read confidently) and whether the position passed the trust checks (SCORE_FLOOR included)."""
    x: float
    y: float
    score: float
    heading: float | None
    heading_confidence: float
    reliable: bool
    method: str = ""  # the position match used (logged as position_method)
    candidate: tuple[float, float] | None = None
    heading_strength: float | None = None  # the selected view-cone candidate's signal strength (this reading's)
    heading_runner_up: tuple[float, float] | None = None  # (yaw, strength) of the strongest other cone candidate
    ridge: tuple[float, float, float] | None = None  # (long u, short u, axis bearing): position along it untold
    ridge_candidate: tuple[float, float, float] | None = None  # (x, y, score): the outside-cone top on a ridge

    def log(self) -> dict:
        return {"x": round(self.x, 2), "y": round(self.y, 2), "score": round(self.score, 3),
                "heading": None if self.heading is None else round(self.heading, 1),
                "heading_confidence": round(self.heading_confidence, 2),
                "heading_strength": None if self.heading_strength is None else round(self.heading_strength, 1),
                "heading_runner_up": None if self.heading_runner_up is None else
                [round(self.heading_runner_up[0], 1), round(self.heading_runner_up[1], 1)],
                "reliable": self.reliable, "position_method": self.method,
                **({} if self.ridge is None else {"ridge": [round(v, 1) for v in self.ridge]}),
                **({} if self.ridge_candidate is None else
                   {"ridge_candidate": [round(v, 3 if i == 2 else 2) for i, v in enumerate(self.ridge_candidate)]})}


def cone_candidates(diagnostics) -> tuple[float | None, tuple[float, float] | None]:
    """(selected strength, (yaw, strength) of the strongest other candidate) from one camera_heading call's
    diagnostics; None where there is none."""
    candidates = [c for c in (diagnostics or {}).get("candidates") or () if isinstance(c, dict)]
    selected = (diagnostics or {}).get("selected")
    strength = float(selected["strength"]) if isinstance(selected, dict) and "strength" in selected else None
    others = [c for c in candidates if c is not selected]
    runner = max(others, key=lambda c: float(c["strength"])) if others else None
    return strength, None if runner is None else (float(runner["heading"]), float(runner["strength"]))


def plateau(rates, delta=RIDGE_DELTA):
    """(long u, short u, axis bearing in [0, 180)) of the candidates within ``delta`` of ``rates``' top (4 sigma of
    their spread; one map pixel is one map unit); None without valid candidates."""
    valid = np.isfinite(rates) & (rates > -1)
    if not valid.any():
        return None
    top = float(rates[valid].max())
    points = np.argwhere(valid & (rates >= top - delta)).astype(np.float64)
    if len(points) < 2:
        return 0.0, 0.0, 0.0
    spread, axes = np.linalg.eigh(np.cov((points - points.mean(0)).T))
    dy, dx = axes[:, 1]
    return (4 * math.sqrt(max(float(spread[1]), 0.0)), 4 * math.sqrt(max(float(spread[0]), 0.0)),
            math.degrees(math.atan2(dx, -dy)) % 180)


def is_ridge(shape) -> bool:
    return shape is not None and shape[0] >= RIDGE_LONG_U and shape[0] >= RIDGE_ASPECT * max(shape[1], 1.0)


def to_pc(frame, center=CENTER, radius=RADIUS):
    """The phone frame scaled about ``center`` so its minimap lands on the PC pivot with the PC radius (1280x720)."""
    s = MINIMAP_RADIUS / radius
    te = (MINIMAP_CENTER[0] - s * center[0], MINIMAP_CENTER[1] - s * center[1])
    ti = (te[0] + .5 * s - .5, te[1] + .5 * s - .5)  # pixel-edge to pixel-centre coordinates
    sigma = .5 * math.sqrt(max(0.0, 1 / s ** 2 - 1))
    source = cv2.GaussianBlur(frame, (0, 0), sigma) if sigma > 0 else frame
    matrix = np.float32([[s, 0, ti[0]], [0, s, ti[1]]])
    return cv2.warpAffine(source, matrix, (1280, 720), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def chevron_at_pivot(frame, center=CENTER, *, opened=False) -> bool:
    """True when the cyan player chevron's centroid lies within CHEVRON_TOLERANCE px of the minimap pivot.

    ``opened`` (only the account gate, account.hud_hidden, asks for it; risk 734): the cyan mask is first opened with a
    CHEVRON_OPENING square kernel, which cuts the 1-2 px lines (the camera cone's edge) that can join the chevron to a
    teal map icon beside it into one blob whose centroid lies off the pivot; the area and centroid rule is the same."""
    if frame is None or getattr(frame, "ndim", 0) != 3:
        return False
    gx, gy = round(center[0]), round(center[1])
    x0, y0 = gx - CHEVRON_SEARCH, gy - CHEVRON_SEARCH
    crop = frame[max(0, y0):y0 + 2 * CHEVRON_SEARCH + 1, max(0, x0):x0 + 2 * CHEVRON_SEARCH + 1]
    if crop.size == 0:
        return False
    mask = cv2.inRange(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV), (75, 60, 100), (105, 255, 255))
    if opened:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((CHEVRON_OPENING, CHEVRON_OPENING), np.uint8))
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask)
    for index in range(1, count):
        if stats[index, cv2.CC_STAT_AREA] < CHEVRON_MIN_AREA:
            continue
        cx, cy = centroids[index]
        if math.hypot(cx + max(0, x0) + .5 - center[0], cy + max(0, y0) + .5 - center[1]) <= CHEVRON_TOLERANCE:
            return True
    return False


class PhoneLocator(Locator):
    """The shared Locator on to_pc frames: the matched ring narrowed to MASK, the pivot fixed (the frame was already
    placed, so the PC's border and bezel detection is skipped), the camera cone with the full PC geometry."""

    def __init__(self, spec):
        super().__init__(spec)
        self.full_spec = spec
        self._base_spec = self.spec = replace(spec, radius=MINIMAP_RADIUS * MASK)

    def sync_minimap_center(self, frame, reference=None):
        return self.spec

    def camera_heading(self, reference, x, y, *, use_terrain=False):
        heading, confidence, self.heading_diagnostics = camera_heading(
            reference, self.map, self.full_spec, x, y,
            terrain=self.camera_background if use_terrain else None)
        return heading, confidence


def _resource():
    from android.paths import RESOURCE_ROOT
    return RESOURCE_ROOT / "resource"


class MinimapReader:
    """Position and camera yaw on phone frames for one map; keep one per walk (building it loads the map)."""

    def __init__(self, map_id: str, resource=None, *, locator=None):
        if locator is None:
            spec = maps(resource or _resource()).get(map_id)
            if spec is None:
                raise NavigationError("没有这张地图的资源，不能在安卓模拟器上移动。")
            locator = PhoneLocator(spec)
        self.map_id = map_id
        self.locator = locator

    @staticmethod
    def present(frame) -> bool:
        """The minimap is where this reader expects it (the player chevron at the default pivot)."""
        return chevron_at_pivot(frame)

    def within(self, x, y) -> bool:
        """``(x, y)`` lies on this map (its image's extent, map units)."""
        spec = self.locator.full_spec if hasattr(self.locator, "full_spec") else self.locator.spec
        return 0 <= x < spec.width and 0 <= y < spec.height

    def fix(self, frame, hint, search_radius) -> Fix:
        """Match ``frame``'s minimap in a window around ``hint`` (required: no unhinted search). Nothing is kept
        between calls (no speed gate, no camera terrain memory): the walk decides what to trust."""
        if hint is None:
            raise NavigationError("没有位置提示，不做小地图的全图搜索。")
        locator = self.locator
        locator.camera_background.reset()  # each reading stands alone, as in the offline and device measurements
        locator.heading_diagnostics = {}  # nothing from an earlier frame can be read below
        if not self.within(float(hint[0]), float(hint[1])):
            raise NavigationError("位置提示在地图之外，不做小地图匹配。")
        hint = (float(hint[0]), float(hint[1]))
        placed = to_pc(frame)
        try:
            pose = locator.locate(placed, hint=hint, search_radius=search_radius, commit=False)
        except cv2.error:  # a window the matcher cannot use (e.g. at the map's edge): no trusted position
            return Fix(hint[0], hint[1], 0.0, None, 0.0, False, "match_error")
        diagnostics = locator.heading_diagnostics or {}  # set by this locate's own camera_heading on this frame
        score = float(pose.score) if pose.score is not None and math.isfinite(pose.score) else 0.0
        candidate = diagnostics.get("candidate_position")
        strength, runner_up = cone_candidates(diagnostics)
        reliable = bool(pose.position_reliable) and score >= SCORE_FLOOR
        ridge, ridge_candidate = None, None
        if reliable:
            ridge, ridge_candidate = self.ridge(placed, hint, search_radius, diagnostics)
        return Fix(float(pose.x), float(pose.y), score, pose.heading, float(pose.heading_confidence or 0.0),
                   reliable and ridge is None, str(diagnostics.get("position_match", "")),
                   tuple(float(v) for v in candidate) if candidate else None, strength, runner_up,
                   ridge, ridge_candidate)

    def surfaces(self, placed, hint, search_radius, diagnostics) -> dict:
        """The score surfaces of this reading's attempts as navigation.vision.Locator.locate builds them on the
        placed frame (its sample, window and masks): {"luma": (rates, window origin, anchor), and
        "outside_camera_cone" when that attempt ran with a usable heading}."""
        locator = self.locator
        spec = locator.spec
        patch = minimap_sample(placed, spec)
        scale = spec.scale / 1.5
        anchor = ((patch.shape[1] - 1) / 2, (patch.shape[0] - 1) / 2)
        yy, xx = np.indices(patch.shape, dtype=np.float32)
        xx, yy = (xx - anchor[0]) / scale, (yy - anchor[1]) / scale
        squared = xx ** 2 + yy ** 2
        pad_x, pad_y = max(patch.shape[1] * 1.3 / 2, search_radius), max(patch.shape[0] * 1.3 / 2, search_radius)
        x, y = max(0, round(hint[0] - pad_x)), max(0, round(hint[1] - pad_y))
        local = locator.map[y:min(spec.height, round(hint[1] + pad_y)), x:min(spec.width, round(hint[0] + pad_x))]
        masks = {"luma": (squared <= (spec.radius * 1.5) ** 2) & (squared > FULL_RING_INNER ** 2)}
        cone = ((diagnostics or {}).get("position_matches") or {}).get("outside_camera_cone") or {}
        direction = cone.get("heading")
        if "position" in cone and direction is not None and float(cone.get("confidence") or 0.0) >= .5:
            angles = np.degrees(np.arctan2(xx, -yy))
            masks["outside_camera_cone"] = ((squared <= CONE_RING[1] ** 2) & (squared > CONE_RING[0] ** 2)
                                            & (np.abs((angles - float(direction) + 180) % 360 - 180)
                                               > CONE_HALF_ANGLE))
        return {name: (correlation_rates(local, patch, mask.astype(np.uint8)), (x, y), anchor)
                for name, mask in masks.items()}

    def ridge(self, placed, hint, search_radius, diagnostics):
        """(ridge, candidate): the plateau of the first surface that is a ridge (the outside-cone one first), None
        when neither is; the candidate is the outside-cone attempt's own top (x, y, score) when the reading is on a
        ridge, that attempt ran and its score reaches RIDGE_CANDIDATE_SCORE, else None."""
        try:
            surfaces = self.surfaces(placed, hint, search_radius, diagnostics)
        except (cv2.error, NavigationError):  # surfaces the matcher could not build: nothing can be told
            return (0.0, 0.0, 0.0), None
        shapes = {name: plateau(rates) for name, (rates, _origin, _anchor) in surfaces.items()}
        ridge = next((shapes[name] for name in ("outside_camera_cone", "luma") if is_ridge(shapes.get(name))), None)
        if ridge is None:
            return None, None
        cone = ((diagnostics or {}).get("position_matches") or {}).get("outside_camera_cone") or {}
        if "outside_camera_cone" not in surfaces or float(cone.get("score") or 0.0) < RIDGE_CANDIDATE_SCORE:
            return ridge, None
        cx, cy = cone["position"]
        return ridge, (float(cx), float(cy), float(cone["score"]))

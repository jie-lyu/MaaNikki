"""The crystals task's marker reading and route choice on the phone (agent/android/crystal_markers.py and
crystal_scan's scan=choose, walking lead 41). Synthetic frames carry the real star and ring artwork pasted on noise;
the map flow, the bell and the device are stubbed: what is checked is what is counted as a marker, where it lands on
the map, which route is chosen, and what is never done (no tap on a marker or an indicator, no bell beyond the rule)."""
from __future__ import annotations

from pathlib import Path
import json
import math
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import crystal_markers as cm, crystal_route, crystal_scan  # noqa: E402
from android.teleport import Card, Pose, Stop  # noqa: E402
from navigation.models import Point  # noqa: E402

RESOURCE = ROOT / "resource"
STAR, RING = cm.templates(RESOURCE)


def _paste(frame, art, mask, centre):
    h, w = art.shape[:2]
    x, y = int(centre[0] - w / 2), int(centre[1] - h / 2)
    region = frame[y:y + h, x:x + w]
    keep = (mask > 0)[..., None] if mask is not None else np.ones((h, w, 1), bool)
    region[:] = np.where(keep, art, region)


def frame_with(markers=(), edges=(), bare=(), seed=1):
    """1280x720 noise with the star pasted at each of ``markers`` and ``bare``, the ring and the star at ``edges``."""
    rng = np.random.default_rng(seed)
    frame = rng.integers(70, 110, (720, 1280, 3), dtype=np.uint8)
    frame = cv2.GaussianBlur(frame, (5, 5), 0)
    for point in edges:
        dark = np.full_like(RING.image, 40)
        _paste(frame, dark, None, point)
        _paste(frame, RING.image, RING.mask, point)
    for point in (*markers, *edges, *bare):
        _paste(frame, STAR.image, STAR.mask, point)
    return frame


POSE = Pose(843.5, 1014.4, 0.79, 0.62)


def route(*points):
    return SimpleNamespace(points=tuple(Point(x, y) for x, y in points))


class MarkerTests(unittest.TestCase):
    def test_kinds(self):
        frame = frame_with(markers=[(600, 400)], edges=[(1226, 343)], bare=[(1226, 520), (1060, 160)])
        kinds = {tuple(round(v) for v in hit.centre): hit.kind for hit in cm.classify(frame, STAR, RING)}
        self.assertEqual(kinds, {(600, 400): "marker", (1226, 343): "edge", (1226, 520): "uncertain",
                                 (1060, 160): "fixed"})

    def test_zoomed_band_off_a_bare_star_by_the_edge_is_a_marker_the_ring_still_an_indicator(self):
        frame = frame_with(markers=[(600, 400)], edges=[(1226, 343)], bare=[(1226, 520), (1060, 160), (60, 400)])
        kinds = {tuple(round(v) for v in hit.centre): hit.kind for hit in cm.classify(frame, STAR, RING, band=False)}
        self.assertEqual(kinds, {(600, 400): "marker", (1226, 343): "edge", (1226, 520): "marker",
                                 (1060, 160): "fixed", (60, 400): "marker"})
        zoomed = Pose(1433.7, 997.4, .8, .5, 1.056)
        for point, band, seen in (((1434 - 600 * 1.056, 997), True, False), ((1434 - 600 * 1.056, 997), False, True),
                                  ((1434, 997 - 250 * 1.056), True, False), ((1434, 997 - 250 * 1.056), False, True),
                                  ((1434, 997 - 270 * 1.056), False, False)):
            with self.subTest(point=point, band=band):  # x 40 / y 110 on the screen: inside ZOOMED_BOX only
                self.assertEqual(cm.seen_at(zoomed, point, band), seen)
        choice = cm.Choice([(3, route((1434, 997), (1440, 997))), (4, route((1434, 400), (1440, 400)))], band=False)
        choice.add(zoomed, [])
        self.assertEqual(choice.unseen_centre(), (1437.0, 400.0))
        choice = cm.Choice([(3, route((1434, 997), (1440, 997)))], band=False)
        choice.add(zoomed, [])
        self.assertIsNone(choice.unseen_centre())

    def test_noise_and_threshold(self):
        self.assertEqual(cm.classify(frame_with(), STAR, RING), [])
        frame = frame_with(markers=[(600, 400)])
        self.assertEqual(len(cm.star_hits(frame, STAR)), 1)
        faded = frame.copy()
        faded[380:420, 580:620] = frame_with(seed=7)[380:420, 580:620]  # the marker gone (it fades)
        self.assertEqual(cm.star_hits(faded, STAR), [])

    def test_border_band_needs_the_ring(self):
        for point in ((60, 400), (600, 120), (600, 680), (1210, 400)):
            with self.subTest(point=point):
                self.assertTrue(cm.in_border(point))
        for point in ((90, 400), (600, 150), (600, 650), (1190, 400)):
            with self.subTest(point=point):
                self.assertFalse(cm.in_border(point))

    def test_location_and_merge(self):
        self.assertEqual(cm.marker_location(POSE, (620, 340, 40, 40)), (POSE.x, POSE.y))
        x, y = cm.marker_location(POSE, (720, 440, 40, 40))
        self.assertAlmostEqual(x - POSE.x, 100 * POSE.scale)
        self.assertAlmostEqual(y - POSE.y, 100 * POSE.scale)
        known = [(10.0, 10.0)]
        self.assertEqual(cm.merge_locations(known, [(13.0, 14.0), (11.0, 11.0)]), 1)  # one-to-one: one of them new
        self.assertEqual(len(known), 2)
        self.assertEqual(cm.merge_locations(known, [(30.0, 30.0)]), 1)  # beyond the radius of either
        self.assertEqual(cm.merge_locations(known, [(13.0, 19.9)]), 0)  # within 6 of (13, 14)

    def test_select_route_worst_then_mean_then_order(self):
        a, b, c = route((0, 0), (100, 0)), route((0, 10), (100, 10)), route((0, 30), (100, 30))
        chosen, candidates = cm.select_route([(20, 0), (80, 4)], [(3, a), (5, b), (6, c)])
        self.assertEqual(chosen["route"], 3)
        self.assertEqual([x["route"] for x in candidates], [3, 5, 6])
        self.assertAlmostEqual(candidates[0]["distance"], 4)
        chosen, _ = cm.select_route([(50, 60)], [(3, a), (5, b)])
        self.assertIsNone(chosen)  # 50 and 60 away: none under SELECT_MAX
        chosen, _ = cm.select_route([(50, 5)], [(5, b), (3, a)])  # equal worst and mean: the given order
        self.assertEqual(chosen["route"], 5)

    def test_choice_outcomes(self):
        far = route((5000, 5000), (5010, 5000))
        here = route((POSE.x - 50, POSE.y), (POSE.x + 50, POSE.y))
        marker = [cm.Hit((620, 340, 40, 40), .9, None, "marker")]
        choice = cm.Choice([(2, here), (3, far)], remaining=1)
        choice.add(POSE, marker)
        self.assertEqual(choice.outcome()[:2][0], cm.SELECTED)
        self.assertEqual(choice.outcome()[1]["route"], 2)
        self.assertEqual(cm.Choice([(2, here)], remaining=0).outcome()[0], cm.ALREADY)
        nothing = cm.Choice([(2, here)], remaining=2)
        nothing.add(POSE, [])
        self.assertEqual(nothing.outcome()[0], cm.NOTHING)  # every point seen, no marker
        unseen = cm.Choice([(2, here), (3, far)], remaining=2)
        unseen.add(POSE, [])
        self.assertEqual(unseen.outcome()[0], cm.INCOMPLETE)  # route 3 never seen
        partial = cm.Choice([(2, here), (3, far)], remaining=3)
        partial.add(POSE, [cm.Hit((520, 340, 40, 40), .9, None, "marker"), cm.Hit((720, 340, 40, 40), .9, None, "marker")])
        self.assertEqual(partial.outcome()[0], cm.PARTIAL)
        one = cm.Choice([(2, here)], remaining=3)
        one.add(POSE, marker)
        self.assertEqual(one.outcome()[0], cm.INCOMPLETE)  # one of three: no fallback
        with self.assertRaises(ValueError):
            cm.Choice([(2, here)], remaining=1).add(POSE, partial_hits := [  # noqa: F841
                cm.Hit((520, 340, 40, 40), .9, None, "marker"), cm.Hit((720, 340, 40, 40), .9, None, "marker")])

    def test_only_markers_count_and_seen_skips_fixed_controls(self):
        here = route((POSE.x, POSE.y))
        choice = cm.Choice([(2, here)], remaining=3)
        hits = [cm.Hit((1206, 323, 40, 40), .9, .9, "edge"), cm.Hit((1206, 500, 40, 40), .9, .2, "uncertain"),
                cm.Hit((1040, 140, 40, 40), .9, None, "fixed")]
        choice.add(POSE, hits)
        self.assertEqual(choice.locations, [])
        self.assertEqual([hit.kind for hit in choice.edges], ["edge"])
        card = (POSE.x + (1100 - 640) * POSE.scale, POSE.y + (200 - 360) * POSE.scale)
        self.assertFalse(cm.seen_at(POSE, card))
        self.assertTrue(cm.seen_at(POSE, (POSE.x, POSE.y)))
        self.assertFalse(cm.seen_at(POSE, (POSE.x + 700 * POSE.scale, POSE.y)))

    def test_steer(self):
        east = [cm.Hit((1206, 323, 40, 40), .9, .9, "edge")]
        hub = Pose(cm.VIEWS[2][0], cm.VIEWS[2][1], .8, .6)
        self.assertEqual(cm.steer(hub, east, set()), 1)
        north_east = [cm.Hit((1000, 100, 40, 40), .9, .9, "edge")]
        self.assertEqual(cm.steer(hub, north_east, set()), 0)
        self.assertEqual(cm.steer(hub, east, {1}), 0)  # served: the other one even without indicators
        self.assertEqual(cm.steer(hub, [], set()), 0)  # no indicator: the views' order
        self.assertIsNone(cm.steer(hub, east, {0, 1}))  # the shown view (the hub) is never a target

    def test_plan_drag(self):
        blank = np.zeros((720, 1280), np.float32)
        hub = Pose(cm.VIEWS[2][0], cm.VIEWS[2][1], .8, .6)
        begin, end = cm.plan_drag(blank, hub, cm.VIEWS[1], [])
        self.assertLess(end[0], begin[0])  # the east comes in: the drag goes west
        self.assertLessEqual(abs(end[0] - begin[0]), cm.SCAN_DRAG_MAX[0])
        for point in (begin, end):
            self.assertTrue(cm._in(point, cm.SCAN_DRAG_ZONE))
            self.assertFalse(any(cm._in(point, box) for box in cm.SCAN_DRAG_KEEP_OUT))
        hits = [cm.Hit((begin[0] - 20, begin[1] - 20, 40, 40), .9, None, "marker")]
        again = cm.plan_drag(blank, hub, cm.VIEWS[1], hits)
        self.assertTrue(all(math.dist(point, hits[0].centre) >= cm.DRAG_CLEAR for point in again))
        corner = np.full((720, 1280), 99, np.float32)  # blank only under the card's corner and where its drags end
        corner[120:360, 960:1200] = 0
        corner[120:280, 150:330] = 0
        self.assertIsNone(cm.plan_drag(corner, hub, cm.VIEWS[1], []))
        busy = np.full((720, 1280), 99, np.float32)
        self.assertIsNone(cm.plan_drag(busy, hub, cm.VIEWS[1], []))
        self.assertIsNone(cm.plan_drag(blank, hub, (hub.x + 10, hub.y), []))  # too short to be worth a drag

    def test_a_walked_route_covering_every_marker_is_preferred(self):
        # the orchestrator 12-10 09:5x: routes 5 and 6 share ~80 %; a walked route within COVER_U of every marker wins
        near, walked, far = route((0, 0), (100, 0)), route((0, 2.5), (100, 2.5)), route((0, 3.5), (100, 3.5))
        markers = [(20, 0), (80, 0)]
        self.assertEqual(cm.COVER_U, 3.0)
        self.assertEqual(cm.select_route(markers, [(6, near), (5, walked)])[0]["route"], 6)
        self.assertEqual(cm.select_route(markers, [(6, near), (5, walked)], (2, 3, 5))[0]["route"], 5)
        self.assertEqual(cm.select_route(markers, [(6, near), (5, far)], (5,))[0]["route"], 6)  # 3.5 u: not covered
        self.assertEqual(cm.select_route(markers, [(3, near), (5, walked)], (3, 5))[0]["route"], 3)  # already walked
        self.assertIsNone(cm.select_route([(50, 60)], [(6, near), (5, walked)], (5,))[0])
        self.assertEqual(cm.on_walked(markers + [(50, 3.2)], [(6, near), (5, walked)], (5,)), 3)
        self.assertEqual(cm.on_walked(markers + [(50, 6.0)], [(6, near), (5, walked)], (5,)), 2)
        self.assertEqual(cm.on_walked(markers, [(6, near), (5, walked)], ()), 0)
        choice = cm.Choice([(6, near), (5, walked)], remaining=2, walked=(5,))
        choice.locations = list(markers)
        self.assertEqual(choice.outcome()[:2], (cm.SELECTED, next(c for c in choice.outcome()[2] if c["route"] == 5)))

    def test_routes_and_float_refusal_today(self):
        routes = cm.load_routes(RESOURCE)
        self.assertEqual([number for number, _ in routes], list(cm.ROUTE_ORDER))
        refused = {number: cm.float_refusal(r) for number, r in routes}
        # 12-08 19:1x: screen-up floats up to 3.0 s, short segments by the half push: routes 2 and 3 plan, the others
        # still have a segment over 3.0 s (or a short one outside the half push's range)
        # 12-10 (walking lead 56): a segment up to min(1.0 u, the take-off radius) over 3.0 s plans with the steps
        # along its line first (move.advance_fits): route 5 (17 -> 18, 14.20 u) and route 6 (16 -> 17, 13.71 u) too
        # 12-10 13:3x (walking lead 62): route 1's ground float 36 -> 37 (15.58 u) up to 3.9 s (move.GROUND_FLOATS)
        self.assertEqual(sorted(number for number, why in refused.items() if not why), [1, 2, 3, 5, 6])


# ---- the flow ----

RUNG = Card("rung", 4, ((3, 1), (30, 4), (100, 20)))


class FakeTp:
    """The map flow: scripted looks (each one a label), poses per label, drags recorded."""

    def __init__(self, log, cards, looks, clock, step=0.8):
        self.log, self.cards, self.looks, self.clock, self.step = log, list(cards), list(looks), clock, step
        self.card_day, self.card_frame = "2026-12-07", "card-frame"
        self.world = SimpleNamespace(residual=lambda frame, pose: np.zeros((720, 1280), np.float32))
        self.drags = []

    def card(self, *, unknown_ok=False):
        self.log.append("card")
        card = self.cards.pop(0)
        if card.kind == "unknown" and not unknown_ok:
            raise Stop("读不出地图卡片上今天是否已经召唤摇铃", [self.card_frame])
        return card

    def leave(self, *a, **k):
        self.log.append("leave")
        return "hud"

    def clean_hud(self, *a, **k):
        self.log.append("clean_hud")
        return SimpleNamespace(frame="hud"), None

    shown = "星海"  # the region card the map opens on (the character's region; 星海 after any teleport)
    travelled_from = ()

    def open_map(self, map_id=None):
        self.log.append(("open_map", map_id))
        return SimpleNamespace(state="map", frame=SimpleNamespace(right=self.right), recognize=self.shown)

    def region(self, name, entry=None):
        self.log.append(("region", name, entry.recognize))
        self.shown = name
        return True

    def zoom(self):
        self.log.append("zoom")
        self.right = 320
        return True

    def capture(self):
        self.clock[0] += self.step
        label = self.looks.pop(0) if self.looks else "late"
        return SimpleNamespace(state="map" if label != "start" else "hud", screen=SCREEN, frame=label,
                               at=self.clock[0] - self.step, recognize=lambda *a: None)

    right = 148  # the zoom bar's right end (SCAN_ZOOMED: the lowest level, kept between openings)

    position = None  # where a transport left the character (the map opens centred there)
    bands = None

    def transport(self, point, *, start_region=None):
        self.log.append(("transport", point["name"]))
        self.travelled_from += (start_region,)
        self.shown = "星海"
        self.position, self.right = (point["x"], point["y"]), 320  # the teleport zooms to the maximum
        return self.position

    def located(self, frame, what, expected=None, scale=None):
        if expected is not None:
            return expected
        pose = POSES.get(frame, POSES["hub"])
        if scale is not None and scale != pose.scale:  # the zoomed scan: centred on the character
            x, y = self.position or (875.8, 1018.0)
            pose = Pose(x, y, .82, .55, scale, True)
        self.log.append(("located", round(pose.scale, 3)))
        return pose

    def map_frame(self, what):
        self.log.append("frame")
        return "map", None, SimpleNamespace(right=self.right), None

    def zoom_out(self):
        self.log.append("zoom_out")
        self.right = {320: 235, 235: 148}[self.right]
        return self.right

    def view_of(self, frame, pose):
        return pose

    def send(self, what, decide, action="Click", delay=.5):
        first, second = self.capture(), self.capture()
        fields = decide(first)
        if fields is None:
            raise Stop(f"要{what}时画面不是预期的样子，没有点", [first.frame])
        again = decide(second)
        assert fields == again
        self.drags.append(fields)
        self.log.append(("drag", tuple(fields["begin"]), tuple(fields["end"])))
        self.clock[0] += 1.3
        return True


SCREEN = SimpleNamespace(kind="page", title="地图")
POSES = {"hub": Pose(cm.VIEWS[2][0], cm.VIEWS[2][1], .8, .6)}


class FakeRun:
    def __init__(self, log, tp, at_hub=True, extras=0, attempt=None, lift_ago=4.5):
        self.log, self.map, self.at_hub, self.lift_ago = log, tp, at_hub, lift_ago
        self.screens = []  # what io.observe shows before the open world (the first press's cinematic)
        self.io = SimpleNamespace(observe=self.observe)
        self.bell_lift = None
        self.record = SimpleNamespace(attempt=lambda day: attempt, extras=lambda day: extras + self.pressed)
        self.pressed = 0
        self.rung_at = []

    def observe(self):
        self.map.clock[0] += 0.5
        kind = self.screens.pop(0) if self.screens else "hud"
        self.log.append(("observe", kind))
        return SimpleNamespace(kind=kind, frame=kind, reason=None)

    def identify_account(self):
        self.log.append("account")
        return True

    already = None  # the point already_at confirms (none by default)

    def already_at(self, point):
        self.log.append(("already_at", point["name"]))
        if point["name"] == self.already:
            self.map.position = (point["x"], point["y"])
            return True
        return False

    def at_point(self, obs, record):
        self.log.append("at_point" if record["name"] != cm.SCAN_POINT else ("at_point", record["name"]))
        if self.at_hub == "after_teleport":  # true only where the last transport went
            return self.map.position == (record["x"], record["y"])
        if self.at_hub == "never_hub":  # the hub never confirmed, the scan point always
            return record["name"] == cm.SCAN_POINT
        return self.at_hub

    def ring(self, hub, day, *, extra=False):
        self.log.append(("ring", extra))
        self.rung_at.append(hub["name"])
        self.pressed += bool(extra)
        self.bell_lift = self.map.clock[0] - self.lift_ago  # the map's first frame ~4.5 s after the lift (session (b))
        return True


def hits_for(markers=(), edges=()):
    return [cm.Hit((x - 20, y - 20, 40, 40), .9, None, "marker") for x, y in markers] + \
        [cm.Hit((x - 20, y - 20, 40, 40), .9, .9, "edge") for x, y in edges]


def _with_screens(screens):
    """FakeRun.__init__ whose io shows ``screens`` (then the open world) after the first press."""
    original = FakeRun.__init__

    def init(self, *a, **k):
        original(self, *a, **k)
        self.screens = list(screens)
    return init


class ChooseTests(unittest.TestCase):
    def choose(self, cards, looks, scripted, routes=None, step=0.8, zoomed=False, right=148, product=False,
               shown="星海", **run):
        log, clock = [], [100.0]
        tp = FakeTp(log, cards, ["start", *looks], clock, step)
        tp.right, tp.bands, tp.shown = right, set(), shown
        fake = FakeRun(log, tp, **run)
        folder = Path(tempfile.mkdtemp())
        rt = SimpleNamespace(stopped=False, pause=lambda s: True, log=lambda *a, **k: None)
        scan = crystal_scan.Scan(rt, folder, run=fake)
        here = route((POSES["hub"].x - 40, POSES["hub"].y), (POSES["hub"].x + 40, POSES["hub"].y))
        east = route((1500, 1000), (1600, 1000))
        routes = routes or [(2, here), (5, east)]
        with patch.object(crystal_scan.time, "monotonic", side_effect=lambda: clock[0]), \
                patch("android.teleport.announce", lambda rt_, text: log.append(("announce", text))), \
                patch("android.teleport.say", lambda rt_, text, **k: None), \
                patch.object(crystal_scan.Scan, "keep", lambda self, name, frame: f"{name}.png"), \
                patch("android.teleport.region_card", lambda recognize: recognize), \
                patch("android.teleport.guard", lambda recognize, box, frame: log.append(("guard", tuple(box[:2])))), \
                patch.object(cm, "load_routes", lambda resource=None: routes), \
                patch.object(cm, "templates", lambda resource=None: (None, None)), \
                patch.object(cm, "classify", lambda frame, star, ring, **k: tp.bands.add(k.get("band", True)) or
                             (scripted.get(frame, []) if isinstance(frame, str) else [])), \
                patch.object(crystal_route, "same_day", lambda day, frames=(): 9999), \
                patch.object(crystal_scan, "SCAN_ZOOMED", zoomed), \
                patch("android.teleport.zoom_right", lambda frame: frame.right):
            try:
                if product:  # crystal_route.Run.run refuses a start on the map page before the product's choice
                    scan.refuse_on_map()
                result, error = scan.choose(product=product), None
            except Stop as caught:
                result, error = None, caught
        lines = [json.loads(line) for line in (folder / "scan.jsonl").read_text(encoding="utf-8").splitlines()]
        tp.run, tp.scan = fake, scan
        return result, error, log, lines, tp

    def test_all_markers_at_the_opening_view_choose_without_a_drag(self):
        result, error, log, lines, tp = self.choose([RUNG, RUNG], ["a"], {"a": hits_for([(600, 360), (680, 360)])},
                                                    )
        self.assertEqual((result, error), (True, None))
        self.assertEqual([s for s in log if isinstance(s, tuple) and s[0] == "ring"], [("ring", True)])
        self.assertEqual(tp.drags, [])
        outcome = next(line for line in lines if line["kind"] == "outcome")
        self.assertEqual((outcome["outcome"], outcome["chosen"]), ("selected", 2))
        self.assertIn("选中 2 号路线", next(s for s in log if isinstance(s, tuple) and s[0] == "announce"
                                          and "结晶选路" in s[1])[1])

    def test_indicators_steer_drags_and_markers_beyond_are_merged(self):
        cards = [Card("rung", 4, ((3, 2), (30, 4), (100, 20)))] * 4
        # opening view: an east indicator only; after the drag the marker shows
        scripted = {"a": hits_for(edges=[(1226, 343)]), "b": hits_for(edges=[(1226, 343)]),
                    "c": hits_for(edges=[(1226, 343)]), "d": hits_for([(700, 360)])}
        result, error, log, lines, tp = self.choose(cards, ["a", "b", "c", "d"], scripted)
        self.assertEqual(error, None)
        self.assertEqual(len(tp.drags), 1)
        begin, end = tp.drags[0]["begin"], tp.drags[0]["end"]
        for point in (begin, end):  # never on the indicator; both ends guarded on both frames
            self.assertGreaterEqual(math.dist(point, (1226, 343)), cm.DRAG_CLEAR)
            self.assertEqual(log.count(("guard", tuple(point))), 2)
        self.assertEqual(tp.drags[0]["end_hold"], 300)
        self.assertEqual(len([s for s in log if isinstance(s, tuple) and s[0] == "ring"]), 1)  # all known: no more bells
        after = [line for line in lines if line["kind"] == "marker_frame" and line["label"] == "look"][1]
        expected = next(line for line in lines if line["kind"] == "drag")["expected"]
        self.assertAlmostEqual(after["known"][0][0], expected["x"] + 60 * POSE.scale, delta=0.2)
        self.assertEqual(len(next(line for line in lines if line["kind"] == "outcome")["known"]), 1)
        frame = [line for line in lines if line["kind"] == "marker_frame"]
        self.assertEqual(frame[0]["label"], "look")
        drag = next(line for line in lines if line["kind"] == "drag")
        self.assertEqual(drag["view"], 1)
        self.assertLess(drag["end"][0], drag["begin"][0])

    def zoomed_choose(self, cards, looks, scripted, routes=None, **kw):
        return self.choose(cards, looks, scripted, zoomed=True, right=148,
                           routes=routes or [(3, route((1450, 1000), (1500, 1050))), (5, route((1550, 950), (1600, 950)))],
                           **kw)

    def test_zoomed_teleports_sets_the_level_rings_at_the_scan_point_and_reads_without_a_drag(self):
        cards = [Card("rung", 4, ((3, 1), (30, 4), (100, 20)))] * 4
        # both markers on route 3 ((1460, 1010) and (1490, 1040) at the scan point's view)
        scripted = {"a": hits_for([(665, 372)]), "b": hits_for([(665, 372), (693, 400)])}
        result, error, log, lines, tp = self.zoomed_choose(cards, ["a", "b", "c", "d", "e", "f"], scripted)
        self.assertEqual((result, error), (True, None))
        steps = [s for s in log if s in ("zoom", "zoom_out", "leave") or isinstance(s, tuple)
                 and s[0] in ("transport", "ring", "at_point", "open_map")]
        self.assertEqual(steps, [("open_map", None), "leave", ("transport", cm.SCAN_POINT), ("open_map", "starsea"),
                                 "zoom", "zoom_out", "zoom_out", "leave", ("at_point", cm.SCAN_POINT), ("ring", True),
                                 ("open_map", "starsea"), "leave"])
        self.assertEqual(tp.drags, [])
        self.assertEqual(tp.run.rung_at, [cm.SCAN_POINT])
        self.assertTrue(all(s[1] == cm.SCAN_SCALE for s in log if isinstance(s, tuple) and s[0] == "located"))
        self.assertEqual(tp.bands, {False})
        outcome = next(line for line in lines if line["kind"] == "outcome")
        self.assertEqual((outcome["outcome"], len(outcome["known"])), ("selected", 2))
        main = crystal_route.checkpoint(cm.SCAN_POINT)
        self.assertAlmostEqual(outcome["known"][0][0], main["x"] + 25 * cm.SCAN_SCALE, delta=0.5)
        frames = [line for line in lines if line["kind"] == "marker_frame"]
        self.assertTrue(frames and all(line["ended"] <= cm.VISIBLE_S for line in frames))

    def test_zoomed_not_at_the_scan_point_presses_nothing_and_one_bell_only(self):
        cards = [RUNG] * 4
        _result, error, log, _lines, _tp = self.zoomed_choose(cards, [], {}, at_hub=False)
        self.assertIsInstance(error, Stop)
        self.assertFalse([s for s in log if isinstance(s, tuple) and s[0] == "ring"])
        result, error, log, lines, tp = self.zoomed_choose(cards, list("abcdefghij"), {})
        self.assertEqual(len([s for s in log if isinstance(s, tuple) and s[0] == "ring"]), 1)
        self.assertEqual(next(line for line in lines if line["kind"] == "outcome")["outcome"], "nothing")

    def test_zoomed_the_day_s_first_press_goes_at_the_hub_teleporting_there_first_when_away(self):
        cards = [Card("not_rung"), Card("rung", 4, ((3, 1), (30, 4), (100, 20))), RUNG, RUNG]
        for where, hub_teleport in (("after_teleport", True), (True, False)):
            with self.subTest(where=where), \
                    patch.object(FakeRun, "__init__", _with_screens(["other", "hud", "hud"])):
                result, error, log, lines, tp = self.zoomed_choose(cards, list("abcdefgh"), {}, at_hub=where)
                self.assertIsNone(error)
                transports = [s[1] for s in log if isinstance(s, tuple) and s[0] == "transport"]
                self.assertEqual(transports, (["无界枢纽"] if hub_teleport else []) + [cm.SCAN_POINT])
                self.assertEqual(tp.run.rung_at, ["无界枢纽", cm.SCAN_POINT])
                self.assertLess(log.index(("ring", False)), log.index(("transport", cm.SCAN_POINT)))

    def test_zoomed_a_hub_not_confirmed_after_its_teleport_stops_and_a_rung_card_needs_no_hub(self):
        cards = [Card("not_rung"), RUNG, RUNG]
        _result, error, log, _lines, tp = self.zoomed_choose(cards, [], {}, at_hub="never_hub")
        self.assertIsInstance(error, Stop)
        self.assertEqual(tp.run.rung_at, [])
        result, error, log, lines, tp = self.zoomed_choose([RUNG] * 3, list("abcdefgh"), {}, at_hub="after_teleport")
        self.assertIsNone(error)
        self.assertEqual([s[1] for s in log if isinstance(s, tuple) and s[0] == "transport"], [cm.SCAN_POINT])

    def test_zoomed_a_drag_only_toward_route_points_the_view_does_not_show(self):
        cards = [RUNG] * 4
        far = route((1450, 300), (1500, 300))  # north of the view: unseen
        result, error, log, lines, tp = self.zoomed_choose(cards, list("abcdefghijklmnopqrst"), {}, step=0.3,
                                                           lift_ago=1.0,
                                                           routes=[(3, route((1450, 1000), (1500, 1050))), (4, far)])
        self.assertEqual(len(tp.drags), 1)
        drag = tp.drags[0]
        self.assertGreater(drag["end"][1], drag["begin"][1])  # the map pulled down: the north comes into view
        self.assertEqual(len([s for s in log if isinstance(s, tuple) and s[0] == "ring"]), 1)

    def test_no_drag_without_time_for_its_frame(self):
        cards = [RUNG] * 4
        scripted = {k: hits_for(edges=[(1226, 343)]) for k in "abcdefgh"}
        result, error, log, lines, tp = self.choose(cards, list("abcdefgh"), scripted)
        for line in lines:
            if line["kind"] == "marker_frame":
                self.assertLess(line["ended"], cm.VISIBLE_S + 1e-6)  # only frames captured in time count
        drags = [line for line in lines if line["kind"] == "drag"]
        self.assertLessEqual(len(drags), crystal_scan.DRAGS_PER_BELL)
        self.assertIn("no_time", [line["kind"] for line in lines])

    def test_a_frame_ending_after_the_fade_is_not_counted(self):
        cards = [Card("rung", 4, ((3, 2), (30, 4), (100, 20)))] * 4
        result, error, log, lines, tp = self.choose(cards, ["a"], {"a": hits_for([(600, 360)])}, lift_ago=11.7,
                                                    routes=[(5, route((5000, 5000), (5010, 5000)))])
        self.assertEqual(next(line for line in lines if line["kind"] == "outcome")["known"], [])
        self.assertNotIn("marker_frame", [line["kind"] for line in lines][:8])

    def test_at_most_two_drags_a_bell_however_fast(self):
        cards = [RUNG] * 4
        far = route((5000, 5000), (5010, 5000))
        for bound in (1, 2):
            with self.subTest(bound=bound), patch.object(crystal_scan, "DRAGS_PER_BELL", bound):
                result, error, log, lines, tp = self.choose(cards, [], {}, step=0.05, routes=[(5, far)])
                first = lines.index(next(line for line in lines if line["kind"] == "card_after"))
                self.assertEqual(len([line for line in lines[:first] if line["kind"] == "drag"]), bound)

    def test_a_hit_under_a_drag_end_on_its_frames_stops(self):
        a = hits_for(edges=[(1226, 343)])
        begin, _end = cm.plan_drag(np.zeros((720, 1280), np.float32), POSES["hub"], cm.VIEWS[1], a)
        scripted = {"a": a, "b": hits_for(edges=[(1226, 343)], markers=[begin])}
        result, error, log, lines, tp = self.choose([RUNG] * 4, ["a", "b", "c"], scripted)
        self.assertIsInstance(error, Stop)
        self.assertEqual(tp.drags, [])

    def test_the_card_after_the_first_press_bounds_the_markers(self):
        cards = [Card("not_rung"), Card("rung", 4, ((3, 2), (30, 4), (100, 20)))]
        result, error, log, lines, tp = self.choose(cards, ["a"], {"a": hits_for([(500, 360), (700, 360)])})
        self.assertIsInstance(error, Stop)  # the card read after the cinematic bounds the scan from its first frame
        self.assertIn("比应有的多（最多 1 个）", str(error))

    def test_the_first_press_waits_out_its_cinematic_and_scans_only_further_presses(self):
        # device 12-08 18:25: the day's first press hides the HUD behind a cinematic; nothing is scanned after it
        cards = [Card("not_rung"), Card("rung", 4, ((3, 1), (30, 4), (100, 20))), RUNG, RUNG, RUNG]
        far = route((5000, 5000), (5010, 5000))
        with patch.object(FakeRun, "__init__", _with_screens(["other"] * 5 + ["hud", "other"])):
            result, error, log, lines, tp = self.choose(cards, [], {}, routes=[(2, far), (5, far)])
        first = log.index(("ring", False))
        extra = log.index(("ring", True))
        between = log[first + 1:extra]
        self.assertEqual([s for s in between if isinstance(s, tuple) and s[0] == "observe"][:9],  # two in a row
                         [("observe", "other")] * 5 + [("observe", "hud"), ("observe", "other")]
                         + [("observe", "hud")] * 2)
        self.assertNotIn("zoom", between)
        self.assertFalse([s for s in between if isinstance(s, tuple) and s[0] in ("drag", "ring")])
        self.assertLess(between.index(("open_map", "starsea")), between.index("card"))
        self.assertLess(between.index("card"), between.index("leave"))
        kinds = [line["kind"] for line in lines]
        self.assertLess(kinds.index("cinematic_over"), kinds.index("first_bell_map"))
        self.assertNotIn("marker_frame", kinds[:kinds.index("first_bell_map") + 1])
        self.assertEqual(next(line for line in lines if line["kind"] == "card_after")["counters"][0], [3, 1])

    def test_a_cinematic_that_never_ends_stops_without_input(self):
        with patch.object(FakeRun, "__init__", _with_screens(["other"] * 1000)):
            result, error, log, lines, tp = self.choose([Card("not_rung")], [], {})
        self.assertIsInstance(error, Stop)
        self.assertIn("没有回来", str(error))
        after = log[log.index(("ring", False)) + 1:]
        self.assertEqual({s for s in after if not (isinstance(s, tuple) and s[0] == "observe")}, set())

    def test_a_view_with_no_drag_is_not_served(self):
        # device 12-08 18:30: a bell with no time for a drag marked its view served; the next bell went elsewhere
        scripted = {k: hits_for(edges=[(1226, 343)]) for k in "abcdefghijklmnop"}
        far = route((5000, 5000), (5010, 5000))
        result, error, log, lines, tp = self.choose([RUNG] * 6, list("abcdefghijklmnop"), scripted, lift_ago=10.5,
                                                    routes=[(5, far)])
        self.assertEqual(tp.drags, [])
        results = [line for line in lines if line["kind"] == "bell_result"]
        self.assertEqual([line["view"] for line in results], [1] * len(results))
        self.assertTrue(all(line["served"] == [] and line["next_view"] == 1 for line in results))

    def test_an_unreadable_card_after_a_drag_keeps_the_count(self):
        cards = [Card("rung", 4, ((3, 2), (30, 4), (100, 20))), Card("unknown"), Card("unknown"), Card("unknown")]
        scripted = {k: hits_for(edges=[(1226, 343)]) for k in "abcdefgh"}
        far = route((5000, 5000), (5010, 5000))
        result, error, log, lines, tp = self.choose(cards, list("abcdefgh"), scripted, routes=[(5, far)])
        self.assertIsNone(error)
        after = [line for line in lines if line["kind"] == "card_after"]
        self.assertEqual(after[0]["card"], "unknown")

    def test_already_three_souls_presses_nothing(self):
        result, error, log, lines, tp = self.choose([Card("rung", 30, ((3, 3), (30, 30), (100, 100)))], [], {})
        self.assertEqual((result, error), (True, None))
        self.assertFalse([s for s in log if isinstance(s, tuple) and s[0] == "ring"])
        self.assertEqual(next(line for line in lines if line["kind"] == "outcome")["outcome"], "already")

    def test_not_at_the_hub_stops_before_any_bell(self):
        result, error, log, lines, tp = self.choose([RUNG], [], {}, at_hub=False)
        self.assertIsInstance(error, Stop)
        self.assertFalse([s for s in log if isinstance(s, tuple) and s[0] == "ring"])

    def test_first_press_of_the_day_then_further_presses_one_per_view(self):
        cards = [Card("not_rung"), RUNG, RUNG, RUNG]
        far = route((5000, 5000), (5010, 5000))  # never on the screen: the bells run out before "nothing"
        result, error, log, lines, tp = self.choose(cards, [], {}, routes=[(2, far), (5, far)])
        rings = [s for s in log if isinstance(s, tuple) and s[0] == "ring"]
        self.assertEqual(rings[0], ("ring", False))
        self.assertTrue(all(extra for _, extra in rings[1:]))
        self.assertLessEqual(len(rings), 1 + len(cm.VIEWS) - 1)  # one bell per view; the opening view needs none
        served = [line["view"] for line in lines if line["kind"] == "bell_result"]
        self.assertEqual(len(served), len(set(served)))
        self.assertEqual(next(line for line in lines if line["kind"] == "outcome")["outcome"], "incomplete")

    def test_a_recorded_first_attempt_stops(self):
        result, error, log, lines, tp = self.choose([Card("not_rung")], [], {}, attempt={"state": "pressed"})
        self.assertIsInstance(error, Stop)
        self.assertFalse([s for s in log if isinstance(s, tuple) and s[0] == "ring"])

    def test_the_day_limit_ends_the_bells(self):
        # the dev sessions' day limit is DEV_EXTRA_PER_DAY (6, the orchestrator 12-08 19:1x); the run's stays 3
        result, error, log, lines, tp = self.choose([RUNG] * 4, [], {}, extras=crystal_scan.DEV_EXTRA_PER_DAY - 1)
        self.assertEqual(len([s for s in log if isinstance(s, tuple) and s[0] == "ring"]), 1)
        self.assertEqual(crystal_scan.DEV_EXTRA_PER_DAY, 6)
        result, error, log, lines, tp = self.choose([RUNG] * 5, [], {}, extras=2,
                                                    routes=[(5, route((5000, 5000), (5010, 5000)))])
        rings = [s for s in log if isinstance(s, tuple) and s[0] == "ring"]
        self.assertEqual(len(rings), len(cm.VIEWS) - 1)  # one per view (the opening one needs none), past the old 3/day

    def test_more_markers_than_the_card_allows_stops(self):
        cards = [Card("rung", 4, ((3, 2), (30, 4), (100, 20)))]
        result, error, log, lines, tp = self.choose(cards, ["a"], {"a": hits_for([(500, 360), (700, 360)])})
        self.assertIsInstance(error, Stop)
        self.assertIn("比应有的多", str(error))

    def test_a_scan_with_markers_leaves_one_record_line_per_account(self):
        root = Path(tempfile.mkdtemp())
        with patch("android.paths.DATA_ROOT", root), \
                patch.object(FakeRun, "binding", SimpleNamespace(key="0123456789abcdef"), create=True):
            self.choose([RUNG, RUNG], ["a"], {"a": hits_for([(600, 360), (680, 360)])})
        path = root / "config" / "android" / "accounts" / "0123456789abcdef" / crystal_scan.MARKER_RECORD
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["outcome"], lines[0]["chosen"], lines[0]["walked"]), ("selected", 2, True))
        self.assertEqual(len(lines[0]["markers"]), 2)
        self.assertTrue({"time", "day", "remaining", "on_walked"} <= set(lines[0]))
        with patch("android.paths.DATA_ROOT", root):  # no account binding: nothing written
            self.choose([RUNG, RUNG], ["a"], {"a": hits_for([(600, 360), (680, 360)])})
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 1)

    def test_an_unwalked_choice_says_how_many_markers_lie_on_walked_routes(self):
        with patch.object(crystal_route, "WALKED_ROUTES", (3,)), patch("android.paths.DATA_ROOT",
                                                                       Path(tempfile.mkdtemp())):
            result, error, log, lines, tp = self.choose([RUNG, RUNG], ["a"], {"a": hits_for([(600, 360), (680, 360)])})
        text = next(s for s in log if isinstance(s, tuple) and s[0] == "announce" and "结晶选路" in s[1])[1]
        self.assertIn("选中 2 号路线", text)
        self.assertRegex(text, r"认出的 2 个标记里有 \d 个在现在会走的路线（3 号）上")

    def test_chosen_route_refused_by_the_walker_is_reported(self):
        cards = [RUNG, RUNG]
        with patch.object(cm, "float_refusal", lambda r: "第 3 个点太短"):
            result, error, log, lines, tp = self.choose(cards, ["a"], {"a": hits_for([(600, 360), (680, 360)])})
        text = next(s for s in log if isinstance(s, tuple) and s[0] == "announce" and "结晶选路" in s[1])[1]
        self.assertIn("走路会拒绝", text)

    def test_the_product_s_choice_keeps_the_day_limit_and_does_not_tell_the_account_again(self):
        # crystal_route.Run.run tells the account first, then Scan.choose(product=True): the product's day limit
        # (crystal_route.EXTRA_PER_DAY), not the development allowance of scan=choose
        cards = [Card("rung", 4, ((3, 1), (30, 4), (100, 20)))] * 4
        scripted = {"a": hits_for([(665, 372)]), "b": hits_for([(665, 372), (693, 400)])}
        for product, limit in ((True, crystal_route.EXTRA_PER_DAY), (False, crystal_scan.DEV_EXTRA_PER_DAY)):
            with self.subTest(product=product):
                result, error, log, lines, tp = self.zoomed_choose(cards, list("abcdef"), scripted, product=product)
                self.assertEqual((result, error), (True, None))
                self.assertEqual(tp.run.extra_per_day, limit)
                self.assertEqual("account" in log, not product)
                self.assertEqual(tp.scan.outcome, (cm.SELECTED, 3))
                self.assertIs(tp.scan.last_card, cards[-1])  # the card after the scan: the count before the walk
        self.assertNotEqual(crystal_route.EXTRA_PER_DAY, crystal_scan.DEV_EXTRA_PER_DAY)

    def test_the_outcome_says_already_on_three_souls_before_or_after_the_first_press(self):
        three = Card("rung", 30, ((3, 3), (30, 30), (100, 100)))
        result, error, log, lines, tp = self.choose([three], [], {}, product=True)
        self.assertEqual((result, error, tp.scan.outcome), (True, None, (cm.ALREADY, None)))
        self.assertFalse([s for s in log if isinstance(s, tuple) and s[0] == "ring"])
        with patch.object(FakeRun, "__init__", _with_screens(["hud", "hud"])):
            result, error, log, lines, tp = self.zoomed_choose([Card("not_rung"), three], [], {}, product=True)
        self.assertEqual((result, error, tp.scan.outcome), (True, None, (cm.ALREADY, None)))
        self.assertEqual([s for s in log if isinstance(s, tuple) and s[0] == "ring"], [("ring", False)])
        result, error, log, lines, tp = self.zoomed_choose([Card("not_rung")], [], {}, product=True,
                                                           attempt={"state": "pressed"})
        self.assertIsInstance(error, Stop)  # a recorded first attempt: no outcome, nothing pressed
        self.assertIsNone(tp.scan.outcome)
        self.assertFalse([s for s in log if isinstance(s, tuple) and s[0] == "ring"])

    def test_zoomed_already_at_the_scan_point_skips_its_teleport_only(self):
        # 12-11 16:57: a run continued at 星梦群屿·主岛 stopped at the point's pillar, covered by the character's marker
        for already, transports in ((cm.SCAN_POINT, []), (None, [cm.SCAN_POINT])):
            with self.subTest(already=already):
                with patch.object(FakeRun, "already", already):
                    result, error, log, lines, tp = self.zoomed_choose([RUNG] * 4, list("abcdefgh"), {},
                                                                       at_hub="after_teleport", product=True)
                self.assertIsNone(error)
                self.assertEqual([s[1] for s in log if isinstance(s, tuple) and s[0] == "transport"], transports)
                self.assertEqual(tp.run.rung_at, [cm.SCAN_POINT])
                self.assertEqual(log.index(("already_at", cm.SCAN_POINT)) < log.index(("ring", True)), True)

    # -- the travel to 星海 (risk 549) --

    @staticmethod
    def steps(log):
        return [s if isinstance(s, str) else s[:2] for s in log if s in ("card", "leave", "clean_hud", "at_point")
                or isinstance(s, tuple) and s[0] in ("open_map", "region", "transport", "ring", "at_point")]

    def test_the_product_travels_from_another_region_straight_to_the_hub_for_the_first_press(self):
        cards = [Card("not_rung"), RUNG, RUNG, RUNG]
        with patch.object(FakeRun, "__init__", _with_screens(["other", "hud", "hud"])):
            result, error, log, lines, tp = self.zoomed_choose(cards, list("abcdefgh"), {}, product=True,
                                                               at_hub="after_teleport", shown="纪念山地")
        self.assertIsNone(error)
        steps = self.steps(log)
        # switched on the map it opened, the card read there, the hub's teleport from that same map (no leave
        # before it), the arrival checked at the hub, then the flow as from the hub
        self.assertEqual(steps[:7], [("open_map", None), ("region", "星海"), "card", ("transport", "无界枢纽"),
                                     "clean_hud", "at_point", ("ring", False)])
        self.assertEqual([s[1] for s in log if isinstance(s, tuple) and s[0] == "transport"],
                         ["无界枢纽", cm.SCAN_POINT])
        self.assertEqual(tp.travelled_from, ("纪念山地", None))  # the hub's teleport carries the region it left
        self.assertEqual(tp.run.rung_at, ["无界枢纽", cm.SCAN_POINT])
        self.assertEqual([line["shown"] for line in lines if line["kind"] == "travel"], ["纪念山地"])

    def test_the_product_travels_to_the_hub_with_a_rung_card_and_not_at_all_on_three_souls(self):
        result, error, log, lines, tp = self.zoomed_choose([RUNG] * 4, list("abcdefgh"), {}, product=True,
                                                           at_hub="after_teleport", shown="纪念山地")
        self.assertIsNone(error)
        self.assertEqual([s[1] for s in log if isinstance(s, tuple) and s[0] == "transport"],
                         ["无界枢纽", cm.SCAN_POINT])
        self.assertEqual(tp.travelled_from[0], "纪念山地")
        self.assertEqual(tp.run.rung_at, [cm.SCAN_POINT])
        three = Card("rung", 30, ((3, 3), (30, 30), (100, 100)))
        result, error, log, lines, tp = self.zoomed_choose([three], [], {}, product=True, shown="纪念山地")
        self.assertEqual((result, error, tp.scan.outcome), (True, None, (cm.ALREADY, None)))
        self.assertEqual(self.steps(log), [("open_map", None), ("region", "星海"), "card", "leave"])

    def test_the_product_never_travels_from_home_or_an_unread_region_and_the_dev_choice_never_does(self):
        for shown, product, words in (("家园", True, crystal_scan.TRAVEL_REFUSED), (None, True,
                                      crystal_scan.TRAVEL_REFUSED), ("纪念山地", False, "不切换地区")):
            with self.subTest(shown=shown, product=product):
                result, error, log, lines, tp = self.zoomed_choose([Card("not_rung")], [], {}, product=product,
                                                                   shown=shown)
                self.assertIsInstance(error, Stop)
                self.assertIn(words, str(error))
                self.assertEqual(self.steps(log), [("open_map", None), "leave"])  # the map left, nothing else

    def test_a_travel_whose_arrival_is_not_the_hub_stops_without_a_second_teleport_or_a_bell(self):
        result, error, log, lines, tp = self.zoomed_choose([Card("not_rung")], [], {}, product=True, at_hub=False,
                                                           shown="纪念山地")
        self.assertIsInstance(error, Stop)
        self.assertIn("传送之后", str(error))
        self.assertEqual(self.steps(log), [("open_map", None), ("region", "星海"), "card", ("transport", "无界枢纽"),
                                           "clean_hud", "at_point"])

    def test_the_entry_takes_choose(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        with patch.object(crystal_scan, "run", return_value=True) as scan:
            self.assertTrue(crystal_route.run(rt, {"kind": "android_crystal_route", "scan": "choose"}))
        scan.assert_called_once_with(rt, "choose")
        self.assertFalse(crystal_scan.run(rt, "walk"))


class CrystalWalkTests(unittest.TestCase):
    """walk=N:M (android.crystal_walk, walking lead 44, the orchestrator's decision 4 of 12-08): route N's points
    0..M with the walker's own rules, floats allowed only as the float plan admits; nothing else sent."""

    def test_the_account_is_told_first_and_an_unknown_one_walks_nothing(self):
        # risk 557: the walker's per-account 星海 reference needs the account (teleport_look.identify_account, as look=)
        from android.teleport import Stop

        def unknown(rt):
            raise Stop("左下角没有读到 UID，不知道是哪个账号的任务栏记录，没有开始", [])
        for identified in (unknown, False):
            with self.subTest(identified=identified):
                result = self.run_walk("2:12", identified=identified)
                self.assertFalse(result[0])
                self.assertEqual(result[1], [])  # no walker made

    def test_the_spec_is_a_route_and_a_last_point(self):
        from android import crystal_walk as cw
        self.assertEqual(cw.parse("2:12"), (2, 0, 12))
        self.assertEqual(cw.parse(" 2 : 12 "), (2, 0, 12))
        self.assertEqual(cw.parse("2:12-16"), (2, 12, 16))  # lead 46: from point K
        self.assertEqual(cw.parse("2: 13 - 16"), (2, 13, 16))
        for bad in ("2", "0:3", "9:3", "2:0", "x:1", "2:12:1", "", None, "-2:3", "2:16-12", "2:12-12", "2:-3"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cw.parse(bad)

    def test_the_cut_keeps_points_0_to_m_and_refuses_what_the_float_plan_refuses(self):
        from android import crystal_walk as cw
        from navigation.models import NavigationError, load_route
        route = load_route(RESOURCE, "xinghai_crystal_2")
        goals = cw.goals_for(route, 12)
        self.assertEqual(len(goals), 13)
        self.assertEqual((goals[3].jump, goals[3].jump_mode), (True, "single"))
        self.assertEqual((goals[12].jump, goals[12].jump_mode, goals[12].x, goals[12].y), (True, "float", 804.8, 1071.5))
        self.assertEqual(len(cw.goals_for(route, 3)), 4)
        with self.assertRaises(ValueError):
            cw.goals_for(route, len(route.points))
        # route 7's point 25: a 17.09 u float, beyond the 3.0 s bound (not a ground float); route 1's 37 (15.58 u) is
        # one since 12-10 13:3x (move.GROUND_FLOATS, up to 3.9 s) and plans
        with self.assertRaises(NavigationError):
            cw.goals_for(load_route(RESOURCE, "xinghai_crystal_7"), 25)
        self.assertEqual(len(cw.goals_for(load_route(RESOURCE, "xinghai_crystal_1"), 37)), 38)
        # from point K: points K..M; never from a jump or float point
        goals = cw.goals_for(route, 21, 13)
        self.assertEqual((len(goals), goals[0].x, goals[0].y), (9, 805.5, 1072.5))
        for first in (12, 3):
            with self.subTest(first=first), self.assertRaises(ValueError):
                cw.goals_for(route, 21, first)

    def run_walk(self, value, outcome="arrived", float_cap=None, identified=True):
        from android import crystal_walk as cw
        from android.move import WalkResult
        made = []

        class FakeWalker:
            def __init__(self, io, reader, **options):
                made.append(options)

            def walk(self, goals, hint, timeout, start_radius=None):
                from android import move as _move
                made[-1].update(goals=goals, hint=hint, timeout=timeout, start_radius=start_radius,
                                cap=_move.longest_hold(None, made[-1].get("limits")), product=_move.FLOAT_MAX_HOLD_S,
                                arrival=getattr(self, "arrival_from", "unset"))
                return WalkResult(outcome, "已到达" if outcome == "arrived" else "停下", (804.8, 1071.4))

        logs, shown = [], []
        rt = SimpleNamespace(stopped=False, log=lambda text, **k: logs.append(text))
        with tempfile.TemporaryDirectory() as folder, \
                patch("android.paths.android_output_dir", lambda *parts: Path(folder)), \
                patch("android.move.Walker", FakeWalker), patch("android.minimap.MinimapReader", lambda m: m), \
                patch("android.walk_diagnostics.DiagnosticIo", lambda rt, f: SimpleNamespace(folder=f, record=lambda *a: None)), \
                patch.object(cw, "capture_after", lambda rt, io: 4), \
                patch("android.teleport_look.identify_account", side_effect=identified if callable(identified)
                      else (lambda rt: identified)), \
                patch.object(cw, "announce", lambda rt, text: shown.append(text)), \
                patch("android.device.android_user_stop", lambda: False):
            ok = cw.run(rt, value) if float_cap is None else cw.run(rt, value, float_cap=float_cap)
        return ok, made, logs, shown

    def test_the_walk_goes_with_jumps_and_floats_from_point_0_and_reports(self):
        ok, made, logs, shown = self.run_walk("2:12")
        self.assertTrue(ok)
        self.assertEqual(len(made), 1)
        options = made[0]
        self.assertEqual((options["allow_jump"], options["allow_float"], options["map_id"]), (True, True, "starsea"))
        self.assertEqual(len(options["goals"]), 13)
        self.assertEqual(options["hint"], (834.33, 1019.07))
        self.assertEqual(options["start_radius"], 9)
        self.assertIsNone(options["arrival"])  # from point 0: no point before it (move.STUCK_STALLS)
        self.assertIn("截图 4 张", shown[-1])
        self.assertFalse(self.run_walk("2:12", outcome="stopped")[0])

    def test_a_walk_from_point_k_starts_there_with_the_mid_route_radius(self):
        from android import crystal_walk as cw
        ok, made, logs, shown = self.run_walk("2:13-21")
        self.assertTrue(ok)
        options = made[0]
        self.assertEqual(len(options["goals"]), 9)
        self.assertEqual(options["hint"], (805.5, 1072.5))
        self.assertEqual(options["start_radius"], cw.MID_START_RADIUS)
        from navigation.models import load_route
        from android.move import route_goals
        from android.paths import RESOURCE_ROOT
        twelve = route_goals(load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2"))[12]
        self.assertEqual(options["arrival"], twelve)  # the arrival segment of point 13 (move.STUCK_STALLS)
        self.assertIn("第 13–21 个点", shown[-1])

    def test_a_refused_cut_constructs_no_walker(self):
        for value in ("7:30", "2:99", "2:x", "2:12-16"):
            with self.subTest(value=value):
                ok, made, logs, shown = self.run_walk(value)
                self.assertFalse(ok)
                self.assertEqual(made, [])
                self.assertTrue(any("没有执行" in text for text in logs))
                self.assertEqual(shown, [])

    def test_the_route_entry_dispatches_walk_alone(self):
        rt = SimpleNamespace(stopped=False, log=lambda *a, **k: None)
        seen = []
        with patch("android.crystal_walk.run",
                   lambda rt, value, float_cap=None, steer=None: seen.append(steer) or value == "2:12") as _run:
            self.assertTrue(crystal_route.run(rt, {"kind": "android_crystal_route", "walk": "2:12"}))
            # lead 82 (risk 807): steer=chain only with walk, passed through
            self.assertTrue(crystal_route.run(rt, {"kind": "android_crystal_route", "walk": "2:12", "steer": "chain"}))
            self.assertEqual(seen, [None, "chain"])
            self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", "steer": "chain"}))
            self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", "route": "2", "steer": "chain"}))
            self.assertEqual(seen, [None, "chain"])
            self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", "walk": "2:12", "scan": "card"}))

    def test_float_cap_only_lowers_the_bound_for_one_dev_walk(self):
        # the orchestrator 12-10 10:5x (walking lead 58): the step-forward rule first flown where a miss lands on
        # ground, route 3's 32 -> 33 (13.30 u) under a lower bound
        from android import crystal_walk as cw, move
        product = move.FLOAT_MAX_HOLD_S
        for outcome in ("arrived", "stopped"):
            ok, made, logs, shown = self.run_walk("3:31-33", outcome=outcome, float_cap="2.85")
            self.assertEqual(ok, outcome == "arrived")
            self.assertEqual(made[0]["cap"], 2.85)  # the route check and the walker both under it
            self.assertEqual((made[0]["product"], move.FLOAT_MAX_HOLD_S), (product, product))  # never lowered
            self.assertIn("漂浮上限 2.85 秒", shown[-1])
        self.assertEqual(len(made[0]["goals"]), 3)
        self.assertEqual(self.run_walk("3:31-33")[1][0]["cap"], product)  # no option: the product bound
        for value in ("3.0", "3.5", "1.9", "x", ""):
            with self.subTest(value=value):
                ok, made, logs, shown = self.run_walk("3:31-33", float_cap=value)
                self.assertFalse(ok)
                self.assertEqual(made, [])
                self.assertTrue(any("没有执行" in text for text in logs))
                self.assertEqual(move.FLOAT_MAX_HOLD_S, product)
        # so low that 32 -> 33 is more than the step-forward can make up: the route check refuses, no walker
        ok, made, logs, shown = self.run_walk("3:31-33", float_cap="2.0")
        self.assertEqual((ok, made), (False, []))
        self.assertEqual(move.FLOAT_MAX_HOLD_S, product)
        self.assertEqual(cw.FLOAT_CAP_MIN_S, 2.0)

    def test_float_cap_is_refused_outside_a_dev_walk(self):
        rt = SimpleNamespace(stopped=False, log=lambda *a, **k: None)
        seen = []
        with patch("android.crystal_walk.run", lambda rt, value, float_cap=None, steer=None: seen.append(float_cap) or True), \
                patch.object(crystal_route, "Run", side_effect=AssertionError("the route ran")):
            self.assertTrue(crystal_route.run(rt, {"kind": "android_crystal_route", "walk": "3:31-33",
                                                   "float_cap": "2.85"}))
            for options in ({"float_cap": "2.85"}, {"route": "3", "float_cap": "2.85"},
                            {"look": "无界枢纽", "float_cap": "2.85"}):
                self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", **options}))
        self.assertEqual(seen, ["2.85"])
        for path in ("build/android/interface-overlay.json", "resource_android/pipeline/android_entries.json",
                     "agent/android/task_actions.py", "client/src-tauri/src/commands/android_run.rs"):
            full = Path(__file__).resolve().parents[1] / path
            if full.exists():
                self.assertNotIn("float_cap", full.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()

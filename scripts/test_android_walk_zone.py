"""Candidate zones (agent/android/walk_zone.py, walk_track.Tracker.candidate_zone, risk 1007): the zone's geometry and
its refusals, the tracker's rule inside a zone (a candidate judged as a trusted reading, smooth besides), nothing
changed outside, route 2's recorded patterns as literal synthetic data, the two-track pattern pinned as a known bound.
Synthetic tracks on fake time only. python/python.exe -B scripts/test_android_walk_zone.py. No device, no frames."""
from __future__ import annotations

import copy
import math
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import walk_routes, walk_track as wt, walk_zone as wz  # noqa: E402
from android.walk_position import CANDIDATE_READING, TRUSTED_READING, TrackedPosition  # noqa: E402
from android.walk_track import Observation, Tracker  # noqa: E402
from android.walk_zone import ZONE_HALF_WIDTH_U, ZONE_SPREAD_U, Zone, Zones, off_line  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402
from android_test_support.track import TICK_S  # noqa: E402

UPDATE_S = 0.2  # the minimap's ~5 Hz (lead 97)
ROUTE = walk_routes.ZONES["xinghai_crystal_2"]
(STOP, START, END_I, _), = walk_routes.STRETCHES["xinghai_crystal_2"]
P38, P39, P40, P41 = (876.6, 955.65), (889.3, 946.1), (899.5, 938.4), (904.1, 935.25)
P42, P43 = (874.0, 945.0), (841.2, 954.7)


def wobble(i: int) -> float:
    """Deterministic sideways noise within +-0.3 u."""
    return 0.3 * math.sin(i * 1.7)


def along(points, d):
    """The position ``d`` u along the polyline ``points`` (on past its end along the last piece) and the piece's unit
    vector."""
    for i, (a, b) in enumerate(zip(points, points[1:])):
        length = math.dist(a, b)
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        if d <= length or i == len(points) - 2:
            return (a[0] + u[0] * max(d, 0.0), a[1] + u[1] * max(d, 0.0)), u
        d -= length


def walk(tracker, points, t0, seconds, speed=6.5, trusted=False, side=None, start_d=0.0, ahead=None):
    """Run along ``points`` from ``start_d`` for ``seconds``: a reading every tick, new every UPDATE_S (the character's
    position at the update, ``side(t)`` u to its left besides the wobble, ``ahead(t)`` u on), repeated between. Returns
    [(t, verdict, reading, true position)], the end time."""
    out, t, shown, update = [], t0, None, None
    tracker.push(t0, wt.RUN)
    while t + TICK_S <= t0 + seconds + 1e-9:
        t += TICK_S
        k = math.floor((t - t0) / UPDATE_S + 1e-9)
        true, u = along(points, start_d + speed * (t - t0))
        if k != update:
            update = k
            if ahead and ahead(t):
                true_shown, u = along(points, start_d + speed * (t - t0) + ahead(t))
                shown = (round(true_shown[0], 2), round(true_shown[1], 2))
                out.append((t, tracker.observe(Observation(t, shown, trusted, 0.95, None)), shown, true))
                continue
            offset = wobble(k) + (side(t) if side else 0.0)
            shown = (round(true[0] - u[1] * offset, 2), round(true[1] + u[0] * offset, 2))
        out.append((t, tracker.observe(Observation(t, shown, trusted, 0.95, None)), shown, true))
    return out, t


def anchored(at, t=0.0, zones=()):
    tracker = Tracker()
    for points in zones:
        tracker.candidate_zone(points)
    tracker.anchor(t, at)
    return tracker


class GeometryTests(unittest.TestCase):
    zone = Zone(((0.0, 0.0), (10.0, 0.0), (10.0, 10.0)))

    def test_the_band_ends_exactly_at_the_declared_ends(self):
        for p, inside in (((0.0, 0.0), True), ((-0.01, 0.0), False), ((5.0, ZONE_HALF_WIDTH_U), True),
                          ((5.0, -ZONE_HALF_WIDTH_U - 0.01), False), ((10.0, 10.0), True), ((10.0, 10.01), False),
                          ((11.5, 5.0), True), ((12.01, 5.0), False), ((5.0, 1.99), True)):
            self.assertEqual(self.zone.covers(p), inside, p)

    def test_a_line_crosses_only_over_a_length(self):
        for start, end, crosses in (
                ((-5.0, 0.0), (0.0, 0.0), False),  # ends exactly where the zone begins
                ((10.0, 10.0), (10.0, 20.0), False),  # begins exactly where it ends
                ((-5.0, 0.0), (0.5, 0.0), True), ((5.0, -5.0), (5.0, 5.0), True),  # into it; through it
                ((0.0, -5.0), (0.0, -ZONE_HALF_WIDTH_U), False),  # touches the band's corner only
                ((-3.0, 1.0), (3.0, 1.0), True), ((20.0, 0.0), (30.0, 0.0), False),
                ((5.0, 3.0), (5.0, 9.0), False),  # the inner wedge of the bend is outside both pieces' bands
                ((-1.0, 1.0), (1.0, 3.0), True),  # touches the band at one point in its middle (review round 1)
                ((-1.0, 0.0), (5e-10, 0.0), False), ((-1.0, 0.0), (2e-6, 0.0), True)):  # END_U at its own end
            self.assertEqual(self.zone.crosses(start, end), crosses, (start, end))

    def test_the_ends_are_exact_in_floating_point(self):  # review round 1
        self.assertTrue(Zone(((0.0, 0.0), (3.0, 2.0))).covers((3.0, 2.0)))
        self.assertFalse(Zone(((0.0, 0.0), (3.0, 4.0))).covers((3.0000000000000004, 4.0)))

    def test_route_2_zones_touch_the_stretch_at_its_ends_only(self):
        for *_, points in ROUTE:
            self.assertFalse(Zone(points).crosses(START, P38))
        self.assertEqual(ROUTE[0][3][-1], START)
        self.assertEqual(ROUTE[1][3][0], P38)
        both = tuple((p, legs) for _, _, legs, p in ROUTE)
        self.assertEqual(walk_routes.zones_for("xinghai_crystal_2", 35, 43), both)
        self.assertEqual(walk_routes.zones_for("xinghai_crystal_2", 35, 41), both[:2])  # C's legs end at 43
        self.assertEqual(walk_routes.zones_for("xinghai_crystal_2", 35, 40), both[:1])
        self.assertEqual(walk_routes.zones_for("xinghai_crystal_2", 35, 38), ())  # A serves the leg toward 39
        self.assertEqual(walk_routes.zones_for("xinghai_crystal_2", 40, 49), both[2:])
        self.assertEqual(walk_routes.zones_for("xinghai_crystal_1", 0, 49), ())

    def test_declarations_are_refused(self):
        for points in ((), ((1.0, 1.0),), ((1.0, 1.0), (1.0, 1.0)), ((0.0, 0.0), (math.nan, 1.0)),
                       ((0.0, 0.0), (math.inf, 1.0))):
            with self.assertRaises(ValueError):
                Zone(points)
        tracker = anchored((0.0, 0.0), zones=[((5.0, 0.0), (10.0, 0.0))])
        before = (tracker.estimate(0.0), tracker.stretching, dict(tracker.counts), len(tracker._zones.zones))
        with self.assertRaises(ValueError):  # a stretch over a declared zone
            tracker.stretch(0.0, (0.0, 0.0), (8.0, 0.0))
        self.assertEqual((tracker.estimate(0.0), tracker.stretching, dict(tracker.counts), len(tracker._zones.zones)),
                         before)
        tracker.stretch(0.0, (0.0, 0.0), (5.0, 0.0))  # ending exactly where the zone begins
        with self.assertRaises(ValueError):  # a zone over the open stretch
            tracker.candidate_zone(((2.0, 0.0), (4.0, 0.0)))
        tracker.candidate_zone(((5.0, 0.0), (9.0, 3.0)))  # beginning at its end
        with self.assertRaises(ValueError):  # at its end, but its band's starting edge runs along the stretch
            tracker.candidate_zone(((5.0, 0.0), (5.0, 9.0)))
        with self.assertRaises(ValueError):  # a crossing's stretch line through a zone
            TrackedPosition([(STOP, START, P38, P39)], [((860.0, 964.0), (870.0, 960.0))])
        TrackedPosition([(STOP, START, P38, P39)],
                        [Zone(p, legs) for p, legs in walk_routes.zones_for("xinghai_crystal_2", 35, 43)])

    def test_off_line_is_the_stretchs_test(self):
        pts = [(0.0, 0.0), (1.3, 0.0)]
        self.assertFalse(off_line(pts, (2.6, 1.4), 1.2, 1.5, 60.0))
        self.assertTrue(off_line(pts, (2.6, 1.6), 1.2, 1.5, 60.0))
        self.assertTrue(off_line(pts, (0.0, 0.0), 1.2, 1.5, 60.0))  # a reversal turns 180 deg
        self.assertFalse(off_line([(0.0, 0.0)], (0.0, 5.0), 1.2, 1.5, 60.0))  # no direction yet

    def test_one_track_is_the_spread_of_offsets_in_the_window(self):
        zones = Zones()
        zones.declare(((0.0, 0.0), (40.0, 0.0)))
        fixes = [(0.0, 0.0, -1.0), (0.5, 3.0, -0.625), (1.4, 9.0, 0.25)]  # binary-exact
        self.assertFalse(zones.off_track(fixes, (10.0, 0.25 - ZONE_SPREAD_U), 1.6))  # with the last fix only
        self.assertTrue(zones.off_track(fixes, (10.0, 0.25 - ZONE_SPREAD_U - 0.01), 1.6))
        self.assertTrue(zones.off_track(fixes, (10.0, 1.0), 1.45))  # the 0.5 s fix in the window: -0.625 .. 1.0
        self.assertFalse(zones.off_track(fixes, (10.0, 1.0), 1.55))  # out of it: 0.25 .. 1.0


class RuleTests(unittest.TestCase):
    LINE = ((0.0, 0.0), (40.0, 0.0))

    def test_in_a_zone_a_candidate_is_believed_and_keeps_the_estimate_fresh(self):
        tracker = anchored((0.0, 0.0), zones=[self.LINE])
        out, t = walk(tracker, self.LINE, 0.0, 3.0)
        self.assertEqual({v for _, v, _, _ in out}, {"accepted", "repeated"})
        est = tracker.estimate(t)
        self.assertEqual(est.state, wt.TRUSTED)
        self.assertLess(math.dist(est.position, out[-1][3]), 1.6)
        plain = anchored((0.0, 0.0))  # no zone: candidates only refine, the estimate goes stale
        out, t = walk(plain, self.LINE, 0.0, 3.0)
        self.assertNotIn("accepted", {v for _, v, _, _ in out})
        self.assertNotEqual(plain.estimate(t).state, wt.TRUSTED)

    def test_outside_the_zone_nothing_changes(self):
        rng = random.Random(5)
        for case in range(60):
            zones = [((rng.uniform(50, 60), rng.uniform(-5, 5)), (rng.uniform(70, 80), rng.uniform(-5, 5)))]
            a, b = anchored((0.0, 0.0), zones=zones), anchored((0.0, 0.0))
            trusted = [rng.random() < 0.5 for _ in range(40)]
            for i, ok in enumerate(trusted):  # everything stays before x 45: outside the zone
                t, p = 0.1 * (i + 1), (min(44.0, 0.6 * i + rng.uniform(-1, 1)), rng.uniform(-3, 3))
                if i % 9 == 0:
                    a.push(t, wt.RUN), b.push(t, wt.RUN)
                self.assertEqual(a.observe(Observation(t, p, ok, 0.9, None)),
                                 b.observe(Observation(t, p, ok, 0.9, None)), (case, i))
                self.assertEqual(a.estimate(t), b.estimate(t))
            self.assertEqual(a.counts, b.counts)

    def test_no_acceptance_outside_the_bounds_nor_against_I1(self):
        rng = random.Random(11)
        line = ((0.0, 0.0), (20.0, 0.0))
        for case in range(80):
            tracker, t = anchored((0.0, 0.0), zones=[line]), 0.0
            tracker.push(0.0, wt.RUN)
            x = 0.0
            for i in range(60):
                t += TICK_S * rng.choice((1, 1, 3, 8))
                x += rng.uniform(-0.5, 2.0)
                p = (x + rng.uniform(-6, 6) * (rng.random() < 0.2), rng.uniform(-3.5, 3.5))
                before = copy.deepcopy(tracker)
                verdict = tracker.observe(Observation(t, p, False, 0.95, None))
                if verdict == "accepted":
                    self.assertTrue(Zone(line).covers(p), (case, i, p))
                    self.assertTrue(before._consistent(p, t), (case, i, p))
                    self.assertFalse(before._zones.off_track(before._fixes, p, t), (case, i, p))
                if tracker.estimate(t).state == wt.LOST:
                    break

    def test_a_caller_cannot_raise_a_readings_trust(self):
        pos = TrackedPosition()
        pos.anchor((0.0, 0.0), 0.0)
        fix = Fix(1.0, 0.0, 0.95, None, 0.0, False, "outside_camera_cone")
        self.assertIn(pos.observe(None, fix, 0.2, kind=TRUSTED_READING), ("candidate", "refused"))
        self.assertFalse(pos.plausible(fix, (0.0, 0.0), 0.0, None))
        zoned = TrackedPosition(zones=[self.LINE])
        zoned.anchor((0.0, 0.0), 0.0)
        self.assertEqual(zoned.observe(None, fix, 0.2, kind=CANDIDATE_READING), "accepted")
        self.assertTrue(zoned.plausible(fix, (0.0, 0.0), 0.0, None))
        self.assertEqual(zoned.observe(None, fix, 0.4), "repeated")  # a standing look: the zone's repeat counts
        self.assertTrue(zoned.plausible(fix, (0.0, 0.0), 0.0, None))
        self.assertFalse(hasattr(Observation(0.0, None), "zone"))

    def test_the_stretch_reanchors_on_zone_candidates_as_on_trusted_readings(self):
        verdicts = {}
        for trusted in (True, False):
            tracker = anchored(START, zones=[ROUTE[1][3]])
            tracker.push(0.0, wt.RUN)
            tracker.stretch(0.0, START, P38)
            out, _ = walk(tracker, (START, P38, P39), 0.0, 4.5, trusted=trusted, side=lambda t: 0.0)
            verdicts[trusted] = [v for _, v, _, _ in out]
            self.assertIn("reanchored", verdicts[trusted])
        self.assertEqual(verdicts[True].index("reanchored"), verdicts[False].index("reanchored"))


class RecordedPatternTests(unittest.TestCase):
    """Route 2 as read on 12-11 (perception lead 104's evidence step), map coordinates and timings only."""

    def test_short_zone_the_estimate_is_trusted_at_the_stretchs_start(self):
        tracker = anchored(STOP, zones=[ROUTE[0][3]])
        out, t = walk(tracker, (STOP, START, P38), 0.0, 0.65, start_d=0.0)
        self.assertTrue(all(v in ("accepted", "repeated") for _, v, _, _ in out), out)
        self.assertEqual(tracker.estimate(t).state, wt.TRUSTED)
        tracker.stretch(t, START, P38)  # the naming rule unchanged: a TRUSTED estimate
        self.assertTrue(tracker.stretching)

    def test_long_zone_to_41_with_single_update_spikes(self):
        points = ROUTE[1][3]
        tracker = anchored(P38, zones=[points])
        spikes = (2.1, 4.7)  # s: ~14 u along (the spike lands in the zone), ~2 u before 41 (it lands past the end)
        hit = lambda t: any(a <= t < a + UPDATE_S for a in spikes)  # noqa: E731
        out, t = walk(tracker, points, 0.0, 5.0, ahead=lambda t: 6.1 if hit(t) else 0.0)
        spiked = [v for tt, v, _, _ in out if hit(tt)]
        self.assertTrue(spiked and set(spiked) <= {"rejected", "rejected_again", "refused", "repeated"}, spiked)
        self.assertIn("rejected", spiked)
        self.assertIn("refused", spiked)
        after = [v for tt, v, _, _ in out if spikes[0] + UPDATE_S + 1e-6 <= tt < spikes[1]]
        self.assertIn("accepted", after)
        self.assertNotEqual(tracker.estimate(t).state, wt.LOST)
        tracker.lifted(t)
        last = out[-1][2]  # the arrival look: the same reading, standing
        self.assertEqual(tracker.observe(Observation(t + 0.6, last, False, 0.95, None)), "repeated")
        self.assertLess(math.dist(tracker.estimate(t + 0.6).position, P41), 1.35 + 1.2)


class TwoTrackKnownBoundTests(unittest.TestCase):
    """Pinned (risk 1007's known bound): two parallel tracks 2.3-4.2 u apart inside a zone, both inside its band where
    they can be (the right one at -gap/2 beside the line, the wrong one at +gap/2), end in refusals or lost: a reading
    on the wrong track is never believed -- with history, just after an anchor, just after a stretch's re-anchor."""
    LINE = ((0.0, 0.0), (60.0, 0.0))

    def flips(self, seed):
        rng = random.Random(seed)
        gap, runs, t, far = rng.uniform(2.3, 4.2), [], 0.0, rng.random() < 0.5
        while t < 8.0:
            length = rng.uniform(0.2, 2.0)
            runs.append((t, t + length, far))
            t, far = t + length, not far
        return gap, lambda now: next((gap if f else 0.0) for a, b, f in runs if a <= now < b)

    def readings(self, tracker, gap, side, t0, start_x, seconds=4.0):
        """5 Hz readings at 6.5 u/s along y = -gap/2 (+ side(t)), each read at three 13 Hz ticks; wrong ones counted."""
        wrong_accepted, t = [], t0
        for k in range(int(seconds / UPDATE_S)):
            x = start_x + 6.5 * UPDATE_S * (k + 1)
            far = side(t - t0)
            shown = (round(x, 2), round(-gap / 2 + far + wobble(k) / 3, 2))
            for tick in range(3):
                t = t0 + UPDATE_S * (k + 1) + tick * TICK_S
                verdict = tracker.observe(Observation(t, shown, False, 0.95, None))
                if far and verdict in ("accepted", "reanchored"):
                    wrong_accepted.append((round(t, 2), shown))
        return wrong_accepted, t

    def test_with_history_just_after_an_anchor_and_after_a_reanchor(self):
        for seed in range(60):
            gap, side = self.flips(seed)
            for entry in ("history", "anchor", "reanchor"):
                tracker = Tracker()
                tracker.candidate_zone(self.LINE)
                tracker.anchor(0.0, (-1.3 if entry == "reanchor" else 0.0, -gap / 2))
                tracker.push(0.0, wt.RUN)
                t0, x0 = 0.0, 0.0
                if entry == "history":
                    _, t0 = self.readings(tracker, gap, lambda t: 0.0, 0.0, 0.0, seconds=1.0)
                    x0 = 6.5
                elif entry == "reanchor":  # a stretch ending where the zone begins, re-anchored on the right track
                    tracker.stretch(0.0, (-1.3, -gap / 2), (0.0, -gap / 2))
                    _, t0 = self.readings(tracker, gap, lambda t: 0.0, 0.0, -1.3, seconds=2.0)
                    self.assertFalse(tracker.stretching, seed)
                    x0 = 11.7
                wrong, t = self.readings(tracker, gap, side, t0, x0)
                self.assertEqual(wrong, [], (seed, entry, round(gap, 2)))

    def test_the_review_sequences_are_refused(self):  # review round 1's counterexamples, literally
        tracker = Tracker()
        tracker.candidate_zone(((0.0, 0.0), (40.0, 0.0)))
        tracker.anchor(0.0, (0.0, -1.15))
        tracker.push(0.0, wt.RUN)
        lateral = (-1.45, -0.85, 0.85, 1.45, 0.85, -0.85)
        verdicts = [tracker.observe(Observation(0.2 * (k + 1), (1.3 * (k + 1), lateral[k % 6]), False, 0.95, None))
                    for k in range(12)]
        self.assertTrue(all(v != "accepted" for k, v in enumerate(verdicts) if lateral[k % 6] > 0), verdicts)
        tracker = Tracker()
        tracker.candidate_zone(((0.0, 0.0), (40.0, 0.0)))
        tracker.anchor(0.0, (0.0, -1.15))
        tracker.push(0.0, wt.RUN)
        verdicts = [tracker.observe(Observation(0.2 * (k + 1), (1.4 * (k + 1), 1.15), False, 0.95, None))
                    for k in range(10)]
        self.assertNotIn("accepted", verdicts)
        self.assertEqual(tracker.estimate(2.0).state, wt.LOST)


class FollowUpTests(unittest.TestCase):
    """The follow-up review's sequences, literally (fixed with these tests, not re-sent)."""

    def tracker(self, points, at, t=0.0):
        tracker = Tracker()
        tracker.candidate_zone(points)
        tracker.anchor(t, at)
        tracker.push(t, wt.RUN)
        return tracker

    def test_a_bend_does_not_hide_a_jump(self):
        tracker = self.tracker(((0.0, 0.0), (9.1, 0.0), (9.1, 1.15)), (0.0, -1.15), 0.2)
        for k in range(1, 7):
            self.assertEqual(tracker.observe(Observation(0.2 + 0.2 * k, (1.3 * k, -1.15), False, 0.95, None)),
                             "accepted")
        self.assertNotEqual(tracker.observe(Observation(1.6, (8.9, 1.15), False, 0.95, None)), "accepted")

    def test_the_spread_bound_is_exact(self):
        tracker = self.tracker(((0.0, 0.0), (15.0, 20.0)), (0.0, 2.5))  # the anchor exactly 1.5 u beside the line
        self.assertEqual(tracker.observe(Observation(0.4, (1.5, 2.0), False, 0.95, None)), "accepted")
        zones = Zones()
        zones.declare(((0.0, 0.0), (10.0, 0.0)))
        self.assertFalse(zones.off_track([(0.0, 0.0, -0.75)], (1.0, ZONE_SPREAD_U - 0.75), 0.5))
        self.assertTrue(zones.off_track([(0.0, 0.0, -0.75)], (1.0, ZONE_SPREAD_U - 0.75 + 1e-9), 0.5))
        fixes = [(0.0, 0.0, -0.75), (1.0, 2.0, 0.0)]  # the first exactly ZONE_WINDOW_S old: still in the window
        self.assertTrue(zones.off_track(fixes, (3.0, 0.76), 1.0))
        self.assertFalse(zones.off_track(fixes, (3.0, 0.76), 1.0 + 1e-9))

    def test_crossing_is_exact_and_symmetric(self):
        zone = Zone(((0.0, 0.0), (3.0, 4.0)))
        self.assertTrue(zone.crosses((-3.0, -3.0), (-1.0, 3.0)))  # touches the band's corner mid-stretch
        self.assertTrue(zone.crosses((-3.0, -3.0), (-1.0, 2.9999999999999996)))
        line = Zone(((0.0, 0.0), (10.0, 0.0)))
        for start, end in (((1e-6, 0.0), (-1.0, 0.0)), ((-1.0, 0.0), (1e-6, 0.0))):
            self.assertFalse(line.crosses(start, end))
        for start, end in (((1e-7 + 1e-6, 0.0), (-1.0, 0.0)), ((-1.0, 0.0), (1e-7 + 1e-6, 0.0))):
            self.assertTrue(line.crosses(start, end))  # past END_U


class LegTests(unittest.TestCase):
    """Zones bound to route legs (risk 1011): position bounds first, the leg second; declaration order never matters;
    route 2's fold at 41 (synthetic, map coordinates and timings only). ``wz`` is swapped for mutants (Mutations)."""

    B_LEGS, C_LEGS = (39, 40, 41), (42, 43)

    def fold(self, order, legged=True, spikes=(0.6, 1.4)):  # on minimap updates
        """40 -> 41 on leg 41 (candidates), a standing look at 41, then leg 42: 11 u along 41 -> 42 with two
        single-update spikes (6.45 and 5.70 u ahead, v2117's sizes). Returns ([(t, verdict)], the tracker, the walk
        off 41's start time)."""
        zones = wz.Zones()
        b, c = ROUTE[1][3], ROUTE[2][3]
        declared = {"B": wz.Zone(b, self.B_LEGS if legged else None), "C": wz.Zone(c, self.C_LEGS if legged else None)}
        tracker = Tracker(zones)
        for key in order:
            tracker.candidate_zone(declared[key])
        zones.on_leg(41)
        tracker.anchor(0.0, P40)
        out, t = walk(tracker, (P40, P41, b[-1]), 0.0, math.dist(P40, P41) / 6.5)
        tracker.lifted(t)
        look = out[-1][2]
        for _ in range(10):  # the arrival look stands at 41 (leg 41: zone B judges it)
            t += 0.1
            out.append((t, tracker.observe(Observation(t, look, False, 0.9, None)), look, None))
        zones.on_leg(42)
        t0, sizes = t, dict(zip(spikes, (6.45, 5.70)))
        spike = lambda tt: next((v for a, v in sizes.items() if a <= tt - t0 < a + UPDATE_S), 0.0)  # noqa: E731
        more, t = walk(tracker, (P41, P42), t, 11.0 / 6.5, ahead=spike)
        return [(tt, v, spike(tt) > 0.0) for tt, v, _, _ in out + more], tracker, t0

    def test_the_fold_at_41_keeps_one_track_and_refuses_only_the_spikes(self):
        out, tracker, t0 = self.fold(("B", "C"))
        spiked = {v for _, v, spiked in out if spiked}
        self.assertTrue("rejected" in spiked and spiked <= {"rejected", "rejected_again", "repeated"}, spiked)
        self.assertTrue(all(v in ("accepted", "repeated") for _, v, spiked in out if not spiked),
                        [(round(t, 2), v) for t, v, spiked in out if not spiked and v not in ("accepted", "repeated")])
        self.assertGreater(sum(v == "accepted" for t, v, _ in out if t > t0), 6)
        self.assertEqual(tracker.estimate(out[-1][0]).state, wt.TRUSTED)

    def test_an_arrival_beside_the_new_line_rejects_the_next_leg_a_known_bound(self):  # risk 1012, review round 1
        b, c = ROUTE[1][3], ROUTE[2][3]
        zones = wz.Zones()
        tracker = Tracker(zones)
        for points, legs in ((b, self.B_LEGS), (c, self.C_LEGS)):
            tracker.candidate_zone(wz.Zone(points, legs))
        zones.on_leg(41)
        tracker.anchor(0.0, P40)
        tracker.push(0.0, wt.RUN)
        tracker.lifted(0.8)
        arrival = (904.60, 934.03)  # 1.32 u from 41, -0.72 u beside B's line, +1.01 u beside C's
        self.assertEqual(tracker.observe(Observation(1.8, arrival, False, 0.9, None)), "accepted")
        zones.on_leg(42)
        tracker.push(1.8, wt.RUN)
        length = math.dist(P41, P42)
        u = ((P42[0] - P41[0]) / length, (P42[1] - P41[1]) / length)
        n = (-u[1], u[0])  # left of travel along 41 -> 42
        verdicts = []
        for k in range(6):  # 0.60 u to the right of C's line, 1.3 u apart every 0.2 s: within the readings' range
            d = 0.65 + 1.3 * k
            here = (P41[0] + u[0] * d - n[0] * 0.60, P41[1] + u[1] * d - n[1] * 0.60)
            verdicts.append(tracker.observe(Observation(2.1 + 0.2 * k, here, False, 0.9, None)))
        self.assertEqual(verdicts, ["rejected"] * 6)  # the last believed fix stays in the one track, beside C's line
        self.assertEqual((tracker.estimate(3.1).state, tracker.estimate(3.1).why), (wt.LOST, "rejections"))

    def test_declaration_order_gives_the_same_verdicts(self):
        self.assertEqual(self.fold(("B", "C"))[0], self.fold(("C", "B"))[0])
        self.assertEqual(self.fold(("B", "C"), legged=False)[0], self.fold(("C", "B"), legged=False)[0])

    def test_without_legs_the_fold_measures_against_the_wrong_line(self):  # the failure the legs remove
        out = self.fold(("C", "B"), legged=False)[0]
        self.assertTrue(any(v == "rejected" for _, v, spiked in out if not spiked))

    def test_the_leg_change_at_41(self):
        b, c = ROUTE[1][3], ROUTE[2][3]
        zones = wz.Zones()
        for points, legs in ((c, self.C_LEGS), (b, self.B_LEGS)):
            zones.declare(wz.Zone(points, legs))
        past = b[-1]  # 1.35 u past 41 along 40 -> 41: B's band only
        back = (P41[0] + (P42[0] - P41[0]) * 0.1, P41[1] + (P42[1] - P41[1]) * 0.1)  # 3.2 u along 41 -> 42: both
        for leg, at_past, at_back in ((None, False, False), (41, True, True), (42, False, True), (40, True, True),
                                      (44, False, False)):
            zones.on_leg(leg)
            self.assertEqual((zones.covers(past), zones.covers(back)), (at_past, at_back), leg)
        zones.on_leg(42)  # judged beside C's line only: B's 40 -> 41 offsets would differ by 0.28 u per u
        fixes = [(0.0, *P41), (0.5, *back)]
        ahead = (P41[0] + (P42[0] - P41[0]) * 0.2, P41[1] + (P42[1] - P41[1]) * 0.2)
        self.assertFalse(zones.off_track(fixes, ahead, 0.9))
        with self.assertRaises(ValueError):
            zones.off_track(fixes, past, 0.9)  # not in a zone acting on leg 42

    def test_a_wrong_leg_or_a_place_outside_the_band_is_as_no_zone(self):
        b = ROUTE[1][3]
        cases = {"wrong leg": (b, 42, 0.0), "outside the band": (b, 41, 2.6), "no legs told": (b, None, 0.0)}
        for case, (points, leg, side) in cases.items():
            with self.subTest(case=case):
                runs = []
                for zoned in (True, False):
                    zones = wz.Zones()
                    tracker = Tracker(zones)
                    if zoned:
                        tracker.candidate_zone(wz.Zone(points, self.B_LEGS))
                        zones.on_leg(leg)
                    tracker.anchor(0.0, P38)
                    out, t = walk(tracker, points, 0.0, 3.0, side=lambda t: side)
                    runs.append(([v for _, v, _, _ in out], tracker.counts, tracker.estimate(t)))
                self.assertEqual(runs[0], runs[1])
                self.assertNotIn("accepted", runs[0][0][1:])

    def test_overlapping_zones_on_one_leg_judge_beside_each_line(self):
        straight = wz.Zone(((0.0, 0.0), (20.0, 0.0)), (1,))
        slanted = wz.Zone(((0.0, 0.0), (20.0, 10.0)), (1,))
        for order in ((straight, slanted), (slanted, straight)):
            zones = wz.Zones()
            for zone in order:
                zones.declare(zone)
            zones.on_leg(1)
            fixes = [(0.0, 0.5, 0.0), (0.5, 1.0, 0.0)]
            self.assertTrue(zones.off_track(fixes, (4.0, 1.6), 0.9), order)  # 1.6 u beside y = 0, 0.13 u beside the
            self.assertFalse(zones.off_track(fixes, (4.0, 1.2), 0.9), order)  # slanted line's fixes: off by one

    def test_a_leg_bound_zone_is_refused_without_legs_and_kept_by_declare(self):
        for legs in ((), [None], (None, 3)):
            with self.assertRaises(ValueError):
                wz.Zone(((0.0, 0.0), (1.0, 0.0)), legs)
        with self.assertRaises(TypeError):
            wz.Zones().on_leg([1, 2])
        zones = wz.Zones()
        zones.declare(wz.Zone(((0.0, 0.0), (1.0, 0.0)), (7,)))
        self.assertEqual(zones.zones[0].legs, frozenset({7}))
        self.assertFalse(zones.covers((0.5, 0.0)))
        zones.on_leg(7)
        self.assertTrue(zones.covers((0.5, 0.0)))

    def test_route_2_zone_c(self):
        (_, _, legs_a, a), (_, _, legs_b, b), (low, high, legs_c, c) = ROUTE
        self.assertEqual((legs_a, legs_b, legs_c, low, high), ((39,), self.B_LEGS, self.C_LEGS, 41, 43))
        self.assertEqual(c[:2], (P41, P42))
        self.assertAlmostEqual(math.dist(P42, c[2]), 6.5, delta=0.01)
        cross = (c[2][0] - P42[0]) * (P43[1] - P42[1]) - (c[2][1] - P42[1]) * (P43[0] - P42[0])
        self.assertLess(abs(cross) / math.dist(P42, P43), 0.01)  # on 42 -> 43
        self.assertEqual(b[-2], P41)
        self.assertFalse(Zone(c).crosses(START, P38))


SERVES = "self.legs is None or (leg is not None and leg in self.legs)"
OFF_TRACK = "any(_spread_over(zone.piece_of(here), [here] + recent) for zone in acting)"
LEG_MUTATIONS = {
    "a zone acts on every leg": (Mutation("Zone.serves", SERVES, "True"),
                                 ["test_the_leg_change_at_41", "test_a_wrong_leg_or_a_place_outside_the_band_is_as_no_zone"]),
    "a zone acts on no leg's band": (Mutation("Zone.acts", "self.covers(p) and self.serves(leg)", "self.serves(leg)"),
                                     ["test_the_leg_change_at_41"]),
    "no leg serves all": (Mutation("Zone.serves", "leg is not None and leg in self.legs",
                                   "leg in self.legs or leg is None"),
                          ["test_a_wrong_leg_or_a_place_outside_the_band_is_as_no_zone"]),
    "the first zone judges alone": (Mutation("Zones.off_track", OFF_TRACK,
                                             "_spread_over(acting[0].piece_of(here), [here] + recent)"),
                                    ["test_overlapping_zones_on_one_leg_judge_beside_each_line"]),
    "the leg never kept": (Mutation("Zones.on_leg", "self.leg = leg", "pass"),
                           ["test_the_fold_at_41_keeps_one_track_and_refuses_only_the_spikes", "test_the_leg_change_at_41"]),
    "legs dropped on declaring": (Mutation("Zones.declare", "Zone(points.points, points.legs)", "Zone(points.points)"),
                                  ["test_a_leg_bound_zone_is_refused_without_legs_and_kept_by_declare"]),
}


class LegMutations(unittest.TestCase):
    def test_each_leg_rule_is_needed(self):
        global wz
        original = wz
        try:
            for name, (mutation, methods) in LEG_MUTATIONS.items():
                wz = load("walk_zone", "walk_zone_mutant", mutation)
                for method in methods:
                    result = unittest.TestResult()
                    LegTests(method).run(result)
                    self.assertTrue(result.failures, f"{name}: {method} did not fail an assertion "
                                                     f"({len(result.errors)} errors)")
        finally:
            wz = original
            sys.modules.pop("walk_zone_mutant", None)

if __name__ == "__main__":
    unittest.main()

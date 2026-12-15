"""What a pos=tracked walk records for the device runs (perception handover item 4's log list): the TrackedPosition's
readings, anchors and grants (walk_position, memory only, handed to its sink at each lift), walk_diagnostics.TrackLog's
"track" lines (a standing look's estimate before and after, the zones, the replayed spread) and the steered ticks'
fields (steer_tracked). A simulated route-2 walk (points 35-44, android_test_support.walk_steered CALIBRATED, the fake
clock) through crystal_walk.tracked carries every group of fields; each group's structural mutation is caught. Nothing
is decided on a record: a sink that raises is counted, the buffer's cap drops and counts. No device, no real time."""
from __future__ import annotations

import math
from pathlib import Path
import random
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from android import crystal_walk, steer_tracked, walk_diagnostics, walk_position  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android_test_support import hud, walk as sim, walk_steered as ws  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402
from navigation.models import load_route  # noqa: E402

ROUTE = load_route(ROOT / "resource", "xinghai_crystal_2")
P = lambda i: (ROUTE.points[i].x, ROUTE.points[i].y)  # noqa: E731
FIRST, LAST = 35, 44


def setUpModule():
    hud.pixel_free_frames()


def _near(p, poly, width):
    for a, b in zip(poly, poly[1:]):
        length = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        dx, dy = p[0] - a[0], p[1] - a[1]
        if -0.5 <= dx * ux + dy * uy <= length + 0.5 and abs(dx * uy - dy * ux) <= width:
            return True
    return False


class Route2(sim.Minimap):
    """Candidates as route 2's logs (the ridge from x 860.85 to 37, then 38 -> 42 and 1 u past it); trusted elsewhere."""

    def read(self, at, position):
        shown, kind = super().read(at, position)
        if kind == sim.TRUSTED and (_near(position, [(860.85, 963.7), P(37)], 6.0) or (
                _near(position, [P(38), P(39), P(40), P(41), P(42)], 6.0) and math.dist(position, P(36)) > 3.0)):
            return shown, sim.CANDIDATE
        return shown, kind


def simulate(seed=3):
    """The walk 35 -> 44 on the tracked chain; (io, the "track" lines' entries, the track records)."""
    random.seed(seed)
    world, clock = sim.World(P(FIRST), yaw=(seed * 37) % 360), sim.Clock()
    mm = Route2(update_s=0.2, phase=0.06, ridge=sim.Ridge(*sim.ROUTE2_RIDGE, tail=0.0, seed=seed))
    io = ws.SteeredIo(world, clock, minimap=mm, calibration=ws.CALIBRATED, seed=seed)
    goals, make, judge = crystal_walk.tracked(io, sim.FakeReader(world), ROUTE, crystal_walk.goals_for(ROUTE, LAST, FIRST),
                                              FIRST, LAST, clock=clock)
    io.judge = judge
    walker = make()
    io.result = walker.walk(goals, P(FIRST), 900.0, start_radius=9.0)
    make.flush()
    tracks = [record for kind, record in io.records if kind == "track"]
    return io, [entry for record in tracks for entry in record["entries"]], tracks


def check_ticks(tc, run):
    io, _, _ = run
    ticks = [tick for log in io.tick_logs for tick in log if "verdict" in tick]
    tc.assertTrue(ticks)
    tc.assertTrue(all("age" in tick and "reach" in tick for tick in ticks))
    tc.assertTrue(all(tick["reach"] is None or tick["reach"] > 0 for tick in ticks))
    tc.assertEqual(sum(1 for tick in ticks if tick.get("entered")), 1)  # the ridge stretch, entered once
    tc.assertEqual(sum(1 for tick in ticks if tick.get("crossed")), 1)


def check_looks(tc, run):
    _, entries, _ = run
    looks = [e for e in entries if e["kind"] == "read" and not e["held"]]
    tc.assertGreater(len(looks), 10)
    for e in looks[1:]:  # the first look stands before the anchor: nothing to measure it from
        tc.assertEqual(set(e) >= {"since_lift", "before", "after", "from_estimate_u", "repeat", "renewed"}, True, e)
        tc.assertIsNotNone(e["from_estimate_u"])
        tc.assertIn(e["before"]["state"], ("trusted", "coasting"))
        tc.assertIsNotNone(e["before"]["reach_u"])
    tc.assertTrue(any(e["renewed"] for e in looks))  # risk 1014's settled repeats happen on this walk
    tc.assertTrue(all(e["repeat"] == (e["verdict"] == "repeated") for e in looks[1:]))
    held = [e for e in entries if e["kind"] == "read" and e["held"]]
    tc.assertGreater(len(held), 100)  # the ticks' readings are there, with no look fields
    tc.assertTrue(all("before" not in e for e in held))
    tc.assertEqual(sum(1 for e in entries if e["kind"] == "anchor"), 1)  # the walker's first trusted fix


def check_zones(tc, run):
    _, entries, _ = run
    zoned = [z for e in entries if e["kind"] == "read" for z in e.get("zones", [])]
    tc.assertEqual({z["zone"] for z in zoned if z["acts"]}, {0, 1, 2})  # A, B and C all act on this walk
    tc.assertTrue(all(isinstance(z["side"], float) and abs(z["side"]) <= 2.0 + 1e-9 for z in zoned))
    tc.assertTrue(all(z.get("spread") is not None for z in zoned if z["acts"]))
    tc.assertTrue(all("spread" not in z for z in zoned if not z["acts"]))
    near41 = [e for e in entries if e["kind"] == "read" and e["fix"] and math.dist(e["fix"], P(41)) <= 3.0]
    tc.assertTrue(any({z["zone"] for z in e.get("zones", [])} == {1, 2} for e in near41))  # the fold: B's and C's


def check_grant(tc, run):
    _, entries, _ = run
    grants = [e for e in entries if e["kind"] == "grant"]
    tc.assertEqual([g["why"] for g in grants], ["granted"])
    tc.assertEqual(grants[0]["goal"], [round(P(39)[0], 2), round(P(39)[1], 2)])
    tc.assertEqual(grants[0]["state"], "trusted")
    tc.assertGreater(grants[0]["bound"], 4.0)
    tc.assertIsNotNone(grants[0]["reach_u"])


def check_parts(tc, run):
    io, _, tracks = run
    tc.assertEqual(io.result.outcome, "arrived")
    lifts = len(io.pushes) + len(io.steps) + len(io.floats)
    tc.assertIn(len(tracks), (lifts, lifts + 1))  # one part per lift (each lift has readings before it), the end's
    tc.assertEqual([t["part"] for t in tracks], list(range(1, len(tracks) + 1)))
    tc.assertTrue(all(t["dropped"] == 0 for t in tracks))


CHECKS = (check_ticks, check_looks, check_zones, check_grant, check_parts)


class RecordsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_ = simulate()

    def test_tick_fields(self):
        check_ticks(self, self.run_)

    def test_standing_looks(self):
        check_looks(self, self.run_)

    def test_zones_and_the_fold(self):
        check_zones(self, self.run_)

    def test_the_grant(self):
        check_grant(self, self.run_)

    def test_written_at_each_lift(self):
        check_parts(self, self.run_)

    def test_only_coordinates_times_verdicts_and_reasons(self):
        _, entries, _ = self.run_

        def leaves(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    yield from leaves(item)
            elif isinstance(value, list):
                for item in value:
                    yield from leaves(item)
            else:
                yield value
        words = {v for e in entries for v in leaves(e) if isinstance(v, str)}
        self.assertGreater(len(words), 5)
        self.assertLessEqual(words, {"read", "anchor", "grant", "granted", "trusted", "coasting", "lost", "none",
                                     "accepted", "repeated", "candidate", "rejected", "rejected_again", "refused",
                                     "unread", "duplicate", "invalid", "reanchored", "stretch", "pending",
                                     "no_time", "stretch_open", "not_trusted", "far_from_stop", "past_line_start"})


def walk_diagnostics_zone():
    from android.walk_zone import Zone
    return Zone(((0.0, 0.0), (10.0, 0.0)))


def _position(sink, crossing=None):
    pos = walk_position.TrackedPosition(crossings=[crossing] if crossing else (), sink=sink)
    pos.anchor((0.0, 0.0), 1.0)
    return pos


class SinkTests(unittest.TestCase):
    def test_the_cap_drops_and_counts_and_a_failing_sink_is_counted(self):
        written = []
        module = sys.modules[walk_position.TrackedPosition.__module__]
        with patch.object(module, "RECORDS_MAX", 3):
            pos = _position(lambda entries, dropped: written.append((len(entries), dropped)))
            for i in range(5):
                pos.observe(None, Fix(0.0, 0.0, 0.95, 0.0, 1.0, True), 1.1 + 0.1 * i)
            pos.released(2.0)
        self.assertEqual(written, [(3, 3)])  # the anchor and two readings kept; three dropped, said so
        with patch.object(module, "RECORDS_MAX", 3):
            pos.observe(None, Fix(0.0, 0.0, 0.95, 0.0, 1.0, True), 2.1)
            pos.released(3.0)
            pos.flush()  # nothing left: nothing written
        self.assertEqual(written, [(3, 3), (1, 0)])  # the count is per write (review round 1)
        pos = _position(lambda entries, dropped: 1 / 0)
        pos.observe(None, Fix(0.0, 0.0, 0.95, 0.0, 1.0, True), 1.1)
        pos.released(2.0)  # never raised
        self.assertEqual((pos.record_errors, pos.records), (1, []))

    def test_a_resume_writes_the_walker_before_and_the_end_the_last(self):
        io = SimpleNamespace(records=[], record=lambda kind, record, frame: io.records.append((kind, record)))
        _, make, _ = crystal_walk.tracked(io, None, ROUTE, crystal_walk.goals_for(ROUTE, LAST, FIRST), FIRST, LAST)
        first = make().pos
        first.anchor((1.0, 2.0), 1.0)
        second = make().pos  # a resume's walker
        self.assertEqual([r["entries"][0]["kind"] for k, r in io.records if k == "track"], ["anchor"])
        second.anchor((3.0, 4.0), 5.0)
        make.flush()
        self.assertEqual([r["entries"][0]["at"] for k, r in io.records if k == "track"], [[1.0, 2.0], [3.0, 4.0]])

    def test_a_non_finite_reading_is_written_without_zones(self):
        log = walk_diagnostics.TrackLog(SimpleNamespace(record=lambda *a: None), [walk_diagnostics_zone()])
        line = log._line(("read", 1.0, (float("nan"), 1.0), True, "invalid", False, None, None, None, None))
        self.assertEqual((line["verdict"], "zones" in line, line["fix"]), ("invalid", False, [None, 1.0]))

    def test_without_a_sink_nothing_is_kept(self):
        pos = _position(None)
        pos.observe(None, Fix(0.0, 0.0, 0.95, 0.0, 1.0, True), 1.1)
        pos.released(2.0)
        self.assertEqual((pos.records, pos.dropped, pos.record_errors), ([], 0, 0))

    def test_a_tick_records_the_fix_candidate(self):
        pos = _position(None)
        judge = steer_tracked.TrackedJudge(pos, (0.0, 0.0), None, 1.0)
        tick, fix = {}, SimpleNamespace(x=0.5, y=0.0, heading=None, score=0.9, method="luma", reliable=True,
                                        candidate=(3.0, 4.0))
        judge.judge(SimpleNamespace(now=lambda: 1.3), tick, fix, 1.2, 90.0)
        self.assertEqual(tick["candidate"], [3.0, 4.0])


MUTATIONS = {
    "tick age": ("steer_tracked", "judge_for", Mutation(
        "TrackedJudge.judge", 'tick["age"] = None if estimate.age_s is None or not math.isfinite(estimate.age_s) '
        'else round(estimate.age_s, 3)', None), check_ticks),
    "entered tick": ("steer_tracked", "judge_for", Mutation(
        "TrackedJudge.judge", 'tick["entered"], self.entered = True, False', None), check_ticks),
    "estimate before a look": ("walk_position", "TrackedPosition", Mutation(
        "TrackedPosition.observe", "before = self._seen_now(at) if standing else None", "before = None"),
        check_looks),
    "zone spread": ("walk_diagnostics", "TrackLog", Mutation(
        "TrackLog._zoned", 'item["spread"] = _r(max(sides) - min(sides), 2)', None), check_zones),
    "grant record": ("walk_position", "TrackedPosition", Mutation(
        "TrackedPosition.hold_for", "self.sink is not None", "False"), check_grant),
    "written at lifts": ("walk_position", "TrackedPosition", Mutation(
        "TrackedPosition.released", "self.flush()", "None"), check_parts),
}


class Mutations(unittest.TestCase):
    def test_each_group_is_caught(self):
        modules = {"steer_tracked": steer_tracked, "walk_position": walk_position, "walk_diagnostics": walk_diagnostics}
        for name, (file, attribute, mutation, check) in MUTATIONS.items():
            mutant = load(file, f"{file}_mutant", mutation)
            try:
                with patch.object(modules[file], attribute, getattr(mutant, attribute)):
                    run = simulate()
                with self.assertRaises(AssertionError, msg=f"{name}: {check.__name__} passed without it"):
                    check(self, run)
            finally:
                sys.modules.pop(f"{file}_mutant", None)
        with patch.object(sys.modules[walk_position.TrackedPosition.__module__], "TrackedPosition",
                          load("walk_position", "walk_position_mutant", Mutation(
                              "TrackedPosition._note", "self.dropped += 1", "pass")).TrackedPosition):
            with self.assertRaises(AssertionError):
                SinkTests("test_the_cap_drops_and_counts_and_a_failing_sink_is_counted").\
                    test_the_cap_drops_and_counts_and_a_failing_sink_is_counted()
        sys.modules.pop("walk_position_mutant", None)


if __name__ == "__main__":
    unittest.main()

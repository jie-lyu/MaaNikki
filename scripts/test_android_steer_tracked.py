"""The steered push reading every tick through a TrackedPosition (risk 1004; agent/android/steer_tracked.py), the
route's named stretches (walk_routes.STRETCHES) and the dev entry's pos=tracked (crystal_walk.tracked), without a
device: python/python.exe -B scripts/test_android_steer_tracked.py. The kept checks on both implementations are
test_android_steer's (ReachingTracked, KeptChecksTracked). Prints ASCII only."""
from __future__ import annotations

import ast
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import steer, steer_lead, steer_tracked, walk_routes  # noqa: E402
from android.walk_position import Crossing as Crossing_, LOST_TEXT, LOST_WHY, RUN, LookPosition, TrackedPosition  # noqa: E402
from android.walk_track import FROZEN_S  # noqa: E402
from android_test_support.steer_sim import Fix, Sim  # noqa: E402

LINE = ((0.0, 0.0), (0.0, -8.0))  # a synthetic stretch: 8 u north from the origin
LONG = ((0.0, 0.0), (0.0, -15.4))  # route 2's stretch's length; its stop point 4.4 u before it, the goal 12 u past it
CROSSING = ((0.0, 4.4), LONG[0], LONG[1], (2.5, -27.4))


class Minimap(Sim):
    """Sim with the minimap's ~5 Hz updates (each reading repeats the last update's position) and, optionally, two
    parallel tracks on ``LINE`` (candidates 3 u east every other update) or a reading frozen from ``freeze_at``."""

    def __init__(self, *args, update_s=0.2, tracks=False, freeze_at=None, far_from=None, flip_at=None, span=LINE,
                 blank_from=None, past_off=0.0, **kw):
        super().__init__(*args, **kw)
        self.span, self.blank_from = (span[1][1], span[0][1]), blank_from  # tracks between these y; unread from then
        self.past_off = past_off  # past the span's end every reading this far east: a coherent parallel track
        self.update_s, self.tracks, self.freeze_at, self.far_from = update_s, tracks, freeze_at, far_from
        self.flip_at = flip_at  # from then the yaw read is 180 degrees off (a camera turned round)
        self.shown, self.shown_at, self.updates = (self.x, self.y), -math.inf, 0

    def fix(self, frame, hint):
        self._call("fix")
        _, t, x, y, yaw = frame
        if t - self.shown_at >= self.update_s and (self.freeze_at is None or t < self.freeze_at):
            self.shown, self.shown_at, self.updates = (x, y), t, self.updates + 1
        sx, sy = self.shown
        if self.flip_at is not None and t >= self.flip_at:
            yaw = (yaw + 180.0) % 360
        if len(self.calls["fix"]) - 1 in getattr(self, "no_yaw", ()):
            yaw = None
        if self.far_from is not None and t >= self.far_from:
            return Fix(sx + 30.0, sy, yaw)  # somewhere else, trusted and consistent: a teleport, a wrong place
        if self.blank_from is not None and t >= self.blank_from:
            return Fix(sx, sy, yaw, reliable=False, score=0.2)
        if self.past_off and sy < self.span[0]:
            return Fix(sx + self.past_off, sy, yaw)
        if self.tracks and self.span[0] <= sy <= self.span[1]:
            off = 3.0 if self.updates % 2 else 0.0
            return Fix(sx + off, sy, yaw, reliable=False, score=0.95, method="outside_camera_cone",
                       ridge=(20.0, 2.0, 90.0), ridge_candidate=(sx + off, sy, 0.95))
        return Fix(sx, sy, yaw)


def tracked_push(sim, target, *, radius=1.0, crossings=(), **params):
    """One steered push from the sim's place through a TrackedPosition; with ``crossings`` the walker's question first
    (hold_for: the push's bound, the crossing granted). Returns (Outcome, position, the bound)."""
    start = (sim.x, sim.y)
    angle = steer.screen_angle(steer.bearing(target[0] - sim.x, target[1] - sim.y), sim.yaw)
    position = TrackedPosition(crossings)
    position.anchor(start, sim.t)
    bound = position.hold_for(start, SimpleNamespace(x=target[0], y=target[1]), steer.PUSH_MAX_S)
    position.begin(sim.now, bound, (RUN, angle, None))
    judge = steer_tracked.judge_for(position)
    params = {"max_s": bound, **params}
    return steer.steer_push(sim, start, target, radius, angle, steer.Params(**params), judge=judge), position, bound


class Ticks(unittest.TestCase):
    def test_repeated_readings_between_updates_neither_lift_nor_blind_the_push(self):
        sim = Minimap(yaw=0.0, start=(0.0, 0.0))
        out, _, _ = tracked_push(sim, (0.0, -14.0))
        self.assertEqual(out.reason, "arrived")
        verdicts = [t["verdict"] for t in out.ticks]
        self.assertGreater(verdicts.count("repeated"), len(verdicts) // 3)
        self.assertTrue(all(t["track"] == "trusted" for t in out.ticks))

    def test_the_old_rule_on_the_same_readings_also_arrives(self):  # repeats were never untrusted
        sim = Minimap(yaw=0.0, start=(0.0, 0.0))
        self.assertEqual(steer.steer_push(sim, (0.0, 0.0), (0.0, -14.0), 1.0, 0.0).reason, "arrived")

    def test_lost_lifts_with_the_trackers_reason_and_the_stop_says_it(self):
        sim = Minimap(yaw=0.0, start=(0.0, 0.0), far_from=100.4)
        out, position, _ = tracked_push(sim, (0.0, -40.0))
        self.assertEqual(out.reason, "lost")
        why = out.ticks[-1]["lost_why"]
        self.assertIn(why, ("elsewhere", "rejections"))
        self.assertIn(LOST_WHY[why], position.lost_text())
        far = [t for t in out.ticks if t["t"] >= 0.45]
        self.assertTrue(far and all("remaining" not in t for t in far))  # rejected readings: nothing judged
        self.assertEqual(LookPosition().lost_text(), LOST_TEXT)
        self.assertEqual(TrackedPosition().lost_text(), LOST_TEXT)  # not lost: the old message

    def test_a_coasting_estimate_is_blind_and_bounded_by_the_trackers_own_rules(self):
        sim = Minimap(yaw=0.0, start=(0.0, 0.0), freeze_at=100.5)  # the minimap stops updating
        out, _, _ = tracked_push(sim, (0.0, -40.0))
        coasting = [t for t in out.ticks if t["track"] == "coasting"]
        self.assertTrue(coasting)
        self.assertIn(out.reason, ("blocked", "lost"))  # the stall check on the estimate, or frozen: never past them
        self.assertLess(out.ticks[-1]["t"], FROZEN_S + 0.6)

    def test_a_camera_turned_round_while_blind_still_lifts_as_reversal(self):  # review round 1
        for kw, crossings, start in (({"freeze_at": 100.4, "flip_at": 100.9}, (), (0.0, 0.0)),  # coasting
                                     ({"tracks": True, "span": LONG, "flip_at": 101.5}, [CROSSING], CROSSING[0])):  # on a stretch
            with self.subTest(kw=kw):
                sim = Minimap(yaw=0.0, start=start, cam_rate=0.0, **kw)
                out, _, _ = tracked_push(sim, (0.0, -40.0) if not crossings else CROSSING[3], crossings=crossings)
                self.assertEqual(out.reason, "reversal")
                self.assertTrue(out.ticks[-1].get("stretch") or out.ticks[-1]["track"] == "coasting"
                                or "remaining" not in out.ticks[-1])


    @patch.object(steer_lead, "LEAD_MAX_DEG", 0.0)  # the aim alone (the lead moves the path: steer_lead's tests)
    def test_the_blind_aim_is_the_last_trusted_ticks_even_without_its_yaw(self):  # follow-up review
        target = (5.0, -4.0)

        def run(no_yaw=()):
            sim = Minimap(yaw=0.0, start=(0.0, 0.0), cam_rate=120.0, far_from=100.7)  # rejected from 0.7 s: blind
            sim.no_yaw = set(no_yaw)
            return tracked_push(sim, target)[0]
        sure = [i for i, t in enumerate(run().ticks) if "remaining" in t]
        k = sure[-1]
        out = run({k - 1, k})  # the last two trusted ticks read no yaw
        self.assertIsNone(out.ticks[k]["yaw"])
        blind = next(t for t in out.ticks[k + 1:] if "want" in t)
        aim = lambda e: steer.bearing(target[0] - e[0], target[1] - e[1])  # noqa: E731
        right, stale = aim(out.ticks[k]["estimate"]), aim(out.ticks[sure[-3]]["estimate"])
        self.assertGreater(abs(steer.signed_diff(right, stale)), 2.0)  # the two aims differ: the test means it
        self.assertLess(abs(steer.signed_diff(blind["want"], steer.screen_angle(right, blind["yaw"]))), 0.2)


class Crossing(unittest.TestCase):
    def run_crossing(self, **kw):
        sim = Minimap(yaw=0.0, start=CROSSING[0], tracks=True, speed=6.8, span=LONG, **kw)
        out, position, bound = tracked_push(sim, CROSSING[3], crossings=[CROSSING])
        return sim, out, position, bound

    def test_two_tracks_are_crossed_blind_and_past_the_end_the_push_goes_on_toward_its_goal(self):
        sim, out, position, bound = self.run_crossing()
        self.assertGreater(bound, steer.PUSH_MAX_S)
        named = [t for t in out.ticks if t.get("stretch")]
        self.assertTrue(named)
        first = named[0]["estimate"]  # named when the estimate came onto the line, before its end
        self.assertTrue(abs(first[0]) <= steer_tracked.STRETCH_ACROSS_U and -15.4 < first[1] <= 0.5)
        self.assertTrue(all("remaining" not in t for t in named))
        crossed = [i for i, t in enumerate(out.ticks) if t.get("crossed")]
        self.assertEqual(len(crossed), 1)
        self.assertEqual(out.ticks[crossed[0]]["verdict"], "reanchored")
        self.assertLess(out.ticks[crossed[0]]["estimate"][1], LONG[1][1])  # past the end
        self.assertFalse(position.tracker.stretching)
        self.assertTrue(all("remaining" in t for t in out.ticks[crossed[0]:-1]))  # an ordinary push again (the last: the end)
        self.assertIn(out.reason, ("arrived", "time"))
        self.assertLessEqual(out.ticks[-1]["t"], bound + 0.3)
        self.assertGreater(out.ticks[-1]["t"], steer.PUSH_MAX_S)  # held past 4 s: only with its stretch named

    def test_on_the_stretch_it_aims_along_the_line_then_toward_the_goal(self):
        sim, out, _, _ = self.run_crossing()
        line = steer.bearing(LONG[1][0] - LONG[0][0], LONG[1][1] - LONG[0][1])
        on = steer.bearing(CROSSING[3][0] - LONG[1][0], CROSSING[3][1] - LONG[1][1])
        self.assertGreater(abs(steer.signed_diff(line, on)), 5.0)  # the two aims differ: the test means it
        aims = []
        for t in out.ticks:
            if t.get("stretch") and "want" in t:
                along = -t["estimate"][1]
                self.assertNotIn("yaw_step", t)
                aims.append(abs(steer.signed_diff(t["want"], steer.screen_angle(  # the yaw led (steer_lead, 1025)
                    on if along >= 15.4 - steer_tracked.END_TURN_U else line, t["yaw"] + t.get("lead", 0.0)))))
        self.assertTrue(aims)
        self.assertLess(max(aims), 0.2)
        self.assertTrue(any(-t["estimate"][1] >= 15.4 - steer_tracked.END_TURN_U for t in out.ticks if t.get("stretch")))

    def test_not_reanchored_by_the_bound_ends_as_time_and_the_walker_stop_says_why(self):
        sim, out, position, bound = self.run_crossing(freeze_at=101.0)  # the minimap stops updating on the stretch
        self.assertIn(out.reason, ("time", "lost"))
        if out.reason == "time":
            self.assertTrue(position.tracker.stretching)
            self.assertIn("还没重新定位", position.lost_text())
        self.assertLessEqual(out.ticks[-1]["t"], bound + 0.3)

    def test_a_crossing_never_named_holds_no_longer_than_an_ordinary_push(self):
        far = ((0.0, 4.4), (0.0, -10.0), (0.0, -25.0), (2.5, -37.0))  # the line 14.4 u ahead: not reached in 4 s
        sim = Minimap(yaw=0.0, start=far[0], speed=2.5)
        out, position, bound = tracked_push(sim, far[3], crossings=[far])
        self.assertGreater(bound, steer.PUSH_MAX_S)
        self.assertEqual(out.reason, "time")
        self.assertFalse(any(t.get("stretch") for t in out.ticks))
        self.assertLess(out.ticks[-1]["t"], steer.PUSH_MAX_S + 0.3)

    def test_coming_onto_the_line_without_a_trusted_estimate_lifts(self):
        near = ((0.0, 1.5), LONG[0], LONG[1], CROSSING[3])  # unread from 0.25 s: the estimate coasts onto the line
        sim = Minimap(yaw=0.0, start=near[0], speed=6.8, blank_from=100.25)
        out, _, _ = tracked_push(sim, near[3], crossings=[near])
        self.assertEqual(out.reason, "lost")
        self.assertEqual(out.ticks[-1]["lost_why"], "unnamed")
        self.assertFalse(any(t.get("stretch") for t in out.ticks))

    def test_a_crossing_reaching_the_line_at_push_max_s_is_never_named_late(self):  # review round 1
        far = ((0.0, 4.4), (0.0, -10.0), (0.0, -25.0), (2.5, -37.0))  # the line 14.4 u ahead
        for speed in (3.3, 3.4, 3.5, 3.6, 3.7, 3.8):  # the estimate onto the line around 4 s
            with self.subTest(speed=speed):
                sim = Minimap(yaw=0.0, start=far[0], speed=speed)
                out, _, bound = tracked_push(sim, far[3], crossings=[far])
                self.assertGreater(bound, steer.PUSH_MAX_S)
                named = [t for t in out.ticks if t.get("stretch")]
                if named:  # named in time: before PUSH_MAX_S
                    self.assertLess(named[0]["t"], steer.PUSH_MAX_S)
                else:
                    self.assertLess(out.ticks[-1]["t"], steer.PUSH_MAX_S + 0.3)

    def test_the_unnamed_cutoff_comes_before_naming_at_exactly_push_max_s(self):  # follow-up review
        from android_test_support.steer_sim import Fix
        for requested, named in ((steer.PUSH_MAX_S - 0.01, True), (steer.PUSH_MAX_S, False),
                                 (steer.PUSH_MAX_S + 0.01, False)):
            with self.subTest(requested=requested):
                pos = TrackedPosition([CROSSING])
                pos.anchor(CROSSING[0], 0.0)
                pos.hold_for(CROSSING[0], SimpleNamespace(x=CROSSING[3][0], y=CROSSING[3][1]), steer.PUSH_MAX_S)
                judge = steer_tracked.judge_for(pos)(CROSSING[0], CROSSING[3], 0.0, steer.Params())
                pos.tick(0.01, RUN, 0.0)  # the push held from the start
                pos.observe(None, Fix(0.0, -0.5, 0.0), requested - 0.05)  # a trusted fix on the line just before
                io = SimpleNamespace(now=lambda: requested + 0.03)
                verdict = judge.judge(io, {}, Fix(0.0, -0.7, 0.0), requested, 0.0)
                self.assertEqual(pos.tracker.stretching, named)
                if not named:
                    self.assertEqual(verdict, "time")

    def test_a_parallel_track_past_the_end_re_anchors_the_push_a_known_bound(self):  # risk 1006, pinned
        sim, out, position, _ = self.run_crossing(past_off=3.0)
        crossed = [t for t in out.ticks if t.get("crossed")]
        self.assertEqual(len(crossed), 1)
        x, y = crossed[0]["estimate"]
        on_route = CROSSING[3][0] * (LONG[1][1] - y) / (LONG[1][1] - CROSSING[3][1])  # the end -> goal line at y
        self.assertAlmostEqual(x - on_route, 3.0, delta=0.8)  # anchored on the parallel track, 3 u beside the route

    def test_no_crossing_for_a_push_it_was_not_granted_to(self):
        for start, target in ((CROSSING[0], (0.0, -4.0)),  # another target
                              ((0.0, 10.0), CROSSING[3]),  # from too far before it (36 -> 39 on route 2)
                              ((0.0, -2.0), CROSSING[3])):  # begun on it (a resume, a second push)
            with self.subTest(start=start, target=target):
                sim = Minimap(yaw=0.0, start=start)
                out, _, bound = tracked_push(sim, target, crossings=[CROSSING])
                self.assertEqual(bound, steer.PUSH_MAX_S)
                self.assertFalse(any(t.get("stretch") for t in out.ticks))

    def test_the_same_tracks_end_the_old_push_at_once(self):
        sim = Minimap(yaw=0.0, start=CROSSING[0], tracks=True, span=LONG)
        self.assertIn(steer.steer_push(sim, CROSSING[0], CROSSING[3], 1.0, 0.0).reason, ("lost", "jump"))

    def test_route_data(self):
        self.assertEqual(walk_routes.stretches_for("xinghai_crystal_2", 35, 41),
                         (((859.1, 964.8), (863.0, 962.81), 38, (37,)),))
        self.assertEqual(walk_routes.stretches_for("xinghai_crystal_2", 0, 49), walk_routes.STRETCHES["xinghai_crystal_2"])
        for route, first, last in (("xinghai_crystal_2", 37, 41), ("xinghai_crystal_2", 38, 41),
                                   ("xinghai_crystal_2", 30, 37), ("xinghai_crystal_2", 35, 38),
                                   ("xinghai_crystal_2", 35, 39), ("xinghai_crystal_3", 0, 40)):
            self.assertEqual(walk_routes.stretches_for(route, first, last), (), (route, first, last))
        (stop, start, end, passed), = walk_routes.STRETCHES["xinghai_crystal_2"]
        from navigation.models import load_route
        from android.move import route_goals
        from android.paths import RESOURCE_ROOT
        from android.walk_track import STRETCH_MAX_U
        goals = route_goals(load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2"))
        self.assertLessEqual(math.dist(start, (goals[end].x, goals[end].y)), STRETCH_MAX_U)
        a, b = goals[36], goals[37]  # the stop point and the start lie on the way from 36 to 37
        for point, slack in ((start, 0.05), (stop, 0.5)):  # the stop point: where the recordings read it
            side = ((point[0] - a.x) * (b.y - a.y) - (point[1] - a.y) * (b.x - a.x)) / math.dist((a.x, a.y), (b.x, b.y))
            self.assertLess(abs(side), slack)
        self.assertLess(math.dist((a.x, a.y), stop), math.dist((a.x, a.y), start))


class Entry(unittest.TestCase):
    def test_tracked_pieces_put_the_stop_point_in_and_follow_the_latest_walker(self):
        from navigation.models import load_route
        from android import crystal_walk
        from android.paths import RESOURCE_ROOT
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2")
        goals = crystal_walk.goals_for(route, 41, 35)
        io = SimpleNamespace()
        kept, make, judge = crystal_walk.tracked(io, None, route, goals, 35, 41)
        (stop, start, _, _), = walk_routes.STRETCHES["xinghai_crystal_2"]
        self.assertEqual([(g.x, g.y) for g in kept], [(goals[0].x, goals[0].y), (goals[1].x, goals[1].y), stop]
                         + [(g.x, g.y) for g in goals[4:]])  # 35, 36, the stop point, 39, 40, 41
        self.assertEqual(kept[2].radius, goals[2].radius)
        first, second = make(), make()
        self.assertIsInstance(second.pos, TrackedPosition)
        self.assertEqual(second.pos.crossings, (Crossing_(stop, start, (goals[3].x, goals[3].y), (goals[4].x, goals[4].y)),))
        second.pos.anchor(stop, 1.0)
        here, goal = stop, goals[4]
        self.assertGreater(second.pos.hold_for(here, goal, steer.PUSH_MAX_S), steer.PUSH_MAX_S)
        made = judge(here, (goal.x, goal.y), 1.0, steer.Params())
        self.assertIs(made.pos, second.pos)
        self.assertEqual(made.crossing, second.pos.crossings[0])
        self.assertIsNone(first.pos.granted)
        kept, _, _ = crystal_walk.tracked(io, None, route, crystal_walk.goals_for(route, 41, 38), 38, 41)
        self.assertEqual(len(kept), 4)
        legs = [zone.legs for zone in second.pos.zones.zones]  # each leg: its goal's position (risk 1011)
        self.assertEqual(legs, [{(goals[4].x, goals[4].y)}, {(g.x, g.y) for g in goals[4:7]}])

    def test_route_stop_point_before_43_splits_its_leg_for_the_tracked_walker_only(self):  # risk 1010
        from navigation.models import load_route
        from android import crystal_walk
        from android.paths import RESOURCE_ROOT
        from android.walk_routes import Goal
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2")
        (stop, index), = walk_routes.STOP_POINTS["xinghai_crystal_2"]
        self.assertEqual((stop, index), ((854.52, 952.27), 43))
        self.assertEqual(walk_routes.stops_for("xinghai_crystal_2", 42, 43), ((stop, 43),))
        for first, last in ((43, 49), (35, 42), (0, 41)):
            self.assertEqual(walk_routes.stops_for("xinghai_crystal_2", first, last), ())
        self.assertEqual(walk_routes.stops_for("xinghai_crystal_3", 0, 40), ())
        goals = crystal_walk.goals_for(route, 44, 40)
        a, b = goals[2], goals[3]  # 42, 43
        along = ((stop[0] - a.x) * (b.x - a.x) + (stop[1] - a.y) * (b.y - a.y)) / math.dist((a.x, a.y), (b.x, b.y))
        self.assertTrue(19.0 < along < 22.0)
        self.assertLess(math.dist(stop, (b.x, b.y)), 0.6 * 4.0 * 6.5)  # the last push ends by arriving at 43
        kept, make, _ = crystal_walk.tracked(SimpleNamespace(), None, route, goals, 40, 44)
        self.assertEqual(kept, goals[:3] + [Goal(stop[0], stop[1], radius=b.radius)] + goals[3:])
        legs = [zone.legs for zone in make().pos.zones.zones]  # zone C serves 42 -> stop and stop -> 43 (risk 1011)
        self.assertEqual(legs, [{(a.x, a.y), stop, (b.x, b.y)}])
        # LookPosition's goals: the route's own points, no stop point (reviews 1-2: not through a shared helper)
        self.assertEqual([(g.x, g.y) for g in goals], [(p.x, p.y) for p in route.points[40:45]])

    def test_pos_needs_steer_chain(self):
        from types import SimpleNamespace
        from android import crystal_walk
        logs = []
        rt = SimpleNamespace(log=logs.append)
        self.assertFalse(crystal_walk.run(rt, "2:35-41", pos="tracked"))
        self.assertFalse(crystal_walk.run(rt, "2:35-41", steer="chain", pos="look"))
        self.assertEqual(len(logs), 2)

    def test_the_runner_passes_pos_tracked_with_steer_chain_only(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        made = runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": "2:35-41", "steer": "chain", "pos": " tracked"})
        self.assertEqual(made[0][runner.CRYSTAL_ROUTE]["custom_action_param"],
                         {"kind": "android_crystal_route", "walk": "2:35-41", "steer": "chain", "pos": "tracked"})
        for bad in ({"walk": "2:35-41", "pos": "tracked"}, {"walk": "2:35-41", "steer": "chain", "pos": "look"},
                    {"pos": "tracked", "steer": "chain"}):
            with self.subTest(bad=bad), self.assertRaises(runner.RunnerError):
                runner.dev_override(runner.CRYSTAL_ROUTE, bad)

    def test_product_modules_never_import_steer_tracked(self):
        for path in (ROOT / "agent" / "android").glob("*.py"):
            if path.name in ("steer.py", "walk_probe.py", "crystal_walk.py", "steer_tracked.py"):
                continue
            for node in ast.walk(ast.parse(path.read_bytes().decode("utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
                module = getattr(node, "module", None) or ""
                self.assertFalse("steer_tracked" in module or "steer_tracked" in names, path.name)


if __name__ == "__main__":
    unittest.main()

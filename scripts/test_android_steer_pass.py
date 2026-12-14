"""Passing route points inside a steered push (risk 1015; dev only: crystal_walk's pass=on with steer=chain
pos=tracked): steer_tracked.Passes (which goals a push passes on), TrackedJudge's pass (the TRUSTED estimate within the
goal's radius; the leg changes at that tick), steer_push steering on toward the next goal within its own bound, the
walker counting a passed goal (TrackedPosition.passed), the records, and the option's refusals. Properties: no pass at
an action point, a stop point, a larger turn, outside the radius or on an estimate that is not TRUSTED; never longer
than the push's bound; a crossing's push never passes and a pass never grants. Without the switch nothing changes.
No device, no real time; prints ASCII only: python/python.exe -B scripts/test_android_steer_pass.py."""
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

from android import crystal_route, crystal_walk, move, steer, steer_tracked, walk_routes  # noqa: E402
from android.walk_position import RUN, TrackedPosition  # noqa: E402
from android.walk_routes import Goal  # noqa: E402
from android_test_support import hud, walk as sim, walk_steered as ws  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402
from android_test_support.steer_sim import Fix, Sim  # noqa: E402
from navigation.models import load_route  # noqa: E402

ROUTE = load_route(ROOT / "resource", "xinghai_crystal_2")
P = lambda i: (ROUTE.points[i].x, ROUTE.points[i].y)  # noqa: E731


def setUpModule():
    hud.pixel_free_frames()


def table(*points, radius=1.0):
    """Goals north from the origin, numbered 0.. (each point (x, y) or a Goal's fields as a dict)."""
    goals = []
    for number, point in enumerate(points):
        fields = dict(point) if isinstance(point, dict) else {"x": point[0], "y": point[1]}
        fields.setdefault("radius", radius)
        goals.append(Goal(number=number, **fields))
    return goals


# 0 -> 1 -> 2 -> 3 straight north (no turn), 3 -> 4 a 10 deg turn, 4 -> 5 a 90 deg turn (never passed), 5 -> 6
STRAIGHT = table((0.0, 0.0), (0.0, -6.0), (0.0, -12.0), (0.0, -18.0), (1.06, -24.0), (8.0, -24.0), (14.0, -24.0))


def push(goals, index, *, passes=True, sim_=None, max_s=steer.PUSH_MAX_S, crossings=(), route_id="test", **params):
    """One steered push from the sim's place toward goals[index] through a TrackedPosition (the walker's question
    first), the judge with Passes over ``goals`` (or none). Returns (Outcome, position, sim)."""
    s = sim_ or Sim(yaw=0.0, start=(goals[index - 1].x, goals[index - 1].y + 0.3))
    start, goal = (s.x, s.y), goals[index]
    target = (goal.x, goal.y)
    angle = steer.screen_angle(steer.bearing(target[0] - s.x, target[1] - s.y), s.yaw)
    position = TrackedPosition(crossings)
    position.anchor(start, s.t)
    bound = position.hold_for(start, goal, max_s)
    position.begin(s.now, bound, (RUN, angle, None))
    judge = steer_tracked.judge_for(position, steer_tracked.Passes(goals, route_id, 3.0) if passes else None)
    out = steer.steer_push(s, start, target, goal.radius, angle, steer.Params(max_s=bound, runon_u=1.2, **params),
                           judge=judge)
    return out, position, s


class Scripted:
    """A judge whose TRUSTED estimate creeps 0.02 u per tick from (0, -4.7) toward point 1 (0, -6), radius 1;
    ``advance``: on the tick it comes within the radius the goal advances to (0, -12)."""

    def __init__(self, advance):
        self.advance, self.k, self.passing = advance, 0, True

    def hint(self):
        return (0.0, -4.7)

    def heading(self, t, yaw, tick):
        return yaw

    def aim(self, aim, here, sure, target):
        return steer.bearing(target[0] - here[0], target[1] - here[1])

    def judge(self, io, tick, fix, requested, angle):
        self.k += 1
        here = (0.0, -4.7 - 0.02 * self.k)
        if self.advance and here[1] <= -5.0:
            self.advance, self.passing = False, False
            return here, io.now(), True, ((0.0, -6.0), (0.0, -12.0), 1.0, 1)
        return here, io.now(), True


class FakePosition:
    """A TrackedPosition's face to the judge: every reading a repeat (evidence), the estimate on point 1 in ``state``."""

    def __init__(self, state):
        self.state, self.lifts, self.passes = state, 0, []
        self.tracker = SimpleNamespace(stretching=False)

    def tick(self, *args):
        pass

    def observe(self, frame, fix, at=None):
        return "repeated"

    def estimate(self, t):
        return SimpleNamespace(state=self.state, position=(0.0, -6.0), age_s=0.7, radius_u=1.5, why="")

    def pass_on(self, *args):
        self.passes.append(args)


def passed_ticks(out):
    return [tick for tick in out.ticks if "passed" in tick]


class Plan(unittest.TestCase):
    """Passes: which goals a push passes on."""

    def test_straight_points_and_small_turns_are_passed_on_larger_turns_are_not(self):
        self.assertEqual(steer_tracked.Passes(STRAIGHT, "test", 3.0).passable, {1, 2, 3})

    def test_the_turn_bound(self):
        for turn, expected in ((19.5, True), (20.5, False), (-19.5, True), (-20.5, False)):
            a = math.radians(turn)
            goals = table((0.0, 0.0), (0.0, -6.0), (6 * math.sin(a), -6.0 - 6 * math.cos(a)), (0.0, -30.0))
            with self.subTest(turn=turn):
                self.assertEqual(1 in steer_tracked.Passes(goals, "test", 3.0).passable, expected)

    def test_no_pass_at_or_into_an_action_point(self):
        base = [(0.0, 0.0), (0.0, -6.0), (0.0, -12.0), (0.0, -18.0), (0.0, -24.0), (0.0, -30.0)]
        cases = {"jump": {"jump": True, "jump_mode": "single"}, "float": {"jump": True, "jump_mode": "float"},
                 "action": {"action": "wait"}, "edge hop": {"edge_hop_u": 3.0, "edge_hop_steps": 1}}
        for name, fields in cases.items():
            for at in ((1, 2) if name == "action" else (1, 2, 3)):  # the point, the next one, the one after it
                points = [dict(x=x, y=y) for x, y in base]
                points[at].update(fields)
                goals = table(*points)
                with self.subTest(name=name, at=at):
                    self.assertNotIn(1, steer_tracked.Passes(goals, "test", 3.0).passable)

    def test_no_pass_at_a_stop_point_the_walks_end_a_short_leg_or_a_no_pass_point(self):
        goals = table((0.0, 0.0), (0.0, -6.0), (0.0, -12.0), (0.0, -14.0), (0.0, -20.0), (0.0, -26.0), (0.0, -32.0))
        self.assertEqual(steer_tracked.Passes(goals, "test", 3.0).passable, {1, 3, 4})  # 2 -> 3 is 2 u; 5: before the end
        goals[1] = Goal(0.0, -6.0, 1.0, number=0, after=True)  # a stop point (after point 0)
        self.assertNotIn(1, steer_tracked.Passes(goals, "test", 3.0).passable)
        with patch.dict(walk_routes.NO_PASS, {"test": (3,)}):
            self.assertEqual(steer_tracked.Passes(goals, "test", 3.0).passable, {4})

    def test_route_2s_passable_points(self):
        goals = crystal_walk.tracked(SimpleNamespace(), None, ROUTE, crystal_walk.goals_for(ROUTE, 49), 0, 49)[0]
        numbers = {goals[i].number for i in steer_tracked.Passes(goals, ROUTE.id, move.STEER_MIN_U).passable}
        self.assertEqual(numbers, {5, 13, 15, 27, 36, 39, 40})  # 42: NO_PASS; 41's fold, the rest turn more

    def test_chain_leg_is_the_walkers_steerable(self):
        rng = random.Random(5)
        kinds = [{}, {}, {}, {"jump": True, "jump_mode": "single"}, {"jump": True, "jump_mode": "float"},
                 {"action": "wait"}, {"edge_hop_u": 3.0, "edge_hop_steps": 1}]
        walker = move.Walker.__new__(move.Walker)
        walker.io, walker._unsteered = SimpleNamespace(steer=object()), set()
        for _ in range(300):
            goals = table(*[dict(x=0.0, y=-6.0 * i, **rng.choice(kinds)) for i in range(rng.randint(2, 7))])
            for index in range(len(goals)):
                steerable = walker._steerable(goals, index, 10.0, None, None, False, False, None, False) is not None
                self.assertEqual(walk_routes.chain_leg(goals, index), steerable, (goals, index))


class Pushes(unittest.TestCase):
    def test_a_push_passes_straight_points_on_and_ends_at_the_turn(self):
        out, position, s = push(STRAIGHT, 1, max_s=6.0)
        self.assertEqual(out.reason, "arrived")
        self.assertEqual(out.passes, [1, 2, 3])
        self.assertLess(math.dist((s.x, s.y), (STRAIGHT[4].x, STRAIGHT[4].y)), 1.0 + 1.2 + 0.2)
        for tick, goal in zip(passed_ticks(out), STRAIGHT[1:4]):
            self.assertEqual(tick["passed"]["point"], goal.number)
            self.assertLessEqual(tick["passed"]["from_point_u"], goal.radius)
            self.assertEqual(tick["passed"]["track"], "trusted")
        self.assertTrue(all(position.passed(goal) for goal in STRAIGHT[1:4]))
        self.assertFalse(position.passed(STRAIGHT[4]))
        position.hold_for((s.x, s.y), STRAIGHT[5], 4.0)  # the next push: forgotten
        self.assertFalse(position.passed(STRAIGHT[1]))

    def test_without_passes_the_push_ends_at_its_target(self):
        out, position, _ = push(STRAIGHT, 1, passes=False)
        self.assertEqual((out.reason, out.passes, passed_ticks(out)), ("arrived", [], []))
        self.assertFalse(position.passed(STRAIGHT[1]))

    def test_the_leg_changes_exactly_at_the_pass(self):
        legs = []
        original = steer_tracked.TrackedJudge.judge

        def judge(self, io, tick, fix, requested, angle):
            result = original(self, io, tick, fix, requested, angle)
            legs.append((len(io.calls["fix"]), self.pos.zones.leg, "passed" in tick))
            return result
        with patch.object(steer_tracked.TrackedJudge, "judge", judge):
            out, _, _ = push(STRAIGHT, 1, max_s=6.0)
        self.assertEqual(out.passes, [1, 2, 3])
        changes = [i for i in range(1, len(legs)) if legs[i][1] != legs[i - 1][1]]
        self.assertEqual(changes, [i for i, leg in enumerate(legs) if leg[2]])
        self.assertEqual(legs[0][1], (0.0, -6.0))
        self.assertEqual(legs[-1][1], (1.06, -24.0))

    def test_never_longer_than_the_bound(self):
        goals = table(*[(0.0, -6.0 * i) for i in range(12)])
        out, _, s = push(goals, 1, max_s=steer.PUSH_MAX_S)
        self.assertEqual(out.reason, "time")
        self.assertGreater(len(out.passes), 2)
        self.assertTrue(all(tick["t"] < steer.PUSH_MAX_S + 1e-9 for tick in out.ticks[:-1]))
        self.assertLess(s.t - 100.0, steer.PUSH_MAX_S + 0.2)

    def test_no_pass_on_an_estimate_that_is_not_trusted(self):
        for state, passes in (("coasting", False), ("trusted", True)):
            position = FakePosition(state)
            judge = steer_tracked.TrackedJudge(position, (0.0, 0.0), None, 0.0,
                                               steer_tracked.Passes(STRAIGHT, "t", 3.0), (0.0, -6.0))
            tick = {}
            judged = judge.judge(SimpleNamespace(now=lambda: 1.0), tick, Fix(0.0, -6.0, 0.0), 1.0, 0.0)
            with self.subTest(state=state):
                self.assertEqual(len(judged) == 4, passes)
                self.assertEqual("passed" in tick, passes)
                self.assertEqual(bool(position.passes), passes)

    def test_no_pass_outside_the_radius(self):
        position = TrackedPosition()
        judge = steer_tracked.TrackedJudge(position, (0.0, 0.0), None, 0.0, steer_tracked.Passes(STRAIGHT, "t", 3.0),
                                           (0.0, -6.0))
        tick = {"track": "trusted"}
        self.assertIsNone(judge._pass_on(tick, (1.01, -6.0), 1.0))
        self.assertNotIn("passed", tick)
        self.assertEqual(judge._pass_on(tick, (0.99, -6.0), 1.0)[1], (0.0, -12.0))

    def test_a_failed_move_after_the_ramp_ends_unclean_either_way(self):
        for passes in (True, False):
            for kind in ("move_failed", "move_overrun"):
                s = Sim(yaw=0.0, start=(0.0, 0.3))
                s.fail[kind] = {steer.Params().ramp_moves + 1}  # past the ramp's moves: a turn or a reassert
                out, _, _ = push(STRAIGHT, 1, passes=passes, sim_=s, max_s=6.0)
                with self.subTest(passes=passes, kind=kind):
                    self.assertEqual((out.reason, out.clean), (kind, False))

    def test_a_pass_keeps_the_stall_window(self):
        ends = []
        for advance in (True, False):  # the same creeping estimate, the goal advanced at 0.9 s or never
            s = Sim(yaw=0.0, start=(0.0, -4.7))
            judge = Scripted(advance)
            out = steer.steer_push(s, (0.0, -4.7), (0.0, -6.0), 1.0, 0.0, steer.Params(max_s=6.0, runon_u=1.2),
                                   judge=lambda *args: judge)
            ends.append((out.reason, len(out.ticks), out.passes))
        self.assertEqual(ends[0][:2], ends[1][:2])
        self.assertEqual(ends[0][0], "blocked")
        self.assertEqual((ends[0][2], ends[1][2]), ([1], []))

    def test_a_crossing_push_never_passes_and_a_pass_never_grants(self):
        crossing = ((0.0, 0.5), (0.0, -1.0), (0.0, -6.0), (0.0, -12.0))
        goals = table((0.0, 2.0), (0.0, -12.0), (0.0, -18.0), (0.0, -24.0))
        position = TrackedPosition([crossing])
        position.anchor((0.0, 0.5), 100.0)
        position.tick(100.0, RUN, 0.0)
        position.hold_for((0.0, 0.5), goals[1], 4.0)
        self.assertIsNotNone(position.granted)
        judges = steer_tracked.judge_for(position, steer_tracked.Passes(goals, "t", 3.0))
        judge = judges((0.0, 0.5), (0.0, -12.0), 100.0, steer.Params())
        self.assertIsNotNone(judge.crossing)
        self.assertFalse(judge.passing)
        line = ((0.0, -12.5), (0.0, -13.0), (0.0, -17.0), (0.0, -24.0))  # a crossing whose goal is STRAIGHT's 3
        out, position, _ = push(STRAIGHT, 1, max_s=6.0, crossings=[line])
        self.assertEqual(out.passes, [1, 2, 3])  # passed on into the crossing's goal: an ordinary push, no grant
        self.assertFalse(any(tick.get("entered") or tick.get("stretch") for tick in out.ticks))
        self.assertIsNone(position.granted)


def walk(passing, goal_after=None, first=35, last=44, seed=3):
    """Route 2's first..last on the tracked chain in the calibrated simulator; (io, walker records' details, track
    entries, the kept goals)."""
    random.seed(seed)
    world, clock = sim.World(P(first), yaw=(seed * 37) % 360), sim.Clock()
    mm = sim.Minimap(update_s=0.2, phase=0.06)
    io = ws.SteeredIo(world, clock, minimap=mm, calibration=ws.CALIBRATED, seed=seed)
    goals, make, judge = crystal_walk.tracked(io, sim.FakeReader(world), ROUTE, crystal_walk.goals_for(ROUTE, last, first),
                                              first, last, clock=clock, **({"passing": True} if passing else {}))
    io.judge = judge
    walker = make()
    if goal_after is not None:  # the walker's reported goal at its first look after a passing push: its last target
        steer_, observe_, due = io.steer, io.observe, []

        def steered(frame, start, target, *args):
            info = steer_(frame, start, target, *args)
            if info.get("passes"):
                due.append(next(i for i, g in enumerate(goals) if (g.x, g.y) == tuple(target)) + len(info["passes"]))
            return info

        def observe(*args, **kwargs):
            if due:
                goal_after.append((walker._goal, due.pop()))
            return observe_(*args, **kwargs)
        io.steer, io.observe = steered, observe
    io.result = walker.walk(goals, P(first), 900.0, start_radius=9.0)
    make.flush()
    entries = [entry for kind, record in io.records if kind == "track" for entry in record["entries"]]
    return io, entries, goals


def check_passing_walk(tc, run, goal_after, track=True):
    """The pass=on walk's properties: arrived; every pass on a TRUSTED estimate within the radius; the walker went on
    (no later step or push toward a point passed); its reported goal after a passing push is the push's last target;
    no push past its bound. ``track``: route 2's own (which points, the track lines, the crossing)."""
    io, entries, goals = run
    tc.assertEqual(io.result.outcome, "arrived")
    passed = [tick["passed"] for log in io.tick_logs for tick in log if "passed" in tick]
    tc.assertTrue(passed)
    tc.assertTrue(all(p["track"] == "trusted" and p["from_point_u"] <= 1.35 for p in passed))
    steps = [(kind, record) for kind, record in io.records if kind == "step"]
    steered = [i for i, (_, record) in enumerate(steps) if "steered" in record]
    tc.assertEqual(len(steered), len(io.tick_logs))
    for k, log in enumerate(io.tick_logs):
        for tick in log:
            if "passed" in tick:
                at = next(i for i, g in enumerate(goals) if g.number == tick["passed"]["point"] and not g.after)
                tc.assertTrue(all(record["goal"] > at for _, record in steps[steered[k] + 1:]))
    tc.assertTrue(goal_after and all(seen == expected for seen, expected in goal_after))
    tc.assertTrue(all(p[1] <= (steer.CROSSING_MAX_S if p[4] else steer.PUSH_MAX_S) + 0.1 for p in io.pushes))
    if track:
        numbers = [p["point"] for p in passed]
        tc.assertIn(36, numbers)
        tc.assertTrue(set(numbers) <= {36, 39, 40})
        lines = [e for e in entries if e["kind"] == "pass"]
        tc.assertEqual([e["point"] for e in lines], numbers)
        tc.assertTrue(all(e["state"] == "trusted" for e in lines))
        tc.assertTrue(any(p[4] for p in io.pushes))  # the crossing


ARC = table((800.0, 1000.0), (800.0, 992.0), (802.6, 984.44), (807.53, 978.14), (807.53, 970.0), (807.53, 964.0),
            radius=1.0)  # 19 deg turns at 1 and 2: a push from 0 to 3 passes 1 and 2 at 2.6 u from its chord; 90 at 3


def walk_arc(passing, goal_after, seed=1):
    """ARC walked by a Walker on a TrackedPosition with the steered chain in the calibrated simulator."""
    random.seed(seed)
    world, clock = sim.World((800.0, 1000.0), yaw=0.0), sim.Clock()
    io = ws.SteeredIo(world, clock, minimap=sim.Minimap(update_s=0.2, phase=0.06), calibration=ws.CALIBRATED, seed=seed)
    walker = sys.modules["android.move"].Walker(io, sim.FakeReader(world), clock=clock, map_id=ROUTE.map_id,
                                                 position=TrackedPosition)
    io.judge = steer_tracked.judge_for(walker.pos, steer_tracked.Passes(ARC, "arc", 3.0) if passing else None)
    steer_, observe_, due = io.steer, io.observe, []

    def steered(frame, start, target, *args):
        info = steer_(frame, start, target, *args)
        if info.get("passes"):
            due.append(next(i for i, g in enumerate(ARC) if (g.x, g.y) == tuple(target)) + len(info["passes"]))
        return info

    def observe(*args, **kwargs):
        if due:
            goal_after.append((walker._goal, due.pop()))
        return observe_(*args, **kwargs)
    io.steer, io.observe = steered, observe
    io.result = walker.walk(list(ARC), (800.0, 1000.0), 300.0, start_radius=2.0)
    return io, [], list(ARC)


class Walk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.goal_after = []
        cls.on, cls.off = walk(True, cls.goal_after), walk(False)

    def test_route_2s_walk_passes_points_and_the_walker_goes_on(self):
        check_passing_walk(self, self.on, self.goal_after)
        self.assertLess(len(self.on[0].pushes), len(self.off[0].pushes))

    def test_a_curve_passed_at_a_distance_from_the_chord(self):
        goal_after = []
        run = walk_arc(True, goal_after)
        check_passing_walk(self, run, goal_after, track=False)
        self.assertEqual([t["passed"]["point"] for log in run[0].tick_logs for t in log if "passed" in t], [1, 2])

    def test_without_the_switch_nothing_of_it(self):
        io, entries, _ = self.off
        self.assertEqual(io.result.outcome, "arrived")
        self.assertFalse(any("passed" in tick for log in io.tick_logs for tick in log))
        self.assertFalse(any(e["kind"] == "pass" for e in entries))


class Option(unittest.TestCase):
    def rt(self):
        return SimpleNamespace(logs=[], log=lambda text, *a, **k: self.logs.append(text))

    def setUp(self):
        self.logs = []

    def test_refused_before_anything_unless_with_steer_chain_pos_tracked(self):
        for steer_, pos, value in ((None, None, "on"), ("chain", None, "on"), ("chain", "tracked", "yes")):
            with self.subTest(steer=steer_, pos=pos, value=value), patch.object(crystal_walk, "_run") as run:
                self.assertFalse(crystal_walk.run(self.rt(), "2:0-49", steer=steer_, pos=pos, passing=value))
                run.assert_not_called()
        self.assertTrue(all("pass" in text for text in self.logs))

    def test_the_switch_reaches_tracked_and_its_absence_changes_no_call(self):
        with patch.object(crystal_walk, "_run", return_value=True) as run:
            crystal_walk.run(self.rt(), "2:0-49", steer="chain", pos="tracked")
            self.assertEqual(run.call_args.kwargs, {"steer": "chain", "pos": "tracked"})
            crystal_walk.run(self.rt(), "2:0-49", steer="chain", pos="tracked", passing="on")
            self.assertEqual(run.call_args.kwargs, {"steer": "chain", "pos": "tracked", "passing": True})

    def test_the_route_option(self):
        rt = SimpleNamespace(log=lambda text, *a, **k: self.logs.append(text), stopped=False)
        with patch.object(crystal_walk, "run", return_value=True) as run:
            self.assertFalse(crystal_route.run(rt, {"pass": "on"}))
            run.assert_not_called()
            crystal_route.run(rt, {"walk": "2:0-49", "steer": "chain", "pos": "tracked", "pass": "on"})
            self.assertEqual(run.call_args.kwargs["passing"], "on")
            crystal_route.run(rt, {"walk": "2:0-49", "steer": "chain", "pos": "tracked"})
            self.assertNotIn("passing", run.call_args.kwargs)

    def test_the_summary_has_no_passes_key_without_one(self):
        out = steer.Outcome("arrived")
        self.assertNotIn("passes", steer.chain_summary(True, out))
        out.passes.append(5)
        self.assertEqual(steer.chain_summary(True, out)["passes"], [5])


# Each rule removed must make its tests fail (android_test_support.mutation: structural).
PA = "Passes._passable"
MUTATIONS = {
    "radius": ("steer_tracked", Mutation("TrackedJudge._pass_on", "math.dist(here, (goal.x, goal.y)) > goal.radius",
                                         "False"), [("Pushes", "test_no_pass_outside_the_radius")]),
    "trusted": ("steer_tracked", Mutation("TrackedJudge.judge", "self.passing and estimate.state == TRUSTED",
                                          "self.passing"), [("Pushes", "test_no_pass_on_an_estimate_that_is_not_trusted")]),
    "turn": ("steer_tracked", Mutation(PA, "abs((turn + 180.0) % 360.0 - 180.0) <= PASS_TURN_MAX_DEG", "True"),
             [("Plan", "test_the_turn_bound")]),
    "next leg": ("steer_tracked", Mutation(PA, "chain_leg(self.goals, index + 1)", "True"),
                 [("Plan", "test_no_pass_at_or_into_an_action_point")]),
    "stop point": ("steer_tracked", Mutation(PA, "goal.after", "False"),
                   [("Plan", "test_no_pass_at_a_stop_point_the_walks_end_a_short_leg_or_a_no_pass_point")]),
    "no pass": ("steer_tracked", Mutation(PA, "goal.number in never", "False"),
                [("Plan", "test_no_pass_at_a_stop_point_the_walks_end_a_short_leg_or_a_no_pass_point")]),
    "short leg": ("steer_tracked", Mutation(PA, "math.dist((goal.x, goal.y), (after.x, after.y)) < min_leg", "False"),
                  [("Plan", "test_no_pass_at_a_stop_point_the_walks_end_a_short_leg_or_a_no_pass_point")]),
    "crossing": ("steer_tracked", Mutation("_Judges.__call__", "crossing is not None or self.passes is None",
                                           "self.passes is None"),
                 [("Pushes", "test_a_crossing_push_never_passes_and_a_pass_never_grants")]),
    "no lift short": ("steer", Mutation("steer_push", "sure and remaining <= radius + p.runon_u and not judge.passing",
                                        "sure and remaining <= radius + p.runon_u"),
                      [("Pushes", "test_a_push_passes_straight_points_on_and_ends_at_the_turn")]),
    "new leg's approach": ("steer", Mutation("steer_push", "(start, target, radius, number), best = leg[0], math.inf",
                                             "(start, target, radius, number) = leg[0]"),
                           [("Pushes", "test_never_longer_than_the_bound")]),
    "stall window kept": ("steer", Mutation("steer_push", "history = [(t, xy, math.hypot(target[0] - xy[0], target[1] - "
                                                          "xy[1])) for t, xy, _ in history]", "history = []"),
                          [("Pushes", "test_a_pass_keeps_the_stall_window")]),
    "move failed": ("steer", Mutation("steer_push", '_end(out, tick, "move_failed" if result is False else "move_overrun")',
                                      "_end(out, tick, 'ticks')"),
                    [("Pushes", "test_a_failed_move_after_the_ramp_ends_unclean_either_way")]),
}


WALKER_MUTATIONS = {  # move.Walker._walk's two lines: each removed, the pass=on walk's properties fail
    "loop head": Mutation("Walker._walk", "self.pos.passed(goal)", None),
    "reported goal": Mutation("Walker._walk", 'sent, self._goal = pushed["sent"], index + len(pushed.get("passes", ()))',
                              'sent = pushed["sent"]'),
}


class Mutations(unittest.TestCase):
    def test_the_walkers_lines_are_needed(self):
        original = sys.modules["android.move"]
        try:
            for name, mutation in WALKER_MUTATIONS.items():
                with self.subTest(name):
                    sys.modules["android.move"] = load("move", "android.move", mutation)  # crystal_walk imports it
                    goal_after = []
                    with self.assertRaises(AssertionError):
                        check_passing_walk(self, walk_arc(True, goal_after), goal_after, track=False)
        finally:
            sys.modules["android.move"] = original

    def test_each_rule_is_needed(self):
        global steer_tracked, steer
        originals = steer_tracked, steer
        try:
            for name, (module, mutation, tests) in MUTATIONS.items():
                with self.subTest(name):
                    mutant = load(module, f"{module}_mutant_1015", mutation)
                    globals()[module] = mutant
                    if module == "steer":  # the judges' module reads steer's names through its own import
                        steer_tracked = originals[0]
                    for case, method in tests:
                        result = unittest.TestResult()
                        globals()[case](method).run(result)
                        self.assertFalse(result.wasSuccessful(), f"{name}: {case}.{method} passed without the rule")
                    steer_tracked, steer = originals
        finally:
            steer_tracked, steer = originals
            sys.modules.pop("steer_tracked_mutant_1015", None)
            sys.modules.pop("steer_mutant_1015", None)


if __name__ == "__main__":
    unittest.main()

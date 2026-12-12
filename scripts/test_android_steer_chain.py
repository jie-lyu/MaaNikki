"""The walker's steered chain (risk 807; agent/android/move.py Walker._steerable, android.steer.chain) without a
device: python/python.exe -B scripts/test_android_steer_chain.py.

The walker side runs on android_test_support.walk's fake world (simulated clock, no real time); a steered push there
moves the character straight toward its target at the walker's own speed model until within radius + run-on, then the
run-on (the steering itself is test_android_steer's)."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import move  # noqa: E402
from android.move import DecisionExpired  # noqa: E402
from android.move import Goal  # noqa: E402
from android_test_support import hud  # noqa: E402
from android_test_support import walk as sim  # noqa: E402


def setUpModule():
    hud.pixel_free_frames()


RUNON_U = 1.2
LAG_SPAN_U = 6.0  # with World(lag=0.3): 1.8 u short on the first frame after the lift


class SteerIo(sim.FakeIo):
    """FakeIo with the dev chain's ``steer``: each call is one steered push (or ``results``' next entry: None = the
    channel not ready, an exception raised before anything is sent, a dict merged into the push's report)."""

    def __init__(self, world, clock, results=None, jump_u=0.0):
        super().__init__(world, clock)
        self.results = list(results or [])
        self.pushes = []
        self.jump_u = jump_u  # extra travel a push reports nothing about (a fix the gate must refuse)
        self.steer = self._steer

    def step(self, *args, **kwargs):
        floats = self.floats  # FakeIo.step numbers the next record by its steps and floats: the pushes count too
        self.floats = floats + [None] * len(self.pushes)
        try:
            return super().step(*args, **kwargs)
        finally:
            self.floats = floats

    def _steer(self, frame, start, target, radius, angle, max_s, not_after):
        assert frame is self.frames[-1], "a steered push must be decided on the frame just captured"
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        assert not any(kind == "step" and record["step"] == len(self.steps) + len(self.floats) + len(self.pushes)
                       for kind, record in self.records), "a step's record is written only after its lift"
        result = self.results.pop(0) if self.results else {}
        if result is None:
            return None
        if isinstance(result, BaseException):
            raise result
        x, y = self.world.position
        distance = math.dist((x, y), target)
        travel = max(0.0, distance - radius - RUNON_U)
        held = min(max_s, move.DEAD_S + travel / move.SPEED_U_S)
        result = dict(result)
        share = result.pop("travel", 1.0)  # the share of the way a push that ended early went
        moved = 0.0 if self.world.blocked else \
            share * min(distance, move.expected_distance(held) + RUNON_U) + self.jump_u
        heading = math.atan2(target[0] - x, -(target[1] - y))
        self.world.position = (x + moved * math.sin(heading), y - moved * math.cos(heading))
        # the minimap's lag after a lift is a time, not a share of the push (m2-settle: 0.95 u median, 2.8 u max short
        # of the settled position on the frame right after the lift): FakeIo's lag share of the last LAG_SPAN_U
        span = min(moved, LAG_SPAN_U)
        self.world.before = (self.world.position[0] - span * math.sin(heading),
                             self.world.position[1] + span * math.cos(heading))
        self.pushes.append({"frame": frame, "start": tuple(start), "target": tuple(target), "radius": radius,
                            "angle": angle, "max_s": max_s, "held": held})
        self.clock.t += held + self.OVERHEAD_S
        self.lift_at = self.clock()
        report = {"sent": True, "reason": "arrived", "held_s": round(held, 3), "final": list(self.world.position),
                  "clean": True, "ticks": int(held * 13), "rate": 13.0}
        report.update(result)
        return report


def walker(world, results=None, jump_u=0.0, **options):
    clock = sim.Clock()
    io = SteerIo(world, clock, results, jump_u)
    return move.Walker(io, sim.FakeReader(world), clock=clock, **options), io


def corner():
    """A chain with a corner: 15 u north, 12 u east (a right angle), then a last point 4 u further east (goals of the
    module under test: a mutant's Walker takes its own Goal)."""
    return [move.Goal(0, -15, 0.95), move.Goal(12, -15, 0.95), move.Goal(16, -15, 0.95)]


def steps_of(io):
    return [record for kind, record in io.records if kind == "step"]


class Chain(unittest.TestCase):
    def test_a_chain_with_a_corner_is_steered_leg_by_leg_and_the_last_point_by_steps(self):
        world = sim.World((0, 0), yaw=30.0, lag=0.3)
        walk, io = walker(world)
        result = walk.walk(corner(), (0.3, 0), 120)
        self.assertTrue(result.ok, result.message)
        targets = [push["target"] for push in io.pushes]
        self.assertEqual(targets[:2], [(0, -15), (12, -15)])  # one push per plain leg, the corner between them
        self.assertNotIn((16, -15), targets)  # the walk's last point: the step walker's
        # one push per leg and no blind step between them: each lift judged on a settled frame (the run-on shown)
        self.assertEqual(len(io.pushes), 2)
        self.assertTrue(all(step["frame"].number > io.pushes[1]["frame"].number for step in io.steps))
        self.assertLessEqual(math.dist(world.position, (16, -15)), 0.95)
        # every push began on a hud frame with the walker's own angle for that frame
        records = steps_of(io)
        steered = [r for r in records if "steered" in r]
        self.assertEqual(len(steered), len(io.pushes))
        for record, push in zip(steered, io.pushes):
            self.assertEqual(push["frame"].kind, "hud")
            self.assertAlmostEqual(record["angle"], round(push["angle"], 1))
            self.assertEqual(record["seconds"], round(push["held"], 3))  # the hold, not a blind step's seconds
            self.assertEqual(record["steered"]["reason"], "arrived")
            self.assertLessEqual(push["max_s"], move.STEER_MAX_S)

    def test_the_chain_needs_fewer_inputs_than_the_step_walker(self):
        world_a, world_b = sim.World((0, 0), yaw=30.0), sim.World((0, 0), yaw=30.0)
        walk_a, io_a = walker(world_a)
        self.assertTrue(walk_a.walk(corner(), (0, 0), 120).ok)
        walk_b, io_b = sim.walker(world_b)
        self.assertTrue(walk_b.walk(corner(), (0, 0), 120).ok)
        self.assertLess(len(io_a.pushes) + len(io_a.steps), len(io_b.steps))

    def test_off_the_walker_is_unchanged(self):
        """Without the io's steer (the product's RuntimeIo has none; DiagnosticIo's is None) the same walk sends the
        same steps with the same records."""
        runs = []
        for steer in ("absent", None):
            world = sim.World((0, 0), yaw=30.0, lag=0.3)
            walk, io = sim.walker(world)
            if steer is None:
                io.steer = None
            result = walk.walk(corner(), (0.3, 0), 120)
            runs.append((result.outcome, [(s["angle"], s["seconds"], s["jump_at"]) for s in io.steps],
                         steps_of(io), io.clock()))
        self.assertEqual(runs[0], runs[1])
        self.assertFalse(any("steered" in record for record in runs[0][2]))

    def test_a_channel_not_ready_leaves_the_step_to_the_walker(self):
        world = sim.World((0, 0), yaw=30.0)
        walk, io = walker(world, results=[None])
        self.assertTrue(walk.walk(corner(), (0, 0), 120).ok)
        first = steps_of(io)[0]
        self.assertNotIn("steered", first)
        self.assertLessEqual(first["seconds"], move.MAX_STEP_S)  # the walker's own blind step on that frame

    def test_a_push_not_confirmed_stops(self):
        walk, io = walker(sim.World((0, 0), yaw=30.0), results=[{"sent": False}])
        result = walk.walk(corner(), (0, 0), 120)
        self.assertEqual(result.outcome, "stopped")

    def test_an_expired_decision_is_taken_again_on_a_fresh_frame(self):
        walk, io = walker(sim.World((0, 0), yaw=30.0), results=[DecisionExpired("late")])
        self.assertTrue(walk.walk(corner(), (0, 0), 120).ok)
        self.assertGreater(io.pushes[0]["frame"].number, 1)

    def test_the_gate_counts_the_hold_and_is_not_widened(self):
        # a 15 u leg is one push of about 2.3 s: its fix is plausible for the hold, not for a blind step's 1.3 s
        walk, io = walker(sim.World((0, 0), yaw=30.0))
        self.assertTrue(walk.walk(corner(), (0, 0), 120).ok)
        self.assertGreater(io.pushes[0]["held"], move.MAX_STEP_S)
        # a fix farther than the hold allows (8 u more than the push could go) is refused as for any step
        walk, io = walker(sim.World((0, 0), yaw=30.0), jump_u=8.0)
        result = walk.walk(corner(), (0, 0), 120)
        self.assertEqual(result.outcome, "lost")

    def test_a_blocked_push_is_judged_by_the_walkers_stall_rule(self):
        world = sim.World((0, 0), yaw=30.0, blocked=True)
        walk, io = walker(world, results=[{"reason": "blocked"}] * 10)
        result = walk.walk(corner(), (0, 0), 120)
        self.assertEqual(result.outcome, "blocked")
        self.assertEqual(len(io.pushes), 1)  # a push stalled inside: that point is the step walker's (STEER_KEEP_REASONS)
        self.assertEqual(len(io.steps), move.STALL_STEPS - 1)

    def test_a_push_ended_by_the_channel_hands_that_point_to_the_step_walker(self):
        # 12-11 21:23, route 2's point 38: the fast fix untrusted on every push's first tick
        walk, io = walker(sim.World((0, 0), yaw=30.0), results=[{"reason": "lost", "travel": 0.05}])
        self.assertTrue(walk.walk(corner(), (0, 0), 120).ok)
        records = steps_of(io)
        self.assertEqual(records[0]["steered"]["reason"], "lost")
        after = [r for r in records[1:] if r["goal"] == 0]
        self.assertTrue(after and all("steered" not in r for r in after))  # the rest to point 0: blind steps
        self.assertIn((12, -15), [push["target"] for push in io.pushes])  # the next point is steered again
        for reason in move.STEER_KEEP_REASONS:
            with self.subTest(reason=reason):
                walk, io = walker(sim.World((0, 0), yaw=30.0), results=[{"reason": reason}])
                walk.walk(corner(), (0, 0), 120)
                self.assertNotIn(0, walk._unsteered)

    def test_the_push_never_outlasts_the_deadline(self):
        walk, io = walker(sim.World((0, 0), yaw=30.0))
        result = walk.walk(corner(), (0, 0), 3.0)  # 3 s for 31 u
        for push in io.pushes:
            self.assertLessEqual(push["max_s"], 3.0 - move.DEADLINE_MARGIN_S)
        self.assertEqual(result.outcome, "timeout")


class TakeOff(unittest.TestCase):
    """A float starts from the float code's own approach: the leg to a take-off point and the float point itself
    are never steered."""

    @staticmethod
    def route():
        return [move.Goal(0, -12, 0.95), move.Goal(0, -24, 0.95), move.Goal(0, -28, 0.95),
                move.Goal(0, -37, 1.25, jump=True, jump_mode="float")]

    def setUp(self):
        bound = patch.object(move, "FLOAT_MAX_HOLD_S", 3.2)
        bound.start()
        self.addCleanup(bound.stop)

    def test_the_take_off_leg_and_the_float_are_the_walkers(self):
        walk, io = walker(sim.World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        walk.walk(self.route(), (0, 0), 120)
        targets = {push["target"] for push in io.pushes}
        self.assertEqual(targets, {(0, -12)})  # neither the approach's first leg (to -24) nor the take-off leg
        self.assertEqual(len(io.floats), 1)
        self.assertGreater(io.floats[0]["frame"].number, io.pushes[-1]["frame"].number)
        # between the last push and the float: at least one controller look and the walker's own step(s) or checks
        self.assertTrue(all(step["frame"].number > io.pushes[-1]["frame"].number for step in io.steps))


def bare_walker(steer=object()):
    io = types.SimpleNamespace(steer=steer)
    return move.Walker(io, sim.FakeReader(sim.World((0, 0))), clock=sim.Clock())


class Steerable(unittest.TestCase):
    """Walker._steerable, a test per condition (each removed by a mutation below)."""

    GOALS = [Goal(0, -10), Goal(0, -20), Goal(0, -30)]

    def call(self, goals=None, index=0, remaining=10.0, **kinds):
        state = dict(aim=None, jump_at=None, unstuck=False, edge=False, stuck=None, floating=False)
        state.update(kinds)
        walk = bare_walker()
        return walk._steerable(goals or self.GOALS, index, remaining, state["aim"], state["jump_at"],
                               state["unstuck"], state["edge"], state["stuck"], state["floating"])

    def test_a_plain_leg_is_steered(self):
        self.assertIsNotNone(self.call())
        self.assertIsNotNone(self.call(index=1))

    def test_no_steer_no_push(self):
        walk = bare_walker(None)
        self.assertIsNone(walk._steerable(self.GOALS, 0, 10.0, None, None, False, False, None, False))

    def test_an_aimed_step(self):
        self.assertIsNone(self.call(aim=("align", 0.0, 0.5)))

    def test_a_jump_in_the_step(self):
        self.assertIsNone(self.call(jump_at=0.4))

    def test_an_unstuck_step(self):
        self.assertIsNone(self.call(unstuck=True))

    def test_an_edge_hop_step(self):
        self.assertIsNone(self.call(edge=True))

    def test_a_way_out_of_the_terrain(self):
        self.assertIsNone(self.call(stuck=("jump", 0.0)))

    def test_a_float_point_being_floated(self):
        self.assertIsNone(self.call(floating=True))

    def test_the_last_point(self):
        self.assertIsNone(self.call(index=2))

    def test_a_jump_point(self):
        goals = [Goal(0, -10, jump=True, jump_mode="single"), *self.GOALS[1:]]
        self.assertIsNone(self.call(goals))

    def test_a_point_with_an_action(self):
        goals = [Goal(0, -10, action="wait", params={"seconds": 1}), *self.GOALS[1:]]
        self.assertIsNone(self.call(goals))

    def test_an_edge_hop_point(self):
        goals = [Goal(0, -10, edge_hop_u=3.0, edge_hop_steps=1), *self.GOALS[1:]]
        self.assertIsNone(self.call(goals))

    def test_close_to_the_point(self):
        self.assertIsNone(self.call(remaining=move.STEER_MIN_U - 0.01))
        self.assertIsNotNone(self.call(remaining=move.STEER_MIN_U))

    def test_a_point_handed_back(self):
        walk = bare_walker()
        walk._unsteered.add(0)
        self.assertIsNone(walk._steerable(self.GOALS, 0, 10.0, None, None, False, False, None, False))
        self.assertIsNotNone(walk._steerable(self.GOALS, 1, 10.0, None, None, False, False, None, False))

    def test_the_waypoint_an_approach_starts_from(self):
        # STEER_APPROACH: before a single-jump point, an edge-hop point, and two before a float point
        cases = {"single": [Goal(0, -10), Goal(0, -20, jump=True, jump_mode="single"), Goal(0, -30)],
                 "edge hop": [Goal(0, -10), Goal(0, -20, edge_hop_u=3.0, edge_hop_steps=1), Goal(0, -30)],
                 "float": [Goal(0, -10), Goal(0, -20), Goal(0, -30, 1.25, jump=True, jump_mode="float"), Goal(0, -40)]}
        for name, goals in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.call(goals))
        # three before a float point: steered
        goals = [Goal(0, -10), Goal(0, -20), Goal(0, -30), Goal(0, -40, 1.25, jump=True, jump_mode="float")]
        self.assertIsNotNone(self.call(goals))

    def test_a_take_off_point(self):
        goals = [Goal(0, -10), Goal(0, -20, 1.25, jump=True, jump_mode="float"), Goal(0, -30)]
        self.assertIsNone(self.call(goals))


MUTATIONS = {
    "aim": ("steer is None or aim is not None or ", "steer is None or ", "Steerable", "test_an_aimed_step"),
    "jump_at": ("or jump_at is not None or unstuck", "or unstuck", "Steerable", "test_a_jump_in_the_step"),
    "unstuck": ("or unstuck or edge or", "or edge or", "Steerable", "test_an_unstuck_step"),
    "edge": ("or unstuck or edge or stuck is not None \\\n", "or unstuck or stuck is not None \\\n", "Steerable",
             "test_an_edge_hop_step"),
    "stuck": ("or stuck is not None \\\n                or floating:", "\\\n                or floating:",
              "Steerable", "test_a_way_out_of_the_terrain"),
    "floating": ("\\\n                or floating:\n            return None\n        goal = goals[index]",
                 ":\n            return None\n        goal = goals[index]", "Steerable", "test_a_float_point_being_floated"),
    "last": ("if index == len(goals) - 1 or goal.jump", "if goal.jump", "Steerable", "test_the_last_point"),
    "jump point": ("or goal.jump or goal.action", "or goal.action", "Steerable", "test_a_jump_point"),
    "action": ("or goal.action or goal.edge_hop_u", "or goal.edge_hop_u", "Steerable", "test_a_point_with_an_action"),
    "edge hop point": ("or goal.edge_hop_u > 0 or remaining", "or remaining", "Steerable", "test_an_edge_hop_point"),
    "near": ("goal.edge_hop_u > 0 or remaining < STEER_MIN_U \\", "goal.edge_hop_u > 0 \\", "Steerable",
             "test_close_to_the_point"),
    "approach jump": ("if following.jump or following.edge_hop_u > 0 or", "if following.edge_hop_u > 0 or",
                      "Steerable", "test_a_take_off_point"),
    "approach edge hop": ("or following.edge_hop_u > 0 or (index", "or (index", "Steerable",
                          "test_the_waypoint_an_approach_starts_from"),
    "approach float": ('or (index + 2 < len(goals) and goals[index + 2].jump\n', "or (False and goals[index + 2].jump\n",
                       "Steerable", "test_the_waypoint_an_approach_starts_from"),
    "handed back": (" \\\n                or index in self._unsteered:", ":", "Steerable", "test_a_point_handed_back"),
    "hand back": ('if pushed["reason"] not in STEER_KEEP_REASONS:', "if False:", "Chain",
                  "test_a_push_ended_by_the_channel_hands_that_point_to_the_step_walker"),
    "held seconds": ('seconds = pushed["held_s"] if pushed["held_s"] is not None else hold',
                     "seconds = seconds", "Chain", "test_the_gate_counts_the_hold_and_is_not_widened"),
    "settled": ("if pushed is not None and not self._settled(obs):", "if False:", "Chain",
                "test_a_chain_with_a_corner_is_steered_leg_by_leg_and_the_last_point_by_steps"),
    "deadline": ("hold = min(STEER_MAX_S, self.deadline - self.clock() - DEADLINE_MARGIN_S)", "hold = STEER_MAX_S",
                 "Chain", "test_the_push_never_outlasts_the_deadline"),
}


class Mutations(unittest.TestCase):
    def test_each_condition_is_needed(self):
        source = (ROOT / "agent" / "android" / "move.py").read_bytes().decode("utf-8").replace("\r\n", "\n")
        original = move
        try:
            for name, (old, new, case, method) in MUTATIONS.items():
                with self.subTest(name):
                    self.assertEqual(source.count(old), 1, name)
                    mutant = types.ModuleType("move_mutant_807")
                    sys.modules["move_mutant_807"] = mutant  # dataclasses look their module up
                    exec(compile(source.replace(old, new), "move_mutant_807.py", "exec"), mutant.__dict__)
                    globals()["move"] = mutant
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertFalse(result.wasSuccessful(), f"{name}: {case}.{method} passed without the check")
        finally:
            globals()["move"] = original
            sys.modules.pop("move_mutant_807", None)


class ChainAdapter(unittest.TestCase):
    """android.steer.chain: the walker's push, nothing sent when the channel is not ready."""

    def test_not_ready_sends_nothing(self):
        from android import steer
        from android.target import UnsupportedInput
        lines = []
        sent = []
        with patch.object(steer, "ready", side_effect=UnsupportedInput("x")), \
                patch.object(steer, "send_push", side_effect=lambda *a, **k: sent.append(a)):
            push = steer.chain(object(), object(), lambda kind, **record: lines.append(kind))
            self.assertIsNone(push(object(), (0, 0), (0, -10), 0.95, 270.0, 4.0, 1.0))
        self.assertEqual((sent, lines), ([], ["chain_refused"]))

    def test_a_push_reports_its_hold_and_caps_the_time(self):
        from android import steer
        out = steer.Outcome("arrived")
        out.ticks = [{}] * 26
        out.final = (0.4, -9.1)
        out.began, out.lifted_at = 10.0, 12.0
        seen = {}

        def fake_send(rt, frame, start, target, radius, angle, not_after, reader, params):
            seen["params"] = params
            return True, out
        lines = []
        with patch.object(steer, "ready", return_value=object()), patch.object(steer, "send_push", fake_send):
            push = steer.chain(object(), object(), lambda kind, **record: lines.append((kind, record)))
            info = push(object(), (0, 0), (0, -10), 0.95, 270.0, 9.0, 1.0)
        self.assertEqual(info, {"sent": True, "reason": "arrived", "held_s": 2.0, "final": [0.4, -9.1], "clean": True,
                                "ticks": 26, "rate": 13.0})
        self.assertEqual(seen["params"].max_s, steer.PUSH_MAX_S)  # never above the orchestrator's 4.0 s
        self.assertEqual(seen["params"].runon_u, steer.CHAIN_RUNON_U)
        self.assertEqual(lines[0][0], "chain_push")


if __name__ == "__main__":
    unittest.main()

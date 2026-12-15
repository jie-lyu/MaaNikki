"""Risk 564 (the orchestrator 12-14 20:02): the route's end confirmed by a reading since the final step's lift.
python/python.exe -B scripts/test_android_walk_end.py.

Runs on any OS: no emulator, adb or controller; no frames. The walk loop runs against the scripted world (android_test_
support.walk) with each look after the final step read as recorded on route 2's last point (map numbers only, from the
device runs of 12-14: control 2 of lead 135 "L2", lead 137's runs A, B, D, lead 136's arrived runs 5 and 7). At the
route's last point, while nothing was sent since the final step's lift, every look since that lift is judged against
the step's modelled end by the ordinary rule of its own class (walk_position.LookPosition.confirm_end); when accepted
looks disagree, a reliable one (a plain match) outranks a ridge reading's candidate, and within a class the latest
decides; the deciding look inside the point's radius confirms the end. Everything else unchanged.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import move  # noqa: E402
from android import walk_position as wp  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android_test_support import walk as sim  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402

P49 = (830.5, 936.8)  # route 2's last point (xinghai_crystal_2 point 49), radius 2.2
RADIUS = 2.2
PHANTOM = (834.33, 934.9)  # the false ridge candidate beside it (4.27 u from the point)
SHAPE = (10.3, 0.4, 53.8)  # its readings' Fix.ridge on 12-14


def plain(x, y, score=0.652, reliable=True, method="luma"):
    return Fix(x, y, score, 330.0, 1.0, reliable, method)


def ridge(x, y, candidate, shape=SHAPE):
    """A ridge reading as minimap.Fix returns it (not reliable; the walker resolves its candidate)."""
    return Fix(x, y, 0.65, 330.0, 1.0, False, "luma", ridge=shape, ridge_candidate=candidate)


FALSE = ridge(830.8, 936.6, (*PHANTOM, 0.767))  # a reading whose candidate is the false point
# The recorded ends: (origin = the fix the final step was decided on, {frame: reading}); frame 2 is the look right
# after the lift, 3 the settled look (or, when 2 was refused, the wider retry), 4 the wider retry after 3.
ENDS = {
    "L2": ((829.23, 939.02), {2: plain(830.12, 936.83), 3: ridge(830.83, 936.67, (834.33, 934.88, 0.768)),
                              4: ridge(830.83, 936.67, (834.33, 934.88, 0.768))}),
    "A": ((829.33, 939.48), {2: FALSE, 3: plain(830.83, 936.08), 4: plain(830.83, 936.08)}),
    "B": ((829.27, 939.52), {2: FALSE, 3: ridge(830.83, 936.08, (830.52, 936.52, 0.765), (9.6, 1.5, 58.7)),
                             4: ridge(830.83, 936.08, (830.52, 936.52, 0.765), (9.6, 1.5, 58.7))}),
    "D": ((828.825, 938.925), {2: FALSE, 3: FALSE}),
    "5": ((828.17, 941.08), {2: plain(830.83, 936.67), 3: plain(830.83, 936.67)}),
    "N1": ((828.17, 940.67), {2: plain(831.12, 936.73), 3: ridge(831.52, 935.83, (*PHANTOM, 0.77), (9.0, 2.7, 32.8)),
                              4: ridge(831.52, 935.83, (*PHANTOM, 0.77), (9.0, 2.7, 32.8))}),  # 12-14 20:40, lead 138
    "7": ((829.27, 939.52), {2: ridge(830.9, 936.2, (830.58, 936.48, 0.77)), 3: plain(830.6, 936.5)}),
}


def run(origin, readings, goal=None, position=None, goals=None):
    """One walk from ``origin`` to route 2's last point (``goal``), the looks after the final step read as
    ``readings``; through the module-level ``move`` and ``wp`` (a planted fault swaps either)."""
    world = sim.World(origin, yaw=0.0)
    clock = sim.Clock()
    io = sim.FakeIo(world, clock)
    reader = sim.FakeReader(world, bad=readings)
    walker = move.Walker(io, reader, clock=clock, position=position or wp.LookPosition)
    result = walker.walk(goals or [goal or move.Goal(*P49, RADIUS)], origin, 60)
    return walker, io, reader, result


class RecordedEnds(unittest.TestCase):
    def test_the_recorded_ends_are_confirmed_by_their_true_look(self):
        for name, at in (("L2", (830.12, 936.83)), ("A", (830.83, 936.08)), ("B", (830.52, 936.52)),
                         ("N1", (831.12, 936.73))):
            with self.subTest(run=name):
                walker, io, reader, result = run(*ENDS[name])
                self.assertEqual(result.outcome, "arrived", result.message)
                self.assertEqual(len(io.steps), 1)  # nothing more sent than the final step
                self.assertEqual(io.saved, [])
                self.assertEqual(len(reader.calls), 4)  # first fix, lift look, settled look, wider retry
                self.assertEqual(tuple(round(v, 2) for v in result.position), at)
                self.assertLessEqual(math.dist(result.position, P49), RADIUS)
                self.assertEqual(walker.pos.position, result.position)  # the false point is not left behind
                self.assertEqual(walker.pos._anchor, result.position)

    def test_d_stays_unconfirmed(self):
        walker, io, reader, result = run(*ENDS["D"])
        self.assertEqual(result.outcome, move.END_UNCONFIRMED)
        self.assertEqual(len(reader.calls), 3)  # first fix, lift look, wider retry
        self.assertEqual(len(io.steps), 1)

    def test_the_arrived_runs_arrive_as_before_without_the_rule(self):
        for name, at in (("5", (830.83, 936.67)), ("7", (830.6, 936.5))):
            with self.subTest(run=name):
                walker, io, reader, result = run(*ENDS[name])
                self.assertEqual(result.outcome, "arrived", result.message)
                self.assertEqual(tuple(round(v, 2) for v in result.position), at)
                self.assertEqual(len(reader.calls), 3)  # the lift look, the settled look; no wider retry


class Refusals(unittest.TestCase):
    def a_with(self, look, goal=None):
        """Run A with its settled look and its retry both ``look``."""
        origin, readings = ENDS["A"]
        return run(origin, {**readings, 3: look, 4: look}, goal)

    def test_a_plain_match_outside_the_radius_does_not_confirm(self):
        look = plain(828.4, 938.0)  # 2.42 u from the point, 6.7 u from the false anchor
        self.assertGreater(math.dist((look.x, look.y), P49), RADIUS)
        self.assertEqual(self.a_with(look)[3].outcome, move.END_UNCONFIRMED)

    def test_a_reading_its_class_refuses_does_not_confirm_inside_the_radius(self):
        for name, look in (("below the score floor", plain(830.83, 936.08, score=0.3, reliable=False)),
                           ("known terrain edges", plain(830.83, 936.08, method="known_terrain_edges")),
                           ("match error", plain(830.83, 936.08, reliable=False, method="match_error")),
                           ("a ridge reading without a candidate", ridge(830.83, 936.08, None))):
            with self.subTest(look=name):
                self.assertLessEqual(math.dist((look.x, look.y), P49), RADIUS)
                walker, io, reader, result = self.a_with(look)
                self.assertEqual(result.outcome, move.END_UNCONFIRMED)
                self.assertEqual(len(io.steps), 1)

    def test_a_false_lift_look_overruled_by_later_trusted_readings_off_the_point(self):
        # the review's case: a false plain match at the point right after the lift, then two trusted readings 4.4 u
        # away (where a blocked character stands), each refused against that anchor: not confirmed
        origin, _ = ENDS["A"]
        away = plain(828.2, 940.6)
        self.assertGreater(math.dist((away.x, away.y), P49), RADIUS)
        walker, io, reader, result = run(origin, {2: plain(*P49), 3: away, 4: away})
        self.assertEqual(result.outcome, move.END_UNCONFIRMED)
        self.assertEqual(len(reader.calls), 4)

    def test_a_last_point_with_an_action_is_not_confirmed_by_the_rule(self):
        goal = move.Goal(*P49, RADIUS, action="wait", params={"seconds": 1})
        self.assertEqual(self.a_with(plain(830.83, 936.08), goal)[3].outcome, move.END_UNCONFIRMED)

    def test_not_the_last_point_stays_lost(self):
        weak = Fix(0, 0, 0.3, 0.0, 1.0, False)
        for goals in ([move.Goal(0, -5), move.Goal(0, -10)],  # the step's point is not the last
                      [move.Goal(0, -12)]):  # the step to the last point whose plan does not reach it
            with self.subTest(goals=goals):
                walker, io, reader, result = run((0.0, 0.0), {2: weak, 3: weak}, goals=goals)
                self.assertEqual(result.outcome, "lost")
                self.assertEqual(len(io.steps), 1)


class ConfirmEnd(unittest.TestCase):
    """LookPosition.confirm_end on its own: a step from O along 0 deg (map up) whose modelled end is the goal."""
    O = (0.0, 0.0)
    GOAL = move.Goal(0.0, -3.0, RADIUS)

    def stand(self, *looks, position=None):
        pos = (position or wp.LookPosition)()
        seconds = move.DEAD_S + 3.0 / move.SPEED_U_S  # the modelled end is the goal itself
        pos.released(1.0, (0.0, True))
        pos.step(self.O, seconds, 0.0)
        for i, fix in enumerate(looks):
            pos.observe(object(), fix, 1.5 + i)
        return pos

    def test_the_latest_accepted_reading_inside_the_radius(self):
        first, second = plain(0.3, -3.2), plain(-0.4, -2.6)
        pos = self.stand(first, FALSE, second, Fix(0, 0, 0.3, 0.0, 1.0, False))
        self.assertIs(pos.confirm_end(self.GOAL), second)

    def test_a_ridge_candidate_judged_against_the_modelled_end(self):
        inside = ridge(5.0, 0.0, (0.5, -2.0, 0.8))
        found = self.stand(inside).confirm_end(self.GOAL)
        self.assertIsNotNone(found)
        self.assertEqual((found.x, found.y, found.method), (0.5, -2.0, move.RIDGE_METHOD))
        # a step that went nowhere near: the same candidate is outside its gate, and stays unconfirmed
        pos = wp.LookPosition()
        pos.released(1.0, (0.0, True))
        pos.step((0.0, 9.0), move.DEAD_S + 3.0 / move.SPEED_U_S, 180.0)  # modelled end (0, 12)
        pos.observe(object(), inside, 1.5)
        self.assertIsNone(pos.confirm_end(self.GOAL))
        # plausible for the step (2 u from its origin) but 5 u from its modelled end (0, -3), gate 4.4: refused
        behind = ridge(5.0, 0.0, (0.0, 2.0, 0.8))
        self.assertIsNone(self.stand(behind).confirm_end(move.Goal(0.0, 2.0, RADIUS)))

    def test_a_later_accepted_reading_outside_the_radius_decides(self):
        pos = self.stand(plain(0.0, -3.0), plain(0.0, 1.5))  # the later one 4.5 u from the point, plausible
        self.assertIsNone(pos.confirm_end(self.GOAL))

    def test_a_plain_match_outranks_a_later_ridge_candidate(self):
        inside, away = plain(0.3, -3.0), ridge(4.0, -1.0, (3.5, -1.0, 0.8))  # the candidate 4.03 u off, in its gate
        self.assertIs(self.stand(inside, away).confirm_end(self.GOAL), inside)
        self.assertIsNone(self.stand(plain(0.0, 1.5), ridge(1.0, -3.0, (0.2, -2.8, 0.8))).confirm_end(self.GOAL))

    def test_only_ridge_candidates_the_latest_decides(self):
        inside, away = ridge(1.0, -3.0, (0.2, -2.8, 0.8)), ridge(4.0, -1.0, (3.5, -1.0, 0.8))
        self.assertIsNone(self.stand(inside, away).confirm_end(self.GOAL))
        found = self.stand(away, inside).confirm_end(self.GOAL)
        self.assertIsNotNone(found)
        self.assertEqual(found.x, 0.2)

    def test_a_plain_match_the_step_cannot_have_walked_to(self):
        pos = wp.LookPosition()
        pos.released(1.0, (0.0, True))
        pos.step((0.0, 30.0), move.DEAD_S + 3.0 / move.SPEED_U_S, 0.0)  # 30 u away: not plausible for the step
        pos.observe(object(), plain(0.0, -3.0), 1.5)
        self.assertIsNone(pos.confirm_end(self.GOAL))

    def test_an_input_between_the_looks(self):
        pos = self.stand(plain(0.0, -3.0))
        self.assertIsNotNone(pos.confirm_end(self.GOAL))
        pos.released(2.0)  # any gesture after the reading: its looks are not this stand's
        self.assertIsNone(pos.confirm_end(self.GOAL))
        pos.step((0.0, -3.0), 0.0, None)
        pos.observe(object(), FALSE, 2.5)
        self.assertIsNone(pos.confirm_end(self.GOAL))

    def test_before_the_step_is_told(self):
        pos = self.stand()
        pos.released(2.0)  # another gesture lifted, its Step not told (Walker._lifted): the last step is not its
        pos.observe(object(), plain(0.0, -3.0), 2.5)
        self.assertIsNone(pos.confirm_end(self.GOAL))

    def test_the_tracked_position_never_confirms(self):
        pos = wp.TrackedPosition()
        pos.last_step, pos._stepped = wp.Step(self.O, move.DEAD_S + 3.0 / move.SPEED_U_S, 0.0, None, 0.0), True
        pos.looks = [plain(0.0, -3.0)]
        self.assertIsNone(pos.confirm_end(self.GOAL))


LP = "LookPosition.confirm_end"
POSITION_FAULTS = {
    "no radius": (Mutation(LP, "_distance((decided.x, decided.y), (goal.x, goal.y)) > goal.radius", "False"),
                  [("Refusals", "test_a_plain_match_outside_the_radius_does_not_confirm"),
                   ("Refusals", "test_a_false_lift_look_overruled_by_later_trusted_readings_off_the_point"),
                   ("ConfirmEnd", "test_a_later_accepted_reading_outside_the_radius_decides")]),
    "class order swapped": (Mutation(LP, "latest.get(True, latest.get(False))", "latest.get(False, latest.get(True))"),
                            [("RecordedEnds", "test_the_recorded_ends_are_confirmed_by_their_true_look"),
                             ("ConfirmEnd", "test_a_plain_match_outranks_a_later_ridge_candidate")]),
    "earliest instead of latest": (Mutation(LP, "latest.setdefault(reliable, fix)",
                                            "latest.__setitem__(reliable, fix)"),
                                   [("Refusals", "test_a_false_lift_look_overruled_by_later_trusted_readings_"
                                                 "off_the_point"),
                                    ("ConfirmEnd", "test_a_later_accepted_reading_outside_the_radius_decides"),
                                    ("ConfirmEnd", "test_only_ridge_candidates_the_latest_decides")]),
    "plain matches only": (Mutation(LP, "latest.get(True, latest.get(False))", "latest.get(True)"),
                           [("RecordedEnds", "test_the_recorded_ends_are_confirmed_by_their_true_look")]),
    "no ridge gate": (Mutation(LP, "resolve_ridge(fix, (predicted, gate))", "resolve_ridge(fix, (predicted, math.inf))"),
                      [("ConfirmEnd", "test_a_ridge_candidate_judged_against_the_modelled_end")]),
    "no plausibility": (Mutation(LP, "LookPosition.plausible(self, fix, step.origin, step.seconds, None, step.reach, "
                                     "step.carry)", "True"),
                        [("Refusals", "test_a_reading_its_class_refuses_does_not_confirm_inside_the_radius"),
                         ("ConfirmEnd", "test_a_plain_match_the_step_cannot_have_walked_to")]),
    "any method": (Mutation(LP, "fix is None or fix.method not in END_METHODS", "fix is None"),
                   [("Refusals", "test_a_reading_its_class_refuses_does_not_confirm_inside_the_radius")]),
    "a ridge reading taken as read": (Mutation(LP, "fix = resolve_ridge(fix, (predicted, gate))[0]", None),
                                      [("RecordedEnds", "test_the_recorded_ends_are_confirmed_by_their_true_look"),
                                       ("ConfirmEnd", "test_a_ridge_candidate_judged_against_the_modelled_end")]),
    "a ridge reading never taken": (Mutation(LP, "fix = resolve_ridge(fix, (predicted, gate))[0]", "continue"),
                                    [("RecordedEnds", "test_the_recorded_ends_are_confirmed_by_their_true_look")]),
    "looks kept over a lift": (Mutation("LookPosition.released", "(self.lift_at, self._stepped, self.looks) = "
                                                                 "(t, False, [])",
                                        "(self.lift_at, self._stepped) = (t, False)"),
                               [("ConfirmEnd", "test_an_input_between_the_looks")]),
    "an action point taken": (Mutation(LP, "goal.action or step is None or not self._stepped",
                                       "step is None or not self._stepped"),
                              [("Refusals", "test_a_last_point_with_an_action_is_not_confirmed_by_the_rule")]),
    "before the step": (Mutation(LP, "goal.action or step is None or not self._stepped", "goal.action or step is None"),
                        [("ConfirmEnd", "test_before_the_step_is_told")]),
    "the false anchor kept": (Mutation(LP, "self._anchor = None", None),
                              [("RecordedEnds", "test_the_recorded_ends_are_confirmed_by_their_true_look")]),
    "the tracked position confirms": (Mutation("TrackedPosition.confirm_end", "None", "super().confirm_end(goal)"),
                                      [("ConfirmEnd", "test_the_tracked_position_never_confirms")]),
}
MOVE_FAULTS = {
    "the rule never asked": (Mutation("Walker._track", "self._end_step and (end := self.pos.confirm_end("
                                                       "self._end_step)) is not None", "False"),
                             [("RecordedEnds", "test_the_recorded_ends_are_confirmed_by_their_true_look")]),
    "the end at any point": (Mutation("Walker._walk", "index == len(goals) - 1 and expected_distance(seconds) >= "
                                                      "remaining - goal.radius and goal",
                                      "expected_distance(seconds) >= remaining - goal.radius and goal"),
                             [("Refusals", "test_not_the_last_point_stays_lost")]),
}


class PlantedFaults(unittest.TestCase):
    def check(self, faults, file, name):
        global move, wp
        original = move, wp
        try:
            for fault, (mutation, tests) in faults.items():
                mutant = load(file, name, mutation)
                if file == "move":
                    move = mutant
                else:
                    wp = mutant
                for case, method in tests:
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertTrue(result.failures, f"{fault}: {case}.{method} did not fail an assertion "
                                                     f"({len(result.errors)} errors: {result.errors[:1]})")
                move, wp = original
        finally:
            move, wp = original
            sys.modules.pop(name, None)

    def test_each_planted_fault_in_the_position_is_caught(self):
        self.check(POSITION_FAULTS, "walk_position", "walk_position_mutant564")

    def test_each_planted_fault_in_the_walker_is_caught(self):
        self.check(MOVE_FAULTS, "move", "move_mutant564")


if __name__ == "__main__":
    unittest.main()

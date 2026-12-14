"""A stretch's re-anchor carries the re-anchor run's velocity (agent/android/walk_track.py ``Tracker.velocity``,
walk_stretch.Stretch.run_velocity; risk 1024): the re-anchor is an ``anchor()``, the only believed fix, and the velocity
from fixes needs two -- so until a second believed fix the estimate stood still, and a lift then carried no run-on.
The device case (20261214-140119, route 2's crossing push): re-anchored 0.26 s before the lift, three candidates, no
second fix; the first standing look lay 2.80 u from the estimate (the candidate gate is 1.5 u) and was refused. Its
readings (time from the push's grant, x, y, trusted) as literal data, replayed by the call sequence the device made.
Fake time only. python/python.exe -B scripts/test_android_walk_track_reanchor.py. No device, no frames."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import walk_stretch as ws, walk_track as wt  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402

ANCHOR = (-0.891, (857.67, 965.23))  # the push's deciding look (a believed fix; the replay starts from it)
STRETCH = (2.336, (863.0, 962.81), (876.55, 955.56))  # named at the first reading the device judged "stretch"
LIFT, LOOK = 6.368, (6.558, (888.62, 950.62))  # the lift; the first standing look (an untrusted reading)
READINGS = (  # the push's readings (t, x, y, trusted), the standing ones before the grant (t < 0) first
    (-0.881, 857.67, 965.23, 1), (0.0, 858.38, 965.23, 1), (1.055, 858.38, 965.23, 1), (1.114, 858.38, 965.23, 1),
    (1.179, 858.38, 965.23, 1), (1.27, 858.38, 965.23, 1), (1.327, 858.38, 965.23, 1), (1.38, 858.38, 965.23, 1),
    (1.433, 858.38, 965.23, 1), (1.486, 858.42, 964.77, 1), (1.569, 858.42, 964.77, 1), (1.623, 859.12, 964.77, 1),
    (1.675, 859.12, 964.77, 1), (1.73, 859.12, 964.77, 1), (1.782, 859.52, 964.08, 1), (1.87, 860.27, 963.48, 0),
    (1.929, 860.27, 963.48, 0), (2.274, 862.52, 962.27, 0), (2.336, 862.52, 962.27, 0), (2.395, 863.23, 962.27, 0),
    (2.449, 863.73, 961.77, 1), (2.505, 863.73, 961.77, 1), (2.592, 865.02, 961.73, 0), (2.648, 865.02, 961.73, 0),
    (2.706, 865.52, 961.08, 0), (2.759, 865.52, 961.08, 0), (2.814, 865.52, 961.08, 0), (2.902, 866.27, 961.02, 0),
    (2.96, 866.73, 960.48, 0), (3.015, 866.73, 960.48, 0), (3.087, 868.17, 960.52, 0), (3.143, 868.17, 960.52, 0),
    (3.23, 868.62, 960.52, 0), (3.566, 871.08, 959.62, 0), (3.624, 871.12, 959.62, 0), (3.679, 871.48, 959.67, 0),
    (3.735, 871.42, 959.67, 0), (3.792, 872.08, 959.67, 0), (3.877, 872.08, 959.67, 0), (3.933, 873.33, 958.52, 0),
    (3.994, 873.33, 958.52, 0), (4.068, 873.33, 958.52, 0), (4.158, 874.48, 958.58, 0), (4.219, 874.48, 958.58, 0),
    (4.288, 875.77, 957.67, 0), (4.351, 875.77, 957.67, 0), (4.449, 877.23, 957.27, 0), (4.508, 876.42, 957.67, 0),
    (4.843, 878.62, 957.38, 0), (4.915, 879.38, 956.52, 0), (4.976, 879.38, 956.58, 0), (5.031, 879.58, 956.83, 0),
    (5.086, 879.58, 956.83, 0), (5.175, 879.77, 956.58, 0), (5.234, 879.77, 956.58, 0), (5.297, 880.48, 956.48, 0),
    (5.354, 881.33, 956.33, 0), (5.412, 881.33, 956.33, 0), (5.5, 881.42, 956.17, 0), (5.556, 881.62, 955.83, 0),
    (5.612, 882.52, 955.62, 0), (5.675, 882.58, 955.58, 0), (5.731, 882.58, 955.58, 0), (5.817, 884.52, 953.62, 0),
    (6.113, 886.33, 953.23, 0), (6.173, 885.52, 953.33, 0), (6.227, 886.62, 952.58, 0), (6.284, 886.62, 952.58, 0),
)
GATE_U = 1.5  # walk_track.CANDIDATE_U (the candidate gate the look was refused by)


def replay(tracker_class=None):
    """The device's call sequence; returns the tracker and the verdicts from the re-anchor on."""
    tracker = (tracker_class or wt.Tracker)()
    tracker.anchor(*ANCHOR)
    verdicts, pushed = [], False
    for t, x, y, trusted in READINGS:  # the standing ones before the grant first
        if t >= 0.0 and not pushed:
            tracker.push(0.0, wt.RUN)
            pushed = True
        if t == STRETCH[0]:
            tracker.stretch(*STRETCH)
        verdict = tracker.observe(wt.Observation(t, (x, y), bool(trusted)))
        if verdicts or verdict == "reanchored":
            verdicts.append(verdict)
    tracker.lifted(LIFT)
    return tracker, verdicts


class DeviceReanchor(unittest.TestCase):
    def test_the_replay_reanchors_where_the_device_did(self):
        tracker, verdicts = replay()
        self.assertEqual(verdicts, ["reanchored", "candidate", "candidate", "candidate"])
        self.assertFalse(tracker.stretching)

    def test_the_estimate_carries_the_run_on_to_the_first_look(self):
        tracker, _ = replay()
        estimate = tracker.estimate(LOOK[0] - 1e-3)
        self.assertEqual(estimate.state, wt.TRUSTED)
        self.assertLess(math.dist(estimate.position, LOOK[1]), GATE_U)  # 1.12 u; 2.80 before (the last candidate)
        self.assertEqual(tracker.observe(wt.Observation(LOOK[0], LOOK[1], False)), "candidate")

    def test_the_carried_velocity_is_the_runs_chord_clamped(self):
        tracker, _ = replay()
        vx, vy = tracker.velocity()
        self.assertGreater(math.hypot(vx, vy), 5.0)  # ~6.9 u/s
        self.assertLessEqual(math.hypot(vx, vy), wt.MAX_SPEED_U_S + 1e-9)
        self.assertLess(abs(math.degrees(math.atan2(vx, -vy)) - 61.7), 1.0)  # the run's chord (878.62, 957.38) at 4.843
        # to (886.33, 953.23) at 6.113: 61.7 deg, 6.9 u/s


class Bookkeeping(unittest.TestCase):
    def test_a_walkers_anchor_drops_the_carried_velocity(self):
        tracker, _ = replay()
        tracker.anchor(7.0, LOOK[1])
        self.assertEqual(tracker.velocity(), (0.0, 0.0))

    def test_a_second_believed_fix_supersedes_it(self):  # no push between: only the fix replaces it
        tracker, _ = replay()
        anchor = tracker._fixes[0]  # the re-anchor
        here = (anchor[1] + 1.0, anchor[2])  # 1 u east, 0.6 s later (standing): trusted, believed
        self.assertEqual(tracker.observe(wt.Observation(anchor[0] + 0.6, here, True)), "accepted")
        vx, vy = tracker.velocity()
        self.assertAlmostEqual(vx, 1.0 / 0.6, places=6)
        self.assertAlmostEqual(vy, 0.0, places=6)

    def test_a_new_push_drops_it(self):  # review round 1: never the last crossing's velocity in the next push
        tracker, _ = replay()
        self.assertNotEqual(tracker.velocity(), (0.0, 0.0))
        tracker.push(7.0, wt.RUN, 90.0)
        self.assertEqual(tracker.velocity(), (0.0, 0.0))
        tracker.push(7.2, wt.RUN, 95.0)  # the held push turning: still none
        self.assertEqual(tracker.velocity(), (0.0, 0.0))

    def test_a_candidate_in_the_run_on_holds_the_run_on_up_to_it(self):  # review round 1: counted once
        tracker, _ = replay()
        taken = LIFT + 0.1
        here = tracker.estimate(taken).position
        self.assertEqual(tracker.observe(wt.Observation(taken, here, False)), "candidate")
        vx, vy = tracker.velocity()
        later = LIFT + 0.5  # past the run-on's end (RUNON_CARRY_S run 0.29 s)
        rest = wt.RUNON_CARRY_S[wt.RUN] - 0.1
        expected = (here[0] + vx * rest, here[1] + vy * rest)
        self.assertLess(math.dist(tracker.estimate(later).position, expected), 1e-6)

    def test_no_carried_velocity_without_a_stretch(self):
        tracker = wt.Tracker()
        tracker.anchor(0.0, (100.0, 200.0))
        tracker.push(0.0, wt.RUN)
        self.assertEqual(tracker.velocity(), (0.0, 0.0))


def stretch_with(run):
    stretch = ws.Stretch(0.0, (0.0, 0.0), (10.0, 0.0), (0.0, 0.0), 6.5, 0.6)
    stretch.run = list(run)
    return stretch


class RunVelocity(unittest.TestCase):
    def test_from_the_first_reading_of_the_first_and_of_the_last_position(self):
        run = [(1.0, 11.0, 0.0), (1.1, 11.0, 0.0), (1.5, 13.0, 1.0), (1.6, 15.0, 2.0), (1.9, 15.0, 2.0)]
        vx, vy = stretch_with(run).run_velocity(100.0)
        self.assertAlmostEqual(vx, 4.0 / 0.6)
        self.assertAlmostEqual(vy, 2.0 / 0.6)

    def test_clamped_to_the_cap_keeping_the_direction(self):
        vx, vy = stretch_with([(0.0, 11.0, 0.0), (0.1, 14.0, 4.0)]).run_velocity(10.0)
        self.assertAlmostEqual(vx, 6.0)
        self.assertAlmostEqual(vy, 8.0)

    def test_one_place_read_again_is_no_velocity(self):
        self.assertEqual(stretch_with([(0.0, 11.0, 0.0), (0.5, 11.0, 0.0)]).run_velocity(10.0), (0.0, 0.0))


MUTATIONS = {  # (module, mutation, tests that must fail an assertion)
    "the re-anchor carries nothing": ("walk_track", Mutation(
        "Tracker._on_stretch", "self._stretch.run_velocity(MAX_SPEED_U_S)", "None"), [
        ("DeviceReanchor", "test_the_estimate_carries_the_run_on_to_the_first_look"),
        ("DeviceReanchor", "test_the_carried_velocity_is_the_runs_chord_clamped")]),
    "an anchor keeps it": ("walk_track", Mutation(
        "Tracker.anchor", "(_TRACKING, '', None, {}, None)", "(_TRACKING, '', None, {}, self._carried)"), [
        ("Bookkeeping", "test_a_walkers_anchor_drops_the_carried_velocity")]),
    "kept into a new push": ("walk_track", Mutation(
        "Tracker.push", "(self._held_since, self._carried) = (t, None)", "self._held_since = t"), [
        ("Bookkeeping", "test_a_new_push_drops_it")]),
    "the run-on counted from the lift again": ("walk_track", Mutation(
        "_after_lift", "max(lifted, last_t)", "lifted"), [
        ("Bookkeeping", "test_a_candidate_in_the_run_on_holds_the_run_on_up_to_it")]),
    "kept past a second fix": ("walk_track", Mutation(
        "Tracker.velocity", "len(self._fixes) < 2 or self._confirmed is not None",
        "len(self._fixes) < 2 or self._confirmed is not None or self._carried"), [
        ("Bookkeeping", "test_a_second_believed_fix_supersedes_it")]),
    "from the last reading's time": ("walk_stretch", Mutation(
        "Stretch.run_velocity", "(t1, last) = (t, (x, y))", "(t1, last) = (self.run[-1][0], (x, y))"), [
        ("RunVelocity", "test_from_the_first_reading_of_the_first_and_of_the_last_position")]),
    "not clamped": ("walk_stretch", Mutation(
        "Stretch.run_velocity", "min(1.0, cap / math.hypot(vx, vy))", "1.0"), [
        ("RunVelocity", "test_clamped_to_the_cap_keeping_the_direction")]),
}


class Mutations(unittest.TestCase):
    def test_each_planted_fault_is_caught(self):
        global wt, ws
        original = wt, ws
        try:
            for name, (module, mutation, tests) in MUTATIONS.items():
                if module == "walk_track":
                    wt = load("walk_track", "walk_track_mutant", mutation)
                else:
                    ws = load("walk_stretch", "walk_stretch_mutant", mutation)
                for case, method in tests:
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertTrue(result.failures, f"{name}: {case}.{method} did not fail an assertion "
                                                     f"({len(result.errors)} errors)")
                wt, ws = original
        finally:
            wt, ws = original
            sys.modules.pop("walk_track_mutant", None)
            sys.modules.pop("walk_stretch_mutant", None)


if __name__ == "__main__":
    unittest.main()

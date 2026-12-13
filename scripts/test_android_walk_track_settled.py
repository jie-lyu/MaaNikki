"""The tracker's settled repeat (agent/android/walk_track.py, I3, risk 1014): a trusted reading identical to the last
believed fix, taken while nothing is held and at or after the last lift + its run-on + FIX_LAG_S + MINIMAP_UPDATE_S,
confirms the present place -- the age counts from it, the estimate stands at that fix. Never while held, in the
run-on, on a stretch, before any lift, from an untrusted reading outside a zone or a rejected one; the anchor and the
believed fixes unchanged; STALE_S unchanged. The device pattern (12-11: a push that did not move the character, then a
standing look) as literal synthetic data. Fake time only. python/python.exe -B
scripts/test_android_walk_track_settled.py. No device, no frames."""
from __future__ import annotations

import math
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import walk_track as wt  # noqa: E402
from android.walk_track import Observation, Tracker  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402

TICK_S = 1 / 13
L = (100.0, 200.0)  # the last believed fix (synthetic map coordinates)
SETTLED_AFTER_S = {wt.RUN: 0.875, wt.WALK: 0.95, wt.FLOAT: 3.55}  # run-on 2.6/8.0, 0.8/2.0, 3.0 s + 0.35 + 0.2

# 12-11 replay: the standing looks followed by a push whose estimate was COASTING, each an exact repeat of the last
# believed fix (the push before it did not move the character): (age of that fix at the look, look after the lift).
DEVICE_SETTLED = ((1.27, 1.10), (2.29, 1.06), (2.19, 1.06), (2.21, 1.06), (2.19, 1.06), (1.99, 1.07), (2.27, 1.08),
                  (5.74, 5.15))  # after a steered push: the look after SETTLE_S
DEVICE_IN_RUNON = ((1.65, 0.18), (1.65, 0.19), (1.62, 0.17), (1.65, 0.19), (3.31, 0.19), (1.71, 0.20))  # stop-look


def held_in_place(kind=wt.RUN, held_s=1.3, model=(None, None), trusted=True):
    """L believed at 0 (the anchor), a push of ``kind`` held until ``held_s`` (at most its last 1.3 s, the device's
    longest step) whose readings all repeat L, then the lift."""
    tracker = Tracker()
    tracker.anchor(0.0, L)
    began = max(0.0, held_s - 1.3)
    tracker.push(began, kind, 90.0, *model)
    t = began + TICK_S
    while t < held_s:
        tracker.observe(Observation(t, L, trusted, 0.9, None))
        t += TICK_S
    tracker.lifted(held_s)
    return tracker


def look(tracker, t, fix=L, trusted=True):
    verdict = tracker.observe(Observation(t, fix, trusted, 0.9, None))
    return verdict, tracker.estimate(t)


class DevicePattern(unittest.TestCase):
    def test_a_settled_look_after_a_push_that_did_not_move_is_trusted_at_the_fix(self):
        for age, since in DEVICE_SETTLED:
            with self.subTest(age=age):
                tracker = held_in_place(held_s=age - since)
                self.assertGreater(tracker.estimate(age).radius_u, wt.TRUST_RADIUS_U)  # before the look: coasting
                self.assertEqual(tracker.estimate(age).state, wt.COASTING)
                verdict, est = look(tracker, age)
                self.assertEqual((verdict, est.state, est.position, est.age_s), ("repeated", wt.TRUSTED, L, 0.0))
                self.assertEqual(tracker.counts["accepted"], 0)  # no believed fix added

    def test_a_look_in_the_run_on_stays_coasting(self):
        for age, since in DEVICE_IN_RUNON:
            with self.subTest(age=age):
                tracker = held_in_place(held_s=age - since)
                verdict, est = look(tracker, age)
                self.assertEqual((verdict, est.state), ("repeated", wt.COASTING))
                self.assertAlmostEqual(est.age_s, age, places=9)


class Threshold(unittest.TestCase):
    def test_the_threshold_per_kind_and_its_boundary(self):
        for kind, after in SETTLED_AFTER_S.items():
            with self.subTest(kind=kind):
                tracker = held_in_place(kind, held_s=0.5)
                verdict, est = look(tracker, 0.5 + after - 0.01)
                self.assertEqual((verdict, round(est.age_s, 6)), ("repeated", round(0.5 + after - 0.01, 6)))
                verdict, est = look(tracker, 0.5 + after)  # exactly at it (review 1: floating point)
                self.assertEqual((verdict, est.age_s), ("repeated", 0.0))
        tracker = held_in_place(held_s=2.0)  # review 1's case: 2.0 + 0.325 + 0.35 + 0.2 > 2.875 in floating point
        self.assertEqual(look(tracker, 2.875)[1].age_s, 0.0)
        tracker = Tracker()  # review 2: a large clock origin (the sum of the durations first)
        tracker.anchor(999999999.0, L)
        tracker.push(999999999.0, wt.RUN, 90.0)
        tracker.lifted(1000000000.0)
        self.assertEqual(look(tracker, 1000000000.875)[1].age_s, 0.0)

    def test_a_confirmation_at_time_zero_counts(self):  # review 1: a zero time is a time
        tracker = Tracker()
        tracker.anchor(-2.0, L)
        tracker.push(-2.0, wt.RUN, 90.0)
        tracker.lifted(-1.0)
        verdict, est = look(tracker, 0.0)
        self.assertEqual((verdict, est.state, est.age_s), ("repeated", wt.TRUSTED, 0.0))

    def test_never_while_a_push_is_held_however_long(self):
        tracker = held_in_place(held_s=0.5)
        tracker.push(5.0, wt.RUN, 0.0)
        for t in (5.5, 6.0, 7.0):
            verdict, est = look(tracker, t)
            self.assertEqual(verdict, "repeated")
            self.assertAlmostEqual(est.age_s, t, places=9)
        verdict, est = look(tracker, 8.0)  # FROZEN_S of one held push: lost as before
        self.assertEqual((est.state, est.why), (wt.LOST, "frozen"))

    def test_never_before_any_lift(self):
        tracker = Tracker()
        tracker.anchor(0.0, L)
        verdict, est = look(tracker, 5.0)
        self.assertEqual((verdict, est.age_s), ("repeated", 5.0))

    def test_the_renewal_lasts_trust_age_and_a_new_push_lift_ends_the_confirmed_place(self):
        tracker = held_in_place(held_s=1.0)
        look(tracker, 2.0)
        self.assertEqual(tracker.estimate(2.0 + wt.TRUST_AGE_S).state, wt.TRUSTED)
        self.assertEqual(tracker.estimate(2.0 + wt.TRUST_AGE_S + 0.01).state, wt.COASTING)
        tracker.push(3.0, wt.RUN, 0.0, 90.0, 10.0)
        tracker.lifted(4.0)
        est = tracker.estimate(4.2)
        self.assertNotEqual(est.position, L)  # the model's end point again (no fix since the push)
        self.assertAlmostEqual(est.age_s, 2.2, places=9)  # the age still from the confirmation


class Reliability(unittest.TestCase):
    def test_an_untrusted_repeat_outside_a_zone_renews_nothing(self):
        tracker = held_in_place(held_s=1.0)
        verdict, est = look(tracker, 3.0, trusted=False)
        self.assertEqual((verdict, est.state, est.age_s), ("repeated", wt.COASTING, 3.0))

    def test_an_untrusted_repeat_in_a_declared_zone_is_judged_as_trusted(self):
        tracker = held_in_place(held_s=1.0)
        tracker.candidate_zone(((L[0] - 5.0, L[1]), (L[0] + 5.0, L[1])))
        verdict, est = look(tracker, 3.0, trusted=False)
        self.assertEqual((verdict, est.state, est.age_s), ("repeated", wt.TRUSTED, 0.0))

    def test_a_reread_rejected_or_refused_reading_renews_nothing(self):
        far = (L[0] + 40.0, L[1])
        tracker = held_in_place(held_s=1.0)
        self.assertEqual(look(tracker, 3.0, far)[0], "rejected")
        verdict, est = look(tracker, 3.5, far)
        self.assertEqual((verdict, est.age_s), ("rejected_again", 3.5))
        near = (L[0] + 0.5, L[1])  # a candidate outside a zone: never the believed fix, so never a repeat of it
        tracker = held_in_place(held_s=1.0)
        for t in (3.0, 3.5):
            verdict, est = look(tracker, t, near, trusted=False)
            self.assertEqual((verdict, est.state, est.age_s), ("refused", wt.COASTING, t))

    def test_never_on_a_stretch(self):
        tracker = held_in_place(held_s=1.0)
        tracker.stretch(2.0, L, (L[0], L[1] - 12.0))
        verdict, est = look(tracker, 3.0)
        self.assertNotEqual(verdict, "repeated")
        self.assertAlmostEqual(est.age_s, 3.0, places=9)


class Bookkeeping(unittest.TestCase):
    def test_review1_a_candidate_taken_before_a_confirmation_never_returns_in_the_next_push(self):
        tracker = Tracker()  # one line along x: a fix, a candidate ahead of it in the run-on, the fix confirmed
        tracker.anchor(0.0, (-3.2, 0.0))
        tracker.push(0.0, wt.RUN, 90.0)
        for t, x in ((0.2, -3.0), (0.4, -2.8), (0.6, 1.2)):
            self.assertEqual(look(tracker, t, (x, 0.0))[0], "accepted")
        tracker.lifted(0.65)
        self.assertEqual(look(tracker, 0.86, (4.5, 0.0), trusted=False)[0], "candidate")
        self.assertEqual(look(tracker, 1.65, (1.2, 0.0))[1].state, wt.TRUSTED)
        tracker.push(1.8, wt.RUN, 90.0)  # e.g. a granted crossing: its first tick must not see the candidate
        self.assertLess(math.dist(tracker.estimate(1.88).position, (1.2, 0.0)), 0.01)

    def test_review2_the_velocity_before_a_confirmation_never_returns_in_the_next_push(self):
        tracker = Tracker()  # one line along x: a run, the lift, two fixes in the run-on, the last one confirmed
        tracker.anchor(1.5, (-3.0, 0.0))
        tracker.push(1.5, wt.RUN, 90.0)
        tracker.lifted(2.0)
        for t, x in ((2.30, -2.6), (2.50, 1.3)):
            self.assertEqual(look(tracker, t, (x, 0.0))[0], "accepted")
        self.assertEqual(look(tracker, 2.875, (1.3, 0.0))[1].state, wt.TRUSTED)
        self.assertEqual(tracker.velocity(), (0.0, 0.0))
        tracker.push(2.95, wt.RUN, 90.0)  # e.g. a granted crossing: its first tick
        self.assertLess(math.dist(tracker.estimate(3.33).position, (1.3, 0.0)), 0.01)

    def test_the_confirmed_place_is_the_fix_not_the_models_end_point(self):
        tracker = held_in_place(held_s=1.0, model=(90.0, 6.0))
        before = tracker.estimate(1.5).position
        self.assertGreater(math.dist(before, L), 3.0)  # the model's end point while the run-on lasts
        verdict, est = look(tracker, 2.0)
        self.assertEqual((verdict, est.position, est.velocity), ("repeated", L, (0.0, 0.0)))

    def test_the_anchor_and_the_believed_fixes_never_move_and_stale_still_comes(self):
        rng = random.Random(14)
        for _ in range(40):
            kind = rng.choice((wt.RUN, wt.WALK, wt.FLOAT))
            tracker = held_in_place(kind, held_s=rng.uniform(0.1, 2.0))
            anchor, fixes, t = tracker.anchor_fix, list(tracker._fixes), rng.uniform(6.0, 7.0)
            while t < wt.STALE_S + 1.0:
                verdict, est = look(tracker, t)
                self.assertEqual((tracker.anchor_fix, list(tracker._fixes)), (anchor, fixes))
                if t < wt.STALE_S:
                    self.assertEqual((verdict, est.state, est.position, est.age_s), ("repeated", wt.TRUSTED, L, 0.0))
                else:  # I4: STALE_S after the last new trusted fix, settled repeats or not
                    self.assertEqual((est.state, est.why), (wt.LOST, "frozen"))
                t += rng.choice((TICK_S, 0.2, 1.0))
            tracker = held_in_place(kind, held_s=1.0)
            look(tracker, 5.0)
            est = tracker.estimate(wt.STALE_S)  # no readings at all after a confirmation: stale as before
            self.assertEqual((est.state, est.why), (wt.LOST, "frozen"))


MUTATIONS = {  # planted faults: each must fail a named test (risk 1014)
    "renewed while held": (Mutation("Tracker._repeat", "self._push is None", "True"), [
        ("Threshold", "test_never_while_a_push_is_held_however_long")]),
    "renewed in the run-on": (Mutation(
        "Tracker._repeat", "t - lift[0] >= _RUNON[lift[1]] + FIX_LAG_S + MINIMAP_UPDATE_S - _EPS", "True"), [
        ("DevicePattern", "test_a_look_in_the_run_on_stays_coasting"),
        ("Threshold", "test_the_threshold_per_kind_and_its_boundary")]),
    "renewed from an untrusted reading": (Mutation("Tracker._repeat", "trusted", None), [
        ("Reliability", "test_an_untrusted_repeat_outside_a_zone_renews_nothing")]),
    "a zone's reading not judged as trusted": (Mutation(
        "Tracker.observe", "obs.trusted or self._zones.covers(here)", "obs.trusted"), [
        ("Reliability", "test_an_untrusted_repeat_in_a_declared_zone_is_judged_as_trusted")]),
    "the age not renewed": (Mutation(
        "Tracker.estimate", "last_t if self._confirmed is None else max(last_t, self._confirmed)", "last_t"), [
        ("DevicePattern", "test_a_settled_look_after_a_push_that_did_not_move_is_trusted_at_the_fix")]),
    "the place not confirmed": (Mutation(
        "Tracker._predicted", "self._confirmed is not None and self._push is None and self._confirmed >= self._lift[0]",
        "False"), [("Bookkeeping", "test_the_confirmed_place_is_the_fix_not_the_models_end_point")]),
    "a candidate kept after a confirmation": (Mutation(
        "Tracker._repeat", "self._confirmed, self._refined = t, None", "self._confirmed = t"), [
        ("Bookkeeping", "test_review1_a_candidate_taken_before_a_confirmation_never_returns_in_the_next_push")]),
    "the threshold without its epsilon": (Mutation(
        "Tracker._repeat", "t - lift[0] >= _RUNON[lift[1]] + FIX_LAG_S + MINIMAP_UPDATE_S - _EPS",
        "t >= lift[0] + _RUNON[lift[1]] + FIX_LAG_S + MINIMAP_UPDATE_S"), [
        ("Threshold", "test_the_threshold_per_kind_and_its_boundary")]),
    "the velocity before a confirmation kept": (Mutation(
        "Tracker.velocity", "len(self._fixes) < 2 or self._confirmed is not None", "len(self._fixes) < 2"), [
        ("Bookkeeping", "test_review2_the_velocity_before_a_confirmation_never_returns_in_the_next_push")]),
    "a zero confirmation time ignored": (Mutation(
        "Tracker.estimate", "last_t if self._confirmed is None else max(last_t, self._confirmed)",
        "max(last_t, self._confirmed or last_t)"), [("Threshold", "test_a_confirmation_at_time_zero_counts")]),
    "the stale deadline renewed": (Mutation("Tracker._stale_why", "t - self._fixes[-1][0]",
                                            "t - max(self._fixes[-1][0], self._confirmed or 0.0)"), [
        ("Bookkeeping", "test_the_anchor_and_the_believed_fixes_never_move_and_stale_still_comes")]),
}


class Mutations(unittest.TestCase):
    def test_each_planted_fault_is_caught(self):
        global wt, Tracker
        original = wt, Tracker
        try:
            for name, (mutation, tests) in MUTATIONS.items():
                wt = load("walk_track", "walk_track_mutant", mutation)
                Tracker = wt.Tracker
                for case, method in tests:
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertTrue(result.failures, f"{name}: {case}.{method} did not fail an assertion "
                                                     f"({len(result.errors)} errors)")
        finally:
            wt, Tracker = original
            sys.modules.pop("walk_track_mutant", None)


if __name__ == "__main__":
    unittest.main()

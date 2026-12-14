"""The position tracker (agent/android/walk_track.py, risk 1000): gating, the lost rules, the corridor, candidates,
the heading from motion, purity. Synthetic tracks on fake time only.
python/python.exe -B scripts/test_android_walk_track.py. No device, no frames."""
from __future__ import annotations

import ast
import copy
import math
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import walk_track as wt  # noqa: E402
from android.walk_stretch import REANCHOR_RUN_S  # noqa: E402
from android.walk_track import Observation, Tracker  # noqa: E402

TICK_S = 1 / 13  # the steered push's fast-frame rate
RUN_U_S = 6.5  # inside the measured 6.5-7.2 u/s on the full ring


def noise(i: int) -> tuple:
    """Deterministic fix noise within +-0.3 u (no random module)."""
    return (0.3 * math.sin(i * 1.7), 0.3 * math.cos(i * 2.3))


def bearing_step(bearing: float, distance: float) -> tuple:
    b = math.radians(bearing)
    return (distance * math.sin(b), -distance * math.cos(b))


def run(tracker, start, bearing, seconds, t0=0.0, speed=RUN_U_S, kind=wt.RUN, angle=None, lift=True, first_i=0):
    """Push at t0, a fix every tick along ``bearing``; returns (verdicts, end position, end time)."""
    tracker.push(t0, kind, angle)
    verdicts, x, y, t, i = [], start[0], start[1], t0, first_i
    while t + TICK_S <= t0 + seconds + 1e-9:
        t += TICK_S
        dx, dy = bearing_step(bearing, speed * TICK_S)
        x, y, i = x + dx, y + dy, i + 1
        nx, ny = noise(i)
        verdicts.append(tracker.observe(Observation(t, (x + nx, y + ny), True, 0.9, None)))
    if lift:
        tracker.lifted(t)
    return verdicts, (x, y), t


class GatingTests(unittest.TestCase):
    def anchored(self, at=(100.0, 100.0), t=0.0):
        tracker = Tracker()
        self.assertEqual(tracker.observe(Observation(t, at, True, 0.9, 90.0)), "accepted")
        return tracker

    def test_a_steady_run_is_believed_and_trusted_throughout(self):
        tracker = self.anchored()
        verdicts, end, t = run(tracker, (100.0, 100.0), 90.0, 2.0, lift=False)
        self.assertEqual(set(verdicts), {"accepted"})
        est = tracker.estimate(t)
        self.assertEqual(est.state, wt.TRUSTED)
        self.assertLess(math.dist(est.position, end), 1.0)
        self.assertAlmostEqual(math.hypot(*est.velocity), RUN_U_S, delta=1.0)

    def test_a_turn_is_followed(self):
        tracker = self.anchored()
        v1, mid, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        v2, end, t = run(tracker, mid, 180.0, 1.0, t0=t, lift=False, first_i=20)
        self.assertEqual(set(v1 + v2), {"accepted"})
        self.assertLess(math.dist(tracker.estimate(t).position, end), 1.0)

    def test_a_single_outlier_is_rejected_counted_and_the_track_goes_on(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        t += TICK_S
        jump = (here[0] - 6.9, here[1])  # the ridge's 6.9 u jump (risk 552), one tick after a trusted fix
        self.assertEqual(tracker.observe(Observation(t, jump, True, 0.9, None)), "rejected")
        self.assertEqual(tracker.counts["rejected"], 1)
        self.assertEqual(tracker.estimate(t).state, wt.TRUSTED)
        verdicts, end, t = run(tracker, here, 90.0, 0.5, t0=t, lift=False, first_i=40)
        self.assertEqual(set(verdicts), {"accepted"})
        self.assertGreater(math.dist(tracker.estimate(t).position, jump), 5.0)

    def test_a_burst_of_scattered_outliers_is_lost_by_rejections(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        for k in range(wt.LOST_REJECTIONS):
            t += TICK_S
            far = (here[0] + 12.0 * math.cos(k * 2.0), here[1] + 12.0 * math.sin(k * 2.0))  # spread > 1.5 u
            tracker.observe(Observation(t, far, True, 0.9, None))
        est = tracker.estimate(t)
        self.assertEqual((est.state, est.why), (wt.LOST, "rejections"))

    def test_a_respawn_like_jump_is_lost_elsewhere_and_never_re_anchored_silently(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0)
        far = (here[0] + 40.0, here[1] - 25.0)
        for k in range(wt.ELSEWHERE_FIXES):
            t += 0.5
            tracker.observe(Observation(t, (far[0] + 0.1 * k, far[1]), True, 0.9, None))
        est = tracker.estimate(t)
        self.assertEqual((est.state, est.why), (wt.LOST, "elsewhere"))
        self.assertGreater(math.dist(est.position, far), 30.0)  # the estimate did not follow
        for k in range(5):  # sticky: even fixes back near the old estimate are not taken
            t += 0.5
            self.assertEqual(tracker.observe(Observation(t, here, True, 0.9, None)), "lost")
        tracker.anchor(t, far)  # the walker's decision
        self.assertEqual(tracker.estimate(t).state, wt.TRUSTED)
        self.assertEqual(tracker.observe(Observation(t + 0.1, far, True, 0.9, None)), "repeated")
        self.assertEqual(tracker.observe(Observation(t + 0.2, (far[0] + 0.3, far[1]), True, 0.9, None)), "accepted")

    def test_one_rejection_between_believed_fixes_resets_the_run(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        for k in range(3 * wt.LOST_REJECTIONS):
            t += TICK_S
            if k % 2:
                here = (here[0] + RUN_U_S * TICK_S, here[1])
                self.assertEqual(tracker.observe(Observation(t, here, True, 0.9, None)), "accepted")
            else:
                tracker.observe(Observation(t, (here[0], here[1] + 9.0 + k), True, 0.9, None))
        self.assertEqual(tracker.estimate(t).state, wt.TRUSTED)

    def test_a_stall_under_a_held_push_repeats_and_is_reported_frozen(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, 0.0)
        t = 0.0
        while t + TICK_S < wt.FROZEN_S:
            t += TICK_S
            self.assertEqual(tracker.observe(Observation(t, (100.0, 100.0), True, 0.9, None)), "repeated")
        self.assertEqual(tracker.estimate(t).state, wt.COASTING)  # no new information: the age grows
        tracker.observe(Observation(wt.FROZEN_S, (100.0, 100.0), True, 0.9, None))
        est = tracker.estimate(wt.FROZEN_S)
        self.assertEqual((est.state, est.why), (wt.LOST, "frozen"))

    def test_a_float_is_bounded_by_the_float_speed_and_its_landing_window(self):
        """A 1.0 s hold: the float's bound with its landing gives 0.1 + 5.5 + 16.5 + 1.2 = 23.3 u at 4.0 s; the run
        speed would give 32.3 u, no landing window 7.8 u (review round 1: the old test passed either way)."""
        tracker = self.anchored()
        tracker.push(0.0, wt.FLOAT, None)
        tracker.lifted(1.0)
        self.assertEqual(tracker.observe(Observation(4.0, (115.0, 100.0), True, 0.9, None)), "accepted")
        tracker = self.anchored()
        tracker.push(0.0, wt.FLOAT, None)
        tracker.lifted(1.0)
        self.assertEqual(tracker.observe(Observation(4.0, (128.0, 100.0), True, 0.9, None)), "rejected")

    def test_standing_the_reach_grows_slowly_after_the_run_on(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0)
        t += 3.0  # long after the run-on
        self.assertEqual(tracker.observe(Observation(t, (here[0] + 1.5, here[1]), True, 0.9, None)), "accepted")
        self.assertEqual(tracker.observe(Observation(t + 0.1, (here[0] + 7.0, here[1]), True, 0.9, None)),
                         "rejected")

    def test_the_run_on_after_a_lift_is_believed(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0)
        # beyond the lag's allowance alone (FIX_LAG_S at the run's bound + the noise: 4.0 u): the run-on's 2.6 u
        self.assertEqual(tracker.observe(Observation(t + 0.6, (here[0] + 5.0, here[1]), True, 0.9, None)),
                         "accepted")

    def test_a_lagging_minimap_that_catches_up_is_believed(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        for i in range(1, 4):  # the first ticks repeat the start (12-11: 3-4 ticks)
            self.assertEqual(tracker.observe(Observation(i * TICK_S, (100.0, 100.0), True, 0.9, None)), "repeated")
        caught = (100.0 + RUN_U_S * 4 * TICK_S, 100.0)
        self.assertEqual(tracker.observe(Observation(4 * TICK_S, caught, True, 0.9, None)), "accepted")

    def test_no_fix_for_stale_s_is_lost(self):
        tracker = self.anchored()
        self.assertEqual(tracker.observe(Observation(wt.STALE_S - 0.1, None)), "unread")
        self.assertNotEqual(tracker.estimate(wt.STALE_S - 0.1).state, wt.LOST)
        est = tracker.estimate(wt.STALE_S + 0.1)
        self.assertEqual((est.state, est.why), (wt.LOST, "stale"))

    def test_coasting_without_fixes_while_running(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.estimate(0.2).state, wt.TRUSTED)
        self.assertEqual(tracker.estimate(1.0).state, wt.COASTING)


class CorridorAndCandidateTests(unittest.TestCase):
    def stepped(self, bearing=90.0, expected=5.0):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        tracker.push(0.5, wt.RUN, None, bearing, expected)
        tracker.lifted(1.6)
        return tracker

    def test_the_model_s_end_point_is_the_estimate_until_a_fix(self):
        est = self.stepped().estimate(2.0)
        self.assertLess(math.dist(est.position, (105.0, 100.0)), 1e-6)

    def test_a_fix_on_the_line_short_blocked_or_a_little_over_is_believed(self):
        for x in (100.0, 102.0, 105.0, 108.4):
            self.assertEqual(self.stepped().observe(Observation(2.2, (x, 100.5), True, 0.9, None)), "accepted", x)

    def test_a_fix_behind_or_beside_the_line_is_rejected(self):
        for here in ((97.0, 100.0), (103.0, 95.5), (103.0, 104.5), (109.5, 100.0)):
            self.assertEqual(self.stepped().observe(Observation(2.2, here, True, 0.9, None)), "rejected", here)

    def test_a_candidate_is_taken_only_near_a_trusted_prediction(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.observe(Observation(0.1, (101.0, 100.0), False, 0.4, None)), "candidate")
        self.assertEqual(tracker.observe(Observation(0.2, (104.0, 100.0), False, 0.4, None)), "refused")
        self.assertEqual((tracker.counts["candidates"], tracker.counts["candidates_refused"]), (1, 1))

    def test_a_candidate_near_a_coasting_prediction_is_refused(self):
        """Review round 1: the old test's candidate failed by distance anyway. Here the candidate lies 0.5 u from
        the prediction and inside the reach; only the estimate's COASTING state refuses it."""
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        tracker.push(0.3, wt.RUN, None)
        est = tracker.estimate(1.0)
        self.assertEqual(est.state, wt.COASTING)
        self.assertLess(math.dist(est.position, (100.5, 100.0)), wt.CANDIDATE_GATE_U)
        self.assertEqual(tracker.observe(Observation(1.0, (100.5, 100.0), False, 0.4, None)), "refused")

    def test_an_untrusted_first_reading_does_not_anchor(self):
        tracker = Tracker()
        self.assertEqual(tracker.observe(Observation(0.0, (1.0, 2.0), False, 0.4, None)), "refused")
        self.assertEqual(tracker.estimate(0.0).state, wt.NONE)


class HeadingTests(unittest.TestCase):
    def test_the_motion_gives_the_yaw_when_the_minimap_has_none(self):
        yaw = 40.0
        angle = (90.0 - yaw + 270.0) % 360.0  # move.screen_angle for a world bearing of 90 at this yaw
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        _, _, t = run(tracker, (100.0, 100.0), 90.0, 1.2, angle=angle, lift=False)
        heading = tracker.heading(t)
        self.assertIsNone(heading.minimap)
        self.assertEqual(heading.source, "motion")
        self.assertLess(wt._turn(heading.yaw, yaw), 8.0)  # +-0.3 u noise on a ~5 u chord

    def test_a_fresh_minimap_yaw_is_preferred_and_compared(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        _, _, t = run(tracker, (100.0, 100.0), 90.0, 1.2, angle=320.0, lift=False)
        tracker.observe(Observation(t + 0.01, None, True, None, 41.0))
        heading = tracker.heading(t + 0.01)
        self.assertEqual((heading.source, heading.yaw, heading.agree), ("minimap", 41.0, True))

    def test_no_motion_heading_after_an_angle_change(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        _, _, t = run(tracker, (100.0, 100.0), 90.0, 1.2, angle=320.0, lift=False)
        tracker.push(t, wt.RUN, 10.0)
        self.assertIsNone(tracker.heading(t).motion)

    def test_no_motion_heading_on_a_curve(self):
        """One held angle, an arc (the camera turning): the chord is long enough but its middle lies ~1.6 u off
        it, so no bearing; the same fixes on a straight line give one (review round 1: no curve was tested)."""
        for curve, expect_none in ((True, True), (False, False)):
            tracker = Tracker()
            tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
            tracker.push(0.0, wt.RUN, 320.0)
            t = 0.0
            for i in range(1, 15):
                t = i * TICK_S
                a = math.radians(i * 6.0) if curve else 0.0
                along = RUN_U_S * t
                tracker.observe(Observation(t, (100.0 + along * math.cos(a), 100.0 + along * math.sin(a)), True))
            self.assertIs(tracker.heading(t).motion is None, expect_none, curve)


class ReviewRound1Tests(unittest.TestCase):
    """The first review's counter-examples (12-12, on 914c0d45), each as it was given; coordinates (x, 0)."""

    def anchored(self, t=0.0):
        tracker = Tracker()
        tracker.anchor(t, (0.0, 0.0))
        return tracker

    def test_1_candidates_standing_cannot_walk_away(self):
        tracker = self.anchored()
        for i in range(1, 101):
            tracker.observe(Observation(0.1 * i, (1.4 * i, 0.0), False, 0.4, None))
        est = tracker.estimate(10.0)
        self.assertLessEqual(tracker.counts["candidates"], wt.CANDIDATE_RUN)
        self.assertLessEqual(math.dist(est.position, (0.0, 0.0)), tracker.reach(-wt.FIX_LAG_S, 10.0) + wt.FIX_NOISE_U)

    def test_1c_a_candidate_must_pass_the_motion_bound_too(self):
        tracker = self.anchored()  # standing: 0.1 s allows 0.135 u + the pair allowance 1.2 u; the gate is 1.5 u
        self.assertEqual(tracker.observe(Observation(0.1, (1.4, 0.0), False, 0.4, None)), "refused")
        self.assertEqual(tracker.observe(Observation(0.2, (1.0, 0.0), False, 0.4, None)), "candidate")

    def test_1d_at_most_candidate_run_in_a_row_then_a_new_trusted_fix_resets_it(self):
        tracker = self.anchored()  # standing: the estimate stays TRUSTED (small reach) for seconds
        verdicts = [tracker.observe(Observation(TICK_S * i, (0.2 * (-1) ** i, 0.0), False, 0.4, None))
                    for i in range(1, 27)]
        self.assertEqual(verdicts.count("candidate"), wt.CANDIDATE_RUN)
        self.assertEqual(tracker.estimate(26 * TICK_S).state, wt.TRUSTED)
        self.assertEqual(tracker.observe(Observation(2.1, (0.3, 0.1), True, 0.9, None)), "accepted")
        self.assertEqual(tracker.observe(Observation(2.2, (0.4, 0.1), False, 0.4, None)), "candidate")

    def test_1e_a_candidate_beyond_the_gate_is_refused_though_the_motion_allows_it(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (0.0, 0.0), 90.0, 0.6, lift=False)
        side = (here[0] + RUN_U_S * TICK_S, here[1] + 2.5)  # 2.5 u off the prediction, well inside the reach
        self.assertEqual(tracker.observe(Observation(t + TICK_S, side, False, 0.4, None)), "refused")
        self.assertEqual(tracker.observe(Observation(t + 2 * TICK_S, (side[0] + 0.5, here[1]), False, 0.4, None)),
                         "candidate")

    def test_1b_candidates_alone_do_not_keep_the_estimate_trusted(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        verdicts = [tracker.observe(Observation(TICK_S * i, (RUN_U_S * TICK_S * i, 0.0), False, 0.4, None))
                    for i in range(1, 40)]
        self.assertLessEqual(verdicts.count("candidate"), wt.CANDIDATE_RUN)
        self.assertEqual(tracker.estimate(39 * TICK_S).state, wt.COASTING)

    def test_2_the_prediction_s_velocity_is_bounded(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.observe(Observation(0.01, (1.0, 0.0), True, 0.9, None)), "accepted")
        est = tracker.estimate(0.5)
        self.assertLessEqual(math.hypot(*est.velocity), wt.MAX_SPEED_U_S + 1e-9)
        self.assertLessEqual(math.dist(est.position, (1.0, 0.0)), tracker.reach(0.01, 0.5) + 1e-9)
        self.assertEqual(tracker.observe(Observation(0.5, (50.0, 0.0), False, 0.4, None)), "refused")

    def test_3_the_model_s_end_point_is_bounded_by_the_hold(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None, 90.0, 40.0)
        tracker.lifted(0.1)
        est = tracker.estimate(0.1)
        self.assertLessEqual(math.dist(est.position, (0.0, 0.0)), tracker.reach(0.0, 0.1) + 1e-9)
        self.assertEqual(tracker.observe(Observation(0.1, (40.0, 0.0), False, 0.4, None)), "refused")
        self.assertLess(tracker.estimate(5.0).position[0], 4.0)  # the run-on ends: 0.8 + 2.6 u

    def test_4_lag_and_noise_are_not_re_granted_along_a_chain(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        verdicts = [tracker.observe(Observation(t, (x, 0.0), True, 0.9, None))
                    for t, x in ((0.4, 0.0), (0.5, 4.0), (0.6, 8.0), (0.7, 12.0))]
        self.assertEqual(verdicts[2:], ["rejected", "rejected"])  # 0.7 s of running is 5.6 u (+ lag + noise)

    def test_4b_standing_noise_does_not_creep(self):
        """20 s standing; each try 1.1 u past the last believed reading (inside the pair allowance), a consistent
        reading after every refusal (so the run never ends lost): the anchor's bound holds the whole time (review
        round 2: the old version went lost at 0.4 s and never exercised the drift)."""
        tracker = self.anchored()
        x, t, top = 0.0, 0.0, 0.0
        while t < 20.0:
            t += 0.25
            if tracker.observe(Observation(t, (x + 1.1, 0.0), True, 0.9, None)) == "accepted":
                x += 1.1
            else:
                t += 0.25
                x -= 0.01
                self.assertEqual(tracker.observe(Observation(t, (x, 0.0), True, 0.9, None)), "accepted")
            top = max(top, x)
            self.assertNotEqual(tracker.estimate(t).state, wt.LOST)
        self.assertLessEqual(top, wt.STAND_U_S * (t + wt.FIX_LAG_S) + wt.FIX_NOISE_U + 1e-9)

    def test_4c_the_anchor_bounds_what_the_kept_pairs_cannot(self):
        """Readings at 30 Hz: every 66 readings (2.2 s, more than the HISTORY kept) one step of 1.1 u, inside the
        pair allowance of every kept fix; 0.5 u/s of creep against the stand's 0.3 u/s. Only the anchor's bound,
        granted once, stops it."""
        tracker = self.anchored()
        a, t, top, refused = 0.0, 0.0, 0.0, 0
        for _ in range(9):
            for j in range(66):
                t += 1 / 30
                tracker.observe(Observation(t, (a + 0.01 * (j % 2), 0.0), True, 0.9, None))
            t += 1 / 30
            if tracker.observe(Observation(t, (a + 1.1, 0.0), True, 0.9, None)) == "accepted":
                a += 1.1
                top = max(top, a)
            else:
                refused += 1
        self.assertGreater(refused, 0)
        self.assertLessEqual(top, wt.STAND_U_S * (t + wt.FIX_LAG_S) + wt.FIX_NOISE_U + 1e-9)

    def test_5_a_right_fix_between_repeats_of_the_old_one_ends_lost(self):
        for jitter, why, by in ((0.05, "elsewhere", 2 * wt.ELSEWHERE_FIXES), (0.0, "frozen", wt.STALE_S + 1)):
            tracker = self.anchored()  # the far place with the locator's 0.05 u flicker, or unchanged (risk 1003: a
            t = 0.0  # rejected reading read again is no new information; then STALE_S, "frozen" by the repeats)
            for k in range(1, 41):
                t = float(k)
                far = (30.0 + jitter * (k // 2 % 3), 0.0)
                tracker.observe(Observation(t, far if k % 2 else (0.0, 0.0), True, 0.9, None))
                if tracker.estimate(t).state == wt.LOST:
                    break
            self.assertEqual(tracker.estimate(t).why, why)
            self.assertLessEqual(t, by)

    def test_5c_a_repeat_still_constrains_the_next_fix_at_its_own_time(self):
        """The minimap showed the start until 1.0 s (the character was there at some time in [0.65, 1.0]): 6 u at
        1.05 s is 3.2 u + the allowance beyond that; against the start's own time it would fit (8.5 u + 1.2)."""
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        for i in range(1, 11):
            self.assertEqual(tracker.observe(Observation(0.1 * i, (0.0, 0.0), True, 0.9, None)), "repeated")
        self.assertEqual(tracker.observe(Observation(1.05, (6.0, 0.0), True, 0.9, None)), "rejected")
        self.assertEqual(tracker.observe(Observation(1.1, (3.0, 0.0), True, 0.9, None)), "accepted")

    def test_5d_repeats_under_a_push_stop_the_prediction(self):
        """A run, then the same reading for 0.6 s under the held push (a stall, or the minimap's slow refresh): the
        velocity is taken up to the reading as last seen, so the prediction stays at the stall (12-11 replay: a
        steered stop at point 33 was predicted 2.8 u past the stop before this)."""
        tracker = self.anchored()
        _, here, t = run(tracker, (0.0, 0.0), 90.0, 1.0, lift=False)
        stall = tracker._fixes[-1][1:]
        for i in range(1, 9):
            self.assertEqual(tracker.observe(Observation(t + i * TICK_S, stall, True, 0.9, None)), "repeated")
        est = tracker.estimate(t + 8 * TICK_S)
        self.assertLess(math.hypot(*est.velocity), 0.5)
        self.assertLess(math.dist(est.position, stall), 0.5)

    def test_5b_a_frozen_locator_while_standing_is_reported(self):
        tracker = self.anchored()
        for k in range(1, 40):
            tracker.observe(Observation(0.5 * k, (0.0, 0.0), True, 0.9, None))
        est = tracker.estimate(19.5)
        self.assertEqual((est.state, est.why), (wt.LOST, "frozen"))

    def test_6_a_fix_at_exactly_the_stale_age_is_not_taken(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.estimate(wt.STALE_S).state, wt.LOST)
        self.assertEqual(tracker.observe(Observation(wt.STALE_S, (100.0, 0.0), True, 0.9, None)), "lost")

    def test_7_non_finite_input_changes_nothing(self):
        tracker = self.anchored()
        before = snapshot(tracker)
        for bad in (lambda: tracker.observe(Observation(math.nan, (123456.0, 0.0), True, 0.9, None)),
                    lambda: tracker.anchor(1.0, (math.nan, 0.0)), lambda: tracker.push(math.inf, wt.RUN),
                    lambda: tracker.push(1.0, wt.RUN, None, 90.0, math.nan), lambda: tracker.lifted(math.nan)):
            with self.assertRaises(ValueError):
                bad()
        self.assertEqual(snapshot(tracker), before)
        self.assertEqual(tracker.observe(Observation(1.0, (math.nan, 0.0), True, 0.9, None)), "invalid")
        self.assertEqual(tracker.observe(Observation(1.0, (1.0, 0.0), True, 0.9, math.inf)), "invalid")
        self.assertEqual(snapshot(tracker), before)
        fresh = Tracker()
        with self.assertRaises(ValueError):
            fresh.anchor(0.0, (math.nan, 0.0))
        self.assertEqual(fresh.estimate(0.0).state, wt.NONE)

    def test_record_estimate_does_not_advance_the_clock(self):
        tracker = self.anchored()
        tracker.estimate(10.0)
        self.assertEqual(tracker.observe(Observation(5.0, (0.5, 0.0), True, 0.9, None)), "accepted")

    def test_record_a_lift_without_a_push_keeps_the_landing_window(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.FLOAT, None)
        tracker.lifted(2.0)
        before = tracker.reach(0.0, 5.0)
        tracker.lifted(2.01)
        self.assertEqual(tracker.reach(0.0, 5.0), before)

    def test_record_segments_stay_bounded_without_fixes(self):
        tracker = self.anchored()
        for i in range(2000):  # 20 s of class changes without a fix: lost at 15 s, then only the last lag is kept
            tracker.push(0.01 * i, (wt.RUN, wt.WALK)[i % 2], float(i % 360))
        self.assertEqual(tracker.estimate(20.0).state, wt.LOST)
        self.assertLess(len(tracker._segments), 40)

    def test_round2_many_class_changes_keep_the_reach_exact(self):
        """Review round 2: merging old segments at the larger bound invented reach (2.8 u became 10.5 u)."""
        tracker = self.anchored()
        for i in range(64):
            tracker.push(1 + i / 128, (wt.RUN, wt.WALK)[i % 2])
        self.assertAlmostEqual(tracker.reach(1.0, 1.5), 32 * (wt.RUN_MAX_U_S + wt.WALK_MAX_U_S) / 128, places=9)
        self.assertEqual(tracker.observe(Observation(1.5, (6.0, 0.0), True, 0.9, None)), "rejected")

    def test_round2_a_model_s_end_point_counts_only_the_push(self):
        tracker = self.anchored()
        tracker.push(1.0, wt.RUN, None, 90.0, 40.0)
        tracker.lifted(1.1)
        self.assertLessEqual(math.dist(tracker.estimate(1.1).position, (0.0, 0.0)), 0.8 + 1e-9)

    def test_round2_frozen_counts_the_held_push_only_and_any_trust(self):
        tracker = self.anchored()
        tracker.push(4.0, wt.RUN)
        self.assertEqual(tracker.observe(Observation(4.01, (0.0, 0.0), True, 0.9, None)), "repeated")
        self.assertNotEqual(tracker.estimate(4.01).state, wt.LOST)
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN)
        for k in range(1, 16):  # untrusted identical readings are repeats too
            self.assertEqual(tracker.observe(Observation(0.2 * k, (0.0, 0.0), False, 0.4, None)), "repeated")
        self.assertEqual(tracker.estimate(3.0).why, "frozen")

    def test_round2_readers_refuse_non_finite_times(self):
        tracker = self.anchored()
        for bad in (lambda: tracker.reach(0.0, math.nan), lambda: tracker.heading(math.nan),
                    lambda: tracker.motion_bearing(math.nan), lambda: tracker.estimate(math.inf)):
            with self.assertRaises(ValueError):
                bad()

    def test_round2_the_stale_deadline_in_floating_point_and_a_tiny_interval(self):
        tracker = Tracker()
        tracker.anchor(1.4, (0.0, 0.0))
        self.assertEqual(tracker.observe(Observation(16.4, (1.0, 0.0), True, 0.9, None)), "lost")
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN)
        tracker.observe(Observation(1e-310, (1.0, 0.0), True, 0.9, None))
        self.assertTrue(all(math.isfinite(v) for v in tracker.estimate(0.1).position))

    def test_round2_walk_speed_bounds_a_walk(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.WALK)  # 1.0 s of walking: 0.105 + 2.0 + 1.2 = 3.3 u; a run would allow 9.3 u
        self.assertEqual(tracker.observe(Observation(1.0, (5.0, 0.0), True, 0.9, None)), "rejected")
        self.assertEqual(tracker.observe(Observation(1.1, (3.0, 0.0), True, 0.9, None)), "accepted")

    def test_round2_repeats_between_rejections_do_not_reset_the_run(self):
        tracker = self.anchored()
        t = 0.0
        for k in range(wt.LOST_REJECTIONS):
            t += 0.1
            tracker.observe(Observation(t, (20.0 + 5.0 * k, 0.0), True, 0.9, None))  # scattered: not "elsewhere"
            t += 0.1
            tracker.observe(Observation(t, (0.0, 0.0), True, 0.9, None))  # a repeat of the anchor
        self.assertEqual(tracker.estimate(t).why, "rejections")

    def test_round2_a_candidate_outside_the_corridor_is_refused(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None, 90.0, 5.0)  # modelled east; a candidate behind the start
        self.assertEqual(tracker.observe(Observation(0.1, (-1.3, 0.0), False, 0.4, None)), "refused")
        self.assertEqual(tracker.observe(Observation(0.2, (0.6, 0.0), False, 0.4, None)), "candidate")

    def test_record_a_second_fix_at_the_same_time_is_not_taken(self):
        tracker = self.anchored()
        self.assertEqual(tracker.observe(Observation(0.5, (0.5, 0.0), True, 0.9, None)), "accepted")
        self.assertEqual(tracker.observe(Observation(0.5, (0.9, 0.0), True, 0.9, None)), "duplicate")


def snapshot(tracker):
    state = {k: v for k, v in vars(tracker).items() if k != "counts"}
    return copy.deepcopy(state)


class Oracle:
    """The reach from the inputs alone, written apart from the tracker: the speed bound at s is the held push's
    class; after a lift that ended a push, that class's bound for its run-on (a float: its landing), then standing."""

    def __init__(self):
        self.events = []  # (t, kind or None for a lift)

    def speed_at(self, s):
        held, lifted = None, None
        for t, kind in self.events:
            if t > s:
                break
            if kind is not None:
                held, lifted = kind, None
            elif held is not None:
                held, lifted = None, (t, held)
        if held is not None:
            return wt._SPEED[held]
        if lifted is not None:
            runon = {wt.RUN: wt.RUNON_RUN_U / wt.RUN_MAX_U_S, wt.WALK: wt.RUNON_WALK_U / wt.WALK_MAX_U_S,
                     wt.FLOAT: wt.FLOAT_LANDING_S}[lifted[1]]
            if s < lifted[0] + runon:
                return wt._SPEED[lifted[1]]
        return wt.STAND_U_S

    def reach(self, t0, t1):
        cuts = {t0, t1}
        for i, (t, kind) in enumerate(self.events):
            cuts.add(t)
            for runon in (wt.RUNON_RUN_U / wt.RUN_MAX_U_S, wt.RUNON_WALK_U / wt.WALK_MAX_U_S, wt.FLOAT_LANDING_S):
                cuts.add(t + runon)
        cuts = sorted(c for c in cuts if t0 <= c <= t1)
        return sum(self.speed_at((a + b) / 2) * (b - a) for a, b in zip(cuts, cuts[1:]))


class PropertyTests(unittest.TestCase):
    """I1-I5 over seeded generated sequences on fake time: a character moving within the bounds, readings near it,
    far off, untrusted, repeated, missing or non-finite, pushes of every class (some modelled) and lifts."""
    SEEDS = range(60)

    def drive(self, seed, check):
        rng = random.Random(seed)
        tracker, oracle = Tracker(), Oracle()
        t, pos, held, last_fed = 0.0, (0.0, 0.0), None, None
        tracker.anchor(0.0, pos)
        for _ in range(rng.randrange(80, 260)):
            t += rng.choice((TICK_S, TICK_S, 0.02, 0.3, 1.0, 4.0))
            if held is not None:
                speed = wt._SPEED[held] * rng.uniform(0.0, 0.95) * min(1.0, t)
                ang = rng.uniform(0, 2 * math.pi)
                pos = (pos[0] + speed * TICK_S * math.cos(ang), pos[1] + speed * TICK_S * math.sin(ang))
            r = rng.random()
            if r < 0.08:
                held = rng.choice((wt.RUN, wt.WALK, wt.FLOAT))
                model = rng.random() < 0.3
                event = ("push", t, held, rng.uniform(0, 360), rng.uniform(0, 360) if model else None,
                         rng.uniform(0, 30) if model else None)
                oracle.events.append((t, held))
            elif r < 0.14:
                event = ("lift", t)
                if held is not None:
                    oracle.events.append((t, None))
                held = None
            else:
                kind = rng.random()
                if kind < 0.5:
                    fix = (pos[0] + rng.uniform(-0.4, 0.4), pos[1] + rng.uniform(-0.4, 0.4))
                elif kind < 0.65:
                    fix = (pos[0] + rng.uniform(-40, 40), pos[1] + rng.uniform(-40, 40))
                elif kind < 0.75:
                    fix = last_fed
                elif kind < 0.82:
                    fix = None
                else:
                    fix = (pos[0] + rng.uniform(-3, 3), pos[1] + rng.uniform(-3, 3))
                trusted = rng.random() < 0.75
                last_fed = fix if fix is not None else last_fed
                event = ("observe", Observation(t, fix, trusted, 0.5, rng.choice((None, rng.uniform(0, 360)))))
            check(tracker, oracle, event, rng)

    @staticmethod
    def apply(tracker, event):
        if event[0] == "push":
            return tracker.push(*event[1:])
        if event[0] == "lift":
            return tracker.lifted(event[1])
        return tracker.observe(event[1])

    def test_i1_i2_bounded_by_the_motion_and_only_new_trusted_fixes_anchor(self):
        def check(tracker, oracle, event, rng):
            before_anchor = tracker.anchor_fix
            verdict = self.apply(tracker, event)
            t = event[1].t if event[0] == "observe" else event[1]
            anchor = tracker.anchor_fix
            self.assertEqual(anchor, before_anchor)  # I2: only anchor() moves it (none here after the start)
            if verdict in ("accepted", "candidate"):
                bound = oracle.reach(anchor[0] - wt.FIX_LAG_S, t) + wt.FIX_NOISE_U
                self.assertLessEqual(math.dist(event[1].fix, anchor[1:]), bound + 1e-9)
                for g in self.kept[-wt.HISTORY:]:  # every kept pair (the short-term bound)
                    bound = oracle.reach(g[0] - wt.FIX_LAG_S, t) + wt.FIX_NOISE_U
                    self.assertLessEqual(math.dist(event[1].fix, g[1:]), bound + 1e-9)
            if verdict == "accepted":
                self.kept.append((t, *event[1].fix))
            est = tracker.estimate(t)
            if est.state in (wt.TRUSTED, wt.COASTING):
                bound = oracle.reach(anchor[0] - wt.FIX_LAG_S, t) + wt.FIX_NOISE_U
                self.assertLessEqual(math.dist(est.position, anchor[1:]), bound + 1e-9)
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                self.kept = [(0.0, 0.0, 0.0)]
                self.drive(seed, check)

    def test_i2_i3_i4_freshness_candidates_and_loss(self):
        def check(tracker, oracle, event, rng):
            verdict = self.apply(tracker, event)
            t = event[1].t if event[0] == "observe" else event[1]
            run = self.runs
            if event[0] == "push":
                run["held"] = event[2]
            elif event[0] == "lift" and run["held"] is not None:
                run.update(held=None, lift=t + wt._RUNON[run["held"]] + wt.FIX_LAG_S + wt.MINIMAP_UPDATE_S)
            if verdict == "accepted":
                run.update(last_new=t, fresh=t, candidates=0, rejected=0)
            if verdict == "repeated" and event[1].trusted and run["held"] is None and t >= run["lift"]:
                run["fresh"] = t  # I3's settled repeat (risk 1014): nothing held, past the run-on, lag and an update
            run["candidates"] += verdict == "candidate"
            run["rejected"] += verdict == "rejected"
            self.assertLessEqual(run["candidates"], wt.CANDIDATE_RUN)
            est = tracker.estimate(t)
            if est.state != wt.LOST:
                self.assertAlmostEqual(est.age_s, t - run["fresh"], places=9)  # new trusted fixes, settled repeats
                self.assertLess(t - run["last_new"], wt.STALE_S)  # I4
                self.assertLess(run["rejected"], wt.LOST_REJECTIONS)  # repeats/candidates never reset the run
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                self.runs = {"last_new": 0.0, "fresh": 0.0, "candidates": 0, "rejected": 0, "held": None,
                             "lift": math.inf}
                self.drive(seed, check)

    def test_i4_lost_in_bounded_time_whatever_arrives_without_a_new_consistent_fix(self):
        for seed in self.SEEDS:
            rng = random.Random(1000 + seed)
            tracker = Tracker()
            tracker.anchor(0.0, (0.0, 0.0))
            run(tracker, (0.0, 0.0), rng.uniform(0, 360), rng.uniform(0.2, 2.0), lift=rng.random() < 0.5)
            last = tracker._fixes[-1]
            t, end = last[0], last[0] + wt.STALE_S
            while t < end:
                t = min(end, t + rng.choice((TICK_S, 0.5, 2.0)))
                choice = rng.random()
                fix = (last[1:] if choice < 0.4 else (last[1] + 200 + rng.uniform(0, 50), last[2])
                       if choice < 0.7 else (last[1] + rng.uniform(-1, 1), last[2]) if choice < 0.9 else None)
                tracker.observe(Observation(t, fix, choice < 0.7))  # repeats and far ones trusted
                if rng.random() < 0.1:
                    tracker.push(t, rng.choice((wt.RUN, wt.WALK, wt.FLOAT)), 0.0)
            with self.subTest(seed=seed):
                self.assertEqual(tracker.estimate(end).state, wt.LOST)

    def test_i5_non_finite_input_never_changes_state(self):
        def check(tracker, oracle, event, rng):
            before = snapshot(tracker)
            bad = rng.choice((math.nan, math.inf, -math.inf))
            t = event[1].t if event[0] == "observe" else event[1]
            for attempt in (lambda: tracker.observe(Observation(t, (bad, 0.0), True, 0.5, None)),
                            lambda: tracker.observe(Observation(t, (0.0, 0.0), True, bad, None)),
                            lambda: tracker.observe(Observation(t, (0.0, 0.0), True, 0.5, bad)),
                            lambda: tracker.observe(Observation(bad, (0.0, 0.0))), lambda: tracker.lifted(bad),
                            lambda: tracker.push(t, wt.RUN, bad), lambda: tracker.anchor(t, (0.0, bad))):
                try:
                    self.assertEqual(attempt(), "invalid")
                except ValueError:
                    pass
                self.assertEqual(snapshot(tracker), before)
            self.apply(tracker, event)
        for seed in range(0, 60, 6):
            with self.subTest(seed=seed):
                self.drive(seed, check)


# ---- a named stretch (risk 1001) ----
# The 12-11 ridge between route 2's points 37 and 38 as the perception handover describes it, map coordinates and
# timings only: the leg from the last trusted fix before the ridge to 38, where the candidate track is smooth again;
# on x 868-875 the readings flip between a track at y ~957.6 and one at 959.9-961.8, each run lasting 0.2-2.0 s.
LEG = ((861.0, 960.0), (876.0, 955.0))
ARRIVALS = {  # (track y, seconds) in order, as measured on the two whole arrivals
    "21:17": ((957.7, 1.03), (959.9, 0.23), (957.9, 2.0)),
    "23:12": ((957.6, 1.47), (961.0, 0.43), (957.7, 0.23), (959.9, 1.9), (961.8, 0.98)),  # the last track unnamed
}
MINIMAP_S = 0.2  # a new minimap position about five times a second


def along_leg(d: float) -> tuple:
    (x0, y0), (x1, y1) = LEG
    n = math.dist(LEG[0], LEG[1])
    return (x0 + (x1 - x0) * d / n, y0 + (y1 - y0) * d / n)


def along(line, p) -> float:
    """``p``'s projection on ``line`` from its start."""
    (x0, y0), (x1, y1) = line
    return ((p[0] - x0) * (x1 - x0) + (p[1] - y0) * (y1 - y0)) / math.dist(line[0], line[1])


def off_leg(p) -> float:
    """The distance of ``p`` from the leg's line."""
    (x0, y0), (x1, y1) = LEG
    return abs((p[0] - x0) * (y1 - y0) - (p[1] - y0) * (x1 - x0)) / math.dist(LEG[0], LEG[1])


def ridge_case(name: str, declare: bool = True, wrong_after=None):
    """Feed one arrival: trusted fixes up to the leg's start, then (one held run push) candidates along the leg,
    the alternating tracks on x 868-875, the smooth track past 38. Returns (tracker, [(t, x, y, verdict)])."""
    tracker, out, i = Tracker(), [], 0
    tracker.anchor(0.0, along_leg(-8.0))
    tracker.push(0.0, wt.RUN, 0.0)
    t, d, n = 0.0, -8.0, math.dist(LEG[0], LEG[1])
    ridge_from, ridge_to = n * 7.0 / 15.0, n * 14.0 / 15.0  # x 868 and 875 along the leg
    ridge_s, schedule, at = sum(s for _y, s in ARRIVALS[name]), [], 0.0
    for y, s in ARRIVALS[name]:
        schedule.append((at, at + s, y))
        at += s
    on_ridge_since = None
    while d < n + 14.0:
        t, i = t + MINIMAP_S, i + 1
        if ridge_from <= d < ridge_to:  # slow on the ridge: x 868-875 in the measured time
            d += (ridge_to - ridge_from) * MINIMAP_S / ridge_s
        else:
            d += 6.8 * MINIMAP_S
        x, y = along_leg(d)
        trusted = d < 0.0
        if ridge_from <= d < ridge_to:
            on_ridge_since = t if on_ridge_since is None else on_ridge_since
            since = t - on_ridge_since
            y = next((ty for a, b, ty in schedule if a <= since < b), schedule[-1][2])
        elif wrong_after is not None and d >= n and t < wrong_after[0]:
            y += wrong_after[1]  # a coherent wrong track past the end
        else:
            x, y = x + 0.1 * math.sin(i), y + 0.1 * math.cos(i)
        if declare and not trusted and d - 6.8 * MINIMAP_S < 0.0:  # the first reading after the last trusted fix
            tracker.stretch(t, *LEG)
        out.append((t, x, y, tracker.observe(Observation(t, (x, y), trusted, 0.96, None))))
    return tracker, out


class StretchTests(unittest.TestCase):
    def test_both_recorded_arrivals_cross_on_the_model_and_re_anchor_on_the_smooth_track(self):
        for name in ARRIVALS:
            with self.subTest(arrival=name):
                tracker, out = ridge_case(name)
                verdicts = [v for *_, v in out]
                self.assertNotIn("rejected", verdicts)
                self.assertNotIn("lost", verdicts)
                self.assertEqual(verdicts.count("reanchored"), 1)
                at = verdicts.index("reanchored")
                self.assertTrue(all(v == "stretch" for v in verdicts[verdicts.index("stretch"):at]
                                    if v not in ("pending",)))
                t, x, y, _ = out[at]
                self.assertGreaterEqual(x, 876.0)  # past 38, on the smooth track
                self.assertEqual(tracker.anchor_fix, (t, x, y))
                self.assertLess(off_leg((x, y)), 0.2)
                self.assertNotEqual(tracker.estimate(out[-1][0]).state, wt.LOST)

    def test_on_the_stretch_the_estimate_is_dead_reckoning_along_the_leg_never_past_its_end(self):
        fresh = Tracker()
        fresh.anchor(0.0, LEG[0])
        fresh.push(0.0, wt.RUN, 0.0)
        fresh.stretch(0.0, *LEG)
        for t in (0.5, 1.0, 2.0, 2.3, 4.0):
            est = fresh.estimate(t)
            expected = along_leg(min(6.8 * t, math.dist(*LEG)))
            self.assertAlmostEqual(est.position[0], expected[0], places=6)
            self.assertAlmostEqual(est.position[1], expected[1], places=6)
        fresh.lifted(1.0)  # the run-on carries RUNON_CARRY_S, then it stands
        before = fresh.estimate(1.0 + wt.RUNON_CARRY_S[wt.RUN]).position
        self.assertAlmostEqual(math.dist(fresh.estimate(1.0).position, before), 6.8 * wt.RUNON_CARRY_S[wt.RUN])
        self.assertEqual(fresh.estimate(1.9).position, before)
        idle = Tracker()  # named while standing: a push begun on the stretch moves it
        idle.anchor(0.0, LEG[0])
        idle.stretch(0.0, *LEG)
        idle.push(0.5, wt.RUN, 0.0)
        self.assertAlmostEqual(math.dist(LEG[0], idle.estimate(1.0).position), 6.8 * 0.5)

    def test_readings_on_the_stretch_neither_reject_nor_renew_nor_freeze(self):
        tracker = Tracker()
        tracker.anchor(0.0, LEG[0])
        tracker.push(0.0, wt.RUN, 0.0)
        tracker.stretch(0.0, *LEG)
        for k in range(1, 36):  # the believed fix itself, far off, trusted: all "stretch" while not past the end
            fix = LEG[0] if k % 3 else (LEG[0][0] + 1.0, LEG[0][1] + 30.0)
            self.assertEqual(tracker.observe(Observation(0.1 * k, fix, True)), "stretch")  # 3.5 s > FROZEN_S
        est = tracker.estimate(3.5)
        self.assertEqual((est.state, round(est.age_s, 6)), (wt.COASTING, 3.5))
        self.assertEqual(tracker.counts["rejected"] + tracker.counts["repeated"], 0)

    def test_a_short_coherent_wrong_track_past_the_end_is_not_anchored(self):
        _tracker, plain = ridge_case("21:17")
        past = next(t for t, *_r, v in plain if v == "pending")  # the first reading past the end
        for wrong_s in (0.6, 0.8):  # 3 u beside the smooth track, shorter than REANCHOR_RUN_S
            with self.subTest(wrong_s=wrong_s):
                _tracker, out = ridge_case("21:17", wrong_after=(past + wrong_s, 3.0))
                at = [v for *_, v in out].index("reanchored")
                t, x, y, _ = out[at]
                self.assertGreaterEqual(t, past + wrong_s + REANCHOR_RUN_S - 1e-9)  # a new run on the right one
                self.assertLess(off_leg((x, y)), 0.2)

    def test_the_limit_a_wrong_track_past_the_end_for_a_whole_run_is_anchored(self):
        """Why the caller puts the end where the track is smooth (12-11: from 38 on, no flips): the rule cannot
        tell a coherent wrong track of REANCHOR_RUN_S past the end from the right one."""
        _tracker, plain = ridge_case("21:17")
        past = next(t for t, *_r, v in plain if v == "pending")
        _tracker, out = ridge_case("21:17", wrong_after=(past + REANCHOR_RUN_S + 0.4, 3.0))
        t, x, y, _ = next(r for r in out if r[3] == "reanchored")
        self.assertAlmostEqual(off_leg((x, y)), 3.0 * 15.0 / math.dist(*LEG), delta=0.2)

    def short(self, end=(5.0, 0.0), corridor=None):
        """The review's frame: anchored at (0, 0), a held run push (with ``corridor`` (bearing, expect_u)), a stretch
        to ``end``."""
        tracker = Tracker()
        tracker.anchor(0.0, (0.0, 0.0))
        tracker.push(0.0, wt.RUN, 0.0, *(corridor or (None, None)))
        tracker.stretch(0.0, (0.0, 0.0), end)
        return tracker

    def feed(self, tracker, readings):
        return [tracker.observe(Observation(t, fix, trusted)) for t, fix, trusted in readings]

    def test_review_1_tracks_flipping_every_0_2_s_past_the_end_never_re_anchor(self):
        tracker = self.short()
        readings = [(1.0 + 0.2 * k, (6.0 + 0.5 * k, 3.0 * (k % 2)), False) for k in range(12)]
        self.assertNotIn("reanchored", self.feed(tracker, readings))

    def test_review_2_a_run_interrupted_by_a_reading_not_past_the_end_or_refused_starts_again(self):
        for gap in ((4.0, 0.0), (100.0, 0.0)):  # not past the end; past it but beyond the motion
            with self.subTest(gap=gap):
                tracker = self.short()
                verdicts = self.feed(tracker, [(1.0, (6.0, 3.0), False), (1.2, gap, False), (1.8, (7.0, 3.0), False),
                                               (2.0, (8.0, 3.0), False), (2.4, (9.5, 3.0), False)])
                self.assertNotIn("reanchored", verdicts)

    def test_review_3_no_progress_no_re_anchor_and_no_stretch_behind_the_estimate(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (6.0, 0.0), True))
        with self.assertRaises(ValueError):
            tracker.stretch(0.0, (0.0, 0.0), (5.0, 0.0))  # its end behind the estimate
        tracker = self.short()  # one place read again and two flickering: no new places
        verdicts = self.feed(tracker, [(1.0 + 0.25 * k, (6.0 + 0.1 * (k % 2), 0.0), False) for k in range(12)])
        self.assertNotIn("reanchored", verdicts)

    def test_review_4_the_held_push_s_corridor_survives_the_re_anchor(self):
        tracker = self.short(end=(4.0, 0.0), corridor=(90.0, 5.0))
        verdicts = self.feed(tracker, [(1.0, (5.0, 0.0), False), (1.5, (6.0, 0.0), False), (2.0, (7.5, 0.0), False)])
        self.assertEqual(verdicts[-1], "reanchored")
        self.assertEqual(tracker.observe(Observation(2.1, (9.0, 0.0), True)), "rejected")  # past the corridor's 8.5 u
        tracker.lifted(2.2)  # a fix was believed since the push: the prediction is no longer the model's end (5, 0)
        self.assertGreater(tracker.estimate(2.3).position[0], 7.0)

    def test_review_5_readings_exactly_at_the_end_are_on_the_stretch(self):
        tracker = self.short()
        self.assertEqual(set(self.feed(tracker, [(1.0, (5.0, 0.0), False), (1.5, (5.0, 1.5), False),
                                                 (2.0, (5.0, 3.0), False)])), {"stretch"})

    def test_follow_up_1_a_step_under_the_noise_does_not_reset_the_direction(self):
        tracker = self.short()
        readings = [(1.0 + 0.2 * k, (6.0 + 0.5 * k, 0.0), False) for k in range(5)]
        verdicts = self.feed(tracker, readings + [(2.0, (8.0, -0.3), False), (2.2, (8.5, 3.0), False)])
        self.assertNotIn("reanchored", verdicts)
        self.assertNotEqual(tracker.anchor_fix[1:], (8.5, 3.0))
        tracker = self.short()  # flips every 0.2 s with a jitter step between
        jitter = [(1.0 + 0.1 * k, (6.0 + 0.5 * (k // 2), (0.0, 0.25, 3.0, 2.75)[k % 4]), False) for k in range(11)]
        self.assertNotIn("reanchored", self.feed(tracker, jitter))

    def test_follow_up_2_the_last_believed_place_never_renews_its_own_age(self):
        tracker = Tracker()
        tracker.anchor(0.0, (6.0, 0.0))
        tracker.push(0.0, wt.RUN, 0.0)
        for cycle in range(9):
            b = 2.0 * cycle
            self.feed(tracker, [(b + 0.2, (4.5, 0.0), False), (b + 0.4, (3.0, 0.0), False)])
            try:
                tracker.stretch(b + 0.4, (3.0, 0.0), (3.25, 0.0))
            except ValueError:
                pass
            self.feed(tracker, [(b + 0.6, (3.5, 0.0), False), (b + 1.2, (4.75, 0.0), False),
                                (b + 1.6, (4.8, 0.0), False), (b + 2.0, (6.0, 0.0), False)])
        self.assertEqual(tracker.counts["reanchored"], 0)
        self.assertEqual(tracker.estimate(18.0).state, wt.LOST)

    def test_follow_up_3_the_end_is_measured_from_itself(self):
        tracker = Tracker()
        tracker.anchor(0.0, (861.0, 960.0))
        tracker.push(0.0, wt.RUN, 0.0)
        tracker.stretch(0.0, (861.0, 960.0), (864.0, 958.0))
        self.assertEqual(tracker.observe(Observation(1.0, (864.0, 958.0), False)), "stretch")  # exactly at the end
        at_end = Tracker()
        at_end.anchor(0.0, (862.0, 959.0))
        with self.assertRaises(ValueError):
            at_end.stretch(0.0, (861.0, 960.0), (862.0, 959.0))  # the estimate exactly at the end

    def test_review_7_each_re_anchor_condition_is_needed(self):
        tracker = self.short()  # pairwise reach: 7 u in 0.2 s is no smooth run with the readings before it
        self.assertNotIn("reanchored", self.feed(tracker, [(2.0, (6.0, 0.0), False), (2.2, (13.0, 0.0), False),
                                                           (3.0, (14.0, 0.0), False)]))
        tracker = self.short()  # one new position after a second of one: more than REANCHOR_CHANGES needed
        self.assertNotIn("reanchored", self.feed(tracker, [(1.0 + 0.1 * k, (6.0, 0.0), False) for k in range(11)]
                                                 + [(2.1, (8.5, 0.0), False)]))
        later = Tracker()  # stretch() sets the clock
        later.anchor(0.0, (0.0, 0.0))
        later.stretch(2.0, (0.0, 0.0), (5.0, 0.0))
        with self.assertRaises(ValueError):
            later.observe(Observation(1.0, (1.0, 0.0)))

    def test_one_reading_repeated_past_the_end_does_not_re_anchor(self):
        tracker = Tracker()  # a frozen locator or a stand still past the end: no new position, no smooth track
        tracker.anchor(0.0, LEG[0])
        tracker.push(0.0, wt.RUN, 0.0)
        tracker.stretch(0.0, *LEG)
        here = along_leg(math.dist(*LEG) + 1.0)
        verdicts = [tracker.observe(Observation(2.5 + 0.1 * k, here, k % 2 == 0)) for k in range(20)]
        self.assertEqual(set(verdicts), {"pending"})

    def test_a_reading_past_the_end_beyond_the_motion_is_refused_not_a_rejection(self):
        tracker = Tracker()
        tracker.anchor(0.0, LEG[0])
        tracker.push(0.0, wt.RUN, 0.0)
        tracker.stretch(0.0, *LEG)
        self.assertEqual(tracker.observe(Observation(0.5, (900.0, 947.0), True)), "refused")  # 41 u in 0.5 s
        self.assertEqual(tracker.counts["rejected"], 0)

    def test_without_a_re_anchor_it_is_lost_stretch_after_the_window_and_stale_while_standing(self):
        tracker = Tracker()
        tracker.anchor(0.0, LEG[0])
        tracker.push(0.0, wt.RUN, 0.0)
        tracker.stretch(0.0, *LEG)
        reached = math.dist(*LEG) / wt.STRETCH_SPEED_U_S[wt.RUN]
        self.assertNotEqual(tracker.estimate(reached + wt.REANCHOR_WITHIN_S - 0.01).state, wt.LOST)
        est = tracker.estimate(reached + wt.REANCHOR_WITHIN_S)
        self.assertEqual((est.state, est.why), (wt.LOST, "stretch"))
        tracker.observe(Observation(reached + wt.REANCHOR_WITHIN_S, None))
        self.assertEqual((tracker.state, tracker.why), (wt.LOST, "stretch"))  # sticky until anchor()
        standing = Tracker()
        standing.anchor(0.0, LEG[0])
        standing.stretch(0.0, *LEG)  # nothing held: the dead reckoning never reaches the end
        self.assertNotEqual(standing.estimate(wt.STALE_S - 0.01).state, wt.LOST)
        self.assertEqual(standing.estimate(wt.STALE_S).why, "stale")

    def test_a_stretch_is_refused_too_long_twice_or_without_an_estimate_and_nothing_changes(self):
        tracker = Tracker()
        with self.assertRaises(ValueError):
            tracker.stretch(0.0, *LEG)  # no anchor
        tracker.anchor(0.0, LEG[0])
        before = copy.deepcopy(tracker.__dict__)
        too_long = (LEG[0][0] + wt.STRETCH_MAX_U + 0.1, LEG[0][1])
        for start, end in ((LEG[0], too_long), (LEG[0], LEG[0]), (LEG[0], (math.nan, 1.0))):
            with self.assertRaises(ValueError):
                tracker.stretch(1.0, start, end)
        self.assertEqual(tracker.__dict__, before)
        tracker.stretch(1.0, *LEG)
        with self.assertRaises(ValueError):
            tracker.stretch(1.5, *LEG)
        tracker.anchor(2.0, LEG[1])  # the walker's anchor closes it
        self.assertIsNone(tracker._stretch)

    def test_not_declared_the_ridge_is_what_it_was(self):
        for name in ARRIVALS:
            with self.subTest(arrival=name):
                tracker, out = ridge_case(name, declare=False)
                verdicts = {v for *_, v in out}
                self.assertFalse(verdicts & {"stretch", "pending", "reanchored"})
                self.assertIn("refused", verdicts)  # the candidates of the ridge, as before
                self.assertEqual(tracker.anchor_fix[0], 0.0)
                self.assertEqual(tracker.counts["stretch"] + tracker.counts["reanchored"], 0)


class StretchPropertyTests(unittest.TestCase):
    """I1, I2 and I4 restated for the stretch, over seeded sequences: a character running along a stretch's line with
    readings near it, beside it (a wrong track 2.3-4.2 u off), far off, repeated, untrusted."""

    def test_re_anchors_pass_i1_only_reanchored_moves_the_anchor_and_loss_is_bounded(self):
        for seed in range(60):
            rng, tracker, oracle = random.Random(500 + seed), Tracker(), Oracle()
            tracker.anchor(0.0, LEG[0])
            tracker.push(0.0, wt.RUN, 0.0)
            oracle.events.append((0.0, wt.RUN))
            tracker.stretch(0.0, *LEG)
            t, d, last_new, held, line = 0.0, 0.0, 0.0, True, LEG
            with self.subTest(seed=seed):
                for _ in range(rng.randrange(40, 160)):
                    t += rng.choice((TICK_S, MINIMAP_S, 0.5))
                    if held:
                        d += rng.uniform(0.0, 7.0) * MINIMAP_S
                    if rng.random() < 0.05:
                        held = not held
                        tracker.push(t, wt.RUN, 0.0) if held else tracker.lifted(t)
                        oracle.events.append((t, wt.RUN if held else None))
                        continue
                    x, y = along_leg(d)
                    r = rng.random()
                    fix = ((x, y + rng.choice((-1, 1)) * rng.uniform(2.3, 4.2)) if r < 0.3 else
                           (x + rng.uniform(-40, 40), y + rng.uniform(-40, 40)) if r < 0.4 else
                           (x + rng.uniform(-0.3, 0.3), y + rng.uniform(-0.3, 0.3)))
                    before = tracker.anchor_fix
                    verdict = tracker.observe(Observation(t, fix, rng.random() < 0.5))
                    if verdict == "reanchored":
                        bound = oracle.reach(before[0] - wt.FIX_LAG_S, t) + wt.FIX_NOISE_U
                        self.assertLessEqual(math.dist(fix, before[1:]), bound + 1e-9)  # I1 at the old anchor
                        self.assertGreater(along(line, fix), math.dist(*line))  # past this stretch's end
                        self.assertEqual(tracker.anchor_fix, (t, *fix))
                        last_new = t
                        line = (along_leg(d - 1.0), along_leg(d + 10.0))
                        tracker.stretch(t, *line)  # the next stretch
                    else:
                        self.assertEqual(tracker.anchor_fix, before)  # I2: nothing else moves it
                        self.assertNotEqual(verdict, "accepted")
                    est = tracker.estimate(t)
                    if est.state != wt.LOST:
                        self.assertLess(t - last_new, wt.STALE_S)  # I4
                        self.assertLessEqual(math.dist(est.position, tracker.anchor_fix[1:]),
                                             oracle.reach(tracker.anchor_fix[0] - wt.FIX_LAG_S, t)
                                             + wt.FIX_NOISE_U + 1e-9)  # I1 for the estimate
                    else:
                        break


class ContractTests(unittest.TestCase):
    def test_time_never_goes_back_and_kinds_are_checked(self):
        tracker = Tracker()
        tracker.observe(Observation(1.0, (0.0, 0.0)))
        with self.assertRaises(ValueError):
            tracker.observe(Observation(0.5, (0.0, 0.0)))
        with self.assertRaises(ValueError):
            tracker.push(2.0, "swim")

    def test_the_same_inputs_give_the_same_outputs(self):
        def once():
            tracker = Tracker()
            tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
            out = run(tracker, (100.0, 100.0), 135.0, 1.5)[0]
            tracker.observe(Observation(2.0, (140.0, 100.0), True, 0.9, None))
            return out, tracker.estimate(2.5), dict(tracker.counts)
        self.assertEqual(once(), once())

    def test_the_module_is_pure(self):
        """No clock, no randomness, no I/O: only the standard library's math, dataclasses, collections and __future__,
        and of android only its own leaves android.walk_zone (risk 1007), itself importing only math, fractions and
        __future__, android.walk_stretch (risk 1001), importing only math, __future__ and walk_zone, and
        android.walk_settle (risk 1016), importing only math and __future__."""
        for name, allowed in (("walk_track", {"__future__", "collections", "dataclasses", "math", "android.walk_stretch",
                                              "android.walk_zone", "android.walk_settle"}),
                              ("walk_settle", {"__future__", "math"}),
                              ("walk_stretch", {"__future__", "math", "android.walk_zone"}),
                              ("walk_zone", {"__future__", "fractions", "math"})):
            tree = ast.parse((ROOT / "agent" / "android" / f"{name}.py").read_text(encoding="utf-8"))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported |= {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom):
                    imported.add(node.module or "")
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, {"open", "print", "input", "exec", "eval", "__import__"})
            self.assertEqual(imported, allowed, name)


if __name__ == "__main__":
    unittest.main()

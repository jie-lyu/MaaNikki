"""The position tracker against a locator spike (agent/android/walk_track.py, risk 1003): one far reading for at most
one minimap update, read again unchanged 1-3 times (route 2's point 41 on 12-11, lead 97's per-frame fixes), at 13 Hz
and on a 5 Hz minimap, in 24 directions, on a straight run, after a turn, after a stop; a far place read unchanged
for ever; real moves never refused; a multi-update excursion (a known bound). Fake time only.
python/python.exe -B scripts/test_android_walk_track_spikes.py. No device, no frames."""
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
from android_test_support.track import RUN_U_S, TICK_S, bearing_step  # noqa: E402

MINIMAP_S = 0.2  # a new minimap position about five times a second


def walk(spec, minimap_s=None, phase=0.0, spike=None, seed=0, noise_u=0.3, inertia_s=0.25, follow=False):
    """A character under the pushes ``spec`` ((seconds, world bearing or None for standing), ...) read every TICK_S;
    with ``minimap_s`` a new reading only on the first read after each ``phase`` + k * ``minimap_s``. ``spike``
    (start t, reads, direction deg, size u): from the first new reading at or after ``start``, that many reads
    ``size`` u off the reading before (as the recordings were measured) -- one far reading unchanged (``follow``:
    following the shown reading, an excursion). Returns (tracker, rows of (t, verdict, spiked))."""
    rng = random.Random(seed)
    tracker, rows = Tracker(), []
    t, pos, vel = 0.0, (0.0, 0.0), (0.0, 0.0)
    tracker.observe(Observation(t, pos, True, 0.9, None))
    shown, update, held, left, far, before = pos, 0, None, 0, None, pos
    for seconds, angle in spec:
        if angle is None and held is not None:
            tracker.lifted(t)
        elif angle is not None:
            tracker.push(t, wt.RUN, float(angle))
        held, start_vel, changed, end = angle, vel, t, t + seconds
        target = bearing_step(angle, RUN_U_S) if angle is not None else (0.0, 0.0)
        while t + TICK_S <= end + 1e-9:
            t += TICK_S
            k = min(1.0, (t - changed) / inertia_s)
            vel = (start_vel[0] + (target[0] - start_vel[0]) * k, start_vel[1] + (target[1] - start_vel[1]) * k)
            pos = (pos[0] + vel[0] * TICK_S, pos[1] + vel[1] * TICK_S)
            now = math.floor((t - phase) / minimap_s + 1e-9) if minimap_s else t
            new = now != update
            if new:
                r, a = noise_u * math.sqrt(rng.random()), rng.uniform(0.0, 2 * math.pi)
                shown, update = (pos[0] + r * math.sin(a), pos[1] + r * math.cos(a)), now
            if spike is not None and not left and new and t >= spike[0] - 1e-9:
                left, step = spike[1], bearing_step(spike[2], spike[3])
                far, spike = (before[0] + step[0], before[1] + step[1]), None
                step = (far[0] - shown[0], far[1] - shown[1])
            reading = shown
            if left:
                reading, left = (far if not follow else (shown[0] + step[0], shown[1] + step[1])), left - 1
            before = reading
            rows.append((t, tracker.observe(Observation(t, reading, True, 0.9, None)), bool(reading is not shown)))
    return tracker, rows


CASES = {  # (pushes, spike starts): a straight run, right after a turn, after a stop, right after the start
    "straight": ([(2.0, 90.0), (1.5, 90.0)], (1.5, 1.6, 1.7, 1.8)),
    "turn 30": ([(2.0, 90.0), (2.0, 120.0)], (2.0, 2.08, 2.16, 2.3, 2.5)),
    "turn -45": ([(2.0, 90.0), (2.0, 45.0)], (2.0, 2.08, 2.16, 2.3, 2.5)),
    "turn 60": ([(2.0, 90.0), (2.0, 150.0)], (2.0, 2.08, 2.16, 2.3, 2.5)),
    "turn 90": ([(2.0, 90.0), (2.0, 180.0)], (2.0, 2.08, 2.16, 2.3, 2.5)),
    "stop": ([(2.0, 90.0), (2.0, None)], (2.0, 2.1, 2.2, 2.4, 2.6, 3.2)),
    "start": ([(0.3, None), (1.5, 90.0)], (0.35, 0.45, 0.6, 0.8)),
}


def sweep(size=6.0, follow=False, reads=(1, 2, 3), minimaps=(None, MINIMAP_S), cases=CASES):
    """Every case x rate x reads x 24 directions x start (x 3 minimap phases): {case: (walks, believed, lost)}."""
    out = {}
    for name, (spec, starts) in cases.items():
        walks = believed = lost = 0
        for minimap_s in minimaps:
            for n in reads:
                for direction in range(0, 360, 15):
                    for start in starts:
                        for phase in ((0.0,) if minimap_s is None else (0.0, 0.07, 0.13)):
                            tracker, rows = walk(spec, minimap_s, phase, (start, n, direction, size),
                                                 seed=n * 1000 + direction, follow=follow)
                            spiked = [v for _, v, s in rows if s]
                            assert len(spiked) == n or follow
                            walks += 1
                            believed += "accepted" in spiked
                            lost += tracker.state == wt.LOST
        out[name] = (walks, believed, lost)
    return out


class Spike(unittest.TestCase):
    def test_one_update_read_one_to_three_times_is_never_believed_and_never_loses_the_track(self):
        for name, (walks, believed, lost) in sweep().items():
            self.assertGreater(walks, 1000, name)
            self.assertEqual((believed, lost), (0, 0), name)

    def test_the_repeats_are_rejected_again_and_never_count_towards_loss(self):
        tracker, rows = walk(*CASES["straight"][:1], spike=(1.6, 3, 270.0, 6.0))
        self.assertEqual([v for _, v, s in rows if s], ["rejected", "rejected_again", "rejected_again"])
        self.assertEqual((tracker.counts["rejected"], tracker.counts["rejected_again"]), (1, 2))
        self.assertNotIn("rejected", [v for _, v, s in rows if not s])

    def test_a_far_place_read_unchanged_for_ever_is_lost_at_stale(self):
        for held in (None, 90.0):
            tracker = Tracker()
            tracker.anchor(0.0, (0.0, 0.0))
            if held is not None:
                tracker.push(0.0, wt.WALK, held)
            t, lost_at = 0.0, None
            while t < 20.0 and lost_at is None:
                t += TICK_S
                verdict = tracker.observe(Observation(t, (30.0, 0.0), True, 0.9, None))
                self.assertIn(verdict, ("rejected", "rejected_again", "lost"))
                lost_at = t if tracker.state == wt.LOST else None
            self.assertEqual(tracker.why, "stale")
            self.assertLess(lost_at - wt.STALE_S, TICK_S + 1e-9, held)  # the first tick at or past the deadline
            self.assertGreaterEqual(lost_at, wt.STALE_S - 1e-9, held)

    def test_review1_a_two_read_spike_late_in_a_held_push_is_not_frozen(self):
        tracker = Tracker()
        tracker.anchor(0.0, (0.0, 0.0))
        tracker.push(0.0, wt.RUN, 90.0)
        for k in range(1, 38):
            self.assertEqual(tracker.observe(Observation(k / 13, (0.0, 0.0), True, 0.9, None)), "repeated")
        self.assertEqual(tracker.observe(Observation(38 / 13, (6.0, 0.0), True, 0.9, None)), "rejected")
        self.assertEqual(tracker.observe(Observation(39 / 13, (6.0, 0.0), True, 0.9, None)), "rejected_again")
        self.assertEqual(tracker.observe(Observation(40 / 13, (0.5, 0.0), True, 0.9, None)), "accepted")

    def test_review1_an_untrusted_reread_of_a_rejected_reading_is_rejected_again(self):
        tracker = Tracker()
        tracker.anchor(0.0, (0.0, 0.0))  # standing: 1.4 u is out of reach at 0.01 s, within it by 0.4 s
        self.assertEqual(tracker.observe(Observation(0.01, (1.4, 0.0), True, 0.9, None)), "rejected")
        self.assertEqual(tracker.observe(Observation(0.4, (1.4, 0.0), False, 0.4, None)), "rejected_again")
        self.assertEqual(tracker.observe(Observation(0.45, (1.4, 0.0), True, 0.9, None)), "rejected_again")

    def test_a_far_place_read_with_the_locators_jitter_is_lost_elsewhere_at_the_third_reading(self):
        tracker = Tracker()
        tracker.anchor(0.0, (0.0, 0.0))
        verdicts = [tracker.observe(Observation(TICK_S * k, (30.0 + 0.05 * (k % 2), 0.0), True, 0.9, None))
                    for k in range(1, 6)]  # the 0.05 u flicker of a standing place on 12-11
        self.assertEqual(verdicts, ["rejected", "rejected", "rejected_again", "rejected_again", "rejected_again"])
        tracker.observe(Observation(TICK_S * 6, (30.1, 0.0), True, 0.9, None))
        self.assertEqual((tracker.state, tracker.why), (wt.LOST, "elsewhere"))

    def test_real_runs_with_distinct_readings_are_never_refused(self):
        rng = random.Random(1003)
        for seed in range(30):
            spec, angle = [(1.0, None)], rng.uniform(0, 360)
            for _ in range(8):
                if rng.random() < 0.2:
                    spec.append((rng.uniform(0.3, 1.5), None))
                else:
                    angle = (angle + rng.choice((0.0, 20.0, -35.0, 60.0, 90.0, -90.0, 135.0, 180.0))) % 360
                    spec.append((rng.uniform(0.4, 2.0), angle))
            for minimap_s in (None, MINIMAP_S):
                tracker, rows = walk(spec, minimap_s, seed=seed)
                verdicts = {v for _, v, _ in rows}
                self.assertLessEqual(verdicts, {"accepted", "repeated"}, (seed, minimap_s))


class KnownBound(unittest.TestCase):
    """Risk 1003's known bound, pinned (not a tracker rule): a coherent excursion over several minimap updates (a new
    far reading each update, following the character) can be believed and then lose the track. If a device shows one
    somewhere, that place becomes route data (a named stretch), as the ridge between route 2's 37 and 38."""

    def test_an_excursion_of_three_to_five_updates_pinned(self):
        cases = {k: CASES[k] for k in ("straight", "stop")}  # 8 and 13 reads: about 3 and 5 updates
        self.assertEqual(sweep(follow=True, reads=(8, 13), minimaps=(MINIMAP_S,), cases=cases), EXCURSION)


EXCURSION = {"straight": (576, 463, 77), "stop": (864, 175, 864)}  # (walks, believed, lost) on 12-13

MUTATIONS = {  # planted faults: each must fail a named test (risk 1003)
    "a rejected reading judged anew": (Mutation("Tracker.observe", "here in self._rejected", "False"), [
        ("Spike", "test_one_update_read_one_to_three_times_is_never_believed_and_never_loses_the_track"),
        ("Spike", "test_the_repeats_are_rejected_again_and_never_count_towards_loss")]),
    "only a trusted reread rejected again": (Mutation("Tracker.observe", "here in self._rejected",
                                                      "obs.trusted and here in self._rejected"), [
        ("Spike", "test_review1_an_untrusted_reread_of_a_rejected_reading_is_rejected_again")]),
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

"""The walk simulator's steered pushes and its device calibration (scripts/android_test_support/walk_steered.py, risk
1013): the option exists, off it is the uncalibrated model, on it the coast unfolds in time so the settled look after
a push reads where the coast ended. No device: python/python.exe -B scripts/test_android_walk_steered.py. Prints
ASCII only."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import steer  # noqa: E402
from android.walk_model import SETTLE_S  # noqa: E402
from android_test_support import walk as sim, walk_steered as ws  # noqa: E402


def pushed(calibration):
    """One steered push 14 u north on a 5 Hz minimap; (io, the push's lift time)."""
    world, clock = sim.World((0.0, 0.0), yaw=0.0), sim.Clock()
    io = ws.SteeredIo(world, clock, minimap=sim.Minimap(update_s=0.2), calibration=calibration)
    look = io.observe()
    angle = steer.screen_angle(steer.bearing(0.0, -14.0), 0.0)
    io.steer(look.frame, (0.0, 0.0), (0.0, -14.0), 1.0, angle, steer.PUSH_MAX_S, look.at + 1.0)
    began, held = io.pushes[-1][:2]
    return io, began + held


class Option(unittest.TestCase):
    def test_the_calibration_exists_with_the_device_fitted_constants(self):
        c = ws.CALIBRATED
        self.assertEqual((c.look_s, c.look_stop_s, c.run_u_s, c.coast_u, c.spike_u, c.spike_chance),
                         (0.65, 1.0, 6.8, (1.2, 2.4), (6.1, 8.3), 0.03))

    def test_off_by_default_the_uncalibrated_model(self):
        io, lifted = pushed(None)
        self.assertIsNone(io.calibration)
        self.assertEqual(io.CAPTURE_S, sim.FakeIo.CAPTURE_S)
        self.assertEqual(io.ts.speed, ws.UNCALIBRATED_RUN_U_S)
        self.assertIsNone(io.coast)  # the run-on all before the walker's clock resumes
        self.assertAlmostEqual(io.clock.t, lifted + ws.RUNON_S + io.OVERHEAD_S, delta=0.006)
        self.assertEqual(io.world.position, (io.ts.x, io.ts.y))

    def test_off_the_sized_spikes_read_as_the_plain_ones(self):
        plain, sized = sim.Spikes((0.0, 0.0), chance=0.5, seed=3), ws.SizedSpikes((0.0, 0.0), chance=0.5, seed=3)
        reads = [(0.07 * k, (0.1 * k, 0.0)) for k in range(200)]
        self.assertEqual([plain.reading(t, p) for t, p in reads], [sized.reading(t, p) for t, p in reads])

    def test_stop_and_look_sends_no_steered_push(self):
        io = ws.SteeredIo(sim.World((0.0, 0.0)), sim.Clock(), calibration=ws.CALIBRATED, stop_and_look=True)
        self.assertFalse(hasattr(io, "steer"))
        self.assertEqual(io.CAPTURE_S, ws.CALIBRATED.look_stop_s)


class Calibrated(unittest.TestCase):
    def test_the_settled_look_reads_where_the_coast_ended_not_the_first_looks_place(self):  # risk 1013
        io, lifted = pushed(ws.CALIBRATED)
        self.assertEqual(io.CAPTURE_S, ws.CALIBRATED.look_s)
        self.assertAlmostEqual(io.clock.t, lifted + io.OVERHEAD_S, delta=0.006)
        rest = io.world.position
        first = io.observe().frame.position  # right after the lift: the coast under way
        self.assertGreater(math.dist(first, rest), 0.3)
        io.clock.t = lifted + io.OVERHEAD_S + SETTLE_S
        settled = io.observe().frame.position
        self.assertLess(math.dist(settled, rest), 0.05)
        self.assertNotEqual(first, settled)
        self.assertEqual(io.world.position, rest)  # a look never moves the world

    def test_the_coast_is_within_the_device_range(self):
        io, _ = pushed(ws.CALIBRATED)
        physical, _ = io.coasts[-1]
        self.assertTrue(0.5 <= physical <= ws.CALIBRATED.coast_u[1] + 0.1, physical)


if __name__ == "__main__":
    unittest.main()

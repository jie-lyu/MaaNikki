"""The walk simulator's minimap options (android_test_support.walk: Minimap, Ridge, Spikes; lead 99) without a device:
python/python.exe -B scripts/test_android_walk_sim.py.

All off by default: FakeIo.minimap is None and the frames read the position as before. With them on: a new reading
only every MINIMAP_UPDATE_S, a two-track ridge whose readings are never trusted, spikes near a point. Fake time only."""
from __future__ import annotations

import math
import random
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import move  # noqa: E402
from android_test_support import hud  # noqa: E402
from android_test_support import walk as sim  # noqa: E402


def setUpModule():
    hud.pixel_free_frames()


A, B = sim.ROUTE2_RIDGE


def along(start, end, share):
    return (start[0] + (end[0] - start[0]) * share, start[1] + (end[1] - start[1]) * share)


def sweep(minimap, start, end, seconds, dt=0.01, t0=100.0):
    """Reads every ``dt`` s while the character moves from ``start`` to ``end`` in ``seconds``: [(t, truth, reading,
    kind)]."""
    out = []
    for i in range(int(round(seconds / dt)) + 1):
        t, here = t0 + i * dt, along(start, end, min(1.0, i * dt / seconds))
        reading, kind = minimap.read(t, here)
        out.append((t, here, reading, kind))
    return out


def runs(rows):
    """[(first t, last t, reading key)] of consecutive rows on one track (the offset from the truth, 0.01 u)."""
    found = []
    for t, here, reading, kind in rows:
        key = (round(reading[0] - here[0], 2), round(reading[1] - here[1], 2))
        if found and found[-1][2] == key:
            found[-1][1] = t
        else:
            found.append([t, t, key])
    return found


class Off(unittest.TestCase):
    def test_off_by_default(self):
        io = sim.FakeIo(sim.World((0, 0)), sim.Clock())
        self.assertIsNone(io.minimap)
        frame = io.observe().frame
        self.assertFalse(hasattr(frame, "reading"))

    def test_an_empty_minimap_reads_the_position_itself(self):
        def walk(minimap):
            world = sim.World((0, 0), yaw=30.0, lag=0.3)
            walker, io = sim.walker(world, minimap=minimap)
            result = walker.walk([move.Goal(0, -12, 0.95), move.Goal(6, -14, 0.95)], (0.3, 0), 60)
            return repr((result.ok, [(f.number, f.position) for f in io.frames], io.steps, io.records, io.logs))

        self.assertEqual(walk(None), walk(sim.Minimap()))
        self.assertTrue(walk(None).startswith("(True"))


class Update(unittest.TestCase):
    def test_a_new_position_only_every_update(self):
        rows = sweep(sim.Minimap(update_s=sim.MINIMAP_UPDATE_S, phase=0.05), (0, 0), (0, -30), 5.0, dt=1 / 13)
        changes = [rows[i][0] for i in range(1, len(rows)) if rows[i][2] != rows[i - 1][2]]
        gaps = [b - a for a, b in zip(changes, changes[1:])]
        self.assertGreater(len(changes), 15)
        self.assertTrue(all(0.2 - 1 / 13 - 1e-6 <= g <= 0.2 + 1 / 13 + 1e-6 for g in gaps), gaps)
        later = sweep(sim.Minimap(update_s=sim.MINIMAP_UPDATE_S, phase=0.15), (0, 0), (0, -30), 5.0, dt=1 / 13)
        self.assertNotEqual([r[2] for r in rows], [r[2] for r in later])  # the phase places the updates
        repeated = sum(rows[i][2] == rows[i - 1][2] for i in range(1, len(rows))) / (len(rows) - 1)
        self.assertGreater(repeated, 0.5)  # 12-11: 58 % of the 13 Hz ticks
        self.assertTrue(all(kind == sim.TRUSTED for *_, kind in rows))
        # a reading is the position at the first read after its update instant, never one from the future
        self.assertTrue(all(reading[1] >= here[1] - 1e-9 for _, here, reading, _ in rows))


class TwoTracks(unittest.TestCase):
    def ridge_rows(self, seed, **options):
        before, past = along(A, B, -0.5), along(A, B, 1.0 + 4.0 / math.dist(A, B))
        minimap = sim.Minimap(ridge=sim.Ridge(A, B, tail=3.0, seed=seed, **options))
        return sweep(minimap, before, past, 12.0)

    def test_inside_every_reading_is_a_candidate_on_one_of_two_tracks(self):
        for seed in range(40):
            rows = self.ridge_rows(seed)
            ridge = sim.Ridge(A, B, tail=3.0)
            inside = [r for r in rows if ridge.where(r[1]) == "stretch"]
            self.assertTrue(inside)
            self.assertTrue(all(kind == sim.CANDIDATE for *_, kind in inside))
            for t, here, reading, kind in inside:
                off = math.dist(here, reading)
                self.assertTrue(off < 1e-9 or 2.3 - 1e-9 <= off <= 4.2 + 1e-9, (seed, off))
                if off:  # beside the line, never along it
                    ux, uy = ridge.unit
                    self.assertAlmostEqual((reading[0] - here[0]) * ux + (reading[1] - here[1]) * uy, 0.0)
            found = runs(inside)
            self.assertGreaterEqual(len(found), 2, seed)
            for first, last, key in found[:-1]:  # the last run is cut where the character leaves the stretch
                self.assertTrue(0.2 - 0.011 <= last - first + 0.01 <= 2.0 + 0.011, (seed, last - first))
            tracks = [key == (0.0, 0.0) for *_, key in found]
            self.assertTrue(all(a != b for a, b in zip(tracks, tracks[1:])), seed)  # the tracks take turns

    def test_outside_and_past_the_tail_trusted_and_the_tail_smooth(self):
        rows = self.ridge_rows(3)
        ridge = sim.Ridge(A, B, tail=3.0)
        for t, here, reading, kind in rows:
            place = ridge.where(here)
            if place != "stretch":
                self.assertEqual(reading, here)
                self.assertEqual(kind, sim.CANDIDATE if place == "tail" else sim.TRUSTED)
        self.assertEqual({ridge.where(r[1]) for r in rows}, {"", "stretch", "tail"})

    def test_the_recorded_arrivals_literally(self):
        for preset in (sim.RIDGE_ARRIVAL_1, sim.RIDGE_ARRIVAL_2):
            rows = sweep(sim.Minimap(ridge=sim.Ridge(A, B, preset=preset)), A, B, sum(s for _, s in preset) - 0.015)
            levels = []
            for t, here, reading, kind in rows:
                self.assertEqual(kind, sim.CANDIDATE)
                self.assertEqual(reading[0], here[0])
                if not levels or levels[-1][0] != reading[1]:
                    levels.append([reading[1], t, t])
                levels[-1][2] = t
            self.assertEqual([y for y, *_ in levels], [y for y, _ in preset])
            for (y, first, last), (_, seconds) in zip(levels, preset):
                self.assertAlmostEqual(last - first + 0.01, seconds, delta=0.011)

    def test_seeded_and_never_from_real_time(self):
        with patch.object(time, "time", side_effect=AssertionError("real time")), \
                patch.object(time, "monotonic", side_effect=AssertionError("real time")), \
                patch.object(time, "perf_counter", side_effect=AssertionError("real time")):
            first, again, other = self.ridge_rows(5), self.ridge_rows(5), self.ridge_rows(6)
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)

    def test_on_five_hertz_the_tracks_change_only_with_the_minimap(self):
        minimap = sim.Minimap(update_s=0.2, ridge=sim.Ridge(A, B, seed=2))
        rows = sweep(minimap, A, B, 6.0, dt=1 / 13)
        changes = [rows[i][0] for i in range(1, len(rows)) if rows[i][2] != rows[i - 1][2]]
        self.assertTrue(all(b - a >= 0.2 - 1 / 13 - 1e-6 for a, b in zip(changes, changes[1:])))


class Boundaries(unittest.TestCase):  # review round 1
    LINE = ((0.0, 0.0), (10.0, 0.0))

    def test_a_repeat_never_carries_a_reading_across_a_boundary(self):
        minimap = sim.Minimap(update_s=0.2, ridge=sim.Ridge(*self.LINE, seed=1))
        self.assertEqual(minimap.read(100.0, (-0.1, 0.0))[1], sim.TRUSTED)
        self.assertEqual(minimap.read(100.1, (0.1, 0.0))[1], sim.CANDIDATE)
        minimap = sim.Minimap(update_s=0.2, ridge=sim.Ridge(*sim.ROUTE2_RIDGE, preset=sim.RIDGE_ARRIVAL_1))
        b = sim.ROUTE2_RIDGE[1]
        minimap.read(100.0, b)
        past = (b[0] + 0.5 * (b[0] - sim.ROUTE2_RIDGE[0][0]) / 9.2, b[1] + 0.5 * (b[1] - sim.ROUTE2_RIDGE[0][1]) / 9.2)
        self.assertEqual(minimap.read(100.1, past), (past, sim.TRUSTED))

    def test_a_run_entered_mid_update_lasts_its_time(self):  # follow-up review
        for runs in ((0.2, 0.2), (1.0, 2.0), (0.2, 2.0)):  # a span of at least one update (or a short one)
            for seed in range(20):
                minimap = sim.Minimap(update_s=0.2, ridge=sim.Ridge(*self.LINE, runs=runs, seed=seed))
                minimap.read(100.0, (-1.0, 0.0))
                first = minimap.read(100.19, (5.0, 0.0))[0]
                t = 100.2
                while minimap.read(t, (5.0, 0.0))[0] == first:
                    t = round(t + 0.2, 9)
                self.assertTrue(0.2 - 1e-6 <= t - 100.19 <= 2.0 + 1e-6, (runs, seed, t))

    def test_coming_back_starts_the_runs_again(self):
        ridge = sim.Ridge(*self.LINE, runs=(1.0, 1.0), seed=3)
        minimap = sim.Minimap(ridge=ridge)
        first = minimap.read(0.0, (5.0, 0.0))
        minimap.read(0.5, (-1.0, 0.0))
        self.assertEqual(minimap.read(0.99, (5.0, 0.0)), minimap.read(1.01, (5.0, 0.0)))
        self.assertEqual(minimap.read(1.5, (5.0, 0.0)), first)  # the same seeded first run again

    def test_runs_end_on_their_update_instants_none_skipped_none_longer(self):
        for runs, phase in (((0.2, 0.2), 0.0), ((2.0, 2.0), 0.05), ((0.4, 0.4), 0.07)):
            minimap = sim.Minimap(update_s=0.2, phase=phase, ridge=sim.Ridge(*self.LINE, runs=runs, seed=2))
            seen = [minimap.read(phase + 0.8 + k * 0.2, (5.0, 0.0))[0] for k in range(40)]
            spells, count = [], 1
            for a, b in zip(seen, seen[1:]):
                if a == b:
                    count += 1
                else:
                    spells.append(count)
                    count = 1
            self.assertEqual(set(spells), {round(runs[0] / 0.2)}, (runs, phase, spells))

    def test_exactly_two_tracks(self):
        for seed in range(10):
            minimap = sim.Minimap(ridge=sim.Ridge(*self.LINE, seed=seed))
            offsets = {round(abs(minimap.read(t / 10, (5.0, 0.0))[0][1]), 9) for t in range(400)}
            self.assertEqual(len(offsets), 2, seed)
            self.assertIn(0.0, offsets)
            self.assertTrue(2.3 <= max(offsets) <= 4.2)

    def test_a_recording_holds_its_last_level(self):
        a, b = sim.ROUTE2_RIDGE
        minimap = sim.Minimap(ridge=sim.Ridge(a, b, preset=sim.RIDGE_ARRIVAL_2))
        total = sum(seconds for _, seconds in sim.RIDGE_ARRIVAL_2)
        self.assertEqual(minimap.read(100.0, a)[0][1], sim.RIDGE_ARRIVAL_2[0][0])
        self.assertEqual({minimap.read(100.0 + total + k, a)[0][1] for k in range(5)}, {sim.RIDGE_ARRIVAL_2[-1][0]})


class SpikesNearAPoint(unittest.TestCase):
    def spells(self, kind, update_s=None):
        centre = sim.ROUTE2_SPIKES
        minimap = sim.Minimap(update_s=update_s, spikes=kind(centre, chance=0.3, seed=4))
        rows = sweep(minimap, (centre[0] - 10, centre[1]), (centre[0] + 10, centre[1]), 20.0, dt=1 / 13)
        spells, current = [], []
        for i, (t, here, reading, kind_read) in enumerate(rows):
            self.assertEqual(kind_read, sim.TRUSTED)
            if math.dist(here, reading) > 3.0:
                current.append((t, reading, rows[i - 1][2]))
            elif current:
                spells.append(current)
                current = []
        self.assertTrue(spells)
        self.assertTrue(all(math.dist(s[0][1], centre) <= 4.0 + 7.0 for s in spells))
        return spells

    def test_a_spike_is_one_far_reading_six_units_from_the_one_before_for_at_most_one_update(self):
        for update_s in (None, sim.MINIMAP_UPDATE_S):
            for spell in self.spells(sim.Spikes, update_s):
                self.assertEqual(len({r for _, r, _ in spell}), 1, spell)  # read again unchanged
                self.assertAlmostEqual(math.dist(spell[0][1], spell[0][2]), 6.0, places=9)
                self.assertLessEqual(spell[-1][0] - spell[0][0], sim.MINIMAP_UPDATE_S)

    def test_the_drawn_seconds_bound_each_spell(self):  # review round 1: a longer spell must fail
        centre = sim.ROUTE2_SPIKES
        for kind, seconds in ((sim.Spikes, (0.05, 0.15)), (sim.Spikes, (0.2, 0.2)), (sim.Excursion, (0.5, 0.6))):
            for seed in range(6):
                minimap = sim.Minimap(spikes=kind(centre, chance=1.0, seconds=seconds, seed=seed))
                rows = sweep(minimap, centre, centre, 1.0, dt=0.005)
                off = [math.dist(here, reading) > 3.0 for _, here, reading, _ in rows]
                self.assertTrue(off[0], (kind, seed))
                length = rows[off.index(False) - 1][0] - rows[0][0]  # the first spell's first to last read
                draws = random.Random(seed)
                draws.random()  # the chance
                drawn = draws.uniform(*seconds)  # follow-up review: the spell lasts its own draw, not any in range
                self.assertTrue(drawn - 0.005 - 1e-9 <= length <= drawn + 1e-9, (kind, seed, drawn, length))

    def test_an_excursion_follows_the_character_over_several_updates(self):
        spells = self.spells(sim.Excursion, sim.MINIMAP_UPDATE_S)
        self.assertTrue(any(len({r for _, r, _ in s}) >= 3 for s in spells))
        self.assertTrue(all(0.3 <= s[-1][0] - s[0][0] <= 1.0 for s in spells))


class Reader(unittest.TestCase):
    def test_a_candidate_reads_as_a_ridge_reading_never_reliable(self):
        world = sim.World(A)
        io = sim.FakeIo(world, sim.Clock())
        io.minimap = sim.Minimap(ridge=sim.Ridge(A, B, seed=1))
        frame = io.observe().frame
        fix = sim.FakeReader(world).fix(frame, A, 10)
        self.assertEqual(frame.reading, sim.CANDIDATE)
        self.assertFalse(fix.reliable)
        self.assertIsNotNone(fix.ridge)
        self.assertEqual(fix.ridge_candidate[:2], frame.position)
        resolved, why = move.resolve_ridge(fix, (frame.position, 0.5))
        self.assertTrue(resolved.reliable)
        self.assertIsNone(why)


if __name__ == "__main__":
    unittest.main()

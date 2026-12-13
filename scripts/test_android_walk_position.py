"""The position seam's tracked implementation (android.walk_position.TrackedPosition, risk 1002) without a device:
python/python.exe -B scripts/test_android_walk_position.py.

TrackedPosition driven by the walk simulator's minimap sequences (android_test_support.walk: Minimap, Ridge, Spikes)
on a fake clock: a flat run, the 5 Hz repeats, route 2's two-track ridge with the stretch named and not, a spike, a
stall, a respawn-like jump; the seam's own contract (time order, a motion told at its lift, LookPosition unchanged);
a move.Walker built with it walking a flat leg. Planted faults (Mutations) must each fail a named test."""
from __future__ import annotations

import copy
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import move  # noqa: E402
from android import walk_position as wp  # noqa: E402
from android import walk_track as wt  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android_test_support import hud  # noqa: E402
from android_test_support import walk as sim  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402


def setUpModule():
    hud.pixel_free_frames()


RATE = 13.0  # fast-frame ticks per second (12-11)
P35, P36, P37, P38, P39, P41 = (846.65, 971.5), (854.0, 966.5), (868.75, 960.45), (876.6, 955.65), (889.3, 946.1), \
    (904.1, 935.25)  # route 2 (xinghai_crystal_2)
S = (863.0, 962.81)  # on 36 -> 37: a trusted fix before the ridge, the stretch's start (STRETCH_MAX_U from 38)


def fix_of(reading, kind, yaw=90.0):
    x, y = reading
    if kind == sim.CANDIDATE:
        return Fix(x, y, sim.RIDGE_SCORE, yaw, 1.0, False, "outside_camera_cone", ridge=sim.RIDGE_SHAPE,
                   ridge_candidate=(x, y, sim.RIDGE_SCORE))
    return Fix(x, y, 0.75, yaw, 1.0, True, "luma")


def bearing(a, b):
    return math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360


def at_distance(path, d):
    """(point, segment index) ``d`` u along the polyline ``path``."""
    for i, (a, b) in enumerate(zip(path, path[1:])):
        length = math.dist(a, b)
        if d <= length or i == len(path) - 2:
            share = min(1.0, d / length)
            return (a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share), i
        d -= length


def drive(path, minimap, *, speed=6.8, stretch=None, after_s=1.5, jump=None, t0=100.0, pos=None):
    """The character runs ``path`` at ``speed`` (one push per segment, its screen angle the segment's bearing), read at
    RATE through ``minimap``, then stands ``after_s``. ``stretch`` (start, end): named right after the anchor at the
    path's start. ``jump`` (t, offset): from that time the character is ``offset`` away (a respawn). Rows: (t, truth,
    fix, verdict, plausible)."""
    pos = pos or wp.TrackedPosition()
    first = fix_of(path[0], sim.TRUSTED)
    pos.observe("first", first, t0)
    pos.anchor(path[0])
    pos.accept(path[0])
    if stretch is not None:
        pos.stretch(*stretch)
    total = sum(math.dist(a, b) for a, b in zip(path, path[1:]))
    rows, i, released = [], 0, False
    while True:
        i += 1
        t = t0 + i / RATE
        moving = (t - t0) * speed < total
        truth, segment = at_distance(path, min((t - t0) * speed, total))
        if jump is not None and t >= jump[0]:
            truth = (truth[0] + jump[1][0], truth[1] + jump[1][1])
        if moving:
            pos.tick(t, wt.RUN, round(bearing(path[segment], path[segment + 1]), 1))
        elif not released:
            pos.released(t)
            released = t
        if released and t - released > after_s:
            return pos, rows
        reading, kind = minimap.read(t, truth)
        fix = fix_of(reading, kind)
        verdict = pos.observe(i, fix, t)
        rows.append((t, truth, fix, verdict, pos.plausible(fix, None, 0.0, None)))


EXCURSION_OUTCOMES = [(True, False), (True, True), (True, True), (True, False), (True, False), (True, False),
                      (True, False), (False, False), (False, False), (True, False), (True, True),
                      (True, True)]  # (acted on, lost) per seed, risk 1003's known bound pinned on 12-13


def believed_off(rows):
    """The largest distance from the truth of a reading the position said yes to."""
    return max([math.dist(truth, (fix.x, fix.y)) for t, truth, fix, verdict, ok in rows if ok] or [0.0])


class Sequences(unittest.TestCase):
    def test_a_flat_run_is_believed_reading_by_reading(self):
        pos, rows = drive([P35, P36, S], sim.Minimap())
        self.assertTrue(all(ok for *_, ok in rows))
        self.assertEqual({v for *_, v, ok in rows} - {"accepted", "repeated"}, set())
        estimate = pos.estimate()
        self.assertIn(estimate.state, (wt.TRUSTED, wt.COASTING))  # standing: the run-on's reach, no new fix
        self.assertLess(math.dist(estimate.position, S), 1.0)

    def test_the_five_hertz_repeats_are_repeated_never_rejected(self):
        pos, rows = drive([P35, P36, S], sim.Minimap(update_s=sim.MINIMAP_UPDATE_S, phase=0.03))
        verdicts = [v for *_, v, ok in rows]
        self.assertGreater(verdicts.count("repeated") / len(verdicts), 0.5)
        self.assertNotIn("rejected", verdicts)
        self.assertNotEqual(pos.estimate().state, wt.LOST)
        self.assertLess(believed_off(rows), 2.0)  # a repeat shows where the character was up to 0.2 s before

    def ridge(self, seed, preset=None):
        return sim.Minimap(update_s=sim.MINIMAP_UPDATE_S, phase=0.01 * seed,
                           ridge=sim.Ridge(sim.ROUTE2_RIDGE[0], sim.ROUTE2_RIDGE[1], tail=8.0, seed=seed,
                                           preset=preset))

    def test_the_ridge_not_named_never_believes_the_far_track(self):
        read_far = 0
        for seed in range(12):
            pos, rows = drive([S, P37, P38, P39], self.ridge(seed))
            self.assertLessEqual(believed_off(rows), wt.CANDIDATE_GATE_U + wt.FIX_NOISE_U, seed)
            far = [ok for t, truth, fix, v, ok in rows if math.dist(truth, (fix.x, fix.y)) > 2.29]
            read_far += bool(far)
            self.assertFalse(any(far), seed)  # the far track never said yes to ...
        self.assertGreater(read_far, 6)  # ... though read on most crossings

    def test_the_ridge_named_is_crossed_and_reanchored_past_its_end(self):
        presets = [None] * 10 + [sim.RIDGE_ARRIVAL_1, sim.RIDGE_ARRIVAL_2]
        for seed, preset in enumerate(presets):
            pos, rows = drive([S, P37, P38, P39], self.ridge(seed, preset), stretch=(S, P38))
            on = [r for r in rows if r[0] < rows[0][0] + math.dist(S, P38) / 6.8 - 0.3]
            self.assertTrue(on)
            self.assertTrue(all(v == "stretch" and not ok for *_, v, ok in on), seed)
            self.assertEqual(pos.tracker.counts["reanchored"], 1, seed)
            self.assertTrue([ok for *_, v, ok in rows if v == "reanchored"] == [True], seed)  # acted on (round 1)
            self.assertNotEqual(pos.estimate().state, wt.LOST, seed)
            self.assertTrue(rows[-1][4], seed)  # believed again at 39
            self.assertLessEqual(believed_off(rows), wt.FIX_NOISE_U + 1.0, seed)

    def spikes(self, kind=sim.Spikes, update_s=None, seeds=range(6)):
        """Route 2 through point 41 with ``kind`` near it; per seed: (any spiked reading acted on, lost, verdicts)."""
        out = []
        for seed in seeds:
            minimap = sim.Minimap(update_s=update_s, phase=0.01 * seed, spikes=kind(P41, chance=0.3, seed=seed))
            pos, rows = drive([(P41[0] - 12, P41[1] + 6), P41, (P41[0] + 10, P41[1] - 4)], minimap)
            spiked = [(v, ok) for t, truth, fix, v, ok in rows if math.dist(truth, (fix.x, fix.y)) > 3.0]
            self.assertTrue(spiked, seed)
            out.append((any(ok for _, ok in spiked), pos.estimate().state == wt.LOST, [v for v, _ in spiked]))
        return out

    def test_a_spike_is_never_believed_and_does_not_lose_the_track(self):  # risk 1003: one update, re-read 1-3 times
        for update_s in (None, sim.MINIMAP_UPDATE_S):
            out = self.spikes(update_s=update_s, seeds=range(12))
            self.assertEqual([(ok, lost) for ok, lost, _ in out], [(False, False)] * 12, update_s)
            self.assertIn("rejected_again", sum((v for *_, v in out), []), update_s)  # the repeats were read

    def test_an_excursion_over_several_updates_known_bound(self):  # risk 1003: pinned, not a tracker rule
        out = self.spikes(sim.Excursion, sim.MINIMAP_UPDATE_S, seeds=range(12))
        self.assertEqual([(ok, lost) for ok, lost, _ in out], EXCURSION_OUTCOMES)

    def test_a_stall_under_a_held_push_is_lost_frozen(self):
        pos = wp.TrackedPosition()
        pos.observe("first", fix_of(P36, sim.TRUSTED), 100.0)
        pos.anchor(P36)
        t, verdicts = 100.0, []
        while t < 100.0 + wt.FROZEN_S + 0.5:
            t += 1 / RATE
            pos.tick(t, wt.RUN, 70.0)
            fix = fix_of(P36, sim.TRUSTED)
            verdicts.append((pos.observe(t, fix, t), pos.plausible(fix, None, 0.0, None)))
            if pos.estimate().state == wt.LOST:  # the frame that froze it is not acted on (review round 1)
                self.assertFalse(verdicts[-1][1])
        self.assertEqual(pos.estimate().state, wt.LOST)
        self.assertEqual(pos.estimate().why, "frozen")
        self.assertFalse(verdicts[-1][1])

    def test_a_respawn_like_jump_is_lost_until_the_walker_anchors(self):
        pos, rows = drive([P35, P36, S], sim.Minimap(), jump=(101.0, (150.0, -90.0)))
        after = [r for r in rows if r[0] >= 101.0]
        self.assertFalse(any(ok for *_, ok in after))
        self.assertEqual(pos.estimate().state, wt.LOST)
        far = after[-1][1]
        pos.anchor(far)
        self.assertEqual(pos.estimate().state, wt.TRUSTED)


class Contract(unittest.TestCase):
    def started(self):
        pos = wp.TrackedPosition()
        pos.observe("first", fix_of(P36, sim.TRUSTED), 100.0)
        pos.anchor(P36)
        pos.accept(P36)
        return pos

    def state(self, pos):
        return copy.deepcopy({k: v for k, v in vars(pos).items() if k != "tracker"}), \
            copy.deepcopy(vars(pos.tracker))

    def test_a_time_back_or_not_finite_raises_and_changes_nothing(self):
        pos = self.started()
        pos.begin(lambda: 101.0, 0.5, (wt.RUN, 0.0, 90.0))
        before = self.state(pos)
        for call in (lambda: pos.begin(lambda: 100.5, 0.5, (wt.RUN, 0.0, 90.0)), lambda: pos.released(100.9),
                     lambda: pos.observe("x", fix_of(P36, sim.TRUSTED), 100.9), lambda: pos.tick(100.9, wt.RUN, 0.0),
                     lambda: pos.begin(lambda: math.nan, 0.5), lambda: pos.begin(lambda: 102.0, 0.5, (wt.RUN, math.inf, 90.0)),
                     lambda: pos.observe("x", fix_of(P36, sim.TRUSTED), math.inf),
                     lambda: pos.observe("x", fix_of(P36, sim.TRUSTED), None),
                     lambda: pos.begin(lambda: 102.0, 0.5, ("jog", 0.0, 90.0))):
            with self.assertRaises(ValueError):
                call()
            self.assertEqual(self.state(pos), before)

    def test_a_motion_is_told_at_its_lift_from_its_own_time(self):
        pos = self.started()
        pos.begin(lambda: 101.0, 1.0, (wt.RUN, 0.0, 90.0))
        pos.released(102.1)
        self.assertGreaterEqual(pos.tracker.reach(101.0, 102.1), wt.RUN_MAX_U_S * 1.1 - 1e-9)
        ahead = (P36[0] + move.expected_distance(1.0), P36[1])
        verdict = pos.observe("after", fix_of(ahead, sim.TRUSTED), 103.0)
        self.assertEqual(verdict, "accepted")
        self.assertTrue(pos.plausible(pos.fixed[1], None, 0.0, None))

    def test_a_reading_before_the_lift_drops_a_motion_never_sent(self):
        pos = self.started()
        pos.begin(lambda: 101.0, 1.0, (wt.RUN, 0.0, 90.0))  # move.DecisionExpired: nothing sent, the walker reads again
        pos.observe("again", fix_of(P36, sim.TRUSTED), 101.2)
        try:
            pos.released(101.3)  # a later gesture without motion
        except ValueError as error:
            self.fail(f"the dropped motion was told after all: {error}")
        self.assertLessEqual(pos.tracker.reach(101.0, 102.3), wt.STAND_U_S * 1.3 + 1e-9)

    def test_a_gesture_without_motion_ends_a_held_push(self):
        pos = self.started()
        pos.tick(100.5, wt.RUN, 10.0)
        pos.begin(lambda: 101.0, 4.0)  # a bell
        pos.released(105.1)
        self.assertLessEqual(pos.tracker.reach(110.0, 111.0), wt.STAND_U_S + 1e-9)

    def test_a_changed_angle_is_a_new_push_and_the_same_one_is_not(self):
        pos = self.started()
        pos.tick(100.5, wt.RUN, 10.0, 80.0, 5.0)
        corridor = pos.tracker._corridor
        pos.tick(100.6, wt.RUN, 10.0, 80.0, 5.0)
        self.assertIs(pos.tracker._corridor, corridor)
        pos.tick(100.7, wt.RUN, 20.0)
        self.assertIsNotNone(pos.tracker._push)
        self.assertEqual(pos.tracker._push[1:], (20.0, 100.7))

    def test_plausible_is_for_the_very_reading_believed(self):
        pos = self.started()
        fix = fix_of((P36[0] + 0.5, P36[1]), sim.TRUSTED)
        self.assertEqual(pos.observe("a", fix, 100.5), "accepted")
        self.assertTrue(pos.plausible(fix, None, 0.0, None))
        self.assertFalse(pos.plausible(fix_of((P36[0] + 0.5, P36[1]), sim.TRUSTED), None, 0.0, None))

    def test_a_resolved_ridge_reading_stays_a_candidate(self):
        raw = fix_of((P36[0] + 1.0, P36[1]), sim.CANDIDATE)
        resolved, why = move.resolve_ridge(raw, ((P36[0] + 1.0, P36[1]), 3.0))
        self.assertTrue(resolved.reliable)
        self.assertEqual(wp.reading_kind(resolved), wp.CANDIDATE_READING)
        self.assertEqual(wp.reading_kind(fix_of(P36, sim.TRUSTED)), wp.TRUSTED_READING)
        self.assertEqual(wp.reading_kind(None), wp.NO_READING)

    def test_expect_is_the_estimate_while_tracking(self):
        pos = self.started()
        pos.begin(lambda: 101.0, 1.0, (wt.RUN, 0.0, 90.0))
        pos.released(102.1)
        anchor, predicted, gate = pos.expect(P36, 1.0, 90.0)
        self.assertEqual(predicted, pos.estimate().position)
        self.assertEqual(gate, wt.CANDIDATE_GATE_U)
        self.assertIsNone(anchor)  # LookPosition's: no fix accepted since the lift

    def test_look_position_ignores_the_tracked_arguments(self):
        plain, told = wp.LookPosition(), wp.LookPosition()
        fix = fix_of(P36, sim.TRUSTED)
        for pos, extra in ((plain, False), (told, True)):
            if extra:
                pos.begin(lambda: 1 / 0, 1.0, (wt.RUN, 0.0, 90.0))  # the clock is never read
                pos.tick(100.1, wt.RUN, 5.0)
            pos.released(101.0, (30.0, True))
            pos.step(P36, 1.0, 90.0)
            pos.observe("f", fix, 101.5, wp.TRUSTED_READING) if extra else pos.observe("f", fix)
            pos.accept(P36)
        self.assertEqual(vars(plain), vars(told))


class RoundOne(unittest.TestCase):  # review round 1 of TrackedPosition
    started = Contract.started
    state = Contract.state

    def test_a_candidate_taken_only_refines_and_is_not_acted_on(self):
        pos = self.started()
        fix = fix_of((P36[0] + 0.4, P36[1]), sim.CANDIDATE)
        self.assertEqual(pos.observe("c", fix, 100.5), "candidate")
        self.assertFalse(pos.plausible(fix, None, 0.0, None))

    def test_a_repeat_is_acted_on_only_where_the_estimate_stands(self):
        pos = self.started()
        fix = fix_of(P36, sim.TRUSTED)
        self.assertEqual(pos.observe("standing", fix, 100.2), "repeated")
        self.assertTrue(pos.plausible(fix, None, 0.0, None))
        pos.begin(lambda: 100.3, 1.3, (wt.RUN, 0.0, 90.0))
        pos.released(101.7)
        old = fix_of(P36, sim.TRUSTED)
        self.assertEqual(pos.observe("old", old, 101.8), "repeated")
        self.assertFalse(pos.plausible(old, None, 0.0, None))  # the model has it 6 u on

    def test_an_old_verdict_is_not_acted_on(self):
        pos = self.started()
        fix = fix_of((P36[0] + 0.5, P36[1]), sim.TRUSTED)
        pos.observe("a", fix, 100.5)
        pos.forget()
        self.assertFalse(pos.plausible(fix, None, 0.0, None))
        fix = fix_of((P36[0] + 0.6, P36[1]), sim.TRUSTED)
        pos.observe("b", fix, 100.6)
        pos.released(116.0)  # and LOST (stale) by then
        self.assertFalse(pos.plausible(fix, None, 0.0, None))

    def test_a_refused_tick_keeps_the_pending_motion(self):
        pos = self.started()
        pos.begin(lambda: 101.0, 1.0, (wt.RUN, 0.0, 90.0))
        before = self.state(pos)
        with self.assertRaises(ValueError):
            pos.tick(102.0, wt.RUN, 10.0, 90.0, -1.0)
        self.assertEqual(self.state(pos), before)

    def test_an_anchor_or_stretch_after_a_begin_tells_the_motion_first(self):
        pos = self.started()
        pos.begin(lambda: 101.0, 1.0, (wt.RUN, 0.0, 90.0))
        pos.anchor(P36, 102.0)
        pos.released(103.0)
        self.assertGreaterEqual(pos.tracker.reach(101.0, 102.0), wt.RUN_MAX_U_S - 1e-9)

    def test_a_trust_is_never_promoted_by_the_caller(self):
        pos = wp.TrackedPosition()
        self.assertEqual(pos.observe("x", fix_of(P36, sim.CANDIDATE), 100.0, wp.TRUSTED_READING), "refused")

    def test_the_default_walker_reads_its_clock_as_before(self):
        reads = []

        def clock():
            reads.append(1)
            return 0.0
        walker = move.Walker(sim.FakeIo(sim.World((0, 0)), sim.Clock()), sim.FakeReader(sim.World((0, 0))), clock=clock)
        walker.deadline = 1e9
        walker._not_after(type("Obs", (), {"at": 0.0})(), 1.0, (wt.RUN, 0.0, 90.0))
        self.assertEqual(reads, [])


class FollowUp(unittest.TestCase):  # the follow-up review of TrackedPosition: fixed, not re-sent
    started = Contract.started
    state = Contract.state

    def test_a_refused_stretch_tells_no_pending_motion(self):
        pos = self.started()
        pos.begin(lambda: 101.0, 1.0, (wt.RUN, 0.0, 90.0))
        before = self.state(pos)
        for end in (P36, (math.nan, 0.0), (P36[0] + 40.0, P36[1])):
            with self.assertRaises(ValueError):
                pos.stretch(P36, end, 102.0)
            self.assertEqual(self.state(pos), before)

    def test_no_verdict_survives_a_new_anchor_or_push(self):
        pos = self.started()
        fix = fix_of((P36[0] + 0.5, P36[1]), sim.TRUSTED)
        pos.observe("a", fix, 100.5)
        pos.tick(100.6, wt.RUN, 10.0)
        self.assertFalse(pos.plausible(fix, None, 0.0, None))
        fix = fix_of((P36[0] + 0.9, P36[1]), sim.TRUSTED)
        pos.observe("b", fix, 100.7)
        pos.anchor((P36[0] + 40.0, P36[1]), 100.8)
        self.assertFalse(pos.plausible(fix, None, 0.0, None))

    def test_a_reading_with_a_nan_yaw_tells_its_time_and_keeps_no_yaw(self):
        pos = wp.TrackedPosition()
        fix = Fix(P36[0], P36[1], 0.75, math.nan, 1.0, True, "luma")
        self.assertEqual(pos.observe("first", fix, 100.0), "invalid")
        self.assertEqual(pos.yaws, [])
        pos.anchor(P36)  # Walker._first_fix's next call
        self.assertEqual(pos.now, 100.0)


class Legs(unittest.TestCase):  # risk 1011: the walker's leg reaches the tracker's own zones
    def test_hold_for_tells_the_leg_also_after_a_refused_stretch(self):
        b_end = (P41[0] + 1.0, P41[1] - 0.7)
        pos = wp.TrackedPosition((), [wp.Zone((P39, P41, b_end), [P41])])  # serving the leg toward 41
        pos.anchor(P39, 0.0)
        toward = lambda p: SimpleNamespace(x=p[0], y=p[1])  # noqa: E731
        self.assertFalse(pos.tracker.zoned(P41))  # no leg told yet
        pos.hold_for(P39, toward(P41), 4.0)
        self.assertTrue(pos.tracker.zoned(P41))
        with self.assertRaises(ValueError):
            pos.stretch(S, P38, 0.1)  # the estimate already past its end: refused, the snapshot restored
        pos.hold_for(P39, toward(P38), 4.0)  # another leg: the restored tracker hears it
        self.assertFalse(pos.tracker.zoned(P41))
        pos.hold_for(P39, toward(P41), 4.0)
        self.assertTrue(pos.tracker.zoned(P41))

    def test_a_repeat_is_judged_on_the_leg_it_was_read_on(self):  # review round 1
        b_end = (P41[0] + 1.0, P41[1] - 0.7)
        toward = lambda p: SimpleNamespace(x=p[0], y=p[1])  # noqa: E731
        for leg, acted in ((P41, True), (P38, False)):
            with self.subTest(leg=leg):
                pos = wp.TrackedPosition((), [wp.Zone((P39, P41, b_end), [P41])])
                pos.anchor(P41, 0.0)
                pos.hold_for(P41, toward(leg), 4.0)
                repeat = Fix(P41[0], P41[1], 0.6, None, 0.0, False)  # an untrusted repeat of the believed fix
                self.assertEqual(pos.observe(None, repeat, 0.3), "repeated")
                self.assertIs(pos.plausible(repeat, P41, 0.0, P41), acted)
                pos.hold_for(P41, toward(P38 if acted else P41), 4.0)  # the leg changed after the reading
                self.assertIs(pos.plausible(repeat, P41, 0.0, P41), acted)


    def test_a_non_finite_candidate_with_zones_is_invalid(self):  # follow-up review: fixed, not re-sent
        pos = wp.TrackedPosition((), [wp.Zone((P39, P41), [P41])])
        pos.anchor(P39, 0.0)
        pos.hold_for(P39, SimpleNamespace(x=P41[0], y=P41[1]), 4.0)
        for bad in (math.nan, math.inf):
            fix = Fix(bad, P39[1], 0.6, None, 0.0, False)
            self.assertEqual(pos.observe(None, fix, 0.1), "invalid")
            self.assertFalse(pos.plausible(fix, P39, 0.0, P39))
            self.assertTrue(pos.refused)


class WalkerWithIt(unittest.TestCase):
    def walk(self, position, minimap=None):
        world = sim.World((0, 0), yaw=30.0, lag=0.3)
        walker, io = sim.walker(world, position=position, minimap=minimap)
        result = walker.walk([move.Goal(0, -12, 0.95), move.Goal(6, -14, 0.95)], (0.3, 0), 60)
        return walker, io, result

    def test_a_flat_leg_with_stop_and_look_steps_arrives(self):
        for minimap in (None, sim.Minimap(update_s=sim.MINIMAP_UPDATE_S)):
            walker, io, result = self.walk(wp.TrackedPosition, minimap)
            self.assertTrue(result.ok, result.message)
            self.assertIsInstance(walker.pos, wp.TrackedPosition)
            self.assertGreaterEqual(walker.pos.tracker.counts["accepted"], len(io.steps))
            self.assertEqual(walker.pos.tracker.counts["rejected"], 0)
            self.assertLessEqual(math.dist(io.world.position, (6, -14)), 0.95)

    def test_the_default_is_look_position(self):
        walker, io, result = self.walk(wp.LookPosition)
        self.assertTrue(result.ok)
        self.assertIs(type(move.Walker(io, sim.FakeReader(io.world)).pos), wp.LookPosition)


P = "TrackedPosition"
MUTATIONS = {
    "plausible without the verdict": (Mutation(P + ".plausible", "verdict in BELIEVED", "True"),
                                      [("Sequences", "test_the_ridge_not_named_never_believes_the_far_track"),
                                       ("Sequences", "test_a_spike_is_never_believed_and_does_not_lose_the_track")]),
    "plausible for any reading": (Mutation(P + ".plausible", "last is not fix", "False"),
                                  [("Contract", "test_plausible_is_for_the_very_reading_believed")]),
    "a candidate trusted": (Mutation(P + ".observe", "kind == TRUSTED_READING", "kind != NO_READING"),
                            [("Sequences", "test_the_ridge_not_named_never_believes_the_far_track")]),
    "a resolved ridge reading trusted": (Mutation("reading_kind", 'getattr(fix, "ridge", None) is not None', None),
                                         [("Contract", "test_a_resolved_ridge_reading_stays_a_candidate")]),
    "the motion never told": (Mutation(P + "._commit", "self.tracker.push(*begun)", "None"),
                              [("Contract", "test_a_motion_is_told_at_its_lift_from_its_own_time"),
                               ("WalkerWithIt", "test_a_flat_leg_with_stop_and_look_steps_arrives")]),
    "an unsent motion kept": (Mutation(P + ".observe", "self._pending = None", "pass"),
                              [("Contract", "test_a_reading_before_the_lift_drops_a_motion_never_sent")]),
    "time back taken": (Mutation(P + "._time", "self.now is not None and t < self.now", "False"),
                        [("Contract", "test_a_time_back_or_not_finite_raises_and_changes_nothing")]),
    "expect from the step model": (Mutation(P + ".expect", "estimate.state in (TRUSTED, COASTING)", "False"),
                                   [("Contract", "test_expect_is_the_estimate_while_tracking")]),
    "a lift without motion keeps the push": (Mutation(P + ".released", "self.tracker.lifted(t)", "None"),
                                             [("Contract", "test_a_gesture_without_motion_ends_a_held_push")]),
    "a changed angle not a new push": (Mutation(P + ".tick", "self._held != (kind, angle)",
                                                "self._held is None or self._held[0] != kind"),
                                       [("Contract", "test_a_changed_angle_is_a_new_push_and_the_same_one_is_not")]),
    "the same angle a new push": (Mutation(P + ".tick", "self._held != (kind, angle)", "True"),
                                  [("Contract", "test_a_changed_angle_is_a_new_push_and_the_same_one_is_not")]),
    "a candidate acted on": (Mutation(P + ".plausible", "verdict in BELIEVED", 'verdict in BELIEVED + ("candidate",)'),
                             [("RoundOne", "test_a_candidate_taken_only_refines_and_is_not_acted_on")]),
    "a repeat acted on anywhere": (Mutation(P + ".plausible", "_distance(estimate.position, (fix.x, fix.y)) <= FIX_NOISE_U",
                                            "True"), [("RoundOne", "test_a_repeat_is_acted_on_only_where_the_estimate_stands")]),
    "lost acted on": (Mutation(P + ".plausible", "estimate.state == LOST", "False"),
                      [("Sequences", "test_a_stall_under_a_held_push_is_lost_frozen")]),
    "a forgotten verdict kept": (Mutation("TrackedPosition.forget", "self.verdict = (None, None, False)", "pass"),
                                 [("RoundOne", "test_an_old_verdict_is_not_acted_on")]),
    "the caller promotes": (Mutation(P + ".observe", "max(reading_kind(fix), kind or TRUSTED_READING, key=order.index)",
                                     "kind or reading_kind(fix)"),
                            [("RoundOne", "test_a_trust_is_never_promoted_by_the_caller")]),
    "a repeat judged on today's leg": (Mutation(P + ".plausible", 'verdict == "repeated" and trusted and _distance('
                                                'estimate.position, (fix.x, fix.y)) <= FIX_NOISE_U',
                                                'verdict == "repeated" and (trusted or self.tracker.zoned((fix.x, fix.y)))'
                                                ' and _distance(estimate.position, (fix.x, fix.y)) <= FIX_NOISE_U'),
                                       [("Legs", "test_a_repeat_is_judged_on_the_leg_it_was_read_on")]),
    "a zoned repeat never acted on": (Mutation(P + ".observe", 'trusted or (verdict == "repeated" and '
                                               'self.tracker.zoned(where))', "trusted"),
                                      [("Legs", "test_a_repeat_is_judged_on_the_leg_it_was_read_on")]),
    "the leg never told": (Mutation(P + ".hold_for", "self.zones.on_leg(target)", "None"),
                           [("Legs", "test_hold_for_tells_the_leg_also_after_a_refused_stretch")]),
    "zones apart after a refused stretch": (Mutation(P + ".stretch", "self.tracker, self.zones, self._pending, "
                                                     "self._held = saved", "self.tracker, _, self._pending, self._held"
                                                     " = saved"),
                                            [("Legs", "test_hold_for_tells_the_leg_also_after_a_refused_stretch")]),
    "the stretch not passed": (Mutation(P + ".stretch", "self.tracker.stretch(t, start, end)", "None"),
                               [("Sequences", "test_the_ridge_named_is_crossed_and_reanchored_past_its_end")]),
}


class Mutations(unittest.TestCase):
    def test_each_planted_fault_is_caught(self):
        global wp
        original = wp
        try:
            for name, (mutation, tests) in MUTATIONS.items():
                wp = load("walk_position", "walk_position_mutant", mutation)
                for case, method in tests:
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertTrue(result.failures, f"{name}: {case}.{method} did not fail an assertion "
                                                     f"({len(result.errors)} errors)")
        finally:
            wp = original
            sys.modules.pop("walk_position_mutant", None)


if __name__ == "__main__":
    unittest.main()

"""The standing candidate (agent/android/walk_settle.py, walk_track.Tracker._candidate, risk 1016): a resolved ridge
reading taken while the character stands is believed ("settled") against a COASTING estimate dead-reckoned from a real
fix, when the look before it agreed; refused otherwise. The device case (12-14, route 2 point 19, both runs) as
literal synthetic data. Fake time only. python/python.exe -B scripts/test_android_walk_settle.py. No device, no
frames."""
from __future__ import annotations

import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import walk_settle as ws, walk_track as wt  # noqa: E402
from android.walk_position import BELIEVED, TrackedPosition  # noqa: E402
from android.walk_track import Observation, Tracker  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402

# 12-14 11:53 run, the last standing look before point 19 (a real fix), the step toward 19, its two looks.
F = (835.27, 1053.62)  # the last real fix (a trusted standing look)
P19 = (838.65, 1049.0)  # point 19: the step's modelled end, the estimate at the looks
BEARING = math.degrees(math.atan2(P19[0] - F[0], -(P19[1] - F[1])))  # map up is y decreasing
EXPECT = math.dist(F, P19)
HELD_S = 1.223
LOOK1, LOOK2 = (0.19, (839.23, 1048.08)), (1.05, (839.23, 1048.12))  # (after the lift, reading)


def stepped(held_s=HELD_S, expect=EXPECT, bearing=BEARING):
    """F believed at 0, a modelled run push from 0.5 held ``held_s``, then the lift; returns (tracker, lift time)."""
    tracker = Tracker()
    tracker.anchor(0.0, F)
    tracker.push(0.5, wt.RUN, 90.0, bearing, expect)
    lift = 0.5 + held_s
    tracker.lifted(lift)
    return tracker, lift


def ridge(tracker, t, fix, is_ridge=True):
    return tracker.observe(Observation(t, fix, False, 0.97, 55.0, is_ridge))


def device_case():
    tracker, lift = stepped()
    first = ridge(tracker, lift + LOOK1[0], LOOK1[1])
    return tracker, lift, first, ridge(tracker, lift + LOOK2[0], LOOK2[1])


class DeviceCase(unittest.TestCase):
    def test_the_second_look_at_19_is_settled_the_first_refused(self):
        tracker, lift, first, second = device_case()
        self.assertEqual((first, second), ("refused", "settled"))
        est = tracker.estimate(lift + LOOK2[0])
        self.assertEqual((est.state, est.position, est.age_s), (wt.COASTING, LOOK2[1], 0.0))
        self.assertAlmostEqual(est.radius_u, wt.FIX_NOISE_U + ws.SETTLED_ALONG_U + wt.FIX_LAG_S * wt.STAND_U_S)
        self.assertEqual(tracker.counts["settled"], 1)
        self.assertEqual(tracker.anchor_fix, (0.0, *F))  # A never moves

    def test_before_the_rule_both_looks_were_refused_and_the_estimate_coasting(self):
        tracker, lift = stepped()
        est = tracker.estimate(lift + LOOK2[0])
        self.assertEqual(est.state, wt.COASTING)
        self.assertLessEqual(math.dist(est.position, LOOK2[1]), wt.CANDIDATE_GATE_U)

    def test_the_position_tells_the_walker_it_may_act(self):
        pos = TrackedPosition()
        clock = iter([0.5]).__next__
        pos.anchor(F, 0.0)
        pos.begin(clock, HELD_S, (wt.RUN, 90.0, BEARING, EXPECT))
        pos.released(0.5 + HELD_S)
        fixes = [SimpleNamespace(x=x, y=y, reliable=True, ridge=(11.4, 2.0, 55.0), score=0.97, heading=55.0)
                 for _, (x, y) in (LOOK1, LOOK2)]
        self.assertEqual(pos.observe("frame1", fixes[0], 0.5 + HELD_S + LOOK1[0]), "refused")
        self.assertEqual(pos.observe("frame2", fixes[1], 0.5 + HELD_S + LOOK2[0]), "settled")
        self.assertIn("settled", BELIEVED)
        self.assertTrue(pos.plausible(fixes[1], F, HELD_S, None))

    def test_an_unresolved_ridge_reading_is_not_told_as_one(self):  # its position is the plain top, not the candidate
        pos = TrackedPosition()
        pos.anchor(F, 0.0)
        pos.begin(iter([0.5]).__next__, HELD_S, (wt.RUN, 90.0, BEARING, EXPECT))
        pos.released(0.5 + HELD_S)
        for (after, (x, y)), frame in zip((LOOK1, LOOK2), ("f1", "f2")):
            fix = SimpleNamespace(x=x, y=y, reliable=False, ridge=(11.4, 2.0, 55.0), score=0.79, heading=55.0)
            self.assertEqual(pos.observe(frame, fix, 0.5 + HELD_S + after), "refused")


class Clauses(unittest.TestCase):
    def test_a_plain_untrusted_reading_is_not_this_rules(self):
        tracker, lift = stepped()
        ridge(tracker, lift + LOOK1[0], LOOK1[1], is_ridge=False)
        self.assertEqual(ridge(tracker, lift + LOOK2[0], LOOK2[1], is_ridge=False), "refused")
        tracker, lift = stepped()
        ridge(tracker, lift + LOOK1[0], LOOK1[1], is_ridge=False)  # the first look plain: no agreement
        self.assertEqual(ridge(tracker, lift + LOOK2[0], LOOK2[1]), "refused")

    def test_never_in_the_run_on_or_while_a_push_is_held(self):
        tracker, lift = stepped()
        ridge(tracker, lift + 0.1, LOOK1[1])
        self.assertEqual(ridge(tracker, lift + 0.5, LOOK2[1]), "refused")  # 0.5 < 0.875: the run-on
        tracker, lift = stepped()
        ridge(tracker, lift + LOOK1[0], LOOK1[1])
        tracker.push(lift + 1.0, wt.RUN, 90.0)
        self.assertEqual(ridge(tracker, lift + LOOK2[0], LOOK2[1]), "refused")
        self.assertEqual(ridge(tracker, lift + 1.2, LOOK2[1]), "refused")

    def test_beyond_the_gate_refused(self):
        tracker, lift = stepped()
        far = (P19[0] + 1.55, P19[1])
        ridge(tracker, lift + LOOK1[0], far)
        self.assertEqual(ridge(tracker, lift + LOOK2[0], far), "refused")
        tracker, lift = stepped()
        near = (P19[0] + 1.45, P19[1])
        ridge(tracker, lift + LOOK1[0], near)
        self.assertEqual(ridge(tracker, lift + LOOK2[0], near), "settled")

    def test_two_looks_must_agree(self):
        tracker, lift = stepped()
        ridge(tracker, lift + LOOK1[0], (P19[0] - 0.7, P19[1]))
        self.assertEqual(ridge(tracker, lift + LOOK2[0], (P19[0] + 0.7, P19[1])), "refused")  # 1.4 u apart
        tracker, lift = stepped()
        self.assertEqual(ridge(tracker, lift + LOOK2[0], LOOK2[1]), "refused")  # no look before it
        self.assertEqual(ridge(tracker, lift + 1.9, LOOK2[1]), "settled")  # the retry agrees

    def test_a_reading_between_the_looks_breaks_the_agreement(self):
        tracker, lift = stepped()
        ridge(tracker, lift + LOOK1[0], LOOK1[1])
        self.assertEqual(tracker.observe(Observation(lift + 0.6, (900.0, 900.0), True, 0.9, None)), "rejected")
        self.assertEqual(ridge(tracker, lift + LOOK2[0], LOOK2[1]), "refused")

    def test_the_radius_bound_is_taken_at_the_settling_not_at_the_look(self):
        tracker, lift = stepped(held_s=2.05)  # the radius at the settling just under SETTLED_RADIUS_U
        settle = lift + wt._RUNON[wt.RUN] + wt.FIX_LAG_S + wt.MINIMAP_UPDATE_S
        self.assertLess(tracker._radius(settle), ws.SETTLED_RADIUS_U)
        late = lift + 8.0  # waiting grows the radius past the bound: not a reason to refuse
        ridge(tracker, late - 0.9, LOOK1[1])
        self.assertGreater(tracker.estimate(late).radius_u, ws.SETTLED_RADIUS_U)
        self.assertEqual(ridge(tracker, late, LOOK2[1]), "settled")

    def test_two_blind_pushes_exceed_the_radius_bound(self):
        tracker, lift = stepped(held_s=2.5)
        settle = lift + wt._RUNON[wt.RUN] + wt.FIX_LAG_S + wt.MINIMAP_UPDATE_S
        self.assertGreater(tracker._radius(settle), ws.SETTLED_RADIUS_U)
        ridge(tracker, lift + LOOK1[0], LOOK1[1])
        self.assertEqual(ridge(tracker, lift + LOOK2[0], LOOK2[1]), "refused")

    def test_a_trusted_estimate_takes_a_candidate_as_before(self):
        tracker = Tracker()
        tracker.anchor(0.0, F)
        self.assertEqual(tracker.estimate(0.2).state, wt.TRUSTED)
        ridge(tracker, 0.1, (F[0] + 0.5, F[1]))
        self.assertEqual(ridge(tracker, 0.2, (F[0] + 0.5, F[1])), "candidate")


class AfterAcceptance(unittest.TestCase):
    def second(self, held=2.0):  # risk 1019: the device case, one blind step, its two ridge looks at the estimate
        tracker, lift, _, _ = device_case()
        t0 = lift + 2.0
        tracker.push(t0, wt.RUN, 90.0, 90.0, 3.0)
        tracker.lifted(t0 + held)
        here = tracker.estimate(t0 + held + 1.0).position
        ridge(tracker, t0 + held + 0.2, here)
        return tracker, lift, t0 + held, here, ridge(tracker, t0 + held + 1.05, here)

    def test_a_second_in_a_row_is_settled_with_both_allowances(self):  # run 1's R20a (risk 1019)
        tracker, _, lift, _, verdict = self.second()
        self.assertEqual(verdict, "settled")
        t = lift + 1.1
        self.assertAlmostEqual(tracker.estimate(t).radius_u, wt.FIX_NOISE_U + 2 * ws.SETTLED_ALONG_U
                               + tracker.reach(lift + 1.05 - wt.FIX_LAG_S, t))
        self.assertEqual(tracker.estimate(t).state, wt.COASTING)

    def test_the_second_measures_the_reach_alone(self):  # clause 5: the first's allowance not counted twice
        for held, verdict in ((2.0, "settled"), (2.4, "refused")):
            tracker, lift1, lift, _, got = self.second(held)
            reach = wt.FIX_NOISE_U + tracker.reach(lift1 + LOOK2[0] - wt.FIX_LAG_S, wt._settle_at((lift, wt.RUN)))
            self.assertEqual((got, reach <= ws.SETTLED_RADIUS_U), (verdict, verdict == "settled"))
            if held == 2.0:
                self.assertGreater(reach + ws.SETTLED_ALONG_U, ws.SETTLED_RADIUS_U)  # the allowance counted: refused

    def test_no_third_in_a_row(self):  # clause 8: two without a real fix, then lost follows
        tracker, _, lift, _, _ = self.second()
        t0 = lift + 2.0
        tracker.push(t0, wt.RUN, 90.0, 90.0, 3.0)
        tracker.lifted(t0 + 0.6)
        here = tracker.estimate(t0 + 1.6).position
        ridge(tracker, t0 + 0.8, here)
        self.assertEqual(ridge(tracker, t0 + 1.7, here), "refused")

    def test_the_allowance_after_two_in_i1(self):
        allowance = wt.FIX_NOISE_U + 2 * ws.SETTLED_ALONG_U
        for off, verdict in ((-0.05, "accepted"), (0.05, "rejected")):
            tracker, _, lift, here, _ = self.second()
            t = lift + 1.05
            tracker.push(t + 0.05, wt.RUN, 90.0)  # no model: no corridor
            reach = tracker.reach(t - wt.FIX_LAG_S, t + 0.1)
            self.assertEqual(tracker.observe(Observation(t + 0.1, (here[0], here[1] - (allowance + reach + off)),
                                                         True, 0.9, None)), verdict)

    def test_firm_only_after_a_real_fix(self):  # no take-off on standing candidates alone (risk 1019)
        tracker, lift, _, _ = device_case()
        self.assertFalse(tracker.firm)
        self.assertEqual(tracker.observe(Observation(lift + 1.5, (839.5, 1048.5), True, 0.9, None)), "accepted")
        self.assertTrue(tracker.firm)
        self.assertTrue(stepped()[0].firm)  # an anchor is real

    def test_the_seam_and_the_walker_ask_it(self):
        from android.walk_position import LookPosition
        self.assertTrue(LookPosition().firm())
        pos = TrackedPosition()
        pos.anchor(F, 0.0)
        self.assertTrue(pos.firm())
        pos.tracker = device_case()[0]
        self.assertFalse(pos.firm())
        move = sys.modules.get("android.move") or __import__("android.move").move
        walker, stops = move.Walker.__new__(move.Walker), []
        walker._fail = lambda outcome, message, obs, **_: stops.append(outcome) or (_ for _ in ()).throw(KeyError)
        obs = SimpleNamespace(prompts=[], fragments=[])
        for firm, jump, takeoff, stopped in ((False, True, None, ["lost"]), (False, False, None, []),
                                             (True, True, None, []), (False, True, False, []), (False, True, True, ["lost"])):
            walker.pos, stops[:] = SimpleNamespace(firm=lambda f=firm: f), []  # takeoff False: a stuck probe (review 1)
            with mock.patch.object(move, "contacts_clear", return_value=True):
                try:
                    walker._check_controls(obs, jump=jump, takeoff=takeoff)
                except KeyError:
                    pass
            self.assertEqual(stops, stopped, (firm, jump, takeoff))

    def test_one_per_lift_standing(self):  # a real fix after the lift: no standing candidate until the next lift
        tracker, lift = stepped()
        self.assertEqual(tracker.observe(Observation(lift + 1.0, P19, True, 0.9, None)), "accepted")
        here = (P19[0] + 0.3, P19[1])
        ridge(tracker, lift + 8.0, here)  # radius > TRUST_RADIUS_U after 7 s of standing: COASTING
        self.assertEqual(tracker.estimate(lift + 8.9).state, wt.COASTING)
        self.assertEqual(ridge(tracker, lift + 8.9, here), "refused")

    def test_a_real_fix_after_it_reopens_the_rule(self):
        tracker, lift, _, _ = device_case()
        t0 = lift + 1.5
        self.assertEqual(tracker.observe(Observation(t0, (839.5, 1048.5), True, 0.9, None)), "accepted")
        tracker.push(t0 + 0.2, wt.RUN, 90.0, 90.0, 4.0)
        tracker.lifted(t0 + 0.8)
        here = tracker.estimate(t0 + 1.8).position
        ridge(tracker, t0 + 1.0, here)
        self.assertEqual(ridge(tracker, t0 + 1.8, here), "settled")

    def test_never_trusted_by_its_age_and_the_along_ridge_allowance_in_i1(self):
        allowance = wt.FIX_NOISE_U + ws.SETTLED_ALONG_U
        for off, verdict in ((-0.05, "accepted"), (0.05, "rejected")):
            tracker, lift, _, _ = device_case()
            t = lift + LOOK2[0]
            self.assertEqual(tracker.estimate(t + 0.1).state, wt.COASTING)
            tracker.push(t + 0.05, wt.RUN, 90.0)  # no model: no corridor
            reach = tracker.reach(t - wt.FIX_LAG_S, t + 0.1)
            here = (LOOK2[1][0], LOOK2[1][1] - (allowance + reach + off))
            self.assertEqual(tracker.observe(Observation(t + 0.1, here, True, 0.9, None)), verdict)

    def test_stale_still_reaches_lost(self):  # I4: the settled fix is one believed fix; no second without moving
        tracker, lift, _, _ = device_case()
        t = lift + LOOK2[0]
        for k in range(1, 35):
            ridge(tracker, t + 0.4 * k, (LOOK2[1][0] + 0.3 * (k % 2), LOOK2[1][1]))
        self.assertEqual(tracker.counts["settled"], 1)
        self.assertEqual(tracker.estimate(t + wt.STALE_S).state, wt.LOST)



def east(look1=0.19, look2=1.05, at=(7.65, 0.0)):
    """Review 12-14: anchored at (0, 0), a run push east from 0.5 held 1.3 s expecting 6.2 u, two looks at ``at``."""
    tracker = Tracker()
    tracker.anchor(0.0, (0.0, 0.0))
    tracker.push(0.5, wt.RUN, 90.0, 90.0, 6.2)
    tracker.lifted(1.8)
    return tracker, ridge(tracker, 1.8 + look1, at), ridge(tracker, 1.8 + look2, at)


class ReviewCases(unittest.TestCase):
    def test_the_along_ridge_allowance_covers_the_gate(self):
        # the character went 2.2 u, not 6.2: both looks 1.45 u past the estimate, which was 4 u off; error 5.45 u
        self.assertEqual((ws.GATE_U, ws.SETTLED_ALONG_U), (wt.CANDIDATE_GATE_U, ws.ESTIMATE_ERROR_U + ws.GATE_U))
        tracker, first, second = east()
        self.assertEqual((first, second), ("refused", "settled"))
        self.assertGreaterEqual(tracker.estimate(2.85).radius_u, 7.65 - 2.2)

    def test_the_allowance_belongs_to_that_fix_not_its_place(self):
        tracker, _, second = east(at=(6.2, 0.0))
        self.assertEqual(second, "settled")
        verdicts = [tracker.observe(Observation(t, (x, 0.0), True, 0.9, None)) for t, x in ((3.1, 7.3), (3.4, 6.2),
                                                                                             (3.7, 8.4))]
        self.assertEqual(verdicts, ["accepted", "accepted", "rejected"])  # 2.2 u from the real fix at 6.2

    def test_a_zoned_reading_is_no_real_fix(self):  # clause 8
        tracker, _, second = east(at=(6.2, 0.0))
        self.assertEqual(second, "settled")
        tracker.candidate_zone([(6.4, 0.0), (7.0, 0.0)])
        tracker.push(3.6, wt.RUN, 90.0)
        self.assertEqual(tracker.observe(Observation(3.8, (6.5, 0.0), False, 0.9, None)), "accepted")
        tracker.lifted(4.2)
        self.assertFalse(tracker.firm)  # a zoned fix is no real one: still no take-off (risk 1019)
        ridge(tracker, 4.4, (7.5, 0.0))
        self.assertEqual(ridge(tracker, 5.25, (7.5, 0.0)), "refused")

    def test_never_measured_from_a_zoned_fix(self):  # review round 2: clause 5's radius from the real fix
        tracker = Tracker()
        tracker.anchor(0.0, (0.0, 0.0))
        tracker.candidate_zone([(11.0, 0.0), (12.0, 0.0)])
        tracker.push(0.5, wt.RUN, 90.0)
        self.assertEqual(tracker.observe(Observation(3.5, (12.0, 0.0), False, 0.9, None)), "accepted")
        tracker.lifted(4.0)
        self.assertEqual([ridge(tracker, t, (13.0, 0.0)) for t in (4.2, 5.0)], ["refused", "refused"])

    def test_each_settled_fix_keeps_its_allowance(self):  # review round 2: two settlements, both kept
        tracker, _, second = east()
        self.assertEqual(second, "settled")
        tracker.push(3.6, wt.WALK, 270.0, 270.0, 2.0)
        self.assertEqual(tracker.observe(Observation(3.7, (2.2, 0.0), True, 0.9, None)), "accepted")
        tracker.lifted(4.3)
        self.assertEqual([ridge(tracker, t, (2.3, 0.0)) for t in (4.5, 5.35)], ["refused", "settled"])
        verdicts = [tracker.observe(Observation(t, (x, 0.0), True, 0.9, None)) for t, x in ((5.45, 2.2),
                                                                                             (5.55, 2.19),
                                                                                             (5.65, 2.18))]
        self.assertEqual(verdicts, ["accepted"] * 3)

    def test_one_look_fed_twice_is_not_two(self):  # clause 6
        tracker, lift = stepped()
        self.assertEqual([ridge(tracker, lift + LOOK2[0], LOOK2[1]) for _ in range(2)], ["refused", "refused"])

    def test_the_stale_deadline_counts_from_the_standing_candidate(self):  # I4 as now stated
        tracker, lift, _, _ = device_case()
        t = lift + LOOK2[0]
        self.assertEqual(tracker.estimate(t + wt.STALE_S - 0.1).state, wt.COASTING)
        self.assertEqual(tracker.estimate(t + wt.STALE_S).state, wt.LOST)

    def test_a_trusted_estimate_is_not_this_rules(self):  # clause 3 alone
        tracker, lift = stepped()
        self.assertEqual(tracker.observe(Observation(lift + 1.5, P19, True, 0.9, None)), "accepted")
        tracker.push(lift + 1.6, wt.WALK, 90.0, BEARING, 0.1)  # a nudge: radius under TRUST_RADIUS_U
        tracker.lifted(lift + 1.65)
        t1, t2 = lift + 1.65 + 0.9, lift + 1.65 + 1.05
        here = tracker.estimate(t2).position
        ridge(tracker, t1, here)
        self.assertEqual(tracker.estimate(t2).state, wt.TRUSTED)
        self.assertNotEqual(ridge(tracker, t2, here), "settled")

    def test_i1_alone_refuses(self):  # clause 7: the device case with the tracker's I1 saying no
        with mock.patch.object(Tracker, "_consistent", return_value=False):
            self.assertEqual(device_case()[2:], ("refused", "refused"))


SETTLE_MUTATIONS = {  # planted faults in walk_settle: each must fail a named test
    "no agreement": (Mutation("StandingLooks.vouch", "math.dist(last[1], here) <= AGREE_U", None), [
        ("Clauses", "test_two_looks_must_agree")]),
    "no radius bound": (Mutation("StandingLooks.vouch", "radius_u <= SETTLED_RADIUS_U", None), [
        ("Clauses", "test_two_blind_pushes_exceed_the_radius_bound")]),
    "no gate": (Mutation("StandingLooks.vouch", "off_u <= gate_u", None), [
        ("Clauses", "test_beyond_the_gate_refused")]),
    "no key": (Mutation("StandingLooks.vouch", "last[0] == key", None), [
        ("Clauses", "test_a_reading_between_the_looks_breaks_the_agreement")]),
    "three in a row": (Mutation("StandingLooks.vouch", "self.owed < SETTLED_RUN", None), [
        ("AfterAcceptance", "test_no_third_in_a_row")]),
    "one in a row": (Mutation("StandingLooks.vouch", "self.owed < SETTLED_RUN", "self.owed < 1"), [
        ("AfterAcceptance", "test_a_second_in_a_row_is_settled_with_both_allowances")]),
    "firm after a candidate": (Mutation("StandingLooks.vouch", "self.firm and (not vouched)", "self.firm"), [
        ("AfterAcceptance", "test_firm_only_after_a_real_fix")]),
    "never firm again": (Mutation("StandingLooks.fixed", "self.firm or not zoned", "self.firm"), [
        ("AfterAcceptance", "test_firm_only_after_a_real_fix")]),
    "a zoned fix makes it firm": (Mutation("StandingLooks.fixed", "self.firm or not zoned", "True"), [
        ("ReviewCases", "test_a_zoned_reading_is_no_real_fix")]),
    "a zoned fix is real": (Mutation("StandingLooks.fixed", "SETTLED_RUN if zoned else 0", "0"), [
        ("ReviewCases", "test_never_measured_from_a_zoned_fix"), ("ReviewCases", "test_a_zoned_reading_is_no_real_fix")]),
    "the allowance not carried": (Mutation("allowance", "before + SETTLED_ALONG_U", "SETTLED_ALONG_U"), [
        ("AfterAcceptance", "test_a_second_in_a_row_is_settled_with_both_allowances"),
        ("AfterAcceptance", "test_the_allowance_after_two_in_i1")]),
    "one look twice": (Mutation("StandingLooks.vouch", "last[2] < t", None), [
        ("ReviewCases", "test_one_look_fed_twice_is_not_two")]),
    "not coasting": (Mutation("StandingLooks.vouch", "coasting", None), [
        ("ReviewCases", "test_a_trusted_estimate_is_not_this_rules")]),
    "no I1": (Mutation("StandingLooks.vouch", "consistent", None), [("ReviewCases", "test_i1_alone_refuses")]),
}
TRACK_MUTATIONS = {  # planted faults in walk_track
    "one settled fix remembered": (Mutation("Tracker._slack", "self._loose.get(fix, 0.0)",
                                            "self._loose.get(fix, 0.0) if fix == max(self._loose, default=None) else 0.0"), [
        ("ReviewCases", "test_each_settled_fix_keeps_its_allowance")]),
    "allowance by place": (Mutation("Tracker._slack", "self._loose.get(fix, 0.0)",
                                    "{f[1:]: a for f, a in self._loose.items()}.get(fix[1:], 0.0)"), [
        ("ReviewCases", "test_the_allowance_belongs_to_that_fix_not_its_place")]),
    "the walker never asks": (Mutation("Walker._check_controls", "(jump if takeoff is None else takeoff) and (not "
                                                                 "self.pos.firm())", "False"), [
        ("AfterAcceptance", "test_the_seam_and_the_walker_ask_it")]),
    "every jump a take-off": (Mutation("Walker._check_controls", "jump if takeoff is None else takeoff", "jump"), [
        ("AfterAcceptance", "test_the_seam_and_the_walker_ask_it")]),
    "not one per lift": (Mutation("Tracker._candidate", "lift[0] > last[0]", None), [
        ("AfterAcceptance", "test_one_per_lift_standing")]),
    "the radius at the look": (Mutation(
        "Tracker._candidate", "FIX_NOISE_U + self.reach(last[0] - FIX_LAG_S, _settle_at(lift)) if settled else math.inf",
        "est.radius_u if settled else math.inf"), [
        ("Clauses", "test_the_radius_bound_is_taken_at_the_settling_not_at_the_look")]),
    "clause 5 counts the allowance": (Mutation(
        "Tracker._candidate", "FIX_NOISE_U + self.reach(last[0] - FIX_LAG_S, _settle_at(lift)) if settled else math.inf",
        "self._radius(_settle_at(lift)) if settled else math.inf"), [
        ("AfterAcceptance", "test_the_second_measures_the_reach_alone")]),
    "trusted by its age": (Mutation("Tracker.estimate", "self._fixes[-1] not in self._loose", None), [
        ("AfterAcceptance", "test_never_trusted_by_its_age_and_the_along_ridge_allowance_in_i1")]),
    "no along-ridge allowance": (Mutation(
        "Tracker._slack", "self._loose.get(fix, 0.0)", "0.0"), [("DeviceCase", "test_the_second_look_at_19_is_settled_the_first_refused")]),
    "no settled clause": (Mutation("Tracker._candidate", "_settled(self._push, lift, t)", "True"), [
        ("Clauses", "test_never_in_the_run_on_or_while_a_push_is_held")]),
}


class Structural(unittest.TestCase):
    def _bites(self, name, tests):
        for case, method in tests:
            result = unittest.TestResult()
            globals()[case](method).run(result)
            self.assertTrue(result.failures, f"{name}: {case}.{method} did not fail an assertion "
                                             f"({len(result.errors)} errors)")

    def test_each_planted_fault_fails_its_test(self):
        global wt, Tracker
        original = wt, Tracker
        try:
            for name, (mutation, tests) in SETTLE_MUTATIONS.items():
                mutant = load("walk_settle", "walk_settle_mutant", mutation)
                with mock.patch.multiple(wt, StandingLooks=mutant.StandingLooks, allowance=mutant.allowance):
                    self._bites(name, tests)
            for name, (mutation, tests) in TRACK_MUTATIONS.items():
                if mutation.where.startswith("Walker."):  # the walker's one question (move.py)
                    with mock.patch.dict(sys.modules, {"android.move": load("move", "move_mutant", mutation)}):
                        self._bites(name, tests)
                    continue
                wt = load("walk_track", "walk_track_mutant", mutation)
                Tracker = wt.Tracker
                self._bites(name, tests)
                wt, Tracker = original
        finally:
            wt, Tracker = original
            sys.modules.pop("walk_track_mutant", None)
            sys.modules.pop("walk_settle_mutant", None)
            sys.modules.pop("move_mutant", None)


if __name__ == "__main__":
    unittest.main()

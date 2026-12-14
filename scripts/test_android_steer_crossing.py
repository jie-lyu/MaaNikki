"""A named stretch crossed by one steered push (risk 1005): the hold's limit in android.gesture (STEER_MAX_S by default,
a passed one up to STEER_STRETCH_MAX_S, anything else refused before the down), the crossing's eligibility and computed
bound (walk_position.TrackedPosition.hold_for / take), the limit android.steer passes only for a longer push, and the
route data's stop point. Without a device: python/python.exe -B scripts/test_android_steer_crossing.py. The crossing's
ticks in the simulator are test_android_steer_tracked's (Crossing). Prints ASCII only."""
from __future__ import annotations

import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import gesture, steer, steer_tracked, walk_position as wp, walk_routes  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android.walk_track import COASTING, RUN, TRUSTED, Observation  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402

# a synthetic crossing: the stop point 4 u before the line's start, the line 8 u north, the goal beyond it
STOP, START, END, GOAL = (0.0, 4.0), (0.0, 0.0), (0.0, -8.0), (2.0, -20.0)
CROSSING = (STOP, START, END, GOAL)


def goal(point):
    return SimpleNamespace(x=point[0], y=point[1])


def position(at=STOP, t=10.0, crossings=(CROSSING,)):
    pos = wp.TrackedPosition(crossings)
    pos.anchor(at, t)
    return pos


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += s


class Job:
    job_id, status = 1, SimpleNamespace(succeeded=True, pending=False, running=False)


class Controller:
    def __init__(self):
        self.calls = []

    def post_touch_down(self, *args):
        self.calls.append(("down", args))
        return Job()

    def post_touch_move(self, *args):
        self.calls.append(("move", args))
        return Job()

    def post_touch_up(self, *args):
        self.calls.append(("up", args))
        return Job()


def hold(limit=None, at=(), clock=None):
    """perform_steered with a move after each of ``at`` seconds from the down: (result, the moves' answers, calls)."""
    clock, controller = clock or Clock(), Controller()

    def drive(move):
        answers, began = [], clock.now
        for s in at:
            clock.now = began + s
            answers.append(move((212, 499)))
        return answers
    with patch.object(gesture, "time", clock):
        result, answers = gesture.perform_steered(controller, drive, lambda: False, limit=limit)
    return result, answers, controller.calls


class Limit(unittest.TestCase):
    def test_the_default_limit_is_unchanged(self):
        self.assertEqual(gesture.STEER_MAX_S, 4.5)
        result, answers, _ = hold(None, (4.4, 4.6))
        self.assertEqual((result, answers), (gesture.OVERRUN, [True, None]))

    def test_a_passed_limit_moves_the_overrun_there(self):
        result, answers, calls = hold(5.1, (4.6, 5.0, 5.2))
        self.assertEqual((result, answers), (gesture.OVERRUN, [True, True, None]))
        self.assertEqual([kind for kind, _ in calls], ["down", "move", "move", "up"])
        self.assertEqual(hold(5.1, (4.6, 5.0))[:2], (gesture.DONE, [True, True]))

    def test_a_limit_outside_default_to_ceiling_is_refused_before_the_down(self):
        self.assertEqual(gesture.STEER_STRETCH_MAX_S, 6.0)
        for limit in (6.01, 4.49, 0.0, -1.0, math.nan, math.inf):
            with self.subTest(limit=limit):
                controller = Controller()
                with self.assertRaises(ValueError):
                    gesture.perform_steered(controller, lambda move: move((212, 499)), lambda: False, limit=limit)
                self.assertEqual(controller.calls, [])
        for limit in (4.5, 6.0):
            self.assertEqual(hold(limit, ())[0], gesture.DONE)

    def test_the_margins_hold_together(self):  # the walker's own bound always ends a push before the gesture's
        self.assertAlmostEqual(steer.HOLD_MARGIN_S, gesture.STEER_MAX_S - steer.PUSH_MAX_S)
        self.assertAlmostEqual(steer.CROSSING_MAX_S, gesture.STEER_STRETCH_MAX_S - steer.HOLD_MARGIN_S)
        self.assertEqual(wp.CROSSING_CAP_S, steer.CROSSING_MAX_S)


class Eligibility(unittest.TestCase):
    def test_a_push_from_the_stop_point_toward_the_goal_gets_the_computed_bound_once(self):
        pos = position()
        bound = pos.hold_for(STOP, goal(GOAL), 4.0)
        self.assertAlmostEqual(bound, (4.0 + 8.0) / wp.RUN_SLOWEST_U_S + wp.REANCHOR_WINDOW_S + 2 * wp.CROSSING_TICK_GAP_S)
        self.assertAlmostEqual(wp.REANCHOR_WINDOW_S, 0.35 + 0.2 + 1.0)
        self.assertIsNone(pos.take(STOP, END))  # another push: nothing (and the grant is gone)
        pos.hold_for(STOP, goal(GOAL), 4.0)
        crossing = pos.take(STOP, GOAL)
        self.assertEqual((crossing.start, crossing.end, crossing.goal), (START, END, GOAL))
        self.assertIsNone(pos.take(STOP, GOAL))  # once

    def test_no_other_push_gets_more_than_the_ordinary_bound(self):
        cases = {
            "another goal": (position(), STOP, END),
            "far from the stop point": (position(at=(0.0, 6.5)), (0.0, 6.5), GOAL),
            "on the line already": (position(at=(0.0, -0.5)), (0.0, -0.5), GOAL),
            "near a stop point, past the start": (position(at=(0.5, -0.5), crossings=(((0.0, 1.0), START, END, GOAL),)),
                                                  (0.5, -0.5), GOAL),
            "no crossing known": (position(crossings=()), STOP, GOAL),
        }
        for name, (pos, start, target) in cases.items():
            with self.subTest(name):
                self.assertEqual(pos.hold_for(start, goal(target), 4.0), 4.0)
                self.assertIsNone(pos.take(start, target))
        self.assertEqual(wp.LookPosition().hold_for(STOP, goal(GOAL), 4.0), 4.0)

    def test_not_from_an_estimate_that_is_not_trusted(self):
        pos = position()
        pos.tick(30.0, RUN, 0.0)  # 20 s later: stale (lost)
        self.assertNotEqual(pos.estimate(30.0).state, TRUSTED)
        self.assertEqual(pos.hold_for(STOP, goal(GOAL), 4.0), 4.0)
        pos = position()
        pos.stretch(START, END, 10.0)  # a stretch open: never a second crossing
        self.assertEqual(pos.hold_for(STOP, goal(GOAL), 4.0), 4.0)

    def test_the_distance_to_the_line_is_straight_not_along(self):  # review round 1
        start = (1.5, 4.0)  # 1.5 u beside the stop point
        bound = position(at=start).hold_for(start, goal(GOAL), 4.0)
        self.assertAlmostEqual(bound, (math.dist(start, START) + 8.0) / wp.RUN_SLOWEST_U_S + wp.REANCHOR_WINDOW_S
                               + 2 * wp.CROSSING_TICK_GAP_S)

    def test_the_bound_is_capped(self):
        far = wp.Crossing((0.0, 60.0), START, END, GOAL)
        self.assertEqual(far.bound((0.0, 60.0)), wp.CROSSING_CAP_S)

    def test_route_2s_crossing(self):
        (stop, start, end, passed), = walk_routes.STRETCHES["xinghai_crystal_2"]
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        goals = walk_routes.route_goals(load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2"))
        crossing = wp.Crossing(stop, start, (goals[end].x, goals[end].y), (goals[end + 1].x, goals[end + 1].y))
        self.assertEqual(stop, (859.1, 964.8))
        self.assertAlmostEqual(-crossing.along_across(stop)[0], 4.4, delta=0.1)
        bound = crossing.bound(stop)
        self.assertAlmostEqual(bound, 5.24, delta=0.05)  # (4.4 + 15.4) / 6.5 + 1.55 + 2 x 0.32 (risk 1020)
        self.assertLess(bound + steer.HOLD_MARGIN_S, gesture.STEER_STRETCH_MAX_S)
        for index in (*passed, end, end + 1):  # plain ground points: crossed by one push, the goal steerable
            self.assertFalse(goals[index].jump or goals[index].action or goals[index].edge_hop_u, index)


class Passing(unittest.TestCase):
    """steer.send_push asks the gesture for a limit only for a push longer than PUSH_MAX_S; steer.chain lets a push
    be longer only with a judge (pos=tracked), never past CROSSING_MAX_S."""

    def sent(self, max_s, judge=None, walker_max_s=None, target=(0.0, -9.0)):
        seen = []

        def steered(drive, **kwargs):
            seen.append(kwargs)
            return False, None
        rt = SimpleNamespace(steered=steered)
        with patch.object(steer, "ready", lambda *a: object()):
            if walker_max_s is None:
                steer.send_push(rt, None, (0.0, 0.0), target, 1.0, 0.0, 1e9, None,
                                steer.replace(steer.Params(), max_s=max_s))
            else:
                push = steer.chain(rt, None, lambda *a, **k: None, judge=judge)
                push(None, (0.0, 0.0), target, 1.0, 0.0, walker_max_s, 1e9)
        return seen[0]

    def test_an_ordinary_push_passes_no_limit(self):
        for max_s in (4.0, 3.2):
            self.assertNotIn("limit", self.sent(max_s))
            self.assertEqual(self.sent(max_s)["fields"]["max_s"], max_s)

    def test_only_the_granted_push_is_longer_and_only_by_its_own_bound(self):
        self.assertNotIn("limit", self.sent(None, walker_max_s=5.0))
        self.assertEqual(self.sent(None, walker_max_s=5.0)["fields"]["max_s"], steer.PUSH_MAX_S)
        self.assertNotIn("limit", self.sent(None, judge=lambda *a: None, walker_max_s=5.0))  # a judge without a grant
        pos = position(at=(0.0, 0.0), crossings=(((0.0, 0.0), (0.0, -2.0), (0.0, -17.0), (0.0, -20.0)),))
        judge = steer_tracked.judge_for(pos)
        self.assertNotIn("limit", self.sent(None, judge=judge, walker_max_s=5.0))  # nothing granted
        granted = pos.hold_for((0.0, 0.0), goal((0.0, -9.0)), 4.0)  # another target than the push's: not this push
        self.assertEqual(granted, 4.0)
        granted = pos.hold_for((0.0, 0.0), goal((0.0, -20.0)), 4.0)
        self.assertGreater(granted, 4.0)
        self.assertNotIn("limit", self.sent(None, judge=judge, walker_max_s=9.0))  # granted to the push toward -20 only
        self.assertEqual(self.sent(None, judge=judge, walker_max_s=9.0, target=(0.0, -20.0))["limit"],
                         granted + steer.HOLD_MARGIN_S)  # its own bound, not the cap
        self.assertNotIn("limit", self.sent(None, judge=judge, walker_max_s=4.0, target=(0.0, -20.0)))
        self.assertEqual(self.sent(math.nan)["fields"]["max_s"], steer.PUSH_MAX_S)  # follow-up review: a NaN is bounded
        self.assertNotIn("limit", self.sent(5.0))  # send_push alone, no judge: PUSH_MAX_S
        self.assertEqual(self.sent(5.0)["fields"]["max_s"], steer.PUSH_MAX_S)


# Each rule removed must make its tests fail (android_test_support.mutation: structural).
class Armed(unittest.TestCase):
    """Risk 1009: the crossing is one planned action, armed with the grant and entered when the estimate passes the
    line's start after no refused reading and a coast no longer than the stop point -> start (scripted ticks: a run at
    6.8 u/s north, minimap updates every 0.2 s, readings on the line untrusted, a 0.32 s tick gap as the text check's)."""

    GAP = [10.0 + 0.07 * k for k in range(1, 10)] + [10.95, 11.02]

    def run_ticks(self, ticks, crossing=CROSSING, at=STOP, far_at=None):
        pos = position(at=at, t=10.0, crossings=(crossing,))
        pos.hold_for(at, goal(crossing[3]), steer.PUSH_MAX_S)
        judge = steer_tracked.judge_for(pos)(at, crossing[3], 10.0, steer.Params())
        rows = []
        for now in ticks:
            y = at[1] - 6.8 * math.floor((now - 10.0) / 0.2 + 1e-9) * 0.2  # the last minimap update's position
            x = 6.0 if far_at is not None and abs(now - far_at) < 1e-9 else 0.0  # a trusted reading elsewhere
            tick = {}
            ended = judge.judge(SimpleNamespace(now=lambda: now), tick, Fix(x, y, 0.95, 0.0, 1.0, y >= 0.0), now, 0.0)
            rows.append((now, tick, ended if isinstance(ended, str) else None))
            if isinstance(ended, str):
                break
        return rows, pos

    def test_a_tick_gap_past_the_start_still_enters_the_stretch(self):
        rows, pos = self.run_ticks(self.GAP)
        named = [i for i, (_, tick, _) in enumerate(rows) if tick.get("stretch")][:1] or [len(rows) - 1]
        named = named[0]
        self.assertEqual(rows[named][0], 10.95)  # the first tick after the gap: the estimate coasting on the line
        self.assertEqual(rows[named - 1][1]["verdict"], "candidate")  # past the start, taken, not believed
        self.assertEqual(rows[named][1]["track"], COASTING)
        self.assertTrue(pos.tracker.stretching)
        self.assertTrue(all(ended is None for _, _, ended in rows))

    def test_a_refused_reading_since_the_last_believed_one_disarms(self):
        rows, pos = self.run_ticks(self.GAP, far_at=10.63)
        self.assertEqual(rows[-2][1]["verdict"], "refused")  # a candidate elsewhere: the tracker would not take it
        self.assertEqual((rows[-1][0], rows[-1][2], rows[-1][1].get("lost_why")), (10.95, "lost", "unnamed"))
        self.assertFalse(pos.tracker.stretching)
        self.assertEqual(rows[-1][1].get("unnamed_why", ""), "refused since the last believed reading")  # the record's

    def test_a_coast_longer_than_stop_to_start_disarms_even_trusted(self):
        short = ((0.0, 1.0), START, END, GOAL)  # 1.0 u from the stop point to the line's start
        rows, pos = self.run_ticks([10.07, 10.14, 10.21, 10.28, 10.6, 10.67], crossing=short, at=(0.0, 2.5))
        self.assertEqual((rows[-1][0], rows[-1][2], rows[-1][1].get("lost_why")), (10.6, "lost", "unnamed"))
        self.assertEqual(pos.estimate(10.6).state, TRUSTED)  # the old rule would have named it here
        self.assertRegex(rows[-1][1].get("unnamed_why", ""), r"^coasted \d+\.\d\d u$")
        self.assertFalse(pos.tracker.stretching)

    def test_arming_never_outlives_its_push(self):
        pos = position()
        pos.hold_for(STOP, goal(GOAL), 1.0)
        self.assertIsNotNone(pos.granted)
        pos.released(10.5)  # a lift before any push took the grant (the push never went out)
        judges = steer_tracked.judge_for(pos)
        self.assertEqual(judges.bound(STOP, GOAL, 1.0), 1.0)
        self.assertIsNone(judges(STOP, GOAL, 10.5, steer.Params()).crossing)

    def test_a_judge_kept_past_its_lift_never_enters(self):  # review round 1
        pos = position(t=10.0)
        pos.hold_for(STOP, goal(GOAL), 1.0)
        judge = steer_tracked.judge_for(pos)(STOP, GOAL, 10.0, steer.Params())
        self.assertIsNotNone(judge.crossing)
        pos.released(10.3)
        for k in range(1, 16):  # a later push (say) through the same judge: trusted readings coming onto the line
            now = 10.3 + 0.07 * k
            judge.judge(SimpleNamespace(now=lambda: now), {}, Fix(0.0, 4.0 - 6.8 * 0.07 * k, 0.95, 0.0, 1.0, True),
                        now, 0.0)
        self.assertLess(pos.estimate(now).position[1], -1.0)
        self.assertFalse(pos.tracker.stretching)

    def test_the_bookkeeping_an_anchor_clears_an_invalid_reading_refuses(self):
        pos = position(t=10.0)
        pos.tick(10.0, RUN, 0.0)
        self.assertEqual(pos.observe(None, Fix(6.0, 4.0, 0.95, 0.0, 1.0, True), 10.2), "rejected")
        self.assertTrue(pos.refused)
        pos.anchor((0.0, 2.0), 10.3)
        self.assertEqual((pos.believed, pos.refused), ((0.0, 2.0), False))
        self.assertEqual(pos.observe(None, Fix(0.0, 1.8, 0.95, math.nan, 1.0, True), 10.4), "invalid")
        self.assertTrue(pos.refused)


# risk 1020, device 12-14 (run 2): the readings past route 2's stretch end, untrusted, at their push times (s); the
# loop's next reading came 0.31 s after the last (a text check), after the old bound
PAST_END = ((3.688, 878.48, 956.42), (3.782, 878.48, 956.42), (3.837, 878.73, 956.62), (3.892, 878.73, 956.62),
            (3.946, 878.73, 956.62), (3.999, 879.27, 956.17), (4.084, 879.27, 956.17), (4.136, 880.27, 955.58),
            (4.188, 880.52, 955.92), (4.249, 880.52, 955.92), (4.303, 880.67, 955.67), (4.384, 880.67, 955.67),
            (4.439, 880.83, 955.58), (4.496, 880.83, 955.58), (4.553, 880.83, 955.58), (4.604, 881.52, 955.48))


class DeviceCrossing(unittest.TestCase):
    """Run 2's call sequence on route 2's crossing (risk 1020): the push from the device's start, the stretch named
    1.372 s in, the run past the end 0.91 s long at the last reading before a text check's gap."""

    def crossing(self):
        (stop, start, end, _passed), = walk_routes.STRETCHES["xinghai_crystal_2"]
        return wp.Crossing(stop, start, (876.6, 955.65), (889.3, 946.1))  # route 2's points 38 and 39

    def replay(self, crossing, origin):
        from android import walk_track as wt
        tracker = wt.Tracker()
        tracker.anchor(0.0, origin)
        tracker.push(0.0, RUN)
        ux, uy = (crossing.start[0] - origin[0], crossing.start[1] - origin[1])
        norm = math.hypot(ux, uy)
        for i in range(1, 14):  # still for 0.45 s, then toward the line's start at 6.5 u/s (the device's readings)
            t, d = i * 0.1, max(0.0, i * 0.1 - 0.45) * 6.5
            self.assertIn(tracker.observe(wt.Observation(t, (origin[0] + d * ux / norm, origin[1] + d * uy / norm))),
                          ("accepted", "repeated"))
        tracker.stretch(1.372, crossing.start, crossing.end)
        for t, x, y in PAST_END:
            self.assertEqual(tracker.observe(wt.Observation(t, (x, y), False)), "pending")
        return tracker

    def test_the_bound_leaves_room_for_the_reading_after_the_text_check(self):
        crossing, origin = self.crossing(), (858.38, 965.23)
        bound = crossing.bound(origin)
        last, gap = PAST_END[-1][0], 0.31
        self.assertGreater(last + gap, bound - 2 * wp.CROSSING_TICK_GAP_S)  # the old bound (4.717 s) ended first
        self.assertLess(last + gap, bound)
        tracker = self.replay(crossing, origin)
        self.assertTrue(tracker.stretching)  # the run 0.91 s long: no re-anchor yet (I3 wants 1.0 s)
        self.assertEqual(tracker.observe(Observation(last + gap, (883.61, 955.01), False)), "reanchored")
        self.assertFalse(tracker.stretching)

    def test_the_record_of_a_push_ended_on_the_stretch_carries_its_estimate(self):
        out = steer.Outcome("time")
        out.final = (863.13, 962.62)  # the last position judged: before the stretch
        out.ticks += [{"estimate": [863.13, 962.62]}, {"estimate": [876.55, 955.56], "stretch": True}, {"t": 4.916}]
        summary = steer.chain_summary(True, out)
        self.assertEqual((summary["final"], summary["stretch_final"]), ([863.13, 962.62], [876.55, 955.56]))
        out.ticks.insert(-1, {"estimate": [883.61, 955.01]})  # re-anchored: an ordinary tick last judged
        self.assertNotIn("stretch_final", steer.chain_summary(True, out))


H = "TrackedPosition.hold_for"
MUTATIONS = {
    "trusted estimate": ("walk_position", Mutation(H, "self.tracker.estimate(self.now).state != TRUSTED", "False"),
                         [("Eligibility", "test_not_from_an_estimate_that_is_not_trusted")]),
    "stretch open": ("walk_position", Mutation(H, "self.tracker.stretching", "False"),
                     [("Eligibility", "test_not_from_an_estimate_that_is_not_trusted")]),
    "its goal": ("walk_position", Mutation(H, "target == crossing.goal", "True"),
                 [("Eligibility", "test_no_other_push_gets_more_than_the_ordinary_bound")]),
    "near the stop": ("walk_position", Mutation(H, "_distance(start, crossing.stop) <= CROSSING_FROM_U", "True"),
                      [("Eligibility", "test_no_other_push_gets_more_than_the_ordinary_bound")]),
    "before the start": ("walk_position", Mutation(H, "crossing.along_across(start)[0] < 0.0", "True"),
                         [("Eligibility", "test_no_other_push_gets_more_than_the_ordinary_bound")]),
    "taken once": ("walk_position", Mutation("TrackedPosition.take", "granted, self.granted = self.granted, None",
                                             "granted = self.granted"),
                   [("Eligibility", "test_a_push_from_the_stop_point_toward_the_goal_gets_the_computed_bound_once")]),
    "no tick gaps": ("walk_position", Mutation("Crossing.bound", "2 * CROSSING_TICK_GAP_S", "0"),
                     [("DeviceCrossing", "test_the_bound_leaves_room_for_the_reading_after_the_text_check")]),
    "cap": ("walk_position", Mutation(
        "Crossing.bound", "min(CROSSING_CAP_S, path / RUN_SLOWEST_U_S + REANCHOR_WINDOW_S + 2 * CROSSING_TICK_GAP_S)",
        "path / RUN_SLOWEST_U_S + REANCHOR_WINDOW_S + 2 * CROSSING_TICK_GAP_S"),
            [("Eligibility", "test_the_bound_is_capped")]),
    "entered only when trusted (the old rule)": ("steer_tracked", Mutation(
        "TrackedJudge._name", "not self.pos.may_enter(self.crossing, t)", "estimate.state != TRUSTED"),
        [("Armed", "test_a_tick_gap_past_the_start_still_enters_the_stretch")]),
    "refusals ignored": ("walk_position", Mutation("TrackedPosition.may_enter", "not self.refused", "True"),
                         [("Armed", "test_a_refused_reading_since_the_last_believed_one_disarms")]),
    "a refusal never kept": ("walk_position", Mutation("TrackedPosition.observe", "self.refused = True", "pass"),
                             [("Armed", "test_a_refused_reading_since_the_last_believed_one_disarms")]),
    "any coast": ("walk_position", Mutation("TrackedPosition.may_enter", "_distance(estimate.position, self.believed) "
                                            "<= _distance(crossing.stop, crossing.start)", "True"),
                  [("Armed", "test_a_coast_longer_than_stop_to_start_disarms_even_trusted")]),
    "the believed reading never kept": ("walk_position", Mutation(
        "TrackedPosition.observe", "self.believed, self.refused = where, False", "pass"),
        [("Armed", "test_a_tick_gap_past_the_start_still_enters_the_stretch")]),
    "a kept judge enters after its lift": ("steer_tracked", Mutation("TrackedJudge._name", "self.pos.lifts != self.lifts",
                                                                       "False"),
                                          [("Armed", "test_a_judge_kept_past_its_lift_never_enters")]),
    "an anchor keeps the refusal": ("walk_position", Mutation("TrackedPosition.anchor", "self.believed, self.refused = "
                                                              "_point(here), False", "pass"),
                                    [("Armed", "test_the_bookkeeping_an_anchor_clears_an_invalid_reading_refuses")]),
    "an invalid reading no refusal": ("walk_position", Mutation(None, '("rejected", "rejected_again", "refused", '
                                                                '"invalid")', '("rejected", "rejected_again", "refused")'),
                                      [("Armed", "test_the_bookkeeping_an_anchor_clears_an_invalid_reading_refuses")]),
    "a grant outlives its lift": ("walk_position", Mutation("TrackedPosition.released", "self.granted = None", "pass"),
                                  [("Armed", "test_arming_never_outlives_its_push")]),
    "limit only when longer": ("steer", Mutation("send_push", "params.max_s > PUSH_MAX_S", "True"),
                               [("Passing", "test_an_ordinary_push_passes_no_limit")]),
    "send_push's own bound": ("steer", Mutation("send_push", "params = replace(params, max_s=min(_bound(judge, start, "
                                                "target, PUSH_MAX_S), params.max_s))", None),
                              [("Passing", "test_only_the_granted_push_is_longer_and_only_by_its_own_bound")]),
    "this push's grant": ("steer_tracked", Mutation("_Judges.bound", "granted is not None and granted[:2] == ((float("
                          "start[0]), float(start[1])), (float(target[0]), float(target[1])))", "granted is not None"),
                          [("Passing", "test_only_the_granted_push_is_longer_and_only_by_its_own_bound")]),
    "the unnamed reason recorded": ("steer_tracked", Mutation("TrackedJudge.judge", 'tick["unnamed_why"] = self.why', None),
                                    [("Armed", "test_a_refused_reading_since_the_last_believed_one_disarms")]),
    "gesture refusal": ("gesture", Mutation("perform_steered", "not STEER_MAX_S <= limit <= STEER_STRETCH_MAX_S",
                                            "False"),
                        [("Limit", "test_a_limit_outside_default_to_ceiling_is_refused_before_the_down")]),
    "gesture overrun at the limit": ("gesture", Mutation("_steer_move", "now - start > limit", "now - start > STEER_MAX_S"),
                                     [("Limit", "test_a_passed_limit_moves_the_overrun_there")]),
}


class Mutations(unittest.TestCase):
    def test_each_rule_is_needed(self):
        global gesture, steer, wp, steer_tracked
        saved = {"gesture": gesture, "steer": steer, "walk_position": wp, "steer_tracked": steer_tracked}
        try:
            for name, (file, mutation, tests) in MUTATIONS.items():
                mutant = load(file, f"{file}_mutant", mutation)
                gesture, steer, wp, steer_tracked = (mutant if file == key else saved[key] for key in (
                    "gesture", "steer", "walk_position", "steer_tracked"))
                for case, method in tests:
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertTrue(result.failures, f"{name}: {case}.{method} did not fail an assertion without the "
                                                     f"rule ({len(result.errors)} errors)")  # review round 1 (risk 1009)
                sys.modules.pop(f"{file}_mutant", None)
        finally:
            gesture, steer, wp, steer_tracked = (saved[k] for k in ("gesture", "steer", "walk_position", "steer_tracked"))


if __name__ == "__main__":
    unittest.main()

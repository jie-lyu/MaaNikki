"""The bounded resume after transient walker stops (orchestrator 2026-12-10, decision 2): android.route_resume with
scripted walk results, fake frames and fixes (no recognizer), and the walker's transient classes."""
from __future__ import annotations

from pathlib import Path
import math
import sys
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from android import move, route_resume  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android.move import Goal, WalkResult  # noqa: E402
from android_test_support import hud  # noqa: E402


def setUpModule():
    hud.pixel_free_frames()  # the simulated walks' frames carry no pixels (android_test_support.walk)


ROUTE = [Goal(0, 0), Goal(0, -3), Goal(0, -6), Goal(0, -9), Goal(0, -22, jump=True, jump_mode="float"),
         Goal(0, -25), Goal(0, -28)]


class Io:
    def __init__(self, kinds=None):
        self.kinds = list(kinds or [])
        self.logs, self.pauses, self.stop = [], 0, False

    def stopped(self):
        return self.stop

    def observe(self):
        kind = self.kinds.pop(0) if self.kinds else "hud"
        return move.Observation(object(), kind, 0.0, "原因" if kind != "hud" else "")

    def pause(self, seconds):
        self.pauses += 1
        clock.t += seconds
        return True

    def log(self, text, detail=False):
        self.logs.append(text)


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


clock = Clock()


class Reader:
    def __init__(self, fixes):
        self.fixes, self.hints = list(fixes), []

    def present(self, frame):
        return True

    def fix(self, frame, hint, radius):
        self.hints.append(tuple(hint))
        x, y, *rest = self.fixes.pop(0)
        return SimpleNamespace(x=x, y=y, reliable=rest[0] if rest else True, ridge=None)


class Walkers:
    """Walker stand-ins returning scripted results; every call recorded as (first goal, count, hint, start radius)."""

    def __init__(self, results):
        self.results, self.calls = list(results), []

    def __call__(self):
        return self

    def walk(self, goals, hint, timeout, *, start_radius=None):
        self.calls.append(((goals[0].x, goals[0].y, goals[0].jump), len(goals), tuple(hint), start_radius))
        return self.results.pop(0)


def stop(transient="pickup", goal=2, position=(0.2, -4.0), floated=(), flight=None, outcome="screen"):
    return WalkResult(outcome, "停", position=position, transient=transient, goal=goal, floated=floated, flight=flight)


ARRIVED = WalkResult("arrived", "到", position=(0, -28))


def run(results, fixes, kinds=None, **options):
    walkers = Walkers(results)
    io = Io(kinds)
    clock.t = 0.0
    walked = route_resume.walk(io, Reader(fixes), ROUTE, (0, 0), 900, start_radius=3.0, map_id="starsea",
                               clock=clock, walker_factory=walkers, **options)
    return walked, walkers, io


class ResumeTests(unittest.TestCase):
    def test_a_transient_stop_resumes_from_the_nearest_point_ahead(self):
        walked, walkers, io = run([stop(goal=2, position=(0.2, -4.0)), ARRIVED], [(0.3, -4.1)])
        self.assertTrue(walked.ok)
        self.assertEqual(len(walked.resumes), 1)
        self.assertEqual(walked.resumes[0]["point"], 2)
        first, count, hint, radius = walkers.calls[1]
        self.assertEqual((first, count, hint), ((0, -6, False), 5, (0.3, -4.1)))
        self.assertAlmostEqual(radius, (0.3 ** 2 + 1.9 ** 2) ** 0.5 + route_resume.RESUME_START_SLACK_U, places=3)
        self.assertIn("接着走", route_resume.report(walked))

    def test_final_stops_are_never_resumed(self):
        for result in (stop(transient=""), stop(outcome="stopped", transient=""), stop(outcome="blocked", transient="")):
            walked, walkers, _io = run([result], [])
            with self.subTest(outcome=result.outcome):
                self.assertEqual((len(walkers.calls), walked.resumes), (1, []))

    def test_at_most_five_resumes(self):
        results = [stop(goal=2, position=(0, -4))] + [stop(goal=0, position=(0, -4))] * 6
        walked, walkers, _io = run(results, [(0, -4)] * 6)
        self.assertEqual(len(walked.resumes), 5)
        self.assertEqual(len(walkers.calls), 6)
        self.assertIn(str(route_resume.RESUMES_MAX), walked.refusal)
        self.assertFalse(walked.ok)

    def test_stale_stops_have_their_own_bound_of_eight(self):
        # risk 542: a decision expired three times sent nothing; at most 8 such resumes, not counted in the five
        stale = stop(transient="stale", goal=0, position=(0, -4))
        results = [stop(goal=2, position=(0, -4))] + [stale] * 8 + [stop(goal=0, position=(0, -4))] * 4 + [ARRIVED]
        walked, walkers, _io = run(results, [(0, -4)] * 13)
        self.assertTrue(walked.ok, walked.refusal)
        self.assertEqual(route_resume.resume_counts(walked.resumes), (8, 5))
        text = route_resume.report(walked)
        self.assertIn("途中自动接着走了 13 次", text)
        self.assertIn("其中判断用时太长的 8 次（上限 8 次），其他的 5 次（上限 5 次）。", text)
        walked, walkers, _io = run([stale] * 10, [(0, -4)] * 10)
        self.assertEqual((route_resume.resume_counts(walked.resumes), len(walkers.calls)), ((8, 0), 9))
        self.assertIn("判断用时太长", walked.refusal)
        self.assertIn(str(route_resume.STALE_RESUMES_MAX), walked.refusal)
        self.assertFalse(walked.ok)
        # the five others run out with stale ones left: the sixth other stop is final
        results = [stale] * 3 + [stop(goal=0, position=(0, -4))] * 6
        walked, walkers, _io = run(results, [(0, -4)] * 9)
        self.assertEqual(route_resume.resume_counts(walked.resumes), (3, 5))
        self.assertIn(str(route_resume.RESUMES_MAX), walked.refusal)
        self.assertNotIn("判断用时太长已经", walked.refusal)
        walked, walkers, _io = run([stop(goal=0, position=(0, -4))] * 5 + [stale, ARRIVED], [(0, -4)] * 6)
        self.assertTrue(walked.ok, walked.refusal)  # a stale stop after the five others is still resumed
        self.assertEqual(route_resume.resume_counts(walked.resumes), (1, 5))
        self.assertEqual((route_resume.STALE_CLASS, route_resume.STALE_RESUMES_MAX, route_resume.RESUMES_MAX),
                         ("stale", 8, 5))
        self.assertIn(route_resume.STALE_CLASS, move.TRANSIENT_STOPS)

    def test_waits_up_to_10_s_for_a_clean_hud_and_never_through_another_screen(self):
        waits = int(10.0 / route_resume.POLL_S)
        walked, walkers, io = run([stop(), ARRIVED], [(0.2, -4.0)], kinds=[move.TRANSITION] * (waits - 2))
        self.assertTrue(walked.ok)
        walked, walkers, io = run([stop(), ARRIVED], [(0.2, -4.0)], kinds=[move.TRANSITION] * (waits + 2))
        self.assertEqual((len(walkers.calls), walked.ok), (1, False))
        self.assertIn("秒内没有等到", walked.refusal)
        walked, walkers, _io = run([stop(), ARRIVED], [(0.2, -4.0)], kinds=[move.TRANSITION, "other"])
        self.assertEqual(len(walkers.calls), 1)
        self.assertIn("不是大世界", walked.refusal)

    def test_the_fix_must_be_confident_and_where_the_walk_stopped(self):
        walked, walkers, _io = run([stop(), ARRIVED], [(0.2, -4.0, False)])
        self.assertEqual(len(walkers.calls), 1)
        walked, walkers, _io = run([stop(position=(0.2, -4.0)), ARRIVED], [(0.2, -4.0 - move.REFIX_SHIFT_U - 0.2)])
        self.assertEqual(len(walkers.calls), 1)
        self.assertIn("位置变了", walked.refusal)

    def test_more_than_3_units_off_the_route_stops(self):
        walked, walkers, _io = run([stop(position=(3.4, -4.0)), ARRIVED], [(3.4, -4.0)])
        self.assertEqual(len(walkers.calls), 1)
        self.assertIn("离路线超过", walked.refusal)
        walked, walkers, _io = run([stop(position=(2.9, -4.0)), ARRIVED], [(2.9, -4.0)])
        self.assertEqual(len(walkers.calls), 2)

    def test_never_backwards_past_the_goal_it_was_heading_for(self):
        # the character back by point 1 while the walk was heading for point 4: nothing behind point 4 is chosen
        walked, walkers, _io = run([stop(goal=4, position=(0, -3)), ARRIVED], [(0, -3)])
        self.assertEqual(len(walkers.calls), 1)

    def test_an_unflown_float_is_taken_from_its_take_off_point_only(self):
        walked, walkers, _io = run([stop(goal=4, position=(0.5, -9.5)), ARRIVED], [(0.5, -9.5)])
        self.assertEqual(walkers.calls[1][0], (0, -9, False))  # from the take-off point, the float point after it
        walked, walkers, _io = run([stop(goal=4, position=(0.5, -13.0)), ARRIVED], [(0.5, -13.0)])
        self.assertEqual(len(walkers.calls), 1)  # by the float's line but not at its take-off point
        self.assertIn("起跳点", walked.refusal)

    def test_an_unrecognised_landing_needs_the_far_side_within_the_band(self):
        flight = {"index": 4, "takeoff": [0, -9], "bearing": 0.0, "predicted": 13.0}
        landed = stop(transient="landing", goal=4, position=(0, -9), floated=(4,), flight=flight)
        walked, walkers, _io = run([landed, ARRIVED], [(0.4, -21.5)])
        self.assertEqual(walkers.calls[1][0], (0, -22, False))  # the float point walked to as a plain point
        self.assertEqual(walked.resumes[0]["class"], "landing")
        for fix in ((0, -10), (0, -9 - 13 - 3.0), (3.2, -22)):  # short, too far, sideways
            walked, walkers, _io = run([landed, ARRIVED], [fix])
            with self.subTest(fix=fix):
                self.assertEqual(len(walkers.calls), 1)
                self.assertIn("落地", walked.refusal)

    def test_the_short_steps_of_a_float_point_carry_over_a_resume(self):
        # risk 563 (GPT l137 round 1): a walk resumed from the same take-off point goes on with that float point's
        # budget of short steps (Walker._nudges, by each walker's own goal index), never a new one
        seen = []

        class Spending(Walkers):
            def walk(self, goals, hint, timeout, *, start_radius=None):
                budget = getattr(self, "_nudges", {})
                at = next(i for i, goal in enumerate(goals) if goal.jump)
                seen.append((budget.get(at, 0), budget.get(at - 1, 0)))
                if len(seen) == 1:
                    budget[at] = 2  # both short steps used before the stop
                return super().walk(goals, hint, timeout, start_radius=start_radius)
        walkers = Spending([stop(goal=4, position=(0.5, -9.5)), ARRIVED])
        clock.t = 0.0
        walked = route_resume.walk(Io(), Reader([(0.5, -9.5)]), ROUTE, (0, 0), 900, start_radius=3.0,
                                   map_id="starsea", clock=clock, walker_factory=walkers)
        self.assertTrue(walked.ok)
        self.assertEqual(walkers.calls[1][0], (0, -9, False))  # resumed from the take-off point
        self.assertEqual(seen, [(0, 0), (2, 0)])  # the float point (route point 4) is index 1 of the second walk

    def test_a_flown_float_is_never_flown_again_after_a_later_stop(self):
        later = stop(goal=4, position=(0.3, -21.0), floated=(4,))
        walked, walkers, _io = run([later, ARRIVED], [(0.3, -21.0)])
        self.assertEqual(walkers.calls[1][0], (0, -22, False))

    def test_offsets_add_up_over_two_resumes(self):
        first = stop(goal=2, position=(0, -4.5))
        second = stop(goal=2, position=(0, -21.5), floated=(2,))  # relative to the second walk (points 2..6)
        walked, walkers, _io = run([first, second, ARRIVED], [(0, -4.5), (0, -21.5)])
        self.assertEqual([entry["point"] for entry in walked.resumes], [2, 4])
        self.assertEqual(walkers.calls[2][0], (0, -22, False))  # point 4 flown in the second walk: plain

    def test_a_user_stop_during_the_wait_ends_without_a_resume(self):
        walkers = Walkers([stop(), ARRIVED])
        io = Io([move.TRANSITION] * 3)
        io.pause = lambda seconds: setattr(io, "stop", True) or True
        walked = route_resume.walk(io, Reader([]), ROUTE, (0, 0), 900, clock=clock, walker_factory=walkers)
        self.assertEqual((len(walkers.calls), walked.resumes), (1, []))


    def test_the_late_reassertions_of_the_routes_walks_are_its_summary(self):
        # risk 516: every re-assertion whose call returned past its window, in this route's walks only
        from android import gesture
        gesture.LATE_REASSERTS.append({"step": 9, "earlier": True})  # before this route: not its own

        class Late(Walkers):
            def walk(self, goals, hint, timeout, *, start_radius=None):
                gesture.LATE_REASSERTS.append({"step": len(self.calls) + 9, "late_reassert": True})
                return super().walk(goals, hint, timeout, start_radius=start_radius)
        walkers = Late([stop(goal=2, position=(0.2, -4.0)), ARRIVED])
        clock.t = 0.0
        walked = route_resume.walk(Io(None), Reader([(0.3, -4.1)]), ROUTE, (0, 0), 900, start_radius=3.0,
                                   map_id="starsea", clock=clock, walker_factory=walkers)
        self.assertTrue(walked.ok)
        self.assertEqual([entry["step"] for entry in walked.late_reasserts], [9, 10])

class WalkerClassTests(unittest.TestCase):
    """The walker marks only waits that ran out as transient (the real Walker on android_test_support.walk's fakes)."""

    def test_transient_classes_are_named_and_unknown_ones_refused(self):
        self.assertEqual(set(move.TRANSIENT_STOPS), {"pickup", "tree_notice", "landing", "hud_wait", "text", "stale"})
        from android_test_support.walk import World, walker
        walk, _io = walker(World((0, 0), yaw=0.0))
        with self.assertRaises(ValueError):
            walk._fail("screen", "x", None, transient="dialogue")

    def test_a_hud_wait_that_ran_out_is_transient_and_another_screen_is_not(self):
        from android_test_support.walk import World, walker
        hidden = (move.TRANSITION, move.HUD_HIDDEN)
        walk, _io = walker(World((0, 0), yaw=0.0), kinds=["hud"] * 4 + [hidden] * 30)
        result = walk.walk([Goal(0, -30)], (0, 0), 120)
        self.assertEqual((result.outcome, result.transient, result.goal), ("screen", "hud_wait", 0))
        walk, _io = walker(World((0, 0), yaw=0.0), kinds=["hud"] * 4 + [("other", "对话")])
        result = walk.walk([Goal(0, -30)], (0, 0), 120)
        self.assertEqual((result.outcome, result.transient), ("screen", ""))


class FloatClassTests(unittest.TestCase):
    """Item 3 (12-10): every landed float's class, in route numbering across resumes, in the report and in the
    account's local record."""

    class Classing(Walkers):
        def __init__(self, results, classes):
            super().__init__(results)
            self.scripted = list(classes)

        def walk(self, goals, hint, timeout, *, start_radius=None):
            self.float_classes = self.scripted.pop(0)  # the walker's own (its goals' numbering)
            return super().walk(goals, hint, timeout, start_radius=start_radius)

    def entry(self, point, kind):
        return {"point": point, "class": kind, "along_pct": 100.0, "hold": 2.5, "air_frames": 2, "last_air_s": 1.9}

    def test_classes_across_resumes_in_route_numbering_and_the_report(self):
        walkers = self.Classing([stop(goal=5, position=(0.1, -24.0), floated=(4,)), ARRIVED],
                                [[self.entry(4, "normal")], [self.entry(0, "long")]])
        clock.t = 0.0
        walked = route_resume.walk(Io(), Reader([(0.1, -24.1)]), ROUTE, (0, 0), 900, start_radius=3.0,
                                   map_id="starsea", clock=clock, walker_factory=walkers, numbered_from=10)
        self.assertTrue(walked.ok)
        resumed_at = walked.resumes[0]["point"] - 10
        self.assertEqual([(e["point"], e["class"]) for e in walked.float_classes],
                         [(14, "normal"), (10 + resumed_at, "long")])
        text = route_resume.report(walked)
        self.assertTrue(text.startswith("漂浮 2 次：正常 1、短 0、长 1。"), text)
        self.assertIn("途中自动接着走了 1 次", text)
        self.assertIn("其中判断用时太长的 0 次（上限 8 次），其他的 1 次（上限 5 次）。", text)
        self.assertEqual(route_resume.class_summary([]), "")
        self.assertEqual(route_resume.class_summary([self.entry(1, "normal"), self.entry(2, "very_short")]),
                         "漂浮 2 次：正常 1、短 0、长 0、很短 1。")  # risk 544: named only when it happened

    def test_a_walker_without_classes_and_a_final_stop(self):
        walked, _walkers, _io = run([stop(transient="", goal=2)], [])
        self.assertEqual(walked.float_classes, [])
        self.assertEqual(route_resume.report(walked), "")

    def test_the_record_appends_per_account_and_keeps_the_newest(self):
        import json
        import tempfile
        from datetime import datetime, timezone
        from android.account import record_path
        from android.account import KEY_HEX
        key = "a" * KEY_HEX
        when = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(route_resume.record_classes(root, key, "xinghai_crystal_1", [], now=when), 0)
            path = record_path(root, key, route_resume.CLASS_RECORD)
            self.assertFalse(path.exists())
            route_resume.record_classes(root, key, "xinghai_crystal_1", [self.entry(7, "normal")], now=when)
            route_resume.record_classes(root, key, "xinghai_crystal_2", [self.entry(12, "short")], now=when)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((data["account"], data["scope"]), (key, "android_game_account"))
            self.assertEqual([(f["route"], f["point"], f["class"]) for f in data["flights"]],
                             [("xinghai_crystal_1", 7, "normal"), ("xinghai_crystal_2", 12, "short")])
            with patch.object(route_resume, "CLASS_RECORD_MAX", 2):
                route_resume.record_classes(root, key, "xinghai_crystal_3", [self.entry(1, "long")], now=when)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual([f["class"] for f in data["flights"]], ["short", "long"])
            data["account"] = "b" * KEY_HEX  # another account's file in this place: started again, never mixed
            path.write_text(json.dumps(data), encoding="utf-8")
            route_resume.record_classes(root, key, "xinghai_crystal_3", [self.entry(2, "normal")], now=when)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(([f["point"] for f in data["flights"]], data["account"]), ([2], key))
            path.write_text("{broken", encoding="utf-8")
            route_resume.record_classes(root, key, "xinghai_crystal_3", [self.entry(3, "normal")], now=when)
            self.assertEqual([f["point"] for f in json.loads(path.read_text(encoding="utf-8"))["flights"]], [3])
            with self.assertRaises(ValueError):
                route_resume.record_classes(root, "../x", "xinghai_crystal_3", [self.entry(3, "normal")], now=when)


class StuckReportTests(unittest.TestCase):
    """A stuck stop at a take-off point (move.STUCK_STALLS, risk 529): final, its place in the report, and the
    arrival segment handed to every walker (the route point before its first goal)."""

    class Recording(Walkers):
        def walk(self, goals, hint, timeout, *, start_radius=None):
            self.arrivals = getattr(self, "arrivals", []) + [getattr(self, "arrival_from", "unset")]
            return super().walk(goals, hint, timeout, start_radius=start_radius)

    def test_the_stuck_stop_is_final_and_reported_with_its_place(self):
        stuck = WalkResult("blocked", f"{move.STUCK_STOP}（往回试探 2 次、原地跳 1 次都没有移动），已停止。",
                           position=(0.4, -9.1), goal=4)
        walked, walkers, io = run([stuck], [], numbered_from=10)
        self.assertEqual((walked.resumes, len(walkers.calls)), ([], 1))
        self.assertEqual(walked.stuck, {"point": 13, "position": (0.4, -9.1)})
        self.assertEqual(route_resume.report(walked), "卡住的地方：第 13 个点（漂浮的起跳点）附近，坐标 (0.4, -9.1)。")
        turned = WalkResult("blocked", f"{move.STUCK_TURN_STOP}（120 度，超过 60 度），已停止。", position=None, goal=4)
        walked, walkers, io = run([turned], [])
        self.assertEqual(walked.stuck, {"point": 3, "position": None})
        self.assertEqual(route_resume.report(walked), "卡住的地方：第 3 个点（漂浮的起跳点）附近。")
        other = WalkResult("blocked", "连续 3 步几乎没有移动（可能被挡住了），已停止。", position=(0, -9), goal=4)
        walked, walkers, io = run([other], [])
        self.assertIsNone(walked.stuck)
        self.assertEqual(route_resume.report(walked), "")

    def test_every_walker_gets_the_point_before_its_first_goal(self):
        walkers = self.Recording([stop(goal=2, position=(0.2, -4.0)), ARRIVED])
        clock.t = 0.0
        before = Goal(0, 3)
        route_resume.walk(Io(), Reader([(0.3, -4.1)]), ROUTE, (0, 0), 900, start_radius=3.0, map_id="starsea",
                          clock=clock, walker_factory=walkers, before=before)
        self.assertEqual(walkers.arrivals, [before, ROUTE[1]])  # resumed from point 2: arrived from point 1
        walkers = self.Recording([ARRIVED])
        route_resume.walk(Io(), Reader([]), ROUTE, (0, 0), 900, clock=clock, walker_factory=walkers)
        self.assertEqual(walkers.arrivals, [None])


class RoutePointTests(unittest.TestCase):
    """The resume log's route point numbers (perception handover item 1): a resume at the same place through
    TrackedPosition's goals (crystal_walk.tracked: the ridge stretch's stop point in place of 37-38, a stop point before
    43) and through LookPosition's (the route's own points) names and starts from the same route point; a stop point
    is named "after N"."""

    @classmethod
    def setUpClass(cls):
        from navigation.models import load_route
        from android import crystal_walk
        from android.paths import RESOURCE_ROOT
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2")
        cls.look = crystal_walk.goals_for(route, 49, 0)
        cls.tracked = crystal_walk.tracked(SimpleNamespace(), None, route, cls.look, 0, 49)[0]

    def resumed(self, goals, here, heading, classes=()):
        """One transient stop at ``here`` heading for goal ``heading`` of ``goals``, then the resumed walk arrives
        (landing ``classes``: its float_classes entries, walk-relative)."""
        walkers = Walkers([stop(goal=heading, position=here), ARRIVED])
        walkers.float_classes = []
        results = walkers.results

        def walk(goals_, hint, timeout, *, start_radius=None):
            walkers.float_classes = [dict(entry) for entry in classes] if len(walkers.calls) else []
            walkers.calls.append((goals_[0].x, goals_[0].y))
            return results.pop(0)
        walkers.walk = walk
        io = Io()
        clock.t = 0.0
        walked = route_resume.walk(io, Reader([here]), goals, (goals[0].x, goals[0].y), 900, start_radius=3.0,
                                   map_id="starsea", clock=clock, walker_factory=walkers)
        return walked, walkers.calls[1], [line for line in io.logs if "接着走" in line]

    def index(self, goals, number, after=False):
        return next(i for i, goal in enumerate(goals) if goal.number == number and goal.after == after)

    def test_tracked_and_look_goals_name_and_start_from_the_same_route_point(self):
        between = lambda a, b, t: (a.x + t * (b.x - a.x), a.y + t * (b.y - a.y))  # noqa: E731
        look, tracked = self.look, self.tracked
        for number, t, shifted in ((40, 0.5, True), (42, 0.3, True), (43, 0.8, False)):
            here = between(tracked[self.index(tracked, 42, True)], look[43], t) if number == 43 else between(
                look[number - 1], look[number], t)
            heading = self.index(tracked, number)
            self.assertEqual(heading != number, shifted)  # past the ridge stretch the goal index is not the point
            seen = [self.resumed(goals, here, at, classes=[{"point": 1, "class": "normal"}])
                    for goals, at in ((look, number), (tracked, heading))]
            (by_look, start_look, said_look), (by_tracked, start_tracked, said_tracked) = seen
            self.assertEqual(by_look.resumes[0]["point"], number)
            self.assertEqual(by_tracked.resumes[0]["point"], number)
            self.assertNotIn("after", by_tracked.resumes[0])
            self.assertEqual(start_tracked, start_look)  # the same route point walked to first
            self.assertEqual(said_tracked, said_look)
            self.assertIn(f"从第 {number} 个点继续", said_look[0])
            if number != 42:  # the goal after 42 differs (the stop point), the floats' entries are fake
                self.assertEqual(by_tracked.float_classes, by_look.float_classes)
                self.assertEqual(by_tracked.float_classes[0]["point"], number + 1)
            self.assertEqual(route_resume.report(by_tracked), route_resume.report(by_look))

    def test_a_stop_point_is_named_after_its_point(self):
        tracked = self.tracked
        stop = self.index(tracked, 42, True)
        here = ((tracked[stop - 1].x + tracked[stop].x) / 2, (tracked[stop - 1].y + tracked[stop].y) / 2)
        walked, start, said = self.resumed(tracked, here, stop)
        self.assertEqual({k: walked.resumes[0][k] for k in ("point", "after")}, {"point": 42, "after": True})
        self.assertEqual(start, (tracked[stop].x, tracked[stop].y))
        self.assertIn("从第 42 个点之后的停靠点继续", said[0])
        self.assertIn("（第 42 个点之后的停靠点）", route_resume.report(walked))
        ridge = self.index(tracked, 36, True)  # the ridge stretch's stop point, then 39
        self.assertEqual([(g.number, g.after) for g in tracked[ridge - 1:ridge + 2]], [(36, False), (36, True),
                                                                                       (39, False)])

    def test_the_walkers_get_the_goals_as_given_and_a_cut_is_numbered(self):  # review round 1
        given = []
        walkers = Walkers([stop(goal=10, position=(self.look[40].x, self.look[40].y)), ARRIVED])
        own = walkers.walk
        walkers.walk = lambda goals_, *a, **k: (given.append(list(goals_)), own(goals_, *a, **k))[1]
        plain = [replace(goal, number=None) for goal in self.look[30:46]]  # route_goals' (the product's): unnumbered
        route_resume.walk(Io(), Reader([(self.look[40].x, self.look[40].y)]), plain, (plain[0].x, plain[0].y), 900,
                          start_radius=3.0, clock=clock, numbered_from=30, walker_factory=walkers)
        self.assertEqual([[g.number for g in goals] for goals in given], [[None] * 16, [None] * 6])  # texts as before
        from navigation.models import load_route
        from android import crystal_walk
        from android.paths import RESOURCE_ROOT
        cut = crystal_walk.goals_for(load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2"), 44, 40)
        self.assertEqual([g.number for g in cut], [40, 41, 42, 43, 44])

    def test_a_stuck_stop_names_the_route_point_past_the_stretch(self):
        heading = self.index(self.tracked, 40)
        walked = route_resume.walk(Io(), Reader([]), self.tracked, (0, 0), 900, start_radius=3.0, clock=clock,
                                   walker_factory=Walkers([WalkResult("blocked", move.STUCK_STOP + "，已停止",
                                                                      position=(1.0, 2.0), goal=heading)]))
        self.assertEqual(walked.stuck, {"point": 39, "position": (1.0, 2.0)})  # the take-off: 39, not the index 38
        self.assertIn("第 39 个点（漂浮的起跳点）", route_resume.report(walked))

    def test_unnumbered_goals_are_numbered_from_the_cut(self):
        walked, _, said = self.resumed([replace(goal, number=None) for goal in self.look[30:46]],
                                       ((self.look[40].x + self.look[39].x) / 2, (self.look[40].y + self.look[39].y) / 2),
                                       10)
        self.assertEqual(walked.resumes[0]["point"], 10)  # numbered_from 0: the cut's own index
        walked = route_resume.walk(Io(), Reader([(self.look[40].x, self.look[40].y)]),
                                   [replace(goal, number=None) for goal in self.look[30:46]],
                                   (self.look[30].x, self.look[30].y), 900, start_radius=3.0, clock=clock,
                                   numbered_from=30, walker_factory=Walkers([stop(goal=10, position=(
                                       self.look[40].x, self.look[40].y)), ARRIVED]))
        self.assertEqual(walked.resumes[0]["point"], 40)


class FixReader:
    """Returns the given readings (minimap.Fix or None) in order."""

    def __init__(self, fixes):
        self.fixes = list(fixes)

    def present(self, frame):
        return True

    def fix(self, frame, hint, radius):
        return self.fixes.pop(0)


def ridge_reading(candidate=(0.2, -4.0, 0.95), score=0.9):
    """A reading clean_fix refuses for its ridge alone (risk 501): trusted position, ridge found, not reliable."""
    return Fix(0.0, -4.6, score, 10.0, 1.0, False, "luma", ridge=(10.0, 2.0, 0.0), ridge_candidate=candidate)


def decided_fix(x=0.0, y=-4.0, score=0.95, method=move.RIDGE_METHOD, reliable=True):
    return Fix(x, y, score, 10.0, 1.0, reliable, method)


def stale_stop(decided):
    return replace(stop(transient="stale", goal=2, position=(0.0, -4.0)), decided_fix=decided)


class StaleRidgeTests(unittest.TestCase):
    """Risk 546: after a stale stop, a ridge reading agreeing with the stop's last decision fix is accepted."""

    def walk(self, result, reading):
        walkers = Walkers([result, ARRIVED])
        io = Io()
        clock.t = 0.0
        walked = route_resume.walk(io, FixReader([reading]), ROUTE, (0, 0), 900, start_radius=3.0, map_id="starsea",
                                   clock=clock, walker_factory=walkers)
        return walked, walkers, io

    def assert_refused(self, result, reading):
        walked, walkers, _io = self.walk(result, reading)
        self.assertEqual((walked.resumes, len(walkers.calls)), ([], 1))
        self.assertEqual(walked.refusal, "小地图上的位置认不可靠")

    def test_an_agreeing_ridge_reading_resumes_a_stale_stop(self):
        walked, walkers, io = self.walk(stale_stop(decided_fix()), ridge_reading())
        self.assertTrue(walked.ok, walked.refusal)
        self.assertEqual(route_resume.resume_counts(walked.resumes), (1, 0))
        entry = walked.resumes[0]
        self.assertEqual(entry["position"], [0.2, -4.0])  # the outside-cone candidate, as the walker resolves it
        self.assertEqual(entry["fix"]["position_method"], move.RIDGE_METHOD)
        self.assertEqual(entry["stale_ridge"], decided_fix().log())
        self.assertEqual(walkers.calls[1][2], (0.2, -4.0))
        self.assertTrue(any("risk 546" in text and "resume 1 fix" in text for text in io.logs))

    def test_the_resume_fix_is_logged_on_every_resume(self):
        walked, _walkers, io = self.walk(stop(goal=2, position=(0.2, -4.0)), Fix(0.3, -4.1, 0.9, 10.0, 1.0, True,
                                                                                  "luma"))
        self.assertTrue(walked.ok, walked.refusal)
        self.assertEqual(walked.resumes[0]["fix"]["x"], 0.3)
        self.assertNotIn("stale_ridge", walked.resumes[0])
        self.assertTrue(any(text.startswith("resume 1 fix") and "546" not in text for text in io.logs))

    def test_other_stop_classes_still_refuse_a_ridge_reading(self):
        for transient in ("pickup", "tree_notice", "hud_wait", "text"):
            with self.subTest(transient=transient):
                result = replace(stop(transient=transient, goal=2, position=(0.0, -4.0)), decided_fix=decided_fix())
                self.assert_refused(result, ridge_reading())

    def test_each_condition_refuses(self):
        cases = {
            "no decision fix": (None, ridge_reading()),
            "another method": (decided_fix(method="luma"), ridge_reading()),
            "decision fix not reliable": (decided_fix(reliable=False), ridge_reading()),
            "decision score under the floor": (decided_fix(score=0.54), ridge_reading()),
            "candidate score under the floor": (decided_fix(), ridge_reading(candidate=(0.2, -4.0, 0.54))),
            "reading's own score under the floor": (decided_fix(), ridge_reading(score=0.54)),
            "farther than 1.0 u": (decided_fix(x=1.01, y=-4.0), ridge_reading(candidate=(0.0, -4.0, 0.95))),
            "no candidate": (decided_fix(), ridge_reading(candidate=None)),
            "no ridge": (decided_fix(), replace(ridge_reading(), ridge=None)),
        }
        for name, (decided, reading) in cases.items():
            with self.subTest(name):
                self.assert_refused(stale_stop(decided), reading)

    def test_the_bounds_are_inclusive(self):
        walked, _walkers, _io = self.walk(stale_stop(decided_fix(x=1.0, y=-4.0, score=0.55)),
                                          ridge_reading(candidate=(0.0, -4.0, 0.55), score=0.55))
        self.assertTrue(walked.ok, walked.refusal)

    def test_every_other_refusal_stays(self):
        unreliable = Fix(0.0, -4.0, 0.9, 10.0, 1.0, False, "luma")  # no ridge: not reliable for another reason
        self.assert_refused(stale_stop(decided_fix()), unreliable)
        far = decided_fix(x=0.0, y=-4.0)  # agreeing, but the stop's last position is far: the shift check refuses
        result = replace(stale_stop(far), position=(0.0, -4.0 + move.REFIX_SHIFT_U + 0.5))
        walked, walkers, _io = self.walk(result, ridge_reading())
        self.assertEqual((walked.resumes, len(walkers.calls)), ([], 1))
        self.assertIn("位置变了", walked.refusal)

    def test_stale_ridge_resumes_count_toward_the_eight(self):
        results = [replace(stale_stop(decided_fix()), goal=0)] * 9
        walkers = Walkers(results)
        clock.t = 0.0
        walked = route_resume.walk(Io(), FixReader([ridge_reading() for _ in range(9)]), ROUTE, (0, 0), 900,
                                   start_radius=3.0, clock=clock, walker_factory=walkers)
        self.assertEqual(route_resume.resume_counts(walked.resumes), (8, 0))
        self.assertIn(str(route_resume.STALE_RESUMES_MAX), walked.refusal)




class StoodTests(unittest.TestCase):
    """Walking risk 561: a HUD wait that ran out on the look after a step is resumed against where the character
    stopped (the step's modelled end, LookPosition.stood), not the fix before the step. The three recorded stops of
    2026-12-14 (route 2; the last step's origin, bearing and hold, the goal it walked to, the fix read on the frames
    after the stop): the control run's first step, the dev chain's runs 6 and 7 (run 7's wait found no clean frame on
    the device: here one is given)."""

    RECORDED = {"control 1": ((834.23, 1018.12), 106.7, 1.3, 1, (840.77, 1019.92), 1),
                "chain 6": ((833.17, 1058.42), 30.2, 1.3, 19, (836.27, 1051.88), 19),
                "chain 7": ((830.08, 1082.47), 6.0, 3.863, 18, (832.52, 1059.12), 19)}  # resumed at its last field

    @classmethod
    def setUpClass(cls):
        from navigation.models import load_route
        from android import crystal_walk
        from android.paths import RESOURCE_ROOT
        cls.goals = crystal_walk.goals_for(load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2"), 49, 0)

    @staticmethod
    def stepped(origin, bearing, seconds, position=None):
        from android.walk_position import LookPosition, TrackedPosition
        pos = position or LookPosition()
        pos.anchor(origin, *((0.0,) if isinstance(pos, TrackedPosition) else ()))
        pos.accept(origin)
        pos.released(10.0)
        pos.step(origin, seconds, bearing)
        return pos

    def resume(self, name, here=None, pos=True):
        origin, bearing, seconds, goal, after, _point = self.RECORDED[name]
        walkers = Walkers([stop("hud_wait", goal=goal, position=origin), ARRIVED])
        if pos:
            walkers.pos = self.stepped(origin, bearing, seconds)
        clock.t = 0.0
        walkers.reader = Reader([here or after])
        return route_resume.walk(Io(), walkers.reader, self.goals, (self.goals[0].x, self.goals[0].y), 900,
                                 clock=clock, walker_factory=walkers), walkers

    def test_the_three_recorded_stops_resume_from_where_the_character_stopped(self):
        for name, (origin, bearing, seconds, _goal, after, point) in self.RECORDED.items():
            with self.subTest(name):
                walked, walkers = self.resume(name)
                self.assertTrue(walked.ok, walked.refusal)
                self.assertEqual(walked.resumes[0]["position"], [after[0], after[1]])
                self.assertEqual((walked.resumes[0]["class"], walked.resumes[0]["point"]), ("hud_wait", point))
                self.assertEqual(walkers.reader.hints, [self.stepped(origin, bearing, seconds).stood()])  # its hint
                walked, _walkers = self.resume(name, pos=False)  # compared with the fix before the step: refused
                self.assertIn("停下以后位置变了", walked.refusal)

    def test_a_real_displacement_during_the_wait_still_refuses(self):
        origin, bearing, seconds, _goal, _after, _point = self.RECORDED["control 1"]
        end = self.stepped(origin, bearing, seconds).stood()
        for here in ((end[0], end[1] + move.REFIX_SHIFT_U + 0.2), origin):  # pushed aside; back where it began
            with self.subTest(here=here):
                walked, walkers = self.resume("control 1", here=here)
                self.assertEqual((len(walkers.calls), walked.ok), (1, False))
                self.assertIn("停下以后位置变了", walked.refusal)
        walked, _walkers = self.resume("control 1", here=(end[0], end[1] + move.REFIX_SHIFT_U - 0.2))
        self.assertTrue(walked.ok)

    def test_stood_is_the_last_fix_unless_a_step_is_unread(self):
        from android.walk_model import expected_distance
        from android.walk_position import LookPosition, TrackedPosition
        self.assertIsNone(LookPosition().stood())
        for make in (LookPosition, TrackedPosition):
            with self.subTest(make.__name__):
                pos = self.stepped((0.0, 0.0), 90.0, 1.3, make())
                self.assertEqual(pos.position, (0.0, 0.0))
                self.assertAlmostEqual(pos.stood()[0], expected_distance(1.3))
                self.assertAlmostEqual(pos.stood()[1], 0.0)
                pos.accept((6.5, 0.4))  # its look's fix: the fix itself
                self.assertEqual(pos.stood(), (6.5, 0.4))
                pos.released(10.0)  # a gesture that is not a step (a camera turn; the same lift time): the last fix
                self.assertEqual(pos.stood(), (6.5, 0.4))
                pos.step((6.5, 0.4), 0.0, None)  # the bell's: no motion
                self.assertEqual(pos.stood(), (6.5, 0.4))

    def test_the_walkers_stood_after_a_hud_wait_on_the_steps_look(self):
        from android_test_support.walk import World, walker
        world = World((0, 0), yaw=0.0)
        walk, _io = walker(world, kinds=["hud"] * 4 + [(move.TRANSITION, move.HUD_HIDDEN)] * 30)
        result = walk.walk([Goal(0, -30)], (0, 0), 120)
        self.assertEqual(result.transient, "hud_wait")
        self.assertGreater(math.dist(result.position, world.position), move.REFIX_SHIFT_U)
        self.assertLess(math.dist(walk.pos.stood(), world.position), 1.0)


if __name__ == "__main__":
    unittest.main()

"""The steered push reading every tick through a TrackedPosition (risk 1004; agent/android/steer_tracked.py), the
route's named stretches (walk_routes.STRETCHES) and the dev entry's pos=tracked (crystal_walk.tracked), without a
device: python/python.exe -B scripts/test_android_steer_tracked.py. The kept checks on both implementations are
test_android_steer's (ReachingTracked, KeptChecksTracked). Prints ASCII only."""
from __future__ import annotations

import ast
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import steer, steer_tracked, walk_routes  # noqa: E402
from android.walk_position import LOST_TEXT, LOST_WHY, RUN, LookPosition, TrackedPosition  # noqa: E402
from android.walk_track import FROZEN_S  # noqa: E402
from android_test_support.steer_sim import Fix, Sim  # noqa: E402

LINE = ((0.0, 0.0), (0.0, -8.0))  # a synthetic stretch: 8 u north from the origin


class Minimap(Sim):
    """Sim with the minimap's ~5 Hz updates (each reading repeats the last update's position) and, optionally, two
    parallel tracks on ``LINE`` (candidates 3 u east every other update) or a reading frozen from ``freeze_at``."""

    def __init__(self, *args, update_s=0.2, tracks=False, freeze_at=None, far_from=None, flip_at=None, **kw):
        super().__init__(*args, **kw)
        self.update_s, self.tracks, self.freeze_at, self.far_from = update_s, tracks, freeze_at, far_from
        self.flip_at = flip_at  # from then the yaw read is 180 degrees off (a camera turned round)
        self.shown, self.shown_at, self.updates = (self.x, self.y), -math.inf, 0

    def fix(self, frame, hint):
        self._call("fix")
        _, t, x, y, yaw = frame
        if t - self.shown_at >= self.update_s and (self.freeze_at is None or t < self.freeze_at):
            self.shown, self.shown_at, self.updates = (x, y), t, self.updates + 1
        sx, sy = self.shown
        if self.flip_at is not None and t >= self.flip_at:
            yaw = (yaw + 180.0) % 360
        if len(self.calls["fix"]) - 1 in getattr(self, "no_yaw", ()):
            yaw = None
        if self.far_from is not None and t >= self.far_from:
            return Fix(sx + 30.0, sy, yaw)  # somewhere else, trusted and consistent: a teleport, a wrong place
        if self.tracks and -8.0 <= sy <= 0.0:
            off = 3.0 if self.updates % 2 else 0.0
            return Fix(sx + off, sy, yaw, reliable=False, score=0.95, method="outside_camera_cone",
                       ridge=(20.0, 2.0, 90.0), ridge_candidate=(sx + off, sy, 0.95))
        return Fix(sx, sy, yaw)


def tracked_push(sim, target, stretches=(), *, radius=1.0, **params):
    start = (sim.x, sim.y)
    angle = steer.screen_angle(steer.bearing(target[0] - sim.x, target[1] - sim.y), sim.yaw)
    position = TrackedPosition()
    position.anchor(start, sim.t)
    position.begin(sim.now, steer.PUSH_MAX_S, (RUN, angle, None))
    judge = steer_tracked.judge_for(position, stretches)
    return steer.steer_push(sim, start, target, radius, angle, steer.Params(**params), judge=judge), position


class Ticks(unittest.TestCase):
    def test_repeated_readings_between_updates_neither_lift_nor_blind_the_push(self):
        sim = Minimap(yaw=0.0, start=(0.0, 0.0))
        out, _ = tracked_push(sim, (0.0, -14.0))
        self.assertEqual(out.reason, "arrived")
        verdicts = [t["verdict"] for t in out.ticks]
        self.assertGreater(verdicts.count("repeated"), len(verdicts) // 3)
        self.assertTrue(all(t["track"] == "trusted" for t in out.ticks))

    def test_the_old_rule_on_the_same_readings_also_arrives(self):  # repeats were never untrusted
        sim = Minimap(yaw=0.0, start=(0.0, 0.0))
        self.assertEqual(steer.steer_push(sim, (0.0, 0.0), (0.0, -14.0), 1.0, 0.0).reason, "arrived")

    def test_lost_lifts_with_the_trackers_reason_and_the_stop_says_it(self):
        sim = Minimap(yaw=0.0, start=(0.0, 0.0), far_from=100.4)
        out, position = tracked_push(sim, (0.0, -40.0))
        self.assertEqual(out.reason, "lost")
        why = out.ticks[-1]["lost_why"]
        self.assertIn(why, ("elsewhere", "rejections"))
        self.assertIn(LOST_WHY[why], position.lost_text())
        far = [t for t in out.ticks if t["t"] >= 0.45]
        self.assertTrue(far and all("remaining" not in t for t in far))  # rejected readings: nothing judged
        self.assertEqual(LookPosition().lost_text(), LOST_TEXT)
        self.assertEqual(TrackedPosition().lost_text(), LOST_TEXT)  # not lost: the old message

    def test_a_coasting_estimate_is_blind_and_bounded_by_the_trackers_own_rules(self):
        sim = Minimap(yaw=0.0, start=(0.0, 0.0), freeze_at=100.5)  # the minimap stops updating
        out, _ = tracked_push(sim, (0.0, -40.0))
        coasting = [t for t in out.ticks if t["track"] == "coasting"]
        self.assertTrue(coasting)
        self.assertIn(out.reason, ("blocked", "lost"))  # the stall check on the estimate, or frozen: never past them
        self.assertLess(out.ticks[-1]["t"], FROZEN_S + 0.6)

    def test_a_camera_turned_round_while_blind_still_lifts_as_reversal(self):  # review round 1
        for kw, stretches, start in (({"freeze_at": 100.4}, (), (0.0, 0.0)),  # coasting
                                     ({"tracks": True}, [LINE], (0.0, 3.0))):  # on a stretch
            with self.subTest(kw=kw):
                sim = Minimap(yaw=0.0, start=start, flip_at=100.9, cam_rate=0.0, **kw)
                out, _ = tracked_push(sim, (0.0, -40.0) if not stretches else LINE[1], stretches)
                self.assertEqual(out.reason, "reversal")
                self.assertTrue(out.ticks[-1].get("stretch") or out.ticks[-1]["track"] == "coasting"
                                or "remaining" not in out.ticks[-1])


class Stretch(unittest.TestCase):
    def test_two_tracks_on_the_stretch_are_crossed_blind_and_the_reanchor_passes_the_end(self):
        sim = Minimap(yaw=0.0, start=(0.0, 3.0), tracks=True)
        out, position = tracked_push(sim, LINE[1], [LINE])
        self.assertEqual(out.reason, "passed")
        named = [t for t in out.ticks if t.get("stretch")]
        self.assertTrue(named)
        first = named[0]["estimate"]  # named when the estimate came onto the line, before its end
        self.assertTrue(abs(first[0]) <= steer_tracked.STRETCH_ACROSS_U and -8.0 < first[1] <= 0.0 + 0.5)
        self.assertTrue(all("remaining" not in t for t in named))
        self.assertEqual(out.ticks[-1]["verdict"], "reanchored")
        self.assertLess(sim.y, LINE[1][1])  # past the end
        self.assertFalse(position.tracker.stretching)

    def test_the_same_tracks_end_the_old_push_at_once(self):
        sim = Minimap(yaw=0.0, start=(0.0, 3.0), tracks=True)
        self.assertEqual(steer.steer_push(sim, (0.0, 3.0), LINE[1], 1.0, 0.0).reason, "lost")

    def test_the_blind_aim_is_the_last_trusted_ticks_even_without_its_yaw(self):  # follow-up review
        target = (5.0, -4.0)

        def run(no_yaw=()):
            sim = Minimap(yaw=0.0, start=(0.0, 0.0), cam_rate=120.0, far_from=100.7)  # rejected from 0.7 s: blind
            sim.no_yaw = set(no_yaw)
            return tracked_push(sim, target)[0]
        sure = [i for i, t in enumerate(run().ticks) if "remaining" in t]
        k = sure[-1]
        out = run({k - 1, k})  # the last two trusted ticks read no yaw
        self.assertIsNone(out.ticks[k]["yaw"])
        blind = next(t for t in out.ticks[k + 1:] if "want" in t)
        aim = lambda e: steer.bearing(target[0] - e[0], target[1] - e[1])  # noqa: E731
        right, stale = aim(out.ticks[k]["estimate"]), aim(out.ticks[sure[-3]]["estimate"])
        self.assertGreater(abs(steer.signed_diff(right, stale)), 2.0)  # the two aims differ: the test means it
        self.assertLess(abs(steer.signed_diff(blind["want"], steer.screen_angle(right, blind["yaw"]))), 0.2)

    def test_named_only_for_a_push_to_its_end_from_its_line_before_the_end(self):
        for start, target in (((0.0, 3.0), (0.0, -4.0)),  # another target
                              ((0.0, -12.0), LINE[1]),  # walked backwards: past the end
                              ((3.5, -7.6), LINE[1]),  # from beside the end (review round 1)
                              ((0.0, -2.0), LINE[1])):  # begun on it (a resume, a second push)
            with self.subTest(start=start, target=target):
                sim = Minimap(yaw=0.0, start=start)
                out, _ = tracked_push(sim, target, [LINE])
                self.assertFalse(any(t.get("stretch") for t in out.ticks))

    def test_the_route_2_approach_from_36_runs_out_of_push_time_inside_the_stretch(self):  # a known bound
        sim = Minimap(yaw=0.0, start=(0.0, 17.0), tracks=True)  # 25 u to the end, as 36 -> 38
        out, position = tracked_push(sim, LINE[1], [LINE])
        self.assertEqual(out.reason, "time")
        self.assertTrue(out.ticks[-2].get("stretch") and position.tracker.stretching)  # the last: the time check

    def test_route_data(self):
        self.assertEqual(walk_routes.stretches_for("xinghai_crystal_2", 35, 41),
                         (((863.0, 962.81), 38, (37,)),))
        self.assertEqual(walk_routes.stretches_for("xinghai_crystal_2", 0, 49), walk_routes.STRETCHES["xinghai_crystal_2"])
        for route, first, last in (("xinghai_crystal_2", 37, 41), ("xinghai_crystal_2", 38, 41),
                                   ("xinghai_crystal_2", 30, 37), ("xinghai_crystal_2", 35, 38),
                                   ("xinghai_crystal_3", 0, 40)):
            self.assertEqual(walk_routes.stretches_for(route, first, last), (), (route, first, last))
        (start, end, passed), = walk_routes.STRETCHES["xinghai_crystal_2"]
        from navigation.models import load_route
        from android.move import route_goals
        from android.paths import RESOURCE_ROOT
        from android.walk_track import STRETCH_MAX_U
        goals = route_goals(load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2"))
        self.assertLessEqual(math.dist(start, (goals[end].x, goals[end].y)), STRETCH_MAX_U)
        a, b = goals[36], goals[37]  # the start lies on the way from 36 to 37 (the last trusted fix, x 861-863)
        side = ((start[0] - a.x) * (b.y - a.y) - (start[1] - a.y) * (b.x - a.x)) / math.dist((a.x, a.y), (b.x, b.y))
        self.assertLess(abs(side), 0.05)


class Entry(unittest.TestCase):
    def test_tracked_pieces_leave_the_passed_point_out_and_follow_the_latest_walker(self):
        from types import SimpleNamespace
        from navigation.models import load_route
        from android import crystal_walk
        from android.paths import RESOURCE_ROOT
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_2")
        goals = crystal_walk.goals_for(route, 41, 35)
        io = SimpleNamespace()
        kept, make, judge = crystal_walk.tracked(io, None, route, goals, 35, 41)
        self.assertEqual(len(kept), len(goals) - 1)
        self.assertNotIn((goals[2].x, goals[2].y), [(g.x, g.y) for g in kept])  # point 37
        first, second = make(), make()
        self.assertIsInstance(second.pos, TrackedPosition)
        made = judge((goals[1].x, goals[1].y), (goals[3].x, goals[3].y), 0.0, steer.Params())  # from 36 to 38
        self.assertIs(made.pos, second.pos)
        self.assertEqual(made.stretches, [((863.0, 962.81), (goals[3].x, goals[3].y))])
        kept, _, _ = crystal_walk.tracked(io, None, route, crystal_walk.goals_for(route, 41, 38), 38, 41)
        self.assertEqual(len(kept), 4)

    def test_pos_needs_steer_chain(self):
        from types import SimpleNamespace
        from android import crystal_walk
        logs = []
        rt = SimpleNamespace(log=logs.append)
        self.assertFalse(crystal_walk.run(rt, "2:35-41", pos="tracked"))
        self.assertFalse(crystal_walk.run(rt, "2:35-41", steer="chain", pos="look"))
        self.assertEqual(len(logs), 2)

    def test_the_runner_passes_pos_tracked_with_steer_chain_only(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        made = runner.dev_override(runner.CRYSTAL_ROUTE, {"walk": "2:35-41", "steer": "chain", "pos": " tracked"})
        self.assertEqual(made[0][runner.CRYSTAL_ROUTE]["custom_action_param"],
                         {"kind": "android_crystal_route", "walk": "2:35-41", "steer": "chain", "pos": "tracked"})
        for bad in ({"walk": "2:35-41", "pos": "tracked"}, {"walk": "2:35-41", "steer": "chain", "pos": "look"},
                    {"pos": "tracked", "steer": "chain"}):
            with self.subTest(bad=bad), self.assertRaises(runner.RunnerError):
                runner.dev_override(runner.CRYSTAL_ROUTE, bad)

    def test_product_modules_never_import_steer_tracked(self):
        for path in (ROOT / "agent" / "android").glob("*.py"):
            if path.name in ("steer.py", "walk_probe.py", "crystal_walk.py", "steer_tracked.py"):
                continue
            for node in ast.walk(ast.parse(path.read_bytes().decode("utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
                module = getattr(node, "module", None) or ""
                self.assertFalse("steer_tracked" in module or "steer_tracked" in names, path.name)


if __name__ == "__main__":
    unittest.main()

"""Android 星忆晶树 (agent/android/crystal_tree.py, walking unit 2): the panel's reading (upstream's counters on OCR
lines), upstream's quick-mode plan, and the flow's decisions with the map, the bell and the walks stubbed."""
from __future__ import annotations

import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import crystal_route, crystal_tree  # noqa: E402
from android.crystal_tree import counter, panel_lines, plan, tree_panel  # noqa: E402

# case (B)'s at_hub result: a fix 2 units east of 无界枢纽, and its frame
AT_HUB = (SimpleNamespace(x=836.327, y=1019.073), "frame")


def rows(*items):
    return [(text, box) for text, box in items]


class PanelTests(unittest.TestCase):
    def test_lines_join_boxes_on_one_row_left_to_right_inside_the_zone(self):
        found = panel_lines(rows(("12/120", [300, 600, 60, 24]), ("存储量", [200, 602, 70, 24]),
                                 ("星忆晶树", [150, 480, 120, 30]), ("待收获量 3 / 40", [500, 640, 160, 24]),
                                 ("外面", [20, 20, 40, 20])))
        self.assertEqual(found, ["星忆晶树", "存储量12/120", "待收获量3/40"])
        self.assertEqual(panel_lines(rows(("存储量", [200, 600, 70, 24]), ("1/120", [300, 600 + 13, 60, 24]))),
                         ["存储量", "1/120"])  # more than LINE_GAP apart: two lines

    def test_counters_are_read_only_when_exact(self):
        self.assertEqual(counter(["存储量12/120"], "存储量", 120), 12)
        self.assertEqual(counter(["存储量：0/120"], "存储量", 120), 0)
        self.assertEqual(counter(["待收获量已达上限"], "待收获量", 40), 40)
        self.assertEqual(counter(["存储量12/120待收获量3/40"], "待收获量", 40), 3)
        for lines in (["存储量12/100"], ["存储量121/120"], ["存储量"], [], ["存储量1/120", "存储量2/120"],
                      ["存储量12/1200"], ["储量12/120"]):
            with self.subTest(lines=lines):
                self.assertIsNone(counter(lines, "存储量", 120))

    def test_the_panel_needs_its_title_and_both_counters(self):
        ok = ["星忆晶树", "存储量12/120", "待收获量3/40"]
        self.assertEqual(tree_panel(ok), ("counts", {"stored": 12, "ready": 3}))
        self.assertEqual(tree_panel(["星忆晶树", "存储量12/120"]), ("unknown", None))
        self.assertEqual(tree_panel(["星忆晶树树", "存储量12/120", "待收获量3/40"]), ("unknown", None))
        self.assertEqual(tree_panel(["无界枢纽", "存储量12/120", "待收获量3/40"]), ("unknown", None))
        self.assertEqual(tree_panel(["星忆晶树", "星忆晶树寻回中"]), ("recovering", None))
        self.assertEqual(tree_panel(["星忆晶树", "星忆晶树寻回中", "存储量"]), ("unknown", None))
        self.assertEqual(tree_panel(["星忆晶树", "星忆晶树寻回中", "1/40"]), ("unknown", None))

    def test_upstreams_quick_mode(self):
        self.assertEqual(plan({"stored": 0, "ready": 0})[0], "empty")
        self.assertEqual(plan({"stored": 30, "ready": 0})[0], "not_ready")
        self.assertEqual(plan({"stored": 0, "ready": 1})[0], "collect")

    def test_the_tree_point_and_the_routes(self):
        run = crystal_tree.TreeRun.__new__(crystal_tree.TreeRun)
        with patch("android.paths.RESOURCE_ROOT", ROOT):
            approach, loop = run.routes()
        x, y = crystal_tree.tree_point(approach)
        self.assertAlmostEqual(x, 855.89, places=2)
        self.assertAlmostEqual(y, 1014.10, places=2)
        self.assertEqual((len(approach.points), len(loop.points)), (11, 10))


class DecisionTests(unittest.TestCase):
    """The two taps the tree adds, each decided by a function the map flow calls on both tap frames (Teleport.send):
    the tree where it is drawn, and the panel's ✕ on the tree's own panel."""

    def decisions(self):
        from android import actions
        tree = crystal_tree.TreeRun.__new__(crystal_tree.TreeRun)
        tree.rt = SimpleNamespace(stopped=False)
        sent = {}
        pose = SimpleNamespace(to_screen=lambda x, y: (600.0, 300.0))
        tree.map = SimpleNamespace(send=lambda what, decide, **k: sent.setdefault(what, decide) and False,
                                   _same_view=lambda frame, p: frame != "moved",
                                   view_of=lambda frame, p: None if frame == "moved" else p,
                                   world=SimpleNamespace(locate=lambda frame: None,
                                                         residual=lambda frame, pose_: frame))
        tree._tap_tree(pose, (855.9, 1014.1))
        tree.close_panel()
        return sent["点星忆晶树"], sent["关闭星忆晶树的详情"], actions

    def look(self, state="map", frame="drawn", title="地图", texts=(), close=True):
        from android.actions import Screen
        from android import teleport

        def recognize(node, override=None):
            if node == crystal_tree_screen_text():
                return SimpleNamespace(hit=True, rows=list(texts))
            if node == teleport.PANEL_CLOSE:
                return SimpleNamespace(hit=close, box=[1080, 470, 30, 30], text="")
            return SimpleNamespace(hit=False)
        return SimpleNamespace(state=state, frame=frame, screen=Screen("page", {}, title=title),
                               recognize=recognize)

    def test_the_tree_is_tapped_only_where_it_is_drawn_on_the_same_view(self):
        with patch("android.teleport.blank_at", side_effect=lambda residual, point: residual == "blank"), \
                patch("android.teleport.guard") as guarded, \
                patch("android.pages.is_exactly", side_effect=lambda screen, title: screen.title == title):
            tap, _close, _actions = self.decisions()
            self.assertEqual(tap(self.look()), {"target": [588, 288, 24, 24]})
            guarded.assert_called_once()
            for look in (self.look(state="panel"), self.look(frame="moved"), self.look(frame="blank"),
                         self.look(title="别的")):
                self.assertIsNone(tap(look))
        with patch("android.teleport.blank_at", return_value=False), patch("android.teleport.guard"), \
                patch("android.pages.is_exactly", return_value=True), \
                patch("android.teleport.in_zone", return_value=False):
            tap, _close, _actions = self.decisions()
            self.assertIsNone(tap(self.look()))  # outside TARGET_ZONE

    def test_the_close_is_only_the_x_on_the_trees_own_panel(self):
        panel = [("星忆晶树", [150, 480, 120, 30]), ("存储量12/120", [200, 600, 160, 24]),
                 ("待收获量3/40", [500, 600, 160, 24])]
        with patch("android.teleport.guard") as guarded, \
                patch("android.pages.is_exactly", side_effect=lambda screen, title: screen.title == title), \
                patch("android.teleport._rows", side_effect=lambda result: result.rows), \
                patch("android.actions._hit", side_effect=lambda result: bool(getattr(result, "hit", False))), \
                patch("android.actions._box", side_effect=lambda result: result.box):
            _tap, close, _actions = self.decisions()
            self.assertEqual(close(self.look(state="panel", texts=panel)), {"target": [1080, 470, 30, 30]})
            guarded.assert_called_once()
            for look in (self.look(state="map", texts=panel), self.look(state="panel", texts=panel[1:]),
                         self.look(state="panel", texts=panel, close=False),
                         self.look(state="panel", texts=panel, title="别的")):
                self.assertIsNone(close(look))


def crystal_tree_screen_text():
    from android.move import SCREEN_TEXT
    return SCREEN_TEXT


class FlowTests(unittest.TestCase):
    """TreeRun.run with its map, bell and walks stubbed: what is done for each reading."""

    def run_tree(self, mode, observed, *, attempt=None, walks=(True, True), ring=True, jumps=False, at_hub=None,
                 lap=True):
        rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), diagnostic=Mock())
        rt.log = lambda text, detail=False: rt.logs.append(text)
        calls = []
        tree = crystal_tree.TreeRun.__new__(crystal_tree.TreeRun)
        tree.rt, tree.saved, tree.day = rt, None, "2026-12-06"
        record = SimpleNamespace(attempt=lambda day: attempt)
        tree.base = SimpleNamespace(identify_account=lambda: calls.append("identify") or True, record=record,
                                    ring=lambda point, day: calls.append(("ring", point["name"], point["x"],
                                                                         point["y"])) or ring)
        tree.map = SimpleNamespace(transport=lambda cp: calls.append(("teleport", cp["name"])) or (1.0, 2.0),
                                   await_hud=lambda what, seconds: calls.append("hud") or object())
        outcomes = iter(walks)

        def walk(route, hint, label, goals=None):
            calls.append(("walk", route.id))
            walked.append((route.id, hint, goals))
            return SimpleNamespace(ok=next(outcomes))
        walked = self.walked = []

        def observe(approach, look=False, in_place=None):
            calls.append(("observe", look) if in_place is None else ("observe in place", look, in_place["name"]))
            return observed
        real_routes = tree.routes
        self.calls_before_stop = calls
        with patch("android.paths.RESOURCE_ROOT", ROOT), patch.object(tree, "walk", side_effect=walk), \
                patch.object(tree, "observe", side_effect=observe), \
                patch.object(tree, "at_hub", side_effect=lambda hub: at_hub), \
                patch.object(tree, "keep_look", side_effect=lambda name, look=None: calls.append(("keep", name))), \
                patch.object(crystal_tree, "lap_allowed", return_value=lap), \
                patch.object(crystal_route, "same_day", return_value=3600.0), \
                patch("android.teleport.announce", side_effect=lambda rt_, text: rt.logs.append(text) or True), \
                patch("android.teleport.say", side_effect=lambda rt_, text, detail=False: rt.logs.append(text) or True):
            if jumps:
                from android.move import Goal
                with patch("android.move.route_goals", return_value=[Goal(0, 0, jump=True)]):
                    with self.assertRaises(Exception):
                        tree.run(mode)
                return None, rt, calls
            result = tree.run(mode)
        return result, rt, calls

    def test_collect_walks_rings_at_the_approach_end_then_laps(self):
        result, rt, calls = self.run_tree("collect", ("counts", {"stored": 20, "ready": 12}))
        self.assertTrue(result, rt.logs)
        self.assertEqual(calls, ["identify", ("teleport", "无界枢纽"), ("observe", False),
                                 ("walk", "xinghai_crystal_tree"), ("ring", "星忆晶树", 853.15, 1010.25), "hud",
                                 ("walk", "xinghai_crystal_tree_loop")])

    def test_nothing_ready_or_nothing_at_all_or_recovering_neither_walks_nor_rings(self):
        for observed in (("counts", {"stored": 0, "ready": 0}), ("counts", {"stored": 30, "ready": 0}),
                         ("recovering", None)):
            result, rt, calls = self.run_tree("collect", observed)
            with self.subTest(observed=observed):
                self.assertTrue(result, rt.logs)
                self.assertEqual(calls[-1], ("observe", False))

    def test_a_bell_attempt_already_recorded_today_means_no_press_and_no_lap(self):
        result, rt, calls = self.run_tree("collect", ("counts", {"stored": 0, "ready": 40}),
                                          attempt={"state": "pressed"})
        self.assertTrue(result)
        self.assertFalse(any(isinstance(c, tuple) and c[0] in ("walk", "ring") for c in calls), calls)
        self.assertTrue(any("最多按一次" in text for text in rt.logs), rt.logs)

    def test_the_dev_walk_rings_at_the_hub_first_then_walks_and_laps_whatever_the_counts(self):
        # orchestrator 2026-12-06 18:4x (D): a verification run (tree=walk), not the product's behaviour (quick
        # mode): the bell first at the hub (the game's reminder asks for it), then the approach and the lap, no
        # second bell
        result, rt, calls = self.run_tree("walk", ("counts", {"stored": 0, "ready": 0}), at_hub=AT_HUB)
        self.assertTrue(result, rt.logs)
        self.assertEqual(calls, ["identify", ("observe in place", False, "无界枢纽"), ("keep", "bell-before"),
                                 ("ring", "无界枢纽", 834.327, 1019.073), "hud", ("keep", "bell-after"),
                                 ("walk", "xinghai_crystal_tree"), ("walk", "xinghai_crystal_tree_loop")])
        result, rt, calls = self.run_tree("walk", ("counts", {"stored": 0, "ready": 0}), at_hub=AT_HUB, lap=False)
        self.assertTrue(result, rt.logs)
        self.assertNotIn(("walk", "xinghai_crystal_tree_loop"), calls)  # outside the approved window: no lap
        self.assertIn(("walk", "xinghai_crystal_tree"), calls)
        # the bell attempt already recorded today: no press, the walk and the lap all the same
        result, rt, calls = self.run_tree("walk", ("counts", {"stored": 0, "ready": 0}), attempt={"state": "pressed"})
        self.assertTrue(result, rt.logs)
        self.assertFalse(any(isinstance(c, tuple) and c[0] == "ring" for c in calls), calls)
        self.assertEqual([c for c in calls if isinstance(c, tuple) and c[0] == "walk"],
                         [("walk", "xinghai_crystal_tree"), ("walk", "xinghai_crystal_tree_loop")])
        # a failed bell: no walk
        result, rt, calls = self.run_tree("walk", ("counts", {"stored": 0, "ready": 0}), at_hub=AT_HUB, ring=False)
        self.assertFalse(result)
        self.assertFalse(any(isinstance(c, tuple) and c[0] == "walk" for c in calls), calls)
        # collect keeps upstream's quick mode at 0/0
        result, rt, calls = self.run_tree("collect", ("counts", {"stored": 0, "ready": 0}))
        self.assertFalse(any(isinstance(c, tuple) and c[0] in ("walk", "ring") for c in calls), calls)

    def test_the_lap_only_inside_the_approved_window(self):
        # review finding 3: an hour-of-day window reopened the lap at noon; the approval is for one window only
        # (orchestrator 2026-12-06 17:20: the 12-06 game day's verification; extended 12-07 03:24 to 12-08 04:00 UTC+8)
        from datetime import datetime, timedelta, timezone
        jst, cst = timezone(timedelta(hours=9)), timezone(timedelta(hours=8))
        for allowed in (datetime(2026, 12, 6, 17, 0, tzinfo=jst), datetime(2026, 12, 6, 23, 0, tzinfo=jst),
                        datetime(2026, 12, 7, 3, 59, tzinfo=cst), datetime(2026, 12, 7, 12, 0, tzinfo=jst),
                        datetime(2026, 12, 8, 3, 59, tzinfo=cst), datetime(2026, 12, 8, 4, 59, tzinfo=jst),
                        datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc)):
            self.assertTrue(crystal_tree.lap_allowed(allowed), allowed)
        for refused in (datetime(2026, 12, 6, 1, 59, tzinfo=jst), datetime(2026, 12, 6, 16, 59, tzinfo=jst),
                        datetime(2026, 12, 8, 4, 0, tzinfo=cst), datetime(2026, 12, 8, 5, 0, tzinfo=jst),
                        datetime(2026, 12, 8, 12, 0, tzinfo=jst), datetime(2026, 12, 6, 18, 0)):  # naive: refused
            self.assertFalse(crystal_tree.lap_allowed(refused), refused)
        # Codex p7-nameonly-l34-r1 finding 3: the messages say the window's own end, in UTC+8
        self.assertEqual(crystal_tree.lap_window_text(), "12-06 16:00 到 12-08 04:00 北京时间")
        self.assertIn("在 12-08 04:00（北京时间）之前再绕树一圈", crystal_tree.walk_message())

    def test_at_the_hub_already_no_teleport_case_b(self):
        # orchestrator 2026-12-06 00:40 (case (B)): the character's marker covers the hub's own pillar on the map
        result, rt, calls = self.run_tree("collect", ("counts", {"stored": 20, "ready": 12}), at_hub=AT_HUB)
        self.assertTrue(result, rt.logs)
        self.assertEqual(calls[:2], ["identify", ("observe in place", False, "无界枢纽")])
        self.assertNotIn(("teleport", "无界枢纽"), calls)
        _route, hint, goals = self.walked[0]
        self.assertEqual(hint, (836.327, 1019.073))  # from the fix, with the route's own goals from point 0
        self.assertEqual(((goals[0].x, goals[0].y), len(goals)), ((834.33, 1019.07), 11))

    def test_case_b_on_the_approach_rejoins_the_route_and_off_it_refuses_before_any_tap(self):
        # review finding 2: stopped on the approach 6-10 units from the hub, a restart passed case (B) and the
        # walker refused after the map taps (the route's start radius is 6); the first segment runs 20.8 units east
        hub, first = (834.327, 1019.073), (853.15, 1010.25)
        along = 8 / math.dist(hub, first)
        on_route = (hub[0] + along * (first[0] - hub[0]), hub[1] + along * (first[1] - hub[1]))
        found = (SimpleNamespace(x=on_route[0], y=on_route[1]), "frame")
        result, rt, calls = self.run_tree("collect", ("counts", {"stored": 20, "ready": 12}), at_hub=found)
        self.assertTrue(result, rt.logs)
        route, hint, goals = self.walked[0]
        self.assertEqual((route, hint), ("xinghai_crystal_tree", on_route))
        self.assertLess(math.dist((goals[0].x, goals[0].y), on_route), .01)  # on the segment where it stands (route point 0 is rounded)
        self.assertEqual([(g.x, g.y) for g in goals[1:3]], [(853.15, 1010.25), (856.5, 1009.65)])
        self.assertEqual(len(goals), 11)  # the projection, then points 1-10
        for off in ((hub[0] - 8, hub[1]), (hub[0], hub[1] + 8.5)):  # 8 units west, 8.5 south: beyond 6 of the route
            with self.subTest(off=off):
                from android.teleport import Stop
                with self.assertRaises(Stop) as caught:
                    self.run_tree("collect", ("counts", {"stored": 20, "ready": 12}),
                                  at_hub=(SimpleNamespace(x=off[0], y=off[1]), "frame"))
                self.assertEqual(caught.exception.frames, ["frame"])
                self.assertIn("什么都没有发", str(caught.exception))
                self.assertEqual(self.calls_before_stop, ["identify"])  # no map tap, no teleport, no walk

    def test_look_reads_and_stops_there(self):
        result, rt, calls = self.run_tree("look", ("counts", {"stored": 1, "ready": 40}))
        self.assertTrue(result)
        self.assertEqual(calls, ["identify", ("teleport", "无界枢纽"), ("observe", True)])

    def test_a_failed_approach_or_bell_stops_before_the_lap(self):
        result, rt, calls = self.run_tree("collect", ("counts", {"stored": 0, "ready": 9}), walks=(False,))
        self.assertFalse(result)
        self.assertEqual(calls[-1], ("walk", "xinghai_crystal_tree"))
        result, rt, calls = self.run_tree("collect", ("counts", {"stored": 0, "ready": 9}), ring=False)
        self.assertFalse(result)
        self.assertEqual(calls[-1][0], "ring")

    def test_routes_with_jumps_refuse_before_the_account_or_the_map(self):
        _result, _rt, calls = self.run_tree("collect", None, jumps=True)
        self.assertEqual(calls, [])

    def test_the_entry_takes_tree_look_or_collect_only(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        with patch.object(crystal_tree, "TreeRun") as built:
            self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", "tree": "drain"}))
            self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", "tree": "look", "look": "x"}))
        built.assert_not_called()




class CaseBTests(unittest.TestCase):
    """Case (B): the linkage from the record at the hub without a teleport (orchestrator 2026-12-06 00:40)."""
    HUB = {"name": "无界枢纽", "x": 834.327, "y": 1019.073}

    def tree_with(self, kind="hud", fix=None, map_id="starsea", raises=False):
        from navigation.models import NavigationError
        tree = crystal_tree.TreeRun.__new__(crystal_tree.TreeRun)

        def fixed(frame, hint, search):
            if raises:
                raise NavigationError("x")
            return fix
        kinds = iter(kind) if isinstance(kind, list) else None
        tree.map = SimpleNamespace(reader=SimpleNamespace(map_id=map_id, fix=fixed),
                                   io=SimpleNamespace(observe=lambda: SimpleNamespace(
                                       kind=next(kinds) if kinds else kind, frame=object(), reason="")))
        tree.rt = SimpleNamespace(pauses=[], pause=lambda seconds: tree.rt.pauses.append(seconds) or True)
        return tree

    def good(self, dx=2.0, reliable=True):
        return SimpleNamespace(x=834.327 + dx, y=1019.073, reliable=reliable)

    def test_at_hub_needs_a_confident_hinted_fix_within_10_units_on_starsea(self):
        fix = self.good()
        self.assertEqual(self.tree_with(fix=fix).at_hub(self.HUB)[0], fix)
        self.assertIsNotNone(self.tree_with(kind="hud_prompt", fix=self.good(9.9)).at_hub(self.HUB))
        for tree in (self.tree_with(fix=self.good(10.1)), self.tree_with(fix=self.good(reliable=False)),
                     self.tree_with(fix=self.good(), map_id="miraland"), self.tree_with(raises=True)):
            self.assertIsNone(tree.at_hub(self.HUB))

    def test_a_transition_at_the_start_is_waited_through_not_taken_for_elsewhere(self):
        # 12-06 18:01: 大喵's bell reminder at the hub made at_hub answer "not at the hub"; the run went for the
        # teleport and stopped on the pillar under the character's own marker. Since 2026-12-07 the remark is world
        # text (the frame is "hud"); what at_hub waits through is a transition (the HUD not fully exposed) or a blank
        from android.teleport import Stop
        fix = self.good()
        tree = self.tree_with(kind=["transition", "transition", "blank", "hud"], fix=fix)
        self.assertEqual(tree.at_hub(self.HUB)[0], fix)
        self.assertEqual(len(tree.rt.pauses), 3)
        tree = self.tree_with(kind=["transition", "other"], fix=fix)
        with self.assertRaises(Stop):
            tree.at_hub(self.HUB)
        # a transition that never clears: a stop with its frame after move.HUD_WAIT_S, never the teleport
        tree = self.tree_with(kind="transition", fix=fix)
        clock = iter(x / 2 for x in range(0, 100))
        with patch.object(crystal_tree.time, "monotonic", side_effect=lambda: float(next(clock))):
            with self.assertRaises(Stop) as caught:
                tree.at_hub(self.HUB)
        self.assertIn("没有完整露出", str(caught.exception))
        self.assertEqual(len(tree.rt.pauses), 9)  # started at 0; waited at 0.5 .. 4.5 s; at 5 s it stops
        # a stop request while waiting: None, nothing more
        tree = self.tree_with(kind="narration", fix=fix)
        tree.rt.pause = lambda seconds: False
        self.assertIsNone(tree.at_hub(self.HUB))

    def test_a_stop_screen_at_the_start_stops_there_with_its_frame(self):
        # review finding 1: a 「重复登录提醒」 (an "other" verdict) fell through to the teleport branch as "not at the
        # hub" and was forgotten if it cleared before the next capture
        from android import actions
        from android.teleport import Stop
        tree = self.tree_with(kind="other", fix=self.good())
        frame = object()
        tree.map.io = SimpleNamespace(observe=lambda: SimpleNamespace(kind="other", frame=frame,
                                                                      reason=actions.DUPLICATE_LOGIN_STOP))
        with self.assertRaises(Stop) as caught:
            tree.at_hub(self.HUB)
        self.assertEqual(caught.exception.frames, [frame])
        self.assertIn(actions.DUPLICATE_LOGIN_STOP, str(caught.exception))

    def test_the_link_needs_the_record_of_another_map_and_a_starsea_card(self):
        from android import account, far_bar, move
        key = account.account_key("123456789")

        def rt_with(record, bar=None):
            rt = SimpleNamespace(android_account_key=key)
            if bar:
                rt.android_quest_bar = bar
            return rt, patch.object(far_bar, "recorded", return_value=record)
        record = ("寻找唱诗蓝龙", 1007, "cicia")
        rt, recorded = rt_with(record)
        with recorded:
            self.assertTrue(move.link_in_place(rt, "starsea", (834.327, 1019.073), "starsea"))
        self.assertEqual(move.linked_bar(rt, "starsea"), ("寻找唱诗蓝龙", 1007))
        cases = {"card not starsea": (record, None, "cicia"), "no card": (record, None, None),
                 "record on starsea": (("寻找唱诗蓝龙", 1007, "starsea"), None, "starsea"),
                 "no record": (None, None, "starsea"), "the run kept a far bar": (record, ("别的", 900), "starsea")}
        for label, (rec, bar, card) in cases.items():
            rt, recorded = rt_with(rec, bar)
            rt.android_bar_link = {"map": "starsea", "confirmed": True, "bar": ("旧", 1), "point": (0, 0)}
            with self.subTest(label), recorded:
                self.assertFalse(move.link_in_place(rt, "starsea", (834.327, 1019.073), card))
                self.assertIsNone(move.linked_bar(rt, "starsea"))  # any earlier linkage dropped too

    def test_no_link_stops_on_the_maps_first_frame_before_anything_else(self):
        from android.teleport import Stop
        tree = crystal_tree.TreeRun.__new__(crystal_tree.TreeRun)
        tree.rt = SimpleNamespace(android_account_key=None)
        entry = SimpleNamespace(state="map", recognize=lambda node, override=None: None, frame="first")
        region = Mock()
        tree.map = SimpleNamespace(open_map=lambda map_id: entry, region=region)
        tree.base = SimpleNamespace(card=Mock())
        with patch("android.teleport.region_card", return_value="西西亚城"), self.assertRaises(Stop) as caught:
            tree.open_in_place(self.HUB)
        self.assertEqual(caught.exception.frames, ["first"])
        region.assert_not_called()
        tree.base.card.assert_not_called()

    def test_a_starsea_card_goes_on_without_a_record(self):
        # Codex p7-nameonly-l34-r1 finding 1: since (ii) a name-only bar on 星海 needs no linkage, so a restart at the
        # hub without the account's far-bar record reads the 星海 card instead of stopping on the map
        from android import far_bar
        tree = crystal_tree.TreeRun.__new__(crystal_tree.TreeRun)
        tree.rt = SimpleNamespace(android_account_key=None)
        entry = SimpleNamespace(state="map", recognize=lambda node, override=None: None, frame="first")
        region = Mock(return_value=True)
        tree.map = SimpleNamespace(open_map=lambda map_id: entry, region=region)
        tree.base = SimpleNamespace(card=Mock(return_value="card"))
        with patch("android.teleport.region_card", return_value="星海"), \
                patch.object(far_bar, "recorded", return_value=None):
            self.assertEqual(tree.open_in_place(self.HUB), "card")
        region.assert_called_once()
        self.assertIsNone(getattr(tree.rt, "android_bar_link", None))

if __name__ == "__main__":
    unittest.main()

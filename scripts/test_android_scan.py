"""Android crystal-marker sessions (agent/android/crystal_scan.py, walking lead 36): scan=card reads the 星海 card and
leaves; scan=bell presses one further bell (Run.ring(extra=True)) only on a rung card with 星之魄 under 3, at the hub,
then opens the map, zooms and only captures. The map flow, the bell and the device are stubbed: what is checked is
the order of the steps and what is never done."""
from __future__ import annotations

from pathlib import Path
import json
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from android import crystal_markers as cm, crystal_route, crystal_scan  # noqa: E402
from android.teleport import Card, Pose, Stop  # noqa: E402

RUNG = Card("rung", 4, ((3, 1), (30, 4), (100, 20)))


class FakeMap:
    def __init__(self, log, card, at_hub, start="hud", region="星海", entry="map"):
        self.log, self.cards, self.at_hub = log, list(card), at_hub
        self.card_day, self.card_frame = "2026-12-07", "card-frame"
        self.start, self.region_shown, self.entry_state = start, region, entry

    def card(self):
        self.log.append("card")
        return self.cards.pop(0)

    def leave(self, *a, **k):
        self.log.append("leave")
        return "hud"

    def clean_hud(self, what, map_id, disc, **k):
        self.log.append("clean_hud")
        return SimpleNamespace(frame="hud", kind="hud", reason=""), None

    def transport(self, point):
        self.log.append(("transport", point["name"]))
        return (point["x"], point["y"])

    def open_map(self, map_id=None):
        self.log.append(("open_map", map_id))
        if "leave" in self.log and not self.keeps_zoom:
            self.right = 248
        return SimpleNamespace(state=self.entry_state, frame=SimpleNamespace(right=self.right),
                               recognize=self.region_shown)

    def region(self, name, entry=None):
        raise AssertionError("the scan never selects a region")

    def zoom(self):
        self.log.append("zoom")
        self.right = 333
        return True

    right = 248  # the zoom bar's right end (scan=zoom; the map opens at the default level)
    keeps_zoom = False
    minus_stops_at = None  # the "−" tap number whose bar does not move (Stop)

    def zoom_out(self):
        self.log.append("zoom_out")
        taps = sum(1 for step in self.log if step == "zoom_out")
        if taps == self.minus_stops_at:
            raise Stop("点了「−」缩放条没有变小", ["bar"])
        self.right = {333: 248, 248: 160}[self.right]
        return self.right

    def map_frame(self, what):
        self.log.append("frame")
        return "map", None, SimpleNamespace(right=self.right), None

    def capture(self):
        self.log.append("look")
        return SimpleNamespace(state=self.start, frame="start-frame")


class FakeRun:
    def __init__(self, log, cards=(RUNG,), at_hub=True, rings=True, **shown):
        self.log, self.rings = log, rings
        self.map = FakeMap(log, cards, at_hub, **shown)
        self.io = SimpleNamespace(observe=lambda: SimpleNamespace(kind="hud", reason=""))
        self.bell_lift = None

    def identify_account(self):
        self.log.append("account")
        return True

    def at_point(self, obs, record):
        self.log.append(("at_point", record["name"]))
        return self.map.at_hub

    def ring(self, hub, day, *, extra=False):
        self.log.append(("ring", hub["name"], day, extra))
        if self.rings:
            self.bell_lift = 0.0
        return self.rings


class ScanTests(unittest.TestCase):
    def scan(self, mode, blank=False, shown_attrs=None, **kwargs):
        shown_attrs = shown_attrs or {}
        log = []
        run = FakeRun(log, **kwargs)
        folder = Path(tempfile.mkdtemp())
        frames = []
        rt = SimpleNamespace(stopped=False, pause=lambda seconds: True, log=lambda *a, **k: None,
                             _fresh_device_frame=lambda: frames.append(1) or (None if blank else "frame"))
        scan = crystal_scan.Scan(rt, folder, run=run)
        clock = iter(range(0, 10_000))
        with patch.object(crystal_scan.time, "monotonic", side_effect=lambda: float(next(clock))), \
                patch("android.teleport.announce", lambda rt_, text: log.append(("announce", text))), \
                patch("android.teleport.say", lambda rt_, text, **k: None), \
                patch.object(crystal_scan.Scan, "keep", lambda self, name, frame: f"{name}.png"), \
                patch("android.teleport.region_card", lambda recognize: recognize), \
                patch("android.teleport.zoom_right", lambda frame: frame.right), \
                patch("android.crystal_markers.templates", lambda: (None, None)), \
                patch("android.crystal_markers.classify", lambda frame, star, ring: []):
            for name, value in shown_attrs.items():
                setattr(run.map, name, value)
            try:
                result, error = {"card": scan.card_only, "bell": scan.bell, "zoom": scan.zoom_levels}[mode](), None
            except Stop as caught:
                result, error = None, caught
        lines = [json.loads(line) for line in (folder / "scan.jsonl").read_text(encoding="utf-8").splitlines()] \
            if (folder / "scan.jsonl").exists() else []
        return result, error, log, lines, frames

    def test_card_reads_and_leaves_nothing_else(self):
        result, error, log, lines, _frames = self.scan("card")
        self.assertEqual((result, error), (True, None))
        self.assertEqual([step for step in log if not isinstance(step, tuple) or step[0] != "announce"],
                         ["look", "account", ("open_map", None), "card", "leave"])
        self.assertIn("星之魄 1/3", [step for step in log if isinstance(step, tuple) and step[0] == "announce"][0][1])
        self.assertEqual(next(line for line in lines if line["kind"] == "card")["counters"], [[3, 1], [30, 4], [100, 20]])

    def test_bell_presses_once_at_the_hub_then_opens_zooms_and_only_captures(self):
        result, error, log, lines, frames = self.scan("bell")
        self.assertEqual((result, error), (True, None))
        steps = [step for step in log if not isinstance(step, tuple) or step[0] != "announce"]
        self.assertEqual(steps, ["look", "account", ("open_map", None), "card", "leave", "clean_hud",
                                 ("at_point", "无界枢纽"), ("ring", "无界枢纽", "2026-12-07", True), ("open_map", "starsea"),
                                 "zoom", "leave"])
        self.assertGreater(len(frames), 0)  # frames only, between the zoom and the back arrow
        self.assertIn("bell_lift", [line["kind"] for line in lines])
        self.assertTrue(all("after_lift" in line for line in lines[lines.index(
            next(line for line in lines if line["kind"] == "bell_lift")):]))

    def test_not_at_the_hub_stops_without_teleport_or_bell(self):
        _result, error, log, _lines, _frames = self.scan("bell", at_hub=False)
        self.assertIsInstance(error, Stop)
        self.assertIn("不在无界枢纽", str(error))
        self.assertFalse([step for step in log if isinstance(step, tuple) and step[0] in ("transport", "ring")])

    def test_a_map_that_is_not_the_starsea_card_is_never_switched(self):
        # Codex l36-r1 finding 3: nothing selects a region; the map page is left by its back arrow, anything else
        # stops where it is
        for shown, left in (({"region": "奇迹大陆"}, True), ({"entry": "menu"}, False)):
            for mode in ("card", "bell"):
                with self.subTest(shown=shown, mode=mode):
                    _result, error, log, _lines, _frames = self.scan(mode, **shown)
                    self.assertIsInstance(error, Stop)
                    self.assertIn("不切换地区", str(error))
                    self.assertEqual("leave" in log, left)
                    self.assertNotIn("card", log)
                    self.assertFalse([step for step in log if isinstance(step, tuple) and step[0] == "ring"])

    def test_a_start_on_the_map_page_refuses_before_anything(self):
        # Codex l36-r1 finding 4: a scan stopped during its captures leaves the map open; the next start says what to do
        for state in ("map", "menu", "panel"):
            for mode in ("card", "bell"):
                with self.subTest(state=state, mode=mode):
                    _result, error, log, _lines, _frames = self.scan(mode, start=state)
                    self.assertIsInstance(error, Stop)
                    self.assertIn("返回箭头", str(error))
                    self.assertEqual(log, ["look"])

    def test_no_frame_in_the_window_is_no_success(self):
        result, error, log, _lines, frames = self.scan("bell", blank=True)
        self.assertIsInstance(error, Stop)
        self.assertIn("一张图都没有截到", str(error))
        self.assertGreater(len(frames), 0)
        self.assertEqual(log[-1], "leave")  # the map still left first

    def test_no_press_without_a_rung_card_under_three_souls(self):
        for card, words in ((Card("not_rung"), "已召唤摇铃"), (Card("rung", 30, ((3, 3), (30, 30), (100, 100))), "3/3"),
                            (Card("rung", 4, ((30, 4), (100, 20))), "已召唤摇铃")):
            with self.subTest(card=card):
                result, error, log, _lines, _frames = self.scan("bell", cards=(card,))
                self.assertIsInstance(error, Stop)
                self.assertIn(words, str(error))
                self.assertFalse([step for step in log if isinstance(step, tuple) and step[0] in ("ring", "transport")])
                self.assertEqual([step for step in log if isinstance(step, tuple) and step[0] == "open_map"],
                                 [("open_map", None)])
                self.assertNotIn("leave", log)  # stopped on the card, its frame saved

    def test_a_press_that_did_not_complete_opens_no_map(self):
        result, _error, log, _lines, frames = self.scan("bell", rings=False)
        self.assertFalse(result)
        self.assertNotIn(("open_map", "starsea"), log)  # the map after the bell never opened
        self.assertEqual(frames, [])

    def test_zoom_levels_without_a_bell(self):
        result, error, log, lines, _frames = self.scan("zoom")
        self.assertEqual((result, error), (True, None))
        steps = [step for step in log if not isinstance(step, tuple) or step[0] != "announce"]
        level = ["frame"] * crystal_scan.ZOOM_FRAMES
        self.assertEqual(steps, ["look", "account", ("open_map", None), *level, "zoom", *level, "zoom_out", *level,
                                 "zoom_out", *level, "leave", ("open_map", None), "zoom", *level, "leave"])
        rights = {line["kind"]: line.get("right") for line in lines if line["kind"] in ("zoom_open", "zoom_reopen")}
        self.assertEqual(rights, {"zoom_open": 248, "zoom_reopen": 248})
        self.assertEqual([line["right"] for line in lines if line["kind"] == "zoomed_out"], [248, 160])
        self.assertEqual([line["level"] for line in lines if line["kind"] == "zoom_frame"],
                         [name for name in ("opened", "max", "out1", "out2", "back")
                          for _ in range(crystal_scan.ZOOM_FRAMES)])
        self.assertIn("没有保留缩放", [step for step in log if isinstance(step, tuple)][-1][1])
        kept = self.scan("zoom", shown_attrs={"keeps_zoom": True})
        self.assertEqual(next(line for line in kept[3] if line["kind"] == "zoom_reopen")["right"], 160)
        self.assertIn("保留了缩放", [step for step in kept[2] if isinstance(step, tuple)][-1][1])

    def test_zoom_never_rings_and_a_bar_that_does_not_move_stops_there(self):
        _result, error, log, _lines, _frames = self.scan("zoom", shown_attrs={"minus_stops_at": 2})
        self.assertIsInstance(error, Stop)
        self.assertEqual(log[-1], "zoom_out")  # nothing after the stop: the map is left as it is, frame saved
        self.assertEqual(log.count("zoom_out"), 2)
        for mode_log in (log, self.scan("zoom")[2]):
            self.assertFalse([step for step in mode_log if isinstance(step, tuple) and step[0] in ("ring", "transport")])
        for state in ("map", "menu", "panel"):
            _result, error, log, _lines, _frames = self.scan("zoom", start=state)
            self.assertIn("返回箭头", str(error))
            self.assertEqual(log, ["look"])

    def test_the_entry_takes_card_or_bell_only_and_one_option(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        self.assertFalse(crystal_scan.run(rt, "route"))
        self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", "scan": "bell", "tree": "look"}))
        self.assertEqual(len(rt.logs), 2)
        with patch.object(crystal_scan, "run", return_value=True) as scan:
            self.assertTrue(crystal_route.run(rt, {"kind": "android_crystal_route", "scan": "card"}))
        scan.assert_called_once_with(rt, "card")


class LeaveTests(unittest.TestCase):
    def test_leave_taps_the_back_arrow_only_on_the_map_page(self):
        for state, taps in (("map", ["look", "leave"]), ("hud", ["look"]), ("menu", ["look"]), ("panel", ["look"]),
                            ("other", ["look"])):
            with self.subTest(state=state):
                log = []
                run = FakeRun(log, start=state)
                rt = SimpleNamespace(stopped=False, pause=lambda seconds: True, log=lambda *a, **k: None)
                scan = crystal_scan.Scan(rt, Path(tempfile.mkdtemp()), run=run)
                try:
                    result = scan.leave_map()
                except Stop as error:
                    result = error
                self.assertEqual(log, taps)
                self.assertEqual(result is True, state == "map")


class ViewMap(FakeMap):
    """FakeMap with poses, a residual and the two-frame send (scan=view, prepare_view)."""

    def __init__(self, log, view=(875.8, 1018.0), right=148, keeps_view=True, blank=True, hits_on_confirm=()):
        super().__init__(log, [RUNG], True)
        self.view, self.right, self.keeps_view, self.blank = view, right, keeps_view, blank
        self.hits_on_confirm, self.frames_seen = list(hits_on_confirm), 0
        self.world = SimpleNamespace(residual=lambda frame, pose: np.zeros((720, 1280), np.float32) if self.blank
                                     else np.full((720, 1280), 255, np.float32))

    def frame(self):
        self.frames_seen += 1
        return SimpleNamespace(right=self.right, view=self.view, index=self.frames_seen)

    def map_frame(self, what):
        self.log.append("frame")
        return "map", None, self.frame(), None

    def open_map(self, map_id=None):
        self.log.append(("open_map", map_id))
        if "leave" in self.log and not self.keeps_view:
            self.view = (875.8, 1018.0)
        return SimpleNamespace(state="map", frame=self.frame(), recognize="星海")

    def zoom_out(self):
        self.log.append("zoom_out")
        self.right = {333: 235, 320: 235, 235: 148}.get(self.right, self.right)
        return self.right

    def zoom(self):
        self.log.append("zoom")
        self.right = 320
        return True

    def located(self, frame, what, expected=None, scale=None):
        self.log.append(("located", scale if expected is None else expected.scale))
        return Pose(frame.view[0], frame.view[1], .8, .5, scale if expected is None else expected.scale, True)

    def view_of(self, frame, pose):
        return pose if frame.view == (pose.x, pose.y) else None

    def send(self, what, decide, action="Click", delay=.5):
        first = SimpleNamespace(state="map", screen=SimpleNamespace(kind="page", title="地图"), frame=self.frame(),
                                recognize=None)
        fields = decide(first)
        if fields is None:
            raise Stop(f"要{what}时画面不是预期的样子，没有点", [first.frame])
        second = SimpleNamespace(state="map", screen=first.screen, frame=self.frame(), recognize=None)
        second.frame.confirming = True
        again = decide(second)
        if again != fields:
            raise Stop(f"确认{what}时画面变了，没有点", [second.frame])
        self.log.append(("swipe", tuple(fields["begin"]), tuple(fields["end"]), fields["end_hold"]))
        s = 1.056
        self.view = (self.view[0] - (fields["end"][0] - fields["begin"][0]) * s,
                     self.view[1] - (fields["end"][1] - fields["begin"][1]) * s)
        return True


class ViewTests(unittest.TestCase):
    def run_view(self, method="view_check", **shown):
        log = []
        run = FakeRun(log)
        run.map = ViewMap(log, **shown)
        rt = SimpleNamespace(stopped=False, pause=lambda seconds: True, log=lambda *a, **k: None)
        folder = Path(tempfile.mkdtemp())
        scan = crystal_scan.Scan(rt, folder, run=run)
        guards = []
        confirm_hits = run.map.hits_on_confirm

        def classify(frame, star, ring):
            return confirm_hits if getattr(frame, "confirming", False) else []
        with patch("android.teleport.announce", lambda rt_, text: log.append(("announce", text))), \
                patch("android.teleport.say", lambda rt_, text, **k: None), \
                patch.object(crystal_scan.Scan, "keep", lambda self, name, frame: f"{name}.png"), \
                patch("android.teleport.region_card", lambda recognize: recognize), \
                patch("android.teleport.zoom_right", lambda frame: frame.right), \
                patch("android.teleport.guard", lambda recognize, box, frame: guards.append(tuple(box[:2]))), \
                patch.object(cm, "templates", lambda: (None, None)), \
                patch.object(cm, "classify", classify):
            try:
                if method == "view_check":
                    result = scan.view_check()
                else:
                    result = getattr(scan, method)()
                error = None
            except Stop as caught:
                result, error = None, caught
        lines = [json.loads(line) for line in (folder / "scan.jsonl").read_text(encoding="utf-8").splitlines()] \
            if (folder / "scan.jsonl").exists() else []
        return result, error, log, lines, guards

    def test_the_level_is_set_only_when_the_bar_shows_another(self):
        for right, taps in ((148, []), (150, []), (320, ["zoom", "zoom_out", "zoom_out"]),
                            (235, ["zoom", "zoom_out", "zoom_out"])):
            with self.subTest(right=right):
                result, error, log, _lines, _guards = self.run_view("scan_level", right=right)
                self.assertEqual((result, error), (True, None))
                self.assertEqual([step for step in log if step in ("zoom", "zoom_out")], taps)

    def test_a_level_that_is_not_the_scan_level_after_the_taps_stops(self):
        with patch.object(ViewMap, "zoom_out", lambda self: self.log.append("zoom_out") or 235):
            _result, error, log, _lines, _guards = self.run_view("scan_level", right=320)
        self.assertIsInstance(error, Stop)
        self.assertIn("不是读结晶标记用的那一档", str(error))

    def test_view_check_drags_once_toward_the_routes_and_reports_the_reopened_view(self):
        result, error, log, lines, guards = self.run_view()
        self.assertEqual((result, error), (True, None))
        swipes = [step for step in log if isinstance(step, tuple) and step[0] == "swipe"]
        self.assertEqual(len(swipes), 1)
        _, begin, end, hold = swipes[0]
        self.assertLess(end[0] - begin[0], -250)  # the map moved east by ~345 px
        self.assertEqual(hold, 300)
        self.assertEqual(len(guards), 4)  # both ends on both frames
        self.assertTrue(all(step[1] == cm.SCAN_SCALE for step in log if isinstance(step, tuple) and step[0] == "located"))
        after = next(line for line in lines if line["kind"] == "view_after")
        self.assertTrue(all(abs(v - c) <= cm.SCAN_CENTRE_PX for v, c in zip(after["centre"], (640, 360))))
        reopen = next(line for line in lines if line["kind"] == "view_reopen")
        self.assertLess(reopen["moved"], 1)
        self.assertEqual(log[-3:-1], ["zoom", "leave"])  # back to the maximum before leaving
        self.assertFalse([step for step in log if isinstance(step, tuple) and step[0] in ("ring", "transport")])
        _result, _error, _log, lines, _guards = self.run_view(keeps_view=False)
        self.assertGreater(next(line for line in lines if line["kind"] == "view_reopen")["moved"], 300)

    def test_no_drag_without_blank_terrain_or_beside_a_star_hit(self):
        _result, error, log, _lines, _guards = self.run_view(blank=False)
        self.assertIsInstance(error, Stop)
        self.assertFalse([step for step in log if isinstance(step, tuple) and step[0] == "swipe"])
        result, error, log, _lines, _guards = self.run_view()
        begin = next(step for step in log if isinstance(step, tuple) and step[0] == "swipe")[1]
        hit = cm.Hit((begin[0] - 20, begin[1] - 20, 40, 40), .9, None, "marker")
        _result, error, log, _lines, _guards = self.run_view(hits_on_confirm=[hit])
        self.assertIsInstance(error, Stop)
        self.assertIn("画面变了", str(error))
        self.assertFalse([step for step in log if isinstance(step, tuple) and step[0] == "swipe"])

    def test_a_prepared_view_needs_no_drag(self):
        result, error, log, _lines, _guards = self.run_view("prepare_view", view=cm.SCAN_CENTRE)
        self.assertIsNone(error)
        self.assertEqual((result.x, result.y), cm.SCAN_CENTRE)
        self.assertFalse([step for step in log if isinstance(step, tuple) and step[0] == "swipe"])


if __name__ == "__main__":
    unittest.main()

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

from android import crystal_route, crystal_scan  # noqa: E402
from android.teleport import Card, Stop  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()

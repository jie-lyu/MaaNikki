"""The sticky name-only rule (orchestrator 2026-12-10, decision 1): android.move.bar_glyph's sticky band, the immediate
stop on a distance row, and the restart note (android.name_only_note). Synthetic frames only (no recognizer)."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cv2  # noqa: E402

from android import account, move, name_only_note  # noqa: E402
from android_test_support.hud_frames import bar_frame, bar_obs  # noqa: E402

NAME = "寻找唱诗蓝龙"
KEY = "0123456789abcdef"
NOW = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)
AREA = move.distance_area((130, 228, 115, 25))  # the distance row's place under bar_obs's name box


def kerb(lines, frame=None):
    """bar_frame(1) with ``lines`` grey horizontal stripes across the distance row's place (a kerb under the bar)."""
    frame = bar_frame(1) if frame is None else frame
    for index in range(lines):
        y = AREA[1] + 3 + 6 * index  # two stripes ~0.154 (the square's kerb read 0.150-0.156), three ~0.231
        cv2.line(frame, (AREA[0], y), (AREA[2], y), (200, 200, 200), 2)
    return frame


def run_rt(walk_map="starsea"):
    ref = move.glyph_reference([bar_obs(bar_frame(1))] * 2, NAME)
    return SimpleNamespace(android_bar_glyph=ref, android_walk_map=walk_map, log=lambda *a, **k: None,
                           android_account_key=KEY)


def establish(rt, frames=move.STICKY_CLEAN_FRAMES):
    for _ in range(frames):
        assert move.bar_glyph(rt, bar_obs(bar_frame(1))).name_only


class EdgeFixtureTests(unittest.TestCase):
    def test_the_stripes_give_the_three_bands(self):
        edges = [move.edge_fraction(kerb(n), AREA) for n in (0, 2, 3)]
        self.assertLessEqual(edges[0], move.DISTANCE_EDGE_MAX)
        self.assertTrue(move.DISTANCE_EDGE_MAX < edges[1] <= move.STICKY_EDGE_MAX, edges)
        self.assertGreater(edges[2], move.STICKY_EDGE_MAX, edges)

    def test_fresh_evidence_is_back_at_014(self):
        self.assertEqual((move.DISTANCE_EDGE_MAX, move.STICKY_EDGE_MAX, move.STICKY_CLEAN_FRAMES), (0.14, 0.20, 3))


class StickyBandTests(unittest.TestCase):
    def test_without_established_evidence_the_kerb_is_not_name_only(self):
        rt = run_rt()
        read = move.bar_glyph(rt, bar_obs(kerb(2)))
        self.assertFalse(read.name_only)
        self.assertNotIn("sticky", read.glyph)
        establish(rt, move.STICKY_CLEAN_FRAMES - 1)  # two clean frames are not enough
        self.assertFalse(move.bar_glyph(rt, bar_obs(kerb(2))).name_only)

    def test_after_three_clean_frames_the_kerb_passes_up_to_020(self):
        rt = run_rt()
        establish(rt)
        read = move.bar_glyph(rt, bar_obs(kerb(2)))
        self.assertTrue(read.name_only)
        self.assertTrue(read.glyph["sticky"])
        self.assertFalse(move.bar_glyph(rt, bar_obs(kerb(3))).name_only)  # above STICKY_EDGE_MAX
        shape = move.Shape(NAME, (), True)
        reader = SimpleNamespace(present=lambda frame: True)
        self.assertEqual(move.later_frame_rule(read, reader, shape), ("ok", ""))
        self.assertEqual(move.later_frame_rule(move.bar_glyph(rt, bar_obs(kerb(3))), reader, shape),
                         ("stop", move.NAME_ONLY_LOST))

    def test_kerb_frames_do_not_count_as_clean(self):
        rt = run_rt()
        establish(rt, move.STICKY_CLEAN_FRAMES - 1)
        for _ in range(3):
            move.bar_glyph(rt, bar_obs(kerb(2)))
        self.assertFalse(move.sticky_established(rt, rt.android_bar_glyph))

    def test_only_on_the_same_map_and_reference_and_within_a_walk(self):
        rt = run_rt()
        establish(rt)
        rt.android_walk_map = "miraland"
        self.assertFalse(move.bar_glyph(rt, bar_obs(kerb(2))).name_only)
        rt.android_walk_map = None  # outside a walk (the bell's or the map's frames): fresh evidence only
        self.assertFalse(move.bar_glyph(rt, bar_obs(kerb(2))).name_only)
        rt.android_walk_map = "starsea"
        self.assertTrue(move.bar_glyph(rt, bar_obs(kerb(2))).name_only)
        rt.android_bar_glyph = move.glyph_reference([bar_obs(bar_frame(1))] * 2, NAME)  # a new reference
        self.assertFalse(move.bar_glyph(rt, bar_obs(kerb(2))).name_only)

    def test_clean_frames_outside_a_walk_or_in_transitions_are_not_counted(self):
        rt = run_rt(walk_map=None)
        establish(rt)
        rt.android_walk_map = "starsea"
        self.assertFalse(move.sticky_established(rt, rt.android_bar_glyph))
        for _ in range(3):
            move.bar_glyph(rt, bar_obs(bar_frame(1), kind=move.TRANSITION))
        self.assertFalse(move.sticky_established(rt, rt.android_bar_glyph))

    def test_an_ocr_row_at_the_distance_place_or_a_glyph_mismatch_still_refuses(self):
        rt = run_rt()
        establish(rt)
        row = bar_obs(kerb(2), raw=[(NAME, [130, 228, 115, 25]), ("12", [140, 258, 20, 18])])
        self.assertFalse(move.bar_glyph(rt, row).name_only)
        overlay = bar_obs(kerb(2), raw=[(NAME, [130, 228, 115, 25]), ("▼", [300, 235, 14, 14])])
        self.assertFalse(move.bar_glyph(rt, overlay).name_only)
        other = move.bar_glyph(rt, bar_obs(kerb(2, bar_frame(2))))
        self.assertEqual((other.regions, other.name_only), ((move.GLYPH_MISMATCH,), False))
        reader = SimpleNamespace(present=lambda frame: True)
        self.assertEqual(move.later_frame_rule(other, reader, move.Shape(NAME, (), True)),
                         ("stop", move.TRACKER_CHANGED))

    def test_a_distance_row_on_an_established_run_stops_at_once(self):
        reader = SimpleNamespace(present=lambda frame: True)
        shape = move.Shape(NAME, (), True)
        rt = run_rt()
        before = move.bar_glyph(rt, bar_obs(bar_frame(1), distance=900))
        self.assertEqual(move.later_frame_rule(before, reader, shape), ("stop", move.TRACKER_CHANGED))
        establish(rt)
        after = move.bar_glyph(rt, bar_obs(bar_frame(1), distance=900))
        self.assertEqual(move.later_frame_rule(after, reader, shape), ("stop", move.STICKY_DISTANCE))
        self.assertNotIn(move.STICKY_DISTANCE, move.TEXT_CLASS_LATER)


class RestartNoteTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for target, value in (("android.paths.DATA_ROOT", Path(self.folder.name)), ("android.paths.RESOURCE_ROOT", ROOT)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def noted(self):
        rt = run_rt()
        establish(rt)
        self.assertTrue(name_only_note.write(rt, NOW))
        return rt

    def test_written_only_when_established_on_clean_frames_with_an_account(self):
        rt = run_rt()
        establish(rt, move.STICKY_CLEAN_FRAMES - 1)
        self.assertFalse(name_only_note.write(rt, NOW))
        establish(rt, 1)
        rt.android_account_key = None
        self.assertFalse(name_only_note.write(rt, NOW))
        rt.android_account_key = KEY
        rt.android_walk_map = None
        self.assertFalse(name_only_note.write(rt, NOW))
        rt.android_walk_map = "starsea"
        self.assertTrue(name_only_note.write(rt, NOW))
        note = name_only_note.read(rt, "starsea", NOW + timedelta(minutes=14))
        self.assertEqual((note.name, note.source), (NAME, "note"))
        self.assertLessEqual(move.glyph_score(bar_frame(1), note)[0], move.GLYPH_MAX)

    def test_valid_15_minutes_on_the_same_map_for_the_same_account(self):
        rt = self.noted()
        self.assertIsNotNone(name_only_note.read(rt, "starsea", NOW + timedelta(seconds=name_only_note.NOTE_VALID_S)))
        self.assertIsNone(name_only_note.read(rt, "starsea", NOW + timedelta(seconds=name_only_note.NOTE_VALID_S + 1)))
        self.assertIsNone(name_only_note.read(rt, "miraland", NOW))
        self.assertIsNone(name_only_note.read(rt, None, NOW))
        self.assertIsNone(name_only_note.read(rt, "starsea", NOW - timedelta(minutes=5)))  # dated ahead
        other = SimpleNamespace(android_account_key="fedcba9876543210")
        self.assertIsNone(name_only_note.read(other, "starsea", NOW))
        mine = account.record_path(Path(self.folder.name), KEY, name_only_note.NOTE_NAME)
        theirs = account.record_path(Path(self.folder.name), other.android_account_key, name_only_note.NOTE_NAME)
        theirs.parent.mkdir(parents=True)
        for name in (name_only_note.NOTE_NAME, name_only_note.NOTE_IMAGE):  # copied into another account's folder
            (theirs.parent / name).write_bytes((mine.parent / name).read_bytes())
        self.assertIsNone(name_only_note.read(other, "starsea", NOW))
        path = account.record_path(Path(self.folder.name), KEY, name_only_note.NOTE_NAME)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["established"] = "note"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(name_only_note.read(rt, "starsea", NOW))

    def test_a_run_started_from_the_note_writes_none_until_its_own_clean_frames(self):
        self.noted()
        rt = run_rt()
        note = name_only_note.read(rt, "starsea", NOW)
        rt.android_bar_glyph = note
        rt.android_name_only_sticky = {"map": "starsea", "ref": note, "clean": 0, "source": "note"}
        self.assertFalse(name_only_note.write(rt, NOW))
        self.assertTrue(move.bar_glyph(rt, bar_obs(kerb(2))).name_only)  # sticky from the note
        establish(rt)
        self.assertTrue(name_only_note.write(rt, NOW))

    def burst(self, frames):
        reader = SimpleNamespace(present=lambda frame: True)

        def rule(obs):
            return move.first_frame_rule(obs, reader, "starsea")
        observations = [replace(bar_obs(frame), name_only=False) for frame in frames]
        return [(obs, rule(obs)) for obs in observations], rule

    def start(self, frames, minutes=5):
        self.noted()
        rt = SimpleNamespace(android_bar_glyph=None, android_walk_map="starsea", log=lambda *a, **k: None,
                             android_account_key=KEY)
        burst, rule = self.burst(frames)
        later = NOW + timedelta(minutes=minutes)
        with patch("android.name_only_note._now", return_value=later), patch("android.far_bar._now",
                                                                             return_value=later):
            return rt, move.settle_start(rt, burst, rule)

    def test_a_restart_on_the_kerb_starts_on_the_note(self):
        rt, (obs, judged) = self.start([kerb(2), kerb(2), kerb(2)])
        self.assertEqual(judged[0], "ok", judged)
        self.assertTrue(judged[2].name_only)
        self.assertEqual(rt.android_bar_glyph.source, "note")

    def test_two_of_three_frames_suffice_one_does_not(self):
        rt, (_obs, judged) = self.start([kerb(2), kerb(3), kerb(2)])
        self.assertEqual(judged[0], "ok", judged)
        rt, (_obs, judged) = self.start([kerb(2), kerb(3), kerb(3)])
        self.assertEqual(judged[0], "stop")  # (the fixture's name holds a danger word: refused by its words too)
        self.assertIsNone(rt.android_bar_glyph)

    def test_a_stale_note_or_another_name_starts_nothing(self):
        rt, (_obs, judged) = self.start([kerb(2)] * 3, minutes=16)
        self.assertEqual(judged[0], "stop")
        self.assertIsNone(rt.android_bar_glyph)
        rt, (_obs, judged) = self.start([kerb(2, bar_frame(2))] * 3)
        self.assertEqual(judged[0], "stop")

    def test_an_ocr_row_at_the_distance_place_on_the_start_frames_starts_nothing(self):
        self.noted()
        rt = SimpleNamespace(android_bar_glyph=None, android_walk_map="starsea", log=lambda *a, **k: None,
                             android_account_key=KEY)
        reader = SimpleNamespace(present=lambda frame: True)

        def rule(obs):
            return move.first_frame_rule(obs, reader, "starsea")
        raw = [(NAME, [130, 228, 115, 25]), ("12", [140, 258, 20, 18])]
        burst = [(o, rule(o)) for o in (replace(bar_obs(kerb(2), raw=raw), name_only=False) for _ in range(3))]
        with patch("android.name_only_note._now", return_value=NOW + timedelta(minutes=1)):
            _obs, judged = move.settle_start(rt, burst, rule)
        self.assertEqual(judged[0], "stop")
        self.assertIsNone(rt.android_bar_glyph)


if __name__ == "__main__":
    unittest.main()

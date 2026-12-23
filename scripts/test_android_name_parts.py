"""Risk 557 (the orchestrator 12-11 23:2x, "②"): a start frame on 星海 counts toward the start's 2 of 3 when it reads
the whole name, or when the account's 星海 reference of that name matches its pixels and the one OCR row in the
tracker's box is one whole part of the name; and that reference is written only by a burst that read the whole name
on all of its frames. Synthetic frames only (no recognizer); the boxes and texts are the 12-11 hub reads."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from android import far_bar, move  # noqa: E402
from android_test_support.hud_frames import bar_frame, bar_obs, hud_frame  # noqa: E402

HUB = "深入锈舌巷，与阿轮会合"  # the name tracked on 12-11 (game text)
DISPLAY = "寻找唱诗蓝龙，前往星海之滨"  # a synthetic name with the same structure, drawn by bar_frame
NAME = move.tracker_name(DISPLAY)
BOX = (130, 228, 115, 25)
KEY = "0123456789abcdef"
NOW = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
READER = SimpleNamespace(present=lambda frame: True)


def rule(obs):
    return move.first_frame_rule(obs, READER, "starsea")


def reference():
    ref = move.glyph_reference([bar_obs(bar_frame(1), name=NAME)] * 2, NAME)
    return replace(ref, display=DISPLAY, source="name_only")


def read(text, frame=None, box=BOX, more=()):
    """A frame whose OCR read ``text`` alone in the tracker's box (None: nothing at all), judged by the start's rule."""
    frame = bar_frame(1) if frame is None else frame
    raw = ([] if text is None else [(text, list(box))]) + list(more)
    name = move.tracker_name(text) if text else None
    if name:
        obs = bar_obs(frame, name=name, box=box, raw=raw)
    else:
        obs = move.Observation(frame, "hud", 0.0, regions=(), tracker_rows=(), raw=tuple(raw), name_only=False)
    return obs


class NamePartsTests(unittest.TestCase):
    def test_the_whole_parts(self):
        self.assertEqual(move.name_parts(HUB), ("深入锈舌巷", "与阿轮会合"))
        self.assertEqual(move.name_parts("·" + DISPLAY), ("寻找唱诗蓝龙", "前往星海之滨"))
        self.assertEqual(move.name_parts("深入锈舌，与阿轮会合"), ("与阿轮会合",))  # a part of four is no part
        self.assertEqual(move.name_parts("深入锈舌巷与阿轮会合"), ())  # without punctuation the name has no parts
        self.assertEqual(move.name_parts(""), ())


class PartFrameTests(unittest.TestCase):
    def test_a_whole_part_on_the_names_pixels_counts(self):
        ref = reference()
        for text in ("前往星海之滨", "寻找唱诗蓝龙", "·寻找唱诗蓝龙", " 寻找唱诗蓝龙", "寻找唱诗蓝龙，"):
            with self.subTest(text=text):
                self.assertTrue(move.part_frame(read(text), ref))

    def test_what_still_refuses(self):
        ref = reference()
        cases = {
            "an empty read": read(None),
            "the start of a part": read("寻找唱诗"),
            "a part without its first character": read("找唱诗蓝龙"),
            "across the punctuation": read("唱诗蓝龙前往"),
            "a part of another name": read("与阿轮商讨对策"),
            "another name's part on these pixels": read("与阿轮会合"),
            "a second row in the tracker's box": read("前往星海之滨", more=[("2", [300, 236, 12, 18])]),
            "a whole part on another name's pixels": read("前往星海之滨", frame=bar_frame(2)),
            "a whole part with no bar drawn": read("前往星海之滨", frame=hud_frame()),
        }
        for label, obs in cases.items():
            with self.subTest(label):
                self.assertFalse(move.part_frame(obs, ref))
        self.assertFalse(move.part_frame(read("前往星海之滨"), replace(ref, display="")))  # no display text: never
        self.assertFalse(move.part_frame(read("前往星海之滨"), None))


class StartTests(unittest.TestCase):
    def start(self, observations, stored="ref", walk_map="starsea"):
        ref = reference() if stored == "ref" else stored
        rt = SimpleNamespace(android_bar_glyph=None, android_walk_map=walk_map, log=lambda *a, **k: None,
                             android_account_key=KEY)
        burst = [(obs, rule(obs)) for obs in observations]
        with patch("android.far_bar.name_only_glyph", return_value=ref), \
                patch("android.far_bar.stored_glyph", return_value=None), \
                patch("android.move.restart_note", return_value=None):
            return rt, move.settle_start(rt, burst, rule)

    def test_two_whole_parts_start_on_the_reference(self):
        # the hub's four half reads: 「与阿轮会合」 alone (x 253-258) and 「·深入锈舌巷」 alone, with the name drawn whole
        rt, (_obs, judged) = self.start([read("前往星海之滨", box=(250, 230, 80, 18)), read("·寻找唱诗蓝龙"),
                                         read(None)])
        self.assertEqual(judged[0], "ok", judged)
        self.assertEqual(rt.android_bar_glyph.source, "name_only")
        rt, (_obs, judged) = self.start([read(NAME), read("前往星海之滨"), read(None)])  # a whole read and a part
        self.assertEqual(judged[0], "ok", judged)

    def test_one_part_an_empty_read_another_name_or_no_reference_start_nothing(self):
        cases = {
            "one part, two empty": ([read("前往星海之滨"), read(None), read(None)], "ref", "starsea"),
            "another name read whole": ([read("前往星海之滨"), read("寻找唱诗蓝龙"), read("与阿轮商讨对策")], "ref", "starsea"),
            "no reference": ([read("前往星海之滨"), read("寻找唱诗蓝龙"), read(None)], None, "starsea"),
            "off 星海": ([read("前往星海之滨"), read("寻找唱诗蓝龙"), read(None)], "ref", "miraland"),
            "the reference of another name": ([read("与阿轮会合"), read("深入锈舌巷"), read(None)], "ref", "starsea"),
        }
        for label, (observations, stored, walk_map) in cases.items():
            with self.subTest(label):
                rt, (_obs, judged) = self.start(observations, stored, walk_map)
                self.assertEqual(judged[0], "stop", judged)
                self.assertIsNone(rt.android_bar_glyph)


class WriteTests(unittest.TestCase):
    def burst(self, frames, texts):
        return [(obs, rule(obs)) for obs in (read(t, frame=f) for f, t in zip(frames, texts))]

    def written(self, frames, texts, walk_map="starsea"):
        rt = SimpleNamespace(android_bar_glyph=None, android_walk_map=walk_map, log=lambda *a, **k: None,
                             android_account_key=KEY)
        with tempfile.TemporaryDirectory() as folder, patch("android.paths.DATA_ROOT", Path(folder)), \
                patch("android.far_bar._now", return_value=NOW), \
                patch("android.move.restart_note", return_value=None):
            move.settle_start(rt, self.burst(frames, texts), rule)
            stored = far_bar.name_only_glyph(rt)
            other = far_bar.name_only_glyph(SimpleNamespace(android_account_key="fedcba9876543210"))
            later = far_bar.name_only_glyph(rt, now=NOW + timedelta(days=far_bar.EXPIRY_DAYS, seconds=1))
        return stored, other, later

    def test_three_whole_reads_write_it_with_the_display_text(self):
        stored, other, later = self.written([bar_frame(1)] * 3, [DISPLAY] * 3)
        self.assertIsNotNone(stored)
        self.assertEqual((stored.name, stored.display, stored.source), (NAME, DISPLAY, "name_only"))
        self.assertTrue(move.part_frame(read("前往星海之滨"), stored))
        self.assertIsNone(other)  # per account
        self.assertIsNone(later)  # at most EXPIRY_DAYS old

    def test_what_writes_nothing(self):
        cases = {
            "two whole reads of three": ([bar_frame(1)] * 3, [DISPLAY, DISPLAY, "前往星海之滨"], "starsea"),
            "off 星海": ([bar_frame(1)] * 3, [DISPLAY] * 3, "miraland"),
            "the whole name without its punctuation (no parts)": ([bar_frame(1)] * 3, [NAME] * 3, "starsea"),
            "one frame an outlier": ([bar_frame(1), bar_frame(1), bar_frame(2)], [DISPLAY] * 3, "starsea"),
        }
        for label, (frames, texts, walk_map) in cases.items():
            with self.subTest(label):
                stored, _other, _later = self.written(frames, texts, walk_map)
                if label.startswith("the whole name without"):
                    self.assertTrue(stored is None or move.name_parts(stored.display) == ())
                else:
                    self.assertIsNone(stored)


if __name__ == "__main__":
    unittest.main()

"""The walker's wait record (walking risk 562, android.walk_wait_note): where a joystick text wait's blocking groups
lie and what kind of characters they hold, the jump key's score in a missing-jump-key wait; never the text."""
from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agent"))

from android import move, walk_hud, walk_wait_note  # noqa: E402
from android.move import Goal  # noqa: E402
from android_test_support import hud  # noqa: E402

PLACEHOLDER_UID = "123456789"
NAME_LIKE = "星海旅人甲乙"


def setUpModule():
    hud.pixel_free_frames()


def frame(level=12):
    return np.full((720, 1280, 3), level, np.uint8)


def obs(reason=move.JOYSTICK_TEXT, fragments=(), prompts=(), labels=(), image=None):
    return SimpleNamespace(reason=reason, fragments=tuple(fragments), prompts=tuple(prompts),
                           world_labels=tuple(labels), frame=frame() if image is None else image)


class RecordTests(unittest.TestCase):
    def test_the_record_carries_no_text(self):
        groups = [((150, 670, 215, 700), PLACEHOLDER_UID), ((180, 520, 260, 545), NAME_LIKE)]
        line = walk_wait_note.record(obs(fragments=groups), move.JOYSTICK_TEXT, move.HUD_HIDDEN)
        self.assertIsNotNone(line)
        for text in (PLACEHOLDER_UID, NAME_LIKE):
            self.assertNotIn(text, line)
        self.assertNotRegex(line, r"\d{4,}")  # no digit run longer than a box coordinate
        self.assertFalse(any("一" <= ch <= "鿿" for ch in line))
        lines = []
        walk_wait_note.note(lines.append, obs(fragments=groups), move.JOYSTICK_TEXT, move.HUD_HIDDEN)
        self.assertEqual(lines, [line])

    def test_each_blocking_group_is_placed_and_counted(self):
        groups = [((150, 670, 215, 700), PLACEHOLDER_UID), ((180, 520, 260, 545), NAME_LIKE),
                  ((900, 100, 950, 120), "far away")]
        found = walk_wait_note.blocking(obs(fragments=groups, prompts=[(200, 560, 240, 580)]))
        self.assertEqual([entry["kind"] for entry in found], ["prompt", "text", "text"])
        uid, name = found[1], found[2]
        self.assertEqual((uid["glyphs"], uid["digits"], uid["letters"], uid["cjk"], uid["other"]), (9, 9, 0, 0, 0))
        self.assertEqual((uid["uid_corner"], uid["latency"]), (True, True))
        self.assertEqual((name["glyphs"], name["cjk"], name["uid_corner"], name["latency"]), (6, 6, False, False))
        self.assertNotIn("glyphs", found[0])  # a prompt has no text to count
        self.assertEqual(walk_wait_note.blocking(obs(fragments=[((900, 100, 950, 120), "x")])), [])

    def test_the_corner_luminance(self):
        image = frame(40)
        image[678:720, 0:210] = 10
        self.assertEqual(walk_wait_note.corner_luma(image), 10.0)
        self.assertIsNone(walk_wait_note.corner_luma(None))
        self.assertIsNone(walk_wait_note.corner_luma(SimpleNamespace(where="x")))

    def test_the_jump_key_wait_records_its_score(self):
        line = walk_wait_note.record(obs(f"{move.HUD_HIDDEN}（jump）"), move.JOYSTICK_TEXT, move.HUD_HIDDEN)
        self.assertIn("'wait': 'jump_hidden'", line)
        self.assertIn(f"'threshold': {walk_hud.THRESHOLD}", line)
        self.assertNotIn("groups", line)
        self.assertIsNone(walk_wait_note.record(obs(f"{move.HUD_HIDDEN}（minimap）"), move.JOYSTICK_TEXT,
                                                move.HUD_HIDDEN))
        self.assertIsNone(walk_wait_note.record(obs(move.PICKUP_TEXT), move.JOYSTICK_TEXT, move.HUD_HIDDEN))

    def test_nothing_while_landing(self):
        lines = []
        walk_wait_note.note(lines.append, obs(f"{move.HUD_HIDDEN}（jump）"), move.JOYSTICK_TEXT, move.HUD_HIDDEN,
                            landing=True)
        self.assertEqual(lines, [])


class WalkerTests(unittest.TestCase):
    def test_every_frame_of_a_joystick_text_wait_is_recorded_and_the_first_line_unchanged(self):
        from android_test_support.walk import World, walker
        walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud"] * 4 + [(move.TRANSITION, move.JOYSTICK_TEXT)] * 30)
        result = walk.walk([Goal(0, -30)], (0, 0), 120)
        self.assertEqual(result.transient, "hud_wait")
        details = [text for detail, text in io.logs if detail]
        records = [text for text in details if text.startswith("wait record (risk 562)")]
        self.assertGreater(len(records), 1)
        self.assertIn(f"transition ({move.JOYSTICK_TEXT}): waiting up to {move.HUD_WAIT_S:.0f} s, nothing decided",
                      details)


if __name__ == "__main__":
    unittest.main()

"""Android 星绘图册 like (agent/android/lookbook.py): python scripts/test_android_lookbook.py

The thumb's frames here are made up: a smooth background with the glyph (lookbook.GLYPH) veiled on it, never a
saved frame (other players' photos lie under the real thumbs)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from android import lookbook  # noqa: E402


def background(kind="flat"):
    """A 1280x720 BGR frame: flat, dark, light, a gradient across the slot, or a smooth noisy photo."""
    frame = np.zeros((720, 1280, 3), np.float32)
    if kind == "flat":
        frame[:] = (170, 140, 150)
    elif kind == "dark":
        frame[:] = (90, 60, 45)
    elif kind == "light":
        frame[:] = (225, 212, 218)
    elif kind == "gradient":
        frame[:] = np.linspace(110, 220, 1280, dtype=np.float32)[None, :, None] * np.array([1.0, .9, .95])
    elif kind == "vertical":
        frame[:] = np.linspace(80, 210, 720, dtype=np.float32)[:, None, None] * np.array([.95, 1.0, .9])
    elif kind == "noisy":
        import cv2
        rng = np.random.default_rng(7)
        noise = cv2.GaussianBlur(rng.normal(0, 30, (720, 1280, 3)).astype(np.float32), (0, 0), 3)
        frame[:] = np.clip(np.array([150, 160, 175], np.float32) + noise, 0, 255)
    return frame


def veiled(kind="flat", factor=.65, tint=(1.0, 1.0, 1.0), place=lookbook.THUMB_PLACE, glyph=None):
    """``background(kind)`` with the glyph darkened by ``factor`` (times ``tint`` per B, G, R channel) at ``place``."""
    frame = background(kind)
    glyph = lookbook.GLYPH if glyph is None else glyph
    x, y = place
    h, w = glyph.shape
    region = frame[y:y + h, x:x + w]
    region[glyph > 0] = region[glyph > 0] * factor * np.array(tint, np.float32)
    return np.clip(frame, 0, 255).astype(np.uint8)


def without(rows, cols):
    """The glyph with the given part (rows, columns of its box) left out."""
    glyph = lookbook.GLYPH.copy()
    glyph[rows[0]:rows[1], cols[0]:cols[1]] = 0
    return glyph


class ThumbTests(unittest.TestCase):
    def assertRefused(self, frame, start):
        box, why = lookbook.thumb_unliked(frame)
        self.assertIsNone(box)
        self.assertTrue(why.startswith(start), why)

    def test_the_veiled_thumb_passes_on_any_photo_under_it(self):
        for kind in ("flat", "dark", "light", "gradient", "vertical", "noisy"):
            for factor in (.55, .65, .75):
                with self.subTest(kind=kind, factor=factor):
                    box, why = lookbook.thumb_unliked(veiled(kind, factor))
                    self.assertIsNone(why)
                    self.assertEqual(box, [*lookbook.THUMB_PLACE, 32, 30])

    def test_the_glyph_is_found_within_the_slot_and_not_beyond(self):
        x, y = lookbook.THUMB_PLACE
        for dx, dy in ((6, 0), (-6, 4), (0, -6), (5, 5)):
            box, why = lookbook.thumb_unliked(veiled("gradient", place=(x + dx, y + dy)))
            self.assertIsNone(why)
            self.assertEqual(box[:2], [x + dx, y + dy])
        self.assertRefused(veiled("gradient", place=(x + 12, y)), "the thumb's shape")
        self.assertRefused(veiled("gradient", place=(x, y - 14)), "the thumb's shape")

    def test_no_glyph_or_a_dark_block_is_no_thumb(self):
        self.assertRefused(veiled("flat", factor=1.0), "the thumb's shape")
        block = np.zeros_like(lookbook.GLYPH)
        block[2:28, 3:30] = 1
        self.assertRefused(veiled("noisy", glyph=block), "the thumb's shape")

    def test_an_opaque_or_a_faint_or_a_light_glyph_is_not_the_veil(self):
        for factor in (.3, .88):
            with self.subTest(factor=factor):
                self.assertRefused(veiled("light", factor), "the thumb does not darken")
        self.assertRefused(veiled("dark", 1.4), "the thumb's shape")  # lighter than the ring: the shape inverted

    def test_a_tinted_glyph_is_not_the_grey_veil(self):
        # a gold fill (a guess at the liked look, NEVER SEEN): blue darkened much more than red
        self.assertRefused(veiled("light", 1.0, tint=(.35, .7, .95)), "the thumb is tinted")

    def test_each_part_must_be_veiled(self):
        for name, ((r0, r1), (c0, c1), _sides) in lookbook.PARTS.items():
            with self.subTest(part=name):
                self.assertRefused(veiled("gradient", glyph=without((r0, r1), (c0, c1))), f"the thumb's {name}")

    def test_a_missing_frame_or_a_slot_off_the_frame_is_refused(self):
        self.assertRefused(None, "the frame is missing")
        self.assertRefused(np.zeros((720, 1280), np.uint8), "the frame is missing")
        self.assertIsNone(lookbook.thumb_look(veiled(), place=(1270, 134)))

    def test_the_fitted_bounds(self):
        self.assertEqual((lookbook.THUMB_PLACE, lookbook.THUMB_SLOT, lookbook.SHAPE_MIN), ((463, 134), 6, .75))
        self.assertEqual((lookbook.DARK_RANGE, lookbook.SPREAD_MAX, lookbook.PART_RANGE), ((.45, .80), .25, (.45, .80)))
        self.assertEqual(lookbook.GLYPH.shape, (30, 32))


if __name__ == "__main__":
    unittest.main()

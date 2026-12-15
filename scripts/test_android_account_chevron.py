"""The account gate's minimap clause with a map icon joined to the chevron (agent/android/account.py, risk 734):
python scripts/test_android_account_chevron.py

In a town at night a teal teleport icon lay over the minimap's pivot and the camera cone's 1-2 px edge joined it to the
cyan chevron: one blob, its centroid 8.9 px off the pivot, on every frame, so the account could not be told there. The
account gate (account.hud_hidden) now also reads the chevron on the 3x3-opened cyan mask, only when every HUD element
passes; the plain reading decides first and the walker's reading (minimap.chevron_at_pivot's default) is unchanged.
The two SPOT masks are that place's cyan masks (the 45x45 search box, nothing else of the frame); the other shapes are
made up from the measured sizes."""
from __future__ import annotations

import ast
import inspect
import math
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))
sys.path.insert(0, str(ROOT / "agent"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from android import account, minimap, walk_hud  # noqa: E402

# The cyan masks (HSV 75-105/60-255/100-255) of the search box round the pivot, rows 0-34 (rows 35-44 are empty): two
# refused states (the second after a menu round trip, 8 frames 2 s apart identical) and the readable one between them.
SPOT_REFUSED = """
................................##.......##..|..............................##...........#.
.............................##.............#|............................######.####.....#
............................##############...|............................######.......####
...........................#####...........##|...............................##............
................................##...........|........................#.........##.........
...................................##........|...........................####....##........
..........................##...#####.........|........................##...................
....................####.....................|..................##.........................
..................###........................|..................####.......................
...................###.......................|....................###......................
...................######....................|...........###..##########...................
..........####..###########..................|.........####...############.................
........####....###########..................|.......####....######........................
......####....###............................|......#####.........##.......................
.......#####......####.......................|........#####....####........................
.........####....###.........................|..........####..###..........................
...........#######...........................|.............####............................
.............####............................"""
SPOT_READABLE = """
..............................##........##...|............................##............#..
............................##.............#.|...........................############......
...........................#######....###..##|..........................######........#####
..........................#####............#.|..............................##............#
.......................#........##..........#|.....................#............#.........#
..................................##.........|.........................######.###..........
...................#....##.....###...........|......................##.....................
....................##..............#........|................###..........................
.................####........................|..................###........................
..................###........................|..................######.....................
..........#.......######.....................|.........###...##########....................
........####...############..................|.......####...############...................
......####....#########......................|.....####....####............................
....####....###....##........................|.....######.......###........................
......#####......###.........................|.......#####....###..........................
........####...###...........................|..........#######............................
...........#####.............................|............###..............................
............###.............................."""

SPOT_REFUSED_2 = """
.............................##.........##...|............................##...........##..
...........................##.............#..|..........................#############....#.
..........................#######.....###.##.|..........................#####.........####.
.........................#####...............|.............................###.............
......................#.........#............|.................................#...........
..................................#..........|........................#######.###..........
......................###.....####...........|..................#..##......................
...................##........................|................###..........................
................####.........................|.................###.........................
.................####........................|.................######......................
..........#...#..#######.....................|........####..##########.....................
.......####...############...................|......####....###########....................
.....#####...#########.......................|....####....#####............................
....####...###.....##........................|.....#####......####.........................
......####......####.........................|.......####....####..........................
........####..####...........................|.........###..##.............................
..........######.............................|...........####..............................
............##..............................."""


def rows(text):
    return [row for line in text.strip().splitlines() for row in line.split("|")]


BOX = minimap.CHEVRON_SEARCH
GX, GY = round(minimap.CENTER[0]), round(minimap.CENTER[1])


def hud_frame(mask, seed=0):
    """A 1280x720 frame: noise around 110, every walk_hud element's template in place, the search box grey with
    ``mask`` (a (2*BOX+1)^2 bool array, row 0 at the box's top) in pure cyan."""
    rng = np.random.default_rng(seed)
    image = rng.integers(80, 140, (720, 1280, 3)).astype(np.uint8)
    for name in walk_hud.ELEMENTS:
        template, element_mask, _tint = walk_hud.load(name)
        x0, y0, x1, y1 = walk_hud.window(name)
        image[y0:y1, x0:x1][element_mask] = template[element_mask].astype(np.uint8)
    box = image[GY - BOX:GY + BOX + 1, GX - BOX:GX + BOX + 1]
    box[:] = 110
    box[mask] = (255, 255, 0)
    return image


def from_rows(text):
    mask = np.zeros((2 * BOX + 1, 2 * BOX + 1), bool)
    for y, row in enumerate(rows(text)):
        mask[y, :len(row)] = [ch == "#" for ch in row]
    return mask


def drawn(*shapes):
    """A mask from cv2 drawing calls on pivot-relative pixel coordinates: ("disk", dx, dy, r), ("ring", dx, dy, r,
    thickness), ("rect", dx0, dy0, dx1, dy1) inclusive, ("line", dx0, dy0, dx1, dy1, thickness)."""
    canvas = np.zeros((2 * BOX + 1, 2 * BOX + 1), np.uint8)
    at = lambda dx, dy: (BOX + dx, BOX + dy)  # noqa: E731
    for kind, *a in shapes:
        if kind == "disk":
            cv2.circle(canvas, at(a[0], a[1]), a[2], 1, -1)
        elif kind == "ring":
            cv2.circle(canvas, at(a[0], a[1]), a[2], 1, a[3])
        elif kind == "rect":
            canvas[BOX + a[1]:BOX + a[3] + 1, BOX + a[0]:BOX + a[2] + 1] = 1
        else:
            cv2.line(canvas, at(a[0], a[1]), at(a[2], a[3]), 1, a[4])
    return canvas.astype(bool)


def blobs(mask, kernel=None):
    """(area, centroid's distance to the pivot) of each 8-connected blob, largest first."""
    m = mask.astype(np.uint8) * 255
    if kernel:
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((kernel, kernel), np.uint8))
    n, _labels, stats, centroids = cv2.connectedComponentsWithStats(m)
    return sorted(((int(stats[i, 4]), math.hypot(centroids[i][0] + GX - BOX + .5 - minimap.CENTER[0],
                                                 centroids[i][1] + GY - BOX + .5 - minimap.CENTER[1]))
                   for i in range(1, n)), reverse=True)


def readings(mask):
    frame = hud_frame(mask)
    return minimap.chevron_at_pivot(frame), minimap.chevron_at_pivot(frame, opened=True), account.hud_hidden(frame)


class SpotTests(unittest.TestCase):
    def test_the_masks_are_the_measured_ones(self):
        refused, readable = from_rows(SPOT_REFUSED), from_rows(SPOT_READABLE)
        self.assertEqual((int(refused.sum()), int(readable.sum())), (231, 234))
        area, off = blobs(refused)[0]
        self.assertEqual(area, 148)
        self.assertAlmostEqual(off, 8.9, delta=0.05)
        area, off = next(b for b in blobs(refused, 3) if b[1] <= minimap.CHEVRON_TOLERANCE)
        self.assertEqual(area, 57)
        self.assertAlmostEqual(off, 1.1, delta=0.05)
        self.assertIn((75, 2.2), [(a, round(d, 1)) for a, d in blobs(readable)])
        second = from_rows(SPOT_REFUSED_2)
        self.assertEqual(int(second.sum()), 236)
        self.assertEqual([(a, round(d, 1)) for a, d in blobs(second) if d <= 12], [(157, 8.5)])
        self.assertIn((64, 2.7), [(a, round(d, 1)) for a, d in blobs(second, 3)])

    def test_the_joined_icon_is_refused_plain_and_passes_opened(self):
        for text in (SPOT_REFUSED, SPOT_REFUSED_2):
            self.assertEqual(readings(from_rows(text)), (False, True, ()))

    def test_the_readable_frame_passes_both_readings(self):
        self.assertEqual(readings(from_rows(SPOT_READABLE)), (True, True, ()))

    def test_an_element_failing_keeps_the_minimap_hidden_however_the_opened_mask_reads(self):
        frame = hud_frame(from_rows(SPOT_REFUSED))
        x0, y0, x1, y1 = walk_hud.window("duck")
        frame[y0:y1, x0:x1] = 110
        self.assertTrue(minimap.chevron_at_pivot(frame, opened=True))
        self.assertEqual(account.hud_hidden(frame), ("duck", "minimap"))


class ShapeTests(unittest.TestCase):
    """Made-up shapes at the measured sizes (the chevron about 75 px, an icon about as big, the joining line 1-2 px)."""

    def test_a_two_pixel_bridge_to_an_icon_is_cut(self):
        mask = drawn(("disk", 0, 0, 5), ("disk", 14, -14, 5), ("rect", 5, 0, 15, 1), ("rect", 14, -10, 15, 1))
        self.assertGreater(blobs(mask)[0][1], minimap.CHEVRON_TOLERANCE)
        self.assertEqual(len(blobs(mask)), 1)
        self.assertEqual(readings(mask), (False, True, ()))

    def test_a_narrow_chevron_joined_by_a_line_still_passes(self):
        mask = drawn(("rect", -2, -5, 1, 4), ("disk", 14, -14, 5), ("line", 1, -5, 14, -14, 1))
        self.assertEqual(len(blobs(mask)), 1)
        self.assertEqual(readings(mask), (False, True, ()))

    def test_a_line_alone_is_refused(self):
        mask = drawn(("line", -8, 4, 16, -12, 1), ("line", 16, -12, 16, 6, 1))
        self.assertGreaterEqual(blobs(mask)[0][0], minimap.CHEVRON_MIN_AREA)
        self.assertEqual(readings(mask), (False, False, ("minimap",)))

    def test_an_opened_blob_under_the_area_gate_is_refused(self):
        mask = drawn(("rect", -2, -2, 2, 2), ("line", 3, 0, 20, 0, 1), ("line", 20, 0, 20, -15, 1))
        self.assertGreaterEqual(blobs(mask)[0][0], minimap.CHEVRON_MIN_AREA)
        self.assertEqual(blobs(mask, 3), [(25, blobs(mask, 3)[0][1])])
        self.assertLess(blobs(mask, 3)[0][1], minimap.CHEVRON_TOLERANCE)
        self.assertEqual(readings(mask), (False, False, ("minimap",)))

    def test_an_opened_blob_off_the_pivot_is_refused(self):
        mask = drawn(("rect", 1, -3, 7, 3), ("line", 8, 0, 20, 0, 1), ("line", 20, 0, 20, 12, 1))
        (area, off), = blobs(mask, 3)
        self.assertGreaterEqual(area, minimap.CHEVRON_MIN_AREA)
        self.assertTrue(minimap.CHEVRON_TOLERANCE < off < minimap.CHEVRON_TOLERANCE + 1.5, off)
        self.assertEqual(readings(mask), (False, False, ("minimap",)))

    def test_the_opened_area_gate_and_tolerance_at_their_edges(self):
        tail = (("line", 7, 0, 20, 0, 1), ("line", 20, 0, 20, 12, 1))  # a line away from the pivot: the plain fails
        thirty = drawn(("rect", -2, -3, 2, 2), ("line", 3, 0, 20, 0, 1), ("line", 20, 0, 20, -15, 1))
        twenty_nine = thirty.copy()
        twenty_nine[BOX - 3, BOX - 2] = False  # a corner: the opening keeps every other pixel
        inside, outside = drawn(("rect", 0, -3, 6, 3), *tail), drawn(("rect", 0, -2, 6, 4), *tail)
        for mask, area, at_edge, expected in ((thirty, 30, False, True), (twenty_nine, 29, False, False),
                                              (inside, 49, True, True), (outside, 49, True, False)):
            with self.subTest(area=area, expected=expected):
                (opened_area, off), = blobs(mask, 3)
                self.assertEqual(opened_area, area)
                if at_edge:  # the tolerance pair sits by it; the area pair well inside it
                    self.assertLess(abs(off - minimap.CHEVRON_TOLERANCE), 0.3)
                else:
                    self.assertLess(off, minimap.CHEVRON_TOLERANCE - 2)
                self.assertEqual(readings(mask)[:2], (False, expected))
                self.assertEqual(account.hud_hidden(hud_frame(mask)), () if expected else ("minimap",))

    def test_an_icon_beside_the_pivot_without_the_chevron_is_refused(self):
        mask = drawn(("disk", 8, -3, 5))
        self.assertGreaterEqual(blobs(mask, 3)[0][0], minimap.CHEVRON_MIN_AREA)
        self.assertEqual(readings(mask), (False, False, ("minimap",)))

    def test_a_thin_chevron_the_opening_erases_still_passes_plain(self):
        mask = drawn(("ring", 0, 0, 6, 1))
        self.assertEqual(blobs(mask, 3), [])
        self.assertEqual(readings(mask), (True, False, ()))


class ScopeTests(unittest.TestCase):
    def calls(self, frame):
        """hud_hidden on ``frame`` and the keyword arguments of each chevron_at_pivot call it made."""
        from unittest.mock import patch
        with patch.object(minimap, "chevron_at_pivot", wraps=minimap.chevron_at_pivot) as reading:
            hidden = account.hud_hidden(frame)
        return hidden, [call.kwargs for call in reading.call_args_list]

    def test_the_opened_reading_is_asked_only_after_the_plain_one_fails_with_every_element_passing(self):
        refused, readable = hud_frame(from_rows(SPOT_REFUSED)), hud_frame(from_rows(SPOT_READABLE))
        self.assertEqual(self.calls(refused), ((), [{}, {"opened": True}]))
        self.assertEqual(self.calls(readable), ((), [{}]))
        x0, y0, x1, y1 = walk_hud.window("jump")
        refused[y0:y1, x0:x1] = 110
        self.assertEqual(self.calls(refused), (("jump", "minimap"), [{}]))


    def test_the_walkers_reading_is_the_plain_one(self):
        parameter = inspect.signature(minimap.chevron_at_pivot).parameters["opened"]
        self.assertEqual((parameter.kind, parameter.default), (inspect.Parameter.KEYWORD_ONLY, False))
        frame = hud_frame(from_rows(SPOT_REFUSED))
        self.assertFalse(minimap.chevron_at_pivot(frame))  # as the walk, the teleport and the tools call it
        self.assertFalse(minimap.MinimapReader.present(frame))

    def test_only_the_account_gate_and_the_map_tap_ask_for_the_opened_reading(self):
        # risk 566 C (orchestrator 12-15 19:15): move.classify (Verdict.map_tap) and map_tap.MapTapReader, both only for the
        # map-opening minimap tap (scripts/test_android_map_tap.py pins that path)
        callers = []
        for folder in ("agent", "scripts"):
            for path in sorted((ROOT / folder).rglob("*.py")):
                if path.name.startswith("test_"):
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    name = getattr(node, "func", None)
                    name = getattr(name, "attr", None) or getattr(name, "id", None)
                    if name == "chevron_at_pivot" and any(k.arg == "opened" for k in node.keywords):
                        callers.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(callers, ["agent/android/account.py", "agent/android/map_tap.py", "agent/android/move.py"])


if __name__ == "__main__":
    unittest.main()

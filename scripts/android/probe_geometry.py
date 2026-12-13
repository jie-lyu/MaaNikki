"""The guarded taps' box geometry (refactor stage 9, moved verbatim from scripts/android/probe.py, which re-exports
every name): one-pixel point boxes, unions, containment, overlaps, the same OCR block read twice, a point's distance
to a box, a box's edges. Pure: imports only math, reads no word list, no recognizer, no device and no other module of
the probe; probe_layers.py and probe_survey.py build on it."""
from __future__ import annotations

import math


def _overlap(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _point_box(point) -> list[int]:
    return [int(point[0]), int(point[1]), 1, 1]


def _box_distance(point, box) -> float:
    """The distance from ``point`` to the nearest pixel of ``box`` (0 inside it)."""
    x, y, w, h = box
    dx = max(x - point[0], 0, point[0] - (x + w - 1))
    dy = max(y - point[1], 0, point[1] - (y + h - 1))
    return math.hypot(dx, dy)


def _union(a, b) -> list[int]:
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    return [x0, y0, max(a[0] + a[2], b[0] + b[2]) - x0, max(a[1] + a[3], b[1] + b[3]) - y0]


def _edges(box) -> tuple:
    x, y, w, h = box
    return x, y, x + w, y + h


def _same_block(a, b) -> bool:
    """Two OCR boxes of one block read in two overlapping regions: their overlap covers half the smaller box."""
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return width > 0 and height > 0 and width * height >= .5 * min(a[2] * a[3], b[2] * b[3])


def _inside(box, roi) -> bool:
    return roi[0] <= box[0] and roi[1] <= box[1] and box[0] + box[2] <= roi[0] + roi[2] \
        and box[1] + box[3] <= roi[1] + roi[3]

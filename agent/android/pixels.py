"""Pixel measures shared by the Android page tasks (no recognition, no input)."""
from __future__ import annotations

import cv2


def hsv_fraction(frame, box, lower, upper) -> float:
    """The share of the pixels of ``box`` (x, y, w, h) on ``frame`` (BGR) whose HSV lies within ``lower``..``upper``."""
    x, y, w, h = box
    hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    return cv2.countNonZero(cv2.inRange(hsv, lower, upper)) / (w * h)

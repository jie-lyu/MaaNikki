"""Shared by the position tracker's test files (test_android_walk_track*.py): the fast-frame tick, a run's speed,
a step along a bearing."""
from __future__ import annotations

import math

TICK_S = 1 / 13  # the steered push's fast-frame rate
RUN_U_S = 6.5  # inside the measured 6.5-7.2 u/s on the full ring


def bearing_step(bearing: float, distance: float) -> tuple:
    b = math.radians(bearing)
    return (distance * math.sin(b), -distance * math.cos(b))

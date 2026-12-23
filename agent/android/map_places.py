"""Point names and the place-name banner, moved verbatim from android.teleport (which re-exports every name here: the
same objects), below android.teleport so that android.move and android.far_bar read them without importing it (lead
118 cut the far_bar / move / name_only_note / teleport import cycle): STARSEA_MAP (星海's navigation map id), DOTS,
squash, point_name (a point name as compared), ARRIVAL_BANNER_ZONE, place_names and banner_row.

A LIBRARY leaf: imports json and re; place_names reads resource/navigation/checkpoints.json through android.paths
inside the function, as it did in teleport (whether that may become a top-level import is for the device / paths /
target cycle's cut to decide).
"""
from __future__ import annotations

import json
import re

STARSEA_MAP = "starsea"  # the navigation map id of 星海 (move.NAME_ONLY_MAPS)
DOTS = "·•・‧∙⋅."


def squash(text) -> str:
    return re.sub(r"\s", "", str(text or ""))


def point_name(text) -> str:
    """A point name as compared: whitespace aside, every middle dot as 「·」."""
    return "".join("·" if ch in DOTS else ch for ch in squash(text))


# Game 3.0's place-name banner on arriving by 传送 (12-06 00:02, 星梦群屿·主岛: 「星梦群屿·主岛」 [556,141,168,28] over the
# HUD, with 大喵's bell remark under it; gone a few seconds later).
ARRIVAL_BANNER_ZONE = (440, 110, 840, 200)  # x0, y0, x1, y1: the banner row inside, its centre within 40 px of x 640


def place_names() -> frozenset:
    """Every point name of resource/navigation/checkpoints.json (point_name), the names a place-name banner shows."""
    from android.paths import RESOURCE_ROOT
    data = json.loads((RESOURCE_ROOT / "resource" / "navigation" / "checkpoints.json").read_text(encoding="utf-8"))
    return frozenset(point_name(record["name"]) for points in data["maps"].values() for record in points)


def banner_row(box) -> bool:
    """``box`` lies inside ARRIVAL_BANNER_ZONE, centred on the screen (within 40 px of x 640)."""
    x0, y0, x1, y1 = ARRIVAL_BANNER_ZONE
    x, y, w, h = box
    return x0 <= x and y0 <= y and x + w <= x1 and y + h <= y1 and abs(x + w / 2 - 640) <= 40

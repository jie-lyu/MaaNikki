"""Composed HUD frames for the walking HUD readers (moved verbatim from test_android_walk_hud.py): ``hud_frame``, the
quest bar's ``bar_frame`` and its observation ``bar_obs``; used by test_android_walk_hud, name_parts and sticky_name."""
from __future__ import annotations

import cv2
import numpy as np

from android import move, walk_hud
from android.minimap import CENTER


def hud_frame(seed=0, background=110):
    """A 1280x720 frame: noise around ``background``, every element's template pixels in place, the chevron."""
    rng = np.random.default_rng(seed)
    frame = rng.integers(background - 30, background + 30, (720, 1280, 3)).astype(np.uint8)
    for name in walk_hud.ELEMENTS:
        template, mask, _tint = walk_hud.load(name)
        x0, y0, x1, y1 = walk_hud.window(name)
        patch_ = frame[y0:y1, x0:x1]
        patch_[mask] = template[mask].astype(np.uint8)
    cv2.circle(frame, (round(CENTER[0]), round(CENTER[1])), 6, (255, 255, 0), -1)
    return frame


def bar_frame(name_seed, dx=0, background=90, frame=None, backing=None):
    """A frame with a quest name drawn as white strokes at the bar's place (shifted by ``dx``); ``backing``: the
    translucent dark band the game draws behind the tracker's text rows (max channel ~110-130 between the strokes even
    on bright ground, 12-07 frames by the 星忆晶树; the ground above and below the rows stays bright), a grey level."""
    frame = hud_frame() if frame is None else frame.copy()
    frame[220:300, 100:380] = background
    rng = np.random.default_rng(name_seed)
    x = 135 + dx
    strokes = []
    for _char in range(6):  # six "characters" of random strokes
        for _stroke in range(4):
            a = (x + int(rng.integers(0, 14)), 232 + int(rng.integers(0, 16)))
            b = (x + int(rng.integers(0, 14)), 232 + int(rng.integers(0, 16)))
            strokes.append((a, b))
        x += 18
    if backing is not None:
        frame[229:251, 131 + dx:x + 2] = backing
    for a, b in strokes:
        cv2.line(frame, a, b, (250, 250, 250), 2)
    return frame


def bar_obs(frame, name="寻找唱诗蓝龙", box=(130, 228, 115, 25), kind="hud", distance=None, raw=None):
    rows = [(name, list(box))] + ([(move.TRACKER_DISTANCE, [128, 256, 60, 20])] if distance else [])
    regions = tuple(entry for entry, _box in rows)
    raw = tuple(raw if raw is not None else [(name, list(box))])
    return move.Observation(frame, kind, 0.0, regions=regions, tracker_rows=tuple(rows), raw=raw,
                            name_only=distance is None, quest_distance=distance)

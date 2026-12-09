"""星绘图册 on the Android client: the like (D; the maintainer approved one like on 2026-12-09, the orchestrator set
its bounds on 2026-12-10; page track leads 53 and 55).

The thumb's judgement, ``thumb_unliked``: the like thumb at the top right of the first card of the first screen, as
it shows on a card not liked yet. The thumb is translucent: a dark glyph laid over the card's photo, so its colours
follow the photo (12-10 06:41 dark blue on a dark photo, 07:09 grey on a light one; a template cut from one frame's
colours scored 0.83 on the other). What stays is how it darkens what lies under it: on log luminance the glyph is
a fixed amount darker than a ring around it (an offset that a correlation coefficient ignores), by about the same
factor on each colour channel (a grey veil keeps the photo's hue). So the thumb is told by
- the shape: the normalised correlation of log luminance with GLYPH (inside dark, ring light, the gap between the
  cuff and the palm light) at least SHAPE_MIN at its best place within the first card's slot (THUMB_SLOT);
- the darkening: the inside's mean luminance over the ring's within DARK_RANGE (seen 0.52-0.73);
- the veil's neutrality: the spread of that factor over B, G and R at most SPREAD_MAX (seen 0.003-0.20; non-thumb
  places that pass the first two: 0.35);
- the parts: the cuff bar and the thumb's tip each darker than the pixels beside them within PART_RANGE.
Fitted on the two saved frames (12-10 06:41 and 07:09), every card's thumb on them: 10 of 11 pass (the one refused
lies across a photo's edge, shape 0.74), no other place of either frame passes (best other shapes 0.74-0.77 with a
darkening of 0.73-0.99 or a spread of 0.08-0.35); cards still fading in (darkening 0.83-0.87) are refused; over 31
frames of other pages (camera, exchange, menu, HUD) no place passes (four passed the first three, not the parts).
The liked look has never been seen (NEVER SEEN: the first like is its survey).
"""
from __future__ import annotations

import numpy as np

# The glyph's box on the 1280x720 frame (32 x 30, the template lookbook_like.png's own pixels, '#' the glyph), its
# top-left at (463, 134) on the first card on both frames; the empty rows and columns hold the ring around it.
GLYPH_ROWS = (
    "................................",
    "................................",
    "................................",
    "................................",
    "................................",
    "................................",
    "................##..............",
    "...............####.............",
    "...............####.............",
    "...............####.............",
    "...............####.............",
    "...............####.............",
    "...............###..............",
    "..............###...............",
    "............######..............",
    ".......##..##########...........",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..################.....",
    ".......##..###############......",
    "................................",
    "................................",
    "................................",
    "................................",
)
THUMB_PLACE = (463, 134)  # where the glyph box lay on the first card on both frames
THUMB_SLOT = 6  # px the glyph may lie off THUMB_PLACE either way
SHAPE_MIN = .75
DARK_RANGE = (.45, .80)
SPREAD_MAX = .25
# Two thin parts of the glyph, each darker than the light pixels right beside it by the same veil (the cuff bar and
# the thumb's tip; rows, columns of the glyph's box): seen 0.51-0.74 and 0.61-0.66 on thumbs, 0.90-1.06 at the
# places of other pages that pass the shape (12-10 camera, exchange and photo frames; one place on a 星绘图册 photo).
PARTS = {"cuff": ((16, 25), (7, 9), ((5, 6), (9, 11))), "tip": ((7, 12), (15, 19), ((13, 14), (20, 21)))}
PART_RANGE = DARK_RANGE
LOG_OFFSET = 8.0  # log(value + 8): dark photos do not blow the ratios up


def _masks():
    import cv2
    glyph = np.array([[c == "#" for c in row] for row in GLYPH_ROWS], dtype=np.uint8)
    k3 = np.ones((3, 3), np.uint8)
    inner = cv2.erode(glyph, k3)
    ring = cv2.dilate(glyph, k3, iterations=2) - glyph
    return glyph, inner, ring


GLYPH, INNER, RING = _masks()


def _measure(crop, inner, ring):
    """(darkening, spread) of a glyph-sized BGR crop: inside over ring on luminance, and the spread of the per-channel
    factors (log space)."""
    import cv2
    grey = np.log(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32) + LOG_OFFSET)
    dark = float(np.exp(grey[inner > 0].mean() - grey[ring > 0].mean()))
    channels = np.log(crop.astype(np.float32) + LOG_OFFSET)
    factors = channels[inner > 0].mean(0) - channels[ring > 0].mean(0)
    return dark, float(factors.max() - factors.min())


def thumb_look(frame, place=THUMB_PLACE, slot=THUMB_SLOT):
    """The thumb's measures in the slot around ``place`` (the glyph box's top-left): a dict with
    ``box`` (the glyph's box [x, y, w, h] at the best shape), ``shape``, ``dark`` and ``spread``; None when the frame
    is missing or the slot leaves it."""
    import cv2
    if frame is None or getattr(frame, "ndim", 0) != 3:
        return None
    h, w = GLYPH.shape
    x0, y0 = place[0] - slot, place[1] - slot
    x1, y1 = x0 + w + 2 * slot, y0 + h + 2 * slot
    if x0 < 0 or y0 < 0 or y1 > frame.shape[0] or x1 > frame.shape[1]:
        return None
    window = frame[y0:y1, x0:x1]
    grey = np.log(cv2.cvtColor(window, cv2.COLOR_BGR2GRAY).astype(np.float32) + LOG_OFFSET)
    support = ((INNER | RING) * 255).astype(np.uint8)
    scores = cv2.matchTemplate(grey, RING.astype(np.float32), cv2.TM_CCOEFF_NORMED, mask=support)
    scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _low, shape, _at_low, (dx, dy) = cv2.minMaxLoc(scores)
    crop = window[dy:dy + h, dx:dx + w]
    dark, spread = _measure(crop, INNER, RING)
    return {"box": [x0 + dx, y0 + dy, w, h], "shape": float(shape), "dark": dark, "spread": spread,
            "parts": _parts(crop)}


def _parts(crop) -> dict:
    """Each of PARTS' luminance over the mean of its two side bands (log space, as the darkening)."""
    import cv2
    grey = np.log(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32) + LOG_OFFSET)
    out = {}
    for name, ((r0, r1), (c0, c1), sides) in PARTS.items():
        side = np.concatenate([grey[r0:r1, a:b].ravel() for a, b in sides])
        out[name] = float(np.exp(grey[r0:r1, c0:c1].mean() - side.mean()))
    return out


def thumb_refusal(look) -> str | None:
    """Why ``look`` (thumb_look) is not the not-yet-liked thumb, or None when it is."""
    if look is None:
        return "the frame is missing"
    if look["shape"] < SHAPE_MIN:
        return f"the thumb's shape is not found in the first card's place (best {look['shape']:.2f})"
    if not DARK_RANGE[0] <= look["dark"] <= DARK_RANGE[1]:
        return f"the thumb does not darken the photo as a not-yet-liked thumb does ({look['dark']:.2f})"
    if look["spread"] > SPREAD_MAX:
        return f"the thumb is tinted, not a grey veil ({look['spread']:.2f})"
    for name, value in look["parts"].items():
        if not PART_RANGE[0] <= value <= PART_RANGE[1]:
            return f"the thumb's {name} is not veiled as a not-yet-liked thumb's ({value:.2f})"
    return None


def thumb_unliked(frame):
    """``(box, refusal)``: the first card's thumb as not liked yet (its glyph box, refusal None), or (None, why not)."""
    look = thumb_look(frame)
    refusal = thumb_refusal(look)
    return (look["box"], None) if refusal is None else (None, refusal)

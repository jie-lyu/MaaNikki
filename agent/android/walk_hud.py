"""The open-world HUD positively recognised from pixels, without OCR (the walk's screen rule since 2026-12-07).

The maintainer adopted this rule on 2026-12-07 at 00:55 ("采用"): a frame a step (or another touch on the open world)
is decided on must show the HUD's own controls exposed. Each element is a masked template cut from real frames by
scripts/android/walk_hud_templates.py (lead 28's evaluation, 2026-12-06): over 160 clean game-3.0 open-world frames,
the pixels whose per-pixel p95 deviation from the median is at most MASK_P95 levels make the mask (the icon's own
opaque pixels; everything the scene shows through is left out); the PNG keeps the median there and pure green
(0, 255, 0) elsewhere, the page track's convention for masked templates (actions.py). Scored here directly with
numpy, like android.minimap.chevron_at_pivot: the mean over the mask of the largest channel difference, the best of
every offset within SEARCH_PX; an element passes at most THRESHOLD. Elements with coloured pixels (template max
channel minus min channel above TINT_SPREAD on at least TINT_MIN_PX mask pixels) also score that tinted subset alone,
at most TINT_THRESHOLD: a white veil over a coloured icon shows there first.

Elements (ELEMENTS, x0, y0, x1, y1 on the 1280x720 frame, before PAD_PX): the duck, the three buttons right of the
minimap (the second one, mapbtn_b, not required since 2026-12-07: it animates; see OPTIONAL), the jump key, the five
shortcut icons, and the bell (only for a bell press: BELL). The minimap's own check is
the cyan chevron at its pivot (android.minimap.chevron_at_pivot), outside this module. None of the boxes comes near
either UID area (the HUD's bottom-left corner, the 美鸭梨 menu's profile panel; checked by the generator and the tests).

Lead 28's numbers (report in .build/tools/l28, local): held-out clean 3.0 frames 221/228 pass, 2.x frames 476/484;
whole-frame dimming 10/17/30 %, white veils 15/25/35 %, a dark veil, a blue vignette and an opaque panel over the
top-left corner or the jump key each 80/80 refused. What it cannot see (risks 426-428): the idle joystick draws
nothing, so a panel over it alone is not recognised; an undimmed card in the middle touching no element; a white
translucent layer over the white jump key or shortcut icons alone.
"""
from __future__ import annotations

from pathlib import Path

ELEMENTS = {
    "duck": (32, 17, 82, 69),
    "mapbtn_a": (261, 21, 308, 62),
    "mapbtn_b": (258, 84, 308, 135),
    "mapbtn_c": (335, 27, 374, 56),
    "jump": (938, 492, 1001, 578),
    "sc_638": (638, 37, 676, 62),
    "sc_852": (852, 37, 883, 60),
    "sc_991": (991, 37, 1028, 59),
    "sc_1064": (1064, 37, 1100, 61),
    "sc_1133": (1133, 37, 1173, 59),
    "bell": (602, 599, 627, 628),
}
BELL = "bell"
# Not required: the bell (only for its press) and mapbtn_b, the second button right of the minimap (lead 34,
# 2026-12-07): in the maintainer's preview run at 10:45 in the city it showed a blue glow ring and swayed and tilted
# between captures of one scene (scores 9.6-27.9 on six frames, the other nine elements at most 6.2), beyond
# SEARCH_PX. Over lead 28's 1892 recorded frames it never failed alone (where the other nine pass it scores at most
# 9.54), and the synthetic layers refuse exactly as many frames without it; what is lost is a panel over that button
# alone (risk 447). Its template stays for diagnostics (scores).
OPTIONAL = (BELL, "mapbtn_b")
REQUIRED = tuple(name for name in ELEMENTS if name not in OPTIONAL)  # every deciding frame; the bell only for its press
PAD_PX = 4
SEARCH_PX = 2
# The jump key also passes up to JUMP_DROP_PX lower (risk 530, walking lead 61, the orchestrator 12-10 12:1x): on
# 12-10 after the game put the character back on the shore from the water (星海, route 5's point 17, 11:56:24) and
# still at 12:08 (four captures 20 s apart, by then game night) the game drew the whole lower-right cluster 6-7 px
# lower (the jump key 7, both skill keys 6-7; the top-left elements and the shortcut row in place), the key itself
# unchanged (2.2 at +7 px, 76.9 at its place). The search stays +-SEARCH_PX sideways and upwards; the in-air icon (the
# float glyph) matches the figure nowhere within +-20 px (61-93). Over today's 2517 saved walk frames only the six
# frames of that state changed (missing -> present), none the other way.
JUMP_DROP_PX = 7
SEARCH = {"jump": (-SEARCH_PX, SEARCH_PX, -SEARCH_PX, SEARCH_PX + JUMP_DROP_PX)}  # dx0, dx1, dy0, dy1 (inclusive)
THRESHOLD = 12.0
TINT_THRESHOLD = 16.0
TINT_SPREAD = 40
TINT_MIN_PX = 50
MASK_P95 = 10  # the generator's mask rule (documented here, applied there)
GREEN = (0, 255, 0)  # BGR: masked out
TEMPLATE_DIR = ("resource_android", "image", "android", "walk_hud")
# Both UID areas (x0, y0, x1, y1): the HUD's bottom-left corner and the menu's profile panel, with margin.
UID_AREAS = ((0, 640, 300, 720), (900, 280, 1180, 345))

_cache = {}


def template_dir() -> Path:
    from android.paths import RESOURCE_ROOT
    return RESOURCE_ROOT.joinpath(*TEMPLATE_DIR)


def window(name):
    """The element's template window (x0, y0, x1, y1): its box padded by PAD_PX."""
    x0, y0, x1, y1 = ELEMENTS[name]
    return x0 - PAD_PX, y0 - PAD_PX, x1 + PAD_PX, y1 + PAD_PX


def outside_uid_areas(box) -> bool:
    x0, y0, x1, y1 = box
    return all(x1 <= a[0] or a[2] <= x0 or y1 <= a[1] or a[3] <= y0 for a in UID_AREAS)


def _read(path):
    import cv2
    import numpy as np
    try:
        data = np.fromfile(str(path), dtype=np.uint8)  # not cv2.imread: a non-ASCII install path on Windows
    except OSError:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def load(name, folder=None):
    """``(template int16 HxWx3, mask bool HxW, tint mask bool HxW or None)`` of element ``name``; None when its PNG is
    missing or does not have the window's size (the element then fails: nothing is decided without it)."""
    import numpy as np
    folder = Path(folder) if folder is not None else template_dir()
    key = (str(folder), name)
    if key not in _cache:
        image = _read(folder / f"{name}.png")
        x0, y0, x1, y1 = window(name)
        if image is None or image.shape != (y1 - y0, x1 - x0, 3):
            _cache[key] = None
        else:
            mask = ~np.all(image == np.array(GREEN, np.uint8), axis=2)
            template = image.astype(np.int16)
            tint = ((template.max(axis=2) - template.min(axis=2)) > TINT_SPREAD) & mask
            _cache[key] = (template, mask, tint if int(tint.sum()) >= TINT_MIN_PX else None)
    return _cache[key]


def score(frame, name, folder=None):
    """``(score, tint score or None)`` of element ``name`` on ``frame`` (1280x720 BGR): the best offset within
    SEARCH_PX (the element's SEARCH entry when it has one); ``(inf, None)`` when the frame or the template is
    unusable."""
    import numpy as np
    loaded = load(name, folder)
    shape = getattr(frame, "shape", None)
    if loaded is None or shape is None or tuple(shape) != (720, 1280, 3):
        return float("inf"), None
    template, mask, tint = loaded
    x0, y0, x1, y1 = window(name)
    h, w = mask.shape
    best, best_tint = float("inf"), None
    dx0, dx1, dy0, dy1 = SEARCH.get(name, (-SEARCH_PX, SEARCH_PX, -SEARCH_PX, SEARCH_PX))
    for dy in range(dy0, dy1 + 1):
        for dx in range(dx0, dx1 + 1):
            top, left = y0 + dy, x0 + dx
            if top < 0 or left < 0 or top + h > 720 or left + w > 1280:
                continue
            diff = np.abs(frame[top:top + h, left:left + w].astype(np.int16) - template).max(axis=2)
            value = float(diff[mask].mean())
            if value < best:
                best = value
                best_tint = float(diff[tint].mean()) if tint is not None else None
    return best, best_tint


DIAGNOSTIC = tuple(name for name in ELEMENTS if name != BELL)  # scores()'s default: every element but the bell


def scores(frame, names=DIAGNOSTIC, folder=None) -> dict:
    """``{name: (score, tint)}`` for ``names``."""
    return {name: score(frame, name, folder) for name in names}


def missing(frame, *, bell=False, folder=None) -> tuple:
    """The elements that are not positively present and exposed on ``frame`` (empty: the HUD passes): REQUIRED, plus
    BELL when ``bell``. A tinted element fails on either score."""
    names = REQUIRED + ((BELL,) if bell else ())
    failed = []
    for name, (value, tint) in scores(frame, names, folder).items():
        if not value <= THRESHOLD or (tint is not None and not tint <= TINT_THRESHOLD):
            failed.append(name)
    return tuple(failed)

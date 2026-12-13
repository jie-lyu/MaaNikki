"""The quest bar's name glyph reference and the sticky name-only state, moved verbatim from android.move (which
re-exports every name here: the same objects), below android.move so that android.far_bar and android.name_only_note
read them without importing it (lead 118 cut the far_bar / move / name_only_note / teleport import cycle).

- BarGlyph (a frozen dataclass: pure data) and GLYPH_MIN_PX, the fewest mask pixels a reference may hold.
- The sticky name-only rule: its constants, _sticky / sticky_established / established_on_clean (readers) and
  note_clean (the counter). The state lives on the runtime object ``rt`` (rt.android_name_only_sticky, read against
  rt.android_walk_map), never in this module: the module holds no mutable global.

A LIBRARY leaf: imports dataclasses only.
"""
from __future__ import annotations

from dataclasses import dataclass

# The fewest pixels of a glyph reference's mask (android.move's glyph rule: the comment above its GLYPH_* constants).
GLYPH_MIN_PX = 40


@dataclass(frozen=True)
class BarGlyph:
    name: str  # the quest name (tracker_name form; a wrapped name joined)
    lines: tuple  # the name's rows as the tracker shows them (one, or two for a wrapped name)
    origin: tuple  # (x0, y0) of the window on the frames it was built from
    median: object  # HxWx3 uint8
    mask: object  # HxW bool
    last: tuple  # the last name row's box relative to origin (x, y, w, h): where its distance row is (distance_area)
    # "run": this run's exact reads; "record": the account's stored glyph (android.far_bar); "note": the restart note
    # (android.name_only_note); "name_only": the account's 星海 reference (android.far_bar.name_only_glyph, risk 557)
    source: str = "run"
    display: str = ""  # the name as OCR read it whole with its punctuation (risk 557's whole parts); "" when unknown


# The sticky name-only rule (orchestrator 2026-12-10, decision 1; replaces lead 50's one-night 0.17 of risk 508). Fresh
# evidence of a name-only bar keeps DISTANCE_EDGE_MAX (0.14). Within one run, once name-only has been established on
# this map on clean evidence (STICKY_CLEAN_FRAMES frames whose name pixels matched the run's glyph reference with no
# OCR row at the distance place and the edge ratio at most DISTANCE_EDGE_MAX), a later frame of the same run, the same
# map (rt.android_walk_map, set by Walker.walk) and the same reference counts as name-only with the edge ratio up to
# STICKY_EDGE_MAX, everything else unchanged: the glyph must match, no OCR row in the distance area, no distance row read,
# no further tracker row, no overlay glyph over the tracker. A distance row read on such a run stops at once
# (STICKY_DISTANCE, not a text-class reason); a glyph mismatch (TRACKER_CHANGED), a ratio above STICKY_EDGE_MAX or a
# broken bar structure (NAME_ONLY_LOST) stop as before. A restart within NOTE_VALID_S on the same map starts on the
# account's note (android.name_only_note, settle_start) when START_EXACT of the start frames match its glyph by this
# same rule. The state (rt.android_name_only_sticky): {"map", "ref" (the BarGlyph object), "clean" (count), "source"
# ("clean" or "note")}.
STICKY_EDGE_MAX = 0.20
STICKY_CLEAN_FRAMES = 3
STICKY_DISTANCE = "只显示名字的任务栏下面读到了距离（追踪的任务可能就在这张地图上），已停止所有输入"


def _sticky(rt, ref):
    """The run's sticky state when it belongs to the walk's map and to ``ref`` (the run's current reference)."""
    state = getattr(rt, "android_name_only_sticky", None)
    walk_map = getattr(rt, "android_walk_map", None)
    if not isinstance(state, dict) or walk_map is None or state.get("map") != walk_map or state.get("ref") is not ref:
        return None
    return state


def sticky_established(rt, ref) -> bool:
    """Name-only established for this run, map and reference: STICKY_CLEAN_FRAMES clean frames, or the restart note."""
    state = _sticky(rt, ref)
    return state is not None and (state["clean"] >= STICKY_CLEAN_FRAMES or state["source"] == "note")


def established_on_clean(rt, ref) -> bool:
    """Established on this run's own clean frames (what the restart note may record; a note never re-notes itself)."""
    state = _sticky(rt, ref)
    return state is not None and state["clean"] >= STICKY_CLEAN_FRAMES


def note_clean(rt, ref) -> None:
    """One clean name-only frame on the walk's map against ``ref``: counted (a new map or reference starts again)."""
    walk_map = getattr(rt, "android_walk_map", None)
    if walk_map is None:
        return
    state = _sticky(rt, ref)
    if state is None:
        state = {"map": walk_map, "ref": ref, "clean": 0, "source": "clean"}
        rt.android_name_only_sticky = state
    state["clean"] += 1

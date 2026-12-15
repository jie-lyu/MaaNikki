"""The background check's readings of the game and of the Mac (refactor stage 9 part 4, moved verbatim from
scripts/android/probe.py, which re-exports every name): whether the game shows its HUD (hud_state, with the quit
dialog's veto and the calendar label's position), the window server's list of the emulator's windows and what covers
them (mac_window_state, read-only), and how much two frames differ (frame_change). Sends nothing: the bgcheck sampling
that taps (background_sample ... _sample_input) stays in the probe beside guarded_attempt. Imports only tool_recognizer
of the probe's modules (scripts/test_android_probe_split.py pins the direction)."""
from __future__ import annotations

import sys
from pathlib import Path

from tool_recognizer import _find_error


# The mobile HUD's shortcut row carries text labels (换装 at its right end, 奇想日历 among them). The quit
# confirmation (opened by BACK in the open world) leaves that row visible behind it, so it is vetoed on the same frame.
HUD_CHECK = {
    "AndroidProbe_HudLabels": {"recognition": {"type": "OCR", "param": {"roi": [600, 55, 680, 40], "expected": ["换装"]}}},
    "AndroidProbe_QuitDialog": {"recognition": {"type": "OCR", "param": {
        "roi": [440, 160, 400, 80], "expected": ["退出游戏"]}}},
    "AndroidProbe_QuitCancel": {"recognition": {"type": "OCR", "param": {
        "roi": [380, 440, 240, 80], "expected": ["^取消$"]}}},
}
# OCR merges the densely packed HUD labels into one box over the whole row, so 奇想日历 is looked for in narrow
# overlapping windows along it. In each window that reads the label, its centre is estimated from its position in the
# (short) text; the median over those windows gives the shortcut's position.
CALENDAR_LABEL_WINDOWS = {
    f"AndroidProbe_CalendarLabel{x}": {"recognition": {"type": "OCR", "param": {
        "roi": [x, 55, 90, 40], "expected": ["奇想日历"]}}}
    for x in range(600, 1191, 10)}


def hud_state(recognizer) -> dict:
    """On one frame: whether the open-world HUD shows with no quit dialog, where 奇想日历's shortcut is, and the
    quit dialog's 取消 button if that dialog is open."""
    checks = {**HUD_CHECK, **CALENDAR_LABEL_WINDOWS}
    results = recognizer.run_many(list(checks), adhoc=checks)  # one capture for all of them
    labels, quit_dialog, cancel = results[:3]
    # The guard fails closed: a quit title that could not be recognised (an error) or a visible 取消 also rules the
    # HUD out, even if the HUD labels are readable behind it.
    guard_error = _find_error(quit_dialog.get("detail")) or _find_error(cancel.get("detail"))
    state = {"hud": bool(labels["hit"] and not quit_dialog["hit"] and not cancel["hit"] and not guard_error),
             "quit_dialog": bool(quit_dialog["hit"])}
    if guard_error:
        state["guard_error"] = guard_error
    centres, tops = [], []
    for result in results[3:]:
        text = str((result.get("detail") or {}).get("text") or "")
        at = text.find("奇想日历")
        if result["hit"] and result["box"] and at >= 0:
            x, y, w, _h = result["box"]
            centres.append(x + w * (at + 2) / len(text))
            tops.append(y)
    if len(centres) >= 2:
        centres.sort()
        median = centres[len(centres) // 2]
        if all(abs(c - median) <= 25 for c in centres):  # the windows agree on where the label is
            state["calendar_icon"] = [round(median), max(0, min(tops) - 15)]  # the icon sits just above its label
    if quit_dialog["hit"] and cancel["hit"] and cancel["box"]:
        x, y, w, h = cancel["box"]
        state["quit_cancel"] = [x + w // 2, y + h // 2]
    return state
EMULATOR_OWNERS = ("BlueStacks",)


def _quartz():
    """scripts/android/mac_quartz.py (read-only window server bindings), also when probe.py runs as a script (-I leaves
    the script's folder off sys.path)."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import mac_quartz
    return mac_quartz


def _window_rows(option: int) -> list[dict]:
    import ctypes

    q = _quartz()
    cf, cg = q._cf(), q._cg()
    rows = []
    array = cg.CGWindowListCopyWindowInfo(option, 0)
    if not array:  # the window server can return NULL (e.g. no session); report the state as unknown
        return []
    try:
        for index in range(cf.CFArrayGetCount(array)):
            entry = cf.CFArrayGetValueAtIndex(array, index)

            def get(name, entry=entry):
                return cf.CFDictionaryGetValue(entry, q._cg_key(name))
            rect = q.CGRect()
            bounds = get("kCGWindowBounds")
            if not bounds or not cg.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect)):
                continue
            on_screen = get("kCGWindowIsOnscreen")
            rows.append({"id": int(q._number(get("kCGWindowNumber")) or 0),
                         "owner": q._string(get("kCGWindowOwnerName")), "layer": int(q._number(get("kCGWindowLayer")) or 0),
                         "on_screen": bool(on_screen and cf.CFBooleanGetValue(on_screen)),
                         "bounds": (rect.origin.x, rect.origin.y, rect.size.width, rect.size.height)})
    finally:
        cf.CFRelease(array)
    return rows


# Window layers that hide what is under them: normal (0), floating (3) and modal panels (8). The Dock (20), the menu
# bar (24) and system overlays (cursor, screen-sharing tools) sit higher and are mostly transparent; they are
# reported but not counted as covering.
COVERING_LAYERS = range(0, 20)


def _is_emulator_window(row) -> bool:
    return row["owner"] in EMULATOR_OWNERS and row["layer"] == 0 and row["bounds"][2] > 300 and row["bounds"][3] > 200


def mac_window_state() -> dict:
    """Where the emulator's main window is, read from the window server (no permission needed): on screen or
    not, its bounds, how much of it windows in front cover, and which application is active."""
    if sys.platform != "darwin":
        return {"available": False}
    q = _quartz()

    on_screen = _window_rows(1 | 16)  # kCGWindowListOptionOnScreenOnly | ExcludeDesktopElements, front to back
    if not on_screen:
        return {"available": False, "reason": "the window server returned no windows"}
    front = q.front_pid() if "mac_quartz" in sys.modules else -1
    state = {"available": True, "front_app": Path(q.process_path(front)).name if front > 0 else None}
    index = next((i for i, row in enumerate(on_screen) if _is_emulator_window(row)), None)
    if index is None:
        # Not on screen: minimised, hidden, on another Space, or not running. The full list (not in z-order) tells
        # whether the window still exists.
        exists = any(_is_emulator_window(row) for row in _window_rows(0))
        return {**state, "window": {"on_screen": False, "exists": exists}}
    window = on_screen[index]
    above = [row for row in on_screen[:index] if row["owner"] not in EMULATOR_OWNERS]
    covering = [row for row in above if row["layer"] in COVERING_LAYERS]
    # The first large emulator window; with one BlueStacks instance this is the one ADB drives (not checked).
    state["window"] = {"id": window["id"], "on_screen": True, "bounds": [round(v) for v in window["bounds"]]}
    # Rectangle overlap only: transparent parts of covering windows count as opaque, opaque windows above layer 19
    # are not counted, and the grid rounds edges up. An estimate, not what is visible.
    state["covered_estimate"] = round(covered_fraction(window["bounds"], [row["bounds"] for row in covering]), 3)
    state["covered_by"] = sorted({row["owner"] for row in covering
                                  if covered_fraction(window["bounds"], [row["bounds"]]) > 0})
    state["overlays_above"] = sorted({row["owner"] for row in above if row["layer"] not in COVERING_LAYERS})
    return state


def covered_fraction(target, others, cell=8) -> float:
    """Fraction of the target rectangle covered by the union of the other rectangles (grid of `cell` points)."""
    import numpy as np

    x, y, w, h = target
    cols, rows = max(1, int(w // cell)), max(1, int(h // cell))
    grid = np.zeros((rows, cols), dtype=bool)
    for ox, oy, ow, oh in others:
        c0, c1 = int(max(0, (ox - x) // cell)), int(min(cols, -(-(ox + ow - x) // cell)))
        r0, r1 = int(max(0, (oy - y) // cell)), int(min(rows, -(-(oy + oh - y) // cell)))
        if c0 < c1 and r0 < r1:
            grid[r0:r1, c0:c1] = True
    return float(grid.mean())


def frame_change(a, b) -> float:
    """Mean absolute difference of two frames (0 means identical pixels)."""
    import cv2

    return float(cv2.absdiff(a, b).mean())

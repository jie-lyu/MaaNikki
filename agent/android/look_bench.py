"""Dev-only look bench (speed track, lead 77), run through MaaNikki_AndroidWalkProbe with --option look_bench=N.
It sends NO input of any kind: it only captures and recognises.

One look is the walker's look between steps (move.RuntimeIo.observe, then Walker._fix_on): a frame, its validity
checks (focus mark, touch reading), android.actions.read_screen, move.classify (full-frame OCR included), the quest
bar glyph, and the minimap fix. ``look_path``: "capture" (AndroidRuntime.capture, the controller) or "look"
(AndroidRuntime.look_frame: the fast source when its dev switch is on). ``look_pairs``=N instead: N back-to-back
pairs, a controller capture then a fast look frame, each recognised, with every read_screen node's hit and score, the
verdict, whether the OCR texts are equal (compared in memory; no text is written) and both fixes.

Options: look_bench (looks, at most MAX_LOOKS), look_path, look_pairs, map, hint [x, y], radius. One JSON line per
look or pair to DATA_ROOT/logs/android/android_look_bench/<time>/looks.jsonl; no frame and no OCR text is written.
"""
from __future__ import annotations

from datetime import datetime
import json
import time

MAX_LOOKS = 150


def _score(result):
    best = getattr(result, "best_result", None)
    score = getattr(best, "score", None)
    return None if score is None else round(float(score), 4)


def _recorder(rt, frame, table):
    base = rt._recognizer_on(frame)

    def recognize(node, override=None, image=None):
        result = base(node, override, image)
        if image is None:
            table[node] = {"hit": bool(getattr(result, "hit", False)) if result is not None else None,
                           "score": _score(result) if result is not None else None}
        return result
    return recognize


def _look(rt, frame, reader, hint, radius, nodes=None):
    """Recognition of one look on ``frame``: (record, comparable texts)."""
    from android import actions
    from android.device import device_input, frame_dispatched
    from android.move import bar_glyph, classify, observation_of
    started = time.monotonic()
    valid = rt._frame_still_valid(frame)
    touch = device_input().touch_of(frame)
    table = {} if nodes is None else nodes
    recognize = _recorder(rt, frame, table)
    screen = actions.read_screen(recognize)
    verdict = classify(screen, recognize, frame)
    glyph_ok = True
    try:
        bar_glyph(rt, observation_of(frame, frame_dispatched(frame), verdict, time.monotonic()))
    except Exception:  # noqa: BLE001 - the glyph needs walker state on some verdicts: timed as far as it runs
        glyph_ok = False
    fix = reader.fix(frame, hint, radius) if hint is not None else None
    record = {"valid": valid, "touch_clear": getattr(touch, "state", None) == "none", "screen": screen.kind,
              "verdict": verdict.kind, "glyph_ran": glyph_ok, "fix": fix.log() if fix is not None else None,
              "recognition_ms": round((time.monotonic() - started) * 1000, 1)}
    texts = (verdict.regions, verdict.blocks, verdict.text)
    return record, texts


def run(rt, options: dict) -> bool:
    from android.fast_frames import is_fast
    from android.minimap import MinimapReader
    from android.paths import android_output_dir
    try:
        looks = int(options.get("look_bench") or 0)
        pairs = int(options.get("look_pairs") or 0)
        path = str(options.get("look_path") or "capture")
        hint = options.get("hint")
        hint = (float(hint[0]), float(hint[1])) if hint else None
        radius = float(options.get("radius") or 15)
        map_id = str(options.get("map") or "starsea")
    except (TypeError, ValueError, IndexError):
        rt.log("look_bench 的参数不对，没有执行。")
        return False
    if path not in ("capture", "look") or not 0 <= looks <= MAX_LOOKS or not 0 <= pairs <= MAX_LOOKS \
            or (looks == 0) == (pairs == 0):
        rt.log("look_bench 的参数不对，没有执行。")
        return False
    reader = MinimapReader(map_id) if hint is not None else None
    folder = android_output_dir("android_look_bench", datetime.now().strftime("%Y%m%d-%H%M%S"))
    out = open(folder / "looks.jsonl", "a", encoding="utf-8")
    try:
        out.write(json.dumps({"kind": "start", "looks": looks, "pairs": pairs, "path": path, "map": map_id,
                              "hint": hint, "radius": radius}) + "\n")
        for index in range(looks):
            if rt.stopped:
                return False
            started = time.monotonic()
            frame = rt.look_frame() if path == "look" else rt.capture()
            captured = time.monotonic()
            if frame is None:
                out.write(json.dumps({"kind": "look", "i": index, "frame": None}) + "\n")
                continue
            record, _ = _look(rt, frame, reader, hint, radius)
            out.write(json.dumps({"kind": "look", "i": index, "fast": is_fast(frame),
                                  "capture_ms": round((captured - started) * 1000, 1),
                                  "look_ms": round((time.monotonic() - started) * 1000, 1), **record}) + "\n")
            out.flush()
        for index in range(pairs):
            if rt.stopped:
                return False
            a = rt.capture()
            b = rt.look_frame()
            if a is None or b is None:
                out.write(json.dumps({"kind": "pair", "i": index, "frame": None}) + "\n")
                continue
            nodes_a, nodes_b = {}, {}
            record_a, texts_a = _look(rt, a, reader, hint, radius, nodes_a)
            record_b, texts_b = _look(rt, b, reader, hint, radius, nodes_b)
            out.write(json.dumps({"kind": "pair", "i": index, "b_fast": is_fast(b), "a": record_a, "b": record_b,
                                  "nodes_a": nodes_a, "nodes_b": nodes_b,
                                  "texts_equal": texts_a == texts_b}) + "\n")
            out.flush()
        out.write(json.dumps({"kind": "end"}) + "\n")
        rt.log(f"look_bench 完成：{folder}")
        return True
    finally:
        out.close()

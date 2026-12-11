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
    """The best result's score; for a miss, the top score among all results (how far it was from its threshold)."""
    best = getattr(result, "best_result", None)
    score = getattr(best, "score", None)
    if score is None:
        scores = [getattr(item, "score", None) for item in (getattr(result, "all_results", None) or [])]
        scores = [float(value) for value in scores if isinstance(value, (int, float))]
        score = max(scores) if scores else None
    return None if score is None else round(float(score), 4)


def _leaves(value, strings, numbers):
    """The strings and the numbers of a verdict's nested tuples, in order (texts apart from their boxes)."""
    if isinstance(value, str):
        strings.append(value)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        numbers.append(float(value))
    elif isinstance(value, (tuple, list)):
        for item in value:
            _leaves(item, strings, numbers)
    elif hasattr(value, "__dict__"):
        for item in vars(value).values():
            _leaves(item, strings, numbers)
    return strings, numbers


def _recorder(rt, frame, table):
    base = rt._recognizer_on(frame)

    def recognize(node, override=None, image=None):
        result = base(node, override, image)
        if image is None:
            count = getattr(getattr(result, "best_result", None), "count", None)
            table[node] = {"hit": bool(getattr(result, "hit", False)) if result is not None else None,
                           "score": _score(result) if result is not None else None,
                           "count": count if isinstance(count, int) else None}  # a ColorMatch's pixel count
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
    folder.mkdir(parents=True, exist_ok=True)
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
            strings_a, numbers_a = _leaves(texts_a, [], [])
            strings_b, numbers_b = _leaves(texts_b, [], [])
            box_diff = max((abs(x - y) for x, y in zip(numbers_a, numbers_b)), default=0.0) \
                if len(numbers_a) == len(numbers_b) else None
            out.write(json.dumps({"kind": "pair", "i": index, "b_fast": is_fast(b), "a": record_a, "b": record_b,
                                  "nodes_a": nodes_a, "nodes_b": nodes_b, "texts_equal": texts_a == texts_b,
                                  "strings_equal": strings_a == strings_b,
                                  "strings_count": [len(strings_a), len(strings_b)],
                                  "numbers_max_diff": box_diff}) + "\n")
            out.flush()
        out.write(json.dumps({"kind": "end"}) + "\n")
        rt.log(f"look_bench 完成：{folder}")
        return True
    finally:
        out.close()

"""Offline replay of the Android screen classification, old stack against this branch, on the same saved frames
(docs/android-on-upstream-design.md section 5, «离线回放对照»). No device, no input.

    python3 -I -X utf8 scripts/android/replay_compare.py --old-root DIR --frames DIR [DIR ...] --out-dir OUT
        [--max-seconds S] [--max-rss-mb MB]

DIR (--old-root) is an extracted copy of the old stack with a maafw link (the old worktree itself is never run).
Each side runs in its own child interpreter, one after the other, in the foreground: its own scripts/android/replay.py
(one recognizer for the whole run, the memory, frame and wall-time limits) over every frame, each classified the way
``probe.py screen --frame`` does (probe.android_screen: the screen, its targets and, per named action, the planned tap
or the refusal), plus the screen's title (taken from the same android.actions.read_screen call). The children's output
stays in this process's memory; it is compared per frame (the screen kind, the reason, the title, every target box,
and per action the tap point, its key, whether it completes the action, and the refusal) and only what holds no game
text is written, after the Android UID scrub (android.account.scrub):

    OUT/replay-old.jsonl, OUT/replay-new.jsonl   per frame: its ordinal, the screen kind, target names and boxes,
                                                 per action the tap point, key and completes flag, or "refused"
    OUT/replay-compare.json                      counts, the differing frames (ordinal, field, old and new kind or
                                                 point; a differing reason, title or refusal is only flagged), peak RSS

A frame counts as identical only when both sides classified it validly (no exception; a screen kind, a reason and a
title that are strings; a target map of boxes; for every named action of android.actions.ACTIONS a plan with a point
or none, a key and a completes flag, or a refusal) and every field is equal. A per-frame exception, an invalid
classification, a frame classified on one side only, any difference: the run exits 1. No frame, a side that
classified none, or a child whose records do not add up (an ordinal twice or out of range, a count that differs from
its closing record): exit 2.

Frames are named by their ordinal in sorted path order (a path may hold a UID); a reason, a refusal or a page title
is never written or printed (they can quote OCR text). Frames: every *.png under the given folders except under a
``view`` folder (masked copies) or a ``uid`` folder (crops), and frames that are not 16:9 are skipped by the replay.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
GB = 1024 ** 3
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
EXCLUDED_FOLDERS = ("view", "uid")
# The labels a guarded tap's guard may carry that are written as they are (probe.DIG_GUARD, probe.SHOP_GUARD and
# probe.guard_label's fixed answers); any other guard (a pattern of pages.FORBIDDEN_WORDS) is compared, written as
# "<pattern>".
GUARD_LABELS = frozenset({"dig.DIG_WORDS", "shop.arrow_clear", "unchecked", "unnamed"})
# The fields of a guarded tap's decision or confirmation that are compared (step P4).
GUARDED_FIELDS = ("kind", "title_match", "target", "guard", "refused", "detail")


def guarded_specs(probe) -> list:
    """``[(key, spec)]``: every guarded tap the probe can plan (step P4: with the task modules' rules, redeem, dig and
    the shop): hudtap on each HUD_TAP_ACTIONS control; pagetap --node on each SURVEY_NODES node on its screen; pagetap
    --text on each SURVEY_LABELS label on each of its pages; pagetap --back on any page (title prefix "", so the back
    arrow's rule follows the page each frame shows: back_check). Keys are ASCII; both sides' probes build them from
    their own tables, so a table that differs shows as a difference."""
    specs = [(f"hudtap:{action}", probe.HudTap(action)) for action in probe.HUD_TAP_ACTIONS]
    specs += [(f"node:{node}", probe.PageTap(title, False, None, node=node))
              for node, title in sorted(probe.SURVEY_NODES.items())]
    for i, (label, titles) in enumerate(sorted(probe.SURVEY_LABELS.items())):
        specs += [(f"label{i}.{j}", probe.PageTap(title, False, label)) for j, title in enumerate(titles)]
    specs.append(("back:any", probe.PageTap("", True, None)))
    return specs


def guarded_table(specs) -> list:
    """Each guarded tap's full arguments as the probe takes them (``[key, command, args]``): compared between the two
    sides in memory before any frame (P4 review round 1, finding 4: the ordinal keys alone would let two different
    taps that refuse on every frame compare equal). Holds code constants only (titles, labels, node names); never
    written."""
    return [[key, spec.command, spec.args()] for key, spec in specs]


def proceeds(decision) -> bool:
    """Whether the live probe goes on from this decision to the confirming frame (probe.guarded_attempt): no refusal
    and no guard."""
    return isinstance(decision, dict) and not decision.get("refused") and not decision.get("guard")


class ReplayCompareError(Exception):
    pass


def frame_paths(folders) -> list[Path]:
    """Every frame under ``folders``, resolved (the children run in a temporary working directory)."""
    paths = []
    for folder in folders:
        folder = Path(folder).resolve()
        for path in sorted(folder.rglob("*.png")):
            if not any(part in EXCLUDED_FOLDERS for part in path.relative_to(folder).parts[:-1]):
                paths.append(path.resolve())
    return sorted(set(paths))


# ---------------------------------------------------------------- child (runs inside one code root)

def child(root: Path, max_seconds: float, max_rss_mb: int) -> int:
    sys.path.insert(0, str(root / "agent"))
    sys.path.insert(0, str(root / "scripts" / "android"))
    import probe
    import replay

    import importlib

    paths = [Path(line) for line in sys.stdin.read().splitlines() if line]
    index = {path: number for number, path in enumerate(paths, 1)}
    limits = replay.Limits(max_frames=max(len(paths), 1), max_seconds=max_seconds,
                           max_rss_bytes=max_rss_mb * 1024 * 1024)
    # probe.android_screen leaves out the screen's title; the first read_screen of each frame (android_screen's own)
    # is remembered so its title can be compared too. The old stack's package is host.android.
    actions = importlib.import_module("android.actions" if (root / "agent" / "android" / "actions.py").is_file()
                                      else "host.android.actions")
    original, seen = actions.read_screen, []

    def remembering(recognize):
        screen = original(recognize)
        seen.append(screen)
        return screen
    actions.read_screen = remembering

    specs = guarded_specs(probe)

    def plain(value):
        """A decision or confirmation as compared: GUARDED_FIELDS only (the probe's own _screen/_plan dropped)."""
        if not isinstance(value, dict):
            return {"error": "not a decision"}
        out = {field: value[field] for field in GUARDED_FIELDS if field in value}
        if "target" in out and out["target"] is not None:
            out["target"] = list(out["target"])
        return out

    def classify(recognizer):
        def run(recognize):
            # Recognition on one fixed frame is deterministic: one result per (node, override), shared by the screen
            # reading and every guarded tap of the frame (the same on both sides).
            memo = {}

            def cached(node, override=None):
                key = (node, json.dumps(override, sort_keys=True, default=str))
                if key not in memo:
                    memo[key] = recognize(node, override)
                return memo[key]
            result = probe.android_screen(cached)
            image = recognizer.last_frame
            guarded = {}
            for key, spec in specs:
                try:
                    decided = spec.decide(cached, image)
                    confirmed = None
                    if proceeds(decided):  # as probe.guarded_attempt: no refusal and no guard
                        confirmed = plain(spec.confirm(cached, decided, image))  # the same frame confirms
                    guarded[key] = {"decide": plain(decided), "confirm": confirmed}
                except Exception as error:  # noqa: BLE001 - only its type (the message may quote OCR)
                    guarded[key] = {"error": type(error).__name__}
            result["guarded"] = guarded
            return result
        return recognizer.on_one_frame(run)

    def judge(recognizer, _path, _image):
        seen.clear()
        try:
            result = classify(recognizer)
        except Exception as error:  # noqa: BLE001 - only its type leaves this process (the message may quote OCR)
            return {"error": type(error).__name__}
        if isinstance(result, dict):
            result["title"] = seen[0].title if seen else None
        return result

    def sixteen_nine(image):
        if image is None:
            return False
        height, width = image.shape[:2]
        return abs(width * 9 - height * 16) <= 16

    session = replay.Replay(limits=limits)
    with session:
        for path, result in session.run(paths, judge, accept=sixteen_nine):
            print(json.dumps({"frame": index[path], "result": result}, default=str), flush=True)
    print(json.dumps({"done": True, "frames": len(paths), "shown": session.frames, "peak_rss": session.peak_rss,
                      "table": guarded_table(specs)}, default=str), flush=True)
    return 0


# ---------------------------------------------------------------- parent

def run_side(root: Path, paths: list[Path], max_seconds: float, max_rss_mb: int) -> tuple[dict, dict]:
    """({ordinal: result}, the child's closing record); the child's output never touches the disk."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PI_", "MAANIKKI_"))}
    env["MAAFW_BINARY_PATH"] = str(root / "maafw")
    with tempfile.TemporaryDirectory(prefix="p3-replay-") as cwd:
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "child",
                               "--root", str(root), "--max-seconds", str(max_seconds),
                               "--max-rss-mb", str(max_rss_mb)],
                              input="\n".join(str(path) for path in paths), capture_output=True, text=True,
                              encoding="utf-8", cwd=cwd, env=env, timeout=max_seconds + 60)
    if done.returncode != 0:
        last = (done.stderr.strip().splitlines() or [""])[-1]
        kind = re.match(r"^([A-Za-z_][\w.]*(?:Error|Exception|Limit|Interrupt))\b", last)
        raise ReplayCompareError(f"the {root} side failed (exit {done.returncode}, "
                                 f"{kind.group(1) if kind else 'see stderr'})")
    return parse_side(done.stdout, len(paths), str(root))


def parse_side(stdout: str, frames: int, name: str) -> tuple[dict, dict]:
    """({ordinal: result}, closing record) of one child's output; ReplayCompareError unless its records add up: each
    ordinal once and within 1..frames, as many results as the closing record says it showed, the closing record's
    frame count equal to ``frames``, and at least one frame classified."""
    results, closing = {}, None
    for line in stdout.splitlines():
        record = json.loads(line)
        if closing is not None:
            raise ReplayCompareError(f"the {name} side wrote a record after its closing record")
        if record.get("done"):
            if closing is not None:
                raise ReplayCompareError(f"the {name} side wrote two closing records")
            closing = record
            continue
        ordinal = record.get("frame")
        if not isinstance(ordinal, int) or isinstance(ordinal, bool) or not 1 <= ordinal <= frames:
            raise ReplayCompareError(f"the {name} side named a frame outside 1..{frames}")
        if ordinal in results:
            raise ReplayCompareError(f"the {name} side classified frame {ordinal} twice")
        results[ordinal] = record.get("result")
    if closing is None:
        raise ReplayCompareError(f"the {name} side ended without its closing record")
    counts = (closing.get("frames"), closing.get("shown"))
    if not all(isinstance(count, int) and not isinstance(count, bool) for count in counts) \
            or counts != (frames, len(results)):
        raise ReplayCompareError(f"the {name} side's records do not add up to its closing counts")
    if not results:
        raise ReplayCompareError(f"the {name} side classified no frame (all skipped)")
    return results, closing


def _numbers(value, sizes) -> bool:
    return isinstance(value, list) and len(value) in sizes and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value)


def is_box(value) -> bool:
    """A target box: four finite numbers (x, y, w, h)."""
    return _numbers(value, (4,))


def is_tap(value) -> bool:
    """A planned tap: a point (two finite numbers) or, for the minimap, the region tapped (four)."""
    return _numbers(value, (2, 4))


def point(value):
    """``value`` when it is None or a valid tap, else a placeholder (never a text)."""
    return value if value is None or is_tap(value) else "<not a point>"


def problems(result, expected_actions, expected_guarded=None) -> list[str]:
    """Why one frame's classification is not a valid one to compare (fixed labels); [] when it is."""
    if not isinstance(result, dict):
        return ["not a classification"]
    if "error" in result:
        return ["exception"]
    found = [f"{field} missing" for field in ("screen", "reason", "title")
             if not isinstance(result.get(field), str)]
    if not result.get("screen"):
        found.append("screen empty")
    targets = result.get("targets")
    if not isinstance(targets, dict) or not all(isinstance(k, str) and is_box(v) for k, v in targets.items()):
        found.append("targets not a map of boxes")
    plans = result.get("plans")
    if not isinstance(plans, dict) or set(plans) != set(expected_actions):
        found.append("plans not exactly the named actions")
    else:
        for action, plan in plans.items():
            refused = isinstance(plan, dict) and set(plan) == {"refused"} and isinstance(plan["refused"], str)
            planned = isinstance(plan, dict) and set(plan) == {"tap", "key", "completes"} \
                and (plan["tap"] is None or is_tap(plan["tap"])) and isinstance(plan["key"], str) \
                and isinstance(plan["completes"], bool)
            if not (refused or planned):
                found.append(f"plan {action} invalid" if IDENTIFIER.fullmatch(str(action)) else "a plan invalid")
    if expected_guarded is not None:
        guarded = result.get("guarded")
        if not isinstance(guarded, dict) or set(guarded) != set(expected_guarded):
            found.append("guarded taps not exactly the probe's")
        else:
            for key, entry in guarded.items():
                # A decision proceeds exactly when the live probe would: then a valid confirmation is required, else
                # there is none (P4 review round 1, finding 3).
                if not (isinstance(entry, dict) and set(entry) == {"decide", "confirm"} and _decision(entry["decide"])
                        and ((entry["confirm"] is not None and _decision(entry["confirm"])) if proceeds(entry["decide"])
                             else entry["confirm"] is None)):
                    found.append(f"guarded {key} invalid" if key.isascii() else "a guarded tap invalid")
    return found


def _decision(value) -> bool:
    """A guarded tap's decision or confirmation as the child writes it: a screen kind and either a refusal (a non-empty
    text) or a target (a box, or the point a HUD control's plan taps) with its guard given explicitly (None when
    clear: the live probe reads that field); the other fields of their types."""
    if not isinstance(value, dict) or not set(value) <= set(GUARDED_FIELDS) or not isinstance(value.get("kind"), str):
        return False
    if not (all(value.get(field) is None or isinstance(value[field], str) for field in ("guard", "refused", "detail"))
            and value.get("title_match") in (None, True, False)):
        return False
    if value.get("refused"):
        return value.get("target") is None or is_tap(value["target"])
    return "refused" not in value and is_tap(value.get("target")) and "guard" in value


def writable(result: dict, scrub) -> dict:
    """What may be written of one frame's classification: kinds, identifier names and coordinates only."""
    if not isinstance(result, dict):
        return {"error": "not a classification"}
    if "error" in result:
        return {"error": scrub(str(result["error"]))}
    targets = {}
    for name, box in sorted((result.get("targets") or {}).items()):
        key = scrub(name) if IDENTIFIER.fullmatch(str(name)) else "<text>"
        targets[key] = box if is_box(box) else "<not a box>"
    plans = {}
    for action, plan in sorted((result.get("plans") or {}).items()):
        if not isinstance(plan, dict):
            plans[scrub(action)] = "<not a plan>"
        elif "refused" in plan:
            plans[scrub(action)] = {"refused": True}
        else:
            key = plan.get("key")
            plans[scrub(action)] = {"tap": point(plan.get("tap")),
                                    "key": scrub(key) if isinstance(key, str) and IDENTIFIER.fullmatch(key) else
                                    ("<text>" if key is not None else None),
                                    "completes": bool(plan.get("completes"))}
    guarded = {}
    for key, entry in sorted((result.get("guarded") or {}).items()):
        name = key if str(key).isascii() and len(str(key)) < 80 else "<key>"
        if not isinstance(entry, dict) or "error" in entry:
            guarded[name] = {"error": True}
            continue
        guarded[name] = {stage: None if entry.get(stage) is None else _written_decision(entry[stage], scrub)
                         for stage in ("decide", "confirm")}
    return {"screen": scrub(str(result.get("screen"))), "targets": targets, "plans": plans, "guarded": guarded}


def _guard(value):
    return None if value is None else value if value in GUARD_LABELS else "<pattern>"


def _written_decision(value, scrub) -> dict:
    """Kinds, booleans, the target box and fixed guard labels; a refusal or a detail only as a flag."""
    if not isinstance(value, dict):
        return {"error": True}
    kind = value.get("kind")
    target = value.get("target")
    return {"kind": scrub(kind) if isinstance(kind, str) and IDENTIFIER.fullmatch(kind) else "<text>",
            "title_match": value.get("title_match") if isinstance(value.get("title_match"), bool) else None,
            "target": target if target is None or is_tap(target) else "<not a point>", "guard": _guard(value.get("guard")),
            "refused": bool(value.get("refused"))}


def differences(old: dict, new: dict, scrub) -> list[dict]:
    """Every field that differs between two classifications of one frame; texts are only flagged."""
    found = []
    if "error" in old or "error" in new:
        if old.get("error") != new.get("error"):
            found.append({"field": "error", "old": scrub(str(old.get("error"))), "new": scrub(str(new.get("error")))})
        return found
    if old.get("screen") != new.get("screen"):
        found.append({"field": "screen", "old": scrub(str(old.get("screen"))), "new": scrub(str(new.get("screen")))})
    for field in ("reason", "title"):
        if old.get(field) != new.get(field):
            found.append({"field": field, "old": "<text>", "new": "<text>"})
    old_targets, new_targets = old.get("targets") or {}, new.get("targets") or {}
    for name in sorted(set(old_targets) | set(new_targets), key=str):
        if old_targets.get(name) != new_targets.get(name):
            label = scrub(name) if IDENTIFIER.fullmatch(str(name)) else "<text>"
            found.append({"field": f"target {label}",
                          "old": old_targets.get(name) if is_box(old_targets.get(name)) else "<other>",
                          "new": new_targets.get(name) if is_box(new_targets.get(name)) else "<other>"})
    old_plans, new_plans = old.get("plans") or {}, new.get("plans") or {}
    for action in sorted(set(old_plans) | set(new_plans)):
        a, b = old_plans.get(action) or {}, new_plans.get(action) or {}
        if a == b:
            continue
        if "refused" in a and "refused" in b:
            found.append({"field": f"plan {scrub(action)} refusal", "old": "<text>", "new": "<text>"})
            continue
        found.append({"field": f"plan {scrub(action)}",
                      "old": {"refused": True} if "refused" in a else {"tap": point(a.get("tap")),
                                                                     "completes": a.get("completes") is True},
                      "new": {"refused": True} if "refused" in b else {"tap": point(b.get("tap")),
                                                                     "completes": b.get("completes") is True}})
    old_guarded, new_guarded = old.get("guarded") or {}, new.get("guarded") or {}
    for key in sorted(set(old_guarded) | set(new_guarded), key=str):
        name = key if str(key).isascii() and len(str(key)) < 80 else "<key>"
        for stage in ("decide", "confirm"):
            a = (old_guarded.get(key) or {}).get(stage) or {}
            b = (new_guarded.get(key) or {}).get(stage) or {}
            for field in GUARDED_FIELDS:
                if a.get(field) == b.get(field):
                    continue
                if field in ("refused", "detail") and a.get(field) and b.get(field):
                    shown_old = shown_new = "<text>"  # both refused, for different reasons: only flagged
                elif field in ("refused", "detail"):
                    shown_old, shown_new = bool(a.get(field)), bool(b.get(field))
                elif field == "guard":
                    shown_old, shown_new = _guard(a.get(field)), _guard(b.get(field))
                elif field == "target":
                    shown_old = a.get(field) if a.get(field) is None or is_tap(a.get(field)) else "<other>"
                    shown_new = b.get(field) if b.get(field) is None or is_tap(b.get(field)) else "<other>"
                elif field == "kind":
                    shown_old, shown_new = scrub(str(a.get(field))), scrub(str(b.get(field)))
                else:
                    shown_old, shown_new = a.get(field), b.get(field)
                found.append({"field": f"guarded {name} {stage} {field}", "old": shown_old, "new": shown_new})
    return found


def compare(old: dict, new: dict, frames: int, expected_actions, scrub, expected_guarded=None) -> dict:
    """The per-frame comparison of two sides' results: counts and the differing frames (no text). With
    ``expected_guarded`` (the guarded taps' keys, step P4) each frame must carry exactly those, validly."""
    differing, identical, compared_plans, skipped, compared_guarded, compared_confirmations = [], 0, 0, 0, 0, 0
    for ordinal in range(1, frames + 1):
        if ordinal not in old and ordinal not in new:
            skipped += 1
            continue
        if ordinal not in old or ordinal not in new:
            differing.append({"frame": ordinal, "differences": [{"field": "classified on one side only"}]})
            continue
        invalid = {side: problems(result, expected_actions, expected_guarded)
                   for side, result in (("old", old[ordinal]), ("new", new[ordinal]))}
        if invalid["old"] or invalid["new"]:
            differing.append({"frame": ordinal, "differences": [{"field": "invalid classification", **invalid}]})
            continue
        found = differences(old[ordinal], new[ordinal], scrub)
        compared_plans += len(expected_actions)
        compared_guarded += len(expected_guarded or ())
        if expected_guarded:
            compared_confirmations += sum(1 for entry in new[ordinal]["guarded"].values() if entry["confirm"] is not None)
        if found:
            differing.append({"frame": ordinal, "differences": found})
        else:
            identical += 1
    return {"frames": frames, "identical": identical, "different": len(differing), "skipped": skipped,
            "planned_taps_compared": compared_plans, "guarded_decisions_compared": compared_guarded,
            "guarded_confirmations_compared": compared_confirmations, "differences": differing}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command")
    kid = sub.add_parser("child")
    kid.add_argument("--root", type=Path, required=True)
    kid.add_argument("--max-seconds", type=float, required=True)
    kid.add_argument("--max-rss-mb", type=int, required=True)
    parser.add_argument("--old-root", type=Path)
    parser.add_argument("--new-root", type=Path, default=ROOT)
    parser.add_argument("--frames", type=Path, nargs="+")
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--max-seconds", type=float, default=300.0, help="wall time of each side's replay")
    parser.add_argument("--max-rss-mb", type=int, default=3072, help="memory cap of each side's replay")
    args = parser.parse_args(argv)
    if args.command == "child":
        return child(args.root, args.max_seconds, args.max_rss_mb)
    if not (args.old_root and args.frames and args.out_dir):
        parser.error("--old-root, --frames and --out-dir are required")
    sys.path.insert(0, str(args.new_root / "agent"))
    from android.account import scrub

    from android.actions import ACTIONS
    expected_actions = sorted(ACTIONS)
    sys.path.insert(0, str(args.new_root / "scripts" / "android"))
    import probe
    expected_guarded = [key for key, _spec in guarded_specs(probe)]

    try:
        paths = frame_paths(args.frames)
        if not paths:
            raise ReplayCompareError("no frame to compare")
        print(f"frames: {len(paths)}", flush=True)
        sides = {}
        for side, root in (("old", args.old_root.resolve()), ("new", args.new_root.resolve())):  # one after the other
            sides[side] = run_side(root, paths, args.max_seconds, args.max_rss_mb)
            print(f"{side}: {sides[side][1]['shown']} frames classified, peak RSS "
                  f"{sides[side][1]['peak_rss'] / 1024 ** 2:.0f} MB", flush=True)
    except ReplayCompareError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    (old, old_close), (new, new_close) = sides["old"], sides["new"]
    # The two sides' guarded taps must be the same taps, argument for argument, and keyed as this branch keys them.
    old_table, new_table = old_close.get("table"), new_close.get("table")
    if not isinstance(new_table, list) or old_table != new_table \
            or [row[0] if isinstance(row, list) and row else None for row in new_table] != expected_guarded:
        print("error: the two sides' guarded tap tables differ (or are missing)", file=sys.stderr)
        return 2
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for side, results in (("old", old), ("new", new)):
        with (args.out_dir / f"replay-{side}.jsonl").open("w", encoding="utf-8") as stream:
            for ordinal in sorted(results):
                stream.write(json.dumps({"frame": ordinal, **writable(results[ordinal], scrub)}) + "\n")
    summary = compare(old, new, len(paths), expected_actions, scrub, expected_guarded)
    kinds = sorted({str(r.get("screen")) for r in new.values() if isinstance(r, dict)})
    summary["screens"] = {scrub(kind) if IDENTIFIER.fullmatch(kind) else "<text>":
                          sum(1 for r in new.values() if isinstance(r, dict) and str(r.get("screen")) == kind)
                          for kind in kinds}
    summary["peak_rss_mb"] = {"old": round(old_close["peak_rss"] / 1024 ** 2),
                              "new": round(new_close["peak_rss"] / 1024 ** 2)}
    (args.out_dir / "replay-compare.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in summary.items() if key != "differences"}))
    for entry in summary["differences"]:
        print(f"frame {entry['frame']}: " + ", ".join(item["field"] for item in entry["differences"]))
    return 1 if summary["differences"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

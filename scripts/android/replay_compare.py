"""Offline replay of the Android screen classification, old stack against this branch, on the same saved frames
(docs/android-on-upstream-design.md section 5, «离线回放对照»). No device, no input.

    python3 -I -X utf8 scripts/android/replay_compare.py --old-root DIR --frames DIR [DIR ...] --out-dir OUT
        [--max-seconds S] [--max-rss-mb MB]

DIR (--old-root) is an extracted copy of the old stack with a maafw link (the old worktree itself is never run).
Each side runs in its own child interpreter, one after the other, in the foreground: its own scripts/android/replay.py
(one recognizer for the whole run, the memory, frame and wall-time limits) over every frame, each classified the way
``probe.py screen --frame`` does (probe.android_screen: the screen, its targets and, per named action, the planned tap
or the refusal). The children's output stays in this process's memory; it is compared per frame (the screen kind,
every target box, the reason, and per action the tap point, its key, whether it completes the action, and the
refusal) and only what holds no game text is written, after the Android UID scrub (android.account.scrub):

    OUT/replay-old.jsonl, OUT/replay-new.jsonl   per frame: its ordinal, the screen kind, target names and boxes,
                                                 per action the tap point, key and completes flag, or "refused"
    OUT/replay-compare.json                      counts, the differing frames (ordinal, field, old and new kind or
                                                 point; a differing reason or refusal is only flagged), peak RSS

Frames are named by their ordinal in sorted path order (a path may hold a UID); a reason, a refusal or a page title
is never written or printed (they can quote OCR text). Frames: every *.png under the given folders except under a
``view`` folder (masked copies) or a ``uid`` folder (crops), and frames that are not 16:9 are skipped by the replay.
"""
from __future__ import annotations

import argparse
import json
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


def frame_paths(folders) -> list[Path]:
    paths = []
    for folder in folders:
        for path in sorted(Path(folder).rglob("*.png")):
            if not any(part in EXCLUDED_FOLDERS for part in path.relative_to(folder).parts[:-1]):
                paths.append(path)
    return sorted(set(paths))


# ---------------------------------------------------------------- child (runs inside one code root)

def child(root: Path, max_seconds: float, max_rss_mb: int) -> int:
    sys.path.insert(0, str(root / "agent"))
    sys.path.insert(0, str(root / "scripts" / "android"))
    import probe
    import replay

    paths = [Path(line) for line in sys.stdin.read().splitlines() if line]
    index = {path: number for number, path in enumerate(paths, 1)}
    limits = replay.Limits(max_frames=max(len(paths), 1), max_seconds=max_seconds,
                           max_rss_bytes=max_rss_mb * 1024 * 1024)

    def judge(recognizer, _path, _image):
        try:
            return recognizer.on_one_frame(probe.android_screen)
        except Exception as error:  # noqa: BLE001 - only its type leaves this process (the message may quote OCR)
            return {"error": type(error).__name__}

    def sixteen_nine(image):
        if image is None:
            return False
        height, width = image.shape[:2]
        return abs(width * 9 - height * 16) <= 16

    session = replay.Replay(limits=limits)
    with session:
        for path, result in session.run(paths, judge, accept=sixteen_nine):
            print(json.dumps({"frame": index[path], "result": result}, default=str), flush=True)
    print(json.dumps({"done": True, "frames": len(paths), "shown": session.frames, "peak_rss": session.peak_rss}),
          flush=True)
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
        raise SystemExit(f"the {root} side failed (exit {done.returncode}, {kind.group(1) if kind else 'see stderr'})")
    results, closing = {}, {}
    for line in done.stdout.splitlines():
        record = json.loads(line)
        if record.get("done"):
            closing = record
        else:
            results[record["frame"]] = record["result"]
    if not closing:
        raise SystemExit(f"the {root} side ended without its closing record")
    return results, closing


def is_box(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)


def writable(result: dict, scrub) -> dict:
    """What may be written of one frame's classification: kinds, identifier names and coordinates only."""
    if "error" in result:
        return {"error": scrub(str(result["error"]))}
    targets = {}
    for name, box in sorted((result.get("targets") or {}).items()):
        key = scrub(name) if IDENTIFIER.fullmatch(str(name)) else "<text>"
        targets[key] = box if is_box(box) else "<not a box>"
    plans = {}
    for action, plan in sorted((result.get("plans") or {}).items()):
        if "refused" in plan:
            plans[scrub(action)] = {"refused": True}
        else:
            key = plan.get("key")
            plans[scrub(action)] = {"tap": plan.get("tap") if plan.get("tap") is None or is_box(plan.get("tap"))
                                    else "<not a point>",
                                    "key": scrub(key) if isinstance(key, str) and IDENTIFIER.fullmatch(key) else
                                    ("<text>" if key is not None else None),
                                    "completes": bool(plan.get("completes"))}
    return {"screen": scrub(str(result.get("screen"))), "targets": targets, "plans": plans}


def differences(old: dict, new: dict, scrub) -> list[dict]:
    """Every field that differs between two classifications of one frame; texts are only flagged."""
    found = []
    if "error" in old or "error" in new:
        if old.get("error") != new.get("error"):
            found.append({"field": "error", "old": scrub(str(old.get("error"))), "new": scrub(str(new.get("error")))})
        return found
    if old.get("screen") != new.get("screen"):
        found.append({"field": "screen", "old": scrub(str(old.get("screen"))), "new": scrub(str(new.get("screen")))})
    if old.get("reason") != new.get("reason"):
        found.append({"field": "reason", "old": "<text>", "new": "<text>"})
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
                      "old": {"refused": True} if "refused" in a else {"tap": a.get("tap"), "completes": a.get("completes")},
                      "new": {"refused": True} if "refused" in b else {"tap": b.get("tap"), "completes": b.get("completes")}})
    return found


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

    paths = frame_paths(args.frames)
    print(f"frames: {len(paths)}", flush=True)
    sides = {}
    for side, root in (("old", args.old_root), ("new", args.new_root)):  # one after the other, never at once
        sides[side] = run_side(root, paths, args.max_seconds, args.max_rss_mb)
        print(f"{side}: {sides[side][1]['shown']} frames classified, peak RSS "
              f"{sides[side][1]['peak_rss'] / 1024 ** 2:.0f} MB", flush=True)
    (old, old_close), (new, new_close) = sides["old"], sides["new"]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for side, results in (("old", old), ("new", new)):
        with (args.out_dir / f"replay-{side}.jsonl").open("w", encoding="utf-8") as stream:
            for ordinal in sorted(results):
                stream.write(json.dumps({"frame": ordinal, **writable(results[ordinal], scrub)}) + "\n")
    differing, identical = [], 0
    for ordinal in range(1, len(paths) + 1):
        if ordinal not in old and ordinal not in new:
            continue
        if ordinal not in old or ordinal not in new:
            differing.append({"frame": ordinal, "differences": [{"field": "classified on one side only"}]})
            continue
        found = differences(old[ordinal], new[ordinal], scrub)
        if found:
            differing.append({"frame": ordinal, "differences": found})
        else:
            identical += 1
    skipped = sum(1 for ordinal in range(1, len(paths) + 1) if ordinal not in old and ordinal not in new)
    summary = {"frames": len(paths), "identical": identical, "different": len(differing), "skipped": skipped,
               "screens": {scrub(kind): sum(1 for r in new.values() if str(r.get("screen")) == kind)
                           for kind in sorted({str(r.get("screen")) for r in new.values()})},
               "planned_taps_compared": sum(len(r.get("plans") or {}) for r in new.values()),
               "peak_rss_mb": {"old": round(old_close["peak_rss"] / 1024 ** 2),
                               "new": round(new_close["peak_rss"] / 1024 ** 2)},
               "differences": differing}
    (args.out_dir / "replay-compare.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in summary.items() if key != "differences"}))
    for entry in differing:
        print(f"frame {entry['frame']}: " + ", ".join(item["field"] for item in entry["differences"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

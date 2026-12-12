"""Build the walk's HUD templates (android.walk_hud) from saved frames. Developer tool: light (OpenCV and numpy only, no
recognizer), one process, frames read through replay.Guard; not part of CI.

    python -I -X utf8 scripts/android/walk_hud_templates.py --frames BUILD.txt [--holdout HOLD.txt] [--out DIR]

BUILD.txt / HOLD.txt: one path per line, 1280x720 frames of the clean open-world HUD (lead 28 took 160 of the game-3.0
frames the old rule accepted with the joystick clear, seed 1). For every element of walk_hud.ELEMENTS (its window:
the box padded by PAD_PX) the per-pixel median and the p95 of the largest channel deviation from it are taken over
BUILD; pixels with that p95 at most walk_hud.MASK_P95 form the mask, the rest is written pure green. The PNGs go to
``--out`` (default: the package's resource_android/image/android/walk_hud). With HOLD, every held-out frame is scored
with the written templates (walk_hud.missing) and the pass rate printed. No window may touch either UID area
(walk_hud.UID_AREAS): checked before anything is read.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))


def main(argv=None) -> int:
    import cv2
    import numpy as np
    import replay
    from android import walk_hud
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", required=True)
    parser.add_argument("--holdout")
    parser.add_argument("--out", default=str(ROOT.joinpath(*walk_hud.TEMPLATE_DIR)))
    args = parser.parse_args(argv)
    cv2.setNumThreads(2)
    for name in walk_hud.ELEMENTS:
        if not walk_hud.outside_uid_areas(walk_hud.window(name)):
            raise SystemExit(f"{name}: its window touches a UID area")
    paths = [line.strip() for line in Path(args.frames).read_text(encoding="utf-8").splitlines() if line.strip()]
    guard = replay.Guard(replay.Limits(max_frames=len(paths) + 1, max_seconds=110.0,
                                       max_rss_bytes=2 * replay.GB)).start(len(paths))
    crops = {name: [] for name in walk_hud.ELEMENTS}
    for path in paths:
        guard.before_decode()
        image = walk_hud._read(path)
        guard.after_frame()
        if image is None or image.shape != (720, 1280, 3):
            raise SystemExit(f"not a 1280x720 frame: {path}")
        for name in crops:
            x0, y0, x1, y1 = walk_hud.window(name)
            crops[name].append(image[y0:y1, x0:x1].copy())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, stack in crops.items():
        a = np.stack(stack)
        median = np.median(a, axis=0).astype(np.int16)
        p95 = np.percentile(np.abs(a.astype(np.int16) - median[None]).max(axis=3), 95, axis=0)
        mask = p95 <= walk_hud.MASK_P95
        template = median.astype(np.uint8)
        template[~mask] = walk_hud.GREEN
        # a kept pixel that happens to be pure green would read as masked: nudge it one level
        clash = mask & np.all(template == np.array(walk_hud.GREEN, np.uint8), axis=2)
        template[clash, 1] = 254
        ok, data = cv2.imencode(".png", template)
        if not ok:
            raise SystemExit(f"{name}: PNG encoding failed")
        (out / f"{name}.png").write_bytes(data.tobytes())
        print(f"{name}: window {walk_hud.window(name)}, mask {int(mask.sum())} px", file=sys.stderr)
    walk_hud._cache.clear()
    if args.holdout:
        held = [line.strip() for line in Path(args.holdout).read_text(encoding="utf-8").splitlines() if line.strip()]
        guard = replay.Guard(replay.Limits(max_frames=len(held) + 1, max_seconds=110.0,
                                           max_rss_bytes=2 * replay.GB)).start(len(held))
        passed, failures = 0, {}
        for path in held:
            guard.before_decode()
            image = walk_hud._read(path)
            guard.after_frame()
            bad = walk_hud.missing(image, folder=out)
            passed += not bad
            for name in bad:
                failures[name] = failures.get(name, 0) + 1
        print(f"held out: {passed}/{len(held)} pass; failing elements {failures}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

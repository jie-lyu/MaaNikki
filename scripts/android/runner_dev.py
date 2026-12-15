"""The headless runner's dev-only entry options (moved out of scripts/android/runner.py, which re-exports them): the
walk probe's option table (WALK_OPTIONS) and the photo shot's count_file check (photo_shot_param, risk 735). No device,
no file is opened here (the count file's directories are only lstat-ed for links)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD_ROOT = ROOT / ".build"  # the photo shot's count file lives under it (android.photo_shot.BUILD_ROOT, the same)
RUNNER_DATA = ("android", "runner-data")  # runner.DEFAULT_DATA below BUILD_ROOT: never a count file in it
PHOTO_SHOT_SUFFIX = ".photo-shot-count"  # the count files' own namespace (android.photo_shot.SUFFIX, the same)
ACCOUNTS = ("config", "android", "accounts")

WALK_OPTIONS = {"map": str, "hint": "point", "target": "point", "timeout": float, "leash": float, "radius": float,
                "jump": ("single",), "float": int, "float_at": float, "observe": float, "hold": float,
                "magnitude": float, "reach": float, "via": "point", "arms": "arms", "back": "point", "legs": int, "far": "point", "pause": float,
                "camera": float, "cancel": float, "look_bench": int, "look_pairs": int, "look_path": ("capture", "look"),
                "steer": ("noise", "leg"), "count": int, "start_off": float, "runon": float,
                "tail": float}
# steer=noise (count=N) | steer=leg (target, back, legs, radius, start_off, runon, tail): the speed track's steered pushes
# (android.steer, lead 81): needs --fast-frames; noise sends no input; leg sends only the joystick (contact 0)
# look_bench=N | look_pairs=N (look_path=capture|look): the speed track's capture-only look bench (android.look_bench,
# lead 77): no input at all; target is required by the entry but not used
# camera=DEG: one camera drag of DEG degrees, then frames with their minimap yaw (walking lead 41); cancel=S: with
# float=3, the cancel press S s after the joystick's down (the hold follows from it)
# jump: the target is a single-hop point; float=2|3 (float_at, observe, hold, magnitude, reach): the float measurements' one
# float gesture, then frames only; via=X,Y: a route-style float from via to target by the walker's float step
# (android.walk_probe); arms=D/M/G,D/M/G (dwell ms / ramp moves / ms between moves, up to three), back=X,Y, legs=N:
# the joystick lead-in experiment, back and forth between target and back, counted steps taking the arms in turn


def photo_shot_param(chosen: dict[str, str], error=ValueError, data_root=None) -> dict:
    """MaaNikki_AndroidPhotoShot's custom_action_param from its --option values: exactly count_file=<path>, required (a
    relative path from the current directory), normalised but not resolved, named *.photo-shot-count, strictly inside
    the checkout's .build/ (a path under BUILD_ROOT as named is taken under BUILD_ROOT resolved), never inside the
    runner's default data directory, ``data_root`` (this run's) or any config/android/accounts path, and no symlink at
    it or in a directory between .build/ and it; ``error`` (the runner's RunnerError) otherwise. The agent checks it
    again (android.photo_shot.count_path); the file is neither created nor read here."""
    if set(chosen) != {"count_file"} or not chosen["count_file"].strip():
        raise error(f"MaaNikki_AndroidPhotoShot 只有一个选项，而且必须给：count_file=仓库 .build/ 目录里的 *{PHOTO_SHOT_SUFFIX} 文件")
    path, named, root = Path(chosen["count_file"].strip()).expanduser(), Path(os.path.normpath(BUILD_ROOT)), \
        BUILD_ROOT.resolve()
    path = Path(os.path.normpath(path if path.is_absolute() else Path.cwd() / path))
    if path.is_relative_to(named) and not path.is_relative_to(root):
        path = root / path.relative_to(named)
    barred = [root.joinpath(*RUNNER_DATA), *([Path(data_root).resolve()] if data_root is not None else [])]
    below = path.relative_to(root).parts if path.is_relative_to(root) and path != root else ()
    if not below or not path.name.endswith(PHOTO_SHOT_SUFFIX) or path.name == PHOTO_SHOT_SUFFIX \
            or any(path.is_relative_to(other) for other in barred) \
            or any(path.parts[i:i + len(ACCOUNTS)] == ACCOUNTS for i in range(len(path.parts))):
        raise error(f"count_file 必须是仓库 .build/ 目录（{root}）里、不在数据目录和账号记录里的 *{PHOTO_SHOT_SUFFIX} 文件，"
                    f"给的是 {path}")
    if any(os.path.islink(root.joinpath(*below[:depth])) for depth in range(1, len(below) + 1)):
        raise error(f"count_file 和它所在的目录（.build/ 以下）都不能是链接：{path}")
    return {"kind": "android_photo_shot", "count_file": str(path)}

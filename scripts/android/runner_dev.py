"""The headless runner's dev-only entry options (moved out of scripts/android/runner.py, which re-exports them): the
walk probe's option table (WALK_OPTIONS) and the photo shot's count_file check (photo_shot_param, risk 735). No device,
no file is opened here."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD_ROOT = ROOT / ".build"  # the photo shot's count file lives under it (android.photo_shot.BUILD_ROOT, the same)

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


def photo_shot_param(chosen: dict[str, str], error=ValueError) -> dict:
    """MaaNikki_AndroidPhotoShot's custom_action_param from its --option values: exactly count_file=<path>, required,
    resolved (a relative path from the current directory) and strictly inside the checkout's .build/ (BUILD_ROOT, both
    resolved); ``error`` (the runner's RunnerError) otherwise. The agent checks it again (android.photo_shot.count_path);
    the file is neither created nor read here."""
    if set(chosen) != {"count_file"} or not chosen["count_file"].strip():
        raise error("MaaNikki_AndroidPhotoShot 只有一个选项，而且必须给：count_file=仓库 .build/ 目录里的计数文件路径")
    path = Path(chosen["count_file"].strip()).expanduser()
    path, root = (path if path.is_absolute() else Path.cwd() / path).resolve(), BUILD_ROOT.resolve()
    if path == root or not path.is_relative_to(root):
        raise error(f"count_file 必须是仓库 .build/ 目录（{root}）里的文件，给的是 {path}")
    return {"kind": "android_photo_shot", "count_file": str(path)}

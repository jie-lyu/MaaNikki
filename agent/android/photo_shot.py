"""Android dev entry MaaNikki_AndroidPhotoShot (risk 735, the shutter's device test series): one shutter press per run,
for measuring whether the quiet window after the shutter stops the photo freeze on BlueStacks.

Gated like MaaNikki_AndroidWalkProbe and MaaNikki_AndroidCrystalRoute (android.dev_actions): its pipeline node exists
only in resource_android/pipeline/android_photo_shot.json, in no interface, overlay, preset or client list; the agent
refuses it unless scripts/android/runner.py names it in MAANIKKI_ANDROID_DEV_ENTRIES; nikki.android.photo_shot runs it
only when both the task entry and the parameter's kind say so.

One run, from the HUD, with the product's own functions: photo.open_camera (the camera icon, the ready camera page),
photo.press (the task's guarded shutter tap: two fresh frames, shot.accept on both, the band PRESS_GAP_S and the quiet
window QUIET_AFTER_SHUTTER_S), then photo.after_press (the window waited out, the preview, its back arrow, the camera's
back arrow, the HUD; any stop there saves its frames and ends the run). It reads no wish and never touches the photo
record (photo_record.json), photo.MAX_PRESSES or rule 722 (no account binding, no record).

``count_file`` (required): a file inside the checkout's .build/ directory (the runner checks it, and so does count_path
here) holding the series' count as an ASCII integer (no file: 0). At PHOTO_SHOT_MAX nothing is sent; otherwise count+1
is written (and flushed) before the camera icon's tap, so a count that cannot be written means nothing is sent and
every run that may press is counted (a run that stops before the shutter counts too)."""
from __future__ import annotations

import os
from pathlib import Path

from android import actions, claim_records, photo

KIND = "android_photo_shot"
PHOTO_SHOT_MAX = 8  # shutter runs in one test series (the orchestrator's bound for risk 735's device tests)
BUILD_ROOT = Path(__file__).resolve().parents[2] / ".build"  # the checkout's; the runner passes a path inside it


def count_path(value) -> Path | None:
    """``value`` as an absolute path strictly inside BUILD_ROOT (both resolved, symlinks followed), else None."""
    if not isinstance(value, str) or not value.strip() or not Path(value.strip()).is_absolute():
        return None
    path, root = Path(value.strip()).resolve(), BUILD_ROOT.resolve()
    return path if path != root and path.is_relative_to(root) else None


def read_count(path: Path) -> int | None:
    """The count in ``path`` (0 when there is no file), or None when it cannot be read as a non-negative integer."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return 0
    except (OSError, UnicodeDecodeError):
        return None
    return int(text) if text.isascii() and text.isdigit() else None


def write_count(path: Path, count: int) -> bool:
    """``count`` written to ``path`` (a temporary file flushed to disk, then renamed over it); False on any error."""
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write(f"{count}\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        return True
    except OSError:
        return False


def run(rt, options: dict) -> bool:
    """One shot (see the module); True when the shutter went out and the run is back on the HUD."""
    if set(options) - {"kind", "count_file"}:
        rt.log("拍照测试的参数不对，什么都没有发送。")
        return False
    path = count_path(options.get("count_file"))
    if path is None:
        rt.log("拍照测试需要 count_file=仓库 .build/ 目录里的文件路径（绝对路径），什么都没有发送。")
        return False
    count = read_count(path)
    if count is None:
        rt.log("拍照测试的计数文件读不出一个整数，什么都没有发送。")
        return False
    if count >= PHOTO_SHOT_MAX:
        rt.log(f"拍照测试这一组已经有 {count} 次（最多 {PHOTO_SHOT_MAX} 次），什么都没有发送。")
        return False
    if not write_count(path, count + 1):  # before anything is sent: a count that cannot be written, no press
        rt.log("拍照测试的计数写不进，什么都没有发送。")
        return False
    rt.log(f"拍照测试：这一组的第 {count + 1} 次（最多 {PHOTO_SHOT_MAX} 次）。")
    shot = photo.Shot()  # no record, no account binding: shot.accept is the ready camera page and the reset margin
    try:
        if photo.open_camera(rt) is None or rt.stopped:
            return False
        if not photo.press(rt, shot, claim_records.sent_inputs):
            return False
        return bool(photo.after_press(rt, shot)) and not rt.stopped
    except (photo.Stop, actions.ScreenUnrecognised) as error:
        if not shot.sent:  # after the shutter, photo.after_press saved the frames and ended the run already
            frames = getattr(error, "frames", None) or [getattr(error, "frame", None)]
            for index, frame in enumerate(item for item in frames if item is not None):
                rt.diagnostic(f"android_photo_shot_stop_{index}", str(error), image=frame)
        rt.log(f"拍照测试停下：{error}")
        return False

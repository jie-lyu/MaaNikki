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

``count_file`` (required; risk 735 review round 1, finding 3): a file of its own namespace, named *.photo-shot-count,
strictly inside the checkout's .build/ directory but never inside the run's data directory, the runner's default one
(.build/android/runner-data) or any config/android/accounts path, with no symlink at it or in any directory between
.build/ and it (the runner checks all of this, and so does count_path here). It holds the series' count as a plain
decimal of 1-3 digits (no file: 0; at most COUNT_BYTES), read without following a symlink (O_NOFOLLOW; without it,
on Windows, nothing is sent). At PHOTO_SHOT_MAX nothing is sent; otherwise count+1 is written (a new unique temporary
file in the same directory, flushed, then renamed over it) before the camera icon's tap, so a count that cannot be
written means nothing is sent and every run that may press is counted (a run that stops before the shutter counts
too)."""
from __future__ import annotations

import os
from pathlib import Path
import re

from android import actions, claim_records, photo

KIND = "android_photo_shot"
PHOTO_SHOT_MAX = 8  # shutter runs in one test series (the orchestrator's bound for risk 735's device tests)
BUILD_ROOT = Path(__file__).resolve().parents[2] / ".build"  # the checkout's; the runner passes a path inside it
SUFFIX = ".photo-shot-count"  # the count files' own namespace (scripts/android/runner_dev.py, the same)
ACCOUNTS = ("config", "android", "accounts")  # no count file under any account's records
NOFOLLOW = getattr(os, "O_NOFOLLOW", None)  # absent on Windows: the entry refuses there, nothing sent (fail closed)
COUNT_BYTES = 16  # a count file larger than this is refused unread


def count_path(value) -> Path | None:
    """``value`` as the count file (see the module), else None. The path is taken as given (absolute, normalised, not
    resolved); a path under BUILD_ROOT as named is read under BUILD_ROOT resolved (.build/ itself may be a link)."""
    from android.device import device_input
    if not isinstance(value, str) or not value.strip() or not Path(value.strip()).is_absolute():
        return None
    path, named, root = Path(os.path.normpath(value.strip())), Path(os.path.normpath(BUILD_ROOT)), BUILD_ROOT.resolve()
    if path.is_relative_to(named) and not path.is_relative_to(root):
        path = root / path.relative_to(named)
    if not path.name.endswith(SUFFIX) or path.name == SUFFIX or path == root or not path.is_relative_to(root):
        return None
    data = device_input().root
    barred = [root / "android" / "runner-data", *([Path(data).resolve()] if data is not None else [])]
    if any(path.is_relative_to(other) for other in barred) \
            or any(path.parts[i:i + len(ACCOUNTS)] == ACCOUNTS for i in range(len(path.parts))):
        return None
    below = path.relative_to(root).parts
    if any(os.path.islink(root.joinpath(*below[:depth])) for depth in range(1, len(below) + 1)):
        return None  # a symlink at the path or in a directory between .build/ and it
    return path


def read_count(path: Path) -> int | None:
    """The count in ``path`` (0 when there is no file), read without following a symlink (O_NOFOLLOW), or None when
    it cannot be read so (no O_NOFOLLOW here), is larger than COUNT_BYTES, or is anything but a plain decimal of 1-3
    digits with optional whitespace around it."""
    if NOFOLLOW is None:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | NOFOLLOW)
    except FileNotFoundError:
        return 0
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(COUNT_BYTES + 1)
    except OSError:
        return None
    if len(raw) > COUNT_BYTES or not re.fullmatch(rb"\s*\d{1,3}\s*", raw):
        return None
    return int(raw.decode("ascii"))


def write_count(path: Path, count: int) -> bool:
    """``count`` written to ``path``: a new temporary file of a unique name in the same directory (tempfile.mkstemp,
    created exclusively), flushed to disk, then renamed over it (os.replace); False on any error (the temporary file
    removed)."""
    import tempfile
    try:
        fd, temporary = tempfile.mkstemp(prefix=".photo-shot-", suffix=".tmp", dir=path.parent)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{count}\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        return True
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        return False


def run(rt, options: dict) -> bool:
    """One shot (see the module); True when the shutter went out and the run is back on the HUD."""
    if set(options) - {"kind", "count_file"}:
        rt.log("拍照测试的参数不对，什么都没有发送。")
        return False
    if NOFOLLOW is None:
        rt.log("这台电脑上没法不跟随链接地读计数文件（没有 O_NOFOLLOW），拍照测试什么都没有发送。")
        return False
    path = count_path(options.get("count_file"))
    if path is None:
        rt.log(f"拍照测试需要 count_file=仓库 .build/ 目录里、不在数据目录里、不经过链接的 *{SUFFIX} 文件（绝对路径），"
               "什么都没有发送。")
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
        photo.hold_quiet()  # risk 735: nothing saved or logged inside a window (photo.press held it already)
        if not shot.sent:  # after the shutter, photo.after_press saved the frames and ended the run already
            frames = getattr(error, "frames", None) or [getattr(error, "frame", None)]
            for index, frame in enumerate(item for item in frames if item is not None):
                rt.diagnostic(f"android_photo_shot_stop_{index}", str(error), image=frame)
        rt.log(f"拍照测试停下：{error}")
        return False

"""Local check of the Android account reader (android.account) on saved device frames; not part of the offline
suite (.build/ is not in the repository). No device, no input.

    python -I -X utf8 scripts/android/account_frames.py [--build DIR] [--exclude NAME ...] [--max-frames N]
        [--max-seconds S] [--max-rss-mb MB]

DIR defaults to .build/android; --exclude skips a top-level folder of DIR (e.g. another account's frames, judged in
a session of their own). Every 1280x720 PNG/JPG under DIR whose UID corner is not masked (diagnostic images are) is
classified with android.actions.read_screen; on each HUD frame account.read_uid runs as identify does on one capture
(the real nodes: the walker's full-frame OCR pass for the HUD gate, the UID from its enlarged slot at every scale).
Printed: the frames seen, the HUD frames, how many gave a UID, the refusal reasons with their counts, and how many
distinct accounts the readable frames name (as "account 1", "account 2", ... with frame counts): never a path, a UID
or an account key. One recognizer through scripts/android/replay.py (its frame, wall-time and memory limits); run it
in the foreground and never two at once. read_frames is the same pass for a local wrapper that groups frames itself
(it yields account keys, never digits).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))


def unmasked(image) -> bool:
    """A full device frame whose UID corner still shows (diagnostics black it out: diagnostic_images.json)."""
    if image is None or image.shape[:2] != (720, 1280):
        return False
    return int(image[678:720, 0:210].max()) >= 8


def frame_paths(build, exclude=()) -> list:
    """The PNG/JPG files under the folders of ``build`` (not its top level), sorted, without the top-level folders
    named in ``exclude``."""
    build = Path(build)
    return sorted(p for p in build.glob("*/**/*") if p.suffix.lower() in (".png", ".jpg") and p.is_file()
                  and p.relative_to(build).parts[0] not in set(exclude))


def summarise(readings) -> dict:
    """The printed summary of ``readings``: None for a frame that is not the HUD, else (account key or None, reason)."""
    hud, reasons, accounts = 0, {}, {}
    for reading in readings:
        if reading is None:
            continue
        hud += 1
        key, reason = reading
        if key is None:
            reasons[reason] = reasons.get(reason, 0) + 1
        else:
            accounts[key] = accounts.get(key, 0) + 1
    named = {f"account {index + 1}": count for index, count in enumerate(sorted(accounts.values(), reverse=True))}
    return {"hud": hud, "read": sum(accounts.values()), "refused": reasons, "accounts": named}


def judge_frame(recognizer, _path, _image):
    """None when the frame is not the HUD, else account.read_uid's verdict on it as (the account key or None,
    reason): the digits are turned into the salted key here and never returned."""
    from android import account, actions

    def judge(recognize):
        screen = actions.read_screen(recognize)
        if screen.kind != "hud":
            return None
        digits, reason = account.read_uid(screen, recognize, recognizer.last_frame)
        return (None, reason) if digits is None else (account.account_key(digits), "")
    return recognizer.on_one_frame(judge)


def read_frames(paths, limits, stats=None):
    """Yield (path, verdict) for each unmasked frame of ``paths`` (judge_frame: None or (account key or None,
    reason), never the digits), in one replay session with ``limits``; ``stats`` (a dict) gets the session's frames
    and peak RSS in MB at the end."""
    import replay
    with replay.Replay(limits=limits) as session:
        yield from session.run(paths, judge_frame, accept=unmasked)
        if stats is not None:
            stats.update(frames=session.frames, peak_rss_mb=round(session.peak_rss / 2 ** 20))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", default=str(ROOT / ".build" / "android"))
    parser.add_argument("--exclude", action="append", default=[], metavar="NAME")
    import replay
    replay.add_arguments(parser)
    args = parser.parse_args()
    stats = {}
    readings = [reading for _path, reading in read_frames(frame_paths(args.build, args.exclude),
                                                          replay.limits_from(args), stats)]
    print(f"replay: {stats.get('frames')} frames, peak RSS {stats.get('peak_rss_mb')} MB", file=sys.stderr)
    print(json.dumps({"frames": len(readings), **summarise(readings)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

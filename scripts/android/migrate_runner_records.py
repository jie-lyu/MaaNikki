"""Copy the old runner's per-account records into the new runner's data directory, once, before its first device run.

    python3 -I scripts/android/migrate_runner_records.py --from OLD_DATA_ROOT [--to NEW_DATA_ROOT] [--dry-run]

docs/android-on-upstream-design.md 3.2: the claims awaiting confirmation and the anti-repeat marks of each game account
live under the old runner's data root (orange-spider/.build/android/runner-data). This copies its config/android/
directory (accounts/ included) to NEW_DATA_ROOT/config/android/ byte for byte, the format unchanged (the record code is
unchanged). Nothing else: not config/android-input/ (stop requests, touch markers, the owner lock), not logs/, not
frames or diagnostics. NEW_DATA_ROOT defaults to the runner's (scripts/android/runner.py DEFAULT_DATA).

Safety:
- the source is only read (no lock file is created there);
- everything is checked before the first write: only regular files and directories under config/android/ (a link
  or anything else refuses the whole copy), and a destination file that exists with other bytes refuses the whole
  copy (no record is ever overwritten; one with the same bytes is left as it is);
- the destination's owner lock (config/android-input/owner.lock, android.device.take_owner_lock) is held while
  copying, so no runner or agent on that data root is running meanwhile;
- each file is written to a temporary name beside it and renamed into place;
- nothing is printed but counts: a record's folder name is an account key, from which a UID can be recovered.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ("config", "android")  # android.device.ANDROID_CONFIG_DIR (accounts/ is under it)
INPUT_DIR = ("config", "android-input")  # android.device.ANDROID_INPUT_DIR
OWNER_LOCK = "owner.lock"


class MigrationError(Exception):
    pass


def default_destination() -> Path:
    return ROOT / ".build" / "android" / "runner-data"  # runner.DEFAULT_DATA


def plan(source_root: Path, destination_root: Path) -> tuple[list[tuple[Path, Path]], int]:
    """([(source file, destination file)] to copy, number already identical); MigrationError before any write when
    the copy is refused."""
    source = Path(source_root).joinpath(*RECORDS)
    destination = Path(destination_root).joinpath(*RECORDS)
    if source.is_symlink() or not source.is_dir():
        raise MigrationError("the old data root has no config/android directory (or it is a link)")
    if Path(source_root).resolve() == Path(destination_root).resolve():
        raise MigrationError("the source and the destination are the same data root")
    copies, identical, refusals = [], 0, []
    for directory, folders, files in os.walk(source, followlinks=False):
        directory = Path(directory)
        for name in folders:
            if (directory / name).is_symlink():
                refusals.append("a linked folder")
        for name in files:
            path = directory / name
            if path.is_symlink() or not path.is_file():
                refusals.append("a link or special file")
                continue
            target = destination / path.relative_to(source)
            for parent in (target, *target.parents):
                if parent == destination.parent:
                    break
                if parent.is_symlink():
                    refusals.append("a link on the destination side")
                    break
            if target.exists() or target.is_symlink():
                if target.is_file() and not target.is_symlink() and target.read_bytes() == path.read_bytes():
                    identical += 1
                else:
                    refusals.append("a destination record with other contents")
                continue
            copies.append((path, target))
    if refusals:
        counts = {reason: refusals.count(reason) for reason in dict.fromkeys(refusals)}
        raise MigrationError("nothing copied: " + "; ".join(f"{count} x {reason}" for reason, count in counts.items()))
    return copies, identical


def copy_records(copies: list[tuple[Path, Path]]) -> None:
    for source, target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(f".{target.name}.{os.getpid()}.migrating")
        shutil.copy2(source, staging)
        try:
            if target.exists():
                raise MigrationError("a destination record appeared while copying; stopped")
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)


def migrate(source_root: Path, destination_root: Path, *, dry_run: bool = False, take_lock=None) -> dict:
    copies, identical = plan(source_root, destination_root)
    if dry_run:
        return {"would_copy": len(copies), "identical": identical}
    if take_lock is None:
        sys.path.insert(0, str(ROOT / "agent"))
        from android.device import take_owner_lock as take_lock
    lock = Path(destination_root).joinpath(*INPUT_DIR, OWNER_LOCK)
    try:
        handle = take_lock(lock)
    except Exception as error:  # android.target.UnsupportedInput: a runner or agent holds it
        raise MigrationError(f"the destination's owner lock is held or cannot be taken: {error}") from None
    try:
        copies, identical = plan(source_root, destination_root)  # again, under the lock
        copy_records(copies)
    finally:
        handle.close()
    return {"copied": len(copies), "identical": identical}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="source", type=Path, required=True, help="the old runner's data root")
    parser.add_argument("--to", dest="destination", type=Path, default=default_destination(),
                        help="the new runner's data root (default: the runner's)")
    parser.add_argument("--dry-run", action="store_true", help="check and count, copy nothing")
    args = parser.parse_args(argv)
    try:
        result = migrate(args.source, args.destination, dry_run=args.dry_run)
    except MigrationError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(", ".join(f"{key}: {value}" for key, value in result.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

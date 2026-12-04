"""Copy the old runner's per-account records into the new runner's data directory, once, before its first device run.

    python3 -I scripts/android/migrate_runner_records.py --from OLD_DATA_ROOT [--to NEW_DATA_ROOT] [--dry-run]

docs/android-on-upstream-design.md 3.2: the claims awaiting confirmation and the anti-repeat marks of each game account
live under the old runner's data root (orange-spider/.build/android/runner-data). This copies the records the old code
writes under its config/android/ to NEW_DATA_ROOT/config/android/ byte for byte, the format unchanged (the record code
is unchanged). NEW_DATA_ROOT defaults to the runner's (scripts/android/runner.py DEFAULT_DATA).

Only the old writers' record files are copied (the old stack 5fee6e53, agent/host/android/):
- config/android/monthly_layer_tap.json                      monthly.py LAYER_TAP_FILE (one per data directory)
- config/android/accounts/<key>/<record>, <key> as account.KEY_FORM (16 lowercase hex digits), <record> one of
  daily_pending.json (daily.py PENDING_NAME), monthly_pending.json (monthly.py PENDING_NAME), redeem_codes.json
  (redeem.py RECORD_NAME), bell_attempts.json (crystal_route.py RECORD_NAME); all through account.record_path.
Left out, counted: each record's lock file beside it (<record stem>.lock: claim_records.py, redeem.py,
crystal_route.py exclusive_file_lock) and the two records kept before the per-account split
(config/android/redeem_codes.json, config/android/bell_attempts.json), which belong to an unknown account and the old
code no longer reads. Anything else under config/android/ (a stray frame, a log, a temporary file, an unknown name, a
deeper folder) refuses the whole copy. Nothing outside config/android/ is looked at: not config/android-input/ (stop
requests, touch markers, the owner lock), not logs/, not frames or diagnostics.

Safety:
- the source is only read (no lock file is created there); no link is followed: no ancestor of config/android/ (the
  data root's own ancestors included: pass resolved paths, e.g. /private/tmp rather than /tmp on macOS) and nothing
  under it may be a link;
- the two data roots must not overlap (the same directory, or one inside the other, by file system identity: a
  case-insensitive alias counts), checked before anything else;
- no ancestor of any path written (each record, its staging file, the owner lock) may be a link, checked before the
  lock; a staging file is created exclusively (O_EXCL);
- everything is checked before the first write: a destination record that exists with other bytes refuses the whole
  copy (no record is ever overwritten; one with the same bytes is left as it is), as does a link on the destination
  side;
- the destination's owner lock (config/android-input/owner.lock, android.device.take_owner_lock) is held while
  copying, so no runner or agent on that data root is running meanwhile; the plan is made again under it;
- each file is written to a temporary name beside it and renamed into place;
- nothing is printed but counts: a record's folder name is an account key, from which a UID can be recovered.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ("config", "android")  # android.device.ANDROID_CONFIG_DIR (accounts/ is under it)
ACCOUNTS = "accounts"  # android.device.ACCOUNTS_DIR = RECORDS + (ACCOUNTS,)
INPUT_DIR = ("config", "android-input")  # android.device.ANDROID_INPUT_DIR
OWNER_LOCK = "owner.lock"
ROOT_RECORDS = frozenset({"monthly_layer_tap.json"})
ACCOUNT_RECORDS = frozenset({"daily_pending.json", "monthly_pending.json", "redeem_codes.json", "bell_attempts.json"})
ACCOUNT_LOCKS = frozenset(name.rsplit(".", 1)[0] + ".lock" for name in ACCOUNT_RECORDS)
LEGACY_ROOT_RECORDS = frozenset({"redeem_codes.json", "bell_attempts.json"})
KEY_FORM = re.compile(r"[0-9a-f]{16}")  # android.account.KEY_FORM


class MigrationError(Exception):
    pass


def default_destination() -> Path:
    return ROOT / ".build" / "android" / "runner-data"  # runner.DEFAULT_DATA


def _identities(path: Path) -> list[tuple[int, int]]:
    """(st_dev, st_ino) of ``path`` and of every existing ancestor: a file system's own idea of which directory is
    which, so a case-insensitive alias (scripts and SCRIPTS) or another spelling is the same directory."""
    path = Path(os.path.abspath(path))
    found = []
    for item in (path, *path.parents):
        try:
            info = os.stat(item)
        except FileNotFoundError:
            continue
        found.append((info.st_dev, info.st_ino))
    return found


def check_roots(source_root: Path, destination_root: Path) -> None:
    """MigrationError when the two data roots are the same directory or one lies inside the other, by file system
    identity of the existing directories (not by spelling)."""
    try:
        source = os.stat(source_root)
    except OSError:
        raise MigrationError("the old data root does not exist") from None
    if (source.st_dev, source.st_ino) in _identities(destination_root):
        raise MigrationError("the destination data root is the source data root or inside it")
    if os.path.exists(destination_root):
        destination = os.stat(destination_root)
        if (destination.st_dev, destination.st_ino) in _identities(source_root):
            raise MigrationError("the source data root is inside the destination data root")


def check_no_links(path: Path, what: str) -> None:
    """MigrationError when ``path`` (as given, made absolute but not resolved) or any of its ancestors is a link."""
    path = Path(os.path.abspath(path))
    for item in (*reversed(path.parents), path):
        if os.path.islink(item):
            raise MigrationError(f"a link on the path of {what} (pass the real, resolved path)")


def staging_path(target: Path) -> Path:
    return target.with_name(f".{target.name}.{os.getpid()}.migrating")


def classify(relative: Path) -> str:
    """'record', 'lock', 'legacy' or 'unknown' for a file at ``relative`` under config/android/."""
    parts = relative.parts
    if len(parts) == 1:
        if parts[0] in ROOT_RECORDS:
            return "record"
        return "legacy" if parts[0] in LEGACY_ROOT_RECORDS else "unknown"
    if len(parts) == 3 and parts[0] == ACCOUNTS and KEY_FORM.fullmatch(parts[1]):
        if parts[2] in ACCOUNT_RECORDS:
            return "record"
        if parts[2] in ACCOUNT_LOCKS:
            return "lock"
    return "unknown"


def account_folder(relative: Path) -> bool:
    parts = relative.parts
    return parts == (ACCOUNTS,) or (len(parts) == 2 and parts[0] == ACCOUNTS and bool(KEY_FORM.fullmatch(parts[1])))


def plan(source_root: Path, destination_root: Path) -> tuple[list[tuple[Path, Path]], dict]:
    """([(source file, destination file)] to copy, counts); MigrationError before any write when refused."""
    check_roots(source_root, destination_root)
    source_root, destination_root = Path(source_root), Path(destination_root)
    source = source_root.joinpath(*RECORDS)
    check_no_links(source, "the old records")
    check_no_links(destination_root.joinpath(*INPUT_DIR, OWNER_LOCK), "the destination's owner lock")
    if not source.is_dir():
        raise MigrationError("the old data root has no config/android directory")
    destination = destination_root.joinpath(*RECORDS)
    copies, counts, refusals = [], {"identical": 0, "locks_left": 0, "legacy_left": 0}, []
    for directory, folders, files in os.walk(source, followlinks=False):
        directory = Path(directory)
        for name in folders:
            folder = directory / name
            if folder.is_symlink():
                refusals.append("a linked folder")
            elif not account_folder(folder.relative_to(source)):
                refusals.append("a folder that is not an account's record folder")
        for name in files:
            path = directory / name
            relative = path.relative_to(source)
            if path.is_symlink() or not path.is_file():
                refusals.append("a link or special file")
                continue
            kind = classify(relative)
            if kind == "unknown":
                refusals.append("a file that is not one of the old records")
                continue
            if kind in ("lock", "legacy"):
                counts["locks_left" if kind == "lock" else "legacy_left"] += 1
                continue
            target = destination / relative
            try:
                check_no_links(target, "a destination record")
            except MigrationError:
                refusals.append("a link on the destination side")
                continue
            if os.path.lexists(staging_path(target)):
                refusals.append("a staging file left on the destination side")
                continue
            if target.exists():
                if target.is_file() and target.read_bytes() == path.read_bytes():
                    counts["identical"] += 1
                else:
                    refusals.append("a destination record with other contents")
                continue
            copies.append((path, target))
    if refusals:
        tally = {reason: refusals.count(reason) for reason in dict.fromkeys(refusals)}
        raise MigrationError("nothing copied: " + "; ".join(f"{count} x {reason}" for reason, count in tally.items()))
    return copies, counts


def copy_records(copies: list[tuple[Path, Path]]) -> None:
    for source, target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        check_no_links(target, "a destination record")
        staging = staging_path(target)
        try:
            descriptor = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            raise MigrationError("a staging file appeared on the destination side; stopped") from None
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(source.read_bytes())
            shutil.copystat(source, staging)
            if target.exists():
                raise MigrationError("a destination record appeared while copying; stopped")
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)


def migrate(source_root: Path, destination_root: Path, *, dry_run: bool = False, take_lock=None) -> dict:
    copies, counts = plan(source_root, destination_root)  # the roots are checked before the lock is taken
    if dry_run:
        return {"would_copy": len(copies), **counts}
    if take_lock is None:
        sys.path.insert(0, str(ROOT / "agent"))
        from android.device import take_owner_lock as take_lock
    lock = Path(destination_root).joinpath(*INPUT_DIR, OWNER_LOCK)
    check_no_links(lock, "the destination's owner lock")  # plan() checked it too; nothing written since
    try:
        handle = take_lock(lock)
    except Exception as error:  # android.target.UnsupportedInput: a runner or agent holds it
        raise MigrationError(f"the destination's owner lock is held or cannot be taken: {error}") from None
    try:
        copies, counts = plan(source_root, destination_root)  # again, under the lock
        copy_records(copies)
    finally:
        handle.close()
    return {"copied": len(copies), **counts}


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

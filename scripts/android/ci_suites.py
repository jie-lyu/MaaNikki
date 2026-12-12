"""Run the Android test files one at a time for CI, each bounded, with evidence when one is slow, hangs or runs away.

python -B scripts/android/ci_suites.py --log-dir DIR [--timeout S] [--snapshot-after S] [guard limits] FILE...

Each file runs as ``<this python> -B FILE -v`` in a new session (its own process group) with stdin closed and its
output written to ``DIR/<file>.log``, never to this process's own stdout, so a grandchild that outlives the test cannot
hold the CI step's output pipe open. The log is copied to stdout after the file ends.

While a file runs it is watched every second: a file still running after --snapshot-after seconds gets a snapshot (its
processes, with ``sample`` stacks on macOS) without being stopped; after --timeout seconds, or at once when a resource
guard trips (its processes' total RSS, their number, the machine's available memory or the free disk space), it is
stopped: a snapshot, SIGABRT (PYTHONFAULTHANDLER is set, so the test's Python stacks land in its log), then SIGKILL for
everything in its process group and below it. The guards keep a runaway test from wedging the whole CI machine, which
leaves no log at all. A heartbeat line with those figures is printed every --heartbeat seconds. Processes left over
after a file ends are reported and killed. Start and end times are printed per file and written to DIR/summary.txt.
Exit status 1 if any file failed, timed out or was stopped by a guard. Tooling for the fork's CI only; no device.
"""
from __future__ import annotations

import argparse
import datetime
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

GIB = 1024 ** 3


def stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S")


def processes() -> list[tuple[int, int, int, int, str, str]]:
    """(pid, ppid, pgid, rss bytes, elapsed, command) for every process, from ps; empty if ps fails."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,rss=,etime=,command="], capture_output=True,
                             text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 5)
        if len(parts) >= 5 and all(part.isdigit() for part in parts[:4]):
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]) * 1024, parts[4],
                         parts[5] if len(parts) > 5 else ""))
    return rows


def members(root: int, rows=None, known=None) -> list:
    """The processes in root's process group, those seen earlier in this file's run (`known`: pid -> command, matched
    on both so a reused pid is left alone) and every descendant of any of them (one in its own session too)."""
    rows = processes() if rows is None else rows
    me = os.getpid()
    known = known or {}
    found = {row[0]: row for row in rows
             if row[0] != me and (row[2] == root or known.get(row[0]) == row[5])}
    children: dict[int, list] = {}
    for row in rows:
        children.setdefault(row[1], []).append(row)
    stack = [root, *found]
    while stack:
        for row in children.get(stack.pop(), []):
            if row[0] not in found and row[0] != me:
                found[row[0]] = row
                stack.append(row[0])
    return sorted(found.values())


def available_memory() -> int | None:
    """Free + inactive + speculative + purgeable pages on macOS (vm_stat); MemAvailable on Linux; None elsewhere."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=30,
                                 stdin=subprocess.DEVNULL).stdout
            size = int(re.search(r"page size of (\d+) bytes", out).group(1))
            pages = 0
            for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
                found = re.search(re.escape(key) + r":\s+(\d+)", out)
                pages += int(found.group(1)) if found else 0
            return pages * size
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo", encoding="ascii") as meminfo:
                for line in meminfo:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
    except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
        pass
    return None


def free_disk(paths) -> int:
    free = []
    for path in paths:
        try:
            free.append(shutil.disk_usage(path).free)
        except OSError:
            pass
    return min(free) if free else -1


def describe_rows(rows, limit: int = 40) -> list[str]:
    return [f"pid={pid} ppid={ppid} pgid={pgid} rss={rss / GIB:.2f}G etime={elapsed} {command[:300]}"
            for pid, ppid, pgid, rss, elapsed, command in rows[:limit]]


def snapshot(root: int, log_dir: Path, label: str, stacks: bool = True, known=None) -> None:
    """Best effort: a failure here (a full disk, say) is printed and never keeps the test from being stopped."""
    try:
        _snapshot(root, log_dir, label, stacks, known)
    except Exception as error:  # noqa: BLE001
        print(f"   [{stamp()}] snapshot {label} failed: {error!r}", flush=True)


def _snapshot(root: int, log_dir: Path, label: str, stacks: bool, known) -> None:
    rows = processes()
    own = members(root, rows, known)
    biggest = sorted(rows, key=lambda row: row[3], reverse=True)[:15]
    path = log_dir / f"{label}.txt"
    with open(path, "w", encoding="utf-8") as out:
        out.write(f"{stamp()} processes of group {root}:\n")
        out.writelines(f"  {line}\n" for line in describe_rows(own, 200))
        out.write("largest processes on the machine:\n")
        out.writelines(f"  {line}\n" for line in describe_rows(biggest))
    print(f"   [{stamp()}] snapshot {path.name}: {len(own)} process(es) in the test's group", flush=True)
    for line in describe_rows(own, 20):
        print(f"     {line}", flush=True)
    print("     largest on the machine:", flush=True)
    for line in describe_rows(biggest, 5):
        print(f"     {line}", flush=True)
    if stacks and sys.platform == "darwin":
        for pid, *_ in own[:4]:  # at most about 4 x 20 s before the file is stopped
            target = log_dir / f"{label}-sample-{pid}.txt"
            try:
                subprocess.run(["sample", str(pid), "2", "-file", str(target)], capture_output=True, timeout=20,
                               stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as error:
                print(f"     sample {pid}: {error!r}", flush=True)


def kill_all(root: int, sig: int, known=None) -> None:
    targets = members(root, known=known)  # found before signalling, so nothing reparented in between is missed
    try:
        os.killpg(root, sig)
    except OSError:
        pass
    for pid, *_ in targets:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def stop(process: subprocess.Popen, known) -> str:
    """SIGABRT to the test (its Python stacks), then SIGKILL for all of it; "" or why it could not be confirmed."""
    known.update({row[0]: row[5] for row in members(process.pid, known=known)})
    try:
        process.send_signal(signal.SIGABRT)  # faulthandler writes every thread's Python stack to the log
        process.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass
    kill_all(process.pid, signal.SIGKILL, known)
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:  # stuck in the kernel: never wait on it (that would hang this runner too)
        return f"; pid {process.pid} did not exit after SIGKILL (unkillable, likely stuck in a kernel call)"
    return ""


def guard(args, own, available, disk) -> str:
    """Why the file must be stopped now ("" if nothing tripped)."""
    rss = sum(row[3] for row in own)
    if rss > args.max_rss_gb * GIB:
        return f"its processes use {rss / GIB:.1f} GiB (limit {args.max_rss_gb} GiB)"
    if len(own) > args.max_processes:
        return f"it has {len(own)} processes (limit {args.max_processes})"
    if available is not None and available < args.min_available_gb * GIB:
        return f"the machine has {available / GIB:.1f} GiB available (limit {args.min_available_gb} GiB)"
    if 0 <= disk < args.min_disk_gb * GIB:
        return f"the disk has {disk / GIB:.1f} GiB free (limit {args.min_disk_gb} GiB)"
    return ""


def run_one(test: Path, args) -> tuple[str, float]:
    name, log_dir = test.stem, args.log_dir
    log_path = log_dir / f"{name}.log"
    env = {**os.environ, "PYTHONFAULTHANDLER": "1"}
    started = time.monotonic()
    print(f"== {test} start {stamp()}", flush=True)
    with open(log_path, "wb") as log:
        # --durations (Python 3.12): the slowest tests of the file, so a slow file shows where its time went.
        process = subprocess.Popen([sys.executable, "-B", str(test), "-v", "--durations", "10"],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env,
                                   start_new_session=True, close_fds=True)
    status, peak, known = "", 0, {}  # known: pid -> command of every process seen in this file's run
    try:
        status, peak = watch(process, args, name, started, known)
    finally:
        if not status:  # this runner itself failed while watching: never leave the test running
            stop(process, known)
    left = members(process.pid, known=known)
    if left:
        print(f"   [{stamp()}] {len(left)} process(es) left after the test ended, killed:", flush=True)
        for line in describe_rows(left):
            print(f"     {line}", flush=True)
        kill_all(process.pid, signal.SIGKILL, known)
        status += f" ({len(left)} leftover process(es))"
    duration = time.monotonic() - started
    echo(log_path)
    print(f"== {test} end {stamp()} {duration:.1f}s peak rss {peak / GIB:.2f} GiB {status}", flush=True)
    return status, duration


ECHO_BYTES = 256 * 1024


def echo(log_path: Path) -> None:
    """The file's log on stdout, its last ECHO_BYTES only (the whole log stays in the uploaded folder)."""
    try:
        size = log_path.stat().st_size
        with open(log_path, "rb") as log:
            if size > ECHO_BYTES:
                log.seek(size - ECHO_BYTES)
                print(f"   ... {size - ECHO_BYTES} bytes of the log left out here, see {log_path.name}", flush=True)
            sys.stdout.write(log.read().decode("utf-8", errors="replace"))
    except OSError as error:
        print(f"   log {log_path.name}: {error!r}", flush=True)


def watch(process: subprocess.Popen, args, name: str, started: float, known: dict) -> tuple[str, int]:
    """Poll the file's processes every second until it ends, a limit is reached or a guard trips."""
    log_dir = args.log_dir
    disks = [str(log_dir), os.environ.get("TMPDIR") or "/tmp"]
    snapped, last_beat, peak = False, started, 0
    while True:
        try:
            code = process.wait(timeout=1)
            return ("ok" if code == 0 else f"failed rc={code}"), peak
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        elapsed = now - started
        own = members(process.pid, known=known)
        known.update({row[0]: row[5] for row in own})
        available, disk = available_memory(), free_disk(disks)
        rss = sum(row[3] for row in own)
        peak = max(peak, rss)
        if now - last_beat >= args.heartbeat:
            last_beat = now
            print(f"   [{stamp()}] {elapsed:.0f}s: {len(own)} process(es), rss {rss / GIB:.2f} GiB, available "
                  f"{(available or 0) / GIB:.1f} GiB, disk free {disk / GIB:.1f} GiB", flush=True)
        reason = guard(args, own, available, disk)
        if reason:
            print(f"   [{stamp()}] resource guard: {reason}", flush=True)
            snapshot(process.pid, log_dir, f"{name}-guard", stacks=False, known=known)
            return f"stopped by the resource guard: {reason}" + stop(process, known), peak
        if not snapped and elapsed >= args.snapshot_after:
            snapped = True
            snapshot(process.pid, log_dir, f"{name}-slow", known=known)
        if elapsed >= args.timeout:
            snapshot(process.pid, log_dir, f"{name}-timeout", known=known)
            return f"timed out after {args.timeout:.0f}s" + stop(process, known), peak


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log-dir", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--snapshot-after", type=float, default=180)
    parser.add_argument("--heartbeat", type=float, default=30)
    parser.add_argument("--max-rss-gb", type=float, default=6)
    parser.add_argument("--max-processes", type=int, default=64)
    parser.add_argument("--min-available-gb", type=float, default=1)
    parser.add_argument("--min-disk-gb", type=float, default=3)
    parser.add_argument("tests", nargs="+", type=Path)
    args = parser.parse_args(argv)
    args.log_dir.mkdir(parents=True, exist_ok=True)
    print(f"== start {stamp()}: available memory {(available_memory() or 0) / GIB:.1f} GiB, disk free "
          f"{free_disk([str(args.log_dir)]) / GIB:.1f} GiB, {len(args.tests)} file(s)", flush=True)
    failed, lines = [], []
    for test in args.tests:
        status, duration = run_one(test, args)
        lines.append(f"{duration:8.1f}s  {status:<40}  {test}")
        with open(args.log_dir / "summary.txt", "a" if lines[:-1] else "w", encoding="utf-8") as out:
            out.write(lines[-1] + "\n")
        if not status.startswith("ok"):  # leftovers are reported and killed, not a failure by themselves
            failed.append(str(test))
    print("\n".join(["== summary"] + lines), flush=True)
    if failed:
        print("failed: " + " ".join(failed), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

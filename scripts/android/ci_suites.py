"""Run the Android test files one at a time for CI, each bounded, with evidence when one is slow or hangs.

python -B scripts/android/ci_suites.py --log-dir DIR [--timeout S] [--snapshot-after S] FILE...

Each file runs as ``<this python> -B FILE -v`` in a new session (its own process group) with stdin closed and its
output written to ``DIR/<file>.log``, never to this process's own stdout, so a grandchild that outlives the test cannot
hold the CI step's output pipe open. The log is copied to stdout after the file ends. A file still running after
--snapshot-after seconds gets a snapshot (its processes, with ``sample`` stacks on macOS) without being stopped; after
--timeout seconds it gets a second snapshot, SIGABRT (PYTHONFAULTHANDLER is set, so the test's Python stacks land in
its log) and then SIGKILL for everything in its process group and below it. Processes left over after a file ends
normally are reported and killed the same way. Start and end times are printed per file and written to
DIR/summary.txt. Exit status 1 if any file failed or timed out. Tooling for the fork's CI only; touches no device.
"""
from __future__ import annotations

import argparse
import datetime
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S")


def processes() -> list[tuple[int, int, int, str, str]]:
    """(pid, ppid, pgid, elapsed, command) for every process, from ps; empty if ps fails."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,etime=,command="], capture_output=True, text=True,
                             timeout=30, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4 and parts[0].isdigit():
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), parts[3], parts[4] if len(parts) > 4 else ""))
    return rows


def members(root: int, rows=None) -> list[tuple[int, int, int, str, str]]:
    """The processes in root's process group plus every descendant of root (one that started its own group too)."""
    rows = processes() if rows is None else rows
    found = {row[0]: row for row in rows if row[2] == root and row[0] != os.getpid()}
    children: dict[int, list] = {}
    for row in rows:
        children.setdefault(row[1], []).append(row)
    stack = [root]
    while stack:
        for row in children.get(stack.pop(), []):
            if row[0] not in found and row[0] != os.getpid():
                found[row[0]] = row
                stack.append(row[0])
    return sorted(found.values())


def snapshot(root: int, log_dir: Path, label: str) -> None:
    rows = members(root)
    path = log_dir / f"{label}.txt"
    with open(path, "w", encoding="utf-8") as out:
        out.write(f"{stamp()} processes of group {root}:\n")
        for pid, ppid, pgid, elapsed, command in rows:
            out.write(f"  pid={pid} ppid={ppid} pgid={pgid} etime={elapsed} {command[:400]}\n")
    print(f"   [{stamp()}] snapshot {path.name}: {len(rows)} process(es)", flush=True)
    for pid, ppid, pgid, elapsed, command in rows:
        print(f"     pid={pid} ppid={ppid} pgid={pgid} etime={elapsed} {command[:200]}", flush=True)
    if sys.platform == "darwin":
        for pid, *_ in rows[:8]:
            target = log_dir / f"{label}-sample-{pid}.txt"
            try:
                subprocess.run(["sample", str(pid), "3", "-file", str(target)], capture_output=True, timeout=60,
                               stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as error:
                print(f"     sample {pid}: {error!r}", flush=True)


def kill_all(root: int, sig: int) -> None:
    for pid, *_ in members(root):
        try:
            os.kill(pid, sig)
        except OSError:
            pass
    try:
        os.killpg(root, sig)
    except OSError:
        pass


def run_one(test: Path, log_dir: Path, timeout: float, snapshot_after: float) -> tuple[str, float]:
    name = test.stem
    log_path = log_dir / f"{name}.log"
    env = {**os.environ, "PYTHONFAULTHANDLER": "1"}
    started = time.monotonic()
    print(f"== {test} start {stamp()}", flush=True)
    with open(log_path, "wb") as log:
        # --durations (Python 3.12): the slowest tests of the file, so a slow file shows where its time went.
        process = subprocess.Popen([sys.executable, "-B", str(test), "-v", "--durations", "10"],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env,
                                   start_new_session=True, close_fds=True)
    status, snapped = "", False
    while True:
        try:
            code = process.wait(timeout=5)
            status = "ok" if code == 0 else f"failed rc={code}"
            break
        except subprocess.TimeoutExpired:
            pass
        elapsed = time.monotonic() - started
        if not snapped and elapsed >= snapshot_after:
            snapped = True
            snapshot(process.pid, log_dir, f"{name}-slow")
        if elapsed >= timeout:
            snapshot(process.pid, log_dir, f"{name}-timeout")
            try:
                process.send_signal(signal.SIGABRT)  # faulthandler writes every thread's Python stack to the log
                process.wait(timeout=15)
            except (OSError, subprocess.TimeoutExpired):
                pass
            kill_all(process.pid, signal.SIGKILL)
            process.wait()
            status = f"timed out after {timeout:.0f}s"
            break
    left = members(process.pid)
    if left:
        print(f"   [{stamp()}] {len(left)} process(es) left after the test ended, killed:", flush=True)
        for pid, ppid, pgid, elapsed_, command in left:
            print(f"     pid={pid} ppid={ppid} pgid={pgid} etime={elapsed_} {command[:200]}", flush=True)
        kill_all(process.pid, signal.SIGKILL)
        status += f" ({len(left)} leftover process(es))"
    duration = time.monotonic() - started
    sys.stdout.write(log_path.read_text(encoding="utf-8", errors="replace"))
    print(f"== {test} end {stamp()} {duration:.1f}s {status}", flush=True)
    return status, duration


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log-dir", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--snapshot-after", type=float, default=180)
    parser.add_argument("tests", nargs="+", type=Path)
    args = parser.parse_args(argv)
    args.log_dir.mkdir(parents=True, exist_ok=True)
    failed, lines = [], []
    for test in args.tests:
        status, duration = run_one(test, args.log_dir, args.timeout, args.snapshot_after)
        lines.append(f"{duration:8.1f}s  {status:<40}  {test}")
        with open(args.log_dir / "summary.txt", "w", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
        if not status.startswith("ok"):  # leftovers are reported and killed, not a failure by themselves
            failed.append(str(test))
    print("\n".join(["== summary"] + lines), flush=True)
    if failed:
        print("failed: " + " ".join(failed), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

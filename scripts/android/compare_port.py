"""Normalised line-for-line comparison of the old stack's Android files with their ports on this branch
(docs/android-on-upstream-design.md section 5, «页面逻辑没变怎么便宜地证明»).

    python3 -I scripts/android/compare_port.py --old-root DIR [--step P3] [--out FILE] [--context N]

DIR is an extracted copy of the old stack (git -C <old worktree> archive 5fee6e53 | tar -x -C DIR); the old worktree
itself is never read or written. Each old file of PAIRS is normalised line by line by RENAMES (the import and name
moves of the port: host.android -> android, host -> android.device / android.target, app_paths -> android.paths,
task_control names -> the Android session's, the script moves, ...) and by the pair's own renames, then compared with
the new file; every remaining differing line is reported, with its line numbers on both sides. A directory pair
compares every file under it by relative path (binary files byte for byte) and lists files on one side only.

The tables are meant to grow with the port: step P4 adds its page modules to PAIRS (and any rename it needs to
RENAMES). The report is Markdown; it quotes code only (old and new source lines), never data.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import difflib
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]

# (pattern, replacement) applied in order to every old line; regular expressions.
RENAMES: tuple[tuple[str, str], ...] = (
    # agent/host -> agent/android (docs/android-p2-method-map.md section 1)
    (r"^(\s*)from host import connect_target\b", r"\1from android.target import connect_target"),
    (r"^(\s*)from host import UnsupportedInput$", r"\1from android.target import UnsupportedInput"),
    (r"^(\s*)from host import ", r"\1from android.device import "),
    (r"\bhost\.android\b", "android"),
    (r"^(\s*)import host$", r"\1from android import device"),
    (r"patch\.object\(host, ", "patch.object(device, "),
    (r"^(\s*)from host\.macos import quartz as q\b", r"\1import mac_quartz as q"),
    (r"\"host\.macos\.quartz\"", "\"mac_quartz\""),
    (r"^(\s*)from app_paths import ", r"\1from android.paths import "),
    (r"^(\s*)from task_control import task_time as time$", r"\1from android.session import android_time as time"),
    (r"^(\s*)from task_control import (ForegroundChanged|TaskStopped|active_session|message_override)\b",
     r"\1from android.session import \2"),
    (r"\btask_control\.task_session\b", "android.session.android_session"),
    (r"\btask_control\.ForegroundSession\b", "android.session.AndroidSession"),
    (r"^(\s*)from performance import record$", r"\1from android.runtime import record"),
    (r"^(\s*)from message_log import redact$", r"\1from android.account import scrub as redact"),
    (r"\bdaily\.runtime\.Runtime\b", "android.runtime.AndroidRuntime"),
    (r"patch\(\"daily\.runtime\.", "patch(\"android.runtime."),
    (r"patch\(\"task_control\.", "patch(\"android.session."),
    # the script moves (design 4.1, 4.2)
    (r"scripts/android_interface\.py", "scripts/android/interface.py"),
    (r"scripts/android_dev_home\.py", "scripts/android/dev_home.py"),
    (r"scripts/android/test_probe\.py", "scripts/test_android_probe.py"),
    (r"^(\s*)from android_interface import ", r"\1from interface import "),
    (r"^(\s*)import android_dev_home$", r"\1import dev_home as android_dev_home"),
    # the data directory the client and the runner give the agent (design 3.2)
    (r"\bMAANIKKI_DATA_ROOT\b", "MAANIKKI_DATA_DIR"),
    # the read-only check's entry (design 2.2(d): the public MaaNikki_Android_* entries)
    (r"\bMaaNikki_AndroidCheck\b", "MaaNikki_Android_Check"),
)


@dataclass(frozen=True)
class Pair:
    old: str
    new: str
    step: str
    renames: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    note: str = ""


MOVED_SCRIPT = ((r"Path\(__file__\)\.resolve\(\)\.parents\[1\]", "Path(__file__).resolve().parents[2]"),)

PAIRS: tuple[Pair, ...] = (
    Pair("resource_android", "resource_android", "P3"),
    Pair("scripts/fixtures/android", "scripts/fixtures/android", "P3"),
    Pair("build/android/interface-overlay.json", "build/android/interface-overlay.json", "P3",
         note="rewritten: the eight tasks, descriptions from agent/host/android/tasks.json"),
    Pair("scripts/android_interface.py", "scripts/android/interface.py", "P3",
         note="rewritten: the synthesis of design 3.4 replaces the Mac overlay"),
    Pair("scripts/android_dev_home.py", "scripts/android/dev_home.py", "P3",
         renames=MOVED_SCRIPT + ((r"sys\.path\.insert\(0, str\(ROOT / \"scripts\"\)\)",
                                  "sys.path.insert(0, str(ROOT / \"scripts\" / \"android\"))"),)),
    Pair("scripts/android/probe.py", "scripts/android/probe.py", "P3"),
    Pair("scripts/android/replay.py", "scripts/android/replay.py", "P3"),
    Pair("scripts/android/runner.py", "scripts/android/runner.py", "P3"),
    Pair("scripts/android/fresh_check.py", "scripts/android/fresh_check.py", "P3"),
    Pair("scripts/android/account_frames.py", "scripts/android/account_frames.py", "P3"),
    Pair("agent/host/macos/quartz.py", "scripts/android/mac_quartz.py", "P3",
         note="the read-only subset the probe's host window report uses"),
    Pair("scripts/android/test_probe.py", "scripts/test_android_probe.py", "P3",
         renames=((r"HERE / \"probe\.py\"", "HERE / \"android\" / \"probe.py\""),)),
    Pair("scripts/test_android_overlay.py", "scripts/test_android_overlay.py", "P3",
         note="largely rewritten: the synthesis tests replace the Mac overlay tests"),
    Pair("scripts/test_android_runner.py", "scripts/test_android_runner.py", "P3"),
    Pair("scripts/test_android_replay.py", "scripts/test_android_replay.py", "P3"),
)


def is_text(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return b"\0" not in data


def normalise(lines: list[str], renames) -> list[str]:
    compiled = [(re.compile(pattern), replacement) for pattern, replacement in (*RENAMES, *renames)]
    result = []
    for line in lines:
        for pattern, replacement in compiled:
            line = pattern.sub(replacement, line)
        result.append(line)
    return result


@dataclass
class FileResult:
    old: str | None
    new: str | None
    status: str  # identical, identical after normalisation, different, only in old, only in new, binary different
    hunks: list = field(default_factory=list)  # (old_start, old_lines, new_start, new_lines)
    renamed_lines: int = 0


def compare_files(old_path: Path | None, new_path: Path | None, renames, old_name, new_name) -> FileResult:
    if old_path is None:
        return FileResult(old_name, new_name, "only in new")
    if new_path is None:
        return FileResult(old_name, new_name, "only in old")
    old_bytes, new_bytes = old_path.read_bytes(), new_path.read_bytes()
    if old_bytes == new_bytes:
        return FileResult(old_name, new_name, "identical")
    if not (is_text(old_bytes) and is_text(new_bytes)):
        return FileResult(old_name, new_name, "binary different")
    old_lines = old_bytes.decode("utf-8").splitlines()
    new_lines = new_bytes.decode("utf-8").splitlines()
    normalised = normalise(old_lines, renames)
    renamed = sum(a != b for a, b in zip(old_lines, normalised))
    if normalised == new_lines:
        return FileResult(old_name, new_name, "identical after normalisation", renamed_lines=renamed)
    hunks = []
    matcher = difflib.SequenceMatcher(None, normalised, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            hunks.append((i1 + 1, normalised[i1:i2], j1 + 1, new_lines[j1:j2]))
    return FileResult(old_name, new_name, "different", hunks, renamed)


def compare_pair(pair: Pair, old_root: Path, new_root: Path) -> list[FileResult]:
    old, new = old_root / pair.old, new_root / pair.new
    if old.is_dir() or new.is_dir():
        old_files = {p.relative_to(old).as_posix(): p for p in sorted(old.rglob("*")) if p.is_file()} \
            if old.is_dir() else {}
        new_files = {p.relative_to(new).as_posix(): p for p in sorted(new.rglob("*")) if p.is_file()} \
            if new.is_dir() else {}
        return [compare_files(old_files.get(name), new_files.get(name), pair.renames,
                              f"{pair.old}/{name}" if name in old_files else None,
                              f"{pair.new}/{name}" if name in new_files else None)
                for name in sorted(set(old_files) | set(new_files))
                if "__pycache__" not in name]
    return [compare_files(old if old.is_file() else None, new if new.is_file() else None, pair.renames,
                          pair.old, pair.new)]


def render(results: list[tuple[Pair, list[FileResult]]], step: str | None) -> str:
    out = [f"# compare_port report{f' ({step})' if step else ''}", ""]
    counts: dict[str, int] = {}
    for _pair, files in results:
        for result in files:
            counts[result.status] = counts.get(result.status, 0) + 1
    out.append("Summary: " + ", ".join(f"{status}: {count}" for status, count in sorted(counts.items())))
    out.append("")
    for pair, files in results:
        title = pair.old if pair.old == pair.new else f"{pair.old} -> {pair.new}"
        out.append(f"## {title}")
        if pair.note:
            out.append(f"Note: {pair.note}")
        out.append("")
        quiet = [r for r in files if r.status in ("identical", "identical after normalisation")]
        if len(files) > 1:
            out.append(f"{len(quiet)} of {len(files)} files identical (after normalisation).")
            out.append("")
        for result in files:
            if len(files) > 1 and result in quiet:
                continue
            name = result.new or result.old
            extra = f", {result.renamed_lines} lines renamed" if result.renamed_lines else ""
            out.append(f"### {name}: {result.status}{extra}")
            for old_start, old_lines, new_start, new_lines in result.hunks:
                out.append("")
                out.append(f"old {old_start}+{len(old_lines)} / new {new_start}+{len(new_lines)}")
                out.append("```diff")
                out.extend(f"-{line}" for line in old_lines)
                out.extend(f"+{line}" for line in new_lines)
                out.append("```")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old-root", type=Path, required=True, help="an extracted copy of the old stack")
    parser.add_argument("--new-root", type=Path, default=ROOT)
    parser.add_argument("--step", help="only the pairs of this step (P3, P4, ...)")
    parser.add_argument("--out", type=Path, help="write the report here instead of stdout")
    args = parser.parse_args(argv)
    if not (args.old_root / "agent").is_dir():
        print(f"error: {args.old_root} is not an extracted copy of the old stack", file=sys.stderr)
        return 2
    pairs = [pair for pair in PAIRS if args.step is None or pair.step == args.step]
    results = [(pair, compare_pair(pair, args.old_root, args.new_root)) for pair in pairs]
    text = render(results, args.step)
    if args.out is None:
        sys.stdout.buffer.write(text.encode("utf-8"))
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

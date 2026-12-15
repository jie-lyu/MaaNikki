"""Normalised line-for-line comparison of the old stack's Android files with their ports on this branch
(docs/android-on-upstream-design.md section 5, «页面逻辑没变怎么便宜地证明»).

    python3 -I scripts/android/compare_port.py --old-repo OLD_WORKTREE --old-rev REV --step P3 [--out FILE]

The old side is read from Git only (``git ls-tree`` and ``git cat-file`` at REV in OLD_WORKTREE: read-only, nothing
there is run or written); the new side is this branch's tracked files (``git ls-files``) as they are in the working
tree. A file pair's inventory is therefore the tracked one on both sides: an untracked or cache file never enters
it, and a tracked file is never left out.

Normalisation is scoped (review P3 round 1, finding 4):
- resource JSON, Markdown, images and every other non-Python file: compared literally, byte for byte;
- Python: IMPORT_RENAMES only on import lines (``from X import`` / ``import X``); DOC_RENAMES only inside comments and
  docstrings (found with tokenize and ast); and the pair's own CALL_SITES, each an explicit pattern for one listed
  call site or field. Nothing else in a Python file is renamed, so a changed string in code always shows.
Every remaining differing line is reported with its line numbers on both sides; the counts of renamed lines per kind
are reported too.

The tables are meant to grow with the port: step P4 adds its page modules to PAIRS (and any rename it needs). An
unknown step, an empty selection or a declared pair with no tracked file on either side is an error. The report is
Markdown; it quotes code only (old and new source lines), never data.
"""
from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass, field
import difflib
import io
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tokenize

ROOT = Path(__file__).resolve().parents[2]

# Import lines only (docs/android-p2-method-map.md section 1, and the script moves of design 4.1/4.2).
IMPORT_RENAMES: tuple[tuple[str, str], ...] = (
    (r"^(\s*)from host import connect_target\b", r"\1from android.target import connect_target"),
    (r"^(\s*)from host import UnsupportedInput$", r"\1from android.target import UnsupportedInput"),
    (r"^(\s*)from host import ", r"\1from android.device import "),
    (r"^(\s*)from host\.android import ", r"\1from android import "),
    (r"^(\s*)from host\.android\.(\w+) import ", r"\1from android.\2 import "),
    (r"^(\s*)import host$", r"\1from android import device"),
    (r"^(\s*)from host\.macos import quartz as q\b", r"\1import mac_quartz as q"),
    (r"^(\s*)from app_paths import ", r"\1from android.paths import "),
    (r"^(\s*)from task_control import task_time as time$", r"\1from android.session import android_time as time"),
    (r"^(\s*)from task_control import (ForegroundChanged|TaskStopped|active_session|message_override)\b",
     r"\1from android.session import \2"),
    (r"^(\s*)from performance import record$", r"\1from android.runtime import record"),
    (r"^(\s*)from message_log import redact$", r"\1from android.account import scrub as redact"),
    # P4: upstream's write_message has no report (android.registration.write_message keeps it, method map 5.3), and
    # upstream's file_io has no exclusive_file_lock (android.device's, method map section 1): one old line, two new.
    (r"^(\s*)from message_log import write_message$", r"\1from android.registration import write_message"),
    (r"^(\s*)from file_io import exclusive_file_lock, write_json$",
     r"\1from android.device import exclusive_file_lock\n\1from file_io import write_json"),
    (r"^(\s*)from android_interface import ", r"\1from interface import "),
    (r"^(\s*)import android_dev_home$", r"\1import dev_home as android_dev_home"),
)
# Comments and docstrings only: the same moves as they are named in prose.
DOC_RENAMES: tuple[tuple[str, str], ...] = (
    (r"\bhost\.android\b", "android"),
    (r"scripts/android_interface\.py", "scripts/android/interface.py"),
    (r"scripts/android_dev_home\.py", "scripts/android/dev_home.py"),
    (r"scripts/android/test_probe\.py", "scripts/test_android_probe.py"),
    (r"\bMAANIKKI_DATA_ROOT\b", "MAANIKKI_DATA_DIR"),
    (r"\bMaaNikki_AndroidCheck\b", "MaaNikki_Android_Check"),
)
IMPORT_LINE = re.compile(r"^\s*(from\s+[\w.]+\s+import\s|import\s+[\w.]+)")


@dataclass(frozen=True)
class Pair:
    old: str
    new: str
    step: str
    call_sites: tuple[tuple[str, str], ...] = field(default_factory=tuple)  # explicit, listed code renames
    note: str = ""


MOVED_SCRIPT = ((r"^ROOT = Path\(__file__\)\.resolve\(\)\.parents\[1\]$", "ROOT = Path(__file__).resolve().parents[2]"),)
CHECK_ENTRY = ((r"\"MaaNikki_AndroidCheck\"", "\"MaaNikki_Android_Check\""),)  # the check entry's name in test code
# P4's task tests: patch targets and module paths named in strings, each the module the code now imports (the import
# renames above, as the patched name is spelled in a string).
TASK_TEST_SITES = (
    (r"([\"'])host\.android\.", r"\1android."),  # patch("host.android.X...") -> patch("android.X...")
    (r"\"app_paths\.(DATA_ROOT|RESOURCE_ROOT)\"", r'"android.paths.\1"'),
    (r"\"message_log\.write_message\"", '"android.registration.write_message"'),
    (r"\"agent/host/android/", '"agent/android/'),  # ROOT / "agent/host/android/<module>.py"
    (r"\"host\.(android_user_stop|device_input)\"", r'"android.device.\1"'),  # from android.device import ...
    (r"patch\.object\(host, ", "patch.object(device, "),  # import host -> from android import device
    (r"\"performance\.record\"", '"android.runtime.record"'),  # from performance import record -> android.runtime
)

PAIRS: tuple[Pair, ...] = (
    Pair("resource_android", "resource_android", "P3"),
    Pair("scripts/fixtures/android", "scripts/fixtures/android", "P3"),
    Pair("build/android/interface-overlay.json", "build/android/interface-overlay.json", "P3",
         note="rewritten: the eight tasks, descriptions from agent/host/android/tasks.json"),
    Pair("scripts/android_interface.py", "scripts/android/interface.py", "P3",
         note="rewritten: the synthesis of design 3.4 replaces the Mac overlay"),
    Pair("scripts/android_dev_home.py", "scripts/android/dev_home.py", "P3",
         call_sites=MOVED_SCRIPT + ((r"^sys\.path\.insert\(0, str\(ROOT / \"scripts\"\)\)",
                                     "sys.path.insert(0, str(ROOT / \"scripts\" / \"android\"))"),)),
    Pair("scripts/android/probe.py", "scripts/android/probe.py", "P3"),
    Pair("scripts/android/replay.py", "scripts/android/replay.py", "P3"),
    Pair("scripts/android/runner.py", "scripts/android/runner.py", "P3"),
    Pair("scripts/android/fresh_check.py", "scripts/android/fresh_check.py", "P3"),
    Pair("scripts/android/account_frames.py", "scripts/android/account_frames.py", "P3"),
    Pair("agent/host/macos/quartz.py", "scripts/android/mac_quartz.py", "P3",
         note="the read-only subset the probe's host window report uses"),
    Pair("scripts/android/test_probe.py", "scripts/test_android_probe.py", "P3",
         call_sites=((r"HERE / \"probe\.py\"", "HERE / \"android\" / \"probe.py\""),
                     (r"__import__\(\"host\.android\.shop\", ", "__import__(\"android.shop\", "))),
    Pair("scripts/test_android_overlay.py", "scripts/test_android_overlay.py", "P3",
         call_sites=((r"patch\(\"host\.android\.check\.check\", ", "patch(\"android.check.check\", "),),
         note="largely rewritten: the synthesis tests replace the Mac overlay tests"),
    Pair("scripts/test_android_runner.py", "scripts/test_android_runner.py", "P3",
         call_sites=CHECK_ENTRY + ((r"patch\.object\(host, ", "patch.object(device, "),)),
    Pair("scripts/test_android_replay.py", "scripts/test_android_replay.py", "P3",
         call_sites=((r"patch\(\"host\.android\.(minimap|teleport)\.", r'patch("android.\1.'),)),
) + tuple(  # P4: the task modules (docs/android-on-upstream-design.md 4.1), import renames only but for the intended
    # differences listed in docs/android-p4-comparison.md
    Pair(f"agent/host/android/{name}.py", f"agent/android/{name}.py", "P4")
    for name in ("mailbox", "monthly", "daily", "shop", "redeem", "dig", "claim_records", "move", "teleport",
                 "minimap", "crystal_route", "walk_probe")
) + (
    Pair("agent/host/android/account.py", "agent/android/account.py", "P4",
         note="moved in P2 (imports only); P4 narrows Binding.valid back to the focus generation and epoch"),
    Pair("scripts/android/move_frames.py", "scripts/android/move_frames.py", "P4"),
    Pair("scripts/android/teleport_frames.py", "scripts/android/teleport_frames.py", "P4"),
    Pair("scripts/android/probe.py", "scripts/android/probe.py", "P4",
         note="after P4: the eager import of android.dig and android.redeem is back"),
) + tuple(
    Pair(f"scripts/test_android_{name}.py", f"scripts/test_android_{name}.py", "P4", call_sites=TASK_TEST_SITES)
    for name in ("mailbox", "monthly", "daily", "weekly", "redeem", "dig", "account", "move", "teleport")
)


class CompareError(Exception):
    pass


def is_text(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return b"\0" not in data


def _apply(rules, text: str) -> str:
    for pattern, replacement in rules:
        text = re.sub(pattern, replacement, text)
    return text


def doc_lines(source: str) -> tuple[set[int], dict[int, int]]:
    """(1-based lines inside a docstring, {line: column where its comment starts}) of Python ``source``; empty when
    it does not parse (then only import lines and listed call sites are renamed)."""
    docs, comments = set(), {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return docs, comments
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                docs.update(range(first.lineno, first.end_lineno + 1))
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                comments[token.start[0]] = token.start[1]
    except (tokenize.TokenError, IndentationError):
        pass
    return docs, comments


def normalise(lines: list[str], call_sites=(), *, python: bool = True) -> tuple[list[str], dict[str, int]]:
    """The old ``lines`` with the scoped renames applied, and how many lines each kind of rename changed."""
    counts = {"import": 0, "doc": 0, "call site": 0}
    if not python:
        return list(lines), counts
    docs, comments = doc_lines("\n".join(lines) + "\n")
    result = []
    for number, line in enumerate(lines, 1):
        renamed = line
        if IMPORT_LINE.match(line) and number not in docs:
            renamed = _apply(IMPORT_RENAMES, renamed)
            counts["import"] += renamed != line
        if number in docs:
            before, renamed = renamed, _apply(DOC_RENAMES, renamed)
            counts["doc"] += renamed != before
        elif number in comments:
            column = comments[number]
            before = renamed
            renamed = renamed[:column] + _apply(DOC_RENAMES, renamed[column:])
            counts["doc"] += renamed != before
        before, renamed = renamed, _apply(call_sites, renamed)
        counts["call site"] += renamed != before
        result.append(renamed)
    return result, counts


@dataclass
class FileResult:
    old: str | None
    new: str | None
    status: str  # identical, identical after normalisation, different, only in old, only in new, binary different
    hunks: list = field(default_factory=list)  # (old_start, old_lines, new_start, new_lines)
    renamed: dict = field(default_factory=dict)


def compare_bytes(old_bytes: bytes | None, new_bytes: bytes | None, call_sites, old_name, new_name) -> FileResult:
    if old_bytes is None:
        return FileResult(old_name, new_name, "only in new")
    if new_bytes is None:
        return FileResult(old_name, new_name, "only in old")
    if old_bytes == new_bytes:
        return FileResult(old_name, new_name, "identical")
    if not (is_text(old_bytes) and is_text(new_bytes)):
        return FileResult(old_name, new_name, "binary different")
    old_raw = old_bytes.decode("utf-8").splitlines(keepends=True)
    new_raw = new_bytes.decode("utf-8").splitlines(keepends=True)
    python = (new_name or old_name or "").endswith(".py")
    # Line endings are kept: a file that differs only in them (or in a final newline) is different, and shows so.
    normalised, renamed = normalise([line.rstrip("\r\n") for line in old_raw], call_sites, python=python)
    # A rename may turn one old line into several (IMPORT_RENAMES' exclusive_file_lock split); ``origin`` keeps each
    # normalised line's old line number for the report.
    flat, origin = [], []
    for number, (body, raw) in enumerate(zip(normalised, old_raw), 1):
        ending = raw[len(raw.rstrip("\r\n")):]
        parts = body.split("\n")
        for index, part in enumerate(parts):
            flat.append(part + (ending if index == len(parts) - 1 else ending or "\n"))
            origin.append(number)
    normalised = flat
    new_lines = new_raw
    renamed = {kind: count for kind, count in renamed.items() if count}
    if python and normalised == new_lines:  # non-Python files are compared literally: unequal bytes are different
        return FileResult(old_name, new_name, "identical after normalisation", renamed=renamed)
    hunks = []
    matcher = difflib.SequenceMatcher(None, normalised, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            hunks.append((origin[i1] if i1 < len(origin) else len(old_raw) + 1, normalised[i1:i2], j1 + 1,
                          new_lines[j1:j2]))
    return FileResult(old_name, new_name, "different", hunks, renamed)


class OldTree:
    """The old stack at one revision, read through Git only."""

    def __init__(self, repo: Path, rev: str):
        self.repo, self.rev = Path(repo), rev

    def _git(self, *args) -> bytes:
        done = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True)
        if done.returncode != 0:
            raise CompareError(f"git {' '.join(args[:2])} failed in the old worktree")
        return done.stdout

    def files(self, path: str) -> list[str]:
        out = self._git("ls-tree", "-r", "-z", "--name-only", self.rev, "--", path)
        return sorted(name for name in out.decode("utf-8").split("\0") if name)

    def read(self, path: str) -> bytes:
        return self._git("cat-file", "blob", f"{self.rev}:{path}")


class NewTree:
    """This branch's tracked files, read from the working tree."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def files(self, path: str) -> list[str]:
        done = subprocess.run(["git", "-C", str(self.root), "ls-files", "-z", "--", path], capture_output=True)
        if done.returncode != 0:
            raise CompareError("git ls-files failed in the new tree")
        return sorted(name for name in done.stdout.decode("utf-8").split("\0") if name)

    def read(self, path: str) -> bytes:
        return (self.root / path).read_bytes()


def _under(names: list[str], base: str) -> dict[str, str]:
    """{path relative to ``base``: full path} for the tracked ``names`` at or under ``base``."""
    result = {}
    for name in names:
        if name == base:
            result[""] = name
        elif PurePosixPath(name).is_relative_to(base):
            result[PurePosixPath(name).relative_to(base).as_posix()] = name
    return result


def compare_pair(pair: Pair, old: OldTree, new: NewTree) -> list[FileResult]:
    old_files, new_files = _under(old.files(pair.old), pair.old), _under(new.files(pair.new), pair.new)
    if not old_files and not new_files:
        raise CompareError(f"declared pair {pair.old} -> {pair.new} has no tracked file on either side")
    results = []
    for relative in sorted(set(old_files) | set(new_files)):
        old_name, new_name = old_files.get(relative), new_files.get(relative)
        results.append(compare_bytes(old.read(old_name) if old_name else None,
                                     new.read(new_name) if new_name else None, pair.call_sites, old_name, new_name))
    return results


def select(step: str | None) -> list[Pair]:
    steps = {pair.step for pair in PAIRS}
    if step is not None and step not in steps:
        raise CompareError(f"unknown step {step!r}; the table has {sorted(steps)}")
    pairs = [pair for pair in PAIRS if step is None or pair.step == step]
    if not pairs:
        raise CompareError("no file pair selected")
    return pairs


def shown(line: str) -> str:
    """A diff line without its "\\n", any other ending made visible."""
    if line.endswith("\r\n"):
        return line[:-2] + " [CRLF]"
    if line.endswith("\n"):
        return line[:-1]
    return line + " [no newline at end]"


def render(results: list[tuple[Pair, list[FileResult]]], step: str | None) -> str:
    out = [f"# compare_port report{f' ({step})' if step else ''}", ""]
    counts: dict[str, int] = {}
    for _pair, files in results:
        for result in files:
            counts[result.status] = counts.get(result.status, 0) + 1
    out.append("Summary: " + ", ".join(f"{status}: {count}" for status, count in sorted(counts.items())))
    out.append(f"Files compared on both sides: {sum(1 for _p, files in results for r in files if r.old and r.new)}")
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
            extra = "".join(f", {count} {kind} lines renamed" for kind, count in result.renamed.items())
            out.append(f"### {name}: {result.status}{extra}")
            for old_start, old_lines, new_start, new_lines in result.hunks:
                out.append("")
                out.append(f"old {old_start}+{len(old_lines)} / new {new_start}+{len(new_lines)}")
                out.append("```diff")
                out.extend(f"-{shown(line)}" for line in old_lines)
                out.extend(f"+{shown(line)}" for line in new_lines)
                out.append("```")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old-repo", type=Path, required=True, help="the old stack's worktree (only read through Git)")
    parser.add_argument("--old-rev", required=True, help="the old stack's revision, e.g. 5fee6e53")
    parser.add_argument("--new-root", type=Path, default=ROOT)
    parser.add_argument("--step", help="only the pairs of this step (P3, P4, ...)")
    parser.add_argument("--out", type=Path, help="write the report here instead of stdout")
    args = parser.parse_args(argv)
    try:
        pairs = select(args.step)
        old, new = OldTree(args.old_repo, args.old_rev), NewTree(args.new_root)
        results = [(pair, compare_pair(pair, old, new)) for pair in pairs]
        if not any(r.old and r.new for _pair, files in results for r in files):
            raise CompareError("the selection has no file on both sides: nothing was compared")
    except CompareError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    text = render(results, args.step)
    if args.out is None:
        sys.stdout.buffer.write(text.encode("utf-8"))
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

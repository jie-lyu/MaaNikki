"""Every Android change to upstream's shared Rust files is macOS-only: python scripts/android/check_rust_cfg.py [--base REF] [--head REF]

Windows (and Linux) must compile exactly upstream's code. This compares the shared Rust files of design table 1.3
(rows 2-10) between the merge base with upstream's main and HEAD (or the working tree with ``--head WORKTREE``) and
requires that

- no upstream line is removed or changed (``git diff`` shows additions only);
- every added hunk of a ``.rs`` file is a sequence of items or statements, each introduced by
  ``#[cfg(target_os = "macos")]`` and consumed whole (brackets balanced, ending in ``;``, ``}`` or ``,`` at depth 0),
  with only comments and blank lines between them; such an item is removed before any non-macOS compilation, so what
  is left is upstream's text;
- Cargo.toml only gains lines inside the ``[target.'cfg(target_os = "macos")'.dependencies]`` table;
- Cargo.lock only gains the ``"objc2"`` and ``"objc2-foundation"`` dependency lines (the macOS table's crates, already
  in the lock file through tauri/wry).

The new files (android_run.rs, android_run/, android_input.rs) are reached only through the cfg-gated ``mod`` lines,
so they are not compiled elsewhere. Exit status 1 on a violation.
"""
from __future__ import annotations

import argparse
import re
import sys

import check_seam

RUST_FILES = (
    "client/src-tauri/src/commands/mod.rs",
    "client/src-tauri/src/commands/types.rs",
    "client/src-tauri/src/commands/maa_agent.rs",
    "client/src-tauri/src/commands/maa_core.rs",
    "client/src-tauri/src/commands/state.rs",
    "client/src-tauri/src/lib.rs",
    "client/src-tauri/src/screenshot_service.rs",
)
CARGO_TOML = "client/src-tauri/Cargo.toml"
CARGO_LOCK = "client/src-tauri/Cargo.lock"
MACOS_CFG = '#[cfg(target_os = "macos")]'
MACOS_TABLE = "[target.'cfg(target_os = \"macos\")'.dependencies]"
LOCK_LINES = {' "objc2",', ' "objc2-foundation",'}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def hunks(diff: str):
    """[(first new line number, [added lines])] of a ``git diff -U0``, and the removed lines."""
    result, removed, current = [], [], None
    for line in diff.splitlines():
        match = HUNK.match(line)
        if match:
            current = (int(match.group(3)), [])
            result.append(current)
        elif current is not None and line.startswith("+") and not line.startswith("+++"):
            current[1].append(line[1:])
        elif current is not None and line.startswith("-") and not line.startswith("---"):
            removed.append(line[1:])
    return result, removed


def strip_strings_and_comments(line: str) -> str:
    """The line without string/char literals and a trailing // comment (enough for bracket counting here)."""
    line = re.sub(r'"(?:\\.|[^"\\])*"', '""', line)
    line = re.sub(r"'(?:\\.|[^'\\])'", "''", line)
    return line.split("//", 1)[0]


def gated_items(lines: list[str]) -> str | None:
    """None when ``lines`` are only cfg(macos) items/statements, comments and blank lines; else the first offending
    line."""
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped or stripped.startswith("//"):
            index += 1
            continue
        if stripped != MACOS_CFG:
            return lines[index]
        index += 1
        depth, consumed = 0, False
        while index < len(lines):
            code = strip_strings_and_comments(lines[index]).strip()
            index += 1
            if not code:
                continue
            if code.startswith("#[") and depth == 0:
                return lines[index - 1]  # a second attribute: keep the grammar simple
            depth += sum(code.count(c) for c in "({[") - sum(code.count(c) for c in ")}]")
            if depth < 0:
                return lines[index - 1]
            if depth == 0 and code[-1] in ";},":
                consumed = True
                break
        if not consumed:
            return lines[index - 1] if index else MACOS_CFG
    return None


def table_of(text: str, line_number: int) -> str | None:
    """The TOML table header in force at 1-based ``line_number`` of ``text``."""
    header = None
    for number, line in enumerate(text.splitlines(), start=1):
        if number > line_number:
            break
        if line.startswith("["):
            header = line.strip()
    return header


def check(base: str, head: str) -> list[str]:
    point = check_seam.merge_base(base, head)
    target = [] if head == "WORKTREE" else [head]
    problems = []
    for path in (*RUST_FILES, CARGO_TOML, CARGO_LOCK):
        diff = check_seam.git("diff", "-U0", "--no-renames", point, *target, "--", path)
        found, removed = hunks(diff)
        for line in removed:
            problems.append(f"{path}: an upstream line was removed or changed: {line.strip()[:100]}")
        if path == CARGO_LOCK:
            for _, added in found:
                problems += [f"{path}: unexpected line {line!r}" for line in added if line not in LOCK_LINES]
            continue
        if path == CARGO_TOML:
            text = (check_seam.ROOT / path).read_text(encoding="utf-8") if head == "WORKTREE" \
                else check_seam.git("show", f"{head}:{path}")
            for first, added in found:
                if table_of(text, first) != MACOS_TABLE:
                    problems.append(f"{path}: lines added outside {MACOS_TABLE} at line {first}")
            continue
        for first, added in found:
            offending = gated_items(added)
            if offending is not None:
                problems.append(f"{path}:{first}: not under {MACOS_CFG}: {offending.strip()[:100]}")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", help="upstream ref (default upstream/main, else origin/main)")
    parser.add_argument("--head", default="HEAD", help="commit to check, or WORKTREE for the working tree")
    args = parser.parse_args(argv)
    base = args.base or check_seam.default_base()
    problems = check(base, args.head)
    for problem in problems:
        print(f"  VIOLATION  {problem}")
    print(f"checked {len(RUST_FILES)} Rust files, Cargo.toml and Cargo.lock against {base}")
    print("cfg check failed" if problems else "cfg check passed: every shared Rust addition is macOS-only")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

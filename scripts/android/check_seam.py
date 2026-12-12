"""The Android work stays inside its seam: python scripts/android/check_seam.py [--base REF] [--head REF]

Compares HEAD (default; --head WORKTREE includes uncommitted and untracked changes) with its merge base with
upstream's main (default ``upstream/main``, else ``origin/main``) and reports every changed path:

- Android-only paths (new files of this work) are allowed;
- the shared files listed in docs/android-on-upstream-design.md, table 1.3, are allowed and listed separately, so a
  reviewer sees exactly which upstream files changed;
- interface.json, resource/, tasks/ and options/ must be byte-identical to upstream (the Android controller and
  tasks live in build/android/interface-overlay.json until release);
- anything else is a violation: the design changed, tell the orchestrator before going on.

Exit status 1 on a violation. Prints paths only.
"""
from __future__ import annotations

import argparse
from fnmatch import fnmatchcase
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]

# Whole directories of this work (any depth below them).
ANDROID_TREES = (
    "agent/android/",
    "resource_android/",
    "build/android/",
    "scripts/android/",
    "scripts/android_test_support/",
    "scripts/fixtures/android/",
    "client/src-tauri/src/commands/android_run/",
)
# Single files: (directory, file-name pattern); the pattern never spans a "/".
ANDROID_FILES = (
    ("agent", "android_dispatch.py"),
    ("scripts", "test_android_*.py"),
    ("scripts", "test_android_*.cjs"),
    ("client/src-tauri/src/commands", "android_run.rs"),
    ("client/src-tauri/src/commands", "android_input.rs"),
    ("docs", "android-*.md"),
    (".github/workflows", "android-fork-*.yml"),
)

# docs/android-on-upstream-design.md, table 1.3 (15 files).
SHARED = (
    "agent/main.py",
    "client/src-tauri/src/commands/mod.rs",
    "client/src-tauri/src/commands/types.rs",
    "client/src-tauri/src/commands/maa_agent.rs",
    "client/src-tauri/src/commands/maa_core.rs",
    "client/src-tauri/src/commands/state.rs",
    "client/src-tauri/src/lib.rs",
    "client/src-tauri/src/screenshot_service.rs",
    "client/src-tauri/Cargo.toml",
    "client/src-tauri/Cargo.lock",
    "client/src/components/Toolbar.tsx",
    "client/src/services/taskStopService.ts",
    "client/src/services/maaService.ts",
    "client/src/components/AddTaskPanel.tsx",
    "client/src/utils/useRunResultNotifier.ts",
)

UNCHANGED_FILES = ("interface.json",)
UNCHANGED_TREES = ("resource/", "tasks/", "options/")


def android_only(path: str) -> bool:
    if path.startswith(ANDROID_TREES):
        return True
    folder, _, name = path.rpartition("/")
    return any(folder == directory and fnmatchcase(name, pattern) for directory, pattern in ANDROID_FILES)


def classify(path: str) -> str:
    if path in UNCHANGED_FILES or path.startswith(UNCHANGED_TREES):
        return "protected"
    if path in SHARED:
        return "shared"
    if android_only(path):
        return "android"
    return "outside"


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def git_paths(*args) -> set[str]:
    """NUL-separated path output (-z), so a path with spaces or newlines stays one path."""
    return {path for path in git(*args).split("\0") if path}


def default_base() -> str:
    for ref in ("upstream/main", "origin/main"):
        if subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=ROOT, capture_output=True).returncode == 0:
            return ref
    raise SystemExit("no upstream/main or origin/main ref; pass --base")


def merge_base(base: str, head: str) -> str:
    return git("merge-base", base, "HEAD" if head == "WORKTREE" else head).strip()


def changed_paths(base: str, head: str) -> list[str]:
    """Every path that differs; renames are reported as a deletion and an addition (--no-renames), so moving a
    protected file into an allowed place still names the protected path."""
    point = merge_base(base, head)
    if head == "WORKTREE":
        paths = git_paths("diff", "--no-renames", "--name-only", "-z", point)
        paths |= git_paths("ls-files", "--others", "--exclude-standard", "-z")
    else:
        paths = git_paths("diff", "--no-renames", "--name-only", "-z", point, head)
    return sorted(paths)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", help="upstream ref (default upstream/main, else origin/main)")
    parser.add_argument("--head", default="HEAD", help="commit to check, or WORKTREE for the working tree")
    args = parser.parse_args(argv)
    base = args.base or default_base()
    groups = {"android": [], "shared": [], "protected": [], "outside": []}
    for path in changed_paths(base, args.head):
        groups[classify(path)].append(path)
    print(f"base {base} (merge base {merge_base(base, args.head)[:10]}), head {args.head}")
    print(f"Android-only paths changed: {len(groups['android'])}")
    print(f"shared files changed: {len(groups['shared'])} of {len(SHARED)} allowed")
    for path in groups["shared"]:
        print(f"  shared  {path}")
    failed = False
    for path in groups["protected"]:
        print(f"  VIOLATION (must equal upstream)  {path}")
        failed = True
    for path in groups["outside"]:
        print(f"  VIOLATION (outside the seam)  {path}")
        failed = True
    print("seam check failed" if failed else "seam check passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

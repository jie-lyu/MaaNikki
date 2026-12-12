"""Size budgets of the Android code (refactor track; the architecture review's convention 2), checked from the AST.

python -B scripts/android/check_budgets.py [--update [--allow-growth]]

Measured: every ``agent/android/**/*.py``, ``scripts/android/**/*.py``, ``scripts/android_test_support/**/*.py`` and
``scripts/test_android_*.py``. Limits: a production file 700 lines, a test file (the test files and the shared test
support) 1,200 lines, a function or method 80 lines (``def`` line to its last line, decorators not counted), a class 400
lines. Nested functions and methods are measured on their own as well, named by their dotted path in the file.

The violations of 2026-12-12 stand in ``scripts/android/budgets_baseline.txt`` with their measure, and the baseline may
only shrink:

- a violation not in the baseline fails (a new big file, function or class: split it);
- a baseline entry whose measure grew fails (the entry only ever comes down);
- a baseline entry whose measure shrank fails until the baseline is lowered to it (``--update``), so the room won back
  cannot be spent again unseen;
- a baseline entry that no longer violates (or no longer exists) fails until it is removed (``--update``).

``--update`` rewrites the baseline from the tree when nothing is new or grew; with ``--allow-growth`` it also writes new
or grown entries (for a reviewed exception, for example code moved into a new module): the baseline's diff then shows
them for review. Exit 0 when clean, 1 with one line per problem. ASCII output only. No device, no network.
"""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "scripts" / "android" / "budgets_baseline.txt"

PRODUCTION_FILE_LINES = 700
TEST_FILE_LINES = 1200
FUNCTION_LINES = 80
CLASS_LINES = 400

HEADER = (
    "# Size budget violations allowed to remain (scripts/android/check_budgets.py): kind path[::name] measure.\n"
    "# Entries may only shrink; lower or remove them with check_budgets.py --update.\n"
)


def measured_files(root: Path) -> list[Path]:
    files: set[Path] = set()
    for tree in ("agent/android", "scripts/android", "scripts/android_test_support"):
        base = root / tree
        if base.is_dir():
            files.update(path for path in base.rglob("*.py") if "__pycache__" not in path.parts)
    files.update((root / "scripts").glob("test_android_*.py"))
    return sorted(files)


def is_test(rel: str) -> bool:
    return rel.startswith("scripts/test_android_") or rel.startswith("scripts/android_test_support/")


def file_limit(rel: str) -> int:
    return TEST_FILE_LINES if is_test(rel) else PRODUCTION_FILE_LINES


def measures(rel: str, source: str) -> dict[tuple[str, str], int]:
    """{(kind, key): lines} for the file and every function and class in it, whatever their size."""
    found: dict[tuple[str, str], int] = {("file", rel): len(source.splitlines())}
    tree = ast.parse(source, filename=rel)

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(child, ast.ClassDef) else "function"
                name = f"{prefix}{child.name}"
                key = f"{rel}::{name}"
                if (kind, key) in found:  # the same name defined twice in one scope
                    number = 2
                    while (kind, f"{key}#{number}") in found:
                        number += 1
                    key = f"{key}#{number}"
                    name = key.split("::", 1)[1]
                found[(kind, key)] = child.end_lineno - child.lineno + 1
                visit(child, f"{name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return found


def limit_of(kind: str, key: str) -> int:
    if kind == "file":
        return file_limit(key)
    return FUNCTION_LINES if kind == "function" else CLASS_LINES


def violations(root: Path) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    for path in measured_files(root):
        rel = path.relative_to(root).as_posix()
        for (kind, key), lines in measures(rel, path.read_text(encoding="utf-8")).items():
            if lines > limit_of(kind, key):
                found[(kind, key)] = lines
    return found


def read_baseline(path: Path) -> dict[tuple[str, str], int]:
    entries: dict[tuple[str, str], int] = {}
    if not path.exists():
        return entries
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 3 or parts[0] not in ("file", "function", "class") or not parts[2].isdigit():
            raise SystemExit(f"{path.name}:{number}: malformed entry (kind path[::name] measure): {line!r}")
        entries[(parts[0], parts[1])] = int(parts[2])
    return entries


def problems(current: dict[tuple[str, str], int], baseline: dict[tuple[str, str], int]) -> list[str]:
    out = []
    for (kind, key), lines in sorted(current.items()):
        allowed = baseline.get((kind, key))
        limit = limit_of(kind, key)
        if allowed is None:
            out.append(f"NEW {kind} {key}: {lines} lines, limit {limit} (split it)")
        elif lines > allowed:
            out.append(f"GREW {kind} {key}: {lines} lines, baseline {allowed}, limit {limit} (the baseline only shrinks)")
        elif lines < allowed:
            out.append(f"SHRANK {kind} {key}: {lines} lines, baseline {allowed}: lower the baseline "
                       f"(python -B scripts/android/check_budgets.py --update)")
    for (kind, key), allowed in sorted(baseline.items()):
        if (kind, key) not in current:
            out.append(f"STALE {kind} {key}: no longer over its limit (or gone): remove it from the baseline "
                       f"(python -B scripts/android/check_budgets.py --update)")
    return out


def render(entries: dict[tuple[str, str], int]) -> str:
    return HEADER + "".join(f"{kind} {key} {lines}\n" for (kind, key), lines in sorted(entries.items()))


def main(argv: list[str] | None = None, root: Path = ROOT, baseline_path: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--update", action="store_true", help="rewrite the baseline (shrinks and removals only)")
    parser.add_argument("--allow-growth", action="store_true", help="with --update: also write new or grown entries")
    args = parser.parse_args(argv)
    baseline_path = baseline_path or root / "scripts" / "android" / "budgets_baseline.txt"
    current = violations(root)
    baseline = read_baseline(baseline_path)
    found = problems(current, baseline)
    if args.update:
        blocking = [line for line in found if line.startswith(("NEW", "GREW"))]
        if blocking and not args.allow_growth:
            print("\n".join(blocking))
            print("baseline not written: new or grown violations (split the code, or --allow-growth for a reviewed one)")
            return 1
        baseline_path.write_text(render(current), encoding="utf-8", newline="\n")
        print(f"baseline written: {len(current)} entries")
        return 0
    if found:
        print("\n".join(found))
        print(f"{len(found)} size budget problem(s); limits: production file {PRODUCTION_FILE_LINES}, test file "
              f"{TEST_FILE_LINES}, function {FUNCTION_LINES}, class {CLASS_LINES} lines")
        return 1
    print(f"size budgets OK ({len(current)} baselined violations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

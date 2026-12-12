"""Dependency direction of the Android agent (refactor track; the architecture review's convention 3), from the AST.

python -B scripts/android/check_imports.py [--update [--allow-growth]]

Reads every ``agent/android/*.py`` and every import in it, function-local ones included (``import android.x``,
``from android import x``, ``from android.x import y``, relative imports). Each module is classified below as a task
(a page or run task, product or dev), an entry (registration and dispatch, which import tasks by design) or a library
(recognition, geometry, movement, records, input and the rest of the shared machinery). The rules:

- ``cycle A B``: the import A -> B lies on an import cycle (both in one strongly connected component);
- ``library A B``: the library module A imports the task module B (recognition and geometry never import a task);
- ``private A B._name``: the task module A uses a private name of another task module B (``from android.B import _x``
  or ``B._x``), which makes B's internals A's infrastructure.

Today's instances (2026-12-12) stand in ``scripts/android/imports_baseline.txt``, which may only shrink: an instance
not in the baseline fails, and a baseline entry no longer found fails until it is removed (``--update``). A module that
is not classified below (or a classified one that no longer exists) fails too: put a new module in exactly one class.
``--update`` rewrites the baseline when nothing is new; ``--allow-growth`` also writes new entries (a reviewed exception;
the baseline's diff shows it). Exit 0 when clean, 1 with one line per problem. ASCII output only. No device, no network.
"""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "android"

TASKS = frozenset({
    "check", "crown", "crystal_route", "crystal_scan", "crystal_tree", "crystal_walk", "daily", "dig", "exchange",
    "jihua", "look_bench", "lookbook", "mailbox", "monster", "monthly", "photo", "realm", "redeem", "shop", "signin",
    "teleport_look", "walk_probe", "wish_scan",
})
ENTRIES = frozenset({"__init__", "agent_main", "check_action", "dev_actions", "registration", "task_actions"})
LIBRARY = frozenset({
    "account", "actions", "claim_records", "crystal_markers", "device", "far_bar", "fast_frames", "gesture",
    "isolation", "messages", "minimap", "move", "name_only_note", "options", "pages", "paths", "pixels",
    "redeem_source",
    "route_resume", "runtime", "session", "shell_pipe", "steer", "target", "teleport", "walk_hud", "wish_rules",
})

HEADER = (
    "# Import rule instances allowed to remain (scripts/android/check_imports.py): cycle A B | library A B | private A B._x.\n"
    "# Entries may only be removed; remove them with check_imports.py --update.\n"
)


def modules(root: Path) -> dict[str, Path]:
    base = root / "agent" / "android"
    return {path.stem: path for path in sorted(base.glob("*.py"))}


def classification_problems(names: set[str]) -> list[str]:
    out = []
    classes = (TASKS, ENTRIES, LIBRARY)
    for name in sorted(names):
        count = sum(name in group for group in classes)
        if count != 1:
            out.append(f"UNCLASSIFIED module {name}: put it in exactly one of TASKS, ENTRIES, LIBRARY "
                       f"(scripts/android/check_imports.py)")
    for name in sorted(set().union(*classes) - names):
        out.append(f"UNKNOWN module {name} is classified but does not exist: remove it from the class")
    return out


def _target(module: str | None, level: int) -> list[str]:
    """The android module path an import names, as its parts below the package ([] for the package itself)."""
    if level:
        return module.split(".") if module else []
    if module == PACKAGE:
        return []
    if module and module.startswith(PACKAGE + "."):
        return module.split(".")[1:]
    return None  # not an android import


def scan(source: str, names: set[str]) -> tuple[set[str], dict[str, set[str]], set[str]]:
    """(imported android modules, {alias: module} for module aliases, {"B._x"} private names imported by from-import)."""
    tree = ast.parse(source)
    imported: set[str] = set()
    aliases: dict[str, str] = {}
    private_from: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = _target(alias.name, 0)
                if parts:
                    imported.add(parts[0])
                    if alias.asname and len(parts) == 1:
                        aliases[alias.asname] = parts[0]
                    elif not alias.asname:
                        aliases.setdefault(f"{PACKAGE}.{parts[0]}", parts[0])
        elif isinstance(node, ast.ImportFrom):
            parts = _target(node.module, node.level)
            if parts is None:
                continue
            if parts:  # from android.B import x
                imported.add(parts[0])
                for alias in node.names:
                    if alias.name.startswith("_") and not alias.name.startswith("__"):
                        private_from.add(f"{parts[0]}.{alias.name}")
            else:  # from android import x
                for alias in node.names:
                    if alias.name in names:
                        imported.add(alias.name)
                        aliases[alias.asname or alias.name] = alias.name
                    else:
                        imported.add("__init__")
    return imported, aliases, private_from


def private_uses(source: str, aliases: dict[str, str]) -> set[str]:
    """{"B._x"}: attribute reads of a private name through a module alias (B._x, android.B._x)."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Attribute) or not node.attr.startswith("_") or node.attr.startswith("__"):
            continue
        value = node.value
        if isinstance(value, ast.Name) and value.id in aliases:
            found.add(f"{aliases[value.id]}.{node.attr}")
        elif (isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name) and value.value.id == PACKAGE
              and f"{PACKAGE}.{value.attr}" in aliases):
            found.add(f"{value.attr}.{node.attr}")
    return found


def strongly_connected(graph: dict[str, set[str]]) -> dict[str, int]:
    """{node: component number} (Tarjan)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    component: dict[str, int] = {}
    counter = [0, 0]

    def visit(node: str) -> None:
        index[node] = low[node] = counter[0]
        counter[0] += 1
        stack.append(node)
        on_stack.add(node)
        for nxt in sorted(graph.get(node, ())):
            if nxt not in index:
                visit(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], index[nxt])
        if low[node] == index[node]:
            while True:
                top = stack.pop()
                on_stack.discard(top)
                component[top] = counter[1]
                if top == node:
                    break
            counter[1] += 1

    for node in sorted(graph):
        if node not in index:
            visit(node)
    return component


def instances(root: Path) -> tuple[set[str], list[str]]:
    """(the rule instances found, classification problems)."""
    files = modules(root)
    names = set(files)
    graph: dict[str, set[str]] = {}
    found: set[str] = set()
    for name, path in files.items():
        source = path.read_text(encoding="utf-8")
        imported, aliases, private_from = scan(source, names)
        graph[name] = {target for target in imported if target in names and target != name}
        if name in LIBRARY:
            found.update(f"library {name} {target}" for target in graph[name] if target in TASKS)
        if name in TASKS:
            for ref in private_from | private_uses(source, aliases):
                owner = ref.split(".", 1)[0]
                if owner in TASKS and owner != name:
                    found.add(f"private {name} {ref}")
    component = strongly_connected(graph)
    for name, targets in graph.items():
        found.update(f"cycle {name} {target}" for target in targets if component[target] == component[name])
    return found, classification_problems(names)


def read_baseline(path: Path) -> set[str]:
    if not path.exists():
        return set()
    entries = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 3 or parts[0] not in ("cycle", "library", "private"):
            raise SystemExit(f"{path.name}:{number}: malformed entry: {line!r}")
        entries.add(" ".join(parts))
    return entries


HINTS = {
    "cycle": "a new import cycle (move the shared part into a library module)",
    "library": "a library module imports a task (move the shared part out of the task)",
    "private": "a task uses another task's private name (make it a shared library function)",
}


def problems(current: set[str], baseline: set[str]) -> list[str]:
    out = [f"NEW {entry}: {HINTS[entry.split()[0]]}" for entry in sorted(current - baseline)]
    out += [f"STALE {entry}: no longer found: remove it from the baseline (python -B scripts/android/check_imports.py "
            f"--update)" for entry in sorted(baseline - current)]
    return out


def main(argv: list[str] | None = None, root: Path = ROOT, baseline_path: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--update", action="store_true", help="rewrite the baseline (removals only)")
    parser.add_argument("--allow-growth", action="store_true", help="with --update: also write new entries")
    args = parser.parse_args(argv)
    baseline_path = baseline_path or root / "scripts" / "android" / "imports_baseline.txt"
    current, unclassified = instances(root)
    found = problems(current, read_baseline(baseline_path))
    if unclassified:
        print("\n".join(unclassified + found))
        return 1
    if args.update:
        blocking = [line for line in found if line.startswith("NEW")]
        if blocking and not args.allow_growth:
            print("\n".join(blocking))
            print("baseline not written: new instances (fix them, or --allow-growth for a reviewed one)")
            return 1
        baseline_path.write_text(HEADER + "".join(f"{entry}\n" for entry in sorted(current)), encoding="utf-8",
                                 newline="\n")
        print(f"baseline written: {len(current)} entries")
        return 0
    if found:
        print("\n".join(found))
        print(f"{len(found)} import rule problem(s)")
        return 1
    print(f"imports OK ({len(current)} baselined instances)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

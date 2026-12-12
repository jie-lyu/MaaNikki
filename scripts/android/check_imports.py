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
import re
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


PACKAGE_ALIAS = "<package>"  # a name bound to the android package itself (import android, import android as a)
DYNAMIC_STRING = re.compile(rf"^{PACKAGE}\.([A-Za-z_]\w*)$")  # "android.x" as a whole string: import_module names
# Imports made by name at run time (import_module, __import__): every module that makes one must be listed here with
# the modules it can import (agent_main imports ACTION_MODULES' names; dev_actions builds f"android.{flow_module}");
# a module with such a call and no entry fails (DYNAMIC). test_android_arch_checks keeps the names in step with the
# source.
DYNAMIC_EDGES = {
    "agent_main": ("check_action", "task_actions", "dev_actions"),
    "dev_actions": ("walk_probe", "crystal_route"),
}
DYNAMIC_CALLS = frozenset({"import_module", "__import__"})
SCOPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _target(module: str | None, level: int) -> list[str] | None:
    """The android module path an import names, as its parts below the package ([] for the package itself); None
    for anything outside the package."""
    if level == 1:
        return module.split(".") if module else []
    if level:
        return None  # above agent/android
    if module == PACKAGE:
        return []
    if module and module.startswith(PACKAGE + "."):
        return module.split(".")[1:]
    return None


class _Analysis:
    """One module's android imports (the modules it depends on) and its reads of private names of android modules,
    with names resolved by lexical scope: a function's import binds only inside it, an inner binding hides an outer
    one, and a name bound to several modules in one scope (conditional imports) counts as each of them."""

    def __init__(self, source: str, names: set[str]):
        self.names = names
        self.imported: set[str] = set()
        self.private: set[str] = set()
        self.bindings: dict[ast.AST, dict[str, set]] = {}
        tree = ast.parse(source)
        self._bind_scope(tree)
        self._resolve(tree, [tree])
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                match = DYNAMIC_STRING.match(node.value)
                if match and match.group(1) in names:
                    self.imported.add(match.group(1))

    # ---- bindings ----

    def _bind(self, scope, name: str, target) -> None:
        self.bindings.setdefault(scope, {}).setdefault(name, set()).add(target)

    def _own_nodes(self, scope):
        """The nodes of ``scope`` itself (not those of the scopes nested in it), with each nested scope's node."""
        stack = list(ast.iter_child_nodes(scope))
        while stack:
            node = stack.pop()
            yield node
            if isinstance(node, SCOPES):
                for default in getattr(getattr(node, "args", None), "defaults", []) + list(
                        getattr(node, "decorator_list", [])):
                    stack.append(default)  # evaluated in the enclosing scope
                continue
            stack.extend(ast.iter_child_nodes(node))

    def _bind_scope(self, scope) -> None:
        self.bindings.setdefault(scope, {})
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            arguments = scope.args
            for arg in arguments.posonlyargs + arguments.args + arguments.kwonlyargs + [arguments.vararg,
                                                                                         arguments.kwarg]:
                if arg is not None:
                    self._bind(scope, arg.arg, None)
        for node in self._own_nodes(scope):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = _target(alias.name, 0)
                    if parts is None:
                        if alias.asname or "." not in alias.name:
                            self._bind(scope, alias.asname or alias.name, None)
                        continue
                    self.imported.add(parts[0] if parts else "__init__")
                    if alias.asname:  # import android.x as y / import android as a
                        self._bind(scope, alias.asname, self._module_of(parts))
                    else:  # import android / import android.x: binds the package
                        self._bind(scope, PACKAGE, PACKAGE_ALIAS)
            elif isinstance(node, ast.ImportFrom):
                parts = _target(node.module, node.level)
                if parts is None:
                    for alias in node.names:
                        self._bind(scope, alias.asname or alias.name, None)
                    continue
                for alias in node.names:
                    bound = alias.asname or alias.name
                    if parts:  # from android.B import x
                        self.imported.add(parts[0])
                        if alias.name.startswith("_") and not alias.name.startswith("__"):
                            self.private.add(f"{parts[0]}.{alias.name}")
                        sub = parts + [alias.name]
                        self._bind(scope, bound, self._module_of(sub) if len(sub) == 1 else None)
                    elif alias.name in self.names:  # from android import x
                        self.imported.add(alias.name)
                        self._bind(scope, bound, alias.name)
                    else:  # a name of the package's __init__
                        self.imported.add("__init__")
                        self._bind(scope, bound, None)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self._bind(scope, node.name, None)
                self._bind_scope(node)
            elif isinstance(node, ast.Lambda):
                self._bind_scope(node)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                self._bind(scope, node.id, None)
            elif isinstance(node, ast.alias):
                continue
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                continue

    def _module_of(self, parts: list[str]):
        if not parts:
            return PACKAGE_ALIAS
        return parts[0] if parts[0] in self.names else None

    # ---- uses ----

    def _lookup(self, name: str, chain: list) -> set:
        for index in range(len(chain) - 1, -1, -1):
            scope = chain[index]
            if isinstance(scope, ast.ClassDef) and index != len(chain) - 1:
                continue  # a class body's names are not visible in the functions inside it
            if name in self.bindings.get(scope, {}):
                return self.bindings[scope][name]
        return set()

    def _modules(self, node, chain) -> set[str]:
        """The android modules the expression ``node`` may stand for (a name or package.attribute)."""
        if isinstance(node, ast.Name):
            return {target for target in self._lookup(node.id, chain) if target}
        if isinstance(node, ast.Attribute) and PACKAGE_ALIAS in self._modules(node.value, chain):
            return {node.attr} if node.attr in self.names else set()
        return set()

    def _resolve(self, node, chain) -> None:
        for child in ast.iter_child_nodes(node):
            inner = chain + [child] if isinstance(child, SCOPES) else chain
            if isinstance(child, ast.Attribute):
                for module in self._modules(child.value, chain):
                    if module == PACKAGE_ALIAS:
                        self.imported.add(child.attr if child.attr in self.names else "__init__")
                    elif child.attr.startswith("_") and not child.attr.startswith("__"):
                        self.private.add(f"{module}.{child.attr}")
            self._resolve(child, inner)


def dynamic_imports(source: str) -> bool:
    """Whether the module calls import_module or __import__ (by any spelling: importlib.import_module, an alias)."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
                alias.name in DYNAMIC_CALLS or alias.name.split(".")[-1] in DYNAMIC_CALLS for alias in node.names):
            return True
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name in DYNAMIC_CALLS:
                return True
    return False


def subpackage_problems(root: Path) -> list[str]:
    base = root / "agent" / "android"
    found = sorted({path.parent.relative_to(base).parts[0] for path in base.rglob("*.py")
                    if path.parent != base and "__pycache__" not in path.parts})
    return [f"SUBPACKAGE agent/android/{name}/: check_imports.py reads only agent/android/*.py; extend the check "
            f"before adding a subpackage" for name in found]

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
    dynamic: list[str] = []
    for name, path in files.items():
        source = path.read_text(encoding="utf-8")
        if dynamic_imports(source) and name not in DYNAMIC_EDGES:
            dynamic.append(f"DYNAMIC import in {name}: list the modules it can import in DYNAMIC_EDGES "
                           f"(scripts/android/check_imports.py)")
        analysis = _Analysis(source, names)
        imported = analysis.imported | set(DYNAMIC_EDGES.get(name, ()))
        graph[name] = {target for target in imported if target in names and target != name}
        if name in LIBRARY:
            found.update(f"library {name} {target}" for target in graph[name] if target in TASKS)
        if name in TASKS:
            for ref in analysis.private:
                owner = ref.split(".", 1)[0]
                if owner in TASKS and owner != name:
                    found.add(f"private {name} {ref}")
    component = strongly_connected(graph)
    for name, targets in graph.items():
        found.update(f"cycle {name} {target}" for target in targets if component[target] == component[name])
    return found, classification_problems(names) + subpackage_problems(root) + dynamic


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

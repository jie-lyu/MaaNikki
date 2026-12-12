"""Facts about the test files themselves, read from their source: one test file never imports another (the rule in
scripts/android/check_imports.py)."""
from __future__ import annotations

import ast
from pathlib import Path


def _top_level_names(node) -> set[str]:
    """Names a top-level statement other than a class binds (anything stored outside nested function and class bodies,
    so a conditional definition counts as a rebinding)."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return {node.name}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(alias.asname or alias.name).split(".")[0] for alias in node.names}
    found, stack = set(), [node]
    while stack:
        item = stack.pop()
        if item is not node and isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(item.name)
            continue
        if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
            found.add(item.id)
        stack.extend(ast.iter_child_nodes(item))
    return found


def test_methods(path: Path, prefix: str) -> list[str]:
    """The names starting with ``prefix`` that unittest would see on the test file ``path``'s TestCase classes, read
    from its source: the classes still bound at the top level when the module finishes (a later class, function,
    import or assignment of the same name replaces an earlier one), counted when a base is ``unittest.TestCase`` or
    such a class of the file; in each class, the names whose last binding in its own body is a def (each once), in
    source order."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    bound: dict[str, ast.ClassDef | None] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bound[node.name] = node
        else:
            bound.update(dict.fromkeys(_top_level_names(node)))
    classes = [node for node in bound.values() if node is not None]
    cases: list[ast.ClassDef] = []
    changed = True
    while changed:
        changed = False
        for case in classes:
            if case not in cases and any(ast.unparse(base) == "unittest.TestCase" or (
                    isinstance(base, ast.Name) and bound.get(base.id) in cases) for base in case.bases):
                cases.append(case)
                changed = True
    names: list[str] = []
    for case in sorted(cases, key=lambda case: case.lineno):
        own: dict[str, bool] = {}  # name -> whether its last binding in the class body is a method (a def)
        for node in case.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                own[node.name] = True
            elif isinstance(node, ast.ClassDef):
                own[node.name] = False
            else:
                own.update(dict.fromkeys(sorted(_top_level_names(node)), False))
        names += [name for name, method in own.items() if method and name.startswith(prefix)]
    return names

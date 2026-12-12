"""Facts about the test files themselves, read from their source: one test file never imports another (the rule in
scripts/android/check_imports.py)."""
from __future__ import annotations

import ast
from pathlib import Path


def test_methods(path: Path, prefix: str) -> list[str]:
    """The names starting with ``prefix`` defined in the bodies of the classes that the test file ``path`` defines at
    its top level with ``unittest.TestCase`` among their bases, in source order."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    return [node.name for case in tree.body if isinstance(case, ast.ClassDef)
            and any(ast.unparse(base) == "unittest.TestCase" for base in case.bases)
            for node in case.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith(prefix)]

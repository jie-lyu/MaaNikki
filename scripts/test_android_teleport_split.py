"""The split of test_android_teleport.py by test class (refactor lead 122) pinned, offline:
python/python.exe -B scripts/test_android_teleport_split.py.

Every scripts/test_android_teleport_*.py binds setUpModule exactly once, by name from
android_test_support/teleport_fixtures.py (one definition), and binds no tearDownModule; unittest runs a module's
setUpModule for the module a test class belongs to and pairs it with that module's cleanups, so walk_hud.missing is
patched inside each file's run only and restored after it, also when several files run in one process. No test class
is defined in two files. The teleport test files are read as source here, never imported (a test file does not import
another).
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)

from android import walk_hud  # noqa: E402
from android_test_support import teleport_fixtures  # noqa: E402

FILES = sorted(path for path in (ROOT / "scripts").glob("test_android_teleport_*.py") if path.name != Path(__file__).name)
FIXTURES = ("setUpModule", "tearDownModule", "setUpClass")


def top_level(path: Path) -> list[ast.stmt]:
    return ast.parse(path.read_text(encoding="utf-8")).body


def module_bindings(tree: ast.Module) -> list[tuple[str, ast.AST]]:
    """Every (name, statement) binding a name in the module's own scope: imports, defs, classes and assignment
    targets, also inside if/try/with/for/while at module level; function and class bodies are not entered."""
    found: list[tuple[str, ast.AST]] = []

    def visit(node: ast.AST) -> None:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found.extend((alias.asname or alias.name.split(".")[0], node) for alias in node.names)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.append((node.name, node))
            for part in [*node.decorator_list, *getattr(node, "bases", ()), *getattr(node, "keywords", ())]:
                visit(part)
            return
        if isinstance(node, ast.Lambda):
            return
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found.append((node.id, node))
        for child in ast.iter_child_nodes(node):
            visit(child)
    for statement in tree.body:
        visit(statement)
    return found


class SplitTests(unittest.TestCase):
    def test_the_split_files_are_there(self):
        self.assertEqual([path.name for path in FILES], [f"test_android_teleport_{name}.py" for name in (
            "bell", "flow", "map", "route")])

    def test_each_file_takes_the_shared_module_fixture_by_name_and_binds_no_other(self):
        for path in FILES:
            with self.subTest(path.name):
                bindings = module_bindings(ast.parse(path.read_text(encoding="utf-8")))
                setup = [node for name, node in bindings if name == "setUpModule"]
                self.assertEqual(len(setup), 1, "exactly one binding of setUpModule")
                self.assertIsInstance(setup[0], ast.ImportFrom)
                self.assertEqual((setup[0].module, setup[0].level), ("android_test_support.teleport_fixtures", 0))
                self.assertIn(("setUpModule", None), [(alias.name, alias.asname) for alias in setup[0].names])
                self.assertEqual([name for name, _node in bindings if name == "tearDownModule"], [])

    def test_no_class_is_defined_in_two_files(self):
        seen: dict[str, str] = {}
        for path in FILES:
            for node in top_level(path):
                if isinstance(node, ast.ClassDef):
                    self.assertNotIn(node.name, seen, f"{node.name} in {path.name} and {seen.get(node.name)}")
                    seen[node.name] = path.name

    def test_the_fixture_patches_inside_each_module_and_is_gone_after_it(self):
        real = walk_hud.missing
        seen = []

        def probe_module(name):
            module = types.ModuleType(name)
            module.setUpModule = teleport_fixtures.setUpModule  # as the split files bind it: by name

            class Probe(unittest.TestCase):
                def test_inside(self):
                    patched = walk_hud.missing
                    wrapped = inspect.getclosurevars(patched).nonlocals.get("real") if patched is not real else None
                    seen.append((name, patched is not real, wrapped is real))

            Probe.__module__ = name
            module.Probe = Probe
            sys.modules[name] = module
            return Probe

        names = ("teleport_split_probe_a", "teleport_split_probe_b")
        try:
            first, second = (probe_module(name) for name in names)
            result = unittest.TestResult()
            unittest.TestSuite([first("test_inside"), second("test_inside")]).run(result)
        finally:
            for name in names:
                sys.modules.pop(name, None)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        # patched inside each module, over the real function (the first module's patch was undone before the second's)
        self.assertEqual(seen, [(names[0], True, True), (names[1], True, True)])
        self.assertIs(walk_hud.missing, real)  # and gone after the last module

    def test_the_shared_fixture_is_the_one_definition(self):
        self.assertEqual(teleport_fixtures.setUpModule.__module__, "android_test_support.teleport_fixtures")
        self.assertEqual([name for name in FIXTURES if name in vars(teleport_fixtures)], ["setUpModule"])


if __name__ == "__main__":
    unittest.main()

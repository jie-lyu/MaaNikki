"""The refactor track's two guard rails (scripts/android/check_budgets.py, check_imports.py) on synthetic trees, and
both on this checkout: python -B scripts/test_android_arch_checks.py
"""
from __future__ import annotations

import contextlib
import io
from pathlib import Path
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import check_budgets  # noqa: E402
import check_imports  # noqa: E402


def run(main, *args, root: Path) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(list(args), root=root)
    return code, out.getvalue()


def function(name: str, body_lines: int, indent: str = "") -> str:
    return f"{indent}def {name}():\n" + "".join(f"{indent}    x = {i}\n" for i in range(body_lines - 1))


class BudgetsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "agent" / "android").mkdir(parents=True)
        (self.root / "scripts" / "android").mkdir(parents=True)
        self.big = self.root / "agent" / "android" / "big.py"
        self.big.write_text(function("long", 90) + function("short", 10), encoding="utf-8")
        self.baseline = self.root / "scripts" / "android" / "budgets_baseline.txt"

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, *args):
        return run(check_budgets.main, *args, root=self.root)

    def test_new_violation_fails_and_update_refuses_it_without_allow_growth(self):
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("NEW function agent/android/big.py::long: 90 lines", out)
        code, out = self.check("--update")
        self.assertEqual(code, 1)
        self.assertFalse(self.baseline.exists())
        self.assertEqual(self.check("--update", "--allow-growth")[0], 0)
        self.assertEqual(self.baseline.read_text(encoding="utf-8").splitlines()[-1],
                         "function agent/android/big.py::long 90")
        self.assertEqual(self.check()[0], 0)

    def test_growth_fails_and_update_refuses_it(self):
        self.check("--update", "--allow-growth")
        self.big.write_text(function("long", 91) + function("short", 10), encoding="utf-8")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("GREW function agent/android/big.py::long: 91 lines, baseline 90", out)
        self.assertEqual(self.check("--update")[0], 1)
        self.assertIn("big.py::long 90", self.baseline.read_text(encoding="utf-8"))

    def test_shrink_without_baseline_update_fails_with_the_hint(self):
        self.check("--update", "--allow-growth")
        self.big.write_text(function("long", 85) + function("short", 10), encoding="utf-8")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("SHRANK function agent/android/big.py::long: 85 lines, baseline 90", out)
        self.assertIn("check_budgets.py --update", out)
        self.assertEqual(self.check("--update")[0], 0)
        self.assertEqual(self.check()[0], 0)

    def test_entry_no_longer_violating_must_be_removed(self):
        self.check("--update", "--allow-growth")
        self.big.write_text(function("long", 80) + function("short", 10), encoding="utf-8")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("STALE function agent/android/big.py::long", out)
        self.assertIn("--update", out)
        self.check("--update")
        self.assertNotIn("::long", self.baseline.read_text(encoding="utf-8"))
        self.assertEqual(self.check()[0], 0)

    def test_methods_nested_functions_classes_and_files_are_measured(self):
        body = "class Big:\n" + "".join(function(f"m{i}", 50, "    ") for i in range(9))
        body += "def outer():\n" + function("inner", 81, "    ")
        (self.root / "agent" / "android" / "other.py").write_text(body, encoding="utf-8")
        tests = self.root / "scripts" / "test_android_x.py"
        tests.write_text("x = 1\n" * 1200, encoding="utf-8")
        (self.root / "scripts" / "android" / "tool.py").write_text("x = 1\n" * 701, encoding="utf-8")
        out = self.check()[1]
        self.assertIn("NEW class agent/android/other.py::Big: 451 lines, limit 400", out)
        self.assertIn("NEW function agent/android/other.py::outer.inner: 81 lines", out)
        self.assertIn("NEW function agent/android/other.py::outer: 82 lines", out)
        self.assertIn("NEW file scripts/android/tool.py: 701 lines, limit 700", out)
        self.assertNotIn("test_android_x.py", out)  # a test file's limit is 1,200
        tests.write_text("x = 1\n" * 1201, encoding="utf-8")
        self.assertIn("NEW file scripts/test_android_x.py: 1201 lines, limit 1200", self.check()[1])

    def test_a_name_defined_twice_is_measured_twice(self):
        self.big.write_text(function("long", 90) + function("long", 95), encoding="utf-8")
        out = self.check()[1]
        self.assertIn("big.py::long: 90 lines", out)
        self.assertIn("big.py::long#2: 95 lines", out)

MODULES = {
    "pages": "",
    "move": "",
    "daily": "from android import pages\n",
    "realm": "from android import pages\n",
    "entry": "from android import daily, realm\n",
}


class ImportsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.package = self.root / "agent" / "android"
        self.package.mkdir(parents=True)
        (self.root / "scripts" / "android").mkdir(parents=True)
        for name, source in MODULES.items():
            self.write(name, source)
        classes = {"TASKS": frozenset({"daily", "realm"}), "ENTRIES": frozenset({"entry"}),
                   "LIBRARY": frozenset({"pages", "move"})}
        self.patches = [patch.object(check_imports, name, value) for name, value in classes.items()]
        for item in self.patches:
            item.start()
        self.baseline = self.root / "scripts" / "android" / "imports_baseline.txt"

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.tmp.cleanup()

    def write(self, name: str, source: str):
        (self.package / f"{name}.py").write_text(textwrap.dedent(source), encoding="utf-8")

    def check(self, *args):
        return run(check_imports.main, *args, root=self.root)

    def test_clean_tree_passes(self):
        self.assertEqual(self.check(), (0, "imports OK (0 baselined instances)\n"))

    def test_a_new_cycle_through_a_function_local_import_fails(self):
        self.write("pages", "def later():\n    import android.move as m\n    return m\n")
        self.write("move", "def later():\n    from android.pages import later\n    return later\n")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("NEW cycle move pages", out)
        self.assertIn("NEW cycle pages move", out)

    def test_a_library_importing_a_task_fails(self):
        self.write("move", "from android.realm import pages\n")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("NEW library move realm", out)

    def test_a_task_using_another_tasks_private_name_fails(self):
        self.write("daily", "from android import realm as r\nfrom android.realm import _y\nimport android.realm\n"
                            "def f():\n    return r._x, android.realm._z, r.public, r.__name__\n")
        out = self.check()[1]
        for name in ("_x", "_y", "_z"):
            self.assertIn(f"NEW private daily realm.{name}", out)
        self.assertNotIn("realm.public", out)
        self.assertNotIn("__name__", out)
        self.write("entry", "from android.realm import _x\n")  # an entry is not a task: allowed
        self.assertNotIn("private entry", self.check()[1])

    def test_a_function_local_alias_does_not_hide_another_functions_private_use(self):
        self.write("daily", "def first():\n    from android import realm as r\n    return r._at\n\n"
                            "def second():\n    from android import pages as r\n    return r\n")
        self.assertIn("NEW private daily realm._at", self.check()[1])
        self.write("daily", "from android import realm as r\n\ndef f(r):\n    return r._at\n")  # a parameter
        self.assertNotIn("private", self.check()[1])
        self.write("daily", "if X:\n    from android import realm as r\nelse:\n    from android import pages as r\n"
                            "r._at\n")  # either binding counts
        self.assertIn("NEW private daily realm._at", self.check()[1])

    def test_comprehension_global_and_default_scopes(self):
        cases = {
            "a comprehension's variable stays inside it": "from android import realm as r\n"
                "def f(rows):\n    [r for r in rows]\n    return r._at\n",
            "a global import binds at module level": "def init():\n    global r\n    from android import realm as r\n"
                "def use():\n    return r._at\n",
            "a default is read in the enclosing scope": "class C:\n    from android import realm as r\n"
                "    def f(self, check=r._at):\n        return check\n",
            "a nonlocal import binds in the outer function": "def outer():\n    r = None\n    def init():\n"
                "        nonlocal r\n        from android import realm as r\n    init()\n    return r._at\n",
        }
        for name, source in cases.items():
            with self.subTest(name):
                self.write("daily", source)
                self.assertIn("NEW private daily realm._at", self.check()[1])

    def test_a_package_alias_reaches_a_task_module(self):
        self.write("daily", "import android as a\nimport android.realm\n"
                            "def f():\n    return a.realm._x, android.realm._y\n")
        out = self.check()[1]
        self.assertIn("NEW private daily realm._x", out)
        self.assertIn("NEW private daily realm._y", out)

    def test_a_bare_package_import_is_an_edge_to_the_package(self):
        self.write("__init__", "from android import move\n")
        self.write("move", "import android\nSIZE = android.FRAME_SIZE\n")
        with patch.object(check_imports, "ENTRIES", frozenset({"entry", "__init__"})):
            out = self.check()[1]
        self.assertIn("NEW cycle move __init__", out)
        self.assertIn("NEW cycle __init__ move", out)

    def test_imports_by_name_are_edges(self):
        self.write("pages", "MODULES = ('android.move',)\n")
        self.write("move", "from android import pages\n")
        self.assertIn("NEW cycle pages move", self.check()[1])

    def test_a_dynamic_import_without_a_table_entry_fails(self):
        for source in ("from importlib import import_module\nimport_module('android.' + X)\n",
                       "import importlib\nimportlib.import_module(f'android.{x}')\n",
                       "from importlib import import_module as load\nload(x)\n",
                       "__import__(x)\n",
                       "import importlib\nload = importlib.import_module\nload(x)\n",
                       "load = __import__\nload(x)\n"):
            with self.subTest(source=source):
                self.write("move", source)
                code, out = self.check("--update", "--allow-growth")
                self.assertEqual(code, 1)
                self.assertIn("DYNAMIC import in move", out)
        with patch.object(check_imports, "DYNAMIC_EDGES", {"move": ("pages",)}):
            self.assertNotIn("DYNAMIC", self.check()[1])

    def test_a_subpackage_is_refused(self):
        (self.package / "sub").mkdir()
        (self.package / "sub" / "task.py").write_text("", encoding="utf-8")
        code, out = self.check("--update", "--allow-growth")
        self.assertEqual(code, 1)
        self.assertIn("SUBPACKAGE agent/android/sub/", out)

    def test_a_test_file_importing_another_is_refused_without_a_baseline(self):
        scripts = self.root / "scripts"
        (scripts / "android_test_support").mkdir()
        b = "test_" + "android_b"  # built at run time: this file's own strings hold no such import
        (scripts / f"{b}.py").write_text("x = 1\n", encoding="utf-8")
        clean = (f"from android_test_support import teleport\nimport android_test_support.backend\n"
                 f"NAME = '{b}.py'  # a file name, not an import\nTEXT = 'see {b} for the fixtures'\n")
        (scripts / "test_android_a.py").write_text(clean, encoding="utf-8")
        self.assertEqual(self.check(), (0, "imports OK (0 baselined instances)\n"))
        cases = {"static": f"import {b} as tb\n",
                 "from": f"from {b} import x\n",
                 "function-local": f"def f():\n    from {b} import x\n    return x\n",
                 "qualified": f"from scripts import {b}\n",
                 "qualified from": f"from scripts.{b} import x\n",
                 "relative": f"from .{b} import x\n",
                 "one of several": f"import os, {b}\n",
                 "child script": f'CHILD = r"""\nimport os\nfrom {b} import x\n"""\n',
                 "one-line child": f'CHILD = "from {b} import x"\n',
                 "escaped child": f'CHILD = "import os\\nimport {b}"\n',
                 "indented child": f'CHILD = """\n    import os, {b}\n"""\n',
                 "unparsable child": f'CHILD = """\nfrom {b} import x\n)(\n"""\n',
                 "by name": f"from importlib import import_module\nmodule = import_module('{b}')\n",
                 "by keyword": f"from importlib import import_module\nmodule = import_module(name='{b}')\n",
                 "dunder": f"module = __import__('{b}')\n"}
        for case, source in cases.items():
            with self.subTest(case=case):
                (scripts / "test_android_a.py").write_text(clean + source, encoding="utf-8")
                code, out = self.check("--update", "--allow-growth")
                self.assertEqual(code, 1)
                self.assertIn(f"TEST_IMPORT scripts/test_android_a.py imports {b}", out)
                self.assertFalse(self.baseline.exists())

    def test_baseline_may_only_shrink(self):
        self.write("move", "from android.realm import pages\n")
        self.assertEqual(self.check("--update")[0], 1)  # new: not written without --allow-growth
        self.assertEqual(self.check("--update", "--allow-growth")[0], 0)
        self.assertEqual(self.check()[0], 0)
        self.write("move", "")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("STALE library move realm", out)
        self.assertIn("check_imports.py --update", out)
        self.assertEqual(self.check("--update")[0], 0)
        entries = [line for line in self.baseline.read_text(encoding="utf-8").splitlines() if not line.startswith("#")]
        self.assertEqual(entries, [])

    def test_an_unclassified_module_fails_even_with_allow_growth(self):
        self.write("newtask", "")
        code, out = self.check("--update", "--allow-growth")
        self.assertEqual(code, 1)
        self.assertIn("UNCLASSIFIED module newtask", out)
        self.assertFalse(self.baseline.exists())



class CheckoutTest(unittest.TestCase):
    """This checkout against its own baselines (the CI steps run the same two commands)."""

    def test_imports_within_their_baseline(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_imports.main([])
        self.assertEqual(code, 0, out.getvalue())

    def test_the_dynamic_edges_are_exactly_the_dispatch_targets(self):
        """check_imports.DYNAMIC_EDGES models imports made by name, both ways: agent_main's ACTION_MODULES and the flow
        modules dev_actions passes to _run_dev (its last argument) are exactly the table's entries."""
        import ast

        def tree(name):
            return ast.parse((ROOT / "agent" / "android" / f"{name}.py").read_text(encoding="utf-8"))

        actions = next(node.value for node in tree("agent_main").body if isinstance(node, (ast.Assign, ast.AnnAssign))
                       and getattr(node.targets[0] if isinstance(node, ast.Assign) else node.target, "id", "")
                       == "ACTION_MODULES")
        found = {"agent_main": {element.value.split(".", 1)[1] for element in actions.elts},
                 "dev_actions": {node.args[-1].value for node in ast.walk(tree("dev_actions"))
                                 if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_run_dev"}}
        self.assertEqual(set(check_imports.DYNAMIC_EDGES), set(found))
        for importer, targets in found.items():
            self.assertEqual(set(check_imports.DYNAMIC_EDGES[importer]), targets, importer)
            for target in targets:
                self.assertTrue((ROOT / "agent" / "android" / f"{target}.py").exists(), target)

    def test_budgets_within_their_baseline(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_budgets.main([])
        self.assertEqual(code, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()

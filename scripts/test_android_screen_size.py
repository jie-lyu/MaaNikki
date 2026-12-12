"""The frame size and the controls' default layout (agent/android/screen_size.py, refactor stage 4) and their
re-exports through android and android.gesture: python/python.exe -B scripts/test_android_screen_size.py.
No device, no frames."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

import android  # noqa: E402
from android import gesture, move, screen_size  # noqa: E402

PACKAGE = ROOT / "agent" / "android"
MOVED = ("FRAME_SIZE", "Layout", "DEFAULT_LAYOUT")


def top_level_names(path) -> list:
    # Every top-level binding (def, class, plain or annotated assignment, tuple targets), repeats kept.
    names = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names += [n.id for target in targets for n in ast.walk(target) if isinstance(n, ast.Name)]
    return names


class CompatibilityTests(unittest.TestCase):
    def test_re_exports_are_the_same_objects(self):
        # Every existing reference (android.FRAME_SIZE, gesture.Layout, gesture.DEFAULT_LAYOUT, move's imports of
        # them, isinstance checks, layout= defaults) must reach the one definition, not a copy.
        self.assertIs(android.FRAME_SIZE, screen_size.FRAME_SIZE)
        self.assertIs(gesture.FRAME_SIZE, screen_size.FRAME_SIZE)
        self.assertIs(gesture.Layout, screen_size.Layout)
        self.assertIs(gesture.DEFAULT_LAYOUT, screen_size.DEFAULT_LAYOUT)
        self.assertIs(move.FRAME_SIZE, screen_size.FRAME_SIZE)
        self.assertIs(move.DEFAULT_LAYOUT, screen_size.DEFAULT_LAYOUT)
        self.assertIsInstance(gesture.DEFAULT_LAYOUT, gesture.Layout)
        self.assertIs(gesture.joystick.__defaults__[-1], screen_size.DEFAULT_LAYOUT)

    def test_defined_once(self):
        # A second definition (a copied constant, a second Layout class) would split the identity above.
        for path in sorted(PACKAGE.glob("*.py")):
            with self.subTest(file=path.name):
                found = sorted(name for name in top_level_names(path) if name in MOVED)
                self.assertEqual(found, sorted(MOVED) if path.name == "screen_size.py" else [])

    def test_values(self):
        self.assertEqual(screen_size.FRAME_SIZE, (1280, 720))
        self.assertEqual(screen_size.DEFAULT_LAYOUT, screen_size.Layout((212, 572), 73, (965, 537)))

    def test_leaf_imports_nothing_of_the_agent(self):
        tree = ast.parse((PACKAGE / "screen_size.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "dataclasses"})


if __name__ == "__main__":
    unittest.main()

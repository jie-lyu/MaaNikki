"""The walker's HUD text (agent/android/walk_text.py, refactor stage 4) and android.move's re-exports of it:
python/python.exe -B scripts/test_android_walk_text.py. No device, no frames."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import move, walk_text  # noqa: E402

SOURCE = ROOT / "agent" / "android" / "walk_text.py"


def defined_names() -> set:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {target.id for target in node.targets if isinstance(target, ast.Name)}
    return names


class CompatibilityTests(unittest.TestCase):
    def test_move_exports_every_name_as_the_same_object(self):
        # Callers, tools and tests read these through move (move.SCREEN_TEXT, from android.move import _glyph, ...).
        names = defined_names()
        self.assertGreaterEqual(len(names), 60)
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIs(getattr(move, name), getattr(walk_text, name))

    def test_hud_text_imports_nothing_of_the_agent(self):
        # Recognition only: no walker state, no input, no frames, no clock; from android only the leaf hud_layout (not
        # move, no task).
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "re", "android.hud_layout"})


if __name__ == "__main__":
    unittest.main()

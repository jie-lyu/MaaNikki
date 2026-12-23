"""The walker's contact clearance (agent/android/walk_contacts.py, refactor stage 4) and android.move's re-exports of
it: python/python.exe -B scripts/test_android_walk_contacts.py. No device, no frames."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import move, walk_contacts  # noqa: E402

SOURCE = ROOT / "agent" / "android" / "walk_contacts.py"


def defined_names() -> list:
    names = []
    for node in ast.parse(SOURCE.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names += [n.id for target in targets for n in ast.walk(target) if isinstance(n, ast.Name)]
    return names


class CompatibilityTests(unittest.TestCase):
    def test_move_exports_every_name_as_the_same_object(self):
        # Callers, tools and tests read these through move (move.PROMPT_COLUMN, move.controls_clear,
        # from android.move import HUD_ICONS, _within, icon_reading in teleport, ...).
        names = defined_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 50)
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIs(getattr(move, name), getattr(walk_contacts, name))

    def test_nothing_defined_twice(self):
        # move keeps no copy of a moved name of its own (a second definition would split the identity above)
        tree = ast.parse((ROOT / "agent" / "android" / "move.py").read_text(encoding="utf-8"))
        own = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
        own |= {n.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
                for n in ast.walk(target) if isinstance(n, ast.Name)}
        self.assertEqual(own & set(defined_names()), set())

    def test_contacts_import_only_the_leaves(self):
        # Recognition and geometry only: no walker state, no input, no clock; not move, no task module.
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "math", "re", "unicodedata", "cv2", "numpy", "android.screen_size",
                                    "android.walk_text"})


if __name__ == "__main__":
    unittest.main()

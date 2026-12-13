"""The probe's check modules split out of scripts/android/probe.py in refactor stage 9 part 3 (probe_geometry.py, the
box helpers; probe_words.py, the guard words and limits as pure data) and the one direction between them:
python/python.exe -B scripts/test_android_probe_split.py. No device, no adb, no child process; the modules are imported
and their sources parsed."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts" / "android"
sys.path.insert(0, str(TOOLS))

import probe  # noqa: E402
import probe_geometry  # noqa: E402
import probe_words  # noqa: E402

GEOMETRY = ("_overlap", "_point_box", "_box_distance", "_union", "_edges", "_same_block", "_inside")
# The probe's own modules beside it: a lower module may import none above it (and never probe itself).
PROBE_MODULES = {"probe", "probe_geometry", "probe_words", "probe_layers", "probe_survey", "tool_runtime",
                 "tool_recognizer", "replay", "runner"}


def imports_of(path) -> tuple[set, set]:
    """(every module an import statement names at any depth, those named by an import inside a function)."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    every, local = set(), set()

    def names(node):
        if isinstance(node, ast.Import):
            return {alias.name.split(".")[0] for alias in node.names}
        if isinstance(node, ast.ImportFrom):
            return {node.module.split(".")[0]} if node.module and not node.level else {"<relative>"}
        return set()

    for node in ast.walk(tree):
        every |= names(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for inner in ast.walk(node):
                local |= names(inner)
    return every, local


class GeometryTests(unittest.TestCase):
    def test_the_probe_re_exports_every_geometry_name_as_the_same_object(self):
        for name in GEOMETRY:
            self.assertIs(getattr(probe, name), getattr(probe_geometry, name), name)

    def test_the_geometry_leaf_imports_nothing_of_the_probe(self):
        every, local = imports_of(TOOLS / "probe_geometry.py")
        self.assertEqual(every, {"math"})
        self.assertEqual(local, set())
        self.assertFalse(PROBE_MODULES & every)

    def test_the_geometry_leaf_defines_exactly_the_moved_helpers(self):
        tree = ast.parse((TOOLS / "probe_geometry.py").read_text(encoding="utf-8"))
        defined = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
        self.assertEqual(sorted(defined), sorted(GEOMETRY))
        self.assertEqual(probe_geometry._union([0, 0, 2, 2], [5, 5, 1, 1]), [0, 0, 6, 6])
        self.assertTrue(probe_geometry._inside([1, 1, 2, 2], [0, 0, 3, 3]))
        self.assertFalse(probe_geometry._inside([1, 1, 3, 2], [0, 0, 3, 3]))


def assigned(path) -> list:
    """The names the module's top-level assignments bind, in order."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    return [target.id for node in tree.body if isinstance(node, ast.Assign) for each in node.targets
            for target in ast.walk(each) if isinstance(target, ast.Name)]


class WordsTests(unittest.TestCase):
    WORDS = assigned(TOOLS / "probe_words.py")

    def test_the_probe_re_exports_every_word_constant_as_the_same_object(self):
        self.assertEqual(len(self.WORDS), 88)
        for name in self.WORDS:
            self.assertIs(getattr(probe, name), getattr(probe_words, name), name)
        # the mutable ones the guards read: one object, so a test's patch or an edit is seen by every reader
        for name in ("SURVEY_LABELS", "SURVEY_NODES", "SURVEY_MODALS", "SURVEY_OCR", "PARADISE_READ", "PARADISE_PLACE",
                     "PARADISE_ICON", "UID_REGIONS", "CHOICE_TITLE_BOX", "TRIAL_ROWS"):
            self.assertIs(getattr(probe, name), getattr(probe_words, name), name)

    def test_the_probe_no_longer_defines_a_word_constant_itself(self):
        # a second definition in probe.py would be a copy, not the re-exported object
        self.assertFalse(set(self.WORDS) & set(assigned(TOOLS / "probe.py")))
        self.assertIn("TOUCH_MARKER", assigned(TOOLS / "probe.py"))  # a path under ROOT: it stays in the probe
        self.assertNotIn("TOUCH_MARKER", self.WORDS)

    def test_the_words_are_data_only(self):
        tree = ast.parse((TOOLS / "probe_words.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            self.assertNotIsInstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))
        every, local = imports_of(TOOLS / "probe_words.py")
        self.assertEqual(every, {"re"})
        self.assertEqual(local, set())


if __name__ == "__main__":
    unittest.main()

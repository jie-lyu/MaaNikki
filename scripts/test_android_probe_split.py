"""The probe's check modules split out of scripts/android/probe.py in refactor stage 9 part 3 (probe_geometry.py, the
box helpers; probe_words.py, the guard words and limits as pure data; probe_layers.py, what every page shares;
probe_survey.py, the checks of particular pages and features), in part 4 probe_taps.py (the guarded taps' parts) and
probe_window.py (the background check's readings), and the one direction between them:
python/python.exe -B scripts/test_android_probe_split.py. No device, no adb, no child process; the modules are imported
and their sources parsed."""
from __future__ import annotations

import ast
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts" / "android"
sys.path.insert(0, str(TOOLS))

import probe  # noqa: E402
import probe_geometry  # noqa: E402
import probe_layers  # noqa: E402
import probe_survey  # noqa: E402
import probe_taps  # noqa: E402
import probe_window  # noqa: E402
import probe_words  # noqa: E402

GEOMETRY = ("_overlap", "_point_box", "_box_distance", "_union", "_edges", "_same_block", "_inside")
# The probe's own modules beside it: a lower module may import none above it (and never probe itself).
PROBE_MODULES = {"probe", "probe_geometry", "probe_words", "probe_layers", "probe_survey", "probe_taps",
                 "probe_window", "tool_runtime", "tool_recognizer", "replay", "runner"}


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
        self.assertEqual(every, {"__future__", "math"})
        self.assertEqual(local, set())
        self.assertFalse(PROBE_MODULES & every)

    def test_the_geometry_leaf_defines_exactly_the_moved_helpers(self):
        tree = ast.parse((TOOLS / "probe_geometry.py").read_text(encoding="utf-8"))
        defined = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
        self.assertEqual(sorted(defined), sorted(GEOMETRY))
        self.assertEqual(probe_geometry._union([0, 0, 2, 2], [5, 5, 1, 1]), [0, 0, 6, 6])
        self.assertTrue(probe_geometry._inside([1, 1, 2, 2], [0, 0, 3, 3]))
        self.assertFalse(probe_geometry._inside([1, 1, 3, 2], [0, 0, 3, 3]))
        # probe.py's `from __future__ import annotations` came along: annotations stay unevaluated strings
        self.assertEqual(probe_geometry._union.__annotations__["return"], "list[int]")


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
        # the mutable ones the guards read (UID_REGIONS: a tuple of lists): one object, so an in-place edit is seen by
        # every reader (a patch rebinds one module's name only: it reaches the readers that read that module's global)
        for name in ("SURVEY_LABELS", "SURVEY_NODES", "SURVEY_OCR", "EXCHANGE_LABELS", "TRIAL_ROWS", "PARADISE_READ",
                     "PARADISE_PLACE", "PARADISE_ICON", "UID_REGIONS"):
            self.assertIs(getattr(probe, name), getattr(probe_words, name), name)

    def test_the_probe_no_longer_defines_a_word_constant_itself(self):
        # a second definition in probe.py would be a copy, not the re-exported object
        self.assertFalse(set(self.WORDS) & set(assigned(TOOLS / "probe.py")))
        # a path under ROOT (words import no module of ours): it travels with the marker functions (stage 9 part 4)
        self.assertIn("TOUCH_MARKER", assigned(TOOLS / "probe_taps.py"))
        self.assertNotIn("TOUCH_MARKER", assigned(TOOLS / "probe.py"))
        self.assertNotIn("TOUCH_MARKER", self.WORDS)

    def test_the_words_are_data_only(self):
        tree = ast.parse((TOOLS / "probe_words.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            self.assertNotIsInstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))
        every, local = imports_of(TOOLS / "probe_words.py")
        self.assertEqual(every, {"re"})
        self.assertEqual(local, set())


def defined(path) -> list:
    """The top-level functions and classes of the module, then the names its assignments bind."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    return [node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))] + assigned(path)


class ChecksTests(unittest.TestCase):
    # survey -> layers -> {words, geometry, tool_runtime}: what each may import of the probe's own modules
    ALLOWED = {"probe_layers": {"probe_words", "probe_geometry", "tool_runtime"},
               "probe_survey": {"probe_layers", "probe_words", "probe_geometry", "tool_runtime"}}

    def test_the_probe_re_exports_every_check_as_the_same_object(self):
        for module in (probe_layers, probe_survey):
            names = defined(Path(module.__file__))
            self.assertTrue(names)
            for name in names:
                self.assertIs(getattr(probe, name), getattr(module, name), name)
        self.assertFalse(set(defined(TOOLS / "probe_layers.py")) & set(defined(TOOLS / "probe_survey.py")))
        self.assertFalse(set(defined(TOOLS / "probe_layers.py") + defined(TOOLS / "probe_survey.py"))
                         & set(defined(TOOLS / "probe.py")))  # no second definition left behind
        self.assertIs(probe.TapRefused.__mro__[1], probe.ProbeError)

    def test_the_checks_import_only_downward(self):
        for name, allowed in self.ALLOWED.items():
            every, local = imports_of(TOOLS / f"{name}.py")
            self.assertEqual(PROBE_MODULES & every, allowed, name)
            self.assertFalse(PROBE_MODULES & local, name)  # no lazy import of a probe module inside a function
        for lower in ("probe_words", "probe_geometry", "tool_runtime", "tool_recognizer"):
            self.assertFalse({"probe_layers", "probe_survey", "probe_taps", "probe_window", "probe"}
                             & imports_of(TOOLS / f"{lower}.py")[0], lower)

    def test_only_the_probe_imports_the_survey(self):
        importers = sorted(path.name for path in TOOLS.glob("*.py") if "probe_survey" in imports_of(path)[0])
        self.assertEqual(importers, ["probe.py", "probe_taps.py"])  # the taps (part 4) sit above the survey

    def test_the_check_files_bind_their_words_from_probe_words(self):
        # a guard constant the checks bind is the probe_words object, never a copy (an in-place edit is seen by the
        # checks; a patch rebinds one module's name only); the layers' guard helper is the one object the survey calls
        for module in (probe_layers, probe_survey):
            for name in assigned(TOOLS / "probe_words.py"):
                if hasattr(module, name):
                    self.assertIs(getattr(module, name), getattr(probe_words, name), (module.__name__, name))
        self.assertIs(probe_survey.guard_label, probe_layers.guard_label)
        self.assertIs(probe_survey.frame_rows, probe_layers.frame_rows)


class _FrozenDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2027, 2, 2, 2, 2, 2, 222000)


class TapsWindowTests(unittest.TestCase):
    # stage 9 part 4: probe -> taps -> survey -> layers -> {words, geometry, tool_runtime}; window -> tool_recognizer
    ALLOWED = {"probe_taps": {"probe_survey", "probe_layers", "probe_words", "probe_geometry", "tool_runtime"},
               "probe_window": {"tool_recognizer"}}

    def test_the_probe_re_exports_every_tap_and_window_name_as_the_same_object(self):
        taps, window = defined(TOOLS / "probe_taps.py"), defined(TOOLS / "probe_window.py")
        self.assertEqual(len(taps), 24)
        self.assertEqual(len(window), 11)
        for module, names in ((probe_taps, taps), (probe_window, window)):
            for name in names:
                self.assertIs(getattr(probe, name), getattr(module, name), name)
        self.assertFalse(set(taps) & set(window))
        self.assertFalse(set(taps + window) & set(defined(TOOLS / "probe.py")))  # no second definition left behind
        # the mutable ones: one object, so an in-place edit is seen by every reader
        for module, name in ((probe_window, "HUD_CHECK"), (probe_window, "CALENDAR_LABEL_WINDOWS"),
                             (probe_taps, "PARADISE_GUARD_RECTS")):
            self.assertIs(getattr(probe, name), getattr(module, name), name)
        self.assertIs(probe.LayerTap.MODES, probe_taps.LayerTap.MODES)
        self.assertTrue(issubclass(probe.Terminated, KeyboardInterrupt))

    def test_the_taps_and_the_window_import_only_downward(self):
        for name, allowed in self.ALLOWED.items():
            every, local = imports_of(TOOLS / f"{name}.py")
            self.assertEqual(PROBE_MODULES & every, allowed, name)
            self.assertFalse(PROBE_MODULES & local, name)  # no lazy import of a probe module inside a function
        for name in ("probe_taps", "probe_window"):
            importers = sorted(path.name for path in TOOLS.glob("*.py") if name in imports_of(path)[0])
            self.assertEqual(importers, ["probe.py"], name)

    def test_the_taps_bind_the_objects_of_the_modules_below(self):
        # a patch rebinds one module's name only: the taps read their own globals, which are these very objects
        for lower in (probe_words, probe_layers, probe_survey, probe_geometry):
            for name in defined(Path(lower.__file__)):
                if hasattr(probe_taps, name):
                    self.assertIs(getattr(probe_taps, name), getattr(lower, name), (lower.__name__, name))

    def test_the_touch_marker_takes_its_time_from_the_taps_clock(self):
        # the guarded-tap tests freeze the wall clock by patching probe_taps.dt: the marker's time must come from it
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "marker.json"
            frozen = SimpleNamespace(**{**vars(dt), "datetime": _FrozenDatetime})
            with mock.patch.object(probe_taps, "TOUCH_MARKER", marker), mock.patch.object(probe_taps, "dt", frozen):
                self.assertTrue(probe_taps.reserve_touch_marker(SimpleNamespace(serial="s")))
                first = json.loads(marker.read_text(encoding="utf-8"))
                marker.unlink()
                self.assertTrue(probe_taps.write_touch_marker(SimpleNamespace(serial="s")))
                second = json.loads(marker.read_text(encoding="utf-8"))
        for record in (first, second):
            self.assertEqual(record["serial"], "s")
            self.assertTrue(record["time"].startswith("2027-02-02T02:02:02"), record["time"])


if __name__ == "__main__":
    unittest.main()

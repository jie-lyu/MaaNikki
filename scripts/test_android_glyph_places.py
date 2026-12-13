"""The far_bar / move / name_only_note / teleport cycle's cut (lead 118): the quest bar's name glyph and the sticky
name-only state (agent/android/name_glyph.py), point names and the place banner (agent/android/map_places.py) and the
quest distance that exempts a quest name from NARRATION_DENY (walk_text.QUEST_MIN_DISTANCE_M), each defined once,
re-exported as the same objects, and read below move and teleport: python/python.exe -B
scripts/test_android_glyph_places.py. No device, no frames; one far-bar record in a temporary directory."""
from __future__ import annotations

import ast
from pathlib import Path
import json
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import far_bar, map_places, move, name_glyph, name_only_note, teleport, walk_text  # noqa: E402

PACKAGE = ROOT / "agent" / "android"
GLYPH_NAMES = ("GLYPH_MIN_PX", "BarGlyph", "STICKY_EDGE_MAX", "STICKY_CLEAN_FRAMES", "STICKY_DISTANCE", "_sticky",
               "sticky_established", "established_on_clean", "note_clean")
PLACE_NAMES = ("STARSEA_MAP", "DOTS", "squash", "point_name", "ARRIVAL_BANNER_ZONE", "place_names", "banner_row")
HOME = {**{n: "name_glyph" for n in GLYPH_NAMES}, **{n: "map_places" for n in PLACE_NAMES},
        "QUEST_MIN_DISTANCE_M": "walk_text"}


def bindings(tree) -> list:
    # Every binding of a name anywhere in the module (def, class, plain/annotated/augmented assignment, attribute
    # assignment's attribute name), repeats kept. Imports are not counted (the re-exports bind these names on
    # purpose); an import that rebinds one to another object fails the identity test.
    names = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for n in ast.walk(target):
                    if isinstance(n, ast.Name):
                        names.append(n.id)
                    elif isinstance(n, ast.Attribute):
                        names.append(n.attr)
    return names


def imported_modules(tree, module) -> list:
    # (absolute module name, level) of every import anywhere in the module, relative ones resolved in android.
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = "android" + ("." + base if base else "")
            found.append(base)
            found += [f"{base}.{alias.name}" for alias in node.names]
    return found


def parse(name):
    return ast.parse((PACKAGE / f"{name}.py").read_text(encoding="utf-8"))


class SameObjectTests(unittest.TestCase):
    def test_re_exports_and_readers_hold_the_one_object(self):
        leaves = {"name_glyph": name_glyph, "map_places": map_places, "walk_text": walk_text}
        for name in GLYPH_NAMES + ("QUEST_MIN_DISTANCE_M",):
            self.assertIs(getattr(move, name), getattr(leaves[HOME[name]], name), name)
        for name in PLACE_NAMES:
            self.assertIs(getattr(teleport, name), getattr(map_places, name), name)
        for name in ("banner_row", "place_names", "point_name"):
            self.assertIs(getattr(move, name), getattr(map_places, name), name)
        for name in ("GLYPH_MIN_PX", "BarGlyph"):
            self.assertIs(getattr(far_bar, name), getattr(name_glyph, name), name)
            self.assertIs(getattr(name_only_note, name), getattr(name_glyph, name), name)
        self.assertIs(far_bar.QUEST_MIN_DISTANCE_M, walk_text.QUEST_MIN_DISTANCE_M)
        self.assertIs(far_bar.tracker_name, walk_text.tracker_name)
        self.assertIs(far_bar.STARSEA_MAP, map_places.STARSEA_MAP)
        self.assertIs(name_only_note.established_on_clean, name_glyph.established_on_clean)
        for name in GLYPH_NAMES:
            if callable(getattr(name_glyph, name)):
                self.assertEqual(getattr(name_glyph, name).__module__, "android.name_glyph", name)

    def test_each_name_is_defined_once_in_its_leaf(self):
        # A second definition anywhere in the package (a copy, a local constant, a rebinding) fails.
        for path in sorted(PACKAGE.glob("*.py")):
            bound = bindings(ast.parse(path.read_text(encoding="utf-8")))
            for name, home in HOME.items():
                expected = 1 if path.stem == home else 0
                self.assertEqual(bound.count(name), expected, f"{path.name}: {name}")


class QuestDistanceTests(unittest.TestCase):
    def test_the_exemption_distance_is_200_and_every_reader_reads_it(self):
        self.assertEqual(walk_text.QUEST_MIN_DISTANCE_M, 200)
        self.assertIs(type(walk_text.QUEST_MIN_DISTANCE_M), int)
        # Readers: move (tracker_name_denied, bar_ledger, the far-bar shape and its log) and far_bar.recorded, each
        # from its own module's global, which is walk_text's object (checked above).
        readers = set()
        for path in sorted(PACKAGE.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            if any(isinstance(n, ast.Name) and n.id == "QUEST_MIN_DISTANCE_M" and isinstance(n.ctx, ast.Load)
                   or isinstance(n, ast.Attribute) and n.attr == "QUEST_MIN_DISTANCE_M" for n in ast.walk(tree)):
                readers.add(path.stem)
        self.assertEqual(readers, {"move", "far_bar"})  # a new reader is reviewed here first
        # The exemption itself: a NARRATION_DENY word in a quest name stops under 200 m and not from 200 m.
        name = "前往" + "X"
        self.assertTrue(move.tracker_name_denied(name, None))
        self.assertTrue(move.tracker_name_denied(name, 199))
        self.assertFalse(move.tracker_name_denied(name, 200))
        self.assertFalse(move.tracker_name_denied("X", 0))

    def test_far_bar_recorded_refuses_under_200_and_keeps_200(self):
        # far_bar.recorded: a stored far reading under the distance is no record ('>=' kept, not '>').
        now = far_bar._now()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / far_bar.RECORD_NAME
            rt = types.SimpleNamespace(android_account_key="acct123456789")
            got = {}
            with patch.object(far_bar, "_path", lambda _rt: ("acct123456789", path)):
                for metres in (199, 200):
                    path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account",
                                                "account": "acct123456789", "name": "N", "metres": metres,
                                                "map": "starsea", "at": now.isoformat(timespec="seconds")}),
                                    encoding="utf-8")
                    got[metres] = far_bar.recorded(rt, now)
        self.assertEqual(got, {199: None, 200: ("N", 200, "starsea")})

    def test_narration_deny_is_untouched_beside_it(self):
        self.assertIs(move.NARRATION_DENY, walk_text.NARRATION_DENY)
        self.assertIn("前往", walk_text.NARRATION_DENY)
        self.assertEqual(bindings(parse("walk_text")).count("NARRATION_DENY"), 1)


class DirectionTests(unittest.TestCase):
    def test_below_modules_never_import_move_or_teleport(self):
        for name in ("far_bar", "name_only_note", "name_glyph", "map_places", "walk_text"):
            found = imported_modules(parse(name), name)
            for upper in ("android.move", "android.teleport"):
                self.assertFalse([m for m in found if m == upper or m.startswith(upper + ".")], (name, upper))

    def test_move_never_imports_teleport(self):
        found = imported_modules(parse("move"), "move")
        self.assertFalse([m for m in found if m == "android.teleport" or m.startswith("android.teleport.")])

    def test_the_leaves_import_only_what_they_did(self):
        allowed = {"name_glyph": {"__future__", "__future__.annotations", "dataclasses", "dataclasses.dataclass"},
                   "map_places": {"__future__", "__future__.annotations", "json", "re", "android.paths",
                                  "android.paths.RESOURCE_ROOT"}}
        for name, ok in allowed.items():
            self.assertEqual(set(imported_modules(parse(name), name)) - ok, set(), name)
        # map_places reads android.paths only inside place_names, as teleport did.
        top = [node for node in parse("map_places").body if isinstance(node, (ast.Import, ast.ImportFrom))]
        self.assertFalse([node for node in top if (getattr(node, "module", "") or "").startswith("android")
                          or isinstance(node, ast.Import) and any(a.name.startswith("android") for a in node.names)])


class NoModuleStateTests(unittest.TestCase):
    def test_the_leaves_hold_no_mutable_global(self):
        # The sticky state lives on rt (rt.android_name_only_sticky), never in name_glyph.
        immutable = (int, float, str, bool, tuple, frozenset, type(None), bytes)
        for module in (name_glyph, map_places):
            for key, value in vars(module).items():
                if key.startswith("__") or isinstance(value, (types.FunctionType, types.ModuleType, type)):
                    continue
                if key == "annotations":  # from __future__ import annotations
                    continue
                self.assertIsInstance(value, immutable, f"{module.__name__}.{key}")
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            self.assertFalse([n for n in ast.walk(tree) if isinstance(n, (ast.Global, ast.Nonlocal))])

    def test_note_clean_writes_the_state_on_rt(self):
        rt = types.SimpleNamespace(android_walk_map="starsea")
        ref = object()
        before = dict(vars(name_glyph))
        for _ in range(name_glyph.STICKY_CLEAN_FRAMES):
            name_glyph.note_clean(rt, ref)
        self.assertEqual(rt.android_name_only_sticky, {"map": "starsea", "ref": ref, "clean": 3, "source": "clean"})
        self.assertTrue(name_glyph.established_on_clean(rt, ref))
        self.assertEqual(vars(name_glyph), before)


if __name__ == "__main__":
    unittest.main()

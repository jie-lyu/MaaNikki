"""The HUD's fixed text places and the UID row's shape (agent/android/hud_layout.py, a refactor leaf) and their
re-exports through android.actions, android.account and android.move; the walker's names android.account reads from
the leaves walk_text and walk_contacts: python/python.exe -B scripts/test_android_hud_layout.py. No device, no frames;
the UID placeholder is 123456789."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import account, actions, hud_layout, move, walk_contacts, walk_text  # noqa: E402

PACKAGE = ROOT / "agent" / "android"
FROM_ACTIONS = ("HUD_LABEL_ROW",)
FROM_ACCOUNT = ("UID_PREFIX", "UID_DIGITS", "UID_TEXT", "UID_BOX_X0", "UID_BOX_Y0", "UID_BOX_H", "UID_BOX_X1", "in_slot")
MOVED = FROM_ACTIONS + FROM_ACCOUNT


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
        # Every existing reference (actions.HUD_LABEL_ROW read by pages, account's UID readers, walk_text's label
        # centres and UID form, move's UID slot, teleport's function-local import of account.in_slot) must reach the
        # one definition, not a copy.
        for name in FROM_ACTIONS:
            self.assertIs(getattr(actions, name), getattr(hud_layout, name), name)
        for name in FROM_ACCOUNT:
            self.assertIs(getattr(account, name), getattr(hud_layout, name), name)
        self.assertIs(walk_text.LABEL_CENTRES, hud_layout.HUD_LABEL_ROW)
        self.assertIs(move.LABEL_CENTRES, hud_layout.HUD_LABEL_ROW)
        self.assertIs(walk_text.UID_DIGITS, hud_layout.UID_DIGITS)
        self.assertIs(walk_text.UID_PREFIX, hud_layout.UID_PREFIX)
        self.assertTrue(move.UID_FORM.pattern.startswith(hud_layout.UID_PREFIX))
        self.assertIs(move.in_uid_slot, hud_layout.in_slot)

    def test_defined_once(self):
        # A second definition (a copied constant, a second in_slot) would split the identity above.
        for path in sorted(PACKAGE.glob("*.py")):
            with self.subTest(file=path.name):
                found = sorted(name for name in top_level_names(path) if name in MOVED)
                self.assertEqual(found, sorted(MOVED) if path.name == "hud_layout.py" else [])

    def test_values(self):
        self.assertEqual([label for label, _x in hud_layout.HUD_LABEL_ROW],
                         ["商城", "共鸣", "奇迹之旅", "活动大厅", "奇想日历", "无限之心", "任务", "设计图", "换装"])
        self.assertEqual(actions.HUD_ROW_TEXT, "商城|共鸣|奇迹之旅|活动大厅|奇想日历|无限之心|任务|设计图|换装")
        self.assertEqual(hud_layout.UID_DIGITS, (9, 9))
        self.assertEqual(hud_layout.UID_TEXT.fullmatch("UID 123456789").group(1), "123456789")
        self.assertTrue(hud_layout.in_slot((0, 700, 88, 16)))
        self.assertFalse(hud_layout.in_slot((0, 700, 97, 16)))
        self.assertTrue(account.in_footer((0, 700, 88, 16)))
        self.assertFalse(account.in_footer((0, 700, 70, 16)))

    def test_actions_patch_still_reaches_its_readers(self):
        # test_android_actions patches actions.HUD_LABEL_ROW: actions' own reader (read through its global name) and
        # pages (read as actions.HUD_LABEL_ROW) see the patch; no function in the leaf reads it at call time.
        row = (("商城", 656.5), ("共鸣之间", 727.0))
        with patch.object(actions, "HUD_LABEL_ROW", row):
            self.assertIs(actions.HUD_LABEL_ROW, row)
        self.assertIs(actions.HUD_LABEL_ROW, hud_layout.HUD_LABEL_ROW)
        tree = ast.parse((PACKAGE / "hud_layout.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                read = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                self.assertNotIn("HUD_LABEL_ROW", read, node.name)

    def test_leaf_imports_nothing_of_the_agent(self):
        tree = ast.parse((PACKAGE / "hud_layout.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "re"})


class AccountReadsTheLeavesTests(unittest.TestCase):
    # The account reader's ping exception, UID region and OCR node come from the leaves (cut account -> move), the
    # same objects move re-exports: a copy would let the walker and the account reader disagree on a frame.
    FROM_CONTACTS = ("PING_FORM", "PING_PLACE", "_inside")
    FROM_TEXT = ("HUD_REGIONS", "SCREEN_TEXT", "counts_as_text")

    def test_the_same_objects(self):
        for leaf, names in ((walk_contacts, self.FROM_CONTACTS), (walk_text, self.FROM_TEXT)):
            for name in names:
                self.assertIs(getattr(account, name), getattr(leaf, name), name)
                self.assertIs(getattr(move, name), getattr(leaf, name), name)
        self.assertIs(move.BLOCK_REGIONS, walk_contacts.BLOCK_REGIONS)

    def test_ping_block_defined_once(self):
        moved = ("PING_FORM", "PING_PLACE", "BLOCK_REGIONS")
        for path in sorted(PACKAGE.glob("*.py")):
            with self.subTest(file=path.name):
                found = sorted(name for name in top_level_names(path) if name in moved)
                self.assertEqual(found, sorted(moved) if path.name == "walk_contacts.py" else [])
        self.assertEqual(top_level_names(PACKAGE / "walk_contacts.py").count("_inside"), 1)
        for name in ("move.py", "account.py"):
            self.assertNotIn("_inside", top_level_names(PACKAGE / name), name)

    def test_account_imports_nothing_of_move(self):
        tree = ast.parse((PACKAGE / "account.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):  # a relative import (from . / from .move) is within android
                module = ".".join(part for part in ("android" if node.level else "", node.module or "") if part)
                imported |= {module} | {f"{module}.{alias.name}" for alias in node.names}
        # import android.move, from android.move import ..., from android import move, from .move / from . import move
        self.assertNotIn("android.move", imported, sorted(imported))


if __name__ == "__main__":
    unittest.main()

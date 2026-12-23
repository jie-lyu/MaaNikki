"""Offline tests of agent/android/wish_rules.py: upstream's wish-card rules, copied unchanged.

    .venv/bin/python scripts/test_android_wishes.py
"""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

COPIED = ("Rule", "ZHAOXI", "XINGHAI", "Card", "bell_notice", "_unwrap_marquee", "classify")


def definitions(path: str) -> dict:
    """Each top-level definition's source (decorators included) by name."""
    source = (ROOT / path).read_text(encoding="utf-8")
    found = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            decorators = [ast.get_source_segment(source, d) for d in node.decorator_list]
            found[node.name] = (decorators, ast.get_source_segment(source, node))
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            found[node.targets[0].id] = ([], ast.get_source_segment(source, node))
    return found


class WishRulesTests(unittest.TestCase):
    def test_every_copy_is_upstreams_and_nothing_else_is_defined(self):
        copy, upstream = definitions("agent/android/wish_rules.py"), definitions("agent/daily/planner.py")
        self.assertEqual(set(copy), set(COPIED))
        for name in COPIED:
            with self.subTest(name=name):
                self.assertEqual(copy[name], upstream[name])

    def test_the_android_copy_imports_nothing_of_upstreams(self):
        tree = ast.parse((ROOT / "agent/android/wish_rules.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "dataclasses", "re"})

    def test_cards_the_realm_track_earns(self):
        from android import wish_rules as w
        for text, key, remaining in (
                ("消耗200点活跃能量", "energy", 200),
                ("累计消耗活跃能量（0/200）", "energy", 200),
                ("完成1次祝福闪光幻境（0/1）", "bless", 1),
                ("挑战1次魔物试炼幻境（1/1）", "monster", 0),
                ("拍摄1张照片（0/1）", "photo", 1),
                ("升级1次祝福闪光（0/1）", "upgrade", 1)):
            with self.subTest(text=text):
                card = w.classify("zhaoxi", text, 0)
                self.assertEqual((card.rule.key if card.rule else None, card.remaining), (key, remaining))


if __name__ == "__main__":
    unittest.main()

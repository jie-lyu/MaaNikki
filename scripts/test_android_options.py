"""Offline tests of agent/android/options.py: an Android task switch is on only when its node data's enabled is exactly
True.

    .venv/bin/python scripts/test_android_options.py
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import options  # noqa: E402


def runtime(data=None, error=None):
    def get_node_data(node):
        if error is not None:
            raise error
        return data
    return SimpleNamespace(context=SimpleNamespace(get_node_data=get_node_data))


class SwitchTests(unittest.TestCase):
    def test_on_only_when_enabled_is_exactly_true(self):
        self.assertTrue(options.switch_on(runtime({"enabled": True}), options.DIG_REPEAT))
        for data in (None, {}, {"enabled": False}, {"enabled": "true"}, {"enabled": 1}, {"enabled": None}, [True],
                     "enabled"):
            with self.subTest(data=data):
                self.assertFalse(options.switch_on(runtime(data), options.DIG_REPEAT))
        self.assertFalse(options.switch_on(runtime(error=RuntimeError("no node")), options.DIG_REPEAT))

    def test_only_listed_switches_are_read(self):
        with self.assertRaises(ValueError):
            options.switch_on(runtime({"enabled": True}), "MaaNikki_Android_Dig")

    def test_every_switch_is_an_inert_node_off_by_default(self):
        nodes = json.loads((ROOT / "resource_android/pipeline/android_options.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), set(options.SWITCHES))
        for name, node in nodes.items():
            with self.subTest(node=name):
                self.assertEqual(node, {"recognition": "DirectHit", "action": "DoNothing", "enabled": False,
                                        "next": [], "on_error": []})


if __name__ == "__main__":
    unittest.main()

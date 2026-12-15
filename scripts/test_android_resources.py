"""What resource_android/ may make MaaFramework do (docs/android-on-upstream-design.md 2.2(d)):
python scripts/test_android_resources.py

- every node's action is DoNothing, except the twelve public entries of pipeline/android_entries.json and the runner's
  two dev-only entries, each one Custom node (DirectHit) calling its own nikki.android.* action with empty next and
  on_error (a failed custom action goes to on_error; empty means the task ends there);
- no node chains into another (next, on_error, interrupt) and no custom recognition is used: Android registers none
  (android.registration registers actions only), so a Custom recognition here would run desktop code;
- no node name clashes with resource/ (loading resource_android/ changes no desktop node).
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAYER = ROOT / "resource_android"
BASE = ROOT / "resource"

PUBLIC_ENTRIES = {
    "MaaNikki_Android_Mailbox": "nikki.android.mailbox",
    "MaaNikki_Android_MonthlyPass": "nikki.android.monthly_pass",
    "MaaNikki_Android_WeeklyFreeGifts": "nikki.android.weekly_free_gifts",
    "MaaNikki_Android_RedeemCodes": "nikki.android.redeem_codes",
    "MaaNikki_Android_Zhaoxi": "nikki.android.zhaoxi",
    "MaaNikki_Android_Xinghai": "nikki.android.xinghai",
    "MaaNikki_Android_Dig": "nikki.android.dig",
    "MaaNikki_Android_Realm": "nikki.android.realm",
    "MaaNikki_Android_Crown": "nikki.android.crown",
    "MaaNikki_Android_MonthlyExchange": "nikki.android.exchange",
    "MaaNikki_Android_Crystals": "nikki.android.crystals",
    "MaaNikki_Android_Check": "nikki.android.check",
}
DEV_ENTRIES = {
    "MaaNikki_AndroidWalkProbe": "nikki.android.walk_probe",
    "MaaNikki_AndroidCrystalRoute": "nikki.android.crystal_route",
    "MaaNikki_AndroidPhotoShot": "nikki.android.photo_shot",  # risk 735's shutter test series
}
# Custom recognitions the Android agent registers (none: android.registration has android_action only). A name added
# here must be registered by agent/android code, which test_android_isolation.py keeps away from desktop modules.
ANDROID_RECOGNITIONS: frozenset[str] = frozenset()
CHAINING = ("next", "on_error", "interrupt", "on_timeout")  # interrupt/on_timeout: older pipeline keywords


def pipeline_nodes(root: Path) -> dict[str, tuple[Path, dict]]:
    nodes = {}
    for path in sorted((root / "pipeline").rglob("*.json")):
        for name, node in json.loads(path.read_text(encoding="utf-8")).items():
            if name.startswith("$"):
                continue
            assert name not in nodes, f"{name} is defined twice in {root.name}"
            nodes[name] = (path, node)
    return nodes


def kind(value, default):
    if value is None:
        return default
    return value.get("type", default) if isinstance(value, dict) else value


def recognitions(node: dict):
    """The node's recognition and every sub-recognition of an And/Or (inline dicts; a string names another node)."""
    reco = node.get("recognition")
    yield reco, node
    param = reco.get("param", {}) if isinstance(reco, dict) else node
    for key in ("all_of", "any_of"):
        for item in param.get(key, []) or []:
            if isinstance(item, dict):
                yield from recognitions(item)


class ResourceLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not LAYER.is_dir():  # the release source archive does not list it (plan risk 13)
            assert not (ROOT / ".git").exists(), "resource_android/ is missing from the checkout"
            raise unittest.SkipTest("no resource_android/ in this tree")
        cls.nodes = pipeline_nodes(LAYER)

    def test_only_the_entries_act_and_every_other_node_does_nothing(self):
        acting = {}
        for name, (path, node) in self.nodes.items():
            action = kind(node.get("action"), "DoNothing")
            if action != "DoNothing":
                acting[name] = (path.name, action, node.get("custom_action"))
        expected = {**PUBLIC_ENTRIES, **DEV_ENTRIES}
        self.assertEqual(set(acting), set(expected))
        for name, (file, action, custom) in acting.items():
            with self.subTest(entry=name):
                self.assertEqual((action, custom), ("Custom", expected[name]))
                node = self.nodes[name][1]
                self.assertEqual(kind(node.get("recognition"), "DirectHit"), "DirectHit")
                self.assertEqual((node.get("next"), node.get("on_error")), ([], []))
                self.assertEqual(file == "android_entries.json", name in PUBLIC_ENTRIES)

    def test_the_public_entries_are_exactly_the_twelve_in_their_own_file(self):
        entries = json.loads((LAYER / "pipeline" / "android_entries.json").read_text(encoding="utf-8"))
        self.assertEqual(list(entries), list(PUBLIC_ENTRIES))
        self.assertEqual(len(set(PUBLIC_ENTRIES.values()) | set(DEV_ENTRIES.values())), 15)  # one action each
        for name, action in {**PUBLIC_ENTRIES, **DEV_ENTRIES}.items():
            self.assertTrue(action.startswith("nikki.android."), name)

    def test_the_check_entry_calls_the_action_android_registers(self):
        tree = ast.parse((ROOT / "agent" / "android" / "check_action.py").read_text(encoding="utf-8"))
        names = {target.id: node.value.value for node in tree.body if isinstance(node, ast.Assign)
                 for target in node.targets if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant)}
        self.assertEqual(names["CHECK_ACTION"], PUBLIC_ENTRIES["MaaNikki_Android_Check"])

    def test_no_node_chains_into_another(self):
        for name, (_path, node) in self.nodes.items():
            for key in CHAINING:
                with self.subTest(node=name, key=key):
                    self.assertIn(node.get(key, []), ([], None))

    def test_only_android_registered_custom_recognitions(self):
        used = set()
        for name, (_path, node) in self.nodes.items():
            for reco, holder in recognitions(node):
                if kind(reco, "DirectHit") == "Custom":
                    param = reco.get("param", {}) if isinstance(reco, dict) else holder
                    used.add(param.get("custom_recognition"))
        self.assertLessEqual(used, set(ANDROID_RECOGNITIONS))
        registering = [path for path in (ROOT / "agent" / "android").rglob("*.py")
                       if "register_custom_recognition" in path.read_text(encoding="utf-8")]
        self.assertEqual(registering, [])  # keep ANDROID_RECOGNITIONS in step if this changes

    def test_no_node_name_clashes_with_the_base_resource(self):
        base = pipeline_nodes(BASE)
        self.assertEqual(sorted(set(self.nodes) & set(base)), [])
        for name in self.nodes:
            self.assertTrue(name.startswith("MaaNikki_Android"), name)


if __name__ == "__main__":
    unittest.main()

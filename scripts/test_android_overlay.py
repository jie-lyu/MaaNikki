"""Android development interface, home and read-only check task: python scripts/test_android_overlay.py

build/android/interface-overlay.json applied by scripts/android/interface.py (upstream's interface.json with its
imports expanded and its tasks limited to the desktop controllers; the Android preset), scripts/android/dev_home.py,
the nine MaaNikki_Android_* entries in resource_android/ and the read-only check's agent code (agent/android/check.py).
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI: no maa/bin (an imported test set it)

import interface as android_interface  # noqa: E402

ANDROID = "nikki_android"
PUBLIC_ENTRIES = {"MaaNikki_Android_Check", "MaaNikki_Android_Mailbox", "MaaNikki_Android_MonthlyPass",
                  "MaaNikki_Android_Zhaoxi", "MaaNikki_Android_Xinghai", "MaaNikki_Android_RedeemCodes",
                  "MaaNikki_Android_Dig", "MaaNikki_Android_WeeklyFreeGifts", "MaaNikki_Android_Realm",
                  "MaaNikki_Android_Crown", "MaaNikki_Android_MonthlyExchange",
                  "MaaNikki_Android_Crystals"}


def android_layer_present(test) -> bool:
    """resource_android/ is required in a checkout; the release source archive does not list it (plan risk 13)."""
    if (ROOT / "resource_android").is_dir():
        return True
    test.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
    return False


def offered(task: dict, controller: str) -> bool:
    """Whether the client offers ``task`` under ``controller`` (client/src/stores/helpers.ts: no controller field means
    every controller)."""
    allowed = task.get("controller")
    return not allowed or controller in allowed


def upstream_tasks(root: Path = ROOT) -> list[dict]:
    """Every task of upstream's interface.json and its imports, read straight from the files (as JSONC, like the
    client)."""
    interface = android_interface.read_json(root / "interface.json")
    tasks = list(interface.get("task", []))
    for name in interface.get("import", []):
        tasks.extend(android_interface.read_json(root / name).get("task", []))
    return tasks


class InterfaceTests(unittest.TestCase):
    def test_the_android_interface(self):
        watched = [ROOT / "interface.json", *(ROOT / name for name in json.loads(
            (ROOT / "interface.json").read_text(encoding="utf-8"))["import"])]
        before = {path: path.read_bytes() for path in watched}
        result = android_interface.android_interface()
        self.assertEqual({path: path.read_bytes() for path in watched}, before)  # read only
        self.assertNotIn("import", result)  # expanded: the client would append the unrestricted tasks again
        controllers = {c["name"]: c for c in result["controller"]}
        self.assertEqual(list(controllers), ["nikki_windows", "nikki_macos", ANDROID])
        android = controllers[ANDROID]
        self.assertEqual((android["type"], android["display_short_side"]), ("Adb", 720))
        self.assertEqual(android["attach_resource_path"], ["./resource_android"])
        self.assertEqual(android["adb"], {"input": "Maatouch", "screencap": "RawWithGzip"})
        repository = json.loads((ROOT / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(result["agent"], repository["agent"])  # upstream's agent command, unchanged
        tasks = [task for task in result["task"] if task["entry"] in PUBLIC_ENTRIES]
        self.assertEqual(len(tasks), 12)
        for task in tasks:
            with self.subTest(task=task["name"]):
                self.assertEqual(task["controller"], [ANDROID])
                self.assertIs(task["default_check"], False)
                self.assertTrue(task["label"].endswith("（预览）"))
                self.assertTrue(task["description"])
                # No desktop option reaches an Android task: only the overlay's own, each limited to nikki_android.
                overlay_options = android_interface.read_json(android_interface.ANDROID_OVERLAY).get("option", {})
                for name in task.get("option", []):
                    self.assertIn(name, overlay_options)
                    self.assertEqual(result["option"][name], overlay_options[name])
                    self.assertEqual(result["option"][name]["controller"], [ANDROID])
                self.assertNotIn("pipeline_override", task)
        # Upstream's own options are all still there, unchanged.
        upstream = android_interface.expand_imports(repository)
        for name, option in upstream.get("option", {}).items():
            self.assertEqual(result["option"][name], option)

    def test_overlay_options_are_android_only_and_never_clash(self):
        base = {"controller": [{"name": "nikki_windows"}], "task": [], "option": {"Up": {"cases": []}}}
        option = {"type": "switch", "controller": [ANDROID], "cases": [], "default_case": "No"}
        task = {"name": "t", "entry": "E", "controller": [ANDROID], "option": ["Own"]}
        good = {"controller": [{"name": ANDROID}], "task": [task], "option": {"Own": option}}
        merged = android_interface.apply_android_overlay(base, good)
        self.assertEqual(merged["option"], {"Up": {"cases": []}, "Own": option})
        for overlay in (
            {**good, "option": {"Up": option, "Own": option}},  # clashes with upstream's
            {**good, "option": {"Own": {**option, "controller": ["nikki_windows"]}}},
            {**good, "option": {"Own": {k: v for k, v in option.items() if k != "controller"}}},
            {**good, "task": [{**task, "option": ["Up"]}]},  # a desktop option on an Android task
            {**good, "task": [{**task, "option": ["Missing"]}]},
        ):
            with self.assertRaises(ValueError):
                android_interface.apply_android_overlay(base, overlay)

    def test_the_crystals_preview_is_its_own_task_with_no_option(self):
        # 「星光结晶（预览）」 (page lead 57, the orchestrator's decision 2 of 2026-12-10): selectable alone, off by
        # default, outside the preset (the next test pins the preset's list), no switch; its description says what the
        # user must know before ticking it.
        task = next(task for task in android_interface.android_interface()["task"] if task["name"] == "android_crystals")
        self.assertEqual((task["label"], task["entry"], task["controller"], task["default_check"]),
                         ("星光结晶（预览）", "MaaNikki_Android_Crystals", [ANDROID], False))
        self.assertNotIn("option", task)
        for words in ("预览", "不在「安卓全套日常」预设里", "今天已经收完", "当天第一次", "最多 3 次", "只走 2 号和 3 号路线",
                      "不收", "角色停在无界枢纽", "还没有在设备上连着跑完过", "logs/android/on_error/", "不要用「导出日志」"):
            self.assertIn(words, task["description"])

    def test_both_photo_switches_warn_about_the_freeze(self):
        # Risk 735: the shutter sometimes freezes the game on BlueStacks; both switches say so, word for word, in the
        # synthesised interface the client and the runner load.
        warning = "注意：在 BlueStacks 模拟器上，按快门后游戏画面有时会卡住不动，只能重启游戏；建议只在你能看着的时候打开。"
        options = android_interface.android_interface()["option"]
        for name in ("AndroidZhaoxiPhoto", "AndroidXinghaiPhoto"):
            with self.subTest(option=name):
                self.assertTrue(options[name]["description"].endswith(warning))
                self.assertEqual(options[name]["description"].count(warning), 1)

    def test_the_android_preset_lists_only_android_tasks(self):
        result = android_interface.android_interface()
        upstream = android_interface.expand_imports(json.loads((ROOT / "interface.json").read_text(encoding="utf-8")))
        self.assertEqual(result["preset"][:len(upstream.get("preset", []))], upstream.get("preset", []))  # unchanged
        tasks = {task["name"]: task for task in result["task"]}
        android = [preset for preset in result["preset"] if preset["name"] == "AndroidDaily"]
        self.assertEqual(len(android), 1)
        self.assertNotIn(android[0]["label"], android_interface.RESERVED_PRESET_LABELS)
        # shown to desktop users of the synthesised interface too (plan risk 300): it says what it is for first
        self.assertTrue(android[0]["description"].startswith("仅用于安卓模拟器（ADB）实例"))
        names = [item["name"] for item in android[0]["task"]]
        self.assertEqual(names, ["android_dig", "android_realm", "android_zhaoxi", "android_xinghai", "android_monthly_pass",
                                 "android_mailbox", "android_redeem_codes", "android_weekly_free_gifts", "android_crown"])
        for item in android[0]["task"]:
            self.assertEqual(tasks[item["name"]]["controller"], [ANDROID])
            self.assertNotIn("option", item)  # every switch keeps its default (off)

    def test_overlay_presets_are_android_only(self):
        base = {"controller": [{"name": "nikki_windows"}], "task": [{"name": "up", "entry": "U"}],
                "preset": [{"name": "Daily", "label": "全套日常", "task": [{"name": "up"}]}]}
        option = {"type": "switch", "controller": [ANDROID], "cases": [], "default_case": "No"}
        task = {"name": "t", "entry": "E", "controller": [ANDROID], "option": ["Own"]}
        preset = {"name": "AndroidDaily", "label": "安卓日常", "task": [{"name": "t", "option": {"Own": "No"}}]}
        good = {"controller": [{"name": ANDROID}], "task": [task], "option": {"Own": option}, "preset": [preset]}
        merged = android_interface.apply_android_overlay(base, good)
        self.assertEqual(merged["preset"], [*base["preset"], preset])
        for bad in (
            {**preset, "name": "Daily"},  # an upstream preset's name
            {**preset, "label": "全套日常"},  # an upstream preset's label
            {**preset, "label": "日常"},  # a label the client's upgrades look for
            {**preset, "name": ""},
            {**preset, "task": []},
            {**preset, "task": [{"name": "up"}]},  # a desktop task
            {**preset, "task": [{"name": "missing"}]},
            {**preset, "task": [{"name": "t", "option": {"Other": "Yes"}}]},  # an option the task does not list
        ):
            with self.subTest(preset=bad), self.assertRaises(ValueError):
                android_interface.apply_android_overlay(base, {**good, "preset": [bad]})
        with self.assertRaises(ValueError):  # two overlay presets with one name
            android_interface.apply_android_overlay(base, {**good, "preset": [preset, {**preset, "label": "x"}]})

    def test_no_upstream_task_is_offered_under_the_android_controller(self):
        self.check_no_upstream_task_offered(android_interface.android_interface(), upstream_tasks())

    def test_a_comment_and_an_empty_controller_in_an_import_keep_the_android_tasks_alone(self):
        # Codex P3 narrow review 7: a valid comment, and controller: [] on an upstream task, in an import.
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            interface = json.loads((ROOT / "interface.json").read_text(encoding="utf-8"))
            shutil.copy(ROOT / "interface.json", root / "interface.json")
            for name in interface["import"]:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / name, root / name)
            target = next(name for name in interface["import"]
                          if any("controller" not in task for task in json.loads(
                              (ROOT / name).read_text(encoding="utf-8")).get("task", [])))
            data = json.loads((root / target).read_text(encoding="utf-8"))
            next(task for task in data["task"] if "controller" not in task)["controller"] = []
            (root / target).write_text("// an upstream comment\n" + json.dumps(data, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
            overlay = android_interface.read_json(ROOT / "build/android/interface-overlay.json")
            result = android_interface.synthesise(android_interface.read_json(root / "interface.json"), overlay, root)
            upstream = upstream_tasks(root)
            self.assertIn([], [task.get("controller") for task in upstream])
            self.check_no_upstream_task_offered(result, upstream)

    def check_no_upstream_task_offered(self, result, upstream):
        self.assertGreater(sum(not task.get("controller") for task in upstream), 0)  # what the synthesis restricts
        android_tasks = [task for task in result["task"] if offered(task, ANDROID)]
        self.assertEqual({task["entry"] for task in android_tasks}, PUBLIC_ENTRIES)
        self.assertEqual(len(android_tasks), 12)
        for task in result["task"]:
            with self.subTest(task=task["name"]):
                self.assertIn("controller", task)
                if task["entry"] in PUBLIC_ENTRIES:  # the nine Android tasks only under nikki_android
                    self.assertFalse(offered(task, "nikki_windows") or offered(task, "nikki_macos"))
        # Every upstream task is still there, in order, with its own fields; only a missing controller was added.
        synthesised = [task for task in result["task"] if task["entry"] not in PUBLIC_ENTRIES]
        self.assertEqual(len(synthesised), len(upstream))
        for original, task in zip(upstream, synthesised):
            expected = {**original, "controller": original.get("controller") or ["nikki_windows", "nikki_macos"]}
            self.assertEqual(task, expected)
        for pretask in result.get("pretask", []):
            self.assertNotIn(ANDROID, pretask["controller"])

    def test_the_expansion_merges_imports_as_the_client_does(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "a.json": {"task": [{"name": "t1", "entry": "E1"}], "option": {"O": {"v": 1}, "P": {"v": 1}},
                           "global_option": ["O", "P"], "group": [{"name": "g", "label": "first"}],
                           "pretask": {"name": "p1", "entry": "S"}, "preset": [{"name": "s1"}],
                           "setting": [{"name": "x"}]},
                "b.json": {"task": [{"name": "t2", "entry": "E2", "controller": ["nikki_windows"]}],
                           "option": {"P": {"v": 2}}, "global_option": ["P", "Q"],
                           "group": [{"name": "g", "label": "second"}, {"name": "h"}],
                           "pretask": [{"name": "p2", "entry": "S2", "controller": ["nikki_macos"]}]},
            }
            for name, data in files.items():
                (root / name).write_text(json.dumps(data), encoding="utf-8")
            base = {"controller": [{"name": "nikki_windows"}], "task": [{"name": "t0", "entry": "E0"}],
                    "global_option": ["Z"], "import": ["a.json", "b.json"]}
            expanded = android_interface.expand_imports(base, root)
            self.assertEqual([task["name"] for task in expanded["task"]], ["t0", "t1", "t2"])
            self.assertEqual(expanded["option"], {"O": {"v": 1}, "P": {"v": 2}})  # the later import wins
            self.assertEqual(expanded["global_option"], ["Z", "O", "P", "Q"])
            self.assertEqual(expanded["group"], [{"name": "g", "label": "first"}, {"name": "h"}])  # first one kept
            self.assertEqual([item["name"] for item in expanded["pretask"]], ["p1", "p2"])
            self.assertEqual((expanded["preset"], expanded["setting"]), ([{"name": "s1"}], [{"name": "x"}]))
            self.assertNotIn("import", expanded)
            self.assertIn("import", base)  # the input is not changed
            restricted = android_interface.restrict_upstream_tasks(expanded)
            self.assertEqual([task["controller"] for task in restricted["task"]],
                             [["nikki_windows", "nikki_macos"]] * 2 + [["nikki_windows"]])
            self.assertEqual([item["controller"] for item in restricted["pretask"]],
                             [["nikki_windows", "nikki_macos"], ["nikki_macos"]])

    def test_an_empty_controller_list_is_restricted_too(self):
        # The client treats controller: [] as unrestricted (helpers.ts isNameAllowed), so it would show under Android.
        interface = {"task": [{"name": "a", "entry": "A", "controller": []}, {"name": "b", "entry": "B"},
                              {"name": "c", "entry": "C", "controller": ["nikki_windows"]}],
                     "pretask": [{"name": "p", "entry": "P", "controller": []}, {"name": "q", "entry": "Q"}]}
        restricted = android_interface.restrict_upstream_tasks(interface)
        self.assertEqual([task["controller"] for task in restricted["task"]],
                         [["nikki_windows", "nikki_macos"]] * 2 + [["nikki_windows"]])
        self.assertEqual([item["controller"] for item in restricted["pretask"]], [["nikki_windows", "nikki_macos"]] * 2)
        single = android_interface.restrict_upstream_tasks({"pretask": {"name": "p", "entry": "P", "controller": []}})
        self.assertEqual(single["pretask"], [{"name": "p", "entry": "P", "controller": ["nikki_windows", "nikki_macos"]}])
        overlay = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
        result = android_interface.apply_android_overlay({**restricted, "controller": []}, overlay)
        self.assertFalse([task for task in result["task"] if offered(task, ANDROID) and task["entry"] not in PUBLIC_ENTRIES])
        self.assertFalse([item for item in result["pretask"] if offered(item, ANDROID)])

    def test_imports_are_read_as_jsonc_like_the_client(self):
        text = """// a comment
{
  /* block */ "task": [
    {"name": "t", "entry": "E", "label": "a // not a comment, \\" /* still a string */",},  // trailing comma
  ],
  "option": {"O": {"v": "x,]"},},
}
"""
        self.assertEqual(json.loads(android_interface.strip_jsonc(text)),
                         {"task": [{"name": "t", "entry": "E", "label": "a // not a comment, \" /* still a string */"}],
                          "option": {"O": {"v": "x,]"}}})
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.json").write_text(text, encoding="utf-8")
            expanded = android_interface.expand_imports({"controller": [], "import": ["a.json"]}, Path(tmp))
        self.assertEqual([task["entry"] for task in expanded["task"]], ["E"])
        for bad in ('{"a": 1 /* open', '{"a": }', '{,}', '[,]', '[1,,]', '{"a": 1,,}', '[ /* c */ , ]'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                json.loads(android_interface.strip_jsonc(bad))

    def test_the_output_never_aliases_an_input(self):
        import contextlib
        import io
        repository = json.loads((ROOT / "interface.json").read_text(encoding="utf-8"))
        watched = [ROOT / "interface.json", ROOT / repository["import"][0], ROOT / "build/android/interface-overlay.json"]
        before = {path: path.read_bytes() for path in watched}
        with tempfile.TemporaryDirectory() as tmp:
            outs = [ROOT / "interface.json", ROOT / repository["import"][0], ROOT / "tasks" / ".." / "interface.json",
                    ROOT / "build/android/interface-overlay.json", Path(os.path.relpath(ROOT / "interface.json"))]
            if os.name != "nt":  # creating a link needs a privilege on Windows
                link = Path(tmp) / "link.json"
                link.symlink_to(ROOT / "interface.json")
                outs.append(link)
            for out in outs:
                with self.subTest(out=str(out)), contextlib.redirect_stderr(io.StringIO()), \
                        patch.object(Path, "write_text", side_effect=AssertionError("written")):
                    self.assertEqual(android_interface.main(["--out", str(out)]), 2)
        self.assertEqual({path: path.read_bytes() for path in watched}, before)

    def test_the_overlay_cannot_shadow_or_widen(self):
        interface = android_interface.restrict_upstream_tasks(android_interface.expand_imports(
            json.loads((ROOT / "interface.json").read_text(encoding="utf-8"))))
        overlay = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
        android_interface.apply_android_overlay(interface, overlay)
        for change in ("controller", "task", "open task", "wider task"):
            bad = copy.deepcopy(overlay)
            if change == "controller":
                bad["controller"][0]["name"] = "nikki_macos"
            elif change == "task":
                bad["task"][0]["name"] = interface["task"][0]["name"]
            elif change == "open task":
                del bad["task"][0]["controller"]
            else:
                bad["task"][0]["controller"] = [ANDROID, "nikki_macos"]
            with self.subTest(change=change), self.assertRaises(ValueError):
                android_interface.apply_android_overlay(interface, bad)

    def test_the_same_inputs_give_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "interface.json"
            self.assertEqual(android_interface.main(["--out", str(out)]), 0)
            first = out.read_bytes()
            self.assertEqual(android_interface.main(["--out", str(out)]), 0)
            self.assertEqual(out.read_bytes(), first)
            self.assertEqual(first.decode("utf-8"), android_interface.render(android_interface.android_interface()))

    def test_the_repository_interface_has_nothing_android(self):
        text = (ROOT / "interface.json").read_text(encoding="utf-8")
        for word in ("nikki_android", "MaaNikki_Android", "resource_android", '"Adb"'):
            self.assertNotIn(word, text)
        for task in upstream_tasks():
            self.assertNotIn("MaaNikki_Android", task["entry"])

    def test_the_check_entry_calls_the_registered_check_action(self):
        if not android_layer_present(self):
            return
        from android.check_action import CHECK_ACTION
        nodes = json.loads((ROOT / "resource_android/pipeline/android_entries.json").read_text(encoding="utf-8"))
        self.assertEqual(nodes["MaaNikki_Android_Check"]["custom_action"], CHECK_ACTION)
        self.assertEqual(CHECK_ACTION, "nikki.android.check")
        self.assertFalse((ROOT / "resource_android/pipeline/android_check.json").exists())  # the old entry is gone


@unittest.skipUnless(sys.platform == "darwin", "the Android development home is for macOS hosts")
class DevHomeTests(unittest.TestCase):
    def test_the_home_links_the_repository_and_writes_the_interface(self):
        import dev_home as android_dev_home
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            venv, runtime, home = tmp / "venv", tmp / "runtime", tmp / "home"
            (venv / "bin").mkdir(parents=True)
            (venv / "bin" / "python3").write_text("")
            runtime.mkdir()
            for name in ("libMaaFramework.dylib", "libMaaAdbControlUnit.dylib"):
                (runtime / name).write_text("")
            helper = venv / "lib/python3.12/site-packages/MaaAgentBinary" / android_dev_home.MAATOUCH
            helper.parent.mkdir(parents=True)
            helper.write_text("")
            for _ in range(2):  # building again over its own home is fine
                with patch("builtins.print"):
                    self.assertEqual(android_dev_home.main(["--home", str(home), "--python", str(venv),
                                                            "--runtime", str(runtime)]), 0)
            self.assertEqual((home / "resource_android").resolve(), (ROOT / "resource_android").resolve())
            self.assertEqual((home / "maafw/libMaaFramework.dylib").resolve(), (runtime / "libMaaFramework.dylib").resolve())
            # Where the client points MaaFramework for the Maatouch helper (maa_core.rs: <maafw>/MaaAgentBinary).
            self.assertTrue((home / "maafw/MaaAgentBinary" / android_dev_home.MAATOUCH).is_file())
            written = json.loads((home / "interface.json").read_text(encoding="utf-8"))
            self.assertEqual(written, android_interface.android_interface())
            (tmp / "other").mkdir()
            (tmp / "other" / "file").write_text("")
            with self.assertRaises(SystemExit):  # never writes into a directory it did not create
                android_dev_home.main(["--home", str(tmp / "other"), "--python", str(venv), "--runtime", str(runtime)])

    def test_a_runtime_inside_the_home_is_refused_and_another_home_is_a_source(self):
        import dev_home as android_dev_home
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            venv, runtime = tmp / "venv", tmp / "runtime"
            (venv / "bin").mkdir(parents=True)
            (venv / "bin/python3").write_text("")
            runtime.mkdir()
            for name in ("libMaaFramework.dylib", "libMaaAdbControlUnit.dylib"):
                (runtime / name).write_text("")
            helper = venv / "lib/python3.12/site-packages/MaaAgentBinary" / android_dev_home.MAATOUCH
            helper.parent.mkdir(parents=True)
            helper.write_text("")

            def build(home, source):
                with patch("builtins.print"):
                    return android_dev_home.main(["--home", str(home), "--python", str(venv),
                                                  "--runtime", str(source)])
            first = tmp / "first"
            self.assertEqual(build(first, runtime), 0)
            for source in (first / "maafw", first):
                with self.subTest(source=source.name), self.assertRaises(SystemExit):
                    build(first, source)
            self.assertTrue((first / "maafw/libMaaFramework.dylib").resolve().is_file())  # left working
            self.assertTrue((first / "maafw/MaaAgentBinary" / android_dev_home.MAATOUCH).is_file())
            second = tmp / "second"
            self.assertEqual(build(second, first / "maafw"), 0)
            self.assertEqual(build(first, second / "maafw"), 0)  # and back again: no links pointing at each other
            (runtime / ".DS_Store").write_text("")
            (first / "maafw/.DS_Store").write_text("")
            self.assertEqual(build(first, runtime), 0)  # Finder metadata on both sides
            (runtime / "libExtra.dylib").write_text("")
            (first / "maafw/libExtra.dylib").write_text("")  # a regular file where a new link would go
            with self.assertRaises(SystemExit):
                build(first, runtime)
            (runtime / "libExtra.dylib").unlink()
            (first / "maafw/libExtra.dylib").unlink()
            for home in (first, second):
                for name in ("libMaaFramework.dylib", "libMaaAdbControlUnit.dylib"):
                    self.assertEqual((home / "maafw" / name).resolve(), (runtime / name).resolve())
                self.assertTrue((home / "maafw/MaaAgentBinary" / android_dev_home.MAATOUCH).is_file())

    def test_a_home_without_the_maatouch_helper_is_refused(self):
        import dev_home as android_dev_home
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "venv/bin").mkdir(parents=True)
            (tmp / "venv/bin/python3").write_text("")
            (tmp / "runtime").mkdir()
            for name in ("libMaaFramework.dylib", "libMaaAdbControlUnit.dylib"):
                (tmp / "runtime" / name).write_text("")
            with self.assertRaises(SystemExit):
                android_dev_home.main(["--home", str(tmp / "home"), "--python", str(tmp / "venv"),
                                       "--runtime", str(tmp / "runtime")])
            self.assertFalse((tmp / "home").exists())

    def test_a_runtime_without_the_adb_unit_is_refused(self):
        import dev_home as android_dev_home
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "venv/bin").mkdir(parents=True)
            (tmp / "venv/bin/python3").write_text("")
            (tmp / "runtime").mkdir()
            (tmp / "runtime/libMaaFramework.dylib").write_text("")
            with self.assertRaises(SystemExit):
                android_dev_home.main(["--home", str(tmp / "home"), "--python", str(tmp / "venv"),
                                       "--runtime", str(tmp / "runtime")])


class CheckTaskTests(unittest.TestCase):
    def test_the_check_reports_the_screen_and_sends_nothing(self):
        import numpy as np
        from android import check
        from android_test_support.screens import Scripted
        cases = {"hud": (Scripted(duck=True), "当前画面：大世界"),
                 "page": (Scripted(arrow=True), "当前画面：页面（设置）"),
                 "quit": (Scripted(quit=True, cancel=True, duck=True), "当前画面：退出确认框"),
                 "unknown": (Scripted(duck=True, arrow=True), "当前画面：认不出的画面")}
        for name, (recognize, first_line) in cases.items():
            with self.subTest(name=name):
                frame = np.zeros((720, 1280, 3), np.uint8)
                runtime = SimpleNamespace(capture=Mock(return_value=frame), log=Mock(),
                                          _recognizer_on=Mock(return_value=recognize), action=Mock(), key=Mock(),
                                          _device_focus_now=Mock(return_value=True),
                                          _frame_still_valid=Mock(return_value=True))
                self.assertTrue(check.check(runtime))
                text = runtime.log.call_args.args[0]
                self.assertEqual(text.splitlines()[0].split("——")[0], first_line)
                self.assertEqual(len(text.splitlines()), 1 + 8)  # one line per named action
                # The display never shows a page's OCR'd title (review d2-mailstart-r3, 1); the message log keeps it.
                shown = runtime.log.call_args.kwargs["ui_text"]
                self.assertEqual(shown.splitlines()[0].split("——")[0], first_line.replace("（设置）", ""))
                self.assertNotIn("设置", shown.splitlines()[0])
                runtime._recognizer_on.assert_called_once_with(frame)
                runtime.action.assert_not_called()
                runtime.key.assert_not_called()
        self.assertIn("· 打开美鸭梨菜单：会点 [70, 58]", check.describe(*self._plans(Scripted(duck=True))))

    @staticmethod
    def _plans(recognize):
        from android import actions
        screen = actions.read_screen(recognize)
        plans = {}
        for action in actions.ACTIONS:
            try:
                plans[action] = actions.plan_tap(action, screen, recognize)
            except actions.ScreenUnrecognised as error:
                plans[action] = str(error)
        return screen, plans

    def test_a_focus_loss_while_deciding_is_never_reported(self):
        import numpy as np
        from android import check
        from android_test_support.screens import Scripted
        frames = [np.zeros((720, 1280, 3), np.uint8) for _ in range(3)]
        for valid, expected in (([False, True], True), ([False, False, False], False)):
            with self.subTest(valid=valid):
                runtime = SimpleNamespace(capture=Mock(side_effect=list(frames)), log=Mock(),
                                          _recognizer_on=Mock(return_value=Scripted(duck=True)),
                                          _device_focus_now=Mock(return_value=True),
                                          _frame_still_valid=Mock(side_effect=valid))
                self.assertIs(check.check(runtime), expected)
                self.assertEqual(runtime.capture.call_count, len(valid))
                text = runtime.log.call_args.args[0]
                self.assertEqual(text.startswith("当前画面：大世界"), expected)  # only a decision that held
        runtime = SimpleNamespace(capture=Mock(side_effect=list(frames)), log=Mock(),
                                  _recognizer_on=Mock(return_value=Scripted(duck=True)),
                                  _device_focus_now=Mock(side_effect=[False, True]),
                                  _frame_still_valid=Mock(return_value=True))
        self.assertTrue(check.check(runtime))
        self.assertEqual(runtime.capture.call_count, 2)

    def test_no_frame_means_no_report(self):
        from android import check
        runtime = SimpleNamespace(capture=Mock(return_value=None), log=Mock(), _recognizer_on=Mock())
        self.assertFalse(check.check(runtime))
        runtime.log.assert_not_called()


if __name__ == "__main__":
    unittest.main()

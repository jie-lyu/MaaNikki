"""Android 美鸭梨挖掘 flow (agent/android/dig.py) offline: the page readings (classify, view), the entry, the resource nodes
and the real MaaFramework nodes (subprocess).
python/python.exe -B scripts/test_android_dig_page.py

Split by test class from test_android_dig.py (refactor lead 124); the frame positions, the scripted games and
the play helpers these files share are in android_test_support/dig_game.py.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import dig, pages  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.overlay import overlay_task  # noqa: E402
from android_test_support.dig_game import (BACK, CAPTION, CAPTION_FULL, COUNT, FINISHED, HARVEST_TAP,  # noqa: E402
                                           MISS, RUNNING, TIMERS, WAY, Game, patched, result, row,
                                           runtime)


class ClassifyTests(unittest.TestCase):
    def test_countdowns_and_the_harvest_aim(self):
        self.assertEqual(dig.countdowns(result([row(*item) for item in TIMERS])), [69052] * 4)
        self.assertEqual(dig.countdowns(MISS), [])
        self.assertIsNone(dig.countdowns(result([row("19:10:52", [1159, 120, 76, 21])])))  # above slot 1
        self.assertIsNone(dig.countdowns(result([row("19:10", TIMERS[0][1])])))
        self.assertEqual(dig.clock(69052), "19:10:52")
        self.assertEqual(dig.clock(59), "0:00:59")
        point, around = dig.harvest_aim(CAPTION[1])
        self.assertEqual(point, HARVEST_TAP)
        self.assertEqual(around, [1164, 601, 85, 93])
        self.assertEqual(dig.harvest_aim(CAPTION_FULL[1])[0], [1197, 636])
        self.assertTrue(dig.own_row("键收获", CAPTION_FULL[1], CAPTION[1]))
        self.assertTrue(dig.own_row("一键 收获", CAPTION_FULL[1], CAPTION[1]))
        self.assertFalse(dig.own_row("键收获 消耗", CAPTION_FULL[1], CAPTION[1]))
        self.assertFalse(dig.own_row("键收获", [1150, 661, 83, 35], CAPTION[1]))
        self.assertIsNone(dig.harvest_button(result([row(*CAPTION), row(*CAPTION_FULL)])))

    def test_classify(self):
        caption, timers = result([row(*CAPTION)]), result([row(*item) for item in TIMERS])
        full = result([row(*CAPTION_FULL)])
        self.assertEqual(dig.classify((4, 4), MISS, timers, MISS, (1,)), ("running", 69052, None))
        self.assertEqual(dig.classify((4, 4), full, MISS, caption, (1,)), ("harvest", None, tuple(CAPTION[1])))
        self.assertEqual(dig.classify((0, 4), MISS, MISS, MISS, ()), ("empty", None, None))
        for args in (((4, 4), full, timers, caption, ()), ((4, 4), MISS, timers, caption, ()),
                     ((0, 4), MISS, timers, MISS, ()), ((4, 4), MISS, MISS, MISS, ()), (None, MISS, timers, MISS, ()),
                     ((2, 3), MISS, timers, MISS, ())):
            self.assertEqual(dig.classify(*args)[0], "unknown", args)

    def test_the_caption_in_its_place_is_no_evidence_of_another_screen(self):
        game = Game(**FINISHED)
        _screen, _frame, recognize = game.snapshot("dig")
        self.assertFalse(dig.evidence(recognize, caption=True))
        self.assertTrue(dig.evidence(recognize))  # only while the page is being opened
        self.assertFalse(dig.harvest_choice(recognize))
        _screen, _frame, recognize = game.snapshot("dig", harvest=("确认收获",))
        self.assertTrue(dig.evidence(recognize, caption=True))
        self.assertTrue(dig.harvest_choice(recognize))
        _screen, _frame, recognize = game.snapshot("dig", button=None, harvest=("一键收获",))
        self.assertTrue(dig.evidence(recognize, caption=True))
        self.assertTrue(dig.harvest_choice(lambda node, override=None: None))  # a check that could not run

    def test_the_product_node_matches_the_survey_target(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import probe  # noqa: E402
        if not (ROOT / "resource_android").is_dir():
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_dig.json").read_text(encoding="utf-8"))
        survey = probe.SURVEY_OCR[probe.DIG_HARVEST_ALL]
        self.assertEqual(probe.DIG_HARVEST_ALL, dig.HARVEST_ALL)
        self.assertEqual((nodes[dig.HARVEST_ALL]["roi"], nodes[dig.HARVEST_ALL]["expected"]),
                         (survey["roi"], survey["expected"]))
        self.assertEqual(dig.HARVEST_LABEL.pattern, survey["expected"])
        self.assertEqual(dig.HARVEST_FROM_LABEL, probe.HARVEST_ICON_FROM_LABEL)
        countdown = re.compile(nodes[dig.COUNTDOWN]["expected"])
        for text, hit in (("19:10:52", True), ("0:00:59", True), ("19:10", False), ("挖掘", False)):
            self.assertEqual(bool(countdown.search(text)), hit, text)


class ViewTests(unittest.TestCase):
    def test_counter_text(self):
        for text, expected in (("(0/4)", (0, 4)), ("（1／4）", (1, 4)), ("2/4", (2, 4)), ("( 0 / 4 )", (0, 4)),
                               ("5/4", None), ("0/0", None), ("挖掘队列", None), ("(0/4) 1", None)):
            recognize = lambda node, override=None, t=text: result([row(t, COUNT)])  # noqa: E731
            self.assertEqual(dig.read_count(recognize), expected, text)

    def test_the_title_must_be_exact(self):
        game = Game()
        _screen, frame, recognize = game.snapshot("dig")
        for title in ("美鸭梨", "美鸭梨挖掘 1", "挖掘"):
            screen = Screen("page", {"back": BACK}, title=title)
            self.assertIsNone(dig.read_view(screen, frame, recognize), title)


class EntryTests(unittest.TestCase):
    def rt(self):
        rt = SimpleNamespace(stopped=False, logs=[], ui=SimpleNamespace(find_menu_entry=Mock(return_value=False)),
                             main=Mock(return_value=True), diagnostic=Mock(),
                             context=SimpleNamespace(get_node_data=Mock(return_value={})))
        rt.log = lambda text, **kwargs: rt.logs.append(text)
        return rt

    def test_android_never_reads_targets_or_sends_statistics(self):
        # Through the task's action (nikki.android.dig -> dig.run, the old Gameplay.dig's Android branch).
        from collection import statistics
        from android import task_actions
        refuse = Mock(side_effect=AssertionError("statistics on Android"))
        for name, changes in (("empty", {}), ("running", RUNNING), ("busy", {"count": "(2/4)"})):
            with self.subTest(name):
                game = Game(**changes)
                rt = runtime(game)
                rt.ui = SimpleNamespace(find_menu_entry=refuse)
                rt.main, rt.context = refuse, SimpleNamespace(get_node_data=refuse)
                with patch.object(task_actions, "_runtime", return_value=rt), \
                        patch.object(statistics, "upload", refuse), \
                        patch.object(statistics, "sync_task_stats", refuse), \
                        patch.object(statistics, "is_task_stats_enabled", refuse), patched(game):
                    outcome = task_actions.DigAction.run.__wrapped__(None, None, None)
                self.assertEqual(outcome, name != "busy")
                self.assertEqual(game.touches, WAY)
        refuse.assert_not_called()

    def test_the_module_imports_no_statistics_and_names_no_spending_node(self):
        trees = [ast.parse((ROOT / f"agent/android/{name}.py").read_text(encoding="utf-8")) for name in ("dig", "reward_layer")]
        docstrings = {id(body[0].value) for tree in trees for node in ast.walk(tree)
                      if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and (body := node.body)
                      and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)}
        imported, names = set(), set()
        for node in (node for tree in trees for node in ast.walk(tree)):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                names.add(node.value)
        self.assertFalse({name for name in imported if "collection" in name or "statistics" in name}, imported)
        code = " ".join(names)  # identifiers and string constants, docstrings left out
        for name in ("observe_dig_targets", "_read_dig_target_names", "MaaNikki_Dig_Again", "MaaNikki_Dig_Gather",
                     "MaaNikki_Dig_GatherConfirm", "DigRepeat", "upload", "statistics", "get_node_data"):
            self.assertNotIn(name, code)


class ResourceTests(unittest.TestCase):
    def test_tier_note_nodes_and_words(self):
        task = overlay_task("MaaNikki_Android_Dig")
        self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
        self.assertTrue(task["label"].endswith("（预览）"))  # verified only after device runs
        note = task["description"]
        # The fact a user must not miss leads the note: no new dig unless the switch is on.
        self.assertTrue(note.startswith("美鸭梨挖掘默认从不开始新的挖掘；只有打开「收获后再次挖掘」才会点「再次挖掘」。"), note)
        # And what has never run is said plainly (CHOICE_FITTED: the task end to end, 再次挖掘 never).
        for words in ("没有可收获的挖掘", "「挖掘产出」", "点一次「确认收获」", "不上传挖掘统计", "还在挖就报告剩余时间",
                      "算未完成", "还没有用这个任务从头到尾跑过", "「再次挖掘」从没在安卓上点过"):
            self.assertIn(words, note)
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_dig.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), set(dig.NODES))
        words = re.compile(nodes[dig.DIG_WORDS]["expected"])
        for text in ("挖掘", "挖 掘", "挖掘！", "挖掘!", "挖掘。", "！挖掘", "再次挖掘", "！选择物资", "选择物资", "消耗", "小时",
                     "4小时", "加速", "立即完成", "确认收获", "一键收获", "开始挖掘", "领取", "一键领取"):
            self.assertTrue(words.search(text), text)
        for text in ("美鸭梨挖掘", "挖掘队列", "美鸭梨挖掘！", "美鸭梨", "(0/4)", "返回", "心愿原野", "采集物资：32/56"):
            self.assertFalse(words.search(text), text)
        self.assertEqual(nodes[dig.DIG_WORDS]["roi"], [0, 0, 1280, 720])  # labels read whole, on the full frame
        entry = re.compile(nodes[dig.MENU_DIG]["expected"])
        self.assertTrue(entry.search("美鸭梨挖掘"))
        self.assertFalse(entry.search("美鸭梨快跑") or entry.search("挖掘"))
        harvest = re.compile(nodes[dig.HARVEST_LIKE]["expected"])
        for text in ("确认收获", "一键收获", "可收获", "领取", "已完成", "再次挖掘"):
            self.assertTrue(harvest.search(text), text)
        # The shared list stays as it is: 挖掘 in it would refuse the menu entry 「美鸭梨挖掘」 itself.
        shared = re.compile(json.loads((ROOT / "resource_android/pipeline/android_mailbox.json")
                                       .read_text(encoding="utf-8"))[pages.FORBIDDEN]["expected"])
        for text in ("美鸭梨挖掘", "挖掘", "挖掘队列"):
            self.assertFalse(shared.search(text), text)


FRAMEWORK_CHECK = r"""
import json, sys
from pathlib import Path
from types import SimpleNamespace
import cv2
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import actions, dig, pages, touch_point

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of the saved frames (menu-p1, dig), put back where they were (1280x720).
menu_title, menu_row = crop("redeem_menu_title.png"), crop("menu_dig_row.jpg")
title, queue, controls, icon = crop("dig_title.png"), crop("dig_queue.jpg"), crop("dig_controls.jpg"), \
    crop("dig_material_icon.png")
# The queue column (x 1120-1280, y 70-710) of the 3.0.1 frames of 2026-12-05: digging (02:29), finished (01:05).
running, finished = crop("dig_column_running.jpg"), crop("dig_column_finished.jpg")

def compose(marks):
    frame = np.full((720, 1280, 3), (70, 62, 55), np.uint8)
    for image, x, y in marks:
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame

page = [(title, 0, 0), (queue, 1120, 70), (controls, 560, 100)]  # controls: the dial, 消耗, the hours, 挖掘
frames = {"menu": compose([(menu_title, 0, 0), (menu_row, 60, 280)]), "dig": compose(page),
          "dig slot 1 filled": compose(page + [(icon, 1159, 159)]),
          "dig running": compose([(title, 0, 0), (controls, 560, 100), (running, 1120, 70)]),
          "dig finished": compose([(title, 0, 0), (controls, 560, 100), (finished, 1120, 70)])}
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-dig-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

def gap(a, b):
    # How far apart two boxes are (0 when they touch or overlap): the larger of the x and y gaps.
    return max(b[0] - (a[0] + a[2]), a[0] - (b[0] + b[2]), b[1] - (a[1] + a[3]), a[1] - (b[1] + b[3]), 0)

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title}
        words = recognize(dig.DIG_WORDS)
        out["words"] = [[r.text, list(r.box)] for r in (words.filtered_results or [])] if actions._hit(words) else []
        targets = {"back": recognize(actions.BACK_ARROW), "entry": recognize(dig.MENU_DIG)}
        out["taps"] = {name: touch_point(list(r.box)) for name, r in targets.items() if actions._hit(r)}
        out["refused"] = {name: [dig.dig_word_near(recognize, list(r.box)), pages._forbidden_near(recognize, list(r.box))]
                          for name, r in targets.items() if actions._hit(r)}
        out["gaps"] = {name: min([gap(list(r.box), box) for _text, box in out["words"]] or [9999])
                       for name, r in targets.items() if actions._hit(r)}
        accept = dig.guarded(actions.BACK_ARROW, dig.dig_ready if screen.title == dig.DIG else None)
        out["back_accepted"] = bool(actions._hit(targets["back"]) and accept(image, recognize))
        out["entry_accepted"] = bool(actions._hit(targets["entry"]) and dig.guarded(dig.MENU_DIG)(image, recognize))
        view = dig.read_view(screen, image, recognize)
        out["view"] = view and [view.count, view.total, list(view.harvest), list(view.busy_slots), view.empty]
        out["queue"] = view and [view.kind, view.left, view.button and list(view.button)]
        out["harvest"] = [dig.harvest_point(screen, recognize), dig.harvest_guard(screen, recognize),
                          dig.harvest_ready(SimpleNamespace(), SimpleNamespace(valid=lambda rt: True))(screen, recognize),
                          dig.evidence(recognize, caption=True), dig.evidence(recognize)]
        out["slots"] = [round(dig._bright(image, centre), 3) for centre in dig.SLOTS]
        # Points next to the dig page's controls must be refused; the title row must not be.
        out["beside"] = {name: dig.dig_word_near(recognize, box) for name, box in
                         (("button", [835, 600, 1, 1]), ("select", [830, 455, 1, 1]), ("consume", [835, 500, 1, 1]),
                          ("title", [92, 25, 137, 33]), ("queue header", [1153, 88, 80, 19]))}
        results[current["name"]] = out
        return CustomAction.RunResult(success=True)

resource = Resource()
resource.use_cpu()
for bundle in (repo / "resource", repo / "resource_android"):
    assert resource.post_bundle(bundle).wait().succeeded, bundle
action = Judge()
assert resource.register_custom_action("judge", action)
controller = Frame()
assert controller.post_connection().wait().succeeded
tasker = Tasker()
assert tasker.bind(resource, controller)
entry = {"Judge": {"recognition": "DirectHit", "action": "Custom", "custom_action": "judge", "next": []}}
for name, frame in _selected(frames).items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=False))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the saved menu and dig
    frames (in a fresh interpreter, as in test_android_actions.py)."""

    # Each group is one child (scripts/android/framework_state.py), under the per-test limit on a slow CI runner.
    GROUPS = {"menu_and_page": ["menu", "dig", "dig slot 1 filled"], "queue": ["dig running", "dig finished"]}

    def run_group(self, group):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        return framework_state.run_group(self, ROOT, FRAMEWORK_CHECK, self.GROUPS, group)

    def test_group_menu_and_page(self):
        got = self.run_group("menu_and_page")
        if got is None:
            return
        outcome, state = got
        menu, page, filled = outcome["menu"], outcome["dig"], outcome["dig slot 1 filled"]
        # The menu: exactly 美鸭梨, the entry's label found where the saved frame shows it, nothing in the way.
        self.assertEqual((menu["kind"], menu["title"]), ("page", "美鸭梨"), state)
        self.assertLessEqual(max(abs(menu["taps"]["entry"][0] - 379), abs(menu["taps"]["entry"][1] - 359)), 6)
        self.assertEqual(menu["words"], [])
        self.assertEqual(menu["refused"], {"back": [None, None], "entry": [None, None]})
        self.assertTrue(menu["entry_accepted"] and menu["back_accepted"])
        self.assertIsNone(menu["view"])
        # The dig page: its own title, an empty queue on the saved frame, every slot plain.
        self.assertEqual((page["kind"], page["title"]), ("page", "美鸭梨挖掘"))
        self.assertEqual(page["view"], [0, 4, [], [], True])
        self.assertLessEqual(max(page["slots"]), .2)
        self.assertLessEqual(max(abs(page["taps"]["back"][0] - 56), abs(page["taps"]["back"][1] - 41)), 6)
        self.assertNotIn("entry", page["taps"])
        # The guard reads the page's controls as whole labels; the back arrow is far from all of them.
        texts = {text for text, _box in page["words"]}
        self.assertTrue({"挖掘", "消耗"} <= texts, texts)
        self.assertTrue(any("选择物资" in text for text in texts), texts)
        self.assertEqual(page["refused"], {"back": [None, None]})
        self.assertGreaterEqual(page["gaps"]["back"], 400)
        self.assertTrue(page["back_accepted"])
        beside = page["beside"]
        self.assertEqual(beside["button"], "挖掘")
        self.assertIn("选择物资", beside["select"])
        self.assertIsNotNone(beside["consume"])
        self.assertIsNone(beside["title"])
        self.assertIsNone(beside["queue header"])
        # A material icon in the first slot (the queue still reading 0/4): not empty.
        self.assertEqual(filled["view"][3], [1])
        self.assertFalse(filled["view"][4])
        self.assertEqual(page["queue"], ["empty", None, None])
        self.assertEqual(page["harvest"], [None, "检查不了要点的地方附近有没有危险按钮", False, False, False])

    def test_group_queue(self):
        got = self.run_group("queue")
        if got is None:
            return
        outcome, _state = got
        # The 3.0.1 queue still digging: four times left under the slots, the longest 19:10:52; no harvest anywhere.
        digging, done = outcome["dig running"], outcome["dig finished"]
        self.assertEqual(digging["view"][:3], [4, 4, []])
        self.assertEqual(digging["queue"], ["running", 19 * 3600 + 10 * 60 + 52, None])
        self.assertEqual(digging["harvest"][0], None)
        self.assertFalse(digging["harvest"][2])
        # The finished queue: the caption once, the icon's point within a few px of (1197,636), nothing near it.
        kind, left, button = done["queue"]
        self.assertEqual((kind, left), ("harvest", None))
        point, guard, ready, evidence, strict = done["harvest"]
        self.assertLessEqual(max(abs(point[0] - 1197), abs(point[1] - 636)), 4, point)
        self.assertIsNone(guard)
        self.assertTrue(ready)
        self.assertFalse(evidence)  # while opening: the caption is the page's own, not evidence of a layer or a modal
        self.assertTrue(strict)  # between two reads and on the way back it counts
        self.assertEqual(done["refused"], {"back": [None, None]})


class GroupTests(unittest.TestCase):
    """Without the framework: every frame group of FrameworkTests has its test, and only one."""

    def test_every_group_runs_once(self):
        names = [name[len("test_group_"):] for name in vars(FrameworkTests) if name.startswith("test_group_")]
        self.assertEqual(sorted(names), sorted(FrameworkTests.GROUPS))
        listed = [frame for frames in FrameworkTests.GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))


if __name__ == "__main__":
    unittest.main()

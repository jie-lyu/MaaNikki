"""Android weekly free gifts on the real framework, frame groups 3-4 and game 3.0's shop:
python scripts/test_android_weekly_framework_2.py

Groups 3-4 of the weekly child script (the script, its frame groups and the checks every frame has are in
android_test_support/weekly_framework.py; groups 1-2 run in test_android_weekly_framework.py), and game 3.0's loading screen, dimmed HUD and column strokes (its own small child); split over two
files so that neither file comes near the per-file limit on a slow CI runner.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))  # framework_state (as the first file)

from android import shop  # noqa: E402
from android_test_support.weekly_framework import check_every_frame, run  # noqa: E402

FRAMEWORK_CHECK_30 = r"""
import json, sys
from pathlib import Path
import cv2
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import actions, pages, shop

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of device session 2's frames (game 3.0, 2026-12-01): the shop's top-left with the whole left column
# (x 0-200, y 0-650), the loading picture (x 260-1280, y 0-655, the menu panel's UID place blacked out) and the HUD's
# top strip ~0.6 s after the 商城 shortcut tap (dimmed), each on a black frame.
def compose(image, x, y):
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame

frames = {"shop": compose(crop("shop_column_30.png"), 0, 0), "loading": compose(crop("shop_loading_30.jpg"), 260, 0),
          "dimmed": compose(crop("hud_dimmed_top_30.jpg"), 0, 0)}
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-weekly-test-30"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title, "view": shop.shop_view(screen, image, recognize),
               "nothing": pages.nothing_recognised(screen, recognize), "fading": pages.fading(screen, recognize),
               "duck": actions._hit(recognize(actions.HUD_DUCK))}
        if screen.kind == "page":
            texts = shop.column_texts(recognize)
            labels = [box for text, box in texts if shop.rail_label(text, box)]
            out["texts"], out["labels"] = len(texts), [box[1] for box in labels]
            out["exact"], out["column_state"] = pages.is_exactly(screen, "商城"), shop.column_state(image, recognize)
            # The same column with its labels unread: no rail evidence, no gap.
            out["gaps_unread"] = shop.column_gaps(image, [(t, b) for t, b in texts if not shop.rail_label(t, b)])
            out["gaps"] = shop.column_gaps(image, texts)
            choice = shop.choose_column_swipe(image, recognize)
            out["choice"] = choice and [list(point) for point in choice]
            if choice:
                out["clear"] = shop.column_points_clear(image, recognize, *choice)
                out["guard"] = [pages._forbidden_near(recognize, [*point, 1, 1]) for point in choice]
            out["on_labels"] = [shop.gap_clear(image, (shop.COLUMN_X, y + h // 2), texts) for _x, y, _w, h in labels]
            out["on_dots"] = [shop.gap_clear(image, (133, y - 2), texts) for _x, y, _w, _h in labels if y > 150]
            out["on_divider"] = [shop.gap_clear(image, (142, y), texts) for y in (185, 269, 360, 452, 541)]
            out["passing"] = [y for y in range(95, 660) if shop.gap_clear(image, (shop.COLUMN_X, y), texts)]
            out["selected_look"] = shop.tab_look(image, [6, 111, 102, 27])  # 周年盛惠, the selected tab
            out["unselected_looks"] = [shop.tab_look(image, box) for box in labels if box[1] > 150]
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
for name, frame in frames.items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=False))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """Groups 3-4: two full rows of cards, where no stroke with both ends blank fits (device run 2, the client run)."""

    def test_group_two_rows(self):
        got = run(self, "two_rows")
        if got is None:
            return
        outcome, state = got
        check_every_frame(self, outcome, state)
        begin, end, refused = outcome["two full rows"]["swipe"]
        self.assertEqual(refused, [None, None])
        self.assertTrue(500 <= begin[0] <= 1230 and begin[1] >= 575 + shop.BLANK_HALF, begin)
        self.assertLess(end[1], 575)  # on a card: the fallback

    def test_group_two_rows_lower(self):
        got = run(self, "two_rows_lower")
        if got is None:
            return
        outcome, state = got
        check_every_frame(self, outcome, state)
        begin, end, refused = outcome["two full rows lower"]["swipe"]
        self.assertEqual(refused, [None, None])
        self.assertTrue(500 <= begin[0] <= 1230 and begin[1] >= 615 + shop.BLANK_HALF, begin)
        self.assertIn(begin[1], shop.SWIPE_LOW_BEGIN_YS)


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class Framework30Tests(unittest.TestCase):
    """The real nodes and OCR on UID-free crops of game 3.0's device session 2 (in a fresh interpreter)."""

    def test_the_loading_screen_the_dimmed_hud_and_the_column_strokes(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        completed = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                    FRAMEWORK_CHECK_30 + framework_state.CHILD, str(ROOT)],
                                   capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                   cwd=tempfile.gettempdir())
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        outcome = json.loads(completed.stdout.strip().splitlines()[-1])
        state = framework_state.describe(completed.stderr)
        loading, dimmed, page = outcome["loading"], outcome["dimmed"], outcome["shop"]
        # The loading picture: nothing at all recognised, so only waited through (LOADING_WAIT), never decided on.
        self.assertEqual((loading["kind"], loading["view"], loading["nothing"]), ("unknown", "pending", True),
                         state)
        # The dimmed HUD: positively a HUD fading (the duck, not lit), waited through only within OPENING_FADE.
        self.assertEqual((dimmed["kind"], dimmed["view"], dimmed["fading"], dimmed["duck"]),
                         ("unknown", "other", True, True), state)
        self.assertEqual((page["kind"], page["title"], page["view"]), ("page", "商城", "absent"), state)
        self.assertEqual(page["labels"], [111, 204, 295, 386, 476, 567])  # the six rail labels (not 2ND)
        self.assertEqual((page["exact"], page["column_state"]), (True, "absent"))
        self.assertEqual(page["gaps_unread"], [])
        self.assertEqual(page["gaps"], [541, 360, 269])
        self.assertEqual(page["choice"], [[shop.COLUMN_X, 541], [shop.COLUMN_X, 360]])
        self.assertEqual((page["clear"], page["guard"]), (True, [None, None]))
        self.assertFalse(any(page["on_labels"] + page["on_dots"] + page["on_divider"]))
        self.assertEqual((len(page["on_labels"]), len(page["on_dots"]), len(page["on_divider"])), (6, 5, 5))
        self.assertTrue(all(any(abs(y - gap) <= 8 for gap in page["gaps"]) for y in page["passing"]),
                        page["passing"])
        self.assertTrue(page["selected_look"])
        self.assertFalse(any(page["unselected_looks"]))


if __name__ == "__main__":
    unittest.main()

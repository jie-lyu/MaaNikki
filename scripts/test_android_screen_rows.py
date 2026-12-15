"""Shared screen measurements and the reward layer (agent/android/screen_rows.py, reward_layer.py; refactor stage 3,
moved from realm.py and dig.py): failed reads, duplicate boxes, equal areas, the UID corner's edges and half layers,
pinned as the old layout gave them. python/python.exe -B scripts/test_android_screen_rows.py. No device, no frames."""
from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from android import actions, realm, reward_layer, screen_rows  # noqa: E402

TOP, RIGHT = ([0, 0, 1280, 661], [260, 0, 1020, 720])


def result(*rows):
    found = [NS(text=text, box=box) for text, box in rows]
    return NS(hit=bool(found), box=found[0].box if found else None, filtered_results=found,
              best_result=found[0] if found else None)


def reader(top=None, right=None, nodes=None):
    """recognize(node, override) answering the two row regions and other nodes ("miss", None: failed, or a box);
    every call kept in ``calls``."""
    calls = []

    def recognize(node, override=None):
        calls.append((node, (override or {}).get("roi")))
        if node == actions.EXPOSED_TEXT:
            return {tuple(TOP): top, tuple(RIGHT): right}[tuple(override["roi"])]
        value = (nodes or {}).get(node, "miss")
        return None if value is None else result() if value == "miss" else result((node, value))
    recognize.calls = calls
    return recognize


class RowTests(unittest.TestCase):
    def test_the_regions_and_the_corner_edges(self):
        self.assertEqual([list(rect) for rect in screen_rows.ROW_RECTS], [TOP, RIGHT])
        corner = {(259, 640, 30, 21): False, (259, 640, 30, 22): True, (260, 640, 30, 30): False,
                  (0, 661, 10, 1): True, (0, 660, 10, 1): False, (0, 660, 10, 2): True, (258, 700, 5, 5): True}
        for box, inside in corner.items():
            self.assertIs(screen_rows.in_uid_corner(list(box)), inside, box)

    def test_a_failed_read_in_either_region_is_none(self):
        first = reader(None, result(("取消", [10, 10, 40, 20])))
        self.assertIsNone(screen_rows.frame_rows(first))
        self.assertEqual([roi for _node, roi in first.calls], [TOP])  # the second region is not read
        second = reader(result(("取消", [10, 10, 40, 20])), None)
        self.assertIsNone(screen_rows.frame_rows(second))
        self.assertEqual([roi for _node, roi in second.calls], [TOP, RIGHT])

    def test_duplicates_keep_every_box_and_the_larger_one_or_the_first_on_a_tie(self):
        cases = {
            "larger second": ([400, 300, 60, 30], [398, 299, 64, 32], [398, 299, 64, 32]),
            "smaller second": ([398, 299, 64, 32], [400, 300, 60, 30], [398, 299, 64, 32]),
            "equal area": ([400, 300, 60, 30], [405, 300, 30, 60], [400, 300, 60, 30]),
            "equal area turned": ([400, 300, 30, 60], [400, 310, 60, 30], [400, 300, 30, 60]),
            "half exactly": ([0, 0, 10, 10], [5, 0, 10, 10], [0, 0, 10, 10]),
        }
        for name, (first, second, kept) in cases.items():
            with self.subTest(name):
                rows = screen_rows.frame_rows(reader(result(("挑战", first)), result(("挑战", second))))
                self.assertEqual(rows, [("挑战", kept, [first, second])])

    def test_less_than_half_shared_stays_two_rows_and_the_corner_is_left_out(self):
        rows = screen_rows.frame_rows(reader(result(("确认", [300, 0, 10, 10])), result(("确认", [306, 0, 10, 10]))))
        self.assertEqual(rows, [("确认", [300, 0, 10, 10], [[300, 0, 10, 10]]),
                                ("确认", [306, 0, 10, 10], [[306, 0, 10, 10]])])
        rows = screen_rows.frame_rows(reader(result(("UID:123456789", [20, 690, 200, 20]), ("确认", [20, 600, 50, 20])),
                                             result(("x", [258, 650, 5, 12]), ("y", [258, 640, 5, 21]))))
        self.assertEqual(rows, [("确认", [20, 600, 50, 20], [[20, 600, 50, 20]]),
                                ("y", [258, 640, 5, 21], [[258, 640, 5, 21]])])

    def test_whitespace_empty_text_and_bad_boxes(self):
        rows = screen_rows.frame_rows(reader(result((" 取 消 ", [10, 10, 40, 20]), ("", [1, 1, 1, 1]), ("坏", [1, 2, 3])),
                                             result(("取消", [11, 10, 40, 20]))))
        self.assertEqual(rows, [("取消", [10, 10, 40, 20], [[10, 10, 40, 20], [11, 10, 40, 20]])])

    def test_regions_read_wants_the_text_in_both_regions(self):
        both = reader(result(("确认", [500, 500, 50, 20])), result(("确认", [500, 500, 50, 20])))
        self.assertTrue(screen_rows.regions_read(both, "确认"))
        self.assertFalse(screen_rows.regions_read(reader(result(("确认", [1, 1, 5, 5])), result()), "确认"))
        self.assertFalse(screen_rows.regions_read(reader(None, result(("确认", [1, 1, 5, 5]))), "确认"))

    def test_dialog_rows(self):
        for text, button in {"取消": True, "确认": True, "确定": True, "取消。": False, "确认按钮": False}.items():
            self.assertIs(bool(screen_rows.DIALOG_BUTTON.match(text)), button, text)
        self.assertFalse(screen_rows.no_dialog_rows(reader(result((" 取消", [1, 1, 40, 20])), result())))
        self.assertTrue(screen_rows.no_dialog_rows(reader(result(("确认按钮", [1, 1, 40, 20])), result())))
        self.assertFalse(screen_rows.no_dialog_rows(reader(None, result())))

    def test_box_geometry(self):
        self.assertTrue(screen_rows.same_block([0, 0, 10, 10], [5, 0, 10, 10]))
        self.assertFalse(screen_rows.same_block([0, 0, 10, 10], [10, 0, 10, 10]))  # touching edges
        self.assertFalse(screen_rows.same_block([0, 0, 10, 10], [5, 5, 10, 10]))  # a quarter
        self.assertFalse(screen_rows.same_block([0, 0, 10, 10], [0, 0, 0, 0]))
        self.assertTrue(screen_rows.at([1.6, 2.4, 3, 4], [1, 2, 3, 4], 0))  # int() truncates
        self.assertTrue(screen_rows.at((1, 2, 3), (1, 2, 3, 4), 0))  # zip stops at the shorter
        self.assertEqual(screen_rows.distance((10, 10), [0, 0, 10, 10]), 2 ** .5)  # the last pixel is x + w - 1
        self.assertEqual(screen_rows.distance((5, 5), [0, 0, 10, 10]), 0)


class LayerTests(unittest.TestCase):
    def test_half_layers_and_failed_checks_count_and_the_title_is_read_first(self):
        title, hint = reward_layer.LAYER_TITLE, reward_layer.LAYER_HINT
        cases = {"none": ({}, False, 2), "title": ({title: [500, 140, 280, 90]}, True, 1),
                 "hint": ({hint: [569, 640, 140, 19]}, True, 2), "title fails": ({title: None}, True, 1),
                 "hint fails": ({hint: None}, True, 2)}
        for name, (nodes, layer, reads) in cases.items():
            with self.subTest(name):
                recognize = reader(nodes=nodes)
                self.assertIs(reward_layer.layer_evidence(recognize), layer)
                self.assertEqual([node for node, _roi in recognize.calls], [title, hint][:reads])

    def test_the_label_wait_reads_again_only_on_its_own_quiet_page(self):
        page = NS(kind="page", title="祝福 闪光幻境")
        quiet = dict(top=result(("挑战", [400, 300, 60, 30])), right=result())
        unsettled = screen_rows.label_unsettled(realm.BLESS)
        self.assertTrue(unsettled(page, "frame", reader(**quiet)))
        self.assertFalse(unsettled(NS(kind="page", title=realm.CALENDAR), "frame", reader(**quiet)))
        self.assertFalse(unsettled(page, "frame", reader(**quiet, nodes={reward_layer.LAYER_HINT: None})))
        self.assertFalse(unsettled(page, "frame", reader(top=result(("确定", [1, 1, 40, 20])), right=result())))
        self.assertFalse(unsettled(page, "frame", reader(top=None, right=result())))
        self.assertTrue(screen_rows.titled(realm.BLESS)(page, "frame", None))
        self.assertFalse(screen_rows.titled(realm.BLESS)(None, "frame", None))


if __name__ == "__main__":
    unittest.main()

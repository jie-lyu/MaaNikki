"""android.jihua's frame readers on rows (numbers from the survey of 2026-12-11 17:34-17:49; no frames)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from android import jihua, pages  # noqa: E402

STATION = [("素材激化", [76, 17, 92, 29], []), ("162/350+", [1122, 20, 111, 25], [])]
CHOSEN = STATION + [("预计获得", [753, 106, 96, 30], []), ("闪亮泡泡", [970, 154, 98, 30], []),
                    ("消耗材料", [792, 417, 96, 30], []), ("消耗：0", [969, 573, 96, 25], []),
                    ("激化材料", [952, 607, 130, 38], []), ("193", [373, 173, 45, 26], []),
                    ("311", [124, 311, 42, 26], [])]


def box_rows(name="纽扣松果", count="1", gain="100", cost="10"):
    return CHOSEN + [("选择材料", [582, 173, 111, 34], []), (f"请选择放入{name}的数量", [486, 229, 304, 31], []),
                     (count, [631, 280, 8, 16], []), ("预计获得", [480, 395, 88, 29], []), (gain, [736, 396, 70, 27], []),
                     ("需消耗", [480, 436, 69, 29], []), (cost, [746, 435, 60, 30], []),
                     ("清空", [461, 504, 80, 46], []), ("确认", [740, 505, 74, 43], [])]


def energy_frame(blue=True):
    image = np.full((720, 1280, 3), 200, np.uint8)
    if blue:
        x, y, w, h = jihua.ENERGY_ICON
        image[y + 4:y + 24, x + 4:x + 18] = (230, 150, 60)  # BGR: a saturated blue, hue ~104
    return image


class Prompt(unittest.TestCase):
    def test_only_row_exactly(self):
        self.assertEqual(jihua.prompt_box([("打开素材激化台", [790, 330, 183, 29], [])])[0], [790, 330, 183, 29])

    def test_keyword_alone_refused(self):
        self.assertIsNone(jihua.prompt_box([("素材激化台", [790, 330, 150, 29], [])])[0])

    def test_second_row_refused(self):
        rows = [("打开素材激化台", [790, 330, 183, 29], []), ("对话", [790, 360, 60, 20], [])]
        self.assertIsNone(jihua.prompt_box(rows)[0])

    def test_outside_column_ignored(self):
        self.assertIsNone(jihua.prompt_box([("打开素材激化台", [100, 330, 183, 29], [])])[0])


class Station(unittest.TestCase):
    def test_station_and_chosen(self):
        self.assertTrue(jihua.on_station(STATION))
        self.assertFalse(jihua.product_chosen(STATION))
        self.assertTrue(jihua.product_chosen(CHOSEN))
        self.assertEqual(jihua.staged_cost(CHOSEN), 0)

    def test_other_product_refused(self):
        rows = [row if row[0] != "闪亮泡泡" else ("噗灵", row[1], []) for row in CHOSEN]
        self.assertFalse(jihua.product_chosen(rows))

    def test_owned_only_from_the_cell_bottom(self):
        rows = STATION + [("24", [340, 100, 27, 23], [])]  # a digit row in the cell's upper part
        self.assertIsNone(jihua.owned(rows, [313, 91, 105, 105]))

    def test_title_moved_refused(self):
        self.assertFalse(jihua.on_station([("素材激化", [176, 17, 92, 29], [])]))

    def test_box_open_is_not_the_station(self):
        self.assertFalse(jihua.on_station(box_rows()))

    def test_owned_in_cell(self):
        self.assertEqual(jihua.owned(CHOSEN, [313, 91, 105, 105]), 193)
        self.assertEqual(jihua.owned(CHOSEN, [61, 230, 105, 105]), 311)
        self.assertIsNone(jihua.owned(CHOSEN, [500, 91, 105, 105]))


class Box(unittest.TestCase):
    def test_fits(self):
        box = jihua.read_box(box_rows(), energy_frame())
        self.assertTrue(jihua.box_fits(box, "纽扣松果"))
        self.assertFalse(jihua.box_fits(box, "小绵菊"))

    def test_30_energy_material_refused(self):
        box = jihua.read_box(box_rows("星荧草", gain="300", cost="30"), energy_frame())
        self.assertEqual(box.name, "星荧草")
        self.assertFalse(jihua.box_fits(box, "星荧草"))

    def test_numbers_refused(self):
        for kwargs in ({"count": "2"}, {"gain": "200"}, {"cost": "20"}):
            self.assertFalse(jihua.box_fits(jihua.read_box(box_rows(**kwargs), energy_frame()), "纽扣松果"), kwargs)

    def test_other_currency_icon_refused(self):
        self.assertFalse(jihua.box_fits(jihua.read_box(box_rows(), energy_frame(blue=False)), "纽扣松果"))

    def test_no_box(self):
        self.assertIsNone(jihua.read_box(CHOSEN, energy_frame()))


class Go(unittest.TestCase):
    def test_go_row(self):
        class S:
            kind, title = "page", "素材激化幻境"
        screen = S()
        self.assertTrue(pages.jihua_go_row(screen, "前往", [868, 647, 69, 37]))
        self.assertFalse(pages.jihua_go_row(screen, "前往", [868, 600, 69, 37]))
        self.assertFalse(pages.jihua_go_row(screen, "立即前往", [868, 647, 69, 37]))
        screen.title = "魔物试炼幻境"
        self.assertFalse(pages.jihua_go_row(screen, "前往", [868, 647, 69, 37]))


if __name__ == "__main__":
    unittest.main()

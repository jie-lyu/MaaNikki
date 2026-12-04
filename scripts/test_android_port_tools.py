"""The port's evidence tools, offline: python scripts/test_android_port_tools.py

scripts/android/compare_port.py (the rename table and the per-file comparison) and scripts/android/replay_compare.py
(what it may write of a classification: kinds, identifier names and coordinates, never a reason, title or refusal).
"""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import compare_port  # noqa: E402
import replay_compare  # noqa: E402


class ComparePortTests(unittest.TestCase):
    def test_the_rename_table(self):
        cases = {
            "    from host.android import actions, pages": "    from android import actions, pages",
            "from host.android.account import account_key": "from android.account import account_key",
            "    from host import UnsupportedInput, take_owner_lock":
                "    from android.device import UnsupportedInput, take_owner_lock",
            "from host import connect_target": "from android.target import connect_target",
            "from host import UnsupportedInput": "from android.target import UnsupportedInput",
            "    from task_control import task_time as time": "    from android.session import android_time as time",
            "from task_control import TaskStopped": "from android.session import TaskStopped",
            "from message_log import redact": "from android.account import scrub as redact",
            '        with patch("host.android.minimap.MinimapReader", x):':
                '        with patch("android.minimap.MinimapReader", x):',
            '    env = {"MAANIKKI_DATA_ROOT": 1}': '    env = {"MAANIKKI_DATA_DIR": 1}',
            "from android_interface import render": "from interface import render",
        }
        for old, new in cases.items():
            with self.subTest(old=old):
                self.assertEqual(compare_port.normalise([old], ()), [new])
        self.assertEqual(compare_port.normalise(["hostname = 1"], ()), ["hostname = 1"])  # whole names only

    def test_a_file_pair_reports_only_what_the_renames_do_not_explain(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp) / "old.py", Path(tmp) / "new.py"
            old.write_text("from host.android import actions\nx = 1\ny = 2\n", encoding="utf-8")
            new.write_text("from android import actions\nx = 1\ny = 2\n", encoding="utf-8")
            result = compare_port.compare_files(old, new, (), "old.py", "new.py")
            self.assertEqual((result.status, result.renamed_lines), ("identical after normalisation", 1))
            new.write_text("from android import actions\nx = 3\ny = 2\n", encoding="utf-8")
            result = compare_port.compare_files(old, new, (), "old.py", "new.py")
            self.assertEqual(result.status, "different")
            self.assertEqual(result.hunks, [(2, ["x = 1"], 2, ["x = 3"])])
            self.assertEqual(compare_port.compare_files(None, new, (), None, "new.py").status, "only in new")
            binary = Path(tmp) / "a.png"
            binary.write_bytes(b"\x89PNG\0\1")
            other = Path(tmp) / "b.png"
            other.write_bytes(b"\x89PNG\0\2")
            self.assertEqual(compare_port.compare_files(binary, other, (), "a", "b").status, "binary different")

    def test_every_pair_names_a_step(self):
        for pair in compare_port.PAIRS:
            self.assertRegex(pair.step, r"^P\d$")


class ReplayCompareTests(unittest.TestCase):
    RESULT = {"screen": "page", "targets": {"back": [10, 20, 30, 40], "设置": [1, 2, 3, 4]},
              "reason": "页面（设置）", "title": "设置",
              "plans": {"menu": {"refused": "认不出：设置"}, "leave": {"tap": [5, 6], "key": "back", "completes": True},
                        "shop": {"tap": None, "key": "", "completes": False}}}

    def test_only_kinds_names_and_coordinates_are_written(self):
        from android.account import scrub
        written = replay_compare.writable(self.RESULT, scrub)
        self.assertEqual(written, {"screen": "page", "targets": {"<text>": [1, 2, 3, 4], "back": [10, 20, 30, 40]},
                                   "plans": {"leave": {"tap": [5, 6], "key": "back", "completes": True},
                                             "menu": {"refused": True},
                                             "shop": {"tap": None, "key": "<text>", "completes": False}}})
        self.assertNotIn("设置", str(written))
        self.assertEqual(replay_compare.writable({"error": "ProbeError"}, scrub), {"error": "ProbeError"})

    def test_differences_flag_texts_without_quoting_them(self):
        from android.account import scrub
        other = {**self.RESULT, "reason": "页面（别的）",
                 "plans": {**self.RESULT["plans"], "menu": {"refused": "认不出：别的"},
                           "leave": {"tap": [7, 8], "key": "back", "completes": True}}}
        found = replay_compare.differences(self.RESULT, other, scrub)
        self.assertEqual([item["field"] for item in found], ["reason", "plan leave", "plan menu refusal"])
        self.assertNotIn("设置", str(found))
        self.assertNotIn("别的", str(found))
        self.assertEqual(replay_compare.differences(self.RESULT, dict(self.RESULT), scrub), [])

    def test_masked_copies_and_crops_are_not_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a/1.png", "a/view/1.png", "uid/2.png", "b/3.png", "b/3.jpg"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(b"")
            self.assertEqual([p.relative_to(root).as_posix() for p in replay_compare.frame_paths([root])],
                             ["a/1.png", "b/3.png"])


if __name__ == "__main__":
    unittest.main()

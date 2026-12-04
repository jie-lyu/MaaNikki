"""The port's evidence tools, offline: python scripts/test_android_port_tools.py

scripts/android/compare_port.py (the rename table and the per-file comparison) and scripts/android/replay_compare.py
(what it may write of a classification: kinds, identifier names and coordinates, never a reason, title or refusal).
"""
from __future__ import annotations

import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import compare_port  # noqa: E402
import replay_compare  # noqa: E402


def git(root: Path, *args) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def repository(root: Path, files: dict, untracked: dict = ()) -> None:
    """A Git repository at ``root`` with ``files`` committed and ``untracked`` written beside them."""
    root.mkdir(parents=True)
    git(root, "init", "-q")
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "t")
    for name, data in dict(untracked).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)


class ComparePortTests(unittest.TestCase):
    def test_import_renames_only_on_import_lines(self):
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
            "from android_interface import render": "from interface import render",
        }
        for old, new in cases.items():
            with self.subTest(old=old):
                self.assertEqual(compare_port.normalise([old])[0], [new])
        # The same names in code (a string, an argument) are never renamed: a changed string always shows.
        for code in ('    expected = "host.android"', '    patch("host.android.minimap.X", y)',
                     '    env = {"MAANIKKI_DATA_ROOT": 1}', '    run(["run", "MaaNikki_AndroidCheck"])'):
            with self.subTest(code=code):
                self.assertEqual(compare_port.normalise([code])[0], [code])
        self.assertEqual(compare_port.normalise(["hostname = 1"])[0], ["hostname = 1"])

    def test_doc_renames_only_in_docstrings_and_comments(self):
        old = ['"""Uses host.android.actions."""', 'x = "host.android"  # see host.android.pages',
               "def f():", '    """host.android.move"""', '    return "host.android.move"']
        new, counts = compare_port.normalise(old)
        self.assertEqual(new, ['"""Uses android.actions."""', 'x = "host.android"  # see android.pages',
                               "def f():", '    """android.move"""', '    return "host.android.move"'])
        self.assertEqual(counts, {"import": 0, "doc": 3, "call site": 0})

    def test_listed_call_sites_only(self):
        sites = ((r"patch\(\"host\.android\.(minimap)\.", r'patch("android.\1.'),)
        lines = ['    with patch("host.android.minimap.MinimapReader", r):', '    with patch("host.android.move.X", r):']
        self.assertEqual(compare_port.normalise(lines, sites)[0],
                         ['    with patch("android.minimap.MinimapReader", r):', lines[1]])

    def test_resource_json_is_compared_literally(self):
        # Codex P3 round 1, finding 4: an OCR node's expected text changed from "host.android" to "android".
        old = b'{"Node": {"recognition": "OCR", "expected": "host.android"}}\n'
        new = b'{"Node": {"recognition": "OCR", "expected": "android"}}\n'
        result = compare_port.compare_bytes(old, new, (), "resource_android/pipeline/a.json",
                                            "resource_android/pipeline/a.json")
        self.assertEqual(result.status, "different")
        result = compare_port.compare_bytes(b"x = 1\n", b"x = 1\n", (), "a.py", "a.py")
        self.assertEqual(result.status, "identical")

    def test_a_file_pair_reports_only_what_the_renames_do_not_explain(self):
        old = b"from host.android import actions\nx = 1\ny = 2\n"
        result = compare_port.compare_bytes(old, b"from android import actions\nx = 1\ny = 2\n", (), "a.py", "a.py")
        self.assertEqual((result.status, result.renamed), ("identical after normalisation", {"import": 1}))
        result = compare_port.compare_bytes(old, b"from android import actions\nx = 3\ny = 2\n", (), "a.py", "a.py")
        self.assertEqual(result.status, "different")
        self.assertEqual(result.hunks, [(2, ["x = 1"], 2, ["x = 3"])])
        self.assertEqual(compare_port.compare_bytes(None, b"", (), None, "n.py").status, "only in new")
        self.assertEqual(compare_port.compare_bytes(b"\x89PNG\0\1", b"\x89PNG\0\2", (), "a", "b").status,
                         "binary different")

    def test_the_inventory_is_the_tracked_files_on_both_sides(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_root, new_root = Path(tmp) / "old", Path(tmp) / "new"
            repository(old_root, {"d/a.json": b"1", "d/x__pycache__y.json": b"2", "d/__pycache__/c.pyc": b"3"})
            repository(new_root, {"d/a.json": b"1", "d/x__pycache__y.json": b"changed"},
                       untracked={"d/stray.json": b"4", "d/__pycache__/c.pyc": b"3"})
            pair = compare_port.Pair("d", "d", "P3")
            results = compare_port.compare_pair(pair, compare_port.OldTree(old_root, "HEAD"),
                                                compare_port.NewTree(new_root))
            self.assertEqual({(r.old, r.new, r.status) for r in results},
                             {("d/a.json", "d/a.json", "identical"),
                              ("d/x__pycache__y.json", "d/x__pycache__y.json", "different"),  # never dropped
                              ("d/__pycache__/c.pyc", None, "only in old")})  # tracked there, so counted
            with self.assertRaises(compare_port.CompareError):  # declared, but on neither side
                compare_port.compare_pair(compare_port.Pair("missing", "missing", "P3"),
                                          compare_port.OldTree(old_root, "HEAD"), compare_port.NewTree(new_root))

    def test_an_unknown_step_or_an_empty_selection_is_an_error(self):
        with self.assertRaises(compare_port.CompareError):
            compare_port.select("P9")
        self.assertTrue(compare_port.select("P3"))
        with patch.object(compare_port, "PAIRS", ()), self.assertRaises(compare_port.CompareError):
            compare_port.select(None)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(compare_port.main(["--old-repo", str(ROOT), "--old-rev", "HEAD", "--step", "P9"]), 2)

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

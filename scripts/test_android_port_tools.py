"""The port's evidence tools, offline: python scripts/test_android_port_tools.py

scripts/android/compare_port.py (the rename table and the per-file comparison) and scripts/android/replay_compare.py
(what it may write of a classification: kinds, identifier names and coordinates, never a reason, title or refusal).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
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
import probe  # noqa: E402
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
        self.assertEqual(result.hunks, [(2, ["x = 1\n"], 2, ["x = 3\n"])])  # line endings kept
        self.assertEqual(compare_port.compare_bytes(None, b"", (), None, "n.py").status, "only in new")
        self.assertEqual(compare_port.compare_bytes(b"\x89PNG\0\1", b"\x89PNG\0\2", (), "a", "b").status,
                         "binary different")

    def test_a_rename_into_two_lines_keeps_the_old_line_numbers(self):
        # P4: upstream's file_io has no exclusive_file_lock (android.device's); write_message's report is the Android
        # one's. The split line counts once, and a later difference is reported at its old line.
        old = (b"def f():\n    from file_io import exclusive_file_lock, write_json\n    from message_log import "
               b"write_message\n    x = 1\n")
        new = (b"def f():\n    from android.device import exclusive_file_lock\n    from file_io import write_json\n"
               b"    from android.registration import write_message\n    x = 1\n")
        result = compare_port.compare_bytes(old, new, (), "a.py", "a.py")
        self.assertEqual((result.status, result.renamed), ("identical after normalisation", {"import": 2}))
        result = compare_port.compare_bytes(old, new.replace(b"x = 1", b"x = 2"), (), "a.py", "a.py")
        self.assertEqual(result.hunks, [(4, ["    x = 1\n"], 5, ["    x = 2\n"])])
        # Only the exact old form splits: other file_io imports stay as they are (write_json is upstream's).
        self.assertEqual(compare_port.normalise(["    from file_io import write_json"])[0],
                         ["    from file_io import write_json"])

    def test_the_task_tests_call_sites_are_patch_targets_only(self):
        lines = ['    with patch("host.android.monthly.look", f):', '    with patch("host.android_user_stop", s):',
                 '    with patch("app_paths.DATA_ROOT", r):', '    with patch("message_log.write_message", w):',
                 '    with patch("performance.record") as record:', '    x = host_android_user_stop']
        self.assertEqual(compare_port.normalise(lines, compare_port.TASK_TEST_SITES)[0],
                         ['    with patch("android.monthly.look", f):',
                          '    with patch("android.device.android_user_stop", s):',
                          '    with patch("android.paths.DATA_ROOT", r):',
                          '    with patch("android.registration.write_message", w):',
                          '    with patch("android.runtime.record") as record:', '    x = host_android_user_stop'])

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

    def test_unequal_non_python_bytes_are_always_different(self):
        # Codex P3 narrow review 4: {}\n against {}\r\n and {}.
        for new in (b"{}\r\n", b"{}"):
            with self.subTest(new=new):
                result = compare_port.compare_bytes(b"{}\n", new, (), "a.json", "a.json")
                self.assertEqual(result.status, "different")
                self.assertTrue(result.hunks)
        result = compare_port.compare_bytes(b"x = 1\n", b"x = 1\r\n", (), "a.py", "a.py")
        self.assertEqual(result.status, "different")  # line endings count in Python files too
        self.assertIn("[CRLF]", compare_port.shown("x\r\n"))
        self.assertIn("[no newline at end]", compare_port.shown("x"))

    def test_a_wholly_one_sided_selection_compares_nothing_and_fails(self):
        # Codex P3 narrow review 6: one pair whose only file is new.
        with tempfile.TemporaryDirectory() as tmp:
            old_root, new_root = Path(tmp) / "old", Path(tmp) / "new"
            repository(old_root, {"other.txt": b"1"})
            repository(new_root, {"d/new.json": b"2", "other.txt": b"1"})
            args = ["--old-repo", str(old_root), "--old-rev", "HEAD", "--new-root", str(new_root), "--step", "P3"]
            with patch.object(compare_port, "PAIRS", (compare_port.Pair("d", "d", "P3"),)), \
                    contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(compare_port.main(args), 2)
            self.assertIn("nothing was compared", err.getvalue())
            report = Path(tmp) / "report.md"
            with patch.object(compare_port, "PAIRS", (compare_port.Pair("d", "d", "P3"),
                                                      compare_port.Pair("other.txt", "other.txt", "P3"))):
                self.assertEqual(compare_port.main(args + ["--out", str(report)]), 0)
            self.assertIn("Files compared on both sides: 1", report.read_text(encoding="utf-8"))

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


ACTIONS = ["calendar", "camera", "dress", "leave", "map", "menu", "monthly", "shop"]


# The guarded taps the probe plans (step P4), keyed as replay_compare.guarded_specs keys them.
GUARDED = [key for key, _spec in replay_compare.guarded_specs(probe)]
TABLE = replay_compare.guarded_table(replay_compare.guarded_specs(probe))


def classification(**changes):
    result = {"screen": "hud", "reason": "大世界", "title": "", "targets": {"duck": [30, 18, 54, 54]},
              "plans": {action: {"tap": [10, 20], "key": "label", "completes": True} for action in ACTIONS},
              "guarded": {key: {"decide": {"kind": "hud", "target": [30, 18, 54, 54], "guard": None},
                                "confirm": {"kind": "hud", "target": [30, 18, 54, 54], "guard": None}}
                          if key == "hudtap:menu" else
                          {"decide": {"kind": "hud", "title_match": False, "refused": "不是这一页"}, "confirm": None}
                          for key in GUARDED}}
    result["plans"]["menu"] = {"refused": "认不出"}
    result.update(changes)
    return result


class ReplayCompareTests(unittest.TestCase):
    RESULT = {"screen": "page", "targets": {"back": [10, 20, 30, 40], "设置": [1, 2, 3, 4]},
              "reason": "页面（设置）", "title": "设置",
              "plans": {"menu": {"refused": "认不出：设置"}, "leave": {"tap": [5, 6], "key": "back", "completes": True},
                        "shop": {"tap": None, "key": "", "completes": False}}}

    def scrub(self, value):
        from android.account import scrub
        return scrub(value)

    def test_only_kinds_names_and_coordinates_are_written(self):
        written = replay_compare.writable(self.RESULT, self.scrub)
        self.assertEqual(written, {"screen": "page", "targets": {"<text>": [1, 2, 3, 4], "back": [10, 20, 30, 40]},
                                   "plans": {"leave": {"tap": [5, 6], "key": "back", "completes": True},
                                             "menu": {"refused": True},
                                             "shop": {"tap": None, "key": "<text>", "completes": False}},
                                   "guarded": {}})
        self.assertNotIn("设置", str(written))
        self.assertEqual(replay_compare.writable({"error": "ProbeError"}, self.scrub), {"error": "ProbeError"})

    def test_the_guarded_taps_are_every_one_the_probe_plans(self):
        # Step P4: hudtap on each control, pagetap on each survey node and label (with the task modules' rules:
        # redeem, dig, the shop) and the back arrow on any page.
        self.assertEqual(GUARDED[:6], [f"hudtap:{action}" for action in probe.HUD_TAP_ACTIONS])
        self.assertEqual({key for key in GUARDED if key.startswith("node:")},
                         {f"node:{node}" for node in probe.SURVEY_NODES})
        self.assertEqual(sum(key.startswith("label") for key in GUARDED),
                         sum(len(titles) for titles in probe.SURVEY_LABELS.values()))
        self.assertEqual(GUARDED[-1], "back:any")
        self.assertTrue(all(key.isascii() for key in GUARDED))

    def test_guarded_taps_are_validated_compared_and_written_without_text(self):
        good = classification()
        self.assertEqual(replay_compare.problems(good, ACTIONS, GUARDED), [])
        summary = replay_compare.compare({1: good}, {1: classification()}, 1, ACTIONS, self.scrub, GUARDED)
        self.assertEqual((summary["identical"], summary["guarded_decisions_compared"],
                          summary["guarded_confirmations_compared"]), (1, len(GUARDED), 1))
        missing = classification()
        del missing["guarded"]["back:any"]
        raised = classification()
        raised["guarded"]["back:any"] = {"error": "GuardRefusal"}
        texty = classification()
        texty["guarded"]["hudtap:menu"]["decide"]["target"] = "UID 123456789"
        guarded = classification()  # a decision stopped by its guard has no confirmation, like the live probe's
        guarded["guarded"]["hudtap:menu"] = {"decide": {"kind": "hud", "target": [1, 2], "guard": "dig.DIG_WORDS"},
                                             "confirm": None}
        self.assertEqual(replay_compare.problems(guarded, ACTIONS, GUARDED), [])
        point = classification()
        point["guarded"]["hudtap:shop"] = {"decide": {"kind": "hud", "target": [656, 40], "guard": None},
                                          "confirm": {"kind": "hud", "target": [656, 40], "guard": None}}
        self.assertEqual(replay_compare.problems(point, ACTIONS, GUARDED), [])  # a HUD control's plan: a point
        # P4 review round 1, finding 3: a decision with neither a refusal nor a target, a target without its guard,
        # a proceeding decision without a confirmation, and a confirmation after a refusal or a guard are invalid.
        bare = classification()
        bare["guarded"] = {key: {"decide": {"kind": "hud"}, "confirm": None} for key in GUARDED}
        unguarded = classification()
        del unguarded["guarded"]["hudtap:menu"]["decide"]["guard"]
        unconfirmed = classification()
        unconfirmed["guarded"]["hudtap:menu"]["confirm"] = None
        confirmed_refusal = classification()
        confirmed_refusal["guarded"]["back:any"]["confirm"] = {"kind": "page", "target": [1, 2, 3, 4], "guard": None}
        guarded_confirm = classification()
        guarded_confirm["guarded"]["hudtap:menu"]["decide"]["guard"] = "dig.DIG_WORDS"
        for broken in (missing, raised, texty, classification(guarded=None), bare, unguarded, unconfirmed,
                       confirmed_refusal, guarded_confirm):
            with self.subTest(broken=str(broken.get("guarded"))[:40]):
                self.assertTrue(replay_compare.problems(broken, ACTIONS, GUARDED))
                summary = replay_compare.compare({1: broken}, {1: broken}, 1, ACTIONS, self.scrub, GUARDED)
                self.assertEqual((summary["identical"], summary["different"]), (0, 1))
        other = classification()
        other["guarded"]["back:any"]["decide"]["refused"] = "别的理由 UID 123456789"
        other["guarded"]["hudtap:menu"]["confirm"].update(target=[31, 18, 54, 54], guard="dig.DIG_WORDS")
        found = replay_compare.differences(good, other, self.scrub)
        self.assertEqual(found, [
            {"field": "guarded back:any decide refused", "old": "<text>", "new": "<text>"},
            {"field": "guarded hudtap:menu confirm target", "old": [30, 18, 54, 54], "new": [31, 18, 54, 54]},
            {"field": "guarded hudtap:menu confirm guard", "old": None, "new": "dig.DIG_WORDS"}])
        pattern = classification()
        pattern["guarded"]["hudtap:menu"]["decide"]["guard"] = "购买|领取"
        written = replay_compare.writable(pattern, self.scrub)
        self.assertEqual(written["guarded"]["hudtap:menu"]["decide"],
                         {"kind": "hud", "title_match": None, "target": [30, 18, 54, 54], "guard": "<pattern>",
                          "refused": False})
        self.assertEqual(written["guarded"]["back:any"], {"decide": {"kind": "hud", "title_match": False,
                                                                     "target": None, "guard": None, "refused": True},
                                                          "confirm": None})
        for text in ("不是这一页", "购买", "别的", "123456789"):
            self.assertNotIn(text, json.dumps(written, ensure_ascii=False))

    def test_differences_flag_texts_without_quoting_them(self):
        other = {**self.RESULT, "reason": "页面（别的）", "title": "别的",
                 "plans": {**self.RESULT["plans"], "menu": {"refused": "认不出：别的"},
                           "leave": {"tap": [7, 8], "key": "back", "completes": True}}}
        found = replay_compare.differences(self.RESULT, other, self.scrub)
        self.assertEqual([item["field"] for item in found], ["reason", "title", "plan leave", "plan menu refusal"])
        self.assertNotIn("设置", str(found))
        self.assertNotIn("别的", str(found))
        self.assertEqual(replay_compare.differences(self.RESULT, dict(self.RESULT), self.scrub), [])

    def test_a_text_where_a_point_belongs_is_never_written_in_a_difference(self):
        # Codex P3 round 1 record: a classifier regression returning text in tap.
        broken = {**self.RESULT, "plans": {**self.RESULT["plans"], "leave": {"tap": "设置 UID 123456789", "key": "back",
                                                                              "completes": True}}}
        found = replay_compare.differences(self.RESULT, broken, self.scrub)
        self.assertEqual(found, [{"field": "plan leave", "old": {"tap": [5, 6], "completes": True},
                                  "new": {"tap": "<not a point>", "completes": True}}])

    def test_an_exception_or_an_empty_result_on_both_sides_is_never_a_match(self):
        # Codex P3 round 1, finding 1: both classifiers raised JudgeFailed, or both returned {}.
        for old, new in (({"error": "JudgeFailed"}, {"error": "JudgeFailed"}), ({}, {}),
                         ({"error": "JudgeFailed"}, classification()), (classification(), {"error": "X"})):
            with self.subTest(old=old, new=new):
                summary = replay_compare.compare({1: old}, {1: new}, 1, ACTIONS, self.scrub)
                self.assertEqual((summary["identical"], summary["different"], summary["planned_taps_compared"]),
                                 (0, 1, 0))
                self.assertEqual(summary["differences"][0]["differences"][0]["field"], "invalid classification")

    def test_a_match_needs_every_field_and_a_valid_plan_for_each_named_action(self):
        good = classification()
        self.assertEqual(replay_compare.problems(good, ACTIONS), [])
        summary = replay_compare.compare({1: good}, {1: classification()}, 1, ACTIONS, self.scrub)
        self.assertEqual((summary["identical"], summary["planned_taps_compared"]), (1, 8))
        missing_plan = classification()
        del missing_plan["plans"]["shop"]
        bad_plan = classification()
        bad_plan["plans"]["shop"] = {"tap": "x", "key": "label", "completes": True}
        for broken in (classification(screen=""), classification(reason=None), classification(title=None),
                       classification(targets={"duck": "text"}), classification(targets=None), missing_plan, bad_plan,
                       classification(plans={**good["plans"], "shop": {"refused": None}}),
                       # Codex P3 narrow review 2: an empty box, a one-number tap, a box with a NaN or two numbers.
                       classification(targets={"duck": []}), classification(targets={"duck": [1, 2]}),
                       classification(targets={"duck": [1, 2, 3, float("nan")]}),
                       classification(plans={**good["plans"], "shop": {"tap": [10], "key": "label", "completes": True}}),
                       classification(plans={**good["plans"], "shop": {"tap": [1, 2, 3], "key": "l", "completes": True}}),
                       classification(plans={**good["plans"], "shop": {"tap": [float("inf"), 2], "key": "l",
                                                                       "completes": True}})):
            with self.subTest(broken=broken):
                self.assertTrue(replay_compare.problems(broken, ACTIONS))
                summary = replay_compare.compare({1: broken}, {1: broken}, 1, ACTIONS, self.scrub)
                self.assertEqual((summary["identical"], summary["different"]), (0, 1))
        self.assertEqual(replay_compare.problems(classification(), ["calendar"]), ["plans not exactly the named actions"])

    def test_disjoint_frames_differ_and_only_compared_plans_count(self):
        summary = replay_compare.compare({1: classification()}, {2: classification()}, 3, ACTIONS, self.scrub)
        self.assertEqual((summary["identical"], summary["different"], summary["skipped"],
                          summary["planned_taps_compared"]), (0, 2, 1, 0))

    def test_a_childs_records_must_add_up(self):
        import json
        def out(*records):
            return "".join(json.dumps(record) + "\n" for record in records)
        closing = {"done": True, "frames": 2, "shown": 1, "peak_rss": 1}
        results, close = replay_compare.parse_side(out({"frame": 1, "result": {}}, closing), 2, "t")
        self.assertEqual((list(results), close["shown"]), ([1], 1))
        for bad in (out({"frame": 1, "result": {}}, {"frame": 1, "result": {}}, {**closing, "shown": 2}),  # twice
                    out({"frame": 3, "result": {}}, closing),                                              # out of range
                    out({"frame": True, "result": {}}, closing),
                    out({"frame": 1, "result": {}}, {**closing, "shown": 2}),                              # count
                    out({"frame": 1, "result": {}}, {**closing, "frames": 3}),
                    out({"frame": 1, "result": {}}),                                                       # no closing
                    out({**closing, "shown": 0}),                                                          # all skipped
                    # Codex P3 narrow review 3: boolean counts, a record after the closing record.
                    out({"frame": 1, "result": {}}, {**closing, "frames": True, "shown": True}).replace(
                        '"frames": true', '"frames": true'),
                    out({"frame": 1, "result": {}}, closing, {"frame": 2, "result": {}}),
                    out({"frame": 1, "result": {}}, {**closing, "shown": 1.0})):
            with self.subTest(bad=bad), self.assertRaises(replay_compare.ReplayCompareError):
                replay_compare.parse_side(bad, 2, "t")
        # One frame: frames true and shown true equal 1 in Python, and must still be refused.
        with self.assertRaises(replay_compare.ReplayCompareError):
            replay_compare.parse_side(out({"frame": 1, "result": {}}, {"done": True, "frames": True, "shown": True,
                                                                       "peak_rss": 1}), 1, "t")
        replay_compare.parse_side(out({"frame": 1, "result": {}}, {"done": True, "frames": 1, "shown": 1,
                                                                   "peak_rss": 1}), 1, "t")

    def test_no_frame_is_an_error_and_a_mismatch_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(replay_compare, "run_side") as run, \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            args = ["--old-root", tmp, "--frames", tmp, "--out-dir", str(Path(tmp) / "out")]
            self.assertEqual(replay_compare.main(args), 2)
            run.assert_not_called()
            (Path(tmp) / "f.png").write_bytes(b"")
            closing = {"shown": 1, "peak_rss": 1, "table": TABLE}
            sides = {"same": ({1: classification()}, closing),
                     "other": ({1: classification(screen="page")}, closing)}
            run.side_effect = [sides["same"], sides["same"]]
            self.assertEqual(replay_compare.main(args), 0)
            run.side_effect = [sides["same"], sides["other"]]
            self.assertEqual(replay_compare.main(args), 1)
            run.side_effect = replay_compare.ReplayCompareError("the old side classified no frame")
            self.assertEqual(replay_compare.main(args), 2)
            # P4 review round 1, finding 4: a survey label's page changed on one side keeps every key; the tables
            # (full arguments) differ, and that fails before any frame is compared.
            changed = [list(row) for row in TABLE]
            label = next(row for row in changed if row[0].startswith("label"))
            label[2] = {**label[2], "title": label[2]["title"] + "x"}
            run.side_effect = [sides["same"], ({1: classification()}, {**closing, "table": changed})]
            self.assertEqual(replay_compare.main(args), 2)
            run.side_effect = [sides["same"], ({1: classification()}, {"shown": 1, "peak_rss": 1})]  # no table
            self.assertEqual(replay_compare.main(args), 2)

    def test_frames_are_resolved_and_masked_copies_and_crops_are_not_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a/1.png", "a/view/1.png", "uid/2.png", "b/3.png", "b/3.jpg"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(b"")
            self.assertEqual([p.relative_to(root.resolve()).as_posix() for p in replay_compare.frame_paths([root])],
                             ["a/1.png", "b/3.png"])
            cwd = os.getcwd()
            try:
                os.chdir(root)
                paths = replay_compare.frame_paths([Path("a")])  # a relative folder: absolute frame paths
            finally:
                os.chdir(cwd)
            self.assertEqual(paths, [(root / "a/1.png").resolve()])
            self.assertTrue(all(path.is_absolute() for path in paths))


if __name__ == "__main__":
    unittest.main()

"""No game UID written in the repository (scripts/android/check_uid_literals.py): python scripts/test_android_uid_literals.py

Every assertion is a boolean with a fixed message: a failure never prints what was matched."""
from __future__ import annotations

import codecs
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import check_uid_literals as guard  # noqa: E402

FAKE = guard.FAKE_UID
OTHER = FAKE[::-1]  # a second made-up number, derived from the fake one


def flagged(text, denylist=frozenset()):
    return bool(guard.scan_text(text, denylist))


def wide(digits):
    return "".join(chr(0xFF10 + int(d)) for d in digits)


class RuleTests(unittest.TestCase):
    def test_the_fake_uid_and_shapes_pass(self):
        self.assertTrue(FAKE == "123456789", "the documented fake UID changed")
        for index, line in enumerate((f"UID {FAKE}", f"LID{FAKE}", f"UID-{FAKE}", f"UID: {FAKE}", f'("UID {FAKE}", 1)',
                                      r"(?:UID|LID|D)[\s\-]?\d{3,9}", f"UID {FAKE[:7]}", f"UID {FAKE}{FAKE[:2]}",
                                      "UID1234567A9")):
            with self.subTest(case=index):
                self.assertFalse(flagged(line), "a fake UID, a shape or a non-UID number was reported")

    def test_the_hud_form_with_any_other_number_in_any_spacing(self):
        cases = (f"UID {OTHER}", f"UID{OTHER[:8]}", f"LID-{OTHER}0", f"UID：{OTHER}", f"UID ： {OTHER}",
                 f"UID：\n{OTHER}", f"UID\t\t {OTHER}", f"x = 'UID {OTHER}'", f"UID {FAKE} and UID {OTHER}",
                 "UID " + wide(OTHER), f"UID　{OTHER}")
        for index, line in enumerate(cases):
            with self.subTest(case=index):
                self.assertTrue(flagged(line), "a UID in the HUD form was not reported")

    def test_the_label_is_a_word_of_its_own(self):
        for index, line in enumerate((f"GUID {OTHER}", f"guid={OTHER}", f"MyUID {OTHER}", f"_UID {OTHER}")):
            with self.subTest(case=index):
                self.assertFalse(flagged(line), "a label ending in UID was taken for the UID label")

    def test_line_numbers_point_at_the_label(self):
        found = guard.scan_text(f"a\nb\nUID：\n{OTHER}\n")
        self.assertTrue(found == [(3, "UID form")], "the finding's line is not the label's")

    def test_denylisted_numbers_anywhere(self):
        denylist = frozenset({OTHER})
        for index, line in enumerate((OTHER, f"id={OTHER};", f"message mentions {OTHER} once", f"D{OTHER}",
                                      wide(OTHER))):
            with self.subTest(case=index):
                self.assertTrue(flagged(line, denylist), "a denylisted number was not reported")
        for index, line in enumerate((OTHER + "1", "1" + OTHER, FAKE)):
            with self.subTest(case=index):
                self.assertFalse(flagged(line, denylist), "a number not on the denylist was reported")
        self.assertFalse(flagged(OTHER), "a bare number was reported without a denylist")

    def test_the_repository_holds_no_real_uid_list(self):
        source = (ROOT / "scripts/android/check_uid_literals.py").read_text(encoding="utf-8")
        self.assertFalse("KNOWN_REAL" in source or "SALT" in source or "sha256" in source,
                         "the guard holds hashes or a salt again")
        self.assertFalse(guard.DIGIT_RUN.search(source.replace(FAKE, "")) is not None,
                         "the guard's source holds an 8-10 digit number")

    def test_the_denylist_file(self):
        folder = Path(tempfile.mkdtemp())
        path = folder / "uid-denylist"
        path.write_text(f"# local only\n{OTHER}  # account\n\n", encoding="utf-8")
        numbers, problem = guard.load_denylist(path)
        self.assertTrue(numbers == frozenset({OTHER}) and problem is None, "the denylist was not read")
        path.write_text("not a number\n", encoding="utf-8")
        self.assertTrue(guard.load_denylist(path)[1] is not None, "a malformed denylist was accepted")
        self.assertTrue(guard.load_denylist(folder / "absent") == (frozenset(), None), "a missing denylist failed")
        self.assertTrue(guard.DEFAULT_DENYLIST.relative_to(ROOT).parts[0] == ".build", "the default denylist moved")


class FileTests(unittest.TestCase):
    def scan(self, data: bytes):
        path = Path(tempfile.mkdtemp()) / "f.txt"
        path.write_bytes(data)
        return guard.scan_file(path)

    def test_encodings(self):
        text = f"first\nUID ： {OTHER}\n"
        for index, data in enumerate((text.encode("utf-8"), codecs.BOM_UTF8 + text.encode("utf-8"),
                                      text.encode("utf-16"), codecs.BOM_UTF16_BE + text.encode("utf-16-be"))):
            with self.subTest(case=index):
                found, warning = self.scan(data)
                self.assertTrue(found == [(2, "UID form")] and warning is None, "an encoded UID was missed")
        for encoding in ("utf-16-le", "utf-16-be"):  # no BOM: decoded and scanned, with a warning
            with self.subTest(encoding=encoding):
                found, warning = self.scan(text.encode(encoding))
                self.assertTrue(found == [(2, "UID form")] and warning is not None, "UTF-16 without a BOM was skipped")
        found, warning = self.scan(b"\x89PNG\r\n\x1a\n\0\0\0" + text.encode("utf-8"))
        self.assertTrue(found == [] and warning is None, "a binary file was scanned or warned about")

    def test_utf16_without_a_bom_fails_the_check(self):
        # Account review round 2, finding 8: BOM-less UTF-16 holding a labelled UID was skipped with success.
        from unittest.mock import patch
        folder = Path(tempfile.mkdtemp())
        (folder / "notes.txt").write_bytes(f"UID {OTHER}\n".encode("utf-16-le"))
        with patch.object(guard, "ROOT", folder), patch.object(guard, "tracked_files", return_value=["notes.txt"]):
            findings, warnings = guard.scan_tree()
        self.assertTrue(findings == [("notes.txt", 1, "UID form")] and len(warnings) == 1,
                        "a BOM-less UTF-16 file was not scanned")

    def test_file_names_are_scanned_and_masked(self):
        # Account review round 2, finding 8: file names were never scanned; full-width digits stayed in reports.
        from unittest.mock import patch
        folder = Path(tempfile.mkdtemp())
        names = [f"UID {OTHER}.txt", f"UID/{wide(OTHER)}.txt", f"notes/{OTHER}.md", f"UID {FAKE}.txt", "plain.txt"]
        for name in names:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text("clean\n", encoding="utf-8")
        with patch.object(guard, "ROOT", folder), patch.object(guard, "tracked_files", return_value=names):
            findings, _warnings = guard.scan_tree(frozenset({OTHER}))
        self.assertTrue(findings == [("UID ***.txt", 0, "UID form in the file name"),
                                     ("UID/***.txt", 0, "UID form in the file name"),
                                     ("notes/***.md", 0, "denylisted UID in the file name")],
                        "a UID in a file name was missed or shown")
        self.assertTrue(guard.masked(f"x/{wide(OTHER)}.txt") == "x/***.txt", "full-width digits stayed in a path")
        self.assertTrue(not any(ch.isdigit() for where, _line, _rule in findings for ch in where),
                        "a reported file name holds digits")

    def test_labelled_file_names_are_caught_without_a_denylist(self):
        # Account narrow review, finding 2: UID_<digits>.png and shot_UID-<digits>.png passed with CI's empty
        # denylist (an underscore was part of the word); item IDs and GUID fields in file contents still pass.
        from unittest.mock import patch
        folder = Path(tempfile.mkdtemp())
        names = [f"UID_{OTHER}.png", f"shot_UID-{OTHER}.png", f"a/UID.{OTHER}.txt", f"UID_{FAKE}.png",
                 f"item_{OTHER}.png", f"GUID_{OTHER}.txt", "plain_name.txt"]
        for name in names:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(f"item_{OTHER} = 1\nGUID_{OTHER}\n_UID {OTHER}\nguid_{OTHER}\n",
                                       encoding="utf-8")
        with patch.object(guard, "ROOT", folder), patch.object(guard, "tracked_files", return_value=names):
            findings, _warnings = guard.scan_tree()
        self.assertTrue(findings == [("UID_***.png", 0, "UID form in the file name"),
                                     ("shot_UID-***.png", 0, "UID form in the file name"),
                                     ("a/UID.***.txt", 0, "UID form in the file name")],
                        "a labelled file name was missed, or an ID or GUID was reported")

    def test_chinese_utf16_without_a_bom_is_scanned(self):
        # Account narrow review, finding 1: mostly-Chinese BOM-less UTF-16 was taken for binary and skipped.
        text = f"账号记录，游戏 UID：{OTHER}\n备注：中文说明文字\n"
        for encoding in ("utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                found, warning = self.scan(text.encode(encoding))
                self.assertTrue(found == [(1, "UID form")] and warning is not None,
                                "Chinese UTF-16 without a BOM was skipped")
        found, warning = self.scan("中文说明，没有标签\n".encode("utf-16-le"))
        self.assertTrue(found == [] and warning is None, "label-less UTF-16 was reported or warned about")

    def test_utf16_labels_are_found_without_a_nul_in_the_probe(self):
        # Riding review, finding 4: BOM-less UTF-16 was tried only when the first 8 KiB held a NUL; a short
        # all-full-width label and digits (no NUL at all) and an ASCII label after 4,096 Chinese characters (its NULs
        # past the probe) passed silently, in both byte orders.
        lone = {"utf-16-le": b"\x00\xd8", "utf-16-be": b"\xd8\x00"}  # a lone surrogate: not clean UTF-16
        for encoding in ("utf-16-le", "utf-16-be"):
            full_width = f"\uff35\uff29\uff24\uff1a{wide(OTHER)}".encode(encoding)  # no line break: no NUL
            after_chinese = ("账" * 4096 + f"\nUID {OTHER}\n").encode(encoding)
            broken = "账号".encode(encoding) + lone[encoding] + f"\nUID {OTHER}\n".encode(encoding)
            self.assertTrue(b"\0" not in full_width and b"\0" not in after_chinese[:guard.BINARY_PROBE],
                            "the cases must have no NUL in the probe")
            for case, data, line in (("full width", full_width, 1), ("after Chinese", after_chinese, 2),
                                     ("not clean UTF-16", broken, 2)):
                with self.subTest(encoding=encoding, case=case):
                    found, warning = self.scan(data)
                    self.assertTrue(found == [(line, "UID form")] and warning is not None,
                                    "a BOM-less UTF-16 label was missed")
            with self.subTest(encoding=encoding, case="fake"):
                found, _warning = self.scan(f"\uff35\uff29\uff24 {wide(FAKE)}\n".encode(encoding))
                self.assertTrue(found == [], "the fake UID was reported")
        for data in ("中文说明，没有标签。".encode("utf-16-le"), "plain UTF-8 text, UID-free\n".encode("utf-8"),
                     bytes(range(1, 256)) * 40):
            with self.subTest(data=len(data)):
                found, warning = self.scan(data)
                self.assertTrue(found == [] and warning is None, "label-less text was reported or warned about")

    def test_paths_and_output_never_show_digits(self):
        import contextlib
        import io
        from unittest.mock import patch
        self.assertTrue(guard.masked(f"fixtures/{OTHER}.txt") == "fixtures/***.txt", "a path was not masked")
        out = io.StringIO()
        with patch.object(guard, "scan_tree", return_value=([("a.py", 3, "UID form")], [("b.bin", "skipped")])), \
                patch.object(guard, "load_denylist", return_value=(frozenset(), None)), \
                contextlib.redirect_stdout(out):
            self.assertTrue(guard.main([]) == 1, "a finding did not fail the check")
        self.assertTrue(out.getvalue() == "warning: b.bin: skipped\na.py:3: UID form (write 123456789 or the UID's "
                        "shape instead)\n1 finding(s)\n", "the report's wording changed")

    def test_commit_messages(self):
        log = f"aaaaaaaaaaaa\0subject\n\nUID：\n{OTHER}\n\0bbbbbbbbbbbb\0clean {FAKE}\n\0"
        self.assertTrue(guard.scan_log(log) == [("aaaaaaaaaa", 3, "UID form")], "a commit message UID was missed")
        self.assertTrue(guard.scan_log(f"cccc\0{OTHER}\n\0", frozenset({OTHER})) == [("cccc", 1, "denylisted UID")],
                        "a denylisted number in a commit message was missed")


@unittest.skipUnless(shutil.which("git"), "needs git")
class HistoryTests(unittest.TestCase):
    def test_a_literal_added_then_removed_is_still_found_in_the_outgoing_commits(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)

            def git(*args):
                subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
            git("init", "-q")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "test")
            (repo / "notes.txt").write_text("start\n", encoding="utf-8")
            git("add", "notes.txt")
            git("commit", "-q", "-m", "base")
            (repo / "notes.txt").write_text(f"start\nUID {OTHER}\n", encoding="utf-8")
            git("commit", "-q", "-am", "add")
            (repo / "notes.txt").write_text("start\n", encoding="utf-8")
            git("commit", "-q", "-am", "remove")
            with patch.object(guard, "ROOT", repo):
                found = guard.scan_commits("HEAD~2..HEAD")
                clean = guard.scan_commits("HEAD~1..HEAD")
        self.assertTrue(len(found) == 1 and found[0][2] == "UID form in notes.txt",
                        "a UID added in an outgoing commit and removed later was missed")
        self.assertTrue(clean == [], "a commit that only removes the line was reported")

    def test_utf16_files_and_file_names_in_outgoing_commits(self):
        import codecs
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)

            def git(*args):
                subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
            git("init", "-q")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "test")
            (repo / "a.txt").write_text("start\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-q", "-m", "base")
            (repo / "wide.txt").write_bytes(codecs.BOM_UTF16_LE + f"UID {OTHER}\n".encode("utf-16-le"))
            (repo / f"UID_{OTHER}.txt").write_text("", encoding="utf-8")
            git("add", ".")
            git("commit", "-q", "-m", "add")
            git("rm", "-q", "wide.txt", f"UID_{OTHER}.txt")
            git("commit", "-q", "-m", "remove")
            with patch.object(guard, "ROOT", repo):
                found = guard.scan_commits("HEAD~2..HEAD")
        rules = sorted(rule.split(" in ")[0] for _sha, _line, rule in found)
        self.assertTrue(rules == ["UID form", "UID form"], "a UTF-16 file or a file name in history was missed")

    def test_an_unreadable_file_is_reported(self):
        from unittest.mock import patch
        with patch.object(Path, "read_bytes", side_effect=PermissionError("denied")):
            found, _warning = guard.scan_file(Path("anything.txt"))
        self.assertTrue(found == [(0, "unreadable (PermissionError)")], "an unreadable file was skipped silently")


def local_denylist():
    """The local denylist's numbers (check_uid_literals.load_denylist); an AssertionError when it reports a problem
    (a tracked denylist, a malformed line): the tree and commit checks never run with it silently emptied."""
    numbers, problem = guard.load_denylist()
    if problem is not None:
        raise AssertionError("the local UID denylist has a problem: run scripts/android/check_uid_literals.py locally")
    return numbers


class DenylistProblemTests(unittest.TestCase):
    def test_a_denylist_problem_fails_the_tests(self):
        # Account review round 2, finding 8: the problem load_denylist reports was discarded and the tests passed.
        from unittest.mock import patch
        with patch.object(guard, "load_denylist", return_value=(frozenset(), "the UID denylist is tracked by git")):
            with self.assertRaises(AssertionError):
                local_denylist()
        with patch.object(guard, "load_denylist", return_value=(frozenset({OTHER}), None)):
            self.assertTrue(local_denylist() == frozenset({OTHER}), "a clean denylist was not used")


def _git_ok(*args) -> bool:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True).returncode == 0


def push_range() -> str:
    """The commits a push from this branch would add: origin/android-on-upstream..HEAD when that ref exists, else
    everything since upstream's main (upstream/main or origin/main), else the last commit (HEAD~1..HEAD, or HEAD alone
    in a one-commit shallow clone). CI passes its range to check_uid_literals.py --commits explicitly."""
    for ref in ("origin/android-on-upstream", "upstream/main", "origin/main"):
        if _git_ok("rev-parse", "--verify", "-q", ref) and _git_ok("merge-base", ref, "HEAD"):
            return f"{ref}..HEAD"
    return "HEAD~1..HEAD" if _git_ok("rev-parse", "--verify", "-q", "HEAD~1") else "HEAD"


@unittest.skipUnless((ROOT / ".git").exists() and shutil.which("git"), "needs a git checkout")
class TreeTests(unittest.TestCase):
    def test_no_tracked_file_holds_a_uid(self):
        findings, _warnings = guard.scan_tree(local_denylist())
        self.assertTrue(not findings, "a tracked file holds a UID: run scripts/android/check_uid_literals.py locally")

    def test_no_commit_message_in_the_push_range_holds_a_uid(self):
        found = guard.scan_commits(push_range(), local_denylist())
        self.assertTrue(not found, "a commit message holds a UID: run check_uid_literals.py --commits locally")


if __name__ == "__main__":
    unittest.main()

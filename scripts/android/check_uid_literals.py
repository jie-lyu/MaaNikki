"""No game UID in the repository: python scripts/android/check_uid_literals.py [--commits A..B]

The game shows the player's UID in the HUD's corner ("UID 123456789"); a real one must never be written into code,
tests, fixtures, docs or commit messages. Code, tests and docs use the documented fake UID FAKE_UID (123456789), or
write a UID by its shape. Checked, on the decoded text after NFKC normalisation (full-width digits, colons and spaces
count as their ASCII forms):

  1. the HUD form: the label "UID" (or OCR's "LID") as a word of its own (not the end of GUID or another word), then
     any run of whitespace (line breaks included), colons or hyphens, then 8-10 digits: any number other than
     FAKE_UID is reported, real or not;
  2. any bare run of 8-10 digits listed in the local denylist: the UIDs of the accounts actually played, one per line
     (# comments allowed), in an untracked file: $MAANIKKI_UID_DENYLIST, else .build/uid-denylist (.build/ is
     ignored by git). The repository holds no real UID in any form, not even a hash; CI has no denylist and checks the
     HUD form only. A denylist file that git tracks is itself reported.

Without arguments: every tracked text file (git ls-files), and every tracked file's name (NFKC-normalised, line 0).
UTF-8 (with or without BOM) and UTF-16/32 with a BOM are decoded; a file that looks like UTF-16 without a BOM (mostly
ASCII with NULs in its first 8 KB, or, whether or not it has a NUL, not plain UTF-8 and either decoding cleanly as
UTF-16 to text holding the label UID or LID or holding a label's own UTF-16 bytes) is decoded as such and scanned too
(with a warning); any other file with a NUL byte in its first 8 KB and no BOM is binary and skipped. In the name check the separators
/ \\ _ . read as spaces (UID_<digits>.png is caught without a denylist). With --commits A..B: the messages of those
commits instead (before a push: --commits origin/android-on-upstream..HEAD). Findings name the file (digit runs in its
name masked, full-width ones included) and line, or the commit, and the rule, never the digits. Exit status 1 when
anything is found or the denylist has a problem. scripts/test_android_uid_literals.py runs both checks in the offline suite.
"""
from __future__ import annotations

import argparse
import codecs
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
FAKE_UID = "123456789"  # the one UID code, tests and docs may write (docs/android-support-plan.md)
DENYLIST_ENV = "MAANIKKI_UID_DENYLIST"
DEFAULT_DENYLIST = ROOT / ".build" / "uid-denylist"
HUD_FORM = re.compile(r"(?<![0-9A-Za-z_])(?:UID|LID)[\s:\-]*([0-9]{8,10})(?![0-9])")
DIGIT_RUN = re.compile(r"(?<![0-9])[0-9]{8,10}(?![0-9])")
BINARY_PROBE = 8192
UTF16_WARNING = "looks like UTF-16 without a BOM; scanned as such (add a BOM or save it as UTF-8)"
# The labels' own bytes in BOM-less UTF-16 (ASCII and full-width forms; NFKC reads the full-width ones as ASCII).
LABEL_BYTES = tuple((encoding, label.encode(encoding)) for encoding in ("utf-16-le", "utf-16-be")
                    for label in ("UID", "LID", "\uff35\uff29\uff24", "\uff2c\uff29\uff24"))
BOMS = ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"), (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))


def normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def scan_text(text: str, denylist=frozenset()):
    """[(line number, rule)] for ``text``: "UID form" (rule 1) or "denylisted UID" (rule 2), at most one per line."""
    text = normal(text)
    found = {}
    for match in HUD_FORM.finditer(text):
        if match.group(1) != FAKE_UID:
            found.setdefault(text.count("\n", 0, match.start()) + 1, "UID form")
    if denylist:
        for match in DIGIT_RUN.finditer(text):
            if match.group(0) in denylist:
                found.setdefault(text.count("\n", 0, match.start()) + 1, "denylisted UID")
    return sorted(found.items())


def decode(data: bytes):
    """``(text, warning)``: text None for a binary file. Text that looks like UTF-16 without a BOM (mostly ASCII,
    every other byte zero) is decoded as UTF-16 of that byte order and scanned like any text, with a warning: it is
    never skipped (account review round 2, finding 8). So is BOM-less UTF-16 holding the label UID or LID that is
    not plain UTF-8 (utf16_with_label), whether or not its first 8 KB hold a NUL: mostly Chinese text (account narrow
    review, finding 1), a short all-full-width label and digits (no NUL at all), or an ASCII label after 4,096
    Chinese characters (its NULs past the probe; riding review, finding 4)."""
    for bom, encoding in BOMS:
        if data.startswith(bom):
            return data.decode(encoding, "replace"), None
    probe = data[:BINARY_PROBE]
    if b"\0" in probe:
        for zeros, chars, encoding in ((probe[1::2], probe[0::2], "utf-16-le"),
                                       (probe[0::2], probe[1::2], "utf-16-be")):
            text = sum(1 for byte in chars if byte in (9, 10, 13) or 32 <= byte < 127)
            if zeros.count(0) > 0.9 * max(len(zeros), 1) and text > 0.9 * max(len(chars), 1):
                return data.decode(encoding, "replace"), UTF16_WARNING
    if b"\0" not in data:
        try:
            return data.decode("utf-8"), None  # plain UTF-8 (UTF-16 of a label always has a NUL or invalid UTF-8)
        except UnicodeDecodeError:
            pass
    text = utf16_with_label(data)
    if text is not None:
        return text, UTF16_WARNING
    if b"\0" in probe:
        return None, None
    return data.decode("utf-8", "replace"), None


def utf16_with_label(data: bytes):
    """BOM-less ``data`` as UTF-16 text when it holds the label UID or LID: strict UTF-16 LE, then BE, decoding of
    the whole file whose text holds the label; else, for a file that is not clean UTF-16 throughout, the first
    label's own UTF-16 bytes (LABEL_BYTES) found anywhere (at an even offset if any), the file decoded in that byte
    order from that alignment (undecodable units replaced). None when neither finds a label."""
    even = data[:len(data) - len(data) % 2]
    for encoding in ("utf-16-le", "utf-16-be"):
        try:
            text = even.decode(encoding)
        except UnicodeDecodeError:
            continue
        if re.search("UID|LID", normal(text)):
            return text
    found = [(at, encoding) for encoding, label in LABEL_BYTES for at in (data.find(label),) if at >= 0]
    if not found:
        return None
    # An aligned label first: a BE "\0U\0I\0D" also reads as an LE "U\0I\0D\0" one byte later, and the reverse.
    at, encoding = min(found, key=lambda item: (item[0] % 2, item[0]))
    chunk = data[at % 2:]
    return chunk[:len(chunk) - len(chunk) % 2].decode(encoding, "replace")


def masked(name: str) -> str:
    """``name`` (NFKC-normalised: full-width digits count as digits) with every digit run of 8 or more masked (a
    file named after a UID is reported without it)."""
    return re.sub(r"\d{8,}", "***", normal(name))


def scan_file(path: Path, denylist=frozenset()):
    """``(findings, warning)`` for one file: findings [(line, rule)]."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:  # deleted in the working tree
        return [], None
    except OSError as error:  # unreadable: reported, never silently skipped
        return [(0, f"unreadable ({type(error).__name__})")], None
    text, warning = decode(data)
    return ([] if text is None else scan_text(text, denylist)), warning


def scan_name(name: str, denylist=frozenset()):
    """[(line, rule)] for a file name (scan_text over it, NFKC-normalised; its path and file-name separators / \\ _ .
    read as spaces, so a UID label in a folder name and the digits in the file's are seen together, and UID_<digits>
    or shot_UID-<digits> is caught without a denylist: account narrow review, finding 2)."""
    return scan_text(re.sub(r"[/\\_.]", " ", normal(name)), denylist)


def _git(*args) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def tracked_files():
    return [name for name in _git("ls-files", "-z").decode("utf-8").split("\0") if name]


def load_denylist(path=None):
    """``(numbers, problem)``: the local denylist's numbers (empty without the file) and a problem to report (the file
    tracked by git, or a line that is no 8-10 digit number) or None."""
    path = Path(path or os.environ.get(DENYLIST_ENV) or DEFAULT_DENYLIST)
    if not path.is_file():
        return frozenset(), None
    try:
        relative = path.resolve().relative_to(ROOT.resolve())
        if _git("ls-files", "--", str(relative)).strip():
            return frozenset(), "the UID denylist is tracked by git (it must stay untracked)"
    except (ValueError, OSError, subprocess.CalledProcessError):
        pass  # outside the repository, or no git: nothing to be tracked
    numbers = set()
    for line in normal(path.read_text(encoding="utf-8-sig", errors="replace")).splitlines():
        entry = line.split("#", 1)[0].strip()
        if not entry:
            continue
        if not re.fullmatch(r"[0-9]{8,10}", entry):
            return frozenset(), "a line of the UID denylist is no 8-10 digit number"
        numbers.add(entry)
    return frozenset(numbers), None


def scan_tree(denylist=frozenset()):
    """``(findings, warnings)`` over every tracked text file as it is in the working tree: findings [(path, line,
    rule)], warnings [(path, text)], paths masked."""
    findings, warnings = [], []
    for name in tracked_files():
        findings += [(masked(name), 0, f"{rule} in the file name") for _line, rule in scan_name(name, denylist)]
        found, warning = scan_file(ROOT / name, denylist)
        findings += [(masked(name), line, rule) for line, rule in found]
        if warning:
            warnings.append((masked(name), warning))
    return findings, warnings


def scan_log(output: str, denylist=frozenset()):
    """[(commit, line, rule)] over ``git log --format=%H%x00%B%x00`` output."""
    found = []
    parts = output.split("\0")
    for sha, message in zip(parts[0::2], parts[1::2]):
        found += [(sha.strip()[:10], line, rule) for line, rule in scan_text(message, denylist)]
    return found


def scan_commits(revisions: str, denylist=frozenset()):
    """[(commit, line, rule)] over the commits in ``revisions`` (e.g. origin/android-on-upstream..HEAD): their
    messages, and for each commit every path it adds or changes (``git diff-tree``, renames as additions): the
    path's name, and the file's content in that commit decoded like a tracked file (scan_file's rules, UTF-16
    included). A literal added in one outgoing commit and removed by a later one is still found in the history a
    push would publish."""
    found = scan_log(_git("log", "--format=%H%x00%B%x00", revisions).decode("utf-8", "replace"), denylist)
    for sha in _git("rev-list", revisions).decode("ascii").split():
        # A merge is compared with its first parent (-m --first-parent), so what its resolution adds is scanned too.
        listing = _git("diff-tree", "--root", "-m", "--first-parent", "--no-commit-id", "-r", "--no-renames", "-z",
                       "--name-status", sha)
        fields = [field for field in listing.decode("utf-8", "surrogateescape").split("\0") if field]
        for status, name in zip(fields[0::2], fields[1::2]):
            if status.startswith("D"):
                continue  # a deletion adds nothing (the commit that added the path is scanned)
            for _line, rule in scan_name(name, denylist):
                found.append((sha[:10], 0, f"{rule} in the name of {masked(name)}"))
            text, _warning = decode(_git("cat-file", "blob", f"{sha}:{name}"))
            if text is None:
                continue  # binary
            for line, rule in scan_text(text, denylist):
                found.append((sha[:10], line, f"{rule} in {masked(name)}"))
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Report game UIDs written into the repository (never the digits).")
    parser.add_argument("--commits", metavar="A..B",
                        help="scan these commits (messages, added lines and file names) instead of the tracked files")
    args = parser.parse_args(argv)
    denylist, problem = load_denylist()
    if args.commits:
        findings, warnings = scan_commits(args.commits, denylist), []
    else:
        findings, warnings = scan_tree(denylist)
    for where, text in warnings:
        print(f"warning: {where}: {text}")
    if problem:
        print(f"problem: {problem}")
    for where, line, rule in findings:
        print(f"{where}:{line}: {rule} (write {FAKE_UID} or the UID's shape instead)")
    print(f"{len(findings)} finding(s)" if findings else "no UID literal found")
    return 1 if findings or problem else 0


if __name__ == "__main__":
    sys.exit(main())

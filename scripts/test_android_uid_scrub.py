"""The UID scrub (agent/android/uid_scrub.py: scrub, uid_shaped and their patterns) and the account record path
(agent/android/account_paths.py: record_path and its key form), two refactor leaves moved verbatim out of
android.account, which re-exports them: python/python.exe -B scripts/test_android_uid_scrub.py. Each name is defined
once, every product reader imports it from its leaf at top level (none through account, none inside a function), and
every place that writes, shows, types or keeps text still passes it through the scrub or the UID refusal (checked over
a corpus generated from a seed, and shown to fail when a reader bypasses it). No device, no frames; digit runs are
slices of the digits 0-9 in order, the UID placeholder is 123456789."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import random
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android_test_support.data_root import use_temporary_data_root  # noqa: E402

DATA = Path(use_temporary_data_root())

from android import account, account_paths, claim_records, crystal_route, crystal_scan, far_bar  # noqa: E402
from android import lookbook, messages, name_only_note, pages, redeem, route_resume, runtime, session  # noqa: E402
from android import uid_scrub  # noqa: E402
from android.target import UnsupportedInput  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402

PACKAGE = ROOT / "agent" / "android"
SCRUB_NAMES = ("UID_LIKE", "UID_MASK", "UID_CODE", "uid_shaped", "scrub")
PATH_NAMES = ("KEY_HEX", "KEY_FORM", "ACCOUNTS_DIR", "record_path")
# Each product reader and the names it holds from a leaf (module global -> the leaf's name).
READERS = {
    messages: {"scrub": "scrub"}, session: {"scrub": "scrub"}, runtime: {"redact": "scrub", "uid_shaped": "uid_shaped"},
    pages: {"uid_shaped": "uid_shaped"}, redeem: {"uid_shaped": "uid_shaped", "record_path": "record_path"},
    claim_records: {"record_path": "record_path"}, crystal_route: {"record_path": "record_path"},
    crystal_scan: {"record_path": "record_path"}, far_bar: {"record_path": "record_path"},
    lookbook: {"record_path": "record_path"}, name_only_note: {"record_path": "record_path"},
    route_resume: {"record_path": "record_path"},
}
UID_REFUSAL = "要输入的文字像游戏 UID，没有输入，也没有写进输入记录。"


def corpus(seed=20261214, mixed=300):
    """Texts around every bound of the scrub: digit runs of 0-13 (slices of 0-9 in order) behind labels and beside
    letters, separators and CJK, some in full width, and strings of several runs."""
    rng = random.Random(seed)
    cyc = "".join(str(d) for d in range(10)) * 3

    def run(n):
        k = rng.randrange(10)
        return cyc[k:k + n]
    prefixes = ["", "UID", "UID ", "UID:", "UID：", "UID - ", "LID", "lid:", "uid", "Uid: ", "UID_", "uid_", "uid _",
                "GUID_", "fluid ", "valid ", "D", "d", "D-", "D_", "shot_d", "xD", "a", "x-", "_", "账号：", "/logs/uid"]
    suffixes = ["", "a", "号", "-", "_", ".", ".png", "/", " ", "：", "D"]
    texts = [p + run(n) + s for n in range(14) for p in prefixes for s in suffixes]
    full = str.maketrans("0123456789DUIL", "０１２３４５６７８９ＤＵＩＬ")
    texts += [t.translate(full) for t in texts if rng.random() < 0.2]
    for _ in range(mixed):
        texts.append(rng.choice([" ", "/", "_", "账号", "\n", ""]).join(
            rng.choice(prefixes) + run(rng.choice([3, 8, 9, 10, 11])) + rng.choice(suffixes) for _ in range(3)))
    return texts


TEXTS = corpus()
VALUES = TEXTS[::50] + [None, "", 0, True, False, 12345678, 123456789, -1234567890, 12345678901, 1.5,
                        {"UID 123456789": [("D123456789", [0, 700, 90, 18])], "n": 123456789, (1,): {"x": "1234567"}},
                        ("123456789", ["uid_123456789"]), {"123456789"}]


def defs_and_assigns(path):
    names = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names += [n.id for target in targets for n in ast.walk(target) if isinstance(n, ast.Name)]
    return names


def imports(path, top):
    """``(module, name)`` of every import at module level (top) or inside a function (not top); relative modules are
    resolved inside the package."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    body = set(map(id, tree.body))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)) or (id(node) in body) != top:
            continue
        if isinstance(node, ast.Import):
            found += [(alias.name, None) for alias in node.names]
        else:
            module = ("android." + (node.module or "")).rstrip(".") if node.level else node.module
            found += [(module, alias.name) for alias in node.names]
    return found


class LeafTests(unittest.TestCase):
    def test_account_and_every_reader_hold_the_one_object(self):
        for name in SCRUB_NAMES:
            self.assertIs(getattr(account, name), getattr(uid_scrub, name), name)
        for name in PATH_NAMES:
            self.assertIs(getattr(account, name), getattr(account_paths, name), name)
        for module, held in READERS.items():
            for local, name in held.items():
                leaf = uid_scrub if name in SCRUB_NAMES else account_paths
                self.assertIs(getattr(module, local), getattr(leaf, name), (module.__name__, local))

    def test_each_name_is_defined_once_in_its_leaf(self):
        where = {}
        for path in sorted(PACKAGE.glob("*.py")):
            for name in defs_and_assigns(path):
                where.setdefault(name, []).append(path.stem)
        for name in SCRUB_NAMES:
            self.assertEqual(where[name], ["uid_scrub"], name)
        for name in ("KEY_HEX", "KEY_FORM", "record_path"):
            self.assertEqual(where[name], ["account_paths"], name)
        self.assertEqual(where["ACCOUNTS_DIR"], ["account_paths", "device"])  # device's own copy, as before
        self.assertEqual(where["KEY_SALT"], ["account"])  # the key is made from the UID in account only
        self.assertEqual(where["account_key"], ["account"])

    def test_the_leaves_import_only_what_they_need(self):
        self.assertEqual(sorted(imports(PACKAGE / "uid_scrub.py", True)),
                         [("__future__", "annotations"), ("android.hud_layout", "UID_PREFIX"), ("re", None)])
        self.assertEqual(imports(PACKAGE / "uid_scrub.py", False), [("unicodedata", None), ("unicodedata", None)])
        self.assertEqual(sorted(imports(PACKAGE / "account_paths.py", True)),
                         [("__future__", "annotations"), ("pathlib", "Path"), ("re", None)])
        self.assertEqual(imports(PACKAGE / "account_paths.py", False), [])

    def test_no_reader_takes_these_names_from_account_or_inside_a_function(self):
        moved = set(SCRUB_NAMES + PATH_NAMES)
        for path in sorted(PACKAGE.glob("*.py")):
            if path.stem in ("account", "uid_scrub", "account_paths"):
                continue
            for top in (True, False):
                for module, name in imports(path, top):
                    self.assertFalse(module in ("android.account", "account") and name in moved, (path.stem, name))
                    self.assertFalse(not top and name in moved, (path.stem, module, name))
                    self.assertFalse(not top and module in ("android.uid_scrub", "android.account_paths"), path.stem)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "account":
                    self.assertNotIn(node.attr, moved, path.stem)
        for module, held in READERS.items():
            top = imports(PACKAGE / (module.__name__.split(".")[-1] + ".py"), True)
            for name in set(held.values()):
                leaf = "android.uid_scrub" if name in SCRUB_NAMES else "android.account_paths"
                self.assertIn((leaf, name), top, module.__name__)


def routing_failures(mods):
    """The routing checks over the corpus with ``mods`` (module name -> module, mutants included); the names of the
    checks that do not hold."""
    failed = set()
    scrub, shaped = uid_scrub.scrub, uid_scrub.uid_shaped
    m, s, r, p, d = (mods[n] for n in ("messages", "session", "runtime", "pages", "redeem"))
    if any(m.redact(x) != scrub(x) for x in VALUES) or any(s._redact(x) != scrub(x) for x in VALUES):
        failed.add("redact")
    written, shown = [], []
    fake = types.SimpleNamespace(stopped=False, context=types.SimpleNamespace(
        run_task=lambda node, override: shown.append(override["MaaNikki_Daily_Message"]["focus"]["Node.Action.Starting"])))
    with patch.object(r, "write_message", lambda text, display: written.append((text, display)) or True):
        for i in range(0, len(TEXTS) - 1, 2):
            r.AndroidRuntime.log(fake, TEXTS[i], ui_text=TEXTS[i + 1])
    if written != [(scrub(a), scrub(b)) for a, b in zip(TEXTS[0:-1:2], TEXTS[1::2])] or shown != [b for _, b in written if b]:
        failed.add("runtime.log")
    typed = []
    rt = types.SimpleNamespace(input_text=lambda text, **kw: typed.append(text) or True)
    for x in TEXTS:
        try:
            p.send_text(rt, x, None, not_after=1.0)
        except UnsupportedInput as error:
            if str(error) != UID_REFUSAL:
                failed.add("send_text")
        try:
            r.AndroidRuntime.input_text(fake, x, source_frame=None, not_after=None)
        except Exception as error:  # noqa: BLE001 (past the refusal: the missing deadline)
            if (str(error) == UID_REFUSAL) != shaped(x):
                failed.add("input_text")
        else:  # without a deadline nothing may go through, a UID least of all
            failed.add("input_text")
    if typed != [x for x in TEXTS if not shaped(x)]:
        failed.add("send_text")
    pairs = [(x, i % 2 == 0) for i, x in enumerate(TEXTS)]
    if d.without_uids(pairs) != ([pair for pair in pairs if not shaped(pair[0])], sum(map(shaped, TEXTS))):
        failed.add("without_uids")
    record = d.Record(Path(DATA) / "redeem-check", "0123456789abcdef")
    for x in TEXTS[::17]:
        try:
            record.record(x, "redeemed")
            kept = True
        except ValueError:
            kept = False
        if kept and shaped(x.strip()):
            failed.add("redeem.record")
    return failed


class RoutingTests(unittest.TestCase):
    MODS = {"messages": messages, "session": session, "runtime": runtime, "pages": pages, "redeem": redeem}

    def test_every_reader_passes_text_through_the_scrub(self):
        self.assertTrue(sum(map(uid_scrub.uid_shaped, TEXTS)) > 1000)  # the corpus has both kinds
        self.assertTrue(sum(not uid_scrub.uid_shaped(x) for x in TEXTS) > 1000)
        self.assertEqual(routing_failures(self.MODS), set())

    def test_message_files_and_evidence_are_scrubbed(self):
        texts = TEXTS[::23]
        for text in texts:
            self.assertTrue(messages.write_message(text, text, report=None))
        written = [json.loads(line) for path in sorted((DATA / "logs").rglob("*.log"))
                   for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(w["message"], w["display"]) for w in written[-len(texts):]],
                         [(uid_scrub.scrub(t), uid_scrub.scrub(t)) for t in texts])
        with messages.message_scope("UID 123456789"):  # the action and the report fields too
            self.assertTrue(messages.write_message("账号：123456789", "D123456789", report="uid_123456789"))
        last = [line for path in sorted((DATA / "logs").rglob("*.log"))
                for line in path.read_text(encoding="utf-8").splitlines()][-1]
        self.assertIn("[[REPORT]]", last)
        self.assertNotIn("123456789", last)
        evidence = session.AndroidEvidence()
        evidence.observe("k", text="UID 123456789", rows=["D123456789"])
        self.assertNotIn("123456789", json.dumps(list(evidence.observations), ensure_ascii=False))
        evidence.save("stage", "账号：123456789", details={"uid_123456789": ["123456789"]})
        saved = [path.read_text(encoding="utf-8") for path in (DATA / "logs").rglob("*.json")]
        self.assertTrue(saved and all("123456789" not in text for text in saved))

    def test_a_reader_that_bypasses_the_scrub_is_caught(self):
        bypass = [
            ("redact", "messages", Mutation("redact", "return scrub(value)", "return value")),
            ("redact", "session", Mutation("_redact", "return scrub(value)", "return value")),
            ("runtime.log", "runtime", Mutation("AndroidRuntime.log", "text, ui_text = redact(text), redact(ui_text)")),
            ("input_text", "runtime", Mutation("AndroidRuntime.input_text", "uid_shaped(text)", "False")),
            ("send_text", "pages", Mutation("send_text", "uid_shaped(text)", "False")),
            ("without_uids", "redeem", Mutation("without_uids", "not uid_shaped(code)", "True")),
            ("redeem.record", "redeem", Mutation("Record.record", "uid_shaped(clean)")),
        ]
        for check, file, mutation in bypass:
            name = "uid_scrub_mutant_" + file
            try:
                mods = dict(self.MODS, **{file: load(file, name, mutation)})
                self.assertIn(check, routing_failures(mods), check)
            finally:
                sys.modules.pop(name, None)


class RuleTests(unittest.TestCase):
    # The bounds of the scrub and of the UID refusal, pinned on fixed texts (placeholder digits only).
    MASKED = ["123456789", "12345678", "1234567890", "UID 123", "UID：123456789", "uid_123456789", "uid _123456789",
              "D123456789", "d-12345678", "shot_d123456789.png", "１２３４５６７８９", "账号：123456789", "/logs/uid123/",
              "a 123456789.", "(123456789)"]
    KEPT = ["1234567", "12345678901", "x123456789", "123456789x", "a-123456789", "123456789_a", "GUID_123456789",
            "valid 2024", "fluid 300", "UID 12", "0123456789abcdef", ""]

    def test_scrub_masks_and_keeps(self):
        for text in self.MASKED:
            self.assertIn(account.UID_MASK, uid_scrub.scrub(text), text)
            self.assertNotIn("1234", uid_scrub.scrub(text), text)
        for text in self.KEPT:
            self.assertEqual(uid_scrub.scrub(text), text, text)
        self.assertEqual(uid_scrub.scrub([12345678, 1234567890, -1234567890, 1234567, 12345678901, True, {123456789: ("x",)}]),
                         ["UID ***", "UID ***", "UID ***", 1234567, 12345678901, True, {"UID ***": ("x",)}])

    def test_uid_shaped_bounds(self):
        for text in ["123456789", "12345678", "1234567890", "UID 123", "D 123456789", "１２３４５６７８９", "lid:123"]:
            self.assertTrue(uid_scrub.uid_shaped(text), text)
        for text in ["1234567", "12345678901", "x123456789", "UID 12", None, "", "ABCD-EFGH"]:
            self.assertFalse(uid_scrub.uid_shaped(text), text)

    def test_weakened_rules_are_caught(self):
        weakened = [Mutation("scrub", "UID_LIKE.sub(UID_MASK, normal)", "normal"),
                    Mutation("scrub", "8 <= len(str(abs(value))) <= 10", "8 <= len(str(abs(value))) <= 9"),
                    Mutation("uid_shaped", 'unicodedata.normalize("NFKC", str(text or ""))', 'str(text or "")')]
        for mutation in weakened:
            try:
                mutant = load("uid_scrub", "uid_scrub_rule_mutant", mutation)
                with patch.object(uid_scrub, "scrub", mutant.scrub), patch.object(uid_scrub, "uid_shaped", mutant.uid_shaped):
                    with self.assertRaises(AssertionError, msg=str(mutation)):
                        self.test_scrub_masks_and_keeps()
                        self.test_uid_shaped_bounds()
            finally:
                sys.modules.pop("uid_scrub_rule_mutant", None)


if __name__ == "__main__":
    unittest.main()

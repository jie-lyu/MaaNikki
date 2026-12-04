"""Upstream's own tests give the same outcome with the Android work as without it.

    python scripts/android/upstream_tests.py run --root DIR --out FILE.json [--python PY]
    python scripts/android/upstream_tests.py rust-run --crate DIR/client/src-tauri --out FILE.json
    python scripts/android/upstream_tests.py compare BASE.json HEAD.json [--require-ran FILE] [--clean-when-empty FILE]
        [--allow-added PREFIX]

``run`` executes every upstream test file under DIR/scripts (test_*.py and test_*.cjs, except test_android_*; .cjs with
``node --test`` and its JUnit reporter), each in its own process, and records one outcome per test id (ok, fail, error, skip,
expected-failure, unexpected-success; each failing subtest under its own id), plus per file the number of tests run
(or the import error with its cause) and the process exit status. The .cjs tests need the client's node_modules
(pnpm install in DIR/client); without them the file runs no named test, which ``compare --require-ran`` rejects. Upstream has known
failures on some hosts (many of its tests are Windows-only); what matters is that DIR at the merge base and DIR at
this branch's head give identical records. ``compare`` prints every difference and exits 1 if there is one.
``--allow-added PREFIX`` (e.g. ``rust::commands::android_``, the Android client tests, which exist only at the head)
compares upstream's own tests only: a test id absent at the base and starting with PREFIX is listed as an addition, not
a difference, if it passed (an added test that did not pass is a difference), and its file's ``ran:N`` count at the head
is taken without the additions; every other id must be identical.
Output is ASCII JSON.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

def junit_outcomes(xml_text: str, file_names):
    """{test name: outcome} from ``node --test --test-reporter=junit`` output, and the number of test cases that
    actually ran (not skipped or TODO). A case is named under its enclosing suites; a name that occurs more than once
    under the same parents gets "#2", "#3"... appended. The file-level wrapper node reports when a file fails before
    registering tests is no test case."""
    import xml.etree.ElementTree as ElementTree
    results, seen, ran = {}, {}, 0
    try:
        tree = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        return {"<junit>": "unparseable"}, 0

    def visit(element, parents):
        nonlocal ran
        for child in element:
            if child.tag == "testsuite":
                visit(child, [*parents, child.get("name", "")])
            elif child.tag == "testcase":
                name = child.get("name", "")
                if name in file_names:
                    continue
                full = " > ".join([*parents, name])
                seen[full] = seen.get(full, 0) + 1
                key = full if seen[full] == 1 else f"{full} #{seen[full]}"
                if child.find("skipped") is not None:
                    results[key] = "skip"
                elif child.find("failure") is not None or child.find("error") is not None:
                    results[key] = "fail"
                    ran += 1
                else:
                    results[key] = "ok"
                    ran += 1
    visit(tree, [])
    return results, ran


HARNESS = r"""
import importlib.util, json, os, re, sys, traceback, unittest
path, out, root = sys.argv[1], sys.argv[2], sys.argv[3]
outcomes = {}
subtest_counts = {}
started = set()
class Recorder(unittest.TextTestResult):
    def startTest(self, test):
        super().startTest(test)
        started.add(test.id())
    def _put(self, test, value):
        outcomes[test.id()] = value
    def addSuccess(self, test):
        super().addSuccess(test); self._put(test, "ok")
    def addFailure(self, test, err):
        super().addFailure(test, err); self._put(test, "fail")
    def addError(self, test, err):
        super().addError(test, err); self._put(test, "error")
    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        parent = getattr(test, "test_case", None)
        if parent is not None:  # a skipped subtest takes its ordinal like any other subtest
            number = subtest_counts[parent.id()] = subtest_counts.get(parent.id(), 0) + 1
            outcomes["%s [subtest %d]" % (parent.id(), number)] = "skip"
        else:
            self._put(test, "skip")
    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err); self._put(test, "expected-failure")
    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test); self._put(test, "unexpected-success")
    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        # Every subtest invocation (successes too) under its parent id and its ordinal within that test (its
        # printed parameters can hold object addresses or temporary paths that differ between runs): moving a
        # failure between two subtests that print alike still changes the record.
        number = subtest_counts[test.id()] = subtest_counts.get(test.id(), 0) + 1
        kind = "ok" if err is None else "fail" if issubclass(err[0], test.failureException) else "error"
        outcomes["%s [subtest %d]" % (test.id(), number)] = kind
        if err is not None:
            self._put(test, kind)
try:
    sys.argv = [path]
    spec = importlib.util.spec_from_file_location("upstream_test_module", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
except BaseException as error:
    traceback.print_exc()
    # The whole cause, with only this checkout's root replaced (it differs between the two checkouts).
    chain, seen_errors, current = [], set(), error
    while current is not None and id(current) not in seen_errors:
        seen_errors.add(id(current))
        chain.append(type(current).__name__ + ": " + str(current))
        if current.__cause__ is not None:
            current = current.__cause__
        else:
            current = None if current.__suppress_context__ else current.__context__
    detail = " ".join(" <- ".join(chain).replace("\\", "/").split())
    clean_root = os.path.abspath(root).replace("\\", "/")
    if clean_root:
        detail = detail.replace(clean_root, "<root>")
    outcomes["<file>"] = "import-error:" + type(error).__name__ + ":" + detail
    status = 2
else:
    result = unittest.TextTestRunner(resultclass=Recorder, verbosity=0, stream=sys.stderr).run(suite)
    # Cases that started and were not skipped as a whole (a skipped class fixture is no case that started).
    whole_skips = {test.id() for test, _ in result.skipped if getattr(test, "test_case", None) is None}
    executed = len(started - whole_skips)
    outcomes["<file>"] = "ran:%d" % executed
    status = 0 if result.wasSuccessful() else 1
with open(out, "w", encoding="ascii") as handle:
    json.dump(outcomes, handle, sort_keys=True)
sys.exit(status)
"""


def test_files(root: Path):
    scripts = root / "scripts"
    python = sorted(path for path in scripts.glob("test_*.py") if not path.name.startswith("test_android_"))
    node = sorted(path for path in scripts.glob("test_*.cjs") if not path.name.startswith("test_android_"))
    return python, node


def run(root: Path, out: Path, python: str, timeout: int) -> int:
    root, out = root.resolve(), out.resolve()
    (root / ".build").mkdir(exist_ok=True)  # several upstream tests make temporary folders under it
    results = {}
    env = {**os.environ, "PYTHONUTF8": "1", "MAAFW_BINARY_PATH": str(root / "maafw")}
    env.pop("PI_CONTROLLER", None)
    python_files, node_files = test_files(root)
    scratch = out.with_suffix(".part.json")
    for path in python_files:
        name = path.relative_to(root).as_posix()
        scratch.unlink(missing_ok=True)
        try:
            completed = subprocess.run([python, "-B", "-c", HARNESS, str(path), str(scratch), str(root)], cwd=root, env=env,
                                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       timeout=timeout)
            code = completed.returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
        if scratch.is_file():
            for test_id, outcome in json.loads(scratch.read_text(encoding="ascii")).items():
                results[f"{name}::{test_id}"] = outcome
        else:
            results[f"{name}::<file>"] = "no-result"
        results[f"{name}::<exit>"] = str(code)
        print(f"{name}: exit {code}", flush=True)
    scratch.unlink(missing_ok=True)
    node = shutil.which("node")
    for path in node_files:
        name = path.relative_to(root).as_posix()
        if node is None:
            results[f"{name}::<file>"] = "ran:0"
            results[f"{name}::<exit>"] = "no-node"
            continue
        try:
            completed = subprocess.run([node, "--test", "--test-reporter=junit", str(path)], cwd=root, env=env,
                                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       timeout=timeout)
            code, output = completed.returncode, completed.stdout
        except subprocess.TimeoutExpired:
            code, output = "timeout", ""
        cases, named = junit_outcomes(output, {str(path), path.as_posix(), name})
        for case, outcome in cases.items():
            results[f"{name}::{case}"] = outcome
        results[f"{name}::<file>"] = f"ran:{named}"
        results[f"{name}::<exit>"] = str(code)
        print(f"{name}: exit {code}, {named} named tests", flush=True)
    out.write_text(json.dumps(results, indent=1, sort_keys=True), encoding="ascii")
    counts = {}
    for outcome in results.values():
        counts[outcome.split(":")[0]] = counts.get(outcome.split(":")[0], 0) + 1
    print(f"{len(results)} outcomes: {json.dumps(counts, sort_keys=True)} -> {out}")
    return 0


RUST_LINE = re.compile(r"^test (\S+)(?: - should panic)? \.\.\. (ok|FAILED|ignored)\b")


def rust_run(crate: Path, out: Path, timeout: int) -> int:
    """``cargo test --locked --lib`` in ``crate``: one outcome per test name, plus the exit status."""
    try:
        completed = subprocess.run(["cargo", "test", "--locked", "--lib"], cwd=crate, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=timeout)
        code, output = completed.returncode, completed.stdout
    except subprocess.TimeoutExpired:
        code, output = "timeout", ""
    results = {}
    for line in output.splitlines():
        match = RUST_LINE.match(line)
        if match:
            results[f"rust::{match.group(1)}"] = {"ok": "ok", "FAILED": "fail", "ignored": "skip"}[match.group(2)]
    results["rust::<file>"] = f"ran:{sum(1 for value in results.values() if value != 'skip')}"
    results["rust::<exit>"] = str(code)
    out.resolve().write_text(json.dumps(results, indent=1, sort_keys=True), encoding="ascii")
    print(f"{len(results) - 2} Rust tests, exit {code} -> {out}")
    return 0


def compare(base: Path, head: Path, require_ran=(), clean_when_empty=(), allow_added=()) -> int:
    before = json.loads(base.read_text(encoding="ascii"))
    after = json.loads(head.read_text(encoding="ascii"))
    differences = []
    added = {test_id: outcome for test_id, outcome in after.items()
             if test_id not in before and not test_id.endswith(("::<file>", "::<exit>"))
             and any(test_id.startswith(prefix) for prefix in allow_added)}
    for test_id, outcome in sorted(added.items()):
        if outcome != "ok":
            differences.append(f"  {test_id}: added, {outcome}")
    after = {test_id: outcome for test_id, outcome in after.items() if test_id not in added}
    for name in sorted({test_id.split("::", 1)[0] for test_id in added}):
        key, value = f"{name}::<file>", str(after.get(f"{name}::<file>", ""))
        if value.startswith("ran:") and value[4:].isdigit():
            ran = sum(1 for test_id, outcome in added.items()
                      if test_id.split("::", 1)[0] == name and outcome != "skip")
            after[key] = f"ran:{int(value[4:]) - ran}"
    for name in clean_when_empty:
        # Zero tests on both sides is parity only if the head's run exited cleanly: two failed builds (e.g. a
        # cfg(test) compile error on both sides) would otherwise compare equal.
        ran, code = str(after.get(f"{name}::<file>", "")), str(after.get(f"{name}::<exit>", ""))
        if ran == "ran:0" and code != "0":
            differences.append(f"  {name}: ran no test at the head and exited {code or 'absent'}")
    for name in require_ran:
        for label, record in (("base", before), ("head", after)):
            value = str(record.get(f"{name}::<file>", ""))
            if not (value.startswith("ran:") and value[4:].isdigit() and int(value[4:]) > 0):
                differences.append(f"  {name}: ran no test at the {label} ({value or 'absent'})")
    for test_id in sorted(set(before) | set(after)):
        if before.get(test_id) != after.get(test_id):
            differences.append(f"  {test_id}: {before.get(test_id, 'absent')} -> {after.get(test_id, 'absent')}")
    if allow_added:
        print(f"{len(added)} added test(s) under {', '.join(allow_added)} left out of the comparison")
    print(f"{len(before)} outcomes at the base, {len(after)} at the head, {len(differences)} different")
    print("\n".join(differences))
    return 1 if differences else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--root", type=Path, required=True)
    run_parser.add_argument("--out", type=Path, required=True)
    run_parser.add_argument("--python", default=sys.executable)
    run_parser.add_argument("--timeout", type=int, default=600, help="seconds per test file")
    rust_parser = sub.add_parser("rust-run")
    rust_parser.add_argument("--crate", type=Path, required=True, help="client/src-tauri of the checkout")
    rust_parser.add_argument("--out", type=Path, required=True)
    rust_parser.add_argument("--timeout", type=int, default=3600)
    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("base", type=Path)
    compare_parser.add_argument("head", type=Path)
    compare_parser.add_argument("--require-ran", action="append", default=[], metavar="FILE",
                                help="test file (e.g. scripts/test_task_restart.cjs) that must run tests on both sides")
    compare_parser.add_argument("--clean-when-empty", action="append", default=[], metavar="FILE",
                                help="test file (e.g. rust) whose head run must exit 0 when it ran no test")
    compare_parser.add_argument("--allow-added", action="append", default=[], metavar="PREFIX",
                                help="test ids absent at the base under this prefix are additions, not differences, "
                                     "when they passed")
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(args.root, args.out, args.python, args.timeout)
    if args.command == "rust-run":
        return rust_run(args.crate, args.out, args.timeout)
    return compare(args.base, args.head, args.require_ran, args.clean_when_empty, args.allow_added)


if __name__ == "__main__":
    sys.exit(main())

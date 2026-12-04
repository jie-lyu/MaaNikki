"""Upstream's own tests give the same outcome with the Android work as without it.

    python scripts/android/upstream_tests.py run --root DIR --out FILE.json [--python PY]
    python scripts/android/upstream_tests.py compare BASE.json HEAD.json

``run`` executes every upstream test file under DIR/scripts (test_*.py except test_android_*, and test_*.cjs with
``node --test``), each in its own process, and records one outcome per test id (ok, fail, error, skip,
expected-failure, unexpected-success; each failing subtest under its own id), plus per file the number of tests run
(or the import error with its cause) and the process exit status. The .cjs tests need the client's node_modules
(pnpm install in DIR/client); without them the file runs no named test, which ``compare --require-ran`` rejects. Upstream has known
failures on some hosts (many of its tests are Windows-only); what matters is that DIR at the merge base and DIR at
this branch's head give identical records. ``compare`` prints every difference and exits 1 if there is one.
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

# A TAP result line of node --test (any nesting): "ok 3 - name" / "not ok 4 - name # comment".
TAP_LINE = re.compile(r"^\s*(not )?ok (\d+) - (.*?)(?: # .*)?$")

HARNESS = r"""
import importlib.util, json, re, sys, traceback, unittest
path, out = sys.argv[1], sys.argv[2]
outcomes = {}
class Recorder(unittest.TextTestResult):
    def _put(self, test, value):
        outcomes[test.id()] = value
    def addSuccess(self, test):
        super().addSuccess(test); self._put(test, "ok")
    def addFailure(self, test, err):
        super().addFailure(test, err); self._put(test, "fail")
    def addError(self, test, err):
        super().addError(test, err); self._put(test, "error")
    def addSkip(self, test, reason):
        super().addSkip(test, reason); self._put(test, "skip")
    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err); self._put(test, "expected-failure")
    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test); self._put(test, "unexpected-success")
    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            kind = "fail" if issubclass(err[0], test.failureException) else "error"
            # each failing subtest under its own id (parameters included, object addresses removed)
            outcomes[re.sub(r" at 0x[0-9A-Fa-f]+", "", subtest.id())] = kind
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
    # The cause, without paths or line numbers that differ between checkouts.
    detail = str(error).replace("\\", "/").split("\n")[0]
    for root in sys.path[:3]:
        detail = detail.replace(root.replace("\\", "/"), "<root>")
    outcomes["<file>"] = "import-error:" + type(error).__name__ + ":" + detail[:200]
else:
    result = unittest.TextTestRunner(resultclass=Recorder, verbosity=0, stream=sys.stderr).run(suite)
    outcomes["<file>"] = "ran:%d" % result.testsRun
with open(out, "w", encoding="ascii") as handle:
    json.dump(outcomes, handle, sort_keys=True)
"""


def test_files(root: Path):
    scripts = root / "scripts"
    python = sorted(path for path in scripts.glob("test_*.py") if not path.name.startswith("test_android_"))
    node = sorted(scripts.glob("test_*.cjs"))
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
            completed = subprocess.run([python, "-B", "-c", HARNESS, str(path), str(scratch)], cwd=root, env=env,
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
            results[f"{name}::<file>"] = "skip:no-node"
            continue
        try:
            completed = subprocess.run([node, "--test", "--test-reporter=tap", str(path)], cwd=root, env=env,
                                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       timeout=timeout)
            code, output = completed.returncode, completed.stdout
        except subprocess.TimeoutExpired:
            code, output = "timeout", ""
        named = 0
        for line in output.splitlines():
            match = TAP_LINE.match(line)
            if match and not match.group(3).startswith(("tests ", "suites ")):
                results[f"{name}::{match.group(3)}"] = "ok" if not match.group(1) else "fail"
                named += 1
        results[f"{name}::<file>"] = f"ran:{named}"
        results[f"{name}::<exit>"] = str(code)
        print(f"{name}: exit {code}, {named} named tests", flush=True)
    out.write_text(json.dumps(results, indent=1, sort_keys=True), encoding="ascii")
    counts = {}
    for outcome in results.values():
        counts[outcome.split(":")[0]] = counts.get(outcome.split(":")[0], 0) + 1
    print(f"{len(results)} outcomes: {json.dumps(counts, sort_keys=True)} -> {out}")
    return 0


def compare(base: Path, head: Path, require_ran=()) -> int:
    before = json.loads(base.read_text(encoding="ascii"))
    after = json.loads(head.read_text(encoding="ascii"))
    differences = []
    for name in require_ran:
        for label, record in (("base", before), ("head", after)):
            if record.get(f"{name}::<file>") in (None, "ran:0", "no-result") or \
                    str(record.get(f"{name}::<file>", "")).startswith("import-error"):
                differences.append(f"  {name}: ran no test at the {label} (missing dependency?)")
    for test_id in sorted(set(before) | set(after)):
        if before.get(test_id) != after.get(test_id):
            differences.append(f"  {test_id}: {before.get(test_id, 'absent')} -> {after.get(test_id, 'absent')}")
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
    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("base", type=Path)
    compare_parser.add_argument("head", type=Path)
    compare_parser.add_argument("--require-ran", action="append", default=[], metavar="FILE",
                                help="test file (e.g. scripts/test_task_restart.cjs) that must run tests on both sides")
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(args.root, args.out, args.python, args.timeout)
    return compare(args.base, args.head, args.require_ran)


if __name__ == "__main__":
    sys.exit(main())

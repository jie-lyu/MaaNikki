"""The real-framework tests' load and initialisation state, for their failure messages.

The tests that run the real nodes and OCR in a fresh interpreter (``FRAMEWORK_CHECK`` in scripts/test_android_*.py)
append ``CHILD`` to their child script; it writes one ``FRAMEWORK_STATE {...}`` line to the child's stderr (never to
stdout, whose last line is the test's JSON). ``describe(stderr)`` turns that line into the text an assertion's ``msg``
carries, so a run where every frame reads as "unknown" says whether the bundles were there and loaded, whether the
OCR model files were found (and whether they are real files or Git LFS pointers). It reads files only and never
calls into the framework (a native call at the end of a child once hung a macOS CI run). Nothing here changes what the tests check.

The slow child scripts run their frames in groups, one child (and one test) per group, so that no child comes near
the per-test time limit on a slow CI runner and no test file near the per-file one (scripts/android/ci_suites.py):
``run_group`` starts the child with ``SELECT`` prepended, and the child's frame loop iterates over
``_selected(frames)``. Every group runs the same script; only which of its frames are judged differs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

MARK = "FRAMEWORK_STATE "

CHILD = r'''

def _framework_state():
    import json as _json
    import os as _os
    import sys as _sys
    from pathlib import Path as _Path

    repo = _Path(_sys.argv[1])
    state = {"MAAFW_BINARY_PATH": _os.environ.get("MAAFW_BINARY_PATH"), "bundles": {}, "ocr": {}}
    for bundle in (repo / "resource", repo / "resource_android"):
        state["bundles"][bundle.name] = bundle.is_dir()
        ocr = bundle / "model" / "ocr"
        if ocr.is_dir():
            files = {}
            for path in sorted(ocr.rglob("*")):
                if path.is_file():
                    with open(path, "rb") as handle:
                        head = handle.read(40)
                    files[path.relative_to(ocr).as_posix()] = [path.stat().st_size,
                                                               head.startswith(b"version https://git-lfs")]
            state["ocr"][bundle.name] = files  # name: [bytes, is a Git LFS pointer]
    # No call into the framework here: a native call on an object the test has already released (or a binding
    # that blocks at exit) once hung a macOS CI run; the file-system facts above are what a load failure shows.
    _sys.stderr.write("FRAMEWORK_STATE " + _json.dumps(state, ensure_ascii=True, default=repr) + "\n")


try:
    _framework_state()
except Exception as _error:  # never changes the child's outcome
    try:  # best effort: stderr itself may be what failed
        import json as _json
        import sys as _sys
        _sys.stderr.write("FRAMEWORK_STATE " + _json.dumps({"error": repr(_error)}) + "\n")
    except Exception:
        pass
'''


SELECT = r'''
def _selected(frames):
    """The frames of the group this child runs, in the script's order. The parent's last argument is
    {"groups": {group: [frame, ...]}, "run": group}; the groups must name every frame of the script exactly once, so a
    frame added to the script and to no group stops the child instead of going unjudged."""
    import json as _json
    import sys as _sys

    selection = _json.loads(_sys.argv[-1])
    listed = [name for names in selection["groups"].values() for name in names]
    if sorted(listed) != sorted(frames) or len(set(listed)) != len(listed):
        raise SystemExit("the frame groups do not name every frame exactly once: groups " + _json.dumps(sorted(listed))
                         + ", frames " + _json.dumps(sorted(frames)))
    wanted = selection["groups"][selection["run"]]
    return {name: frame for name, frame in frames.items() if name in wanted}

'''


def run_group(test, root: Path, check: str, groups: dict, run: str, *extra: str):
    """Run the child script `check` on the frames of group `run` in a fresh interpreter with the real framework (the
    same command, limit and environment the tests used for the whole script; `extra` are the script's own arguments
    after the repository). Returns (the child's results by frame, the framework state for messages); the results
    must be exactly the group's frames. None when resource_android/ is missing, which only a tree without Git may be."""
    if not (root / "resource_android").is_dir():
        test.assertFalse((root / ".git").exists(), "resource_android/ is missing from the checkout")
        return None
    env = {**os.environ, "MAAFW_BINARY_PATH": str(root / "maafw")}
    # -X utf8: the child prints Chinese text, and -I ignores PYTHONUTF8 (Windows consoles default to cp1252).
    selection = json.dumps({"groups": groups, "run": run})  # ASCII (ensure_ascii)
    completed = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c", SELECT + check + CHILD, str(root),
                                *extra, selection], capture_output=True, text=True, encoding="utf-8", timeout=300,
                               env=env, cwd=tempfile.gettempdir())
    test.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
    results = json.loads(completed.stdout.strip().splitlines()[-1])
    state = describe(completed.stderr)
    test.assertEqual(sorted(results), sorted(groups[run]), state)
    return results, state


def describe(stderr: str) -> str:
    """The child's framework state for an assertion message ("no framework state" if the child wrote none)."""
    for line in reversed((stderr or "").splitlines()):
        if line.startswith(MARK):
            try:
                return "framework state: " + json.dumps(json.loads(line[len(MARK):]), sort_keys=True)
            except ValueError:
                return "framework state (unreadable): " + line[len(MARK):][:2000]
    return "no framework state (the child ended before reporting it)"

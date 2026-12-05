"""The real-framework tests' load and initialisation state, for their failure messages.

The tests that run the real nodes and OCR in a fresh interpreter (``FRAMEWORK_CHECK`` in scripts/test_android_*.py)
append ``CHILD`` to their child script; it writes one ``FRAMEWORK_STATE {...}`` line to the child's stderr (never to
stdout, whose last line is the test's JSON). ``describe(stderr)`` turns that line into the text an assertion's ``msg``
carries, so a run where every frame reads as "unknown" says whether the bundles were there and loaded, whether the
OCR model files were found (and whether they are real files or Git LFS pointers). It reads files only and never
calls into the framework (a native call at the end of a child once hung a macOS CI run). Nothing here changes what the tests check.
"""
from __future__ import annotations

import json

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


def describe(stderr: str) -> str:
    """The child's framework state for an assertion message ("no framework state" if the child wrote none)."""
    for line in reversed((stderr or "").splitlines()):
        if line.startswith(MARK):
            try:
                return "framework state: " + json.dumps(json.loads(line[len(MARK):]), sort_keys=True)
            except ValueError:
                return "framework state (unreadable): " + line[len(MARK):][:2000]
    return "no framework state (the child ended before reporting it)"

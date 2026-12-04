"""The real-framework tests' load and initialisation state, for their failure messages.

The tests that run the real nodes and OCR in a fresh interpreter (``FRAMEWORK_CHECK`` in scripts/test_android_*.py)
append ``CHILD`` to their child script; it writes one ``FRAMEWORK_STATE {...}`` line to the child's stderr (never to
stdout, whose last line is the test's JSON). ``describe(stderr)`` turns that line into the text an assertion's ``msg``
carries, so a run where every frame reads as "unknown" says whether the bundles were there and loaded, whether the
OCR model files were found (and whether they are real files or Git LFS pointers), and whether the controller and
the tasker were initialised. Nothing here changes what the tests check.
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
    try:
        from maa.controller import Controller as _Controller
        from maa.resource import Resource as _Resource
        from maa.tasker import Tasker as _Tasker
        for name, value in sorted(globals().items()):
            if isinstance(value, (_Resource, _Controller, _Tasker)) and getattr(value, "_handle", True) is None:
                state[name] = "destroyed"  # freed by the test itself (a native call on it would be unsafe)
            elif isinstance(value, _Resource):
                state[name] = {"loaded": _flag(value.loaded), "nodes": len(_flag(value.node_list))}
            elif isinstance(value, _Controller):
                state[name] = {"connected": _flag(value.connected)}
            elif isinstance(value, _Tasker):
                state[name] = {"inited": _flag(value.inited)}
    except Exception as error:  # the state is for a message only
        state["error"] = repr(error)
    _sys.stderr.write("FRAMEWORK_STATE " + _json.dumps(state, ensure_ascii=True, default=repr) + "\n")


def _flag(value):
    return value() if callable(value) else value  # a property in one binding version, a method in another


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

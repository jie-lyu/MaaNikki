"""The Android tests run MaaFramework's recognition on the CPU: python -B scripts/android/check_cpu_inference.py

Why: MaaFramework's default device let the OCR run through ONNX Runtime's WebGPU/Metal path on the macOS CI runner's
virtual GPU; a process stuck in that driver cannot be killed, and the fork's macOS CI then hung until the job limit
with no log (a hypothesis from one `sample` stack and the symptoms, not a confirmed diagnosis). Upstream's own offline
checks call ``resource.use_cpu()``; the Android tests do the same.

Rules, over the real-framework code of the tests (the child scripts in ``scripts/test_android_*.py``, i.e. module-level
string constants that are Python importing ``maa``, ``probe`` or ``replay``, and the files' own code):
- every ``Resource()`` is assigned to a name and the very next statement is ``<name>.use_cpu()``;
- in a child script, every ``probe.Recognizer(...)`` and ``replay.Replay(...)`` passes ``cpu=True``.
In-process calls of ``probe.Recognizer``/``replay.Replay`` in the test files run on stand-in ``maa`` modules (a test
that loads the real framework does it in a child interpreter) and are not checked.
Tools under ``scripts/android/`` that build a recognizer are classified by name: TEST_HELPERS follow the same rules
(CPU), DEVICE_TOOLS keep MaaFramework's default device (device surveys, the saved old-versus-new evidence and the P7
timings were taken on it); a new tool that builds one is reported until it is put in one of the two lists.
"""
from __future__ import annotations

import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
TEST_HELPERS = {"parent_exit_probe.py"}
DEVICE_TOOLS = {"probe.py", "replay.py", "runner.py", "account_frames.py", "fresh_check.py", "move_frames.py",
                "teleport_frames.py", "replay_compare.py"}
CHILD_MARKERS = ("from maa", "import maa", "import probe", "import replay", "probe, replay", "import probe,")


def _name(func) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        prefix = _name(func.value)
        return f"{prefix}.{func.attr}" if prefix else func.attr
    return ""


def _is_resource_call(node) -> bool:
    return isinstance(node, ast.Call) and _name(node.func).split(".")[-1] == "Resource"


def _bodies(tree):
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody", "handlers"):
            block = getattr(node, field, None)
            if isinstance(block, list) and block and isinstance(block[0], ast.AST):
                yield block


def resource_problems(tree, where: str) -> list[str]:
    """Every Resource() is `name = Resource()` followed at once by `name.use_cpu()`."""
    problems, checked = [], set()
    for block in _bodies(tree):
        for index, statement in enumerate(block):
            if not (isinstance(statement, ast.Assign) and _is_resource_call(statement.value)):
                continue
            checked.add(id(statement.value))
            target = statement.targets[0]
            following = block[index + 1] if index + 1 < len(block) else None
            ok = (len(statement.targets) == 1 and isinstance(target, (ast.Name, ast.Attribute))
                  and isinstance(following, ast.Expr) and isinstance(following.value, ast.Call)
                  and _name(following.value.func) == f"{_name(target)}.use_cpu")
            if not ok:
                problems.append(f"{where}:{statement.lineno}: Resource() not followed by {_name(target)}.use_cpu()")
    for node in ast.walk(tree):
        if _is_resource_call(node) and id(node) not in checked:
            problems.append(f"{where}:{node.lineno}: Resource() outside `name = Resource()` (no use_cpu() check)")
    return problems


def recognizer_problems(tree, where: str) -> list[str]:
    """Every probe.Recognizer(...) / replay.Replay(...) passes cpu=True."""
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) in ("probe.Recognizer", "replay.Replay", "Recognizer",
                                                                "Replay"):
            if not any(k.arg == "cpu" and isinstance(k.value, ast.Constant) and k.value.value is True
                       for k in node.keywords):
                problems.append(f"{where}:{node.lineno}: {_name(node.func)}(...) without cpu=True")
    return problems


def child_scripts(tree) -> list[tuple[int, ast.Module]]:
    """(line, parsed code) for each module-level string constant that is Python using the real framework."""
    found = []
    for statement in tree.body:
        value = getattr(statement, "value", None)
        if isinstance(statement, (ast.Assign, ast.AnnAssign)) and isinstance(value, ast.Constant) \
                and isinstance(value.value, str) and any(marker in value.value for marker in CHILD_MARKERS):
            try:
                found.append((statement.lineno, ast.parse(value.value)))
            except SyntaxError:
                continue
    return found


def test_file_problems(path: Path, source: str | None = None) -> list[str]:
    source = path.read_text(encoding="utf-8") if source is None else source
    tree = ast.parse(source)
    problems = resource_problems(tree, path.name)
    for line, child in child_scripts(tree):
        where = f"{path.name} (child script at line {line})"
        problems += resource_problems(child, where) + recognizer_problems(child, where)
    return problems


def tool_problems(path: Path, source: str | None = None) -> list[str]:
    source = path.read_text(encoding="utf-8") if source is None else source
    builds = any(token in source for token in ("Resource()", "Recognizer(", "Replay("))
    if not builds or path.name in DEVICE_TOOLS:
        return []
    if path.name in TEST_HELPERS:
        tree = ast.parse(source)
        problems = resource_problems(tree, path.name) + recognizer_problems(tree, path.name)
        for line, child in child_scripts(tree):
            where = f"{path.name} (child script at line {line})"
            problems += resource_problems(child, where) + recognizer_problems(child, where)
        return problems
    return [f"{path.name}: builds a MaaFramework resource or recognizer but is in neither TEST_HELPERS nor "
            "DEVICE_TOOLS (scripts/android/check_cpu_inference.py)"]


def problems(root: Path = ROOT) -> list[str]:
    found = []
    for path in sorted((root / "scripts").glob("test_android_*.py")):
        found += test_file_problems(path)
    for path in sorted((root / "scripts" / "android").glob("*.py")):
        if path.name != Path(__file__).name:
            found += tool_problems(path)
    return found


def main() -> int:
    found = problems()
    for problem in found:
        print(problem)
    print(f"{len(found)} problem(s)" if found else "the Android tests run recognition on the CPU")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())

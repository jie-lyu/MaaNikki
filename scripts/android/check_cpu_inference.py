"""The Android tests run MaaFramework's recognition on the CPU: python -B scripts/android/check_cpu_inference.py

Why: MaaFramework's default device let the OCR run through ONNX Runtime's WebGPU/Metal path on the macOS CI runner's
virtual GPU; a process stuck in that driver cannot be killed, and the fork's macOS CI then hung until the job limit
with no log (a hypothesis from one `sample` stack and the symptoms, not a confirmed diagnosis). Upstream's own offline
checks call ``resource.use_cpu()``; the Android tests do the same.

Rules, over the real-framework code of the tests (the child scripts in ``scripts/test_android_*.py``, i.e. module-level
string constants assigned to a name that parse as Python importing ``maa``, ``probe``, ``tool_recognizer`` or
``replay``, and the files' own code);
constructors are found through the imports, under any alias:
- every ``Resource()`` is assigned to a name and the very next statement is ``<name>.use_cpu()``;
- in a child script, every ``probe.Recognizer(...)`` (defined in ``tool_recognizer``, which probe re-exports) and
  ``replay.Replay(...)`` passes ``cpu=True``.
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
                "teleport_frames.py", "replay_compare.py", "tool_recognizer.py"}
# The constructors checked, by the module they are imported from (any alias, `import x as y` or `from x import C as D`).
CONSTRUCTORS = {"Resource": ("maa.resource", "maa"), "Recognizer": ("probe", "tool_recognizer"), "Replay": ("replay",)}


def _name(func) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        prefix = _name(func.value)
        return f"{prefix}.{func.attr}" if prefix else ""
    return ""


def constructors(tree) -> dict[str, str]:
    """Call names in this code that construct a checked class -> the class: `from maa.resource import Resource as R`
    gives R, `import probe as p` gives p.Recognizer, `import maa.resource` gives maa.resource.Resource."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                if alias.name in CONSTRUCTORS and node.module in CONSTRUCTORS[alias.name]:
                    names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                for cls, modules in CONSTRUCTORS.items():
                    if alias.name in modules:
                        names[f"{alias.asname or alias.name}.{cls}"] = cls
    return names


def uses_framework(tree) -> bool:
    """Imports maa, probe, tool_recognizer or replay (a child script that runs the real framework, or a tool built
    on it)."""
    for node in ast.walk(tree):
        modules = ([node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0
                   else [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
        if any(module.split(".")[0] in ("maa", "probe", "tool_recognizer", "replay") for module in modules):
            return True
    return False


def _calls(tree, cls: str) -> list[ast.Call]:
    names = {name for name, built in constructors(tree).items() if built == cls}
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call) and _name(node.func) in names]


def _bodies(tree):
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
                yield block


def resource_problems(tree, where: str) -> list[str]:
    """Every MaaFramework Resource() is `name = Resource()` followed at once by `name.use_cpu()`."""
    calls = {id(call) for call in _calls(tree, "Resource")}
    problems, checked = [], set()
    for block in _bodies(tree):
        for index, statement in enumerate(block):
            if not (isinstance(statement, ast.Assign) and id(statement.value) in calls):
                continue
            checked.add(id(statement.value))
            target = _name(statement.targets[0]) if len(statement.targets) == 1 else ""
            following = block[index + 1] if index + 1 < len(block) else None
            ok = (target and isinstance(following, ast.Expr) and isinstance(following.value, ast.Call)
                  and _name(following.value.func) == f"{target}.use_cpu")
            if not ok:
                problems.append(f"{where}:{statement.lineno}: Resource() not followed by {target or '?'}.use_cpu()")
    for call in _calls(tree, "Resource"):
        if id(call) not in checked:
            problems.append(f"{where}:{call.lineno}: Resource() outside `name = Resource()` (no use_cpu() check)")
    return problems


def recognizer_problems(tree, where: str) -> list[str]:
    """Every probe.Recognizer(...) / replay.Replay(...) passes cpu=True."""
    problems = []
    for cls in ("Recognizer", "Replay"):
        for call in _calls(tree, cls):
            if not any(k.arg == "cpu" and isinstance(k.value, ast.Constant) and k.value.value is True
                       for k in call.keywords):
                problems.append(f"{where}:{call.lineno}: {_name(call.func)}(...) without cpu=True")
    return problems


def child_scripts(tree) -> list[tuple[int, ast.Module]]:
    """(line, parsed code) for each module-level string constant assigned to a name that is Python importing maa,
    probe, tool_recognizer or replay (the real-framework child scripts the tests run in a fresh interpreter)."""
    found = []
    for node in tree.body:
        value = getattr(node, "value", None)
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(value, ast.Constant) \
                and isinstance(value.value, str) and "import" in value.value:
            try:
                child = ast.parse(value.value)
            except SyntaxError:
                continue
            if uses_framework(child):
                found.append((node.lineno, child))
    return found


def _child_problems(tree, name: str) -> list[str]:
    problems = []
    for line, child in child_scripts(tree):
        where = f"{name} (child script at line {line})"
        problems += resource_problems(child, where) + recognizer_problems(child, where)
    return problems


def test_file_problems(path: Path, source: str | None = None) -> list[str]:
    """Resource() everywhere in the file; Recognizer/Replay in its child scripts (in-process ones run on stand-ins)."""
    tree = ast.parse(path.read_text(encoding="utf-8") if source is None else source)
    return resource_problems(tree, path.name) + _child_problems(tree, path.name)


def tool_problems(path: Path, source: str | None = None) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8") if source is None else source)
    trees = [tree] + [child for _line, child in child_scripts(tree)]
    builds = any(_calls(code, cls) for code in trees for cls in CONSTRUCTORS)
    if not builds or path.name in DEVICE_TOOLS:
        return []
    if path.name in TEST_HELPERS:
        return resource_problems(tree, path.name) + recognizer_problems(tree, path.name) \
            + _child_problems(tree, path.name)
    return [f"{path.name}: builds a MaaFramework resource or recognizer but is in neither TEST_HELPERS nor "
            "DEVICE_TOOLS (scripts/android/check_cpu_inference.py)"]


def problems(root: Path = ROOT) -> list[str]:
    found = []
    for path in sorted((root / "scripts").glob("test_android_*.py")):
        found += test_file_problems(path)
    for path in sorted((root / "scripts" / "android_test_support").glob("*.py")):  # the tests' shared children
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

"""The interface.json of the Android development home and package, synthesised from upstream's without changing it.

    python3 -I scripts/android/interface.py [--out FILE]      (prints the synthesised interface without --out)

    interface.json                         upstream's, read only (byte for byte unchanged before a release)
    build/android/interface-overlay.json   the nikki_android controller, the Android preview tasks, their options
                                           and the Android preset

docs/android-on-upstream-design.md 3.4. The synthesis:
1. upstream's ``import`` list is expanded into the one document, the way the client merges it
   (client/src/services/interfaceLoader.ts mergeImported: tasks, settings, presets and pretasks appended, options
   merged with the later import winning, global options and groups deduplicated keeping the first), and the
   ``import`` key is dropped: the client would otherwise append the imported tasks again, unrestricted;
2. every upstream task (and pretask) without a ``controller`` field, or with an empty one (the client treats an
   empty list as unrestricted: client/src/stores/helpers.ts isNameAllowed), gets ``["nikki_windows", "nikki_macos"]``,
   so no desktop task is offered under nikki_android;
3. the overlay's controller and tasks are appended, its options added (a name that clashes with upstream's is
   refused) and its presets appended (each lists only overlay tasks: check_presets).

The same inputs give the same bytes (render()). No Android task reads a desktop option: each is limited to
nikki_android and names only the overlay's own options, each limited to nikki_android too (the client's Android slot
posts nothing of an option but the on/off switches it lists: client/src-tauri/src/commands/android_run.rs
OPTION_NODES). The files are read as the client reads them (JSONC: comments and trailing
commas allowed, client/src/utils/jsonc.ts); --out never names one of the inputs.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = ROOT / "interface.json"
ANDROID_OVERLAY = ROOT / "build" / "android" / "interface-overlay.json"
ANDROID_CONTROLLER = "nikki_android"
DESKTOP_CONTROLLERS = ["nikki_windows", "nikki_macos"]


def strip_jsonc(text: str) -> str:
    """``text`` with // and /* */ comments outside strings removed and a comma after a member or element and before
    a closing } or ] dropped (what the client's jsonc-parser accepts with allowTrailingComma); anything else malformed,
    ``{,}`` and ``[,]`` included, still fails json.loads."""
    out, index, length = [], 0, len(text)
    last = ""  # the last significant character kept (not whitespace, not a comment)
    while index < length:
        char = text[index]
        if char == '"':
            end = index + 1
            while end < length and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            out.append(text[index:end + 1])
            last = '"'
            index = end + 1
        elif text.startswith("//", index):
            end = text.find("\n", index)
            index = length if end < 0 else end
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end < 0:
                raise ValueError("unterminated /* comment")
            out.append(" ")
            index = end + 2
        elif char == ",":
            ahead = index + 1
            while ahead < length:
                if text[ahead].isspace():
                    ahead += 1
                elif text.startswith("//", ahead):
                    end = text.find("\n", ahead)
                    ahead = length if end < 0 else end
                elif text.startswith("/*", ahead):
                    end = text.find("*/", ahead + 2)
                    ahead = length if end < 0 else end + 2
                else:
                    break
            if ahead >= length or text[ahead] not in "}]" or last in "{[,":
                out.append(char)  # not a trailing comma after a member or element: left for json.loads to judge
            last = char
            index += 1
        else:
            out.append(char)
            if not char.isspace():
                last = char
            index += 1
    return "".join(out)


def read_json(path: Path):
    return json.loads(strip_jsonc(Path(path).read_text(encoding="utf-8-sig")))


def render(interface: dict) -> str:
    return json.dumps(interface, ensure_ascii=False, indent=2) + "\n"


def _pretasks(value) -> list:
    """The client's normalizePretaskConfigs: one object is one pretask, a list is kept, anything else is none."""
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return list(value)
    return []


def merge_imported(interface: dict, imported: dict) -> None:
    """``imported`` merged into ``interface`` in place, field by field as the client's mergeImported does."""
    if imported.get("task"):
        interface["task"] = [*interface.get("task", []), *imported["task"]]
    if imported.get("global_option"):
        existing = list(interface.get("global_option", []))
        seen = set(existing)
        added = [key for key in imported["global_option"] if not (key in seen or seen.add(key))]
        if added:
            interface["global_option"] = [*existing, *added]
    if imported.get("option"):
        interface["option"] = {**interface.get("option", {}), **imported["option"]}
    if imported.get("setting"):
        interface["setting"] = [*interface.get("setting", []), *imported["setting"]]
    if imported.get("preset"):
        interface["preset"] = [*interface.get("preset", []), *imported["preset"]]
    if imported.get("group"):
        existing = list(interface.get("group", []))
        names = {group["name"] for group in existing}
        added = [group for group in imported["group"] if not (group["name"] in names or names.add(group["name"]))]
        if added:
            interface["group"] = [*existing, *added]
    pretasks = _pretasks(imported.get("pretask"))
    if pretasks:
        interface["pretask"] = [*_pretasks(interface.get("pretask")), *pretasks]


def expand_imports(interface: dict, root: Path = ROOT) -> dict:
    """``interface`` with every file of its ``import`` list (paths relative to ``root``) merged in, in order, and the
    ``import`` key removed."""
    result = copy.deepcopy(interface)
    for name in result.pop("import", []):
        merge_imported(result, read_json(Path(root) / name))
    return result


def restrict_upstream_tasks(interface: dict) -> dict:
    """Every task and pretask without a ``controller`` field, or with an empty one, limited to the desktop
    controllers."""
    result = copy.deepcopy(interface)
    pretasks = _pretasks(result.get("pretask"))
    if isinstance(result.get("pretask"), dict):
        result["pretask"] = pretasks  # one object is one pretask (normalizePretaskConfigs); kept as the same object
    for item in [*result.get("task", []), *pretasks]:
        if not item.get("controller"):
            item["controller"] = list(DESKTOP_CONTROLLERS)
    return result


def apply_android_overlay(interface: dict, overlay: dict) -> dict:
    """The overlay's controllers and tasks appended and its options added; a controller, task or option name upstream
    already uses is refused, every overlay task and option must be limited to nikki_android alone, and an overlay task
    may name only the overlay's own options (no Android task reads a desktop option)."""
    result = copy.deepcopy(interface)
    for key in ("controller", "task"):
        taken = {item["name"] for item in result.get(key, [])}
        clashes = sorted(item["name"] for item in overlay[key] if item["name"] in taken)
        if clashes:
            raise ValueError(f"overlay {key} names already in interface.json: {clashes}")
    options = overlay.get("option", {})
    clashes = sorted(name for name in options if name in result.get("option", {}))
    if clashes:
        raise ValueError(f"overlay option names already in interface.json: {clashes}")
    for name, option in options.items():
        if option.get("controller") != [ANDROID_CONTROLLER]:
            raise ValueError(f"overlay option {name} must be limited to [{ANDROID_CONTROLLER!r}]")
    for task in overlay["task"]:
        if task.get("controller") != [ANDROID_CONTROLLER]:
            raise ValueError(f"overlay task {task['name']} must be limited to [{ANDROID_CONTROLLER!r}]")
        foreign = sorted(name for name in task.get("option", []) if name not in options)
        if foreign:
            raise ValueError(f"overlay task {task['name']} names options the overlay does not define: {foreign}")
    presets = overlay.get("preset", [])
    check_presets(result, overlay["task"], presets)
    result["controller"] = [*result["controller"], *copy.deepcopy(overlay["controller"])]
    result["task"] = [*result.get("task", []), *copy.deepcopy(overlay["task"])]
    if options:
        result["option"] = {**result.get("option", {}), **copy.deepcopy(options)}
    if presets:
        result["preset"] = [*result.get("preset", []), *copy.deepcopy(presets)]
    return result


# The labels the client's own preset upgrades look for (client/src/App.tsx: the saved 全套日常 / 日常 page gets
# desktop tasks such as mailbox and redeem_codes added once): an overlay preset never carries one of them.
RESERVED_PRESET_LABELS = frozenset({"全套日常", "日常"})


def check_presets(interface: dict, tasks: list, presets: list) -> None:
    """ValueError unless each overlay preset is Android-only: a name and a label no upstream preset uses (nor a label
    of RESERVED_PRESET_LABELS), every task it lists one of the overlay's own tasks (each limited to nikki_android), and
    any option value it sets an option that task itself lists. The client applies a preset by task name without
    looking at controllers (client/src/stores/appStore.ts applyPreset), so this keeps desktop tasks out of it."""
    upstream = interface.get("preset", [])
    names = {preset.get("name") for preset in upstream}
    labels = {preset.get("label") for preset in upstream} | RESERVED_PRESET_LABELS
    own = {task["name"]: task for task in tasks}
    for preset in presets:
        if preset.get("name") in names or not preset.get("name"):
            raise ValueError(f"overlay preset name missing or already in interface.json: {preset.get('name')!r}")
        if preset.get("label") in labels or not preset.get("label"):
            raise ValueError(f"overlay preset {preset['name']} label missing or taken: {preset.get('label')!r}")
        names.add(preset["name"])
        labels.add(preset["label"])
        if not preset.get("task"):
            raise ValueError(f"overlay preset {preset['name']} lists no task")
        for item in preset["task"]:
            task = own.get(item.get("name"))
            if task is None:
                raise ValueError(f"overlay preset {preset['name']} names a task the overlay does not define: "
                                 f"{item.get('name')!r}")
            foreign = sorted(name for name in item.get("option", {}) if name not in task.get("option", []))
            if foreign:
                raise ValueError(f"overlay preset {preset['name']} sets options {foreign} that task "
                                 f"{task['name']} does not list")


def synthesise(interface: dict, overlay: dict, root: Path = ROOT) -> dict:
    return apply_android_overlay(restrict_upstream_tasks(expand_imports(interface, root)), overlay)


def android_interface() -> dict:
    return synthesise(read_json(INTERFACE), read_json(ANDROID_OVERLAY))


def input_paths(root: Path = ROOT) -> list[Path]:
    """Every file the synthesis reads: upstream's interface.json, each of its imports and the overlay (resolved)."""
    interface = Path(root) / "interface.json"
    return [path.resolve() for path in (interface, *(Path(root) / name for name in read_json(interface).get("import", [])),
                                        Path(root) / "build" / "android" / "interface-overlay.json")]


def check_output(out: Path, root: Path = ROOT) -> None:
    """ValueError when ``out`` is (or resolves to) one of the synthesis's inputs: the upstream files are never
    written."""
    target = Path(out).resolve()
    if any(target == path or (target.exists() and path.exists() and target.samefile(path))
           for path in input_paths(root)):
        raise ValueError(f"{out} is one of the synthesis's inputs (upstream's interface, an import or the overlay)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="write the synthesised interface here instead of stdout")
    args = parser.parse_args(argv)
    if args.out is not None:
        try:
            check_output(args.out)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    text = render(android_interface())
    if args.out is None:
        sys.stdout.buffer.write(text.encode("utf-8"))
    else:
        args.out.write_text(text, encoding="utf-8", newline="\n")  # the same bytes on every host
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

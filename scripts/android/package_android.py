"""The Android additions to upstream's staged Mac package (called by scripts/android/package_macos_android.sh).

    python3 -I scripts/android/package_android.py assemble --app artifacts/MaaNikki.app --out DIR [--build N]
    python3 -I scripts/android/package_android.py verify --out DIR

``assemble`` copies upstream's staged ``MaaNikki.app`` (scripts/package_macos.sh, unchanged) into DIR and adds what
the Android emulator needs (docs/android-on-upstream-design.md 3.4): the synthesised interface
(scripts/android/interface.py: upstream's imports expanded, its tasks limited to the desktop controllers, plus the
nikki_android controller and the eight Android preview tasks), ``resource_android/`` and ``maafw/MaaAgentBinary``
(the Maatouch helper pushed to the device; upstream copies only the dylibs, so it comes from the bundled Python's
MaaFw wheel, the same release as those dylibs), and checks that the ADB control unit is there. The interface's
``version`` becomes ``<upstream>-android.<N>``: a pre-release tag other than beta or rc, which upstream's telemetry
gate (client/src-tauri/src/commands/telemetry.rs ``is_debug_version``) treats as a debug build, so telemetry and
diagnostic upload are never initialised. Signing and zipping are the shell wrapper's; ``verify`` then checks the
zip against its checksum file and the expected contents. Upstream's files and outputs are never written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "android"))  # run with -I, which leaves this directory off sys.path
from interface import android_interface, render  # noqa: E402

APP_DIR = Path("Contents/Resources/app")
MAATOUCH = Path("maatouch/universal/maatouch")
ADB_UNIT = "libMaaAdbControlUnit.dylib"
ANDROID_TAG = "android"
# semver.org's regular expression for a version (no leading "v").
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$")


def is_debug_version(version: str) -> bool:
    """Upstream's rule (telemetry.rs ``is_debug_version`` and updateService.ts ``isDebugVersion``): an empty version
    is not debug, ``DEBUG_VERSION`` is; a leading v/V is ignored; a parsable version with a pre-release is debug
    unless one of its dot-separated identifiers is ``beta`` or ``rc``; anything unparsable is not debug."""
    if not version:
        return False
    if version == "DEBUG_VERSION":
        return True
    match = SEMVER.match(version.lstrip("vV"))
    if not match or not match.group(4):
        return False
    return not any(tag in ("beta", "rc") for tag in match.group(4).split("."))


def android_version(upstream: str, build: int) -> str:
    """``<upstream>-android.<build>``; upstream's version must be a plain release (no pre-release, no build metadata,
    no leading v), and the result must be what upstream's gate treats as a debug build."""
    match = SEMVER.match(upstream)
    if not match or match.group(4) or match.group(5):
        raise ValueError(f"upstream version {upstream!r} is not a plain release version like 0.9.44")
    if build < 1:
        raise ValueError("the Android build number starts at 1")
    version = f"{upstream}-{ANDROID_TAG}.{build}"
    if not is_debug_version(version):  # never ship an Android package that would initialise telemetry
        raise ValueError(f"{version} would not be treated as a debug build")
    return version


def package_interface(upstream_version: str, build: int) -> dict:
    interface = android_interface()
    if interface.get("version") != upstream_version:
        raise ValueError(f"the synthesised interface's version {interface.get('version')!r} is not upstream's "
                         f"{upstream_version!r}")
    interface["version"] = android_version(upstream_version, build)
    return interface


def agent_binary(app: Path) -> Path:
    """MaaAgentBinary from the bundled Python's MaaFw wheel (beside its ``maa`` package)."""
    found = sorted((app / APP_DIR / "python").glob("lib/python3*/site-packages/MaaAgentBinary"))
    if len(found) != 1 or not (found[0] / MAATOUCH).is_file():
        raise ValueError(f"the bundled Python has no single MaaAgentBinary with {MAATOUCH}: {found}")
    return found[0]


def assemble(app: Path, out: Path, build: int, root: Path = ROOT) -> Path:
    """The Android package's app under ``out``; upstream's staged app is only read."""
    app, out = app.resolve(), out.resolve()
    staged = app / APP_DIR
    if not (staged / "MaaNikki").is_file() or not (staged / "interface.json").is_file():
        raise ValueError(f"{app} is not upstream's staged MaaNikki.app")
    if (staged / "interface.json").read_bytes() != (root / "interface.json").read_bytes():
        raise ValueError("the staged interface.json is not this checkout's interface.json")
    for name in ("libMaaFramework.dylib", ADB_UNIT):
        if not (staged / "maafw" / name).is_file():
            raise ValueError(f"the staged maafw/ has no {name} (the Android emulator needs the ADB control unit)")
    if out == app or app in out.parents or out in app.parents:
        raise ValueError(f"{out} overlaps upstream's staged app {app}")
    source_binary = agent_binary(app)
    upstream_version = json.loads((root / "interface.json").read_text(encoding="utf-8-sig"))["version"]
    interface = package_interface(upstream_version, build)  # all checks before the first write
    target = out / app.name
    if target.exists():
        shutil.rmtree(target)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(app, target, symlinks=True)
    bin_dir = target / APP_DIR
    (bin_dir / "interface.json").write_text(render(interface), encoding="utf-8", newline="\n")
    shutil.copytree(root / "resource_android", bin_dir / "resource_android", symlinks=False)
    shutil.copytree(source_binary, bin_dir / "maafw" / "MaaAgentBinary", symlinks=False)
    return target


def zip_name(version: str) -> str:
    return f"MaaNikki-v{version}-macos-arm64.zip"


def sums_name(version: str) -> str:
    return f"MaaNikki-v{version}-macos-arm64-SHA256SUMS.txt"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(out: Path, root: Path = ROOT) -> dict:
    """The zip matches its checksum file and carries the Android additions; raises ValueError otherwise."""
    out = out.resolve()
    interface = json.loads((out / "MaaNikki.app" / APP_DIR / "interface.json").read_text(encoding="utf-8"))
    version = interface["version"]
    if not is_debug_version(version):
        raise ValueError(f"the package's version {version} would initialise telemetry")
    archive, sums = out / zip_name(version), out / sums_name(version)
    line = sums.read_text(encoding="utf-8").strip()
    expected, _, name = line.partition("  ")
    if name != archive.name or expected != sha256(archive):
        raise ValueError(f"{sums.name} does not match {archive.name}")
    prefix = "MaaNikki.app/Contents/Resources/app/"
    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        packed = json.loads(bundle.read(prefix + "interface.json").decode("utf-8"))
    android_files = sorted(path.relative_to(root).as_posix() for path in (root / "resource_android").rglob("*")
                           if path.is_file())
    missing = [path for path in [*android_files, f"maafw/MaaAgentBinary/{MAATOUCH.as_posix()}", f"maafw/{ADB_UNIT}"]
               if prefix + path not in names]
    if missing:
        raise ValueError(f"the zip lacks {missing[:5]}")
    if packed != interface or "import" in packed:
        raise ValueError("the zip's interface is not the expanded Android interface")
    controllers = [item["name"] for item in packed["controller"]]
    android_tasks = [task["name"] for task in packed["task"] if task.get("controller") == ["nikki_android"]]
    if "nikki_android" not in controllers or len(android_tasks) != 8:
        raise ValueError(f"the zip's interface has controllers {controllers} and Android tasks {android_tasks}")
    return {"version": version, "zip": archive.name, "sha256": expected, "resource_android_files": len(android_files),
            "controllers": controllers, "android_tasks": android_tasks}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("assemble")
    build.add_argument("--app", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--build", type=int, default=1)
    check = commands.add_parser("verify")
    check.add_argument("--out", type=Path, required=True)
    commands.add_parser("version").add_argument("--build", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        if args.command == "assemble":
            print(assemble(args.app, args.out, args.build))
        elif args.command == "verify":
            print(json.dumps(verify(args.out), ensure_ascii=True, indent=2))
        else:
            upstream = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))["version"]
            print(android_version(upstream, args.build))
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

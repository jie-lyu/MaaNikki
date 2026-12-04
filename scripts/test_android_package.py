"""The Mac package wrapper's Android additions (scripts/android/package_android.py):
python -B scripts/test_android_package.py

Offline and host-neutral: a fake staged app in a temporary directory, files written with explicit bytes, archives
built with zipfile, no signing, no client build, no device.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import package_android  # noqa: E402

TELEMETRY_RS = ROOT / "client" / "src-tauri" / "src" / "commands" / "telemetry.rs"
UPDATE_TS = ROOT / "client" / "src" / "services" / "updateService.ts"


def rust_function(name: str) -> str:
    text = TELEMETRY_RS.read_text(encoding="utf-8")
    start = text.index(f"fn {name}(")
    end = text.index("\n}\n", start)
    return text[start:end]


class VersionTests(unittest.TestCase):
    def test_the_rule_matches_upstreams_cases(self):
        cases = {"": False, "DEBUG_VERSION": True, "0.9.44": False, "v0.9.44": False, "V1.0.0": False,
                 "0.9.44-beta.1": False, "0.9.44-rc.2": False, "1.0.0-beta": False, "1.0.0-x.beta": False,
                 "0.9.44-ci.123": True, "0.9.44-alpha.1": True, "0.9.44-android.1": True, "v0.9.44-android.3": True,
                 "0.9.44-betas.1": True, "0.9.44-android.1+build.5": True, "0.9": False, "garbage": False,
                 "0.9.44-": False, "01.2.3-android.1": False}
        for version, debug in cases.items():
            with self.subTest(version=version):
                self.assertIs(package_android.is_debug_version(version), debug)

    def test_the_package_version_is_a_debug_build_for_this_checkout(self):
        upstream = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))["version"]
        version = package_android.android_version(upstream, 1)
        self.assertEqual(version, f"{upstream}-android.1")
        self.assertTrue(package_android.is_debug_version(version))
        self.assertEqual(package_android.android_version("0.9.44", 7), "0.9.44-android.7")

    def test_a_prerelease_or_odd_upstream_version_is_refused(self):
        # "0.9.45-beta.1-android.1" would keep the beta tag and so initialise telemetry.
        for upstream in ("0.9.45-beta.1", "0.9.45-rc.1", "v0.9.44", "0.9.44+meta", "0.9", "", "DEBUG_VERSION"):
            with self.subTest(upstream=upstream):
                with self.assertRaises(ValueError):
                    package_android.android_version(upstream, 1)
        with self.assertRaises(ValueError):
            package_android.android_version("0.9.44", 0)

    def test_upstreams_gate_is_still_the_rule_reimplemented_here(self):
        """A drift guard: if upstream changes its gate, this test fails and the re-implementation is revisited."""
        rule = rust_function("is_debug_version")
        for token in ('if version.is_empty() {\n        return false;', 'if version == "DEBUG_VERSION" {',
                      "version.trim_start_matches(['v', 'V'])", "semver::Version::parse(normalized)",
                      "if parsed.pre.is_empty() {\n            return false;", ".split('.')",
                      '.any(|tag| tag == "beta" || tag == "rc");'):
            self.assertIn(token, rule)
        self.assertIn("cfg!(debug_assertions) || is_debug_version(app_version)", rust_function("is_blocked_by_build"))
        startup = rust_function("init_at_startup")
        self.assertLess(startup.index("is_blocked_by_build(&config.app_version)"), startup.index("do_init(&config)"))
        self.assertIn('.get("version")', rust_function("build_startup_config"))
        front = UPDATE_TS.read_text(encoding="utf-8")
        self.assertIn("const UPDATEABLE_TAGS = ['beta', 'rc'];", front)
        self.assertRegex(front, re.compile(r"export function isDebugVersion\(version: string \| undefined\)"))


def write(path: Path, data: bytes = b"x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def fake_app(folder: Path) -> Path:
    """What scripts/package_macos.sh stages, as far as the wrapper reads it."""
    app = folder / "artifacts" / "MaaNikki.app"
    staged = app / "Contents" / "Resources" / "app"
    write(staged / "MaaNikki", b"\xcf\xfa\xed\xfe")
    write(staged / "interface.json", (ROOT / "interface.json").read_bytes())
    for name in ("libMaaFramework.dylib", "libMaaAdbControlUnit.dylib", "libMaaToolkit.dylib"):
        write(staged / "maafw" / name)
    binary = staged / "python" / "lib" / "python3.12" / "site-packages" / "MaaAgentBinary"
    write(binary / "maatouch" / "universal" / "maatouch", b"maatouch")
    write(binary / "minitouch" / "x86_64" / "minitouch", b"minitouch")
    write(app / "Contents" / "Info.plist", b"<plist/>\n")
    return app


def tree(path: Path) -> dict:
    return {item.relative_to(path).as_posix(): hashlib.sha256(item.read_bytes()).hexdigest()
            for item in sorted(path.rglob("*")) if item.is_file()}


class AssembleTests(unittest.TestCase):
    def test_the_android_additions_and_upstreams_app_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            app = fake_app(Path(folder))
            before = tree(app)
            out = Path(folder) / "out"
            target = package_android.assemble(app, out, 2)
            self.assertEqual(tree(app), before, "upstream's staged app is only read")
            staged = target / "Contents" / "Resources" / "app"
            interface = json.loads((staged / "interface.json").read_text(encoding="utf-8"))
            upstream = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))["version"]
            self.assertEqual(interface["version"], f"{upstream}-android.2")
            self.assertNotIn("import", interface)
            self.assertIn("nikki_android", [item["name"] for item in interface["controller"]])
            self.assertEqual(len([t for t in interface["task"] if t.get("controller") == ["nikki_android"]]), 8)
            self.assertEqual((staged / "maafw" / "MaaAgentBinary" / "maatouch" / "universal" / "maatouch")
                             .read_bytes(), b"maatouch")
            android = {p.relative_to(ROOT / "resource_android").as_posix()
                       for p in (ROOT / "resource_android").rglob("*") if p.is_file()}
            copied = {p.relative_to(staged / "resource_android").as_posix()
                      for p in (staged / "resource_android").rglob("*") if p.is_file()}
            self.assertEqual(copied, android)
            # Everything else is upstream's staged app as it was.
            rest = {name: digest for name, digest in tree(target).items()
                    if not name.startswith(("Contents/Resources/app/resource_android/",
                                            "Contents/Resources/app/maafw/MaaAgentBinary/"))
                    and name != "Contents/Resources/app/interface.json"}
            self.assertEqual(rest, {name: digest for name, digest in before.items()
                                    if name != "Contents/Resources/app/interface.json"})

    def test_refusals_happen_before_anything_is_written(self):
        cases = {
            "no adb unit": lambda staged: (staged / "maafw" / "libMaaAdbControlUnit.dylib").unlink(),
            "another interface": lambda staged: (staged / "interface.json").write_bytes(b"{}\n"),
            "no maatouch": lambda staged: (staged / "python" / "lib" / "python3.12" / "site-packages" /
                                           "MaaAgentBinary" / "maatouch" / "universal" / "maatouch").unlink(),
        }
        for name, damage in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as folder:
                app = fake_app(Path(folder))
                damage(app / "Contents" / "Resources" / "app")
                out = Path(folder) / "out"
                with self.assertRaises(ValueError):
                    package_android.assemble(app, out, 1)
                self.assertFalse(out.exists())
        with tempfile.TemporaryDirectory() as folder:
            app = fake_app(Path(folder))
            with self.assertRaises(ValueError):
                package_android.assemble(app, app / "Contents", 1)  # inside upstream's app


class VerifyTests(unittest.TestCase):
    def package(self, folder: Path):
        app = fake_app(folder)
        out = folder / "out"
        target = package_android.assemble(app, out, 1)
        version = json.loads((target / "Contents" / "Resources" / "app" / "interface.json")
                             .read_text(encoding="utf-8"))["version"]
        archive = out / package_android.zip_name(version)
        with zipfile.ZipFile(archive, "w") as bundle:  # what ditto -c -k --keepParent writes, as names
            for item in sorted(target.rglob("*")):
                if item.is_file():
                    bundle.write(item, "MaaNikki.app/" + item.relative_to(target).as_posix())
        sums = out / package_android.sums_name(version)
        sums.write_text(f"{package_android.sha256(archive)}  {archive.name}\n", encoding="utf-8", newline="\n")
        return out, archive, sums

    def test_a_matching_package_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            out, archive, _sums = self.package(Path(folder))
            report = package_android.verify(out)
            self.assertEqual(report["zip"], archive.name)
            self.assertEqual(len(report["android_tasks"]), 8)

    def test_a_wrong_checksum_or_a_missing_file_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            out, archive, sums = self.package(Path(folder))
            sums.write_text(f"{'0' * 64}  {archive.name}\n", encoding="utf-8", newline="\n")
            with self.assertRaises(ValueError):
                package_android.verify(out)
        with tempfile.TemporaryDirectory() as folder:
            out, archive, sums = self.package(Path(folder))
            with zipfile.ZipFile(archive) as bundle:
                kept = [(info, bundle.read(info)) for info in bundle.infolist()
                        if "MaaAgentBinary" not in info.filename]
            with zipfile.ZipFile(archive, "w") as bundle:
                for info, data in kept:
                    bundle.writestr(info, data)
            sums.write_text(f"{package_android.sha256(archive)}  {archive.name}\n", encoding="utf-8", newline="\n")
            with self.assertRaises(ValueError):
                package_android.verify(out)


if __name__ == "__main__":
    unittest.main()

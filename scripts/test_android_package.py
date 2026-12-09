"""The Mac package wrapper's Android additions (scripts/android/package_android.py):
python -B scripts/test_android_package.py

Offline and host-neutral: a fake staged app and throwaway Git repositories in temporary directories, files written with
explicit bytes, archives built with zipfile, no signing, no client build, no device. The front end's own
isDebugVersion is run on the generated version in scripts/test_android_frontend.cjs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import package_android  # noqa: E402

TELEMETRY_RS = ROOT / "client" / "src-tauri" / "src" / "commands" / "telemetry.rs"
UPDATE_TS = ROOT / "client" / "src" / "services" / "updateService.ts"
UPSTREAM_VERSION = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))["version"]


def function_text(path: Path, start: str) -> str:
    """One function, comments dropped and whitespace collapsed (a reworded comment is not a change of the gate)."""
    text = path.read_text(encoding="utf-8")
    begin = text.index(start)
    end = text.index("\n}\n", begin) + 2
    code = "\n".join(re.sub(r"\s//.*$", "", line) for line in text[begin:end].splitlines())
    return " ".join(code.split())


class VersionTests(unittest.TestCase):
    def test_both_gates_on_upstreams_cases(self):
        # version: (Rust telemetry gate, front-end gate)
        cases = {"": (False, False), "DEBUG_VERSION": (True, True), "0.9.44": (False, False),
                 "v0.9.44": (False, False), "V1.0.0": (False, False), "0.9.44-beta.1": (False, False),
                 "0.9.44-rc.2": (False, False), "1.0.0-x.beta": (False, False), "0.9.44-ci.123": (True, True),
                 "0.9.44-alpha.1": (True, True), "0.9.44-android.1": (True, True), "v0.9.44-android.3": (True, True),
                 "vv0.9.44-android.1": (True, True), "0.9.44-betas.1": (True, True),
                 "0.9.44-android.1+build.5": (True, True), "0.9": (False, False), "garbage": (False, False),
                 "0.9.44-": (False, False), "01.2.3-android.1": (False, False),
                 # Rust parses into u64: one past u64::MAX does not parse, so it is no debug build there.
                 "18446744073709551616.0.0-android.1": (False, False),
                 "18446744073709551615.0.0-android.1": (True, False),
                 # The front end's semver rejects numbers above Number.MAX_SAFE_INTEGER.
                 "9007199254740992.0.0-android.1": (True, False), "9007199254740991.0.0-android.1": (True, True),
                 # ASCII digits only, the whole string (both real gates reject these).
                 "1\uff12.0.0-android.1": (False, False), "0.9.44-android.\u0661": (False, False),
                 "0.9.44-android.1\nx": (False, False)}
        for version, (rust, front) in cases.items():
            with self.subTest(version=version):
                self.assertIs(package_android.rust_is_debug_version(version), rust)
                self.assertIs(package_android.ts_is_debug_version(version), front)
                self.assertIs(package_android.is_debug_version(version), rust and front)

    def test_the_package_version_is_a_debug_build_for_both_gates(self):
        version = package_android.android_version(UPSTREAM_VERSION, 1)
        self.assertEqual(version, f"{UPSTREAM_VERSION}-android.1")
        self.assertTrue(package_android.rust_is_debug_version(version))
        self.assertTrue(package_android.ts_is_debug_version(version))
        self.assertEqual(package_android.android_version("0.9.44", 7), "0.9.44-android.7")

    def test_a_prerelease_odd_or_oversized_upstream_version_is_refused(self):
        # "0.9.45-beta.1-android.1" would keep the beta tag and so count as a release; oversized numbers do not
        # parse in one gate or the other.
        for upstream in ("0.9.45-beta.1", "0.9.45-rc.1", "v0.9.44", "0.9.44+meta", "0.9", "", "DEBUG_VERSION",
                         "18446744073709551616.0.0", "9007199254740992.0.0", "1\uff12.0.0", "0.9.44\n"):
            with self.subTest(upstream=upstream):
                with self.assertRaises(ValueError):
                    package_android.android_version(upstream, 1)
        with self.assertRaises(ValueError):
            package_android.android_version("0.9.44", 0)

    def test_upstreams_gates_are_exactly_what_the_ports_follow(self):
        """A drift guard: any change of these functions' code (a flipped condition, another tag) fails here and the
        ports above are revisited."""
        self.assertEqual(function_text(TELEMETRY_RS, "fn is_debug_version("), (
            'fn is_debug_version(version: &str) -> bool { if version.is_empty() { return false; } '
            'if version == "DEBUG_VERSION" { return true; } '
            "let normalized = version.trim_start_matches(['v', 'V']); "
            "if let Ok(parsed) = semver::Version::parse(normalized) { if parsed.pre.is_empty() { return false; } "
            "return !parsed .pre .as_str() .split('.') .any(|tag| tag == \"beta\" || tag == \"rc\"); } false }"))
        self.assertEqual(function_text(TELEMETRY_RS, "fn is_blocked_by_build("), (
            'fn is_blocked_by_build(app_version: &str) -> bool { '
            'if std::env::var("MXU_TELEMETRY_FORCE").is_ok_and(|v| v == "1") { return false; } '
            "cfg!(debug_assertions) || is_debug_version(app_version) }"))
        self.assertEqual(function_text(UPDATE_TS, "export function isDebugVersion("), (
            "export function isDebugVersion(version: string | undefined): boolean { if (!version) return false; "
            "if (version === 'DEBUG_VERSION') return true; const normalized = version.replace(/^v/i, ''); "
            "const parsed = semver.parse(normalized); if (parsed) { if (parsed.prerelease.length > 0) { "
            "const UPDATEABLE_TAGS = ['beta', 'rc']; const isUpdateable = parsed.prerelease.some( "
            "(tag) => typeof tag === 'string' && UPDATEABLE_TAGS.includes(tag), ); return !isUpdateable; } "
            "return false; } return false; }"))
        startup = function_text(TELEMETRY_RS, "pub fn init_at_startup(")
        self.assertLess(startup.index("is_blocked_by_build(&config.app_version)"), startup.index("do_init(&config)"))
        config = function_text(TELEMETRY_RS, "fn build_startup_config(")
        self.assertIn('project_interface.get("telemetry")?.get("sentry")?', config)  # no telemetry key: no Sentry
        self.assertIn('.get("version")', config)


class InterfaceTests(unittest.TestCase):
    def test_the_packaged_interface_has_no_reporting_endpoints(self):
        upstream = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))
        endpoints = package_android.reporting_strings(upstream)
        self.assertTrue(any("sentry" in value for value in endpoints), endpoints)  # what there is to remove
        packaged = package_android.package_interface(UPSTREAM_VERSION, 1)
        text = package_android.render(packaged)
        for key in package_android.REPORTING_KEYS:
            self.assertNotIn(key, packaged)
        for value in endpoints:
            self.assertNotIn(value, text)


def write(path: Path, data: bytes = b"x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


AGENT_FILES = {"agent/main.py": b"# main\n", "agent/android_dispatch.py": b"# dispatch\n",
               "agent/android/agent_main.py": b"# android agent\n"}


def fake_app(folder: Path) -> Path:
    """What scripts/package_macos.sh stages, as far as the wrapper reads it."""
    app = folder / "artifacts" / "MaaNikki.app"
    staged = app / "Contents" / "Resources" / "app"
    write(staged / "MaaNikki", b"\xcf\xfa\xed\xfe")
    write(staged / "interface.json", (ROOT / "interface.json").read_bytes())
    for path, data in AGENT_FILES.items():
        write(staged / path, data)
    for name in ("libMaaFramework.dylib", "libMaaAdbControlUnit.dylib", "libMaaToolkit.dylib"):
        write(staged / "maafw" / name)
    binary = staged / "python" / "lib" / "python3.12" / "site-packages" / "MaaAgentBinary"
    write(binary / "maatouch" / "universal" / "maatouch", b"maatouch")
    write(binary / "minitouch" / "x86_64" / "minitouch", b"minitouch")
    write(app / "Contents" / "Info.plist", b"<plist/>\n")
    write(app / "Contents" / "MacOS" / "MaaNikki", UPSTREAM_LAUNCHER)
    return app


# What upstream's scripts/package_macos.sh writes as the bundle's launcher.
UPSTREAM_LAUNCHER = (b'#!/bin/sh\n# Pass a normalised absolute path: the client derives its root from it and rejects "..".\n'
                     b'dir="$(cd "$(dirname "$0")/../Resources/app" && pwd -P)"\nexec "$dir/MaaNikki" "$@"\n')


def fake_manifest() -> dict:
    """The committed files the verifier demands, as this checkout has them (resource_android/ is copied from it)."""
    manifest = {path: package_android.blob_id(data) for path, data in AGENT_FILES.items()}
    for path in (ROOT / "resource_android").rglob("*"):
        if path.is_file():
            manifest[path.relative_to(ROOT).as_posix()] = package_android.blob_id(path.read_bytes())
    return manifest


def tree(path: Path) -> dict:
    return {item.relative_to(path).as_posix(): package_android.blob_id(item.read_bytes())
            for item in sorted(path.rglob("*")) if item.is_file()}


def out_dir(folder: Path) -> Path:
    """An output directory under the repository's .build/ is the only place inside a worktree the wrapper writes;
    tests use a temporary directory outside any worktree."""
    return folder / "out"


class BlobTests(unittest.TestCase):
    def test_a_checked_out_crlf_text_file_matches_its_lf_blob(self):
        committed = package_android.blob_id(b"a\nb\n")
        self.assertTrue(package_android.matches_blob(b"a\nb\n", committed))
        self.assertTrue(package_android.matches_blob(b"a\r\nb\r\n", committed))  # eol=crlf checkout
        self.assertFalse(package_android.matches_blob(b"a\r\nc\r\n", committed))
        self.assertFalse(package_android.matches_blob(b"a\nb", committed))

    def test_this_checkouts_crlf_attribute_file(self):
        path = ROOT / "resource" / "model" / "ocr" / "keys.txt"
        blob = package_android.committed_manifest(ROOT, ("resource/model/ocr",))["resource/model/ocr/keys.txt"]
        self.assertTrue(package_android.matches_blob(path.read_bytes(), blob))


class OutTests(unittest.TestCase):
    def test_where_the_package_may_go(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            repo = base / "repo"
            (repo / ".build").mkdir(parents=True)
            write(repo / ".git", b"gitdir: elsewhere\n")
            other = base / "other-worktree"
            write(other / ".git", b"gitdir: elsewhere\n")
            (other / "artifacts" / "MaaNikki.app").mkdir(parents=True)
            self.assertEqual(package_android.check_out(repo / ".build" / "p6", repo), (repo / ".build" / "p6").resolve())
            self.assertEqual(package_android.check_out(base / "outside", repo), (base / "outside").resolve())
            for refused in (repo / "resource", repo / "artifacts", repo, repo / ".build" / ".." / "tasks",
                            other / "artifacts", other):
                with self.subTest(out=str(refused)), self.assertRaises(ValueError):
                    package_android.check_out(refused, repo)
            nested = repo / ".build" / "nested-worktree"
            write(nested / ".git", b"gitdir: elsewhere\n")
            for refused in (nested / "artifacts", nested):
                with self.subTest(out=str(refused)), self.assertRaises(ValueError):
                    package_android.check_out(refused, repo)
            # .build itself holds other outputs: not empty and unmarked.
            write(repo / ".build" / "upstream-base.json", b"{}\n")
            with self.assertRaises(ValueError):
                package_android.check_out(repo / ".build", repo)
            unmarked = base / "unmarked"
            write(unmarked / "MaaNikki.app" / "keep", b"someone else's\n")
            with self.assertRaises(ValueError):
                package_android.check_out(unmarked, repo)
            write(unmarked / package_android.MARKER, b"written by the wrapper\n")
            self.assertEqual(package_android.check_out(unmarked, repo), unmarked.resolve())
            write(base / "a-file", b"x")
            with self.assertRaises(ValueError):
                package_android.check_out(base / "a-file", repo)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                           "-c", "core.autocrlf=false", *args], capture_output=True, text=True, encoding="utf-8",
                          check=True).stdout


class ProvenanceTests(unittest.TestCase):
    def repo(self, folder: Path) -> Path:
        repo = folder / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        write(repo / "client" / "src" / "a.ts", b"export {};\n")
        write(repo / ".gitignore", b"/client/src-tauri/target/\n/.build/\n")
        for path, data in AGENT_FILES.items():
            write(repo / path, data)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "one")
        write(repo / package_android.CLIENT_BIN, b"\xcf\xfa\xed\xfe built")
        return repo

    def pinned(self, repo: Path) -> dict:
        return {"CARGO_TARGET_DIR": str(repo / "client" / "src-tauri" / "target")}

    def test_a_build_elsewhere_never_stamps_the_old_executable_at_the_default_path(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = self.repo(Path(folder))  # an older executable sits at client/src-tauri/target/release/mxu
            for environ in ({}, {"CARGO_TARGET_DIR": str(Path(folder) / "elsewhere")}):
                with self.subTest(environ=environ), self.assertRaises(ValueError):
                    package_android.write_stamp(repo, environ)
            self.assertFalse((repo / package_android.STAMP).exists())
            package_android.write_stamp(repo, self.pinned(repo))
        script = (ROOT / "scripts" / "android" / "package_macos_android.sh").read_text(encoding="utf-8")
        pin = script.index('export CARGO_TARGET_DIR="$root/client/src-tauri/target"')
        self.assertLess(pin, script.index("bash scripts/package_macos.sh"))
        stamp = script.index('"$py" -I -B scripts/android/package_android.py stamp')  # the bundled Python 3.12
        self.assertLess(script.index("bash scripts/package_macos.sh"), stamp)

    def test_skip_build_needs_the_wrappers_own_build_of_this_client_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = self.repo(Path(folder))
            with self.assertRaises(ValueError):  # no stamp: an executable of unknown origin
                package_android.check_stamp(repo)
            package_android.write_stamp(repo, self.pinned(repo))
            self.assertEqual(package_android.check_stamp(repo)["client_tree"], package_android.client_tree(repo))
            write(repo / package_android.CLIENT_BIN, b"\xcf\xfa\xed\xfe upstream only")
            with self.assertRaises(ValueError):  # replaced since
                package_android.check_stamp(repo)
            package_android.write_stamp(repo, self.pinned(repo))
            write(repo / "client" / "src" / "a.ts", b"export const changed = 1;\n")
            git(repo, "commit", "-q", "-am", "two")
            with self.assertRaises(ValueError):  # built from another client tree
                package_android.check_stamp(repo)

    def test_inputs_must_be_committed_and_the_manifest_comes_from_head(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = self.repo(Path(folder))
            self.assertEqual(package_android.dirty_inputs(repo), [])
            manifest = package_android.committed_manifest(repo)
            self.assertEqual(set(manifest), set(AGENT_FILES))
            self.assertEqual(manifest["agent/main.py"], package_android.blob_id(AGENT_FILES["agent/main.py"]))
            (repo / "agent" / "android" / "agent_main.py").unlink()  # missing from the working tree only
            write(repo / "agent" / "stray.py", b"# untracked\n")
            dirty = package_android.dirty_inputs(repo)
            self.assertEqual(len(dirty), 2, dirty)
            self.assertIn("agent/android/agent_main.py", package_android.committed_manifest(repo))
            with self.assertRaises(ValueError):
                package_android.preflight(Path(folder) / "out", False, repo)

    def test_a_clean_sparse_checkout_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = self.repo(Path(folder))
            write(repo / "resource" / "pipeline" / "daily_executors.json", b"{}\n")
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "resource")
            self.assertEqual(package_android.missing_inputs(repo), [])
            git(repo, "update-index", "--skip-worktree", "resource/pipeline/daily_executors.json")
            (repo / "resource" / "pipeline" / "daily_executors.json").unlink()
            self.assertEqual(package_android.dirty_inputs(repo), [], "git status stays clean")
            self.assertEqual(package_android.missing_inputs(repo), ["resource/pipeline/daily_executors.json"])
            with self.assertRaisesRegex(ValueError, "missing"):
                package_android.preflight(Path(folder) / "out", False, repo)

    def test_this_checkouts_head_has_the_required_files(self):
        manifest = package_android.committed_manifest(ROOT)
        for path in (*package_android.REQUIRED, "resource/pipeline/daily_executors.json"):
            self.assertIn(path, manifest)


class AssembleTests(unittest.TestCase):
    def test_the_android_additions_and_upstreams_app_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            app = fake_app(Path(folder))
            before = tree(app)
            out = out_dir(Path(folder))
            target = package_android.assemble(app, out, 2)
            self.assertEqual(tree(app), before, "upstream's staged app is only read")
            staged = target / "Contents" / "Resources" / "app"
            interface = json.loads((staged / "interface.json").read_text(encoding="utf-8"))
            self.assertEqual(interface["version"], f"{UPSTREAM_VERSION}-android.2")
            self.assertNotIn("import", interface)
            self.assertNotIn("telemetry", interface)
            self.assertIn("nikki_android", [item["name"] for item in interface["controller"]])
            self.assertEqual(len([t for t in interface["task"] if t.get("controller") == ["nikki_android"]]), 11)
            self.assertEqual((staged / "maafw" / "MaaAgentBinary" / "maatouch" / "universal" / "maatouch")
                             .read_bytes(), b"maatouch")
            self.assertTrue((out / package_android.MARKER).is_file())
            notes = (out / package_android.NOTES).read_text(encoding="utf-8")
            self.assertIn(f"{UPSTREAM_VERSION}-android.2", notes)
            self.assertIn("帮助改进", notes)
            self.assertIn(package_android.PREVIEW_HOME, notes)
            launcher = target / package_android.LAUNCHER
            self.assertEqual(launcher.read_text(encoding="utf-8"), package_android.LAUNCHER_TEXT)
            if os.name != "nt":
                self.assertTrue(os.access(launcher, os.X_OK))
            android = {p.relative_to(ROOT / "resource_android").as_posix()
                       for p in (ROOT / "resource_android").rglob("*") if p.is_file()}
            copied = {p.relative_to(staged / "resource_android").as_posix()
                      for p in (staged / "resource_android").rglob("*") if p.is_file()}
            self.assertEqual(copied, android)
            rest = {name: digest for name, digest in tree(target).items()
                    if not name.startswith(("Contents/Resources/app/resource_android/",
                                            "Contents/Resources/app/maafw/MaaAgentBinary/"))
                    and name not in ("Contents/Resources/app/interface.json", "Contents/MacOS/MaaNikki")}
            self.assertEqual(rest, {name: digest for name, digest in before.items()
                                    if name not in ("Contents/Resources/app/interface.json", "Contents/MacOS/MaaNikki")})
            package_android.assemble(app, out, 2)  # a marked output may be replaced

    def test_refusals_happen_before_anything_is_written(self):
        cases = {
            "no adb unit": lambda staged: (staged / "maafw" / "libMaaAdbControlUnit.dylib").unlink(),
            "another interface": lambda staged: (staged / "interface.json").write_bytes(b"{}\n"),
            "no maatouch": lambda staged: (staged / "python" / "lib" / "python3.12" / "site-packages" /
                                           "MaaAgentBinary" / "maatouch" / "universal" / "maatouch").unlink(),
            "no launcher": lambda staged: (staged.parents[1] / "MacOS" / "MaaNikki").unlink(),
        }
        for name, damage in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as folder:
                app = fake_app(Path(folder))
                damage(app / "Contents" / "Resources" / "app")
                out = out_dir(Path(folder))
                with self.assertRaises(ValueError):
                    package_android.assemble(app, out, 1)
                self.assertFalse(out.exists())
        with tempfile.TemporaryDirectory() as folder:
            app = fake_app(Path(folder))
            with self.assertRaises(ValueError):
                package_android.assemble(app, app / "Contents", 1)  # inside upstream's app (and not empty)


class LauncherTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "the launcher is a POSIX sh script for the macOS app")
    def test_the_launcher_switches_only_home_and_creates_it(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder) / "MaaNikki.app"
            launcher = app / package_android.LAUNCHER
            write(launcher, package_android.LAUNCHER_TEXT.encode("utf-8"))
            launcher.chmod(0o755)
            client = app / "Contents" / "Resources" / "app" / "MaaNikki"  # prints its HOME and environment
            write(client, b'#!/bin/sh\nenv | LC_ALL=C sort > "$OUT"\n')
            client.chmod(0o755)
            real = Path(folder) / "real home"  # a space, as in "Application Support"
            real.mkdir()
            out = Path(folder) / "env.txt"
            env = {"HOME": str(real), "PATH": "/usr/bin:/bin", "OUT": str(out), "KEEP": "same"}
            subprocess.run(["/bin/sh", str(launcher)], env=env, check=True, timeout=30)
            seen = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines() if "=" in line)
            preview = real / package_android.PREVIEW_HOME
            self.assertEqual(seen["HOME"], str(preview))
            self.assertTrue(preview.is_dir())
            for key in ("PATH", "OUT", "KEEP"):
                self.assertEqual(seen[key], env[key])
            self.assertEqual(set(seen) - {"PWD", "SHLVL", "_", "OLDPWD"}, set(env))
            subprocess.run(["/bin/sh", str(launcher)], env=env, check=True, timeout=30)  # existing folder: fine
            result = subprocess.run(["/bin/sh", str(launcher)], env={"PATH": "/usr/bin:/bin", "OUT": str(out)},
                                    capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)  # no HOME: refused, nothing started


class VerifyTests(unittest.TestCase):
    def package(self, folder: Path, drop=(), notes=True):
        app = fake_app(folder)
        out = out_dir(folder)
        target = package_android.assemble(app, out, 1)
        version = json.loads((target / "Contents" / "Resources" / "app" / "interface.json")
                             .read_text(encoding="utf-8"))["version"]
        archive = out / package_android.zip_name(version)
        with zipfile.ZipFile(archive, "w") as bundle:  # what ditto -c -k --keepParent and zip write, as names
            for item in sorted(target.rglob("*")):
                name = "MaaNikki.app/" + item.relative_to(target).as_posix()
                if item.is_file() and not any(part in name for part in drop):
                    bundle.write(item, name)
            if notes:
                bundle.write(out / package_android.NOTES, package_android.NOTES)
        sums = out / package_android.sums_name(version)
        sums.write_text(f"{package_android.sha256(archive)}  {archive.name}\n", encoding="utf-8", newline="\n")
        return out, archive, sums

    def test_a_matching_package_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            out, archive, _sums = self.package(Path(folder))
            report = package_android.verify(out, manifest=fake_manifest())
            self.assertEqual(report["zip"], archive.name)
            self.assertEqual(len(report["android_tasks"]), 11)

    def test_a_wrong_checksum_a_missing_or_changed_file_or_no_notes_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            out, archive, sums = self.package(Path(folder))
            sums.write_text(f"{'0' * 64}  {archive.name}\n", encoding="utf-8", newline="\n")
            with self.assertRaises(ValueError):
                package_android.verify(out, manifest=fake_manifest())
        for drop in ("MaaAgentBinary", "android_entries.json", "agent/android/agent_main.py"):
            with self.subTest(drop=drop), tempfile.TemporaryDirectory() as folder:
                out, _archive, _sums = self.package(Path(folder), drop=(drop,))
                with self.assertRaises(ValueError):
                    package_android.verify(out, manifest=fake_manifest())
        with tempfile.TemporaryDirectory() as folder:  # the zip's file differs from the committed one
            out, _archive, _sums = self.package(Path(folder))
            manifest = fake_manifest()
            manifest["agent/main.py"] = package_android.blob_id(b"# the committed main\n")
            with self.assertRaises(ValueError):
                package_android.verify(out, manifest=manifest)
        with tempfile.TemporaryDirectory() as folder:  # the committed manifest itself lacks a required file
            out, _archive, _sums = self.package(Path(folder))
            manifest = fake_manifest()
            del manifest["agent/android_dispatch.py"]
            with self.assertRaises(ValueError):
                package_android.verify(out, manifest=manifest)
        with tempfile.TemporaryDirectory() as folder:
            out, _archive, _sums = self.package(Path(folder), notes=False)
            with self.assertRaises(ValueError):
                package_android.verify(out, manifest=fake_manifest())
        with tempfile.TemporaryDirectory() as folder:  # upstream's launcher left in the zip (shared HOME)
            out, _archive, _sums = self.package(Path(folder), drop=("Contents/MacOS/MaaNikki",))
            with self.assertRaises(ValueError):
                package_android.verify(out, manifest=fake_manifest())

    def test_a_reporting_endpoint_left_in_the_interface_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            app = fake_app(Path(folder))
            out = out_dir(Path(folder))
            target = package_android.assemble(app, out, 1)
            path = target / "Contents" / "Resources" / "app" / "interface.json"
            interface = json.loads(path.read_text(encoding="utf-8"))
            interface["telemetry"] = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))["telemetry"]
            path.write_text(json.dumps(interface, ensure_ascii=False), encoding="utf-8", newline="\n")
            archive = out / package_android.zip_name(interface["version"])
            with zipfile.ZipFile(archive, "w") as bundle:
                for item in sorted(target.rglob("*")):
                    if item.is_file():
                        bundle.write(item, "MaaNikki.app/" + item.relative_to(target).as_posix())
                bundle.write(out / package_android.NOTES, package_android.NOTES)
            (out / package_android.sums_name(interface["version"])).write_text(
                f"{package_android.sha256(archive)}  {archive.name}\n", encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(ValueError, "reporting"):
                package_android.verify(out, manifest=fake_manifest())


if __name__ == "__main__":
    unittest.main()

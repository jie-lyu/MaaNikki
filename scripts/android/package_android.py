"""The Android additions to upstream's staged Mac package (called by scripts/android/package_macos_android.sh).

    python3 -I scripts/android/package_android.py preflight --out DIR [--skip-build]
    python3 -I scripts/android/package_android.py stamp
    python3 -I scripts/android/package_android.py assemble --app artifacts/MaaNikki.app --out DIR [--build N]
    python3 -I scripts/android/package_android.py verify --out DIR

``preflight`` runs before upstream's scripts/package_macos.sh: the package inputs must be committed (nothing modified or
untracked under them, every tracked file present: a sparse checkout is refused), ``--out`` must be a directory this
wrapper may write (not inside the repository except under ``.build/``, not inside another Git worktree, and empty or
carrying this wrapper's marker), and with ``--skip-build`` the reused client executable must carry the stamp the
wrapper wrote after its own build: the same ``HEAD:client`` tree and the same executable bytes (the commit is
recorded for information only). ``stamp`` writes that stamp after upstream's script has built the client with
``CARGO_TARGET_DIR`` pinned to the directory upstream stages from. ``assemble`` copies upstream's staged
``MaaNikki.app`` into DIR and adds what the Android emulator needs (docs/android-on-upstream-design.md 3.4): the
synthesised interface (scripts/android/interface.py) without upstream's telemetry and statistics endpoints and with
``version`` = ``<upstream>-android.<N>`` (a pre-release other than beta or rc: upstream's gates treat it as a debug
build), ``resource_android/`` and ``maafw/MaaAgentBinary`` (the Maatouch helper from the bundled Python's MaaFw
wheel, the same release as the dylibs); it also writes the Chinese notes the zip carries. ``verify`` checks the zip
against its checksum file, every committed file of ``resource/``, ``resource_android/``, ``agent/``, ``tasks/`` and
``options/`` (git ls-tree HEAD, compared
by Git blob id, not the working tree), the Adb pieces, the interface and the notes. Signing and zipping are the shell
wrapper's. Upstream's files and outputs are never written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "android"))  # run with -I, which leaves this directory off sys.path
from interface import android_interface, render  # noqa: E402

APP_DIR = Path("Contents/Resources/app")
MAATOUCH = Path("maatouch/universal/maatouch")
ADB_UNIT = "libMaaAdbControlUnit.dylib"
ANDROID_TAG = "android"
MARKER = ".maanikki-android-package"
NOTES = "README-android-preview.txt"
# The preview's own data directory (orchestrator 2026-12-07 03:3x): the client derives every data path from $HOME
# (get_app_data_dir: $HOME/Library/Application Support/MXU), so the package's launcher switches HOME to this folder
# under the real home before starting the client, creating it when missing, and changes nothing else in the environment.
PREVIEW_HOME = "Library/Application Support/MaaNikki-Android-Preview/home"
LAUNCHER = Path("Contents/MacOS/MaaNikki")
LAUNCHER_TEXT = f"""#!/bin/sh
# MaaNikki Android preview: its own data directory, apart from any official install (the client keeps its data under
# $HOME). Only HOME changes; an adb server already running keeps serving (it listens on its port, not under HOME).
[ -n "$HOME" ] || {{ echo "HOME is not set" >&2; exit 1; }}
HOME="$HOME/{PREVIEW_HOME}"
mkdir -p "$HOME" || exit 1
export HOME
# Pass a normalised absolute path: the client derives its root from it and rejects "..".
dir="$(cd "$(dirname "$0")/../Resources/app" && pwd -P)"
exec "$dir/MaaNikki" "$@"
"""
STAMP = Path(".build") / "android-package-client.json"
TARGET_DIR = Path("client/src-tauri/target")  # where upstream's scripts/package_macos.sh takes the executable from
CLIENT_BIN = TARGET_DIR / "release" / "mxu"
# Interface keys that name an upstream reporting endpoint (Sentry DSN and diagnostics upload, the statistics worker).
REPORTING_KEYS = ("telemetry", "statistics")
# What the package is built from: nothing under these may be modified or untracked when packaging starts.
INPUTS = ("agent", "ai", "resource", "resource_android", "tasks", "options", "licenses", "interface.json", "LICENSE",
          "THIRD_PARTY_NOTICES.md", "requirements.txt", "build/android", "scripts/android", "scripts/package_macos.sh",
          "client")
# Committed trees whose every file must be in the zip unchanged.
MANIFEST_TREES = ("resource", "resource_android", "agent", "tasks", "options")
REQUIRED = ("resource_android/pipeline/android_entries.json", "agent/android/agent_main.py", "agent/android_dispatch.py",
            "agent/main.py")
U64_MAX = 2 ** 64 - 1
JS_MAX_SAFE_INTEGER = 2 ** 53 - 1
# semver.org's regular expression for a version (no leading "v"), ASCII digits only, always matched in full.
SEMVER = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?", re.ASCII)

NOTES_TEXT = """MaaNikki 安卓模拟器预览包（{version}）

这是给维护者测试用的预览包，不是正式版。版本号 {version} 带着非正式的预发布标记，所以客户端按「调试版本」运行：

- 不检查更新：不会自动检查、不会自动下载；设置 → 更新 整块换成「当前为调试版本，已禁用自动更新功能」，也不能手动检查更新。
- 新用户引导的气泡里多一个「跳过（DEV）」按钮。
- 不上报任何数据：设置 → 常规 里「帮助改进」的四个开关（错误与运行诊断、路线与坐标调优、祝福闪光统计、任务统计）强制关闭并变灰；包里的接口也去掉了上报地址。

数据目录：预览包把自己的配置、日志和记录放在 ~/Library/Application Support/MaaNikki-Android-Preview/home 里（启动时把 HOME 换到这里，别的环境不变），和正式版的 ~/Library/Application Support/MXU 分开，两边互不改写。删掉这个文件夹，预览包的配置、日志和记录就回到第一次打开的样子（界面的少数显示偏好存在 WebKit 数据里，见下）。

- 预览包连接模拟器时用这个目录里的 adb 密钥。BlueStacks 可能弹出一次「允许 USB 调试」，点允许是预期的；本机已经有在运行的 adb 服务时会直接用它。
- 界面的 WebKit 数据目录可能仍在真实用户目录下的 ~/Library/WebKit/mxu（由系统决定，不跟 HOME 走）。
- 用过预览包之后，正式版的配置不受影响；正式版里的任何东西都不会在模拟器上运行（正式版没有安卓控制器，也没有安卓任务）。

这一版的变化（相比 0.9.44-android.8）：

- 拍照：相机页的标题是「大喵相机·普通模式」时现在也认得（以前只认「大喵相机」，带后缀就停下）。12-11 设备上认出、真按了一次快门。
- 朝夕心愿、星海拾光：「拍一张照片」或「点一个赞」如果在按下之前就停下（什么都没按，当天的记录也没写），任务现在用页面自己的返回箭头回到大世界，接着做另一个开关和领取，最后这一项记为没有完成，日志里写是哪一步、为什么停；以前这时整个任务就停了。按下以后出了意外，照旧整个停下。这一条设备上还没真走到过。
- 按快门以后等照片预览、领取以后关「恭喜获得」那一层：现场有一帧没读全时，会在新的几帧上再读（照片预览在原来的等待时间内，奖励层最多再判断 2 次）。这两处只有测试，设备上 12-11 当天已经拍过、领过，没法再试。
- 星绘图册点赞：第一张卡的图片在拇指正下方有一条明暗或颜色的分界线时，拇指认不出，任务不点、停下（12-11 见过一次，已知，还没修）。停下的话现在写的是拇指的哪一项没过、多少（例如「拇指形状 0.54，要 ≥ 0.75」），不再是「一直读不稳」。
- 停下时存的截图现在是 PNG（不压缩画质，一张约 1 MB），离线复查读到的就是任务当时判断的那一张。
- 星光结晶（预览）：现在角色在哪个地区都可以开始：角色不在星海时，任务自己把地图切换到星海读卡片，没收完就传送到星海的无界枢纽再继续，结束时角色停在无界枢纽（星之魄已经 3/3 时什么都不做，角色留在原地；在家园、室内、副本、剧情里任务会停下，请先回到大世界）。和 0.9.44-android.8 一样，仍然不在预设里，请通过「添加任务」添加，不带任何选项运行；仍然只走 2 号和 3 号路线（5、6 号路线要飞过海，还不走）。设计上遇到没见过的画面就停下、什么都不点；拾取提示一类很快过去的画面会自己等一会儿再接着走，每次运行最多 5 次，机器太忙、判断太慢时另算，最多 8 次。设备上 12-10 晚上 3 号、2 号路线各整条走过一次，没有停（开发用的走法，没按铃、没读标记）；星之魄 3/3 时任务说「已经收完」，什么都不走。按铃、扫描、走路连在一起的整个流程还没跑过。停下时请发回 MXU/logs/android/on_error/ 里这次的截图（UID 已涂黑）和任务日志里停下原因那几行。
- 其他和 0.9.44-android.8 一样：开页先读心愿、写计划（朝夕心愿积分 200 时贝壳的分值标签能单独读出，别的积分还没见过）；「拍一张照片」「星绘图册点一个赞」（默认关闭）只在心愿需要时做，有心愿没读到时照旧做，一个游戏日最多一次。「当天已经做过」的记录存在预览包自己的数据目录里，别的客户端当天拍过、点过它不知道。「注入活跃能量」「拍一张照片」「点一个赞」「兑换静谧水滴」都在设备上真跑过；「收获后再次挖掘」在安卓上还没真点过一次，打开之前请先告诉我们。

另外请注意：

- 把一个实例的控制器换成安卓模拟器之后，列表里原来的电脑端游戏任务还留着，只是取消勾选并标上「不支持当前控制器」。安卓任务请通过「添加任务」添加。如果列表里还勾着「倒计时」等特殊任务，请先取消勾选，否则这一批安卓任务开始不了。
- 如果在浏览器里开着 MaaNikki 的网页界面，客户端重启时这个页面可能把旧的配置写回去。重启客户端之前，请先关掉这个页面。

截图和日志里的游戏 UID：

- 安卓任务停下时，预览在 MXU/logs/android/on_error/ 里存一张截图和同名的说明（.json）。截图上 HUD 左下角和美鸭梨菜单这两处 UID 都已经涂黑。要发回截图，只发这个文件夹里的。
- MaaFramework 自己在任务失败时也会往 MXU/debug/on_error/ 存一张没有涂黑的整张截图。每一轮安卓任务结束时（以及下一轮开始时），预览会删掉这些截图里属于安卓任务的那些；客户端被强制结束或某张删不掉时，留到下一轮安卓任务开始时再删。
- MXU/debug/maafw.log（MaaFramework 的日志）记着游戏画面上识别到的文字，包括 UID。这个预览请不要用「导出日志」，也不要把 debug 文件夹发给别人。
"""


def _numeric_parts_fit(match: re.Match, limit: int) -> bool:
    return all(int(match.group(i)) <= limit for i in (1, 2, 3))


def rust_is_debug_version(version: str) -> bool:
    """telemetry.rs ``is_debug_version``: empty is not debug, ``DEBUG_VERSION`` is; every leading v/V is trimmed;
    ``semver::Version::parse`` (numeric parts must fit u64) must succeed; a pre-release is debug unless one of its
    dot-separated identifiers is ``beta`` or ``rc``; anything unparsable is not debug."""
    if not version:
        return False
    if version == "DEBUG_VERSION":
        return True
    match = SEMVER.fullmatch(version.lstrip("vV"))
    if not match or not _numeric_parts_fit(match, U64_MAX) or not match.group(4):
        return False
    return not any(tag in ("beta", "rc") for tag in match.group(4).split("."))


def ts_is_debug_version(version: str) -> bool:
    """updateService.ts ``isDebugVersion``: one leading v/V removed, then ``semver.parse`` (at most 256 characters,
    trimmed, an optional further ``v``, numeric parts at most Number.MAX_SAFE_INTEGER); a pre-release is debug unless
    a string identifier is ``beta`` or ``rc``."""
    if not version:
        return False
    if version == "DEBUG_VERSION":
        return True
    normalized = re.sub(r"^v", "", version, count=1, flags=re.IGNORECASE)
    if len(normalized) > 256:
        return False
    normalized = normalized.strip()
    match = SEMVER.fullmatch(normalized[1:] if normalized.startswith("v") else normalized)
    if not match or not _numeric_parts_fit(match, JS_MAX_SAFE_INTEGER) or not match.group(4):
        return False
    tags = [tag for tag in match.group(4).split(".")
            if not (re.fullmatch("[0-9]+", tag) and int(tag) < JS_MAX_SAFE_INTEGER)]
    return not any(tag in ("beta", "rc") for tag in tags)


def is_debug_version(version: str) -> bool:
    """Both of upstream's gates (Rust telemetry and the front end) treat ``version`` as a debug build."""
    return rust_is_debug_version(version) and ts_is_debug_version(version)


def android_version(upstream: str, build: int) -> str:
    """``<upstream>-android.<build>``; upstream's version must be a plain release (no pre-release, no build metadata,
    no leading v, numeric parts within both gates' limits), and the result must be a debug build for both gates."""
    match = SEMVER.fullmatch(upstream)
    if not match or match.group(4) or match.group(5) or not _numeric_parts_fit(match, JS_MAX_SAFE_INTEGER):
        raise ValueError(f"upstream version {upstream!r} is not a plain release version like 0.9.44")
    if build < 1:
        raise ValueError("the Android build number starts at 1")
    version = f"{upstream}-{ANDROID_TAG}.{build}"
    if not is_debug_version(version):  # never ship an Android package that a gate would treat as a release
        raise ValueError(f"{version} would not be treated as a debug build")
    return version


def package_interface(upstream_version: str, build: int) -> dict:
    interface = android_interface()
    if interface.get("version") != upstream_version:
        raise ValueError(f"the synthesised interface's version {interface.get('version')!r} is not upstream's "
                         f"{upstream_version!r}")
    for key in REPORTING_KEYS:
        interface.pop(key, None)
    interface["version"] = android_version(upstream_version, build)
    return interface


def reporting_strings(interface: dict) -> list:
    """Every string value under the interface's reporting keys (the endpoints the package must not carry)."""
    found = []

    def walk(value):
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and value.strip():
            found.append(value)

    for key in REPORTING_KEYS:
        walk(interface.get(key))
    return found


def git(*args: str, root: Path = ROOT) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          check=True).stdout


def committed_manifest(root: Path = ROOT, trees=MANIFEST_TREES) -> dict:
    """``{path: Git blob id}`` for every file committed at HEAD under ``trees`` (symlinks and submodules excluded)."""
    manifest = {}
    for line in git("ls-tree", "-r", "-z", "HEAD", "--", *trees, root=root).split("\0"):
        if not line:
            continue
        meta, _, path = line.partition("\t")
        mode, kind, blob = meta.split()
        if kind == "blob" and mode in ("100644", "100755"):
            manifest[path] = blob
    return manifest


def blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def matches_blob(data: bytes, blob: str) -> bool:
    """The packaged bytes are the committed blob, as checked out: .gitattributes text files (e.g. resource/model/ocr/
    keys.txt, eol=crlf) are stored with LF and checked out with CRLF."""
    return blob_id(data) == blob or (b"\r\n" in data and blob_id(data.replace(b"\r\n", b"\n")) == blob)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_out(out: Path, root: Path = ROOT) -> Path:
    """The resolved ``--out`` if this wrapper may write it, else ValueError."""
    out, root = Path(out).resolve(), Path(root).resolve()
    build = root / ".build"
    if out == root or root in out.parents:
        if build not in out.parents:
            raise ValueError(f"{out} is inside the repository; use a directory under {build}")
        for parent in (out, *out.parents):  # another worktree nested under .build/
            if parent == root:
                break
            if (parent / ".git").exists():
                raise ValueError(f"{out} is inside the Git worktree {parent}")
    else:
        for parent in (out, *out.parents):
            if (parent / ".git").exists():
                raise ValueError(f"{out} is inside the Git worktree {parent}")
    if out.exists():
        if not out.is_dir():
            raise ValueError(f"{out} is not a directory")
        if any(out.iterdir()) and not (out / MARKER).is_file():
            raise ValueError(f"{out} is not empty and was not written by this wrapper (no {MARKER})")
    return out


def dirty_inputs(root: Path = ROOT) -> list:
    status = git("status", "--porcelain=v1", "--untracked-files=all", "--", *INPUTS, root=root)
    return [line for line in status.splitlines() if line.strip()]


def missing_inputs(root: Path = ROOT) -> list:
    """Tracked package inputs absent from the working tree (git status does not show skip-worktree files)."""
    tracked = git("ls-files", "-z", "--", *INPUTS, root=root).split("\0")
    return [path for path in tracked if path and not (root / path).is_file() and not (root / path).is_symlink()]


def pinned_target_dir(root: Path = ROOT) -> Path:
    return (root / TARGET_DIR).resolve()


def check_target_dir(environ, root: Path = ROOT) -> None:
    """The build ran with CARGO_TARGET_DIR pinned to the directory upstream stages from (else an older executable
    there would be staged and stamped while Cargo built elsewhere)."""
    value = environ.get("CARGO_TARGET_DIR")
    if not value or Path(value).resolve() != pinned_target_dir(root):
        raise ValueError(f"CARGO_TARGET_DIR is {value!r}, not {pinned_target_dir(root)}: the executable upstream "
                         "stages may not be the one just built")


def client_tree(root: Path = ROOT) -> str:
    return git("rev-parse", "HEAD:client", root=root).strip()


def write_stamp(root: Path = ROOT, environ=None) -> dict:
    """After the wrapper's own build: which client tree the executable was built from."""
    check_target_dir(os.environ if environ is None else environ, root)
    binary = root / CLIENT_BIN
    stamp = {"commit": git("rev-parse", "HEAD", root=root).strip(), "client_tree": client_tree(root),
             "sha256": sha256(binary)}
    (root / STAMP).parent.mkdir(parents=True, exist_ok=True)
    (root / STAMP).write_text(json.dumps(stamp, indent=2) + "\n", encoding="utf-8", newline="\n")
    return stamp


def check_stamp(root: Path = ROOT) -> dict:
    """With ``--skip-build``: the reused executable is the one the wrapper built from this client tree."""
    path, binary = root / STAMP, root / CLIENT_BIN
    if not path.is_file() or not binary.is_file():
        raise ValueError(f"--skip-build needs {CLIENT_BIN} built by this wrapper (no {STAMP}); build without it once")
    stamp = json.loads(path.read_text(encoding="utf-8"))
    if stamp.get("client_tree") != client_tree(root):
        raise ValueError(f"{CLIENT_BIN} was built from another client tree ({stamp.get('commit')}); rebuild")
    if stamp.get("sha256") != sha256(binary):
        raise ValueError(f"{CLIENT_BIN} changed since the wrapper built it; rebuild")
    return stamp


def preflight(out: Path, skip_build: bool, root: Path = ROOT) -> Path:
    target = check_out(out, root)
    dirty = dirty_inputs(root)
    if dirty:
        raise ValueError("package inputs are not committed: " + "; ".join(dirty[:5]))
    missing = missing_inputs(root)
    if missing:
        raise ValueError("tracked package inputs are missing from the working tree: " + "; ".join(missing[:5]))
    if skip_build:
        check_stamp(root)
    return target


def agent_binary(app: Path) -> Path:
    """MaaAgentBinary from the bundled Python's MaaFw wheel (beside its ``maa`` package)."""
    found = sorted((app / APP_DIR / "python").glob("lib/python3*/site-packages/MaaAgentBinary"))
    if len(found) != 1 or not (found[0] / MAATOUCH).is_file():
        raise ValueError(f"the bundled Python has no single MaaAgentBinary with {MAATOUCH}: {found}")
    return found[0]


def assemble(app: Path, out: Path, build: int, root: Path = ROOT) -> Path:
    """The Android package's app under ``out``; upstream's staged app is only read."""
    app = app.resolve()
    out = check_out(out, root)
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
    if not (app / LAUNCHER).is_file():
        raise ValueError(f"upstream's staged app has no launcher {LAUNCHER}")
    source_binary = agent_binary(app)
    upstream_version = json.loads((root / "interface.json").read_text(encoding="utf-8-sig"))["version"]
    interface = package_interface(upstream_version, build)  # all checks before the first write
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("written by scripts/android/package_macos_android.sh\n", encoding="utf-8")
    target = out / app.name
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(app, target, symlinks=True)
    bin_dir = target / APP_DIR
    (bin_dir / "interface.json").write_text(render(interface), encoding="utf-8", newline="\n")
    shutil.copytree(root / "resource_android", bin_dir / "resource_android", symlinks=False)
    shutil.copytree(source_binary, bin_dir / "maafw" / "MaaAgentBinary", symlinks=False)
    launcher = target / LAUNCHER
    launcher.write_text(LAUNCHER_TEXT, encoding="utf-8", newline="\n")
    launcher.chmod(0o755)
    (out / NOTES).write_text(NOTES_TEXT.format(version=interface["version"]), encoding="utf-8", newline="\n")
    return target


def zip_name(version: str) -> str:
    return f"MaaNikki-v{version}-macos-arm64.zip"


def sums_name(version: str) -> str:
    return f"MaaNikki-v{version}-macos-arm64-SHA256SUMS.txt"


def verify(out: Path, root: Path = ROOT, manifest: dict | None = None) -> dict:
    """The zip matches its checksum file and carries the Android additions; raises ValueError otherwise."""
    out = Path(out).resolve()
    interface = json.loads((out / "MaaNikki.app" / APP_DIR / "interface.json").read_text(encoding="utf-8"))
    version = interface["version"]
    if not is_debug_version(version):
        raise ValueError(f"the package's version {version} would be treated as a release")
    archive, sums = out / zip_name(version), out / sums_name(version)
    expected, _, name = sums.read_text(encoding="utf-8").strip().partition("  ")
    if name != archive.name or expected != sha256(archive):
        raise ValueError(f"{sums.name} does not match {archive.name}")
    manifest = committed_manifest(root) if manifest is None else manifest
    missing_required = [path for path in REQUIRED if path not in manifest]
    if missing_required:
        raise ValueError(f"the committed manifest lacks {missing_required}")
    prefix = "MaaNikki.app/Contents/Resources/app/"
    upstream = json.loads((root / "interface.json").read_text(encoding="utf-8-sig"))
    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        mismatched = [path for path, blob in sorted(manifest.items())
                      if prefix + path not in names or not matches_blob(bundle.read(prefix + path), blob)]
        missing = [path for path in (f"maafw/MaaAgentBinary/{MAATOUCH.as_posix()}", f"maafw/{ADB_UNIT}")
                   if prefix + path not in names]
        packed_text = bundle.read(prefix + "interface.json").decode("utf-8")
        notes = bundle.read(NOTES).decode("utf-8") if NOTES in names else ""
        launcher_name = "MaaNikki.app/" + LAUNCHER.as_posix()
        launcher = bundle.read(launcher_name).decode("utf-8") if launcher_name in names else ""
    if mismatched or missing:
        raise ValueError(f"the zip lacks or differs from the committed {(mismatched + missing)[:5]}")
    packed = json.loads(packed_text)
    if packed != interface or "import" in packed:
        raise ValueError("the zip's interface is not the expanded Android interface")
    leaked = [key for key in REPORTING_KEYS if key in packed]
    leaked += [value for value in reporting_strings(upstream) if value in packed_text]
    if leaked:
        raise ValueError(f"the zip's interface still carries reporting configuration: {leaked[:3]}")
    controllers = [item["name"] for item in packed["controller"]]
    android_tasks = [task["name"] for task in packed["task"] if task.get("controller") == ["nikki_android"]]
    overlay = json.loads((Path(root) / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
    if "nikki_android" not in controllers or android_tasks != [task["name"] for task in overlay["task"]]:
        raise ValueError(f"the zip's interface has controllers {controllers} and Android tasks {android_tasks}")
    if version not in notes or "帮助改进" not in notes or PREVIEW_HOME not in notes:
        raise ValueError(f"the zip has no {NOTES} for {version}")
    if launcher != LAUNCHER_TEXT:
        raise ValueError(f"the zip's {LAUNCHER} is not the preview launcher with its own HOME")
    return {"version": version, "zip": archive.name, "sha256": expected, "committed_files": len(manifest),
            "controllers": controllers, "android_tasks": android_tasks}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    first = commands.add_parser("preflight")
    first.add_argument("--out", type=Path, required=True)
    first.add_argument("--skip-build", action="store_true")
    commands.add_parser("stamp")
    build = commands.add_parser("assemble")
    build.add_argument("--app", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--build", type=int, default=1)
    check = commands.add_parser("verify")
    check.add_argument("--out", type=Path, required=True)
    commands.add_parser("version").add_argument("--build", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        if args.command == "preflight":
            print(preflight(args.out, args.skip_build))
        elif args.command == "stamp":
            print(json.dumps(write_stamp(), indent=2))
        elif args.command == "assemble":
            print(assemble(args.app, args.out, args.build))
        elif args.command == "verify":
            print(json.dumps(verify(args.out), ensure_ascii=True, indent=2))
        else:
            upstream = json.loads((ROOT / "interface.json").read_text(encoding="utf-8-sig"))["version"]
            print(android_version(upstream, args.build))
    except (ValueError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

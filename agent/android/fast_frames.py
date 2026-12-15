"""Fast frames (speed track, lead 77): screen frames from a DroidCast_raw server on the device instead of the
controller's screencap. A dev switch, off by default: only when this process's environment sets FAST_FRAMES_ENV (only
scripts/android/runner.py does, for its --fast-frames runs) and the pinned APK is on disk. Fast frames serve looks only
(AndroidRuntime.look_frame: position, heading, the look between steps): a frame that decides or confirms a tap, a key,
a gesture or text stays a controller capture (the orchestrator, 2026-12-11: the guards' colour thresholds, template
bounds and OCR are fitted on RGB888; these frames are RGB565 and resampled on the device), and the input paths refuse
a fast frame (is_fast).

The server (Torther/DroidCast_raw 1.0, Apache-2.0, derived from rayworks/DroidCast) is a plain APK run with
``app_process`` from /data/local/tmp, never installed. Its file is neither committed nor packaged (the orchestrator,
2026-12-11): it is read from a local path (FAST_FRAMES_ENV's value, or DEFAULT_APK under the checkout's .build/), its
SHA256 checked against APK_SHA256 before it is pushed and again on the device; without it the channel is off.

What a fast frame is: GET /screenshot?width=W&height=H on an ``adb forward`` (adb's listener, on the loopback
interface, on a port adb chooses) returns W*H RGB565 pixels; the buffer's orientation follows the display's natural
orientation (this emulator's is portrait), so it is decided once per start by measurement (calibrate: the orientation
whose frame matches a controller capture of the same moment, clearly better than the others), never assumed.

Health (every failure is logged, never silent; each capture without a fast frame falls back to the controller):
- each request has a timeout (REQUEST_TIMEOUT) and must return exactly W*H*2 bytes with HTTP 200;
- a referee: every REFEREE_SECONDS, and whenever the fast frames have been byte-identical for FREEZE_SECONDS, one
  capture is taken by the controller instead and compared with a fast frame fetched right after it; a mean absolute
  difference above REFEREE_MAD twice in a row counts as a failure (a frozen or wrong server);
- a failure stops the server; the next capture starts it again once (RESTARTS); a failure after that turns the
  channel off for the run (the process's life) with one logged line.
The frame's clock is unchanged: AndroidRuntime._capture samples ``dispatched`` right before grab() sends its request.
Risk 735 (the shutter's quiet window, DeviceInputState.begin_quiet): every frame request, whoever asks (a capture's
grab(), reference(), a start's first answers in prepare(), android.steer's own grab() calls), passes _fetch's gate,
DeviceInputState.dispatching (android.device.QuietDispatch: the innermost lock, held from the admission through the
GET's submission; refused while a window is open, else noted as the latest dispatch, last_dispatch). A refused request
is no failure (QuietWindow): grab() returns None, reference() does nothing, a start is undone and left to a later
capture; prepare() starts nothing in a window.

Cleanup (close, also at interpreter exit; a start first removes what a killed earlier run left): the server process
killed, the forward removed, the pushed file removed, each verified by a read-back.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

FAST_FRAMES_ENV = "MAANIKKI_ANDROID_FAST_FRAMES"  # "1": DEFAULT_APK; otherwise the APK's path
APK_NAME = "DroidCast_raw-release-1.0.apk"
APK_SHA256 = "7d10b1ee91fe9be39a9f79eb6ac15616d3c0fa3537066b930316667fb4213b93"
DEFAULT_APK = Path(__file__).resolve().parents[2] / ".build" / "fast-frames" / APK_NAME
REMOTE_APK = "/data/local/tmp/maanikki-fast-frames.apk"
SERVER_MAIN = "ink.mol.droidcast_raw.Main"
DEVICE_PORT = 53530  # not the server's default 53516, so another tool's DroidCast is never ours to clean up
MARKER = f"{SERVER_MAIN} --port={DEVICE_PORT}"

REQUEST_TIMEOUT = 2.0  # seconds per frame request (a 1280x720 frame took 34 ms median, 41 ms worst, on 12-11)
START_TIMEOUT = 10.0  # seconds from launching the server to its first answer
ADB_TIMEOUT = 15.0  # seconds per adb command
CALIBRATION_MAD = 10.0  # the matching orientation's difference from the controller frame (12-11: 2.3-3.1)
CALIBRATION_RATIO = 3.0  # ... and every other orientation's at least this many times larger (12-11: 25 and more)
REFEREE_MAD = 12.0
REFEREE_SECONDS = 30.0
FREEZE_SECONDS = 2.0
RESTARTS = 1
CALIBRATIONS = 3  # inconclusive calibrations before it counts as a failure

ORIENTATIONS = ("landscape", "cw", "ccw")


def _expansion_table() -> np.ndarray:
    """RGB565 value -> BGR bytes, each channel bit-replicated to 8 bits (31 -> 255, 63 -> 255)."""
    v = np.arange(65536, dtype=np.uint32)
    r, g, b = (v >> 11) & 31, (v >> 5) & 63, v & 31
    return np.stack([(b << 3) | (b >> 2), (g << 2) | (g >> 4), (r << 3) | (r >> 2)], axis=1).astype(np.uint8)


_TABLE = None


def rgb565_to_bgr(pixels: np.ndarray) -> np.ndarray:
    """A 2-D uint16 RGB565 array -> the same-shaped BGR uint8 image."""
    global _TABLE
    if _TABLE is None:
        _TABLE = _expansion_table()
    return np.take(_TABLE, pixels, axis=0)


def orient(body: bytes, width: int, height: int, orientation: str) -> np.ndarray:
    """The server's body for a width x height request -> a height x width BGR frame, turned per ``orientation``."""
    pixels = np.frombuffer(body, dtype="<u2")
    if orientation == "landscape":
        grid = pixels.reshape(height, width)
    elif orientation == "cw":
        grid = np.rot90(pixels.reshape(width, height), k=-1)
    elif orientation == "ccw":
        grid = np.rot90(pixels.reshape(width, height), k=1)
    else:
        raise ValueError(orientation)
    return rgb565_to_bgr(np.ascontiguousarray(grid))


def mean_difference(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


def sha256_of(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


class Adb:
    """The adb client for one serial: short commands with a timeout, and the server's long-lived shell."""

    def __init__(self, path: str, serial: str):
        self.path, self.serial = path, serial

    def run(self, *args, timeout=ADB_TIMEOUT) -> tuple[int, str]:
        try:
            done = subprocess.run([self.path, "-s", self.serial, *args], capture_output=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as error:
            return -1, str(error)
        return done.returncode, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")

    def spawn(self, command: str):
        extra = {"start_new_session": True} if os.name == "posix" else {}
        return subprocess.Popen([self.path, "-s", self.serial, "shell", command], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **extra)


class FastFrames:
    """One device's fast frame channel. Thread-safe; prepare() outside the device-input lock, grab() and reference()
    may be called under it (they talk HTTP only, never adb)."""

    def __init__(self, adb, apk_path, log=print, clock=time.monotonic, http_host="127.0.0.1"):
        self.adb, self.apk_path, self.log, self.clock = adb, Path(apk_path), log, clock
        self.http_host = http_host
        self.lock = threading.RLock()
        self.disabled = None  # the reason, once off for the run
        self.running = False
        self.needs_stop = False  # a failure under the input lock: prepare() (or close()) stops the server
        self.calibrations = 0
        self.restarts_left = RESTARTS
        self.process = None
        self.device_pid = None
        self.local_port = None
        self.server_output = []
        self._conn = None
        self.size = None  # (width, height) of the controller's frames, from the calibration
        self.orientation = None
        self.referee_due = False
        self.mismatches = 0
        self.last_referee = 0.0
        self.last_body = None
        self.same_since = None
        self.stats = {"starts": 0, "fetched": 0, "failed": 0, "fallbacks": 0, "worst_ms": 0.0, "referees": 0,
                      "referee_mad_max": 0.0, "calibration": None}

    # ---- lifecycle (adb; never under the device-input lock) ----

    def prepare(self, log=None) -> bool:
        """Outside the device-input lock: finish a stop a failure asked for, start the server if it is not running
        (first use, or the one restart after a failure); True when frames can be fetched."""
        with self.lock:
            if log is not None:
                self.log = log
            if self.needs_stop:
                self._stop_server()
            if self.disabled is not None:
                return False
            if self.running:
                return True
            if quiet():  # risk 735: a start fetches a frame; the next capture starts it
                return False
            self.stats["starts"] += 1
            try:
                error, permanent = self._start()
            except QuietWindow:  # risk 735: a window opened during the start: undone, no failure counted
                self._stop_server()
                return False
            if error is None:
                self.running = True
                if self.stats["starts"] > 1:
                    self.log("快速截图：服务已重启。")
                return True
            self._stop_server()
            if permanent or self.restarts_left <= 0:
                self._disable(error)
                return False
            self.restarts_left -= 1
            self.log(f"快速截图：启动失败（{error}），下一次截图再试一次，这次用控制器截图。")
            return False

    def _start(self):
        """Push, launch, forward, first answer: (None, False), or (error text, whether retrying cannot help)."""
        if not self.apk_path.is_file():
            return f"没有 APK 文件 {self.apk_path}", True
        if sha256_of(self.apk_path) != APK_SHA256:
            return "APK 文件的 SHA256 和固定值不符", True
        error = self._launch()
        return error, False

    def _launch(self):
        self._remove_leftovers()
        rc, out = self.adb.run("push", str(self.apk_path), REMOTE_APK)
        if rc != 0:
            return f"push 失败（{out.strip()[:120]}）"
        rc, out = self.adb.run("shell", f"sha256sum {REMOTE_APK}")
        if rc != 0 or not out.strip().startswith(APK_SHA256):
            return "设备上的 APK 的 SHA256 不符"
        self.server_output = []
        self.device_pid = None
        self.process = self.adb.spawn(f"echo FFPID=$$; export CLASSPATH={REMOTE_APK}; "
                                      f"exec app_process / {MARKER}")
        threading.Thread(target=self._read_server, args=(self.process,), daemon=True).start()
        rc, out = self.adb.run("forward", "tcp:0", f"tcp:{DEVICE_PORT}")
        port = out.strip().splitlines()[-1].strip() if out.strip() else ""
        if rc != 0 or not port.isdigit():
            return f"adb forward 失败（{out.strip()[:120]}）"
        self.local_port = int(port)
        deadline = self.clock() + START_TIMEOUT
        while self.clock() < deadline:
            if self.process.poll() is not None:
                return "服务进程退出了"
            try:
                self._fetch(64, 36)
                if self.device_pid is None:
                    return "服务没有报告进程号"
                return None
            except (OSError, http.client.HTTPException, ValueError):
                time.sleep(0.2)
        return "服务没有回应"

    def _read_server(self, process):
        for raw in iter(process.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line.startswith("FFPID=") and line[6:].isdigit():
                self.device_pid = int(line[6:])
            elif len(self.server_output) < 50:
                self.server_output.append(line)

    def _device_pids(self) -> list[int]:
        rc, out = self.adb.run("shell", "ps -A -o PID,ARGS")
        if rc != 0:
            return []
        return [int(line.split()[0]) for line in out.splitlines()
                if MARKER in line and line.split() and line.split()[0].isdigit()]

    def _our_forwards(self) -> list[str]:
        rc, out = self.adb.run("forward", "--list")
        if rc != 0:
            return []
        return [parts[1] for parts in (line.split() for line in out.splitlines())
                if len(parts) == 3 and parts[0] == self.adb.serial and parts[2] == f"tcp:{DEVICE_PORT}"]

    def _remove_leftovers(self):
        """What an earlier run of ours left (it was killed before close()): the server and the forward."""
        for pid in self._device_pids():
            self.adb.run("shell", f"kill {pid}")
        for local in self._our_forwards():
            self.adb.run("forward", "--remove", local)

    def _stop_server(self):
        self._close_conn()
        self.running = False
        if self.process is None and self.device_pid is None and self.local_port is None:
            self.needs_stop = False  # nothing was launched: no adb command at all
            self.size = self.orientation = None
            return
        if self.device_pid is not None:
            self.adb.run("shell", f"kill {self.device_pid}")
        for pid in self._device_pids():
            self.adb.run("shell", f"kill {pid}")
        if self.process is not None:
            try:
                self.process.terminate()
                self.process.wait(timeout=3)
            except Exception:  # noqa: BLE001 - a stuck adb client is killed
                try:
                    self.process.kill()
                except OSError:
                    pass
            self.process = None
        if self.local_port is not None:
            self.adb.run("forward", "--remove", f"tcp:{self.local_port}")
            self.local_port = None
        self.device_pid = None
        self.needs_stop = False
        self.size = self.orientation = None
        self.calibrations = 0
        self.last_body = self.same_since = None

    def close(self) -> dict:
        """Stop everything and read back that it is gone: {'process', 'forward', 'file'}: True when verified gone."""
        with self.lock:
            touched = self.stats["starts"] > 0
            self._stop_server()
            if not touched:
                return {"process": True, "forward": True, "file": True}
            self.adb.run("shell", f"rm -f {REMOTE_APK}")
            rc, out = self.adb.run("shell", f"ls {REMOTE_APK} 2>&1; echo __rc=$?")
            gone = {"process": not self._device_pids(), "forward": not self._our_forwards(),
                    "file": rc == 0 and "__rc=0" not in out}
            self.log(f"快速截图：已清理（进程{'已结束' if gone['process'] else '还在'}，端口转发"
                     f"{'已删除' if gone['forward'] else '还在'}，设备上的文件{'已删除' if gone['file'] else '还在'}）。")
            return gone

    def _disable(self, reason):
        """Off for the run (the process's life), with one logged line. Called outside the input lock only."""
        self.disabled = reason
        self._stop_server()
        self.log(f"快速截图通道本次运行关闭：{reason}；改用控制器截图。")

    def _fail(self, reason):
        """A running server failed (possibly under the input lock: no adb here). It stops at the next prepare(), which
        starts it again once (RESTARTS); a failure after that turns the channel off for the run."""
        self.stats["failed"] += 1
        self._close_conn()
        self.running = False
        self.needs_stop = True
        if self.restarts_left > 0:
            self.restarts_left -= 1
            self.log(f"快速截图出错：{reason}；下一次截图前重启服务，这次用控制器截图。")
        else:
            self.disabled = reason
            self.log(f"快速截图通道本次运行关闭：{reason}；改用控制器截图。")

    # ---- frames (HTTP only) ----

    def _close_conn(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
            self._conn = None

    def _fetch(self, width, height) -> bytes:
        from android.device import device_input
        try:
            # Risk 735: the one gate of every frame request, admitted and submitted under the dispatch lock
            # (QuietDispatch.dispatching): no quiet window opens between them; the answer is read after it.
            with device_input().dispatching() as admitted:
                if not admitted:
                    raise QuietWindow("quiet window")
                if self._conn is None:
                    self._conn = http.client.HTTPConnection(self.http_host, self.local_port, timeout=REQUEST_TIMEOUT)
                self._conn.request("GET", f"/screenshot?width={width}&height={height}")
            response = self._conn.getresponse()
            body = response.read()
        except QuietWindow:
            raise  # nothing sent: the connection stays
        except BaseException:
            self._close_conn()
            raise
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        if len(body) != width * height * 2:
            raise ValueError(f"{len(body)} 字节，应为 {width * height * 2}")
        return body

    def _timed_fetch(self):
        started = self.clock()
        try:
            body = self._fetch(*self.size)
        except QuietWindow:
            return None  # risk 735: nothing requested; no failure
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._fail(f"取帧失败（{type(error).__name__}: {str(error)[:80]}）")
            return None
        elapsed = (self.clock() - started) * 1000
        self.stats["fetched"] += 1
        self.stats["worst_ms"] = max(self.stats["worst_ms"], round(elapsed, 1))
        return body

    def grab(self):
        """A fast frame (BGR, the controller's size), or None: the caller takes the controller's screencap and hands
        it to reference(). None while not running or not calibrated, when a referee is due, or on a failure."""
        with self.lock:
            if not self.running or self.orientation is None:
                self.stats["fallbacks"] += 1
                return None
            now = self.clock()
            if self.referee_due or now - self.last_referee >= REFEREE_SECONDS:
                self.referee_due = True
                self.stats["fallbacks"] += 1
                return None
            body = self._timed_fetch()
            if body is None:
                self.stats["fallbacks"] += 1
                return None
            if body != self.last_body or self.same_since is None:
                self.same_since = now  # the first frame of a run of identical frames
            elif now - self.same_since >= FREEZE_SECONDS:
                self.referee_due = True  # this frame is still served; the next capture is refereed
            self.last_body = body
            return orient(body, *self.size, self.orientation)

    def reference(self, frame):
        """A controller frame just taken (for a capture grab() declined): calibrates, or referees, against a fast
        frame fetched now."""
        with self.lock:
            if not self.running or frame is None or getattr(frame, "ndim", 0) != 3:
                return
            if self.orientation is None:
                self._calibrate(frame)
            elif self.referee_due or self.clock() - self.last_referee >= REFEREE_SECONDS:
                self._referee(frame)

    def _calibrate(self, frame):
        height, width = frame.shape[:2]
        self.size = (width, height)
        body = self._timed_fetch()
        if body is None:
            return
        scores = {name: round(mean_difference(orient(body, width, height, name), frame), 2)
                  for name in (ORIENTATIONS if width != height else ORIENTATIONS[:1])}
        best = min(scores, key=scores.get)
        others = [value for name, value in scores.items() if name != best]
        self.stats["calibration"] = scores
        if scores[best] <= CALIBRATION_MAD and all(value >= CALIBRATION_RATIO * max(scores[best], 0.5)
                                                   for value in others):
            self.orientation = best
            self.last_referee = self.clock()
            self.referee_due = False
            self.log(f"快速截图：方向 {best}，和控制器截图的平均差 {scores}。")
        else:
            self.calibrations += 1  # a scene change between the two captures (a fade, a teleport) is retried
            self.log(f"快速截图：方向还不能确定（平均差 {scores}，第 {self.calibrations} 次）。")
            if self.calibrations >= CALIBRATIONS:
                self._fail(f"方向不能确定（平均差 {scores}）")

    def _referee(self, frame):
        body = self._timed_fetch()
        if body is None:
            return
        mad = round(mean_difference(orient(body, *self.size, self.orientation), frame), 2)
        self.stats["referees"] += 1
        self.stats["referee_mad_max"] = max(self.stats["referee_mad_max"], mad)
        if mad <= REFEREE_MAD:
            self.mismatches = 0
            self.referee_due = False
            self.last_referee = self.clock()
            self.same_since = None
            return
        self.mismatches += 1
        self.log(f"快速截图：和控制器截图不一致（平均差 {mad}，第 {self.mismatches} 次）。")
        if self.mismatches >= 2:
            self.mismatches = 0
            self._fail("连续两次和控制器截图不一致")


class QuietWindow(Exception):
    """Risk 735: a frame request refused by the quiet window (no OSError/ValueError: no failure handler takes it)."""


def quiet() -> bool:
    """Risk 735: a quiet window is open (DeviceInputState.quiet_left): no fast frame may be requested now."""
    from android.device import device_input
    return device_input().quiet_left() > 0


_FAST_FRAMES: dict = {}  # id(frame) -> weakref: the frames this process took from a fast source
_FAST_LOCK = threading.Lock()


def mark_fast(frame):
    """Record ``frame`` as a fast frame (AndroidRuntime.look_frame's); returns it."""
    import weakref
    if frame is not None:
        with _FAST_LOCK:
            for key in [key for key, ref in _FAST_FRAMES.items() if ref() is None]:
                del _FAST_FRAMES[key]
            _FAST_FRAMES[id(frame)] = weakref.ref(frame)
    return frame


def is_fast(frame) -> bool:
    """True for a frame taken from a fast source: it may serve looks only, never an input's decision."""
    if frame is None:
        return False
    ref = _FAST_FRAMES.get(id(frame))
    return ref is not None and ref() is frame


_SOURCES: dict = {}
_SOURCES_LOCK = threading.Lock()


def apk_path_from_environment():
    """The APK path the switch names, or None when the switch is off."""
    value = os.environ.get(FAST_FRAMES_ENV, "").strip()
    if not value or value == "0":
        return None
    return DEFAULT_APK if value == "1" else Path(value)


def source_for(controller):
    """The process's fast frame channel for ``controller``'s device, or None when the switch is off or the controller
    is not an ADB one."""
    apk = apk_path_from_environment()
    if apk is None:
        return None
    try:
        info = controller.info
    except Exception:  # noqa: BLE001 - no info, no channel
        return None
    if not isinstance(info, dict) or info.get("type") != "adb":
        return None
    path, serial = info.get("adb_path"), info.get("adb_serial")
    if not isinstance(path, str) or not isinstance(serial, str) or not path or not serial:
        return None
    with _SOURCES_LOCK:
        source = _SOURCES.get((path, serial))
        if source is None:
            source = _SOURCES[(path, serial)] = FastFrames(Adb(path, serial), apk)
        return source


def close_all():
    with _SOURCES_LOCK:
        sources = list(_SOURCES.values())
    for source in sources:
        try:
            source.close()
        except Exception as error:  # noqa: BLE001 - interpreter exit: report and go on
            print(f"fast frames cleanup failed: {error}", file=sys.stderr)


import atexit  # noqa: E402

atexit.register(close_all)

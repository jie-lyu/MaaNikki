"""The shell pipe (speed track, lead 77): the device reads of android.target (AndroidTarget._shell: focus, process,
touch) sent through one long-lived ``adb shell`` whose stdin takes the commands, instead of one MaaFramework
post_shell (a new ``adb shell``) per read. A dev switch, off by default: only when this process's environment sets
SHELL_PIPE_ENV (only scripts/android/runner.py does, for its --shell-pipe runs).

Only the transport changes: every read is still its own command, sent when it was sent before, with the same text;
the answer keeps post_shell's meaning, measured on the device on 2026-12-11 (BlueStacks Air): standard output only,
byte for byte (no newline added or removed), and any non-zero exit status is a failed read (None), as is a read that
does not answer within its timeout. A failed read is then counted by AndroidTarget._shell exactly as before (three in a
row: the device is unreachable). The pipe is not resynchronised after a timeout: it is closed, and the next read
starts a new one; if starting fails twice, the pipe is off for the process with one logged line and every read goes
through post_shell again.

Measured 2026-12-11 (30 reads each, medians): post_shell exists 18.6 ms, focus 26.1 ms, touch 20.2 ms, an empty
command 15.4 ms; the pipe 3.4, 11.6, 5.8 and 0.7 ms; the outputs were identical in length and parse.
"""
from __future__ import annotations

import os
import queue
import secrets
import subprocess
import sys
import threading
import time

SHELL_PIPE_ENV = "MAANIKKI_ANDROID_SHELL_PIPE"
STARTS = 2  # pipe starts (the first and one after a failure) before it is off for the process


class ShellPipe:
    def __init__(self, adb_path: str, serial: str, log=None, spawn=None):
        self.adb_path, self.serial = adb_path, serial
        self.log = log or (lambda text: print(text, file=sys.stderr))
        self._spawn = spawn or self._spawn_adb
        self.lock = threading.Lock()
        self.process = None
        self.chunks = None
        self.starts = 0
        self.device_pid = None  # the device-side shell of the current pipe (its own first answer)
        self.ended_pids = []  # device-side shells of pipes this process closed, for close()'s read-back
        self.disabled = None
        self.reads = self.failures = 0

    def _spawn_adb(self):
        extra = {"start_new_session": True} if os.name == "posix" else {}
        # -T: no pty (stdin is a pipe anyway): no CR/LF translation of the output on any host.
        return subprocess.Popen([self.adb_path, "-s", self.serial, "shell", "-T"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **extra)

    def _start(self) -> bool:
        if self.starts >= STARTS:
            self.disabled = "常驻 adb shell 已重启过一次又断开"
            self.log(f"设备读取管道本次运行关闭：{self.disabled}；改用逐条 adb 命令。")
            return False
        self.starts += 1
        try:
            process = self._spawn()
        except OSError as error:
            self.disabled = f"启动失败（{error}）"
            self.log(f"设备读取管道本次运行关闭：{self.disabled}；改用逐条 adb 命令。")
            return False
        chunks = queue.Queue()

        def pump():
            fd = process.stdout.fileno()
            while True:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    data = b""
                chunks.put(data)
                if not data:
                    return
        threading.Thread(target=pump, daemon=True).start()
        self.process, self.chunks = process, chunks
        answer = self._exchange("echo $$", 5000)
        if answer is None or not answer.strip().isdigit():
            self._drop("没有回应")
            return self._start()
        self.device_pid = int(answer.strip())
        return True

    def _drop(self, reason=None):
        """Close the current pipe (its adb client ends; the device-side shell ends with it). ``reason``: logged."""
        process, self.process, self.chunks = self.process, None, None
        if self.device_pid is not None:
            self.ended_pids.append(self.device_pid)
            self.device_pid = None
        if process is None:
            return
        if reason:
            self.log(f"设备读取管道断开：{reason}；下一次读取重新打开（只重开一次），这次读取按失败处理。")
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.terminate()
            process.wait(timeout=2)
        except Exception:  # noqa: BLE001 - a stuck adb client is killed
            try:
                process.kill()
                process.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass

    def run(self, command: str, timeout_ms: int) -> str | None:
        """``command``'s standard output, or None: a non-zero exit status, no answer within ``timeout_ms``, or the
        pipe broken (post_shell's failures). Raises PipeUnavailable when the pipe is off: the caller uses post_shell."""
        with self.lock:
            if self.disabled is not None:
                raise PipeUnavailable(self.disabled)
            if self.process is None or self.process.poll() is not None:
                self._drop()
                if not self._start():
                    raise PipeUnavailable(self.disabled)
            self.reads += 1
            return self._exchange(command, timeout_ms)

    def _exchange(self, command: str, timeout_ms: int) -> str | None:
        """One command on the current pipe, read back to its own random end marker (a per-command token, so no
        output is ever attributed to another command)."""
        token = secrets.token_hex(8)
        begin, tag = f"__mn_{token}_b", f"__mn_{token}_e"
        # A start and an end marker of this command alone: anything before the start is another command's late
        # output (out of step: a failed read, the pipe dropped), so no output is ever attributed to another command.
        # A subshell: an ``exit`` inside the command ends only it; stderr is dropped as post_shell drops it.
        line = f"echo {begin}; ( {command}\n) 2>/dev/null; echo \"{tag}$?\"\n"
        try:
            self.process.stdin.write(line.encode("utf-8"))
            self.process.stdin.flush()
        except OSError:
            self.failures += 1
            self._drop("写入失败")
            return None
        deadline = time.monotonic() + timeout_ms / 1000
        buffer = b""
        marker, opening = tag.encode(), begin.encode() + b"\n"
        started = False
        while True:
            if not started:
                at = buffer.find(opening)
                if at > 0 or (at < 0 and buffer and not opening.startswith(buffer[:len(opening)])):
                    self.failures += 1
                    self._drop("读到了上一条命令迟到的输出")
                    return None
                if at == 0:
                    buffer = buffer[len(opening):]
                    started = True
            at = buffer.find(marker) if started else -1
            if at >= 0:
                end = buffer.find(b"\n", at)
                if end >= 0:
                    status = buffer[at + len(marker):end].strip()
                    if buffer[end + 1:]:  # more than one answer: out of step, never trusted
                        self.failures += 1
                        self._drop("回答多于一条")
                        return None
                    if status != b"0":
                        self.failures += 1
                        return None  # a non-zero exit status: a failed read, as post_shell's
                    return buffer[:at].decode("utf-8", "replace")
            left = deadline - time.monotonic()
            if left <= 0:
                break
            try:
                data = self.chunks.get(timeout=left)
            except queue.Empty:
                break
            if not data:
                self.failures += 1
                self._drop("adb shell 已结束")
                return None
            buffer += data
        self.failures += 1
        self._drop(f"{timeout_ms} ms 内没有回答")  # a late answer would arrive out of step
        return None

    def close(self, verify=True) -> dict:
        """Close the pipe; with ``verify``, read back (through a separate adb command) that no device-side shell of
        this process's pipes is left: {'local': adb client ended, 'device': its shells gone (None: not read)}."""
        with self.lock:
            process = self.process
            self._drop()
            local = process is None or process.poll() is not None
            pids, self.ended_pids = self.ended_pids, []
            if not verify or not pids:
                return {"local": local, "device": None if pids else True}
            try:
                done = subprocess.run([self.adb_path, "-s", self.serial, "shell",
                                       "ps -A -o PID | tr -d ' '"], capture_output=True, timeout=10)
                alive = set(done.stdout.decode("ascii", "replace").split())
                return {"local": local, "device": done.returncode == 0 and not any(str(pid) in alive for pid in pids)}
            except (OSError, subprocess.SubprocessError):
                return {"local": local, "device": None}


class PipeUnavailable(Exception):
    pass


_PIPES: dict = {}
_PIPES_LOCK = threading.Lock()


def switched_on() -> bool:
    """The dev switch (off unless SHELL_PIPE_ENV is exactly "1")."""
    return os.environ.get(SHELL_PIPE_ENV, "").strip() == "1"


def pipe_for(controller):
    """The process's shell pipe for ``controller``'s device, or None when the switch is off (the default) or the
    controller is not an ADB one."""
    if not switched_on():
        return None
    try:
        info = controller.info
    except Exception:  # noqa: BLE001 - no info, no pipe
        return None
    if not isinstance(info, dict) or info.get("type") != "adb":
        return None
    path, serial = info.get("adb_path"), info.get("adb_serial")
    if not isinstance(path, str) or not isinstance(serial, str) or not path or not serial:
        return None
    with _PIPES_LOCK:
        pipe = _PIPES.get((path, serial))
        if pipe is None:
            pipe = _PIPES[(path, serial)] = ShellPipe(path, serial)
        return pipe


def close_all():
    with _PIPES_LOCK:
        pipes = list(_PIPES.values())
    for pipe in pipes:
        try:
            pipe.close(verify=False)  # interpreter exit: no device read; the adb client ends, its shell with it
        except Exception as error:  # noqa: BLE001
            print(f"shell pipe cleanup failed: {error}", file=sys.stderr)


import atexit  # noqa: E402

atexit.register(close_all)

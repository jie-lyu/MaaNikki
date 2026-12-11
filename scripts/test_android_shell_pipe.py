"""The shell pipe (agent/android/shell_pipe.py, speed track) without a device:
python/python.exe -B scripts/test_android_shell_pipe.py.

- post_shell's meaning kept (measured on the device 2026-12-11): stdout only and byte-exact (no newline added or
  removed), a non-zero exit status is a failed read (None), an ``exit`` inside a command ends only that command;
  checked against a real ``sh`` where one exists (not on Windows) and against a scripted fake shell everywhere;
- one command's output is never attributed to another: a random end marker per command, an answer out of step or
  late is a failed read and the pipe is reopened (once; then off with one logged line, post_shell again);
- the pipe is closed on every exit path and the close is read back;
- AndroidTarget._shell: the switch off (default) never builds a pipe; on, the read goes through it; a pipe that is
  off falls back to post_shell; failed reads count toward "device unreachable" exactly as post_shell's do.
The fake shell child prints ASCII only.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import shell_pipe as sp  # noqa: E402

# A scripted stand-in for the device's sh, reading the pipe's two-line requests "( CMD" / ") 2>/dev/null; echo
# "TAG$?"". Commands: "echo $$" -> a pid; "say TEXT"; "nonl TEXT" (no newline); "fail" (status 1); "hang"; "double"
# (an extra stray answer); "quit" (the shell ends).
FAKE_SHELL = r'''
import sys, time
out = sys.stdout
while True:
    first = sys.stdin.readline()
    if not first:
        break
    second = sys.stdin.readline()
    cmd = first[2:].rstrip("\n")
    tag = second.split('echo "', 1)[1].split("$?", 1)[0]
    status = 0
    if cmd == "echo $$":
        out.write("4321\n")
    elif cmd.startswith("say "):
        out.write(cmd[4:] + "\n")
    elif cmd.startswith("nonl "):
        out.write(cmd[5:])
    elif cmd == "fail":
        status = 1
    elif cmd == "hang":
        out.flush(); time.sleep(5)
    elif cmd == "double":
        out.write("x\n" + tag + "0\n")
    elif cmd == "quit":
        out.flush(); sys.exit(0)
    out.write(tag + str(status) + "\n")
    out.flush()
'''


class FakeShellCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        script = Path(self.tmp.name) / "fake_shell.py"
        script.write_text(FAKE_SHELL, encoding="ascii")
        self.spawned = []

        def spawn():
            process = subprocess.Popen([sys.executable, "-I", "-u", str(script)], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.spawned.append(process)
            return process
        self.logs = []
        self.pipe = sp.ShellPipe("adb", "serial", log=self.logs.append, spawn=spawn)
        self.addCleanup(lambda: self.pipe.close(verify=False))


class FakeShellTests(FakeShellCase):
    def test_outputs_exact_and_failures(self):
        self.assertEqual(self.pipe.run("say hello", 3000), "hello\n")
        self.assertEqual(self.pipe.run("nonl abc", 3000), "abc")
        self.assertIsNone(self.pipe.run("fail", 3000))
        self.assertEqual(self.pipe.run("say after", 3000), "after\n")  # a failed status keeps the pipe in step
        self.assertEqual(self.pipe.device_pid, 4321)
        self.assertEqual(len(self.spawned), 1)

    def test_timeout_drops_reopens_once_then_off(self):
        self.assertIsNone(self.pipe.run("hang", 300))
        self.assertEqual(self.spawned[0].poll() is not None, True)  # killed
        self.assertTrue(any("没有回答" in line for line in self.logs))
        self.assertEqual(self.pipe.run("say again", 3000), "again\n")  # a new pipe: the late answer never seen
        self.assertEqual(len(self.spawned), 2)
        self.assertIsNone(self.pipe.run("quit", 3000))  # the shell ended: a failed read
        with self.assertRaises(sp.PipeUnavailable):
            self.pipe.run("say x", 3000)
        self.assertTrue(any("本次运行关闭" in line for line in self.logs))
        self.assertEqual(len(self.spawned), 2)

    def test_answer_out_of_step_is_never_used(self):
        self.assertIsNone(self.pipe.run("double", 3000))
        self.assertTrue(any("多于一条" in line for line in self.logs))
        self.assertEqual(self.pipe.run("say fresh", 3000), "fresh\n")

    def test_close_ends_the_client(self):
        self.pipe.run("say x", 3000)
        process = self.spawned[0]
        with patch.object(sp.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=b"1\n2\n99\n")):
            result = self.pipe.close()
        self.assertEqual(result, {"local": True, "device": True})
        self.assertIsNotNone(process.poll())
        self.pipe.run("say y", 3000)
        with patch.object(sp.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=b"4321\n")):
            self.assertEqual(self.pipe.close(), {"local": True, "device": False})  # its shell still listed


@unittest.skipUnless(shutil.which("sh") and os.name == "posix", "needs a POSIX sh")
class RealShTests(unittest.TestCase):
    """The pipe's wrapping on a real sh: post_shell's meaning (2026-12-11 device measurement)."""

    def setUp(self):
        self.pipe = sp.ShellPipe("adb", "serial", log=lambda text: None,
                                 spawn=lambda: subprocess.Popen(["sh"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                                stderr=subprocess.DEVNULL))
        self.addCleanup(lambda: self.pipe.close(verify=False))

    def test_semantics(self):
        run = lambda cmd: self.pipe.run(cmd, 3000)  # noqa: E731
        self.assertEqual(run("printf abc"), "abc")
        self.assertEqual(run("echo out; echo err >&2"), "out\n")
        self.assertIsNone(run("echo before; exit 3"))
        self.assertIsNone(run("echo x | grep nomatch || exit $?"))
        self.assertEqual(run("true"), "")
        self.assertEqual(run("echo x | grep x || exit $?; echo y"), "x\ny\n")
        self.assertEqual(run("echo '# not a comment end'  # a trailing comment"), "# not a comment end\n")
        self.assertEqual(len([run(f"echo {i}") for i in range(50)]), 50)
        self.assertEqual(run("echo last"), "last\n")


class TargetShellTests(unittest.TestCase):
    def target(self, shell_answers):
        from android.target import AndroidTarget
        from test_android_backend import INFO
        posted = []

        def post_shell(command, timeout):
            posted.append(command)
            answer = shell_answers.get(command)
            return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=answer is not None, get=lambda: answer))
        target = AndroidTarget(INFO, SimpleNamespace(info=INFO, post_shell=post_shell))
        return target, posted

    def setUp(self):
        from android import device
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(device, "_DEVICE_INPUT", device.DeviceInputState(Path(self.tmp.name)))
        patcher.start()
        self.addCleanup(patcher.stop)
        stop = patch("android.target.user_stop", return_value=False)
        stop.start()
        self.addCleanup(stop.stop)

    def test_switch_off_by_default_uses_post_shell(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(sp.SHELL_PIPE_ENV, None)
            target, posted = self.target({"cmd": "ok"})
            with patch.object(sp, "ShellPipe", side_effect=AssertionError("built")):
                self.assertEqual(target._shell("cmd"), "ok")
        self.assertEqual(posted, ["cmd"])

    def test_switch_on_goes_through_the_pipe_and_counts_failures_the_same(self):
        from android.device import DeviceUnreachable
        fake = SimpleNamespace(run=lambda command, timeout_ms: None if command == "bad" else "piped")
        with patch.dict(os.environ, {sp.SHELL_PIPE_ENV: "1"}), patch.object(sp, "pipe_for", return_value=fake):
            target, posted = self.target({})
            self.assertEqual(target._shell("x"), "piped")
            self.assertIsNone(target._shell("bad"))
            self.assertIsNone(target._shell("bad"))
            with self.assertRaises(DeviceUnreachable):  # the third failed read in a row, as with post_shell
                target._shell("bad")
        self.assertEqual(posted, [])

    def test_pipe_off_falls_back_to_post_shell(self):
        def off(command, timeout_ms):
            raise sp.PipeUnavailable("off")
        with patch.object(sp, "pipe_for", return_value=SimpleNamespace(run=off)):
            target, posted = self.target({"cmd": "ok"})
            self.assertEqual(target._shell("cmd"), "ok")
        self.assertEqual(posted, ["cmd"])

    def test_pipe_for_only_with_the_switch_and_an_adb_controller(self):
        controller = SimpleNamespace(info={"type": "adb", "adb_path": "adb", "adb_serial": "s"})
        with patch.dict(os.environ, {sp.SHELL_PIPE_ENV: "0"}):
            self.assertIsNone(sp.pipe_for(controller))
        with patch.dict(os.environ, {sp.SHELL_PIPE_ENV: "1"}), patch.dict(sp._PIPES, clear=True):
            self.assertIsNone(sp.pipe_for(SimpleNamespace(info={"type": "win32"})))
            pipe = sp.pipe_for(controller)
            self.assertIsInstance(pipe, sp.ShellPipe)
            self.assertIs(pipe, sp.pipe_for(controller))
            self.assertIsNone(pipe.process)  # nothing started until the first read


if __name__ == "__main__":
    unittest.main()

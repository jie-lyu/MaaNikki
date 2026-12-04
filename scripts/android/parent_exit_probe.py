"""Risk R4 (docs/android-on-upstream-design.md, appendix A): does the Android agent process exit when its parent, the
MaaFramework client side, dies? python scripts/android/parent_exit_probe.py [--watch SECONDS]

Offline and bounded: no emulator, ADB or device is involved. A small parent process creates MaaFramework's own
AgentClient (IPC), starts agent/main.py with a submitted Adb controller (PI_CONTROLLER) the way the client does, so the
agent takes the Android entry (android.agent_main) and starts its AgentServer, and connects. The parent is then
SIGKILLed (a client crash) and the agent is watched for up to --watch seconds (default 30), then killed if it is still
there. Prints one JSON line (ASCII) with what happened; exit status 0 either way (this is a measurement, not a check).

Upstream's parent-exit watchdog (runtime_threads.start_parent_exit_watchdog) returns at once off Windows, so on macOS
the agent can only end through the AgentServer noticing the lost connection. The agent's data directory and its log
are a temporary directory, removed afterwards (the agent's own stderr tail is printed; it never holds device data).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
ADB_CONTROLLER = {"name": "nikki_android", "type": "Adb", "display_short_side": 720}

PARENT = r"""
import json, os, subprocess, sys, time
from pathlib import Path
root, data = Path(sys.argv[1]), Path(sys.argv[2])
os.environ["MAAFW_BINARY_PATH"] = str(root / "maafw")
from maa.agent_client import AgentClient
from maa.resource import Resource
client = AgentClient()
resource = Resource()
resource.use_cpu()
client.bind(resource)
client.set_timeout(20000)
env = {k: v for k, v in os.environ.items() if k not in ("PI_CONTROLLER", "MAANIKKI_CONFIG_DIR")}
env.update(PI_CONTROLLER=sys.argv[3], MAANIKKI_DATA_DIR=str(data))
log = open(data / "agent.stderr.txt", "wb")
# The agent's output goes to a file, never to a pipe this process holds: a broken pipe would end it for another reason.
agent = subprocess.Popen([sys.executable, "-X", "utf8", str(root / "agent" / "main.py"), client.identifier],
                         cwd=str(root), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
connected = client.connect()
print(json.dumps({"agent_pid": agent.pid, "connected": bool(connected), "alive": bool(client.alive)}), flush=True)
while True:
    time.sleep(1)
"""


def process_state(pid: int) -> str | None:
    """The process's ps state (e.g. "S", "R", "Z"), or None when there is no such process."""
    result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    state = result.stdout.strip()
    return state or None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--watch", type=float, default=30.0, help="seconds to watch the agent after the kill")
    args = parser.parse_args(argv)
    if os.name == "nt":
        print(json.dumps({"error": "POSIX only (SIGKILL, ps)"}))
        return 0
    report = {"host": sys.platform, "watch_s": args.watch}
    with tempfile.TemporaryDirectory(prefix="maanikki-r4-") as data:
        env = {k: v for k, v in os.environ.items() if k not in ("PI_CONTROLLER", "MAANIKKI_DATA_DIR")}
        parent = subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-c", PARENT, str(ROOT), data,
                                   json.dumps(ADB_CONTROLLER)],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env, text=True, encoding="utf-8")
        agent_pid = None
        try:
            line = parent.stdout.readline()
            if not line:
                report["error"] = "the parent ended before the agent connected"
                report["parent_stderr"] = parent.stderr.read()[-2000:]
                return _finish(report, data)
            started = json.loads(line)
            agent_pid = started["agent_pid"]
            report.update(connected=started["connected"], client_alive=started["alive"],
                          agent_state_before=process_state(agent_pid))
            killed_at = time.monotonic()
            os.kill(parent.pid, signal.SIGKILL)
            parent.wait(5)
            exited_after = None
            while time.monotonic() - killed_at < args.watch:
                state = process_state(agent_pid)
                if state is None or state.startswith("Z"):
                    exited_after = round(time.monotonic() - killed_at, 2)
                    break
                time.sleep(0.25)
            report["agent_exited_after_s"] = exited_after
            report["agent_exited"] = exited_after is not None
            if exited_after is None:
                report["agent_state_at_deadline"] = process_state(agent_pid)
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(5)
            if agent_pid is not None and process_state(agent_pid) not in (None,) and \
                    not (process_state(agent_pid) or "").startswith("Z"):
                try:
                    os.kill(agent_pid, signal.SIGKILL)
                    report["agent_killed_by_probe"] = True
                except ProcessLookupError:
                    pass
        return _finish(report, data)


def _finish(report, data) -> int:
    log = Path(data) / "agent.stderr.txt"
    if log.exists():
        report["agent_output_tail"] = log.read_text(encoding="utf-8", errors="replace")[-1500:]
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The probe's tool modules (scripts/android/tool_runtime.py, refactor stage 9) and how probe.py and runner.py reach
them: python/python.exe -B scripts/test_android_tool_runtime.py. No device, no adb; children print ASCII only."""
from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts" / "android"


class ProbeAsScriptTests(unittest.TestCase):
    def test_the_probe_runs_as_an_isolated_script(self):
        # python -I leaves the script's own folder off sys.path; probe.py puts it there before importing its modules.
        child = subprocess.run([sys.executable, "-X", "utf8", "-I", str(TOOLS / "probe.py"), "--help"],
                               capture_output=True, cwd=ROOT, timeout=120)
        self.assertEqual(child.returncode, 0, child.stderr.decode("utf-8", "replace")[-2000:])
        self.assertIn(b"usage:", child.stdout)
        self.assertIn(b"hudtap", child.stdout)


if __name__ == "__main__":
    unittest.main()

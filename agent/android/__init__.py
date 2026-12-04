"""The Android emulator agent: everything an Android run executes in the agent process.

agent/main.py hands the process to ``android.agent_main`` before importing anything else when the submitted
controller is an Adb controller (agent/android_dispatch.py). From then on only this package and the upstream
modules it explicitly allows (scripts/test_android_isolation.py) are loaded; no desktop task, input, window or
overlay module is.

docs/android-on-upstream-design.md describes the design; docs/android-support-plan.md is the working record.
"""

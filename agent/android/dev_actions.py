"""The runner-only Android actions: nikki.android.walk_probe, nikki.android.crystal_route and nikki.android.photo_shot
(registered by android.agent_main; their entries are resource_android/pipeline/android_walk_probe.json,
android_crystal_route.json and android_photo_shot.json, in no interface, overlay, preset or client list). photo_shot
(risk 735, the shutter's device test series) is new on this stack, behind the same two gates.

The old stack ran them through the desktop ``nikki.gameplay`` with ``kind`` android_walk_probe / android_crystal_route,
behind two gates kept here as they were:

1. the old action wrapper's admission (host.android.task_allowed): a dev-only entry runs only when this process's
   environment names it in MAANIKKI_ANDROID_DEV_ENTRIES (only scripts/android/runner.py sets it, for that one run's
   agent), checked against the fixed list DEV_ENTRIES; otherwise 「<entry> 不在当前系统开放：安卓模拟器暂不开放这个任务，
   已跳过。」 and nothing else runs;
2. the old action's binding: the task entry and the parameter's kind must both name this action's flow, otherwise
   「…的任务入口、参数或系统不符，没有执行。」 and nothing else runs (the old third condition, an Android target, always
   holds in this process).

Then exactly the old call: ``walk_probe.run(runtime, options) and not runtime.stopped`` (crystal_route likewise),
with the old nikki.gameplay exception handling (TaskStopped raised on; the listed errors end as 「任务未完成：…」, or
silently after a user stop).
"""
from __future__ import annotations

import os

import cv2
from maa.custom_action import CustomAction

from android.registration import android_action
from android.session import TaskStopped

WALK_PROBE_ACTION = "nikki.android.walk_probe"
CRYSTAL_ROUTE_ACTION = "nikki.android.crystal_route"
WALK_PROBE_ENTRY = "MaaNikki_AndroidWalkProbe"
CRYSTAL_ROUTE_ENTRY = "MaaNikki_AndroidCrystalRoute"
PHOTO_SHOT_ACTION = "nikki.android.photo_shot"
PHOTO_SHOT_ENTRY = "MaaNikki_AndroidPhotoShot"
# Moved from the old stack's agent/host/android/__init__.py (DEV_ENTRIES_ENV, DEV_ENTRIES, dev_entries).
DEV_ENTRIES_ENV = "MAANIKKI_ANDROID_DEV_ENTRIES"
DEV_ENTRIES = frozenset({WALK_PROBE_ENTRY, CRYSTAL_ROUTE_ENTRY, PHOTO_SHOT_ENTRY})
NOT_OPEN = "安卓模拟器暂不开放这个任务，已跳过。"  # the old refusal_reason for an entry in no list


def dev_entries() -> frozenset[str]:
    """The dev-only entries this process may run: those of DEV_ENTRIES named in DEV_ENTRIES_ENV (none by default)."""
    named = {item.strip() for item in os.environ.get(DEV_ENTRIES_ENV, "").split(",")}
    return DEV_ENTRIES & frozenset(named)


def _run_dev(context, argv, entry, kind, label, flow_module) -> bool:
    from android.runtime import AndroidRuntime
    from client_config import parse_custom_param
    runtime = AndroidRuntime(context)
    task_entry = getattr(getattr(argv, "task_detail", None), "entry", None)
    if task_entry not in dev_entries():
        runtime.log(f"{task_entry} 不在当前系统开放：{NOT_OPEN}")
        return False
    try:
        options = parse_custom_param(argv.custom_action_param)
        if not (task_entry == entry and options.get("kind") == kind):
            runtime.log(f"{label}的任务入口、参数或系统不符，没有执行。")
            return False
        from importlib import import_module
        run = import_module(f"android.{flow_module}").run
        return run(runtime, options) and not runtime.stopped
    except TaskStopped:
        raise
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, cv2.error) as error:
        from android.device import android_user_stop
        if android_user_stop():
            return False  # a user stop is no failure
        runtime.log(f"任务未完成：{error}。")
        return False


@android_action(WALK_PROBE_ACTION)
class WalkProbeAction(CustomAction):
    def run(self, context, argv):
        return _run_dev(context, argv, WALK_PROBE_ENTRY, "android_walk_probe", "走路探针", "walk_probe")


@android_action(CRYSTAL_ROUTE_ACTION)
class CrystalRouteAction(CustomAction):
    def run(self, context, argv):
        return _run_dev(context, argv, CRYSTAL_ROUTE_ENTRY, "android_crystal_route", "星海结晶路线", "crystal_route")


@android_action(PHOTO_SHOT_ACTION)
class PhotoShotAction(CustomAction):
    def run(self, context, argv):
        return _run_dev(context, argv, PHOTO_SHOT_ENTRY, "android_photo_shot", "拍照测试", "photo_shot")

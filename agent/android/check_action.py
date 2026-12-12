"""The custom action of the read-only Android check task: nikki.android.check (registered by android.agent_main).

One focus-confirmed frame, classified by the action table (android.check); it reports the screen and what each named
action would tap now, and sends no input. Moved from the old stack's action/gameplay.py ("android_check" kind of
nikki.gameplay), without the desktop gameplay around it: this action runs the check and nothing else, whatever its
parameter says, and never a recovery (which could tap).
"""
from __future__ import annotations

import cv2
from maa.custom_action import CustomAction

from android.registration import android_action
from android.session import TaskStopped

CHECK_ACTION = "nikki.android.check"


@android_action(CHECK_ACTION)
class AndroidCheckAction(CustomAction):
    def run(self, context, argv):
        from android.runtime import AndroidRuntime
        runtime = AndroidRuntime(context)
        try:
            from android.check import check
            return check(runtime)
        except TaskStopped:
            raise
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, cv2.error) as error:
            from android.device import android_user_stop
            if android_user_stop():
                return False  # a user stop is no failure
            runtime.log(f"任务未完成：{error}。")
            return False

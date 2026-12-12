"""The custom actions of the Android game tasks (registered by android.agent_main; the entries are in
resource_android/pipeline/android_entries.json).

The old stack ran these flows through the desktop actions, each forking to its Android module on the Android target:
``nikki.gameplay`` with ``kind`` mailbox (daily.mailbox.Mailbox.run), monthly (daily.gameplay.Gameplay.monthly),
weekly_shop, redeem_codes and dig (Gameplay.dig), and ``nikki.daily_tasks`` with ``mode`` zhaoxi or xinghai. Each
action here calls exactly the function its old kind reached, with the same result (``and not runtime.stopped``) and the
same exception handling as the old action around it (the realm task, new on Android, is handled as the five):

- the five nikki.gameplay kinds: TaskStopped is raised on; OSError, ValueError, KeyError, TypeError, RuntimeError and
  cv2.error end the task as not completed with 「任务未完成：…」, or silently after a user stop (no desktop recovery:
  the Android flows return to the HUD themselves);
- zhaoxi and xinghai (nikki.daily_tasks): no handling of its own; an exception reaches android.registration's
  wrapper, as it reached the old wrapper.

The parameter is not read (the old kinds and modes are fixed by the action's name; the entries carry none).

nikki.android.crystals (「星光结晶（预览）」, page lead 57, the orchestrator's decision 2 of 2026-12-10) is the public
entry of the walking track's crystals flow: exactly ``crystal_route.run(runtime, {"kind": crystal_route.KIND})``, the
call the runner's dev entry MaaNikki_AndroidCrystalRoute makes without a dev option, handled as the five kinds. No dev
option can reach it (the parameter is not read; the dev entry and its gate stay as they are, android.dev_actions).

Before each flow, android.signin.take looks at one fresh frame: the game's daily sign-in screen (the first entry of a
game day) is taken there (orchestrator 2026-12-07); any other frame sends nothing and the flow starts as before.
"""
from __future__ import annotations

import cv2
from maa.custom_action import CustomAction

from android.registration import android_action
from android.session import TaskStopped

MAILBOX_ACTION = "nikki.android.mailbox"
MONTHLY_PASS_ACTION = "nikki.android.monthly_pass"
WEEKLY_FREE_GIFTS_ACTION = "nikki.android.weekly_free_gifts"
REDEEM_CODES_ACTION = "nikki.android.redeem_codes"
ZHAOXI_ACTION = "nikki.android.zhaoxi"
XINGHAI_ACTION = "nikki.android.xinghai"
DIG_ACTION = "nikki.android.dig"
REALM_ACTION = "nikki.android.realm"
CROWN_ACTION = "nikki.android.crown"
EXCHANGE_ACTION = "nikki.android.exchange"
CRYSTALS_ACTION = "nikki.android.crystals"


def _runtime(context):
    from android.runtime import AndroidRuntime
    return AndroidRuntime(context)


def _gameplay(context, flow) -> bool:
    """``flow(runtime) and not runtime.stopped`` with the old nikki.gameplay action's exception handling (Android)."""
    from android import signin
    runtime = _runtime(context)
    try:
        return bool(signin.take(runtime) and flow(runtime)) and not runtime.stopped
    except TaskStopped:
        raise
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, cv2.error) as error:
        from android.device import android_user_stop
        if android_user_stop():
            return False  # a user stop is no failure
        runtime.log(f"任务未完成：{error}。")
        return False


@android_action(MAILBOX_ACTION)
class MailboxAction(CustomAction):
    def run(self, context, argv):
        from android import mailbox
        return _gameplay(context, mailbox.run)


@android_action(MONTHLY_PASS_ACTION)
class MonthlyPassAction(CustomAction):
    def run(self, context, argv):
        from android import monthly
        return _gameplay(context, monthly.run)


@android_action(WEEKLY_FREE_GIFTS_ACTION)
class WeeklyFreeGiftsAction(CustomAction):
    def run(self, context, argv):
        from android import shop
        return _gameplay(context, shop.run)


@android_action(REDEEM_CODES_ACTION)
class RedeemCodesAction(CustomAction):
    def run(self, context, argv):
        from android import redeem
        return _gameplay(context, redeem.run)


@android_action(DIG_ACTION)
class DigAction(CustomAction):
    def run(self, context, argv):
        from android import dig
        return _gameplay(context, dig.run)


@android_action(REALM_ACTION)
class RealmAction(CustomAction):
    def run(self, context, argv):
        from android import realm
        return _gameplay(context, realm.run)


@android_action(CROWN_ACTION)
class CrownAction(CustomAction):
    def run(self, context, argv):
        from android import crown
        return _gameplay(context, crown.run)


@android_action(EXCHANGE_ACTION)
class ExchangeAction(CustomAction):
    def run(self, context, argv):
        from android import exchange
        return _gameplay(context, exchange.run)


def _daily(context, mode) -> bool:
    """The old nikki.daily_tasks action on the Android target: daily.run(runtime, mode) and not runtime.stopped."""
    from android import daily, signin
    runtime = _runtime(context)
    return bool(signin.take(runtime) and daily.run(runtime, mode)) and not runtime.stopped


@android_action(ZHAOXI_ACTION)
class ZhaoxiAction(CustomAction):
    def run(self, context, argv):
        return _daily(context, "zhaoxi")


@android_action(XINGHAI_ACTION)
class XinghaiAction(CustomAction):
    def run(self, context, argv):
        return _daily(context, "xinghai")


def _crystals(runtime) -> bool:
    from android import crystal_route
    return crystal_route.run(runtime, {"kind": crystal_route.KIND})


@android_action(CRYSTALS_ACTION)
class CrystalsAction(CustomAction):
    def run(self, context, argv):
        return _gameplay(context, _crystals)

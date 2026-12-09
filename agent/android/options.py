"""The Android tasks' own options: on/off switches, each an inert node of resource_android/pipeline/android_options.json
(DirectHit, DoNothing, ``enabled: false``, in no node's next) whose ``enabled`` flag the task's option sets
(build/android/interface-overlay.json ``option``). The client's Android slot posts nothing of an override but these
flags (client/src-tauri/src/commands/android_run.rs OPTION_NODES); the runner posts the option's case as resolved from
the synthesised interface.

Every switch is on only when the node's data says ``enabled`` is exactly True: a missing node, data that cannot be read
or any other value is off. The spending switches guard a step that spends or commits something on the game account, so
off is their safe side; REALM_LEVEL_FUMING picks the 幻境 level, and off is the maintainer's default (the list's last
level).
"""
from __future__ import annotations

DIG_REPEAT = "MaaNikki_Android_DigRepeat"  # 美鸭梨挖掘: 再次挖掘 instead of 确认收获 at the harvest choice
REALM_SPEND = "MaaNikki_Android_RealmSpend"  # 幻境: Max and 注入活跃能量 in the 试炼奖励 dialog instead of 取消
# 幻境: the level 「福鸣之井试炼」 instead of the level list's last entry (the default, the maintainer's wish 12-10)
REALM_LEVEL_FUMING = "MaaNikki_Android_RealmLevelFuming"
SWITCHES = (DIG_REPEAT, REALM_SPEND, REALM_LEVEL_FUMING)


def switch_on(rt, node: str) -> bool:
    """Whether the switch ``node`` (one of SWITCHES) is on for this run: its node data's ``enabled`` is exactly True.
    Off whenever it cannot be told."""
    if node not in SWITCHES:
        raise ValueError(f"{node} is no Android option switch")
    try:
        data = rt.context.get_node_data(node)
    except Exception:  # noqa: BLE001 - the framework's own errors: off, the safe side
        return False
    return isinstance(data, dict) and data.get("enabled") is True

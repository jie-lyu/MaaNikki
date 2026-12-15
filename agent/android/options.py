"""The Android tasks' own options: on/off switches, each an inert node of resource_android/pipeline/android_options.json
(DirectHit, DoNothing, ``enabled: false``, in no node's next) whose ``enabled`` flag the task's option sets
(build/android/interface-overlay.json ``option``). The client's Android slot posts nothing of an override but these
flags (client/src-tauri/src/commands/android_run.rs OPTION_NODES); the runner posts the option's case as resolved from
the synthesised interface.

Every switch is on only when the node's data says ``enabled`` is exactly True: a missing node, data that cannot be read
or any other value is off. The spending switches (and the photo switches, which save a photo) guard a step that
spends or commits something on the game account (the like gives a like in the account's name), so off is their safe side; REALM_LEVEL_FUMING picks the 幻境 level,
and off is the maintainer's default (the list's last level).
"""
from __future__ import annotations

DIG_REPEAT = "MaaNikki_Android_DigRepeat"  # 美鸭梨挖掘: 再次挖掘 instead of 确认收获 at the harvest choice
REALM_SPEND = "MaaNikki_Android_RealmSpend"  # 幻境: Max and 注入活跃能量 in the 试炼奖励 dialog instead of 取消
# 幻境: the level 「福鸣之井试炼」 instead of the level list's last entry (the default, the maintainer's wish 12-10)
REALM_LEVEL_FUMING = "MaaNikki_Android_RealmLevelFuming"
# 朝夕心愿 / 星海拾光: today's one photo before the rewards (android.photo; a photo saved to the album, never deleted)
ZHAOXI_PHOTO = "MaaNikki_Android_ZhaoxiPhoto"
XINGHAI_PHOTO = "MaaNikki_Android_XinghaiPhoto"
DAILY_PHOTO = {"zhaoxi": ZHAOXI_PHOTO, "xinghai": XINGHAI_PHOTO}
# 星海拾光: today's one like on 星绘图册's first card before the rewards (android.lookbook; it costs no vote)
XINGHAI_LIKE = "MaaNikki_Android_XinghaiLike"
# 朝夕心愿: one quick challenge of 魔物试炼's 「攀越」 (40 活跃能量) when today's wish list asks for it (android.monster)
ZHAOXI_MONSTER = "MaaNikki_Android_ZhaoxiMonster"
# 朝夕心愿: one portion of 素材激化 (10 活跃能量 + one 纽扣松果 or 小绵菊, product 闪亮泡泡) when today's wish list asks for it
# (android.jihua)
ZHAOXI_JIHUA = "MaaNikki_Android_ZhaoxiJihua"
# 每月五抽兑换: exchange 静谧水滴 for this month's 启示水晶/共鸣水晶 instead of only reporting the cards (android.exchange)
EXCHANGE_SPEND = "MaaNikki_Android_ExchangeSpend"
SWITCHES = (DIG_REPEAT, REALM_SPEND, REALM_LEVEL_FUMING, ZHAOXI_PHOTO, XINGHAI_PHOTO, XINGHAI_LIKE, EXCHANGE_SPEND,
            ZHAOXI_MONSTER, ZHAOXI_JIHUA)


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

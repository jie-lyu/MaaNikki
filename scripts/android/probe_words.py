"""The guarded taps' words and limits as pure data (refactor stage 9, moved verbatim from scripts/android/probe.py,
which re-exports every name as the same object): what hudtap/pagetap/layertap may tap and on which pages, the guard
words and patterns around each target, the places, tolerances, OCR regions and status names they use. Constants only:
no function, no class, and no import but re. TOUCH_MARKER is in probe_taps.py (it is a path under the repository root)."""
import re


# hudtap: the HUD taps the agent's exposed-control check covers (actions.duck_exposed, shortcut_exposed); not the
# minimap, which that check does not cover yet (plan risk 158).
HUD_TAP_ACTIONS = ("menu", "shop", "monthly", "calendar", "dress", "camera")
# pagetap --text never OCRs the bottom-left corner of the 720p frame, where the HUD shows the game UID.
UID_CORNER_X, UID_CORNER_Y = 260, 660  # the corner: x < 260 and y > 660
# pagetap --text taps only these labels, each only on the pages (by title) where the Android task code already taps it
# as read-only navigation, by an OCR node expecting exactly that text. No claim, buy or exchange word is among them.
SURVEY_LABELS = {
    "朝夕心愿": ("奇想日历", "每日灵感"),  # daily.CARD_NODES (the card on 奇想日历), daily.TAB_NODES (the 每日灵感 tab)
    "星海拾光": ("奇想日历", "每日灵感"),  # the same nodes for the other card and tab
    "旅行秘宝": ("奇迹之旅",),  # monthly.TAB_NODES
    "旅行任务": ("奇迹之旅",),  # monthly.TAB_NODES
    "甄选礼包": ("商城",),  # shop.GIFTS_TAB (the left list entry)
    # The monthly exchange's way in (page track lead 52; shop.RESONANCE_TAB): the left column's 「共鸣商店」 under the
    # orchestrator's narrow exception to the 共鸣 danger word (pages.resonance_shop_row; resonance_check below).
    "共鸣商店": ("商城",),
    # The 共鸣商店 page's survey (lead 52; upstream MaaNikki_Shop_QuietTab): the 静谧水滴兑换 tab, only with 共鸣商店
    # selected (exchange_check); 澎湃浪花兑换 (another currency) is never a label, and a row holding 澎湃 near it refuses.
    # No card is a probe label: a card is opened only by the task, on 静谧水滴兑换 positively selected (exchange.py).
    "静谧水滴兑换": ("商城",),
    # The realm survey (page track, lead 18; no task code taps these yet): the way to a 祝福闪光幻境 level's quick
    # challenge dialog, never past it. Each is checked by realm_check as well.
    "幻境挑战": ("奇想日历",),  # the calendar's realm card (upstream ui.realm: RealmPageReady from the calendar)
    "祝福闪光幻境": ("幻境挑战",),  # upstream MaaNikki_Bless_Entrance
    "福鸣之井": ("祝福闪光幻境",),  # upstream MaaNikki_Bless_Level (BlessTarget's default, Well)
    "困难": ("祝福闪光幻境",),  # upstream MaaNikki_Bless_Difficulty
    # Another difficulty tab (page track, lead 25, for plan risk 314: frames of 困难 not selected, then selected).
    # 简单/普通/困难 sit at [724|878|1032,347] on the saved page frames; a tab tap changes the selection only.
    "普通": ("祝福闪光幻境",),
    "快速挑战": ("祝福闪光幻境", "魔物试炼幻境"),  # upstream MaaNikki_Bless_Quick: opens the dialog whose 确认 spends (never tapped)
    # The 魔物试炼 survey (page track lead 65, 2026-12-10; read-only): the realm page's list entry (upstream
    # MaaNikki_Monster_Entrance, 「魔物试炼幻境」 in the left list, roi [70,210,250,140] on PC), only on 幻境挑战; the page
    # it opens is read and left by its back arrow, no level or button on it is a label.
    "魔物试炼幻境": ("幻境挑战",),
    # The 魔物试炼 step (page track lead 76, 2026-12-11; the orchestrator 16:4x): upstream's default level row (MonsterTarget
    # Climb, MaaNikki_Monster_Level 「攀越」; selecting only) and the page's 快速挑战 (opens the quantity box, never its 确认).
    "挑战幻象贪婪囚鸟·攀越": ("魔物试炼幻境",),
    # The 素材激化 survey (page track lead 79, 2026-12-11; upstream MaaNikki_Jihua_Entrance): the realm page's list entry,
    # only on 幻境挑战; the page it opens is read and left by its back arrow.
    "素材激化幻境": ("幻境挑战",),
    # Its 「前往」 (risk 717): only on the page titled exactly 素材激化幻境, only the button at its place
    # (pages.jihua_go_row), then realm_check (no other danger row near it).
    "前往": ("素材激化幻境",),
    # The 乐园构想 survey (page track, lead 20; no task code taps it yet): the entry at the 奇迹之旅 page's bottom left,
    # inside the corner pagetap --text otherwise never reads (paradise_label).
    "乐园构想": ("奇迹之旅",),  # upstream MaaNikki_Monthly_ToParadise
    # The 乐园构想 page's 乐园纪事 tab (page track, lead 25; upstream MaaNikki_Monthly_ParadiseTaskTab), left column
    # [24,291,85,28] on the saved frames, where upstream's claims live. The page opens on 构想契约, a paid offer
    # (「立即获得」 at ~[201,437], a price): the tab is checked like the realm labels (DANGER_CHECKED), so a REALM_DANGER
    # row (立即, 购买, 领取, ...) within the margin refuses.
    "乐园纪事": ("乐园构想",),
    # The 巅峰赛 survey (page track, lead 43; upstream agent/daily/crown.py open_crown, open_summit, rewards): the way
    # from the 美鸭梨 menu to the 赛事嘉奖 list, reading only. The menu entry (upstream MaaNikki_Crown_Open; 「奇迹之冠」
    # at ~[461,349,85,22] on the saved menu frames) only on the menu titled exactly 美鸭梨; the others only on a page
    # whose title starts with 奇迹之冠 (those pages were never seen on the phone: upstream reads 「奇迹之冠搭配赛」 and
    # 「奇迹之冠巅峰赛」 as their titles). Each is checked by crown_check (realm_check, and no 速报 anywhere: the survey
    # stops at the 巅峰赛速报 layer); 开始挑战, 晶石兑换, 领取奖励 near any of them refuse (REALM_DANGER).
    "奇迹之冠": ("美鸭梨",),
    # The 星绘图册 survey (page track lead 53; upstream MaaNikki_Xinghai_OpenLookbook, 「星绘图册」 in the menu's first
    # row at ~[480,190,50,22] on the 12-10 06:40 menu frame): the menu entry only on the menu titled exactly 美鸭梨.
    "星绘图册": ("美鸭梨",),
    "奇迹之冠搭配赛": ("奇迹之冠",),  # upstream MaaNikki_Crown_MatchOpen (tapped above the label: crown_aim)
    "巅峰赛": ("奇迹之冠",),  # upstream MaaNikki_Crown_SummitTab (a template on PC; the phone's tab text assumed)
    "赛事嘉奖": ("奇迹之冠",),  # upstream ButtonMiraCrownAward (an icon on PC; its caption assumed)
}
# 乐园构想 sits in the bottom-left corner pagetap --text otherwise never reads. The game 3.0 奇迹之旅 page (12-01 frames)
# shows 「⇌ 乐园构想」 at ~[61,637,109,36], a season timer right of it (x >= 254) and the UID row below it (boxes from
# y 699). It is read by itself (paradise_label), only on the page titled exactly 奇迹之旅, in PARADISE_READ: above the
# UID row (never read: the read stops at y 690) and left of the timer. Every text OCR reads there, the raw reads below
# the hit threshold included, must be that one label, read once, inside PARADISE_PLACE (upstream's roi for the entry);
# anything else read there (UID-like digits, another label, a fragment) refuses, except the ⇌ icon left of the label:
# OCR reads it as one or two characters (digits on the saved frames, boxes x 8-82, y 644-685), accepted only as at most
# PARADISE_ICON_CHARS characters wholly inside PARADISE_ICON. On the 21 saved 3.0 奇迹之旅 page frames the read holds the
# label and that icon read and nothing else. The texts are compared in memory and never recorded (only the box and
# fixed reasons are).
PARADISE_LABEL, PARADISE_PAGE = "乐园构想", "奇迹之旅"
PARADISE_READ = [0, 615, 250, 75]
PARADISE_PLACE = [0, 630, 260, 60]
PARADISE_ICON, PARADISE_ICON_CHARS = [0, 636, 86, 54], 2
# The labels above are tapped only on the page whose whole title is the one named (pages.is_exactly), and checked by
# realm_check on both tap frames against every text row read on the whole frame (frame_rows: all rows, whitespace
# removed, matched here in Python, never through an OCR expected that could drop a merged or spaced row): a row
# within pages.FORBIDDEN_MARGIN of the target that holds a REALM_DANGER word and is not exactly the target's own label
# in its own place (own_row) refuses, as a guard. REALM_DANGER: what starts or commits something on a realm page (挑战
# anywhere: 开始挑战, a merged 「快速挑战 挑战」; a confirmation, a purchase or exchange, a spend, a sweep, 前往), and what an
# energy-shortage answer to 快速挑战 may offer instead of the count dialog (upstream confirm_unavailable reads
# 「(活跃)?能量(不足|不够)|体力(不足|不够)」; a restore with an item or a currency: 补充, 恢复, 钻石, 水晶, 花露, 使用, 获取, 开通).
# The same list guards --realm-cancel's 取消.
REALM_LABELS = frozenset({"幻境挑战", "祝福闪光幻境", "福鸣之井", "困难", "普通", "快速挑战", "魔物试炼幻境",
                          "挑战幻象贪婪囚鸟·攀越", "素材激化幻境", "前往"})
PARADISE_TAB = "乐园纪事"
# The 巅峰赛 survey's labels (SURVEY_LABELS above): the menu entry on the page titled exactly 美鸭梨, the rest on a
# page whose title starts with 奇迹之冠 (CROWN_PREFIXED), each checked by crown_check on both frames.
CROWN_MENU = "奇迹之冠"
CROWN_PREFIXED = frozenset({"奇迹之冠搭配赛", "巅峰赛", "赛事嘉奖"})
CROWN_LABELS = CROWN_PREFIXED | {CROWN_MENU}
# Upstream taps the 搭配赛 arena above its label (MatchOpen's target (240,300) over the label's roi [180,380,340,100]:
# "the label identifies the mode; the arena above it receives the click"): the tap goes CROWN_MATCH_RISE px above
# the label's top at its centre, guarded around the label and the point together.
CROWN_MATCH, CROWN_MATCH_RISE = "奇迹之冠搭配赛", 90
# A 速报 row anywhere (the 巅峰赛速报 layer, upstream MaaNikki_Crown_ReportTitle) refuses every crown label.
CROWN_REPORT = re.compile("速报")
CROWN_SUMMIT_TAB = "MaaNikki_Android_CrownSummitTab"  # pagetap --node: the 巅峰赛 icon tab (SURVEY_NODES)
CROWN_AWARD_ICON = "MaaNikki_Android_CrownAwardIcon"  # pagetap --node: the 赛事嘉奖 gift icon (SURVEY_NODES)
CROWN_AWARD_CAPTION, CROWN_CAPTION_BELOW = "赛事嘉奖", 30  # the caption's top within this many px under the icon
# Labels tapped only on the page titled exactly so (CROWN_PREFIXED: whose title starts so) and checked by
# realm_check (crown labels: crown_check) on both frames.
DANGER_CHECKED = REALM_LABELS | {PARADISE_TAB} | CROWN_LABELS
# 「共鸣商店」 (2026-12-10, the orchestrator's narrow exception): only on the page titled exactly 商城, only with its box
# wholly in the left column's rail (x 0-pages.RESONANCE_SHOP_RIGHT) and inside shop.TAB_TAP_ZONE, and the shared
# forbidden-word check lets through only the label's own row (pages.resonance_shop_row); any other row holding 共鸣 (or
# any other forbidden word) within the margin still refuses.
RESONANCE_LABEL = "共鸣商店"
# The 共鸣商店 page's survey labels: on the page titled exactly 商城 with 共鸣商店 selected in the left column
# (shop.tab_state), the label's box where upstream reads it (EXCHANGE_PLACES, with slack), no reward layer, no dialog
# button on the frame, and as the guard no row holding 澎湃 (the other currency's tab or price) within
# EXCHANGE_SURGE_CLEAR px of the label's box (the shared forbidden words: the usual margin).
EXCHANGE_LABELS = {"静谧水滴兑换": [125, 75, 175, 225]}
EXCHANGE_SURGE = re.compile("澎湃")
EXCHANGE_SURGE_CLEAR = 12
REALM_DANGER = re.compile("挑战|确认|确定|注入|购买|兑换|消耗|扫荡|前往|领取|充值|立即|补充|恢复|钻石|水晶|花露|使用|获取|开通|不足|不够")
REALM_GUARD = "REALM_DANGER"
# A row that holds a REALM_DANGER word but is no control: the 活跃能量 refill timer the game 3.0 calendar shows right
# above its realm card (「10:49:12后全部恢复」, 2026-12-01 frames), matched as the whole row only.
REALM_INERT = re.compile(r"^\d{1,2}:\d{2}:\d{2}后全部恢复$")
# 快速挑战's own cost label (the maintainer, 2026-12-05 21:45, 「允许点」: one tap to see the dialog behind 快速挑战): on
# device slot 1 the 祝福闪光幻境 page read 「收取奖励消耗：40」 at [805,603,196,27], above and right of 快速挑战 at
# [706,648,129,34], and realm_check refused the label for it (消耗). For that label only, one row that is exactly the
# fixed text and digits, every observed box of it at that place relative to the label's box (REALM_COST_OFFSET, within
# REALM_COST_SLACK px, its size within REALM_COST_SIZE_SLACK), is not taken as a danger; a second such row, the text
# with anything else in it, split from its digits, or elsewhere still refuses, as does every other danger row.
REALM_COST_LABEL = "快速挑战"
REALM_COST = re.compile(r"^收取奖励消耗[：:]\d{1,3}$")
REALM_COST_OFFSET = (99, -45)  # the cost row's top-left minus the label's, device slot 1
REALM_COST_SIZE = (196, 27)
REALM_COST_SLACK, REALM_COST_SIZE_SLACK = 12, (40, 10)
# layertap --realm-cancel: the quick challenge dialog's 取消 (upstream MaaNikki_Bless_Cancel, left of 确认 on PC; on
# the phone the dialog is 「试炼奖励」, below). A page label is never tapped while a dialog button is read
# (realm_check: a dialog is open; DIALOG_BUTTON).
REALM_CONFIRM_CLEAR = 100
DIALOG_BUTTON = re.compile("^(取消|确认|确定)$")
# The dialog behind 快速挑战 as device slot 2 showed it (2026-12-06 00:32, three frames, game 3.0.1): titled
# 「试炼奖励」, the line 「注入活跃能量换取试炼奖励」 under it, 「换取次数」 with a |< - 1 + >| stepper, the cost line
# 「消耗40活跃能量，领取奖励1次」, then 「取消」 at the lower left and the commit button 「注入活跃能量」 (a 「2倍」 badge
# above its right end) on one row; the 祝福闪光幻境 page beneath, dimmed, still reads. The commit button is not 确认.
# --realm-cancel takes it only when it identifies itself (orchestrator, 12-06 after the first attempt): each TRIAL_ROWS text read exactly
# once, every box of it within TRIAL_TOLERANCE of its place; no other row anywhere holding a dialog's title or button
# wording (TRIAL_OTHER: a second dialog or button row); the tap point (取消's centre) at least REALM_CONFIRM_CLEAR from
# the commit button's every box and from any 「N倍」 badge; the buttons on one row. The quit dialog counts only by its
# own title here (foreign_layer's quit_by_title): its 取消 node alone matched this dialog's 取消 and refused the first
# attempt. The guard around 取消 ignores the cost line only as exactly TRIAL_COST at its place (33 px above 取消), and only when no second
# line reads as TRIAL_COST (Codex p8-unit1-r1, 7).
TRIAL_TITLE, TRIAL_LINE, TRIAL_CANCEL, TRIAL_COMMIT = "试炼奖励", "注入活跃能量换取试炼奖励", "取消", "注入活跃能量"
TRIAL_ROWS = {TRIAL_TITLE: (581, 163, 116, 35), TRIAL_LINE: (482, 225, 304, 28), TRIAL_CANCEL: (446, 483, 72, 41),
              TRIAL_COMMIT: (697, 483, 188, 37)}
TRIAL_TOLERANCE = 24
TRIAL_OTHER = re.compile("取消|确认|确定|注入|试炼奖励|提示|退出")
TRIAL_BADGE = re.compile(r"^\d+倍$")
TRIAL_COST = re.compile(r"^消耗\d{1,3}活跃能量[，,]领取奖励\d{1,2}次$")
TRIAL_COST_PLACE = (496, 422, 293, 28)
# Pages a modal may be read over (foreign_layer's ``over``): the dig choice over the dig page, the quick challenge
# dialog over the 祝福闪光幻境 page; each only with that exact title (pages.is_exactly), never another page.
DIG_PAGE_TITLE, BLESS_PAGE_TITLE = "美鸭梨挖掘", "祝福闪光幻境"
MONSTER_PAGE_TITLE = "魔物试炼幻境"
# pagetap --node taps only these recognition nodes, each only on the screen named here, as the task code taps it
# (pages.tap_on_page with exact=True: the page whose whole title is this one, whitespace aside; for the nodes in
# SURVEY_MODALS, kind="modal": the recognised modal of that name), with the task's own check on both frames
# (survey_check). Never the 兑换码 field, its clear X or the modal's 使用; nothing on the dig page but its back arrow.
SURVEY_NODES = {
    "MaaNikki_Android_MenuMail": "美鸭梨",  # mailbox.MENU_MAIL: the mail entry of the 美鸭梨 menu (a template)
    "MaaNikki_Android_MenuSettings": "美鸭梨",  # redeem.MENU_SETTINGS: the gear on the menu's bottom bar
    "MaaNikki_Android_SettingsOtherTab": "设置",  # redeem.OTHER_TAB: only while 设置 shows 图像 (redeem.image_view)
    "MaaNikki_Android_RedeemRowUse": "设置",  # redeem.ROW_USE: only on 其他 with the 兑换码 row whole (redeem.row_use)
    "MaaNikki_Android_ModalClose": "兑换奖励",  # actions.MODAL_CLOSE on the 兑换奖励 modal, no banner (redeem.quiet)
    "MaaNikki_Android_MenuDig": "美鸭梨",  # dig.MENU_DIG (page 1 only): dig's words clear, no reward layer (dig.guarded)
    "MaaNikki_Android_DigHarvestAll": "美鸭梨挖掘",  # the dig page's 一键收获 button: harvest_check (survey only)
    # The 巅峰赛 tab (crown.SUMMIT_TAB): an icon tab in the 搭配赛 page's left column (12-08 19:16: the crown at
    # [29,444,60,60], no caption; upstream's ButtonMiraCrownRank template at 1.2x matched 0.93), on the page titled
    # exactly 奇迹之冠; crown_check (realm danger words, no 速报 row).
    "MaaNikki_Android_CrownSummitTab": "奇迹之冠",
    # The 巅峰赛 page's 赛事嘉奖 button (12-08 19:18): the gift icon [1187,581,40,40] above its caption 「赛事嘉奖」
    # [1157,632,97,28]; a tap on the caption did nothing. Tapped at the icon's centre (crown_icon_aim), guarded
    # around that point (the 晶石兑换 caption ends 29 px above the icon's box, 49 px above the point) with the caption
    # read right under the icon (crown_icon_check).
    "MaaNikki_Android_CrownAwardIcon": "奇迹之冠",
    # D, the 星绘图册 like (orchestrator 12-10 after the maintainer's 12-09 approval; page track lead 53): the thumb at
    # the top right of the first card of the first screen, only on 星绘图册 as it opens, by like_check.
    "MaaNikki_Android_LookbookLike": "星绘图册",
}
SURVEY_MODALS = frozenset({"MaaNikki_Android_ModalClose"})
# The dig harvest survey (no task code taps these yet): the dig page's 「一键收获」 button (its label, OCR'd 「键收获」
# under the round check icon on the saved frames), and the PC flow's choice modal (Gameplay.dig): its 「确认收获」
# (tapped) and 「再次挖掘」 (never tapped; required on the same frame as the proof it is that modal). They are no
# pipeline nodes: each name stands for SURVEY_OCR_BASE (actions.EXPOSED_TEXT, a generic OCR node) recognised with
# the roi and expected of SURVEY_OCR (survey_recognize), as find_label and the tasks' blank_at_dismiss read text; a
# later product step can lift each entry into a real node of that name.
DIG_HARVEST_ALL = "MaaNikki_Android_DigHarvestAll"
DIG_GATHER_CONFIRM, DIG_AGAIN = "MaaNikki_Android_DigGatherConfirm", "MaaNikki_Android_DigAgain"
DIG_CHOICE_TEXT = "MaaNikki_Android_DigChoiceText"
# The harvest choice as device slot 1 showed it (2026-12-05 21:46-21:55, 11 frames, game 3.0.1): the dialog's title
# 「挖掘产出」 ~[568,165,138,40], 「确认收获」 ~[437,557,132,40], 「再次挖掘」 ~[708,559,132,38]. The dialog identifies itself
# by these (orchestrator 12-05 21:57): the dimmed page beneath it is not read (its title OCRs differently on every
# frame). Each must lie within CHOICE_PLACE_TOLERANCE of its place (every box edge).
CHOICE_TITLE_TEXT = "挖掘产出"
CHOICE_TITLE_BOX = (568, 165, 138, 40)
CHOICE_CONFIRM_BOX = (437, 557, 132, 40)
CHOICE_AGAIN_BOX = (708, 559, 132, 38)
CHOICE_PLACE_TOLERANCE = 24
SURVEY_OCR_BASE = "MaaNikki_Android_ExposedText"  # actions.EXPOSED_TEXT (resource_android/pipeline/android.json)
SURVEY_OCR = {
    DIG_HARVEST_ALL: {"roi": [1120, 590, 160, 120], "expected": "^一?键收获$"},
    DIG_GATHER_CONFIRM: {"roi": [0, 0, 1280, 720], "expected": "^确认收获$"},
    DIG_AGAIN: {"roi": [0, 0, 1280, 720], "expected": "^再次挖掘$"},
    # The choice's own title and any other dialog wording on the whole frame (a second dialog, a second button row).
    DIG_CHOICE_TEXT: {"roi": [0, 0, 1280, 720], "expected": "挖掘产出|确认|取消|确定"},
}
# 一键收获 is tapped on its round icon, not on the label: the label is a caption under the icon (the masked view of
# p7/s4-0104/03-dig), the icon is the button for certain. On both saved frames the label's OCR box ends at x 1249 and
# y 696 (its top and left vary with whether 「一」 is read: [1166,661,83,35], [1166,663,83,33]) and the icon's centre
# is (1197,636), ~33 px in radius: the tap point is that offset from the label box's bottom-right corner.
HARVEST_ICON_FROM_LABEL = (52, 60)  # px left of the label box's right edge, px above its bottom edge
HARVEST_ICON_HALF = 33  # the icon's half size: the guard box is the icon's square joined with the label box
HARVEST_POINT_REGION = (1150, 590, 1245, 700)  # x0, y0, x1, y1 (inclusive): where the tap point must fall
# The choice modal's two buttons are side by side on PC (确认收获 left of 再次挖掘, ~200 px apart).
CHOICE_ROW_DY = 40  # the two buttons' centres differ by less than this vertically
CHOICE_AGAIN_CLEAR = 100  # 再次挖掘's box at least this far from the tap point
# A row read by a word list counts as the target's own label only with every box edge within this of the target's.
OWN_ROW_EDGE = 8
# layertap --reward taps only within this of one of the tasks' dismissal points (dismiss_points), and only where the
# pixels around the point are plain on both frames (patch_plain). Measured (one replay, 2026-12-05) on the 10 saved
# 「恭喜获得」 frames (all over 奇迹之旅: monthly run 1 and the 2.11/3.0 monthly stops; daily.is_reward_layer and
# monthly.is_reward_layer both true, no OCR text within the margin of any of the three points): in the 33x33 patch the
# grey std is at most 10.43 (redeem's point; daily's 8.96, monthly's 7.66) and Canny(60,150) finds 0 edge pixels at
# every point; the undimmed dig page (p7 frames) reads std 11.1/14.6/7.5 and 0 edges there. A drawn icon or button
# gives a std far above and tens of edge pixels (a dust mote of a few px, seen near monthly's point, stays below 8).
DISMISS_POINT_TOLERANCE = 3
PATCH_HALF = 16
PATCH_CANNY = (60, 150)
PATCH_MAX_STD = 16.0
PATCH_MAX_EDGES = 8
# Where the game shows the UID or something as sensitive (1280x720): the HUD's bottom-left corner, the 美鸭梨 menu's
# profile panel, the top-right counter row. A layertap point within pages.FORBIDDEN_MARGIN of one is refused.
UID_REGIONS = ([0, 661, 260, 59], [900, 290, 280, 45], [1150, 15, 110, 35])
# The labels the tasks' own guards get in the records (never the OCR'd line): dig.DIG_WORDS near the target, and the
# shop's price zones over a 商城-like page's back arrow (pages.shop_arrow_clear).
DIG_GUARD, SHOP_GUARD = "dig.DIG_WORDS", "shop.arrow_clear"
# After the tap, as the agent's Runtime._device_touch_released for a tap: this many short device reads.
RELEASE_READS, RELEASE_PAUSE_S = 6, .15
GUARD_UNCHECKED = "检查不了要点的地方附近有没有危险按钮"  # what pages' guards return when their OCR could not run
ATTEMPTS_FILE = "attempts.jsonl"
# Exit statuses: nothing sent; sent but the tap or its lift was not confirmed; sent and its lift confirmed, but the
# after frame is missing.
STATUS_REFUSED, STATUS_UNCONFIRMED, STATUS_NO_AFTER_FRAME = 1, 3, 4
# The longest time from requesting the confirming capture to posting the tap (Device.tap checks it last: after its own
# focus query and the intent log write, right before post_click). Not measured yet: it covers the capture, the
# confirming frame's recognition (the screen reading, the exposed-control check, the full-frame forbidden-word OCR),
# saving that frame, one `dumpsys input` read and the final focus query; each attempt records confirm_to_send_ms so
# the first device session can set it from the real figure.
CONFIRM_DEADLINE_S = 3.0


PROBE_CONTACT = 0  # the contact every guarded tap uses


# D, the 星绘图册 like: the task's own rule (agent/android/lookbook.py): lookbook.view_refusal on each tap frame
# (星绘图册 as it opens, the votes and the first card's count read once, no layer or dialog) with the first card's
# thumb not liked yet (a red thumb is never tapped: that would take the like back), and the node's box on the judged
# glyph within lookbook.NODE_AGREE. The votes and the count must also read the same on both tap frames (PageTap).
LOOKBOOK_LIKE = "MaaNikki_Android_LookbookLike"

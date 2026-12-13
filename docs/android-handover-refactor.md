# 安卓重构线交接（2026-12-12 起，第八十五任开线）

维护者 12-12：「以后中频让 gpt 6.3 astra review 代码架构方面能优化也优化吧 别搞成屎山代码」。依据是 12-12 对 `4dfaf918` 的一次 GPT-6.3-Astra 架构审查（诊断、十个阶段、不能动的安全件、约定、十项小改）。审查原文不在仓库里。各阶段的审查结论和逐任经过在提交说明里（`git log --grep "review round"`）。

**经过（第九十四～一百一十五任，12-12/13）**：第 0–5 阶段、两个叶子、第 7 阶段（`WalkLimits`）、测试变异机制、第 6 阶段的 `walk_diagnostics`（`e2af68dc`）、第 9 阶段探针拆分（`probe.py` 3,734 → 1,088，runner↔probe、replay↔probe 两个环消失）都推了，见阶段表；感知重做的现状见 [`android-handover-perception.md`](android-handover-perception.md)。

**拆环（第一百一十六～一百一十八任，12-13/14）**：`target → session`（叶子 `task_context.py`，核心环 23/104 → 14/45）、`account → move`（进 `walk_contacts`，14/45 → 9/26）、四模块环 `far_bar move name_only_note teleport`（叶子 `name_glyph.py`、`map_places.py`，整个消失）都推了；导入基线 132 → 58。各刀的做法和同一性见阶段表「拆环」各行和提交说明。

**第一百一十九任（12-14 01:5x）**：C1 推了（`319d3ef5`、`4cd1bb52`）：UID 抹除（`scrub`、`uid_shaped`、`UID_LIKE`/`UID_MASK`/`UID_CODE`）逐字进叶子 `uid_scrub.py`，账号记录路径（`KEY_HEX`/`KEY_FORM`/`ACCOUNTS_DIR`/`record_path`）逐字进叶子 `account_paths.py`；核心环 9/26 → 6/13，导入基线 58 → 45。**拆环到此结束**：剩下的环都是定了不拆的安全依赖或小环，见「环：结束时的状态」。
**第一百二十任（12-14 02:2x–03:xx）**：第 8 阶段做完：daily、monthly 的两份 `wait_state` 合成 `page_wait.wait_state`，见下面「第 8 阶段」；下一件由协调者从「剩下的候选」里排。
**第一百二十一任（12-14 03:5x–04:xx）**：大测试文件拆分的第一件：`scripts/test_android_move.py`（6,115 行）按测试类逐字拆成八个 `test_android_move_<主题>.py` 和支持模块 `android_test_support/move_hud.py`，见下面「大测试文件拆分」；协调者排的下一件是 `test_android_teleport.py`（3,078），同样的做法；第一百二十一任没开始（上下文留给交接），从出图做起。

## 规则（每一阶段都一样）

- **只搬不改**：同一个提交里不顺手修行为；看到的怪处记在下面「没动的怪处」，交给协调者。
- **先定性再搬**：搬之前在旧布局上记下每个受影响测试文件的测试 id 和结果，以及代表性模拟走路的完整轨迹（手势记录器的每次调用、假时钟读数）；搬完同样的 id 全过、轨迹逐字节相同。不删、不改名、不放松任何测试；提交说明写每个文件的测试数。
- 审查第 3 节的安全件不改形状：`pages.tap_on_page`/`tap_on_layer`/`swipe_on_page`/`Teleport.send`、`AndroidRuntime._dispatch_touch`/`gesture.perform`、`test_android_isolation.py`、`actions.read_screen`/`pages.nothing_recognised`/`move.first_frame_rule`、`account.Binding`/`claim_records.PendingRecord`/`crystal_route.BellRecord`、`android_run.rs`；`fast_frames.py`、`shell_pipe.py` 不动。只有 `runtime.py`、`gesture.py` 发输入，新帮手不发。
- 注释：搬代码时，带编号的事故经过只有在 `docs/android-support-plan.md` 同一风险号下已有同样叙述时（grep 确认）才可缩成「不变量、单位、证据范围、风险 N」，否则原样保留。
- **基线一条都不许变大**（协调者 12-12 15:2x：两行也不行，不用 `--allow-growth`）。搬代码让某个文件变大时，从这个文件里找一个真正属于 `android_test_support/` 的件一起搬出去（同样核对 id 和结果），不能靠删空行、并语句；实在找不到可搬的，先问协调者。
- **拆测试文件时基线条目改名不算变大**（协调者 12-14）：一个超预算的类整个搬到新文件、行数不变，就在 `budgets_baseline.txt` 里用小脚本直接把这条的路径改成新路径（数字不动），删掉旧文件那条；不用 `--allow-growth`，改完 `check_budgets.py` 不带参数要过；提交说明写明，报告里给出基线 diff 正好是「删一条文件条目 + 几条只改路径的类条目（+ 变小的）」。以后每次拆分都照这条。
- 每个有分量的单元一次 GPT-6.3-Astra 审查（一轮 + 至多一次只看修复的复查），审查只给干净检出（`review-tree`），提示词开头是数据规则原文。重构线风险编号 900 起（目前没用到）。

## 十个阶段

| 阶段 | 内容 | 提交 | 同一性检查 |
| --- | --- | --- | --- |
| 0 | 护栏：大小预算、导入方向两个检查进 CI | `32a72a4c`，修复 `3999b1fc`、`b2fdd284` | 合成树测试（`test_android_arch_checks.py`） |
| 小改 | 审查第 5 节十项 | `506efed0` | 删除前 grep 全仓；全部测试文件过 |
| 1 | 测试基础设施 `scripts/android_test_support/`；测试文件之间不再互相导入（TEST_IMPORT） | `c6c6f335`、`8ec35f4e`、`0bbb25c9`、`afeae9ad`，修复 `3f1740ab`、`29b37fe6` | 25 个文件 1,032 条 id 与结果；FakeIo/HudIo 轨迹；数据目录哨兵实验 |
| 2 | 路线策略 `walk_routes.py`（`move` 再导出） | `34b1399c` | 189 条路线 + 1–8 号路线各表 5,840 行快照；三条走路轨迹 |
| 3 | 共用屏幕测量 `screen_rows.py`、`reward_layer.py`（realm/dig 的私有帮手改公开名，调用方按模块属性读） | `c083ed0f`，修复 `b3881015` | 黄金脚本 2,600 行；60 个文件 2,646 条 id；dig 源码扫描植入变异 |
| 4a | 走路的 HUD 文字 `walk_text.py`（52 个名字，`move` 再导出） | `101633fe`、`cf248be4` | `golden4.py` 129,149 行；五条轨迹；61 个文件 2,656 条 id |
| 叶子 | `FRAME_SIZE`、`Layout`、`DEFAULT_LAYOUT` → `screen_size.py`（只导入 dataclasses；`android`、`gesture` 再导出同一批对象；gesture 只改导入行） | `48cc3d2f`、`bda9277a`（第九十一任） | gesture.py 其余顶层节点 AST 与源码相同；手势测试 ScriptedController 调用轨迹、三条走路轨迹逐字节相同；12 个文件 id 相同；导入基线 134→133 |
| 4b | 接触净空 `walk_contacts.py`（提示列识别、`clear_of`/`controls_clear`/`joystick_travel_px`、HUD 图标读数、UID 行；44 个名字，`move` 再导出） | `34d92d54`、审查记下项 `82bba105`（第九十一任） | `golden4.py` 129,149 行旧新相同（对象地址抹掉）；走路、传送、far_bar 轨迹相同（far_bar 的墙钟抹掉）；63 个文件 2,662 条 id 相同；六个 UID 变异都咬；往 walk_contacts 植入 `io.tap(` 时「走路不点」扫描失败 |
| B2 | 叶子 `hud_layout.py`（`HUD_LABEL_ROW` 自 actions；`UID_PREFIX`/`UID_DIGITS`/`UID_TEXT`/`UID_BOX_*`/`in_slot` 自 account；两边再导出同一批对象）；`LABEL_*`/`label_span`/三个 `*_FORM` 进 walk_text，`in_hearts_slot`/`fragments_clear`/`contacts_clear`/`BLOCK_PX`/`_slots`/`HUD_SLOTS` 进 walk_contacts（move 再导出 14 个名字） | `ff4aae1f`、`f32ec085`、审查记下项 `dc603d89`（第九十二任） | `golden4.py` 129,149 行、新的 `goldenB2.py` 1,490 行（经 actions/account/move/pages：常量、UID 框各边、label_span、心誓槽）旧新相同；走路、传送、far_bar 轨迹相同（墙钟抹掉）；64 个文件 2,665 条 id 相同，新 `test_android_hud_layout.py` 5 条；第六个 UID 变异（`# risk 550`）现在在 walk_contacts 里，仍咬；导入基线 133→132 |
| 5 | 地图几何 `map_geometry.py`（阈值、`Pose`、`WorldMap`、`texture_share`/`agrees`/`blank_at`/`in_zone`/`plan_drag`，32 个名字，teleport 再导出）；先一个非逐字提交：`WorldMap` 不再自己找资源目录，`Teleport.world` 传 `resource=_resource()` | `dbc5ebd7`、`b5851551`（第九十三任） | 新黄金 `goldenC.py` 2,520 行（常量、Pose 边界、掩码分数面 sha256、12 帧 ×3 比例的 locate/locate_near（含边缘位姿）、残差/渲染 sha256、agrees/blank_at/in_zone 边界、plan_drag 1,299 行端点）旧新只差检出路径一行；`golden4` 相同；走路、传送、far_bar 轨迹相同；66 个文件 2,673 条 id 相同；两个改目标的补丁改回 teleport 时各自的测试失败 |
| 6 | 产品与开发分开（`DiagnosticIo` → `walk_diagnostics.py`，`crystal_dev.py`，`run_product`） | 未开始（`walk_diagnostics` 交给第九十五任） | 公开/畸形/开发调用矩阵 |
| 7 | 每次走路的漂浮上限 `WalkLimits`（`walk_limits.py`，LIBRARY 叶子；`crystal_walk` → `goals_for`/`float_plan` 和 `route_resume.walk` → 每个 `Walker`（续走的也是）→ `longest_hold(goal, limits)`；不设上限时按读取时刻的 `move.FLOAT_MAX_HOLD_S`，设了取 `min(上限, 产品值)`；全局再也不写） | `308b1e13`、审查记下项 `7bbe83a2`（第九十四任） | `pin7.py`：真 `Walker` 在模拟器上经 `crystal_walk.run` 走 1–8 号路线全部 64 段漂浮（无上限、2.85/2.5/2.0、上限后再走一次、首次漂浮时抛异常、续走、非法上限、补丁全局）347 个场景 11,637 行旧新逐字节相同；旧代码每条路径都复原全局（没有泄漏）；唯一差别：有上限的漂浮期间全局读到 3.0；66 个文件 2,742 条 id、五条轨迹、golden4 相同；新 `test_android_walk_limits.py` 8 条，10 个植入故障都咬 |
| 变异 | 测试变异机制：`scripts/android_test_support/mutation.py`（`Mutation(函数限定名, 旧表达式/语句, 新的或 None=删掉)`，按 `ast.dump` 匹配，只搜该定义自己的函数体；0 个、多个或不改模块就 `MutationTargetError`，测试报错） | `2aae3629`，修复 `081a3dc1`、`a6c07db7`（第九十四任） | 37 个变异（UID 6、steer_chain 19、steer 12）的突变 AST 与原文替换逐个相同（37/37）；对两种形式跑目标测试，44 个失败结果相同；改名目标时三个套件都报错；换行+注释不再误伤；测试 id 不变，新 `test_android_mutation.py` 9 条 |
| 8 | 页面等待 `page_wait.wait_state()`（只 daily、monthly；LIBRARY，只导入 time） | 身份测试 `926b565e`、第 1 步逐字 `218c1e6a`、审查记下项 `6e788598`、第 2 步合并 `8dab5211`、审查记下项 `3eac1fdb`（第一百二十任） | 新 `test_android_page_wait.py`：81 个脚本化场景（6e788598 的说明写 76，实为 75）经两页真 look/`pages.screen_now`，答案表 + 全记录 sha256（e0070f48 上录）旧新相同；85 个文件 3,040 条 id 相同；daily/monthly/tasks 假件轨迹相同；第 1 步 20 个、第 2 步 28 个植入故障都咬；两轮 GPT 都 0 条必须修 |
| 9 | 探针拆分（`tool_runtime`、`tool_recognizer`、`probe_geometry`/`words`/`layers`/`survey`、`probe_taps`/`window`；去掉 runner/probe、replay/probe 环） | 第 1 部分 `ebd627b9`、`8066b3b6`、`13b2eab9`（112）；第 2 部分 `34e0f97e`、`b484c510`（113）；第 3 部分 `6c077ccd`、`c94480ac`、`0e259d5a`、`dd2380c5`、`1f2689ae`（114）；第 4 部分 `77dbf4c6`、`a7777323`、`1407e3d9`（115） | `pin9.py`：参数树（17 个子命令的帮助原文、默认值）、162 个 `main()` 用例的拒绝类别和控制器调用顺序（假 maa 包、假锁、假时钟）旧新相同；`test_android_probe`/`test_android_replay` 假控制器调用轨迹逐字节相同；全部测试文件 id 相同；改目标的补丁逐个改回会失败；`test_android_probe_split` 钉方向和同一对象 |
| 拆环 2 | `account → move`：`_inside`、长注释、`PING_FORM`/`PING_PLACE`/`BLOCK_REGIONS` 逐字进 `walk_contacts`（move 再导出同一批对象）；account 顶层 `from android.walk_contacts import PING_FORM, PING_PLACE, _inside`、`from android.walk_text import HUD_REGIONS, SCREEN_TEXT, counts_as_text`，四处函数内导入删掉 | `33996696`、审查记下项 `519c9d70`（第一百一十七任） | 新 `goldenA.py`（只经 account 调 `slot_read`/`full_frame_veto`/`read_slot`/`read_uid`，31,035 行）旧新逐字节相同，account 实际读的 `PING_PLACE` 左边挪 1 时旧新都差同样 156 行；82 个文件 3,011 条 id 相同（+3 条新）；golden4、goldenB2、走路三条、传送、steered 轨迹相同（far_bar 抹掉真实时间）；UID 六个变异仍咬 |
| 拆环 3 | 四模块环 `far_bar move name_only_note teleport`：叶子 `name_glyph.py`（`GLYPH_MIN_PX`、`BarGlyph`、整段 sticky 只显示名字规则；状态在 `rt` 上，模块无可变全局）、`map_places.py`（`STARSEA_MAP`、`DOTS`、`squash`、`point_name`、`ARRIVAL_BANNER_ZONE`、`place_names`、`banner_row`）；`QUEST_MIN_DISTANCE_M` 连 12 行注释进 walk_text（挨着它豁免的 `NARRATION_DENY`，词表不动；协调者 12-14 选 A）；move/teleport 再导出同一批对象，far_bar、name_only_note、`move.without_place_banner` 顶层从叶子导入，函数内导入删掉 | `37faf920`、审查记下项 `7ded220f`（第一百一十八任） | 新 `goldenQ.py`（经 far_bar/name_only_note/move/teleport 真调用方，311 行）旧新相同，改值后旧新都差 61 行；82 个文件 3,014 条 id 相同（+10 条新）；golden4/B2/A、走路三条、传送、steered 相同（far_bar 抹掉真实 UTC）；新 `test_android_glyph_places.py` 10 条，14 个植入故障都咬、对照不咬 |
| 拆环 4（C1） | UID 抹除 → 叶子 `uid_scrub.py`（只导入 `re` 和读 UID 共用的 `hud_layout.UID_PREFIX`；以后改抹除规则只改这一个文件）；账号记录路径 → 叶子 `account_paths.py`（`account_key`/`KEY_SALT` 留在 account：键只在那里由 UID 算）；account 再导出九个名字（同一对象）；12 个产品读者（messages、session、runtime、pages、redeem、claim_records、crystal_route、crystal_scan、far_bar、lookbook、name_only_note、route_resume）顶层从叶子导入，函数内导入全删；这些名字上本来没有任何补丁 | `319d3ef5`、审查记下项 `4cd1bb52`（第一百一十九任） | 新 `goldenS.py`（种子语料 11,525 项：0–13 位数字串（0–9 顺序切片，无真 UID）× 标签/分隔符/字母/CJK/全角、多段、None/整数/嵌套；直接调用 + 经 messages.redact/write_message 写出的文件/session 观察和失败现场/runtime.log/input_text/send_text/without_uids/Record.record/7 个 record_path 读者，93,035 行）旧新逐字节相同；12 种削弱（UID_LIKE 界 8–11、裸数字串左锚、UID_CODE 界、整数界、8 个读者绕过）在旧新布局上都让它变且差的行数相同；82 个文件 3,024 条 id 相同；golden4/B2/A/Q、走路三条、传送、steered 相同（far_bar 抹时间）；新 `test_android_uid_scrub.py` 10 条，15 个植入故障都咬、对照不咬；GPT-6.3-Astra 一轮 0 条必须修 |
| 拆环 | `target → session`：叶子 `task_context.py`（`ACTIVE`、`active_session()`，只导入 contextvars，LIBRARY）；session `from android.task_context import ACTIVE as _ACTIVE, active_session`（同一对象），target 顶层导入 `active_session`，函数内导入删掉 | `0d98dd53`、审查记下项 `656e15b3`（第一百一十六任） | 新 `test_android_stop_path.py`：`user_stop`/`android_user_stop` 的答案表（18 个场景）在 `2cc3c4b4` 上同样通过，5 个结构变异都让它失败；81 个文件 3,004 条 id 和结果相同；走路三条、传送、steered 轨迹逐字节相同，far_bar 抹掉真实时间后相同 |
| 测试拆分 1 | `test_android_move.py` → 八个文件 + `android_test_support/move_hud.py`（见「大测试文件拆分」） | `725024ac`、`e95fb90e`、`445f605a`（第一百二十一任） | 403 条 `Class.method` id 和结果旧新相同、其他 2,637 条相同（3,040 → 3,045，+5 条新）；感知线走路轨迹（l98 `trace.py` 跑旧文件 = 合并记录器跑旧文件 = 合并记录器跑八个新文件）逐字节相同；86 个语句各在旧文件里恰好出现一次；结构变异 158 = 158，UID 六个仍咬；`test_android_move_split.py` 9 个植入故障都咬；GPT 一轮 0 条必须修 |
| 10 | 走路规划 `walk_model.py`、`walk_plan.py` | 未开始 | 完整模拟走路（卡住、弱偏航、缩短的期限、边缘跳） |

审查建议做完第 5 阶段停下来评估一次可维护性。维护者 12-12 定了：第 5 阶段之后在干净的底子上重做走路的感知（快帧上的连续定位、起跳前的对准）；所以 4、5 阶段把感知和地图几何放进单向依赖、没有走路状态的模块。

### B2 留下的件（第九十二任查过，原因如下）

1. `joystick_reach`、`_other_controls`、`REACH_STEP`、`REACH_EDGE_PX`、`FRAME_W/H` 留在 move：`_other_controls` 函数内 `from android.minimap import CENTER, RADIUS`，`minimap → paths` 在大环上。要搬先把 `minimap.CENTER/RADIUS` 的来源理清（是不是 `navigation.models` 的 `MINIMAP_CENTER/RADIUS`）；`patch.object(move, "joystick_reach")` 的调用方（Walker、RuntimeIo）都在 move。
2. pips（`ITEM_PIPS`、`PIP_*`、`item_pips`、`pips_mask`、`pips_only`……）留在 move：测试打 `move.item_pips`、`move.PIP_SCORE` 补丁，调用方在 move。要搬就同时把补丁目标改到新模块并证明拦到同一批调用。
3. `actions.HUD_ROW_TEXT` 留在 actions（导入时由再导出的 `HUD_LABEL_ROW` 算出）；`account.Binding`、`_uid_text`、`in_footer`、`read_slot`、`SLOT`、`slot_read` 都没动。

### 第 5 阶段做了什么、留下什么（第九十三任）

- 唯一的非逐字改动（协调者 12-12 20:4x 选的 C，单独一个提交在搬之前）：`android.paths` 在大环上，`map_geometry` 一导入它就进环，所以 `WorldMap.__init__` 的默认资源目录（`_resource()`）留给调用方；全仓只有 `Teleport.world` 靠默认，改成同一时刻传同一个值；两样都不给就 `TypeError`（`test_android_map_geometry.py` 测着）。
- 留在 teleport：`TARGET_ZONE`、`DRAG_MS`、`DRAG_HOLD_MS`、`DRAG_GAIN`、`DRAG_SETTLE_S`、`MAX_DRAGS`、`POSE_TOLERANCE`（流程和发送用的）、`_resource`、柱子的 `pillar_expected`/`pillar_window`（不在审查范围）、整个 `Teleport`（`send`、`located`、`view_of`、`center` 和它决定拖动的闭包）。
- 补丁：`EDGE_COVER`、`LOCATE_MIN` 只有搬走的代码读，测试改打 `android.map_geometry.*`；`test_android_tree` 打的 `android.teleport.blank_at`/`in_zone` 拦的是 `crystal_tree` 函数内从 teleport 的导入（那几条测试用假地图，不经过 `plan_drag`），照旧打 teleport。

## 第 9 阶段：探针拆分（第一百一十二～一百一十五任，已结束）

`scripts/android/probe.py` 是开发工具，产品不依赖它，但它的命令行是契约：每个子命令、选项、默认值、帮助文字、拒绝（消息和退出码）以及对控制器的调用顺序都不能变；守卫命令（hudtap/pagetap/layertap）是开发工具能往维护者真号上发的点击。

**探针的模块**（`1407e3d9` 处）：

| 模块 | 行 | 内容 | 导入（探针自己的模块） |
| --- | --- | --- | --- |
| `probe.py` | 1,088 | 命令行接线、`cmd_*`、`guarded_attempt`/`guarded_tap`（发点击、确认期限）、`InputLog`/`connect`/步骤、`write_image`/`save_frame`、bgcheck 采样 `background_sample`…`_sample_input` 和它们的常量（读 `guarded_attempt`，不能下放） | 下面全部（再导出每个搬走的名字，同一对象）；函数内 runner、replay |
| `probe_taps.py` | 593 | 触摸读数（含 adb 子进程）、抬手确认、SIGTERM 延后、触摸标记 `TOUCH_MARKER` 的生命周期、`HudTap`/`PageTap`/`LayerTap`、乐园构想标签、`find_label`、`parse_roi` | survey、layers、words、geometry、tool_runtime |
| `probe_survey.py` | 522 | 某一页/功能的检查（含它自己的层） | layers、words、geometry、tool_runtime |
| `probe_layers.py` | 507 | 每页共用的：读行、层和守卫帮手、UID 角 | words、geometry、tool_runtime |
| `probe_window.py` | 166 | HUD 状态、Mac 窗口列表（只读，不发输入）、帧差 | tool_recognizer |
| `tool_recognizer.py` | 447 | 识别器（CPU 推理开关在这里）、帧控制器、`destroy_native` | tool_runtime |
| `tool_runtime.py` | 301 | 常量、错误类、`Device`（设备管道） | 无 |
| `probe_words.py` | 276 | 守卫词表，只有常量 | 无（只导入 `re`） |
| `probe_geometry.py` | 45 | 纯几何 | 无（只导入 `math`） |

**方向规则**：只往下导入，函数内不导入探针模块，下层不导入上层和 `probe`；`replay.py` 只导入 `tool_recognizer`/`tool_runtime`，`runner.py` 只导入 `tool_runtime`。`probe` 再导出每个搬走的名字（同一对象）；`test_android_probe_split.py` 钉着（每条规则有植入故障证明能失败）。新检查放哪：每页共用的进 layers，某一页/功能的进 survey，发点击的部件进 taps。
**整个阶段的数**：`probe.py` 3,734 → 1,088（第 1 部分 3,453，第 2 部分 3,029，第 3 部分 1,786，第 4 部分 4a 1,636、4b 1,088）；大小基线 82 条不变（只降了 `probe.py` 一条，新文件都在预算内，没有新条目），导入基线 132 不变（`check_imports` 只看 `agent/android/`）；环：runner↔probe（第 1 部分）、replay↔probe（第 2 部分）两个环消失，之后没有新环；`guarded_attempt` 146、`build_parser` 159 两条函数基线留在 probe。
**各部分**（细节在提交说明里，`git log --grep "probe split\|stage 9"`）：第 1 部分 `ebd627b9`、`8066b3b6`、`13b2eab9`：`tool_runtime.py`（21 个名字），probe 顶部把自己的目录放进 `sys.path`（`-I` 下）。第 2 部分 `34e0f97e`、`b484c510`：`tool_recognizer.py`（13 个名字），replay 改导入它，`check_cpu_inference` 认新模块。第 3 部分 `6c077ccd`、`c94480ac`、`0e259d5a`、`dd2380c5`、`1f2689ae`：geometry → words → layers/survey 三步单向切（照最初建议切会出环）。第 4 部分 4a `77dbf4c6`（`probe_window`，11 个名字）、4b `a7777323`（`probe_taps`，24 个名字）、审查记下项 `1407e3d9`（第一百一十五任；GPT 一轮 0 条必须修，只改了三个模块说明）。
**第 4 部分的补丁改目标**（`test_android_probe.py` 原地替换，仍 2,636 行）：`RELEASE_PAUSE_S`、`TOUCH_MARKER`、`PARADISE_READ/PLACE/ICON`、`adb_touch_reading` ×3 改打 `probe_taps`；假控制器的 `marker_at_click` 改读 `probe_taps.TOUCH_MARKER`；冻结墙钟 `dt` 在 probe 上照旧（`InputLog`、`guarded_attempt`），同一行再打 `probe_taps.dt`（`_marker_text`），并由 `test_android_probe_split` 的一条新测试钉住（标记里的时间来自 `probe_taps.dt`）。逐个改回旧目标（/tmp 检出里，拒绝 subprocess 的包装下）：`TOUCH_MARKER` 63 条失败，619 行、`PARADISE_READ`、`PARADISE_PLACE`、`adb_touch_reading`（2560、2585）各 1 条；`RELEASE_PAUSE_S`（只是变慢，4.9 → 11.4 s）、`PARADISE_ICON`、2594 行的 `adb_touch_reading` 不咬——旧布局上把它们换成空补丁测试也照过，本来就不承重；另用 `dis` 证明三个读者从 `probe_taps` 的全局读这些名字，运行时拦得到。 不动的：`hud_state`、`mac_window_state`、`background_sample`、`require_free_before_connecting`、`save_frame`、`guarded_*`、`connect`、`device_lock`、`_runner_module`、`Recognizer`、`frame_controller`、`CONFIRM_DEADLINE_S`（读者都在 probe）。
**同一性**（第 4 部分，旧 = `eb67b41e`）：`pin9` 2,141 行旧新逐字节相同（守卫命令的拒绝类别和控制器调用顺序都在里面）；`test_android_probe`（4,689 行）、`replay`（527 行）的假件调用轨迹逐字节相同（改目标的测试也相同）；81 个文件 3,000 条 id 和结果相同，加新测试 4 条共 3,004；`test_android_probe_split` 10 → 14 条，植入 10 个故障各让它失败（taps 函数内导入 probe、window 导入 taps、layers 导入 window、words 导入 taps（导入时就成环）、replay 导入 taps、probe 重定义 `find_label`、probe 把 `HUD_CHECK` 绑成副本、taps 复制词表常量、标记时间不走 taps 的钟、taps 导入 probe），对照（多导入一个允许的名字）不失败。离线跑不了、只靠逐字搬 + 参数树 + 现有测试的：bgcheck（发点击、读真窗口列表）、守卫命令过了 adb 读数之后的真帧判断、`reco`/`screen`/`fix`/`reco-all`（真 MaaFW）。
**第 9 阶段学到的**：① 同一性在模块边界之外造假件（`sys.modules` 里的假 `maa`/`runner`、假时钟、拒绝 subprocess），不打被搬代码内部的补丁，搬到哪里都拦得到；② `patch.object(模块, 名字)` 只拦从这个模块全局读名字的调用方——调用方跟着搬就改目标，并逐个改回旧目标证明会失败；不咬的（只读、不断言的）要么写新测试让它咬，要么写明不承重；③ 测试里直接读 `probe.X` 的地方（假控制器读标记）也算补丁的读者；④ 改回旧目标可能让真代码碰设备（`adb_touch_reading`）：证明在 /tmp 检出里、拒绝 subprocess 的包装下跑；⑤ 先用干跑（`mv.py`/`dep3.py`）列出每个名字读谁、谁读它，逆方向的读要么把帮手逐字下放，要么把函数留在上层，绝不函数内导入；⑥ 基线里的测试文件一行不能加：新测试放进不在基线的文件（`test_android_probe_split.py`）；⑦ 常量模块的证明用 `PYTHONHASHSEED=0` 且不用 `-I`（`-I` 忽略它）。

## 第 5 阶段后的评估（第九十三任，12-12）

- 行数（轨道起点 `a8f77714` → 现在）：`move.py` 4,646 → 4,026；`teleport.py` 2,000 → 1,706；`realm.py` 1,519 → 1,428；`dig.py` 1,423 → 1,407；`scripts/android/probe.py` 3,734 → 3,734（没动）；`agent/android/` 55 → 64 个模块、33,851 → 34,093 行（总量没少，是分开了）。
- 最大的函数 `move.Walker._walk` 308 行、最大的类 `move.Walker` 1,335 行（48 个方法、47 个属性）——起点也是这两个数，五个阶段一行没碰；其后 `AndroidRuntime` 1,007、`Teleport` 888、`crystal_scan.Scan` 804；函数 `runtime._dispatch_touch` 192、`probe.build_parser` 159、`crystal_scan.choose` 159。
- 基线：大小 83 → 82 条，导入 156 → 132 条。
- 剩下的环（检查自己的图，`tools/cycles.py`）：① 23 个模块的核心环（`__init__ account actions claim_records device far_bar gesture mailbox messages minimap move name_only_note pages paths redeem redeem_source registration runtime session shop target teleport walk_hud`），104 条边，没有一条边单独拆得开；最大的一刀是 `target → session`（剩 14 个模块、49 条环边），其次 `device → target`、`account → move`、`pages → shop`（各剩 18 个）；贪心拆完要 12 条边。② 页面任务 8 个（`daily dig jihua lookbook monster photo realm wish_scan`，18 条）：`realm → daily`（`sent_on_earlier_day`）一刀剩 6 个，枢纽是 `daily`（它到 jihua/lookbook/monster/photo/wish_scan 每条都在环上）。③ 星海 5 个（`crystal_route crystal_scan crystal_tree crystal_walk teleport_look`，8 条）：`teleport_look → crystal_route` 一刀剩 3 个。
- `Walker` 里感知和状态的纠缠（重做感知的输入）：感知调用直接写走路状态——`_first_look` 写第一帧的文字基线 `_bar_distance/_blocks/_lines/_name_only/_regions/_last_distance`，`_look` 写 `_air`（原地改）、`_after_misread`、`_last_distance`，`_silent_again` 写 `_silent`、追加 `silent_passes`，`_text_recapture` 追加 `_recaptures`，`_fix_on` 写 `_fixed`、`_yaws`，`_first_fix`/`_accept` 写 `_anchor` 和 `position`；反过来读手势侧写的 `_lift_at`（落地等待、定位窗口从它算）、`_anchor`（上次输入后第一次定位）、`_last_step`（`_refix`）、`leash`。手势侧（`_walk`、`_float`、`_point_action`、`_camera_align`）也写 `_anchor`、`_lift_at`、`_recaptures`。共享的就是 `_anchor`、`_lift_at`、`position`：连续定位要把它们收成一个位置跟踪对象（输入：帧、抬手时刻；输出：位置、置信），`_walk` 只读它。
- 建议。**重做之前做**：第 7 阶段 `WalkLimits`（去掉 `crystal_walk.py:103/107` 对 `move.FLOAT_MAX_HOLD_S` 的全局改写；新感知会多次试走，全局改写最危险，300–550 行）；测试变异机制换成 AST/注入谓词（审查说值得重写；`steer_chain` 19 个、UID 6 个按原文替换，重做感知正好改这些行，不换就会大面积假失败）；第 6 阶段只做 `DiagnosticIo` → `walk_diagnostics.py`（快帧会接在 `RuntimeIo` 上，先把开发包装分出去）。**重做会取代**：第 10 阶段（`walk_model`/`walk_plan` 从 `_walk` 抽规划——`_walk` 的分支是按每步一次定位写的，连续定位会改它的结构，先抽等于白做）；`Walker` 的 `_look/_track/_fix_on/_first_fix/_accept` 不要先搬。**可以等**：第 8 阶段 `page_wait`（只 daily/monthly，和走路无关）、第 9 阶段探针拆分、`crystal_dev.py`/`run_product`、拆核心环（`target → session` 那一刀单独值得做，不挡重做）。
- 不做：不整体重写 `Walker`、页面流程或 runtime（审查第 2 节）；不为了降环去改 `paths`/`device` 的形状；不动审查第 3 节的安全件；重做前不在 `_walk` 上再打补丁（维护者 12-12 定的）。

## 环：结束时的状态（第一百一十九任，`4cd1bb52` 上用 `tools/cycles.py` 量）

拆环到此结束（协调者 12-14）。剩下的每个环要么是定了不拆的安全依赖，要么小；**没有新理由不要重开**，有理由的先报协调者。

| 环 | 模块/边 | 为什么留着 | 最好的一刀（有理由时） |
| --- | --- | --- | --- |
| 核心 `account mailbox pages redeem runtime shop` | 6/13 | `pages → shop`：返回箭头前问商城的价格守卫（`shop_arrow_clear` 函数内 `shop.arrow_clear`/`shop.Stop`），安全依赖，**定了不拆**；`account → pages`（C2）：`identify`/`confirm_frame` 调 `pages.screen_now`（截图）和 `pages.refuse_duplicate_login`（「重复登录提醒」停止屏），是流程不是数据，**定了不拆** | 只拆 `pages → shop` 剩 `pages ↔ runtime` 2/2（发输入的路径，不动）；只拆 `account → pages` 或 `shop → mailbox` 剩 5/9 |
| `device paths target` | 3/4 | 拆就要搬停止路径的一端（`device.android_user_stop` ↔ `target.user_stop`，约 30 个调用方）和输入锁，**暂不拆**（刀 B） | 先 `paths → device`（`ANDROID_OUTPUT_DIR` 连那段「带 UID 的日志不进 debug/」注释逐字下放到 paths，隐私件）和 `UnsupportedInput` 下放叶子，剩 device↔target 2/2；`map_places.place_names` 函数内的 `from android.paths import RESOURCE_ROOT` 量过不成环 |
| 页面任务 `daily dig jihua lookbook monster photo realm wish_scan` | 8/18 | 枢纽 `daily`（到 jihua/lookbook/monster/photo/wish_scan 每条都在环上）；小环，没有安全理由要拆 | `realm → daily`（`sent_on_earlier_day`，记录帮手）一刀剩 6/10；`daily → dig` 是 `dig.guarded`（守卫，不搬） |
| 星海 `crystal_route crystal_scan crystal_tree crystal_walk teleport_look` | 5/8 | 小环，走路线冻结（维护者 12-12：感知重做前不在走路上打补丁） | `teleport_look → crystal_route` 一刀剩 3/4 |

## 第 8 阶段：页面等待（第一百二十任，已结束）

**差别表的结论**：两份函数体只差四样——超时（daily 参数 `seconds=OPEN_WAIT` 定义时绑 6；monthly 每帧读自己的 `OPEN_WAIT` 5）、没有视图时 done 的返回（daily `True`；monthly 原样 `view`）、`Stop` 类和 `TRANSITION_ALLOWANCE`（各页自己的，都 1.5）、「过渡帧」的判断（daily：`mixed` 时的 mixed 帧，或没认出东西的帧——`nothing_recognised`，`fade` 时加 `pages.fading`；monthly：`nothing_recognised` 且没读到奖励层文字 `layer_text`）。前三样成参数，第四样是页面自己的判断，成调用方传的 `transition(kind, screen, recognize)`。「未稳定」由各页 classify 给 kind `"unsettled"`，共享函数只认这个名字（和 `"invalid"`），不定义它。
**现在的样子**：`page_wait.wait_state(rt, what, done, source, *, look, stop, transition, seconds, allowance, found)`；两页的 `wait_state` 签名、调用方都没变，各自是薄包装（自己的 look、Stop、超时、allowance、`found`、谓词）。谓词是旧表达式原样，在原来的位置求值（done 和读钟之后、source 之前），识别调用的顺序不变。重复登录提醒仍在 look 的第一步（`pages.screen_now`），停止请求仍在循环头和 look 拿不到帧时；等待中不发输入。
**补丁**：`wait_state`、`OPEN_WAIT`、`TRANSITION_ALLOWANCE`、`Stop` 上没有补丁；`patch.object(daily/monthly, "look")`（daily、monthly、tasks、wish_scan 的测试）照旧拦得到（包装函数调用时读）；`patch("time.monotonic")` 是全局的。**唯一语义差别**（两轮审查都确认没有读者）：look、Stop、超时、allowance 现在每次等待读一次，以前每帧读——只有等待中途重新绑定这些名字才看得出。
**数**：`daily.py` 1,395 → 1,379（第 2 步加的谓词靠把包装的 docstring 缩成只说本页的部分抵掉，循环的说明在 page_wait）；`monthly.py` 624 → 611（不在基线）；大小基线 82 条、导入基线 45 条（`page_wait` 归 LIBRARY）；环不变。
**设备上要看的（页面线下次有设备时）**：每日灵感（奇想日历 → 卡片 → 每日灵感，含一次切页签）和奇迹之旅（HUD 快捷 → 页面，含一次切页签）各打开、停稳一次；看日志里没有「…时出现了不该出现的画面」「…超时」，领取照常。离线证明覆盖了脚本化的帧序列，真帧的时序没有在设备上跑过。

## 大测试文件拆分（第一百二十一任起）

**做法**（以后拆 teleport、probe、daily 照这个）：先用脚本出图（每个类的行范围和测试数、每个模块级名字被哪些类读——传递闭包、`setUpModule`/`setUpClass`/`global`、`__file__`/路径、子进程脚本、补丁打在测试模块自己上的），分组到 `test_android_<旧名>_<主题>.py`（每个 900 行以下）；只被一个组读的帮手跟着读者走，被几个组读的逐字进 `android_test_support/<旧名>_*.py`；按行范围剪（每个语句连同正上方的注释，旧顺序，脚本断言旧文件每个非空行恰好落一次），每个新文件的头是新说明 + 旧的 sys.path 几行逐字 + 旧导入行收窄到 symtable 说读作全局的名字。
- 互相引用的测试类（`ItemPipsTests`、`UnstuckJumpTests` 读 `FloatStepTests.ROUTE`）必须同文件：导入别的测试文件既是 TEST_IMPORT，又会让 unittest 把导入的类再收集一遍。
- 模块夹具：`setUpModule` 只在支持模块里定义一次，各文件按名字导入（unittest 按测试类所属模块执行它，并和那个模块的 `addModuleCleanup` 配对），`test_<旧名>_split.py` 钉住（只读源码，不导入测试文件）。
- 身份：`Class.method` + 结果（模块名按设计会变）；走路轨迹用 `.build/refactor/l121/tools/trace_move.py`（l98 `trace.py` 加多模块：几个模块合成一个套件、按类名排序，即 unittest 对单个模块的顺序）。

**`test_android_move.py` 拆成的文件**（`725024ac`；旧 6,115 行、51 个测试类 + 4 个帮手类、403 条）：

| 文件 | 行 | 条 | 内容（新测试放哪） |
| --- | --- | --- | --- |
| `test_android_move_walk.py` | 812 | 68 | 模拟世界上的走路主循环：起步、步、画面、期限、停、结果、误读和文字重截、新画面规则、跳跃模式、带过来的延迟、提示行走、无声通过 |
| `test_android_move_hud.py` | 761 | 57 | HUD 文字分类（`classify_text`、走路审查第 2–4 轮、账号审查的 UID 槽、UID 行（6 个结构变异在这里）、拾取栈行） |
| `test_android_move_game30.py` | 853 | 40 | 3.0 的 HUD（2ND、心誓条、折行任务栏、世界标签、拾取提示）和它的走路、同一趟的衔接（`Game30LinkTests` 433，基线条目） |
| `test_android_move_frames.py` | 775 | 43 | 存下来的设备裁块上的读数：只显示名字的任务栏、小地图读数（m2-goto2、海滩山脊）、交互提示列、新鲜朝向；「走路不点」源码扫描在这里 |
| `test_android_move_float.py` | 826 | 53 | 漂浮步、脱困跳、道具键的点（共用 `FloatStepTests.ROUTE`，不能分开） |
| `test_android_move_float_plan.py` | 841 | 65 | 漂浮的规划：半推、漂浮前的转镜头、漂浮不转向、地面/水面漂浮、地面落短 |
| `test_android_move_terrain.py` | 717 | 47 | 地形和路线个案：起跳点卡住、起跳位置覆盖、跳（提前、边缘）、超行程、山脊读数、HUD 折叠、树的提示（y 645 那条线的测试在这里） |
| `test_android_move_dev.py` | 726 | 30 | 开发入口（`DevEntryTests` 541，基线条目）、真 MaaFramework 节点（子进程） |
| `android_test_support/move_hud.py` | 96 | — | 共用的 HUD 行、OCR 替身、任务栏裁块帧、`setUpModule`（`hud.pixel_free_frames`）；唯一非逐字的一行：`ROOT = …parents[2]`（同一个目录） |
| `test_android_move_split.py` | 121 | 5 | 钉拆分：八个文件都在、各自只绑一次 `setUpModule`（从 move_hud 导入）、不绑 `tearDownModule`、类不重复、补丁在模块内生效、模块后撤掉、两个模块连跑不叠加 |

**数**：大小基线 82 → 81 条（删 `file …test_android_move.py 6115`；`DevEntryTests 541`、`Game30LinkTests 433` 只改路径）；导入基线 45 不变。墙钟（本机，锁下）旧文件 21.6 s → 八个文件 25.4 s（多 8 次进程启动；`DevEntryTests` 一个文件占 19.7 s）。CI：八个新名全在 macOS 的 `[m-p]` 分片（8330058a 时 3m30；慢的是 q-z 8m32，不受影响）；Windows 一步逐文件。
**感知线的记录器**：l98–l111 的 `chartr.sh`/`char.sh` 写的是 `trace.py test_android_move` —— 旧文件没了。改用 `.build/refactor/l121/tools/trace_move.py test_android_move_walk,test_android_move_hud,test_android_move_game30,test_android_move_frames,test_android_move_float,test_android_move_float_plan,test_android_move_terrain,test_android_move_dev 输出`（同样的 `SNAP`、`TRACE_ROOT` 环境变量；在旧树上给 `test_android_move` 也能跑），输出和旧的逐字节相同；比对旧基线时旧树用 l98 `trace.py` 或同一个脚本都行（两者输出相同）。

## 剩下的候选（给协调者排；大小基线最大的几条）

1. `move.Walker`（1,292 行）/`_walk`：等感知重做的设备结果（维护者 12-12：重做前不在走路上打补丁）；之后第一刀是把 `_anchor`/`_lift_at`/`position` 收进 `walk_track` 的跟踪对象，`_walk` 只读它（见「第 5 阶段后的评估」）。
2. `runtime.AndroidRuntime`（1,005）：第一刀把帧获取（`_fresh_device_frame`、`_recognizer_on`、帧有效期）切成一个只读的帧源对象，`_dispatch_touch`/发送留在 runtime（安全件，不改形状）。
3. `teleport.Teleport`（888）/`teleport.py`（1,678）：第一刀把柱子几何 `pillar_expected`/`pillar_window`/`POSE_TOLERANCE` 和 `located`/`view_of` 的读图部分移进 `map_geometry`，`send` 和拖动闭包留下。
4. `crystal_scan.Scan`（803）：第一刀把候选排序 `choose`（159 行）抽成纯函数模块（输入读数，输出顺序），Scan 只管流程。
5. 大测试文件（协调者 12-14 排第一；`test_android_move.py` 第一百二十一任做完，见「大测试文件拆分」）：下一个 `test_android_teleport.py`（3,078；先出图，第一刀看支持模块 `android_test_support/teleport.py` 已有的假件够不够，类按传送流程/地图读数/柱子分组），然后、`test_android_probe.py`（2,636，`GuardedTapTests` 1,901 一个类就超文件预算：类不拆，这个文件拆完仍有一条类条目）、`test_android_daily.py`（2,101，`FlowTests` 1,031 同样）；id 按「类名.方法名」比对（协调者 12-14 同意）。协调者排的其后顺序：3（teleport 柱子几何进 `map_geometry`）、4（`crystal_scan.choose` 纯函数模块）、2（`AndroidRuntime` 帧源）；1 等设备。 `shop.py`（1,583）是页面任务里最大的产品文件，还没量过从哪切。

## 拆环各刀的语义差别（审查都确认今天没有读者）

- 以前函数内导入是调用时读上层模块的属性，现在导入时绑定叶子的对象：以后打在 `move.QUEST_MIN_DISTANCE_M`、`teleport.DOTS`、`move.STICKY_CLEAN_FRAMES`、`move.PING_PLACE`、**`account.scrub`/`account.uid_shaped`/`account.record_path`** 上的补丁拦不到叶子的读者——要打就打叶子（`uid_scrub.scrub`）或读者自己的名字（`runtime.redact`、`messages.scrub`）。搬走的函数、类的 `__module__` 都变了（没有地方依赖）。
- 钉住的测试：`test_android_stop_path.py`（target → session）、`test_android_hud_layout.py`（account → move，8 条）、`test_android_glyph_places.py`（四模块环，10 条）、`test_android_uid_scrub.py`（C1，10 条：同一对象、只定义一次（`device.ACCOUNTS_DIR` 是以前就有的副本）、叶子的导入、没有读者从 account 或在函数内拿这些名字、种子语料经每个读者都过抹除、7 个读者绕过和 3 条削弱规则都咬）。

## 没动的怪处（交给协调者，不在搬代码时修）

0d. C1：messages/redeem/pages/runtime 等的说明仍写 `android.account.scrub`/`uid_shaped`/`record_path`（经再导出仍对，逐字没改）；account 的 `from pathlib import Path` 没人用了（逐字留着）；`crystal_scan.py` 在大小基线上（986），它的叶子导入紧跟标准库那组、没空行；`scripts/android/migrate_runner_records.py` 有自己的 `KEY_FORM`（以前就有，`test_android_record_migration` 测着相等）；工具（fresh_check、replay_compare、compare_port 的改写规则）照旧经 account 读。
0c. 刀 A：walk_text 里 `QUEST_MIN_DISTANCE_M` 的注释仍写「the walk_text BAR_* places」，far_bar/name_only_note 的说明仍写 `move.BarGlyph`、`move.QUEST_MIN_DISTANCE_M`，teleport 常量 `STARSEA_MAP` 的注释仍指 `move.NAME_ONLY_MAPS`（经再导出仍对，逐字没改）；`BarGlyph`、sticky 函数、`point_name` 等的 `__module__` 变了（没有地方依赖）。
0b. 拆环 account → move：`BLOCK_REGIONS` 没人读（只在 move 的 `Rows` 两行注释里出现）；account 的 docstring 仍写 `move.counts_as_text`、`move.SCREEN_TEXT`、`move.PING_FORM`、「move's UID region」（经再导出仍对，没改）；walk_text 220 行注释提 `PING_FORM`/`PING_PLACE`（照旧）。
0. 拆环 target → session：`active_session.__module__` 现在是 `android.task_context`（没有地方依赖）；`user_stop` 的 docstring 仍说「只经 host.android_user_stop()」（今天是 `android.device.android_user_stop`，搬之前就这样）。
1. `move.Observation.captured`：`observation_of` 和 `__post_init__` 会填它，但 `agent/android/` 里没有人读它（决策年龄从 `at`，即截图请求发出时算）。是诊断字段还是遗留，待定。
2. （第九十四任已解决）测试变异以前按原文字符串替换，改注释、换行就会假失败；现在是 `android_test_support/mutation.py` 的结构变异（见阶段表「变异」行），UID 的 6 个仍先把 walk_contacts 的突变副本放进 `sys.modules['android.walk_contacts']`，再执行 move 让它导入。
3. `test_android_route_resume.py` 以前只在第一次 `from test_android_move import ...` 之后才换掉 `walk_hud.missing`（之前跑的测试用真函数）；现在整个模块都换。结果、轨迹都相同，只是记一笔。
4. `agent/android/far_bar.py` 的 `_now()` 用真实墙钟（UTC），`test_android_far_bar.py` 有几条测试也用 `datetime.now`：写下的记录带真实时间，测试结果不受影响（轨迹比对时把这几处抹掉了）。
5. `walk_routes` 里水面、地面两张漂浮表重叠时的拒绝，第 2 阶段前没有任何测试覆盖（把检查关掉，`test_android_move` 照样过）；现在由 `test_android_walk_routes.py` 覆盖。
6. `Goal.__module__` 现在是 `android.walk_routes`（审查确认没有地方依赖它）；`move.py` 的变异测试执行的突变副本现在从 `android.walk_routes` 导入 `Goal` 和表，不再各自定义（25 个变异仍然都咬）。
7. 几个测试文件在同一个进程里一起跑时（unittest discover），每个文件都会调用一次 `use_temporary_data_root()`，各建一个临时根；CI 是逐个文件跑的。`test_files.test_methods` 只看文件自己定义的类，不算从别处导入的 TestCase 类（原来的 `vars(module)` 会算）；今天三个第二文件都没有这种导入。
8. `daily.py`、`mailbox.py` 各自另定义了同名的 `LAYER_TITLE`/`LAYER_HINT`（同样的节点名）和自己的层判断（两样都读到才算），第 3 阶段没合并到 `reward_layer`（合并就是改，不是搬）。
9. `move.py` 有自己的 `_overlaps(box, area)`，`shop._overlaps(box, zone)` 写法一样；都没动（shop 的见第 3 阶段「没做的」）。
10. `realm` 依赖 `daily.sent_on_earlier_day`（记录帮手），`daily` 又依赖 `dig.guarded`，所以 `cycle dig realm` 还在基线里。
11、17. 第 4 阶段的黄金脚本在不固定 `PYTHONHASHSEED` 时，`AMBIENT_SPEAKERS`（frozenset）的 repr 顺序每次进程都可能不同（字符串哈希随机化），所以比对要固定种子；不是行为差异。 `golden4.py` 的输出含对象地址（` at 0x…`），`test_android_far_bar` 的传送轨迹含 `far_bar._now()` 的真实时间（怪处 4）：比对时都要抹掉，不是行为差异。
12. `test_android_far_bar` 的传送轨迹里有 `far_bar._now()` 写下的真实 UTC 时间（怪处 4），比对时连同对象地址一起抹掉。
13. `teleport.py` 有自己的 `_cjk`（和 walk_text 的写法一样），`teleport.read_text` 同时用 move 再导出的 `_glyph`；没合并。
14. `walk_text.py` 里 `WORLD_LABEL` 上面的注释说两个世界标签就停，而 `WORLD_LABELS_MAX = 3`（12-06 18:4x 放宽时注释没改；搬之前就这样，没动）。
15. `Layout.__module__` 现在是 `android.screen_size`（审查确认没有地方依赖；旧 pickle 经再导出仍能读）。
16. 4b：`JOYSTICK_REACH` 上面那段「the joystick's reach」注释（超行程、`REACH_EDGE_PX`、`REACH_STEP`、端点范围）跟着 `JOYSTICK_REACH` 进了 walk_contacts，而它描述的 `REACH_STEP`、`REACH_EDGE_PX`、`joystick_reach` 留在 move（见 B2 第 4 条），move 里的 `REACH_STEP` 现在没有节标题注释。那段注释说默认布局下每个方向都满行程，而向下的方向受 move 里 y 645 那条线限制（`test_android_move_terrain.py` 354–368 行测着；搬之前就这样，4b 审查记下）。
18. 以前各轮审查记下、没修的（原来分散在各任的审查结论里）：`check_cpu_inference` 认不出 `from maa import resource as res` 再 `res.Resource()`；TEST_IMPORT 认不出字符串里拼出来的动态导入；`probe.dig_guard` 调两次 `_android()`（有缓存）；`screen_rows.regions_read` 只按文字判断，不单独过滤 UID 角的框；jihua_flow 里半层的正向处理没测；`check_imports` 明知看不到赋值别名、`getattr`、`exec`（见「检查」）。
19. B2：walk_text 里 `LABEL_CENTRES` 上面的注释和 `test_android_move_hud.py` 约 510 行的注释仍说「到 actions 里扩展标签行」，定义现在在 `hud_layout.py`（actions 再导出同一个对象）；`UID_FORM` 上面的注释说 `android.account.UID_PREFIX`/`in_slot`（也是再导出，照常）。
20. B2：`test_android_move_frames.py`（约 672 行）的「走路不点」源码扫描读 move、walk_text、walk_contacts，不读 `hud_layout.py`（那里只有 `in_slot`，不发输入；`test_android_isolation` 管整个包）。
21–22. 第 5 阶段的第一个提交（`WorldMap` 的资源目录）单独看时 `teleport.py` 是 2,001 行，比当时的基线 1,999 多两行（`test_android_arch_checks` 的预算测试只在那一个提交上失败）；紧接着的搬移提交降到 1,706 并降了基线。推上去的头是绿的。 teleport 里 `# ---- the world map ----` 现在只管 `_resource`；`# ---- drags and the target zone ----` 留在 teleport 的 `TARGET_ZONE` 上面；`map_geometry` 新写了一行 `# ---- drags (plan_drag, agrees) ----`，搬过去的几组常量之间的空行收了。
23. 第 5 阶段：`pillar_expected`/`pillar_window`（位姿到屏幕的几何）和 `POSE_TOLERANCE` 留在 teleport（审查没列）；重做地图感知时一起看。`WorldMap.__init__` 函数内导入 `navigation.models`（包外，`check_imports` 不看）。
24. 第 5 阶段审查记下（0 条必须修）：`_resource()` 现在在进构造函数之前求值（以前在函数内导入 `navigation.models` 之后），值和首次使用的时刻相同；`Pose`/`WorldMap` 等的 `__module__` 现在是 `android.map_geometry`（没有依赖它的地方）；搬之前就有的两处旧文字：`teleport.py` 模块说明 30–31 行还提已撤回的 0.375 比例，`test_android_teleport.py` 第 1 行写的是旧路径 `agent/host/android/`。
25–26. 第 7 阶段审查记下：`route_resume.walk` 的 `walker_factory` 自己造 walker，也就自己负责 limits（今天只有测试传工厂）；`WalkLimits` 现在拒绝 NaN、inf、≤0、bool、非数字。 变异审查记下：变异后目标测试**报错**（不只是失败）也算咬到（改之前就这样）；`last`（IndexError）、`fetch failure`（TypeError）两个变异属于这类，收紧要逐个写明预期的异常。
27–28. `float_plan`/`longest_hold` 的 docstring 为了 move.py 行数不涨改写成两行（说的是新机制）；`route_resume.walk` 的 docstring 有一行超过 120 字符（以前就有一行 173 字符）。 `test_android_walk_limits` 的模拟走路靠 `route_resume.walk` 的 `clock=` 参数用假时钟（crystal_walk 自己不传 clock，产品用 `time.monotonic`）；`DiagnosticIo.record` 写真实时间（逐字没动）。
29–33. 第 9 阶段第 1–4 部分审查记下的（都 0 条必须修；类型注解指向留在 probe 的 `InputLog`、几处说明仍写旧位置、`probe.py` 里没人用的导入、`test_android_probe_split` 的一个测试名、放置规则不完全一刀切、分拆测试看不到的导入写法、`patch.object(probe, …)` 拦不到搬走的读者）：原文在各部分的审查记下项提交说明里（`git log --grep "stage 9"`）。

34. 测试拆分 1 审查记下（0 条必须修）：`scripts/android/compare_port.py` 的 P4 对照表仍按 `scripts/test_android_{name}.py` 拼出 `move`（历史上的移植对照工具，新侧读工作树：拆分后它报旧文件「只在旧侧」，八个新文件不在清单里；两侧都给 HEAD 会 `CompareError`）——改它的表是改一个与拆分无关的工具的行为，没动，要不要把这个历史对照限定到拆分前的版本由协调者定。八个文件各自重复旧的 sys.path 两行和「Runs on any OS」那段说明（无害：路径解析不变）。`HUD_TEXT` 等元组里的坐标是列表（可变），没有测试改它们。`test_android_probe.py` 2063–2067 行按路径加载 `test_android_lookbook.py`（8330058a 就有；`check_imports` 明确不管按路径加载）。

## 检查（CI 里两个工作流都跑，在 UID 检查之后）

- `scripts/android/check_budgets.py`：`agent/android/`、`scripts/android/`、`scripts/android_test_support/`、`scripts/test_android_*.py` 的大小预算（产品文件 700 行、测试文件 1200、函数 80、类 400；嵌套函数和方法各自算，`def` 行到最后一行，不算装饰器）。基线 `scripts/android/budgets_baseline.txt` 只能变小：新违规失败、变大失败、变小但没降基线失败、已经不违规但没删失败。
- `scripts/android/check_imports.py`：`agent/android/*.py` 的导入图（函数内的导入也算）。三类实例：`cycle A B`（这条边在导入环上）、`library A B`（库模块导入任务模块）、`private A B._x`（任务模块用另一个任务模块的私有名）。基线 `scripts/android/imports_baseline.txt` 只能删。每个模块都要在 `TASKS`/`ENTRIES`/`LIBRARY` 里恰好出现一次，新模块先归类。
- **`check_imports.py` 拒绝什么、看不到什么**（协调者 12-12：检查器自己不能变成它要管的东西——它自己 451 行、最长函数 66 行，不在基线里）。直接拒绝、不能进基线：`agent/android/` 下的子包；没归类或归类了却不存在的模块；任何提到 `import_module`/`__import__` 这个名字（导入、调用、存进变量）而 `DYNAMIC_EDGES` 没有条目的模块。按 Python 的作用域解析（不拒绝）：函数内导入的别名、内层遮住外层、参数、推导式变量、`global`/`nonlocal`、默认值/装饰器/基类在外层作用域求值、同一作用域里条件导入的几个模块都算。曾考虑「同名既绑模块又绑别的就拒绝」这种更保守的规则：今天的产品代码里有 5 处合法的这种写法（`crystal_route` 的 `accounts`、`crystal_scan`/`crystal_tree` 的 `cr`、`runtime` 的 `gesture`、`walk_probe` 的 `steer`），拒绝就得改产品代码，所以没用。**明知看不到**：赋值别名（`r = realm` 后 `r._x`）、`getattr(realm, "_x")`、推导式里的海象赋值、`exec`、类体里的名字在其方法中可见这种非 Python 语义的写法。
- **TEST_IMPORT**（第八十七任，没有基线，出现就失败）：任何 `scripts/test_android_*.py` 导入另一个测试文件（导入写在哪一层都算，也包括字符串里子脚本的导入，见上）。共用的东西放进 `scripts/android_test_support/`。`check_cpu_inference.py` 也扫这个目录。
- **更新基线**：代码变小以后跑 `python -B scripts/android/check_budgets.py --update`（或 `check_imports.py --update`），把基线的变化一起提交。`--update` 遇到新增或变大会拒绝写；确实要放行（比如把大函数原样搬进新模块）时加 `--allow-growth`，基线的 diff 就是要审查的例外，提交说明里写理由。
- 基线经过：第一百二十一任之后：大小 81 条（`test_android_move.py` 那条删了，两条类条目改路径），导入 45 条。第一百二十任之后：大小 82 条（`daily.py` 1,379），导入 45 条（`page_wait` 归 LIBRARY）；环不变。 第一百一十六任之后：大小 82 条（不变），导入 77 条（`task_context` 归 LIBRARY）。第一百一十七任之后：大小 82 条（`move.py` 3,910），导入 66 条。第一百一十八任之后：大小 82 条（`move.py` 3,835、`teleport.py` 1,678），导入 58 条（`name_glyph`、`map_places` 归 LIBRARY）；环：核心 9/26、页面 8/18、星海 5/8、`device paths target` 3/4。第一百一十九任之后：大小 82 条（降 5 条：`Scan` 803、`AndroidRuntime` 1,005、`redeem.py` 948、`runtime.py` 1,124、`input_text` 95），导入 45 条（`uid_scrub`、`account_paths` 归 LIBRARY）；环：核心 6/13、页面 8/18、星海 5/8、`device paths target` 3/4。 12-12 的基线（第九十四任之后：大小 82 条，`test_android_move.py` 6,118 → 6,116；导入 132 条；`walk_limits` 归 LIBRARY。第九十三任之后）：大小 82 条（第 5 阶段 `teleport.py` 1,999 → 1,706；`move.py` 4,519 → 4,354（4a）→ 4,101（4b）；`gesture.py` 882 → 870），导入 133 条（第八十九任 156 → 134，叶子那步去掉 `cycle gesture __init__`；B2 后 132 条，去掉 `cycle move account`，`move.py` 4,101 → 4,026，`actions.py` 719 → 715；剩环上的边、`pages → shop`、`private exchange shop._overlaps`；第 5 阶段不变，`map_geometry` 归 LIBRARY）。

## 工具（不在仓库里）

- 第一百二十一任：`.build/refactor/l121/`：`map.py 文件`（顶层语句、类的测试数、每个帮手被哪些类读）、`groups.py`（分组表）、`split.py 旧树 新树`（按行范围剪 + 断言每行落一次 + symtable 收窄导入）、`verbatim.py`、`globals.py`（导入了没读的）、`undef.py`、`tools/trace_move.py`（多模块走路轨迹）、`traces.sh`、`plant.sh`（拆分测试的 9 个植入故障）、`walltime.sh`、`hjob.sh`（owner lead 121）、`runall.sh`/`idsall.sh`/`checks.sh 基准 [树]`、审查提示和结果。分离检出 `/tmp/l121-{old,new}`。
- 第一百二十任：`.build/refactor/l120/`：`hjob.sh`（owner lead 120）、`runall.sh`/`idsall.sh`/`checks.sh`、`rec.py 树 输出`（身份测试的全记录）、`summ.py`（每个场景的结果和计数）、`trace.py 树 测试文件 输出`（sys.setprofile 记测试文件和 android_test_support 里每个函数的调用；比对前抹掉 `id=`、id 作键的字典、临时目录）、`traceall.sh`、`plant.py`（旧布局/第 1 步 20 个）、`plant2.py`（第 2 步 25 个）、`newchain.sh`、两轮审查的提示和结果。分离检出 `/tmp/l120-{old,new,new2,plant,plant2}`。
- 第一百一十九任：`.build/refactor/l119/`：l118 的 `tools/` 和脚本（owner lead 119；`oldchain.sh 树 标签` 现在也跑 goldenQ）、`goldenS.py 输出`（`GS_BITE=bound|anchor|code_bound|int_bound|runtime_log|input_text|messages|observe|save|send_text|without_uids|redeem_record`）、`gS.{old,new}.txt`、`gS.bites.new.txt`、`cutC1.py`（搬移脚本，逐块断言）、`sim.sh`（静态模拟删导入后量环）、`plant.sh`/`plant2.sh`（植入故障，同步对 `92074c92` 的改动）、`review-prompt.md`、`review-r1.md`。分离检出 `/tmp/l119-{old,new,plant,sim-*}`。
- 第一百一十八任：`.build/refactor/l118/`（`cutA.py`、`verb.py`、`goldenQ.py`、`plant.py`、`oldchain.sh`/`newchain.sh`、`checks.sh`）。
- 第一百一十六、一百一十七任：`.build/refactor/l116/`、`l117/`（`chain.sh`、`char.sh 树 标签`（走路三条、传送、far_bar、steered 轨迹；SNAP 用 l98 的 `snap_new.py`）、`goldenA.py`、`dumptable.py`、`bite.sh`）；far_bar 轨迹比对要抹掉 `datetime.datetime(…, tzinfo=…utc)` 和 ISO 时间。
- 第一百一十五任：`.build/refactor/l115/`（`nosub.py`、`bite.py`、`oldnoop.py`、`intercept.py`、`plant.py`、录好的 `pin9.*`）。
- 更早的（l112–l114 的 `pin9.py`、`tracetests.py`、`verbatim.py`、`freenames.py`、`pmap.py`、`users.py`、`dep3.py`、`wdump.py`；l94 的 `pin7.py`、`golden4.py`、`goldenB2.py`、`goldenC.py`、`cycles.py`、`largest.py`、`mv.py`/`cut.py`、`deps.py`、`ids.py`、`before.sh`、`gtrace.py`、`walktrace.sh`/`trace_both.sh`）都在 `android-speed` 工作树 `.build/refactor/l9x…l114/` 下，各目录的脚本头一行说用法；`/tmp/l9x-old…/tmp/l114-*` 是各任的分离检出（链上 `.venv`、`maafw`）。**zsh 不拆分变量，名字表用 `$(cat 文件)`**；`golden4` 要 `PYTHONHASHSEED=0`，比对时抹掉 ` at 0x…` 和检出路径。

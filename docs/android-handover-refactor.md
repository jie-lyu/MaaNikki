# 安卓重构线交接（2026-12-12 起，第八十五任开线）

维护者 12-12：「以后中频让 gpt 6.3 astra review 代码架构方面能优化也优化吧 别搞成屎山代码」。依据是 12-12 对 `4dfaf918` 的一次 GPT-6.3-Astra 架构审查（诊断、十个阶段、不能动的安全件、约定、十项小改）。审查原文不在仓库里。各阶段的审查结论和逐任经过在提交说明里（`git log --grep "review round"`）。

**经过（第九十四～一百一十五任，12-12/13）**：第 0–5 阶段、两个叶子、第 7 阶段（`WalkLimits`）、测试变异机制、第 6 阶段的 `walk_diagnostics`（`e2af68dc`）、第 9 阶段探针拆分（`probe.py` 3,734 → 1,088，runner↔probe、replay↔probe 两个环消失）都推了，见阶段表；感知重做的现状见 [`android-handover-perception.md`](android-handover-perception.md)。

**拆环（第一百一十六～一百一十八任，12-13/14）**：`target → session`（叶子 `task_context.py`，核心环 23/104 → 14/45）、`account → move`（进 `walk_contacts`，14/45 → 9/26）、四模块环 `far_bar move name_only_note teleport`（叶子 `name_glyph.py`、`map_places.py`，整个消失）都推了；导入基线 132 → 58。各刀的做法和同一性见阶段表「拆环」各行和提交说明。

**第一百一十九任（12-14 01:5x）**：C1 推了（`319d3ef5`、`4cd1bb52`）：UID 抹除（`scrub`、`uid_shaped`、`UID_LIKE`/`UID_MASK`/`UID_CODE`）逐字进叶子 `uid_scrub.py`，账号记录路径（`KEY_HEX`/`KEY_FORM`/`ACCOUNTS_DIR`/`record_path`）逐字进叶子 `account_paths.py`；核心环 9/26 → 6/13，导入基线 58 → 45。**拆环到此结束**：剩下的环都是定了不拆的安全依赖或小环，见「环：结束时的状态」。
**第一百二十任（12-14 02:2x–03:xx）**：第 8 阶段做完：daily、monthly 的两份 `wait_state` 合成 `page_wait.wait_state`，见下面「第 8 阶段」；下一件由协调者从「剩下的候选」里排。 **第一百二十一、一百二十二任（12-14 03:5x–05:xx）**：大测试文件按测试类逐字拆分：`test_android_move.py`（6,115）→ 八个文件 + `move_hud`；`test_android_teleport.py`（3,078）→ 四个 + `teleport_fixtures`；`test_android_daily.py`（2,101）→ 三个 + `daily_game`，见「大测试文件拆分」。`test_android_probe.py` 没拆（理由在同一节）；下一件由协调者从「剩下的候选」里排。
**第一百二十三任（12-14 06:2x–07:xx）**：候选 1 第一刀推了（`8f12f0f9`）：teleport 的柱子几何和 `located`/`view_of` 的读图半边进 `map_geometry`，见阶段表「teleport 柱子」行；`crystal_scan.choose` 按协调者 12-14 06:30 **不拆**（是按铃流程带守卫，不是排序）；候选 1（原 3）runtime 帧源只出了计划，见「剩下的候选」。
**第一百二十四任（12-14 07:2x–08:xx）**：大测试文件拆分续两件，按「大测试文件拆分」的做法：`test_android_dig.py`（2,335 行、15 个类、116 条，`db3e424f`）→ 四个 + `android_test_support/dig_game.py`（312 行：框位置、`TIMERS`/`RUNNING`/`FINISHED`、`row`/`result`/`MISS`、`Game`/`ChoiceGame`、`play` 一族、再次挖掘的框和点）；`test_android_weekly.py`（2,328 行、16 个类、126 条，`4b281960`）→ 四个 + `weekly_parts.py`（33 行：`QUIT`、`ALL_VISIBLE`、`stop_diagnostics`、`column_swipes`、`on_card`；脚本商店仍在 `weekly.py`），见表。都没有模块夹具、exec、导入时改共享对象，不加钉住测试。大小基线 79 → 77（两条文件条目删，无改名），导入 45 不变。守卫测试按名字在新 id 表里逐条找到（dig 52、weekly 78），其他文件逐行相同；GPT 各一轮无必改（dig 采纳一条：`map.py` 的闭包不分局部变量，把 flow 里的局部 `moved` 算成了读帮手 `moved`，它其实只有 `SettleTests` 读；以后支持模块的每个名字都用新文件的导入再核一遍）。测试时间 dig 20.2 → 20.1 s、weekly 19.3 → 19.6 s（多 3 次进程启动）；CI 分片 dig 在 [d-l]、weekly 在 q-z。B 的两个计划：`GuardedTapTests` 拆类见下面 probe 段，`shop.py` 见「剩下的候选」。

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
| 测试拆分 2、3 | `test_android_teleport.py` → 四个文件 + `teleport_fixtures`；`test_android_daily.py` → 三个文件 + `daily_game`（第一百二十二任） | `b803a642`、`7a6d7863` | 169、84 条 `Class.method` id 和结果旧新相同；teleport 轨迹逐字节相同；其他文件 id 不变 |
| teleport 柱子 | 逐字进 `map_geometry`：`POSE_TOLERANCE`、`PILLAR_ABOVE_U`、`PILLAR_WINDOW`、`pillar_expected`、`pillar_window`；从方法里剪出的纯函数 `whole_map_pose`、`window_pose`（`located` 的两半）、`view_near`（`view_of` 去掉缓存），只把 `self.world` 改成参数；`located` 仍各求值一次 `self.world`（GPT 第一轮唯一必须修：先合成一个函数时回退路径少求值一次）；`Stop`、缓存、`send`、拖动和柱子闭包（`PILLAR_TOLERANCE`、`guard`）留在 teleport；teleport 再导出同一对象；`test_android_map_geometry` 改钉新布局（40 个名字同一对象，`select`、`PILLAR_TOLERANCE` 加进「留下」） | `8f12f0f9`（第一百二十三任） | 新 `goldenP.py`（经 teleport：柱子边界和夹紧、脚本化 world 上 `located`/`view_of` 每个分支的调用顺序和参数、`world` 求值次数、缓存、8 px 附近和二进制精确的距离、真地图帧）旧新逐字节相同；goldenC、teleport/走路/steer_chain/route_resume/steered/far_bar 轨迹相同；99 个文件 3,050 条 id 相同；植入 `POSE_TOLERANCE` 9、`window_pose` 的 `>=`→`>`、`PILLAR_ABOVE_U` 4.6、`view_near` 的 `<=`→`<` 都让 goldenP 变（91/3,796/237/6 行；最后一个要二进制精确的 8 px 距离才咬，61,741 行）；两轮 GPT（第二轮 0 条必须修）；预算 `teleport.py` 1,678→1,661、`Teleport` 888→886、`map_geometry.py` 368 |
| 10 | 走路规划 `walk_model.py`、`walk_plan.py` | 未开始 | 完整模拟走路（卡住、弱偏航、缩短的期限、边缘跳） |

审查建议做完第 5 阶段停下来评估一次可维护性。维护者 12-12 定了：第 5 阶段之后在干净的底子上重做走路的感知（快帧上的连续定位、起跳前的对准）；所以 4、5 阶段把感知和地图几何放进单向依赖、没有走路状态的模块。

- **B2 留下的件**（细节见提交说明）：没搬：`joystick_reach`/`_other_controls`/`REACH_*`/`FRAME_W/H`（`_other_controls` 函数内导入 `minimap`，在大环上）、pips 一族（测试打 `move.item_pips`/`move.PIP_SCORE` 补丁，要搬就同时改补丁目标并证明拦到同一批调用）、`actions.HUD_ROW_TEXT`、`account.Binding`/`read_slot` 等。
- **第 5 阶段**唯一的非逐字改动：`WorldMap.__init__` 不再自己找资源目录（`paths` 在大环上），`Teleport.world` 同一时刻传同一个值，两样都不给就 `TypeError`；留在 teleport 的：拖动常量、`POSE_TOLERANCE`、柱子的 `pillar_expected`/`pillar_window`、整个 `Teleport`；`test_android_tree` 打的 `android.teleport.blank_at`/`in_zone` 补丁照旧打 teleport（拦 `crystal_tree` 函数内的导入）。

## 第 9 阶段：探针拆分（第一百一十二～一百一十五任，已结束）

`scripts/android/probe.py` 的命令行是契约（子命令、选项、默认值、帮助、拒绝的消息和退出码、对控制器的调用顺序都不能变；守卫命令 hudtap/pagetap/layertap 能往真号上发点击）。3,734 → 1,088 行，拆成 `probe_taps`（593，触摸读数、抬手确认、`HudTap`/`PageTap`/`LayerTap`）、`probe_survey`（522，某页/功能的检查）、`probe_layers`（507，每页共用的读行和守卫帮手）、`probe_window`（166，只读）、`tool_recognizer`（447，CPU 推理开关）、`tool_runtime`（301，`Device`）、`probe_words`（276，只有常量）、`probe_geometry`（45）。
**方向规则**：只往下导入，函数内不导入探针模块；`replay.py` 只导入 `tool_recognizer`/`tool_runtime`，`runner.py` 只导入 `tool_runtime`；`probe` 再导出每个搬走的名字；`test_android_probe_split.py` 钉着。新检查：每页共用的进 layers，某页的进 survey，发点击的进 taps。补丁改目标（`TOUCH_MARKER`、`PARADISE_*`、`adb_touch_reading` → `probe_taps`；冻结墙钟两处都打）的证明和同一性见提交说明（`git log --grep "probe split\|stage 9"`）。
**学到的**：假件造在模块边界之外（`sys.modules` 里的假 `maa`/`runner`、假时钟、拒绝 subprocess）；`patch.object(模块, 名字)` 只拦从这个模块全局读的调用方，改目标要逐个改回旧目标证明会失败，不咬的写明不承重；改回旧目标可能碰设备，证明在 /tmp 检出、拒绝 subprocess 下跑；逆方向的读要么把帮手逐字下放，要么把函数留在上层，绝不函数内导入；基线里的测试文件一行不能加。

## 第 5 阶段后的评估（第九十三任，12-12）

`move.Walker`（当时 1,335 行）和 `_walk`（308）五个阶段没碰；感知调用直接写走路状态（`_first_look`、`_look` 写 `_bar_*`/`_air` 等）是感知重做的输入。建议过并已做：第 7 阶段 `WalkLimits`、测试变异机制。**不做**：不整体重写 `Walker`、页面流程或 runtime；不为降环改 `paths`/`device` 的形状；不动安全件；感知重做前不在 `_walk` 上打补丁（维护者 12-12）。

## 环：结束时的状态（第一百一十九任，`4cd1bb52` 上用 `tools/cycles.py` 量）

拆环到此结束（协调者 12-14）。剩下的每个环要么是定了不拆的安全依赖，要么小；**没有新理由不要重开**，有理由的先报协调者。

| 环 | 模块/边 | 为什么留着 | 最好的一刀（有理由时） |
| --- | --- | --- | --- |
| 核心 `account mailbox pages redeem runtime shop` | 6/13 | `pages → shop`：返回箭头前问商城的价格守卫（`shop_arrow_clear` 函数内 `shop.arrow_clear`/`shop.Stop`），安全依赖，**定了不拆**；`account → pages`（C2）：`identify`/`confirm_frame` 调 `pages.screen_now`（截图）和 `pages.refuse_duplicate_login`（「重复登录提醒」停止屏），是流程不是数据，**定了不拆** | 只拆 `pages → shop` 剩 `pages ↔ runtime` 2/2（发输入的路径，不动）；只拆 `account → pages` 或 `shop → mailbox` 剩 5/9 |
| `device paths target` | 3/4 | 拆就要搬停止路径的一端（`device.android_user_stop` ↔ `target.user_stop`，约 30 个调用方）和输入锁，**暂不拆**（刀 B） | 先 `paths → device`（`ANDROID_OUTPUT_DIR` 连那段「带 UID 的日志不进 debug/」注释逐字下放到 paths，隐私件）和 `UnsupportedInput` 下放叶子，剩 device↔target 2/2；`map_places.place_names` 函数内的 `from android.paths import RESOURCE_ROOT` 量过不成环 |
| 页面任务 `daily dig jihua lookbook monster photo realm wish_scan` | 8/18 | 枢纽 `daily`（到 jihua/lookbook/monster/photo/wish_scan 每条都在环上）；小环，没有安全理由要拆 | `realm → daily`（`sent_on_earlier_day`，记录帮手）一刀剩 6/10；`daily → dig` 是 `dig.guarded`（守卫，不搬） |
| 星海 `crystal_route crystal_scan crystal_tree crystal_walk teleport_look` | 5/8 | 小环，走路线冻结（维护者 12-12：感知重做前不在走路上打补丁） | `teleport_look → crystal_route` 一刀剩 3/4 |
**拆环各刀的语义差别**（审查都确认今天没有读者）：
- 以前函数内导入是调用时读上层模块的属性，现在导入时绑定叶子的对象：以后打在 `move.QUEST_MIN_DISTANCE_M`、`teleport.DOTS`、`move.STICKY_CLEAN_FRAMES`、`move.PING_PLACE`、**`account.scrub`/`account.uid_shaped`/`account.record_path`** 上的补丁拦不到叶子的读者——要打就打叶子（`uid_scrub.scrub`）或读者自己的名字（`runtime.redact`、`messages.scrub`）。搬走的函数、类的 `__module__` 都变了（没有地方依赖）。
- 钉住的测试：`test_android_stop_path.py`（target → session）、`test_android_hud_layout.py`（account → move，8 条）、`test_android_glyph_places.py`（四模块环，10 条）、`test_android_uid_scrub.py`（C1，10 条：同一对象、只定义一次（`device.ACCOUNTS_DIR` 是以前就有的副本）、叶子的导入、没有读者从 account 或在函数内拿这些名字、种子语料经每个读者都过抹除、7 个读者绕过和 3 条削弱规则都咬）。

## 第 8 阶段：页面等待（第一百二十任，已结束）

daily、monthly 的两份 `wait_state` 合成 `page_wait.wait_state(rt, what, done, source, *, look, stop, transition, seconds, allowance, found)`；两页各自是薄包装（自己的 look、Stop、超时 daily 6/monthly 5、allowance、谓词），签名和调用方不变；`patch.object(daily/monthly, "look")` 照旧拦得到。差别表和同一性见提交说明。
**设备上要看的（页面线下次有设备时）**：每日灵感（奇想日历 → 卡片 → 每日灵感，含一次切页签）和奇迹之旅（HUD 快捷 → 页面，含一次切页签）各打开、停稳一次；看日志里没有「…时出现了不该出现的画面」「…超时」，领取照常。离线证明覆盖了脚本化的帧序列，真帧的时序没有在设备上跑过。

## 大测试文件拆分（第一百二十一任起）

**做法**（以后拆别的大测试文件照这个；第一百二十二任补：模块级 `exec(COMPOSE)` 绑的名字 `map.py` 的闭包看不到，用 `undef.py` 找，exec 跟它的读者走或在支持模块里执行、读者按名字导入；不绑名字的模块级语句（往字典里加帧）跟它改的对象走；只被就地改的模块级列表进支持模块仍是一个对象）：先用脚本出图（每个类的行范围和测试数、每个模块级名字被哪些类读——传递闭包、`setUpModule`/`setUpClass`/`global`、`__file__`/路径、子进程脚本、补丁打在测试模块自己上的），分组到 `test_android_<旧名>_<主题>.py`（每个 900 行以下）；只被一个组读的帮手跟着读者走，被几个组读的逐字进 `android_test_support/<旧名>_*.py`；按行范围剪（每个语句连同正上方的注释，旧顺序，脚本断言旧文件每个非空行恰好落一次），每个新文件的头是新说明 + 旧的 sys.path 几行逐字 + 旧导入行收窄到 symtable 说读作全局的名字。
- 互相引用的测试类（`ItemPipsTests`、`UnstuckJumpTests` 读 `FloatStepTests.ROUTE`）必须同文件：导入别的测试文件既是 TEST_IMPORT，又会让 unittest 把导入的类再收集一遍。
- 模块夹具：`setUpModule` 只在支持模块里定义一次，各文件按名字导入（unittest 按测试类所属模块执行它，并和那个模块的 `addModuleCleanup` 配对），`test_<旧名>_split.py` 钉住（只读源码，不导入测试文件）。
- 身份：`Class.method` + 结果（模块名按设计会变）；走路轨迹用 `.build/refactor/l121/tools/trace_move.py`（l98 `trace.py` 加多模块：几个模块合成一个套件、按类名排序，即 unittest 对单个模块的顺序）。

**拆成的文件**（move `725024ac`：旧 6,115 行、51 个测试类 + 4 个帮手类、403 条；teleport、daily 见表中的分隔行）：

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
| **teleport**（`b803a642`；旧 3,078 行、13 个类、169 条） | | | |
| `test_android_teleport_map.py` | 779 | 37 | 地图读数：真地图裁块上的定位/地形/缩放、加载画面、到达横幅、小地图确认、缩小、卡片箭头模板、真 MaaFramework 节点（子进程）。模块级 `exec(COMPOSE)` 在这里：它绑的 `compose`/`FRAMES`/`cv2` 只有这几个类读 |
| `test_android_teleport_flow.py` | 1,091 | 64 | 脚本地图上的传送流程（`TeleportFlowTests` 1,030，基线条目；`SeaWorld`） |
| `test_android_teleport_route.py` | 765 | 37 | 星海水晶路线（`RouteTests` 449、`route_run` 81，基线条目；`FakeMap`、档位）、传送后的看（`TeleportLookTests`，和路线共用 `reports`） |
| `test_android_teleport_bell.py` | 543 | 31 | 路线的铃、入口（任务、开发入口） |
| `android_test_support/teleport_fixtures.py` | 53 | — | 共用的 `WORLD`（一个对象）、账号替身 `Accounts`/`ACCOUNT`/`CONFIRM_FRAME`、`SAFE_NOON`/`DAY`、唯一的 `setUpModule`；脚本地图的假件仍在 `android_test_support/teleport.py` |
| `test_android_teleport_split.py` | 122 | 5 | 钉拆分（照 `test_android_move_split.py`） |
| **daily**（`7a6d7863`；旧 2,101 行、9 个类、84 条；没有模块夹具，所以没有钉住测试） | | | |
| `test_android_daily_flow.py` | 1,090 | 51 | 脚本游戏上的整趟 `daily.run`（`FlowTests` 1,031，基线条目） |
| `test_android_daily_settle.py` | 441 | 12 | 结算待领记录、读领取结果（`ClaimReadTests`、`SettleTests`） |
| `test_android_daily_page.py` | 427 | 21 | 页面读数（看、分数）、入口、可选步骤、退回 |
| `android_test_support/daily_game.py` | 287 | — | 合成的页面（`exec(COMPOSE)` 在这里执行，它绑的 `page`/`layer`/`logger` 等从这里按名字导入）、`FRAMES` 和导入时加的「xinghai lit」帧、`Game`、`play`/`saved`、`CURRENT`（一个列表，`play` 就地改）、`RecordsMixin` |
| `test_android_dig_flow.py` | 708 | 42 | dig（`db3e424f`）：脚本游戏上的整趟（入口、还在挖的队列、一键收获的点和记录）：`FlowTests`、`RunningTests`、`HarvestTests` |
| `test_android_dig_choice.py` | 568 | 35 | 收获选择和再次挖掘（花钱的点、它的记录和检查）、p7-dig 审查各轮（`ChoiceTests`、`ReviewRound1/2/3Tests`、`NarrowReviewTests`） |
| `test_android_dig_settle.py` | 473 | 27 | 一步自己的等待里重读（没读出、淡入的帧），每次点仍要两帧都对（`SettleTests`） |
| `test_android_dig_page.py` | 380 | 12 | 页面读数（classify、view）、入口、资源节点、真 MaaFramework 节点（子进程） |
| `test_android_weekly_flow.py` | 721 | 46 | weekly（`4b281960`）：脚本商店上的整趟（售罄周、停）、3.0 的进入（暗 HUD、加载、左栏滑到甄选礼包）、捷径、回 HUD |
| `test_android_weekly_claim.py` | 786 | 37 | 领免费礼包（商品详情、确认、待领记录）和步内重读（`ClaimTests` + `SettleTests`：后者读前者的 `run_claim`，同文件） |
| `test_android_weekly_cards.py` | 377 | 15 | 卡片读数（状态、设备上的商品详情和可领卡、3.0 礼包列表） |
| `test_android_weekly_swipe.py` | 536 | 28 | 滑动起止点（间隙、价格带）、`pages.swipe_on_page`、weekly 审查第 1 轮的拒绝、资源节点 |

**数（move）**：大小基线 82 → 81 条（删 `file …test_android_move.py 6115`；`DevEntryTests 541`、`Game30LinkTests 433` 只改路径）；导入基线 45 不变。墙钟（本机，锁下）旧文件 21.6 s → 八个文件 25.4 s（多 8 次进程启动；`DevEntryTests` 一个文件占 19.7 s）。CI：八个新名全在 macOS 的 `[m-p]` 分片（8330058a 时 3m30；慢的是 q-z 8m32，不受影响）；Windows 一步逐文件。
**感知线的记录器**：l98–l111 的 `chartr.sh`/`char.sh` 写的是 `trace.py test_android_move` —— 旧文件没了。改用 `.build/refactor/l121/tools/trace_move.py test_android_move_walk,test_android_move_hud,test_android_move_game30,test_android_move_frames,test_android_move_float,test_android_move_float_plan,test_android_move_terrain,test_android_move_dev 输出`（同样的 `SNAP`、`TRACE_ROOT` 环境变量；在旧树上给 `test_android_move` 也能跑），输出和旧的逐字节相同；比对旧基线时旧树用 l98 `trace.py` 或同一个脚本都行（两者输出相同）。
**数（teleport、daily）**：大小基线 81 → 80 → 79 条（删两条文件条目；`TeleportFlowTests 1030`、`RouteTests 449`、`route_run 81`、daily `FlowTests 1031` 只改路径）；导入基线 45 不变。墙钟（本机，锁下）teleport 19.6 s → 20.9 s（map 18.8 s 含真框架子进程）。CI 分片：四个 teleport 新名在 macOS 的 q-z 分片（旧文件 42.5 s → 四个文件 + split 59.0 s，分片总时长 11m07 → 11m03）；三个 daily 新名在 [d-l] 分片（旧文件 29.9 s → 三个 30.3 s，分片 7m19 → 7m16）；Windows 一步逐文件。
**记录器**：teleport 轨迹用 `.build/refactor/l122/tools/trace_tp_multi.py test_android_teleport_bell,test_android_teleport_flow,test_android_teleport_map,test_android_teleport_route 输出`（`TRACE_ROOT`=检出；在旧树上给 `test_android_teleport` 也能跑，和 l98 `trace_tp.py` 的输出逐字节相同，7,356 行）；l116–l119 `char.sh` 里的 `trace_tp.py test_android_teleport` 要换成它。daily 没有轨迹记录器读它。
**`test_android_probe.py` 没拆（2,636 行）。`GuardedTapTests` 拆类的计划（第一百二十四任，只有计划，协调者定）**：图 `.build/refactor/l124/map-gt.txt`（每个方法的行、用到的命令、读的 self/模块名）。类 1,901 行 83 条；帮手都是实例方法（`setUp`/`tearDown`、`hud`/`page`/`run_tap`/`hudtap`/`pagetap`/`layertap`/`clicks`/`log_text`/`assert_no_ocr_text`/`assert_refused`/`run_refusals`/`survey_targets`/`modal`/`node_tap`，各被 1–46 个测试读）和按守卫的夹具。提议：共用的实例帮手和 `setUp`/`tearDown` 逐字进支持模块里的 mixin `GuardedTapCase`，连同只有守卫测试读的模块件（`TouchController`、`FakeFrame`、`FakeRecognizer`、`READINGS`/`FREE`/`LIFTED`、`SHOP_POINT`、`SECRET`、`TASK_TAB`、`CHOICE_TITLE`、`FROZEN_DT` 等，约 170 行）；按守卫分六个类（行号是旧文件的），方法名和方法体逐字，旧→新一对一：hudtap（809–1061，21 条 233 行：触摸标记、抬起恢复、期限、SIGTERM、bgcheck）、pagetap（1065–1311 + 2385–2516，21 条 354：标签、节点、调查目标、返回箭头、redeem 目标）、标签守卫（1761–2112 + 2143–2176，10 条 376：秘境、共鸣商店、皇冠、搭配、快速挑战）、layertap（签到、详情、秘境取消/溢出、皇冠列表关闭、奖励层，15 条 325）、挖掘（dig 守卫、一键收获、dig-confirm 和 `choice`，7 条 253）、命令行（2327–2383 + 2520–2632，9 条 163：purpose、标记、设备锁、非 ASCII、runner 锁），合计 83。
提到这个类的：大小基线一条（删；六个类都在 400 下，不加）、`test_android_probe.py:278` 的注释、本文件、p3 对照表（历史，不改）；结构变异和 CI 过滤都不提它。证明：方法名多重集旧新相同（83）、按方法名比的结果相同、类名映射表一对一、逐字检查；结构变异今天没有打在 probe 上的，另在 `probe_taps` 的守卫上植入故障（去掉禁词检查、去掉两帧比对、去掉 purpose 检查），旧新失败的方法名集合相同。之后可再按文件拆（`ProbeTests` + 共用约 600 行一个文件，守卫类分两三个文件），文件条目 2,636 也删。**看法**：值得，一任能做完（拆类和拆文件可以分两次推）：去掉最大的测试类和最大的测试文件条目，守卫测试按守卫找得到；风险是 mixin 的 `setUp`（冻结时间、临时目录、补丁）必须原样，由结果相同和植入故障兜住。

## 剩下的候选（协调者 12-14 的顺序）

1. `runtime.AndroidRuntime`（1,005）的帧源：**不做**（协调者 12-14：只省约 35 行；把 `_capture` 的标记段搬进 `device.py` 是改发送路径的形状，没有设备测试不允许）。第一百二十三任的完整计划（帧时钟归谁、可交给只读帧源的、补丁和替身、同一性）在提交 `f8e6b63f` 的这一节。
2. `move.Walker`（1,292）/`_walk`：等感知重做的设备结果（维护者 12-12：重做前不在走路上打补丁）；之后第一刀是把 `_anchor`/`_lift_at`/`position` 收进 `walk_track` 的跟踪对象，`_walk` 只读它。
3. `crystal_scan.Scan`（803）：**`choose` 不拆**（协调者 12-14 06:30）：它不是排序，是整段选路流程，读卡、传送、枢纽位置守卫、`run.ring`、每次按铃后的读卡和 Stop、附加按铃的上限（`cr.EXTRA_PER_RUN`、`record.extras(day)`）交错在一起；真正的排序早就是纯的，在 `crystal_markers`（`Choice.outcome`/`complete`、`steer`、`classify`）。要降 `Scan` 的 803 行，先看 `window`（108）/`zoomed`（68）里有没有纯读图的部分。`Teleport`（886）剩下的方法都带发送或等待（`send`、`clean_hud`、`hud_pair`、`open_map`、`region`、`center`、`await_hud`、`_transport`、`card`、`leave`），没量过别的切法。
4. 还在基线里的大测试文件（同样按类逐字拆，先出图）：`test_android_actions.py` 1,961、`test_android_backend.py` 1,855、`test_android_gesture.py` 1,844、`test_android_mailbox.py` 1,427、`test_android_redeem.py` 1,336、`test_android_realm.py` 1,289、`test_android_core.py` 1,285；`test_android_probe.py` 见上（先定 `GuardedTapTests` 拆类）。
5. `shop.py`（1,583，页面任务最大的产品文件；第一百二十四任只出图 `.build/refactor/l124/map-shop.txt`、`shop-patches.txt`）：**没有值得搬的纯读叶子**。282–713 的读图函数和守卫交错：`price_zones`、`arrow_clear`/`recovery_arrow_clear`（`pages → shop` 的返回箭头守卫）、`forbidden_zones`、`points_clear`/`column_points_clear`、`choose_swipe`/`choose_column_swipe`（滑动避开价格）、`gap_clear`/`column_gaps`（左栏滑动起点）、`card_zones`/`card_point`/`card_ready`、`detail_refused`/`DETAIL_DANGER`/`detail_confirm`；`read_card`/`band_reading`/`corner_glyph`（`PRICE_CHARS`）判「免费」= 领取守卫，也不能动。不碰守卫的只有画面差分（`_grey`/`list_diff`/`movement`/`_column_grey`/`column_diff`/`column_movement`，约 30 行）和页签颜色（`_share`/`tab_gold`/`tab_violet`/`tab_look`，约 15 行）；`tab_state`/`gifts_tab` 被 `label_unread`/`tab_reachable`（页签点的门）读。搬了 `shop.py` 只到约 1,530，仍远超 700。测试补丁 `patch.object(shop, …)`：`tell_account`、`keep_frame`（2）、`sent_inputs`、`read_gifts`、`data_root`、`column_points_clear`（weekly 测试、exchange、`android_test_support/weekly.py`）；`exchange` 用 `shop._overlaps`（导入基线 private 条目）。

## 没动的怪处（交给协调者，不在搬代码时修）

0f. teleport 柱子：搬走的函数体现在在 `map_geometry` 里找全局名，给 `teleport.POSE_TOLERANCE`/`agrees`/`DRAG_TOLERANCE` 等再导出名重新赋值不再影响它们（和第 5 阶段的名字一样；今天没有任何补丁这样做，两轮审查都确认）。
0e. 测试拆分：`scripts/android/compare_port.py` 按名字拼出旧的 `test_android_teleport.py`（P4 的历史对比工具，不在 CI；对比一棵还有旧文件的树会报「只在旧树」）；`docs/android-p4-comparison.md` 的历史表、计划文档里的旧名（teleport 5 处、daily 4 处、move 若干）不改；两个钉住测试（`test_android_move_split.py`、`test_android_teleport_split.py`）接受写在 `if False:` 下的 `setUpModule` 导入（GPT 第一百二十二任的可选意见：要求它是顶层语句即可补上）。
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
21–33. 第 5、7、9 阶段审查记下的小项（都 0 条必须修：一个中间提交超基线两行但推上去的头是绿的、`__module__` 变了没人依赖、`walker_factory` 自管 limits、`WalkLimits` 拒绝 NaN/inf/≤0/bool、几处 docstring 和说明写旧位置、`probe.py` 没人用的导入等）；原文在 `git show f2f8c578:docs/android-handover-refactor.md` 的「没动的怪处」第 21–33 条。
34. 测试拆分 1 审查记下（0 条必须修）：`scripts/android/compare_port.py` 的 P4 对照表仍按 `scripts/test_android_{name}.py` 拼出 `move`（历史上的移植对照工具，新侧读工作树：拆分后它报旧文件「只在旧侧」，八个新文件不在清单里；两侧都给 HEAD 会 `CompareError`）——改它的表是改一个与拆分无关的工具的行为，没动，要不要把这个历史对照限定到拆分前的版本由协调者定。八个文件各自重复旧的 sys.path 两行和「Runs on any OS」那段说明（无害：路径解析不变）。`HUD_TEXT` 等元组里的坐标是列表（可变），没有测试改它们。`test_android_probe.py` 2063–2067 行按路径加载 `test_android_lookbook.py`（8330058a 就有；`check_imports` 明确不管按路径加载）。

## 检查（CI 里两个工作流都跑，在 UID 检查之后）

- `scripts/android/check_budgets.py`：`agent/android/`、`scripts/android/`、`scripts/android_test_support/`、`scripts/test_android_*.py` 的大小预算（产品文件 700 行、测试文件 1200、函数 80、类 400；嵌套函数和方法各自算，`def` 行到最后一行，不算装饰器）。基线 `scripts/android/budgets_baseline.txt` 只能变小：新违规失败、变大失败、变小但没降基线失败、已经不违规但没删失败。
- `scripts/android/check_imports.py`：`agent/android/*.py` 的导入图（函数内的导入也算）。三类实例：`cycle A B`（这条边在导入环上）、`library A B`（库模块导入任务模块）、`private A B._x`（任务模块用另一个任务模块的私有名）。基线 `scripts/android/imports_baseline.txt` 只能删。每个模块都要在 `TASKS`/`ENTRIES`/`LIBRARY` 里恰好出现一次，新模块先归类。
- **`check_imports.py` 拒绝什么、看不到什么**（协调者 12-12：检查器自己不能变成它要管的东西——它自己 451 行、最长函数 66 行，不在基线里）。直接拒绝、不能进基线：`agent/android/` 下的子包；没归类或归类了却不存在的模块；任何提到 `import_module`/`__import__` 这个名字（导入、调用、存进变量）而 `DYNAMIC_EDGES` 没有条目的模块。按 Python 的作用域解析（不拒绝）：函数内导入的别名、内层遮住外层、参数、推导式变量、`global`/`nonlocal`、默认值/装饰器/基类在外层作用域求值、同一作用域里条件导入的几个模块都算。曾考虑「同名既绑模块又绑别的就拒绝」这种更保守的规则：今天的产品代码里有 5 处合法的这种写法（`crystal_route` 的 `accounts`、`crystal_scan`/`crystal_tree` 的 `cr`、`runtime` 的 `gesture`、`walk_probe` 的 `steer`），拒绝就得改产品代码，所以没用。**明知看不到**：赋值别名（`r = realm` 后 `r._x`）、`getattr(realm, "_x")`、推导式里的海象赋值、`exec`、类体里的名字在其方法中可见这种非 Python 语义的写法。
- **TEST_IMPORT**（第八十七任，没有基线，出现就失败）：任何 `scripts/test_android_*.py` 导入另一个测试文件（导入写在哪一层都算，也包括字符串里子脚本的导入，见上）。共用的东西放进 `scripts/android_test_support/`。`check_cpu_inference.py` 也扫这个目录。
- **更新基线**：代码变小以后跑 `python -B scripts/android/check_budgets.py --update`（或 `check_imports.py --update`），把基线的变化一起提交。`--update` 遇到新增或变大会拒绝写；确实要放行（比如把大函数原样搬进新模块）时加 `--allow-growth`，基线的 diff 就是要审查的例外，提交说明里写理由。
- 基线经过：第一百二十四任之后：大小 77 条（`test_android_dig.py`、`test_android_weekly.py` 两条文件条目删了，无改名），导入 45 条。第一百二十三任之后：大小 79 条（`teleport.py` 1,661、`Teleport` 886），导入 45 条。第一百二十二任之后：大小 79 条（`test_android_teleport.py`、`test_android_daily.py` 两条文件条目删了，四条类/函数条目改路径），导入 45 条。第一百二十一任之后：大小 81 条（`test_android_move.py` 那条删了，两条类条目改路径），导入 45 条。第一百二十任之后：大小 82 条（`daily.py` 1,379），导入 45 条（`page_wait` 归 LIBRARY）；环不变。 第一百一十六任之后：大小 82 条（不变），导入 77 条（`task_context` 归 LIBRARY）。第一百一十七任之后：大小 82 条（`move.py` 3,910），导入 66 条。第一百一十八任之后：大小 82 条（`move.py` 3,835、`teleport.py` 1,678），导入 58 条（`name_glyph`、`map_places` 归 LIBRARY）；环：核心 9/26、页面 8/18、星海 5/8、`device paths target` 3/4。第一百一十九任之后：大小 82 条（降 5 条：`Scan` 803、`AndroidRuntime` 1,005、`redeem.py` 948、`runtime.py` 1,124、`input_text` 95），导入 45 条（`uid_scrub`、`account_paths` 归 LIBRARY）；环：核心 6/13、页面 8/18、星海 5/8、`device paths target` 3/4。 12-12 的基线（第九十四任之后：大小 82 条，`test_android_move.py` 6,118 → 6,116；导入 132 条；`walk_limits` 归 LIBRARY。第九十三任之后）：大小 82 条（第 5 阶段 `teleport.py` 1,999 → 1,706；`move.py` 4,519 → 4,354（4a）→ 4,101（4b）；`gesture.py` 882 → 870），导入 133 条（第八十九任 156 → 134，叶子那步去掉 `cycle gesture __init__`；B2 后 132 条，去掉 `cycle move account`，`move.py` 4,101 → 4,026，`actions.py` 719 → 715；剩环上的边、`pages → shop`、`private exchange shop._overlaps`；第 5 阶段不变，`map_geometry` 归 LIBRARY）。

## 工具（不在仓库里）

- 第一百二十四任：`.build/refactor/l124/`：`split_dig.py`/`split_weekly.py 旧树 新树`（l122 `split_daily.py` 改的：相邻语句保留旧的空行、长导入折行、单行不加括号）、`guards2.py`/`guards_w.py`（按名字和源码挑守卫测试，`guards2-dig.txt`、`guards-weekly.ids`）、`gtmap.py 文件 类`（类内方法图，`map-gt.txt`）、`shopmap.py 产品文件`（`map-shop.txt`）、`map-dig.txt`/`map-weekly.txt`、`cmpids.py`、`verbatim.py`、`runall.sh`/`idsall.sh`/`checks.sh`/`hjob.sh`（owner lead 124）、两轮审查提示和结果。分离检出 `/tmp/l124-{old,new,wnew}`。
- 第一百二十三任：`.build/refactor/l123/`：`tools/goldenP.py 输出`（`S4ROOT`=检出，`PYTHONHASHSEED=0`）、`tools/cut1.py`（第一版的剪切，后按审查改过）、`char.sh 树 标签`（goldenP、goldenC、teleport 四文件、走路八文件 + steer_chain + route_resume、far_bar、steered，比对时 golden 抹地址和检出路径、far_bar 抹时间）、`chain-old.sh`/`chain-new.sh`、`runall.sh`/`idsall.sh`/`checks.sh`/`hjob.sh`（owner lead 123）、`map-tp.txt`、`map-rt.txt`/`rt-patches.txt`/`rt-callers.txt`（候选 1 的图）、两轮审查提示和结果。分离检出 `/tmp/l123-{old,new}`。
- 第一百二十二任：`.build/refactor/l122/`：l121 的工具改成 teleport 用（`split.py`/`groups.py`、`split_daily.py`、`verbatim.py`（也查旧文件每个语句恰好落一次）、`plant.sh`（钉住测试的 9 个植入故障））、`cmpids.py 旧 新 前缀`（按 `Class.method`+结果比拆分的文件，其他文件逐行）、`tools/trace_tp_multi.py`、`traces.sh`、`chain.sh`/`dchain.sh`、`wt.sh`（墙钟）、`hjob.sh`（owner lead 122）、`map-daily.txt`/`map-probe.txt`、两轮审查的提示和结果。分离检出 `/tmp/l122-{old,new,dnew}`。
- 第一百二十一任：`.build/refactor/l121/`：`map.py 文件`（顶层语句、类的测试数、每个帮手被哪些类读）、`groups.py`（分组表）、`split.py 旧树 新树`（按行范围剪 + 断言每行落一次 + symtable 收窄导入）、`verbatim.py`、`globals.py`（导入了没读的）、`undef.py`、`tools/trace_move.py`（多模块走路轨迹）、`traces.sh`、`plant.sh`（拆分测试的 9 个植入故障）、`walltime.sh`、`hjob.sh`（owner lead 121）、`runall.sh`/`idsall.sh`/`checks.sh 基准 [树]`、审查提示和结果。分离检出 `/tmp/l121-{old,new}`。
- 第一百一十五～一百二十任：`.build/refactor/l115/`…`l120/`（l120：`rec.py`/`summ.py`/`trace.py 树 测试文件 输出`（sys.setprofile 记调用）、`plant*.py`；`goldenS.py`、`cutC1.py`、`sim.sh`、`plant*.sh`、`oldchain.sh`/`newchain.sh`、`char.sh 树 标签`（走路、传送、far_bar、steered 轨迹；far_bar 比对要抹掉 `datetime(…tzinfo=utc)` 和 ISO 时间）、`goldenA.py`、`pin9.*` 等），各目录脚本头一行说用法。
- 更早的（l112–l114 的 `pin9.py`、`tracetests.py`、`verbatim.py`、`freenames.py`、`pmap.py`、`users.py`、`dep3.py`、`wdump.py`；l94 的 `pin7.py`、`golden4.py`、`goldenB2.py`、`goldenC.py`、`cycles.py`、`largest.py`、`mv.py`/`cut.py`、`deps.py`、`ids.py`、`before.sh`、`gtrace.py`、`walktrace.sh`/`trace_both.sh`）都在 `android-speed` 工作树 `.build/refactor/l9x…l114/` 下，各目录的脚本头一行说用法；`/tmp/l9x-old…/tmp/l114-*` 是各任的分离检出（链上 `.venv`、`maafw`）。**zsh 不拆分变量，名字表用 `$(cat 文件)`**；`golden4` 要 `PYTHONHASHSEED=0`，比对时抹掉 ` at 0x…` 和检出路径。

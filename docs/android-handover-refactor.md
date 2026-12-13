# 安卓重构线交接（2026-12-12 起，第八十五任开线）

**现状（12-12 23:0x，第九十四任）**：第 0–5 阶段、两个叶子、第 7 阶段（`WalkLimits`）、测试变异机制（AST 结构变异）完成并推上去；重做感知之前还剩一件：第 6 阶段里的 `DiagnosticIo` → `walk_diagnostics.py`（范围见「如果协调者说继续」）。

**第九十五任（12-12 23:42）**：`DiagnosticIo` → `walk_diagnostics.py` 推了（`e2af68dc`；68 个文件 2,693 条 id 相同，golden4、走路/传送轨迹相同；改目标的补丁其实是 4 处：teleport 2、crystal_choice 1、walk_limits 1，改回旧目标时 teleport、walk_limits 失败，crystal_choice 那处本来就不承重——真类写进临时目录）。重做感知前的三件都做完；本线其余（8、9、`crystal_dev`/`run_product`、拆核心环）可以等；感知重做的现状见 [`android-handover-perception.md`](android-handover-perception.md)。

维护者 12-12：「以后中频让 gpt 6.3 astra review 代码架构方面能优化也优化吧 别搞成屎山代码」。依据是 12-12 对 `4dfaf918` 的一次 GPT-6.3-Astra 架构审查（诊断、十个阶段、不能动的安全件、约定、十项小改）。审查原文不在仓库里。各阶段的审查结论和逐任经过在提交说明里（`git log --grep "review round"`）。

**第一百一十二任（12-13 晚）**：第 9 阶段（探针拆分）第 1 部分推了：设备管道 → `scripts/android/tool_runtime.py`，runner/probe 环消失（见「第 9 阶段」）；第 2–4 部分整块交接，下一任从第 2 部分（`tool_recognizer.py`，去掉 replay/probe 环）开始。
**第一百一十三任（12-13 晚）**：第 9 阶段第 2 部分推了（`34e0f97e`、审查记下项 `b484c510`）：识别代码 → `scripts/android/tool_recognizer.py`，replay 不再导入 probe，replay/probe 环消失（见「第 9 阶段」）。第 3 部分没开始，整块交接；**照原建议切会出新环**（见「剩下的部分」第 3 条），下一任先定切法。

## 规则（每一阶段都一样）

- **只搬不改**：同一个提交里不顺手修行为；看到的怪处记在下面「没动的怪处」，交给协调者。
- **先定性再搬**：搬之前在旧布局上记下每个受影响测试文件的测试 id 和结果，以及代表性模拟走路的完整轨迹（手势记录器的每次调用、假时钟读数）；搬完同样的 id 全过、轨迹逐字节相同。不删、不改名、不放松任何测试；提交说明写每个文件的测试数。
- 审查第 3 节的安全件不改形状：`pages.tap_on_page`/`tap_on_layer`/`swipe_on_page`/`Teleport.send`、`AndroidRuntime._dispatch_touch`/`gesture.perform`、`test_android_isolation.py`、`actions.read_screen`/`pages.nothing_recognised`/`move.first_frame_rule`、`account.Binding`/`claim_records.PendingRecord`/`crystal_route.BellRecord`、`android_run.rs`；`fast_frames.py`、`shell_pipe.py` 不动。只有 `runtime.py`、`gesture.py` 发输入，新帮手不发。
- 注释：搬代码时，带编号的事故经过只有在 `docs/android-support-plan.md` 同一风险号下已有同样叙述时（grep 确认）才可缩成「不变量、单位、证据范围、风险 N」，否则原样保留。
- **基线一条都不许变大**（协调者 12-12 15:2x：两行也不行，不用 `--allow-growth`）。搬代码让某个文件变大时，从这个文件里找一个真正属于 `android_test_support/` 的件一起搬出去（同样核对 id 和结果），不能靠删空行、并语句；实在找不到可搬的，先问协调者。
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
| 8 | 页面等待 `page_wait.wait_state()`（只 daily、monthly） | 未开始 | 脚本化无效帧、淡入、超时边界 |
| 9 | 探针拆分（`tool_runtime.py`、`tool_recognizer.py`、`probe_survey.py`，去掉 runner/probe、replay/probe 循环） | 第 1 部分 `ebd627b9`、`8066b3b6`、审查记下项 `13b2eab9`（第一百一十二任）；第 2 部分 `34e0f97e`、审查记下项 `b484c510`（第一百一十三任）；第 3–4 部分未开始 | `pin9.py`：参数树（17 个子命令的帮助原文、默认值）、162 个 `main()` 用例的拒绝类别和控制器调用顺序（假 maa 包、假锁、假时钟）旧新相同；`test_android_probe`/`test_android_replay` 假控制器调用轨迹逐字节相同；全部测试文件 id 相同；新 `test_android_tool_runtime.py` 3 条 |
| 10 | 走路规划 `walk_model.py`、`walk_plan.py` | 未开始 | 完整模拟走路（卡住、弱偏航、缩短的期限、边缘跳） |

审查建议做完第 5 阶段停下来评估一次可维护性。维护者 12-12 定了：第 5 阶段之后在干净的底子上重做走路的感知（快帧上的连续定位、起跳前的对准）；所以 4、5 阶段把感知和地图几何放进单向依赖、没有走路状态的模块。

### B2 留下的件（第九十二任查过，原因如下）

1. `joystick_reach`、`_other_controls`、`REACH_STEP`、`REACH_EDGE_PX`、`FRAME_W/H` 留在 move：`_other_controls` 函数内 `from android.minimap import CENTER, RADIUS`，`minimap → paths` 在大环上。要搬先把 `minimap.CENTER/RADIUS` 的来源理清（是不是 `navigation.models` 的 `MINIMAP_CENTER/RADIUS`）；`patch.object(move, "joystick_reach")` 的调用方（Walker、RuntimeIo）都在 move。
2. pips（`ITEM_PIPS`、`PIP_*`、`item_pips`、`pips_mask`、`pips_only`……）留在 move：测试打 `move.item_pips`、`move.PIP_SCORE` 补丁，调用方在 move。要搬就同时把补丁目标改到新模块并证明拦到同一批调用。
3. `PING_FORM`、`PING_PLACE`、`BLOCK_REGIONS` 留在 move（`account` 函数内从 move 导入 `PING_FORM`、`PING_PLACE`、`HUD_REGIONS`、`_inside`）；`BLOCK_PX` 那段长注释留在 `PING_FORM` 上面（它也管 PING），walk_contacts 里 `BLOCK_PX` 上只有一行指过去的注释。
4. `actions.HUD_ROW_TEXT` 留在 actions（导入时由再导出的 `HUD_LABEL_ROW` 算出）；`account.Binding`、`_uid_text`、`in_footer`、`read_slot`、`SLOT`、`slot_read` 都没动。

### 第 5 阶段做了什么、留下什么（第九十三任）

- 唯一的非逐字改动（协调者 12-12 20:4x 选的 C，单独一个提交在搬之前）：`android.paths` 在大环上，`map_geometry` 一导入它就进环，所以 `WorldMap.__init__` 的默认资源目录（`_resource()`）留给调用方；全仓只有 `Teleport.world` 靠默认，改成同一时刻传同一个值；两样都不给就 `TypeError`（`test_android_map_geometry.py` 测着）。
- 留在 teleport：`TARGET_ZONE`、`DRAG_MS`、`DRAG_HOLD_MS`、`DRAG_GAIN`、`DRAG_SETTLE_S`、`MAX_DRAGS`、`POSE_TOLERANCE`（流程和发送用的）、`_resource`、柱子的 `pillar_expected`/`pillar_window`（不在审查范围）、整个 `Teleport`（`send`、`located`、`view_of`、`center` 和它决定拖动的闭包）。
- 补丁：`EDGE_COVER`、`LOCATE_MIN` 只有搬走的代码读，测试改打 `android.map_geometry.*`；`test_android_tree` 打的 `android.teleport.blank_at`/`in_zone` 拦的是 `crystal_tree` 函数内从 teleport 的导入（那几条测试用假地图，不经过 `plan_drag`），照旧打 teleport。

## 第 9 阶段：探针拆分（第一百一十二任起）

`scripts/android/probe.py` 是开发工具，产品不依赖它，但它的命令行是契约：每个子命令、选项、默认值、帮助文字、拒绝（消息和退出码）以及对控制器的调用顺序都不能变。

**同一性工具**（`android-speed` 工作树 `.build/refactor/l112/tools/`，不在仓库里）：
- `pin9.py 检出 输出`（`python -I -B`）：在 `sys.modules` 里放假的 `maa` 包（`AdbController` 记录每次调用、`Tasker` 的静态设置）、假 `runner`（设备锁永远是假的，`lock: busy` 时抛 `RunnerError`）、假时钟（`time.monotonic/perf_counter/time/sleep`），`subprocess` 一律拒绝（绝不调真 adb）；不打 probe 内部的任何补丁，所以搬到哪个模块都照样拦得到。(a) 整棵参数树：主解析器和 17 个子命令的 `--help` 原文、每个 action 的默认值/类型/choices/required/help、互斥组、`func` 名；(b)(c) 162 个 `main()` 用例连同控制器调用顺序：info/capture/tap/swipe/key/text/shell/steps/gesture 真跑到假控制器；拒绝类别：连接失败、首帧失败、分辨率（0×0、竖屏、4:3）、焦点不在游戏、shell 读不到、`--purpose` 空/8 位数字、时长越界（hold、after-ms、swipe duration、步骤 wait）、步骤文件（不是列表、一步两个动作、抬没按下的触点、未知步骤）、触摸标记；三个守卫命令每个动作的 `--raw`、`--after-ms` 越界、锁被占、adb 触摸读数读不到，以及 `--title/--text/--node/--roi/--point/--jihua-*` 的参数拒绝。比对时 `--log` 默认值里的检出路径要抹掉（同一个检出不用抹），输入日志的 `time` 已抹。
- `tracetests.py 检出 测试名 输出`：把测试模块里 `Fake*`、`*Controller`、`*Recognizer` 类的每个方法包一层，按测试 id 记下收到的每次调用；`test_android_probe`（124 条）、`test_android_replay`（52 条）。
- `verbatim.py 旧文件 新文件…`：旧文件每个顶层节点（带缩进的源码原文）恰好出现在某个新文件里，列出新增的节点（胶水）。`freenames.py 文件`：模块里读了却没定义的名字。
- 离线跑不了、只靠 (a) + 逐字搬 + 现有测试的：守卫命令过了 adb 读数之后的帧判断（`GuardedTapTests` 用假帧覆盖）、`bgcheck`（读真窗口列表）、`reco`/`screen`/`fix`/`reco-all`（要真 MaaFW 识别；`test_android_replay` 用替身 maa 模块覆盖 Recognizer 本身）。

**第 1 部分（已推）**：先一个非逐字提交 `ebd627b9`（probe.py 顶部把自己的目录放进 `sys.path`，`python -I` 下脚本目录不在 `sys.path`；守卫写法同 `_replay_module`；单看这个提交 probe.py 3,737 行超基线 3 行，同第 5 阶段第一个提交的情形），再搬移 `8066b3b6`：常量 `ROOT…SCREENCAP_METHODS`、`ProbeError`/`DeadlineExpired`/`JudgeFailed`、`native_log_off`、`focused_package`、`MAX_DURATION_MS`/`DIAGNOSTICS`/`INPUT_STEP`、`check_duration`、`Device`（21 个名字）逐字进 `scripts/android/tool_runtime.py`（301 行，只导入 re/sys/time/pathlib），probe 再导出同一批对象。`runner.py` 改 `from tool_runtime import native_log_off`：runner→probe 这条边没了，runner/probe 环消失，只剩 probe→runner 单向（`_runner_module`/`device_lock`）。`InputLog`、`connect` 留在 probe：`InputLog` 读 probe 的 `dt`，`GuardedTapTests` 用 `patch.object(probe, "dt", FROZEN_DT)` 冻结它（真时间的毫秒可能含测试查的 "100"），搬走就得在 `test_android_probe.py` 加补丁，而这个文件（2,636 行）和 `GuardedTapTests`（1,901 行）都在基线里，一行也不能加。新测试文件 `test_android_tool_runtime.py`（3 条：21 个名字经 probe 是同一对象；runner 不导入 probe、tool_runtime 不导入 probe/runner/replay——改回旧导入时失败；`python -X utf8 -I probe.py --help` 子进程退出 0——去掉 sys.path 那步时失败）。同一性：pin9 旧新相同（只差检出路径）、两份测试轨迹逐字节相同、全部测试文件 id 和结果相同。大小基线 `probe.py` 3,734 → 3,453；导入基线不变（`check_imports` 只看 `agent/android/`）。

**第 2 部分（已推，第一百一十三任）**：`Recognizer`、`judged`、`_find_error`、`_jsonable`、`_score`、`full_roi_override`、`_short`、`agent_recognitions`、`read_frame`、`frame_controller`、`NATIVE_DESTROYED`、`destroy_native`、`recognition_nodes`（13 个名字，按行段剪切，没重打字）逐字进 `scripts/android/tool_recognizer.py`（447 行，只导入标准库和 tool_runtime；最长函数 `frame_controller` 64 行，`Recognizer` 164 行），probe 再导出同一批对象；被搬代码不读任何只在 probe 定义的名字。`_replay_module` 留在 probe（probe → replay 函数内单向）。`replay.py` 改成 `import tool_recognizer`、`import tool_runtime`（`ReplayLimit(tool_runtime.ProbeError)`，同一个类），任何层都不再导入 probe：环是去掉了，不是藏起来。安全件现在在哪：CPU 推理 = `tool_recognizer.Recognizer`（`cpu=`、`CPU_ENV`、`_build` 里装包之前的 `use_cpu()`）+ `check_cpu_inference.py`；replay 的内存护栏（每个 `Replay` 一个识别器、不并行、RSS/帧数/墙钟上限）= `replay.py`，没动。`check_cpu_inference`：`CONSTRUCTORS`、子脚本判定认 `tool_recognizer`，`DEVICE_TOOLS` 加 `tool_recognizer.py`（它自己造 Resource，默认设备，和以前的 probe 一样）。**改目标的补丁 16 处**：`test_android_replay` 12 处（`Fakes` 4、`fake_framework` 的 `agent_recognitions`、`read_frame` 6、`frame_controller` 1；文件加了一行 `import tool_recognizer`，不在基线里），`test_android_move` 4 处（字符串目标 `"tool_recognizer.X"`，原地，文件行数不变）。逐个改回 probe：13 处测试失败；3 处不失败，本来就不承重——replay 的 `decoded == []` 记录器（上限在解码前就停，同一调用点另有 4 处会咬）、replay 的 `frame_controller(missing.png)`（真读取器抛同样的错；另用脚本证明只有 tool_recognizer 目标拦得到 `frame_controller` 里的读取）、move 的 fix 命令 `frame_controller`（真的帧控制器无害；同一调用点另有 2 处会咬）。同一性（对 `187f4102`）：pin9 只差检出路径；`test_android_probe`/`replay`/`move` 的假件调用轨迹逐字节相同；80 个文件 2,986 条 id 和结果相同，新测试 5 条：`test_android_tool_runtime` 3 → 6（再导出是同一对象；replay 不导入 probe/runner、tool_recognizer 不导入 probe/replay/runner，AST 任何层；`-I` 子进程导入 replay 不加载 probe），`test_android_check_tools` 36 → 38（从 tool_recognizer 造、不带 `cpu=True` 会被抓，含别名 `as R`；这个模块是设备工具）。七个植入故障各让一条新测试失败。大小基线 `probe.py` 3,453 → 3,029（仍 82 条）；导入基线 132 不变。GPT 一轮：0 条必须修。

**剩下的部分**（行号是 `b484c510` 上的现在行号；`.build/refactor/l113/pmap.p2.txt` 是现在的地图）：
2. （已推，见上）`tool_recognizer.py`（约 440 行）：`Recognizer`（435–598）、`judged`、`_find_error`、`_jsonable`、`_score`、`full_roi_override`、`_short`、`agent_recognitions`、`read_frame`、`frame_controller`、`NATIVE_DESTROYED`、`destroy_native`、`recognition_nodes`（到 871；`_replay_module` 是 probe 自己的钩子，留下）。放不进 tool_runtime（合起来超 700 行）。要让 replay/probe 环消失，`replay.py` 得改从新模块导入（它读 `probe.ProbeError/Recognizer/frame_controller/destroy_native/read_frame`，`class ReplayLimit(probe.ProbeError)`；`replay_compare`、`fresh_check` 也读 probe 的名字）。**补丁要改目标**：`test_android_replay.py` 81–84、186（`agent_recognitions`，拦的是 Recognizer 里的调用）、484、552、605、656、740、769；`test_android_move.py` 1009–1011；`test_android_check_tools.py` 434 是 `patch.object(probe.Recognizer, "_build")`（打在类上，再导出同一个类就照常）。`check_cpu_inference.py` 的 `DEVICE_TOOLS`、`CONSTRUCTORS = {"Recognizer": ("probe",)…}` 和第 64 行的模块表都写死了 probe：要加新模块，并加一条测试证明 `tool_recognizer.Recognizer(c)` 不带 `cpu=True` 会被抓到（检查器不能因为搬家变瞎）。`test_android_probe` 里 `patch.object(probe, "Recognizer"/"frame_controller")` 拦的是 probe 自己命令里的调用，留在 probe 的调用方不用改。
3. 守卫词表和各页/层检查（现在 579–1817，旧 1284–2522，约 1,240 行，要分两个 ≤700 行的文件）。**第一百一十三任用 mv.py 干跑查过，原建议的切法会出新环**：词表+`TapRefused`…`back_check`（现 579–1180）读了层检查段里的 `_point_box`、`_union`、`own_row`、`harvest_check`（现 1204–1259），又读第 4 部分的 `ocr_rects`（2026）、`_same_block`（2049）、`in_uid_corner`（2115）、`_inside`（2120）；层检查段（1185–1817）反过来读词表的几十个常量。所以要先定单向的切法（比如这几个帮手先进 survey 或一个叶子，或者第 4 部分的几个先搬），干跑结果在 `.build/refactor/l113/p3_*_dry.txt`、名字表 `p3_names.txt`。原建议 `probe_survey.py` = 词表常量 1284–1545 + `TapRefused`…`back_check`（1548–1885），`probe_layers.py` = 1890–2522（`survey_recognize`…`reward_blank`）。被测试打补丁的：`PARADISE_ICON/PLACE/READ`（`paradise_label` 读，在第 4 部分）、`foreign_layer`（调用方是 `LayerTap`/`guarded_attempt`）、`CONFIRM_DEADLINE_S`、`RELEASE_PAUSE_S`、`TOUCH_MARKER`：调用方留在 probe 就照旧拦得到，调用方跟着搬就得改目标（改目标要在 `test_android_probe.py` 原地替换，不能加行）。`_android()` 有缓存，`GuardedTapTests.setUp` 经 `probe._android()` 拿模块打补丁。
4. `probe_taps.py`（`HudTap`/`PageTap`/`LayerTap`、触摸读数和标记 2525–2714、`parse_roi`/`ocr_rects`/`paradise_label`…`find_label`）和 `probe_window.py`（`hud_state`、窗口列表、`background_sample`…`_sample_input`，956–1201）。`guarded_attempt`（146 行）、`build_parser`（159 行）留在 probe：搬进新文件就是新的基线条目，不许。目标：probe.py 只剩命令行接线、`cmd_*`、`guarded_attempt`。

## 第 5 阶段后的评估（第九十三任，12-12）

- 行数（轨道起点 `a8f77714` → 现在）：`move.py` 4,646 → 4,026；`teleport.py` 2,000 → 1,706；`realm.py` 1,519 → 1,428；`dig.py` 1,423 → 1,407；`scripts/android/probe.py` 3,734 → 3,734（没动）；`agent/android/` 55 → 64 个模块、33,851 → 34,093 行（总量没少，是分开了）。
- 最大的函数 `move.Walker._walk` 308 行、最大的类 `move.Walker` 1,335 行（48 个方法、47 个属性）——起点也是这两个数，五个阶段一行没碰；其后 `AndroidRuntime` 1,007、`Teleport` 888、`crystal_scan.Scan` 804；函数 `runtime._dispatch_touch` 192、`probe.build_parser` 159、`crystal_scan.choose` 159。
- 基线：大小 83 → 82 条，导入 156 → 132 条。
- 剩下的环（检查自己的图，`tools/cycles.py`）：① 23 个模块的核心环（`__init__ account actions claim_records device far_bar gesture mailbox messages minimap move name_only_note pages paths redeem redeem_source registration runtime session shop target teleport walk_hud`），104 条边，没有一条边单独拆得开；最大的一刀是 `target → session`（剩 14 个模块、49 条环边），其次 `device → target`、`account → move`、`pages → shop`（各剩 18 个）；贪心拆完要 12 条边。② 页面任务 8 个（`daily dig jihua lookbook monster photo realm wish_scan`，18 条）：`realm → daily`（`sent_on_earlier_day`）一刀剩 6 个，枢纽是 `daily`（它到 jihua/lookbook/monster/photo/wish_scan 每条都在环上）。③ 星海 5 个（`crystal_route crystal_scan crystal_tree crystal_walk teleport_look`，8 条）：`teleport_look → crystal_route` 一刀剩 3 个。
- `Walker` 里感知和状态的纠缠（重做感知的输入）：感知调用直接写走路状态——`_first_look` 写第一帧的文字基线 `_bar_distance/_blocks/_lines/_name_only/_regions/_last_distance`，`_look` 写 `_air`（原地改）、`_after_misread`、`_last_distance`，`_silent_again` 写 `_silent`、追加 `silent_passes`，`_text_recapture` 追加 `_recaptures`，`_fix_on` 写 `_fixed`、`_yaws`，`_first_fix`/`_accept` 写 `_anchor` 和 `position`；反过来读手势侧写的 `_lift_at`（落地等待、定位窗口从它算）、`_anchor`（上次输入后第一次定位）、`_last_step`（`_refix`）、`leash`。手势侧（`_walk`、`_float`、`_point_action`、`_camera_align`）也写 `_anchor`、`_lift_at`、`_recaptures`。共享的就是 `_anchor`、`_lift_at`、`position`：连续定位要把它们收成一个位置跟踪对象（输入：帧、抬手时刻；输出：位置、置信），`_walk` 只读它。
- 建议。**重做之前做**：第 7 阶段 `WalkLimits`（去掉 `crystal_walk.py:103/107` 对 `move.FLOAT_MAX_HOLD_S` 的全局改写；新感知会多次试走，全局改写最危险，300–550 行）；测试变异机制换成 AST/注入谓词（审查说值得重写；`steer_chain` 19 个、UID 6 个按原文替换，重做感知正好改这些行，不换就会大面积假失败）；第 6 阶段只做 `DiagnosticIo` → `walk_diagnostics.py`（快帧会接在 `RuntimeIo` 上，先把开发包装分出去）。**重做会取代**：第 10 阶段（`walk_model`/`walk_plan` 从 `_walk` 抽规划——`_walk` 的分支是按每步一次定位写的，连续定位会改它的结构，先抽等于白做）；`Walker` 的 `_look/_track/_fix_on/_first_fix/_accept` 不要先搬。**可以等**：第 8 阶段 `page_wait`（只 daily/monthly，和走路无关）、第 9 阶段探针拆分、`crystal_dev.py`/`run_product`、拆核心环（`target → session` 那一刀单独值得做，不挡重做）。
- 不做：不整体重写 `Walker`、页面流程或 runtime（审查第 2 节）；不为了降环去改 `paths`/`device` 的形状；不动审查第 3 节的安全件；重做前不在 `_walk` 上再打补丁（维护者 12-12 定的）。

## 如果协调者说继续

第 7 阶段、变异机制已做（第九十四任）。下一件：**`walk_diagnostics.py`**（第 6 阶段只做这一块）——`walk_probe.py` 152–175 行的 `DiagnosticIo`（25 行，依赖 `datetime`、`json`、`move.RuntimeIo`，函数内 `session.masked_frame`、`diagnostics.save_image`）逐字搬进新的 LIBRARY 模块；`walk_probe` 自己的 `ArmIo`/`FloatIo`/`CameraIo`/`run` 改从新模块导入；产品路径 `crystal_route.Run.walk`（约 562 行）、`crystal_tree`（约 374 行）、`crystal_walk._run`（约 133 行）改导入新模块（`chain_steer` 留在 walk_probe，只有开发用的 crystal_walk 用）；**测试补丁要改目标**：`test_android_crystal_choice.py` 约 862 行、`test_android_walk_limits.py` 的 `dev_walk` 都打 `android.walk_probe.DiagnosticIo`——搬完不改就拦不到 crystal_walk 的导入（改回旧目标时各自测试要失败，作为证明）；同一性：类节点 `ast.dump` 旧新相同、走路轨迹、全部 id；导入基线不增。之后可以开始重做感知；本线其余阶段（8、9、`crystal_dev`/`run_product`、拆核心环）都可以等。

**第一百一十二任之后的下一件**：第 9 阶段第 2 部分（见「第 9 阶段」的「剩下的部分」，先用 `pin9.py`/`tracetests.py` 在旧树上录好），然后 3、4。

**第一百一十三任之后的下一件**：第 9 阶段第 3 部分，先定单向的切法（「剩下的部分」第 3 条：词表段和层检查段互相读），再在 `b484c510` 上录旧（`rec.sh`、`runall.sh`），守卫命令的拒绝类别要 pin9 逐字节相同，`GuardedTapTests` 的补丁目标若调用方跟着搬，在 `test_android_probe.py` 原地改（基线 2,636 行，一行不加）。然后 4。之后两件独立的单元：
- **第 8 阶段 `page_wait.wait_state()`**（只 daily、monthly）：这一任没碰。从第 9 阶段学到的：同一性最好在模块边界之外造假件（这里是 `sys.modules` 里的假 `maa`/`runner`），不打被搬代码内部的补丁，搬到哪里都拦得到；`patch.object(模块, 名字)` 只拦从这个模块全局读名字的调用方，调用方跟着搬就得改目标并证明改回旧目标会失败；基线里的测试文件一行不能加，改目标只能原地替换。
- **拆核心环 `target → session`**（剩 14 个模块、49 条环边；数字见「第 5 阶段后的评估」）：这一任没碰；`tools/cycles.py` 可以先列出 target 从 session 读的名字。

## 没动的怪处（交给协调者，不在搬代码时修）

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
11. 第 4 阶段的黄金脚本在不固定 `PYTHONHASHSEED` 时，`AMBIENT_SPEAKERS`（frozenset）的 repr 顺序每次进程都可能不同（字符串哈希随机化），所以比对要固定种子；不是行为差异。
12. `test_android_far_bar` 的传送轨迹里有 `far_bar._now()` 写下的真实 UTC 时间（怪处 4），比对时连同对象地址一起抹掉。
13. `teleport.py` 有自己的 `_cjk`（和 walk_text 的写法一样），`teleport.read_text` 同时用 move 再导出的 `_glyph`；没合并。
14. `walk_text.py` 里 `WORLD_LABEL` 上面的注释说两个世界标签就停，而 `WORLD_LABELS_MAX = 3`（12-06 18:4x 放宽时注释没改；搬之前就这样，没动）。
15. `Layout.__module__` 现在是 `android.screen_size`（审查确认没有地方依赖；旧 pickle 经再导出仍能读）。
16. 4b：`JOYSTICK_REACH` 上面那段「the joystick's reach」注释（超行程、`REACH_EDGE_PX`、`REACH_STEP`、端点范围）跟着 `JOYSTICK_REACH` 进了 walk_contacts，而它描述的 `REACH_STEP`、`REACH_EDGE_PX`、`joystick_reach` 留在 move（见 B2 第 4 条），move 里的 `REACH_STEP` 现在没有节标题注释。那段注释说默认布局下每个方向都满行程，而向下的方向受 move 里 y 645 那条线限制（`test_android_move` 测着；搬之前就这样，4b 审查记下）。
17. `golden4.py` 的输出含对象地址（` at 0x…`），`test_android_far_bar` 的传送轨迹含 `far_bar._now()` 的真实时间（怪处 4）：比对时都要抹掉，不是行为差异。
18. 以前各轮审查记下、没修的（原来分散在各任的审查结论里）：`check_cpu_inference` 认不出 `from maa import resource as res` 再 `res.Resource()`；TEST_IMPORT 认不出字符串里拼出来的动态导入；`probe.dig_guard` 调两次 `_android()`（有缓存）；`screen_rows.regions_read` 只按文字判断，不单独过滤 UID 角的框；jihua_flow 里半层的正向处理没测；`check_imports` 明知看不到赋值别名、`getattr`、`exec`（见「检查」）。
19. B2：walk_text 里 `LABEL_CENTRES` 上面的注释和 `test_android_move.py` 约 1051 行的注释仍说「到 actions 里扩展标签行」，定义现在在 `hud_layout.py`（actions 再导出同一个对象）；`UID_FORM` 上面的注释说 `android.account.UID_PREFIX`/`in_slot`（也是再导出，照常）。
20. B2：`test_android_move` 的「走路不点」源码扫描读 move、walk_text、walk_contacts，不读 `hud_layout.py`（那里只有 `in_slot`，不发输入；`test_android_isolation` 管整个包）。
21. 第 5 阶段的第一个提交（`WorldMap` 的资源目录）单独看时 `teleport.py` 是 2,001 行，比当时的基线 1,999 多两行（`test_android_arch_checks` 的预算测试只在那一个提交上失败）；紧接着的搬移提交降到 1,706 并降了基线。推上去的头是绿的。
22. 第 5 阶段：teleport 里 `# ---- the world map ----` 现在只管 `_resource`；`# ---- drags and the target zone ----` 留在 teleport 的 `TARGET_ZONE` 上面；`map_geometry` 新写了一行 `# ---- drags (plan_drag, agrees) ----`，搬过去的几组常量之间的空行收了。
23. 第 5 阶段：`pillar_expected`/`pillar_window`（位姿到屏幕的几何）和 `POSE_TOLERANCE` 留在 teleport（审查没列）；重做地图感知时一起看。`WorldMap.__init__` 函数内导入 `navigation.models`（包外，`check_imports` 不看）。
24. 第 5 阶段审查记下（0 条必须修）：`_resource()` 现在在进构造函数之前求值（以前在函数内导入 `navigation.models` 之后），值和首次使用的时刻相同；`Pose`/`WorldMap` 等的 `__module__` 现在是 `android.map_geometry`（没有依赖它的地方）；搬之前就有的两处旧文字：`teleport.py` 模块说明 30–31 行还提已撤回的 0.375 比例，`test_android_teleport.py` 第 1 行写的是旧路径 `agent/host/android/`。

25. 第 7 阶段审查记下：`route_resume.walk` 的 `walker_factory` 自己造 walker，也就自己负责 limits（今天只有测试传工厂）；`WalkLimits` 现在拒绝 NaN、inf、≤0、bool、非数字。
26. 变异审查记下：变异后目标测试**报错**（不只是失败）也算咬到（改之前就这样）；`last`（IndexError）、`fetch failure`（TypeError）两个变异属于这类，收紧要逐个写明预期的异常。
27. `float_plan`/`longest_hold` 的 docstring 为了 move.py 行数不涨改写成两行（说的是新机制）；`route_resume.walk` 的 docstring 有一行超过 120 字符（以前就有一行 173 字符）。
28. `test_android_walk_limits` 的模拟走路靠 `route_resume.walk` 的 `clock=` 参数用假时钟（crystal_walk 自己不传 clock，产品用 `time.monotonic`）；`DiagnosticIo.record` 写真实时间（逐字没动）。

29. 第 9 阶段第 1 部分审查记下（0 条必须修）：`tool_runtime.Device.__init__` 的注解 `log: InputLog` 指向留在 probe 的 `InputLog`（`from __future__ import annotations` 下是字符串，构造不受影响；`typing.get_type_hints` 会 `NameError`，没有地方这样用）；`runner.py` 模块说明第 30 行仍写 `probe.native_log_off`，`probe._runner_module` 的说明仍说和 runner 共享模块；`_replay_module` 在 `test_android_probe` 的 importlib 加载方式（模块名 `android_probe` 没登记进 `sys.modules`）下直接调用会 `KeyError`（搬之前就这样）；`patch.object(probe, "focused_package"/"native_log_off")` 现在拦不到 `Device`/runner 里的调用（今天没有这样的补丁）。

30. 第 9 阶段第 2 部分审查记下（0 条必须修）：补丁现在要打在 `tool_recognizer` 上才拦得到 `Recognizer._build` → `agent_recognitions`、`frame_controller` → `read_frame`/`destroy_native`（今天树里没有漏的）；`_replay_module`、`_runner_module` 里的 `sys.modules.setdefault("probe", …)` 现在没人用（留着，逐字）；`test_android_tool_runtime` 的导入扫描看不到 `__import__("probe")`、`import scripts.android.probe`、相对导入；`check_cpu_inference` 看不到 `replay.tool_recognizer.Recognizer(...)` 这种经属性的间接构造（以前的 `replay.probe.Recognizer` 同样看不到）；replay 的「不并行」是每个 `Replay` 对象内的保证，跨进程只靠规则（没有全局锁，以前就这样）。

## 检查（CI 里两个工作流都跑，在 UID 检查之后）

- `scripts/android/check_budgets.py`：`agent/android/`、`scripts/android/`、`scripts/android_test_support/`、`scripts/test_android_*.py` 的大小预算（产品文件 700 行、测试文件 1200、函数 80、类 400；嵌套函数和方法各自算，`def` 行到最后一行，不算装饰器）。基线 `scripts/android/budgets_baseline.txt` 只能变小：新违规失败、变大失败、变小但没降基线失败、已经不违规但没删失败。
- `scripts/android/check_imports.py`：`agent/android/*.py` 的导入图（函数内的导入也算）。三类实例：`cycle A B`（这条边在导入环上）、`library A B`（库模块导入任务模块）、`private A B._x`（任务模块用另一个任务模块的私有名）。基线 `scripts/android/imports_baseline.txt` 只能删。每个模块都要在 `TASKS`/`ENTRIES`/`LIBRARY` 里恰好出现一次，新模块先归类。
- **`check_imports.py` 拒绝什么、看不到什么**（协调者 12-12：检查器自己不能变成它要管的东西——它自己 451 行、最长函数 66 行，不在基线里）。直接拒绝、不能进基线：`agent/android/` 下的子包；没归类或归类了却不存在的模块；任何提到 `import_module`/`__import__` 这个名字（导入、调用、存进变量）而 `DYNAMIC_EDGES` 没有条目的模块。按 Python 的作用域解析（不拒绝）：函数内导入的别名、内层遮住外层、参数、推导式变量、`global`/`nonlocal`、默认值/装饰器/基类在外层作用域求值、同一作用域里条件导入的几个模块都算。曾考虑「同名既绑模块又绑别的就拒绝」这种更保守的规则：今天的产品代码里有 5 处合法的这种写法（`crystal_route` 的 `accounts`、`crystal_scan`/`crystal_tree` 的 `cr`、`runtime` 的 `gesture`、`walk_probe` 的 `steer`），拒绝就得改产品代码，所以没用。**明知看不到**：赋值别名（`r = realm` 后 `r._x`）、`getattr(realm, "_x")`、推导式里的海象赋值、`exec`、类体里的名字在其方法中可见这种非 Python 语义的写法。
- **TEST_IMPORT**（第八十七任，没有基线，出现就失败）：任何 `scripts/test_android_*.py` 导入另一个测试文件（导入写在哪一层都算，也包括字符串里子脚本的导入，见上）。共用的东西放进 `scripts/android_test_support/`。`check_cpu_inference.py` 也扫这个目录。
- **更新基线**：代码变小以后跑 `python -B scripts/android/check_budgets.py --update`（或 `check_imports.py --update`），把基线的变化一起提交。`--update` 遇到新增或变大会拒绝写；确实要放行（比如把大函数原样搬进新模块）时加 `--allow-growth`，基线的 diff 就是要审查的例外，提交说明里写理由。
- 12-12 的基线（第九十四任之后：大小 82 条，`test_android_move.py` 6,118 → 6,116；导入 132 条；`walk_limits` 归 LIBRARY。第九十三任之后）：大小 82 条（第 5 阶段 `teleport.py` 1,999 → 1,706；`move.py` 4,519 → 4,354（4a）→ 4,101（4b）；`gesture.py` 882 → 870），导入 133 条（第八十九任 156 → 134，叶子那步去掉 `cycle gesture __init__`；B2 后 132 条，去掉 `cycle move account`，`move.py` 4,101 → 4,026，`actions.py` 719 → 715；剩环上的边、`pages → shop`、`private exchange shop._overlaps`；第 5 阶段不变，`map_geometry` 归 LIBRARY）。

## 工具（不在仓库里）

第一百一十三任：`android-speed` 工作树 `.build/refactor/l113/`：l112 的工具副本（`tools/`）、`hjob.sh`（owner lead 113）、`runall.sh 检出 绝对输出目录`（输出目录必须是绝对路径，脚本先 cd 到检出）、`idsall.sh 日志目录 输出`、`rec.sh 检出 标签`（pin9 + 四个测试文件的轨迹）、`checks.sh 基`；`p2/`（`cut2.py` 剪切脚本、`bite.sh`/`revert1.py` 逐个改回旧目标、`fc_read.py`、`plant.sh`/`plant.py` 七个植入故障）；`187f4102` 上录好的 `pin9.old.txt`、`tt.*.old.txt`、`all-old.ids`（第 2 部分之后的新录在 `*.new.*`，下一部分的「旧」用新录或在 `b484c510` 上重录）；`/tmp/l113-old` 是 `187f4102` 的分离检出。

第一百一十二任：`android-speed` 工作树 `.build/refactor/l112/`：`tools/pin9.py`、`tools/tracetests.py`、`tools/verbatim.py`、`tools/freenames.py`（见「第 9 阶段」）、`tools/pmap.py 文件`（顶层节点行段 + 函数内导入，探针的地图在 `probe_map.txt`，旧行号）、`tools/users.py 根`（全仓谁用 probe 的哪个名字、哪种补丁，结果 `users.txt`）、`hjob.sh`（owner 写 lead 112）、`runall.sh 检出 输出目录`（逐个文件在锁下跑）、旧树录好的 `pin9.old1.txt`、`tt.*.old.txt`；`/tmp/l112-old` 是 `6fea0b1c` 的分离检出（链上 `.venv`、`maafw`）。

`android-speed` 工作树 `.build/refactor/l94/`（第九十四任，含前几任的；`tools/pin7.py`（第 7 阶段定性：`PIN_ROOT=检出`，真 Walker + 模拟器经 crystal_walk.run）、`plant7.sh`（10 个植入故障）、`p2/`（`tables.py` 结构变异表、`old_tables.json` 旧原文表、`equiv2.py` 37 个突变 AST 比对、`compare.py` 两种形式跑目标测试）、`char7.sh`（旧新两边 `before.sh`）；`/tmp/l94-old` 是 38d9961f 的分离检出；`tools/goldenC.py`（第 5 阶段黄金，只经 `android.teleport`；`S4ROOT=检出`，比对时检出路径那一行不同）、`tools/cycles.py ROOT`（用检查自己的图列环、单边拆分、贪心拆边）、`tools/largest.py DIR…`、`plant5.sh`；`before.sh TREE TAG OUT` 在另一个检出（`git worktree add --detach /tmp/…`，链上 `maafw`、`.venv`）上做全套定性，改代码不碍事；`tools/goldenB2.py`）：`hjob.sh`（负载高于 9 先等，再拿 mkdir 锁；拿不到不跑；`owner` 里改成自己的编号）、`runset.sh LIST OUTDIR`（逐个文件在锁下跑 `-v`）、`checks.sh BASE`（工作流的七项静态检查）、`walktrace.sh TAG`、`trace_both.sh TAG`（走路、传送、far_bar 轨迹）、`tools/gtrace.py OUT`（手势测试的 ScriptedController 调用轨迹；比对时把 5 位以上的小数抹掉，那是主机单调时钟）、`tools/golden4.py OUT`（第 4 阶段黄金脚本，只经 `android.move`；`PYTHONHASHSEED=0`，比对时抹掉 ` at 0x…`）、`tools/mv.py SRC DEST NAME… --dry`（报告行段、需要的导入、要导回的名字；**zsh 不拆分变量，名字表用 `$(cat 文件)`**）、`tools/cut.py SRC DEST MVLOG`（按行段剪切，不重打字）、`tools/deps.py FILE LO HI`、`tools/ids.py LOG OUT`（测试 id 与结果）、`stageA/`、`stageB/`（两步的搬移脚本、证明脚本）、`oldlayout.sh`、`sentinel.sh`、`review-prompt*.md`、`review-*-r1.md`。


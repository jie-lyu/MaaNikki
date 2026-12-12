# 安卓重构线交接（2026-12-12 起，第八十五任开线）

**现状（12-12 18:59）**：第 0–3 阶段和第 4 阶段前半完成，`origin/android-on-upstream` 代码头 `cf248be4`（第 4 阶段前半是第九十任的 `101633fe` + 审查记下项的注释修正 `cf248be4`；推前锁下全部 62 个测试文件都过，两个工作流 18:59 都绿）。下一任：第 4 阶段后半（见「第 4 阶段后半（下一任先做）」：先做叶子模块）。

维护者 12-12：「以后中频让 gpt 6.3 astra review 代码架构方面能优化也优化吧 别搞成屎山代码」。依据是 12-12 对 `4dfaf918` 的一次 GPT-6.3-Astra 架构审查（诊断、十个阶段、不能动的安全件、约定、十项小改）。审查原文不在仓库里，这里只记它的结论和本线的进度。

## 规则（每一阶段都一样）

- **只搬不改**：同一个提交里不顺手修行为；看到的怪处记在下面「没动的怪处」，交给协调者。
- **先定性再搬**：搬之前在旧布局上记下每个受影响测试文件的测试 id 和结果，以及代表性模拟走路的完整轨迹（手势记录器的每次调用、假时钟读数）；搬完同样的 id 全过、轨迹逐字节相同。不删、不改名、不放松任何测试；提交说明写每个文件的测试数。
- 审查第 3 节的安全件不改形状：`pages.tap_on_page`/`tap_on_layer`/`swipe_on_page`/`Teleport.send`、`AndroidRuntime._dispatch_touch`/`gesture.perform`、`test_android_isolation.py`、`actions.read_screen`/`pages.nothing_recognised`/`move.first_frame_rule`、`account.Binding`/`claim_records.PendingRecord`/`crystal_route.BellRecord`、`android_run.rs`；`fast_frames.py`、`shell_pipe.py` 不动。只有 `runtime.py`、`gesture.py` 发输入，新帮手不发。
- 注释：搬代码时，带编号的事故经过只有在 `docs/android-support-plan.md` 同一风险号下已有同样叙述时（grep 确认）才可缩成「不变量、单位、证据范围、风险 N」，否则原样保留。
- **基线一条都不许变大**（协调者 12-12 15:2x：两行也不行，不用 `--allow-growth`）。搬代码让某个文件变大时，从这个文件里找一个真正属于 `android_test_support/` 的件一起搬出去（同样核对 id 和结果），不能靠删空行、并语句；实在找不到可搬的，先问协调者。
- 每个有分量的单元一次 GPT-6.3-Astra 审查（一轮 + 至多一次只看修复的复查），审查只给干净检出（`review-tree`），提示词开头是数据规则原文。重构线风险编号 900 起（目前没用到）。

## 十个阶段

| 阶段 | 内容 | 状态 | 用过的同一性检查 |
| --- | --- | --- | --- |
| 0 | 护栏：大小预算、导入方向两个检查进 CI | **完成** `32a72a4c`，审查修复 `3999b1fc`、`b2fdd284` | 合成树测试（`test_android_arch_checks.py` 22 条） |
| 小改 | 审查第 5 节十项 | **完成** `506efed0` | 删除前 grep Python、测试、工具、Rust、TS、JSON；全部 58 个测试文件过 |
| 1 | 测试基础设施 `scripts/android_test_support/` | **完成** `c6c6f335`（第八十五任）、`8ec35f4e`、`0bbb25c9`、`afeae9ad`（第八十七任），审查修复 `3f1740ab` | 第一部分：12 个文件 id 与结果、FakeIo 轨迹、两处变异。余下部分：25 个文件 1,032 个测试 id 与结果逐条相同；teleport、far_bar 的 HudIo/Game/FakeWorld 调用轨迹逐字节相同（地址、Mock id、模块名、far_bar 记录里的墙钟时间抹掉）；数据目录哨兵实验（见下）；`check_imports` 在旧布局上找到 22 对，现在 0 |
| 2 | 路线策略 → `walk_routes.py`（`Goal`、`ARRIVAL_U`、`route_goals`、`float_jumps`、六张手标路线表和校验；`move` 原样再导出同一批对象） | **完成** `34b1399c` | `resource/routes` 下 189 条路线经 `move.route_goals`/`float_jumps`/`float_plan` 的结果，加 1–8 号路线每个点上每张表的好值、坏值和清空，共 5,840 行，旧新逐字节相同；move（8,184 行）、steer_chain、route_resume 的 FakeIo 轨迹逐字节相同；11 个文件 id 不变；`test_android_walk_routes.py` 守再导出的对象同一性 |
| 3 | 共用屏幕测量 `screen_rows.py`、`reward_layer.py`（把 realm/dig 当基础设施的用法挪出来） | **完成** `c083ed0f`，审查修复 `b3881015`（第八十九任） | 黄金脚本 2,600 行旧新逐字节相同（24 个框两两的 same_block/overlaps、UID 角边界、at/distance，17 种 OCR 情形：任一区读失败、重复框、等面积并列、恰好一半、空白和坏框、只有 best_result，8 种层情形含半层和检查失败，标题；每次 recognize 调用按顺序记下）；60 个文件 2,646 条 id 与结果逐条相同；新 `test_android_screen_rows.py`（10 条，值取自旧布局）；dig 源码扫描的两个植入变异都失败 |
| 4a | 走路的 HUD 文字 `walk_text.py`（OCR 过滤用的分数线、`counts_as_text`、任务栏名字和任务条几何、HUD 文字区、旁白、世界标签、拾取提示、`merge_fragments`；`move` 原样再导出 52 个名字） | **完成** `101633fe`，审查记下项的注释修正 `cf248be4`（第九十任） | 黄金脚本 129,149 行（只经 `android.move` 调用：move.py 2083–2861 的每个常量，文字判断，单行 OCR 在 0.5/0.5999/0.6/0.7999/0.8/0.99 六个分数、每个 HUD 区边界和任务条 x0/y0 边界上的 read_rows 与 classify_text，merge_fragments 的行距边界，接触净空），`PYTHONHASHSEED=0` 下旧新逐字节相同；五条模拟轨迹相同；61 个文件 2,656 条 id 与结果相同；两处植入变异 |
| 4b | 接触净空 `walk_contacts.py`（`PROMPT_*`、`clear_of`、`controls_clear`、`joystick_reach`、`contacts_clear`、UID 行、`fragments_clear`……） | **下一步**（先做叶子模块，见下） | 同一个黄金脚本的接触净空部分；六个 UID 行变异跟着改目标文件 |
| 5 | 地图几何 `map_geometry.py`（`Pose`、`WorldMap`、匹配、`plan_drag`） | 未开始 | 分数面、边缘位姿、残差掩码、拖动端点 |
| 6 | 产品与开发分开（`DiagnosticIo` → `walk_diagnostics.py`，`crystal_dev.py`，`run_product`） | 未开始 | 公开/畸形/开发调用矩阵 |
| 7 | 每次走路的漂浮上限 `WalkLimits`（去掉 `crystal_walk` 对 `move.FLOAT_MAX_HOLD_S` 的全局改写） | 未开始 | 有上限/无上限、续走 |
| 8 | 页面等待 `page_wait.wait_state()`（只 daily、monthly） | 未开始 | 脚本化无效帧、淡入、超时边界 |
| 9 | 探针拆分（`tool_runtime.py`、`probe_survey.py`，去掉 runner/probe 循环） | 未开始 | 参数默认值、拒绝类别、控制器调用轨迹 |
| 10 | 走路规划 `walk_model.py`、`walk_plan.py` | 未开始 | 完整模拟走路（卡住、弱偏航、缩短的期限、边缘跳） |

审查建议做完第 5 阶段停下来评估一次可维护性。

### 第 3 阶段（第八十九任，完成）

`realm.py` → `screen_rows.py`：`UID_CORNER_X/Y`、`ROW_RECTS`、`DIALOG_BUTTON`、`in_uid_corner`、`frame_rows`、`regions_read`，以及别的任务用过的私有帮手改成公开名（`_same_block`→`same_block`、`_at`→`at`、`_distance`→`distance`、`_titled`→`titled`、`_label_unsettled`→`label_unsettled`、`_no_dialog_rows`→`no_dialog_rows`）。`dig.py` → `reward_layer.py`：`LAYER_TITLE`、`LAYER_HINT`、`_any`、`layer_evidence`。`realm._layer`（`dig.layer_evidence` 的懒加载别名）删掉，调用方直接调 `reward_layer.layer_evidence`。所有调用方都按模块属性读（`screen_rows.frame_rows(...)`），不用 from-import：这样测试对唯一定义打的补丁和以前对 `realm.frame_rows`/`dig.layer_evidence` 打的补丁拦到同一批调用。测试的补丁目标、常量引用跟着改；probe 的 `_android()` 多了 `reward_layer`。决定点哪里的东西一个没动（`label_guard`、`danger_near`、`quick_cost_row`、`close_marks_only_at`、各任务的 accept 都留在原处）。

没做的：`shop._overlaps`（exchange 的私有引用）没搬——`shop` 一导入 `screen_rows`，两个新模块就进了 `pages ↔ shop` 大环（多 5 条环边）；先拆 `pages → shop`（`pages.shop_arrow_clear`）再搬。`cycle dig realm` 还在：`realm → daily.sent_on_earlier_day → dig.guarded → realm`。注意：两个新模块导入 `actions`、`pages`，这两个在大环上；以后任何大环里的模块（shop、mailbox、redeem、account……）导入新模块，新模块也会进环。

### 第 4 阶段前半（第九十任，完成）

`move.py` → `walk_text.py`（52 个名字，带紧贴的注释原样搬，每个连续块保持原来的空行）：`SCREEN_TEXT`、`TEXT_SCORE`、`ASCII_SCORE`、`OVERLAY_GLYPHS`、`_cjk`、`_alnum`、`_glyph`、`counts_as_text`、`tracker_name`、`TRACKER_DISTANCE`、任务条的 `BAR_*` 和 `NAME_ONLY_X0`、`HUD_REGIONS`、`TRACKER_AREA`、旁白常量（`AMBIENT_SPEAKERS`、`SUBTITLE_BAND`、`LINE_*`、`LABEL_ZONE`、`NARRATION_DENY`）、`WORLD_LABEL*`、`PICKUP_*`、`COUNT_CHANGE_*`、`CAP_*`、`_stack_slot`、`pickup_notice`、`world_label`、`merge_fragments`。`walk_text` 只导入 `re`：没有走路状态、不发输入、不导入 `android` 里的任何东西（`test_android_walk_text.py` 守着）。`move` 用一条 from-import 再导出全部 52 个名字（同一批对象），所以 `move.X`、各模块函数内的 `from android.move import …`（teleport、crystal_tree、account、far_bar）、工具和测试的读法都没变。动手前列过所有补丁形式（字符串、`patch.object`、`setattr`、直接赋值、`patch.dict`）：没有一个打在搬走的名字上；两组源码变异（六个 UID 行、steer_chain 的 19 个）的目标文本都不在搬走的范围里，仍然各在 move.py 里出现恰好一次并且都咬。`test_android_move` 的「走路不点」源码扫描原来只看 move.py，现在同时看 walk_text.py（同一条测试、同样行数；往 walk_text 植入 `io.tap(` 会失败）。

**故意留在 move.py 的**：`LABEL_CENTRES`/`label_span`/`LABEL_*`/`MIN_LABELS` 和 `HEARTS_FORM`/`UID_FORM`/`TRACKER_DISTANCE_FORM`（连同它们共用的那段注释）——它们读 `actions.HUD_LABEL_ROW`、`account.UID_*`，这两个模块在经过 move 的大环上，walk_text 一导入就进环，导入基线会变大；`MOVE_KINDS`、`TRANSIENT_STOPS`、`QUEST_MIN_DISTANCE_M`、`QUEST_DISTANCE_STEP_M`（走路的策略）；`read_rows`（90 行，搬走会在新文件里多一条预算基线）。

### 第 4 阶段后半（下一任先做）

`walk_contacts.py`：move.py 里「the interaction-prompt column」一节（现在 2161 行起，到 `Verdict` 2608 行）的 `PROMPT_*`、`CONTROL_CLEAR_PX`、`JUMP_RADIUS_PX`、`BELL_RADIUS_PX`、`_rect_disk_distance`、`clear_of`、`controls_clear`、`HUD_ICONS`、`ICON_*`、`UID_LINE_*`、`JOYSTICK_REACH`、`REACH_*`、`FRAME_W/H`、`joystick_travel_px`、`_other_controls`、`joystick_reach`、`_within`、`icon_reading`、`uid_line_piece`、`fragments_clear`、`contacts_clear`，以及提示图标/提示线（`prompt_icon`、`_hexagon`、`prompt_line`、`line_thin`、`prompt_verdict`）是否同去要看依赖（`tools/deps.py agent/android/move.py 2161 2700` 先看一遍）。

**先做一件事**：这部分读 `gesture.DEFAULT_LAYOUT`（默认参数值）和 `android.FRAME_SIZE`，这两个都在大环上（`gesture → __init__ → target → … → move`），walk_contacts 直接导入就进环、基线变大。办法：先把 `FRAME_SIZE` 和 `Layout`/`DEFAULT_LAYOUT` 原样挪进一个不导入任何东西的叶子模块（比如 `android/screen_size.py`），`android/__init__` 和 `gesture` 原样再导出同一批对象（`gesture` 是审查第 3 节的安全件：只挪这两个定义，`perform`、`_send_steps`、`lift` 一行不动；这一步单独提交、单独审）。还有：`in_hearts_slot` 读 `HUD_SLOTS`（move 里由 `_slots()` 从 `LABEL_CENTRES` 算出），`near_pass` 读 `NEAR_PASS_U`（走路标定）——这两个留在 move；`Rows`、`read_rows`、`Verdict` 留在 move。六个 UID 行变异的目标文本（`uid_line_piece`、`fragments_clear` 里 `# risk 550` 那行、`UID_LINE_CHARS`）会搬走：`RiskUidLineTests.test_mutations` 要改成读新文件、执行变异副本后让 move 用到它（比如变异副本以 `android.walk_contacts` 的名字执行，测试期间换掉 `sys.modules` 和 `move` 里再导出的名字），六个都要证明仍然咬。补丁：`patch.object(move, "joystick_reach")`、`patch.object(move, "item_pips")`、`PIP_SCORE` 有测试打在 move 上，搬走前先看调用方在哪个模块读它们。同一性：`tools/golden4.py` 已经包含接触净空的情形（旧布局结果就是 `golden-old.s0.txt`，可以直接比）。

### 第 1 阶段：数据目录（第八十七任的证据）

以前导入 `test_android_backend` 会顺手把 `MAANIKKI_DATA_DIR` 设到临时目录，导入它的文件都靠这个。现在 `android_test_support/data_root.py` 的 `use_temporary_data_root()` 做同一件事，在 actions、backend、core、fast_frames、tasks 里原位显式调用（`android/paths.py` 在第一次导入时把 `DATA_ROOT` 定死，所以要在原来的位置调用）；`android_test_support/backend.py` 不改任何环境变量。每个文件都把 `MAANIKKI_DATA_DIR` 指到一个空的哨兵目录跑，结果：搬前 25 个文件都不往里写；关掉 backend 的重定向后只有 core（13 项：logs/android/messages、logs/performance）和 backend 自己写进去，其余 7 个导入者不写；搬后都不写；关掉 core 的显式调用后又会写。shell_pipe、monthly、overlay 原来只在测试方法里导入它，现在不调用（两种情况下都不写）。审查找出 overlay、monthly、far_bar 原来还靠被导入的测试模块拿到 `MAAFW_BINARY_PATH` 的默认值（Windows 的 maa 包没有 bin），现在各自设置。

## GPT 审查的结论（第九十任，第 4 阶段前半）

GPT-6.3-Astra 对 `c12756ac..101633fe` 一轮（12-12 18:20–18:22）：**必须修 0**。52 个定义与原文逐字相同（含注释和块内空行）；去掉再导出那条 import 后 move.py 其余部分的 AST 与原来相同；各处函数内 `from android.move import …` 的调用方、`TRACKER_AREA`、`_bar_names_fit`、`HUD_SLOTS` 都查过；没有补丁或赋值经 move 打到搬走的名字；六个 UID 行、19 个 steer_chain 变异在新旧两版都只匹配一次、在 walk_text 里零次，隔离执行全部被检出；导入时只是正则和表提前在 move 的 import 里建好，没有新环；没有新的发输入的地方；基线 134 和 4,354 都对。

**记下**：1. move.py 里 `QUEST_MIN_DISTANCE_M` 上面的注释写「BAR_LINE_H and the places above」，那些位置已经搬到 walk_text——注释改成「the walk_text BAR_* places」（`cf248be4`，只改注释、行数不变，没送复查）。2. walk_text 的世界标签注释说「two of them … stop」，实际上限 `WORLD_LABELS_MAX = 3`（搬之前就这样，记入怪处 14）。

## GPT 审查的结论（第八十九任，第 3 阶段）

GPT-6.3-Astra 对 `218619a1..c083ed0f` 一轮（16:51–16:54）：没有产品行为变化（新模块与删掉的行逐字相同，改名除外；所有调用方、lambda、默认值都查过）；导入基线 156 → 134 独立重算一致。

**必须修（已修，`b3881015`）**：
1. `test_android_jihua_flow.py` 用 `patch.object(realm, "frame_rows")`、`patch.object(realm, "_layer")`，搬走后改不到任何东西（18 个错误）。改成 `screen_rows.frame_rows`、`reward_layer.layer_evidence`；后者比原来多拦了直接调 `dig.layer_evidence` 的调用方，但 `watch_final` 这条路上一个都没有（复查确认）。42 条 id 与旧布局相同。提交 `c083ed0f` 的说明里「全部通过」是错的（推前全套也抓到了）。
2. `test_android_dig.py` 的「不导入统计、不提花钱节点」源码扫描只看 `dig.py`，搬到 `reward_layer.py` 的代码出了它的范围。现在两个文件都扫（同一条测试，行数不变）；往 `reward_layer.py` 植入花钱节点名或 `import statistics` 都会失败。

**复查（一次，只看修复，16:56–16:57）**：两条都确认修好，没有别的测试还在补丁或读搬走的名字。

**记下（没修）**：`probe.py` 的 `dig_guard` 调了两次 `_android()`（有缓存，无害）；`regions_read` 只按文字判断，不单独过滤 UID 角的框（原来就这样）；jihua_flow 里完整奖励层先由 mailbox 的模拟返回，半层的正向处理原来就没测；文档里裸写的搬走名字已改成带模块名（6 处）。

## GPT 审查的结论（第八十七任这一单元）

第八十五任那一单元的审查（`4dfaf918..c6c6f335`，两轮，检查器的修复）在 git 历史里（`3999b1fc`、`b2fdd284` 的提交说明）。

GPT-6.3-Astra 对 `35be3114..34b1399c` 一轮（12-12 15:14–15:21）：没有发现产品行为变化；搬走的定义和注释与原文逐字节相同；25 个源码变异在新旧两版上都还咬；改过的测试文件按 AST 数，测试方法 1,054 → 1,059（新增 5 条，没有消失或改名的）。

**必须修（已修，`3f1740ab`）**：
1. `check_cpu_inference.py` 不扫 `scripts/android_test_support/`，搬过去的三个 framework 子脚本不再受「识别跑 CPU」规则约束。现在会扫，并加了合成树测试。
2. overlay、monthly（在测试方法里经 actions → backend 导入）和 far_bar（经 teleport）原来靠被导入的测试模块拿到 `MAAFW_BINARY_PATH` 的默认值，Windows CI 的 maa 包没有 bin。现在各自设置。
3. `test_files.test_methods` 按源码里的声明计数，同名类遮住前一个类时仍然会算进去。现在按 Python 的绑定规则算：后面的同名绑定替换前面的，TestCase 基类沿着文件自己的类追。
4. TEST_IMPORT 漏掉了 `from scripts import x`、`from scripts.x import y`、相对导入、`import os, x`、单行或转义的子脚本字符串、`import_module(name=…)`。现在看导入模块的每一段、导入的名字、`import_module`/`__import__` 的字符串参数（位置参数和关键字参数都算），字符串常量当代码解析（dedent 后能解析就解析，不能就按导入行读文本）。测试覆盖 15 种写法。

**复查（一次，只看修复，15:25–15:2x）**：四条都确认修好，三个第二文件的分组与 unittest 实际发现的一致。又找到一处：类体里 `test_group_x = None` 这种最后绑定不是方法的名字仍然被计数（原来的 `vars()` 写法也一样）。按上限不再送审，自己修了（`29b37fe6`：只算类体里最后一次绑定是 `def` 的名字），并加了测试。

**记下（没修）**：`Goal.__module__` 变了；同一进程跑多个文件会建多个临时根；字符串里拼出来的子脚本（f-string 片段，比如 `__import__('test_android_b')` 后面再接 `{x!r}`）解析失败后，文本兜底不认动态导入，上一版能认出来（拼出来的文本本来就写明不查）；`check_cpu_inference` 认不出 `from maa import resource as res` 再 `res.Resource()` 这种写法（原来就有的盲点）；计算出的名字、别名加载器、exec、按路径加载文件属于故意绕过，检查不到。

## 没动的怪处（交给协调者，不在搬代码时修）

1. `move.Observation.captured`：`observation_of` 和 `__post_init__` 会填它，但 `agent/android/` 里没有人读它（决策年龄从 `at`，即截图请求发出时算）。是诊断字段还是遗留，待定。
2. `test_android_move.py` 的 `RiskUidLineTests.test_mutations` 和 `test_android_steer_chain.py` 的 `Mutations` 按 `move.py` 的原文字符串（含 `# risk 550` 这样的注释）做替换；改这些行的注释或把函数搬出 `move.py` 都会让测试失败（审查建议以后换成 AST 变异或注入谓词，保留已有的反例）。第 4 阶段搬 `move.py` 2168–2854 时必须同时改目标文件。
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

## 检查（CI 里两个工作流都跑，在 UID 检查之后）

- `scripts/android/check_budgets.py`：`agent/android/`、`scripts/android/`、`scripts/android_test_support/`、`scripts/test_android_*.py` 的大小预算（产品文件 700 行、测试文件 1200、函数 80、类 400；嵌套函数和方法各自算，`def` 行到最后一行，不算装饰器）。基线 `scripts/android/budgets_baseline.txt` 只能变小：新违规失败、变大失败、变小但没降基线失败、已经不违规但没删失败。
- `scripts/android/check_imports.py`：`agent/android/*.py` 的导入图（函数内的导入也算）。三类实例：`cycle A B`（这条边在导入环上）、`library A B`（库模块导入任务模块）、`private A B._x`（任务模块用另一个任务模块的私有名）。基线 `scripts/android/imports_baseline.txt` 只能删。每个模块都要在 `TASKS`/`ENTRIES`/`LIBRARY` 里恰好出现一次，新模块先归类。
- **`check_imports.py` 拒绝什么、看不到什么**（协调者 12-12：检查器自己不能变成它要管的东西——它自己 451 行、最长函数 66 行，不在基线里）。直接拒绝、不能进基线：`agent/android/` 下的子包；没归类或归类了却不存在的模块；任何提到 `import_module`/`__import__` 这个名字（导入、调用、存进变量）而 `DYNAMIC_EDGES` 没有条目的模块。按 Python 的作用域解析（不拒绝）：函数内导入的别名、内层遮住外层、参数、推导式变量、`global`/`nonlocal`、默认值/装饰器/基类在外层作用域求值、同一作用域里条件导入的几个模块都算。曾考虑「同名既绑模块又绑别的就拒绝」这种更保守的规则：今天的产品代码里有 5 处合法的这种写法（`crystal_route` 的 `accounts`、`crystal_scan`/`crystal_tree` 的 `cr`、`runtime` 的 `gesture`、`walk_probe` 的 `steer`），拒绝就得改产品代码，所以没用。**明知看不到**：赋值别名（`r = realm` 后 `r._x`）、`getattr(realm, "_x")`、推导式里的海象赋值、`exec`、类体里的名字在其方法中可见这种非 Python 语义的写法。
- **TEST_IMPORT**（第八十七任，没有基线，出现就失败）：任何 `scripts/test_android_*.py` 导入另一个测试文件（导入写在哪一层都算，也包括字符串里子脚本的导入，见上）。共用的东西放进 `scripts/android_test_support/`。`check_cpu_inference.py` 也扫这个目录。
- **更新基线**：代码变小以后跑 `python -B scripts/android/check_budgets.py --update`（或 `check_imports.py --update`），把基线的变化一起提交。`--update` 遇到新增或变大会拒绝写；确实要放行（比如把大函数原样搬进新模块）时加 `--allow-growth`，基线的 diff 就是要审查的例外，提交说明里写理由。
- 12-12 的基线（第九十任之后）：大小 82 条（`move.py` 4,519 → 4,354 行；第八十九任降过 realm 1519→1428、dig 1423→1407、jihua 959→958、lookbook 702→701），导入 134 条（第 4 阶段前半没变；第八十九任 156 → 134：去掉 jihua/lookbook/monster/photo/realm → dig 五条环边和 17 条任务间私有引用；剩 132 条环上的边、`pages → shop`、`private exchange shop._overlaps`）。

## 工具（不在仓库里）

`android-speed` 工作树的 `.build/refactor/l85/`（第八十五任）和 `.build/refactor/l87/`（第八十七任）：`hjob.sh`（重任务锁，`owner` 里写「lead 87 (refactor)」，用的时候改成自己的编号）、`runset.sh LIST OUTDIR`（逐个文件在锁下跑 `-v`）、`sentinel.sh LIST OUTDIR`（逐个文件用空的哨兵数据根跑，报告哨兵目录里多出来的东西）、`oldlayout.sh BASE CMD…`（先把工作区提交成临时提交，`scripts`、`agent` 换回 BASE，跑 CMD，再原样恢复；用来在旧布局上取基线）、`tools/mv.py SRC DEST NAME… [--closure] [--keep=…] [--dry]`（按行段把顶层定义连同紧贴的注释原样剪走，报告搬走的代码读了哪些导入、原文件要导回哪些名字）、`tools/defs.py`（顶层定义的行段）、`tools/ids.py`（测试 id 和结果）、`tools/trace.py`（走路模拟器 FakeIo 轨迹）、`tools/trace_tp.py`（传送模拟器 HudIo/Game/FakeWorld 轨迹）、`tools/routes_snap.py OUT`（路线策略快照）、`tools/xi.py`（测试模块之间的导入）、`tools/unused.py`（没用到的顶层导入）、`review-prompt*.md`、`review-r*.md`。`.build/refactor/l89/`（第八十九任）：`tools/golden3.py old|new OUT`（第 3 阶段黄金脚本）、`tools/stage3.py`、`stage3b.py`、`stage3c.py`（第 3 阶段的搬移脚本：按行段剪、按 AST 位置改未限定名、按导入检查补导入）、`tools/imp3.py FILE…`（按作用域查某几个模块名「用了没导入」「导入了没用」，含子脚本字符串）、`ids3b/`、`ids3a/`（旧新布局的测试 id）、`review3-*`。 `.build/refactor/l90/`（第九十任）：`hjob.sh`（负载高于 9 时先等，再拿锁；拿不到锁不跑）、`tools/golden4.py OUT`（第 4 阶段黄金脚本，只经 `android.move`，新旧布局通用；用 `PYTHONHASHSEED=0`，`S4ROOT` 指向 `git archive` 出来的旧树就能取旧布局）、`tools/deps.py FILE LO HI`（某行段里的顶层定义读了段外哪些名字、段外谁读段内的名字）、`tools/cut.py SRC DEST MVLOG`（按 mv.py 报告的行段剪切，只隔空行的相邻行段保持原间距，不重打字）、`names-text.txt`（搬走的 52 个名字）、`plant.sh`（两处植入变异）、`before/`、`after/`、`ids-b/`、`ids-a/`、`char/`、`review-*`。

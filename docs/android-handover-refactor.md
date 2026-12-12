# 安卓重构线交接（2026-12-12 起，第八十五任开线）

**现状（12-12 19:3x，第九十一任）**：第 0–3 阶段、第 4 阶段（4a、4b）和叶子模块 `screen_size.py` 完成。下一任先做「B2：HUD/UID 版面常量进叶子」（见下），再做第 5 阶段。

维护者 12-12：「以后中频让 gpt 6.3 astra review 代码架构方面能优化也优化吧 别搞成屎山代码」。依据是 12-12 对 `4dfaf918` 的一次 GPT-6.3-Astra 架构审查（诊断、十个阶段、不能动的安全件、约定、十项小改）。审查原文不在仓库里。各阶段的审查结论和逐任经过在提交说明里（`git log --grep "review round"`）。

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
| B2 | HUD/UID 版面常量进叶子，4a/4b 留下的件跟进 | **下一步** | 见下 |
| 5 | 地图几何 `map_geometry.py`（`Pose`、`WorldMap`、匹配、`plan_drag`） | 未开始 | 分数面、边缘位姿、残差掩码、拖动端点 |
| 6 | 产品与开发分开（`DiagnosticIo` → `walk_diagnostics.py`，`crystal_dev.py`，`run_product`） | 未开始 | 公开/畸形/开发调用矩阵 |
| 7 | 每次走路的漂浮上限 `WalkLimits`（去掉 `crystal_walk` 对 `move.FLOAT_MAX_HOLD_S` 的全局改写） | 未开始 | 有上限/无上限、续走 |
| 8 | 页面等待 `page_wait.wait_state()`（只 daily、monthly） | 未开始 | 脚本化无效帧、淡入、超时边界 |
| 9 | 探针拆分（`tool_runtime.py`、`probe_survey.py`，去掉 runner/probe 循环） | 未开始 | 参数默认值、拒绝类别、控制器调用轨迹 |
| 10 | 走路规划 `walk_model.py`、`walk_plan.py` | 未开始 | 完整模拟走路（卡住、弱偏航、缩短的期限、边缘跳） |

审查建议做完第 5 阶段停下来评估一次可维护性。维护者 12-12 定了：第 5 阶段之后在干净的底子上重做走路的感知（快帧上的连续定位、起跳前的对准）；所以 4、5 阶段把感知和地图几何放进单向依赖、没有走路状态的模块。

### B2（下一任先做；协调者 12-12 19:1x 定的，第 5 阶段之前）

规律：4a 留下 `LABEL_CENTRES`/`label_span`/`LABEL_*`/`MIN_LABELS` 和 `HEARTS_FORM`/`UID_FORM`/`TRACKER_DISTANCE_FORM`，4b 留下 `in_hearts_slot`/`fragments_clear`/`contacts_clear`（还有 `_slots`/`HUD_SLOTS`/`BLOCK_PX`），都是因为一个版面常量在大环上的模块里：`actions.HUD_LABEL_ROW`（`move.LABEL_CENTRES = HUD_LABEL_ROW`）、`account.UID_PREFIX`/`UID_DIGITS`/`in_slot`（`UID_BOX_*`）。做法同叶子那一步：

1. 这些常量原样进一个叶子（建议新叶子 `hud_layout.py`：游戏 HUD 的固定文字位置和 UID 行的形状，随账号、版本变；`screen_size` 只放设备帧和控件位置，变的原因不同）：`HUD_LABEL_ROW`（连同上面的注释）、`UID_PREFIX`、`UID_DIGITS`、`UID_TEXT`（同一段注释管着它）、`UID_BOX_X0/Y0/H/X1`、`in_slot`（只读 `UID_BOX_*`；不搬它 move 就还得导入 account）。`actions`、`account` 原样再导出同一批对象（同一性测试）；`account.Binding`、`read_slot`、`SLOT`、`slot_read` 等决定账号的东西不动。`move` 改为从叶子导入。
2. 然后 4a 的留下件进 `walk_text`、4b 的进 `walk_contacts`（`_slots`、`HUD_SLOTS`、`BLOCK_PX`——先看 `BLOCK_PX` 在 move 里还有谁读——、`in_hearts_slot`、`fragments_clear`、`contacts_clear`；`pips_only` 读 `contacts_clear`，留在 move 也行），`move` 再导出。第六个 UID 变异（`fragments_clear` 里 `# risk 550` 那行）跟着进 walk_contacts：`RiskUidLineTests.test_mutations` 已经按「哪个文件含目标文本就变异哪个」写好，不用改。
3. 注意：`test_android_actions.py` 有 `patch.object(actions, "HUD_LABEL_ROW", …)`：actions 的函数读的是 actions 自己的全局名（再导出后仍是），pages 按 `actions.HUD_LABEL_ROW` 属性读，都还拦得到；搬进叶子的代码里不能有在调用时读 `HUD_LABEL_ROW` 的函数（否则补丁拦不到）。`test_android_move` 断言 `move.LABEL_CENTRES is actions.HUD_LABEL_ROW`；`test_android_account` 断言 `move.UID_FORM.pattern.startswith(account.UID_PREFIX)`。`teleport` 函数内 `from android.account import in_slot`（再导出后照常）。若某个常量不能原样搬（由环上的东西算出，或者有守卫在调用时按模块属性读、再导出会破），停在那一个，写清楚原因。第九十一任 19:3x 查过：没有测试经 `patch`/`patch.object` 打在 B2 要搬的名字上（`LABEL_*`、`label_span`、`*_FORM`、`_slots`、`HUD_SLOTS`、`BLOCK_PX`、`in_hearts_slot`、`fragments_clear`、`contacts_clear`、`in_slot`、`UID_TEXT`、`UID_BOX_*`），换别的补丁形式前再 grep 一次；`move` 对 `account` 只有那一条顶层导入；`BLOCK_PX`（move 约 2395 行）上面那段注释还讲 UID 角的 ping 等，搬前看清它管哪几行；`account.py` 139 行另一个函数也调 `in_slot`（经再导出照常）。walk_text 的测试断言它只导入 `__future__`、`re`，进叶子后要改成也许可叶子（加，不是放松）。
4. **4b 另一处留下件**：`joystick_reach`、`_other_controls`、`REACH_STEP`、`REACH_EDGE_PX`、`FRAME_W/H` 留在 move，因为 `_other_controls` 函数内 `from android.minimap import CENTER, RADIUS`，`minimap → paths` 在大环上（`cycle minimap paths`）。要搬先把 `minimap.CENTER/RADIUS` 的来源理清（它们是不是 `navigation.models` 的 `MINIMAP_CENTER/RADIUS`）。`patch.object(move, "joystick_reach")` 的调用方（Walker、RuntimeIo）都在 move。
5. pips（`ITEM_PIPS`、`PIP_*`、`item_pips`、`pips_mask`……）是感知但留在 move：测试打 `move.item_pips`、`move.PIP_SCORE` 补丁。要搬就同时把补丁目标改到新模块（第 3 阶段的做法），并证明补丁拦到同一批调用。

### 第 5 阶段（B2 之后）

`teleport.py` → `map_geometry.py`：`Pose`、`WorldMap`、匹配阈值、`texture_share`、`agrees`、`blank_at`、`plan_drag`。`Teleport.send` 和两帧约定不动形状和位置（审查第 3 节）。同一性：合成分数面、边缘位姿的选择、残差掩码、拖动端点逐字节相同。**补丁**：测试打 `teleport.LOCATE_MIN`、`EDGE_COVER`——若读它们的函数搬走，补丁就拦不到，先列出所有补丁形式（字符串、`patch.object`、`setattr`、赋值、`patch.dict`）再定搬哪些。主要风险是边缘回退被意外改变。`teleport.py`、`move.py`、`gesture.py` 不整个读：按函数读，用 `tools/mv.py`、`cut.py` 按行段搬。

## 没动的怪处（交给协调者，不在搬代码时修）

1. `move.Observation.captured`：`observation_of` 和 `__post_init__` 会填它，但 `agent/android/` 里没有人读它（决策年龄从 `at`，即截图请求发出时算）。是诊断字段还是遗留，待定。
2. `test_android_move.py` 的 `RiskUidLineTests.test_mutations` 和 `test_android_steer_chain.py` 的 `Mutations` 按原文字符串（含 `# risk 550` 这样的注释）做替换；改这些行的注释会让测试失败（审查建议以后换成 AST 变异或注入谓词，保留已有的反例）。4b 起 UID 行变异在 `walk_contacts.py`、`move.py` 里找含目标文本的那一个文件（要求恰好一个文件含一次），walk_contacts 的变异副本以 `android.walk_contacts` 的名字放进 `sys.modules`，move 的变异副本导入它，结束后复原；steer_chain 的 19 个仍只看 `move.py`，搬它们的目标代码时要同样处理。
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

## 检查（CI 里两个工作流都跑，在 UID 检查之后）

- `scripts/android/check_budgets.py`：`agent/android/`、`scripts/android/`、`scripts/android_test_support/`、`scripts/test_android_*.py` 的大小预算（产品文件 700 行、测试文件 1200、函数 80、类 400；嵌套函数和方法各自算，`def` 行到最后一行，不算装饰器）。基线 `scripts/android/budgets_baseline.txt` 只能变小：新违规失败、变大失败、变小但没降基线失败、已经不违规但没删失败。
- `scripts/android/check_imports.py`：`agent/android/*.py` 的导入图（函数内的导入也算）。三类实例：`cycle A B`（这条边在导入环上）、`library A B`（库模块导入任务模块）、`private A B._x`（任务模块用另一个任务模块的私有名）。基线 `scripts/android/imports_baseline.txt` 只能删。每个模块都要在 `TASKS`/`ENTRIES`/`LIBRARY` 里恰好出现一次，新模块先归类。
- **`check_imports.py` 拒绝什么、看不到什么**（协调者 12-12：检查器自己不能变成它要管的东西——它自己 451 行、最长函数 66 行，不在基线里）。直接拒绝、不能进基线：`agent/android/` 下的子包；没归类或归类了却不存在的模块；任何提到 `import_module`/`__import__` 这个名字（导入、调用、存进变量）而 `DYNAMIC_EDGES` 没有条目的模块。按 Python 的作用域解析（不拒绝）：函数内导入的别名、内层遮住外层、参数、推导式变量、`global`/`nonlocal`、默认值/装饰器/基类在外层作用域求值、同一作用域里条件导入的几个模块都算。曾考虑「同名既绑模块又绑别的就拒绝」这种更保守的规则：今天的产品代码里有 5 处合法的这种写法（`crystal_route` 的 `accounts`、`crystal_scan`/`crystal_tree` 的 `cr`、`runtime` 的 `gesture`、`walk_probe` 的 `steer`），拒绝就得改产品代码，所以没用。**明知看不到**：赋值别名（`r = realm` 后 `r._x`）、`getattr(realm, "_x")`、推导式里的海象赋值、`exec`、类体里的名字在其方法中可见这种非 Python 语义的写法。
- **TEST_IMPORT**（第八十七任，没有基线，出现就失败）：任何 `scripts/test_android_*.py` 导入另一个测试文件（导入写在哪一层都算，也包括字符串里子脚本的导入，见上）。共用的东西放进 `scripts/android_test_support/`。`check_cpu_inference.py` 也扫这个目录。
- **更新基线**：代码变小以后跑 `python -B scripts/android/check_budgets.py --update`（或 `check_imports.py --update`），把基线的变化一起提交。`--update` 遇到新增或变大会拒绝写；确实要放行（比如把大函数原样搬进新模块）时加 `--allow-growth`，基线的 diff 就是要审查的例外，提交说明里写理由。
- 12-12 的基线（第九十一任之后）：大小 82 条（`move.py` 4,519 → 4,354（4a）→ 4,101（4b）；`gesture.py` 882 → 870），导入 133 条（第八十九任 156 → 134，叶子那步去掉 `cycle gesture __init__`；剩环上的边、`pages → shop`、`private exchange shop._overlaps`）。

## 工具（不在仓库里）

`android-speed` 工作树 `.build/refactor/l91/`（第九十一任，含前几任的）：`hjob.sh`（负载高于 9 先等，再拿 mkdir 锁；拿不到不跑；`owner` 里改成自己的编号）、`runset.sh LIST OUTDIR`（逐个文件在锁下跑 `-v`）、`checks.sh BASE`（工作流的七项静态检查）、`walktrace.sh TAG`、`trace_both.sh TAG`（走路、传送、far_bar 轨迹）、`tools/gtrace.py OUT`（手势测试的 ScriptedController 调用轨迹；比对时把 5 位以上的小数抹掉，那是主机单调时钟）、`tools/golden4.py OUT`（第 4 阶段黄金脚本，只经 `android.move`；`PYTHONHASHSEED=0`，比对时抹掉 ` at 0x…`）、`tools/mv.py SRC DEST NAME… --dry`（报告行段、需要的导入、要导回的名字；**zsh 不拆分变量，名字表用 `$(cat 文件)`**）、`tools/cut.py SRC DEST MVLOG`（按行段剪切，不重打字）、`tools/deps.py FILE LO HI`、`tools/ids.py LOG OUT`（测试 id 与结果）、`stageA/`、`stageB/`（两步的搬移脚本、证明脚本）、`oldlayout.sh`、`sentinel.sh`、`review-prompt*.md`、`review-*-r1.md`。


# 安卓重构线交接（2026-12-12 起，第八十五任开线）

**现状（12-12 13:59）**：`origin/android-on-upstream` = `b2fdd284`（第 0 阶段、小改、第 1 阶段第一部分、两轮审查修复）。推前锁下全部 59 个测试文件都过，58 个旧文件的测试 id 与结果和重构前逐条相同。下一任：先做第 1 阶段余下部分，再第 2 阶段。

维护者 12-12：「以后中频让 gpt 6.3 astra review 代码架构方面能优化也优化吧 别搞成屎山代码」。依据是 12-12 对 `4dfaf918` 的一次 GPT-6.3-Astra 架构审查（诊断、十个阶段、不能动的安全件、约定、十项小改）。审查原文不在仓库里，这里只记它的结论和本线的进度。

## 规则（每一阶段都一样）

- **只搬不改**：同一个提交里不顺手修行为；看到的怪处记在下面「没动的怪处」，交给协调者。
- **先定性再搬**：搬之前在旧布局上记下每个受影响测试文件的测试 id 和结果，以及代表性模拟走路的完整轨迹（手势记录器的每次调用、假时钟读数）；搬完同样的 id 全过、轨迹逐字节相同。不删、不改名、不放松任何测试；提交说明写每个文件的测试数。
- 审查第 3 节的安全件不改形状：`pages.tap_on_page`/`tap_on_layer`/`swipe_on_page`/`Teleport.send`、`AndroidRuntime._dispatch_touch`/`gesture.perform`、`test_android_isolation.py`、`actions.read_screen`/`pages.nothing_recognised`/`move.first_frame_rule`、`account.Binding`/`claim_records.PendingRecord`/`crystal_route.BellRecord`、`android_run.rs`；`fast_frames.py`、`shell_pipe.py` 不动。只有 `runtime.py`、`gesture.py` 发输入，新帮手不发。
- 注释：搬代码时，带编号的事故经过只有在 `docs/android-support-plan.md` 同一风险号下已有同样叙述时（grep 确认）才可缩成「不变量、单位、证据范围、风险 N」，否则原样保留。
- 每个有分量的单元一次 GPT-6.3-Astra 审查（一轮 + 至多一次只看修复的复查），审查只给干净检出（`review-tree`），提示词开头是数据规则原文。重构线风险编号 900 起（目前没用到）。

## 十个阶段

| 阶段 | 内容 | 状态 | 用过的同一性检查 |
| --- | --- | --- | --- |
| 0 | 护栏：大小预算、导入方向两个检查进 CI | **完成** `32a72a4c`，审查修复 `3999b1fc`、`b2fdd284` | 合成树测试（`test_android_arch_checks.py` 22 条） |
| 小改 | 审查第 5 节十项 | **完成** `506efed0` | 删除前 grep Python、测试、工具、Rust、TS、JSON；全部 58 个测试文件过 |
| 1 | 测试基础设施 `scripts/android_test_support/` | **第一部分完成** `c6c6f335`；余下见下 | 12 个文件 id 与结果逐条相同；move、steer_chain、route_resume、far_bar 全部 FakeIo 调用轨迹逐字节相同；两处源码变异仍然咬 |
| 2 | 路线策略 → `walk_routes.py`（`Goal`、`route_goals`、`float_jumps`、六张手标路线表和校验；`move.route_goals`/`move.Goal` 留兼容导出；`patch.dict` 测试依赖的同一个 dict） | 下一步 | 每条支持路线的目标和漂浮计划、坏表拒绝，旧新对照快照 |
| 3 | 共用屏幕测量 `screen_rows.py`、`reward_layer.py`（把 realm/dig 当基础设施的用法挪出来） | 未开始 | 读失败、重复框、等面积、半层的黄金样例 |
| 4 | 走路感知 `walk_text.py`、`walk_contacts.py`（move.py 2168–2854） | 未开始 | 阈值边界 OCR 行、接触净空；六个 UID 行变异全部仍可检出（变异测试要跟着改目标文件） |
| 5 | 地图几何 `map_geometry.py`（`Pose`、`WorldMap`、匹配、`plan_drag`） | 未开始 | 分数面、边缘位姿、残差掩码、拖动端点 |
| 6 | 产品与开发分开（`DiagnosticIo` → `walk_diagnostics.py`，`crystal_dev.py`，`run_product`） | 未开始 | 公开/畸形/开发调用矩阵 |
| 7 | 每次走路的漂浮上限 `WalkLimits`（去掉 `crystal_walk` 对 `move.FLOAT_MAX_HOLD_S` 的全局改写） | 未开始 | 有上限/无上限、续走 |
| 8 | 页面等待 `page_wait.wait_state()`（只 daily、monthly） | 未开始 | 脚本化无效帧、淡入、超时边界 |
| 9 | 探针拆分（`tool_runtime.py`、`probe_survey.py`，去掉 runner/probe 循环） | 未开始 | 参数默认值、拒绝类别、控制器调用轨迹 |
| 10 | 走路规划 `walk_model.py`、`walk_plan.py` | 未开始 | 完整模拟走路（卡住、弱偏航、缩短的期限、边缘跳） |

审查建议做完第 5 阶段停下来评估一次可维护性。

### 第 1 阶段余下的部分（下一任先做这个，再做第 2 阶段）

测试模块之间还在互相导入（目标：一个都不剩，共用的东西进 `android_test_support/`）：

- `test_android_far_bar` ← `test_android_teleport`（`Game`、`HudIo`、`scripted_rt`、`patched`、`teleporter`、`HUB`、`pages`）：传送模拟器在 teleport 测试第 384–758 行左右（框常量、`Frame`、`FakeWorld`、`SeaWorld`、`stub_classify`、`Game`、`HudIo`、`scripted_rt`、`patched`、`teleporter`、`transport`），搬成 `android_test_support/teleport.py`，同一性用 teleport、far_bar 的 id 和 `HudIo` 轨迹。
- `test_android_backend` 被 actions、core、fast_frames、isolation、shell_pipe、tasks 导入（`FreshAndroidState`、`advancing_snapshots`、`android_run`、`INFO`、`FOCUS_*`、`FakeShellController`、`LATER`、`SETTLED`、`HAS_FLOCK`）。**注意**：导入 backend 有副作用（把 `MAANIKKI_DATA_DIR` 设到临时目录），搬的时候这个副作用要原样保住或改成显式的、范围明确的设置，并逐文件核对。
- `test_android_actions`（`Scripted`、`BANNER_TEXT`、`duplicate`）← monthly、isolation、overlay、tasks；`test_android_weekly`（`MISS`、`SHOP`、`result`、`row`）← exchange；`test_android_realm` ← monster；`test_android_walk_hud`（`bar_frame`、`bar_obs`、`hud_frame`）← name_parts、sticky_name；`test_android_daily`（`COMPOSE`、`PAGES`）← daily_framework；三对 `*_framework` / `*_framework_2` 互相导入 `run`。
- 其他文件里还有各自的 `Clock`（fast_frames、gesture、route_resume）：语义不同就留着（审查约定 7：语义不同的模拟器各自保留）。

## GPT 审查的结论（第八十五任这一单元）

GPT-6.3-Astra 对 `4dfaf918..c6c6f335` 一轮（12-12 13:41–14:0x；第一次 13:3x 因主机重启中断，重跑）。没有发现产品行为或输入的变化；25 个源码变异全部仍然咬；12 个改过的测试文件的 1,190 个测试方法按 AST 与基线一致。

**必须修（已修）**：
1. Windows 的嵌入式 Python 不把脚本目录放进 `sys.path`：`test_android_move.py`、`test_android_test_support.py` 只加了 `agent/`，导不进 `android_test_support`。两处都加上 `scripts/`。
2. `check_imports.py` 的别名是整模块一张表，两个函数里同名别名互相覆盖，能藏住跨任务私有引用。改成按词法作用域解析（内层遮住外层、参数和赋值算遮住、同一作用域里条件导入的几个模块都算）。
3. 子包逃过分类和依赖检查：现在 `agent/android/` 下出现子目录里的 `.py` 就直接失败（不能进基线），要先扩展检查。
4. 漏掉的环边：裸 `import android` 后读 `android.X`（现在算一条到 `__init__` 的边；`import android as a` 后 `a.realm._x` 也认得）；按名字的动态导入（整串是 `"android.x"` 的字符串常量算边；`dev_actions` 用 `f"android.{flow_module}"` 拼的两条写在 `DYNAMIC_EDGES`，有测试核对源码里仍有这两个名字）。

**复查（一次，只看修复，13:49–13:5x，`3999b1fc`）**：Windows 路径修复确认（12 个文件都在导入前自己加了 `scripts/`），产品和测试强度无变化。又找到三处检查本身的漏洞，按上限不再送审，自己修了并加回归测试：推导式的循环变量当成了外层绑定、`global`/`nonlocal` 没处理、默认值和装饰器在新作用域里解析（三者现在都按 Python 的作用域规则）；`load = importlib.import_module` 这样的可调用别名逃过 DYNAMIC（现在只要出现 `import_module`/`__import__` 这个名字就算）；DYNAMIC_EDGES 的测试只单向（现在双向：`agent_main.ACTION_MODULES` 和 `dev_actions` 里 `_run_dev` 的最后一个参数必须恰好等于表里的条目）。

**记下（没修）**：基线只对当前树检查，`--update --allow-growth` 或手改基线就绕过了只减不增（有意的、靠审查的例外）；赋值别名（`r = realm`）和真正的动态导入仍然看不到；同模块自导入不算边；推导式里的变量名当作外层作用域的绑定（同名时会遮住导入，极少见）；装饰器行不计入函数大小（有意）；`far_bar` 仍导入 teleport 测试模块（第 1 阶段余下部分）。两处旧位置的说明文字（steer_chain、route_resume）已改。

## 没动的怪处（交给协调者，不在搬代码时修）

1. `move.Observation.captured`：`observation_of` 和 `__post_init__` 会填它，但 `agent/android/` 里没有人读它（决策年龄从 `at`，即截图请求发出时算）。是诊断字段还是遗留，待定。
2. `test_android_move.py` 的 `RiskUidLineTests.test_mutations` 和 `test_android_steer_chain.py` 的 `Mutations` 按 `move.py` 的原文字符串（含 `# risk 550` 这样的注释）做替换；改这些行的注释或把函数搬出 `move.py` 都会让测试失败（审查建议以后换成 AST 变异或注入谓词，保留已有的反例）。第 4 阶段搬 `move.py` 2168–2854 时必须同时改目标文件。
3. `test_android_route_resume.py` 以前只在第一次 `from test_android_move import ...` 之后才换掉 `walk_hud.missing`（之前跑的测试用真函数）；现在整个模块都换。结果、轨迹都相同，只是记一笔。

## 两个检查（CI 里两个工作流都跑，在 UID 检查之后）

- `scripts/android/check_budgets.py`：`agent/android/`、`scripts/android/`、`scripts/android_test_support/`、`scripts/test_android_*.py` 的大小预算（产品文件 700 行、测试文件 1200、函数 80、类 400；嵌套函数和方法各自算，`def` 行到最后一行，不算装饰器）。基线 `scripts/android/budgets_baseline.txt` 只能变小：新违规失败、变大失败、变小但没降基线失败、已经不违规但没删失败。
- `scripts/android/check_imports.py`：`agent/android/*.py` 的导入图（函数内的导入也算）。三类实例：`cycle A B`（这条边在导入环上）、`library A B`（库模块导入任务模块）、`private A B._x`（任务模块用另一个任务模块的私有名）。基线 `scripts/android/imports_baseline.txt` 只能删。每个模块都要在 `TASKS`/`ENTRIES`/`LIBRARY` 里恰好出现一次，新模块先归类。
- **`check_imports.py` 拒绝什么、看不到什么**（协调者 12-12：检查器自己不能变成它要管的东西——它自己 403 行、最长函数 66 行，不在基线里）。直接拒绝、不能进基线：`agent/android/` 下的子包；没归类或归类了却不存在的模块；任何提到 `import_module`/`__import__` 这个名字（导入、调用、存进变量）而 `DYNAMIC_EDGES` 没有条目的模块。按 Python 的作用域解析（不拒绝）：函数内导入的别名、内层遮住外层、参数、推导式变量、`global`/`nonlocal`、默认值/装饰器/基类在外层作用域求值、同一作用域里条件导入的几个模块都算。曾考虑「同名既绑模块又绑别的就拒绝」这种更保守的规则：今天的产品代码里有 5 处合法的这种写法（`crystal_route` 的 `accounts`、`crystal_scan`/`crystal_tree` 的 `cr`、`runtime` 的 `gesture`、`walk_probe` 的 `steer`），拒绝就得改产品代码，所以没用。**明知看不到**：赋值别名（`r = realm` 后 `r._x`）、`getattr(realm, "_x")`、推导式里的海象赋值、`exec`、类体里的名字在其方法中可见这种非 Python 语义的写法。
- **更新基线**：代码变小以后跑 `python -B scripts/android/check_budgets.py --update`（或 `check_imports.py --update`），把基线的变化一起提交。`--update` 遇到新增或变大会拒绝写；确实要放行（比如把大函数原样搬进新模块）时加 `--allow-growth`，基线的 diff 就是要审查的例外，提交说明里写理由。
- 12-12 的基线：大小 82 条（`move.py` 4,600 行级、`Walker._walk` 等），导入 156 条（137 条环上的边、`pages → shop`、18 条任务间私有引用，几乎都指向 `realm` 和 `shop`，正是第 3 阶段要拆的）。

## 工具（不在仓库里）

`android-speed` 工作树的 `.build/refactor/l85/`：`hjob.sh`（重任务锁，主人写「lead 85 (refactor)」）、`allrun_v.sh FIRST LAST`（`all/files.txt` 里的文件逐个在锁下跑 `-v`）、`tools/ids.py LOG OUT`（从 `-v` 日志取测试 id 和结果，和「Ran N」核对数量）、`tools/trace.py TESTMODULE OUT`（给 `FakeIo` 的每个方法加记录，跑整个测试模块，写出每条测试的调用、参数、假时钟前后读数、返回值；新旧布局都能用）、`char/`（第 1 阶段前后的 id 和轨迹）、`review-prompt.md`。

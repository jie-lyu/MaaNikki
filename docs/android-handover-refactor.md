# 安卓重构线交接（2026-12-12 起，第八十五任开线）

**现状（12-12 15:40）**：`origin/android-on-upstream` = `29b37fe6`（第 0 阶段、小改、第 1 阶段、第 2 阶段，第八十七任的审查修复）。推前锁下全部 60 个测试文件都过，两个工作流的结果见提交后的 CI。下一任：第 3 阶段（见下）。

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
| 3 | 共用屏幕测量 `screen_rows.py`、`reward_layer.py`（把 realm/dig 当基础设施的用法挪出来） | **下一步** | 读失败、重复框、等面积、半层的黄金样例 |
| 4 | 走路感知 `walk_text.py`、`walk_contacts.py`（move.py 2168–2854） | 未开始 | 阈值边界 OCR 行、接触净空；六个 UID 行变异全部仍可检出（变异测试要跟着改目标文件） |
| 5 | 地图几何 `map_geometry.py`（`Pose`、`WorldMap`、匹配、`plan_drag`） | 未开始 | 分数面、边缘位姿、残差掩码、拖动端点 |
| 6 | 产品与开发分开（`DiagnosticIo` → `walk_diagnostics.py`，`crystal_dev.py`，`run_product`） | 未开始 | 公开/畸形/开发调用矩阵 |
| 7 | 每次走路的漂浮上限 `WalkLimits`（去掉 `crystal_walk` 对 `move.FLOAT_MAX_HOLD_S` 的全局改写） | 未开始 | 有上限/无上限、续走 |
| 8 | 页面等待 `page_wait.wait_state()`（只 daily、monthly） | 未开始 | 脚本化无效帧、淡入、超时边界 |
| 9 | 探针拆分（`tool_runtime.py`、`probe_survey.py`，去掉 runner/probe 循环） | 未开始 | 参数默认值、拒绝类别、控制器调用轨迹 |
| 10 | 走路规划 `walk_model.py`、`walk_plan.py` | 未开始 | 完整模拟走路（卡住、弱偏航、缩短的期限、边缘跳） |

审查建议做完第 5 阶段停下来评估一次可维护性。

### 第 3 阶段（下一任先做）

审查原文第 2 节第 3 行：建 `screen_rows.py`（重叠的 OCR 读数、UID 角排除、框几何、去重）和 `reward_layer.py`（共用证据和节点常量），把 crown、jihua_flow、lookbook、monthly、probe 对 `realm`/`dig` 的基础设施式用法挪出来，任务各自的接受策略留在原处。同一性：读失败、重复框、等面积并列、半层的黄金样例，丢掉危险检查用到的完整框集合是主要风险。导入基线里 18 条任务间私有引用几乎都指向 `realm`、`shop`，搬完应该能删掉一批（`check_imports.py --update`）。动手前先问页面线（`git -C …/android-pages log --stat origin/android-on-upstream..HEAD`）在改哪些文件：第八十六任 12-12 刚改过 `crown.py`、`lookbook.py`、`photo.py`、`daily.py`、`wish_scan.py`。

### 第 1 阶段：数据目录（第八十七任的证据）

以前导入 `test_android_backend` 会顺手把 `MAANIKKI_DATA_DIR` 设到临时目录，导入它的文件都靠这个。现在 `android_test_support/data_root.py` 的 `use_temporary_data_root()` 做同一件事，在 actions、backend、core、fast_frames、tasks 里原位显式调用（`android/paths.py` 在第一次导入时把 `DATA_ROOT` 定死，所以要在原来的位置调用）；`android_test_support/backend.py` 不改任何环境变量。每个文件都把 `MAANIKKI_DATA_DIR` 指到一个空的哨兵目录跑，结果：搬前 25 个文件都不往里写；关掉 backend 的重定向后只有 core（13 项：logs/android/messages、logs/performance）和 backend 自己写进去，其余 7 个导入者不写；搬后都不写；关掉 core 的显式调用后又会写。shell_pipe、monthly、overlay 原来只在测试方法里导入它，现在不调用（两种情况下都不写）。审查找出 overlay、monthly、far_bar 原来还靠被导入的测试模块拿到 `MAAFW_BINARY_PATH` 的默认值（Windows 的 maa 包没有 bin），现在各自设置。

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

## 检查（CI 里两个工作流都跑，在 UID 检查之后）

- `scripts/android/check_budgets.py`：`agent/android/`、`scripts/android/`、`scripts/android_test_support/`、`scripts/test_android_*.py` 的大小预算（产品文件 700 行、测试文件 1200、函数 80、类 400；嵌套函数和方法各自算，`def` 行到最后一行，不算装饰器）。基线 `scripts/android/budgets_baseline.txt` 只能变小：新违规失败、变大失败、变小但没降基线失败、已经不违规但没删失败。
- `scripts/android/check_imports.py`：`agent/android/*.py` 的导入图（函数内的导入也算）。三类实例：`cycle A B`（这条边在导入环上）、`library A B`（库模块导入任务模块）、`private A B._x`（任务模块用另一个任务模块的私有名）。基线 `scripts/android/imports_baseline.txt` 只能删。每个模块都要在 `TASKS`/`ENTRIES`/`LIBRARY` 里恰好出现一次，新模块先归类。
- **`check_imports.py` 拒绝什么、看不到什么**（协调者 12-12：检查器自己不能变成它要管的东西——它自己 451 行、最长函数 66 行，不在基线里）。直接拒绝、不能进基线：`agent/android/` 下的子包；没归类或归类了却不存在的模块；任何提到 `import_module`/`__import__` 这个名字（导入、调用、存进变量）而 `DYNAMIC_EDGES` 没有条目的模块。按 Python 的作用域解析（不拒绝）：函数内导入的别名、内层遮住外层、参数、推导式变量、`global`/`nonlocal`、默认值/装饰器/基类在外层作用域求值、同一作用域里条件导入的几个模块都算。曾考虑「同名既绑模块又绑别的就拒绝」这种更保守的规则：今天的产品代码里有 5 处合法的这种写法（`crystal_route` 的 `accounts`、`crystal_scan`/`crystal_tree` 的 `cr`、`runtime` 的 `gesture`、`walk_probe` 的 `steer`），拒绝就得改产品代码，所以没用。**明知看不到**：赋值别名（`r = realm` 后 `r._x`）、`getattr(realm, "_x")`、推导式里的海象赋值、`exec`、类体里的名字在其方法中可见这种非 Python 语义的写法。
- **TEST_IMPORT**（第八十七任，没有基线，出现就失败）：任何 `scripts/test_android_*.py` 导入另一个测试文件（导入写在哪一层都算，也包括字符串里子脚本的导入，见上）。共用的东西放进 `scripts/android_test_support/`。`check_cpu_inference.py` 也扫这个目录。
- **更新基线**：代码变小以后跑 `python -B scripts/android/check_budgets.py --update`（或 `check_imports.py --update`），把基线的变化一起提交。`--update` 遇到新增或变大会拒绝写；确实要放行（比如把大函数原样搬进新模块）时加 `--allow-growth`，基线的 diff 就是要审查的例外，提交说明里写理由。
- 12-12 的基线（第八十七任之后）：大小 82 条（`move.py` 4,519 行、八个测试文件降了、`Walker._walk` 等），导入 156 条（137 条环上的边、`pages → shop`、18 条任务间私有引用，几乎都指向 `realm` 和 `shop`，正是第 3 阶段要拆的）。

## 工具（不在仓库里）

`android-speed` 工作树的 `.build/refactor/l85/`（第八十五任）和 `.build/refactor/l87/`（第八十七任）：`hjob.sh`（重任务锁，`owner` 里写「lead 87 (refactor)」，用的时候改成自己的编号）、`runset.sh LIST OUTDIR`（逐个文件在锁下跑 `-v`）、`sentinel.sh LIST OUTDIR`（逐个文件用空的哨兵数据根跑，报告哨兵目录里多出来的东西）、`oldlayout.sh BASE CMD…`（先把工作区提交成临时提交，`scripts`、`agent` 换回 BASE，跑 CMD，再原样恢复；用来在旧布局上取基线）、`tools/mv.py SRC DEST NAME… [--closure] [--keep=…] [--dry]`（按行段把顶层定义连同紧贴的注释原样剪走，报告搬走的代码读了哪些导入、原文件要导回哪些名字）、`tools/defs.py`（顶层定义的行段）、`tools/ids.py`（测试 id 和结果）、`tools/trace.py`（走路模拟器 FakeIo 轨迹）、`tools/trace_tp.py`（传送模拟器 HudIo/Game/FakeWorld 轨迹）、`tools/routes_snap.py OUT`（路线策略快照）、`tools/xi.py`（测试模块之间的导入）、`tools/unused.py`（没用到的顶层导入）、`review-prompt*.md`、`review-r*.md`。

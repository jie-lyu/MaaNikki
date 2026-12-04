# P3 移植对照：资源和工具

[设计文档](android-on-upstream-design.md) · [计划文档](android-support-plan.md) · [P2 逐方法对照](android-p2-method-map.md)

这是 P3（资源和工具）的审查输入。旧栈指 `android-emulator` 分支 `5fee6e53`（工作目录 `orange-spider`，只读：逐行对照只经 Git 读它（`git ls-tree`、`git cat-file`），离线回放跑的是 `git archive` 解出来的副本 `/tmp/p3-old`；旧工作目录前后 `git status --short --ignored` 完全相同）。本文按 Codex 第一轮审查（`bcde2d4b..82988244`，七条立即修、四条记录）和窄审（`82988244..4b1a8d20`，七条；按协调者的范围裁剪，第 5 条没修，记为风险 183）修过之后重新生成。按设计第 5 节，P3 只审机械证据：导入归一后的逐行对照、旧新离线回放结果相同、测试通过，加上真正新写的部分。

## 结论

- **意料之外的不同：没有。** `scripts/android/compare_port.py --step P3` 报告的每一处剩余差异都属于下面第 2 节列出的有意改动。
- **离线回放：88 张 3.0 帧，88 张相同，0 张不同，0 张跳过**；两边每张帧都是有效的分类（没有异常，画面、理由、标题、目标框齐全，7 个命名动作各有一个有效的计划点击或拒绝），画面分类、每个目标框、分类理由和页面标题（这两样只在内存里比，不落盘）、7 个命名动作的计划点击（共 616 个）旧栈和新分支完全一致。内存峰值：旧 923 MB、新 989 MB（上限 3 GB）。
- **推迟到 P4 的工具**：`move_frames.py`、`teleport_frames.py`（它们读的 `android.move`、`android.minimap`、`android.teleport`、`android.crystal_route` 是 P4 的模块）。

## 1. 怎么对照

### 1.1 导入归一后的逐行对照

`scripts/android/compare_port.py` 有两张表：

- 旧的一边只经 Git 读（`--old-repo <orange-spider> --old-rev 5fee6e53`：`git ls-tree` 定清单、`git cat-file` 取内容），新的一边是本分支 `git ls-files` 列出的文件（读工作区）。所以清单两边都是跟踪的文件：没跟踪的、缓存文件进不来，跟踪的一个也不会漏。
- 归一的范围（第一轮审查第 4 条之后）：**资源 JSON、Markdown、图片和其他非 Python 文件逐字节比，不做任何改名；字节不同就是「不同」**（窄审第 4 条之后，换行符和文件末尾的换行也算，差异里用 `[CRLF]`、`[no newline at end]` 标出）。 Python 文件里，`IMPORT_RENAMES` 只作用在导入行上（P2 方法对照第 1 节的改名：`host.android` → `android`，`from host import …` → `android.device`/`android.target`，`app_paths` → `android.paths`，`task_control` 的名字 → 安卓会话的名字，`performance.record`、`message_log.redact`，脚本搬家后的模块名）；`DOC_RENAMES` 只作用在注释和文档字符串里（用 `tokenize` 和 `ast` 找；同样的改名加上脚本路径、`MAANIKKI_DATA_ROOT` → `MAANIKKI_DATA_DIR`、`MaaNikki_AndroidCheck` → `MaaNikki_Android_Check`）；此外只有每个文件对自己列出的 `call_sites`，每条是一个明确的调用点或字段（例如测试里的 `patch("host.android.minimap.…")`、运行器测试里的入口名 `"MaaNikki_AndroidCheck"`、开发目录的 `parents[1]`）。代码里其余的字符串不改。已知的局限（风险 183，窄审第 5 条，没修）：这三类改名按整行而不是按精确的语法片段作用，构造的输入（例如赋给变量的多行字符串里恰好有一行以 `from host.android import` 开头）可能让工具把一处改动报成「归一后相同」或反过来；P3 的真实数据另有独立核对。报告里每个文件写明三类改名各改了多少行。
- `PAIRS`：文件对（旧路径、新路径、属于哪一步、该对自己的改名）。目录对按相对路径逐个文件比，图片按字节比。P4 往里加页面模块即可复用。

归一之后仍不同的行逐条列出（旧行号、新行号）。完整输出见附录；重写的三个文件（叠加文件、接口合成、叠加测试）不列逐行差异，按新代码审。

复现：

```
python3 -I scripts/android/compare_port.py --old-repo <orange-spider> --old-rev 5fee6e53 --step P3
```

未知的 `--step`、选出来是空的、表里的某一对两边都没有跟踪的文件、或者选出来的所有文件对里没有一个文件两边都有（什么都没比，窄审第 6 条），都报错退出。报告写明两边都有、真正比较过的文件数：P3 是 152 个。

汇总（和修之前相同）：154 个文件里 137 个逐字节相同（`resource_android/` 41 个中 36 个，含全部 26 张图和 `catalog.json`；`scripts/fixtures/android/` 100 个全部；`replay.py`），2 个归一后相同（`fresh_check.py`、`account_frames.py`），13 个不同，1 个只在旧栈（`android_check.json`），1 个只在新分支（`android_entries.json`）。

### 1.2 离线回放对照

`scripts/android/replay_compare.py`：旧栈的代码（`/tmp/p3-old`，带 `maafw` 链接）和新分支各起一个子进程，**一个跑完再跑另一个**，前台，各自用自己的 `scripts/android/replay.py`（整个回放一个识别器，内存上限 3 GB，每边 360 秒的时限），对每张帧做和 `probe.py screen --frame` 一样的分类（`probe.android_screen`：画面、目标框，以及每个命名动作会点哪里或为什么拒绝）。页面标题不在 `android_screen` 的输出里，子进程记下同一次 `read_screen` 的结果，把标题也拿出来比。两个子进程的输出只在父进程内存里比较；写到 `.build/p3/` 的只有帧的序号、画面类型、目标名和框、每个动作的点击点/键名/是否完成或「拒绝」，并先过安卓的 UID 打码（`android.account.scrub`）；差异报告里该是坐标的地方不是坐标就写占位符。分类理由、拒绝理由、页面标题可能引用识别出的文字，只比较、不写、不打印；帧按排序后的序号称呼，不写路径。

判定规则（第一轮审查第 1、2 条和窄审第 2、3 条之后）：两边都是有效分类（没有异常；画面、理由、标题是字符串；目标是框的映射，每个框是四个有限的数；点击是两个有限的数（一个点），或者四个（小地图那一下给的是点击区域）；`android.actions.ACTIONS` 的每个命名动作恰好各有一个有效的计划点击或拒绝）而且各项都相等，才算相同；任何一张帧有异常、分类无效、只有一边分类了、或者有差异，退出码 1。帧的路径在起子进程之前解析成绝对路径；没有帧、某一边一张都没分类（全跳过）、子进程的记录对不上它的收尾计数（序号重复、越界、条数不对、计数不是整数或是布尔值、收尾记录之后还有记录），退出码 2。「比较的计划点击」只数两边都有效、真的比较过的帧。

帧：旧工作目录 `.build/android/account2/` 下 2026-12-01 的八个 3.0 会话（`s20261201`、`s2-20261201`、`s3-20261201`、`s3b`–`s3f`）里的全部 PNG，不含 `view/`（涂黑的副本）和 `uid/`（裁图），共 88 张。帧原地读，不复制、不入库。

结果（`.build/p3/replay-compare.json`，本机，不入库）：

| 项目 | 数 |
| --- | --- |
| 帧 | 88 |
| 相同 | 88 |
| 不同 | 0 |
| 跳过（不是 16:9） | 0 |
| 画面分布（新） | 大世界 36、页面 44、认不出 7、重复登录提醒 1 |
| 比较的计划点击 | 616（88 × 7 个命名动作） |
| 内存峰值 | 旧 923 MB、新 989 MB |
| 退出码 | 0 |

说明：旧栈这边用的是旧栈自己的 `resource/`（与上游 v0.9.38 同步时的），新分支用上游 main 的 `resource/`；安卓代码按名字识别的 `resource/` 节点在这 88 张帧上给出的结果没有任何不同。这次回放只覆盖 P2 已经搬来的画面分类和命名动作（`android.actions`）；各任务页面的逻辑（P4）在 P4 再按同样的办法回放。

## 2. 每个文件的有意改动

### 2.1 `resource_android/`

| 文件 | 改动 | 依据 |
| --- | --- | --- |
| `pipeline/android_check.json` | **删掉**：旧的 `MaaNikki_AndroidCheck` 节点调用电脑端的 `nikki.gameplay`（参数 `kind: android_check`） | 由 `android_entries.json` 的 `MaaNikki_Android_Check` 代替，调用 P2 注册的 `nikki.android.check`。留着它只会多一个任何清单都不收的 `Custom` 节点（**协调者请确认这个取舍**：任务要求「三个入口节点换动作名」，但只读检查同时又是八个公开入口之一，两个检查入口没有意义） |
| `pipeline/android_entries.json` | **新**：八个公开入口，每个是 `DirectHit` + `Custom`，调用自己的 `nikki.android.*`，`next: []`、`on_error: []` | 设计 2.2(d) |
| `pipeline/android_walk_probe.json`、`android_crystal_route.json` | `custom_action` 从 `nikki.gameplay` 换成 `nikki.android.walk_probe` / `nikki.android.crystal_route`；加 `on_error: []`；`custom_action_param` 的 `kind` 保留（运行器的 `dev_override` 照旧写它，P4 的动作可以不看） | 设计 1.2；`on_error` 和公开入口一致 |
| `README.md` | 路径改成 `agent/android/paths.py`，加一段说明入口在哪、静态测试是哪个 | 设计 4.1 |
| 其余 36 个（全部图片、`catalog.json`、10 个识别节点文件） | 逐字节相同 | |

八个入口和动作名（P4 注册；注册之前这些入口在第一个节点失败，什么都不发）：

| 入口 | 动作 |
| --- | --- |
| `MaaNikki_Android_Mailbox` | `nikki.android.mailbox` |
| `MaaNikki_Android_MonthlyPass` | `nikki.android.monthly_pass` |
| `MaaNikki_Android_WeeklyFreeGifts` | `nikki.android.weekly_free_gifts` |
| `MaaNikki_Android_RedeemCodes` | `nikki.android.redeem_codes` |
| `MaaNikki_Android_Zhaoxi` | `nikki.android.zhaoxi` |
| `MaaNikki_Android_Xinghai` | `nikki.android.xinghai` |
| `MaaNikki_Android_Dig` | `nikki.android.dig` |
| `MaaNikki_Android_Check` | `nikki.android.check`（P2 已注册） |
| 运行器专用：`MaaNikki_AndroidWalkProbe`、`MaaNikki_AndroidCrystalRoute` | `nikki.android.walk_probe`、`nikki.android.crystal_route` |

静态测试 `scripts/test_android_resources.py`：`resource_android/` 里动作不是 `DoNothing` 的节点恰好是这十个，都是 `DirectHit` + `Custom`、动作名对得上、`next` 和 `on_error` 为空；没有任何节点有 `next`/`on_error`/`interrupt`；没有自定义识别（安卓不注册识别，`agent/android/` 里没有 `register_custom_recognition`）；节点名和 `resource/` 没有重名，全部以 `MaaNikki_Android` 开头；检查入口的动作等于 `check_action.CHECK_ACTION`。

### 2.2 `build/android/interface-overlay.json`（重写）

控制器 `nikki_android` 的字段不变（`Adb`、`display_short_side: 720`、`attach_resource_path: ["./resource_android"]`、`Maatouch`、`RawWithGzip`），说明里「安卓任务清单里列出的预览任务」改成「标着「（预览）」的安卓任务」，「邮件」改成任务的标签「邮箱领取」。任务从一个（只读检查）变成八个，每个 `"controller": ["nikki_android"]`、`default_check: false`、标签是上游同一任务的标签加「（预览）」（检查是「安卓检查（只读）（预览）」），分组跟上游同一任务（检查没有分组），说明逐字取自旧 `agent/host/android/tasks.json` 的 `notes`。没有 `option`、`pipeline_override`（电脑端任务的选项不会出现在安卓任务上）。走路探针、星海结晶路线不在里面。

### 2.3 `scripts/android/interface.py`（重写，原 `scripts/android_interface.py`）

旧文件把 Mac 叠加文件的 agent 字段套上、再加安卓控制器和任务。上游已经自己处理 `python.exe` 在 Unix 上的映射（`maa_agent.rs` 的 `resolve_child_exec_path`），所以 agent 字段不再改。新的合成按设计 3.4：

1. 上游 `import` 的 27 个文件按客户端 `mergeImported` 的规则展开进一个文件（任务、设置、预设、前置任务按顺序追加，选项后导入的覆盖先导入的，全局选项和分组去重、先出现的留下），去掉 `import` 键；
2. 每个没有 `controller` 字段的上游任务（以及前置任务，目前没有缺的）补上 `["nikki_windows", "nikki_macos"]`；
3. 追加叠加文件的控制器和任务；名字和上游重复、或者任务不是只限 `nikki_android`，就拒绝。

第一轮审查之后另加：显式写成空列表的 `controller: []`（客户端当作不限制）和没有这个字段一样补上电脑端限制，任务和前置任务都是；上游接口和导入文件按客户端的 JSONC 规则读（注释、成员或元素之后的尾逗号，`client/src/utils/jsonc.ts` 用的 `jsonc-parser` 加 `allowTrailingComma`），其余格式错误（包括 `{,}`、`[,]`）仍然报错，测试也按 JSONC 读上游文件，并在导入文件里加注释和 `controller: []` 的副本上核对八个安卓任务仍然只在 `nikki_android` 下；`--out` 指向上游接口、任何一个导入文件或叠加文件（按解析后的路径，含链接、相对路径、`..`）时在打开输出之前就拒绝。

同样的输入得到同样的字节。测试（`scripts/test_android_overlay.py`）：上游 `interface.json` 和它导入的 27 个文件前后逐字节相同；合成结果没有 `import`；在 `nikki_android` 下客户端会列出的任务恰好是八个安卓任务；八个安卓任务在 `nikki_windows`/`nikki_macos` 下都不列；每个上游任务按原顺序、原字段都在，只多了缺的 `controller`；展开规则在合成的导入文件上逐条核对；叠加文件重名、放宽控制器都被拒绝。

### 2.4 `scripts/android/dev_home.py`（原 `scripts/android_dev_home.py`）

归一后（`parents[1]` → `parents[2]`、`sys.path` 指向 `scripts/android`、改名表）只有文档字符串不同：去掉「像 `scripts/macos_dev_home.py`」和原生 Mac 的那句，接口来源改成合成的接口，用户数据目录改成上游的 `~/Library/Application Support/MXU`（`MAANIKKI_DATA_DIR`），「B5b/B6」改成「P5/P7」。逻辑（链接仓库目录、Maatouch 辅助程序从运行时或 pip 包里取、检查 Adb 控制单元和辅助程序、不往不是自己建的目录里写）逐行相同。

### 2.5 `scripts/android/probe.py`

- 改名表：`host.android` → `android`（10 行）。
- 主机窗口报告（`bgcheck` 的 `mac_window_state`）原来用旧 Mac 层的 `agent/host/macos/quartz.py`，上游没有这个模块。把它只读的那部分原样复制到 `scripts/android/mac_quartz.py`（窗口列表、前台进程、进程路径；发键盘事件、光标、bundle 的函数和绑定都没带），probe 用一个 `_quartz()` 导入它（`-I` 运行时脚本目录不在 `sys.path` 里，和已有的 `_replay_module` 一样处理）。旧代码 `mac_window_state` 里 `import` 写在 `_window_rows` 设 `sys.path` 之前，现在两处都经 `_quartz()`。
- `_android()`：`android.dig`、`android.redeem` 改为第一次用到时才导入（`_AndroidModules`），因为它们是 P4 的模块；其余（`actions`、`pages`、`target`、`touch_point`）照旧立即导入。这样不需要它们的命令（`screen`、`touch_reading`、`bgcheck` 的取样）在 P3 就能用。P4 之后可以改回原来那一行。
- 设备锁：probe 的 `device_lock` 照旧调用 `runner.take_device_lock(serial)`，逻辑在运行器里改（见 2.7）。

### 2.6 `scripts/android/replay.py`

逐字节相同（内存守卫原样）。

### 2.7 `scripts/android/runner.py`

| 改动 | 依据 |
| --- | --- |
| 读合成的接口（`from interface import android_interface`），不再读 `ROOT/tasks`；`interface_options` 里展开 `import` 的循环保留，对合成接口是空操作 | 设计 3.4 |
| `PUBLIC_ENTRIES`：八个公开入口；`run()` 一开始（拿设备锁之前、碰设备之前）只放行 `PUBLIC_ENTRIES` 和 `RUNNER_DEV_ENTRIES`，其余拒绝；`tasks` 只列 `PUBLIC_ENTRIES` 里、`nikki_android` 下的任务 | 设计 2.1 的精确清单 |
| 开发入口照旧在旧开关后面：`MAANIKKI_ANDROID_DEV_ENTRIES` 只在跑开发入口的那一次传给 agent，继承来的值去掉（agent 那边的固定清单在 P4） | 设计 2.1 |
| agent 的环境：`MAANIKKI_DATA_ROOT` → `MAANIKKI_DATA_DIR`（上游 `client_config.data_dir` 读它），去掉没人再读的 `MAANIKKI_RESOURCE_ROOT` | 设计 3.2 |
| 设备锁：去掉按序列号命名的 `/tmp/maanikki-android-<serial>.lock`（`DEVICE_LOCK_DIR`、`device_lock_dir`、`device_lock_path`、`DEVICE_BUSY`、`import re`），`take_device_lock(serial)` 改成调用 `android.device.take_device_lock()`（主机唯一的 `/tmp/maanikki-android.lock`），`UnsupportedInput` 转成 `RunnerError`；`serial` 参数保留只为 probe 的调用不变 | 设计 3.2 |
| `from host import UnsupportedInput, take_owner_lock` → `android.device`；`host.android.target` → `android.target`（改名表） | |
| `agent_messages`：P2 把安卓的消息记录搬到 `logs/android/messages/`（`android.messages`，不在电脑端诊断收集器扫的 `debug/` 下），记录里没有 `report` 字段、报告写在 `message` 的 `[[REPORT]]` 之后；运行器改为从那里读，报告取标记之后的部分 | P2 方法对照第 5 节第 12 条 |
| 文档字符串和帮助文字相应改 | |

其余（超时、ADB 重启建议、停止握手、触摸标记的恢复边界、排空控制器队列、信号延迟、收尾）逐行相同。

### 2.8 `scripts/android/fresh_check.py`、`account_frames.py`

归一后相同（只有 `host.android` → `android`）。它们的导入都写在函数里，文件本身能导入；但 `fresh_check` 的逐帧判断要 `android.move`、`android.teleport`、`android.minimap`、`android.crystal_route`，`account_frames` 的 `account.read_uid` 懒导入 `android.move`，所以**要到 P4 才能真正跑**。`account_frames` 一起搬是因为 `fresh_check` 导入它的 `unmasked`。

### 2.9 `agent/host/macos/quartz.py` → `scripts/android/mac_quartz.py`

只有删除：新的文档字符串；`_INCLUDING_WINDOW`、`WindowInfo`、`window()`、`bundle_identifier()`、`cursor()`、`post_key()` 和它们的 ctypes 绑定（`CGEventCreateKeyboardEvent`、`CGEventPostToPid`、`CGEventCreate`、`CGEventGetLocation`、`CFURL…`、`CFBundle…`）没有带。留下的每一行和旧文件相同。这个模块不能发任何事件。

### 2.10 测试

| 文件 | 改动 |
| --- | --- |
| `scripts/test_android_probe.py`（原 `scripts/android/test_probe.py`） | 改名、按 `scripts/android/probe.py` 加载；文档字符串说明为什么现在叫 `test_android_*`（fork 的工作流跑它们，`upstream_tests.py` 不跑）。`GuardedTapTests`（40 条）在 `agent/android/{dig,redeem,shop}.py` 都存在之前跳过：受控点击对每个目标都要用这三个任务模块自己的规则（`survey_check`、`back_check`）。其余 41 条照跑 |
| `scripts/test_android_runner.py` | 入口名；`MAANIKKI_DATA_DIR`；设备锁的测试改成主机唯一的路径（换 `TMPDIR`、换序列号都是同一把锁）、另一个进程拿着锁时运行器什么都不碰；`host` → `android.device`。新加：`tasks` 恰好列八个公开入口（和叠加文件、`android_entries.json` 一致）；精确清单之外的入口在拿锁之前就被拒绝；开发入口的覆盖和开关只给那一次；消息从 `logs/android/messages/` 读、`[[REPORT]]` 之后是报告、`debug/messages/` 不读 |
| `scripts/test_android_replay.py` | 改名表；`move_frames`/`teleport_frames` 的 6 条测试在这两个工具（P4）存在之前跳过；`fresh_check` 跑判断的 7 条在 P4 模块存在之前跳过 |
| `scripts/test_android_overlay.py` | 大部分重写（见 2.3）；开发目录的 4 条和只读检查的 3 条照旧（导入改名）；旧的「经 `nikki.gameplay` 跑检查、不恢复」那条去掉（入口现在直接调用 `nikki.android.check`，它由 `test_android_backend.py` 驱动），换成「检查入口调用的就是 `CHECK_ACTION`」 |

新文件（按新代码审）：`scripts/test_android_resources.py`（2.1）、`scripts/android/migrate_runner_records.py` 和 `scripts/test_android_record_migration.py`（第 3 节）、`scripts/android/compare_port.py`、`scripts/android/replay_compare.py` 和 `scripts/test_android_port_tools.py`（第 1 节）。

`scripts/test_android_isolation.py` 没有改：静态测试已经把检查入口和 P2 注册的动作对上，通过真正的流水线节点驱动需要一个真实的 Tasker 加 AgentServer，不是 P3 的必要部分。

## 3. 旧运行器记录的迁移

`scripts/android/migrate_runner_records.py --from <旧数据根> [--to <新数据根>] [--dry-run]`：把旧运行器数据根下旧代码写的记录逐字节复制到新运行器的数据根（默认 `.build/android/runner-data`），格式不变。

**只复制旧代码写的记录文件**（第一轮审查第 3 条之后；清单取自旧栈 `5fee6e53` 的 `agent/host/android/`）：`config/android/monthly_layer_tap.json`（`monthly.py` 的 `LAYER_TAP_FILE`），和 `config/android/accounts/<键>/` 下的 `daily_pending.json`、`monthly_pending.json`（`daily.py`、`monthly.py` 的 `PENDING_NAME`）、`redeem_codes.json`（`redeem.py`）、`bell_attempts.json`（`crystal_route.py`），键必须是 16 位小写十六进制（`account.KEY_FORM`）。不复制、只计数的：每个记录旁边的锁文件（`<记录名>.lock`）和分账号之前的两个旧记录（`config/android/redeem_codes.json`、`bell_attempts.json`，属于不知道哪个账号，旧代码已经不读）。`config/android/` 下其他任何东西（帧、日志、临时文件、不认识的名字、不是账号键的文件夹、更深的文件夹）都让整次复制拒绝。不看 `config/android/` 以外的任何东西。

写之前先全部检查（窄审第 1 条之后）：两个数据根不能重叠（同一个目录、或一个在另一个里面），按文件系统的身份（`st_dev`/`st_ino`，查已存在的上级目录）判断，所以大小写不同的别名也算同一个目录；`config/android/` 的任何上级（包括数据根自己的上级，所以要传解析后的真实路径，例如 macOS 上 `/private/tmp` 而不是 `/tmp`）和下面的一切都不能是链接；要写的每个路径（每个记录、它的临时文件、目标的 `owner.lock`）的任何上级都不能是链接；这些都在拿锁之前查；临时文件用 `O_EXCL` 独占创建，已经有了就停下、不覆盖；目标已有同名记录且内容不同就整个拒绝（绝不覆盖，内容相同的不动）。测试另外核对源目录树在成功和每种拒绝之后逐字节、权限、修改时间都不变。复制时拿着目标的 `owner.lock`（有运行器或 agent 在用那个数据根就拒绝），拿锁之后重新检查一遍；每个文件先写临时名再改名；源目录只读，不在那里建锁文件。只打印数字（记录的文件夹名是账号键，能反推 UID）。只在合成的目录树上测过；**没有对真正的旧目录运行**，由协调者决定什么时候跑（建议先 `--dry-run`）。

另外按第一轮的记录项，协调者同意改两个 P2 文件里的文字：`agent/android/check.py` 文档字符串里的入口名、`scripts/test_android_backend.py` 里检查动作测试夹具的入口名和节点名，都改成 `MaaNikki_Android_Check`（只改文字）。

## 4. 留给 P4 的

- 注册七个任务动作（名字见 2.1 的表）和两个开发动作；开发动作要有自己的固定清单，只认 `MAANIKKI_ANDROID_DEV_ENTRIES` 点名的那个。
- 兑换码：旧安卓代码从 `MaaNikki_RedeemCodes_Online`/`MaaNikki_RedeemCodes_Extra` 节点读选项（电脑端任务的选项）。安卓任务没有选项、槽的覆盖一律 `{}`，所以安卓上恒用这两个节点的默认值（联网同步开、没有补充码）；要不要给安卓任务加自己的选项，P4 定。
- `move_frames.py`、`teleport_frames.py` 搬过来，`compare_port.py` 的 `PAIRS` 加上它们和页面模块；`GuardedTapTests`、`fresh_check` 的判断测试、两个工具的测试在模块到位后自动不再跳过；probe 的 `_AndroidModules` 可以改回原来的立即导入。

## 附录：`compare_port.py --step P3` 的输出

Summary: different: 13, identical: 137, identical after normalisation: 2, only in new: 1, only in old: 1
Files compared on both sides: 152

### resource_android

36 of 41 files identical (after normalisation).

#### resource_android/README.md: different

old 4+1 / new 4+1
```diff
-for the agent's own lookups, by `agent/app_paths.py` (`resource_layers`). It holds only what differs on the phone
+for the agent's own lookups, by `agent/android/paths.py` (`resource_layers`). It holds only what differs on the phone
```

old 7+1 / new 7+7
```diff
-catalog). See `docs/android-support-plan.md`, decisions 3 and 4. The Windows package does not include this directory.
+catalog). See `docs/android-support-plan.md`, decisions 3 and 4, and `docs/android-on-upstream-design.md`.
+
+The Android task entries are in `pipeline/android_entries.json`: eight public `MaaNikki_Android_*` entries, each one
+`Custom` node calling its `nikki.android.*` action with empty `next` and `on_error`. The runner's dev-only entries
+(`MaaNikki_AndroidWalkProbe`, `MaaNikki_AndroidCrystalRoute`) are in their own files. Every other node only
+recognises (`DoNothing`); `scripts/test_android_resources.py` checks all of this. The Windows package does not include
+this directory.
```

#### resource_android/pipeline/android_check.json: only in old

#### resource_android/pipeline/android_crystal_route.json: different

old 5+1 / new 5+1
```diff
-    "custom_action": "nikki.gameplay",
+    "custom_action": "nikki.android.crystal_route",
```

old 8+1 / new 8+2
```diff
-    "next": []
+    "next": [],
+    "on_error": []
```

#### resource_android/pipeline/android_entries.json: only in new

#### resource_android/pipeline/android_walk_probe.json: different

old 5+1 / new 5+1
```diff
-    "custom_action": "nikki.gameplay",
+    "custom_action": "nikki.android.walk_probe",
```

old 8+1 / new 8+2
```diff
-    "next": []
+    "next": [],
+    "on_error": []
```

### scripts/fixtures/android

100 of 100 files identical (after normalisation).

### build/android/interface-overlay.json
Note: rewritten: the eight tasks, descriptions from agent/host/android/tasks.json

#### build/android/interface-overlay.json: different

（重写的文件，逐行差异不列，按新代码审，见正文。）
### scripts/android_interface.py -> scripts/android/interface.py
Note: rewritten: the synthesis of design 3.4 replaces the Mac overlay

#### scripts/android/interface.py: different

（重写的文件，逐行差异不列，按新代码审，见正文。）
### scripts/android_dev_home.py -> scripts/android/dev_home.py

#### scripts/android/dev_home.py: different, 1 import lines renamed, 2 doc lines renamed, 2 call site lines renamed

old 6+7 / new 6+8
```diff
-Like scripts/macos_dev_home.py, a debug client reads interface.json, resource/, tasks/, maafw/ and the agent from
-MAANIKKI_DEV_HOME. Here the repository's directories are linked (resource_android/ too), maafw/ is the repository's
-stock MaaFramework runtime (it has the ADB control unit; the native Mac game is not a target of this home), python/
-is a virtual environment with requirements.txt, maafw/MaaAgentBinary holds the Maatouch helper (from the runtime
-or the pip package), and interface.json is written by scripts/android/interface.py
-(the nikki_android controller and the read-only AndroidCheck task). The repository's interface.json is not
-touched. User data still goes to ~/Library/Application Support/MaaNikki.
+A debug client reads interface.json, resource/, tasks/, maafw/ and the agent from MAANIKKI_DEV_HOME
+(client/src-tauri/src/commands/utils.rs). Here the repository's directories are linked (resource_android/ too),
+maafw/ is the repository's stock MaaFramework runtime (it has the ADB control unit), python/ is a virtual environment
+with requirements.txt, maafw/MaaAgentBinary holds the Maatouch helper (from the runtime or the pip package: upstream's
+packaging copies only the dylibs), and interface.json is written by scripts/android/interface.py (upstream's
+interface with its imports expanded and its tasks limited to the desktop controllers, plus the nikki_android
+controller and the eight Android preview tasks). The repository's interface.json is not touched. User data still goes
+to ~/Library/Application Support/MXU (MAANIKKI_DATA_DIR, given by the client).
```

old 14+2 / new 15+2
```diff
-Until the client wiring of phase B5b, the client neither applies the controller's input and capture methods nor
-admits Android tasks; this home is for that work and for the device acceptance in B6.
+Until the client wiring of step P5, the client does not run Android tasks through its Android run slot; this home is
+for that work and for the device acceptance in P7 (docs/android-on-upstream-design.md section 5).
```

old 75+1 / new 76+1
```diff
-    (target / RUNTIME_MARKER).write_text("written by scripts/android_dev_home.py\n", encoding="utf-8")
+    (target / RUNTIME_MARKER).write_text("written by scripts/android/dev_home.py\n", encoding="utf-8")
```

old 115+1 / new 116+1
```diff
-    (home / MARKER).write_text("written by scripts/android_dev_home.py\n", encoding="utf-8")
+    (home / MARKER).write_text("written by scripts/android/dev_home.py\n", encoding="utf-8")
```

### scripts/android/probe.py

#### scripts/android/probe.py: different, 6 import lines renamed, 3 doc lines renamed

old 986+0 / new 986+10
```diff
+def _quartz():
+    """scripts/android/mac_quartz.py (read-only window server bindings), also when probe.py runs as a script (-I leaves
+    the script's folder off sys.path)."""
+    here = str(Path(__file__).resolve().parent)
+    if here not in sys.path:
+        sys.path.insert(0, here)
+    import mac_quartz
+    return mac_quartz
+
+
```

old 989+4 / new 999+1
```diff
-    if str(AGENT) not in sys.path:
-        sys.path.insert(0, str(AGENT))
-    import mac_quartz as q
-
+    q = _quartz()
```

old 1033+1 / new 1040+1
```diff
-    import mac_quartz as q  # noqa: F401  (sys.path is set by _window_rows)
+    q = _quartz()
```

old 1038+1 / new 1045+1
```diff
-    front = q.front_pid() if "host.macos.quartz" in sys.modules else -1
+    front = q.front_pid() if "mac_quartz" in sys.modules else -1
```

old 1317+0 / new 1324+14
```diff
+class _AndroidModules:
+    """android.dig and android.redeem imported on first use: only the pagetap targets of their pages need them, and
+    they come with step P4 of the port (docs/android-on-upstream-design.md section 5)."""
+
+    def __init__(self, **modules):
+        self.__dict__.update(modules)
+
+    def __getattr__(self, name):
+        if name not in ("dig", "redeem"):
+            raise AttributeError(name)
+        from importlib import import_module
+        return import_module(f"android.{name}")
+
+
```

old 1321+1 / new 1342+0
```diff
-    from types import SimpleNamespace
```

old 1323+3 / new 1343+2
```diff
-    from android import actions, dig, pages, redeem, target, touch_point
-    return SimpleNamespace(actions=actions, dig=dig, pages=pages, redeem=redeem, target=target,
-                           touch_point=touch_point)
+    from android import actions, pages, target, touch_point
+    return _AndroidModules(actions=actions, pages=pages, target=target, touch_point=touch_point)
```

### scripts/android/replay.py

#### scripts/android/replay.py: identical

### scripts/android/runner.py

#### scripts/android/runner.py: different, 4 import lines renamed, 5 doc lines renamed

old 4+2 / new 4+2
```diff
-    .venv/bin/python scripts/android/runner.py run MaaNikki_Mailbox --option NAME=CASE --purpose "..."
-    .venv/bin/python scripts/android/runner.py tasks          # the entries the Android interface defines
+    .venv/bin/python scripts/android/runner.py run MaaNikki_Android_Mailbox --option NAME=CASE --purpose "..."
+    .venv/bin/python scripts/android/runner.py tasks          # the eight public Android entries (PUBLIC_ENTRIES)
```

old 12+2 / new 12+7
```diff
-What it does, the way the client will (docs/android-support-plan.md, B6):
-- connects with the nikki_android controller of build/android/interface-overlay.json (input Maatouch and capture
+What it does, the way the client will (docs/android-support-plan.md, B6; docs/android-on-upstream-design.md 2.1, 3.2):
+- runs only the exact entry list: the eight public MaaNikki_Android_* entries (PUBLIC_ENTRIES) and, behind the dev
+  switch, its own dev-only entries (RUNNER_DEV_ENTRIES);
+- holds the host-unique Android device lock (agent/android/device.py DEVICE_LOCK_PATH, the one the client takes) for
+  the whole run;
+- connects with the nikki_android controller of the synthesised interface (scripts/android/interface.py: upstream's
+  interface.json plus build/android/interface-overlay.json; input Maatouch and capture
```

old 18+1 / new 23+2
```diff
-  root (default .build/android/runner-data, so the client's data is not touched), and binds its actions;
+  directory in MAANIKKI_DATA_DIR (default .build/android/runner-data, so the client's data is not touched), and binds
+  its actions;
```

old 37+1 / new 43+0
```diff
-import re
```

old 93+1 / new 98+2
```diff
-    """Every task and option definition: interface.json's own plus its imports (tasks/*.json, options/*.json)."""
+    """Every task and option definition: the interface's own plus its imports (none in the synthesised interface,
+    whose imports scripts/android/interface.py expanded)."""
```

old 144+1 / new 150+7
```diff
-# Dev-only entries: not in the Android interface (so no client offers them) nor in agent/host/android/tasks.json. The
+# The exact entry list (docs/android-on-upstream-design.md 2.1): the eight public Android entries, each limited to
+# nikki_android in the synthesised interface (build/android/interface-overlay.json) and defined in
+# resource_android/pipeline/android_entries.json. The client's run slot accepts these and nothing else.
+PUBLIC_ENTRIES = ("MaaNikki_Android_Check", "MaaNikki_Android_Mailbox", "MaaNikki_Android_MonthlyPass",
+                  "MaaNikki_Android_Zhaoxi", "MaaNikki_Android_Xinghai", "MaaNikki_Android_RedeemCodes",
+                  "MaaNikki_Android_Dig", "MaaNikki_Android_WeeklyFreeGifts")
+# Dev-only entries: not in the Android interface (so no client offers them) nor in the client's list. The
```

old 146+2 / new 158+2
```diff
-# custom_action_param, and the agent of that one run is told it may run the entry (android.DEV_ENTRIES_ENV; the
-# agent accepts only names in its own fixed android.DEV_ENTRIES).
+# custom_action_param, and the agent of that one run is told it may run the entry (DEV_ENTRIES_ENV, the old stack's
+# switch; the Android agent accepts only names in its own fixed list, step P4).
```

old 240+1 / new 252+1
```diff
-                "MAANIKKI_DATA_ROOT": str(data_root), "MAANIKKI_RESOURCE_ROOT": str(ROOT), "PYTHONUTF8": "1"})
+                "MAANIKKI_DATA_DIR": str(data_root), "PYTHONUTF8": "1"})
```

old 246+25 / new 258+8
```diff
-DEVICE_BUSY = "另一个 MaaNikki 进程正在驱动这台模拟器（MaaNikki 客户端，或另一个运行器），请等它结束后再运行。"
-
-
-# The fixed directory of the host-wide device locks, the client's android_input::DEVICE_LOCK_DIR: never TMPDIR or the
-# data root, so the runner and the client lock the same file for one serial however each was launched.
-DEVICE_LOCK_DIR = Path("/tmp")
-
-
-def device_lock_dir() -> Path:
-    """The fixed DEVICE_LOCK_DIR (never follows TMPDIR)."""
-    return DEVICE_LOCK_DIR
-
-
-def device_lock_path(serial: str, directory: Path | None = None) -> Path:
-    """The host-wide lock file for one emulator, the same name the client uses (android_input::device_lock_path):
-    maanikki-android-<serial>.lock with every character outside [A-Za-z0-9._-] replaced by _."""
-    name = re.sub(r"[^A-Za-z0-9._-]", "_", serial)
-    return (device_lock_dir() if directory is None else directory) / f"maanikki-android-{name}.lock"
-
-
-def take_device_lock(serial: str):
-    """An open handle holding an exclusive, non-blocking flock on the emulator's device lock, held for the whole run:
-    the client takes the same lock while its Android run slot is busy, so the runner and the client (whose data roots
-    and owner locks differ) never drive one emulator at the same time. RunnerError when it cannot be taken. The lock file
-    is never removed."""
+def take_device_lock(serial: str | None = None):
+    """An open handle holding the host-unique Android device lock (agent/android/device.py take_device_lock, the fixed
+    DEVICE_LOCK_PATH the client's run slot takes too), held for the whole run: the runner and the client (whose data
+    roots and owner locks differ) never drive the emulator at the same time, whichever ADB serial each uses (one
+    emulator answers to several: docs/android-on-upstream-design.md 3.2). ``serial`` is no longer part of the lock's
+    name. RunnerError when it cannot be taken. The lock file is never removed."""
+    sys.path.insert(0, str(ROOT / "agent"))
+    from android.device import UnsupportedInput, take_device_lock as take
```

old 272+17 / new 267+3
```diff
-        import fcntl
-    except ImportError:
-        raise RunnerError("这台电脑上无法独占模拟器（没有 flock），运行器不运行。") from None
-    path = device_lock_path(serial)
-    try:
-        handle = open(path, "a+b")
-    except OSError as error:
-        raise RunnerError(f"无法打开 {path}：{error}") from None
-    try:
-        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
-    except BlockingIOError:
-        handle.close()
-        raise RunnerError(f"{DEVICE_BUSY}（{path}）") from None
-    except OSError as error:
-        handle.close()
-        raise RunnerError(f"无法锁定 {path}：{error}") from None
-    return handle
+        return take()
+    except UnsupportedInput as error:
+        raise RunnerError(str(error)) from None
```

old 314+1 / new 295+5
```diff
-    """One task run, holding the emulator's device lock from before the runner touches the device until it returns."""
+    """One task run, holding the emulator's device lock from before the runner touches the device until it returns.
+    Only an entry of the exact list runs (PUBLIC_ENTRIES, RUNNER_DEV_ENTRIES); anything else is refused first."""
+    if args.entry not in (*PUBLIC_ENTRIES, *RUNNER_DEV_ENTRIES):
+        raise RunnerError(f"{args.entry} 不是安卓的入口；可以运行的：{', '.join(PUBLIC_ENTRIES)}"
+                          f"（开发用：{', '.join(RUNNER_DEV_ENTRIES)}）")
```

old 749+0 / new 734+3
```diff
+REPORT_MARK = "[[REPORT]]"  # android.messages.write_message: a report is written after this mark in the message
+
+
```

old 750+4 / new 738+5
```diff
-    """The agent's user-facing messages written during this run (its message log under the data root): only their
-    display text, or a result's report text (written before its display, without one: the walk probe's terminal
-    report, the crystal route's results; message_log.write_message's report, fixed text with numbers, never OCR);
-    rows with neither (details, failure scenes, which may quote OCR) stay in the log and diagnostics."""
+    """The agent's user-facing messages written during this run (its message log under the data root,
+    logs/android/messages/: android.messages): only their display text, or a result's report text (written before its
+    display, without one: the walk probe's terminal report, the crystal route's results; android.messages
+    write_message's report, fixed text with numbers, never OCR, kept after REPORT_MARK in the message); rows with
+    neither (details, failure scenes, which may quote OCR) stay in the log and diagnostics."""
```

old 755+1 / new 744+1
```diff
-    folder = data_root / "debug" / "messages"
+    folder = data_root / "logs" / "android" / "messages"
```

old 760+1 / new 749+4
```diff
-                display = entry.get("display") or entry.get("report")
+                message = entry.get("message")
+                report = message.split(REPORT_MARK, 1)[1] if isinstance(message, str) and REPORT_MARK in message \
+                    else None
+                display = entry.get("display") or report
```

old 773+1 / new 765+1
```diff
-        if not allowed or CONTROLLER in allowed:
+        if (not allowed or CONTROLLER in allowed) and task.get("entry") in PUBLIC_ENTRIES:
```

old 788+1 / new 780+2
```diff
-    p.add_argument("--data-root", default=str(DEFAULT_DATA), help="the agent's data root (not the client's)")
+    p.add_argument("--data-root", default=str(DEFAULT_DATA),
+                   help="the agent's data root, given as MAANIKKI_DATA_DIR (not the client's)")
```

old 793+1 / new 786+1
```diff
-    sub.add_parser("tasks", help="entries the Android interface offers").set_defaults(func=list_tasks)
+    sub.add_parser("tasks", help="the public entries the Android interface offers").set_defaults(func=list_tasks)
```

### scripts/android/fresh_check.py

#### scripts/android/fresh_check.py: identical after normalisation, 8 import lines renamed, 2 doc lines renamed

### scripts/android/account_frames.py

#### scripts/android/account_frames.py: identical after normalisation, 2 import lines renamed, 2 doc lines renamed

### agent/host/macos/quartz.py -> scripts/android/mac_quartz.py
Note: the read-only subset the probe's host window report uses

#### scripts/android/mac_quartz.py: different

old 1+1 / new 1+4
```diff
-"""ctypes bindings for the few macOS C APIs the backend needs: window list, keyboard events, front process.
+"""Read-only ctypes bindings to the macOS window server for the probe's host window report (probe.py bgcheck,
+mac_window_state): the window list, the front process and a process's path. A subset of the old stack's
+agent/host/macos/quartz.py, copied unchanged; what the old module had for sending input (keyboard events) or for the
+Mac game backend is left out, so nothing here can post an event.
```

old 9+1 / new 12+0
```diff
-from dataclasses import dataclass
```

old 11+1 / new 13+0
```diff
-from pathlib import Path
```

old 17+1 / new 18+0
```diff
-_INCLUDING_WINDOW = 1 << 3  # kCGWindowListOptionIncludingWindow
```

old 30+9 / new 30+0
```diff
-
-
-@dataclass(frozen=True)
-class WindowInfo:
-    window_id: int
-    pid: int
-    title: str
-    bounds: tuple[float, float, float, float]  # x, y, width, height in global points
-    on_screen: bool
```

old 61+6 / new 52+0
```diff
-    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
-    cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
-    cf.CFBundleCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
-    cf.CFBundleCreate.restype = ctypes.c_void_p
-    cf.CFBundleGetIdentifier.argtypes = [ctypes.c_void_p]
-    cf.CFBundleGetIdentifier.restype = ctypes.c_void_p
```

old 77+8 / new 62+0
```diff
-    cg.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
-    cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
-    cg.CGEventPostToPid.argtypes = [ctypes.c_int32, ctypes.c_void_p]
-    cg.CGEventPostToPid.restype = None
-    cg.CGEventCreate.argtypes = [ctypes.c_void_p]
-    cg.CGEventCreate.restype = ctypes.c_void_p
-    cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
-    cg.CGEventGetLocation.restype = CGPoint
```

old 130+32 / new 107+0
```diff
-def window(window_id: int) -> WindowInfo | None:
-    """One window from the window server's list, or None when it no longer exists."""
-    cf, cg = _cf(), _cg()
-    array = cg.CGWindowListCopyWindowInfo(_INCLUDING_WINDOW, window_id)
-    if not array:
-        return None
-    try:
-        if cf.CFArrayGetCount(array) < 1:
-            return None
-        entry = cf.CFArrayGetValueAtIndex(array, 0)
-
-        def get(name):
-            return cf.CFDictionaryGetValue(entry, _cg_key(name))
-
-        if _number(get("kCGWindowNumber")) != window_id:
-            return None
-        rect = CGRect()
-        bounds_ref = get("kCGWindowBounds")
-        if not bounds_ref or not cg.CGRectMakeWithDictionaryRepresentation(bounds_ref, ctypes.byref(rect)):
-            return None
-        on_screen_ref = get("kCGWindowIsOnscreen")
-        return WindowInfo(
-            window_id=window_id,
-            pid=int(_number(get("kCGWindowOwnerPID")) or 0),
-            title=_string(get("kCGWindowName")),
-            bounds=(rect.origin.x, rect.origin.y, rect.size.width, rect.size.height),
-            on_screen=bool(on_screen_ref and cf.CFBooleanGetValue(on_screen_ref)),
-        )
-    finally:
-        cf.CFRelease(array)
-
-
```

old 181+49 / new 126+0
```diff
-
-
-def bundle_identifier(pid: int) -> str:
-    """CFBundleIdentifier of the .app that contains the process's executable, or ""."""
-    path = Path(process_path(pid))
-    bundle = next((parent for parent in (path, *path.parents) if parent.suffix == ".app"), None)
-    if bundle is None:
-        return ""
-    cf = _cf()
-    raw = str(bundle).encode("utf-8")
-    url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), True)
-    if not url:
-        return ""
-    try:
-        ref = cf.CFBundleCreate(None, url)
-        if not ref:
-            return ""
-        try:
-            return _string(cf.CFBundleGetIdentifier(ref))
-        finally:
-            cf.CFRelease(ref)
-    finally:
-        cf.CFRelease(url)
-
-
-def cursor() -> tuple[float, float] | None:
-    """The system cursor in global points (top-left origin), or None when it cannot be read."""
-    cf, cg = _cf(), _cg()
-    event = cg.CGEventCreate(None)
-    if not event:
-        return None
-    try:
-        point = cg.CGEventGetLocation(event)
-        return point.x, point.y
-    finally:
-        cf.CFRelease(event)
-
-
-def post_key(pid: int, keycode: int, *, down: bool) -> bool:
-    """Post a keyboard event to one process, the path the game accepts in the foreground and background."""
-    cf, cg = _cf(), _cg()
-    event = cg.CGEventCreateKeyboardEvent(None, keycode, down)
-    if not event:
-        return False
-    try:
-        cg.CGEventPostToPid(pid, event)
-        return True
-    finally:
-        cf.CFRelease(event)
```

### scripts/android/test_probe.py -> scripts/test_android_probe.py

#### scripts/test_android_probe.py: different, 2 doc lines renamed, 2 call site lines renamed

old 1+1 / new 1+1
```diff
-"""Offline tests of the Android probe: python -I scripts/test_android_probe.py
+"""Offline tests of the Android probe (scripts/android/probe.py): python -I scripts/test_android_probe.py
```

old 3+2 / new 3+3
```diff
-No device, adb or game: the controller is a fake that records what the probe would send. Kept out
-of scripts/test_*.py so the Windows offline gate (scripts/run_offline_tests.py) does not pick it up.
+No device, adb or game: the controller is a fake that records what the probe would send. Named test_android_* so the
+fork workflows run it with the other Android suites; upstream_tests.py leaves test_android_* out of the upstream
+comparison.
```

old 680+0 / new 681+7
```diff
+# The guarded taps check every target against the task modules' own rules (android.redeem, android.dig, android.shop:
+# probe.survey_check, back_check); those modules come with step P4 of the port, and these tests run once they exist.
+P4_GUARD_MODULES = ("dig", "redeem", "shop")
+P4_PRESENT = all((HERE.parent / "agent" / "android" / f"{name}.py").is_file() for name in P4_GUARD_MODULES)
+
+
+@unittest.skipUnless(P4_PRESENT, "the guarded taps need android.dig, android.redeem and android.shop (step P4)")
```

### scripts/test_android_overlay.py
Note: largely rewritten: the synthesis tests replace the Mac overlay tests

#### scripts/test_android_overlay.py: different, 8 import lines renamed, 2 doc lines renamed, 1 call site lines renamed

（重写的文件，逐行差异不列，按新代码审，见正文。）
### scripts/test_android_runner.py

#### scripts/test_android_runner.py: different, 2 import lines renamed, 9 call site lines renamed

old 3+2 / new 3+3
```diff
-The device run itself is the B6 acceptance; here: the controller's masks, option resolution, the timeouts that end
-in the ADB restart advice, the agent's environment and the framework-log summary.
+The device run itself is the P7 acceptance; here: the controller's masks, option resolution, the exact entry list, the
+timeouts that end in the ADB restart advice, the agent's environment, the host-unique device lock, the agent's
+message log and the framework-log summary.
```

old 18+0 / new 19+1
```diff
+sys.path.insert(0, str(ROOT / "agent"))
```

old 22+0 / new 24+1
```diff
+from android import device  # noqa: E402
```

old 82+2 / new 85+2
```diff
-        self.assertEqual((env["MAANIKKI_DATA_ROOT"], env["MAANIKKI_RESOURCE_ROOT"]),
-                         (str(Path("/tmp/runner-data")), str(ROOT)))
+        self.assertEqual(env["MAANIKKI_DATA_DIR"], str(Path("/tmp/runner-data")))
+        self.assertNotIn("MAANIKKI_RESOURCE_ROOT", env)  # the old stack's app_paths variable; nothing reads it
```

old 108+1 / new 111+71
```diff
-        runner.task_override(self.interface, "MaaNikki_MonthlyPass", {})  # the real list default resolves
+        for entry in runner.PUBLIC_ENTRIES:  # the Android tasks have no options of their own
+            self.assertEqual(runner.task_override(self.interface, entry, {}), [])
+        with self.assertRaises(runner.RunnerError):  # a desktop task is limited to the desktop controllers
+            runner.task_override(self.interface, "MaaNikki_MonthlyPass", {})
+
+    def test_tasks_lists_the_eight_public_entries_and_no_desktop_task(self):
+        import contextlib
+        import io
+        out = io.StringIO()
+        with contextlib.redirect_stdout(out):
+            self.assertEqual(runner.main(["tasks"]), 0)
+        entries = [line.split("\t")[0] for line in out.getvalue().splitlines()]
+        self.assertEqual(sorted(entries), sorted(runner.PUBLIC_ENTRIES))
+        self.assertEqual(len(entries), 8)
+        overlay = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
+        self.assertEqual(sorted(task["entry"] for task in overlay["task"]), sorted(runner.PUBLIC_ENTRIES))
+        nodes = json.loads((ROOT / "resource_android/pipeline/android_entries.json").read_text(encoding="utf-8"))
+        self.assertEqual(sorted(nodes), sorted(runner.PUBLIC_ENTRIES))
+        self.assertFalse(set(runner.RUNNER_DEV_ENTRIES) & set(runner.PUBLIC_ENTRIES))
+
+    def test_only_an_entry_of_the_exact_list_runs(self):
+        for entry in ("MaaNikki_Mailbox", "MaaNikki_AndroidCheck", "MaaNikki_Android_HudDuck", "X"):
+            with self.subTest(entry=entry), patch.object(runner, "take_device_lock") as lock, \
+                    patch.object(runner, "_run") as run, self.assertRaises(runner.RunnerError):
+                runner.run(runner.build_parser().parse_args(["run", entry, "--purpose", "t"]))
+            lock.assert_not_called()  # refused before the device lock and before anything touches the device
+            run.assert_not_called()
+        for entry in (*runner.PUBLIC_ENTRIES, *runner.RUNNER_DEV_ENTRIES):
+            handle = Mock()
+            with self.subTest(entry=entry), patch.object(runner, "take_device_lock", return_value=handle), \
+                    patch.object(runner, "_run", return_value=0) as run:
+                self.assertEqual(runner.run(runner.build_parser().parse_args(["run", entry, "--purpose", "t"])), 0)
+            run.assert_called_once()
+            handle.close.assert_called_once()
+
+    def test_the_dev_entries_get_their_own_override_and_the_switch_for_that_run_only(self):
+        self.assertEqual(runner.dev_override(runner.CRYSTAL_ROUTE, {}),
+                         [{runner.CRYSTAL_ROUTE: {"custom_action_param": {"kind": "android_crystal_route"}}}])
+        param = runner.dev_override(runner.WALK_PROBE, {"hint": "1,2", "target": "3,4"})[0][runner.WALK_PROBE]
+        self.assertEqual(param["custom_action_param"]["hint"], [1.0, 2.0])
+        for entry, chosen in ((runner.CRYSTAL_ROUTE, {"x": "1"}), (runner.WALK_PROBE, {"hint": "1,2"}),
+                              (runner.WALK_PROBE, {"hint": "a,b", "target": "1,2"}), ("MaaNikki_Android_Check", {})):
+            with self.subTest(entry=entry, chosen=chosen), self.assertRaises(runner.RunnerError):
+                runner.dev_override(entry, chosen)
+        controller = runner.controller_definition(self.interface)
+        with patch.dict("os.environ", {runner.DEV_ENTRIES_ENV: "stale"}):
+            self.assertNotIn(runner.DEV_ENTRIES_ENV, runner.agent_environment(controller, Path("/tmp/d")))
+            env = runner.agent_environment(controller, Path("/tmp/d"), runner.WALK_PROBE)
+        self.assertEqual(env[runner.DEV_ENTRIES_ENV], runner.WALK_PROBE)
+
+    def test_the_agent_messages_come_from_the_android_message_log(self):
+        import datetime as dt
+        import tempfile
+        since = dt.datetime.fromisoformat("2026-12-04T10:00:00+09:00")
+        rows = [{"timestamp": "2026-12-04T09:59:00+09:00", "message": "old", "display": "早于本次"},
+                {"timestamp": "2026-12-04T10:00:01+09:00", "message": "m", "display": "领取了 3 封邮件"},
+                {"timestamp": "2026-12-04T10:00:02+09:00", "message": "[[REPORT]]走到了 (1, 2)", "display": None},
+                {"timestamp": "2026-12-04T10:00:03+09:00", "message": "细节\n[[REPORT]]结晶 2/3", "display": ""},
+                {"timestamp": "2026-12-04T10:00:04+09:00", "message": "只有细节，可能引用识别文字", "display": None}]
+        with tempfile.TemporaryDirectory() as tmp:
+            root = Path(tmp)
+            folder = root.joinpath(*device.ANDROID_OUTPUT_DIR, device.MESSAGES_DIR)
+            folder.mkdir(parents=True)
+            (folder / "20261204-1.log").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
+                                                   encoding="utf-8")
+            (root / "debug" / "messages").mkdir(parents=True)  # upstream's folder: never read for an Android run
+            (root / "debug" / "messages" / "x.log").write_text(json.dumps(rows[1]) + "\n", encoding="utf-8")
+            self.assertEqual(runner.agent_messages(root, since), ["领取了 3 封邮件", "走到了 (1, 2)", "结晶 2/3"])
+        from android import messages
+        self.assertEqual(runner.REPORT_MARK, "[[REPORT]]")
+        self.assertIn("[[REPORT]]", Path(messages.__file__).read_text(encoding="utf-8"))
```

old 231+1 / new 304+1
```diff
-            stack.enter_context(patch.object(runner, "device_lock_dir", lambda: Path(tmp)))
+            stack.enter_context(patch.object(device, "DEVICE_LOCK_PATH", Path(tmp) / "device.lock"))
```

old 236+2 / new 309+0
```diff
-                sys.path.insert(0, str(Path(runner.__file__).resolve().parents[2] / "agent"))
-                from android import device
```

old 568+1 / new 639+1
```diff
-    def test_the_device_lock_is_in_the_fixed_tmp_directory_whatever_tmpdir_says(self):
+    def test_the_device_lock_is_the_host_unique_fixed_path_whatever_tmpdir_or_serial_says(self):
```

old 570+0 / new 641+2
```diff
+        self.assertEqual(device.DEVICE_LOCK_PATH, Path("/tmp/maanikki-android.lock"))  # the client's too (P5)
+        taken = []
```

old 571+3 / new 644+5
```diff
-                patch.object(tempfile, "tempdir", tmp):
-            self.assertEqual(runner.device_lock_path("127.0.0.1:5555"),
-                             Path("/tmp/maanikki-android-127.0.0.1_5555.lock"))  # android_input::DEVICE_LOCK_DIR
+                patch.object(tempfile, "tempdir", tmp), \
+                patch.object(device, "take_device_lock", side_effect=lambda path=None: taken.append(path) or Mock()):
+            runner.take_device_lock("127.0.0.1:5555")
+            runner.take_device_lock("emulator-5554")
+        self.assertEqual(taken, [None, None])  # device.take_device_lock's own DEVICE_LOCK_PATH, never per serial
```

old 577+4 / new 652+0
```diff
-        self.assertEqual(runner.device_lock_path("127.0.0.1:5555", Path("/t")).name,
-                         "maanikki-android-127.0.0.1_5555.lock")  # the client's name (android_input::device_lock_path)
-        self.assertEqual(runner.device_lock_path("emulator-5554/x y", Path("/t")).name,
-                         "maanikki-android-emulator-5554_x_y.lock")
```

old 589+1 / new 660+1
```diff
-            path = runner.device_lock_path("127.0.0.1:5555", Path(tmp))
+            path = Path(tmp) / "device.lock"
```

old 593+1 / new 664+1
```diff
-            with patch.object(runner, "adb_alive", adb), patch.object(runner, "device_lock_dir", lambda: Path(tmp)), \
+            with patch.object(runner, "adb_alive", adb), patch.object(device, "DEVICE_LOCK_PATH", path), \
```

old 599+1 / new 670+1
```diff
-            self.assertIn(runner.DEVICE_BUSY, "".join(str(call) for call in stderr.write.call_args_list))
+            self.assertIn("另一个 MaaNikki 进程正在驱动安卓模拟器", "".join(str(call) for call in stderr.write.call_args_list))
```

old 718+2 / new 789+0
```diff
-        sys.path.insert(0, str(Path(runner.__file__).resolve().parents[2] / "agent"))
-        from android import device
```

### scripts/test_android_replay.py

#### scripts/test_android_replay.py: different, 1 import lines renamed, 5 call site lines renamed

old 26+0 / new 26+10
```diff
+
+# move_frames.py and teleport_frames.py (tools over the movement and teleport frames) come with step P4 of the port,
+# with the agent modules they read (android.move, android.minimap, android.teleport); their tests run once they exist.
+P4_TOOLS = all((ROOT / "scripts" / "android" / f"{name}.py").is_file() for name in ("move_frames", "teleport_frames"))
+needs_p4_tools = unittest.skipUnless(P4_TOOLS, "move_frames.py and teleport_frames.py come with step P4")
+# fresh_check.py's per-frame judge reads android.move, android.teleport, android.minimap and android.crystal_route
+# (step P4 too); its tests that run the judge wait for them.
+P4_MODULES = all((ROOT / "agent" / "android" / f"{name}.py").is_file()
+                 for name in ("move", "teleport", "minimap", "crystal_route"))
+needs_p4_modules = unittest.skipUnless(P4_MODULES, "fresh_check's judge needs android.move and the other P4 modules")
```

old 381+0 / new 391+1
```diff
+@needs_p4_tools
```

old 674+0 / new 685+1
```diff
+    @needs_p4_tools
```

old 688+0 / new 700+1
```diff
+    @needs_p4_tools
```

old 708+0 / new 721+1
```diff
+    @needs_p4_tools
```

old 839+0 / new 853+1
```diff
+    @needs_p4_modules
```

old 866+0 / new 881+1
```diff
+    @needs_p4_modules
```

old 882+0 / new 898+1
```diff
+    @needs_p4_modules
```

old 892+0 / new 909+1
```diff
+    @needs_p4_modules
```

old 940+0 / new 958+1
```diff
+    @needs_p4_modules
```

old 952+0 / new 971+1
```diff
+    @needs_p4_modules
```

old 962+0 / new 982+1
```diff
+    @needs_p4_modules
```

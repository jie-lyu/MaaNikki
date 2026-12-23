# P5 客户端（Rust）：安卓运行槽和共用文件里的钩子

[设计文档](android-on-upstream-design.md) · [计划文档](android-support-plan.md) · [P4 对照](android-p4-comparison.md)

这是 P5 的审查输入。旧栈指 `android-emulator` 分支 `5fee6e53`（工作目录 `orange-spider`，只读，只读了已跟踪的文件）。P5 在 `android-on-upstream` 上的提交从 `ce34a36a` 之后开始（`git log ce34a36a..HEAD`）。**本文已按 Codex 第一、二、三轮（`.build/reviews/p5-r1.out.md`、`p5-r2.out.md`、`p5-r3.out.md`，以及 Windows 假设审查 `p5-win.out.md`）和协调者的决定更新**：各轮的改动分别在第 10、11、12 节（窄审在第 13 节）；和前面冲突的地方，以编号大的一节为准。

## 结论

- **安卓运行槽**（`client/src-tauri/src/commands/android_run.rs`、`android_run/activity.rs`、`android_run/tests.rs`）和**数据根上的文件握手**（`android_input.rs`）从旧栈搬来，按设计 2.1、3.2、3.5 改了接口（第 2 节列出所有不是逐行搬的地方）。
- **共用文件只多了 145 行，没有删改任何一行**（第三轮后）：`maa_agent.rs` +36、`maa_core.rs` +48、`state.rs` +19、`lib.rs` +14、`screenshot_service.rs` +12、`mod.rs` +4、`types.rs` +6（`MaaState` 的字段和 `TaskStatus::Cancelled`，都在 `cfg(macos)` 下）、`Cargo.toml` +4、`Cargo.lock` +2。每一处 Rust 新增都是一个以 `#[cfg(target_os = "macos")]` 开头的语句或条目，只在「实例绑定的控制器是 Adb」或「槽在忙」时起作用，Win32 和 MacOS 实例上从不成立（第 3 节逐条列出）。`scripts/android/check_rust_cfg.py`（新）机械地核对这一点。
- **Windows 编译的是上游的原文**：共用 Rust 文件的差异只有新增、每个新增都在 `cfg(macos)` 下，新文件只经 `cfg(macos)` 的 `mod` 声明引入；本机没有 Windows 目标，没有交叉编译（第 4 节）。
- **上游自己的测试结果相同**：macOS 上上游列出 9 条（8 条运行、1 条忽略），两边逐条相同（本分支另有 74 条安卓测试，用新加的 `compare --allow-added rust::commands::android_` 排除在比较之外，第 5 节）；Windows 上上游没有库测试（9 条都按平台选在 Unix/macOS），安卓测试也不编译；Python/Node 396 条结果 0 条不同。`cargo build --locked --bin mxu` 在 macOS 上通过，编译警告和上游完全相同（6 行）。
- **`debug/` 遗留**：(a) 安卓 agent 的标准输出和标准错误由槽自己的启动代码写到 `<数据目录>/logs/android/agent/agent-<pid>.log`，不进 `debug/mxu-agent-*.log`、不经 `info!`/`warn!` 进 `debug/mxu-tauri.log`、不发给界面和 WebSocket。(b) **客户端进程里 MaaFramework 的 `maafw.log` 和 `save_on_error` 截图**：MaaFramework 5.16.1 只有全局选项能管它们；协调者定：**不切全局选项**，P6 的打包包装脚本给包标上非发布版本号，让上游的遥测闸门不初始化；P5 只加一道闸：这个客户端进程里上游遥测处于激活状态（`telemetry::is_active()`，已有的公开函数，只读）时不开始安卓运行（第 6.2 节）。

## 1. 文件

| 文件 | 改动 |
| --- | --- |
| `commands/android_input.rs`（新，308 行，只在 macOS 编译） | 数据根布局常量（与 `agent/android/device.py` 相同，有跨语言测试）；`owner.lock` 的测试性加锁、`touch.json`、`stop.request`；主机唯一的设备锁 `/tmp/maanikki-android.lock`；启动时的恢复边界 |
| `commands/android_run.rs`（新，1919 行，只在 macOS 编译） | 运行槽：准入、新建资源、自己启动 agent、提交、回调、收尾、退出 |
| `commands/android_run/activity.rs`（新） | App Nap 守卫，和旧栈逐字相同（只改了一句注释：设备上验证过了） |
| `commands/android_run/tests.rs`（新，63 条测试） | 见第 3、5、10 节 |
| `agent/android/agent_main.py` | 停止管道：`MAANIKKI_ANDROID_STOP_PIPE=stdin` 时读标准输入，读到 `stop` 就设安卓的进程内停止（第 10 节第 1 条）；测试在 `scripts/test_android_core.py` |
| `.github/workflows/android-fork-macos.yml` | macOS 的 Rust 对照加 `--allow-added rust::commands::android_`；Windows 的照旧严格 |
| `agent/android/device.py` | +1 行：`AGENT_LOG_DIR = "agent"`（槽写 agent 输出的目录，Rust 测试读它） |
| `scripts/android/upstream_tests.py` | `compare --allow-added PREFIX` |
| `scripts/android/check_rust_cfg.py`（新） | 共用 Rust 文件只有 `cfg(macos)` 的新增 |
| `scripts/test_android_check_tools.py` | 两个工具的测试 |
| 共用文件 9 个 | 第 3 节 |

## 2. 从旧栈搬来时不是逐行搬的地方

旧栈的槽（`android_run.rs` 1406 行）大部分照搬：阶段机（空闲 → 启动中 → 运行中 → 收尾 → 空闲）、令牌过滤、`StartClaim`、`commit`、停止的握手（先写 `stop.request`，等 `touch.json` 消失才 `post_stop`，否则结束 agent、从不 `post_stop`）、`FinishJob`、`kill_on_exit`、App Nap。改了的：

1. **准入**：旧栈读安卓档位清单逐个入口准入、部分拒绝（`refusals`，`run_plan_with_entries` 改写运行计划）。现在 `batch_refusal` 整批判定：整批（`reset_state`）、非空、每个入口都在 `PUBLIC_ENTRIES`（八个 `MaaNikki_Android_*`，和 `resource_android/pipeline/android_entries.json`、`scripts/android/runner.py` 的 `PUBLIC_ENTRIES`、叠加文件的任务一致，测试读这三个文件；运行器的两个开发入口被拒绝）、`selected_task_id` 非空且不重复、`PI_CONTROLLER` 是 `name == "nikki_android"`、`type == "Adb"` 的 JSON 对象。有状态的条件都在 `claim` 里、槽锁之内：客户端没在退出、槽空闲、这个实例没有进行中的连接、实例绑定的控制器是 Adb（「和实例绑定的控制器一致」就是这一条：`PI_CONTROLLER` 的类型和实例上 `ControllerConfig::Adb` 一致）、没有停在「停止后待重连」（单独的提示「请先重新连接」，开始时不自动重连）、句柄已连接、**任何实例都没有在跑的任务组**（上游的规则，原来在 `start_owned` 里、实例锁内，现在挪进 `claim`，和取得槽在同一把锁里）、`owner.lock` 能马上拿到、主机唯一的设备锁能拿到。
2. **资源**：旧栈用实例上已加载的资源。现在每轮 `load_run_resource` 新建资源，按顺序加载安装目录下的 `resource`、`resource_android`，两次都 `wait()` 成功才继续，不注册 MXU 的客户端动作，不挂资源回调。旧的「资源还没加载」拒绝随之去掉。
3. **agent 的启动**：旧栈调用 `maa_agent::start_single_agent`，用请求里的 agent 配置和 `cwd`。现在槽有自己的 `spawn_agent` 和 `connect_agent`：可执行文件和参数固定为 `interface.json` 的 `agent`（`./python/python.exe` + `./agent/main.py`，测试核对 `interface.json` 没变），按上游同一个 `resolve_child_exec_path` 解析（Unix 虚拟环境里映射到 `python/bin/python3`），工作目录是安装目录（`get_exe_directory()`，开发目录和 Mac 包里都是装 `agent/`、`resource/` 的那个目录）。`start` 的参数里根本没有 `cwd`、`agent_configs`、`controller_info`（测试核对签名和 `start_tasks_impl` 里的调用）。环境变量和上游 `start_single_agent` 相同（`PYTHON*`、线程上限、`MAANIKKI_DATA_DIR`、`MAANIKKI_CONFIG_DIR`、热更新覆盖层、鼠标保护通道、只注入 `PI_*`），另加停止管道（`MAANIKKI_ANDROID_STOP_PIPE=stdin`，标准输入接到槽手里）；请求的 `pi_envs` 不能覆盖槽自己设的 `PI_MAANIKKI_DATA_OVERLAY`。握手有上限、有人看着（第 10 节第 2 条），连上之后改回上游的 -1。**输出只写 `logs/android/agent/`**（第 6.1 节）。所以 `start_single_agent`、`emit_agent_output` **没有**改成 `pub(super)`（设计表 1.3 第 4 行写了要改）：槽不调用它们，`maa_agent.rs` 少改两行上游的原文，Windows 编译的文本也就和上游完全相同。槽自己给界面发的提示（拒绝原因等，不含游戏文字）用 `emit_message`，发的是和上游 `emit_agent_output` 同样的两个事件。
4. **任务覆盖**一律 `PIPELINE_OVERRIDE = "{}"`；请求带了选项时给一句提示（旧栈 `android_override_notice`，搬进来）。
5. **统计和遥测**：旧栈在提交时 `register_posted_task`、收尾时对没开始的任务 `discard_posted_task`（上游没有这个函数），还在开始、每个任务、结束、取消时调遥测，上下文回调里调 `telemetry::on_node_event`。现在**只在任务真正开始（`Tasker.Task.Starting`）时**登记统计（`Applied::Started` 带任务名），结束时 `on_task_finished`，收尾时只注销开始过、没有结束回调的任务；**没有任何遥测或诊断调用**。另加了一个旧栈没有的去重：同一个任务重复的开始或结束回调忽略（不会登记两次）。
6. **设备锁**：按 ADB 地址取名的 `/tmp/maanikki-android-<序列号>.lock` 改成主机唯一的 `/tmp/maanikki-android.lock`（和 `device.py` 的 `DEVICE_LOCK_PATH` 相同，测试读那个文件）；`adb_serial` 去掉了。
7. **拒绝的检查和下发在同一把锁里**：旧栈的 `refuse_while_busy` 查完槽就放开槽锁，再去拿实例锁下发，中间槽可能被取得。现在 `hold()` 返回持有的槽锁，调用方一直拿着到下发完（锁的顺序仍是槽 → 实例）；只对 Adb 拒绝的三种操作（追加、运行中改选项、直接点击）在下发的那把实例锁里判断（`refuse_on`）。截图订阅拿的是「通行证」（第 3 节第 18 条），效果相同。槽在忙时，被挡住的不只是这一轮的实例，而是**所有 Adb 实例**（第 10 节第 3 条）。
8. **`android_input.rs`**：旧模块在所有系统上编译（其他系统 `clear_touch_marker` 返回 `Unsupported`）；现在整个模块只在 macOS 编译，`Unsupported` 去掉。布局写成常量。按序列号的锁函数换成 `take_device_lock(path)`。
9. **新钩子**：`maa_get_task_status`（槽忙时由槽按这一轮的任务状态回答）和 `start_tasks_impl` 在绑定那把锁里的再核对（`refuse_desktop_bind`）是旧栈没有的；`post_screencap_impl` 旧栈已有。
10. **`ANDROID_*` 常量和拒绝文案**从旧栈的 `utils.rs` 搬进 `android_run.rs`（`APPEND_REFUSED`、`LIVE_OVERRIDE_REFUSED`、`PIPELINE_OVERRIDE`、`CONNECTION_CHANGED`）；上游的 `utils.rs` 没改。
11. **`disconnect_agent`**（5 秒超时）从旧栈 Mac 层的 `maa_agent.rs` 复制进 `android_run.rs`，去掉了它在 macOS 以外不设超时的分支（模块本来就只在 macOS）。
12. 测试里的期限：退出的上限 `exit_wait` 从 1.5 秒放宽到 3 秒，几处固定睡眠后断言阶段的写法改成等事件或只断言下限（见第 7 节）。

## 3. 每个钩子

共同的理由：**(W)** 每个钩子都在 `#[cfg(target_os = "macos")]` 下，Windows 和 Linux 不编译它（第 4 节）。**(M)** 原生 Mac 上，钩子只在「实例绑定的控制器是 Adb」或「槽在忙、而这个实例是这一轮的实例或绑定的是 Adb」时改变结果；槽只会被 Adb 实例的开始取得（`claim` 要求 `ControllerConfig::Adb`），取得之后这个实例的重连、换控制器、销毁都被拒绝，所以槽在忙的实例一定是 Adb 实例。别的实例在槽忙时被挡住，只因为它绑定的（或正要连接的）是 Adb。Win32 和 MacOS 实例上钩子不成立，往下走上游原来的代码，一行没动。持锁的钩子只多拿一把槽锁（顺序永远是槽 → 实例，槽锁里的代码从不反过来拿槽锁；Tasker 的回调线程也是先槽后实例）。

「反面测试」都在 `android_run/tests.rs`，`with_and_without_an_android_run` 把每个检查在槽空闲和「槽正为另一个 Adb 实例 A 运行」两种情况下各跑一次，Win32 实例 W 和 MacOS 实例 M 的结果必须是上游的结果，槽的阶段、连接计数、退出标志都不变。单元测试里没有原生句柄、没有加载 MaaFramework，所以「上游的结果」是上游代码在这种状态下给的答复（`Controller not connected`、`Tasker not created`、`ensure_loaded` 的错误、停止的计数变化等）。带 Tauri `State`/`AppHandle` 参数的函数在单元测试里建不出来，这几个钩子测的是它们先调用的那个函数（返回「不管」就原样往下走），再由 `every_hook_is_macos_only_and_sits_where_it_dispatches` 读源码确认钩子就是那一句、在 `cfg(macos)` 下、位置在下发之前。

| # | 文件 / 函数 | 何时起作用 | 做什么 | 反面测试 |
| --- | --- | --- | --- | --- |
| 1 | `maa_agent.rs` `start_tasks_impl` 开头（四行 `info!` 之后） | `diverts`：实例绑定的控制器是 Adb | 交给 `android_run::start`，下面的上游流程对它一行不执行 | `start_hooks_never_divert_or_refuse_a_desktop_start`：W、M、不存在的实例都不转；A 转 |
| 2 | 同上，紧接着；以及绑定那把锁之前再一次 | `reset_state` 且槽不空闲（启动中、运行中、收尾，收尾等 `owner.lock` 时先试锁） | 返回上游自己的拒绝文案「请先停止正在运行的任务组……」 | 同上：槽空闲时 `group_running` 为假；`every_operation_on_a_busy_instance...` 里槽忙时为真 |
| 3 | 同上，绑定那把实例锁里、找到实例之后、改任何状态之前 | `refuse_desktop_bind`：没转走的开始，此刻实例是 Adb（开头判定之后连接换成了 Adb） | 拒绝（`CONNECTION_CHANGED`）。另一个方向（安卓开始期间控制器不再是开始时那个 Adb）由槽的 `commit` 核对句柄和类型 | 同上：W、M、没有控制器的实例永远放行（「始终是 MacOS 的开始」不会被拒绝）；A 被拒绝 |
| 4 | `maa_agent.rs` `stop_agent_impl` 开头 | 槽对这个实例在忙 | 由槽停止和收尾（agent 不在实例上） | `stopping_desktop_agents_goes_through_the_shared_code`：W、M 的启动代数照上游加一，返回 `Ok(())` |
| 5 | `maa_core.rs` `connect_controller_impl` 入口 | 槽为这个实例在忙，或槽在忙而这个实例绑定的、或要连接的配置是 Adb → 拒绝；配置是 Adb → 输入固定 Maatouch、截图固定 RawWithGzip；任何实例都登记一次「连接进行中」（只被槽的 `claim` 读） | 登记一直跟到工作线程发布控制器之后（调用方的 future 被丢弃也一样） | `desktop_configs_pass_the_connect_entry_untouched`（Win32/MacOS 配置原样通过，槽忙时也一样）；`other_shared_entry_points...`：W、M 返回上游的 `ensure_loaded` 错误 |
| 6 | `maa_core.rs` `stop_task_impl` 开头 | 槽对这个实例在忙 | 由槽停止（启动中 → 取消；运行中 → 写停止请求、未完成的任务失败、开始收尾；收尾中 → 什么都不做） | `stopping_desktop_instances_goes_through_the_shared_code`：W、M 照上游记下停止、代数加一；不存在的实例照旧报错 |
| 7 | `maa_core.rs` `disconnect_controller_impl` | 槽为这个实例在忙，或槽在忙而这个实例是 Adb | 拒绝，否则持槽锁直到释放完 | `other_shared_entry_points...`：W、M 的 `hold(Disconnect)` 放行；源码位置测试 |
| 8 | `maa_core.rs` `destroy_instance_impl` | 同上 | 拒绝，否则持槽锁直到实例移除 | `other_shared_entry_points...`：W、M 照上游被销毁 |
| 9 | `maa_core.rs` `load_resource_impl` | 同上 | 拒绝，否则持槽锁直到提交完资源包 | `other_shared_entry_points...`：W、M 返回上游的 `ensure_loaded` 错误 |
| 10 | `maa_core.rs` `maa_destroy_resource`（Tauri 命令） | 同上 | 拒绝，否则持槽锁直到销毁完 | `hold(DestroyResource)` 对 W、M 放行；源码位置测试 |
| 11 | `maa_core.rs` `run_task_impl`（Tauri `maa_run_task` 和 HTTP `/tasks/run`），在下发的实例锁里、改代数之前 | 实例是 Adb | 拒绝追加（`APPEND_REFUSED`） | `appends_option_changes_and_clicks...`：W、M、没有控制器的实例放行；`other_shared_entry_points...`；源码位置测试（在 `get_mut` 之后、`start_generation` 之前）；`web_server.rs` 的 `/tasks/run` 调用的就是它 |
| 12 | `maa_core.rs` `override_pipeline_impl`，实例锁里 | 实例是 Adb | 拒绝（`LIVE_OVERRIDE_REFUSED`） | W、M 照上游返回 `Tasker not created`；A 被拒绝（`the_shared_click_and_option_change...`） |
| 13 | `maa_core.rs` `post_click_impl`，选出控制器的那把实例锁里 | 实例是 Adb（不管槽忙不忙） | 拒绝（直接点击绕过 agent 的画面核对和输入记录） | W、M 照上游返回 `Controller not connected`；A 被拒绝 |
| 14 | `maa_core.rs` `post_screencap_impl` | 槽为这个实例在忙，或槽在忙而这个实例是 Adb | 拒绝（`SCREENCAP_HELD`，调用方用缓存的图），否则持槽锁直到发出 | `no_screencap_is_posted...`：槽忙时 A 和另一个 Adb 实例 B 都被拒绝；W、M 和空闲时的 A 照上游返回 `Controller not connected` |
| 15 | `maa_core.rs` `maa_is_running`（Tauri 命令） | 槽对这个实例在启动中或运行中 | 回答 `true` | `reports_running` 对 W、M 为假；源码位置测试 |
| 16 | `maa_core.rs` `maa_get_task_status`（Tauri 命令） | 槽对这个实例在忙；或这个 ID 属于这个实例的上一批安卓任务（直到下一批取代它） | 按实例上的任务状态回答（槽忙时不认识的 ID 答 `Failed`，和上游对无效 ID 一样；空闲时不认识的往下走上游） | `task_status` 对 W、M 返回 `None`（往下走上游）；`the_slot_answers_task_status...`、`the_last_batch_keeps_its_task_status...` |
| 17 | `state.rs` `maa_get_instance_state`、`get_all_states_impl` | 槽对这个实例在启动中或运行中（在拿实例锁之前读槽） | 快照的 `is_running` 设为真，其余字段是上游的快照 | `the_state_snapshot_reports_only_the_android_instance_as_running`：B、W、M 不是运行中，收尾时 A 也不是 |
| 18 | `screenshot_service.rs` 截图订阅，第 3 步下发之前 | 槽为这个实例在忙，或槽在忙而这个实例是 Adb | 这一轮不截图（订阅者拿缓存的图）。否则拿一张「通行证」（`screencap_hold`，在槽锁里、只在没被挡住时发），一直拿到同步的 `post_screencap` 之后、下一个 `.await` 之前放掉；`claim` 在槽锁里等所有通行证放掉（上限 2 秒，超时拒绝开始）才进「启动中」，所以通过检查的截图一定在这一轮开始之前发出。通行证不是 `MutexGuard`，因为订阅的 future 必须是 `Send`（编译器不接受跨 `.await` 存活的 `MutexGuard`，显式 `drop` 也不行） | `a_claim_waits_for_a_screencap_already_allowed...`；`screencap_held` 对 W、M 为假；源码位置测试 |
| 19 | `lib.rs` 启动时（`load_config` 之后） | 总是（macOS） | 只在**本数据目录**的 `config/android-input/` 下、只在能拿到 `owner.lock` 时删 `touch.json`；目录不存在什么都不创建 | `android_input` 的 `the_startup_cleanup_touches_only_this_data_directory`、`a_marker_is_kept_while_an_agent_holds_the_lock`、`no_directory_means_nothing_to_clear`。没有安卓运行过的数据目录没有这个目录，等于什么都不做 |
| 20 | `lib.rs` 窗口销毁、`RunEvent::Exit`（托盘退出） | 总是（macOS），槽空闲时立即返回 | 关闭安卓开始的准入；运行中的一轮走停止的握手，最多等 10 秒到「切不断触摸」为止 | `quitting_with_an_idle_slot_returns_at_once_and_touches_nothing_else`：槽空闲时立即返回、实例不变 |
| 21 | `types.rs` `MaaState` | — | 加 `android_run` 字段（`Default`） | 所有测试都在用 |
| 22 | `mod.rs` | — | 声明 `android_input`、`android_run` | — |
| 23 | `Cargo.toml` / `Cargo.lock` | macOS 的依赖表 | `objc2 0.6`、`objc2-foundation 0.3`（已经是 tauri/wry 的传递依赖，锁文件只多了 mxu 依赖列表里的两行，没有新包） | `check_rust_cfg.py` |

**原生 Mac 行为唯一会变的地方**是第 2 条：槽在忙（为某个 Adb 实例）时，电脑端实例的整批开始被拒绝，文案是上游自己「同时只跑一组」的那句。这是设计表 1.3 第 4 行要的，只在安卓运行（含收尾）期间。其余钩子在 Win32/MacOS 实例上都不成立。

HTTP 接口：`web_server.rs` 没改；它的开始、追加、停止、连接、加载资源、改选项、断开、销毁、点击、截图、状态路由调用的就是上面这些 `*_impl` 函数（源码位置测试逐个核对调用存在）。所以 HTTP 的 `/tasks/start` 带的 `cwd`、`agent_configs` 到了 `start_tasks_impl` 就被转走的安卓开始丢掉；`/tasks/run` 对 Adb 实例被第 11 条拒绝。

## 4. Windows 编译怎么核对的

本机只装了 `aarch64-apple-darwin` 目标，没有加 Windows 目标（要下载标准库，改动共用机器的工具链；而且 `ring` 等依赖的构建脚本要 Windows 的 C 工具链，交叉 `cargo check` 大概率在依赖上就失败）。所以靠这三条：

1. **`scripts/android/check_rust_cfg.py`**（新，有测试）：和上游合并基点比，7 个共用 Rust 文件**没有删除或改动的行**；每个新增块都是「注释/空行 + `#[cfg(target_os = "macos")]` + 一个括号配平、以 `;`、`}` 或 `,` 结尾的语句或条目」的序列；`Cargo.toml` 的新增都在 `[target.'cfg(target_os = "macos")'.dependencies]` 表里；`Cargo.lock` 只多了 `"objc2"`、`"objc2-foundation"` 两行。只有新增、而且每个新增在非 macOS 上被 `cfg` 整个去掉，所以 Windows 看到的文本就是上游的文本。输出：`cfg check passed`。
2. 新文件（`android_run.rs`、`android_run/`、`android_input.rs`）只经 `mod.rs` 里两条 `cfg(macos)` 的 `mod` 声明引入，非 macOS 上不存在；共用文件里没有加任何 `use`（不会在 Windows 上多出未使用的导入）。
3. 没有改任何上游行的可见性（`start_single_agent`、`emit_agent_output` 保持私有，第 2 节第 3 条）。

fork 的 Windows 工作流（`android-fork-windows.yml`）会在 PR 上真的编译和跑 `cargo test --lib`，这是最终的证据。

## 5. 测试和上游对照

- `cargo test --lib`（`upstream_tests.py rust-run`）：本分支 83 条，82 条通过、1 条忽略（上游 9 条：8 条运行、`macos_window_controller::tests::real_capture_geometry` 忽略；安卓 74 条：`android_run::tests` 63、`android_input::tests` 9、`activity::tests` 2）；上游干净副本 9 条，8 条通过、1 条忽略（与本分支共用 target 目录，按顺序跑）。Windows 上上游没有库测试（7 条 `macos_window_controller` 是 macOS 的，2 条 `unix_venv_python_tests` 是 `not(windows)`），安卓测试也不编译，所以 Windows 的对照两边都是空的、照旧严格比较。
- `compare` 的行为：**不加选项时，新增的测试算不同**（`absent -> ok`，另外 `rust::<file>` 的 `ran:8` → `ran:82` 也算一条）。所以 `compare` 加了 `--allow-added PREFIX`：基点没有、以 PREFIX 开头的测试 ID 列为新增、不算不同（但新增的测试没通过就算不同），它们所在文件的 `ran:N` 先减去新增的再比；其余每一条必须逐条相同。`compare .build/p5/rust-base.json .build/p5/rust-head.json --require-ran rust --clean-when-empty rust --allow-added rust::commands::android_`：74 条新增排除在外，**两边各 11 条结果，0 条不同**。
- Python/Node：`upstream_tests.py run` 对 `.build/upstream-base.json`：两边各 396 条，0 条不同，`test_task_restart.cjs` 两边都跑了。
- 全部 `scripts/test_android_*.py`（25 个文件）通过。
- `check_seam.py`：通过，共用文件 10 个（`agent/main.py` 和表 1.3 第 2–10 行）。`check_rust_cfg.py`：通过。`check_uid_literals.py`：树和 `--commits origin/android-on-upstream..HEAD` 都没有发现。
- `cargo build --locked --bin mxu`（macOS）：通过；编译警告和上游干净副本逐行相同（6 行，都是上游已有的）。

跨语言的测试：`the_data_root_layout_is_the_agents` 读 `agent/android/device.py`，比 `ANDROID_INPUT_DIR`、`OWNER_LOCK`、`TOUCH_MARKER`、`STOP_REQUEST`、`ANDROID_OUTPUT_DIR`、`AGENT_LOG_DIR`、`DEVICE_LOCK_PATH`，并读 `paths.py` 的 `DATA_DIR_ENV`；`the_entry_list_is_the_resources_and_the_runners` 读 `android_entries.json`、`runner.py`、叠加文件；`the_agent_is_interface_jsons_launched_from_the_install_directory` 读 `interface.json`；`adb_connections_use_the_controller_definitions_methods` 读叠加文件的 `adb.input`/`adb.screencap`。不接遥测：`the_slot_reports_to_the_local_statistics_only` 读三个安卓源文件（去掉注释），不许出现 `telemetry`、`task_diagnostics`、`diagnostic_upload`、`diagnostic_images`、`sentry`、`get_logs_dir`、`start_single_agent`、`emit_agent_output`，`task_stats::` 只许 `register_posted_task`、`on_task_start`、`on_task_finished`。

## 6. `debug/` 遗留

### 6.1 (a) agent 的输出：改道，不打码

决定：**槽自己启动 agent，输出只写 `<数据目录>/logs/android/agent/agent-<pid>.log`**（第一行输出时才建目录和文件，每行带时间和流名），不进 `debug/mxu-agent-*.log`、不经 `info!`/`warn!`（`debug/mxu-tauri.log`）、不发给界面和 WebSocket。理由：在 Rust 里打码要重写 `android.account.scrub` 的 UID 规则，两份规则会漂移；而且 agent 进程里 MaaFramework 自己的控制台输出不经过 Python 的打码。用户看到的安卓消息本来就不走这条路，而是经 `MaaNikki_Daily_Message` 节点的 focus 回调（agent 打过码）。代价：界面上看不到 agent 的原始输出（例如回溯），要看 `logs/android/agent/`。槽自己的拒绝原因等提示（不含游戏文字）照旧发到界面。

### 6.2 (b) 客户端进程里 MaaFramework 的 `maafw.log` 和错误截图：协调者定，不切全局选项

事实（第一轮之前查的）：

- 客户端在 `maa_init` 里用数据目录调用 `Toolkit::init_option`，客户端进程里的 MaaFramework 因此把 `maafw.log` 写在 `<数据目录>/debug/`，`save_on_error`（5.16.1 默认开）的截图写在 `debug/on_error/`。安卓这一轮的 Tasker 在客户端进程里：agent 的 `run_recognition` 经 IPC 回到客户端执行，文字识别的原文（可能有 UID）记进这个 `maafw.log`；入口节点的自定义动作失败时，框架把控制器最近一张截图（整张游戏画面，有 UID）存进 `debug/on_error/`。
- MaaFramework 5.16.1（Rust 绑定 `maa-framework` 1.22.0 / `maa-framework-sys` 5.13）能管这两件事的**只有全局选项**（`LogDir`、`SaveOnError`、`DebugMode`、`SaveDraw`、`StdoutLevel`）；Tasker 的选项只有 `Invalid`，资源和控制器的选项都不管日志。
- 安卓运行期间电脑端可能也在下发（追加、`/tasks/run`、R2 的窗口、电脑端实例的连接和截图），切全局选项会改变它们。

协调者的决定（第一轮之后）：**不切全局选项、不改收集器**。上传这些文件的只有上游的遥测和诊断（`task_diagnostics.rs` 经 `telemetry.rs`）；P6 的打包包装脚本给包标上非发布版本号，上游的 `is_blocked_by_build` 就不初始化遥测（开发客户端是调试构建，本来就被挡住）。P5 加的闸：`claim` 里先问 `telemetry::is_active()`（上游已有的 `pub` 函数，只读，`is_diagnostics_active()` 也以它为前提），激活时拒绝开始，提示「此版本会上传诊断信息，安卓运行在此版本中不可用。」，什么都不拿（槽、设备锁、App Nap 守卫）。测试 `no_android_run_starts_while_upstream_telemetry_is_active`（假的闸门为真时拒绝，设备锁照旧空着；生产的闸门就是 `telemetry::is_active`）；`the_slot_reports_to_the_local_statistics_only` 只放过这一处只读的引用。

仍然存在的（风险 191）：识别原文和失败帧照样留在本机的 `debug/maafw.log`、`debug/on_error/`（「导出日志」会带上）；闸门只在开始时看一次，用户在运行中打开遥测（`telemetry_set_enabled`，只在没被版本挡住的包里会初始化）不会让这一轮停下。

## 7. 新测试在 Windows 上的表现

| 测试文件 | Windows 上 | 为什么对 |
| --- | --- | --- |
| `client/src-tauri/src/commands/android_run/tests.rs` | **不编译** | 父模块 `android_run` 在 `mod.rs` 里是 `cfg(target_os = "macos")`，`mod tests` 跟着不存在；里面用的 `libc::kill`、flock、`sleep` 子进程、`objc2` 都只在 macOS 有。Windows 的 `cargo test --lib` 因此和上游一样一条测试都没有（上游的 9 条都按平台选在 macOS/Unix），对照两边一致 |
| `android_run/activity.rs` 的 `mod tests` | 不编译 | 同上 |
| `android_input.rs` 的 `mod tests` | 不编译 | `android_input` 同样是 `cfg(macos)` 的模块 |
| `scripts/test_android_core.py`（改：停止管道一条） | 跑 | 用 `io.StringIO` 当标准输入，不读真正的标准输入、不起子进程、不碰文件 |
| `scripts/test_android_check_tools.py`（改） | 跑 | 新加的 `RustCfgTests` 只处理内存里的字符串；`compare` 的新测试用临时目录、ASCII 的 JSON；不读 Git、不依赖路径分隔符或时钟。这个文件是 `test_android_*`，上游对照的 `run` 不收它，fork 的工作流把它当安卓离线测试跑 |

Rust 测试里的写法：路径都用 `Path::join`，写文件用 UTF-8 和 `\n`；不读当天时间。时长只用单调时钟，断言要么是「等的事件发生之后」的下限（例如 agent 子进程活 0.3 秒，收尾至少等了 0.3 秒），要么是对 3 秒 `exit_wait` 这样宽的上限；原来固定睡 350 毫秒后断言阶段的地方改成等事件。它们只在 macOS 上编译和运行。

## 8. 旧代码里看着不安全的地方（都处理了）

1. 旧槽用**实例上已加载的资源**：HTTP 接口能把任意路径加载进实例，重定义安卓入口（设计 2.3 第 2 行）。现在每轮新建。
2. 旧槽用**请求里的 agent 配置和 `cwd`** 启动子进程：HTTP 接口能让客户端启动任意程序。现在固定。
3. 旧槽在回调里调**遥测**，失败时上游的诊断会带走 `debug/` 里的安卓日志和帧。现在一处都不调。
4. 旧 `android_input` 模块在 Windows 上也编译。现在不编译。
5. 旧的拒绝是「查完放锁再下发」。现在持锁到下发（截图订阅除外，第 3 节第 18 条）。
6. 旧 `apply_task_event` 对重复的开始回调会重复登记统计。现在去重。
7. 旧栈在停止请求写不进去、或触摸标记 5 秒没消失时**结束 agent 子进程**，可能正好在手势的按下和抬起之间（Codex 第一轮第 1 条）。现在不结束，见第 10 节第 1 条。
8. agent 的连接没有上限（上游的默认值，旧栈同样）：agent 在连上之前退出时槽一直停在「启动中」。现在有上限、有人看着，见第 10 节第 2 条（风险 190 已修）。

## 9. 新记的风险（计划文档 190 起）

- **190**（已修，第一轮）：agent 连接没有超时。
- **191**：`debug/` 下客户端框架的 `maafw.log` 和 `on_error` 截图留在本机；上传靠遥测闸门挡住（第 6.2 节）；闸门只在开始时看。
- **192**：安卓 agent 的日志 `logs/android/agent/` 不受存储配额管理，「清理日志」会连同 `logs/` 的子目录一起删掉（P2 记下的第 4 点，同样适用于 `logs/android-input.jsonl`）。前提：长期使用。后果：日志慢慢变多（每轮一个小文件），或被用户清理掉；不影响运行。
- **193**：槽的 `spawn_agent` 复制了上游 `start_single_agent` 的环境变量和启动步骤；上游以后改了那里，安卓这边不会跟着变。同步上游时对照 `maa_agent.rs` 的 `start_single_agent`。
- **194**（Codex 第一轮，记录）：`check_rust_cfg.py` 按行配平括号，一行里一个 `#[cfg]` 之后写两条语句，第二条不受 `cfg` 管也能通过；`Cargo.toml` 只看新增块第一行所在的表；`Cargo.lock` 只看行的文字、不看属于哪个包。前提：构造的差异（实际的差异没有这些写法，审查逐处看过）。修法（未做）：按语法条目和依赖表核对。
- **195**（Codex 第一轮，记录）：系统拒绝创建收尾线程时，收尾工作被丢掉，槽停在「收尾」、没有人做收尾（之后的开始一直被拒绝，要重启）。前提：线程创建失败（资源耗尽）。修法（未做）：留着工作重试，或在当前线程做。
- **196**（Codex 第一轮，记录）：`Task.Starting` 被接受之后、统计登记之前（回调线程在槽锁之外登记）按了停止，收尾可能先注销一条还不存在的记录，随后的登记就一直留在统计的活动表里（这个任务的时长和次数不记）。前提：停止正好落在这几条语句之间。后果：本地统计少记一次；不影响运行。修法（未做）：登记和注销在同一个归属下按顺序做。
- **197**（第一轮）：一轮停在「收尾」等触摸确认时没有上限：agent 卡住、标记不消失、动作也不返回，槽就一直「收尾」，之后的开始被拒绝，要重启 MaaNikki（界面有说明）。这是「从不在按下和抬起之间结束 agent」的代价；退出客户端最多等 10 秒。
- 设计附录 A 的 R2、R3、R5、R7 照旧（P5 没有改变它们的前提）；风险 178（总闸之前电脑端入口会进安卓 agent）随精确入口清单关闭。

## 10. Codex 第一轮（`.build/reviews/p5-r1.out.md`）之后改的

1. **从不在按下和抬起之间结束 agent。** 停止（和退出）除了写 `stop.request`，还在 agent 的标准输入上写一行 `stop`（槽启动 agent 时把标准输入接成管道，设 `MAANIKKI_ANDROID_STOP_PIPE=stdin`；agent 的 `agent_main.start_stop_pipe_watch` 读到就设进程内的安卓停止，就是父进程消失时用的那个标志：停止检查答「已停止」、手势提前抬起并由 agent 确认、不写不删数据目录里的任何文件）。所以停止请求写不进去时停止照样到得了正在执行的动作。收尾不再有 5 秒后结束 agent 的那条路：工作线程一直等到「切不断触摸」——`touch.json` 消失（然后 `post_stop`，这时已经清不掉排队中的抬起）或者这一轮的动作返回（Tasker 自己停了）；agent 已经死了就断开客户端，让 Tasker 等的那次调用返回；等过 `touch_wait` 告诉用户为什么还在收尾。之后 `child_exit` 到期**只在没有触摸预留时**结束 agent；标记还在就不结束、槽停在收尾并说明（重启时的恢复边界处理标记）。退出最多等 `exit_wait`（10 秒，覆盖按铃 4.5 秒的上限加 1.5 秒的确认和收尾）到「切不断触摸」，然后结束 agent 继续退出，没确认的标记留给下一次。测试：`a_stop_with_down_acknowledged_and_up_pending_waits_for_the_agent_and_never_kills_it`（按下已确认、抬起待确认：过了所有期限 agent 仍活着、没有 `post_stop`；标记消失后才 `post_stop`）、`an_unconfirmed_touch_whose_action_returned_keeps_its_marker_and_its_agent`、`a_stop_request_that_cannot_be_written_stops_the_agent_through_its_pipe`（替身 agent 从管道读到 `stop`、自己退出，没被结束）、`quitting_with_down_acknowledged_and_up_pending_waits_for_the_lift_and_keeps_an_unconfirmed_marker`（四种情形）；Python 侧 `test_the_clients_stop_pipe_sets_the_stop_every_action_honours`。
2. **风险 190 修了。** `connect_agent`：握手在自己的线程里做（MaaFramework 的连接打断不了），连接前把超时设成 `Timing::handshake`（120 秒），连上后改回 -1 再注册回调；等的时候同时看 agent 子进程退出、这次开始被停止（或退出）、上限，哪个先到都结束这次开始：结束并回收子进程（它没连上，碰不到设备），提示「安卓 agent 未能启动：……」（带退出状态或原因），`StartClaim` 随之放掉槽、设备锁和 App Nap 守卫；放弃的握手线程在上限内结束、丢掉它的客户端。测试：`an_agent_that_exits_before_connecting_ends_the_start_and_frees_the_slot`（子进程 `exit 3`：很快结束、提示带 3、守卫结束、设备锁空出、第二次取得槽成功）、`a_stop_during_the_handshake_ends_the_start_at_once_and_a_second_start_claims`、`a_handshake_that_never_comes_is_bounded`。
3. **截图。** 订阅持「通行证」到同步下发之后（第 3 节第 18 条），`claim` 等通行证放掉；槽在忙时**所有 Adb 实例**（不只是这一轮的实例：另一个实例可能用另一个序列号连着同一台模拟器）的截图、连接、断开、销毁、加载或销毁资源都被拒绝；Win32、MacOS 实例照旧。原来期待第二个 Adb 实例放行的测试改成期待它被拒绝。
4. **`maa_get_task_status`** 在这一轮结束之后仍回答上一批的 ID，直到下一批取代它（`the_last_batch_keeps_its_task_status_after_the_run_until_the_next_batch`）。
5. **fork 的 macOS 工作流**的 Rust 对照加 `--allow-added rust::commands::android_`，Windows 照旧严格；第 5 节的测试数改正。
6. （前端「开始后马上停止」：P6。）
7. 记录项里顺手修的：请求的 `pi_envs` 不能覆盖 `PI_MAANIKKI_DATA_OVERLAY`（`a_request_cannot_set_the_slots_own_environment`，同一个测试也核对 Rust 和 `agent_main.py` 的管道名字一致）；`check_seam.git`（`check_rust_cfg.py` 也用它）按 UTF-8 解码；「需要 git」的跳过条件挪回用 git 的测试类上。其余记录项记为风险 194–196。

## 11. Codex 第二轮（`.build/reviews/p5-r2.out.md`）之后改的

1. **用户停止是停止，不是失败（第 6 条）。** agent 侧：标准输入的 `stop` 有自己的标志 `DeviceInputState.client_stopped`（`mark_client_stop` 同时设 `parent_exited`，因为每个动作都认的是那个停止检查），`android_user_stop` 和 `stop_requested` 都对它答「是」，所以动作的异常处理不会对用户取消发「任务未完成」；真正的父进程退出照旧不算用户停止。Rust 侧：普通的停止（和退出）不再把未完成的任务和整轮标成 `Failed`，而是把未完成的任务改成 `idle`、整轮没有结果（`overall_status` 为空：前端只认 `Succeeded`/`Failed`，其余保持自己的显示）；收尾结束时如果触摸标记还在（输入没确认），才把这些任务和整轮改成失败（`RunEvents::unconfirmed` → `apply_unconfirmed`）。这一轮自己结束（全部完成、内部 `post_stop`）照旧。测试：Python `test_the_clients_stop_pipe_sets_the_stop_every_action_honours`、`test_a_parent_exit_is_no_user_stop_but_the_pipe_stop_is`、`test_a_user_cancellation_through_the_pipe_ends_an_action_without_a_failure_message`；Rust `a_user_stop_while_running_leaves_the_unfinished_tasks_idle_and_finishes`、`a_user_stop_is_reported_stopped_unless_its_touch_stays_unconfirmed`。
2. **原生 Mac 的截图不碰槽（第 5 条）。** `involves_slot` 只在实例锁里看实例绑定的（或要连接的）控制器是不是 Adb，**不拿槽锁**；不是 Adb 的实例，`hold`、`enter_connect`、截图一律直接放行，不计数、不等 `claim` 的排空。截图只有「会真的发出去的 Adb 截图」才拿通行证（`screencap_gate(.., will_dispatch)`；订阅这一轮不截图时也不拿），所以原生的截图既不会被安卓开始的排空拖住，也不可能让安卓开始因为通行证没放而被拒绝。`post_screencap_impl` 的钩子同样换成 `screencap_for_post`。测试：`native_capture_never_waits_on_or_delays_an_android_claim`（`claim` 排空期间 W、M 的截图门、单次截图、资源钩子都在 100 毫秒内返回，通行证计数只有那张 Adb 截图）。连接面：原生实例的连接不再登记到槽里（`desktop_configs_pass_the_connect_entry_untouched` 改为期待计数 0）。
3. **停止请求写不进去时从不 `post_stop`（第 1 条）。** 工作线程只在 `stop.request` 确实写在磁盘上时，才把「没有触摸预留」当作可以 `post_stop`；写不进去时只等这一步自己结束（和标记规则），提示「停止请求写不进数据目录……」。没有应答协议。测试：`a_stop_whose_request_file_cannot_be_written_never_posts_the_framework_stop`（输入目录可写、`stop.request` 被同名目录占着：没有预留也不 `post_stop`，动作返回后结束，从头到尾没有 `post_stop`）。
4. 记录项里修的：agent 的读取线程把关闭的流（`ValueError`/`OSError`）和没有标准输入（`None`）当作结束（`test_a_closed_or_missing_stdin_ends_the_reader_quietly`）。
5. 只记录（计划文档风险 198–201）：第 2 条（动作返回时标记还在：退出提前结束 agent、收尾后槽回到空闲时 Adb 预览又能截图）、第 3 条（另一个 Adb 句柄排队中的截图）、第 4 条（槽取得之前已经放行的另一个 Adb 连接）、全部提交失败的替换批次让上一批的状态查询落空。

## 12. Codex 第三轮（`.build/reviews/p5-r3.out.md`）和 Windows 假设审查（`p5-win.out.md`）之后改的

协调者只让修下面这些（第三轮的第 1、2 条记为风险 202、203；第 6 条见下）。

1. **开始进 Rust 之后、取得槽之前按的停止（第 3 条）。** `start_tasks_impl` 的钩子改成 `divert`，在选定安卓开始的那一刻取实例的 `start_generation` 交给槽；`claim_at` 在实例锁里比较，变了（上游的停止、`stop_agent_impl` 都会推进它）就按取消拒绝，什么都不提交（`a_stop_between_the_divert_and_the_claim_refuses_the_start`）。
2. **取消的任务有明确的结果（第 5 条）。** `TaskStatus` 加了只在 macOS 编译的 `Cancelled`（`types.rs` 新增三行，`cfg(macos)`）；用户停止留下 `idle` 的任务，`maa_get_task_status` 答 `Cancelled`。用户停止时记下这一轮被取消的任务（已提交、还没有结束回调），它们之后的 `Tasker.Task.Succeeded/Failed` 回调**不转给界面**（不会出现「未完成」）；停止之前已经结束的任务照常转发；下一批提交时清掉（`cancelled_tasks_answer_cancelled_and_their_end_callbacks_stay_out_of_the_ui`）。
3. **「任务已完成」推送（第 6 条）：P5 修不了，要前端。** 推送（`useRunResultNotifier.ts`）只在 `instanceTaskStatus[id] === null` 时不发；`appStore.ts` 从后端快照只认 `Succeeded`/`Failed`，其余（包括槽给的空值）在映射里根本不出现，是 `undefined` 不是 `null`，所以后端给什么都改变不了这个判断；本地停止又是先把 `isRunning` 置假、后设 `null`。要改的是前端（推送要求明确的 `Succeeded`/`Failed` 才发，或者停止时先设状态），属于 P6。
4. **启动参数的日志（第 8 条，槽自己的部分）。** 槽的可执行文件、参数（含 socket 标识）、目录写进 `logs/android/agent/agent-<pid>.log` 的第一行（`[launch]`），`info!` 只记 pid（`the_slots_launch_details_go_to_the_agent_log_not_the_client_log`）。上游 `start_tasks_impl` 开头的请求转储（`tasks`、`agent_configs`、`cwd`）没动：里面是入口名、管线覆盖（安卓任务没有选项，前端给的是 `{}` 之类）、任务列表条目的 ID、任务名、前端已脱敏的选项摘要、agent 的可执行文件和参数、安装目录的路径（含 macOS 用户名，电脑端开始同样会记）；**没有游戏 UID 或别的游戏账号信息**，和电脑端开始记下的是同一种东西。
5. **排空时放开槽锁（第 7 条，协调者批准）。** `claim_at` 做完所有检查、拿到设备锁之后先发布「启动中」，再放开槽锁等 Adb 截图的通行证放掉：「启动中」本身就挡住所有 Adb 实例的新通行证和其他 Adb 钩子，按停止会取消这次开始，另一个开始被拒绝；原生 Mac 的 `maa_is_running`、`stop_if_busy`、上游的停止都不再等排空。超时（2 秒）或排空期间被停止时放掉 `StartClaim`，槽、设备锁、App Nap 守卫随之释放。测试：`native_capture_status_and_stop_never_wait_on_an_android_claims_drain`（排空期间原生的截图、单次截图、资源钩子、`maa_is_running`、`stop_if_busy` 和上游的 `stop_task_impl` 都在排空结束前返回）、`a_stop_during_the_claims_drain_cancels_the_start`、`a_claim_waits_for_a_screencap_already_allowed_and_refuses_when_one_never_ends`。
6. **运行中 agent 意外退出（第 4 条，协调者批准）。** 提交成功后起一个看门线程（`spawn_run_watch`），在这一轮「运行中」期间每 `poll` 看一次子进程；退出了就按这一轮自己的结束收尾：未完成的任务和整轮失败，提示「安卓 agent 意外退出：<退出状态>，这一轮已结束。」，收尾线程断开客户端（等着的那次调用随之返回）、照旧遵守标记规则（标记还在就留给下一次的恢复边界），然后放掉槽、设备锁和 App Nap 守卫，不用重启客户端。阶段不再是这一轮的「运行中」时线程自己结束。收尾的等待里「agent 已退出就断开」挪到最前面，免得先 `post_stop` 再干等 10 秒。测试：`an_agent_that_exits_mid_run_ends_the_run_failed_and_frees_the_slot`（运行中放掉替身 agent：任务和整轮失败、有提示、统计注销一次、守卫结束、第二次取得槽成功；带标记的情形标记留着；正常结束的一轮不会被看门线程误判）。
7. **Windows 假设审查的四条（都是 macOS 上的时序测试）。** `finishing_ends_only_after_the_agent_exited_and_owner_lock_is_free` 改用「看到文件才退出」的替身 agent，不再用秒表；`a_user_stop_while_running_leaves_the_unfinished_tasks_idle_and_finishes` 用闸住的假 Tasker 把收尾停在「收尾中」做完两次断言再放行；断言事件列表之前先等收尾线程的最后一个事件（`wait_for_idle_and`，收尾线程是先发布空闲、放锁、再发事件的）；排空的测试改为等「启动中」出现（排空开始）再做断言，排空上限放到 30 秒，只有专门测超时的那一段用 500 毫秒。`cargo test --lib` 连续三次全部通过（90 条通过、1 条忽略）。

## 13. 窄审（`.build/reviews/p5-n.out.md`）之后改的

1. **触摸标记还在时不截图（第 1 条）。** agent 在按下之后、抬起之前死掉时，收尾放掉槽（空闲），触摸标记留着，触点可能还按着。现在 Adb 实例的截图准入（订阅和单次截图 `post_screencap_impl`，两条都经 `screencap_gate`）先查本数据目录的 `config/android-input/touch.json`（只查文件在不在；读不出算在），在就拒绝（`ScreencapGate::Unconfirmed`，单次截图回「安卓模拟器上一次的触摸没有确认抬起……」），和槽忙不忙无关，直到恢复边界（重启、运行器的确认）删掉它。会往控制器发东西的其余 Adb 钩子（追加、直接点击）本来就对 Adb 一律拒绝；开始由 agent 碰到标记拒绝。Win32、MacOS 实例在 `involves_slot` 之前就放行，不查标记。测试接在 `an_agent_that_exits_mid_run_ends_the_run_failed_and_frees_the_slot` 里：agent 带着标记退出、槽空闲之后，A 和 B 的截图门、A 的单次截图都被拒绝，不发通行证；M、W 不受影响；删掉标记后 A 又能拿到通行证。
2. 记为风险：第 2 条（风险 204）、第 3 条（风险 205）；其余记录项（第三轮第 3、5、7 条的残余时序）留给协调者。
3. **窄审确认（`.build/reviews/p5-n2.out.md`）之后：连接和开始也看标记。** 标记还在时，`enter_connect` 拒绝目标是 Adb 的连接（在任何 `post_connection` 之前，回「……恢复之前不连接安卓模拟器」），`claim_at` 拒绝新的安卓开始（在拿任何东西之前，回「上一次的触摸没有确认抬起……请先检查模拟器，再重新启动 MaaNikki（或用开发用运行器的恢复确认）」）；Win32、MacOS 的连接不受影响。测试同样接在 `an_agent_that_exits_mid_run_ends_the_run_failed_and_frees_the_slot` 里（拒绝时设备锁空着、连接没被计数；删掉标记后连接和开始都放行）。第 3 条记为风险 209。

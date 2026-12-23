# 安卓模拟器支持：在上游 main 上重建的设计

状态：**设计，待批准**（2026-12-04，第十二任主开发；Codex 审过一轮，结论已并入，见附录 A）。分支 `android-on-upstream`，起点 `upstream/main` = `a2c5762f`（v0.9.44）。本文只定方向，没有移植任何代码。

知识来源：`android-emulator` 分支（`5fee6e53`）的 `docs/android-support-plan.md`（交接、已定原则、风险 1–176）。下文说的「旧栈」指 `plan-macos-support` → `macos-phase3` → `macos-packaging` → `android-emulator`。

## 结论摘要

- **形状**：安卓是一个自成一体的子系统。agent 侧在 `agent/main.py` 的最前面按 `PI_CONTROLLER` 把整个进程交给安卓自己的入口，安卓进程**不加载任何电脑端的动作模块**，有自己的运行时、会话和动作注册；任务用安卓自己的入口（`MaaNikki_Android_*`，节点在 `resource_android/`），不再从电脑端的任务代码里分叉。客户端保留安卓自己的运行槽（`android_run.rs`），它用自己新建的资源、自己拼出的 agent 启动参数，在上游的命令入口处挂早返回。
- **共用文件：15 个被修改**（agent 1 个；Rust 9 个，含生成的 `Cargo.lock`；前端 5 个。设计时是 14 个，P6 经协调者批准加了第 15 个 `useRunResultNotifier.ts`），另有 **1 个新文件在电脑端进程里也会执行**（`agent/android_dispatch.py`）。旧栈的安卓层改了 68 个共用文件（+7.7k 行）；这次共用文件里预计新增约 250 行，Rust 部分全部在 `cfg(target_os = "macos")` 下，前端和 Rust 都以「是 Adb / 安卓槽在忙」为条件。
- **`interface.json`、`resource/`、`tasks/`、`options/` 一个字节都不改**。发布之前安卓控制器和任务只在叠加文件里，由开发目录脚本和我们自己的 Mac 打包包装脚本合成。
- **工作量**：移植 6 步加设备复验，约 10–13 个工作日（含每步 Codex 审查），见第 5 节。

## 1. 形状

### 1.1 决定

同意协调者的起点，并往前推一步：**不只是「安卓任务在电脑端逻辑之前分叉」，而是安卓运行的 agent 进程从一开始就不进入电脑端代码。**

依据（代码里查到的）：

| 事实 | 位置 | 对设计的影响 |
| --- | --- | --- |
| 上游的 `agent_action` 包装器每个自定义动作都进 `task_session`，会话的 `ensure_adapter()` 构造 `ForegroundInput`，它在 darwin 上绑定 macOS 窗口、在别处绑定 Win32 窗口 | `agent/registration.py:60`、`agent/task_control.py:251`、`agent/navigation/controller.py:176` | 安卓若沿用这个包装器和 `Runtime`，就得在会话、输入、截图里到处加分支（旧栈 `runtime.py` +652 行、`task_control.py` +47 行就是这么来的）。自己的包装器和运行时可以完全绕开 |
| 上游 `runtime.py` 在我们上次同步后又改了 382 行 | `git diff db526932 upstream/main` | 把安卓的触摸逻辑继续写在 `Runtime` 里，每次同步都会冲突 |
| 安卓模块对运行时的用法很窄：`stopped`、`log`、`pause`、`diagnostic`、`action`、`capture`、`check_focus`、`gesture` 和旧栈加在 `Runtime` 上的十来个安卓私有方法 | `agent/host/android/*.py` 的调用统计 | 一个独立的 `AndroidRuntime` 就能装下，不需要继承 `Runtime` |
| 安卓的七个任务现在借用电脑端的入口（`MaaNikki_Mailbox` 等），在 `mailbox.py`、`gameplay.py`、`daily_tasks.py`、`action/gameplay.py` 里分叉；只读检查、走路探针、星海结晶路线的入口节点调用的是电脑端注册的 `nikki.gameplay` | 旧栈这四个文件、`resource_android/pipeline/android_check.json` | 改成安卓自己的入口和动作后，这些分叉全部删掉 |
| `resource_android/` 和 `resource/` 没有同名节点或图片 | 旧计划第四层对账 | 加载 `resource_android` 不改变任何电脑端节点 |
| 上游客户端原生支持任务的 `controller` 限制：任务项、开始时的过滤都按它判断（`StartGame.json` 已经在用）；添加任务面板把不兼容的任务**显示为灰色**而不是隐藏 | `client/src/stores/helpers.ts:347`、`Toolbar.tsx:428`、`AddTaskPanel.tsx:556` | 旧栈的任务分档界面可以整个不要；面板要补一处（表 1.3 第 14 行） |
| 客户端为每次运行注入 `PI_CONTROLLER`（选中的控制器定义的 JSON），但只在控制器名字对得上时注入，子进程还会继承客户端自己的环境 | `client/src/utils/piEnv.ts:85`、`maa_agent.rs:457` | agent 启动时能确定目标，但要先去掉继承来的值（表 1.3 第 4 行） |

### 1.2 改后的结构

```
agent/main.py                    +4 行：最前面，PI_CONTROLLER 的 type 是 Adb（且主机是 macOS）→ android.agent_main.main()，然后退出
agent/android_dispatch.py        新：android_target()，只读 PI_CONTROLLER，不看客户端保存的配置
agent/android/                   新包（由 agent/host/android/ 改名搬来）
  agent_main.py                  安卓进程的入口：线程上限、日志目录、AgentServer，只注册安卓动作
  registration.py                安卓自己的动作包装器（耗时统计、消息作用域、停止、证据、给用户的失败信息、UID 打码）
  runtime.py                     AndroidRuntime：截图（设备焦点、触摸快照、焦点纪元）、触摸下发、手势、文字输入、日志
  session.py                     安卓会话：设备焦点丢失时暂停和恢复、停止轮询、证据、当前会话的查找
  device.py                      DeviceInputState、owner.lock、触摸标记、停止请求、记录文件锁（原 host/__init__.py 的安卓部分）
  paths.py                       数据根 = client_config.data_dir()；资源根 = resource_android → resource
  redeem_source.py               兑换码清单读取和结果分类（从上游 daily/redeem_codes.py 复制的纯函数）
  target.py actions.py pages.py gesture.py account.py claim_records.py
  mailbox.py monthly.py daily.py shop.py redeem.py dig.py check.py
  move.py teleport.py minimap.py crystal_route.py walk_probe.py
resource_android/                原样搬来；三个调用 nikki.gameplay 的入口节点换成 nikki.android.*；加 pipeline/android_entries.json
build/android/interface-overlay.json   nikki_android 控制器 + 八个安卓任务（七个游戏任务加只读检查）
scripts/android/                 运行器、探针、回放、开发目录、叠加合成、打包包装、隔离检查、范围检查、移植对照
client/src-tauri/src/commands/android_run.rs, android_run/, android_input.rs   原样搬来再改接口
```

### 1.3 需要修改的共用文件（15 个）

| # | 文件 | 改动 | 规模 | 为什么躲不开 |
| --- | --- | --- | --- | --- |
| 1 | `agent/main.py` | 紧跟 `sys.path` 和 `MAAFW_BINARY_PATH` 两行之后、任何上游导入之前：`if android_target(): main_android(); raise SystemExit` | +4 行 | 客户端只启动 interface 里唯一的 agent（`agent/main.py`）；动作集合只能在这里、在加载任何电脑端模块之前选定 |
| 2 | `client/src-tauri/src/commands/mod.rs` | 声明 `android_input`、`android_run` 模块 | +3 行 | Rust 模块必须登记 |
| 3 | `client/src-tauri/src/commands/types.rs` | `MaaState` 加安卓运行槽字段 | +3 行 | 槽要挂在 Tauri 管理的全局状态上 |
| 4 | `client/src-tauri/src/commands/maa_agent.rs` | （P5）`start_tasks_impl`：开头实例控制器是 Adb 就转 `android_run::start`；在绑定控制器、提交任务的那把锁里**再核对一次**控制器类型和开头判定的一致（两个方向都核对，不一致就拒绝）；`reset_state` 的「同时只跑一组」检查把安卓槽（含收尾）算作运行中；`stop_agent_impl` 开头 `stop_if_busy`；`start_single_agent`、`emit_agent_output` 改成 `pub(super)` | 约 +30 行 | 所有开始路径（界面、定时、HTTP 接口）都经过 `start_tasks_impl`，这是唯一的总闸；开头的判定和绑定之间会释放锁、可能等待重连，期间别的连接可能换掉控制器 |
| 5 | `client/src-tauri/src/commands/maa_core.rs` | 入口分支（都在它们拿实例锁、下发的那一段里判断）：`connect_controller_impl`（运行中拒绝；Adb 的输入固定 Maatouch、截图固定 RawWithGzip）、`stop_task_impl`、`disconnect_controller_impl`、`destroy_instance_impl`、`load_resource_impl`、`maa_destroy_resource`、`run_task_impl`（Adb 拒绝追加，HTTP `/tasks/run` 也走这里）、`override_pipeline_impl`、`post_click_impl`（Adb 一律拒绝）、`post_screencap_impl`（安卓运行中不发截图）、`maa_is_running`、`maa_get_task_status`（槽里的任务由槽回答） | 约 +65 行，12 处 | 这些命令会动实例的控制器或 Tasker，或直接往控制器发东西；安卓这一轮的 Tasker 和 agent 在槽里、不在实例上，运行中必须拒绝（旧栈 B5b-1 的教训） |
| 6 | `client/src-tauri/src/commands/state.rs` | `get_all_states_impl` 和单实例快照：槽里在跑的实例报告「运行中」 | 约 +12 行 | 界面的运行状态来自这里 |
| 7 | `client/src-tauri/src/lib.rs` | 启动时的恢复边界（清理本数据目录里的触摸标记，条件同旧栈）；窗口销毁和托盘退出时 `kill_on_exit` | 约 +10 行 | 生命周期事件只在这里 |
| 8 | `client/src-tauri/src/screenshot_service.rs` | 安卓运行期间不往这个实例发截图，判断放在真正下发之前（订阅线程在判断和下发之间会放开实例锁） | +6 行 | agent 可能正按着触点；截图服务直接用实例的控制器 |
| 9 | `client/src-tauri/Cargo.toml` | `objc2`、`objc2-foundation`（`cfg(macos)`，App Nap 守卫） | +5 行 | 已是 tauri/wry 的传递依赖，只是显式声明 |
| 10 | `client/src-tauri/Cargo.lock` | 生成 | +2 行 | 随 9 |
| 11 | `client/src/components/Toolbar.tsx` | Adb 的开始：在执行任何前置程序（`preActions`，会启动主机上的程序）和 `reserveDailyWindow()`（会停掉原生的探索辅助）**之前**判定目标；Adb 目标有前置程序就整批拒绝，不停探索辅助；定时运行处处按计划的目标实例取控制器（停止握手、选项覆盖、遥测，现在 `:1304`、`:1361` 取的是当前标签页的控制器）；开始请求发出前、后端返回后各核对一次是否按过停止 | 约 +50 行 | 前置程序和窗口预约都在开始请求到达 Rust 之前执行，总闸管不到；「开始后马上停止」是一个人就会碰到的路径，后端的槽在开始请求到达前还不存在 |
| 12 | `client/src/services/taskStopService.ts` | 每实例的停止计数；Adb 的「新的一次」停止 | 约 +50 行 | 同上 |
| 13 | `client/src/services/maaService.ts` | `startTasks` 的 `beforeSubmit` 回调 | +3 行 | 同上 |
| 14 | `client/src/components/AddTaskPanel.tsx` | 选中 Adb 时隐藏只属于电脑端的任务和特殊任务区（前置程序、MXU 特殊任务）；选中电脑端控制器时隐藏只属于 `nikki_android` 的任务（而不是显示成灰色） | 约 +20 行 | 面板原样会把不兼容的任务显示为灰色，特殊任务不看控制器；Rust 总闸会整批拒绝混进来的东西，但不该让用户先配出来 |
| 15 | `client/src/utils/useRunResultNotifier.ts` | （P6，2026-12-04 协调者批准）安卓运行（按运行开始时的控制器判定）结束时的推送由 `taskStopService.androidRunEnd` 按终态快照的逐任务结果生成，没有 `Succeeded`/`Failed` 就不推送；电脑端照旧 | +9 行 | 推送只在 `instanceTaskStatus[id] === null` 时不发；后端快照（`appStore.restoreBackendStates`）在同一次 `set` 里把 `isRunning` 置假、整张状态表换掉，用户停止的安卓运行没有整轮结果，条目是 `undefined` 不是 `null`，停止了一半的安卓运行会推送「任务已完成」；四个前端文件里改不到这条路径（P5 第三轮第 6 条、P6） |

另有 **`agent/android_dispatch.py`**（新文件，约 25 行）：电脑端每次启动 agent 都会执行它的判断。

Rust 改动全部在 `#[cfg(target_os = "macos")]` 下，Windows 的二进制不编译它们；macOS 上它们只在「实例的控制器是 Adb」或「安卓槽在忙」时生效。前端五处只在控制器类型是 Adb、或任务只属于 `nikki_android` 时生效。

**审查后去掉的**：`task_stats.rs`（槽在任务真正开始时才登记统计，没开始的不用注销）；`run_plan_with_entries`（整批准入，不再有部分拒绝）。

**不改的**：`interface.json`、`resource/`、`tasks/`、`options/`、`agent/` 下除 `main.py` 以外的所有上游文件、`web_server.rs`（它的开始、追加、加载资源、截图都落到上面已挂钩的函数）、`ConnectionPanel.tsx`（见风险 R3）、`scripts/release.py`、`scripts/package_macos.sh`、`.github/` 下上游的工作流。

### 1.4 考虑过但不采用的

| 方案 | 不采用的原因 |
| --- | --- |
| 客户端安卓槽把 agent 的启动参数换成 `./agent/android_main.py`，`main.py` 一行不改 | 路由藏在客户端里，读 `interface.json` 的人看不出来；运行器和别的客户端会绕过它。`main.py` 的 4 行更直白，也能单独测试 |
| 安卓用上游现成的开始/停止流程，不要安卓槽（共用文件约 8 个） | 旧栈 B5b-1 审了 5 轮：运行中重连丢掉 Tasker、换控制器后旧回调结束新一轮、停止后 agent 还没退出下一轮就开始、`owner.lock` 还被旧进程拿着——这些都是 MXU 通用流程里的时序，在安卓上的后果是触摸没确认抬起。槽已经实现、审过、在 2.11 上经 HTTP 接口验收过；而且槽能自己建资源、自己拼 agent 启动参数（2.1），通用流程做不到 |
| 安卓任务继续借用电脑端入口，在 agent 里按清单拒绝 | 需要保留分档机制和界面（旧栈 `utils.rs` +500 行、前端 9 个文件），而且电脑端任务的选项会显示在安卓任务上 |

## 2. 目标的选择和「走不到电脑端路径」的证明

### 2.1 在哪里决定

| 位置 | 依据 | 结果 |
| --- | --- | --- |
| 前端 | 实例选中的控制器（`nikki_android`，`type: Adb`）；任务的 `controller` 限制 | 添加任务面板只列安卓任务、没有特殊任务区；开始时先判目标，Adb 目标有前置程序就拒绝，不预约窗口、不停探索辅助；电脑端任务在合成的接口里被限制为 `nikki_windows`/`nikki_macos`（见 3.4），开始时被过滤掉 |
| 客户端 Rust（总闸） | `start_tasks_impl` 开头：实例的 `controller_config` 是 `Adb` | 交给 `android_run::start`，它在槽的锁里检查，任何一条不满足就整批拒绝、不提交：整批非空；每个入口都在**精确的公开入口清单**里（八个 `MaaNikki_Android_*`；运行器专用的开发入口另有一张清单，客户端从不接受）；`selected_task_id` 非空且不重复；`PI_CONTROLLER` 的 `name` 是 `nikki_android`、`type` 是 `Adb`，并且和实例上绑定的控制器一致；控制器已连接、没停止（停止了就提示重新连接，不自动重连）；槽空闲；`owner.lock` 能马上拿到。准入之后：**用新建的资源**，按顺序加载 `resource`、`resource_android` 两个可信路径，两次都成功才继续，不注册 MXU 的客户端动作（其中有启动主机程序的），不复用实例上已加载的资源；任务覆盖一律 `{}`；**agent 的启动参数由槽按安装目录自己拼**（`python` + `agent/main.py`，工作目录是安装目录），不采用请求里给的 `cwd`、可执行文件和参数（HTTP 接口能传这些） |
| 客户端 Rust（其余入口） | 表 1.3 第 4、5 行 | 电脑端开始在绑定那把锁里发现控制器已经换成 Adb 就拒绝，反之亦然；追加、直接点击在它们下发的锁里对 Adb 拒绝 |
| agent 进程启动 | `agent/main.py` → `android_dispatch.android_target()`：`sys.platform == "darwin"`，且 `PI_CONTROLLER` 能解析、`type == "Adb"` | 进程交给 `android.agent_main`，只注册 `nikki.android.*` 动作；否则走上游原来的路径，一行不变。`PI_CONTROLLER` 缺失或不能解析时按电脑端处理（不读客户端保存的配置）。安卓动作第一次执行时再用 `Controller.info` 核对连接的确实是 Adb，不是就拒绝、什么都不发。运行器专用入口只在安卓进程里、运行器打开开关时才执行 |

### 2.2 证明：安卓运行走不到上游的 darwin / `.mac` / Win32 路径

一次安卓运行在 agent 里执行的代码只有四类，逐类列举：

**(a) agent 进程的启动代码。** 安卓分支紧跟在 `sys.path.insert` 和 `MAAFW_BINARY_PATH` 之后，在 `runtime_threads`、`AgentServer`、`Tasker` 和任何 `action` 的导入之前，此前不执行任何上游函数。上游 `main()` 里的 `adopt_session_16_9_handoff`、`restore_session_16_9_windows`、`close_all_huds` 在安卓进程里**不执行**。安卓入口自己做线程上限（调用上游 `configure_worker_threads`：设 BLAS/OpenMP 上限和 `cv2.setNumThreads`，不碰窗口）、日志目录、AgentServer 的启动与关闭。上游的父进程看门狗在非 Windows 上直接返回，所以 Mac 上父进程消失时 agent 靠什么退出要单独测（风险 R4）。

**(b) 安卓进程加载的上游模块。** 按模块顶层的导入算出的闭包共 18 个：

`account_state`、`client_config`、`diagnostics`、`file_io`、`game_view`、`message_log`、`navigation`（空的 `__init__`）、`navigation.camera`、`navigation.frames`、`navigation.geometry`、`navigation.heading`、`navigation.matching`、`navigation.models`、`navigation.vision`、`performance`、`runtime_threads`、`task_control`（`navigation.vision` 顶层导入它的 `task_time`）、`vision`。

这 18 个模块的顶层没有任何 darwin 或 Win32 分支（逐个用 AST 查过，只有 `runtime_threads` 顶层 `import ctypes`）。它们函数里的平台判断只有：`task_control.ForegroundSession.ensure_hud`（只经 `task_session` 到达，安卓不进入 `task_session`）、`file_io` 和 `account_state` 的 `os.name`（主机的文件替换和加锁，按主机走是对的）、`runtime_threads` 的 Windows 分支。

旧栈安卓代码里会把这个集合撑大的导入，移植时改掉：`redeem.py` 导入的 `daily.redeem_codes`（兑换码清单和结果分类）和 `daily.runtime.parameters` → 纯函数复制进 `android/redeem_source.py`（P4：连同 `data_paths.py` 里本地清单要用的热更新覆盖层查找 `_SLOT_RE`、`_REQUIRED_OVERLAY_FILES`、`_slot_complete`、`active_overlay_dir`、`data_path` 一起复制，逐字和上游相同、测试按名字比；`data_paths` 本身仍不加载），参数直接用 `client_config.node_action_params`；`claim_records.py` 用的 `file_io.exclusive_file_lock` 是旧栈 Mac 层加的、上游没有 → 放进 `android/device.py`；旧栈的 `message_log.redact` 在安卓上就是 `account.scrub`，P2 的打码和 `pages.send_text` 的 UID 检查都要用 → `account.py` 提前到 P2 搬（只改导入，识别函数懒导入的 `android.move` 到 P4 才有）；`target.py` 用的 `task_control.active_session` → 安卓会话自己的查找；`task_control.ForegroundChanged` → 安卓自己的异常。

**上游所有平台分支（`sys.platform`、`ForegroundInput.mac`、对 `macos_window` 的引用）所在的文件，安卓进程一个都不加载**：`action/*`（含 `close_game.py`）、`daily/*`（含 `exploration`、`minigame_bling`、`redeem_codes`、`route_studio`、`starsea`、`ui`、`runtime`）、`collection/*`、`wardrobe/*`、`map_mask/*`、`navigation/controller.py`（`ForegroundInput.mac`）、`navigation/session.py`、`navigation/gingerbread_companion.py`、`overlay_style.py`、`start_game*.py`、`game_close*.py`、`tall_window.py`、`game_keys_reader.py`、`macos_window.py`、`mouse_guard.py`、`game_hud.py`、`registration.py`。

**(c) 安卓进程调用的上游函数**（白名单，测试固定）：`client_config.data_dir/debug_dir/parse_custom_param/node_action_params`、`diagnostics.save_image/FailureEvidence`（只记录，安卓先打码）、`message_log.write_message/message_scope`、`performance.action_profile/measure/count`、`file_io.write_json`、`account_state.game_day/GAME_TIMEZONE`（P4 补 `GAME_TIMEZONE`：星海路线的重置窗口、`redeem_source` 复制来的兑换码清单代码）、`navigation.models` 的常量（P4 用到的是 `MINIMAP_CENTER`、`MINIMAP_RADIUS`，`android/minimap.py`）、数据类和 `maps`/`load_route`、`navigation.vision.Locator`、`navigation.camera.camera_heading`、`navigation.geometry.segment_distance`、`navigation.frames.minimap_sample`、`navigation.matching.correlation_rates`（走路线第四十八任补：小地图定位的分数面重新算一遍、量它的形状，风险 501）、`task_control.task_time`、`runtime_threads.configure_worker_threads/cap_loaded_maafw_opencv/start_parent_exit_watchdog`（看门狗是主机级的，Mac 上直接返回，留着是为了以后的 Windows 主机；Windows 以外的主机由安卓自己的父进程看门狗接管，见 `agent/android/agent_main.py`、风险 177）、`game_view.require_game_frame/GameFrameSizeError`（安卓会话的画面尺寸检查）、`navigation.models.NavigationError/GameWindowClosed`（P2 补：这四个名字旧安卓代码经 `task_control` 间接用到，两个模块本来就在 (b) 的 18 个里）。这些函数里没有平台分支，也不碰游戏窗口。

**(d) MaaFramework 执行的东西。** 提交的只有公开清单里的八个入口（总闸保证），资源是槽新建的、只来自两个可信路径。入口节点调用 `nikki.android.*`，其余都是 `DoNothing` 的识别节点；`android_entries.json` 的每个入口节点 `next` 和 `on_error` 都为空（失败的自定义动作会走 `on_error`，空才保证就此结束）；一个静态测试检查 `resource_android/` 里所有节点的动作只有 `DoNothing` 和这八个入口的 `Custom`，自定义识别只有安卓注册的。安卓代码按名字跑的 `resource/` 节点只做识别（`run_recognition`）。给用户发消息的 `MaaNikki_Daily_Message` 在覆盖里钉死 `DirectHit`/`DoNothing`/`next: []`/`on_error: []`（旧栈的 `message_override`，搬进安卓包）。**向设备的输入只有三种接口**：点击和滑动经 `run_action_direct` 以完整参数发出；手势经 `post_touch_down/move/up`；兑换码经 `post_input_text`。三种都只在 `AndroidRuntime` 里调用、都带决策帧的截止时间（文字输入的截止时间是移植时补的，见 3.1），隔离测试检查安卓包里没有别处调用控制器的 `post_*`。

**客户端这边**：上游客户端的 Mac 专有代码只在 `ControllerConfig::MacOS` 分支里（`MacWindowController`、权限检查）；Adb 走上游原有的 Adb 分支。在 Rust 之前执行的前端步骤（前置程序、窗口预约、探索辅助）由表 1.3 第 11 行在判定目标之后才执行。主机级的 macOS 代码（`get_app_data_dir`、给 agent 的 `MAANIKKI_DATA_DIR`、鼠标保护通道的环境变量）对所有运行一样，安卓 agent 不导入 `mouse_guard`。`StartGame` 前置任务限定了 `nikki_windows`/`nikki_macos`，不会对 `nikki_android` 执行。安卓的任务**不接上游的遥测和诊断上传**（只记本地的任务统计），框架证据和截图留在本机（帧里有 UID）。

**Windows 主机**：发布之前任何 Windows 构建里都没有 `nikki_android`（只在叠加文件里），`android_run` 只在 macOS 编译，`android_target()` 在非 darwin 上恒为假，所以 Windows 上没有安卓路径（Windows 包会带上 `agent/` 整个目录，但走不进去）。Windows 主机的支持见第 7 节问题 3。

### 2.3 万一有东西漏过来

| 漏洞 | 后果 | 处理 |
| --- | --- | --- |
| 有人把电脑端任务提交到 Adb 实例（绕过前端过滤，例如 HTTP 接口） | 电脑端流水线里的原生 `Click` 节点会在模拟器上点 | 总闸按精确入口清单整批拒绝；`run_task_impl` 对 Adb 拒绝追加（Rust 测试覆盖 Tauri 命令和 HTTP 两条路） |
| 实例上预先加载了别的资源（HTTP 接口能给任意路径），重新定义了安卓入口或它的后继节点 | 安卓入口执行的不是我们的节点 | 槽每轮新建资源，只加载两个可信路径 |
| 电脑端开始准入之后、绑定之前，别的连接把实例的控制器换成 Adb（或反过来） | 电脑端 Tasker 绑到模拟器上 | 绑定那把锁里再核对（表 1.3 第 4 行），不一致就拒绝 |
| 客户端自己的环境里带着旧的 `PI_CONTROLLER`（Adb），而这次提交没注入 | 电脑端运行被分到安卓入口 | 风险 R7：安卓动作第一次执行时核对 `Controller.info` 不是 Adb 就拒绝，电脑端动作在这个进程里没注册，以自定义动作开头的电脑端入口失败，不会往错的目标发东西 |
| 安卓代码以后有人导入了 `daily.runtime` 之类 | 重新引入平台分支 | `test_android_isolation.py`：以 `PI_CONTROLLER=Adb` 起子进程，用假控制器把每个任务的主路径和失败路径各走一遍（不只是注册），之后 `sys.modules` 里的上游模块必须是 2.2(b) 的子集（`macos_window`、`navigation.controller`、`daily.runtime`、`daily.redeem_codes`、`registration`、`tall_window`、`game_hud`、`mouse_guard` 一律不许出现）；再加一条 AST 检查：`agent/android/**` 只从白名单导入白名单里的名字 |
| 上游以后改了白名单里的模块 | 同上 | 隔离测试会在模块列表变化时失败；每次同步上游时查这 18 个文件的 `git diff` |
| `ForegroundInput` 被误构造 | 上游的绑定会因为 `Controller.info` 不是 `nikki-macos`/`win32` 而抛错，什么都不发（`navigation/controller.py:195`、`:216`） | 只是最后一道保险，不依赖它 |

### 2.4 以后支持 Windows 主机还缺什么

agent 侧的分流是两个独立条件：控制器是 Adb（`controller_is_adb`），并且主机在 `SUPPORTED_HOSTS` 里（`host_supported`，现在只有 `darwin`）。加上 Windows 主机时 agent 只改这一个集合。其余要做的：

- 客户端：`android_run`、`android_input` 和表 1.3 的 Rust 钩子现在只在 macOS 编译，要放开到 Windows；App Nap 守卫换成 Windows 的「执行期间不睡眠」（`SetThreadExecutionState`）或不做；`owner.lock`、主机唯一的设备锁要在 Windows 上测文件锁的语义。
- 模拟器：MuMu、雷电、BlueStacks 的 adb 路径、端口和设备名去重，截图方式（RawWithGzip 之外是否用模拟器自带的快速截图），Maatouch 在这些模拟器上的表现，都要实测。
- 发布：`nikki_android` 进 `interface.json` 之后 Windows 用户会看到它（3.4），要和上游商量是否只在开发者模式显示。
- 验证：fork 的 Windows 工作流已经跑安卓的离线测试；设备会话要在一台 Windows 机器上重做一遍只读检查和邮件。

## 3. 旧栈借来的东西用什么代替

### 3.1 host 包和能力表

上游没有 host 抽象，也不需要为安卓加一个：安卓进程里只有安卓代码，没有共用代码会去问「当前目标有没有某能力」。

| 旧栈 | 新位置 |
| --- | --- |
| `game_backend()`、`TARGET_TYPES`、`submitted_controller_type()` | `agent/android_dispatch.py`（只给 `main.py` 用） |
| `DeviceInputState`、`take_owner_lock`、`android_user_stop`、`device_input()`、`DeviceUnreachable`、`InputUnconfirmed`；`file_io.exclusive_file_lock` | `agent/android/device.py` |
| `UnsupportedInput`、`Target` 协议 | `agent/android/target.py`（安卓自己的异常；`AndroidTarget` 原样） |
| `Capabilities` 里的安卓字段 | 不需要：安卓代码自己就是安卓的 |
| `connect_target`、`task_entry_supported`、`task_start_notice` | 不需要 |
| `Runtime` 上的安卓方法（`_dispatch_touch`、`gesture`、`_touch_key`、`leave_page`、`_fresh_device_frame`、`_recognizer_on`、`_frame_still_valid`、设备焦点三件套、`_release_touch`、`_halt_unconfirmed`）和 `_capture`、`action`、`log`、`diagnostic`、`stopped`、`check_focus`、`pause` 走安卓的那条路 | `agent/android/runtime.py` 的 `AndroidRuntime`，逻辑逐行搬，不再有「不是安卓就走原路」的分支。**两处不是逐行搬**：（1）旧 `_dispatch_touch` 点击成功后调 `self.ui.unhover()`，旧栈的 `GameUI.unhover` 在安卓上立即返回，上游的 `unhover` 会去移动窗口里的指针 → 换成明确的 `pause(.1)` 加停止检查，测试固定「菜单点击成功之后没有任何指针事件」；（2）兑换码的 `post_input_text` 补上决策帧截止时间：输入框在两张帧上确认之后，到真正下发之前要经过预留、日志、焦点、停止检查，旧代码没有时限，期间游戏可能换了弹窗 → 用点击已有的截止时间规则，下发前最后查一次，过期就放开没用上的预留、重新判断 |
| `ForegroundSession` 的安卓钩子 | `agent/android/session.py`：设备焦点丢失时暂停、提示、恢复（逻辑取自旧栈 `_wait_until` 走安卓的那条路）；停止轮询；当前会话的查找 |
| `registration.py` 的安卓部分（用户停止不算失败、UID 打码、`message_override`） | `agent/android/registration.py` |
| `message_log.redact`、`diagnostics` 里的打码、`performance.record` | 安卓包里自己打码后再调用上游的 `write_message`；`record` 放进 `AndroidRuntime`；`write_message` 的 `report` 字段改成写在文本里（上游签名没有它） |

### 3.2 数据根、资源根、设备锁

| 旧栈 | 新做法 |
| --- | --- |
| `app_paths.DATA_ROOT` | `client_config.data_dir(ROOT)`（上游已有：Mac 上是客户端给的 `MAANIKKI_DATA_DIR`，即 `~/Library/Application Support/MXU`）。**数据根以下的布局一律不变**，客户端、agent、运行器三方用同一套：停止请求和触摸预留在 `config/android-input/`，按账号的记录在 `config/android/accounts/`，奇迹之旅的关层标记等在 `config/android/`，输入日志在 `logs/android-input.jsonl`。Rust 把「停止请求消失」当作可以 `post_stop` 的信号，两边写的位置只要不一致就可能截断排队中的抬起，所以布局写成三方共用的常量并有一条跨语言的测试 |
| `app_paths.RESOURCE_ROOT`、有序资源根、`resolve_resource_image`、索引合并 | `agent/android/paths.py`：安卓代码读模板时先找 `resource_android/`，再找 `resource/`。电脑端的 `GameUI`、`ui_template`、`map_mask`、`starsea` 不再改：安卓不用它们 |
| 运行器的数据目录 `.build/android/runner-data` | 运行器启动 agent 时设 `MAANIKKI_DATA_DIR`。**按账号的领取待确认记录、防重复标记都在旧工作目录里**：新运行器第一次跑之前，把旧的 `runner-data/config/android/`（含 `accounts/`）原样复制过来，只复制记录，不复制日志、帧和 `android-input/`；格式不变（代码不变） |
| 设备锁按 ADB 地址取名 | 同一台模拟器有 `127.0.0.1:5555` 和 `emulator-5554` 两个名字（旧计划决定 8），按地址取名的锁拦不住运行器和客户端各用一个名字同时操作。**只有一台模拟器的这个阶段**改成主机上唯一的一把安卓设备锁（固定路径，和数据目录无关），运行器和客户端都要拿到它才开始；以后支持多台模拟器时再按设备身份取名 |
| 启动时的恢复边界 | 照旧，写进文档：客户端启动时只清理**自己数据目录**里的触摸标记，而且要 `owner.lock` 能拿到；运行器照旧要人用 `--clear-unconfirmed <指纹>` 确认。开发客户端（`MAANIKKI_DEV_HOME` 只改程序和资源目录，只在调试构建生效）和打包的客户端在 Mac 上用同一个 Application Support 数据目录，所以共用同一套标记 |

上游的 `data_paths.py` 管的是热更新的游戏数据和模型（`resource/data`、`resource/model`），安卓不读这些，不需要接入。

### 3.3 任务开放：PI 的 `controller` 限制代替分档

| 旧栈 | 新做法 |
| --- | --- |
| `agent/host/android/tasks.json`（试用清单、说明）、agent 准入、`get_android_task_tiers`、HTTP `/android/task-tiers`、前端的档位标记和开始前检查（9 个前端文件） | 叠加文件里八个安卓任务（邮件、奇迹之旅、每周免费礼包、兑换码、朝夕心愿、星海拾光、挖掘，加只读检查），每个 `"controller": ["nikki_android"]`，标签带「（预览）」，旧清单的说明逐条放进任务的 `description`；运行器专用的开发入口（走路探针、星海结晶路线）不放进叠加文件 |

失去的东西：

- 「试用」角标和开始时的那句提示。用标签里的「（预览）」和说明代替。**不重要**：现在所有安卓任务本来都是试用。
- 按档位拒绝。现在靠三层：添加任务面板只列兼容的任务，开始时按 `controller` 过滤，Rust 总闸按精确清单拒绝。**不影响安全**。
- 定时运行按档位过滤。上游定时运行走同一个开始路径，同样过滤、过总闸（表 1.3 第 11 行修正它取控制器的地方）。**不影响**。

### 3.4 接口定义：发布前用叠加文件

上游把 `nikki_macos` 放进了 `interface.json`，以后安卓也应该那样进去。但**现在放进去，Windows 用户立刻会看到「安卓模拟器」控制器**（上游客户端只按平台过滤 Win32/MacOS 等类型，Adb 在所有平台都显示，`client/src/services/interfaceLoader.ts:362`；开发者模式只管开发者任务，不管控制器），而且 20 个任务文件里 41 个没有 `controller` 字段的电脑端任务会在安卓控制器下显示为可用。所以：

- **发布之前**：`interface.json` 不改。`build/android/interface-overlay.json` 定义 `nikki_android`（`type: Adb`，`display_short_side: 720`，`attach_resource_path: ["./resource_android"]`，`adb.input: Maatouch`，`adb.screencap: RawWithGzip`）和八个安卓任务。`scripts/android/interface.py` 合成开发目录和打包用的接口：上游接口的 `import` **展开成一个文件**（客户端会把导入的任务追加进来，留着 `import` 就会把没限制的原任务带回来），给每个没有 `controller` 字段的上游任务补上 `["nikki_windows", "nikki_macos"]`，再加上叠加的控制器和任务。上游文件不动。运行器改为读合成的接口，不再直接读 `ROOT/tasks`。
- **给维护者用的 Mac 包**：`scripts/android/package_macos_android.sh`（新文件）：调用上游的 `package_macos.sh` 得到暂存的包，再放进合成的接口、`resource_android/` 和 Adb 需要的 `maafw/MaaAgentBinary`（Maatouch 辅助程序，上游打包只复制 dylib，旧栈的开发目录脚本是从 pip 包里取的），检查 Adb 控制单元在，然后重新临时签名、重新打 zip、重新算校验和。上游脚本不改。
- **发布或给上游提 PR 时**（要维护者和上游决定，第 7 节问题 1）：`nikki_android` 进 `interface.json`，安卓任务放进新的 `tasks/Android.json`，20 个任务文件里的电脑端任务各加一行 `controller`（上游的原生做法），`release.py` 决定 Windows 包带不带安卓文件，打包脚本带上 `resource_android/` 和 `MaaAgentBinary`。到那一步共用文件会多出约 23 个（20 个任务文件各几行 JSON，加 `interface.json`、`release.py`、`package_macos.sh`），这是发布的代价，不是本次移植的。

### 3.5 客户端生命周期

上游客户端自己的 Mac 代码是一个**控制器包装**（`macos_window_controller.rs`：把 Windows 键码翻成 Mac 的、加相对鼠标移动），挂在 `ControllerConfig::MacOS` 的创建上；它没有改开始/停止流程。所以安卓槽和它不相交：

| 旧栈的 Rust 部件 | 新栈 |
| --- | --- |
| `android_run.rs`（运行槽、令牌、收尾、`owner.lock` 等待）、`android_run/tests.rs`、`android_run/activity.rs`（App Nap 守卫）、`android_input.rs`（触摸标记、停止请求、设备锁） | **搬来，改接口**：旧栈 Mac 层的 `disconnect_agent`（带 5 秒超时）复制进 `android_run`；准入从「读安卓档位清单」改为 2.1 的精确清单；新建资源、自己拼 agent 启动参数；统计在任务真正开始时登记；设备锁改成主机唯一（3.2）；`utils.rs` 里的 `ANDROID_*` 常量和拒绝文案搬进 `android_run` |
| 各命令入口的早返回 | **需要**，挂到上游同名函数上（表 1.3 第 4–8 行），比旧栈多两处：`post_screencap_impl`、`maa_get_task_status`；判断都放在下发的那把锁里 |
| Adb 掩码覆盖（两条连接路径和 HTTP 接口） | **需要**，仍在 `connect_controller_impl` 一处 |
| 停止的握手（停止请求文件 → agent 把用户停止当作停止，不当作失败） | **需要**，全部在安卓自己的文件里，布局按 3.2 |
| App Nap | **需要**（运行期间 Mac 不因闲置睡眠，客户端进程里的 Tasker 不被节流） |
| `PI_CONTROLLER` 只来自这次提交（`env_remove`） | **不要**：P1 审查第二轮证明它会改变原生 Mac 的行为（没提交控制器的 HTTP 开始，上游的 `foreground_inputs()` 读的就是继承来的值）。继承来的 Adb 值记为风险 R7 |
| 遥测和诊断上传 | **不接**：旧槽在任务事件上同时调本地统计和遥测；上游遥测在开了诊断的构建里会在失败后收集证据、抽样上传截图包。安卓只调本地 `task_stats` |
| `utils.rs` 的分档和按连接重新准入（+500 行）、`system.rs`/`web_server.rs` 的档位接口、`run_plan_with_entries`、`task_stats.rs` 的 `discard_posted_task` | **不要** |
| 前端的停止握手 | **需要**（表 1.3 第 11–13 行），外加前置程序和定时目标的修正 |

## 4. 带过来、要改、不要的

### 4.1 安卓专有的 84 个文件

| 组 | 文件数 | 处理 |
| --- | --- | --- |
| `agent/host/android/*.py` | 19 | **搬到 `agent/android/`**。页面逻辑（`mailbox`、`monthly`、`daily`、`shop`、`redeem`、`dig`、`pages`、`actions`、`account`、`claim_records`、`check`、`gesture`、`move`、`teleport`、`minimap`、`crystal_route`、`walk_probe`、`target`）**只改导入**：`host` → `android.device`/`android.target`，`app_paths` → `android.paths`，`task_control` 的名字 → 安卓会话，`rt` 换成 `AndroidRuntime`（方法名不变）。例外只有两处：`redeem.py` 改用 `redeem_source.py`，`pages.py` 的文字输入加截止时间（3.1） |
| `agent/host/android/tasks.json` | 1 | **不要**（说明搬进叠加文件的任务说明） |
| `resource_android/` | 40 | **原样**；三个入口节点换动作名；加 `pipeline/android_entries.json`；README 改路径 |
| `scripts/android/`（探针、回放、运行器、`fresh_check`、`move_frames`、`teleport_frames`、`account_frames`、`test_probe`） | 8 | **改**：接口合成、数据目录环境变量、主机唯一的设备锁、导入路径；`replay.py`（内存守卫）原样 |
| `build/android/interface-overlay.json` | 1 | **改**：加七个游戏任务，去掉对 Mac 叠加文件的依赖 |
| `scripts/test_android_*.py` | 15 | **带来，改导入**；改动大的是 `test_android_backend`（原来测 host 包的接口）和 `test_android_overlay` |
| `scripts/fixtures/android/`（不含 UID 的小裁图） | 100 | **原样** |

### 4.2 旧栈安卓层改过的 68 个共用文件

| 组 | 文件 | 处理 |
| --- | --- | --- |
| 电脑端任务里的安卓分叉 | `daily/mailbox.py`、`daily/gameplay.py`、`action/gameplay.py`、`action/daily_tasks.py` | **不要**（安卓有自己的入口） |
| 运行时、会话、注册 | `daily/runtime.py`（+652）、`task_control.py`、`registration.py`、`navigation/controller.py` | 安卓部分**搬进安卓包**（3.1）；共用文件**不改** |
| host 包 | `host/__init__.py`（+455）、`host/macos`、`host/win32` | 安卓部分搬进 `android/device.py`；其余**不要** |
| `platform_backend` → `game_backend` 的改名 | `close_game`、`crown`、`minigame_bling`、`redeem_codes`、`starsea`、`tall_window`、`navigation/ability|engine|fishing`、`map_mask/service`、`recognition/ui_template`、`daily/ui`、`diagnostics`、`message_log`、`performance`、`app_paths` | **不要**（上游没有这个抽象；安卓进程不加载这些文件） |
| `escape()` 重构（Esc 退出改成「离开当前页面」）和 `GameUI.unhover` 的安卓短路 | `daily/ui.py`、`crown.py`、`runtime.py` 的 `chat` | **不要**（只有安卓需要，`leave_page` 在 `AndroidRuntime` 里；`unhover` 见 3.1） |
| 客户端 Rust：安卓槽 | `android_run.rs`、`android_run/tests.rs`、`android_run/activity.rs`、`android_input.rs` | **带来，改接口**（3.5） |
| 客户端 Rust：入口钩子 | `maa_agent.rs`、`maa_core.rs`、`state.rs`、`types.rs`、`mod.rs`、`lib.rs`、`screenshot_service.rs`、`Cargo.toml`、`Cargo.lock` | **重新挂到上游**（表 1.3） |
| 客户端 Rust：其余 | `utils.rs`（+500）、`system.rs`、`web_server.rs`、`task_stats.rs` | **不要** |
| 前端：停止握手 | `Toolbar.tsx`、`taskStopService.ts`、`maaService.ts` | **带来，改到上游版本上**（`Toolbar.tsx` 另加前置程序、窗口预约、定时目标三处） |
| 前端：分档 | `App.tsx`、`AddTaskPanel.tsx`（分档部分）、`MacTaskMarks.tsx`、`TaskItem.tsx`、`macTaskTiersService.ts`、`scheduleService.ts`、`appStore.ts`、`stores/types.ts`、`utils/taskTiers.ts` | **不要**；`AddTaskPanel.tsx` 另做表 1.3 第 14 行的小改 |
| 脚本 | `android_dev_home.py`、`android_interface.py` | **改**，搬到 `scripts/android/`（开发目录照旧检查 Adb 控制单元和 Maatouch 辅助程序） |
| 脚本 | `check_uid_literals.py`、`test_uid_literals.py` | **带来**（搬到 `scripts/android/`，扫描范围加上新目录） |
| 测试 | `test_resource_layers.py` | 只留「两层资源都在第一次识别前加载完、后加载的同名图片生效」那部分，改名 `test_android_resource_layers.py` |
| 测试 | `test_target_backend.py` | 由 `test_android_dispatch.py`（`main.py` 的分支：Win32/MacOS/缺失/乱码、非 darwin 主机都走电脑端）和 `test_android_isolation.py`（2.3）代替 |
| 测试 | `test_started_tasks.cjs` | 只留停止握手那部分，另加前置程序和定时目标的测试 |
| 测试和门槛 | `test_task_tiers.cjs`、`test_mac_task_tiers.cjs`、`test_host.py`、`test_window_layout.py`、`offline-test-baseline.json`、`release.py` | **不要**（属于旧栈的 Mac 层或分档；上游没有基线运行器） |
| 文档 | `docs/android-support-plan.md` | **原样带来**，开头加一段「旧栈的历史记录，路径以本文为准」和附录 B 的交接备忘；风险编号沿用，新风险从 177 起（附录 A 的 R1–R5 进去时编号） |

### 4.3 「Windows 和上游 Mac 行为不变」怎么证明

旧栈下面几层的 Windows 契约测试、离线基线运行器和 PR 工作流都不在上游。代替它们的是：

1. **范围检查**（`scripts/android/check_seam.py`，新）：与 `upstream/main` 的合并基点比，改动只能落在安卓专有路径和表 1.3 的 15 个文件里，`interface.json`、`resource/`、`tasks/`、`options/` 必须逐字节相同。每一步都跑，审查时附上输出。范围一变就是设计变了，要先告诉协调者。
2. **每个钩子的反面测试**：`main.py` 分支对非 Adb、非 darwin 的输入走原路径；Rust 的每个钩子在 Win32/MacOS 控制器、槽空闲时原样通过（放在 `android_run/tests.rs`），包括绑定锁里的再核对对「始终是 MacOS」的开始不拒绝；前端改动对非 Adb 不读不写停止计数、前置程序和窗口预约照旧执行、添加任务面板对电脑端控制器只少了安卓任务。
3. **上游自己的测试**：`scripts/test_*.py`、`test_task_restart.cjs`、`cargo test --lib`，在 `upstream/main` 和本分支上各跑一次，结果逐条相同（上游有已知失败也照记，比的是两边一致）。
4. **Windows 和 macOS 的编译和测试**：fork 里两个只属于 fork 的工作流（`.github/workflows/android-fork-windows.yml`、`android-fork-macos.yml`，只在 fork 的 PR 上触发，检出 PR 的头而不是 GitHub 合成的合并提交，和它与基分支的合并基点对照）：范围检查、UID 检查（树和 PR 的每个提交的消息、新增行、新增文件名）、第 3 条（含 `test_task_restart.cjs` 的每个具名测试，要求两边都真的跑了）、全部安卓离线测试；客户端 `cargo test --lib` 和链接出 `mxu` 可执行文件，Windows 上再做前端类型检查。不上传、不发布任何东西。这两个文件给上游提 PR 时去掉。
6. **Windows 包**：从本分支打的 Windows 包会多出 `agent/android_dispatch.py` 和 `agent/android/`（`main.py` 无条件导入前者，所以不能只排除它们）。上游只从它自己的 `main` 打包，fork 不打 Windows 包，所以这只在上游合并安卓之后才有意义，到时由 `release.py` 决定（3.4）；在那之前这些文件在 Windows 上走不进去（`android_target()` 在非 darwin 上恒为假）。记为风险 R6。
5. **审查**：每一步的 Codex 提示词都问「Windows 或原生 Mac 的行为有没有变」。

## 5. 移植顺序、验证和工作量

| 步 | 内容 | 验证 | 工作量 |
| --- | --- | --- | --- |
| P1 | **只有接缝**：`main.py` 的 4 行、`android_dispatch.py`、只注册只读检查动作的空壳 `android/agent_main.py`、`check_seam.py`、`test_android_dispatch.py`、fork 的工作流 | 上游测试两边一致；`check_seam` 只报这几处；Windows 工作流绿 | 0.5 天 |
| P2 | **安卓核心**：`device.py`（含主机唯一的设备锁和记录锁）、`target.py`、`session.py`、`runtime.py`、`registration.py`、`paths.py`、`actions.py`、`pages.py`、`gesture.py`、`account.py`（打码要用，见 2.2(b)）；对应测试；`test_android_isolation.py`；Mac 上父进程消失时 agent 的行为（风险 R4） | 离线测试；隔离测试；**逐方法对照**：`AndroidRuntime` 的每个方法和旧栈 `Runtime` 走安卓的那条路逐行对照，写进审查输入，两处有意的不同（3.1）单列 | 3 天（最大的一步：把穿插在 `Runtime` 和 `ForegroundSession` 里的安卓逻辑理出来） |
| P3 | **资源和工具**：`resource_android/`、入口节点和静态检查、叠加文件、展开导入的接口合成、开发目录、运行器、探针、回放、`fresh_check`、只读检查任务；旧运行器记录的迁移 | **离线回放对照**（见下）；运行器 `tasks` 列出八个任务、不列任何电脑端任务 | 1 天 |
| P4 | **任务**：邮件、奇迹之旅、朝夕心愿、星海拾光、每周礼包、兑换码（含 `redeem_source.py` 和文字输入截止时间）、挖掘、账号和领取记录；对应测试 | 离线测试；**导入归一后的对照**（见下）；文字输入截止时间单独审 | 1.5–2 天 |
| P5 | **客户端 Rust**：`android_input`、`android_run`（新建资源、自拼启动参数、精确清单、App Nap、不接遥测）、表 1.3 第 2–10 行 | `cargo test --lib`（含每个钩子的反面测试、HTTP 路径、绑定锁里的再核对）；上游测试两边一致；Windows 编译 | 2 天 |
| P6 | **前端和打包**：表 1.3 第 11–14 行、`package_macos_android.sh`、开发目录跑通客户端（不连设备） | 前端测试；开发客户端里 `nikki_android` 下只有八个安卓任务、没有特殊任务区，电脑端控制器下没有安卓任务；打出的包里有 `MaaAgentBinary`、`resource_android/`、展开后的接口，校验和对得上 | 1–1.5 天 |
| P7 | **设备复验**（维护者先处理掉「重复登录提醒」并登录）：会话前后只读检查；运行器依次跑 只读检查 → 邮件 → 奇迹之旅 → 朝夕心愿 → 星海拾光 → 每周免费礼包（只报告）；再经客户端 HTTP 接口跑一次邮件 | 每个任务的结果和旧栈在 3.0 上的结果同类（领取或「没有可领的」、回到大世界、所有触摸确认抬起） | 1 天（不含等账号） |
| 之后 | 走路、星海路线、兑换码和挖掘的 3.0 普查、每周礼包的已售罄卡片（旧栈交接里的待办） | 按旧计划 | 不在本次 |

合计约 10–13 个工作日，每步最多三轮审查已算在内。最不确定的是 P2：旧栈的安卓逻辑和 `ForegroundSession` 的暂停、停止轮询交织较深，理清后若发现必须改上游的 `task_control.py`，先停下告诉协调者（那会让共用文件变成 15 个）。

**页面逻辑没变怎么便宜地证明**（P3、P4）：

- **导入归一后的对照**：`scripts/android/compare_port.py` 把旧文件和新文件的导入行按改名表归一，其余部分必须逐行相同；不同的行逐条列进审查输入。页面模块预期只有导入不同，例外只有 4.1 列的两处。画面分类的顺序（「重复登录提醒」在任何弹窗 ✕ 之前认出，见附录 B 第 4 条）因此原样保留。
- **离线回放对照**：用旧栈和新分支各跑一遍 `probe.py screen --frame`，帧是旧工作目录 `.build/android/` 下已存的 3.0 帧（原地读，不复制、不入库、不交给审查），比较每张帧的分类和每个动作的触摸点，结果必须相同。走 `replay.py`：一个识别器、前台、一次一个、内存上限 3 GB、按帧数估的短超时。
- 这两条过了，设备复验验的是接线（会话、触摸、停止、记录），不是页面逻辑；所以每个任务在设备上跑一次就够。

## 6. 旧分支、旧 PR，和可以单独给上游的东西

**旧分支和 PR**：同意协调者的意见，**什么都不删、不强推**。`plan-macos-support`、`macos-phase3`、`macos-packaging`、`android-emulator`、本地的 `wip-b5b1-lifecycle` 和所有工作目录都留着；**`orange-spider` 工作目录尤其不能删**，它的 `.build/android/` 里是设备证据、3.0 帧和运行器的按账号记录（含真实 UID，只在本机），P3、P4 的回放对照和记录迁移都要读它。

另外两点建议：

- **fork 的 `main`**：现在停在 `9a6e1394`。新 PR 开之前，把 fork 的 `main` 快进到 `upstream/main`（`9a6e1394` 是它的祖先，快进推送，不是强推），新 PR 的基是它，差异里就只有安卓。
- **旧 PR**：新 PR 开出来以后，旧安卓 PR 关闭（不删），留言指向新 PR；三个 Mac PR 关闭，留言说上游已在 #21、#22 合并了自己的 Mac 支持。关闭可以随时重开；留着四个打开的草稿会让人以为它们还在推进。是否这样做交给维护者（问题 6）。

**旧 Mac 工作里可能值得单独给上游的**（只列，不做）：

- PR 测试工作流（`test-windows.yml`）：上游现在推送到 `main` 不跑任何测试。
- 离线测试基线运行器（`run_offline_tests.py` + 基线文件）：让已知失败可见，新失败可查。
- UID 字面量检查（`check_uid_literals.py`）：防止真实 UID 进仓库。
- 帧回放的内存守卫（`scripts/android/replay.py` 的做法）：上游的离线工具同样会每帧新建识别器。
- Mac 的 App Nap 守卫：上游 Mac 版在后台长时间运行时同样可能被节流。
- Mac 上「点击前在当前焦点代数的截图上确认」：上游 Mac 用 GlobalEvent 点前台窗口，焦点在两次检查之间变化时会点到别处。
- 开始时在绑定那把锁里核对控制器没被换掉：电脑端的开始和连接之间同样有这个时序（2.3 第 3 行）。

## 7. 待维护者决定的问题

1. **安卓什么时候进 `interface.json`？** 推荐：**发布前一直用叠加文件**（开发目录和我们自己打的 Mac 包），等 3.0 上的任务经客户端跑通、维护者决定给上游提 PR 时，再一次性放进 `interface.json`（加 `tasks/Android.json`，20 个任务文件里的电脑端任务各加一行 `controller`），那时 Windows 用户会看到安卓控制器，除非上游愿意加「只在开发者模式显示的控制器」。
2. **要不要给上游提 PR、何时？** 推荐：P7 之后先由维护者在上游开 issue 问作者是否接受安卓支持、接受到什么程度（预览、只 Mac 主机），再决定 PR 的形状。联系上游只能维护者做。
3. **Windows 主机（MuMu、雷电等）现在做不做？** 推荐：**这次不做**。`android_run` 只在 macOS 编译、`android_target()` 只在 darwin 上为真；Windows 主机放在设备复验之后单独一步（要在 Windows 上实测模拟器、截图方式和 adb 争用）。
4. **客户端保留安卓自己的运行槽，还是改用上游的通用开始/停止流程？** 推荐：**保留**（理由见 1.4）。
5. **维护者怎么用**：开发客户端（`MAANIKKI_DEV_HOME` + `pnpm tauri dev`）还是我们打的 Mac 包？推荐：P7 用开发客户端；之后用 `package_macos_android.sh` 打一个临时签名的包给维护者日常用。
6. **旧 PR 关不关**？推荐：新 PR 开出后关闭四个旧 PR（不删分支），留言指向新 PR 和上游 #21/#22。
7. **安卓运行要不要接上游的遥测和诊断上传？** 推荐：**不接**（帧和框架日志里有 UID；只记本地统计）。以后要接，先做打码再说。
8. **设备**：游戏 2026-12-01 起停在「重复登录提醒」下。P7 之前需要维护者处理这个提示、重新登录，并告诉我们这段时间别的设备上会不会登录这个号。
9. **照旧待定的两件**（旧计划里一直挂着）：消耗或提交类子步骤的清单；是否清理 fork 推送历史里旧账号的 UID。新分支从 `upstream/main` 起，不含旧栈的提交历史；P1–P6 入库前都跑 UID 字面量检查。

## 附录 A：Codex 审查（一轮，2026-12-04）和记下的风险

审查输入只有本文和两棵树的已跟踪文件（不读 `.build/`、日志、帧）。15 条，按规则归类后的处理：

| # | 发现 | 归类 | 处理 |
| --- | --- | --- | --- |
| 1 | 开头判定和绑定之间控制器可能被换掉；HTTP `/tasks/run` 独立追加；停止了的 Adb 控制器 | 立即修 | 表 1.3 第 4、5 行在下发的锁里再核对；2.1 停止了就要求重新连接 |
| 2 | 实例上的资源可能被预先加载成别的；HTTP 能给 agent 的 `cwd`、可执行文件和参数 | 立即修 | 槽新建资源、只加载两个可信路径、不注册 MXU 动作、覆盖 `{}`；agent 启动参数由槽自己拼（2.1） |
| 3 | 入口前缀会放进识别节点；失败的自定义动作走 `on_error`；三个旧入口节点调电脑端的 `nikki.gameplay`；公开任务是 8 个不是 9 个 | 立即修 | 精确清单、`on_error` 为空、静态检查节点、入口换动作名、`selected_task_id` 检查；数目改为 8 |
| 4 | 前端在开始请求之前就执行前置程序、停掉原生探索辅助；定时运行有两处取当前标签页的控制器 | 立即修 | 表 1.3 第 11 行 |
| 5 | 添加任务面板把不兼容任务显示为灰色、特殊任务不看控制器；合成接口留着 `import` 会带回原任务；运行器直接读 `ROOT/tasks` | 立即修 | 表 1.3 第 14 行；3.4 展开导入、运行器读合成接口 |
| 6 | `PI_CONTROLLER` 可能缺失或从客户端环境继承；Windows 包带着整个 `agent/` | 立即修 | `android_target()` 要求 darwin（`env_remove` 试过，P1 第二轮证明它改变原生 Mac 的行为，撤回，记为 R7）；安卓动作核对 `Controller.info`（2.1、2.3） |
| 7 | 原生开始在等 agent 时 `running()` 还是假，安卓槽的收尾不算运行中；连接面板销毁失败仍提交新选择 | 立即修（Codex） / **记录**（我） | `reset_state` 检查把槽的收尾算进去（表 1.3 第 4 行）。剩下的窗口要两个实例在约一秒内先后开始才碰得到，后果是两个目标各跑各的、不会往错的目标发东西；面板的问题之后开始会被总闸拒绝。记为 R2、R3 |
| 8 | 逐行搬会把点击后的 `unhover()` 带过来 | 立即修 | 3.1 |
| 9 | 兑换码的文字输入没有截止时间 | 立即修 | 3.1；P4 单独审 |
| 10 | 停止标记的布局不一致；记录迁移漏了 `accounts/` 和关层标记；设备锁按地址取名 | 立即修 | 3.2 布局不变、三方共用、迁移整个 `config/android/`、主机唯一的设备锁 |
| 11 | 白名单漏了兑换码的上游模块、导航函数、`active_session`、上游没有的 `exclusive_file_lock` | 记录 | 2.2(b)(c) 已改；隔离测试改为把每个任务的路径走一遍 |
| 12 | 一次性截图和任务状态两条路 | 记录 | 表 1.3 第 5 行加 `post_screencap_impl`、`maa_get_task_status`；第 8 行判断移到下发前 |
| 13 | 接旧回调会把安卓带进上游的遥测和诊断上传；`discard_posted_task`、`run_plan_with_entries` 可以不要 | 记录 | 不接遥测（问题 7）；两处去掉，共用文件少一个 |
| 14 | 打包要 `MaaAgentBinary`；上游脚本先打 zip 和校验和；`MAANIKKI_DEV_HOME` 只在调试构建 | 记录 | 3.4 的包装脚本重新打 zip、算校验和；3.2 写明数据目录 |
| 15 | 分支位置写错（在 `AgentServer` 导入之后）；Mac 上没有父进程看门狗 | 记录 | 分支移到最前面（表 1.3 第 1 行、2.2(a)）；R4 |

记下的风险（进计划文档时从 177 起编号）：

- **R1**：上游以后改了白名单里的 18 个模块。前提：上游改动；发现手段：隔离测试和同步时的 diff。
- **R2**：一个实例的原生开始绑定了 Tasker、在等 agent（`running()` 还是假）时，另一个实例开始安卓运行，两个都会跑。前提：两个实例在约一秒内先后按开始。后果：原生的跑在 Mac 游戏上、安卓的跑在模拟器上，不会往错的目标发东西。
- **R3**：连接面板在销毁失败（安卓运行中被拒绝）后仍显示新选的控制器。前提：安卓运行中切换控制器。后果：界面和后端不一致；之后按开始会被总闸拒绝或按后端的 Adb 走安卓路径，不会把电脑端任务发到模拟器。
- **R4**：Mac 上客户端异常退出时，上游的父进程看门狗不工作，安卓 agent 要等 AgentServer 的连接断开才退出。前提：客户端崩溃或被强杀。后果待 P2 实测；触点都是有时限的原子手势，按住的时间有上限。
- **R7**：客户端进程自己的环境里带着类型为 Adb 的 `PI_CONTROLLER`，而某次电脑端开始没有提交控制器（HTTP 接口可以不带 `pi_envs`）。前提：有人在导出了这个变量的终端里启动客户端。后果：这次运行的 agent 走安卓入口，电脑端任务在第一个自定义动作就失败，什么都不发。不修：去掉继承值会改变原生 Mac 的行为（P1 第二轮审查第 1 条）。
- **R8**：对照工具用 Node 的 JUnit 报告：一个带子测试的父测试自己的结果、TODO 和 SKIP 的区别都看不到（P1 窄审第 2 条）。前提：上游的 `.cjs` 测试加了嵌套测试或 `test.todo`（现在都没有）。后果：这两种变化在对照里看不出来。
- **R6**：从本分支打的 Windows 包会带上不会被执行的安卓文件（P1 审查第 3 条）。前提：有人从本分支打 Windows 包。后果：包的文件清单变了，行为不变。
- **R5**：开发客户端和打包的客户端共用同一个 Application Support 数据目录和同一套触摸标记。前提：两个客户端同时开着。后果：恢复边界只在 `owner.lock` 能拿到时清理，第二个客户端的开始会因为 `owner.lock` 或主机唯一的设备锁被拒绝。

## 附录 B：旧分支没写进计划文档的交接备忘（2026-12-04 协调者转来）

第十一任已停止，下面几条不在 `docs/android-support-plan.md` 里，移植时随计划文档一起带到新分支的交接里：

1. 没有第十一任的交接条目；它的内容在风险 175、176 和「设备上的注意事项」里新加的那条（重复登录提醒）。
2. 商城两次滑动的 2.2 秒时限是按设备会话 3e 的数字估的（平均 1.3–1.4 秒，最长 1.55–1.65 秒），**没有在设备上测过**。
3. 兑换码、挖掘普查用的探针 `pagetap` 目标只在提交 `976686c1` 和简报 `.build/android/account2/s4-brief.md` 里。
4. 在真实的「重复登录提醒」帧上，通用的弹窗关闭标记匹配到它的 ✕，位置 [929,177,36,36]，和「兑换奖励」弹窗的 ✕ 是同一个地方；本机没有游戏「退出游戏」确认框的帧，这个守卫只用模拟的识别结果测过。
5. zsh 里 `for i in $ids` 不按空白拆分；CI 的运行 id 要逐个写出来。
6. `origin/android-emulator` 是 `5fee6e53`，工作区干净，没有未推送的提交。

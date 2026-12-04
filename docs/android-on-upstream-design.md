# 安卓模拟器支持：在上游 main 上重建的设计

状态：**设计，待批准**（2026-12-04，第十二任主开发）。分支 `android-on-upstream`，起点 `upstream/main` = `a2c5762f`（v0.9.44）。本文只定方向，没有移植任何代码。

知识来源：`android-emulator` 分支（`5fee6e53`）的 `docs/android-support-plan.md`（交接、已定原则、风险 1–176）。下文说的「旧栈」指 `plan-macos-support` → `macos-phase3` → `macos-packaging` → `android-emulator`。

## 结论摘要

- **形状**：安卓是一个自成一体的子系统。agent 侧在 `agent/main.py` 里按 `PI_CONTROLLER` 把整个进程交给安卓自己的入口，安卓进程**不加载任何电脑端的动作模块**，有自己的运行时、会话和动作注册；任务用安卓自己的入口（`MaaNikki_Android_*`，节点在 `resource_android/`），不再从电脑端的任务代码里分叉。客户端保留安卓自己的运行槽（`android_run.rs`），在上游的命令入口处挂早返回。
- **共用文件：14 个被修改**（agent 1 个，Rust 10 个含生成的 `Cargo.lock`，前端 3 个），另有 **1 个新文件在电脑端进程里也会执行**（`agent/android_dispatch.py`，4 行判断）。旧栈的安卓层改了 68 个共用文件（+7.7k 行）；这次预计共用文件里新增约 200 行，几乎全部是 `cfg(target_os = "macos")` 下、以「是 Adb / 安卓槽在忙」为条件的入口分支。
- **`interface.json`、`resource/`、`tasks/`、`options/` 一个字节都不改**。发布之前安卓控制器和任务只在叠加文件里，由开发目录脚本和我们自己的 Mac 打包包装脚本合成。
- **工作量**：移植 6 步加设备复验，约 9–12 个工作日（含每步 Codex 审查），见第 5 节。

## 1. 形状

### 1.1 决定

同意协调者的起点，并往前推一步：**不只是「安卓任务在电脑端逻辑之前分叉」，而是安卓运行的 agent 进程从一开始就不进入电脑端代码。**

依据（代码里查到的）：

| 事实 | 位置 | 对设计的影响 |
| --- | --- | --- |
| 上游的 `agent_action` 包装器每个自定义动作都进 `task_session`，会话的 `ensure_adapter()` 构造 `ForegroundInput`，它在 darwin 上绑定 macOS 窗口、在别处绑定 Win32 窗口 | `agent/registration.py:60`、`agent/task_control.py:251`、`agent/navigation/controller.py:176` | 安卓若沿用这个包装器和 `Runtime`，就得在会话、输入、截图里到处加分支（旧栈 `runtime.py` +652 行、`task_control.py` +47 行就是这么来的）。自己的包装器和运行时可以完全绕开 |
| 上游 `runtime.py` 在我们上次同步后又改了 382 行 | `git diff db526932 upstream/main` | 把安卓的触摸逻辑继续写在 `Runtime` 里，每次同步都会冲突 |
| 安卓模块对运行时的用法很窄：`stopped`、`log`、`pause`、`diagnostic`、`action`、`capture`、`gesture` 和旧栈加在 `Runtime` 上的十来个安卓私有方法 | `agent/host/android/*.py` 的调用统计 | 一个独立的 `AndroidRuntime` 就能装下，不需要继承 `Runtime` |
| 安卓的八个任务现在借用电脑端的入口（`MaaNikki_Mailbox` 等），在 `mailbox.py`、`gameplay.py`、`daily_tasks.py`、`action/gameplay.py` 里分叉 | 旧栈这四个文件 | 改成安卓自己的入口后，这四处分叉全部删掉 |
| `resource_android/` 的流水线节点里没有动作，只有识别节点（`DoNothing`）和三个调用自定义动作的入口节点；和 `resource/` 没有同名节点或图片 | `resource_android/pipeline/*.json` | 加载 `resource_android` 不改变任何电脑端节点；新入口节点放在这里即可 |
| 上游客户端原生支持任务的 `controller` 限制：添加任务面板、任务项、开始时的过滤都按它判断（`StartGame.json` 已经在用） | `client/src/stores/helpers.ts:347`、`Toolbar.tsx:428` | 旧栈的任务分档界面可以整个不要 |
| 客户端为每次运行注入 `PI_CONTROLLER`（选中的控制器定义的 JSON） | `client/src/utils/piEnv.ts:91` | agent 进程启动时就能确定目标 |

### 1.2 改后的结构

```
agent/main.py                    +4 行：PI_CONTROLLER 的 type 是 Adb → android.agent_main.main()，然后退出
agent/android_dispatch.py        新：android_target()，只读 PI_CONTROLLER，不看客户端保存的配置
agent/android/                   新包（由 agent/host/android/ 改名搬来）
  agent_main.py                  安卓进程的入口：线程上限、日志目录、父进程看门狗、AgentServer，只注册安卓动作
  registration.py                安卓自己的动作包装器（耗时统计、消息作用域、停止、证据、给用户的失败信息、UID 打码）
  runtime.py                     AndroidRuntime：截图（设备焦点、触摸快照、焦点纪元）、触摸下发、手势、日志
  session.py                     安卓会话：设备焦点丢失时暂停和恢复、停止轮询、证据
  device.py                      DeviceInputState、owner.lock、触摸标记、停止请求（原 host/__init__.py 的安卓部分）
  paths.py                       数据根 = client_config.data_dir()；资源根 = resource_android → resource
  target.py actions.py pages.py gesture.py account.py claim_records.py
  mailbox.py monthly.py daily.py shop.py redeem.py dig.py check.py
  move.py teleport.py minimap.py crystal_route.py walk_probe.py
resource_android/                原样搬来，加一个 pipeline/android_entries.json（MaaNikki_Android_* 入口节点）
build/android/interface-overlay.json   nikki_android 控制器 + 九个安卓任务（八个任务加只读检查）
scripts/android/                 运行器、探针、回放、开发目录、叠加合成、打包包装、隔离检查
client/src-tauri/src/commands/android_run.rs, android_run/, android_input.rs   原样搬来再改接口
```

### 1.3 需要修改的共用文件（14 个）

| # | 文件 | 改动 | 规模 | 为什么躲不开 |
| --- | --- | --- | --- | --- |
| 1 | `agent/main.py` | 在 `from action import ...` 之前：`if android_target(): main_android(); raise SystemExit` | +4 行 | 客户端只启动 interface 里唯一的 agent（`agent/main.py`）；动作集合只能在这里、在加载电脑端模块之前选定 |
| 2 | `client/src-tauri/src/commands/mod.rs` | 声明 `android_input`、`android_run` 模块 | +3 行 | Rust 模块必须登记 |
| 3 | `client/src-tauri/src/commands/types.rs` | `MaaState` 加安卓运行槽字段（`cfg(macos)`） | +3 行 | 槽要挂在 Tauri 管理的全局状态上 |
| 4 | `client/src-tauri/src/commands/maa_agent.rs` | `start_tasks_impl` 开头：实例控制器是 Adb 就转 `android_run::start`；`reset_state` 的「同时只跑一组」检查把安卓槽算作运行中；`stop_agent_impl` 开头 `stop_if_busy`；`start_single_agent`、`emit_agent_output` 改成 `pub(super)` | 约 +20 行 | 所有开始路径（界面、定时、HTTP 接口）都经过 `start_tasks_impl`，这是唯一的总闸；安卓槽复用上游的 agent 启动函数，不复制一份 |
| 5 | `client/src-tauri/src/commands/maa_core.rs` | 入口分支：`connect_controller_impl`（运行中拒绝；Adb 的输入固定 Maatouch、截图固定 RawWithGzip，覆盖设备发现的掩码）、`stop_task_impl`、`disconnect_controller_impl`、`destroy_instance_impl`、`load_resource_impl`、`maa_destroy_resource`、`run_task_impl`（Adb 拒绝追加）、`override_pipeline_impl`、`post_click_impl`（Adb 一律拒绝）、`maa_is_running` | 约 +45 行，10 处 | 这些命令会动实例的控制器或 Tasker，而安卓这一轮的 Tasker 和 agent 在槽里、不在实例上；运行中必须拒绝（旧栈 B5b-1 的教训） |
| 6 | `client/src-tauri/src/commands/state.rs` | `get_all_states_impl` 和单实例快照：槽里在跑的实例报告「运行中」 | 约 +12 行 | 界面的运行状态来自这里 |
| 7 | `client/src-tauri/src/commands/task_stats.rs` | `discard_posted_task`：提交了但没开始的任务只注销 | +6 行 | `ACTIVE_TASKS` 是这个文件的私有静态量 |
| 8 | `client/src-tauri/src/lib.rs` | 启动时清理触摸标记（恢复边界）；窗口销毁和托盘退出时 `kill_on_exit` | 约 +10 行 | 生命周期事件只在这里 |
| 9 | `client/src-tauri/src/screenshot_service.rs` | 安卓运行期间不往这个实例发截图 | +4 行 | agent 可能正按着触点；截图服务直接用实例的控制器 |
| 10 | `client/src-tauri/Cargo.toml` | `objc2`、`objc2-foundation`（`cfg(macos)`，App Nap 守卫） | +5 行 | 已是 tauri/wry 的传递依赖，只是显式声明 |
| 11 | `client/src-tauri/Cargo.lock` | 生成 | +2 行 | 随 10 |
| 12 | `client/src/components/Toolbar.tsx` | Adb 的开始：请求发出前、后端返回后各核对一次是否按过停止 | 约 +25 行 | 「开始后马上停止」是一个人就会碰到的路径；后端的槽在开始请求到达前还不存在，只有前端知道停止发生在开始之前 |
| 13 | `client/src/services/taskStopService.ts` | 每实例的停止计数；Adb 的「新的一次」停止 | 约 +50 行 | 同上 |
| 14 | `client/src/services/maaService.ts` | `startTasks` 的 `beforeSubmit` 回调 | +3 行 | 同上 |

另有 **`agent/android_dispatch.py`**（新文件，约 20 行）：电脑端每次启动 agent 都会执行它的判断。

所有 Rust 改动都在 `#[cfg(target_os = "macos")]` 下，Windows 的二进制不编译它们；macOS 上它们只在「实例的控制器是 Adb」或「安卓槽在忙」时生效，而安卓槽只能由 Adb 的开始占用。前端三处只在 `controller.type === 'Adb'` 时生效。

**不改的**：`interface.json`、`resource/`、`tasks/`、`options/`、`agent/` 下除 `main.py` 以外的所有上游文件、`scripts/release.py`、`scripts/package_macos.sh`、`.github/` 下上游的工作流。

### 1.4 考虑过但不采用的

| 方案 | 不采用的原因 |
| --- | --- |
| 客户端安卓槽把 agent 的启动参数换成 `./agent/android_main.py`，`main.py` 一行不改（共用文件 13 个） | 路由藏在客户端里，读 `interface.json` 的人看不出来；运行器和别的客户端会绕过它。`main.py` 的 4 行更直白，也能单独测试 |
| 安卓用上游现成的开始/停止流程，不要安卓槽（共用文件约 8 个） | 旧栈 B5b-1 审了 5 轮：运行中重连丢掉 Tasker、换控制器后旧回调结束新一轮、停止后 agent 还没退出下一轮就开始、`owner.lock` 还被旧进程拿着——这些都是 MXU 通用流程里的时序，在安卓上的后果是触摸没确认抬起。槽已经实现、审过、在 2.11 上经 HTTP 接口验收过 |
| 安卓任务继续借用电脑端入口，在 agent 里按清单拒绝 | 需要保留 `task_entry_supported` 一类的分档机制和界面（旧栈 `utils.rs` +500 行、前端 9 个文件），而且电脑端任务的选项会显示在安卓任务上 |

## 2. 目标的选择和「走不到电脑端路径」的证明

### 2.1 在哪里决定

| 位置 | 依据 | 结果 |
| --- | --- | --- |
| 前端 | 实例选中的控制器（`nikki_android`，`type: Adb`）；任务的 `controller` 限制 | 添加任务面板和开始时只给安卓任务；电脑端任务在合成的接口里被限制为 `nikki_windows`/`nikki_macos`（见 3.4），开始时被过滤掉 |
| 客户端 Rust（总闸） | `start_tasks_impl` 开头：实例的 `controller_config` 是 `Adb` | 交给 `android_run::start`。它只接受：整批、非空、每个入口都以 `MaaNikki_Android_` 开头、条目不重复、正好一个 agent、`PI_CONTROLLER` 的 `name` 是 `nikki_android` 且 `type` 是 `Adb`、槽空闲、`owner.lock` 能马上拿到。任何一条不满足就整批拒绝，不提交任何任务。`run_task_impl` 对 Adb 拒绝追加 |
| agent 进程启动 | `agent/main.py` → `android_dispatch.android_target()`：`PI_CONTROLLER` 能解析且 `type == "Adb"` | 进程交给 `android.agent_main`，只注册 `nikki.android.*` 动作；否则走上游原来的路径，一行不变。`PI_CONTROLLER` 缺失或不能解析时按电脑端处理（不读客户端保存的配置，避免工具或旧客户端误入安卓路径）；这时安卓入口节点的自定义动作在这个进程里没有注册，MaaFramework 在第一个节点就失败，什么都不发 |

### 2.2 证明：安卓运行走不到上游的 darwin / `.mac` / Win32 路径

一次安卓运行在 agent 里执行的代码只有四类，逐类列举：

**(a) agent 进程的启动代码。** 安卓分支在 `main.py` 第一条 `from action import ...` 之前。此前执行的只有 `sys.path`、`MAAFW_BINARY_PATH` 和 `runtime_threads.configure_worker_threads(2)`（主机级：Windows 上设置 OpenCV 线程，别处直接返回）。上游 `main()` 里的 `adopt_session_16_9_handoff`、`restore_session_16_9_windows`、`close_all_huds` 在安卓进程里**不执行**（安卓入口自己做线程上限、日志目录、父进程看门狗和 AgentServer 的启动与关闭）。

**(b) 安卓进程加载的上游模块。** `agent/android/` 只允许导入下面这些上游模块；按模块顶层的导入算出的闭包共 18 个：

`account_state`、`client_config`、`diagnostics`、`file_io`、`game_view`、`message_log`、`navigation`（空的 `__init__`）、`navigation.camera`、`navigation.frames`、`navigation.geometry`、`navigation.heading`、`navigation.matching`、`navigation.models`、`navigation.vision`、`performance`、`runtime_threads`、`task_control`（`navigation.vision` 顶层导入它的 `task_time`）、`vision`。

这 18 个模块的顶层没有任何 darwin 或 Win32 分支（逐个用 AST 查过，只有 `runtime_threads` 顶层 `import ctypes`）。它们函数里的平台判断只有：`task_control.ForegroundSession.ensure_hud`（`sys.platform != "win32"`，只经 `task_session` 到达，安卓不进入 `task_session`）、`file_io` 和 `account_state` 的 `os.name`（主机的文件替换和加锁，按主机走是对的）、`runtime_threads` 的看门狗（主机进程，按主机走是对的）。

**上游所有平台分支（`sys.platform`、`ForegroundInput.mac`、对 `macos_window` 的引用）所在的文件，安卓进程一个都不加载**：`action/*`（含 `close_game.py`）、`daily/*`（含 `exploration`、`minigame_bling`、`redeem_codes`、`route_studio`、`starsea`、`ui`、`runtime`）、`collection/*`、`wardrobe/*`、`map_mask/*`、`navigation/controller.py`（`ForegroundInput.mac`）、`navigation/session.py`、`navigation/gingerbread_companion.py`、`overlay_style.py`、`start_game*.py`、`game_close*.py`、`tall_window.py`、`game_keys_reader.py`、`macos_window.py`、`mouse_guard.py`、`game_hud.py`、`registration.py`。

**(c) 安卓进程调用的上游函数**（白名单，测试固定）：`client_config.data_dir/debug_dir/parse_custom_param`、`diagnostics.save_image/FailureEvidence`（只记录，不截图）、`message_log.write_message/message_scope`、`performance.action_profile/measure/count`、`file_io.write_json/exclusive_file_lock`、`account_state.game_day`、`navigation.models` 的常量和数据类、`navigation.vision.Locator`（小地图定位，纯图像）、`navigation.geometry.segment_distance`、`task_control.task_time`、`runtime_threads.configure_worker_threads/start_parent_exit_watchdog/cap_loaded_maafw_opencv`。这些函数里没有平台分支，也不碰游戏窗口。

**(d) MaaFramework 执行的流水线节点。** 提交的只有 `MaaNikki_Android_*` 入口（总闸保证）。它们的节点在 `resource_android/`：入口节点调用 `nikki.android.*`，其余都是 `DoNothing` 的识别节点；安卓代码按名字跑的 `resource/` 节点只做识别（`run_recognition`），不执行动作。给用户发消息的 `MaaNikki_Daily_Message` 在覆盖里钉死 `DirectHit`/`DoNothing`/空 `next`（沿用旧栈的 `message_override`，搬进安卓包）。所有触摸都经 `run_action_direct` 以完整参数发出，不经过任何流水线节点。

**客户端这边**：上游客户端的 Mac 专有代码只在 `ControllerConfig::MacOS` 分支里（`MacWindowController`、权限检查）；Adb 走上游原有的 Adb 分支。主机级的 macOS 代码（`get_app_data_dir`、给 agent 的 `MAANIKKI_DATA_DIR`、鼠标保护通道的环境变量）对所有运行一样，安卓 agent 不导入 `mouse_guard`，数据目录本来就该按主机。`StartGame` 前置任务限定了 `nikki_windows`/`nikki_macos`，不会对 `nikki_android` 执行。

**Windows 主机**：发布之前任何 Windows 构建里都没有 `nikki_android`（只在叠加文件里），`android_run` 只在 macOS 编译，所以 Windows 上没有安卓路径。Windows 主机的支持见第 7 节问题 3。

### 2.3 万一有东西漏过来

| 漏洞 | 后果 | 处理 |
| --- | --- | --- |
| 有人把电脑端任务提交到 Adb 实例（绕过前端过滤） | 电脑端流水线里的原生 `Click` 节点会在模拟器上点 | 总闸按入口前缀整批拒绝（Rust 测试固定，含 HTTP 接口路径）；而且安卓进程里没有电脑端的自定义动作，以自定义动作开头的电脑端入口在第一个节点失败 |
| 安卓代码以后有人导入了 `daily.runtime` 之类 | 重新引入平台分支 | `test_android_isolation.py`：以 `PI_CONTROLLER=Adb` 起子进程，加载安卓入口并注册动作后，`sys.modules` 里的上游模块必须是 2.2(b) 的子集（`macos_window`、`navigation.controller`、`daily.runtime`、`registration`、`tall_window`、`game_hud`、`mouse_guard` 一律不许出现）；另有一条 AST 检查：`agent/android/**` 只从白名单导入白名单里的名字 |
| 上游以后改了白名单里的模块，引入平台分支 | 同上 | 隔离测试会在模块列表变化时失败；每次同步上游时查 `git diff` 里这 18 个文件 |
| `ForegroundInput` 被误构造 | 上游的绑定会因为 `Controller.info` 不是 `nikki-macos`/`win32` 而抛错，什么都不发（`navigation/controller.py:195`、`:216`） | 只是最后一道保险，不依赖它 |

## 3. 旧栈借来的东西用什么代替

### 3.1 host 包和能力表

上游没有 host 抽象，也不需要为安卓加一个：安卓进程里只有安卓代码，没有共用代码会去问「当前目标有没有某能力」。

| 旧栈 | 新位置 |
| --- | --- |
| `game_backend()`、`TARGET_TYPES`、`submitted_controller_type()` | `agent/android_dispatch.py`（只给 `main.py` 用） |
| `DeviceInputState`、`take_owner_lock`、`android_user_stop`、`device_input()`、`DeviceUnreachable`、`InputUnconfirmed` | `agent/android/device.py` |
| `UnsupportedInput`、`Target` 协议 | `agent/android/target.py`（安卓自己的异常；`AndroidTarget` 原样） |
| `Capabilities` 里的安卓字段（`touch_actions_only`、`capture_needs_device_focus` 等） | 不需要：安卓代码自己就是安卓的 |
| `connect_target`、`task_entry_supported`、`task_start_notice` | 不需要 |
| `Runtime` 上的安卓方法（`_dispatch_touch`、`gesture`、`_touch_key`、`leave_page`、`_fresh_device_frame`、`_recognizer_on`、`_frame_still_valid`、设备焦点三件套、`_release_touch`、`_halt_unconfirmed`）和 `_capture`、`action`、`log`、`diagnostic`、`stopped` 的安卓分支 | `agent/android/runtime.py` 的 `AndroidRuntime`，逻辑逐行搬，不再有「不是安卓就走原路」的分支 |
| `ForegroundSession` 的安卓钩子（`input_unconfirmed`、`_wait_until` 里的停止检查、启动时不发 Alt） | `agent/android/session.py`：设备焦点丢失时暂停、提示、恢复，逻辑取自旧栈 `_wait_until` 走安卓的那条路 |
| `registration.py` 的安卓部分（用户停止不算失败、UID 打码、`message_override`） | `agent/android/registration.py` |
| `message_log.redact`、`diagnostics` 里的打码、`performance.record` | 安卓包里自己打码后再调用上游的 `write_message`；`record` 放进 `AndroidRuntime`；`write_message` 的 `report` 字段改成写在文本里（上游签名没有它） |

### 3.2 数据根和资源根

| 旧栈 | 新做法 |
| --- | --- |
| `app_paths.DATA_ROOT` | `client_config.data_dir(ROOT)`（上游已有：Mac 上是客户端给的 `MAANIKKI_DATA_DIR`，即 `~/Library/Application Support/MXU`；Windows 上是程序目录）。安卓的文件都在它下面的 `android/`：`owner.lock`、`touch.json`、停止请求、`logs/android-input.jsonl`、按账号的领取待确认记录 |
| `app_paths.RESOURCE_ROOT`、有序资源根、`resolve_resource_image`、索引合并 | `agent/android/paths.py`：安卓代码读模板时先找 `resource_android/`，再找 `resource/`。电脑端的 `GameUI`、`ui_template`、`map_mask`、`starsea` 不再改：安卓不用它们 |
| 运行器的数据目录 `.build/android/runner-data` | 运行器启动 agent 时设 `MAANIKKI_DATA_DIR`。**按账号的领取待确认记录、防重复标记在旧工作目录里**：新运行器第一次跑之前，把旧的 `runner-data/android/` 复制过来（只复制记录，不复制日志和帧），格式不变（代码不变） |

上游的 `data_paths.py` 管的是热更新的游戏数据和模型（`resource/data`、`resource/model`），安卓不读这些，不需要接入。

### 3.3 任务开放：PI 的 `controller` 限制代替分档

| 旧栈 | 新做法 |
| --- | --- |
| `agent/host/android/tasks.json`（试用清单、说明）、agent 准入、`get_android_task_tiers`、HTTP `/android/task-tiers`、前端的档位标记和开始前检查（9 个前端文件） | 叠加文件里九个安卓任务，每个 `"controller": ["nikki_android"]`，标签带「（预览）」，旧清单的说明逐条放进任务的 `description`；只给运行器用的开发任务（走路探针、星海结晶路线）不放进叠加文件，运行器另外开（照旧要求运行器打开开关） |

失去的东西：

- 「试用」角标和开始时的那句提示。用标签里的「（预览）」和说明代替。**不重要**：现在所有安卓任务本来都是试用。
- 按档位拒绝。现在靠两层：前端按 `controller` 过滤，Rust 总闸按入口前缀拒绝。**不影响安全**。
- 定时运行按档位过滤。上游定时运行走同一个开始路径，同样按 `controller` 过滤、过总闸。**不影响**。

### 3.4 接口定义：发布前用叠加文件

上游把 `nikki_macos` 放进了 `interface.json`，以后安卓也应该那样进去。但**现在放进去，Windows 用户立刻会看到「安卓模拟器」控制器**（上游客户端只按平台过滤 Win32/MacOS 等类型，Adb 在所有平台都显示，`client/src/services/interfaceLoader.ts:362`），而且 20 个任务文件里 41 个没有 `controller` 字段的电脑端任务会在安卓控制器下显示为可用。所以：

- **发布之前**：`interface.json` 不改。`build/android/interface-overlay.json` 定义 `nikki_android`（`type: Adb`，`display_short_side: 720`，`attach_resource_path: ["./resource_android"]`，`adb.input: Maatouch`，`adb.screencap: RawWithGzip`）和九个安卓任务。`scripts/android/interface.py` 合成开发目录和打包用的接口：上游接口 + 叠加的控制器和任务 + **给每个没有 `controller` 字段的上游任务补上 `["nikki_windows", "nikki_macos"]`**（只在合成的副本里，上游文件不动）。上游客户端已经支持 `MAANIKKI_DEV_HOME`（`utils.rs:329`）和 Mac 上 `python.exe` → `python/bin/python3`（`maa_agent.rs:333`），所以开发目录不再需要旧栈的 Mac 叠加文件。
- **给维护者用的 Mac 包**：`scripts/android/package_macos_android.sh`（新文件）调用上游的 `package_macos.sh`，再把 `resource_android/` 和合成的接口放进包里、重新做临时签名。上游脚本不改。
- **发布或给上游提 PR 时**（要维护者和上游决定，第 7 节问题 1）：`nikki_android` 进 `interface.json`，安卓任务放进新的 `tasks/Android.json`，20 个任务文件里的 41 个电脑端任务各加一行 `controller`（上游的原生做法），`release.py` 决定 Windows 包带不带安卓文件。到那一步共用文件会多出约 22 个（20 个任务文件各几行 JSON，加 `interface.json` 和 `release.py`），这是发布的代价，不是本次移植的。

### 3.5 客户端生命周期

上游客户端自己的 Mac 代码是一个**控制器包装**（`macos_window_controller.rs`：把 Windows 键码翻成 Mac 的、加相对鼠标移动），挂在 `ControllerConfig::MacOS` 的创建上；它没有改开始/停止流程。所以安卓槽和它不相交：

| 旧栈的 Rust 部件 | 新栈 |
| --- | --- |
| `android_run.rs`（运行槽、令牌、收尾、`owner.lock` 等待）、`android_run/tests.rs`、`android_run/activity.rs`（App Nap 守卫）、`android_input.rs`（触摸标记、停止请求、设备锁） | **搬来，改接口**：旧栈 Mac 层的 `disconnect_agent`（带 5 秒超时）和 `run_plan_with_entries` 复制进 `android_run`；准入从「读安卓档位清单」改为入口前缀规则；`utils.rs` 里的 `ANDROID_*` 常量和拒绝文案搬进 `android_run` |
| 各命令入口的早返回 | **需要**，挂到上游同名函数上（表 1.3 第 4–9 行）。上游这几个函数在我们上次同步后只改了几十行，位置不变 |
| Adb 掩码覆盖（两条连接路径和 HTTP 接口） | **需要**，仍在 `connect_controller_impl` 一处 |
| 停止的握手（停止请求文件 → agent 把用户停止当作停止，不当作失败） | **需要**，全部在安卓自己的文件里（Rust 写，安卓 agent 读） |
| App Nap | **需要**（运行期间 Mac 不因闲置睡眠，客户端进程里的 Tasker 不被节流） |
| `PI_CONTROLLER` 只来自这次提交（`env_remove`） | **不要**：上游每次运行都注入 `PI_CONTROLLER`；前置任务对安卓不执行。记一条风险 |
| `utils.rs` 的分档和按连接重新准入（+500 行）、`system.rs`/`web_server.rs` 的档位接口 | **不要** |
| 前端的停止握手 | **需要**（表 1.3 第 12–14 行） |

## 4. 带过来、要改、不要的

### 4.1 安卓专有的 84 个文件

| 组 | 文件数 | 处理 |
| --- | --- | --- |
| `agent/host/android/*.py` | 19 | **搬到 `agent/android/`**。页面逻辑（`mailbox`、`monthly`、`daily`、`shop`、`redeem`、`dig`、`pages`、`actions`、`account`、`claim_records`、`check`、`gesture`、`move`、`teleport`、`minimap`、`crystal_route`、`walk_probe`、`target`）**只改导入**：`host` → `android.device`/`android.target`，`app_paths` → `android.paths`，`task_control.ForegroundChanged` → 安卓自己的异常，`rt` 换成 `AndroidRuntime`（方法名不变） |
| `agent/host/android/tasks.json` | 1 | **不要**（说明搬进叠加文件的任务说明） |
| `resource_android/` | 40 | **原样**，加 `pipeline/android_entries.json`；README 改路径 |
| `scripts/android/`（探针、回放、运行器、`fresh_check`、`move_frames`、`teleport_frames`、`account_frames`、`test_probe`） | 8 | **改**：接口合成、数据目录环境变量、导入路径；`replay.py`（内存守卫）原样 |
| `build/android/interface-overlay.json` | 1 | **改**：加八个任务，去掉对 Mac 叠加文件的依赖 |
| `scripts/test_android_*.py` | 15 | **带来，改导入**；改动大的是 `test_android_backend`（原来测 host 包的接口）和 `test_android_overlay` |
| `scripts/fixtures/android/`（不含 UID 的小裁图） | 100 | **原样** |

### 4.2 旧栈安卓层改过的 68 个共用文件

| 组 | 文件 | 处理 |
| --- | --- | --- |
| 电脑端任务里的安卓分叉 | `daily/mailbox.py`、`daily/gameplay.py`、`action/gameplay.py`、`action/daily_tasks.py` | **不要**（安卓有自己的入口） |
| 运行时、会话、注册 | `daily/runtime.py`（+652）、`task_control.py`、`registration.py`、`navigation/controller.py` | 安卓部分**搬进安卓包**（3.1）；共用文件**不改** |
| host 包 | `host/__init__.py`（+455）、`host/macos`、`host/win32` | 安卓部分搬进 `android/device.py`；其余**不要** |
| `platform_backend` → `game_backend` 的改名 | `close_game`、`crown`、`minigame_bling`、`redeem_codes`、`starsea`、`tall_window`、`navigation/ability|engine|fishing`、`map_mask/service`、`recognition/ui_template`、`daily/ui`、`diagnostics`、`message_log`、`performance`、`app_paths` | **不要**（上游没有这个抽象；安卓进程不加载这些文件） |
| `escape()` 重构（Esc 退出改成「离开当前页面」） | `daily/ui.py`、`crown.py`、`runtime.py` 的 `chat` | **不要**（只有安卓需要，`leave_page` 已在 `AndroidRuntime` 里） |
| 客户端 Rust：安卓槽 | `android_run.rs`、`android_run/tests.rs`、`android_run/activity.rs`、`android_input.rs` | **带来，改接口**（3.5） |
| 客户端 Rust：入口钩子 | `maa_agent.rs`、`maa_core.rs`、`state.rs`、`types.rs`、`mod.rs`、`lib.rs`、`screenshot_service.rs`、`task_stats.rs`、`Cargo.toml`、`Cargo.lock` | **重新挂到上游**（表 1.3） |
| 客户端 Rust：分档 | `utils.rs`（+500）、`system.rs`、`web_server.rs` | **不要** |
| 前端：停止握手 | `Toolbar.tsx`、`taskStopService.ts`、`maaService.ts` | **带来，改到上游版本上** |
| 前端：分档 | `App.tsx`、`AddTaskPanel.tsx`、`MacTaskMarks.tsx`、`TaskItem.tsx`、`macTaskTiersService.ts`、`scheduleService.ts`、`appStore.ts`、`stores/types.ts`、`utils/taskTiers.ts` | **不要** |
| 脚本 | `android_dev_home.py`、`android_interface.py` | **改**，搬到 `scripts/android/` |
| 脚本 | `check_uid_literals.py`、`test_uid_literals.py` | **带来**（搬到 `scripts/android/`，扫描范围加上新目录） |
| 测试 | `test_resource_layers.py` | 只留「两层资源都在第一次识别前加载完、后加载的同名图片生效」那部分，改名 `test_android_resource_layers.py`；索引合并部分不要 |
| 测试 | `test_target_backend.py` | 由 `test_android_dispatch.py`（`main.py` 的分支：Win32/MacOS/缺失/乱码都走电脑端）和 `test_android_isolation.py`（2.3）代替 |
| 测试 | `test_started_tasks.cjs` | 只留停止握手那部分 |
| 测试和门槛 | `test_task_tiers.cjs`、`test_mac_task_tiers.cjs`、`test_host.py`、`test_window_layout.py`、`offline-test-baseline.json`、`release.py` | **不要**（这些属于旧栈的 Mac 层或分档；上游没有基线运行器） |
| 文档 | `docs/android-support-plan.md` | **原样带来**，开头加一段「旧栈的历史记录，路径以本文为准」；风险编号沿用，新风险从 177 起 |

### 4.3 「Windows 和上游 Mac 行为不变」怎么证明

旧栈下面几层的 Windows 契约测试、离线基线运行器和 PR 工作流都不在上游。代替它们的是：

1. **范围检查**（`scripts/android/check_seam.py`，新）：与 `upstream/main` 的合并基点比，改动只能落在安卓专有路径和表 1.3 的 14 个文件里，`interface.json`、`resource/`、`tasks/`、`options/` 必须逐字节相同。每一步都跑，审查时附上输出。范围一变就是设计变了，要先告诉协调者。
2. **每个钩子的反面测试**：`main.py` 分支对非 Adb 的四种输入走原路径；Rust 的每个钩子在 Win32/MacOS 控制器、槽空闲时原样通过（放在 `android_run/tests.rs`）；前端握手对非 Adb 不读不写停止计数。
3. **上游自己的测试**：`scripts/test_*.py`、`test_task_restart.cjs`、`cargo test --lib`，在 `upstream/main` 和本分支上各跑一次，结果逐条相同（上游有已知失败也照记，比的是两边一致）。
4. **Windows 编译和测试**：fork 里加一个只属于 fork 的工作流（`.github/workflows/android-fork-ci.yml`，推送到 `android-on-upstream` 时触发）：Windows 和 macOS 上跑第 3 条加全部安卓离线测试，Windows 上编译客户端。这个文件给上游提 PR 时去掉。
5. **审查**：每一步的 Codex 提示词都问「Windows 或原生 Mac 的行为有没有变」。

## 5. 移植顺序、验证和工作量

| 步 | 内容 | 验证 | 工作量 |
| --- | --- | --- | --- |
| P1 | **只有接缝**：`main.py` 的 4 行、`android_dispatch.py`、只注册只读检查动作的空壳 `android/agent_main.py`、`check_seam.py`、`test_android_dispatch.py`、fork 的工作流 | 上游测试两边一致；`check_seam` 只报这几处；Windows 工作流绿 | 0.5 天 |
| P2 | **安卓核心**：`device.py`、`target.py`、`session.py`、`runtime.py`、`registration.py`、`paths.py`、`actions.py`、`pages.py`、`gesture.py`；对应测试（backend、actions、gesture、replay 的一部分）；`test_android_isolation.py` | 离线测试；隔离测试；**逐方法对照**：`AndroidRuntime` 的每个方法和旧栈 `Runtime` 走安卓的那条路逐行对照，写进审查输入 | 2.5–3 天（最大的一步：把穿插在 `Runtime` 和 `ForegroundSession` 里的安卓逻辑理出来） |
| P3 | **资源和工具**：`resource_android/`、入口节点、叠加文件、接口合成、开发目录、运行器、探针、回放、`fresh_check`、只读检查任务 | **离线回放对照**（见下）；运行器 `tasks` 列出九个任务 | 1 天 |
| P4 | **任务**：邮件、奇迹之旅、朝夕心愿、星海拾光、每周礼包、兑换码、挖掘、账号和领取记录；对应测试 | 离线测试；**导入归一后的对照**（见下） | 1.5 天 |
| P5 | **客户端 Rust**：`android_input`、`android_run`（含 App Nap）、表 1.3 第 2–11 行 | `cargo test --lib`（含每个钩子的反面测试）；上游测试两边一致；Windows 编译 | 1.5–2 天 |
| P6 | **前端和打包**：停止握手三处、`package_macos_android.sh`、开发目录跑通客户端（不连设备，只看控制器和任务列表） | 前端测试；开发客户端里 `nikki_android` 下只有九个安卓任务、电脑端控制器下没有安卓任务 | 1 天 |
| P7 | **设备复验**（维护者先处理掉 `重复登录提醒` 并登录）：会话前后只读检查；运行器依次跑 只读检查 → 邮件 → 奇迹之旅 → 朝夕心愿 → 星海拾光 → 每周免费礼包（只报告）；再经客户端 HTTP 接口跑一次邮件 | 每个任务的结果和旧栈在 3.0 上的结果同类（领取或「没有可领的」、回到大世界、所有触摸确认抬起） | 1 天（不含等账号） |
| 之后 | 走路、星海路线、兑换码和挖掘的 3.0 普查、每周礼包的已售罄卡片（旧栈交接里的待办） | 按旧计划 | 不在本次 |

合计约 9–12 个工作日，每步最多三轮审查已算在内。最不确定的是 P2：旧栈的安卓逻辑和 `ForegroundSession` 的暂停、停止轮询交织较深，理清后若发现必须改上游的 `task_control.py`，先停下告诉协调者（那会让共用文件变成 15 个）。

**页面逻辑没变怎么便宜地证明**（P3、P4）：

- **导入归一后的对照**：`scripts/android/compare_port.py` 把旧文件和新文件的导入行按改名表归一，其余部分必须逐行相同；不同的行逐条列进审查输入。页面模块预期只有导入不同。
- **离线回放对照**：用旧栈和新分支各跑一遍 `probe.py screen --frame`，帧是旧工作目录 `.build/android/` 下已存的 3.0 帧（原地读，不复制、不入库、不交给审查），比较每张帧的分类和每个动作的触摸点，结果必须相同。走 `replay.py`：一个识别器、前台、一次一个、内存上限 3 GB、按帧数估的短超时。
- 这两条过了，设备复验验的是接线（会话、触摸、停止、记录），不是页面逻辑；所以每个任务在设备上跑一次就够。

## 6. 旧分支、旧 PR，和可以单独给上游的东西

**旧分支和 PR**：同意协调者的意见，**什么都不删、不强推**。`plan-macos-support`、`macos-phase3`、`macos-packaging`、`android-emulator`、本地的 `wip-b5b1-lifecycle` 和所有工作目录都留着；**`orange-spider` 工作目录尤其不能删**，它的 `.build/android/` 里是设备证据、3.0 帧和运行器的按账号记录（含真实 UID，只在本机），P3、P4 的回放对照和 P7 之前的记录迁移都要读它。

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

## 7. 待维护者决定的问题

1. **安卓什么时候进 `interface.json`？** 推荐：**发布前一直用叠加文件**（开发目录和我们自己打的 Mac 包），等 3.0 上的任务经客户端跑通、维护者决定给上游提 PR 时，再一次性放进 `interface.json`（加 `tasks/Android.json`，20 个任务文件里的电脑端任务各加一行 `controller`），那时 Windows 用户会看到安卓控制器，或者按上游意见只在开发者模式显示。
2. **要不要给上游提 PR、何时？** 推荐：P7 之后先由维护者在上游开 issue 问作者是否接受安卓支持、接受到什么程度（预览、只 Mac 主机），再决定 PR 的形状。联系上游只能维护者做。
3. **Windows 主机（MuMu、雷电等）现在做不做？** 推荐：**这次不做**。`android_run` 仍只在 macOS 编译；Windows 主机放在设备复验之后单独一步（要在 Windows 上实测模拟器、截图方式和 adb 争用）。
4. **客户端保留安卓自己的运行槽，还是改用上游的通用开始/停止流程？** 推荐：**保留**（理由见 1.4）。代价是 Rust 共用文件多 5 个左右。
5. **维护者怎么用**：开发客户端（`MAANIKKI_DEV_HOME` + `pnpm tauri dev`）还是我们打的 Mac 包？推荐：P7 用开发客户端；之后用 `package_macos_android.sh` 打一个临时签名的包给维护者日常用。
6. **旧 PR 关不关**？推荐：新 PR 开出后关闭四个旧 PR（不删分支），留言指向新 PR 和上游 #21/#22。
7. **设备**：游戏 2026-12-01 起停在「重复登录提醒」下。P7 之前需要维护者处理这个提示、重新登录，并告诉我们这段时间别的设备上会不会登录这个号。
8. **照旧待定的两件**（旧计划里一直挂着）：消耗或提交类子步骤的清单；是否清理 fork 推送历史里旧账号的 UID。新分支从 `upstream/main` 起，不含旧栈的提交历史；P1–P6 入库前都跑 UID 字面量检查。

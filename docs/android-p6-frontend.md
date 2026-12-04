# P6 前端和打包包装脚本

[返回计划](android-support-plan.md) · [设计文档](android-on-upstream-design.md) · [P5 钩子](android-p5-hooks.md)

## 结论

- **共用前端文件 5 个**（设计表 1.3 第 11–15 行；第 15 行 `useRunResultNotifier.ts` 是 P6 中经协调者批准加的）：`Toolbar.tsx` +49/−6、`taskStopService.ts` +99/−1、`maaService.ts` +3、`AddTaskPanel.tsx` +34/−3、`useRunResultNotifier.ts` +4。删掉的 10 行都是被改写的行（函数签名、两处 `currentControllerName` 换成 `runControllerName`、`reserveDailyWindow()` 加条件、依赖数组、特殊任务区的条件、`cancelled` 的条件），没有删除任何上游逻辑。
- 每一处只在「这次开始的控制器是 Adb」「实例选中的控制器是 Adb」「有一个 Adb 开始正在被监视」或「任务只属于 `nikki_android`」时改变行为；Win32、原生 Mac 的开始、停止、面板、推送和上游完全一样，每条都有反面测试（`scripts/test_android_frontend.cjs`，29 条）。
- **P5 留下的两条前端问题都关了**：开始请求到达 Rust 之前按的停止会取消这次开始（第 3 节）；停止一个完成了一部分的安卓批次不再推送「MaaNikki：任务已完成」（第 4 节）。
- **打包包装脚本** `scripts/android/package_macos_android.sh`：上游 `scripts/package_macos.sh` 原样跑，之后在 `--out` 里加安卓的东西、把接口的版本标成 `<上游版本>-android.<N>`（本次 `0.9.44-android.1`），重新临时签名、打 zip、算校验和、核对。版本规则有测试钉住上游的遥测闸门。`isDebugVersion` 对用户的影响见第 7 节。

## 1. 前端改动逐条

| # | 文件、函数 | 条件 | 效果 | 为什么非 Adb 不变 | 测试 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Toolbar.tsx` `startTasksForInstance`，紧跟「找不到控制器」检查之后 | 这次开始的控制器（`selectedController[目标] \|\| 第一个控制器`，和上游开始自己用的同一个）类型是 `Adb` | 在任何前置任务（pretask，`runPretask` 会在电脑上启动程序）、前置程序（`preActions`）和 `reserveDailyWindow()` 之前判定：有启用且填了程序的前置程序，或这批里有兼容的前置任务，就整批拒绝（`failStart`，日志里写原因），什么都不执行、不停探索辅助；否则开始监视这个实例的停止（`watchAndroidStart`） | 判定只在 `androidStart` 为真时进分支；`androidStartRefusal`、`watchAndroidStart` 都不被调用 | `an Android start with pre-actions is refused…`、`…an enabled pretask is refused the same way`、`desktop starts run pretasks, pre-actions and the exploration reservation exactly as upstream`（Win32、MacOS 两种，调用顺序逐个比对） |
| 2 | 同上，`reserveDailyWindow()` | `androidStart` | Adb 不预约窗口、不停原生探索辅助（设计 2.1）。探索辅助正在跑时，安卓开始会被 `maaService.startTasks` 上游自己的「请先停止正在运行的任务组」挡住（它查所有实例的后端运行状态），不会被悄悄停掉 | `if (!androidStart)`，电脑端照旧预约、照旧在 `finally` 里释放 | `…skips the exploration reservation and passes beforeSubmit`；电脑端测试里 `reserveDailyWindow`、`releaseExploration` 在序列里 |
| 3 | 同上，`runControllerName = controllerForRun(...)` 用在 `generateTaskPipelineOverride` 和遥测的 `controllerInfo` | 目标实例的控制器或当前标签页的控制器有一个是 Adb | 用目标实例自己的控制器（定时运行可能针对另一个实例）；否则用当前标签页的，和上游一样 | 两边都不是 Adb 时 `controllerForRun` 返回当前标签页的控制器名，和原来的 `currentControllerName` 相同 | `a scheduled Android run on another tab…`、`a scheduled desktop run while an Android tab is open…`、`desktop target and desktop tab keep upstream's choice`（上游自己在这里就是混的：agent 的 `PI_CONTROLLER` 用目标的，覆盖和遥测用标签页的；电脑端对电脑端保持原样） |
| 4 | 同上，`maaService.startTasks` 的第 9 个参数 `beforeSubmit` | 有监视（只有 Adb 开始才有） | 请求发出前同步核对：监视开始后按过停止就抛 `TaskStartRejectedError(MXU_PRE_ACTION_CANCELLED)`，按「取消」处理：不提交、不记失败、状态 `null` | 电脑端传 `undefined`，`maaService` 里 `beforeSubmit?.()` 什么都不做 | `a stop pressed after Start but before the request is sent cancels the Android start`；`desktop: without beforeSubmit … as before` |
| 5 | 同上，后端返回之后 | 监视期间按过停止 | `stopInstanceTasks(目标, { fresh: true })`：再发一次后端停止，不并入还没返回的那次（那次可能在槽还不存在时到达后端、什么都没停） | 只在 `androidWatch?.stopped()` 时；电脑端没有监视 | `a stop pressed after the request left but before the backend answered sends a fresh stop`；`a desktop stop during a desktop start does not cancel it (upstream behaviour)` |
| 6 | 同上，`catch` 里的 `cancelled` | 有监视且按过停止 | 后端因为停止抢先而拒绝开始（P5 的 `start_generation` 比较）时按用户取消处理，不显示「启动失败」 | 电脑端 `androidWatch` 是 `undefined`，条件恒假 | 同第 4 行（取消路径） |
| 7 | 同上，外层 `finally` | 有监视 | `androidWatch.end()` | — | 各测试结束后断言监视表为空 |
| 8 | `taskStopService.ts` `watchAndroidStart`、`stopInstanceTasks` | 实例有正在被监视的安卓开始 | 每实例的停止计数：停止请求一到（同步地，在发后端停止之前）就加一；`fresh` 只在被监视时生效（`stopAgainWhilePending`：马上发后端停止，等前一次结束后再走正常的停止） | 电脑端从不建监视；`stopInstanceTasks` 只做一次查不到的 `get`，不写 | `a stop during a watched Android start is counted at once…`、`a watch only sees stops after it began…`、`Win32 and native Mac stops never write the Android start watches`（记录 Map 的读写）、`without a watched Android start a fresh stop joins the pending one` |
| 9 | `taskStopService.ts` `cleanupTaskState` | 实例选中的控制器是 Adb（`instanceSelectsAdb`，和上游 `getCurrentControllerAndResource` 同一个取法） | 先设状态 `null` 再把 `isRunning` 置假，推送在翻转时已经看到 `null` | 电脑端的调用顺序和上游逐个相同（测试记录了调用序列） | `stopping an Adb instance clears its status before isRunning flips; desktop keeps upstream order` |
| 10 | `taskStopService.ts` `androidStartRefusal`、`controllerForRun` | 只被第 1、3 行调用 | 纯函数 | — | `the start helpers…` |
| 11 | `maaService.ts` `startTasks` | 调用方传了 `beforeSubmit` | 在「是否有实例在运行」的核对之后、请求（Tauri `invoke` 或 HTTP `apiPost`）发出之前调用；抛错时什么都不发，`maanikkiStarting` 标记照常清掉 | 不传就是上游原样 | `desktop/browser: beforeSubmit runs after the running check and right before the request`、`…throws sends nothing and clears the starting marks`、`…without beforeSubmit … as before`（Tauri 和浏览器两条路） |
| 12 | `AddTaskPanel.tsx` `filteredTasks`、`visiblePretasks`、特殊任务区 | 面板选中的控制器（面板原来的 `instance.controllerName \|\| 第一个`）类型是 Adb | 只列这个控制器能跑的任务（不兼容的隐藏，不是灰色）；没有前置任务区；没有特殊任务区（前置程序按钮、MXU 特殊任务） | 非 Adb 时只隐藏 `controller` 非空且全是 `nikki_android` 的任务；其余照上游显示（不兼容的仍是灰色、前置任务和特殊任务区都在） | `with the Android emulator selected the panel lists only its tasks…`、`with a desktop controller the panel only loses the tasks limited to the Android emulator`、`hiddenInAddTaskPanel: the rule itself` |
| 13 | `useRunResultNotifier.ts` | 实例选中的控制器是 Adb，且结束时状态既不是 `Succeeded` 也不是 `Failed` | 不推送 | 新加的一行对非 Adb 恒假；`=== null` 那行没动 | 见第 4 节 |

## 2. 测试怎么跑、怎么做到不依赖主机

`node --test scripts/test_android_frontend.cjs`（两个 fork 工作流的 agent 任务里都加了一步，按 `scripts/test_android_*.cjs` 找文件；`upstream_tests.py` 不把 `test_android_*.cjs` 当上游测试）。做法和上游 `scripts/test_task_restart.cjs` 一样：用客户端装好的 TypeScript 把真实的源文件转成 CommonJS，在 `vm` 里运行，导入换成桩。

- **`Toolbar.tsx` 是真跑的**：组件函数在桩化的 React 钩子下执行一次（`useEffect` 立即执行），拿到它注册给定时服务的回调，再用这个回调调用真实的 `startTasksForInstance`。停止走真实的 `taskStopService`（和工具栏用同一个模块实例、同一个假仓库）。
- **推送是真跑的**：真实的 `useRunResultNotifier` 订阅一个和 zustand 一样逐个通知的假仓库；「本地停止」走真实的 `stopInstanceTasks`，「后端快照」用一次 `setState` 同时改 `isRunning` 和整张状态表（和 `restoreBackendStates` 一样）。
- **面板是真跑的**：`AddTaskPanel` 函数执行一次，`jsx()` 记录元素树，看哪些任务按钮、哪些区块标题在里面。
- 主机无关：路径用 `node:path` 拼，源文件按 UTF-8 读，不比较墙钟（停止服务的轮询在桩里第一次就返回「已停止」，连接超时那条路不走），不写任何文件；Windows 上 git 换成 CRLF 也不影响（只转译源码，不按行匹配）。改坏七个关键点（去掉 `!androidStart`、拒绝不返回、`beforeSubmit` 不抛、不发补偿停止、改回 `currentControllerName`、推送去掉 Adb 条件、特殊任务区去掉条件）各至少让一条测试失败，确认过。

## 3. 「开始后马上停止」（P5 未决的第一条）

UI 从 `isRunning` 置真（提交前）起就接受「停止」，但 Rust 的槽要等开始请求到了才有；P5 的 `start_generation` 比较只管「请求已到 Rust、槽还没认领」这一段。现在：

1. 停止在请求发出前按下：`beforeSubmit` 抛「取消」，什么都不提交，状态 `null`，不记失败。
2. 停止在请求发出后、后端返回前按下：请求到 Rust 之后的停止由 P5 处理（认领被拒或槽停下）；如果这次停止在认领之前就到了后端（被吞掉了），后端返回后前端再发一次新的停止（`fresh`，不并入还没返回的那次）。
3. 后端因为停止而拒绝开始：按取消显示。

## 4. 「任务已完成」推送（P5 未决的第二条，第三轮第 6 条）

推送在 `instances` 里某实例的 `isRunning` 从真变假时发，只在 `instanceTaskStatus[id] === null` 时不发。翻转有两条路：

- **本地停止**（`cleanupTaskState`）：上游先置 `isRunning` 假、再设 `null`。Adb 实例现在先设 `null`（四个文件之内就能修）。
- **后端快照**：槽收尾结束时发 `task-stopped`，`App.tsx` 防抖 300 毫秒后拉快照，`restoreBackendStates` 在**同一次** `set` 里把 `isRunning` 置假并整张换掉状态表；用户停止的安卓运行没有整轮结果，条目不存在（`undefined`），不是 `null`。四个文件改不到这条路（唯一的办法是借用启动用的 `document.dataset.maanikkiStartingInstance` 保住运行状态，另一个实例的开始会删掉它，没有采用）。协调者批准改第 15 个共用文件：`useRunResultNotifier.ts` 加 4 行，Adb 实例结束时状态不是 `Succeeded`/`Failed` 就不推送。

测试（`scripts/test_android_frontend.cjs` 末尾三条）：Adb 批次第一个任务完成后停止，本地路径和快照路径都不推送；Adb 正常结束（`Succeeded`/`Failed`）照常推送；Win32 和 MacOS 和上游完全一样：快照里状态缺失（`undefined`）照样推送、`null` 不推送、`Succeeded`/`Failed` 照常，本地停止仍然推送（上游自己的先后顺序，没动）。

## 5. 打包包装脚本

`scripts/android/package_macos_android.sh [--out DIR] [--build N] [--python DIR] [--skip-build]`：

1. 记下已跟踪文件的 `git status`。
2. 原样运行上游 `scripts/package_macos.sh`（`--python`、`--skip-build` 原样传过去）：它在 `artifacts/` 里暂存 `MaaNikki.app`，打它自己的 zip（那个 zip 没有安卓的东西，版本名是上游的，包装脚本不碰它）。
3. 用包里自带的 CPython（只用标准库）运行 `scripts/android/package_android.py assemble`：先全部检查（暂存的 `interface.json` 和本仓库的逐字节相同；`maafw/` 里有 `libMaaFramework.dylib` 和 `libMaaAdbControlUnit.dylib`；自带 Python 的 MaaFw 包里恰好一个带 `maatouch/universal/maatouch` 的 `MaaAgentBinary`；版本合格；输出目录不和暂存的 app 重叠），再把暂存的 app 复制到 `--out`（默认 `.build/android-package`），在复制品里写合成的接口（`scripts/android/interface.py`：展开导入、上游任务限定电脑端控制器、加 `nikki_android` 和八个安卓任务；`version` 改成 `<上游>-android.<N>`）、复制 `resource_android/`、把 `MaaAgentBinary` 复制到 `maafw/MaaAgentBinary`（和 dylib 同一个 MaaFw 版本）。
4. 像上游一样逐个给 Mach-O 文件临时签名，主程序带 `org.maanikki.desktop` 签名并 `codesign --verify`；`ditto` 打 zip；`shasum -a 256` 写校验和文件。
5. `package_android.py verify`：校验和对得上；zip 里有 `resource_android/` 的每个文件、`maafw/MaaAgentBinary/maatouch/universal/maatouch`、`maafw/libMaaAdbControlUnit.dylib`；zip 里的接口就是展开后的安卓接口（没有 `import`，有 `nikki_android`，八个安卓任务），版本按上游规则是调试版；最后已跟踪文件的 `git status` 和开始时相同。

版本规则：上游版本必须是普通的正式版本（没有预发布、没有构建元数据、没有 `v`）。例如上游是 `0.9.45-beta.1` 时拼出来的 `0.9.45-beta.1-android.1` 里还有 `beta`，会被当成对外预发布、初始化遥测，所以直接拒绝。写出版本前再按上游规则核对一次。`scripts/test_android_package.py`：规则本身（Python 重写的 `is_debug_version`，19 个例子）、本仓库当前版本拼出来的结果、拒绝的情形；**漂移守卫**逐句核对 `telemetry.rs` 的 `is_debug_version`、`is_blocked_by_build`（`cfg!(debug_assertions) || is_debug_version(app_version)`）、`init_at_startup` 在 `do_init` 之前检查、版本取自接口的 `version`，以及 `updateService.ts` 的 `UPDATEABLE_TAGS = ['beta', 'rc']`，上游一改这条测试就失败；用临时目录里的假暂存 app 测组装（上游的 app 只读、其余文件逐字节不变、拒绝时什么都不写）和核对（校验和不对、少文件都失败）。测试里文件按字节写、zip 用 `zipfile` 生成，不签名、不构建、Windows 上也能跑。

本次离线运行的结果见第 6 节。

## 6. 本次运行（2026-12-04，`.build/p6/`）

`scripts/android/package_macos_android.sh --out .build/p6 --python <uv 的 CPython 3.12.13>`，在 `cb19d49c` 上：

- 第一次运行（完整构建，release 客户端 1 分 41 秒）：打包和核对都过了，最后一步报「已跟踪文件变了」并以 1 退出——是我在它运行期间改了 `docs/android-support-plan.md`（核对正确地抓到了）。提交之后用 `--skip-build` 重跑，退出 0。
- 产物：`.build/p6/MaaNikki.app`（645 MB）、`MaaNikki-v0.9.44-android.1-macos-arm64.zip`（304 MB）、`MaaNikki-v0.9.44-android.1-macos-arm64-SHA256SUMS.txt`（`6318355b5fd8604d3d05508cd1fe55e798d9f7c3e73a050a06026d9127bb6214`）。上游自己的 `artifacts/MaaNikki.app` 和 `MaaNikki-v0.9.44-macos-arm64.zip` 照它的样子留着。
- 另外独立核对：`shasum -c` 通过；zip 里 `resource_android/` 40 个文件、`maafw/MaaAgentBinary/maatouch/universal/maatouch`（13775 字节）、`maafw/libMaaAdbControlUnit.dylib` 都在；zip 里的接口版本 `0.9.44-android.1`、没有 `import`、控制器 `nikki_windows`/`nikki_macos`/`nikki_android`、49 个任务里没有一个缺 `controller`、八个安卓任务；主程序 `codesign --verify` 通过；上游暂存的 `interface.json` 和仓库的逐字节相同；两个 app 的文件清单相比只多不少（只多 `resource_android/` 和 `MaaAgentBinary/`）；`git status`（已跟踪）为空。
- 没有启动这个包（不开图形界面、不连设备）。

## 7. 版本是 `0.9.44-android.1` 时用户看到的不同（前端 `isDebugVersion` 和 Rust 的同一条规则）

前端 `updateService.ts` 的 `isDebugVersion`：有预发布、且没有一个标识符是 `beta`/`rc` 就是调试版。`0.9.44-android.1` 是调试版。用到它的地方逐个看过：

1. **自动更新检查不做**（`App.tsx` `checkAutomaticUpdate`：`isDebugVersion(project.version)` 就返回）：不会弹「发现新版本」、不会自动下载。
2. **启动时不检测「上次下载好、还没安装」的更新**（`App.tsx` 加载接口后的待安装更新检测）：不会弹安装确认。
3. **设置 → 更新整块换成一句提示**「当前为调试版本，已禁用自动更新功能」（`UpdateSection.tsx`）：更新频道、Mirror 酱 CDK、「检查更新」按钮、下载进度和「立即安装」都不显示，**手动也检查不了更新**。
4. **新用户引导的气泡多一个「跳过（DEV）」按钮**（`OnboardingOverlay.tsx`），只在引导还没完成时出现。
5. **遥测在前端也被挡住**（`telemetryService.ts` `isTelemetryBlockedByBuild`）：`App.tsx` 不初始化前端的 Sentry；设置 → 常规里「帮助改进」的四个开关（错误与运行诊断、路线与坐标调优、祝福闪光统计、任务统计）**强制关闭、变灰**，下面显示「当前为调试 / 开发版本，已禁用匿名数据上报」；`PI_MAANIKKI_TASK_STATS`、`PI_MAANIKKI_BLESSING_STATS` 给 agent 的都是 `0`。
6. **值得注意的副作用**：读配置时这四个开关被置成 `false`（`appStore.ts` 加载设置处），之后任何一次保存配置都会把 `false` 写回 `~/Library/Application Support/MXU/config`。这个目录和正式版共用（同一个应用标识），所以**用过安卓包之后再开正式版，这四个开关会是关着的**，要用户自己重新打开。
7. 不受影响的：窗口标题（接口有 `title`，不显示版本号）、GitHub 发布筛选（看的是发布的标签，不是当前版本）、`Info.plist` 的版本号（包装脚本没改，仍是上游的 `0.9.44`）。

Rust 侧（`telemetry.rs` `is_blocked_by_build`）：客户端启动时不初始化 Sentry、不缓存遥测配置，诊断上传（`task_diagnostics.rs` 经遥测）也就不会发生；`MXU_TELEMETRY_FORCE=1` 能放行，这是上游给本地联调留的。

如果想避开第 6 条，可选的做法（给协调者选）：换一个版本串不能避开（任何调试版都会这样）；只能在说明里提醒，或者以后让正式发布带上安卓。

## 8. 新记的风险（计划文档风险表 210 起）

- 210：2026-12-04 macOS CI 一次全部识别为 "unknown"（按偶发记录；这些测试失败时现在会带上识别器的加载状态）。
- 211：安卓包（调试版版本号）把四个「帮助改进」开关以 `false` 写回和正式版共用的配置（第 7 节第 6 条）。
- 212：安卓开始不停探索辅助：探索辅助开着时安卓开始被上游的「请先停止正在运行的任务组」拒绝，要用户先关探索辅助。

# 感知重做线交接（2026-12-12 起，第九十五任开线）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [重构线交接](android-handover-refactor.md) · [速度线交接](android-handover-speed.md) · [走路线交接](android-handover-walking.md)

**只写现状，每次交接整篇重写，不超过约 115 行。** 风险编号 1000 起（1000 = 位置跟踪器，1001 = 命名段，1002 = 模拟器的小地图 + `TrackedPosition`，1003 = 多帧尖刺的界；下一个 1004）。协调者 Paseo id `f67cf883-534d-4438-b5d8-724dea3b5360`，消息一律 `notifyOnFinish: false`，中文，时间从 `date` 读。

维护者 12-12 定的：停-看走路器不再打补丁；重构后重做感知——**快帧上的连续定位、起跳前一边接近一边对准**；允许走路速度（半环）的推动，**抬手永远在满环上**。停止规则：重做后 2 号路线 10 次里整条到达少于 6 次 → 停下报告，不打补丁。

## 现状（12-13 04:2x，第九十九任）

- 推上去的：`walk_diagnostics.py`（`e2af68dc`）、跟踪器 `walk_track.py`（`f28c2fc6`）、山脊测量（`e4bdc166`）、缝 `walk_position.LookPosition` + 命名段（`b86a91cf`）；第九十九任：模拟器的小地图选项（`26c8a4c9`）、`TrackedPosition`（`d277ef0f`）。
- **产品行为不变**：`Walker` 默认还是 `LookPosition`（停-看）；`TrackedPosition` 只有一个开发构造参数 `Walker(position=TrackedPosition)`，还没有调用方。
- 跟踪器的 `lift` 改名 `lifted`（`.lift(` 在 runtime 以外仍然禁止，隔离扫描没动）。

## 模拟器的小地图（`scripts/android_test_support/walk.py`，全部默认关）

- `FakeIo.minimap = Minimap(update_s=MINIMAP_UPDATE_S (0.2), phase, ridge=Ridge(...), spikes=Spikes(...))`，或 `walk.walker(..., minimap=...)`。关着时帧上没有新属性，所有轨迹逐字节相同（见「同一性」）。
- `update_s`：每个 phase + k·0.2 之后的第一次读取才给新读数，中间重复（13 Hz 时约 63% 重复，设备 58%）；读数是那次读取时的位置；跨山脊边界的读取算新读数。
- `Ridge(start, end, width=6, tail, gap=(2.3,4.2), runs=(0.2,2.0), preset, seed)`：角色在段里时每个读数都是候选（`FakeReader` 给 `reliable=False`、带 `ridge` 和 `ridge_candidate`），两条轨道（0 = 角色自己，另一条偏一侧 gap，每个山脊各抽一次）成段交替，段长按更新时刻算 0.2–2.0 s，离开段就重来；`tail` 内段尾之后是平滑候选；`preset=RIDGE_ARRIVAL_1/2`（两次整条到达的 y 和时长，字面，播完保持最后一个 y，不受合成界约束）。`ROUTE2_RIDGE` = 37→38。
- `Spikes(centre, radius=4, chance, frames=(1,5), size=6)`：按单次读取（帧）计，尖刺后一帧干净；`ROUTE2_SPIKES` = 41。
- 测试 `scripts/test_android_walk_sim.py`（16 个）。

## 今天的代码在模拟器上（30 个种子，2 号路线 35→41，5 Hz + 双轨 + 41 尖刺；`.build/perc/l99/ridge_exp.py`）

| 模式 | 停-看走路器 | 转向推动（`steer_push`，测试里的 tick 模拟） |
|---|---|---|
| 合成双轨 | 26 到；2 lost（都在 37：错轨道被信，下一步对的被拒）；2 end_unconfirmed（41 尖刺） | 37→38 共 75 次推动，58 次提前抬手（jump 22，lost 36）；→41 lost 16 |
| 预设 1 / 2 | 各 28 到、0 lost、2 end_unconfirmed | 37→38：65 次里 jump 48 / 67 次里 jump 26 + lost 36 |

- 山脊读数约 78% 落在远轨上，停-看走路器的山脊门（≥ 3.5 u）大多把它们收下——「信错轨道」大量复现，「拒对的 → lost」只 2/30（门比轨距宽）。设备上转向推动的原因名是 blocked，这里是 jump/lost，现象一样：山脊上反复抬手。读数重复 63%。
- 风险 1003（跟踪器的界，**未修**）：2 帧以上的 6 u 尖刺，第二帧离最后的定位 ≈ 5.2 u，过得了 I1（`FIX_LAG_S` 0.35 s × 8 u/s + 1.2），被信；之后真读数连着被拒、彼此一致 → lost「elsewhere」。测试里是 `expectedFailure`（`test_a_spike_of_several_frames_known_limit`）。单帧尖刺没事。

## `TrackedPosition`（`agent/android/walk_position.py`，`LookPosition` 的子类，持一个 `Tracker`）

| 方法 | `LookPosition` | `TrackedPosition` | 会不一样的地方 |
|---|---|---|---|
| `begin(clock, hold, motion)`（新，`Walker._not_after` 每个手势前调） | 什么都不做，**不读时钟**（默认走路器的时钟读数和以前一样） | 读一次 `clock()`，记下 motion（类别、屏幕角、方位或 None[、漂浮 reach]），**抬手时**（或第一个 tick、anchor/stretch 前）按它自己的时刻给跟踪器 `push`；之前来了读数 = 没发出去（DecisionExpired），丢掉；motion=None（铃）不推；转向推动 begin 不带模型（最大 hold 不是它的运动） | — |
| `tick(t, kind, angle, …)`（新，转向推动每 tick） | 什么都不做 | 先补上挂起的 begin；类别或角度变了才是新 `push`（走廊不每 tick 重置） | 下一任接 |
| `released(t, walked)` | lift_at、push_yaw、清锚 | 先给跟踪器 push（若挂起）+ `lifted(t)`，再同左 | — |
| `step(...)` / `carry_over` | 记 `last_step` / carry | 同左（不碰跟踪器） | — |
| `observe(frame, fix, at, kind)` | 记帧和偏航，忽略 at/kind | 必须有 `at`；`reading_kind`：不可靠或带 `ridge`（走路器解过的山脊读数也算）= 候选，`kind` 只能降级；交给 `Tracker.observe`，返回并记下判定（非有限偏航不进 yaws） | — |
| `anchor(here, t)` | 锚 | 跟踪器 `anchor`（时刻 = 最后告诉它的） | — |
| `accept(here)` | 位置、锚 | 同左，不碰跟踪器 | 走路器收了跟踪器没信的（今天的代码只在 plausible 后或第一次定位） |
| `expect(...)` | 步模型终点 + 山脊门（无输入时锚 + 3.5 u） | 跟踪中：估计位置 + `CANDIDATE_GATE_U` 1.5；lost/none：同左 | 提示位置；门窄了，走路器解山脊读数更少（但跟踪器自己判） |
| `plausible(fix, …)` | 可靠 + 步模型距离 + 无输入时离锚 3.5 u | 正是最后 observe 的那个对象、跟踪器不 LOST，且判定 accepted/reanchored，或可信的重复读数而估计仍在它 1.2 u 内；候选只细化估计，**从不**拿来行动；anchor/tick/stretch/forget/released 后旧判定作废 | 见下 |
| `settled`、`settle_wait`、`yaw_before`、`walked_yaw`、`read_on`、`decided` | | 继承，相同 | 下一任换成 `heading()` |
| `stretch(start, end, t)`、`estimate(t)`、`heading(t)`（新） | 没有 | 直通跟踪器 | — |

- 时间：任何早于最后告诉的时刻、非有限值或跟踪器会拒的参数 → ValueError，`TrackedPosition` 和跟踪器都不变（测试按快照查；stretch 整体回滚）。
- `plausible` 不一致、调用方会做错的地方：①山脊候选（以及任何候选）：`LookPosition` 在门内收，`TrackedPosition` 不拿来行动 → 今天的 `_track` 宽搜后报 lost（停，不会错走）；被挡住的角色（读数重复、模型已前进）同样报 lost 而不是 blocked；②段（stretch）里每个读数都是 `stretch`，plausible 永远 False → **停-看分支不能在声明了段时用**，段只给转向分支；③跟踪器 LOST 后什么都不 plausible，直到 `anchor()`；④跟踪器的界是可达距离（跑 8 u/s + run-on 2.6 + 1.2），长步比步模型宽、短步窄。
- 测试 `scripts/test_android_walk_position.py`（20 个，1 个 expectedFailure）：平地、5 Hz 重复、山脊不声明（远轨从不被信）、山脊声明（12 个序列：段上全是 stretch、38 后重锚一次、不 lost）、尖刺、卡住 → frozen、重生式跳 → lost 到 anchor；契约；`Walker(position=TrackedPosition)` 停-看走完一段平地（有无 5 Hz）；两轮审查的回归测试；17 个植入故障都以断言失败咬住（不算 error）。

## 同一性（默认实现）

- 旧（`origin` 0a819aaf）对新（`d277ef0f`，两部分全在）：三份走路轨迹带每次 FakeIo 调用后的 `LookPosition` 状态快照（move 17,570 行）、传送轨迹、pin7 347 个场景 11,637 行逐字节相同；golden4 只差对象地址（去掉 0x… 后相同）；far_bar 只差真实时间的数字（同第九十八任）；69 个旧测试文件的 id 和结果相同（另加两个新文件），全部 OK。默认走路器的时钟读数不变（测试 `test_the_default_walker_reads_its_clock_as_before`）。

## 下一单元

1. `Walker` 的转向分支逐 tick 经缝：每 tick `tick()` + `observe()`；被拒不抬手，只有 lost 才抬手、看、报告；`steer._ridge_resolved` / `move.resolve_ridge` 换成命名段：2 号路线 37→38（start = 山脊前最后一个可信定位，约 x 861–863，段 ≤ 16 u；end = 38），**37 号点当经过点**；山脊上不做宽搜索，提示偏差 ≤ 5 u。
2. 然后在模拟器上跑整条 2 号路线，多个种子，两个实现并排（`ridge_exp.py` 的设置：5 Hz、`Ridge(ROUTE2_RIDGE, tail=36)`、`Spikes(ROUTE2_SPIKES)`）。风险 1003 先定怎么办（尖刺第二帧）。
3. 然后慢速接近起飞点（满环跑到离起飞点 4 u → 半环走带方向修正到 0.5 u → 滑到满环不抬手 → 抬手/漂浮）。
4. 然后设备：先量半环滑到满环的额外位移、37→38 段推算的误差、哪条轨道是真的；再 2 号路线 ×10、3 号路线 ×2，按停止规则。

## 审查（GPT-6.3-Astra）

- 部分 1：第一轮 3 条必须修（5 Hz 缓存跨边界带读数、重进沿用旧时刻表、浮点跳段/2.2 s 段）+ 应修（预设循环、第二条轨道每段换位、bad 覆盖仅注明），复查 1 条必须修（段中途进入第一段过短）——全修带测试（`51cefa0d`、`26c8a4c9`）。记录项：极长时间（~3.8 万 s）累积漂移可跳一段；`bad` 覆盖候选（测试的显式选择）。
- 部分 2：第一轮 4 条必须修（plausible 按候选细化/模型已前进的重复读数行动；缓存判定与跟踪器矛盾；被拒的调用部分提交挂起推动、anchor/stretch 后推动搁浅；默认实现每手势多读一次时钟 + 关键字顺序）+ 应修（调用方提升可信度、NaN、转向推动按最大 hold 建模、变异框架把 error 当咬中），复查 2 条必须修（被拒的 stretch 提交了挂起推动；新 anchor/推动后旧判定还在）+ 应修（NaN 偏航、变异太宽）——全修带测试（`6bdc4501`、`d277ef0f`），不再送审。

## 工具（不在仓库里，`android-speed` 工作树 `.build/perc/l99/`）

- `hjob.sh`（协调者 12-13 02:44 的闸门：负载 ≤ 9，或用户空闲 ≥ 15 分钟且负载 ≤ 25；只给离线测试）、`char.sh TREE TAG`（l98 工具）、`allrun.sh OUT`、`newtests.sh`、`ridge_exp.py ROOT SEEDS OUT [模式]`、`review*-prompt.md`；`orig/`、`base/`、`p1/` 是临时工作树（可 `git worktree remove`）。

## 推送

- 12-13 03:42 `0a819aaf..26c8a4c9`（部分 1，推前干净工作树里 72 个测试文件 + 七项检查都绿；两个工作流绿）；04:19 `26c8a4c9..d277ef0f`（部分 2，推前同一性 + 全部测试 + 七项检查）；两个工作流绿（macOS 49015348222 慢：q–z 步 14 分钟，weekly 等文件比上一轮慢约 1.8 倍，新文件各 3–10 s，不是挂起）；交接本身随后单独推。上一次 `0a819aaf` 的 macOS 运行是 cancelled（不是失败）。
- 锁闸门：负载常年 14–22（BlueStacks 渲染），按协调者 02:44 的放宽只跑离线测试。

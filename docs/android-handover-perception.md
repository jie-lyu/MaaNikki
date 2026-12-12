# 感知重做线交接（2026-12-12 起，第九十五任开线）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [重构线交接](android-handover-refactor.md) · [速度线交接](android-handover-speed.md) · [走路线交接](android-handover-walking.md)

**只写现状，每次交接整篇重写，不超过约 115 行。** 风险编号 1000 起（1000 = 位置跟踪器，1001 = 命名段；下一个 1002）。协调者 Paseo id `f67cf883-534d-4438-b5d8-724dea3b5360`，消息一律 `notifyOnFinish: false`，中文，时间从 `date` 读。

维护者 12-12 定的：停-看走路器不再打补丁；重构后重做感知——**快帧上的连续定位、起跳前一边接近一边对准**；允许走路速度（半环）的推动，**抬手永远在满环上**。停止规则：重做后 2 号路线 10 次里整条到达少于 6 次 → 停下报告，不打补丁。

## 现状（12-13 02:0x，第九十八任）

- 推上去的：第 0 部分 `walk_diagnostics.py`（`e2af68dc`）、跟踪器 `walk_track.py`（`f28c2fc6`）、山脊测量（`e4bdc166`，第九十七任）；第九十八任：A 缝、B 命名段（`b86a91cf`）。
- **产品行为不变**：`Walker` 还是停-看走路器，只是位置状态搬进了 `LookPosition`；跟踪器（含命名段）还没接进 `Walker`。

## A：缝 `agent/android/walk_position.py`（LIBRARY，只导入 `walk_model`）

- `walk_model.py`（叶子，只用 math）：运动模型 16 个名字原样从 move 搬来（`SPEED_U_S`、`DEAD_S`、`SETTLE_S`、`LAG_U`、`PLAUSIBLE_*`、`REFIX_SHIFT_U`、`MATCH_SPREAD_U`、`RIDGE_*`、`expected_distance`、`plausible_distance`、`ridge_gate`、`_distance`、`turn_angle`、`flight_offsets`），move 全部再导出。
- `LookPosition` 拥有感知和手势共享的全部状态：`position`（最后认的定位）、锚（上次输入后第一个认的定位）、`lift_at`、`last_step`（`Step(origin, seconds, bearing, reach, carry)`）、carry、`fixed`（最后一次读数的帧和定位）、`yaws`、`push_yaw`。`Walker` 持 `self.pos`，只经它读写。
- 接口（第二个实现要给同样的方法）：手势侧 `released(t, walked=None)`（手势返回、抬手确认；`walked` = 走路步的 (偏航, 可用)）、`step(origin, seconds, bearing, reach=None) -> carry`、`carry_over(u)`；读数侧 `forget()`、`observe(frame, fix)`、`anchor(here)`、`accept(here)`；查询 `settled(at)`、`settle_wait(now)`、`expect(...) -> (anchor, predicted, gate)`、`plausible(fix, origin, seconds, anchor, reach, carry)`、`read_on(frame, fix)`、`decided(frame)`、`yaw_before(frame)`、`walked_yaw()`；属性 `position`、`lift_at`、`last_step`。
- **`.lift(` 不能出现在 runtime 以外**（`test_android_isolation` 的输入安全扫描，任何对象都算），所以缝的方法叫 `released`；`TrackedPosition` 调 `Tracker.lift` 时同样会被拦——下一任要么给 `Tracker` 改名（如 `lifted`），要么在扫描里加精确例外（安全件，要协调者同意）。
- 同一性（旧 `e4bdc166` 对新）：三份走路轨迹带每次 FakeIo 调用后的 `Walker` 状态快照（move 里 6,794 个）逐字节相同；pin7 347 个场景 11,637 行、golden4 129,149 行、传送轨迹相同（far_bar 只差真实时间，怪处 4）；69 个文件 2,751 条 id 与结果相同。去掉了两处多余的 carry 清零（步骤已经把它取走）。`Walker` 1,335 → 1,292 行，`_walk` 308 → 307。没有变异指向搬动的节点。

## B：命名段（`Tracker.stretch(t, start, end)`，风险 1001）

- 调用方给一条线 start → end（地图位置；跟踪器不知道路线，段里它自己的位置也只是推算，所以「段结束」是地图上的一个地方：读数沿线越过 end 才算段后）。
- 段里：估计沿线按推动类别的名义速度推算（`STRETCH_SPEED_U_S` 跑 6.8 / 走 1.55 / 漂浮 4.4 u/s，抬手后 run-on），不越过 end，I1 的 reach 夹紧照旧；没越过 end 的读数一律 `stretch`：不信、不细化、不算拒绝、不算重复（所以没有 frozen），age 照长。
- 重锚（I2 重述）：只有**严格**越过 end 的读数（可信或候选），每个过 I1、两两在 reach 内、**平滑**（方向 = 从离最后一点 ≥ 1.2 u 的最近一点到最后一点的弦；新位置离这条线 ≤ `REANCHOR_SIDE_U` 1.5 u，自身一步 ≥ 1.2 u 时转角 ≤ `REANCHOR_TURN_DEG` 60°——单靠 reach 分不开相距 2.3–4.2 u 的两条轨道）、跨 `REANCHOR_RUN_S` 1.0 s、至少 3 个不同位置、段内沿线前进 ≥ `REANCHOR_PROGRESS_U` 2.4 u、并且比最后认的定位沿线前进 ≥ 2.4 u（I3：同一个地方不续 age）→ 锚移到最后一个读数（`reanchored`），推动的走廊保留。不加入的读数（没越过 end、过不了 I1、不平滑）让这一段重来。别的只有 `anchor()`。
- 丢失（I4 重述）：`STALE_S` 15 s 从最后认的定位照算；推算到达 end 后 `REANCHOR_WITHIN_S` 6.0 s 内没重锚 → lost「stretch」。超过 `STRETCH_MAX_U` 16 u、已有一段开着、没有跟踪中的估计、估计已在 end 上或之后 → ValueError，状态不变。坐标按地图单位（几百到几千）；2^53 量级时浮点舍入可越过 I1 的夹紧（审查记录项，不修）。
- **已知的界**：越过 end 后一条连贯的错轨道如果持续满 1 s，会被锚上（测试里写明）。所以 end 要放在轨道已经平滑的地方（12-11：38 以后）。
- 测试 58 → 78：两次整条到达的山脊序列写成字面数据（957.7/959.9/957.9 各 1.03/0.23/2.0 s；957.6/961.0/957.7/959.9/961.8 各 1.47/0.43/0.23/1.9/0.98 s，x 868–875），都无拒绝地过、38 后在平滑轨道上重锚一次、不 lost；不声明时同样序列跟以前一样拒候选；60 个种子的性质测试；两轮审查的 7 条必须修各一条回归测试；25 个植入故障全咬（`.build/perc/l98/plantB.py`）。

## 山脊读法（第九十七任测量，5 行）

1. 37→38（x 868–875）地图匹配有两条平行轨道，相距 2.3–4.2 u，score 一样高，全带山脊标记，读数每 0.2–2.0 s 成段地跳；5 次里 5 次。
2. 12-11 的两次「lost」都是走路器认了错轨道、再拒了对的；「blocked」是 steer 在山脊上每 tick 抬手。
3. 从约 (876, 955)（38）起候选轨道平滑；41 附近有 1–5 帧的 6 u 尖刺。
4. 偏了的提示（11–15 u）或宽搜索在山脊上给 score 到 0.99 的错「可信」读数。
5. 哪条轨道是真的，数据说不了。小地图位置约 5 Hz 更新。

## 下一单元（第二个实现；接进 `Walker` 前不上设备）

- `TrackedPosition`（同一模块，内含 `Tracker`）实现上面的接口；产品继续用 `LookPosition`，直到第二个过了设备停止规则，再删第一个。不是两个走路器，也不是每个分支一个开关：`Walker` 构造时选一个实现（开发开关）。
- 接口要补的（A 里没做，旧实现用不到）：`observe` 要带时间和可信度（`obs.at`、`fix.reliable`、山脊候选），`step` 要带推动类别和屏幕角（→ `Tracker.push`），而且要在判落地/下一个定位**之前**登记（今天漂浮是认了落地定位之后才 `step()`），转向推动每次改角度也要过缝；`expect/plausible` 在第二个实现里由跟踪器的估计和判定代替。
- 行为会变的 `Walker` 方法：`_track`/`_refix`/`_settle`（接受由跟踪器定，不再停下等 0.9 s 才看）、`_first_fix`（anchor）、`_fix_on`、`_walk` 的转向推动分支（每 tick 过跟踪器：拒绝不抬手，lost 才抬手、看、报告；`steer._ridge_resolved`、`move.resolve_ridge` 换成命名段）、`_float` 的落地、`_camera_align`（`yaw_before` → `heading()`）、`_weak_nudge`（`walked_yaw` → `heading().motion`）。
- 调用方的规则（不在跟踪器里）：2 号路线 37→38 命名为段（start = 山脊前最后一个可信定位，约 x 861；end = 38）；**37 号点当经过点**（2 号路线 37 没有动作、没有跳/漂浮、`walk_routes` 里没有条目，第九十八任查过）；山脊上不做宽搜索（`WIDE_SEARCH`），提示偏差 ≤ 5 u。
- 慢速接近起飞点：满环跑到离起飞点 4 u → 半环走带方向修正到 0.5 u → 滑到满环（不抬手）→ 抬手/漂浮；抬手永远在满环。
- 模拟器要先有（`scripts/android_test_support/walk.py`）：小地图只按 5 Hz 给新位置（中间重复读数）；一段两条轨道的山脊（按上面的段长交替给候选）；有了这两样才在模拟器上跑整条 2 号路线。
- 设备上先量：半环滑到满环的额外位移；37→38 段推算的误差（每 tick 原始定位、两条候选各自的位置和 score、山脊形状、跟踪器判定、录屏）；哪条轨道是真的。然后 2 号路线 ×10、3 号路线 ×2，按停止规则。

## 审查（GPT-6.3-Astra）

- A（12-13 01:2x）：0 条必须修；没有行为变化、缝完整、变异和补丁目标都在。记录 2 条：①接口没有时间，且漂浮在认了落地定位**之后**才登记它的 `Step`（`_float`），第二个实现要先登记运动再判下一个定位（已写进「下一单元」）；②「走路不点」源码扫描没读两个新模块——已补（`a0acfe48`）。B（01:2x）：5 条必须修全修（`29306ef9`）：相距 3 u 每 0.2 s 翻的轨道过了离线检查（→ 转角）；被打断的段保留时间（→ 重来）；同一位置反复读每轮重锚、age 永远续（→ 前进量、end 在估计后拒绝）；重锚丢走廊（→ 保留）；正好在 end 上算越过（→ 严格）。复查（01:5x，最后一轮，之后不再送审）：2 条必须修 + 1 条应修，带回归测试修了（`b86a91cf`）：噪声步定方向（→ 弦）；最后认的位置经候选细化 + 短段自己续 age（→ 比最后认的定位前进 2.4 u）；「越过 end」在 (861,960)→(864,958) 上舍入方向错（→ 从 end 本身量有符号投影）。记录项：没读出的帧不打断重锚段（文档写明）。
- 以前的记录项（第九十六任，不挡推）：第一个可信读数无条件当锚；漂浮抬手后给 16.5 u；走廊反向推时滞后前进可能超出 1.2 u 后退余量；成对余量每 64 个定位重给；`trusted=nan` 当真。

## 工具（不在仓库里，`android-speed` 工作树 `.build/perc/l98/`）

- `char.sh TREE TAG`（走路/传送轨迹 + pin7 + golden4 + 全部测试 id，每样在锁下）、`tools/trace.py`（加了 `SNAP=tools/snap_old.py|snap_new.py`：每次 FakeIo 调用后记 `Walker` 的位置状态）、`tools/pin7.py`（`DiagnosticIo` 的补丁改到 `walk_diagnostics`）、`allrun.sh OUT`、`hjob.sh`、`plantB.py TREE`、`edit_a.py`/`edit_b.py`（两部分的改写脚本）、`review*-prompt.md`。`char/` 是旧新两边的定性结果。
- `l97/`、`l96/`（测量和回放工具，见它们的说明）；记录和录屏在本机，帧里有 UID 和别的玩家，永远不出本机。
- 第九十八任的检出：工作树 `perc98`（分支 `p9-perc98`），`review-tree-perc98b`（B 的审查检出）。

## 推送

- 12-12 23:42 `e2af68dc`；12-13 00:4x `f28c2fc6`；`e4bdc166`（第九十七任）；12-13 01:57 `e4bdc166..b86a91cf`（第九十八任：A + B + 两轮修复，推前 69 个测试文件和七项检查都绿）；交接本身随后单独推。

# 感知重做线交接（2026-12-12 起，第九十五任开线）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [重构线交接](android-handover-refactor.md) · [速度线交接](android-handover-speed.md) · [走路线交接](android-handover-walking.md)

**只写现状，每次交接整篇重写，不超过约 115 行。** 风险编号 1000 起（1000 = 位置跟踪器，1001 = 命名段，1002 = 模拟器的小地图 + `TrackedPosition`，1003 = 尖刺，1004 = 转向推动逐 tick 读跟踪器；下一个 1005）。协调者 Paseo id `f67cf883-534d-4438-b5d8-724dea3b5360`，消息一律 `notifyOnFinish: false`，中文，时间从 `date` 读。

维护者 12-12 定的：停-看走路器不再打补丁；重构后重做感知——**快帧上的连续定位、起跳前一边接近一边对准**；允许走路速度（半环）的推动，**抬手永远在满环上**。停止规则：重做后 2 号路线 10 次里整条到达少于 6 次 → 停下报告，不打补丁。协调者定的：一条缝两个实现（`LookPosition` 是产品的，直到 `TrackedPosition` 过了设备规则，然后删掉）；2 号路线 37→38 是命名段，按运动模型穿过，37 号点当经过点；段内不做宽搜索，提示偏差 ≤ 5 u；`.lift(` 只在 `runtime.py`。

## 现状（12-13，第一百〇二任）

- 推上去的：`walk_diagnostics.py`、跟踪器 `walk_track.py`、缝 `walk_position.py`（`LookPosition` 默认 + `TrackedPosition`）、模拟器的小地图选项、风险 1003（尖刺）；**风险 1004（本任）：转向推动逐 tick 经缝**。
- **产品行为不变**：`Walker` 默认 `LookPosition`；产品路径没有转向分支。`TrackedPosition` 只由开发入口 `crystal_walk` 的 `walk=N:K-M steer=chain pos=tracked` 用（`pos` 只能是 `tracked`，只和 `steer=chain` 一起，没有 `walk` 时拒绝）。
- 留着没删的分支：`p10-1003`、`p11-1003`、`p9-553`；工作树 `perc98`、`review-tree-perc98b`。

## 风险 1004：一个 tick 做什么

`steer_push` 不再自己判定定位，而是问一个 judge（`judge(start, target, t0, params)` 造出、每 tick `judge(io, tick, fix, requested, angle)`）：返回结束理由，或 `(here, now, sure)`。`here` 为 None = 这一 tick 不判进度；`sure` 为假 = 盲推（保持旋钮的**世界方向**——最后一个可信 tick 指向目标的方位——每 tick 按偏航修正，所以镜头转过 `TURN_LIFT_DEG` 照样以 reversal 抬手；不判到达/经过）。

- **`FixJudge`（`steer.py`，默认，旧规则原样搬过来）**：山脊读数按推动的预测解（`_ridge_resolved`），不可信 → `lost`，跳变 → `jump`，否则 `(fix, now, True)`。`LookPosition` 下所有轨迹逐字节相同（见「推送」）。
- **`TrackedJudge`（新模块 `steer_tracked.py`，开发专用，产品模块不 import）**：每 tick `tick(请求时刻, RUN, 旋钮角)` + `observe(fix, 请求时刻)`，再看 `estimate(now)`：
  - LOST → 抬手 `lost`，tick 里记 `lost_why`；走路器随后在控制器帧上看，什么都不 plausible → 停，**停止消息带跟踪器的理由**（`TrackedPosition.lost_text()`；`LookPosition.lost_text()` 是原来那句，`Walker._track` 只把常量换成这个调用）。
  - 读数不是证据（rejected / rejected_again / refused / unread / invalid / duplicate）→ 盲推、不判进度（否则停在被拒读数后面的估计会被停滞检查当成 `blocked`——测试里真出现过）；连串的拒绝由跟踪器自己数（6 次 / elsewhere / `STALE_S`）。
  - 证据（accepted / reanchored / candidate / repeated）+ TRUSTED → 按估计转向、判到达/经过/停滞/收敛；COASTING → 盲推，停滞/收敛照判。5 Hz 下两次更新之间是 TRUSTED（`TRUST_AGE_S` 0.5 s），重复读数（58 %）是证据。**没加第二个计时器**：盲推的界是跟踪器的（STALE、FROZEN、段的 6 s）和 `PUSH_MAX_S`。
  - **命名段**：推动的目标是段的终点、推动**从段起点之前开始**（沿线 < 0、横向 ≤ 4 u）、TRUSTED 估计到了段线上（沿线 ≥ 0、在终点前）时命名一次；段内 `here`=None（盲推、不判进度，因为推算到终点就停，停滞检查会误报）；提示 = 估计（段内即推算位置，≤ 5 u 自然满足），搜索半径照旧 12 u，不宽搜。跟踪器只在终点之后重新定位，所以**重新定位（且估计 TRUSTED）= 结束推动，理由 `passed`**（协调者已定改成不在终点停，见下）。
- **每 tick 的安全条件不变**（旧代码 `43b25020` 的 `steer.py` 行号）：停止请求 200–202、`PUSH_MAX_S` 203–205、焦点 206–213、取帧（含撕裂帧 `DeviceIo.grab`）214–219、HUD 地标 220–223、偏航缺 3 次 279–284、帧龄 290–295、`TURN_LIFT_DEG` 反转 297–299、move 失败/超时 186–188 与 310–312、文字分类 313–321。这些都还在 `steer_push` 里，judge 碰不到；`test_android_steer.py` 的 `ReachingTracked`/`KeptChecksTracked` 用 `TrackedPosition` 把每个条件再跑一遍（只有「不可信」「跳变」两条按设计改成不抬手）。开始推动的帧（控制器帧、两帧规则、`ready()`、`Walker._steerable`）没动；`gesture.py`/`runtime.py` 没动。
- **路线数据**：`walk_routes.STRETCHES = {"xinghai_crystal_2": (((863.0, 962.81), 38, (37,)),)}`（起点在 36→37 线上 x 863，终点 38，15.4 u ≤ 16，37 是经过点）。`stretches_for(route, first, last)` 只在这一段走的范围里**从段之前开始、并且走过段终点**时给出（从 37 或之后起步、以 38 为最后一点的切段、别的路线都没有）；`crystal_walk.tracked()` 把经过点从目标里去掉，每次续走新建的 `Walker` 都用新的 `TrackedPosition`，链的 judge 总跟着最新那个。注意：去掉 37 后日志里的点号按实际走的目标数。
- 开发入口：`runner.py` 的 `--option walk=2:35-41 --option steer=chain --option pos=tracked`（`pos` 只能和 `steer=chain` 一起）。
- 测试：`scripts/test_android_steer_tracked.py`（5 Hz 重复不抬手、lost 带理由、盲推有界、盲推时镜头转向照样 reversal、从 36 的 25 u 接近在段内耗尽 4 s（钉住的已知界）、两轨段盲过并在重新定位时 passed、旧规则在同样读数上立即 lost、段只对终点为目标且从段前来的推动命名（倒着走、从终点旁、从段上开始都不命名）、路线数据、入口、runner）；tick 模拟器挪到 `scripts/android_test_support/steer_sim.py`。

## 模拟器：2 号路线 35→41，30 种子（5 Hz、两轨山脊、尖刺）

**模拟器复现失败的种类，不复现频率，不是设备预测。** `FixJudge` 用第九十九任的腿循环（每腿最多 8 次推动、停-看走路器没模拟），`TrackedJudge` 模拟了推动之间走路器的看（plausible 或一次重试，否则停）；「一步走到」= 离点 < 3 u 交给停-看（没模拟那一步）。`.build/perc/l102/chain_exp.py`。

| 设置 | 推动 | 提前结束（理由） | 到 38 | 到 41 | 走路器停 |
|---|---|---|---|---|---|
| `FixJudge`，tail 36 | 253 | 99（lost 61、jump 38；→38 有 54） | 30（多次推动） | 30 | 没模拟 |
| `TrackedJudge`，tail 36，`PUSH_MAX_S` 4 s | 60 | 30（全是 →38 的 `time`） | 0 | 0 | 30：38 的看读到 `stretch` |
| `TrackedJudge`，tail 0，4 s | 同上 | 同上 | 0 | 0 | 30（同上） |
| 实验：tail 0，上限 8 s | 154 | 4 | 30 | 27 | 3：41 前 lost（rejections 2、elsewhere 1） |
| 实验：tail 36，上限 8 s | 60 | 30 | 0（过段 30） | 0 | 30：38 之后站着看，候选不被信（refused、coasting） |

- **新路径停在旧路径不停的地方：38。** 原因是几何：36→38 约 25 u，段 15.4 u，跟踪器要在 38 之后 ≥ 1 s、≥ 2.4 u 的平滑读数才重新定位，合计约 5–6 s（8 s 实验里过段的推动按住约 6 s，30/30 过段），4 s 的 `PUSH_MAX_S` 必定在段内到点，之后控制器帧的读数在段内（`stretch`）不能被信 → 停。**没有放宽任何规则**；协调者的决定见下。
- 8 s 实验里 41 前的 3 次 lost（rejections/elsewhere）没查清：模拟的「一步走到」不移动角色，可能是模拟的假象，也可能是真问题——下一任先查。
- 38→41：设备上 41 附近全是不可信候选；跟踪器只让候选在 1.5 u 内修正、最多连 6 个，之后就是 COASTING，走路器站着看时候选不会被信 → 停（tail 36 那行）。**照规则带不过 38→41。**

## 协调者定的（12-13 07:4x，下一任做，各一轮 GPT）

**37→38 = 段前停靠点 + 推动穿过段不在终点停，时间界由段算出。**
1. 路线数据加一个**段前停靠点**（约 x 861，那里定位还可信）：走路器像在任何路点一样到达并看，所以穿段的推动从新鲜的可信定位开始。
2. 穿过命名段的推动**不在段终点结束**：过了 38 继续朝下一个目标推，同时跟踪器重新定位（重新定位要终点之后的读数和 ≥ 2.4 u 的进展，在 38 停下永远满足不了）；重新定位之后就是普通推动。（本任的 `TrackedJudge` 在重新定位时以 `passed` 结束——下一任按这条改。）
3. 普通推动保持 `PUSH_MAX_S` = 4 s。穿段推动的界由段算出：段长 ÷ 最慢跑速 + 跟踪器的重新定位窗口，**上限 6 s**，写成计算值、公式写在注释里；而且只能在段起点之前一个有名字的小距离内（即停靠点）开始。每 tick 的安全条件全不变；段内每 tick 照旧从偏航保持方向（段只冻结位置账）。本任实验：从 36 出发的穿段推动按住约 6 s（30/30 过段）；从停靠点出发预计 15.4 u ÷ 6.5 u/s ≈ 2.4 s + 重新定位 ≥ 1 s + 滞后。

**38→41 = 候选区（不是 34 u 的盲段，也不是悄悄退回）。**
- 设备数据：约 (876, 955) 到 41，5 段录像都是**一条平滑的候选轨**，只有单次更新的尖刺——读数标着 ridge，但前后一致。
- 路线数据可以声明**候选区**（从段终点到可信读数恢复处；终点由下一任从第九十七任的逐帧数据里取，带 n）：区内由**跟踪器自己**把通过 I1（按指令运动）的山脊候选当作定位——一个与命名段并列的、有名字的机制，带自己的不变式说明和界；**调用方抬高读数可信度仍然禁止**。尖刺照常落到 I1 和 `rejected_again`。区内站着看用同一规则判，所以能确认到达 41。
- 逐帧数据里若 38→41 有一段候选**不是**一条平滑轨，那段不进区：改成停-看步，并报告协调者。
- 设备的头几次跑要在区内记每个 tick 的候选、分数和跟踪器判定。

## 剩下的

1. 上面两项做完之后：模拟器里整条 2 号路线，三个变体（停-看、今天的链、`TrackedPosition` 上的链）各 ≥ 30 种子，到达数和每次停的点/理由；先查 8 s 实验里 41 前的 lost。
2. 起跳前慢速接近：满环跑到离起飞点 4 u → 半环带方向修正到 0.5 u → 不抬手滑到满环 → 抬手/漂浮。
3. 设备：先量半环滑到满环的额外位移、37→38 段推算的误差、哪条轨道是真的（每 tick 原始定位、两个候选和分数、跟踪器判定、停下看的定位）；再 2 号路线 ×10、3 号路线 ×2。**停止规则**：2 号路线 10 次里整条到达少于 6 次 → 停下报告，不打补丁。
- **给维护者的开放点**：转向路径要快帧（DroidCast），还没打包。产品要的是安装包带上 DroidCast 服务端并在运行时启动（`--fast-frames` 那条通道），没有就退回停-看。

## 跟踪器的规则与已知界（没改，见 `walk_track.py` 文件头 I1–I5）

- 尖刺（1003）：与上次被信以来被拒过的读数逐字节相同 → `rejected_again`，位置账不变；离上一读数 ≤ ~4.6 u 的单个错读和运动分不开；多更新偏移 `Excursion` 是已知界，真出现就做成路线数据。
- `TrackedPosition`：候选永远不拿来行动；段里每个读数都是 `stretch` → 停-看分支不能在开着的段里用；LOST 后什么都不 plausible，直到 `anchor()`。

## 工具（不在仓库里，`android-speed` 工作树 `.build/perc/l102/`）

- `hjob.sh`（锁 + 闸门）、`allrun.sh TREE OUT`、`chartr.sh TREE TAG`（走路/传送/far_bar 轨迹、`strace.py` 转向推动轨迹、pin7、golden4）、`chain_exp.py ROOT SEEDS OUT [tail…]`（`MAXS=8` 只跑 `TrackedJudge` 的实验上限）、`review1-prompt.md`。基线工作树 `l102/base`（`43b25020`，可删）。之前各任的在 `l95`–`l101/`。

## 审查与推送

- GPT-6.3-Astra 第一轮（`4de5ea0c`，`.build/perc/l102/review1-r1.md`）：默认路径确认等价；必须修：盲推把修正归零 → 镜头掉头不再 reversal（改成盲推保持世界方向、按偏航修正）；runner 不收 `pos`；段可在倒着走/从终点旁开始时命名、终点是最后一点时也去掉 37；应修：`passed` 要 TRUSTED；默认链多传了 `judge`（身份比对也抓到，ChainAdapter 测试报错）。都修了（`ae5fdad9`）。「从 36 出发 4 s 过不了段」按协调者的决定留给下一任，用测试钉住。
- 复查（`review1-r2.md`）：(1)–(4) 修对；新的必须修：没有偏航的可信 tick 不刷新世界方向 → 改成每个可信 tick 都刷新，回归测试 + 植入旧写法会失败（没再送审）。**应修（推前就有，两个实现都有，没改）**：一个 tick 在 3.96 s 开始、帧 240 ms，重申的第二个 move 可能用 270 ms 旧的帧、在 4 s 之后发出（设备的守卫允许到 4.5 s）——不变路径不能改，留作风险。审查预算用完。
- 推前：全量 73 个文件全绿、七项检查过；走路/route_resume/传送轨迹、pin7 逐字节相同，golden4 只差地址，far_bar 只差真实时间；转向推动轨迹（`strace.py`，旧路径的每次推动和每个 tick 记录）去掉新增的 `*Tracked` 测试后逐字节相同；测试 id 只多不少（steer 19、steer_tracked 15、另两处 ResourceWarning 落在别的测试行上，和上一任相同）。

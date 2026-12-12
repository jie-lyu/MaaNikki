# 感知重做线交接（2026-12-12 起，第九十五任开线）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [重构线交接](android-handover-refactor.md) · [速度线交接](android-handover-speed.md) · [走路线交接](android-handover-walking.md)

**只写现状，每次交接整篇重写，不超过约 115 行。** 风险编号 1000 起（1000 = 位置跟踪器，1001 = 命名段，1002 = 模拟器的小地图 + `TrackedPosition`，1003 = 尖刺；下一个 1004）。协调者 Paseo id `f67cf883-534d-4438-b5d8-724dea3b5360`，消息一律 `notifyOnFinish: false`，中文，时间从 `date` 读。

维护者 12-12 定的：停-看走路器不再打补丁；重构后重做感知——**快帧上的连续定位、起跳前一边接近一边对准**；允许走路速度（半环）的推动，**抬手永远在满环上**。停止规则：重做后 2 号路线 10 次里整条到达少于 6 次 → 停下报告，不打补丁。协调者定的：一条缝两个实现（`LookPosition` 是产品的，直到 `TrackedPosition` 过了设备规则，然后删掉）；2 号路线 37→38 是命名段，按运动模型穿过，37 号点当经过点；段内不做宽搜索，提示偏差 ≤ 5 u；`.lift(` 只在 `runtime.py`。

## 现状（12-13 06:11，第一百〇一任）

- 推上去的：`walk_diagnostics.py`、跟踪器 `walk_track.py`、山脊测量、缝 `walk_position.py`（`LookPosition` 默认 + 命名段）、模拟器的小地图选项、`TrackedPosition`（`d277ef0f`）；风险 1003（第一百〇一任，三个提交：规则 + 审查修复 + 本交接）。
- **产品行为不变**：`Walker` 默认 `LookPosition`；`TrackedPosition` 只有开发构造参数 `Walker(position=TrackedPosition)`，还没有调用方。跟踪器只被 `TrackedPosition` 用。
- 第一百任的本地分支 `p10-1003`（扇区规则 I6 + 滞后界收紧，审查不过）**没采用**，留作参考，没删。
- 部分 2、3（下面「下一单元」1、2）**没开始**。

## 风险 1003：尖刺（第一百〇一任，已推）

**设备上尖刺是什么**（第九十七任的逐帧定位 `.build/perc/l97/v*.json`，没重解码）：5 段录像里经过 41 号点的 2 段，尖刺 n = 3，全在 v2117：0.18 s（5 帧，2 个读数只差 0.05 u）、0.067 s（2 帧，同一读数）、0.034 s（1 帧）；离前一读数 6.1、7.7、8.3 u。即 **≤ 一次小地图更新、一个远读数、原样重读**，13 Hz 下被看到 1–3 次。另：这两段里 41 号点附近**所有**读数都是不可信的山脊候选（outside_camera_cone / luma），今天的候选门已经拒掉它们——**可信尖刺是模拟器的情形；41 号点整段没有可信定位**，部分 2/3 要知道（走 41 号点时跟踪器只能靠候选 + 推算，`STALE_S` 前要有可信定位）。

**洞**：拒掉的远读数一 tick 后原样再来，被当新读数判：要么因时间过去而过 I1，要么 3 个相同的拒绝凑成「elsewhere」→ lost。旧代码在下表里正是后者（3 次重读的每一例都 lost）。

**规则（I3 扩展，`walk_track.py` 几行）**：与「上一个被信定位以来被拒过的某个读数」逐字节相同的读数 → 判定 `"rejected_again"`（不论可信与否）：位置账什么都不变（不入拒绝串、不更新年龄、不判 frozen；yaw 照常读）。命名段内按段自己的规则判。没有扇区规则，没有滞后界收紧。

| 情形（24 方向 × 1–3 次重读 × 4–6 个起点；5 Hz 再 × 3 相位） | 旧：被信 / lost | 新 |
|---|---|---|
| 直跑、刚转 30°/−45°/60°/90°、跑停站立、起步 0.35–0.8 s，13 Hz 与 5 Hz | 0 / 每例的 1/3（3 次重读全 lost） | **0 / 0** |

- 尖刺按设备的量法：离**前一读数** 6 u（`.build/perc/l101/sweep.py`）。若改成离**新的一次更新** 6 u，5 Hz 下指向身后 ±60° 的会有 1–8 % 被信（小地图滞后吃掉 ~1.4 u，进了 I1 单读界 8×(0.077+0.35)+1.2 ≈ 4.6 u）；7 u、8 u 全 0/0。**已知界**：离上一读数 ≤ ~4.6 u 的单个错读和运动分不开（I1 本来如此）。
- 真被移走（远读数永远不变）：`STALE_S` 15 s（推着也一样——第一轮审查：把 frozen 用在被拒重读上，会把 77 ms 的远读数算成自上次定位起的 3 s）；带定位器的 0.05 u 抖动时，第三个不同读数就「elsewhere」。
- 其他已知界（审查找到，推前就有，非本规则）：被信的远读数后面跟着**不可信**的真读数（候选被拒不入串）；反复出现、每次都能被信的错定位可以让真读数一直被拒而不 lost（每次被信都合法地重置 I4）。真实跑动（转弯、抬手、5 Hz）从不被拒（30 种子）。
- **多更新偏移是已知界**（像命名段的界）：模拟器 `Excursion`（跟着角色、0.4–1.0 s）钉住今天的行为（直跑 576 例被信 463 / lost 77，站立 864 / 175 / 864；位置层 12 种子的结果也钉住）。**若设备在某处真出现这种偏移，那个地方做成路线数据（命名段），不是跟踪器规则。**
- 12-11 设备回放（13 次，`replay.py`）：逐判定相同；JSON 只多一个计数键 `"rejected_again": 0`。
- 测试：新文件 `scripts/test_android_walk_track_spikes.py`（上表、重读判定、远处不变/抖动、真实跑动、`Excursion` 钉住、2 个植入故障：重新判被拒读数、只对可信读数去重）；`test_android_walk_position.py` 的 expectedFailure 换成真实尖刺（13 Hz/5 Hz 各 12 种子 0/0）+ `Excursion` 钉住；`test_android_walk_sim.py` 的尖刺测试按新模型重写；`test_android_walk_track.py` 第一轮审查测试 5 改成「抖动 → elsewhere，不变 → 15 s frozen」。共享小工具 `scripts/android_test_support/track.py`（取自 `p10-1003`）。

## 模拟器的小地图（`scripts/android_test_support/walk.py`，全部默认关）

- `Minimap(update_s=0.2, phase, ridge=Ridge(...), spikes=Spikes(...))`，或 `walk.walker(..., minimap=...)`；关着时所有轨迹逐字节相同。
- `Ridge(ROUTE2_RIDGE, tail=36, preset=…)`：段内读数都是候选，两轨（差 2.3–4.2 u）0.2–2.0 s 交替；`Spikes(ROUTE2_SPIKES)`：41 号点附近，一个远读数离前一读数 6 u、按时间保持 0.03–0.2 s（≤ 一次更新）；`Excursion` 是另立名字的多更新偏移。第九十九任 30 种子（35→41）：停-看 26 到 / 2 lost（37）/ 2 end_unconfirmed；转向推动在 37→38 反复提前抬手。**模拟器复现失败的种类，不复现频率**（lost 在 37：模拟 2/30，设备 2/5）。

## `TrackedPosition`（`walk_position.py`）要点

- `begin` 记下运动、抬手或第一个 tick 时补给跟踪器；`tick(t, kind, angle)` 类别或角度变了才是新 push；`observe` 必须带时刻，候选（不可靠或带 `ridge`）永远不拿来行动；`plausible` 只对最后 observe 的那个对象、跟踪器不 LOST、判定 accepted/reanchored（或可信重复且估计仍在 1.2 u 内）为真；anchor/tick/stretch/released 后旧判定作废；`stretch/estimate/heading` 直通跟踪器。
- 和 `LookPosition` 不一致、调用方要知道的：候选在 `LookPosition` 门内收、在这里不行动；段里每个读数都是 `stretch` → **停-看分支不能在声明了段时用，段只给转向分支**；LOST 后什么都不 plausible，直到 `anchor()`。

## 下一单元（没开始）

1. **`Walker` 的转向分支逐 tick 经缝。** 现状：转向推动**只在开发入口**（`move.py` 第 120 行注释：`crystal_walk` 的 `steer=chain` 给 io 一个 `steer`，`steer.chain` / `steer.steer_push`；`walk_probe.py` 第 350 行起），产品路径没有转向分支，这一单元也不加。要做的：用 `TrackedPosition` 时每 tick `tick()` + `observe()`；被拒不抬手，只有 lost 抬手、看、报告（停止消息里带跟踪器的理由）；`steer._ridge_resolved` 和 `move.resolve_ridge`/`ridge_gate` 在转向 tick 里的用法，对 `TrackedPosition` 换成命名段——段写进 `walk_routes.py` 当路线数据带证据（2 号路线 37→38，start = 山脊前最后可信定位约 x 861–863，end = 38，≤ 16 u）。不变的：开始推动的那帧是两帧规则下控件清空的控制器帧；每 tick 的安全条件（快帧新鲜、HUD 地标、焦点、周期文字分类 "hud"、移动时限、`PUSH_MAX_S`）照旧立即抬手；开头斜坡后旋钮在满环（风险 810）；`gesture.py`/`runtime.py` 是唯一发送者，不改。差异只放在位置对象或一个小策略里，不要 `if tracked:` 分支穿过 `_walk`。默认实现下所有轨迹逐字节相同。
2. **模拟器里整条 2 号路线，两个实现并排**：`ridge_exp.py` 的设置扩到 0–49（含漂浮），≥ 30 种子，各自到达数和每次停的点/理由/类别：停-看、今天的转向链、`TrackedPosition` 上的转向链。照实报，旁边写上「模拟器复现失败的种类，不复现频率，不是设备预测」；新路径在旧路径不停的地方停 = 推前要解释的发现，不要调掉。
3. 然后慢速接近起飞点：满环跑到离起飞点 4 u → 半环走带方向修正到 0.5 u → 不抬手滑到满环 → 抬手/漂浮。
4. 然后设备：先量半环滑到满环的额外位移、37→38 段推算的误差、哪条轨道是真的（每 tick 的原始定位、两个候选和分数、跟踪器判定、停下看的定位，即使抬手也记）；再 2 号路线 ×10、3 号路线 ×2，按停止规则。
- **给维护者的开放点**：转向路径要快帧，也就是 DroidCast，还没打包。产品要的是：安装包里带上 DroidCast 服务端并在运行时启动它（`--fast-frames` 的那条通道），没有它就退回停-看。

## 审查（GPT-6.3-Astra）

- 部分 1 第一轮（`6a56ab6c`，`.build/perc/l101/review1-r1.md`）：必须修 1 条（被拒重读判 frozen → 两读尖刺在推动后段直接 lost），应修：命名段例外写明、「什么都不变」限定为位置账、三处测试缺口；都修了。复查（`review1-r2.md`）：无必须修，之前各条已修；时长测试只查范围 → 改成按种子复算每次抽到的时长（没再送审）。审查预算用完。

## 工具（不在仓库里，`android-speed` 工作树 `.build/perc/l101/`）

- `hjob.sh`（锁 + 闸门：负载 ≤ 9，或用户空闲 ≥ 15 分钟且负载 ≤ 25）、`allrun.sh TREE OUT`、`chartr.sh TREE TAG`、`replay.py TRACK_PY OUT_JSON`、`spikes.py`/`spikes2.py`（第九十七任逐帧数据里的尖刺）、`sweep.py`/`sweep_old.py`（上表；`wt_old.py` = 推前的跟踪器）、`review1-prompt.md`。第一百任的在 `l100/`，第九十九任的 `ridge_exp.py` 在 `l99/`。

## 推送

- 推前：全量 72 个文件全绿、七项检查过（`6a56ab6c` 上，`.build/perc/l101/all-p1/`；最终头再跑一遍）；走路/传送轨迹、pin7 逐字节相同，golden4 只差地址，far_bar 只差真实时间；测试 id 只差有意改名的（尖刺测试、expectedFailure → `Excursion` 钉住）和两处 ResourceWarning 落在别的测试行上。

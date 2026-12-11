# 速度线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md) · [页面线交接](android-handover-pages.md)

**这一份只写现状，每次交接都整篇重写，不超过约 150 行。接手的人读这一份就够了，不用读计划文档；要查某条风险的来历，去计划文档的「风险」一节按编号 grep（800 起是速度线的）。**

2026-12-11 晚第八十二任（速度线第三任）写。协调者的 Paseo id 是 `f67cf883-534d-4438-b5d8-724dea3b5360`：发消息一律带 `notifyOnFinish: false`，用中文，时间从 `date` 读；不确认收到；每次结束一轮之前发一行说在等什么。速度线和走路线、页面线共用设备、重锁和分支 `android-on-upstream`。**不用 Codex**（维护者 12-10：没额度）。

目标：让安卓 agent「看」得快几倍，走路器改成闭环转向，以后能做实时小游戏。第七十七任：快速取帧和设备读取管道（800–804）；第八十一任：转向推动（805、806）；第八十二任：550 的修正、走路器里的链式转向（807）、山脊上的快速定位（808，待定）。

## 分支和提交

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-speed`，分支 `p9-speed`，推到 `origin android-on-upstream`（只快进；推之前 `gh run list -R jie-lyu/MaaNikki` 看 fork，正在跑的一轮上面绝不推）。
- 速度线的文件：`agent/android/fast_frames.py`、`shell_pipe.py`、`look_bench.py`、`steer.py`；测试 `scripts/test_android_fast_frames.py`、`test_android_shell_pipe.py`、`test_android_steer.py`、`test_android_steer_chain.py`（807）。共享文件里动过：`runtime.py` 的截图和 `steered`、`gesture.py` 的 `perform_steered`、`target.py` 的 `_shell`、`walk_probe.py`（`look_bench`、`steer` 分支，`chain_steer`、`DiagnosticIo.steer`）、`crystal_walk.py`/`crystal_route.py` 的 `steer` 参数、`runner.py` 的开关和选项、`move.py` 的 `Walker._steerable` 与发送处的分支（807）以及 `UID_LINE_BOX`/`uid_line_piece`（550）。
- 12-11 21:48 第八十二任推 `a255c2c3..29581e6f`（结果见最后一节）。

## 开发开关（默认都关，产品不受影响）

- **`--shell-pipe`**：设备读取走常驻 `adb shell`（801、802）。
- **`--fast-frames [APK]`**：`AndroidRuntime.look_frame()` 从 DroidCast_raw 取帧（800；APK 不入库不打包，SHA256 `7d10b1ee91fe9be39a9f79eb6ac15616d3c0fa3537066b930316667fb4213b93`，在 `.build/fast-frames/DroidCast_raw-release-1.0.apk`）。快速帧只用来「看」（803）。走路器本身不调 `look_frame`，所以不带 `steer` 时这个开关对走路没有影响。
- **`MaaNikki_AndroidWalkProbe` 的 `steer=noise|leg`**（805，要 `--fast-frames`）：只截图计时 / 两点之间来回的转向推动腿。记录 `android_steer/<时间>/steer.jsonl`。
- **`MaaNikki_AndroidCrystalRoute` 的 `walk=N:M steer=chain`**（807，只能和 `walk=` 一起，要 `--fast-frames`；runner 和 agent 两边都检查）：走路器里普通的地面腿用转向推动，见下面。记录在那次 `android_route/<时间>/`：`walk.jsonl` 每一步带 `steered`（原因、按住秒数、最后的快速定位、tick 数、频率），`steer.jsonl` 有每次推动的每个 tick（定位、朝向、分数、方法、可信、`ridge`）。

## 转向推动的规则（协调者 12-11 19:00；一次推动之内）

- 开始和走路器一步完全一样（控制器帧、`observe`、焦点、无触点、整帧 OCR 是 `hud`、`contacts_clear`、小地图、可信定位和本帧朝向）；只有 `gesture.py` 发（`_steer_steps`/`_steer_move`/`lift`，经 `AndroidRuntime.steered`），`steer.py` 只判断。快速帧不能做开始的帧。
- 按住期间只由快速帧改触点 0 的方向：焦点约每 0.25 s，每 tick HudDuck + 定位（不可信、跳变 → 抬起），约每 1 s 整帧分类须是 `hud`；帧龄 > 0.25 s、取帧失败、朝向连续 3 次读不出、停滞、不收敛、越过、4.0 s → 抬起。抬起后下一张控制器帧按走路器的规则判断。
- 方向 `bearing - yaw + 270` 每帧重算；死区 6°，转速上限 240°/s，大于 100° 的修正先回中心再慢推（8×15 ms）。

## 链式转向（807，`walk=N:M steer=chain`）

- **哪一步换成转向推动**（`Walker._steerable`，每个条件一条测试一个变异）：走路器本来要发一个普通地面步（不是 aim/对准、不带跳、不是 unstuck/edge/stuck、不是正在漂浮）朝一个普通点（没有跳/漂浮、没有等待/按铃、没有边缘跳），离它至少 `STEER_MIN_U` 3 u，不是这次走的最后一点，而且 **`STEER_APPROACH`**（协调者 12-11 21:3x）：下一个点不是跳/漂浮/边缘跳点（起飞点那条腿是走路器的），再下一个点不是漂浮点（起飞点前一个点那条腿也是走路器的：去起飞点的那段从走路器自己到达的位置开始）。
- 推动在同一张控制器帧上、同样的检查之后开始，初始角度就是走路器这一步的角度，上限 `min(4.0 s, 截止时间 - 0.5 s)`；提前抬起量 `CHAIN_RUNON_U` 1.2 u。快速通道没准备好（`steer.ready` 拒绝）→ 什么都没发，这一步照走路器的盲步。
- 抬起后：这一步的秒数 = 推动实际按住的时间（位置门槛 `plausible_distance` 用它，门槛本身没放宽）；在 settled 的控制器帧（抬起后 `SETTLE_S` 0.9 s）上判断（模拟器里在第一张帧上判断时，中间点看起来没到，又推了一次）。
- **交回**：推动的结束原因不在 `STEER_KEEP_REASONS`（到达、越过、超时、不收敛）里 → 这个点剩下的路是走路器的盲步（`Walker._unsteered`）。
- 漂浮：漂浮点、起飞点那条腿和它前一条腿都是走路器的，漂浮永远从走路器自己的对准和检查开始，不从转向的抬起开始。
- 离线：`scripts/test_android_steer_chain.py`（30 条；带拐角的链、起飞、交回、拒绝、过期、门槛、停滞、截止时间、关掉时和以前逐字节相同；19 个源码变异各让对应测试失败）。

## 12-11 晚的设备运行（2 号路线整条 `walk=2:49`，带/不带交替，录屏 `.build/speed/l82/sr/c1-*`、`c3-*`）

| 运行 | 到第 30 点 | 整条 | 推动 / 转向的腿 / 交回 | 结束 | 漂浮（%） |
|---|---|---|---|---|---|
| 带1 21:14 | 107.7 s | — | 21 / 20 / 2 | 31 点前拒绝起跳 | 107 106 111 |
| 不带1 21:17 | 117.5 s | 209.3 s | — | 到达 | 109 103 102 97 |
| 带2 21:22 | 101.3 s | — | 39 / 26 / 5 | 38 点 blocked（那时还没有交回） | 100 102 114 97 |
| 带3 21:29 | 107.6 s | — | 21 / 21 / 4 | 37 点走路器 lost | 106 107 109 97 |
| 不带2 21:33 | 113.5 s | — | — | 31 点前拒绝起跳 | 107 100 101 |
| 带4 21:36（提前一个点） | 121.9 s | — | 15 / 15 / 0 | 31 点前拒绝起跳 | 108 105 111 |
| 不带3 21:39 | 111.2 s | — | — | 31 点前拒绝起跳 | 109 102 110 |

到第 30 点 = 第一个输入到第一次朝 30 点的输入。漂浮 24 次全部 normal；0 次跌落；所有输入设备确认；转向推动 96 次，到达 72，其余 lost/screen/heading/fetch/blocked。dev 的 `walk=` 不接续，所以「接着走」0 次。
- **读法**：链到第 30 点中位 107.7 s 对 113.5 s（约快 5 %），带4 反而最慢（11 次 aim）；停的次数没有变少（带 0/4、不带 1/3 跑完）；漂浮没有变差。短腿本来没收益（第八十一任），长腿省的时间被抬起后的 settle 和山脊上的交回吃掉一部分。
- **31 点前拒绝起跳是冻结走路器的**（走路线风险 551）：29→30 超过一步（6.33–6.93 u > 6.2），第二步 0.4–0.6 s 加惯性停在 30 点过去约 0.8 u，30→31 只剩 2.47–2.72 u，低于半漂浮下限 2.96 u，拒绝（什么都没发）。7 次里 4 次（带 2、不带 2）。
- 带3 第 37 点：交回之后走路器自己的盲步，定位跳 6.9 u、偏离这步方向约 50°（山脊读数，走路线风险 552）；录屏一张中央裁剪：平地在跑，没有掉。

## 没解决的

- **808 山脊上的快速定位**：37–39 点附近控制器帧上的定位全是 `ridge_outside_camera_cone`（分数 0.92–0.996）：`reader.fix` 原样返回「不可信 + ridge 候选」，只有走路器的 `_on_ridge` 用它的预测位置去认。转向的 tick 直接调 `reader.fix`，所以山脊上每个 tick 都不可信（带2 13 次推动第一 tick 就抬；带3 一次推了 30 tick 走到山脊上抬，tick 记录 `ok False, ridge True, score 0.949`）。不是快速帧和控制器帧的差别。可选：tick 用上一个可信快速定位做预测去认 ridge 候选（放宽信任规则，要协调者定）。
- 550 收窄版只放 UID 形状的片段；那段 [120,697,170,717] 在 ping 的位置，若当时读的是带怪字符的 ping（如「46ms·」），新规则不覆盖。转向的拒绝现在记文字形状（数字→9、字母→a、汉字→C），下一次能看出来。
- **漂浮期间用快速帧只看（没做）**：`gesture.float_step` 在发送线程里阻塞整个按住和飞行；那期间取帧只能另开一个只取帧、只存数的线程（不和发送路径共享东西：DroidCast 取帧是 HTTP、不走 adb，但 `fast_frames` 的源对象要先确认能在别的线程调）。验证不改时序：同一批漂浮比较设备确认的按住时长，有无这个线程的差异应在已量到的抖动内。没做的原因是上下文不够，不是不可行。
- 每秒一次的整帧分类仍是 tick 率的主要代价（13 Hz）。

## 下一步（建议，等协调者定）

1. 808 做不做；不做的话，山脊段可以直接排除在链之外。
2. 链在短平腿上没有收益；要看收益应在长直腿多的路线（3 号）上测，或把几个点合进一次推动（经过中间点不抬起，规则要协调者先定）。
3. 漂浮期间快速帧只看（上面）。

## 设备会话和工具（`.build/speed/l82/`，复制后把 owner 里的 lead 82 改成自己的）

- `take.sh`、`release.sh`、`gate.sh`、`trip.sh`、`run.sh 标签 入口 runner参数…`（锁必须是自己的；`SKIP_ACCT=1` 跳过账号检查；`RUN_TIMEOUT` 默认 300）、`rec.sh`/`recstop.sh`、`recloop.sh 名字 段数`/`recloopstop.sh 名字`（连续 170 s 段，nohup 后台）、`hjob.sh 标签 命令…`（离线重任务自己拿锁；**会话中锁在自己手里时不要套它，它会一直等自己**）、`allrun.sh 起 止`（`all/files.txt` 里的测试文件逐个上锁跑）、`tools/chainsum.py 目录|latest`、`tools/near.py 目录 起点 终点`、`tools/table.py`、`tools/sumsteer.py`。
- 例：`RUN_TIMEOUT=480 run.sh c1a MaaNikki_AndroidCrystalRoute --purpose "…" --timeout 420 --fast-frames --shell-pipe --option walk=2:49 --option steer=chain`；回枢纽 `--option look=无界枢纽`。2 号路线整条约 210 s。
- 会话结束读回：`adb forward --list` 空、droidcast 进程 0、`/data/local/tmp` 没有 APK、没有 screenrecord 和 mp4、主机上没有 `adb … -T`（管道结束后几秒才消失，再读一次）。
- 12-11 21:41 释放时角色在无界枢纽（look 成功），大世界 HUD；铃当天已按第一次 + 附加 1 次，速度线不按铃。

## 编号

下一个速度线风险 809，下一个走路线风险 553。

## 推送

- 12-11 21:48 推 `a255c2c3..29581e6f`：推前 56 个 `test_android_*` 文件各自上锁全过（2578 条），四项检查过。

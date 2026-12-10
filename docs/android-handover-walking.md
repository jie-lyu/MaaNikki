# 走路线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的人读这一份就够，不用读计划文档；要查某条风险的来历再去计划文档的「风险」一节按编号找（grep 编号，不要整篇读）。**

写于 2026-12-10 12:4x，第六十一任 → 下一任走路线。协调者 Paseo id `f67cf883-534d-4438-b5d8-724dea3b5360`（发消息一律 `notifyOnFinish: false`，中文，时间读 `date`）；页面线（自己的交接文件 `android-handover-pages.md`）共用设备、锁和分支。

## 分支和提交

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/l31-nameonly`，分支 `p7-nameonly`，交接提交之后和 `origin/android-on-upstream` 一致。
- 第六十一任推了风险 529（`8d19abd6`）、530（`20692c83`）、531 和这次交接。`f788b529` 那轮两个 fork 工作流绿；之后几轮先看 `gh run list -R jie-lyu/MaaNikki --branch android-on-upstream`。
- 没有 Codex（额度用完），等协调者说恢复；自己的测试 + 每个守卫一个削弱检查，然后设备。

## 现在的界限和规则（只列要紧的）

- 漂浮（`agent/android/move.py`）：模型 4.41 × 按住 + 0.37；1.35–2.0 秒任何方向，2.0–3.0 秒只在屏幕上方 30 度以内（先转镜头）；3.0 秒 = 13.60；超出 ≤ 1.0 先沿线走小步（最多 2 步、预测终点在起跳半径里，风险 511/525，12-10 11:52 设备上第一次触发、落地 101%）；落地等 12 秒；落点沿线差 max(2.0, 20%)、侧向 3.0。
- **529 起跳点卡在地形里**：漂浮点自己的步连续 2 次在稳定帧上低于 STALL 阈值 → 沿来路往回试探一步 → 不动：原地跳（摇杆 0.05 朝同一方向、0.6 秒）→ 再试探 → 还不动：停「角色卡在地形里，推摇杆位置不变」（blocked，任务照常读卡片、回枢纽，报告写起跳点点号和坐标）；试探动了：下一个手势与试探方向差 > 60 度就停。每点一次。设备上没触发过。
- **530**：掉水被游戏放回岸上后右下整组按键低 6–7 像素（原因、何时恢复不明），跳跃键模板搜索向下放宽到 +9 像素（`walk_hud.JUMP_DROP_PX`）。顶部那一排快捷图标（商城…换装）是标准界面，左端「›」会收起它：不点。
- **531**：落空是水的漂浮（`WATER_FLOATS` 手标：5 号 14→15、17→18，6 号 13→14、16→17）之前，每一小步按上限 1.4 单位算终点，必须在起跳半径里，否则不走、停。设备上没跑过。
- 526、527、528（`float_cap=` 只能往下调、只和 walk）照旧。
- 选路：`WALKED_ROUTES = (2, 3)`；**5、6 号不加入**，直到 18 号外沿线 19–25（高度 -1.4→-0.6）确认是地面（哪天从对岸看一眼，不是现在）且长按测量做完、漂浮按下面的条件规划得出来。
- 落空是水的漂浮的规划条件（协调者定）：低端（测得的最短 %）× 模型要到地面起点之后，高端仍在地面上，横向 ±10° 也在地面上；做不到的漂浮所在路线不进已走路线。
- 按铃：今天不按。

## 下一任要做的：长按测量 25 次（协调者 12-10 12:3x 批准）

目的：把 3 秒漂浮 81–86% 和 100–104% 两团（第四十二任的 5 次）分成「时间短」和「速度慢」，并给 3.0 秒以上的按住定出范围。
- 入口：开发用的走路探针（`MaaNikki_AndroidWalkProbe`，只在 runner 里，产品、客户端、路线都用不到）的漂浮模式：`--option map=starsea --option hint=X,Y --option target=X,Y --option float=3 --option hold=秒 --option observe=10 --option leash=20`（参数见 `scripts/android/runner.py` 开头和 `agent/android/walk_probe.py` 的 `Params`；`hold` 本身允许到 4.5 秒，**这次只用到 3.9**；触控层和 `FLOAT_MAX_S` 不动）。它在干净 HUD 上决定、发一个漂浮手势、记下主机端每一步的时刻（`timings`），然后只截图 `observe` 秒（遮好 UID、带时间），什么都不再发。
- 档位：3.0（对照）、3.3、3.5、3.7、3.9 秒，各 5 次，共 25 次；每次朝屏幕正上方：先用探针的 `camera=度数` 模式把镜头转到飞行方向（也是只发一个手势），再飞。
- 地点（高度数据找的）：星梦群屿·主岛旁 **(1430.7, 997.4)，朝 195°**：从起点沿线 26 单位、两侧 ±10°，全是单层地面，高度差 ≤ 0.56，没有水、没有边缘。到那里：`look=星梦群屿·主岛`（落在约 (1433.7, 997.4)），用探针普通走一步到起点（`target=1430.7,997.4`，半径 0.5）。目标点 = 起点 + 20 单位朝 195° ≈ (1425.5, 1016.7)。每次飞完用探针走回起点（落点离起点 13–20 单位，`leash=20` 够）。备选：枢纽 (834.3, 1019.1) 朝 330°（更平，0.42，但第三十六任见过 NPC 挡漂浮）。
- 每次记录（离线从存图算，`/tmp/l61/flight.py` 的做法：对每张飞行后的图用 `MinimapReader('starsea').fix(图, 起点, 20)` 求位置和朝向、`walk_hud.score(图,'jump')` 看跳跃键回来没有）：沿线距离、侧向、方向差（飞的方向减计划方向）、滞空时间（抬手到跳跃键模板回来的第一张图；按住期间没有图，从手势开始算要加上按住时长）、抬手后第一秒和之后的水平速度（帧之间的位置差 / 时间差）、三次按键的确认时刻（记录里的 `timings`）、抬手时刻、负载。
- 会话：每次约 20 分钟、拿锁、告诉协调者；照「设备会话」一节。落点离开平地（坡、水、边缘）就停，报告。

## 第六十一任的设备记录（pid 31964、exit-info 16 条始终不变）

1. 11:27–11:41：3 号整条 0 停；walk=3:31-33 float_cap=2.85 没触发小步（冲过 32 号），96%。
2. 11:46–12:00：walk=3:32-33 float_cap=2.85 小步触发 1 次（计划 0.62 实走 1.14），落地 101%。5 号 17→18 一次：对齐步实走 1.39 出了 17 号半径 → 回半径 → 小步 → 按住 2.989，方向 +10°，抬手 0.9 秒时停在沿线 10.9（水里），游戏放回 17 号。飞行分析见计划文档风险 531 和 529 附近。
3. 12:00 回枢纽被拒（530 的状态）；12:16 修好后模板齐，12:17 回到无界枢纽。

## 没解决的问题

1. 漂浮方向误差：17→18 +10°，32→33 +2°、约 +5°；镜头读数稳定、摇杆准、飞行中镜头没转，原因不明。测量里每次记方向差。
2. 风险 522、526、527、529、531 没在设备上真正触发过；原地跳的 0.05 是否在死区里没验证。
3. 530 的下移什么时候恢复不知道；跳跃键的点按位置没改（离图标中心 7 像素，仍在键内）。

## 设备会话和工具

- 每次会话：没有维护者预览的 agent 进程（`android-package*/MaaNikki.app` 下面；脚本自己查、会拒）；拿重锁 `/tmp/maanikki-heavy.lock`（mkdir，owner 写自己，整段持有，结束删掉；第六十一任用 `/tmp/l61/take.sh`）；告诉协调者「拿到」（预计）和「释放」（数字）；每一步前 `.build/tools/l54/gate.sh`（1 分钟负载 < 9）；会话前后和五分钟后 `.build/tools/l54/trip.sh 标签`；结束在无界枢纽。
- 设备脚本：在 `android-on-upstream` 目录 `LOCK_HELD=1 [SKIP_ACCT=1] COUNT=1 RUN_TIMEOUT=330 .build/android/p7/s61-l61/devrun.sh 标签 -- MaaNikki_AndroidCrystalRoute --option "walk=3:0-31" --timeout 300 --purpose "..."`（要求锁的 owner 含 `lead 61 (walking)`：换人复制一份改 owner 文字和 `S`）；用 `l31-nameonly` 的代码。zsh 不拆变量：别用 `set -- $spec` 拼命令。
- 开发选项（结晶路线任务）：`route=2|3|5`、`walk=N:M`/`walk=N:K-M`（K 不能是跳跃/漂浮点）、`float_cap=秒`（只和 walk，2.0 ≤ 秒 < 3.0）、`look=<传送点名>`（星梦群屿·主岛、无界枢纽、星梦群屿·海滩）、`scan=leave`。
- 工具（`android-on-upstream/.build/tools/`）：`l61/hjob.sh`、`l61/suite.sh 测试文件...`（重任务锁包装，owner lead 61）、`l58/crop.py`、`l56/floats.py N`、`l56/walksum.py`。`/tmp/l61/` 下的临时脚本（`flight.py`、`mut.sh`、`pass.py`、`flat.py`、`sea.py`）不保证还在。
- 推送前：相关测试文件（move、route_resume、crystal_choice、walk_hud、account、sticky_name、teleport）、`scripts/android/check_seam.py --base $(git merge-base HEAD origin/main)`、`check_uid_literals.py`（树和 `--commits origin/android-on-upstream..HEAD`）、`check_rust_cfg.py`、`check_cpu_inference.py`（`scripts/android/`，`.venv/bin/python`），`MAANIKKI_UID_DENYLIST=/Users/jie/.paseo/worktrees/0ew1szz5/orange-spider/.build/uid-denylist`；只快进推 `origin android-on-upstream`；推前 fetch/rebase，rebase 后重跑相关测试。

## 12-11 新一天的真实运行（协调者安排谁来跑；照这一段做）

**注意**：在 `origin/android-on-upstream` 最新的代码上跑（风险 520–531 都已推送）。已走路线只有 2、3 号。

- 时间：12-11 本地 05:00 以后（游戏日 04:00 服务器时间重置）。先确认：重锁 `/tmp/maanikki-heavy.lock` 空着（用 mkdir 拿到，整段持有，结束删掉），页面线没有运行在跑，维护者的预览没有 agent 进程（`android-package*/MaaNikki.app` 下面），1 分钟负载低于 9。
- 运行前检查（只截图）：游戏 pid（`timeout 20 adb -s 127.0.0.1:5555 shell pidof com.papegames.infinitynikki`）和 `dumpsys activity exit-info com.papegames.infinitynikki` 的记录数、最新一条；`scripts/android/probe.py --screencap gzip capture --out <目录> --count 2` 截两张；账号检查（`MAANIKKI_UID_DENYLIST` 指向 `orange-spider/.build/uid-denylist`，是维护者账号）；角色在大世界（最好在无界枢纽），没有对话框、没有面板。
- 命令（在 `origin/android-on-upstream` 最新的 worktree 里）：
  `timeout 900 .venv/bin/python scripts/android/runner.py run MaaNikki_AndroidCrystalRoute --purpose "12-11 fresh-day crystal run" --data-root /Users/jie/.paseo/worktrees/0ew1szz5/android-on-upstream/.build/android/runner-data`
  不带任何开发选项。
- 应该看到的顺序：读卡片（尚未召唤摇铃）→ 传送无界枢纽、按当天第一次铃 → 动画 → 传送星梦群屿·主岛 → 最小一档 → 多按一次铃 → 扫描 → 选路线 → 走 2 或 3 号路线 → 再读卡片、报告差值 → 传送回无界枢纽。
- 算成功：runner 的状态是 succeeded，最后卡片星之魄 3/3，结尾在无界枢纽；按铃一共不超过 3 次。选到 2、3 号以外的路线时报告「这次没有走」、回枢纽，状态是 failed，但这是设计好的结果，照实报告。「终点位置未确认」加 3/3 也算成功。「角色卡在地形里，推摇杆位置不变」（529）是最终停，任务照常读卡片、回枢纽，报告里有「卡住的地方：第 N 个点…坐标」：照实报告。
- 要存（都留在这台电脑上，不发出去）：runner 的输出 JSON，`runner-data/logs/android/` 下这次的 `android_scan/<时间>/`、`android_route/<时间>/walk.jsonl`、`on_error/` 的图，以及各个铃的记录。
- 要报告（只报数字和中文消息，不发图、不写 UID）：每条 agent 消息；按铃次数；扫描选到的路线号；路线前后的结晶数和星之魄；停下和自动接着走的次数和原因；手势超时次数、晚返回的重发次数（结果记录里的 `late_reasserts`）；卡住的地方（如果有）；游戏 pid 和 exit-info 在运行前、运行后、五分钟后的读数；结束时的位置。
- 绝不点：除了任务自己发的输入，什么都不点；不手动点任何东西。出现对话框、重复登录或断线提示、游戏不在前台、画面在没有输入时变化：停下，什么都不点，报告。从不去家园；从不点立即前往、追踪、边缘指示、提示、面板里除了 ✕ 的东西、对话、剧情、聊天、设置、购买、抽卡；顶部快捷图标那一排和它的「›」也不点。游戏退出、重启或崩溃：停止一切，报告。

## 编号

新风险 529、530、531 在计划文档「风险」一节（插在 528 后面）。**下一个走路线风险编号：532**（走路线用 ≤299 和 400–699；页面线用 300–399 和 700 起）。

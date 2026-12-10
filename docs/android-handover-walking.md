# 走路线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的人读这一份就够，不用读计划文档；要查某条风险的来历，去计划文档的「风险」一节按编号 grep，不要整篇读。**

写于 2026-12-10 16:1x，第六十六任交给下一任走路线。协调者 Paseo id `f67cf883-534d-4438-b5d8-724dea3b5360`：发消息一律 `notifyOnFinish: false`，用中文，时间读 `date`。页面线有自己的交接文件 `android-handover-pages.md`，和走路线共用设备、锁和分支。

## 分支和提交

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/l31-nameonly`，分支 `p7-nameonly`。交接提交推上去之后和 `origin/android-on-upstream` 一致。
- 第六十六任推了：536、537（`fffebd1e`，15:41，两个工作流都绿），538 和这次交接（一起推）。
- **每次推送都会取消上一次推送的 fork 工作流**。推之前 `gh run list -R jie-lyu/MaaNikki --branch android-on-upstream`，上一轮带代码的两个工作流都结束了才推（只改文档的那轮可以取消）。
- 没有 Codex（额度用完），等协调者说恢复。验证靠自己的测试、每个守卫一个削弱检查，然后上设备。
- **协调者的规则（12-10 15:5x）**：每个改了走路器代码的人，当天最后一次代码改动之后都要整条走一次 3 号和 2 号；约 03:00 以后不推带代码的提交。

## 现在的界限和规则（只列要紧的，旧的照旧）

- 漂浮（`agent/android/move.py`）：模型 4.41 × 按住 + 0.37；1.35–2.0 秒任何方向，超过 2.0 秒只朝屏幕上方 30 度以内；普通最长 3.0 秒，`GROUND_FLOATS`（1 号 36→37）最长 3.9 秒；落点沿线差 max(2.0, 20%)，侧向 3.0。533（地面短落）、534（小地图抖动 1.0）、529–531 照旧。
- **536 游戏自己几秒的界面变化**：`read_screen` 看到亮的鸭子但读不到右上角那一排文字（`HUD_TEXT_UNREAD`）→ 过渡 `HUD_ROW_UNREAD`；什么都没认出、整张图没有亮于 8 的像素 → 过渡 `BLACK_FRAME`。不识别、不发输入、从不点；最多等 5 秒，然后可接着走的 hud_wait（接着走再等 10 秒，计入 5 次）。设备上造不出来，没验证过。
- **537 1 号第 5 点的单跳晚按**：`HOP_LEADS` {(1 号, 5): 1.6}，`hop_at` 在模型算出离点 1.6 单位时按跳（不早于 0.35 秒，跳后推杆至少 0.2 秒）；只限单跳点。535 的位置覆盖撤掉（`TAKEOFF_OVERRIDES` 空，机制保留），第 6 点回原坐标。2、3 号的跳跃逐字段不变（有测试）。
- **538 漂浮类别**：落地循环数抬手后的空中帧；没有空中帧 → 长；有空中帧且沿线 < 92% → 短；其它 → 正常。进步骤记录、运行总结（「漂浮 N 次：正常 a、短 b、长 c。」）和账号本地记录 `config/android/accounts/<账号>/float_classes.json`（产品任务写，开发分段走不写）。不据此做决定。
- 选路：产品走的路线 `WALKED_ROUTES = (2, 3)`，协调者说之前不改。开发选项 `route=` 1、2、3、5。按铃：今天不按。顶部那一排快捷图标和「›」「«」都不点。

## 第六十六任的设备记录（12-10）

- 15:23 walk=1:6（带 535 覆盖）：朝覆盖点那一步只动 0.05，角色在 (1586.7, 1155.7) 湿沙里，正前方是高出一截的粉色星形平台（就是“栈桥”，地形数据里没有）。日志：今天四次第 5 点单跳都在推杆的 0.35 秒按、离点约 4 单位，推杆停在平台边；2 号两处单跳同样时机但没被挡。差别是助跑。
- 15:36 walk=1:6（537）：单跳在 0.691 秒按，动了 4.84 到 (1586.0, 1154.5)，再一步到第 6 点 (1587.2, 1154.5)；截图在平台尖上，前面浅水、再前面开阔沙滩，东边通。
- 15:37–15:38 walk=1:6-18：漂浮 6→7 按住 2.648 秒，沿线 12.64 = 模型 12.05 的 105%，侧向 1.31；之后 22 步到第 18 点 (1675.0, 1163.6)，0 停。7 号以后地形到 162% 都是 +0.2～+0.4 的地面。
- 15:48–15:53 route=3：在第 32 点 (1470.7, 1101.7) PIP_STOP（漂浮 32→33 的决定帧上道具键的小点连续 4 张读成文字），漂浮 3 次全正常。
- 15:55–16:00 route=2：整条成功，92/92 步，0 停，漂浮 4 次全正常（之前一次到达无界枢纽时停在渐亮帧，两张截图确认已到，什么都没点）。
- 16:00–16:04 route=3：第 12 点附近（白沙丘）一次 hud_wait 自动接着走，停止帧右下角是另一种按键布局（大键加三个圆键，跳跃键模板不在），右上角那一排收起；接着走后在第 12 点起跳前 529 卡住 (1378.6, 1048.1)；任务自己回了无界枢纽。帧在 `runner-data/logs/android/on_error/20261210-1603*`、`android_route/20261210-160150/`。
- tripwire 一直 pid 31964、exit-info 16 条、最新 02:39:33。**角色现在在无界枢纽。**

## 下一任要做的（按协调者的顺序）

1. **3 号第 12 点**：16:03 那种按键布局是什么状态（离线看 `android_route/20261210-160150/` 的 030–033 帧和 on_error 里 160307 那张，只看裁剪），为什么接着走之后原地跳、试探都不动；第五十八任也记过这个点「对齐步没有输入」。先离线，结论给协调者再动代码。
2. **3 号第 32 点 PIP_STOP**：看 on_error 里 15:53 那几张的 fragments 是不是都在 `ITEM_PIPS` 里，`PIP_RECAPTURES = 3` 够不够；改之前问协调者。
3. **1 号从第 18 点往后分段走**（`walk=1:18-M` 等，K 不能是跳跃点或漂浮点；37→38 连着两个漂浮要从 36 一起走），每个新漂浮先只截图看一眼：19（13.57）、28（11.7）、35、37、38、41、48。协调者的条件照旧：
   - **34→35**（11.16 单位、2.45 秒，后半段贴着海面线）：先在 34 号只截图；湿沙滩能站 → 当普通漂浮飞，第一次落地描述给协调者；80–114% 那段下面明显是开阔水面 → 手工加进 `WATER_FLOATS`，1 号停在那里，告诉协调者。
   - **36→37**（15.58 单位、3.45 秒，第一次长按；起跳后 0.71–2.05 单位是水带）：先只截图；飞一次，朝向正常置信度、负载低；落点对水带的位置和类别（正常/短/长）报告后再走后面一段。
   - 掉水（游戏把角色放回起跳点）：这次会话不再试那个漂浮，停，什么都不点，报告。
   然后整条走一次、再走一次；告诉协调者。产品走的路线 2、3 号不变，除非协调者说。
4. 改了走路器代码就在当天最后整条走 3 号和 2 号（见上）。
5. 7、8 号要等 1 号整条走过两次。

## 设备会话和工具

- 每次会话：维护者的预览不能有 agent 进程（`android-package*/MaaNikki.app` 下面），查到就不拿锁；拿重锁 `/tmp/maanikki-heavy.lock`（mkdir，owner 写自己，整段持有，结束删掉）；告诉协调者「拿到」（带预计）和「释放」（带数字）；每一步之前 `.build/tools/l54/gate.sh`（1 分钟负载 < 9）；会话前、后、五分钟后 `.build/tools/l54/trip.sh 标签`；结束时角色在无界枢纽。
- 设备命令：在 `android-on-upstream` 目录跑 `LOCK_HELD=1 SKIP_ACCT=1 COUNT=1 RUN_TIMEOUT=330 .build/android/p7/s66-l66/devrun.sh 标签 -- MaaNikki_AndroidCrystalRoute --option "walk=1:K-M" --timeout 300 --purpose "..."`（复制一份把 owner 里的 lead 66 改成自己的；`LOCK_HELD` 会检查 owner）。不加 `SKIP_ACCT` 会做账号检查；不带 `--` 只做运行前截图。整条回归用 `--option "route=3"` / `"route=2"`、`RUN_TIMEOUT=900 --timeout 840`。
- 走到 1 号第 6 点：`look=星梦群屿·海滩` 然后 `walk=1:6`（walk 要求 K < M）。
- `look=无界枢纽` 到达时偶尔停在渐亮的暗帧：先截两张图确认，什么都不点。
- 开发选项：`route=1|2|3|5`、`walk=N:M` 或 `walk=N:K-M`、`float_cap=秒`（只和 walk 一起，2.0 ≤ 秒 < 3.0）、`look=<传送点名>`、`scan=leave`。
- 离线工具：地形剖面 `.build/tools/l66/fterrain.py`（`android-on-upstream` 下，第四十六任 `.build/tools/l46/fterrain.py` 的副本，放到 1.6 倍），`python -I 那个路径 路线 点`，在 worktree 里跑；单跳步骤表 `.build/tools/l66/jumps.py 日志目录…`。重任务包装 `.build/tools/l54/hjob.sh`（owner 改成自己的）。
- 推送前：相关测试文件 move、route_resume、crystal_choice、walk_hud、account、sticky_name、teleport；`scripts/android/check_seam.py --base $(git merge-base HEAD origin/main)`；`check_uid_literals.py`（整棵树一次、`--commits origin/android-on-upstream..HEAD` 一次）、`check_rust_cfg.py`、`check_cpu_inference.py`；都用 `.venv/bin/python`，`MAANIKKI_UID_DENYLIST=/Users/jie/.paseo/worktrees/0ew1szz5/orange-spider/.build/uid-denylist`；只快进推到 `origin android-on-upstream`，推前 fetch、rebase。

## 12-11 新一天的真实运行（协调者安排谁来跑；照这一段做）

**注意**：用 `origin/android-on-upstream` 最新的代码跑。产品走的路线只有 2、3 号（1 号只在开发选项 `route=` 里）。

- **时间**：12-11 本地 05:00 以后。
- **开跑前确认**：
  - 重锁 `/tmp/maanikki-heavy.lock` 空着（用 mkdir 拿到，整段持有，结束删掉）；
  - 页面线没有运行在跑；
  - 维护者的预览没有 agent 进程；
  - 1 分钟负载低于 9。
- **运行前检查**（只截图）：
  - 游戏 pid（`timeout 20 adb -s 127.0.0.1:5555 shell pidof com.papegames.infinitynikki`），`dumpsys activity exit-info com.papegames.infinitynikki` 的记录数和最新一条；
  - `scripts/android/probe.py --screencap gzip capture --out <目录> --count 2` 截两张；
  - 账号检查（`MAANIKKI_UID_DENYLIST` 指向 `orange-spider/.build/uid-denylist`），确认是维护者的账号；
  - 角色在大世界（最好在无界枢纽），没有对话框、没有面板。
- **命令**：`timeout 900 .venv/bin/python scripts/android/runner.py run MaaNikki_AndroidCrystalRoute --purpose "12-11 fresh-day crystal run" --data-root /Users/jie/.paseo/worktrees/0ew1szz5/android-on-upstream/.build/android/runner-data`，不带任何开发选项。
- **应该看到的顺序**：读卡片 → 传送无界枢纽、按当天第一次铃 → 动画 → 传送星梦群屿·主岛 → 最小一档 → 多按一次铃 → 扫描 → 选路线 → 走 2 或 3 号 → 再读卡片 → 传送回无界枢纽。
- **算成功**：succeeded，星之魄 3/3，结尾在无界枢纽，按铃一共不超过 3 次。
  - 选到 2、3 号以外的路线：报告「这次没有走」，状态是 failed，这是设计好的结果，照实报告。
  - 「终点位置未确认」加 3/3 也算成功。
  - 出现 529 的停：照实报告卡住的点号和坐标（12-10 16:03 3 号第 12 点出现过一次）。
  - 3 号第 32 点（漂浮 32→33 前）可能出现 PIP_STOP（12-10 15:53 一次）：照实报告。
  - 运行总结里有「漂浮 N 次：正常 a、短 b、长 c。」：照抄报告。
- **要存**（都留在这台电脑上）：runner 的输出 JSON，`runner-data/logs/android/` 下这次的 `android_scan/`、`android_route/…/walk.jsonl`、`on_error/` 里的图，以及按铃的记录。
- **要报告**（只报数字和中文消息，不发图、不写 UID）：
  - agent 消息；按铃次数；选到的路线号；
  - 前后的结晶数和星之魄；
  - 停下和自动接着走的次数和原因；
  - 手势超时次数，`late_reasserts`；
  - 卡住的地方；
  - pid 和 exit-info 在运行前、运行后、五分钟后的读数；
  - 结束时的位置。
- **绝不点**：除了任务自己发的输入，什么都不点。
  - 出现对话框、重复登录或断线提示，游戏不在前台，或画面在没有输入时变化：停下，什么都不点，报告。
  - 从不去家园；从不点立即前往、追踪、边缘指示、提示、面板里除了 ✕ 以外的东西、对话、剧情、聊天、设置、购买、抽卡，也不点顶部快捷图标那一排。
  - 游戏退出、重启或崩溃：停止一切，报告。

## 编号

风险 536、537、538 在计划文档「风险」一节，插在 535 后面。**下一个走路线风险编号：539**（走路线用 ≤299 和 400–699；页面线用 300–399 和 700 起）。

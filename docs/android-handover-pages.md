# 页面线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的页面线读这一份就够，不要读计划文档（太长）；要查某条风险的来历，去计划文档的「风险」一节按编号 grep。**

写于 2026-12-11 15:1x，第七十三任 → 下一任页面线。

## 分支

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-pages`，分支 `p8-pages`，只推 `origin android-on-upstream`（先 fetch，只快进）。走路线 12-11 暂停、有本地未推的提交在别的 worktree；推之前 `gh run list -R jie-lyu/MaaNikki` 看有没有在跑的（新推送会取消上一轮）。
- 第七十三任推到 `b33aa8ca`（713、710 (c)、预览包说明），这一篇在它之后。预览包 `0.9.44-android.9` 从 `b33aa8ca` 打（见「预览包」）。
- 里程碑（维护者 12-05）：「做到能做日常任务的程度等我来测试吧」。家园不做。
- 没有 Codex（维护者 12-10：「先不要gpt review了，没额度了」）。自己的测试、每个守卫一个变异，然后设备。

## 下一任要做的

1. **点赞：上面一行从左到右，卡 1 → 2 → 3**（协调者 12-11 14:5x 定，下一个页面单元建）。每张卡都用**完整的严格规则**（形状 ≥ 0.75、变暗、色差、袖口、指尖、不是红、旁边的点赞数正好一次、投票次数一次、两帧稳定），第一张通过的就点；一天仍然只点一个；点的那张卡的哈希记进当天的记录；成功的判断不变（点赞数 +1、拇指变红、投票次数不变）；三张都不过时，停下的话写**三张各自的拒绝**（`thumb_refusal` 已经给中文带数的话）。**旁证规则（只看旁边的点赞数、不看拇指形状）不采用**：它可能取消一个赞或按到别的控件。
   - 格子（24 张保存帧全一样）：拇指框左上 x = **463 / 805 / 1148**、y = **134**（32×30）；点赞数在 x ≈ 425 / 768 / 1108、y 137–145，即 `COUNT_PLACE` 横移 **+0 / +342 / +685**；红色检查的 `RED_REGION`、卡片哈希的 `CARD_AREA` 也要跟着横移（没量过卡 2、3 的 `CARD_AREA`，先离线量）。下面一行是错开的，不是固定格子，不用。
   - 离线结果（第七十三任，`.build/l73/cards.py` → `cards.txt`）：

| 帧 | 张数 | 卡 1 | 卡 2 | 卡 3 |
|---|---|---|---|---|
| 12-11 第一张 47 | 4 | 拒（形状 0.535–0.537） | 过：形状 0.771/0.768、变暗 0.72、色差 0.03–0.04、袖口 0.71、指尖 0.67，点赞数 195 | 过：形状 0.831/0.829、变暗 0.68、色差 0.08，点赞数 516 |
| 12-10 06:41 | 4 | 过 | 过（0.800–0.819） | 过 |
| 12-10 07:09 | 5 | 过 | 4 张拒（形状 0.303，图片边缘） | 过 |
| 12-10 07:26 点之前 | 4 | 过 | 拒（0.640） | 拒（0.727） |
| 12-10 07:26 点之后（卡 1 红） | 6 | 红，不点 | 拒 0.640 | 拒 0.727 |
| 刚打开（「加载中」，图片没出来） | 3 | 过 0.797 | 过 0.819 | 过 0.812 |

   - **注意加载帧**：图片还没出来时三处底都是均匀的占位，三张卡的严格规则都会过。今天挡住它们的是两帧稳定和旁边的点赞数；卡 2、3 也必须保持这一点（同一张卡两帧的视图相同、点赞数读到）。
   - 卡 2/3 被图片边缘拒的比例和卡 1 差不多，所以这能救一部分日子，救不了全部。
2. **提议（不建，协调者和维护者定）**：把细的文字检查统一成一个帮手——在最多三张新帧上按写明的规则给结论（文字先归一：去掉空格、检查框以外单个散字不算），替换各处单独的「再读」规则（540、545、711、712）。动手之前先在每个页面的新帧序列上量每个检查的失败率，让「能用」带一个数。来由见下面的实验。

## 12-11 第七十三任做了什么

- **实验：现场读和离线读为什么不一样**（只报告，`.build/l73/`）：
  - 同一张图重复识别：11 张帧 × 5 个节点（ScreenText、HudLabel、共享 OCR、`photo.preview_back`、奖励层）× 50 次，默认设备和 CPU 都只有 1 个结果；两种设备在 22 张无损帧上逐字节一样。CPU 约慢 4 倍（ScreenText 23–71 ms → 83–262 ms）。注意：MaaFramework 每个任务里有 OCR 缓存，重复测试要每次一个任务。
  - OCR 对极小的像素变化很敏感：22 张无损帧和它们的 JPEG q85 副本，全画面文字 22/22 不同、HudLabel 18/22 不同（q95：22/14；每像素 ±1 噪声：16/10），画面类别 0/22 不同。
  - 现场：没有输入、画面静止的大世界，相邻两张截图（0.3 秒）69–92% 像素不同；全画面文字 9/9 不同，HudLabel 和类别 9/9 相同。
  - 结论（协调者认可）：推理是确定的；每张现场帧都是一次新的抽签；离线工具以前读的 JPEG 不是现场判断的那张。
- **713 停下帧无损**（`58cdd178`）：`session.AndroidEvidence.save` 按 stage 名字定格式：`ROUTINE_STAGES = {android_move_shadow, android_move_float_air}` 仍存 JPEG，其余（所有停下帧，以及 `android_move_silent`、`android_move_text_recapture`、`android_wish_unknown`）存 PNG（压缩 1，约 1.1 MB 一张，JPEG 约 0.12 MB）；每周礼包的留档帧（`shop.keep_frame`）仍 JPEG。离线读 PNG 停下帧 = 现场判断的那张（两处 UID 遮成 0）。读这些文件的工具本来就认两种格式。
- **710 (c)**（`94a3f2c7`）：`thumb_refusal` 改成中文带数和界限（「拇指形状 0.54，要 ≥ 0.75」「拇指处变暗 0.83，要在 0.45–0.80」「拇指色差 …，要 ≤ 0.25」「拇指袖口/指尖 …」）；`settled_view(rt, what, count_place)` 读不稳时，最后一帧被拒就写「…读不出（最后一帧：…）」，两帧都读到但不一样才保留「一直读不稳」。测试 + 6 个变异。
- **预览包说明**（`b33aa8ca`）：「相比 0.9.44-android.8」一节。

## 12-12 新的一天要看的（709–712 只有测试或没走到）

全套预设照常跑一次（开关按协调者的话开）。看任务消息文件（数据目录 `logs/android/messages/`）和停下帧：
- **708** 相机：标题是「大喵相机」或「大喵相机·普通模式」都认；别的后缀停下是设计。
- **709** 拍照/点赞在按下之前停下：日志「X在按下之前停下了…今天的记录没有写；已经回到大世界，接着做后面的」，最后状态 failed，最后一行「…本项未完成。」；当天记录读回来确实没有。
- **711** 快门以后：每帧一行 `photo preview read {t, screen, verdict, waited}`；在 AFTER_WAIT 内等过去的帧不该停。
- **712** 领取以后：`dismiss layer redecide …` 最多 2 次；点完 ≥1.5 秒又见奖励层就再点一次，最多每个亮着的圆圈一次。
- **710** 点赞停下时的话应带「拇指形状 x.xx，要 ≥ 0.75」一类；卡 1 被拒的那张 PNG 停下帧留着，给卡 1→2→3 的单元做离线验证。
- 停下帧现在是 PNG；离线复查直接读它（就是判断的那张）。

## 任务和开关

「安卓全套日常（预览）」预设 9 项：挖掘 `MaaNikki_Android_Dig`、幻境 `MaaNikki_Android_Realm`、朝夕心愿 `MaaNikki_Android_Zhaoxi`、星海拾光 `MaaNikki_Android_Xinghai`、奇迹之旅 `MaaNikki_Android_MonthlyPass`、邮箱 `MaaNikki_Android_Mailbox`、兑换码 `MaaNikki_Android_RedeemCodes`、每周免费礼包 `MaaNikki_Android_WeeklyFreeGifts`、巅峰赛 `MaaNikki_Android_Crown`。12-11 13:31–13:36 七项回归全 succeeded；朝夕心愿 13:30（开关关）succeeded。不在预设里：每月兑换 `MaaNikki_Android_MonthlyExchange`、星光结晶（预览）`MaaNikki_Android_Crystals`（走路线的）。
读心愿（`wish_scan.py`）：开页先读、报计划；开关开着时只在心愿需要（或有没读到的）时做（风险 706）；读不到的只报「没读到」，从不因此停。
开关（`--option 名字=值`，都默认关；维护者 12-09 批准 A–E，「都可以」）：A `AndroidRealmSpend`（注入活跃能量；祝福闪光溢出时游戏不注入，任务点取消）、`AndroidRealmLevel=Fuming`、B `AndroidDigRepeat`（没跑过，等队列挖完）、C `AndroidZhaoxiPhoto`/`AndroidXinghaiPhoto`（每游戏日每账号一张，记录在按之前写）、D `AndroidXinghaiLike`（第一张卡一个赞，不用票，每游戏日一次）、E `AndroidExchangeSpend`（每月兑换；本月共鸣水晶已兑完）。

## 守卫的样子（三行）

每一下都在两张新截、确认游戏在前台的图上决定和确认（同一页、同一处，`CONFIRM_TOLERANCE` 内），旁边 40 像素内没有危险词（`pages.FORBIDDEN` 加各任务自己的词）。
点之前设备上没有按着的触点，点完由设备确认抬起（`dumpsys input`）。
认不出的画面、没见过的画面、状态对不上：照设计停下，存那张帧（遮住 UID，PNG），不重试，不猜。

## 开放项

1. 点赞卡 1 → 2 → 3（上面「下一任要做的」1）。
2. 细文字检查统一（上面 2，等决定）。
3. **`logs/android/` 不在客户端的存储配额里，从来不清**（配额只管 `debug/on_error` 等）；走路的一天在那里写约 146 MB（12-10：1228 张，其中 1071 张影子帧）。上限是另一个决定，没做。
4. **703**：领取以后的 `claim read` 行里积分都读成 0、指针读不到（12-11 13:29、13:31，圆圈都读对了）。原因没查。
5. **B**：挖掘报「队列挖完」时先只读「再次挖掘」的选择框，报协调者，等他的话再点。
6. **A 注入以后关闭**：等协调者说祝福闪光低于上限。
7. **「回到顶部」**（风险 701）：设备上没真点过。
8. **点赞「同一张卡灰色」**（风险 704）：没见过。
9. **读心愿**（705、707）：发光标签、贝壳标签在 0/100/300 分时还没有帧；12-11 朝夕心愿 100 分的标签两次都没读到，照常拍了。
10. **覆盖表**：上游有、安卓缺的（素材激化、魔物试炼、召唤流星、放置摆饰、星芒之翼合影、采集植物、小游戏等）不据此做任何东西，等协调者。

## 工具（都在 `android-pages` 里跑）

- 锁 `/tmp/maanikki-heavy.lock`（原子 `mkdir`，`owner`；结束 `rm -rf`）。识别器、重放、测试文件都是重任务，约 2 分钟一段，线程 2。**外层 `timeout` 杀掉变异脚本时它来不及还原源码：杀过以后先 `git diff`。**
- 第七十三任 `.build/l73/`（owner 字样「lead 73」，换人先改）：`heavy.sh 秒 标签 命令`、`suites.sh 文件...`（每个测试文件单独上锁）、`rep.py`（同一张图重复识别，`--cpu`、`--perturb`）、`b.py`（无损帧 vs JPEG/噪声）、`cons.py`（相邻帧）、`eval710.py`、`cards.py`、`mut710.py`。设备会话 `.build/l73/dev/`：`take.sh`、`gate.sh`、`pf.sh`、`trip.sh`、`release.sh`（同第七十二任的，只截图）。
- 第七十二任 `.build/l72/`：`muts.py`（708/709/711/712 的变异）、`camcheck.py`/`prevcheck.py`/`layercheck.py`/`det_like.py`、`scan_lb.json`（24 张星绘图册帧）、`shape710.py`、`dev/run.sh`（一项一项跑 runner）。zsh 里 `$P` 这种变量不拆词：命令写全或用 `bash -c`。
- 探针 `.venv/bin/python scripts/android/probe.py --screencap gzip …`：`pagetap --title 页 --back`、`layertap --photo-back`、`layertap --reward`、`capture [--count N --interval 毫秒]`、`screen --frame`。
- 运行器：`timeout 600 .venv/bin/python scripts/android/runner.py run <入口> --data-root /Users/jie/.paseo/worktrees/0ew1szz5/android-on-upstream/.build/android/runner-data --timeout 540 --purpose "..." [--option 名字=值]`；结果在 `.build/android/runner-runs.jsonl` 最后一行；消息在数据目录 `logs/android/messages/`；停下帧在 `logs/android/on_error/`。
- 推送前：安卓测试 49 个文件（`.build/l73/suites.sh scripts/test_android_*.py`）、`scripts/android/check_rust_cfg.py`（不带 `-I`）、`check_seam.py`、`check_cpu_inference.py`、`check_uid_literals.py`（树和 `--commits A..B`，要 `MAANIKKI_UID_DENYLIST`）；只改文档时跑 UID 检查。推完看 fork 的两个工作流。

## 预览包

- **`0.9.44-android.9`**：`.build/android-package-9/MaaNikki-v0.9.44-android.9-macos-arm64.zip`，从 `b33aa8ca`（两个工作流绿）打，SHA256 `bcb217fa0c0a2350f8ba41c2e4277ee5ae49b2dbad4026650843ac434d41e0e2`。12-11 15:13：`package_android.py verify` 过、拒绝名单 UID 扫描 6053 个文件命中 [0, 0]、无头检查和只截图的设备检查（连上、截图、断开，0 行输入）都过。客户端树和 `.8` 相同，用了 `--skip-build`。
- 打包：先改 `scripts/android/package_android.py` 里 `NOTES_TEXT` 的「这一版的变化」并推、等绿；然后在锁里 `scripts/android/package_macos_android.sh --out .build/android-package-N --build N --python /Users/jie/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none [--skip-build]`（`--skip-build` 只在客户端树没变时），`python3 -I scripts/android/package_android.py verify --out …`，`python3 -I .build/l63/uidscan.py 拒绝名单 目录`，`.build/l57/pv/check.sh 包里的MaaNikki.app headless|device`（device 要设备会话的全套规矩）。
- 现有 `.build/android-package-3` 到 `-9`：永远不删、不移、不覆盖；下一个是 `-10`。

## 账号和设备的规矩

- **维护者的真实账号**，维护者的客户端也登着：重复登录提醒、断线框、没输入时画面在变、游戏不在前台：停下，什么都不点，告诉协调者。游戏退出、重启、崩溃：停止一切，报时间。12-11 游戏 12:42 由维护者重启，pid 19925，exit-info 16 条（15:13 仍是）。
- 只用 ADB（`127.0.0.1:5555`，外面套 `timeout`）。不启动、不退出、不改 BlueStacks、游戏、维护者的应用；不用 `osascript`，不合成电脑输入。
- 每次会话：先查没有维护者预览的进程，取锁；预检只截图（大世界、账号是拒绝名单的一条）；pid 和 exit-info 前、后、五分钟后各读一次；每一下确认抬起；结束在大世界；告诉协调者「拿到」（带预计）和「释放」（带数字）。约 20 分钟一段。负载 1 分钟 < 9 才开始一步。
- 永远不点：付费和钻石、抽卡、聊天社交、设置账号、删除、投稿/留影/分享/编辑照片、收藏（心）、第二个赞、红拇指、剧情 NPC、立即前往、追踪、星光小铺、购买、晶石兑换、巅峰赛挑战、家园、溢出框的确认、安卓系统对话框。批准过的花费只有 A–E 里任务自己点的那一下。任务停下以后用探针回去，每次先问协调者。
- UID：HUD 左下角、美鸭梨菜单资料面板约 x 940–1135、y 300–325。只在本机看遮过的小裁剪；代码、测试、提交、消息里只用 `123456789`。`MAANIKKI_UID_DENYLIST=/Users/jie/.paseo/worktrees/0ew1szz5/orange-spider/.build/uid-denylist`（两个账号）。星绘图册上有别的玩家的名字和照片，也不出本机。

## 编号

页面线风险用 300–399（已用完）和 700 起；**下一个页面线风险编号：714**（走路线用 ≤299 和 400–699）。

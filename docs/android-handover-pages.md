# 页面线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的页面线读这一份就够，不要读计划文档（太长）；要查某条风险的来历，去计划文档的「风险」一节按编号 grep。**

写于 2026-12-11 14:0x，第七十二任 → 下一任页面线。

## 分支

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-pages`，分支 `p8-pages`，只推 `origin android-on-upstream`（先 fetch，只快进）。走路线 12-11 暂停、有本地未推的提交在别的 worktree；推之前 `gh run list -R jie-lyu/MaaNikki` 看有没有在跑的（新推送会取消上一轮）。
- 第七十二任推到 `dfc043a1`（风险 708、709、711、712），这一篇在它之后。
- 里程碑（维护者 12-05）：「做到能做日常任务的程度等我来测试吧」。家园不做。
- 没有 Codex（维护者 12-10：「先不要gpt review了，没额度了」）。自己的测试、每个守卫一个变异，然后设备。

## 下一任要做的：风险 710 只做 (c)

协调者 12-11 13:3x 定：(a) 让拇指的形状证据不受背景影响 + (c) 停下的话写清是哪一项、多少；**永远不做 (b) 降门槛**；「分不干净就只做 (c)，把数报给我」。第七十二任试了三种都分不开，所以**只做 (c)**：
- 12-11 13:06 星绘图册第一张卡（点赞数 47）：标题、页签、投票次数 57、点赞数 47 每帧都稳定读到；只有拇指被拒：旧形状 0.535–0.537（门槛 0.75），变暗 0.78、色差 0.05–0.07、袖口 0.68、指尖 0.65 都在范围内，位置 (463,135) 和 12-10 一样。原因：这张卡的图片在拇指正下方有一条浅色/蓝色的分界线。停下的话「一直读不稳」是误导：值都读到了，是同一个拒绝。
- 离线扫了保存帧里所有星绘图册（`.build/l72/scan_lb.py` → `scan_lb.json`，24 张）和 42 个没有拇指的窗口（`.build/l72/shape710.py`）：

| 分数 | 12-10 灰拇指（接受） | 12-11 灰拇指（47 那张） | 红拇指（点过） | 没拇指的窗口最高 |
|---|---|---|---|---|
| 旧形状（模板相关） | 0.785–0.894 | 0.535–0.537 | 0.539 | — |
| 高通后相关 | 0.737–0.849 | 0.512 | 0.525 | 0.635 |
| 梯度方向一致 | 0.951–0.967 | 0.882–0.886 | 0.872 | 0.945 |
| 四象限各自归一 | 0.707–0.730 | 0.477–0.479 | 0.450 | 0.555 |

  三种都是今天的灰拇指低于没拇指的窗口，分不开。红拇指本来就被色差、指尖和红色检查拒掉（不靠形状）。
- (c) 要做的：`lookbook.view_refusal` 的拇指那一条带上拒绝的那一项和数（`thumb_refusal` 现在给英文，给用户的话要中文，例如「拇指形状 0.54，要 ≥ 0.75」）；`settled_view` 读不到时停下的话写最后一帧的拒绝原因，而不是「一直读不稳」。测试、每个条件一个变异。只改话，不用设备也能推。做完把表里的数报协调者。
- 12-11 13:28 星海拾光的点赞是另一张卡（点赞数 122）：拇指认出、真点了，122 → 123，票数 57 不变。今天的点赞已做。

## 12-11 第七十二任做了什么（都已推）

- **708** 相机页标题：只认「大喵相机」或「大喵相机·普通模式」（点 U+00B7，两边空格不计；`photo.TITLES`、`pages.title_is`），别的后缀照旧停。13:25 设备上相机认出、真按了一次快门。
- **709** 拍照/点赞在**自己那一下之前**停下（输入计数没变、当天记录读回来确实没有；点赞的卡片文件也还原）：`claim_records.StepNotDone`。心愿任务只用相机页、星绘图册、美鸭梨（加挖掘守卫）的返回箭头回大世界（`daily.step_back`：`pages.to_hud` single、最多 2 下，再两帧确认大世界），记「X在按下之前停下了…今天的记录没有写」，接着做另一个开关和领取；最后状态 **failed**（runner 只有 succeeded/failed），最后一行「拍照没有做完（原因）；点赞做完了；领取照常做完、已回到大世界，本项未完成。」。按下以后的停止、账号焦点变了、记录写不进照旧是最终停止。设备上今天没走到（点赞成功了）。
- **711** 快门以后等预览：每帧一行 detail `photo preview read {t, screen, verdict, waited}`；不是预览但没标题、没有重复登录/对话框部件/奖励层/危险词的帧在原来的 AFTER_WAIT 内等过去。来由：13:25:36 停下帧离线跑 `preview_back` 是通过的。只有测试（今天已拍）。
- **712** 领取后的奖励层：点空白处被拒的那一帧仍是整个奖励层（在页签上、点的位置旁没有危险词）→ 两帧新图重新决定，最多 2 次；点完 ≥1.5 秒又见奖励层 = 下一档的层，再点一次，最多每个领取前亮着的圆圈一次（`daily.layer_limit`）；层自己消失又出现的照旧不点。来由：13:29 一下领了 100、200，dismiss 的确认帧被拒停下，那帧离线全部通过；探针 13:30 只看到一层（一个物品 ×14），点一下就回每日灵感。只有测试。

## 任务和开关

「安卓全套日常（预览）」预设 9 项：挖掘 `MaaNikki_Android_Dig`、幻境 `MaaNikki_Android_Realm`、朝夕心愿 `MaaNikki_Android_Zhaoxi`、星海拾光 `MaaNikki_Android_Xinghai`、奇迹之旅 `MaaNikki_Android_MonthlyPass`、邮箱 `MaaNikki_Android_Mailbox`、兑换码 `MaaNikki_Android_RedeemCodes`、每周免费礼包 `MaaNikki_Android_WeeklyFreeGifts`、巅峰赛 `MaaNikki_Android_Crown`。12-11 13:31–13:36 七项回归全 succeeded；朝夕心愿 13:30（开关关）succeeded。不在预设里：每月兑换 `MaaNikki_Android_MonthlyExchange`、星光结晶（预览）`MaaNikki_Android_Crystals`（走路线的）。
读心愿（`wish_scan.py`）：开页先读、报计划；开关开着时只在心愿需要（或有没读到的）时做（风险 706）；读不到的只报「没读到」，从不因此停。
开关（`--option 名字=值`，都默认关；维护者 12-09 批准 A–E，「都可以」）：A `AndroidRealmSpend`（注入活跃能量；祝福闪光溢出时游戏不注入，任务点取消）、`AndroidRealmLevel=Fuming`、B `AndroidDigRepeat`（没跑过，等队列挖完）、C `AndroidZhaoxiPhoto`/`AndroidXinghaiPhoto`（每游戏日每账号一张，记录在按之前写）、D `AndroidXinghaiLike`（第一张卡一个赞，不用票，每游戏日一次）、E `AndroidExchangeSpend`（每月兑换；本月共鸣水晶已兑完）。

## 守卫的样子（三行）

每一下都在两张新截、确认游戏在前台的图上决定和确认（同一页、同一处，`CONFIRM_TOLERANCE` 内），旁边 40 像素内没有危险词（`pages.FORBIDDEN` 加各任务自己的词）。
点之前设备上没有按着的触点，点完由设备确认抬起（`dumpsys input`）。
认不出的画面、没见过的画面、状态对不上：照设计停下，存那张帧（遮住 UID），不重试，不猜。

## 开放项

1. **710 (c)**，见上。
2. **现场读和离线读不一样**（711、712 的来由）：停下的那张帧离线全部通过。别的地方再遇到，先离线跑停下帧再说，不要先放宽条件。
3. **703**：领取以后的 `claim read` 行里积分都读成 0、指针读不到（12-11 13:29 星海拾光、13:31 朝夕心愿，圆圈都读对了）。原因没查。
4. **B**：挖掘报「队列挖完」时先只读「再次挖掘」的选择框，报协调者，等他的话再点。
5. **A 注入以后关闭**：等协调者说祝福闪光低于上限。
6. **「回到顶部」**（风险 701）：设备上没真点过。
7. **点赞「同一张卡灰色」**（风险 704）：没见过。
8. **读心愿**（705、707）：发光标签、贝壳标签在 0/100/300 分时还没有帧；12-11 朝夕心愿 100 分的标签两次都没读到，照常拍了。
9. **覆盖表**：上游有、安卓缺的（素材激化、魔物试炼、召唤流星、放置摆饰、星芒之翼合影、采集植物、小游戏等）不据此做任何东西，等协调者。

## 工具（都在 `android-pages` 里跑）

- 锁 `/tmp/maanikki-heavy.lock`（原子 `mkdir`，`owner`；整段会话持有，结束 `rm -rf`）。识别器、重放、测试文件都是重任务，约 2 分钟一段，线程 2。**外层 `timeout` 杀掉变异脚本时它来不及还原源码：杀过以后先 `git diff`。**
- 第七十二任 `.build/l72/`：`heavy.sh 秒 标签 命令`、`suites.sh 文件...`（每个测试文件单独上锁）、`muts.py [名字片段...]`（708/709/711/712 的变异，每个 20 秒上限）、`camcheck.py`/`prevcheck.py`/`layercheck.py`/`det_like.py 帧...`（离线判相机就绪、照片预览、奖励层、星绘图册第一张卡；重任务）、`scan_lb.py`、`shape710.py`。设备会话 `.build/l72/dev/`（owner 字样是第七十二任的，换人先改）：`take.sh 标签`（先查维护者预览的进程，再取锁）、`pf.sh 标签`（只截图：画面类别、账号是拒绝名单第几条、pid、焦点、触点）、`trip.sh 标签`、`gate.sh`（1 分钟负载 < 9）、`run.sh 名字 入口[,开关=Yes...]...`（zsh；一项一项跑 runner，不是 succeeded 或 pid 变了就停；结果 `名字/入口.summ`、`.msg`）、`release.sh`。zsh 里 `$P` 这种变量不拆词：命令写全。
- 探针 `.venv/bin/python scripts/android/probe.py --screencap gzip …`：`pagetap --title 页 --back`、`layertap --photo-back`（照片预览的返回）、`layertap --reward`（奖励层空白处）、`capture`、`screen --frame`。12-11 都用过。
- 运行器：`timeout 600 .venv/bin/python scripts/android/runner.py run <入口> --data-root /Users/jie/.paseo/worktrees/0ew1szz5/android-on-upstream/.build/android/runner-data --timeout 540 --purpose "..." [--option 名字=值]`；结果在 `.build/android/runner-runs.jsonl` 最后一行；任务消息文件在数据目录 `logs/android/messages/`（detail 行：`wish …`、`claim read …`、`photo preview read …`、`dismiss layer redecide …`）；停下帧在 `logs/android/on_error/`。
- 预览包不是页面线的。现有 `.build/android-package-3` 到 `-8`：永远不删、不移、不覆盖。
- 推送前：安卓测试 49 个文件（`.build/l72/suites.sh scripts/test_android_*.py`）、`scripts/android/check_rust_cfg.py`（不带 `-I`）、`check_seam.py`、`check_cpu_inference.py`、`check_uid_literals.py`（树和 `--commits A..B`，要 `MAANIKKI_UID_DENYLIST`）；只改文档时跑 UID 检查。推完看 fork 的两个工作流。

## 账号和设备的规矩

- **维护者的真实账号**，维护者的客户端也登着：重复登录提醒、断线框、没输入时画面在变、游戏不在前台：停下，什么都不点，告诉协调者。游戏退出、重启、崩溃：停止一切，报时间。12-11 游戏 12:42 由维护者重启，pid 19925，exit-info 16 条。
- 只用 ADB（`127.0.0.1:5555`，外面套 `timeout`）。不启动、不退出、不改 BlueStacks、游戏、维护者的应用；不用 `osascript`，不合成电脑输入。
- 每次会话：先查没有维护者预览的进程，取锁；预检只截图（大世界、账号是拒绝名单的一条）；pid 和 exit-info 前、后、五分钟后各读一次；每一下确认抬起；结束在大世界；告诉协调者「拿到」（带预计）和「释放」（带数字）。约 20 分钟一段。负载 1 分钟 < 9 才开始一步。
- 永远不点：付费和钻石、抽卡、聊天社交、设置账号、删除、投稿/留影/分享/编辑照片、收藏（心）、第二个赞、红拇指、剧情 NPC、立即前往、追踪、星光小铺、购买、晶石兑换、巅峰赛挑战、家园、溢出框的确认、安卓系统对话框。批准过的花费只有 A–E 里任务自己点的那一下。任务停下以后用探针回去，每次先问协调者。
- UID：HUD 左下角、美鸭梨菜单资料面板约 x 940–1135、y 300–325。只在本机看遮过的小裁剪；代码、测试、提交、消息里只用 `123456789`。`MAANIKKI_UID_DENYLIST=/Users/jie/.paseo/worktrees/0ew1szz5/orange-spider/.build/uid-denylist`（两个账号）。星绘图册上有别的玩家的名字和照片，也不出本机。

## 编号

页面线风险用 300–399（已用完）和 700 起；**下一个页面线风险编号：713**（走路线用 ≤299 和 400–699）。

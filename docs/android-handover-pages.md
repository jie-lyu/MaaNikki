# 页面线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的页面线读这一份就够，不要读计划文档（太长）；要查某条风险的来历，去计划文档的「风险」一节按编号 grep。**

写于 2026-12-11 15:4x，第七十四任 → 下一任页面线。

## 分支

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-pages`，分支 `p8-pages`，只推 `origin android-on-upstream`（先 fetch，只快进）。走路线 12-11 暂停、有本地未推的提交在别的 worktree；推之前 `gh run list -R jie-lyu/MaaNikki` 看有没有在跑的（新推送会取消上一轮；带代码的在跑就不推）。
- 第七十四任推到 `5609b376`（714：点赞卡 1 → 2 → 3），这一篇在它之后。预览包 `0.9.44-android.9` 从 `b33aa8ca` 打，**不含 714**（见「预览包」）。
- 里程碑（维护者 12-05）：「做到能做日常任务的程度等我来测试吧」。家园不做。
- 没有 Codex（维护者 12-10：「先不要gpt review了，没额度了」）。自己的测试、每个守卫一个变异，然后设备。

## 下一任要做的

1. **12-12 新的一天**（下面的清单）：第一次跑 714 在设备上。
2. **提议（不建，协调者和维护者定）**：把细的文字检查统一成一个帮手——在最多三张新帧上按写明的规则给结论（文字先归一：去掉空格、检查框以外单个散字不算），替换各处单独的「再读」规则（540、545、711、712）。动手之前先在每个页面的新帧序列上量每个检查的失败率。来由：第七十三任的实验（推理确定，每张现场帧是一次新的抽签，OCR 对极小的像素变化敏感）。
3. 下一个预览包（`-10`）的说明里写 714，并删掉 `package_android.py` 的 `NOTES_TEXT` 里「第一张卡的图片在拇指正下方有分界线时认不出、停下」那条已知问题（714 以后它换到下一张卡）。

## 12-11 第七十四任做了什么：714 点赞看上面一行三张卡

- `lookbook.row_refusal`：上面一行从左到右读卡 1、2、3，每张都用卡 1 的**完整严格规则**（形状 ≥ 0.75、变暗、色差、袖口、指尖、不是红、旁边点赞数正好一次；页面那部分——标题、页签、没有奖励层、没有对话框按钮、投票次数正好一次——整帧一次）。拇指框、点赞数、红色检查区、卡片哈希区都按 `CARD_SHIFT = (0, 342, 685)` 横移（24 张保留帧格子一样；卡片之间的缝在 x 502–520、844–862，第三张到 ~1186，所以 `CARD_AREA` 横移后仍在图片里）。
- **谁决定**：第一张拇指是「没点过」或「红」的卡决定这一帧；只有拇指两样都不是的卡才让给下一张。所以卡 1 过或红时和以前**完全一样**（同一个视图、同样的拒绝话；卡 1 拇指过而点赞数没读到一次：整帧拒，不换卡）。决定的卡点赞数没读到一次也是整帧拒，不往右换。
- **红拇指从来不跳过**：卡 1 红照旧报「已经点过」、不点；卡 1 认不出而卡 2（或卡 3）红，也一样不点（一天一个赞，红拇指分不清是谁点的；代码里写了理由）。决定的卡右边的红不看。
- **视图带卡号**：两帧稳定、点击的两帧都要同一张卡。加载帧（占位图，三张都过）照旧决定卡 1；加载帧和决定别的卡的已加载帧永远不会凑成两帧稳定（测试里两张卡点赞数一样也分得开）。
- **点和之后**：节点 `MaaNikki_Android_LookbookLike` 对卡 2/3 用 roi 横移的 override（卡 1 不变）；当天记录写 `card`（1–3）和 `hash`，卡片文件 `like_card.json` 也写 `card`；704「同一张卡又是灰的」比的是决定那张卡的哈希；成功检查读点的那张卡（`COUNT_PLACE_AFTER` 横移，点赞数 +1、拇指红、投票次数不变）。
- **三张都不过**：停下的话「上面一行三张卡的拇指都既不是没点过的样子，也不是点过的样子（卡 1：拇指形状 0.54，要 ≥ 0.75；卡 2：…；卡 3：…）」；在点之前，按 709 退回（任务未完成，后面照做）。
- 证明（**没有设备**，今天的赞已经用了）：离线 `.build/l74/eval714.py` → `eval714.txt`（24 张保留帧，真识别器）：卡 1 灰或红的 20 张新旧一致；12-11 那 4 张决定卡 2（点赞数 195），节点框 806,135 / 807,135 对字形 805,134，点击接受成立；3 张加载帧都是卡 1。测试 54 个（虚构帧）、变异 `.build/l74/mut714.py` 24/24 全杀、49 个安卓测试文件绿。
- 探针 `pagetap --node MaaNikki_Android_LookbookLike` 仍只看卡 1（`view_refusal` 默认卡 1），没改。

## 12-12 新的一天要看的（709–712、714 只有测试或没走到）

全套预设照常跑一次（开关按协调者的话开）。看任务消息文件（数据目录 `logs/android/messages/`）和停下帧（PNG，就是判断的那张）：
- **708** 相机：标题是「大喵相机」或「大喵相机·普通模式」都认；别的后缀停下是设计。
- **709** 拍照/点赞在按下之前停下：日志「X在按下之前停下了…今天的记录没有写；已经回到大世界，接着做后面的」，最后状态 failed，最后一行「…本项未完成。」；当天记录读回来确实没有。
- **711** 快门以后：每帧一行 `photo preview read {t, screen, verdict, waited}`；在 AFTER_WAIT 内等过去的帧不该停。
- **712** 领取以后：`dismiss layer redecide …` 最多 2 次；点完 ≥1.5 秒又见奖励层就再点一次，最多每个亮着的圆圈一次。
- **714** 点赞（D 开着时）：报告行写点的是哪张（「第一屏第一张卡」或「第一屏上面一行第二/三张卡」）和点赞数 a → a+1；`like_record.json` 和 `like_card.json` 里 `card` 是同一个号、哈希一致；之后投票次数不变。点的是卡 2/3 时：那张卡的拇指变红、卡 1 没变。三张都不过：停下的话带三张各自的数，按 709 退回，PNG 停下帧留着做离线复查。卡 1 红（今天别人或我们点过）：只报告，什么都不点。
- **710** 停下的话带「拇指形状 x.xx，要 ≥ 0.75」一类。

## 任务和开关

「安卓全套日常（预览）」预设 9 项：挖掘 `MaaNikki_Android_Dig`、幻境 `MaaNikki_Android_Realm`、朝夕心愿 `MaaNikki_Android_Zhaoxi`、星海拾光 `MaaNikki_Android_Xinghai`、奇迹之旅 `MaaNikki_Android_MonthlyPass`、邮箱 `MaaNikki_Android_Mailbox`、兑换码 `MaaNikki_Android_RedeemCodes`、每周免费礼包 `MaaNikki_Android_WeeklyFreeGifts`、巅峰赛 `MaaNikki_Android_Crown`。12-11 13:31–13:36 七项回归全 succeeded；朝夕心愿 13:30（开关关）succeeded。不在预设里：每月兑换 `MaaNikki_Android_MonthlyExchange`、星光结晶（预览）`MaaNikki_Android_Crystals`（走路线的）。
读心愿（`wish_scan.py`）：开页先读、报计划；开关开着时只在心愿需要（或有没读到的）时做（风险 706）；读不到的只报「没读到」，从不因此停。
开关（`--option 名字=值`，都默认关；维护者 12-09 批准 A–E，「都可以」）：A `AndroidRealmSpend`（注入活跃能量；祝福闪光溢出时游戏不注入，任务点取消）、`AndroidRealmLevel=Fuming`、B `AndroidDigRepeat`（没跑过，等队列挖完）、C `AndroidZhaoxiPhoto`/`AndroidXinghaiPhoto`（每游戏日每账号一张，记录在按之前写）、D `AndroidXinghaiLike`（上面一行从左到右第一张认得出的卡一个赞，不用票，每游戏日一次；714）、E `AndroidExchangeSpend`（每月兑换；本月共鸣水晶已兑完）。

## 守卫的样子（三行）

每一下都在两张新截、确认游戏在前台的图上决定和确认（同一页、同一处，`CONFIRM_TOLERANCE` 内），旁边 40 像素内没有危险词（`pages.FORBIDDEN` 加各任务自己的词）。
点之前设备上没有按着的触点，点完由设备确认抬起（`dumpsys input`）。
认不出的画面、没见过的画面、状态对不上：照设计停下，存那张帧（遮住 UID，PNG），不重试，不猜。

## 开放项

1. **714 设备上没跑过**（12-12 清单）；卡 2/3 的点赞后的样子（选中框、红拇指位置）只按卡 1 横移推的，没见过。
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
- 第七十四任 `.build/l74/`（owner 字样「lead 74」，换人先改）：`heavy.sh`、`suites.sh`（同第七十三任的）、`eval714.py`（24 张保留帧，新旧规则、节点、之后的视图）、`mut714.py`、`area.py`/`area2.py`（卡片之间的缝）。
- 第七十三任 `.build/l73/`：`heavy.sh 秒 标签 命令`、`suites.sh 文件...`（每个测试文件单独上锁）、`rep.py`（同一张图重复识别，`--cpu`、`--perturb`）、`b.py`（无损帧 vs JPEG/噪声）、`cons.py`（相邻帧）、`eval710.py`、`cards.py`、`mut710.py`。设备会话 `.build/l73/dev/`：`take.sh`、`gate.sh`、`pf.sh`、`trip.sh`、`release.sh`（同第七十二任的，只截图）。
- 第七十二任 `.build/l72/`：`muts.py`（708/709/711/712 的变异）、`camcheck.py`/`prevcheck.py`/`layercheck.py`/`det_like.py`、`scan_lb.json`（24 张星绘图册帧）、`shape710.py`、`dev/run.sh`（一项一项跑 runner）。zsh 里 `$P` 这种变量不拆词：命令写全或用 `bash -c`。
- 探针 `.venv/bin/python scripts/android/probe.py --screencap gzip …`：`pagetap --title 页 --back`、`layertap --photo-back`、`layertap --reward`、`capture [--count N --interval 毫秒]`、`screen --frame`。
- 运行器：`timeout 600 .venv/bin/python scripts/android/runner.py run <入口> --data-root /Users/jie/.paseo/worktrees/0ew1szz5/android-on-upstream/.build/android/runner-data --timeout 540 --purpose "..." [--option 名字=值]`；结果在 `.build/android/runner-runs.jsonl` 最后一行；消息在数据目录 `logs/android/messages/`；停下帧在 `logs/android/on_error/`。
- 推送前：安卓测试 49 个文件（`.build/l74/suites.sh scripts/test_android_*.py`）、`scripts/android/check_rust_cfg.py`（不带 `-I`）、`check_seam.py`、`check_cpu_inference.py`、`check_uid_literals.py`（树和 `--commits A..B`，要 `MAANIKKI_UID_DENYLIST`）；只改文档时跑 UID 检查。推完看 fork 的两个工作流。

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

页面线风险用 300–399（已用完）和 700 起；**下一个页面线风险编号：715**（走路线用 ≤299 和 400–699）。

# 页面线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的页面线读这一份就够，不要读计划文档（太长）；要查某条风险的来历，去计划文档的「风险」一节或对应那一任的小节按编号找。**

写于 2026-12-10 14:2x，第六十三任 → 下一任页面线（整篇按现状重写过；第六十任的读心愿、第六十三任的拍照/点赞规则都在下面）。

## 分支

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-pages`，分支 `p8-pages`，只推 `origin android-on-upstream`（先 fetch、rebase，只快进；走路线也在推）。
- 里程碑（维护者 12-05）：「做到能做日常任务的程度等我来测试吧」。家园不做。
- 没有 Codex（维护者 12-10：「先不要gpt review了，没额度了」），等协调者说恢复。设备上的测试就是反馈。

## 下一任要做的（协调者 12-10 14:0x 定的，第六十三任没做完就交接）

**第六十五任 12-10 14:3x 已做完这一项（风险 707，`wish_scan.SHELL`）：设备上 runner 开关全关读到 4 个、贝壳是 200 分「小游戏」。下面是原来的说明，留作来历。**

**朝夕心愿右上角贝壳的分值标签，积分 200 时读出来。** 现在它和积分 OCR 成一行（「20200」），永远是「没读到」，于是拍照的决定在朝夕心愿总落到「有心愿没读到 → 照常做」。要求（协调者原话的意思）：按位置把标签自己的框和积分分开；两张帧上都认出标签时像别的标签一样点一下（只选中），说明栏读说明；守卫和别的标签一样；分不干净就仍是「没读到」。测试每个条件一个变异；设备：锁空时 runner 跑一次朝夕心愿，开关全关（只读）。在设备上站住了再推（推之前 `gh run list` 看走路线的那轮跑完没有：每次新推送会取消上一轮工作流）。
第六十三任量好的数（12-10 11:22 真帧 `.build/l60/run2/back-每日灵感/20261210-112233-162-pagetap-decide.png`，积分 200，积分行 y 359）：
- 贝壳标签的数字（灰色，最小通道约 140–190）在 y 341–355、x 1083–1114；左边的星在 x 1045–1078。
- 积分的数字（纯白，最小通道 >200）在 y 353–367、x 1100–1131；指针星 x 1140–1170。上下重叠 3 行（353–355），左右重叠 1100–1114。
- 今天日志里第 4 个槽框 `(1010,318,100,60)` 读成「20」`[1037,324,72,50]` 或「29」：框的右边切到了标签。
方案（没写代码）：只在积分 > 0 时，在积分数字上沿之上开一个框读标签，例如 `(1000, 行−45, 140, 38)`（积分 200 时 y 314–351，切掉标签最下面 3 行）。这个框里读到的、正好一个、标签大小、底边不超过「行−7」的 100/200/300 才算标签，这个框里不做积分带排除（`allowed_box` 的 `SCORE_BAND`），点的时候用这个框本身（不放大成 `WIDE_TAP` 的 200×130，否则又把积分框进来、读成一行被拒）；点击点是标签框中心（约 (1098,346)，在积分数字上方约 7 像素）。`_scan` 里「积分旁边…读不出」这一行改成：这个框一个标签都没找到时才写。**先离线验证**：切掉 3 行以后 OCR 还读不读得出「200」（用 `.build/l60/findlabels.py` 的写法，重任务上锁，就用上面那张帧和同目录的 confirm 帧）；读不出就别做，报协调者（可能要换成按颜色分开：标签灰、积分纯白）。
**还要交给协调者的已经交了**：上游召唤流星、漂流瓶、素材激化、魔物试炼怎么做（第六十三任 14:1x 发的表；要不要做由协调者问维护者）。不据此做任何东西。

## 任务和开关（设备上跑过什么）

「安卓全套日常（预览）」预设 9 项，12-10 06:09–06:15 新一天整套逐个跑过 9/9（开关全关）：
挖掘 `MaaNikki_Android_Dig`、幻境 `MaaNikki_Android_Realm`、朝夕心愿 `MaaNikki_Android_Zhaoxi`、星海拾光 `MaaNikki_Android_Xinghai`、奇迹之旅 `MaaNikki_Android_MonthlyPass`、邮箱 `MaaNikki_Android_Mailbox`、兑换码 `MaaNikki_Android_RedeemCodes`、每周免费礼包 `MaaNikki_Android_WeeklyFreeGifts`、巅峰赛 `MaaNikki_Android_Crown`。

**读心愿和计划（第六十任，`android/wish_scan.py`）**：朝夕心愿、星海拾光开页后先读，再按原样做开关和领取。每个能读到的分值标签点一下（只选中，说明栏换字），读说明、按上游规则（`wish_rules.py`）分类，在任务结果里写：每个心愿的分值、内容、进度，哪个开关能做（C 拍照、D 点赞是本任务的，能看到开没开；A 注入活跃能量、B 再次挖掘、星光结晶是别的任务的，看不到），安卓做不了的（上游能不能做、要不要维护者批准），然后「积分现在 X；这次开着的开关能做到 Y；再打开 …，最多到 Z；安卓还做不了：…」。开关开着时（第六十三任起，风险 706，`wish_scan.wanted`）：先读；读到需要它的未完成心愿，或者有没读到的，才回大世界拍照/点赞（今天做过就被记录跳过），再开页领取；读到的同类心愿已完成，或者全读到、没有需要的，就不回大世界，结果里写一行原因。发光标签严格对上算读到（`wish_scan.matched`）。
规则（协调者 12-10）：读不到的只报「没读到」，**从不因此停任务**；只有点了标签以后页面不是单纯选中（奖励层、多了按钮、页面变了）才照设计停下（`WishStop`），停后用页面自己的守卫返回回大世界。读不到的已知情况见风险 705。设备上 12-10 11:22–11:46：runner 三段、客户端一段，最后两次两边读全（朝夕心愿 3 个、星海拾光 4 个）。
不在预设里：每月兑换 `MaaNikki_Android_MonthlyExchange`；星光结晶（预览）`MaaNikki_Android_Crystals`（走路线的任务，客户端只跑过 3/3 只报告的那条路）。

开关（`--option 名字=值`，都默认关；维护者 12-09 批准了 A、B、C、D、E，「都可以」，但开关一直默认关）：
- A `AndroidRealmSpend=Yes`（幻境注入活跃能量）：真注入过一次（12-10 第四十九任，能量 230→30）；之后两次都碰到「祝福闪光数量溢出」（05:00 时 1015/1000），游戏不注入，任务点「取消」退出。
- `AndroidRealmLevel=Fuming`（选福鸣之井试炼，默认 `Last` = 列表最后一关）。
- B `AndroidDigRepeat=Yes`（再次挖掘）：**没跑过**，要等维护者的挖掘队列挖完。
- C `AndroidZhaoxiPhoto=Yes` / `AndroidXinghaiPhoto=Yes`（拍一张照片）：12-10 03:09 第一次真拍，05:02 由任务自己拍完、回到大世界。每个游戏日每个账号一张（记录在拍之前写），第二个开关看到今天拍过就跳过。从 12-10 起只在心愿需要（或有没读到的）时做（风险 706）。
- D `AndroidXinghaiLike=Yes`（星绘图册第一屏第一张卡点一个赞，不用投票次数）：12-10 07:3x 由任务点过（点赞数 +1，拇指变红，票数不变）。每个游戏日一次。也只在心愿需要（或有没读到的）时做。12-10 13:19 runner 四个心愿读全、没有点赞心愿 → 跳过。
- E `AndroidExchangeSpend=Yes`（每月兑换）：12-10 04:12 第一次真兑换；这个月共鸣水晶已兑完。

## 守卫的样子（三行）

每一下都在两张新截的、确认游戏在前台的图上决定和确认（同一页、同一处，`CONFIRM_TOLERANCE` 内），旁边 40 像素内没有危险词（`pages.FORBIDDEN` 加各任务自己的词，比如 `DAILY_WORDS` 的立即前往、星光小铺）。
点之前设备上不能有按着的触点，点完必须由设备确认抬起（`dumpsys input`），触摸标记从点之前到确认抬起一直在盘上。
认不出的画面、没见过的画面、状态对不上：照设计停下，存那张帧（遮住 UID），不重试，不猜。

## 开放项（带条件）

1. **B**：挖掘报「队列挖完」时，先只读再次挖掘的选择框（「挖掘产出」框里的「确认收获」「再次挖掘」），报协调者，等他的话再点。
2. **A 注入以后关闭**那一步：等协调者说祝福闪光已经低于上限（要维护者先在游戏里用掉）再看；之前的 A 只会走溢出那条路。
3. **「回到顶部」**（风险 701）：每月兑换列表停在下面时任务会点一下右下角的圆钮，设备上还没真点过。
4. **一次领取多档**（风险 700、703）：06:03 见过一次点 100 分把 100、200 都领了；07:3x 星海拾光一下领了 200、300，任务却停在「没有看到它变成已领取」（703）。从 `bf2326b8` 起领取等待时每帧写一行 `claim read {...}`（数据目录 `logs/android/messages/` 的任务消息文件里，display 为空的 detail 行）。**12-11 第一次领取时读这些行**，看是积分、指针还是页签读不出。
5. **点赞「同一张卡显示灰色」**（风险 704）：点过赞的卡重新打开页面后是不是还是红拇指没见过；任务看到本地记录里的同一张卡却是灰的就停下（记录，不再点）。
6. **读心愿**（风险 705）：选中的那一个标签发光（星海拾光读成「20」，分值写「约 N 分（按上游的规则）」；它的标签被找到、却在点的两帧上没读稳时，「没读到」那一行写「多半就是一开始选中、标签发光的那个」，12-10 11:46 客户端两边各一次）；积分 200 时朝夕心愿右上角贝壳标签和积分连成一行（第六十五任起单独一个框读，风险 707，见开放项 8）；打勾的不显示标签。发光标签现在严格对上时算读到（风险 706，`wish_scan.matched`），设备上还没遇到过。每次读的数据在任务消息文件里（display 为空的 detail 行）：`wish labels <页签> pass N: [...] slots [...]`、`wish tap refused ...: <原因> raw [...]`、`wish reading ended ...`。12-11 第一次整套时看这些行。
7. **覆盖表**（第五十九任交协调者；第六十三任 12-10 14:1x 补了召唤流星、漂流瓶、素材激化、魔物试炼在上游怎么做、花什么）：上游规则里安卓缺的：素材激化、魔物试炼、放置摆饰、留声机、动物互动、召唤流星、采集植物、合影路线、捕虫、投递信笺、泡泡、打怪、升级祝福闪光。**不据此做任何东西，等协调者**（素材激化、制衣要维护者批准）。 **魔物试炼只读勘察（第六十五任 12-10 14:36）**：日历→幻境挑战→左边「魔物试炼幻境」（探针只读标签，只在幻境挑战页），不用走路；默认选中「无畏心芒试炼」（今日奖励 3/3，收取奖励消耗 20），下面「巨石岩仔」5 个子关，往下要滚才有别的（「攀越」这一屏没看到）；「快速挑战」「挑战」只在右侧关卡详情里。要不要做由协调者问维护者，什么都没做。
8. **贝壳标签在别的积分**（风险 707，第六十五任 12-10）：单独的框 `wish_scan.SHELL` 只在朝夕心愿积分 200 时有（那时积分数字在 y 353–367，和标签挤在一起，这是今天 15 张帧和设备上一次量到的唯一情况）。积分 0（不画积分和指针）、100、300、400、500 时积分数字在别的行，不和标签挤，贝壳标签照旧由第 4 个槽框 `(1010,318,100,60)` 和整行读（积分带排除盖不到它）；**这几种积分没有一张保存帧、设备上也没读过**。读不到时：读到了但点的两帧没读稳 →「没读到」，照常做开关；**一次都没被任何读法找到 → 什么都不报**（代码不数心愿个数，计划可能写成「全读到」、拍照判断成「没有需要」）——这是原来就有的缺口，不只贝壳。另外标签今天量到的位置 x 1040–1149 常超出第 4 个槽框的右边 1110，那时只剩整行读。贝壳的分值换了（100/300）框照样认；明天如果右上角不是贝壳、标签挂得更低，200 分时也可能读不出（照旧报没读到）。**12-11 0 分第一次跑时看 `wish labels … pass 1` 行里有没有 x≈1040–1150、y≈330 的标签**，没有就报协调者（可以把 SHELL 推广到 0/100/300 分，要先有那几种积分的帧来验证）。

## 工具和命令（都在 `android-pages` 里跑）

- 锁：`/tmp/maanikki-heavy.lock`（原子 `mkdir`，写 `owner`，例 `lead 60 (pages) <时间> session N`；整段会话持有，结束 `rm -rf`；取不到就什么都不跑，不排队、不放后台）。识别器、重放、测试文件都是重任务，约 2 分钟一段，线程 2。
- 第六十五任的脚本 `.build/l65/`（同 l63 一套，字样已改成 lead 65）：`shell.py 帧...`（离线读贝壳框的候选，重任务）、`rows.py 帧...`（读整帧文字行，不读 UID 角，重任务）、`muts.py`（风险 707 的变异检查）；12-10 的会话记录在 `.build/l65/s1/`。
- 第六十三任的脚本 `.build/l63/`（同 l60 的一套，`run1.sh` 改成 zsh、每项带开关：`WAIT=秒 RUN=名字 zsh .build/l63/run1.sh "入口,开关=Yes,开关=Yes" ...`，`WAIT` 是等锁的秒数；`client_wish.sh` 用 `start-cd.json`，两项开着拍照/点赞；`mutw.py` 是 wanted/matched 和 collect 决定的变异检查；`uidscan.py 拒绝名单 目录` 只报条目号和次数）。**调试客户端的数据目录（`.build/l25/client-home/Library/Application Support/MXU`）有自己的拍照/点赞当天记录**：开着开关跑客户端之前，把 runner 数据目录同一账号的 `photo_record.json`、`like_record.json` 复制过去（`cp -n`），否则会真按快门/真点赞。
- 第六十任的脚本 `.build/l60/`（换人先把里面的 `lead 60` 改成自己的）：`run1.sh 入口...`（`RUN=名字 BACK=1 PID_EXPECT=pid` 可选：取锁、预检必须大世界和两个账号之一，不在大世界时只在 pid 不变时用守卫返回；一项一项跑 runner，不是 succeeded 或 pid 变了就停）、`client_wish.sh`（调试客户端跑 `start-wish.json` 里的两项）、`findlabels.py 帧...`（离线读标签、按钮、说明，重任务）、`mutate.py`（wish_scan 的变异检查）。第五十九任的 `.build/l59/`：`session.sh 标签 TAG`（先查预览进程，取锁，取不到就退出；然后 `devstate` 和预检）、`take.sh`、`lock.sh take|release`、`heavy.sh 秒 标签 命令`、`preflight.sh`（只截图：画面类别、账号对拒绝名单只报第几条、pid、焦点、触摸）、`devstate.sh`（pid、焦点、触摸、exit-info 条数）、`s1.sh`/`s1back.sh`（打开、离开每日灵感）、`ocr_daily.py 帧...`（离线读每日灵感：积分、圆圈、选中的心愿、文字行，UID 区域去掉）、`dry_wish.py`。
- 探针：`.venv/bin/python scripts/android/probe.py --screencap gzip <子命令>`；`hudtap calendar|menu|...`、`pagetap --title 页 --text 标签|--back|--node 节点`、`capture --out 目录 --count N`、`screen --frame PNG`。每次输入记在 `.build/android/input-log.jsonl`。
- 运行器（一项任务一次）：`timeout 600 .venv/bin/python scripts/android/runner.py run <入口> --data-root /Users/jie/.paseo/worktrees/0ew1szz5/android-on-upstream/.build/android/runner-data --timeout 540 --purpose "..." [--option 名字=值]`；结果在 `.build/android/runner-runs.jsonl` 最后一行（status、agent_messages、touches），日志 `.build/android/runner-logs/`。逐个跑整套的写法见 `.build/l53/preset.sh`、`.build/l53/rr2.sh`（路径和 owner 字样要改）。
- 调试客户端：`.build/l60/client_wish.sh` 或 `.build/l57/client_run.sh`（用 `.build/l25/client/` 的 launch 和 api；可执行文件 `.build/cargo-target/debug/mxu`；快照 `.build/l25/snap` 现在在 `31deced7`（本地提交，内容等于推送的读心愿），换快照：`git -C .build/l25/snap fetch <android-pages> p8-pages && git -C .build/l25/snap checkout --detach FETCH_HEAD`，再在快照里 `python3 -I scripts/android/dev_home.py --home .build/l25/dev-home --python <android-on-upstream>/.venv`）。
- 预览包：`scripts/android/package_macos_android.sh --out .build/android-package-N --build N --python /Users/jie/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none`（重任务，先 commit）；检查：`package_android.py verify --out 目录`、拒绝名单里的 UID 在包里 0 个、SHA256、版本、`.build/l57/pv/check.sh APP headless|device`（不点）。现有 `.build/android-package-3` 到 `-7`（`0.9.44-android.7` 最新，第六十三任 12-10 13:37 从 `cd91c609` 打）：**永远不删、不移、不覆盖**。
- 推送前：安卓测试（`scripts/test_android_*.py`，45 个文件，`.build/l57/suites.sh` 每个文件单独上锁）、`check_rust_cfg`、`check_seam`、`check_uid_literals.py`（树，和 `--commits A..B`）、CPU 推理检查；动了客户端时 `cargo test --lib`（重任务）。只改文档时跑 `check_uid_literals`（树和提交）。推完看 fork 的两个工作流。

## 账号和设备的规矩

- **维护者的真实账号**，维护者的客户端也登着同一个号：重复登录提醒、断线框、没输入时画面在变、游戏不在前台：停下，什么都不点，告诉协调者。游戏退出、重启、崩溃：停止一切，报时间。
- 只用 ADB（`127.0.0.1:5555`，adb 外面套 `timeout`；shell 回「error: closed」= BlueStacks 的 ADB 开关关了，告诉协调者）。不启动、不退出、不改 BlueStacks、游戏、维护者的应用；预览数据目录 `~/Library/Application Support/MaaNikki-Android-Preview/` 只读；不用 `osascript`，不合成电脑输入。
- 每次会话：先查没有维护者预览的进程（`android-package*/MaaNikki.app` 下面），要真能拦住；预检只截图；pid 和 `dumpsys activity exit-info` 前后各读一次；每一下都确认抬起；结束时角色在大世界 HUD；告诉协调者「拿到」（带预计）和「释放」（带数字）。约 10 分钟一段。
- 永远不点：付费和钻石、抽卡、聊天和社交、设置和账号、删除、投稿/留影/分享/编辑照片、收藏（心）、剧情和 NPC 对话、立即前往、追踪、星光小铺、购买等级、晶石兑换、巅峰赛挑战、家园、安卓系统对话框。批准过的花费只有 A–E 这五个开关里任务自己点的那一下。第一次见到的画面照设计停下。
- UID：帧和日志里有（HUD 左下角；美鸭梨菜单资料面板约 x 940–1135、y 300–325）。只在本机看遮过的裁剪；代码、测试、提交、消息里永远用 `123456789`。UID 检查要 `MAANIKKI_UID_DENYLIST=/Users/jie/.paseo/worktrees/0ew1szz5/orange-spider/.build/uid-denylist`（两个账号都在里面）。

## 12-11 新一天的整套预设（05:00 以后；照这一段做）

- **起飞前**：本地时间过了 05:00（游戏 04:00 换日）。锁空着，用 `mkdir` 拿到并整段持有；走路线没有运行在跑；没有维护者预览的进程。读游戏 pid（`timeout 20 adb -s 127.0.0.1:5555 shell pidof com.papegames.infinitynikki`）和 `dumpsys activity exit-info com.papegames.infinitynikki` 的条数（12-10 一直是 pid 31964、16 条）。截一张图（`.build/l59/preflight.sh`，什么都不点）：账号必须是拒绝名单里的一条（12-10 是第 2 条）；画面是大世界 HUD，或者新一天的签到页「点击领取今日奖励」（不手点，第一个任务自己处理签到）。别的画面：不跑，告诉协调者。
- **命令**（在 `android-pages` 里，代码等于 `origin android-on-upstream`），按这个顺序一项一项跑，上一项不是 succeeded 就停下：
  `D=/Users/jie/.paseo/worktrees/0ew1szz5/android-on-upstream/.build/android/runner-data`
  `timeout 600 .venv/bin/python scripts/android/runner.py run <入口> --data-root $D --timeout 540 --purpose "12-11 fresh-day preset" <开关>`
  1 `MaaNikki_Android_Dig`（不加开关：B 关）；2 `MaaNikki_Android_Realm`（不加：A 关，关卡默认）；3 `MaaNikki_Android_Zhaoxi --option AndroidZhaoxiPhoto=Yes`；4 `MaaNikki_Android_Xinghai --option AndroidXinghaiPhoto=Yes --option AndroidXinghaiLike=Yes`；5 `MaaNikki_Android_MonthlyPass`；6 `MaaNikki_Android_Mailbox`；7 `MaaNikki_Android_RedeemCodes`；8 `MaaNikki_Android_WeeklyFreeGifts`；9 `MaaNikki_Android_Crown`。每月兑换和星光结晶不跑（E 关；结晶归协调者另排）。
- **算成功**（每项 runner 的 status 是 succeeded，输入全部确认抬起）：挖掘「没有可收获的挖掘」或点「确认收获」收下（报队列挖完就按开放项 1 告诉协调者）；幻境报关卡、能量、高倍，开关关不注入；朝夕心愿先开页读心愿、报计划，然后按第六十三任的规则（风险 706）写一行拍照的决定：读到没完成的「拍照」心愿（朝夕心愿常见 100 分）→「今天有需要拍照的心愿（「拍照」），开关开着，拍一张」，回大世界拍照（快门→预览页→两次返回→大世界），再开页；全读到、没有拍照心愿→「今天没有需要拍照的心愿，没有拍」，不回大世界；有没读到的→「有心愿没读到（…），不知道它要不要拍照；开关开着，照常拍一张」，照样去拍。新的一天积分从 0 开始：贝壳标签的单独框只在积分 200 时用，0 分时它走普通的读法（开放项 8），看 `wish labels` 行里有没有它。之后读积分、领亮着的档、点掉奖励层。星海拾光先读心愿、报计划，两行决定：拍照——只有「拍下…你的存在」那种才算（星愿碎片拍照、合影都不算）；就算要拍，也会被朝夕心愿刚写的今天的记录跳过（「这次不再拍」）；点赞——读到没完成的「星绘图册点赞」心愿或者有没读到的，才去星绘图册第一张卡点一个赞（拇指变红、点赞数 +1、票数不变），否则「今天没有需要点赞的心愿，没有点赞」。发光的那个标签被拒时，只有严格对上才算读到（计划写「分值按位置和上游规则对上」），否则算没读到、照常做。再领档；奇迹之旅领旅行任务奖励或报没有；邮箱领附件或报没有；兑换码报新码或没有；每周礼包领免费的或报售罄；巅峰赛领嘉奖或报领完。
- **计划**：把两项结果里的心愿计划和拍照、点赞的决定行原样抄给协调者（只有中文消息和数字），说明决定和读到的心愿对不对得上（比如有拍照心愿却跳过了：那是漏读，立刻报）；有「没读到」时，读消息文件里的 `wish` detail 行。
- **领取停下时**：读这次的任务消息文件（`$D/logs/android/messages/` 最新的文件）里的 `claim read` 行和 `landed_reason`，抄下数字和标签（开放项 4）；不重跑这一项，告诉协调者。
- **要存**（只在本机）：`runner-runs.jsonl` 里这几行、`.build/android/runner-logs/` 这次的目录、`$D/logs/android/on_error/` 的图、消息文件。报告只发数字和中文消息，不发图、不写 UID。
- **结束后**：大世界 HUD；pid、exit-info 再读一次，五分钟后再读一次；释放锁，告诉协调者每项的结果和输入次数。
- **永远不点**：任务自己发的之外，什么都不点；不手动关任何框。出现任何对话框、重复登录、断线、游戏不在前台：停下，什么都不点，报告。

## 编号

页面线风险用 300–399（已用完）和 700 起；**下一个页面线风险编号：708**（走路线用 ≤299 和 400–699）。

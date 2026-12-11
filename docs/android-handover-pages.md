# 页面线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的页面线读这一份就够，不要读计划文档（太长）；要查某条风险的来历，去计划文档的「风险」一节按编号 grep。**

写于 2026-12-11 17:3x，第七十六任 → 下一任页面线。

## 分支

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-pages`，分支 `p8-pages`，只推 `origin android-on-upstream`（先 fetch，只快进）。三条线（页面、走路、速度）都往这里推；推之前 `gh run list -R jie-lyu/MaaNikki`，带代码的一轮在跑就等它（新推送会取消上一轮）。
- 第七十六任推了 715（魔物试炼一步）、716（HUD 标签行截断）和这一篇，同一次推送。预览包 `0.9.44-android.9` 不含 714–716（见「预览包」）。
- 里程碑（维护者 12-05）：「做到能做日常任务的程度等我来测试吧」。家园不做。
- 没有 Codex（维护者 12-10：「先不要gpt review了，没额度了」）。自己的测试、每个守卫一个变异，然后设备。

## 下一任要做的

1. **素材激化**（维护者 12-11「按照windows版逻辑做，允许各跑1次任务」；协调者 12-11 16:4x 的条件，下面全文）：先勘察，再建，再真跑一次。走路线今天的结晶已跑完，「前往」的禁令已解除（协调者 17:0x）。
2. **12-12 新的一天**（下面的清单）：第一次跑 714 在设备上；715 魔物试炼开关可以开着跑一次看「心愿需要时」的路（今天的记录到 04:00 失效）。
3. 提议（不建，协调者和维护者定）：细的文字检查统一成一个帮手（第七十三任的实验：每张现场帧是一次 OCR 抽签；716 是同一类：实验 78 测得 HUD 标签行的切分在静止 HUD 上 22 % 的帧会变，`.build/quality/report.txt`）。
4. 下一个预览包（`-10`）的说明写 714–716，删掉 `package_android.py` 的 `NOTES_TEXT` 里「第一张卡的图片在拇指正下方有分界线时认不出、停下」那条。

## 素材激化：上游的路（第七十六任读的，没勘察过）
- （不是页面上的扫荡：进幻境地图、走路、交互、花背包材料）
- 1 奇想日历 → 2 幻境挑战 → 3 「素材激化幻境」（Jihua_Entrance）→ 读双倍余量和页面能量（< 10 不做）→ 4 「前往」（Jihua_Go）→ 加载进幻境大世界（在家园会跳大地图 → 先传送花愿镇）→
- 5 找「素材激化台」交互提示，没有就按住「前进」0.5 秒一次、最多 5 次（共 2.5 秒）→ 交互键 → 激化台界面 → 6 点产物「闪亮泡泡」→
- 7 投材料：首选/备选「星荧草」「纽扣松果」「小绵菊」（背包材料，每格一个数量框，默认数量）→ 数量框「确认」→ 8 「最终确认」（Jihua_FinalConfirm）→
- 9 动画跳过键 → 恭喜获得层点掉 → 10 离开：按住「后退」3 秒穿过传送门 → 大世界 → 奇想日历 → 幻境挑战入口可用才算离开；不行就传送到星海无界枢纽。
- 花费：每份 10 活跃能量（MIN_ENERGY["jihua"]）+ 背包里的激化材料；读数：数量框数量（JihuaCount）、「消耗 N」行（485,408,320,36）。

**协调者的条件（12-11 16:4x，原意）**：一次 = **一份**（10 活跃能量 + 上游默认顺序挑中的那种材料一份），产物上游默认「闪亮泡泡」。
- 「前往」进幻境会移动角色、挡别人：整段在幻境里都拿着锁；回到干净的大世界 HUD 才放；「释放」消息里写角色站在哪。速度线要角色静止在大世界的短截图时段：步骤之间放锁。
- 「幻境」页上的「前往」要自己的窄例外（标题完全一致、按钮的框、它所在的行；一个风险号），像小地图和共鸣商店的例外。别处的「立即前往」永远不点。
- 推摇杆和交互键：**调用**走路线现成的原语（带斜坡的摇杆推、按新帧规则的按键），`gesture.py`/`move.py` 一行不改；要改先问协调者。不走路线，不浮空。
- 守卫（在上游流程之上）：幻境里的 HUD 认作自己的画面类别或有自己的地标（先勘察；认不出的画面什么都不发）；交互键之前两张帧上提示正好是「素材激化台」（别的提示、NPC、对话：停）；投料之前读到产物名、材料名和拥有数；最终确认显示数量 1、10 活跃能量；之后能量正好 −10、材料正好少一份。背包没有那种材料或能量 <10：不做，离开，不点。
- 离开：先按上游的办法（后退推过传送门）。推完不是大世界 HUD：停下告诉协调者（传送到无界枢纽是走路线的代码，协调者到时再定）。
- 真跑的最终「确认」之前：给协调者一行（产物、材料、拥有数、消耗），对得上就不等回复接着做。
- 勘察建议：先只到「素材激化幻境」页读（标题、前往、双倍余量、能量），给「前往」加探针的窄例外再进；进去以后每一步先截图读，不认得就停。笔记全文 `.build/l76/upstream.md`。

## 12-11 第七十六任做了什么

- **715 魔物试炼**（`agent/android/monster.py`）：开关 `AndroidZhaoxiMonster`（默认关；客户端 `OPTION_NODES` 8 项）；只在读到未完成的「魔物试炼」心愿时做（`wish_scan.STRICT`：有心愿没读到不算），开发变量 `MAANIKKI_ANDROID_DEV_MONSTER=当天游戏日` 时不看心愿。日历 → 幻境挑战 →「魔物试炼幻境」（入口卡在浮动，两帧框常差 >8 px，靠 until_settled 再决定）→「挑战幻象贪婪囚鸟·攀越」（游戏记住选中，打开时列表就滚到它；没选中只点看得见的那一行，不滚）→ 快速挑战 → 和祝福闪光同一个「试炼奖励」框（`realm` 的框函数加了 `page` 参数，A 不变）。两张点击帧上数量 1、`per` 40、能量 ≥40 才点「注入活跃能量」；记录 `monster_record.json` 在点之前写；之后奖励层、页面能量正好 −40、三个返回箭头。点之前任何不对：取消，按 709 退回（三个箭头，只认这三页）。
  - 设备：勘察 16:26–16:32（帧 `.build/l76/dev/s/`）；真跑 17:01–17:03 能量 195 → 155，任务 succeeded；17:04 同日第二次被记录拒绝、不进幻境。今天的朝夕心愿没有魔物试炼心愿，积分 200 不变。测试 18 个，变异 `.build/l76/mutmon.py` 19/19，离线 `.build/l76/evalmon.py` 12 张勘察帧。
- **716**（`pages.cut_label_row`）：16:53 第一次真跑，日历快捷入口被共用守卫拒（整帧 OCR 读成「共鸣 奇迹之旅活动大厅奇想日历无限之」）。现在：框在 `actions.LABEL_ROW` 内、按屏幕顺序连续的标签再接下一个标签 ≥2 字的前缀、前缀里没有危险词，才算标签行；其余照旧，危险词仍单独定位。停下那张帧离线放行，四张正常帧不变；变异 `.build/l76/mut716.py` 10/10。
- 探针：`SURVEY_LABELS` 加了「挑战幻象贪婪囚鸟·攀越」和魔物试炼幻境上的「快速挑战」；`layertap --realm-cancel` 也认魔物试炼幻境上的框。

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
开关（`--option 名字=值`，都默认关；维护者 12-09 批准 A–E，「都可以」）：A `AndroidRealmSpend`（注入活跃能量；祝福闪光溢出时游戏不注入，任务点取消）、`AndroidRealmLevel=Fuming`、B `AndroidDigRepeat`（没跑过，等队列挖完）、C `AndroidZhaoxiPhoto`/`AndroidXinghaiPhoto`（每游戏日每账号一张，记录在按之前写）、D `AndroidXinghaiLike`（上面一行从左到右第一张认得出的卡一个赞，不用票，每游戏日一次；714）、E `AndroidExchangeSpend`（每月兑换；本月共鸣水晶已兑完）、魔物试炼 `AndroidZhaoxiMonster`（715，维护者 12-11 允许；今天已真跑一次）。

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
10. **覆盖表**：上游有、安卓缺的（召唤流星、放置摆饰、星芒之翼合影、采集植物、小游戏等）不据此做任何东西，等协调者。素材激化见上面；魔物试炼已做（715）。
11. **715 只真跑过一次，走的是开发变量**；「心愿需要时」那条路（读到未完成的魔物试炼心愿）在设备上没走过。勘察时「魔物试炼幻境」入口卡浮动，七次里两次两帧对得上。
12. **716 只在一张停下帧和四张正常帧上验证过**；实验 78 的 22 % 里别的切分样子（例如「…无限之心 任务」拆开）没逐个看。

## 工具（都在 `android-pages` 里跑）

- 锁 `/tmp/maanikki-heavy.lock`（原子 `mkdir`，`owner`；结束 `rm -rf`）。识别器、重放、测试文件都是重任务，约 2 分钟一段，线程 2。**外层 `timeout` 杀掉变异脚本时它来不及还原源码：杀过以后先 `git diff`。**
- 第七十六任 `.build/l76/`（owner 字样「lead 76」，换人先改）：`heavy.sh`、`suites.sh`、`dev/`（take/gate/pf/trip/release/own、`p.sh 名字 探针参数`、`run.sh 名 入口,选项=值`）、`evalmon.py`、`fwn.py`（日历快捷入口的守卫在帧上）、`mutmon.py`、`mut716.py`、`upstream.md`。**heavy.sh 等锁时不要放到后台**：先看锁空再跑。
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

页面线风险用 300–399（已用完）和 700 起；**下一个页面线风险编号：717**（走路线用 ≤299 和 400–699，速度线 800 起）。

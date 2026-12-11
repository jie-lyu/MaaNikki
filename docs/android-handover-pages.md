# 页面线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的页面线读这一份就够，不要读计划文档（太长）；要查某条风险的来历，去计划文档的「风险」一节按编号 grep。**

写于 2026-12-11 18:3x，第八十任 → 下一任页面线。

## 分支

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-pages`，分支 `p8-pages`，只推 `origin android-on-upstream`（先 fetch，只快进）。三条线（页面、走路、速度）都往这里推；推之前 `gh run list -R jie-lyu/MaaNikki`，带代码的一轮在跑就等它（新推送会取消上一轮）。
- 第七十九任和第八十任推了 717（「前往」的窄例外和勘察工具）、素材激化的读帧、718（素材激化一步）和这一篇。预览包 `0.9.44-android.9` 不含 714–718。
- 里程碑（维护者 12-05）：「做到能做日常任务的程度等我来测试吧」。家园不做。
- 没有 Codex（维护者 12-10：「先不要gpt review了，没额度了」）。自己的测试、每个守卫一个变异，然后设备。

## 下一任要做的

1. **12-12 新的一天**（下面的清单）：第一次在设备上跑 714；两个新开关（715、718）关着。
2. **素材激化（718）第一次由任务自己点「激化材料」**：要维护者经协调者再批准一份；今天那份已用（记录到游戏日 12-11 结束）。看「设备上证明了什么」。
3. 提议（不建，协调者和维护者定）：细的文字检查统一成一个帮手（每张现场帧是一次 OCR 抽签；实验 78：HUD 标签行切分在静止 HUD 上 22 % 的帧会变）。
4. 下一个预览包（`-10`）的说明写 714–718，删掉 `package_android.py` 的 `NOTES_TEXT` 里「第一张卡的图片在拇指正下方有分界线时认不出、停下」那条。

## 718 素材激化（`agent/android/jihua.py`，第七十九任读帧、第八十任流程）

- 开关 `AndroidZhaoxiJihua`（默认关；客户端 `OPTION_NODES` 9 项）；心愿码 J，严格（有心愿没读到不算）；开发变量 `MAANIKKI_ANDROID_DEV_JIHUA=当天游戏日` 时不看心愿；记录 `jihua_record.json`（点「激化材料」之前写）；开发变量 `MAANIKKI_ANDROID_DEV_JIHUA_STOP=slot` 让任务停在放好材料的激化台上（停前写记录），只开发用。
- 路：日历（能量 <10 不做）→ 幻境挑战 →「素材激化幻境」（卡 `MaaNikki_Android_RealmJihuaCard`）→ 页面能量 →「前往」（`MaaNikki_Android_JihuaGo` + `pages.jihua_go_row`，717）。**幻境的画面就是大世界的 `hud`**：进 = 前往点出去、之后见到加载画面（右下角百分比 `jihua.loading`）、再两帧 HUD；从此是「在幻境里」，直到走出去被证明。在幻境里停下就结束整轮（`realm.end_run`），角色留在原地；「没做」（框里名字/数不对、没有能用的材料、离 4 点刷新太近）先走出去再按 709 报没做。
- 幻境里：提示栏里只有一行、正好「打开素材激化台」，两帧一致才点；没有提示就往前推 0.5 秒（`gesture.joystick_step` 原样），每次在新的幻境帧上决定、那帧提示栏要空，最多 5 次；别的提示/NPC：停。
- 激化台：「闪亮泡泡」→ 材料只用一份正好 10 活跃能量的：纽扣松果，它的格子找不到或拥有数 0 才用小绵菊（拥有数读不出就没做）；**星荧草永远不用（一份 30），格子永远不滚**（偏离上游顺序，协调者 12-11 17:50）→「选择材料」框两帧：「请选择放入X的数量」、数量 1、预计获得 100、需消耗 10 带蓝色能量图标 → 框的「确认」；不对：点星形关闭，没做。
- 放好之后（`final_ready`，两帧）：闪亮泡泡选中、「消耗：10」、预计获得 100、按钮「激化材料」在原位、网格上只有一个「N/M」且是「1/拥有数」在那个格子里、右上能量读到且 ≥10 → 点一次「激化材料」（上游的最终确认）。之后（`watch_final`）：激化台、只有「跳过全部」的动画（**不点，等它自己结束**，约 25 秒内）、奖励层画进来，都等着；「恭喜获得」整层（`mailbox.is_claim_layer`）→ `realm.close_layer` 关掉 → 激化台两帧：「消耗：0」、能量正好 −10、那格拥有数正好 −1；不对就停（记录留着）。
- 出去：激化台返回箭头 → 幻境（两帧）→ 后推 1.5 秒，每次在两帧稳定的幻境画面之后、在新的幻境帧上决定，**从不推到加载画面上**，最多 2 次 → 加载画面 → 两帧 HUD → 证明：日历 → 幻境挑战页打开 → 返回箭头到 HUD。证明不了：停，告诉协调者（传送是走路线的代码）。

### 设备上证明了什么（12-11，账号第 2 条）

**一句话**：任务自己在设备上真跑过一次，走到放好材料的激化台（按设计停下）；「激化材料」（最终确认）和之后的一切（动画、奖励层、走出幻境、证明）是用守卫过的探针各点了一次，**在任务代码里只有测试证明**；任务第一次从头到尾自己跑完需要维护者的话（算第二次真跑）。

- 勘察 17:34–17:49（第七十九任，`.build/l79/survey.md`）。
- **真跑一次**：18:04–18:06 任务开发跑（`STOP=slot`）从 HUD 走到放好材料：能量 168，前推 2 次，纽扣松果 193，框都对，停在激化台（「消耗：10」，网格「1/193」），记录 18:06:04 写。18:07:37 探针 `layertap --jihua-final 纽扣松果:193` 点一次「激化材料」（两帧过 `final_ready`）。0.5 秒后激化台：能量 158、纽扣松果 192、「消耗：0」；然后只有「跳过全部」的动画（没点，自己结束）；「恭喜获得」（一个物品 ×100）探针 `--reward` 关；激化台 → 返回箭头 → 幻境 → 后推一次 → 加载 → HUD → 日历 → 幻境挑战页 → 返回两次。18:10–18:11 任务再跑：被记录拒绝，没进幻境，succeeded（积分 200）。
- **只用测试证明的**：任务自己点「激化材料」和之后的一切（`commit`、`watch_final`、`after_final`、之后的出去），「没做」时从幻境走出去，NPC/别的提示的停下，2 次后推仍在幻境的停下。`scripts/test_android_jihua_flow.py` 42 个，变异 `.build/l80/mutflow.py` 31/31（一个等价变异去掉了：`take_back_if_unsent` 自己会比计数）；离线 `.build/l80/evalflow.py`/`evalafter.py` 在勘察帧和真跑帧上都对。
- 今天朝夕心愿没读到素材激化心愿，激化算不算心愿完成没看到。

## 12-12 新的一天要看的（709–712、714 只有测试或没走到）

全套预设照常跑一次（开关按协调者的话开；**魔物试炼 `AndroidZhaoxiMonster` 和素材激化 `AndroidZhaoxiJihua` 两个新开关这一轮都关着**）。看任务消息文件（数据目录 `logs/android/messages/`）和停下帧（PNG，就是判断的那张）：
- **708** 相机：标题是「大喵相机」或「大喵相机·普通模式」都认；别的后缀停下是设计。
- **709** 拍照/点赞在按下之前停下：日志「X在按下之前停下了…今天的记录没有写；已经回到大世界，接着做后面的」，最后状态 failed，最后一行「…本项未完成。」；当天记录读回来确实没有。
- **711** 快门以后：每帧一行 `photo preview read {t, screen, verdict, waited}`；在 AFTER_WAIT 内等过去的帧不该停。
- **712** 领取以后：`dismiss layer redecide …` 最多 2 次；点完 ≥1.5 秒又见奖励层就再点一次，最多每个亮着的圆圈一次。
- **714** 点赞（D 开着时）：报告行写点的是哪张（「第一屏第一张卡」或「第一屏上面一行第二/三张卡」）和点赞数 a → a+1；`like_record.json` 和 `like_card.json` 里 `card` 是同一个号、哈希一致；之后投票次数不变。点的是卡 2/3 时：那张卡的拇指变红、卡 1 没变。三张都不过：停下的话带三张各自的数，按 709 退回，PNG 停下帧留着做离线复查。卡 1 红（今天别人或我们点过）：只报告，什么都不点。
- **710** 停下的话带「拇指形状 x.xx，要 ≥ 0.75」一类。

## 任务和开关

「安卓全套日常（预览）」预设 9 项：挖掘 `MaaNikki_Android_Dig`、幻境 `MaaNikki_Android_Realm`、朝夕心愿 `MaaNikki_Android_Zhaoxi`、星海拾光 `MaaNikki_Android_Xinghai`、奇迹之旅 `MaaNikki_Android_MonthlyPass`、邮箱 `MaaNikki_Android_Mailbox`、兑换码 `MaaNikki_Android_RedeemCodes`、每周免费礼包 `MaaNikki_Android_WeeklyFreeGifts`、巅峰赛 `MaaNikki_Android_Crown`。不在预设里：每月兑换 `MaaNikki_Android_MonthlyExchange`、星光结晶（预览）`MaaNikki_Android_Crystals`（走路线的）。
读心愿（`wish_scan.py`）：开页先读、报计划；开关开着时只在心愿需要（或有没读到的）时做（风险 706；花活跃能量的 M、J 严格：没读到不算）；读不到的只报「没读到」，从不因此停。
开关（`--option 名字=值`，都默认关；维护者 12-09 批准 A–E）：A `AndroidRealmSpend`、`AndroidRealmLevel=Fuming`、B `AndroidDigRepeat`（没跑过）、C `AndroidZhaoxiPhoto`/`AndroidXinghaiPhoto`、D `AndroidXinghaiLike`（714）、E `AndroidExchangeSpend`、魔物试炼 `AndroidZhaoxiMonster`（715，12-11 真跑一次）、素材激化 `AndroidZhaoxiJihua`（718，12-11 真跑一次，见上）。第二次真跑、默认开都要维护者经协调者的话。

## 守卫的样子（三行）

每一下都在两张新截、确认游戏在前台的图上决定和确认（同一页、同一处，`CONFIRM_TOLERANCE` 内），旁边 40 像素内没有危险词（`pages.FORBIDDEN` 加各任务自己的词）。
点之前设备上没有按着的触点，点完由设备确认抬起（`dumpsys input`）。
认不出的画面、没见过的画面、状态对不上：照设计停下，存那张帧（遮住 UID，PNG），不重试，不猜。

## 开放项

1. **714 设备上没跑过**（12-12 清单）；卡 2/3 点赞后的样子没见过。
2. **718 任务自己点「激化材料」没跑过**（上面）；动画会不会比 45 秒（`AFTER_WAIT`）长、奖励层里是不是总只有一个物品，只见过一次。幻境里日历的幻境挑战是什么样没看过（证明靠它打不开）。
3. **715 只走过开发变量**；「心愿需要时」那条路没走过。
4. 细文字检查统一（等决定）。
5. **`logs/android/` 不在客户端的存储配额里，从来不清**；上限是另一个决定。
6. **703**：领取以后 `claim read` 行积分都读成 0、指针读不到。原因没查。
7. **B**：挖掘报「队列挖完」时先只读「再次挖掘」的选择框，报协调者。
8. **A 注入以后关闭**：等协调者说祝福闪光低于上限。
9. **701「回到顶部」、704 点赞灰卡**：设备上没见过。
10. **705、707 读心愿**：发光标签、贝壳标签在 0/100/300 分时没帧；12-11 朝夕心愿 200 分的标签有时没读到。
11. **覆盖表**：上游有、安卓缺的（召唤流星、放置摆饰、合影、采集、小游戏等）不据此做任何东西，等协调者。
12. **716** 只在一张停下帧和四张正常帧上验证过。
13. 探针的 `steps`/`gesture` 原始手势不看画面：只给人一步一步用（每推一次先截图读），产品代码不用它。

## 工具（都在 `android-pages` 里跑）

- 锁 `/tmp/maanikki-heavy.lock`（原子 `mkdir`，`owner`；结束 `rm -rf`）。识别器、重放、测试文件都是重任务，约 2 分钟一段，线程 2。**外层 `timeout` 杀掉变异脚本时它来不及还原源码：杀过以后先 `git diff`。**
- 第八十任 `.build/l80/`（owner 字样「lead 80」，换人先改）：`heavy.sh`、`suites.sh`、`dev/`（take/gate/pf/trip/release/own、`p.sh 名字 探针参数`、`run.sh 名 入口,选项=值`；开发变量要先 `export`）、`rows.py`（一帧所有行）、`evalflow.py`（流程的判断在帧上）、`evalfinal.py`（`final_ready`）、`evalafter.py`（最终确认之后的判断）、`mutflow.py`（31 个变异）、`back15.json`（探针的 1.5 秒后推，只给人一步一步用）。帧：`dev/s/`（final、after1–4、x1、lv1、w1、vhubc）、`slot.png`（放好材料的激化台）。
- 第七十九任 `.build/l79/`：`survey.md`（素材激化勘察的数字）、`evaljh.py`、`mutjh.py`（读帧 14 个变异）、`dev/s/`（勘察帧）。
- 第七十六任 `.build/l76/`（owner 字样「lead 76」，换人先改）：`heavy.sh`、`suites.sh`、`dev/`（take/gate/pf/trip/release/own、`p.sh 名字 探针参数`、`run.sh 名 入口,选项=值`）、`evalmon.py`、`fwn.py`（日历快捷入口的守卫在帧上）、`mutmon.py`、`mut716.py`、`upstream.md`。**heavy.sh 等锁时不要放到后台**：先看锁空再跑。
- 第七十四任 `.build/l74/`（owner 字样「lead 74」，换人先改）：`heavy.sh`、`suites.sh`（同第七十三任的）、`eval714.py`（24 张保留帧，新旧规则、节点、之后的视图）、`mut714.py`、`area.py`/`area2.py`（卡片之间的缝）。
- 第七十三任 `.build/l73/`：`heavy.sh 秒 标签 命令`、`suites.sh 文件...`（每个测试文件单独上锁）、`rep.py`（同一张图重复识别，`--cpu`、`--perturb`）、`b.py`（无损帧 vs JPEG/噪声）、`cons.py`（相邻帧）、`eval710.py`、`cards.py`、`mut710.py`。设备会话 `.build/l73/dev/`：`take.sh`、`gate.sh`、`pf.sh`、`trip.sh`、`release.sh`（同第七十二任的，只截图）。
- 第七十二任 `.build/l72/`：`muts.py`（708/709/711/712 的变异）、`camcheck.py`/`prevcheck.py`/`layercheck.py`/`det_like.py`、`scan_lb.json`（24 张星绘图册帧）、`shape710.py`、`dev/run.sh`（一项一项跑 runner）。zsh 里 `$P` 这种变量不拆词：命令写全或用 `bash -c`。
- 探针 `.venv/bin/python scripts/android/probe.py --screencap gzip …`（**swipe/steps/gesture 一定带 `--screencap gzip`**）：`layertap --jihua-prompt | --jihua-text 闪亮泡泡 | --jihua-material 纽扣松果|小绵菊 | --jihua-final 名字:拥有数 | --jihua-close | --jihua-back`、`hudtap calendar`、`pagetap --title 页 --back`、`layertap --photo-back`、`layertap --reward`、`capture [--count N --interval 毫秒]`、`screen --frame`。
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
- 永远不点：付费和钻石、抽卡、聊天社交、设置账号、删除、投稿/留影/分享/编辑照片、收藏（心）、第二个赞、红拇指、剧情 NPC、立即前往、追踪、星光小铺、购买、晶石兑换、巅峰赛挑战、家园、溢出框的确认、安卓系统对话框。批准过的花费只有 A–E 里任务自己点的那一下，以及 12-11 魔物试炼、素材激化各一次（都已用掉）。任务停下以后用探针回去，每次先问协调者。
- UID：HUD 左下角、美鸭梨菜单资料面板约 x 940–1135、y 300–325。只在本机看遮过的小裁剪；代码、测试、提交、消息里只用 `123456789`。`MAANIKKI_UID_DENYLIST=/Users/jie/.paseo/worktrees/0ew1szz5/orange-spider/.build/uid-denylist`（两个账号）。星绘图册上有别的玩家的名字和照片，也不出本机。

## 编号

页面线风险用 300–399（已用完）和 700 起；**下一个页面线风险编号：719**（走路线用 ≤299 和 400–699，速度线 800 起）。

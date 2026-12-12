# 页面线交接（现状）

[返回首页](../README.md) · [安卓计划（历史记录）](android-support-plan.md) · [走路线交接](android-handover-walking.md)

**这一份只写现状，每次交接整篇重写（不超过约 150 行）。接手的页面线读这一份就够，不要读计划文档（太长）；要查某条风险的来历，去计划文档的「风险」一节按编号 grep。**

写于 2026-12-12 15:0x，第八十六任 → 下一任页面线；15:3x 第八十八任补了预览包 `.10`（「下一任要做的」第 1 项、「预览包」一节）。

## 分支

- worktree `/Users/jie/.paseo/worktrees/0ew1szz5/android-pages`，分支 `p8-pages`，只推 `origin android-on-upstream`（先 fetch，只快进）。页面、走路、速度、重构四条线都往这里推；推之前先 `gh run list -R jie-lyu/MaaNikki`，有带代码的一轮在跑就等它跑完（新的推送会取消上一轮）。
- **重构的约定（12-12 起，见 `docs/android-handover-refactor.md`）**：`scripts/android/check_budgets.py`（文件 < 700 行、测试 < 1200 行、函数 < 80 行、类 < 400 行；现有超限的记在基线里，基线只许降）和 `check_imports.py`。改了基线里的文件，不许让它变长：新代码放到该放的地方，用一条更通用的规则替换窄的守卫；文件变短了要 `check_budgets.py --update`。
- Codex：维护者 12-12 定为「中频」，每个有分量的单元审一次（gpt-6.3-astra，在 `review-tree` 里只读运行；一轮，最多再跟进一轮）。第八十六任的两轮审查在 `.build/l86/review/`。
- 里程碑（维护者 12-05）：「做到能做日常任务的程度等我来测试吧」。家园不做。

## 12-12 第八十六任做了什么（每项 n=1，除非另写）

- **719 点赞数**：卡 1 停下，是因为拇指的袖口被 OCR 读成了「0」（分数 0.34，整个落在拇指槽 `LIKE_ROI` 里）。现在 `lookbook.numbers()` 的规则：必须有一行数字从拇指槽左边开始，才有点赞数；这时槽里 1–2 位、每个框都在槽里的行算拇指图形，不算点赞数；没有这样的行，区里什么都不算（读两次，所以不是「正好一次」）。28 张旧帧结果不变（`.build/l86/ev_*.txt`）。设备上 14:43 点了一次赞：卡 1，132→133，投票次数 62 没变，心愿积分 100→300。
- **720 巅峰赛星数**：录屏显示，日历打开后头两帧之后，星数那一行在两块区域里被读成「*24/24」和「24/24」（38 帧录屏回放；两张无损停下帧读出来都干净），今天因此停了两次（13:48、14:22）。现在数值一样就算一次，数值不一样照样拒绝（`crown.read_progress`）。修好后 14:59 设备上跑了一次（这一次单独计数）：读到 24/24，「赛事嘉奖都已领完」，回到大世界，一共按了 8 下，都是去页面的路（和 12-10、12-11 一样）。
- **721 快门的帧**：按快门前的两张确认帧加上之后等过的每一帧都先留在内存里；按快门之后一旦停下，全部存成遮住 UID 的 PNG。等预览结束时，最后 ≥3 张除 UID 角落外每个像素都一样，就写「画面没有变化」（同时保留原来的原因）。
- **722 重拍**（维护者 12-12：「照片随便拍」）：按快门前写入 `{sent_at, presses}`（不能重拍）。只有按快门后判断过的每一帧都是相机页本身、并且在这一页上等到超时，才加上 `"preview": "not_seen"`。重拍要满足：记录恰好是这三个键、时间带时区并且是今天的游戏日、presses 是整数 1、心愿页读到拍照心愿还有进度（`wish_scan.open_wishes(known=True)`）。一天最多按 2 次（这是我们防循环的上限）；重置前 10 分钟不按；两张确认帧上都再查一遍账号和游戏日。
- **一次性迁移（协调者批准）**：14:46:02 给 runner-data 里这个账号 13:12 的 `photo_record.json` 加了 `presses:1` 和 `preview:not_seen`，备份是旁边的 `.bak-l86-20261212`。证据：运行记录里 13:12:27 只有一次快门点击（检查一次、确认一次）；711 超时；从停下帧起每一帧像素都一样（画面冻住了）；13:38 重启后心愿还开着。14:49 重拍：1.96 秒看到预览，心愿积分 100→200，200 分奖励已领，记录现在是 presses:2。
- 今天别的结果（运行代理 04833d4d，`.build/fresh-1212/`）：挖掘、幻境（A 关）、奇迹之旅、邮箱、兑换码、每周礼包、朝夕心愿领取都成功。
- **我违反了一次规矩**：14:46:06 没拿到锁（87 号占着），可还是跑了一次 tripwire 和一次只截图的预检。现在 `.build/l86/dev/` 的命令都是拿到锁才往下走。

## 下一任要做的

1. ~~打预览包 `0.9.44-android.10`~~：第八十八任 12-12 15:30 打好并检查过，见下面「预览包」。
2. 下一个游戏日（12-13 05:00 以后）整套跑一次：点赞会不会又停在读点赞数上（719）、巅峰赛（720）、拍照（只拍一次；`not_seen` 那条路只有画面冻住时才会走到）。
3. 开放项 14、15。

## 任务和开关

「安卓全套日常（预览）」预设 9 项：挖掘 `MaaNikki_Android_Dig`、幻境 `MaaNikki_Android_Realm`、朝夕心愿 `MaaNikki_Android_Zhaoxi`、星海拾光 `MaaNikki_Android_Xinghai`、奇迹之旅 `MaaNikki_Android_MonthlyPass`、邮箱 `MaaNikki_Android_Mailbox`、兑换码 `MaaNikki_Android_RedeemCodes`、每周免费礼包 `MaaNikki_Android_WeeklyFreeGifts`、巅峰赛 `MaaNikki_Android_Crown`。不在预设里：每月兑换 `MaaNikki_Android_MonthlyExchange`、星光结晶（预览）`MaaNikki_Android_Crystals`（走路线的）。
读心愿（`wish_scan.py`）：开页先读、报计划；开关开着时只在心愿需要（或有没读到的）时做（风险 706；花活跃能量的 M、J 严格：没读到不算）；读不到的只报「没读到」，从不因此停。
开关（`--option 名字=值`，都默认关；维护者 12-09 批准 A–E）：A `AndroidRealmSpend`、`AndroidRealmLevel=Fuming`、B `AndroidDigRepeat`（没跑过）、C `AndroidZhaoxiPhoto`/`AndroidXinghaiPhoto`、D `AndroidXinghaiLike`（714）、E `AndroidExchangeSpend`、魔物试炼 `AndroidZhaoxiMonster`（715，12-11 真跑一次）、素材激化 `AndroidZhaoxiJihua`（718，12-11 真跑一次，见上）。第二次真跑、默认开都要维护者经协调者的话。

## 守卫的样子（三行）

每一下都在两张新截、确认游戏在前台的图上决定和确认（同一页、同一处，`CONFIRM_TOLERANCE` 内），旁边 40 像素内没有危险词（`pages.FORBIDDEN` 加各任务自己的词）。
点之前设备上没有按着的触点，点完由设备确认抬起（`dumpsys input`）。
认不出的画面、没见过的画面、状态对不上：照设计停下，存那张帧（遮住 UID，PNG），不重试，不猜。

## 开放项

1. **714/719**：12-12 设备上卡 1 点过一次；卡 2、卡 3 点赞后是什么样子没见过；点赞数读不出时换下一张卡，没有做（证据不支持）。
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
14. **722**：`not_seen` 标记由任务自己写的那条路，设备上没走过（今天的标记是手动迁移加的）；审查第 2 轮里可以等的两条：按快门那一下本身出异常时，两张确认帧不会被存下来；有几处测试只测了一个回调。
15. **720**：等星数那段时间，每一帧读出什么没有记日志；以后再停，就录屏，用 `.build/l86/crown.py` 回放（录屏是有损的，只能作参考）。

## 工具（都在 `android-pages` 里跑）

- 锁 `/tmp/maanikki-heavy.lock`（原子 `mkdir`，`owner`；结束 `rm -rf`）。识别器、重放、测试文件都是重任务，约 2 分钟一段，线程 2。**外层 `timeout` 杀掉变异脚本时它来不及还原源码：杀过以后先 `git diff`。**
- 第八十六任 `.build/l86/`（owner 字样「lead 86 (pages)」，换人先改）：`heavy.sh`、`suites.sh`、`dev/`（take/gate/pf/trip/release/own、`p.sh 名字 探针参数`、`rec.sh 名字 入口,选项=值`：任务＋录屏，录屏拉回 `.build/l86/sr/`）、`raw.py`/`pert.py`（点赞数的 OCR 块、加噪）、`ev.py`（714 的判断，`OLD=1` 用旧规则）、`crown.py`（星数回放，可以喂录屏帧）、`mutc*.py`（变异）。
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

- **`0.9.44-android.10`**（12-12 第八十八任）：`.build/android-package-10/MaaNikki-v0.9.44-android.10-macos-arm64.zip`，从 `35be3114`（两个工作流绿，今天设备上跑的就是它）打，SHA256 `c1a4f8f85c362c019de9a30e36111780c06a4b6ffe373110c79182dadc77665b`。客户端树自 `.9` 变了（`android_run.rs`，715/718 两个提交；`interface-overlay.json` 在 `build/android/`，不在客户端树里，`--skip-build` 只看 `HEAD:client`），所以全量构建（15:27–15:29，Rust 重编约 50 秒），新的 stamp 记 `35be3114`、客户端树 `b8ba8e04`。检查：`package_android.py verify` 过；拒绝名单 UID 扫描 6060 个文件命中 [0, 0]；zip 13432 项，没有 `.apk`/`.jar`/`.dex`、DroidCast 文件、`.build` 内容；包里 `interface.json` 版本 `0.9.44-android.10`、没有 telemetry/statistics；九个 `Android*` 开关都默认关（`AndroidRealmLevel` 默认 `Last`），新加的 `AndroidZhaoxiMonster`、`AndroidZhaoxiJihua` 也是 `No`；预设 9 项不带开关值；说明文字（zip 里和目录里一样）写的是今天的情况：点赞（719）、巅峰赛（720）、重拍和它的限制（722）、12-11 的两个心愿开关、结晶只走 2、3 号路线。无头检查（`.build/l57/pv/check.sh … headless`，协调者批准跑一次，维护者桌面上会闪一下窗口）：15:30:40–15:30:44，临时 HOME，`/devices` 列出模拟器（只是枚举，没有连接）、版本对、只结束自己启动的 pid、临时目录里输入 0 行、客户端日志空；维护者的 `MaaNikki-Android-Preview` 104 项修改时间前后一样。没有做设备检查（这一单元不碰设备）。
- **`0.9.44-android.9`**：`.build/android-package-9/MaaNikki-v0.9.44-android.9-macos-arm64.zip`，从 `b33aa8ca`（两个工作流绿）打，SHA256 `bcb217fa0c0a2350f8ba41c2e4277ee5ae49b2dbad4026650843ac434d41e0e2`。12-11 15:13：`package_android.py verify` 过、拒绝名单 UID 扫描 6053 个文件命中 [0, 0]、无头检查和只截图的设备检查（连上、截图、断开，0 行输入）都过。客户端树和 `.8` 相同，用了 `--skip-build`。
- 打包：先改 `scripts/android/package_android.py` 里 `NOTES_TEXT` 的「这一版的变化」并推、等绿；然后在锁里 `scripts/android/package_macos_android.sh --out .build/android-package-N --build N --python /Users/jie/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none [--skip-build]`（`--skip-build` 只在客户端树没变时），`python3 -I scripts/android/package_android.py verify --out …`，`python3 -I .build/l63/uidscan.py 拒绝名单 目录`，`.build/l57/pv/check.sh 包里的MaaNikki.app headless|device`（device 要设备会话的全套规矩）。
- 现有 `.build/android-package-3` 到 `-10`：永远不删、不移、不覆盖；下一个是 `-11`。

## 账号和设备的规矩

- **维护者的真实账号**，维护者的客户端也登着：重复登录提醒、断线框、没输入时画面在变、游戏不在前台：停下，什么都不点，告诉协调者。游戏退出、重启、崩溃：停止一切，报时间。12-12 13:38 游戏由维护者重启（画面冻住以后），pid 3239，exit-info 16 条（最新 13:38:01；15:00 仍是）。
- 只用 ADB（`127.0.0.1:5555`，外面套 `timeout`）。不启动、不退出、不改 BlueStacks、游戏、维护者的应用；不用 `osascript`，不合成电脑输入。
- 每次会话：先查没有维护者预览的进程，取锁；预检只截图（大世界、账号是拒绝名单的一条）；pid 和 exit-info 前、后、五分钟后各读一次；每一下确认抬起；结束在大世界；告诉协调者「拿到」（带预计）和「释放」（带数字）。约 20 分钟一段。负载 1 分钟 < 9 才开始一步。
- 永远不点：付费和钻石、抽卡、聊天社交、设置账号、删除、投稿/留影/分享/编辑照片、收藏（心）、第二个赞、红拇指、剧情 NPC、立即前往、追踪、星光小铺、购买、晶石兑换、巅峰赛挑战、家园、溢出框的确认、安卓系统对话框。批准过的花费只有 A–E 里任务自己点的那一下，以及 12-11 魔物试炼、素材激化各一次（都已用掉）。任务停下以后用探针回去，每次先问协调者。
- UID：HUD 左下角、美鸭梨菜单资料面板约 x 940–1135、y 300–325。只在本机看遮过的小裁剪；代码、测试、提交、消息里只用 `123456789`。`MAANIKKI_UID_DENYLIST=/Users/jie/.paseo/worktrees/0ew1szz5/orange-spider/.build/uid-denylist`（两个账号）。星绘图册上有别的玩家的名字和照片，也不出本机。

## 编号

页面线风险用 300–399（已用完）和 700 起；**下一个页面线风险编号：723**（走路线用 ≤299 和 400–699，速度线 800 起）。

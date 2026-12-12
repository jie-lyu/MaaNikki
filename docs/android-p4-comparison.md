# P4 移植对照：任务

[设计文档](android-on-upstream-design.md) · [计划文档](android-support-plan.md) · [P2 逐方法对照](android-p2-method-map.md) · [P3 对照](android-p3-comparison.md)

这是 P4（任务）的审查输入，按 Codex 第一轮（`.build/reviews/p4-r1.out.md`，五条立即修、一条记录，见第 6 节）修过之后重新生成。旧栈指 `android-emulator` 分支 `5fee6e53`（工作目录 `orange-spider`，只读：逐行对照只经 Git 读它，离线回放跑的是 `git archive` 解出来的副本 `/tmp/p4-old`；旧工作目录前后 `git status --short --ignored` 完全相同）。按设计第 5 节，P4 只审机械证据（导入归一后的逐行对照、旧新离线回放结果相同、隔离测试、安卓测试通过）加上真正新写的部分（动作注册、`redeem_source.py`、测试里新写的部分）。

## 结论

**先说意料之外的：**

1. **P2 的「一张帧只到下一次输入为止」碰到了三个任务的账号绑定，已按协调者的决定修（第 2.4 节，有意的不同 5）。** `account.Binding.valid` 原来是 `rt._frame_still_valid(绑定帧)`，P2 第二轮之后它在第一次点击之后就作废，朝夕心愿/星海拾光、奇迹之旅、兑换码在点开页面之后查绑定时一律停下（什么都不发）；单元测试的假运行时把 `_frame_still_valid` 写死为真，没发现。现在 `Binding.valid` 只比绑定帧的焦点代数和设备纪元（P2 之前的含义），每次点击自己的帧照旧走完整规则。Codex 第一轮第 1 条指出游戏重启后纪元不变（焦点读取只看包名），协调者授权改了一处 P2 核心：焦点读取在同一次 shell 调用里读出游戏进程（pid 和启动时间），进程变了就推进纪元（第 6 节）。

2. **列表之外、但不得不改的两处**（和 P2 `gesture._refuse_off_android` 去掉恒真条件同类）：`walk_probe.run` 和 `crystal_route.run` 开头的 `from host import capabilities, game_backend` / `if not capabilities(game_backend()).touch_actions_only:`（「只在安卓模拟器上运行」）在安卓包里没有对应物且恒不成立，去掉了。开发入口的「系统不符」改由动作这一层的开关和入口绑定负责（见第 3 节）。
3. **`redeem_source.py` 除了 `daily/redeem_codes.py` 的函数，还复制了 `data_paths.py` 的定义（协调者同意）**（上游的 `_SLOT_RE`、`_REQUIRED_OVERLAY_FILES`、`_slot_complete`，和旧栈的两根解析 `_roots`、`active_overlay_dir`、`data_path`：Codex 第一轮第 5 条之后，见第 2.2 节）：上游的 `_load_local_catalog_codes` 经 `data_path` 读热更新覆盖层里的 `resource/data/redeem_codes.json`，而 `data_paths` 在隔离测试的禁止名单里（设计 2.2(b) 的 18 个模块之外）。复制保持行为一样、不多加载模块；设计 2.2(b)/(c) 已补上这一句。
4. **隔离测试的名字白名单加了三个名字**：`account_state.GAME_TIMEZONE`（`crystal_route` 的重置窗口、`redeem_source` 复制来的代码）、`navigation.models.MINIMAP_CENTER`/`MINIMAP_RADIUS`（`minimap.py`）。后两个属于设计 2.2(c) 的「`navigation.models` 的常量」；三个名字都已补进设计 2.2(c)（协调者同意）；两个模块都在 18 个之内，顶层没有平台分支。
5. **两个 P3 工具测试原来跳过、现在跑了才发现是错的**：`test_android_probe.py` 的 `test_the_runner_lock_is_the_one_the_client_takes` 还在查 P3 已经删掉的按序列号命名的锁（`runner.device_lock_path`），改成查主机唯一的锁（换序列号是同一把锁、没有 `device_lock_path`）。回放对照第一次运行时，校验把大世界控件的计划点（两个数）当成了不合格的框，两边各 36 张帧被判「分类无效」；改成接受点或框之后重跑（第 4 节），不是行为差异。

**机械证据：**

- **逐行对照**（`compare_port.py --step P4`）：25 个文件两边都有，9 个归一后相同，16 个不同（`account.py` 只有 `Binding.valid` 一块，第 2.4 节）；页面模块 12 个里 7 个归一后相同（`mailbox`、`monthly`、`daily`、`dig`、`claim_records`、`teleport`、`minimap`），5 个不同（`shop`、`redeem`、`move`、`crystal_route`、`walk_probe`），每一处剩余差异都在第 2 节列出的有意改动里（加上上面第 2 条）。两个工具 `move_frames.py`、`teleport_frames.py` 归一后相同；`probe.py` 剩下的只有 P3 的 `_quartz` 改动（立即导入 `android.dig`/`android.redeem` 已经恢复成旧栈的原样）。
- **离线回放**（第一轮修过之后重跑）：88 张 3.0 帧，**88 张相同，0 张不同，0 张跳过**；比较的命名动作计划点击 616 个（88 × 7），**受控点击（带 P4 的规则）的决定 1672 个**（88 × 19 种），**确认 297 个**（实时探针会往下走的那些决定，在同一张帧上确认）；两边受控点击的完整参数表先比、相同。内存峰值：旧 1761 MB、新 1767 MB（上限 3 GB）。
- **测试**：全部 25 个 `scripts/test_android_*.py` 通过（第 5 节）；原来跳过的受控点击 40 条和回放 13 条都在跑（不再有跳过的条件）。
- **检查**：`check_seam.py` 通过（安卓路径 + 共用文件只有 `agent/main.py`）；`check_uid_literals.py` 在树上和 `--commits origin/android-on-upstream..HEAD` 上都没有发现；上游测试 `upstream_tests.py compare`：两边各 396 条结果，0 条不同，`test_task_restart.cjs` 两边都跑了。

## 1. 怎么对照

### 1.1 导入归一后的逐行对照

工具和规则同 P3（[P3 对照](android-p3-comparison.md) 第 1.1 节；已知局限见风险 183）。P4 只往表里加了：

- `IMPORT_RENAMES` 两条（都是 P2 方法对照里列过的名字）：`from message_log import write_message` → `from android.registration import write_message`（方法对照第 5 节第 3 条：上游的 `write_message` 没有 `report`，P2 留给 P4 的 `teleport.py`、`walk_probe.py`）；`from file_io import exclusive_file_lock, write_json` → 两行 `from android.device import exclusive_file_lock` 和 `from file_io import write_json`（方法对照第 1 节：上游 `file_io` 没有 `exclusive_file_lock`）。一行变两行时报告里的旧行号仍是旧文件的行号（`test_android_port_tools.py` 固定）。
- `PAIRS`：12 个页面模块、两个工具、`probe.py`（P4 一行）、9 个任务测试文件。
- 任务测试的调用点 `TASK_TEST_SITES`（每条都是导入改名在 `patch("…")` 字符串里的写法）：`"host.android.` → `"android.`，`"app_paths.DATA_ROOT"`/`RESOURCE_ROOT` → `"android.paths.…"`，`"message_log.write_message"` → `"android.registration.write_message"`，`"agent/host/android/` → `"agent/android/`，`"host.android_user_stop"`/`"host.device_input"` → `"android.device.…"`，`patch.object(host, ` → `patch.object(device, `，`"performance.record"` → `"android.runtime.record"`。

复现：

```
python3 -I scripts/android/compare_port.py --old-repo <orange-spider> --old-rev 5fee6e53 --step P4
```

### 1.2 离线回放对照

`scripts/android/replay_compare.py`，规则同 P3（[P3 对照](android-p3-comparison.md) 第 1.2 节）：旧栈副本 `/tmp/p4-old`（带 `maafw` 链接）和新分支各一个子进程，**一个跑完再跑另一个**，前台，各自的 `replay.py`（一个识别器、3 GB 上限、每边 270 秒时限），帧原地读。P4 加的：每张帧除了 `probe.android_screen`（画面、目标框、7 个命名动作）之外，还对**探针能做的每一种受控点击**各做一次决定（`spec.decide`）、决定出目标且没被拒时在同一张帧上再做一次确认（`spec.confirm`），用的就是探针里带 P4 规则的那套（`survey_check`、`back_check`、`dig_guard`：兑换码、挖掘、商城的规则）：

| 种类 | 数目 | 是什么 |
| --- | --- | --- |
| `hudtap:<控件>` | 5 | `HUD_TAP_ACTIONS` 的每个控件（`pages.tap_shortcut`/`tap_duck` 的规则、危险字样） |
| `node:<节点>` | 6 | `SURVEY_NODES` 的每个节点在它的页面上（邮件入口、齿轮、「其他」页签、兑换码那一行的使用、兑换奖励弹窗的 ✕、挖掘入口；`redeem.image_view`/`other_view`/`row_use`/`quiet`、`dig.guarded`） |
| `label<i>.<j>` | 7 | `SURVEY_LABELS` 的每个文字在它的每个页面上（朝夕心愿、星海拾光、旅行秘宝、旅行任务、甄选礼包） |
| `back:any` | 1 | 任何页面上的返回箭头（标题前缀为空，规则跟着每张帧上的页面走：商城样页面的价格检查、设置只在「其他」页、挖掘页和美鸭梨菜单的 `dig_guard`） |

比较的字段：画面类型、标题是否对得上、目标（框或点）、守卫标签、拒绝理由和细节（理由只在内存里比，不写也不打印）。写到 `.build/p4/` 的只有帧序号、画面类型、目标、固定的守卫标签（`dig.DIG_WORDS`、`shop.arrow_clear`、`unchecked`、`unnamed`，其余危险字样的模式只写 `<pattern>`）、「拒绝了」这一个布尔值，先过 `android.account.scrub`。为了快，每张帧上同一个（节点、覆盖参数）的识别结果只算一次、给画面判断和所有受控点击共用（同一张固定的帧上识别是确定的，两边做法一样）。一张帧只有在两边每一种受控点击都有效（没有异常、字段类型对、种类恰好是探针表里的那些）而且全部相等时才算相同。

复现（帧目录同 P3：旧工作目录 `.build/android/account2/` 下 2026-12-01 的八个 3.0 会话）：

```
python3 -I -X utf8 scripts/android/replay_compare.py --old-root /tmp/p4-old --frames <八个会话目录> --out-dir .build/p4 --max-seconds 270 --max-rss-mb 3072
```

## 2. 每个文件的有意改动

### 2.1 页面模块（`agent/host/android/*.py` → `agent/android/*.py`）

| 文件 | 结果 | 剩下的不同 | 属于 |
| --- | --- | --- | --- |
| `mailbox.py` | 归一后相同 | — | |
| `monthly.py` | 归一后相同 | — | |
| `daily.py` | 归一后相同 | — | |
| `dig.py` | 归一后相同 | — | |
| `claim_records.py` | 归一后相同 | — | |
| `teleport.py` | 归一后相同（`write_message` 走改名表） | — | 有意不同 4 的另一半：`announce` 的 `write_message(text, None, report=text)` 现在是安卓自己的写入器（写进 `logs/android/messages/`、先打码，P2） |
| `minimap.py` | 归一后相同 | — | |
| `redeem.py` | 不同 | 两行导入换成 `android.redeem_source`（`collect_candidate_codes`、`_classify_hint`），`daily.runtime.parameters` 换成 `client_config.node_action_params as parameters`（就是旧 `daily/runtime.py` 第 17 行的别名，函数体一行不变）；文档字符串一句；`submit` 收下绑定、`使用` 的两张点击帧都查它（Codex 第一轮第 2 条，第 6 节） | 有意不同 1；第一轮第 2 条 |
| `move.py` | 不同 | `RuntimeIo.step`、`RuntimeIo.bell` 的 `not_after=None` 去掉默认值 | 有意不同 3 |
| `shop.py` | 不同 | `keep_frame`：`DATA_ROOT/debug/android_weekly/` → `logs/android/on_error/android_weekly/`（`android_output_dir(EVIDENCE_DIR, …)`），图先过 `session.masked_frame`（菜单上的 UID），再交给 `diagnostics.save_image`（它涂左下角）；文档字符串 | 有意不同 4 |
| `walk_probe.py` | 不同 | `DiagnosticIo` 的帧先过 `masked_frame`；记录目录 `DATA_ROOT/debug/android_walk/<时间>/` → `logs/android/android_walk/<时间>/`；去掉恒真的「只在安卓上」判断（结论第 2 条）；文档字符串（开发入口的动作名、开关所在的模块、目录） | 有意不同 4；结论第 2 条 |
| `crystal_route.py` | 不同 | 记录目录 `debug/android_route/` → `logs/android/android_route/`（帧经 `walk_probe.DiagnosticIo`，同上打码）；去掉恒真的「只在安卓上」判断；文档字符串 | 有意不同 4；结论第 2 条 |

有意不同 2（文字输入的截止时间）在 P2 已经做完：`redeem.py` 照旧调用 `pages.input_text_on_screen`，它在确认帧截图之前取截止时间、交给 `AndroidRuntime.input_text`。

有意不同 4 的检查：所有移植的模块里 `grep save_image|write_message|FailureEvidence|debug_dir|debug`：直接调 `diagnostics.save_image` 的只有 `shop.keep_frame` 和 `walk_probe.DiagnosticIo.record`，两处都先过 `masked_frame`、都写在 `logs/android/` 下；`write_message` 只经 `android.registration`（`teleport.announce`、`walk_probe.run`）；没有 `FailureEvidence`、`debug_dir`；其余失败现场都经 `rt.diagnostic`（P2 的 `AndroidEvidence`，`logs/android/on_error/`）。剩下提到 `debug` 的只有文字（`crystal_route.py`/`walk_probe.py` 的文档字符串已经改掉）。隔离测试的子进程把每个任务动作的主路径和失败路径都走了一遍之后，数据目录里没有 `debug/`，上游的写入器一次都没被调（第 5 节）。

运行器（`runner.py`）不读走路和路线的记录目录（P3 起就只读 `logs/android/messages/`），所以目录搬了不影响它。

### 2.2 `redeem_source.py`（新文件，有意不同 1）

复制来、一个字不改的定义（`scripts/test_android_tasks.py` 的 `RedeemSourceTests` 按名字用 `ast.get_source_segment` 逐个和来源比，模块里除了 `ROOT` 不许有别的定义；上游以后改了就会失败；旧栈的三个和 Git 里的 `5fee6e53` 比，仓库里没有那个提交时跳过）：

| 来源 | 定义 |
| --- | --- |
| `agent/daily/redeem_codes.py` | `BILIWIKI_REDEEM_URL`、`QQBOT_REDEEM_URL`、`_CODE_TOKEN_RE`、`_SUBOBJECT_RE`、`_COOLDOWN_RE`、`_USED_RE`、`_EXPIRED_RE`、`_parse_expiry`、`_fetch_json`、`_fetch_biliwiki_codes`、`_fetch_qqbot_codes`、`_load_local_catalog_codes`、`parse_extra_codes`、`collect_candidate_codes`、`_classify_hint` |
| `agent/data_paths.py`（上游） | `_SLOT_RE`、`_REQUIRED_OVERLAY_FILES`、`_slot_complete`（和旧栈相同） |
| `agent/data_paths.py`（旧栈 `5fee6e53`） | `_roots`、`active_overlay_dir`、`data_path`：热更新槽在可写的数据根（`DATA_ROOT`）下找，自带的文件在安装目录（`RESOURCE_ROOT`）下找（Codex 第一轮第 5 条：上游的一根解析会漏掉单独数据根里的槽，运行器的 `--data-root` 就是这种配置） |

模块自己的只有导入（`datetime`、`json`、`os`、`pathlib.Path`、`re`、`urllib.error`、`urllib.request`，`account_state.GAME_TIMEZONE`，`android.paths.DATA_ROOT`/`RESOURCE_ROOT`）和 `ROOT = None`：上游的 `_load_local_catalog_codes` 原样调用 `data_path("resource/data/redeem_codes.json", ROOT)`，`ROOT` 为 `None` 时旧栈的 `data_path` 用两个默认根，和旧栈兑换码清单不带根的调用 `data_path("resource/data/redeem_codes.json")` 一样。测试：数据根和安装目录分开、只有槽里有的兑换码，新的读到槽里的码；槽只在安装目录下时读自带的；旧栈的 `data_path`（从 Git 取源码、用替身 `app_paths` 执行）和新的在两种配置下选的是同一个文件。测试另外核对：导入 `android.redeem_source` 不会加载 `daily`、`daily.redeem_codes`、`daily.runtime`、`data_paths`；`redeem.candidates` 在节点没有覆盖时用默认值（联网同步开、没有手动兑换码），读的正是 `MaaNikki_RedeemCodes_Online`、`MaaNikki_RedeemCodes_Extra` 两个节点。

**选项**：安卓的兑换码任务还没有选项，槽给的覆盖一律 `{}`，所以恒用这两个节点的默认值。叠加文件里兑换码任务的说明末尾加了一句「安卓上这个任务还没有选项：总是联网同步公开的兑换码，不加手动填的兑换码」；记风险 184。

### 2.3 工具

| 文件 | 结果 |
| --- | --- |
| `scripts/android/move_frames.py` | 归一后相同 |
| `scripts/android/teleport_frames.py` | 归一后相同 |
| `scripts/android/probe.py` | `_android()` 恢复旧栈的立即导入（`from android import actions, dig, pages, redeem, target, touch_point`，空行位置也和旧的一样），P3 的 `_AndroidModules` 删掉；和旧栈比只剩 P3 的 `_quartz` 改动 |

### 2.4 `account.py`：账号绑定收回到 P2 之前的含义（有意的不同 5，协调者 2026-12-04 同意）

`account.py` 在 P2 只改导入搬来；P4 改了一个方法（逐行对照里它只剩这一块，另外顺手把 P2 留下的四处注释里的 `host.android.` 改成 `android.`）：

```python
def valid(self, rt) -> bool:
    if rt._frame_still_valid(self.frame):
        return True
    from android.device import device_input
    state = device_input()
    return state.marks_of(self.frame) == (getattr(rt, "_focus_generation", None), state.epoch)
```

含义：绑定帧的焦点代数和设备纪元仍是当前的；此后发过的输入不算。理由（写在文档字符串里）：绑定帧从不授权任何一次触摸；游戏里的点击不会换账号；换账号要重启应用，焦点代数或纪元会变；每次点击照旧要自己当前的决策帧（`_frame_still_valid` 的完整规则不变）。先问 `rt._frame_still_valid` 在真实运行时上不改变结果（它就是这同一个比较再加上输入数，为真时比较一定成立），这样任务测试里只用 `_frame_still_valid` 表示「帧还是当前的」的替身运行时保持原来的意思，不用逐个改（`getattr` 也是为了这些替身，`AndroidRuntime` 总有 `_focus_generation`）。和协调者给的写法相比只多了这一步。

测试（`test_android_tasks.py` 的 `BindingAfterInputTests`，真实的 `AndroidRuntime._frame_still_valid` 和真实的输入状态，不是总答「有效」的替身）：三次点击之后绑定仍有效、而同一张帧已经不能授权点击；焦点代数变了、设备纪元变了、帧没有标记，都无效；朝夕心愿的领取（`daily.claim`）和奇迹之旅的领取（`monthly.claim`）在大世界到页面的三次点击之后走到领取那一下（`tap_on_page` 的 `CIRCLE_LIT`/`CLAIM_ALL`，此时绑定有效），焦点变了就在点击之前停下。修之前这两条会在 `bound` 处停下。

## 3. 动作注册（新代码）

`agent/android/task_actions.py` 注册七个公开动作，`agent/android/dev_actions.py` 注册两个运行器专用动作，都经 `android.registration.android_action`（包装器、R7 的连接核对、证据、打码都是 P2 的），`agent_main.ACTION_MODULES` 加了这两个模块。旧代码经桌面动作分派，安卓目标上分叉到安卓模块；每个新动作调用的正是旧的那一支到达的函数：

| 入口 | 新动作 | 旧路径（安卓目标上） | 调用 |
| --- | --- | --- | --- |
| `MaaNikki_Android_Mailbox` | `nikki.android.mailbox` | `nikki.gameplay` `kind: mailbox` → `daily.mailbox.Mailbox.run` 的安卓分支 | `mailbox.run(rt) and not rt.stopped` |
| `MaaNikki_Android_MonthlyPass` | `nikki.android.monthly_pass` | `nikki.gameplay` `kind: monthly` → `daily.gameplay.Gameplay.monthly` 的安卓分支 | `monthly.run(rt) and not rt.stopped` |
| `MaaNikki_Android_WeeklyFreeGifts` | `nikki.android.weekly_free_gifts` | `nikki.gameplay` `kind: weekly_shop` 的安卓分支 | `shop.run(rt) and not rt.stopped` |
| `MaaNikki_Android_RedeemCodes` | `nikki.android.redeem_codes` | `nikki.gameplay` `kind: redeem_codes` 的安卓分支 | `redeem.run(rt) and not rt.stopped` |
| `MaaNikki_Android_Dig` | `nikki.android.dig` | `nikki.gameplay` `kind: dig` → `Gameplay.dig` 的安卓分支 | `dig.run(rt) and not rt.stopped` |
| `MaaNikki_Android_Zhaoxi` | `nikki.android.zhaoxi` | `nikki.daily_tasks` `mode: zhaoxi` 的安卓分支 | `daily.run(rt, "zhaoxi") and not rt.stopped` |
| `MaaNikki_Android_Xinghai` | `nikki.android.xinghai` | `nikki.daily_tasks` `mode: xinghai` 的安卓分支 | `daily.run(rt, "xinghai") and not rt.stopped` |
| `MaaNikki_AndroidWalkProbe`（运行器专用） | `nikki.android.walk_probe` | `nikki.gameplay` `kind: android_walk_probe`，入口绑定，包装器的准入 `task_allowed` | `walk_probe.run(rt, options) and not rt.stopped` |
| `MaaNikki_AndroidCrystalRoute`（运行器专用） | `nikki.android.crystal_route` | `nikki.gameplay` `kind: android_crystal_route`，同上 | `crystal_route.run(rt, options) and not rt.stopped` |

`rt` 是动作自己建的 `AndroidRuntime(context)`（旧的是 `Executors(context)`，即旧 `Runtime` 走安卓的那条路，P2 已逐方法对照）。异常处理也照旧：旧 `nikki.gameplay` 的五种（邮件、奇迹之旅、每周礼包、兑换码、挖掘）和两个开发动作——`TaskStopped` 继续抛；`OSError`、`ValueError`、`KeyError`、`TypeError`、`RuntimeError`、`cv2.error` 用户停止时安静地返回假，否则记「任务未完成：…」返回假（旧代码在安卓上不做桌面的 `runtime.main()` 恢复）；别的异常照旧不吞。旧 `nikki.daily_tasks`（朝夕心愿、星海拾光）自己不处理异常，交给包装器，新的也一样。旧的 `Gameplay(runtime)`、`Mailbox(runtime)` 构造在安卓分支之前，只存引用、没有副作用，所以不调用它们不改变行为。参数不读（旧代码的 `kind`/`mode` 由动作名定死；公开入口没有参数）。

开发动作的门（旧栈分在两处，新的都在动作里，顺序照旧）：(1) 旧包装器的准入：`MAANIKKI_ANDROID_DEV_ENTRIES` 点名了这个入口（固定清单 `DEV_ENTRIES`，从旧 `host/android/__init__.py` 搬来，`dev_entries()` 逐行相同），否则「`<入口>` 不在当前系统开放：安卓模拟器暂不开放这个任务，已跳过。」；(2) 旧动作的入口绑定：任务入口和参数的 `kind` 都对，否则「…的任务入口、参数或系统不符，没有执行。」。两处都在导入流程模块之前拒绝。和旧栈的两点不同：门现在在包装器之内（旧准入在会话之前），被拒时包装器照常记一条「动作返回失败」的现场（没有帧，因为什么都没截）；参数里没有 `kind` 时按「不符」拒绝（旧的是 `KeyError` → 「任务未完成」），结果同为拒绝、不执行。

测试（`scripts/test_android_tasks.py`）：每个动作对每种结果都恰好调用一次对应的函数、参数是那个运行时；异常处理按上表逐类核对；参数不读；`android_entries.json` 的七个入口 + 检查入口恰好对应注册的动作名，两个开发入口对应开发动作，`DEV_ENTRIES` 等于这两个入口；开关和入口绑定。`test_android_dispatch.py` 核对 `agent_main` 按顺序注册这十个动作名。

## 4. 离线回放结果

`.build/p4/replay-compare.json`（本机，不入库）：

| 项目 | 数 |
| --- | --- |
| 帧 | 88 |
| 相同 | 88 |
| 不同 | 0 |
| 跳过（不是 16:9） | 0 |
| 画面分布（新） | 大世界 36、页面 44、认不出 7、重复登录提醒 1 |
| 比较的命名动作计划点击 | 616（88 × 7） |
| 比较的受控点击决定 | 1672（88 × 19） |
| 比较的受控点击确认 | 297（实时探针会往下走的决定：没有拒绝、没有守卫） |
| 两边受控点击的参数表 | 相同（19 行，命令和全部参数） |
| 内存峰值 | 旧 1761 MB、新 1767 MB（上限 3 GB；P3 只做画面分类时是 923/989 MB） |
| 用时 | 2 分 52 秒（两边合计） |
| 退出码 | 0 |

受控点击在新的一边的情况（只数类型，不涉及文字）：大世界控件 440 次决定里 180 次决定出目标、180 次确认出目标；返回箭头在 44 张页面帧上都决定并确认出目标（每张页面帧按它自己的标题走 `back_check`）；文字目标 616 次里 49 次决定并确认出目标；节点目标 528 次里 24 次（邮件入口、齿轮、挖掘入口各 8 次，都在美鸭梨菜单上）。这批 3.0 帧里没有「设置」「兑换奖励」页面，所以「其他」页签、兑换码那一行的使用、弹窗 ✕ 三个节点只走到「不是这一页」的拒绝（两边一样）；它们的规则由 `test_android_probe.py` 的受控点击测试和 `test_android_redeem.py` 覆盖（风险 186）。所有守卫标签在这批帧上都为空。

第一轮之后的规则（Codex 第一轮第 3、4 条）：每个决定要么是拒绝（有理由），要么是目标加上明确给出的守卫字段；实时探针会往下走（没有拒绝、没有守卫）时必须有有效的确认，否则不许有；决定和确认分开计数；两边子进程各自报告受控点击的完整参数表（键、命令、参数），在比任何帧之前先比，不同就退出码 2。

最早一次运行（同一批帧、同样的设置）报了 36 张大世界帧「分类无效」，两边一样：校验把大世界控件计划的点（两个数）当成了不合格的框。这是校验的错，改成接受点或框（测试固定）之后重跑，就是上表。

## 5. 测试

| 文件 | 来源 | 数目（旧 → 新） | 改了什么 |
| --- | --- | --- | --- |
| `test_android_mailbox.py` | 旧同名文件 | 36 → 36 | 任务清单的检查改成查叠加文件里的预览任务（`overlay_task`：只在 `nikki_android` 下、标签带「（预览）」、说明就是旧的注记） |
| `test_android_monthly.py` | 同上 | 49 → 48 | 同上；去掉桌面分派的测试（`Gameplay.monthly` 的两支，由 `test_android_tasks.py` 的动作测试代替） |
| `test_android_daily.py` | 同上 | 48 → 47 | 同上（`nikki.daily_tasks` 的两支） |
| `test_android_weekly.py` | 同上 | 86 → 85 | 同上（`kind: weekly_shop` 的两支）；`patch("performance.record")` → `android.runtime.record` |
| `test_android_dig.py` | 同上 | 30 → 29 | 同上（`Gameplay.dig` 的两支）；「安卓上从不读挖掘目标、不传统计」改成经新动作 `nikki.android.dig` 跑，统计接口照旧拒绝、一次都没被调 |
| `test_android_redeem.py` | 同上 | 44 → 34 | `TextInputTests`（10 条）在 P2 已经搬进 `test_android_core.py`；去掉桌面分派的测试；假游戏的 `send_text` 收下 P2 加的 `not_after`（并断言是有限的数）；兑换码来源的测试改 `client_config.node_action_params`、`android.redeem_source`；「不碰电脑剪贴板」照旧拦住上游的两个剪贴板函数 |
| `test_android_account.py` | 同上 | 41 → 40 | 打码边界的测试改走安卓的那套（`AndroidEvidence.save`、`AndroidRuntime.diagnostic`/`log`、`android.registration.write_message`/`_android_redacted`/`_print_exc`/包装器），每组文字都保留；去掉「桌面原样写」那一条和各处的 win32 子测试（安卓包从来不是桌面的）；实时消息不再写 HUD 步骤文字（P2 去掉了），断言改为步骤文字为空；所有写入都在 `logs/android/` 下 |
| `test_android_move.py` | 同上 | 150 → 150 | 开发入口的测试改查 `android.dev_actions`（开关、入口绑定）；「不在安卓上就拒绝」改成「没有运行器的开关就在加载地图之前拒绝」；走路记录要在 `logs/android/android_walk/` 下、帧上两处 UID 都涂黑；数据根用 `MAANIKKI_DATA_DIR` |
| `test_android_teleport.py` | 同上 | 82 → 82 | 同上（`android.dev_actions`）；运行器读消息的测试按 P3 的格式（`logs/android/messages/`、报告在 `[[REPORT]]` 之后）；消息记录的 `report` 测试改查 `android.registration.write_message`；假设备加上 `stop_request`（`android_user_stop` 现在总会读它；旧的在测试进程里不在安卓后端上，直接答假） |
| `test_android_tasks.py` | 新 | 26 | 动作映射和异常处理、入口和注册、开发动作的门、`redeem_source` 的复制、停止后不报失败（旧 `test_android_backend.py` 的三条）、每周礼包留帧的位置和打码、重复登录提醒（旧 `test_android_actions.py` 的一条）、绑定和输入（第 2.4 节：输入之后仍有效、焦点或纪元变了无效、真实运行时上两个领取走到点击） |
| `test_android_isolation.py` | P2 | 9 → 10 | 子进程里每个注册的任务动作（九个）各走主路径和失败路径（见下）；名字白名单加三个名字（结论第 4 条）；`agent/android` 里每一条导入语句（含函数里的）都执行一遍再查模块集合 |
| `test_android_dispatch.py` | P1 | 15 → 15 | 注册的动作名改成十个 |
| `test_android_probe.py` | P3 | 81（原来 41 跑、40 跳过） | 去掉跳过的条件；锁的测试改查主机唯一的锁（结论第 5 条） |
| `test_android_replay.py` | P3 | 52（原来 39 跑、13 跳过） | 去掉跳过的条件 |
| `test_android_port_tools.py` | P3 | 19 → 23 | 一行变两行的改名、任务测试的调用点、受控点击的校验和写出 |

隔离测试子进程里任务动作的两条路径：**主路径**是经包装器的真实动作，流程函数换成一个替身，替身拿到的是动作自己建的 `AndroidRuntime`、经它点一下鸭子（一次 `Click` 到假控制器），核对动作返回真、运行时的类型、发了恰好一次；**失败路径**是真实的流程，画面是「重复登录提醒」（每个流程最先认出的停止画面），核对返回假、什么都没发、至少存了一张现场；两个开发动作在运行器的开关打开时走真实流程（路线在同一画面上停下；走路探针的参数超出范围被拒），开关关着时流程不被调用。之后照旧核对：加载的上游模块是设计 2.2(b) 的子集、禁止的模块一个都没有、数据目录里没有 `debug/`、上游的写入器一次都没被调。

全部安卓测试（第一轮修过之后）：account 40、actions 71、backend 91、check_tools 13、core 58、daily 47、dig 29、dispatch 15、gesture 49、isolation 10、mailbox 36、monthly 48、move 150、overlay 18、port_tools 23、probe 81、record_migration 15、redeem 34、replay 52、resources 6、runner 32、tasks 26、teleport 82、uid_literals 21、weekly 85，共 1132 条，全部通过。

## 附录：`compare_port.py --step P4` 的输出

完整输出在本机 `.build/p4/compare-p4.md`（只引用代码）。下面是页面模块、工具和 `probe.py` 的部分（测试文件的差异见第 5 节的说明，逐块内容见完整输出）。

```
Summary: different: 16, identical after normalisation: 9
Files compared on both sides: 25
```

| 文件 | 结果 | 改名的行（导入/文档/调用点） |
| --- | --- | --- |
| `agent/android/mailbox.py` | identical after normalisation | 2/0/0 |
| `agent/android/monthly.py` | identical after normalisation | 5/2/0 |
| `agent/android/daily.py` | identical after normalisation | 5/0/0 |
| `agent/android/shop.py` | different | 5/0/0 |
| `agent/android/redeem.py` | different | 9/6/0 |
| `agent/android/dig.py` | identical after normalisation | 3/0/0 |
| `agent/android/claim_records.py` | identical after normalisation | 3/2/0 |
| `agent/android/move.py` | different | 12/11/0 |
| `agent/android/teleport.py` | identical after normalisation | 24/1/0 |
| `agent/android/minimap.py` | identical after normalisation | 1/0/0 |
| `agent/android/crystal_route.py` | different | 18/7/0 |
| `agent/android/walk_probe.py` | different | 7/2/0 |
| `agent/android/account.py` | different | 5/4/0 |
| `scripts/android/move_frames.py` | identical after normalisation | 4/1/0 |
| `scripts/android/teleport_frames.py` | identical after normalisation | 4/2/0 |
| `scripts/android/probe.py` | different | 6/3/0 |
| `scripts/test_android_mailbox.py` | different | 11/0/6 |
| `scripts/test_android_monthly.py` | different | 7/0/3 |
| `scripts/test_android_daily.py` | different | 10/0/2 |
| `scripts/test_android_weekly.py` | different | 5/0/2 |
| `scripts/test_android_redeem.py` | different | 4/2/5 |
| `scripts/test_android_dig.py` | different | 3/0/3 |
| `scripts/test_android_account.py` | different | 2/0/2 |
| `scripts/test_android_move.py` | different | 28/1/23 |
| `scripts/test_android_teleport.py` | different | 10/2/14 |

页面模块剩下的差异块（全部列出）：

- `shop.py`：旧 635+2/新 635+3（文档字符串）、旧 642+1/新 643+3（导入 `EVIDENCE_DIR`、`android_output_dir`、`masked_frame`，代替 `DATA_ROOT`）、旧 645+1/新 648+2（`save_image(android_output_dir(EVIDENCE_DIR, "android_weekly") / …, masked_frame(frame))`）。
- `redeem.py`：旧 10+2/新 10+3（文档字符串）、旧 162+2/新 164+2（`android.redeem_source`、`client_config.node_action_params as parameters`）、旧 319+1/新 321+1（`android.redeem_source._classify_hint`）、旧 563+4/新 565+4 和旧 568+2/新 570+4（`submit` 收下绑定、两张点击帧上都查它）、旧 671+1/新 675+1（`submit(rt, code, binding)`）。
- `move.py`：旧 1471+1/新 1471+1、旧 1475+1/新 1475+1（`step`、`bell` 的 `not_after` 没有默认值）。
- `crystal_route.py`：旧 38+3/新 38+3（文档字符串）、旧 370+1/新 371+1 和旧 373+1/新 374+1（`android_output_dir("android_route", …)`）、旧 449+4/新 450+0（去掉恒真的「只在安卓上」判断）。
- `walk_probe.py`：旧 8+1、10+1、13+2、59+1（文档字符串）、旧 69+0/新 70+1 和旧 70+1/新 72+1（`masked_frame`）、旧 81+5/新 83+1（去掉恒真判断，`android_output_dir` 代替 `DATA_ROOT`）、旧 93+1/新 91+1（`android_output_dir("android_walk", …)`）。
- `account.py`：旧 187+1/新 187+17（`Binding.valid`，第 2.4 节）。
- `probe.py`：只有 P3 的 `_quartz` 四块（旧 986+0、989+4、1033+1、1038+1）。

## 6. Codex 第一轮（`.build/reviews/p4-r1.out.md`）

五条立即修都修了，每条有复现 Codex 场景的测试：

1. **游戏重启必须作废绑定**（协调者授权的一处 P2 核心改动）。`target.py`：焦点读取的同一次 shell 调用里再读出游戏进程（`FOCUS_READING` = `dumpsys window | grep mCurrentFocus; echo __game=$(for p in $(pidof <包名>); do echo $p:$(cut -d' ' -f22 /proc/$p/stat); done)`，每个 pid 带它的启动时间），`game_instance` 解析成 `((pid, 启动时间), …)`、没有进程是 `()`、读不出是 `None`；`_read_focus` 在原来那把锁里读完焦点之后调 `state.observed_instance(...)`。`device.py`：`DeviceInputState.game_instance` 记上一次读到的进程，`observed_instance` 在读出的进程和上一次不同（包括第一次看到运行中的游戏）时推进纪元，读不出时什么都不改。没有加 shell 往返（每次焦点读取仍是一次调用）。效果：旧进程的帧和绑定全部作废，重启之后的截图是新的决定，别的都不变。读取纪元的地方（只多了「游戏进程变了也推进纪元」这一个来源，读法都没变）：`AndroidRuntime._dispatch_touch`（点击、滑动、手势：预留前和发送锁里的最后检查）、`input_text`（第一次和最后一次检查）、`_frame_still_valid`（`pages` 的两帧决策、`_touch_key`、`check.py`、各任务模块、`account.identify`/`confirm_frame`）、`_capture`（开头读纪元、两次复查、`mark_if_unchanged` 只在纪元没变时打标记）、`DeviceInputState.mark`/`mark_if_unchanged`/`marks_of`、`account.Binding.valid`。测试（`test_android_tasks.py` 的 `GameInstanceTests`）：解析；同一进程、读不出都不推进，pid 不同或同一 pid 换了启动时间都推进，每次读取仍只有一次 shell 调用；同一包名、换了 pid 之后旧绑定无效，朝夕心愿和奇迹之旅在领取点击之前停下，旧账号的记录目录里一个文件都没写。测试替身 `FakeShellController` 对合并后的命令先给焦点的回答（没有进程行：读不出，不推进）。

   **窄审（`.build/reviews/p4-n.out.md`）之后的命令和解析**（三条立即修）：`dumpsys window | grep mCurrentFocus || exit $?; p=$(pidof com.papegames.infinitynikki); echo "__pidof=$?:$p"; for i in $p; do echo "__stat=$i:$(cat /proc/$i/stat)"; done`。(1) 不完整的读数不算进程：`pidof` 的退出码原样带出，只有 `pidof` 跑了、退出码 1、没有 pid 时才是 `()`（确认没有进程）；任何一个 pid 没有恰好一行可读的 stat、或启动时间不是数，整个读数就是 `None`（什么都不改，保留上一次完整的读数）。(2) 启动时间从 stat 行最后一个 `)` 之后数第 20 个字段（第 22 个字段），进程名里的空格和括号不影响，在 Python 里解析、校验是数。(3) 焦点那一段失败（没有 `mCurrentFocus` 行，`grep` 退出 1）时整个调用照旧失败、不打印进程行，连续三次照旧 `DeviceUnreachable`。仍是每次读取一次 shell 调用，普通 POSIX sh 语法（mksh/toybox）。测试：`GameInstanceTests`（好 → 不完整 → 好、进程不变时纪元不动；好和不完整交替时 `_capture` 第一次看到进程丢一张帧、第二张留下；名字 `(Game Worker)` 等、两个不同的启动时间是两个进程；各种不完整读数都是 `None`）和 `FocusReadingShellTests`（用本机的 sh 和替身 `dumpsys`/`pidof`/`cat` 真的执行这条命令：读出进程、换启动时间、stat 读不到、`pidof` 确认没有、没有 `pidof`；焦点查询失败时 P4 之前的命令和现在的命令都是第三次 `DeviceUnreachable`；Windows 上跳过）。
2. **兑换码**：`submit(rt, code, binding)`，`使用` 那一下的 `accept` 在两张点击帧上都查 `binding.valid(rt)`（和朝夕心愿、奇迹之旅一样），记结果之前的检查保留。测试：输入兑换码期间绑定失效，`使用` 一次都没点、什么都没记。
3. **回放对照里不完整的受控点击结果**：见第 4 节的规则；测试：只有画面类型的决定、少了守卫字段的目标、该确认却没确认、拒绝之后还有确认、守卫拦下之后还有确认都无效；守卫拦下、没有确认的决定有效。
4. **受控点击的键**：两边的完整参数表先比；测试：一边改了某个文字目标的页面（键全都一样），参数表不同，退出码 2；没有参数表也是 2。
5. **本地兑换码清单的根**：见第 2.2 节。

**记录（风险 188）**：隔离测试子进程里每个任务的成功路径把流程函数换成点一下鸭子的替身，只在真实的成功流程上才走到的桌面写入器逃得过运行时检查（静态检查仍覆盖导入）。

**协调者追问（重复登录提醒之后换账号）**：游戏的标题/登录画面今天**不是**被认出的停止画面（`read_screen` 把它分成「认不出」），被认出的停止画面是「重复登录提醒」：任何任务在它出现的第一张帧上就停下（`pages.refuse_duplicate_login`），绑定随任务结束，下一个任务重新认账号。看到这些画面时没有东西推进纪元。运行因焦点离开而暂停的话，恢复时焦点代数变、焦点丢失也推进纪元，绑定作废。剩下的缺口是：游戏一直在前台、任务在两次看画面之间（每次最多几秒的等待）没有看到登出到登录另一个账号的整个过程（同一个进程）；记为风险 187。把「认出重复登录提醒就推进纪元」加进去不改变什么（任务在那张帧上已经停下），标题画面没有识别节点，所以没有实现。

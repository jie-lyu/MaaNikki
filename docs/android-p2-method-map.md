# P2 逐方法对照：安卓核心从旧栈搬到 `agent/android/`

[设计文档](android-on-upstream-design.md) · [计划文档](android-support-plan.md)

这是 P2（安卓核心）的审查输入。旧栈指 `android-emulator` 分支 `5fee6e53`（工作目录 `orange-spider`，只读），下文的旧行号都是那个提交里的行号；新行号是本分支 P2 提交后的行号。对照的规则：

- 每个 `AndroidRuntime` / 安卓会话的方法都列出它来自旧栈哪个方法、哪几行。
- 「逐行搬」指方法体逐行相同，只有下面第 1 节的导入/名字替换。凡不是逐行相同的地方，都在该行的「改动」一栏写明，并在第 4 节或第 5 节单列。
- 「去掉」指旧代码里在安卓目标上恒为假（或恒为真）的分支：写明它为什么在安卓上恒假，审查时可以对着旧代码核对条件。

六处**有意的不同**只在第 4 节（第 1、2 处是设计 3.1 定的；第 3、4 处是 P2 汇报后协调者加的：父进程看门狗、菜单上的第二处 UID；第 5、6 处来自 Codex 第一轮：每张决策帧只放行一次输入、每个输入都要截止时间）；输出目录的搬迁见第 5 节第 12 条；第 5 节是其余所有不是逐行搬的地方（都不改变安卓上的行为，或是设计文档要求的新增）。

## 1. 改名的导入和名字（全部）

| 旧 | 新 |
| --- | --- |
| `from host import UnsupportedInput` | `from android.target import UnsupportedInput`（`target.py` 里自己定义；`device.py` 顶部导入它，所以 `android.device.UnsupportedInput` 也是同一个类） |
| `from host import DeviceUnreachable, InputUnconfirmed, DeviceInputState, take_owner_lock, android_user_stop, device_input` | `from android.device import …`（同名） |
| `from host import connect_target` | `from android.target import connect_target` |
| `from host.android import touch_point, check_touch_fields, FRAME_SIZE, DISPATCHABLE_ACTIONS` | `from android import …`（`agent/android/__init__.py`） |
| `from host.android import actions / pages / shop`、`from host.android.X import …` | `from android import …`、`from android.X import …` |
| `from task_control import ForegroundChanged` | `from android.session import ForegroundChanged` |
| `from task_control import TaskStopped` | `from android.session import TaskStopped`（安卓自己的，仍是 `NavigationError` 的子类） |
| `from task_control import active_session` | `from android.session import active_session`（安卓会话的查找） |
| `from task_control import task_time as time` | `from android.session import android_time as time` |
| `from task_control import message_override` | `from android.session import message_override` |
| `task_control.task_session` | `android.session.android_session` |
| `task_control.ForegroundSession` | `android.session.AndroidSession` |
| `navigation.controller.ForegroundInput`（包着 `AndroidTarget`） | `android.session.AndroidInput` |
| `from performance import record` | `from android.runtime import record` |
| `from message_log import redact` | `from android.account import scrub as redact`（旧 `message_log.redact` 在安卓上就是 `account.scrub`）；`android.registration.redact` 同 |
| `from app_paths import DATA_ROOT, DATA_ROOT_ENV` | `from android.paths import chosen_data_root`（见 `device_input`） |
| `file_io.exclusive_file_lock` | `android.device.exclusive_file_lock`（上游 `file_io` 没有） |
| `daily.runtime.Runtime` | `android.runtime.AndroidRuntime`（方法名不变） |
| 测试里 `patch("daily.runtime.…")`、`patch("task_control.…")`、`patch.object(host, …)` | `patch("android.runtime.…")`、`patch("android.session.…")`、`patch.object(device, …)` |

上游模块只从设计 2.2(b)/(c) 的白名单导入（`scripts/test_android_isolation.py` 的 AST 检查固定）。白名单之外 P2 多用了两样，都是旧安卓代码经 `task_control` 间接用到的：`game_view.require_game_frame`、`game_view.GameFrameSizeError`（会话的 `validate_frame`），`navigation.models.NavigationError`、`navigation.models.GameWindowClosed`（`target.py`、会话、运行时）。`game_view` 和 `navigation.models` 本来就在 2.2(b) 的 18 个模块里，顶层没有平台分支；设计 2.2(c) 的名字表应补上这四个名字。

## 2. `AndroidRuntime`（`agent/android/runtime.py`）← 旧 `agent/daily/runtime.py` 的 `Runtime`

| 新（行） | 旧（行） | 改动 |
| --- | --- | --- |
| `_android_dispatch` 55–65 | 模块级 `_android_dispatch` 40–50 | 逐行搬 |
| `record` 47–52、`profiled` 35–44 | `performance.record`（旧 `agent/performance.py` 79–83） | 不是逐行：上游 `performance` 没有 `record`，它的 `_ACTIVE` 是私有的。改为安卓包装器把上游 `action_profile` 给出的 profile 放进 `_PROFILE`（`profiled`），`record` 写进它。嵌套动作 `action_profile` 给 `None`、`_PROFILE` 保持外层的，和旧的 `_ACTIVE` 一样 |
| `__init__` 76–85 | `__init__` 56–81 | 去掉：`navigation_inputs`、`_bg_adapter`（后台输入，安卓无）、`game_keys = GameKeys(context)`（电脑键位，安卓上只被 `key`/`hold` 的电脑分支用）、`_stale_images`、`_capture_size`、`_account_*`、`_frame_incomplete`、`_work_area_warned`、`_pending_route_telemetry`（安卓路径不读）、`session.ensure_hud()`（安卓上 `hwnd` 为 0，`ensure_hud` 恒返回 `None`）、`self.ui = GameUI(...)`（见第 4 节第 1 条）。`controller` 的取法逐行相同 |
| `stopped` 88–94 | `stopped` 83–90 | 去掉 `capabilities(game_backend()).touch_actions_only and` 这个恒真条件，其余逐行；另加 `device_input().parent_exited`（第 4 节第 3 条） |
| `_stopped_now` 96–101 | `_stopped_now` 92–97 | 逐行搬，另加 `device_input().parent_exited`（第 4 节第 3 条） |
| `_active_inputs` 103–107 | `_active_inputs` 109–122 | 去掉 `navigation_inputs`（只由 `input_guard` 设置，`input_guard` 只在 `key`/`hold` 的电脑分支里用，安卓上 `hold` 先拒绝、`key` 的字符串走触摸）和后台模式分支（`background_mode()` 在安卓上恒假：`focus_lost_mode` 把 `background` 和 `return` 都变成 `pause`，因为安卓的能力表没有 `background_input`/`refocus_game`，旧 `task_control.py` 22–39） |
| `observation_generation` 109–110 | `observation_generation` 170–171 | 恒返回 `_focus_generation`：旧代码在 `_seamless_background()` 为真时返回 `_pause_generation`，而 `_seamless_background`（161–168）要求 `session._background_active()`，安卓上恒假（同上，加上安卓从不进入 `background_observation`） |
| `check_focus` 112–124 | `check_focus` 173–185 | `session.wait(self.navigation_inputs)` → `session.wait(None)`（`navigation_inputs` 恒为 `None`，同上），其余逐行 |
| `pause` 126–147 | `pause` 205–226 | `check_gate` 里 `self._check_inputs(inputs, session)` → `inputs.check()`：旧 `_check_inputs`（197–203）只在 `session._background_observation` 为真时传 `require_foreground=False`，安卓上恒假；`time.sleep_for` 是 `android_time.sleep_for` |
| `observe` 150–160 | `observe` 228–239 | 逐行搬 |
| `invalidate_frame` 162–164 | `invalidate_frame` 241–243 | 逐行搬 |
| `frame` 166–182 | `frame` 245–261 | 逐行搬（`time.monotonic` 是 `android_time.monotonic`，即旧 `TaskTime.monotonic` 在安卓会话上） |
| `log` 184–196 | `log` 263–283 | 去掉最后一段 `session.set_step_text(...)`：它只更新 HUD 的步骤文字，安卓会话没有 HUD（旧的 `_hud` 恒为 `None`，`set_step_text` 只记一个没人读的字段）。打码改为 `android.account.scrub`（旧 `message_log.redact` 在安卓上的实现） |
| `evidence` 199–206 | `evidence` 285–293 | 没有会话时新建的是 `AndroidEvidence`（见第 5 节第 6 条），其余逐行 |
| `diagnostic` 208–212 | `diagnostic` 295–300 | 逐行搬（`android_user_stop` 来自 `android.device`） |
| `_target_point` 215–223 | `_target_point` 302–311 | 逐行搬 |
| `action` 225–269 | `action` 423–535 | 见下面的「`action` 逐段」 |
| `_dispatch_touch` 271–430 | `_dispatch_touch` 537–698 | 逐行搬，只有末尾 `return self.pause(.1) and self.ui.unhover()` 换掉（第 4 节第 1 条） |
| `_record_confirm_elapsed` 433–441 | `_record_confirm_elapsed` 700–710 | 逐行搬（`record` 见上） |
| `gesture` 443–484 | `gesture` 712–757 | 去掉开头 `if not capabilities(game_backend()).touch_actions_only: raise UnsupportedInput(...)`（安卓上恒不成立），其余逐行；`abort()` 另加 `state.parent_exited`（第 4 节第 3 条） |
| 常量 `GESTURE_ACTION`、`TOUCH_KEY_ATTEMPTS`、`RELEASE_READS`、`MIN_READ_S` 71–75 | 759–762 | 逐行搬；另有 `OBSERVATION_MAX_AGE`（旧 54）和新加的 `TEXT_ACTION`（旧 `pages.TEXT_ACTION`，值相同） |
| `_device_touch_released` 486–519 | `_device_touch_released` 764–797 | 逐行搬 |
| `input_text` 521–609 | 旧 `Runtime.input_text` 1279–1299 在安卓上第一行就拒绝；方法体来自旧 `pages.send_text` 810–893 | 第 4 节第 2 条 |
| `_report_held_contact_text` 611–616 | 旧 `pages.held_contact` 769–774 | 随 `send_text` 的方法体搬进来，逐行（`rt` → `self`） |
| `escape` 618–621 | `escape` 799–804 | 去掉电脑分支 `return self.key("menu", delay)`（条件 `touch_actions_only` 在安卓上恒真） |
| `leave_page` 623–628 | `leave_page` 806–813 | 去掉 `raise NotImplementedError(...)`（同上） |
| `_touch_key` 630–718 | `_touch_key` 815–906 | 逐行搬（导入见第 1 节；`from performance import record` → 模块级 `record`） |
| `_fresh_device_frame` 720–722 | 908–910 | 逐行搬 |
| `_recognizer_on` 724–729 | 912–917 | 逐行搬 |
| `_frame_still_valid` 731–732 | 919–920 | 逐行搬 |
| `_release_touch` 734–739 | 922–927 | 逐行搬 |
| `_report_held_contact` 741–745 | 929–934 | 逐行搬 |
| `_halt_unconfirmed` 747–765 | 936–954 | 逐行搬 |
| `key` 767–774 | `key` 956–976 | 字符串一律 `_touch_key`（旧条件 `isinstance(value, str) and touch_actions_only`，后者恒真）；去掉电脑键位那段（`game_keys.get`、鼠标键、`foreground_task`、`input_guard`）；整数键 `self.action("ClickKey", key=value) and self.pause(delay)` 逐行保留（`action` 的触摸检查拒绝 `ClickKey`，什么都不发） |
| `hold` 776–779 | `hold` 978–1008 | 参数检查逐行，然后拒绝（旧条件恒真），后面的电脑分支去掉 |
| `capture` 781–782 | 1010–1011 | 逐行搬 |
| `_sessionless_target` 784–788 | 1013–1018 | 逐行搬（`connect_target` 来自 `android.target`） |
| `_device_focus_now` 790–800 | 1020–1030 | 逐行搬 |
| `_device_focus_ready` 802–824 | 1032–1054 | 逐行搬 |
| `ensure_frame` 826–832 | 1108–1114 | 逐行搬 |
| `validate_frame` 834–840 | 1116–1123 | 去掉 `self.set_capture_size(...)`：`_capture_size` 只被 `_pointer_guard_context` 读，后者只服务于去掉的 `_validate_pointer_targets`（见 `action` 第 4 段） |
| `_capture` 842–908 | `_capture` 1139–1238 | 见下面的「`_capture` 逐段」 |
| `run` 910–913 | `run` 1648–1659 | 拒绝（旧条件恒真），后面的电脑分支去掉 |

### `action` 逐段（旧 423–535 → 新 225–269）

1. 旧 424–443（`touch_only` 为真时的那块：`_movement`、`_not_after` 检查、`check_touch_fields`、`source_frame` 必须有、`touch_point`）→ 新 228–241，去掉 `if touch_only:` 这一层缩进，内容逐行。
2. 旧 444–458（停止、`check_focus`、`ensure_frame`、`focus_generation`、`invalidate_frame`、证据、`inputs.check()`）→ 逐行。
3. 旧 459–461：`window_only`、`use_window` 去掉（安卓的输入门 `window_only = False`，所以 `_use_window_input` 恒假）；`window_cursor_pos = bool(fields.pop("window_cursor_pos", True))` → `fields.pop("window_cursor_pos", True)`（值在安卓上没有用处，只要把它从字段里拿掉，和旧代码一样）。
4. 旧 462–466 `_validate_pointer_targets`：**去掉**。它在安卓上恒通过：安卓上 `_capture_size` 只可能是 `(1280, 720)`（`validate_frame` 只接受这个尺寸）或 `None`（此时取 `BASE_CAPTURE` 1280×720，因为 `TALL_CAPTURE` 不在 `ALLOWED_FRAME_SIZES` 里）；`work_area_bounds`、`tall_window` 能力在安卓上为假，所以 `is_capture_point_safe` 走旧 `tall_window.py` 122–132 的画面范围检查 `0 ≤ x ≤ 1279, 0 ≤ y ≤ 719`；而第 1 段的 `check_touch_fields` 已要求点在 `[0,1280)×[0,720)` 内、矩形整个在画面内，`touch_point` 取矩形内的像素。所以这个检查永远为真，`ensure_16_9_window` 分支（要 `tall_window` 能力）永远不进。去掉它也就不导入 `tall_window`。
5. 旧 467–482（`KeyDown/KeyUp`、`ClickKey` 的窗口键、窗口输入的 `TouchMove/Scroll/Swipe`）：去掉。第 1 段的 `check_touch_fields` 只放过 `Click` 和 `Swipe`；`window_only` 和 `use_window` 恒假。
6. 旧 483–496（悬停）：`pointer_hover` 在安卓上为假，所以只剩 `elif action == "Click" and not hover:` 这一支 → 新 `if action == "Click":`，内容逐行。
7. 旧 497–504（`focus_generation` 复核、第二次 `inputs.check()`）→ 逐行；旧 505–511 的 macOS 复核（`game_backend() == "macos"`）去掉。
8. 旧 512–522（窗口输入、`window_only` 的前台检查）去掉（恒假）。
9. 旧 523–527（`if touch_only:` 交给 `_dispatch_touch`）→ 新 266–269，去掉 `if` 这一层；旧 528–535（管线动作 `MaaNikki_Daily_Action`、`unhover`）不可达，去掉。

参数 `ui_click` 保留（调用方会传），它在旧代码里只选择悬停和 `unhover`，安卓上本来就不起作用。

### `_capture` 逐段（旧 1139–1238 → 新 842–908）

- 去掉参数 `deadline`、`available`：只有 `capture_at`（旧 1125–1137，常驻辅助的预取）传它们，安卓代码只调 `capture()`。`deadline is None` 时旧代码 `idle = 0`、`expired = False`，`available is None` 时两处 `available()` 检查不执行；新代码就是这条路径：`try: … finally: result.wait()` 变成直接 `result.wait()`（`try` 体在 `idle = 0` 时什么都不做）。
- `self._check_inputs(inputs, session)` → `inputs.check()`（同 `pause`）。
- `device_focus = capabilities(...).capture_needs_device_focus` 恒真：所有 `if device_focus` / `… if device_focus else …` 只留真的那一支，内容逐行。
- 旧 1206–1210 的 `window_only and not inputs.capturable()` 分支去掉（恒假）；旧 1213–1220 的 16:9 修正去掉（要 `tall_window` 能力）；旧 1236–1238 的非安卓尾部去掉（`device_focus` 为真时在 1235 已返回）。
- 循环结束（停止）时显式 `return None`，和旧代码隐式返回 `None` 相同。

### 旧 `Runtime` 里没有搬的方法（安卓路径不经过）

`background_mode` 99–107、`_use_window_input` 124–129、`foreground_task` 131–159、`_seamless_background` 161–168、`image_current` 187–195、`_check_inputs` 197–203（并入调用处）、`set_capture_size` 313–317、`_pointer_guard_context` 319–335、`_validate_pointer_targets` 337–396、`_dispatch_window_action` 398–421、`capture_parked` 1056–1106、`capture_at` 1125–1137、`recognize`、`release_key`、`hit`、`_input_text_by_character`、`text`、`click_text`、`click_template`、`wait_hit`、`main`、账号 UID 的几个方法、`finish`、`input_guard`、`setting` 之后的所有电脑任务方法。`agent/android/**` 里没有任何代码调用它们（`grep -ohE '\brt\.[A-Za-z_]+'` 对旧 `host/android/*.py` 的统计：只用到 `stopped`、`_frame_still_valid`、`log`、`pause`、`diagnostic`、`TOUCH_KEY_ATTEMPTS`、`action`、`_recognizer_on`、`context`、`_halt_unconfirmed`、`_fresh_device_frame`、`gesture`、`_release_touch`、`_focus_generation`、`key`、`hold`、`controller`、`check_focus`、`_stopped_now`、`_sessionless_target`、`_device_focus_now`，再加 `check.py` 的 `capture`）。

## 3. 安卓会话（`agent/android/session.py`）← 旧 `agent/task_control.py` 等

| 新（行） | 旧（行） | 改动 |
| --- | --- | --- |
| `message_override` 35–41 | `task_control.message_override` 41–52 | 去掉 `if touch_actions_only:`（恒真），钉死 `DirectHit`/`DoNothing`/`next: []`/`on_error: []` 逐行 |
| `TaskStopped` 44–45、`ForegroundChanged` 48–49 | 55–56、59–60 | 安卓自己的类，基类相同 |
| `_ACTIVE`、`_SESSIONS_LOCK`、`_SESSIONS`、`_RUNNING`、`active_session` 52–60 | 63–75 | 逐行（去掉 `REFOCUS_INTERVAL`、`HUNG_*`：只给去掉的分支用） |
| `AndroidEvidence` 68–86 | 旧 `diagnostics.FailureEvidence.save` 里的打码（旧 `diagnostics.py` 122–124） | 第 5 节第 6 条 |
| `AndroidInput` 89–165 | 旧 `navigation/controller.py` 的 `ForegroundInput` 13–117（绑 `AndroidTarget` 时） | `__init__`：`connect_target(controller)`、`hwnd`、`capture_requires_foreground`、登记到当前会话逐行；去掉 `held`、`buttons`、`bindings = GameKeys()`、`native = target.input()`（安卓上不会按住任何键或鼠标键）。`foreground`、`capturable`、`hung`、`hung_details`、`focus_details`、`_wait_without_session`、`check`、`generation`、`pause_generation` 逐行。`release()` 什么都不做：旧的 `release` 遍历 `held`/`buttons`，安卓上二者恒空。`click_window_key`、`face_camera` 等电脑方法不搬 |
| `AndroidSession.__init__` 169–187 | `ForegroundSession.__init__` 79–113 | 去掉 HUD、后台观察、前台强制、焦点模式缓存、账号字段（安卓路径不读）；其余逐行 |
| `register` 189–190、`controller` 193–199、`notify` 201–202 | 115–116、118–125、127–128 | 逐行 |
| `validate_frame` 204–230 | 130–162 | 去掉 `connection_geometry_problem`（旧 `host/__init__.py` 589–609：`game_backend() != "macos"` 时恒返回 `None`），其余逐行 |
| `ensure_adapter` 232–235 | 290–298 | 后台模式分支去掉（安卓上 `_background_mode()` 恒假，见第 2 节 `_active_inputs`）；`ForegroundInput(...)` → `AndroidInput(...)` |
| `window_closed` 237–250 | 300–317 | 去掉 `if not self._background_observation:` 这一层（安卓从不进入后台观察），内容逐行 |
| `stopped` 252–265 | 370–383 | 逐行（含 `input_unconfirmed`、`_frame_failure`、轮询缓存），另加 `device_input().parent_exited`（第 4 节第 3 条） |
| `bump_generation` 267–270 | 385–388 | 逐行 |
| `_wait_until` 272–307 | 536–602 | 参数 `check_hung`、`bring_back` 去掉：`wait` 在安卓上恒以 `check_hung=False, bring_back=False` 调它（见下一行）。于是去掉：`is_iconic`（`AndroidTarget.minimized()` 恒 `False`，不读设备）、整个卡死计时块（`check_hung` 为假）、`bring_back` 拉回（为假）、`if self._background_active(): self._observed_foreground = …`（恒假）、`finally` 里的 HUD（`_hud` 恒 `None`）。三处 `android_user_stop` 和其余逐行 |
| `wait` 309–337 | 604–753 | 安卓上：`bg_mode` 恒假（`focus_lost_mode` 把 `background` 变成 `pause`）、`bg_active` 恒假（不进入后台观察）、`return_fg` 恒假（`return` 也变成 `pause`）、`bring_back` 恒假、`startup_focus_key` 恒假（不发 Alt）、`hud` 恒 `None`、`adapter.hung()` 恒 `False`。剩下的路径逐行：`waiting` 时返回；`exists` 检查；`started`；循环里停止检查、`exists` 检查、`if adapter.foreground(): if not adapter.foreground(): continue; return`（旧 692–715 的两次读取原样保留），否则 `_wait_until(adapter, adapter.foreground, "游戏已离开前台，任务暂停；切回无限暖暖后自动继续。", "游戏已回到前台，任务继续。")`（旧 716–746 在这些条件下选出的就是这两句），`bring_back` 为假所以不 `return`、继续循环。**不再读 `MaaNikki_FocusLost`**：旧代码每次 `wait` 经 `_focus_lost_mode()` 读一次节点参数（0.25 s 缓存），结果在安卓上恒为 `pause`；去掉这次读取不改变任何决定 |
| `android_session` 341–402 | `task_session` 756–833 | 去掉 `node_name` 和任务标签（`game_hud.resolve_task_label`）、`ensure_hud`、`release_game_hud`、只给 HUD/后台/前台强制用的复位；会话的查找、嵌套、`_RUNNING`、停止时丢弃、复位 `inputs`/`evidence.release_frame`/`frame_validated`/轮询缓存/`adapter`/`_controller`/`context` 逐行 |
| `AndroidTime` 405–440、`android_time` 443 | `TaskTime` 836–871 | 逐行（`active_session` 是安卓的） |

旧 `ForegroundSession` 里没有搬的：`_cached_context_setting`、`_focus_lost_mode`、`_hud_mode_setting`、`_exclude_from_capture_setting`、`_background_mode`、`_background_active`、`_returns_to_game`、`_control_mode`、`_resolve_hwnd`、`hud`/`ensure_hud`、`set_task_label`/`set_stage_label`/`set_step_text`、`_stop_queue_with_failure`/`window_hung`/`game_disconnected`、`coalesce_stop_queries`、`background_observation`/`suspend_background_observation`/`foreground_required`、`_bring_to_foreground`、`_hung_evidence_details`、`_wait_for_hung_recovery`。旧 `host/android/*.py` 都不调用它们；只经安卓上恒假的分支到达。

## 4. 六处有意的不同

1. **点击成功之后不再 `unhover`。** 旧 `_dispatch_touch` 698：`return self.pause(.1) and self.ui.unhover()`。旧栈的 `GameUI.unhover`（旧 `daily/ui.py` 475–494）在安卓上第一步 `if self.rt.stopped: return False`，然后因为 `pointer_hover` 为假直接 `return True`，不发任何东西；上游的 `unhover` 会移动窗口里的指针。新 `_dispatch_touch` 423–429（`if action == "Click":` 之后）：`if not self.pause(.1): return False` 然后 `return not self.stopped`，结果与旧的在安卓上的结果相同，且没有任何指针事件。`AndroidRuntime` 没有 `ui` 属性，不导入 `daily.ui`。测试：`test_android_actions.py` 的 `NoPointerAfterTapTests`（菜单点击成功后，事件序列在发送之后只有抬起确认的设备读取、`pause(.1)`、动作自己的延时；控制器（`maa.controller.Controller` 的完整 spec）没有任何调用；停在 0.1 s 期间或刚结束时返回 `False`）。
2. **文字输入加上决策帧的截止时间，`AndroidRuntime.input_text` 是唯一调用 `post_input_text` 的地方。** 新方法签名 `input_text(text, *, source_frame, not_after)`，`not_after` 必填且必须是有限数（否则 `UnsupportedInput`，什么都不做）。方法体是旧 `pages.send_text` 810–893 去掉第一行的 UID 检查（留在 `pages.send_text`），`rt.` → `self.`，`held_contact(rt)` → `self._report_held_contact_text()`，`TEXT_ACTION` → `self.TEXT_ACTION`，再加一处：在 `if self._stopped_now() or state.stop_requested(): return False` 之后、`sent = True` 之前，`if wall_time.monotonic() > not_after: raise DecisionExpired(...)`——和点击（`_dispatch_touch` 的 `checked > not_after`）同一个位置、同一个规则。过期时 `sent` 仍为假，`finally` 记 `cancelled` 并放开预留，不停止输入、不计入 `inputs`；调用方重新判断。没有为文字输入记 `confirm.elapsed`（那个统计只给点击和滑动）。
   **pages.py 的改动（单独报告）**：`input_text_on_screen` 在第二张（确认）帧截图之前取 `not_after = time.monotonic() + actions.CONFIRM_DEADLINE_S`（和 `tap_on_layer` 等点击一样，从确认帧的截图请求起算），传给 `send_text(rt, text, confirming, not_after=not_after)`，并把 `DecisionExpired` 和 `ForegroundChanged` 一样当作「在新帧上重新判断」（最多 `TOUCH_KEY_ATTEMPTS` 次，之后 `PageMismatch`，文案从「（焦点在变）」改为「（焦点在变或确认超时）」，与 `tap_on_layer` 一致）。`send_text(rt, text, source_frame, *, not_after)` 只剩 UID 检查和 `return rt.input_text(...)`；`held_contact` 随方法体搬进运行时，从 pages.py 删掉。测试：`test_android_core.py` 的 `TextInputTests`（旧 `test_android_redeem.py` `TextInputTests` 的全部检查，加上：过期不发、放开预留、不停止；截止时间在最后一次焦点读取之后检查；截止时间必填；`input_text_on_screen` 带的是确认帧的截止时间；过期后在新帧上重新判断；真实运行时上整条路径只发一次）。

3. **父进程看门狗（风险 177，原 R4）。** 旧栈没有：上游的 `start_parent_exit_watchdog` 只在 Windows 上工作，Mac 上客户端被强杀后 agent 一直活着（实测 30 秒以上，停在 `AgentServer.join()`），持有 `owner.lock`。`agent_main.py`：`parent_watch_host()`（单独、可去掉的主机条件：Windows 以外都要，Windows 上是上游的看门狗）为真时，`start_parent_watch(AgentServer.shut_down)` 起一个守护线程 `watch_parent`：开始时记下 `os.getppid()`，约每秒查一次，变了（被重新收养）或一开始就是 1 时调 `parent_exited`：(a) `device_input().mark_parent_exited()`，此后 `AndroidRuntime.stopped`/`_stopped_now`、`AndroidSession.stopped` 都答「已停止」，`AndroidInput.check` 以 `TaskStopped` 结束（不是「已停止导航」），`gesture` 的 `abort()` 看到它就提前抬起（抬起照常要设备确认）；不写也不删停止请求和触摸标记，`android_user_stop()` 仍为假（不是用户停止），确认不了的触摸照旧停止输入、留下标记；(b) 最多等 5 秒（`PARENT_EXIT_GRACE_S`），直到 `registration.running_actions()` 为 0（包装器给正在执行的安卓动作计数）；(c) `AgentServer.shut_down()`（失败也继续），然后 `os._exit(0)`，`owner.lock` 随进程释放。测试：`test_android_core.py` `ParentExitTests`、`test_android_gesture.py` 的父进程退出提前抬起。实测（`parent_exit_probe.py`，2026-12-04）：客户端一侧被 `SIGKILL` 后 agent 1.06 秒退出（没有正在执行的动作，不用等宽限）。
4. **菜单上的第二处 UID。** 旧栈和上游的图片策略都只涂黑大世界左下角的 UID（`uid_roi`）；美鸭梨菜单右侧的资料面板也显示 UID（约 x 940–1135、y 300–325）。`session.py`：`masked_frame(frame)` 在副本上涂黑 `MENU_UID_ROI` = x 900–1180、y 290–335（1280×720 坐标，按较短的参考轴缩放，和上游的角落掩码一样），`AndroidEvidence.save` 对提供的帧和最后观察的帧都先这样处理再交给 `diagnostics.save_image`（它再按上游策略涂左下角），不论是哪个页面；同一把锁管 `remember_frame`、`release_frame` 和 `save`，保存时不会拿到没处理的帧。`AndroidRuntime.diagnostic` 经它保存。P4 里直接调 `diagnostics.save_image` 的地方（旧 `shop.keep_frame` 等）也要先过 `masked_frame`。测试：`test_android_core.py` `MenuUidMaskTests`（合成帧）。

5. **每张决策帧只放行一次输入（Codex 第一轮第 4 条）。** 旧规则（`DeviceInputState.predates_input(frame, gesture=...)`）：手势要帧在此前所有输入之后截，其他输入只要帧在最近一次手势之后截，于是同一张帧上可以先后点两下或点一下再输入文字（第一下可能打开一个弹窗，第二下落在弹窗上）。新：`predates_input(frame)` 对所有输入（点击、滑动、文字、手势）都要求帧上记的输入数等于当前已发的输入数，在发送锁里检查；不满足时抛 `runtime.FramePredatesInput`（`DecisionExpired` 的子类），什么都不发、不预留、不停止输入，调用方按已有的「重新判断」路径在新帧上再决定（`pages` 和 `_touch_key` 都已经捕获 `DecisionExpired`）。手势在旧规则下的拒绝原来是 `UnsupportedInput`（任务停下），现在也是这个可重新判断的异常。`test_android_gesture.py` 的 `test_5_two_taps_from_one_frame...` 改为：第二下被拒，什么都没发，没留预留，没停止输入。旧栈 P4 页面模块里没有故意从一张帧发两次输入的地方（汇报里有逐条核对）。
6. **每个输入都要截止时间（Codex 第一轮第 3 条）。** `action` 的 `_not_after`、`gesture`、`input_text`、`gesture.joystick_step`、`bell_step`、`camera_drag` 的 `not_after` 都必填（后几个是没有默认值的关键字参数），而且必须是有限数（`runtime._require_deadline`），不再有「没有截止时间」。点击和滑动的 Maa 参数（`_android_parameters`，原 `_android_dispatch` 里构造 `JClick`/`JSwipe` 的部分）在最后检查之前就构造好，截止时间是发送前的最后一步（`_android_dispatch(context, prepared)` 只负责提交）。`camera_drag` 把截止时间带给 `action`。P2 里的调用方（`pages`、`_touch_key`）原本就带着确认帧的截止时间。

## 5. 其余不是逐行搬的地方

1. **R7：动作开头核对连接。** 设计 2.1 要求「安卓动作第一次执行时用 `Controller.info` 核对连接的确实是 Adb」。`android.registration._check_connection`：在安卓会话里、动作代码之前，`check_controller_info(session.controller.info)`（旧 `target.py` 的同名函数：`type == "adb"` 且有 `adb_serial`），不是就抛 `NavigationError`，按普通失败处理（证据、「未完成」提示），动作代码不执行、什么都不截图不发送。每个根动作都核对（不缓存）。测试：`test_android_core.py` `WrapperTests`、`test_android_isolation.py`。
2. **包装器（`android/registration.py` ← 旧 `agent/registration.py`）。** `_print_exc` 63–70、`_android_redacted` 73–79、`_android_stopped` 100–106 去掉 `game_backend() != "android"` 的电脑分支，其余逐行。`android_action` ← `agent_action` 109–192：耗时统计（`action_profile`）、`message_scope`、会话、`action_exception`/`action_failed` 两种证据、「`<节点> 未完成：…`」提示、用户停止不算失败（除非有未确认的触摸）逐行；去掉：任务准入（`task_entry_supported`，设计 3.3 改由客户端的精确入口清单）、开始提示（`_write_start_notice`，`tasks.json` 不再有）、`stop_on_failure`（安卓不用）、`daily_config`/`feature_settings` 的名字例外（电脑动作）、`local_registration`（电脑的启动协调）、`agent_recognition`（安卓不注册自定义识别）。`task_session(..., node_name=...)` → `android_session(context, task_id)`。上游遥测和诊断上传不接（这个包装器里本来也没有接口；隔离测试固定不导入 `navigation.telemetry`、`collection.*`）。
3. **`write_message` 的 `report`。** 上游 `message_log.write_message(text, display)` 没有 `report`。`android.registration.write_message(text, display, *, report=None)`：三者先打码，`report` 写进文本（`text == report` 时文本是 `[[REPORT]]<report>`，否则 `<text>\n[[REPORT]]<report>`），再调上游。P2 里没有调用者（旧调用者是 P4 的 `teleport.py`、`walk_probe.py`）。
4. **`device_input()` 的根。** 旧：`DATA_ROOT if os.environ.get(DATA_ROOT_ENV, "").strip() else None`（`MAANIKKI_DATA_ROOT`）。新：`chosen_data_root()`：`MAANIKKI_DATA_DIR` 非空白时为 `client_config.data_dir(ROOT)`（即它的值），否则 `None`；只有 `MAANIKKI_CONFIG_DIR`（上游 `data_dir` 会取它的父目录）也是 `None`，从不回落到安装目录。布局常量见第 6 节。
5. **`DeviceInputState`** 逐行搬，只把 `root / "config" / "android-input"`、`"touch.json"`、`"stop.request"`、`"owner.lock"`、`root / "logs" / "android-input.jsonl"` 换成同值的命名常量（`ANDROID_INPUT_DIR`、`TOUCH_MARKER`、`STOP_REQUEST`、`OWNER_LOCK`、`INPUT_LOG`）。`take_owner_lock` 逐行。`android_user_stop` 去掉 `game_backend() != "android"` 的电脑分支。
6. **打码的位置。**（Codex 第一轮之后：`AndroidEvidence.save` 不再调上游的 `save`、消息不再经上游的 `message_log`，见第 12 条；打码的规则不变。） 旧栈在 `diagnostics.FailureEvidence.save` 里打码（reason、details、observations）、在 `message_log.write_message` 里打码；上游两处都不打码，也不能改。新：`AndroidEvidence(FailureEvidence)` 在 `observe` 时打码（先打码、再交给上游 `brief` 截断，比旧的「先截断后打码」更严：截断不会切开一个 UID 让它漏过）、在 `save` 时打码 reason 和 details，再调上游 `save`；运行时的 `log`、包装器的提示、`_print_exc` 都先打码再调上游。图片由上游的 `uid_roi` 涂黑（未变）。测试：`test_android_core.py` `RedactionTests`（旧 `test_android_account.py` `ScrubTests` 的安卓一侧：两种失败现场、消息日志、带 `report` 的消息、实时消息、写日志失败时的显示回退、未完成提示、stderr）。
7. **`connect_target`** ← 旧 `host/__init__.py` 550–571 的安卓分支（读 `controller.info` 失败 → `NavigationError`，然后 `AndroidTarget(info, controller)`），放进 `target.py`。`UnsupportedInput` ← 旧 `host/__init__.py` 90–93，放进 `target.py`。
8. **`agent/android/__init__.py`** ← 旧 `host/android/__init__.py` 19–64（`DISPATCHABLE_ACTIONS`、`FRAME_SIZE`、`touch_point`、`check_touch_fields`）逐行；`CAPABILITIES` 和任务清单（67–130）不搬（设计 3.1、3.3）。
9. **`check_action.py`（新文件）**：`nikki.android.check`，来自旧 `action/gameplay.py` 47–59 的 `android_check` 分支和 124–135 的异常处理：只跑 `check(runtime)`，不看参数，不做恢复（旧代码要入口和参数一致，否则拒绝，因为同一个 `nikki.gameplay` 还能跑会点击的东西；新动作只能做检查，所以不需要）。已登记在 `agent_main.ACTION_MODULES`。
10. **`gesture.py` 的唯一非导入改动**：`_refuse_off_android` 去掉 `if not capabilities(game_backend()).touch_actions_only: raise …`（安卓上恒不成立）；`frame is None` 的检查保留。
11. **`account.py` 提前到 P2 搬**（只改导入）：打码（`scrub`）和 `pages.send_text` 的 `uid_shaped` 在 P2 就要用。它的识别函数（`uid_on`、`read_uid`）懒导入 P4 的 `android.move`，P4 之前调用会 `ImportError`（P2 没有调用者）。它的测试（识别、记录）留到 P4；`scrub` 的测试见第 6 条。`account.ACCOUNTS_DIR` 和 `device.ACCOUNTS_DIR` 同值（测试固定）。

12. **安卓的输出放在 `logs/android/`，不放在 `debug/`（Codex 第一轮第 1 条）。** 桌面客户端的诊断收集器（`client/src-tauri/src/commands/utils.rs` 的 `get_logs_dir()` = `<数据目录>/debug`，`telemetry.rs` 把它交给 `task_diagnostics.rs` 的 `capture_task_start`，`discover_files` 递归走这棵树，取 `*.log` 的尾部和 `on_error/` 里新写的图片，桌面任务失败时上传）会扫到同一数据目录下安卓写进 `debug/` 的东西。新：`android/device.py` 的 `ANDROID_OUTPUT_DIR = logs/android`，下面 `framework/`（安卓 agent 的 `Tasker.set_log_dir`）、`messages/`（新的 `android/messages.py`，记录格式同上游，先打码）、`on_error/`（`AndroidEvidence.save` 按上游 `FailureEvidence.save` 的字段、去重和「失败现场」消息写在这里，图片用白名单里的 `diagnostics.save_image`；为此白名单加了 `diagnostics.brief`）。给用户看的消息仍走 `MaaNikki_Daily_Message` 的 focus，不经过这个文件。安卓包不再导入上游的 `message_log`。测试在文件系统上核对：隔离测试的子进程走完核心路径后数据目录里没有 `debug/`，只有 `logs/android/`、`logs/android-input.jsonl`、`logs/performance/`、`config/android-input/`；`test_android_dispatch.py` 核对框架日志目录。客户端那边还要做的写进计划文档（风险 180 之后的 P5 备注）。
13. **其余 Codex 第一轮的小修**：一把证据锁（见第 4 节第 4 条）；观察记录在 `brief` 截断之后连 `kind` 再打码一次；父进程退出的宽限之后、拆除之前先起一个 2 秒的强制退出计时器（`FORCED_EXIT_S`）；没有 `context.tasker` 的回调直接拒绝（R7 不能跳过）；`_capture` 在最后那把锁里重查停止输入（`halted`、`parent_exited`）之后才校验画面；所有 `post_stop` 都经过 `device.post_stop_unless_lift_queued`（有排队中的抬起就不停止任务器，`_halt_unconfirmed` 原来就这样，会话的画面尺寸停止和游戏退出停止现在也这样）；隔离测试的 AST 检查不许导入 `main`，外部导入只许标准库、`maa`、`cv2`、`numpy`。

14. **Codex 第二轮**：`post_stop_unless_lift_queued` 在输入锁里一步完成「查排队中的抬起、停止任务器」（手势从预留到清理、设备确认一直持有这把锁，`keep_queue` 也在锁里设标志；`Tasker.post_stop` 只是投递，不等框架，所以持锁不会死锁），别的线程的停止要等手势出结果：抬起确认了才停，抬起还排着就不停。`_frame_still_valid` 也比较输入数（`not predates_input(frame)`），两帧决策的决定帧和确认帧都必须在上一次输入之后截（发送锁里对确认帧的检查保留）；P4 里用它判断旧帧的地方（例如 `account.Binding.valid`）因此在任何输入之后都会作废、要重新确认。点击和滑动的截止时间改在 `measure("input.action")` 里面、紧挨着 `run_action_direct` 取样（`_ExpiredBeforeSend` 走未发送的清理：记 `cancelled`、放开预留、不计入输入数、记 `confirm.elapsed`）；文字输入的检查后面只有两句内存操作就是 `post_input_text`，手势的最后一次检查在 `gesture._send_steps` 里第一个 `post_touch_down` 之前（原来就是）。`AndroidEvidence.republish` 不做任何事（上游的会去 `debug/on_error/` 找、经上游写入器写 `debug/messages/`）。没有 `tasker` 的回调先判断，不继承外层会话；消息记录的 `action` 字段也打码。隔离测试的子进程把上游的 `message_log.write_message`、`diagnostics.write_message`、`FailureEvidence.save/republish` 换成记录并抛错的函数，结束时要求一次都没被调；AST 白名单里去掉了 `message_log`。

15. **Codex 第三轮**：`_capture` 第一段持锁的部分只剩触摸状态读取、截图和像素传出；原来锁里的 `if self.stopped: return None`、`check_focus()` 和代数比较（旧 `Runtime._capture` 1190–1195 行在锁里）挪到放锁之后（放锁之后本来就有同样的焦点和代数检查，不通过就重新截图）。原因：`check_focus` 会进入焦点暂停、在锁里轮询 `tasker.stopping`，而另一个回调的游戏退出停止要拿这把锁才能投递，两边互相等。最后那段持锁的「纪元、停止输入、校验、打标记」不变。其余持有输入锁的地方都没有焦点等待：点击和手势的派发（焦点读取、`run_action_direct`、手势的有时限轮询、设备确认的 0.15 秒间隔读取）、文字输入（`post_input_text().wait()`）、`target._shell`/`_read_focus`（每次 shell 读取最多 5 秒）都是有上限的，故意持锁（触摸期间不截图、不让停止插进来）；画面尺寸不对时 `validate_frame` 在锁里存现场、发消息（消息节点的 `run_task`）、投递停止，也不等别的线程。

16. **第三轮之后的窄审**：只把焦点检查挪到放锁之后，会让「截图完成时是桌面、传像素期间游戏回来」的帧被当成当前帧（之后的读取看到游戏，代数和纪元都没变）。现在第一段持锁的部分在 `completed_capture()` 之后、`result.get()` 之前做一次 `_device_focus_now()`（一次有上限的读取，不等、不睡、不轮询）：读到不是游戏或读不出就丢掉这张帧（读取本身也推进纪元）、放锁，再回到循环开头由原有的焦点检查在锁外等游戏、重新截图（旧 `Runtime._capture` 在锁里调 `check_focus()`，这一步代替它里面那次焦点读取，等待留在锁外）。测试：`DeviceFocusCaptureTests` 里桌面时机那条（那张帧没传像素、没打标记，从它决定的点击被拒）；`ReviewRound3Tests` 改成等 B 进入焦点暂停之后才让 A 停止，结果固定为 `TaskStopped`。

## 6. 数据根布局和设备锁

数据根以下的布局不变，相对路径命名在 `android/device.py`：`ANDROID_INPUT_DIR = config/android-input`（`owner.lock`、`touch.json`、`stop.request`）、`ACCOUNTS_DIR = config/android/accounts`、`ANDROID_CONFIG_DIR = config/android`、`INPUT_LOG = logs/android-input.jsonl`。

**设备锁**：旧栈 agent 里没有设备锁的代码；设备锁由客户端（`android_input.rs` 的 `device_lock_path(DEVICE_LOCK_DIR, serial)` = `/tmp/maanikki-android-<serial>.lock`）和运行器（`runner.py` 的同名函数）在启动 agent **之前**拿、整轮持有。P2 的改动：`android/device.py` 定义主机唯一的 `DEVICE_LOCK_PATH = /tmp/maanikki-android.lock`（固定路径，与数据目录、`TMPDIR`、ADB 地址都无关）和 `take_device_lock()`（不阻塞的 `flock`，拿不到就 `UnsupportedInput`，锁文件从不删除），给 P3 的运行器用（客户端在 P5 用 Rust 拿同一个文件）。agent 进程自己**不拿**（它的父进程持有，拿就会失败），测试固定 `claim()` 和焦点读取不碰它。

## 7. 依赖 P4 模块的懒导入（保留原样）

- `pages.shop_arrow_clear`（因此 `pages._shop_back_clear`、`tap_on_page` 对「商城」样标题页面的返回箭头、`to_hud`、`back_through` 在这种页面上）懒导入 `android.shop`。P4 之前这条路径在点击之前就 `ImportError`，不发送。
- `account.uid_on`、`account.read_uid`（因此 `identify`、`confirm_frame` 的读取部分）懒导入 `android.move`。

## 8. 测试

| 文件 | 来源 | 数目 |
| --- | --- | --- |
| `scripts/test_android_backend.py` | 旧同名文件，去掉任务分档、能力表、电脑后端、旧任务（月卡、商城、邮件）的测试；加桌面时机那条 | 91 |
| `scripts/test_android_actions.py` | 旧同名文件，去掉 `resource_android/` 和框架的测试（P3）、电脑分支的测试；加 `NoPointerAfterTapTests`、`InterveningInputTests` | 71 |
| `scripts/test_android_gesture.py` | 旧同名文件，去掉电脑后端的子进程检查；加父进程退出时提前抬起 | 49 |
| `scripts/test_android_core.py` | 新：文字输入（含旧 `TextInputTests`）、打码、包装器、会话、布局和锁、资源路径、父进程看门狗、菜单 UID 掩码、Codex 第一至三轮 | 58 |
| `scripts/test_android_isolation.py` | 新（设计 2.3）：子进程走核心路径、模块集合、写到哪里、AST 白名单、只有运行时发输入、不接遥测 | 9 |
| `scripts/test_android_dispatch.py` | P1，`agent_main` 现在登记了只读检查；框架日志目录 | 15 |

## 9. R4：Mac 上客户端被强杀时 agent 会不会退出

`scripts/android/parent_exit_probe.py`（离线、不连设备）：一个小父进程用 MaaFramework 的 `AgentClient` 起 `agent/main.py`（`PI_CONTROLLER` 为 Adb，走安卓入口），连接成功后被 `SIGKILL`，然后看 agent 30 秒。2026-12-04 在本机：修之前 agent 30 秒内没有退出（状态 `S`，停在 `AgentServer.join()`），由探针杀掉；加了父进程看门狗（第 4 节第 3 条）之后 1.06 秒退出。记为风险 177。

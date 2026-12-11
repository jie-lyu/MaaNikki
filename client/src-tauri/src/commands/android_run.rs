//! The Android run slot (docs/android-on-upstream-design.md 1.3, 2.1, 3.5; docs/android-support-plan.md
//! 「客户端接线的设计」). Compiled on macOS only: on every other host this module does not exist and the shared files'
//! hooks into it are compiled out, so Windows builds upstream's code unchanged.
//!
//! The process has one Android run slot: Idle → Starting(token) → Running(token) → Finishing(token) → Idle. The run's
//! Tasker, resource, AgentClient and agent child belong to the slot, never to the instance's `tasker`/`resource`/
//! `agent_clients`/`agent_children`, so upstream's start, stop, callback and release code never sees them. The shared
//! functions only gain an entry branch that diverts an Adb instance here or refuses while the slot is busy for it;
//! Win32 and MacOS instances never reach the slot (it is claimed only by an Adb instance's start, and while it is held
//! that instance cannot reconnect, change controller or be destroyed).
//!
//! The preview narrows the state space by refusing instead of handling every timing: one Android instance at a time;
//! whole batches only, of the twelve public `MaaNikki_Android_*` entries, never appended to, and with no option but the
//! Android tasks' own on/off switches (android_override: every other part of an override is dropped); while busy (finishing included) no reconnect, controller change,
//! disconnect, instance or resource destruction, resource load, screencap or direct click; after a stop the next start
//! is refused until the agent child has exited and `owner.lock` is free.
//!
//! What a run uses is the slot's own: a fresh resource loading `resource` then `resource_android` from the install
//! directory (never the instance's resource, which the HTTP interface can load from any path, and no MXU client actions,
//! some of which start host programs); an agent launched from the install directory with `python agent/main.py`
//! (never a request's cwd, executable or arguments); the agent's output goes to `<data>/logs/android/agent/` only.
//! The slot reports to the local task statistics (task_stats) and nothing else: no telemetry, no diagnostic upload
//! (a test reads this file to keep it so).
//!
//! Lock order: slot → instances (`MaaState::instances`). The Tasker, AgentClient or child is never dropped, and the
//! Tasker never waited on, while either lock is held: its callback thread takes both.

use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant, SystemTime};

use log::{info, warn};
use maa_framework::agent_client::AgentClient;
use maa_framework::common::{AdbInputMethod, AdbScreencapMethod};
use maa_framework::resource::Resource;
use maa_framework::tasker::Tasker;
use tauri::{Emitter, Manager};

use super::types::{ControllerConfig, InstanceRuntime, MaaState, TaskConfig, TaskStatus};

mod activity;
mod framework_frames;

// ============================================================================
// The entry list, the agent, the refusals
// ============================================================================

/// The twelve public Android entries (resource_android/pipeline/android_entries.json; scripts/android/runner.py
/// PUBLIC_ENTRIES). The client accepts these and nothing else: the runner's dev-only entries never.
pub const PUBLIC_ENTRIES: [&str; 12] = [
    "MaaNikki_Android_Check",
    "MaaNikki_Android_Mailbox",
    "MaaNikki_Android_MonthlyPass",
    "MaaNikki_Android_Zhaoxi",
    "MaaNikki_Android_Xinghai",
    "MaaNikki_Android_RedeemCodes",
    "MaaNikki_Android_Dig",
    "MaaNikki_Android_WeeklyFreeGifts",
    "MaaNikki_Android_Realm",
    "MaaNikki_Android_Crown",
    "MaaNikki_Android_MonthlyExchange",
    "MaaNikki_Android_Crystals",
];

/// The controller a run must have been submitted with (PI_CONTROLLER; build/android/interface-overlay.json).
pub const CONTROLLER_NAME: &str = "nikki_android";
pub const CONTROLLER_TYPE: &str = "Adb";

/// The agent the slot launches, relative to the install directory: interface.json's `agent` (a test pins it). The
/// interpreter is resolved like upstream's (a Unix virtual environment's python/bin/python3 for python/python.exe).
pub const AGENT_EXEC: &str = "./python/python.exe";
pub const AGENT_SCRIPT: &str = "./agent/main.py";
/// The resource layers a run loads, in order, from the install directory.
pub const RESOURCE_LAYERS: [&str; 2] = ["resource", "resource_android"];
/// A task's pipeline override on Android when it carries no Android option: nothing (an override could swap the
/// entry's action or chain nodes, so a request's override is never posted as it came).
pub const PIPELINE_OVERRIDE: &str = "{}";
/// The Android task options (build/android/interface-overlay.json `option`): per entry, the option nodes (DirectHit,
/// DoNothing, in no node's `next`; resource_android/pipeline/android_options.json) whose `enabled` flag a request may
/// set. The agent reads the flag (agent/android/options.py); every option node defaults to off (the realm's level node
/// off is the list's last level, the maintainer's default; on is 福鸣之井试炼; the photo nodes on take today's one
/// photo before 朝夕心愿's or 星海拾光's rewards; the like node on gives today's one like on 星绘图册 before 星海拾光's; the exchange node on exchanges 静谧水滴 for the monthly crystals; the 魔物试炼 node on challenges 「攀越」 once when 朝夕心愿 asks for it; the 素材激化 node on makes one portion of 闪亮泡泡 when 朝夕心愿 asks for it). Nothing else of a request's override is ever posted (android_override).
pub const OPTION_NODES: [(&str, &str); 9] = [
    ("MaaNikki_Android_Dig", "MaaNikki_Android_DigRepeat"),
    ("MaaNikki_Android_Realm", "MaaNikki_Android_RealmSpend"),
    ("MaaNikki_Android_Realm", "MaaNikki_Android_RealmLevelFuming"),
    ("MaaNikki_Android_Zhaoxi", "MaaNikki_Android_ZhaoxiPhoto"),
    ("MaaNikki_Android_Zhaoxi", "MaaNikki_Android_ZhaoxiMonster"),
    ("MaaNikki_Android_Zhaoxi", "MaaNikki_Android_ZhaoxiJihua"),
    ("MaaNikki_Android_Xinghai", "MaaNikki_Android_XinghaiPhoto"),
    ("MaaNikki_Android_Xinghai", "MaaNikki_Android_XinghaiLike"),
    ("MaaNikki_Android_MonthlyExchange", "MaaNikki_Android_ExchangeSpend"),
];

/// What a cancelled start returns (the shared flow's marker; the frontend shows no error for it).
const CANCELLED: &str = "MXU_PRE_ACTION_CANCELLED";

pub const BUSY_OTHER_INSTANCE: &str = "同一时间只能有一个安卓实例在运行，请等另一个实例的这一轮结束后再开始。";
pub const ALREADY_RUNNING: &str = "这个实例的安卓任务已经在运行，请等这一轮结束，或先停止。";
pub const STILL_FINISHING: &str = "上一轮安卓任务还在收尾（等待 agent 退出），请稍后再开始。";
pub const STILL_CONNECTING: &str = "这个实例正在连接控制器，请等连接完成后再开始。";
pub const OWNER_LOCK_BUSY: &str =
    "安卓模拟器的输入锁（owner.lock）还被别的进程占用（例如上一轮还没退出的 agent，或开发用的运行器），请等它结束后再开始。";
pub const EMPTY_BATCH: &str = "没有要在安卓模拟器上运行的任务。";
pub const NOT_FROM_TASK_LIST: &str = "安卓模拟器上只能从任务列表开始任务。";
pub const DUPLICATE_ENTRIES: &str = "任务列表里有重复的条目，无法在安卓模拟器上开始。";
pub const WRONG_CONTROLLER: &str =
    "这一批任务不是为安卓模拟器控制器（nikki_android）提交的，无法在安卓模拟器上开始，请重新选择控制器后再运行。";
pub const NOT_CONNECTED: &str = "安卓模拟器没有连接，请重新连接后再开始。";
pub const CONTROLLER_STOPPED: &str = "安卓模拟器的连接在上一次停止之后需要重新建立，请先重新连接，再开始。";
/// Upstream's text for its one-task-group-at-a-time rule (maa_agent.rs start_tasks_impl), used both ways.
pub const OTHER_GROUP_RUNNING: &str = "请先停止正在运行的任务组，再启动日常或辅助功能。";
pub const DIRECT_CLICK_REFUSED: &str = "安卓模拟器上不提供直接点击：触摸只由 agent 在核对画面并记录之后发送。";
pub const SCREENCAP_HELD: &str =
    "安卓模拟器正在运行任务，这时不另外截图（截图只由 agent 在没有按住的触点时发出），请用最近一次的截图。";
pub const NOTHING_POSTED: &str = "安卓任务一个也没能提交（模拟器可能已经断开），这一轮已结束；请检查连接后重新开始。";
pub const QUITTING: &str = "MaaNikki 正在退出，不再开始安卓任务。";
pub const DEVICE_BUSY: &str =
    "另一个 MaaNikki 进程正在驱动安卓模拟器（例如开发用的运行器，或另一个 MaaNikki 客户端），请等它结束后再开始。";
pub const APPEND_REFUSED: &str = "安卓模拟器上暂不在运行中追加任务，请等这一轮结束后再开始。";
pub const LIVE_OVERRIDE_REFUSED: &str = "安卓模拟器上运行中不能修改任务选项。";
/// The controller changed between a start's decision and its bind (both directions).
pub const CONNECTION_CHANGED: &str = "开始之前当前连接的控制器发生了变化，请重新开始。";
/// This client process has upstream's telemetry (and with it the diagnostic upload) active: an Android run is not
/// started (its frames and the framework's log hold the game UID; docs/android-p5-hooks.md 6.2).
pub const SCREENCAP_IN_FLIGHT: &str = "客户端还在给安卓模拟器截图，请稍后再开始。";
pub const TELEMETRY_ACTIVE: &str = "此版本会上传诊断信息，安卓运行在此版本中不可用。";

/// The agent's stop pipe (agent/android/agent_main.py STOP_PIPE_ENV): the slot owns the child's stdin and writes
/// STOP_LINE to stop a run without the data directory.
pub const STOP_PIPE_ENV: &str = "MAANIKKI_ANDROID_STOP_PIPE";
pub const STOP_PIPE_STDIN: &str = "stdin";
pub const STOP_LINE: &str = "stop";
/// PI_* keys the slot sets itself; a request's pi_envs never overrides them.
pub const RESERVED_PI_KEYS: [&str; 1] = ["PI_MAANIKKI_DATA_OVERLAY"];

fn entry_refused(entry: &str) -> String {
    format!("{} 不是安卓模拟器上的任务，这一批没有开始。", entry)
}

/// `own`: the run is this instance's; otherwise another Adb instance's run holds the slot (which may drive the same
/// emulator under another serial).
fn busy_refusal_for(op: Op, finishing: bool, own: bool) -> String {
    let action = match op {
        Op::Connect => "重新连接或更换控制器",
        Op::Disconnect => "断开控制器",
        Op::DestroyInstance => "关闭这个实例",
        Op::LoadResource | Op::DestroyResource => "重新加载或更换资源",
        Op::Screencap => return SCREENCAP_HELD.to_string(),
    };
    if !own {
        return format!("安卓模拟器预览版：另一个安卓实例的任务正在运行或收尾，这期间不能{}，请等它结束后再试。", action);
    }
    if finishing {
        format!("安卓模拟器预览版：上一轮安卓任务还在收尾（等待 agent 退出），这期间不能{}，请稍后再试。", action)
    } else {
        format!("安卓模拟器预览版：安卓任务运行中不能{}，请先停止并等这一轮收尾结束后再试。", action)
    }
}

/// Operations refused while the slot is busy for the instance.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    Connect,
    Disconnect,
    DestroyInstance,
    LoadResource,
    DestroyResource,
    Screencap,
}

/// Operations refused on every Adb instance, checked inside the instance lock where they dispatch.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AdbOp {
    /// run_task_impl (Tauri maa_run_task, HTTP /tasks/run).
    AppendTask,
    /// override_pipeline_impl.
    ChangeOptions,
    /// post_click_impl.
    Click,
}

// ============================================================================
// The slot
// ============================================================================

/// The slot's phase. A start takes a new token; callbacks, stops and finishing act only on their own token's run.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) enum Phase {
    #[default]
    Idle,
    /// `cancelled`: the user stopped while starting; the start finds it before posting and finishes itself.
    Starting { token: u64, instance_id: String, cancelled: bool },
    Running { token: u64, instance_id: String },
    /// `released`: the finishing worker let go of the run's Tasker, agent and child, but owner.lock was still held;
    /// every later check of the slot tries the lock again and returns to Idle once it is free.
    Finishing { token: u64, instance_id: String, released: bool },
}

impl Phase {
    fn instance_id(&self) -> Option<&str> {
        match self {
            Phase::Idle => None,
            Phase::Starting { instance_id, .. }
            | Phase::Running { instance_id, .. }
            | Phase::Finishing { instance_id, .. } => Some(instance_id),
        }
    }
}

/// Finishing's bounds (shortened in the unit tests).
#[derive(Clone, Copy, Debug)]
pub(crate) struct Timing {
    /// How long the stop handshake waits for an already reserved touch to finish (`touch.json` gone), and how often.
    pub touch_wait: Duration,
    pub touch_poll: Duration,
    pub tasker_stop: Duration,
    pub child_exit: Duration,
    pub lock_wait: Duration,
    pub poll: Duration,
    /// How long quitting the client waits for a finishing run to reach the point where no touch can be cut: at least
    /// the longest gesture cap (the bell, 4.5 s) plus its confirmation (1.5 s) and cleanup.
    pub exit_wait: Duration,
    /// How long a start waits for the agent's handshake (or until the agent process exits, whichever comes first).
    pub handshake: Duration,
    /// How long a claim waits for screencaps already allowed to go out (screencap_hold).
    pub screencap_drain: Duration,
}

impl Default for Timing {
    fn default() -> Self {
        Timing {
            touch_wait: Duration::from_secs(5),
            touch_poll: Duration::from_millis(50),
            tasker_stop: Duration::from_secs(10),
            child_exit: Duration::from_secs(5),
            lock_wait: Duration::from_secs(10),
            poll: Duration::from_millis(100),
            exit_wait: Duration::from_secs(10),
            handshake: Duration::from_secs(120),
            screencap_drain: Duration::from_secs(2),
        }
    }
}

/// What finishing needs of a run's Tasker (a fake in the unit tests).
pub(crate) trait RunTasker: Send {
    fn running(&self) -> bool;
    fn post_stop(&self);
}

impl RunTasker for Tasker {
    fn running(&self) -> bool {
        Tasker::running(self)
    }
    fn post_stop(&self) {
        let _ = Tasker::post_stop(self);
    }
}

/// The agent child of a finishing run, shared by its finishing worker and an exit (kill_on_exit) that may have to kill
/// it first. None once it has been reaped.
type SharedChild = Arc<Mutex<Option<Child>>>;

fn lock_child(agent: &Mutex<Option<Child>>) -> MutexGuard<'_, Option<Child>> {
    agent.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Kills the agent child now (if it has not been reaped yet) and reaps it.
fn kill_agent(agent: &Mutex<Option<Child>>) {
    if let Some(mut child) = lock_child(agent).take() {
        let _ = child.kill();
        let _ = child.wait();
    }
}

/// Disconnects an agent client with a 5 s bound (the old Mac layer's maa_agent.rs disconnect_agent): the close request
/// otherwise waits forever, and an agent that shook hands but stopped answering would keep the run Finishing for good.
/// A failed disconnect still clears the client's registrations when the client is dropped.
fn disconnect_agent(client: &AgentClient) {
    if let Err(e) = client.set_timeout(5_000) {
        warn!("[android_run] failed to bound the agent disconnect: {}", e);
    }
    let _ = client.disconnect();
}

/// A finishing worker's progress, read by an exit during Finishing.
struct WorkerProgress {
    token: u64,
    /// No touch can be cut any more: the run's tasker was not running, or the reserved touch was gone after the stop
    /// request, or the agent was killed and the tasker then stopped by itself.
    settled: bool,
    agent: SharedChild,
}

/// What a run tells the client (Tauri, the WebSocket and the local task statistics in production; recorded in tests).
pub(crate) trait RunEvents: Send + Sync {
    fn state_changed(&self, instance_id: &str, kind: &str);
    fn message(&self, instance_id: &str, line: &str);
    /// A task that started and had no end callback when the run ended: recorded in the local task statistics as a
    /// failed run, at most once per task (later callbacks are ignored).
    fn retire(&self, instance_id: &str, task_id: i64);
    /// A user stop ended with a touch still unconfirmed (its marker kept): the tasks the stop had left idle, and the
    /// run, are failed after all (apply_unconfirmed).
    fn unconfirmed(&self, instance_id: &str, stopped: &[String]);
}

struct AppEvents(tauri::AppHandle);

impl RunEvents for AppEvents {
    fn state_changed(&self, instance_id: &str, kind: &str) {
        super::utils::emit_state_changed(&self.0, instance_id, kind);
    }
    fn message(&self, instance_id: &str, line: &str) {
        emit_message(&self.0, instance_id, line);
    }
    fn retire(&self, instance_id: &str, task_id: i64) {
        super::task_stats::on_task_finished(&self.0, instance_id, task_id, false);
    }
    fn unconfirmed(&self, instance_id: &str, stopped: &[String]) {
        if let Some(state) = self.0.try_state::<Arc<MaaState>>() {
            apply_unconfirmed(&state, instance_id, stopped);
        }
    }
}

/// One line of the slot's own (it holds no game text) for the instance's log in the UI: the same events as upstream's
/// agent output (maa_agent.rs emit_agent_output), sent here so the agent's own output never takes this path.
fn emit_message(app: &tauri::AppHandle, instance_id: &str, line: &str) {
    if let Some(ws) = app.try_state::<Arc<crate::ws_broadcast::WsBroadcast>>() {
        ws.send(crate::ws_broadcast::WsEvent::AgentOutput {
            instance_id: instance_id.to_string(),
            stream: "stderr".to_string(),
            line: line.to_string(),
        });
    }
    let event = super::maa_agent::AgentOutputEvent {
        instance_id: instance_id.to_string(),
        stream: "stderr".to_string(),
        line: line.to_string(),
    };
    if let Err(e) = app.emit("maa-agent-output", event) {
        warn!("[android_run] failed to emit a message: {}", e);
    }
}

/// The run's own handles.
pub(crate) struct RunHandles {
    pub tasker: Option<Box<dyn RunTasker>>,
    pub client: Option<AgentClient>,
    pub child: Option<Child>,
    pub events: Arc<dyn RunEvents>,
}

/// The tasks of the running run: which were posted (with their names), which started, which ended.
#[derive(Default)]
struct RunProgress {
    posted: Vec<i64>,
    names: HashMap<i64, String>,
    started: HashSet<i64>,
    finished: HashSet<i64>,
}

impl RunProgress {
    /// The tasks that started and have no end callback, in posting order; taken once (so each is retired once).
    fn take_unfinished(&mut self) -> Vec<i64> {
        let progress = std::mem::take(self);
        progress
            .posted
            .into_iter()
            .filter(|id| progress.started.contains(id) && !progress.finished.contains(id))
            .collect()
    }
}

#[derive(Default)]
struct SlotInner {
    phase: Phase,
    run: Option<RunHandles>,
    progress: RunProgress,
    /// Connections in progress per instance (counted at connect_controller_impl's entry, until it returns).
    connecting: HashMap<String, usize>,
    next_token: u64,
    /// The finishing worker of the run being finished (None once it is done).
    worker: Option<WorkerProgress>,
    /// Set when the client starts quitting (kill_on_exit): no Android start is admitted or committed any more.
    closed: bool,
    /// The host-unique device lock (android_input::DEVICE_LOCK_PATH), taken at the claim and held until the slot is
    /// Idle again: the developer runner and other clients take the same file.
    device_lock: Option<std::fs::File>,
    /// The macOS process activity (App Nap off, see activity.rs) of the run, begun at the claim and ended when the slot
    /// is Idle again or the finishing worker has released the run's handles, whichever comes first.
    activity: Option<activity::Activity>,
    /// The instance and task ids of the last committed Android batch: maa_get_task_status answers them from the
    /// instance's task states until the next batch replaces them (the run's Tasker never was on the instance).
    last_batch: Option<(String, HashSet<i64>)>,
    /// The token and task ids a user stop cancelled (posted, no end callback yet): their terminal task callbacks are
    /// not forwarded to the UI (no 未完成 for work the user cancelled). Replaced by the next committed batch.
    cancelled: Option<(u64, HashSet<i64>)>,
    /// The token and claim time of the latest run: the finishing worker deletes the framework's frames of Android
    /// entries not older than it (framework_frames).
    run_started: Option<(u64, SystemTime)>,
}

impl SlotInner {
    /// Back to Idle; the device lock is released and the process activity ended with it.
    fn to_idle(&mut self) {
        self.phase = Phase::Idle;
        self.device_lock = None;
        self.activity = None;
    }
}

/// The process's one Android run slot (in `MaaState`).
pub struct AndroidRunSlot {
    inner: Arc<Mutex<SlotInner>>,
    /// The data directory (owner.lock, stop.request, touch.json, the agent log); None: the client's data directory.
    data_dir: Option<PathBuf>,
    /// The install directory (resources, the agent); None: the client's install directory.
    install_dir: Option<PathBuf>,
    /// The host-unique device lock (a test file in the unit tests).
    device_lock_path: PathBuf,
    timing: Timing,
    /// The claim's connection check (the unit tests have no native controller handle and check the configuration).
    connection_check: fn(&InstanceRuntime) -> Result<(), String>,
    /// Begins the run's process activity at the claim (the unit tests count begins and ends instead).
    begin_activity: activity::BeginActivity,
    /// Whether upstream's telemetry is active in this process (telemetry::is_active, read-only; a fake in the tests).
    telemetry_active: fn() -> bool,
    /// Screencap passes out (screencap_hold); a claim waits for none.
    screencaps_in_flight: Arc<AtomicUsize>,
}

impl Default for AndroidRunSlot {
    fn default() -> Self {
        AndroidRunSlot {
            inner: Arc::default(),
            data_dir: None,
            install_dir: None,
            device_lock_path: PathBuf::from(super::android_input::DEVICE_LOCK_PATH),
            timing: Timing::default(),
            connection_check: connected_adb,
            begin_activity: activity::process_activity(),
            telemetry_active: super::telemetry::is_active,
            screencaps_in_flight: Arc::default(),
        }
    }
}

fn lock(inner: &Mutex<SlotInner>) -> MutexGuard<'_, SlotInner> {
    // The slot is consistent at the end of every critical section; a thread that panicked holding it must not make
    // Android runs refuse forever.
    inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

impl AndroidRunSlot {
    #[cfg(test)]
    pub(crate) fn for_tests(
        data_dir: PathBuf,
        timing: Timing,
        connection_check: fn(&InstanceRuntime) -> Result<(), String>,
    ) -> Self {
        AndroidRunSlot {
            inner: Arc::default(),
            device_lock_path: data_dir.join("maanikki-android.lock"),
            install_dir: Some(data_dir.join("install")),
            data_dir: Some(data_dir),
            timing,
            connection_check,
            begin_activity: Arc::new(|| Box::new(()) as activity::Activity),
            telemetry_active: || false,
            screencaps_in_flight: Arc::default(),
        }
    }

    #[cfg(test)]
    pub(crate) fn with_telemetry(mut self, telemetry_active: fn() -> bool) -> Self {
        self.telemetry_active = telemetry_active;
        self
    }

    #[cfg(test)]
    pub(crate) fn with_activity(mut self, begin_activity: activity::BeginActivity) -> Self {
        self.begin_activity = begin_activity;
        self
    }

    #[cfg(test)]
    pub(crate) fn holds_activity(&self) -> bool {
        lock(&self.inner).activity.is_some()
    }

    #[cfg(test)]
    pub(crate) fn phase(&self) -> Phase {
        lock(&self.inner).phase.clone()
    }

    #[cfg(test)]
    fn connecting(&self, instance_id: &str) -> usize {
        lock(&self.inner).connecting.get(instance_id).copied().unwrap_or(0)
    }

    fn data_dir(&self) -> Result<PathBuf, String> {
        match &self.data_dir {
            Some(dir) => Ok(dir.clone()),
            None => super::utils::get_app_data_dir(),
        }
    }

    fn install_dir(&self) -> Result<PathBuf, String> {
        match &self.install_dir {
            Some(dir) => Ok(dir.clone()),
            None => super::utils::get_exe_directory(),
        }
    }

    /// `<data>/config/android-input`.
    fn lock_dir(&self) -> Result<PathBuf, String> {
        self.data_dir().map(|dir| super::android_input::input_dir(&dir))
    }

    /// The slot's phase when it is busy for this instance. A Finishing slot that only waits for owner.lock tries the
    /// lock first and returns to Idle (None) when it is free.
    fn busy_for(&self, inner: &mut SlotInner, instance_id: &str) -> Option<Phase> {
        self.heal(inner);
        (inner.phase.instance_id() == Some(instance_id)).then(|| inner.phase.clone())
    }

    /// The slot's phase when it blocks a dispatch to this instance: the run is this instance's, or the slot is busy
    /// and the instance's bound controller (or `connecting_to`, a configuration being connected) is Adb: another Adb
    /// instance may address the same emulator under another serial. Returns the phase and whether the run is this
    /// instance's. Win32 and MacOS instances are never blocked by another instance's run. Slot lock → instances lock.
    fn blocks(
        &self,
        state: &MaaState,
        inner: &mut SlotInner,
        instance_id: &str,
        connecting_to: Option<&ControllerConfig>,
    ) -> Option<(Phase, bool)> {
        self.heal(inner);
        match inner.phase.instance_id() {
            None => None,
            Some(owner) if owner == instance_id => Some((inner.phase.clone(), true)),
            Some(_) => {
                let adb = |config: Option<&ControllerConfig>| matches!(config, Some(ControllerConfig::Adb { .. }));
                let bound_adb = state.instances.lock().map_or(true, |instances| {
                    adb(instances.get(instance_id).and_then(|instance| instance.controller_config.as_ref()))
                });
                (bound_adb || adb(connecting_to)).then(|| (inner.phase.clone(), false))
            }
        }
    }

    fn heal(&self, inner: &mut SlotInner) {
        if matches!(inner.phase, Phase::Finishing { released: true, .. })
            && self.lock_dir().is_ok_and(|dir| super::android_input::owner_lock_free(&dir) == Ok(true))
        {
            info!("[android_run] owner.lock is free again; the slot is idle");
            inner.to_idle();
        }
    }
}

// ============================================================================
// The hooks in the shared functions
// ============================================================================

/// start_tasks_impl's entry branch: Some(the instance's start generation) when this start belongs to the slot (the
/// instance's bound controller is Adb). The claim compares the generation: a Stop (or anything else that moves the
/// generation, as upstream's stop does) between this selection and the claim refuses the start, nothing posted.
pub fn divert(state: &MaaState, instance_id: &str) -> Option<u64> {
    let instances = state.instances.lock().ok()?;
    let instance = instances.get(instance_id)?;
    matches!(instance.controller_config, Some(ControllerConfig::Adb { .. })).then_some(instance.start_generation)
}

/// start_tasks_impl's one-task-group-at-a-time rule counts the slot as a running group while it is busy for any
/// instance, finishing included. Read before the instances lock (slot → instances).
pub fn group_running(state: &MaaState) -> bool {
    let slot = &state.android_run;
    let mut inner = lock(&slot.inner);
    slot.heal(&mut inner);
    inner.phase != Phase::Idle
}

/// start_tasks_impl's re-check inside the lock that binds the controller and posts the tasks: a start that was not
/// diverted (its instance was not Adb then) is refused if the instance is Adb now. The other direction (an Android
/// start whose controller is no longer the Adb one it began with) is the slot's own commit check.
pub fn refuse_desktop_bind(instance: &InstanceRuntime) -> Result<(), String> {
    if matches!(instance.controller_config, Some(ControllerConfig::Adb { .. })) {
        return Err(CONNECTION_CHANGED.to_string());
    }
    Ok(())
}

/// Whether the slot concerns this instance at all: its bound controller, or `connecting_to` (a configuration being
/// connected), is Adb. Read under the instances lock alone and never with the slot lock, so a Win32 or MacOS instance
/// never waits on the slot (e.g. behind a claim that drains screencaps). The slot's own instance is always Adb (its
/// configuration cannot change while the slot is busy for it).
fn involves_slot(state: &MaaState, instance_id: &str, connecting_to: Option<&ControllerConfig>) -> bool {
    let adb = |config: Option<&ControllerConfig>| matches!(config, Some(ControllerConfig::Adb { .. }));
    adb(connecting_to)
        || state.instances.lock().map_or(true, |instances| {
            adb(instances.get(instance_id).and_then(|instance| instance.controller_config.as_ref()))
        })
}

/// The slot lock, held by a shared function from its check to its dispatch (taken before the instances lock); none
/// for an instance the slot does not concern.
pub struct Hold<'a> {
    _inner: Option<MutexGuard<'a, SlotInner>>,
}

/// Refuses `op` while an Android run blocks this instance (its own run, starting, running or finishing; or any run
/// when the instance is Adb); otherwise returns the held slot lock, which the caller keeps until it has dispatched,
/// so no run can claim in between. A Win32 or MacOS instance gets an empty hold without touching the slot.
pub fn hold<'a>(state: &'a MaaState, instance_id: &str, op: Op) -> Result<Hold<'a>, String> {
    if !involves_slot(state, instance_id, None) {
        return Ok(Hold { _inner: None });
    }
    let slot = &state.android_run;
    let mut inner = lock(&slot.inner);
    match slot.blocks(state, &mut inner, instance_id, None) {
        None => Ok(Hold { _inner: Some(inner) }),
        Some((phase, own)) => Err(busy_refusal_for(op, matches!(phase, Phase::Finishing { .. }), own)),
    }
}

/// `hold` without keeping the lock (the unit tests' view of the refusals).
#[cfg(test)]
pub(crate) fn refuse_while_busy(state: &MaaState, instance_id: &str, op: Op) -> Result<(), String> {
    hold(state, instance_id, op).map(|_| ())
}

/// Refuses an append, a live option change or a direct click on an Adb instance; called inside the instance lock that
/// dispatches it, so the connection cannot become Adb in between (configuration and handle are published together).
/// An Android run's tasks are the slot's; a direct click bypasses the agent's frame checks and input record.
pub fn refuse_on(instance: &InstanceRuntime, op: AdbOp) -> Result<(), String> {
    if !matches!(instance.controller_config, Some(ControllerConfig::Adb { .. })) {
        return Ok(());
    }
    Err(match op {
        AdbOp::AppendTask => APPEND_REFUSED,
        AdbOp::ChangeOptions => LIVE_OVERRIDE_REFUSED,
        AdbOp::Click => DIRECT_CLICK_REFUSED,
    }
    .to_string())
}

/// A screencap's admission (the subscription and the one-shot command).
pub enum ScreencapGate {
    /// Not the slot's concern: a Win32 or MacOS instance, or a subscription round that sends nothing. Taken without
    /// the slot lock and without a pass, so native capture never waits on (or delays) an Android claim.
    Free,
    /// An Adb instance's screencap allowed out while no run blocks it; kept through the synchronous post_screencap.
    Pass(ScreencapPass),
    /// An Android run blocks this instance (its own run, or any run when the instance is Adb): no screencap; the
    /// agent captures only while no contact is held, under its own input lock, which a client screencap would bypass.
    Held,
    /// This data directory's touch marker (config/android-input/touch.json) is there, slot idle or not: a touch was
    /// never confirmed lifted (e.g. an agent that died with a contact down) and no Adb screencap goes out until the
    /// recovery boundary (a restart, the runner's confirmation) removes it (P5 narrow review, finding 1).
    Unconfirmed,
}

impl ScreencapGate {
    pub fn allows(&self) -> bool {
        matches!(self, ScreencapGate::Free | ScreencapGate::Pass(_))
    }
}

pub const CONNECT_UNCONFIRMED: &str = "安卓模拟器上一次的触摸没有确认抬起（触摸标记还在），恢复之前不连接安卓模拟器；请检查模拟器后重新启动 MaaNikki。";
pub const START_UNCONFIRMED: &str = "安卓模拟器上一次的触摸没有确认抬起（触摸标记还在），不开始新的安卓任务；请先检查模拟器，再重新启动 MaaNikki（或用开发用运行器的恢复确认）。";
pub const TOUCH_UNCONFIRMED: &str = "安卓模拟器上一次的触摸没有确认抬起（触摸标记还在），恢复之前不另外截图；请检查模拟器后重新启动 MaaNikki。";

/// The admission of a screencap that `will_dispatch`. Only an Adb instance's dispatching screencap takes a pass: under
/// the slot lock, only while nothing blocks the instance. A pass is not the slot's MutexGuard (the subscription's future
/// must stay Send) but has the same effect: a claim waits, under the slot lock, until every pass is dropped before the
/// run's Starting begins, so an Adb screencap that passed the check is posted before the run exists (finding 3 of
/// review round 2, a second Adb handle's still-queued capture, is recorded as risk 199).
pub fn screencap_gate(state: &MaaState, instance_id: &str, will_dispatch: bool) -> ScreencapGate {
    if !will_dispatch || !involves_slot(state, instance_id, None) {
        return ScreencapGate::Free;
    }
    let slot = &state.android_run;
    if touch_marker_present(slot) {
        return ScreencapGate::Unconfirmed;
    }
    let mut inner = lock(&slot.inner);
    if slot.blocks(state, &mut inner, instance_id, None).is_some() {
        return ScreencapGate::Held;
    }
    slot.screencaps_in_flight.fetch_add(1, Ordering::SeqCst);
    ScreencapGate::Pass(ScreencapPass(Arc::clone(&slot.screencaps_in_flight)))
}

/// post_screencap_impl: the gate, or the refusal (the caller serves the cached image).
pub fn screencap_for_post(state: &MaaState, instance_id: &str) -> Result<ScreencapGate, String> {
    match screencap_gate(state, instance_id, true) {
        ScreencapGate::Held => Err(SCREENCAP_HELD.to_string()),
        ScreencapGate::Unconfirmed => Err(TOUCH_UNCONFIRMED.to_string()),
        gate => Ok(gate),
    }
}

/// Whether this data directory's touch marker exists (a file-exists check; an unreadable one counts as there). No data
/// directory: no agent of this client ever ran, so none.
fn touch_marker_present(slot: &AndroidRunSlot) -> bool {
    slot.lock_dir().is_ok_and(|dir| super::android_input::touch_reserved(&dir))
}

/// One Adb screencap allowed to go out (screencap_gate); dropping it ends it.
pub struct ScreencapPass(Arc<AtomicUsize>);

impl Drop for ScreencapPass {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::SeqCst);
    }
}

#[cfg(test)]
pub(crate) fn screencap_held(state: &MaaState, instance_id: &str) -> bool {
    !screencap_gate(state, instance_id, true).allows()
}

/// The user stop's task states (stop_unfinished) on the instance (slot lock → instances lock).
fn stop_tasks_of(state: &MaaState, instance_id: &str) -> Vec<String> {
    match state.instances.lock() {
        Ok(mut instances) => instances.get_mut(instance_id).map(stop_unfinished).unwrap_or_default(),
        Err(e) => {
            warn!("[android_run] instances lock poisoned while stopping: {}", e);
            Vec::new()
        }
    }
}

/// Stop: handled here (Some) when the slot is busy for this instance, else None (the caller goes on as upstream).
/// Starting → cancelled (the start finishes itself); Running → a user stop: the unfinished tasks are left idle and
/// the run finishes (failed only if a touch stays unconfirmed); Finishing → nothing more. Repeating it has no further
/// effect.
pub fn stop_if_busy(state: &MaaState, instance_id: &str) -> Option<Result<(), String>> {
    let slot = &state.android_run;
    let job = {
        let mut inner = lock(&slot.inner);
        slot.busy_for(&mut inner, instance_id)?;
        match &mut inner.phase {
            Phase::Starting { cancelled, .. } => {
                info!("[android_run] stop while starting on {}: the start is cancelled", instance_id);
                *cancelled = true;
                None
            }
            Phase::Running { token, .. } => {
                let token = *token;
                info!("[android_run] stop on {}: finishing the run", instance_id);
                // First, before Stop returns and before any statistics I/O: begin_finishing publishes stop.request,
                // after which the agent sends no new touch.
                let mut job = begin_finishing(slot, &mut inner, token, "task-stopped", true);
                job.stopped = stop_tasks_of(state, instance_id);
                Some(job)
            }
            Phase::Finishing { .. } | Phase::Idle => None,
        }
    };
    if let Some(job) = job {
        // The agent is never killed here: begin_finishing wrote the stop request and the stop pipe line; a touch in
        // progress is finished and confirmed by the agent before the worker stops the tasker (FinishJob::run).
        job.spawn();
    }
    Some(Ok(()))
}

/// "Running" in the instance state: the slot is starting or running for this instance (finishing is not running; a
/// start is refused then with its reason).
pub fn reports_running(state: &MaaState, instance_id: &str) -> bool {
    running_instance(state).as_deref() == Some(instance_id)
}

/// The instance the slot is starting or running for (the state snapshot reads it before the instances lock).
pub fn running_instance(state: &MaaState) -> Option<String> {
    match &lock(&state.android_run.inner).phase {
        Phase::Starting { instance_id, .. } | Phase::Running { instance_id, .. } => Some(instance_id.clone()),
        Phase::Idle | Phase::Finishing { .. } => None,
    }
}

/// maa_get_task_status: while the slot is busy for this instance it answers from the run's task states (the run's
/// Tasker is not on the instance); None otherwise (the caller goes on as upstream). Unknown ids are Failed, as
/// upstream answers an invalid id.
pub fn task_status(state: &MaaState, instance_id: &str, task_id: i64) -> Option<TaskStatus> {
    let slot = &state.android_run;
    let mut inner = lock(&slot.inner);
    let busy = slot.busy_for(&mut inner, instance_id).is_some();
    // After the run: the last batch's ids keep their answer until the next batch replaces it.
    let last = inner.last_batch.as_ref().is_some_and(|(owner, ids)| owner == instance_id && ids.contains(&task_id));
    if !busy && !last {
        return None;
    }
    let instances = state.instances.lock().ok()?;
    let run = &instances.get(instance_id)?.task_run_state;
    let status = run.mappings.get(&task_id).and_then(|selected| run.statuses.get(selected));
    if !busy && status.is_none() {
        return None;
    }
    Some(match status.map(String::as_str) {
        // Left idle by a user stop (stop_unfinished): cancelled, not failed.
        Some("idle") => TaskStatus::Cancelled,
        Some("pending") => TaskStatus::Pending,
        Some("running") => TaskStatus::Running,
        Some("succeeded") => TaskStatus::Succeeded,
        _ => TaskStatus::Failed,
    })
}

/// connect_controller_impl's entry: refused while the slot is busy for this instance (reconnect, controller change);
/// otherwise one connection in progress is counted (an Android start is refused meanwhile), and an Adb controller's
/// input and screencap are pinned to the controller definition's (Maatouch, RawWithGzip). Other configurations pass
/// unchanged.
pub fn enter_connect(
    state: &MaaState,
    instance_id: &str,
    config: ControllerConfig,
) -> Result<(ControllerConfig, ConnectGuard), String> {
    // Neither bound to Adb nor connecting to Adb: the slot is not involved (never counted, never locked).
    if !involves_slot(state, instance_id, Some(&config)) {
        return Ok((config, ConnectGuard { inner: None, instance_id: instance_id.to_string() }));
    }
    let slot = &state.android_run;
    // A connection to Adb while this data directory's touch marker exists would send ADB commands to an emulator that
    // may still hold a contact (P5 narrow review 2, item 1): refused before any post_connection.
    if matches!(config, ControllerConfig::Adb { .. }) && touch_marker_present(slot) {
        return Err(CONNECT_UNCONFIRMED.to_string());
    }
    let mut inner = lock(&slot.inner);
    if let Some((phase, own)) = slot.blocks(state, &mut inner, instance_id, Some(&config)) {
        return Err(busy_refusal_for(Op::Connect, matches!(phase, Phase::Finishing { .. }), own));
    }
    *inner.connecting.entry(instance_id.to_string()).or_insert(0) += 1;
    let guard = ConnectGuard { inner: Some(Arc::clone(&slot.inner)), instance_id: instance_id.to_string() };
    Ok((pin_adb_methods(config), guard))
}

/// One connection in progress that involves Adb; uncounted when the connection returns (or is dropped).
pub struct ConnectGuard {
    inner: Option<Arc<Mutex<SlotInner>>>,
    instance_id: String,
}

impl Drop for ConnectGuard {
    fn drop(&mut self) {
        let Some(inner) = &self.inner else { return };
        let mut inner = lock(inner);
        if let Some(count) = inner.connecting.get_mut(&self.instance_id) {
            *count -= 1;
            if *count == 0 {
                inner.connecting.remove(&self.instance_id);
            }
        }
    }
}

/// The Android controller's only input and screencap (build/android/interface-overlay.json nikki_android).
pub const PINNED_INPUT: AdbInputMethod = AdbInputMethod::MAATOUCH;
pub const PINNED_SCREENCAP: AdbScreencapMethod = AdbScreencapMethod::RAW_WITH_GZIP;

pub fn pin_adb_methods(config: ControllerConfig) -> ControllerConfig {
    match config {
        ControllerConfig::Adb { adb_path, address, config, display_short_side, .. } => ControllerConfig::Adb {
            adb_path,
            address,
            screencap_methods: PINNED_SCREENCAP.bits().to_string(),
            input_methods: PINNED_INPUT.bits().to_string(),
            config,
            display_short_side,
        },
        other => other,
    }
}

// ============================================================================
// Start
// ============================================================================

/// The checks that need no state: a whole, non-empty batch of public Android entries, each from the task list with
/// a unique entry id (the run ends by entry ids), submitted for the nikki_android Adb controller (PI_CONTROLLER).
/// The agent configuration and cwd of the request are not looked at: the slot launches its own agent and posts every
/// task with its Android options only (android_override).
pub(crate) fn batch_refusal(
    tasks: &[TaskConfig],
    pi_envs: Option<&HashMap<String, String>>,
    reset_state: bool,
) -> Option<String> {
    if !reset_state {
        return Some(APPEND_REFUSED.to_string());
    }
    if tasks.is_empty() {
        return Some(EMPTY_BATCH.to_string());
    }
    if let Some(task) = tasks.iter().find(|task| !PUBLIC_ENTRIES.contains(&task.entry.as_str())) {
        return Some(entry_refused(&task.entry));
    }
    let mut seen = HashSet::new();
    for task in tasks {
        match task.selected_task_id.as_deref() {
            None | Some("") => return Some(NOT_FROM_TASK_LIST.to_string()),
            Some(id) if !seen.insert(id) => return Some(DUPLICATE_ENTRIES.to_string()),
            Some(_) => {}
        }
    }
    if !submitted_for_android(pi_envs) {
        return Some(WRONG_CONTROLLER.to_string());
    }
    None
}

/// PI_CONTROLLER is a JSON object naming the nikki_android controller of type Adb.
fn submitted_for_android(pi_envs: Option<&HashMap<String, String>>) -> bool {
    let Some(raw) = pi_envs.and_then(|envs| envs.get("PI_CONTROLLER")) else {
        return false;
    };
    let Ok(serde_json::Value::Object(controller)) = serde_json::from_str::<serde_json::Value>(raw) else {
        return false;
    };
    controller.get("name").and_then(|v| v.as_str()) == Some(CONTROLLER_NAME)
        && controller.get("type").and_then(|v| v.as_str()) == Some(CONTROLLER_TYPE)
}

/// How the slot launches the agent: from the install directory, whatever the request said.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct AgentLaunch {
    pub exec: PathBuf,
    pub args: Vec<String>,
    pub cwd: PathBuf,
}

pub(crate) fn agent_launch(install_dir: &Path) -> AgentLaunch {
    AgentLaunch {
        exec: super::maa_agent::resolve_child_exec_path(AGENT_EXEC, &install_dir.to_string_lossy()),
        args: vec![AGENT_SCRIPT.to_string()],
        cwd: install_dir.to_path_buf(),
    }
}

/// What the slot posts for one task: the request's override reduced to the entry's Android options (OPTION_NODES),
/// each only as `{"enabled": true|false}` (a node given twice: the later one, as the client's override array merges),
/// and whether anything else was dropped. The posted override is PIPELINE_OVERRIDE when no Android option is kept. A
/// value of any other shape (another field, a non-boolean, a nested object) is dropped, so an option can never be
/// set to anything but on or off and no other node can ever be changed.
pub(crate) fn android_override(entry: &str, pipeline_override: &str) -> (String, bool) {
    let text = pipeline_override.trim();
    let parts: Vec<serde_json::Map<String, serde_json::Value>> = match serde_json::from_str::<serde_json::Value>(text) {
        Ok(serde_json::Value::Null) => Vec::new(),
        Ok(serde_json::Value::Object(map)) => vec![map],
        Ok(serde_json::Value::Array(items)) => {
            let mut parts = Vec::new();
            for item in items {
                match item {
                    serde_json::Value::Object(map) => parts.push(map),
                    _ => return (PIPELINE_OVERRIDE.to_string(), true),
                }
            }
            parts
        }
        _ => return (PIPELINE_OVERRIDE.to_string(), !text.is_empty()),
    };
    let mut kept = serde_json::Map::new();
    let mut dropped = false;
    for (node, value) in parts.into_iter().flatten() {
        let allowed = OPTION_NODES.iter().any(|(e, n)| *e == entry && *n == node);
        let flag = value.as_object().filter(|fields| fields.len() == 1).and_then(|fields| fields.get("enabled"));
        match (allowed, flag) {
            (true, Some(serde_json::Value::Bool(on))) => {
                kept.insert(node, serde_json::json!({ "enabled": *on }));
            }
            _ => dropped = true,
        }
    }
    let posted = if kept.is_empty() {
        PIPELINE_OVERRIDE.to_string()
    } else {
        serde_json::Value::Object(kept).to_string()
    };
    (posted, dropped)
}

/// A notice when the request carried more than the entry's Android options: the rest is not applied on Android.
fn override_notice(entry: &str, pipeline_override: &str) -> Option<String> {
    let (_, dropped) = android_override(entry, pipeline_override);
    dropped.then(|| format!("安卓模拟器上只应用安卓任务自己的选项，{} 的其他设置按默认运行。", entry))
}

/// start_tasks_impl diverts an Adb instance's start here. The claim is taken synchronously, before any wait, so a stop
/// from this moment lands on this run; the rest runs in its own task, so a dropped caller future (e.g. a closed HTTP
/// connection) never leaves the slot half-way.
#[allow(clippy::too_many_arguments)]
pub async fn start(
    app: tauri::AppHandle,
    maa_state: &Arc<MaaState>,
    instance_id: String,
    generation: u64,
    tasks: Vec<TaskConfig>,
    tcp_compat_mode: bool,
    pi_envs: Option<HashMap<String, String>>,
    reset_state: bool,
) -> Result<Vec<i64>, String> {
    let claimed = match batch_refusal(&tasks, pi_envs.as_ref(), reset_state) {
        Some(reason) => Err(reason),
        None => claim_at(maa_state, &instance_id, Some(generation)),
    };
    let app_for_output = app.clone();
    let result = match claimed {
        Err(reason) => Err(reason),
        Ok(claim) => tauri::async_runtime::spawn(async move {
            start_owned(app, claim, tasks, tcp_compat_mode, pi_envs.unwrap_or_default()).await
        })
        .await
        .map_err(|e| e.to_string())
        .and_then(|result| result),
    };
    if let Err(reason) = &result {
        if reason != CANCELLED {
            emit_message(&app_for_output, &instance_id, reason);
        }
    }
    result
}

/// The fresh resource of one run: `resource` then `resource_android` from the install directory, both loaded.
fn load_run_resource(install_dir: &Path) -> Result<Resource, String> {
    let resource = Resource::new().map_err(|e| e.to_string())?;
    for layer in RESOURCE_LAYERS {
        let path = install_dir.join(layer);
        let job = resource.post_bundle(&path.to_string_lossy()).map_err(|e| e.to_string())?;
        if !job.wait().succeeded() {
            return Err(format!("安卓任务的资源 {} 没能加载，这一轮没有开始。", layer));
        }
    }
    Ok(resource)
}

async fn start_owned(
    app: tauri::AppHandle,
    claim: StartClaim,
    tasks: Vec<TaskConfig>,
    tcp_compat_mode: bool,
    pi_envs: HashMap<String, String>,
) -> Result<Vec<i64>, String> {
    let state = Arc::clone(&claim.state);
    let instance_id = claim.instance_id.clone();
    let token = claim.token;
    info!("[android_run] start on {} (token {})", instance_id, token);

    let (controller, controller_raw) = {
        let instances = state.instances.lock().map_err(|e| e.to_string())?;
        let instance = instances.get(&instance_id).ok_or("Instance not found")?;
        (state.android_run.connection_check)(instance)?;
        let controller = instance.controller.clone().ok_or(NOT_CONNECTED)?;
        let raw = controller.raw() as usize;
        (controller, raw)
    };
    let install_dir = state.android_run.install_dir()?;
    let data_dir = state.android_run.data_dir()?;
    // Frames the framework saved for Android entries of earlier runs that ended without the cleanup (any age).
    framework_frames::sweep(&data_dir, None);

    let resource = {
        let install_dir = install_dir.clone();
        tauri::async_runtime::spawn_blocking(move || load_run_resource(&install_dir))
            .await
            .map_err(|e| e.to_string())??
    };
    if claim.cancelled() {
        return Err(CANCELLED.to_string());
    }

    let events: Arc<dyn RunEvents> = Arc::new(AppEvents(app.clone()));
    let tasker = Tasker::new().map_err(|e| e.to_string())?;
    {
        let sink_state = Arc::clone(&state);
        let sink_app = app.clone();
        let sink_id = instance_id.clone();
        tasker
            .add_sink(move |msg, detail| {
                let forward = !cancelled_task_end(&sink_state, token, msg, detail);
                on_tasker_event(&sink_state, &sink_app, &sink_id, token, msg, detail);
                if forward {
                    super::utils::emit_callback_event(&sink_app, msg, detail);
                }
            })
            .map_err(|e| e.to_string())?;
        let ctx_app = app.clone();
        tasker
            .add_context_sink(move |msg, detail| super::utils::emit_callback_event(&ctx_app, msg, detail))
            .map_err(|e| e.to_string())?;
    }
    tasker.bind(&resource, &controller).map_err(|e| e.to_string())?;
    if !tasker.inited() {
        return Err("Tasker not properly initialized".to_string());
    }

    // A stop that came before the agent: it is never started.
    if claim.cancelled() {
        return Err(CANCELLED.to_string());
    }
    let launch = agent_launch(&install_dir);
    let (client, child) = {
        let (resource, controller, tasker) = (resource.clone(), controller.clone(), tasker.clone());
        let state = Arc::clone(&state);
        tauri::async_runtime::spawn_blocking(move || {
            let (client, mut child) = spawn_agent(&launch, &data_dir, tcp_compat_mode, &resource, &pi_envs)
                .map_err(|e| format!("Agent start failed: {}", e))?;
            let handshake = state.android_run.timing.handshake;
            let connect = move || -> Result<AgentClient, String> {
                // Bounded handshake; then upstream's long action timeout (a custom action call can last a whole task).
                let bound = i64::try_from(handshake.as_millis()).unwrap_or(i64::MAX);
                client.set_timeout(bound).map_err(|e| e.to_string())?;
                client.connect().map_err(|e| e.to_string())?;
                if let Err(e) = client.set_timeout(-1) {
                    warn!("[android_run] failed to restore the agent timeout: {}", e);
                }
                let mut client = client;
                client.register_sinks(resource, controller, tasker).map_err(|e| e.to_string())?;
                Ok(client)
            };
            connect_agent(&state, token, &mut child, connect).map(|client| (client, child))
        })
        .await
        .map_err(|e| e.to_string())??
    };

    let handles = RunHandles { tasker: Some(Box::new(tasker.clone())), client: Some(client), child: Some(child), events };
    for notice in tasks.iter().filter_map(|task| override_notice(&task.entry, &task.pipeline_override)) {
        emit_message(&app, &instance_id, &notice);
    }

    let (result, job) = claim.commit(handles, |instance| {
        // The connection cannot have changed (connections are refused while the slot is busy); checked once more.
        if instance.controller.as_ref().map(|c| c.raw() as usize) != Some(controller_raw)
            || !matches!(instance.controller_config, Some(ControllerConfig::Adb { .. }))
        {
            return Err(CONNECTION_CHANGED.to_string());
        }
        Ok(post_tasks(instance, &tasker, &tasks))
    });
    // The slot holds the run's Tasker from here: this handle goes before the finishing worker can start, so the
    // worker's drop is the last one before it deletes the framework's frames of the run (framework_frames).
    drop(tasker);
    if let Some(job) = job {
        job.spawn();
    }
    if result.is_ok() {
        spawn_run_watch(Arc::clone(&state), token);
        super::utils::emit_state_changed(&app, &instance_id, "task-started");
    }
    // The run's resource stays alive with the Tasker bound to it (the slot holds the Tasker); this handle can go.
    drop(resource);
    result
}

/// Posts the tasks inside the slot and instance locks and sets up the instance's task states the way the shared
/// flow's first batch does. Returns the posted tasks (id, name).
fn post_tasks(instance: &mut InstanceRuntime, tasker: &Tasker, tasks: &[TaskConfig]) -> Vec<(i64, String)> {
    instance.task_ids.clear();
    let run_state = &mut instance.task_run_state;
    run_state.statuses.clear();
    run_state.mappings.clear();
    run_state.pending_task_ids.clear();
    run_state.current_task_index = 0;
    let mut posted = Vec::new();
    for task in tasks {
        let Some(selected_id) = task.selected_task_id.clone() else { continue };
        let (pipeline_override, _dropped) = android_override(&task.entry, &task.pipeline_override);
        match tasker.post_task(&task.entry, &pipeline_override) {
            // An invalid id (0: the framework refused the post, e.g. the emulator went away) counts as not posted.
            Ok(job) if job.id <= 0 => {
                warn!("[android_run] posting {} returned the invalid task id {}", task.entry, job.id);
                run_state.statuses.insert(selected_id, "failed".to_string());
            }
            Ok(job) => {
                info!("[android_run] posted {} as task {}", task.entry, job.id);
                run_state.pending_task_ids.push(job.id);
                run_state.mappings.insert(job.id, selected_id.clone());
                run_state.statuses.insert(selected_id, "pending".to_string());
                posted.push((job.id, task.task_name.clone().unwrap_or_else(|| task.entry.clone())));
            }
            Err(e) => {
                warn!("[android_run] failed to post {}: {}", task.entry, e);
                run_state.statuses.insert(selected_id, "failed".to_string());
            }
        }
    }
    if posted.is_empty() {
        run_state.overall_status = Some("Failed".to_string());
        instance.task_ids.clear();
    } else {
        run_state.overall_status = Some("Running".to_string());
        instance.task_ids = posted.iter().map(|(id, _)| *id).collect();
    }
    posted
}

/// Starts the agent child, like upstream's start_single_agent (maa_agent.rs) up to the handshake, except where its
/// output goes: `<data>/logs/android/agent/agent-<pid>.log` only. Not upstream's `debug/mxu-agent-*.log`, not the
/// client log through `info!`/`warn!` (`debug/mxu-tauri.log`), not the UI or the WebSocket: the desktop diagnostic
/// collector walks `debug/`, and an Android agent's output can hold game text the agent did not print itself (the
/// framework's own console lines). What the user sees of a run comes through the Tasker's focus callbacks, which the
/// agent redacts. The child's stdin is the slot's stop pipe (agent_main.py STOP_PIPE_ENV). Returns the client (not
/// yet connected) and the child; connect_agent does the handshake.
fn spawn_agent(
    launch: &AgentLaunch,
    data_dir: &Path,
    tcp_compat_mode: bool,
    resource: &Resource,
    pi_envs: &HashMap<String, String>,
) -> Result<(AgentClient, Child), String> {
    let mut client = if tcp_compat_mode {
        AgentClient::create_tcp(0).or_else(|e| {
            warn!("[android_run] TCP compat mode requested but failed: {}, falling back to IPC", e);
            AgentClient::new(None)
        })
    } else {
        AgentClient::new(None)
    }
    .map_err(|e| e.to_string())?;
    client.bind(resource.clone()).map_err(|e| e.to_string())?;
    let socket_id = client.identifier().ok_or("Failed to get the agent identifier")?;

    let mut args = launch.args.clone();
    args.push(socket_id);
    let mut cmd = Command::new(&launch.exec);
    cmd.args(&args)
        .current_dir(&launch.cwd)
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTHONUTF8", "1")
        .env("OMP_NUM_THREADS", "2")
        .env("OMP_WAIT_POLICY", "PASSIVE")
        .env("OPENBLAS_NUM_THREADS", "2")
        .env("MKL_NUM_THREADS", "2")
        .env("NUMEXPR_NUM_THREADS", "2")
        .env("MAANIKKI_DATA_DIR", data_dir)
        .env("MAANIKKI_CONFIG_DIR", data_dir.join("config"))
        .env(STOP_PIPE_ENV, STOP_PIPE_STDIN)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    // PI v2.5.0, as upstream: only PI_* keys are injected; never one the slot sets itself.
    for (key, value) in request_pi_envs(pi_envs) {
        cmd.env(key, value);
    }
    if let Some(overlay_dir) = super::data_update::active_slot_dir() {
        cmd.env("PI_MAANIKKI_DATA_OVERLAY", overlay_dir);
    }
    if let Some(guard_channel) = crate::mouse_guard::ensure_server_channel() {
        cmd.env("MAANIKKI_MOUSE_GUARD_CHANNEL", guard_channel);
    }
    let mut child = cmd.spawn().map_err(|e| format!("Failed to spawn the agent: {} (path: {:?})", e, launch.exec))?;

    let log_path = Arc::new(super::android_input::agent_log_dir(data_dir).join(format!("agent-{}.log", child.id())));
    let log_file: Arc<Mutex<Option<std::fs::File>>> = Arc::new(Mutex::new(None));
    // The launch itself (executable, arguments with the socket identifier, directory) is logged with the agent's own
    // output, never through info! into the client log under debug/ (P5 review round 3, finding 8).
    info!("[android_run] agent started (pid {})", child.id());
    append_agent_log(
        &log_path,
        &log_file,
        "launch",
        &format!("{:?} {:?} in {}", launch.exec, args, launch.cwd.display()),
    );
    if let Some(stdout) = child.stdout.take() {
        spawn_output_reader(stdout, "stdout", Arc::clone(&log_path), Arc::clone(&log_file));
    }
    if let Some(stderr) = child.stderr.take() {
        spawn_output_reader(stderr, "stderr", Arc::clone(&log_path), Arc::clone(&log_file));
    }
    Ok((client, child))
}

/// The request's PI_* environment the agent gets: PI_* keys only (as upstream), without the slot's own keys.
pub(crate) fn request_pi_envs(pi_envs: &HashMap<String, String>) -> Vec<(&String, &String)> {
    let mut envs: Vec<_> = pi_envs
        .iter()
        .filter(|(key, _)| key.starts_with("PI_") && !RESERVED_PI_KEYS.contains(&key.as_str()))
        .collect();
    envs.sort();
    envs
}

/// The handshake of a start's agent, bounded (Timing::handshake) and watched: `connect` runs on its own thread
/// (MaaFramework's connect cannot be interrupted), while this waits for it, for the child to exit, for a Stop (or
/// Quit) of this start, or for the bound. Anything but a connection ends the start with the child killed and reaped
/// (it never connected, so it never touched the device); the caller's claim then gives the slot, the device lock and
/// the App Nap guard back. An abandoned connect thread ends within the bound and drops its client.
pub(crate) fn connect_agent<T: Send + 'static>(
    state: &MaaState,
    token: u64,
    child: &mut Child,
    connect: impl FnOnce() -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    let timing = state.android_run.timing;
    let (sender, receiver) = std::sync::mpsc::channel();
    let spawned = std::thread::Builder::new().name("android-agent-handshake".into()).spawn(move || {
        let _ = sender.send(connect());
    });
    let outcome = match spawned {
        Err(e) => Err(format!("安卓 agent 未能启动：无法开始握手（{}）。", e)),
        Ok(_) => {
            let deadline = Instant::now() + timing.handshake;
            loop {
                match receiver.recv_timeout(timing.poll) {
                    Ok(Ok(connected)) => break Ok(connected),
                    Ok(Err(e)) => break Err(format!("安卓 agent 未能启动：{}，详情见 logs/android/agent/。", e)),
                    Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                        break Err("安卓 agent 未能启动：握手意外中断，详情见 logs/android/agent/。".to_string())
                    }
                    Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
                }
                if start_cancelled(state, token) {
                    break Err(CANCELLED.to_string());
                }
                match child.try_wait() {
                    Ok(Some(status)) => {
                        break Err(format!(
                            "安卓 agent 未能启动：进程在连上之前退出了（{}），详情见 logs/android/agent/。",
                            status
                        ))
                    }
                    Ok(None) => {}
                    Err(e) => break Err(format!("安卓 agent 未能启动：无法查看 agent 进程（{}）。", e)),
                }
                if Instant::now() >= deadline {
                    break Err(format!(
                        "安卓 agent 未能启动：{} 秒内没有连上，详情见 logs/android/agent/。",
                        timing.handshake.as_secs()
                    ));
                }
            }
        }
    };
    if outcome.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    outcome
}

/// Appends one line to the agent's log file (created with its directory on the first line).
fn append_agent_log(path: &Path, file: &Mutex<Option<std::fs::File>>, stream: &str, line: &str) {
    let Ok(mut guard) = file.lock() else { return };
    if guard.is_none() {
        if let Some(dir) = path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        *guard = std::fs::OpenOptions::new().create(true).append(true).open(path).ok();
    }
    if let Some(file) = guard.as_mut() {
        let timestamp = chrono::Local::now().format("%Y-%m-%d %H:%M:%S");
        let _ = writeln!(file, "{} [{}] {}", timestamp, stream, line.trim_end());
    }
}

/// Copies one output stream of the agent into its log file (created on the first line), and nowhere else.
fn spawn_output_reader(
    stream: impl std::io::Read + Send + 'static,
    name: &'static str,
    path: Arc<PathBuf>,
    file: Arc<Mutex<Option<std::fs::File>>>,
) {
    std::thread::spawn(move || {
        let mut reader = BufReader::new(stream);
        let mut buffer = Vec::new();
        loop {
            buffer.clear();
            match reader.read_until(b'\n', &mut buffer) {
                Ok(0) | Err(_) => break,
                Ok(_) => append_agent_log(&path, &file, name, &String::from_utf8_lossy(&buffer)),
            }
        }
    });
}

/// The claim: only while the slot is Idle, the client is not quitting, the instance has no connection in progress, its
/// bound controller is a connected Adb one that does not wait for a reconnect, no task group runs on any instance,
/// owner.lock can be taken right now (and is released at once), and the host-unique device lock can be taken (it is
/// kept until the slot is Idle again). Then a stale stop request is removed (no agent of this data directory runs:
/// the slot is idle and the lock free). Synchronous; the start calls it before any wait.
#[cfg(test)]
fn claim(state: &Arc<MaaState>, instance_id: &str) -> Result<StartClaim, String> {
    claim_at(state, instance_id, None)
}

/// `generation`: the instance's start generation when start_tasks_impl selected this start (divert); a different one
/// now means a Stop came in between, and the start is refused as cancelled.
fn claim_at(state: &Arc<MaaState>, instance_id: &str, generation: Option<u64>) -> Result<StartClaim, String> {
    let slot = &state.android_run;
    let claim = {
        let mut inner = lock(&slot.inner);
        if inner.closed {
            return Err(QUITTING.to_string());
        }
        if (slot.telemetry_active)() {
            return Err(TELEMETRY_ACTIVE.to_string());
        }
        // A touch was never confirmed lifted: a new run's first frame (focus reads, screencaps) would already reach the
        // emulator before its agent sees the marker (P5 narrow review 2, item 2). Refused before anything is taken.
        if touch_marker_present(slot) {
            return Err(START_UNCONFIRMED.to_string());
        }
        slot.heal(&mut inner);
        match &inner.phase {
            Phase::Idle => {}
            phase if phase.instance_id() != Some(instance_id) => return Err(BUSY_OTHER_INSTANCE.to_string()),
            Phase::Finishing { .. } => return Err(STILL_FINISHING.to_string()),
            _ => return Err(ALREADY_RUNNING.to_string()),
        }
        if inner.connecting.get(instance_id).is_some_and(|count| *count > 0) {
            return Err(STILL_CONNECTING.to_string());
        }
        // Slot lock → instances lock: a connection stays counted until it published its controller (enter_connect),
        // so this sees the connection the run will use.
        {
            let instances = state.instances.lock().map_err(|e| e.to_string())?;
            let instance = instances.get(instance_id).ok_or("Instance not found")?;
            if generation.is_some_and(|selected| selected != instance.start_generation) {
                info!("[android_run] the start on {} was stopped before its claim", instance_id);
                return Err(CANCELLED.to_string());
            }
            (slot.connection_check)(instance)?;
            // Upstream's rule, which the diverted start skips: one task group at a time, whichever instance runs it.
            if instances.values().any(|other| other.tasker.as_ref().is_some_and(|t| t.running())) {
                return Err(OTHER_GROUP_RUNNING.to_string());
            }
        }
        let dir = slot.lock_dir()?;
        match super::android_input::owner_lock_free(&dir) {
            Ok(true) => {}
            Ok(false) => return Err(OWNER_LOCK_BUSY.to_string()),
            Err(e) => return Err(format!("无法检查安卓模拟器的输入锁：{}", e)),
        }
        let device_lock = match super::android_input::take_device_lock(&slot.device_lock_path) {
            Ok(Some(file)) => file,
            Ok(None) => return Err(DEVICE_BUSY.to_string()),
            Err(e) => return Err(format!("无法独占安卓模拟器：{}", e)),
        };
        super::android_input::clear_stop_request(&dir)?;
        inner.device_lock = Some(device_lock);
        // From here to the run's retirement the process is not napped (activity.rs): the swipes' 10 ms steps run in it.
        inner.activity = Some((slot.begin_activity)());
        inner.next_token += 1;
        let token = inner.next_token;
        inner.run_started = Some((token, SystemTime::now()));
        // Starting from here: every Adb dispatch hook (screencap passes included) refuses this and every other Adb
        // instance, a Stop cancels this start, and another start is refused.
        inner.phase = Phase::Starting { token, instance_id: instance_id.to_string(), cancelled: false };
        StartClaim { state: Arc::clone(state), instance_id: instance_id.to_string(), token }
    };
    // An Adb screencap that passed its check before Starting is posted before the run goes on (screencap_gate). Waited
    // for without the slot lock (P5 review round 3, finding 7): native Mac and Win32 status and Stop never wait here.
    // Dropping the claim on refusal returns the slot to Idle and releases the device lock and the App Nap guard.
    let deadline = Instant::now() + slot.timing.screencap_drain;
    while slot.screencaps_in_flight.load(Ordering::SeqCst) > 0 {
        if Instant::now() >= deadline {
            return Err(SCREENCAP_IN_FLIGHT.to_string());
        }
        std::thread::sleep(Duration::from_millis(1));
    }
    if claim.cancelled() {
        return Err(CANCELLED.to_string());
    }
    Ok(claim)
}

/// The production connection check: the bound controller is Adb, does not wait for a reconnect after a stop (no
/// automatic reconnect: the user reconnects), and its handle is connected.
pub(crate) fn connected_adb(instance: &InstanceRuntime) -> Result<(), String> {
    if !matches!(instance.controller_config, Some(ControllerConfig::Adb { .. })) {
        return Err(NOT_CONNECTED.to_string());
    }
    if instance.controller_stopped {
        return Err(CONTROLLER_STOPPED.to_string());
    }
    if !instance.controller.as_ref().is_some_and(|c| c.connected()) {
        return Err(NOT_CONNECTED.to_string());
    }
    Ok(())
}

/// A start's claim of the slot. Dropped while the slot is still this start's Starting (the start failed or was
/// cancelled before its agent, so there is no child to finish): back to Idle. Never dropped holding the slot lock.
struct StartClaim {
    state: Arc<MaaState>,
    instance_id: String,
    token: u64,
}

/// Whether the start holding `token` was stopped (or the client is quitting): its Starting phase is cancelled, or
/// the slot is no longer this start's.
fn start_cancelled(state: &MaaState, token: u64) -> bool {
    let inner = lock(&state.android_run.inner);
    inner.closed
        || !matches!(&inner.phase, Phase::Starting { token: current, cancelled: false, .. } if *current == token)
}

impl StartClaim {
    fn cancelled(&self) -> bool {
        start_cancelled(&self.state, self.token)
    }

    /// The last step before posting: in the slot lock, this start must still own the slot and not be stopped; then
    /// `post` posts the tasks in the instance lock. Tasks posted → Running, the handles go to the slot. Cancelled,
    /// `post` failed or nothing posted → Finishing (the returned job is spawned by the caller outside the locks), Idle
    /// once the agent exited and owner.lock is free.
    fn commit(
        self,
        handles: RunHandles,
        post: impl FnOnce(&mut InstanceRuntime) -> Result<Vec<(i64, String)>, String>,
    ) -> (Result<Vec<i64>, String>, Option<FinishJob>) {
        let slot = &self.state.android_run;
        let mut inner = lock(&slot.inner);
        // A client that started quitting meanwhile (kill_on_exit) admits no commit either.
        let owned = !inner.closed
            && matches!(&inner.phase, Phase::Starting { token, cancelled: false, .. } if *token == self.token);
        if !owned {
            info!("[android_run] start on {} was cancelled before posting", self.instance_id);
            return (Err(CANCELLED.to_string()), Some(self.finish_with(&mut inner, handles, "task-stopped")));
        }
        let posted = match self.state.instances.lock() {
            Ok(mut instances) => match instances.get_mut(&self.instance_id) {
                Some(instance) => post(instance),
                None => Err("Instance not found".to_string()),
            },
            Err(e) => Err(e.to_string()),
        };
        match posted {
            Ok(posted) if !posted.is_empty() => {
                let ids: Vec<i64> = posted.iter().map(|(id, _)| *id).collect();
                inner.phase = Phase::Running { token: self.token, instance_id: self.instance_id.clone() };
                inner.run = Some(handles);
                inner.progress =
                    RunProgress { posted: ids.clone(), names: posted.into_iter().collect(), ..RunProgress::default() };
                inner.last_batch = Some((self.instance_id.clone(), ids.iter().copied().collect()));
                inner.cancelled = None;
                (Ok(ids), None)
            }
            // Every post was refused (e.g. the emulator went away): an error, so the start is not reported as a success.
            Ok(_) => (Err(NOTHING_POSTED.to_string()), Some(self.finish_with(&mut inner, handles, "tasks-completed"))),
            Err(reason) => (Err(reason), Some(self.finish_with(&mut inner, handles, "task-stopped"))),
        }
    }

    fn finish_with(&self, inner: &mut SlotInner, handles: RunHandles, kind: &'static str) -> FinishJob {
        let slot = &self.state.android_run;
        if matches!(&inner.phase, Phase::Starting { token, .. } if *token == self.token) {
            inner.phase =
                Phase::Finishing { token: self.token, instance_id: self.instance_id.clone(), released: false };
        }
        // Nothing was posted, so nothing is unfinished; the worker publishes the stop request itself if the tasker
        // is running after all.
        FinishJob::new(slot, inner, self.token, self.instance_id.clone(), handles, kind, Vec::new(), None)
    }
}

impl Drop for StartClaim {
    fn drop(&mut self) {
        let mut inner = lock(&self.state.android_run.inner);
        if matches!(&inner.phase, Phase::Starting { token, .. } if *token == self.token) {
            inner.to_idle();
        }
    }
}

pub const AGENT_DIED: &str = "安卓 agent 意外退出";

/// Watches the agent child for the whole Running phase of run `token` (P5 review round 3, finding 4): an agent that
/// dies mid-run may leave the tasker waiting forever for a custom action's reply, with no terminal callback. When the
/// child has exited while the run is still Running under this token, the run is failed and finished as the run's own
/// end (not a user stop): the finishing worker disconnects the client so the pending call returns, keeps the touch
/// marker rule (an outstanding marker stays for the next recovery boundary), and frees the slot, the device lock and
/// the App Nap guard. Ends by itself once the run is no longer Running under this token.
pub(crate) fn spawn_run_watch(state: Arc<MaaState>, token: u64) {
    let spawned = std::thread::Builder::new().name(format!("android-run-watch-{}", token)).spawn(move || loop {
        std::thread::sleep(state.android_run.timing.poll);
        if !watch_run_once(&state, token) {
            return;
        }
    });
    if let Err(e) = spawned {
        warn!("[android_run] could not start the agent watch of run {}: {}", token, e);
    }
}

/// One look at run `token`'s agent: false when there is nothing more to watch (the run is not Running under this token,
/// or its agent died and the run is now finishing).
fn watch_run_once(state: &MaaState, token: u64) -> bool {
    let slot = &state.android_run;
    let (job, events, instance_id, status) = {
        let mut inner = lock(&slot.inner);
        let instance_id = match &inner.phase {
            Phase::Running { token: current, instance_id } if *current == token => instance_id.clone(),
            _ => return false,
        };
        let status = match inner.run.as_mut().and_then(|run| run.child.as_mut()).map(|child| child.try_wait()) {
            Some(Ok(Some(status))) => status.to_string(),
            Some(Err(e)) => format!("无法查看 agent 进程（{}）", e),
            Some(Ok(None)) | None => return true,
        };
        let events = inner.run.as_ref().map(|run| Arc::clone(&run.events));
        let job = begin_finishing(slot, &mut inner, token, "tasks-completed", false);
        if let Ok(mut instances) = state.instances.lock() {
            if let Some(instance) = instances.get_mut(&instance_id) {
                fail_unfinished(instance);
            }
        }
        (job, events, instance_id, status)
    };
    warn!("[android_run] run {}: the agent exited while running ({})", token, status);
    if let Some(events) = events {
        events.message(&instance_id, &format!("{}：{}，这一轮已结束。详情见 logs/android/agent/。", AGENT_DIED, status));
    }
    job.spawn();
    false
}

// ============================================================================
// Callbacks
// ============================================================================

/// What one Tasker callback did to the run.
#[derive(Debug, PartialEq, Eq)]
pub(crate) enum Applied {
    /// Not a task callback, another token's, or the run is no longer Running.
    Ignored,
    /// A task started: it is registered in the local task statistics only now (a task that never starts never is).
    Started { task_id: i64, name: String },
    Finished { task_id: i64, succeeded: bool, all_done: bool },
    /// The internal post_stop (MaaTaskerPostStop) ended: the rest fail, the run finishes.
    Aborted,
}

/// Whether a callback is the end (Tasker.Task.Succeeded/Failed) of a task this run's user stop cancelled: not
/// forwarded to the UI. Tasks that ended before the stop were never in the set, so their callbacks went out.
pub(crate) fn cancelled_task_end(state: &MaaState, token: u64, message: &str, details: &str) -> bool {
    if message != "Tasker.Task.Succeeded" && message != "Tasker.Task.Failed" {
        return false;
    }
    let Some(task_id) = serde_json::from_str::<serde_json::Value>(details)
        .ok()
        .and_then(|parsed| parsed.get("task_id").and_then(|id| id.as_i64()))
    else {
        return false;
    };
    let inner = lock(&state.android_run.inner);
    inner.cancelled.as_ref().is_some_and(|(owner, ids)| *owner == token && ids.contains(&task_id))
}

fn on_tasker_event(
    state: &Arc<MaaState>,
    app: &tauri::AppHandle,
    instance_id: &str,
    token: u64,
    message: &str,
    details: &str,
) {
    let (applied, job) = apply_task_event(state, token, message, details);
    match &applied {
        Applied::Ignored | Applied::Aborted => {}
        Applied::Started { task_id, name } => {
            super::task_stats::register_posted_task(instance_id, *task_id, name);
            super::task_stats::on_task_start(instance_id, *task_id);
        }
        Applied::Finished { task_id, succeeded, .. } => {
            super::task_stats::on_task_finished(app, instance_id, *task_id, *succeeded);
            let _ = app.emit("adventure-report-changed", ());
        }
    }
    if applied != Applied::Ignored {
        super::utils::emit_state_changed(app, instance_id, "task-progress");
    }
    // Finishing runs on its own thread: the Tasker's callback thread can neither wait for it to stop nor drop it.
    if let Some(job) = job {
        job.spawn();
    }
}

/// Updates the instance's task states from a callback (as handle_task_callback does for a first batch), for the
/// current run's token only. All tasks ended, or an internal post_stop → Finishing; returns the finishing job (the
/// caller spawns it outside the locks).
pub(crate) fn apply_task_event(
    state: &MaaState,
    token: u64,
    message: &str,
    details: &str,
) -> (Applied, Option<FinishJob>) {
    let is_started = message == "Tasker.Task.Starting";
    let is_succeeded = message == "Tasker.Task.Succeeded";
    let is_failed = message == "Tasker.Task.Failed";
    if !is_started && !is_succeeded && !is_failed {
        return (Applied::Ignored, None);
    }
    let Ok(parsed) = serde_json::from_str::<serde_json::Value>(details) else {
        return (Applied::Ignored, None);
    };
    let Some(task_id) = parsed.get("task_id").and_then(|id| id.as_i64()) else {
        return (Applied::Ignored, None);
    };
    let post_stop = parsed.get("entry").and_then(|e| e.as_str()) == Some("MaaTaskerPostStop");
    if post_stop && is_started {
        return (Applied::Ignored, None);
    }

    let slot = &state.android_run;
    let mut inner = lock(&slot.inner);
    let instance_id = match &inner.phase {
        Phase::Running { token: current, instance_id } if *current == token => instance_id.clone(),
        _ => return (Applied::Ignored, None),
    };
    let Ok(mut instances) = state.instances.lock() else {
        return (Applied::Ignored, None);
    };
    let Some(instance) = instances.get_mut(&instance_id) else {
        return (Applied::Ignored, None);
    };

    if post_stop {
        fail_unfinished(instance);
        drop(instances);
        let job = begin_finishing(slot, &mut inner, token, "tasks-completed", false);
        return (Applied::Aborted, Some(job));
    }

    let run_state = &mut instance.task_run_state;
    if !run_state.pending_task_ids.contains(&task_id) {
        return (Applied::Ignored, None);
    }
    if is_started {
        if inner.progress.finished.contains(&task_id) || !inner.progress.started.insert(task_id) {
            return (Applied::Ignored, None);
        }
        if let Some(idx) = run_state.pending_task_ids.iter().position(|&id| id == task_id) {
            run_state.current_task_index = idx;
        }
        if let Some(selected_id) = run_state.mappings.get(&task_id).cloned() {
            run_state.statuses.insert(selected_id, "running".to_string());
        }
        let name = inner.progress.names.get(&task_id).cloned().unwrap_or_default();
        return (Applied::Started { task_id, name }, None);
    }
    if !inner.progress.finished.insert(task_id) {
        return (Applied::Ignored, None);
    }
    if let Some(selected_id) = run_state.mappings.get(&task_id).cloned() {
        let status = if is_succeeded { "succeeded" } else { "failed" };
        run_state.statuses.insert(selected_id, status.to_string());
    }
    let all_done = run_state.pending_task_ids.iter().all(|id| {
        run_state
            .mappings
            .get(id)
            .and_then(|selected_id| run_state.statuses.get(selected_id))
            .is_some_and(|s| s == "succeeded" || s == "failed")
    });
    let mut job = None;
    if all_done {
        let failed = run_state.statuses.values().any(|s| s == "failed");
        run_state.overall_status = Some(if failed { "Failed" } else { "Succeeded" }.to_string());
        instance.task_ids.clear();
        drop(instances);
        job = Some(begin_finishing(slot, &mut inner, token, "tasks-completed", false));
    }
    (Applied::Finished { task_id, succeeded: is_succeeded, all_done }, job)
}

/// A user stop (Stop, Quit): the unfinished tasks are left idle and the run has no result (neither Succeeded nor
/// Failed: the frontend keeps its own view); not failed, unless the stop ends with a touch unconfirmed
/// (apply_unconfirmed). Returns the task-list entries it left idle.
fn stop_unfinished(instance: &mut InstanceRuntime) -> Vec<String> {
    let run_state = &mut instance.task_run_state;
    let mut stopped = Vec::new();
    for (selected, status) in run_state.statuses.iter_mut() {
        if status == "pending" || status == "running" {
            *status = "idle".to_string();
            stopped.push(selected.clone());
        }
    }
    stopped.sort();
    run_state.overall_status = None;
    instance.task_ids.clear();
    stopped
}

/// The tasks a user stop left idle fail after all, and so does the run: the stop ended with a touch unconfirmed.
pub(crate) fn apply_unconfirmed(state: &MaaState, instance_id: &str, stopped: &[String]) {
    let Ok(mut instances) = state.instances.lock() else { return };
    let Some(instance) = instances.get_mut(instance_id) else { return };
    let run_state = &mut instance.task_run_state;
    for selected in stopped {
        if let Some(status) = run_state.statuses.get_mut(selected) {
            if status == "idle" {
                *status = "failed".to_string();
            }
        }
    }
    run_state.overall_status = Some("Failed".to_string());
}

/// Unfinished tasks fail, and so does the run.
fn fail_unfinished(instance: &mut InstanceRuntime) {
    let run_state = &mut instance.task_run_state;
    for status in run_state.statuses.values_mut() {
        if status == "pending" || status == "running" {
            *status = "failed".to_string();
        }
    }
    run_state.overall_status = Some("Failed".to_string());
    instance.task_ids.clear();
}

// ============================================================================
// Finishing
// ============================================================================

/// Turns the running run into Finishing, takes its handles and publishes stop.request right away: before Stop returns
/// and before any statistics I/O; from then on the agent starts no new touch. The caller holds the slot lock and spawns
/// the returned job outside it.
fn begin_finishing(
    slot: &AndroidRunSlot,
    inner: &mut SlotInner,
    token: u64,
    kind: &'static str,
    user_stop: bool,
) -> FinishJob {
    let instance_id = inner.phase.instance_id().unwrap_or_default().to_string();
    inner.phase = Phase::Finishing { token, instance_id: instance_id.clone(), released: false };
    let handles = inner
        .run
        .take()
        .unwrap_or_else(|| RunHandles { tasker: None, client: None, child: None, events: Arc::new(NoEvents) });
    let request = publish_stop_request(&slot.lock_dir());
    if user_stop {
        let progress = &inner.progress;
        let cancelled = progress.posted.iter().copied().filter(|id| !progress.finished.contains(id)).collect();
        inner.cancelled = Some((token, cancelled));
    }
    let unfinished = inner.progress.take_unfinished();
    let mut job = FinishJob::new(slot, inner, token, instance_id, handles, kind, unfinished, Some(request));
    job.user_stop = user_stop;
    // The same stop through the agent's stdin, which needs no data directory: a request that could not be written
    // still reaches the running action (P5 review round 1, finding 1). Before Stop returns and before any
    // statistics I/O; a pipe write does not block on the agent.
    signal_agent_stop(&job.agent);
    job
}

/// Writes the stop line to the agent's stdin (the slot's stop pipe). False when there is no child, no pipe, or the
/// write failed (e.g. the agent is gone).
fn signal_agent_stop(agent: &Mutex<Option<Child>>) -> bool {
    let mut guard = lock_child(agent);
    let Some(stdin) = guard.as_mut().and_then(|child| child.stdin.as_mut()) else { return false };
    match stdin.write_all(format!("{}\n", STOP_LINE).as_bytes()).and_then(|()| stdin.flush()) {
        Ok(()) => true,
        Err(e) => {
            warn!("[android_run] could not write the stop line to the agent: {}", e);
            false
        }
    }
}

fn publish_stop_request(lock_dir: &Result<PathBuf, String>) -> Result<(), String> {
    let result = match lock_dir {
        Ok(dir) => super::android_input::write_stop_request(dir),
        Err(e) => Err(format!("cannot request the agent to stop: {}", e)),
    };
    if let Err(e) = &result {
        warn!("[android_run] {}", e);
    }
    result
}

pub const TOUCH_STILL_RESERVED: &str = "停止时安卓 agent 还有一次触摸没有确认完成：等它确认抬起（或这一步自己结束）之后再收尾，\
这期间不能再开始。一直等不到的话，请检查模拟器，然后重新启动 MaaNikki。";
pub const WAITING_FOR_THE_ACTION: &str = "停止请求写不进数据目录：已经经 agent 的停止管道通知它停止，等这一步自己结束之后再收尾，\
这期间不能再开始。";
pub const AGENT_ALIVE_WITH_MARKER: &str = "安卓任务已经结束，但 agent 没有退出，而触摸标记还在：为了不切断可能还没确认的触摸，\
没有结束 agent，这一轮停在收尾。请检查模拟器，然后重新启动 MaaNikki。";

/// How a finishing run reached the point where no touch can be cut.
#[derive(Debug, PartialEq, Eq)]
enum Settled {
    /// No touch is reserved (touch.json gone, or never there) while the tasker still runs: post_stop is safe.
    Released,
    /// The run's action returned (the tasker stopped): nothing of this agent is in flight, whatever the marker says.
    ActionReturned,
}

/// Waits until no touch can be cut: the reservation is gone (only when `may_release`: stop.request is on disk), or the
/// run's action returned. Never bounded and never
/// kills the agent: between a gesture's DOWN and its UP only the agent can finish it, and it was told to stop (stop
/// request, stop pipe). An agent that died cannot finish its action: the client is disconnected once (bounded) so
/// the call the tasker waits in returns. After `touch_wait` the user is told why the run is still finishing.
#[allow(clippy::too_many_arguments)]
fn wait_until_settled(
    lock_dir: &Result<PathBuf, String>,
    tasker: &dyn RunTasker,
    agent: &Mutex<Option<Child>>,
    client: Option<&AgentClient>,
    timing: Timing,
    events: &dyn RunEvents,
    instance_id: &str,
    token: u64,
    may_release: bool,
) -> Settled {
    let started = Instant::now();
    let (mut told, mut disconnected) = (false, false);
    loop {
        if !disconnected && child_exited(agent) {
            warn!("[android_run] run {}: the agent has exited; disconnecting so the task can end", token);
            if let Some(client) = client {
                disconnect_agent(client);
            }
            disconnected = true;
        }
        let reserved = touch_reserved_or_unknown(lock_dir);
        if may_release && !reserved {
            return Settled::Released;
        }
        if !tasker.running() {
            return Settled::ActionReturned;
        }
        if !told && started.elapsed() >= timing.touch_wait {
            warn!("[android_run] run {}: waiting for the agent (touch reserved: {})", token, reserved);
            events.message(instance_id, if reserved { TOUCH_STILL_RESERVED } else { WAITING_FOR_THE_ACTION });
            told = true;
        }
        std::thread::sleep(timing.touch_poll);
    }
}

/// Whether a touch is reserved (touch.json), counting an unreadable or unknown directory as reserved.
fn touch_reserved_or_unknown(lock_dir: &Result<PathBuf, String>) -> bool {
    match lock_dir {
        Ok(dir) => super::android_input::touch_reserved(dir),
        Err(_) => true,
    }
}

/// Whether the agent child has exited (or was already reaped).
fn child_exited(agent: &Mutex<Option<Child>>) -> bool {
    match lock_child(agent).as_mut() {
        None => true,
        Some(child) => !matches!(child.try_wait(), Ok(None)),
    }
}

struct NoEvents;

impl RunEvents for NoEvents {
    fn state_changed(&self, _: &str, _: &str) {}
    fn message(&self, _: &str, _: &str) {}
    fn retire(&self, _: &str, _: i64) {}
    fn unconfirmed(&self, _: &str, _: &[String]) {}
}

/// Finishing a run: stop the Tasker without cutting a touch, disconnect the agent, wait for its process to exit, wait
/// (bounded) until `owner.lock` is free, and only then return the slot to Idle. A lock that stays held leaves the slot
/// Finishing (later starts keep being refused, the safe outcome).
///
/// The stop (the handshake of android_input::write_stop_request, plus the agent's stop pipe, agent_main.py):
/// - stop.request is written and the stop line sent on the agent's stdin; the agent sends nothing new once it sees
///   either after reserving, and a gesture in progress lifts early and is confirmed by the agent itself.
/// - The worker then waits, unbounded, until no touch can be cut: touch.json is gone (then `post_stop`, which can no
///   longer clear a queued lift), or the run's action returned (the tasker stopped by itself). The agent is never
///   killed while a touch is reserved: only it can send the UP and confirm it. An agent that died is disconnected so
///   the task can end.
/// - The agent is killed after `child_exit` only when no touch is reserved; otherwise the slot stays Finishing and
///   says why (a restart's recovery boundary handles the marker).
pub(crate) struct FinishJob {
    slot: Arc<Mutex<SlotInner>>,
    lock_dir: Result<PathBuf, String>,
    /// The data directory and this run's claim time: the framework's frames of Android entries saved since are
    /// deleted once the run's handles are gone (framework_frames).
    data_dir: Result<PathBuf, String>,
    started: Option<SystemTime>,
    timing: Timing,
    token: u64,
    instance_id: String,
    tasker: Option<Box<dyn RunTasker>>,
    client: Option<AgentClient>,
    agent: SharedChild,
    events: Arc<dyn RunEvents>,
    kind: &'static str,
    /// Started tasks without an end callback yet, retired from the local task statistics.
    unfinished: Vec<i64>,
    /// Whether stop.request was written (None: not yet; the worker writes it first if the Tasker is running).
    stop_request: Option<Result<(), String>>,
    /// A user stop (Stop, Quit) rather than the run's own end.
    user_stop: bool,
    /// The task-list entries the user stop left idle (stop_unfinished).
    stopped: Vec<String>,
}

impl FinishJob {
    /// The caller holds the slot lock; registers this job's progress in the slot (an exit waits on it).
    #[allow(clippy::too_many_arguments)]
    fn new(
        slot: &AndroidRunSlot,
        inner: &mut SlotInner,
        token: u64,
        instance_id: String,
        handles: RunHandles,
        kind: &'static str,
        unfinished: Vec<i64>,
        stop_request: Option<Result<(), String>>,
    ) -> FinishJob {
        let RunHandles { tasker, client, child, events } = handles;
        let agent: SharedChild = Arc::new(Mutex::new(child));
        inner.worker = Some(WorkerProgress { token, settled: false, agent: Arc::clone(&agent) });
        let started = inner.run_started.filter(|(started_token, _)| *started_token == token).map(|(_, at)| at);
        FinishJob {
            slot: Arc::clone(&slot.inner),
            lock_dir: slot.lock_dir(),
            data_dir: slot.data_dir(),
            started,
            timing: slot.timing,
            token,
            instance_id,
            tasker,
            client,
            agent,
            events,
            kind,
            unfinished,
            stop_request,
            user_stop: false,
            stopped: Vec::new(),
        }
    }

    fn spawn(self) {
        let name = format!("android-finish-{}", self.token);
        if let Err(e) = std::thread::Builder::new().name(name).spawn(move || self.run()) {
            warn!("[android_run] could not start the finishing thread: {}", e);
        }
    }

    fn mark_settled(slot: &Mutex<SlotInner>, token: u64) {
        if let Some(worker) = lock(slot).worker.as_mut().filter(|w| w.token == token) {
            worker.settled = true;
        }
    }

    pub(crate) fn run(self) {
        let FinishJob {
            slot,
            lock_dir,
            data_dir,
            started,
            timing,
            token,
            instance_id,
            tasker,
            client,
            agent,
            events,
            kind,
            unfinished,
            stop_request,
            user_stop,
            stopped,
        } = self;
        // The stop request and the stop pipe line go out before any statistics I/O (begin_finishing has already sent
        // both for a run that was running).
        let tasker_running = tasker.as_deref().is_some_and(|t| t.running());
        let request = match stop_request {
            Some(request) => request,
            None if tasker_running => {
                let request = publish_stop_request(&lock_dir);
                signal_agent_stop(&agent);
                request
            }
            None => Ok(()),
        };
        // Without stop.request on disk the agent may not have seen the stop when it reserves its next touch (the pipe
        // line is read asynchronously): the framework's post_stop is never called for this run then; the worker
        // waits for the action to return (P5 review round 2, finding 1).
        let may_post_stop = request.is_ok();
        for task_id in unfinished {
            events.retire(&instance_id, task_id);
        }
        match tasker.as_deref() {
            Some(tasker) if tasker_running => {
                let settled = wait_until_settled(
                    &lock_dir,
                    tasker,
                    &agent,
                    client.as_ref(),
                    timing,
                    &*events,
                    &instance_id,
                    token,
                    may_post_stop,
                );
                Self::mark_settled(&slot, token);
                if settled == Settled::Released && tasker.running() {
                    // The agent sends nothing once it saw the request or the pipe after reserving, and nothing is
                    // reserved now: post_stop cannot cut a touch.
                    info!("[android_run] run {}: stop path post_stop (no touch reserved after the stop)", token);
                    tasker.post_stop();
                    let deadline = Instant::now() + timing.tasker_stop;
                    while tasker.running() && Instant::now() < deadline {
                        std::thread::sleep(timing.poll);
                    }
                    if tasker.running() {
                        warn!("[android_run] the tasker of run {} did not stop in time", token);
                    }
                } else {
                    info!("[android_run] run {}: stop path {:?}", token, settled);
                }
            }
            _ => Self::mark_settled(&slot, token),
        }
        if let Some(client) = client {
            disconnect_agent(&client);
            drop(client);
        }
        reap_child(&agent, &lock_dir, timing, &*events, &instance_id);
        drop(tasker);
        // The run's Tasker is gone: the frames the framework saved for its Android entries are deleted (the agent's
        // masked copies stay under logs/android/on_error/). Nothing here changes the run's result.
        match (&data_dir, started) {
            (Ok(dir), Some(at)) => {
                framework_frames::sweep(dir, Some(at));
            }
            _ => warn!("[android_run] run {}: no data directory or claim time; framework frames not swept", token),
        }
        // A user stop is reported as stopped, not failed, unless it ended with a touch unconfirmed (the marker kept).
        if user_stop && touch_reserved_or_unknown(&lock_dir) {
            warn!("[android_run] run {}: the user stop ended with a touch unconfirmed; the run is failed", token);
            events.unconfirmed(&instance_id, &stopped);
        }

        let deadline = Instant::now() + timing.lock_wait;
        let lock_free = loop {
            let free = match &lock_dir {
                Ok(dir) => super::android_input::owner_lock_free(dir),
                Err(e) => Err(e.clone()),
            };
            match free {
                Ok(true) => break true,
                Ok(false) => {}
                Err(e) => warn!("[android_run] cannot check owner.lock: {}", e),
            }
            if Instant::now() >= deadline {
                break false;
            }
            std::thread::sleep(timing.poll);
        };
        {
            let mut inner = lock(&slot);
            if inner.worker.as_ref().is_some_and(|w| w.token == token) {
                inner.worker = None;
            }
            if let Phase::Finishing { token: current, released, .. } = &mut inner.phase {
                if *current == token {
                    if lock_free {
                        inner.to_idle();
                    } else {
                        *released = true;
                        // The run's handles are gone and its agent has exited: nothing of it runs in this process.
                        inner.activity = None;
                    }
                }
            }
        }
        if lock_free {
            info!("[android_run] run {} on {} finished", token, instance_id);
        } else {
            warn!("[android_run] run {} on {}: owner.lock is still held after the agent exited", token, instance_id);
            events.message(&instance_id, OWNER_LOCK_BUSY);
        }
        events.state_changed(&instance_id, kind);
    }
}

/// Waits (bounded) for the agent to exit by itself, then kills and reaps it, but only while no touch is reserved: with
/// the marker still there it is never killed (the slot stays finishing and the user is told; a restart's recovery
/// boundary handles the marker). Quitting the client may still kill it (kill_on_exit), after the run settled.
fn reap_child(
    agent: &Mutex<Option<Child>>,
    lock_dir: &Result<PathBuf, String>,
    timing: Timing,
    events: &dyn RunEvents,
    instance_id: &str,
) {
    let deadline = Instant::now() + timing.child_exit;
    let mut told = false;
    loop {
        {
            let mut guard = lock_child(agent);
            let Some(child) = guard.as_mut() else { return };
            match child.try_wait() {
                Ok(Some(_)) => {
                    *guard = None;
                    return;
                }
                Ok(None) if Instant::now() < deadline => {}
                Ok(None) => {
                    let reserved = match lock_dir {
                        Ok(dir) => super::android_input::touch_reserved(dir),
                        Err(_) => true,
                    };
                    if !reserved {
                        break;
                    }
                    if !told {
                        warn!("[android_run] the agent did not exit and a touch marker remains; not killing it");
                        events.message(instance_id, AGENT_ALIVE_WITH_MARKER);
                        told = true;
                    }
                }
                Err(e) => {
                    warn!("[android_run] error waiting for the agent: {}", e);
                    break;
                }
            }
        }
        std::thread::sleep(timing.poll);
    }
    warn!("[android_run] the agent did not exit in time, killing it");
    kill_agent(agent);
}

/// Quitting the client (window destroyed, tray Quit): never exit in the middle of a touch. A running run takes the same
/// finishing as a Stop (stop request first, then one of the two ways above); until its worker reaches the point where
/// no touch can be cut (`touch.json` gone after the stop request, or the agent gone and the Tasker stopped), this waits,
/// bounded by `exit_wait`, then kills the agent child and lets the exit proceed. It never calls `post_stop` and never
/// drops the Tasker or the AgentClient (the worker owns them).
///
/// Quitting also closes Android start admission (no claim, no commit from now on) and cancels a run still starting, so
/// a start whose agent handshake is still pending can never post its tasks after Quit; the exit waits (within the same
/// bound) for such a start to give its slot back or hand its agent to a finishing worker. Past the bound an agent of a
/// start still in its handshake is not reached here (risk 24).
pub fn kill_on_exit(state: &MaaState) {
    let slot = &state.android_run;
    let job = {
        let mut inner = lock(&slot.inner);
        inner.closed = true;
        match &mut inner.phase {
            Phase::Starting { token, instance_id, cancelled } => {
                info!("[android_run] exiting while run {} on {} is starting: the start is cancelled", token, instance_id);
                *cancelled = true;
                None
            }
            Phase::Running { token, instance_id } => {
                let (token, instance_id) = (*token, instance_id.clone());
                info!("[android_run] exiting while run {} on {} is running: finishing it first", token, instance_id);
                let mut job = begin_finishing(slot, &mut inner, token, "task-stopped", true);
                job.stopped = stop_tasks_of(state, &instance_id);
                Some(job)
            }
            Phase::Finishing { .. } | Phase::Idle => None,
        }
    };
    if let Some(job) = job {
        job.spawn();
    }
    let deadline = Instant::now() + slot.timing.exit_wait;
    loop {
        let (settled, agent) = {
            let inner = lock(&slot.inner);
            match inner.worker.as_ref() {
                Some(worker) => (worker.settled, Some(Arc::clone(&worker.agent))),
                None => (!matches!(inner.phase, Phase::Starting { .. }), None),
            }
        };
        if settled || Instant::now() >= deadline {
            if !settled {
                warn!("[android_run] exiting before the finishing run reached a point where no touch can be cut");
            }
            if let Some(agent) = agent {
                kill_agent(&agent);
            }
            // The process may end before the finishing worker reaches its own sweep: the framework's frames of the
            // latest run's Android entries are deleted here too (best effort; a frame written after this is the next
            // start's).
            let started = lock(&slot.inner).run_started.map(|(_, at)| at);
            if let (Ok(dir), Some(at)) = (slot.data_dir(), started) {
                framework_frames::sweep(&dir, Some(at));
            }
            return;
        }
        std::thread::sleep(slot.timing.poll);
    }
}

#[cfg(test)]
mod tests;

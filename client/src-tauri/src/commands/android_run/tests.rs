//! The Android run slot: one test per refusal rule, the state machine (token filter, stop while starting, Finishing →
//! Idle only after the agent exited and owner.lock is free), the cross-language contracts (data-root layout, entry
//! list, agent launch), the slot's isolation from telemetry, and a negative test for every hook in the shared files:
//! Win32 and MacOS instances get upstream's observable results with the slot idle and with an Android run on another
//! instance, and the slot is never touched.
//!
//! macOS only, like the module (Windows compiles none of this). Paths are joined with `Path::join`, files are written
//! as UTF-8 with `\n`, and durations are asserted only as lower bounds of an awaited event or against generous bounds
//! (no time of day is read).

use super::*;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};

const A: &str = "android";
const B: &str = "other-android";
const W: &str = "windows";
const M: &str = "mac";

fn timing() -> Timing {
    Timing {
        touch_wait: Duration::from_millis(300),
        touch_poll: Duration::from_millis(10),
        tasker_stop: Duration::from_millis(200),
        child_exit: Duration::from_millis(1500),
        lock_wait: Duration::from_millis(400),
        poll: Duration::from_millis(10),
        exit_wait: Duration::from_secs(3),
        handshake: Duration::from_secs(3),
        screencap_drain: Duration::from_millis(500),
    }
}

fn temp_dir() -> PathBuf {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let dir = std::env::temp_dir().join(format!(
        "maanikki-android-run-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// `<data>/config/android-input` of a test data directory.
fn input(dir: &Path) -> PathBuf {
    crate::commands::android_input::input_dir(dir)
}

fn write(path: &Path, text: &str) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, text.as_bytes()).unwrap();
}

fn adb() -> ControllerConfig {
    ControllerConfig::Adb {
        adb_path: "adb".into(),
        address: "127.0.0.1:5555".into(),
        screencap_methods: "18446744073709551559".into(),
        input_methods: "7".into(),
        config: "{\"extras\":{}}".into(),
        display_short_side: Some(720),
    }
}

fn win32() -> ControllerConfig {
    ControllerConfig::Win32 {
        handle: 1,
        screencap_method: 8,
        screencap_fallbacks: vec![2],
        mouse_method: 1,
        keyboard_method: 1,
        display_short_side: None,
    }
}

fn macos() -> ControllerConfig {
    ControllerConfig::MacOS { handle: 7, screencap_method: 1, input_method: 1, display_short_side: None }
}

/// A state whose data directory is a fresh temporary directory, with Adb instances A and B, a Win32 instance W and a
/// MacOS instance M (configurations only: no native handles in unit tests).
fn state() -> (Arc<MaaState>, PathBuf) {
    state_in(temp_dir())
}

fn state_in(dir: PathBuf) -> (Arc<MaaState>, PathBuf) {
    state_with(dir, |slot| slot)
}

fn state_with(dir: PathBuf, slot: impl FnOnce(AndroidRunSlot) -> AndroidRunSlot) -> (Arc<MaaState>, PathBuf) {
    let mut state = MaaState::default();
    state.android_run = slot(AndroidRunSlot::for_tests(dir.clone(), timing(), adb_configured));
    {
        let mut instances = state.instances.lock().unwrap();
        for (id, config) in [(A, adb()), (B, adb()), (W, win32()), (M, macos())] {
            let mut instance = InstanceRuntime::default();
            instance.controller_config = Some(config);
            instances.insert(id.to_string(), instance);
        }
    }
    (Arc::new(state), dir)
}

/// The claim's connection check without native handles: the bound controller is Adb and does not wait for a
/// reconnect (the production check also needs a connected handle; see its own test).
fn adb_configured(instance: &InstanceRuntime) -> Result<(), String> {
    match instance.controller_config {
        Some(ControllerConfig::Adb { .. }) if instance.controller_stopped => Err(CONTROLLER_STOPPED.to_string()),
        Some(ControllerConfig::Adb { .. }) => Ok(()),
        _ => Err(NOT_CONNECTED.to_string()),
    }
}

fn set_phase(state: &MaaState, phase: Phase) {
    lock(&state.android_run.inner).phase = phase;
}

/// Holds owner.lock of a test data directory the way an agent does.
fn hold_lock(dir: &Path) -> std::fs::File {
    std::fs::create_dir_all(input(dir)).unwrap();
    let path = input(dir).join(crate::commands::android_input::OWNER_LOCK);
    crate::commands::android_input::take_device_lock(&path).unwrap().expect("owner.lock free")
}

#[derive(Default)]
struct Recorded(Mutex<Vec<(String, String)>>);

impl RunEvents for Recorded {
    fn state_changed(&self, instance_id: &str, kind: &str) {
        self.0.lock().unwrap().push((instance_id.to_string(), kind.to_string()));
    }
    fn message(&self, instance_id: &str, line: &str) {
        self.0.lock().unwrap().push((instance_id.to_string(), format!("message: {}", line)));
    }
    fn retire(&self, instance_id: &str, task_id: i64) {
        self.0.lock().unwrap().push((instance_id.to_string(), format!("retire {}", task_id)));
    }
    fn unconfirmed(&self, instance_id: &str, stopped: &[String]) {
        self.0.lock().unwrap().push((instance_id.to_string(), format!("unconfirmed {}", stopped.join(","))));
    }
}

impl Recorded {
    fn kinds(&self) -> Vec<String> {
        self.0.lock().unwrap().iter().map(|(_, kind)| kind.clone()).collect()
    }
}

/// Every test here takes or checks a flock or spawns processes, so they run one at a time.
fn serial() -> std::sync::MutexGuard<'static, ()> {
    crate::commands::android_input::serial_fd_tests()
}

fn sleeper(seconds: &str) -> Child {
    std::process::Command::new("sleep").arg(seconds).spawn().unwrap()
}

fn handles(child: Option<Child>, events: &Arc<Recorded>) -> RunHandles {
    RunHandles { tasker: None, client: None, child, events: Arc::clone(events) as Arc<dyn RunEvents> }
}

fn task(selected: Option<&str>, entry: &str) -> TaskConfig {
    TaskConfig {
        entry: entry.to_string(),
        pipeline_override: "{}".to_string(),
        selected_task_id: selected.map(str::to_string),
        task_name: None,
        options: None,
    }
}

fn pi(controller: &str) -> HashMap<String, String> {
    HashMap::from([("PI_CONTROLLER".to_string(), controller.to_string())])
}

fn android_pi() -> HashMap<String, String> {
    pi(r#"{"name":"nikki_android","type":"Adb","adb":{"input":"Maatouch","screencap":"RawWithGzip"}}"#)
}

/// Puts the slot in Running(token) for instance A with two posted tasks (ids 11 and 12 for entries "x" and "y"),
/// the way post_tasks leaves the instance.
fn running(state: &Arc<MaaState>, token: u64, child: Option<Child>, events: &Arc<Recorded>) {
    {
        let mut instances = state.instances.lock().unwrap();
        let instance = instances.get_mut(A).unwrap();
        let run = &mut instance.task_run_state;
        run.pending_task_ids = vec![11, 12];
        run.mappings.insert(11, "x".into());
        run.mappings.insert(12, "y".into());
        run.statuses.insert("x".into(), "pending".into());
        run.statuses.insert("y".into(), "pending".into());
        run.overall_status = Some("Running".into());
        instance.task_ids = vec![11, 12];
    }
    let mut inner = lock(&state.android_run.inner);
    inner.phase = Phase::Running { token, instance_id: A.into() };
    inner.run = Some(handles(child, events));
    inner.progress = RunProgress {
        posted: vec![11, 12],
        names: HashMap::from([(11, "邮箱领取".to_string()), (12, "安卓检查".to_string())]),
        ..RunProgress::default()
    };
    inner.last_batch = Some((A.to_string(), HashSet::from([11, 12]))); // as commit records it
    inner.run_started = Some((token, SystemTime::now())); // as the claim records it
}

fn status(state: &MaaState, selected: &str) -> String {
    state.instances.lock().unwrap()[A].task_run_state.statuses[selected].clone()
}

fn overall(state: &MaaState) -> Option<String> {
    state.instances.lock().unwrap()[A].task_run_state.overall_status.clone()
}

fn wait_for_idle(state: &MaaState) {
    let deadline = Instant::now() + Duration::from_secs(10);
    while state.android_run.phase() != Phase::Idle {
        assert!(Instant::now() < deadline, "still {:?}", state.android_run.phase());
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// Idle, and the worker's last event recorded: the worker publishes Idle, releases the slot, then emits its
/// state change, so a list read right after Idle could miss it.
fn wait_for_idle_and(state: &MaaState, events: &Recorded, last: &str) {
    wait_for_idle(state);
    let deadline = Instant::now() + Duration::from_secs(10);
    while events.kinds().last().map(String::as_str) != Some(last) {
        assert!(Instant::now() < deadline, "no {} event: {:?}", last, events.kinds());
        std::thread::sleep(Duration::from_millis(5));
    }
}

/// The repository root (client/src-tauri/../..).
fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

fn read_repo(relative: &[&str]) -> String {
    let path = relative.iter().fold(repo(), |path, part| path.join(part));
    std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {}", path.display(), e))
}

/// Every double-quoted string on the line assigning `name` at the start of a line of Python source.
fn python_strings(source: &str, name: &str) -> Vec<String> {
    let prefix = format!("{} = ", name);
    let line = source.lines().find(|line| line.starts_with(&prefix)).unwrap_or_else(|| panic!("no {}", name));
    let code = line.split(" #").next().unwrap();
    regex::Regex::new(r#""([^"]*)""#).unwrap().captures_iter(code).map(|c| c[1].to_string()).collect()
}

/// A Python tuple of string constants that may span lines (`NAME = ("a", "b",\n "c")`).
fn python_tuple(source: &str, name: &str) -> Vec<String> {
    let start = source.find(&format!("\n{} = (", name)).unwrap_or_else(|| panic!("no {}", name));
    let rest = &source[start..];
    let body = &rest[..rest.find(')').unwrap()];
    regex::Regex::new(r#""([^"]*)""#).unwrap().captures_iter(body).map(|c| c[1].to_string()).collect()
}

// ----------------------------------------------------------------------------
// Cross-language contracts
// ----------------------------------------------------------------------------

#[test]
fn the_data_root_layout_is_the_agents() {
    use crate::commands::android_input as layout;
    let device = read_repo(&["agent", "android", "device.py"]);
    assert_eq!(python_strings(&device, "ANDROID_INPUT_DIR"), layout::ANDROID_INPUT_DIR);
    assert_eq!(python_strings(&device, "OWNER_LOCK"), [layout::OWNER_LOCK]);
    assert_eq!(python_strings(&device, "TOUCH_MARKER"), [layout::TOUCH_MARKER]);
    assert_eq!(python_strings(&device, "STOP_REQUEST"), [layout::STOP_REQUEST]);
    assert_eq!(python_strings(&device, "ANDROID_OUTPUT_DIR"), layout::ANDROID_OUTPUT_DIR);
    assert_eq!(python_strings(&device, "AGENT_LOG_DIR"), [layout::AGENT_LOG_DIR]);
    // The host-unique device lock: one fixed path for the agent's runner and the client.
    assert_eq!(python_strings(&device, "DEVICE_LOCK_PATH"), [layout::DEVICE_LOCK_PATH]);
    assert_eq!(AndroidRunSlot::default().device_lock_path, Path::new("/tmp").join("maanikki-android.lock"));
    // The agent's data root is the client's (MAANIKKI_DATA_DIR, android.paths).
    let paths = read_repo(&["agent", "android", "paths.py"]);
    assert_eq!(python_strings(&paths, "DATA_DIR_ENV"), ["MAANIKKI_DATA_DIR"]);
    let source = include_str!("../android_run.rs");
    assert!(source.contains(".env(\"MAANIKKI_DATA_DIR\", data_dir)"));
}

#[test]
fn the_entry_list_is_the_resources_and_the_runners() {
    let entries: serde_json::Value =
        serde_json::from_str(&read_repo(&["resource_android", "pipeline", "android_entries.json"])).unwrap();
    let mut defined: Vec<&str> = entries.as_object().unwrap().keys().map(String::as_str).collect();
    defined.sort_unstable();
    let mut public = PUBLIC_ENTRIES.to_vec();
    public.sort_unstable();
    assert_eq!(defined, public);
    let runner = read_repo(&["scripts", "android", "runner.py"]);
    let mut listed = python_tuple(&runner, "PUBLIC_ENTRIES");
    listed.sort_unstable();
    assert_eq!(listed, public);
    // The runner's dev-only entries are never accepted here.
    for dev in [python_strings(&runner, "WALK_PROBE"), python_strings(&runner, "CRYSTAL_ROUTE")] {
        let entry = &dev[0];
        assert!(!PUBLIC_ENTRIES.contains(&entry.as_str()));
        let refused = batch_refusal(&[task(Some("x"), entry)], Some(&android_pi()), true);
        assert_eq!(refused, Some(entry_refused(entry)));
    }
    // The overlay's Android tasks are exactly these entries.
    let overlay: serde_json::Value =
        serde_json::from_str(&read_repo(&["build", "android", "interface-overlay.json"])).unwrap();
    let mut tasks: Vec<&str> =
        overlay["task"].as_array().unwrap().iter().map(|t| t["entry"].as_str().unwrap()).collect();
    tasks.sort_unstable();
    assert_eq!(tasks, public);
}

#[test]
fn the_agent_is_interface_jsons_launched_from_the_install_directory() {
    let interface: serde_json::Value = serde_json::from_str(&read_repo(&["interface.json"])).unwrap();
    assert_eq!(interface["agent"]["child_exec"], AGENT_EXEC);
    assert_eq!(interface["agent"]["child_args"], serde_json::json!([AGENT_SCRIPT]));
    let install = temp_dir();
    let launch = agent_launch(&install);
    assert_eq!(launch.cwd, install);
    assert_eq!(launch.args, [AGENT_SCRIPT]);
    assert_eq!(launch.exec, install.join("python").join("python.exe"));
    // A Unix virtual environment's interpreter, as upstream resolves it.
    write(&install.join("python").join("bin").join("python3"), "");
    assert_eq!(agent_launch(&install).exec, install.join("python").join("bin").join("python3"));
    // The resource layers, in order, both in the repository.
    assert_eq!(RESOURCE_LAYERS, ["resource", "resource_android"]);
    for layer in RESOURCE_LAYERS {
        assert!(repo().join(layer).is_dir(), "{}", layer);
    }
}

#[test]
fn a_start_cannot_take_a_request_cwd_executable_or_agent() {
    // The slot's start has no parameter for them: start_tasks_impl passes only the batch, the transport choice and the
    // PI_* environment, and every task is posted with "{}".
    let source = include_str!("../android_run.rs");
    let signature = &source[source.find("pub async fn start(").unwrap()..];
    let signature = &signature[..signature.find(") -> Result").unwrap()];
    for absent in ["cwd", "agent_configs", "AgentConfig", "controller_info"] {
        assert!(!signature.contains(absent), "{}", absent);
    }
    assert!(source.contains("let (pipeline_override, _dropped) = android_override(&task.entry, &task.pipeline_override);"));
    assert!(source.contains("tasker.post_task(&task.entry, &pipeline_override)"));
    assert_eq!(source.matches("post_task(").count(), 1);
    assert_eq!(PIPELINE_OVERRIDE, "{}");
    let maa_agent = include_str!("../maa_agent.rs");
    let call = &maa_agent[maa_agent.find("return super::android_run::start(").unwrap()..];
    let call = &call[..call.find(".await").unwrap()];
    for absent in ["cwd", "agent_configs", "controller_info"] {
        assert!(!call.contains(absent), "{}", absent);
    }
}

#[test]
fn the_slot_reports_to_the_local_statistics_only() {
    // Not attached to upstream telemetry or diagnostic upload (design 2.2, question 7), and the agent's output never
    // takes upstream's agent-output path into debug/: checked on the code (comments stripped).
    let sources = [
        include_str!("../android_run.rs"),
        include_str!("activity.rs"),
        include_str!("../android_input.rs"),
    ];
    for source in sources {
        let code: String = source
            .lines()
            .filter(|line| !line.trim_start().starts_with("//"))
            .collect::<Vec<_>>()
            .join("\n");
        // The one read of telemetry state is the start gate (telemetry::is_active), which reports nothing.
        let code = code.replace("super::telemetry::is_active", "");
        for forbidden in [
            "telemetry::",
            "task_diagnostics",
            "diagnostic_upload",
            "diagnostic_images",
            "sentry",
            "get_logs_dir",
            "start_single_agent",
            "emit_agent_output",
            "info!(target: \"agent\"",
        ] {
            assert!(!code.contains(forbidden), "{}", forbidden);
        }
        let stats: HashSet<&str> = regex::Regex::new(r"task_stats::(\w+)")
            .unwrap()
            .captures_iter(&code)
            .map(|c| c.get(1).unwrap().as_str())
            .collect();
        assert!(stats.is_subset(&HashSet::from(["register_posted_task", "on_task_start", "on_task_finished"])));
    }
    // The agent's output goes to logs/android/agent only.
    let source = include_str!("../android_run.rs");
    assert!(source.contains("super::android_input::agent_log_dir(data_dir)"));
}

// ----------------------------------------------------------------------------
// Admission
// ----------------------------------------------------------------------------

#[test]
fn a_batch_must_be_whole_public_from_the_task_list_unique_and_for_nikki_android() {
    let ok = [task(Some("x"), "MaaNikki_Android_Check"), task(Some("y"), "MaaNikki_Android_Mailbox")];
    let submitted = android_pi();
    assert_eq!(batch_refusal(&ok, Some(&submitted), true), None);
    // Every public entry is admitted.
    let all: Vec<TaskConfig> =
        PUBLIC_ENTRIES.iter().enumerate().map(|(i, e)| task(Some(&format!("t{}", i)), e)).collect();
    assert_eq!(batch_refusal(&all, Some(&submitted), true), None);
    assert_eq!(batch_refusal(&ok, Some(&submitted), false).as_deref(), Some(APPEND_REFUSED));
    assert_eq!(batch_refusal(&[], Some(&submitted), true).as_deref(), Some(EMPTY_BATCH));
    // A desktop entry (or anything else) refuses the whole batch.
    for entry in ["MaaNikki_Mailbox", "StartGame", "MaaNikki_Android_Forbidden", "maanikki_android_check", ""] {
        let batch = [task(Some("x"), "MaaNikki_Android_Check"), task(Some("y"), entry)];
        assert_eq!(batch_refusal(&batch, Some(&submitted), true), Some(entry_refused(entry)), "{}", entry);
    }
    assert_eq!(
        batch_refusal(&[task(None, "MaaNikki_Android_Check")], Some(&submitted), true).as_deref(),
        Some(NOT_FROM_TASK_LIST)
    );
    assert_eq!(
        batch_refusal(&[task(Some(""), "MaaNikki_Android_Check")], Some(&submitted), true).as_deref(),
        Some(NOT_FROM_TASK_LIST)
    );
    let duplicate = [task(Some("x"), "MaaNikki_Android_Check"), task(Some("x"), "MaaNikki_Android_Mailbox")];
    assert_eq!(batch_refusal(&duplicate, Some(&submitted), true).as_deref(), Some(DUPLICATE_ENTRIES));
    // PI_CONTROLLER: present, an object, nikki_android of type Adb.
    for controller in [
        None,
        Some(pi("not json")),
        Some(pi("[]")),
        Some(pi(r#"{"name":"nikki_android"}"#)),
        Some(pi(r#"{"type":"Adb"}"#)),
        Some(pi(r#"{"name":"nikki_macos","type":"MacOS"}"#)),
        Some(pi(r#"{"name":"nikki_windows","type":"Win32"}"#)),
        Some(pi(r#"{"name":"nikki_android","type":"MacOS"}"#)),
        Some(pi(r#"{"name":"other_adb","type":"Adb"}"#)),
        Some(HashMap::from([("PI_OTHER".to_string(), "{}".to_string())])),
    ] {
        assert_eq!(batch_refusal(&ok, controller.as_ref(), true).as_deref(), Some(WRONG_CONTROLLER), "{:?}", controller);
    }
}

#[test]
fn options_are_not_applied_and_say_so() {
    assert_eq!(override_notice("MaaNikki_Android_Check", "{}"), None);
    assert_eq!(override_notice("MaaNikki_Android_Check", "[{}, {}]"), None);
    assert_eq!(override_notice("MaaNikki_Android_Check", ""), None);
    assert!(override_notice("MaaNikki_Android_Check", r#"{"MaaNikki_Android_Check":{"next":["X"]}}"#).is_some());
}

const DIG: &str = "MaaNikki_Android_Dig";
const REPEAT: &str = "MaaNikki_Android_DigRepeat";

#[test]
fn only_an_entrys_own_switch_is_posted() {
    let on = r#"{"MaaNikki_Android_DigRepeat":{"enabled":true}}"#;
    let off = r#"{"MaaNikki_Android_DigRepeat":{"enabled":false}}"#;
    // The client's shape: an array of override objects, merged in order (the later one wins).
    assert_eq!(android_override(DIG, &format!("[{}]", on)), (on.to_string(), false));
    assert_eq!(android_override(DIG, off), (off.to_string(), false));
    assert_eq!(android_override(DIG, &format!("[{}, {}]", on, off)), (off.to_string(), false));
    assert_eq!(android_override(DIG, &format!("[{}, {}]", off, on)), (on.to_string(), false));
    // Upstream's global options ride along on every task: dropped, the switch kept.
    let global = r#"{"MaaNikki_AutoAdjustResolution":{"custom_action_param":{"value":true}}}"#;
    assert_eq!(android_override(DIG, &format!("[{}, {}]", global, on)), (on.to_string(), true));
    assert_eq!(android_override(DIG, global), (PIPELINE_OVERRIDE.to_string(), true));
    assert!(override_notice(DIG, &format!("[{}, {}]", global, on)).is_some());
    assert_eq!(override_notice(DIG, on), None);
    assert_eq!(android_override(DIG, "[]"), (PIPELINE_OVERRIDE.to_string(), false));
    assert_eq!(android_override(DIG, "null"), (PIPELINE_OVERRIDE.to_string(), false));
}

#[test]
fn a_switch_of_another_shape_or_entry_is_dropped() {
    for value in [
        r#"{"enabled":"true"}"#,
        r#"{"enabled":1}"#,
        r#"{"enabled":null}"#,
        r#"{"enabled":true,"next":["MaaNikki_Android_Check"]}"#,
        r#"{"enabled":true,"action":"Click"}"#,
        r#"{"next":["X"]}"#,
        r#"{}"#,
        r#"true"#,
        r#"[{"enabled":true}]"#,
    ] {
        let raw = format!(r#"{{"{}":{}}}"#, REPEAT, value);
        assert_eq!(android_override(DIG, &raw), (PIPELINE_OVERRIDE.to_string(), true), "{}", value);
    }
    // The switch on another entry, another node on the entry, the entry node itself.
    let on = r#"{"MaaNikki_Android_DigRepeat":{"enabled":true}}"#;
    assert_eq!(android_override("MaaNikki_Android_Mailbox", on), (PIPELINE_OVERRIDE.to_string(), true));
    for node in ["MaaNikki_Android_Dig", "MaaNikki_Android_MenuDig", "MaaNikki_Dig_Again"] {
        let raw = format!(r#"{{"{}":{{"enabled":true}}}}"#, node);
        assert_eq!(android_override(DIG, &raw), (PIPELINE_OVERRIDE.to_string(), true), "{}", node);
    }
    // Not an object or an array of objects, or not JSON: nothing posted.
    for raw in [r#"[1]"#, r#"[{"MaaNikki_Android_DigRepeat":{"enabled":true}}, 2]"#, r#""x""#, "{", "nonsense"] {
        assert_eq!(android_override(DIG, raw), (PIPELINE_OVERRIDE.to_string(), true), "{}", raw);
    }
}

#[test]
fn every_switch_node_is_an_inert_android_node_and_an_overlay_option() {
    // Each OPTION_NODES node: in resource_android/pipeline/android_options.json, DirectHit and DoNothing, off by
    // default, in no node's next or on_error; each entry a public one; an overlay option of that task sets that node's
    // `enabled`, and that option's default case sets it off.
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let read = |p: &str| -> serde_json::Value {
        serde_json::from_str(&std::fs::read_to_string(root.join(p)).unwrap()).unwrap()
    };
    let options = read("resource_android/pipeline/android_options.json");
    let overlay = read("build/android/interface-overlay.json");
    let mut referenced = String::new();
    for entry in std::fs::read_dir(root.join("resource_android/pipeline")).unwrap() {
        let text = std::fs::read_to_string(entry.unwrap().path()).unwrap();
        let value: serde_json::Value = serde_json::from_str(&text).unwrap();
        for (_, node) in value.as_object().unwrap() {
            for key in ["next", "on_error"] {
                referenced.push_str(&node.get(key).map(|v| v.to_string()).unwrap_or_default());
            }
        }
    }
    for (entry, node) in OPTION_NODES {
        assert!(PUBLIC_ENTRIES.contains(&entry), "{}", entry);
        let data = &options[node];
        assert_eq!(data["recognition"], "DirectHit", "{}", node);
        assert_eq!(data["action"], "DoNothing", "{}", node);
        assert_eq!(data["enabled"], false, "{}", node);
        assert!(!referenced.contains(&format!("\"{}\"", node)), "{}", node);
        let task = overlay["task"].as_array().unwrap().iter().find(|t| t["entry"] == entry).unwrap();
        let names = task["option"].as_array().unwrap();
        let mut found = false;
        for name in names {
            let option = &overlay["option"][name.as_str().unwrap()];
            for case in option["cases"].as_array().unwrap() {
                let posted = android_override(entry, &case["pipeline_override"].to_string());
                assert!(!posted.1, "{} {}", name, case);
                if posted.0.contains(node) {
                    found = true;
                }
            }
            // The option that sets this node: its default case sets it off (another option of the task sets another).
            let sets = option["cases"].as_array().unwrap().iter().any(|c| c["pipeline_override"].get(node).is_some());
            let default = option["default_case"].as_str().unwrap();
            let case = option["cases"].as_array().unwrap().iter().find(|c| c["name"] == default).unwrap();
            if sets {
                assert_eq!(case["pipeline_override"][node]["enabled"], false, "{}", name);
            }
        }
        assert!(found, "{}", node);
    }
}

#[test]
fn a_start_on_another_instance_is_refused_while_the_slot_is_busy() {
    let _serial = serial();
    let (state, _dir) = state();
    for phase in [
        Phase::Starting { token: 1, instance_id: B.into(), cancelled: false },
        Phase::Running { token: 1, instance_id: B.into() },
        Phase::Finishing { token: 1, instance_id: B.into(), released: false },
    ] {
        set_phase(&state, phase.clone());
        assert_eq!(claim(&state, A).err().as_deref(), Some(BUSY_OTHER_INSTANCE));
        assert_eq!(state.android_run.phase(), phase);
    }
}

#[test]
fn a_second_start_on_the_same_instance_is_refused_not_queued() {
    let _serial = serial();
    let (state, _dir) = state();
    for phase in [
        Phase::Starting { token: 1, instance_id: A.into(), cancelled: false },
        Phase::Running { token: 1, instance_id: A.into() },
    ] {
        set_phase(&state, phase.clone());
        assert_eq!(claim(&state, A).err().as_deref(), Some(ALREADY_RUNNING));
        assert_eq!(state.android_run.phase(), phase);
    }
}

#[test]
fn a_start_is_refused_while_the_last_run_is_finishing() {
    let _serial = serial();
    let (state, _dir) = state();
    let phase = Phase::Finishing { token: 1, instance_id: A.into(), released: false };
    set_phase(&state, phase.clone());
    assert_eq!(claim(&state, A).err().as_deref(), Some(STILL_FINISHING));
    assert_eq!(state.android_run.phase(), phase);
}

#[test]
fn a_start_is_refused_while_another_process_holds_owner_lock() {
    let _serial = serial();
    let (state, dir) = state();
    let holder = hold_lock(&dir);
    assert_eq!(claim(&state, A).err().as_deref(), Some(OWNER_LOCK_BUSY));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    drop(holder);
    let claimed = claim(&state, A).unwrap();
    assert!(matches!(state.android_run.phase(), Phase::Starting { cancelled: false, .. }));
    drop(claimed);
}

#[test]
fn a_start_is_refused_while_a_connection_is_in_progress_on_the_instance() {
    let _serial = serial();
    let (state, _dir) = state();
    let (_, guard) = enter_connect(&state, A, adb()).unwrap();
    assert_eq!(claim(&state, A).err().as_deref(), Some(STILL_CONNECTING));
    // Another instance's connection does not matter.
    let (_, other) = enter_connect(&state, B, adb()).unwrap();
    drop(guard);
    let claimed = claim(&state, A).unwrap();
    drop(claimed);
    drop(other);
    assert_eq!(state.android_run.connecting(A), 0);
    assert_eq!(state.android_run.connecting(B), 0);
}

#[test]
fn a_stopped_controller_is_not_reconnected_by_a_start() {
    let _serial = serial();
    let (state, _dir) = state();
    state.instances.lock().unwrap().get_mut(A).unwrap().controller_stopped = true;
    assert_eq!(claim(&state, A).err().as_deref(), Some(CONTROLLER_STOPPED));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // The production check says the same, and needs a connected native handle besides (none in unit tests).
    let instances = state.instances.lock().unwrap();
    assert_eq!(connected_adb(&instances[A]).err().as_deref(), Some(CONTROLLER_STOPPED));
    assert_eq!(connected_adb(&instances[B]).err().as_deref(), Some(NOT_CONNECTED));
    assert_eq!(connected_adb(&instances[M]).err().as_deref(), Some(NOT_CONNECTED));
    assert_eq!(connected_adb(&instances[W]).err().as_deref(), Some(NOT_CONNECTED));
}

#[test]
fn the_slot_is_claimed_only_for_an_adb_instance() {
    let _serial = serial();
    let (state, _dir) = state();
    for id in [W, M] {
        assert_eq!(claim(&state, id).err().as_deref(), Some(NOT_CONNECTED), "{}", id);
        assert_eq!(state.android_run.phase(), Phase::Idle);
    }
    assert_eq!(claim(&state, "missing").err().as_deref(), Some("Instance not found"));
    drop(claim(&state, A).unwrap());
}

#[test]
fn a_start_that_fails_before_the_agent_gives_the_slot_back() {
    let _serial = serial();
    let (state, _dir) = state();
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    assert_eq!(state.android_run.phase(), Phase::Starting { token, instance_id: A.into(), cancelled: false });
    drop(claimed);
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // Each start takes a new token.
    let again = claim(&state, A).unwrap();
    assert!(again.token > token);
}

#[test]
fn a_start_removes_a_stale_stop_request_before_any_agent_exists() {
    let _serial = serial();
    let (state, dir) = state();
    let request = input(&dir).join(crate::commands::android_input::STOP_REQUEST);
    write(&request, "{}\n");
    // Refused claims leave it alone (another run may still be stopping).
    set_phase(&state, Phase::Finishing { token: 1, instance_id: A.into(), released: false });
    assert!(claim(&state, A).is_err());
    assert!(request.exists());
    set_phase(&state, Phase::Idle);
    let holder = hold_lock(&dir);
    assert_eq!(claim(&state, A).err().as_deref(), Some(OWNER_LOCK_BUSY));
    assert!(request.exists());
    drop(holder);
    let claimed = claim(&state, A).unwrap();
    assert!(!request.exists());
    drop(claimed);
}

#[test]
fn a_start_is_refused_while_another_process_drives_the_emulator() {
    let _serial = serial();
    let (state, dir) = state();
    let path = dir.join("maanikki-android.lock");
    // The runner (or another client) holds the host-unique device lock: refused, nothing is cleared.
    let holder = crate::commands::android_input::take_device_lock(&path).unwrap().unwrap();
    let request = input(&dir).join(crate::commands::android_input::STOP_REQUEST);
    write(&request, "{}\n");
    assert_eq!(claim(&state, A).err().as_deref(), Some(DEVICE_BUSY));
    // Host-unique: another emulator address is refused too.
    assert_eq!(claim(&state, B).err().as_deref(), Some(DEVICE_BUSY));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert!(request.exists());
    drop(holder);
    drop(claim(&state, A).unwrap());
    assert!(path.exists(), "the lock file is never removed");
}

#[test]
fn the_device_lock_is_held_from_the_claim_until_the_slot_is_idle() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let path = dir.join("maanikki-android.lock");
    let free = || crate::commands::android_input::take_device_lock(&path).unwrap().is_some();
    assert!(free());
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    assert!(!free());
    let (result, _) = claimed.commit(handles(Some(sleeper("0.3")), &events), |_| Ok(vec![(11, "a".into())]));
    assert_eq!(result, Ok(vec![11]));
    assert!(!free());
    let job = finishing_job(&state, token);
    assert!(!free());
    job.run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert!(free());
    // A start that gives the slot back before its agent releases it too, and a refused claim never keeps it.
    drop(claim(&state, A).unwrap());
    assert!(free());
    let holder = hold_lock(&dir);
    assert_eq!(claim(&state, A).err().as_deref(), Some(OWNER_LOCK_BUSY));
    assert!(free());
    drop(holder);
    // A finishing slot still waiting for owner.lock keeps the device lock until it heals.
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    let (result, _) = claimed.commit(handles(None, &events), |_| Ok(vec![(11, "a".into())]));
    assert!(result.is_ok());
    let holder = hold_lock(&dir);
    finishing_job(&state, token).run();
    assert!(matches!(state.android_run.phase(), Phase::Finishing { released: true, .. }));
    assert!(!free());
    drop(holder);
    assert_eq!(refuse_while_busy(&state, A, Op::Connect), Ok(())); // heals
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert!(free());
}

// ----------------------------------------------------------------------------
// Refusals while busy, and on Adb instances
// ----------------------------------------------------------------------------

const OPS: [Op; 6] = [Op::Connect, Op::Disconnect, Op::DestroyInstance, Op::LoadResource, Op::DestroyResource, Op::Screencap];

#[test]
fn every_operation_on_a_busy_instance_is_refused_with_a_reason() {
    let _serial = serial();
    let (state, _dir) = state();
    for (phase, finishing) in [
        (Phase::Starting { token: 1, instance_id: A.into(), cancelled: false }, false),
        (Phase::Running { token: 1, instance_id: A.into() }, false),
        (Phase::Finishing { token: 1, instance_id: A.into(), released: false }, true),
    ] {
        set_phase(&state, phase);
        for op in OPS {
            let reason = refuse_while_busy(&state, A, op).unwrap_err();
            assert!(!reason.is_empty());
            if op == Op::Screencap {
                assert_eq!(reason, SCREENCAP_HELD);
            } else if finishing {
                assert!(reason.contains("收尾"), "{}", reason);
            }
            // Win32 and MacOS instances are not affected; another Adb instance is (it may address the same emulator
            // under another serial).
            for other in [W, M] {
                assert_eq!(refuse_while_busy(&state, other, op), Ok(()));
            }
            let reason = refuse_while_busy(&state, B, op).unwrap_err();
            assert!(op == Op::Screencap && reason == SCREENCAP_HELD || reason.contains("另一个安卓实例"), "{}", reason);
        }
        assert!(enter_connect(&state, A, adb()).is_err());
        assert!(enter_connect(&state, A, macos()).is_err()); // a controller switch too
        assert!(enter_connect(&state, B, adb()).is_err());
        assert!(enter_connect(&state, "new", adb()).is_err()); // a new Adb connection while a run holds the slot
        assert!(enter_connect(&state, "new", macos()).is_ok());
        assert_eq!(state.android_run.connecting(A), 0);
        assert_eq!(state.android_run.connecting(B), 0);
        assert!(group_running(&state));
    }
    set_phase(&state, Phase::Idle);
    for op in OPS {
        assert_eq!(refuse_while_busy(&state, A, op), Ok(()));
    }
    assert!(!group_running(&state));
}

#[test]
fn appends_option_changes_and_clicks_are_refused_on_every_adb_instance_only() {
    let (state, _dir) = state();
    let instances = state.instances.lock().unwrap();
    for (op, text) in
        [(AdbOp::AppendTask, APPEND_REFUSED), (AdbOp::ChangeOptions, LIVE_OVERRIDE_REFUSED), (AdbOp::Click, DIRECT_CLICK_REFUSED)]
    {
        assert_eq!(refuse_on(&instances[A], op).err().as_deref(), Some(text));
        assert_eq!(refuse_on(&instances[B], op).err().as_deref(), Some(text));
        assert_eq!(refuse_on(&instances[W], op), Ok(()));
        assert_eq!(refuse_on(&instances[M], op), Ok(()));
        assert_eq!(refuse_on(&InstanceRuntime::default(), op), Ok(()));
    }
}

#[test]
fn the_shared_click_and_option_change_refuse_adb_inside_their_lock() {
    let _serial = serial();
    use crate::commands::maa_core::{override_pipeline_impl, post_click_impl};
    let (state, _dir) = state();
    // The type is checked where the controller or tasker is picked (no native handle here: a desktop instance gets
    // upstream's answer, an Adb one the refusal before any controller is looked at).
    assert_eq!(post_click_impl(&state, A, 1, 1).err().as_deref(), Some(DIRECT_CLICK_REFUSED));
    assert_eq!(override_pipeline_impl(&state, A, 1, "{}").err().as_deref(), Some(LIVE_OVERRIDE_REFUSED));
    assert_eq!(post_click_impl(&state, "missing", 1, 1).err().as_deref(), Some("Instance not found"));
}

#[test]
fn no_screencap_is_posted_to_an_instance_while_its_android_run_holds_the_slot() {
    let _serial = serial();
    use crate::commands::maa_core::post_screencap_impl;
    let (state, _dir) = state();
    for phase in [
        Phase::Starting { token: 1, instance_id: A.into(), cancelled: false },
        Phase::Running { token: 1, instance_id: A.into() },
        Phase::Finishing { token: 1, instance_id: A.into(), released: false },
    ] {
        set_phase(&state, phase);
        // The run's instance and every other Adb instance (it may address the same emulator under another serial).
        for adb_instance in [A, B] {
            assert!(screencap_held(&state, adb_instance));
            assert_eq!(post_screencap_impl(&state, adb_instance).err().as_deref(), Some(SCREENCAP_HELD));
        }
        // Native Mac and Win32 capture keep upstream's path and answers.
        for other in [W, M] {
            assert!(!screencap_held(&state, other));
            assert_eq!(post_screencap_impl(&state, other).err().as_deref(), Some("Controller not connected"));
        }
    }
    set_phase(&state, Phase::Idle);
    assert!(!screencap_held(&state, A));
    assert_eq!(post_screencap_impl(&state, A).err().as_deref(), Some("Controller not connected"));
    assert_eq!(post_screencap_impl(&state, "missing").err().as_deref(), Some("Instance not found"));
}

#[test]
fn a_finishing_slot_whose_lock_frees_later_becomes_idle_at_the_next_check() {
    let _serial = serial();
    let (state, dir) = state();
    let holder = hold_lock(&dir);
    set_phase(&state, Phase::Finishing { token: 3, instance_id: A.into(), released: true });
    assert!(refuse_while_busy(&state, A, Op::Connect).is_err());
    assert!(group_running(&state));
    assert_eq!(claim(&state, A).err().as_deref(), Some(STILL_FINISHING));
    drop(holder);
    assert_eq!(refuse_while_busy(&state, A, Op::Connect), Ok(()));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // A run still releasing its handles (released: false) is never cut short.
    set_phase(&state, Phase::Finishing { token: 4, instance_id: A.into(), released: false });
    assert!(refuse_while_busy(&state, A, Op::Connect).is_err());
}

#[test]
fn the_slot_answers_task_status_and_running_for_its_own_run() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    assert!(task_status(&state, A, 11).is_none());
    running(&state, 1, None, &events);
    apply_task_event(&state, 1, "Tasker.Task.Starting", r#"{"task_id":11}"#);
    assert!(matches!(task_status(&state, A, 11), Some(TaskStatus::Running)));
    assert!(matches!(task_status(&state, A, 12), Some(TaskStatus::Pending)));
    assert!(matches!(task_status(&state, A, 99), Some(TaskStatus::Failed)));
    assert!(reports_running(&state, A));
    for other in [B, W, M] {
        assert!(task_status(&state, other, 11).is_none());
        assert!(!reports_running(&state, other));
    }
    set_phase(&state, Phase::Finishing { token: 1, instance_id: A.into(), released: false });
    assert!(task_status(&state, A, 11).is_some());
    assert!(!reports_running(&state, A));
}

// ----------------------------------------------------------------------------
// The state machine
// ----------------------------------------------------------------------------

#[test]
fn a_stop_while_starting_cancels_and_the_start_finishes_its_own_agent() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    assert_eq!(state.android_run.phase(), Phase::Starting { token, instance_id: A.into(), cancelled: true });
    assert!(claimed.cancelled());
    assert_eq!(stop_if_busy(&state, A), Some(Ok(()))); // idempotent
    let mut posted = false;
    let (result, job) = claimed.commit(handles(Some(sleeper("0.2")), &events), |_| {
        posted = true;
        Ok(vec![(1, "a".into())])
    });
    assert_eq!(result.err().as_deref(), Some(CANCELLED));
    assert!(!posted, "nothing is posted after a stop");
    assert_eq!(state.android_run.phase(), Phase::Finishing { token, instance_id: A.into(), released: false });
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert_eq!(events.0.lock().unwrap().as_slice(), &[(A.to_string(), "task-stopped".to_string())]);
}

#[test]
fn a_committed_start_runs_with_its_own_handles_off_the_instance() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    let (result, job) = claimed.commit(handles(Some(sleeper("5")), &events), |instance| {
        instance.task_run_state.overall_status = Some("Running".into());
        Ok(vec![(11, "a".into()), (12, "b".into())])
    });
    assert_eq!(result, Ok(vec![11, 12]));
    assert!(job.is_none());
    assert_eq!(state.android_run.phase(), Phase::Running { token, instance_id: A.into() });
    assert!(reports_running(&state, A));
    assert!(!reports_running(&state, B));
    {
        let instances = state.instances.lock().unwrap();
        assert!(instances[A].tasker.is_none() && instances[A].agent_children.is_empty());
        assert!(instances[A].resource.is_none(), "the run's resource is the slot's, not the instance's");
    }
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    wait_for_idle(&state);
}

#[test]
fn a_start_with_nothing_posted_or_a_failed_post_finishes_instead_of_running() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let (result, job) = claim(&state, A).unwrap().commit(handles(None, &events), |_| Ok(vec![]));
    assert_eq!(result.err().as_deref(), Some(NOTHING_POSTED)); // not reported as a successful start
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    let (result, job) =
        claim(&state, A).unwrap().commit(handles(None, &events), |_| Err(CONNECTION_CHANGED.to_string()));
    assert_eq!(result.err().as_deref(), Some(CONNECTION_CHANGED));
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert_eq!(
        events.0.lock().unwrap().as_slice(),
        &[(A.to_string(), "tasks-completed".to_string()), (A.to_string(), "task-stopped".to_string())]
    );
}

#[test]
fn callbacks_from_another_token_are_ignored() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 7, None, &events);
    for message in ["Tasker.Task.Starting", "Tasker.Task.Succeeded", "Tasker.Task.Failed"] {
        let (applied, job) = apply_task_event(&state, 6, message, r#"{"task_id":11,"entry":"x"}"#);
        assert_eq!(applied, Applied::Ignored);
        assert!(job.is_none());
    }
    let (applied, job) =
        apply_task_event(&state, 6, "Tasker.Task.Succeeded", r#"{"task_id":0,"entry":"MaaTaskerPostStop"}"#);
    assert_eq!(applied, Applied::Ignored);
    assert!(job.is_none());
    assert_eq!(status(&state, "x"), "pending");
    assert_eq!(overall(&state).as_deref(), Some("Running"));
    assert_eq!(state.android_run.phase(), Phase::Running { token: 7, instance_id: A.into() });
}

#[test]
fn callbacks_track_each_task_and_the_last_one_finishes_the_run() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 7, None, &events);
    assert_eq!(
        apply_task_event(&state, 7, "Tasker.Task.Starting", r#"{"task_id":11}"#).0,
        Applied::Started { task_id: 11, name: "邮箱领取".into() }
    );
    assert_eq!(status(&state, "x"), "running");
    // A repeated start is not registered twice.
    assert_eq!(apply_task_event(&state, 7, "Tasker.Task.Starting", r#"{"task_id":11}"#).0, Applied::Ignored);
    // Not a task of this run, and not a task message: nothing changes.
    assert_eq!(apply_task_event(&state, 7, "Tasker.Task.Succeeded", r#"{"task_id":99}"#).0, Applied::Ignored);
    assert_eq!(apply_task_event(&state, 7, "Node.Recognition.Succeeded", r#"{"task_id":11}"#).0, Applied::Ignored);
    let (applied, job) = apply_task_event(&state, 7, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    assert_eq!(applied, Applied::Finished { task_id: 11, succeeded: true, all_done: false });
    assert!(job.is_none());
    assert_eq!(
        apply_task_event(&state, 7, "Tasker.Task.Starting", r#"{"task_id":12}"#).0,
        Applied::Started { task_id: 12, name: "安卓检查".into() }
    );
    assert_eq!(state.instances.lock().unwrap()[A].task_run_state.current_task_index, 1);
    let (applied, job) = apply_task_event(&state, 7, "Tasker.Task.Failed", r#"{"task_id":12}"#);
    assert_eq!(applied, Applied::Finished { task_id: 12, succeeded: false, all_done: true });
    assert_eq!((status(&state, "x"), status(&state, "y")), ("succeeded".to_string(), "failed".to_string()));
    assert_eq!(overall(&state).as_deref(), Some("Failed"));
    assert!(state.instances.lock().unwrap()[A].task_ids.is_empty());
    assert_eq!(state.android_run.phase(), Phase::Finishing { token: 7, instance_id: A.into(), released: false });
    assert!(!reports_running(&state, A));
    // A late callback of the finished run changes nothing.
    assert_eq!(apply_task_event(&state, 7, "Tasker.Task.Succeeded", r#"{"task_id":12}"#).0, Applied::Ignored);
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert_eq!(events.0.lock().unwrap().as_slice(), &[(A.to_string(), "tasks-completed".to_string())]);
}

#[test]
fn all_tasks_succeeding_marks_the_run_succeeded() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 2, None, &events);
    apply_task_event(&state, 2, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    let (_, job) = apply_task_event(&state, 2, "Tasker.Task.Succeeded", r#"{"task_id":12}"#);
    assert_eq!(overall(&state).as_deref(), Some("Succeeded"));
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
}

#[test]
fn an_internal_post_stop_fails_the_rest_and_finishes() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 5, None, &events);
    apply_task_event(&state, 5, "Tasker.Task.Starting", r#"{"task_id":11}"#);
    let (applied, _) =
        apply_task_event(&state, 5, "Tasker.Task.Starting", r#"{"task_id":0,"entry":"MaaTaskerPostStop"}"#);
    assert_eq!(applied, Applied::Ignored);
    let (applied, job) =
        apply_task_event(&state, 5, "Tasker.Task.Succeeded", r#"{"task_id":0,"entry":"MaaTaskerPostStop"}"#);
    assert_eq!(applied, Applied::Aborted);
    assert_eq!((status(&state, "x"), status(&state, "y")), ("failed".to_string(), "failed".to_string()));
    assert_eq!(overall(&state).as_deref(), Some("Failed"));
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // Only the task that started is retired from the statistics (the other was never registered).
    assert_eq!(events.kinds(), ["retire 11", "tasks-completed"]);
}

#[test]
fn a_user_stop_while_running_leaves_the_unfinished_tasks_idle_and_finishes() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let dir = state.android_run.data_dir().unwrap();
    let tasker = FakeTasker::new(true, marker(&dir));
    tasker.gate.store(false, Ordering::SeqCst); // the worker is held in Finishing until the gate opens
    running_with(&state, 9, None, &events, &tasker);
    apply_task_event(&state, 9, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    apply_task_event(&state, 9, "Tasker.Task.Starting", r#"{"task_id":12}"#);
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    // A user stop is no failure (P5 review round 2, finding 6): the stopped task is idle and the run has no result.
    assert_eq!((status(&state, "x"), status(&state, "y")), ("succeeded".to_string(), "idle".to_string()));
    assert_eq!(overall(&state), None);
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 9, .. }));
    assert_eq!(stop_if_busy(&state, A), Some(Ok(()))); // idempotent while finishing
    assert_eq!(claim(&state, A).err().as_deref(), Some(STILL_FINISHING));
    tasker.gate.store(true, Ordering::SeqCst);
    wait_for_idle_and(&state, &events, "task-stopped");
    // Task 11 ended through its own callback; task 12 was running and is retired from the statistics once.
    assert_eq!(events.kinds(), ["retire 12", "task-stopped"]);
    // Nothing of the slot's for another instance, or once idle: the shared code handles it.
    assert_eq!(stop_if_busy(&state, A), None);
    assert_eq!(stop_if_busy(&state, W), None);
}

#[test]
fn a_task_that_never_started_is_never_in_the_statistics() {
    let _serial = serial();
    // A user stop with one task running and one never started.
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 3, None, &events);
    apply_task_event(&state, 3, "Tasker.Task.Starting", r#"{"task_id":11}"#);
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    wait_for_idle_and(&state, &events, "task-stopped");
    assert_eq!(stop_if_busy(&state, A), None);
    assert_eq!(apply_task_event(&state, 3, "Tasker.Task.Failed", r#"{"task_id":11}"#).0, Applied::Ignored);
    assert_eq!(events.kinds(), ["retire 11", "task-stopped"]);

    // A stop before any task started retires nothing.
    let (state, _dir) = self::state();
    let events = Arc::new(Recorded::default());
    running(&state, 4, None, &events);
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    wait_for_idle_and(&state, &events, "task-stopped");
    assert_eq!(events.kinds(), ["task-stopped"]);

    // A run whose tasks all end through their callbacks retires nothing extra.
    let (state, _dir) = self::state();
    let events = Arc::new(Recorded::default());
    running(&state, 5, None, &events);
    apply_task_event(&state, 5, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    let (_, job) = apply_task_event(&state, 5, "Tasker.Task.Failed", r#"{"task_id":12}"#);
    job.unwrap().run();
    assert_eq!(events.kinds(), ["tasks-completed"]);
}

/// A stand-in agent that exits once `release` exists (the test decides when, no timing involved).
fn released_agent(release: &Path) -> Child {
    std::process::Command::new("sh")
        .arg("-c")
        .arg("while [ ! -e \"$0\" ]; do sleep 0.01; done")
        .arg(release)
        .spawn()
        .unwrap()
}

#[test]
fn finishing_ends_only_after_the_agent_exited_and_owner_lock_is_free() {
    let _serial = serial();
    let (state, dir) = state_with(temp_dir(), |mut slot| {
        slot.timing.child_exit = Duration::from_secs(30); // the agent is never killed here: it exits when released
        slot.timing.lock_wait = Duration::from_secs(30);
        slot
    });
    let events = Arc::new(Recorded::default());
    let holder = hold_lock(&dir);
    let release = dir.join("release");
    let child = released_agent(&release);
    let pid = child.id();
    running(&state, 4, Some(child), &events);
    let job = finishing_job(&state, 4);
    let worker = std::thread::spawn(move || job.run());
    // The agent is alive and owner.lock held: Finishing, however long this takes.
    std::thread::sleep(Duration::from_millis(100));
    assert!(alive(pid));
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 4, released: false, .. }));
    // The agent exits; the lock is still held: still Finishing.
    write(&release, "");
    wait_for("the agent's exit", || !alive(pid));
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 4, released: false, .. }));
    assert!(!worker.is_finished());
    // owner.lock is released: Idle.
    drop(holder);
    worker.join().unwrap();
    assert_eq!(state.android_run.phase(), Phase::Idle);
}

#[test]
fn a_lock_that_stays_held_leaves_the_slot_finishing_and_says_why() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let holder = hold_lock(&dir);
    running(&state, 4, None, &events);
    finishing_job(&state, 4).run();
    assert_eq!(state.android_run.phase(), Phase::Finishing { token: 4, instance_id: A.into(), released: true });
    assert_eq!(claim(&state, A).err().as_deref(), Some(STILL_FINISHING));
    assert_eq!(claim(&state, B).err().as_deref(), Some(BUSY_OTHER_INSTANCE));
    assert!(events.0.lock().unwrap().iter().any(|(_, line)| line.contains("owner.lock")));
    drop(holder);
    let claimed = claim(&state, A).unwrap();
    drop(claimed);
}

#[test]
fn an_agent_that_does_not_exit_is_killed_within_the_bound() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let child = sleeper("30");
    let pid = child.id();
    running(&state, 4, Some(child), &events);
    finishing_job(&state, 4).run();
    assert!(!alive(pid));
    assert_eq!(state.android_run.phase(), Phase::Idle);
}

#[test]
fn a_finishing_job_of_an_older_token_does_not_touch_a_newer_phase() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 4, None, &events);
    let job = finishing_job(&state, 4);
    let newer = Phase::Running { token: 5, instance_id: A.into() };
    set_phase(&state, newer.clone());
    job.run();
    assert_eq!(state.android_run.phase(), newer);
}

/// A tasker for the finishing tests: running until post_stop (when `stops_on_post_stop`) or until the test calls
/// stop(); its running() waits while `gate` is closed, which holds the finishing worker at its first step. post_stop
/// records whether `watch` (the touch marker) existed at that moment.
#[derive(Clone)]
struct FakeTasker {
    running: Arc<AtomicBool>,
    post_stops: Arc<Mutex<Vec<bool>>>,
    stops_on_post_stop: bool,
    gate: Arc<AtomicBool>,
    watch: PathBuf,
}

impl FakeTasker {
    fn new(stops_on_post_stop: bool, watch: PathBuf) -> Self {
        FakeTasker {
            running: Arc::new(AtomicBool::new(true)),
            post_stops: Arc::default(),
            stops_on_post_stop,
            gate: Arc::new(AtomicBool::new(true)),
            watch,
        }
    }
    fn stop(&self) {
        self.running.store(false, Ordering::SeqCst);
    }
    fn post_stops(&self) -> Vec<bool> {
        self.post_stops.lock().unwrap().clone()
    }
}

impl RunTasker for FakeTasker {
    fn running(&self) -> bool {
        while !self.gate.load(Ordering::SeqCst) {
            std::thread::sleep(Duration::from_millis(1));
        }
        self.running.load(Ordering::SeqCst)
    }
    fn post_stop(&self) {
        self.post_stops.lock().unwrap().push(self.watch.exists());
        if self.stops_on_post_stop {
            self.stop();
        }
    }
}

fn running_with(state: &Arc<MaaState>, token: u64, child: Option<Child>, events: &Arc<Recorded>, tasker: &FakeTasker) {
    running(state, token, child, events);
    lock(&state.android_run.inner).run.as_mut().unwrap().tasker = Some(Box::new(tasker.clone()));
}

fn alive(pid: u32) -> bool {
    unsafe { libc::kill(pid as libc::pid_t, 0) == 0 }
}

fn has_message(events: &Recorded, text: &str) -> bool {
    events.kinds().iter().any(|kind| kind == &format!("message: {}", text))
}

fn finishing_job(state: &Arc<MaaState>, token: u64) -> FinishJob {
    let mut inner = lock(&state.android_run.inner);
    begin_finishing(&state.android_run, &mut inner, token, "task-stopped", false)
}

fn marker(dir: &Path) -> PathBuf {
    input(dir).join(crate::commands::android_input::TOUCH_MARKER)
}

fn request(dir: &Path) -> PathBuf {
    input(dir).join(crate::commands::android_input::STOP_REQUEST)
}

/// Records, at each statistics retirement, whether stop.request already existed.
struct RetireSeesRequest {
    request: PathBuf,
    seen: Mutex<Vec<bool>>,
}

impl RunEvents for RetireSeesRequest {
    fn state_changed(&self, _: &str, _: &str) {}
    fn message(&self, _: &str, _: &str) {}
    fn retire(&self, _: &str, _: i64) {
        self.seen.lock().unwrap().push(self.request.exists());
    }
    fn unconfirmed(&self, _: &str, _: &[String]) {}
}

#[test]
fn a_stop_publishes_its_request_before_it_returns_and_before_any_statistics_io() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    tasker.gate.store(false, Ordering::SeqCst); // the worker is held at its first step
    running_with(&state, 7, None, &events, &tasker);
    apply_task_event(&state, 7, "Tasker.Task.Starting", r#"{"task_id":11}"#);
    apply_task_event(&state, 7, "Tasker.Task.Starting", r#"{"task_id":12}"#);
    let seen = Arc::new(RetireSeesRequest { request: request(&dir), seen: Mutex::default() });
    lock(&state.android_run.inner).run.as_mut().unwrap().events = Arc::clone(&seen) as Arc<dyn RunEvents>;
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    assert!(request(&dir).exists(), "written by Stop itself, not left to the worker");
    assert!(seen.seen.lock().unwrap().is_empty(), "no statistics I/O before Stop returned");
    tasker.gate.store(true, Ordering::SeqCst);
    wait_for_idle(&state);
    assert_eq!(*seen.seen.lock().unwrap(), [true, true]); // both tasks retired, each after the request
    assert_eq!(tasker.post_stops(), [false]); // no touch was reserved: the tasker is stopped normally
}

#[test]
fn a_touch_released_after_the_stop_request_is_followed_by_post_stop() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    running_with(&state, 4, Some(sleeper("0.2")), &events, &tasker);
    write(&marker(&dir), "{}\n"); // the agent has a touch reserved when the stop comes
    let order = Arc::new(Mutex::new(Vec::<&str>::new()));
    let agent = {
        let (order, marker, request) = (Arc::clone(&order), marker(&dir), request(&dir));
        std::thread::spawn(move || {
            let deadline = Instant::now() + Duration::from_secs(5);
            while !request.exists() && Instant::now() < deadline {
                std::thread::sleep(Duration::from_millis(5));
            }
            order.lock().unwrap().push("request seen");
            std::thread::sleep(Duration::from_millis(100));
            order.lock().unwrap().push("touch released");
            std::fs::remove_file(&marker).unwrap();
        })
    };
    // The touch wait must outlast the simulated agent comfortably.
    let mut job = finishing_job(&state, 4);
    job.timing.touch_wait = Duration::from_secs(5);
    job.run();
    agent.join().unwrap();
    assert_eq!(order.lock().unwrap().as_slice(), ["request seen", "touch released"]);
    assert_eq!(tasker.post_stops(), [false], "post_stop once, after the marker was gone");
    assert!(!has_message(&events, TOUCH_STILL_RESERVED));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert!(request(&dir).exists(), "the request stays for the agent until the next start removes it");
    let staged = std::fs::read_dir(input(&dir))
        .unwrap()
        .filter(|e| e.as_ref().unwrap().file_name().to_string_lossy().ends_with(".tmp"))
        .count();
    assert_eq!(staged, 0);
}

/// A stand-in agent that owns a stop pipe like the real one: it records the first line it reads on stdin into
/// `record` (UTF-8, `\n`), then stays alive for `linger` (an agent that keeps running until it is disconnected).
fn pipe_agent(record: &Path, linger: &str) -> Child {
    std::process::Command::new("sh")
        .arg("-c")
        .arg("read line; printf '%s\n' \"$line\" > \"$0\"; sleep \"$1\"")
        .arg(record)
        .arg(linger)
        .stdin(std::process::Stdio::piped())
        .spawn()
        .unwrap()
}

fn wait_for(what: &str, condition: impl Fn() -> bool) {
    let deadline = Instant::now() + Duration::from_secs(10);
    while !condition() {
        assert!(Instant::now() < deadline, "timed out waiting for {}", what);
        std::thread::sleep(Duration::from_millis(5));
    }
}

fn read_record(path: &Path) -> Option<String> {
    std::fs::read_to_string(path).ok()
}

#[test]
fn a_stop_with_down_acknowledged_and_up_pending_waits_for_the_agent_and_never_kills_it() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    let record = dir.join("pipe.txt");
    let child = pipe_agent(&record, "30");
    let pid = child.id();
    running_with(&state, 4, Some(child), &events, &tasker);
    write(&marker(&dir), "{}\n"); // DOWN sent and acknowledged; its UP not yet confirmed
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    // The stop reached the agent both ways before Stop returned (the pipe line is read asynchronously).
    assert!(request(&dir).exists());
    wait_for("the stop line", || read_record(&record).as_deref() == Some("stop\n"));
    // Well past touch_wait (0.3 s), tasker_stop (0.2 s) and child_exit (1.5 s): still finishing, agent alive, no
    // post_stop, the user told why.
    wait_for("the notice", || has_message(&events, TOUCH_STILL_RESERVED));
    std::thread::sleep(Duration::from_millis(1700));
    assert!(alive(pid), "the agent is never killed while a touch is reserved");
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 4, released: false, .. }));
    assert!(claim(&state, A).is_err());
    assert!(tasker.post_stops().is_empty());
    // The agent confirms the UP and removes the marker: only now post_stop, then the agent is reaped.
    std::fs::remove_file(marker(&dir)).unwrap();
    wait_for_idle(&state);
    assert_eq!(tasker.post_stops(), [false], "post_stop once, after the marker was gone");
    assert!(!alive(pid));
}

#[test]
fn an_unconfirmed_touch_whose_action_returned_keeps_its_marker_and_its_agent() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    let record = dir.join("pipe.txt");
    let child = pipe_agent(&record, "30");
    let pid = child.id();
    running_with(&state, 4, Some(child), &events, &tasker);
    write(&marker(&dir), "{}\n");
    let job = finishing_job(&state, 4);
    let worker = std::thread::spawn(move || job.run());
    wait_for("the stop line", || read_record(&record).is_some());
    // The agent's action returns without confirming the lift (it halted and kept the marker): the run settles, but
    // the agent, which does not exit, is not killed while the marker is there.
    tasker.stop();
    wait_for("the notice", || has_message(&events, AGENT_ALIVE_WITH_MARKER));
    assert!(alive(pid));
    assert!(tasker.post_stops().is_empty());
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 4, .. }));
    unsafe { libc::kill(pid as libc::pid_t, libc::SIGTERM) }; // the user restarts; here the stand-in just ends
    worker.join().unwrap();
    assert!(marker(&dir).exists(), "the marker stays for the next start's recovery boundary");
}

#[test]
fn a_stop_request_that_cannot_be_written_stops_the_agent_through_its_pipe() {
    let _serial = serial();
    let parent = temp_dir();
    write(&parent.join("file"), "");
    let (state, _) = state_in(parent.join("file")); // the input directory is not creatable: its parent is a file
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, parent.join("touch.json"));
    let record = parent.join("pipe.txt");
    let child = pipe_agent(&record, "0");
    running_with(&state, 4, Some(child), &events, &tasker);
    apply_task_event(&state, 4, "Tasker.Task.Starting", r#"{"task_id":11}"#);
    let seen = Arc::new(RetireSeesRequest { request: parent.join("stop.request"), seen: Mutex::default() });
    lock(&state.android_run.inner).run.as_mut().unwrap().events = Arc::clone(&seen) as Arc<dyn RunEvents>;
    tasker.gate.store(false, Ordering::SeqCst); // the worker is held at its first step
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    assert!(seen.seen.lock().unwrap().is_empty(), "no statistics I/O before Stop returned");
    // The pipe line was written inside Stop; the stand-in reads it, records it and exits by itself (not killed).
    wait_for("the stop line", || read_record(&record).as_deref() == Some("stop\n"));
    tasker.gate.store(true, Ordering::SeqCst);
    std::thread::sleep(Duration::from_millis(100));
    tasker.stop(); // the action returns once it saw the stop
    let deadline = Instant::now() + Duration::from_secs(10);
    while lock(&state.android_run.inner).worker.is_some() && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(tasker.post_stops().is_empty(), "never post_stop while the reservation cannot be read");
    // owner.lock cannot be checked there either: the slot stays finishing (safe).
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 4, .. }));
}

#[test]
fn quitting_with_down_acknowledged_and_up_pending_waits_for_the_lift_and_keeps_an_unconfirmed_marker() {
    let _serial = serial();
    // The UP is confirmed 0.3 s after the stop: the exit waits for it, then post_stop, then the agent goes.
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    let record = dir.join("pipe.txt");
    let child = pipe_agent(&record, "30");
    let pid = child.id();
    running_with(&state, 4, Some(child), &events, &tasker);
    write(&marker(&dir), "{}\n");
    let releaser = {
        let (marker, record) = (marker(&dir), record.clone());
        std::thread::spawn(move || {
            wait_for("the stop line", || read_record(&record).is_some());
            assert!(alive(pid), "the agent is alive while its touch is reserved");
            std::thread::sleep(Duration::from_millis(300));
            std::fs::remove_file(&marker).unwrap();
        })
    };
    let started = Instant::now();
    kill_on_exit(&state);
    let waited = started.elapsed();
    releaser.join().unwrap();
    assert!(waited >= Duration::from_millis(300), "returned after {:?}, before the lift was confirmed", waited);
    assert!(waited < timing().exit_wait, "{:?}", waited);
    wait_for_idle(&state);
    assert_eq!(tasker.post_stops(), [false]);
    assert!(!alive(pid));

    // The action returns 0.6 s after the stop with the lift unconfirmed: the exit waits for that, then ends the
    // agent; the marker stays for the next start.
    let (state, dir) = self::state();
    let tasker = FakeTasker::new(true, marker(&dir));
    let child = pipe_agent(&dir.join("pipe.txt"), "30");
    let pid = child.id();
    running_with(&state, 5, Some(child), &events, &tasker);
    write(&marker(&dir), "{}\n");
    let stopper = {
        let tasker = tasker.clone();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(600));
            tasker.stop();
        })
    };
    let started = Instant::now();
    kill_on_exit(&state);
    let waited = started.elapsed();
    stopper.join().unwrap();
    assert!(waited >= Duration::from_millis(550), "{:?}", waited);
    assert!(waited < timing().exit_wait, "{:?}", waited);
    assert!(tasker.post_stops().is_empty());
    assert!(!alive(pid), "the exit ends the agent once its action returned");
    assert!(marker(&dir).exists());

    // Neither happens within exit_wait (the longest gesture cap plus its confirmation): the exit proceeds and ends
    // the agent; the marker stays; never post_stop.
    let (state, dir) = self::state();
    let tasker = FakeTasker::new(true, marker(&dir));
    let child = pipe_agent(&dir.join("pipe.txt"), "30");
    let pid = child.id();
    running_with(&state, 6, Some(child), &events, &tasker);
    write(&marker(&dir), "{}\n");
    let started = Instant::now();
    kill_on_exit(&state);
    assert!(started.elapsed() >= timing().exit_wait);
    assert!(!alive(pid));
    assert!(tasker.post_stops().is_empty());
    assert!(marker(&dir).exists());
    tasker.stop();
    let deadline = Instant::now() + Duration::from_secs(10);
    while lock(&state.android_run.inner).worker.is_some() && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(10));
    }

    // No touch reserved: the cooperative stop, and the exit then ends the agent rather than leaving it behind.
    let (state, dir) = self::state();
    let tasker = FakeTasker::new(false, marker(&dir)); // keeps "running" after post_stop
    let child = sleeper("30");
    let pid = child.id();
    running_with(&state, 7, Some(child), &events, &tasker);
    let started = Instant::now();
    kill_on_exit(&state);
    assert!(started.elapsed() < timing().exit_wait);
    assert!(!alive(pid));
    wait_for("post_stop", || !tasker.post_stops().is_empty());
    assert_eq!(tasker.post_stops(), [false]);
    tasker.stop();
    wait_for_idle(&state);
}

#[test]
fn quitting_while_a_stop_is_finishing_waits_for_the_reserved_touch() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    running_with(&state, 4, Some(sleeper("30")), &events, &tasker);
    write(&marker(&dir), "{}\n");
    assert_eq!(stop_if_busy(&state, A), Some(Ok(()))); // the worker now owns the handles
    let releaser = {
        let marker = marker(&dir);
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(200));
            std::fs::remove_file(&marker).unwrap();
        })
    };
    let started = Instant::now();
    kill_on_exit(&state);
    releaser.join().unwrap();
    assert!(started.elapsed() >= Duration::from_millis(180), "{:?}", started.elapsed());
    wait_for_idle(&state);
    assert_eq!(tasker.post_stops(), [false]);

    // Nothing running or finishing: the exit does not wait for exit_wait.
    let started = Instant::now();
    kill_on_exit(&state);
    assert!(started.elapsed() < timing().exit_wait);
}

#[test]
fn quitting_while_starting_cancels_the_start_and_closes_android_start_admission() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    let quitting = {
        let state = Arc::clone(&state);
        std::thread::spawn(move || {
            let started = Instant::now();
            kill_on_exit(&state);
            started.elapsed()
        })
    };
    let deadline = Instant::now() + Duration::from_secs(5);
    while state.android_run.phase() != (Phase::Starting { token, instance_id: A.into(), cancelled: true }) {
        assert!(Instant::now() < deadline, "still {:?}", state.android_run.phase());
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(claimed.cancelled());
    // The agent handshake returns only now: the pending start cannot post, it hands its agent to a finishing worker.
    std::thread::sleep(Duration::from_millis(100));
    let child = sleeper("30");
    let pid = child.id();
    let mut posted = false;
    let (result, job) = claimed.commit(handles(Some(child), &events), |_| {
        posted = true;
        Ok(vec![(1, "a".into())])
    });
    assert_eq!(result.err().as_deref(), Some(CANCELLED));
    assert!(!posted, "no task is posted after Quit");
    job.unwrap().spawn();
    let waited = quitting.join().unwrap();
    assert!(waited >= Duration::from_millis(100), "the exit waited for the pending start: {:?}", waited);
    assert!(waited < timing().exit_wait, "{:?}", waited);
    assert!(!alive(pid), "the start's agent is killed by the exit");
    wait_for_idle(&state);
    // Admission stays closed: no new start, on any instance.
    assert_eq!(claim(&state, A).err().as_deref(), Some(QUITTING));
    assert_eq!(claim(&state, B).err().as_deref(), Some(QUITTING));

    // A claim admitted before Quit and committing after it, without the exit having seen it as Starting (the flag
    // alone): still refused.
    let (state, _dir) = self::state();
    let claimed = claim(&state, A).unwrap();
    lock(&state.android_run.inner).closed = true;
    let (result, job) = claimed.commit(handles(None, &events), |_| panic!("posted after Quit"));
    assert_eq!(result.err().as_deref(), Some(CANCELLED));
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);

    // A start that fails before its agent while the exit waits: the slot goes back to Idle and the exit returns.
    let (state, _dir) = self::state();
    let claimed = claim(&state, A).unwrap();
    let dropper = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(100));
        drop(claimed);
    });
    let started = Instant::now();
    kill_on_exit(&state);
    dropper.join().unwrap();
    assert!(started.elapsed() >= Duration::from_millis(90) && started.elapsed() < timing().exit_wait);
    assert_eq!(state.android_run.phase(), Phase::Idle);
}

#[test]
fn a_start_is_refused_while_any_task_group_runs() {
    // The diverted start keeps upstream's one-group-at-a-time rule (checked in the claim, under the slot lock). No
    // native tasker in unit tests, so this checks the rule's text and its place in the claim.
    let source = include_str!("../android_run.rs");
    let claim_fn = &source[source.find("fn claim_at(").unwrap()..];
    let claim_fn = &claim_fn[..claim_fn.find("\n}\n").unwrap()];
    assert!(claim_fn.contains("other.tasker.as_ref().is_some_and(|t| t.running())"));
    assert!(claim_fn.contains("OTHER_GROUP_RUNNING"));
    let maa_agent = include_str!("../maa_agent.rs");
    assert!(maa_agent.contains(&format!("return Err(\"{}\".to_string());", OTHER_GROUP_RUNNING)));
}

// ----------------------------------------------------------------------------
// ADB masks
// ----------------------------------------------------------------------------

#[test]
fn adb_connections_use_the_controller_definitions_methods() {
    let overlay: serde_json::Value =
        serde_json::from_str(&read_repo(&["build", "android", "interface-overlay.json"])).unwrap();
    let controller = overlay["controller"].as_array().unwrap().iter().find(|c| c["name"] == CONTROLLER_NAME).unwrap();
    assert_eq!(controller["type"], CONTROLLER_TYPE);
    // MaaFramework's method names (MaaDef.h) to the binding's bits.
    let input = |name: &str| match name {
        "AdbShell" => AdbInputMethod::ADB_SHELL,
        "MinitouchAndAdbKey" => AdbInputMethod::MINITOUCH_AND_ADB_KEY,
        "Maatouch" => AdbInputMethod::MAATOUCH,
        "EmulatorExtras" => AdbInputMethod::EMULATOR_EXTRAS,
        other => panic!("unknown input method {}", other),
    };
    let screencap = |name: &str| match name {
        "EncodeToFileAndPull" => AdbScreencapMethod::ENCODE_TO_FILE_AND_PULL,
        "Encode" => AdbScreencapMethod::ENCODE,
        "RawWithGzip" => AdbScreencapMethod::RAW_WITH_GZIP,
        "RawByNetcat" => AdbScreencapMethod::RAW_BY_NETCAT,
        "MinicapDirect" => AdbScreencapMethod::MINICAP_DIRECT,
        "MinicapStream" => AdbScreencapMethod::MINICAP_STREAM,
        "EmulatorExtras" => AdbScreencapMethod::EMULATOR_EXTRAS,
        other => panic!("unknown screencap method {}", other),
    };
    let names = |value: &serde_json::Value| -> Vec<String> {
        match value {
            serde_json::Value::String(name) => vec![name.clone()],
            serde_json::Value::Array(items) => items.iter().map(|i| i.as_str().unwrap().to_string()).collect(),
            other => panic!("unexpected {}", other),
        }
    };
    let defined_input =
        names(&controller["adb"]["input"]).iter().fold(AdbInputMethod::empty(), |all, name| all | input(name));
    let defined_screencap = names(&controller["adb"]["screencap"])
        .iter()
        .fold(AdbScreencapMethod::empty(), |all, name| all | screencap(name));
    assert_eq!(defined_input, PINNED_INPUT);
    assert_eq!(defined_screencap, PINNED_SCREENCAP);

    // Whatever the device discovery offered (here: everything, minitouch included), the connection uses these.
    let ControllerConfig::Adb { screencap_methods, input_methods, adb_path, address, config, display_short_side } =
        pin_adb_methods(adb())
    else {
        panic!("not Adb");
    };
    assert_eq!(input_methods, PINNED_INPUT.bits().to_string());
    assert_eq!(screencap_methods, PINNED_SCREENCAP.bits().to_string());
    assert_eq!((adb_path.as_str(), address.as_str()), ("adb", "127.0.0.1:5555"));
    assert_eq!((config.as_str(), display_short_side), ("{\"extras\":{}}", Some(720)));
}

#[test]
fn desktop_configs_pass_the_connect_entry_untouched() {
    let _serial = serial();
    let (state, _dir) = state();
    // With an Android run on another instance, too.
    set_phase(&state, Phase::Running { token: 1, instance_id: A.into() });
    for (id, config) in [(W, win32()), (M, macos())] {
        let (passed, guard) = enter_connect(&state, id, config.clone()).unwrap();
        assert_eq!(passed, config);
        assert_eq!(state.android_run.connecting(id), 0, "a desktop connection never touches the slot");
        drop(guard);
        assert_eq!(state.android_run.connecting(id), 0);
    }
    assert_eq!(state.android_run.phase(), Phase::Running { token: 1, instance_id: A.into() });
}

// ----------------------------------------------------------------------------
// Negative tests: every hook with Win32 and MacOS instances answers as upstream
// ----------------------------------------------------------------------------

/// Runs `check` once with the slot idle and once while an Android run holds the slot for instance A: the Win32 and
/// MacOS instances must see the same results either way, and the slot is never touched.
fn with_and_without_an_android_run(check: impl Fn(&Arc<MaaState>)) {
    for busy in [false, true] {
        let (state, _dir) = state();
        let phase = if busy { Phase::Running { token: 1, instance_id: A.into() } } else { Phase::Idle };
        set_phase(&state, phase.clone());
        check(&state);
        assert_eq!(state.android_run.phase(), phase);
        assert_eq!(state.android_run.connecting(W), 0);
        assert_eq!(state.android_run.connecting(M), 0);
        assert!(!lock(&state.android_run.inner).closed);
    }
}

#[test]
fn start_hooks_never_divert_or_refuse_a_desktop_start() {
    let _serial = serial();
    // start_tasks_impl: the entry branch, and the re-check inside the bind lock (never refuses an always-MacOS or
    // always-Win32 start). The one-group rule's slot check is false while the slot is idle.
    let (state, _dir) = state();
    assert!(!group_running(&state));
    for id in [W, M, "missing"] {
        assert!(divert(&state, id).is_none(), "{}", id);
    }
    assert!(divert(&state, A).is_some());
    {
        let instances = state.instances.lock().unwrap();
        for id in [W, M] {
            assert_eq!(refuse_desktop_bind(&instances[id]), Ok(()));
        }
        assert_eq!(refuse_desktop_bind(&InstanceRuntime::default()), Ok(()));
        // The other direction: a desktop start whose instance became Adb before the bind.
        assert_eq!(refuse_desktop_bind(&instances[A]).err().as_deref(), Some(CONNECTION_CHANGED));
    }
    with_and_without_an_android_run(|state| {
        for id in [W, M] {
            assert!(divert(state, id).is_none());
        }
    });
}

#[test]
fn stopping_desktop_instances_goes_through_the_shared_code() {
    let _serial = serial();
    use crate::commands::maa_core::stop_task_impl;
    with_and_without_an_android_run(|state| {
        for id in [W, M] {
            // No tasker yet: the stop is recorded and the start generation moves on (upstream).
            let before = state.instances.lock().unwrap()[id].start_generation;
            assert_eq!(stop_task_impl(state, id), Ok(()));
            let instances = state.instances.lock().unwrap();
            assert!(instances[id].stop_in_progress);
            assert_eq!(instances[id].start_generation, before.wrapping_add(1));
        }
        assert_eq!(stop_task_impl(state, "missing").err().as_deref(), Some("Instance not found"));
    });
}

#[test]
fn stopping_desktop_agents_goes_through_the_shared_code() {
    let _serial = serial();
    use crate::commands::maa_agent::stop_agent_impl;
    with_and_without_an_android_run(|state| {
        for id in [W, M] {
            let before = state.instances.lock().unwrap()[id].start_generation;
            assert_eq!(stop_agent_impl(state, id), Ok(()));
            assert_eq!(state.instances.lock().unwrap()[id].start_generation, before.wrapping_add(1));
        }
        assert_eq!(stop_agent_impl(state, "missing").err().as_deref(), Some("Instance not found"));
    });
}

#[test]
fn other_shared_entry_points_answer_desktop_instances_as_before() {
    let _serial = serial();
    use crate::commands::maa_core::{
        connect_controller_impl, destroy_instance_impl, load_resource_impl, override_pipeline_impl, post_click_impl,
        post_screencap_impl,
    };
    with_and_without_an_android_run(|state| {
        let not_loaded = crate::commands::maa_library::ensure_loaded(state).unwrap_err();
        for (id, config) in [(W, win32()), (M, macos())] {
            assert_eq!(override_pipeline_impl(state, id, 1, "{}").err().as_deref(), Some("Tasker not created"));
            assert_eq!(post_click_impl(state, id, 1, 1).err().as_deref(), Some("Controller not connected"));
            assert_eq!(post_screencap_impl(state, id).err().as_deref(), Some("Controller not connected"));
            let on_event: Arc<dyn Fn(&str, &str) + Send + Sync> = Arc::new(|_, _| {});
            assert_eq!(load_resource_impl(state, id, &[], on_event.clone(), None).err(), Some(not_loaded.clone()));
            let connected =
                tauri::async_runtime::block_on(connect_controller_impl(Arc::clone(state), id.to_string(), config, on_event));
            assert_eq!(connected.err(), Some(not_loaded.clone()));
            // Tauri-command hooks (their State and AppHandle parameters cannot be built in unit tests) consult these
            // helpers first and go on as upstream when they answer so: maa_is_running, maa_get_instance_state,
            // maa_get_task_status, maa_destroy_resource, disconnect_controller_impl, run_task_impl, the screenshot
            // subscription.
            assert!(!reports_running(state, id));
            assert!(task_status(state, id, 1).is_none());
            assert!(hold(state, id, Op::DestroyResource).is_ok());
            assert!(hold(state, id, Op::Disconnect).is_ok());
            assert!(!screencap_held(state, id));
            let instances = state.instances.lock().unwrap();
            assert_eq!(refuse_on(&instances[id], AdbOp::AppendTask), Ok(()));
        }
        for id in [W, M] {
            assert_eq!(destroy_instance_impl(state, id), Ok(()));
            assert!(!state.instances.lock().unwrap().contains_key(id));
        }
    });
}

#[test]
fn the_state_snapshot_reports_only_the_android_instance_as_running() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let snapshot = crate::commands::state::get_all_states_impl(&state).unwrap();
    assert!(snapshot.instances.values().all(|s| !s.is_running));
    running(&state, 1, None, &events);
    let snapshot = crate::commands::state::get_all_states_impl(&state).unwrap();
    assert!(snapshot.instances[A].is_running);
    for id in [B, W, M] {
        assert!(!snapshot.instances[id].is_running, "{}", id);
    }
    set_phase(&state, Phase::Finishing { token: 1, instance_id: A.into(), released: false });
    let snapshot = crate::commands::state::get_all_states_impl(&state).unwrap();
    assert!(!snapshot.instances[A].is_running);
}

#[test]
fn quitting_with_an_idle_slot_returns_at_once_and_touches_nothing_else() {
    let _serial = serial();
    let (state, _dir) = state();
    let before = state.instances.lock().unwrap().len();
    let started = Instant::now();
    kill_on_exit(&state);
    assert!(started.elapsed() < timing().exit_wait);
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert_eq!(state.instances.lock().unwrap().len(), before);
}

/// The body of `fn name` in `source` (up to the next line that is exactly `}`).
fn function_body<'a>(source: &'a str, signature: &str) -> &'a str {
    let start = source.find(signature).unwrap_or_else(|| panic!("no {}", signature));
    let rest = &source[start..];
    &rest[..rest.find("\n}\n").unwrap_or(rest.len())]
}

/// `hook` appears in `body` right after `#[cfg(target_os = "macos")]`, between `after` and `before` when given.
fn assert_hook(body: &str, hook: &str, after: Option<&str>, before: Option<&str>) {
    let at = body.find(hook).unwrap_or_else(|| panic!("no hook {}", hook));
    let preceding = body[..at].trim_end();
    assert!(preceding.ends_with("#[cfg(target_os = \"macos\")]"), "{} is not cfg(macos)", hook);
    if let Some(after) = after {
        assert!(body.find(after).unwrap_or_else(|| panic!("no {}", after)) < at, "{} before {}", hook, after);
    }
    if let Some(before) = before {
        assert!(at < body.find(before).unwrap_or_else(|| panic!("no {}", before)), "{} after {}", hook, before);
    }
}

#[test]
fn every_hook_is_macos_only_and_sits_where_it_dispatches() {
    let maa_core = include_str!("../maa_core.rs");
    let maa_agent = include_str!("../maa_agent.rs");
    let state_rs = include_str!("../state.rs");
    let lib_rs = include_str!("../../lib.rs");
    let screenshot = include_str!("../../screenshot_service.rs");

    let start = function_body(maa_agent, "pub async fn start_tasks_impl(");
    assert_hook(start, "if let Some(generation) = super::android_run::divert(", None, Some("let reconnect_config"));
    assert_hook(start, "super::android_run::refuse_desktop_bind(instance)?;", Some("debug!(\"[start_tasks] Instance found"), Some("instance.stop_in_progress = false;"));
    assert_eq!(start.matches("super::android_run::group_running(maa_state)").count(), 2);
    assert_hook(function_body(maa_agent, "pub fn stop_agent_impl("), "if let Some(result) = super::android_run::stop_if_busy(", None, Some("let (clients, children)"));

    assert_hook(function_body(maa_core, "pub async fn connect_controller_impl("), "let (config, android_connect) = super::android_run::enter_connect(", None, Some("ensure_loaded"));
    assert_hook(function_body(maa_core, "pub fn stop_task_impl("), "if let Some(result) = super::android_run::stop_if_busy(", None, Some("state.instances.lock()"));
    assert_hook(function_body(maa_core, "pub fn disconnect_controller_impl("), "let _android = super::android_run::hold(", None, Some("try_release_controller_handles("));
    assert_hook(function_body(maa_core, "pub fn destroy_instance_impl("), "let _android = super::android_run::hold(", None, Some("state.instances.lock()"));
    assert_hook(function_body(maa_core, "pub fn load_resource_impl("), "let _android = super::android_run::hold(", None, Some("state.instances.lock()"));
    assert_hook(function_body(maa_core, "pub fn maa_destroy_resource("), "let _android = super::android_run::hold(", None, Some("state.instances.lock()"));
    assert_hook(function_body(maa_core, "pub fn run_task_impl("), "super::android_run::refuse_on(instance, super::android_run::AdbOp::AppendTask)?;", Some("instances.get_mut(instance_id)"), Some("instance.start_generation"));
    assert_hook(function_body(maa_core, "pub fn override_pipeline_impl("), "super::android_run::refuse_on(instance, super::android_run::AdbOp::ChangeOptions)?;", Some("instances.get(instance_id)"), Some("instance.tasker"));
    assert_hook(function_body(maa_core, "pub fn post_click_impl("), "super::android_run::refuse_on(instance, super::android_run::AdbOp::Click)?;", Some("instances.get(instance_id)"), Some("controller.post_click"));
    assert_hook(function_body(maa_core, "pub fn post_screencap_impl("), "let _android = super::android_run::screencap_for_post(", None, Some("controller.post_screencap"));
    assert_hook(function_body(maa_core, "pub fn maa_is_running("), "if super::android_run::reports_running(", None, Some("state.instances.lock()"));
    assert_hook(function_body(maa_core, "pub fn maa_get_task_status("), "if let Some(status) = super::android_run::task_status(", None, Some("state.instances.lock()"));

    assert_hook(function_body(state_rs, "pub fn maa_get_instance_state("), "let android_running = super::android_run::reports_running(", None, Some("state.instances.lock()"));
    assert_hook(function_body(state_rs, "pub fn get_all_states_impl("), "let android_running = super::android_run::running_instance(", None, Some("state.instances.lock()"));
    assert_hook(lib_rs, "commands::android_input::clear_at_startup(&data_dir);", Some("app_config.load_config(&data_dir);"), None);
    assert_eq!(lib_rs.matches("commands::android_run::kill_on_exit(&state);").count(), 2);
    assert_hook(screenshot, "let android_hold =\n                crate::commands::android_run::screencap_gate(&maa_state, &instance_id, should_screencap);", Some("if should_exit {"), Some("if should_screencap {"));
    assert_hook(screenshot, "let should_screencap = should_screencap && android_hold.allows();", Some("let android_hold"), Some("if should_screencap {"));
    assert_hook(screenshot, "drop(android_hold);", Some("ctrl.post_screencap()"), Some("tokio::time::sleep(tokio::time::Duration::from_millis(min_interval_ms)).await"));

    // The HTTP interface reaches the same functions: /tasks/run → run_task_impl, /tasks/start → start_tasks_impl, and
    // its stop, connect, resource, click and screenshot routes the hooked *_impl functions.
    let web = include_str!("../../web_server.rs");
    for call in [
        "match run_task_impl(",
        "match start_tasks_impl(",
        "match stop_task_impl(",
        "match stop_agent_impl(",
        "match connect_controller_impl(",
        "match load_resource_impl(",
        "match override_pipeline_impl(",
        "match disconnect_controller_impl(",
        "match destroy_instance_impl(",
        "match post_click_impl(",
        "post_screencap_impl(&state.maa_state",
        "get_all_states_impl(&state.maa_state)",
    ] {
        assert!(web.contains(call), "{}", call);
    }
}

// ----------------------------------------------------------------------------
// Review round 1: telemetry gate, agent handshake, last batch status, screencap passes, reserved env keys
// ----------------------------------------------------------------------------

#[test]
fn no_android_run_starts_while_upstream_telemetry_is_active() {
    let _serial = serial();
    let (state, dir) = state_with(temp_dir(), |slot| slot.with_telemetry(|| true));
    assert_eq!(claim(&state, A).err().as_deref(), Some(TELEMETRY_ACTIVE));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // Nothing was taken: the device lock is free.
    assert!(crate::commands::android_input::take_device_lock(&dir.join("maanikki-android.lock")).unwrap().is_some());
    // The production gate is telemetry::is_active (not initialised in unit tests).
    assert!(!(AndroidRunSlot::default().telemetry_active)());
    let source = include_str!("../android_run.rs");
    assert!(source.contains("telemetry_active: super::telemetry::is_active,"));
}

/// A connect that blocks until the test ends (a handshake that never comes).
fn never_connects() -> impl FnOnce() -> Result<(), String> + Send + 'static {
    || {
        std::thread::sleep(Duration::from_secs(5));
        Err("closed".to_string())
    }
}

#[test]
fn an_agent_that_exits_before_connecting_ends_the_start_and_frees_the_slot() {
    let _serial = serial();
    let (state, dir, counts) = counted_state();
    let claimed = claim(&state, A).unwrap();
    let mut child = std::process::Command::new("sh").arg("-c").arg("exit 3").spawn().unwrap();
    let started = Instant::now();
    let error = connect_agent(&state, claimed.token, &mut child, never_connects()).unwrap_err();
    assert!(started.elapsed() < timing().handshake, "ended by the child's exit, not the bound");
    assert!(error.starts_with("安卓 agent 未能启动："), "{}", error);
    assert!(error.contains('3'), "{}", error);
    drop(claimed); // what start_owned's error return does
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert_eq!(counts(), (1, 1), "the App Nap guard ended");
    assert!(crate::commands::android_input::take_device_lock(&dir.join("maanikki-android.lock")).unwrap().is_some());
    drop(claim(&state, A).unwrap()); // a second start can claim
}

#[test]
fn a_stop_during_the_handshake_ends_the_start_at_once_and_a_second_start_claims() {
    let _serial = serial();
    let (state, _dir) = state();
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    let mut child = sleeper("30"); // alive, never connects
    let pid = child.id();
    let stopper = {
        let state = Arc::clone(&state);
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(200));
            assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
        })
    };
    let started = Instant::now();
    let error = connect_agent(&state, token, &mut child, never_connects()).unwrap_err();
    stopper.join().unwrap();
    assert_eq!(error, CANCELLED);
    assert!(started.elapsed() < timing().handshake);
    assert!(!alive(pid), "the agent that never connected is ended");
    drop(claimed);
    assert_eq!(state.android_run.phase(), Phase::Idle);
    drop(claim(&state, A).unwrap());
}

#[test]
fn a_handshake_that_never_comes_is_bounded() {
    let _serial = serial();
    let (state, _dir) = state();
    let claimed = claim(&state, A).unwrap();
    let mut child = sleeper("30");
    let pid = child.id();
    let started = Instant::now();
    let error = connect_agent(&state, claimed.token, &mut child, never_connects()).unwrap_err();
    assert!(started.elapsed() >= timing().handshake);
    assert!(error.contains("3 秒内没有连上"), "{}", error);
    assert!(!alive(pid));
    drop(claimed);
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // A connection is passed through, and a failed connect ends the start with its reason.
    let claimed = claim(&state, A).unwrap();
    let mut child = sleeper("30");
    assert_eq!(connect_agent(&state, claimed.token, &mut child, || Ok(7)), Ok(7));
    let _ = child.kill();
    let _ = child.wait();
    let mut child = sleeper("30");
    let error = connect_agent(&state, claimed.token, &mut child, || Err::<(), _>("refused".to_string())).unwrap_err();
    assert!(error.contains("refused"), "{}", error);
}

#[test]
fn the_last_batch_keeps_its_task_status_after_the_run_until_the_next_batch() {
    let _serial = serial();
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    let (result, _) = claim(&state, A).unwrap().commit(handles(None, &events), |instance| {
        let run = &mut instance.task_run_state;
        run.pending_task_ids = vec![11, 12];
        run.mappings.insert(11, "x".into());
        run.mappings.insert(12, "y".into());
        run.statuses.insert("x".into(), "pending".into());
        run.statuses.insert("y".into(), "pending".into());
        Ok(vec![(11, "a".into()), (12, "b".into())])
    });
    assert_eq!(result, Ok(vec![11, 12]));
    let token = match state.android_run.phase() {
        Phase::Running { token, .. } => token,
        other => panic!("{:?}", other),
    };
    apply_task_event(&state, token, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    let (_, job) = apply_task_event(&state, token, "Tasker.Task.Failed", r#"{"task_id":12}"#);
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // The worker retired the run; its ids still answer, others go on to upstream's lookup.
    assert!(matches!(task_status(&state, A, 11), Some(TaskStatus::Succeeded)));
    assert!(matches!(task_status(&state, A, 12), Some(TaskStatus::Failed)));
    assert!(task_status(&state, A, 99).is_none());
    assert!(task_status(&state, B, 11).is_none());
    assert!(task_status(&state, W, 11).is_none());
    // The next batch replaces it.
    let (result, _) = claim(&state, A).unwrap().commit(handles(None, &events), |_| Ok(vec![(21, "c".into())]));
    assert!(result.is_ok());
    stop_if_busy(&state, A);
    wait_for_idle(&state);
    assert!(task_status(&state, A, 11).is_none());
}

fn pass(gate: ScreencapGate) -> ScreencapPass {
    match gate {
        ScreencapGate::Pass(pass) => pass,
        ScreencapGate::Free => panic!("free"),
        ScreencapGate::Held => panic!("held"),
        ScreencapGate::Unconfirmed => panic!("unconfirmed"),
    }
}

fn in_flight(state: &MaaState) -> usize {
    state.android_run.screencaps_in_flight.load(Ordering::SeqCst)
}

/// A state whose claims wait long for screencap passes (no drain bound is reached in these tests).
fn long_drain_state() -> (Arc<MaaState>, PathBuf) {
    state_with(temp_dir(), |mut slot| {
        slot.timing.screencap_drain = Duration::from_secs(30);
        slot
    })
}

/// Starts a claim of A on its own thread and returns once it is draining (its Starting is published while it waits
/// for the passes, without the slot lock).
fn claim_in_background(state: &Arc<MaaState>) -> std::thread::JoinHandle<Result<u64, String>> {
    let claimer = {
        let state = Arc::clone(state);
        std::thread::spawn(move || claim(&state, A).map(|claimed| {
            let token = claimed.token;
            std::mem::forget(claimed); // keep the slot Starting for the test
            token
        }))
    };
    wait_for("the claim's drain", || matches!(state.android_run.phase(), Phase::Starting { .. }));
    claimer
}

#[test]
fn a_claim_waits_for_a_screencap_already_allowed_and_refuses_when_one_never_ends() {
    let _serial = serial();
    let (state, _dir) = long_drain_state();
    let adb_pass = pass(screencap_gate(&state, A, true));
    let claimer = claim_in_background(&state);
    // While it drains: Starting, no new Adb pass for any Adb instance, desktop instances free without a pass.
    assert!(matches!(screencap_gate(&state, A, true), ScreencapGate::Held));
    assert!(matches!(screencap_gate(&state, B, true), ScreencapGate::Held));
    assert!(matches!(screencap_gate(&state, M, true), ScreencapGate::Free));
    assert_eq!(in_flight(&state), 1);
    assert!(!claimer.is_finished(), "the claim waits for the screencap");
    drop(adb_pass);
    let token = claimer.join().unwrap().unwrap();
    assert_eq!(state.android_run.phase(), Phase::Starting { token, instance_id: A.into(), cancelled: false });
    set_phase(&state, Phase::Idle);
    lock(&state.android_run.inner).to_idle();

    // An Adb pass that is never dropped: the claim gives up after the bound, keeps nothing, and says why.
    let (state, dir) = self::state(); // the default test bound (500 ms)
    let stuck = pass(screencap_gate(&state, A, true));
    assert_eq!(claim(&state, A).err().as_deref(), Some(SCREENCAP_IN_FLIGHT));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert!(crate::commands::android_input::take_device_lock(&dir.join("maanikki-android.lock")).unwrap().is_some());
    drop(stuck);
    drop(claim(&state, A).unwrap());
}

#[test]
fn native_capture_status_and_stop_never_wait_on_an_android_claims_drain() {
    let _serial = serial();
    use crate::commands::maa_core::{post_screencap_impl, stop_task_impl};
    let (state, _dir) = long_drain_state();
    // A round that sends nothing takes no pass, even for an Adb instance.
    assert!(matches!(screencap_gate(&state, A, false), ScreencapGate::Free));
    assert_eq!(in_flight(&state), 0);
    // An Adb screencap is in flight; a claim drains it.
    let adb_pass = pass(screencap_gate(&state, B, true));
    let claimer = claim_in_background(&state);
    // Every native call returns while the claim is still draining (the pass is still held, so it cannot have ended).
    for desktop in [W, M] {
        assert!(matches!(screencap_gate(&state, desktop, true), ScreencapGate::Free));
        assert_eq!(post_screencap_impl(&state, desktop).err().as_deref(), Some("Controller not connected"));
        assert!(refuse_while_busy(&state, desktop, Op::LoadResource).is_ok());
        assert!(!reports_running(&state, desktop));
        assert_eq!(stop_if_busy(&state, desktop), None);
        assert_eq!(stop_task_impl(&state, desktop), Ok(())); // upstream's stop, reached without waiting
    }
    assert!(!claimer.is_finished(), "the native calls returned during the drain");
    assert_eq!(in_flight(&state), 1, "only the Adb screencap holds a pass");
    drop(adb_pass);
    assert!(claimer.join().unwrap().is_ok());
    lock(&state.android_run.inner).to_idle();
}

#[test]
fn a_stop_during_the_claims_drain_cancels_the_start() {
    let _serial = serial();
    let (state, dir) = long_drain_state();
    let adb_pass = pass(screencap_gate(&state, B, true));
    let claimer = {
        let state = Arc::clone(&state);
        std::thread::spawn(move || claim(&state, A).map(|claimed| claimed.token))
    };
    wait_for("the claim's drain", || matches!(state.android_run.phase(), Phase::Starting { .. }));
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    drop(adb_pass);
    assert_eq!(claimer.join().unwrap().err().as_deref(), Some(CANCELLED));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert!(crate::commands::android_input::take_device_lock(&dir.join("maanikki-android.lock")).unwrap().is_some());
}

#[test]
fn a_stop_whose_request_file_cannot_be_written_never_posts_the_framework_stop() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    // The input directory stays writable (a touch could still be reserved there); only stop.request cannot be
    // written (a directory has its name).
    std::fs::create_dir_all(request(&dir)).unwrap();
    let tasker = FakeTasker::new(true, marker(&dir));
    let record = dir.join("pipe.txt");
    let child = pipe_agent(&record, "30");
    running_with(&state, 4, Some(child), &events, &tasker);
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    wait_for("the stop line", || read_record(&record).as_deref() == Some("stop\n"));
    // No touch is reserved, yet no post_stop: the agent may not have read the pipe when it reserves its next touch.
    std::thread::sleep(Duration::from_millis(500));
    assert!(tasker.post_stops().is_empty());
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 4, .. }));
    wait_for("the notice", || has_message(&events, WAITING_FOR_THE_ACTION));
    // The action returns: the run finishes without any framework stop.
    tasker.stop();
    wait_for_idle(&state);
    assert!(tasker.post_stops().is_empty());
    assert!(!events.kinds().iter().any(|kind| kind.starts_with("unconfirmed")));
}

/// Events that apply the outcome to the state as the production events do.
struct StateEvents(Arc<MaaState>, Recorded);

impl RunEvents for StateEvents {
    fn state_changed(&self, instance_id: &str, kind: &str) {
        self.1.state_changed(instance_id, kind);
    }
    fn message(&self, instance_id: &str, line: &str) {
        self.1.message(instance_id, line);
    }
    fn retire(&self, instance_id: &str, task_id: i64) {
        self.1.retire(instance_id, task_id);
    }
    fn unconfirmed(&self, instance_id: &str, stopped: &[String]) {
        self.1.unconfirmed(instance_id, stopped);
        apply_unconfirmed(&self.0, instance_id, stopped);
    }
}

#[test]
fn a_user_stop_is_reported_stopped_unless_its_touch_stays_unconfirmed() {
    let _serial = serial();
    // Confirmed (no marker at the end): idle tasks, no result, no failure.
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 3, None, &events);
    let state_events = Arc::new(StateEvents(Arc::clone(&state), Recorded::default()));
    lock(&state.android_run.inner).run.as_mut().unwrap().events = Arc::clone(&state_events) as Arc<dyn RunEvents>;
    apply_task_event(&state, 3, "Tasker.Task.Starting", r#"{"task_id":11}"#);
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    wait_for_idle(&state);
    assert_eq!((status(&state, "x"), status(&state, "y")), ("idle".to_string(), "idle".to_string()));
    assert_eq!(overall(&state), None);
    assert!(!state_events.1.kinds().iter().any(|kind| kind.starts_with("unconfirmed")));

    // The marker stays (the agent halted with the lift unconfirmed): failed after all.
    let (state, dir) = self::state();
    let tasker = FakeTasker::new(true, marker(&dir));
    running_with(&state, 4, None, &events, &tasker);
    let state_events = Arc::new(StateEvents(Arc::clone(&state), Recorded::default()));
    lock(&state.android_run.inner).run.as_mut().unwrap().events = Arc::clone(&state_events) as Arc<dyn RunEvents>;
    apply_task_event(&state, 4, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    write(&marker(&dir), "{}\n");
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    assert_eq!(status(&state, "y"), "idle");
    tasker.stop(); // the action returns, the lift still unconfirmed
    wait_for_idle(&state);
    assert_eq!((status(&state, "x"), status(&state, "y")), ("succeeded".to_string(), "failed".to_string()));
    assert_eq!(overall(&state).as_deref(), Some("Failed"));
    assert!(state_events.1.kinds().contains(&"unconfirmed y".to_string()));
}

#[test]
fn a_request_cannot_set_the_slots_own_environment() {
    let envs = HashMap::from([
        ("PI_CONTROLLER".to_string(), "{}".to_string()),
        ("PI_MAANIKKI_DATA_OVERLAY".to_string(), "/elsewhere".to_string()),
        ("MAANIKKI_DATA_DIR".to_string(), "/elsewhere".to_string()),
        (STOP_PIPE_ENV.to_string(), "no".to_string()),
        ("PI_MAANIKKI_RUN_PLAN".to_string(), "[]".to_string()),
    ]);
    let passed: Vec<&str> = request_pi_envs(&envs).into_iter().map(|(key, _)| key.as_str()).collect();
    assert_eq!(passed, ["PI_CONTROLLER", "PI_MAANIKKI_RUN_PLAN"]);
    let source = include_str!("../android_run.rs");
    assert!(source.contains(".env(STOP_PIPE_ENV, STOP_PIPE_STDIN)"));
    assert!(source.contains(".stdin(Stdio::piped())"));
    // The agent's side of the pipe uses the same names.
    let agent_main = read_repo(&["agent", "android", "agent_main.py"]);
    assert_eq!(python_strings(&agent_main, "STOP_PIPE_ENV"), [STOP_PIPE_ENV]);
    assert_eq!(python_strings(&agent_main, "STOP_PIPE_STDIN"), [STOP_PIPE_STDIN]);
    assert_eq!(python_strings(&agent_main, "STOP_LINE"), [STOP_LINE]);
}

// ----------------------------------------------------------------------------
// Review round 3: stop before the claim, cancelled results, launch log, the agent watch
// ----------------------------------------------------------------------------

#[test]
fn a_stop_between_the_divert_and_the_claim_refuses_the_start() {
    let _serial = serial();
    use crate::commands::maa_core::stop_task_impl;
    let (state, _dir) = state();
    // start_tasks_impl selected the Adb start; the slot is still idle when the user stops (upstream's stop path).
    let generation = divert(&state, A).unwrap();
    assert_eq!(stop_task_impl(&state, A), Ok(()));
    assert_eq!(claim_at(&state, A, Some(generation)).err().as_deref(), Some(CANCELLED));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    // Without a stop in between the claim goes ahead; a new selection after the stop does too.
    let generation = divert(&state, A).unwrap();
    drop(claim_at(&state, A, Some(generation)).unwrap());
    // The hook hands the selection's generation to the slot.
    let maa_agent = include_str!("../maa_agent.rs");
    let call = &maa_agent[maa_agent.find("return super::android_run::start(").unwrap()..];
    assert!(call[..call.find(".await").unwrap()].contains("generation,"));
    assert!(include_str!("../android_run.rs").contains("None => claim_at(maa_state, &instance_id, Some(generation)),"));
}

#[test]
fn cancelled_tasks_answer_cancelled_and_their_end_callbacks_stay_out_of_the_ui() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    tasker.gate.store(false, Ordering::SeqCst); // keep the run finishing while the late callbacks arrive
    running_with(&state, 7, None, &events, &tasker);
    let end = |task: i64, message: &str| cancelled_task_end(&state, 7, message, &format!(r#"{{"task_id":{}}}"#, task));
    apply_task_event(&state, 7, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    assert!(!end(11, "Tasker.Task.Succeeded"), "a task that ended before the stop is forwarded");
    apply_task_event(&state, 7, "Tasker.Task.Starting", r#"{"task_id":12}"#);
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    // The cancelled task's end is not forwarded; the one that completed before the stop still is; other messages too.
    assert!(end(12, "Tasker.Task.Failed"));
    assert!(end(12, "Tasker.Task.Succeeded"));
    assert!(!end(11, "Tasker.Task.Succeeded"));
    assert!(!end(12, "Node.Action.Failed"));
    assert!(!cancelled_task_end(&state, 6, "Tasker.Task.Failed", r#"{"task_id":12}"#), "another token's");
    // maa_get_task_status: explicit results, not Failed for the cancelled one.
    assert!(matches!(task_status(&state, A, 11), Some(TaskStatus::Succeeded)));
    assert!(matches!(task_status(&state, A, 12), Some(TaskStatus::Cancelled)));
    tasker.gate.store(true, Ordering::SeqCst);
    wait_for_idle_and(&state, &events, "task-stopped");
    assert!(matches!(task_status(&state, A, 12), Some(TaskStatus::Cancelled)));
    // The next batch replaces the cancellation.
    let (result, _) = claim(&state, A).unwrap().commit(handles(None, &events), |_| Ok(vec![(31, "c".into())]));
    assert!(result.is_ok());
    assert!(!cancelled_task_end(&state, 7, "Tasker.Task.Failed", r#"{"task_id":12}"#));
    stop_if_busy(&state, A);
    wait_for_idle(&state);
    // The forwarding check sits in the tasker sink in front of the UI event.
    let source = include_str!("../android_run.rs");
    assert!(source.contains("let forward = !cancelled_task_end(&sink_state, token, msg, detail);"));
}

#[test]
fn the_slots_launch_details_go_to_the_agent_log_not_the_client_log() {
    let source = include_str!("../android_run.rs");
    let spawn = &source[source.find("fn spawn_agent(").unwrap()..];
    let spawn = &spawn[..spawn.find("\n}\n").unwrap()];
    // The client log (info!/warn! → debug/mxu-tauri.log) gets the pid only; the arguments go to the agent log.
    for line in spawn.lines().filter(|line| line.contains("info!(") || line.contains("warn!(")) {
        assert!(!line.contains("args") && !line.contains("launch."), "{}", line);
    }
    assert!(spawn.contains("append_agent_log(\n        &log_path,\n        &log_file,\n        \"launch\","));
    // append_agent_log writes UTF-8 lines under the agent log directory.
    let dir = temp_dir();
    let path = crate::commands::android_input::agent_log_dir(&dir).join("agent-1.log");
    let file = Mutex::new(None);
    append_agent_log(&path, &file, "launch", "python [\"./agent/main.py\", \"socket\"] in /x\n");
    drop(file);
    let text = std::fs::read_to_string(&path).unwrap();
    assert!(text.ends_with("[launch] python [\"./agent/main.py\", \"socket\"] in /x\n"), "{}", text);
}

#[test]
fn an_agent_that_exits_mid_run_ends_the_run_failed_and_frees_the_slot() {
    let _serial = serial();
    let (state, dir, counts) = counted_state();
    let events = Arc::new(Recorded::default());
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    let release = dir.join("release");
    let child = released_agent(&release);
    let (result, _) = claimed.commit(handles(Some(child), &events), |instance| {
        let run = &mut instance.task_run_state;
        run.pending_task_ids = vec![11];
        run.mappings.insert(11, "x".into());
        run.statuses.insert("x".into(), "pending".into());
        Ok(vec![(11, "a".into())])
    });
    assert_eq!(result, Ok(vec![11]));
    spawn_run_watch(Arc::clone(&state), token);
    apply_task_event(&state, token, "Tasker.Task.Starting", r#"{"task_id":11}"#);
    std::thread::sleep(Duration::from_millis(50));
    assert_eq!(state.android_run.phase(), Phase::Running { token, instance_id: A.into() });
    write(&release, ""); // the agent dies with the task's reply outstanding
    wait_for_idle_and(&state, &events, "tasks-completed");
    assert_eq!(status(&state, "x"), "failed");
    assert_eq!(overall(&state).as_deref(), Some("Failed"));
    assert!(events.kinds().iter().any(|kind| kind.starts_with(&format!("message: {}：", AGENT_DIED))));
    assert!(events.kinds().contains(&"retire 11".to_string()));
    // The slot, the device lock and the App Nap guard are free: a second start claims.
    assert_eq!(counts(), (1, 1));
    drop(claim(&state, A).unwrap());

    // A marker left by the dead agent stays for the next recovery boundary.
    let (state, dir) = self::state();
    let events = Arc::new(Recorded::default());
    let claimed = claim(&state, A).unwrap();
    let token = claimed.token;
    let child = std::process::Command::new("sh").arg("-c").arg("exit 9").spawn().unwrap();
    let (result, _) = claimed.commit(handles(Some(child), &events), |_| Ok(vec![(11, "a".into())]));
    assert!(result.is_ok());
    write(&marker(&dir), "{}\n");
    spawn_run_watch(Arc::clone(&state), token);
    wait_for_idle_and(&state, &events, "tasks-completed");
    assert!(events.kinds().iter().any(|kind| kind.contains(AGENT_DIED) && kind.contains('9')), "{:?}", events.kinds());
    assert!(marker(&dir).exists());
    // The slot is idle, but the contact may still be down: no Adb preview or one-shot capture (narrow review, 1).
    use crate::commands::maa_core::post_screencap_impl;
    assert!(matches!(screencap_gate(&state, A, true), ScreencapGate::Unconfirmed));
    assert!(matches!(screencap_gate(&state, B, true), ScreencapGate::Unconfirmed));
    assert_eq!(post_screencap_impl(&state, A).err().as_deref(), Some(TOUCH_UNCONFIRMED));
    assert_eq!(in_flight(&state), 0);
    // A MacOS (or Win32) instance is never affected.
    for desktop in [M, W] {
        assert!(matches!(screencap_gate(&state, desktop, true), ScreencapGate::Free));
        assert_eq!(post_screencap_impl(&state, desktop).err().as_deref(), Some("Controller not connected"));
    }
    // No new Android start and no Adb connection either (narrow review 2): nothing is taken.
    assert_eq!(claim(&state, A).err().as_deref(), Some(START_UNCONFIRMED));
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert!(crate::commands::android_input::take_device_lock(&dir.join("maanikki-android.lock")).unwrap().is_some());
    assert_eq!(enter_connect(&state, A, adb()).err().as_deref(), Some(CONNECT_UNCONFIRMED));
    assert_eq!(enter_connect(&state, "new", adb()).err().as_deref(), Some(CONNECT_UNCONFIRMED));
    assert_eq!(state.android_run.connecting(A), 0);
    for (desktop, config) in [(M, macos()), (W, win32()), ("new", macos())] {
        assert!(enter_connect(&state, desktop, config).is_ok(), "{}", desktop);
    }
    // The recovery boundary removes the marker: Adb capture, connections and starts are admitted again.
    std::fs::remove_file(marker(&dir)).unwrap();
    assert!(enter_connect(&state, A, adb()).is_ok());
    drop(claim(&state, A).unwrap());
    let admitted = screencap_gate(&state, A, true);
    assert!(matches!(admitted, ScreencapGate::Pass(_)));
    drop(admitted);
    assert_eq!(post_screencap_impl(&state, A).err().as_deref(), Some("Controller not connected"));

    // A run that ends normally stops its watch (nothing happens after it).
    let (state, _dir) = self::state();
    let events = Arc::new(Recorded::default());
    running(&state, 3, Some(sleeper("30")), &events);
    spawn_run_watch(Arc::clone(&state), 3);
    apply_task_event(&state, 3, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    let (_, job) = apply_task_event(&state, 3, "Tasker.Task.Succeeded", r#"{"task_id":12}"#);
    job.unwrap().run();
    assert_eq!(overall(&state).as_deref(), Some("Succeeded"));
    assert!(!events.kinds().iter().any(|kind| kind.contains(AGENT_DIED)));
}

// ----------------------------------------------------------------------------
// The process activity (App Nap off) of a run
// ----------------------------------------------------------------------------

struct CountedActivity(Arc<AtomicU64>);

impl Drop for CountedActivity {
    fn drop(&mut self) {
        self.0.fetch_add(1, Ordering::SeqCst);
    }
}

/// A state whose slot counts the activities it begins and ends, as (begun, ended).
fn counted_state() -> (Arc<MaaState>, PathBuf, impl Fn() -> (u64, u64)) {
    let begun = Arc::new(AtomicU64::new(0));
    let ended = Arc::new(AtomicU64::new(0));
    let (b, e) = (Arc::clone(&begun), Arc::clone(&ended));
    let (state, dir) = state_with(temp_dir(), move |slot| {
        slot.with_activity(Arc::new(move || {
            b.fetch_add(1, Ordering::SeqCst);
            Box::new(CountedActivity(Arc::clone(&e))) as activity::Activity
        }))
    });
    (state, dir, move || (begun.load(Ordering::SeqCst), ended.load(Ordering::SeqCst)))
}

#[test]
fn a_run_holds_the_process_activity_from_its_claim_to_its_retirement() {
    let _serial = serial();
    let (state, dir, counts) = counted_state();
    let events = Arc::new(Recorded::default());

    // A refused start begins none, and Win32 and MacOS instances never claim the slot.
    assert_eq!(claim(&state, W).err().as_deref(), Some(NOT_CONNECTED));
    assert_eq!(claim(&state, M).err().as_deref(), Some(NOT_CONNECTED));
    let holder = hold_lock(&dir);
    assert_eq!(claim(&state, A).err().as_deref(), Some(OWNER_LOCK_BUSY));
    drop(holder);
    assert_eq!(counts(), (0, 0));

    // A start that fails before the agent ends it when it gives the slot back.
    let claimed = claim(&state, A).unwrap();
    assert!(state.android_run.holds_activity());
    assert_eq!(counts(), (1, 0));
    drop(claimed);
    assert_eq!((counts(), state.android_run.holds_activity()), ((1, 1), false));

    // A committed run holds it while running and through the stop's finishing, until the slot is idle.
    let claimed = claim(&state, A).unwrap();
    let (result, job) = claimed.commit(handles(Some(sleeper("0.2")), &events), |_| Ok(vec![(11, "a".into())]));
    assert!(result.is_ok() && job.is_none());
    assert_eq!(counts(), (2, 1));
    assert_eq!(stop_if_busy(&state, A), Some(Ok(())));
    wait_for_idle(&state);
    assert_eq!((counts(), state.android_run.holds_activity()), ((2, 2), false));

    // A failed post finishes the run, and the finishing ends it.
    let (result, job) = claim(&state, A).unwrap().commit(handles(None, &events), |_| Err("post failed".to_string()));
    assert!(result.is_err());
    assert_eq!(counts(), (3, 2));
    job.unwrap().run();
    assert_eq!((state.android_run.phase(), counts()), (Phase::Idle, (3, 3)));

    // owner.lock still held after the agent exited: the slot stays Finishing, but the run's handles are released and
    // the activity ends with them; the next start begins a new one.
    let holder = hold_lock(&dir);
    running(&state, 40, None, &events);
    lock(&state.android_run.inner).activity = Some((state.android_run.begin_activity)());
    finishing_job(&state, 40).run();
    assert_eq!(state.android_run.phase(), Phase::Finishing { token: 40, instance_id: A.into(), released: true });
    assert_eq!((counts(), state.android_run.holds_activity()), ((4, 4), false));
    drop(holder);
    drop(claim(&state, A).unwrap());
    assert_eq!(counts(), (5, 5));

    // A start that panics while it holds the claim ends it while unwinding.
    let panicking = Arc::clone(&state);
    assert!(std::thread::spawn(move || {
        let _claimed = claim(&panicking, A).unwrap();
        panic!("start failed");
    })
    .join()
    .is_err());
    assert_eq!((state.android_run.phase(), counts()), (Phase::Idle, (6, 6)));
}


// ============================================================================
// The framework's own frames of Android entries in debug/on_error (framework_frames)
// ============================================================================

const FRAME: &str = "2026.12.07-10.45.52.640_MaaNikki_Android_MonthlyPass.png";
const DESKTOP_FRAME: &str = "2026.12.07-10.45.52.640_MaaNikki_DailyTasks.png";

fn on_error(dir: &Path) -> PathBuf {
    let folder = super::framework_frames::on_error_dir(dir);
    std::fs::create_dir_all(&folder).unwrap();
    folder
}

/// A file at `path` whose modification time is `age` in the past.
fn aged(path: &Path, age: Duration) {
    write(path, "x");
    let file = std::fs::OpenOptions::new().write(true).open(path).unwrap();
    file.set_modified(SystemTime::now() - age).unwrap();
}

#[test]
fn only_android_entry_frame_names_match() {
    use super::framework_frames::is_android_frame_name as matches;
    for name in [FRAME, "2026.01.02-03.04.05.006_MaaNikki_Android_Check.png", "0000.00.00-00.00.00.000_MaaNikki_Android_x_9.png"] {
        assert!(matches(name), "{}", name);
    }
    for name in [
        DESKTOP_FRAME,
        "2026.12.07-10.45.52.640_MaaNikki_Android_.png",
        "2026.12.07-10.45.52.640_MaaNikki_Android_MonthlyPass.jpg",
        "2026.12.07-10.45.52.640_MaaNikki_Android_MonthlyPass.png.tmp",
        "2026.12.07-10.45.52_MaaNikki_Android_MonthlyPass.png",
        "x2026.12.07-10.45.52.640_MaaNikki_Android_MonthlyPass.png",
        "2026.12.07-10.45.52.640-MaaNikki_Android_MonthlyPass.png",
        "2026.12.07-10.45.52.640_MaaNikki_Android_Mon/thly.png",
        "2026.12.07-10.45.52.640_MaaNikki_Android_..png",
        "2026.12.07-10.45.52.640_MaaNikki_Android_月卡.png",
        "2026.12.07-10.45.5a.640_MaaNikki_Android_MonthlyPass.png",
        "maafw.log",
        "",
    ] {
        assert!(!matches(name), "{}", name);
    }
}

#[test]
fn a_sweep_removes_only_android_entry_frames_directly_in_on_error() {
    let dir = temp_dir();
    let folder = on_error(&dir);
    let outside = dir.join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    write(&outside.join(FRAME), "x"); // a symlink's target, outside the folder
    for name in [FRAME, "2026.12.07-10.46.22.614_MaaNikki_Android_RedeemCodes.png", DESKTOP_FRAME, "notes.txt"] {
        write(&folder.join(name), "x");
    }
    std::os::unix::fs::symlink(outside.join(FRAME), folder.join("2026.12.07-10.47.00.000_MaaNikki_Android_Dig.png"))
        .unwrap();
    std::fs::create_dir_all(folder.join("2026.12.07-10.47.01.000_MaaNikki_Android_Realm.png")).unwrap(); // a folder
    write(&dir.join("debug").join(FRAME), "x"); // elsewhere in debug/
    std::fs::create_dir_all(dir.join("debug").join("vision")).unwrap();
    write(&dir.join("debug").join("vision").join(FRAME), "x");
    write(&dir.join("debug").join("maafw.log"), "x");
    let swept = super::framework_frames::sweep(&dir, None);
    assert_eq!(swept, super::framework_frames::Swept { removed: 2, failed: 0 });
    let mut left: Vec<String> =
        std::fs::read_dir(&folder).unwrap().map(|e| e.unwrap().file_name().into_string().unwrap()).collect();
    left.sort();
    assert_eq!(
        left,
        [
            DESKTOP_FRAME,
            "2026.12.07-10.47.00.000_MaaNikki_Android_Dig.png",
            "2026.12.07-10.47.01.000_MaaNikki_Android_Realm.png",
            "notes.txt"
        ]
    );
    assert!(outside.join(FRAME).is_file(), "a symlink's target is never removed");
    for kept in [dir.join("debug").join(FRAME), dir.join("debug").join("vision").join(FRAME), dir.join("debug").join("maafw.log")] {
        assert!(kept.is_file(), "{}", kept.display());
    }
}

#[test]
fn a_sweep_with_a_start_time_leaves_older_frames_and_a_missing_folder_is_nothing() {
    let dir = temp_dir();
    assert_eq!(super::framework_frames::sweep(&dir, None), super::framework_frames::Swept::default());
    let folder = on_error(&dir);
    let old = folder.join("2026.12.06-10.00.00.000_MaaNikki_Android_Mailbox.png");
    aged(&old, Duration::from_secs(3600));
    let start = SystemTime::now() - Duration::from_secs(5);
    write(&folder.join(FRAME), "x");
    assert_eq!(super::framework_frames::sweep(&dir, Some(start)).removed, 1);
    assert!(old.is_file(), "an earlier run's frame is left for the next start's sweep");
    assert!(!folder.join(FRAME).exists());
    assert_eq!(super::framework_frames::sweep(&dir, None).removed, 1); // the start's sweep: any age
    assert!(!old.exists());
}

#[test]
fn a_symlinked_debug_or_on_error_folder_is_not_entered() {
    for linked in ["debug", "on_error"] {
        let dir = temp_dir();
        let elsewhere = dir.join("elsewhere");
        std::fs::create_dir_all(&elsewhere).unwrap();
        write(&elsewhere.join(FRAME), "x");
        if linked == "debug" {
            std::os::unix::fs::symlink(&elsewhere, dir.join("debug")).unwrap();
        } else {
            std::fs::create_dir_all(dir.join("debug")).unwrap();
            std::os::unix::fs::symlink(&elsewhere, dir.join("debug").join("on_error")).unwrap();
        }
        assert_eq!(super::framework_frames::sweep(&dir, None), super::framework_frames::Swept::default(), "{}", linked);
        assert!(elsewhere.join(FRAME).is_file(), "{}", linked);
    }
}

#[test]
fn a_frame_that_cannot_be_removed_is_counted_and_the_sweep_goes_on() {
    use std::os::unix::fs::PermissionsExt;
    let dir = temp_dir();
    let folder = on_error(&dir);
    write(&folder.join(FRAME), "x");
    std::fs::set_permissions(&folder, std::fs::Permissions::from_mode(0o555)).unwrap();
    let swept = super::framework_frames::sweep(&dir, None);
    std::fs::set_permissions(&folder, std::fs::Permissions::from_mode(0o755)).unwrap();
    assert_eq!(swept, super::framework_frames::Swept { removed: 0, failed: 1 });
    assert!(folder.join(FRAME).is_file());
}

/// Frames of this run (an Android one and a desktop one) and an Android one of an earlier run, in the slot's data
/// directory; returns (this run's Android frame, the desktop frame, the earlier one).
fn frames_of_a_run(state: &MaaState) -> (PathBuf, PathBuf, PathBuf) {
    let folder = on_error(&state.android_run.data_dir().unwrap());
    let earlier = folder.join("2026.12.06-10.00.00.000_MaaNikki_Android_Mailbox.png");
    aged(&earlier, Duration::from_secs(3600));
    std::thread::sleep(Duration::from_millis(20));
    let (android, desktop) = (folder.join(FRAME), folder.join(DESKTOP_FRAME));
    write(&android, "x");
    write(&desktop, "x");
    (android, desktop, earlier)
}

fn assert_swept((android, desktop, earlier): &(PathBuf, PathBuf, PathBuf)) {
    assert!(!android.exists(), "this run's Android frame is deleted");
    assert!(desktop.is_file(), "a desktop entry's frame stays");
    assert!(earlier.is_file(), "an earlier run's frame is the next start's");
}

#[test]
fn every_end_of_a_run_deletes_its_android_frames() {
    let _serial = serial();
    // finished: the last task's callback
    let (state, _dir) = state();
    let events = Arc::new(Recorded::default());
    running(&state, 7, None, &events);
    let files = frames_of_a_run(&state);
    apply_task_event(&state, 7, "Tasker.Task.Succeeded", r#"{"task_id":11}"#);
    let (_, job) = apply_task_event(&state, 7, "Tasker.Task.Failed", r#"{"task_id":12}"#);
    job.unwrap().run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert_swept(&files);
    // failed: the framework's own post_stop
    let (state, _dir) = self::state();
    running(&state, 5, None, &events);
    let files = frames_of_a_run(&state);
    let (applied, job) =
        apply_task_event(&state, 5, "Tasker.Task.Succeeded", r#"{"task_id":0,"entry":"MaaTaskerPostStop"}"#);
    assert_eq!(applied, Applied::Aborted);
    job.unwrap().run();
    assert_swept(&files);
    // stopped: the user's stop
    let (state, _dir) = self::state();
    running(&state, 9, None, &events);
    let files = frames_of_a_run(&state);
    finishing_job(&state, 9).run();
    assert_eq!(state.android_run.phase(), Phase::Idle);
    assert_swept(&files);
    // a start that posted nothing finishes through the same worker
    let (state, _dir) = self::state();
    let claimed = claim(&state, A).unwrap();
    std::thread::sleep(Duration::from_millis(20));
    let files = frames_of_a_run(&state);
    let (_, job) = claimed.commit(handles(None, &events), |_| Ok(vec![]));
    job.unwrap().run();
    assert_swept(&files);
    // quitting the client
    let (state, _dir) = self::state();
    running(&state, 3, None, &events);
    let files = frames_of_a_run(&state);
    kill_on_exit(&state);
    wait_for_idle(&state);
    assert_swept(&files);
}

#[test]
fn the_start_sweeps_earlier_runs_frames_before_anything_else_and_the_finish_only_its_own() {
    let source = std::fs::read_to_string(repo().join("client/src-tauri/src/commands/android_run.rs")).unwrap();
    let start = source.find("async fn start_owned(").unwrap();
    let sweep = start + source[start..].find("framework_frames::sweep(&data_dir, None);").unwrap();
    let resource = start + source[start..].find("load_run_resource(&install_dir)").unwrap();
    assert!(sweep < resource, "the leftovers go before the run loads anything");
    let finish = source.find("pub(crate) fn run(self) {").unwrap();
    let dropped = finish + source[finish..].find("drop(tasker);").unwrap();
    let own = finish + source[finish..].find("framework_frames::sweep(dir, Some(at));").unwrap();
    assert!(dropped < own, "the run's own frames go once its Tasker is gone");
    let quit = source.find("pub fn kill_on_exit(").unwrap();
    assert!(source[quit..].contains("framework_frames::sweep(&dir, Some(at));"), "quitting sweeps too");
    assert_eq!(source.matches("framework_frames::sweep(").count(), 3);
    // start_owned's own Tasker handle goes before the finishing worker is spawned (the worker's drop is the last)
    let commit = start + source[start..].find("let (result, job) = claim.commit(").unwrap();
    let own_drop = commit + source[commit..].find("drop(tasker);").unwrap();
    let spawned = commit + source[commit..].find("job.spawn();").unwrap();
    assert!(own_drop < spawned);
}

#[test]
fn quitting_deletes_the_runs_android_frames_even_while_the_worker_is_held() {
    let _serial = serial();
    let (state, dir) = state();
    let events = Arc::new(Recorded::default());
    let tasker = FakeTasker::new(true, marker(&dir));
    tasker.gate.store(false, Ordering::SeqCst); // the finishing worker is held at its first step
    running_with(&state, 4, None, &events, &tasker);
    let files = frames_of_a_run(&state);
    kill_on_exit(&state); // returns after exit_wait with the worker still held (nothing settled)
    assert!(matches!(state.android_run.phase(), Phase::Finishing { token: 4, .. }));
    assert_swept(&files);
    tasker.gate.store(true, Ordering::SeqCst);
    wait_for_idle(&state);
}

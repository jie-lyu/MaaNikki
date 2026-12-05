//! The Android data-root layout and the file handshakes the client shares with the agent (agent/android/device.py)
//! and the headless runner (scripts/android/runner.py). Compiled on macOS only (docs/android-on-upstream-design.md
//! 1.3 row 2): on every other host this module does not exist, so Windows builds upstream's code unchanged.
//!
//! - `config/android-input/owner.lock`: the agent takes an exclusive flock on it before its first touch and keeps it
//!   until its process exits. The client only tests it (take, release at once): a run starts, and a finished run's
//!   slot returns to Idle, only while nobody holds it.
//! - `config/android-input/touch.json`: created exclusively by the agent before each touch and removed once the
//!   device confirmed the release. One left behind means a touch was never confirmed; the agent refuses all input
//!   while it exists. The client removes it at startup (the recovery boundary), under owner.lock only.
//! - `config/android-input/stop.request`: written atomically by whoever stops a run before it waits for touch.json to
//!   go; the agent sends nothing once it sees it after reserving a touch. The next start removes a stale one.
//! - `logs/android/agent/`: the agent process's stdout and stderr (the run slot's own launcher), never upstream's
//!   `debug/` tree, which the desktop diagnostic collector walks.
//! - `/tmp/maanikki-android.lock`: the host-unique device lock (design 3.2), held by whoever starts an Android run
//!   (the client's run slot, the runner) for the whole run, never by the agent. Never under TMPDIR or the data root.
//!
//! The relative paths are the agent's constants in agent/android/device.py; a test reads that file so the two
//! cannot drift (android_run/tests.rs, `the_data_root_layout_is_the_agents`).

use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};

/// `config/android-input` under the data directory (device.py ANDROID_INPUT_DIR).
pub const ANDROID_INPUT_DIR: [&str; 2] = ["config", "android-input"];
/// device.py OWNER_LOCK.
pub const OWNER_LOCK: &str = "owner.lock";
/// device.py TOUCH_MARKER.
pub const TOUCH_MARKER: &str = "touch.json";
/// device.py STOP_REQUEST.
pub const STOP_REQUEST: &str = "stop.request";
/// `logs/android` under the data directory (device.py ANDROID_OUTPUT_DIR).
pub const ANDROID_OUTPUT_DIR: [&str; 2] = ["logs", "android"];
/// The agent's stdout and stderr, under ANDROID_OUTPUT_DIR (device.py AGENT_LOG_DIR).
pub const AGENT_LOG_DIR: &str = "agent";
/// The host-unique Android device lock (device.py DEVICE_LOCK_PATH).
pub const DEVICE_LOCK_PATH: &str = "/tmp/maanikki-android.lock";

/// `<data>/config/android-input`.
pub fn input_dir(data_dir: &Path) -> PathBuf {
    ANDROID_INPUT_DIR.iter().fold(data_dir.to_path_buf(), |path, part| path.join(part))
}

/// `<data>/logs/android/agent`.
pub fn agent_log_dir(data_dir: &Path) -> PathBuf {
    ANDROID_OUTPUT_DIR.iter().fold(data_dir.to_path_buf(), |path, part| path.join(part)).join(AGENT_LOG_DIR)
}

/// The outcome of the startup cleanup.
#[derive(Debug, PartialEq, Eq)]
pub enum ClearOutcome {
    /// No marker was left.
    NoMarker,
    /// The marker of an unconfirmed touch was removed.
    Cleared,
    /// An agent holds owner.lock: nothing was removed.
    Busy,
    /// The directory or the lock could not be checked, or the marker not removed (the reason).
    Failed(String),
}

/// Takes an exclusive, non-blocking flock on `path` (created if missing, never removed): Ok(Some(file)) holds it
/// until the file is dropped, Ok(None) when someone else holds it.
fn try_flock(path: &Path) -> Result<Option<std::fs::File>, String> {
    let file = std::fs::OpenOptions::new()
        .read(true)
        .append(true)
        .create(true)
        .open(path)
        .map_err(|e| format!("无法打开 {}：{}", path.display(), e))?;
    // SAFETY: flock on a file descriptor owned by `file` for the duration of the call.
    let rc = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
    if rc == 0 {
        return Ok(Some(file));
    }
    let error = std::io::Error::last_os_error();
    if error.raw_os_error() == Some(libc::EWOULDBLOCK) {
        Ok(None)
    } else {
        Err(format!("无法锁定 {}：{}", path.display(), error))
    }
}

/// The recovery boundary: removes touch.json under owner.lock (taken without blocking). Not taken: an agent still
/// drives the emulator, nothing is removed. A missing directory has nothing to clear and nothing is created.
pub fn clear_touch_marker(dir: &Path) -> ClearOutcome {
    match dir.try_exists() {
        Ok(true) => {}
        Ok(false) => return ClearOutcome::NoMarker,
        Err(e) => return ClearOutcome::Failed(format!("无法检查 {}：{}", dir.display(), e)),
    }
    let _held = match try_flock(&dir.join(OWNER_LOCK)) {
        Ok(Some(file)) => file,
        Ok(None) => return ClearOutcome::Busy,
        Err(e) => return ClearOutcome::Failed(e),
    };
    match std::fs::remove_file(dir.join(TOUCH_MARKER)) {
        Ok(()) => ClearOutcome::Cleared,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => ClearOutcome::NoMarker,
        Err(e) => ClearOutcome::Failed(format!("无法删除 {}：{}", TOUCH_MARKER, e)),
    }
}

/// Called once at startup with the client's own data directory (lib.rs), before any task can start.
pub fn clear_at_startup(data_dir: &Path) {
    match clear_touch_marker(&input_dir(data_dir)) {
        ClearOutcome::Cleared => log::warn!("[android_input] removed the marker of an Android touch whose release was never confirmed"),
        ClearOutcome::Busy => log::warn!("[android_input] an agent still holds owner.lock; the touch marker was left alone"),
        ClearOutcome::Failed(reason) => log::warn!("[android_input] could not clear the Android touch marker: {}", reason),
        ClearOutcome::NoMarker => {}
    }
}

/// Whether owner.lock can be taken right now (taken and released at once). A missing directory means nobody holds it
/// and nothing is created.
pub fn owner_lock_free(dir: &Path) -> Result<bool, String> {
    match dir.try_exists() {
        Ok(true) => {}
        Ok(false) => return Ok(true),
        Err(e) => return Err(format!("无法检查 {}：{}", dir.display(), e)),
    }
    try_flock(&dir.join(OWNER_LOCK)).map(|held| held.is_some())
}

/// Writes stop.request atomically (staging file, then rename), creating the directory if needed.
pub fn write_stop_request(dir: &Path) -> Result<(), String> {
    std::fs::create_dir_all(dir).map_err(|e| format!("无法创建 {}：{}", dir.display(), e))?;
    let staging = dir.join(format!("{}.{}.tmp", STOP_REQUEST, std::process::id()));
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or_default();
    let payload = format!("{{\"pid\":{},\"time_ns\":{}}}\n", std::process::id(), nanos);
    std::fs::write(&staging, payload.as_bytes()).map_err(|e| format!("无法写入停止请求：{}", e))?;
    std::fs::rename(&staging, dir.join(STOP_REQUEST)).map_err(|e| {
        let _ = std::fs::remove_file(&staging);
        format!("无法写入停止请求：{}", e)
    })
}

/// Removes a stop request left by an earlier run (the caller guarantees no agent of this data directory runs).
pub fn clear_stop_request(dir: &Path) -> Result<(), String> {
    match std::fs::remove_file(dir.join(STOP_REQUEST)) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(format!("无法清除上一轮的停止请求：{}", e)),
    }
}

/// Whether a touch is reserved and not yet confirmed (touch.json exists). Unreadable counts as reserved.
pub fn touch_reserved(dir: &Path) -> bool {
    !matches!(std::fs::symlink_metadata(dir.join(TOUCH_MARKER)), Err(e) if e.kind() == std::io::ErrorKind::NotFound)
}

/// Takes the host-unique device lock at `path` without blocking: Ok(Some(file)) holds it until the file is dropped;
/// Ok(None) when another process (or another open handle) holds it. The lock file is never removed.
pub fn take_device_lock(path: &Path) -> Result<Option<std::fs::File>, String> {
    try_flock(path)
}

/// Unit tests that take flocks or spawn processes run one at a time.
#[cfg(test)]
pub(crate) fn serial_fd_tests() -> std::sync::MutexGuard<'static, ()> {
    static SERIAL: std::sync::Mutex<()> = std::sync::Mutex::new(());
    SERIAL.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("maanikki-android-input-{}-{}", name, std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn hold(path: &Path) -> std::fs::File {
        try_flock(path).unwrap().expect("free")
    }

    #[test]
    fn the_layout_helpers_join_the_relative_paths() {
        let root = Path::new("data");
        assert_eq!(input_dir(root), root.join("config").join("android-input"));
        assert_eq!(agent_log_dir(root), root.join("logs").join("android").join("agent"));
    }

    #[test]
    fn a_left_marker_is_cleared_and_the_lock_file_kept() {
        let _serial = serial_fd_tests();
        let dir = temp_dir("clear");
        std::fs::write(dir.join(TOUCH_MARKER), "{}\n").unwrap();
        assert_eq!(clear_touch_marker(&dir), ClearOutcome::Cleared);
        assert!(!dir.join(TOUCH_MARKER).exists());
        assert!(dir.join(OWNER_LOCK).exists());
        assert_eq!(clear_touch_marker(&dir), ClearOutcome::NoMarker);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_marker_is_kept_while_an_agent_holds_the_lock() {
        let _serial = serial_fd_tests();
        let dir = temp_dir("busy");
        std::fs::write(dir.join(TOUCH_MARKER), "{}\n").unwrap();
        // flock locks belong to the open file description, so this conflicts even within one process.
        let holder = hold(&dir.join(OWNER_LOCK));
        assert_eq!(clear_touch_marker(&dir), ClearOutcome::Busy);
        assert!(dir.join(TOUCH_MARKER).exists());
        drop(holder);
        assert_eq!(clear_touch_marker(&dir), ClearOutcome::Cleared);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_startup_cleanup_touches_only_this_data_directory() {
        let _serial = serial_fd_tests();
        let root = temp_dir("startup");
        let mine = root.join("mine");
        let other = root.join("other");
        for data in [&mine, &other] {
            std::fs::create_dir_all(input_dir(data)).unwrap();
            std::fs::write(input_dir(data).join(TOUCH_MARKER), "{}\n").unwrap();
        }
        clear_at_startup(&mine);
        assert!(!input_dir(&mine).join(TOUCH_MARKER).exists());
        assert!(input_dir(&other).join(TOUCH_MARKER).exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn an_unreadable_directory_is_reported_not_taken_as_empty() {
        use std::os::unix::fs::PermissionsExt;
        let root = temp_dir("denied");
        let dir = input_dir(&root);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join(TOUCH_MARKER), "{}\n").unwrap();
        std::fs::set_permissions(root.join("config"), std::fs::Permissions::from_mode(0o000)).unwrap();
        let outcome = clear_touch_marker(&dir);
        std::fs::set_permissions(root.join("config"), std::fs::Permissions::from_mode(0o755)).unwrap();
        assert!(matches!(outcome, ClearOutcome::Failed(_)), "{:?}", outcome);
        assert!(dir.join(TOUCH_MARKER).exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn the_owner_lock_is_free_only_while_no_one_holds_it() {
        let _serial = serial_fd_tests();
        let dir = temp_dir("free");
        assert_eq!(owner_lock_free(&dir.join("missing")), Ok(true));
        assert!(!dir.join("missing").exists()); // nothing is created
        assert_eq!(owner_lock_free(&dir), Ok(true));
        let holder = hold(&dir.join(OWNER_LOCK));
        assert_eq!(owner_lock_free(&dir), Ok(false));
        drop(holder);
        assert_eq!(owner_lock_free(&dir), Ok(true));
        assert_eq!(owner_lock_free(&dir), Ok(true)); // the check itself does not keep the lock
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_device_lock_is_exclusive_and_its_file_is_kept() {
        let _serial = serial_fd_tests();
        let dir = temp_dir("device");
        let path = dir.join("maanikki-android.lock");
        let held = take_device_lock(&path).unwrap().expect("free at first");
        // A second handle (as another process would open it) is refused.
        assert!(take_device_lock(&path).unwrap().is_none());
        drop(held);
        let again = take_device_lock(&path).unwrap();
        assert!(again.is_some());
        drop(again);
        assert!(path.exists()); // never removed
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_stop_request_is_written_whole_and_cleared() {
        let _serial = serial_fd_tests();
        let root = temp_dir("stop");
        let dir = input_dir(&root);
        assert!(!touch_reserved(&dir)); // no directory, no marker
        write_stop_request(&dir).unwrap();
        let payload = std::fs::read_to_string(dir.join(STOP_REQUEST)).unwrap();
        let parsed: serde_json::Value = serde_json::from_str(payload.trim()).unwrap();
        assert_eq!(parsed["pid"], std::process::id());
        let leftovers: Vec<_> = std::fs::read_dir(&dir)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| entry.file_name().to_string_lossy().ends_with(".tmp"))
            .collect();
        assert!(leftovers.is_empty());
        clear_stop_request(&dir).unwrap();
        assert!(!dir.join(STOP_REQUEST).exists());
        clear_stop_request(&dir).unwrap(); // nothing to clear is fine
        std::fs::write(dir.join(TOUCH_MARKER), "{}\n").unwrap();
        assert!(touch_reserved(&dir));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn no_directory_means_nothing_to_clear() {
        let dir = temp_dir("none").join("android-input");
        assert_eq!(clear_touch_marker(&dir), ClearOutcome::NoMarker);
        assert!(!dir.exists()); // nothing is created
    }
}

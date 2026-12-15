//! The whole frames MaaFramework itself saves in `<data>/debug/on_error/` when an Android entry fails.
//!
//! The run's Tasker lives in this process, so when an entry fails the framework writes the frame it last saw, unmasked,
//! as `<YYYY.MM.DD-hh.mm.ss.mmm>_<entry>.png` into the client's debug folder, which upstream's 「导出日志」 collects. An
//! Android frame shows the game UID (the HUD's bottom-left corner, the 美鸭梨 menu's profile panel); the agent keeps
//! its own copy with both places blacked out and the reason under `logs/android/on_error/`. So these files are
//! deleted, never masked (orchestrator, 2026-12-07): at the end of every Android run the ones this run wrote (not older
//! than its claim), and at the start of every Android run any left over from an earlier one that ended without the
//! cleanup (a crash, a quit). Only files named for a public-prefix Android entry (`MaaNikki_Android_`), only directly
//! in that folder, never through a symlink (the folders and the files themselves), nothing else in `debug/`, never a
//! desktop entry's frame. A file that cannot be removed is logged by name and left; the run's result does not change.

use std::path::{Path, PathBuf};
use std::time::SystemTime;

use log::{info, warn};

/// The entry-name prefix of every Android entry (the client accepts only `PUBLIC_ENTRIES`, all with it).
pub(crate) const ENTRY_PREFIX: &str = "MaaNikki_Android_";

/// `<data>/debug/on_error`: where the framework saves a failed entry's frame (its log folder is `<data>/debug`).
pub(crate) fn on_error_dir(data_dir: &Path) -> PathBuf {
    data_dir.join("debug").join("on_error")
}

/// Whether `name` is a frame the framework saved for an Android entry: exactly
/// `DDDD.DD.DD-DD.DD.DD.DDD_MaaNikki_Android_<A-Za-z0-9_>+.png` (D a digit).
pub(crate) fn is_android_frame_name(name: &str) -> bool {
    const STAMP: &[u8] = b"0000.00.00-00.00.00.000_";
    let Some(rest) = name.strip_suffix(".png") else {
        return false;
    };
    let bytes = rest.as_bytes();
    if bytes.len() <= STAMP.len() {
        return false;
    }
    let stamp_ok = STAMP.iter().zip(bytes).all(|(want, got)| match want {
        b'0' => got.is_ascii_digit(),
        other => got == other,
    });
    let Some(entry) = rest.get(STAMP.len()..) else {
        return false;
    };
    let Some(tail) = entry.strip_prefix(ENTRY_PREFIX) else {
        return false;
    };
    stamp_ok && !tail.is_empty() && tail.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

/// What one sweep did.
#[derive(Debug, Default, PartialEq, Eq)]
pub(crate) struct Swept {
    pub removed: usize,
    pub failed: usize,
}

/// Deletes the Android entries' frames (is_android_frame_name) directly in `on_error_dir(data_dir)`: regular files
/// only (a symlink is left), and with `not_before` only those modified at or after it. Neither `<data>/debug` nor the
/// folder is entered when it is a symlink. Failures are logged (the file name and the error kind) and counted.
pub(crate) fn sweep(data_dir: &Path, not_before: Option<SystemTime>) -> Swept {
    let mut swept = Swept::default();
    let debug = data_dir.join("debug");
    let dir = on_error_dir(data_dir);
    for folder in [&debug, &dir] {
        match std::fs::symlink_metadata(folder) {
            Ok(meta) if meta.file_type().is_dir() => {}
            Ok(_) => {
                warn!("[android_run] framework frames: a debug folder is not a plain folder; nothing removed");
                return swept;
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return swept,
            Err(e) => {
                warn!("[android_run] framework frames: cannot read a debug folder ({:?}); nothing removed", e.kind());
                return swept;
            }
        }
    }
    let entries = match std::fs::read_dir(&dir) {
        Ok(entries) => entries,
        Err(e) => {
            warn!("[android_run] framework frames: cannot list on_error ({:?}); nothing removed", e.kind());
            return swept;
        }
    };
    for entry in entries.flatten() {
        let file_name = entry.file_name();
        let Some(name) = file_name.to_str() else {
            continue;
        };
        if !is_android_frame_name(name) {
            continue;
        }
        let path = entry.path();
        let meta = match std::fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(e) => {
                warn!("[android_run] framework frame {}: cannot read it ({:?}); left", name, e.kind());
                swept.failed += 1;
                continue;
            }
        };
        if !meta.file_type().is_file() {
            continue; // a symlink or anything but a regular file is never followed or removed
        }
        if let Some(start) = not_before {
            match meta.modified() {
                Ok(modified) if modified >= start => {}
                Ok(_) => continue, // older than this run: an earlier run's, for the next start's sweep
                Err(e) => {
                    warn!("[android_run] framework frame {}: no modification time ({:?}); left", name, e.kind());
                    swept.failed += 1;
                    continue;
                }
            }
        }
        match std::fs::remove_file(&path) {
            Ok(()) => swept.removed += 1,
            Err(e) => {
                warn!("[android_run] framework frame {}: cannot remove it ({:?}); left", name, e.kind());
                swept.failed += 1;
            }
        }
    }
    if swept.removed > 0 || swept.failed > 0 {
        info!(
            "[android_run] framework frames of Android entries in debug/on_error: {} removed, {} left",
            swept.removed, swept.failed
        );
    }
    swept
}

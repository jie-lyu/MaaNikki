//! Optional input path for a game running in a second logged-in user's desktop.
//! A CGSession event still goes to the foreground app *in that desktop*.
//! Never use the native controller for input or wake a window with a click here.

use std::collections::BTreeSet;
use std::os::unix::fs::MetadataExt;

use super::{mac, vk_to_mac, INPUT_GLOBAL_EVENT};

fn in_second_account() -> bool {
    let uid = unsafe { libc::geteuid() };
    std::fs::metadata("/dev/console").is_ok_and(|m| uid != 0 && m.uid() != 0 && m.uid() != uid)
}

#[derive(Debug, Clone, Copy)]
pub enum InputMode {
    Native(u64),
    Session { window_id: u32, pid: i32 },
}

impl InputMode {
    pub fn resolve(window_id: u32, method: u64, session: bool) -> Result<Self, String> {
        if !session {
            return Ok(Self::Native(method));
        }
        if method != INPUT_GLOBAL_EVENT {
            return Err("MACOS_SESSION_INPUT: 会话输入需要使用 macOS 的 GlobalEvent 配置。".into());
        }
        if !in_second_account() {
            return Err(
                "MACOS_SESSION_INPUT: 会话输入仅限副账户，请在独立的屏幕共享桌面运行。".into(),
            );
        }
        let pid = mac::window_owner_pid(window_id)
            .ok_or("MACOS_SESSION_INPUT: 无法确认游戏窗口所属进程。")?;
        Ok(Self::Session { window_id, pid })
    }

    pub fn native_method(self) -> u64 {
        match self {
            Self::Native(method) => method,
            Self::Session { .. } => 0, // MaaMacOSInputMethod_None: capture only
        }
    }

    pub fn is_session(self) -> bool {
        matches!(self, Self::Session { .. })
    }

    /// Check immediately before each new input, including every scroll phase.
    /// Paired releases must still be possible after a loss of focus.
    pub fn accepts(self, point: Option<(f64, f64)>) -> bool {
        let Self::Session { window_id, pid } = self else {
            return true;
        };
        in_second_account()
            && mac::can_post()
            && mac::window_owner_pid(window_id) == Some(pid)
            && mac::frontmost_pid() == Some(pid)
            && point
                .or_else(|| {
                    mac::window_bounds(window_id).map(|(x, y, w, h)| (x + w / 2.0, y + h / 2.0))
                })
                .is_some_and(|(x, y)| mac::window_at(x, y) == Some(window_id))
    }
}

/// Only the session path overrides flags. Never import the console user's modifiers.
#[derive(Clone, Copy)]
pub struct Route {
    pub mode: InputMode,
    pub flags: u64,
}

const CG_SESSION_EVENT_TAP: u32 = 1;
const CG_HID_EVENT_TAP: u32 = 0;
const COMBINED_SESSION_STATE: i32 = 0;
const HID_SYSTEM_STATE: i32 = 1;

impl Route {
    pub fn tap(self) -> u32 {
        if self.mode.is_session() {
            CG_SESSION_EVENT_TAP
        } else {
            CG_HID_EVENT_TAP
        }
    }

    pub fn source(self) -> i32 {
        if self.mode.is_session() {
            COMBINED_SESSION_STATE
        } else {
            HID_SYSTEM_STATE
        }
    }
}

#[derive(Debug, Clone, Copy, Eq, PartialEq, Ord, PartialOrd)]
pub enum Press {
    Key(i32),
    Button(i32),
}

impl Press {
    pub fn from_vk(vk: i32) -> Option<Self> {
        // VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, VK_XBUTTON1/2: scene buttons
        // at the current cursor position. A touch_down would move the camera.
        match vk {
            1 | 2 => Some(Self::Button(vk - 1)),
            4..=6 => Some(Self::Button(vk - 2)),
            _ => vk_to_mac(vk).map(Self::Key),
        }
    }

    fn flag(self) -> u64 {
        match self {
            Self::Key(56 | 60) => 1 << 17, // Shift
            Self::Key(59 | 62) => 1 << 18, // Control
            Self::Key(58 | 61) => 1 << 19, // Option
            Self::Key(54 | 55) => 1 << 20, // Command
            _ => 0,
        }
    }
}

#[derive(Default)]
pub struct Presses(BTreeSet<Press>);

impl Presses {
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    pub fn flags(&self) -> u64 {
        self.0.iter().fold(0, |flags, key| flags | key.flag())
    }

    pub fn send(&mut self, key: Press, down: bool, post: impl FnOnce(u64) -> bool) -> bool {
        // Cleanup is idempotent. An unpaired up must never release another app's button.
        if self.0.contains(&key) == down {
            return !down;
        }
        if down {
            self.0.insert(key);
        } else {
            self.0.remove(&key);
        }
        if post(self.flags()) {
            return true;
        }
        // Retain a failed release for a later cleanup attempt.
        if down {
            self.0.remove(&key);
        } else {
            self.0.insert(key);
        }
        false
    }

    pub fn release_all(&mut self, mut post: impl FnMut(Press, u64) -> bool) -> bool {
        let mut ok = true;
        for key in self.0.clone() {
            ok &= self.send(key, false, |flags| post(key, flags));
        }
        ok
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn opt_in_is_strict_and_never_enables_native_input() {
        for method in [0, 1, 2, 3] {
            let native = InputMode::resolve(0, method, false).unwrap();
            assert_eq!(native.native_method(), method);
            if method != INPUT_GLOBAL_EVENT {
                assert!(InputMode::resolve(0, method, true)
                    .unwrap_err()
                    .contains("GlobalEvent"));
            }
        }
        let mode = InputMode::Session {
            window_id: 8,
            pid: 1,
        };
        assert_eq!(mode.native_method(), 0);
        let session = Route { mode, flags: 0 };
        let native = Route {
            mode: InputMode::Native(1),
            flags: 0,
        };
        assert_eq!((session.tap(), session.source()), (1, 0));
        assert_eq!((native.tap(), native.source()), (0, 1));
    }

    #[test]
    fn vk_buttons_and_keyboard_do_not_collide() {
        for (button, vk) in [1, 2, 4, 5, 6].into_iter().enumerate() {
            assert_eq!(Press::from_vk(vk), Some(Press::Button(button as i32)));
        }
        assert_eq!(Press::from_vk(77), Some(Press::Key(46)));
        assert_eq!(Press::from_vk(65), Some(Press::Key(0)));
        assert_eq!(Press::from_vk(3), None);
    }

    #[test]
    fn flags_and_cleanup_follow_successful_posts() {
        let mut keys = Presses::default();
        let shift = Press::Key(56);
        let left = Press::Button(0);
        assert!(!keys.send(shift, true, |_| false));
        assert_eq!(keys.flags(), 0);
        assert!(keys.send(shift, false, |_| panic!("unpaired release")));
        assert!(keys.send(shift, true, |f| f == 1 << 17));
        assert!(!keys.send(shift, true, |_| panic!("double press")));
        assert!(keys.send(left, true, |f| f == 1 << 17));
        assert!(!keys.release_all(|key, _| key != left));
        let mut retry = Vec::new();
        assert!(keys.release_all(|key, flags| {
            retry.push((key, flags));
            true
        }));
        assert_eq!(retry, [(left, 0)]);
        assert!(keys.release_all(|_, _| panic!("double release")));
    }
}

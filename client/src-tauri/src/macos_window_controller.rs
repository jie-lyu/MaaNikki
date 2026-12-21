//! macOS window controller wrapper for Infinity Nikki.
//!
//! MaaFramework's native macOS controller works for screencap, keys, pointer moves,
//! clicks and scrolls, but several things don't match what MaaNikki's resources expect:
//!
//! Session input is opt-in. The inner controller only captures frames in this mode.
//! All keyboard and pointer events use the caller's login session.
//!
//! 1. **Screenshots include more than the game view.**
//!    - Windowed mode: ScreenCaptureKit captures the whole window, title bar included
//!      (e.g. 1280x752 pt = 32 pt title bar + 1280x720 game view).
//!    - Full-screen window mode: the game renders a slightly smaller frame anchored at
//!      the bottom-left (about 0.97x) and the window server stretches it on screen, but
//!      the capture gets the unstretched frame, leaving black bars at the top and right.
//!    This wrapper crops the game view out of every screenshot and maps input
//!    coordinates back to window coordinates, so ROIs and clicks line up again.
//! 2. **The first click after switching from another app is swallowed** by the game
//!    (it only focuses the window). Before a mouse action while another app is
//!    frontmost, GlobalEvent clicks the title bar once (windowed mode).
//! 3. **No relative mouse move** (camera turn) on macOS. Implemented here with
//!    CGEvent mouse-moved events carrying deltas.
//! 4. **The window can move after connecting.** Right after launch the game window jumps
//!    between displays for a few seconds, and the inner controller keeps mapping pointer
//!    moves to the position it saw first (clicks landed ~150 pt low). Pointer moves are
//!    posted here from the window's current bounds instead.
//!
//! Key codes: MaaNikki sends Windows virtual-key codes; the macOS controller expects
//! macOS virtual key codes (kVK_*). They are translated here.

use std::ffi::{c_char, c_void};
use std::sync::Mutex;
use std::thread::sleep;
use std::time::Duration;

use maa_framework::common::ControllerFeature;
use maa_framework::controller::Controller;
use maa_framework::custom_controller::CustomControllerCallback;

#[cfg(test)]
mod queue_test;
mod session;

pub use session::InputMode;
use session::{Press, Presses, Route};

/// Check the CGEvent posting permission used in session mode at connection time.
pub fn ensure_session_post_access() -> Result<(), String> {
    if !mac::can_post() {
        mac::request_post_access();
        if !mac::can_post() {
            return Err("MACOS_SESSION_INPUT: 会话输入不可用（PostEvent）。请检查 MaaNikki 的键鼠控制权限，授权后完全退出并重新打开。".into());
        }
    }
    Ok(())
}

/// Inner macOS input method bit for GlobalEvent (see MaaMacOSInputMethod).
const INPUT_GLOBAL_EVENT: u64 = 1;

/// How the game view sits inside the inner (whole-window) screenshot.
///
/// Inner coordinates of a point (x, y) in the cropped image:
/// `(x * kx + ox, y * ky + oy)`.
#[derive(Debug, Clone, Copy, PartialEq)]
struct Geometry {
    inner_w: usize,
    inner_h: usize,
    crop_x: usize,
    crop_y: usize,
    crop_w: usize,
    crop_h: usize,
    kx: f64,
    ky: f64,
    ox: f64,
    oy: f64,
    /// Title bar height in inner pixels (windowed mode only).
    title_bar: usize,
}

impl Geometry {
    fn identity(w: usize, h: usize) -> Self {
        Self {
            inner_w: w,
            inner_h: h,
            crop_x: 0,
            crop_y: 0,
            crop_w: w,
            crop_h: h,
            kx: 1.0,
            ky: 1.0,
            ox: 0.0,
            oy: 0.0,
            title_bar: 0,
        }
    }

    fn to_inner(&self, x: i32, y: i32) -> (i32, i32) {
        (
            (x as f64 * self.kx + self.ox).round() as i32,
            (y as f64 * self.ky + self.oy).round() as i32,
        )
    }
}

pub struct MacWindowController {
    inner: Controller,
    window_id: u32,
    mode: InputMode,
    presses: Mutex<Presses>,
    geometry: Mutex<Option<Geometry>>,
    /// Mouse button held by touch_down, so touch_move posts drag events.
    held: Mutex<Option<i32>>,
}

impl MacWindowController {
    pub fn new(inner: Controller, window_id: u32, mode: InputMode) -> Self {
        Self {
            inner,
            window_id,
            mode,
            presses: Mutex::default(),
            geometry: Mutex::new(None),
            held: Mutex::new(None),
        }
    }

    fn route(&self) -> Route {
        Route {
            mode: self.mode,
            flags: self
                .presses
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .flags(),
        }
    }

    fn post_press(&self, key: Press, down: bool, flags: u64) -> bool {
        let route = Route {
            mode: self.mode,
            flags,
        };
        match key {
            Press::Key(code) => mac::post_key(route, code, down),
            Press::Button(button) => mac::post_mouse_button(route, button, down),
        }
    }

    fn session_press(&self, key: Press, down: bool) -> bool {
        self.presses
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .send(key, down, |flags| self.post_press(key, down, flags))
    }

    fn release_session(&self) -> bool {
        self.set_held(None);
        self.presses
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .release_all(|key, flags| self.post_press(key, false, flags))
    }

    /// Screen point (global display coordinates) of a game-view point, from the window's
    /// current bounds. None in background input mode or before the first screenshot.
    fn screen_point(&self, x: i32, y: i32) -> Option<(f64, f64)> {
        if matches!(self.mode, InputMode::Native(m) if m & INPUT_GLOBAL_EVENT == 0) {
            return None;
        }
        let g = self.geometry()?;
        let (bx, by, bw, bh) = mac::window_bounds(self.window_id)?;
        if g.inner_w == 0 || g.inner_h == 0 || bw <= 0.0 || bh <= 0.0 {
            return None;
        }
        if self.mode.is_session()
            && (x < 0 || y < 0 || x as usize >= g.crop_w || y as usize >= g.crop_h)
        {
            return None;
        }
        let (ix, iy) = g.to_inner(x, y);
        Some((
            bx + ix as f64 * bw / g.inner_w as f64,
            by + iy as f64 * bh / g.inner_h as f64,
        ))
    }

    fn held(&self) -> Option<i32> {
        *self.held.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn set_held(&self, contact: Option<i32>) {
        *self.held.lock().unwrap_or_else(|e| e.into_inner()) = contact;
    }

    fn geometry(&self) -> Option<Geometry> {
        *self.geometry.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn wait_ok(&self, id: maa_framework::MaaResult<maa_framework::common::MaaId>) -> bool {
        match id {
            Ok(id) => self.inner.wait(id).succeeded(),
            Err(e) => {
                log::warn!("[macos-ctrl] inner call failed: {e}");
                false
            }
        }
    }

    fn map(&self, x: i32, y: i32) -> (i32, i32) {
        match self.geometry() {
            Some(g) => g.to_inner(x, y),
            None => (x, y),
        }
    }

    /// The first click after another app was frontmost only focuses the game window.
    /// Click the title bar once so the real click reaches the game (windowed mode).
    fn wake_if_needed(&self) {
        if self.mode.native_method() & INPUT_GLOBAL_EVENT == 0 {
            return; // Neither PostToPid nor session input should wake with a click.
        }
        let Some(g) = self.geometry() else { return };
        if g.title_bar < 8 {
            return; // full-screen window: no title bar to click safely
        }
        let Some(pid) = mac::window_owner_pid(self.window_id) else {
            return;
        };
        if mac::frontmost_pid() == Some(pid) {
            return;
        }
        log::info!("[macos-ctrl] game not frontmost; waking with a title-bar click");
        let ok = if let Some((bx, by, bw, bh)) = mac::window_bounds(self.window_id)
            .filter(|&(_, _, bw, bh)| g.inner_w > 0 && g.inner_h > 0 && bw > 0.0 && bh > 0.0)
        {
            // Use the window's live bounds (the inner controller caches the launch position),
            // then restore the cursor so a following scroll still lands over its target list.
            let prev = mac::cursor_location();
            let sx = bx + (g.inner_w / 2) as f64 * bw / g.inner_w as f64;
            let sy = by + (g.title_bar / 2) as f64 * bh / g.inner_h as f64;
            let clicked = if mac::post_mouse_move(self.route(), sx, sy, None) {
                sleep(Duration::from_millis(16));
                let down = mac::post_mouse_button(self.route(), 0, true);
                sleep(Duration::from_millis(60));
                let up = mac::post_mouse_button(self.route(), 0, false);
                down && up
            } else {
                false
            };
            if let Some((px, py)) = prev {
                mac::post_mouse_move(self.route(), px, py, None);
            }
            clicked
        } else {
            let (x, y) = ((g.inner_w / 2) as i32, (g.title_bar / 2) as i32);
            let down = self.wait_ok(self.inner.post_touch_down(0, x, y, 1));
            sleep(Duration::from_millis(60));
            let up = self.wait_ok(self.inner.post_touch_up(0));
            down && up
        };
        if !ok {
            log::warn!("[macos-ctrl] wake click failed");
        }
        sleep(Duration::from_millis(250));
    }
}

impl Drop for MacWindowController {
    fn drop(&mut self) {
        if self.mode.is_session() {
            self.release_session();
        }
    }
}

impl CustomControllerCallback for MacWindowController {
    fn connect(&self) -> bool {
        // Work on the window's own resolution; the outer controller rescales the cropped view.
        if let Err(e) = self.inner.set_screenshot_use_raw_size(true) {
            log::warn!("[macos-ctrl] set_screenshot_use_raw_size failed: {e}");
        }
        if !self.wait_ok(self.inner.post_connection()) || !self.inner.connected() {
            return false;
        }
        if let InputMode::Session { window_id, pid } = self.mode {
            log::info!(
                "[macos-ctrl] session input enabled, window={window_id}, pid={pid}, native input disabled"
            );
        }
        true
    }

    fn connected(&self) -> bool {
        self.inner.connected()
    }

    fn request_uuid(&self) -> Option<String> {
        self.inner.uuid().ok().map(|u| format!("nikki-macos-{u}"))
    }

    fn get_features(&self) -> ControllerFeature {
        ControllerFeature::USE_MOUSE_DOWN_UP_INSTEAD_OF_CLICK
            | ControllerFeature::USE_KEY_DOWN_UP_INSTEAD_OF_CLICK
    }

    fn screencap(&self) -> Option<Vec<u8>> {
        if !self.wait_ok(self.inner.post_screencap()) {
            return None;
        }
        let image = self.inner.cached_image().ok()?;
        let (w, h, c) = (
            image.width() as usize,
            image.height() as usize,
            image.channels() as usize,
        );
        let raw = image.raw_data()?;
        if w == 0 || h == 0 || !(c == 3 || c == 4) || raw.len() < w * h * c {
            return None;
        }

        let previous = self.geometry();
        let g = detect_geometry(raw, w, h, c, previous);
        if previous != Some(g) {
            log::info!("[macos-ctrl] game view geometry: {g:?}");
        }
        *self.geometry.lock().unwrap_or_else(|e| e.into_inner()) = Some(g);

        Some(encode_bmp(
            raw, w, c, g.crop_x, g.crop_y, g.crop_w, g.crop_h,
        ))
    }

    fn click(&self, x: i32, y: i32) -> bool {
        self.touch_down(0, x, y, 1) && {
            sleep(Duration::from_millis(50));
            self.touch_up(0)
        }
    }

    fn swipe(&self, x1: i32, y1: i32, x2: i32, y2: i32, duration: i32) -> bool {
        if !self.touch_down(0, x1, y1, 1) {
            return false;
        }
        let steps = (duration / 16).max(1);
        for i in 1..=steps {
            let t = i as f64 / steps as f64;
            let x = x1 + ((x2 - x1) as f64 * t).round() as i32;
            let y = y1 + ((y2 - y1) as f64 * t).round() as i32;
            if !self.touch_move(0, x, y, 1) && self.mode.is_session() {
                self.touch_up(0);
                return false;
            }
            sleep(Duration::from_millis(16));
        }
        self.touch_up(0)
    }

    /// Mouse buttons are posted here, not by the inner controller: its events carry
    /// click state 0 and a null event source, which the game's list tabs (e.g. the shop's
    /// 甄选礼包) ignore, and its touch_up warps the cursor back afterwards. The inner
    /// controller can position the pointer when native input has no live geometry.
    fn touch_down(&self, contact: i32, x: i32, y: i32, _pressure: i32) -> bool {
        if self.mode.is_session() && (self.held().is_some() || !(0..=2).contains(&contact)) {
            return false;
        }
        self.wake_if_needed();
        let target = self.screen_point(x, y);
        let moved = match target {
            Some((sx, sy)) => mac::post_mouse_move(self.route(), sx, sy, None),
            None if self.mode.is_session() => false,
            None => {
                let (ix, iy) = self.map(x, y);
                self.wait_ok(self.inner.post_touch_move(contact, ix, iy, 0))
            }
        };
        if !moved {
            return false;
        }
        sleep(Duration::from_millis(16));
        let pressed = if self.mode.is_session() {
            // CGEventPost has no delivery receipt. Never click at a stale pointer.
            if !target
                .zip(mac::cursor_location())
                .is_some_and(|((x, y), (px, py))| (x - px).abs() <= 2.0 && (y - py).abs() <= 2.0)
            {
                log::warn!("[macos-ctrl] session cursor did not reach click target");
                return false;
            }
            self.session_press(Press::Button(contact), true)
        } else {
            mac::post_mouse_button(self.route(), contact, true)
        };
        if pressed {
            self.set_held(Some(contact));
        }
        pressed
    }

    fn touch_move(&self, contact: i32, x: i32, y: i32, pressure: i32) -> bool {
        match self.screen_point(x, y) {
            Some((sx, sy)) => mac::post_mouse_move(self.route(), sx, sy, self.held()),
            None if self.mode.is_session() => false,
            None => {
                let (ix, iy) = self.map(x, y);
                self.wait_ok(self.inner.post_touch_move(contact, ix, iy, pressure))
            }
        }
    }

    fn touch_up(&self, contact: i32) -> bool {
        if self.mode.is_session() {
            if self.held() != Some(contact) {
                return self.held().is_none();
            }
            if !self.session_press(Press::Button(contact), false) {
                return false;
            }
            self.set_held(None);
            return true;
        }
        self.set_held(None);
        mac::post_mouse_button(self.route(), contact, false)
    }

    fn click_key(&self, keycode: i32) -> bool {
        self.key_down(keycode) && {
            sleep(Duration::from_millis(50));
            self.key_up(keycode)
        }
    }

    fn input_text(&self, text: &str) -> bool {
        if self.mode.is_session() {
            // Keep physical keys and modifiers out of the synthetic text sequence.
            let presses = self.presses.lock().unwrap_or_else(|e| e.into_inner());
            return presses.is_empty() && mac::post_session_text(self.mode, text);
        }
        self.wait_ok(self.inner.post_input_text(text))
    }

    fn key_down(&self, keycode: i32) -> bool {
        if self.mode.is_session() {
            return Press::from_vk(keycode).is_some_and(|key| self.session_press(key, true));
        }
        match vk_to_mac(keycode) {
            Some(k) => self.wait_ok(self.inner.post_key_down(k)),
            None => {
                log::warn!("[macos-ctrl] no macOS key code for Windows VK {keycode}");
                false
            }
        }
    }

    fn key_up(&self, keycode: i32) -> bool {
        if self.mode.is_session() {
            return Press::from_vk(keycode).is_some_and(|key| self.session_press(key, false));
        }
        match vk_to_mac(keycode) {
            Some(k) => self.wait_ok(self.inner.post_key_up(k)),
            None => false,
        }
    }

    fn scroll(&self, dx: i32, dy: i32) -> bool {
        // The pointer is already over the target (pipeline Scroll moves there first).
        // Don't forward to `inner.post_scroll`: the inner controller's agent first moves
        // the pointer to its default target (0, 0), i.e. the title bar, so lists never
        // receive the wheel. Post the wheel event at the current pointer position instead,
        // in pixel units like MaaFramework's GlobalEventInput.
        self.wake_if_needed();
        // Let the game register the hover from the preceding pointer move first.
        sleep(Duration::from_millis(100));
        mac::post_scroll_wheel(self.route(), dx, dy)
    }

    fn relative_move(&self, dx: i32, dy: i32) -> bool {
        mac::post_relative_mouse_move(self.route(), dx, dy)
    }

    fn inactive(&self) -> bool {
        if self.mode.is_session() {
            return self.release_session();
        }
        self.wait_ok(self.inner.post_inactive())
    }

    /// MaaFramework merges this object into the controller info and forces `"type": "custom"`,
    /// so the agent recognizes this wrapper by `"controller": "nikki-macos"`.
    fn get_info(&self) -> String {
        format!(
            "{{\"controller\":\"nikki-macos\",\"window_id\":{},\"session_input\":{},\"geometry\":\"{:?}\"}}",
            self.window_id,
            self.mode.is_session(),
            self.geometry()
        )
    }
}

// ---------------------------------------------------------------------------
// Geometry detection
// ---------------------------------------------------------------------------

/// A pixel counts as black when B+G+R is below this.
const DARK_SUM: u32 = 45;

fn detect_geometry(raw: &[u8], w: usize, h: usize, c: usize, previous: Option<Geometry>) -> Geometry {
    let view_h = (w as f64 * 9.0 / 16.0).round() as usize;

    // Windowed: taller than 16:9 by a title bar.
    if h > view_h + 8 && h - view_h < h / 8 {
        let top = h - view_h;
        return Geometry {
            crop_y: top,
            crop_h: view_h,
            oy: top as f64,
            title_bar: top,
            ..Geometry::identity(w, h)
        };
    }

    // Full-screen window: look for black bars at the top and right.
    let row_dark = |y: usize| -> bool {
        let row = &raw[y * w * c..(y + 1) * w * c];
        (0..w).step_by(8).all(|x| pixel_sum(row, x, c) < DARK_SUM)
    };
    let col_dark = |x: usize| -> bool {
        (0..h).step_by(8).all(|y| pixel_sum(&raw[y * w * c..(y + 1) * w * c], x, c) < DARK_SUM)
    };
    let mut top = 0;
    while top < h / 10 && row_dark(top) {
        top += 1;
    }
    let mut right = 0;
    while right < w / 10 && col_dark(w - 1 - right) {
        right += 1;
    }
    if top > 0 || right > 0 {
        let (cw, ch) = (w - right, h - top);
        let aspect = cw as f64 / ch as f64;
        if top < h / 10 && right < w / 10 && (aspect / (16.0 / 9.0) - 1.0).abs() < 0.02 {
            return Geometry {
                crop_y: top,
                crop_w: cw,
                crop_h: ch,
                kx: w as f64 / cw as f64,
                ky: h as f64 / ch as f64,
                ..Geometry::identity(w, h)
            };
        }
    }

    // Dark scene (loading screen etc.): keep the last full-screen geometry for this size.
    match previous {
        Some(p) if p.inner_w == w && p.inner_h == h && p.title_bar == 0 => p,
        _ => Geometry::identity(w, h),
    }
}

fn pixel_sum(row: &[u8], x: usize, c: usize) -> u32 {
    let i = x * c;
    row[i] as u32 + row[i + 1] as u32 + row[i + 2] as u32
}

/// Encode a BGR(A) crop as an uncompressed 24-bit BMP (cheap; MaaFramework decodes it with OpenCV).
fn encode_bmp(raw: &[u8], w: usize, c: usize, x0: usize, y0: usize, cw: usize, ch: usize) -> Vec<u8> {
    let row_size = (cw * 3 + 3) & !3;
    let data_size = row_size * ch;
    let file_size = 54 + data_size;
    let mut out = Vec::with_capacity(file_size);
    out.extend_from_slice(b"BM");
    out.extend_from_slice(&(file_size as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&54u32.to_le_bytes());
    out.extend_from_slice(&40u32.to_le_bytes()); // BITMAPINFOHEADER
    out.extend_from_slice(&(cw as i32).to_le_bytes());
    out.extend_from_slice(&(ch as i32).to_le_bytes()); // positive = bottom-up rows
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&24u16.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes()); // BI_RGB
    out.extend_from_slice(&(data_size as u32).to_le_bytes());
    out.extend_from_slice(&2835i32.to_le_bytes());
    out.extend_from_slice(&2835i32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    let pad = row_size - cw * 3;
    for y in (y0..y0 + ch).rev() {
        let row = &raw[(y * w + x0) * c..(y * w + x0 + cw) * c];
        if c == 3 {
            out.extend_from_slice(row);
        } else {
            for px in row.chunks_exact(c) {
                out.extend_from_slice(&px[..3]);
            }
        }
        out.extend(std::iter::repeat(0u8).take(pad));
    }
    out
}

// ---------------------------------------------------------------------------
// Windows VK -> macOS kVK
// ---------------------------------------------------------------------------

fn vk_to_mac(vk: i32) -> Option<i32> {
    let letters: [i32; 26] = [
        0, 11, 8, 2, 14, 3, 5, 4, 34, 38, 40, 37, 46, 45, 31, 35, 12, 15, 1, 17, 32, 9, 13, 7, 16, 6,
    ];
    let digits: [i32; 10] = [29, 18, 19, 20, 21, 23, 22, 26, 28, 25];
    let numpad: [i32; 10] = [82, 83, 84, 85, 86, 87, 88, 89, 91, 92];
    let fkeys: [i32; 12] = [122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111];
    Some(match vk {
        65..=90 => letters[(vk - 65) as usize],
        48..=57 => digits[(vk - 48) as usize],
        96..=105 => numpad[(vk - 96) as usize],
        112..=123 => fkeys[(vk - 112) as usize],
        8 => 51,          // Backspace -> kVK_Delete
        9 => 48,          // Tab
        13 => 36,         // Enter -> kVK_Return
        16 | 160 => 56,   // Shift / LShift
        161 => 60,        // RShift
        17 | 162 => 59,   // Ctrl / LCtrl
        163 => 62,        // RCtrl
        18 | 164 => 58,   // Alt / LAlt -> Option
        165 => 61,        // RAlt -> RightOption
        20 => 57,         // CapsLock
        27 => 53,         // Esc
        32 => 49,         // Space
        33 => 116,        // PageUp
        34 => 121,        // PageDown
        35 => 119,        // End
        36 => 115,        // Home
        37 => 123,        // Left
        38 => 126,        // Up
        39 => 124,        // Right
        40 => 125,        // Down
        46 => 117,        // Delete -> kVK_ForwardDelete
        91 | 92 => 55,    // Win -> Command
        106 => 67,        // Numpad *
        107 => 69,        // Numpad +
        109 => 78,        // Numpad -
        110 => 65,        // Numpad .
        111 => 75,        // Numpad /
        186 => 41,        // ;
        187 => 24,        // =
        188 => 43,        // ,
        189 => 27,        // -
        190 => 47,        // .
        191 => 44,        // /
        192 => 50,        // `
        219 => 33,        // [
        220 => 42,        // \
        221 => 30,        // ]
        222 => 39,        // '
        _ => return None,
    })
}

// ---------------------------------------------------------------------------
// macOS system calls
// ---------------------------------------------------------------------------

mod mac {
    use super::*;

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct CGPoint {
        x: f64,
        y: f64,
    }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    struct CGRect {
        x: f64,
        y: f64,
        w: f64,
        h: f64,
    }

    type Ref = *const c_void;

    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGEventCreate(source: Ref) -> Ref;
        fn CGEventGetLocation(event: Ref) -> CGPoint;
        fn CGEventCreateMouseEvent(source: Ref, kind: u32, at: CGPoint, button: u32) -> Ref;
        fn CGEventSetIntegerValueField(event: Ref, field: u32, value: i64);
        fn CGEventCreateKeyboardEvent(source: Ref, code: u16, down: bool) -> Ref;
        fn CGEventKeyboardSetUnicodeString(event: Ref, length: usize, text: *const u16);
        fn CGEventSetFlags(event: Ref, flags: u64);
        fn CGPreflightPostEventAccess() -> bool;
        fn CGRequestPostEventAccess() -> bool;
        fn CGMainDisplayID() -> u32;
        fn CGDisplayBounds(display: u32) -> CGRect;
        #[cfg(not(test))]
        fn CGEventPost(tap: u32, event: Ref);
        fn CGEventSetLocation(event: Ref, at: CGPoint);
        fn CGEventSourceCreate(state: i32) -> Ref;
        fn CGEventCreateScrollWheelEvent2(
            source: Ref,
            units: u32,
            wheel_count: u32,
            wheel1: i32,
            wheel2: i32,
            wheel3: i32,
        ) -> Ref;
        fn CGWindowListCopyWindowInfo(option: u32, window: u32) -> Ref;
        fn CGRectMakeWithDictionaryRepresentation(dict: Ref, rect: *mut CGRect) -> bool;
        static kCGWindowOwnerPID: Ref;
        static kCGWindowBounds: Ref;
    }

    #[link(name = "CoreFoundation", kind = "framework")]
    extern "C" {
        fn CFRelease(obj: Ref);
        fn CFArrayGetCount(array: Ref) -> isize;
        fn CFArrayGetValueAtIndex(array: Ref, index: isize) -> Ref;
        fn CFDictionaryGetValue(dict: Ref, key: Ref) -> Ref;
        fn CFNumberGetValue(number: Ref, kind: isize, out: *mut c_void) -> bool;
    }

    #[link(name = "AppKit", kind = "framework")]
    extern "C" {}

    #[link(name = "objc")]
    extern "C" {
        fn objc_getClass(name: *const c_char) -> *mut c_void;
        fn sel_registerName(name: *const c_char) -> *mut c_void;
        fn objc_msgSend();
        fn objc_autoreleasePoolPush() -> *mut c_void;
        fn objc_autoreleasePoolPop(pool: *mut c_void);
    }

    const K_CG_EVENT_MOUSE_MOVED: u32 = 5;
    const K_CG_MOUSE_EVENT_DELTA_X: u32 = 4;
    const K_CG_MOUSE_EVENT_DELTA_Y: u32 = 5;
    const K_CG_WINDOW_LIST_OPTION_INCLUDING_WINDOW: u32 = 1 << 3;
    const K_CF_NUMBER_SINT32_TYPE: isize = 3;

    pub fn can_post() -> bool {
        unsafe { CGPreflightPostEventAccess() }
    }

    pub fn request_post_access() {
        unsafe {
            CGRequestPostEventAccess();
        }
    }

    /// Use AppKit hit testing: transparent system windows can cover the entire display.
    pub fn window_at(x: f64, y: f64) -> Option<u32> {
        unsafe {
            let cls = objc_getClass(c"NSWindow".as_ptr());
            if cls.is_null() {
                return None;
            }
            let pool = objc_autoreleasePoolPush();
            let send: unsafe extern "C" fn(*mut c_void, *mut c_void, CGPoint, isize) -> isize =
                std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
            let point = CGPoint {
                x,
                y: CGDisplayBounds(CGMainDisplayID()).h - y,
            };
            let number = send(
                cls,
                sel_registerName(c"windowNumberAtPoint:belowWindowWithWindowNumber:".as_ptr()),
                point,
                0,
            );
            objc_autoreleasePoolPop(pool);
            u32::try_from(number).ok().filter(|&n| n != 0)
        }
    }

    /// Takes ownership of the event. Never retry with a different tap.
    unsafe fn dispatch(route: Route, event: Ref, point: Option<CGPoint>, release: bool) -> bool {
        let point = point.map(|p| (p.x, p.y));
        let allowed = release || route.mode.accepts(point);
        #[cfg(test)]
        let allowed = allowed || queue_test::is_fixture(route.mode);
        if allowed {
            if route.mode.is_session() {
                CGEventSetFlags(event, route.flags);
            }
            #[cfg(not(test))]
            CGEventPost(route.tap(), event);
            #[cfg(test)]
            queue_test::record(route.tap(), event, point);
        } else {
            log::warn!("[macos-ctrl] session input blocked: check session, permission, game focus and window hit");
        }
        CFRelease(event);
        allowed
    }

    pub fn post_key(route: Route, code: i32, down: bool) -> bool {
        unsafe {
            let source = CGEventSourceCreate(route.source());
            if source.is_null() {
                return false;
            }
            let event = CGEventCreateKeyboardEvent(source, code as u16, down);
            CFRelease(source);
            !event.is_null() && dispatch(route, event, None, !down)
        }
    }

    /// The native GlobalEvent text path posts to HID. Keep text on the same
    /// guarded session route as ordinary keys, without using the clipboard.
    pub fn post_session_text(mode: InputMode, text: &str) -> bool {
        use unicode_segmentation::UnicodeSegmentation;

        // Validate the full input before typing a prefix. Navigation and
        // submission (e.g. Enter in party chat) are separate controller actions.
        if !mode.is_session()
            || text.is_empty()
            || text
                .chars()
                .any(|c| c.is_control() || matches!(c, '\u{2028}' | '\u{2029}'))
        {
            return false;
        }

        let route = Route { mode, flags: 0 };
        let mut units = Vec::new();
        // Recheck focus between keystrokes without splitting surrogate pairs,
        // combining marks or joined emoji.
        for grapheme in text.graphemes(true) {
            units.clear();
            units.extend(grapheme.encode_utf16());
            if !post_text_key(route, &units) {
                return false;
            }
        }
        true
    }

    fn post_text_key(route: Route, units: &[u16]) -> bool {
        unsafe {
            let source = CGEventSourceCreate(route.source());
            if source.is_null() {
                return false;
            }
            // Allocate both events before pressing the key so a failed
            // allocation cannot leave the synthetic key held.
            let down = CGEventCreateKeyboardEvent(source, 0, true);
            let up = CGEventCreateKeyboardEvent(source, 0, false);
            CFRelease(source);
            if down.is_null() || up.is_null() {
                if !down.is_null() {
                    CFRelease(down);
                }
                if !up.is_null() {
                    CFRelease(up);
                }
                return false;
            }
            CGEventKeyboardSetUnicodeString(down, units.len(), units.as_ptr());
            if !dispatch(route, down, None, false) {
                CFRelease(up);
                return false;
            }
            // Releases can outlive focus. Never attach the text to a key-up.
            CGEventKeyboardSetUnicodeString(up, 0, units.as_ptr());
            sleep(Duration::from_millis(10));
            dispatch(route, up, None, true)
        }
    }

    /// Current global pointer position (points, top-left origin).
    pub fn cursor_location() -> Option<(f64, f64)> {
        #[cfg(test)]
        if let Some(point) = queue_test::cursor() {
            return Some(point);
        }
        unsafe {
            let probe = CGEventCreate(std::ptr::null());
            if probe.is_null() {
                return None;
            }
            let at = CGEventGetLocation(probe);
            CFRelease(probe);
            Some((at.x, at.y))
        }
    }

    /// Camera turn: a mouse-moved event at the current position carrying deltas.
    pub fn post_relative_mouse_move(route: Route, dx: i32, dy: i32) -> bool {
        unsafe {
            let probe = CGEventCreate(std::ptr::null());
            if probe.is_null() {
                return false;
            }
            let at = CGEventGetLocation(probe);
            CFRelease(probe);
            let source = if route.mode.is_session() {
                let source = CGEventSourceCreate(route.source());
                if source.is_null() {
                    return false;
                }
                source
            } else {
                std::ptr::null()
            };
            let event = CGEventCreateMouseEvent(source, K_CG_EVENT_MOUSE_MOVED, at, 0);
            if !source.is_null() {
                CFRelease(source);
            }
            if event.is_null() {
                return false;
            }
            CGEventSetIntegerValueField(event, K_CG_MOUSE_EVENT_DELTA_X, dx as i64);
            CGEventSetIntegerValueField(event, K_CG_MOUSE_EVENT_DELTA_Y, dy as i64);
            dispatch(route, event, Some(at), false)
        }
    }

    const K_CG_SCROLL_EVENT_UNIT_PIXEL: u32 = 0;
    const K_CG_MOUSE_EVENT_CLICK_STATE: u32 = 1;

    /// Press or release a mouse button at the current pointer position, shaped like a
    /// hardware click (click state 1). Contact: 0 left, 1 right, 2 middle, 3/4 side.
    pub fn post_mouse_button(route: Route, contact: i32, down: bool) -> bool {
        // (down event, up event, CGMouseButton)
        let (down_kind, up_kind, button) = match contact {
            0 => (1, 2, 0),
            1 => (3, 4, 1),
            2 => (25, 26, 2),
            3 | 4 if route.mode.is_session() => (25, 26, contact as u32),
            _ => return false,
        };
        unsafe {
            let probe = CGEventCreate(std::ptr::null());
            if probe.is_null() {
                return false;
            }
            let at = CGEventGetLocation(probe);
            CFRelease(probe);
            let source = CGEventSourceCreate(route.source());
            if source.is_null() && route.mode.is_session() {
                return false;
            }
            let event =
                CGEventCreateMouseEvent(source, if down { down_kind } else { up_kind }, at, button);
            if !source.is_null() {
                CFRelease(source);
            }
            if event.is_null() {
                return false;
            }
            CGEventSetIntegerValueField(event, K_CG_MOUSE_EVENT_CLICK_STATE, 1);
            dispatch(route, event, Some(at), !down)
        }
    }

    const K_CG_SCROLL_WHEEL_EVENT_IS_CONTINUOUS: u32 = 88;
    const K_CG_SCROLL_WHEEL_EVENT_SCROLL_PHASE: u32 = 99;
    const PHASE_BEGAN: i64 = 1;
    const PHASE_CHANGED: i64 = 2;
    const PHASE_ENDED: i64 = 4;

    /// Scroll at the current pointer position like a trackpad swipe: continuous pixel
    /// deltas with began / changed / ended phases. `dy > 0` scrolls up; `dx > 0` right
    /// (CGEvent's horizontal wheel is the other way round, hence `-dx`).
    ///
    /// Plain (phase-less) wheel events are unreliable in the game's scroll lists: sometimes
    /// nothing moves, sometimes only the rendering moves while hit-testing keeps the old
    /// offset, so a following click lands on a different tab. Phased events behave like
    /// the real trackpad.
    pub fn post_scroll_wheel(route: Route, dx: i32, dy: i32) -> bool {
        let largest = dx.abs().max(dy.abs());
        if largest == 0 {
            return true;
        }
        let steps = (largest / 30).clamp(4, 40);
        unsafe {
            let probe = CGEventCreate(std::ptr::null());
            if probe.is_null() {
                return false;
            }
            let at = CGEventGetLocation(probe);
            CFRelease(probe);
            let source = CGEventSourceCreate(route.source());
            if source.is_null() && route.mode.is_session() {
                return false;
            }
            let mut sent = (0, 0);
            let mut ok = true;
            for i in 0..=steps {
                // Spread the delta over `steps` events so the totals add up exactly.
                let (phase, step) = if i == steps {
                    (PHASE_ENDED, (0, 0))
                } else {
                    let tx = dx * (i + 1) / steps;
                    let ty = dy * (i + 1) / steps;
                    let step = (tx - sent.0, ty - sent.1);
                    sent = (tx, ty);
                    (if i == 0 { PHASE_BEGAN } else { PHASE_CHANGED }, step)
                };
                let event = CGEventCreateScrollWheelEvent2(
                    source,
                    K_CG_SCROLL_EVENT_UNIT_PIXEL,
                    2,
                    step.1,
                    -step.0,
                    0,
                );
                if event.is_null() {
                    ok = false;
                    break;
                }
                CGEventSetIntegerValueField(event, K_CG_SCROLL_WHEEL_EVENT_IS_CONTINUOUS, 1);
                CGEventSetIntegerValueField(event, K_CG_SCROLL_WHEEL_EVENT_SCROLL_PHASE, phase);
                CGEventSetLocation(event, at);
                if !dispatch(route, event, Some(at), false) {
                    ok = false;
                    break;
                }
                std::thread::sleep(std::time::Duration::from_millis(16));
            }
            if !source.is_null() {
                CFRelease(source);
            }
            ok
        }
    }

    /// Current window frame in global display coordinates (points, top-left origin).
    pub fn window_bounds(window_id: u32) -> Option<(f64, f64, f64, f64)> {
        #[cfg(test)]
        if window_id == queue_test::WINDOW {
            return Some((10.0, 20.0, 1280.0, 752.0));
        }
        unsafe {
            let list =
                CGWindowListCopyWindowInfo(K_CG_WINDOW_LIST_OPTION_INCLUDING_WINDOW, window_id);
            if list.is_null() {
                return None;
            }
            let mut rect = CGRect::default();
            let mut found = false;
            if CFArrayGetCount(list) > 0 {
                let info = CFArrayGetValueAtIndex(list, 0);
                let bounds = CFDictionaryGetValue(info, kCGWindowBounds);
                if !bounds.is_null() {
                    found = CGRectMakeWithDictionaryRepresentation(bounds, &mut rect);
                }
            }
            CFRelease(list);
            (found && rect.w > 0.0 && rect.h > 0.0).then_some((rect.x, rect.y, rect.w, rect.h))
        }
    }

    /// Move the pointer to a global point; a drag event while a button is held.
    pub fn post_mouse_move(route: Route, x: f64, y: f64, held: Option<i32>) -> bool {
        let kind = match held {
            None => K_CG_EVENT_MOUSE_MOVED,
            Some(0) => 6,  // kCGEventLeftMouseDragged
            Some(1) => 7,  // kCGEventRightMouseDragged
            Some(_) => 27, // kCGEventOtherMouseDragged
        };
        let button = held.map(|c| c.clamp(0, 2) as u32).unwrap_or(0);
        unsafe {
            let source = CGEventSourceCreate(route.source());
            if source.is_null() && route.mode.is_session() {
                return false;
            }
            let event = CGEventCreateMouseEvent(source, kind, CGPoint { x, y }, button);
            if !source.is_null() {
                CFRelease(source);
            }
            if event.is_null() {
                return false;
            }
            dispatch(route, event, Some(CGPoint { x, y }), false)
        }
    }

    pub fn window_owner_pid(window_id: u32) -> Option<i32> {
        unsafe {
            let list = CGWindowListCopyWindowInfo(K_CG_WINDOW_LIST_OPTION_INCLUDING_WINDOW, window_id);
            if list.is_null() {
                return None;
            }
            let mut pid: i32 = 0;
            let mut found = false;
            if CFArrayGetCount(list) > 0 {
                let info = CFArrayGetValueAtIndex(list, 0);
                let number = CFDictionaryGetValue(info, kCGWindowOwnerPID);
                if !number.is_null() {
                    found = CFNumberGetValue(
                        number,
                        K_CF_NUMBER_SINT32_TYPE,
                        &mut pid as *mut i32 as *mut c_void,
                    );
                }
            }
            CFRelease(list);
            (found && pid > 0).then_some(pid)
        }
    }

    /// `[[[NSWorkspace sharedWorkspace] frontmostApplication] processIdentifier]`
    pub fn frontmost_pid() -> Option<i32> {
        unsafe {
            let pool = objc_autoreleasePoolPush();
            let send_id: unsafe extern "C" fn(*mut c_void, *mut c_void) -> *mut c_void =
                std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
            let send_i32: unsafe extern "C" fn(*mut c_void, *mut c_void) -> i32 =
                std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
            let cls = objc_getClass(c"NSWorkspace".as_ptr());
            let result = if cls.is_null() {
                None
            } else {
                let ws = send_id(cls, sel_registerName(c"sharedWorkspace".as_ptr()));
                let app = if ws.is_null() {
                    std::ptr::null_mut()
                } else {
                    send_id(ws, sel_registerName(c"frontmostApplication".as_ptr()))
                };
                if app.is_null() {
                    None
                } else {
                    Some(send_i32(app, sel_registerName(c"processIdentifier".as_ptr())))
                }
            };
            objc_autoreleasePoolPop(pool);
            result
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bgr(w: usize, h: usize, f: impl Fn(usize, usize) -> u8) -> Vec<u8> {
        let mut v = Vec::with_capacity(w * h * 3);
        for y in 0..h {
            for x in 0..w {
                let p = f(x, y);
                v.extend_from_slice(&[p, p, p]);
            }
        }
        v
    }

    #[test]
    fn windowed_title_bar_is_cropped() {
        // 1280x752 pt window: 32 pt title bar + 1280x720 view.
        let raw = bgr(1280, 752, |_, y| if y < 32 { 60 } else { 120 });
        let g = detect_geometry(&raw, 1280, 752, 3, None);
        assert_eq!((g.crop_y, g.crop_w, g.crop_h, g.title_bar), (32, 1280, 720, 32));
        assert_eq!(g.to_inner(640, 0), (640, 32));
        assert_eq!(g.to_inner(1279, 719), (1279, 751));
    }

    #[test]
    fn fullscreen_black_bars_are_cropped_and_scaled() {
        // 1920x1080 capture: view 1866x1050 anchored bottom-left.
        let raw = bgr(1920, 1080, |x, y| if y < 30 || x >= 1866 { 0 } else { 120 });
        let g = detect_geometry(&raw, 1920, 1080, 3, None);
        assert_eq!((g.crop_x, g.crop_y, g.crop_w, g.crop_h), (0, 30, 1866, 1050));
        let (x, y) = g.to_inner(1866, 1050);
        assert!((x - 1920).abs() <= 1 && (y - 1080).abs() <= 1);
    }

    #[test]
    fn dark_frame_keeps_previous_fullscreen_geometry() {
        let raw = bgr(1920, 1080, |x, y| if y < 30 || x >= 1866 { 0 } else { 120 });
        let g = detect_geometry(&raw, 1920, 1080, 3, None);
        let black = bgr(1920, 1080, |_, _| 0);
        assert_eq!(detect_geometry(&black, 1920, 1080, 3, Some(g)), g);
    }

    #[test]
    fn plain_16_9_is_identity() {
        let raw = bgr(1280, 720, |_, _| 120);
        assert_eq!(detect_geometry(&raw, 1280, 720, 3, None), Geometry::identity(1280, 720));
    }

    #[test]
    fn bmp_has_expected_size() {
        let raw = bgr(10, 6, |_, _| 7);
        let bmp = encode_bmp(&raw, 10, 3, 0, 1, 10, 5);
        assert_eq!(&bmp[..2], b"BM");
        assert_eq!(bmp.len(), 54 + 32 * 5); // row 30 bytes padded to 32
    }

    /// Real capture check: `MAANIKKI_GEOMETRY_PNG=/path/to/capture.png cargo test --lib real_capture -- --ignored --nocapture`
    #[test]
    #[ignore]
    fn real_capture_geometry() {
        let path = std::env::var("MAANIKKI_GEOMETRY_PNG").expect("set MAANIKKI_GEOMETRY_PNG");
        let img = image::open(&path).expect("open png").to_rgb8();
        let (w, h) = (img.width() as usize, img.height() as usize);
        let mut raw = Vec::with_capacity(w * h * 3);
        for p in img.pixels() {
            raw.extend_from_slice(&[p[2], p[1], p[0]]); // RGB -> BGR
        }
        let g = detect_geometry(&raw, w, h, 3, None);
        println!("{path}: {w}x{h} -> {g:?}");
    }

    #[test]
    fn vk_mapping_basics() {
        assert_eq!(vk_to_mac(87), Some(13)); // W
        assert_eq!(vk_to_mac(27), Some(53)); // Esc
        assert_eq!(vk_to_mac(32), Some(49)); // Space
        assert_eq!(vk_to_mac(77), Some(46)); // M
        assert_eq!(vk_to_mac(255), None);
    }
}

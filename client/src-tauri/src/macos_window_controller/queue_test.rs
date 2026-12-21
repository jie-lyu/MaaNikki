//! Optional integration test. Real MaaFramework queue and CGEvents, synthetic frame,
//! no game, no actual CGEventPost symbol in the test build.
use super::*;
use std::sync::atomic::{AtomicUsize, Ordering};

pub const WINDOW: u32 = u32::MAX - 1;
static EVENTS: Mutex<Vec<(u32, u32, u64)>> = Mutex::new(Vec::new());
static POINTER: Mutex<Option<(f64, f64)>> = Mutex::new(None);
static KEY_TEXT: Mutex<Vec<Vec<u16>>> = Mutex::new(Vec::new());
static LOSE_FOCUS_AFTER: AtomicUsize = AtomicUsize::new(usize::MAX);

extern "C" {
    fn CGEventGetType(event: *const c_void) -> u32;
    fn CGEventGetFlags(event: *const c_void) -> u64;
    fn CGEventKeyboardGetUnicodeString(
        event: *const c_void,
        capacity: usize,
        actual: *mut usize,
        buffer: *mut u16,
    );
}

pub fn is_fixture(mode: InputMode) -> bool {
    matches!(
        mode,
        InputMode::Session {
            window_id: WINDOW,
            pid: -1
        }
    ) && EVENTS.lock().unwrap().len() < LOSE_FOCUS_AFTER.load(Ordering::Relaxed)
}

pub fn cursor() -> Option<(f64, f64)> {
    *POINTER.lock().unwrap()
}

pub unsafe fn record(tap: u32, event: *const c_void, point: Option<(f64, f64)>) {
    let kind = CGEventGetType(event);
    EVENTS
        .lock()
        .unwrap()
        .push((tap, kind, CGEventGetFlags(event)));
    if matches!(kind, 10 | 11) {
        let mut count = 0;
        CGEventKeyboardGetUnicodeString(event, 0, &mut count, std::ptr::null_mut());
        let mut units = vec![0; count];
        if count != 0 {
            CGEventKeyboardGetUnicodeString(event, count, &mut count, units.as_mut_ptr());
        }
        KEY_TEXT.lock().unwrap().push(units);
    }
    if matches!(kind, 5 | 6 | 7 | 27) {
        *POINTER.lock().unwrap() = point;
    }
}

struct Camera;
impl CustomControllerCallback for Camera {
    fn connect(&self) -> bool {
        true
    }
    fn request_uuid(&self) -> Option<String> {
        Some("fixture".into())
    }
    fn screencap(&self) -> Option<Vec<u8>> {
        Some(encode_bmp(
            &vec![80; 1280 * 752 * 3],
            1280,
            3,
            0,
            0,
            1280,
            752,
        ))
    }
}

#[test]
#[ignore = "requires MAANIKKI_TEST_DYLIB pointing to libMaaFramework.dylib"]
fn controller_queue() {
    let lib = std::env::var_os("MAANIKKI_TEST_DYLIB").unwrap();
    maa_framework::load_library(std::path::Path::new(&lib)).unwrap();
    let mode = InputMode::Session {
        window_id: WINDOW,
        pid: -1,
    };
    let native = Controller::new_macos(WINDOW, 1, mode.native_method()).unwrap();
    assert_eq!(native.info().unwrap()["input_method"], 0);
    let missing = MacWindowController::new(
        native,
        WINDOW,
        InputMode::Session {
            window_id: WINDOW,
            pid: -2,
        },
    );
    assert!(!missing.key_down(77)); // missing owner, even with valid VK
    assert!(missing.key_up(77)); // nothing to release
    assert!(!missing.input_text("1"));
    assert!(!mac::post_session_text(InputMode::Native(1), "1"));
    drop(missing);
    let inner = Controller::new_custom(Camera).unwrap();
    let wrapper = MacWindowController::new(inner, WINDOW, mode);
    assert!(!wrapper.touch_down(0, 44, 33, 1)); // no geometry
    for invalid in ["", "ok\n", "a\rb", "x\t", "a\u{1b}", "a\u{2028}"] {
        assert!(!wrapper.input_text(invalid));
    }
    assert!(!wrapper.key_down(255));
    assert!(EVENTS.lock().unwrap().is_empty());
    let c = Controller::new_custom(wrapper).unwrap();
    macro_rules! post {
        ($op:expr) => {
            assert!(c.wait($op.unwrap()).succeeded(), "{}", stringify!($op))
        };
    }
    post!(c.post_connection());
    assert_eq!(c.info().unwrap()["session_input"], true);
    post!(c.post_screencap());
    let image = c.cached_image().unwrap();
    assert_eq!((image.width(), image.height()), (1280, 720));
    post!(c.post_click_key(77));
    post!(c.post_click(44, 33));
    assert_eq!(cursor(), Some((54.0, 85.0)));
    post!(c.post_touch_down(0, 100, 120, 1));
    post!(c.post_touch_move(0, 110, 130, 1));
    post!(c.post_touch_up(0));
    post!(c.post_scroll(0, -120));
    post!(c.post_relative_move(15, -2));
    post!(c.post_key_down(16));
    post!(c.post_key_down(4)); // scene middle mouse
    post!(c.post_inactive());
    let events = EVENTS.lock().unwrap().clone();
    assert!(events.iter().all(|e| e.0 == 1), "{events:?}");
    let kinds: Vec<_> = events.iter().map(|e| e.1).collect();
    assert_eq!(&kinds[..9], &[10, 11, 5, 1, 2, 5, 1, 6, 2]);
    // MaaFramework moves the pointer before starting the phased scroll.
    assert_eq!(&kinds[9..16], &[5, 22, 22, 22, 22, 22, 5]);
    // CoreGraphics creates flagsChanged (12) for Shift, not a regular character.
    assert_eq!(&kinds[16..], &[12, 25, 12, 26]);
    assert_eq!(events[17].2, 1 << 17);
    assert_eq!(events[19].2, 0);

    post!(c.post_key_down(17));
    assert!(!c.wait(c.post_input_text("1").unwrap()).succeeded());
    post!(c.post_key_up(17));
    assert_eq!(EVENTS.lock().unwrap().len(), events.len() + 2);

    EVENTS.lock().unwrap().clear();
    KEY_TEXT.lock().unwrap().clear();
    post!(c.post_input_text("1")); // default party chat message
    post!(c.post_input_text("中A e\u{301}🪡👩‍💻"));
    let expected = ["1", "中", "A", " ", "e\u{301}", "🪡", "👩‍💻"];
    let events = EVENTS.lock().unwrap().clone();
    let text = KEY_TEXT.lock().unwrap().clone();
    assert_eq!(events.len(), expected.len() * 2);
    assert_eq!(text.len(), events.len());
    for (i, glyph) in expected.iter().enumerate() {
        assert_eq!(events[2 * i], (1, 10, 0));
        assert_eq!(events[2 * i + 1], (1, 11, 0));
        assert_eq!(text[2 * i], glyph.encode_utf16().collect::<Vec<_>>());
        assert!(text[2 * i + 1].is_empty());
    }

    // Lose focus immediately after the first down. Release it without any
    // payload, fail the queue action and never type the second character.
    EVENTS.lock().unwrap().clear();
    KEY_TEXT.lock().unwrap().clear();
    LOSE_FOCUS_AFTER.store(1, Ordering::Relaxed);
    let result = c.wait(c.post_input_text("暖暖").unwrap());
    LOSE_FOCUS_AFTER.store(usize::MAX, Ordering::Relaxed);
    assert!(!result.succeeded());
    assert_eq!(&*EVENTS.lock().unwrap(), &[(1, 10, 0), (1, 11, 0)]);
    assert_eq!(&*KEY_TEXT.lock().unwrap(), &[vec!['暖' as u16], vec![]]);
}

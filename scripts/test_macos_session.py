"""Exercise macOS input routing without posting any system events."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
import macos_window as mw
from navigation.controller import ForegroundInput, NavigationError

SWITCH = "MAANIKKI_MACOS_SESSION_INPUT"


class SessionInputTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {SWITCH: "1"})
        env.start()
        self.addCleanup(env.stop)
        self.ctrl = Mock()
        self.ctrl.info = dict(controller="nikki-macos", window_id=91, session_input=True)
        self.ctrl.post_key_down.return_value.wait.return_value.succeeded = True
        self.ctrl.post_key_up.return_value.wait.return_value.succeeded = True

    def inputs(self):
        with patch.object(sys, "platform", "darwin"), patch.object(mw, "MacGameWindow"):
            inputs = ForegroundInput(self.ctrl, lambda: False)
        inputs.check = Mock()
        return inputs

    def test_scene_press_release_and_cleanup_use_only_controller(self):
        with patch.object(mw, "_libs", side_effect=AssertionError("agent used CoreGraphics")):
            inputs = self.inputs()
            for button in range(5):
                inputs.mouse_down(button)
                if button % 2:
                    inputs.mouse_up(button)
                else:
                    inputs.release_mouse(button)
            self.assertEqual(inputs.buttons, set())
            for fn in (self.ctrl.post_key_down, self.ctrl.post_key_up):
                self.assertEqual(fn.call_args_list, [call(v) for v in (1, 2, 4, 5, 6)])
            self.ctrl.post_touch_up.assert_not_called()
            self.assertFalse(mw.mouse_button(0, down=True))
            self.assertFalse(mw.send_command_q(42))

    def test_controller_failure_never_falls_back(self):
        inputs = self.inputs()
        self.ctrl.post_key_down.return_value.wait.return_value.succeeded = False
        with patch.object(mw, "_libs", side_effect=AssertionError("HID fallback")):
            with self.assertRaises(NavigationError):
                inputs.mouse_down(2)
            inputs.release_mouse(2)
            self.ctrl.post_key_up.assert_called_once_with(4)

    def test_both_sides_must_agree(self):
        del self.ctrl.info["session_input"]
        with self.assertRaises(NavigationError):
            self.inputs()
        self.ctrl.info["session_input"] = True
        del os.environ[SWITCH]
        with self.assertRaises(NavigationError):
            self.inputs()
        os.environ[SWITCH] = "true"
        with self.assertRaises(ValueError):
            mw.mouse_button(0, down=True)

    def test_legacy_profile_and_marker_state(self):
        cg = Mock()
        with patch.object(mw, "_libs", return_value=(cg, None, None)):
            mw.key_pressed(77)
            cg.CGEventSourceKeyState.assert_called_once_with(0, 46)
            del os.environ[SWITCH]
            del self.ctrl.info["session_input"]
            mw.key_pressed(77)
            cg.CGEventSourceKeyState.assert_called_with(1, 46)
            with patch.object(mw, "mouse_button", return_value=True) as mouse:
                inputs = self.inputs()
                inputs.mouse_down(0)
                inputs.mouse_up(0)
                self.assertEqual(mouse.call_args_list, [call(0, down=True), call(0, down=False)])
                self.ctrl.post_key_down.assert_not_called()


if __name__ == "__main__":
    unittest.main()

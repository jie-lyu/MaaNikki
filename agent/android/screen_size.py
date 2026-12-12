"""The frame size and the movement controls' default places on it (refactor stage 4: a leaf module).

It imports nothing of the agent, so recognition modules can measure against these without importing android/__init__
or gesture (both on the package's import cycle). android.FRAME_SIZE, gesture.Layout and gesture.DEFAULT_LAYOUT are
these same objects (moved verbatim; scripts/test_android_screen_size.py)."""
from __future__ import annotations

from dataclasses import dataclass

FRAME_SIZE = (1280, 720)


@dataclass(frozen=True)
class Layout:
    """Where the movement controls are on the 1280x720 frame. The defaults were measured on BlueStacks Air with the
    default HUD (phase E research); the player can move them, so recognition is to replace these later."""
    joystick: tuple[int, int] = (212, 572)
    ring: int = 73  # the joystick ring's radius: a magnitude of 1 pushes the knob to it
    jump: tuple[int, int] = (965, 537)


DEFAULT_LAYOUT = Layout()

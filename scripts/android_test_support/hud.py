"""A scoped stand-in for android.walk_hud.missing on the simulators' frames, which carry no pixels."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from android import walk_hud


def pixel_free(real):
    """walk_hud.missing for the fake walks' frames (objects without pixels): the HUD elements a frame's ``hidden``
    attribute names (none: exposed); a real image (anything with a ``shape``) goes through ``real``."""
    def missing(frame, **options):
        if hasattr(frame, "shape"):
            return real(frame, **options)
        return tuple(getattr(frame, "hidden", ()))
    return missing


def pixel_free_frames() -> None:
    """Patch walk_hud.missing with pixel_free until the calling test module's tests have run (call it from
    setUpModule; the patch is undone by unittest's module cleanup)."""
    patcher = patch.object(walk_hud, "missing", pixel_free(walk_hud.missing))
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)

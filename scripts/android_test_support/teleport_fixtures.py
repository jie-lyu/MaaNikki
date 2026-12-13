"""The map instance, account stand-ins, route clock and module fixture the teleport tests
(scripts/test_android_teleport_*.py) share: moved verbatim from test_android_teleport.py (refactor lead 122).

setUpModule is imported by name into each of those files (unittest runs the set-up of the module a test
class belongs to, and pairs it with that module's cleanups), so each file patches walk_hud.missing for its
own tests only."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from android import account, teleport
from android_test_support import hud

ROOT = Path(__file__).resolve().parents[2]


def setUpModule():
    hud.pixel_free_frames()  # the fake frames carry no pixels: the HUD's pixel check passes on them


WORLD = teleport.WorldMap(resource=ROOT / "resource")


ACCOUNT = "0123456789abcdef"  # the account key android.account.identify gives in these runs


CONFIRM_FRAME = SimpleNamespace(index=-1)  # the fresh HUD capture an account confirmation is made on


class Accounts:
    """Stand-in for android.account in the route's tests: ``identify(rt)`` (default: a Binding of ACCOUNT) and
    ``confirm(rt, binding)`` (default: the same account on CONFIRM_FRAME), the confirmations counted."""
    Unidentified = account.Unidentified
    refusal = staticmethod(account.refusal)

    def __init__(self, identify=None, confirm=None):
        self._identify = identify or (lambda rt: account.Binding(ACCOUNT, SimpleNamespace(index=-2)))
        self._confirm = confirm or (lambda rt, binding: account.Binding(binding.key, CONFIRM_FRAME))
        self.confirms = 0

    def identify(self, rt):
        return self._identify(rt)

    def confirm(self, rt, binding):
        self.confirms += 1
        return self._confirm(rt, binding)


SAFE_NOON = __import__("datetime").datetime(2026, 11, 26, 4, 0, tzinfo=__import__("datetime").timezone.utc)  # 12:00 UTC+8


DAY = __import__("datetime").date(2026, 11, 26)  # the game day of SAFE_NOON

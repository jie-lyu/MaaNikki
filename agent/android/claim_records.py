"""Per-account records of claims sent and not yet seen to land, shared by the Android claim tasks (奇迹之旅奖励 in
monthly.py, 朝夕心愿 / 星海拾光 in daily.py), so that a restart never sends the same claim again (reviews
p6-monthly-r1, 1 and p7-daily-r1, 1).

A task tells the game account on the HUD (account.identify) before anything is sent and keeps one PendingRecord for it
(android.account.record_path). A key is marked right before its claim tap (a record that cannot be written
raises RecordError: no tap), taken back after a tap call that did not complete only when the input count proves
nothing went down (take_back_if_unsent), and cleared when the task sees that claim landed. A record that cannot be
read refuses too (RecordError)."""
from __future__ import annotations

from datetime import datetime, timezone
import json

from android.account_paths import record_path


class RecordError(Exception):
    """A record of a task cannot be read or written: the tap it guards is not sent."""


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sent_inputs():
    """The Android inputs this process has sent (host.DeviceInputState.inputs: counted right before a touch's first
    contact goes down), or None when it cannot be read."""
    try:
        from android.device import device_input
        return device_input().inputs
    except Exception:  # noqa: BLE001 - unreadable: every tap counts as possibly sent
        return None


def take_back_if_unsent(before, now, clear):
    """After a recorded tap that did not end in a send (a stop, a refusal, an exception): call ``clear`` only when the
    input counts prove nothing went down (``before``: sent_inputs before the tap call, ``now``: after it). An
    unreadable count, or a count that moved, keeps the record (the tap may have gone out); a record that cannot be
    removed stays too (the safe side: it only refuses)."""
    if before is None or now is None or now != before:
        return
    try:
        clear()
    except RecordError:
        pass


class StepNotDone(Exception):
    """An optional step of a wish task (C the photo, D the like) stopped before its own tap went out (risk 709): the
    input counts prove nothing went down since just before that tap was decided, and the step's day record holds
    nothing for it (never written, or taken back: not_recorded). ``error``: the stop itself (its message and frames).
    The wish task may then walk back from a page it recognises and go on (daily.optional_step); every other stop of
    the step stays final."""

    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


def not_recorded(before, now, record, key) -> bool:
    """After a stop around a recorded tap that was not sent: True only when the input counts ``before`` and ``now``
    are both read and equal (nothing went down) and a fresh read of ``record`` holds no ``key`` (taken back); an
    unreadable count or record counts as recorded (the safe side: the stop stays final)."""
    if before is None or now is None or now != before:
        return False
    try:
        return key not in record.load()["pending"]
    except (RecordError, KeyError, TypeError):
        return False


class PendingRecord:
    """The keys of one game account (``binding``: android.account.Binding) whose claim was sent and not seen to
    land since: the file ``name`` in the account's record folder under the data folder ``root``, ``{"pending": {key:
    {"sent_at": ...}}}``; ``keys`` the keys it may hold (anything else: the file is broken), ``broken`` the fixed
    message of RecordError (no OCR text, no account key). ``binding`` must still be valid (no focus change since it
    was told) whenever the record decides or changes anything; the task checks that."""

    def __init__(self, root, binding, name, keys, broken):
        self.binding, self.name, self.valid_keys, self.broken = binding, name, frozenset(keys), broken
        try:
            self.path = record_path(root, binding.key, name)
        except ValueError as error:
            raise RecordError(broken) from error

    def load(self) -> dict:
        empty = {"schema_version": 1, "scope": "android_game_account", "account": self.binding.key, "pending": {}}
        try:
            if not self.path.exists():
                return empty
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            raise RecordError(self.broken) from error
        pending = data.get("pending") if isinstance(data, dict) else None
        if not isinstance(pending, dict) or data.get("account") != self.binding.key \
                or any(key not in self.valid_keys or not isinstance(entry, dict) for key, entry in pending.items()):
            raise RecordError(self.broken)
        return data

    def keys(self) -> set:
        return set(self.load()["pending"])

    def _change(self, change):
        from android.device import exclusive_file_lock
        from file_io import write_json
        try:
            with exclusive_file_lock(self.path.with_name(self.name.rsplit(".", 1)[0] + ".lock")):
                data = self.load()
                if change(data["pending"]):
                    write_json(self.path, data)
        except (OSError, ValueError) as error:
            raise RecordError(self.broken) from error

    def mark(self, key):
        self._change(lambda pending: pending.__setitem__(key, {"sent_at": now_text()}) or True)

    def clear(self, key, when=None):
        """Remove ``key``; with ``when``, only if ``when()`` still holds under the record's lock (e.g. no stop and the
        account still bound: checked right before the removal, not before taking the lock)."""
        self._change(lambda pending: (when is None or bool(when())) and pending.pop(key, None) is not None)

    def replace(self, key, entry):
        """Set ``key`` to ``entry``: the entry it replaced (None: none), for put_back."""
        previous = []
        self._change(lambda pending: previous.append(pending.get(key)) or pending.__setitem__(key, entry) or True)
        return previous[0] if previous else None

    def put_back(self, key, previous):
        """Undo replace: ``key`` back to ``previous``, removed only when there was none (risk 730: a refused tap of the
        like's dev override must not lose the day's own entry)."""
        if previous is None:
            return self.clear(key)
        self._change(lambda pending: pending.__setitem__(key, previous) or True)

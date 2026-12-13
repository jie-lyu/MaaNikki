"""The user-stop answer (android.target.user_stop, reached through android.device.android_user_stop) for every way a
stop reaches a task: the stop request on disk or the client's stop pipe line, the running task's tasker stopping, not
stopping or failing to answer, no session registered, a session registered by android.session.android_session and
then cleared, a cached session entered again, a nested callback on another thread, a second run in the same process,
a registration that failed.
The answer table is pinned (the refactor that moved the registration into android.task_context must not change one
cell), the question never touches the controller or the tasker beyond ``stopping``, and four structural mutations of
user_stop (the registration read from nowhere, a failed query counted as a stop, either disk check ignored) each change
the table, as does one of android_session (a reused session left without its new context)."""
from __future__ import annotations

from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()

from android import device, target  # noqa: E402
from android import session as session_module  # noqa: E402
from android_test_support.backend import FreshAndroidState  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402


class Tasker:
    """A tasker whose ``stopping`` answers ``answer`` (True, False, or "raise" while ``failing``), counting queries;
    its controller records anything it is asked."""

    def __init__(self, answer):
        self.answer, self.queries, self.failing = answer, 0, True
        self.controller = Mock()
        self.post_stop = Mock()
        self.on_query = None

    @property
    def stopping(self):
        self.queries += 1
        if self.on_query is not None:
            self.on_query()
        if self.answer == "raise":
            if self.failing:
                raise RuntimeError("agent channel closed")
            return False
        return self.answer


class StopPathCase(FreshAndroidState):
    """The scenarios and their pinned answers (no tests of its own)."""

    maxDiff = None

    def request_stop(self):
        path = self.state.stop_request()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stop", encoding="utf-8")
        return path

    def clear_request(self):
        path = self.state.stop_request()
        if path.exists():
            path.unlink()

    def registered(self, tasker, task_id=1):
        """android.session.android_session around a task of ``tasker`` (the real registration)."""
        session_module._SESSIONS.clear()
        self.addCleanup(session_module._SESSIONS.clear)
        return session_module.android_session(SimpleNamespace(tasker=tasker), task_id)

    def table(self, stop):
        """Every scenario's answers (and the tasker queries they made) for the user_stop function ``stop``."""
        out = {}
        out["nothing"] = (stop(), stop(ask_tasker=False))
        self.request_stop()
        out["disk, no session"] = (stop(), stop(ask_tasker=False))
        self.clear_request()
        self.state.client_stopped = True
        out["pipe, no session"] = (stop(), stop(ask_tasker=False))
        self.state.client_stopped = False
        for answer in (True, False, "raise"):
            tasker = Tasker(answer)
            with self.registered(tasker) as active:
                out[f"tasker {answer}"] = (active is not None, stop(), stop(ask_tasker=False), tasker.queries)
                self.request_stop()
                out[f"tasker {answer} + disk"] = (stop(), stop(ask_tasker=False), tasker.queries)
                self.clear_request()
                tasker.failing = False
                tasker.answer = False if answer == "raise" else answer
            out[f"tasker {answer} cleared"] = (stop(), stop(ask_tasker=False), tasker.queries)
            self.assertEqual(tasker.controller.mock_calls, [])  # the question sends nothing
            tasker.post_stop.assert_not_called()
        tasker = Tasker(False)
        tasker.on_query = self.request_stop  # published while the client answers "not stopping"
        with self.registered(tasker):
            out["published during the query"] = (stop(), tasker.queries)
        self.clear_request()
        tasker = Tasker(True)
        with self.registered(tasker):
            seen = {}
            plain = threading.Thread(target=lambda: seen.setdefault("plain", stop()))
            plain.start()
            plain.join()

            def nested():
                with session_module.android_session(SimpleNamespace(tasker=tasker), 1) as inner:
                    seen["nested"] = (inner is not None, stop())
                seen["after nested"] = stop()
            other = threading.Thread(target=nested)
            other.start()
            other.join()
            with session_module.android_session(SimpleNamespace(tasker=None), 1) as none:
                seen["no tasker inside"] = (none, stop())
            seen["outer still"] = stop()
            tasker.answer = False  # the run's end: the tasker no longer stopping, so its session is kept
        out["threads"] = tuple(sorted(seen.items()))
        first, second = Tasker(True), Tasker(False)
        with self.registered(first):
            out["run 1"] = stop()
            first.answer = False
        with self.registered(second, task_id=2):
            out["run 2"] = (stop(), first.queries, second.queries)
        out["after both runs"] = stop()
        tasker = Tasker(True)
        with patch.object(session_module, "AndroidSession", side_effect=RuntimeError("registration failed")):
            with self.assertRaises(RuntimeError):
                with self.registered(tasker):
                    pass
        out["failed registration"] = (stop(), tasker.queries)
        return out

    def reentry(self, module):
        """The same tasker and task id entered twice through ``module``'s android_session (its cache kept between the
        two, a fresh context the second time, the tasker stopping only then): whether the second entry reuses the
        first session, and the tasker-only stop answer inside it."""
        module._SESSIONS.clear()
        self.addCleanup(module._SESSIONS.clear)
        tasker = Tasker(False)
        with module.android_session(SimpleNamespace(tasker=tasker), 7) as first:
            pass
        tasker.answer = True
        with module.android_session(SimpleNamespace(tasker=tasker), 7) as second:
            out = (second is first, target.user_stop(), target.user_stop(ask_tasker=False))
            tasker.answer = False
        return out

    EXPECTED = {
        "nothing": (False, False),
        "disk, no session": (True, True),
        "pipe, no session": (True, True),
        "tasker True": (True, True, False, 1),
        "tasker True + disk": (True, True, 1),
        "tasker True cleared": (False, False, 2),  # the session's exit asks stopping once
        "tasker False": (True, False, False, 1),
        "tasker False + disk": (True, True, 1),
        "tasker False cleared": (False, False, 2),
        "tasker raise": (True, False, False, 1),
        "tasker raise + disk": (True, True, 1),
        "tasker raise cleared": (False, False, 2),
        "published during the query": (True, 1),
        "threads": (("after nested", False), ("nested", (True, True)), ("no tasker inside", (None, True)),
                    ("outer still", True), ("plain", False)),
        "run 1": True,
        "run 2": (False, 2, 1),
        "after both runs": False,
        "failed registration": (False, 0),
    }



class StopPathTests(StopPathCase):

    def test_the_answer_table(self):
        self.assertEqual(self.table(target.user_stop), self.EXPECTED)

    def test_the_device_entry_answers_the_same(self):
        self.assertEqual(self.table(device.android_user_stop), self.EXPECTED)

    def test_nothing_registered_is_no_stop_and_no_query(self):
        self.assertIsNone(session_module.active_session())
        self.assertFalse(target.user_stop())

    def test_a_reused_session_carries_its_new_context(self):
        self.assertEqual(self.reentry(session_module), (True, True, False))


class StopPathMutationTests(StopPathCase):
    """Each mutation of user_stop changes the answer table (the table can fail)."""

    MUTATIONS = {
        "registration read from nowhere": Mutation("user_stop", "active_session()", "None"),
        "a failed query counted as a stop": Mutation("user_stop", "pass", "return True"),
        "the first disk check ignored": Mutation("user_stop", "if _stop_request_on_disk():\n    return True", None),
        "the late disk check ignored": Mutation("user_stop", "return _stop_request_on_disk()", "return False"),
    }

    def test_every_mutation_changes_the_table(self):
        name = "android_target_stop_mutant"
        self.addCleanup(sys.modules.pop, name, None)
        for label, mutation in self.MUTATIONS.items():
            with self.subTest(label):
                mutant = load("target", name, mutation)
                self.assertNotEqual(self.table(mutant.user_stop), self.EXPECTED)

    def test_the_unmutated_source_reproduces_the_table(self):
        name = "android_target_stop_copy"
        self.addCleanup(sys.modules.pop, name, None)
        source = load("target", name)
        self.assertEqual(self.table(source.user_stop), self.EXPECTED)

    def test_a_reused_session_without_its_new_context_changes_the_answer(self):
        name = "android_session_stop_mutant"
        self.addCleanup(sys.modules.pop, name, None)
        mutant = load("session", name, Mutation("android_session", "session.context = context", None))
        self.assertEqual(self.reentry(mutant), (True, False, False))


if __name__ == "__main__":
    unittest.main()

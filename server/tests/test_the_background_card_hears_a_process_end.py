"""The "Running in the background" card hears about a process ending as soon as it ends.

The card is refreshed only by a `process` change, and two of the ways a process ends published none:

* **Stopping it.** `stop` took it out of the registry and terminated it, and told nobody. The card
  went on listing a dev server the agent had just stopped until the window was refocused a minute
  later, or the panel was remounted.
* **Exiting on its own.** That was published from `finished_since_last_look`, which runs on the
  scheduler's thirty-second tick. A build that finished read "running" for up to half a minute,
  and one started outside a chat was skipped before the publish, so it never got one at all.

Now each process has a watcher that publishes the moment it exits, and `stop` and `stop_all`
publish themselves.
"""

from __future__ import annotations

import time

import pytest

from kith.engine.run import processes as process_service
from kith.kernel import changes, session_context


@pytest.fixture(autouse=True)
def a_clean_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(process_service, "_LOG_DIR", tmp_path / "processes", raising=False)
    process_service.processes._running.clear()
    yield
    process_service.processes.stop_all()
    process_service.processes._running.clear()


@pytest.fixture
def heard(monkeypatch) -> list[str]:
    """The conversation of every `process` change, in order."""
    seen: list[str] = []
    real = changes.publish

    def spy(kind: str, conversation: str = "") -> None:
        if kind == "process":
            seen.append(conversation)
        real(kind, conversation)

    monkeypatch.setattr(changes, "publish", spy)
    return seen


def _until(condition, seconds: float = 3.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def test_stopping_a_process_tells_the_card(heard) -> None:
    with session_context.working_in("c-1"):
        process_service.processes.start("sleep 30", "server")
        heard.clear()
        process_service.processes.stop("server")

    assert "c-1" in heard, f"stopping published {heard}"


@pytest.fixture
def ends(monkeypatch) -> list[tuple[str, bool]]:
    """Each `process` change as (conversation, whether every process there read as finished).

    Recorded rather than cleared after `start`, so a slow machine cannot drop the exit event
    between `start` returning and the test looking: `start`'s own announcement reads "running",
    and only an event published after the exit reads "finished".
    """
    seen: list[tuple[str, bool]] = []
    real = changes.publish

    def spy(kind: str, conversation: str = "") -> None:
        if kind == "process":
            mine = [
                one
                for one in process_service.processes._running.values()
                if one.conversation_id == conversation
            ]
            seen.append((conversation, bool(mine) and not any(one.running for one in mine)))
        real(kind, conversation)

    monkeypatch.setattr(changes, "publish", spy)
    return seen


def test_a_process_that_exits_on_its_own_tells_the_card_without_the_scheduler(ends) -> None:
    with session_context.working_in("c-1"):
        process_service.processes.start("sleep 1.5", "build")

    assert _until(lambda: ("c-1", True) in ends), f"a finished process waited for the 30-second tick: {ends}"


def test_a_process_started_outside_a_chat_still_tells_the_card(ends) -> None:
    process_service.processes.start("sleep 1.5", "loose")

    assert _until(lambda: ("", True) in ends), f"a process with no conversation never published: {ends}"


def test_stopping_everything_tells_each_card(heard) -> None:
    with session_context.working_in("c-1"):
        process_service.processes.start("sleep 30", "one")
    with session_context.working_in("c-2"):
        process_service.processes.start("sleep 30", "two")
    heard.clear()

    process_service.processes.stop_all()

    assert {"c-1", "c-2"} <= set(heard), heard

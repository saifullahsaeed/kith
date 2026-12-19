"""Stop reaches the command a turn is sitting in, and stopping an agent ends what it left running.

18 Dec 2026: a handler said "Stopped" about its balance agent while the agent sat out the rest of a
240-second `shell` wait on its tuning run — still showing as working — and the run itself went on
after the agent had stopped. Nothing could reach either: the switch was read between rounds, and
the turn was inside one call the whole time.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time

import pytest

from kith.engine.run import processes as process_service
from kith.infra import workspace
from kith.infra.workspace import shell
from kith.kernel import session_context, stopping, tool_output


@pytest.fixture(autouse=True)
def a_clean_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(process_service, "_LOG_DIR", tmp_path / "processes", raising=False)
    process_service.processes._running.clear()
    yield
    process_service.processes.stop_all()
    process_service.processes._running.clear()


@pytest.fixture
def a_turn():
    """A turn running in `c-1`, its switch armed, and disarmed afterwards."""
    events = {chat: stopping.arm(chat) for chat in ("c-1", "c-2")}
    yield
    for chat, event in events.items():
        stopping.disarm(chat, event)


@pytest.fixture
def workspace_root(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace.paths, "configured_root", lambda: tmp_path)
    # The gate is not what is under test, and inside a conversation it would read its mode.
    monkeypatch.setattr(shell.permissions, "require_command", lambda *_args, **_kw: None)
    return tmp_path


def _stop_soon(chat: str, after: float = 0.5) -> None:
    threading.Timer(after, stopping.stop, args=(chat,)).start()


def _gone(pid: int, within: float = 3.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


class TestTheSwitch:
    def test_nothing_running_was_not_asked(self):
        assert stopping.asked("nobody") is False
        assert stopping.asked("") is False

    def test_it_reads_as_asked_once_stopped(self, a_turn):
        assert stopping.asked("c-1") is False
        stopping.stop("c-1")
        assert stopping.asked("c-1") is True
        assert stopping.asked("c-2") is False


class TestAWaitOnABackgroundRun:
    def test_it_ends_when_its_turn_is_stopped(self, a_turn):
        with session_context.working_in("c-1"):
            process_service.processes.start("sleep 30", "tuning")
            _stop_soon("c-1")
            began = time.monotonic()
            process_service.processes.wait("tuning", 30)
        assert time.monotonic() - began < 5, "sat out the wait after Stop"

    def test_another_chats_stop_does_not_end_it(self, a_turn):
        stopping.stop("c-2")
        with session_context.working_in("c-1"):
            process_service.processes.start("sleep 30", "tuning")
            began = time.monotonic()
            process_service.processes.wait("tuning", 1.5)
        assert time.monotonic() - began >= 1.4


class TestACommandTheTurnIsIn:
    @pytest.mark.parametrize("watched", [False, True])
    def test_it_is_ended_not_handed_to_the_background(self, workspace_root, a_turn, watched):
        sink = tool_output.streaming(lambda _text: None) if watched else contextlib.nullcontext()
        _stop_soon("c-1")
        began = time.monotonic()
        with session_context.working_in("c-1"), shell.may_keep_running(), sink:
            result = workspace.run_command("echo started; sleep 30", timeout=60)
        assert time.monotonic() - began < 6, "ran on after Stop"
        assert result.running is None, "a stopped command must not live on in the background"
        assert result.exit_code != 0
        assert "started" in result.output

    def test_what_it_started_goes_with_it(self, workspace_root, a_turn, tmp_path):
        pid_file = tmp_path / "child.pid"
        _stop_soon("c-1", after=1.0)
        with session_context.working_in("c-1"), shell.may_keep_running():
            # The child outlives its shell: only ending the whole group gets it.
            workspace.run_command(f"sleep 60 & echo $! > {pid_file}; sleep 20", timeout=60)
        assert _gone(int(pid_file.read_text().strip())), "the command's child outlived Stop"

    def test_a_command_with_no_turn_runs_to_its_end(self, workspace_root):
        with shell.may_keep_running():
            result = workspace.run_command("sleep 0.6; echo done", timeout=20)
        assert result.exit_code == 0 and "done" in result.output


class TestEndingWhatAConversationRuns:
    def test_only_that_conversations_runs_end(self):
        with session_context.working_in("agent-1"):
            process_service.processes.start("sleep 30", "tuning")
            process_service.processes.start("sleep 30", "server")
        with session_context.working_in("chat-1"):
            process_service.processes.start("sleep 30", "dev")
        tuning = process_service.processes.mine("agent-1")[0].pgid

        ended = process_service.processes.stop_everything_of("agent-1")

        assert sorted(ended) == ["server", "tuning"]
        assert process_service.processes.mine("agent-1") == []
        theirs = process_service.processes.mine("chat-1")
        assert [one.name for one in theirs] == ["dev"] and theirs[0].running
        assert _gone(tuning)

    def test_no_conversation_ends_nothing(self):
        process_service.processes.start("sleep 30", "loose")
        assert process_service.processes.stop_everything_of("") == []
        assert process_service.processes.mine()[0].running

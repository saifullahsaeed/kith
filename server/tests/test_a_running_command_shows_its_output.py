"""A command's output reaches the window while it runs, not only when it returns.

A two-minute build was a spinning row for two minutes: the shell writes everything a command prints
to a log as it prints it, but nothing carried that out until the result. `kernel/tool_output` is the
carrier and `shell._wait_showing` reads the log as it grows.
"""

from __future__ import annotations

import time

import pytest

from kith.infra import workspace
from kith.infra.workspace import shell
from kith.kernel import tool_output


@pytest.fixture
def workspace_root(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace.paths, "configured_root", lambda: tmp_path)
    return tmp_path


def _run(command: str, wait: int = 20):
    seen: list[tuple[float, str]] = []
    with tool_output.streaming(lambda text: seen.append((time.monotonic(), text))), shell.may_keep_running():
        result = workspace.run_command(command, timeout=wait)
    return result, seen, time.monotonic()


def test_output_arrives_before_the_command_ends(workspace_root):
    result, seen, ended = _run("echo first; sleep 1.5; echo second")
    assert result.exit_code == 0
    early = [text for at, text in seen if ended - at > 0.8]
    assert any("first" in text for text in early), seen
    # The result still carries everything; the stream is a view, not the record.
    assert "first" in result.output and "second" in result.output


def test_colour_codes_are_not_shown_as_text(workspace_root):
    _, seen, _ = _run("printf '\\033[31mred\\033[0m\\n'; sleep 1")
    shown = "".join(text for _, text in seen)
    assert "red" in shown and "\x1b" not in shown


def test_nothing_is_read_with_nobody_watching(workspace_root, monkeypatch):
    def read(*_):
        raise AssertionError("read the log with no sink open")

    monkeypatch.setattr(shell, "_show_new", read)
    with shell.may_keep_running():
        result = workspace.run_command("echo quiet; sleep 0.6", timeout=20)
    assert "quiet" in result.output


def test_a_command_past_the_wait_is_still_handed_over(workspace_root):
    result, seen, _ = _run("echo started; sleep 30", wait=1)
    try:
        assert result.running is not None, "a slow command must still move to the background"
        assert any("started" in text for _, text in seen)
    finally:
        if result.running is not None:
            result.running.process.kill()

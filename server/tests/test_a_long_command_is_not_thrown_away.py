"""A command that runs long, or says a lot, is not thrown away.

`shell` kept the first 8,000 characters of what a command printed and killed anything still
running at 180 seconds. Both lost the part that mattered. A build's error is at the *end* of its
output, so the head-only cut kept the banner and dropped the reason. And a command killed at the
deadline took everything it had printed with it, so the only move left was to run it again and
lose it again.

Now it is under the one rule every tool is (`tools.output`, since 2026-12-04):

* up to 50 KiB of output comes back whole, whether the command worked or failed;
* past that, the whole output is saved in the chat's offload folder (`.kith/offload/<chat>/`, kept
  a week) and
  the result is its start and its end — the end is where the error and the count are — naming
  that file;
* a command still running at the wait is handed to the background-process registry, not killed.
  It carries on, and `shell` with its name follows it to the end (`check_process` underneath).

Only the `shell` tool gets the last one. `grep`, `list_files` and `fetch_url` also go through
`run_command`, cannot follow a process they did not start, and keep their deadline.
"""

from __future__ import annotations

import os
import shlex
import time
from pathlib import Path

import pytest

from kith.engine.run import processes as process_service
from kith.infra import workspace
from kith.infra.workspace import WorkspaceError
from kith.kernel import session_context
from kith.services import offload
from kith.services.turn import frozen
from kith.tools import code, computer, output, registry

#: What a handler is passed and ignores — every one shares the `(path, args)` signature.
_UNUSED = Path(".")


@pytest.fixture(autouse=True)
def a_clean_registry():
    """The registry is one per process. A handed-over `sleep` must not outlive its test, and
    must not be found by the next one."""
    process_service.processes._running.clear()
    yield
    process_service.processes.stop_all()
    process_service.processes._running.clear()


@pytest.fixture
def a_short_wait(monkeypatch):
    """The shell's patience, cut from three minutes to two seconds, so a test can outlast it.

    Two rather than one so that a login shell slow to start on a loaded machine has still
    printed its first line by the time the wait ends."""
    monkeypatch.setattr(workspace.shell, "_EXEC_TIMEOUT", 2)


def _shell(command: str) -> dict:
    return computer.shell(_UNUSED, {"command": command})


def _python(script: str) -> str:
    return f"python3 -c {shlex.quote(script)}"


def _registered(name: str) -> process_service.Background:
    return next(one for one in process_service.processes._running.values() if one.name == name)


class TestUpToFiftyKibComesBackWhole:
    def test_an_output_past_the_old_eight_thousand_cut_arrives_whole(self):
        out = _shell(_python("print('FIRST' + 'x' * 25000 + 'LAST')"))

        assert out["exitCode"] == 0
        assert "FIRST" in out["output"] and "LAST" in out["output"], "the end was cut off"
        assert "outputFile" not in out, "nothing needed saving"

    def test_a_short_failure_arrives_whole(self):
        script = "import sys; print('FIRST' + 'x' * 5000); sys.stderr.write('the real cause'); sys.exit(2)"
        out = _shell(_python(script))

        assert out["exitCode"] == 2
        assert "FIRST" in out["output"] and "the real cause" in out["output"]
        assert "outputFile" not in out


class TestBeyondThatTheWholeOutputIsSaved:
    @pytest.fixture
    def a_long_success(self):
        with session_context.working_in("c-1"):
            return _shell(_python("print('FIRST' + 'x' * 100000 + 'LAST')"))

    def test_the_whole_output_is_saved_in_the_turns_scratch_area(self, a_long_success):
        saved = Path(a_long_success["outputFile"])

        assert saved.parent == offload._dir("c-1"), "it is not where the turn's spill lives"
        text = saved.read_text()
        assert text.startswith("FIRST") and "LAST" in text and len(text) > 100_000

    def test_what_comes_back_is_a_preview_that_names_the_file(self, a_long_success):
        preview = a_long_success["output"]

        assert len(preview) <= output.INLINE_CHARS < len(Path(a_long_success["outputFile"]).read_text())
        assert "FIRST" in preview and "LAST" in preview, "a preview shows the start and the end"
        assert a_long_success["outputFile"] in preview
        assert a_long_success["exitCode"] == 0

    def test_the_file_is_still_there_when_the_chats_next_turn_starts(self, a_long_success):
        """The path is in the replayed history of every later turn, so it has to outlive this one."""
        frozen._spill_for("c-1")

        assert Path(a_long_success["outputFile"]).exists()


class TestAFailureKeepsItsEnding:
    @pytest.fixture
    def a_long_failure(self):
        script = (
            "import sys; print('BANNER'); print('noise\\n' * 20000); "
            "sys.stderr.write('Error: the real cause\\n'); sys.exit(3)"
        )
        return _shell(_python(script))

    def test_a_failure_under_fifty_kib_comes_back_whole(self):
        """It used to be cut past about ten thousand. A failure is where the detail is wanted."""
        script = "import sys; print('FIRST' + 'x' * 20000); sys.stderr.write('the real cause'); sys.exit(2)"
        out = _shell(_python(script))

        assert out["exitCode"] == 2
        assert "FIRST" in out["output"] and "the real cause" in out["output"]
        assert "outputFile" not in out

    def test_the_error_at_the_end_is_in_what_comes_back(self, a_long_failure):
        assert a_long_failure["exitCode"] == 3
        assert "Error: the real cause" in a_long_failure["output"]

    def test_so_is_the_start(self, a_long_failure):
        assert "BANNER" in a_long_failure["output"]

    def test_what_comes_back_is_within_the_rule(self, a_long_failure):
        assert len(a_long_failure["output"]) <= output.INLINE_CHARS

    def test_and_the_rest_is_in_the_file(self, a_long_failure):
        text = Path(a_long_failure["outputFile"]).read_text()

        assert text.count("noise") == 20000 and "Error: the real cause" in text


@pytest.mark.usefixtures("a_short_wait")
class TestACommandPastTheWaitIsNotKilled:
    def test_it_comes_back_at_the_wait_still_running(self):
        started = time.monotonic()
        out = _shell("echo started; sleep 8; echo finished")

        assert time.monotonic() - started < 6, "it waited for the command instead of handing it over"
        assert out["running"] is True
        assert out["process"].startswith("shell-")
        assert "exitCode" not in out, "a running command has no exit code to report"

    def test_what_it_printed_before_the_wait_comes_back_with_it(self):
        out = _shell("echo started; sleep 8")

        assert "started" in out["output"]

    def test_the_result_says_how_to_follow_it(self):
        out = _shell("sleep 8")

        assert f"`shell` with name '{out['process']}'" in out["output"]
        assert "`stop`" in out["output"]

    def test_it_carries_on_after_the_wait(self, never_the_real_workspace):
        marker = never_the_real_workspace / "landed"
        _shell(f"sleep 4; echo yes > {shlex.quote(str(marker))}")
        assert not marker.exists(), "the command finished inside the wait; the test proves nothing"

        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.1)

        assert marker.exists(), "it was stopped at the wait"

    def test_check_process_follows_it_to_the_end_with_only_what_is_new(self):
        out = _shell("echo started; sleep 4; echo finished")

        ended = code.check_process(_UNUSED, {"name": out["process"], "wait": 15})

        assert ended["alive"] is False and ended["exitCode"] == 0
        assert "finished" in ended["output"]
        assert "started" not in ended["output"], "it repeated what the shell result already showed"

    def test_a_failure_after_the_wait_reports_its_exit_code(self):
        out = _shell("sleep 4; exit 4")

        ended = code.check_process(_UNUSED, {"name": out["process"], "wait": 15})

        assert ended["exitCode"] == 4

    def test_its_output_file_keeps_everything_it_printed(self):
        out = _shell("echo started; sleep 4; echo finished")
        code.check_process(_UNUSED, {"name": out["process"], "wait": 15})

        text = Path(out["outputFile"]).read_text()

        assert "started" in text and "finished" in text

    def test_it_belongs_to_the_conversation_that_ran_it(self):
        with session_context.working_in("c-1"):
            out = _shell("sleep 8")

        mine = process_service.processes.check(conversation_id="c-1")["running"]
        theirs = process_service.processes.check(conversation_id="c-2")["running"]

        assert [one["name"] for one in mine] == [out["process"]]
        assert theirs == []

    def test_it_is_in_a_process_group_of_its_own(self):
        """Stopping it signals its group. Had it shared the server's, `stop_process` would have
        taken the server down with it."""
        out = _shell("sleep 8")

        assert _registered(out["process"]).pgid != os.getpgid(0)

    def test_stop_process_stops_it_and_what_it_started(self):
        out = _shell("sleep 30 | cat")
        pgid = _registered(out["process"]).pgid

        code.stop_process(_UNUSED, {"name": out["process"]})

        assert process_service._group_is_empty(pgid), "something it started is still running"


class TestOnlyTheShellToolHandsOver:
    def test_another_caller_still_gets_its_deadline(self):
        """`grep` and `fetch_url` cannot follow a process they did not start. Past their own
        deadline the command is stopped, as it always was."""
        _shell("echo the shell ran first")

        started = time.monotonic()
        with pytest.raises(WorkspaceError):
            workspace.run_command("sleep 20", timeout=1)
        assert time.monotonic() - started < 5

    def test_another_caller_loses_nothing_under_the_tool(self):
        """There was an 8,000-character clip here for every caller but `shell`. Cutting below the
        tool is cutting before anything can save the rest, so the one rule above decides."""
        result = workspace.run_command(_python("print('x' * 20000)"))

        assert len(result.output.strip()) == 20_000


class TestTheDescriptionSaysWhatHappens:
    def test_it_says_a_long_command_is_followed_by_its_name(self):
        """`process` check was folded into `shell`: the description has to say that a command
        past the wait moves to the background, and that its name alone reads it from there."""
        described = registry.require("shell").description

        assert "moves to the background instead of being stopped" in described
        assert "`name` with no command reads what it printed" in described
        assert "50 KB" in described

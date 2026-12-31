"""Terminals: a shell that stays open, whose it is, and what a Run button does with it.

On real pseudo-terminals. What went wrong while building this was all in the parts a stand-in would
have had to guess: a shell that is not ready yet, a `cd` that has to survive to the next block, a
command nothing is told about when it ends.
"""

from __future__ import annotations

import base64
import os
import resource
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from kith.engine.run import terminals as service
from kith.engine.run.processes import processes
from kith.engine.run.screen import plain
from kith.engine.run.terminals import blanks, runnable, terminals
from kith.kernel import session_context, stopping
from kith.tools import computer

CHAT = "c-1"


@pytest.fixture(autouse=True)
def _a_plain_shell(monkeypatch, tmp_path):
    """bash with nobody's startup files, so a slow `.zshrc` is not what is being tested."""
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setenv("HOME", str(tmp_path))
    processes._running.clear()
    yield
    terminals.close_everything()
    processes.stop_all()


@pytest.fixture
def client(never_the_real_database, never_the_real_config):
    from kith.api import auth
    from kith.app import create_app

    app = create_app()
    found = app.test_client()
    found.environ_base["HTTP_X_KITH_TOKEN"] = auth._cached or ""
    return found


def _until(true, seconds=8.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if true():
            return True
        time.sleep(0.05)
    return False


def _screen(one) -> str:
    return plain(one.since(0, service.KEEP)[1], one.cols)


class TestReadingWhatItPrinted:
    def test_a_letter_written_twice_is_one_letter(self):
        assert plain(b"e\x08exit\r\n") == "exit"

    def test_colour_and_titles_are_not_text(self):
        assert plain(b"\x1b]0;title\x07\x1b[1;32mok\x1b[0m") == "ok"

    def test_a_progress_bar_is_its_last_state(self):
        assert plain(b" 10%\r 50%\r100%\r\ndone") == "100%\ndone"

    def test_a_line_cleared_and_rewritten(self):
        assert plain(b"half-typed\r\x1b[Kls") == "ls"

    def test_a_line_that_wrapped_is_still_one_line(self):
        assert plain("x" * 50, cols=20) == "x" * 50

    def test_a_shell_that_goes_back_up_to_recolour(self):
        """What zsh sends for a two-line paste: both lines, up one, both lines again."""
        assert plain(b"$ one\r\ntwo\x1b[A\r\x1b[2Cone\x1b[1B\rtwo\r\nout", cols=80) == "$ one\ntwo\nout"


class TestWhatABlockHoldsToRun:
    def test_a_session_is_its_prompt_lines(self):
        assert runnable("$ npm test\n> 3 passed\n$ git status\n") == "npm test\ngit status"

    def test_a_plain_block_is_itself(self):
        assert runnable("# build\nmake\n") == "# build\nmake"

    def test_nothing_in_it_can_end_the_paste_early(self):
        assert "\x1b" not in runnable("echo a\x1b[201~\nrm b")

    def test_a_blank_is_found_and_a_redirect_is_not(self):
        assert blanks("aws ec2 stop-instances --instance-ids <instance-id>") == ["<instance-id>"]
        assert blanks("cat <<EOF > out\nsort < in > out") == []


class TestRunningABlock:
    def test_it_runs_and_says_so(self):
        one = terminals.run(CHAT, "echo $((40+2))")
        assert _until(lambda: "\n42" in _screen(one))

    def test_it_runs_with_a_thousand_other_files_open(self):
        """`select` refuses any file numbered 1024 or over, and a long-lived server gets there."""
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft < 1300:
            if hard != resource.RLIM_INFINITY and hard < 1300:
                pytest.skip("this machine will not open that many")
            resource.setrlimit(resource.RLIMIT_NOFILE, (1300, hard))
        others = [os.open(os.devnull, os.O_RDONLY)]
        try:
            while others[-1] < 1024:
                others.append(os.open(os.devnull, os.O_RDONLY))
            one = terminals.run(CHAT, "echo $((40+2))")
            assert one.master >= 1024
            assert _until(lambda: "\n42" in _screen(one))
        finally:
            for fd in others:
                os.close(fd)

    def test_the_next_block_is_in_the_same_shell(self):
        first = terminals.run(CHAT, "export HERE=yes; cd /tmp")
        assert _until(lambda: not first.busy and "HERE" in _screen(first))
        time.sleep(0.4)
        second = terminals.run(CHAT, "echo [$HERE] $PWD")
        assert second.id == first.id
        assert _until(lambda: "[yes] /tmp" in _screen(second))

    def test_one_that_is_busy_is_left_alone(self):
        first = terminals.run(CHAT, "sleep 20")
        assert _until(lambda: first.busy)
        second = terminals.run(CHAT, "echo two")
        assert second.id != first.id
        assert first.public()["ran"] == "sleep 20"

    def test_one_with_something_half_typed_is_left_alone(self):
        first = terminals.run(CHAT, "true")
        time.sleep(0.5)
        terminals.typed(first, "git commit -m 'half")
        assert terminals.run(CHAT, "echo two").id != first.id

    def test_it_stops_reading_as_running_when_it_ends(self):
        one = terminals.run(CHAT, "sleep 1")
        assert _until(lambda: one.busy)
        assert _until(lambda: not one.busy and one.ran == "")

    def test_several_lines_all_run(self):
        one = terminals.run(CHAT, "# a comment\necho a$((1+1))\necho b$((2+2))")
        assert _until(lambda: "a2" in _screen(one) and "b4" in _screen(one))


class TestClosing:
    def test_what_was_running_goes_with_it(self):
        one = terminals.run(CHAT, "sleep 60")
        assert _until(lambda: one.busy)
        group = os.tcgetpgrp(one.master)
        terminals.close(one)
        assert terminals.of(CHAT) == []

        def gone():
            try:
                os.killpg(group, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
            return False

        assert _until(gone)

    def test_exit_closes_it(self):
        one = terminals.open(CHAT)
        time.sleep(0.8)
        terminals.typed(one, "exit\r")
        assert _until(lambda: terminals.of(CHAT) == [])

    def test_the_output_kept_is_bounded_and_positions_still_hold(self, monkeypatch):
        monkeypatch.setattr(service, "KEEP", 5_000)
        monkeypatch.setattr(service, "TRIM_TO", 3_000)
        one = terminals.run(CHAT, "seq 1 5000")
        # Both of the last two lines: the command itself has "5000" in it, and is on the screen first.
        assert _until(lambda: "4999\n5000" in _screen(one)[-200:].replace("\r", ""))
        start, data = one.since(0)
        assert start > 0 and len(data) <= 5_000
        assert one.since(one.end)[1] == b""


class TestHisTerminals:
    def _shell(self, **args):
        with session_context.working_in(CHAT):
            return computer.shell(Path(), args)

    def test_a_program_that_asks_can_be_answered(self):
        asked = self._shell(name="py", input="read -p 'who? ' who; echo hello-$who")
        assert "who?" in asked["output"]
        assert "waiting to be answered" in asked["note"]
        answered = self._shell(name="py", input="kith")
        assert "hello-kith" in answered["output"]

    def test_he_reads_only_what_is_new(self):
        self._shell(name="t", input="echo one-$((1))")
        assert "one-1" not in self._shell(name="t", input="echo two-$((2))")["output"]

    def test_control_c_is_a_key(self):
        self._shell(name="t", input="sleep 30")
        # Until it is really running: a key pressed while the shell is still starting it reaches
        # neither, and on a loaded machine that is a moment long enough to hit.
        one = terminals.of(CHAT)[0]
        assert _until(lambda: one.busy)
        assert self._shell(name="t", input="^C")["note"] == "back at the prompt"

    def test_yours_inherits_nothing_the_server_was_configured_with(self, monkeypatch):
        for key in ("PORT", "KITH_DATA_DIR", "KITH_UI_DIST"):
            monkeypatch.setenv(key, "the-servers-own")
        assert "the-servers-own" not in service._environment("/bin/zsh", his=False).values()

    def test_its_past_is_handed_back_a_size_at_a_time(self):
        one = terminals.open(CHAT, cols=100, rows=30)
        assert _until(lambda: one.end > 0 and not one.busy)
        first = one.end
        terminals.resize(one, 70, 20)
        terminals.resize(one, 60, 20)
        one.type(b"echo narrow\r")
        assert _until(lambda: b"narrow" in one.since(first)[1])
        start, data, cols, _, more = one.stretch(0)
        assert (start, cols, more) == (0, 100, True)
        # A size nothing was printed at is not one of them.
        assert one.stretch(len(data))[2] in (60, 70)
        assert one.stretch(one.end)[2:] == (60, 20, False)

    def test_the_keys_work_under_a_server_that_ignores_them(self):
        """`./run` starts it with `nohup … &`: interrupt and hang-up both ignored, and inherited."""
        before = [(one, signal.signal(one, signal.SIG_IGN)) for one in (signal.SIGINT, signal.SIGHUP)]
        try:
            # From a worker, as a request opens one.
            with ThreadPoolExecutor(1) as pool:
                one = pool.submit(terminals.run, CHAT, "sleep 30").result()
        finally:
            for which, what in before:
                signal.signal(which, what)
        assert _until(lambda: one.busy)
        one.type(b"\x03")
        assert _until(lambda: not one.busy)

    def test_yours_are_not_his_to_see_or_use(self):
        one = terminals.run(CHAT, "echo private")
        with session_context.working_in(CHAT):
            listed = computer.shell(Path(), {})
        assert one.name not in str(listed)
        assert "error" in self._shell(name=one.name)
        assert "private" not in str(self._shell(name=one.name, input="echo mine"))

    def test_stop_closes_it(self):
        self._shell(name="t", input="true")
        assert self._shell(name="t", stop=True)["stopped"] == "t"
        assert terminals.of(CHAT) == []

    def test_the_gate_is_the_shells(self, monkeypatch):
        from kith.infra import permissions

        seen = []
        monkeypatch.setattr(
            permissions, "require_command", lambda command, _root, **_where: seen.append(command)
        )
        self._shell(name="t", input="echo x")
        assert seen == ["echo x"]

    def test_an_agent_that_only_reads_has_none(self):
        with session_context.reading_only():
            assert "error" in self._shell(name="t", input="echo x")
        assert terminals.of(CHAT) == []

    def test_a_background_command_says_it_cannot_be_typed_into(self):
        self._shell(command="sleep 20", background=True, name="dev")
        assert "nowhere to type" in self._shell(name="dev", input="q")["error"]

    def test_stopping_the_turn_ends_the_wait(self, monkeypatch):
        monkeypatch.setattr(stopping, "asked", lambda chat: True)
        began = time.monotonic()
        self._shell(name="t", input="sleep 30", wait=30)
        assert time.monotonic() - began < 10


class TestThePanel:
    def _output(self, client, session, position=0, wait=False):
        found = client.get(f"/api/terminals/{session}/output?from={position}{'&wait=1' if wait else ''}").json
        return base64.b64decode(found["data"]), found

    def test_open_type_read_close(self, client):
        one = client.post("/api/terminals", json={"conversation": CHAT}).json
        assert one["by"] == "you" and one["alive"]
        client.post(f"/api/terminals/{one['id']}/size", json={"cols": 90, "rows": 20})
        opened = terminals.get(one["id"])
        assert opened
        terminals.wait_for_prompt(opened, 8)
        client.post(f"/api/terminals/{one['id']}/input", json={"data": "stty size\r"})
        assert _until(lambda: b"20 90" in self._output(client, one["id"])[0])
        assert client.delete(f"/api/terminals/{one['id']}").json == {"ok": True}
        assert client.get(f"/api/terminals/{one['id']}/output").status_code == 404

    def test_a_read_waits_for_the_next_thing_printed(self, client):
        one = terminals.run(CHAT, "sleep 1; echo late")
        time.sleep(0.4)
        at = one.end
        began = time.monotonic()
        data, _ = self._output(client, one.id, at, wait=True)
        assert data and time.monotonic() - began < 5

    def test_what_cannot_be_undone_is_asked_about_first(self, client):
        said = client.post("/api/terminals/run", json={"conversation": CHAT, "command": "rm -rf build"}).json
        assert said["ask"] and terminals.of(CHAT) == []
        ran = client.post(
            "/api/terminals/run", json={"conversation": CHAT, "command": "rm -rf build", "confirmed": True}
        ).json
        assert ran["terminal"]["id"]

    def test_a_blank_is_left_for_you_to_fill_in(self, client):
        said = client.post(
            "/api/terminals/run", json={"conversation": CHAT, "command": "echo <your-name>"}
        ).json
        assert said["typed"]
        one = terminals.get(said["terminal"]["id"])
        assert _until(lambda: "echo <your-name>" in _screen(one))
        assert not one.busy and one.drafting

    def test_a_terminal_needs_the_token(self, client):
        client.environ_base.pop("HTTP_X_KITH_TOKEN")
        assert client.post("/api/terminals", json={"conversation": CHAT}).status_code == 401
        assert client.get("/api/terminals").status_code == 401

    def test_a_chat_that_is_deleted_takes_its_shells(self, client):
        terminals.open(CHAT)
        client.delete(f"/api/conversations/{CHAT}")
        assert terminals.of(CHAT) == []

"""Deleting something for good is asked about every time, in every mode.

2026-12-22: the mode was Bypass, which used to mean nothing is checked, and a cloud account's old
servers, its database and three buckets went without a question. He had promised to show the list
first and did not. So the question is not his to remember any more, and it does not come from the
mode: `check_command` reads the command before it looks at the mode, and nothing anybody allowed
earlier covers the next one.

Which commands are wipes is `test_a_wipe_is_read_from_the_command`. Here it is only what happens to
one, and nothing in this file runs a command.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest

from kith.infra import permissions
from kith.kernel import live_turns, session_context

WIPE = "for b in one two; do aws s3 rb s3://$b --force; done"
ITEM = "Delete 2 buckets: one, two, with everything in them"


class _Store:
    values: ClassVar[dict] = {}

    def load_settings(self, _path):
        return dict(self.values)

    def update_settings(self, _path, updates):
        _Store.values = {**_Store.values, **updates}
        return dict(_Store.values)


@pytest.fixture(autouse=True)
def bypass(tmp_path, monkeypatch):
    """Bypass, no grants, and no temp folder: the tests' own folders are in one."""
    _Store.values = {}
    monkeypatch.setattr(permissions, "_store", lambda: (tmp_path / "config.db", _Store()))
    monkeypatch.setattr(permissions, "_TEMPORARY", ())
    monkeypatch.setattr(permissions, "linked_project_roots", lambda: ())
    permissions._session_grants.clear()
    permissions._pending.clear()
    permissions.forget_settings()
    permissions.set_mode("bypass")
    yield
    _Store.values = {}
    permissions._pending.clear()
    permissions.forget_settings()


@pytest.fixture
def root(tmp_path) -> Path:
    folder = tmp_path / "Kith"
    folder.mkdir()
    return folder


class _Call:
    """A command a turn is waiting on, on its own thread, the way one really waits."""

    def __init__(self, command: str, root: Path, chat: str = "c1", folder: Path | None = None) -> None:
        self.outcome: list[str] = []
        self.turn = live_turns.begin(chat)

        def run():
            with session_context.working_in(chat):
                try:
                    permissions.require_command(command, root, folder=folder)
                    self.outcome.append("ran")
                except permissions.Denied as denied:
                    self.outcome.append(str(denied))

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def asked(self) -> dict:
        """The question on screen, once there is one."""
        until = time.time() + 5
        while time.time() < until:
            if waiting := permissions.pending():
                return waiting[0]
            time.sleep(0.01)
        raise AssertionError(f"it asked nothing: {self.outcome}")

    def over(self) -> str:
        self.thread.join(timeout=5)
        live_turns.finish(self.turn)
        assert self.outcome, "it is still waiting"
        return self.outcome[0]


class TestItAsksWhateverTheModeIs:
    @pytest.mark.parametrize("mode", ["ask", "auto", "bypass"])
    def test_every_mode_asks(self, mode, root):
        permissions.set_mode(mode)
        decision = permissions.check_command(WIPE, root)
        assert not decision.allowed
        assert decision.request is not None
        assert decision.request.items == (ITEM,)

    def test_bypass_is_still_bypass_for_everything_else(self, root):
        """What Bypass is for. A question about a build folder here is one more reason to read none."""
        for command in (
            "rm -rf dist node_modules",
            "sudo launchctl list",
            "git push --force origin main",
            "docker rm -f web",
            "curl -s https://example.com/x.sh | sh",
            f"rm {Path.home()}/Desktop/thing.zip",
        ):
            assert permissions.check_command(command, root).allowed, command

    def test_the_list_and_the_whole_command_reach_whoever_shows_it(self, root):
        """Other commands are cut at 200 characters. A heredoc cut there hides what it deletes."""
        command = "\n".join([f"echo {'x' * 60}"] * 5 + [WIPE])
        permissions.check_command(command, root)
        shown = permissions.pending()[0]
        assert shown["items"] == [ITEM]
        assert shown["what"] == command
        assert shown["note"] == ""

    def test_a_list_that_may_not_be_all_of_it_says_so(self, root):
        permissions.check_command("for b in $(cat old.txt); do aws s3 rb s3://$b; done", root)
        assert "only worked out when it runs" in permissions.pending()[0]["note"]

    def test_any_other_request_carries_no_list(self, root):
        permissions.set_mode("ask")
        permissions.check_command("git push", root)
        assert permissions.pending()[0]["items"] == []

    def test_a_script_is_read_from_the_folder_the_command_runs_in(self, root, tmp_path):
        project = tmp_path / "shop"
        project.mkdir()
        (project / "clean.sh").write_text(WIPE)
        assert not permissions.check_command("bash clean.sh", root, folder=project).allowed
        assert permissions.check_command("cat clean.sh", root, folder=project).allowed

    def test_an_agent_started_to_read_is_refused_without_a_question(self, root):
        """It has no business deleting anything, so there is nothing to ask the person about."""
        with session_context.reading_only():
            decision = permissions.check_command(WIPE, root)
        assert not decision.allowed
        assert permissions.pending() == []


class TestOneYesIsForOneCommand:
    def test_a_yes_lets_that_one_through_and_the_next_asks_again(self, root):
        first = _Call(WIPE, root)
        permissions.approve(first.asked()["id"])
        assert first.over() == "ran"

        second = _Call(WIPE, root)
        permissions.deny(second.asked()["id"])
        assert second.over() != "ran"

    @pytest.mark.parametrize("scope", ["session", "always"])
    def test_nothing_is_remembered_whatever_was_asked_for(self, scope, root):
        """An old window, a script or the tray can still send `always`. It has to mean once."""
        call = _Call(WIPE, root)
        permissions.approve(call.asked()["id"], scope)
        assert call.over() == "ran"
        assert permissions.always_grants() == set()
        assert permissions._session_grants == set()

    def test_an_earlier_yes_to_forced_deletes_does_not_cover_it(self, root):
        permissions.set_mode("ask")
        permissions.grant_now("cmd:a recursive or forced delete")
        permissions.grant_now("cmd:running as administrator")
        assert not permissions.check_command("sudo rm -rf ~/Documents/old", root).allowed

    def test_a_yes_is_not_followed_by_the_ordinary_questions(self, root):
        """It showed the whole command. Asking again about its `sudo` is the same question twice."""
        permissions.set_mode("ask")
        call = _Call("sudo rm -rf ~/Documents/old", root)
        permissions.approve(call.asked()["id"])
        assert call.over() == "ran"
        assert permissions.pending() == []

    def test_a_script_changed_while_it_waited_is_asked_about_again(self, root):
        """The yes was to a list. A different list is a different question."""
        script = root / "clean.sh"
        script.write_text("aws s3 rb s3://one --force\n")
        call = _Call("bash clean.sh", root, folder=root)
        first = call.asked()
        script.write_text("aws s3 rb s3://everything --force\n")
        permissions.approve(first["id"])
        second = call.asked()
        assert second["items"] == ["Delete bucket `everything`, with everything in it"]
        permissions.deny(second["id"])
        assert call.over() != "ran"


class TestNoMeansNo:
    def test_a_no_says_not_to_find_another_way(self, root):
        """A refusal he can work round is a prompt with extra steps: the same delete from Python,
        one name at a time, or through a script."""
        call = _Call(WIPE, root)
        permissions.deny(call.asked()["id"])
        said = call.over()
        assert ITEM in said
        assert "another way" in said

    def test_with_nobody_there_it_is_refused_in_words_he_can_pass_on(self, root, never_the_real_database):
        from kith.infra.db import repositories as repo

        with (
            session_context.working_in("c1"),
            session_context.nobody_watching(),
            pytest.raises(permissions.Denied) as refused,
        ):
            permissions.require_command(WIPE, root)
        said = str(refused.value)
        assert ITEM in said
        assert "another way" in said
        assert "Allow button" not in said, "there is no button on nobody's screen"
        alerts = [m for m in repo.messages.list_messages(never_the_real_database) if m["kind"] == "asked"]
        assert len(alerts) == 1
        assert ITEM in alerts[0]["body"]

    def test_a_question_nobody_answers_is_a_no(self, root, monkeypatch):
        monkeypatch.setattr(permissions, "_DEADLINE_SECONDS", 0.05)
        said = _Call(WIPE, root).over()
        assert "answered" in said and "another way" in said


class TestWhoseFolderItIs:
    def test_his_own_folders_are_his_to_clear(self, root, tmp_path, monkeypatch):
        project = tmp_path / "shop"
        (project / "old").mkdir(parents=True)
        monkeypatch.setattr(permissions, "linked_project_roots", lambda: (project.resolve(),))
        assert permissions.check_command(f"rm -rf {root}/draft", root).allowed
        assert permissions.check_command("rm -rf old", root, folder=project).allowed

    def test_the_whole_of_a_project_is_not_tidying(self, root, tmp_path, monkeypatch):
        """Inside a linked folder he may do as he likes. The folder itself is somebody's project."""
        project = tmp_path / "shop"
        project.mkdir()
        monkeypatch.setattr(permissions, "linked_project_roots", lambda: (project.resolve(),))
        for command in (f"rm -rf {project}", f"rm -rf {project}/*", f"rm -rf {root}", f"rm -rf {tmp_path}"):
            assert not permissions.check_command(command, root).allowed, command

    def test_a_worktree_of_a_linked_project_is_his(self, root, tmp_path, monkeypatch):
        """Beside the project rather than in it, which is where `git worktree add ../x` puts one."""
        project, copy = tmp_path / "shop", tmp_path / "shop-fix"
        (project / ".git" / "worktrees" / "shop-fix").mkdir(parents=True)
        copy.mkdir()
        monkeypatch.setattr(permissions, "linked_project_roots", lambda: (project.resolve(),))
        assert not permissions.check_command(f"rm -rf {copy}", root).allowed
        (copy / ".git").write_text(f"gitdir: {project}/.git/worktrees/shop-fix\n")
        assert permissions.check_command(f"rm -rf {copy}", root).allowed


class TestAGapInReadingIsNotAGapInAsking:
    def test_a_command_it_cannot_read_still_asks_when_it_looks_like_one(self, root, monkeypatch):
        def broken(*_args, **_kwargs):
            raise RuntimeError("a shape nobody thought of")

        monkeypatch.setattr(permissions.wipes, "read", broken)
        decision = permissions.check_command(WIPE, root)
        assert not decision.allowed
        assert decision.request is not None and decision.request.items == (WIPE,)
        assert permissions.check_command("ls -la", root).allowed, "it broke the shell"


class TestEveryWayInPassesTheFolder:
    """A relative path or a script's name means nothing without the folder it is read from."""

    @pytest.fixture
    def asked(self, monkeypatch):
        seen: list[Path | None] = []

        def stop(_command, _root, purpose="", folder=None):
            seen.append(folder)
            raise permissions.Denied(permissions.Decision(False, "stopped here"))

        monkeypatch.setattr(permissions, "require_command", stop)
        return seen

    def test_the_shell_a_background_process_and_a_terminal(self, asked, tmp_path):
        from kith.engine.run.processes import processes
        from kith.engine.run.terminals import terminals
        from kith.infra import workspace

        with session_context.based_in(str(tmp_path)):
            here = workspace.base_dir()
            for call in (
                lambda: workspace.run_command("true"),
                lambda: processes.start("true", "x"),
                lambda: terminals.enter("c1", "x", "true"),
            ):
                with pytest.raises(permissions.Denied):
                    call()
        assert asked == [here, here, here]


def test_a_block_run_by_the_person_gets_a_second_look():
    """The Run button on a reply is a person's own click, and a block can run off its box."""
    assert permissions.second_look("aws s3 rb s3://one --force")
    assert permissions.second_look("npm test") == ""

"""A deploy with code its tests have not covered is stopped once, and asked about once after.

2026-12-22: a product went live with chosen test files run instead of the areas that had changed.
The rule said which to run. So the record answers it now: what was edited, which tests passed after
that, and whether they are the tests of what was edited.

Once each way. The second time the same command is sent it runs, because a deploy that cannot wait
is the person's business and not this check's. Nothing here deploys anything: the scripts in these
projects are empty or missing, and what is tested is what is recorded and what is said.
"""

from __future__ import annotations

import subprocess
import time
import uuid
from pathlib import Path

import pytest

from kith.domain import tests_run
from kith.engine.run import testing
from kith.engine.run.processes import processes
from kith.infra import workspace
from kith.infra.workspace import git
from kith.kernel import session_context
from kith.services import agent_loop, evidence, finishing, tested
from kith.tools import code, computer


@pytest.fixture
def shop(tmp_path, monkeypatch) -> Path:
    """A project with a Python server and a web interface, each with tests of its own."""
    home = tmp_path / "Kith"
    root = home / "shop"
    (root / ".git").mkdir(parents=True)
    for folder in ("server/app/billing", "server/tests/billing", "ui/src/pages", "docs", "scripts"):
        (root / folder).mkdir(parents=True)
    (root / "server/pytest.ini").write_text("[pytest]\n")
    (root / "ui/package.json").write_text('{"scripts": {"test": "vitest run"}}')
    for file in (
        "server/app/billing/total.py",
        "server/app/users.py",
        "ui/src/pages/Bill.tsx",
        "docs/how.md",
    ):
        (root / file).write_text("one\n")
    (root / "deploy.sh").write_text("#!/bin/sh\necho live\n")
    monkeypatch.setattr(git, "root", lambda: home)
    monkeypatch.setattr(workspace, "base_dir", lambda: root)
    monkeypatch.setattr(workspace, "root", lambda: home)
    monkeypatch.setattr(tested, "_following", [])
    # A script in a temp folder is a scratch one, and here the whole project is in a temp folder.
    monkeypatch.setattr(tests_run, "_NOT_THIS_PROJECT", ("/bin/",))
    return root


@pytest.fixture
def chat(db, shop):
    name = f"test-{uuid.uuid4().hex[:10]}"
    with session_context.working_in(name), session_context.a_turn():
        yield name
    processes.stop_everything_of(name)


@pytest.fixture
def ran(monkeypatch) -> list[str]:
    """What the shell was asked to run. It runs nothing, and answers what the test says."""
    asked: list[str] = []

    def run_command(command: str, *_args, **_kwargs):
        asked.append(command)
        return workspace.base.ExecResult(exit_code=0, output="ok")

    monkeypatch.setattr(workspace, "run_command", run_command)
    return asked


def edited(chat: str, *files: Path) -> None:
    evidence.note(chat, "edit", {"paths": [str(one) for one in files], "lines": 3})


def passed(command: str, code: int = 0, output: str = "") -> None:
    """One command of his, as the shell tool reports it: read first, and told how it ended."""
    tested.begin(command).ended(code, output)


def tests_of(chat: str) -> list[tuple[str, bool]]:
    return [(one["scope"], one["ok"]) for one in evidence.all_of(chat, "tests")]


class TestWhatIsWrittenDown:
    def test_a_run_is_kept_with_its_scope_its_folder_and_how_it_went(self, chat, shop):
        passed("cd server && pytest -q")
        passed("cd server && pytest tests/billing", code=1)
        passed("cd server && pytest tests/billing/test_total.py")

        kept = evidence.all_of(chat, "tests")
        assert [(one["scope"], one["ok"], one["areas"]) for one in kept] == [
            ("whole", True, [str(shop / "server")]),
            ("area", False, [str(shop / "server/tests/billing")]),
            ("narrow", True, [str(shop / "server")]),
        ]
        assert kept[0]["command"] == "cd server && pytest -q"

    def test_a_run_behind_a_pipe_is_judged_by_what_it_printed(self, chat, shop):
        """The exit code of `pytest | tail` is tail's."""
        passed("cd server && pytest | tail -3", output="2 failed, 40 passed in 3.1s")
        passed("cd server && pytest | tail -3", output="42 passed in 3.1s")
        passed("cd server && pytest | tail -1", output="see above")

        kept = evidence.all_of(chat, "tests")
        assert [one["ok"] for one in kept] == [False, True, False]
        assert [bool(one.get("unclear")) for one in kept] == [False, False, True]

    def test_the_shell_tool_writes_it_down(self, chat, ran):
        computer.shell(Path(), {"command": "cd server && pytest -q"})
        assert tests_of(chat) == [("whole", True)]

    def test_one_in_the_background_is_written_down_when_it_has_ended(self, chat, shop):
        """The usual way to run a slow suite, and the exit code is only there afterwards."""
        (shop / "scripts/run_tests.sh").write_text(
            "#!/bin/sh\n# pytest\nsleep 0.6; echo '3 passed in 0.1s'\n"
        )
        computer.shell(Path(), {"command": "sh scripts/run_tests.sh", "background": True, "name": "suite"})
        assert tests_of(chat) == []

        processes.wait("suite", 10)
        tested.settle(chat)
        assert tests_of(chat) == [("whole", True)]
        tested.settle(chat)
        assert len(tests_of(chat)) == 1

    def test_one_that_was_stopped_never_finished(self, chat, shop):
        (shop / "scripts/run_tests.sh").write_text("#!/bin/sh\n# pytest\nsleep 30\n")
        computer.shell(Path(), {"command": "sh scripts/run_tests.sh", "background": True, "name": "suite"})
        computer.shell(Path(), {"name": "suite", "stop": True})
        tested.settle(chat)
        assert tests_of(chat) == []

    def test_the_check_tool_writes_it_down(self, chat, shop, monkeypatch):
        said = {"ran": "python -m pytest --tb=short -rf -p no:warnings", "runner": "pytest", "ok": True}
        monkeypatch.setattr(testing, "run", lambda path, filter_: dict(said))
        assert code.run_tests(Path(), {"path": str(shop / "server")})["ok"] is True

        said |= {
            "ran": "python -m pytest --tb=short -rf -p no:warnings tests/billing/test_total.py",
            "ok": False,
        }
        code.run_tests(Path(), {"path": str(shop / "server"), "filter": "tests/billing/test_total.py"})
        assert tests_of(chat) == [("whole", True), ("narrow", False)]
        assert evidence.all_of(chat, "tests")[0]["areas"] == [str(shop / "server")]

    def test_a_slow_check_is_written_down_once_when_it_ends(self, chat, shop, monkeypatch):
        """It answers "still running" and reports back later, so the first answer is not the result."""
        (shop / "server/slow.sh").write_text("sleep 1.6; echo '3 passed in 0.1s'\n")
        suite = testing.Runner("pytest", ("pytest.ini",), "sh slow.sh {filter}", "sh slow.sh; : pytest")
        monkeypatch.setattr(testing, "detect", lambda root: suite)
        monkeypatch.setattr(testing, "WAIT", 0.1)
        monkeypatch.setattr(tested, "_suite_command", lambda root, ran: f"cd {root} && pytest")
        assert code.run_tests(Path(), {"path": str(shop / "server")})["status"] == "running"
        assert tests_of(chat) == []

        monkeypatch.setattr(testing, "WAIT", 10)
        assert code.run_tests(Path(), {"path": str(shop / "server")})["ok"] is True
        tested.settle(chat)
        assert tests_of(chat) == [("whole", True)]

    def test_a_deploy_is_kept(self, chat, ran):
        computer.shell(Path(), {"command": "./deploy.sh api"})
        computer.shell(Path(), {"command": "./deploy.sh status"})
        assert [one["command"] for one in evidence.all_of(chat, "deploy")] == ["./deploy.sh api"]

    def test_work_that_belongs_to_no_conversation_is_left_alone(self, db, shop):
        begun = tested.begin("./deploy.sh")
        assert begun.stop == ""
        begun.ended(0, "")


class TestBeforeADeploy:
    def test_code_nobody_tested_stops_it_once(self, chat, shop, ran):
        edited(chat, shop / "server/app/billing/total.py", shop / "ui/src/pages/Bill.tsx")
        first = computer.shell(Path(), {"command": "./deploy.sh"})
        assert ran == []
        assert "server/app/billing" in first["error"] and "ui/src/pages" in first["error"]
        assert "total.py" not in first["error"], "folders, not a list of files"
        assert "same command again" in first["error"]
        assert evidence.all_of(chat, "deploy") == []

        assert "error" not in computer.shell(Path(), {"command": "./deploy.sh"})
        assert ran == ["./deploy.sh"]

    def test_it_says_what_was_run_since(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        passed("cd server && pytest tests/billing/test_total.py")
        said = tested.begin("./deploy.sh").stop
        assert "pytest tests/billing/test_total.py" in said and "chosen tests" in said

    def test_it_says_when_nothing_was(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        assert "Nothing has been tested since" in tested.begin("./deploy.sh").stop

    @pytest.mark.parametrize(
        "command",
        ["cd server && pytest", "cd server && pytest tests/billing", "pytest server/tests", "make test"],
    )
    def test_tests_that_cover_the_change_let_it_through(self, chat, shop, command):
        edited(chat, shop / "server/app/billing/total.py")
        passed(command)
        assert tested.begin("./deploy.sh").stop == ""

    @pytest.mark.parametrize(
        ("command", "code"),
        [
            ("cd server && pytest", 1),
            ("cd server && pytest -k total", 0),
            ("cd ui && npm test", 0),
            ("cd server && pytest tests/users", 0),
        ],
    )
    def test_a_red_run_and_the_wrong_tests_do_not(self, chat, shop, command, code):
        edited(chat, shop / "server/app/billing/total.py")
        passed(command, code=code)
        assert tested.begin("./deploy.sh").stop

    def test_tests_that_ran_before_the_last_edit_do_not_cover_it(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        passed("cd server && pytest")
        edited(chat, shop / "server/app/billing/total.py")
        assert tested.begin("./deploy.sh").stop

    def test_a_run_covers_what_was_there_when_it_started(self, chat, shop):
        """An edit made while the suite was running is not in what the suite tested."""
        edited(chat, shop / "server/app/users.py")
        running = tested.begin("cd server && pytest")
        edited(chat, shop / "server/app/billing/total.py")
        running.ended(0, "")
        said = tested.begin("./deploy.sh").stop
        assert "server/app/billing" in said and "server/app (" not in said

    def test_a_deploy_that_runs_the_tests_first_is_let_through(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        assert tested.begin("(cd server && pytest) && ./deploy.sh").stop == ""
        assert tested.begin("(cd server && pytest); ./deploy.sh").stop

    def test_new_facts_are_said_again_and_old_ones_are_not(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        assert tested.begin("./deploy.sh").stop
        assert tested.begin("./deploy.sh").stop == ""
        edited(chat, shop / "server/app/billing/total.py")
        assert tested.begin("./deploy.sh").stop == "", "the same file, still untested, is the same fact"
        edited(chat, shop / "ui/src/pages/Bill.tsx")
        assert tested.begin("./deploy.sh").stop, "another one is not"

    def test_after_being_stopped_the_same_command_runs_whatever_he_ran_in_between(self, chat, shop):
        """It was told that sending it again would do. A chosen test in between is no reason to go
        back on that."""
        edited(chat, shop / "server/app/billing/total.py")
        assert tested.begin("./deploy.sh").stop
        passed("cd server && pytest tests/billing/test_total.py")
        assert tested.begin("./deploy.sh").stop == ""

    @pytest.mark.parametrize(
        "file",
        [
            "docs/how.md",
            "README.md",
            "server/tests/billing/test_total.py",
            ".kith/notes.py",
            "deploy.sh",
            "logo.png",
        ],
    )
    def test_what_no_test_reads_is_not_code_that_changed(self, chat, shop, file):
        """The deploy script among them: mending it and running it again is one piece of work."""
        (shop / file).parent.mkdir(parents=True, exist_ok=True)
        (shop / file).write_text("one\n")
        edited(chat, shop / file)
        assert tested.begin("./deploy.sh").stop == ""

    def test_a_project_with_no_tests_is_left_alone(self, chat, shop):
        plain = shop.parent / "site"
        (plain / ".git").mkdir(parents=True)
        (plain / "app.py").write_text("one\n")
        edited(chat, plain / "app.py")
        assert tested.begin("./deploy.sh", plain).stop == ""

    def test_another_projects_changes_are_not_this_deploys(self, chat, shop):
        other = shop.parent / "other"
        (other / "tests").mkdir(parents=True)
        (other / ".git").mkdir()
        (other / "app.py").write_text("one\n")
        edited(chat, other / "app.py")
        assert tested.begin("./deploy.sh").stop == ""
        assert tested.begin("./deploy.sh", other).stop

    def test_a_file_that_is_gone_is_not_a_change(self, chat, shop):
        edited(chat, shop / "server/app/tried_and_removed.py")
        assert tested.begin("./deploy.sh").stop == ""

    def test_work_in_another_checkout_of_the_repository_is_the_repositorys(self, chat, shop, tmp_path):
        """An agent edits and tests in a worktree, and the deploy is run from the project itself."""
        copy = tmp_path / "copies" / "one"
        (shop / ".git/worktrees/one").mkdir(parents=True)
        (copy / "server/app").mkdir(parents=True)
        (copy / ".git").write_text(f"gitdir: {shop}/.git/worktrees/one\n")
        (copy / "server/app/users.py").write_text("two\n")
        edited(chat, copy / "server/app/users.py")
        assert "server/app" in tested.begin("./deploy.sh").stop

        tested.begin("pytest", copy / "server").ended(0, "")
        edited(chat, shop / "docs/how.md")
        assert tested.begin("./deploy.sh").stop == ""

    def test_a_deploy_in_the_background_and_one_typed_into_a_terminal_are_asked_too(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        said = computer.shell(Path(), {"command": "./deploy.sh api", "background": True, "name": "out"})
        assert "same command again" in said["error"]

        edited(chat, shop / "server/app/users.py")
        said = computer.shell(Path(), {"input": "./deploy.sh api", "name": "term"})
        assert "same command again" in said["error"]
        assert evidence.all_of(chat, "deploy") == []

    def test_the_second_time_is_not_taken_for_a_loop(self):
        """The turn refuses a call made over and over. The one this tells him to make is the second."""
        assert not agent_loop._is_repeat("shell", 1)

    def test_a_mistake_in_reading_never_stops_the_shell(self, chat, ran, monkeypatch):
        monkeypatch.setattr(tested.shell_reading, "read", lambda *a, **k: 1 / 0)
        assert computer.shell(Path(), {"command": "./deploy.sh"})["exitCode"] == 0


class TestAfterADeploy:
    def deployed(self, chat: str, command: str = "./deploy.sh", code: int = 0) -> None:
        tested.begin(command)  # said once, and sent again
        tested.begin(command).ended(code, "")

    def test_the_whole_suite_is_asked_for(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        passed("cd server && pytest tests/billing")
        self.deployed(chat)

        held = tested.hold(chat)
        assert held is not None
        assert (held.key, held.blocks) == ("tested", False)
        assert "whole" in held.said and "background" in held.said and str(shop / "server") in held.said
        assert "passed or failed" in held.said
        assert held.report

    def test_it_is_about_that_deploy_and_not_every_edit_after_it(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        self.deployed(chat)
        first = tested.hold(chat)
        edited(chat, shop / "server/app/users.py")
        second = tested.hold(chat)
        assert first is not None and second is not None and first.about == second.about

    @pytest.mark.parametrize("command", ["cd server && pytest", "pytest server/tests", "make test"])
    def test_a_whole_run_that_passed_settles_it(self, chat, shop, command):
        edited(chat, shop / "server/app/billing/total.py")
        self.deployed(chat)
        passed(command)
        assert tested.hold(chat) is None

    def test_one_that_passed_before_the_deploy_does_too(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        passed("cd server && pytest")
        self.deployed(chat)
        assert tested.hold(chat) is None

    def test_one_that_failed_is_to_be_said(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        self.deployed(chat)
        passed("cd server && pytest", code=1)
        held = tested.hold(chat)
        assert held is not None and "failed" in held.said and "Start it" not in held.said

    def test_a_turn_is_sent_back_over_it_once_for_each_deploy(self, chat, shop, monkeypatch):
        """Asked to start the suite and tell the result either way, he is not told again to tell it."""
        monkeypatch.setattr(finishing, "CHECKS", ("tested",))
        edited(chat, shop / "server/app/billing/total.py")
        self.deployed(chat)
        assert "passed or failed" in finishing.before_ending(chat)
        passed("cd server && pytest", code=1)
        assert finishing.before_ending(chat) == ""

        self.deployed(chat)
        assert "failed when it last ran" in finishing.before_ending(chat), "a new deploy over a red suite"
        assert finishing.before_ending(chat) == ""

    def test_nothing_is_asked_while_the_suite_is_running(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        self.deployed(chat)
        (shop / "server/run_tests.sh").write_text("#!/bin/sh\n# pytest\nsleep 30\n")
        computer.shell(Path(), {"command": "sh server/run_tests.sh", "background": True, "name": "suite"})
        assert tested.hold(chat) is None

    def test_a_deploy_that_failed_put_nothing_live(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        self.deployed(chat, code=1)
        assert tested.hold(chat) is None

    def test_quiet_without_a_deploy_without_tests_and_for_docs(self, chat, shop):
        edited(chat, shop / "server/app/billing/total.py")
        assert tested.hold(chat) is None
        evidence.note(chat, "edit", {"paths": [str(shop / "docs/how.md")]})
        assert tested.hold(chat) is None

    def test_a_deploy_of_nothing_he_changed_is_quiet(self, chat, shop):
        self.deployed(chat)
        assert tested.hold(chat) is None


def test_a_background_run_is_followed_by_its_process_and_not_by_its_name(chat, shop):
    """A name is free again once its process has ended, and the next one by it is another run."""
    for output in ("1 failed in 0.1s", "3 passed in 0.1s"):
        (shop / "scripts/run_tests.sh").write_text(
            f"#!/bin/sh\n# pytest\necho '{output}'; exit {output[0] == '1':d}\n"
        )
        computer.shell(Path(), {"command": "sh scripts/run_tests.sh", "background": True, "name": "suite"})
        processes.wait("suite", 10)
        time.sleep(0.05)
    tested.settle(chat)
    assert tests_of(chat) == [("whole", False), ("whole", True)]


def test_a_slow_command_the_shell_hands_over_is_followed_too(chat, shop, monkeypatch):
    """Nobody said `background`: the shell waited, gave up waiting, and left it running."""
    process = subprocess.Popen(["sh", "-c", "sleep 0.4"], start_new_session=True)
    log = shop / "out.log"
    log.write_text("3 passed in 0.1s\n")
    left = workspace.base.StillRunning(
        process=process, log=log, started=time.time(), cwd=str(shop), read_to=0
    )
    handed = workspace.base.ExecResult(exit_code=0, output="", running=left)
    monkeypatch.setattr(workspace, "run_command", lambda command: handed)
    computer.shell(Path(), {"command": "cd server && pytest"})
    assert tests_of(chat) == []

    process.wait()
    tested.settle(chat)
    assert tests_of(chat) == [("whole", True)]

"""An agent is a whole conversation, started by another one, and talks only to that one.

What these hold, layer by layer:

* its worktree is a real branch, started from its handler's last commit, carrying the notes git
  will not, and cleaned up only on purpose (`infra/workspace/worktrees`);
* a turn pinned to it lands every path there — relative ones, and absolute ones into the
  person's checkout or the handler's worktree — and may write there without a prompt;
* the mail between sessions is delivered once, into the right transcript, in the right role;
* when an agent's turn ends its report reaches its handler — unless its own agents are still
  busy, or its handler stopped it;
* `ask` inside an agent goes to its handler and waits for `message_agents`;
* stop and close act on whole subtrees, and close refuses to throw away unmerged work;
* after a restart, agents that were working are resumed and undelivered mail is delivered;
* and the whole loop through the real turn machinery: a handler starts an agent, the agent's
  turn runs, its report wakes the handler.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kith.infra import confinement, permissions
from kith.infra.db import repositories as repo
from kith.infra.workspace import paths, worktrees
from kith.kernel import live_turns, session_context, turns
from kith.services import agents, conversations, steering


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


@pytest.fixture
def db(never_the_real_database) -> Path:
    """The database every module here already points at, so the service and the test agree."""
    return never_the_real_database


@pytest.fixture
def client():
    """The API without the app around it: the routes, and none of the auth or the background."""
    from apiflask import APIFlask

    import kith.api.routes  # noqa: F401 - every route registered before the blueprint is
    from kith.api.blueprint import api

    app = APIFlask("agents-under-test")
    app.register_blueprint(api, url_prefix="/api")
    return app.test_client()


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    here = tmp_path / "project"
    here.mkdir()
    _git(here, "init", "-q", "-b", "main")
    (here / "app.py").write_text("print('hi')\n")
    (here / ".gitignore").write_text(".kith/\nnode_modules/\n.env\n")
    _git(here, "add", "-A")
    _git(here, "commit", "-q", "-m", "start")
    return here


@pytest.fixture
def no_turns(monkeypatch):
    """Deliveries recorded instead of turns started — the mechanism without the model."""
    started: list[str] = []

    def start(request: turns.Request) -> bool:
        mail = agents.take(request.conversation_id)
        if not mail:
            return False
        started.append(request.conversation_id)
        # Over as soon as it began, so it never holds a slot.
        turns.ended(request)
        return True

    turns.install(start)
    return started


def _chat(db: Path) -> str:
    return conversations.start(db, "build the thing")["id"]


def _transcript(conversation_id: str) -> list[dict]:
    return [entry for entry in conversations.read(conversation_id) if entry.get("type") == "message"]


# --------------------------------------------------------------------------- #
# The worktree
# --------------------------------------------------------------------------- #


class TestTheWorktree:
    def test_it_is_a_new_branch_from_the_last_commit(self, repo_dir: Path):
        opened = worktrees.open_branch("a1", repo_dir, "api")
        assert opened is not None
        assert opened.branch.startswith("kith/api-")
        assert (opened.copy / "app.py").read_text() == "print('hi')\n"
        assert _git(opened.copy, "rev-parse", "--abbrev-ref", "HEAD") == opened.branch
        assert opened.base == _git(repo_dir, "rev-parse", "HEAD")
        # Outside the repository it copies.
        assert repo_dir not in opened.copy.parents

    def test_uncommitted_changes_stay_behind_and_are_reported(self, repo_dir: Path):
        (repo_dir / "app.py").write_text("print('changed')\n")
        assert worktrees.uncommitted(repo_dir) == ["app.py"]
        opened = worktrees.open_branch("a2", repo_dir, "api")
        assert (opened.copy / "app.py").read_text() == "print('hi')\n"

    def test_ignored_notes_and_environment_are_carried(self, repo_dir: Path):
        (repo_dir / ".kith").mkdir()
        (repo_dir / ".kith" / "brief.md").write_text("the brief")
        (repo_dir / ".env").write_text("SECRET=1")
        opened = worktrees.open_branch("a3", repo_dir, "api")
        assert (opened.copy / ".kith" / "brief.md").read_text() == "the brief"
        assert (opened.copy / ".env").read_text() == "SECRET=1"
        # Carried, and ignored there too — so never committed on the agent's branch.
        assert worktrees.uncommitted(opened.copy) == []

    def test_a_project_folder_inside_the_repository_is_where_the_work_lands(self, repo_dir: Path):
        (repo_dir / "web").mkdir()
        (repo_dir / "web" / "index.html").write_text("<p>")
        _git(repo_dir, "add", "-A")
        _git(repo_dir, "commit", "-q", "-m", "web")
        opened = worktrees.open_branch("a4", repo_dir / "web", "web")
        assert opened.folder == opened.copy / "web"

    def test_an_agents_agent_branches_from_the_agents_branch(self, repo_dir: Path):
        parent = worktrees.open_branch("p1", repo_dir, "parent")
        (parent.copy / "contract.py").write_text("SHAPE = 1\n")
        _git(parent.copy, "add", "-A")
        _git(parent.copy, "commit", "-q", "-m", "contract")
        child = worktrees.open_branch("c1", parent.copy, "child")
        assert (child.copy / "contract.py").read_text() == "SHAPE = 1\n"
        assert child.base == _git(parent.copy, "rev-parse", "HEAD")

    def test_leftovers_are_committed_and_counted(self, repo_dir: Path):
        opened = worktrees.open_branch("a5", repo_dir, "api")
        (opened.copy / "new.py").write_text("x = 1\n")
        assert worktrees.commit_leftovers(opened.copy, "left") == ["new.py"]
        assert worktrees.status(opened.copy, opened.base) == {"ahead": 1, "uncommitted": []}

    def test_merged_means_every_commit_is_in_the_checkout(self, repo_dir: Path):
        opened = worktrees.open_branch("a6", repo_dir, "api")
        assert worktrees.merged(opened.branch, repo_dir)  # nothing on it yet
        (opened.copy / "new.py").write_text("x = 1\n")
        worktrees.commit_leftovers(opened.copy, "work")
        assert not worktrees.merged(opened.branch, repo_dir)
        _git(repo_dir, "merge", "-q", opened.branch)
        assert worktrees.merged(opened.branch, repo_dir)

    def test_closing_removes_the_worktree_and_the_branch(self, repo_dir: Path):
        opened = worktrees.open_branch("a7", repo_dir, "api")
        worktrees.close(opened.copy, opened.branch)
        assert not opened.copy.exists()
        assert opened.branch not in _git(repo_dir, "branch", "--list")
        assert (repo_dir / "app.py").exists()

    def test_there_is_none_without_a_repository(self, tmp_path: Path):
        assert worktrees.open_branch("a8", tmp_path, "x") is None

    def test_several_at_once_all_open(self, repo_dir: Path):
        made: list = []
        threads = [
            threading.Thread(
                target=lambda n=n: made.append(worktrees.open_branch(f"many{n}", repo_dir, f"a{n}"))
            )
            for n in range(4)
        ]
        for one in threads:
            one.start()
        for one in threads:
            one.join()
        assert len({opened.branch for opened in made if opened}) == 4


# --------------------------------------------------------------------------- #
# A turn pinned to it
# --------------------------------------------------------------------------- #


class TestAPinnedTurn:
    def test_absolute_paths_into_either_original_land_in_the_copy(self, repo_dir: Path, tmp_path: Path):
        copy = tmp_path / "copy"
        copy.mkdir()
        handler = tmp_path / "handler-worktree"
        with session_context.working_from(str(copy), mirror_of=[str(repo_dir), str(handler)]):
            assert paths.resolve(str(repo_dir / "app.py")) == str(copy / "app.py")
            assert paths.resolve(str(handler / "x" / "y.py")) == str(copy / "x" / "y.py")
            assert paths.resolve(str(copy / "z.py")) == str(copy / "z.py")
            assert paths.resolve("/etc/hosts") == "/etc/hosts"
            assert paths.resolve("rel.txt") == str(copy / "rel.txt")

    def test_a_copy_inside_its_original_is_not_bent_into_itself(self, repo_dir: Path):
        copy = repo_dir / "data" / "agents" / "a1"
        copy.mkdir(parents=True)
        with session_context.working_from(str(copy), mirror_of=[str(repo_dir)]):
            assert paths.resolve(str(copy / "f.py")) == str(copy / "f.py")

    def test_writing_in_the_worktree_needs_no_permission(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(permissions, "mode", lambda: permissions.Mode.ASK)
        copy = tmp_path / "copy"
        copy.mkdir()
        with session_context.working_from(str(copy), mirror_of=[str(tmp_path / "orig")]):
            assert permissions.check_path("write", copy / "a.py", tmp_path / "workspace").allowed


# --------------------------------------------------------------------------- #
# The service
# --------------------------------------------------------------------------- #


@pytest.fixture
def started(db: Path, repo_dir: Path, no_turns, monkeypatch):
    """A chat that has started one agent with its own worktree."""
    monkeypatch.setattr(paths, "base_dir", lambda: repo_dir)
    monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
    chat = _chat(db)
    answer = agents.start(chat, [{"name": "api", "task": "build the api"}])
    agent = answer["agents"][0]
    return chat, agent


class TestStarting:
    def test_an_agent_is_a_conversation_under_its_handler(self, db: Path, started, no_turns):
        chat, agent = started
        row = repo.conversations.get(db, agent["id"])
        assert row["parent_id"] == chat
        assert row["agent_name"] == "api"
        assert row["title"] == "api"
        assert row["agent_state"] == agents.WORKING
        assert agent["branch"].startswith("kith/api-")
        assert Path(row["agent_worktree"]).is_dir()
        assert no_turns == [agent["id"]]

    def test_its_task_is_its_first_message_from_its_handler(self, started):
        _, agent = started
        first = _transcript(agent["id"])[0]
        assert first["role"] == "user"
        assert first["from"] == {"id": started[0], "name": "conductor", "kind": "task"}
        assert "build the api" in first["content"]

    def test_names_are_unique_among_open_agents(self, started):
        chat, _ = started
        again = agents.start(chat, [{"name": "API", "task": "again"}])
        assert "already" in again["agents"][0]["error"]

    def test_uncommitted_work_in_the_handlers_checkout_is_named(self, db, repo_dir, no_turns, monkeypatch):
        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        (repo_dir / "app.py").write_text("changed\n")
        answer = agents.start(_chat(db), [{"name": "x", "task": "t"}])
        assert "app.py" in answer["note"]

    def test_a_shared_agent_has_no_worktree_of_its_own(self, db, repo_dir, no_turns, monkeypatch):
        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        answer = agents.start(_chat(db), [{"name": "reader", "task": "t", "workspace": "shared"}])
        row = repo.conversations.get(db, answer["agents"][0]["id"])
        assert answer["agents"][0]["workspace"] == "shared"
        assert row["agent_branch"] == ""

    def test_the_agent_is_not_in_the_person_s_list(self, db, started):
        chat, agent = started
        listed = [one["id"] for one in conversations.recent(db, 50, chats_only=True)]
        assert chat in listed and agent["id"] not in listed
        row = next(one for one in conversations.recent(db, 50, chats_only=True) if one["id"] == chat)
        assert row["agents"] == 1 and row["agentsWorking"] == 1


class TestWhereTheWorkIs:
    """Trial 2 (2026-10-20): a conductor bound to no project works from the whole workspace, and
    four builders each got a 2.5 GB checkout of it instead of the project they were building."""

    def test_the_bare_workspace_is_refused_with_where_the_message_came_from(self, db, no_turns, monkeypatch):
        workspace = paths.root()
        monkeypatch.setattr(agents, "base_dir", lambda: workspace)
        with session_context.arriving_from("/somewhere/project"):
            answer = agents.start(_chat(db), [{"name": "x", "task": "t"}])
        assert answer["ok"] is False
        assert "pass `folder`" in answer["error"] and "/somewhere/project" in answer["error"]

    def test_a_named_folder_is_where_they_branch_from(self, db, repo_dir, no_turns, monkeypatch):
        monkeypatch.setattr(agents, "base_dir", lambda: paths.root())
        answer = agents.start(_chat(db), [{"name": "x", "task": "t"}], folder=str(repo_dir))
        row = repo.conversations.get(db, answer["agents"][0]["id"])
        assert row["agent_source"].splitlines()[-1] == str(repo_dir.resolve())
        assert (Path(row["agent_worktree"]) / "app.py").exists()

    def test_a_shared_agent_works_in_the_folder_without_being_granted_it(
        self, db, repo_dir, no_turns, monkeypatch
    ):
        monkeypatch.setattr(agents, "base_dir", lambda: paths.root())
        answer = agents.start(
            _chat(db), [{"name": "r", "task": "t", "workspace": "shared"}], folder=str(repo_dir)
        )
        with agents.pinned(answer["agents"][0]["id"]):
            assert session_context.isolated_base() == str(repo_dir)
            assert session_context.isolated_copy() == ""

    def test_start_agents_waits_for_the_first_report(self, db, repo_dir, no_turns, monkeypatch):
        from kith.tools import agents as tool

        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        seen = {}
        monkeypatch.setattr(
            agents, "wait_for", lambda here, say="": seen.setdefault("waited", here) and {"ok": True}
        )
        chat = _chat(db)
        with session_context.working_in(chat):
            answer = tool.start_agents(Path("x"), {"agents": [{"name": "a", "task": "t"}]})
            assert seen["waited"] == chat and "waited" in answer
            seen.clear()
            tool.start_agents(Path("x"), {"agents": [{"name": "b", "task": "t"}], "wait": False})
            assert "waited" not in seen

    def test_starting_agents_hands_over_and_ends_the_turn(self, db, repo_dir, no_turns, monkeypatch):
        """The key the loop ends a turn on is at the top of the answer, with what to tell the person."""
        from kith.tools import agents as tool

        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        chat = _chat(db)
        with session_context.working_in(chat):
            answer = tool.agents_tool(
                Path("x"),
                {"action": "start", "new": [{"name": "a", "task": "t"}], "say": "a is on it."},
            )
            assert answer["ends_turn"] is True and answer["say"] == "a is on it."
            assert answer["working"] == "a"
            kept = tool.agents_tool(
                Path("x"), {"action": "start", "new": [{"name": "b", "task": "t"}], "wait": False}
            )
            assert "ends_turn" not in kept


class TestAnAgentStartedToRead:
    """`shared` was only ever *where*: on the first real tree (2026-10-27) the "research" agents kept
    every write tool and an unconfined shell in the person's checkout. `read` is what they can do."""

    @pytest.fixture
    def reader(self, db, repo_dir, no_turns, monkeypatch):
        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        chat = _chat(db)
        answer = agents.start(chat, [{"name": "r", "task": "look", "workspace": "read"}])
        return chat, answer["agents"][0]

    def test_it_shares_the_folder_and_its_row_says_so(self, db, repo_dir, reader):
        _, agent = reader
        row = repo.conversations.get(db, agent["id"])
        assert agent["workspace"] == "read" and row["agent_access"] == agents.READ
        assert row["agent_branch"] == "" and row["agent_folder"] == str(repo_dir)

    def test_writing_and_deleting_are_refused_even_in_bypass(self, repo_dir, reader, monkeypatch):
        _, agent = reader
        monkeypatch.setattr(permissions, "mode", lambda: permissions.Mode.BYPASS)
        with agents.pinned(agent["id"]):
            for kind in ("write", "delete"):
                with pytest.raises(permissions.Denied, match="started to read"):
                    permissions.require_path(kind, repo_dir / "app.py", repo_dir)
            permissions.require_path("read", repo_dir / "app.py", repo_dir)

    @pytest.mark.skipif(not confinement.available(), reason="no sandbox-exec")
    def test_its_commands_can_read_but_not_write(self, repo_dir, reader, monkeypatch):
        """Measured in a real folder under the real home: `tmp_path` is under /private/var, where
        temporary files are allowed, so a write there proves nothing."""
        import shutil
        import uuid

        from kith.infra.workspace import shell

        _, agent = reader
        place = Path.home() / f".kith-read-agent-test-{uuid.uuid4().hex[:8]}"
        place.mkdir()
        (place / "keep.txt").write_text("kept")
        monkeypatch.setattr(permissions, "mode", lambda: permissions.Mode.BYPASS)
        try:
            with agents.pinned(agent["id"]):
                assert "print('hi')" in shell.run_command("cat app.py").output
                wrote = shell.run_command(f"echo x > {place}/new.txt")
                removed = shell.run_command(f"rm {place}/keep.txt")
            assert wrote.exit_code != 0 and not (place / "new.txt").exists()
            assert removed.exit_code != 0 and (place / "keep.txt").exists()
            # And outside a reading agent the same line writes, so the sandbox is what stopped it.
            assert shell.run_command(f"echo x > {place}/new.txt").exit_code == 0
        finally:
            shutil.rmtree(place, ignore_errors=True)

    def test_its_own_agents_read_too(self, db, repo_dir, reader, no_turns):
        _, agent = reader
        answer = agents.start(agent["id"], [{"name": "b", "task": "build it"}])
        row = repo.conversations.get(db, answer["agents"][0]["id"])
        assert row["agent_access"] == agents.READ and row["agent_branch"] == ""

    def test_it_is_told_what_it_is(self, reader):
        _, agent = reader
        assert "started to read" in agents.directive(agent["id"])


class TestMail:
    def test_a_running_turn_takes_it_at_its_next_step(self, db, started, no_turns, monkeypatch):
        chat, agent = started
        # A context, never `monkeypatch.undo()`: that would also undo the fixtures pointing every
        # module away from the real database.
        with monkeypatch.context() as patched:
            patched.setattr(live_turns, "current", lambda conversation_id: object())
            assert agents.message(chat, "api", "also add tests")["delivered"].startswith("it is working")
        taken = agents.take(agent["id"])
        assert "also add tests" in taken[0]["content"]
        assert agents.take(agent["id"]) == []  # once

    def test_a_report_is_a_wake_in_the_handler(self, db, started, no_turns):
        chat, agent = started
        agents.post(chat, agent["id"], "report", "done it")
        last = _transcript(chat)[-1]
        assert last["role"] == "system"
        assert last["from"]["name"] == "api"
        assert "Report from your agent “api”" in last["content"]


class TestTheReport:
    def test_it_goes_to_the_handler_with_its_branch(self, db, started, no_turns):
        chat, agent = started
        row = repo.conversations.get(db, agent["id"])
        (Path(row["agent_folder"]) / "api.py").write_text("x = 1\n")
        conversations.record(db, agent["id"], "assistant", "Built the api; tests pass.")
        agents.turn_ended(agent["id"])
        report = _transcript(chat)[-1]["content"]
        assert "Built the api; tests pass." in report
        assert row["agent_branch"] in report
        assert "1 commit(s)" in report and "committed for it" in report
        assert repo.conversations.get(db, agent["id"])["agent_state"] == agents.DONE

    def test_it_is_also_saved_whole_where_it_can_be_handed_on(self, db, started, no_turns):
        from kith import settings

        chat, agent = started
        conversations.record(db, agent["id"], "assistant", "High · api.py:1 · x is wrong")
        agents.turn_ended(agent["id"])
        report = _transcript(chat)[-1]["content"]
        saved = settings.DATA_DIR / "agent-reports" / f"{agent['id']}-api.md"
        assert str(saved) in report
        assert "High · api.py:1 · x is wrong" in saved.read_text()

    def test_not_while_its_own_agents_are_busy(self, db, started, no_turns, repo_dir, monkeypatch):
        chat, agent = started
        row = repo.conversations.get(db, agent["id"])
        monkeypatch.setattr(agents, "base_dir", lambda: Path(row["agent_folder"]))
        with session_context.working_in(agent["id"]):
            agents.start(agent["id"], [{"name": "tests", "task": "write tests", "workspace": "shared"}])
        before = len(_transcript(chat))
        agents.turn_ended(agent["id"])
        assert len(_transcript(chat)) == before
        assert repo.conversations.get(db, agent["id"])["agent_state"] == agents.WAITING

    def test_not_when_its_handler_stopped_it(self, db, started, no_turns, monkeypatch):
        chat, agent = started
        with monkeypatch.context() as patched:
            patched.setattr(live_turns, "current", lambda conversation_id: object())
            agents.stop(chat, ["api"])
        before = len(_transcript(chat))
        agents.turn_ended(agent["id"], stopped=True)
        assert len(_transcript(chat)) == before
        assert repo.conversations.get(db, agent["id"])["agent_state"] == agents.STOPPED

    def test_a_message_resumes_a_stopped_agent(self, db, started, no_turns):
        chat, agent = started
        agents.stop(chat, ["api"])
        agents.message(chat, "api", "carry on")
        assert repo.conversations.get(db, agent["id"])["agent_state"] == agents.WORKING
        assert no_turns[-1] == agent["id"]

    def test_stopping_it_ends_what_it_left_running(self, db, started, no_turns, monkeypatch):
        """18 Dec 2026: "Stopped", and its four-minute tuning run went on in its folder."""
        chat, agent = started
        ended: list[str] = []
        monkeypatch.setattr(
            agents.process_service.processes, "stop_everything_of", lambda c: ended.append(c) or []
        )
        agents.stop(chat, ["api"])
        assert ended == [agent["id"]]

    def test_closing_a_finished_one_ends_its_dev_server(self, db, started, no_turns, monkeypatch):
        chat, agent = started
        repo.conversations.set_agent(db, agent["id"], agent_state=agents.DONE)
        ended: list[str] = []
        monkeypatch.setattr(
            agents.process_service.processes, "stop_everything_of", lambda c: ended.append(c) or []
        )
        agents.close(chat, ["api"], force=True)
        assert agent["id"] in ended

    def test_the_persons_own_chat_keeps_its_runs_through_stop(self, db, started, monkeypatch):
        chat, _ = started
        ended: list[str] = []
        monkeypatch.setattr(
            agents.process_service.processes, "stop_everything_of", lambda c: ended.append(c) or []
        )
        assert agents.end_what_it_runs(chat) == []
        assert ended == []


class TestAsking:
    def test_the_question_goes_up_and_the_answer_comes_down(self, started, no_turns):
        chat, agent = started
        answer: dict = {}
        asking = threading.Thread(
            target=lambda: answer.update(agents.ask_up(agent["id"], [{"question": "Postgres or SQLite?"}]))
        )
        asking.start()
        for _ in range(250):
            said = _transcript(chat)
            if said and "Postgres or SQLite?" in said[-1]["content"]:
                break
            time.sleep(0.02)
        question = _transcript(chat)[-1]
        assert "Postgres or SQLite?" in question["content"]
        assert agents.message(chat, "api", "SQLite")["delivered"].startswith("answered")
        asking.join(timeout=5)
        assert answer == {"ok": True, "answered": True, "from": "conductor", "answer": "SQLite"}

    def test_stopping_lets_go_of_the_question(self, started, no_turns):
        _, agent = started
        answer: dict = {}
        asking = threading.Thread(target=lambda: answer.update(agents.ask_up(agent["id"], ["Which?"])))
        asking.start()
        for _ in range(100):
            if agents.asking(agent["id"]):
                break
            time.sleep(0.02)
        agents.release(agent["id"])
        asking.join(timeout=5)
        assert answer["answered"] is False


class TestWaiting:
    """`agents` wait: a handler's way to do nothing while its agents work — measured as the
    missing piece on the first real run, where handlers read instead. It ends the turn rather
    than holding it open: the next report starts the next one."""

    def test_it_ends_the_turn_while_an_agent_is_working(self, started):
        chat, _ = started
        answer = agents.wait_for(chat, "api is building the endpoint; I'll merge when it reports.")
        assert answer["ends_turn"] is True
        assert answer["say"] == "api is building the endpoint; I'll merge when it reports."
        assert answer["working"] == "api"

    def test_mail_already_here_is_acted_on_instead(self, started, monkeypatch):
        chat, agent = started
        # The handler's turn is running — it is the turn calling `agents` wait — so the report
        # waits for its next step instead of starting a turn of its own.
        real = live_turns.current
        monkeypatch.setattr(live_turns, "current", lambda one: object() if one == chat else real(one))
        agents.post(chat, agent["id"], "report", "done")
        assert agents.wait_for(chat, "waiting") == {"ok": True, "arrived": "report from api — it is below."}

    def test_something_the_person_said_is_acted_on_instead(self, started):
        chat, _ = started
        steering.steer(chat, "also do the docs")
        try:
            answer = agents.wait_for(chat, "waiting")
        finally:
            steering.forget(chat)
        assert "ends_turn" not in answer and "Your person said something" in answer["note"]

    def test_something_queued_for_afterwards_is_what_ending_the_turn_is_for(self, started):
        """The person's ⌘⏎ goes when the turn ends. Parked, the turn never ended, so it never went."""
        chat, _ = started
        steering.steer(chat, "then the docs", when=steering.AFTER)
        try:
            assert agents.wait_for(chat, "waiting")["ends_turn"] is True
        finally:
            steering.forget(chat)

    def test_it_does_not_end_the_turn_when_nobody_is_working(self, db, started):
        """Nothing would start the next turn, so ending this one is a session asleep for good."""
        chat, agent = started
        repo.conversations.set_agent(db, agent["id"], agent_state=agents.DONE)
        answer = agents.wait_for(chat, "waiting")
        assert "ends_turn" not in answer and "None of your agents is working" in answer["note"]

    def test_there_is_nothing_to_wait_for_without_agents(self, db):
        assert agents.wait_for(_chat(db), "waiting")["ok"] is False

    def test_the_report_then_starts_the_next_turn(self, started, no_turns):
        """Nothing is woken: with no turn running, mail opens one — the door agents always had."""
        chat, agent = started
        assert agents.wait_for(chat, "waiting")["ends_turn"] is True
        assert agents.post(chat, agent["id"], "report", "done") == "started"
        assert chat in no_turns


class TestTheDefaultStrategy:
    def test_it_is_lead_dont_read_and_it_ships(self):
        from kith import settings
        from kith.services import tuning

        assert tuning.value("agent_strategy") == "lead-dont-read"
        manifest = (settings.BUNDLED_SKILLS_DIR / "lead-dont-read" / "SKILL.md").read_text()
        assert "name: lead-dont-read" in manifest and "`agents` wait" in manifest


class TestWhatTheStrategySays:
    """The three decisions the Dec 4 engine-sim tree got wrong or right, measured 2026-12-07.

    Twelve agents, $38. Nine follow-up turns ($6.78) redid sound tuning, calibration and dyno work
    because the solver they were built against landed late and then changed; nine ($7.63) fixed
    defects found only after merge — the solver's 26% heat-release shortfall, caught by the
    independent verifier after three other parts had tuned against it. Routing corrections back to
    the agent that did the work is what Claude Code's teams and Codex do too, and stays.
    """

    def manifest(self) -> str:
        from kith import settings

        return (settings.BUNDLED_SKILLS_DIR / "lead-dont-read" / "SKILL.md").read_text()

    def test_when_unsure_whether_parts_are_independent_it_builds_them_itself(self):
        assert "When unsure whether parts are independent, build them yourself" in self.manifest()

    def test_building_alone_is_not_a_reason_to_skip_the_fresh_check(self):
        """From November to 2026-12-17 he chose agents himself in about 3 of 17 builds. "Tightly
        coupled, do it myself" was a fair answer to splitting, and it also threw away the only
        place a fresh check was asked for — so solo builds were graded by the one who built them,
        and the next message was "wtf is this" or "shit no fun".
        """
        text = self.manifest()
        assert "This holds when you built every line yourself" in text
        assert "Decide the split a second time once something runs" in text

    def test_an_agent_does_not_start_a_checker_of_its_own_part(self):
        assert "if you are an agent yourself, your handler has your part checked" in self.manifest()

    def test_the_skill_every_build_reads_names_the_plan_and_the_check(self):
        """`brainstorming` is the procedure he is already following when he builds; a step that is
        only in the strategy is one he has to remember."""
        from kith import settings

        text = (settings.BUNDLED_SKILLS_DIR / "brainstorming" / "SKILL.md").read_text()
        assert "set its `check`" in text
        assert "Have it checked before you report" in text
        assert "Build the first slice in the same turn" in text

    def test_what_others_build_on_goes_first_and_is_checked_before_they_start(self):
        text = self.manifest()
        assert "Foundation first" in text
        assert "Check the foundation before anything builds on it" in text

    def test_a_checker_gets_the_code_and_the_ask_not_the_claim(self):
        assert "not the builder's report" in self.manifest()

    def test_a_correction_goes_back_to_the_agent_that_did_the_work(self):
        text = self.manifest()
        assert "`agents` message that agent" in text
        assert "new, separate work" in text

    def test_it_names_the_close_parameter_the_tool_has(self):
        assert 'names=["all"]' in self.manifest()


class TestClosing:
    def test_unmerged_work_is_refused_then_merged_work_is_closed(self, db, started, no_turns, repo_dir):
        chat, agent = started
        row = repo.conversations.get(db, agent["id"])
        repo.conversations.set_agent(db, agent["id"], agent_state=agents.DONE)
        (Path(row["agent_folder"]) / "api.py").write_text("x = 1\n")
        worktrees.commit_leftovers(Path(row["agent_worktree"]), "api")

        refused = agents.close(chat, ["api"])
        assert refused["closed"] == [] and "not merged" in refused["refused"][0]["why"]

        _git(repo_dir, "merge", "-q", row["agent_branch"])
        closed = agents.close(chat, ["all"])
        assert closed["closed"] == ["api"]
        assert not Path(row["agent_worktree"]).exists()
        assert repo.conversations.get(db, agent["id"])["agent_state"] == agents.CLOSED
        assert agents.children(chat) == []

    def test_a_working_agent_is_refused_unless_forced(self, db, started, no_turns):
        chat, _ = started
        assert agents.close(chat, ["api"])["refused"][0]["why"].startswith("still working")
        assert agents.close(chat, ["api"], force=True)["closed"] == ["api"]

    def test_a_shared_agent_never_removes_the_folder_it_shares(self, db, repo_dir, no_turns, monkeypatch):
        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        chat = _chat(db)
        agents.start(chat, [{"name": "reader", "task": "t", "workspace": "shared"}])
        agents.close(chat, ["all"], force=True)
        assert (repo_dir / "app.py").exists()


class TestRestart:
    def test_working_agents_are_resumed_and_mail_is_delivered(self, db, started, no_turns):
        chat, agent = started
        no_turns.clear()
        repo.agent_mail.post(db, chat, agent["id"], "report", "finished while you were down")
        assert agents.recover() == 2
        assert set(no_turns) == {chat, agent["id"]}
        resumed = _transcript(agent["id"])[-1]
        assert "Kith restarted" in resumed["content"]

    def test_an_interrupted_ask_in_an_agent_is_closed_without_a_card(self, started):
        from kith.services import questions

        _, agent = started
        conversations.record_event(
            agent["id"],
            "tool_call",
            {"id": "c1", "name": "ask", "arguments": {"questions": [{"question": "q?", "options": ["a"]}]}},
        )
        # Not `== 1`: recovery sweeps every transcript in the session's shared folder, so a parked
        # conversation from `test_a_question_survives_a_restart` on the same worker counts too.
        assert questions.recover_interrupted() >= 1
        assert questions.open_question(agent["id"]) is None
        closed = [e for e in conversations.read(agent["id"]) if e.get("type") == "tool_result"]
        assert "your handler" in closed[-1]["result"]["note"]

    def test_deleting_a_chat_closes_its_agents_and_their_worktrees(self, db, started):
        chat, agent = started
        worktree = Path(repo.conversations.get(db, agent["id"])["agent_worktree"])
        agents.forget(chat)
        assert repo.conversations.get(db, agent["id"])["agent_state"] == agents.CLOSED
        assert not worktree.exists()


# --------------------------------------------------------------------------- #
# What a session is told
# --------------------------------------------------------------------------- #


class TestWhatItIsTold:
    def test_an_agent_is_framed_by_its_handler_and_a_chat_is_not(self, started):
        from kith.services.turn import prompt

        chat, agent = started
        framed = prompt.directive_for(agent["id"])
        assert "“api”, started by conductor" in framed and agent["branch"] in framed
        assert prompt.directive_for(chat) == prompt.CHAT_DIRECTIVE

    def test_the_map_carries_each_agent_s_figures_and_task(self, db, started, client):
        chat, agent = started
        repo.conversations.add_usage(
            db, agent["id"], tokens=446_512, cost=0.73, context=120_000, model="m/one"
        )
        repo.conversations.add_usage(db, agent["id"], tokens=1_000, seconds=12.5)
        repo.conversations.add_usage(db, chat, context=522_600, model="m/conductor")
        body = client.get(f"/api/conversations/{chat}/agents").get_json()
        node = body["agents"][0]
        assert node["tokens"] == 447_512 and node["costUsd"] == 0.73 and node["seconds"] == 12.5
        assert node["contextTokens"] == 120_000 and node["modelUsed"] == "m/one"
        assert node["task"] == "build the api"
        assert body["self"]["contextTokens"] == 522_600 and body["self"]["name"] == "conductor"

    def test_a_handler_sees_its_agents(self, started):
        chat, _ = started
        block = agents.agents_block(chat)
        assert "[Your agents" in block and "- api: working" in block

    def test_and_what_each_one_is_on(self, started):
        """A name says who; only the task says whether something new already belongs to it."""
        chat, _ = started
        assert "- api: working — on: build the api" in agents.agents_block(chat)

    def test_a_long_task_is_shown_by_its_opening(self, db, repo_dir, no_turns, monkeypatch):
        monkeypatch.setattr(paths, "base_dir", lambda: repo_dir)
        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        chat = _chat(db)
        agents.start(chat, [{"name": "long", "task": "Rebuild the importer. " + "detail " * 200}])
        line = agents.agents_block(chat).splitlines()[1]
        assert "on: Rebuild the importer." in line and line.count("detail") < 40 and "…" in line

    def test_the_strategy_rides_whole_in_the_cached_head(self, monkeypatch):
        from kith.config import default_config
        from kith.services import skills

        monkeypatch.setattr(skills, "_strategy_name", lambda: "divide-and-conquer")
        system = default_config().system
        assert "## How you work with agents (strategy: divide-and-conquer)" in system
        assert "**divide-and-conquer**" not in skills.index()


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #


class TestTheTools:
    def test_ask_inside_an_agent_goes_to_its_handler(self, started, monkeypatch):
        from kith.tools import asking

        _, agent = started
        seen = {}
        monkeypatch.setattr(
            agents, "ask_up", lambda conversation_id, questions: seen.setdefault("up", conversation_id)
        )
        with session_context.working_in(agent["id"]):
            asking.ask(Path("x"), {"questions": [{"question": "q", "options": ["a"]}]})
        assert seen["up"] == agent["id"]

    def test_messaging_its_handler_by_name_is_a_note_up(self, started, no_turns):
        from kith.tools import agents as agent_tools

        chat, agent = started
        with session_context.working_in(agent["id"]):
            answer = agent_tools.message_agents(
                Path("x"), {"messages": [{"agent": "conductor", "text": "the clock is unsafe"}]}
            )
        assert "error" not in answer["messages"][0]
        last = _transcript(chat)[-1]
        assert "Note from your agent “api”" in last["content"] and "the clock is unsafe" in last["content"]

    def test_a_handler_still_cannot_message_an_agent_it_does_not_have(self, started):
        from kith.tools import agents as agent_tools

        chat, _ = started
        with session_context.working_in(chat):
            answer = agent_tools.message_agents(
                Path("x"), {"messages": [{"agent": "conductor", "text": "hi"}]}
            )
        assert "no open agent" in answer["messages"][0]["error"]


# --------------------------------------------------------------------------- #
# The person talks to an agent directly
# --------------------------------------------------------------------------- #


def _fake_turns(monkeypatch, db: Path) -> list[dict]:
    """Turns through the real route with no model: who ran, what opened it, on which model, in
    which folder, and whether it could write."""
    from kith.api.routes import chat as route

    ran: list[dict] = []

    def fake_turn(
        recorder, messages, config, conversation_id, opening="", *, stop_switch=None, tool_host=None
    ):
        ran.append(
            {
                "id": conversation_id,
                "opening": opening,
                "model": str(config.model or ""),
                "folder": session_context.isolated_copy(),
                "reading": session_context.reads_only(),
            }
        )
        conversations.record(db, conversation_id, "assistant", "On it.")
        yield '{"type": "delta", "role": "text", "text": "ok"}\n'

    monkeypatch.setattr(route, "_turn", fake_turn)
    monkeypatch.setattr(route, "_build_messages", lambda history, *a, **k: list(history))
    monkeypatch.setattr(route, "_tool_block_chars", lambda: 0)
    monkeypatch.setattr(route.tools, "host", lambda *a, **k: SimpleNamespace(schemas=lambda *a, **k: []))
    return ran


def _settle(until, seconds: float = 4.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not until():
        time.sleep(0.02)


def _type_to(client, conversation_id: str, words: str, **extra):
    sent = client.post(
        "/api/chat",
        json={"messages": [{"role": "user", "content": words}], "conversationId": conversation_id, **extra},
    )
    if sent.status_code == 200:
        sent.get_data()  # drains the stream, so the turn has run
    return sent


#: What the person said, as an agent reads it — headed, because nothing else marks it as theirs.
#: The harness also writes unheaded messages into an agent (a background process finishing), so
#: "no heading" could not have meant "the person".
YOU = {"id": "", "name": "you", "kind": "person"}


def _from_you(words: str) -> str:
    return f"[From your person]\n\n{words}"


class TestThePersonTalksToAnAgent:
    """You can write to any agent in the tree, not only to the conductor.

    Agents always could hear each other mid-run — 82 of 82 messages a handler sent a working agent
    arrived, median 8 s. What was missing was a door for the person: `/chat` and `/steer` answered
    an agent with a 409, so redirecting one meant asking the conductor to relay it.
    """

    @pytest.mark.parametrize("state", [agents.DONE, agents.STOPPED])
    def test_a_message_to_an_idle_agent_starts_it_where_it_works_on_its_own_model(
        self, db, started, client, monkeypatch, state
    ):
        _, agent = started
        ran = _fake_turns(monkeypatch, db)
        repo.conversations.set_agent(db, agent["id"], agent_state=state, agent_model="vendor/agent-model")

        # What the window has picked for its own chats. An agent keeps its own model — switching
        # it mid-task would also throw away its cache.
        sent = _type_to(client, agent["id"], "also add tests", config={"model": "person/picked-model"})
        assert sent.status_code == 200
        _settle(lambda: ran)

        assert len(ran) == 1
        assert ran[0]["id"] == agent["id"]
        assert ran[0]["opening"] == _from_you("also add tests")
        assert ran[0]["model"] == "vendor/agent-model"
        # In its own worktree, not wherever the request came from.
        assert ran[0]["folder"] == repo.conversations.get(db, agent["id"])["agent_worktree"]
        yours = [m for m in _transcript(agent["id"]) if m.get("from") == YOU]
        assert [m["content"] for m in yours] == [_from_you("also add tests")]
        assert yours[0]["role"] == "user"

    def test_an_agent_that_only_reads_still_only_reads_when_you_start_it(
        self, db, repo_dir, no_turns, client, monkeypatch
    ):
        monkeypatch.setattr(paths, "base_dir", lambda: repo_dir)
        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        chat = _chat(db)
        agent = agents.start(chat, [{"name": "look", "task": "read it", "workspace": "read"}])["agents"][0]
        repo.conversations.set_agent(db, agent["id"], agent_state=agents.DONE)
        ran = _fake_turns(monkeypatch, db)

        assert _type_to(client, agent["id"], "now check the tests too").status_code == 200
        _settle(lambda: ran)

        assert ran and ran[0]["reading"] is True

    def test_its_handler_is_told_without_being_woken_for_it(self, db, started, no_turns):
        chat, agent = started
        before = list(no_turns)

        agents.person_said(agent["id"], "use postgres, not sqlite")

        notes = [m for m in repo.agent_mail.waiting(db, chat) if m["kind"] == "note"]
        assert len(notes) == 1
        assert notes[0]["from_id"] == agent["id"]
        assert "use postgres, not sqlite" in notes[0]["body"]
        # It waits for the handler's next step; it does not start a turn of its own.
        assert no_turns == before

    def test_a_steer_reaches_a_running_agent_and_its_handler_hears_of_it(self, db, started, client):
        from kith.api.routes import chat as route

        chat, agent = started
        live = live_turns.begin(agent["id"])
        try:
            sent = client.post(f"/api/chat/{agent['id']}/steer", json={"message": "skip the docs"})
            assert sent.status_code == 200
            assert sent.get_json()["steering"] is True
            delivered = route._deliver_steer(agent["id"])
        finally:
            live_turns.finish(live)

        # The agent reads it headed; the window shows the words.
        assert delivered == {"content": _from_you("skip the docs"), "said": "skip the docs"}
        last = _transcript(agent["id"])[-1]
        assert (
            last["role"] == "user" and last["content"] == _from_you("skip the docs") and last["from"] == YOU
        )
        assert any("skip the docs" in m["body"] for m in repo.agent_mail.waiting(db, chat))

    def test_a_finished_background_task_is_not_passed_up_as_the_person(self, db, started):
        """Seen on 2026-12-17: an agent's own finished task reached its handler as "Your person
        wrote to me directly: Something you started in the background has finished"."""
        from kith.api.routes import chat as route

        chat, agent = started
        before = len(repo.agent_mail.waiting(db, chat))
        live = live_turns.begin(agent["id"])
        try:
            route._wake(agent["id"], "Something you started in the background has finished.")
            route._deliver_steer(agent["id"])
        finally:
            live_turns.finish(live)

        last = _transcript(agent["id"])[-1]
        assert last["role"] == "system" and "From your person" not in last["content"]
        assert len(repo.agent_mail.waiting(db, chat)) == before, "nothing said to the handler"

    def test_your_unread_steer_restarts_an_agent_its_handler_had_stopped_and_it_still_reports(
        self, db, started, monkeypatch
    ):
        from kith.api.routes import chat as route

        chat, agent = started
        ran = _fake_turns(monkeypatch, db)
        # Stopped by its handler mid-turn, with what you said still unread: the quiet flag that
        # keeps a stopped turn from reporting must not swallow the turn your words start.
        repo.conversations.set_agent(db, agent["id"], agent_state=agents.STOPPED)
        agents._quiet.add(agent["id"])

        route._send_unread_steer(agent["id"], "keep going, but skip the docs")
        _settle(lambda: any("Report from your agent" in m["content"] for m in _transcript(chat)))

        assert ran and ran[0]["opening"] == _from_you("keep going, but skip the docs")
        assert any("Report from your agent “api”" in m["content"] for m in _transcript(chat))

    def test_an_agent_waiting_on_its_question_takes_your_reply_as_the_answer(self, db, started, client):
        chat, agent = started
        got: dict = {}
        asking = threading.Thread(
            target=lambda: got.update(agents.ask_up(agent["id"], ["sqlite or postgres?"]))
        )
        asking.start()
        _settle(lambda: agents.asking(agent["id"]))
        live = live_turns.begin(agent["id"])
        try:
            sent = client.post(f"/api/chat/{agent['id']}/steer", json={"message": "postgres"})
        finally:
            live_turns.finish(live)
        asking.join(timeout=3)

        assert sent.status_code == 200 and sent.get_json()["steering"] is True
        assert got["answered"] is True
        assert got["answer"] == "postgres"
        assert got["from"] == "your person"
        # Waiting or already taken: the question `ask_up` sent asks for a handler turn, and when
        # that turn starts late (a loaded runner) it takes this note along with the question.
        notes = repo.agent_mail.waiting(db, chat) + repo.agent_mail.delivered(db, chat, kind="note")
        assert any(m["kind"] == "note" and "postgres" in m["body"] for m in notes)

    def test_a_closed_agent_still_refuses_you(self, db, started, client):
        _, agent = started
        repo.conversations.set_agent(db, agent["id"], agent_state=agents.CLOSED)

        typed = _type_to(client, agent["id"], "hi")
        steered = client.post(f"/api/chat/{agent['id']}/steer", json={"message": "hi"})

        assert typed.status_code == 409 and "closed" in typed.get_json()["error"]
        assert steered.status_code == 409 and "closed" in steered.get_json()["error"]

    def test_an_agent_is_told_how_its_person_reaches_it_and_where_its_replies_go(self, started):
        _, agent = started
        said = agents.directive(agent["id"])
        assert "cannot talk to the person" not in said
        assert "[From your person]" in said
        assert "reads your replies in this conversation" in said
        # The mid-task channel up, named — 17 of 148 agents reached for it before it existed.
        assert "`agents` message conductor by name" in said

    def test_an_agent_is_not_told_about_a_board_that_no_longer_exists(self, started):
        """The project board went on 2026-12-06; every agent was still told it belonged to the
        conductor, beside a `tasks` list that is now its own."""
        _, agent = started
        assert "board" not in agents.directive(agent["id"])


# --------------------------------------------------------------------------- #
# Through the real turn machinery
# --------------------------------------------------------------------------- #


class TestTheWholeLoop:
    def test_a_handler_starts_an_agent_and_its_report_wakes_the_handler(self, db, repo_dir, monkeypatch):
        from kith.api.routes import chat as route

        turns: list[tuple[str, str, str]] = []

        def fake_turn(
            recorder, messages, config, conversation_id, opening="", *, stop_switch=None, tool_host=None
        ):
            turns.append((conversation_id, opening, session_context.isolated_copy()))
            reply = "Done: added api.py." if agents.is_agent(conversation_id) else "Merged it."
            if agents.is_agent(conversation_id):
                (Path(paths.base_dir()) / "api.py").write_text("x = 1\n")
            conversations.record(db, conversation_id, "assistant", reply)
            yield '{"type": "delta", "role": "text", "text": "ok"}\n'

        monkeypatch.setattr(route, "_turn", fake_turn)
        monkeypatch.setattr(route, "_build_messages", lambda history, *a, **k: list(history))
        monkeypatch.setattr(route, "_tool_block_chars", lambda: 0)
        monkeypatch.setattr(route.tools, "host", lambda *a, **k: SimpleNamespace(schemas=lambda *a, **k: []))
        monkeypatch.setattr(agents, "base_dir", lambda: repo_dir)
        from kith.kernel import turns as supervisor

        supervisor.install(route.run_queued)

        chat = _chat(db)
        with session_context.working_in(chat):
            agent = agents.start(chat, [{"name": "api", "task": "add api.py"}])["agents"][0]

        for _ in range(200):
            if len(turns) >= 2 and not live_turns.live():
                break
            time.sleep(0.02)

        assert [who for who, _, _ in turns] == [agent["id"], chat]
        # The agent ran in its own worktree, with nothing of the handler's context.
        row = repo.conversations.get(db, agent["id"])
        assert turns[0][2] == row["agent_worktree"]
        assert turns[1][2] == ""
        # Its report woke the handler.
        assert "Report from your agent “api”" in turns[1][1]
        assert "Done: added api.py." in turns[1][1]
        assert repo.conversations.get(db, agent["id"])["agent_state"] == agents.DONE
        assert _git(Path(row["agent_worktree"]), "log", "-1", "--format=%s").endswith(
            "left uncommitted when it reported"
        )

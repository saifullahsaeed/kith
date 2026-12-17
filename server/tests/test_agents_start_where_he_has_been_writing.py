"""A chat with no project starts its agents in the folder it has been writing in.

Five recorded conversations (2026-10-20 to 2026-12-16) had their first `agents` start refused with
"Say which folder the work is in", and each sent every brief again — 2,000 to 17,500 characters —
to add one path. In three of them every file the conversation had written was in one project, so
the answer was already in `file_touches`. The other two had written nothing, and there the
question is a real one: it is still asked, and the briefs are kept so the answer is only a folder.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from kith.infra import workspace
from kith.infra.db import repositories as repo
from kith.infra.workspace import paths
from kith.kernel import session_context, turns
from kith.services import agents, conversations, touched
from kith.tools import agents as tool

BRIEF = "build the api: " + "everything it needs to know. " * 40


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True, check=True
    )


def _repository(here: Path) -> Path:
    here.mkdir(parents=True, exist_ok=True)
    _git(here, "init", "-q", "-b", "main")
    (here / "README.md").write_text("hi\n")
    _git(here, "add", "-A")
    _git(here, "commit", "-q", "-m", "start")
    return here.resolve()


@pytest.fixture
def db(never_the_real_database) -> Path:
    return never_the_real_database


@pytest.fixture
def root(never_the_real_workspace) -> Path:
    """The workspace as it really is: itself one repository, holding many projects."""
    return _repository(Path(never_the_real_workspace))


@pytest.fixture(autouse=True)
def no_turns():
    """Agents started without a model behind them."""

    def start(request: turns.Request) -> bool:
        if not agents.take(request.conversation_id):
            return False
        turns.ended(request)
        return True

    turns.install(start)


@pytest.fixture
def chat(db: Path, root: Path) -> str:
    return conversations.start(db, "build the thing")["id"]


def _touch(db: Path, chat: str, tool_name: str, *files: Path) -> None:
    """Recorded the way `run_tool` records it, so the stored paths are the real shape."""
    with session_context.working_in(chat):
        for file in files:
            if tool_name != "delete_file":
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("x\n")
            touched.record(db, tool_name, {"path": str(file)}, "ok")


def _start(chat: str, **args) -> dict:
    with session_context.working_in(chat):
        return tool.agents_tool(Path("x"), {"action": "start", "wait": False, **args})


def _new(*names: str) -> list[dict]:
    return [{"name": name, "task": BRIEF} for name in names]


def _source(db: Path, answer: dict) -> str:
    """The checkout the first agent was branched from."""
    return repo.conversations.get(db, answer["agents"][0]["id"])["agent_source"].splitlines()[-1]


class TestOneClearFolder:
    def test_the_agents_start_in_the_project_he_has_been_writing_in(self, db, root, chat):
        game = _repository(root / "helicopter-road")
        _touch(db, chat, "write_file", game / "index.html", game / "src" / "main.js")
        answer = _start(chat, new=_new("world", "hud"))
        assert [one["name"] for one in answer["agents"]] == ["world", "hud"]
        assert _source(db, answer) == str(game)

    def test_the_answer_says_which_folder_was_worked_out(self, db, root, chat):
        game = _repository(root / "helicopter-road")
        _touch(db, chat, "write_file", game / "index.html")
        assert str(game) in _start(chat, new=_new("world"))["working_from"]

    def test_a_folder_he_names_wins_and_is_not_announced(self, db, root, chat):
        _touch(db, chat, "write_file", _repository(root / "one") / "a.py")
        two = _repository(root / "two")
        answer = _start(chat, new=_new("a"), folder=str(two))
        assert _source(db, answer) == str(two) and "working_from" not in answer

    def test_a_project_that_is_not_its_own_repository_is_still_a_project(self, db, root, chat):
        _touch(db, chat, "write_file", root / "sniper-game" / "js" / "main.js")
        answer = _start(chat, new=[{"name": "a", "task": "t", "workspace": "shared"}])
        assert answer["agents"][0]["folder"] == str(root / "sniper-game")

    def test_a_repository_below_a_plain_folder_is_the_project(self, db, root, chat):
        app = _repository(root / "apps" / "ledger")
        _touch(db, chat, "write_file", app / "a.py")
        assert _source(db, _start(chat, new=_new("a"))) == str(app)

    def test_a_repository_outside_the_workspace(self, db, root, chat, tmp_path):
        outside = _repository(tmp_path / "their-code")
        _touch(db, chat, "write_file", outside / "lib" / "a.py")
        assert _source(db, _start(chat, new=_new("a"))) == str(outside)

    def test_scratch_and_loose_files_do_not_compete_with_the_project(self, db, root, chat, tmp_path):
        game = _repository(root / "game")
        _touch(
            db,
            chat,
            "write_file",
            game / ".kith" / "scratch" / "shot.js",
            root / ".kith" / "scratch" / "sim.js",  # the workspace's own notes
            root / "note.html",  # loose in the workspace
            tmp_path / "loose" / "check.mjs",  # outside it, in no repository
            workspace.internal() / "skills" / "mine" / "SKILL.md",  # Kith's own records
        )
        assert _source(db, _start(chat, new=_new("a"))) == str(game)

    def test_reading_another_project_does_not_compete(self, db, root, chat):
        game = _repository(root / "game")
        _touch(db, chat, "write_file", game / "a.py")
        _touch(db, chat, "read_file", _repository(root / "reference") / "b.py")
        assert _source(db, _start(chat, new=_new("a"))) == str(game)


class TestItStillAsks:
    def _refused(self, answer: dict) -> str:
        assert answer["ok"] is False and "agents" not in answer
        return answer["error"]

    def test_two_folders_are_both_named(self, db, root, chat):
        one, two = _repository(root / "one"), _repository(root / "two")
        _touch(db, chat, "write_file", one / "a.py", one / "b.py", two / "c.py")
        error = self._refused(_start(chat, new=_new("a")))
        assert str(one) in error and str(two) in error and "`folder`" in error

    def test_deleting_in_a_folder_counts_as_working_there(self, db, root, chat):
        one, two = _repository(root / "one"), _repository(root / "two")
        _touch(db, chat, "write_file", one / "a.py")
        _touch(db, chat, "delete_file", two / "README.md")
        assert str(two) in self._refused(_start(chat, new=_new("a")))

    def test_no_writes_at_all(self, db, root, chat):
        _touch(db, chat, "read_file", _repository(root / "game") / "a.py")
        assert "`folder`" in self._refused(_start(chat, new=_new("a")))

    def test_only_loose_files_never_mean_the_whole_workspace(self, db, root, chat):
        _touch(db, chat, "write_file", root / "note.html", root / ".kith" / "scratch" / "a.py")
        self._refused(_start(chat, new=_new("a")))

    def test_a_project_folder_that_is_gone_is_not_offered(self, db, root, chat):
        _touch(db, chat, "delete_file", root / "gone" / "a.py")
        assert "gone" not in self._refused(_start(chat, new=_new("a")))

    def test_another_conversation_s_writes_say_nothing_about_this_one(self, db, root, chat):
        other = conversations.start(db, "something else")["id"]
        _touch(db, other, "write_file", _repository(root / "game") / "a.py")
        self._refused(_start(chat, new=_new("a")))


class TestTheBriefsAreKept:
    def test_the_retry_passes_only_the_folder(self, db, root, chat):
        game = _repository(root / "game")
        assert "kept" in _start(chat, new=_new("world", "hud"))["error"]
        answer = _start(chat, folder=str(game))
        assert [one["name"] for one in answer["agents"]] == ["world", "hud"]
        said = conversations.read(answer["agents"][0]["id"])
        first = next(entry for entry in said if entry.get("type") == "message")
        assert BRIEF.strip() in first["content"]

    def test_a_folder_that_is_not_there_keeps_them_too(self, db, root, chat):
        game = _repository(root / "game")
        assert _start(chat, new=_new("world"), folder="gmae")["ok"] is False
        assert _start(chat, folder=str(game))["agents"][0]["name"] == "world"

    def test_briefs_sent_again_replace_the_kept_ones(self, db, root, chat):
        game = _repository(root / "game")
        _start(chat, new=_new("world"))
        assert [one["name"] for one in _start(chat, new=_new("hud"), folder=str(game))["agents"]] == ["hud"]

    def test_they_are_used_once(self, db, root, chat):
        game = _repository(root / "game")
        _start(chat, new=_new("world"))
        _start(chat, folder=str(game))
        assert "Name at least one agent" in _start(chat, folder=str(game))["error"]

    def test_they_belong_to_the_conversation_that_wrote_them(self, db, root, chat):
        _start(chat, new=_new("world"))
        other = conversations.start(db, "something else")["id"]
        assert "Name at least one agent" in _start(other, folder=str(_repository(root / "game")))["error"]


def test_the_workspace_fixture_is_the_one_kith_uses(root):
    """The whole file rests on it: a root that is not `paths.root()` would infer nothing."""
    assert paths.root().resolve() == root

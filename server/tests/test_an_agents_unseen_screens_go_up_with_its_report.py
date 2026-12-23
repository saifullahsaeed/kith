"""What an agent changed and never looked at is its handler's to settle, by record and not by reading.

2026-12-22: three agents built the screens and none of them opened one. One wrote in its report that
it had not looked. Its handler read that, merged all three branches, ticked its own list to the end
and told the person it was done — the handler had changed no screen itself, so nothing about its own
work was missing.

So an agent's unseen screens go into its handler's own record, under the paths they have in the
handler's folder, and stay there until a picture of the agent's work is looked at.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import kith.config
from kith.infra.db import repositories as repo
from kith.infra.workspace import paths
from kith.kernel import turns
from kith.services import agents, conversations, evidence, finishing, screens

PAGE = "export function Logs() {\n  return <main>Logs</main>;\n}\n"
BETTER = PAGE.replace("<main>", "<main className='wide'>")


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
    return never_the_real_database


@pytest.fixture(autouse=True)
def _alone(monkeypatch):
    """A model that can see, and deliveries that start no turn."""
    monkeypatch.setattr(kith.config, "model_capabilities", lambda: {"images": True})

    def start(request: turns.Request) -> bool:
        took = agents.take(request.conversation_id)
        if took:
            turns.ended(request)
        return bool(took)

    turns.install(start)


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Path:
    here = tmp_path / "project"
    (here / "src").mkdir(parents=True)
    _git(here, "init", "-q", "-b", "main")
    (here / "package.json").write_text("{}")
    (here / "src" / "Logs.tsx").write_text(PAGE)
    _git(here, "add", "-A")
    _git(here, "commit", "-q", "-m", "start")
    monkeypatch.setattr(paths, "base_dir", lambda: here)
    monkeypatch.setattr(agents, "base_dir", lambda: here)
    return here


@pytest.fixture
def pair(db, project) -> tuple[str, dict]:
    """A chat, and an agent of its own in a worktree."""
    chat = conversations.start(db, "build the screens")["id"]
    agent = agents.start(chat, [{"name": "ui", "task": "build the logs screen"}])["agents"][0]
    row = repo.conversations.get(db, agent["id"])
    assert row is not None
    return chat, row


def _edits(row: dict, name: str, text: str) -> Path:
    file = Path(row["agent_worktree"]) / "src" / name
    file.write_text(text)
    evidence.note(row["id"], "edit", {"paths": [str(file)], "lines": len(text.splitlines())})
    return file


def _reports(db: Path, row: dict) -> str:
    conversations.record(db, row["id"], "assistant", "Built it.")
    agents.turn_ended(row["id"])
    said = [one for one in conversations.read(row["parent_id"]) if one.get("type") == "message"]
    return str(said[-1]["content"])


def _looks(conversation_id: str, file: Path) -> None:
    screens.looked(conversation_id, "http://localhost:5173/", pictures=["/shots/1.png"], drawn_by=[str(file)])


def test_the_report_says_what_it_never_opened(db, pair):
    _, row = pair
    _edits(row, "Logs.tsx", BETTER)
    report = _reports(db, row)
    assert "never looked at" in report and "`src/Logs.tsx`" in report


def test_its_handler_cannot_finish_on_them(db, project, pair):
    """Before the branch is merged and after it: ticking first and merging second is no way round."""
    chat, row = pair
    _edits(row, "Logs.tsx", BETTER)
    _edits(row, "New.tsx", PAGE)
    _reports(db, row)
    home = [str(project.resolve() / "src" / name) for name in ("Logs.tsx", "New.tsx")]
    assert screens.unseen(chat) == home
    assert [one.key for one in finishing.blocking(chat)] == ["screens"]
    _git(project, "merge", "-q", row["agent_branch"])
    assert screens.unseen(chat) == home

    handed = evidence.last(chat, "edit")
    assert handed is not None and handed["by"] == "ui" and handed["lines"] == 6
    _looks(chat, project / "src/Logs.tsx")
    _looks(chat, project / "src/New.tsx")
    assert screens.unseen(chat) == [] and finishing.blocking(chat) == []


def test_what_it_did_look_at_is_not_handed_up(db, pair):
    chat, row = pair
    _looks(row["id"], _edits(row, "Logs.tsx", BETTER))
    report = _reports(db, row)
    assert "never looked at" not in report and screens.unseen(chat) == []


def test_a_look_at_the_old_screen_before_merging_is_not_a_look_at_the_new_one(db, project, pair):
    chat, row = pair
    _edits(row, "Logs.tsx", BETTER)
    _reports(db, row)
    _looks(chat, project / "src/Logs.tsx")
    assert screens.unseen(chat), "his own copy still has the page as it was"
    _git(project, "merge", "-q", row["agent_branch"])
    assert screens.unseen(chat)
    _looks(chat, project / "src/Logs.tsx")
    assert screens.unseen(chat) == []


def test_names_that_do_not_say_which_copy_they_are_of_are_asked_about(db, pair):
    """`/src/Logs.tsx` is the same words from the agent's dev server and from the handler's own old
    page, so it cannot count for the agent's. He was told nothing then, and looked again and again."""
    chat, row = pair
    file = _edits(row, "Logs.tsx", BETTER)
    _reports(db, row)
    said = screens.looked(chat, "http://localhost:5173/", drawn_by=["/src/Logs.tsx", "/src/App.tsx"])
    assert "`files`" in said and "Logs.tsx" in said and screens.unseen(chat)
    assert screens.looked(chat, "http://localhost:5173/", drawn_by=["/src/App.tsx"]) == ""
    assert screens.looked(chat, "http://localhost:5173/", shows=["src/Logs.tsx"]) == ""
    assert screens.unseen(chat) == [], file


def test_looking_at_it_in_the_agents_own_folder_counts(db, pair):
    chat, row = pair
    file = _edits(row, "Logs.tsx", BETTER)
    _reports(db, row)
    _looks(chat, file)
    assert screens.unseen(chat) == []


def test_sent_back_to_look_the_agent_settles_it(db, pair):
    chat, row = pair
    file = _edits(row, "Logs.tsx", BETTER)
    _reports(db, row)
    _looks(row["id"], file)
    _reports(db, row)
    assert screens.unseen(chat) == []
    look = evidence.last(chat, "look")
    assert look is not None and look["by"] == "ui" and look["pictures"] == ["/shots/1.png"]


def test_a_second_report_does_not_bring_back_what_its_handler_looked_at(db, project, pair):
    chat, row = pair
    _edits(row, "Logs.tsx", BETTER)
    _reports(db, row)
    _git(project, "merge", "-q", row["agent_branch"])
    _looks(chat, project / "src/Logs.tsx")
    _reports(db, row)
    assert screens.unseen(chat) == []
    _edits(row, "Logs.tsx", PAGE.replace("Logs</main>", "All logs</main>"))
    _reports(db, row)
    assert len(screens.unseen(chat)) == 1, "but a later change is"


def test_work_that_was_thrown_away_is_nobodys_to_look_at(db, pair):
    chat, row = pair
    _edits(row, "Logs.tsx", BETTER)
    _edits(row, "New.tsx", PAGE)
    _reports(db, row)
    agents.close(chat, ["ui"], force=True)
    assert screens.unseen(chat) == []


def test_a_screen_put_back_as_it_was_is_not_a_changed_screen(db, pair):
    chat, row = pair
    _edits(row, "Logs.tsx", BETTER)
    _edits(row, "Logs.tsx", PAGE)
    _reports(db, row)
    assert screens.unseen(chat) == []


def test_an_agent_in_its_handlers_own_folder_hands_up_the_same_paths(db, project):
    chat = conversations.start(db, "build the screens")["id"]
    started = agents.start(chat, [{"name": "ui", "task": "t", "workspace": "shared"}])["agents"][0]
    file = project / "src" / "Logs.tsx"
    file.write_text(BETTER)
    evidence.note(started["id"], "edit", {"paths": [str(file)], "lines": 1})
    row = repo.conversations.get(db, started["id"])
    assert row is not None
    _reports(db, row)
    assert screens.unseen(chat) == [str(file)]

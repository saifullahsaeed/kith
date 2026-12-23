"""What an agent built and tested is in the record of the chat that deploys it.

2026-12-23: three agents wrote a day's work in worktrees of their own, their handler merged the
branches and put them live. The handler had edited next to nothing itself, so a check that asked
only about its own edits would have had nothing to say, which is the deploy it was written for.

So a report hands up both, in the order they happened: the files it changed, and the tests it ran
on them. Tests it ran in its copy count for its files. They do not count as the whole suite passing
on the merged work, because nothing has run that until somebody does.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import kith.config
from kith.domain import tests_run
from kith.infra.db import repositories as repo
from kith.infra.workspace import git, paths
from kith.kernel import session_context, turns
from kith.services import agents, conversations, evidence, tested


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
    """No pictures to ask about, deliveries that start no turn, and no runs left by another test."""
    monkeypatch.setattr(kith.config, "model_capabilities", lambda: {"images": False})
    monkeypatch.setattr(tested, "_following", [])
    monkeypatch.setattr(tests_run, "_NOT_THIS_PROJECT", ("/bin/",))

    def start(request: turns.Request) -> bool:
        took = agents.take(request.conversation_id)
        if took:
            turns.ended(request)
        return bool(took)

    turns.install(start)


@pytest.fixture
def shop(tmp_path: Path, monkeypatch) -> Path:
    here = tmp_path / "Kith" / "shop"
    for folder in ("server/app", "server/tests", "ui/src"):
        (here / folder).mkdir(parents=True)
    (here / "server/pytest.ini").write_text("[pytest]\n")
    (here / "ui/package.json").write_text('{"scripts": {"test": "vitest run"}}')
    (here / "server/app/total.py").write_text("one\n")
    (here / "ui/src/words.ts").write_text("one\n")
    (here / "deploy.sh").write_text("#!/bin/sh\necho live\n")
    _git(here, "init", "-q", "-b", "main")
    _git(here, "add", "-A")
    _git(here, "commit", "-q", "-m", "start")
    monkeypatch.setattr(git, "root", lambda: here.parent)
    monkeypatch.setattr(paths, "base_dir", lambda: here)
    monkeypatch.setattr(agents, "base_dir", lambda: here)
    return here


@pytest.fixture
def pair(db, shop) -> tuple[str, dict]:
    """A chat, and an agent of its own in a worktree."""
    chat = conversations.start(db, "build the totals")["id"]
    return chat, _agent(db, chat, "api")


def _agent(db: Path, chat: str, name: str) -> dict:
    made = agents.start(chat, [{"name": name, "task": "build it"}])["agents"][0]
    row = repo.conversations.get(db, made["id"])
    assert row is not None
    return row


def _writes(row: dict, name: str, text: str = "two\n") -> None:
    file = Path(row["agent_worktree"]) / name
    file.write_text(text)
    evidence.note(row["id"], "edit", {"paths": [str(file)], "lines": 1})


def _runs(row: dict, command: str, code: int = 0) -> None:
    with session_context.working_in(row["id"]):
        tested.begin(command, Path(row["agent_worktree"])).ended(code, "")


def _reports(db: Path, row: dict) -> None:
    conversations.record(db, row["id"], "assistant", "Built it.")
    agents.turn_ended(row["id"])


def _merges(shop: Path, row: dict) -> None:
    _git(shop, "merge", "-q", "--no-edit", row["agent_branch"])


def _deploys(chat: str, shop: Path) -> str:
    """Why it was not run, or "" when it went out."""
    with session_context.working_in(chat):
        begun = tested.begin("./deploy.sh", shop)
        if not begun.stop:
            begun.ended(0, "live")
        return begun.stop


def test_untested_work_of_an_agent_is_asked_about_before_it_goes_live(db, shop, pair):
    chat, row = pair
    _writes(row, "server/app/total.py")
    _reports(db, row)
    _merges(shop, row)
    said = _deploys(chat, shop)
    assert "server/app (1 file)" in said and "Nothing has been tested since" in said


def test_chosen_tests_of_an_agent_are_named_with_who_ran_them(db, shop, pair):
    chat, row = pair
    _writes(row, "server/app/total.py")
    _runs(row, "cd server && pytest tests/test_total.py")
    _reports(db, row)
    _merges(shop, row)
    said = _deploys(chat, shop)
    assert "chosen tests" in said and "by the agent api" in said


def test_tests_an_agent_ran_on_its_own_work_count_for_it(db, shop, pair):
    chat, row = pair
    _writes(row, "server/app/total.py")
    _runs(row, "cd server && pytest")
    _reports(db, row)
    _merges(shop, row)
    assert _deploys(chat, shop) == ""


def test_what_it_changed_after_its_tests_is_still_untested(db, shop, pair):
    """The order is kept on the way up: one file before the run, one after it."""
    chat, row = pair
    _writes(row, "server/app/total.py")
    _runs(row, "cd server && pytest")
    (Path(row["agent_worktree"]) / "server/app/late").mkdir()
    _writes(row, "server/app/late/tax.py")
    _reports(db, row)
    _merges(shop, row)
    said = _deploys(chat, shop)
    assert "server/app/late (1 file)" in said and "server/app (1 file)" not in said


def test_a_change_made_while_its_tests_ran_is_untested(db, shop, pair):
    chat, row = pair
    _writes(row, "server/app/total.py")
    with session_context.working_in(row["id"]):
        begun = tested.begin("cd server && pytest", Path(row["agent_worktree"]))
    _writes(row, "ui/src/words.ts")
    _writes(row, "server/app/total.py", "three\n")
    begun.ended(0, "")
    _reports(db, row)
    _merges(shop, row)
    assert "server/app (1 file)" in _deploys(chat, shop)


def test_sent_back_to_run_the_tests_it_settles_it(db, shop, pair):
    """The second report brings only the run, and the run is of what the first one brought."""
    chat, row = pair
    _writes(row, "server/app/total.py")
    _reports(db, row)
    _runs(row, "cd server && pytest")
    _reports(db, row)
    _merges(shop, row)
    assert _deploys(chat, shop) == ""
    assert len(evidence.all_of(chat, "built")) == 1 and len(evidence.all_of(chat, "tests")) == 1


def test_work_that_was_not_merged_is_not_going_out(db, shop, pair):
    chat, row = pair
    _writes(row, "server/app/total.py")
    _reports(db, row)
    assert _deploys(chat, shop) == ""


def test_a_file_it_put_back_as_it_was_is_no_change(db, shop, pair):
    chat, row = pair
    _writes(row, "server/app/total.py")
    _writes(row, "server/app/total.py", "one\n")
    _reports(db, row)
    assert evidence.all_of(chat, "built") == []


def test_the_whole_suite_is_asked_for_on_the_merged_work(db, shop, pair):
    """Two agents each passed everything in their own copy. Nothing has run the two together."""
    chat, row = pair
    other = _agent(db, chat, "tax")
    for one, name in ((row, "total.py"), (other, "tax.py")):
        _writes(one, f"server/app/{name}")
        _runs(one, "cd server && pytest")
        _reports(db, one)
        _merges(shop, one)
    assert _deploys(chat, shop) == ""
    after = tested.hold(chat)
    assert after is not None and "own copy" in after.said

    with session_context.working_in(chat):
        tested.begin("cd server && pytest", shop).ended(0, "")
    assert tested.hold(chat) is None


def test_an_agents_agent_is_known_to_the_chat_at_the_top(db, shop, pair):
    chat, row = pair
    with session_context.working_in(row["id"]):
        below = _agent(db, row["id"], "helper")
    _writes(below, "server/app/total.py")
    _reports(db, below)
    _git(Path(row["agent_worktree"]), "merge", "-q", "--no-edit", below["agent_branch"])
    _reports(db, row)
    _merges(shop, row)
    assert "server/app (1 file)" in _deploys(chat, shop)

"""The agent that checks the work is told by the harness to press every control and follow it through.

2026-12-22: new screens went live with controls that had nothing behind them. The one who writes a
checker's task is the one who built the work, so what is missing from the work is missing from the
task too. The part every check needs is added by the harness, from the list of what was promised.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from kith.infra.db import repositories as repo
from kith.kernel import session_context, turns
from kith.services import agents, conversations, task_list
from kith.tools import run_tool

PLAN = [
    {"title": "The settings page", "steps": [{"text": "Build it"}, {"text": "Save to the server"}]},
    {"title": "The audit page"},
]


@pytest.fixture
def db(never_the_real_database) -> Path:
    """The database every module here already points at, so the service and the test agree."""
    return never_the_real_database


@pytest.fixture
def no_turns(monkeypatch):
    """Agents are started and their mail kept, without a model behind them."""
    turns.install(lambda request: False)
    monkeypatch.setattr(turns, "submit", lambda request: "queued")


def _started(db: Path, folder: Path, step: str | None, *, without_folder_first: bool = False) -> str:
    """Start one agent from a chat with a finished list, and return the task it was given."""
    chat = conversations.start(db, "build the portal")["id"]
    task_list.apply(
        chat,
        {
            "tasks": PLAN,
            "check": "They can change a setting and it stays changed",
            "done": [{"id": "1.1", "proof": "opened it at 1280 and 390"}],
            "not_done": {"1.2": "the server has no route for it"},
            "needs_you": {"2": "Who may read the audit log?"},
        },
    )
    spec = {
        "name": f"eyes-{uuid.uuid4().hex[:4]}",
        "task": "Open the portal and try it.",
        "workspace": "read",
    }
    if step:
        spec["step"] = step
    with session_context.working_in(chat):
        if without_folder_first:
            refused = run_tool(
                "agents", {"action": "start", "new": [spec], "folder": str(folder / "nowhere")}, db
            )
            assert refused["result"]["ok"] is False
            spec_again: dict = {}
        else:
            spec_again = {"new": [spec]}
        answer = run_tool(
            "agents", {"action": "start", **spec_again, "folder": str(folder), "wait": False}, db
        )
    agent_id = answer["result"]["agents"][0]["id"]
    [mail] = repo.agent_mail.waiting(db, agent_id)
    return str(mail["body"])


def test_the_task_it_was_given_comes_first_and_the_rest_is_added(db, tmp_path, no_turns):
    task = _started(db, tmp_path, "3")
    assert task.startswith("Open the portal and try it.")

    added = task.lower()
    for asked in ("wide", "narrow", "every new or changed control", "nothing behind it", "did not check"):
        assert asked in added


def test_what_was_promised_is_listed_with_its_proof_and_what_was_not_done(db, tmp_path, no_turns):
    """It cannot see the list, and what is on it is what the result is held against."""
    task = _started(db, tmp_path, "3")
    assert "They can change a setting and it stays changed" in task
    assert "1.1 Build it" in task and "opened it at 1280 and 390" in task
    assert "1.2 Save to the server" in task and "the server has no route for it" in task
    assert "2. The audit page" in task and "Who may read the audit log?" in task


def test_a_control_that_would_destroy_something_live_is_traced_not_pressed(db, tmp_path, no_turns):
    task = _started(db, tmp_path, "3")
    assert "traced, not pressed" in task


@pytest.mark.parametrize("step", [None, "2", "9"])
def test_an_agent_on_any_other_step_gets_only_its_own_task(db, tmp_path, no_turns, step):
    assert _started(db, tmp_path, step) == "Open the portal and try it."


def test_a_start_that_was_kept_for_want_of_a_folder_is_told_once(db, tmp_path, no_turns):
    """The retry sends only the folder, and the tasks it kept are used again."""
    task = _started(db, tmp_path, "3", without_folder_first=True)
    assert task.count("nothing behind it") == 1


def test_a_list_with_no_check_adds_nothing(db):
    chat = f"test-{uuid.uuid4().hex[:8]}"
    task_list.apply(chat, {"tasks": PLAN})
    assert task_list.check_brief(chat, "1") == ""
    assert agents.is_agent(chat) is False

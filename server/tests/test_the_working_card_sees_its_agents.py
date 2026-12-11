"""The card under a chat shows its task list, and how each agent on it is doing.

It showed the one board task the chat was working, which had to be found by stamp: a task carried
the id of whichever session's turn set it working, so when that was an agent the conductor's card
went empty for exactly as long as its agents were busy. The board went on 2026-12-06. The card is
the conversation's own task list now (`GET /api/chat/<id>/working-on`), and a task or step handed to
an agent names it — so the agent is looked up by name among *this* conversation's agents, and its
live state comes with it.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from kith.infra.db import repositories as repo
from kith.services import task_list


@pytest.fixture
def made():
    """Conversation ids for one test, each unique, and their cached lists dropped afterwards."""
    ids: list[str] = []

    def one(label: str) -> str:
        ids.append(f"{label}-{uuid.uuid4().hex[:8]}")
        return ids[-1]

    yield one
    for conversation_id in ids:
        task_list.forget(conversation_id)


def _chat(db: Path, conversation_id: str, parent: str = "", name: str = "", state: str = "working") -> None:
    repo.conversations.create(db, conversation_id, conversation_id, f"s-{conversation_id}")
    if parent:
        repo.conversations.set_agent(
            db, conversation_id, parent_id=parent, agent_name=name, agent_state=state
        )


PLAN = [{"title": "Build the API", "steps": [{"text": "Write the routes", "agent": "api"}]}]


def _step_agent(conversation_id: str) -> dict | None:
    return task_list.for_screen(conversation_id)["tasks"][0]["steps"][0]["agent"]


def test_a_step_handed_to_a_working_agent_says_so(never_the_real_database: Path, made) -> None:
    db = never_the_real_database
    root, agent = made("root"), made("agent")
    _chat(db, root)
    _chat(db, agent, parent=root, name="api")
    task_list.apply(root, {"tasks": PLAN})

    assert _step_agent(root) == {"name": "api", "id": agent, "state": "working"}


def test_an_agent_that_reported_reads_as_reported(never_the_real_database: Path, made) -> None:
    db = never_the_real_database
    root, agent = made("root"), made("agent")
    _chat(db, root)
    _chat(db, agent, parent=root, name="api", state="done")
    task_list.apply(root, {"tasks": PLAN})

    assert (_step_agent(root) or {}).get("state") == "reported"


def test_a_closed_agent_is_still_found_and_says_closed(never_the_real_database: Path, made) -> None:
    """Closed is a record only — but the step it did is still on the list, and "not started"
    would be a lie about it."""
    db = never_the_real_database
    root, agent = made("root"), made("agent")
    _chat(db, root)
    _chat(db, agent, parent=root, name="api", state="closed")
    task_list.apply(root, {"tasks": PLAN})

    assert _step_agent(root) == {"name": "api", "id": agent, "state": "closed"}


def test_another_chats_agent_of_the_same_name_is_not_this_ones(never_the_real_database: Path, made) -> None:
    db = never_the_real_database
    root, other, theirs = made("root"), made("other"), made("theirs")
    _chat(db, root)
    _chat(db, other)
    _chat(db, theirs, parent=other, name="api")
    task_list.apply(root, {"tasks": PLAN})

    assert _step_agent(root) == {"name": "api", "id": None, "state": "not_started"}


def test_an_agent_on_the_whole_task_shows_on_the_task(never_the_real_database: Path, made) -> None:
    db = never_the_real_database
    root, agent = made("root"), made("agent")
    _chat(db, root)
    _chat(db, agent, parent=root, name="writer")
    task_list.apply(root, {"tasks": [{"title": "Write the docs", "agent": "writer"}]})

    task = task_list.for_screen(root)["tasks"][0]
    assert task["agent"] == {"name": "writer", "id": agent, "state": "working"}


@pytest.fixture
def client():
    from kith import settings
    from kith.api import auth
    from kith.app import create_app

    app = create_app()
    app.config["TESTING"] = True
    given = app.test_client()
    given.environ_base[f"HTTP_{auth.HEADER.upper().replace('-', '_')}"] = auth.token(settings.DATA_DIR)
    return given


class TestTheEndpoint:
    def test_it_serves_the_list_with_the_agents_state(self, client, never_the_real_database: Path, made):
        db = never_the_real_database
        root, agent = made("root"), made("agent")
        _chat(db, root)
        _chat(db, agent, parent=root, name="api")
        task_list.apply(root, {"tasks": PLAN})
        task_list.apply(root, {"start": ["1.1"]})

        body = client.get(f"/api/chat/{root}/working-on").get_json()

        assert set(body) == {"tasks"}
        [task] = body["tasks"]
        assert (task["id"], task["title"], task["status"]) == ("1", "Build the API", "doing")
        assert task["steps"][0]["status"] == "doing"
        assert task["steps"][0]["agent"] == {"name": "api", "id": agent, "state": "working"}

    def test_a_chat_with_no_list_gets_an_empty_one(self, client, made):
        assert client.get(f"/api/chat/{made('quiet')}/working-on").get_json() == {"tasks": []}

"""A conversation's task list: tasks with checklists, ticked by id, some handed to agents.

It replaced the project board on 2026-12-06. What these pin is what the board got wrong or could
not do: the list belongs to the conversation (an agent's included) and to nothing else, it lives
in the transcript so it survives a restart and a fold without a table of its own, a call either
applies whole or not at all, and a step handed to an agent says how that agent is doing.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from kith.kernel import session_context
from kith.services import conversations, task_list
from kith.tools import run_tool


def _chat() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


def _call(db: Path, conversation_id: str, **args) -> dict:
    """One `tasks` call, recorded the way a turn records it."""
    with session_context.working_in(conversation_id):
        answer = run_tool("tasks", args, db)
    conversations.record_event(conversation_id, "tool_call", {"id": "c0", "name": "tasks", "arguments": args})
    conversations.record_event(
        conversation_id, "tool_result", {"id": "c0", "name": "tasks", "result": answer}
    )
    return answer


PLAN = [
    {
        "title": "Seed script loads fixtures",
        "steps": [{"text": "Read the models"}, {"text": "Write the script"}],
    },
    {"title": "Tests pass", "steps": [{"text": "Run the suite", "agent": "checker"}]},
]


class TestTheList:
    def test_it_is_numbered_by_position_and_starts_untouched(self, db):
        chat = _chat()
        listed = _call(db, chat, tasks=PLAN)["result"]["tasks"]

        assert [t["id"] for t in listed] == ["1", "2"]
        assert [s["id"] for s in listed[0]["steps"]] == ["1.1", "1.2"]
        assert {t["status"] for t in listed} == {"todo"}
        assert listed[1]["steps"][0]["agent"] == "checker"

    def test_ticking_needs_no_resend_and_a_task_follows_its_steps(self, db):
        chat = _chat()
        _call(db, chat, tasks=PLAN)

        listed = _call(db, chat, done=["1.1"], start=["1.2"])["result"]["tasks"]
        assert [s["status"] for s in listed[0]["steps"]] == ["done", "doing"]
        assert listed[0]["status"] == "doing"

        listed = _call(db, chat, done=["1"])["result"]["tasks"]
        assert listed[0]["status"] == "done"
        assert listed[1]["status"] == "todo"

    def test_a_task_without_steps_is_ticked_directly(self, db):
        chat = _chat()
        _call(db, chat, tasks=[{"title": "Answer the question"}])
        assert _call(db, chat, done=["1"])["result"]["tasks"][0]["status"] == "done"

    def test_an_unknown_id_changes_nothing_and_names_the_real_ones(self, db):
        chat = _chat()
        _call(db, chat, tasks=PLAN)

        answer = _call(db, chat, done=["1.1", "9.9"])

        assert answer["ok"] is False
        assert "1.1" in answer["error"] and "2.1" in answer["error"]
        assert task_list.current(chat)[0]["steps"][0]["status"] == "todo", "half a call must not land"

    def test_an_agent_is_linked_later_and_unlinked_with_an_empty_name(self, db):
        chat = _chat()
        _call(db, chat, tasks=PLAN)

        assert (
            _call(db, chat, assign={"1.2": "writer"})["result"]["tasks"][0]["steps"][1]["agent"] == "writer"
        )
        assert _call(db, chat, assign={"1.2": ""})["result"]["tasks"][0]["steps"][1]["agent"] is None

    def test_lists_do_not_leak_between_conversations(self, db):
        one, two = _chat(), _chat()
        _call(db, one, tasks=PLAN)

        assert task_list.current(two) == []
        assert task_list.block(two) == ""


class TestItLivesInTheTranscript:
    def test_a_restart_reads_it_back_from_the_newest_successful_call(self, db):
        chat = _chat()
        _call(db, chat, tasks=PLAN)
        _call(db, chat, done=["1.1"])
        _call(db, chat, done=["nope"])  # a failed call is in the transcript too, and must not count

        task_list.forget(chat)  # what a restart does to the cache

        assert task_list.current(chat)[0]["steps"][0]["status"] == "done"

    def test_an_agent_linked_by_start_agents_is_read_back_from_its_result(self, db):
        """`start_agents(step=…)` hands the list back so the link is in the transcript too."""
        chat = _chat()
        _call(db, chat, tasks=PLAN)
        linked = task_list.apply(chat, {"assign": {"1.2": "writer"}})
        conversations.record_event(
            chat,
            "tool_result",
            {"id": "c1", "name": "start_agents", "result": {"ok": True, "result": {"tasks": linked}}},
        )

        task_list.forget(chat)

        assert task_list.current(chat)[0]["steps"][1]["agent"] == "writer"

    def test_the_present_block_carries_it_so_a_fold_cannot_lose_it(self, db):
        chat = _chat()
        _call(db, chat, tasks=PLAN)
        _call(db, chat, done=["1.1"])

        block = task_list.block(chat)

        assert block.startswith("[Your tasks")
        assert "[x] 1.1 Read the models" in block
        assert "2.1 Run the suite — agent checker" in block


class TestTheScreen:
    def test_an_agent_that_does_not_exist_yet_is_not_started(self, db):
        chat = _chat()
        _call(db, chat, tasks=PLAN)

        screen = task_list.for_screen(chat)

        assert screen["tasks"][1]["steps"][0]["agent"] == {
            "name": "checker",
            "id": None,
            "state": "not_started",
        }
        assert screen["tasks"][0]["steps"][0]["agent"] is None

    def test_an_empty_conversation_has_an_empty_list(self, db):
        assert task_list.for_screen(_chat()) == {"tasks": []}


@pytest.mark.parametrize(
    "bad", [{"tasks": [{"title": ""}]}, {"tasks": [{"title": "x", "steps": [{"text": ""}]}]}]
)
def test_a_blank_title_or_step_is_refused(db, bad):
    assert _call(db, _chat(), **bad)["ok"] is False

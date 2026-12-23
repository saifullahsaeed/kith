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


def _asks_for_a_check(answer: dict) -> bool:
    """Whether a result still asks for somebody else to look at the work."""
    note = answer.get("note", "")
    return "`check`" in note or "fresh agent" in note or "`assign`" in note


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


class TestTheFreshCheck:
    """`check` puts the look by somebody who did not build it on the list, where it has to be dealt with.

    Measured 2026-12-17 by replaying the end of three builds he did alone (`evals/agent_use`): told
    in prose to have the work tried before reporting, he did it 0 times in 15 — the same as before
    he was told. A step on a list he is already ticking is the form he follows.
    """

    @pytest.fixture
    def agent(self, monkeypatch):
        """One agent called `eyes`, in whatever state the test puts it."""
        from kith.services import agents

        state = {"now": None}
        monkeypatch.setattr(
            agents,
            "find_child",
            lambda _chat, name, closed=False: {"id": "a1"} if name == "eyes" and state["now"] else None,
        )
        monkeypatch.setattr(agents, "state_of", lambda _found: state["now"])
        monkeypatch.setattr(
            agents,
            "children",
            lambda _chat, closed=False: [{"id": "a1", "agent_name": "eyes"}] if state["now"] else [],
        )
        return state

    def _planned(self, db) -> str:
        chat = _chat()
        _call(db, chat, tasks=PLAN, check="It feels like a real pool and is fun to play")
        return chat

    def test_it_is_the_last_task_in_their_words(self, db):
        last = task_list.current(self._planned(db))[-1]
        assert last["id"] == "3" and last["check"] is True
        assert "fun to play" in last["title"] and last["status"] == "todo"

    def test_it_is_not_ticked_by_the_one_who_built_it(self, db, agent):
        chat = self._planned(db)
        answer = _call(db, chat, done=["1", "2", "3"])["result"]

        assert [t["status"] for t in answer["tasks"]] == ["done", "done", "todo"]
        assert "fresh agent" in answer["note"] and '"3"' in answer["note"]

    def test_finishing_everything_else_says_what_is_left(self, db):
        chat = self._planned(db)
        assert "note" not in _call(db, chat, done=["1"])["result"]
        assert "fresh agent" in _call(db, chat, done=["2"])["result"]["note"]

    def test_a_linked_agent_that_has_reported_lets_it_be_ticked(self, db, agent):
        chat = self._planned(db)
        _call(db, chat, done=["1", "2"], assign={"3": "eyes"})

        agent["now"] = "working"
        assert task_list.current(chat)[-1]["status"] == "todo"
        waiting = _call(db, chat, done=["3"])["result"]
        assert waiting["tasks"][-1]["status"] == "todo" and "eyes" in waiting["note"]

        agent["now"] = "stopped"  # it will not finish by itself, so somebody has to look
        assert "Start one fresh agent" in _call(db, chat, done=["3"])["result"]["note"]

        agent["now"] = "reported"
        ticked = _call(db, chat, done=["3"])["result"]
        assert ticked["tasks"][-1]["status"] == "done" and not _asks_for_a_check(ticked)

    def test_a_checker_started_without_its_step_is_linked_not_started_again(self, db, agent):
        chat = self._planned(db)
        agent["now"] = "reported"
        note = _call(db, chat, done=["1", "2", "3"])["result"]["note"]
        assert "eyes" in note and "`assign`" in note and "Start one fresh agent" not in note

        ticked = _call(db, chat, assign={"3": "eyes"}, done=["3"])["result"]
        assert ticked["tasks"][-1]["status"] == "done" and not _asks_for_a_check(ticked)

    def test_replanning_keeps_it_last_until_it_is_dropped_on_purpose(self, db):
        chat = self._planned(db)
        again = _call(db, chat, tasks=[{"title": "Only this"}])["result"]["tasks"]
        assert [t["id"] for t in again] == ["1", "2"] and again[1]["check"] is True

        dropped = _call(db, chat, check="")["result"]["tasks"]
        assert [t["title"] for t in dropped] == ["Only this"]

    def test_new_work_after_a_finished_check_does_not_inherit_it(self, db, agent):
        chat = self._planned(db)
        agent["now"] = "reported"
        _call(db, chat, done=["1", "2"], assign={"3": "eyes"})
        _call(db, chat, done=["3"])
        again = _call(db, chat, tasks=[{"title": "The next thing"}])["result"]["tasks"]
        assert [t["title"] for t in again] == ["The next thing"]

    def test_a_list_laid_out_without_one_is_asked_about_it_when_it_is_finished(self, db):
        """Nine of eleven plans in the replays named a checker as an ordinary task, or nobody."""
        chat = _chat()
        assert "note" not in _call(db, chat, tasks=PLAN)["result"]
        finished = _call(db, chat, done=["1", "2"])["result"]
        assert "set `check` now" in finished["note"]
        assert all("check" not in t for t in finished["tasks"])

    def test_a_look_he_planned_as_a_step_of_his_own_counts(self, db, agent):
        """The first real build under this wrote "Fresh-agent playtest" as a task, not a `check`."""
        agent["now"] = "reported"
        assert not _asks_for_a_check(_call(db, _chat(), tasks=PLAN, done=["1", "2"])["result"])

    def test_saying_there_is_nothing_to_check_is_the_end_of_it(self, db):
        assert not _asks_for_a_check(_call(db, _chat(), tasks=PLAN, done=["1", "2"], check="")["result"])

    def test_an_agent_is_not_asked_to_have_its_own_part_checked(self, db, monkeypatch):
        from kith.services import agents

        monkeypatch.setattr(agents, "row", lambda _id: {"parent_id": "chat"})
        assert not _asks_for_a_check(_call(db, _chat(), tasks=PLAN, done=["1", "2"])["result"])

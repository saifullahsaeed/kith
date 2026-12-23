"""A step can end as not done, or wait on the person, and neither is ever shown as done.

2026-12-22: a list was reported as done with a part missing. It had one way for a step to end, so
the part was ticked with the rest and the reason went nowhere. In the same job work stood still for
two hours, on a list that could not say which step was waiting on the person and which on nobody.

These pin the two other endings, that a tick can carry what shows it, that the last tick waits for
what the record says is unfinished, and that the call which finishes the list says how to report it.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from kith.domain.finishing import Hold
from kith.kernel import session_context
from kith.services import conversations, finishing, task_list
from kith.tools import run_tool

PLAN = [
    {"title": "The settings page", "steps": [{"text": "Build it"}, {"text": "Save to the server"}]},
    {"title": "The audit page"},
]


@pytest.fixture
def chat() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


@pytest.fixture
def raised(monkeypatch) -> list[Hold]:
    """What the checks hold the work on, set by the test rather than by any one check."""
    found: list[Hold] = []
    monkeypatch.setattr(finishing, "holds", lambda conversation_id: list(found))
    return found


def _call(db: Path, conversation_id: str, **args) -> dict:
    """One `tasks` call, recorded the way a turn records it."""
    with session_context.working_in(conversation_id):
        answer = run_tool("tasks", args, db)
    conversations.record_event(conversation_id, "tool_call", {"id": "c0", "name": "tasks", "arguments": args})
    conversations.record_event(
        conversation_id, "tool_result", {"id": "c0", "name": "tasks", "result": answer}
    )
    return answer


def _statuses(tasks: list[dict]) -> dict[str, str]:
    return {one["id"]: one["status"] for task in tasks for one in (task, *task["steps"])}


UNSEEN = Hold(key="screens", said="2 screens changed and never opened: a.tsx, b.tsx.", about="a", blocks=True)


class TestTheTwoOtherEndings:
    def test_a_step_ends_as_not_done_with_its_reason(self, db, chat):
        _call(db, chat, tasks=PLAN)
        listed = _call(db, chat, done=["1.1"], not_done={"1.2": "the server has no route for it"})
        tasks = listed["result"]["tasks"]

        assert tasks[0]["steps"][1]["status"] == "not_done"
        assert tasks[0]["steps"][1]["reason"] == "the server has no route for it"
        assert tasks[0]["status"] == "not_done", "a task with a part missing is not a finished one"

    def test_a_step_waits_on_the_person_with_its_question(self, db, chat):
        _call(db, chat, tasks=PLAN)
        tasks = _call(db, chat, needs_you={"2": "Who may read the audit log?"})["result"]["tasks"]

        assert tasks[1]["status"] == "needs_you"
        assert tasks[1]["question"] == "Who may read the audit log?"

    @pytest.mark.parametrize("word", ["not_done", "needs_you"])
    def test_neither_is_taken_without_its_words(self, db, chat, word):
        """An ending with no reason is the silence this exists to end."""
        _call(db, chat, tasks=PLAN)
        assert _call(db, chat, **{word: {"2": " "}})["ok"] is False
        assert task_list.current(chat)[1]["status"] == "todo"

    def test_ticking_the_task_does_not_tick_the_step_that_was_not_done(self, db, chat):
        _call(db, chat, tasks=PLAN)
        _call(db, chat, not_done={"1.2": "no route"})
        tasks = _call(db, chat, done=["1"])["result"]["tasks"]

        assert _statuses(tasks)["1.1"] == "done"
        assert _statuses(tasks)["1.2"] == "not_done"
        assert tasks[0]["status"] == "not_done"

    def test_on_a_task_with_steps_it_ends_the_ones_still_open(self, db, chat):
        _call(db, chat, tasks=PLAN, done=["1.1"])
        tasks = _call(db, chat, not_done={"1": "they dropped it"})["result"]["tasks"]

        assert _statuses(tasks)["1.1"] == "done" and _statuses(tasks)["1.2"] == "not_done"
        assert tasks[0]["reason"] == "they dropped it", "said once, on the item he named"

    def test_a_task_whose_steps_are_all_done_has_nothing_to_leave(self, db, chat):
        _call(db, chat, tasks=PLAN, done=["1"])
        answer = _call(db, chat, not_done={"1": "it looks wrong"})
        assert answer["ok"] is False and "1.2" in answer["error"]

    def test_starting_it_again_takes_the_old_words_off(self, db, chat):
        _call(db, chat, tasks=PLAN, needs_you={"2": "Who may read it?"})
        task = _call(db, chat, start=["2"])["result"]["tasks"][1]
        assert task["status"] == "doing" and not task.get("question")

    def test_a_step_waiting_on_them_comes_before_one_that_was_not_done(self, db, chat):
        _call(db, chat, tasks=PLAN)
        tasks = _call(db, chat, not_done={"1.1": "no time"}, needs_you={"1.2": "Which server?"})
        assert tasks["result"]["tasks"][0]["status"] == "needs_you"

    def test_they_survive_a_restart_and_a_fold(self, db, chat):
        _call(db, chat, tasks=PLAN)
        _call(db, chat, not_done={"1.2": "no route"}, needs_you={"2": "Who may read it?"})
        task_list.forget(chat)

        block = task_list.block(chat)
        assert "[x]" not in block
        assert "1.2 Save to the server" in block and "not done: no route" in block
        assert "waiting on your person: Who may read it?" in block


class TestWhatShowsIt:
    def test_a_tick_carries_its_proof(self, db, chat):
        _call(db, chat, tasks=PLAN)
        tasks = _call(db, chat, done=[{"id": "1.1", "proof": "opened it at 1280 and 390"}, "1.2"])
        steps = tasks["result"]["tasks"][0]["steps"]
        assert steps[0]["proof"] == "opened it at 1280 and 390"
        assert steps[1]["status"] == "done" and not steps[1].get("proof")

    @pytest.mark.parametrize("old", [["2"], "2", 2, [2.0], [{"id": "2"}], {"id": "2"}])
    def test_every_way_a_tick_was_written_still_works(self, db, chat, old):
        _call(db, chat, tasks=PLAN)
        assert _call(db, chat, done=old)["result"]["tasks"][1]["status"] == "done"

    def test_a_finished_list_with_nothing_to_show_says_so(self, db, chat):
        note = _call(db, chat, tasks=PLAN, done=[{"id": "1", "proof": "saved, and read it back"}, "2"])
        said = note["result"]["note"]
        assert "No proof on the list for 2:" in said

    def test_and_is_silent_when_each_has_it(self, db, chat):
        done = [{"id": "1.2", "proof": "saved, and read it back"}, "1.1", {"id": "2", "proof": "opened it"}]
        assert "No proof" not in _call(db, chat, tasks=PLAN, done=done)["result"]["note"]


class TestTheLastTick:
    def test_it_waits_for_what_the_record_says_is_unfinished(self, db, chat, raised):
        _call(db, chat, tasks=PLAN)
        raised.append(UNSEEN)
        answer = _call(db, chat, done=["1", "2"])["result"]

        assert _statuses(answer["tasks"]) == {"1": "done", "1.1": "done", "1.2": "done", "2": "todo"}
        assert UNSEEN.said in answer["note"] and '"2"' in answer["note"]
        assert "`not_done`" in answer["note"], "there is always a way out, and it is named"

    def test_a_tick_that_leaves_work_open_does_not_ask(self, db, chat, raised):
        _call(db, chat, tasks=PLAN)
        raised.append(UNSEEN)
        assert "note" not in _call(db, chat, done=["1"])["result"]

    def test_what_does_not_block_does_not_hold_it(self, db, chat, raised):
        raised.append(Hold(key="tested", said="the whole suite has not run", about="t"))
        answer = _call(db, chat, tasks=PLAN, done=["1", "2"])["result"]
        assert _statuses(answer["tasks"])["2"] == "done"

    def test_settling_it_lets_the_same_tick_through(self, db, chat, raised):
        raised.append(UNSEEN)
        _call(db, chat, tasks=PLAN, done=["1", "2"])
        raised.clear()
        assert _statuses(_call(db, chat, done=["2"])["result"]["tasks"])["2"] == "done"

    def test_saying_it_was_not_done_is_the_way_out(self, db, chat, raised):
        """A machine that cannot run the app must not be a list that can never end."""
        raised.append(UNSEEN)
        _call(db, chat, tasks=PLAN, done=["1", "2"])
        answer = _call(db, chat, not_done={"2": "no way to run the app here"})["result"]
        assert _statuses(answer["tasks"])["2"] == "not_done"
        assert UNSEEN.said not in answer["note"]

    def test_the_way_out_is_not_a_way_round(self, db, chat, raised):
        _call(db, chat, tasks=PLAN, done=["1"])
        raised.append(UNSEEN)
        _call(db, chat, not_done={"2": "no way to run it"})
        task = _call(db, chat, done=["2"])["result"]["tasks"][1]
        assert task["status"] == "not_done" and task["reason"] == "no way to run it"

    def test_a_part_not_done_does_not_let_the_rest_through(self, db, chat, raised):
        """The reason one part was dropped says nothing about the screens of the parts he ticks."""
        raised.append(UNSEEN)
        answer = _call(db, chat, tasks=PLAN, done=["1"], not_done={"2": "they dropped it"})["result"]
        assert _statuses(answer["tasks"]) == {"1": "doing", "1.1": "done", "1.2": "todo", "2": "not_done"}

    def test_the_open_check_is_not_what_it_waits_for(self, db, chat, raised):
        """The work is finished once everything but the look is, and that is when it is asked."""
        _call(db, chat, tasks=PLAN, check="It saves")
        raised.append(UNSEEN)
        answer = _call(db, chat, done=["1", "2"])["result"]
        assert _statuses(answer["tasks"])["2"] == "todo" and UNSEEN.said in answer["note"]

    def test_the_check_itself_can_end_as_not_done(self, db, chat, raised):
        _call(db, chat, tasks=PLAN, check="It saves", done=["1", "2"])
        answer = _call(db, chat, not_done={"3": "they said not to have it checked"})["result"]
        assert _statuses(answer["tasks"])["3"] == "not_done"
        assert "fresh agent" not in answer["note"] and "Not done: 3" in answer["note"]
        assert "this list says not done" not in answer["note"], "the work is done; nobody else looked"


class TestHowToReport:
    def test_the_call_that_finishes_it_says_how(self, db, chat):
        _call(db, chat, tasks=PLAN)
        assert "note" not in _call(db, chat, done=["1"])["result"]

        note = _call(db, chat, done=["2"], check="")["result"]["note"]
        assert "first word" in note
        order = [note.index(part) for part in ("not done and why", "waits on them", "open or try", "last")]
        assert order == sorted(order)
        assert "needs nothing from them, do now" in note

    def test_it_names_what_was_not_done_and_what_waits(self, db, chat):
        _call(db, chat, tasks=PLAN, done=["1.1"])
        answer = _call(db, chat, not_done={"1.2": "no route"}, needs_you={"2": "Who may read it?"})
        note = answer["result"]["note"]
        assert "Not done: 1.2." in note and "Waiting on them: 2." in note
        assert "this list says not done" in note

    def test_it_is_said_once(self, db, chat):
        _call(db, chat, tasks=PLAN, done=["1", "2"], check="")
        assert "note" not in _call(db, chat, assign={"2": "api"}, check="")["result"]

    def test_nothing_done_is_nothing_to_have_checked(self, db, chat):
        answer = _call(db, chat, tasks=PLAN, needs_you={"1": "Which server?", "2": "Who may read it?"})
        assert "`check`" not in answer["result"]["note"]

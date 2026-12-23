"""A turn does not end with steps left that need nothing from the person, or on an offer to do them.

2026-12-22: told to do whatever was not done yet, he did part of it and ended on "want me to do the
rest?". Nobody was there to say yes, and the work stood still for two hours. Nothing on the list was
waiting on the person.

These pin when the turn is sent back, and more of them pin when it is not: a check that speaks up at
the wrong moment is one that gets argued with.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from kith.domain import carrying_on
from kith.infra.db import repositories as repo
from kith.kernel import session_context
from kith.services import agents, conversations, evidence, finishing, open_steps, task_list

PLAN = [
    {"title": "The settings page", "steps": [{"text": "Build it"}, {"text": "Save to the server"}]},
    {"title": "The audit page"},
]


@pytest.fixture
def db(never_the_real_database) -> Path:
    """The database every module here already points at, so the service and the test agree."""
    return never_the_real_database


@pytest.fixture
def chat(db) -> str:
    return conversations.start(db, "build the portal")["id"]


def _says(chat: str, words: str, *, role: str = "user", sender: dict | None = None) -> None:
    """Somebody writes, and a turn opens on it."""
    entry = {"role": role, "content": words, **({"from": sender} if sender else {})}
    conversations.record_event(chat, "message", entry)
    conversations.record_event(chat, "turn", {"turn": uuid.uuid4().hex})


def _call(chat: str, **args) -> None:
    result = {"ok": True, "result": task_list.call(chat, args)}
    conversations.record_event(chat, "tool_call", {"id": "c0", "name": "tasks", "arguments": args})
    conversations.record_event(chat, "tool_result", {"id": "c0", "name": "tasks", "result": result})


def _ends_on(chat: str, answer: str):
    """What the check says to a turn about to end on this answer."""
    with session_context.a_turn():
        session_context.turn_notes()[finishing.ANSWER] = answer
        return open_steps.hold(chat)


def _agent(db: Path, chat: str, name: str, state: str) -> str:
    agent_id = f"{name}-{uuid.uuid4().hex[:8]}"
    repo.conversations.create(db, agent_id, agent_id, f"s-{agent_id}")
    repo.conversations.set_agent(db, agent_id, parent_id=chat, agent_name=name, agent_state=state)
    return agent_id


class TestStepsLeftOnTheList:
    def test_a_turn_that_worked_and_left_steps_is_told_which(self, chat):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, done=["1.1"])
        hold = _ends_on(chat, "The page is built.")

        assert hold is not None and hold.key == "open_steps" and not hold.blocks
        assert "1.2 Save to the server" in hold.said and "2 The audit page" in hold.said
        assert "1.1" not in hold.said
        assert "`needs_you`" in hold.said and "`not_done`" in hold.said
        assert "their approval" in hold.said, "a step may be a deploy, and this is not a yes to one"

    def test_changing_files_is_work_too(self, chat):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN)
        evidence.note(chat, "edit", {"paths": ["/p/a.tsx"], "lines": 3})
        assert _ends_on(chat, "Some of it is in.") is not None

    def test_a_side_question_is_answered_and_that_is_all(self, chat):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, done=["1.1"])
        _says(chat, "what port is it on?")
        conversations.record_event(chat, "tool_call", {"id": "c0", "name": "shell", "arguments": {}})
        conversations.record_event(
            chat, "tool_result", {"id": "c0", "name": "shell", "result": {"ok": True, "result": "5173"}}
        )
        assert _ends_on(chat, "5173.") is None

    def test_what_an_earlier_turn_changed_is_not_this_one_working(self, chat):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN)
        evidence.note(chat, "edit", {"paths": ["/p/a.tsx"], "lines": 3})
        _says(chat, "what port is it on?")
        assert _ends_on(chat, "5173.") is None

    def test_a_plan_they_asked_for_is_not_work_left_undone(self, chat):
        _says(chat, "lay out how you would do it")
        _call(chat, tasks=PLAN)
        assert _ends_on(chat, "This is how I would do it.") is None

    @pytest.mark.parametrize(
        "ending",
        [{"done": ["1.2", "2"]}, {"not_done": {"1": "no", "2": "no"}}, {"needs_you": {"1": "?", "2": "?"}}],
    )
    def test_a_step_that_ended_any_way_is_not_left(self, chat, ending):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, done=["1.1"], check="")
        _call(chat, **ending)
        assert _ends_on(chat, "Done.") is None

    def test_the_look_by_a_fresh_agent_counts_once_there_is_something_to_look_at(self, chat):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, check="It saves", needs_you={"1": "Which?", "2": "Who?"})
        assert _ends_on(chat, "Two questions.") is None

        _call(chat, done=["2"])
        hold = _ends_on(chat, "Done.")
        assert hold is not None and "It saves" in hold.said

    @pytest.mark.parametrize("state", ["working", "waiting"])
    def test_it_is_quiet_while_an_agent_is_still_on_it(self, db, chat, state):
        """What is left may be waiting for that agent, and its report starts the next turn."""
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, done=["1.1"], assign={"1.2": "api"})
        _agent(db, chat, "api", state)
        assert _ends_on(chat, "api is on the rest.") is None

    def test_but_not_once_that_agent_has_reported(self, db, chat):
        _agent(db, chat, "api", "done")
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, done=["1.1"], assign={"1.2": "api"})
        assert _ends_on(chat, "api has reported.") is not None

    def test_a_turn_an_agents_report_opened_is_about_the_work(self, db, chat):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, done=["1.1"])
        _says(chat, "[Report…] Done.", role="system", sender={"id": "a", "name": "api", "kind": "report"})
        assert _ends_on(chat, "api has finished.") is not None

    def test_it_changes_only_when_the_open_steps_do(self, chat):
        _says(chat, "build the portal")
        _call(chat, tasks=PLAN, done=["1.1"])
        first = _ends_on(chat, "One.")
        _call(chat, start=["1.2"])
        again = _ends_on(chat, "Two.")
        _call(chat, done=["1.2"])
        fewer = _ends_on(chat, "Three.")
        assert first and again and fewer
        assert first.about == again.about != fewer.about

    def test_the_same_ids_on_another_list_are_other_steps(self, chat):
        """Ids are positions, so "1" on tomorrow's list is not the step it was told about today."""
        _says(chat, "build the portal")
        _call(chat, tasks=[{"title": "One thing"}, {"title": "Another"}], done=["1"])
        first = _ends_on(chat, "One.")
        _call(chat, tasks=[{"title": "New work"}, {"title": "More of it"}], done=["1"])
        second = _ends_on(chat, "Two.")
        assert first and second and first.about != second.about

    def test_an_agents_handler_hears_what_it_left_open(self, db, chat):
        agent = _agent(db, chat, "api", "working")
        _says(agent, "[Your task] build it", sender={"id": chat, "name": "conductor", "kind": "task"})
        _call(agent, tasks=PLAN, done=["1.1"])
        [line] = finishing.for_report(agent)
        assert "1.2 Save to the server" in line


class TestAnOfferToDoWhatTheySaidToDo:
    def test_an_offer_after_a_go_ahead_is_sent_back(self, chat):
        _says(chat, "do whatever is not done yet, don't stop")
        hold = _ends_on(chat, "The settings page is in.\n\nWant me to do the audit page next?")
        assert hold is not None and not hold.blocks
        assert (
            "do whatever is not done yet" in hold.said and "Want me to do the audit page next?" in hold.said
        )

    def test_without_a_go_ahead_an_offer_is_only_polite(self, chat):
        _says(chat, "add a settings page")
        assert _ends_on(chat, "It is in.\n\nWant me to do the audit page next?") is None

    def test_without_an_offer_there_is_nothing_to_say(self, chat):
        _says(chat, "do all of them")
        assert _ends_on(chat, "All nine are in, and each one saves.") is None

    def test_it_is_their_latest_words_that_count(self, chat):
        _says(chat, "do all of them")
        _says(chat, "actually leave the audit page for tomorrow")
        assert _ends_on(chat, "Left it.\n\nWant me to do the audit page now?") is None

    def test_an_agents_words_and_the_harness_are_not_theirs(self, chat):
        _says(chat, "do all of them")
        _says(chat, "[Report…] stop here", role="system", sender={"id": "a", "name": "api", "kind": "report"})
        assert _ends_on(chat, "api is done. Want me to do the audit page next?") is not None

        _says(chat, "one page, please")
        _says(chat, "do all of them", role="system")
        assert _ends_on(chat, "Done. Want me to do the audit page next?") is None

    def test_in_an_agent_its_handler_is_not_the_person(self, db, chat):
        agent = _agent(db, chat, "api", "working")
        _says(agent, "do all of them", sender={"id": chat, "name": "conductor", "kind": "message"})
        assert _ends_on(agent, "Done. Want me to do the audit page next?") is None

        words, extra = agents.from_person(agent, "do all of them")
        assert extra is not None
        _says(agent, words, sender=extra["from"])
        assert _ends_on(agent, "Done. Want me to do the audit page next?") is not None

    def test_an_answer_they_picked_is_their_latest_instruction(self, chat):
        _says(chat, "add the pages")
        asked = {
            "ok": True,
            "result": {"ok": True, "answered": True, "answers": [{"chosen": ["All of them"]}]},
        }
        conversations.record_event(chat, "tool_result", {"id": "c1", "name": "ask", "result": asked})
        assert _ends_on(chat, "One is in. Want me to do the next one?") is not None

    def test_it_is_said_once(self, chat):
        _says(chat, "do all of them")
        with session_context.a_turn():
            assert "already" in finishing.before_ending(chat, "One is in. Want me to do the next one?")
            assert finishing.before_ending(chat, "Two are in. Want me to do the next one?") == ""

    def test_but_again_when_they_say_it_again(self, chat):
        """With no list there are no steps to tell one time from the next, and it was said once in a
        conversation and never again, however often they repeated themselves."""
        for _ in range(2):
            _says(chat, "do all of them")
            with session_context.a_turn():
                assert "already" in finishing.before_ending(chat, "One is in. Want me to do the next one?")


def test_a_real_turn_goes_on_from_its_own_offer(db, chat, monkeypatch):
    """Through the turn itself: what it did is read from the transcript while it is still running."""
    from kith.api.routes import chat as route
    from kith.config import default_config
    from kith.services import agent_loop

    def tasks(**args) -> dict:
        return {"function": {"name": "tasks", "arguments": args}}

    rounds = [
        ("", [tasks(tasks=PLAN, done=["1.1"])]),
        ("The page is built.\n\nWant me to do the rest?", []),
        ("", [tasks(done=["1", "2"], check="")]),
        ("Done: all of it is in.", []),
    ]
    sent: list[list[dict]] = []

    def model(convo, config, host, tools=None, tool_choice="auto", routing=None):
        content, calls = rounds[len(sent)]
        sent.append([dict(one) for one in convo])
        if content:
            yield {"type": "delta", "role": "text", "text": content}
        yield {"type": "turn", "content": content, "tool_calls": calls, "stats": {"responseTokens": 5}}

    monkeypatch.setattr(agent_loop, "_stream_once", model)
    _says(chat, "do all of them")
    asked = [{"role": "user", "content": "do all of them"}]
    with session_context.working_in(chat), session_context.a_turn():
        list(route._turn(route._Recorder(chat), asked, default_config(), chat))

    assert len(sent) == 4, "sent back once, and then let go"
    told = sent[2][-1]["content"]
    assert "1.2 Save to the server; 2 The audit page" in told and "Want me to do the rest?" in told
    assert conversations.full_messages(chat)[-1]["content"] == "Done: all of it is in."


@pytest.mark.parametrize(
    "words",
    [
        "all of them",
        "Yes, all of them please.",
        "do all of them",
        "Do them all",
        "ok do it all, don't stop",
        "do whatever is not done yet",
        "whatever is not done, do that",
        "finish what's left",
        "finish everything",
        "don’t stop until it is all in",
        "do not stop.",
        "carry on",
        "keep going",
        "continue",
        "go ahead with everything",
        "build it end to end",
        "I like it. Implement all nine. Then tell me.",
        "don't stop until I say so",
        "do all please",
        "yes do all of that",
        "do all of them, stop asking me",
        "do all of them. Tell me when every page is in",
        "finish everything before you report",
        "do the rest of it",
    ],
)
def test_words_that_are_a_go_ahead_for_everything(words):
    assert carrying_on.go_ahead(words)


@pytest.mark.parametrize(
    "words",
    [
        "",
        "add a settings page",
        "did you do all of them?",
        "why didn't you do all of them",
        "you did not do everything",
        "don't do all of them",
        "all of them look wrong",
        "make all buttons blue",
        "do all the tests pass",
        "what is left",
        "do you know what is left",
        "don't stop the server",
        "write end-to-end tests",
        "test it end to end",
        "do all of them but ask me before each one",
        "do everything except the billing page",
        "do the first one, then stop",
        "carry on with the header",
        "do everything you can to keep the old colours",
        "wait for me before you do the rest",
        "> do all of them\n\nis this what you meant",
        "add everything to the readme",
        "I will do the rest myself",
        "fix it all the way to the left",
        "you should have done all of them",
    ],
)
def test_words_that_are_not(words):
    assert not carrying_on.go_ahead(words)


@pytest.mark.parametrize(
    "answer",
    [
        "Three are in.\n\nWant me to do the other two?",
        "Three are in. If you want, I can do the rest.",
        "Say the word and I'll start on the audit page.",
        "Three are built and pushed.\n\nWould you like me to build the other two?",
        "Next I can wire the filters.",
        "Shall I carry on with the other two?",
        "Done: three pages.\n\nStill to do, and it needs nothing from you:\n- the audit page\n- the filters",
        "Let me know if you'd like me to do the rest.",
        "The Send button works now.\n\nWant me to build the audit page?",
        "Say so and I'll do the other two.",
    ],
)
def test_answers_that_end_on_an_offer(answer):
    assert carrying_on.offer(answer)


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "All five are in, and each one saves.",
        "Want me to deploy it?",
        "It is ready.\n\nWant me to push it?",
        "Left: deleting the old table.\n\nWant me to do that?",
        "Shall I send it to them?",
        "If you want, I can buy the bigger plan.",
        "Say the word and it goes live.",
        "Want me to use the blue one or the green one?",
        "If you want to try it, open the settings page.",
        "It is in.\n\nLet me know if you want me to change anything.",
        "Done. If you want, I can explain how it works.",
        "It costs $4 a run. Want me to run it?",
        "Want me to run it on production?",
        "Want me to destroy the old stack?",
        "Want me to purge the cache?",
        "Want me to tear down the old servers?",
        "Want me to truncate the table?",
        "Shall I kill the old workers?",
        "Want me to uninstall it?",
        "Want me to roll back the last one?",
        "Want me to run the migration?",
        "Want me to migrate the accounts?",
        "Want me to clear out the bucket?",
        "Want me to force it through?",
        "Everything is in. Nothing is left, and it needs nothing from you.",
        "I asked “want me to go on?” earlier.\n\nThat is settled.\n\nAll five are in.\n\nEach one saves.",
        "The test for the text `want me to` passes.",
    ],
)
def test_answers_that_do_not(answer):
    assert not carrying_on.offer(answer)

"""A turn whose own record says something is missing is told so before it ends, once.

2026-12-22: three agents made 41 edits to screen files, opened none of them, and ended their turns.
Each had read the rule that a screen is looked at first. So the question is asked of the record of
what was done, at the moment the turn would end, instead of being left to a rule.

These pin the shared part: the record keeps events in order, the question is asked in one place, a
thing is said once, and a turn that was sent back is replayed the way it was sent.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from kith import tools
from kith.config import default_config
from kith.domain import screen_files
from kith.domain.finishing import Hold
from kith.kernel import session_context
from kith.services import agent_loop, conversations, evidence, finishing
from kith.tools import run_tool


@pytest.fixture
def chat() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


@pytest.fixture
def raised(monkeypatch) -> list[Hold]:
    """The holds the checks raise, set by the test rather than by any one check."""
    found: list[Hold] = []
    monkeypatch.setattr(finishing, "holds", lambda conversation_id: list(found))
    return found


UNSEEN = Hold(key="screens", said="2 screens changed and never opened: a.tsx, b.tsx.", about="a,b")


class TestTheRecord:
    def test_events_come_back_in_the_order_they_happened(self, db, chat):
        evidence.note(chat, "edit", {"paths": ["/p/a.tsx"]})
        evidence.note(chat, "look", {"url": "http://localhost:5173/"})
        evidence.note(chat, "edit", {"paths": ["/p/b.tsx"]})

        assert [one["kind"] for one in evidence.all_of(chat)] == ["edit", "look", "edit"]
        look = evidence.last(chat, "look")
        assert look is not None and look["url"] == "http://localhost:5173/"
        after = evidence.all_of(chat, "edit", after=look["id"])
        assert [one["paths"] for one in after] == [["/p/b.tsx"]]

    def test_one_conversation_does_not_see_another(self, db, chat):
        evidence.note(chat, "edit", {"paths": ["/p/a.tsx"]})
        assert evidence.all_of("someone-else") == []

    def test_work_that_belongs_to_nobody_is_not_kept(self, db):
        evidence.note("", "edit", {"paths": ["/p/a.tsx"]})
        assert evidence.all_of("") == []

    def test_a_write_is_an_edit_and_a_read_is_not(self, db, chat):
        with session_context.working_in(chat):
            assert run_tool("write_file", {"path": "page.tsx", "content": "<p/>\n"}, db)["ok"]
            assert run_tool("read_file", {"paths": ["page.tsx"]}, db)["ok"]

        edits = evidence.all_of(chat, "edit")
        assert [(Path(one["paths"][0]).name, one["lines"]) for one in edits] == [("page.tsx", 1)]

    def test_an_edit_that_failed_changed_nothing(self, db, chat):
        with session_context.working_in(chat):
            run_tool("write_file", {"path": "page.tsx", "content": "<p/>\n"}, db)
            wrong = {"edits": [{"path": "page.tsx", "old": "not in there", "new": "x"}]}
            run_tool("edit_files", wrong, db)
        assert len(evidence.all_of(chat, "edit")) == 1, "the write, and not the edit that missed"

    def test_it_goes_when_the_conversation_does(self, db):
        made = conversations.start(evidence.AGENT_DB_PATH, "hello")
        evidence.note(str(made["id"]), "edit", {"paths": ["/p/a.tsx"]})
        conversations.delete(evidence.AGENT_DB_PATH, str(made["id"]))
        assert evidence.all_of(str(made["id"])) == []


class TestWhatDrawsAScreen:
    @pytest.mark.parametrize(
        "path", ["admin/src/systems/LogsPage.tsx", "src/app/theme.css", "index.html", "ui/Card.vue"]
    )
    def test_a_file_that_draws(self, path):
        assert screen_files.is_screen(path)

    @pytest.mark.parametrize(
        "path",
        [
            "src/words.ts",
            "src/__tests__/LogsPage.tsx",
            "src/LogsPage.test.tsx",
            "src/Card.stories.tsx",
            "dist/index.html",
            "node_modules/x/index.css",
            "backend/models.py",
        ],
    )
    def test_a_file_that_does_not(self, path):
        assert not screen_files.is_screen(path)

    def test_a_stylesheet_and_an_artboard_are_told_apart(self):
        assert screen_files.is_style("src/theme.css") and not screen_files.is_style("src/Page.tsx")
        assert screen_files.is_artboard("Kith/canvases/sign-in/sign-in.dc.html")
        assert not screen_files.is_artboard("public/index.html")


class TestAsking:
    def test_every_named_check_exists_and_a_quiet_one_says_nothing(self, db, chat):
        assert finishing.holds(chat) == []
        assert finishing.before_ending(chat) == ""

    def test_a_check_that_breaks_does_not_stop_a_turn_from_ending(self, db, chat, monkeypatch):
        from kith.services import screens

        def broken(conversation_id):
            raise RuntimeError("a bug in the check")

        monkeypatch.setattr(screens, "hold", broken)
        assert finishing.before_ending(chat) == ""

    def test_the_same_thing_is_said_once(self, db, chat, raised):
        raised.append(UNSEEN)
        with session_context.a_turn():
            assert UNSEEN.said in finishing.before_ending(chat)
            assert finishing.before_ending(chat) == ""
        with session_context.a_turn():
            assert finishing.before_ending(chat) == "", "nor in the next turn"

    def test_but_a_new_fact_is_said(self, db, chat, raised):
        raised.append(UNSEEN)
        with session_context.a_turn():
            finishing.before_ending(chat)
            raised[:] = [Hold(key="screens", said="c.tsx was never opened.", about="c")]
            assert "c.tsx" in finishing.before_ending(chat)

    def test_a_turn_is_sent_back_only_so_often(self, db, chat, raised):
        with session_context.a_turn():
            for at in range(finishing.MOST_PER_TURN):
                raised[:] = [Hold(key="steps", said=f"step {at}", about=str(at))]
                assert finishing.before_ending(chat)
            raised[:] = [Hold(key="steps", said="one more", about="more")]
            assert finishing.before_ending(chat) == ""

    def test_a_tick_waits_only_for_what_blocks(self, db, chat, raised):
        raised += [UNSEEN, Hold(key="tested", said="tests", about="t", blocks=True)]
        assert [one.key for one in finishing.blocking(chat)] == ["tested"]

    def test_a_report_carries_only_what_the_handler_needs(self, db, chat, raised):
        raised += [UNSEEN, Hold(key="screens", said="…", about="x", report="Never opened: a.tsx.")]
        assert finishing.for_report(chat) == ["Never opened: a.tsx."]


def _turn(monkeypatch, db: Path, replies: list[str], finish) -> tuple[list[dict], list[list[dict]]]:
    sent: list[list[dict]] = []

    def fake(convo, config, host, tools=None, tool_choice="auto", routing=None):
        sent.append([dict(one) for one in convo])
        text = replies[min(len(sent) - 1, len(replies) - 1)]
        yield {"type": "turn", "content": text, "tool_calls": [], "stats": {"responseTokens": 5}}

    monkeypatch.setattr(agent_loop, "_stream_once", fake)
    asked = {"role": "user", "content": "build it"}
    host = tools.host(db, language_server=False)
    events = list(
        agent_loop.stream_agent([asked], default_config(), "host", db, host, max_rounds=6, finish=finish)
    )
    return events, sent


class TestTheTurn:
    def test_it_goes_on_from_its_own_answer(self, db, monkeypatch):
        due = ["[Not finished yet] a.tsx was never opened.", ""]
        events, sent = _turn(
            monkeypatch, db, ["Done.", "Opened it, and fixed it."], lambda answer: due.pop(0)
        )

        assert len(sent) == 2
        assert sent[1][-2] == {"role": "assistant", "content": "Done."}
        assert sent[1][-1]["role"] == "system" and "a.tsx" in sent[1][-1]["content"]
        assert [one.get("held") for one in events if one["type"] == "directive"] == [True]

    def test_with_nothing_unfinished_it_ends_as_it_always_did(self, db, monkeypatch):
        events, sent = _turn(monkeypatch, db, ["Done."], lambda answer: "")
        assert len(sent) == 1
        assert not [one for one in events if one["type"] == "directive"]

    def test_the_next_turn_replays_what_this_one_sent(self, db, chat):
        """The answer it was sent back from is not in any tool call, so nothing else carries it."""
        conversations.record_event(chat, "message", {"role": "user", "content": "build it"})
        conversations.record_event(chat, "said", {"text": "Done."})
        conversations.record_event(chat, "stats", {"stats": {}})
        conversations.record_event(chat, "directive", {"text": "a.tsx was never opened.", "held": True})
        conversations.record_event(chat, "said", {"text": "Opened it, and fixed it."})
        conversations.record_event(chat, "stats", {"stats": {}})
        conversations.record_event(
            chat, "message", {"role": "assistant", "content": "Done.\n\nOpened it, and fixed it."}
        )

        replayed = [(one["role"], one["content"]) for one in conversations.full_messages(chat)]
        assert replayed == [
            ("user", "build it"),
            ("assistant", "Done."),
            ("system", "a.tsx was never opened."),
            ("assistant", "Opened it, and fixed it."),
        ]

    def test_an_ordinary_directive_is_still_not_replayed(self, db, chat):
        conversations.record_event(chat, "message", {"role": "user", "content": "build it"})
        conversations.record_event(chat, "directive", {"text": "that round came back empty"})
        assert [one["role"] for one in conversations.full_messages(chat)] == ["user"]

"""A fold made while a turn runs covers the whole conversation, keeps what was said, and lasts.

On 2026-12-17 a person asked "what are our dependencies", and a minute later, while that turn was
running, "put 10 agents on it make sure we have a very good base engine". Ten agents ran. Then the
turn folded: the message it had opened with was kept word for word, the one sent after it became
part of a summary, and the turn finished by answering the question about dependencies.

The same chat folded nineteen times in a day because each in-turn fold left the older conversation
alone and was thrown away at the end. Both are held here with a real loop, a real transcript and a
scripted model.
"""

from __future__ import annotations

import json
from dataclasses import replace
from itertools import pairwise

import pytest

from kith.api.routes import chat
from kith.config import default_config
from kith.domain.tooling import ToolHost
from kith.llm import budget
from kith.llm.openai_compat import _to_openai
from kith.services import agent_loop, agents, brief, conversations, history, steering, touched, tuning
from kith.services.turn import prompt as turn_prompt

_SCHEMA = [{"type": "function", "function": {"name": "look", "description": "Look.", "parameters": {}}}]
ASKED = "put 10 agents on it, make sure we have a very good base engine"


def _brief(said: str) -> str:
    return "\n\n".join(f"## {section}\n{said}" for section in brief.SECTIONS)


class Chat:
    """One conversation, driven turn by turn, remembering every request exactly as it went out."""

    def __init__(self, db, monkeypatch):
        self.db, self.patch = db, monkeypatch
        self.id = conversations.start(db, "a chat")["id"]
        self.rounds: list[list[dict]] = []
        self.folds: list[list[dict]] = []
        self.config = replace(default_config(), system="You are Kith.", context_window=1_000_000)

    def turn(
        self,
        said: str,
        looks: int,
        answer: str,
        size: int = 6_000,
        during=None,
        role="user",
        at_once: int = 1,
        shown=None,
    ):
        conversations.record(self.db, self.id, role, said)
        messages = turn_prompt._build_messages(
            conversations.full_messages(self.id), self.config, self.id, schemas=_SCHEMA
        )
        chat._record_present(self.id, messages)
        done = [0]

        def model(convo, config, host, tools=None, tool_choice="auto", routing=None):
            request = json.loads(json.dumps(_to_openai(convo)))
            stats: dict = {"finishReason": "stop"}
            if str(request[-1]["content"]).startswith("Stop here."):
                self.folds.append(request)
                stats |= {"promptTokens": 20_000, "responseTokens": 500}
                text, calls = _brief(f"notes {len(self.folds)}"), []
            else:
                self.rounds.append(request)
                done[0] += 1
                last = done[0] > looks
                calls = [
                    {"id": f"c{n}", "function": {"name": "look", "arguments": json.dumps({"n": n})}}
                    for n in range(done[0] * 10, done[0] * 10 + at_once)
                    if not last
                ]
                text = answer if last else "Looking." if at_once > 1 else ""
            if text:
                yield {"type": "delta", "role": "text", "text": text}
            yield {"type": "turn", "content": text, "tool_calls": calls, "stats": stats}

        def look(name, args, allow=None):
            if during:
                during(args["n"] // 10)
            page = shown(args["n"] // 10) if shown else args["n"]
            return {"ok": True, "result": f"{said[:12]} {page} " + "x" * size}

        self.patch.setattr(agent_loop, "_stream_once", model)
        recorder = chat._Recorder(self.id)
        for event in agent_loop._run_turn(
            messages,
            self.config,
            "host",
            self.db,
            ToolHost(schemas=lambda **_k: _SCHEMA, run=look),
            conversation_id=self.id,
            steer=lambda: chat._deliver_steer(self.id),
        ):
            recorder.saw(event)
        recorder.finish()


@pytest.fixture
def talk(db, monkeypatch):
    for module in (turn_prompt, chat, agents):
        monkeypatch.setattr(module, "AGENT_DB_PATH", db)
    monkeypatch.setattr(budget, "_FIRST_ROUND", {})  # no ratio learned by another test
    tuning.apply({"fold_at_tokens": 20_000})
    made = Chat(db, monkeypatch)
    yield made
    steering.forget_everything()


def _text(request: list[dict]) -> str:
    return "\n".join(str(m.get("content") or "") for m in request)


def _says(request: list[dict], words: str) -> list[dict]:
    return [m for m in request if m["role"] == "user" and words in str(m["content"])]


class TestWhatIsSaidWhileATurnRuns:
    def test_it_is_still_there_word_for_word_after_the_turn_folds(self, talk):
        talk.turn(
            "what are our dependencies",
            looks=30,
            answer="done",
            during=lambda n: steering.steer(talk.id, ASKED) if n == 2 else None,
        )
        assert talk.folds, "the turn folded"
        last = talk.rounds[-1]
        assert _says(last, ASKED), "what they said mid-turn"
        assert _says(last, "what are our dependencies"), "and what the turn opened with"
        asked = [i for i, m in enumerate(last) if m["role"] == "user"]
        assert asked == sorted(asked) and _says(last, ASKED)[0] is last[asked[-1]], "theirs comes last"

    def test_it_survives_every_later_fold_too(self, talk):
        talk.turn("first", 90, "ok", during=lambda n: steering.steer(talk.id, ASKED) if n == 2 else None)
        assert len(talk.folds) >= 3
        assert len(_says(talk.rounds[-1], ASKED)) == 1

    def test_an_agents_report_beside_it_is_not_kept_as_theirs(self, talk):
        from kith.infra.db import repositories as repo

        def during(n):
            if n == 2:
                steering.steer(talk.id, ASKED)
                repo.agent_mail.post(talk.db, talk.id, "", "report", "api: done " + "r" * 500)

        talk.turn("first", 30, "ok", during=during)
        assert _says(talk.rounds[-1], ASKED)
        assert "api: done" not in _text(talk.rounds[-1])

    def test_a_turn_a_wake_opened_keeps_what_woke_it(self, talk):
        talk.turn("One of your reminders just fired. - check the build", 30, "ok", role="system")
        assert talk.folds
        assert _says(talk.rounds[-1], "check the build")


class TestTheWholeConversationIsFolded:
    def test_a_long_chat_and_a_long_turn_fold_to_well_under_the_point(self, talk):
        """366,828 tokens used to fold to 338,929, because only the turn's own part was touched."""
        for n in range(3):
            talk.turn(f"question {n}", 3, f"answer {n}")
        talk.turn("now build it", 30, "built")
        assert talk.folds
        sizes = [len(_text(r)) for r in talk.rounds]
        drops = [b / a for a, b in pairwise(sizes) if b < a * 0.9]
        assert drops and max(drops) < 0.2

    def test_a_turn_folds_as_often_as_it_needs_to(self, talk):
        """Two a turn were allowed, and a turn that had used them ran on to 580,170 tokens."""
        talk.turn("a very long job", 120, "done")
        assert len(talk.folds) > 2
        assert max(len(_text(r)) for r in talk.rounds) < 20_000 * 4.5

    def test_the_fold_carries_on_from_the_prompt_the_last_round_sent(self, talk):
        """From the last one, not from one a few rounds back: Gemini's cache is read by the first and
        seldom by the second (see `compaction`)."""
        talk.turn("a long job", 30, "done")
        asked = talk.folds[0][:-1]
        inside = [r for r in talk.rounds if asked[: len(r)] == r]
        assert inside, "the fold is not the turn's own prompt"
        assert len(asked) == max(map(len, inside)) + 2, "the last round sent, its answer and what that ran"
        assert talk.rounds.index(max(inside, key=len)) == len(asked) // 2 - 2, "and no round came after it"


class TestItLastsIntoTheNextTurn:
    @pytest.mark.parametrize("looks", [14, 30, 47, 90])
    def test_the_next_turn_begins_with_exactly_what_this_one_sent(self, talk, looks):
        talk.turn("hello", 2, "hi")
        talk.turn(
            "a long job", looks, "done", during=lambda n: steering.steer(talk.id, ASKED) if n == 5 else None
        )
        last, folds = talk.rounds[-1], len(talk.folds)
        talk.turn("and then?", 0, "that is all")
        first = talk.rounds[-1]
        assert len(talk.folds) == folds, "no second fold of the same work"
        for index, message in enumerate(last):
            assert first[index] == message, f"the two prompts stop matching at message {index}"
        assert folds

    def test_so_does_one_whose_rounds_talk_and_call_several_tools_at_once(self, talk):
        talk.turn("hello", 2, "hi")
        talk.turn("a long job", 14, "done", at_once=3, size=2_500)
        last, folds = talk.rounds[-1], len(talk.folds)
        assert folds and len(conversations.summaries(talk.id)) == folds, "each one was saved"
        talk.turn("and then?", 0, "that is all")
        assert talk.rounds[-1][: len(last)] == last
        assert len(talk.folds) == folds

    @pytest.mark.parametrize("looks", [30, 31, 32, 33])
    def test_so_does_one_that_read_the_same_page_again_and_again(self, talk, looks):
        """A repeat goes out as a pointer at the copy above it, and the cut falls between the two."""
        talk.turn("a long job", looks, "done", shown=lambda n: n // 2)
        last, folds = talk.rounds[-1], len(talk.folds)
        talk.turn("and then?", 0, "that is all")
        assert folds and len(conversations.summaries(talk.id)) == folds
        assert talk.rounds[-1][: len(last)] == last

    def test_files_it_read_twice_are_not_pointed_at_once_they_are_gone(self, talk):
        """A repeat goes out as "still above, in full". After the fold it is not above."""
        same = {"ok": True, "result": "the same page " * 600}
        conversations.record(talk.db, talk.id, "user", "read it twice")
        for n in range(2):
            conversations.record_event(
                talk.id, "tool_call", {"id": f"c{n}", "name": "look", "arguments": {"n": n}}
            )
            conversations.record_event(
                talk.id, "tool_result", {"id": f"c{n}", "name": "look", "result": same}
            )
        whole = conversations.full_messages(talk.id)
        assert "still above" in whole[-1]["content"].replace("that result is still above", "still above")
        conversations.record_summary(talk.id, 3, _brief("read it"), history.mark(whole[3]))
        assert "the same page" in conversations.full_messages(talk.id)[-1]["content"]

    def test_a_brief_that_no_longer_fits_the_transcript_is_not_used(self, talk):
        talk.turn("hello", 2, "hi")
        past = conversations.full_messages(talk.id)
        conversations.record_summary(talk.id, 3, _brief("n"), "not-the-mark")
        assert history.covered_by(past, history.prior_brief(talk.id)) == (0, "")

    def test_a_brief_from_before_marks_is_still_used(self, talk):
        talk.turn("hello", 2, "hi")
        talk.turn("again", 0, "yes")
        past = conversations.full_messages(talk.id)
        at = [i for i, m in enumerate(past) if m["role"] == "user"][-1]
        conversations.record_summary(talk.id, at, _brief("n"))
        assert history.covered_by(past, history.prior_brief(talk.id))[0] == at


class TestTheBriefNamesTheFiles:
    def test_the_list_is_the_codes_own(self, talk, monkeypatch):
        monkeypatch.setattr(touched, "listed", lambda path, cid: "- lib/router.ts — wrote")
        talk.turn("a long job", 60, "done")
        assert len(talk.folds) > 1
        sent = _text(talk.rounds[-1])
        assert sent.count("## Files touched\n- lib/router.ts — wrote") == 1


class TestOneThatCouldNotBeSaved:
    def test_it_is_written_down_as_that(self, talk, monkeypatch):
        """The next turn then replays everything, uncached — which has to be findable."""
        monkeypatch.setattr(agent_loop.compaction, "save", lambda *_: False)
        talk.turn("a long job", 14, "done")
        outcomes = [e["outcome"] for e in conversations.read(talk.id) if e.get("purpose") == "fold"]
        assert outcomes and set(outcomes) == {"brief, not saved"}


class TestAFoldThatBuysNothing:
    def test_a_summariser_that_is_down_is_not_asked_every_round(self, talk, monkeypatch):
        monkeypatch.setitem(globals(), "_brief", lambda said: "sorry, carrying on")
        talk.turn("a long job", 40, "done")
        assert len(talk.folds) == agent_loop._MAX_FUTILE_FOLDS
        assert not conversations.summaries(talk.id)

"""Folding a conversation from inside a running turn, and never breaking the conversation to do it.

Two hard constraints, and getting either wrong is worse than not folding at all:

* **Tool pairing.** An assistant message carrying `tool_calls` must be followed by one `tool`
  message per call. Cut between them and the provider rejects the whole request — a routine
  fold becomes a dead turn.
* **A new stable prefix.** The point of folding rather than shaving is that it happens once and
  the result never changes again, so the cache breakpoint on the last message can be read on
  every round afterwards. A fold that leaves anything moving has bought nothing.

What survives verbatim is also deliberate: the system prompt (it is the cached head), everything the
person said, and the request this turn is answering with the present-state block it was sent with.
The request is not sentiment — a summary of it is exactly the
paraphrase that turned "discover models through the OpenRouter API" into "add model management"
on a real project, and shipped the wrong feature.
"""

from __future__ import annotations

from kith.llm.budget import conversation_chars
from kith.services import brief, compaction, history

#: A few of `_turn`'s steps, which are a call and one line of result.
KEEP = 900


def _turn(steps: int) -> list[dict]:
    convo: list[dict] = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "add a model chooser, pulling models from the OpenRouter API"},
    ]
    for i in range(steps):
        convo.append(
            {
                "role": "assistant",
                "tool_calls": [{"id": f"c{i}", "function": {"name": "read_file", "arguments": "{}"}}],
            }
        )
        convo.append({"role": "tool", "tool_name": "read_file", "content": f"contents {i}"})
    return convo


def _parallel_turn() -> list[dict]:
    """One assistant message calling three tools, so its results arrive as three messages."""
    return [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "look at three things"},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "a", "function": {"name": "web_search", "arguments": "{}"}},
                {"id": "b", "function": {"name": "web_search", "arguments": "{}"}},
                {"id": "c", "function": {"name": "web_search", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_name": "web_search", "content": "one"},
        {"role": "tool", "tool_name": "web_search", "content": "two"},
        {"role": "tool", "tool_name": "web_search", "content": "three"},
        *_turn(10)[2:],
    ]


def _pairs_are_intact(convo: list[dict]) -> bool:
    """Every assistant tool_call is answered before the next assistant turn."""
    pending = 0
    for message in convo:
        if message.get("role") == "assistant" and message.get("tool_calls"):
            if pending:
                return False
            pending = len(message["tool_calls"])
        elif message.get("role") == "tool":
            if pending == 0:
                return False  # an orphaned result
            pending -= 1
    return pending == 0


class TestItNeverBreaksTheConversation:
    def test_the_folded_turn_still_pairs_up(self):
        convo = _turn(30)
        assert compaction.fold(convo, lambda _: "notes", KEEP)
        assert _pairs_are_intact(convo)

    def test_it_pairs_up_with_parallel_tool_calls_too(self):
        """Three results to one call. A cut point that assumed one-to-one would orphan two."""
        convo = _parallel_turn()
        assert compaction.fold(convo, lambda _: "notes", KEEP)
        assert _pairs_are_intact(convo)

    def test_the_cut_never_lands_on_a_tool_result(self):
        for steps in range(8, 40):
            convo = _turn(steps)
            for keep in range(50, 3_000, 130):
                index = history.cut_at(convo, keep)
                assert convo[index].get("role") != "tool", f"{steps} steps cut onto a result"

    def test_a_short_turn_is_left_alone(self):
        convo = _turn(2)
        before = [dict(m) for m in convo]
        assert compaction.fold(convo, lambda _: "notes", KEEP) is None
        assert convo == before


class TestWhatSurvives:
    def test_the_system_prompt_is_untouched(self):
        convo = _turn(30)
        compaction.fold(convo, lambda _: "notes", KEEP)
        assert convo[0] == {"role": "system", "content": "persona"}

    def test_the_original_request_survives_verbatim(self):
        convo = _turn(30)
        compaction.fold(convo, lambda _: "notes", KEEP)
        assert convo[2] == _turn(1)[1], "right under the brief"

    def test_the_recent_work_survives(self):
        convo = _turn(30)
        before = [dict(m) for m in convo]
        folded = compaction.fold(convo, lambda _: "notes", KEEP)
        assert folded is not None and len(folded.kept) >= 2
        assert convo[-len(folded.kept) :] == before[-len(folded.kept) :]
        assert conversation_chars(folded.kept) <= KEEP

    def test_the_notes_are_in_there(self):
        convo = _turn(30)
        compaction.fold(convo, lambda _: "the note the model wrote", KEEP)
        assert any("the note the model wrote" in str(m.get("content") or "") for m in convo)

    def test_it_actually_gets_smaller(self):
        convo = _turn(40)
        before = sum(len(str(m.get("content") or "")) for m in convo)
        compaction.fold(convo, lambda _: "short", KEEP)
        assert sum(len(str(m.get("content") or "")) for m in convo) < before


class TestTheResultIsStable:
    def test_a_fold_is_byte_identical_on_the_next_round(self):
        """The property the whole design exists for: after a fold, the prefix stops moving."""
        convo = _turn(30)
        compaction.fold(convo, lambda _: "notes", KEEP)
        after_fold = [dict(m) for m in convo]
        convo.append({"role": "assistant", "content": "carrying on"})
        assert convo[: len(after_fold)] == after_fold

    def test_a_failed_summary_leaves_the_turn_as_it_was(self):
        """It used to replace the middle with a note saying the summary could not be written —
        right when this fired at 80% of the window and the room was needed whatever happened. It
        fires at the fold point now, where it is about cost: a turn that has lost the results it
        was working from re-reads them. When room really runs out, dropping exchanges makes it."""
        convo = _turn(30)
        before = [dict(m) for m in convo]

        def explode(_request):
            raise RuntimeError("provider down")

        assert compaction.fold(convo, explode, KEEP) is None
        assert convo == before

    def test_an_empty_summary_is_treated_as_a_failure(self):
        convo = _turn(30)
        before = [dict(m) for m in convo]
        assert compaction.fold(convo, lambda _: "   ", KEEP) is None
        assert convo == before


class TestTheRequestIsTheTurnItself:
    def test_it_is_the_turn_up_to_the_cut_with_the_instruction_last(self):
        """The prompt the last round sent, cut where the fold ends — a cache read on the host that
        already holds it — rather than a transcript of the middle, which no host had ever seen."""
        convo = _turn(30)
        seen: list[list[dict]] = []
        compaction.fold(convo, lambda request: seen.append(request) or "notes", KEEP)

        request = seen[0]
        assert len(request) > 40
        assert request[:-1] == _turn(30)[: len(request) - 1]
        assert request[-1]["role"] == "user"
        assert request[-1]["content"].startswith("Stop here.")

    def test_the_conversation_before_the_turn_is_folded_with_it(self):
        """It was left alone, so on a long chat a fold took the small part and left the large one:
        366,828 tokens folded to 338,929. What they asked, what this turn is for and the present
        stay as they were; the rest of what the turn was handed is in the brief."""
        clock = {"role": "system", "content": "the clock", "_live": True}
        request = {"role": "user", "content": "add a model chooser"}
        convo = [
            {"role": "system", "content": "persona"},
            {"role": "system", "content": f"{history._SUMMARY_HEADER}\nthe first day", "_summary": True},
            {"role": "user", "content": "the first thing ever said"},
            {"role": "assistant", "content": "an old reply " * 100},
            request,
            clock,
            *_turn(30)[2:],
        ]
        seen: list[list[dict]] = []

        assert compaction.fold(convo, lambda asked: seen.append(asked) or "notes", KEEP)

        assert "the first day" in seen[0][1]["content"], "the brief before it is read, not lost"
        assert convo[0]["content"] == "persona"
        assert convo[1]["_summary"] and "notes" in convo[1]["content"]
        assert convo[2]["content"] == "the first thing ever said"
        assert convo[3:5] == [request, clock]
        assert convo[5]["role"] == "assistant" and convo[5]["tool_calls"]
        assert "an old reply" not in str(convo)

    def test_a_fold_that_would_free_little_is_not_made(self):
        """It costs a call and the cached prompt, and would be due again in minutes. Asked before
        announcing, so nobody is told a turn is folding."""
        convo = [
            {"role": "system", "content": "persona"},
            *({"role": "user", "content": f"{n} " + "x" * 300} for n in range(20)),
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "hi"},
            {"role": "system", "content": "the clock", "_live": True},
            *_turn(2)[2:],
        ]
        before = [dict(m) for m in convo]
        assert compaction.can_fold(convo, KEEP) is False
        assert compaction.fold(convo, lambda _: "notes", KEEP) is None
        assert convo == before


def _notes(said: str) -> str:
    return "\n\n".join(f"## {section}\n{said}" for section in brief.SECTIONS)


class TestFoldingMoreThanOnce:
    def test_a_second_fold_replaces_the_first(self):
        """One dense note rather than a chain of summaries, each further from the work."""
        convo = _turn(30)
        compaction.fold(convo, lambda _: "first notes", KEEP)
        convo.extend(_turn(20)[2:])
        assert compaction.fold(convo, lambda _: "second notes", KEEP)
        notes = [m for m in convo if m.get("_summary")]
        assert len(notes) == 1
        assert "second notes" in notes[0]["content"]

    def test_the_first_notes_lasting_sections_are_kept_word_for_word(self):
        """Summarising the previous summary is how the start of a long turn decays. The second
        fold is told the first notes are kept, asked only for what is new, and the lasting
        sections of the first are carried by the code."""
        convo = _turn(30)
        compaction.fold(convo, lambda _: _notes("from the first stretch"), KEEP)
        convo.extend(_turn(20)[2:])
        seen: list[list[dict]] = []
        compaction.fold(
            convo, lambda request: seen.append(request) or _notes("from the second stretch"), KEEP
        )

        note = next(m["content"] for m in convo if m.get("_summary"))
        done = note.split("## What was done")[1].split("## What was found")[0]
        assert "from the first stretch" in done and "from the second stretch" in done
        where = note.split("## Where it stands")[1]
        assert "from the second stretch" in where and "from the first stretch" not in where
        assert "ONLY what is new" in seen[0][-1]["content"]

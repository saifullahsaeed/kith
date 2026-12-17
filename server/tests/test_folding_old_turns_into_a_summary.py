"""Once a conversation's replayed prose grows large, old turns fold into a running brief.

History is replayed in full every turn (only the prose, but all of it), so a long-lived
conversation's prompt grows without bound. Folding the old turns into a ~1k-token brief and
keeping only the most recent verbatim bounds it — the field's compaction pattern. The brief
is rolling: it is only re-generated when enough new turns have accumulated, never every turn,
because a model call per turn to summarise a growing history would cost more than it saves.

The fold must never break a turn: if the summariser fails, the full history is replayed as
before.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from kith.domain.chat import Config
from kith.llm.budget import SEED_CHARS_PER_TOKEN, message_chars
from kith.services import brief, conversations, history
from kith.services.history import compact

history_module = history


def _cfg() -> Config:
    return Config(model="m", num_ctx=0, num_predict=0, system="", think=True)


def _said(request: list[dict]) -> str:
    """Everything a fold request carries, as one string — what the old text-rendering summariser
    was handed, so the assertions about *which* turns reach the summariser still read directly."""
    return "\n".join(str(m.get("content") or "") for m in request)


def _a_brief(said: str) -> str:
    return "\n\n".join(f"## {section}\n{said}" for section in brief.SECTIONS)


def _stub(text: str):
    """A summariser that writes `text`, whatever it is asked."""
    return lambda *args, **kwargs: brief.Reply(text, None, "brief")


def _room(messages: int) -> int:
    """Characters that keep exactly this many of `_turns`' thousand-character messages."""
    return messages * 1_100


def _turns(n: int, size: int = 1000) -> list[dict]:
    # Alternating user/assistant, each `size` chars, so total prose is predictable.
    return [
        {"role": "user" if i % 2 == 0 else "assistant", "content": chr(65 + i % 26) * size} for i in range(n)
    ]


class TestLeavingShortHistoryAlone:
    def test_under_the_budget_it_is_returned_untouched(self):
        history = _turns(4, 500)  # 2,000 chars
        called = []

        messages, summary = compact(
            history, lambda t: called.append(t) or "brief", max_chars=5000, keep_chars=_room(4)
        )

        assert messages == history
        assert summary is None
        assert called == []  # no model call for a short conversation


class TestFoldingWhenItGrows:
    def test_old_turns_become_a_brief_and_recent_ones_survive(self):
        history = _turns(12, 1000)  # 12,000 chars, over budget

        messages, summary = compact(history, lambda t: "THE BRIEF", max_chars=5000, keep_chars=_room(4))

        # A leading summary system message, then what the person asked in the folded part,
        # then exactly the last 4 turns, verbatim and in order.
        #
        # The questions in the middle are not padding. A fold may compress what he said and
        # did; it may not compress what they asked — see `history._what_they_asked` and the
        # real summary that lost an unanswered question about milestones. They cost ~1%.
        assert messages[0]["role"] == "system"
        assert "THE BRIEF" in messages[0]["content"]
        asked = [m for m in history[:8] if m["role"] == "user"]
        assert messages[1:] == [*asked, *history[-4:]]
        assert summary == {"through": 8, "text": "THE BRIEF", "mark": history_module.mark(history[8])}

    def test_the_brief_summarises_the_old_turns_not_the_recent_ones(self):
        history = _turns(12, 1000)
        seen = {}

        compact(
            history, lambda t: seen.setdefault("text", _said(t)) or "b", max_chars=5000, keep_chars=_room(4)
        )

        # The 5th turn's content (index 4, letter 'E') is old; the 9th (index 8) is recent.
        assert "E" * 1000 in seen["text"]
        assert "I" * 1000 not in seen["text"]  # index 8 is kept verbatim, not summarised

    def test_the_request_is_the_conversation_itself_with_the_instruction_last(self):
        """Not a transcript of it. The prompt as a turn sends it, cut where the fold ends, so the
        host that holds this conversation's cache can read it — and the instruction is the last
        thing the model sees rather than a system message half a million tokens earlier."""
        history = _turns(12, 1000)
        seen: list[list[dict]] = []

        compact(history, lambda t: seen.append(t) or "b", max_chars=5000, keep_chars=_room(4))

        request = seen[0]
        assert request[:-1] == history[:8]
        assert request[-1]["role"] == "user"
        assert request[-1]["content"].startswith("Stop here.")


class TestReusingTheBriefWithoutAnotherCall:
    def test_a_recent_enough_brief_is_reused(self):
        history = _turns(10, 1000)
        prior = {"through": 8, "text": "OLD BRIEF"}
        called = []

        # Room for what the reuse sends: the brief, the four questions it carries, and the two
        # turns since. All three ride on every request, so all three are measured.
        messages, summary = compact(
            history, lambda t: called.append(t) or "new", prior=prior, max_chars=7000, keep_chars=_room(8)
        )

        assert called == []  # only 2 new turns since the brief — no re-summary
        assert "OLD BRIEF" in messages[0]["content"]
        # The reuse path carries the folded-away questions too. It is the path most turns
        # take, so a hole here would lose them on nearly every turn rather than occasionally.
        asked = [m for m in history[:8] if m["role"] == "user"]
        assert messages[1:] == [*asked, *history[8:]]
        assert summary is None  # nothing new to persist

    def test_the_prior_brief_is_folded_in_when_it_regenerates(self):
        history = _turns(24, 1000)  # 16 turns past a through=8 brief, well past the roll window
        prior = {"through": 8, "text": "OLD BRIEF"}
        seen = {}

        compact(
            history,
            lambda t: seen.setdefault("t", _said(t)) or "rolled",
            prior=prior,
            max_chars=5000,
            keep_chars=_room(8),
        )

        assert "OLD BRIEF" in seen["t"]  # the rolling summary carries the prior brief forward

    def test_a_fold_does_not_immediately_retrigger_when_the_new_tail_still_fits(self):
        """The bug this whole class guards against: once a brief exists, a real 2-day
        conversation kept refolding every ~9 messages forever, no matter how large the real
        budget actually was — because reuse was judged on a message count, not on whether the
        new tail since the last fold had actually grown past the budget. A turn that fits
        comfortably inside `max_chars` must be able to add several more turns before another
        model call is worth paying for."""
        history = _turns(12, 1000)  # 12,000 chars
        calls = []

        _, fresh = compact(
            history, lambda t: calls.append(t) or "BRIEF-1", max_chars=5000, keep_chars=_room(8)
        )
        assert fresh is not None  # the first fold, as expected: 12,000 > 5,000

        history = history + _turns(2, 1000)  # one more small turn: 2,000 more chars

        # The real budget can (and normally does) come out the same on the next call — it is
        # recomputed from the model's window, not from this history — but a bigger one here
        # makes the point cleanly: the tail since the cut (10 items, 10,000 chars) fits inside
        # it, so it must reuse regardless of how many turns that took.
        _, fresh2 = compact(
            history,
            lambda t: calls.append(t) or "BRIEF-2",
            prior=fresh,
            max_chars=20_000,
            keep_chars=_room(8),
        )

        assert fresh2 is None, f"refolded again while the new tail still fit the budget: {fresh2}"
        assert len(calls) == 1

    def test_a_fold_does_retrigger_once_the_new_tail_outgrows_the_budget(self):
        """The other half of the same fix: reuse is not unconditional — once real content
        piles up past the budget, it still has to refold. Otherwise this would just be the old
        bug's mirror image: never folding again regardless of size."""
        history = _turns(12, 1000)
        calls = []

        _, fresh = compact(
            history, lambda t: calls.append(t) or "BRIEF-1", max_chars=5000, keep_chars=_room(8)
        )

        history = history + _turns(10, 1000)  # 10,000 more chars since the cut — past the budget
        _, fresh2 = compact(
            history, lambda t: calls.append(t) or "BRIEF-2", prior=fresh, max_chars=5000, keep_chars=_room(8)
        )

        assert fresh2 is not None
        assert len(calls) == 2


class TestNeverBreakingATurn:
    def test_a_failed_summary_replays_the_full_history(self):
        history = _turns(12, 1000)

        messages, summary = compact(history, lambda t: "", max_chars=5000, keep_chars=_room(8))

        assert messages == history  # unchanged — better a big prompt than a broken turn
        assert summary is None


class TestTheBriefSurvivesBetweenTurns:
    def test_a_summary_round_trips_through_the_transcript(self, db):
        conv = conversations.start(db, "hi")["id"]

        conversations.record_summary(conv, 8, "the brief")

        assert conversations.latest_summary(conv) == {"through": 8, "text": "the brief", "mark": ""}

    def test_the_most_recent_summary_wins(self, db):
        conv = conversations.start(db, "hi")["id"]
        conversations.record_summary(conv, 8, "old")
        conversations.record_summary(conv, 16, "new", "where")

        assert conversations.latest_summary(conv) == {"through": 16, "text": "new", "mark": "where"}

    def test_no_summary_yet_reads_as_empty(self, db):
        conv = conversations.start(db, "hi")["id"]

        assert conversations.latest_summary(conv) == {}


#: A window whose fold point leaves about 10,500 characters for history — a little under the
#: twelve thousand-character messages these tests fold: 80% of 3,550 tokens, at the seed ratio.
#: The fold point is a share of a window this small, so this is the honest way to reach it in a
#: few short turns. A little under rather than far under, so what is measured is the ordinary
#: fold and not the catch-up one (`TestOneFoldCallHasABoundedInputEvenWhenMuchMoreIsOwed`).
_A_LITTLE_UNDER = 3_550


class TestFoldWiresSettingsPersistenceAndTheModel:
    def _cfg(self) -> Config:
        return replace(_cfg(), context_window=_A_LITTLE_UNDER)

    def test_it_folds_using_the_configured_thresholds(self, db, monkeypatch):
        conv = conversations.start(db, "hi")["id"]
        monkeypatch.setattr(history, "_summarize", _stub("STUB BRIEF"))

        messages, fresh = history.fold(_turns(12, 1000), self._cfg(), conv)

        assert "STUB BRIEF" in messages[0]["content"]
        assert fresh is not None and fresh["text"] == "STUB BRIEF"
        # A tenth of the fold point is one of these messages; one call may read ten of them.
        assert history.keep_chars(_A_LITTLE_UNDER, SEED_CHARS_PER_TOKEN) < 2_000
        assert fresh["through"] == 10

    def test_it_reuses_a_stored_brief_without_calling_the_model(self, db, monkeypatch):
        conv = conversations.start(db, "hi")["id"]
        conversations.record_summary(conv, 8, "STORED")
        calls: list = []
        monkeypatch.setattr(
            history, "_summarize", lambda *a, **k: calls.append(1) or brief.Reply("", None, "")
        )

        # Under the fold point with room for the brief, its questions and the two turns since.
        cfg = replace(_cfg(), context_window=2_600)
        messages, fresh = history.fold(_turns(10, 1000), cfg, conv)

        assert calls == []
        assert "STORED" in messages[0]["content"]
        assert fresh is None

    def test_a_summariser_that_fails_leaves_the_turn_with_its_full_history(self, db, monkeypatch):
        conv = conversations.start(db, "hi")["id"]
        monkeypatch.setattr(history, "_summarize", lambda *a, **k: brief.Reply("", None, "not a brief"))
        hist = _turns(12, 1000)

        messages, fresh = history.fold(hist, self._cfg(), conv)

        assert messages == hist
        assert fresh is None


class TestOneFoldPoint:
    """Where a conversation folds: one number, `fold_at_tokens`, capped for a small window.

    It used to be two. A known window folded at 80% of itself — 838,860 tokens on the million-
    token model this install uses, which only 8 turns reached in two weeks while rounds over 300k
    were 80% of the spend — and an unknown one at a flat character count, `history_max_chars`.
    """

    def _cfg(self, window: int) -> Config:
        return Config(model="m", num_ctx=0, num_predict=0, system="", think=True, context_window=window)

    def test_a_large_window_folds_at_the_setting_not_at_a_share_of_itself(self):
        from kith.services import tuning

        assert history.fold_at(1_050_000) == tuning.value("fold_at_tokens")
        assert history.fold_at(1_050_000) < 1_050_000 * 0.8

    def test_a_small_window_folds_at_most_of_itself(self):
        """A 40K local model cannot wait for 200K."""
        assert history.fold_at(40_000) == 32_000

    def test_an_unknown_window_folds_at_the_setting(self):
        """A size the person chose, not a guess at a window nobody recorded."""
        from kith.services import tuning

        tuning.apply({"fold_at_tokens": 150_000})

        assert history.fold_at(0) == 150_000

    def test_the_setting_moves_it(self):
        from kith.services import tuning

        tuning.apply({"fold_at_tokens": 300_000})

        assert history.fold_at(1_050_000) == 300_000
        assert history.fold_due(300_001, 1_050_000)
        assert not history.fold_due(300_000, 1_050_000)

    def test_the_head_and_the_tools_are_netted_out_of_the_room_for_history(self):
        bare = self._cfg(10_000)
        with_persona = replace(bare, system="x" * 2_000)
        persona = message_chars({"role": "system", "content": "x" * 2_000})

        room = history._budget(bare, "", history._head_chars(bare, None, None, 0))
        assert history._budget(with_persona, "", history._head_chars(with_persona, None, None, 0)) == (
            room - persona
        )
        assert history._budget(bare, "", history._head_chars(bare, None, None, 500)) == room - 500

    def test_it_is_measured_at_the_ratio_the_last_turn_was_billed_at(self, db):
        """The in-turn check divides by the ratio calibrated from the provider's bill. This one
        must use the same, or a conversation between the two readings folds in every turn —
        where the fold is thrown away — and never here, where it is kept."""
        conv = conversations.start(db, "hi")["id"]
        seeded = history._budget(self._cfg(100_000), conv, 0)
        conversations.record_event(conv, "context", {"context": {"charsPerToken": 2.5}})

        assert history._budget(self._cfg(100_000), conv, 0) == pytest.approx(seeded * 2.5 / 3.7, abs=1)

    def test_a_tiny_window_folds_a_conversation_a_large_one_would_leave_alone(self, db, monkeypatch):
        hist = _turns(12, 1000)  # 12,000 chars
        monkeypatch.setattr(history, "_summarize", _stub(_a_brief("BRIEF")))

        _, untouched = history.fold(hist, self._cfg(1_050_000), "")
        messages, fresh = history.fold(hist, self._cfg(2_000), "")  # ~5,920 characters of room

        assert untouched is None
        assert fresh is not None
        assert messages != hist


def _tool_heavy_turn(n_calls: int, size: int = 500) -> list[dict]:
    """One turn shaped like a real one that did work: one user message, then N call/result
    pairs — the shape `conversations.full_messages` actually produces, not `_turns`'s
    uniform user/assistant alternation."""
    out: list[dict] = [{"role": "user", "content": "go"}]
    for i in range(n_calls):
        out.append(
            {
                "role": "assistant",
                "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": f"f{i}.py"}}}],
            }
        )
        out.append({"role": "tool", "tool_name": "read_file", "content": "X" * size})
    return out


class TestTheCutIsBySize:
    """It counted turns, and before that list items. Counting turns could not cut inside one, so a
    conversation whose last turns were long builds kept all of them — up to half the fold point —
    and was due again within the hour."""

    def test_a_call_and_its_result_are_never_split(self):
        hist = [
            *_tool_heavy_turn(10),
            {"role": "user", "content": "next"},
            {"role": "assistant", "content": "ok"},
        ]

        for keep in range(100, 7_000, 150):
            messages, made = compact(hist, lambda t: "BRIEF", max_chars=100, keep_chars=keep)
            assert made is not None
            assert hist[made["through"]]["role"] != "tool", keep
            assert [m["role"] for m in messages].count("tool") == sum(
                1 for m in messages if m.get("tool_calls")
            )

    def test_parallel_calls_stay_with_all_their_results(self):
        call = {"function": {"name": "read_file", "arguments": {}}}
        hist = [
            *_turns(2),
            {"role": "user", "content": "go"},
            {"role": "assistant", "tool_calls": [call, call, call]},
            *({"role": "tool", "tool_name": "read_file", "content": "X" * 400} for _ in range(3)),
            {"role": "assistant", "content": "done"},
        ]

        assert {history.cut_at(hist, keep) for keep in range(50, 3_000, 50)} <= {1, 2, 3, 7}

    def test_a_long_turn_is_cut_inside_and_keeps_what_it_was_for(self):
        hist = [*_turns(2), *_tool_heavy_turn(20, size=1_000)]
        hist[2] = {"role": "user", "content": "go", "_present": ["his memory and the clock"]}

        messages, made = compact(hist, lambda t: "BRIEF", max_chars=2_000, keep_chars=3_000)

        assert made is not None and made["through"] > 3
        assert messages[2] is hist[2], "the message it opened with, and what it was sent with"
        assert sum(message_chars(m) for m in messages[3:]) <= 3_000

    def test_a_tool_calls_message_is_actually_counted_not_treated_as_zero(self):
        """A `{"role": "assistant", "tool_calls": [...]}` message has no string `content` —
        the old `isinstance(content, str)` size check silently counted it as zero, which
        would leave this conversation looking empty and never fold at all."""
        body = {"path": "x", "body": "y" * 2_000}
        hist = [
            {"role": "user", "content": "go"},
            *(
                message
                for _ in range(5)
                for message in (
                    {"role": "assistant", "tool_calls": [{"function": {"name": "w", "arguments": body}}]},
                    {"role": "tool", "tool_name": "w", "content": "ok"},
                )
            ),
        ]

        _messages, summary = compact(hist, lambda t: "BRIEF", max_chars=500, keep_chars=100)

        assert summary is not None  # would stay None forever if tool_calls sized as 0

    def test_one_exchange_larger_than_the_room_is_kept_anyway(self):
        """He is in the middle of it. What is in front of it goes."""
        hist = [*_turns(6), *_tool_heavy_turn(1, size=50_000)]

        assert history.cut_at(hist, 1_000) == 7, "in front of the call, not between it and its result"


class TestAStaleCursorIsDistrustedRatherThanReplayedBlind:
    """Found live: a brief made before `conversations.full_messages` started replaying tool
    calls had `through=246`, an index into that older, shorter shape. Replayed against
    today's list the same number landed on a `tool` message, not a turn boundary — between a
    call and its own result — and reusing it verbatim would hand the provider a message list
    it must refuse outright. A cursor is only trustworthy if it still points at an actual
    boundary in *this* history."""

    def test_a_cursor_that_lands_inside_a_call_result_pair_is_discarded(self):
        hist = [
            *_tool_heavy_turn(3),
            {"role": "user", "content": "next"},
            {"role": "assistant", "content": "ok"},
        ]
        prior = {"through": 2, "text": "STALE"}  # index 2 is a `tool` message, not a boundary
        calls = []

        messages, fresh = compact(
            hist, lambda t: calls.append(t) or "FRESH", prior=prior, max_chars=100, keep_chars=100
        )

        assert fresh == {
            "through": 7,
            "text": "FRESH",
            "mark": history.mark(hist[7]),
        }  # refolded from scratch, not from index 2
        assert "STALE" not in _said(calls[0])  # the stale brief's text is dropped, not carried forward blind
        assert messages[0] == {
            "role": "system",
            "content": "[Summary of the earlier part of this conversation]\nFRESH",
            # Marks folded conversation as conversation, not system instruction, so the ledger
            # counts the brief with the chat rather than under the persona. Stripped before the
            # wire; see `prompt._assemble` / `openai_compat._to_openai`.
            "_summary": True,
        }

    def test_a_cursor_that_still_lands_on_a_real_boundary_is_kept(self):
        """The contrast case: nothing about a stored cursor is distrusted just because it is
        old — only because it stopped matching the shape it is being replayed against."""
        hist = [
            *_tool_heavy_turn(3),
            {"role": "user", "content": "next"},
            {"role": "assistant", "content": "ok"},
        ]
        prior = {"through": 7, "text": "KEPT"}  # index 7 is the tail's own user message — real

        messages, fresh = compact(hist, lambda t: "unused", prior=prior, max_chars=100_000, keep_chars=100)

        assert fresh is None  # reused outright, no model call needed
        assert "KEPT" in messages[0]["content"]


class TestABriefSaysWhichMessageItStopsBefore:
    def test_a_cursor_whose_message_is_another_now_is_discarded(self):
        """One cut inside a turn does not stop at a message of the person's, so an index alone
        cannot say whether it is still the same place."""
        hist = _turns(12)
        fits = {"through": 5, "text": "KEPT", "mark": history.mark(hist[5])}

        assert history.covered_by(hist, fits) == (5, "KEPT")
        assert history.covered_by(hist[1:], fits) == (0, "")


class TestOneFoldCallHasABoundedInputEvenWhenMuchMoreIsOwed:
    """Found on the same real conversation: a brief that has never successfully advanced (or
    never run at all) can owe a summarisation call millions of characters of new territory —
    replayed tool calls make old turns far bigger than a flat message count ever anticipated.
    Asking one call to read all of it either exceeds the model's own input limit outright or
    is simply too slow to be worth attempting, and fails the same way on every turn after,
    forever. Capping one call's input means catching up costs a few always-successful turns
    instead of one guaranteed-to-fail one, retried without end."""

    def test_a_huge_backlog_folds_partially_rather_than_all_at_once(self):
        hist = []
        for _ in range(20):
            hist += _tool_heavy_turn(5, size=2000)  # 220 items, 20 turns, 216,960 chars total
        seen = {}

        _messages, fresh = compact(
            hist,
            lambda t: seen.setdefault("request", t) and "PARTIAL",
            max_chars=1000,
            keep_chars=100,
            max_fold_chars=20_000,
        )

        assert fresh is not None
        # Under two turns' worth advanced, not the ~19 actually owed — bounded progress, not the
        # full backlog in one brief.
        assert 0 < fresh["through"] < 22
        # Bounded by the ceiling, not the 216,960-char total. The instruction rides on top.
        assert sum(message_chars(m) for m in seen["request"][:-1]) <= 20_000

    def test_a_single_oversized_exchange_still_advances_rather_than_stalling_forever(self):
        """The ceiling bounds a call's input; it cannot make a real exchange smaller. One larger
        than it must still be got past once, or the conversation would stall here permanently."""
        hist = [*_tool_heavy_turn(1, size=50_000), *_turns(4)]

        _messages, fresh = compact(hist, lambda t: "BRIEF", max_chars=100, keep_chars=1_100, max_fold_chars=5)
        _messages, then = compact(
            hist, lambda t: "BRIEF", fresh, max_chars=100, keep_chars=1_100, max_fold_chars=5
        )

        assert fresh is not None and then is not None
        assert fresh["through"] < then["through"] == 3, "past the call and its enormous result"

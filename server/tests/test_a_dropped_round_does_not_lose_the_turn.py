"""A provider that drops one round must not cost the whole turn.

The failure this is about, verbatim off a real turn:

    Could not reach the cloud model at https://openrouter.ai/api/v1/chat/completions:
    ('Connection aborted.', TimeoutError('The write operation timed out'))

Round six. The five before it had read a skill, filed a task, written two notes, run twenty
commands, searched eight times and touched fifteen files — 42,459 tokens of finished work —
and all of it went, because the loop's answer to an error was `yield event; return`. The
client's own retry does not help and must not: it only ever retries *starting* a turn, and
stops the moment a response body exists, because by then he may have written files and
committed.

Retrying the round is safe in a way retrying the turn is not. The tools have already run and
their results are already in `convo`; only the model call repeats. What is not safe is
retrying a round that already emitted — the second attempt may say something different, and
the person would watch half of one answer followed by all of another. So that case lands
instead: he keeps his rounds and spends the reserve writing down what they found.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kith import tools
from kith.config import default_config
from kith.services import agent_loop


def _errors(*messages: str):
    """Streams that fail, then one that succeeds — one canned response per call."""
    responses: list[list[dict]] = [[{"type": "error", "message": m}] for m in messages]
    responses.append([{"type": "turn", "content": "done", "tool_calls": [], "stats": {}}])
    calls: list[int] = []

    def fake(convo, config, host, tools=None, tool_choice="auto", routing=None):
        calls.append(1)
        yield from responses[min(len(calls) - 1, len(responses) - 1)]

    return fake, calls


class TestARetryableFailureIsRetried:
    def test_a_dropped_connection_is_tried_again(self, db: Path, monkeypatch):
        fake, calls = _errors("Could not reach the cloud model at https://x: Connection aborted.")
        monkeypatch.setattr(agent_loop, "_stream_once", fake)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        events = list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=3
            )
        )

        assert len(calls) == 2, "the round should have been attempted twice"
        assert not [e for e in events if e["type"] == "error"], "a retried round is not an error"

    @pytest.mark.parametrize(
        "message",
        [
            "Could not reach the cloud model at https://x: Connection aborted.",
            "Cloud model returned 502: upstream unavailable",
            "Cloud model returned 503: no instances",
            "Cloud model returned 429: rate limited",
            "Could not reach the cloud model at https://x: Read timed out.",
        ],
    )
    def test_the_shapes_worth_retrying(self, db: Path, monkeypatch, message):
        fake, calls = _errors(message)
        monkeypatch.setattr(agent_loop, "_stream_once", fake)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=3
            )
        )

        assert len(calls) == 2, f"{message!r} should have been retried"

    def test_it_backs_off_between_attempts(self, db: Path, monkeypatch):
        """Hammering an upstream that just refused is how a rate-limit becomes a ban."""
        waits: list[float] = []
        fake, _ = _errors("Cloud model returned 502: upstream unavailable", "Cloud model returned 502: again")
        monkeypatch.setattr(agent_loop, "_stream_once", fake)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda s: waits.append(s))

        list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=3
            )
        )

        assert waits == sorted(waits) and len(waits) >= 2, f"should back off, waited {waits}"
        assert waits[1] > waits[0], "each wait should be longer than the last"


class TestWhatIsNotWorthRetrying:
    @pytest.mark.parametrize(
        "message",
        [
            "Cloud model returned 400: messages[3] is malformed",
            "Cloud model returned 401: no credit",
        ],
    )
    def test_a_request_the_server_calls_wrong_is_not_sent_again(self, db: Path, monkeypatch, message):
        """It will be just as wrong the second time, only slower.

        The turn ends with the server's own words. (It used to "land" instead — a smaller second
        request — and landing was removed with the round cap on 2026-12-04.)
        """
        sent: list[str] = []

        def fake(convo, config, host, tools=None, tool_choice="auto", routing=None):
            sent.append(str((convo[-1] if convo else {}).get("content") or ""))
            if len(sent) == 1:
                yield {"type": "error", "message": message}
            else:
                yield {"type": "turn", "content": "wrote it down", "tool_calls": [], "stats": {}}

        monkeypatch.setattr(agent_loop, "_stream_once", fake)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=3
            )
        )

        assert len(sent) == 1, f"{message!r} was sent again: {sent}"

    def test_a_round_that_already_spoke_is_not_replayed(self, db: Path, monkeypatch):
        """The second attempt may answer differently, and the person would watch half of one
        answer followed by all of another. That round is over; land instead."""
        calls: list[int] = []

        def fake(convo, config, host, tools=None, tool_choice="auto", routing=None):
            calls.append(1)
            if len(calls) == 1:
                yield {"type": "delta", "role": "text", "text": "I had a look and "}
                yield {"type": "error", "message": "Cloud model returned 502: upstream unavailable"}
            else:
                yield {"type": "turn", "content": "done", "tool_calls": [], "stats": {}}

        monkeypatch.setattr(agent_loop, "_stream_once", fake)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=6
            )
        )

        assert calls, "the round ran"
        # It may go on to land, but it must not have re-sent the same round.
        assert len(calls) <= 2


class TestOneDeadRoundIsSurvived:
    def test_an_exhausted_retry_does_not_end_the_turn(self, db: Path, monkeypatch):
        """The whole point. Five rounds of work must survive the sixth round failing."""
        calls: list[int] = []

        def always_fails(convo, config, host, tools=None, tool_choice="auto", routing=None):
            calls.append(1)
            if len(calls) <= 3:
                yield {"type": "error", "message": "Cloud model returned 502: upstream unavailable"}
            else:
                yield {"type": "turn", "content": "wrote it down", "tool_calls": [], "stats": {}}

        monkeypatch.setattr(agent_loop, "_stream_once", always_fails)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        events = list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=8
            )
        )

        assert len(calls) > 3, "it gave up entirely instead of carrying on"
        assert not [e for e in events if e["type"] == "error"], "a turn that recovered is not errored"

    def test_a_second_dead_round_in_a_row_does_end_it(self, db: Path, monkeypatch):
        """One recovery attempt. A provider still refusing on the next round is not going to be
        talked round, and a loop that never gives up is worse than an error."""

        def always_fails(convo, config, host, tools=None, tool_choice="auto", routing=None):
            yield {"type": "error", "message": "Cloud model returned 502: upstream unavailable"}

        monkeypatch.setattr(agent_loop, "_stream_once", always_fails)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        events = list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=8
            )
        )

        assert [e for e in events if e["type"] == "error"], "it must surface the failure eventually"


#: Wifi off, verbatim. The retry matched it and retried it correctly — it was what happened
#: *after* the three attempts that was wrong.
_WIFI_OFF = (
    "Could not reach the cloud model at https://openrouter.ai/api/v1/chat/completions: "
    "HTTPSConnectionPool(host='openrouter.ai', port=443): Max retries exceeded with url: "
    '/api/v1/chat/completions (Caused by NameResolutionError("HTTPSConnectionPool('
    "host='openrouter.ai', port=443): Failed to resolve 'openrouter.ai' "
    '([Errno 8] nodename nor servname provided, or not known)"))'
)


class TestNothingToLandOnWhenTheNetworkIsDown:
    """Landing is a model call. With no route to the provider it is three more doomed attempts.

    The failures landing was built for — a write timeout on round six, a 502 — are the opposite
    case: the network is up and the provider is merely unwell, so the reserve is worth spending
    on writing down what the earlier rounds found.

    Worth knowing while reading this: with wifi off, `getaddrinfo` returns EAI_NONAME in 0.02s
    rather than timing out, so all six attempts and both backoffs are over in about six seconds.
    The saving here is three of those six. The rest of why the failure felt so opaque is that
    three seconds of a live status line is not evidence anybody can be asked to have caught —
    hence the count on the error, below.
    """

    def test_an_unreachable_provider_does_not_get_a_landing_round(self, db: Path, monkeypatch):
        calls: list[int] = []

        def unreachable(convo, config, host, tools=None, tool_choice="auto", routing=None):
            calls.append(1)
            yield {"type": "error", "message": _WIFI_OFF}

        monkeypatch.setattr(agent_loop, "_stream_once", unreachable)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        events = list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=8
            )
        )

        assert len(calls) == 3, f"three attempts and no landing round, got {len(calls)}"
        assert [e for e in events if e["type"] == "error"], "it must still surface the failure"

    def test_a_provider_that_is_merely_unwell_still_gets_one(self, db: Path, monkeypatch):
        """The distinction has to hold in both directions, or this is just a disabled retry."""
        calls: list[int] = []

        def flaky(convo, config, host, tools=None, tool_choice="auto", routing=None):
            calls.append(1)
            yield {"type": "error", "message": "Cloud model returned 502: upstream unavailable"}

        monkeypatch.setattr(agent_loop, "_stream_once", flaky)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=8
            )
        )

        assert len(calls) > 3, "a 502 is still worth landing after"


class TestTheErrorSaysWhatWasTried:
    """The "reconnecting" line is live, and the error replaces it.

    So a turn that tried six times over 57 seconds showed, afterwards, exactly what a turn that
    tried once shows — which is why "is the retry even running" could not be answered by looking
    at it. The count goes in the message that stays.
    """

    def test_the_failure_carries_the_attempt_count(self, db: Path, monkeypatch):
        def unreachable(convo, config, host, tools=None, tool_choice="auto", routing=None):
            yield {"type": "error", "message": _WIFI_OFF}

        monkeypatch.setattr(agent_loop, "_stream_once", unreachable)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        events = list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=8
            )
        )

        errors = [e for e in events if e["type"] == "error"]
        assert errors, "it must surface the failure"
        assert "tried 3 times" in errors[0]["message"], errors[0]["message"]
        assert _WIFI_OFF in errors[0]["message"], "the original cause must survive"

    def test_it_counts_calls_actually_made_not_attempts_allowed(self, db: Path, monkeypatch):
        """A 401 is never re-sent, so it must not claim three. It is one call, and the turn
        ends on it. The count is of what was spent, not of what the policy would have allowed.
        """
        calls: list[int] = []

        def refused(convo, config, host, tools=None, tool_choice="auto", routing=None):
            calls.append(1)
            yield {"type": "error", "message": "Cloud model returned 401: no credit"}

        monkeypatch.setattr(agent_loop, "_stream_once", refused)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        events = list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=8
            )
        )

        errors = [e for e in events if e["type"] == "error"]
        assert len(calls) == 1
        assert errors and "401" in errors[0]["message"]
        assert "tried 2 times" not in errors[0]["message"] and "tried 3 times" not in errors[0]["message"]
        assert not [e for e in events if e["type"] == "retrying"], "a 401 is not retried"


class TestTheAttemptNumberCountsUp:
    def test_it_does_not_restart_at_one_for_the_landing_round(self, db: Path, monkeypatch):
        """It read "attempt 2, attempt 3, attempt 2, attempt 3" — which looks like going
        backwards, not persisting. One count for the turn."""

        def flaky(convo, config, host, tools=None, tool_choice="auto", routing=None):
            yield {"type": "error", "message": "Cloud model returned 502: upstream unavailable"}

        monkeypatch.setattr(agent_loop, "_stream_once", flaky)
        monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)

        events = list(
            agent_loop._run_turn(
                [], default_config(), "host", db, tools.host(db, language_server=False), max_rounds=8
            )
        )

        attempts = [e["attempt"] for e in events if e["type"] == "retrying"]
        assert attempts == sorted(attempts), f"the count went backwards: {attempts}"
        assert len(set(attempts)) == len(attempts), f"the count repeated itself: {attempts}"

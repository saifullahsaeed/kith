"""A pinned host that is full is waited for. One that refuses is left, on the round's last attempt.

2026-10-01: a conversation pinned to `openai/flex` built a 1.25M-token turn at 81% cached, and
the one-word reply after it went to Azure — the pin was sent with `allow_fallbacks: True`, so
the first time flex was busy OpenRouter moved the round to a host holding none of the cache and
no flex rate. 83k prompt tokens, 81% billed fresh, for "ok good enough".

For two months the round then waited three attempts, or seven for a big prompt, and moved. On
2026-12-23 the person asked for it to hold instead: every move bills the whole conversation again.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import replace
from typing import ClassVar

from kith.cli import render
from kith.domain.chat import Config, Routing
from kith.kernel import session_context, stopping
from kith.llm import openai_compat, waiting
from kith.llm.openai_compat import _routing_options
from kith.services import agent_loop, brief, history


def _config() -> Config:
    return Config(model="openai/gpt-6.1-sol", num_ctx=0, num_predict=0, system="", think=False)


def _sender(*outcomes: list[dict]):
    sent: list[Routing | None] = []

    def fake(convo, config, host, tools=None, tool_choice="auto", routing=None):
        sent.append(routing)
        yield from outcomes[min(len(sent) - 1, len(outcomes) - 1)]

    return fake, sent


def _run(monkeypatch, routing, *outcomes, convo=None):
    monkeypatch.setattr(waiting, "_stopped_during", lambda _s: False)
    return _run_as_is(monkeypatch, routing, *outcomes, convo=convo)


def _run_as_is(monkeypatch, routing, *outcomes, convo=None):
    fake, sent = _sender(*outcomes)
    monkeypatch.setattr(agent_loop, "_stream_once", fake)
    monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)
    gen = agent_loop._send_round(convo or [], _config(), "host", [], agent_loop._Retries(), routing=routing)
    try:
        while True:
            next(gen)
    except StopIteration as done:
        return done.value, sent


OK = [{"type": "turn", "content": "done", "tool_calls": [], "stats": {}}]
BUSY = [{"type": "error", "message": "Cloud model returned 429: flex capacity"}]
NO_ENDPOINT = [{"type": "error", "message": "Cloud model returned 404: No endpoints found"}]


class TestThePayload:
    def test_a_strict_pin_turns_fallbacks_off(self):
        provider = _routing_options(_config(), Routing(pinned="openai/flex", strict=True))["provider"]
        assert provider["order"] == ["openai/flex"]
        assert provider["allow_fallbacks"] is False

    def test_a_released_pin_lets_them_back_in(self):
        provider = _routing_options(_config(), Routing(pinned="openai/flex"))["provider"]
        assert provider["allow_fallbacks"] is True


class TestTheRound:
    def test_a_round_that_gets_through_was_sent_locked(self, monkeypatch):
        (_, _, _, failure, _), sent = _run(monkeypatch, Routing(pinned="openai/flex"), OK)
        assert failure is None
        assert [r.strict for r in sent] == [True]

    def test_a_full_pin_is_waited_for_however_often_it_says_so(self, monkeypatch):
        (_, _, _, failure, _), sent = _run(monkeypatch, Routing(pinned="openai/flex"), *[BUSY] * 40, OK)
        assert failure is None
        assert len(sent) == 41 and all(r.strict for r in sent), "it was let go while still full"

    def test_no_endpoint_under_the_lock_still_earns_the_released_attempt(self, monkeypatch):
        # A 404 is not worth repeating as-is, but under a lock it may only be the lock talking.
        (_, _, _, failure, _), sent = _run(
            monkeypatch, Routing(pinned="openai/flex"), NO_ENDPOINT, NO_ENDPOINT, OK
        )
        assert failure is None
        assert [r.strict for r in sent] == [True, True, False]

    def test_nothing_pinned_is_never_locked(self, monkeypatch):
        (_, _, _, failure, _), sent = _run(monkeypatch, Routing(), NO_ENDPOINT)
        assert failure is not None
        assert len(sent) == 1 and sent[0].strict is False


class TestTheWaitEnds:
    def test_past_the_limit_it_fails_with_the_reason_and_is_not_tried_again(self, monkeypatch):
        clock = iter(range(0, 10**6, 600))
        monkeypatch.setattr(waiting.time, "monotonic", lambda: next(clock))
        (_, _, _, failure, _), sent = _run(monkeypatch, Routing(pinned="openai/flex"), BUSY)
        assert failure is not None and not waiting.worth_retrying(failure)
        assert "openai/flex has been full for 30 min" in failure["message"]
        assert all(r.strict for r in sent)

    def test_stop_ends_it_at_once(self):
        """The switch is what the pause waits on, so nobody sits out the rest of it."""
        chat = f"test-{uuid.uuid4().hex[:8]}"
        switch = stopping.arm(chat)
        try:
            with session_context.working_in(chat):
                events = waiting.for_the_pin(lambda _r: iter(BUSY), Routing(pinned="openai/flex"))
                assert next(events)["host"] == "openai/flex"
                switch.set()
                began = time.monotonic()
                left = list(events)
        finally:
            stopping.disarm(chat, switch)
        assert time.monotonic() - began < 0.5
        assert [one["type"] for one in left] == ["retrying", "error"]
        assert not waiting.worth_retrying(left[-1])

    def test_a_dead_network_is_not_a_full_host(self):
        down = {"type": "error", "message": "Could not reach the cloud model: Failed to resolve host"}
        assert list(waiting.for_the_pin(lambda _r: iter([down]), Routing(pinned="openai/flex"))) == [down]

    def test_an_answer_that_broke_off_is_not_asked_for_again(self):
        broke = [{"type": "delta", "role": "text", "text": "So"}, BUSY[0]]
        assert list(waiting.for_the_pin(lambda _r: iter(broke), Routing(pinned="openai/flex"))) == broke


class TestAFoldHoldsToo:
    """A fold reads the whole conversation, so it is the one call that must not go elsewhere. Its
    wait is short: nothing is lost when it does not happen, and the round after it waits in sight."""

    def _asked(self, monkeypatch, ask) -> tuple[brief.Reply, list]:
        sent: list = []

        def full(*_args, routing=None, **_kwargs):
            sent.append(routing)
            yield from BUSY

        clock = iter(range(0, 10**6, 25))
        monkeypatch.setattr(waiting.time, "monotonic", lambda: next(clock))
        monkeypatch.setattr(waiting, "_stopped_during", lambda _s: False)
        monkeypatch.setattr(openai_compat, "stream_once", full)
        return ask(Routing(pinned="openai/flex")), sent

    def test_inside_a_turn(self, monkeypatch):
        reply, sent = self._asked(
            monkeypatch,
            lambda pin: agent_loop._summarise([], config=_cloud(), host="", schemas=[], routing=pin),
        )
        assert not reply.text and 1 < len(sent) < 6 and all(r.strict for r in sent)

    def test_between_turns(self, monkeypatch):
        reply, sent = self._asked(
            monkeypatch, lambda pin: history._summarize([], _cloud(), "", tools=[], routing=pin)
        )
        assert not reply.text and 1 < len(sent) < 6 and all(r.strict for r in sent)


def _cloud() -> Config:
    return replace(_config(), base_url="https://openrouter.ai/api/v1", api_key="k")


def test_the_command_line_says_what_it_waits_for():
    said = render._aside(
        "retrying", {"type": "retrying", "attempt": 9, "message": "x", "host": "openai/flex"}
    )
    assert said == "waiting for openai/flex, which is full"


class TestItWaitsAsLongAsItIsTold:
    """The shared limit is counted by the minute, and the refusal says how much of it is left. Asking
    again every few seconds missed the turn of the minute by up to fifteen (2026-12-23)."""

    def _pauses(self, monkeypatch, *refusals: dict) -> list[float]:
        paused: list[float] = []
        monkeypatch.setattr(waiting, "_stopped_during", lambda seconds: paused.append(seconds) or False)
        (_, _, _, failure, _), _ = _run_as_is(
            monkeypatch, Routing(pinned="openai/flex"), *([one] for one in refusals), OK
        )
        assert failure is None
        return paused

    def test_the_time_in_the_refusal_is_the_pause(self, monkeypatch):
        paused = self._pauses(monkeypatch, {**BUSY[0], "retry_after": 26.0}, {**BUSY[0], "retry_after": 3.0})
        assert 26 <= paused[0] < 28 and 3 <= paused[1] < 5

    def test_with_none_it_asks_again_after_a_growing_pause(self, monkeypatch):
        assert self._pauses(monkeypatch, *BUSY * 3) == [1.0, 2.0, 4.0]

    def test_an_hour_is_not_slept_through(self, monkeypatch):
        """Whoever is waiting is told again at least every minute, and Stop is not the only news."""
        assert self._pauses(monkeypatch, {**BUSY[0], "retry_after": 3600.0})[0] <= 61

    def test_the_transport_reads_it_off_the_refusal(self, monkeypatch):
        class Refused:
            status_code = 429
            text = '{"error":{"message":"Provider returned error","code":429}}'
            headers: ClassVar[dict[str, str]] = {"Retry-After": "26"}

            def close(self):
                pass

        monkeypatch.setattr(openai_compat, "_post", lambda *_a: Refused())
        event = next(iter(openai_compat.stream_once([{"role": "user", "content": "go"}], _cloud())))
        assert event["type"] == "error" and event["retry_after"] == 26.0

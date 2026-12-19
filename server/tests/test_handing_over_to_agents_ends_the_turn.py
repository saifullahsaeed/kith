"""A call that hands over to agents ends the turn it was made in.

`agents` start and wait used to hold the turn open — parked inside the call for as long as an
agent worked. On 2026-12-18 a research tree held one for most of an hour: the chat read "working"
with nothing happening in it, and what its person had queued for after the turn could not go,
because the turn never ended.

The call ends the turn now, on his own words (`say`, or what he wrote beside the call), with no
second request to the model to produce some. What starts the next turn is the agents' mail —
`test_an_agent_is_a_conversation.TestWaiting` and `test_an_agent_tree_waits_for_slots`.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from kith import tools
from kith.config import default_config
from kith.services import agent_loop


def _turn(db: Path, monkeypatch, result: dict, *, beside: str = "", arguments: str = "{}"):
    """Run a turn whose first round calls `agents`, answered with `result`. Returns (events, requests)."""
    requests: list[int] = []

    def model(convo, config, host, tools=None, tool_choice="auto", routing=None):
        requests.append(1)
        if len(requests) == 1:
            if beside:
                yield {"type": "delta", "role": "text", "text": beside}
            yield {
                "type": "turn",
                "content": beside,
                "tool_calls": [{"id": "c1", "function": {"name": "agents", "arguments": arguments}}],
                "stats": {},
            }
        else:
            yield {"type": "turn", "content": "carried on", "tool_calls": [], "stats": {}}

    monkeypatch.setattr(agent_loop, "_stream_once", model)
    host = dataclasses.replace(
        tools.host(db, language_server=False), run=lambda name, arguments, allow=None: result
    )
    events = list(agent_loop._run_turn([], default_config(), "host", db, host, max_rounds=5))
    return events, requests


def _said(events: list[dict]) -> str:
    return "".join(e["text"] for e in events if e["type"] == "delta" and e.get("role") == "text")


HANDED_OVER = {"ok": True, "result": {"ok": True, "ends_turn": True, "say": "", "working": "api, ui"}}


def _with(say: str) -> dict:
    return {"ok": True, "result": {**HANDED_OVER["result"], "say": say}}


class TestTheTurnEndsOnTheCall:
    def test_no_further_request_is_made(self, db: Path, monkeypatch):
        events, requests = _turn(db, monkeypatch, _with("api and ui are on it."))
        assert len(requests) == 1, "the turn went on after handing over"
        assert [e["type"] for e in events if e["type"] == "tool_result"] == ["tool_result"]

    def test_it_closes_on_what_he_said_to_tell_his_person(self, db: Path, monkeypatch):
        events, _ = _turn(db, monkeypatch, _with("api and ui are on it."))
        assert _said(events) == "api and ui are on it."
        assert events[-1] == {"type": "delta", "role": "text", "text": "api and ui are on it."}

    def test_words_written_beside_the_call_are_the_reply(self, db: Path, monkeypatch):
        """Already streamed, so nothing is added — and nothing is said twice."""
        events, requests = _turn(db, monkeypatch, HANDED_OVER, beside="Two agents are on it.")
        assert len(requests) == 1
        assert _said(events) == "Two agents are on it."

    def test_with_neither_it_says_who_is_working(self, db: Path, monkeypatch):
        """Not silence, and not a second request made only to get a sentence out of him."""
        events, requests = _turn(db, monkeypatch, HANDED_OVER)
        assert len(requests) == 1
        assert _said(events) == "Working on it: api, ui. I'll pick this up when they report."

    def test_an_error_does_not_end_a_turn(self, db: Path, monkeypatch):
        events, requests = _turn(db, monkeypatch, {"ok": False, "error": "no such agent"})
        assert len(requests) == 2 and _said(events) == ""

    def test_a_wait_that_came_back_with_something_carries_on(self, db: Path, monkeypatch):
        """Mail, or something the person said: there is work on the desk, so the turn keeps going."""
        arrived = {"ok": True, "result": {"ok": True, "arrived": "report from api — it is below."}}
        _, requests = _turn(db, monkeypatch, arrived)
        assert len(requests) == 2

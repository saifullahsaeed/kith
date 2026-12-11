"""A turn that only repeats a call it has been refused ends, instead of spinning until the money runs out.

The repeat guard refuses the third identical call with nothing changed in between, but it never
ended a turn: on 2026-10-14 one turn made 146 identical calls, each refused. The round cap was
the only thing that stopped it, and since 2026-12-04 there is no round cap — the spending limit
is the brake. A limit in dollars is the wrong way to stop a loop that is visibly going nowhere,
so three rounds in a row of nothing but refused repeats end the turn, saying why.
"""

from __future__ import annotations

from pathlib import Path

from kith import tools
from kith.config import default_config
from kith.services import agent_loop


def _same_call() -> dict:
    return {
        "content": "",
        "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": '{"paths": ["x.md"]}'}}],
        "stats": {"finishReason": "tool_calls"},
    }


def _run(responses, monkeypatch, db: Path) -> tuple[list[dict], list[int]]:
    sent: list[int] = []

    def fake(convo, config, host, tools=None, tool_choice="auto", routing=None):
        sent.append(len(convo))
        yield dict(responses(len(sent)), type="turn")

    monkeypatch.setattr(agent_loop, "_stream_once", fake)
    monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)
    events = list(
        agent_loop._run_turn(
            [{"role": "user", "content": "read it"}],
            default_config(),
            "host",
            db,
            tools.host(db, language_server=False),
            max_rounds=50,
        )
    )
    return events, sent


def test_three_rounds_of_refused_repeats_end_the_turn(monkeypatch, db: Path):
    events, sent = _run(lambda n: _same_call(), monkeypatch, db)

    # Two real runs, then three refused rounds — and no fifty.
    assert len(sent) == 5
    errors = [e for e in events if e["type"] == "error"]
    assert errors and "same call" in errors[-1]["message"]


def test_a_refused_repeat_followed_by_something_new_carries_on(monkeypatch, db: Path):
    def responses(n: int) -> dict:
        if n <= 4:
            return _same_call()
        if n == 5:
            return {
                "content": "",
                "tool_calls": [
                    {"id": "c2", "function": {"name": "read_file", "arguments": '{"paths": ["y.md"]}'}}
                ],
                "stats": {"finishReason": "tool_calls"},
            }
        return {"content": "done", "tool_calls": [], "stats": {"finishReason": "stop"}}

    events, sent = _run(responses, monkeypatch, db)

    assert len(sent) == 6
    assert not [e for e in events if e["type"] == "error"]


def test_a_turn_that_keeps_working_has_no_round_cap(monkeypatch, db: Path):
    """Neither OpenCode nor Claude Code caps a turn's rounds, and since 2026-12-04 neither does
    Kith: a turn making progress runs until it answers. No "you're near the end of your budget"
    directive, no narrowed tools, no forced final answer."""
    sent: list[int] = []
    offered: list[int] = []
    directives: list[str] = []

    def fake(convo, config, host, tools=None, tool_choice="auto", routing=None):
        sent.append(len(convo))
        offered.append(len(tools or []))
        n = len(sent)
        if n <= 150:
            yield {
                "type": "turn",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{n}",
                        "function": {"name": "read_file", "arguments": f'{{"paths": ["f{n}.md"]}}'},
                    }
                ],
                "stats": {"finishReason": "tool_calls"},
            }
        else:
            yield {"type": "turn", "content": "all done", "tool_calls": [], "stats": {"finishReason": "stop"}}

    monkeypatch.setattr(agent_loop, "_stream_once", fake)
    monkeypatch.setattr(agent_loop.time, "sleep", lambda _s: None)
    events = list(
        agent_loop._run_turn(
            [{"role": "user", "content": "read them all"}],
            default_config(),
            "host",
            db,
            tools.host(db, language_server=False),
        )
    )
    directives = [e["text"] for e in events if e["type"] == "directive"]

    assert len(sent) == 151
    assert not [e for e in events if e["type"] == "error"]
    assert not [d for d in directives if "budget" in d]
    assert len(set(offered)) == 1, "the toolset never narrowed"

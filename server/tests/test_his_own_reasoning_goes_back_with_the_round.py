"""What the model reasoned in a round goes back to it with that round, every time it is sent again.

The engine-sim conversation of 2026-12-04 died five times the same way: minimax-m4 spent a whole
round, 64,000 tokens and eleven minutes, reasoning, and was cut off before it wrote anything. The
cause was here. OpenRouter streams a model's reasoning as `reasoning_details` and says to pass the
whole block back on the assistant message; DeepSeek's own docs say the same for any request with
tools. Kith kept only `reasoning.encrypted` (Gemini's thought signatures) and dropped every
`reasoning.text` detail, so each round minimax was handed a history of actions with none of the
thinking behind them, and planned the whole job again from nothing.

Measured on the exact request that died (2 runs each, capped at 24,000 tokens): sent as Kith sent
it, both runs reasoned to the cap and did nothing; with the earlier rounds' reasoning put back,
both called `write_file` after 14,525 and 18,971 tokens.

So the round's reasoning rides on its first tool call — the way the encrypted signature already
did — through the live loop, into the transcript, and back out of the replay, byte for byte the
same, so the next turn's prompt still matches the cache.
"""

from __future__ import annotations

import json
from pathlib import Path

from kith import tools
from kith.config import default_config
from kith.domain.chat import Config
from kith.services import agent_loop

THOUGHT = [
    {"type": "reasoning.text", "text": "Plan: write ", "format": "unknown", "index": 0},
    {"type": "reasoning.text", "text": "src/a.ts first.", "format": "unknown", "index": 0},
]
MERGED = {"type": "reasoning.text", "text": "Plan: write src/a.ts first.", "format": "unknown", "index": 0}


def _stream(lines: list[str]):
    class FakeResp:
        status_code = 200
        encoding = "utf-8"
        text = ""

        def iter_lines(self, decode_unicode=True):
            return iter(lines)

        def close(self):
            pass

    return FakeResp()


def _chunk(delta: dict, finish: str | None = None) -> str:
    choice: dict = {"delta": delta}
    if finish:
        choice["finish_reason"] = finish
        choice["native_finish_reason"] = finish
    return "data: " + json.dumps({"id": "gen-1", "choices": [choice]})


def _minimax_round() -> list[str]:
    """Reasoning streamed as two `reasoning.text` details (with the plain `reasoning` beside them,
    as OpenRouter sends both), then two tool calls."""
    return [
        _chunk({"reasoning": THOUGHT[0]["text"], "reasoning_details": [THOUGHT[0]]}),
        _chunk({"reasoning": THOUGHT[1]["text"], "reasoning_details": [THOUGHT[1]]}),
        _chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "up_1",
                        "type": "function",
                        "function": {"name": "list_tasks", "arguments": "{}"},
                    },
                    {
                        "index": 1,
                        "id": "up_2",
                        "type": "function",
                        "function": {"name": "list_projects", "arguments": "{}"},
                    },
                ]
            }
        ),
        _chunk({}, finish="tool_calls"),
        "data: [DONE]",
    ]


def _config() -> Config:
    return Config(
        model="minimax/minimax-m4",
        num_ctx=0,
        num_predict=0,
        system="",
        think=True,
        base_url="https://openrouter.ai/api/v1",
        api_key="k",
    )


class TestTheTransportKeepsIt:
    def test_the_rounds_reasoning_is_merged_onto_its_first_call(self, monkeypatch):
        from kith.llm import openai_compat

        monkeypatch.setattr(openai_compat.requests, "post", lambda *a, **k: _stream(_minimax_round()))

        turn = next(
            e
            for e in openai_compat.stream_once([{"role": "user", "content": "go"}], _config())
            if e["type"] == "turn"
        )

        assert turn["tool_calls"][0]["reasoning"] == [MERGED]
        assert "reasoning" not in turn["tool_calls"][1]

    def test_a_signature_that_arrives_after_the_text_stays_with_it(self, monkeypatch):
        """Anthropic's thinking comes as text, then the signature for that block — both must go
        back unchanged, or the provider refuses the request."""
        from kith.llm import openai_compat

        lines = [
            _chunk(
                {
                    "reasoning_details": [
                        {
                            "type": "reasoning.text",
                            "text": "Think",
                            "format": "anthropic-claude-v1",
                            "index": 0,
                        }
                    ]
                }
            ),
            _chunk(
                {
                    "reasoning_details": [
                        {
                            "type": "reasoning.text",
                            "signature": "SIG",
                            "format": "anthropic-claude-v1",
                            "index": 0,
                        }
                    ]
                }
            ),
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "u",
                            "type": "function",
                            "function": {"name": "list_tasks", "arguments": "{}"},
                        }
                    ]
                }
            ),
            _chunk({}, finish="tool_calls"),
            "data: [DONE]",
        ]
        monkeypatch.setattr(openai_compat.requests, "post", lambda *a, **k: _stream(lines))

        turn = next(
            e
            for e in openai_compat.stream_once([{"role": "user", "content": "go"}], _config())
            if e["type"] == "turn"
        )

        assert turn["tool_calls"][0]["reasoning"] == [
            {
                "type": "reasoning.text",
                "text": "Think",
                "signature": "SIG",
                "format": "anthropic-claude-v1",
                "index": 0,
            }
        ]

    def test_a_round_that_only_speaks_carries_nothing_extra(self, monkeypatch):
        from kith.llm import openai_compat

        lines = [
            _chunk({"reasoning_details": [THOUGHT[0]]}),
            _chunk({"content": "Done."}),
            _chunk({}, finish="stop"),
            "data: [DONE]",
        ]
        monkeypatch.setattr(openai_compat.requests, "post", lambda *a, **k: _stream(lines))

        turn = next(
            e
            for e in openai_compat.stream_once([{"role": "user", "content": "go"}], _config())
            if e["type"] == "turn"
        )

        assert turn["tool_calls"] == [] and turn["content"] == "Done."


class TestItGoesBackEveryTime:
    def test_the_next_round_and_the_next_turn_send_it_back_byte_for_byte(self, db: Path, monkeypatch):
        from kith.api.routes.chat import _FOR_THE_MODEL, _readable, _record_present, _Recorder
        from kith.llm import openai_compat
        from kith.services import conversations
        from kith.services.turn import prompt as turn_prompt

        monkeypatch.setattr(openai_compat.requests, "post", lambda *a, **k: _stream(_minimax_round()))
        parsed = next(
            e
            for e in openai_compat.stream_once([{"role": "user", "content": "go"}], _config())
            if e["type"] == "turn"
        )

        monkeypatch.setattr(turn_prompt, "AGENT_DB_PATH", db)
        cid = conversations.start(db, "minimax chat")["id"]
        conversations.record(db, cid, "user", "build it")
        msgs = turn_prompt._build_messages(conversations.full_messages(cid), default_config(), cid)
        _record_present(cid, msgs)

        sent: list[list[dict]] = []
        step = [0]

        def scripted(convo, cfg, host, tools=None, tool_choice="auto", routing=None):
            sent.append(json.loads(json.dumps(openai_compat._to_openai(convo))))
            step[0] += 1
            if step[0] == 1:
                yield dict(parsed, type="turn")
            else:
                yield {"type": "turn", "content": "all done", "tool_calls": [], "stats": None}

        monkeypatch.setattr(agent_loop, "_stream_once", scripted)
        recorder = _Recorder(cid)
        streamed = []
        for event in agent_loop._run_turn(
            msgs,
            default_config(),
            "host",
            db,
            tools.host(db, language_server=False),
            max_rounds=6,
        ):
            kept = {k: event[k] for k in _FOR_THE_MODEL if event.get(k)}
            clean = _readable(event)
            recorder.saw({**clean, **kept})
            streamed.append(clean)
        recorder.finish()

        # The window is not sent the bulk of it on every call card.
        assert all("reasoning" not in e for e in streamed if e["type"] == "tool_call")

        # The second request of the turn carries the first round's reasoning, on its first call.
        calling = [m for m in sent[1] if m["role"] == "assistant" and m.get("tool_calls")]
        assert calling[0]["reasoning_details"] == [MERGED]
        assert "reasoning_details" not in calling[1]

        # And the next turn, rebuilt from the transcript, sends exactly what this one sent.
        conversations.record(db, cid, "user", "anything else?")
        again = openai_compat._to_openai(
            turn_prompt._build_messages(conversations.full_messages(cid), default_config(), cid)
        )
        for index, message in enumerate(sent[1]):
            assert again[index] == message, f"replay differs at message {index}"

    def test_text_goes_before_the_encrypted_signature_on_the_same_call(self):
        from kith.llm import openai_compat

        signature = {"type": "reasoning.encrypted", "data": "BLOB", "format": "google-gemini-v1", "index": 0}
        wire = openai_compat._to_openai(
            [
                {"role": "user", "content": "go"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "function": {"name": "list_tasks", "arguments": {}},
                            "reasoning": [MERGED],
                            "thought_signature": signature,
                        }
                    ],
                },
                {"role": "tool", "content": "[]"},
            ]
        )

        call_id = wire[1]["tool_calls"][0]["id"]
        assert wire[1]["reasoning_details"] == [MERGED, {**signature, "id": call_id}]


class TestOnlyToTheModelThatThoughtIt:
    """Reasoning goes back only to the model that produced it.

    He switches models often, and one model's thinking is not another's: Anthropic and Gemini
    sign theirs and refuse blocks they did not write, and OpenCode replays reasoning only to the
    same model for that reason.
    """

    def _calling(self, model: str) -> list[dict]:
        return [
            {"role": "user", "content": "go"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {"name": "list_tasks", "arguments": {}},
                        "reasoning": [MERGED],
                        "reasoning_model": model,
                    }
                ],
            },
            {"role": "tool", "content": "[]"},
        ]

    def test_the_same_model_gets_it_back(self):
        from kith.llm import openai_compat

        wire = openai_compat._to_openai(self._calling("minimax/minimax-m4"), model="minimax/minimax-m4")
        assert wire[1]["reasoning_details"] == [MERGED]

    def test_another_model_does_not(self):
        from kith.llm import openai_compat

        wire = openai_compat._to_openai(self._calling("minimax/minimax-m4"), model="google/gemini-4-carbon")
        assert "reasoning_details" not in wire[1]

    def test_the_transport_records_which_model_it_was(self, monkeypatch):
        from kith.llm import openai_compat

        monkeypatch.setattr(openai_compat.requests, "post", lambda *a, **k: _stream(_minimax_round()))
        turn = next(
            e
            for e in openai_compat.stream_once([{"role": "user", "content": "go"}], _config())
            if e["type"] == "turn"
        )
        assert turn["tool_calls"][0]["reasoning_model"] == "minimax/minimax-m4"


class TestTheFinalReplyKeepsItsThinkingToo:
    """A turn's last round — the plain answer — goes back with its reasoning on later turns, as
    MiniMax's guide and OpenCode both do. It is the thinking behind what he concluded, and the
    next turn starts from that conclusion."""

    def _final_round(self) -> list[str]:
        return [
            _chunk(
                {
                    "reasoning": "So the answer is 42.",
                    "reasoning_details": [dict(THOUGHT[0], text="So the answer is 42.")],
                }
            ),
            _chunk({"content": "It is 42."}),
            _chunk({}, finish="stop"),
            "data: [DONE]",
        ]

    def test_the_transport_hands_it_over_with_the_answer(self, monkeypatch):
        from kith.llm import openai_compat

        monkeypatch.setattr(openai_compat.requests, "post", lambda *a, **k: _stream(self._final_round()))
        turn = next(
            e
            for e in openai_compat.stream_once([{"role": "user", "content": "go"}], _config())
            if e["type"] == "turn"
        )
        assert turn["tool_calls"] == []
        assert turn["reasoning"] == [dict(THOUGHT[0], text="So the answer is 42.")]
        assert turn["reasoning_model"] == "minimax/minimax-m4"

    def test_the_next_turn_sends_it_on_the_answer_and_only_to_that_model(self, db: Path, monkeypatch):
        from kith.api.routes.chat import _FOR_THE_MODEL, _readable, _Recorder
        from kith.llm import openai_compat
        from kith.services import conversations
        from kith.services.turn import prompt as turn_prompt

        monkeypatch.setattr(openai_compat.requests, "post", lambda *a, **k: _stream(self._final_round()))
        final = next(
            e
            for e in openai_compat.stream_once([{"role": "user", "content": "go"}], _config())
            if e["type"] == "turn"
        )
        monkeypatch.setattr(turn_prompt, "AGENT_DB_PATH", db)
        cid = conversations.start(db, "final reasoning")["id"]
        conversations.record(db, cid, "user", "what is it?")
        msgs = turn_prompt._build_messages(conversations.full_messages(cid), default_config(), cid)

        monkeypatch.setattr(agent_loop, "_stream_once", lambda *a, **k: iter([dict(final, type="turn")]))
        recorder = _Recorder(cid)
        for event in agent_loop._run_turn(
            msgs, default_config(), "host", db, tools.host(db, language_server=False), max_rounds=3
        ):
            if event.get("type") == "kept_reasoning":
                recorder.saw(event)
                continue
            kept = {k: event[k] for k in _FOR_THE_MODEL if event.get(k)}
            recorder.saw({**_readable(event), **kept})
        recorder.finish()
        conversations.record(db, cid, "assistant", "It is 42.")
        conversations.record(db, cid, "user", "and then?")

        replayed = conversations.full_messages(cid)
        same = openai_compat._to_openai(replayed, model="minimax/minimax-m4")
        other = openai_compat._to_openai(replayed, model="google/gemini-4-carbon")
        answer_same = next(m for m in same if m["role"] == "assistant")
        answer_other = next(m for m in other if m["role"] == "assistant")

        assert answer_same["reasoning_details"] == [dict(THOUGHT[0], text="So the answer is 42.")]
        assert "reasoning_details" not in answer_other

"""One round on another host does not hold up every round after it.

2026-12-23: the pinned host was busy, so the round's last attempt let another one answer. Gemini
seals its thinking so that only the host that wrote it can read it, and the next request, locked to
the pin again, carried it. It was refused, twice, before the last attempt let the other host answer
again, and so on for every round of the chat: slower, at twice the price, and never back on the pin.
The words of the refusal hold "reasoning", so it was also sent again with thinking turned off.
"""

from __future__ import annotations

import json

import pytest

from kith.domain.chat import Config, Routing
from kith.llm import openai_compat

SEALED = {"type": "reasoning.encrypted", "data": "c2VhbGVk", "format": "google-gemini-v1", "index": 0}
REFUSED = (
    '{"error":{"message":"Your request contains encrypted reasoning or compaction content that can only '
    "be processed by the provider that created it (google-vertex/global), but your request's provider.order "
    'preference with allow_fallbacks disabled excludes that provider.","code":400}}'
)
CONFIG = Config(
    model="google/gemini-helium",
    num_ctx=0,
    num_predict=0,
    system="",
    think=True,
    effort="max",
    base_url="https://openrouter.ai/api/v1",
    api_key="k",
)
PIN = Routing(pinned="google-ai-studio/flex", strict=True)
RELEASED = Routing(pinned="google-ai-studio/flex")


class _Answer:
    encoding = "utf-8"

    def __init__(self, status: int, text: str = "", provider: str = "Google AI Studio"):
        self.status_code, self.text = status, text
        call = {"index": 0, "id": "up_1", "function": {"name": "list_tasks", "arguments": "{}"}}
        delta = {"reasoning_details": [{**SEALED, "id": "up_1"}], "tool_calls": [call]}
        first = {"id": "gen-1", "provider": provider, "choices": [{"delta": delta}]}
        last = {"provider": provider, "choices": [{"delta": {}, "finish_reason": "tool_calls"}]}
        self._lines = [f"data: {json.dumps(one)}" for one in (first, last)] + ["data: [DONE]"]

    def iter_lines(self, decode_unicode=True):
        return iter(self._lines)

    def close(self):
        pass


@pytest.fixture
def sends(monkeypatch):
    """Answers in order, and the payloads that were sent for them."""

    def ready(*answers: _Answer) -> list[dict]:
        sent: list[dict] = []

        def post(_url, payload, _headers):
            sent.append(json.loads(json.dumps(payload)))
            return answers[min(len(sent), len(answers)) - 1]

        monkeypatch.setattr(openai_compat, "_post", post)
        return sent

    return ready


def _asks(routing: Routing) -> dict:
    said = {"role": "assistant", "content": "", "tool_calls": [_call()]}
    convo = [{"role": "user", "content": "go"}, said, {"role": "tool", "content": "none"}]
    return list(openai_compat.stream_once(convo, CONFIG, routing=routing))[-1]


def _call() -> dict:
    thought = [{"type": "reasoning.text", "text": "Look first.", "index": 0}]
    return {
        "function": {"name": "list_tasks", "arguments": "{}"},
        "thought_signature": SEALED,
        "reasoning": thought,
        "reasoning_model": CONFIG.model,
    }


def _kinds(payload: dict) -> list[str]:
    return [one["type"] for m in payload["messages"] for one in m.get("reasoning_details") or []]


def test_refused_for_it_the_request_goes_again_without_it_and_still_thinks(sends):
    sent = sends(_Answer(400, REFUSED), _Answer(200))
    assert _asks(PIN)["type"] == "turn"
    assert len(sent) == 2
    assert _kinds(sent[0]) == ["reasoning.text", "reasoning.encrypted"]
    assert _kinds(sent[1]) == ["reasoning.text"], "what anyone can read still goes back"
    assert sent[1]["reasoning"] == sent[0]["reasoning"] and sent[1]["provider"] == sent[0]["provider"]


def test_refused_again_it_fails_and_is_not_sent_with_thinking_off(sends):
    sent = sends(_Answer(400, REFUSED))
    assert _asks(PIN)["type"] == "error"
    assert len(sent) == 2 and all("reasoning" in one for one in sent)


def test_what_another_host_sealed_is_not_kept(sends):
    """So the next round, back on the pin, is not refused at all."""
    sends(_Answer(200, provider="Google"))
    assert "thought_signature" not in _asks(RELEASED)["tool_calls"][0]


def test_what_the_pinned_host_sealed_is_kept(sends):
    sends(_Answer(200))
    assert _asks(RELEASED)["tool_calls"][0]["thought_signature"]["data"] == SEALED["data"]
    assert "thought_signature" in _asks(PIN)["tool_calls"][0]


def test_with_no_pin_whoever_answers_is_kept(sends):
    sends(_Answer(200, provider="Google"))
    assert "thought_signature" in _asks(Routing())["tool_calls"][0]

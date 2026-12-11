"""The effort setting reaches the model as a level it accepts.

It was sent as a token budget (`reasoning.max_tokens`) whenever there was an answer cap, and three
things were wrong with that, all measured on 2026-12-04:

* medium, high and max all became the same 32,768-token budget, so the setting did nothing past
  "low";
* minimax-m4 ignores a budget entirely — it reasoned 14k and 24k tokens against an 8,000 one;
* the levels each model accepts differ, and OpenRouter publishes them: Gemini 4 takes
  high/medium/low, DeepSeek v4.1 max/high/low/none, GLM 5.4 max/high/low. "medium" is not a
  level DeepSeek has.

So effort goes as `reasoning.effort` — OpenRouter's documented control, which it translates for
each provider, and what OpenCode's per-model variants send — moved to the nearest level the model
lists. A blank effort still means "reasoning on, the model decides", unchanged.
"""

from __future__ import annotations

from typing import Any

import pytest

from kith.domain.chat import Config
from kith.llm import openai_compat
from kith.llm.openai_compat import _nearest_effort, _reasoning_options


def _config(**over) -> Config:
    base: dict[str, Any] = dict(
        model="x/y",
        num_ctx=0,
        num_predict=32_000,
        system="",
        think=True,
        base_url="https://openrouter.ai/api/v1",
        api_key="k",
    )
    base.update(over)
    return Config(**base)


class TestTheSpelling:
    @pytest.mark.parametrize("level", ["low", "medium", "high", "max"])
    def test_a_capped_turn_sends_the_level_not_a_budget(self, level):
        assert _reasoning_options(_config(effort=level)) == {"reasoning": {"effort": level}}

    def test_blank_still_means_on_and_the_model_decides(self):
        assert _reasoning_options(_config(effort="")) == {"reasoning": {"enabled": True}}


class TestTheLevelTheModelHas:
    def test_a_level_the_model_lists_goes_as_it_is(self):
        assert _nearest_effort("medium", ("high", "medium", "low")) == "medium"

    def test_medium_on_a_model_without_it_goes_up_to_the_next(self):
        assert _nearest_effort("medium", ("max", "high", "low", "none")) == "high"

    def test_max_on_a_model_that_stops_at_high_is_high(self):
        assert _nearest_effort("max", ("high", "medium", "low")) == "high"

    def test_with_nothing_published_it_goes_as_asked(self):
        assert _nearest_effort("medium", ()) == "medium"

    def test_the_options_use_what_the_model_lists(self):
        options = _reasoning_options(_config(effort="medium"), supported=("max", "high", "low", "none"))
        assert options == {"reasoning": {"effort": "high"}}


class TestWhereTheListComesFrom:
    def test_it_is_read_from_the_catalogue_once_and_by_id(self, monkeypatch):
        fetched: list[str] = []

        def fake_catalogue(base_url: str) -> dict[str, tuple[str, ...]]:
            fetched.append(base_url)
            return {"deepseek/deepseek-v4.1-flash": ("max", "high", "low", "none")}

        monkeypatch.setattr(openai_compat, "_fetch_efforts", fake_catalogue)
        monkeypatch.setattr(openai_compat, "_efforts", None)

        config = _config(model="deepseek/deepseek-v4.1-flash")
        assert openai_compat._supported_efforts(config) == ("max", "high", "low", "none")
        assert openai_compat._supported_efforts(config) == ("max", "high", "low", "none")
        assert len(fetched) == 1

    def test_a_variant_suffix_finds_its_model(self, monkeypatch):
        monkeypatch.setattr(openai_compat, "_fetch_efforts", lambda url: {"a/b": ("high", "low")})
        monkeypatch.setattr(openai_compat, "_efforts", None)
        assert openai_compat._supported_efforts(_config(model="a/b:batch")) == ("high", "low")

    def test_a_catalogue_that_cannot_be_read_costs_nothing(self, monkeypatch):
        def broken(url):
            raise OSError("offline")

        monkeypatch.setattr(openai_compat, "_fetch_efforts", broken)
        monkeypatch.setattr(openai_compat, "_efforts", None)
        assert openai_compat._supported_efforts(_config()) == ()

    def test_only_openrouter_is_asked(self, monkeypatch):
        monkeypatch.setattr(openai_compat, "_fetch_efforts", lambda url: pytest.fail("asked"))
        monkeypatch.setattr(openai_compat, "_efforts", None)
        assert openai_compat._supported_efforts(_config(base_url="https://api.openai.com/v1")) == ()

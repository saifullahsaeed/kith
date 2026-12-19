"""The OpenRouter provider, against canned catalogue entries.

Nothing is exercised over the network here — that would test OpenRouter's uptime.
What matters is the translation: catalogue entries into something a picker can rank,
and the shapes that have to be got right because they are easy to get wrong quietly.
"""

from __future__ import annotations

import pytest

from kith.domain.connection import Connection
from kith.services.connections.providers.openrouter import (
    OpenRouterProvider,
    _per_million,
    _to_model_info,
)


def entry(
    mid: str = "vendor/model",
    prompt: str = "0.000005",
    completion: str = "0.000025",
    context: int = 200_000,
    params: tuple[str, ...] = ("tools", "temperature"),
    benchmarks: object = None,
    hugging_face_id: str | None = None,
    expiration_date: str | None = None,
    created: object = 1784912544,
    description: str = "A model.",
    knowledge_cutoff: str = "2026-02-16",
    max_output: int | None = None,
    **extra: object,
) -> dict:
    """One catalogue entry, as the JSON the API answers with."""
    return {
        "id": mid,
        "name": f"Vendor: {mid}",
        "pricing": {"prompt": prompt, "completion": completion},
        "context_length": context,
        "top_provider": {"max_completion_tokens": max_output},
        "supported_parameters": list(params),
        "benchmarks": benchmarks,
        "hugging_face_id": hugging_face_id,
        "expiration_date": expiration_date,
        "created": created,
        "description": description,
        "knowledge_cutoff": knowledge_cutoff,
        **extra,
    }


def listing(monkeypatch, entries: list[dict]) -> list:
    """What `list_models` makes of a catalogue, without the network."""
    monkeypatch.setattr(OpenRouterProvider, "_catalogue", lambda self, connection: entries)
    return OpenRouterProvider().list_models(Connection.openrouter(api_key="k"))


class TestPricing:
    def test_per_token_strings_become_dollars_per_million(self):
        assert _per_million("0.000005") == 5.0
        assert _per_million("0.00000003") == 0.03

    def test_dynamic_pricing_is_unknown_not_negative(self):
        # OpenRouter encodes "it depends" as -1 per token for its routing models.
        # Passed through, that becomes -$1,000,000/Mtok and sorts first everywhere.
        assert _per_million("-1") is None

    def test_free_is_zero_and_missing_is_none(self):
        assert _per_million("0") == 0.0
        assert _per_million(None) is None
        assert _per_million("not a number") is None


class TestBenchmarks:
    def test_every_published_index_is_kept_under_its_own_name(self):
        """Whatever is there, not a list of names expected to be there.

        The names have changed once: two indices the picker ranked on went null and a
        dozen new ones appeared, and reading only the two it knew blanked the page.
        """
        block = {
            "artificial_analysis": {
                "intelligence_index": 65,
                "coding_agent_index": 58,
                "engineering_index": 73,
                "something_new_index": 12,
            }
        }
        model = _to_model_info(entry(benchmarks=block))
        assert model.scores == {
            "intelligence": 65.0,
            "coding_agent": 58.0,
            "engineering": 73.0,
            "something_new": 12.0,
        }
        assert (model.intelligence, model.coding) == (65.0, 58.0)

    def test_an_unmeasured_index_is_absent_not_zero(self):
        # Zero would rank it last among scored models rather than as unknown, which
        # is a claim the catalogue never made.
        block = {"artificial_analysis": {"intelligence_index": 38, "coding_agent_index": None}}
        model = _to_model_info(entry(benchmarks=block))
        assert "coding_agent" not in model.scores
        assert model.coding is None

    def test_an_unmeasured_model_has_no_scores(self):
        assert _to_model_info(entry(benchmarks=None)).scores == {}
        assert _to_model_info(entry(benchmarks={})).scores == {}
        assert _to_model_info(entry(benchmarks={"artificial_analysis": None})).intelligence is None

    def test_an_alias_borrows_the_scores_of_the_model_it_names(self, monkeypatch):
        """`~vendor/x-latest` is a name, not a model: nobody benchmarks it."""
        scored = {"artificial_analysis": {"intelligence_index": 65}}
        models = listing(
            monkeypatch,
            [
                entry("~vendor/x-latest", alias_target={"slug": "vendor/x-2", "name": "X 2"}),
                entry("vendor/x-2", benchmarks=scored),
            ],
        )
        alias = models[0]
        assert alias.alias_of == "vendor/x-2"
        assert alias.intelligence == 65.0
        # Borrowed, so never the thing recommended — the target is in the list itself.
        assert not alias.is_recommendable
        assert models[1].is_recommendable


class TestCost:
    def test_a_turn_is_priced_at_the_cache_rate_and_weighted_to_output(self):
        # $5 in, $25 out, $0.50 cached: (0.5 + 4 x 25) / 5. Quoting the $5 is how the
        # dearest model in a list comes to look like the cheapest.
        priced = entry(prompt="0.000005", completion="0.000025")
        priced["pricing"]["input_cache_read"] = "0.0000005"
        assert _to_model_info(priced).turn_cost == 20.1

    def test_no_cache_price_falls_back_to_input(self):
        assert _to_model_info(entry(prompt="0.000005", completion="0.000025")).turn_cost == 21.0

    def test_free_and_unpriced_models_have_no_value(self):
        scored = {"artificial_analysis": {"intelligence_index": 40}}
        free = _to_model_info(entry(prompt="0", completion="0", benchmarks=scored))
        dynamic = _to_model_info(entry(prompt="-1", completion="-1", benchmarks=scored))
        assert free.turn_cost is None and free.value is None
        assert dynamic.turn_cost is None and dynamic.value is None

    def test_value_is_intelligence_per_dollar_of_a_turn(self):
        scored = {"artificial_analysis": {"intelligence_index": 42}}
        model = _to_model_info(entry(prompt="0.000005", completion="0.000025", benchmarks=scored))
        assert model.value == pytest.approx(2.0)


class TestTranslation:
    def test_published_weights_are_what_the_provider_says_they_are(self):
        assert _to_model_info(entry(is_open_weight=True)).open_weights
        # The older way of saying the same thing, still honoured.
        assert _to_model_info(entry(hugging_face_id="deepseek-ai/V4")).open_weights
        assert not _to_model_info(entry(hugging_face_id=None, is_open_weight=False)).open_weights

    def test_tool_support_comes_from_supported_parameters(self):
        assert _to_model_info(entry(params=("tools",))).supports_tools is True
        assert _to_model_info(entry(params=("temperature",))).supports_tools is False

    def test_a_withdrawal_date_is_carried_through(self):
        model = _to_model_info(entry(expiration_date="2026-08-10"))
        assert model.retires_on == "2026-08-10"
        # And that alone stops it being recommended.
        assert not model.is_recommendable


class TestWhatThePickerShows:
    """The fields the picker needs to answer a question without sending you elsewhere.

    All of these were already arriving in the catalogue and being dropped on the floor —
    the model list carried one score, a context length and two prices, so "which of these
    should I try today" was a question you had to leave the app to answer. The point of
    reading them is that nobody has to.
    """

    def test_the_best_arena_placing_is_the_one_kept(self):
        """First at data visualisation and fortieth at gamedev is worth knowing;
        the average of the two says neither thing."""
        block = {
            "design_arena": [
                {"arena": "models", "category": "gamedev", "elo": 1100.0, "rank": 40, "win_rate": 41.0},
                {"arena": "models", "category": "dataviz", "elo": 1383.0, "rank": 1, "win_rate": 63.9},
            ],
            "artificial_analysis": None,
        }
        model = _to_model_info(entry(benchmarks=block))
        assert model.arena_rank == 1
        assert model.arena_category == "models/dataviz"
        assert model.arena_win_rate == 63.9

    def test_a_model_with_no_placing_says_so(self):
        block = {"design_arena": [], "artificial_analysis": None}
        assert _to_model_info(entry(benchmarks=block)).arena_rank is None
        assert _to_model_info(entry()).public()["arena"] is None

    def test_the_release_timestamp_becomes_a_date(self):
        """1784912544 does not answer "is this new" to anybody.

        Read in UTC, deliberately: a release date that shifted with the reader's
        timezone would have two people disagree about when a model came out, and being
        a day out either side of midnight costs nothing next to that.
        """
        model = _to_model_info(entry(created=1784912544))
        assert model.released_on == "2026-07-24"

    def test_a_broken_timestamp_is_no_date_rather_than_a_crash(self):
        assert _to_model_info(entry(created="whenever")).released_on is None
        assert _to_model_info(entry(created=None)).released_on is None

    def test_the_descriptive_fields_survive_being_absent(self):
        """They are shown around a model rather than ranked on, so a renamed key
        upstream must not take the whole catalogue down with it."""
        bare = {
            "id": "vendor/model",
            "pricing": {"prompt": "0.000005", "completion": "0.000025"},
            "context_length": 200_000,
            "supported_parameters": ["tools"],
        }
        model = _to_model_info(bare)
        assert model.name == "vendor/model"
        assert model.description == ""
        assert model.knowledge_cutoff == ""
        assert model.released_on is None
        assert model.max_output is None

    def test_max_output_is_not_the_context_window(self):
        """The number that stops a long file halfway through, which the context length
        does not tell you."""
        model = _to_model_info(entry(context=1_000_000, max_output=128_000))
        assert model.context == 1_000_000
        assert model.max_output == 128_000


class TestCatalogue:
    def test_batch_only_models_are_dropped_entirely(self, monkeypatch):
        """They 404 on a normal chat call, so listing one is offering a trap.

        Worse than useless: a `:batch` twin is cheaper than the model it duplicates, so
        it reads as the better deal right up until his first message fails.
        """
        listed = [entry("vendor/model"), entry("vendor/model:batch", prompt="0.0000025")]
        assert [m.id for m in listing(monkeypatch, listed)] == ["vendor/model"]

    def test_toolless_models_are_listed_but_flagged(self, monkeypatch):
        # Hiding them turns "this can't do what you need" into "this doesn't exist",
        # and someone searching for a model by name deserves to be told why.
        models = listing(monkeypatch, [entry("vendor/talker", params=())])
        assert len(models) == 1
        assert models[0].supports_tools is False

    def test_the_wire_carries_what_the_picker_ranks_on(self, monkeypatch):
        scored = {"artificial_analysis": {"intelligence_index": 42, "coding_agent_index": 30}}
        sent = listing(monkeypatch, [entry(benchmarks=scored)])[0].public()
        assert (sent["intelligenceIndex"], sent["codingIndex"]) == (42.0, 30.0)
        assert sent["scores"] == {"intelligence": 42.0, "coding_agent": 30.0}
        assert sent["turnCost"] == 21.0
        assert sent["aliasOf"] == ""


class TestClient:
    @pytest.mark.parametrize(
        ("key", "expected"),
        [("", None), ("sk-or-real", "sk-or-real")],
    )
    def test_a_blank_key_becomes_no_credential_at_all(self, key, expected):
        """An empty string is not the same as absent, here.

        Given ``api_key=""`` the SDK builds the header anyway and httpx refuses it
        locally with ``Illegal header value b'Bearer '`` — which would break listing
        the public catalogue before a key exists, the thing that lets the model picker
        fill while someone is still deciding.
        """
        client = OpenRouterProvider._client(Connection.openrouter(api_key=key))
        try:
            security = client.sdk_configuration.security
            # The SDK types this as a callable-or-model union; at runtime it is the model.
            assert security is None or not callable(security)
            assert (security.api_key if security else None) == expected
        finally:
            client.__exit__(None, None, None)

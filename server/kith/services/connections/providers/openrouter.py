"""OpenRouter, through its own SDK.

Everything else here speaks plain OpenAI-compatible HTTP, and OpenRouter does too —
but the parts worth having are the parts that aren't in that surface. Their SDK
exposes them, generated from their OpenAPI spec so it tracks the API:

* the catalogue carries **Artificial Analysis benchmark scores** — a general
  intelligence index and a dozen narrower ones. Measured ability is the one thing price
  does not predict, and it is what lets the model picker recommend by evidence rather
  than by being cheap.
* ``is_open_weight`` says whether the weights are published, which is an exact answer
  to "is this open source" rather than a guess from the name.
* ``expiration_date`` flags models that will stop working on a date nobody chose.
* the credits endpoint gives an account balance, which is a far better thing to show
  someone than the usage figure on their key.

The account calls go through the SDK. **The catalogue does not**, and that is a lesson
rather than a preference. The SDK's models are generated from a spec and keep only the
fields that spec named on the day it was built; anything newer is dropped without a
word. So when OpenRouter stopped filling ``agentic_index`` and ``coding_index`` and
started filling ``coding_agent_index``, ``engineering_index`` and ten more, the picker
received nulls for the two it knew and nothing at all for the rest — and every ranking
and recommendation on the page quietly became "Cheapest" and "Most expensive". Read as
plain JSON, a new index is simply a new key in ``scores``.

The catalogue is public: it lists without a key, which is what lets the picker fill
while someone is still deciding. For the SDK, passing an empty string does *not* work —
it sends a malformed header — hence ``api_key or None`` there.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, ClassVar

import requests
from openrouter import OpenRouter
from openrouter import errors as sdk_errors

from kith.domain.connection import Connection, ModelInfo, ProviderKind, attribution
from kith.services.connections.providers.base import LIST_TIMEOUT, Provider, ProviderError

_CATALOGUE_URL = "https://openrouter.ai/api/v1/models"

#: He reads and writes text. Image and audio models would only be noise in a picker
#: that already runs to hundreds of rows.
_TEXT_ONLY = "text"

#: Sent with every request: it is how OpenRouter attributes traffic, and the polite
#: thing to send. Costs nothing.
_REFERER = "https://github.com/kith"
_TITLE = "Kith"

#: Dropped from the catalogue entirely, not merely left out of the recommendations.
#: These are the 28 ``:batch`` twins of ordinary models, and a normal chat call to one
#: answers::
#:
#:     404 This model is only available through the Batch API.
#:
#: They are also cheaper than their twins, so they look like a bargain right up until
#: nothing works. Every one duplicates a model that is already listed, so nothing is
#: lost by hiding them — unlike ``:free`` or preview variants, which do work and stay
#: searchable.
_BATCH_ONLY_SUFFIX = ":batch"


class OpenRouterProvider(Provider):
    kind: ClassVar[ProviderKind] = ProviderKind.OPENROUTER
    label: ClassVar[str] = "OpenRouter"
    blurb: ClassVar[str] = "One key, hundreds of models. Web search included."
    requires: ClassVar[str] = "An API key from openrouter.ai"
    tradeoff: ClassVar[str] = (
        "The simplest way to give him everything he can do. Search runs through the "
        "same key at about half a cent a search, so he needs nothing else installed."
    )
    signup_url: ClassVar[str] = "https://openrouter.ai/keys"
    #: The catalogue is public, so the picker can be filled before a key exists.
    lists_without_key: ClassVar[bool] = True

    def list_models(self, connection: Connection) -> list[ModelInfo]:
        """The whole catalogue, with every score the provider publishes kept.

        ``supported_parameters`` is deliberately *not* filtered server-side. A model
        that cannot call tools is useless to Kith, but hiding it entirely turns
        "this one can't do what you need" into "this one doesn't exist", and someone
        looking for a model they know the name of deserves to find it and be told why.
        """
        entries = [
            entry
            for entry in self._catalogue(connection)
            if isinstance(entry, dict) and not str(entry.get("id", "")).endswith(_BATCH_ONLY_SUFFIX)
        ]
        return _with_borrowed_scores([_to_model_info(entry) for entry in entries])

    def _catalogue(self, connection: Connection) -> list[dict]:
        """The catalogue as the plain JSON it is — see the module docstring for why."""
        # Who is asking is decided in one place — see `domain.connection.attribution`.
        headers = attribution(_CATALOGUE_URL)
        if connection.api_key:
            headers["Authorization"] = f"Bearer {connection.api_key}"
        try:
            response = requests.get(
                _CATALOGUE_URL,
                params={"output_modalities": _TEXT_ONLY},
                headers=headers,
                timeout=LIST_TIMEOUT,
            )
        except requests.exceptions.RequestException as exc:
            raise ProviderError(f"Couldn't reach OpenRouter. {type(exc).__name__}: {exc}") from exc
        if response.status_code != 200:
            raise ProviderError(self._explain(response))
        try:
            listed = response.json().get("data")
        except (ValueError, AttributeError):
            listed = None
        if not isinstance(listed, list):
            raise ProviderError("OpenRouter answered, but not with a model list.")
        return listed

    def verify_key(self, connection: Connection) -> str:
        """Check the credential, and report what the account can spend.

        ``/models`` is public and answers 200 to a key made of nonsense, so a listing
        that succeeded proves nothing. This call is the one that authenticates.

        The balance comes from the credits endpoint rather than the key's own usage
        counter: "$351.34 left" is what someone wants to know, and "$0.47 used on this
        key" is not the same question.
        """
        with self._client(connection) as client:
            credits = self._call(client.credits.get_credits).data
            free_tier = self._is_free_tier(client)

        remaining = float(credits.total_credits or 0) - float(credits.total_usage or 0)
        note = f"${remaining:,.2f} of credit left"
        if free_tier:
            # Worth saying: the free tier is rate-limited hard enough that he stalls
            # mid-task, which reads as a bug in him rather than a quota.
            return f"Free tier — {note}. Expect rate limits on long tasks."
        return note

    # -- plumbing ------------------------------------------------------------ #

    @staticmethod
    def _client(connection: Connection) -> OpenRouter:
        """A client for this connection. ``None`` rather than ``""`` when keyless:
        the SDK would otherwise send ``Bearer `` and httpx rejects it locally."""
        return OpenRouter(
            api_key=connection.api_key or None,
            http_referer=_REFERER,
            x_open_router_title=_TITLE,
        )

    @staticmethod
    def _call(operation, **kwargs) -> Any:
        """Run an SDK call, turning its exceptions into a sentence worth reading.

        The SDK raises a distinct class per status. Mapping them here keeps every
        provider's failures the same shape, so the UI has one thing to display.
        """
        try:
            return operation(**kwargs)
        except sdk_errors.UnauthorizedResponseError as rejected:
            raise ProviderError(f"That key was rejected. {_message(rejected)}") from None
        except sdk_errors.ForbiddenResponseError as refused:
            raise ProviderError(f"That key isn't allowed to do this. {_message(refused)}") from None
        except sdk_errors.PaymentRequiredResponseError as broke:
            raise ProviderError(
                f"The account is out of credit. {_message(broke)} Top up at openrouter.ai/credits."
            ) from None
        except sdk_errors.TooManyRequestsResponseError as limited:
            raise ProviderError(f"Rate limited by OpenRouter. {_message(limited)}") from None
        except sdk_errors.OpenRouterDefaultError as failed:
            raise ProviderError(f"OpenRouter said no. {_message(failed)}") from None
        except Exception as exc:
            # Anything left is a transport or validation problem — usually no network.
            raise ProviderError(f"Couldn't reach OpenRouter. {type(exc).__name__}: {exc}") from exc

    @staticmethod
    def _is_free_tier(client: OpenRouter) -> bool:
        """A nice-to-have, so its failure must not fail the check that matters."""
        try:
            return bool(client.api_keys.get_current_key_metadata().data.is_free_tier)
        except Exception:
            return False


def _to_model_info(entry: dict) -> ModelInfo:
    """One catalogue entry, flattened to what a picker shows.

    Every read is a ``.get``: these are the fields shown *around* a model, and a
    catalogue that 500s because one optional key was renamed upstream would cost more
    than the field is worth.
    """
    pricing = entry.get("pricing") or {}
    parameters = set(entry.get("supported_parameters") or [])
    identifier = str(entry.get("id", ""))
    return ModelInfo(
        id=identifier,
        name=str(entry.get("name") or identifier),
        prompt_per_mtok=_per_million(pricing.get("prompt")),
        completion_per_mtok=_per_million(pricing.get("completion")),
        # Absent on the providers that cache automatically and charge nothing extra for
        # it, and on the ones that do not cache at all — so None means "not quoted",
        # which the picker shows as nothing rather than as free.
        cache_read_per_mtok=_per_million(pricing.get("input_cache_read")),
        cache_write_per_mtok=_per_million(pricing.get("input_cache_write")),
        web_search_per_call=_number(pricing.get("web_search")),
        context=entry.get("context_length"),
        max_output=(entry.get("top_provider") or {}).get("max_completion_tokens"),
        supports_tools="tools" in parameters,
        scores=_scores(entry),
        alias_of=str((entry.get("alias_target") or {}).get("slug") or ""),
        **_arena(entry),
        description=str(entry.get("description") or "").strip(),
        knowledge_cutoff=str(entry.get("knowledge_cutoff") or ""),
        released_on=_released(entry.get("created")),
        # Published weights. An exact answer, where guessing from the vendor name would
        # be wrong in both directions. The Hugging Face id is the older way of saying it.
        open_weights=bool(entry.get("is_open_weight") or entry.get("hugging_face_id")),
        retires_on=str(entry["expiration_date"]) if entry.get("expiration_date") else None,
        input_modalities=tuple((entry.get("architecture") or {}).get("input_modalities") or ()),
        # `reasoning` and `reasoning_effort` both appear in the wild; either means an
        # effort control does something rather than 400 the request.
        supports_reasoning=bool({"reasoning", "reasoning_effort"} & parameters),
    )


def _scores(entry: dict) -> dict[str, float]:
    """Every Artificial Analysis index this model has, keyed without the ``_index``.

    Whatever is there, not a list of names expected to be there — the names have changed
    once already. Unmeasured indices are left out rather than zeroed: zero would rank a
    model last among the scored instead of as unknown, a claim the catalogue never made.
    """
    block = (entry.get("benchmarks") or {}).get("artificial_analysis")
    if not isinstance(block, dict):
        return {}
    found: dict[str, float] = {}
    for key, raw in block.items():
        score = _number(raw)
        if score is not None:
            found[str(key).removesuffix("_index")] = score
    return found


def _arena(entry: dict) -> dict:
    """This model's best placing in Design Arena, and what it was best at.

    The block is a list of one entry per arena and category — "models/dataviz",
    "agents/webapps" — each with a rank among everything OpenRouter serves. The best of
    them is kept rather than an average: a model that is first at data visualisation and
    fortieth at gamedev is worth knowing about, and averaging says neither thing.

    Unlike the Artificial Analysis indices these are head-to-head results judged by
    people, so they answer a question no index does — not "how does it score" but "which
    one did they prefer".
    """
    entries = (entry.get("benchmarks") or {}).get("design_arena") or []
    ranked = [one for one in entries if isinstance(one, dict) and one.get("rank")]
    if not ranked:
        return {}
    best = min(ranked, key=lambda one: one["rank"])
    return {
        "arena_rank": int(best["rank"]),
        "arena_category": f"{best.get('arena', '')}/{best.get('category', '')}",
        "arena_elo": _number(best.get("elo")),
        "arena_win_rate": _number(best.get("win_rate")),
    }


def _with_borrowed_scores(models: list[ModelInfo]) -> list[ModelInfo]:
    """Give each alias the measurements of the model it points at.

    ``~anthropic/claude-fable-latest`` is a name, not a model: nobody benchmarks it, so
    it arrives with no scores and would sit at the bottom of every ranking while the
    model it *is* sits at the top. Borrowed rather than left blank, and marked as an
    alias so the picker can say whose numbers these are.
    """
    by_id = {model.id: model for model in models}
    out: list[ModelInfo] = []
    for model in models:
        target = by_id.get(model.alias_of) if model.alias_of else None
        if target is None or model.scores:
            out.append(model)
            continue
        out.append(
            replace(
                model,
                scores=target.scores,
                arena_rank=target.arena_rank,
                arena_category=target.arena_category,
                arena_elo=target.arena_elo,
                arena_win_rate=target.arena_win_rate,
            )
        )
    return out


def _released(created: object) -> str | None:
    """The unix timestamp OpenRouter stamps on a model, as a date.

    A date rather than the raw number because the only question asked of it is "is this
    new", and 1784912544 does not answer that to anybody.
    """
    try:
        return datetime.fromtimestamp(float(created), tz=UTC).date().isoformat()  # type: ignore[arg-type]
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _number(raw: object) -> float | None:
    try:
        return float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _per_million(raw: object) -> float | None:
    """Priced per token as a string; people read dollars per million.

    A negative price is OpenRouter's way of saying "it depends" — the routing models
    (``openrouter/auto`` and friends) pick a backend per request, so the cost is not
    knowable up front. Reported as unknown rather than passed through, because ``-1``
    per token becomes -$1,000,000/Mtok and sorts to the top of any cheapest-first list.

    This is the base tier only. Some models price higher above a prompt-length
    threshold; the picker says "from" rather than implying one flat rate.
    """
    try:
        dollars = float(raw) * 1_000_000  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return round(dollars, 4) if dollars >= 0 else None


def _message(error: Exception) -> str:
    """The provider's own words, which beat anything we could write about them."""
    body = getattr(error, "data", None) or getattr(error, "body", None)
    detail = getattr(body, "message", None) if body is not None else None
    return str(detail or error)[:200].strip()

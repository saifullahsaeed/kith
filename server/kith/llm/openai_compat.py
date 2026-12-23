"""Streaming client for any OpenAI-compatible chat endpoint.

Lets Kith think in the cloud (OpenRouter, NVIDIA NIM, OpenAI, DeepSeek, …) instead
of on the local machine, without changing the agent loop. It mirrors
``ollama.stream_once``'s event shape exactly:

- ``{"type": "delta", "role": "reasoning"|"text", "text": str}``
- ``{"type": "turn", "content": str, "tool_calls": list, "stats": {...}}``
- ``{"type": "error", "message": str}``

The agent loop threads tool history in Ollama's shape (tool results keyed by
``tool_name``, arguments as dicts); we translate that to OpenAI's shape
(``tool_call_id`` + string arguments) here, so nothing upstream needs to know
which provider is in use.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from typing import Any

import requests

from kith.domain import connection, endpoints
from kith.domain.chat import Config, Routing
from kith.domain.enums import REASONING_EFFORTS
from kith.kernel import session_context, stopping
from kith.llm import budget, caching
from kith.llm.tool_text import as_text

#: What share of ``max_tokens`` each effort level hands to thinking, from OpenRouter's own
#: documentation: "max" allocates approximately 95% of max_tokens, xhigh 95%, high 80%,
#: medium 50%, low 20%, minimal 10%.
#:
#: This table is the whole bug, so it is worth stating plainly: **effort is not a dial on how
#: hard the model thinks, it is a fraction of the output ceiling** — thinking spends out of it
#: first and the answer gets what is left. Kith sent the answer cap (`num_predict`, 8,192,
#: labelled "Longest single reply") as that ceiling, with effort "max" beside it: a
#: 7,782-token claim on thinking out of 8,192, and the reply left with whatever thinking did
#: not want — as little as 410 tokens — on a turn whose rounds were writing 5,000-6,500-token
#: python scripts. OpenRouter's own docs carry the rule this violates: "max_tokens must be
#: strictly higher than the reasoning budget to ensure there are tokens available for the final
#: response after thinking."
#:
#: Measured, 2026-08-20 21:44-21:50 on `google/gemini-3.7-flash`: two rounds came back with
#: `finish_reason: length` and `responseTokens == reasoningTokens` — the whole response spent
#: thinking, no content and no tool call — and the turn died reporting an empty response and
#: advising a change of model. The model was never the problem.
#:
#: Confirmed against the live provider on 2026-08-21, one prompt asking for a long script, the
#: two payloads side by side:
#:
#:     max_tokens 8,192  + effort max          finish LENGTH  7,612 chars, cut off mid-script
#:     max_tokens 40,960 + reasoning 32,768    finish stop   63,520 chars, whole script
REASONING_SHARE: dict[str, float] = {
    "max": 0.95,
    "xhigh": 0.95,
    "high": 0.80,
    "medium": 0.50,
    "low": 0.20,
    "minimal": 0.10,
    "none": 0.0,
}

#: The share to reserve for when nobody has said how hard to think — `effort` blank and the
#: `think` toggle on, which is what a default install sends. The provider decides the amount
#: and we cannot know it, so the ceiling reserves the middle of the scale: enough that a
#: thinking model cannot eat the answer, not so much that the request stops resembling what
#: was asked for.
_UNSTATED_SHARE = REASONING_SHARE["medium"]

#: The most thinking any one round is given, whatever the arithmetic works out to. Inverting
#: the share table turns a modest answer cap into an enormous budget at the top of the scale —
#: 19x the cap at "max", so 155,648 tokens for an 8,192-token cap — and a budget no model can
#: honour is a request a provider rejects rather than clamps. Gemini's own thinking budgets top
#: out at 24,576-32,768 tokens and Anthropic's are bounded by `max_tokens`, which is what this
#: sits inside, so the highest of those is the honest ceiling on the ceiling.
MAX_THINKING_TOKENS = 32_768

# Optionally pin OpenRouter to one upstream host. Default routing spreads requests
# across ~20 providers, so consecutive rounds land on different (cold) caches and
# prefix caching rarely hits. Pinning a caching-capable host keeps every round on
# the same warm cache. Set e.g. KITH_OR_PROVIDER=DeepInfra ; watch the effect in
# /api/usage → cacheHitRate. Empty = OpenRouter's default routing.


def _body(response) -> str:
    """The response body, or "" if reading it fails.

    A streamed response whose connection dropped raises on `.text`, and a classifier that
    raises while deciding why a request failed turns one failure into two.
    """
    try:
        return response.text
    except requests.exceptions.RequestException:
        return ""


def _retry_after(response) -> float:
    """How many seconds a refusal says to wait before asking again, or 0 when it does not say.

    OpenRouter sends it with a 429 from the limit it shares with a provider, which is counted by the
    minute. The header may also be a date, which none of the hosts here has sent.
    """
    try:
        return max(0.0, float(getattr(response, "headers", {}).get("Retry-After") or 0))
    except (TypeError, ValueError):
        return 0.0


def _refuses_reasoning(response: requests.Response) -> bool:
    """Is this 400 specifically about the reasoning switch?

    The judgement itself is `domain.connection.refuses_reasoning`, because the web search
    builds its own chat payload and needs the same answer; this wrapper is only the part
    that knows how to read a body off a streamed response.
    """
    return connection.refuses_reasoning(_body(response))


def _routing_options(config: Config, routing: Routing) -> dict[str, Any]:
    """The OpenRouter routing, fallback and privacy fields, resolved from settings.

    Pure — routing in, payload fragment out — so the policy can be tested without opening a
    socket, which it now genuinely is: it used to read all six values out of `services.tuning`
    through a function-body import, so "pure" was true of the arithmetic and false of the
    module. The caller resolves them; see `domain.chat.Routing`.
    """
    out: dict[str, Any] = {}
    provider: dict[str, Any] = {}

    pinned = routing.pinned
    if pinned:
        # A lock while `strict`, which the loop sets for every attempt but a round's last: the
        # pinned host is where the cache and the price are, and falling through to anyone else
        # on its first refusal is what billed a warm conversation cold. The last attempt lets
        # fallbacks back in, so availability still never breaks.
        provider["order"] = [pinned]
        provider["allow_fallbacks"] = not routing.strict

    # Which host to prefer when nothing is pinned, and this is the gap that cost real money.
    #
    # Pinning was dropped in favour of the session id, on the reasoning that stickiness asks for
    # the same host without giving up fallbacks. The stickiness works — and that is the problem.
    # It keeps a session *together*; nothing makes it land somewhere *cheap*. So a session that
    # happens to open on an expensive upstream stays there for its whole life, which is exactly
    # the shape in the data: 23:24, 23:25 and 23:30 all at $4.12-6.59 per million uncached
    # prompt tokens, then 15:54 through 15:58 all at ~$1.01, against a usual $0.13. Contiguous
    # blocks at one rate, not scattered outliers. One model, up to fifty times the price,
    # decided by whichever door the session came in through.
    #
    # `sort` costs nothing to set and is not a lock: it orders the pool, and fallbacks still
    # apply if the cheapest is down. Combined with the session id it means sticking to a cheap
    # host rather than sticking to an arbitrary one.
    if routing.order and not pinned:
        # An order we worked out ourselves, which `sort` cannot express: `sort: "price"` reads
        # the headline prompt rate, and 79% of this install's prompt tokens bill at the
        # *cache-read* rate instead — where the three hosts it calls a tie at $0.150 differ by
        # five times. It also has no tie-break, so among those three it picked an 11 tok/s host
        # 86 times and the 146 tok/s one 8 times. See `domain/endpoints.py` for the measurements.
        #
        # Fallbacks stay on, exactly as they do for a pin: this is a preference over the whole
        # pool, so a host being down costs a step down the list, not a failed round.
        provider["order"] = list(routing.order)
        provider["allow_fallbacks"] = True
    else:
        order_by = routing.prefer_by.strip()
        if order_by and not pinned:
            provider["sort"] = order_by

    # And a ceiling, for the case `sort` cannot cover: every cheap host is busy and the fallback
    # is the $6.59 one. Off by default because the right number is per-model and a figure set too
    # low takes the model off the air entirely — the same "goes dark" trade as the flags below.
    ceiling = routing.max_prompt_price
    if ceiling > 0:
        provider["max_price"] = {"prompt": ceiling}

    if routing.require_parameters:
        # Only route to upstreams that support everything this request sends — tools,
        # reasoning, caching — so a cheaper host can't silently drop a feature we paid for.
        provider["require_parameters"] = True
    if routing.zero_data_retention:
        # For a "runs on your machine" agent reaching the cloud: exclude any provider that
        # may log or train on the request, and restrict routing to zero-data-retention hosts.
        provider["data_collection"] = "deny"
        provider["zdr"] = True
    if provider:
        out["provider"] = provider

    return out


def thinking_budget(config: Config) -> int:
    """How many tokens of thinking one round is allowed, as a number rather than a share.

    Zero when nothing is reasoning — and zero when there is no answer cap, which is not the
    same reason: with no `max_tokens` on the request there is no ceiling for a share to be
    taken out of, so there is nothing for thinking to starve and nothing to reserve against.
    A default install has a cap (8,192), so this is the ordinary case, not the exotic one.

    The arithmetic inverts `REASONING_SHARE`. The share is taken out of the whole ceiling, so
    for the answer to keep its cap the budget is what has to sit *beside* the cap:

        share x (cap + budget) = budget   ->   budget = cap x share / (1 - share)

    Capped at `MAX_THINKING_TOKENS`, which is what keeps "max" from asking for a budget no
    provider will grant.
    """
    cap = config.num_predict
    if cap <= 0:
        return 0
    effort = (config.effort or "").strip().lower()
    if effort in REASONING_SHARE:
        share = REASONING_SHARE[effort]
    elif config.think:
        share = _UNSTATED_SHARE
    else:
        share = 0.0
    if share <= 0:
        return 0
    return min(MAX_THINKING_TOKENS, int(cap * share / (1 - share)))


def output_ceiling(config: Config) -> int:
    """`max_tokens` for the request: what the answer may write, plus what thinking will take.

    These were one number for a long time and that is what broke: `num_predict` is labelled
    "Longest single reply" in the settings, the loop reserves context room by it, and the
    transport was handing that same figure to the provider as the ceiling on *everything the
    round produces* — thoughts included, and thoughts first. See `REASONING_SHARE`.

    0 means the person asked for no limit (`num_predict` -1, the sentinel), and the caller
    leaves `max_tokens` off the payload entirely.
    """
    if config.num_predict <= 0:
        return 0
    return config.num_predict + thinking_budget(config)


def _reasoning_options(config: Config, supported: tuple[str, ...] = ()) -> dict[str, Any]:
    """Whether he reasons before answering, and how hard.

    Pure, for the same reason `_routing_options` is: a payload fragment out of settings alone
    can be tested without opening a socket — ``supported``, the levels this model accepts, is
    looked up by the caller (`_supported_efforts`). Sent only to OpenRouter — where it is a
    documented extension, and a strict OpenAI-compatible host 400s the whole request rather than
    ignoring an unknown key — never to Ollama, which reads `config.think` on its own instead.

    One spelling per request. Blank effort means "reasoning on, the model decides", which is the
    right default — the sensible amount of thinking for a model is a thing its maker knows best.

    **A chosen effort goes as `reasoning.effort`, moved to the nearest level the model lists.**
    It went as a token budget (`max_tokens`) whenever there was an answer cap, to keep thinking
    from eating the answer, and on 2026-12-04 that turned out to defeat the setting: medium, high
    and max all became the same 32,768 budget, and minimax-m4 ignores a budget outright (14k and
    24k tokens of reasoning against 8,000). `effort` is OpenRouter's own control; it translates
    it per provider — a share of `max_tokens` for the budget-based ones — and OpenCode sends the
    same. The cost is that on a budget-based model, under a tight answer cap, the top levels
    leave less room for the answer; the default is no answer cap, where that does not arise.
    See `tests/test_effort_reaches_the_model.py`.
    """
    effort = (config.effort or "").strip().lower()
    if effort in REASONING_EFFORTS:
        return {"reasoning": {"effort": _nearest_effort(effort, supported)}}
    return {"reasoning": {"enabled": bool(config.think)}}


#: Reasoning levels, least to most. OpenRouter publishes which of these each model accepts.
_EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def _nearest_effort(wanted: str, supported: tuple[str, ...]) -> str:
    """``wanted`` if the model lists it, else the closest level it does — the higher on a tie.

    Unknown lists (another provider, a catalogue that could not be read) send it as asked, which
    is what happened before and what OpenRouter then translates or refuses itself.
    """
    if not supported or wanted in supported:
        return wanted
    rank = {level: at for at, level in enumerate(_EFFORT_ORDER)}
    if wanted not in rank:
        return wanted
    known = [level for level in supported if level in rank and level != "none"]
    if not known:
        return wanted
    return min(known, key=lambda level: (abs(rank[level] - rank[wanted]), -rank[level]))


#: Each OpenRouter model's accepted effort levels, read once from its public catalogue and kept
#: for the process, with when it was read. None until first asked.
_efforts: tuple[float, dict[str, tuple[str, ...]]] | None = None
#: How long a read of the catalogue is trusted, and how soon a failed one is tried again.
_EFFORTS_FRESH_SECONDS = 6 * 3600.0
_EFFORTS_RETRY_SECONDS = 600.0


def _fetch_efforts(base_url: str) -> dict[str, tuple[str, ...]]:
    """Model id to the effort levels it accepts, off OpenRouter's public `/models`."""
    response = requests.get(f"{base_url.rstrip('/')}/models", timeout=8)
    response.raise_for_status()
    out: dict[str, tuple[str, ...]] = {}
    for entry in response.json().get("data") or []:
        levels = ((entry or {}).get("reasoning") or {}).get("supported_efforts") or []
        if entry.get("id") and levels:
            out[str(entry["id"])] = tuple(str(level) for level in levels)
    return out


def _supported_efforts(config: Config) -> tuple[str, ...]:
    """The levels this model accepts, or () when that is not known. Never raises."""
    global _efforts
    if not connection.is_openrouter(config.base_url):
        return ()
    now = time.time()
    if _efforts is None or (now - _efforts[0]) > (
        _EFFORTS_FRESH_SECONDS if _efforts[1] else _EFFORTS_RETRY_SECONDS
    ):
        try:
            _efforts = (now, _fetch_efforts(config.base_url))
        except Exception:
            _efforts = (now, {})
    table = _efforts[1]
    model = config.model or ""
    return table.get(model) or table.get(model.split(":", 1)[0]) or ()


#: How long a request waits for the network to come back before calling the model unreachable.
#:
#: Waking from sleep, the request a turn was about to send goes out before the Wi-Fi has
#: reconnected, and fails on name resolution in hundredths of a second. The round's own retry
#: (`agent_loop._send_round`, three attempts a second or two apart) was used up within about three
#: seconds, well inside the time a Mac takes to rejoin its network, and the turn ended on "Could
#: not reach the cloud model" — twice on 2026-10-15, 38 and 56 seconds after a wake. A request
#: that never reached anyone is safe to send again however long it waits, so it waits.
_NETWORK_PATIENCE_SECONDS = 90.0

#: The failures that mean "this machine has no network", as opposed to the provider being slow or
#: the connection dropping after the request went out — only these are waited out.
_NO_NETWORK = re.compile(
    r"nameresolutionerror|failed to resolve|name or service not known|nodename nor servname"
    r"|temporary failure in name resolution|network is unreachable|no route to host",
    re.I,
)


def _post(url: str, payload: dict, headers: dict) -> requests.Response:
    """`requests.post` for a streamed model request, waiting out a network that is not back yet.

    Gives up at `_NETWORK_PATIENCE_SECONDS`, or as soon as the turn it belongs to is stopped.
    """
    deadline = time.monotonic() + _NETWORK_PATIENCE_SECONDS
    pause = 1.0
    while True:
        try:
            # (connect, read): the read timeout is the gap between streamed chunks — a
            # stalled/rate-limited connection aborts instead of hanging the loop forever.
            return requests.post(url, json=payload, headers=headers, stream=True, timeout=(10, 90))
        except requests.exceptions.ConnectionError as exc:
            switch = stopping.current(session_context.current())
            if (
                not _NO_NETWORK.search(str(exc))
                or time.monotonic() + pause > deadline
                or (switch is not None and switch.is_set())
            ):
                raise
            time.sleep(pause)
            pause = min(pause * 2, 5.0)


def stream_once(
    messages: list[dict[str, Any]],
    config: Config,
    host: str | None = None,  # unused; kept for a common signature with ollama_client
    tools: list[dict] | None = None,
    tool_choice: str = "auto",
    routing: Routing | None = None,
) -> Iterator[dict]:
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": config.model,
        # Cache breakpoints go on after translation, because they mark boundaries in the
        # wire-shape messages — and only for providers that need them (see llm.caching).
        # The tool schemas are cached with the system prompt on Anthropic, so their
        # size counts toward whether the prefix clears the provider's minimum. The
        # persona marks where the prompt stops being identical between requests —
        # everything after it carries the clock, so it is the only region that can be
        # cached across turns rather than only within one.
        "messages": caching.apply(
            _to_openai(messages, model=config.model),
            config.model,
            prefix_extra_chars=len(json.dumps(tools or [])),
            persona=config.system or "",
        ),
        "stream": True,
        "stream_options": {"include_usage": True},
    }

    # OpenRouter extensions, sent ONLY to OpenRouter. Both are non-standard, and a
    # strict OpenAI-compatible host rejects the whole request with a 400 rather than
    # ignoring what it does not recognise — NVIDIA NIM answers
    # "Validation: Unsupported parameter(s): `usage`, `provider`". Sending them
    # unconditionally made this module OpenRouter-only in practice while claiming to
    # support any compatible endpoint.
    if connection.is_openrouter(config.base_url):
        # Usage accounting — cache-hit tokens and real cost — is how we confirm prompt
        # caching is working. It used to be opted into with `usage: {include: true}`;
        # OpenRouter now returns the full breakdown on every response automatically and
        # that request field is deprecated with no effect, so it is no longer sent. The
        # reader in `_stats` is unchanged: it takes whatever `usage` the response carries.
        # Keeps a turn's rounds landing on the same upstream host, so the cache one
        # round wrote is the cache the next one reads. A preference, not a pin —
        # availability still falls back.
        #
        # Per conversation whenever we know which one, and that now covers a session's
        # every turn. It used to cover only some of them: one path passed no
        # conversation and fell through to an install-wide id read here, so one session kept
        # two copies of the same cached persona warm on two different hosts.
        #
        # The fallback is still there and still right — a step run with nobody working belongs
        # to no session, so the install-wide id is the honest answer for it — but it is
        # resolved by the caller now. Reading it here meant the transport opening the config
        # database, which was the tree's last `llm -> infra` edge, written as a function-body
        # import to keep Python from noticing. See `services/turn/frozen.install_session_id`.
        payload["session_id"] = config.session_id
        # Provider routing (a pinned upstream), model fallback, privacy/capability
        # preferences, and whether/how hard he reasons — all resolved from settings and
        # assembled in one tested place.
        payload.update(_routing_options(config, routing or Routing()))
        payload.update(_reasoning_options(config, _supported_efforts(config)))
    if tools:
        payload["tools"] = tools
        # "none" is how the API says "you may not call anything this turn". It matters
        # that the schemas are still sent: a model mid-way through a tool-using turn,
        # asked to stop by prose alone, keeps emitting calls — as *text*, in whatever
        # pseudo-markup it was trained on (``<FUNCTION>web_search(...)</FUNCTION>``).
        # That text is indistinguishable from an answer, so it reaches the transcript,
        # and anything he files. Withholding the schemas caused it;
        # sending them with tool_choice="none" is the fix.
        payload["tool_choice"] = tool_choice
    # The answer's cap plus the room thinking will take out of the ceiling, never the cap on
    # its own — see `output_ceiling`. Set outside the OpenRouter branch because the starvation
    # is not an OpenRouter behaviour: a reasoning model bills its thoughts as output tokens
    # against `max_tokens` whoever is hosting it, and whether or not we asked for any.
    ceiling = output_ceiling(config)
    if ceiling > 0:
        payload["max_tokens"] = ceiling

    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
        # Who is asking. One place decides it, because `infra.websearch` builds its own chat
        # request and has to say the same thing — see `domain.connection.attribution`.
        **connection.attribution(config.base_url),
    }

    started = time.time()
    try:
        response = _post(url, payload, headers)
    except requests.exceptions.RequestException as exc:
        yield {"type": "error", "message": f"Could not reach the cloud model at {url}: {exc}"}
        return

    # Only a failed request has a body worth reading, and this `if` is the whole reason
    # streaming works.
    #
    # `_body` is `response.text`, and `.text` on a streamed response downloads all of it. It was
    # called unconditionally, so every 200 had its entire answer pulled down here — and then
    # handed to `looks_like_overflow`, which returns False on the first line because the status
    # is not 400. The reply was fetched in full, discarded, and only then replayed to the loop
    # that thought it was streaming.
    #
    # What that looks like from a chair: ten seconds of nothing, then the whole answer at once,
    # which reads as a slow model rather than as a bug. Measured against a provider stub sending
    # eighteen tokens 150ms apart, every one of them arrived in the same millisecond.
    failed_body = _body(response) if response.status_code != 200 else ""

    # Some models cannot have reasoning turned off — "Reasoning is mandatory for this
    # endpoint and cannot be disabled", HTTP 400. Asking for it is still right, because
    # on every other model it saves real tokens; being refused just means dropping the
    # request to reason less, not failing the turn.
    # Classified before the reasoning retry, and the order matters. That retry fires on any
    # 400 whose body merely *contains* "reasoning" — and an overflow message often does, since
    # providers list a reasoning-token breakdown in it. Left second, an over-budget request
    # would be sent a whole second time before anything noticed the real cause.
    if budget.looks_like_overflow(response.status_code, failed_body):
        detail = failed_body[:200]
        response.close()
        yield {
            "type": "error",
            "kind": "context_overflow",
            "message": (f"That conversation outgrew the model's context window. The provider said: {detail}"),
        }
        return

    # Thinking another host sealed, from a round the pin did not serve or from before the pin was
    # changed. Every request locked to the pin would be refused for it, for the rest of the chat.
    if response.status_code == 400 and connection.sealed_elsewhere(failed_body):
        response.close()
        payload["messages"] = _without_sealed(payload["messages"])
        try:
            response = _post(url, payload, headers)
        except requests.exceptions.RequestException as exc:
            yield {"type": "error", "message": f"Could not reach the cloud model at {url}: {exc}"}
            return
        failed_body = _body(response) if response.status_code != 200 else ""

    if response.status_code == 400 and "reasoning" in payload and _refuses_reasoning(response):
        response.close()
        # Said out loud. The match is wide — any 400 that mentions reasoning — so it would also
        # swallow a provider refusing a request for *missing* reasoning (DeepSeek documents a
        # 400 for that once tools are present) and quietly send it again with thinking off.
        # Whether that happens is a question for the server log, and it could not be answered.
        print(
            f"[kith] {config.model} refused the reasoning field "
            f"({json.dumps(payload.get('reasoning'))}); sending again without it. "
            f"Provider said: {failed_body[:300]}",
            flush=True,
        )
        payload.pop("reasoning")
        try:
            response = _post(url, payload, headers)
        except requests.exceptions.RequestException as exc:
            yield {"type": "error", "message": f"Could not reach the cloud model at {url}: {exc}"}
            return

    if response.status_code != 200:
        detail = ""
        try:
            detail = response.text[:400]
        except requests.exceptions.RequestException:
            pass
        response.close()
        after = _retry_after(response)
        yield {
            "type": "error",
            "message": f"Cloud model returned {response.status_code}" + (f": {detail}" if detail else ""),
            **({"retry_after": after} if after else {}),
        }
        return

    # SSE arrives as text/event-stream with no charset, and requests then falls
    # back to latin-1 — which turns every em dash and accent into mojibake.
    response.encoding = "utf-8"

    answer = ""
    calls: dict[int, dict] = {}
    usage: dict | None = None
    # Who actually served this request. OpenRouter puts it on every chunk and nothing read it,
    # so a bill could not be attributed to an upstream — which is the one fact you need to pin
    # one. Measured across 1,071 recorded rounds of the same model: the usual rate is
    # $0.13 per million uncached prompt tokens, with a clump at $1.01-1.10 and an hour on
    # 2026-08-01 at $4.12-6.59. Same `openai/gpt-5.6-luna`, up to fifty times the price, and no
    # record of which host did it.
    served_by = ""
    # Why the response stopped: "stop", "tool_calls", "length", "content_filter". Also arrived
    # on every response and was also read nowhere, and it is the difference between a model
    # that had nothing to say and one that was not given room to say it. Without it a round cut
    # off mid-thought is indistinguishable from a silent one, and the loop reported two of them
    # as "returned an empty response — try again, or switch model" while the provider was
    # saying `length` on both. See `REASONING_SHARE`.
    finish = ""
    # The upstream's own word for it, which OpenRouter passes beside its normalised one. It is
    # the only place a Gemini `MALFORMED_FUNCTION_CALL` or `MALFORMED_RESPONSE` shows: the
    # normalised reason is "error" or "stop", with no `error` object, no content and no call — so
    # without this the loop sees a round that simply had nothing in it. See `agent_loop._MALFORMED`.
    native = ""
    generation = ""
    # Which of the upstream's service tiers served it — "flex", "priority", "default" — as
    # OpenRouter passes it on each chunk. A host pin like `openai/flex` is a preference with
    # fallbacks on, so this is the only record of whether the cheaper tier actually took it.
    tier = ""
    # Encrypted thought signatures (`reasoning.encrypted` inside `delta.reasoning_details`), keyed
    # by the upstream call id they sign. Gemini 3/4 attach one to the first tool call of a step and
    # expect it back on the replayed assistant message; dropping it degrades multi-step tool state.
    signatures: dict[str, dict] = {}
    first_signature: dict | None = None
    #: The round's own reasoning (`reasoning.text` / `reasoning.summary` details), its streamed
    #: fragments merged back into whole blocks. It goes back to the model with the round — see
    #: `_merge_thought` and `tests/test_his_own_reasoning_goes_back_with_the_round.py`.
    thoughts: list[dict] = []
    try:
        for raw_line in response.iter_lines(decode_unicode=True):
            if not raw_line:
                continue
            line = raw_line if isinstance(raw_line, str) else raw_line.decode("utf-8", "replace")
            if not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue

            if chunk.get("error"):
                yield {"type": "error", "message": str(chunk["error"])}
                return
            if chunk.get("usage"):
                usage = chunk["usage"]
            # Sent on each chunk; taken from the first that carries it. Not every
            # OpenAI-compatible host sets it, so this stays blank rather than guessing.
            if not served_by and chunk.get("provider"):
                served_by = str(chunk["provider"])
            if not tier and chunk.get("service_tier"):
                tier = str(chunk["service_tier"])
            # The provider's own id for this round, on every chunk beside the one above and
            # likewise read nowhere. It is what makes a round in a transcript the same object
            # as a row in the provider's log, which is the difference between reading a bill
            # and guessing at one: diagnosing the truncation this file now handles meant
            # matching six rounds to six log rows by wall-clock and token count, because there
            # was no id to match them by. 29 rounds across 243 conversations were billed for
            # twice the prompt they sent (`promptTokens` exactly 2x `cachedTokens`, the cost
            # confirming one fresh copy and one cached), and that question is still open — an
            # id is how the next round of it gets answered rather than inferred.
            if not generation and chunk.get("id"):
                generation = str(chunk["id"])

            choices = chunk.get("choices") or []
            if not choices:
                continue
            # Carried on the last chunk of a stream, and null on every one before it, so the
            # last non-empty value is the answer. Kept rather than acted on here: what a
            # truncated round costs is the loop's decision, not the transport's.
            if choices[0].get("finish_reason"):
                finish = str(choices[0]["finish_reason"])
            if choices[0].get("native_finish_reason"):
                native = str(choices[0]["native_finish_reason"])
            delta = choices[0].get("delta") or {}

            reasoning = delta.get("reasoning") or delta.get("reasoning_content")
            if reasoning:
                yield {"type": "delta", "role": "reasoning", "text": reasoning}
            for detail in delta.get("reasoning_details") or []:
                if isinstance(detail, dict) and detail.get("type") in _THOUGHT_TYPES:
                    _merge_thought(thoughts, detail)
                if (
                    isinstance(detail, dict)
                    and detail.get("type") == "reasoning.encrypted"
                    and detail.get("data")
                ):
                    kept = {k: detail[k] for k in ("type", "data", "format", "index") if k in detail}
                    if detail.get("id"):
                        signatures[str(detail["id"])] = kept
                    elif first_signature is None:
                        first_signature = kept
            content = delta.get("content")
            if content:
                answer += content
                yield {"type": "delta", "role": "text", "text": content}

            for part in delta.get("tool_calls") or []:
                index = part.get("index", 0)
                slot = calls.setdefault(index, {"id": None, "name": "", "arguments": "", "said": 0})
                if part.get("id"):
                    slot["id"] = part["id"]
                function = part.get("function") or {}
                if function.get("name"):
                    slot["name"] = function["name"]
                if function.get("arguments"):
                    slot["arguments"] += function["arguments"]
                    progress = _writing(slot)
                    if progress is not None:
                        yield progress
    except requests.exceptions.RequestException as exc:
        response.close()
        yield {"type": "error", "message": f"cloud stream interrupted: {exc}"}
        return
    finally:
        response.close()

    # The next round goes to the pinned host again, which cannot read what another one sealed.
    pinned = routing.pinned if routing is not None else ""
    if pinned and served_by and not endpoints.is_pinned(served_by, pinned):
        signatures, first_signature = {}, None

    tool_calls = []
    for position, (_, slot) in enumerate(sorted(calls.items())):
        if not slot["name"]:
            continue
        call_entry: dict[str, Any] = {
            "id": slot["id"],
            "function": {"name": slot["name"], "arguments": slot["arguments"]},
        }
        sig = signatures.get(str(slot["id"] or "")) or (first_signature if position == 0 else None)
        if sig is not None:
            call_entry["thought_signature"] = sig
        # On the first call, the way OpenRouter's own provider attaches a step's details: one
        # place per round, which the transcript keeps and the replay finds again.
        if position == 0 and thoughts:
            call_entry["reasoning"] = thoughts
            # Which model thought it — it goes back to that model and no other (`_to_openai`).
            call_entry["reasoning_model"] = config.model
        tool_calls.append(call_entry)
    stats = _stats(usage, time.time() - started, config.model, served_by, finish, generation, native, tier)
    if stats is not None:
        stats["prefix"] = fingerprint(payload)
    ended: dict[str, Any] = {"type": "turn", "content": answer, "tool_calls": tool_calls, "stats": stats}
    if thoughts and not tool_calls:
        # A plain answer has no call to carry its reasoning, so it rides on the round itself
        # and goes back, on later turns, with the answer it led to. See `_merge_thought`.
        ended["reasoning"] = thoughts
        ended["reasoning_model"] = config.model
    yield ended


#: The reasoning details that are the model's own thinking, as opposed to an encrypted signature.
_THOUGHT_TYPES = frozenset({"reasoning.text", "reasoning.summary"})


def _merge_thought(thoughts: list[dict], detail: dict) -> None:
    """Add one streamed reasoning detail, joining it onto the block it continues.

    A block arrives as many fragments of the same `type` and `index`, and a signature, when the
    provider sends one, arrives as a fragment of its own after the text. The provider wants the
    block back whole and unchanged, so fragments are joined, not kept one per chunk, and nothing
    but the text is altered by the joining.

    Sent back on the next request because a reasoning model that is handed its past actions
    without the thinking behind them plans the whole task again, every round. Measured on the
    request that killed the engine-sim turn on 2026-12-04: dropped, minimax-m4 reasoned to the cap
    twice out of two; put back, it called a tool after 14,525 and 18,971 tokens. OpenRouter,
    DeepSeek and MiniMax's own docs all say to pass it back; OpenCode does, for every turn.
    """
    field = "summary" if detail.get("type") == "reasoning.summary" else "text"
    last = thoughts[-1] if thoughts else None
    if (
        last is not None
        and last.get("type") == detail.get("type")
        and last.get("index") == detail.get("index")
    ):
        for key, value in detail.items():
            if key == field:
                last[field] = str(last.get(field) or "") + str(value or "")
            elif value is not None and key not in last:
                last[key] = value
        return
    thoughts.append({key: value for key, value in detail.items() if value is not None})


def fingerprint(payload: dict[str, Any]) -> dict[str, Any]:
    """What this request's prompt was, in a few hundred bytes: a short hash of the tools block,
    of the request settings, and of every message in order.

    For the one question the cache numbers cannot answer on their own — *where* a prompt stopped
    matching the one before it. Two rounds' lists are compared from the front; the first hash
    that differs is the message that broke the cache, without storing either prompt.
    """
    import hashlib

    def short(value: Any) -> str:
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:8]

    settings = {
        k: v for k, v in payload.items() if k not in ("messages", "tools", "stream", "stream_options")
    }
    return {
        "tools": short(payload.get("tools") or []),
        "settings": short(settings),
        "messages": [short(message) for message in payload.get("messages") or []],
    }


def reachable(config: Config) -> bool:
    """Cheap check that the cloud endpoint + key work (lists models)."""
    try:
        resp = requests.get(
            f"{config.base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {config.api_key}"},
            timeout=8,
        )
        return resp.status_code == 200
    except requests.exceptions.RequestException:
        return False


#: How much a tool call's arguments must grow before saying so again.
#:
#: A `write_file` of a 21,591-character page arrives as roughly a thousand chunks, and one event
#: each would put a thousand frames on the wire to report one action. Every two thousand
#: characters is about ten updates for a page that size — enough that the number visibly moves,
#: few enough that the stream is still about the turn.
_WRITING_EVERY = 2_000


def _writing(slot: dict) -> dict | None:
    """Say that a tool call is still being written, if it has grown enough to be worth saying.

    Tool-call arguments were accumulated in silence. For a small call that is invisible and
    correct; for a large one it is the whole minute in which the interface shows nothing at all,
    and a person watching a page get written sees a spinner and concludes it has hung. The
    completed call arrives with `21,591 chars` on it — the one moment the size no longer needs
    reporting.

    The path is pulled out of the half-written JSON when it is there, because "writing
    wukong-site/index.html" is a different sentence from "writing". `path` is conventionally the
    first key of the tools that write, so it is usually complete long before the body is; when it
    is not, this returns nothing for it and the interface says what it does know.
    """
    grown = len(slot["arguments"])
    if grown - int(slot.get("said") or 0) < _WRITING_EVERY:
        return None
    slot["said"] = grown
    event = {"type": "writing", "name": slot.get("name") or "", "chars": grown}
    found = re.search(r'"(?:path|file|target)"\s*:\s*"((?:[^"\\]|\\.)*)"', slot["arguments"])
    if found:
        event["path"] = found.group(1)
    return event


def _to_openai(messages: list[dict[str, Any]], model: str = "") -> list[dict[str, Any]]:
    """Translate the agent loop's (Ollama-flavoured) history into OpenAI shape.

    Tool results follow their assistant tool-call turn in order, so we pair them
    to the freshly-minted tool_call ids positionally.

    **Everything here is normalised, because the next turn sends this again from a different
    source.** A turn's own rounds come from the model; the same rounds on the next turn come
    from the transcript. Any difference between the two — the provider's call id against a
    minted one, the model's argument string against a re-serialised dict, a stray newline of
    preamble — is a prompt that stops matching at that message, and a cache that re-bills
    everything after it. So ids are always positional, arguments are always parsed and dumped
    one way, and a tool-calling message's text is trimmed: both sources land on the same bytes.

    The present-state block rides inside the message it belongs to. See `with_context`.
    """
    out: list[dict] = []
    pending_ids: list[str] = []
    for message in with_context(messages):
        role = message.get("role")
        if role == "assistant" and message.get("tool_calls"):
            pending_ids = []
            tool_calls = []
            reasoning_details = []
            for i, call in enumerate(message["tool_calls"]):
                function = call.get("function") or {}
                call_id = f"call_{len(out)}_{i}"
                tool_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": function.get("name", ""),
                            "arguments": _arguments_text(function.get("arguments")),
                        },
                    }
                )
                # The round's own thinking first, as the model produced it, then the signature —
                # to the model that thought it and no other. One model's reasoning is not another's
                # to read, and Anthropic and Gemini refuse blocks they did not sign. `model` blank
                # (a caller with no model in hand) sends it, as before.
                if not model or call.get("reasoning_model") == model:
                    reasoning_details.extend(
                        dict(d) for d in call.get("reasoning") or [] if isinstance(d, dict)
                    )
                sig = call.get("thought_signature")
                if isinstance(sig, dict) and sig.get("type") == "reasoning.encrypted" and sig.get("data"):
                    reasoning_details.append({**sig, "id": call_id})
                pending_ids.append(call_id)
            text = message.get("content")
            text = text.strip() if isinstance(text, str) else text
            entry: dict[str, Any] = {"role": "assistant", "content": text or None, "tool_calls": tool_calls}
            if reasoning_details:
                entry["reasoning_details"] = reasoning_details
            out.append(entry)
        elif role == "tool":
            call_id = pending_ids.pop(0) if pending_ids else f"call_{len(out)}"
            # Text, not the JSON envelope the turn keeps it in — see `llm.tool_text`.
            out.append(
                {"role": "tool", "tool_call_id": call_id, "content": as_text(message.get("content", ""))}
            )
        else:
            # Content may be a string or already a list of parts (an image the person
            # attached). Passed through as-is either way: rebuilding it here would mean
            # this function knowing about modalities, which is the route's business.
            entry = {"role": role, "content": message.get("content", "")}
            # A closing answer's reasoning, to the model that thought it — as on a call above.
            thought = message.get("reasoning") if role == "assistant" else None
            if thought and (not model or message.get("reasoning_model") == model):
                entry["reasoning_details"] = [dict(d) for d in thought if isinstance(d, dict)]
            out.append(entry)
    return out


def _without_sealed(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same messages without the thinking only one host can read. What is in plain words stays."""
    out = []
    for message in messages:
        details = message.get("reasoning_details")
        if details:
            kept = [one for one in details if one.get("type") != "reasoning.encrypted"]
            message = {key: value for key, value in message.items() if key != "reasoning_details"}
            if kept:
                message["reasoning_details"] = kept
        out.append(message)
    return out


def _arguments_text(raw: Any) -> str:
    """A call's arguments as the one string both of their sources produce.

    Parsed and dumped rather than passed through: the model's own string has whatever spacing it
    was generated with, and the transcript's copy is a dict. A string that is not JSON is left
    alone — there is nothing to normalise it to, and changing it would change what was sent.
    """
    if isinstance(raw, str):
        try:
            return json.dumps(json.loads(raw or "{}"))
        except ValueError:
            return raw
    return json.dumps(raw or {})


#: How the present-state block is set apart from the person's words once it sits beside them.
#: Tags rather than a heading: the block's own sections already use brackets and headings, and the
#: one thing that must be unmistakable is where the person stopped typing.
CONTEXT_OPEN = '<context from="kith">'
CONTEXT_CLOSE = "</context>"


def with_context(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The present-state block folded into the user message it was built for.

    Internally it is its own `system` message — `_live` for the one built this turn, `_present`
    for the ones earlier turns sent — because the ledger and the context screen need to count
    and show it apart from the conversation. On the wire it must not be a system message.
    Measured over two weeks on DeepSeek's own host: 87 of 89 turns opened with nothing cached
    past the ~19k-token head, while the history behind it was 98% identical to the turn before.
    A trailing system message is the shape a chat template gathers up and moves to the top, which
    puts the per-turn clock straight after the head, where it breaks the cache for everything
    that follows. Inside the user message it stays where it was written, and because earlier
    turns' blocks are replayed exactly as they were sent, the prefix up to the new message
    matches the turn before.

    A block with no user message before it — a preview of the next turn's prompt, built between
    turns — stays a system message; nothing is sent from there.
    """
    out: list[dict[str, Any]] = []
    for message in messages:
        attached = message.get("role") == "system" and (message.get("_live") or message.get("_present"))
        if attached and out and out[-1].get("role") == "user":
            block = f"{CONTEXT_OPEN}\n{message.get('content') or ''}\n{CONTEXT_CLOSE}"
            host = dict(out[-1])
            said = host.get("content")
            if isinstance(said, list):
                host["content"] = [*said, {"type": "text", "text": block}]
            else:
                host["content"] = f"{said or ''}\n\n{block}" if said else block
            out[-1] = host
            continue
        out.append(message)
    return out


def _stats(
    usage: dict | None,
    elapsed: float,
    model: str = "",
    provider: str = "",
    finish: str = "",
    generation: str = "",
    native: str = "",
    tier: str = "",
) -> dict[str, Any]:
    usage = usage or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    # Prefix-cache hits: prompt tokens billed at a fraction because the provider
    # reused them from a prior round. This is what makes a long loop affordable —
    # surfacing it lets us confirm the stable-prefix ordering is actually caching.
    details = usage.get("prompt_tokens_details") or {}
    cached = int(details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0)
    # Writes bill at 1.25x-2x and reads at 0.1x-0.5x, so a run that is all writes and no
    # reads is worse than no caching. Counting both is the only way to tell them apart.
    written = int(details.get("cache_write_tokens") or 0)

    # What it actually cost, in dollars, as the provider billed it.
    #
    # OpenRouter has been returning this all along — we ask for it explicitly with
    # `usage: {include: true}`, and the comment where we do says it gives us "real cost" —
    # and it was read nowhere. So every surface reported spend as a token count, which is a
    # proxy that drifts: a cached prompt token and a fresh one cost an order of magnitude
    # apart, and a reasoning token and a text token do not cost the same either. There is no
    # need to estimate a number the invoice already contains.
    cost = float(usage.get("cost") or 0.0)

    # Reasoning is charged as output and reported separately, and on the measured call it was
    # 31 of 63 completion tokens — half the response, with nothing on screen saying so. A
    # reasoning model's "response tokens" is mostly thinking, and someone reading a total
    # would reasonably assume it was text.
    completion_details = usage.get("completion_tokens_details") or {}
    reasoning = int(completion_details.get("reasoning_tokens") or 0)

    tps = completion / elapsed if elapsed > 0 and completion else 0.0
    return {
        # Which model produced this row. Without it a bill spanning a model switch cannot
        # be attributed after the fact — the token counts alone say nothing about price.
        "model": model,
        # And which upstream served it, which turns out to matter more than the model does.
        # One model on OpenRouter is many hosts at many prices; the same `gpt-5.6-luna` round
        # has billed anywhere from $0.13 to $6.59 per million uncached prompt tokens on this
        # install. Blank for a plain OpenAI-compatible endpoint that does not say.
        "provider": provider,
        # The tier that host served it on, blank when it does not say. "flex" bills at half
        # the standard rate on OpenAI; without this a pin to `openai/flex` that fell back to the
        # standard tier looks exactly like one that held.
        "serviceTier": tier,
        # Why the response stopped. It travels with the numbers rather than as its own field on
        # the `turn` event because this dict already goes everywhere the fact is needed — the
        # loop reads it to tell a cut-off round from a quiet one, and the transcript keeps it,
        # which is what makes a round diagnosable a day later instead of only while it happens.
        "finishReason": finish,
        # The same fact in the upstream's own vocabulary, when it is more specific than the
        # normalised one — blank when the host does not send it.
        "nativeFinishReason": native,
        # The provider's id for this round, so a number here can be taken back to the row it
        # came from. Blank on any host that does not send one.
        "generationId": generation,
        "promptTokens": prompt,
        "responseTokens": completion,
        "reasoningTokens": reasoning,
        "cachedTokens": cached,
        "cacheWriteTokens": written,
        "costUsd": cost,
        "tokensPerSecond": round(tps, 1),
        "totalSeconds": round(elapsed, 2),
        "loadSeconds": 0.0,
    }

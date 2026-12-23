"""Every knob that changes how Kith behaves, declared once.

``settings.py`` holds what an operator sets *before launch* — paths, the UI directory,
where Ollama listens. This holds what anyone should be able to change *while he runs*:
how long a turn may take, how often he pauses to reflect, how patient the stall
detector is. Those were previously either environment variables (unreachable from a
packaged desktop app — there is no shell to export them in) or constants inlined in the
module that happened to own them (unreachable from anywhere).

Each entry carries its own documentation, bounds, and default, so the settings UI is
generated from this list rather than duplicating it. Adding a knob means adding one
entry; nothing else has to know.

The help text says what the knob does **and what goes wrong if you get it wrong**.
These are sharp: too few rounds and he never finishes a job, too many and one message
costs real money. A number with no consequence attached is not configurable, it is
a dare.

Pure: no environment, no database. Resolution against those lives in
``services.tuning``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from kith.domain.enums import REASONING_EFFORTS

#: The effort dropdown, lowest first, with blank leading it. Derived from the scale the
#: transport actually accepts rather than written out again — the hand-written copy this
#: replaces was missing ``minimal``.
_EFFORT_CHOICES: tuple[str, ...] = ("", *reversed(REASONING_EFFORTS))


@dataclass(frozen=True)
class Tunable:
    """One setting: where it's stored, what it means, and what it may be."""

    key: str
    #: The environment variable that overrides it, kept for anyone running from source.
    env: str
    label: str
    #: What it does, then what breaks at the extremes.
    help: str
    default: int | float | str | bool
    group: str
    kind: Literal["int", "float", "text", "bool"] = "int"
    minimum: float | None = None
    maximum: float | None = None
    #: A unit for the UI to render after the field ("rounds", "seconds", "steps").
    unit: str = ""
    #: The only values this setting accepts, when there are a handful. A free-text box for a
    #: knob with three legal answers is a spelling test: `prefer_provider_by` takes "price",
    #: "throughput" or "latency", and anything else is silently ignored by the router — the
    #: setting reads as saved and does nothing. Empty means genuinely free text (a hostname,
    #: a model id). The blank option, where blank is meaningful, must be listed explicitly.
    choices: tuple[str, ...] = ()
    #: Where a list of legal values comes from when it cannot be written down here because it
    #: depends on something live. `choices` covers a knob with three fixed answers; this covers
    #: one whose answers are a network call away — the hosts serving the configured model, which
    #: change per model and per day.
    #:
    #: Declared rather than special-cased in the UI, because the settings screen is *generated*
    #: from this list and a hand-written exception for one key is the first copy of a registry
    #: that exists precisely so there are no copies. The UI maps a source to a control; an
    #: unknown source falls back to the free-text box, which is what shipped.
    source: str = ""

    def coerce(self, raw: object) -> int | float | str | bool:
        """Read a value of this knob's type, or raise ValueError saying why not.

        Bounds are clamped rather than rejected: a slider that refuses is annoying,
        and every bound here is a real limit (zero rounds means he cannot act at all),
        so the nearest legal value is what the person meant.
        """
        if self.kind == "text":
            text = str(raw).strip()
            # Refused, not clamped. A number out of range has a nearest legal value that is
            # obviously what the person meant; a misspelt provider-sort does not — "pirce" is
            # not nearer "price" than "latency" in any sense worth guessing. And the failure was
            # silent: the router ignores an unknown value, so the setting saved, displayed back
            # exactly as typed, and did nothing at all.
            if self.choices and text not in self.choices:
                legal = ", ".join(repr(one) if one else "blank" for one in self.choices)
                raise ValueError(f"{self.label} must be one of: {legal}. Got {text!r}.")
            return text
        if self.kind == "bool":
            # Tolerant on the way in: a checkbox sends a real boolean, but the
            # environment can only ever send a string.
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in {"1", "true", "yes", "on"}
        # Narrowed before converting rather than catching `TypeError` after. `raw` arrives as
        # `object` — it comes from JSON or from the environment — and `float(object)` is a type
        # error the checker has always reported here. Same outcome for every input: what used to
        # raise `TypeError` inside the `try` now fails the `isinstance` above it.
        if not isinstance(raw, (int, float, str)):
            raise ValueError(f"{self.label} must be a number.")
        try:
            number = float(raw)
        except ValueError:
            raise ValueError(f"{self.label} must be a number.") from None
        value = number if self.kind == "float" else int(number)
        if self.minimum is not None:
            value = max(value, self.minimum)
        if self.maximum is not None:
            value = min(value, self.maximum)
        return value if self.kind == "float" else int(value)

    def public(self) -> dict:
        return {
            "key": self.key,
            "env": self.env,
            "label": self.label,
            "help": self.help,
            "default": self.default,
            "group": self.group,
            "kind": self.kind,
            "min": self.minimum,
            "max": self.maximum,
            "unit": self.unit,
            "choices": list(self.choices),
            "source": self.source,
        }


@dataclass(frozen=True)
class Group:
    """A heading in the settings UI, with the reason these belong together."""

    key: str
    label: str
    blurb: str


# The order here is the order the settings page shows, top to bottom. Split so the two things a
# person actually distinguishes — "when I'm talking to him" and "when he's working on his own" —
# are separate sections rather than interleaved inside buckets named after mechanics. The old
# groups mixed knobs for different callers under "A turn", and the
# conversation-history knobs with the tool-stubbing knobs under "What he holds", so nobody could
# tell which lever touched which mode.
GROUPS: tuple[Group, ...] = (
    Group(
        "chat",
        "When you're talking to him",
        "How a back-and-forth in the chat behaves — how far he gets on one message, and how much "
        "of the conversation he keeps in front of him.",
    ),
    Group(
        "context",
        "What stays in front of him",
        "The model re-reads its whole context every round, so this is what he still has about "
        "page three by the time he reaches page nine.",
    ),
    Group(
        "limits",
        "Spending limits",
        "The ceilings that stop a long turn costing more than you meant. This is the section to "
        "set if you are worried about the bill.",
    ),
    Group(
        "connections",
        "Connections & models",
        "Which model, which providers, and where the pieces around him live.",
    ),
    Group(
        "machine",
        "On this computer",
        "The parts of him that are not in the cloud: what time it is where you are, and the local "
        "programs he reaches for. Nothing here leaves the machine.",
    ),
    Group(
        "voice",
        "Voice models",
        "Which models hear you and speak for him. Each is an OpenRouter model, paid for on your "
        "OpenRouter key, and a blank turns that part off. A speech program running on this "
        "computer is not something he can use yet.",
    ),
    Group(
        "mcp",
        "Other programs' tools",
        "MCP servers are separate programs he talks to over a pipe. These are how long he "
        "waits on one before deciding it is not coming back.",
    ),
)


TUNABLES: tuple[Tunable, ...] = (
    # -- chat: one message ---------------------------------------------------- #
    Tunable(
        key="max_parallel",
        env="KITH_MAX_PARALLEL",
        label="Searches at once",
        help="Read-only calls he may run together. Higher is faster on research-heavy "
        "work; too high and a rate-limited search provider starts refusing him.",
        default=6,
        group="context",
        minimum=1,
        maximum=16,
        unit="calls",
    ),
    Tunable(
        key="agent_strategy",
        env="KITH_AGENT_STRATEGY",
        label="How he leads agents",
        help="The skill that says when to start agents and how to split work between them. Its "
        "instructions ride in every session's prompt — the person's chat and every agent alike — "
        "so changing strategy is choosing or editing a skill, not changing code. Blank means no "
        "strategy: the agent tools are still there, with nothing telling him how to use them.",
        # `lead-dont-read` since 2026-10-20: the first real run under `divide-and-conquer` had
        # every handler keep reading the code it had just handed out. Both ship; this picks one.
        default="lead-dont-read",
        group="context",
        kind="text",
    ),
    # `subtask_rounds` and `builder_rounds` stood here: the round caps of the stripped-down
    # workers that agents replaced on 2026-10-20. An agent is a whole session and gets a session's
    # rounds. Stored values for them are ignored like any other unknown key.
    Tunable(
        key="scout_model",
        env="KITH_SCOUT_MODEL",
        label="Fast model for agents",
        help='The model an agent runs on when it is started with model="fast" — for reading, '
        "searching and reporting, where a smaller model is usually the right trade. Blank means "
        "the same model as everything else. (Kept under its old key, from when the only agents "
        "that used it were scouts.)",
        default="",
        group="context",
        kind="text",
    ),
    Tunable(
        key="strong_model",
        env="KITH_STRONG_MODEL",
        label="Strong model for agents",
        help='The model an agent runs on when it is started with model="strong" — for '
        "checking work against what was asked, or for the hardest part of a split. Blank means "
        "the same model as everything else.",
        default="",
        group="context",
        kind="text",
    ),
    Tunable(
        key="critic_model",
        env="KITH_CRITIC_MODEL",
        label="Model that judges screens",
        help="Looks at pictures of a screen he has built and names the worst things about how it "
        "looks, knowing nothing else about it. Blank means the conversation's own model. It has to "
        "be one that can see pictures; name one here if the model he thinks with cannot, or his "
        "screens go unjudged.",
        default="",
        group="context",
        kind="text",
    ),
    # `stop_after_delegating` stood here and is gone with the mechanism it drove — see the long
    # note in `services/agent_loop` where the `delegated` latch used to be. Short version: it
    # dated from when a conversation was an intake desk, it contradicted the chat directive
    # outright once that changed, and it was the largest single cause of a turn announcing a
    # plan and doing none of it.
    # `milestone_task_cap` stood here. It capped how many open tasks one milestone could hold,
    # and went with milestones: a cap on a container that no longer exists. A stored value for
    # it is ignored like any other unknown key.
    # -- memory ------------------------------------------------------------- #
    Tunable(
        key="live_tool_chars",
        env="KITH_LIVE_TOOL_CHARS",
        label="Tool output kept in full",
        help="Total characters of tool results carried forward intact. Should match the "
        "model's context: a 1M-token model can hold a whole turn's research, and "
        "trimming it makes him fetch the same pages again.",
        default=80_000,
        group="context",
        minimum=4_000,
        maximum=4_000_000,
        unit="characters",
    ),
    Tunable(
        key="mcp_connect_timeout",
        env="KITH_MCP_CONNECT_TIMEOUT",
        label="Waiting for an MCP server to start",
        help="How long a server gets to answer its first handshake. Servers installed by "
        "npx or uvx download on first run, so a short wait here reads as a broken server "
        "the first time and a working one after.",
        default=20.0,
        group="mcp",
        minimum=1.0,
        maximum=120.0,
        unit="seconds",
    ),
    Tunable(
        key="mcp_call_timeout",
        env="KITH_MCP_CALL_TIMEOUT",
        label="Waiting for an MCP tool",
        help="How long one call to another program's tool may take before he gives up on it "
        "and carries on. Too long and a hung server holds a whole turn; too short and a "
        "genuinely slow query looks like a failure.",
        default=30.0,
        group="mcp",
        minimum=1.0,
        maximum=300.0,
        unit="seconds",
    ),
    Tunable(
        key="keep_full_tool_results",
        env="KITH_KEEP_FULL_TOOL_RESULTS",
        label="Recent results always kept whole",
        help="A floor, so a few enormous pages can't squeeze out what he just read. "
        "Below about three he loses the thread between consecutive steps.",
        default=6,
        group="context",
        minimum=1,
        maximum=50,
        unit="results",
    ),
    Tunable(
        key="tool_stub_chars",
        env="KITH_TOOL_STUB_CHARS",
        label="Kept from a trimmed result",
        help="How much of an older result survives — enough to remember what it was "
        "about. Too small and he can't tell whether he already looked at something.",
        default=1_200,
        group="context",
        minimum=100,
        maximum=20_000,
        unit="characters",
    ),
    # `history_max_chars` stood here: the fold point for a model whose window was unrecorded,
    # while a known window folded at 80% of itself. Two thresholds measuring two different things,
    # and the one that applied on this install was 838,860 tokens. `fold_at_tokens` replaced both.
    Tunable(
        key="fold_at_tokens",
        env="KITH_FOLD_AT_TOKENS",
        label="Fold the conversation at",
        help="How large one request may grow before the older part of the conversation is folded "
        "into a brief — between messages and in the middle of a long one alike. Never more than "
        "80% of the model's window, so a small local model folds at its own size. Higher and every "
        "round re-reads more, and each time the prompt cache misses the whole of it is billed "
        "again; lower and he folds more often and works from a summary of more of the chat.",
        # 367k: where Claude Code compacts a native-1M model by default (its `auto` window is 400K;
        # code.claude.com/docs/en/model-config, read 2026-12-04). OpenCode waits until 85% of the
        # window. This was 200k, set from Sep 13-27 spend, when 80% of a million-token window
        # (838,860) let rounds over 300k reach 80% of the bill. Re-measured 2026-12-04 on a
        # 1,771-round agent tree: against 367k, 200k saved $3-6 of a $34 run but folded three to
        # six times as often, and nothing in the failed-call rate showed carrying more costs
        # quality. A fold replaces work he is still using with a summary of it; fold late.
        default=367_000,
        group="chat",
        minimum=20_000,
        maximum=4_000_000,
        unit="tokens",
    ),
    # -- rhythm ------------------------------------------------------------- #
    # `max_answer_tokens` stood here, labelled "Longest single answer", beside the Conversation
    # page's "Longest single reply" (`num_predict`). Only the second reached the request; the first
    # was read only when the second was -1. Set to 30,000 on this install while every round was
    # capped at 8,192 — two 16,384-token file writes were cut off under it on 2026-10-01.
    # Added 2026-10-21 with `kernel/turns`. Before it, every agent turn started the moment its mail
    # arrived: the first real run had 24 going at once, and a restart resumed them all together.
    Tunable(
        key="background_turns",
        env="KITH_BACKGROUND_TURNS",
        label="Agent turns at once",
        help="How many turns he may run at the same time on work you did not just type — agents, "
        "reminders, finished background jobs. The rest wait their turn; yours never wait. Higher "
        "finishes a big agent tree sooner and spends faster. A turn waiting on a question or on "
        "its own agents does not count. Claude Code runs twenty or more agents at once; four "
        "left a fifth agent of a small tree sitting in the queue.",
        default=16,
        group="limits",
        minimum=1,
        maximum=64,
        unit="turns",
    ),
    Tunable(
        key="session_cost_cents",
        env="KITH_SESSION_COST_CENTS",
        label="What one turn may spend",
        help="Money a single turn may run through before it stops itself and tells you — in "
        "cents, as the provider bills it. Every turn starts from zero, so saying 'carry on' "
        "gets a fresh allowance. This is the brake on a runaway turn: there is no cap on "
        "rounds. The token cap below is only a fallback for providers that report no cost.",
        default=300,
        group="limits",
        minimum=10,
        maximum=100_000,
        unit="cents",
    ),
    Tunable(
        key="session_token_cap",
        env="KITH_SESSION_TOKEN_CAP",
        label="Tokens one turn may spend (fallback)",
        help="Only used when the provider reports no cost. Counts tokens actually read — the "
        "uncached slice — not the whole prompt: at a 78% cache hit the two differ by more "
        "than fourfold, which is how a session that had spent 26 cents was stopped for "
        "running through 6.5 million 'tokens'.",
        default=20_000_000,
        group="limits",
        minimum=100_000,
        maximum=500_000_000,
        unit="tokens",
    ),
    # -- infrastructure ----------------------------------------------------- #
    Tunable(
        key="timezone",
        env="KITH_TZ",
        label="His clock",
        help="Reminders and schedules are interpreted in this zone. An IANA name, like Asia/Riyadh.",
        default="UTC",
        group="machine",
        kind="text",
    ),
    Tunable(
        key="ollama_host",
        env="OLLAMA_HOST",
        label="Ollama address",
        help="Where Ollama listens. Used for local models and — whatever he thinks "
        "with — for the embeddings behind memory search.",
        default="http://127.0.0.1:11434",
        group="machine",
        kind="text",
    ),
    Tunable(
        key="embed_model",
        env="KITH_EMBED_MODEL",
        label="Embedding model",
        help="Turns his memories into vectors so recall works by meaning. Runs locally "
        "even when he thinks in the cloud. Changing it invalidates existing vectors.",
        default="nomic-embed-text",
        group="machine",
        kind="text",
    ),
    Tunable(
        key="openrouter_provider",
        env="KITH_OR_PROVIDER",
        label="Pin OpenRouter to one upstream",
        help="Which host serves every round, chosen from the ones that actually serve the "
        "model you are on — price, quantization and measured speed are shown for each, because "
        "on OpenRouter the same model at the same name can be a different set of weights at "
        "fifty times the price. Blank routes by the preference below instead, which is the "
        "right answer until you have a reason: a pin is one host's uptime, and it does not "
        "move with you when you change model. While it is full, Kith waits for it, up to half "
        "an hour, because any other host reads the whole conversation again at full price.",
        default="",
        group="connections",
        kind="text",
        # The hosts are per-model and change through the day, so they cannot be `choices`.
        source="openrouter-endpoints",
    ),
    Tunable(
        key="require_provider_parameters",
        env="KITH_REQUIRE_PARAMS",
        label="Only route to fully-capable providers",
        help="Restrict OpenRouter to upstreams that support everything a request sends — tools, "
        "reasoning, prompt caching. On, a round never silently lands on a host that drops "
        "caching and pays full price; too strict and a model with one fussy provider goes dark.",
        # On, after measuring what off cost. Prompt caching is ~90% of the economics of a long
        # turn, and with this off a round can be served by a host that simply does not do it:
        # four recorded rounds on 2026-08-03 came back with `cachedTokens: 0` on prompts of
        # 24k-56k tokens, every one billed fresh, at a unit price ~8x the usual host as well.
        # The "goes dark" risk is real but it is loud and recoverable; paying full price for a
        # cache we asked for and did not get is silent and was running for days.
        default=True,
        group="connections",
        kind="bool",
    ),
    Tunable(
        key="prefer_provider_by",
        env="KITH_PREFER_PROVIDER_BY",
        label="Prefer providers by",
        help="How to order OpenRouter's hosts for a model when none is pinned: 'price' for the "
        "cheapest first and the fastest among hosts that cost the same, 'throughput' for the "
        "fastest, 'latency' for the quickest to start. Blank uses OpenRouter's own balancing, "
        "which is what let one session sit on a host charging fifty times the going rate for "
        "its whole life. Not a lock — fallbacks still apply if the preferred host is down. "
        "All three are ranked here rather than by OpenRouter's own sort, which has no tie-break "
        "and reads the headline prompt rate rather than the cache-read rate that bills most of "
        "a round. Whichever you pick, the other settles ties: same price, faster host wins; "
        "same speed, cheaper host wins.",
        default="price",
        group="connections",
        kind="text",
        # Blank is listed on purpose: it is a real answer, meaning "leave it to OpenRouter's own
        # balancing", and leaving it out of the list would make the default-restoring value
        # unreachable from the interface.
        choices=("price", "throughput", "latency", ""),
    ),
    Tunable(
        key="max_prompt_price",
        env="KITH_MAX_PROMPT_PRICE",
        label="Most to pay per million prompt tokens",
        help="A hard ceiling, in dollars per million prompt tokens. Covers the case ordering by "
        "price cannot: every cheap host busy and the fallback is the expensive one. 0 is off. "
        "Set it above the rate you normally see, not at it — at it, a small price move takes "
        "the model off the air.",
        default=0.0,
        group="limits",
        # `float`, and it has to be stated: `kind` defaults to "int", which silently coerced a
        # $0.50 ceiling to 0 — and 0 means *off*. A person setting a limit would have been told
        # nothing and gone on paying, which is worse than having no ceiling at all. Every real
        # value for this knob is below $1 on the model measured here.
        kind="float",
        minimum=0.0,
        maximum=1_000.0,
        unit="$/Mtok",
    ),
    Tunable(
        key="zero_data_retention",
        env="KITH_ZERO_DATA_RETENTION",
        label="Zero data retention",
        help="Route only to providers that don't log or train on requests. On keeps the 'runs "
        "on your machine' promise when he reaches the cloud; it also shrinks the provider pool, "
        "so a model served only by logging hosts becomes unavailable rather than merely pricier.",
        default=False,
        group="connections",
        kind="bool",
    ),
    Tunable(
        key="search_engine",
        env="KITH_SEARCH_ENGINE",
        label="OpenRouter search engine",
        help="Which backend the web plugin uses. Exa costs a flat amount per search; "
        "`native` varies by model and prices by context size.",
        default="exa",
        group="connections",
        kind="text",
        choices=("exa", "native"),
    ),
    Tunable(
        key="search_model",
        env="KITH_SEARCH_MODEL",
        label="Search carrier model",
        help="The plugin feeds results back through a model as prompt tokens, billed at "
        "that model's rate. Blank uses whatever he thinks with — point this at "
        "something cheap if he's on an expensive model.",
        default="",
        group="connections",
        kind="text",
    ),
    # -- voice ---------------------------------------------------------------- #
    # Why each default is the default — what was measured, against what — is written where the
    # model is used: `services/voice.py` and `services/voice_line.py`.
    Tunable(
        key="voice_hear_model",
        env="KITH_VOICE_HEAR_MODEL",
        label="Speech-to-text model",
        help="Writes down what you say: the mic, the talk key, voice mode, and “allow” or "
        "“deny” on a call. Any of OpenRouter's speech-to-text models; the default was the "
        "fastest accurate one measured, about half a cent a minute. Blank turns voice input off "
        "altogether — the mic and voice mode buttons go away and the talk key does nothing.",
        default="assemblyai/universal-3-6-pro",
        group="voice",
        kind="text",
    ),
    Tunable(
        key="voice_call_model",
        env="KITH_VOICE_CALL_MODEL",
        label="Live call model",
        help="The speech-to-speech model voice mode talks through: it hears you as you speak, "
        "answers small talk itself and passes work on to him. It has to be one OpenRouter serves "
        "over its realtime connection; one that is not is refused and voice mode falls back. "
        "Paid for by what is said, about six cents for a minute of back-and-forth on the "
        "default, which is the one this was built on. Another may keep worse manners: Grok's "
        "voice model, tried once, held the conversation and passed work on, but did not read "
        "out a permission request or a finished turn, and is paid for by the connected minute, "
        "silence included. Blank means no live call: voice mode waits for a pause, sends him "
        "what you said and reads his reply back — slower, and the only model thinking is the "
        "one you chat with.",
        default="openai/gpt-realtime-2.1",
        group="voice",
        kind="text",
    ),
    Tunable(
        key="voice_call_voice",
        env="KITH_VOICE_CALL_VOICE",
        label="Live call voice",
        help="The voice the call model speaks in, by that model's own name for it. Blank is "
        "whichever the model uses when it is not told.",
        default="marin",
        group="voice",
        kind="text",
    ),
    Tunable(
        key="voice_speak_model",
        env="KITH_VOICE_SPEAK_MODEL",
        label="Text-to-speech model",
        help="Reads his replies out when voice mode is not on a live call. Any of OpenRouter's "
        "text-to-speech models that can answer in mp3; about half a cent a reply on the "
        "default. Blank reads them in this computer's own voice, which is free and works "
        "offline.",
        default="x-ai/grok-voice-tts-1.0",
        group="voice",
        kind="text",
    ),
    Tunable(
        key="voice_speak_voices",
        env="KITH_VOICE_SPEAK_VOICES",
        label="That model's voices",
        help="The voice names the text-to-speech model has, separated by commas; the first is "
        "the one used until you pick another under Voice mode. They belong to the model: change "
        "the model and leave these, and it is asked for a voice it does not have, so every "
        "reply falls back to this computer's voice.",
        default="rex, leo, sal, eve, ara",
        group="voice",
        kind="text",
    ),
)

BY_KEY: dict[str, Tunable] = {knob.key: knob for knob in TUNABLES}


def for_key(key: str) -> Tunable:
    """The knob with this key, or a ValueError that says what's valid."""
    try:
        return BY_KEY[key]
    except KeyError:
        raise ValueError(f"unknown setting {key!r}") from None

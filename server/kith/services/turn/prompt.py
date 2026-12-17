"""Assembling the prompt one turn is sent.

The persona and the skill index at the head, the folded history, the attachments turned into
something a model can read, then what is true right now — the clock, the files he has open,
what he knows about this project. Everything between "here is what was said" and "here is
the request".

It lived in `api/routes/chat.py` because the chat route was the first caller. It was never
route work: `services/scheduler.py` reached up into that module for `_build_messages` when a
reminder needed a turn, which is how the arrow pointed the wrong way for months, and the fix at
the time was to move the *turn* out rather than the prompt.

**Order is the specification here, not a style.** `config.system` is the region
`llm/caching` treats as the stable head, so anything appended to it is billed at read price
after the first request and anything that moves invalidates the persona sitting in front of it.
The present-state block goes last, after the recent turns, because it carries the clock — the
one part guaranteed to differ every turn, and therefore the one part that must never sit inside
the cached prefix. On the wire it rides inside the user message that starts the turn, and it is
written to the transcript with that message, so the next turn replays it exactly where it was
sent rather than dropping it — see `openai_compat.with_context` for what the old placement cost.

`tool_chars` arrives as a number rather than being measured here. The fold needs to know how
big the tools block is, and asking would mean this module importing `kith.tools` — an adapter,
which nothing below it may import. The route measures it and passes it down, the same shape
`history.fold` already takes.
"""

from __future__ import annotations

import base64
import itertools
import re
from collections.abc import Callable
from pathlib import Path

from kith.config import model_capabilities, ollama_host
from kith.domain import present
from kith.infra import workspace as sandbox
from kith.services import agents, conversations, history, memory_context, project_context, task_list, touched
from kith.settings import AGENT_DB_PATH

#: What a conversation is for.
#:
#: This used to open with "CAPTURE, DON'T DO (most important)" — asked to build something, he
#: was to file a task, refuse to touch a work tool, and say roughly when he would get to it.
#: The intent was sound when a conversation could not carry a long job: it was the
#: wrong place for a long job, so it became an intake desk.
#:
#: The cost was that everything consequential happened at the intake desk anyway. Laying out a
#: project, deciding a roadmap, choosing what to build first — all of it lands in a
#: conversation, and a conversation was the one path with no round budget worth the name, no
#: loop detection, and no row in any log. He would file the work correctly and then be unable
#: to lift a finger, which reads as an assistant that does nothing.
#:
#: So a conversation is now where the work happens. He has the same tools, the same limits and
#: the same discipline he has when nobody is watching, and the difference between the two is
#: only that here you are present to redirect him.
#:
#: Points 3 and 4 are the other half of "do the work", and they were added after watching the
#: opposite failure. 3 used to read only "ASK WHEN IT WOULD CHANGE WHAT YOU BUILD" — being stuck
#: does not change what you build, so a turn that needed something had no sanctioned way to say
#: so and wrote a paragraph instead. 4 is the specific shape that keeps recurring: he states a
#: condition ("I won't mark it done until the evidence is in the logs"), and then treats it as
#: something that will happen to him rather than something to go and look at. Measured on two
#: consecutive turns with the full toolset and nothing narrowed: zero tool calls, 409,337 prompt
#: tokens, and the evidence already thirty-one minutes old in a log he never opened. The turn
#: after — same question, pushed — found it in three calls. See
#: `tests/test_being_blocked_is_a_question_not_a_stop.py`.
#:
#: Sentence case since 2026-10-27. The capitals were shouting four rules as if each outranked
#: everything else, and current models take that literally — OpenAI's GPT-5.6/6 guidance and
#: Anthropic's both say to keep emphasis for true invariants. Point 3 also stopped restating
#: the persona's rule on when to ask; it says only what is different here, which is the cost.
CHAT_DIRECTIVE = (
    "Your person is here, in this conversation, and can redirect you. That is the only thing "
    "this note adds to what you already know about how you work.\n\n"
    "1. Do the work. When they hand you something, start on it. Not 'I've noted that and I'll "
    "get to it' — read the file, run the command, make the change, and show them what "
    "happened.\n"
    "2. Lay out work of more than a couple of steps with `tasks` before you start, and tick it "
    "as you go — they see the list under the chat. Then start on the first step in the same "
    "breath.\n"
    "3. Asking is cheap here. When a choice would change what you build, or you are blocked, "
    "use `ask` — it holds the turn open for the answer. A guess dressed as a decision costs "
    "the whole task, and so does going quiet.\n"
    "4. A condition you state is a condition you check. 'I won't call it done until X' and 'I "
    "still need to confirm Y' are your next action, not something you are waiting on. Go and "
    "look — read the log, run the query, list the directory. Only if looking is genuinely not "
    "something you can do is it a question for them, and then it is `ask`, not a paragraph. "
    "Ending your turn with an unchecked condition is the one way to make no progress at all."
)

#: Where attachments land. Inside his folder on purpose: writing there needs no permission,
#: the path is short enough to type in a shell command, and it is somewhere a person would
#: think to look. Named for what it is rather than hidden.
ATTACHMENT_DIR = "inbox"

#: How much of a text attachment rides inside the message.
#:
#: Not a limit on what can be attached — the file is written to disk whatever its size, and the
#: path is always given. This is a limit on what is spent carrying it in the prompt. Twenty
#: thousand characters is a few thousand tokens: enough for a stack trace, a config, a long
#: instruction, or most of a source file, and small enough that pasting something enormous costs
#: a fraction of the window rather than the whole conversation.
TEXT_INLINE_CHARS = 20_000


def _conversation_chars(messages) -> int:
    """How much prose a message list carries — the number the fold is deciding about."""
    return sum(len(str(m.get("content") or "")) for m in messages)


def _build_messages(
    messages,
    config,
    conversation_id: str = "",
    _folded: dict | None = None,
    *,
    tool_chars: int = 0,
    schemas: list[dict] | None = None,
):
    """The persona, then the turns, then the state he is in right now.

    The order is a caching decision, and it is worth more than it looks. Everything a
    provider can reuse has to sit in an unchanging prefix: the persona and the turn
    CHAT_DIRECTIVE never change, so they go first and alone.

    What follows them changes constantly — the clock to the minute, how long since he
    last acted, whatever memory is present — and it used to be concatenated into
    the same system message. That is what made a repeated "hey" cost full price twice:
    the moment he replies, `last_activity_at` moves, "1 hour ago" becomes "just now", and
    the message is no longer byte-identical. Providers that cache automatically match at
    message granularity, so one changed word at the end discarded ~8,000 cacheable tokens
    at the start. Measured: identical consecutive messages, 0% cached; with the volatile
    part moved out, 99.7%.

    Putting it last is also the better prompt. It is the freshest thing he knows, and the
    CHAT_DIRECTIVE already sat at the end for exactly that reason.
    """
    out = []
    persona = (config.system or "").strip()
    if persona:
        # Byte-identical on every request Kith ever makes. Nothing else may join it.
        out.append({"role": "system", "content": f"{persona}\n\n{directive_for(conversation_id)}".strip()})
    # Fold the older turns of a long conversation into a running brief before replaying them,
    # so the prompt stops growing without bound. The brief sits here deliberately — after the
    # cached persona, before the recent turns — so it never disturbs the stable prefix, and it
    # is persisted so a fold is not re-run every turn. Below the size threshold this returns the
    # history untouched, so a short conversation is byte-for-byte what it was.
    folded, fresh = history.fold(
        messages,
        config,
        conversation_id,
        ollama_host(),
        tool_chars=tool_chars,
        framing=framing(config, conversation_id),
        schemas=schemas,
    )
    if fresh is not None and conversation_id:
        conversations.record_summary(conversation_id, fresh["through"], fresh["text"], fresh["mark"])
    # Reported rather than inferred by the caller. Comparing what went in against what comes
    # out cannot see a fold: this function also prepends the persona and appends the present
    # state, so a heavily folded turn can still produce a longer list than it was given.
    #
    # A fold is a *new* brief, and only that. This used to add `or len(folded) < len(messages)`,
    # which is also true of every turn that merely reuses the brief already stored — the older
    # turns are replaced by it on every turn after the first fold, at no cost and with no model
    # call. So once a conversation had folded once, every turn announced "Folding older turns —
    # summarising ≈201,124 tokens" before it began, and was written down as folded: measured on
    # a real one, 32 turns said so and 2 had.
    if _folded is not None:
        _folded.update(
            happened=fresh is not None,
            fromChars=_conversation_chars(messages),
            toChars=_conversation_chars(folded),
        )
    return _assemble(out, folded, conversation_id)


def as_sent(
    messages, config, conversation_id: str = "", *, tool_chars: int = 0, schemas: list[dict] | None = None
):
    """The same list a turn would send, built without sending anything or spending anything.

    For showing someone their own prompt. The question "what is actually in the context" has
    only ever been answerable in aggregate — the ledger's eleven categories — and a category is
    not the thing: "code he has read: 260k" cannot tell you *which* messages those are, in what
    order, or what any of them says.

    **It must not fold.** A real fold is a summarisation call, and a screen you open in order to
    look at something must never spend money to draw itself. `compact` already treats a
    summariser that comes back empty as "leave the history alone" — its own fail-safe, so a
    broken summariser never breaks a turn — which means handing it one that always returns ""
    reproduces the real prompt exactly in the two cases that matter (short enough not to fold; a
    stored brief that still covers it) and declines to invent one in the third.

    Returns ``(messages, fold_pending)``. ``fold_pending`` is True in that third case: the next
    real turn will summarise before it sends, so what is shown is what would go *if it did not*.
    Said out loud rather than papered over — this is a screen whose entire purpose is that the
    number on it is the number.
    """
    out = []
    persona = (config.system or "").strip()
    if persona:
        out.append({"role": "system", "content": f"{persona}\n\n{directive_for(conversation_id)}".strip()})

    folded, pending = history.fold_dry(
        messages,
        config,
        conversation_id,
        tool_chars=tool_chars,
        framing=framing(config, conversation_id),
        schemas=schemas,
    )
    return _assemble(out, folded, conversation_id), pending


def directive_for(conversation_id: str) -> str:
    """What follows the persona in the system message: `CHAT_DIRECTIVE` for a chat the person is
    in, and for an agent the framing that names its handler instead (`agents.directive`).

    After `config.system`, never inside it, so the cached head stays byte-identical across every
    session — the person's chat and all of its agents read the same persona from the cache.
    """
    return agents.directive(conversation_id) or CHAT_DIRECTIVE


def framing(config, conversation_id: str = "") -> Callable[[list[dict]], list[dict]]:
    """How a fold frames the part of the history it summarises: the persona in front, and every
    message replayed exactly as `_assemble` replays it.

    Handed to `history.fold` so a fold's request is a prefix of what the conversation last sent —
    same head, same bytes, on the same host — and is read from the cache rather than paid for in
    full. Built here because this module is the one that knows what the head is.
    """
    persona = (config.system or "").strip()
    head = (
        [{"role": "system", "content": f"{persona}\n\n{directive_for(conversation_id)}".strip()}]
        if persona
        else []
    )
    return lambda part: [*head, *_replayed(part)]


def _replayed(folded: list[dict]) -> list[dict]:
    """The folded history as the provider receives it — everything `_assemble` sends except the
    persona in front and the present-state block at the end."""
    out: list[dict] = []
    for message in folded:
        role = message.get("role")
        if role == "system":
            # The folded brief. Passed straight through — it carries no attachments. `_summary`
            # is carried with it (and nothing else): it is how the ledger tells folded
            # conversation apart from system instruction, and without it here the marker set at
            # the source is lost on the way to the prompt the ledger actually measures.
            out.append(
                {
                    "role": "system",
                    "content": str(message.get("content") or ""),
                    **({"_summary": True} if message.get("_summary") else {}),
                }
            )
            continue
        if role == "assistant" and message.get("tool_calls"):
            # A replayed tool call from an earlier turn (see `conversations.full_messages`).
            # Nothing to attach and no empty-content check applies — it carries no `content`
            # at all, that's not the same as having nothing to say.
            out.append(
                {"role": "assistant", "content": message.get("content"), "tool_calls": message["tool_calls"]}
            )
            continue
        if role == "tool":
            # A replayed tool result. Passed straight through, same reason.
            out.append(
                {
                    "role": "tool",
                    "tool_name": message.get("tool_name", ""),
                    "content": message.get("content", ""),
                    **_noted(message, "_whole", "_deduped"),
                }
            )
            continue
        if role not in ("user", "assistant"):
            continue
        # An assistant turn with nothing in it carries no information and is refused by some
        # providers outright — "the message at position N with role 'assistant' must not be
        # empty". Nothing writes one today (`record` skips empty text), but a conversation
        # that acquired one from any source would be *permanently* unusable: every later
        # message rebuilds the same history and fails the same way, with nothing on screen
        # to say why. Skipping it costs nothing and cannot be the wrong call.
        if message.get("role") == "assistant" and not str(message.get("content") or "").strip():
            continue
        # Diagrams first, and the order is load-bearing in both directions.
        # `_with_attachments` is the narrowing step — it rebuilds the message from role and
        # content alone, which is how internal keys are kept off the wire — so anything
        # downstream of it has already lost `diagrams` and silently does nothing. And it is the
        # step that can turn `content` into a list of parts for a vision model, which a note
        # cannot append to. Reversed, this once composed away a whole feature (the retired
        # canvas readings) and the unit test never noticed, because it called the step directly.
        out.append(
            {**_with_attachments(_with_diagrams(message)), **_noted(message, "_wake", "_asked", "_picture")}
        )
        # The present-state block this message was sent with on an earlier turn, put back where
        # it went. It is history now, not the present — the ledger counts it with the
        # conversation — but it has to be here, byte for byte, or the prompt stops matching the
        # one that turn sent at the very message the turn began with.
        for snapshot in message.get("_present") or []:
            out.append({"role": "system", "content": snapshot, "_present": True})
    return out


def _noted(message: dict, *keys: str) -> dict:
    """What the loop has to know about a message and the provider never sees: who wrote it, for a
    fold inside the turn to keep the person's words; what a pointer stands in for, for it to be
    put back when the fold takes what it points at."""
    return {key: message[key] for key in keys if message.get(key)}


def _assemble(out: list[dict], folded: list[dict], conversation_id: str) -> list[dict]:
    """Turn a folded history into the message list a provider receives.

    Shared by `_build_messages` and `as_sent` so a preview of the prompt cannot drift from the
    prompt. They differ in exactly one thing — whether they are allowed to pay for a fold — and
    everything after that decision has to be the same list or the screen is describing a request
    that is never made.
    """
    out = out + _replayed(folded)
    sizes: dict = {}
    # The subject comes off the folded history rather than being passed in, so a preview of
    # the prompt and the prompt itself cannot score memories differently — `as_sent` and
    # `_build_messages` both land here with the same list.
    now = _present_state(conversation_id, sizes, about=_subject(folded))
    # Built for the message that starts this turn, and only for one that has not been sent with
    # one already. Between turns — the context screen previewing what comes next — the last user
    # message has its own, and a fresh block is still shown at the end as what the next message
    # will carry.
    if now:
        # `_live` is for the ledger, not the provider — `openai_compat._to_openai` rebuilds
        # every message from role and content alone, so nothing internal can reach a host.
        # It earns its own line because this block is the one region rewritten every turn,
        # and therefore the one place where new context is nearly free to add: everything
        # ahead of it stays cached. Counted inside "System prompt", a block that has grown
        # to ten thousand tokens is indistinguishable from a large persona.
        out.append(
            {
                "role": "system",
                "content": now,
                "_live": True,
                # For the ledger, like `_live` itself — `openai_compat._to_openai` rebuilds every
                # message from role and content alone, so nothing internal reaches a host.
                "_project_chars": sizes.get("project", 0),
                # The text those characters are, for the context screen — see `_present_state`.
                "_project_text": sizes.get("project_text", ""),
                # Same reasoning as the line above it. Inside "Where he is right now" a plugin
                # digest is indistinguishable from the clock, and switching one off is the only
                # thing a person can do about that number — so they have to be able to see it.
                "_plugin_chars": sizes.get("plugins", 0),
            }
        )
    return out


def _plugin_digest(conversation_id: str, project: dict | None) -> str:
    """One line per plugin that has state and has been switched on to say so, or "".

    Wrapped, because this runs inside prompt assembly: a plugin fault must cost a line of
    context, never the turn. And it is resolved from what `_present_state` already knows rather
    than from ambient context vars — the conversation and the project are both settled here, and
    `report._sent` rebuilds this block outside a turn where those vars are not set.
    """
    try:
        from kith import settings as live
        from kith.services.plugins import state as plugin_state

        return plugin_state.digest(
            live.AGENT_DB_PATH,
            live.CONFIG_DB_PATH,
            conversation_id,
            int(project["id"]) if project and project.get("id") else None,
        )
    except Exception as exc:  # pragma: no cover - a plugin must not be able to break a turn
        print(f"[kith] plugins: could not build the digest ({exc})")
        return ""


#: What a refused diagram may say about itself. One line each, and few of them: a reply with five
#: broken diagrams has one problem, not five.
_DIAGRAM_LIMITS = {"diagrams": 4, "text": 300}


def _with_diagrams(message: dict) -> dict:
    """Append the flow scripts that would not compile, as a note under their message.

    He draws an animated diagram, the choreography names a node that is not in the graph or a hop
    with no arrow under it, and the animation is refused — the picture is still shown, and one
    line under it says why. On their screen. He cannot see their screen, so without this the same
    broken route comes back in the next reply and the one after that, and the only way it is ever
    fixed is the person typing the error out by hand.

    The validator's own words, unedited, because they are already the fix: "unknown node
    \"UserTypesEmail\" in a route — nodes in this diagram: Core, Gateway, IdP, User" is the
    mistake, the vocabulary and the correction in one line.

    A note under what they said rather than a message of its own: a diagram that did not animate
    is not a question, and this app has been burned by machinery that invents user messages. A
    note is visible in the transcript, foldable like everything else, and impossible to forget to
    render. Clamped rather than trusted, because it arrives over an HTTP request that anything
    local can make.
    """
    refused = [
        line.strip()[: _DIAGRAM_LIMITS["text"]]
        for line in (message.get("diagrams") or [])
        if isinstance(line, str) and line.strip()
    ][: _DIAGRAM_LIMITS["diagrams"]]
    without = {k: v for k, v in message.items() if k != "diagrams"}
    content = message.get("content")
    if not refused or not isinstance(content, str):
        return without

    head = (
        "An animated diagram in your last reply did not run — its flow script would not compile, "
        "so the diagram was drawn without the animation:"
    )
    lines = "\n".join(f"- {line}" for line in refused)
    return {**without, "content": f"{content}\n\n{head}\n{lines}".strip()}


def _with_attachments(message: dict) -> dict:
    """Turn a message with attachments into something he can actually use.

    Every attachment is written into his folder first, and *then* the question of what the
    model can see is asked. That order is the whole design.

    The old version got both halves wrong. Images were inlined without checking whether the
    model had vision at all — the docstring claimed it checked and the code did not. And a
    non-image was reduced to "[They attached: report.pdf. Read it with your own tools.]" with
    no path, no bytes, and nothing written anywhere: he was told to open a file that did not
    exist. Meanwhile the composer only accepted `image/*`, so the file branch could not run
    even in principle.

    Writing it down first means the fallback is real. A model with no vision still gets told
    about the picture and where it is, and he can open it with his own tools — `sips` for its
    size, python for its pixels — which is a worse answer than seeing it and a much better one
    than the attachment silently evaporating.
    """
    text = message.get("content", "") or ""
    attachments = [a for a in (message.get("attachments") or []) if isinstance(a, dict)]
    if not attachments:
        return {"role": message["role"], "content": text}

    saved: list[tuple[dict, str]] = []
    for attachment in attachments:
        try:
            saved.append((attachment, _save_attachment(attachment)))
        except Exception as exc:
            saved.append((attachment, f"(could not be saved: {exc})"))

    can_see = bool(model_capabilities().get("images"))
    inline = [a for a, _ in saved if str(a.get("kind")) == "image" and a.get("data")] if can_see else []

    lines = []
    for attachment, where in saved:
        name = str(attachment.get("name") or "a file")
        seeing = " (shown to you below)" if attachment in inline else ""
        lines.append(f"- `{where}`{seeing}" if where.startswith("inbox/") else f"- {name} {where}")
    note = "They attached:\n" + "\n".join(lines)
    if not can_see and any(str(a.get("kind")) == "image" for a, _ in saved):
        note += "\n\nYou cannot be shown images with this model, so open it yourself if it matters."
    text = f"{text}\n\n{note}".strip()

    # Text is given, not referred to.
    #
    # Everything above answers "where is this file" — the right answer for a PDF or a spreadsheet,
    # which he opens with his own tools because he has a computer. It is the wrong answer for text.
    # The composer lifts a large paste out of the message and carries it alongside as a file, so
    # pointing at the path would mean the log someone just handed him costs a tool call to read,
    # on the one kind of attachment whose entire content is already in the request.
    for attachment, where in saved:
        block = _text_block(attachment, where)
        if block:
            text = f"{text}\n\n{block}".strip()

    if not inline:
        return {"role": message["role"], "content": text}
    parts: list[dict] = [{"type": "text", "text": text}] if text else []
    parts += [{"type": "image_url", "image_url": {"url": str(image["data"])}} for image in inline]
    return {"role": message["role"], "content": parts}


def _text_block(attachment: dict, where: str) -> str:
    """A text attachment's actual contents, fenced and named — or "" if this is not one.

    Truncation says so, out loud and in the same breath as the path.
    A silently shortened file is the worst version of this: he reads what he was given, believes
    it is the whole thing, and answers confidently about a config whose second half he never saw.
    """
    if str(attachment.get("kind")) == "image":
        return ""
    media = str(attachment.get("mediaType") or "")
    if not (media.startswith("text/") or media in ("application/json", "application/xml")):
        return ""

    data = str(attachment.get("data") or "")
    if not data:
        return ""
    try:
        payload = data.split(",", 1)[1] if data.startswith("data:") and "," in data else data
        body = base64.b64decode(payload, validate=False).decode("utf-8", errors="replace")
    except Exception:
        # Undecodable means it was never really text. The path above still stands, and he can open
        # it however he likes — which is a better answer than a block of replacement characters.
        return ""
    if not body.strip():
        return ""

    name = str(attachment.get("name") or "attachment")
    if len(body) > TEXT_INLINE_CHARS:
        kept = body[:TEXT_INLINE_CHARS]
        return (
            f"`{name}` — the first {TEXT_INLINE_CHARS:,} characters of {len(body):,}. "
            f"The whole file is at `{where}`; read it if the rest matters.\n"
            f"```\n{kept}\n```"
        )
    return f"`{name}`:\n```\n{body}\n```"


def _save_attachment(attachment: dict) -> str:
    """Write one attachment into his folder and return the relative path.

    Relative, because the persona tells him to prefer relative paths and to write them in
    backticks — which makes the path a link his person can click, so an attachment they sent
    is one they can also open again from the reply.
    """
    data = str(attachment.get("data") or "")
    if not data:
        raise ValueError("no data was sent")
    payload = data.split(",", 1)[1] if data.startswith("data:") and "," in data else data
    raw = base64.b64decode(payload, validate=False)

    # Their filename, not a generated one — he is going to talk about this file to them, and
    # "inbox/receipt-march.pdf" is a thing they recognise. Stripped of anything that could
    # walk out of the folder.
    name = Path(str(attachment.get("name") or "attachment")).name
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip() or "attachment"

    folder = sandbox.root() / ATTACHMENT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    if target.exists() and target.read_bytes() != raw:
        # A second, different file with the same name. Overwriting would silently replace
        # something they sent earlier and might still be talking about.
        stem, suffix = target.stem, target.suffix
        for n in itertools.count(2):
            candidate = folder / f"{stem}-{n}{suffix}"
            if not candidate.exists() or candidate.read_bytes() == raw:
                target = candidate
                break
    target.write_bytes(raw)
    return f"{ATTACHMENT_DIR}/{target.name}"


#: What the whole present-state block may cost, in characters.
#:
#: **One number, owned here, because the absence of one was the bug.** This block used to be
#: seven independent caps — `project_context.LIMITS` at {8, 10, 6}, thirty core memories, eight
#: recent, eight channel messages, 600 characters of project description, three milestones
#: ahead — every one of them defensible alone and none of them aware of the others. Nothing in
#: the codebase could answer "and how much is all of this together", so nobody asked, and the
#: answer on a real machine was 13,362 characters on a conversation that had been asked nothing.
#:
#: Roughly 1,200 tokens. Chosen against what the block is *for* rather than against the window:
#: this is the freshest thing he knows and the last thing he reads before the request, and it
#: has to stay small enough that it reads as orientation rather than as a second prompt. The
#: window has nothing to do with it — there was a megabyte of room on the machine where this
#: block reached thirteen thousand characters, and the room is exactly why nobody noticed.
PRESENT_BUDGET = 4_800


def _subject(messages: list[dict]) -> str:
    """What this conversation is about, as text to score memories against.

    The person's own words only. An assistant turn is mostly its own prose and would score its
    own recollections back in — a memory he mentioned once would then keep itself resident by
    having been mentioned, which is a feedback loop rather than a relevance signal.

    Recent rather than all: a long conversation has moved on, and matching against its whole
    history surfaces what it *used* to be about.
    """
    said = [
        str(m.get("content") or "")
        for m in messages
        # A wake is the harness speaking in the person's slot, not the person.
        if m.get("role") == "user" and isinstance(m.get("content"), str) and not m.get("_wake")
    ]
    return "\n".join(said[-_SUBJECT_TURNS:])


#: How many of the person's recent messages define the subject. Three is a question, its
#: correction, and the follow-up — the span over which a chat is still about one thing.
_SUBJECT_TURNS = 3


def _present_state(conversation_id: str = "", _sizes: dict | None = None, *, about: str = "") -> str:
    """Everything about him that is true only at this moment, and everything about the project
    he is in — within one budget, with the sources competing for it.

    Two regions. The first is about *him* — the clock, his memories, what he last did. The
    second is about **one project**, and until it existed there was no such region:
    every active project and every active task across all of them arrived on every turn with no
    project named on any row.

    So the project is resolved *once*, here, and everything downstream is told the answer rather
    than working it out again. `project_context.block` carries the project; `project_context`
    names the rest and says no more about them. Never both descriptions: two blocks describing
    the same tasks in different words is worse than either one alone.

    **The budget is the second half of that fix, and the more important one.** Scoping decides
    what is *eligible*; it cannot decide what is too much, because every source judged its own
    size against its own constant. `domain.present.allocate` ranks what was gathered and returns
    what fits — essentials unconditionally, then by tier, then by how much each has to do with
    `about`. A block that loses is not truncated mid-sentence; it is left out, and `recall`,
    `list_projects` reaches every project on request.
    """
    project = project_context.resolve(AGENT_DB_PATH, conversation_id)
    project_id = int(project["id"]) if project else None
    candidates: list[present.Block] = []

    # Essential: the clock. Wrong by its absence rather than merely poorer for it.
    #
    # **The channel used to sit beside it, and is gone on purpose.** It was the two-way inbox of
    # July — his reach-outs, your replies — and it stopped being that when the inbox became a
    # read-only alerts panel: nothing in the window or the CLI posts a reply any more. What kept
    # arriving in that table was the harness's own bookkeeping about *other* conversations —
    # questions parked in some chat, a session stopped at its budget, a deliverable filed — 255
    # of 257 rows, rendered here as "You: …" so he read them as things he had told you, in the
    # essential tier so no budget could drop them. A brand-new "hey" opened on eight of them and
    # he answered those instead of you. Every one of them already lives in the conversation it
    # is about; the alerts panel is where you see them all.
    candidates.append(
        present.Block("clock", memory_context.presence_block(AGENT_DB_PATH), tier=present.ESSENTIAL)
    )

    # Named, not described, whether or not this conversation is in one of them. He has to be
    # able to recognise that something belongs elsewhere, and nothing more than that.
    candidates.append(
        present.Block(
            "projects",
            # Narrowed on `project_id` rather than on `project`, so the type follows the value
            # the call actually takes. Branching on `project` left `project_id` as `int | None`
            # to a parameter that takes an `int` — true at runtime, and not something a reader
            # or a checker should have to prove.
            project_context.others(AGENT_DB_PATH, project_id)
            if project_id is not None
            else project_context.named(AGENT_DB_PATH),
            tier=present.NICE_TO_HAVE,
        )
    )

    # Scoped twice now: to the project, and to what is being discussed. See `context_block` —
    # `recall` means "reach for it", and it had been arriving unasked for every memory in the
    # database. Worth having rather than essential: being without a memory costs a tool call.
    # The project joins what memories are scored against, and only for a chat that is in one.
    #
    # The person's words alone are a signal that flickers: "can you look at that again" scores
    # zero against every memory in the database, so a short message carries no project memory
    # while the message that happened to name the project carries all of it. Memory that comes
    # and goes with the phrasing of the last sentence is worse than memory that is simply
    # absent, because it looks like it is working. A bound chat is *about* its project by
    # construction, and the name and description are already known here.
    #
    # Not a free pass: the project's words widen the subject, they do not lower the bar, so a
    # memory about something else still has to clear `RELEVANT_ENOUGH` against them.
    subject = about
    if project:
        subject = f"{about}\n{project.get('name') or ''}\n{project.get('description') or ''}"
    remembered = memory_context.context_block(AGENT_DB_PATH, project_id=project_id, about=subject)
    candidates.append(
        present.Block(
            "memory",
            f"[Your memory right now]\n{remembered}" if remembered else "",
            tier=present.WORTH_HAVING,
            trimmable=True,
        )
    )
    # What he knows about the project he is in. Injected rather than fetched, deliberately:
    # a file he has to remember to open is a file he will not open, which is the shape of
    # nearly every failure this codebase has a comment about. That reasoning now covers the
    # whole project — its plan, its columns, its folder's standing against the remote — and not
    # just `memory.md`, for exactly the same reason.
    #
    # The one region that does not compete on relevance. A conversation bound to a project is
    # *about* that project by construction, so scoring it against the last three messages would
    # only ever punish it for being asked a question in different words than the roadmap uses.
    #
    # It bids as sections, not as one block — see `project_context.sections` for the measurement
    # that made that necessary. The order of the scores is the order of what he cannot work
    # without: which project and what is in flight, then what somebody handed him or left in the
    # folder, then his own memory of it, which is the one part that grows without bound and so
    # the one that takes whatever room is left rather than deciding how much there is. Above the
    # memories that were scored for this conversation for the same reason — a core memory is a
    # few lines, and it must not be starved by a file that is tens of thousands of characters.
    bids = {
        "project": (1.0, True),
        # Second only to the board, which it must never evict: a "Working here" section can be
        # as long as anyone makes it, and the task list is what the turn cannot work without.
        "project_standing": (0.9, True),
        "project_references": (0.7, False),
        "project_memory": (-0.5, True),
    }
    for key, text in project_context.sections(AGENT_DB_PATH, project):
        score, trimmable = bids.get(key, (0.5, False))
        candidates.append(
            present.Block(key, text, tier=present.WORTH_HAVING, score=score, trimmable=trimmable)
        )
    # What his plugins are holding, one capped line each.
    #
    # **Here rather than in `config.system` beside `skills.index()`**, and that placement is the
    # whole cost story. `caching.stable_head` matches the head of the system message against
    # `config.system` itself, so a digest that varies per turn appended there moves the seam on
    # every request — and on Anthropic the tools block sits *ahead* of system in the cache
    # ordering, so it re-bills the persona and every tool schema at write price. Measured shape
    # of that failure elsewhere in this file: identical consecutive messages, 0% cached, versus
    # 99.7% once the volatile part moved out.
    #
    # This block is the one region rewritten every turn, so everything ahead of it stays cached
    # and a digest here costs one small cache write per turn and nothing else.
    from_plugins = _plugin_digest(conversation_id, project)
    candidates.append(present.Block("plugins", from_plugins, tier=present.NICE_TO_HAVE, trimmable=True))
    # Last, so it is the closest thing to what was just asked. Everything above is about him or
    # about the project; this is the only part that is about the conversation, and it is the part
    # that stops him opening a file he has already read — measured at 54% of every read he makes.
    #
    # Top tier, and it earns that: every other block here is something he might want, and this
    # one is the only block that *saves* a call rather than offering one. Trimmable, because it
    # is a list of paths and the oldest are the ones he is least likely to open again.
    candidates.append(
        present.Block(
            "touched",
            touched.manifest(AGENT_DB_PATH, conversation_id),
            tier=present.WORTH_HAVING,
            score=1.0,
            trimmable=True,
        )
    )

    # The agents this session started, and where each one is. Essential when there are any: a
    # handler that cannot see its agents asks them how they are doing, or starts a second one
    # for work already out — and it is a few lines.
    candidates.append(present.Block("agents", agents.agents_block(conversation_id), tier=present.ESSENTIAL))
    # The conversation's task list. Essential for the same reason: after a fold, the call that set
    # it up is summarised away, and this is the only place the list survives.
    candidates.append(present.Block("tasks", task_list.block(conversation_id), tier=present.ESSENTIAL))

    kept = present.allocate(candidates, PRESENT_BUDGET)
    # Reported out rather than measured by the caller, because only this function knows which of
    # the blocks it joined was which — and now, which of them survived. The ledger reads it:
    # inside "Where he is right now" the project region is indistinguishable from the clock, and
    # it is the largest thing in there by an order of magnitude. Measured *after* allocation, so
    # the number is what was sent rather than what was offered.
    if _sizes is not None:
        by_key = {block.key: len(block.text) for block in kept}
        # Every surviving section of the project region, as one number and one text. The number
        # is what the ledger shows; the text is what the context screen splits the block by, and
        # it has to be the text that was *sent* — a section trimmed to fit no longer matches the
        # full region, so removing the full region from the block silently removed nothing.
        mine = [block for block in kept if block.key.startswith("project") and block.key != "projects"]
        _sizes["project_text"] = "\n\n".join(block.text for block in mine)
        _sizes["project"] = len(_sizes["project_text"])
        _sizes["plugins"] = by_key.get("plugins", 0)
    return "\n\n".join(block.text for block in kept).strip()

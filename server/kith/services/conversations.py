"""Every conversation, kept.

Chat used to be a thing that happened and then was gone. The interface held the messages
in React state, the server held none of them, and closing the window or reloading the page
ended the conversation permanently — along with everything he had worked out in it. For an
agent whose whole premise is continuity, that was the largest hole in the project.

**Two stores, on purpose, and the split is the point.**

*The transcript is a file.* One JSONL per conversation in ``~/Kith/.kith/conversations``,
appended to and never rewritten. Append-only is what makes "I don't want to lose any info"
a property of the format rather than a promise: a crash mid-write costs the last line, not
the file, and there is no schema migration that can ever eat one. It is plain text, so it
survives this program — grep it, read it in a text editor, copy it to another machine, open
it in ten years. A database that only Kith can read is a database that dies with Kith.

*The index is a table.* Titles, times, message counts and the OpenRouter session id live in
SQLite, because "list my conversations, newest first" over hundreds of files is a query, not
a directory scan. The index can always be rebuilt from the files; the files can never be
rebuilt from the index. That asymmetry is which one is the source of truth.

**The session id is per conversation, not per install.** OpenRouter uses it for provider
stickiness, and a conversation is exactly the unit that wants to stay on one warm cache: its
prefix is shared across every turn in it and shared with nothing else. One id for the whole
install kept unrelated chats fighting over the same upstream.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kith.infra.db import repositories as repo
from kith.kernel import live_turns
from kith.services import canvas_view, corrections, questions

#: Cap on a title. Long enough to recognise a conversation, short enough for a sidebar.
TITLE_CHARS = 60

#: How much of the first message becomes the fallback title.
_TITLE_SOURCE_CHARS = 200


def directory() -> Path:
    """Where transcripts live. Inside the workspace, so a backup of his folder is a
    backup of his conversations too."""
    from kith.infra import workspace

    place = workspace.internal() / "conversations"
    place.mkdir(parents=True, exist_ok=True)
    return place


def transcript_path(conversation_id: str) -> Path:
    return directory() / f"{conversation_id}.jsonl"


@dataclass(frozen=True)
class Conversation:
    id: str
    title: str
    session_id: str
    created_at: str
    updated_at: str
    messages: int
    #: Where the conversation was left — the opening line of the last thing he said in it.
    last_said: str = ""
    #: What this session is working on, and whether it keeps going without being asked.
    #: Both are properties of the conversation rather than of the app, which is what makes
    #: two projects at once possible: you switch sessions and the work switches with you.
    project_id: int | None = None
    working: bool = False
    #: Blocked on an answer from you. The more actionable of the two: working needs nothing from
    #: you, waiting needs only you.
    waiting: bool = False
    #: When this conversation is an agent: the session that started it, its name there, and its
    #: lifecycle. See `services/agents`.
    parent_id: str | None = None
    agent_name: str = ""
    agent_state: str = ""
    #: For a session with agents under it: how many are open, and how many are busy right now.
    agents: int = 0
    agents_working: int = 0

    def public(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "sessionId": self.session_id,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "messages": self.messages,
            "lastSaid": self.last_said,
            "transcript": str(transcript_path(self.id)),
            "projectId": self.project_id,
            "working": self.working,
            "waiting": self.waiting,
            "parentId": self.parent_id,
            "agentName": self.agent_name,
            "agentState": self.agent_state,
            "agents": self.agents,
            "agentsWorking": self.agents_working,
        }


def start(agent_db: Path, first_message: str = "") -> dict:
    """Open a conversation and return it.

    The id is a timestamp plus a short random suffix — sortable by name in a file listing,
    which is what you want the moment you are looking at the folder in Finder rather than
    through the app.

    Milliseconds are in it because seconds are not enough: two conversations opened in the
    same second sorted by their random suffix instead, which quietly made the sentence
    above false exactly when someone was clicking quickly.
    """
    now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"{int(now % 1 * 1000):03d}"
    conversation_id = f"{stamp}-{uuid.uuid4().hex[:6]}"
    session_id = f"kith-{uuid.uuid4().hex[:16]}"
    title = title_from(first_message) if first_message else "New conversation"
    repo.conversations.create(agent_db, conversation_id, title, session_id)
    transcript_path(conversation_id).touch()
    _append(conversation_id, {"type": "start", "at": _now(), "title": title, "sessionId": session_id})
    return get(agent_db, conversation_id)


def get(agent_db: Path, conversation_id: str) -> dict:
    row = repo.conversations.get(agent_db, conversation_id)
    if not row:
        raise KeyError(conversation_id)
    return _to_public(row)


def recent(agent_db: Path, limit: int = 50, *, chats_only: bool = False) -> list[dict]:
    """Newest first, each row carrying where its conversation was left.

    A row written before there was a column for that has it read out of its transcript here,
    once, and written back. Doing it on the way past rather than in the migration keeps the
    upgrade from opening a hundred and fifty files, and keeps the cost on the list that
    actually asked — and it is the last line of each file, not the whole of it.
    """
    rows = repo.conversations.recent(agent_db, limit, chats_only=chats_only)
    # Which of these are working right now.
    #
    # `working` has been on the public shape all along and nothing ever set it: it was read from
    # `row.get("working")`, and there is no such column — so the history panel's "still working"
    # dot, the only sign the app had that a conversation you were not looking at was alive, could
    # never light up. It is not a column because it is not a fact about a row; it is what is
    # happening in memory this second, which only `live_turns` knows.
    live = set(live_turns.live())
    # And which are blocked on you, which is the one worth crossing the room for.
    blocked = set(questions.waiting())
    under = _agents_under(agent_db, live)
    for row in rows:
        row["working"] = str(row.get("id") or "") in live
        row["waiting"] = str(row.get("id") or "") in blocked
        row["agents"], row["agents_working"] = under.get(str(row.get("id") or ""), (0, 0))
        if row.get("last_said") or not int(row.get("messages") or 0):
            continue
        said = _last_said(transcript_path(str(row.get("id") or "")))
        if said:
            row["last_said"] = said
            repo.conversations.set_last_said(agent_db, str(row["id"]), said)
    return [_to_public(row) for row in rows]


def _agents_under(agent_db: Path, live: set[str]) -> dict[str, tuple[int, int]]:
    """For every session with open agents beneath it: how many, and how many are busy.

    One read of every agent row rather than a walk per listed conversation — the list is fetched
    on every turn change, and a conductor's tree can be deep.
    """
    rows = repo.conversations.agents_in(agent_db, ("working", "waiting", "done", "stopped"))
    parent = {str(one["id"]): str(one.get("parent_id") or "") for one in rows}
    counts: dict[str, list[int]] = {}
    for one in rows:
        # Working means a turn running or about to — not waiting on its own agents, which are
        # counted themselves. Counting both would show a parent and its child as two at work.
        busy = str(one["id"]) in live or one.get("agent_state") == "working"
        seen: set[str] = set()
        above = parent.get(str(one["id"]), "")
        while above and above not in seen:
            seen.add(above)
            tally = counts.setdefault(above, [0, 0])
            tally[0] += 1
            tally[1] += 1 if busy else 0
            above = parent.get(above, "")
    return {key: (value[0], value[1]) for key, value in counts.items()}


def session_id(agent_db: Path, conversation_id: str) -> str:
    """The OpenRouter stickiness id for this conversation, if it has one."""
    row = repo.conversations.get(agent_db, conversation_id)
    return str(row.get("session_id") or "") if row else ""


def provider_order(agent_db: Path, conversation_id: str, model: str) -> tuple[str, ...]:
    """The upstreams this conversation prefers for `model`, best first, or empty if never
    settled for it. An order ranked for another model names that model's hosts, which
    `provider.order` silently ignores — so it is not an order at all here."""
    row = repo.conversations.get(agent_db, conversation_id)
    if not row or str(row.get("provider_model") or "") != model:
        return ()
    raw = str(row.get("provider_order") or "")
    return tuple(slug for slug in raw.split(",") if slug)


def remember_provider_order(agent_db: Path, conversation_id: str, order: tuple[str, ...], model: str) -> None:
    """Settle it, once per model. A conversation that already has one for this model is left
    where it is."""
    if conversation_id and order:
        repo.conversations.remember_provider_order(agent_db, conversation_id, ",".join(order), model)


def record(
    agent_db: Path,
    conversation_id: str,
    role: str,
    content: str,
    extra: dict | None = None,
    closing: str = "",
) -> None:
    """Append one message to the transcript and touch the index.

    ``closing`` is the part of a reply it ended on, when the reply is a whole turn's words.

    Written before anything else happens with it: a message recorded after a reply is a
    message lost when the reply fails.
    """
    if not conversation_id:
        return
    entry: dict[str, Any] = {"type": "message", "at": _now(), "role": role, "content": content}
    if extra:
        entry.update(extra)
    _append(conversation_id, entry)
    # His word, kept on the index row as well as in the file: the sidebar reads a hundred and
    # fifty of these at a time and cannot open a hundred and fifty transcripts to do it.
    repo.conversations.touch(
        agent_db,
        conversation_id,
        # A `system` message is the harness speaking — a reminder firing, a background task
        # coming back — and nobody counts those when they say how long a conversation is.
        delta=0 if role == "system" else 1,
        # `or None` so a reply that is nothing but a code block leaves the last readable
        # line standing rather than blanking the row.
        last_said=(outcome_from(closing or content) or None) if role == "assistant" else None,
    )
    # First real words become the title, replacing the placeholder.
    row = repo.conversations.get(agent_db, conversation_id)
    if row and role == "user" and str(row.get("title") or "") in ("", "New conversation"):
        repo.conversations.rename(agent_db, conversation_id, title_from(content))
    if role == "user":
        # Here because every message of theirs is written here, however it was sent.
        corrections.heard(conversation_id, content, extra)


def record_event(conversation_id: str, kind: str, payload: dict) -> None:
    """Append something that is not a message — a tool call, a token count, an error.

    In the transcript but not counted as a message, because "12 messages" should mean
    what a person would count, and because losing the shape of a turn is losing most of
    what made it interesting.
    """
    if not conversation_id:
        return
    _append(conversation_id, {"type": kind, "at": _now(), **payload})


def record_summary(conversation_id: str, through: int, text: str, mark: str = "") -> None:
    """Persist the running brief that folds the older part of the conversation.

    An ordinary transcript event, so it rides the same append-only file everything else does
    — a brief written mid-turn survives a crash the way a message does. ``through`` is how many
    of :func:`full_messages` it covers, so the next turn knows how much is already folded, and
    ``mark`` identifies the message after that — see `history.covered_by`, which checks it.
    """
    record_event(conversation_id, "summary", {"through": int(through), "text": text, "mark": mark})


def latest_summary(conversation_id: str) -> dict:
    """The most recent folded brief, or ``{}`` if the conversation has never been folded.

    Last-write-wins by walking the append-only file: each fold appends a new summary event
    covering more of the conversation, and only the last one is current.
    """
    found = summaries(conversation_id)
    return found[-1] if found else {}


def summaries(conversation_id: str) -> list[dict]:
    """Every folded brief, oldest first — see `history.prior_brief` for why one is not enough."""
    return [_brief_from(entry) for entry in read(conversation_id) if entry.get("type") == "summary"]


def _brief_from(entry: dict) -> dict:
    return {
        "through": int(entry.get("through") or 0),
        "text": str(entry.get("text") or ""),
        "mark": str(entry.get("mark") or ""),
    }


def latest_reading(conversation_id: str) -> dict:
    """The most recent context reading, or ``{}`` on a conversation that has never had a turn.

    Same last-write-wins walk as :func:`latest_summary`, and for the same reason: one of these
    is written per turn, each describes the window as that turn left it, and only the last one
    is still true.

    Exists because a reading is only ever taken *by a turn*, and `/fold` is not a turn. Asking a
    fold to say how full the window is afterwards means starting from the last real measurement
    rather than inventing a fresh one.
    """
    found: dict = {}
    for entry in read(conversation_id):
        if entry.get("type") == "context":
            found = entry
    return found


def messages(conversation_id: str) -> list[dict]:
    """The conversation, prose only — what the client shows and starts a fresh chat from.

    Only user and assistant text. See :func:`full_messages` for the version a real turn
    actually replays, which carries tool history forward too.
    """
    out = []
    for entry in read(conversation_id):
        if entry.get("type") == "message" and entry.get("role") in ("user", "assistant", "system"):
            # A wake reads as a `user` turn here for the same reason it does in `full_messages`:
            # this is a prompt view, and a prompt ends in something to answer.
            role = "user" if entry["role"] == "system" else entry["role"]
            out.append({"role": role, "content": entry.get("content") or ""})
    return out


def full_messages(conversation_id: str) -> list[dict]:
    """The conversation a real turn replays — prose, and every tool call with its result.

    Where :func:`messages` drops all of that, this puts it back: a new turn should
    remember what the last one actually read and ran, not just what it said. That is a
    deliberate tradeoff, not a free lunch — a tool result from hours ago is replayed as
    though it were still true, which it might not be. Matching how the field generally
    treats this axis (Claude Code keeps tool history until it compacts, rather than
    dropping it every turn) rather than trying to time-box around the staleness risk.

    **It must rebuild what the turn sent, byte for byte**, because the next turn's cache is
    exactly as long as the stretch where it does. One call per assistant message, each beside
    its own result — the shape `agent_loop` itself appends, so the two agree by construction —
    with the round's text on its first call, and the turn's closing message holding the last
    round's words rather than every word of the turn glued together. A result that went out as
    a pointer is replayed as the pointer (`_point_again`). What is still not replayed, on
    purpose: directives, which are turn-local, and pictures, whose bytes the transcript drops.
    ``pending`` is keyed by the transcript's own per-turn call id (unique
    only within the turn that produced it — the agent loop resets its counter at the start
    of every real turn) and is cleared at every user message rather than trusted to stay
    unique for the whole file, so a crashed turn's orphaned call can never be mistaken for
    a later turn's reuse of the same id. A call with no matching result — the turn crashed
    mid-call — is left out entirely: a provider refuses a ``tool_calls`` message it cannot
    pair to one, which would fail the whole request that tried to replay it.
    """
    out: list[dict] = []
    pending: dict[str, dict] = {}
    turn = 0
    #: Which turn each `tool` message in `out` came from, so the old ones can be found once the
    #: newest turn is known — which it is not until the file has been read to the end.
    turn_of: dict[int, int] = {}
    #: What the model said in the round being read, and whether it has been placed yet. A round's
    #: text is recorded before its `stats` line and its calls after it, so the text is held until
    #: the round's first call arrives and rides on that call's message — the shape the turn sent.
    said: list[str] = []
    preamble = ""
    #: Whether this turn recorded what it said round by round, which decides what its closing
    #: message is. A turn that did says its last round's words; one with no `said` lines — from
    #: before they were recorded, or written by something other than the turn recorder — keeps
    #: the message exactly as it was recorded.
    rounds_seen = False
    #: The user-side message just placed, while nothing else has been read since — so the next
    #: one, if it follows at once, can join it. See where it is used.
    joinable: dict[str, Any] | None = None
    #: The reasoning behind the turn's closing answer, recorded just before it, waiting for it.
    closing: dict[str, Any] | None = None
    briefs: list[dict] = []
    for entry in read(conversation_id):
        kind = entry.get("type")
        follows, joinable = joinable, None
        if kind == "message" and entry.get("role") in ("user", "assistant", "system"):
            if entry["role"] in ("user", "system"):
                pending = {}  # a turn boundary — nothing from before it can still be open
                closing = None
                turn += 1
                said, preamble, rounds_seen = [], "", False
            if entry["role"] == "assistant":
                # The recorder's closing message is every word of the turn joined together, with
                # the preambles of its tool rounds glued to the answer — "Let me get the specifics
                # before Ianswer.I found it…" — which is a message the model never produced. When
                # the rounds were recorded, the closing message is the last round's own text.
                # A round's text moves to `preamble` when its `stats` line arrives, so the last
                # round's words are there — plus anything streamed after it, which is what an
                # interrupted round leaves.
                #
                # Falling back to the recorded message when the last round said nothing — a turn
                # that ended on a tool call, or was stopped mid-round. Dropping it would be truer
                # to the wire and would move every later message down one place, and a folded
                # brief records where it stopped as a position in this list.
                recorded = str(entry.get("content") or "")
                text = ((preamble + "".join(said)).strip() or recorded) if rounds_seen else recorded
                said, preamble = [], ""
                if text:
                    answer: dict[str, Any] = {"role": "assistant", "content": text}
                    if closing:
                        answer.update(closing)
                    out.append(answer)
                closing = None
                continue
            # A wake is `system` in the transcript and `user` on the wire, and the difference is
            # the difference between a record and a prompt.
            #
            # The record must not say the person spoke, which is why it is stored as `system` —
            # see `api/routes/chat.continue_conversation`. But a chat request has exactly one slot
            # for "the thing to answer", and it is the last message, and it has to be `user`.
            # Sending the wake as `system` left requests ending in a system message with nothing
            # to respond to: four woken turns in a row produced no reply at all, and DeepSeek
            # eventually refused the shape outright — "Function call should not be used with
            # prefix", its reading of a conversation that does not end in a turn. Fixed forward
            # rather than reverted: the transcript and the interface keep the honest role, and
            # only the prompt view puts it where the API expects a prompt.
            #
            # `_wake` says so to everything that reads this list and must not mistake it for the
            # person: the fold's "what they asked for", and the count of their recent turns.
            #
            # **Messages recorded back to back went out as one.** Whatever is waiting at a round
            # boundary — a steer, then every piece of agent mail — is sent as a single message
            # joined by a blank line (`chat._deliver_steer`), and so is a turn opened by several
            # pieces of mail (`chat.start_from_mail`); but each is recorded on its own, because the
            # interface shows each report as its own card. Replayed one by one they were a
            # different prompt from the one sent, and the next turn re-billed everything after the
            # first place two had arrived together. Nothing else records two in a row: a turn
            # writes its marker after the message that opened it.
            content = entry.get("content") or ""
            # A message he sent with the canvas in front went out with what he was looking at
            # ahead of his words, made from the view recorded beside them. Made again the same way,
            # so this is the message that was sent (`canvas_view`).
            if isinstance(entry.get("canvas"), dict):
                content = canvas_view.prefixed(entry["canvas"], content)
            theirs = entry["role"] != "system"
            if follows is not None:
                # Which part of a joined message the person wrote, when not all of it is: a fold
                # keeps their words and not the reports that arrived beside them.
                before = follows.get("_asked", "" if follows.get("_wake") else follows["content"])
                both = "\n\n".join(part for part in (before, content if theirs else "") if part)
                follows["content"] = f"{follows['content']}\n\n{content}"
                follows.pop("_asked", None)
                if both and both != follows["content"]:
                    follows["_asked"] = both
                if theirs:
                    follows.pop("_wake", None)  # the person is in it, so it is not only a wake
                joinable = follows
                continue
            message: dict[str, Any] = {"role": "user", "content": content}
            if not theirs:
                message["_wake"] = True
            out.append(message)
            joinable = message
        elif kind == "present":
            # The present-state block this message was sent with. Kept on the message, not as one
            # of its own, so everything that reads the person's words still reads only their words;
            # `turn.prompt._assemble` puts it back beside them exactly as it went out.
            for message in reversed(out):
                if message.get("role") == "user":
                    message.setdefault("_present", []).append(str(entry.get("text") or ""))
                    break
        elif kind == "summary":
            briefs.append(_brief_from(entry))
        elif kind == "kept_reasoning":
            # The thinking behind the answer that closes this turn — sent back with it, to the
            # model that thought it (`openai_compat._to_openai`).
            if isinstance(entry.get("reasoning"), list) and entry["reasoning"]:
                closing = {
                    "reasoning": entry["reasoning"],
                    "reasoning_model": str(entry.get("reasoning_model") or ""),
                }
        elif kind == "said":
            said.append(str(entry.get("text") or ""))
            rounds_seen = True
        elif kind == "directive" and entry.get("held"):
            # The one directive that is replayed: a turn that answered and was sent back to finish
            # (`services/finishing`). It went on from its own answer, so both went out in every
            # later round, and without them here the answer it had already given is lost.
            answered = (preamble + "".join(said)).strip()
            said, preamble = [], ""
            if answered:
                out.append({"role": "assistant", "content": answered})
            out.append({"role": "system", "content": str(entry.get("text") or ""), "_directive": True})
        elif kind == "stats" and not entry.get("purpose"):
            # A fold's own call is recorded as a `stats` line too, and so is a screen critic's, which
            # lands between a call and its answer. Neither is a round of this turn: nothing the turn
            # said belongs to it.
            preamble, said = "".join(said).strip(), []
        elif kind == "tool_call":
            call_id = str(entry.get("id") or "")
            if call_id:
                pending[call_id] = entry
        elif kind == "tool_result":
            call = pending.pop(str(entry.get("id") or ""), None)
            if call is None:
                continue  # no matching call this turn — nothing safe to pair it to
            replayed_call: dict[str, Any] = {
                "function": {
                    "name": call.get("name") or "",
                    "arguments": call.get("arguments") or {},
                }
            }
            if isinstance(call.get("thought_signature"), dict):
                replayed_call["thought_signature"] = call["thought_signature"]
            # The round's reasoning, recorded on its first call — sent back as it was sent then.
            if isinstance(call.get("reasoning"), list) and call["reasoning"]:
                replayed_call["reasoning"] = call["reasoning"]
                replayed_call["reasoning_model"] = str(call.get("reasoning_model") or "")
            calling: dict[str, Any] = {
                "role": "assistant",
                "tool_calls": [replayed_call],
            }
            if preamble:
                calling["content"] = preamble
                preamble = ""
            out.append(calling)
            turn_of[len(out)] = turn
            out.append(
                {
                    "role": "tool",
                    "tool_name": entry.get("name") or call.get("name") or "",
                    "content": json.dumps(entry.get("result")),
                    "_call": call.get("arguments") or {},
                }
            )
            # The pictures that rode after this result, put back as they went — see `keep_pictures`.
            shown = _pictures_again(entry.get("pictures"))
            if shown:
                out.append({**picture_message(shown), "_picture": True})
    from kith.services import history

    covered, _ = history.covered_by(out, history.standing(briefs))
    _point_again(out, turn_of, covered)
    for message in out:
        message.pop("_call", None)
    return out


def picture_message(pictures: list[dict]) -> dict:
    """The message that carries a tool's pictures, after its result. One builder, because the
    turn that sends it and the replay that sends it again have to produce the same bytes."""
    parts: list[dict] = []
    for picture in pictures:
        parts.append({"type": "text", "text": f"Here is {picture.get('path') or 'the image'}:"})
        parts.append({"type": "image_url", "image_url": {"url": picture["image"]}})
    return {"role": "user", "content": parts}


def _pictures_dir() -> Path:
    from kith import settings as live

    return live.DATA_DIR / "pictures"


def keep_pictures(pictures: list[dict]) -> list[dict]:
    """Write each picture's data URI to a file named by its hash; return ``[{"path", "file"}]``.

    The transcript keeps the path and drops the bytes (`chat._readable`), and the path is not
    enough to show it again: a screenshot is retaken under the same name minutes later. So the
    exact bytes that were sent are kept, once each however often they are looked at, and the
    replay reads them back. Best-effort: a picture that cannot be kept is replayed as nothing,
    which costs the cache from there and nothing else.
    """
    import hashlib

    kept: list[dict] = []
    for picture in pictures:
        uri = str(picture.get("image") or "")
        try:
            name = hashlib.sha256(uri.encode()).hexdigest()[:32] + ".uri"
            folder = _pictures_dir()
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / name
            if not target.exists():
                target.write_text(uri, encoding="utf-8")
            kept.append({"path": picture.get("path"), "file": name})
        except OSError:
            continue
    return kept


def _pictures_again(kept: Any) -> list[dict]:
    """The pictures `keep_pictures` wrote, as the turn sent them, or [] if any is missing —
    half a picture message would not match either."""
    if not isinstance(kept, list) or not kept:
        return []
    out: list[dict] = []
    for item in kept:
        try:
            uri = (_pictures_dir() / str(item["file"])).read_text(encoding="utf-8")
        except (OSError, KeyError, TypeError):
            return []
        out.append({"path": item.get("path"), "image": uri})
    return out


def _point_again(out: list[dict], turn_of: dict[int, int], folded: int = 0) -> None:
    """Put back the pointers a turn sent in place of results it already held, in place.

    A turn does not always send a result as it came: a byte-identical copy, or lines of a file it
    already has, go out as a short note saying where they are (`turn.history._tool_result_message`).
    The replay has to send the same note or the next turn's prompt stops matching this one's at
    exactly that message. Recorded verbatim, though, a note outlives what it points at — the result
    it names ages into a stub two turns later, and the replay would go on saying "still above, in
    full" about something that is not.

    So the note is worked out again here rather than stored: the same question, asked of the same
    messages in front of it, gets the same answer on every turn — until something it relied on
    ages out, at which point the answer changes to the truth. Results already trimmed are left
    alone; they were trimmed from the full text, not from a note.

    ``folded`` is how much of ``out`` the standing brief covers. None of that is sent, so nothing
    after it may point into it — the turn's own pointers were settled the same way when the fold
    was made (`turn.history._settle_pointers`).
    """
    from kith.services.turn.history import _tool_result_message

    for index in sorted(turn_of):
        if index < folded:
            continue
        message = out[index]
        if message.get("_trimmed"):
            continue
        raw = str(message.get("content") or "")
        sent = _tool_result_message(out[folded:index], str(message.get("tool_name") or ""), raw)
        if sent["content"] != raw:
            out[index] = {**message, **sent}


def timeline(conversation_id: str) -> list[dict]:
    """The conversation as parts, ready to be rendered back exactly as it happened.

    ``messages()`` above is the prompt view — plain text, because that is what a model needs
    handed back. This is the *interface* view: reasoning blocks, prose between tool rounds,
    each call with the result it got, in arrival order.

    Two views over one append-only file rather than two stores. The alternative was
    reconstructing a turn's shape from a paragraph, which cannot be done: once you have
    thrown away which sentence went with which tool call, no amount of cleverness gets it
    back, and a resumed conversation becomes a summary of itself.
    """
    out: list[dict] = []
    current: dict | None = None
    #: Which turn is writing, from its marker until the next one. See the `turn` branch below.
    turn_id: str = ""

    def assistant() -> dict:
        nonlocal current
        if current is None or current["role"] != "assistant":
            current = {"role": "assistant", "parts": [], "at": entry.get("at") or ""}
            # Stamped only on assistant entries, and deliberately not on the person's messages.
            #
            # The id exists so a client can drop the copy of a turn it is already receiving on
            # the live stream. What the stream carries is the *reply*; a message he typed is
            # history the moment he typed it, and one recorded mid-turn by a steer is still his.
            # Stamping those would let an attach strip something nobody else will ever send.
            if turn_id:
                current["turn"] = turn_id
            out.append(current)
        return current

    calls: dict[str, dict] = {}
    for entry in read(conversation_id):
        kind = entry.get("type")
        if kind == "turn":
            # Bookkeeping, not a part: written by `begin_turn` before the turn says anything, so
            # that the transcript and the live stream can be recognised as the same turn. It
            # produces nothing to render, and a turn that only ever wrote its own marker is a
            # turn that failed before its first token — filtered out with the empties at the end.
            turn_id = str(entry.get("turn") or "")
            current = None
            continue
        if kind == "message" and entry.get("role") in ("user", "system"):
            # `system` reaches the interface as its own role rather than being flattened into
            # `user`. It used to be recorded as one, so on reload a reminder's own prose came
            # back as a message from the person — with an edit pencil on it, offering to let
            # them change something they never said.
            current = {
                "role": entry.get("role"),
                "parts": [{"kind": "text", "text": entry.get("content") or ""}],
                "at": entry.get("at") or "",
            }
            # Who said it, when it was another session of an agent tree rather than the person or
            # the harness: `{id, name, kind}`. The interface labels the message with it.
            if isinstance(entry.get("from"), dict):
                current["from"] = entry["from"]
            out.append(current)
        elif kind == "reasoning":
            assistant()["parts"].append({"kind": "reasoning", "text": entry.get("text") or ""})
        elif kind == "said":
            assistant()["parts"].append({"kind": "text", "text": entry.get("text") or ""})
        elif kind == "tool_call":
            part = {
                "kind": "tool",
                "id": str(entry.get("id") or ""),
                "name": entry.get("name") or "",
                "arguments": entry.get("arguments") or {},
            }
            calls[part["id"]] = part
            assistant()["parts"].append(part)
        elif kind == "tool_result":
            # Attached to its call rather than appended, so a result never shows up as a
            # part of its own — which is how the live view does it too.
            call = calls.get(str(entry.get("id") or ""))
            if call is not None:
                call["result"] = entry.get("result")
        elif kind == "stats":
            stats = entry.get("stats") or {}
            usage: dict[str, Any] = {
                "kind": "usage",
                "uncached": int(stats.get("uncachedTokens") or 0),
                "cached": int(stats.get("cachedTokens") or 0),
                "out": int(stats.get("responseTokens") or 0),
                # When the round landed, so a reopened turn can say how long it worked — the
                # same "Worked 4m 12s" the live stream shows — rather than a bare "Worked".
                "at": entry.get("at") or "",
            }
            # What it cost and who answered. Dropped here until now, so every reopened turn's
            # footer had token counts and no price or model, while the live copy had both.
            if isinstance(stats.get("costUsd"), (int, float)):
                usage["costUsd"] = float(stats["costUsd"])
            for key in ("model", "provider", "serviceTier"):
                if stats.get(key):
                    usage[key] = str(stats[key])
            assistant()["parts"].append(usage)
        elif kind == "context":
            # One per turn, written when it ends — a reading of how full the window was, not a
            # thing that happened, so only the final one is still true. Recording all forty
            # would put a categorised breakdown in the transcript on every round to say what the
            # last one already says.
            assistant()["parts"].append(
                {
                    "kind": "context",
                    "context": entry.get("context") or {},
                    # What was actually persisted going into this turn — before its own tool
                    # calls added anything. Absent on a turn recorded before this field existed;
                    # the UI falls back to `context` for those.
                    "baseline": entry.get("baseline") or {},
                    "folded": bool(entry.get("folded")),
                    # Zero on every turn recorded before this existed, which reads correctly:
                    # nothing was sent again.
                    "retried": int(entry.get("retried") or 0),
                }
            )
    # A turn with nothing in it is a turn that failed before it said anything.
    return [message for message in out if message["parts"]]


#: Turns in a page when nobody says otherwise. Matches the interface's own window, so the
#: default request is exactly what the default render needs and not one turn more.
PAGE = 40


def timeline_window(conversation_id: str, *, turns: int = PAGE, before: int | None = None) -> dict:
    """A page of the timeline, newest last, and where it sits in the whole.

    **This is where the window belongs, and it used to be four hundred milliseconds later.**
    The interface has always rendered the last forty turns; it just applied that slice after
    the whole conversation had crossed the wire. Measured on the largest real transcript: 492
    turns, 22.83 MB sent, 1.06 MB rendered, and the other 21.77 MB downloaded, `JSON.parse`d
    and kept in React state so that a "load earlier" button could slice it locally.

    Built by slicing :func:`timeline` rather than by reading the file backwards, deliberately.
    That full pass costs 121 ms on the same 492-turn transcript, which is not the number that
    was hurting — and turn boundaries are only knowable *from* the forward pass, so reading
    backwards would mean a second way to decide where a turn starts. Two answers to that
    question is how a page ends up with a half turn at its edge.

    ``before`` is the ``start`` of a page you already have, so paging is "give me what comes
    before this" rather than an offset the caller has to compute. Asking before the beginning
    is an empty page, not an error and not the first page again — a client that keeps pulling
    should stop, and handing back the same page for ever is a scroll that never ends.
    """
    whole = timeline(conversation_id)
    total = len(whole)
    end = total if before is None else max(0, min(int(before), total))
    # `turns` of 0 or less means everything, which is how anything that genuinely needs the
    # whole conversation still asks for it.
    start = 0 if turns <= 0 else max(0, end - turns)
    return {
        "turns": whole[start:end],
        "total": total,
        "start": start,
        "hasMore": start > 0,
    }


def read(conversation_id: str) -> list[dict]:
    """Every line of the transcript, skipping any that got mangled.

    A truncated final line is what a crash mid-append looks like, and it must cost that
    line rather than the conversation — which is the whole reason this is JSONL and not
    one big JSON document.
    """
    path = transcript_path(conversation_id)
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def interrupted_asks() -> list[str]:
    """Conversations whose transcript ends on an `ask` that never got a result.

    That shape has exactly one cause: the process died while a turn was parked on a question.
    Everything else writes a result — an answer, a stop, or the deadline — because the tool
    returns down all three paths and the loop records what it returned.

    Read from the tail rather than the whole file. A transcript runs to megabytes and there are
    hundreds of them; the question, if there is one, is in the last handful of lines by
    definition, because nothing can have been appended after the turn that stopped writing.
    Cheap enough to do on every start, which is where it is called from.
    """
    out = []
    for path in sorted(directory().glob("*.jsonl")):
        try:
            tail = path.read_text(errors="replace").splitlines()[-_TAIL_LINES:]
        except OSError:
            continue
        pending: set[str] = set()
        for line in tail:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            kind = entry.get("type")
            if kind == "tool_call" and entry.get("name") == "ask":
                pending.add(str(entry.get("id") or ""))
            elif kind == "tool_result":
                pending.discard(str(entry.get("id") or ""))
            elif kind == "message" and entry.get("role") == "user":
                # They carried on talking, so whatever was open is not what the conversation is
                # waiting on any more.
                pending.clear()
        if pending:
            out.append(path.stem)
    return out


#: How much of a transcript's end is read looking for an unanswered question. Generous next to
#: the few lines a parked turn can have left — a `stats`, a `tool_call`, and nothing else — and
#: small enough that scanning every conversation on start costs nothing worth measuring.
_TAIL_LINES = 40


def search(agent_db: Path, query: str, limit: int = 40) -> list[dict]:
    """Find where something was said, across every conversation.

    Nothing could search these. The control panel's box filters whatever tab you are
    looking at, and the tab that held messages was removed — so the one thing kept most
    carefully, a complete transcript of everything either of you said, was the one thing
    with no way in. Titles are generated from a first message, which means a conversation
    is findable by how it opened and by nothing else that happened in it.

    Read from the files rather than an index. They are the record — the database only
    points at them — so a search over the files cannot disagree with what you would see on
    opening one. At the scale this runs at (tens of conversations, tens of thousands of
    lines) reading them is a few milliseconds, and an index would be a second copy of the
    truth to keep in step for no gain anyone would feel.

    Newest first, and it stops once it has enough: what you are looking for is nearly
    always something recent, and scanning years of history to fill a list nobody scrolls
    is work done for its own sake.
    """
    needle = str(query or "").strip().lower()
    if not needle:
        return []

    hits: list[dict] = []
    for row in repo.conversations.recent(agent_db, 500):
        conversation_id = str(row.get("id") or "")
        path = transcript_path(conversation_id)
        if not path.is_file():
            continue
        for entry in _spoken(path):
            text = entry["text"]
            at = text.lower().find(needle)
            if at < 0:
                continue
            hits.append(
                {
                    "conversationId": conversation_id,
                    "title": str(row.get("title") or "Untitled"),
                    "role": entry["role"],
                    "at": entry["at"],
                    "snippet": _around(text, at, len(needle)),
                }
            )
            # One hit per conversation. Ten matches from one long conversation would bury
            # the other nine conversations that also have one, and the point of the list is
            # to get you to the right conversation.
            break
        if len(hits) >= limit:
            break
    return hits


def _spoken(path: Path) -> list[dict]:
    """Only the things that were actually said. Reasoning, tool calls and token counts are
    in the file too, and matching them would answer "where did we talk about X" with a
    stack trace."""
    said: list[dict] = []
    for line in path.read_text(errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        kind = entry.get("type")
        if kind == "message":
            text, role = entry.get("content"), entry.get("role") or "user"
        elif kind == "said":
            text, role = entry.get("text"), "assistant"
        else:
            continue
        if isinstance(text, str) and text.strip():
            said.append({"text": text, "role": role, "at": str(entry.get("at") or "")})
    return said


#: How much of the line to show around a match. Enough to recognise it, short enough that
#: a result list stays a list.
_SNIPPET_SIDE = 90


def _around(text: str, at: int, length: int) -> str:
    """The match with its surroundings, on one line."""
    flat = " ".join(text.split())
    # Re-find in the flattened text: collapsing whitespace moves the offset, and using the
    # original index here put the window in the wrong place on anything with a newline.
    at = flat.lower().find(text[at : at + length].lower())
    if at < 0:
        return flat[: _SNIPPET_SIDE * 2] + ("…" if len(flat) > _SNIPPET_SIDE * 2 else "")
    start = max(0, at - _SNIPPET_SIDE)
    end = min(len(flat), at + length + _SNIPPET_SIDE)
    return ("…" if start > 0 else "") + flat[start:end] + ("…" if end < len(flat) else "")


def rename(agent_db: Path, conversation_id: str, title: str) -> dict:
    repo.conversations.rename(agent_db, conversation_id, title.strip()[:TITLE_CHARS] or "Untitled")
    _append(conversation_id, {"type": "rename", "at": _now(), "title": title})
    return get(agent_db, conversation_id)


def delete(agent_db: Path, conversation_id: str, keep_file: bool = True) -> None:
    """Drop it from the list.

    The transcript file stays by default. Removing a conversation from a sidebar is a
    tidying gesture; deleting the only record of an afternoon's work is not, and the two
    should not be the same click.
    """
    repo.conversations.delete(agent_db, conversation_id)
    # Anything keyed to the conversation goes with it. These rows are only ever read by way of
    # the conversation, so left behind they are unreachable rather than merely stale — a table
    # that grows for the life of the install and that nothing will ever look at again.
    repo.touches.forget_conversation(agent_db, conversation_id)
    repo.evidence.forget_conversation(agent_db, conversation_id)
    if not keep_file:
        transcript_path(conversation_id).unlink(missing_ok=True)


def title_from(text: str) -> str:
    """A title out of the first thing said. Not a model call — a title is not worth a
    round trip, and the first line of what someone asked is usually the best one anyway."""
    cleaned = " ".join((text or "").strip().split())[:_TITLE_SOURCE_CHARS]
    if not cleaned:
        return "New conversation"
    if len(cleaned) <= TITLE_CHARS:
        return cleaned
    cut = cleaned[:TITLE_CHARS]
    # Break on a word so it reads as a phrase rather than a truncation.
    if " " in cut[40:]:
        cut = cut[: cut.rfind(" ")]
    return cut + "…"


#: Markdown that opens a line and says nothing about what the line is: heading rules,
#: bullets, quote marks, list numbers.
_OPENER = re.compile(r"^(?:#{1,6}\s+|[-*+]\s+|>\s+|\d+[.)]\s+)")

#: How much of his last word a row carries. A line — the row says where you left off, and
#: reading the rest of it is what opening the conversation is for.
OUTCOME_CHARS = 130


def outcome_from(text: str) -> str:
    """Where the conversation stands, in a line: the opening of the last thing he said.

    The first *readable* line, not the first line. His replies routinely open with a fenced
    diff or a heading, and a sidebar row reading "```python" is worse than the message count
    it replaced. Fences are skipped along with what is inside them, and the markdown that
    only decorates a line is taken off the front of it.
    """
    fenced = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            fenced = not fenced
            continue
        if fenced or not line:
            continue
        line = " ".join(_OPENER.sub("", line).replace("*", "").replace("`", "").split())
        if len(line) < 3:
            continue
        if len(line) <= OUTCOME_CHARS:
            return line
        cut = line[:OUTCOME_CHARS]
        if " " in cut[60:]:
            cut = cut[: cut.rfind(" ")]
        return cut + "…"
    return ""


def _last_said(path: Path) -> str:
    """His last word in a transcript, read from the end.

    Backwards because the answer is at the bottom and some of these files are megabytes —
    `_spoken` parses every line of every one, which is right for a search and wasteful for a
    single lookup repeated across a whole listing.
    """
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        kind, role = entry.get("type"), entry.get("role")
        if kind == "message" and role == "assistant":
            said = outcome_from(str(entry.get("content") or ""))
        elif kind == "said":
            said = outcome_from(str(entry.get("text") or ""))
        else:
            continue
        if said:
            return said
    return ""


def storage() -> dict:
    """How much room the transcripts take, for the settings page."""
    place = directory()
    files = list(place.glob("*.jsonl"))
    return {
        "folder": str(place),
        "files": len(files),
        "bytes": sum(f.stat().st_size for f in files if f.is_file()),
    }


# --------------------------------------------------------------------------- #


def _append(conversation_id: str, entry: dict) -> None:
    """One line, opened and closed per write.

    Deliberately not a held-open handle: the process can be killed at any moment and an
    unflushed buffer is exactly the information this module exists to not lose.
    """
    try:
        with transcript_path(conversation_id).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")
    except OSError:
        # A transcript that cannot be written must not take the turn down with it.
        pass


def _to_public(row: dict) -> dict:
    return Conversation(
        id=str(row["id"]),
        title=str(row.get("title") or "Untitled"),
        session_id=str(row.get("session_id") or ""),
        created_at=str(row.get("created_at") or ""),
        updated_at=str(row.get("updated_at") or ""),
        messages=int(row.get("messages") or 0),
        last_said=str(row.get("last_said") or ""),
        project_id=int(row["project_id"]) if row.get("project_id") else None,
        working=bool(row.get("working")),
        waiting=bool(row.get("waiting")),
        parent_id=str(row["parent_id"]) if row.get("parent_id") else None,
        agent_name=str(row.get("agent_name") or ""),
        agent_state=str(row.get("agent_state") or ""),
        agents=int(row.get("agents") or 0),
        agents_working=int(row.get("agents_working") or 0),
    ).public()


class ProjectLocked(Exception):
    """Raised when a conversation already bound to a project is asked to move or unbind."""


def set_project(agent_db: Path, conversation_id: str, project_id: int | None) -> dict:
    """Point this session at a project, or at nothing — the first time only.

    He binds a session himself by working on something — starting a project, filing a task
    under one — and this is the same decision made by hand, for the times that guess is
    wrong or you want to say it up front. Once bound, though, it holds: a conversation is
    stuck with the project it picked for the rest of its life, the same way it is stuck with
    whatever it has already said. Wanting a different project is what a new conversation is
    for.
    """
    if repo.conversations.get(agent_db, conversation_id) is None:
        raise KeyError(conversation_id)
    if not repo.conversations.set_project(agent_db, conversation_id, project_id):
        raise ProjectLocked(conversation_id)
    return get(agent_db, conversation_id)


def _now() -> str:
    from kith.infra.db.support import utc_now_iso

    return utc_now_iso()

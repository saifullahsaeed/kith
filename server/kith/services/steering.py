"""Saying something to a turn that is already running.

Until now there was one way to change your mind mid-turn: Stop. That kills the run and throws
away whatever it had worked out, and then the next message starts from a cold prompt. It is a
fire alarm, and what people reach for it with is a steering wheel.

Watched in a real conversation: a question arrived while the previous work was still the most
recent thing in the prompt, and the turn carried straight on with the old task — because there
was no way for the new words to reach a loop that had already begun.

**Two ways to send, and the difference is when it arrives.**

* *Steer* — the default. The text lands at the next round boundary, inside the turn that is
  already running. Nothing is thrown away: every tool result and every conclusion so far stays
  in the prompt, and the new instruction arrives as the freshest thing in it.
* *Queue* — held until the turn finishes, then sent as an ordinary new message. For when the
  point is "when you're done, do this next" rather than "actually, do this instead".

**Both live here, in one list.** The queue used to be the window's: one slot for the whole
process, polling `/attach` every two seconds to learn what this process already knew, so a second
queued message — in any chat — silently replaced the first after its box had been emptied, and
closing the pane took the words with it. And once something was said there was no changing which
of the two it was: a new request typed with ⏎ went into the turn that was answering a question,
the reply covered the question, and the request went unreported — with nothing to press, before
or after, to make it a turn of its own instead.

So every waiting message is an item with an id and a `when` — :data:`NOW` or :data:`AFTER` — and
each can be taken back or moved from one to the other until something takes it. A round boundary
takes the `now` items; the end of a turn sends what is left, one turn at a time.

**A round boundary, not an interrupt.** The loop is checked between rounds rather than being
signalled mid-flight, because a round is the only moment the conversation is a consistent list:
inside one there is a half-read stream, a tool call that has been announced but not answered,
and appending to that produces a message list no provider will accept. The wait is one round —
seconds — and it costs nothing that a torn prompt would not cost more.

Per conversation, in memory, and deliberately not in the database. A steer is only meaningful
to a turn that is running right now; one that outlived a restart would arrive in a conversation
that had forgotten what it was about.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

#: Into the running turn, at its next round boundary.
NOW = "now"
#: A turn of its own, once the one running has finished.
AFTER = "after"

#: Conversation id to what is waiting in it, in the order it was said: each item's id, its words,
#: when it goes, and whatever was attached — `[{kind, name, mediaType, data}]`, the shape a chat
#: message carries them in, so delivery can turn them into the model's message the same way.
_PENDING: dict[str, list[dict[str, Any]]] = {}

#: One lock over the dict. Written from Flask request threads (someone typing) and read from
#: turn threads (the loop, between rounds), which is two thread pools on one piece of state —
#: the shape `infra/permissions.py` already had to grow a lock for.
_LOCK = threading.RLock()

#: Most steers held for one turn. Past a handful the person is not steering, they are typing at
#: a wall, and delivering nine of them at once would bury the round they were meant to change.
MAX_WAITING = 5

#: Most messages held for after the turn. Each is a turn of its own, so this is a to-do list
#: rather than a pile-up — the limit is only there so a stuck key cannot fill memory.
MAX_AFTER = 20


def steer(conversation_id: str, text: str, attachments: list[dict] | None = None, when: str = NOW) -> str:
    """Leave text for this conversation. Its id, or "" if there was nothing to say or no room.

    A picture is something to say. Steers were words only, so a screenshot taken *because* of
    what he was doing — the page he just broke, the error he cannot see — had no way to reach the
    turn it was about: the words went and the picture stayed behind in the box, or with no words
    the send fell through to starting a second turn beside the first.

    Does not check whether a turn is running. The caller knows — it has just asked
    `live_turns.current` — and a race between that check and this call resolves the right way
    either way: text left for a turn that has just finished is taken by the next one.
    """
    said = (text or "").strip()
    attached = [a for a in attachments or [] if isinstance(a, dict) and a.get("data")]
    if not said and not attached:
        return ""
    when = AFTER if when == AFTER else NOW
    with _LOCK:
        waiting = _PENDING.setdefault(conversation_id, [])
        if _count(waiting, when) >= (MAX_AFTER if when == AFTER else MAX_WAITING):
            return ""
        id = uuid.uuid4().hex[:12]
        waiting.append({"id": id, "text": said, "attachments": attached, "when": when})
    return id


def _count(items: list[dict], when: str) -> int:
    return sum(1 for one in items if one["when"] == when)


def waiting(conversation_id: str) -> int:
    """How many steers the next round boundary will take. Not what is held for after the turn —
    an agent waiting on its own agents is told "your person said something" on this number, and
    something said for later is not a reason to stop waiting."""
    with _LOCK:
        return _count(_PENDING.get(conversation_id) or [], NOW)


def items(conversation_id: str) -> list[dict[str, Any]]:
    """Everything waiting, in the order it was said: `[{id, text, attached, when}]`.

    So the interface can show it. Typing at a running turn used to make the words disappear —
    out of the composer, into a queue nobody could see, and back onto the screen a round later
    when the model happened to read them. `attached` is names only: the pictures themselves stay
    here.
    """
    with _LOCK:
        return [
            {
                "id": one["id"],
                "text": one["text"],
                "attached": [str(a.get("name") or "attachment") for a in one["attachments"]],
                "when": one["when"],
            }
            for one in _PENDING.get(conversation_id) or []
        ]


def pending(conversation_id: str) -> list[str]:
    """The words of the steers waiting for the next round, in the order they were said."""
    return [one["text"] for one in items(conversation_id) if one["when"] == NOW]


def attached(conversation_id: str) -> list[list[str]]:
    """The names of what each waiting steer carries, beside `pending` and in its order."""
    return [one["attached"] for one in items(conversation_id) if one["when"] == NOW]


def withdraw(conversation_id: str, item_id: str = "") -> bool:
    """Take back one waiting message, or all of them. True if there was something to take back.

    The counterpart to being able to see it: a queue you can watch and not change is a queue
    that makes you wait for your own mistake to be read out. Only reaches what has not been
    delivered — once a round has taken it, it is in the prompt and the way to change your mind
    is to say so.
    """
    with _LOCK:
        if not item_id:
            return bool(_PENDING.pop(conversation_id, None))
        waiting = _PENDING.get(conversation_id) or []
        kept = [one for one in waiting if one["id"] != item_id]
        if len(kept) == len(waiting):
            return False
        _keep(conversation_id, kept)
    return True


def move(conversation_id: str, item_id: str, when: str) -> bool:
    """Change when a waiting message goes. False if it is gone, or the other side is full.

    The decision ⏎ and ⌘⏎ make, made again after the fact: "this one can wait" for something
    said to the running turn, "no, now" for something queued behind it. It keeps its place in the
    order it was said.
    """
    when = AFTER if when == AFTER else NOW
    with _LOCK:
        waiting = _PENDING.get(conversation_id) or []
        found = next((one for one in waiting if one["id"] == item_id), None)
        if found is None:
            return False
        if found["when"] == when:
            return True
        if _count(waiting, when) >= (MAX_AFTER if when == AFTER else MAX_WAITING):
            return False
        found["when"] = when
    return True


def take(conversation_id: str) -> str:
    """Every steer waiting, as one message, cleared as it is read.

    Joined rather than delivered one per round: two sentences typed three seconds apart are one
    thought, and splitting them across rounds means the model acts on half of it first.
    """
    return take_message(conversation_id)["content"]


def take_message(conversation_id: str) -> dict[str, Any]:
    """`take`, with what was attached: `{content, attachments}`, both empty when nothing waits.

    Only what was said *to the turn*. What is held for after it stays where it is — a round
    boundary reading the whole list would be ⌘⏎ doing exactly what ⏎ does."""
    with _LOCK:
        waiting = _PENDING.get(conversation_id) or []
        said = [one for one in waiting if one["when"] == NOW]
        _keep(conversation_id, [one for one in waiting if one["when"] != NOW])
    return _as_message(said)


def take_next(conversation_id: str) -> dict[str, Any]:
    """The first message held for after the turn, cleared as it is read — one, not all of them.

    Each was said as its own request, so each gets its own turn and its own answer: three things
    queued and sent as one message is how the second and third go unanswered. The rest wait for
    the turn this one starts.
    """
    with _LOCK:
        waiting = _PENDING.get(conversation_id) or []
        first = next((one for one in waiting if one["when"] == AFTER), None)
        if first is None:
            return _as_message([])
        _keep(conversation_id, [one for one in waiting if one is not first])
    return _as_message([first])


def take_item(conversation_id: str, item_id: str) -> dict[str, Any]:
    """One named message, cleared as it is read. For sending it when nothing is running."""
    with _LOCK:
        waiting = _PENDING.get(conversation_id) or []
        found = next((one for one in waiting if one["id"] == item_id), None)
        if found is None:
            return _as_message([])
        _keep(conversation_id, [one for one in waiting if one is not found])
    return _as_message([found])


def _keep(conversation_id: str, items: list[dict]) -> None:
    """Called with the lock held."""
    if items:
        _PENDING[conversation_id] = items
    else:
        _PENDING.pop(conversation_id, None)


def _as_message(said: list[dict]) -> dict[str, Any]:
    return {
        "content": "\n\n".join(one["text"] for one in said if one["text"]),
        "attachments": [a for one in said for a in one["attachments"]],
    }


def forget(conversation_id: str) -> None:
    """Drop anything waiting, without sending it.

    No longer what happens at the end of a turn. It used to be: text the turn never got round to
    reading was discarded, on the reasoning that it belonged to a turn now over and would land in
    a prompt whose history no longer matched what it was reacting to. The first half is right and
    the conclusion does not follow — the person said it and nobody answered, and silently deleting
    what somebody typed is the worst of the three things that could happen to it. It is sent as an
    ordinary message instead, in a turn of its own, which is a fresh prompt rather than a stale
    one. See `begin_turn`.

    What is left here is the honest use: a conversation being torn down, and the tests.
    """
    with _LOCK:
        _PENDING.pop(conversation_id, None)


def forget_everything() -> None:
    """For tests, and for a server shutting down."""
    with _LOCK:
        _PENDING.clear()

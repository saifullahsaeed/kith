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
from typing import Any

#: Conversation id to what is waiting to go into its running turn: each steer's words, and
#: whatever was attached to them — `[{kind, name, mediaType, data}]`, the shape a chat message
#: carries them in, so delivery can turn them into the model's message the same way.
_PENDING: dict[str, list[dict[str, Any]]] = {}

#: One lock over the dict. Written from Flask request threads (someone typing) and read from
#: turn threads (the loop, between rounds), which is two thread pools on one piece of state —
#: the shape `infra/permissions.py` already had to grow a lock for.
_LOCK = threading.RLock()

#: Most steers held for one turn. Past a handful the person is not steering, they are typing at
#: a wall, and delivering nine of them at once would bury the round they were meant to change.
MAX_WAITING = 5


def steer(conversation_id: str, text: str, attachments: list[dict] | None = None) -> bool:
    """Leave text for the turn running in this conversation. False if there was nothing to say.

    A picture is something to say. Steers were words only, so a screenshot taken *because* of
    what he was doing — the page he just broke, the error he cannot see — had no way to reach the
    turn it was about: the words went and the picture stayed behind in the box, or with no words
    the send fell through to starting a second turn beside the first.

    Does not check whether a turn is running. The caller knows — it has just asked
    `live_turns.current` — and a race between that check and this call resolves the right way
    either way: text left for a turn that has just finished is taken by `pending_for` on the
    next one, or dropped by `forget` when the conversation moves on.
    """
    said = (text or "").strip()
    attached = [a for a in attachments or [] if isinstance(a, dict) and a.get("data")]
    if not said and not attached:
        return False
    with _LOCK:
        waiting = _PENDING.setdefault(conversation_id, [])
        if len(waiting) >= MAX_WAITING:
            return False
        waiting.append({"text": said, "attachments": attached})
    return True


def waiting(conversation_id: str) -> int:
    """How many steers are queued. For telling someone their words have not been lost."""
    with _LOCK:
        return len(_PENDING.get(conversation_id) or [])


def pending(conversation_id: str) -> list[str]:
    """What is waiting, in the order it was said.

    So the interface can show it. Typing at a running turn used to make the words disappear —
    out of the composer, into a queue nobody could see, and back onto the screen a round later
    when the model happened to read them. For the seconds in between there was nothing to look
    at and no way to tell a steer that had landed from one that had not been sent at all.
    """
    with _LOCK:
        return [one["text"] for one in _PENDING.get(conversation_id) or []]


def attached(conversation_id: str) -> list[list[str]]:
    """The names of what each waiting steer carries, beside `pending` and in its order."""
    with _LOCK:
        return [
            [str(a.get("name") or "attachment") for a in one["attachments"]]
            for one in _PENDING.get(conversation_id) or []
        ]


def withdraw(conversation_id: str) -> bool:
    """Take back everything waiting. True if there was something to take back.

    The counterpart to being able to see it: a queue you can watch and not change is a queue
    that makes you wait for your own mistake to be read out. Only reaches what has not been
    delivered — once a round has taken it, it is in the prompt and the way to change your mind
    is to say so.
    """
    with _LOCK:
        return _PENDING.pop(conversation_id, None) is not None


def take(conversation_id: str) -> str:
    """Everything waiting, as one message, cleared as it is read.

    Joined rather than delivered one per round: two sentences typed three seconds apart are one
    thought, and splitting them across rounds means the model acts on half of it first.
    """
    return take_message(conversation_id)["content"]


def take_message(conversation_id: str) -> dict[str, Any]:
    """`take`, with what was attached: `{content, attachments}`, both empty when nothing waits."""
    with _LOCK:
        said = _PENDING.pop(conversation_id, [])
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

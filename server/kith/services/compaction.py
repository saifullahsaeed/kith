"""The fold, from inside a running turn: the same one `services.history` makes between turns.

There were two folds. The one between turns replaced old turns with a brief and kept it; the one
in here replaced the middle of the running turn and threw its notes away when the turn ended. It
could not touch what the turn was handed — the whole conversation so far — so on a long chat it
folded the small part and left the large one. Measured on one real chat (2026-12-17, 19 folds in
eight hours):

* 366,828 tokens folded to 338,929; twice the next request was *larger* than the one before it;
* two folds a turn were allowed, so after two of those the turn grew to 580,170;
* the next turn replayed all of it from the transcript — a prompt no host had cached, because the
  last thing sent was the folded one — and folded it again, reading 0 of 307,167 tokens from cache;
* and what the person said *while the turn ran* was in the part being folded, so "put 10 agents on
  it" became prose and the turn went back to answering the message it had opened with.

Codex, OpenCode and pi each have one fold, allowed mid-turn, written into the conversation, that
leaves a summary and a small recent stretch. So does this now:

* **The whole history is folded**, earlier turns and this one together, up to a cut chosen by size
  (`history.cut_at`) rather than by counting messages.
* **What the person said is kept word for word** (`history._what_they_asked`), including anything
  said mid-turn, along with the message this turn opened with and its present-state block.
* **It is saved** (`save`), at the place in the transcript the cut fell on. The next turn builds its
  prompt from the same brief and the same cut, so it begins with exactly what this one was sending.
* **The request that writes it is the turn's own prompt**, whole, with the instruction appended, so
  it is read from the cache. It was the prompt *up to the cut* until 2026-12-23, on the argument
  that the host already held that too. DeepSeek does (99.8% read). Gemini mostly does not: over two
  days a request that carried on from the last one sent read its cache 1,474 times in 1,512, and a
  fold cut a few requests back read it 2 times in 14, at ~340,000 tokens full price each. So the
  model is shown the stretch that stays and told that it stays.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kith.services import brief, history


@dataclass(frozen=True)
class Folded:
    """A fold that happened: the brief, and the messages after the cut that were kept whole."""

    text: str
    kept: list[dict[str, Any]]


def _head(convo: list[dict[str, Any]]) -> int:
    """How many messages at the front are not history: the system prompt."""
    return 1 if convo and convo[0].get("role") == "system" and not convo[0].get("_summary") else 0


def _as_history(body: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int]]:
    """The turn's messages in the shape the transcript replays them, and where each one was.

    The difference is the present-state block. On the wire it is a message of its own after the
    one it was sent with; in the history it belongs to that message. `_blocks` keeps the originals
    so they go back exactly as they came, `_live` and its sizes included.
    """
    out: list[dict[str, Any]] = []
    where: list[int] = []
    for index, message in enumerate(body):
        block = message.get("role") == "system" and (message.get("_live") or message.get("_present"))
        if block and out and out[-1].get("role") == "user":
            sent_with = out[-1]
            sent_with["_present"] = [*(sent_with.get("_present") or []), str(message.get("content") or "")]
            sent_with["_blocks"] = [*(sent_with.get("_blocks") or []), message]
            continue
        out.append(dict(message))
        where.append(index)
    return out, where


def _as_sent(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`_as_history` undone."""
    out: list[dict[str, Any]] = []
    for message in messages:
        out.append({key: value for key, value in message.items() if key not in ("_present", "_blocks")})
        out.extend(message.get("_blocks") or [])
    return out


def _plan(convo: list[dict[str, Any]], keep_chars: float):
    """What a fold of this turn would replace: ``(head, past, cut, place, earlier)``, or None.

    None when there is no safe place to cut, or when what the cut takes away beyond what is kept
    word for word is less than the stretch it leaves — a fold costs a call and the cached prompt,
    and one that frees a tenth of the room is due again in minutes.
    """
    head = _head(convo)
    past, where = _as_history(convo[head:])
    earlier = ""
    if past and past[0].get("_summary"):
        earlier = history.brief_in(past[0])
    # Never the last message: a fold that left only a steer would have forgotten the work it is
    # about.
    cut = history.cut_at(past, keep_chars, before=len(past) - 1)
    if cut <= (1 if earlier else 0):
        return None
    stays = history._what_they_asked(past, cut)
    freed = history._chars(past[:cut]) - history._chars(stays) - len(earlier)
    if freed < keep_chars:
        return None
    return head, past, cut, where[cut], earlier


def can_fold(convo: list[dict[str, Any]], keep_chars: float) -> bool:
    """Is there anything worth folding? Asked before announcing one, so the person is not told a
    turn is folding when there was nothing to fold."""
    return _plan(convo, keep_chars) is not None


def fold(
    convo: list[dict[str, Any]], ask, keep_chars: float, files: str = "", whole: bool = True
) -> Folded | None:
    """Fold `convo` in place. Returns what was made, or None when nothing changed.

    ``ask(messages) -> str`` makes the one model call and returns the brief, or "" when what came
    back is not usable. It is handed the turn's own messages with the instruction
    appended, and is injected rather than imported so this is testable without a provider and so
    the caller decides which model, tools and host to spend — which must be the turn's own, or
    the request is not the prompt the host already holds.

    ``whole`` hands it every message, the stretch that stays included, so the request carries on from
    the last one sent. False cuts it where the fold ends, for a turn so near its window that the
    whole of it and a brief might not fit.

    ``files`` is the list of files this conversation has touched, written by the code that kept
    count rather than by the model, which names the ones it remembers.

    **A failed summary leaves the turn exactly as it was.** It fires at the fold point, where it is
    about cost rather than room, and a turn that has lost the results it was working from re-reads
    them. When room genuinely runs out, `_drop_oldest_exchange` is what makes it.
    """
    plan = _plan(convo, keep_chars)
    if plan is None:
        return None
    head, past, cut, place, earlier = plan
    shown = convo if whole else convo[: head + place]
    stays = len(convo) - (head + place) if whole else 0
    try:
        text = str(ask([*shown, history.request(earlier, keep_chars, stays)]) or "").strip()
    except Exception:
        text = ""
    if not text:
        return None
    text = brief.with_files(history.joined(earlier, text, keep_chars), files)
    kept = past[cut:]
    front = history._as_sent(past, cut, text)[: -len(kept)]
    convo[head : head + place] = _as_sent(front)
    return Folded(text, kept)


def save(conversation_id: str, folded: Folded) -> bool:
    """Write the fold into the transcript, so the next turn starts from it. False if it could not be.

    The brief is stored with where it stops, as a place in `conversations.full_messages` — and the
    turn's own list is not that list, so the place is found by lining the two up from the end: the
    kept stretch must be, message for message, the last thing the transcript holds. A message the
    transcript never had (the loop's own directives) is passed over. If they do not line up nothing
    is written, and the next turn folds for itself, which is what every turn used to do.
    """
    from kith.services import conversations

    kept = [message for message in folded.kept if message.get("role") != "system"]
    recorded = conversations.full_messages(conversation_id) if conversation_id else []
    through = len(recorded) - len(kept)
    if not kept or through < 1:
        return False
    if not all(_same(one, other) for one, other in zip(kept, recorded[through:], strict=True)):
        return False
    conversations.record_summary(conversation_id, through, folded.text, history.mark(recorded[through]))
    return True


def _same(sent: dict[str, Any], recorded: dict[str, Any]) -> bool:
    """Is this the same message, as the turn holds it and as the transcript does?

    Role and the tool called, and for prose the words. Not a result's text, which may be a pointer
    on one side and whole on the other, nor a message with a picture, whose words the transcript
    keeps without its parts.
    """
    if sent.get("role") != recorded.get("role"):
        return False
    if history.calls(sent) != history.calls(recorded):
        return False
    one, other = sent.get("content"), recorded.get("content")
    if sent["role"] == "tool" or not (isinstance(one, str) and isinstance(other, str)):
        return True
    return one.strip() == other.strip()

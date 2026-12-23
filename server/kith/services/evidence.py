"""What a conversation did that says whether its work was checked: edits, looks, tests, deploys.

An append-only list beside `services/touched`, which answers a different question. `touched` keeps
one row a file — what state he believes it to be in — so a read after an edit replaces the edit. The
checks in `services/finishing` ask about order: was this screen opened *after* it was last changed,
did the tests run *after* the last edit. That needs every event, in the order it happened.

Kinds, and what each carries:

* ``edit``       ``{"paths": [absolute paths], "lines": how many were written or replaced}``, and
                 ``"by": name`` when an agent made it
* ``look``       ``{"url", "pictures": [paths], "files": [absolute paths], "sizes": [labels]}``
* ``critique``   ``{"pictures": [paths], "against": [paths], "worst": [sentences], "files": [paths]}``
* ``tests``      ``{"command", "scope": "whole" | "area" | "narrow", "ok": bool, "areas": [folders]}``
* ``built``      ``{"paths", "by": name, "agent": its id}``: code an agent changed, handed up with its
                 report. Its ``tests`` come with it, with the same ``by``
* ``deploy``     ``{"command"}``
* ``correction`` ``{"words"}``, and ``"kept": path`` once it was written down as a rule
* ``held``       ``{"key", "about"}``: what `finishing` has already said

Best-effort by design: every write is a remark about something that already happened, so a failure
is swallowed, and work belonging to no conversation is not recorded.
"""

from __future__ import annotations

from kith.infra.db import repositories as repo
from kith.settings import AGENT_DB_PATH


def note(conversation_id: str, kind: str, detail: dict) -> None:
    """Append one event. Silent when there is no conversation, or the database will not take it."""
    if not conversation_id:
        return
    try:
        repo.evidence.add(AGENT_DB_PATH, conversation_id, kind, detail)
    except Exception:
        return


def all_of(conversation_id: str, *kinds: str, after: int = 0) -> list[dict]:
    """Events of these kinds (all of them when none is named), oldest first.

    Each is its detail with ``id``, ``kind`` and ``at`` beside it. ``after`` is an event's ``id``:
    only what came later. Ids rise with every event, so two in the same second are still in order.
    """
    if not conversation_id:
        return []
    try:
        return repo.evidence.of(AGENT_DB_PATH, conversation_id, kinds, after)
    except Exception:
        return []


def last(conversation_id: str, kind: str) -> dict | None:
    """The newest event of one kind, or None."""
    found = all_of(conversation_id, kind)
    return found[-1] if found else None

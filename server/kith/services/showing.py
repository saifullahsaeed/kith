"""What he is putting in front of you.

He could make designs and never show one. Asked to, he went looking for the word "board" —
`find -iname "*board*"`, `git log | grep board`, two plugin reads, `ls boards/` — because the
surface that draws them belongs to the interface and nothing told him it could be opened. Three
commands to not find a thing that was already on screen one click away.

So: one small piece of state saying what he last asked you to look at, and a `changed` ping. The
interface fetches it and opens the board. Deliberately *not* a payload on the event itself —
`kernel/changes` carries no values on purpose, and a second kind of event that did would be a
second protocol.

**In memory, and that is the design.** Showing somebody something is an act inside a
conversation, not a fact about the world: a board he opened last Tuesday is not something you
want reopened when you relaunch the app. It dies with the process, which is exactly as long as
it means anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from threading import Lock

from kith.infra.db.support import utc_now_iso
from kith.kernel import changes, session_context

#: What can be shown. `canvas` is a canvas: `board` is its slug, or `adhoc-<id>` for a temporary
#: view of pages outside any canvas (`designs` then lists them). `board` is the derived design
#: board of before 2026-12-20, kept for a window that still opens one.
KINDS = ("canvas", "board")

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


@dataclass(frozen=True)
class Showing:
    """One thing he asked you to look at."""

    kind: str
    #: Which canvas: a slug, or `adhoc-<id>`. For a `board`: `chat-<conversation id>`, or
    #: `task-<id>` for one made before tasks went.
    board: str
    #: The designs on it, `{title, file}` each — carried here so opening it needs no lookup.
    designs: tuple
    #: The project the designs belong to, for resolving their assets and design system.
    project_id: int | None
    #: A sentence he wants read next to it, when he has one.
    note: str
    at: str
    #: Which conversation asked, so a board does not open over an unrelated chat.
    conversation: str
    #: He asked for the whole window rather than the column beside the chat.
    full: bool = False
    #: The chat at the top of that conversation's tree. An agent's design belongs beside the chat
    #: the person is in — the root — not in a view of the agent they may never open.
    root: str = ""
    #: Where on the canvas his view goes: `{"page"}`, or `{"file", "play"?}` to fit one artboard
    #: (and play it). None leaves the view where the canvas opens it.
    focus: dict | None = None

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "board": self.board,
            "designs": [dict(one) for one in self.designs],
            "projectId": self.project_id,
            "note": self.note,
            "at": self.at,
            "conversation": self.conversation,
            "full": self.full,
            "root": self.root or self.conversation,
            "focus": dict(self.focus) if self.focus else None,
        }


_lock = Lock()
_current: Showing | None = None


def show(
    kind: str,
    board: str,
    designs: list[dict],
    project_id: int | None = None,
    note: str = "",
    full: bool = False,
    focus: dict | None = None,
) -> Showing:
    """Put something in front of them, and say so."""
    global _current
    if kind not in KINDS:
        raise ValueError(f"cannot show a {kind!r}: one of {', '.join(KINDS)}")
    if kind == "canvas" and not _SLUG.fullmatch(str(board)):
        raise ValueError(f"{board!r} is not a canvas slug or an adhoc-<id> view")
    asking = session_context.current()
    made = Showing(
        kind=kind,
        board=str(board),
        designs=tuple(
            {"title": str(d.get("title") or ""), "file": str(d.get("file") or "")} for d in designs
        ),
        project_id=project_id,
        note=note.strip()[:400],
        at=utc_now_iso(),
        conversation=asking,
        full=bool(full),
        root=_root_of(asking),
        focus=dict(focus) if focus else None,
    )
    with _lock:
        _current = made
    changes.publish("showing", made.conversation)
    return made


def _root_of(conversation: str) -> str:
    if not conversation:
        return ""
    from kith.services import agents  # agents reaches the store; showing is imported far below it

    try:
        return agents.root_of(conversation)
    except Exception:  # a missing store must not stop the board opening where it can
        return conversation


def current() -> dict | None:
    with _lock:
        return _current.as_dict() if _current else None


def clear() -> None:
    """Forget it — used when the interface has opened it, and by tests."""
    global _current
    with _lock:
        _current = None

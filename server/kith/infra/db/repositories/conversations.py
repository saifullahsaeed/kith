"""The conversation index.

Only metadata lives here. The words themselves are append-only JSONL files in the
workspace (see :mod:`kith.services.conversations`), because a plain-text transcript
outlives this program and a table does not. This is the part that answers "list them,
newest first" without opening a hundred files.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import delete as sql_delete
from sqlalchemy import select

from kith.infra.db.engine import as_dict, session
from kith.infra.db.models import Conversation
from kith.infra.db.support import utc_now_iso


def create(path: Path, conversation_id: str, title: str, session_id: str) -> dict:
    now = utc_now_iso()
    with session(path) as db:
        row = Conversation(
            id=conversation_id,
            title=title,
            session_id=session_id,
            created_at=now,
            updated_at=now,
            messages=0,
        )
        db.add(row)
        db.flush()
        return as_dict(row)


def remember_provider_order(path: Path, conversation_id: str, order: str, model: str) -> None:
    """Settle this conversation's host order for `model`. Written once per model.

    Guarded rather than overwriting, because two turns of the same conversation can reach this
    together and the second must not move a conversation that is already warm somewhere. A
    different model is the exception: the old order names another model's hosts, and there is
    no warm cache to keep — a new model is a cold prefix wherever it lands.
    """
    with session(path) as db:
        row = db.scalar(select(Conversation).where(Conversation.id == conversation_id))
        if row is not None and (not row.provider_order or row.provider_model != model):
            row.provider_order = order
            row.provider_model = model


def get(path: Path, conversation_id: str) -> dict | None:
    with session(path) as db:
        row = db.scalar(select(Conversation).where(Conversation.id == conversation_id))
        return as_dict(row) if row else None


def recent(path: Path, limit: int = 50, *, chats_only: bool = False) -> list[dict]:
    """Newest first — the order a sidebar wants and the only order anyone scrolls.

    `chats_only` leaves out agents: a conductor with a dozen of them would otherwise push every
    other chat off the list, and they are reached through the conversation that started them.
    """
    with session(path) as db:
        query = select(Conversation)
        if chats_only:
            query = query.where(Conversation.parent_id.is_(None))
        rows = db.scalars(query.order_by(Conversation.updated_at.desc()).limit(max(1, limit))).all()
        return [as_dict(row) for row in rows]


def touch(path: Path, conversation_id: str, delta: int = 0, last_said: str | None = None) -> None:
    """Mark it as the most recent, count a message if one was added, and record where it
    was left if he was the one talking."""
    with session(path) as db:
        row = db.scalar(select(Conversation).where(Conversation.id == conversation_id))
        if row is None:
            return
        row.updated_at = utc_now_iso()
        if delta:
            row.messages = int(row.messages or 0) + delta
        if last_said is not None:
            row.last_said = last_said


def set_last_said(path: Path, conversation_id: str, last_said: str) -> None:
    """Fill in where a conversation was left, without touching its position in the list.

    Separate from `touch` on purpose: this is used to backfill rows written before the
    column existed, and a backfill that moved everything it read to the top of the sidebar
    would rewrite your history by looking at it.
    """
    with session(path) as db:
        row = db.scalar(select(Conversation).where(Conversation.id == conversation_id))
        if row is not None:
            row.last_said = last_said


def rename(path: Path, conversation_id: str, title: str) -> None:
    with session(path) as db:
        row = db.scalar(select(Conversation).where(Conversation.id == conversation_id))
        if row is not None:
            row.title = title


def delete(path: Path, conversation_id: str) -> None:
    """Remove the index row. The transcript file is the caller's decision."""
    with session(path) as db:
        db.execute(sql_delete(Conversation).where(Conversation.id == conversation_id))


# --------------------------------------------------------------------------- #
# A conversation as the unit of work
# --------------------------------------------------------------------------- #
#
# Two things a session carries beyond its words: what it is working on, and whether it keeps
# going. Both used to be global, and both were wrong for the same reason. The project came
# from "the only active project with a folder" — a guess that breaks the moment there are
# two, and two at once is the entire point of sessions. Continuing came from one switch
# over one board, which could only be on for everything or off for everything.


def set_project(path: Path, conversation_id: str, project_id: int | None) -> bool:
    """Bind a session to the project it is working on, or unbind it — once.

    Refuses once a project is already set and a *different* value (including null, an
    unbind) is asked for: a conversation that has picked a project is stuck with it for the
    rest of its life, the same way it is stuck with whatever it has already said. Re-setting
    the same value is a harmless no-op, and the first bind of an unbound conversation always
    succeeds. Returns whether the requested value now actually holds, so a caller that needs
    to tell "bound" apart from "refused, already bound elsewhere" can — `adopt()` does not
    need to (it is bookkeeping and silent either way); the explicit `/conversations/.../project`
    route does, so the person gets a real answer instead of a click that quietly did nothing.
    """
    with session(path) as db:
        row = db.get(Conversation, conversation_id)
        if row is None:
            return False
        current = int(row.project_id) if row.project_id else None
        wanted = int(project_id) if project_id else None
        if current is not None and current != wanted:
            return False
        if current == wanted:
            return True
        row.project_id = wanted
        row.updated_at = utc_now_iso()
        return True


def project_of(path: Path, conversation_id: str) -> int | None:
    with session(path) as db:
        row = db.get(Conversation, conversation_id)
        return int(row.project_id) if row is not None and row.project_id else None


# --------------------------------------------------------------------------- #
# Agents: a conversation started by another conversation
# --------------------------------------------------------------------------- #
#
# The tree is one column. An agent is an ordinary conversation in every other respect — its own
# transcript, its own turns, its own everything that is keyed by conversation — and `parent_id`
# is the only thing that says somebody else started it. See `services/agents`.

#: The columns an agent's row carries beyond an ordinary conversation's.
AGENT_FIELDS = (
    "parent_id",
    "agent_name",
    "agent_state",
    "agent_model",
    "agent_worktree",
    "agent_folder",
    "agent_branch",
    "agent_base",
    "agent_source",
    "agent_access",
)


def set_agent(path: Path, conversation_id: str, **fields) -> bool:
    """Write any of :data:`AGENT_FIELDS` on one row. True when the conversation exists."""
    unknown = set(fields) - set(AGENT_FIELDS)
    if unknown:
        raise ValueError(f"not an agent field: {', '.join(sorted(unknown))}")
    with session(path) as db:
        row = db.get(Conversation, conversation_id)
        if row is None:
            return False
        for key, value in fields.items():
            setattr(row, key, value)
        return True


def add_usage(
    path: Path,
    conversation_id: str,
    *,
    tokens: int = 0,
    cost: float = 0.0,
    seconds: float = 0.0,
    context: int | None = None,
    model: str = "",
) -> None:
    """Add one round's (or one turn's) usage to a conversation's running totals."""
    if not conversation_id:
        return
    with session(path) as db:
        row = db.get(Conversation, conversation_id)
        if row is None:
            return
        row.tokens_total = int(row.tokens_total or 0) + max(0, int(tokens))
        row.cost_usd = float(row.cost_usd or 0.0) + max(0.0, float(cost))
        row.turn_seconds = float(row.turn_seconds or 0.0) + max(0.0, float(seconds))
        if context is not None:
            row.context_used = max(0, int(context))
        if model:
            row.model_used = model


def children(path: Path, parent_id: str) -> list[dict]:
    """The agents one conversation started, oldest first — the order they were sent out."""
    if not parent_id:
        return []
    with session(path) as db:
        rows = db.scalars(
            select(Conversation).where(Conversation.parent_id == parent_id).order_by(Conversation.created_at)
        ).all()
        return [as_dict(row) for row in rows]


def agents_in(path: Path, states: tuple[str, ...]) -> list[dict]:
    """Every agent, across every tree, whose lifecycle is one of `states`."""
    with session(path) as db:
        rows = db.scalars(
            select(Conversation).where(
                Conversation.parent_id.is_not(None), Conversation.agent_state.in_(list(states))
            )
        ).all()
        return [as_dict(row) for row in rows]

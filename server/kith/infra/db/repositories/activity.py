"""When he last did something."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import func, select, union_all

from kith.infra.db.engine import session
from kith.infra.db.models import Memory, TurnLog


def last_activity_at(path: Path) -> str | None:
    """The most recent moment Kith did something: a turn closed or a fact kept.

    **The turn is the one that matters, and it was missing.** This counted saved memories (and,
    then, journal entries) only, and nearly every turn writes neither — so on 2026-12-04 a model
    that had finished a turn two minutes earlier was told "You last acted 2 days ago" and re-oriented
    instead of carrying on. `chat._MindFeed.finish` writes a `turn_log` row in the `finally` of
    every turn, agents' included, however the turn ended, so its newest row is the last time he
    acted at all. Memories stay because a fresh install has notes before it has turns.

    Not `conversations.updated_at`: `touch` moves it for the person's message too, the instant it
    arrives, so it would read "moments ago" on every turn.

    The newest turn is taken by id, not by `MAX(at)`: rows are appended as turns close, so the
    primary key already orders them by time and the lookup is one index step rather than a scan
    of a table with no index on `at`.
    """
    last_turn = select(TurnLog.at).order_by(TurnLog.id.desc()).limit(1).scalar_subquery()
    latest = union_all(
        select(func.max(Memory.created_at).label("at")),
        select(last_turn.label("at")),
    ).subquery()

    with session(path) as db:
        value = db.scalar(select(func.max(latest.c.at)))
    return value or None

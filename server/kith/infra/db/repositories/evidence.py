"""What a conversation did, in order. See `services/evidence` for the kinds and who reads them."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import delete as sql_delete
from sqlalchemy import select

from kith.infra.db.engine import session
from kith.infra.db.models import Evidence
from kith.infra.db.support import utc_now_iso


def add(path: Path, conversation_id: str, kind: str, detail: dict) -> int:
    """Append one event and return its id."""
    with session(path) as db:
        row = Evidence(
            conversation_id=conversation_id, kind=kind, detail=json.dumps(detail), at=utc_now_iso()
        )
        db.add(row)
        db.flush()
        return int(row.id)


def of(path: Path, conversation_id: str, kinds: tuple[str, ...] = (), after: int = 0) -> list[dict]:
    """Events oldest first, each its own detail with `id`, `kind` and `at` beside it."""
    with session(path) as db:
        query = select(Evidence).where(Evidence.conversation_id == conversation_id, Evidence.id > after)
        if kinds:
            query = query.where(Evidence.kind.in_(kinds))
        rows = db.scalars(query.order_by(Evidence.id)).all()
        return [{**json.loads(row.detail), "id": row.id, "kind": row.kind, "at": row.at} for row in rows]


def forget_conversation(path: Path, conversation_id: str) -> None:
    """Drop every event of a conversation that no longer exists."""
    with session(path) as db:
        db.execute(sql_delete(Evidence).where(Evidence.conversation_id == conversation_id))

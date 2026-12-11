"""Projects — workspaces: a name, a folder, and the conversations held in it."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import delete, select, update

from kith.domain.enums import PROJECT_STATUSES
from kith.infra.db.engine import as_dict, changed, session
from kith.infra.db.models import Conversation, Memory, Project
from kith.infra.db.support import notifies, utc_now_iso

# --------------------------------------------------------------------------- #
# Projects
# --------------------------------------------------------------------------- #


@notifies("project")
def add_project(path: Path, name: str, description: str = "", directory: str | None = None) -> dict:
    now = utc_now_iso()
    with session(path) as db:
        row = Project(
            name=name,
            description=description,
            status="active",
            directory=directory or None,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.flush()
        return as_dict(row)


def list_projects(path: Path) -> list[dict]:
    with session(path) as db:
        rows = db.scalars(select(Project).order_by(Project.updated_at.desc())).all()
        return [as_dict(row) for row in rows]


def get_project(path: Path, project_id: int) -> dict | None:
    with session(path) as db:
        row = db.get(Project, project_id)
        return as_dict(row) if row else None


@notifies("project")
def update_project(
    path: Path,
    project_id: int,
    status: str | None = None,
    name: str | None = None,
    description: str | None = None,
) -> dict | None:
    if status is not None and status not in PROJECT_STATUSES:
        raise ValueError(f"status must be one of {PROJECT_STATUSES}")
    with session(path) as db:
        row = db.get(Project, project_id)
        if row is None:
            return None
        if status is not None:
            row.status = status
        if name is not None:
            row.name = name
        if description is not None:
            row.description = description
        row.updated_at = utc_now_iso()
        db.flush()
        return as_dict(row)


@notifies("project")
def delete_project(path: Path, project_id: int) -> bool:
    with session(path) as db:
        # Orphan the conversations rather than delete them — the work outlives the grouping.
        # This was missed once, so every
        # session bound to a deleted project kept pointing at a row that no longer existed —
        # and a dangling id is not invisible: the history panel groups by it, finds no project
        # to name, and prints the number. Deleting a project left "Project #15" in the sidebar
        # holding one conversation, which is the deleted project still on screen under an id
        # for a name. See ui/components/chat/history-panel.tsx → groupByProject.
        db.execute(update(Conversation).where(Conversation.project_id == project_id).values(project_id=None))
        # And its memories become global rather than stranded. A project memory is admitted only
        # in that project's chats (`memories._scope`), so a memory left pointing at a deleted
        # project reaches no prompt at all — measured: two `core` memories stamped with a project
        # that no longer existed were "always with you" in name and in front of nobody in fact.
        # Global is the honest home for the same reason the conversations above are orphaned
        # rather than cascaded: the fact outlives the grouping, and `recall` still reaches it either way.
        db.execute(update(Memory).where(Memory.project_id == project_id).values(project_id=None))
        return changed(db.execute(delete(Project).where(Project.id == project_id))) > 0


def project_overview(path: Path) -> list[dict]:
    """Every project. It carried each one's task counts until the board went (2026-12-06)."""
    return list_projects(path)


@notifies("project")
def set_directory(path: Path, project_id: int, directory: str | None) -> dict | None:
    """Point a project at a folder, or unpoint it.

    Separate from ``update_project`` because it is not the same kind of change. Renaming a
    project is cosmetic; giving it a directory grants him a folder on your machine to work in
    unrestricted, which is a decision worth making on its own.
    """
    with session(path) as db:
        row = db.get(Project, project_id)
        if row is None:
            return None
        row.directory = str(directory) if directory else None
        row.updated_at = utc_now_iso()
        db.flush()
        return as_dict(row)


def linked_directories(path: Path) -> list[str]:
    """Every folder an active project is pointed at.

    Read by the permission check, so it is deliberately the narrowest question that answers
    it — a list of strings, no joins. Only active projects: closing a project
    should take back the freedom that came with linking its folder, otherwise a year of
    finished work leaves a trail of directories he may still write to unasked.
    """
    with session(path) as db:
        rows = db.scalars(select(Project).where(Project.status == "active")).all()
        return [row.directory for row in rows if row.directory]

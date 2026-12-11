"""The interface is told something changed only once the change can be read.

An event says "projects changed" and the interface answers it by asking. If the event leaves before
the write commits, the interface asks too early, reads the old state, and is told nothing again, so
the thing just written is not there until some other write comes along.

That is what happened to the task board for four months. A helper was inserted between
`@notifies("task")` and `add_task`, so the decorator ended up on `_project_dir`, which `add_task` and
`delete_task` both called *inside* their open session. Both published before their INSERT or DELETE
had committed, and neither published after. A test that only asked whether an event was heard kept
passing throughout, because it never asked what a reader could see when it was.

The board went on 2026-12-06. The rule did not: these read the database from a separate connection
at the moment of publishing, the way the interface's refetch does, for the repositories that still
announce — and the AST check below holds it for every one of them.
"""

from __future__ import annotations

import ast
import sqlite3
from pathlib import Path

import pytest

from kith.infra.db import repositories as repo
from kith.kernel import changes


@pytest.fixture
def heard(db: Path, monkeypatch):
    """Each `project` or `message` event, with what a separate reader could see when it went."""
    seen: list[tuple[str, set[str]]] = []
    real = changes.publish
    readable = {"project": "SELECT name FROM projects", "message": "SELECT body FROM messages"}

    def spy(kind: str, conversation: str = "") -> None:
        if kind in readable:
            with sqlite3.connect(db) as reader:
                seen.append((kind, {row[0] for row in reader.execute(readable[kind])}))
        real(kind, conversation)

    monkeypatch.setattr(changes, "publish", spy)
    return seen


def test_a_new_project_is_readable_when_the_interface_is_told(db: Path, heard) -> None:
    repo.projects.add_project(db, "Client portal")

    told = [rows for kind, rows in heard if kind == "project"]
    assert told, "making a project told nobody"
    assert all("Client portal" in rows for rows in told), f"told before the project was saved: {told}"


def test_a_deleted_project_is_gone_when_the_interface_is_told(db: Path, heard) -> None:
    project = repo.projects.add_project(db, "short lived")
    heard.clear()

    assert repo.projects.delete_project(db, int(project["id"]))

    told = [rows for kind, rows in heard if kind == "project"]
    assert told, "deleting a project told nobody"
    assert all("short lived" not in rows for rows in told), f"told before the project was deleted: {told}"


def test_a_new_message_is_readable_when_the_inbox_is_told(db: Path, heard) -> None:
    repo.messages.add_message(db, "look at this", kind="asked")

    told = [rows for kind, rows in heard if kind == "message"]
    assert told, "a new message told nobody"
    assert all("look at this" in rows for rows in told), f"told before the message was saved: {told}"


def _notifies_count(function: ast.FunctionDef) -> int:
    return sum(
        1
        for decorator in function.decorator_list
        if isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Name)
        and decorator.func.id == "notifies"
    )


def test_nothing_that_runs_inside_someone_elses_session_announces() -> None:
    """A function handed an open session is running inside its caller's transaction, and that
    caller has not committed yet, so it is too early for that function to announce anything.

    This is the shape of the slip above, checked across every repository so the next helper
    inserted under a decorator fails here instead of in the window. It also refuses the same
    decorator twice on one function, which is how the slip showed up one function further down.
    """
    root = Path(__file__).resolve().parent.parent / "kith" / "infra" / "db" / "repositories"
    wrong: list[str] = []
    for path in sorted(root.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef):
                continue
            count = _notifies_count(node)
            if not count:
                continue
            first = node.args.args[0].arg if node.args.args else ""
            if first in {"db", "session", "conn"}:
                wrong.append(f"{path.name}:{node.lineno} {node.name} takes an open session")
            if count > 1:
                wrong.append(f"{path.name}:{node.lineno} {node.name} announces {count} times")
    assert not wrong, "\n".join(wrong)

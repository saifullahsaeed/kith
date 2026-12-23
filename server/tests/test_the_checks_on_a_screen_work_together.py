"""The checks on changed screens, asked together and of the real record, with nothing stood in.

Each was built and tested with the others stubbed. What matters to the person is the order they
come in: a page nobody has opened is opened first, then judged, and only then may the work end.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

import kith.config
from kith.services import critic, evidence, finishing, screens, task_list

PAGE = "export function Logs() {\n  return <main>Logs</main>;\n}\n"


@pytest.fixture
def chat() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


@pytest.fixture(autouse=True)
def sees(monkeypatch) -> None:
    monkeypatch.setattr(kith.config, "model_capabilities", lambda: {"images": True})
    monkeypatch.setattr(critic, "model_capabilities", lambda: {"images": True})


@pytest.fixture(params=["product", "build/product", "test/product"])
def page(request, tmp_path: Path) -> Path:
    """A page of an app in a repository, kept under folders whose names mean something inside one."""
    here = tmp_path / request.param
    (here / "src").mkdir(parents=True)
    (here / ".git").mkdir()
    (here / "package.json").write_text("{}")
    (here / "src" / "Logs.tsx").write_text(PAGE)
    return here / "src" / "Logs.tsx"


@pytest.fixture
def shot(tmp_path: Path) -> str:
    (tmp_path / "logs.png").write_bytes(b"\x89PNG")
    return str(tmp_path / "logs.png")


def _keys(chat: str) -> list[str]:
    return [one.key for one in finishing.blocking(chat)]


def test_a_page_is_opened_then_judged_then_done(db, chat, page, shot):
    evidence.note(chat, "edit", {"paths": [str(page)], "lines": 60})
    assert _keys(chat) == ["screens"], "nobody can judge a page nobody has opened"

    screens.looked(chat, "http://localhost:5173/logs", pictures=[shot], drawn_by=[str(page)])
    (held,) = finishing.blocking(chat)
    assert held.key == "critic" and shot in held.said

    evidence.note(chat, "critique", {"pictures": [shot], "against": [], "worst": [], "must": 0, "files": []})
    assert _keys(chat) == []


def test_the_last_tick_waits_for_both_and_there_is_a_way_out(db, chat, page):
    task_list.call(chat, {"tasks": [{"title": "The logs page"}]})
    evidence.note(chat, "edit", {"paths": [str(page)], "lines": 60})

    out = task_list.call(chat, {"done": ["1"]})
    assert out["tasks"][0]["status"] != task_list.DONE and "Logs.tsx" in out["note"]

    out = task_list.call(chat, {"not_done": {"1": "the app does not start here"}})
    assert out["tasks"][0]["status"] == task_list.NOT_DONE

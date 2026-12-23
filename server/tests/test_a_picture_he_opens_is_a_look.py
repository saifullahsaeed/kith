"""A picture opened with `read_file` is a look, as much as one the browser took.

Two ways of working end there. A drawing on a canvas is checked with check_design.py, which writes a
picture of it that he then opens. And an agent that runs a Playwright script of its own — 15 of them
did in December 2026 — opens the screenshots it took: told afterwards that nobody had looked at its
screens, it would have been told something false.
"""

from __future__ import annotations

import base64
import os
import time
import uuid
from pathlib import Path

import pytest

import kith.config
from kith.infra import permissions, workspace
from kith.kernel import session_context
from kith.services import evidence, screens
from kith.tools import run_tool

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
PAGE = "export const Logs = () => <main>Logs</main>;\n"


@pytest.fixture
def chat() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


@pytest.fixture(autouse=True)
def sees(monkeypatch) -> dict:
    can = {"images": True}
    monkeypatch.setattr(kith.config, "model_capabilities", lambda: can)
    return can


@pytest.fixture
def folder() -> Path:
    here = Path(workspace.base_dir()) / f"job-{uuid.uuid4().hex[:6]}"
    here.mkdir(parents=True)
    return here


def _writes(chat: str, file: Path, text: str) -> str:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)
    evidence.note(chat, "edit", {"paths": [str(file)], "lines": 1})
    return str(file)


def _picture(file: Path, *, minutes_ago: int = 0) -> str:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(PNG)
    made = time.time() - 60 * minutes_ago
    os.utime(file, (made, made))
    return str(file)


def _opens(chat: str, db: Path, *files: str) -> None:
    with session_context.working_in(chat):
        assert run_tool("read_file", {"paths": list(files)}, db)["ok"]


class TestADrawingOnACanvas:
    def test_the_checkers_picture_of_a_board_is_a_look_at_that_board(self, db, chat, folder):
        boards = folder / "canvases" / "sign-in"
        _writes(chat, boards / "sign-in.dc.html", "<p>")
        other = _writes(chat, boards / "forgot.dc.html", "<p>")
        _opens(chat, db, _picture(folder / ".kith/scratch/shots/sign-in.dc-390.png"))
        assert screens.unseen(chat) == [other]
        look = evidence.last(chat, "look")
        assert look is not None and look["pictures"][0].endswith("sign-in.dc-390.png")

    def test_and_at_what_that_board_is_made_of(self, db, chat, folder):
        """A part and a stylesheet have no picture of their own: they are seen where they are used."""
        boards = folder / "canvases" / "sign-in"
        _writes(chat, boards / "sign-in.dc.html", '<link href="styles.css"><dc-import name="legal">')
        _writes(chat, boards / "styles.css", "p {}")
        _writes(chat, boards / "legal.dc.html", "<small>")
        _opens(chat, db, _picture(folder / "shots/sign-in.dc-390.png"))
        assert screens.unseen(chat) == []

    def test_two_canvases_with_a_board_of_the_same_name(self, db, chat, folder):
        _writes(chat, folder / "canvases/a/home.dc.html", "<p>")
        second = _writes(chat, folder / "canvases/b/home.dc.html", "<p>")
        _opens(chat, db, _picture(folder / "shots/a/home.dc-390.png"))
        assert screens.unseen(chat) == [second]

    def test_running_the_checker_and_not_opening_its_picture_is_not_a_look(self, db, chat, folder):
        board = _writes(chat, folder / "canvases/a/home.dc.html", "<p>")
        _picture(folder / "shots/home.dc-390.png")
        assert screens.unseen(chat) == [board]

    def test_a_picture_from_before_the_last_change_is_of_the_screen_as_it_was(self, db, chat, folder):
        board = _writes(chat, folder / "canvases/a/home.dc.html", "<p>")
        _opens(chat, db, _picture(folder / "shots/home.dc-390.png", minutes_ago=5))
        assert screens.unseen(chat) == [board]

    def test_some_other_picture_is_not_a_look_at_a_board(self, db, chat, folder):
        """A reference he saved to draw from is opened in the middle of drawing."""
        board = _writes(chat, folder / "canvases/a/home.dc.html", "<p>")
        _opens(chat, db, _picture(folder / "reference.png"))
        assert screens.unseen(chat) == [board]


class TestAScreenshotOfHisOwn:
    def test_it_is_taken_as_a_look_at_the_screens_changed_before_it(self, db, chat, folder):
        """Nothing says which page it is of, so it counts for them all: missing one is better than
        telling an agent that opened every screenshot that it looked at nothing."""
        _writes(chat, folder / "src/Logs.tsx", PAGE)
        _writes(chat, folder / "src/theme.css", "p {}")
        _opens(chat, db, _picture(folder / "out/logs.png"), _picture(folder / "out/logs-390.png"))
        assert screens.unseen(chat) == []
        after = _writes(chat, folder / "src/Logs.tsx", PAGE)
        assert screens.unseen(chat) == [after]

    def test_a_picture_the_app_is_made_with_is_not_one(self, db, chat, folder):
        page = _writes(chat, folder / "src/Logs.tsx", PAGE)
        _opens(chat, db, _picture(folder / "public/logo.png"))
        assert screens.unseen(chat) == [page]

    def test_a_picture_the_browser_took_was_already_counted_for_what_it_shows(
        self, db, chat, folder, monkeypatch
    ):
        monkeypatch.setattr(permissions, "mode", lambda: permissions.Mode.BYPASS)
        page = _writes(chat, folder / "src/Logs.tsx", PAGE)
        _opens(chat, db, _picture(workspace.internal() / "browser" / "browser-1.png"))
        assert screens.unseen(chat) == [page]

    def test_a_model_that_cannot_see_was_shown_nothing(self, db, chat, folder, sees):
        page = _writes(chat, folder / "src/Logs.tsx", PAGE)
        sees["images"] = False
        _opens(chat, db, _picture(folder / "out/logs.png"))
        assert screens.unseen(chat) == [page]

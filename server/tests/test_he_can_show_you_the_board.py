"""He can put a design in front of you, instead of describing one.

Asked to show a board he went looking for the word: `find -iname "*board*"`, `git log | grep
board`, two plugin reads, `ls boards/`. Three commands to not find a thing that was already one
click away on the screen in front of his person — because the surface that draws designs belongs
to the interface, and nothing he had could open it.

The tool returns what is actually on the board rather than an acknowledgement: "ok" teaches him
nothing about what happened, and the titles are what his next sentence has to name.

Until 2026-12-06 it took a board task's id and showed that task's HTML deliverables. Then it took
the files, as `design` show. Since 2026-12-20 a design lives on a titled `canvas`, and the old
calls — `show_canvas`, `show_board`, `design` show — all open a **temporary** canvas of the files
they name (`canvas` open with `files`): nothing saved, no canvas folder made, the conversation's
own canvas left alone. These are those old calls, still working.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kith import tools
from kith.infra.db import migrations
from kith.infra.db import repositories as repo
from kith.kernel import session_context
from kith.services import showing


@pytest.fixture
def brain(tmp_path: Path) -> Path:
    place = tmp_path / "agent.db"
    migrations.init(place)
    return place


@pytest.fixture(autouse=True)
def nothing_held_over():
    showing.clear()
    yield
    showing.clear()


@pytest.fixture
def screens(tmp_path: Path) -> Path:
    """Two designs and a file that is not one."""
    folder = tmp_path / "screens"
    folder.mkdir()
    (folder / "a-comfortable.html").write_text("<main>A</main>")
    (folder / "b_compact.html").write_text("<main>B</main>")
    (folder / "q4.pdf").write_bytes(b"%PDF-1.4")
    return folder


def _call(brain: Path, *files: Path, name: str = "show_canvas", **more) -> dict:
    """The call as an old transcript holds it, through the dispatcher that translates it."""
    return tools.run_tool(name, {"files": [str(f) for f in files], **more}, brain)


def _show(brain: Path, *files: Path, **more) -> dict:
    answer = _call(brain, *files, **more)
    assert answer["ok"] is True, answer
    return answer["result"]


class TestShowing:
    def test_it_puts_the_board_in_front_of_them(self, brain, screens):
        answer = _show(brain, screens / "a-comfortable.html")
        assert answer["shown"] is True

        held = showing.current()
        assert held is not None
        assert held["kind"] == "canvas"
        assert held["board"] == answer["board"]
        assert held["board"].startswith("adhoc-")
        assert [one["file"] for one in held["designs"]] == [str(screens / "a-comfortable.html")]
        # The designs travel with it, so the interface opens it without asking for a task.
        assert "taskId" not in held

    def test_it_answers_with_what_is_on_it(self, brain, screens):
        """Not "ok". The titles are what his next sentence has to name."""
        answer = _show(brain, screens / "a-comfortable.html", screens / "b_compact.html")
        assert [one["title"] for one in answer["designs"]] == ["a-comfortable", "b_compact"]
        assert [one["title"] for one in answer["layout"]["artboards"]] == ["a-comfortable", "b_compact"]
        assert "task" not in answer

    def test_a_note_rides_along(self, brain, screens):
        """The old call's note is the temporary canvas's title."""
        answer = _show(brain, screens / "a-comfortable.html", note="look at the row height")
        assert showing.current()["note"] == "look at the row height"
        assert answer["canvas"]["title"] == "look at the row height"

    def test_it_opens_beside_the_chat_that_asked(self, brain, screens):
        with session_context.working_in("c-7"):
            _show(brain, screens / "a-comfortable.html")

        assert showing.current()["conversation"] == "c-7"

    def test_it_carries_the_project_the_conversation_is_in(self, brain, screens):
        """The designs resolve their assets and design system against it."""
        project = repo.projects.add_project(brain, "Portal", "", str(screens))
        repo.conversations.create(brain, "c-8", "designing", "kith-8")
        repo.conversations.set_project(brain, "c-8", int(project["id"]))

        with session_context.working_in("c-8"):
            answer = _show(brain, screens / "a-comfortable.html")

        assert answer["project_id"] == int(project["id"])
        assert showing.current()["projectId"] == int(project["id"])

    def test_it_says_it_is_temporary_and_how_to_keep_it(self, brain, screens):
        answer = _show(brain, screens / "a-comfortable.html")
        assert answer["temporary"] is True
        assert "open" in answer["next"]


class TestWhenThereIsNothingToShow:
    """Refused rather than opened with holes in it: an empty or broken board looks like the
    interface failing, and would be his fault in a way he could not see."""

    def test_a_file_that_is_not_there(self, brain, screens):
        answer = _call(brain, screens / "nope.html")
        assert answer["ok"] is False
        assert "nope.html" in answer["error"]
        assert showing.current() is None

    def test_a_file_that_is_not_a_design(self, brain, screens):
        answer = _call(brain, screens / "q4.pdf")
        assert answer["ok"] is False
        assert "q4.pdf" in answer["error"]
        assert showing.current() is None

    def test_one_bad_file_opens_none_of_them(self, brain, screens):
        answer = _call(brain, screens / "a-comfortable.html", screens / "nope.html")
        assert answer["ok"] is False
        assert showing.current() is None

    def test_naming_nothing(self, brain):
        answer = tools.run_tool("show_canvas", {"files": []}, brain)
        assert answer["ok"] is False
        assert showing.current() is None


class TestTaking:
    def test_it_is_forgotten_once_taken(self, brain, screens):
        """It means "he just asked", not "this is on screen" — otherwise relaunching the app
        reopens a board from last Tuesday."""
        _show(brain, screens / "a-comfortable.html")
        assert showing.current() is not None

        showing.clear()
        assert showing.current() is None

    def test_the_latest_one_wins(self, brain, screens):
        _show(brain, screens / "a-comfortable.html")
        _show(brain, screens / "b_compact.html")
        assert [one["title"] for one in showing.current()["designs"]] == ["b_compact"]


class TestTheOldNames:
    def test_show_board_and_show_canvas_open_a_temporary_canvas(self):
        """`show_board` was renamed `show_canvas` when the ```html fence was retired, which became
        `design` show; all three are `canvas` open with the files now."""
        from kith.tools import aliases

        for old in ("show_board", "show_canvas"):
            gone = aliases.retired(old)
            assert gone is not None and gone.now == "canvas"
            assert aliases.suggest(old) == "canvas"
            assert aliases.translate(gone, {"files": ["a.html"], "note": "hi", "full": True}) == {
                "action": "open",
                "files": ["a.html"],
                "title": "hi",
            }

    def test_each_old_spelling_says_the_new_one(self, brain, screens):
        for name, extra in (("show_board", {}), ("design", {"action": "show"})):
            answer = _call(brain, screens / "a-comfortable.html", name=name, **extra)
            assert answer["ok"] is True, answer
            assert "`canvas`" in answer["result"]["note"]

    def test_design_no_longer_offers_show(self):
        design = tools.get("design")
        assert "show" not in design.properties["action"]["enum"]
        assert "files" not in design.properties and "note" not in design.properties

    def test_add_deliverable_points_at_the_canvas_too(self):
        """Most of what was attached as a deliverable was a design, and a design is on a canvas."""
        from kith.tools import aliases

        assert aliases.suggest("add_deliverable") == "canvas"


class TestWhere:
    """Beside the chat. He widens it to the whole window himself."""

    def test_beside_the_chat(self, brain, screens):
        _show(brain, screens / "a-comfortable.html")
        assert showing.current()["full"] is False

    def test_an_old_full_is_not_an_error(self, brain, screens):
        """`full` asked for the whole window. A canvas opens beside the chat, and the pane's own
        button widens it; the old argument is dropped rather than refused."""
        _show(brain, screens / "a-comfortable.html", full=True)
        assert showing.current()["full"] is False

    def test_an_agent_does_not_move_his_screen(self, brain, screens, monkeypatch):
        """An agent's call never takes over his window; the canvas only says it changed."""
        from kith.services import agents

        monkeypatch.setattr(agents, "is_agent", lambda conversation: conversation == "agent-3")
        with session_context.working_in("agent-3"):
            answer = _show(brain, screens / "a-comfortable.html")
        assert answer["shown"] is False
        assert showing.current() is None

    def test_a_chat_is_its_own_root(self, brain, screens):
        with session_context.working_in("c-9"):
            _show(brain, screens / "a-comfortable.html")
        assert showing.current()["root"] == "c-9"

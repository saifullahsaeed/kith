"""He can put a design in front of you, instead of describing one.

Asked to show a board he went looking for the word: `find -iname "*board*"`, `git log | grep
board`, two plugin reads, `ls boards/`. Three commands to not find a thing that was already one
click away on the screen in front of his person — because the surface that draws designs belongs
to the interface, and nothing he had could open it.

The tool returns what is actually on the board rather than an acknowledgement: "ok" teaches him
nothing about what happened, and the titles are what his next sentence has to name.

Until 2026-12-06 it took a board task's id and showed that task's HTML deliverables, so showing a
screen meant filing a task and attaching the file first. The board went; it takes the files now,
and the board belongs to the conversation that asked.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kith.infra.db import migrations
from kith.infra.db import repositories as repo
from kith.kernel import session_context
from kith.services import showing
from kith.tools import design as design_tools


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


def _show(brain: Path, *files: Path, **more) -> dict:
    return design_tools.show_canvas(brain, {"files": [str(f) for f in files], **more})


class TestShowing:
    def test_it_puts_the_board_in_front_of_them(self, brain, screens):
        answer = _show(brain, screens / "a-comfortable.html")
        assert answer["shown"] is True

        held = showing.current()
        assert held is not None
        assert held["kind"] == "board"
        assert held["board"] == answer["board"]
        assert [one["file"] for one in held["designs"]] == [str(screens / "a-comfortable.html")]
        # The designs travel with it, so the interface opens it without asking for a task.
        assert "taskId" not in held

    def test_it_answers_with_what_is_on_it(self, brain, screens):
        """Not "ok". The titles are what his next sentence has to name."""
        answer = _show(brain, screens / "a-comfortable.html", screens / "b_compact.html")
        assert [one["title"] for one in answer["designs"]] == ["a comfortable", "b compact"]
        assert "task" not in answer

    def test_a_note_rides_along(self, brain, screens):
        _show(brain, screens / "a-comfortable.html", note="look at the row height")
        assert showing.current()["note"] == "look at the row height"

    def test_the_board_is_the_conversation_s(self, brain, screens):
        """One board per conversation, so what a person arranges stays with the chat that made it."""
        with session_context.working_in("c-7"):
            answer = _show(brain, screens / "a-comfortable.html")

        assert answer["board"] == "chat-c-7"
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


class TestWhenThereIsNothingToShow:
    """Refused rather than opened with holes in it: an empty or broken board looks like the
    interface failing, and would be his fault in a way he could not see."""

    def test_a_file_that_is_not_there(self, brain, screens):
        with pytest.raises(ValueError, match=r"nope\.html"):
            _show(brain, screens / "nope.html")
        assert showing.current() is None

    def test_a_file_that_is_not_a_design(self, brain, screens):
        with pytest.raises(ValueError, match=r"q4\.pdf"):
            _show(brain, screens / "q4.pdf")
        assert showing.current() is None

    def test_one_bad_file_opens_none_of_them(self, brain, screens):
        with pytest.raises(ValueError):
            _show(brain, screens / "a-comfortable.html", screens / "nope.html")
        assert showing.current() is None

    def test_naming_nothing(self, brain):
        with pytest.raises(ValueError):
            design_tools.show_canvas(brain, {"files": []})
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
        assert [one["title"] for one in showing.current()["designs"]] == ["b compact"]


class TestTheOldNames:
    def test_show_board_points_at_the_canvas(self):
        """Renamed to `show_canvas` when the ```html fence was retired, and the canvas is now
        `design` show. Since 2026-12-06 it takes files rather than a task id, so an old call has
        nothing to translate and is a suggestion."""
        from kith.tools import aliases

        assert aliases.retired("show_board") is None
        assert aliases.suggest("show_board") == "design"

    def test_add_deliverable_points_at_the_canvas_too(self):
        """Most of what was attached as a deliverable was a design, and a design is shown by name."""
        from kith.tools import aliases

        assert aliases.suggest("add_deliverable") == "design"


class TestWhere:
    """Beside the chat by default; the whole window only when he asks for it."""

    def test_beside_the_chat_unless_asked(self, brain, screens):
        answer = _show(brain, screens / "a-comfortable.html")
        assert answer["where"] == "beside the chat"
        assert showing.current()["full"] is False

    def test_the_whole_window_when_asked(self, brain, screens):
        answer = _show(brain, screens / "a-comfortable.html", full=True)
        assert answer["where"] == "across their whole window"
        assert showing.current()["full"] is True

    def test_an_agents_board_names_the_chat_at_the_top_of_its_tree(self, brain, screens, monkeypatch):
        # The window opens an agent's board beside that chat, whether or not its view is open.
        from kith.services import agents

        monkeypatch.setattr(agents, "root_of", lambda conversation: "chat-root")
        with session_context.working_in("agent-3"):
            _show(brain, screens / "a-comfortable.html")
        assert showing.current()["conversation"] == "agent-3"
        assert showing.current()["root"] == "chat-root"

    def test_a_chat_is_its_own_root(self, brain, screens):
        with session_context.working_in("c-9"):
            _show(brain, screens / "a-comfortable.html")
        assert showing.current()["root"] == "c-9"

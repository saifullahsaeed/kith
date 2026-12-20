"""He can put a file in front of you: a picture in the chat, anything else beside it.

He could make a chart, take a screenshot or write a report, and the most he could do with it was
name its path in a sentence. `show` splits by kind: a picture is drawn in the chat from the call's
result (no window needed), and any other file is opened in the chat's Files panel by the window —
which answers, so a window that is not there is reported rather than claimed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kith.kernel import session_context
from kith.tools import show as show_tool


@pytest.fixture
def made(tmp_path: Path) -> Path:
    (tmp_path / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "logo.svg").write_text("<svg/>")
    (tmp_path / "report.md").write_text("# Q3")
    return tmp_path


@pytest.fixture
def window(monkeypatch):
    """A window that opens what it is asked to, and remembers what that was."""
    from kith.services.plugins import calls

    asked: list[dict] = []

    def new(conversation, plugin, command, view, args, **_):
        asked.append({"plugin": plugin, "command": command, "view": view, "args": args})
        return "call-1"

    monkeypatch.setattr(calls, "new", new)
    monkeypatch.setattr(calls, "ask", lambda call_id: {"ok": True, "opened": True})
    monkeypatch.setattr(session_context, "unattended", lambda: False)
    return asked


def _show(tmp_path: Path, *files: str, **more) -> dict:
    return show_tool.show(tmp_path, {"files": [str(tmp_path / one) for one in files], **more})


def test_a_picture_is_drawn_in_the_chat_without_a_window(made, window):
    answer = _show(made, "chart.png", "logo.svg")
    assert answer == {"in_chat": [str(made / "chart.png"), str(made / "logo.svg")]}
    # Nothing asked of the window: the reply draws it from this result.
    assert window == []


def test_any_other_file_opens_beside_the_chat(made, window):
    answer = _show(made, "report.md", full=True)
    assert answer == {"beside_chat": [str(made / "report.md")]}
    assert window == [
        {
            "plugin": "@kith",
            "command": "show",
            "view": "files",
            "args": {"files": [str(made / "report.md")], "full": True},
        }
    ]


def test_a_window_that_did_not_open_it_is_said_so(made, window, monkeypatch):
    from kith.services.plugins import calls

    monkeypatch.setattr(calls, "ask", lambda call_id: {"ok": False, "error": "no chat on screen"})
    answer = _show(made, "report.md", "chart.png")
    assert answer["in_chat"] == [str(made / "chart.png")]
    assert answer["not_opened"] == [str(made / "report.md")]
    assert answer["why"] == "no chat on screen"
    assert "beside_chat" not in answer


def test_nobody_here_means_nothing_is_opened(made, window, monkeypatch):
    monkeypatch.setattr(session_context, "unattended", lambda: True)
    answer = _show(made, "report.md")
    assert answer["not_opened"] == [str(made / "report.md")]
    assert window == []


def test_a_file_that_is_not_there_is_refused_whole(made, window):
    with pytest.raises(ValueError, match=r"no such file: .*gone\.png"):
        _show(made, "chart.png", "gone.png")
    assert window == []


@pytest.fixture
def nothing_shown():
    from kith.services import showing

    showing.clear()
    yield showing
    showing.clear()


def test_a_page_opens_live_on_a_temporary_canvas_not_in_files(made, window, nothing_shown):
    """A page shown as text in the Files panel is markup to read. On a temporary canvas it runs,
    sealed, the way it will be seen — through `canvas` open with files, saved nowhere."""
    (made / "home.html").write_text("<title>Home</title><p>home</p>")
    (made / "card.dc.html").write_text("<x-dc><p>card</p></x-dc>")
    with session_context.working_in("c-1"):
        answer = _show(made, "home.html", "card.dc.html", "chart.png", "report.md")

    assert answer["in_chat"] == [str(made / "chart.png")]
    assert answer["on_canvas"] == [str(made / "home.html"), str(made / "card.dc.html")]
    assert answer["beside_chat"] == [str(made / "report.md")]
    # Only the report went to the Files panel.
    assert [one["args"]["files"] for one in window] == [[str(made / "report.md")]]
    held = nothing_shown.current()
    assert held["kind"] == "canvas" and held["board"].startswith("adhoc-")
    assert sorted(one["file"] for one in held["designs"]) == sorted(
        str((made / name).resolve()) for name in ("home.html", "card.dc.html")
    )


def test_a_page_nobody_can_see_is_said_so(made, window, nothing_shown, monkeypatch):
    (made / "home.html").write_text("<p>home</p>")
    monkeypatch.setattr(session_context, "unattended", lambda: True)
    answer = _show(made, "home.html")
    assert answer["not_opened"] == [str(made / "home.html")]
    assert answer["why"]
    assert nothing_shown.current() is None


def test_a_page_the_canvas_refuses_opens_nothing(made, window, nothing_shown):
    """Pages open first, so one that may not be shown fails the call before the rest opens."""
    (made / ".hidden").mkdir()
    (made / ".hidden" / "x.html").write_text("<p>x</p>")
    with pytest.raises(ValueError, match="hidden"):
        _show(made, ".hidden/x.html", "report.md")
    assert window == []
    assert nothing_shown.current() is None


def test_the_result_never_carries_the_picture_itself(made, window):
    """A `data:` URI in the result would go to the model as an image and be replayed every round."""
    answer = _show(made, "chart.png")
    assert "data:" not in repr(answer)

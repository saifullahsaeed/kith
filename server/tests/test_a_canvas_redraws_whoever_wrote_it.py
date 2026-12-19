"""A frame redraws within a second of its file changing, whoever wrote the file.

Kith's tools, an agent in a worktree and his own editor all write with plain file writes, so the
only thing that sees every one of them is looking at the files. `services/canvas_watch` does that
by comparing a cheap signature (size and mtime) between polls, for exactly the tickets the
window asked about, and says `canvas` changed once per poll that saw anything.

These pin the three things that can go wrong quietly: a write nobody noticed, a scope nobody
stopped watching, and an ad-hoc view that walks a project it was never given.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from kith.kernel import changes
from kith.services import canvas_frames, canvas_watch, canvases


@pytest.fixture
def published(monkeypatch) -> list[tuple]:
    """What `changes.publish` was asked to say."""
    said: list[tuple] = []
    monkeypatch.setattr(changes, "publish", lambda kind, conversation="": said.append((kind, conversation)))
    return said


@pytest.fixture
def canvas():
    made = canvases.open_or_create("Watched")
    (made.folder / "a.html").write_text("<p>one</p>")
    return made


def _bump(path: Path, text: str) -> None:
    """A write the signature must see even inside one mtime tick."""
    path.write_text(text)
    later = time.time() + 5
    os.utime(path, (later, later))


def test_a_write_by_any_hand_is_noticed(canvas):
    canvas_watch.watch(canvas_frames.ticket_for(canvas.slug))
    assert canvas_watch.poll_once() is False

    # No tool, no API: just the file, as an editor or another process would write it.
    (canvas.folder / "a.html").write_text("<p>two, and longer</p>")
    assert canvas_watch.poll_once() is True
    assert canvas_watch.poll_once() is False

    (canvas.folder / "b.html").write_text("<p>new</p>")
    assert canvas_watch.poll_once() is True
    assert canvas_watch.poll_once() is False

    (canvas.folder / "b.html").unlink()
    assert canvas_watch.poll_once() is True


def test_a_canvas_scope_walks_its_folder_but_not_dot_names(canvas):
    (canvas.folder / "sub").mkdir()
    (canvas.folder / "sub" / "deep.css").write_text("p{}")
    (canvas.folder / ".git").mkdir()
    canvas_watch.watch(canvas_frames.ticket_for(canvas.slug))

    (canvas.folder / "sub" / "deep.css").write_text("p{color:red}")
    assert canvas_watch.poll_once() is True

    (canvas.folder / ".git" / "HEAD").write_text("ref")
    (canvas.folder / ".hidden").write_text("x")
    assert canvas_watch.poll_once() is False


def test_watching_twice_is_one_watch(canvas):
    ticket = canvas_frames.ticket_for(canvas.slug)
    canvas_watch.watch(ticket)
    canvas_watch.watch(ticket)
    assert canvas_watch.watching() == [ticket]

    (canvas.folder / "a.html").write_text("<p>changed</p>")
    assert canvas_watch.poll_once() is True
    assert canvas_watch.poll_once() is False


def test_a_ticket_that_opens_nothing_is_not_watched():
    canvas_watch.watch("nonsense.not-a-ticket")
    assert canvas_watch.watching() == []
    assert canvas_watch.poll_once() is False


def test_an_idle_scope_is_forgotten(canvas, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(canvas_watch, "clock", lambda: now[0])
    ticket = canvas_frames.ticket_for(canvas.slug)

    canvas_watch.watch(ticket)
    now[0] += canvas_watch.IDLE_SECONDS - 1
    canvas_watch.poll_once()
    assert canvas_watch.watching() == [ticket]

    # Asked for again: the clock starts over.
    canvas_watch.watch(ticket)
    now[0] += canvas_watch.IDLE_SECONDS - 1
    canvas_watch.poll_once()
    assert canvas_watch.watching() == [ticket]

    now[0] += 2
    (canvas.folder / "a.html").write_text("<p>nobody is looking</p>")
    assert canvas_watch.poll_once() is False
    assert canvas_watch.watching() == []


def test_an_adhoc_scope_does_not_walk_the_project(tmp_path):
    project = tmp_path / "proj"
    (project / "screens").mkdir(parents=True)
    (project / "src").mkdir()
    page = project / "screens" / "a.html"
    page.write_text("<p>a</p>")
    (project / "screens" / "style.css").write_text("p{}")
    ticket = canvas_frames.adhoc([page])
    canvas_watch.watch(ticket)

    (project / "src" / "x.py").write_text("print(1)")
    (project / "README.md").write_text("hi")
    (project / "screens" / "notes.txt").write_text("not an asset a page may load")
    assert canvas_watch.poll_once() is False

    # What it does watch: the listed page, and the assets beside it.
    _bump(page, "<p>edited</p>")
    assert canvas_watch.poll_once() is True
    _bump(project / "screens" / "style.css", "p{color:red}")
    assert canvas_watch.poll_once() is True
    (project / "screens" / "logo.svg").write_text("<svg/>")
    assert canvas_watch.poll_once() is True
    assert canvas_watch.poll_once() is False


def test_an_adhoc_scope_notices_its_page_being_deleted(tmp_path):
    page = tmp_path / "a.html"
    page.write_text("<p>a</p>")
    canvas_watch.watch(canvas_frames.adhoc([page]))
    page.unlink()
    assert canvas_watch.poll_once() is True


def test_a_huge_folder_is_capped_and_said(canvas, monkeypatch, capsys):
    monkeypatch.setattr(canvas_frames, "MAX_FILES", 3)
    for n in range(6):
        (canvas.folder / f"f{n}.css").write_text("p{}")
    canvas_watch.watch(canvas_frames.ticket_for(canvas.slug))
    assert "holds over 3 files" in capsys.readouterr().out


def test_a_poll_with_a_change_publishes_one_canvas_event(canvas, published):
    canvas_watch.watch(canvas_frames.ticket_for(canvas.slug))
    for n in range(5):
        (canvas.folder / f"p{n}.html").write_text("<p>x</p>")

    assert canvas_watch.poll_once() is True
    assert published == [("canvas", "")]

    assert canvas_watch.poll_once() is False
    assert published == [("canvas", "")]


def test_the_thread_starts_on_the_first_watch_and_says_what_it_saw(canvas, published, monkeypatch):
    monkeypatch.setattr(canvas_watch, "AUTOSTART", True)
    monkeypatch.setattr(canvas_watch, "INTERVAL", 0.02)
    assert not canvas_watch.running()

    canvas_watch.watch(canvas_frames.ticket_for(canvas.slug))
    assert canvas_watch.running()
    assert any(t.daemon for t in threading.enumerate() if t.name == canvas_watch.THREAD_NAME)

    (canvas.folder / "a.html").write_text("<p>written while the thread polls</p>")
    deadline = time.monotonic() + 3
    while not published and time.monotonic() < deadline:
        time.sleep(0.02)
    assert published == [("canvas", "")]


def test_watch_and_poll_may_race_without_losing_a_scope(canvas, monkeypatch):
    tickets = [canvas_frames.ticket_for(canvas.slug)]
    errors: list[BaseException] = []

    def hammer():
        try:
            for _ in range(200):
                canvas_watch.watch(tickets[0])
        except BaseException as caught:  # pragma: no cover - the failure being looked for
            errors.append(caught)

    thread = threading.Thread(target=hammer)
    thread.start()
    for _ in range(200):
        canvas_watch.poll_once()
    thread.join()

    assert not errors
    assert canvas_watch.watching() == tickets


def test_the_ticket_route_starts_watching(canvas, monkeypatch):
    import kith.settings as settings
    from kith.api import auth
    from kith.app import create_app

    monkeypatch.setattr(auth, "_cached", None)
    client = create_app().test_client()
    answer = client.post(
        "/api/canvas/ticket", json={"slug": canvas.slug}, headers={auth.HEADER: auth.token(settings.DATA_DIR)}
    )
    assert answer.status_code == 200
    assert canvas_watch.watching() == [answer.get_json()["ticket"]]

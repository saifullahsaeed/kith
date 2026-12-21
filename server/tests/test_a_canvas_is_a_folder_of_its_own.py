"""A canvas is a folder of its own: its title names it, its index is guarded, and nothing
asked of it can reach outside it.

The store is the foundation for every other canvas piece (layout, frame serving, the tool), so
these pin the three things they all lean on: a title always lands on one stable folder, two
writers never silently overwrite each other, and a path from a frame never leaves the folder.
"""

from __future__ import annotations

import json
import os

import pytest

from kith.services import canvases


def test_a_title_becomes_a_folder():
    canvas = canvases.open_or_create("Client portal — client side")

    assert canvas.slug == "client-portal-client-side"
    assert canvas.folder == canvases.ROOT() / "client-portal-client-side"
    on_disk = json.loads((canvas.folder / "canvas.json").read_text())
    assert on_disk["v"] == 3
    assert on_disk["title"] == "Client portal — client side"
    assert on_disk["launch"] == {"view": "canvas"}
    assert on_disk["pages"] == [] and on_disk["boards"] == {} and on_disk["notes"] == {}
    assert on_disk["project"] is None


def test_the_same_title_opens_the_same_canvas():
    first = canvases.open_or_create("Client Portal")
    second = canvases.open_or_create("client PORTAL")

    assert second.slug == first.slug
    assert [p.name for p in canvases.ROOT().iterdir()] == [first.slug]


def test_a_title_with_no_latin_letters_gets_a_stable_slug():
    first = canvases.open_or_create("لوحة التصميم")
    other = canvases.open_or_create("画面の設計")
    again = canvases.open_or_create("لوحة التصميم")

    assert first.slug == "canvas"
    assert other.slug == "canvas-2"
    assert again.slug == "canvas"


def test_a_long_title_is_cut_to_sixty_characters():
    assert len(canvases.slug_of("a" * 200)) == 60


def test_a_stale_save_is_refused():
    canvases.open_or_create("Pricing")
    mine = canvases.load("pricing")
    theirs = canvases.load("pricing")

    canvases.save(mine, {**mine.index, "pages": [{"id": "p1"}]})

    with pytest.raises(canvases.CanvasConflict):
        canvases.save(theirs, {**theirs.index, "pages": [{"id": "p2"}]})
    assert canvases.load("pricing").index["pages"] == [{"id": "p1"}]


def test_a_save_stamps_updated_and_returns_the_new_version():
    canvas = canvases.open_or_create("Pricing")
    saved = canvases.save(canvas, {**canvas.index, "pages": [{"id": "p1"}]})

    assert saved.version != canvas.version
    assert saved.version == canvases.load("pricing").version
    assert saved.index["updated"] >= canvas.index["updated"]


def test_update_retries_once_on_a_conflict():
    canvases.open_or_create("Pricing")
    interrupted = []

    def kith_adds_an_artboard(index: dict) -> dict:
        if not interrupted:
            # He drags a frame between our read and our write.
            interrupted.append(True)
            canvases.update("pricing", lambda i: {**i, "notes": {"n1": {"text": "dragged"}}})
        return {**index, "boards": {**index["boards"], "Home.dc.html": {"x": 0, "y": 0}}}

    result = canvases.update("pricing", kith_adds_an_artboard)

    final = canvases.load("pricing").index
    assert final["notes"] == {"n1": {"text": "dragged"}}
    assert "Home.dc.html" in final["boards"]
    assert result.index["boards"] == final["boards"]


def test_update_gives_up_after_one_retry():
    canvases.open_or_create("Pricing")
    calls = []

    def always_interrupted(index: dict) -> dict:
        calls.append(1)
        canvases.update("pricing", lambda i: {**i, "pages": i["pages"] + [{"id": len(calls)}]})
        return index

    with pytest.raises(canvases.CanvasConflict):
        canvases.update("pricing", always_interrupted)
    assert len(calls) == 2


def test_a_write_landing_during_a_load_cannot_be_overwritten_by_it(monkeypatch):
    canvases.open_or_create("Pricing")
    real_read = canvases._read_index
    raced = []

    def read_then_he_writes(folder):
        content = real_read(folder)
        if not raced:
            raced.append(True)
            # His drag lands after we read the index and before we would have stamped it.
            canvases._write_atomically(
                folder / canvases.INDEX,
                json.dumps({**(content or {}), "notes": {"n1": {"text": "dragged"}}}),
            )
        return content

    monkeypatch.setattr(canvases, "_read_index", read_then_he_writes)
    loaded = canvases.load("pricing")

    with pytest.raises(canvases.CanvasConflict):
        canvases.save(loaded, {**loaded.index, "pages": [{"id": "p1"}]})
    assert canvases.load("pricing").index["notes"] == {"n1": {"text": "dragged"}}


def test_loading_a_canvas_that_is_not_there_says_so():
    with pytest.raises(canvases.CanvasMissing):
        canvases.load("nothing-here")
    with pytest.raises(canvases.CanvasMissing):
        canvases.load("../escape")


def test_list_is_newest_first(monkeypatch):
    clock = iter(f"2026-12-20T10:00:0{n}+00:00" for n in range(10))
    monkeypatch.setattr(canvases, "utc_now_iso", lambda: next(clock))
    canvases.open_or_create("Oldest")
    canvases.open_or_create("Middle")
    canvases.open_or_create("Newest")
    # Touching the oldest makes it the newest.
    canvases.update("oldest", lambda i: {**i, "boards": {"A.dc.html": {}, "B.dc.html": {}}})

    listed = canvases.list_all()

    assert [row["slug"] for row in listed] == ["oldest", "newest", "middle"]
    assert listed[0] == {
        "slug": "oldest",
        "title": "Oldest",
        "artboards": 2,
        "updated": listed[0]["updated"],
    }


def test_current_is_per_conversation():
    canvases.open_or_create("One")
    canvases.open_or_create("Two")

    assert canvases.current("chat-a") is None
    canvases.set_current("chat-a", "one")
    canvases.set_current("chat-b", "two")

    assert canvases.current("chat-a") == "one"
    assert canvases.current("chat-b") == "two"
    assert (canvases.ROOT() / ".current.json").is_file()
    # The bookkeeping file is not a canvas.
    assert sorted(row["slug"] for row in canvases.list_all()) == ["one", "two"]


def test_safe_path_refuses_escapes(tmp_path):
    canvas = canvases.open_or_create("Pricing")
    (canvas.folder / "Home.dc.html").write_text("<html></html>")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("no")
    os.symlink(outside, canvas.folder / "sneaky")
    os.symlink(outside / "secret.txt", canvas.folder / "secret.txt")

    assert canvases.safe_path(canvas, "Home.dc.html") == (canvas.folder / "Home.dc.html").resolve()
    assert canvases.safe_path(canvas, "../x.html") is None
    assert canvases.safe_path(canvas, "/etc/passwd") is None
    assert canvases.safe_path(canvas, "sneaky/secret.txt") is None
    assert canvases.safe_path(canvas, "secret.txt") is None
    assert canvases.safe_path(canvas, "a/../../x") is None
    assert canvases.safe_path(canvas, "bad\0name") is None
    assert canvases.safe_path(canvas, "") is None

"""Kith controls a canvas: he opens it, lays it out, fills it frame by frame, and reads it back.

The canvas used to be derived from whatever was last shown, so Kith could put screens in front of
him but not place, title, group or page anything, and nothing read his notes. The `canvas` tool is
that control. These pin what its results must say, because the result is what the model reads
next: the layout as it now is, which frames are still "drawing…", which files turned up on their
own, what broke when a frame drew, and what he wrote or tweaked since Kith last looked.

Everything goes through `tools.run_tool`, the way a turn calls it, so an error is checked as the
one sentence the model actually receives.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from kith import tools
from kith.api.routes import canvas as canvas_routes
from kith.kernel import changes, session_context
from kith.services import agents, canvas_frames, canvas_layout, canvases, showing
from kith.tools import canvas as canvas_tool


@pytest.fixture(autouse=True)
def nothing_held_over():
    showing.clear()
    canvas_tool.reset()
    canvas_frames.reports.clear()
    yield
    showing.clear()
    canvas_tool.reset()
    canvas_frames.reports.clear()


@pytest.fixture(autouse=True)
def trash(monkeypatch) -> list[Path]:
    """A delete goes through the workspace's remove, which puts the file in the Trash. Not his
    Trash, from a test: what reached it is recorded here and the file is unlinked instead."""
    from kith.infra import permissions
    from kith.infra.workspace import files

    went: list[Path] = []

    def to_trash(target: Path) -> str:
        went.append(target)
        target.unlink()
        return "the Trash"

    monkeypatch.setattr(files, "trash_path", to_trash)
    # The gate itself is tested in `test_a_gate_nobody_is_at.py`; here it would park the thread.
    monkeypatch.setattr(permissions, "mode", lambda: permissions.Mode.BYPASS)
    return went


@pytest.fixture
def published(monkeypatch) -> list[tuple]:
    said: list[tuple] = []
    real = changes.publish

    def record(kind, conversation=""):
        said.append((kind, conversation))
        real(kind, conversation)

    monkeypatch.setattr(changes, "publish", record)
    return said


def run(db: Path, action: str, **args) -> dict:
    answer = tools.run_tool("canvas", {"action": action, **args}, db)
    assert answer["ok"] is True, answer
    return answer["result"]


def refused(db: Path, action: str, **args) -> str:
    answer = tools.run_tool("canvas", {"action": action, **args}, db)
    assert answer["ok"] is False, answer
    error = answer["error"]
    assert "Traceback" not in error and "\n" not in error, error
    return error


def _bump(path: Path, text: str) -> None:
    """A rewrite the file's version must see even inside one mtime tick."""
    path.write_text(text)
    later = time.time() + 5
    os.utime(path, (later, later))


def _files(result: dict) -> list[str]:
    return [one["file"] for one in result["layout"]["artboards"]]


# ---------------------------------------------------------------------------------- open


def test_open_creates_and_shows(db):
    with session_context.working_in("c-1"):
        opened = run(db, "open", title="Sign-in flow")

    slug = opened["canvas"]["slug"]
    assert slug == "sign-in-flow"
    assert opened["canvas"]["title"] == "Sign-in flow"
    folder = Path(opened["canvas"]["folder"])
    assert folder.is_dir() and (folder / "canvas.json").is_file()
    assert opened["shown"] is True
    assert opened["layout"]["artboards"] == []
    # An empty canvas says what to do next rather than "ok".
    assert "add" in opened["next"]

    held = showing.current()
    assert held["kind"] == "canvas"
    assert held["board"] == slug
    assert held["conversation"] == "c-1"
    assert canvases.current("c-1") == slug

    # The same title, in any case, opens what is there rather than making a second one.
    with session_context.working_in("c-1"):
        again = run(db, "open", title="sign-in FLOW")
    assert again["canvas"]["slug"] == slug
    assert [one["slug"] for one in canvases.list_all()] == [slug]


def test_list_names_the_canvases_and_the_current_one(db):
    with session_context.working_in("c-2"):
        assert run(db, "list")["canvases"] == []
        run(db, "open", title="Pricing")
        listed = run(db, "list")
    assert [one["title"] for one in listed["canvases"]] == ["Pricing"]
    assert listed["current"] == "pricing"


# ---------------------------------------------------------------------------------- frame by frame


def test_add_then_write_frame_by_frame(db):
    with session_context.working_in("c-3"):
        opened = run(db, "open", title="Onboarding")
        added = run(
            db,
            "add",
            artboards=[
                {"file": "Welcome.dc.html", "title": "Welcome", "size": "desktop"},
                {"file": "Profile.dc.html", "title": "Profile", "size": "desktop"},
                {"file": "Done.dc.html", "title": "Done", "size": "desktop"},
            ],
        )
        assert added["drawing"] == ["Welcome.dc.html", "Profile.dc.html", "Done.dc.html"]
        boards = {one["file"]: one for one in added["layout"]["artboards"]}
        assert [boards[f]["x"] for f in added["drawing"]] == [0, 1520, 3040]
        assert all(one["missing"] for one in boards.values())
        # Where to write them, so the next move is obvious.
        assert opened["canvas"]["folder"] in added["next"]

        folder = Path(opened["canvas"]["folder"])
        (folder / "Welcome.dc.html").write_text("<x-dc><h1>Welcome</h1></x-dc>")
        read = run(db, "read")
    assert read["drawing"] == ["Profile.dc.html", "Done.dc.html"]
    assert len(read["drawing"]) == 2


def test_an_artboard_path_never_leaves_the_folder(db, tmp_path):
    outside = tmp_path / "elsewhere.html"
    outside.write_text("<p>not the canvas's</p>")
    with session_context.working_in("c-4"):
        opened = run(db, "open", title="Escapes")
        folder = Path(opened["canvas"]["folder"])
        error = refused(db, "add", artboards=[{"file": "../elsewhere.html", "title": "Out"}])
        assert "folder" in error
        (folder / "link.html").symlink_to(outside)
        error = refused(db, "add", artboards=[{"file": "link.html", "title": "Link"}])
        assert "folder" in error
        # An absolute path that is inside the folder is the file it names.
        inside = run(db, "add", artboards=[{"file": str(folder / "Home.dc.html"), "title": "Home"}])
    assert _files(inside) == ["Home.dc.html"]


# ---------------------------------------------------------------------------------- agents


def test_an_agent_cannot_move_his_screen(db, monkeypatch, published):
    monkeypatch.setattr(agents, "is_agent", lambda conversation: conversation == "agent-1")
    with session_context.working_in("agent-1"):
        opened = run(db, "open", title="Agent's work")
        assert opened["shown"] is False
        assert opened["why"]
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
        focused = run(db, "focus", file="A.dc.html")
    assert focused["shown"] is False
    assert showing.current() is None
    # The dot: the window hears a canvas changed, and nothing moves.
    assert ("canvas", "") in published
    assert not [one for one in published if one[0] == "showing"]


def test_an_unattended_turn_cannot_move_his_screen(db):
    with session_context.working_in("c-5"), session_context.nobody_watching():
        opened = run(db, "open", title="Overnight")
    assert opened["shown"] is False
    assert showing.current() is None


# ---------------------------------------------------------------------------------- old calls


@pytest.fixture
def screens(tmp_path: Path) -> Path:
    folder = tmp_path / "screens"
    folder.mkdir()
    (folder / "a.html").write_text("<title>Option A</title><main>A</main>")
    (folder / "b.html").write_text("<main>B</main>")
    return folder


def _no_canvas_folders() -> bool:
    root = canvases.ROOT()
    made = [p for p in root.iterdir() if not p.name.startswith(".")] if root.is_dir() else []
    return not made and canvases.list_all() == []


@pytest.mark.parametrize(
    "name,args",
    [
        ("show_canvas", {"note": "compare these"}),
        ("show_board", {"note": "compare these"}),
        ("design", {"action": "show", "note": "compare these"}),
    ],
)
def test_old_show_calls_still_work(db, screens, name, args):
    files = [str(screens / "a.html"), str(screens / "b.html")]
    with session_context.working_in("c-6"):
        answer = tools.run_tool(name, {**args, "files": files}, db)
    assert answer["ok"] is True, answer
    result = answer["result"]
    assert result["temporary"] is True
    assert result["canvas"]["slug"].startswith("adhoc-")
    assert result["canvas"]["title"] == "compare these"
    # Says it is not kept, and how to keep it.
    assert "open" in result["next"] and "title" in result["next"]
    assert "`canvas`" in result["note"]

    held = showing.current()
    assert held["kind"] == "canvas"
    assert held["board"] == result["canvas"]["slug"]
    assert [one["file"] for one in held["designs"]] == files
    assert held["designs"][0]["title"] == "Option A"
    assert held["note"] == "compare these"
    # A temporary view: no canvas folder, and the conversation's current canvas is untouched.
    assert _no_canvas_folders()
    assert canvases.current("c-6") is None


def test_a_relative_old_path_is_the_project_s(db):
    from kith.infra.workspace import paths

    base = paths.base_dir()
    (base / "screens").mkdir(parents=True, exist_ok=True)
    (base / "screens" / "x.html").write_text("<p>x</p>")
    answer = tools.run_tool("show_canvas", {"files": ["screens/x.html"]}, db)
    assert answer["ok"] is True, answer
    assert [one["file"] for one in showing.current()["designs"]] == [
        str((base / "screens" / "x.html").resolve())
    ]


def test_an_old_call_naming_a_missing_file_says_which(db, screens):
    answer = tools.run_tool("show_canvas", {"files": [str(screens / "nope.html")]}, db)
    assert answer["ok"] is False
    assert "nope.html" in answer["error"]
    assert showing.current() is None


def test_files_open_a_temporary_view_even_with_a_title(db, screens):
    """A translated old call carries a title (its note); it must never make a saved canvas."""
    with session_context.working_in("c-7"):
        result = run(db, "open", title="Looks", files=[str(screens / "a.html")])
    assert result["temporary"] is True
    assert _no_canvas_folders()


# ---------------------------------------------------------------------------------- read


def test_read_reports_frame_errors(db):
    with session_context.working_in("c-8"):
        opened = run(db, "open", title="Broken things")
        slug = opened["canvas"]["slug"]
        folder = Path(opened["canvas"]["folder"])
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
        (folder / "A.dc.html").write_text("<x-dc>{{missing.hole}}</x-dc>")

        # Nothing has drawn it yet: said once, with what to do instead.
        before = run(db, "read")
        assert before["frames"]["A.dc.html"]["rendered"] is False
        assert "check_design.py" in before["window"]
        # The whole shape, even with nothing in it: what he is looking at arrives with the view
        # context, and until then is None.
        assert before["looking_at"] is None
        assert before["stickies_since"] == [] and before["tweaked"] == []

        canvas = canvases.load(slug)
        version = canvas_frames.file_versions(canvas)["A.dc.html"]
        canvas_frames.report(
            slug, "A.dc.html", version, [{"kind": "hole", "message": "missing.hole is unknown"}], True, 900
        )
        read = run(db, "read")
        assert read["frames"]["A.dc.html"] == {
            "rendered": True,
            "errors": [{"kind": "hole", "message": "missing.hole is unknown"}],
            "overflow": True,
        }
        assert "window" not in read

        # Rewritten: the report is about the old file, so it has not drawn yet.
        _bump(folder / "A.dc.html", "<x-dc><h1>fixed</h1></x-dc>")
        stale = run(db, "read")
        assert stale["frames"]["A.dc.html"]["rendered"] is False

        fresh = canvas_frames.file_versions(canvases.load(slug))["A.dc.html"]
        canvas_frames.report(slug, "A.dc.html", fresh, [], False, 900)
        drawn = run(db, "read")
    assert drawn["frames"]["A.dc.html"] == {"rendered": True, "errors": [], "overflow": False}


def test_a_frame_that_did_not_render_is_not_rendered(db):
    # Rendered is a size: the window reports one once the file has drawn. A report for this
    # version with no height (no size within 5s of loading, or an error before the first size) is
    # not one that says the file drew.
    with session_context.working_in("c-9"):
        opened = run(db, "open", title="Silent things")
        slug = opened["canvas"]["slug"]
        folder = Path(opened["canvas"]["folder"])
        run(db, "add", artboards=[{"file": "A.html", "title": "A"}])
        (folder / "A.html").write_text("<p>a</p>")
        version = canvas_frames.file_versions(canvases.load(slug))["A.html"]
        silent = {"kind": "render", "message": "It didn't render: no size within 5s of loading."}

        canvas_frames.report(slug, "A.html", version, [silent], False, None)
        read = run(db, "read")
        assert read["frames"]["A.html"] == {"rendered": False, "errors": [silent], "overflow": False}
        # It did report: the window has it open.
        assert "window" not in read

        # An error it said before it had a size (a .dc.html's broken hole) is not a drawing either.
        hole = {"kind": "hole", "message": "missing.hole is unknown"}
        canvas_frames.report(slug, "A.html", version, [hole], False, None)
        assert run(db, "read")["frames"]["A.html"] == {"rendered": False, "errors": [hole], "overflow": False}

        # Then it drew after all.
        canvas_frames.report(slug, "A.html", version, [], False, 640)
        drawn = run(db, "read")
    assert drawn["frames"]["A.html"] == {"rendered": True, "errors": [], "overflow": False}


def test_read_reports_his_stickies_once(db):
    with session_context.working_in("c-9"):
        opened = run(db, "open", title="Critique")
        slug = opened["canvas"]["slug"]
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
        # Kith's own sticky is not his.
        run(db, "note", notes=[{"text": "why this row", "near": "A.dc.html", "kind": "sticky"}])

        # As the window's PATCH writes it: stamped as his.
        canvases.update(
            slug,
            lambda index: canvas_layout.notes(
                index, [{"text": "too dense", "near": "A.dc.html", "by": "you"}]
            ),
        )
        first = run(db, "read")
        assert [one["text"] for one in first["stickies_since"]] == ["too dense"]
        assert first["stickies_since"][0]["near"] == "A.dc.html"

        second = run(db, "read")
        assert not second.get("stickies_since")

        mine = next(i for i, n in canvases.load(slug).index["notes"].items() if n.get("by") == "you")
        canvases.update(
            slug,
            lambda index: canvas_layout.notes(index, [{"id": mine, "text": "far too dense", "by": "you"}]),
        )
        third = run(db, "read")
    assert [one["text"] for one in third["stickies_since"]] == ["far too dense"]


def test_a_sticky_kith_s_layout_moved_is_not_new(db):
    """`add` pushes the rows below a taller frame down, his stickies with them. That is Kith's
    move, not something he wrote, so the next read has nothing new."""
    with session_context.working_in("c-9b"):
        opened = run(db, "open", title="Moved")
        slug = opened["canvas"]["slug"]
        one = run(db, "note", notes=[{"text": "1 · One", "kind": "title1"}])["made"][0]
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
        two = run(db, "note", notes=[{"text": "2 · Two", "kind": "title1"}])["made"][0]
        run(db, "add", artboards=[{"file": "C.dc.html", "title": "C", "row": two}])
        canvases.update(
            slug,
            lambda index: canvas_layout.notes(
                index, [{"text": "why so wide", "near": "C.dc.html", "by": "you"}]
            ),
        )
        assert [n["text"] for n in run(db, "read")["stickies_since"]] == ["why so wide"]
        mine = next(i for i, n in canvases.load(slug).index["notes"].items() if n.get("by") == "you")
        before = canvases.load(slug).index["notes"][mine]["y"]

        run(db, "add", artboards=[{"file": "Tall.dc.html", "title": "Tall", "size": "600x2000", "row": one}])
        assert canvases.load(slug).index["notes"][mine]["y"] > before  # it did move
        after = run(db, "read")
    assert after["stickies_since"] == []


def test_read_reports_props_he_tweaked_but_not_kiths(db):
    with session_context.working_in("c-10"):
        opened = run(db, "open", title="Tweaks")
        slug = opened["canvas"]["slug"]
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}, {"file": "B.dc.html", "title": "B"}])
        run(db, "read")

        run(db, "tweak", artboards=[{"file": "A.dc.html", "props": {"dense": True}}])
        canvases.update(
            slug,
            lambda index: canvas_layout.tweak(index, [{"file": "B.dc.html", "props": {"accent": "teal"}}]),
        )
        read = run(db, "read")
        assert read["tweaked"] == [{"file": "B.dc.html", "props": {"accent": "teal"}}]
        assert not run(db, "read").get("tweaked")


# ---------------------------------------------------------------------------------- remove


def test_remove_keeps_files_unless_asked(db, trash):
    with session_context.working_in("c-11"):
        opened = run(db, "open", title="Trim")
        folder = Path(opened["canvas"]["folder"])
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}, {"file": "B.dc.html", "title": "B"}])
        (folder / "A.dc.html").write_text("<x-dc>A</x-dc>")
        (folder / "B.dc.html").write_text("<x-dc>B</x-dc>")

        kept = run(db, "remove", files="A.dc.html")
        assert _files(kept) == ["B.dc.html"]
        assert (folder / "A.dc.html").is_file()
        assert "delete" in kept["next"]
        # Taken off on purpose, so the next call does not put it straight back.
        after = run(db, "read")
        assert _files(after) == ["B.dc.html"]
        assert not after.get("adopted")
        # Nor does any other write, his or Kith's: every one keeps the list of files kept off.
        slug = opened["canvas"]["slug"]
        run(db, "arrange", artboards=[{"file": "B.dc.html", "x": 40}])
        run(db, "note", notes=[{"text": "1 · Left", "kind": "title1"}])
        run(db, "pages", op="add", name="Second")
        run(db, "tweak", artboards=[{"file": "B.dc.html", "props": {"dense": True}}])
        for op in (
            {"op": "arrange", "artboards": [{"file": "B.dc.html", "x": 80}]},
            {"op": "notes", "notes": [{"text": "his", "near": "B.dc.html"}]},
            {"op": "tweak", "artboards": [{"file": "B.dc.html", "props": {"dense": False}}]},
        ):
            canvases.update(slug, lambda index, op=op: canvas_routes._apply(index, op))
        still = run(db, "read")
        assert _files(still) == ["B.dc.html"]
        assert not still.get("adopted")

        gone = run(db, "remove", files=["B.dc.html"], delete=True)
        assert gone["deleted"] == ["B.dc.html"]
        assert not (folder / "B.dc.html").exists()
        # Through the workspace's remove (the Trash, a checkpoint, the permission gate), never
        # a bare unlink.
        assert [one.name for one in trash] == ["B.dc.html"]

        # Added again, it is on the canvas again.
        back = run(db, "add", artboards=[{"file": "A.dc.html", "title": "A again"}])
    assert _files(back) == ["A.dc.html"]


def test_remove_never_deletes_through_a_link(db, tmp_path):
    outside = tmp_path / "keep-me.html"
    outside.write_text("<p>keep</p>")
    with session_context.working_in("c-12"):
        opened = run(db, "open", title="Links")
        folder = Path(opened["canvas"]["folder"])
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
        (folder / "A.dc.html").write_text("<x-dc>A</x-dc>")
        (folder / "B.dc.html").symlink_to(folder / "A.dc.html")
        run(db, "add", artboards=[{"file": "B.dc.html", "title": "B"}])
        result = run(db, "remove", files=["B.dc.html"], delete=True)
    assert (folder / "A.dc.html").is_file()
    assert not result.get("deleted")
    assert outside.is_file()


def test_a_refused_delete_keeps_the_file_off_the_canvas(db, monkeypatch, trash):
    """The gate can say no. The file stays, said in one sentence, and is not adopted back."""
    from kith.infra import permissions

    def no(kind, target, root):
        raise permissions.Denied(permissions.Decision(False, reason=f"He said no to deleting {target.name}."))

    with session_context.working_in("c-12b"):
        opened = run(db, "open", title="Refused")
        folder = Path(opened["canvas"]["folder"])
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}, {"file": "B.dc.html", "title": "B"}])
        (folder / "A.dc.html").write_text("<x-dc>A</x-dc>")
        monkeypatch.setattr(permissions, "require_path", no)
        result = run(db, "remove", files=["A.dc.html"], delete=True)
        after = run(db, "read")
    assert (folder / "A.dc.html").is_file() and not trash
    assert not result.get("deleted")
    assert "He said no to deleting A.dc.html" in result["next"] and "\n" not in result["next"]
    assert _files(after) == ["B.dc.html"] and not after.get("adopted")


def test_an_agent_started_to_read_changes_no_canvas(db, trash):
    with session_context.working_in("c-12c"):
        opened = run(db, "open", title="Look only")
        folder = Path(opened["canvas"]["folder"])
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
        (folder / "A.dc.html").write_text("<x-dc>A</x-dc>")
        (folder / "Stray.html").write_text("<p>stray</p>")
        with session_context.reading_only():
            for action, args in (
                ("add", {"artboards": [{"file": "B.dc.html", "title": "B"}]}),
                ("remove", {"files": ["A.dc.html"], "delete": True}),
                ("note", {"notes": [{"text": "x", "near": "A.dc.html"}]}),
                ("arrange", {"artboards": [{"file": "A.dc.html", "x": 5}]}),
                ("open", {"title": "A new one"}),
            ):
                error = refused(db, action, **args)
                assert "read" in error, error
            # Looking still works, and a stray file is not written into the index on the way.
            read = run(db, "read")
            again = run(db, "open", title="Look only")
    assert (folder / "A.dc.html").is_file() and not trash
    assert _files(read) == ["A.dc.html"] and not read.get("adopted")
    assert again["canvas"]["slug"] == opened["canvas"]["slug"]
    assert "Stray.html" not in canvases.load(opened["canvas"]["slug"]).index["boards"]
    assert [row["title"] for row in canvases.list_all()] == ["Look only"]


# ---------------------------------------------------------------------------------- adopt


def test_stray_files_are_adopted_and_said(db):
    with session_context.working_in("c-13"):
        opened = run(db, "open", title="Strays")
        folder = Path(opened["canvas"]["folder"])
        (folder / "Stray.dc.html").write_text("<title>Stray screen</title><x-dc>s</x-dc>")
        read = run(db, "read")
        assert read["adopted"] == ["Stray.dc.html"]
        assert "arrange" in read["next"]
        assert [one["title"] for one in read["layout"]["artboards"]] == ["Stray screen"]
        assert not run(db, "read").get("adopted")

        # Written first and then added: the add's own title and size win, not adoption's.
        (folder / "Second.dc.html").write_text("<title>Ignored</title><x-dc>2</x-dc>")
        added = run(db, "add", artboards=[{"file": "Second.dc.html", "title": "Second", "size": "mobile"}])
    second = next(one for one in added["layout"]["artboards"] if one["file"] == "Second.dc.html")
    assert (second["title"], second["w"], second["h"]) == ("Second", 390, 844)
    assert not added.get("adopted")


# ---------------------------------------------------------------------------------- notes, rows, pages


def test_a_row_title_is_named_so_the_next_add_can_use_it(db):
    with session_context.working_in("c-14"):
        run(db, "open", title="Rows")
        made = run(db, "note", notes=[{"text": "1 · Getting in", "kind": "title1"}])
        row = made["made"][0]
        added = run(db, "add", artboards=[{"file": "A.dc.html", "title": "A", "row": row}])
        board = added["layout"]["artboards"][0]
        assert board["y"] == canvas_layout.TITLE_BAND

        # A sticky at the end of a row, named by the row.
        why = run(db, "note", notes=[{"text": "why", "kind": "sticky", "near": row, "fill": "teal"}])
    sticky = next(one for one in why["layout"]["notes"] if one["id"] == why["made"][0])
    assert sticky["x"] == board["x"] + board["w"] + canvas_layout.GAP
    assert sticky["y"] == board["y"]
    assert "kind" not in sticky
    assert sticky["by"] == "kith"


def test_stickies_about_a_middle_frame_land_on_nothing(db):
    """Beside a frame is the next frame's place: a sticky about one goes under it, and the
    second goes beside the first."""
    with session_context.working_in("c-14b"):
        run(db, "open", title="Middle")
        run(db, "add", artboards=[{"file": f"{n}.dc.html", "title": n} for n in ("A", "B", "C")])
        said = run(
            db, "note", notes=[{"text": "one", "near": "B.dc.html"}, {"text": "two", "near": "B.dc.html"}]
        )
    boards = {one["file"]: one for one in said["layout"]["artboards"]}
    first, second = (next(n for n in said["layout"]["notes"] if n["id"] == made) for made in said["made"])
    b = boards["B.dc.html"]
    assert (first["x"], first["y"]) == (b["x"], b["y"] + b["h"] + canvas_layout.STICKY_DROP)
    assert second["x"] == first["x"] + canvas_layout.STICKY_SIZE[0] + canvas_layout.STICKY_STEP
    w, h = canvas_layout.STICKY_SIZE
    for note in (first, second):
        for board in boards.values():
            assert not (
                note["x"] < board["x"] + board["w"]
                and board["x"] < note["x"] + w
                and note["y"] < board["y"] + board["h"]
                and board["y"] < note["y"] + h
            ), (note["id"], board["file"])


def test_pages(db):
    with session_context.working_in("c-15"):
        run(db, "open", title="Paged")
        made = run(db, "pages", op="add", name="Round 2")
        assert [p["name"] for p in made["layout"]["pages"]] == ["Round 2"]
        page = made["layout"]["pages"][0]["id"]
        renamed = run(db, "pages", op="rename", page=page, name="Round two")
    assert renamed["layout"]["pages"][0]["name"] == "Round two"


def test_a_project_canvas_records_its_design_system(db, tmp_path):
    """The checker runs on a file in `~/Kith/canvases/<slug>/`, which is nowhere near the project,
    so walking up from it never finds the project's system. The canvas writes down the one its
    project resolves to (`design_system.resolve`, what the canvas draws plain pages with) on
    `open` and `add`, and the checker reads it from `canvas.json`."""
    import json

    from kith import settings
    from kith.infra.db import repositories as repo

    folder = tmp_path / "pace"
    made = repo.projects.add_project(settings.AGENT_DB_PATH, "Pace", directory=str(folder))
    project = made["id"] if isinstance(made, dict) else made
    system = folder / ".kith" / "design" / "system.json"

    def recorded(slug: str):
        return json.loads((canvases.ROOT() / slug / "canvas.json").read_text()).get("system")

    with session_context.working_in("c-ds"):
        opened = run(db, "open", title="Pace screens", project=project)
        slug = opened["canvas"]["slug"]
        # Nothing to resolve yet (a fresh project, an empty workspace): nothing recorded.
        assert recorded(slug) is None

        system.parent.mkdir(parents=True)
        system.write_text(json.dumps({"name": "Pace", "colors": {"ink": "#123456"}}))
        run(db, "add", artboards=[{"file": "home.html", "title": "Home", "fill": True}])
        assert recorded(slug) == str(system)

        # Moved: the next open writes the new place down.
        moved = folder / "design-system.json"
        system.rename(moved)
        run(db, "open", title="Pace screens")
        assert recorded(slug) == str(moved)

        # A canvas with no project records none: the checker walks up as it always did.
        other = run(db, "open", title="Loose")
        assert recorded(other["canvas"]["slug"]) is None


def test_focus_says_where_his_view_goes(db):
    with session_context.working_in("c-16"):
        run(db, "open", title="Focused")
        run(db, "add", artboards=[{"file": "A.dc.html", "title": "A", "interactive": True}])
        result = run(db, "focus", file="A.dc.html", play=True)
        assert result["shown"] is True
        assert showing.current()["focus"] == {"file": "A.dc.html", "play": True}
        error = refused(db, "focus", file="Nope.dc.html")
    assert "A.dc.html" in error


# ---------------------------------------------------------------------------------- errors


def test_errors_are_sentences_he_can_act_on(db):
    with session_context.working_in("c-17"):
        nothing_open = refused(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
        assert "open" in nothing_open
        assert "title" in refused(db, "open")
        run(db, "open", title="Errors")
        assert "page" in refused(db, "add", artboards=[{"file": "A.dc.html", "title": "A", "page": "p9"}])
        assert "artboards" in refused(db, "add")
        assert "canvas" in refused(db, "read", slug="no-such-canvas")


def test_a_bad_size_says_how_to_write_one(db):
    with session_context.working_in("c-16b"):
        run(db, "open", title="Sizes")
        for size in ("10x99999", "huge", "30x30"):
            error = refused(db, "add", artboards=[{"file": "A.dc.html", "title": "A", "size": size}])
            assert '"600x800"' in error and '{"w"' not in error, error
        out_of_range = refused(db, "arrange", artboards=[{"file": "A.dc.html", "size": "99999x10"}])
        added = run(db, "add", artboards=[{"file": "A.dc.html", "title": "A", "size": "600x800"}])
    assert "40" in out_of_range and "10000" in out_of_range
    assert (added["layout"]["artboards"][0]["w"], added["layout"]["artboards"][0]["h"]) == (600, 800)


def test_open_with_a_page_it_lacks_still_opens_the_canvas(db):
    """The next call (`pages` op add, most likely) must land on this canvas, not the last one."""
    with session_context.working_in("c-16c"):
        run(db, "open", title="Before")
        error = refused(db, "open", title="Paged later", page="Flows")
        assert canvases.current("c-16c") == "paged-later"
        assert showing.current()["board"] == "paged-later"
        made = run(db, "pages", op="add", name="Flows")
    assert "Paged later" in error and "Flows" in error
    assert made["canvas"]["slug"] == "paged-later"
    assert [p["name"] for p in made["layout"]["pages"]] == ["Flows"]


def test_a_canvas_that_keeps_changing_is_one_sentence(db, monkeypatch):
    with session_context.working_in("c-18"):
        run(db, "open", title="Busy")

        def always(slug, change):
            raise canvases.CanvasConflict(slug)

        monkeypatch.setattr(canvases, "update", always)
        error = refused(db, "add", artboards=[{"file": "A.dc.html", "title": "A"}])
    assert "again" in error
    assert "CanvasConflict" not in error


def test_old_names_dispatch_as_canvas_open():
    assert tools.dispatched("show_canvas", {"files": ["a.html"]}) == "canvas.open"
    assert tools.dispatched("show_board", {"files": ["a.html"]}) == "canvas.open"
    assert tools.dispatched("canvas", {"action": "read"}) == "canvas.read"


def test_his_arrange_onto_another_frame_comes_back_as_a_sentence_and_moves_nothing(db):
    with session_context.working_in("c-pile"):
        run(db, "open", title="Pile up")
        run(db, "note", notes=[{"text": "One", "kind": "title1"}, {"text": "Two", "kind": "title1"}])
        placed = run(
            db,
            "add",
            artboards=[
                {"file": "A.dc.html", "title": "A", "size": "mobile", "row": "n1"},
                {"file": "B.dc.html", "title": "B", "size": "mobile", "row": "n2"},
            ],
        )
        a = next(one for one in placed["layout"]["artboards"] if one["file"] == "A.dc.html")

        error = refused(db, "arrange", artboards=[{"file": "B.dc.html", "x": 0, "y": a["y"] + 500}])

        assert "would cover A.dc.html" in error and "nothing was moved" in error
        after = run(db, "read")
        assert "overlaps" not in after["layout"]
        # By row instead, the server places it.
        moved = run(db, "arrange", artboards=[{"file": "B.dc.html", "row": "n1"}])
        b = next(one for one in moved["layout"]["artboards"] if one["file"] == "B.dc.html")
        assert (b["x"], b["y"]) == (a["x"] + 390 + 80, a["y"])
        # A size and a row in one call: resized, then placed at that row's end.
        back = run(db, "arrange", artboards=[{"file": "B.dc.html", "row": "n2", "size": "tablet"}])
        b = next(one for one in back["layout"]["artboards"] if one["file"] == "B.dc.html")
        two = next(note for note in back["layout"]["notes"] if note["id"] == "n2")
        assert (b["w"], b["h"], b["x"], b["y"]) == (834, 1194, 0, two["y"] + 223)
        assert "overlaps" not in back["layout"]

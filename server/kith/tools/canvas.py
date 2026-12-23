"""Kith's control of a canvas: open it, lay it out, fill it frame by frame, and read it back.

Before this the design board was derived from whatever had last been shown. Kith could put
screens in front of him and nothing else: he could not place, size, title, group or page a frame,
and nothing read the notes he left. A canvas is a titled folder (`services/canvases`), laid out by
rules Kith does not have to measure (`services/canvas_layout`), drawn live by the window
(`services/canvas_frames`). This tool is the model's hand on all three.

**What every result says** is the measured lesson of the tools that went unused: an answer of "ok"
teaches nothing, and the next move has to be obvious from the result. So each one carries:

- `canvas` — slug, title, and the folder the artboard files are written into;
- `layout` — pages, artboards with sizes, positions and titles, notes (`canvas_layout.summary`);
- `drawing` — artboards whose files are not written yet, when there are any;
- `adopted` — files that turned up in the folder without being added, when this call put them on
  the canvas (it looks at the start of every action, so a screen is never invisible).

**Two writers, one index.** He drags frames and writes stickies in the window while Kith works.
Every change goes through `canvases.update(slug, change)`, which re-reads and re-applies once on a
version conflict, so both survive; one that still conflicts is one sentence, not a traceback.

**His screen is his.** `open` and `focus` move the window only for a chat he is in. From an agent
or an unattended turn they put a dot on the canvas (a `canvas` change) and say so.

**Old show calls** (`show_canvas`, `show_board`, `design` show) arrive here as `open` with `files`:
a temporary view of pages outside any canvas, never a saved one.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import Lock

from kith.infra.db.support import utc_now_iso
from kith.kernel import changes, session_context
from kith.services import (
    agents,
    canvas_frames,
    canvas_layout,
    canvas_links,
    canvas_view,
    canvases,
    design_system,
    showing,
)
from kith.tools import actions
from kith.tools.params import BOOL, INT, LIST_STR, STR
from kith.tools.registry import tool

#: The persistent "what this conversation has already seen" record, beside `.current.json`. Kept
#: out of `canvas.json` on purpose: a read that wrote the index would bump its version, wake the
#: watcher and race his drag, for a fact that is about the conversation, not the canvas.
SEEN = ".seen.json"
#: How many conversations it remembers before the oldest is dropped.
SEEN_MOST = 200

CONFLICT = (
    "The canvas kept changing while this ran (he is probably moving things in the window), so "
    "nothing was changed: run it again."
)
#: Every change refused, in an agent started to read (`session_context.reads_only`), the way the
#: permission gate refuses its file writes. Looking (`list`, `read`, opening one that exists) is not
#: a change.
READ_ONLY = (
    "You were started to read, so no canvas is changed or made from here: put what should change "
    "in your report — the one who started you decides."
)
#: What `read` compares to say a sticky is new: what he wrote, not where it is. Kith's own layout
#: moves his stickies (a taller frame pushes the rows below it down), and that is not news.
_NOTE_SAID = ("text", "fill", "kind", "page")

_lock = Lock()
#: When this process last put each canvas in front of him, by slug. A frame report older than that
#: is from before he could have been looking at what is on it now.
_opened: dict[str, datetime] = {}


def reset() -> None:
    """Forget what was opened. For tests."""
    with _lock:
        _opened.clear()


# ---------------------------------------------------------------------------------- small parts


def _sentence(text: str) -> str:
    text = " ".join(str(text).split())
    return text if text.endswith((".", "!", "?")) else text + "."


def _strings(value) -> list[str]:
    """A list argument's strings; a bare string is a list of one."""
    items = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return [str(one).strip() for one in items if isinstance(one, str) and one.strip()]


def _objects(value) -> list:
    """A list-of-objects argument; one object alone is a list of one."""
    return [value] if isinstance(value, dict) else value if isinstance(value, list) else []


def _fingerprint(value) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _said(note: dict) -> str:
    """A sticky's fingerprint over what he wrote (`_NOTE_SAID`), not where it sits."""
    return _fingerprint({key: note.get(key) for key in _NOTE_SAID})


def _same_title(one: str, other: str) -> bool:
    """Titles as `canvases.open_or_create` matches them: trimmed, any case."""
    return one.strip().casefold() == other.strip().casefold()


def _project(path: Path, args: dict) -> int | None:
    """The project named, else the one this conversation is bound to."""
    given = args.get("project")
    if given not in (None, ""):
        try:
            return int(given)
        except (TypeError, ValueError):
            raise ValueError(f"project is a project's number, not {given!r}.") from None
    from kith.services import project_binding

    return project_binding.bound_project(path)


# ---------------------------------------------------------------------------------- which canvas


def _slug_for(args: dict) -> str:
    named = str(args.get("slug") or "").strip()
    if named:
        return named
    current = canvases.current(session_context.current())
    if current:
        return current
    raise ValueError(
        "No canvas is open in this chat yet: `open` one with a title first (`list` shows the ones there are)."
    )


def _missing(slug: str) -> str:
    return f"There is no canvas {slug!r}: `list` shows the ones there are, and `open` with a title makes one."


def _load(slug: str) -> canvases.Canvas:
    try:
        return canvases.load(slug)
    except canvases.CanvasMissing:
        raise ValueError(_missing(slug)) from None


def _outside(canvas: canvases.Canvas, file: str) -> str:
    return (
        f"{file!r} is outside this canvas's folder: an artboard is a file in {canvas.folder}, "
        "named by its path there, like 'Sign in.dc.html'."
    )


def _rel(canvas: canvases.Canvas, file):
    """An artboard path as the canvas names it: relative to its folder, and never leaving it.

    An absolute path inside the folder is the file it names (he writes files by absolute path and
    will name them that way); anything that resolves outside — `..`, another folder, a link that
    points out — is refused here, by `canvases.safe_path`, the one place that decides.
    """
    if not isinstance(file, str) or not file.strip():
        return file  # the layout says what an artboard file has to be
    text = file.strip()
    given = Path(text).expanduser()
    if given.is_absolute():
        tries = (
            (given, canvas.folder),
            (given, canvas.folder.resolve()),
            (given.parent.resolve() / given.name, canvas.folder.resolve()),
        )
        for one, base in tries:
            try:
                text = one.relative_to(base).as_posix()
                break
            except ValueError:
                continue
        else:
            raise ValueError(_outside(canvas, file))
    if canvases.safe_path(canvas, text) is None:
        raise ValueError(_outside(canvas, file))
    return Path(text).as_posix()


def _first_page(index: dict) -> str | None:
    pages = index.get("pages") or []
    return pages[0]["id"] if pages else None


def _page_id(canvas: canvases.Canvas, page) -> str:
    """A page named by its id or its name, as its id; a sentence when there is none."""
    pages = canvas.index.get("pages") or []
    wanted = str(page).strip()
    for one in pages:
        if one.get("id") == wanted:
            return wanted
    for one in pages:
        if str(one.get("name", "")).strip().casefold() == wanted.casefold():
            return str(one["id"])
    have = (
        ", ".join(f"{p['id']} ({p.get('name')})" for p in pages) or "none yet — `pages` with op add makes one"
    )
    raise ValueError(f"There is no page {wanted!r} on this canvas; its pages are {have}.")


# ---------------------------------------------------------------------------------- writing


def _write(
    canvas: canvases.Canvas, apply: Callable[[dict], dict], skip=()
) -> tuple[canvases.Canvas, list[str]]:
    """Change the index, adopting stray files in the same write.

    `canvases.update` may run the change twice (re-read after a conflict), so `apply` is a pure
    function of the index it is given, and what adoption found is taken from the run that saved.
    `skip` is the files an `add` is about to place itself, with its own title and size.
    """
    if session_context.reads_only():
        raise ValueError(READ_ONLY)
    held: dict = {}

    def change(index: dict) -> dict:
        index, held["adopted"] = canvas_layout.adopt_unlisted(index, canvas.folder, skip)
        return apply(index)

    try:
        saved = canvases.update(canvas.slug, change)
    except canvas_layout.LayoutError as refused:
        raise ValueError(_sentence(str(refused))) from None
    except canvases.CanvasConflict:
        raise ValueError(CONFLICT) from None
    except canvases.CanvasMissing:
        raise ValueError(_missing(canvas.slug)) from None
    changes.publish("canvas", "")
    return saved, list(held.get("adopted") or [])


def _system_of(index: dict) -> str | None:
    """The design-system file the canvas's project resolves to, or None (no project, no system).

    What the canvas draws its plain pages with (`canvas_frames.document`). Written into
    `canvas.json` as `system` because the checker runs on a file in the canvas folder, which is
    nowhere near the project: walking up from it would never find the project's system.
    """
    project = index.get("project")
    if not isinstance(project, int) or isinstance(project, bool):
        return None
    found = design_system.resolve(project).path
    return str(found) if found else None


def _recorded(index: dict, system: str | None) -> dict:
    """`index` with `system` as given; the same dict when it already says so."""
    if index.get("system") == system:
        return index
    if system:
        return {**index, "system": system}
    return {key: value for key, value in index.items() if key != "system"}


def _settled(canvas: canvases.Canvas) -> tuple[canvases.Canvas, list[str]]:
    """The canvas with stray files adopted; written only when there were some, and never by an
    agent started to read (it looks at the canvas as it is)."""
    if session_context.reads_only():
        return canvas, []
    _, stray = canvas_layout.adopt_unlisted(canvas.index, canvas.folder)
    if not stray:
        return canvas, []
    return _write(canvas, lambda index: index)


# ---------------------------------------------------------------------------------- results


def _about(canvas: canvases.Canvas) -> dict:
    return {
        "slug": canvas.slug,
        "title": str(canvas.index.get("title") or canvas.slug),
        "folder": str(canvas.folder),
    }


def _adopted_said(adopted: list[str]) -> str:
    return (
        f"Found in the folder and not on the canvas, so placed at the end of the current page: "
        f"{', '.join(adopted)}. `arrange` them if they belong elsewhere, or `remove` them."
    )


#: Result keys that are part of an action's shape even when there is nothing in them.
_SAID_WHEN_NONE = frozenset({"looking_at"})


def _result(canvas: canvases.Canvas, adopted=(), then: str = "", **said) -> dict:
    """The shape every action answers with: the short facts first, the layout last."""
    layout = canvas_layout.summary(canvas.index, canvas.folder)
    out: dict = {"canvas": _about(canvas)}
    out.update({key: value for key, value in said.items() if value is not None or key in _SAID_WHEN_NONE})
    drawing = [one["file"] for one in layout["artboards"] if one["missing"]]
    if drawing:
        out["drawing"] = drawing
    if adopted:
        out["adopted"] = list(adopted)
    covers = (
        "Some frames or notes cover each other (layout.overlaps): `arrange` them apart — row: a "
        "title's id puts a frame at that row's end."
        if layout.get("overlaps")
        else ""
    )
    guidance = " ".join(filter(None, (_adopted_said(list(adopted)) if adopted else "", then, covers)))
    if guidance:
        out["next"] = guidance
    out["layout"] = layout
    return out


# ---------------------------------------------------------------------------------- his screen


def _not_his_screen() -> str:
    """Why this call may not move his screen, or "" when it may."""
    if session_context.unattended():
        return "Nobody is watching this turn, so his screen was left alone; the canvas shows it changed for when he looks."
    conversation = session_context.current()
    try:
        agent = bool(conversation) and agents.is_agent(conversation)
    except Exception:  # an unreadable store is not a reason to refuse a chat its canvas
        agent = False
    if agent:
        return (
            "You are an agent, so his screen was left alone; the canvas shows it changed for when he looks."
        )
    return ""


def _put_in_front(board: str, designs: list[dict], project, title: str, focus: dict | None = None) -> dict:
    why = _not_his_screen()
    # The dot either way: anything showing a list of canvases, or this one, refetches.
    changes.publish("canvas", "")
    if why:
        return {"shown": False, "why": why}
    showing.show("canvas", board, designs, project if isinstance(project, int) else None, title, focus=focus)
    return {"shown": True}


# ---------------------------------------------------------------------------------- what he did


def _seen_path() -> Path:
    return canvases.ROOT() / SEEN


def _seen_all() -> dict:
    try:
        data = json.loads(_seen_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _seen(conversation: str, slug: str) -> dict:
    mine = _seen_all().get(conversation or "")
    entry = mine.get(slug) if isinstance(mine, dict) else None
    return entry if isinstance(entry, dict) else {}


def _remember(conversation: str, slug: str, change: Callable[[dict], dict]) -> None:
    """Update what this conversation has seen of a canvas. Most recent conversation last."""
    with _lock:
        data = _seen_all()
        key = conversation or ""
        mine = data.pop(key, None)
        mine = mine if isinstance(mine, dict) else {}
        entry = mine.get(slug)
        mine[slug] = change(entry if isinstance(entry, dict) else {})
        data[key] = mine
        while len(data) > SEEN_MOST:
            data.pop(next(iter(data)))
        _seen_path().parent.mkdir(parents=True, exist_ok=True)
        # The store's own atomic write: a reader sees all of the file or none of it.
        canvases._write_atomically(_seen_path(), json.dumps(data, ensure_ascii=False))


def _props_of(index: dict) -> dict[str, str]:
    """Each board's saved props, fingerprinted; "" for none."""
    return {
        file: _fingerprint(board["props"]) if board.get("props") else ""
        for file, board in (index.get("boards") or {}).items()
    }


def _his_notes(index: dict) -> dict[str, dict]:
    return {
        i: n for i, n in (index.get("notes") or {}).items() if isinstance(n, dict) and n.get("by") == "you"
    }


def _nearest(index: dict, note: dict) -> str | None:
    """The artboard on the note's page nearest its corner: what he was writing about."""
    first = _first_page(index)
    page = note.get("page") or first
    x, y = note.get("x", 0), note.get("y", 0)
    best, distance = None, math.inf
    for file, board in (index.get("boards") or {}).items():
        if (board.get("page") or first) != page:
            continue
        dx = max(board["x"] - x, 0, x - (board["x"] + board["w"]))
        dy = max(board["y"] - y, 0, y - (board["y"] + board["h"]))
        if math.hypot(dx, dy) < distance:
            best, distance = file, math.hypot(dx, dy)
    return best


def _looking_at(conversation: str):
    """What he is looking at on the canvas, from the view his last message carried; None before
    he has sent one with the Canvas tab in front."""
    return canvas_view.latest(conversation)


# ---------------------------------------------------------------------------------- actions


def _list(path: Path, args: dict):
    rows = canvases.list_all()
    out: dict = {"canvases": rows, "current": canvases.current(session_context.current())}
    if not rows:
        out["next"] = "No canvases yet: `open` one with a title to make it."
    return out


def _open(path: Path, args: dict):
    files = _strings(args.get("files"))
    if files:
        return _open_files(path, args, files)
    slug = str(args.get("slug") or "").strip()
    title = str(args.get("title") or "").strip()
    if not slug and not title:
        raise ValueError(
            "open needs a title: a canvas with that title opens, and a new title makes one "
            "(or files, for a temporary look at pages outside any canvas)."
        )
    project = _project(path, args)
    if slug:
        canvas = _load(slug)
    else:
        if session_context.reads_only() and not any(
            _same_title(row["title"], title) for row in canvases.list_all()
        ):
            raise ValueError(READ_ONLY)
        try:
            canvas = canvases.open_or_create(title, project)
        except OSError as failed:
            raise ValueError(
                f"The canvas could not be made in {canvases.ROOT()}: {failed.strerror or failed}."
            ) from None
    canvas, adopted = _settled(canvas)
    if args.get("project") not in (None, "") and canvas.index.get("project") != project:
        canvas, _ = _write(canvas, lambda index: {**index, "project": project})
    system = _system_of(canvas.index)
    if canvas.index.get("system") != system and not session_context.reads_only():
        canvas, _ = _write(canvas, lambda index: _recorded(index, system))
    # The page is looked up after the canvas is this chat's and in front of him: a page it lacks
    # must not leave the next call (`pages` op add, most likely) on the canvas before it.
    focus, no_page = None, ""
    if args.get("page") not in (None, ""):
        try:
            focus = {"page": _page_id(canvas, args["page"])}
        except ValueError as missing:
            no_page = str(missing)

    canvases.set_current(session_context.current(), canvas.slug)
    shown = _put_in_front(canvas.slug, [], canvas.index.get("project"), "", focus)
    if shown["shown"]:
        with _lock:
            _opened[canvas.slug] = datetime.fromisoformat(utc_now_iso())
    if no_page:
        named = str(canvas.index.get("title") or canvas.slug)
        raise ValueError(
            f"The canvas {named!r} ({canvas.slug}) is open now, but {no_page[:1].lower()}{no_page[1:]}"
        )

    if not canvas.index.get("boards"):
        then = (
            "It is empty. Lay out the plan first: `note` a title1 per row and `add` every artboard, "
            f"so he sees it as empty frames; then write each file into {canvas.folder}, one at a time."
        )
    else:
        then = f"Its files are in {canvas.folder}. `read` says what he wrote, tweaked or broke since you last looked."
    return _result(canvas, adopted, then=then, **shown)


def _open_files(path: Path, args: dict, files: list[str]):
    """A temporary view of pages outside any canvas: shown where they are, saved nowhere."""
    from kith.infra.workspace import paths

    project = _project(path, args)
    listed = [Path(paths.resolve(one)) for one in files]
    try:
        # He names these now, so one that is not there is a mistake to say, not a screen deleted
        # since an old turn showed it (which the window's own ticket keeps as a placeholder).
        gone = next((one.resolve() for one in listed if not one.resolve().exists()), None)
        if gone is not None:
            raise ValueError(f"{gone} is not a file that exists")
        ticket = canvas_frames.adhoc(listed, project)
    except ValueError as refused:
        raise ValueError(_sentence(str(refused))) from None
    where = canvas_frames.scope(ticket)
    if where is None or where.parent is None:  # pragma: no cover - just written; only a vanished record
        raise ValueError("That view could not be made: try again.")
    title = str(args.get("title") or "").strip()
    index = canvas_frames.adhoc_index(where, title)
    board = ticket.split(".", 1)[0]
    designs = [
        {"file": str(where.parent / file), "title": index["boards"][file]["title"]} for file in index["order"]
    ]
    shown = _put_in_front(board, designs, project, title)
    return {
        "canvas": {"slug": board, "title": index["title"], "folder": str(where.parent)},
        "temporary": True,
        **shown,
        # What the chat's strip and row read, as they read an old show call's result.
        "board": board,
        "designs": designs,
        "project_id": project,
        "next": (
            "This is a temporary view of these files: nothing is saved, and it cannot be laid out "
            "or noted. To keep these screens and lay them out, `open` a canvas with a title and "
            "write them into its folder."
        ),
        "layout": canvas_layout.summary(index, where.parent),
    }


def _entries(canvas: canvases.Canvas, value) -> list:
    """`artboards` with each file named as the canvas names it."""
    out = []
    for entry in _objects(value):
        if isinstance(entry, dict) and "file" in entry:
            entry = {**entry, "file": _rel(canvas, entry["file"])}
        out.append(entry)
    return out


def _add(path: Path, args: dict):
    canvas = _load(_slug_for(args))
    entries = _entries(canvas, args.get("artboards"))
    named = [
        entry["file"] for entry in entries if isinstance(entry, dict) and isinstance(entry.get("file"), str)
    ]
    system = _system_of(canvas.index)
    saved, adopted = _write(
        canvas,
        lambda index: _recorded(canvas_layout.add(index, entries, canvas.folder)[0], system),
        skip=named,
    )
    waiting = [file for file in named if not (saved.folder / file).is_file()]
    if waiting:
        waits = "1 frame shows" if len(waiting) == 1 else f"{len(waiting)} frames show"
        until = "its file exists: write it" if len(waiting) == 1 else "their files exist: write each"
        then = (
            f'{waits} "drawing…" until {until} into {saved.folder}, one at a time. Each draws '
            "within a second of being written, and `read` says whether it broke."
        )
    else:
        then = "On the canvas. `read` says whether they drew."
    return _result(saved, adopted, then=then)


def _arrange(path: Path, args: dict):
    canvas = _load(_slug_for(args))
    entries = []
    for entry in _entries(canvas, args.get("artboards")):
        # A size by name, as `add` takes it, is a w and h here.
        if (
            isinstance(entry, dict)
            and entry.get("size") is not None
            and "w" not in entry
            and "h" not in entry
        ):
            try:
                width, height = canvas_layout.size_of(entry["size"], None)
            except canvas_layout.LayoutError as refused:
                raise ValueError(_sentence(str(refused))) from None
            entry = {**entry, "w": width, "h": height}
        entries.append(entry)
    saved, adopted = _write(
        canvas, lambda index: canvas_layout.arrange(index, entries, make_room=True, refuse_landing=True)
    )
    moved = [entry["file"] for entry in entries if isinstance(entry, dict) and "file" in entry]
    return _result(saved, adopted, arranged=moved)


def _remove(path: Path, args: dict):
    canvas = _load(_slug_for(args))
    files = [_rel(canvas, one) for one in _strings(args.get("files"))]
    if not files:
        raise ValueError("remove needs files: the artboard files to take off the canvas.")
    delete = args.get("delete") is True

    def apply(index: dict) -> dict:
        new = canvas_layout.remove(index, files)
        # Kept off until the file is gone: one that stays (kept, or a delete refused) would
        # otherwise be adopted straight back by the next call.
        kept = list(new.get(canvas_layout.KEPT_OFF) or [])
        new[canvas_layout.KEPT_OFF] = kept + [file for file in files if file not in kept]
        return new

    saved, adopted = _write(canvas, apply)
    deleted, gone, refused = _delete(saved, files) if delete else ([], [], [])
    if gone:
        saved = _no_longer_kept(saved, gone)
    if not delete:
        then = f"Taken off the canvas; the files are still in {saved.folder} and stay off it. Pass delete: true to delete them."
    elif refused:
        then = f"Taken off the canvas, but not deleted: {'; '.join(refused)}."
    elif deleted:
        then = f"In the Trash now: {', '.join(deleted)}."
    else:
        then = ""
    return _result(saved, adopted, removed=files, deleted=deleted or None, then=then)


def _delete(canvas: canvases.Canvas, files: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Delete artboard files the way every delete of his is: `workspace.remove`, which is the
    Trash, a checkpoint first, and the permission gate (an agent started to read is refused there
    too). Returns what was deleted, what is gone (deleted, or never written), and why each other
    one was not, as `file: reason`.
    """
    from kith.infra import permissions
    from kith.infra import workspace as sandbox

    deleted: list[str] = []
    gone: list[str] = []
    refused: list[str] = []
    for rel in files:
        link = canvas.folder / rel
        target = canvases.safe_path(canvas, rel)
        if target is not None and not link.exists() and not link.is_symlink():
            gone.append(rel)  # never written: nothing to delete
            continue
        # Only a plain file inside the folder. Never through a link: removing what a link
        # resolves to would delete a different file than the one named.
        if target is None or not target.is_absolute() or link.is_symlink() or not target.is_file():
            refused.append(f"{rel}: a link, or not a plain file in the folder")
            continue
        try:
            sandbox.remove(str(target))
        except (permissions.Denied, sandbox.WorkspaceError, OSError) as failed:
            refused.append(f"{rel}: {_sentence(str(failed)).rstrip('.')}")
            continue
        deleted.append(rel)
        gone.append(rel)
    return deleted, gone, refused


def _no_longer_kept(canvas: canvases.Canvas, files: list[str]) -> canvases.Canvas:
    """Files that are gone stop being kept off, so a new file by that name is adopted again.
    Best effort: a name left kept off only stops a same-named file turning up by itself."""

    def change(index: dict) -> dict:
        kept = [file for file in index.get(canvas_layout.KEPT_OFF) or [] if file not in files]
        new = {key: value for key, value in index.items() if key != canvas_layout.KEPT_OFF}
        return {**new, canvas_layout.KEPT_OFF: kept} if kept else new

    try:
        return canvases.update(canvas.slug, change)
    except (canvases.CanvasConflict, canvases.CanvasMissing):
        return canvas


def _pages(path: Path, args: dict):
    canvas = _load(_slug_for(args))
    op = str(args.get("op") or "").strip()
    name = args.get("name")
    if op == "add":
        # The page's name; given only as `page`, that is its name too.
        spec = {"name": name if name not in (None, "") else args.get("page")}
        if name not in (None, "") and args.get("page") not in (None, ""):
            spec["id"] = str(args["page"])
    else:
        given = args.get("page")
        spec = {"id": _page_id(canvas, given) if given not in (None, "") else None, "name": name}
    held: dict = {}

    def apply(index: dict) -> dict:
        before = {p["id"] for p in index.get("pages") or []}
        new = canvas_layout.pages(index, op, spec)
        held["made"] = [p for p in new["pages"] if p["id"] not in before]
        return new

    saved, adopted = _write(canvas, apply)
    made = held.get("made") or []
    then = (
        f'New page {made[-1]["id"]}: `add` artboards with page: "{made[-1]["id"]}" to put them on it.'
        if made
        else ""
    )
    if len(made) == 2:
        then = (
            f'What was already here is page {made[0]["id"]} "{made[0]["name"]}" (rename it with '
            f"op: rename). {then}"
        )
    return _result(saved, adopted, then=then)


def _note(path: Path, args: dict):
    canvas = _load(_slug_for(args))
    entries = []
    for entry in _objects(args.get("notes")):
        if isinstance(entry, dict):
            entry = dict(entry)
            if entry.get("kind") in ("sticky", ""):
                entry.pop("kind")  # a note with no kind is a sticky
            if isinstance(entry.get("near"), str):
                near = entry["near"]
                entry["near"] = near if near in (canvas.index.get("notes") or {}) else _rel(canvas, near)
            # Kith's, whatever the entry says: `read` reports only the notes he wrote himself.
            entry["by"] = "kith"
        entries.append(entry)
    held: dict = {}

    def apply(index: dict) -> dict:
        before = set(index.get("notes") or {})
        new = canvas_layout.notes(index, entries)
        held["made"] = [note for note in new["notes"] if note not in before]
        return new

    saved, adopted = _write(canvas, apply)
    made = list(held.get("made") or [])
    rows = [note for note in made if saved.index["notes"][note].get("kind") == "title1"]
    then = (
        f'Row {rows[-1]} is open: the next `add` without a row goes under it (or name it: row: "{rows[-1]}").'
        if rows
        else ""
    )
    return _result(saved, adopted, made=made, then=then)


def _tweak(path: Path, args: dict):
    canvas = _load(_slug_for(args))
    entries = _entries(canvas, args.get("artboards"))
    saved, adopted = _write(canvas, lambda index: canvas_layout.tweak(index, entries))
    files = [entry["file"] for entry in entries if isinstance(entry, dict) and "file" in entry]
    # Kith's own values are not his: the next `read` must not report them as tweaked.
    now = _props_of(saved.index)
    _remember(
        session_context.current(),
        saved.slug,
        lambda seen: {
            **seen,
            "props": {**(seen.get("props") or {}), **{file: now.get(file, "") for file in files}},
        },
    )
    props = {file: saved.index["boards"][file].get("props", {}) for file in files}
    return _result(saved, adopted, props=props)


def _focus(path: Path, args: dict):
    canvas, adopted = _settled(_load(_slug_for(args)))
    boards = canvas.index.get("boards") or {}
    if args.get("file") not in (None, ""):
        file = _rel(canvas, str(args["file"]))
        if file not in boards:
            have = ", ".join(canvas.index.get("order") or []) or "none yet"
            raise ValueError(f"{file} is not on this canvas; its artboards are {have}.")
        focus: dict = {"file": file}
        if args.get("play") is True:
            focus["play"] = True
    elif args.get("page") not in (None, ""):
        focus = {"page": _page_id(canvas, args["page"])}
    else:
        raise ValueError(
            "focus needs a file (the artboard to fit his view to; play: true plays it) or a page."
        )
    canvases.set_current(session_context.current(), canvas.slug)
    shown = _put_in_front(canvas.slug, [], canvas.index.get("project"), "", focus)
    return _result(canvas, adopted, focused=focus, **shown)


def _read(path: Path, args: dict):
    canvas, adopted = _settled(_load(_slug_for(args)))
    conversation = session_context.current()
    index = canvas.index
    boards = index.get("boards") or {}
    order = [file for file in index.get("order") or [] if file in boards]

    # Each frame as the window last drew it: a report about an older version of the file is
    # about something that is not there any more.
    versions = canvas_frames.file_versions(canvas)
    reports = canvas_frames.reports_for(canvas.slug)
    frames = {}
    for file in order:
        held = reports.get(file)
        current = bool(held and versions.get(file) and held.get("file_version") == versions[file])
        frames[file] = {
            # Drawn is a size. A report for this version with none is "it didn't render" (no size
            # within 5s of loading) or an error said before the first size.
            "rendered": bool(current and held and held.get("height") is not None),
            "errors": list(held.get("errors") or []) if current and held else [],
            "overflow": bool(held.get("overflow")) if current and held else False,
        }
    with _lock:
        opened = _opened.get(canvas.slug)
    window = None
    if not any(_after(held, opened) for held in reports.values()) and any(file in versions for file in order):
        window = (
            "No frame has reported since this canvas was opened, so it may not be open in his "
            "window and nothing here says whether the files draw: render one with the "
            "designing-a-screen skill's check_design.py to see it."
        )

    # What he did since this conversation last read it.
    seen = _seen(conversation, canvas.slug)
    seen_notes = seen.get("notes") or {}
    seen_props = seen.get("props") or {}
    his = _his_notes(index)
    stickies = []
    for note_id, note in his.items():
        if seen_notes.get(note_id) == _said(note):
            continue
        one = {"id": note_id, "text": note.get("text", ""), "near": _nearest(index, note)}
        for key in ("kind", "fill", "page"):
            if note.get(key):
                one[key] = note[key]
        stickies.append(one)
    props = _props_of(index)
    tweaked = [
        {"file": file, "props": boards[file].get("props") or {}}
        for file in order
        if props.get(file, "") != seen_props.get(file, "")
    ]
    _remember(
        conversation,
        canvas.slug,
        lambda _seen_before: {"notes": {i: _said(n) for i, n in his.items()}, "props": props},
    )

    return _result(
        canvas,
        adopted,
        frames=frames,
        # What is wrong with how the screens link, only when something is.
        flow=canvas_links.flow(canvas) or None,
        window=window,
        looking_at=_looking_at(conversation),
        stickies_since=stickies,
        tweaked=tweaked,
    )


def _after(held: dict, opened: datetime | None) -> bool:
    """Whether a frame report came in after the canvas was last put in front of him."""
    if opened is None:
        return True
    try:
        return datetime.fromisoformat(str(held.get("at"))) >= opened
    except (TypeError, ValueError):
        return True


# ---------------------------------------------------------------------------------- the tool

_ACTIONS = {
    "list": (_list, ()),
    "open": (_open, ()),
    "add": (_add, ("artboards",)),
    "arrange": (_arrange, ("artboards",)),
    "remove": (_remove, ("files",)),
    "pages": (_pages, ("op",)),
    "note": (_note, ("notes",)),
    "tweak": (_tweak, ("artboards",)),
    "focus": (_focus, ()),
    "read": (_read, ()),
}
actions.MERGED.add("canvas")

_ARTBOARD = {
    "type": "object",
    "properties": {
        "file": {
            **STR,
            "description": 'Its file in the canvas folder, e.g. "Sign in.dc.html" (a .dc.html component, or plain .html).',
        },
        "title": {**STR, "description": "The name over the frame."},
        "size": {
            **STR,
            "description": 'add: desktop 1440x900, laptop 1280x800, tablet 834x1194, mobile 390x844, email 720x900, or "600x800". Default: what the file declares.',
        },
        "row": {
            **STR,
            "description": "add, arrange: a row title's note id; the frame goes at the end of that row. Default: the page's last row.",
        },
        "page": {**STR, "description": "A page id. Default: the first page."},
        "interactive": {**BOOL, "description": "Its links play as a prototype."},
        "fill": {**BOOL, "description": "A page that grows to its content's height, not a fixed frame."},
        "x": {**INT, "description": "arrange: px; a spot on anything is refused. add places frames itself."},
        "y": INT,
        "w": INT,
        "h": INT,
        "props": {"type": "object", "description": "tweak: saved tweak values, {name: value}."},
    },
    "required": ["file"],
}

_NOTE = {
    "type": "object",
    "properties": {
        "id": {**STR, "description": "To change a note that exists."},
        "text": STR,
        "kind": {
            "type": "string",
            "enum": ["title1", "sticky"],
            "description": "title1: a row's title, which opens a new row below the last. sticky (the default): a card.",
        },
        "near": {
            **STR,
            "description": "An artboard's file (the sticky goes under it), or a row title's id (at the row's end).",
        },
        "fill": {"type": "string", "enum": list(canvas_layout.FILLS)},
        "page": STR,
    },
}


@tool(
    "canvas",
    (
        "Design canvases: titled boards of live screens beside the chat, where he plays them, "
        "tweaks them, picks an element and leaves stickies. `list` them; `open` one by title "
        "(made if new; this chat's canvas from then on) — also how you show him one again; `add` "
        "artboards; `note` row titles and stickies; `arrange`; `remove`; `pages`; `tweak` saved "
        "props; `focus` his view on one artboard; `read` what he wrote, tweaked, and what broke.\n\n"
        "Frame by frame: 1. `open` with a real title. 2. `note` a title1 per row and `add` every "
        "planned artboard, so he sees the plan as empty frames. 3. Write the shared stylesheet "
        "into the canvas folder first. 4. Write the artboards one at a time with `write_file`, "
        "into the folder every result names — one artboard per file, each linking the "
        "stylesheet; each draws within a second, and `read` says if it broke. 5. End each row "
        'with a sticky saying why. A whole rework goes on a new page ("Round 2"); a small fix '
        "edits the file in place. Directions are one row, titled A/B/C/D. The designing-a-screen "
        "skill has the .dc.html format."
    ),
    {
        "action": actions.action(_ACTIONS, "What to do."),
        "title": {
            **STR,
            "description": "open: the canvas's title. An existing one opens (in any case); a new one is made.",
        },
        "slug": {
            **STR,
            "description": "Act on another canvas than this chat's, by its slug from `list`.",
        },
        "project": {
            **INT,
            "description": "open: the project whose design system its frames get. Default: this conversation's.",
        },
        "files": {
            **LIST_STR,
            "description": (
                "open: absolute paths of .html pages outside any canvas, for a temporary view: "
                "nothing is saved or laid out. To keep and lay out screens, `open` a canvas with "
                "a title and write them there. remove: the artboard files to take off."
            ),
        },
        "delete": {
            **BOOL,
            "description": "remove: put the files in the Trash too. Without it they stay in the folder, off the canvas.",
        },
        "artboards": {
            "type": "array",
            "items": _ARTBOARD,
            "description": "add / arrange / tweak: one entry per artboard.",
        },
        "notes": {"type": "array", "items": _NOTE, "description": "note: the notes to add or change."},
        "op": {
            "type": "string",
            "enum": ["add", "rename", "remove"],
            "description": "pages: what to do to a page. Only an empty page can be removed.",
        },
        "name": {**STR, "description": "pages: the page's name, to add or rename it."},
        "page": {
            **STR,
            "description": "open / focus: the page to show, by id or name. pages: the page to rename or remove.",
        },
        "file": {**STR, "description": "focus: the artboard to fit his view to."},
        "play": {**BOOL, "description": "focus: play that artboard, its links live."},
    },
    required=("action",),
)
def canvas(path: Path, args: dict):
    return actions.dispatch("canvas", path, args, _ACTIONS)

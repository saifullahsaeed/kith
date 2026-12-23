"""Where things go on a canvas: the layout rules, as functions on the index.

Kith names what belongs on a canvas (`add` these three screens, `remove` that one); where they
sit is not his to measure. Left to count pixels he overlapped frames, hid titles under rows and
guessed sizes, so placement is the server's: 80px between frames in a row, a row starts 500px
below the tallest frame above it, a title note sits 223px over its row, and nothing overlaps.

Every operation is a pure function: it takes the index dict (the shape `canvases.py` stores),
returns a new one, and never touches the input — so a refused change leaves the canvas as it
was, and `canvases.update(slug, change)` can re-run one on a re-read index when two writers
collide. A mistake raises `LayoutError` with a sentence he can act on ("no page 'p9' — pages are
p1, p2"), because the message is what the model reads next.

The size presets are copied from `skills/designing-a-screen/scripts/check_design.py`, which is a
standalone script and cannot be imported from here; if one moves, move both.
"""

from __future__ import annotations

import copy
import html
import json
import re
from pathlib import Path

#: Frame sizes by name, in px. Tablet is 834x1194 (the iPad Pro portrait a canvas draws), which
#: is deliberately not check_design's 834x1112: that is a checker's viewport, this is a frame.
PRESETS: dict[str, tuple[int, int]] = {
    "desktop": (1440, 900),
    "laptop": (1280, 800),
    "tablet": (834, 1194),
    "mobile": (390, 844),
    "email": (720, 900),
}

#: What a file with no declared size gets: a component is a screen, a plain page is a document.
DEFAULT_COMPONENT = (1440, 900)
DEFAULT_PLAIN = (1200, 900)

GAP = 80
ROW_GAP = 500
TITLE_BAND = 223
SIZE_MIN, SIZE_MAX = 40, 10000

FILLS = ("gray", "red", "orange", "green", "teal", "blue", "purple", "pink")
#: An index key of Kith's: files taken off the canvas whose files were kept. A top-level `.html`
#: in the folder that is not on the canvas is otherwise adopted on the next call, which would
#: put a removed artboard straight back. Cleared for a file when it is added again.
KEPT_OFF = "kept_off"
NOTE_KINDS = ("title1",)
#: How much room a note takes when it declares no size: the footprint a frame must clear.
STICKY_SIZE = (240, 200)
#: A sticky's text, as the window sets it (text-xl, leading-snug): px per character on average,
#: and px per line. Rounded so the estimate runs a little tall rather than short.
STICKY_CHAR = 10.5
STICKY_LINE = 27.5
TITLE_SIZE = (600, 120)
#: A sticky about a frame sits this far under it; more about the same frame sit side by side,
#: this far apart. Never beside the frame: 80px right of it is the next frame's place.
STICKY_DROP = 40
STICKY_STEP = 24
_NOTE_KEYS = ("text", "kind", "x", "y", "w", "maxW", "fill", "page", "by")


class LayoutError(ValueError):
    """A layout request that cannot be honoured, worded for the model that made it."""


# ---------------------------------------------------------------------------------- sizes


def _number(value, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise LayoutError(f"{what} must be a whole number, not {value!r}.")
    return int(value)


#: The size form every error names: the tool's schema takes `size` as a string (a union type
#: trips some providers), so `{w, h}`, still accepted, is not what a refusal teaches.
_SIZE_LIKE = 'a size like "600x800"'


def _dimensions(w, h, what: str) -> tuple[int, int]:
    try:
        width, height = _number(w, what), _number(h, what)
    except LayoutError:
        raise LayoutError(f"{what} needs a whole-number width and height: {_SIZE_LIKE}.") from None
    if not (SIZE_MIN <= width <= SIZE_MAX and SIZE_MIN <= height <= SIZE_MAX):
        raise LayoutError(
            f"{what} must be between {SIZE_MIN} and {SIZE_MAX}px each way ({width}x{height} is not): "
            f"{_SIZE_LIKE}."
        )
    return width, height


def _named_size(text: str) -> tuple[int, int] | None:
    """A preset name or `WIDTHxHEIGHT`, the two ways a string can declare a size.

    None when it is neither; a `WIDTHxHEIGHT` out of range is refused like any other size.
    """
    declared = text.strip().lower()
    if declared in PRESETS:
        return PRESETS[declared]
    exact = re.fullmatch(r"(\d{2,5})\s*[x\u00d7]\s*(\d{2,5})", declared)
    if exact:
        return _dimensions(int(exact.group(1)), int(exact.group(2)), "size")
    return None


def _declared(text: str) -> tuple[int, int] | None:
    """A size a file declares: one it cannot have is no size, and the default applies."""
    try:
        return _named_size(text)
    except LayoutError:
        return None


def _preview_size(file_text: str) -> tuple[int, int] | None:
    """`$preview` from a component's `data-props` (single-quoted JSON, entities decoded)."""
    for hit in re.finditer(r"""data-props\s*=\s*(?:'([^']*)'|"([^"]*)")""", file_text, re.I):
        try:
            props = json.loads(html.unescape(hit.group(1) or hit.group(2) or ""))
        except ValueError:
            continue
        preview = props.get("$preview") if isinstance(props, dict) else None
        found = None
        if isinstance(preview, str):
            found = _declared(preview)
        elif isinstance(preview, dict):
            found = (preview.get("w", preview.get("width")), preview.get("h", preview.get("height")))
        elif isinstance(preview, list) and len(preview) == 2:
            found = tuple(preview)
        if found:
            try:
                return _dimensions(found[0], found[1], "$preview")
            except LayoutError:
                continue
    return None


def _frame_size(file_text: str) -> tuple[int, int] | None:
    hit = re.search(r"""data-k-frame\s*=\s*["']([^"']{1,40})["']""", file_text, re.I)
    return _declared(hit.group(1)) if hit else None


def declared_size(file_text: str | None) -> tuple[int, int] | None:
    """The size a file asks for itself: its `$preview`, else its `<body data-k-frame>`. None when
    it declares neither, which is when a default applies."""
    if not file_text:
        return None
    return _preview_size(file_text) or _frame_size(file_text)


def size_of(size: str | dict | None, file_text: str | None, file: str = "") -> tuple[int, int]:
    """How big a frame is: what was asked, else what the file declares, else a default.

    Order: a preset name or `{w, h}` on the entry; the file's `$preview`; its `<body
    data-k-frame>`; then 1440x900 for a component and 1200x900 for a plain `.html` (`file` says
    which; without it, a component).
    """
    if isinstance(size, dict):
        return _dimensions(size.get("w"), size.get("h"), "size")
    if isinstance(size, str):
        named = _named_size(size)
        if named is None:
            raise LayoutError(f"Unknown size {size!r}: use a preset ({', '.join(PRESETS)}) or {_SIZE_LIKE}.")
        return named
    if size is not None:
        raise LayoutError(f"size must be a preset name ({', '.join(PRESETS)}) or {_SIZE_LIKE}.")
    declared = declared_size(file_text)
    if declared:
        return declared
    plain = file.endswith(".html") and not file.endswith(".dc.html")
    return DEFAULT_PLAIN if plain else DEFAULT_COMPONENT


def _title_of(file_text: str | None) -> str | None:
    hit = re.search(r"<title[^>]*>(.*?)</title>", file_text or "", re.I | re.S)
    title = " ".join(html.unescape(hit.group(1)).split()) if hit else ""
    return title or None


def _stem(file: str) -> str:
    name = Path(file).name
    for suffix in (".dc.html", ".html"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


# ---------------------------------------------------------------------------------- helpers


def _clean_file(file, folder: Path) -> str:
    """A file name that is a relative `.html` path inside the canvas folder, or an error."""
    where = "Artboard files are relative .dc.html or .html paths inside the canvas folder"
    if not isinstance(file, str) or not file.strip():
        raise LayoutError(f"{where}; got {file!r}.")
    path = Path(file)
    if path.is_absolute() or ".." in path.parts or "\\" in file:
        raise LayoutError(f"{file!r} is outside the folder. {where}.")
    if not file.endswith(".html"):
        raise LayoutError(f"{file!r} is not an artboard. {where}.")
    return path.as_posix()


def _read(folder: Path, file: str) -> str | None:
    """A file's text, or None when it is not there (yet) or cannot be read."""
    try:
        path = (folder / file).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _exists(folder: Path, file: str) -> bool:
    return _read(folder, file) is not None


def _page_ids(index: dict) -> list[str]:
    return [p["id"] for p in index.get("pages", [])]


def _current_page(index: dict) -> str | None:
    pages = _page_ids(index)
    return pages[0] if pages else None


def _page_of(index: dict, item: dict) -> str | None:
    """The page something is on: its own, else the first — a page-less item predates pages."""
    return item.get("page") or _current_page(index)


def page_of(index: dict, item: dict) -> str | None:
    """The page an artboard or note is on: its own, else the canvas's first."""
    return _page_of(index, item)


def _resolve_page(index: dict, page) -> str | None:
    """The page an entry means: the one named (it must exist), else the current one."""
    pages = _page_ids(index)
    if page is None:
        return _current_page(index)
    if page not in pages:
        have = f"pages are {', '.join(pages)}" if pages else "this canvas has no pages yet"
        raise LayoutError(f"There is no page {page!r} — {have}.")
    return page


def _boards_on(index: dict, page: str | None) -> list[dict]:
    return [b for b in index["boards"].values() if _page_of(index, b) == page]


def _titles_on(index: dict, page: str | None) -> list[dict]:
    return [n for n in index["notes"].values() if n.get("kind") == "title1" and _page_of(index, n) == page]


def _row_ys(index: dict, page: str | None) -> set[int]:
    """The y of every row on a page: where frames sit, and where a title has opened one."""
    return {b["y"] for b in _boards_on(index, page)} | {n["y"] + TITLE_BAND for n in _titles_on(index, page)}


def _bands(index: dict, page: str | None) -> list[tuple[int, int]]:
    """The vertical bands rows occupy on a page, top to bottom.

    A frame is in a row when its vertical range overlaps the row's, not when its y is equal: he
    nudges a frame a few px by hand and it is still in its row. Frame spans (and a one-px mark
    for a title's row, so an empty row exists) merge when they overlap.
    """
    spans = sorted(
        [(b["y"], b["y"] + b["h"]) for b in _boards_on(index, page)]
        + [(n["y"] + TITLE_BAND, n["y"] + TITLE_BAND + 1) for n in _titles_on(index, page)]
    )
    bands: list[tuple[int, int]] = []
    for top, bottom in spans:
        if bands and top < bands[-1][1]:
            bands[-1] = (bands[-1][0], max(bands[-1][1], bottom))
        else:
            bands.append((top, bottom))
    return bands


def _band_row_y(index: dict, page: str | None, band: tuple[int, int]) -> int:
    """The y new frames take in a band: its title's row, else the y most of its frames share."""
    top, bottom = band
    for title in _titles_on(index, page):
        if top <= title["y"] + TITLE_BAND < bottom:
            return title["y"] + TITLE_BAND
    ys = [b["y"] for b in _boards_on(index, page) if top <= b["y"] < bottom]
    return max(sorted(set(ys)), key=ys.count) if ys else top


def _last_row_y(index: dict, page: str | None) -> int:
    bands = _bands(index, page)
    return _band_row_y(index, page, bands[-1]) if bands else 0


def _band_at(index: dict, page: str | None, y: int) -> tuple[int, int]:
    return next((b for b in _bands(index, page) if b[0] <= y < b[1]), (y, y + 1))


def sticky_height(note: dict) -> int:
    """About how tall the window draws a sticky: 240 wide, 20px text at 1.375 line height in
    20px of padding, 200 at least, and as tall as its text needs. Kith's run to 300 characters,
    which is over 400px; counted as 200, one under a frame ran into the next row's title."""
    width = note.get("w", STICKY_SIZE[0])
    per_line = max(1, int((width - 40) / STICKY_CHAR))
    text = str(note.get("text") or "")
    lines = sum(max(1, -(-len(part) // per_line)) for part in text.split("\n"))
    signed = 32 if note.get("by") == "you" else 0  # the "You" under his own
    return max(STICKY_SIZE[1], 40 + int(lines * STICKY_LINE + 0.999) + signed)


def _note_box(note: dict) -> tuple[int, int, int, int]:
    if note.get("kind") == "title1":
        return note["x"], note["y"], note.get("w", TITLE_SIZE[0]), TITLE_SIZE[1]
    return note["x"], note["y"], note.get("w", STICKY_SIZE[0]), sticky_height(note)


def _room_under_note(index: dict, note: dict) -> dict:
    """The next row on the note's page pushed down, when the note would run into its title."""
    page = _page_of(index, note)
    _x, y, _w, h = _note_box(note)
    below = [
        n["y"]
        for n in index["notes"].values()
        if n.get("kind") == "title1" and _page_of(index, n) == page and n["y"] > y
    ]
    if not below:
        return index
    need = y + h + STICKY_DROP - min(below)
    return push_rows_below(index, page, min(below) - 1, need) if need > 0 else index


def _next_x(index: dict, page: str | None, row_y: int, height: int) -> int:
    """Where a frame of this height goes in the row at `row_y`: right of everything in the way.

    "In the way" is any frame or note on the page whose vertical range meets the new frame's —
    a sticky beside the last frame counts as much as the frame does. A row with nothing in it
    starts under its title.
    """
    rights = [
        b["x"] + b["w"]
        for b in _boards_on(index, page)
        if b["y"] < row_y + height and b["y"] + b["h"] > row_y
    ]
    for n in index["notes"].values():
        x, y, w, h = _note_box(n)
        if _page_of(index, n) == page and y < row_y + height and y + h > row_y:
            rights.append(x + w)
    if rights:
        return max(rights) + GAP
    titles = [n for n in _titles_on(index, page) if n["y"] + TITLE_BAND == row_y]
    return titles[0]["x"] if titles else 0


def push_rows_below(index: dict, page: str | None, y: int, by: int) -> dict:
    """Move everything on a page lower than `y` (frames and notes) down by `by`.

    A frame that grows (joined to a row taller than it, or a fill frame measured at its content
    height) would run into the row under it; this makes room, so rows keep their gap and never
    overlap. Anything at `y` itself — the growing row, its sticky notes — stays put.
    """
    new = _start(index)
    for item in [*new["boards"].values(), *new["notes"].values()]:
        if _page_of(new, item) == page and item["y"] > y:
            item["y"] += by
    return new


def _title_note(index: dict, row) -> dict:
    note = index["notes"].get(row) if isinstance(row, str) else None
    if not note or note.get("kind") != "title1":
        titles = [i for i, n in index["notes"].items() if n.get("kind") == "title1"]
        have = f"title notes are {', '.join(titles)}" if titles else "there are no title notes yet"
        raise LayoutError(f"row {row!r} is not a title note — {have}.")
    return note


def _start(index: dict) -> dict:
    """A copy to change, shaped the way every operation expects."""
    new = copy.deepcopy(index)
    for key, empty in (("pages", []), ("boards", {}), ("order", []), ("notes", {})):
        new.setdefault(key, empty)
    return new


# ---------------------------------------------------------------------------------- rows


def _row_members(index: dict, title_id: str) -> tuple[list[str], list[str]]:
    """The frames and notes in the row a title heads: on its page, from its top down to the
    next title's top."""
    title = index["notes"][title_id]
    page = _page_of(index, title)
    below = [
        n["y"]
        for i, n in index["notes"].items()
        if i != title_id and n.get("kind") == "title1" and _page_of(index, n) == page and n["y"] > title["y"]
    ]
    end = min(below, default=None)

    def inside(item: dict) -> bool:
        return item["y"] >= title["y"] and (end is None or item["y"] < end)

    frames = [f for f, b in index["boards"].items() if _page_of(index, b) == page and inside(b)]
    notes = [
        i
        for i, n in index["notes"].items()
        if i != title_id and n.get("kind") != "title1" and _page_of(index, n) == page and inside(n)
    ]
    return frames, notes


def _move_row(index: dict, title_id: str, page: str | None) -> None:
    """Move a title and everything in its row to `page`, as a new row at its end. In place.

    A row is one thing: its frames sit 223px under its title, so a title that changed page
    alone would leave them under nothing, and frames added to it would be measured against a
    page they are not on.
    """
    title = index["notes"][title_id]
    frames, notes = _row_members(index, title_id)
    spot: dict = {"kind": "title1"}
    if page is not None:
        spot["page"] = page
    _open_row(index, spot)  # this row is still on its old page, so it does not count
    dx, dy = spot["x"] - title["x"], spot["y"] - title["y"]
    for item in [title, *(index["boards"][f] for f in frames), *(index["notes"][n] for n in notes)]:
        item["x"] += dx
        item["y"] += dy
        if page is None:
            item.pop("page", None)
        else:
            item["page"] = page


def _row_spot(new: dict, entry: dict, height: int) -> tuple[dict, str | None, int]:
    """Where a frame of `height` goes for `entry`: the index (rows below pushed down to make
    room for it), its page, and its row's y.

    `row` names the title whose row it ends; without it, the page's last row. A row on another
    page than the one asked for comes to that page while it has no frames (its title was made
    on the wrong page); one with frames is refused, since moving it would move them too.
    """
    row = entry.get("row")
    if row is not None:
        note = _title_note(new, row)
        on = _page_of(new, note)
        page = _resolve_page(new, entry.get("page", on))
        if page != on:
            frames, _notes = _row_members(new, row)
            if frames:
                raise LayoutError(
                    f"Row {row} is on page {on} with {len(frames)} frame(s) in it, and this one is "
                    f"for page {page}: leave page out to put it in {row}, or start a row on {page} "
                    "with a title1 note."
                )
            _move_row(new, row, page)
        row_y = note["y"] + TITLE_BAND
    else:
        page = _resolve_page(new, entry.get("page"))
        row_y = _last_row_y(new, page)  # the page's last row
    if "y" not in entry:
        # Taller than everything already in this row: the rows under it move down by the
        # difference so they keep their 500px and nothing overlaps.
        top, bottom = _band_at(new, page, row_y)
        tallest = max(
            (b["y"] + b["h"] for b in _boards_on(new, page) if b["y"] < bottom and b["y"] + b["h"] > top),
            default=row_y,
        )
        overflow = row_y + height - tallest
        if overflow > 0:
            # Items inside the row's band (nudged frames, the stickies under its frames)
            # stay; the rows below start well past its bottom (a title 277px under it).
            new = push_rows_below(new, page, max(tallest + STICKY_DROP, row_y), overflow)
    return new, page, row_y


def overlapping(index: dict) -> list[tuple[str, str]]:
    """Pairs of Kith's things that cover each other on a page: two frames, a frame and one of
    his notes, or two of his notes. The person's own stickies sit wherever he put them."""
    boards, notes = index.get("boards") or {}, index.get("notes") or {}
    items = [(f, _page_of(index, b), (b["x"], b["y"], b["w"], b["h"])) for f, b in boards.items()]
    items += [(i, _page_of(index, n), _note_box(n)) for i, n in notes.items() if n.get("by") == "kith"]
    pairs = []
    for k, (one, page, (ax, ay, aw, ah)) in enumerate(items):
        for other, other_page, (bx, by, bw, bh) in items[k + 1 :]:
            if page == other_page and ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                pairs.append((one, other))
    return pairs


def _span(index: dict, item: str) -> str:
    thing = index["boards"].get(item)
    x, y, w, h = (
        (thing["x"], thing["y"], thing["w"], thing["h"]) if thing else _note_box(index["notes"][item])
    )
    return f"x {x}–{x + w}, y {y}–{y + h}"


# ---------------------------------------------------------------------------------- add


def add(index: dict, artboards: list[dict], folder: Path) -> tuple[dict, list[str]]:
    """Put artboards on the canvas; returns the index and the files not written yet.

    Entries are `{file, title, size?, page?, row?, interactive?, fill?, x?, y?}`. `row` is a
    title note's id and puts the frame at the end of that title's row; without it, the frame
    joins the page's last row (so one `add` per frame still makes a row). A row is started by a
    `title1` note. `x`/`y` pin a frame and skip the rule.
    A file that is not there yet is still placed (it shows as "drawing…") and is listed in the
    second value.
    """
    new = _start(index)
    if not isinstance(artboards, list) or not artboards:
        raise LayoutError("add needs artboards: a list of {file, title, size}.")

    drawing: list[str] = []

    for entry in artboards:
        if not isinstance(entry, dict):
            raise LayoutError("each artboard is an object: {file, title, size}.")
        file = _clean_file(entry.get("file"), folder)
        if file in new["boards"]:
            raise LayoutError(f"{file} is already on this canvas — use arrange to move it.")
        text = _read(folder, file)

        width, height = size_of(entry.get("size"), text, file)
        new, page, row_y = _row_spot(new, entry, height)
        # Measured after the push: before it, the rows below sit inside a tall frame's range and
        # would count as "in the way", sending it to the far end of the row beneath.
        x = _next_x(new, page, row_y, height)
        board: dict = {
            "x": entry.get("x", x),
            "y": entry.get("y", row_y),
            "w": width,
            "h": height,
            "title": entry.get("title") or _title_of(text) or _stem(file),
        }
        for axis in ("x", "y"):
            board[axis] = _number(board[axis], axis)
        if page is not None:
            board["page"] = page
        if entry.get("fill"):
            board["expand"] = "fill"
        if entry.get("interactive"):
            board["is_interactive"] = True

        new["boards"][file] = board
        new["order"].append(file)
        if text is None:
            drawing.append(file)
    # Added again, a file kept off the canvas is on it like any other.
    _back_on(new, [file for file in new["order"] if file not in (index.get("boards") or {})])
    return new, drawing


def _back_on(index: dict, files: list[str]) -> None:
    """These files are no longer kept off the canvas (see `KEPT_OFF`)."""
    kept = [file for file in index.get(KEPT_OFF) or [] if file not in files]
    if kept:
        index[KEPT_OFF] = kept
    else:
        index.pop(KEPT_OFF, None)


def arrange(
    index: dict, artboards: list[dict], make_room: bool = False, refuse_landing: bool = False
) -> dict:
    """Move, resize, retitle or re-page artboards already on the canvas.

    `make_room`: a frame made taller than it was pushes the next row down by however far it now
    reaches into the gap above that row, so it never runs into it. A shorter one moves nothing.
    The window uses it to save a page frame's height once the frame has grown to its content.

    `row` (a title's id, instead of x/y) moves a frame to the end of that row, placed as `add`
    places it; `place: "end"` moves it to the end of its page's last row, which is how the window
    sends screens to another page. `refuse_landing` is Kith's: a move that would put one of the frames it touches on
    another frame or on one of his notes is refused, whole — he once pinned nine phones 500px
    apart by hand, each covering the next. The window's drags are the person's own and stay free.
    """
    new = _start(index)
    touched: set[str] = set()
    for entry in artboards or []:
        file = entry.get("file") if isinstance(entry, dict) else None
        board = new["boards"].get(file) if isinstance(file, str) else None
        if not isinstance(file, str) or board is None:
            raise LayoutError(f"{file} is not on this canvas — add it first.")
        touched.add(file)
        to_a_row = entry.get("row") is not None or entry.get("place") == "end"
        if to_a_row and ("x" in entry or "y" in entry):
            raise LayoutError(f"{file}: give row or x/y, not both — row places it at that row's end.")
        was, was_w = board["h"], board["w"]
        for key in ("x", "y", "w", "h"):
            if key in entry:
                board[key] = _number(entry[key], key)
        if "w" in entry or "h" in entry:
            _dimensions(board["w"], board["h"], "size")
        if entry.get("title"):
            board["title"] = str(entry["title"])
        if "page" in entry:
            page = _resolve_page(new, entry["page"])
            if page is None:
                board.pop("page", None)
            else:
                board["page"] = page
        if "interactive" in entry:
            if entry["interactive"]:
                board["is_interactive"] = True
            else:
                board.pop("is_interactive", None)
        if "fill" in entry:
            if entry["fill"]:
                board["expand"] = "fill"
            else:
                board.pop("expand", None)
        if to_a_row:
            # Out of the way first, so it is not in its own way at the end of its new row.
            del new["boards"][file]
            spot = {"row": entry.get("row")}
            if "page" in entry or spot["row"] is None:
                spot["page"] = board.get("page")
            new, page, row_y = _row_spot(new, spot, board["h"])
            board["x"], board["y"] = _next_x(new, page, row_y, board["h"]), row_y
            if page is None:
                board.pop("page", None)
            else:
                board["page"] = page
            new["boards"][file] = board
        else:
            # The rows below first: what `_grow_in_place` moves down then sits above where they
            # start, and is not pushed a second time.
            if make_room and board["h"] > was:
                new = _room_below(new, file, was)
            if refuse_landing and not ("x" in entry or "y" in entry):
                new = _grow_in_place(new, file, was_w, was)
    if refuse_landing:
        before = set(overlapping(index))
        landed = [
            pair
            for pair in overlapping(new)
            if pair not in before and (pair[0] in touched or pair[1] in touched)
        ]
        if landed:
            one, other = landed[0] if landed[0][0] in touched else landed[0][::-1]
            more = f" (and {len(landed) - 1} more)" if len(landed) > 1 else ""
            raise LayoutError(
                f"{one} would cover {other} ({_span(new, other)}){more} — nothing was moved. "
                "Give it a spot clear of both, or row: a row title's id to put it at that row's end."
            )
    return new


def _grow_in_place(index: dict, file: str, was_w: int, was_h: int) -> dict:
    """Make room, in place, for a frame Kith resized where it stands.

    What sits right of it in its row (with the stickies under those frames) moves right by the
    extra width; his stickies under it move down by the extra height. The rows below are
    `_room_below`'s. Without this the guard would refuse every resize that is not at a row's end.
    """
    board = index["boards"][file]
    page = _page_of(index, board)
    dw, dh = board["w"] - was_w, board["h"] - was_h
    left, top = board["x"], board["y"]
    reach = top + max(board["h"], was_h) + ROW_GAP  # the row, and the gap its stickies sit in
    others = [b for f, b in index["boards"].items() if f != file and _page_of(index, b) == page]
    stickies = [
        n for n in index["notes"].values() if _page_of(index, n) == page and n.get("kind") != "title1"
    ]
    if dw > 0:
        for item in others:
            if item["x"] >= left + was_w and item["y"] < reach and item["y"] + item["h"] > top:
                item["x"] += dw
        for note in stickies:
            x, y, _w, h = _note_box(note)
            if x >= left + was_w and y < reach and y + h > top:
                note["x"] += dw
    moved = []
    if dh > 0:
        bottom = top + was_h
        for note_id, note in index["notes"].items():
            if note.get("kind") == "title1" or _page_of(index, note) != page:
                continue
            x, y, w, _h = _note_box(note)
            if bottom <= y < bottom + ROW_GAP and x < left + board["w"] and x + w > left:
                note["y"] += dh
                moved.append(note_id)
    for note_id in moved:
        index = _room_under_note(index, index["notes"][note_id])
    return index


def _room_below(index: dict, file: str, was: int) -> dict:
    """Push the rows under `file` down by however far it now reaches into the gap above the next.

    Room is the layout's gap: the next row's frames sit `ROW_GAP` under this frame's bottom, its
    title `TITLE_BAND` above them. Measured against that, not against the row's old bottom, the
    same height asked again moves nothing, so a page written shorter and then taller again (or a
    slow carousel) does not walk every row below down for good.
    """
    board = index["boards"][file]
    page = _page_of(index, board)
    grown = board["h"]
    # The rows as they were, this frame at its old height: grown, it may reach into the next.
    board["h"] = was
    _top, bottom = _band_at(index, page, board["y"])
    below = [band for band in _bands(index, page) if band[0] >= bottom]
    board["h"] = grown
    if not below:
        return index
    row_top, row_bottom = below[0]
    reach = board["y"] + grown + ROW_GAP
    # Where the next row starts, its title included: the frames' row, or its title's top.
    tops = [(row_top, reach)]
    for title in _titles_on(index, page):
        if row_top <= title["y"] + TITLE_BAND < row_bottom:
            tops.append((title["y"], reach - TITLE_BAND))
    overflow = max(needs - top for top, needs in tops)
    if overflow <= 0:
        return index
    return push_rows_below(index, page, min(top for top, _needs in tops) - 1, overflow)


def remove(index: dict, files: list[str]) -> dict:
    """Take artboards off the canvas (the files themselves are not this module's to delete)."""
    new = _start(index)
    for file in files or []:
        if file not in new["boards"]:
            raise LayoutError(f"{file} is not on this canvas, so it cannot be removed.")
        del new["boards"][file]
    new["order"] = [f for f in new["order"] if f in new["boards"]]
    return new


# ---------------------------------------------------------------------------------- pages


def pages(index: dict, op: str, page: dict) -> dict:
    """Add, rename or remove a page. A page that still holds artboards or notes stays."""
    new = _start(index)
    page = page if isinstance(page, dict) else {}
    ids = _page_ids(new)
    if op == "add":
        name = str(page.get("name") or "").strip()
        if not name:
            raise LayoutError("A page needs a name.")
        page_id = page.get("id")
        if not ids and (new["boards"] or new["notes"]) and page_id != "p1":
            # What is already here is a page of its own, and the new one starts empty. Without
            # this the first page added named the old work: asked for a "Round 2" page, Kith got
            # round 1 renamed, and put round 2's rows on it.
            new["pages"].append({"id": "p1", "name": "Page 1"})
            ids = ["p1"]
        if page_id is None:
            n = len(ids) + 1
            while f"p{n}" in ids:
                n += 1
            page_id = f"p{n}"
        if page_id in ids:
            raise LayoutError(f"There is already a page {page_id!r}.")
        new["pages"].append({"id": page_id, "name": name})
        return new
    if op not in ("rename", "remove"):
        raise LayoutError("pages op must be add, rename or remove.")
    page_id = page.get("id")
    if page_id not in ids:
        have = f"pages are {', '.join(ids)}" if ids else "this canvas has no pages yet"
        raise LayoutError(f"There is no page {page_id!r} — {have}.")
    if op == "rename":
        name = str(page.get("name") or "").strip()
        if not name:
            raise LayoutError("A page needs a name.")
        next(p for p in new["pages"] if p["id"] == page_id)["name"] = name
        return new
    holding = [f for f, b in new["boards"].items() if _page_of(new, b) == page_id]
    holding += [i for i, n in new["notes"].items() if _page_of(new, n) == page_id]
    if holding:
        raise LayoutError(f"Page {page_id!r} still holds {', '.join(holding)} — remove or move those first.")
    new["pages"] = [p for p in new["pages"] if p["id"] != page_id]
    return new


# ---------------------------------------------------------------------------------- notes


def _place_near(index: dict, note: dict, near, note_id: str | None = None) -> None:
    """Place a sticky by what it is about.

    `near` an artboard: under it, at its left edge, `STICKY_DROP` below its bottom. Never 80px
    right of it, which is where the next frame in the row sits. A second sticky about the same
    frame goes beside the first, `STICKY_STEP` apart.

    `near` a row (its `title1` note's id): at the row's end, 80px right of its rightmost frame,
    where the next frame would go (so `add` steps past it); under the title when the row has no
    frames yet.

    Either way it steps right past any note or frame it would land on.
    """
    boards = index["boards"]
    title = index["notes"].get(near) if isinstance(near, str) else None
    if isinstance(near, str) and near in boards:
        board = boards[near]
        if "page" in board:
            note.setdefault("page", board["page"])
        x, y = board["x"], board["y"] + board["h"] + STICKY_DROP
    elif isinstance(title, dict) and title.get("kind") == "title1":
        page = _page_of(index, title)
        if page is not None:
            note.setdefault("page", page)
        row_y = title["y"] + TITLE_BAND
        top, bottom = _band_at(index, page, row_y)
        in_row = [b for b in _boards_on(index, page) if b["y"] < bottom and b["y"] + b["h"] > top]
        if in_row:
            last = max(in_row, key=lambda b: b["x"] + b["w"])
            x, y = last["x"] + last["w"] + GAP, last["y"]
        else:
            x, y = title["x"], row_y
    else:
        have = ", ".join(boards) or "none yet"
        rows = [i for i, n in index["notes"].items() if n.get("kind") == "title1"]
        also = f"; or a row title's id: {', '.join(rows)}" if rows else ""
        raise LayoutError(f"near {near!r} is not an artboard on this canvas (artboards: {have}{also}).")
    note["x"], note["y"] = _clear_spot(index, note, x, y, note_id)


def _clear_spot(index: dict, note: dict, x: int, y: int, note_id: str | None) -> tuple[int, int]:
    """`x, y`, or as far right of it as it takes for the note to land on nothing."""
    page = _page_of(index, note)
    _x, _y, width, height = _note_box({**note, "x": x, "y": y})
    others = [
        (ox, oy, ow, oh)
        for other_id, other in index["notes"].items()
        if other_id != note_id and _page_of(index, other) == page
        for ox, oy, ow, oh in [_note_box(other)]
    ] + [(b["x"], b["y"], b["w"], b["h"]) for b in _boards_on(index, page)]
    moved = True
    while moved:
        moved = False
        for ox, oy, ow, oh in others:
            if x < ox + ow and ox < x + width and y < oy + oh and oy < y + height:
                x, moved = ox + ow + STICKY_STEP, True
    return x, y


def _open_row(index: dict, note: dict) -> None:
    """Place a new title note so the next frames form a new row band below the page's last.

    The row's frames will sit 500px under the lowest frame (or title) on the page, the title
    223px above them; on an empty page the title is at 0 and its frames at 223.
    """
    page = _page_of(index, note)
    if page is not None:
        note["page"] = page
    rows = _row_ys(index, page)
    frames = _boards_on(index, page)
    if not rows:
        note["x"], note["y"] = 0, 0
        return
    lowest = max([*(b["y"] + b["h"] for b in frames), *rows])
    stickies = [
        n for n in index["notes"].values() if n.get("kind") != "title1" and _page_of(index, n) == page
    ]
    note["x"] = min((b["x"] for b in frames), default=0)
    # Clear of a long sticky under the last frames too, not only of the frames.
    note["y"] = max(
        [lowest + ROW_GAP - TITLE_BAND, *(y + h + STICKY_DROP for _x, y, _w, h in map(_note_box, stickies))]
    )


def notes(index: dict, notes: list[dict]) -> dict:
    """Add or update notes: stickies, and `title1` titles over rows.

    `id` is optional (minted as `n<k>`); an id that exists is updated. Place a note with x/y or
    with `near`: an artboard's file (the sticky goes under it) or a row title's id (at the row's
    end); see `_place_near`. A `title1` note with no position starts a new row below the page's
    last: that is how rows are made.
    """
    new = _start(index)
    for entry in notes or []:
        if not isinstance(entry, dict):
            raise LayoutError("each note is an object: {text, near | x, y}.")
        note_id = entry.get("id")
        if note_id is None:
            k = len(new["notes"]) + 1
            while f"n{k}" in new["notes"]:
                k += 1
            note_id = f"n{k}"
        existing = new["notes"].get(note_id)
        note = dict(existing or {})
        for key in _NOTE_KEYS:
            if entry.get(key) is not None:
                note[key] = entry[key]

        if note.get("kind") not in (None, *NOTE_KINDS):
            raise LayoutError(
                f'Unknown note kind {note["kind"]!r}: use "title1" for a row title, or leave '
                "kind out for a sticky."
            )
        if note.get("fill") not in (None, *FILLS):
            raise LayoutError(f"Unknown fill {note['fill']!r}: use one of {', '.join(FILLS)}.")
        if existing is None and not isinstance(note.get("text"), str):
            raise LayoutError("A note needs text.")
        if "page" in note:
            note["page"] = _resolve_page(new, note["page"])
            if note["page"] is None:
                del note["page"]
        if entry.get("near") is not None:
            if note.get("kind") == "title1":
                raise LayoutError(
                    "A title starts a new row, so it takes no near: add it with no position and "
                    "the next artboards go under it."
                )
            _place_near(new, note, entry["near"], note_id)
            new = _room_under_note(new, note)
        elif existing is None and not ("x" in note and "y" in note):
            if note.get("kind") != "title1":
                raise LayoutError("Say where the note goes: x and y, or near an artboard's file name.")
            _open_row(new, note)
        elif (
            existing is not None
            and existing.get("kind") == note.get("kind") == "title1"
            and _page_of(new, note) != _page_of(new, existing)
            and entry.get("x") is None
            and entry.get("y") is None
        ):
            # A title sent to another page takes its row along, as a new row at that page's end:
            # kept at its old y, it would head nothing there and its frames would stay behind.
            _move_row(new, note_id, _page_of(new, note))
            note["x"], note["y"] = new["notes"][note_id]["x"], new["notes"][note_id]["y"]
        for key in ("x", "y", "w", "maxW"):
            if key in note:
                note[key] = _number(note[key], key)
        new["notes"][note_id] = note
    return new


def remove_notes(index: dict, ids: list[str]) -> dict:
    """Take notes off the canvas. An id that is already gone is not an error.

    The window's delete on a sticky or a title; idempotent because a delete re-applied after a
    version conflict (`canvases.update` re-runs the change) may find the note already removed.
    """
    new = _start(index)
    for note_id in ids or []:
        if not isinstance(note_id, str):
            raise LayoutError(f"A note id is a string like 'n1', not {note_id!r}.")
        new["notes"].pop(note_id, None)
    return new


# ---------------------------------------------------------------------------------- tweaks


def tweak(index: dict, artboards: list[dict]) -> dict:
    """Merge values into an artboard's saved `props` (what the component reads as this.props)."""
    new = _start(index)
    for entry in artboards or []:
        file = entry.get("file") if isinstance(entry, dict) else None
        board = new["boards"].get(file)
        if board is None:
            raise LayoutError(f"{file} is not on this canvas, so it has no props to tweak.")
        props = entry.get("props")
        if not isinstance(props, dict):
            raise LayoutError(f"props for {file} must be an object of {{name: value}}.")
        board["props"] = {**board.get("props", {}), **props}
    return new


# ---------------------------------------------------------------------------------- adopt


def adopt_unlisted(index: dict, folder: Path, skip=()) -> tuple[dict, list[str]]:
    """Put files that landed in the folder without being added onto the current page.

    He (or a git checkout) drops screens into the folder; they should not stay invisible until
    somebody names them. Top level only — `ds/` holds the design system, not screens. A title
    comes from the file's `<title>`, else its name.

    Not adopted: files taken off the canvas on purpose (`KEPT_OFF`), which would otherwise come
    straight back on the next call, and `skip` — the files an `add` in hand is about to place
    with its own title and size.
    """
    try:
        names = sorted(p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink())
    except OSError:
        return _start(index), []
    listed = {*(index.get("boards") or {}), *(index.get(KEPT_OFF) or []), *skip}
    stray = [n for n in names if n.endswith(".html") and not n.startswith(".") and n not in listed]
    if not stray:
        return _start(index), []
    new, _ = add(index, [{"file": n} for n in stray], folder)
    return new, stray


# ---------------------------------------------------------------------------------- summary


def summary(index: dict, folder: Path) -> dict:
    """The layout as Kith reads it back after every call, missing files marked, and what covers
    what when anything does."""
    covered = overlapping(index)
    return {
        **({"overlaps": [f"{one} covers {other}" for one, other in covered]} if covered else {}),
        "title": index.get("title"),
        "pages": [dict(p) for p in index.get("pages", [])],
        "artboards": [
            {
                "file": file,
                "title": board.get("title") or _stem(file),
                "x": board["x"],
                "y": board["y"],
                "w": board["w"],
                "h": board["h"],
                "page": _page_of(index, board),
                "interactive": bool(board.get("is_interactive")),
                "fill": board.get("expand") == "fill",
                "missing": not _exists(folder, file),
            }
            for file in index.get("order", [])
            if (board := index.get("boards", {}).get(file)) is not None
        ],
        "notes": [{"id": i, **n} for i, n in index.get("notes", {}).items()],
    }

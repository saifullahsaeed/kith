"""Canvas frames: the tickets that name what a frame may load, and the documents it is served.

Every artboard is an `<iframe sandbox="allow-scripts">` loading `/api/canvas/frame/<ticket>/<path>`.
It runs HTML the model wrote, which may carry text fetched from the web, so what it can reach is
decided here and nowhere else.

**A ticket is the whole gate**, because a frame's requests carry no token (a navigation cannot)
and come from an opaque origin. So it must be unguessable and scoped:

- *A canvas ticket* is `<slug>.<mac>`, the MAC an HMAC-SHA256 of `canvas:<slug>` under the API
  token, cut to 32 base64url characters (192 bits). It opens that canvas's folder and nothing
  else; `canvases.safe_path` decides what is inside.
- *An ad-hoc ticket* is `adhoc-<id>.<mac>`, for pages that live outside any canvas (the old
  `show` calls). Its record, `ROOT()/.adhoc/<id>.json`, lists the pages, and the ticket opens
  those and the pages and assets (`ADHOC_ASSET_SUFFIXES`) beside them: a `<dc-import>`ed
  sibling (ruling F3). Below a listed page's folder too (a font in `fonts/`), but only where work
  lives, the workspace, a project or an agent's worktree, and never a folder that holds
  everything (`_opens_below`, ruling I3). Only existing
  `.html` pages may be listed, never in a hidden folder but `.kith` or `.worktrees`, never in
  Kith's data folder outside the agents' worktrees: the paths come from the model, and a listed
  `api.token` would be served to anything that asks. Its MAC signs
  `adhoc:<id>`, a different message from any canvas's, so a canvas whose slug happens to read
  `adhoc-…` can never be mistaken for one.

Tickets are **stateless**: nothing is held in memory, so one handed out before the server
reloaded still opens the same frame after. The key is read from disk at call time
(`infra.api_token`), never copied into a global, for the same reason.

**What is served.** An HTML file gets our bridge script inlined as the first child of `<head>`
(it reports size and errors to the window). A plain `.html` page, one that is not a `<x-dc>`
component, also gets its project's design-system tokens (with the page ground the checker draws
it on) and its `<k-use>` parts expanded (`domain.design_parts`), exactly as `check_design.py`
renders it. A component that does not load `support.js` itself gets the tag after the bridge,
since the checker always runs the runtime and a frame without it shows the raw template.
Everything else is served as it is.

**Frame reports** (`reports`) are what the window says after a frame draws: its errors, whether
it overflowed, how tall it came to. Held in memory per canvas and file, for `canvas read`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from kith import settings
from kith.domain import design_parts
from kith.infra import api_token
from kith.infra.db.support import utc_now_iso
from kith.infra.workspace import worktrees
from kith.services import canvas_layout, canvases, design_system

#: Where ad-hoc records live: inside the canvas root, dotted so `list_all` and title lookups skip it.
ADHOC_DIR = ".adhoc"

#: What a page links. A canvas folder is Kith's own and serves any file in it; these name the
#: assets the canvas runtime and Task 4's watcher treat as a page's.
ASSET_SUFFIXES = frozenset(
    {
        ".css",
        ".js",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".webp",
        ".avif",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".json",
        ".mp4",
        ".webm",
    }
)

#: What an ad-hoc ticket serves under a listed page's folder, besides pages: styles, pictures,
#: fonts and video. No `.json` or `.js`, and nothing else (no `.yaml`, no key files): a page
#: listed from a project's root sits above `package.json`, `credentials.json` and the source, and
#: frame script that can read a file can carry it out in a stylesheet or font URL (F1).
ADHOC_ASSET_SUFFIXES = ASSET_SUFFIXES - {".json", ".js"}

#: What an ad-hoc view may list: pages.
PAGE_SUFFIXES = (".html", ".htm")

#: The hidden folders a listed page may sit in: where a project keeps its Kith work
#: (`<project>/.kith/screens/`), and Kith's own dev checkouts (`kith/.worktrees/<name>/`).
OPEN_DOT_FOLDERS = frozenset({".kith", ".worktrees"})

#: The runtime file a frame asks for as `./support.js`, at any depth.
SUPPORT = "support.js"
BRIDGE = "bridge.js"

MAC_LENGTH = 32
_TICKET = re.compile(rf"([a-z0-9]+(?:-[a-z0-9]+)*)\.([A-Za-z0-9_-]{{{MAC_LENGTH}}})")
_ADHOC = re.compile(r"adhoc-([0-9a-f]{16})")
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
#: A component artboard, which the runtime draws; anything else is a plain page.
_COMPONENT = re.compile(r"<x-dc\b", re.I)
_HEAD = re.compile(r"<head\b[^>]*>", re.I)
_HTML = re.compile(r"<html\b[^>]*>", re.I)
_DOCTYPE = re.compile(r"<!doctype\b[^>]*>", re.I)
#: A `<script>` whose `src` ends in `support.js` (`./support.js`, `../support.js`, at any depth,
#: all served the runtime), found in the page with its comments blanked.
_LOADS_SUPPORT = re.compile(
    rf"""<script\b[^>]*?\bsrc\s*=\s*(["']?)(?:[^"'\s>]*/)?{re.escape(SUPPORT)}(?:[?#][^"'\s>]*)?\1[\s/>]""",
    re.I,
)
_COMMENT = re.compile(r"<!--[\s\S]*?(?:-->|$)")

#: How many files `file_versions` lists before it stops: a canvas is a folder of screens, and a
#: folder with more than this in it has had something else dropped into it.
MAX_FILES = 2000

MAX_ERRORS = 20


# ---------------------------------------------------------------------------------- tickets


def _mac(message: str) -> str:
    key = api_token.read_or_create(settings.DATA_DIR).encode("utf-8")
    digest = hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii")[:MAC_LENGTH]


def ticket_for(slug: str) -> str:
    """The ticket that opens this canvas's folder to a frame."""
    if not _SLUG.fullmatch(slug or ""):
        raise ValueError(f"{slug!r} is not a canvas slug")
    return f"{slug}.{_mac('canvas:' + slug)}"


def _write_atomically(path: Path, text: str) -> None:
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp, path)
    except BaseException:
        # `temp` is the file mkstemp just made in `path.parent`: absolute, and ours.
        made = Path(temp)
        if made.is_absolute() and made.parent == path.parent:
            made.unlink(missing_ok=True)
        raise


def _adhoc_id(paths) -> str:
    """The first 16 hex characters of the sha256 of the sorted absolute paths."""
    listed = sorted({str(p) for p in paths})
    return hashlib.sha256("\n".join(listed).encode("utf-8")).hexdigest()[:16]


def _same_folder(one: Path, other: Path, other_stat: os.stat_result | None) -> bool:
    """Whether `one` is `other`: by name, else by device and inode.

    On a case-insensitive volume (a Mac's, by default) `~/KITH-DATA` is `~/kith-data`, and
    `resolve()` keeps the case it was given, so names alone would not match.
    """
    if one == other:
        return True
    if other_stat is None:
        return False
    try:
        seen = one.stat()
    except OSError:
        return False
    return (seen.st_dev, seen.st_ino) == (other_stat.st_dev, other_stat.st_ino)


def _stat_of(folder: Path) -> os.stat_result | None:
    try:
        return folder.stat()
    except OSError:
        return None


def _in_data_folder(path: Path) -> bool:
    """Whether `path` is in the closed part of a Kith data folder.

    The data folder holds the API token, the databases and config, and is closed. The one open
    place in it is the agents' worktrees, `DATA_DIR/agents/<id>/…`, because agents design too;
    a file loose in `agents/` itself is not in a worktree and stays closed.

    This process's data folder is not the only one (ruling I1). A checkout's `server/data` holds
    the live data while this process was pointed elsewhere (`KITH_DATA_DIR`), and any folder with
    an `api.token` in it is a data folder, whoever's it is. Each is closed, worktrees and all.
    """
    data = Path(settings.DATA_DIR).expanduser().resolve()
    agents = data / worktrees.WORKTREE_DIR
    checkout = Path(settings.SERVER_ROOT).expanduser().resolve() / "data"
    data_stat, agents_stat, checkout_stat = _stat_of(data), _stat_of(agents), _stat_of(checkout)
    # Walked from the file up, so the agents folder, which is inside the data folder, is met first.
    for depth, folder in enumerate((path, *path.parents)):
        if _same_folder(folder, agents, agents_stat):
            return depth < 2  # the folder itself, or a file loose in it
        if _same_folder(folder, data, data_stat) or _same_folder(folder, checkout, checkout_stat):
            return True
        if (folder / api_token.FILENAME).exists():
            return True
    return False


#: Folders that hold everything, whose subtree a listed page never opens (I3). Compared as
#: folders (`_same_folder`), so `/tmp` is `/private/tmp` and a name in other case is the same.
def _everything_folders() -> list[Path]:
    named = [
        Path("/"),
        Path.home(),
        Path("/tmp"),
        Path("/private/tmp"),
        Path("/var/folders"),
        Path(tempfile.gettempdir()),
    ]
    return [one.resolve() if one.exists() else one for one in named]


def _is_or_holds(folder: Path, target: Path) -> bool:
    """Whether `folder` is `target` or one of the folders above it."""
    seen = _stat_of(folder)
    return any(_same_folder(one, folder, seen) for one in (target, *target.parents))


def _opens_below(folder: Path) -> bool:
    """Whether a listed page's folder opens what is below it, not only what is beside the page
    (ruling I3).

    Only where work lives: inside the workspace, inside a project's folder, or inside an agent's
    worktree. And never a folder that holds everything: `/`, the home folder, a temp root, or
    one that is or holds the workspace or a data folder. A page listed from `~/Downloads` or a
    project's root would otherwise open every page, stylesheet and picture below it to frame
    script. The cost: a page outside those places cannot `<dc-import>` from a subfolder.
    """
    seen = _stat_of(folder)
    if seen is None or any(_same_folder(one, folder, seen) for one in _everything_folders()):
        return False
    from kith.infra.workspace import paths

    data = Path(settings.DATA_DIR).expanduser().resolve()
    try:
        workspace = paths.configured_root().expanduser().resolve()
    except OSError:
        return False
    if _is_or_holds(folder, workspace) or _is_or_holds(folder, data):
        return False
    workspace_stat = _stat_of(workspace)
    if any(_same_folder(one, workspace, workspace_stat) for one in folder.parents):
        return True
    agents = data / worktrees.WORKTREE_DIR
    agents_stat = _stat_of(agents)
    if any(_same_folder(one, agents, agents_stat) for one in folder.parents):
        return True
    return design_system.project_of_folder(folder) is not None


def _named_as_on_disk(home: Path, parts: tuple[str, ...]) -> bool:
    """Whether each of `parts`, below `home`, is spelled as the folder holds it. A Mac's volume
    finds `X.HTML` for `x.html`, and `resolve()` keeps the case it was asked in, so without this
    one file answers to many names, and a name check made on one spelling misses another."""
    here = home
    for part in parts:
        try:
            if part not in os.listdir(here):
                return False
        except OSError:
            return False
        here = here / part
    return True


def _not_listable(path: Path) -> str | None:
    """Why `path` (absolute, resolved) may never be listed in an ad-hoc view, there or not."""
    if path.suffix.lower() not in PAGE_SUFFIXES:
        return f"{path} is not a page: an ad-hoc view lists .html files"
    hidden = [part for part in path.parts if part.startswith(".") and part not in OPEN_DOT_FOLDERS]
    if hidden:
        return f"{path} is inside {hidden[0]}, a hidden folder an ad-hoc view does not open"
    if _in_data_folder(path):
        return f"{path} is in Kith's data folder, which no frame may read"
    return None


def _not_a_page(path: Path) -> str | None:
    """Why `path` (absolute, resolved) may not be served in an ad-hoc view, or None if it may."""
    refused = _not_listable(path)
    if refused:
        return refused
    if not path.is_file():
        return f"{path} is not a file that exists"
    return None


def adhoc(files: list[Path], project: int | None = None) -> str:
    """A ticket for pages outside any canvas: they, and the assets beside them, and nothing else.

    `files` are absolute paths to `.html` pages (see `_not_a_page`); anything else is a ValueError
    whose message says why. A page deleted since it was shown stays listed, so the view draws its
    placeholder and the rest still open; only a list with no page left is refused. The id is the
    first 16 hex characters of the sha256 of the sorted resolved paths, so the same pages always
    get the same ticket.
    """
    paths: list[Path] = []
    gone: list[str] = []
    for one in files:
        path = Path(one).expanduser()
        if not path.is_absolute():
            raise ValueError(f"{one} is not an absolute path")
        real = path.resolve()
        refused = _not_listable(real) or (_not_a_page(real) if real.exists() else None)
        if refused:
            raise ValueError(refused)
        if not real.exists():
            gone.append(f"{real} is not a file that exists")
        paths.append(real)
    if not paths:
        raise ValueError("an ad-hoc view needs at least one file")
    if len(gone) == len(paths):
        raise ValueError(gone[0])
    ident = _adhoc_id(paths)
    folder = canvases.ROOT() / ADHOC_DIR
    folder.mkdir(parents=True, exist_ok=True)
    record = {"files": sorted({str(p) for p in paths}), "project": project, "created": utc_now_iso()}
    _write_atomically(folder / f"{ident}.json", json.dumps(record, ensure_ascii=False, indent=2))
    return f"adhoc-{ident}.{_mac('adhoc:' + ident)}"


@dataclass(frozen=True)
class Scope:
    """What one verified ticket opens."""

    ticket: str
    project: int | None
    #: A saved canvas, for a canvas ticket.
    canvas: canvases.Canvas | None = None
    #: The listed files (resolved, absolute) and their common folder, for an ad-hoc ticket.
    files: tuple[Path, ...] = ()
    parent: Path | None = None
    adhoc_id: str | None = None


def _project(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def scope(ticket: str) -> Scope | None:
    """The scope a ticket opens, or None for anything forged, malformed or no longer there.

    The shape is checked first (so nothing but ASCII reaches `compare_digest`, which raises on a
    `str` that is not), then the MAC, and only then is the canvas or record it names read.
    """
    match = _TICKET.fullmatch(ticket or "")
    if not match:
        return None
    name, mac = match.groups()
    given = mac.encode("ascii")
    if hmac.compare_digest(given, _mac("canvas:" + name).encode("ascii")):
        try:
            canvas = canvases.load(name)
        except canvases.CanvasMissing:
            return None
        return Scope(ticket, _project(canvas.index.get("project")), canvas=canvas)
    hit = _ADHOC.fullmatch(name)
    if not hit or not hmac.compare_digest(given, _mac("adhoc:" + hit.group(1)).encode("ascii")):
        return None
    try:
        record = json.loads(
            (canvases.ROOT() / ADHOC_DIR / f"{hit.group(1)}.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    listed = record.get("files") if isinstance(record, dict) else None
    files = tuple(Path(f) for f in listed or [] if isinstance(f, str) and Path(f).is_absolute())
    if not files or _adhoc_id(files) != hit.group(1):
        # The id is the hash of the list, and the MAC signs the id, so a record edited to list
        # other files no longer matches the ticket that names it.
        return None
    parent = Path(os.path.commonpath([str(f.parent) for f in files]))
    return Scope(ticket, _project(record.get("project")), files=files, parent=parent, adhoc_id=hit.group(1))


def _relative(rel: str) -> str | None:
    """A relative path that only names a file: no absolute path, `..`, `.`, empty segment,
    backslash or NUL. Or None."""
    if not rel or "\\" in rel or "\x00" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return rel


def _clean(rel: str) -> str | None:
    """`_relative`, and no dot-names anywhere: a canvas folder may be a git checkout, and
    `.git/config` is not an asset."""
    clean = _relative(rel)
    if clean is None or any(part.startswith(".") for part in clean.split("/")):
        return None
    return clean


def within(where: Scope, rel: str) -> Path | None:
    """The file `rel` names inside a scope, resolved, or None if the scope does not hold it."""
    if where.canvas is not None:
        clean = _clean(rel)
        target = canvases.safe_path(where.canvas, clean) if clean is not None else None
        return target if target is not None and target.is_file() else None
    # Ad-hoc. Folders may be dotted, because designs live in `<project>/.kith/screens/` and two
    # listed files can share a parent above it; which folders are open is decided below, by the
    # listed files themselves.
    clean = _relative(rel)
    if clean is None or where.parent is None:
        return None
    # An exact listed file, named by its path under the files' common folder.
    for listed in where.files:
        if listed.relative_to(where.parent).as_posix() == clean:
            try:
                real = listed.resolve(strict=True)
            except OSError:
                return None
            # Checked again here, so a record written before these rules cannot serve other files.
            return listed if real == listed and _not_a_page(listed) is None else None
    # A page or an asset beside a listed page (F3): a sibling a `<dc-import>` fetches. Below its
    # folder too (a font in `fonts/`) where that folder opens what is below it (I3). Only by a
    # listed file that is still a page, so an old record naming something else opens no folder.
    # Any listed page's folder that grants it will do (I2): two listed pages can share a parent
    # above a dotted folder one of them is in.
    asked = where.parent / clean
    for listed in where.files:
        home = listed.parent
        if not asked.is_relative_to(home) or _not_a_page(listed) is not None:
            continue
        below = asked.relative_to(home).parts
        # No dot-name below the folder (`.env`, `.git/`).
        if any(part.startswith(".") for part in below):
            continue
        if len(below) > 1 and not _opens_below(home):
            continue
        found = _servable(asked, home, below)
        if found is not None:
            return found
    return None


def _servable(asked: Path, home: Path, below: tuple[str, ...]) -> Path | None:
    """`asked`, below a listed page's folder `home`, if an ad-hoc view may serve it: a file,
    named as the folder spells it, reached through no link (the folders are resolved, so a path
    that resolves elsewhere went through one), in no data folder, and a page or an asset."""
    try:
        real = asked.resolve(strict=True)
    except OSError:
        return None
    if real != asked or not real.is_file() or not _named_as_on_disk(home, below) or _in_data_folder(real):
        return None
    suffix = real.suffix.lower()
    return real if suffix in PAGE_SUFFIXES or suffix in ADHOC_ASSET_SUFFIXES else None


def resolve(ticket: str, rel: str) -> Path | None:
    """The file a frame URL names, or None for a bad ticket or a path the ticket does not open."""
    where = scope(ticket)
    return within(where, rel) if where is not None else None


_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


#: A standalone page that declares no size (F2): a page frame this wide, growing to its content.
ADHOC_PAGE_WIDTH = 1440


def adhoc_index(where: Scope, title: str = "") -> dict:
    """A canvas index for an ad-hoc view: its pages in one row, 80px apart.

    A page that declares its size (`$preview`, `data-k-frame`) is that size, as on a canvas. One
    that declares nothing is not a screen anyone sized: it is a page frame (`expand: "fill"`),
    `ADHOC_PAGE_WIDTH` wide, that grows to its content, and `widens` tells the window it may widen
    the frame once to the page's own width when the content is wider (ruling F2). A saved canvas
    never gets `widens`: its sizes were declared or saved.

    Laid out here rather than through `canvas_layout.add`, which takes the lower-case `.html`
    names a canvas uses; an ad-hoc view shows whatever page was asked for, `.HTM` included.
    """
    index: dict = {
        "v": 3,
        "title": title or "Temporary view",
        "launch": {"view": "canvas"},
        "pages": [],
        "boards": {},
        "order": [],
        "notes": {},
        "project": where.project,
    }
    if where.parent is None:
        return index
    x = 0
    for page in where.files:
        lower = page.name.lower()
        if not lower.endswith(PAGE_SUFFIXES):
            continue
        rel = page.relative_to(where.parent).as_posix()
        try:
            text = page.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        gone = not page.is_file()
        declared = canvas_layout.declared_size(text)
        width, height = declared or (ADHOC_PAGE_WIDTH, canvas_layout.DEFAULT_COMPONENT[1])
        found = _TITLE.search(text)
        named = " ".join(html.unescape(found.group(1)).split()) if found else ""
        stem = page.name[: -len(".dc.html")] if lower.endswith(".dc.html") else page.name.rsplit(".", 1)[0]
        index["boards"][rel] = {"x": x, "y": 0, "w": width, "h": height, "title": named or stem}
        if declared is None:
            index["boards"][rel].update({"expand": "fill", "widens": True})
        if gone:
            # Deleted since it was listed: the pane draws its placeholder in its place.
            index["boards"][rel]["missing"] = True
        index["order"].append(rel)
        x += width + canvas_layout.GAP
    return index


# ---------------------------------------------------------------------------------- documents

#: Things already said in the log once.
_said: set[str] = set()


def _say_once(key: str, message: str) -> None:
    if key not in _said:
        _said.add(key)
        print(f"[kith] canvas: {message}")


def runtime_file(name: str) -> Path | None:
    """A file of the built runtime bundle, or None when it has not been built."""
    path = settings.DC_RUNTIME / name
    return path if path.is_file() else None


def _bridge() -> str:
    path = runtime_file(BRIDGE)
    if path is None:
        _say_once(
            "bridge", f"no {BRIDGE} in {settings.DC_RUNTIME}; frames are served without it until ui/ is built"
        )
        return f"<!-- kith: the canvas bridge is not built (no {BRIDGE}), so this frame cannot report its size or errors -->"
    code = path.read_text(encoding="utf-8", errors="replace")
    # Our own bundle, but a `</script` inside it would end the element early.
    return "<script>" + re.sub(r"</(script)", r"<\\/\1", code, flags=re.I) + "</script>"


def _into_head(text: str, snippet: str) -> str:
    """`snippet` as the first child of `<head>`, making a head if the page has none.

    A head is made after `<html>` or, failing that, after the doctype. Never before the doctype:
    anything ahead of it puts the page in quirks mode.
    """
    # Found in the masked page, so a `<head>` in a comment or a script's string is not taken
    # for the page's; same length, so its index is the index in `text`.
    visible = design_parts.masked(text)
    head = _HEAD.search(visible)
    if head:
        return text[: head.end()] + snippet + text[head.end() :]
    opened = _HTML.search(visible) or _DOCTYPE.search(visible)
    at = opened.end() if opened else 0
    return text[:at] + "<head>" + snippet + "</head>" + text[at:]


def loads_support(text: str) -> bool:
    """Whether the page loads the runtime itself: a `<script src>` ending in `support.js` that is
    not inside a comment."""
    return bool(_LOADS_SUPPORT.search(_COMMENT.sub(lambda m: " " * len(m.group(0)), text)))


def document(path: Path, project: int | None, base: str = "") -> bytes:
    """What a frame is served for `path`.

    HTML gets the bridge as the first child of `<head>`; a plain page (no `<x-dc>`) also gets its
    project's tokens and its `<k-use>` parts expanded. A component that does not load the runtime
    gets `<script src="<base>support.js">` right after the bridge: the checker always runs it, so
    a file that forgot the tag must not pass there and show its raw template here. `base` is the
    ticket URL the frame is served under (relative `./` without one). Anything else is its bytes.
    """
    data = path.read_bytes()
    if path.suffix.lower() not in (".html", ".htm"):
        return data
    text = data.decode("utf-8", errors="replace")
    after_bridge = ""
    if not _COMPONENT.search(text):
        system = design_system.resolve(project)
        parts = {name: part.html for name, part in system.components.items()}
        # Where and what the checker puts, so the canvas and the checker draw the same page.
        text = design_parts.with_tokens(design_parts.expand(text, parts), system.as_dict())
    elif not loads_support(text):
        after_bridge = f'<script src="{html.escape(base or "./", quote=True)}{SUPPORT}"></script>'
    # Last, so it lands ahead of the tokens: the bridge is always the head's first child.
    return _into_head(text, _bridge() + after_bridge).encode("utf-8")


# ---------------------------------------------------------------------------------- the folder


def file_versions(canvas: canvases.Canvas) -> dict[str, str]:
    """`{relative path: "size:mtime_ns"}` for every file in the canvas folder.

    What the window compares to reload one frame rather than all of them. Dot-names are skipped
    (the index's own temp files, a `.git`), symlinked folders are not followed, and a symlinked
    file is listed only if it points inside.
    """
    out: dict[str, str] = {}
    base = canvas.folder
    for root, dirs, names in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            if name.startswith("."):
                continue
            path = Path(root) / name
            rel = path.relative_to(base).as_posix()
            if path.is_symlink() and canvases.safe_path(canvas, rel) is None:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            out[rel] = f"{stat.st_size}:{stat.st_mtime_ns}"
            if len(out) >= MAX_FILES:
                _say_once(
                    f"many:{canvas.slug}", f"{canvas.slug} holds over {MAX_FILES} files; listing the first"
                )
                return out
    return out


# ---------------------------------------------------------------------------------- reports

#: `{slug: {file: {file_version, errors, overflow, height, at}}}`: the last thing the window said
#: about each frame. Each report replaces the one before it for that file, so the window sends a
#: frame's whole state (every error since it loaded), not a delta.
reports: dict[str, dict[str, dict]] = {}
_reports_lock = Lock()


def clean_rel(rel) -> str | None:
    """A frame-relative file name as a report may carry it, or None."""
    return _clean(rel) if isinstance(rel, str) and len(rel) <= 300 else None


def report(slug: str, file: str, file_version: str, errors: list, overflow: bool, height) -> dict:
    """Hold what the window says about one frame, replacing what it said before."""
    cleaned: list[dict] = []
    for one in errors if isinstance(errors, list) else []:
        if not isinstance(one, dict):
            continue
        entry = {"kind": str(one.get("kind") or "error")[:40], "message": str(one.get("message") or "")[:500]}
        if entry not in cleaned:
            cleaned.append(entry)
        if len(cleaned) >= MAX_ERRORS:
            break
    tall = height if isinstance(height, (int, float)) and not isinstance(height, bool) else None
    held = {
        "file_version": str(file_version or "")[:40],
        "errors": cleaned,
        "overflow": bool(overflow),
        "height": None if tall is None else max(0, min(int(tall), 100_000)),
        "at": utc_now_iso(),
    }
    with _reports_lock:
        reports.setdefault(slug, {})[file] = held
    return held


def reports_for(slug: str) -> dict[str, dict]:
    with _reports_lock:
        return {file: dict(held) for file, held in reports.get(slug, {}).items()}

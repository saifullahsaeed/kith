"""What a canvas's screens say and where they lead, read from the files themselves.

A canvas's screens link to each other with plain `<a href="Other.dc.html">`, and Play follows one
link at a time, so nothing showed the whole: which screens a screen leads to, what leads to it,
and which were never linked. This reads it. **Read, never stored**: a map kept in `canvas.json`
would be wrong from the next edit to a file, and the files are small (204 screens parse in under
half a second, once each: a file is parsed again only when its version changes).

A link counts when Play would follow it: a relative `.html` address inside the canvas's folder.
`#id`, `https:`, `mailto:` and a link to the screen itself are left out, and so is one whose
address is a hole (`href="{{row.href}}"`): where it goes is only known once the page runs. A
screen with one of those is remembered as such, because "nothing leads here" cannot be said of a
page that holds a link nobody can read.

The same reading keeps each screen's words (`said`): among two hundred screens the one he wants is
the one with "Reject" on it, whatever it was named.
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
from collections import OrderedDict
from html.parser import HTMLParser
from threading import Lock
from typing import NamedTuple
from urllib.parse import unquote

from kith.services import canvas_frames, canvas_layout, canvases

#: A link's words, for a list of them. The rest of a long row is not needed to know it.
LABEL_MOST = 60
#: The longest `?state#anchor` kept, as the window keeps one.
AT_MOST = 500
#: A page this big is not a screen anyone linked by hand; parsing it would hold the request.
TEXT_MOST = 2_000_000
#: How many files are kept parsed.
KEPT = 4000
#: How much of the line a search matched is given back.
SAID_MOST = 80

_SCHEME = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|[\\/]{2})", re.I)
_PAGE = re.compile(r"\.html?$", re.I)
_PARTS = re.compile(r"^([^?#]*)(\?[^#]*)?(#.*)?$", re.S)
_SPACE = re.compile(r"\s+")

_HOLE = re.compile(r"\{\{.*?\}\}", re.S)
#: A string in a component's script, with a letter in it: what fills the page's holes.
#: Only a backquoted one runs over a line, so an apostrophe in a comment does not take code with it.
_STRING = re.compile(r"""'((?:\\.|[^'\\\n])*)'|"((?:\\.|[^"\\\n])*)"|`((?:\\.|[^`\\])*)`""")
_BEFORE_STOP = re.compile(r" (?=[.,;:!?](?: |$))")
_INSERT = re.compile(r"\$\{[^}]*\}")
#: An address, a class or a key: one lowercase word with code's punctuation in it.
_CODE = re.compile(r"[a-z0-9]*[-_./#:?=&%][-a-z0-9_./#:?=&%]*")

#: Elements whose words are not on the page.
_SILENT = frozenset({"svg", "style", "script", "template", "title"})
#: Elements a line of text runs through; any other ends the line.
_INLINE = frozenset(
    {"a", "b", "bdi", "code", "em", "i", "mark", "small", "span", "strong", "sub", "sup", "u"}
)


class Screen(NamedTuple):
    """One file, read: where it links, whether a link's address is a hole, and its lines of text."""

    links: list[dict]
    holes: bool
    lines: list[str]


class _Page(HTMLParser):
    """Every `<a href>` in a page, with its words, and the page's own. Comments are not markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, str]] = []
        self.text: list[str] = []
        self._logic = False
        self._href: str | None = None
        self._named = ""
        self._words: list[str] = []
        self._quiet = 0

    def handle_starttag(self, tag, attrs) -> None:
        if tag not in _INLINE:
            self.text.append("\n")
        if tag in _SILENT:
            self._quiet += 1
            self._logic = tag == "script" and dict(attrs).get("type") == "text/x-dc"
        if tag != "a":
            return
        self._close()
        given = dict(attrs)
        href = given.get("href") or given.get("xlink:href")
        if href is not None:
            self._href = href.strip()
            self._named = given.get("aria-label") or given.get("title") or ""
            self._words = []

    def handle_startendtag(self, tag, attrs) -> None:
        if tag == "a":
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag) -> None:
        # Two spans side by side are two things said, and often drawn as two lines.
        self.text.append(" " if tag in _INLINE else "\n")
        if tag in _SILENT:
            self._logic = False
            self._quiet = max(0, self._quiet - 1)
        elif tag == "a":
            self._close()

    def handle_data(self, data) -> None:
        if self._logic:
            strings = (
                _INSERT.sub(" ", next(filter(None, one.groups()), "")) for one in _STRING.finditer(data)
            )
            self.text += [f"\n{text}\n" for text in strings if not _CODE.fullmatch(text)]
        if self._quiet:
            return
        # A line ends where an element does, not where the source was wrapped.
        self.text.append(_SPACE.sub(" ", data))
        if self._href is not None:
            self._words.append(data)

    def close(self) -> None:
        super().close()
        self._close()

    def _close(self) -> None:
        if self._href is None:
            return
        said = _SPACE.sub(" ", " ".join(self._words)).strip() or _SPACE.sub(" ", self._named).strip()
        self.found.append((self._href, said))
        self._href = None


def _scan(text: str, file: str) -> Screen:
    """`file`'s text, read. Each link is given once."""
    parser = _Page()
    parser.feed(text[:TEXT_MOST])
    parser.close()
    links: list[dict] = []
    seen: set[tuple[str, str]] = set()
    holes = False
    for href, said in parser.found:
        if "{{" in href:
            holes = True
            continue
        if not href or _SCHEME.match(href):
            continue
        path, query, anchor = _PARTS.match(href).groups()  # type: ignore[union-attr]
        if not _PAGE.search(path):
            continue
        # `/x.html` is the canvas's root, as the window reads it (`protocol.normalise`).
        joined = path.lstrip("/") if path.startswith("/") else posixpath.join(posixpath.dirname(file), path)
        to = posixpath.normpath(unquote(joined))
        if to.startswith("..") or "\\" in to or "\0" in to:
            continue
        at = ((query or "") + (anchor or ""))[:AT_MOST]
        at = "" if at in ("?", "#") else at
        if (to == file and not at) or (to, at) in seen:
            continue
        seen.add((to, at))
        one = {"to": to, "label": said[:LABEL_MOST]}
        if at:
            one["at"] = at
        links.append(one)
    lines = [_SPACE.sub(" ", _HOLE.sub(" ", line)).strip() for line in "".join(parser.text).split("\n")]
    lines = [_BEFORE_STOP.sub("", line) for line in lines]
    return Screen(links, holes, [line for line in lines if any(map(str.isalnum, line))])


def links_in(text: str, file: str) -> list[dict]:
    """`[{to, label, at?}]`: what Play would follow from `file`. `at` is `?state#anchor`."""
    return _scan(text, file).links


_parsed: OrderedDict[tuple[str, str, str], Screen] = OrderedDict()
_lock = Lock()


def _read(canvas: canvases.Canvas) -> dict[str, Screen]:
    """Every screen on the canvas whose file is there, scanned."""
    versions = canvas_frames.file_versions(canvas)
    out: dict[str, Screen] = {}
    for file in _order(canvas.index):
        version = versions.get(file)
        path = canvases.safe_path(canvas, file) if version else None
        if version is None or path is None:
            continue
        key = (canvas.slug, file, version)
        with _lock:
            held = _parsed.get(key)
            if held is not None:
                _parsed.move_to_end(key)
        if held is None:
            try:
                held = _scan(path.read_text(encoding="utf-8", errors="replace"), file)
            except OSError:
                continue
            with _lock:
                _parsed[key] = held
                while len(_parsed) > KEPT:
                    _parsed.popitem(last=False)
        out[file] = held
    return out


def _order(index: dict) -> list[str]:
    boards = index.get("boards") or {}
    listed = [file for file in index.get("order") or [] if file in boards]
    return listed + [file for file in boards if file not in set(listed)]


def links_of(canvas: canvases.Canvas) -> dict[str, list[dict]]:
    """`{file: [{to, label, at?}]}` for the screens on the canvas that link anywhere."""
    return {file: screen.links for file, screen in _read(canvas).items() if screen.links}


def _plain(text: str) -> str:
    """As it is searched: without case or accents, and the length it was unless it holds a ligature."""
    bare = (char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))
    return "".join(bare).lower()


def said(canvas: canvases.Canvas, query: str) -> dict[str, str]:
    """`{file: line}`: the screens with `query` on them, and the first line of each that has it.

    The words as typed, in that order: a name is a few words to pick from, but a screen holds
    hundreds, and any two of them are on most screens. A component's own strings count, since they
    are what the page shows in its holes; nobody can tell from here which of them it is showing.
    """
    wanted = " ".join(_plain(query).split())
    out: dict[str, str] = {}
    if not wanted:
        return out
    for file, screen in _read(canvas).items():
        for line in screen.lines:
            at = _plain(line).find(wanted)
            if at < 0:
                continue
            start = max(0, min(at - SAID_MOST // 3, len(line) - SAID_MOST))
            out[file] = ("…" if start else "") + line[start : start + SAID_MOST].strip()
            break
    return out


def flow(canvas: canvases.Canvas) -> dict:
    """What is wrong with the way the screens link, and only that: `{}` when nothing is.

    - `broken`: links to a page that is not on the canvas, which Play cannot follow.
    - `no_way_in`: screens nothing links to. Not a page's first screen, which is where it starts.
    - `no_way_out`: screens with no link at all.

    The last two are said only of a page that is a flow (at least half its screens link to
    another): four directions side by side link nowhere, and that is not a fault in any of them.
    """
    index = canvas.index
    boards = index.get("boards") or {}
    scanned = _read(canvas)
    broken: list[dict] = []
    reached: set[str] = set()
    leads: set[str] = set()
    for file, screen in scanned.items():
        for link in screen.links:
            to = link["to"]
            if to not in boards:
                one = {"file": file, "to": to}
                if one not in broken:
                    broken.append(one)
            elif to != file:
                reached.add(to)
                leads.add(file)
    pages: dict[str | None, list[str]] = {}
    for file in _order(index):
        if file in scanned:
            pages.setdefault(canvas_layout.page_of(index, boards[file]), []).append(file)
    no_way_in: list[str] = []
    no_way_out: list[str] = []
    for files in pages.values():
        if len(files) < 2 or sum(file in leads for file in files) * 2 < len(files):
            continue
        if not any(scanned[file].holes for file in files):
            no_way_in += [file for file in files[1:] if file not in reached]
        no_way_out += [file for file in files if not scanned[file].links and not scanned[file].holes]
    said = {"broken": broken, "no_way_in": no_way_in, "no_way_out": no_way_out}
    return {key: value for key, value in said.items() if value}

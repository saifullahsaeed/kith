"""An HTML file on this Mac, opened in the Browser tab.

Kith writes a page and wants to look at it; `open file:///…/index.html` was refused, because the
browser takes http and https only — and that refusal is right. A tab that may show `file://` is a tab
in which any page can send you to any file by a link, and module scripts and `fetch` do not work
there anyway, so a page would open broken.

So the page is served instead: one small server in this process, on this machine only, that hands
out a page and the files beside it. What keeps it from being more than that:

- **Only `address` opens anything**, and it is called for Kith's own `open`: for a page in a project
  or the workspace, after the same read permission any file asks, for the folder it loads from.
- **An address cannot be guessed.** Each folder has a host of its own with sixteen random digits in
  it, and a request for any other host is answered with nothing.
- **Nobody else may ask.** The browser says who made each request (`Sec-Fetch-Site`, which a page
  cannot set); only the address bar and the page itself are answered, so a website that learned an
  address can neither read it nor link to it.
- **Only the page's folder, only kinds of file a page loads.** Never a name that starts with a dot, a
  key, or a link that leads out. A page loose in the workspace or the home folder brings its
  neighbours and none of the folders beside it.

It only reads, and it is gone when the server stops: `open` the file again and it has a new address.
"""

from __future__ import annotations

import http.server
import re
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from kith.infra import permissions

PAGES = (".html", ".htm", ".xhtml", ".svg")

#: What a page loads, and what each is called. A document, an archive or a database beside a page
#: is not part of it. Said here rather than asked of the machine: `mimetypes` reads the system's own
#: table, and a `.js` called `text/plain` is a module script that does not run.
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".xhtml": "application/xhtml+xml",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".geojson": "application/json",
    ".webmanifest": "application/manifest+json",
    ".gltf": "model/gltf+json",
    ".glb": "model/gltf-binary",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".tsv": "text/tab-separated-values; charset=utf-8",
    ".xml": "application/xml",
    ".glsl": "text/plain; charset=utf-8",
    ".vert": "text/plain; charset=utf-8",
    ".frag": "text/plain; charset=utf-8",
    ".wgsl": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".bmp": "image/bmp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".wasm": "application/wasm",
    ".bin": "application/octet-stream",
    ".obj": "text/plain; charset=utf-8",
    ".mtl": "text/plain; charset=utf-8",
    ".hdr": "application/octet-stream",
    ".ktx2": "image/ktx2",
}


#: How much of a file is read at a time: a video beside a page is not held whole.
CHUNK = 256 * 1024


class NotOpened(Exception):
    """A file that was meant, and why it cannot be shown."""


@dataclass(frozen=True)
class _Folder:
    path: Path
    #: The folders inside it too, or only the files beside the page.
    deep: bool
    host: str


_lock = threading.Lock()
_folders: dict[str, _Folder] = {}
_server: http.server.ThreadingHTTPServer | None = None


def address(said: str) -> str:
    """The address to open for a file on this Mac, or "" when what was said is not one.

    `file://…`, an absolute or `~` path, or a path in the project that ends in a page's name and is
    there. Raises `NotOpened` for a file that was plainly meant and cannot be shown, and whatever
    the permission check raises for one he may not read.
    """
    from kith.infra import workspace

    wanted = said.strip()
    named = _named(wanted)
    if not named:
        return ""
    where, after = named
    page = Path(workspace.resolve(where)).resolve()
    if page.is_dir():
        if not (page / "index.html").is_file():
            raise NotOpened(f"{where} is a folder with no index.html in it. Name the page.")
        page = page / "index.html"
    if not page.is_file():
        raise NotOpened(f"There is no file at {where}.")
    if page.suffix.lower() not in PAGES:
        raise NotOpened(
            f"{page.name} is not a page. `read_file` reads it; `open` shows .html and .svg files."
        )
    folder = page.parent
    root = Path(workspace.root()).resolve()
    if not permissions.in_his_folders(page, root):
        raise NotOpened(
            f"{where} is not in this project or your workspace folder, and only pages there are shown "
            "from their file. `read_file` reads it; to see it, copy it into the project first."
        )
    home = Path.home().resolve()
    deep = not any(one == folder or one.is_relative_to(folder) for one in (root, home))
    # The folder, since that is what a page loads from — but nobody is asked for all of a home
    # folder to see one page in it.
    permissions.require_path("read", folder if deep else page, root)
    held = _hold(folder, deep)
    return f"http://{held.host}:{_port()}/{quote(page.name)}{after}"


def _named(wanted: str) -> tuple[str, str] | None:
    """The path that was meant and what follows it (`?level=2#map`), or None for a web address."""
    from kith.infra import workspace

    if wanted.lower().startswith("file://"):
        at = urlsplit(wanted)
        return unquote(at.path), _after(at.query, at.fragment)
    if "://" in wanted or wanted.startswith("//"):
        return None
    cut = re.split(r"[?#]", wanted, maxsplit=1)[0]
    if wanted.startswith(("/", "~")):
        return cut, wanted[len(cut) :]
    if cut.lower().endswith(PAGES) and Path(workspace.resolve(cut)).is_file():
        return cut, wanted[len(cut) :]
    return None


def _after(query: str, fragment: str) -> str:
    return (f"?{query}" if query else "") + (f"#{fragment}" if fragment else "")


def file_of(url: str) -> Path | None:
    """The file an address made here shows, or None when it was not made here."""
    folder = _folder_of(url)
    if not folder:
        return None
    return _inside(folder, urlsplit(url).path)


def as_file(url: str) -> str:
    """`url` as `file://…` when it was made here — what a saved test can still open tomorrow."""
    held = file_of(url)
    if not held:
        return url
    at = urlsplit(url)
    return held.as_uri() + _after(at.query, at.fragment)


def loads(url: str, paths: list[str]) -> bool:
    """Could the page at `url` be made of any of these files? What says an edit is about it."""
    folder = _folder_of(url)
    if not folder:
        return False
    for one in paths:
        path = Path(one).resolve()
        if path.suffix.lower() in TYPES and (
            path.is_relative_to(folder.path) if folder.deep else path.parent == folder.path
        ):
            return True
    return False


def made_of(paths: list[str]) -> bool:
    """Is any of these files in a folder a page has been opened from? Asked before the browser is."""
    return any(loads(f"http://{one}/", paths) for one in list(_folders))


# --------------------------------------------------------------------------- the server


def _folder_of(url: str) -> _Folder | None:
    return _folders.get((urlsplit(url).hostname or "").lower())


def _hold(path: Path, deep: bool) -> _Folder:
    with _lock:
        for held in _folders.values():
            if held.path == path and held.deep == deep:
                return held
        slug = re.sub(r"[^a-z0-9]+", "-", path.name.lower()).strip("-")[:30] or "page"
        held = _Folder(path, deep, f"{slug}-{secrets.token_hex(8)}.localhost")
        _folders[held.host] = held
        return held


def _port() -> int:
    global _server
    with _lock:
        if _server is None:
            _server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            _server.daemon_threads = True
            threading.Thread(target=_server.serve_forever, name="local-pages", daemon=True).start()
        return int(_server.server_address[1])


def _inside(folder: _Folder, asked: str) -> Path | None:
    """The file in this folder an address names, or None — for a file that is not there and for one
    that is not to be had, alike."""
    try:
        parts = [one for one in unquote(asked, errors="strict").split("/") if one]
        if any(one.startswith(".") or "\0" in one or "\\" in one for one in parts):
            return None
        target = folder.path.joinpath(*parts).resolve()
        if target.is_dir():
            target = (target / "index.html").resolve()
        if not target.is_file() or not target.is_relative_to(folder.path):
            return None
    except (OSError, ValueError):
        return None
    if not folder.deep and target.parent != folder.path:
        return None
    if target.suffix.lower() not in TYPES or permissions.SECRET_FILES.search(str(target)):
        return None
    return target


class _Handler(http.server.BaseHTTPRequestHandler):
    def _answer(self) -> None:
        folder = _folder_of(f"http://{self.headers.get('Host') or ''}/")
        if not folder:
            return self._no(404)
        if self.headers.get("Sec-Fetch-Site") not in ("none", "same-origin"):
            return self._no(403)
        target = _inside(folder, re.split(r"[?#]", self.path, maxsplit=1)[0])
        if not target:
            return self._no(404)
        try:
            with target.open("rb") as source:
                size = target.stat().st_size
                first, last = self._range(size)
                self.send_response(206 if first or last < size - 1 else 200)
                self.send_header("Content-Type", TYPES[target.suffix.lower()])
                self.send_header("Content-Length", str(last - first + 1))
                self.send_header("Accept-Ranges", "bytes")
                if first or last < size - 1:
                    self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
                self._rules()
                if self.command == "HEAD":
                    return
                source.seek(first)
                left = last - first + 1
                while left > 0 and (chunk := source.read(min(left, CHUNK))):
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except OSError:
            return  # the file went, or the page stopped listening

    #: What the server calls for each kind of request. Any other is refused by it.
    do_GET = do_HEAD = _answer

    def _range(self, size: int) -> tuple[int, int]:
        """The bytes asked for — all of them, unless the request names one plain stretch."""
        wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if not wanted or not (wanted[1] or wanted[2]) or not size:
            return 0, size - 1
        if not wanted[1]:
            return max(0, size - int(wanted[2])), size - 1
        first = int(wanted[1])
        last = min(size - 1, int(wanted[2])) if wanted[2] else size - 1
        return (first, last) if first <= last else (0, size - 1)

    def _no(self, status: int) -> None:
        said = b"Not here."
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(said)))
        self._rules()
        if self.command != "HEAD":
            self.wfile.write(said)

    def _rules(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")  # the address stays between these two
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()

    def log_message(self, format: str, *args) -> None:
        """Nothing: the browser keeps its own list of requests, and the server's log is Kith's."""

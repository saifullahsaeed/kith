"""Canvases: a titled folder of artboards, and the index that lays them out.

A design used to be a file somebody opened. A canvas is the thing itself: `<workspace>/canvases/
<slug>/` holds `canvas.json` (the index — pages, where each artboard sits, the notes) and the
artboard files beside it, so the folder can be zipped, committed or handed over whole.

This module is only the store. It decides three things everything else leans on:

- **A title always lands on one folder.** The slug is made from the title, a different title that
  would take the same slug gets `-2`, `-3`, and the same title again — in any case — opens what
  is already there rather than making a second one.
- **Two writers never silently overwrite each other.** He drags an artboard while Kith adds
  three: the index carries a version (`<size>:<mtime_ns>` of the file), a save against a stale
  version is refused, and `update` re-reads and re-applies once so both changes survive.
- **A path never leaves the folder.** Frames ask for files by relative path; `safe_path` is the
  one place that decides whether a path is inside, symlinks included.

The workspace root comes from `configured_root()`, which the test suite redirects.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from kith.infra.db.support import utc_now_iso
from kith.infra.workspace.paths import configured_root

INDEX = "canvas.json"
CURRENT = ".current.json"
SLUG_MAX = 60
#: What a slug can be. `load` checks it, so a slug from a request can never name a path.
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

#: Guards "is the version still ours, then replace" and slug choice, which are each a read
#: followed by a write. It covers writers inside this process, which is every writer there is
#: (the tool, the interface's drag, the watcher); another process editing the file is caught by
#: the version check alone.
_lock = RLock()


class CanvasMissing(LookupError):
    """No canvas by that slug, or its index is unreadable."""


class CanvasConflict(RuntimeError):
    """The index changed on disk since it was read."""


@dataclass
class Canvas:
    slug: str
    folder: Path
    index: dict
    #: `<size>:<mtime_ns>` of `canvas.json` as it was read.
    version: str


def ROOT() -> Path:
    return configured_root() / "canvases"


def _version_of(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _read_index(folder: Path) -> dict | None:
    """The folder's index, or None when it is not a canvas (no file, bad JSON, wrong shape)."""
    try:
        data = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_atomically(path: Path, text: str) -> None:
    """Temp file in the same folder, then `os.replace`: a reader sees all of it or none."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp, path)
    except BaseException:
        # `temp` is a file mkstemp just made in `path.parent`, so it is absolute and ours.
        temp_path = Path(temp)
        if temp_path.is_absolute() and temp_path.parent == path.parent:
            temp_path.unlink(missing_ok=True)
        raise


def _title_key(title: str) -> str:
    return title.strip().casefold()


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:SLUG_MAX].strip("-")
    return slug or "canvas"


def slug_of(title: str) -> str:
    """The folder name a title gets: its Latin letters and digits, or `canvas` if it has none.

    A different title that would land on a taken name gets `-2`, `-3`, …; the same title gets
    the name it already has. A title with no Latin letters ("لوحة التصميم") therefore gets a
    stable `canvas-<n>` rather than an empty or random name.
    """
    base = _slugify(title)
    with _lock:
        n = 1
        while True:
            suffix = "" if n == 1 else f"-{n}"
            candidate = base[: SLUG_MAX - len(suffix)].strip("-") + suffix
            folder = ROOT() / candidate
            if not folder.exists():
                return candidate
            index = _read_index(folder)
            if index is not None and _title_key(str(index.get("title", ""))) == _title_key(title):
                return candidate
            n += 1


def load(slug: str) -> Canvas:
    if not _SLUG.fullmatch(slug or ""):
        raise CanvasMissing(slug)
    folder = ROOT() / slug
    # The version is taken BEFORE the content. A writer that lands between the two leaves us
    # holding newer content labelled with an older version, so our later save is refused (a
    # spurious conflict, retried) rather than passing the check over a change we never read.
    # The other order labels old content with the new version: a lost update. External
    # writers don't take the lock, so the order matters even with it.
    with _lock:
        try:
            version = _version_of(folder / INDEX)
        except OSError as error:
            raise CanvasMissing(slug) from error
        index = _read_index(folder)
    if index is None:
        raise CanvasMissing(slug)
    return Canvas(slug, folder, index, version)


def open_or_create(title: str, project: int | None = None) -> Canvas:
    """The canvas with this title (any case), made if there is not one yet."""
    key = _title_key(title)
    with _lock:
        root = ROOT()
        if root.is_dir():
            for folder in sorted(root.iterdir()):
                if folder.name.startswith(".") or not folder.is_dir():
                    continue
                index = _read_index(folder)
                if index is not None and _title_key(str(index.get("title", ""))) == key:
                    return load(folder.name)
        slug = slug_of(title)
        folder = root / slug
        # A stray folder with no index (something else's) is not a canvas; build into it.
        folder.mkdir(parents=True, exist_ok=True)
        now = utc_now_iso()
        index = {
            "v": 3,
            "title": title,
            "launch": {"view": "canvas"},
            "pages": [],
            "boards": {},
            "order": [],
            "notes": {},
            "project": project,
            "created": now,
            "updated": now,
        }
        _write_atomically(folder / INDEX, json.dumps(index, ensure_ascii=False, indent=2))
        return load(slug)


def list_all() -> list[dict]:
    """Every canvas, newest `updated` first."""
    rows = []
    root = ROOT()
    if not root.is_dir():
        return rows
    for folder in root.iterdir():
        if folder.name.startswith(".") or not folder.is_dir():
            continue
        index = _read_index(folder)
        if index is None:
            continue
        boards = index.get("boards")
        rows.append(
            {
                "slug": folder.name,
                "title": str(index.get("title", folder.name)),
                "artboards": len(boards) if isinstance(boards, dict) else 0,
                "updated": str(index.get("updated", "")),
            }
        )
    rows.sort(key=lambda row: (row["updated"], row["slug"]), reverse=True)
    return rows


def save(canvas: Canvas, index: dict) -> Canvas:
    """Write `index` over the one `canvas` was read from, if nobody has written since."""
    path = canvas.folder / INDEX
    with _lock:
        try:
            current = _version_of(path)
        except OSError as error:
            raise CanvasMissing(canvas.slug) from error
        if current != canvas.version:
            raise CanvasConflict(canvas.slug)
        stamped = {**index, "updated": utc_now_iso()}
        _write_atomically(path, json.dumps(stamped, ensure_ascii=False, indent=2))
        return Canvas(canvas.slug, canvas.folder, stamped, _version_of(path))


def update(slug: str, change: Callable[[dict], dict]) -> Canvas:
    """Load, apply `change`, save; on a conflict re-read and re-apply once, then give up."""
    canvas = load(slug)
    try:
        return save(canvas, change(canvas.index))
    except CanvasConflict:
        canvas = load(slug)
        return save(canvas, change(canvas.index))


def _read_current() -> dict:
    try:
        data = json.loads((ROOT() / CURRENT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def current(conversation: str) -> str | None:
    """The canvas this conversation last opened."""
    slug = _read_current().get(conversation)
    return slug if isinstance(slug, str) else None


def set_current(conversation: str, slug: str) -> None:
    with _lock:
        root = ROOT()
        root.mkdir(parents=True, exist_ok=True)
        _write_atomically(root / CURRENT, json.dumps({**_read_current(), conversation: slug}, indent=2))


def safe_path(canvas: Canvas, rel: str) -> Path | None:
    """`rel` inside the canvas folder, resolved — or None if it is anywhere else.

    Both sides are resolved before comparing, so `..`, an absolute path, and a symlink inside
    the folder that points out all fail the same test. The folder itself is not a file.
    """
    try:
        base = canvas.folder.resolve()
        target = (base / rel).resolve()
    except (OSError, ValueError):
        return None
    if target == base or not target.is_relative_to(base):
        return None
    return target

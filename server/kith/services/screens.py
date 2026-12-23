"""Screens changed since anyone opened them.

One of the checks `services/finishing` asks, and the one place that says which files a look was a
look at. A screen is **unseen** from the moment it is changed until a picture that shows it reaches
him; reading the page as text, or opening it and not looking, is not that.

**How a look is matched to files.** Whoever took the picture says what it knows, and
:func:`looked` works out the rest and writes the answer down, so nothing here asks the disk or the
page about a look afterwards:

* the files the page itself names. A development build keeps where each element was written; the
  shell collects that for everything in the picture (`drawnBy` in `desktop/src/web/page-scripts.ts`),
  so a closed dialog or a section below the fold is not in it and is still unseen;
* the page's own file, when it was opened from one or is served under its own name;
* what no page ever names: the stylesheets and the `index.html` of the app that was looked at;
* what he says it shows (`files` on the look), for a page that names nothing: a production build, a
  template a server filled in. Only files on the unseen list count, or one look could be said to
  show anything;
* for a picture he opened by its path (:func:`opened`), the drawing it is named after; and when it
  is named after none, a screenshot from a script of his own, every app screen changed before it was
  taken. Nothing says which page that one is of.

**An agent's unseen screens become its handler's** (:func:`hand_up`), under the paths they have in
the handler's folder. Until its branch is merged the handler's own copy still has the old screen, so
a look at that copy is not a look at the agent's work.

**In doubt it says nothing.** A check that is wrong once is argued with ever after. So a file that
draws nothing, was deleted or was written to try something is never asked about, a model that
cannot see pictures is not asked to look, and where two files could be meant by a stylesheet's look
both are taken as seen.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

from kith.domain import screen_files
from kith.domain.finishing import Hold
from kith.infra.workspace import worktrees
from kith.infra.workspace.git import in_project, project_of
from kith.services import evidence

#: The most files one look is recorded with. A page of a large app is drawn by dozens.
MAX_FILES = 200
#: The most files a hold names before it counts the rest.
MAX_NAMED = 8

#: The page an app is put in. No element on it was written there, so nothing ever names it.
_SHELLS = frozenset({"index.html", "app.html"})
#: A file that can be the page at an address by itself.
_PAGES = (".html", ".htm")
#: What makes a package an app that is opened by itself, rather than a part of one that is.
_SERVED = ("index.html", "public/index.html", "next.config.js", "next.config.mjs", "next.config.ts")

#: Another drawing mounted in this one: `<dc-import name="legal">` is `legal.dc.html` beside it.
_PART = re.compile(r"""<dc-import\b[^>]*\bname\s*=\s*["']([\w./-]+)["']""")
#: Folders of pictures an app is made with, which are not pictures of it.
_ASSETS = frozenset({"public", "static", "assets", "images", "img", "icons"})

#: Any sign that a script file writes markup: a closing tag, a self-closed one, or the call itself.
#: A `.tsx` with none of them is a hook, a type or a list of settings, and no page can show it.
_MARKUP = re.compile(r"</|/>|\bcreateElement\b")


@dataclass(frozen=True)
class _Change:
    """One screen file this conversation changed, as its last edit left it."""

    #: The path this conversation knows it by.
    path: str
    #: Where it can be read now.
    file: Path
    #: The id of the last edit, and of the last look that covered it: 0 when there was none.
    edited: int
    seen: int
    #: When the last edit was, as the record has it.
    at: str
    #: The agent whose work it is, and its own copy of the file, when an agent handed it up.
    agent: str = ""
    copy: str = ""

    @property
    def merged(self) -> bool:
        """Whether the change is in this conversation's own folder: always, unless an agent made it."""
        return self.file == Path(self.path)

    @property
    def unseen(self) -> bool:
        return self.edited > self.seen


def unseen(conversation_id: str) -> list[str]:
    """Absolute paths of changed screen files that no look has covered since, oldest edit first."""
    return [one.path for one in _waiting(conversation_id)]


def looks_since_edit(conversation_id: str) -> list[dict]:
    """The look events after the last edit of any screen, oldest first; none when none was changed."""
    last = 0
    for one in evidence.all_of(conversation_id, "edit"):
        if any(_is_asked_about(path) for path in one.get("paths") or []):
            last = one["id"]
    return evidence.all_of(conversation_id, "look", after=last) if last else []


def hold(conversation_id: str) -> Hold | None:
    """The hold on this conversation, or None when there is nothing to say."""
    waiting = _waiting(conversation_id)
    if not waiting or not _sees():
        return None
    count = len(waiting)
    names = _listed(waiting)
    what = "1 screen file" if count == 1 else f"{count} screen files"
    boards = [one for one in waiting if screen_files.is_artboard(one.path)]
    settle = []
    if len(boards) < count:
        settle.append(
            "Open the page each is on in the app and `look`; when a page does not say which files "
            "drew it, name the ones it shows in the look's `files`."
        )
    if boards:
        settle.append(
            "For a drawing on a canvas, run the designing-a-screen skill's check_design.py on it and "
            "open its picture with `read_file`."
        )
    return Hold(
        key="screens",
        said=f"{what} changed, and no picture of {'it' if count == 1 else 'them'} was looked at since: "
        f"{names}. {' '.join(settle)}",
        about=_about(conversation_id, waiting),
        blocks=True,
        report=f"Changed and never looked at, so nobody has seen {'it' if count == 1 else 'them'} yet: "
        f"{names}.",
    )


def looked(
    conversation_id: str,
    url: str,
    *,
    pictures: Iterable[str] = (),
    drawn_by: Iterable[str] = (),
    page: str = "",
    sizes: Iterable[str] = (),
    shows: Iterable[str] = (),
    unnamed: bool = False,
) -> str:
    """Record that a picture reached him, with the files it shows. Returns what to tell him, or "".

    ``drawn_by`` is what the page says drew it, ``unnamed`` that it could not say all of it, ``page``
    the file it was opened from, ``shows`` what he says it shows. Call it only for a picture he was
    really given.
    """
    if not conversation_id:
        return ""
    changes = _changes(conversation_id)
    drawn = [_bare(one) for one in drawn_by]
    old = {_key(one.path) for one in changes if not one.merged}
    here = [one for one in drawn if _on_this_disk(one) and _key(one) not in old]
    shown = [one for one in changes if any(_is(name, one) for name in drawn)]
    named, wrong = _named(shows, changes)
    if page:
        shown += _on_page(Path(page), changes)
        here.append(page)
    # A dev server names the stylesheets of a page even when no component drew it.
    silent = all(map(screen_files.is_style, [*drawn, *here, *(one.path for one in named)]))
    served = _served_as(url, changes) if silent and _is_local(url) else []
    shown += served
    apps = _apps_of([*map(Path, here), *(one.file for one in [*shown, *named])])
    apps |= _apps_rooted_at(drawn, changes)
    shown += named + [one for one in changes if _comes_with(one, apps)]

    evidence.note(
        conversation_id,
        "look",
        {
            "url": url,
            "pictures": list(pictures),
            "files": list(dict.fromkeys([*(one.path for one in shown), *here]))[:MAX_FILES],
            "sizes": [one for one in sizes if one],
        },
    )
    if wrong:
        return wrong
    # An agent's file by a name that is as true of the handler's own old one.
    either = [
        one
        for one in changes
        if one.unseen and not one.merged and one not in shown and any(_ends_as(name, one) for name in drawn)
    ]
    if either:
        return (
            "This page does not say which copy of its files drew it. If it is the agent's, look with "
            f"`files` naming what it shows: {_listed(either)}."
        )
    # At an address that is a page of its own, the other pages are at other addresses. What may still
    # be on it is what a build put there.
    pages = [
        one
        for one in changes
        if one.unseen
        and one not in shown
        and not screen_files.is_artboard(one.path)
        and not (served and one.file.suffix.lower() in _PAGES)
    ]
    if pages and (unnamed or silent) and _is_local(url):
        return (
            f"This page does not say {'which files' if silent else 'every file that'} drew it. If it "
            f"shows a screen you changed, look with `files` naming it: {_listed(pages)}."
        )
    return ""


def opened(conversation_id: str, pictures: Iterable[str]) -> None:
    """Record pictures he was shown from their files as looks at what they show, when they do."""
    for picture in pictures:
        file = Path(picture)
        waiting = [one for one in _waiting(conversation_id) if _made_since(file, one)]
        shown = _pictured(file, waiting)
        if shown:
            files = list(dict.fromkeys(one.path for one in shown))
            detail = {"url": "", "pictures": [str(file)], "files": files, "sizes": []}
            evidence.note(conversation_id, "look", detail)


# --------------------------------------------------------------------------- #
# What was changed, and whether it was seen
# --------------------------------------------------------------------------- #


def _waiting(conversation_id: str) -> list[_Change]:
    return [one for one in _changes(conversation_id) if one.unseen]


def _changes(conversation_id: str) -> list[_Change]:
    """Every screen file changed here that is still there, in the order they were last changed."""
    edits: dict[str, _Change] = {}
    looks: dict[str, int] = {}
    key = cache(_key)  # a long conversation names the same few files in hundreds of looks
    for one in evidence.all_of(conversation_id, "edit", "look"):
        if one["kind"] == "look":
            looks.update({key(path): one["id"] for path in one.get("files") or []})
            continue
        for path in one.get("paths") or []:
            if not _is_asked_about(path):
                continue
            held = (one.get("copies") or {}).get(path) or {}
            file = _where(path, **held)
            if file is None:
                continue  # an agent's work that was thrown away, so what came before it stands
            edits.pop(key(path), None)
            edits[key(path)] = _Change(
                path, file, one["id"], 0, one["at"], str(one.get("agent") or ""), str(held.get("copy") or "")
            )
    return [replace(one, seen=looks.get(same, 0)) for same, one in edits.items() if _draws(one.file)]


def _where(path: str, copy: str = "", was: str = "") -> Path | None:
    """Where a changed file can be read. For one an agent changed in a copy of its own: the handler's
    folder once it is merged, the copy until then, and nowhere when the copy is gone unmerged.

    Merged is asked of the content, not of git: a branch can be merged, squashed, picked from or
    copied over, and in each of them the file stops being ``was``, what the agent began from.
    """
    here = Path(path)
    if not copy or (here.is_file() and (not was or worktrees.blob_of(here) != was)):
        return here
    return Path(copy) if Path(copy).is_file() else None


def _is_asked_about(path: str) -> bool:
    """A file that draws a screen, and is not in the folder for things written to try something."""
    return screen_files.is_screen(in_project(path)) and ".kith/scratch/" not in Path(path).as_posix()


def _draws(file: Path) -> bool:
    """Whether the file is there and has anything in it to see."""
    try:
        if file.suffix.lower() not in (".tsx", ".jsx"):
            return file.is_file()
        return bool(_MARKUP.search(file.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


def _about(conversation_id: str, waiting: list[_Change]) -> str:
    """What the hold is about: each unseen file with the look it was last seen in.

    The look's id is what makes "seen, then changed again" a new fact while a third edit in a row is
    not one. And when everything here has been said already — told of two, he opened one — it is the
    same thing as last time, so it answers with the words it was said under.
    """
    now = sorted(f"{one.path}@{one.seen}" for one in waiting)
    said = [
        str(one.get("about"))
        for one in evidence.all_of(conversation_id, "held")
        if one.get("key") == "screens"
    ]
    if said and set(now) <= {line for about in said for line in about.split("\n")}:
        return said[-1]
    return "\n".join(now)


def _sees() -> bool:
    """Whether the model can be shown a picture at all."""
    from kith.config import model_capabilities

    try:
        return bool(model_capabilities().get("images"))
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# An agent's screens, handed to whoever started it
# --------------------------------------------------------------------------- #


def hand_up(agent: dict) -> None:
    """Put what an agent changed and never looked at in its handler's record, when it reports.

    As an edit of the handler's own, so the handler's list cannot finish on it either. ``agent`` is
    the agent's row. What was handed up before and has been looked at by the agent since is settled
    there too, and nothing is handed up twice: a second report is not a second change.
    """
    mine, handler = str(agent["id"]), str(agent.get("parent_id") or "")
    if not handler:
        return
    name = str(agent.get("agent_name") or "agent")
    sources = [line for line in str(agent.get("agent_source") or "").splitlines() if line.strip()]
    copy = Path(str(agent.get("agent_worktree") or "")) if agent.get("agent_branch") and sources else None

    def home(path: str | Path) -> str:
        return str(worktrees.home_of(path, copy, Path(sources[-1]))) if copy else str(path)

    changes = [one for one in _changes(mine) if one.merged]
    before = [one for one in evidence.all_of(handler, "edit") if one.get("agent") == mine]
    told = max((int(one.get("upto") or 0) for one in before), default=0)
    due = []
    copies: dict[str, dict] = {}
    for one in changes:
        if not one.unseen or one.edited <= told:
            continue
        if copy:
            was = worktrees.blob_at(copy, str(agent.get("agent_base") or ""), one.file)
            if was and was == worktrees.blob_of(one.file):
                continue  # put back as it was, so there is nothing to see
            copies[home(one.path)] = {"copy": one.path, "was": was}
        due.append(one)
    if due:
        keys = {_key(one.path) for one in due}
        lines = sum(
            int(one.get("lines") or 0)
            for one in evidence.all_of(mine, "edit", after=told)
            if any(_key(path) in keys for path in one.get("paths") or [])
        )
        evidence.note(
            handler,
            "edit",
            {
                "paths": [home(one.path) for one in due],
                "lines": lines,
                "by": name,
                "agent": mine,
                "upto": max(one.edited for one in due),
                "copies": copies,
            },
        )

    seen = {_key(home(one.path)): one.seen for one in changes if not one.unseen}
    done = [one for one in _waiting(handler) if one.agent == mine and _key(one.path) in seen]
    if done:
        ids = {seen[_key(one.path)] for one in done}
        looks = [one for one in evidence.all_of(mine, "look") if one["id"] in ids]
        evidence.note(
            handler,
            "look",
            {
                "url": looks[-1].get("url", "") if looks else "",
                "pictures": [picture for one in looks for picture in one.get("pictures") or []],
                "files": [one.path for one in done],
                "sizes": [],
                "by": name,
            },
        )


# --------------------------------------------------------------------------- #
# Which files a look is a look at
# --------------------------------------------------------------------------- #


def _key(path: str | Path) -> str:
    """One spelling for one file. A dev server says the path with its links resolved, a tool says it
    as it was asked for, and on a Mac either may differ from the disk in case."""
    return os.path.realpath(path).casefold()


def _bare(name: str) -> str:
    """A name without the query a dev server puts on it, or the line he may have copied with it."""
    return re.sub(r"(:\d+)+$", "", str(name).split("?", 1)[0].strip())


def _on_this_disk(name: str) -> bool:
    return os.path.isabs(name) and os.path.isfile(name)


def _is(name: str, change: _Change) -> bool:
    """Whether a file a page names is this one.

    A path that is on this disk is that file and no other: the same screen in another checkout is
    another version of it. One that is not (`/src/pages/Logs.tsx`, from the root of the app; a path
    inside a container) is this file when they end alike, folder and name.
    """
    if _on_this_disk(name):
        return _key(name) in (_key(change.file), _key(change.copy or change.file))
    return change.merged and _ends_as(name, change)


def _ends_as(name: str, change: _Change) -> bool:
    return not _on_this_disk(name) and _ends_alike(name, change.file, 2)


def _ends_alike(name: str, file: Path, at_least: int) -> bool:
    theirs = [one.casefold() for one in Path(name).parts if one not in ("/", ".")]
    ours = [one.casefold() for one in file.parts]
    count = 0
    while count < min(len(theirs), len(ours)) and theirs[-1 - count] == ours[-1 - count]:
        count += 1
    return bool(theirs) and count >= min(at_least, len(theirs))


def _named(shows: Iterable[str], changes: list[_Change]) -> tuple[list[_Change], str]:
    """The changed files he says a picture shows, and what to tell him about a name that is none."""
    found: list[_Change] = []
    wrong: list[str] = []
    for said in shows:
        name = _bare(said)
        if not name:
            continue
        alike = [
            one
            for one in changes
            if (_key(name) == _key(one.file) if _on_this_disk(name) else _ends_alike(name, one.file, 99))
        ]
        if len(alike) == 1:
            found += alike
        elif alike:
            wrong.append(f"`{name}` could be {len(alike)} of the files you changed: say more of its path.")
        else:
            wrong.append(f"`{name}` was not counted: it is not a screen file you changed.")
    return found, " ".join(wrong)


def _on_page(page: Path, changes: list[_Change]) -> list[_Change]:
    """The changed files a page drawn from its file shows: itself, the parts it is made of, and the
    files beside it that any of them names."""
    parts: dict[str, str] = {}
    left = [page]
    while left and len(parts) < MAX_FILES:
        file = left.pop()
        if _key(file) in parts:
            continue
        try:
            parts[_key(file)] = file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        left += [file.parent / f"{name}.dc.html" for name in _PART.findall(parts[_key(file)])]
    beside = str(Path(_key(page)).parent) + os.sep
    return [
        one
        for one in changes
        if _key(one.file) in parts
        or (_key(one.file).startswith(beside) and any(one.file.name in text for text in parts.values()))
    ]


def _pictured(picture: Path, waiting: list[_Change]) -> list[_Change]:
    """The changed files a picture he opened by its path is of."""
    checked = re.fullmatch(r"(.+)-\d+", picture.stem)  # check_design.py: `sign-in.dc-390.png`
    if checked:
        drawn = [one for one in waiting if one.file.suffix == ".html" and one.file.stem == checked[1]]
        # Two boards of one name are told apart by the folder their pictures were put in.
        drawn = [one for one in drawn if one.file.parent.name == picture.parent.name] or drawn
        if drawn or checked[1].endswith(".dc"):
            return [shown for one in drawn for shown in _on_page(one.file, waiting)]
    if any(part in _ASSETS for part in picture.parts):
        return []
    return [one for one in waiting if not screen_files.is_artboard(one.path)]


def _made_since(picture: Path, change: _Change) -> bool:
    try:
        return picture.stat().st_mtime >= datetime.fromisoformat(change.at).timestamp()
    except (OSError, ValueError):
        return False


def _served_as(url: str, changes: list[_Change]) -> list[_Change]:
    """The changed page an address names by itself: `/about.html`, or `/` for an `index.html`."""
    path = unquote(urlsplit(url).path)
    path = f"{path}index.html" if path.endswith("/") or not path else path
    if not path.lower().endswith(_PAGES):
        return []
    alike = [one for one in changes if _ends_alike(path, one.file, 99)]
    return alike if len(alike) == 1 else []


def _is_local(url: str) -> bool:
    from kith.infra import permissions

    return permissions.is_local_host(urlsplit(url).hostname or "")


def _apps_rooted_at(drawn: list[str], changes: list[_Change]) -> set[Path]:
    """The apps a page's names are written from the root of: `/src/App.tsx` is in the app that has
    one. Only of the apps something was changed in, which are the ones that are asked about."""
    apps = _apps_of([one.file for one in changes if one.merged])
    rooted = [one.lstrip("/") for one in drawn if not _on_this_disk(one)]
    return {app for app in apps if any((app / one).is_file() for one in rooted if one)}


def _comes_with(change: _Change, apps: set[Path]) -> bool:
    """Whether a look at any of these apps shows this file, though no page can say so."""
    if not apps:
        return False
    file = change.file
    if not (screen_files.is_style(in_project(file)) or file.name.lower() in _SHELLS):
        return False
    own = _app_of(file)
    if own in apps or ".kith" in file.parts:  # the notes of a design system, which every page follows
        return True
    # A stylesheet in a package of its own is in whichever app of the repository uses it — unless
    # that package is an app too, and then its pages are where it is seen.
    alone = any((own / one).is_file() for one in _SERVED)
    return not alone and _project(own) in {_project(one) for one in apps}


def _apps_of(files: list[Path]) -> set[Path]:
    """The apps these files are in, asked once a folder: a page is drawn by dozens of files in a few."""
    folders = {(one.parent, screen_files.is_artboard(one)): one for one in files}
    return {_app_of(one) for one in folders.values()}


def _app_of(file: Path) -> Path:
    """The folder that is one app: the nearest package, a canvas's own folder, or the project."""
    if screen_files.is_artboard(file):
        parts = file.parts
        at = max((index for index, one in enumerate(parts[:-2]) if one == "canvases"), default=None)
        return Path(*parts[: at + 2]) if at is not None else file.parent
    project = _project(file.parent)
    for folder in file.parents:
        if (folder / "package.json").is_file():
            return folder
        if folder == project:
            break
    return project or file.parent


def _project(folder: Path) -> Path | None:
    """The project a folder is in, spelled as the folder is. An agent's worktree is one too, though
    `project_of` calls it one of Kith's records."""
    found = project_of(folder / "any")
    for one in (folder, *folder.parents):
        if (found and _key(one) == _key(found)) or (one / ".git").is_file():
            return one
    return None


# --------------------------------------------------------------------------- #
# Saying it
# --------------------------------------------------------------------------- #


def _listed(changes: list[_Change]) -> str:
    said = [f"`{_shown(one.path)}`" for one in changes[:MAX_NAMED]]
    more = len(changes) - len(said)
    return ", ".join(said) + (f" and {more} more" if more else "")


def _shown(path: str) -> str:
    """The path from the project's folder, which is what both an agent and its handler call it."""
    file = Path(path)
    project = _project(file.parent)
    return str(file.relative_to(project)) if project else path

"""Where the workspace is, and turning anything said about it into a real path.

Every path in the application goes through :func:`resolve`. There is no second way in: a
relative path anchors in the workspace, an absolute one is honoured but gated, because
"read ~/Documents/thing.pdf" is a reasonable request and should cost a click rather than be
impossible.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from kith import settings
from kith.infra import permissions
from kith.kernel import session_context

from .base import WorkspaceError

#: Where his work lives. A short path with no space in it, because he writes shell
#: commands about it all day and every space is a quoting bug waiting to happen.
DEFAULT_ROOT = Path.home() / "Kith"

#: Bookkeeping that is his, not his work: conversation transcripts and the like. Dotted so
#: it stays out of the way in Finder and out of the file browser's default view.
INTERNAL_DIR = ".kith"


#: Where a folder picked in the app is remembered. ``KITH_WORKSPACE`` still wins when it is
#: set, because someone who started the process pointing at a folder meant it.
ROOT_KEY = "workspace_dir"


#: Folders that must never be the workspace. Inside the workspace he needs no permission —
#: that is the whole design — so the choice of folder *is* the boundary. Picking your home
#: folder would not give him a big workspace, it would silently switch the permission
#: system off for every file you own. These are refused rather than warned about, because a
#: warning you can click past is not a boundary.
def _forbidden_roots() -> set[Path]:
    home = Path.home()
    named = {
        Path("/"),
        home,
        home.parent,
        *(home / name for name in ("Desktop", "Documents", "Downloads", "Library")),
    }
    # Settled as well as named, because the comparison is against a settled path — and because
    # home itself can be a symlink on a machine with a relocated user directory.
    return named | {_settled(one) for one in named}


def _settled(path: Path) -> Path:
    """A path with symlinks and ``..`` resolved, or the best that could be done.

    Never raises: refusing to answer here would take down the folder picker, and a path that
    cannot be resolved is compared as written, which is what the check did before.
    """
    try:
        return path.resolve()
    except OSError:
        return Path(os.path.normpath(path.expanduser()))


def configured_root() -> Path:
    """The folder he is set to work in, without creating anything.

    Environment first, then whatever was picked in the app, then the default.
    """
    stored: object = None
    try:
        from kith.infra.db import config_store
        from kith.settings import CONFIG_DB_PATH

        stored = config_store.load_settings(CONFIG_DB_PATH).get(ROOT_KEY)
    except Exception:
        # Before the config database exists — first run, a migration in flight — the
        # default is the right answer, and failing here would take the whole app down.
        stored = None
    for candidate in (settings.WORKSPACE_DIR, stored):
        text = str(candidate or "").strip()
        if text:
            return Path(text).expanduser()
    return DEFAULT_ROOT


def root() -> Path:
    """The workspace folder, created if it is not there yet.

    Read fresh rather than captured at import: it is a setting someone can change, and a
    module-level constant would mean a restart to take effect.
    """
    chosen = configured_root()
    try:
        chosen.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkspaceError(f"Can't use {chosen} as his folder: {exc}") from None
    return chosen


def base_dir() -> Path:
    """Where the current work should happen: the active session's linked project folder, or root().

    Every turn runs inside ``session_context.working_in(...)``, so a tool called deep in
    the loop can find out which project it is on without every caller threading a directory down. A
    project with a linked folder makes that folder the working base — his relative paths and a
    command's cwd land in your project rather than in his own scratch space, which is what "work in
    ~/Desktop/my-app" is supposed to mean. Everything else — a project with no folder, a chat with
    no project, a test, a script — falls back to ``root()``.

    The permission model is unchanged by this: a linked folder was already a free zone
    (``permissions._inside_linked_project``), so this only decides *where paths land*, never *what
    he may touch*. Defensive to a fault — any failure in the lookup returns ``root()`` rather than
    breaking the file operation that asked.

    **A pinned context wins over all of it.** `session_context.working_from` hands a folder over
    directly instead of leaving one to be looked up, and a worker running inside its own copy of
    the repository is the only thing that does. It is checked first because there is nothing for
    the lookup below to usefully say: the worker is on the same project and in the same
    conversation as the turn that sent it, so every branch after this would resolve to the
    original folder — which is the one folder it must not write in.
    """
    pinned = session_context.isolated_base()
    if pinned:
        # Trusted without an `is_dir()` check, unlike a project's linked directory below. That
        # one is a path a person typed into a settings field months ago and may since have
        # deleted; this one was created by the code that opened the worktree, moments ago, and a
        # silent fall through to `root()` here would not be a graceful degradation — it would be
        # a worker that believes it is isolated writing into the real tree.
        return Path(pinned)

    try:
        from kith.infra.db import repositories as repo
        from kith.settings import AGENT_DB_PATH

        # The task in hand first, the conversation second. Only the conversation was
        # consulted for a long time, and that made linking a folder work in chat and do
        # nothing at all: an unbound session picks up a task in a folder-linked
        # project, the *session* is bound to no project, so this returned `root()` and every
        # relative path he wrote landed in ~/Kith instead of the project he was working on.
        # The unbound case — the common one — was the one that did not work.
        project_id = session_context.current_project()
        if not project_id:
            conversation = session_context.current()
            if conversation:
                project_id = repo.conversations.project_of(AGENT_DB_PATH, conversation)
        if project_id:
            row = repo.projects.get_project(AGENT_DB_PATH, project_id)
            directory = str((row or {}).get("directory") or "").strip()
            if directory and Path(directory).is_dir():
                return Path(directory)
    except Exception:
        # Where he is working is a question with a safe default — his own folder. A database
        # hiccup while resolving a project's directory should land work somewhere predictable
        # rather than raise from underneath whatever was about to write a file.
        pass
    return root()


def set_root(raw: str) -> Path:
    """Move him to a different folder, and say what that does and does not do.

    Nothing is copied. His existing work stays where it is — which is the honest
    behaviour: silently moving a folder that may hold gigabytes, or that the person has
    open in an editor, is not something a settings row should do behind a click. The
    interface says so; this only changes where he works next.
    """
    text = str(raw or "").strip()
    if not text:
        raise WorkspaceError("Pick a folder for him to work in.")
    chosen = Path(text).expanduser()
    if not chosen.is_absolute():
        raise WorkspaceError("That needs to be a full path.")
    chosen = Path(os.path.normpath(chosen))
    # Compared settled, not as typed. `normpath` collapses `..` and nothing else, so a symlink
    # pointing at one of these walked straight past the list — and the permission check resolves
    # the root before comparing (`permissions._inside`), so a workspace that settles to your home
    # folder is a workspace where nothing is ever outside. That is precisely what this refuses.
    settled = _settled(chosen)
    if chosen in _forbidden_roots() or settled in _forbidden_roots():
        where = f"{chosen} (which is {settled})" if settled != chosen else str(chosen)
        raise WorkspaceError(
            f"{where} is too broad to be his folder — he works without asking inside it, "
            "so this would hand him everything under it. Give him a folder of his own."
        )
    if chosen.exists() and not chosen.is_dir():
        raise WorkspaceError(f"{chosen} is a file, not a folder.")
    try:
        chosen.mkdir(parents=True, exist_ok=True)
        probe = chosen / ".kith-write-test"
        probe.write_text("")
        probe.unlink()
    except OSError as exc:
        raise WorkspaceError(f"Can't write to {chosen}: {exc}") from None

    previous = configured_root()
    if chosen != previous:
        _carry_records(previous, chosen)

    from kith.infra.db import config_store
    from kith.settings import CONFIG_DB_PATH

    config_store.update_settings(CONFIG_DB_PATH, {ROOT_KEY: str(chosen)})
    return chosen


def _carry_records(previous: Path, chosen: Path) -> None:
    """Bring his own records to the new folder, before anything is switched.

    His *work* stays behind deliberately. His records cannot, and the difference is not a
    preference: conversation transcripts live in ``.kith/`` inside the workspace, but the
    index that lists them lives in the databases, which do not move. Change the folder
    without them and every past conversation is still listed and every one of them opens
    empty — the index points at a file that is no longer under the current root. Nothing
    was deleted, which is exactly what makes it so hard to understand.

    Copied rather than moved, so the old folder remains a complete thing on disk. And done
    before the setting changes, so a failure here leaves him where he was rather than
    pointed at a folder his own history cannot be reached from.
    """
    source = previous / INTERNAL_DIR
    if not source.is_dir():
        return
    destination = chosen / INTERNAL_DIR
    try:
        shutil.copytree(source, destination, dirs_exist_ok=True)
    except OSError as exc:
        raise WorkspaceError(
            f"Couldn't copy his conversations to {destination}: {exc}. Leaving him in "
            f"{previous} — moving him without them would leave his history unreadable."
        ) from None


def internal() -> Path:
    """Where Kith keeps its own records. Beside the databases, not inside his work.

    This used to be ``<workspace>/.kith``, and that overloaded one name with two meanings.
    ``.kith`` inside a folder now means *that project's* memory — the same idea as a
    ``CLAUDE.md`` living with the code it describes — so it cannot also mean "the transcript
    of every conversation he has ever had". A project folder that happened to be the
    workspace root would have had both, and a project copied elsewhere would have carried
    his whole history with it.

    Moving them also deletes a failure mode rather than relocating it. History living inside
    the workspace meant changing the workspace risked stranding it, which is why there was a
    whole copy-and-verify step for pointing him at a different folder; with records beside
    the databases, where the work happens is simply irrelevant to what he remembers.
    """
    directory = Path(settings.DATA_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    _migrate_internal(directory)
    return directory


_migrated = False


def _migrate_internal(destination: Path) -> None:
    """Bring records forward from the old in-workspace location, once.

    Copied rather than moved, and only when the destination has nothing of that name: a
    half-finished migration that has eaten the original is far worse than one that leaves a
    duplicate behind for someone to delete.
    """
    global _migrated
    if _migrated:
        return
    _migrated = True
    try:
        old = Path(root()) / INTERNAL_DIR
        if not old.is_dir():
            return
        for item in old.iterdir():
            target = destination / item.name
            if target.exists():
                continue
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
    except OSError:
        # Never fatal. Failing to carry history forward must not stop him working.
        pass


#: The container's home. It appears in fourteen rows of his own memory, in notes he wrote,
#: in messages he sent, and in every task working-file path he was ever given — so it
#: cannot simply stop meaning anything. Paths under it are mapped onto the real workspace.
LEGACY_HOME = "/home/kith"

HOME = str(DEFAULT_ROOT)


def resolve(path: str) -> str:
    """Anchor a relative path in the working base; keep an absolute one as given.

    The base is the active project's linked folder when there is one (see :func:`base_dir`), so his
    relative paths land in your project rather than in his own folder — otherwise the workspace
    root. Absolute paths are deliberately not rejected here. Refusing them would make "look at
    ~/Downloads/report.pdf" impossible rather than merely gated, and the gate is the permission
    check — which can be answered — not this function.
    """
    text = (path or "").strip()
    if not text:
        return str(base_dir())

    # The container's home, rewritten. On macOS /home is an autofs mount, so creating
    # /home/kith fails with "Operation not supported" — which is exactly how this showed
    # up: he was handed /home/kith/work/task-41.md, could not create it, and reported
    # himself blocked on a task he was perfectly able to do. Anything that still says
    # /home/kith means "his folder", because for two years that is what it meant.
    if text == LEGACY_HOME or text.startswith(LEGACY_HOME + "/"):
        text = text[len(LEGACY_HOME) :].lstrip("/")
        return str(root() / text) if text else str(root())

    expanded = Path(text).expanduser()
    if expanded.is_absolute():
        return str(_bent_into_the_copy(expanded))
    return str(base_dir() / expanded)


def _bent_into_the_copy(absolute: Path) -> Path:
    """An absolute path into the original repository, rewritten into the copy pinned here.

    **The hole this closes, which shipped and was found the same evening.** A builder works in
    a `git worktree` and the pin above sends every *relative* path there. But the agent that
    sends a builder writes the objective, and `send_builder`'s own description tells it to give
    the worker "any paths you have" — so it wrote the project's absolute path into the brief,
    the worker called `write_file` with it, and this function's caller honoured it as given.
    Two builders wrote 224 lines straight into the real repository while their copies sat
    empty. The permission layer did not catch it either: the install was in bypass mode, so
    `check_path` returned true on its first line.

    The rewrite is the honest reading of what a worktree *is*. A worktree is the same
    repository at a different path, so a path naming a file in the original is naming a file
    that exists, identically, in the copy — bending it is not a redirection, it is resolving
    the same name in the right checkout.

    Matched exactly first, then case-folded, because macOS is case-insensitive: the objective
    that caused this said ``.../Desktop/Personal/ai-play`` and the project is reached as
    ``.../desktop/personal/…`` all day. ``os.path.normcase`` is **not** the tool for that — on
    POSIX it returns the string unchanged and only folds case on Windows, which is exactly the
    shape of bug that passes a review and fails on the one machine this runs on. (It did; the
    test below caught it.)

    Folding second rather than only folding means a genuinely case-sensitive filesystem behaves
    exactly as before for every path that matches outright. The residual risk is two sibling
    directories differing only in case, on a case-sensitive volume, one of them the repository —
    and the wrong answer there is "bent into the copy", which is the safe direction.

    Anything outside the original is returned untouched. A worker reading `~/Downloads/spec.pdf`
    is doing something legitimate that has nothing to do with its copy.
    """
    sources, copy = session_context.isolated_mirror()
    if not sources or not copy:
        return absolute
    try:
        here = os.path.realpath(absolute)
    except OSError:
        # A path that cannot be settled is a path we cannot prove is inside the original, and
        # the safe answer is the one that does not silently move a write somewhere else.
        return absolute

    # Already in the copy: left alone. Without this a copy that lives *inside* the repository it
    # copies — Kith's own data folder is inside its own checkout — would have its own paths bent
    # into a copy of itself.
    try:
        mine_root = os.path.realpath(copy).rstrip(os.sep)
    except OSError:
        mine_root = str(copy).rstrip(os.sep)
    if here == mine_root or here.startswith(mine_root + os.sep):
        return absolute

    # The most specific source first: a handler's worktree may sit inside the repository it is a
    # worktree of, and a path in it is about the handler's copy, not the repository's same-named
    # folder.
    settled = []
    for source in sources:
        try:
            settled.append(os.path.realpath(source).rstrip(os.sep))
        except OSError:
            continue
    for original in sorted(settled, key=len, reverse=True):
        if not original:
            continue
        for mine, theirs in ((here, original), (here.casefold(), original.casefold())):
            if mine == theirs:
                return Path(copy)
            if mine.startswith(theirs + os.sep):
                # Sliced off `here` rather than recomputed from the folded pair, so what lands in
                # the copy keeps the spelling the caller used for everything below the root.
                return Path(copy) / here[len(theirs) + 1 :]
    return absolute


#: Folders never worth walking to find a file someone clicked on. The same set `glob` prunes,
#: plus his own bookkeeping — a click means "show me my file", never "show me a transcript".
_LOOKUP_SKIP = {
    "node_modules",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    INTERNAL_DIR,
}

#: The folders inside `.kith` that hold work rather than bookkeeping, and so are searched
#: after all. `.kith` was pruned wholesale when everything in it was a record — transcripts,
#: tasks, memory — and the design surface then put his *output* in there, which turned the
#: rule into "his screens are the one kind of file a click cannot find". They are products in
#: the same sense a report in `work/` is; everything else under `.kith` still is not.
_INTERNAL_PRODUCTS = {"screens", "design"}

#: How many files one lookup will *read off disk* before it stops looking. A workspace with
#: something the pruning above missed should make one click slow, not hang the interface on it.
#: Folders already in `_listings` and unchanged cost nothing against it, so a cold walk that
#: stops here carries on from the same place next time instead of never reaching the rest.
_LOOKUP_LIMIT = 40_000

#: Each folder's listing as last read: its (inode, mtime), its file names, and its subfolders
#: with whether each is a symlink. A folder's mtime changes whenever an entry in it is added,
#: removed or renamed, so an unchanged pair means an unchanged listing, and a lookup stats a
#: folder instead of listing it.
#:
#: Why it exists: every name a lookup missed walked all of his folders again, and on
#: 2026-12-06 that was ~90,000 files across 18 linked roots. Each miss took 175–260 ms, and
#: `/workspace/resolve` asks about every file name in a chat as it opens. A walk now takes
#: ~25 ms, and it stays exact because nothing is trusted without checking the folder first.
_listings: dict[str, tuple[tuple[int, int], frozenset[str], tuple[tuple[str, bool], ...]]] = {}
#: A ceiling on remembered folders, so folders that were deleted or unlinked cannot grow it
#: forever. Reaching it costs one cold walk.
_LISTINGS_MAX = 250_000

#: Inside `one_look()`: the folders walked for the first lookup, reused by the rest.
_look: ContextVar[list[list[tuple[str, frozenset[str]]]] | None] = ContextVar("kith_one_look", default=None)


def locate(path: str) -> str:
    """Where a path *someone clicked* actually is: the literal path, or the file of that name.

    Not a second :func:`resolve`, and deliberately not reachable from anything he writes with.
    ``resolve`` has to stay literal, because a ``write_file("Staff.xlsx")`` that quietly
    retargeted an existing Staff.xlsx three folders away would be a data-loss bug wearing a
    convenience feature's clothes. Writes anchor; only reads look around.

    This is the other direction, and the interface is where it is needed. What arrives here
    are strings out of his prose — a bare filename in a sentence, a link he wrote, an absolute
    path copied from a tool result — and the only sensible reading of a click on one is "show
    me that file". ``Staff-SAIF.xlsx``, written in a message that named
    ``~/Kith/inbox/Staff-SAIF.xlsx`` two lines above, was anchored at the workspace root,
    missed, and reported *there's no Staff-SAIF.xlsx* about a file that was two clicks away in
    Finder. The path was never wrong; it was a name, and nothing was looking for it.

    One match, or none. An ambiguous name raises and says which files it found, because
    opening the wrong Staff.xlsx silently is worse than asking which one was meant.
    """
    text = (path or "").strip()
    if not text:
        raise WorkspaceError("no path to open")

    literal = Path(resolve(text))
    if literal.exists():
        return str(literal)

    name = literal.name
    if not name:
        raise WorkspaceError(f"there's no {display(literal)}")

    found = _named(name)
    # A path with folders in it says more than a bare name does. When several files answer to
    # the name, the one whose location also matches what was written is the one meant.
    tail = [part for part in Path(text).parts if part not in ("", "/", ".", "~")]
    if len(found) > 1 and len(tail) > 1:
        suffix = "/".join(tail)
        narrowed = [item for item in found if str(item).endswith(suffix)]
        if narrowed:
            found = narrowed

    if not found:
        raise _nothing_there(text, literal)

    if len(found) > 1:
        found = _nearest(literal, found)

    if len(found) == 1:
        return str(found[0])
    names = _told_apart(found)
    shown = ", ".join(names[:5])
    more = f" (and {len(found) - 5} more)" if len(found) > 5 else ""
    raise WorkspaceError(
        f"there's more than one {name}: {shown}{more} — say which one",
        candidates=[{"name": n, "path": str(item)} for n, item in zip(names, found, strict=True)],
    )


def _nearest(literal: Path, found: list[Path]) -> list[Path]:
    """Narrow to the matches inside the folder the request was actually pointing at.

    A request can miss while still saying where it was looking, and that is the common shape
    of a miss rather than an exotic one. `sadeef-v2/.kith/design/system.json` asked while bound
    to the project whose folder *is* `sadeef-v2` gets the folder joined on twice by
    `routes/workspace._anchor`, so the path is nonsense and its first few parents are nonsense
    too — but keep walking up and you reach the project, and the file wanted is the one inside
    it. Every project has exactly one `.kith/design/system.json`, so without this the name
    matched seven and the answer was a list.

    The existing tie-break below cannot do this: it compares the *parts* of the requested path,
    and a machine-built absolute path shares no tail with anything.

    Narrows or does nothing. If the first real folder holds none of the matches — the interface
    bound to one project and the file living in another, which is the other screenshot — then
    it has no opinion and the search's own answer stands. Same when it holds all of them, where
    saying "these ones" about everything is not narrowing, it is noise.
    """
    folder = literal.parent
    while True:
        if folder.is_dir():
            inside = [item for item in found if item.is_relative_to(folder)]
            if 0 < len(inside) < len(found):
                return inside
            # A folder holding all of them is too general to mean anything, and every folder
            # above it is more general still.
            if len(inside) == len(found):
                return found
        parent = folder.parent
        if parent == folder:
            return found
        folder = parent


def _told_apart(found: list[Path]) -> list[str]:
    """Names for a list of matches, guaranteed to differ from each other.

    `display` names a path relative to the innermost root that contains it, which is the right
    answer for one path and the wrong one for a list: four design systems in four different
    projects are all `.kith/design/system.json`, and the sentence built from them asked somebody
    to pick between four identical strings.

    So the usual names are used only when they are actually distinct. Otherwise every match is
    named from the deepest folder they share, which is the shortest form that can still tell
    them apart.
    """
    # The roots resolved once for the whole list, not once per match: `display` reads the
    # settings database and resolves every linked root each call, and a name like README.md
    # matches a dozen or more files (~80 ms of a resolve batch on 2026-12-06).
    bases = _known_roots()
    names = [_display_among(item, bases) for item in found]
    if len(set(names)) == len(names):
        return names
    try:
        common = Path(os.path.commonpath([str(item) for item in found]))
    except ValueError:
        # No shared root at all — nothing to be relative to, so the whole path it is.
        return [str(item) for item in found]
    return [str(item.relative_to(common)) for item in found]


def _nothing_there(text: str, literal: Path) -> WorkspaceError:
    """What to say about a path that names no file.

    Two separate failures of manners, both visible in one screenshot of the viewer: a page
    opened on `.kith/screens/home.html` and showed a single red line reading *there's no
    /Users/…/trials/sprout/.kith/screens/home.html*. The file really was missing and saying
    so is the right answer; neither complaint is about that.

    The name first. Nobody clicked that string — the interface anchors a relative path onto
    its project's folder before asking (see `routes/workspace._anchor`), so the absolute path
    is an internal step, and echoing it back reports the working notes of the lookup instead
    of an answer about the file. `display` is the formatting the ambiguous branch below has
    used all along; this branch simply never caught up.

    Then: it stops there. The folder existed and held exactly one screen, `today.html`, one
    listdir from a lookup that had already walked to the parent to find the file absent. The
    useful half of the answer was free and went unasked.

    Only when folders were written. A bare name arrives here having been searched for
    everywhere, so there is no particular folder it was expected in and nothing to describe —
    which is why `there's no nothing.md` is still exactly that.
    """
    named = display(literal)
    if len(Path(text).parts) > 1:
        siblings = _beside(literal.parent)
        if siblings:
            shown = ", ".join(siblings[:5])
            more = f" and {len(siblings) - 5} more" if len(siblings) > 5 else ""
            return WorkspaceError(f"there's no {named} — {display(literal.parent)}/ has {shown}{more}")
    return WorkspaceError(f"there's no {named}")


def _beside(folder: Path) -> list[str]:
    """What is in the folder the file was not in. Names, folders marked with a slash.

    Filtered by `_LOOKUP_SKIP` for the same reason the walk is: `node_modules` and `.git`
    answer "what else is here" with several thousand things nobody meant. `.kith` is on that
    list too, and hiding it here is the same call `locate` already makes about his own records
    — a conversation named after a document is not that document.
    """
    try:
        entries = sorted(folder.iterdir(), key=lambda item: item.name.lower())
    except OSError:
        # The folder is missing too, or unreadable. Then the plain line is the whole answer.
        return []
    return [
        f"{item.name}/" if item.is_dir() else item.name for item in entries if item.name not in _LOOKUP_SKIP
    ]


def _named(name: str) -> list[Path]:
    """Every file called `name` under a folder he is allowed to be in, nearest root first."""
    found: list[Path] = []
    seen: set[str] = set()
    for folder, files in _searchable():
        if name in files:
            candidate = Path(folder) / name
            if str(candidate) not in seen:
                seen.add(str(candidate))
                found.append(candidate)
    return found


@contextmanager
def one_look() -> Iterator[None]:
    """Let every lookup inside this block share one walk of his folders.

    For a batch: `/workspace/resolve` asks about every file name in a chat at once, and each
    name it has to search for would otherwise check every folder again. Inside the block the
    folders are as they were at the first lookup, which for one request is the right answer.
    """
    token = _look.set([])
    try:
        yield
    finally:
        _look.reset(token)


def _searchable() -> list[tuple[str, frozenset[str]]]:
    """Every folder a lookup may find a file in, with the names of the files in it, in the
    order `os.walk` would visit them, nearest root first."""
    shared = _look.get()
    if shared:
        return shared[0]
    out: list[tuple[str, frozenset[str]]] = []
    read = 0
    for base in (root(), *permissions.linked_project_roots()):
        if not base.is_dir():
            continue
        for folder, files, fresh in _walk(base):
            out.append((folder, files))
            if fresh:
                read += len(files)
            if read > _LOOKUP_LIMIT:
                break
        if read > _LOOKUP_LIMIT:
            break
    if shared is not None:
        shared.append(out)
    return out


def _walk(base: Path) -> Iterator[tuple[str, frozenset[str], bool]]:
    """`os.walk` with the lookup's pruning, read through `_listings`: (folder, files, read from
    disk this time). Top-down in the order `os.walk` uses, symlinked folders listed but not
    entered, and unreadable folders skipped, as `os.walk` does with no `onerror`."""
    stack = [str(base)]
    while stack:
        folder = stack.pop()
        listing = _listing(folder)
        if listing is None:
            continue
        files, subfolders, fresh = listing
        if os.path.basename(folder) == INTERNAL_DIR:
            # Entered only to reach `screens/` and `design/`. Nothing else below here is a file
            # of his, and the loose files at this level — `memory.md`, `references.md` — are the
            # clearest case of that, so they are skipped too.
            keep = [name for name, link in subfolders if not link and name in _INTERNAL_PRODUCTS]
            files = frozenset()
        else:
            keep = [
                name
                for name, link in subfolders
                if not link
                and (name == INTERNAL_DIR or (name not in _LOOKUP_SKIP and not name.startswith(".")))
            ]
        yield folder, files, fresh
        stack.extend(os.path.join(folder, name) for name in reversed(keep))


def _listing(folder: str) -> tuple[frozenset[str], tuple[tuple[str, bool], ...], bool] | None:
    """A folder's files and subfolders, from `_listings` when the folder has not changed since,
    else off disk. The bool says which. None when the folder cannot be read."""
    try:
        stat = os.stat(folder)
    except OSError:
        return None
    key = (stat.st_ino, stat.st_mtime_ns)
    known = _listings.get(folder)
    if known is not None and known[0] == key:
        return known[1], known[2], False
    files: list[str] = []
    subfolders: list[tuple[str, bool]] = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    is_dir = entry.is_dir()
                except OSError:
                    is_dir = False
                if is_dir:
                    subfolders.append((entry.name, entry.is_symlink()))
                else:
                    files.append(entry.name)
    except OSError:
        return None
    if len(_listings) >= _LISTINGS_MAX:
        _listings.clear()
    # Stored under the stat taken *before* reading: a change that lands mid-read moves the
    # mtime past this key, so the next lookup reads the folder again rather than trusting it.
    remembered = (key, frozenset(files), tuple(subfolders))
    _listings[folder] = remembered
    return remembered[1], remembered[2], True


def display(path: Path | str) -> str:
    """How a path is named when it is shown to him: short where that is unambiguous, full where
    it is not.

    This exists because `glob` formatted its results with ``relative_to(root())`` and failed 14
    times out of 23 over 2026-08-10 to 2026-08-12, handing the model a raw
    ``ValueError: '…/ai-play/…' is not in the subpath of '/Users/…/Kith'``. Permission had
    already said yes — a folder linked to an active project is his (see
    ``permissions.linked_project_roots``) — so the search ran, found the files, and then could
    not name them. Permission knew about linked folders and presentation did not.

    A helper rather than a mended line, because the assumption is available to make at every
    call site that formats a path for him, and `glob` only happened to make it first.

    Relative to the **innermost** root that contains the path, so a project linked inside his own
    folder is named relative to the project — both answers are true and the specific one is the
    useful one. A path under no known root is returned whole: there is nothing for it to be
    relative to, and inventing something would name a file he cannot open.
    """
    return _display_among(Path(path), _known_roots())


def _known_roots() -> list[Path]:
    """Every root a path may be named relative to, resolved: his folder and the linked ones."""
    return [_resolved(base) for base in (root(), *permissions.linked_project_roots())]


def _display_among(target: Path, bases: list[Path]) -> str:
    """`display`, given the roots already resolved."""
    resolved = _resolved(target)
    innermost: Path | None = None
    for candidate in bases:
        if resolved != candidate and not resolved.is_relative_to(candidate):
            continue
        if innermost is None or len(candidate.parts) > len(innermost.parts):
            innermost = candidate
    if innermost is None:
        return str(target)
    relative = resolved.relative_to(innermost)
    # The root itself. "" is not a path and reads as a bug in whatever printed it.
    return str(relative) if relative.parts else "."


def _resolved(path: Path) -> Path:
    """``resolve`` that cannot raise. A path that will not resolve — a broken link, a folder gone
    since it was listed — still has to be namable, and its literal form is the honest answer."""
    try:
        return path.resolve()
    except OSError:
        return path


def status() -> dict:
    """What the interface shows about where he works.

    No folder size. This used to carry `bytes` (a walk of every file under his folder) and
    `entries`, which no screen read. It is behind `/api/setup` and `/api/permissions`, and
    `/api/setup` is the gate the window waits on before it draws anything. On 2026-12-06,
    with ~/Kith holding several projects' node_modules, the walk took 1.6–4.5 s a call, so
    "Waking Kith up…" and every Settings open sat on it. Anything that needs a size should
    ask for it on its own, off the request path.
    """
    here = root()
    return {
        "root": str(here),
        "exists": here.exists(),
        "mode": str(permissions.mode()),
    }


# `ensure_ready()` used to sit here — a no-op kept, its docstring said, because "the name is
# load-bearing at a dozen call sites". There were none. The sites went with the sandbox
# container and the justification outlived the fact by long enough that nobody rechecked it.

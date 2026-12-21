"""Live change detection: a frame redraws within a second of its file changing, whoever wrote it.

Kith's tools, an agent in a worktree and his own editor all write with plain file writes, so the
only thing that sees every one of them is looking at the files. This polls a cheap signature
(`size:mtime_ns`, the same one `canvas_frames.file_versions` hands the window) for exactly the
tickets the window has asked about, and says `canvas` changed when any of them moved. No OS
file-watch library: the set is small, the cost is a handful of `stat`s, and polling behaves the
same on every platform and over every kind of folder.

**What is watched is decided by the ticket**, never by a path somebody names here:

- a canvas ticket watches its folder recursively, with the rules `file_versions` already has
  (no dot-names, no folder links, at most `MAX_FILES`, said once if it is more);
- an ad-hoc ticket watches only its listed files and the `ADHOC_ASSET_SUFFIXES` files directly
  beside them. Never the project: a page listed from `src/` would otherwise walk a repository on
  every poll.

**One event per poll that saw anything**, not per file. The event says `canvas` and nothing else
(see `kernel/changes`); the window refetches what it is showing and compares versions itself.

**Asked for, not subscribed to.** A scope nobody has asked about for `IDLE_SECONDS` is dropped,
where "asked" is `watch(ticket)` again: the window re-requests tickets whenever a pane mounts, so
a canvas nobody is looking at stops costing anything without anyone having to say they left.

The thread starts on the first `watch`, never at import, and `poll_once()` is the whole of what
it does, so a test can drive the watcher without one.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field

from kith.kernel import changes
from kith.services import canvas_frames

#: How often the thread looks. Half a second keeps a redraw inside the second the window promises.
INTERVAL = 0.5
#: How long a scope may go unasked for before it is dropped.
IDLE_SECONDS = 600.0
THREAD_NAME = "kith-canvas-watch"
#: Whether `watch` starts the thread. Tests turn it off and call `poll_once` themselves.
AUTOSTART = True

#: Replaced by a test to move time. Monotonic, so a wall-clock change cannot expire or revive a scope.
clock = time.monotonic


@dataclass
class _Watched:
    ticket: str
    #: Resolved once, when the watch began. A canvas's folder and an ad-hoc view's file list do
    #: not move under a ticket, so reading `canvas.json` or the record every half second buys
    #: nothing; a canvas deleted from under it is a signature that goes empty, which is a change.
    where: canvas_frames.Scope
    asked: float
    signature: dict[str, str] = field(default_factory=dict)


_lock = threading.Lock()
_scopes: dict[str, _Watched] = {}
_thread: threading.Thread | None = None
_stop: threading.Event | None = None


def _adhoc_signature(where: canvas_frames.Scope) -> dict[str, str]:
    """The listed pages, and the assets directly beside them. Nothing below, nothing above."""
    out: dict[str, str] = {}

    def add(path: os.PathLike) -> None:
        try:
            stat = os.stat(path)
        except OSError:
            return
        out[os.fspath(path)] = f"{stat.st_size}:{stat.st_mtime_ns}"

    for listed in where.files:
        add(listed)
    for folder in sorted({listed.parent for listed in where.files}):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            if (
                name.startswith(".")
                or os.path.splitext(name)[1].lower() not in canvas_frames.ADHOC_ASSET_SUFFIXES
            ):
                continue
            add(folder / name)
            if len(out) >= canvas_frames.MAX_FILES:
                canvas_frames._say_once(
                    f"many:{where.ticket}",
                    f"an ad-hoc view's folders hold over {canvas_frames.MAX_FILES} files; watching the first",
                )
                return out
    return out


def _signature(where: canvas_frames.Scope) -> dict[str, str]:
    if where.canvas is not None:
        return canvas_frames.file_versions(where.canvas)
    return _adhoc_signature(where)


def watch(ticket: str) -> None:
    """Start watching what a ticket opens, or note that it is still wanted. Idempotent.

    A ticket that opens nothing (forged, malformed, its canvas gone) is not watched.
    """
    now = clock()
    with _lock:
        known = _scopes.get(ticket)
        if known is not None:
            known.asked = now
            _start()
            return
    where = canvas_frames.scope(ticket)
    if where is None:
        return
    # Read before it is entered, outside the lock: this is the walk, and a request thread should
    # not hold up the poller (or the next request) for it. The baseline is what later polls are
    # compared with, so a write between here and the first poll is a change, not a baseline.
    signature = _signature(where)
    with _lock:
        known = _scopes.get(ticket)
        if known is None:
            _scopes[ticket] = _Watched(ticket, where, now, signature)
        else:
            known.asked = now
        _start()


def watching() -> list[str]:
    with _lock:
        return sorted(_scopes)


def poll_once() -> bool:
    """Look at every watched scope once. True when anything changed (and `canvas` was published)."""
    now = clock()
    with _lock:
        for ticket in [t for t, one in _scopes.items() if now - one.asked > IDLE_SECONDS]:
            del _scopes[ticket]
        current = list(_scopes.values())
    changed = False
    for one in current:
        try:
            signature = _signature(one.where)
        except Exception as failure:  # one bad scope (a link loop, say) must not end the others' updates
            canvas_frames._say_once(f"watch:{one.ticket}", f"cannot look at {one.ticket}: {failure}")
            continue
        with _lock:
            if _scopes.get(one.ticket) is not one:
                continue  # dropped or replaced while the files were being read
            if signature != one.signature:
                one.signature = signature
                changed = True
    if changed:
        changes.publish("canvas", "")
    return changed


def _run(stop: threading.Event) -> None:
    while not stop.wait(INTERVAL):
        try:
            poll_once()
        except Exception as failure:  # one bad poll must not end live updates for the session
            print(f"[kith] canvas: watch poll failed: {failure}")


def _start() -> None:
    """Start the thread if it is not running. Called with `_lock` held."""
    global _thread, _stop
    if not AUTOSTART or (_thread is not None and _thread.is_alive()):
        return
    # A fresh event per thread: a thread told to stop must never be revived by the next start
    # clearing the flag it is still looking at.
    _stop = threading.Event()
    _thread = threading.Thread(target=_run, args=(_stop,), name=THREAD_NAME, daemon=True)
    _thread.start()


def running() -> bool:
    return _thread is not None and _thread.is_alive()


def reset() -> None:
    """Stop the thread and forget every scope. For tests and shutdown."""
    global _thread
    with _lock:
        if _stop is not None:
            _stop.set()
        thread, _thread = _thread, None
        _scopes.clear()
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=2)

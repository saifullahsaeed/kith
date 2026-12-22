"""Reading, writing, editing and listing files.

The largest module in here and deliberately still one: reading a file, changing it and
listing the folder it sits in are the same job from three angles, and `edit_file` shares its
tolerant matching with nothing else.
"""

from __future__ import annotations

import contextlib
import difflib
import glob as globs
import mimetypes
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
from pathlib import Path

from kith.infra import executables, permissions
from kith.kernel import changes

from .base import _EXEC_TIMEOUT, WorkspaceError
from .checkpoints import _checkpoint_before_change
from .paths import INTERNAL_DIR, base_dir, display, resolve, root
from .shell import run_command


def _wrote() -> None:
    """Tell the interface a file changed, so the Files tab and the viewer follow him.

    Every write goes through one of three functions here, which is why this lives at this layer
    rather than in the tools. Swallowed: a note about a save must never be able to fail the save.

    The import used to be local too, and the two reasons were run together in one sentence. Only
    the swallow was ever load-bearing — `changes` imports nothing at all, so there was no cycle to
    dodge, and now that it lives in the kernel there could not be one.
    """
    try:
        changes.publish("workspace")
    except Exception:
        pass


#: What one `read_file` may return, separately from what a *command* may print.
#:
#: They shared the 8,000 and should not: clipping arbitrary command output there is sensible,
#: because the interesting part of a build log is at the end and the rest is noise. A source
#: file is not noise, and 8,000 characters is about 160 lines — under a typical React
#: component. Measured on a real project: a 271-line page returned 160 lines, and a 172-line
#: page returned 158, so reading it whole cost *two* calls where the second fetched fourteen
#: lines. A second call is a second round, and a round re-sends the ~20,000-token prompt
#: floor — twenty thousand tokens to collect fourteen lines of TSX.
#: Raised 2026-12-04 from 16,000 with the line window (400 to 2,000, Claude Code's and OpenCode's
#: figure): with the overshoot it stays under `tools.output.INLINE_CHARS`, the 50 KiB every other
#: tool's result is held to, because `read_file` is the one tool left to page itself.
_READ_LIMIT = 40_000

#: How far past the limit to go rather than force another call.
#:
#: The cost of stopping is not the characters saved, it is the round the caller must spend to
#: ask again. Overshooting by half a limit is always cheaper than that, so a file that is
#: nearly finished gets finished.
_READ_OVERSHOOT = 10_000
_MAX_WRITE = 5_000_000
_READ_DEFAULT_LINES = 2_000
_MAX_UI_READ = 2_000_000


#: Image types worth handing to a vision model. Anything else is bytes as far as this is
#: concerned and gets the ordinary "not text" refusal.
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}

#: Cap on an image handed to the model. A screenshot at 1440 is well under this; a 20MB
#: capture is a payload nobody meant to send and the message says how to shrink it.
_MAX_IMAGE_BYTES = 3_000_000


def read_image(path: str) -> dict:
    """An image, as a data URI the model can actually look at.

    This exists because of something the record made obvious. He spent hours redesigning a UI,
    took Playwright screenshots at 1440 and 390 on every pass, attached them as deliverables —
    and could not see a single one of them, because ``read_file`` decodes as text. His model
    takes images. He was working blind on the one kind of task where looking is the whole job.

    Returned as data rather than text because a tool result is a JSON string and cannot carry
    an image part; the agent loop turns this into a message the model can see. See
    :mod:`kith.services.agent_loop`.
    """
    import base64
    import mimetypes

    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.is_file():
        raise WorkspaceError(f"there's no {path}")
    size = target.stat().st_size
    if size > _MAX_IMAGE_BYTES:
        raise WorkspaceError(
            f"{path} is {size:,} bytes, over the {_MAX_IMAGE_BYTES:,} limit for looking at an "
            "image. Shrink it first — a screenshot does not need to be full resolution to be "
            "judged."
        )
    kind = mimetypes.guess_type(target.name)[0] or "image/png"
    encoded = base64.b64encode(target.read_bytes()).decode()
    return {
        "path": str(target),
        "bytes": size,
        # The loop looks for this key. Named plainly so a reader of a transcript can see why a
        # picture appeared in the conversation.
        "image": f"data:{kind};base64,{encoded}",
        "note": "Look at the image below and describe or judge what you actually see.",
    }


def read_file(path: str, offset: int | None = None, limit: int | None = None) -> str:
    """Read a file, line-numbered and windowed, so it composes with grep and cannot
    dump a huge file into context."""
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.exists():
        raise WorkspaceError(f"there's no {path}")
    if target.is_dir():
        raise WorkspaceError(f"{path} is a folder, not a file")
    start = max(1, offset or 1)
    count = limit if (limit and limit > 0) else _READ_DEFAULT_LINES
    end = start + count - 1
    try:
        lines = target.read_text(errors="replace").splitlines()
    except OSError as exc:
        raise WorkspaceError(f"cannot read {path}: {exc}") from None
    window = lines[start - 1 : end]

    # Fill up to the output budget a whole line at a time, and remember which line we stopped
    # on. Two things were wrong with slicing the finished string instead.
    #
    # It cut mid-line — a CSS rule or a JSX attribute sheared in half, which is not something
    # anyone can reason about. And worse, the "read with offset=" hint below only fired when
    # the *line* window ran out, so a short file over the byte budget produced a dead end:
    # "[truncated, 16078 chars total]" with no offset and no next step. Watched him hit
    # exactly that — a 79-line stylesheet, asked for whole, half returned, no way to ask for
    # the rest — so he read the same two files five times in one step and got the same first
    # half every time.
    # How much this read may return. The whole rest of the file, when finishing it costs less
    # than the round the caller would otherwise spend coming back for the remainder.
    numbered_window = [f"{start + i:6d}\t{line}" for i, line in enumerate(window)]
    whole = sum(len(one) + 1 for one in numbered_window)
    budget = _READ_LIMIT + _READ_OVERSHOOT if whole <= _READ_LIMIT + _READ_OVERSHOOT else _READ_LIMIT

    rendered: list[str] = []
    used = 0
    for numbered in numbered_window:
        if rendered and used + len(numbered) + 1 > budget:
            break
        rendered.append(numbered)
        used += len(numbered) + 1
    shown = len(rendered)
    body = "\n".join(rendered)

    last = start + shown - 1
    if start > max(1, len(lines)):
        # Empty output reads as an empty file.
        return f"[{path} has {len(lines)} lines, so there is nothing from line {start} on]"
    if shown < len(window) or len(lines) > end:
        # Whichever limit bit, the sentence is the same and it always carries the offset.
        reason = "output limit" if shown < len(window) else f"{count}-line window"
        body += (
            f"\n… [showing lines {start}-{last} of {len(lines)} — stopped at the {reason}; "
            f"read with offset={last + 1} for the rest, or `{path}:{last + 1}-` in a batch]"
        )
    elif start > 1:
        # Said at the end of the file too: without it, a read of the last page is recorded as a read
        # of the whole file (`services/touched._extent`).
        body += f"\n… [showing lines {start}-{last} of {len(lines)} — the end of the file]"
    return body


#: Bytes the viewer will stream for one picture or document. Larger than the text limit
#: on purpose: a full-page screenshot at 2x is routinely over a megabyte, and the whole
#: point is to see it. Still a limit, because the browser holds all of it in memory.
_MAX_MEDIA_BYTES = 40_000_000


def media_file(path: str) -> tuple[Path, str]:
    """A file to be served as-is, and the type to send it as.

    For the things the viewer can show without decoding them as text — a screenshot, a
    PDF. Returns the resolved path rather than the bytes so the response can stream it
    and answer range requests, which is how a PDF viewer reads a document: it wants the
    trailer first, not the whole file.

    Same gate as every other read. Serving raw bytes over HTTP is exactly the shape of
    bug that turns a file viewer into "read any file on this machine", so the permission
    check is the first thing that happens and the path is resolved before it.
    """
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.is_file():
        raise WorkspaceError(f"there's no {path}")
    size = target.stat().st_size
    if size > _MAX_MEDIA_BYTES:
        raise WorkspaceError(
            f"{path} is {size:,} bytes, too big to show here (max {_MAX_MEDIA_BYTES:,}) — "
            "open it in another application instead"
        )
    kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return target, kind


def read_raw(path: str, max_bytes: int = _MAX_UI_READ) -> str:
    """The file exactly as it is, for the viewer — no line numbers, no window."""
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.exists():
        raise WorkspaceError(f"there's no {path}")
    size = target.stat().st_size
    if size > max_bytes:
        raise WorkspaceError(f"that file is too big to open here ({size} bytes; max {max_bytes})")
    try:
        return target.read_text()
    except UnicodeDecodeError as exc:
        raise WorkspaceError("that looks like a binary file, not text") from exc
    except OSError as exc:
        raise WorkspaceError(f"cannot read {path}: {exc}") from None


#: Copies of the project inside the project: worktrees, his own and other tools'. Left out of a search
#: because the first sixty matches would be one line, from six copies of the file it is in — and
#: because in one real project they are 4.5 GB. Not the whole of `.kith`: `.kith/memory.md` is what he
#: knows about the project, and is there to be found.
_COPIES = (f"{INTERNAL_DIR}/worktrees", ".worktrees", ".claude/worktrees")

#: What ripgrep skips for free, and plain grep does not.
#:
#: This is the difference between the fallback being correct and being usable. ripgrep reads
#: `.gitignore`; `grep -r` walks everything, and everything is mostly dependencies — measured on
#: this repository, 444 files tracked against 52,753 on disk, a factor of 119. With a 60-match
#: cap that is not merely slower: the first sixty hits come out of `node_modules` and the line
#: he was looking for is never reached, so the tool answers confidently with the wrong sixty
#: lines. Worse than empty, because empty at least reads as "look elsewhere".
#:
#: ripgrep ships with Kith (`scripts/fetch_tools.py`), so this is for a checkout that never fetched
#: it, and for the second look `_only_in_ignored_files` takes.
_DEPENDENCIES = (
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    "out",
    "release",
    "coverage",
    ".next",
    ".turbo",
    "target",
    "vendor",
    ".cache",
)

#: How long one search gets. ripgrep takes half a second on the largest project here.
_SEARCH_SECONDS = 60

#: Said whenever a search found nothing, because "no matches" is only true of where it looked.
_LEFT_OUT = (
    "Not looked in: files git ignores, dependencies and build output (node_modules, dist, …), and "
    "worktree copies. Name one of those as `path` to look there."
)


def grep(pattern: str, path: str = ".", glob: str | None = None, max_matches: int = 60) -> str:
    """Search with the ripgrep that ships with Kith, or `grep` where it was never fetched."""
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    # Said before searching, because "no matches under a path that is not there" is a sentence
    # that sends you looking for a better pattern.
    if not target.exists():
        return f"There is nothing at {path} to search."

    ripgrep = executables.which("rg")
    if ripgrep:
        # `--hidden` because `.github` and `.storybook` are the project too, and with it `.git` has
        # to be named. The exclusions go after his glob: the last one that matches decides.
        args = [ripgrep, "--line-number", "--no-heading", "--color", "never", "--max-columns", "300"]
        args += ["--hidden", *(["--glob", glob] if glob else []), *_without((".git", *_COPIES), glob)]
        args += ["-e", pattern, str(target)]
    else:
        # `-E`, and this is the bug that made the tool look broken most of the time.
        #
        # ripgrep takes an extended regex, so `a|b` means "a or b". Plain `grep -e` takes a
        # *basic* one, where `|` is the literal character — so `_parse_mcp_json|connector` was
        # searched for as that whole string, found nothing, and reported "No matches". The same
        # pattern on the same file gave opposite answers depending on which binary happened to
        # be installed.
        #
        # It knows a folder only by its own name, so `.claude/worktrees` is `worktrees` here.
        skip = (".git", ".worktrees", "worktrees", *_DEPENDENCIES)
        args = ["grep", "-rInE", "--color=never", *(f"--exclude-dir={one}" for one in skip)]
        args += [*([f"--include={glob}"] if glob else []), "-e", pattern, str(target)]
    lines, problem, late = _searched(args, int(max_matches))
    if late:
        lines.append(
            f"… [stopped after {_SEARCH_SECONDS}s, before the end — search a narrower `path`, or give a `glob`]"
        )
    if not lines:
        # A bad pattern and an unreadable folder used to arrive as "No matches", so every failure
        # was indistinguishable from a search that worked and found nothing.
        if problem:
            return f"The search failed: {problem}"
        elsewhere = _only_in_ignored_files(ripgrep, pattern, target, glob) if ripgrep else ""
        return elsewhere or f"No matches for {pattern!r} under {path}. {_LEFT_OUT}"
    if len(lines) >= max_matches and not late:
        lines.append(
            f"… [showing first {max_matches} matches; narrow the pattern or set a path for the rest]"
        )
    return "\n".join(lines)


def _without(folders: tuple[str, ...], glob: str | None) -> list[str]:
    """ripgrep's flags for leaving `folders` out, except one his own glob names."""
    return [flag for one in folders if one not in (glob or "") for flag in ("--glob", f"!**/{one}")]


def _searched(args: list[str], limit: int) -> tuple[list[str], str, bool]:
    """Run a search: its first `limit` lines, what went wrong if it failed, and whether it ran out
    of time.

    Run directly rather than through the shell he types commands into. The path has already been
    checked, there is nothing here for a shell to do, and a search that runs out of time has
    usually found something — which a command that is stopped throws away.
    """
    with tempfile.TemporaryFile() as errors:
        try:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=errors,
                stdin=subprocess.DEVNULL,
                cwd=str(base_dir()),
                start_new_session=True,
            )
        except OSError as exc:
            return [], str(exc), False
        late = threading.Event()

        def end() -> None:
            # The group, not the process: an `rg` that is a wrapper script leaves the real one
            # holding the pipe, and the read below would wait for it.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)

        def stop() -> None:
            late.set()
            end()

        # From outside the loop, because a search that is finding nothing prints nothing to read.
        timer = threading.Timer(_SEARCH_SECONDS, stop)
        timer.start()
        lines: list[str] = []
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                lines.append(raw.decode(errors="replace").rstrip("\r\n"))
                if len(lines) >= limit:
                    end()
                    break
            # Waited for rather than killed when it ended by itself: how it ended is what says
            # whether nothing was found or nothing was searched.
            code = proc.wait()
        finally:
            timer.cancel()
            proc.stdout.close()
        # 0 found something, 1 found nothing, a negative one is ours. Both programs agree.
        errors.seek(0)
        problem = errors.read(2_000).decode(errors="replace").strip() if code > 1 else ""
    return lines, problem, late.is_set()


def _only_in_ignored_files(ripgrep: str, pattern: str, target: Path, glob: str | None) -> str:
    """What to say when only files git ignores have it, or "" when they do not either."""
    args = [ripgrep, "--files-with-matches", "--color", "never", "--hidden", "--no-ignore"]
    args += [*(["--glob", glob] if glob else []), *_without((".git", *_COPIES, *_DEPENDENCIES), glob)]
    found, _, _ = _searched([*args, "-e", pattern, str(target)], 10)
    if not found:
        return ""
    return (
        f"No matches for {pattern!r} in the files git keeps, but these ignored ones have it — name "
        "one as `path` to see the lines:\n" + "\n".join(found)
    )


def write_file(path: str, content: str) -> str:
    data = content.encode()
    if len(data) > _MAX_WRITE:
        raise WorkspaceError(f"content too large ({len(data)} bytes; max {_MAX_WRITE})")
    target = Path(resolve(path))
    permissions.require_path("write", target, root())
    _checkpoint_before_change("write_file")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    except OSError as exc:
        raise WorkspaceError(f"cannot write {path}: {exc}") from None
    _wrote()
    return f"wrote {len(data)} bytes to {target}"


def write_bytes(path: str, data: bytes) -> str:
    """`write_file` for bytes — a PDF the browser printed, a picture — through the same gate,
    checkpoint and ledger, so a binary file he makes is as visible and as undoable as a text one."""
    if len(data) > _MAX_WRITE:
        raise WorkspaceError(f"content too large ({len(data)} bytes; max {_MAX_WRITE})")
    target = Path(resolve(path))
    permissions.require_path("write", target, root())
    _checkpoint_before_change("write_file")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    except OSError as exc:
        raise WorkspaceError(f"cannot write {path}: {exc}") from None
    _wrote()
    return str(target)


def copy_in(source: str, path: str) -> str:
    """Copy a file from outside his folder — a download waiting in the app's data — to `path` in it,
    through the same gate, checkpoint and ledger as a write. Copied, not read and rewritten, so a
    download of any size arrives whole."""
    origin = Path(source)
    if not origin.is_file():
        raise WorkspaceError(f"{source} is not there any more")
    target = Path(resolve(path))
    if target.is_dir() or str(path).endswith("/"):
        target = target / origin.name.split("-", 1)[-1]
    permissions.require_path("write", target, root())
    _checkpoint_before_change("write_file")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, target)
    except OSError as exc:
        raise WorkspaceError(f"cannot write {path}: {exc}") from None
    _wrote()
    return str(target)


def _indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _reindent(text: str, base: str, strip: str) -> str:
    """Re-base every line of ``text`` from the copy's indentation onto the file's.

    Used only by the whitespace-tolerant path. When the model's copy of a block was indented
    differently from the file, its replacement is indented to match its copy rather than the
    file, so pasting it verbatim would land at the wrong depth.

    Only the *base* indentation is exchanged. Indentation relative to that base is structure —
    the body of the function inside the block being replaced — and flattening it produces
    syntactically broken Python, which an earlier version of this did by reaching for
    ``lstrip``.
    """
    out = []
    for line in text.split("\n"):
        if not line.strip():
            out.append(line)
            continue
        if not strip:
            body = line
        elif line.startswith(strip):
            body = line[len(strip) :]
        else:
            # Shallower than the copy's own base — nothing sensible to subtract.
            body = line.lstrip()
        out.append(base + body)
    return "\n".join(out)


def _tolerant_span(before: str, old: str) -> tuple[int, int, str] | None:
    """Find ``old`` in ``before`` ignoring each line's leading and trailing whitespace.

    The exact matcher refuses rather than guesses, and that is right — but it also refuses on
    a class of near-miss that is never actually ambiguous: the model copied the block
    correctly and got the indentation wrong, or the file uses tabs where the copy used
    spaces. Every one of those costs a whole round to rediscover, and the model's usual
    recovery is to re-read the file and try again with the same mistake.

    So: match line by line on stripped content, and accept **only** when exactly one window
    matches. Two candidates is genuine ambiguity and still refuses. The caller is told the
    match was tolerant rather than exact, because an edit that landed somewhere slightly
    different from where it was aimed is something a person reviewing the diff should see.

    Returns the character span to replace and the file's own indentation at that point.
    """
    old_lines = old.split("\n")
    # A single-line `old` with no exact match is not worth guessing at: one stripped line
    # matches far too easily, and the failure mode is an edit landing on the wrong line.
    if len(old_lines) < 2:
        return None
    wanted = [line.strip() for line in old_lines]

    lines = before.split("\n")
    # Offsets of each line's start, so a line window converts back to a character span.
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line) + 1

    hits = []
    for i in range(len(lines) - len(wanted) + 1):
        if all(lines[i + j].strip() == wanted[j] for j in range(len(wanted))):
            hits.append(i)
            if len(hits) > 1:
                return None  # ambiguous — fall through to the honest refusal
    if len(hits) != 1:
        return None

    i = hits[0]
    start = starts[i]
    end = starts[i + len(wanted) - 1] + len(lines[i + len(wanted) - 1])
    return start, end, _indent_of(lines[i])


#: How alike a stretch of the file must be to `old` before it is offered as what he meant.
_CLOSE_ENOUGH = 0.6
#: Past this size the search for the closest stretch costs more than the round it saves.
_CLOSEST_MAX_CHARS = 400_000
_CLOSEST_SHOWN = 2_000


def _not_found(before: str, old: str, path: str) -> str:
    """The refusal for an `old` that is not in the file, with the stretch it most resembles.

    The plain refusal sent him to read the file again, then send the edit again: two full rounds
    for one stale line. 57 batches were refused this way between 2026-09-24 and 2026-10-01,
    usually over a line an earlier edit or a formatter had changed. Showing the closest stretch
    as it reads now lets the next round be the corrected edit itself.
    """
    found = _closest(before, old)
    if found is None:
        return (
            f"that exact text is not in {path}. Whitespace and indentation count — read the "
            "part you mean to change and copy it verbatim."
        )
    first, last, text = found
    if len(text) > _CLOSEST_SHOWN:
        text = text[:_CLOSEST_SHOWN] + "\n…"
    where = f"line {first}" if first == last else f"lines {first}-{last}"
    return (
        f"that exact text is not in {path}. The closest it has is at {where}, which reads now:\n"
        f"{text}\n"
        "If that is the part you meant, use it as `old`, copied exactly as shown."
    )


def _closest(before: str, old: str) -> tuple[int, int, str] | None:
    """The run of lines in ``before`` most like ``old``, as (first line, last line, text).

    Compared with each line's leading and trailing whitespace dropped, so an indentation slip
    does not hide the stretch he meant; `None` when nothing is alike enough to be worth showing.
    """
    wanted = old.strip("\n").split("\n")
    lines = before.split("\n")
    if not before or len(before) > _CLOSEST_MAX_CHARS or len(wanted) > len(lines):
        return None
    span = len(wanted)
    matcher = difflib.SequenceMatcher(autojunk=False)
    matcher.set_seq2("\n".join(line.strip() for line in wanted))
    best, at = _CLOSE_ENOUGH, None
    for start in range(len(lines) - span + 1):
        matcher.set_seq1("\n".join(line.strip() for line in lines[start : start + span]))
        if matcher.real_quick_ratio() <= best or matcher.quick_ratio() <= best:
            continue
        ratio = matcher.ratio()
        if ratio > best:
            best, at = ratio, start
    if at is None:
        return None
    return at + 1, at + span, "\n".join(lines[at : at + span])


def _apply_edit(before: str, old: str, new: str, path: str, replace_all: bool) -> tuple[str, int, bool]:
    """One edit against text already in hand. Returns the result, how many, and whether
    the match had to fall back to whitespace-tolerant matching.

    Split out of ``edit_file`` so a batch can apply several edits to one file in memory
    before anything is written — which is what makes the batch atomic.

    A count of **zero** is the third outcome, *satisfied*: the file already says what the edit
    asked for, so there are no bytes to move. Callers report it as done rather than as a
    failure — see the note on ``old == new`` below.
    """
    if not old:
        raise WorkspaceError("old must be the exact text to replace — an empty string matches nothing")
    found = before.count(old)
    if old == new:
        # Refused until 2026-08-12, alongside not-found and ambiguous, and it did not belong
        # there: 72 of the 96 `edit_file` failures over the preceding two days were this, every
        # one of them a file that already read the way he wanted. Not-found means the state he
        # asked for was not reached and success would be a lie; this means it is already true.
        # Inside a batch the old behaviour was worse than useless — one already-applied edit
        # discarded the nine around it and reported that none were applied.
        #
        # **Only when the text is actually there**, and verbatim. `old == new` on text the file
        # does not contain is not satisfied, it is not-found wearing a disguise, and answering
        # "already reads that way" to it would be the silent success the original refusal
        # existed to prevent.
        #
        # Verbatim rules out the whitespace-tolerant match on purpose, so a block that matches
        # only ignoring indentation is not-found here even though a differing edit would have
        # been re-indented to fit. Two reasons: the file does not in fact already read that way,
        # and the only change such an edit could make is a pure re-indentation of text he
        # believed was already correct — which is never what he meant to ask for.
        #
        # Ambiguity is not consulted on purpose — replacing any of three identical occurrences
        # with itself changes nothing, so there is nothing to be ambiguous about.
        if not found:
            raise WorkspaceError(_not_found(before, old, path))
        # Loud, which is what the refusal was protecting: the report says no bytes moved, so it
        # can never read as a change that landed.
        return before, 0, False

    if found > 1 and not replace_all:
        raise WorkspaceError(
            f"that text appears {found} times in {path}, so which one is ambiguous. Include "
            "more surrounding lines to pin down the one you mean, or pass replace_all to "
            "change every occurrence."
        )
    if found:
        after = before.replace(old, new) if replace_all else before.replace(old, new, 1)
        return after, (found if replace_all else 1), False

    span = _tolerant_span(before, old)
    if span is None:
        raise WorkspaceError(_not_found(before, old, path))
    start, end, indent = span
    shifted = _reindent(new, indent, _indent_of(old.split("\n")[0]))
    return before[:start] + shifted + before[end:], 1, True


def edit_file(path: str, old: str, new: str, replace_all: bool = False) -> str:
    """Replace an exact string in a file. Returns a diff of what changed.

    This exists because ``write_file`` was the only way to change anything, and rewriting a
    whole file to alter one line has three costs that all showed up in his work.
    It is expensive — a 12KB component is ~3,300 output tokens per edit. It is lossy: he
    regenerates from what he remembers reading, so anything he did not re-emit is gone, and
    while ``read_file`` was truncating without a way to continue, "anything he did not read"
    was in that category too. And it degrades formatting, because a model paying by the token
    to re-emit a file compresses it: his App.jsx ended up 55 lines averaging 220 characters,
    with one JSX line of 3,262.

    Exact string matching, no regex and no fuzzy fallback, and it refuses rather than guesses:

    * **Not found** is an error, not a no-op. A silent no-op reads as success and he moves on
      believing the change landed.
    * **Ambiguous** is an error too. If the string appears four times, replacing the first is
      a coin flip on which one he meant; the message says how many and what to do about it.

    Both refusals name the fix, because the caller is a model that will otherwise retry the
    identical call.

    **Already satisfied is the third outcome, and it is not a refusal.** ``old == new`` on text
    the file really contains means the file already says what he asked for: no bytes to move, so
    nothing is written and the report says so. That was an error until 2026-08-12 and it cost 72
    of the 96 `edit_file` failures in the two days before — every one of them a change he had
    already made and lost track of, which is what a 460,000-token transcript for a working
    memory produces. It is not the same as not-found: there the state he asked for was never
    reached, here it is already true. ``old == new`` on text that is *not* there stays an error
    for exactly that reason.

    One concession to reality, added later and deliberately narrow: if the text is not there
    verbatim but exactly one block matches it line-for-line ignoring indentation, that block
    is edited and the result says the match was tolerant. See ``_tolerant_span`` — two
    candidates still refuse, and a one-line ``old`` never takes this path.
    """
    target = Path(resolve(path))
    permissions.require_path("write", target, root())
    _checkpoint_before_change("edit_file")
    if not target.is_file():
        raise WorkspaceError(f"there's no {path} to edit")
    try:
        before = target.read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise WorkspaceError(f"cannot read {path} to edit it: {exc}") from None

    after, replacements, tolerant = _apply_edit(before, old, new, path, replace_all)
    if not replacements:
        # Satisfied: nothing to write, so nothing is written — the file keeps its mtime and
        # anything watching it stays quiet.
        return _NOTE_SATISFIED.format(path=path)
    data = after.encode()
    if len(data) > _MAX_WRITE:
        raise WorkspaceError(f"the result would be too large ({len(data)} bytes; max {_MAX_WRITE})")
    try:
        target.write_text(after)
    except OSError as exc:
        raise WorkspaceError(f"cannot write {path}: {exc}") from None

    _wrote()
    report = _diff(path, before, after, old, replacements)
    return _NOTE_TOLERANT + report if tolerant else report


#: What a satisfied edit reports. Deliberately says "already" and deliberately does not say
#: "replacement" — this is the one message that must not read like a change landed, because the
#: whole reason `old == new` was once refused was that a silent no-op looks like success.
_NOTE_SATISFIED = "{path} already reads that way — nothing to change, so no bytes moved."


#: Prefixed to a diff whose match was whitespace-tolerant rather than exact. Worth saying out
#: loud: the edit landed where it was aimed, but not at the indentation it was aimed with.
_NOTE_TOLERANT = (
    "(matched ignoring indentation — your copy's whitespace did not match the file's, so the "
    "replacement was re-indented to fit. Check the diff.)\n"
)


def edit_files(edits: list[dict]) -> dict:
    """Apply several edits as one all-or-nothing change. Returns a combined diff.

    One edit per model round is the wrong unit for the work that actually happens. Renaming a
    helper used in eight places is eight rounds, and a round is not cheap: the whole prompt
    goes back over the wire each time, against a turn that gets forty of them. Batching a
    refactor into one call is the difference between finishing it and running out of room
    halfway through, which is a failure mode this project has watched happen.

    **Atomic, and that is the point.** Every edit is resolved, permission-checked and applied
    in memory first; nothing touches the disk until all of them have succeeded. A batch that
    fails on its sixth edit leaves the first five unwritten, because the alternative — a
    half-applied refactor across five files, reported as an error — is a worse place to be
    than not having started. It is also the state a model is least able to reason its way out
    of, since the error says what went wrong with edit six and nothing about the five that
    landed.

    **Edits to the same file compose in order.** They are applied to the running text, so an
    edit may legitimately depend on one before it, and an edit whose target a previous edit
    destroyed fails at that point rather than silently matching something else.
    """
    if not edits:
        raise WorkspaceError("no edits given — pass at least one {path, old, new}")

    # Resolve and permission-check everything before reading anything, so a batch that is
    # going to be refused is refused before it has half-read the disk.
    prepared = []
    for i, edit in enumerate(edits, start=1):
        raw = str(edit.get("path") or "").strip()
        if not raw:
            raise WorkspaceError(f"edit {i} has no path")
        target = Path(resolve(raw))
        permissions.require_path("write", target, root())
        prepared.append((i, raw, target, edit))

    # Once for the whole batch, not once per edit — the snapshot is "before any of the
    # batch," matching the batch's own atomicity: nothing here is written until every edit
    # has succeeded, so there is no in-between state worth a checkpoint of its own.
    _checkpoint_before_change("edit_files")

    texts: dict[Path, str] = {}
    originals: dict[Path, str] = {}
    counts: dict[Path, int] = {}
    tolerant_at: list[int] = []
    satisfied_at: list[int] = []

    for i, raw, target, edit in prepared:
        if target not in texts:
            if not target.is_file():
                raise WorkspaceError(f"edit {i}: there's no {raw} to edit")
            try:
                texts[target] = target.read_text()
            except (OSError, UnicodeDecodeError) as exc:
                raise WorkspaceError(f"edit {i}: cannot read {raw} to edit it: {exc}") from None
            originals[target] = texts[target]
            counts[target] = 0
        try:
            after, made, tolerant = _apply_edit(
                texts[target],
                str(edit.get("old") or ""),
                str(edit.get("new") or ""),
                raw,
                bool(edit.get("replace_all")),
            )
        except WorkspaceError as exc:
            # Which edit, out of how many — a bare message about text not being found is
            # unactionable when six edits went out together.
            raise WorkspaceError(f"edit {i} of {len(prepared)} failed, so none were applied: {exc}") from None
        texts[target] = after
        counts[target] += made
        if tolerant:
            tolerant_at.append(i)
        if not made:
            satisfied_at.append(i)

    for target, after in texts.items():
        data = after.encode()
        if len(data) > _MAX_WRITE:
            raise WorkspaceError(f"{target} would be too large ({len(data)} bytes; max {_MAX_WRITE})")

    written = []
    for target, after in texts.items():
        # A file every one of whose edits was already satisfied has nothing to write. Skipping it
        # keeps its mtime, which matters when a watcher or a test runner is looking at it.
        if after == originals[target]:
            continue
        try:
            target.write_text(after)
        except OSError as exc:
            # Half-written is the one state the all-or-nothing promise cannot cover: the
            # earlier files are already on disk. Say so plainly rather than reporting a
            # clean failure the caller would take to mean nothing changed.
            done = ", ".join(str(p) for p in written) or "none"
            raise WorkspaceError(
                f"cannot write {target}: {exc}. Already written: {done}. The change is "
                "partly applied — look at `git status` and `git diff` (with `shell`) before doing anything else."
            ) from None
        written.append(target)

    _wrote()
    diffs = [_diff(str(target), originals[target], texts[target], "", counts[target]) for target in texts]
    result = {
        "files": len(texts),
        "replacements": sum(counts.values()),
        "diff": "\n".join(diffs),
    }
    notes = []
    if tolerant_at:
        notes.append(
            f"edit{'' if len(tolerant_at) == 1 else 's'} {', '.join(map(str, tolerant_at))} "
            "matched ignoring indentation and were re-indented to fit — check the diff."
        )
    if satisfied_at:
        # By position, the way a tolerant match is reported. "One of your ten was already done"
        # is not something he can act on; "edit 3 was" is.
        notes.append(
            f"edit{'' if len(satisfied_at) == 1 else 's'} {', '.join(map(str, satisfied_at))} "
            f"{'was' if len(satisfied_at) == 1 else 'were'} already satisfied — the file "
            "already read that way, so no bytes moved there."
        )
    if notes:
        result["note"] = " ".join(notes)
    return result


#: A diff line longer than this is not readable as a line, so the change is shown as a
#: character window instead. His App.jsx has a 3,262-character line of JSX; a one-word edit to
#: it produced a 10,931-character unified diff in which the changed line was truncated *before*
#: the change — a page of context that showed nothing.
_DIFF_LINE = 220


def _window(before: str, after: str, old: str, path: str, replacements: int) -> str:
    """The change as a character window, for a file whose lines are too long to diff.

    Exact rather than guessed: the offset of the replaced text is known, so the window is
    centred on it and the line number is reported so the position is not lost.
    """
    at = before.find(old)
    line_no = before.count("\n", 0, at) + 1
    pad = 90
    lo = max(0, at - pad)
    was = before[lo : at + len(old) + pad].replace("\n", "⏎")
    # The same span in the new text: everything before the change is identical, so the offset
    # holds and only the replaced length differs.
    now = after[lo : at + len(old) + pad + 200].replace("\n", "⏎")
    lead = "…" if lo > 0 else ""
    return (
        f"{replacements} replacement{'' if replacements == 1 else 's'} in {path}, line {line_no}"
        f" (lines here are too long to diff, so this is the changed region)\n"
        f"- {lead}{was}…\n"
        f"+ {lead}{now}…"
    )


def _diff(path: str, before: str, after: str, old: str, replacements: int) -> str:
    """A unified diff of one edit, clipped.

    Returned rather than "ok" on purpose: the diff is the only way he can see that what he
    changed is what he meant to change, and it is the thing worth putting in front of a person
    reviewing an edit you did not watch. Three lines of context — enough to place the change, not
    enough to re-send the file he already has.
    """
    import difflib

    return_window = max((len(line) for line in before.splitlines()), default=0) > _DIFF_LINE
    if return_window and replacements == 1:
        return _window(before, after, old, path, replacements)

    lines = list(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"{path} (before)",
            tofile=f"{path} (after)",
            n=3,
        )
    )
    made = f"{replacements} replacement{'' if replacements == 1 else 's'} in {path}"
    if not lines:
        # replace() found the text and the result is identical — a no-change edit that is not
        # worth reporting as a success without saying so.
        return f"{made}, but the file is unchanged"
    return made + "\n" + "".join(lines)


#: What a project is checked with, in the order the presence of a file decides it. Detection
#: rather than configuration: he should not have to be told what a project is, and the answer
#: is sitting in the directory.
_CHECKERS = (
    ("tsconfig.json", "npx tsc --noEmit", "TypeScript"),
    ("pyproject.toml", "ruff check .", "Ruff"),
    ("ruff.toml", "ruff check .", "Ruff"),
    ("package.json", "npm run --silent build", "the project's build"),
)


#: Where a project keeps its own copies of the tools it is checked with, nearest first.
_PROJECT_BINS = (".venv/bin", "venv/bin", "node_modules/.bin")


def _with_project_tools(command: str, folder: Path) -> str:
    """``command``, run with the project's own tools ahead of whatever is on `PATH`.

    `ruff check .` in a backend whose ruff lives in `backend/venv` answered "ruff: command not
    found" from an agent's sandboxed copy (2026-10-01), where `HOME` was not yours and nothing your
    shell profile adds to `PATH` was there. The project's own version is also the right one to check it
    with anywhere. Set inside the command rather than in the environment, because a login shell's
    `path_helper` reorders an inherited `PATH`.
    """
    bins = [str(folder / one) for one in _PROJECT_BINS if (folder / one).is_dir()]
    if not bins:
        return command
    return "PATH=" + shlex.quote(":".join(bins)) + ':"$PATH" ' + command


def check_code(path: str = ".") -> dict:
    """Run whatever this project is checked with, and report only what is wrong.

    He *could* shell out for this, and mostly did — he ran `npm run build` before claiming
    things, which is better discipline than most. But "mostly" is the problem: a check he has
    to remember is a check that is skipped on the round where it mattered. Detected from the
    directory so there is nothing to configure and nothing to get wrong.
    """
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.is_dir():
        target = target.parent
    # Walk up for the project marker rather than looking in one directory.
    #
    # Given a file, this took its parent and asked only there. So `check_code("pkg/mod.py")` in
    # a project whose `pyproject.toml` is two levels up found no marker and returned
    # `clean: True` having run nothing at all — a machine-readable "nothing is wrong" about a
    # file with real errors in it, which is the worst answer this function can give. `clean` is
    # the field the model acts on; the `note` explaining that nothing said how to check it is
    # not.
    #
    # Stops at the workspace root, so it cannot wander into somebody's home directory looking
    # for a package.json.
    here = root()
    found: Path | None = None
    probe = target
    while True:
        if any((probe / marker).is_file() for marker, _c, _l in _CHECKERS):
            found = probe
            break
        if probe == here or probe.parent == probe or here not in probe.parents:
            break
        probe = probe.parent
    target = found or target

    for marker, command, label in _CHECKERS:
        if not (target / marker).is_file():
            continue
        argv: list[str] = ["bash", "-lc", _with_project_tools(command, target)]
        proc = subprocess.run(
            argv,
            capture_output=True,
            cwd=str(target),
            timeout=_EXEC_TIMEOUT,
        )
        out = (proc.stdout.decode(errors="replace") + proc.stderr.decode(errors="replace")).strip()
        return {
            "ran": command,
            "checker": label,
            "clean": proc.returncode == 0,
            # On success the output is noise — a build log nobody reads. On failure it is the
            # entire point, so it is kept.
            "problems": "" if proc.returncode == 0 else out,
        }
    # `clean` is deliberately absent, not `True`.
    #
    # It used to say `clean: True`, which reads as "checked, nothing wrong" to anything acting
    # on the result — for a folder where no checker could even be identified. "I did not check"
    # and "I checked and it was fine" are opposite facts, and the field that carried them was
    # the same. */
    return {
        "ran": "",
        "checked": False,
        "problems": "",
        "note": (
            f"Nothing at or above {path} says how it is checked — no tsconfig.json, "
            "pyproject.toml or package.json — so nothing was run. This is not a clean result."
        ),
    }


def glob(pattern: str, path: str = ".") -> str:
    """Files matching a name pattern, newest first.

    ``grep`` finds text and ``list_files`` shows one directory; neither answers "where are the
    test files" or "which components exist". Newest first because the file he wants is usually
    the one most recently touched.
    """
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.is_dir():
        raise WorkspaceError(f"{path} is not a folder to search in")
    wanted = str(pattern or "").strip() or "*"
    found = _matching(target, wanted)
    if not found:
        return f"Nothing under {path} matches {wanted}. {_LEFT_OUT}"
    shown = found[:200]
    # `display` rather than `relative_to(root())`, which crashed on every result that lived in a
    # linked project — see its docstring. The header names what the short paths are relative to,
    # because two hundred of them are worth their brevity only if that is not a guess.
    lines = [display(item) for item in shown]
    body = f"under {target}\n" + "\n".join(lines)
    if len(found) > len(shown):
        body += f"\n… [{len(found) - len(shown)} more; narrow the pattern]"
    return body


#: Folders `glob` does not go into. Shorter than what a text search skips: `target` and `vendor` are
#: ordinary names for a folder of somebody's own, and a listing that leaves one out looks complete.
_NOT_LISTED = (
    ".git",
    *_COPIES,
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
)


def _matching(target: Path, wanted: str) -> list[Path]:
    """The files under `target` matching `wanted` at any depth, newest first.

    A folder that is left out is never entered. `rglob` walked every one of them and the names were
    dropped afterwards, which on a project with 4.5 GB of worktree copies was all of the time taken.
    """
    matches = re.compile(
        globs.translate(f"**/{wanted.removeprefix('./')}", recursive=True, include_hidden=True), re.IGNORECASE
    ).match
    named = f"/{wanted}/"
    skip = tuple(f"/{one}" for one in _NOT_LISTED if f"/{one}/" not in named)
    found: list[tuple[float, Path]] = []
    for here, dirs, files in os.walk(target):
        inside = Path(here).relative_to(target).as_posix()
        at = "" if inside == "." else f"{inside}/"
        dirs[:] = [one for one in dirs if not f"/{at}{one}".endswith(skip)]
        for name in files:
            if matches(at + name):
                try:
                    found.append(((Path(here) / name).stat().st_mtime, Path(here) / name))
                except OSError:
                    continue  # a link to nothing, or gone since
    return [one for _, one in sorted(found, key=lambda pair: pair[0], reverse=True)]


def list_files(path: str = ".") -> str:
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.exists():
        raise WorkspaceError(f"there's no {path}")
    return run_command(f"ls -la {shlex.quote(str(target))}").output


def list_dir(path: str = ".") -> list[dict]:
    """One level, structured, for the file browser — with modification times, because
    "what did he touch last" is how anyone finds work in progress."""
    target = Path(resolve(path))
    permissions.require_path("read", target, root())
    if not target.is_dir():
        raise WorkspaceError(f"cannot list {path}")
    entries = []
    for child in sorted(target.iterdir(), key=lambda item: item.name):
        # His own bookkeeping is not his work; it would only be clutter in the browser.
        if child.name == INTERNAL_DIR:
            continue
        try:
            info = child.stat()
        except OSError:
            continue
        entries.append(
            {
                "name": child.name,
                "type": "dir" if child.is_dir() else "file",
                "size": info.st_size if child.is_file() else 0,
                "modified": int(info.st_mtime),
            }
        )
    return entries


def make_dir(path: str) -> None:
    target = Path(resolve(path))
    permissions.require_path("write", target, root())
    _checkpoint_before_change("make_dir")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkspaceError(f"cannot create {path}: {exc}") from None


def move(source: str, destination: str) -> None:
    src, dst = Path(resolve(source)), Path(resolve(destination))
    permissions.require_path("write", src, root())
    permissions.require_path("write", dst, root())
    _checkpoint_before_change("move")
    if dst.exists():
        raise WorkspaceError(f"{dst.name} already exists here.")
    try:
        src.rename(dst)
    except OSError as exc:
        raise WorkspaceError(f"cannot rename {source}: {exc}") from None


def remove(path: str) -> str:
    """Put a file or folder in the Trash. Refuses the workspace root itself.

    The Trash rather than ``unlink``, and this was ``unlink`` until it mattered. Asked to
    delete a file from the Desktop, he did it with ``rm`` and the file was simply gone —
    no prompt, and nothing to undo. The prompt is fixed separately, in
    :mod:`kith.infra.permissions`; this fixes the other half, which is that a delete
    anyone can get wrong should not be the one operation on the machine with no way back.
    macOS has a recoverable delete and every other app on the machine uses it.

    Returns where it went, so the answer can say "in the Trash" and mean it.
    """
    target = Path(resolve(path))
    if target.resolve() == root().resolve():
        raise WorkspaceError("that's his whole folder — not that.")
    permissions.require_path("delete", target, root())
    _checkpoint_before_change("remove")
    if not target.exists() and not target.is_symlink():
        raise WorkspaceError(f"there is nothing at {path}.")
    return trash_path(target)


def trash_path(target: Path) -> str:
    """Move an absolute path to the Trash, and say where it went.

    Separate from :func:`remove` because two different callers need the Trash and only one of
    them is him. His file operations go through ``remove``, which resolves the path against
    his workspace and asks permission first. This one is for things the app itself owns and
    is putting away — an uninstalled skill folder — where there is no path to resolve and
    nobody to ask. Both end up recoverable, which is the part that matters.
    """
    bin_ = Path.home() / ".Trash"
    if not bin_.is_dir():
        # Not macOS, or a home directory without one. Say what happened rather than
        # reporting "moved to the Trash" about a file that is gone for good.
        try:
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        except OSError as exc:
            raise WorkspaceError(f"cannot delete {target.name}: {exc}") from None
        return "deleted permanently (this machine has no Trash)"

    destination = _free_name(bin_, target.name)
    try:
        # move, not rename: the Trash can be on a different volume from the file.
        shutil.move(str(target), str(destination))
    except OSError as exc:
        raise WorkspaceError(f"cannot move {target.name} to the Trash: {exc}") from None
    return f"in the Trash as {destination.name}"


def _free_name(folder: Path, name: str) -> Path:
    """``report.md``, then ``report 2.md`` — Finder's own convention, so a Trash full of
    same-named files reads the way people expect it to."""
    candidate = folder / name
    if not candidate.exists():
        return candidate
    stem, dot, suffix = name.partition(".")
    for index in range(2, 1000):
        candidate = folder / f"{stem} {index}{dot}{suffix}"
        if not candidate.exists():
            return candidate
    raise WorkspaceError(f"the Trash already has a thousand things called {name}.")


def kind_of(path: str) -> str:
    """``"file"``, ``"dir"``, or ``""`` when there is nothing there."""
    target = Path(resolve(path))
    if target.is_dir():
        return "dir"
    return "file" if target.exists() else ""

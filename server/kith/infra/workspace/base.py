"""What everything in here shares: the error, the shape of a result, and how much of it.

Nothing in this module knows where the workspace is or how to reach it — that is the point.
It sits at the bottom so the six modules above it can depend on it and not on each other.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

#: How long one shell command is waited for.
#:
#: This was 900 — fifteen minutes — from when the shell was the only way to run anything, so
#: it had to cover a full build. The effect was that a command which stuck waiting for
#: something took the turn with it: nothing came back, nothing could be read, and by the time
#: it gave up the conversation had been abandoned. A person watching that does not see a
#: timeout, they see him frozen.
#:
#: Three minutes covers an npm install on a cold cache, which is the honest upper bound for
#: something you wait for. What happens at the end of it depends on who is waiting. The `shell`
#: tool hands a command still running to the background-process registry, where it carries on
#: and `check_process` follows it (see `shell.may_keep_running`). Every other caller — `grep`,
#: `list_files` — cannot follow a process, so for them the command is stopped here, as before.
_EXEC_TIMEOUT = 180

#: How much of a tool's output reaches the model is decided once, above this layer, in
#: `tools.output` — up to 50 KiB whole, past that the start and the end with the whole saved to a
#: file. Nothing here cuts first: a cut made down here is made before anything could save the
#: rest, which is how `grep`, `git diff` and a fetched page lost everything past 8,000 characters.


class WorkspaceError(RuntimeError):
    """Anything that went wrong doing work on the machine.

    ``candidates`` is the one piece of structure any of these carries, and only `locate` sets
    it: the files a name matched when it matched several. It exists because the message that
    reports them ends "say which one" and there was no way to say it — the path came out of his
    prose, so there is nothing for a person to correct. The interface offers them as a list to
    click instead, which it cannot do by splitting the sentence back apart.

    Each entry is ``{"name": <how to show it>, "path": <absolute>}``. Empty for every other
    failure, so a caller can read it without asking which kind it has.
    """

    def __init__(self, *args: object, candidates: list[dict[str, str]] | None = None) -> None:
        super().__init__(*args)
        self.candidates = candidates or []


#: The old name. Kept because a dozen call sites catch it by name and because a tool
#: raising an error the loop does not recognise ends a turn instead of informing him.
SandboxError = WorkspaceError


@dataclass
class StillRunning:
    """A command that outlived the wait and was left running, for its caller to adopt.

    Only ever produced inside `shell.may_keep_running`, whose one caller is the `shell` tool,
    and it hands this straight to the background-process registry. Everything that registry
    needs is here because none of it can be recovered afterwards: the output already goes to
    `log` rather than a pipe, and the process leads its own group.
    """

    process: subprocess.Popen
    #: Every byte it has printed, and will print. Outside the workspace, beside the other
    #: background logs, because the turn's scratch area is cleared while it may still be writing.
    log: Path
    #: When it was started, as `time.time()`, so its "running for" counts from the real start.
    started: float
    cwd: str
    #: How many bytes of `log` the result has already shown, so `check_process` starts after them.
    read_to: int


@dataclass
class ExecResult:
    #: None only when `running` is set: a command that has not ended has no exit code.
    exit_code: int | None
    output: str
    running: StillRunning | None = None


def _head_and_tail(text: str, head: int, tail: int, gap: str) -> str:
    """The first ``head`` and last ``tail`` characters of ``text``, with ``gap`` between them.

    ``gap`` is a sentence about what is missing and where to find it; the count of characters
    left out is put in front of it here, so every caller says it the same way. Text short enough
    to show whole is returned as it is.
    """
    if len(text) <= head + tail:
        return text
    hidden = len(text) - head - tail
    return f"{text[:head]}\n\n… [{hidden:,} characters not shown — {gap}] …\n\n{text[-tail:]}"

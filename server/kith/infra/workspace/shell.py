"""Running a command on the machine.

Under a login shell (``bash -lc``) with the workspace as the working directory, which is what
makes "use the tools already installed" true — his ``python3`` is your python3.
"""

from __future__ import annotations

import codecs
import contextlib
import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from kith.infra import confinement, executables, permissions
from kith.kernel import session_context, stopping, tool_output

from .base import _EXEC_TIMEOUT, ExecResult, StillRunning, WorkspaceError
from .checkpoints import _checkpoint_before_change
from .paths import base_dir, internal, root

#: Whether the caller can take a command that outlives the wait. See `may_keep_running`.
_keep_running: ContextVar[bool] = ContextVar("kith_shell_may_keep_running", default=False)


@contextmanager
def may_keep_running() -> Iterator[None]:
    """Inside this, `run_command` leaves a command running at the wait instead of stopping it.

    The `shell` tool's opt-in, and nobody else's. Past the wait it gets an `ExecResult` whose
    `running` is the live process, and puts that in the background-process registry — which
    lives in `engine/`, above this layer, so the adopting cannot happen here. Its output also
    comes back *unclipped*, because the tool decides how much to show and saves the rest.

    `grep`, `list_files` and `fetch_url` go through `run_command` too, and none of them could
    do anything with a live process except leak it. So the default is unchanged for them: the
    command is stopped at the deadline and its output clipped.

    A context variable rather than a parameter because the tool's call is `run_command(command)`
    and is replaced by exactly that signature in tests about what the tool adds to a result.
    """
    token = _keep_running.set(True)
    try:
        yield
    finally:
        _keep_running.reset(token)


def run_command(command: str, timeout: int | None = None) -> ExecResult:
    """Run a shell command in the workspace.

    A *login* shell, so he inherits the PATH you actually use — homebrew, pyenv, node,
    whatever you have — rather than the stunted environment a GUI app starts with. This is
    the difference between "he can use the tools on this machine" being true and being a
    claim in a docstring.

    ``timeout`` defaults to `_EXEC_TIMEOUT`, read when called rather than when defined.
    """
    wait = _EXEC_TIMEOUT if timeout is None else timeout
    if _keep_running.get():
        return _run_to_a_file(command, wait)
    code, combined = _capture(command, wait)
    return ExecResult(exit_code=code, output=combined)


def _prepare(command: str) -> tuple[list[str], Path, dict[str, str]]:
    """Everything between the permission check and running a command: where, and with what.

    The permission check is not in here, on purpose: each runner makes it as its own first
    line, where a reader of that runner — and the test that looks for it — can see the gate.
    Backgrounding with `nohup … &` is refused here, before anything runs.
    """
    backgrounding = _looks_backgrounded(command)
    if backgrounding:
        raise WorkspaceError(backgrounding)
    _checkpoint_before_change("shell")
    # Where the command runs. The permission check above still measures against root(), so his own
    # folder AND the linked project both count as inside; but the command's cwd is the working base,
    # so relative paths in a shell line land in your project, not his scratch space.
    here = base_dir()
    argv = ["bash", "-lc", command]
    if session_context.reads_only():
        try:
            argv = confinement.read_only(argv)
        except confinement.ConfinementError as exc:
            raise WorkspaceError(str(exc)) from None
    return argv, here, environment(here)


def environment(here: Path) -> dict[str, str]:
    """What a command he runs gets, in the shell and in the background alike."""
    return {
        **os.environ,
        "PATH": executables.with_shipped(os.environ.get("PATH", "")),
        "KITH_WORKSPACE": str(here),
        **_NON_INTERACTIVE,
    }


def _capture(command: str, timeout: int) -> tuple[int, str]:
    """Run a command and return its exit code and output, *unclipped*.

    Split out from `run_command` because the two callers want the clip in different places.
    A command's output goes to the model as it is, so it is clipped on the way out. A fetched
    web page is HTML that gets converted to prose first, and clipping the HTML instead is what
    broke `fetch_url` for every real page — see there.
    """
    permissions.require_command(command, root(), folder=base_dir())
    argv, here, env = _prepare(command)
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout,
            cwd=str(here),
            # Nothing is going to type an answer. Without this the command inherits whatever
            # stdin the server was started with, and anything that asks a question — `python`
            # with no script, `manage.py shell`, `git commit` opening an editor, an npm
            # prompt — waits for a person who is not there. `./run` already redirects the
            # server's stdin, which makes this belt-and-braces; it is worth having anyway,
            # because it makes the behaviour a property of *this call* rather than of how
            # somebody happened to launch the app.
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except FileNotFoundError:
        raise WorkspaceError("No bash on this machine — can't run commands.") from None
    except subprocess.TimeoutExpired:
        raise WorkspaceError(
            f"That took longer than {timeout}s and was stopped. If it was meant to keep "
            "running — a server, a watcher — run it with `background` and a `name` instead, which "
            "returns straight away; `shell` with just the `name` reads its output. If it "
            "was meant to finish, it is stuck: something is waiting for an answer, or it is "
            "genuinely slower than that."
        ) from None
    return proc.returncode, proc.stdout.decode(errors="replace") + proc.stderr.decode(errors="replace")


def _run_to_a_file(command: str, wait: int) -> ExecResult:
    """Run a command the way the `shell` tool needs: so that it can outlive the wait.

    Two things differ from `_capture`, and both have to be decided before the process starts
    because neither can be changed after:

    * **Output goes to a file, not a pipe.** A pipe dies with the call that reads it, so a
      command still running at the wait had to be killed to return anything at all. A file
      keeps everything it has printed and everything it will print, and the background
      registry reads it from where this left off.
    * **Its own process group.** Stopping a background process signals its whole group, so
      that `npm run dev` does not leave node holding a port. In the server's group, that
      signal would stop the server.

    stdout and stderr share the file, interleaved as they were written — what a terminal shows,
    rather than all of stdout and then all of stderr.
    """
    permissions.require_command(command, root(), folder=base_dir())
    argv, here, env = _prepare(command)
    log = _new_log()
    started = time.time()
    try:
        with log.open("wb") as handle:
            process = subprocess.Popen(
                argv,
                stdout=handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,  # see `_capture`
                cwd=str(here),
                env=env,
                start_new_session=True,
            )
    except FileNotFoundError:
        log.unlink(missing_ok=True)
        raise WorkspaceError("No bash on this machine — can't run commands.") from None
    except (OSError, ValueError) as exc:
        log.unlink(missing_ok=True)
        raise WorkspaceError(f"Couldn't start that command: {exc}") from None
    try:
        code = _wait_showing(process, log, wait)
    except subprocess.TimeoutExpired:
        data = _read_bytes(log)
        return ExecResult(
            exit_code=None,
            output=data.decode(errors="replace"),
            running=StillRunning(process=process, log=log, started=started, cwd=str(here), read_to=len(data)),
        )
    output = _read_bytes(log).decode(errors="replace")
    log.unlink(missing_ok=True)
    return ExecResult(exit_code=code, output=output)


#: How often a running command's new output is sent to whoever is watching. Fast enough that a
#: build reads as live, slow enough that a chatty one is a handful of events a second, not a flood.
_SHOW_EVERY = 0.4
#: The most one command sends live. Past it the row has long since stopped being readable as a
#: stream, and the turn's replay backlog — which a window rejoining after a drop reads from the
#: start — should not grow by megabytes for a view of the last few lines.
_SHOW_AT_MOST = 256_000
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def _wait_showing(process: subprocess.Popen, log: Path, wait: int) -> int:
    """`process.wait(timeout=wait)`, sending what it prints as it prints it, and ending it if
    its turn is stopped.

    Read from the log the command is already writing to, so nothing about how it runs changes:
    the same file, the same group, the same hand-over at the deadline.

    Stop is read between slices because nothing else can reach a command: the turn is inside
    this call, not between rounds. It used to run on to the deadline and then be handed to the
    background, so a stopped turn's command outlived it.
    """
    showing = tool_output.active()
    chat = session_context.current()
    deadline = time.monotonic() + wait
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    sent = 0
    while True:
        try:
            return process.wait(timeout=max(0.0, min(_SHOW_EVERY, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            if showing:
                sent = _show_new(log, sent, decoder)
            if stopping.asked(chat):
                return _end_group(process)
            if time.monotonic() >= deadline:
                raise


def _end_group(process: subprocess.Popen) -> int:
    """End a command and everything it started: its group, since it was started as a leader.

    TERM first, so a build can clean up; KILL for whatever is left a moment later, because a
    shell that exits on TERM leaves its children running in the same group.
    """
    with contextlib.suppress(Exception):
        os.killpg(process.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=2)
    with contextlib.suppress(Exception):
        os.killpg(process.pid, signal.SIGKILL)
    return process.wait()


def _show_new(log: Path, sent: int, decoder) -> int:
    """Send what the log gained since `sent`, without the terminal's colour codes. Returns the
    new offset. A multi-byte character split across two reads is held until it is whole."""
    if sent >= _SHOW_AT_MOST:
        return sent
    try:
        with log.open("rb") as handle:
            handle.seek(sent)
            fresh = handle.read(_SHOW_AT_MOST - sent)
    except OSError:
        return sent
    if fresh:
        tool_output.emit(_ANSI.sub("", decoder.decode(fresh)))
    return sent + len(fresh)


def _new_log() -> Path:
    """A fresh file for one command's output, beside the background processes' logs.

    There because that is where it has to be if the command is handed over: a log must outlive
    the turn, and the turn's own scratch area is cleared when the chat's next turn starts. A
    command that finishes in time has its log deleted as soon as it has been read.
    """
    folder = internal() / "processes"
    folder.mkdir(parents=True, exist_ok=True)
    chat = session_context.current()
    handle, name = tempfile.mkstemp(prefix=f"{chat}-shell-" if chat else "shell-", suffix=".log", dir=folder)
    os.close(handle)
    return Path(name)


def _read_bytes(log: Path) -> bytes:
    with contextlib.suppress(OSError):
        return log.read_bytes()
    return b""


#: Told to every command, so nothing stops to ask a question nobody is there to answer.
#:
#: A pager is the classic: `git log` with no `PAGER` set pipes into `less`, which waits for a
#: keypress forever. `GIT_TERMINAL_PROMPT=0` is the other one that matters — without it a git
#: operation needing credentials blocks instead of failing, and blocking is much worse: a
#: failure he can read and work around, a block just eats the turn.
_NON_INTERACTIVE = {
    "PAGER": "cat",
    "GIT_PAGER": "cat",
    "GIT_TERMINAL_PROMPT": "0",
    "TERM": "dumb",
    "DEBIAN_FRONTEND": "noninteractive",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "PYTHONUNBUFFERED": "1",
    # Colour is escape codes he pays for and cannot see. Most tools already detect a pipe;
    # the ones that do not respect this.
    "NO_COLOR": "1",
}


def _looks_backgrounded(command: str) -> str:
    """Is this an attempt to start something long-lived from the shell? Then say so.

    `start_process` exists now, and this tool's description used to recommend `nohup … &`
    because for a long time nothing better existed. That advice outlived its reason and kept
    being taken: a dev server started this way returns a pid and nothing else — no output, no
    exit code, no way to tell serving from crashed-on-a-port-collision, and no way to stop it.

    Refused rather than warned. A warning arrives with the result, by which point the thing is
    already running unsupervised and the round is spent; a refusal costs one round and he
    reaches for the tool that works.
    """
    text = (command or "").strip()
    if not text:
        return ""
    trailing_amp = text.endswith("&") and not text.endswith("&&")
    if "nohup " not in text and not trailing_amp:
        return ""
    return (
        "That starts something in the background, and `shell` cannot watch it — you would "
        "get a pid and nothing else. Run it with `background` and a `name` instead: it returns "
        "straight away, `shell` with just the `name` reads what it has printed since you last "
        "looked, and `name` with `stop` ends it and everything it started."
    )

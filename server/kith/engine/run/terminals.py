"""Real terminals: a shell on a pseudo-terminal, open for as long as somebody wants it.

`processes` runs one command with nothing to answer it, which is right for a build or a server and
no use for anything that asks: an SSH session, a REPL, a login that wants a code, or a person who
would like to run the command they were just handed. This is the other half — a shell that stays
open, keeps its folder and its variables between commands, and can be typed into.

**Two owners, and the difference is a rule.** A terminal the person opened is theirs: Kith is not
told it exists and cannot read or type in it, because people paste keys and print passwords into
terminals. What is in it reaches him when they send it. A terminal Kith opened is visible to both,
and the person can type into it too — which is how a password he should never see gets answered.

**In memory, not on disk**, for the same reason. The last megabyte is kept so a panel that was
closed can draw it again, and it goes when the terminal does.

**They end with the server.** The kernel hangs up a terminal whose holder has gone, so nothing
started here outlives the app and holds a port — unlike a background process, which is meant to.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import select
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kith.engine.run.screen import plain
from kith.infra import executables
from kith.kernel import changes, session_context, stopping

#: Most open at once in one conversation, for each owner. A row of tabs nobody can read is a loop
#: opening them, or terminals nobody closed.
MAX_OPEN = 8

#: Output kept per terminal, and what is kept when it goes over. Trimmed in one step rather than
#: byte by byte, so a chatty build does not move a megabyte on every read.
KEEP = 1_000_000
TRIM_TO = 750_000

#: The most one read hands the panel. A flood arrives as several reads, each drawn before the next.
MAX_READ = 256_000

#: How often an idle terminal looks at who is in front. What makes "running" turn off again.
_TICK = 0.25

#: How long a new shell is given to reach its first prompt. A `.zshrc` that loads a version manager
#: takes a second or two; past this the command is typed anyway and the shell reads it when ready.
_READY = 6.0

_PASTE_ON, _PASTE_OFF = b"\x1b[?2004h", b"\x1b[?2004l"

#: Kept out of a terminal's environment: how *this server* was started, not how the person's
#: programs should run. `./run` inside a terminal would otherwise inherit the port and the reloader.
_OURS = frozenset(
    {
        "HOST",
        "PORT",
        "KITH_RELOAD",
        "KITH_UI_DIST",
        "KITH_NO_BACKGROUND",
        "WERKZEUG_RUN_MAIN",
        "WERKZEUG_SERVER_FD",
        "ELECTRON_RUN_AS_NODE",
        "NO_COLOR",
        "PYTHONUNBUFFERED",
    }
)

#: For a terminal Kith types into: no pager waiting for a keypress, and no colour he cannot see.
_HIS = {"PAGER": "cat", "GIT_PAGER": "cat", "NO_COLOR": "1", "BASH_SILENCE_DEPRECATION_WARNING": "1"}


#: What `look` says of one where nothing is running any more.
AT_THE_PROMPT = "back at the prompt"


class TerminalError(Exception):
    """A terminal could not be opened, found, or typed into."""


@dataclass
class Terminal:
    id: str
    name: str
    conversation_id: str
    #: Whether Kith opened it. The person's own are never shown to him.
    his: bool
    cwd: str
    process: subprocess.Popen
    master: int
    tty: str
    cols: int
    rows: int
    started: float = field(default_factory=time.time)
    #: A command is in front of the shell right now.
    busy: bool = False
    #: The block that was last run here, as the page sent it — what ties a Run button to a terminal.
    ran: str = ""
    #: There is something at the prompt the person has not sent.
    drafting: bool = False
    #: The shell takes a paste as one piece, said by the shell itself at each prompt.
    pastes: bool = False
    #: The shell edits its own line, as every interactive one but the barest does. Learnt from the
    #: first prompt; what lets `_at_prompt` tell a prompt from a `read` waiting for an answer.
    edits: bool = False
    #: The person has typed in it.
    used: bool = False
    open: bool = True
    #: How far Kith has read.
    read_to: int = 0
    heard: float = 0.0
    _kept: bytearray = field(default_factory=bytearray, repr=False)
    #: The position in everything it ever printed that `_kept` begins at.
    _from: int = 0
    #: Where each size it has been drawn at began: position, columns, rows.
    _sizes: list[tuple[int, int, int]] = field(default_factory=list, repr=False)
    _news: threading.Condition = field(default_factory=threading.Condition, repr=False)
    _typing: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self._sizes = [(0, self.cols, self.rows)]

    @property
    def end(self) -> int:
        return self._from + len(self._kept)

    def since(self, position: int, limit: int = MAX_READ) -> tuple[int, bytes]:
        """What was printed from `position` on, and where that really starts: later than asked
        when the asked-for part is no longer kept."""
        with self._news:
            start = min(max(position, self._from), self.end)
            at = start - self._from
            return start, bytes(self._kept[at : at + limit])

    def stretch(self, position: int, limit: int = MAX_READ) -> tuple[int, bytes, int, int, bool]:
        """`since`, but only as far as the next change of size, with the size it was printed for and
        whether there is more straight behind it. What a page needs to draw the past as it looked: a
        shell pads its prompt to the last column, which at any other width wraps into a stray line."""
        with self._news:
            start = min(max(position, self._from), self.end)
            cols, rows, until = self.cols, self.rows, self.end
            for at, wide, high in self._sizes:
                if at > start:
                    until = at
                    break
                cols, rows = wide, high
            start, data = self.since(start, min(limit, until - start))
            return start, data, cols, rows, start + len(data) < self.end

    def sized(self, cols: int, rows: int) -> None:
        with self._news:
            self.cols, self.rows = cols, rows
            # Only sizes something was printed at: a drag passes through dozens.
            self._sizes = [one for one in self._sizes if one[0] < self.end] + [(self.end, cols, rows)]

    def wait_past(self, position: int, seconds: float) -> None:
        """Block until something is printed past `position`, it closes, or time runs out."""
        with self._news:
            self._news.wait_for(lambda: self.end > position or not self.open, timeout=max(0.0, seconds))

    def _heard(self, data: bytes) -> None:
        with self._news:
            self._kept += data
            if len(self._kept) > KEEP:
                cut = len(self._kept) - TRIM_TO
                # At a line's end, so what is left does not open half-way through a colour code.
                newline = self._kept.find(b"\n", cut)
                cut = newline + 1 if newline >= 0 else cut
                del self._kept[:cut]
                self._from += cut
                past = [one for one in self._sizes if one[0] <= self._from]
                self._sizes = past[-1:] + self._sizes[len(past) :]
            on, off = data.rfind(_PASTE_ON), data.rfind(_PASTE_OFF)
            if on != off:
                self.pastes = on > off
            self.heard = time.monotonic()
            self._news.notify_all()

    def type(self, data: bytes) -> None:
        """Write to it, all of it, in order. Whoever reads slowly is waited for, but not for ever."""
        with self._typing:
            deadline = time.monotonic() + 10
            while data:
                if not self.open:
                    raise TerminalError(f"`{self.name}` has closed")
                if _ready(self.master, select.POLLOUT, 0.5):
                    try:
                        data = data[os.write(self.master, data[:512]) :]
                    except OSError as exc:
                        raise TerminalError(f"`{self.name}` has closed") from exc
                elif time.monotonic() > deadline:
                    raise TerminalError(f"`{self.name}` is not reading what is typed into it")

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": "terminal",
            "by": "kith" if self.his else "you",
            "conversation": self.conversation_id,
            "cwd": self.cwd,
            "command": self.ran.strip(),
            "ran": self.ran,
            "alive": self.open,
            "busy": self.open and self.busy,
            "startedAt": self.started,
            "exitCode": None if self.open else self.process.poll(),
        }


class Terminals:
    """Every terminal open in this server."""

    def __init__(self) -> None:
        self._open: dict[str, Terminal] = {}
        self._lock = threading.RLock()

    # ── finding ───────────────────────────────────────────────────────────────

    def of(self, conversation_id: str) -> list[Terminal]:
        with self._lock:
            mine = [one for one in self._open.values() if one.conversation_id == conversation_id]
        return sorted(mine, key=lambda one: one.started)

    def everything(self) -> list[Terminal]:
        with self._lock:
            return list(self._open.values())

    def get(self, terminal_id: str) -> Terminal | None:
        with self._lock:
            return self._open.get(terminal_id)

    def his(self, name: str, conversation_id: str) -> Terminal | None:
        """The terminal Kith opened here under that name. Never one of the person's."""
        return next((one for one in self.of(conversation_id) if one.his and one.name == name), None)

    # ── opening ───────────────────────────────────────────────────────────────

    def open(
        self,
        conversation_id: str,
        *,
        name: str = "",
        his: bool = False,
        cols: int = 100,
        rows: int = 30,
    ) -> Terminal:
        """A new shell, in the folder the calling context works in."""
        from kith.infra import workspace as sandbox

        cols, rows = _size(cols, rows)
        here = sandbox.base_dir()
        with self._lock:
            mine = [one for one in self.of(conversation_id) if one.his == his and one.open]
            if len(mine) >= MAX_OPEN:
                raise TerminalError(f"{MAX_OPEN} terminals are open in this chat already. Close one first.")
            shell = "/bin/bash" if his else _person_shell()
            process, master, tty = _spawn(_argv(shell), here, _environment(shell, his), cols, rows)
            one = Terminal(
                id=f"t{secrets.token_hex(6)}",
                name=name or self._next_name(conversation_id),
                conversation_id=conversation_id,
                his=his,
                cwd=str(here),
                process=process,
                master=master,
                tty=tty,
                cols=cols,
                rows=rows,
            )
            self._open[one.id] = one
        threading.Thread(
            target=self._follow, args=(one,), name=f"kith-terminal-{one.id}", daemon=True
        ).start()
        _changed(conversation_id)
        return one

    def _next_name(self, conversation_id: str) -> str:
        taken = {one.name for one in self.of(conversation_id)}
        return next(
            name for name in ("Terminal", *(f"Terminal {n}" for n in range(2, 1000))) if name not in taken
        )

    def _follow(self, one: Terminal) -> None:
        """Read one terminal until its shell ends. The only reader, and the only closer of the fd."""
        while True:
            try:
                data = os.read(one.master, 65_536) if _ready(one.master, select.POLLIN, _TICK) else None
            except (OSError, ValueError):
                break
            if data:
                one._heard(data)
            elif data is not None or one.process.poll() is not None:
                # Hung up, or the shell has gone and only something it left behind holds the line.
                break
            self._look_who_is_in_front(one)
        with contextlib.suppress(Exception):
            one.process.wait(timeout=2)
        with one._typing:
            one.open = False
            one.busy = False
            with contextlib.suppress(OSError):
                os.close(one.master)
        with one._news:
            one._news.notify_all()
        # `exit` in your own terminal closes it, as anywhere, whatever its last command answered.
        # One that ended before it was ever used stays, to say why; so does one of his, until he
        # has read how it ended.
        if one.used and not one.his:
            with self._lock:
                self._open.pop(one.id, None)
        _changed(one.conversation_id)

    def _look_who_is_in_front(self, one: Terminal) -> None:
        busy = _in_front(one) not in (0, one.process.pid)
        if busy == one.busy:
            return
        one.busy = busy
        if not busy:
            one.ran = ""
        _changed(one.conversation_id)

    # ── using ─────────────────────────────────────────────────────────────────

    def typed(self, one: Terminal, data: str) -> None:
        """Keys the person pressed."""
        one.used = True
        last = max(data.rfind(key) for key in "\r\n\x03\x04\x15")
        after = data[last + 1 :]
        if last >= 0:
            one.drafting = False
            if not one.busy:
                one.ran = ""
        # Arrows recall an old command to the prompt. Any other escape is the terminal answering a
        # question the shell asked it, which leaves nothing there.
        recalled = after[:3] in ("\x1b[A", "\x1b[B", "\x1bOA", "\x1bOB")
        if "\x1b[200~" in data or recalled or (after and not after.startswith("\x1b")):
            one.drafting = True
        one.type(data.encode())

    def run(
        self, conversation_id: str, source: str, *, send: bool = True, cols: int = 100, rows: int = 30
    ) -> Terminal:
        """Run a block from a reply in one of the person's terminals.

        The one that is sitting at an empty prompt, so a `cd` or an `export` in one block still
        holds in the next — and a new one when they are all in the middle of something. With
        ``send`` off it is left at the prompt for them to finish.
        """
        command = runnable(source)
        if not command:
            raise TerminalError("there is nothing in that to run")
        free = [
            one
            for one in self.of(conversation_id)
            if one.open and not one.his and not one.busy and not one.drafting and _at_prompt(one)
        ]
        one = free[-1] if free else self.open(conversation_id, cols=cols, rows=rows)
        _until_prompt(one)
        if one.pastes:
            data = f"\x1b[200~{command}\x1b[201~"
        elif not send and "\n" in command:
            raise TerminalError("this shell runs each line as it arrives, so fill that in before running it")
        else:
            data = command.replace("\t", "    ").replace("\n", "\r")
        one.drafting = not send
        one.ran = source if send else ""
        one.type((data + ("\r" if send else "")).encode())
        _changed(conversation_id)
        return one

    def enter(self, conversation_id: str, name: str, text: str, wait: float | None = None) -> dict[str, Any]:
        """Type into one of Kith's terminals and hand back what it printed. Opens it if it is new.

        ``text`` is sent with Return; ``^C`` and its kin are sent as the key.
        """
        from kith.infra import permissions
        from kith.infra import workspace as sandbox
        from kith.infra.workspace.checkpoints import _checkpoint_before_change

        if session_context.reads_only():
            raise TerminalError("an agent started to read has no terminals: a shell can change anything")
        one = self.his(name, conversation_id)
        if one is not None and not one.open:
            self.close(one)
            one = None
        key = _KEY.fullmatch(text.strip())
        if key:
            if one is None:
                raise TerminalError(f"no terminal called `{name}` is open")
            char = key[1].upper()
            keys = "\x7f" if char == "?" else chr(ord(char) & 0x1F)
        else:
            # The same gate as `shell`. He always sends whole lines, so there is never half of one
            # waiting that this did not see. The folder is the one it opened in: a `cd` typed on an
            # earlier line is not followed.
            here = Path(one.cwd) if one is not None else sandbox.base_dir()
            permissions.require_command(text, sandbox.root(), folder=here)
            keys = text.replace("\r\n", "\n").replace("\n", "\r") + "\r"
        _checkpoint_before_change("shell")
        if one is None:
            one = self.open(conversation_id, name=name, his=True, cols=140, rows=40)
            _until_prompt(one)
            one.read_to = one.end
        before = one.end
        one.type(keys.encode())
        _settle(one, before, wait, conversation_id)
        return self.look(one)

    def look(self, one: Terminal) -> dict[str, Any]:
        """What one of his terminals has printed since he last looked, as text."""
        start, data = one.since(one.read_to, KEEP)
        skipped = start - one.read_to
        one.read_to = start + len(data)
        result: dict[str, Any] = {
            "name": one.name,
            "terminal": True,
            "alive": one.open,
            "output": plain(data, one.cols),
        }
        if skipped > 0:
            result["skipped"] = f"{skipped} earlier characters not shown"
        if not one.open:
            result["exitCode"] = one.process.poll()
            result["note"] = "the shell has ended, and this terminal with it"
        elif _at_prompt(one):
            result["note"] = AT_THE_PROMPT
        else:
            result["note"] = "still running, or waiting to be answered"
        return result

    def wait_for_prompt(self, one: Terminal, seconds: float) -> None:
        """Block until nothing is running in it, ``seconds`` pass, or the turn waiting is stopped."""
        deadline = time.monotonic() + seconds
        while one.open and time.monotonic() < deadline and not stopping.asked(one.conversation_id):
            if _at_prompt(one):
                return
            time.sleep(0.2)

    def resize(self, one: Terminal, cols: int, rows: int) -> None:
        cols, rows = _size(cols, rows)
        if (cols, rows) == (one.cols, one.rows):
            return
        one.sized(cols, rows)
        with one._typing:
            if one.open:
                with contextlib.suppress(OSError):
                    _set_size(one.master, cols, rows)

    # ── closing ───────────────────────────────────────────────────────────────

    def close(self, one: Terminal) -> None:
        """End it and what is running in it.

        Hung up, as closing a window does, so a job somebody put past that with `nohup` is left
        alone; whatever is still in front a moment later is killed.
        """
        with self._lock:
            self._open.pop(one.id, None)
        if one.open:
            front = {one.process.pid, _in_front(one)} - {0}
            for group in front | _groups_on(one.tty):
                with contextlib.suppress(OSError):
                    os.killpg(group, signal.SIGHUP)
            threading.Thread(target=_make_sure, args=(front,), daemon=True).start()
        _changed(one.conversation_id)

    def close_all_of(self, conversation_id: str, *, his_only: bool = False) -> list[str]:
        """Close a conversation's terminals; their names. For an agent stopped or a chat deleted."""
        if not conversation_id:
            return []
        going = [one for one in self.of(conversation_id) if one.his or not his_only]
        for one in going:
            self.close(one)
        return [one.name for one in going]

    def close_everything(self) -> None:
        for one in self.everything():
            self.close(one)


terminals = Terminals()


# ── the shell ─────────────────────────────────────────────────────────────────


def _person_shell() -> str:
    """The shell they use, from their account when the app was started without one."""
    import pwd

    chosen = os.environ.get("SHELL") or ""
    if not chosen:
        with contextlib.suppress(KeyError):
            chosen = pwd.getpwuid(os.getuid()).pw_shell
    return chosen if chosen and os.access(chosen, os.X_OK) else "/bin/bash"


def _argv(shell: str) -> list[str]:
    # A login shell, so PATH is the one they use everywhere else. zsh refuses `#` at a prompt
    # unless asked, and half the blocks in a reply open with a comment.
    comments = ["-o", "interactivecomments"] if Path(shell).name == "zsh" else []
    return [shell, *comments, "-l", "-i"]


def _environment(shell: str, his: bool) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _OURS and not key.startswith("_PYI")}
    if not his:
        # The app hands its server the folder its data is in. A Kith started from a terminal of the
        # person's own would open that same live data.
        env = {key: value for key, value in env.items() if not key.startswith("KITH_")}
    env |= {"TERM": "xterm-256color", "COLORTERM": "truecolor", "TERM_PROGRAM": "Kith", "SHELL": shell}
    # An app opened from the Dock has no locale, and a shell without one prints `?` for every
    # accented letter.
    if not (env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG")):
        env["LANG"] = "en_US.UTF-8"
    if his:
        env |= {"PATH": executables.with_shipped(env.get("PATH", "")), **_HIS}
    return env


def _spawn(argv: list[str], here: Path, env: dict[str, str], cols: int, rows: int) -> tuple[Any, int, str]:
    import fcntl
    import pty
    import termios

    try:
        master, slave = pty.openpty()
    except OSError as exc:
        raise TerminalError(f"this machine would not give out a terminal: {exc}") from None
    try:
        tty = os.ttyname(slave)
        _set_size(master, cols, rows)
    except OSError as exc:
        os.close(master)
        os.close(slave)
        raise TerminalError(f"this machine would not give out a terminal: {exc}") from None

    # Runs between fork and exec, in a process with threads: system calls only, nothing imported and
    # nothing allocated that another thread could be holding.
    #
    # Without the first the shell has no controlling terminal, and so no Ctrl-C and no jobs. Without
    # the rest it has them and they do nothing: `./run` starts the server with `nohup … &`, which
    # ignores both the interrupt and the hang-up, and what a program ignores its children ignore.
    ioctl, take = fcntl.ioctl, termios.TIOCSCTTY
    listen, again = signal.signal, signal.SIG_DFL
    keys = (signal.SIGINT, signal.SIGQUIT, signal.SIGHUP, signal.SIGTERM, signal.SIGTSTP)

    def _take_the_terminal() -> None:
        ioctl(0, take, 0)
        for one in keys:
            listen(one, again)

    try:
        process = subprocess.Popen(
            argv,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=str(here),
            env=env,
            start_new_session=True,
            preexec_fn=_take_the_terminal,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        os.close(master)
        raise TerminalError(f"could not start {argv[0]}: {exc}") from None
    finally:
        os.close(slave)
    return process, master, tty


def _ready(fd: int, what: int, seconds: float) -> bool:
    """Wait for a terminal to have something, or to take something. Hung up counts: the read or
    write that follows is what finds out. `poll`, because `select` refuses a file numbered 1024 up."""
    waiting = select.poll()
    waiting.register(fd, what)
    return bool(waiting.poll(seconds * 1000))


def _size(cols: int, rows: int) -> tuple[int, int]:
    return max(20, min(500, int(cols or 100))), max(4, min(300, int(rows or 30)))


def _set_size(master: int, cols: int, rows: int) -> None:
    import fcntl
    import struct
    import termios

    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _in_front(one: Terminal) -> int:
    """The process group the keyboard belongs to: the shell's own at a prompt, a command's while
    one runs. 0 when the terminal has gone."""
    try:
        return os.tcgetpgrp(one.master) if one.open else 0
    except OSError:
        return 0


def _at_prompt(one: Terminal) -> bool:
    """Is the shell waiting for a command?

    The shell being in front is not enough: it is also in front while it reads its startup files,
    runs a loop, or sits in a `read`. At a prompt it has taken line editing over from the terminal,
    and it gives that back the moment it starts a command.
    """
    if _in_front(one) != one.process.pid:
        return False
    if _edited_by_the_shell(one):
        one.edits = True
        return True
    return not one.edits and one.heard > 0 and time.monotonic() - one.heard > 1.0


def _edited_by_the_shell(one: Terminal) -> bool:
    import termios

    try:
        return not termios.tcgetattr(one.master)[3] & termios.ICANON
    except (OSError, termios.error):
        return False


def _groups_on(tty: str) -> set[int]:
    """Every process group with a process on that terminal, jobs in the background included."""
    try:
        listed = subprocess.run(
            ["ps", "-t", tty.removeprefix("/dev/"), "-o", "pgid="], capture_output=True, text=True, timeout=3
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {int(one) for one in listed.split() if one.isdigit() and int(one) > 1}


def _make_sure(groups: set[int]) -> None:
    time.sleep(1.5)
    for group in groups:
        with contextlib.suppress(OSError):
            os.killpg(group, signal.SIGKILL)


# ── waiting ───────────────────────────────────────────────────────────────────


def _until_prompt(one: Terminal) -> None:
    """Wait for a shell to be ready to be typed into. Typed any earlier, a command is printed twice:
    once by the terminal and again by the shell when it starts reading."""
    deadline = time.monotonic() + _READY
    while one.open and time.monotonic() < deadline:
        if _at_prompt(one):
            # zsh says it takes pastes just after it starts editing; a moment to hear it.
            if not one.pastes:
                one.wait_past(one.end, 0.1)
            return
        one.wait_past(one.end, 0.05)


#: How long a quiet program is watched before it is taken to be waiting for an answer, and the
#: longest a call waits when it was not told how long.
_QUIET, _LONGEST = 2.0, 20.0


def _settle(one: Terminal, before: int, wait: float | None, conversation_id: str) -> None:
    """Wait until what was typed has had its effect: back at the prompt, or — when no ``wait`` was
    given — quiet long enough to be waiting for an answer."""
    began = time.monotonic()
    deadline = began + (_LONGEST if wait is None else wait)
    while one.open and time.monotonic() < deadline and not stopping.asked(conversation_id):
        now = time.monotonic()
        quiet = now - max(one.heard, began)
        if _at_prompt(one) and one.end > before and quiet > 0.25:
            return
        if wait is None and quiet > _QUIET:
            return
        time.sleep(0.05)


# ── what may be typed ─────────────────────────────────────────────────────────

_KEY = re.compile(r"\^([A-Za-z\[\\\]?])")
_PROMPT = re.compile(r"^\s*[$%❯➜]\s+")
#: Everything that is a key rather than a character. An escape inside a block could end the paste
#: early and have the rest of it read as typing.
_NOT_TEXT = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_BLANK = re.compile(r"(?<![<\w])<([A-Za-z][\w .-]*[\w.]|[A-Za-z])>")


def runnable(source: str) -> str:
    """The commands in a fenced block. One written as a session — ``$ npm test`` and what it printed
    — is only its prompt lines."""
    lines = _NOT_TEXT.sub("", source.replace("\r\n", "\n")).strip("\n").split("\n")
    if any(_PROMPT.match(line) for line in lines):
        lines = [_PROMPT.sub("", line) for line in lines if _PROMPT.match(line)]
    return "\n".join(line.rstrip() for line in lines).strip()


def blanks(command: str) -> list[str]:
    """The parts left for the person to fill in — ``<instance-id>``."""
    return [match[0] for match in _BLANK.finditer(command)]


def _changed(conversation_id: str) -> None:
    with contextlib.suppress(Exception):
        changes.publish("process", conversation_id)

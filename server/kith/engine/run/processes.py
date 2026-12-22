"""Long-running things he started, and can still see.

The shell tool's advice was `nohup … &`, which returns straight away and hands back nothing.
After that he is blind: no output, no exit code, no way to tell a dev server that is serving
from one that died on a port collision, and no way to stop it. So "run the app and check it
works" was not actually available to him, and neither was "start the watcher, make the edit,
see what it says" — which is how anyone actually works on a front end.

**Output goes to a file, not a pipe.** A pipe has a buffer, and a process that fills it while
nobody is reading blocks forever — the classic way a subprocess deadlocks. A file cannot
block, survives nobody reading it for ten minutes, and can be read from an offset, which is
what makes "what has it said *since last time*" answerable at all. That question is the whole
point: a dev server prints a banner once and then a line per request, and re-reading the
banner every time is how a watcher fills a context.

**Named, not numbered.** A model handles `dev-server` far better than it handles `p3`, and
the name is also the thing that stops it starting four copies: starting a name that is
already running says so instead.

**Written down, so a restart does not lose them.** They run in their own group and outlive the
server on purpose, and the list of them was in memory only: after a restart a dev server from
yesterday still held its port and nothing in Kith could see it, let alone stop it. Each one now
has a record beside its log, and `pick_up_what_is_still_running` reads them back at startup.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kith.kernel import changes, session_context, stopping

#: Most processes at once. Past a handful something has gone wrong — a loop starting servers,
#: or work abandoned without stopping anything. Real machines have finite ports and memory.
MAX_RUNNING = 6

#: Most output to return from one check. A build tool in a loop can produce megabytes; what is
#: wanted is the last thing it said, not all of it.
MAX_CHUNK = 4_000

#: How much of a finished task's output rides in the note that reports it done. Larger than it
#: was — a `claude -p` review or a generated document is the *point* of the task, and 2,000
#: characters cut its front off — but still bounded, because a test suite can print megabytes and
#: the note lands in the prompt. When the output is longer than this the note says so and gives
#: the log path, so the whole thing is one read away rather than silently gone.
FINISHED_PREVIEW_CHARS = 6_000

#: How long to wait for a process to die politely before killing it.
STOP_GRACE = 3.0


#: What `poll` answers for a process picked up from an earlier server once it has ended. It was not
#: this server's child, so its exit code went to nobody.
UNKNOWN = -999


class ProcessError(Exception):
    """The process could not be started, found, or stopped."""


class PickedUp:
    """A process an earlier run of the server started: the parts of `Popen` this module uses, for
    something that is not our child."""

    def __init__(self, pid: int) -> None:
        self.pid = pid

    def poll(self) -> int | None:
        return UNKNOWN if _group_is_empty(self.pid) else None

    def wait(self, timeout: float | None = None) -> int:
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("", timeout or 0)
            time.sleep(0.5 if deadline is None else 0.05)
        return UNKNOWN


@dataclass
class Background:
    name: str
    command: str
    cwd: str
    process: subprocess.Popen | PickedUp
    log: Path
    started: float
    #: The process group, captured at spawn rather than looked up when stopping.
    #:
    #: Looking it up later does not work, and the way it fails is silent. `poll()` reaps an
    #: exited child, after which its pid no longer exists and `os.getpgid` raises — so for
    #: exactly the case that matters (the shell exited, its children did not) the lookup
    #: returned nothing and the kill was skipped. `start_new_session=True` makes the child
    #: its own group leader, so this is its pid, and it stays valid while any member lives.
    pgid: int = 0
    #: How far into the log the last check read. This is what makes each check show only
    #: what is new.
    read_to: int = 0
    #: The conversation that started it, so finishing can be reported back there. Empty for one
    #: started outside a chat — a script, a test, setup for something else — which has nowhere to
    #: report to and is left alone.
    conversation_id: str = ""
    #: Whether its ending has already been told to that conversation. The watcher runs every thirty
    #: seconds and a finished process stays finished, so without this it would wake the chat for
    #: ever.
    _reported: bool = field(default=False, repr=False)
    _stopped: bool = field(default=False, repr=False)
    #: What the interface calls it. A name is only unique within its chat.
    id: str = field(default_factory=lambda: f"p{secrets.token_hex(6)}")

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    @property
    def exit_code(self) -> int | None:
        """Its exit code; None while it runs, and for one from an earlier run of the server, whose
        ending nobody was told."""
        code = self.process.poll()
        return None if code == UNKNOWN else code

    @property
    def ending(self) -> str:
        """How it ended, for a sentence that starts "it has"."""
        if self._stopped:
            return "been stopped by your person"
        code = self.process.poll()
        if code == UNKNOWN:
            return "ended (it outlived a restart, so its exit code is not known)"
        return "finished" if code == 0 else f"exited with code {code}"

    def since(self, position: int, limit: int) -> tuple[int, bytes]:
        """What its log holds from `position` on, for the panel. Moves nobody's place in it."""
        try:
            size = self.log.stat().st_size
            start = min(max(0, position), size)
            with self.log.open("rb") as handle:
                handle.seek(start)
                return start, handle.read(limit)
        except OSError:
            return 0, b""

    def public(self) -> dict[str, Any]:
        code = self.exit_code
        return {
            "id": self.id,
            "name": self.name,
            "kind": "process",
            "by": "kith",
            "conversation": self.conversation_id,
            "cwd": self.cwd,
            "command": self.command,
            "ran": "",
            "alive": self.running,
            "busy": self.running,
            "startedAt": self.started,
            "exitCode": code,
            "stopped": self._stopped,
        }

    def tail(self, limit: int = MAX_CHUNK) -> tuple[str, int]:
        """The end of the log, regardless of what has already been read.

        For a process that has *finished*, "nothing new since you last looked" is a true
        statement and a useless one — there is never going to be anything new, and the
        question being asked is why it stopped. `start` reads the first output itself, so
        without this a server that died on a port collision reported an empty string to the
        very next check.
        """
        try:
            size = self.log.stat().st_size
        except OSError:
            return "", 0
        start = max(0, size - limit)
        try:
            with self.log.open("rb") as handle:
                handle.seek(start)
                chunk = handle.read(limit)
        except OSError:
            return "", 0
        self.read_to = size
        return chunk.decode(errors="replace"), start

    def new_output(self, limit: int = MAX_CHUNK) -> tuple[str, int]:
        """Whatever it has printed since the last read, and how much was skipped."""
        try:
            size = self.log.stat().st_size
        except OSError:
            return "", 0
        if size <= self.read_to:
            return "", 0
        skipped = 0
        start = self.read_to
        if size - start > limit:
            # Show the newest, and say how much was dropped. The end of a log is where the
            # error is; the beginning is where the banner is.
            skipped = size - start - limit
            start = size - limit
        try:
            with self.log.open("rb") as handle:
                handle.seek(start)
                chunk = handle.read(limit)
        except OSError:
            return "", 0
        self.read_to = size
        return chunk.decode(errors="replace"), skipped


class Processes:
    """Everything started in the background, for the life of this process."""

    def __init__(self) -> None:
        self._running: dict[str, Background] = {}
        self._lock = threading.RLock()

    def _find(self, name: str, conversation_id: str | None = None) -> Background | None:
        """The process this conversation means by that name.

        Keyed by name alone until now, which made `run-tests` one global slot: the second
        conversation to run its suite was refused and pointed at a process belonging to a chat it
        cannot see. Two conversations are two pieces of work and may each have a `run-tests`.

        Falls back to a name match in any conversation only when there is no session to narrow by —
        a script, a test, the desktop shell stopping things on the way out. Narrowing to nothing
        there would make those callers unable to reach anything. Inside a session it never falls
        back: an agent's `stop_process("dev-server")` used to find its handler's dev server when it
        had none of its own, and stop it.
        """
        wanted = _clean_name(name)
        chat = _current_conversation() if conversation_id is None else conversation_id
        if chat:
            return self._running.get(_key(chat, wanted))
        return next((one for one in self._running.values() if one.name == wanted), None)

    def mine(self, conversation_id: str | None = None) -> list[Background]:
        """Every process this conversation started, oldest first, or all of them outside one."""
        chat = _current_conversation() if conversation_id is None else conversation_id
        everything = sorted(self._running.values(), key=lambda p: p.started)
        if not chat:
            return everything
        return [one for one in everything if one.conversation_id == chat]

    def start(self, command: str, name: str, cwd: str | Path | None = None) -> dict[str, Any]:
        from kith.infra import confinement, permissions
        from kith.infra import workspace as sandbox

        wanted = _clean_name(name)
        command = str(command or "").strip()
        if not command:
            raise ProcessError("no command to run")

        # Same gate as `shell`: this runs the same kinds of thing, and running it in the
        # background is not a reason for it to be less supervised. If anything the reverse —
        # nobody sees the output at the moment it happens.
        permissions.require_command(command, sandbox.root())

        here = Path(str(cwd)) if cwd else sandbox.base_dir()
        argv = ["bash", "-lc", command]
        if session_context.reads_only():
            # The same boundary `shell` puts round an agent started to read: running it in the
            # background is not a way out of it.
            try:
                argv = confinement.read_only(argv)
            except confinement.ConfinementError as exc:
                raise ProcessError(str(exc)) from None

        with self._lock:
            self._reap()
            existing = self._running.get(_key(_current_conversation(), wanted))
            if existing is not None and existing.running:
                raise ProcessError(
                    f"`{wanted}` is already running (started {_ago(existing.started)}). "
                    "Check it with check_process, or stop it first."
                )
            if len(self._running) >= MAX_RUNNING:
                raise ProcessError(
                    f"{MAX_RUNNING} background processes are already running "
                    f"({', '.join(sorted(self._running))}). Stop one before starting another."
                )

            log = _log_path(wanted, _current_conversation())
            try:
                handle = log.open("wb")
            except OSError as exc:
                raise ProcessError(f"cannot open a log for {wanted}: {exc}") from None
            try:
                process = subprocess.Popen(
                    argv,
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    cwd=str(here),
                    # Same non-interactive env `shell` gets, and for the sharper version of
                    # the same reason: `shell` blocking on a stray prompt at least times out
                    # and says so. A background process blocked on one looks identical to a
                    # healthy slow one — `alive: true`, nothing new to read — forever, with
                    # nothing to tell them apart.
                    env={**os.environ, "KITH_WORKSPACE": str(here), **sandbox._NON_INTERACTIVE},
                    # Its own process group, so stopping it takes the whole tree. A dev server
                    # started through `npm run dev` is a shell that spawns node: killing the
                    # shell alone leaves node holding the port, and the next start fails with
                    # something that looks nothing like the actual cause.
                    start_new_session=True,
                )
            except (OSError, ValueError) as exc:
                handle.close()
                raise ProcessError(f"could not start {wanted}: {exc}") from None
            finally:
                with contextlib.suppress(Exception):
                    handle.close()

            try:
                pgid = os.getpgid(process.pid)
            except OSError:
                pgid = process.pid  # start_new_session makes it its own leader anyway
            self._enter(
                Background(
                    name=wanted,
                    command=command,
                    cwd=str(here),
                    process=process,
                    log=log,
                    started=time.time(),
                    pgid=pgid,
                    conversation_id=_current_conversation(),
                )
            )

        # A command that is going to fail — a typo, a missing binary, a port in use — usually
        # does it immediately. Waiting a moment turns "started" into a truthful answer rather
        # than an optimistic one.
        _announce_when_it_ends(process, wanted, _current_conversation())
        time.sleep(0.4)
        _changed(_current_conversation())
        return self.check(wanted, told=False)

    def _enter(self, one: Background) -> None:
        """Put one in the registry, in place of a finished one by that name, and write it down."""
        key = _key(one.conversation_id, one.name)
        before = self._running.get(key)
        if before is not None and before.log != one.log:
            _forget(before)
        self._running[key] = one
        _remember(one)

    def adopt(self, one: Background) -> None:
        """Take on a command that is already running: one `shell` started that outlived its wait.

        Whatever the count. `MAX_RUNNING` stops a loop from starting servers; this was started
        already, and stopping it would throw away the work this exists to keep.
        """
        with self._lock:
            self._reap()
            self._enter(one)
        _announce_when_it_ends(one.process, one.name, one.conversation_id)
        _changed(one.conversation_id)

    def get(self, process_id: str) -> Background | None:
        """The one the interface means by that id."""
        with self._lock:
            return next((one for one in self._running.values() if one.id == process_id), None)

    def stopped_by_the_person(self, one: Background) -> None:
        """End one because the person pressed Stop on it.

        Unlike `stop` it stays listed, so the next time he looks he reads that they stopped it
        rather than that no such process exists. Nothing wakes him over it: they know.
        """
        if one.running:
            one._stopped = True
        one._reported = True
        _terminate(one.process, one.pgid)
        _forget(one)
        _changed(one.conversation_id)

    def dismiss(self, one: Background) -> None:
        """Take a finished one off the list."""
        with self._lock:
            if not one.running:
                self._running.pop(_key(one.conversation_id, one.name), None)
        _forget(one)
        _changed(one.conversation_id)

    def pick_up_what_is_still_running(self) -> list[str]:
        """Put back what an earlier run of the server started and is still going. Their names.

        A process id alone proves nothing days later — the number is handed out again — so the
        leader's own start time has to match the one written down.
        """
        found = []
        for record in _folder().glob("*.json"):
            try:
                held = json.loads(record.read_text())
                pid, started = int(held["pid"]), float(held["started"])
                one = Background(
                    name=str(held["name"]),
                    command=str(held["command"]),
                    cwd=str(held["cwd"]),
                    process=PickedUp(pid),
                    log=Path(str(held["log"])),
                    started=started,
                    pgid=pid,
                    conversation_id=str(held["conversation"]),
                )
            except (OSError, ValueError, KeyError, TypeError):
                record.unlink(missing_ok=True)
                continue
            if abs(_started_at(pid) - started) > 5:
                record.unlink(missing_ok=True)
                continue
            with contextlib.suppress(OSError):
                one.read_to = one.log.stat().st_size
            self.adopt(one)
            found.append(one.name)
        return found

    def wait(self, name: str, seconds: float, conversation_id: str | None = None) -> None:
        """Block until that process has ended, or ``seconds`` have passed.

        Reads nothing, so the output it prints meanwhile is all still there for the `check` that
        follows. Polled rather than `process.wait`, so the registry lock is never held while
        waiting and a `stop_process` from elsewhere is not queued behind it.

        Also ends when the turn waiting is stopped. A stopped agent sat out the rest of a
        240-second wait here, still showing as working after its handler said it had stopped it.
        """
        chat = _current_conversation() if conversation_id is None else conversation_id
        deadline = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < deadline:
            if stopping.asked(chat):
                return
            with self._lock:
                self._reap()
                found = self._find(name, conversation_id)
                if found is None or not found.running:
                    return
            time.sleep(0.3)

    def check(
        self, name: str = "", conversation_id: str | None = None, *, told: bool = True
    ) -> dict[str, Any]:
        """What a process has said since last time, or a list of them all.

        ``told`` is whether this answer reaches whoever started it as a reading of the process —
        `check_process`, or `run_tests` waiting on its run. When it does and the process has
        finished, the finish is not reported again later. `start` asks with it off: a quick
        command can be gone by the time `start` looks, and that first glance is not a report.
        """
        with self._lock:
            self._reap()
            if not name:
                return {
                    "running": [
                        {
                            "name": one.name,
                            "command": one.command,
                            "alive": one.running,
                            "stopped": one._stopped,
                            "for": _ago(one.started),
                            # And the raw start, so a panel can count the minutes itself.
                            #
                            # `for` is a sentence rendered here, which means it is only ever as
                            # current as the last request — so the interface had to re-ask every
                            # thirty seconds purely to keep "12m" from reading "11m" all evening.
                            # That is a poll for a *duration*, not for a change, and it was the
                            # last timer in the app with a real reason behind it. With the
                            # timestamp, the data is pushed and the clock is local.
                            "startedAt": one.started,
                            "id": one.id,
                        }
                        for one in self.mine(conversation_id)
                    ]
                }
            found = self._find(name, conversation_id)
            if found is None:
                known = ", ".join(one.name for one in self.mine(conversation_id)) or "nothing"
                raise ProcessError(f"no background process called `{name}` — running: {known}")

            alive = found.running
            output, skipped = found.new_output()
            replayed = False
            if not alive and not output:
                # Finished, and already read. Show the end of the log rather than nothing:
                # there is never going to be anything new, and the question is why it stopped.
                output, skipped = found.tail()
                replayed = True

            result: dict[str, Any] = {
                "name": found.name,
                "command": found.command,
                "alive": alive,
                "for": _ago(found.started),
                "output": output,
            }
            if skipped:
                result["skipped"] = f"{skipped} earlier characters not shown"
            if not alive:
                result["exitCode"] = found.exit_code
                result["note"] = (
                    f"it has {found.ending} — {'the end of' if replayed else 'this is'} its output"
                )
                # Seen finishing, so there is nothing left to tell anyone. Without this the
                # conversation is woken anyway once its turn ends, and pays for a whole turn to
                # say so: a test run read here at 11:36 woke the chat at 11:38 to re-send 349k
                # tokens and report "already included in my last update" — $0.25 (2026-10-01).
                if told:
                    found._reported = True
            elif not output:
                result["note"] = "still running; nothing new since you last looked"
            return result

    def elapsed(self, name: str) -> float | None:
        """How long a named process has been running, in seconds — or None if nothing by
        that name exists. A raw number rather than `check`'s formatted `for` string, for a
        caller that wants to do arithmetic with it (`testing.py` scales how long its next
        wait is by this) rather than show it to someone."""
        with self._lock:
            found = self._find(name)
            return (time.time() - found.started) if found else None

    def full_output(self, name: str) -> str:
        """The complete log for a named process, start to finish.

        `check`'s `output` is deliberately partial — only what is new, or only the tail of
        what finished — because that is what watching a running thing wants. Parsing a
        finished one wants the opposite: a failure can be anywhere in the log, not only in
        its newest chunk, so nothing here is capped.
        """
        with self._lock:
            found = self._find(name)
            if found is None:
                known = ", ".join(sorted(self._running)) or "nothing"
                raise ProcessError(f"no background process called `{name}` — running: {known}")
            try:
                return found.log.read_text(errors="replace")
            except OSError:
                return ""

    def stop(self, name: str) -> dict[str, Any]:
        with self._lock:
            found = self._find(name)
            if found is None:
                known = ", ".join(one.name for one in self.mine()) or "nothing"
                raise ProcessError(f"no background process called `{name}` — running: {known}")
            self._running.pop(_key(found.conversation_id, found.name), None)
        _forget(found)

        already = not found.running
        # Terminated either way. "The direct child has exited" is not the same as "nothing is
        # left running" — a shell that backgrounds something and returns leaves the something
        # behind, still holding whatever it held, and the early return here meant `stop` did
        # nothing at all in exactly that case.
        _terminate(found.process, found.pgid)
        # The card lists what is in the registry, and this just left it. Nothing else would have
        # said so: the end watcher may already have fired for a process that had exited, and the
        # scheduler skips a stopped one by design.
        _changed(found.conversation_id)
        if already:
            tail, _ = found.new_output(limit=800)
            return {
                "stopped": found.name,
                "note": "it had already exited; anything it left running has been cleaned up",
                "exitCode": found.exit_code,
                **({"lastOutput": tail} if tail.strip() else {}),
            }
        tail, _ = found.new_output(limit=800)
        return {
            "stopped": found.name,
            "ranFor": _ago(found.started),
            **({"lastOutput": tail} if tail.strip() else {}),
        }

    def stop_everything_of(self, conversation_id: str) -> list[str]:
        """End every process one conversation started; the names that were still running.

        For an agent being stopped or closed. Its turn ending did not end what it had started,
        so "stopped" left a four-minute tuning run going in its folder (18 Dec 2026), and a
        closed agent's dev server held its port for days.
        """
        if not conversation_id:
            return []
        with self._lock:
            mine = [one for one in self._running.values() if one.conversation_id == conversation_id]
            for one in mine:
                self._running.pop(_key(one.conversation_id, one.name), None)
                _forget(one)
        ended = [one.name for one in mine if one.running]
        for one in mine:
            with contextlib.suppress(Exception):
                _terminate(one.process, one.pgid)
        if mine:
            _changed(conversation_id)
        return ended

    def stop_all(self) -> None:
        """Used on shutdown. A dev server outliving the app that started it is a port nobody
        can explain still being held."""
        with self._lock:
            everything = list(self._running.values())
            self._running.clear()
        for one in everything:
            _forget(one)
            with contextlib.suppress(Exception):
                _terminate(one.process, one.pgid)
        for conversation_id in {one.conversation_id for one in everything}:
            _changed(conversation_id)

    def _reap(self) -> None:
        """Forget processes that finished a while ago.

        Not immediately: the whole point is being able to ask what happened, and a build that
        failed two seconds ago is precisely what he wants to read. Kept until something else
        needs the slot.
        """
        if len(self._running) < MAX_RUNNING:
            return
        for name, one in list(self._running.items()):
            if not one.running and time.time() - one.started > 60:
                self._running.pop(name, None)


def _group_is_empty(pgid: int) -> bool:
    """Is there nothing left in this process group?

    Signal 0 delivers nothing and only checks. `ProcessLookupError` is the answer we want;
    `PermissionError` means something is there but is not ours, which counts as still alive.
    """
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def _terminate(process: subprocess.Popen | PickedUp, pgid: int) -> None:
    """Stop a process and everything it started.

    Waiting on the direct child is not enough, and this cost a leaked dev server to learn.
    `npm run dev` is bash → npm → node → vite; SIGTERM to the group killed bash, `wait`
    returned because bash was the process object we held, and the function reported success
    while node carried on holding port 8610. The survivor was found with `lsof` after the
    stop said it had stopped.

    So the group is what gets waited on, not the child, and SIGKILL follows if anything is
    still there. Only ever this group — a `pkill vite` would also have killed the unrelated
    dev server the person had running for their own project in another window, which very
    nearly happened while testing this.
    """
    if not pgid:
        return

    with contextlib.suppress(Exception):
        os.killpg(pgid, signal.SIGTERM)

    deadline = time.monotonic() + STOP_GRACE
    while time.monotonic() < deadline:
        if _group_is_empty(pgid):
            with contextlib.suppress(Exception):
                process.wait(timeout=0.1)
            return
        time.sleep(0.05)

    with contextlib.suppress(Exception):
        os.killpg(pgid, signal.SIGKILL)
    # Reap the direct child so it does not sit as a zombie for the life of the app.
    with contextlib.suppress(Exception):
        process.wait(timeout=1)


def _key(conversation_id: str, name: str) -> str:
    """The registry key: which conversation, and what it called the thing.

    A string rather than a tuple because it is also what the log filename is derived from, and one
    shape for both is one fewer thing to keep in step.
    """
    return f"{conversation_id}\x00{name}"


def _clean_name(name: str) -> str:
    wanted = "".join(c if c.isalnum() or c in "-_." else "-" for c in str(name or "").strip())
    wanted = wanted.strip("-").lower()
    if not wanted:
        raise ProcessError("a background process needs a name — something like 'dev-server'")
    return wanted[:40]


def _log_path(name: str, conversation_id: str = "") -> Path:
    """Where a process's output is kept.

    Scoped by conversation for the same reason the registry is: two chats may each have a
    `run-tests`, and one filename between them means each reads the other's output — the same leak
    as the shared registry slot, one layer down and harder to spot.

    A conversation id is already filename-safe (`20260812-144708094-4fdf58`). Unscoped keeps the bare
    name, so a process started outside a chat still lands where it always did.
    """
    stem = f"{conversation_id}-{name}" if conversation_id else name
    return _folder() / f"{stem}.log"


def _folder() -> Path:
    from kith.infra import workspace as sandbox

    folder = Path(sandbox.internal()) / "processes"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _record(one: Background) -> Path:
    return one.log.with_suffix(".json")


def _remember(one: Background) -> None:
    """Write down what a later run of the server needs to find this again. Not a reason to fail
    starting it: without the record it is only as lost as every one of them used to be."""
    held = {
        "pid": one.pgid,
        "started": one.started,
        "name": one.name,
        "command": one.command,
        "cwd": one.cwd,
        "log": str(one.log),
        "conversation": one.conversation_id,
    }
    with contextlib.suppress(OSError):
        _record(one).write_text(json.dumps(held))


def _forget(one: Background) -> None:
    with contextlib.suppress(OSError):
        _record(one).unlink(missing_ok=True)


def _started_at(pid: int) -> float:
    """When a process started, in unix seconds; 0 when there is none by that number."""
    try:
        said = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout.strip()
        return time.mktime(time.strptime(said, "%a %b %d %H:%M:%S %Y")) if said else 0.0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def _ago(started: float) -> str:
    seconds = max(0, int(time.time() - started))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"


#: One per process, like the language-server manager and for the same reason: two registries
#: would each think they owned the port.
processes = Processes()


def _changed(conversation_id: str = "") -> None:
    """Tell the interface a background task started or ended. Swallowed: a note about a process, not
    a reason to fail starting one."""
    try:
        changes.publish("process", conversation_id)
    except Exception:
        pass


def _announce_when_it_ends(process: subprocess.Popen | PickedUp, name: str, conversation_id: str) -> None:
    """Publish a `process` change the moment this process exits.

    Before this, an exit was published only from `finished_since_last_look`, on the scheduler's
    thirty-second tick, and a process started outside a chat was skipped before the publish. So
    the background card said "running" for up to half a minute after a build had finished, or for
    good. One daemon thread per process (there are at most `MAX_RUNNING`), blocked in `wait`, so
    the exit is heard when it happens rather than when somebody next looks.

    `Popen.wait` here sets `returncode` before it returns, so the refetch this causes reads the
    process as finished. It also reaps the child, which `poll()` elsewhere already does safely
    alongside it: `Popen` serialises the two on its own lock.
    """

    def watch() -> None:
        with contextlib.suppress(Exception):
            process.wait()
        _changed(conversation_id)

    threading.Thread(target=watch, name=f"kith-process-end-{name}", daemon=True).start()


def _current_conversation() -> str:
    """The chat this is being started from, or "" outside one.

    Read here rather than passed in: `start_process` is one of sixty tool handlers called as
    `run(path, args)`, and threading a conversation id through all of them to reach one is the
    shape this codebase already rejected for `session_context` generally.
    """
    try:
        return session_context.current() or ""
    except Exception:
        return ""


def _finished_output(background) -> str:
    """The output a finished task reports back, and — when there is more — where the rest is.

    A finished task is reported once, so what it hands back is all its person will hear unless
    they go and ask. For a *server* the tail is right: the crash is at the end. For a task that
    *produces* something — a `claude -p` review, a generated file — the output is the deliverable,
    and cutting its front off (the summary, the verdict, findings one through three) is cutting the
    part that was the point. Measured on a real review: a `[-2000:]` slice began mid-way through
    finding four, and the whole ranked list above it was gone.

    So the preview is larger, and the front-is-lost case is no longer silent: when the log runs
    past the preview the note says how much is shown of how much there is, and names the log so the
    whole thing is one `read_file`/`cat` away. Nothing produced in the background is dropped without
    a way back to it.
    """
    try:
        total = background.log.stat().st_size
    except OSError:
        total = 0
    # `start` is where the preview begins in the log, so `start > 0` is the exact "the front was
    # cut" signal — and the only honest one. Comparing the log's byte size against the stripped
    # text was not: `strip()` removes the trailing newline, so a 20-byte `echo` came back 19 and
    # "there is more" fired on the whitespace, promising a fuller log than existed.
    tail, start = background.tail(limit=FINISHED_PREVIEW_CHARS)
    body = tail.strip()
    if not body:
        return ""
    note = f" Its last output:\n\n```\n{body}\n```"
    if start > 0:
        note += (
            f"\n\nThat is the last {len(tail):,} characters of {total:,}. The whole output is at "
            f"`{background.log}` — read it if you need the part above this."
        )
    return note


def finished_since_last_look() -> dict[str, list[str]]:
    """Every background process that has finished, grouped by the chat that started it.

    Returns `{conversation_id: notes}` — what happened, not what to do about it. Called by the
    scheduler's timer, the same one that asks whether a reminder is due, because this is that
    question wearing a different coat: something completed, and the conversation it belongs to
    should hear about it.

    **Reporting rather than waking.** This used to take a `resume` and call `scheduler._continue`
    itself, which made a round trip: the scheduler called down here, and here called back up into
    a private function of the scheduler. Two deferred imports held it together, and they were the
    last thing tying this package to `services/`.

    That shape also could not be tested honestly. The covering test patched `_continue`, so when
    that function grew a third argument the suite went on passing and the real call would have
    raised `TypeError` on the first background task to finish. A returned dict cannot drift from
    its caller that way — which is the reason for the shape, not a side effect of it.

    Waking rather than waiting, deliberately. Holding the tool call open until the command returned
    was the other option and is worse for exactly the case this is for: a half-hour test suite would
    hold the conversation for half an hour, and going and doing something else is the whole point of
    putting it in the background.

    A stopped process is not reported. You already know how that ended — you stopped it.
    """
    by_chat: dict[str, list[str]] = {}
    for background in list(processes._running.values()):
        if background._reported or background._stopped or background.running:
            continue
        background._reported = True
        if not background.conversation_id:
            continue  # nowhere to report to
        code = background.exit_code
        how = "finished" if code == 0 else f"failed with exit code {code}" if code else background.ending
        note = f"The background task `{background.name}` ({background.command}) {how}."
        note += _finished_output(background)
        by_chat.setdefault(background.conversation_id, []).append(note)

    if by_chat:
        # Before the caller runs its turns, so the panel drops the finished task from its list at
        # the same moment the conversation starts talking about it.
        for conversation_id in by_chat:
            _changed(conversation_id)
    return by_chat

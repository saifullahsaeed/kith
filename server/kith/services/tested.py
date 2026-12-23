"""Code changed since its tests ran, before and after a deploy.

2026-12-22: a product went live with chosen test files run instead of the areas that had changed.
The project's rule said which to run, and nobody could see from a line of shell that it had not been
followed. So every run of tests is written down with what it covered (`domain/tests_run`), every
deploy is recognised (`domain/deploys`), and the two are compared at the two moments it matters:

* **Before.** The first deploy asked for with code whose tests have not passed since it changed is
  answered with those facts and not run (:func:`begin`). The same command again goes through. A
  deploy that cannot wait is the person's business, so this says it once and never argues.
* **After.** The whole suite has not passed since the change that went out (:func:`hold`, one of the
  checks `services/finishing` asks). It never blocks. It asks for the suite to be started and for
  the result to be told, whichever it is.

Quiet about what it cannot judge: a project with no tests, changes no test would notice, another
project's changes.

**What an agent built is part of it** (:func:`hand_up`). The one who deploys is often not the one who
wrote the code, so a report brings the agent's changes and its runs into its handler's record, in the
order they happened. Tests that passed in the agent's own copy count for its files, and not as the
whole suite passing on the merged work: nothing has run that yet.

**What he runs in the background is written down when somebody next asks**, not when it ends. The
processes that run tests are kept here and looked at by :func:`settle`, which every question below
starts with. A thread per run would be one more thing that outlives its turn.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shlex
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kith.domain import deploys, shell_reading, tests_run
from kith.domain.finishing import Hold
from kith.engine.run import testing
from kith.engine.run.processes import Background, processes
from kith.infra import permissions
from kith.infra import workspace as sandbox
from kith.infra.workspace import git, worktrees
from kith.kernel import session_context
from kith.services import evidence

log = logging.getLogger(__name__)

#: How much of a command is kept. It is there to be recognised, not to be run again.
_COMMAND_CHARS = 300
#: The most folders named in one sentence before it says which parts of the project instead.
_FOLDERS_NAMED = 4
#: How much of a finished run's output is read for how it went. The verdict is at the end.
_TAIL_BYTES = 40_000
#: Checkouts of a project kept inside it, whose files are the project's own once they are merged.
_COPY = re.compile(r"/(?:\.kith/worktrees|\.worktrees|\.claude/worktrees)/[^/]+/")
#: What a shell answers for a program that was stopped by a signal: it did not finish.
_STOPPED = (130, 137, 143)


# ── one command of his ────────────────────────────────────────────────────────


@dataclass
class Begun:
    """A command read before it runs, and told afterwards how it went. Nothing in it can raise."""

    conversation_id: str = ""
    command: str = ""
    #: The last edit there was when it started: what it tested, and what it put live.
    since: int = 0
    runs: list[tests_run.Run] = field(default_factory=list)
    deploys: list[deploys.Deploy] = field(default_factory=list)
    #: Why it is not to be run yet, for him to read. "" to go ahead.
    stop: str = ""

    def ended(self, exit_code: int | None, output: str) -> None:
        """It has finished. ``exit_code`` is None when nobody can say, as in a terminal."""
        if exit_code is None or not (exit_code < 0 or exit_code in _STOPPED):
            for run in self.runs:
                self._note_run(run, _passed(run, exit_code, output))
        self._note_deploy(exit_code)

    def left_running(self, name: str) -> None:
        """It is in the background under this name. A deploy is under way already; how the tests
        in it go is written down when they have."""
        found = next((one for one in processes.mine(self.conversation_id) if one.name == name), None)
        if self.conversation_id and self.runs and found is not None:
            with _lock:
                _following.append(_Followed(self, found))
        self._note_deploy(None)

    def _note_run(self, run: tests_run.Run, passed: bool | None) -> None:
        evidence.note(
            self.conversation_id,
            "tests",
            {
                "command": self.command[:_COMMAND_CHARS],
                "scope": run.scope,
                "ok": passed is True,
                "areas": [_at_home(one) for one in run.areas],
                "runner": run.runner,
                "since": self.since,
                **({"unclear": True} if passed is None else {}),
            },
        )

    def _note_deploy(self, exit_code: int | None) -> None:
        if not self.deploys:
            return
        evidence.note(
            self.conversation_id,
            "deploy",
            {
                "command": self.command[:_COMMAND_CHARS],
                "since": self.since,
                "projects": sorted({_project(one.folder) for one in self.deploys}),
                **({"ok": exit_code == 0} if exit_code is not None else {}),
            },
        )
        self.deploys = []  # once, however many times it is told


@dataclass
class _Followed:
    begun: Begun
    process: Background
    #: Whether it is the `check` tool's own run, which a later call of it asks about again.
    by_check: bool = False


_following: list[_Followed] = []
_lock = threading.Lock()


def begin(command: str, folder: Path | None = None) -> Begun:
    """Read a command he is about to run. The caller runs it only when ``stop`` is empty.

    It reads any text a model can write, in front of every command, so its own mistakes are logged
    and the command goes ahead.
    """
    chat = session_context.current()
    try:
        return _begin(chat, command, folder or sandbox.base_dir()) if chat else Begun()
    except Exception:
        log.exception("could not read a command for tests and deploys")
        return Begun()


def _begin(chat: str, command: str, folder: Path) -> Begun:
    home = str(Path.home())
    calls = shell_reading.read(command, folder=str(folder), home=home, files=permissions.script_text)
    runs = tests_run.read(calls, home=home, files=permissions.script_text)
    going = deploys.read(calls, home=home, files=permissions.script_text)
    if not runs and not going:
        return Begun()
    settle(chat)
    begun = Begun(chat, command.strip(), _newest_edit(chat), runs, going)
    if going:
        begun.stop = _not_yet(begun, folder)
    return begun


def check(root: Path, run: Callable[[], dict]) -> dict:
    """The `check` tool's run of a suite, written down like any other. Returns what it answered.

    It may answer that the suite is still running, and be asked again later. That is the same run,
    so it is followed from the first answer and written down once.
    """
    chat = session_context.current()
    settle(chat)
    with _lock:
        again = any(one.by_check and one.begun.conversation_id == chat for one in _following)
    since = _newest_edit(chat)
    answer = run()
    if again:
        settle(chat)
        return answer
    try:
        command = _suite_command(root, str(answer.get("ran") or ""))
        calls = shell_reading.read(command, folder=str(root), files=permissions.script_text)
        begun = Begun(chat, command, since, tests_run.read(calls, files=permissions.script_text))
        if answer.get("status") == "running":
            _follow_the_suite(begun, str(answer.get("ran") or ""))
        elif "ok" in answer:
            begun.ended(0 if answer["ok"] else 1, "")
    except Exception:
        log.exception("could not write down a run of the tests")
    return answer


def _suite_command(root: Path, ran: str) -> str:
    return f"cd {shlex.quote(str(root))} && {ran}"


def _follow_the_suite(begun: Begun, ran: str) -> None:
    mine = [one for one in processes.mine(begun.conversation_id) if ran and one.command.endswith(ran)]
    if begun.conversation_id and begun.runs and mine:
        with _lock:
            _following.append(_Followed(begun, mine[-1], by_check=True))


def settle(conversation_id: str) -> None:
    """Write down the background runs of this conversation that have ended since anyone looked."""
    if not conversation_id:
        return
    with _lock:
        ended = [
            one
            for one in _following
            if one.begun.conversation_id == conversation_id and not one.process.running
        ]
        _following[:] = [one for one in _following if one not in ended]
    for one in ended:
        if not one.process._stopped:
            one.begun.ended(one.process.exit_code, _end_of(one.process.log))


def _end_of(path: Path) -> str:
    try:
        with path.open("rb") as held:
            held.seek(max(0, path.stat().st_size - _TAIL_BYTES))
            return held.read().decode(errors="replace")
    except OSError:
        return ""


def _passed(run: tests_run.Run, exit_code: int | None, output: str) -> bool | None:
    """Whether these tests passed. None when nothing says.

    The exit code is theirs only when the whole command succeeding means they did: behind a pipe it
    is `tail`'s. Then it is read from what they printed.
    """
    if exit_code == 0 and run.proves:
        return True
    said = tests_run.outcome(output)
    if exit_code in (0, None):
        return said
    # Something failed. These are cleared only if they said they passed and something came after.
    return said is True and run.gates


# ── what changed, and what has been tested ────────────────────────────────────


@dataclass(frozen=True)
class _Changed:
    """A file of code he changed, and the tests that would notice."""

    path: str
    #: The event of its last edit.
    at: int
    project: str
    #: The folder its suite runs from, and the runner, as `engine/run/testing` tells it.
    suite: str
    runner: str


def _newest_edit(conversation_id: str) -> int:
    return max((one["id"] for one in evidence.all_of(conversation_id, "edit", "built")), default=0)


def _changes(conversation_id: str) -> list[dict]:
    """His edits and his agents' work, oldest first. An agent's screens that nobody looked at are
    handed up as edits too (`services/screens`), and here they are in what it built already."""
    return [one for one in evidence.all_of(conversation_id, "edit", "built") if not _is_a_screen_of_his(one)]


def _is_a_screen_of_his(one: dict) -> bool:
    return one["kind"] == "edit" and bool(one.get("agent"))


def _is_here(path: str, copy: dict) -> bool:
    """Whether an agent's change to this file is in this folder yet. Asked of the content, as in
    `services/screens`: however a branch is brought in, the file stops being what the agent began from."""
    was = str(copy.get("was") or "")
    return os.path.isfile(path) and (not was or worktrees.blob_of(Path(path)) != was)


def _changed(conversation_id: str, projects: Iterable[str], upto: int | None = None) -> list[_Changed]:
    """The code he changed in these projects that has tests, each file once, with its last edit.

    A project is "" when nothing says which one a deploy is for, and then every change counts.
    """
    newest: dict[str, int] = {}
    for one in _changes(conversation_id):
        if upto is not None and one["id"] > upto:
            break
        copies = one.get("copies") or {}
        for path in one.get("paths") or []:
            if path not in copies or _is_here(path, copies[path]):
                newest[str(path)] = one["id"]
    wanted = set(projects)
    runs = evidence.all_of(conversation_id, "tests")
    found: dict[str, _Changed] = {}
    suites: dict[str, testing.Runner | None] = {}
    for written, at in newest.items():
        path = _at_home(written)
        project = str(git.project_of(path) or "") if os.path.isfile(path) else ""
        if not project or not (wanted & {"", project}):
            continue
        if not tests_run.would_notice(os.path.relpath(path, project)):
            continue
        suite = _suite_of(path, project, suites) or _ran_for(path, runs)
        if suite and (path not in found or found[path].at < at):
            found[path] = _Changed(path, at, project, *suite)
    return list(found.values())


def _suite_of(path: str, project: str, seen: dict[str, testing.Runner | None]) -> tuple[str, str] | None:
    """The nearest folder above a file that says how its tests are run, and by what.

    One that speaks the file's own language when there is one: a `tests` folder beside a page does
    not make the page Python's.
    """
    other: tuple[str, str] | None = None
    for folder in PurePosixPath(path).parents:
        where = str(folder)
        if where not in seen:
            seen[where] = testing.detect(Path(where))
        runner = seen[where]
        if runner is not None:
            if tests_run.speaks(runner.name, path):
                return where, runner.name
            other = other or (where, runner.name)
        if where == project:
            break
    return other


def _ran_for(path: str, runs: list[dict]) -> tuple[str, str] | None:
    """For a project whose files do not say how it is tested, and whose tests he ran all the same."""
    for run in runs:
        for area in run.get("areas") or []:
            if run.get("scope") == "whole" and path.startswith(f"{area}/"):
                return str(area), str(run.get("runner") or "")
    return None


def _same_runner(run: dict, one: _Changed) -> bool:
    return str(run.get("runner") or "") in (tests_run.ANY, one.runner)


def _after(run: dict, one: _Changed) -> bool:
    """Whether a run started when the file was already as it is."""
    return int(run.get("since", run["id"])) >= one.at


def _covers(run: dict, one: _Changed) -> bool:
    if run.get("scope") == "narrow" or not _same_runner(run, one):
        return False
    return any(tests_run.covers(str(area), one.path) for area in run.get("areas") or [])


def _is_whole_for(run: dict, one: _Changed) -> bool:
    """Whether a run was all of the tests of the part of the project this file is in.

    `./check server` counts for `server`: a folder was named, and it is everything there is there.
    """
    if not _same_runner(run, one) or not (
        run.get("scope") == "whole" or (run.get("scope") == "area" and not run.get("runner"))
    ):
        return False
    return any(f"{one.suite}/".startswith(f"{area}/") for area in run.get("areas") or [])


# ── before a deploy ───────────────────────────────────────────────────────────


def _not_yet(begun: Begun, folder: Path) -> str:
    """Why this deploy is not run yet, or "". Said once for each set of facts, and recorded as said."""
    chat = begun.conversation_id
    projects = {_project(one.folder or str(folder)) for one in begun.deploys}
    changed = _changed(chat, projects)
    if not changed:
        return ""
    runs = evidence.all_of(chat, "tests")
    first = min(one.at for one in begun.deploys)
    chained = [_as_event(run) for run in begun.runs if run.gates and _comes_before(run, begun, first)]
    untested = [
        one
        for one in changed
        if not any(_covers(run, one) and run.get("ok") and _after(run, one) for run in runs)
        and not any(_covers(run, one) for run in chained)
    ]
    if not untested:
        return ""
    about = _facts(untested, runs)
    if any(one.get("key") == "deploy" and one.get("about") == about for one in evidence.all_of(chat, "held")):
        return ""
    evidence.note(chat, "held", {"key": "deploy", "about": about})
    since = min(one.at for one in untested)
    return (
        "Not run yet: this puts live code that has changed since tests covering it last passed. "
        f"Changed: {_folders(untested)}. {_what_ran([run for run in runs if _started(run) >= since], chat)} "
        "Run the tests of those folders first, or send the same command again and it goes through."
    )


def _comes_before(run: tests_run.Run, begun: Begun, first: int) -> bool:
    """Tests that have to pass before the deploy in the same command: earlier on the line, or inside
    the deploy script itself."""
    return run.at < first or any(run.script and run.script == one.script for one in begun.deploys)


def _as_event(run: tests_run.Run) -> dict:
    return {"scope": run.scope, "runner": run.runner, "areas": [_at_home(one) for one in run.areas]}


def _started(run: dict) -> int:
    return int(run.get("since", run["id"]))


def _facts(untested: list[_Changed], runs: list[dict]) -> str:
    """Something that changes when there is news: another file, tests that passed since, tests that
    failed. Not when he edits the same file again, and not when he runs a few chosen tests."""
    covering = [run for run in runs if any(_covers(run, one) for one in untested)]
    passed = max((run["id"] for run in covering if run.get("ok")), default=0)
    newest = min(one.at for one in untested)
    red = any(_started(run) >= newest and not run.get("ok") and not run.get("unclear") for run in covering)
    files = hashlib.sha1("\n".join(sorted(one.path for one in untested)).encode()).hexdigest()[:12]
    return f"{files}:{passed}:{'failed' if red else ''}"


def _folders(changed: list[_Changed]) -> str:
    """Where the changes are, as folders of the project, with how many files in each."""
    several = len({one.project for one in changed}) > 1
    base = {
        one.project: str(PurePosixPath(one.project).parent) if several else one.project for one in changed
    }

    def named(pick: Callable[[_Changed], str]) -> dict[str, int]:
        count: dict[str, int] = {}
        for one in changed:
            where = os.path.relpath(pick(one), base[one.project])
            where = PurePosixPath(one.project).name if where == "." else where
            count[where] = count.get(where, 0) + 1
        return count

    count = named(lambda one: str(PurePosixPath(one.path).parent))
    if len(count) > _FOLDERS_NAMED:
        count = named(lambda one: one.suite)
    return ", ".join(f"{where} ({many} file{'s' * (many > 1)})" for where, many in sorted(count.items()))


def _what_ran(runs: list[dict], conversation_id: str) -> str:
    going = [f"`{one.begun.command}` is still running" for one in _running(conversation_id)]
    said = [f"`{run.get('command')}` ({_scope(run)}, {_result(run)}{_by(run)})" for run in runs[-3:]]
    if not said and not going:
        return "Nothing has been tested since."
    ran = f"Tests run since: {', '.join(said)}." if said else ""
    return " ".join(filter(None, [ran, *(f"{one}." for one in going)]))


def _scope(run: dict) -> str:
    return {"whole": "a whole suite", "area": "the tests of some folders"}.get(
        str(run.get("scope")), "chosen tests"
    )


def _result(run: dict) -> str:
    return "passed" if run.get("ok") else "result not seen" if run.get("unclear") else "failed"


def _by(run: dict) -> str:
    return f", run by the agent {run['by']}" if run.get("by") else ""


def _running(conversation_id: str) -> list[_Followed]:
    with _lock:
        return [
            one for one in _following if one.begun.conversation_id == conversation_id and one.process.running
        ]


# ── after one ─────────────────────────────────────────────────────────────────


def hold(conversation_id: str) -> Hold | None:
    """After a deploy, the whole suite has not passed since what went out last changed."""
    settle(conversation_id)
    went = [one for one in evidence.all_of(conversation_id, "deploy") if one.get("ok") is not False]
    if not went:
        return None
    last = went[-1]
    out = _changed(conversation_id, last.get("projects") or [""], upto=int(last.get("since", last["id"])))
    # A run in an agent's own copy was of that agent's work alone.
    every = evidence.all_of(conversation_id, "tests")
    runs = [run for run in every if not run.get("copy")]
    left = [
        one
        for one in out
        if not any(_is_whole_for(run, one) and run.get("ok") and _after(run, one) for run in runs)
    ]
    if not left:
        return None
    under_way = [_as_event(run) for one in _running(conversation_id) for run in one.begun.runs]
    if any(_is_whole_for(run, one) for run in under_way for one in left):
        return None
    where = _folders(left)
    red = [run for run in runs if any(_is_whole_for(run, one) and _after(run, one) for one in left)]
    red = [run for run in red if not run.get("unclear")]
    if red:
        fact = f"the whole test suite failed when it last ran (`{red[-1].get('command')}`)"
        said = f"You deployed, and {fact}. Say so in your answer, with what failed."
    else:
        fact = f"the whole test suite has not passed since the last change to {where}"
        if any(run.get("copy") and _is_whole_for(run, one) for run in every for one in left):
            fact += " (it ran in an agent's own copy, which is not the merged work)"
        suites = " and ".join(f"`{one}`" for one in sorted({one.suite for one in left}))
        said = (
            f"You deployed, and {fact}. Start it in the background now (the tests of {suites}, all of "
            "them), do not wait for it, and tell them how it went when it comes back, passed or failed."
        )
    # About the deploy, and not about how the suite went: whoever was asked to start it was asked in
    # the same breath to tell the result either way, and a second "say so" after they have is nagging.
    return Hold("tested", said, about=str(last["id"]), report=f"Deployed, and {fact}.")


# ── what an agent built ───────────────────────────────────────────────────────


def hand_up(agent: dict) -> None:
    """Put what an agent changed, and the tests it ran, in its handler's record when it reports.

    In the order they happened, because that is what says which change a run was of: the files
    changed before it are one event, those after it another. ``agent`` is the agent's row. A second
    report brings only what is new.
    """
    mine, handler = str(agent["id"]), str(agent.get("parent_id") or "")
    if not handler:
        return
    settle(mine)
    up = _GoingUp(agent, mine, handler)
    here = [one for one in evidence.all_of(handler, "built", "tests") if one.get("agent") == mine]
    up.placed = [(int(one["upto"]), one["id"]) for one in here if one["kind"] == "built"]
    told = max((int(one["upto"]) for one in here), default=0)
    new = [
        one
        for one in evidence.all_of(mine, "edit", "built", "tests", after=told)
        if not _is_a_screen_of_his(one)
    ]
    starts = {_started(one) for one in new if one["kind"] == "tests"}
    waiting: list[dict] = []
    for one in new:
        # A run is of what there was when it began, so what changed while it ran is kept apart.
        if one["kind"] == "tests" or (waiting and any(waiting[-1]["id"] <= at < one["id"] for at in starts)):
            up.changes(waiting)
            waiting = []
        if one["kind"] == "tests":
            up.run(one)
        else:
            waiting.append(one)
    up.changes(waiting)


@dataclass
class _GoingUp:
    """One agent's work on its way into its handler's record."""

    agent: dict
    mine: str
    handler: str
    #: The last of the agent's own events in each group of changes, and the event it became.
    placed: list[tuple[int, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        sources = [one for one in str(self.agent.get("agent_source") or "").splitlines() if one.strip()]
        own = str(self.agent.get("agent_worktree") or "") if self.agent.get("agent_branch") else ""
        self.copy = Path(own) if own and sources else None
        self.source = Path(sources[-1]) if sources else Path()
        self.name = str(self.agent.get("agent_name") or "agent")

    def changes(self, edits: list[dict]) -> None:
        paths: list[str] = []
        copies: dict[str, dict] = {}
        for path in dict.fromkeys(str(path) for one in edits for path in one.get("paths") or []):
            if self.copy is None:
                paths.append(path)
                continue
            home = str(worktrees.home_of(path, self.copy, self.source))
            was = worktrees.blob_at(self.copy, str(self.agent.get("agent_base") or ""), Path(path))
            if was and was == worktrees.blob_of(Path(path)):
                continue  # put back as it was
            paths.append(home)
            copies[home] = {"copy": path, "was": was}
        if paths:
            upto = edits[-1]["id"]
            self._note("built", {"paths": paths, "copies": copies, "upto": upto})
            made = evidence.last(self.handler, "built")
            self.placed.append((upto, made["id"] if made else 0))

    def run(self, run: dict) -> None:
        kept = {
            key: run[key] for key in ("command", "scope", "ok", "areas", "runner", "unclear") if key in run
        }
        since = max((here for theirs, here in self.placed if theirs <= _started(run)), default=0)
        alone = {"copy": True} if self.copy is not None or run.get("copy") else {}
        self._note("tests", {**kept, **alone, "since": since, "upto": run["id"]})

    def _note(self, kind: str, detail: dict) -> None:
        evidence.note(self.handler, kind, {**detail, "by": self.name, "agent": self.mine})


# ── whose files these are ─────────────────────────────────────────────────────


def _project(folder: str) -> str:
    """The project a deploy run from this folder is for, or "" when it could be any."""
    return str(git.project_of(f"{_at_home(folder)}/x") or "") if folder else ""


def _at_home(path: str) -> str:
    """The same place in the project itself, for one in another checkout of its repository.

    An agent edits and tests in a worktree, and the deploy is run from the project.
    """
    here = Path(os.path.realpath(path))
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            home = _repository_of(folder)
            here = home / here.relative_to(folder) if home else here
            break
    return _COPY.sub("/", str(here))


def _repository_of(checkout: Path) -> Path | None:
    """The repository this folder is another checkout of, which git writes in its `.git` file.
    None when it is a repository itself, whose `.git` is a folder."""
    try:
        said = (checkout / ".git").read_text(errors="replace")
    except OSError:
        return None
    home, inside, _ = said.partition("gitdir:")[2].strip().partition("/.git/worktrees/")
    return Path(home) if home and inside else None

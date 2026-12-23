"""Agents: conversations started by other conversations, and the mail between them.

An agent is a whole chat session. It has the persona, the tools, the skills, the plugins and the
settings every chat has, its own transcript, its own turns, and everything else that is keyed by
conversation. What makes it an agent is one column — `parent_id`, the session that started it —
and one rule that follows from it: **it talks to its handler and to its own agents, and to nobody
else.** The person talks to the chat they opened, which is the *conductor* of whatever tree grows
under it.

Everything said between two sessions goes through :func:`post`, as a row in `agent_mail`:

- downward, a ``task`` (what an agent was started with) or a ``message`` (anything after);
- upward, a ``report`` (an agent's turn ended and nothing under it is still busy), a ``question``
  (`ask` inside an agent), or a ``note`` (`agents` message to its handler, by name).

:func:`deliver` hands mail to its recipient: taken at the next round boundary of a turn already
running — the hook steering uses — or as the opening of a new turn when the recipient is idle.
Mail is persisted, so a report in flight when the process dies is delivered when it comes back
(:func:`recover`).

A turn opened by mail is a background turn: it is submitted to `kernel/turns`, and runs when a
slot is free. The turn machinery itself is the chat route's, which `kernel/turns` is handed at boot;
nothing here reaches up to it. A session whose agents are working does not hold a turn open for
them: it ends its turn (:func:`wait_for`) and the next report or question opens the next one. A
turn parked on a question to its handler gives its slot back while it waits (`turns.parked`).
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from kith.engine.run import processes as process_service
from kith.engine.run import terminals as terminal_service
from kith.infra.db import repositories as repo
from kith.infra.workspace import worktrees
from kith.infra.workspace.base import WorkspaceError
from kith.infra.workspace.paths import base_dir, root
from kith.kernel import changes, live_turns, session_context, turns
from kith.services import conversations, finishing, screens, steering, tested, touched, tuning
from kith.services.turn import stop as turn_stop
from kith.settings import AGENT_DB_PATH

log = logging.getLogger(__name__)

#: The lifecycle an agent's row carries, which is what has to survive a restart.
WORKING = "working"  # a turn is running, or is about to, or was when the process died
WAITING = "waiting"  # its own turn is over and its agents are still busy
DONE = "done"  # it reported; idle, and can be given more work
STOPPED = "stopped"  # its handler stopped it; a message resumes it
CLOSED = "closed"  # cleaned up — worktree and branch removed; a record only

#: What a handler is called in its agents' transcripts when it is the person's own chat.
CONDUCTOR = "conductor"

#: `agent_access` for an agent started to read: it works in its handler's folder, its writes are
#: refused at the permission gate and its commands run in a sandbox that cannot write. See
#: `pinned`, `infra/permissions.check_path` and `infra/confinement.read_only`.
READ = "read"

#: How long `ask` inside an agent waits for its handler. Long, because the answer may have to go
#: all the way up the chain to the person and come back; bounded, so a thread parked on a handler
#: that was closed or forgotten is not parked forever.
ASK_WAIT_SECONDS = 6 * 60 * 60

#: What an agent is told when Kith comes back up and finds it was working.
RESTART_NOTE = (
    "Kith restarted while you were working, and your turn was cut off. Your conversation above "
    "is intact up to the last step that finished — anything after it did not happen. Check where "
    "things stand (your worktree, `git status`) and carry on from there."
)

# --------------------------------------------------------------------------- #
# Reading the tree
# --------------------------------------------------------------------------- #


def row(conversation_id: str) -> dict | None:
    return repo.conversations.get(AGENT_DB_PATH, conversation_id) if conversation_id else None


def is_agent(conversation_id: str) -> bool:
    found = row(conversation_id)
    return bool(found and found.get("parent_id"))


def label(found: dict | None) -> str:
    """What a session is called by the sessions next to it: its agent name, or the conductor."""
    if not found:
        return "Kith"
    return str(found.get("agent_name") or "") if found.get("parent_id") else CONDUCTOR


def children(conversation_id: str, *, closed: bool = False) -> list[dict]:
    """The agents one session started, oldest first. Closed ones only when asked for."""
    rows = repo.conversations.children(AGENT_DB_PATH, conversation_id)
    return rows if closed else [one for one in rows if one.get("agent_state") != CLOSED]


def subtree(conversation_id: str) -> list[dict]:
    """Every agent under a session, deepest first — the order things are stopped and closed in."""
    out: list[dict] = []
    for child in children(conversation_id):
        out.extend(subtree(str(child["id"])))
        out.append(child)
    return out


def chain(conversation_id: str) -> list[dict]:
    """The sessions from the conductor down to this one, inclusive."""
    out: list[dict] = []
    seen: set[str] = set()
    here = row(conversation_id)
    while here and str(here["id"]) not in seen:
        seen.add(str(here["id"]))
        out.append(here)
        here = row(str(here.get("parent_id") or ""))
    return list(reversed(out))


def root_of(conversation_id: str) -> str:
    found = chain(conversation_id)
    return str(found[0]["id"]) if found else conversation_id


def find_child(handler_id: str, name: str, *, closed: bool = False) -> dict | None:
    wanted = str(name or "").strip().casefold()
    return next(
        (
            one
            for one in children(handler_id, closed=closed)
            if str(one.get("agent_name") or "").casefold() == wanted
        ),
        None,
    )


def state_of(found: dict) -> str:
    """Where an agent is, in one word: working, asking, queued, waiting, reported, stopped, closed.

    The live checks come first because the stored state lags them: a turn that has started is
    `working` before anything is written, and a parked question is not a state the row records.
    """
    child_id = str(found["id"])
    if asking(child_id):
        return "asking"
    if live_turns.current(child_id) is not None:
        return "working"
    if turns.is_queued(child_id):
        return "queued"
    return {
        WORKING: "working",
        WAITING: "waiting",
        DONE: "reported",
        STOPPED: "stopped",
        CLOSED: "closed",
    }.get(str(found.get("agent_state") or ""), str(found.get("agent_state") or "") or "reported")


def asking(conversation_id: str) -> bool:
    with _asking_lock:
        asked = _asking.get(conversation_id)
    return bool(asked and not asked.event.is_set())


def busy(found: dict) -> bool:
    """Whether an agent still has something happening, or about to."""
    conversation_id = str(found["id"])
    return (
        live_turns.current(conversation_id) is not None
        or asking(conversation_id)
        or found.get("agent_state") in (WORKING, WAITING)
        or bool(repo.agent_mail.waiting(AGENT_DB_PATH, conversation_id))
    )


def _busy_below(conversation_id: str) -> bool:
    return any(busy(child) for child in children(conversation_id) if child.get("agent_state") != STOPPED)


def tree(conversation_id: str) -> list[dict]:
    """The agents under a session, nested, as the interface draws them. Closed ones included."""
    out = []
    for child in repo.conversations.children(AGENT_DB_PATH, conversation_id):
        child_id = str(child["id"])
        out.append(
            {
                "id": child_id,
                "name": child.get("agent_name") or "",
                "state": child.get("agent_state") or "",
                "working": live_turns.current(child_id) is not None,
                "queued": turns.is_queued(child_id),
                "asking": asking(child_id),
                "model": child.get("agent_model") or "",
                "branch": child.get("agent_branch") or "",
                "worktree": child.get("agent_worktree") or "",
                "folder": child.get("agent_folder") or "",
                "lastSaid": child.get("last_said") or "",
                "createdAt": child.get("created_at") or "",
                "updatedAt": child.get("updated_at") or "",
                **usage(child),
                "task": _task_of(child_id),
                "agents": tree(child_id),
            }
        )
    return out


def usage(found: dict) -> dict:
    """A session's running totals, as the agent map shows them."""
    return {
        "tokens": int(found.get("tokens_total") or 0),
        "costUsd": round(float(found.get("cost_usd") or 0.0), 4),
        "seconds": round(float(found.get("turn_seconds") or 0.0), 1),
        "contextTokens": int(found.get("context_used") or 0),
        "modelUsed": str(found.get("model_used") or ""),
    }


def _task_of(conversation_id: str) -> str:
    """What an agent was started with — its first message from its handler."""
    for mail in repo.agent_mail.delivered(AGENT_DB_PATH, conversation_id, kind="task", limit=1):
        return str(mail.get("body") or "")
    return ""


# --------------------------------------------------------------------------- #
# Starting agents
# --------------------------------------------------------------------------- #

#: The longest agent name. A name is how its handler addresses it, not a description.
NAME_CHARS = 40

#: The agents a start was refused for want of a folder, by the session that asked. A brief is
#: thousands of characters and the missing piece is one path, so the retry passes only the path.
#: In memory: after a restart the retry is told to name its agents, as if none had been kept.
_kept: dict[str, list[dict]] = {}


def kept(handler_id: str) -> list[dict]:
    """The agents ``handler_id`` asked for and has yet to give a folder."""
    return _kept.get(handler_id, [])


def start(handler_id: str, specs: list[dict], folder: str = "") -> dict:
    """Start agents under ``handler_id``. One entry per spec: what was started, or why not.

    ``folder`` is where the work is — the repository the agents branch from, or the folder they
    share. Defaults to where the handler is working, or — when that is only the workspace itself —
    to the one project it has been writing in (see :func:`_where`). Refused when neither says;
    the specs are then kept for a retry that passes only ``folder`` (:func:`kept`).
    """
    where, worked_out = _where(handler_id, folder)
    if isinstance(where, str):
        _kept[handler_id] = specs
        return {
            "ok": False,
            "error": f"{where} Your agents and their tasks are kept: call start again with only `folder`.",
        }
    _kept.pop(handler_id, None)
    handler = row(handler_id) or {}
    project_id = repo.conversations.project_of(AGENT_DB_PATH, handler_id)
    started: list[dict] = []
    wants_own = any(str(spec.get("workspace") or "own") == "own" for spec in specs)
    left_out = worktrees.uncommitted(where) if wants_own else []
    for spec in specs:
        name = " ".join(str(spec.get("name") or "").split())[:NAME_CHARS]
        task = str(spec.get("task") or "").strip()
        if not name or not task:
            started.append({"name": name, "error": "every agent needs a name and a task"})
            continue
        if find_child(handler_id, name):
            started.append(
                {
                    "name": name,
                    "error": "you already have an open agent with that name — message it, or pick another",
                }
            )
            continue
        try:
            started.append(_start_one(handler_id, handler, where, project_id, name, task, spec))
        except WorkspaceError as exc:
            started.append({"name": name, "error": str(exc)})
    changes.publish("agents", root_of(handler_id))
    answer: dict = {"agents": started}
    if worked_out:
        answer["working_from"] = f"{where} — the project you have been writing in"
    if left_out:
        shown = ", ".join(left_out[:8]) + (f" and {len(left_out) - 8} more" if len(left_out) > 8 else "")
        answer["note"] = (
            f"Your checkout has uncommitted changes ({shown}). Agents with their own worktree "
            "started from your last commit and do not have them. If they need them, commit and "
            "tell them to `git merge` your branch."
        )
    return answer


def _where(handler_id: str, asked: str) -> tuple[Path | str, bool]:
    """The folder agents work from, or why it cannot be decided; and whether it was worked out.

    Named by the caller, or else wherever the caller is working. Never the bare workspace: a
    conversation bound to no project works from the workspace root, which is one repository
    holding many projects — and an agent branched from it gets a checkout of all of them (2.5 GB
    each, measured on 2026-10-20) and none of the repository the work is actually in. There the
    files the conversation has written say where the work is, when they are all in one project.
    """
    text = str(asked or "").strip()
    if text:
        chosen = Path(text).expanduser()
        if not chosen.is_absolute():
            chosen = Path(session_context.isolated_base() or base_dir()) / chosen
        if not chosen.is_dir():
            return f"There is no folder at {chosen}.", False
        return chosen, False
    here = Path(session_context.isolated_base() or base_dir())
    try:
        bare = here.resolve() == root().resolve()
    except OSError:
        bare = False
    if bare:
        projects = touched.written_in(AGENT_DB_PATH, handler_id)
        if len(projects) == 1:
            return projects[0], True
        wrote = (
            f" You have been writing in {len(projects)} projects: {', '.join(map(str, projects[:6]))}."
            if projects
            else ""
        )
        typed = session_context.sent_from_directory()
        hint = (
            f" This message came from a terminal in {typed} — if the work is there, pass that."
            if typed
            else ""
        )
        return (
            "Say which folder the work is in: pass `folder` (the project or repository the agents "
            f"should work from). This conversation is not bound to a project, so it is working from "
            f"the whole workspace, {here}.{wrote}{hint}"
        ), False
    return here, False


def _start_one(
    handler_id: str, handler: dict, folder: Path, project_id: int | None, name: str, task: str, spec: dict
) -> dict:
    from kith.services import task_list

    # After the handler's own words, which name the conversation and head the `[Your agents]` line.
    # Here rather than on the spec, which is kept and sent again when a start had no folder.
    if added := task_list.check_brief(handler_id, spec.get("step")):
        task = f"{task}\n\n{added}"
    made = conversations.start(AGENT_DB_PATH, task)
    agent_id = str(made["id"])
    repo.conversations.rename(AGENT_DB_PATH, agent_id, name)
    if project_id:
        repo.conversations.set_project(AGENT_DB_PATH, agent_id, project_id)
    fields: dict = {
        "parent_id": handler_id,
        "agent_name": name,
        "agent_state": WORKING,
        "agent_model": str(spec.get("model") or "").strip(),
    }
    workspace = str(spec.get("workspace") or "own")
    # Reading is inherited down the tree: an agent that may change nothing cannot get round that
    # by starting one that can.
    if workspace == READ or reads_only(handler):
        workspace = READ
        fields["agent_access"] = READ
    opened = None
    if workspace == "own":
        try:
            opened = worktrees.open_branch(agent_id, folder, name)
        except WorkspaceError:
            fields["agent_state"] = CLOSED
            repo.conversations.set_agent(AGENT_DB_PATH, agent_id, **fields)
            raise
    sources = [line for line in str(handler.get("agent_source") or "").splitlines() if line.strip()]
    if opened is not None:
        fields.update(
            agent_worktree=str(opened.copy),
            agent_folder=str(opened.folder),
            agent_branch=opened.branch,
            agent_base=opened.base,
            agent_source="\n".join([*sources, str(opened.source)]),
        )
    else:
        # Sharing the folder — by choice, or because there is no repository to branch. An agent
        # whose handler is itself in a worktree, sharing that same folder, shares that worktree,
        # pinned the same way; anywhere else it is only based there (see `pinned`).
        workspace = READ if workspace == READ else "shared"
        handler_worktree = str(handler.get("agent_worktree") or "")
        inside = bool(handler_worktree) and _within(folder, Path(handler_worktree))
        fields.update(
            agent_worktree=handler_worktree if inside else "",
            agent_folder=str(folder),
            agent_source="\n".join(sources) if inside else "",
        )
    repo.conversations.set_agent(AGENT_DB_PATH, agent_id, **fields)
    post(agent_id, handler_id, "task", task)
    return {
        "name": name,
        "id": agent_id,
        "workspace": workspace,
        "folder": fields["agent_folder"],
        **({"branch": opened.branch} if opened is not None else {}),
    }


def _within(folder: Path, parent: Path) -> bool:
    try:
        folder.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


@contextlib.contextmanager
def pinned(conversation_id: str) -> Iterator[None]:
    """Run a block in an agent's own folder: its worktree, or the folder it shares. A no-op for a chat."""
    found = row(conversation_id)
    if not found or not found.get("parent_id"):
        yield
        return
    worktree = str(found.get("agent_worktree") or "")
    folder = str(found.get("agent_folder") or "")
    with contextlib.ExitStack() as stack:
        if reads_only(found):
            stack.enter_context(session_context.reading_only())
        if worktree:
            sources = [line for line in str(found.get("agent_source") or "").splitlines() if line.strip()]
            stack.enter_context(
                session_context.working_from(worktree, mirror_of=sources, base=folder or None)
            )
        elif folder:
            stack.enter_context(session_context.based_in(folder))
        yield


def reads_only(found: dict | None) -> bool:
    """Was this agent started to read — able to look and run, unable to change anything?"""
    return bool(found) and str((found or {}).get("agent_access") or "") == READ


def model_for(alias: str) -> str:
    """The model an agent runs on: "" for the install's own, else an id.

    `main` is the install's model, `strong` and `fast` are the two settings that name others, and
    anything else is taken as a model id. A setting left blank falls back to the main model.
    """
    text = str(alias or "").strip()
    if text in ("", "main"):
        return ""
    if text == "strong":
        return str(tuning.value("strong_model") or "").strip()
    if text == "fast":
        return str(tuning.value("scout_model") or "").strip()
    return text


# --------------------------------------------------------------------------- #
# Mail
# --------------------------------------------------------------------------- #

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(conversation_id: str) -> threading.Lock:
    """One per conversation: "is a turn running — if not, start one" has to be one step."""
    with _locks_guard:
        return _locks.setdefault(conversation_id, threading.Lock())


def post(to_id: str, from_id: str, kind: str, body: str) -> str:
    """Leave mail for a session and hand it over if it can be. Returns what delivery did."""
    repo.agent_mail.post(AGENT_DB_PATH, to_id, from_id, kind, body)
    changes.publish("agents", to_id)
    return deliver(to_id)


def deliver(conversation_id: str) -> str:
    """Hand a session its mail. Returns ``live``, ``started``, ``queued``, ``held``, ``nothing`` or
    ``gone``.

    ``live``: a turn is running, and takes the mail at its next round boundary (or, if it is
    ending, at :func:`turn_ended`). ``held``: a stopped or closed agent keeps its mail until it is
    resumed. Otherwise a turn opens with the mail — now (``started``), or when a slot frees
    (``queued``). Mail for an agent waits in the agents' lane; mail for the person's own chat — a
    report reaching the conductor — in the wakes' lane, ahead of it.
    """
    found = row(conversation_id)
    if found is None:
        return "gone"
    if found.get("parent_id") and found.get("agent_state") in (STOPPED, CLOSED):
        return "held"
    with _lock(conversation_id):
        if live_turns.current(conversation_id) is not None:
            return "live"
        if not repo.agent_mail.waiting(AGENT_DB_PATH, conversation_id):
            return "nothing"
        if found.get("parent_id") and found.get("agent_state") != WORKING:
            repo.conversations.set_agent(AGENT_DB_PATH, conversation_id, agent_state=WORKING)
        lane = "agents" if found.get("parent_id") else "wake"
        return turns.submit(turns.Request(conversation_id, lane=lane, kind="mail"))


def take(conversation_id: str) -> list[dict]:
    """Deliver a session's waiting mail into its transcript, and return it as messages.

    Called by the turn — at the start of one opened by mail, and at each round boundary. From
    its handler, mail is recorded as ``user``: the handler is that agent's person. From its own
    agents (and from Kith), as ``system``: a wake, like a finished background task. Either way
    with a ``from`` naming the sender, so the interface can say who it was.
    """
    rows = repo.agent_mail.take(AGENT_DB_PATH, conversation_id)
    if not rows:
        return []
    out = []
    for mail in rows:
        role, text, sender = _render(conversation_id, mail)
        extra = {"from": sender} if sender else None
        conversations.record(AGENT_DB_PATH, conversation_id, role, text, extra=extra)
        out.append({"role": role, "content": text})
    changes.publish("agents", conversation_id)
    return out


_HEADINGS = {
    "task": "Your task, from {who}",
    "message": "From {who}",
    "report": "Report from your agent “{who}”",
    "question": "Question from your agent “{who}” — it is waiting for your answer. Reply with "
    "`agents` message; answer it yourself if you can, and `ask` up the chain only if you cannot",
    "note": "Note from your agent “{who}”",
    "resume": "Kith",
    "person": "From your person",
}


#: Mail from Kith itself that a running turn should hear: a reminder that fired, a background task
#: that finished. Its body is already the whole line (`scheduler.DUE`, `scheduler.FINISHED`), so it
#: is recorded as it stands and with no sender — exactly what waking an idle session records.
NOTICE = "notice"


def _render(conversation_id: str, mail: dict) -> tuple[str, str, dict | None]:
    if mail.get("kind") == NOTICE:
        return "system", str(mail.get("body") or "").strip(), None
    from_id = str(mail.get("from_id") or "")
    sender = row(from_id) if from_id else None
    who = label(sender)
    kind = str(mail.get("kind") or "message")
    me = row(conversation_id) or {}
    from_handler = bool(from_id) and from_id == str(me.get("parent_id") or "")
    heading = _HEADINGS.get(kind, "From {who}").format(who=who)
    text = f"[{heading}]\n\n{str(mail.get('body') or '').strip()}"
    return ("user" if from_handler else "system"), text, {"id": from_id, "name": who, "kind": kind}


# --------------------------------------------------------------------------- #
# Waiting for agents
# --------------------------------------------------------------------------- #


def wait_for(conversation_id: str, say: str = "") -> dict:
    """`agents` wait: hand over to the agents and end this turn; their mail starts the next one.

    It used to hold the turn open — parked in this call for up to an hour, woken by the first
    report. That was built on a measurement (2026-10-20): handlers *told* to end their turn while
    their agents worked did not, because ending a turn reads to a model as giving up, and with
    nothing else to do they read the code they had just handed out, 63 to 211 calls each. A wait
    is something to do, and that part was right.

    Holding the turn was the cost. For as long as an agent worked the conversation read as
    "working" with nothing happening in it, and — the part that hurt — nothing the person queued
    for *after* the turn could go, because the turn never ended: a research tree held one open
    for most of an hour on 2026-12-18.

    So waiting is still a call he makes, and what the call does is end the turn. `say` is what he
    leaves his person — who is on what — and the loop closes the turn on it, or on what he wrote
    beside the call (see `agent_loop.ENDS_TURN`). Nothing has to be woken: a report or a question is mail, and mail for
    a session with no turn running opens one (:func:`deliver`), which is how an agent has always
    been resumed. The next turn opens with that mail and the `[Your agents]` block.

    It only ends the turn when something is certain to start the next: an agent below is busy and
    nothing has arrived. Mail already waiting, something the person said, or nobody left working
    is an answer to act on now — returning those and ending anyway is a session asleep with work
    on its desk.
    """
    if not children(conversation_id):
        return {"ok": False, "error": "You have no open agents to wait for."}
    mail = repo.agent_mail.waiting(AGENT_DB_PATH, conversation_id)
    if mail:
        return {"ok": True, "arrived": _summary(mail)}
    if steering.waiting(conversation_id):
        return {"ok": True, "note": "Your person said something — it is next."}
    if not _busy_below(conversation_id):
        return {
            "ok": True,
            "note": "None of your agents is working any more, and nothing new has arrived.",
        }
    working = ", ".join(label(one) for one in children(conversation_id) if busy(one))
    return {
        "ok": True,
        "ends_turn": True,
        "say": str(say or "").strip(),
        "working": working,
        "note": f"Handed over. Still working: {working}. Your turn ended here; the next thing "
        "below is what they sent, or what your person said.",
    }


def _summary(mail: list[dict]) -> str:
    said = []
    for one in mail:
        who = label(row(str(one.get("from_id") or ""))) if one.get("from_id") else "Kith"
        said.append(f"{one.get('kind')} from {who}")
    return ", ".join(said) + " — it is below."


# --------------------------------------------------------------------------- #
# The end of a turn
# --------------------------------------------------------------------------- #

#: Agents whose turn was stopped by their handler, so the end of it is not a report.
_quiet: set[str] = set()


def turn_ended(conversation_id: str, *, stopped: bool = False, failed: str = "") -> None:
    """What happens when any turn ends: mail that arrived meanwhile, then — in an agent — the report.

    Called after the turn has released its readers, so a delivery here sees no turn running.
    """
    if deliver(conversation_id) in ("started", "queued", "live"):
        return
    found = row(conversation_id)
    if not found or not found.get("parent_id"):
        return
    state = found.get("agent_state")
    if state == CLOSED:
        return
    if conversation_id in _quiet or state == STOPPED:
        _quiet.discard(conversation_id)
        repo.conversations.set_agent(AGENT_DB_PATH, conversation_id, agent_state=STOPPED)
        changes.publish("agents", conversation_id)
        return
    if _busy_below(conversation_id):
        repo.conversations.set_agent(AGENT_DB_PATH, conversation_id, agent_state=WAITING)
        changes.publish("agents", conversation_id)
        return
    _report(found, stopped=stopped, failed=failed)


def _report(found: dict, *, stopped: bool, failed: str) -> None:
    conversation_id = str(found["id"])
    said = _last_said(conversation_id)
    notes: list[str] = []
    worktree, branch = str(found.get("agent_worktree") or ""), str(found.get("agent_branch") or "")
    if worktree and branch and Path(worktree).is_dir():
        left = worktrees.commit_leftovers(
            Path(worktree), f"{found.get('agent_name') or 'agent'}: work left uncommitted when it reported"
        )
        standing = worktrees.status(Path(worktree), str(found.get("agent_base") or ""))
        line = f"Branch `{branch}`: {standing['ahead']} commit(s) since it started"
        if left:
            line += f" (including {len(left)} file(s) it had left uncommitted, committed for it)"
        notes.append(line + f". Review with `git log -p HEAD..{branch}`, then `git merge {branch}`.")
    if failed:
        notes.append(f"Its turn ended on an error: {failed}")
    if stopped:
        notes.append("The person stopped its turn before it finished.")
    # From the record, not from what it says of itself: what it left unsettled, for its handler to
    # settle. And before the post, since the mail can start the handler's turn at once.
    notes += finishing.for_report(conversation_id)
    for part in (screens, tested):
        try:
            part.hand_up(found)
        except Exception:
            log.exception("could not hand up what agent %s left to its handler", conversation_id)
    body = said or "(It ended its turn without saying anything.)"
    if notes:
        body += "\n\n---\n" + "\n".join(notes)
    kept = _keep_report(found, body)
    if kept:
        body += (
            f"\n\n(Also saved whole at {kept} — hand that path on rather than having it written out again.)"
        )
    # Posted before the state moves to done, and the order matters: a handler whose own turn is
    # ending right now checks "is anything below me busy" — it must see either this mail or a
    # busy agent, never a done agent with no report.
    post(str(found["parent_id"]), conversation_id, "report", body)
    repo.conversations.set_agent(AGENT_DB_PATH, conversation_id, agent_state=DONE)
    changes.publish("agents", conversation_id)


def _keep_report(found: dict, body: str) -> str:
    """Write the report to a file of its own and return where, or "" if it could not be.

    A report lived only as mail in its handler's conversation. To give it to anyone else — the
    person's other tools, another agent, Claude Code — the first real tree (2026-10-27) sent four
    finished agents back for a whole second turn each, only to write out what they had just said.
    In Kith's data folder rather than the project: a shared agent is not meant to write in the
    person's checkout, and an agent's own worktree is deleted when it is closed. A later report
    from the same agent replaces the file, the way it replaces what its handler acts on.
    """
    from kith import settings as live

    name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(found.get("agent_name") or "agent")).strip("-") or "agent"
    target = live.DATA_DIR / "agent-reports" / f"{found['id']}-{name}.md"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body + "\n", encoding="utf-8")
    except OSError:
        return ""
    return str(target)


def _last_said(conversation_id: str) -> str:
    """The closing words of the agent's last turn — the round it ended on, not the whole turn."""
    for message in reversed(conversations.full_messages(conversation_id)):
        if message.get("role") == "assistant" and not message.get("tool_calls"):
            return str(message.get("content") or "").strip()
        if message.get("role") == "user":
            break
    return ""


# --------------------------------------------------------------------------- #
# Asking up the chain
# --------------------------------------------------------------------------- #


@dataclass
class _Asked:
    event: threading.Event
    answer: str | None = None
    #: Who answered, when it was not the handler the question went to — the person, writing to
    #: the agent directly.
    by: str = ""


_asking: dict[str, _Asked] = {}
_asking_lock = threading.Lock()


def ask_up(conversation_id: str, questions: list) -> dict:
    """`ask`, inside an agent: put the questions to its handler and wait for the answer."""
    found = row(conversation_id) or {}
    handler_id = str(found.get("parent_id") or "")
    handler = label(row(handler_id))
    text = _questions_text(questions)
    if not handler_id or not text:
        return {"ok": False, "error": "ask needs at least one question"}
    asked = _Asked(event=threading.Event())
    with _asking_lock:
        previous = _asking.get(conversation_id)
        _asking[conversation_id] = asked
    if previous is not None:
        previous.event.set()
    changes.publish("agents", conversation_id)
    try:
        post(handler_id, conversation_id, "question", text)
        # Its slot is free while it waits: the handler that has to answer may be queued for one.
        with turns.parked():
            answered = asked.event.wait(timeout=ASK_WAIT_SECONDS)
        if not answered:
            return {
                "ok": True,
                "answered": False,
                "note": f"No answer came from {handler}. Carry on with what you have, and say which way you went and why.",
            }
        if asked.answer is None:
            return {"ok": True, "answered": False, "note": "You were stopped before this was answered."}
        return {"ok": True, "answered": True, "from": asked.by or handler, "answer": asked.answer}
    finally:
        with _asking_lock:
            if _asking.get(conversation_id) is asked:
                del _asking[conversation_id]
        changes.publish("agents", conversation_id)


def _questions_text(questions: list) -> str:
    lines = []
    for number, one in enumerate(questions or [], start=1):
        if isinstance(one, str):
            question, options = one, []
        else:
            question = str((one or {}).get("question") or "").strip()
            options = [
                str(option.get("label") if isinstance(option, dict) else option).strip()
                for option in (one or {}).get("options") or []
            ]
        if not question:
            continue
        lines.append(f"{number}. {question}")
        if options:
            lines.append("   Options: " + " | ".join(option for option in options if option))
    return "\n".join(lines)


def release(conversation_id: str) -> None:
    """Let go of a turn parked on its handler — an open question.

    Called when the turn is stopped: the question is let go unanswered.
    """
    with _asking_lock:
        asked = _asking.get(conversation_id)
    if asked is not None:
        asked.answer = None
        asked.event.set()


def answer(conversation_id: str, text: str, *, by: str = "") -> bool:
    """Answer the question an agent is parked on. False if it is not waiting on one.

    ``by`` names who answered when it was not its handler, so the agent reads whose answer it is.
    """
    said = str(text or "").strip()
    if not said:
        return False
    with _asking_lock:
        asked = _asking.get(conversation_id)
    if asked is None or asked.event.is_set():
        return False
    asked.answer, asked.by = said, by
    asked.event.set()
    return True


# --------------------------------------------------------------------------- #
# The person, writing to an agent directly
# --------------------------------------------------------------------------- #

#: How an agent is told who answered its question, when it was the person and not its handler.
PERSON = "your person"

#: The `from` a message the person wrote to an agent is recorded with, so the window labels it as
#: theirs rather than drawing an unexplained bubble on the person's side.
PERSON_FROM = {"id": "", "name": "you", "kind": "person"}


def from_person(conversation_id: str, text: str) -> tuple[str, dict | None]:
    """What the person said, as an agent reads and records it: headed, with a `from`.

    Headed because nothing else would mark it as theirs. "No heading" cannot mean the person: the
    harness writes unheaded messages into an agent too — a background process finishing is one —
    and an agent's handler is its person in every other respect. In a chat of the person's own the
    words are returned unchanged, with no `from`.
    """
    found = row(conversation_id) or {}
    if not found.get("parent_id"):
        return text, None
    return f"[{_HEADINGS['person']}]\n\n{text}", {"from": dict(PERSON_FROM)}


def refuses_person(conversation_id: str) -> str:
    """Why the person cannot write to this agent, or "" when they can.

    Only a closed agent refuses: its worktree and branch are gone, so a turn would start in a
    folder that no longer exists. A stopped or finished one is started again, the way a message
    from its handler starts it.
    """
    found = row(conversation_id) or {}
    if found.get("agent_state") == CLOSED:
        return "This agent is closed for good — its worktree is gone. Start a new one from its conductor."
    return ""


def reopen(conversation_id: str) -> None:
    """Mark an idle agent working again, as a turn the person starts in it is about to."""
    found = row(conversation_id) or {}
    if not found.get("parent_id"):
        return
    # A stop its handler made while it was mid-turn would otherwise keep the turn the person is
    # starting from reporting: `turn_ended` reads the flag as "this one was stopped".
    _quiet.discard(conversation_id)
    if found.get("agent_state") != WORKING:
        repo.conversations.set_agent(AGENT_DB_PATH, conversation_id, agent_state=WORKING)
        changes.publish("agents", root_of(conversation_id))


def person_said(conversation_id: str, text: str, *, answered: bool = False) -> None:
    """Tell an agent's handler that the person wrote to the agent directly.

    Without it the handler's picture of its own agent goes stale: it would go on steering work the
    person has just redirected. Left as a note from the agent and **not delivered** — an idle
    handler is not started just to read it. A handler that is running takes it at its next step;
    one that is idle — which is how it waits for its agents — reads it with whatever starts it
    next, which is usually this agent's report.
    """
    found = row(conversation_id) or {}
    handler_id = str(found.get("parent_id") or "")
    said = str(text or "").strip()
    if not handler_id or not said:
        return
    how = "answered my question directly" if answered else "wrote to me directly"
    repo.agent_mail.post(AGENT_DB_PATH, handler_id, conversation_id, "note", f"Your person {how}:\n\n{said}")
    changes.publish("agents", handler_id)


def note_up(conversation_id: str, text: str) -> dict:
    """An agent telling its handler something, without waiting for anything back."""
    found = row(conversation_id) or {}
    handler_id = str(found.get("parent_id") or "")
    if not handler_id or not str(text or "").strip():
        return {"ok": False, "error": "nothing to say"}
    post(handler_id, conversation_id, "note", str(text).strip())
    return {"ok": True, "to": label(row(handler_id))}


# --------------------------------------------------------------------------- #
# What a handler does to its agents
# --------------------------------------------------------------------------- #


def message(handler_id: str, name: str, text: str) -> dict:
    """Say something to one of your agents: answers its open question, or steers or re-tasks it."""
    child = find_child(handler_id, name)
    if child is None:
        return {"agent": name, "error": f"you have no open agent called {name!r}"}
    if not str(text or "").strip():
        return {"agent": name, "error": "nothing to say"}
    child_id = str(child["id"])
    if answer(child_id, str(text)):
        return {"agent": name, "delivered": "answered the question it was waiting on"}
    if child.get("agent_state") == STOPPED:
        repo.conversations.set_agent(AGENT_DB_PATH, child_id, agent_state=WORKING)
    how = post(child_id, handler_id, "message", str(text).strip())
    return {
        "agent": name,
        "delivered": {
            "live": "it is working — it gets this at its next step",
            "started": "it was idle — this started it again",
            "queued": "it was idle — it starts again when a turn slot frees",
        }.get(how, how),
    }


def _targets(handler_id: str, names: list[str]) -> tuple[list[dict], list[str]]:
    wanted = [str(name or "").strip() for name in names or [] if str(name or "").strip()]
    if not wanted or any(name.casefold() == "all" for name in wanted):
        return children(handler_id), []
    found, missing = [], []
    for name in wanted:
        child = find_child(handler_id, name)
        if child is None:
            missing.append(name)
        else:
            found.append(child)
    return found, missing


def stop(handler_id: str, names: list[str]) -> dict:
    """Stop agents' turns, and everything under them. They stay resumable with a message."""
    targets, missing = _targets(handler_id, names)
    stopped = []
    for target in targets:
        for one in [*subtree(str(target["id"])), target]:
            _halt(str(one["id"]))
        stopped.append(str(target.get("agent_name") or ""))
    changes.publish("agents", root_of(handler_id))
    return {"stopped": stopped, **({"unknown": missing} if missing else {})}


def _halt(conversation_id: str) -> None:
    found = row(conversation_id)
    if not found or found.get("agent_state") in (CLOSED, DONE):
        # A finished agent has nothing to stop, and marking it stopped would hide that it
        # finished — "stop everything" is not "forget what already reported".
        return
    repo.conversations.set_agent(AGENT_DB_PATH, conversation_id, agent_state=STOPPED)
    if live_turns.current(conversation_id) is not None:
        _quiet.add(conversation_id)
    # The flag first, a turn still waiting for a slot dropped, and only then its own waits woken —
    # the order `turn_stop.stop` explains. The mail a dropped turn would have opened stays in the
    # mailbox, held while the agent is stopped.
    turn_stop.stop(conversation_id)
    release(conversation_id)
    end_what_it_runs(conversation_id)


def end_what_it_runs(conversation_id: str) -> list[str]:
    """End the commands an agent left running; the names that were still going. Nothing for a
    conversation that is not an agent: the person's own chat keeps its dev servers through Stop.

    An agent's turn stopping is not its work stopping. It had a four-minute tuning run going in
    the background when its handler stopped it, and that ran on after "Stopped" (18 Dec 2026).
    """
    found = row(conversation_id)
    if not found or not found.get("parent_id"):
        return []
    return [
        *process_service.processes.stop_everything_of(conversation_id),
        *terminal_service.terminals.close_all_of(conversation_id, his_only=True),
    ]


def close(handler_id: str, names: list[str], *, force: bool = False) -> dict:
    """Clean up agents for good: stop them, remove their worktrees and branches, close the records.

    Refused — per agent named — while anything in its subtree is still busy, or when a branch in
    it has commits that are not in the closing session's checkout, unless forced. Merging is the
    caller's job; this only refuses to throw unmerged work away by default.
    """
    targets, missing = _targets(handler_id, names)
    closed, refused = [], []
    for target in targets:
        name = str(target.get("agent_name") or "")
        group = [*subtree(str(target["id"])), target]
        if not force:
            working = [label(one) for one in group if busy(one) and one.get("agent_state") != STOPPED]
            if working:
                refused.append(
                    {"agent": name, "why": f"still working: {', '.join(working)} — stop first, or force"}
                )
                continue
            unmerged = [str(one.get("agent_branch")) for one in group if not _merged_home(one)]
            if unmerged:
                refused.append(
                    {
                        "agent": name,
                        "why": f"not merged into your checkout: {', '.join(unmerged)} — merge them, or force to discard",
                    }
                )
                continue
        for one in group:
            _close_one(one)
        closed.append(name)
    changes.publish("agents", root_of(handler_id))
    return {
        "closed": closed,
        **({"refused": refused} if refused else {}),
        **({"unknown": missing} if missing else {}),
    }


def _merged_home(found: dict) -> bool:
    """Whether an agent's branch is in the checkout it branched from — its handler's.

    Asked of that checkout, not of wherever the closing session happens to be working: a conductor
    bound to no project works from the whole workspace, and asking the workspace about a branch of
    another repository finds no such branch and answers "nothing to merge".
    """
    branch = str(found.get("agent_branch") or "")
    if not branch:
        return True
    sources = [line for line in str(found.get("agent_source") or "").splitlines() if line.strip()]
    return bool(sources) and worktrees.merged(branch, sources[-1])


def _close_one(found: dict) -> None:
    conversation_id = str(found["id"])
    _halt(conversation_id)
    # `_halt` leaves a finished agent alone, but closing is for good: a done agent's dev server
    # outlived it by days, holding its port.
    end_what_it_runs(conversation_id)
    # Yours on its page too: the folder they are in is about to go.
    terminal_service.terminals.close_all_of(conversation_id)
    repo.conversations.set_agent(AGENT_DB_PATH, conversation_id, agent_state=CLOSED)
    branch = str(found.get("agent_branch") or "")
    worktree = str(found.get("agent_worktree") or "")
    # Only an agent with a branch owns its worktree. One that shared its handler's folder names the
    # handler's worktree here, and must never remove it.
    if branch and worktree:
        worktrees.close(Path(worktree), branch)
    repo.agent_mail.take(AGENT_DB_PATH, conversation_id)


def forget(conversation_id: str) -> None:
    """A conversation is being deleted: close everything under it, and it too if it is an agent.

    Forced, because deleting the conversation is the person's decision about all of it — and an
    agent left running under a conversation that no longer exists would report to nobody, in a
    worktree nobody can reach to clean up.
    """
    _kept.pop(conversation_id, None)
    for one in [*subtree(conversation_id), *([row(conversation_id)] if is_agent(conversation_id) else [])]:
        if one:
            _close_one(one)


# --------------------------------------------------------------------------- #
# Restart
# --------------------------------------------------------------------------- #


def recover() -> int:
    """After a restart: resume every agent that was working, and deliver everything undelivered.

    Every one of them is queued rather than started, so a tree that was busy when the process died
    comes back a few turns at a time instead of all at once.

    Returns how many sessions were handed something.
    """
    for found in repo.conversations.agents_in(AGENT_DB_PATH, (WORKING,)):
        conversation_id = str(found["id"])
        if live_turns.current(conversation_id) is None and not repo.agent_mail.waiting(
            AGENT_DB_PATH, conversation_id
        ):
            repo.agent_mail.post(AGENT_DB_PATH, conversation_id, "", "resume", RESTART_NOTE)
    handed = 0
    for conversation_id in repo.agent_mail.addressees(AGENT_DB_PATH):
        if deliver(conversation_id) in ("started", "queued", "live"):
            handed += 1
    return handed


# --------------------------------------------------------------------------- #
# What a session is told
# --------------------------------------------------------------------------- #


def directive(conversation_id: str) -> str:
    """The framing an agent gets where a chat gets `CHAT_DIRECTIVE`; "" for a chat."""
    found = row(conversation_id)
    if not found or not found.get("parent_id"):
        return ""
    handler = label(row(str(found["parent_id"])))
    line = " → ".join(label(one) for one in chain(conversation_id)[:-1])
    me = str(found.get("agent_name") or "agent")
    where = str(found.get("agent_folder") or "")
    if reads_only(found):
        place = (
            f"You were started to read: you look at {handler}'s folder, {where}, and cannot change "
            "anything. Writing or deleting a file is refused, and your commands run in a sandbox "
            "that cannot write outside the temporary folders. Do not try to work round it — put "
            f"what should change in your report, and {handler} decides."
        )
    elif found.get("agent_branch"):
        place = (
            f"You work in your own git worktree, {where}, on branch `{found['agent_branch']}`. "
            f"Commit your work there as you go; {handler} merges your branch. Nobody else writes in "
            "it, and you do not write in anyone else's checkout."
        )
    else:
        place = (
            f"You share {handler}'s folder, {where}. Others may be working in it too, so change "
            "only what your task is about."
        )
    return (
        f"You are working as an agent: “{me}”, started by {handler} (the chain is {line} → you). "
        f"{handler} is your handler: its messages, headed with its name, are your instructions. "
        "Your person — the human the whole tree works for — can also write to you directly. Their "
        f"words arrive headed [From your person], and they come first; {handler} is told when they "
        "do. Your person reads your replies in this conversation, and your report still goes to "
        f"{handler}. To tell {handler} something before then without stopping, `agents` message "
        f"{handler} by name. "
        f"`ask` sends your question to {handler} and waits for the answer. When your "
        f"turn ends, your last message goes to {handler} as your report — so end with what you did, "
        "what you checked and how, and what is still open. If you start agents of your own, they "
        "report to you, and your report goes up once they have.\n\n"
        f"{place}\n\n"
        "1. Do the work. Read the files, run the commands, make the change, check it works.\n"
        f"2. When a choice would change what you build, or you are blocked, `ask` — it reaches "
        f"{handler}. A guess dressed as a decision costs the whole task.\n"
        "3. A condition you state is a condition you check. 'I still need to confirm Y' is your "
        "next action, not something to put in the report.\n"
        "4. Projects belong to the person's conversation: do not create or change one unless your "
        "task says to. Your `tasks` list is your own."
    )


#: How `state_of` reads in the `[Your agents]` block, where a word alone would leave him guessing.
_SAID = {
    "asking": "waiting for your answer",
    "queued": "queued — it starts when a turn slot frees",
    "waiting": "waiting on its own agents",
    "reported": "reported, idle",
}


#: How much of an agent's task its handler is shown each turn: enough to say what it owns.
_TASK_SHOWN = 180


def agents_block(conversation_id: str) -> str:
    """The `[Your agents]` block of the present state, or "" for a session with none open."""
    if not conversation_id:
        return ""
    kids = children(conversation_id)
    if not kids:
        return ""
    lines = [
        "[Your agents — what each is on. Something new that belongs to one of them goes to it with "
        "`agents` message; start another only for work none of them has. Their reports arrive on "
        "their own]"
    ]
    for child in kids:
        child_id = str(child["id"])
        state = _SAID.get(state_of(child), state_of(child))
        line = f"- {child.get('agent_name')}: {state}"
        # What it was asked to do. The name and its last words were all he had, and neither says
        # what an agent *owns* — so a new request could not be matched to the one already on it,
        # and after a fold the task he wrote was no longer in his own context either.
        task = " ".join(_task_of(child_id).split())
        if task:
            line += f" — on: {task[:_TASK_SHOWN]}{'…' if len(task) > _TASK_SHOWN else ''}"
        if child.get("agent_branch"):
            line += f", branch `{child['agent_branch']}`"
        under = len(subtree(child_id))
        if under:
            line += f", {under} agent(s) under it"
        said = " ".join(str(child.get("last_said") or "").split())
        if said:
            line += f" — last said: {said[:160]}"
        lines.append(line)
    return "\n".join(lines)

"""A conversation's own task list: tasks, each with a checklist, some handed to agents.

This replaced the project board on 2026-12-06. The board was a second home for work: tasks filed
across conversations, a planning gate a person had to pass before anything was pickable, briefs
mirrored into the repository, a sync for a second person's Kith. Measured on the day it went:
67 tasks stuck in planning, 44 "working" untouched for weeks, 6 ever approved — and every one of
the live ones in every prompt. The list now belongs to the conversation that is doing the work,
the way other agent harnesses keep theirs, and it goes when the conversation goes.

**No table.** The list is the result of the conversation's latest successful `tasks` call, read
back from its transcript. The transcript is append-only and already survives a fold, a crash and
a restart, so nothing here can disagree with what the conversation shows. A small cache sits in
front of it so a turn does not re-read its file on every call.

**Ids are positions.** `"2"` is the second task, `"2.3"` its third step. Replacing the list
renumbers it, which is what a person reading it expects.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from kith.kernel import changes, session_context

TODO, DOING, DONE = "todo", "doing", "done"

#: The tool's name, which is also how its results are found in a transcript.
TOOL = "tasks"
#: Tools whose result can carry the list: `tasks` itself, and `start_agents`, which links the
#: agents it starts to their steps and hands the list back so the link is in the transcript.
_CARRIERS = (TOOL, "agents", "start_agents")

#: Longest title or step text kept. A step is a line on a card, not a brief.
_TEXT = 300
#: Most tasks, and most steps under one task. Past this the list stops being a list.
_TASKS = 30
_STEPS = 40

_lock = threading.Lock()
#: conversation id -> its current list. Filled on first read, kept current by every write.
_cache: dict[str, list[dict]] = {}


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #


def current(conversation_id: str) -> list[dict]:
    """The conversation's list as the tool last left it, or [] when it has none."""
    if not conversation_id:
        return []
    with _lock:
        if conversation_id in _cache:
            return _copy(_cache[conversation_id])
    found = _from_transcript(conversation_id)
    with _lock:
        _cache.setdefault(conversation_id, found)
        return _copy(_cache[conversation_id])


def _from_transcript(conversation_id: str) -> list[dict]:
    """The list in the newest successful result that carries one (see `_CARRIERS`)."""
    from kith.services import conversations

    path = conversations.transcript_path(conversation_id)
    if not path.exists():
        return []
    latest: list[dict] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                # Cheap filter first: a long transcript is mostly lines this is not about.
                if '"tool_result"' not in line or '"tasks"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") != "tool_result" or event.get("name") not in _CARRIERS:
                    continue
                envelope = event.get("result") or {}
                body = envelope.get("result") if isinstance(envelope, dict) else None
                if envelope.get("ok") and isinstance(body, dict) and isinstance(body.get("tasks"), list):
                    latest = body["tasks"]
    except OSError:
        return []
    return latest


def forget(conversation_id: str) -> None:
    """Drop the cached copy — for a deleted conversation, and for tests."""
    with _lock:
        _cache.pop(conversation_id, None)


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #


def apply(conversation_id: str, args: dict) -> list[dict]:
    """Apply one `tasks` call and return the whole list after it.

    All or nothing: an unknown id, or an empty title, raises before anything changes, so a call
    that half-applied can never be what the next call builds on.
    """
    if not conversation_id:
        raise ValueError("there is no conversation to keep a task list for")
    tasks = current(conversation_id)
    check = next((one for one in tasks if one.get("check")), None)
    if args.get("tasks") is not None:
        tasks = _fresh(args["tasks"])
        # A re-plan keeps an unfinished check: losing it by not repeating it would make leaving it
        # out the easy way past it. One already ticked belonged to the work before.
        if check is not None and check["status"] != DONE:
            tasks.append({**check, "id": str(len(tasks) + 1)})
    if args.get("check") is not None:
        tasks = _with_check(tasks, str(args["check"] or "").strip())
    # `assign`, so the argument cannot be read as the `agents` tool; `agents` was its first name.
    links = args.get("assign") or args.get("agents") or {}
    if not isinstance(links, dict):
        raise ValueError('`assign` maps an id to an agent\'s name, e.g. {"1.2": "api"}')
    for key, name in links.items():
        _find(tasks, str(key))["agent"] = str(name or "").strip()[:40] or None
    for wanted, status in ((args.get("start"), DOING), (args.get("done"), DONE)):
        for key in _ids(wanted):
            found = _find(tasks, key)
            if status == DONE and found.get("check") and _looker(conversation_id, found) not in _LOOKED:
                continue  # left open, and `left_to_check` says why
            _set_status(tasks, key, status)
    tasks = _settle(tasks)
    with _lock:
        _cache[conversation_id] = _copy(tasks)
    # The card under the chat listens for this rather than waiting for its next poll.
    changes.publish("task", conversation_id)
    return tasks


def _with_check(tasks: list[dict], what: str) -> list[dict]:
    """The list with its fresh check set to `what`, always last; with "" it has none."""
    tasks = [one for one in tasks if not one.get("check")]
    if what:
        tasks.append(
            {
                "id": str(len(tasks) + 1),
                "title": f"A fresh agent checks: {what}"[:_TEXT],
                "status": TODO,
                "agent": None,
                "steps": [],
                "check": True,
            }
        )
    return tasks


def _looker(conversation_id: str, check: dict) -> str:
    """Where the agent on the check is, in `agents.state_of`'s words; "" when there is none."""
    from kith.services import agents

    name = check.get("agent")
    found = agents.find_child(conversation_id, name, closed=True) if name else None
    return agents.state_of(found) if found else ""


def _is_agent(conversation_id: str) -> bool:
    from kith.services import agents

    return bool((agents.row(conversation_id) or {}).get("parent_id"))


def _someone_looked(conversation_id: str) -> bool:
    """Whether any agent of this conversation, on the list or not, has finished and reported."""
    from kith.services import agents

    return any(agents.state_of(child) in _LOOKED for child in agents.children(conversation_id, closed=True))


def _reported_unlinked(conversation_id: str, tasks: list[dict]) -> list[str]:
    """Agents of this conversation that have reported and are on no step of the list, oldest first."""
    from kith.services import agents

    named = {
        str(one.get("agent") or "").casefold() for task in tasks for one in (task, *task.get("steps", []))
    }
    return [
        str(child.get("agent_name") or "")
        for child in agents.children(conversation_id, closed=True)
        if agents.state_of(child) in _LOOKED and str(child.get("agent_name") or "").casefold() not in named
    ]


#: States of an agent that has finished looking. A stopped one has not, and will not by itself.
_LOOKED = ("reported", "closed")


def left_to_check(conversation_id: str, tasks: list[dict], args: dict) -> str:
    """What to say when the work on the list is finished and nobody else has looked at it; else "".

    Said in the result of the call that finishes the rest, because that is the moment he goes on
    to write his report. It is not a refusal: everything else in the call was applied. A list that
    never had a check gets the question too, since most are laid out without one — except in an
    agent, whose part its handler has checked, and in a call that says `check` "" itself.
    """
    if not tasks:
        return ""
    check = next((one for one in tasks if one.get("check")), None)
    finished = all(one["status"] == DONE for one in tasks if one is not check)
    if check is None:
        if not finished or args.get("check") is not None or _is_agent(conversation_id):
            return ""
        if _someone_looked(conversation_id):
            return ""  # he put the look on the list as a step of his own, which is as good
        return (
            "The list is finished and nobody but you has looked at the result. If your person will "
            "open, play, use or rely on it, set `check` now and have a fresh agent try it before you "
            "report. If there is nothing for them to open, go on."
        )
    if check["status"] == DONE or not (finished or check["id"] in _ids(args.get("done"))):
        return ""
    state = _looker(conversation_id, check)
    if state in _LOOKED:
        return f'The agent on "{check["id"]}" has reported: fix what it found, then tick it.'
    if state and state != "stopped":
        return f'"{check["id"]}" stays open: {check["agent"]} is still on it ({state}). `agents` wait for it.'
    unlinked = _reported_unlinked(conversation_id, tasks)
    if unlinked:
        # Started without `step`, which 3 of 15 briefs in the replays were. Without this the check
        # could never be ticked, and the way out would be a second checker.
        return (
            f'"{check["id"]}" has no agent linked to it. If {" or ".join(unlinked)} was that look, fix '
            f'what it found, then `assign` {{"{check["id"]}": "{unlinked[-1]}"}} and tick it in one call.'
        )
    return (
        f'"{check["id"]}" is next, before you report: nobody but you has looked yet. Start one fresh agent with `step` '
        f'"{check["id"]}", `workspace` "read" (it sees the folder as it is, uncommitted work included) '
        "and the work's `folder`, and give it your person's own words and how to open it. Fix what it "
        "finds, then tick this. Your own run of it does not count: you know what you meant. If there "
        'is nothing here for anyone to look at, drop it with `check` "".'
    )


def _fresh(given: Any) -> list[dict]:
    if not isinstance(given, list):
        raise ValueError("`tasks` is a list of {title, steps}")
    if len(given) > _TASKS:
        raise ValueError(f"{len(given)} tasks is more than a list can hold ({_TASKS}); group them")
    out = []
    for at, one in enumerate(given, start=1):
        one = one if isinstance(one, dict) else {"title": one}
        title = str(one.get("title") or "").strip()[:_TEXT]
        if not title:
            raise ValueError(f"task {at} has no title")
        steps = one.get("steps") or []
        if not isinstance(steps, list) or len(steps) > _STEPS:
            raise ValueError(f"task {at}: `steps` is a list of at most {_STEPS} steps")
        made_steps = []
        for number, step in enumerate(steps, start=1):
            step = step if isinstance(step, dict) else {"text": step}
            text = str(step.get("text") or "").strip()[:_TEXT]
            if not text:
                raise ValueError(f"step {at}.{number} has no text")
            made_steps.append(
                {
                    "id": f"{at}.{number}",
                    "text": text,
                    "status": TODO,
                    "agent": str(step.get("agent") or "").strip()[:40] or None,
                }
            )
        out.append(
            {
                "id": str(at),
                "title": title,
                "status": TODO,
                "agent": str(one.get("agent") or "").strip()[:40] or None,
                "steps": made_steps,
            }
        )
    return out


def _ids(wanted: Any) -> list[str]:
    if wanted is None:
        return []
    if isinstance(wanted, (str, int, float)):
        wanted = [wanted]
    if not isinstance(wanted, list):
        raise ValueError('ids are a list, e.g. ["1.2", "2"]')
    return [_normal(key) for key in wanted]


def _normal(key: Any) -> str:
    """`1.20` written as a number arrives as 1.2; say ids as strings, but take 2 for "2"."""
    if isinstance(key, float) and key.is_integer():
        key = int(key)
    return str(key).strip()


def _find(tasks: list[dict], key: str) -> dict:
    key = _normal(key)
    for task in tasks:
        if task["id"] == key:
            return task
        for step in task["steps"]:
            if step["id"] == key:
                return step
    known = [t["id"] for t in tasks] + [s["id"] for t in tasks for s in t["steps"]]
    if not known:
        raise ValueError(f"no task {key!r}: the list is empty — set it up with `tasks` first")
    raise ValueError(f"no task or step {key!r}. The ids are: {', '.join(known)}")


def _set_status(tasks: list[dict], key: str, status: str) -> None:
    found = _find(tasks, key)
    if found.get("steps"):
        if status == DONE:
            for step in found["steps"]:
                step["status"] = DONE
        else:
            # Starting a task with steps starts its first unfinished one: the task's own status
            # is read off its steps, so setting it alone would be undone a line later.
            first = next((s for s in found["steps"] if s["status"] != DONE), None)
            if first is not None:
                first["status"] = DOING
    else:
        found["status"] = status


def _settle(tasks: list[dict]) -> list[dict]:
    """A task with steps takes its status from them."""
    for task in tasks:
        steps = task["steps"]
        if not steps:
            continue
        if all(s["status"] == DONE for s in steps):
            task["status"] = DONE
        elif any(s["status"] in (DOING, DONE) for s in steps):
            task["status"] = DOING
        else:
            task["status"] = TODO
    return tasks


def _copy(tasks: list[dict]) -> list[dict]:
    return json.loads(json.dumps(tasks))


# --------------------------------------------------------------------------- #
# Showing it
# --------------------------------------------------------------------------- #

_MARK = {TODO: "[ ]", DOING: "[~]", DONE: "[x]"}


def block(conversation_id: str) -> str:
    """The `[Your tasks]` block of the present state, or "" when there is no list.

    In the per-turn block rather than only in history, so a fold that summarises the call that
    set it up does not take the list with it.
    """
    tasks = current(conversation_id)
    if not tasks:
        return ""
    lines = ["[Your tasks — `tasks` to tick or change them]"]
    for task in tasks:
        lines.append(f"{_MARK.get(task['status'], '[ ]')} {task['id']}. {task['title']}{_who(task)}")
        lines += [
            f"    {_MARK.get(step['status'], '[ ]')} {step['id']} {step['text']}{_who(step)}"
            for step in task["steps"]
        ]
    return "\n".join(lines)


def _who(item: dict) -> str:
    return f" — agent {item['agent']}" if item.get("agent") else ""


def for_screen(conversation_id: str) -> dict:
    """The list with each linked agent's live state, for the card under the chat."""
    from kith.services import agents

    tasks = current(conversation_id)
    if not tasks:
        return {"tasks": []}

    def agent(name: str | None) -> dict | None:
        if not name:
            return None
        found = agents.find_child(conversation_id, name, closed=True)
        if found is None:
            return {"name": name, "id": None, "state": "not_started"}
        return {"name": name, "id": str(found["id"]), "state": agents.state_of(found)}

    for task in tasks:
        task["agent"] = agent(task.get("agent"))
        for step in task["steps"]:
            step["agent"] = agent(step.get("agent"))
    return {"tasks": tasks}


def in_this_turn() -> str:
    """The conversation a `tasks` call is about: the one whose turn is running."""
    return session_context.current()

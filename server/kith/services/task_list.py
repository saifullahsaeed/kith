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

**A step ends in one of three ways.** Done, not done with the reason, or waiting on the person with
the question. There was only the first until 2026-12-23, and a list was reported as done with a part
missing: the part had no other way to end, so it was ticked with the rest. All three settle a step,
so a list can finish, and only the first is ever shown as done.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from kith.kernel import changes, session_context

TODO, DOING, DONE = "todo", "doing", "done"
#: The other two ways a step ends: it will not be done, or it waits on the person.
NOT_DONE, NEEDS_YOU = "not_done", "needs_you"
#: Nothing more for him to do about it on this list.
SETTLED = (DONE, NOT_DONE, NEEDS_YOU)
#: What an ending is given with, and the key it is kept under. Proof is asked for and may be left
#: out; an ending that is not done says why, or it is the silence it was made to end.
_WORDS = {DONE: "proof", NOT_DONE: "reason", NEEDS_YOU: "question"}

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
    that half-applied can never be what the next call builds on. The one part that can be left out
    is the tick that would finish the list while something is unsettled; see :func:`_hold_back`.
    """
    return _applied(conversation_id, args)[0]


def call(conversation_id: str, args: dict) -> dict:
    """One `tasks` call as the tool answers it: the list after it, and what to say about it.

    What is said rides in this result because this is where it is read: the same request in the
    prompt moved 1 replay in 15, and in the result of the call that finishes the list 15 of 15.
    """
    tasks, held, moved = _applied(conversation_id, args)
    if held:
        note = held
    else:
        said = [left_to_check(conversation_id, tasks, args)]
        if moved and _finished(tasks):
            said.append(how_to_report(tasks))
        note = "\n".join(part for part in said if part)
    return {"tasks": tasks, "note": note} if note else {"tasks": tasks}


def _applied(conversation_id: str, args: dict) -> tuple[list[dict], str, bool]:
    """The list after one call, what held its last tick ("" for nothing), and whether any step or
    task changed where it stands."""
    if not conversation_id:
        raise ValueError("there is no conversation to keep a task list for")
    tasks = current(conversation_id)
    check = next((one for one in tasks if one.get("check")), None)
    if args.get("tasks") is not None:
        tasks = _fresh(args["tasks"])
        # A re-plan keeps an unfinished check: losing it by not repeating it would make leaving it
        # out the easy way past it. One already ended belonged to the work before.
        if check is not None and check["status"] not in SETTLED:
            tasks.append({**check, "id": str(len(tasks) + 1)})
    before = _copy(tasks)
    if args.get("check") is not None:
        tasks = _with_check(tasks, str(args["check"] or "").strip())
    # `assign`, so the argument cannot be read as the `agents` tool; `agents` was its first name.
    links = args.get("assign") or args.get("agents") or {}
    if not isinstance(links, dict):
        raise ValueError('`assign` maps an id to an agent\'s name, e.g. {"1.2": "api"}')
    for key, name in links.items():
        _find(tasks, str(key))["agent"] = str(name or "").strip()[:40] or None
    for key in _ids(args.get("start")):
        _start(tasks, key)
    for key, proof in _noted(args.get("done"), _WORDS[DONE]):
        found = _find(tasks, key)
        if found.get("check") and _looker(conversation_id, found) not in _LOOKED:
            continue  # left open, and `left_to_check` says why
        _end(tasks, key, DONE, proof)
    # After the ticks, so an item named in both ends as the more honest of the two.
    for status in (NOT_DONE, NEEDS_YOU):
        for key, words in _noted(args.get(status), _WORDS[status]):
            if not words:
                raise ValueError(f'`{status}` needs the {_WORDS[status]}: {{"{key}": "…"}}')
            _end(tasks, key, status, words)
    tasks = _settle(tasks)
    held = _hold_back(conversation_id, tasks, before)
    with _lock:
        _cache[conversation_id] = _copy(tasks)
    # The card under the chat listens for this rather than waiting for its next poll.
    changes.publish("task", conversation_id)
    return tasks, held, _stands(tasks) != _stands(before)


def _hold_back(conversation_id: str, tasks: list[dict], before: list[dict]) -> str:
    """Leave the last tick out when it would finish the work and the record says it is not finished.

    The rest of the call stands. What to say about it, or "" when nothing holds it. Asked only of a
    tick: ending the item as `not_done` never comes here, which is what makes it the way out for
    work that cannot be settled — no way to run the app, a model that cannot see a picture.
    """
    from kith.services import finishing

    was = {one["id"]: one for one in _leaves(before)}
    ticked = [
        one
        for one in _leaves(tasks)
        if one["status"] == DONE and was.get(one["id"], {}).get("status", TODO) != DONE
    ]
    if not ticked or not _work_settled(tasks):
        return ""
    holds = finishing.blocking(conversation_id)
    if not holds:
        return ""
    last = ticked[-1]
    for key in ("status", *_WORDS.values()):
        last.pop(key, None)
    old = was.get(last["id"], {})
    last.update({key: old[key] for key in _WORDS.values() if key in old}, status=old.get("status", TODO))
    _settle(tasks)
    facts = "\n".join(f"- {one.said}" for one in holds)
    return (
        f'"{last["id"]}" stays open: the record of what you did says the work is not finished.\n{facts}\n'
        f'Settle this, then tick "{last["id"]}" again. If it cannot be settled, end "{last["id"]}" as '
        "`not_done` with the reason."
    )


def _leaves(tasks: list[dict]) -> list[dict]:
    """What is ticked on a list: every step, and every task that has none."""
    return [one for task in tasks for one in (task.get("steps") or [task])]


def _stands(tasks: list[dict]) -> dict[str, str]:
    return {one["id"]: one["status"] for one in _leaves(tasks)}


def _work_settled(tasks: list[dict]) -> bool:
    """Whether everything on the list but the check has ended, one way or another."""
    return bool(tasks) and all(one["status"] in SETTLED for one in tasks if not one.get("check"))


def _anything_done(tasks: list[dict]) -> bool:
    return any(one["status"] == DONE for one in _leaves(tasks) if not one.get("check"))


def _finished(tasks: list[dict]) -> bool:
    """Whether nothing on the list is left for him. A check with nothing done to look at is not."""
    check = next((one for one in tasks if one.get("check")), None)
    return _work_settled(tasks) and (check is None or check["status"] in SETTLED or not _anything_done(tasks))


def still_open(conversation_id: str) -> list[dict]:
    """The steps nobody has ended yet, as `{id, text}`, for `services/open_steps`.

    The check is one of them once there is something done for it to look at.
    """
    tasks = current(conversation_id)
    return [
        {"id": one["id"], "text": str(one.get("text") or one.get("title") or "")}
        for one in _leaves(tasks)
        if one["status"] not in SETTLED and (not one.get("check") or _anything_done(tasks))
    ]


def how_to_report(tasks: list[dict]) -> str:
    """How to tell the person, said in the result of the call that finishes the list.

    2026-12-22: a report opened with server ids and hashes, and further down called a part "left"
    that needed nothing from anyone. He was about to write it when this call came back.
    """
    undone, waiting = _named(tasks, NOT_DONE), _named(tasks, NEEDS_YOU)
    # Not for a check that was left out: the work is done, and the report says nobody else looked.
    short = _named([one for one in tasks if not one.get("check")], NOT_DONE)
    said = [
        "Report in this order: first word done or not done"
        f"{' (this list says not done)' if short else ''}; what is not done and why; what waits on them; "
        "what they can open or try; ids, hashes and server names last or not at all."
    ]
    if undone:
        said.append(f"Not done: {', '.join(undone)}.")
    if waiting:
        said.append(f"Waiting on them: {', '.join(waiting)}.")
    said.append("Anything you would call left or next that needs nothing from them, do now instead.")
    bare = [
        task["id"]
        for task in tasks
        if task["status"] == DONE
        and not task.get("check")
        and not any(one.get("proof") for one in (task, *task["steps"]))
    ]
    if bare:
        said.append(
            f"No proof on the list for {', '.join(bare)}: say what you ran or opened, or that you did not."
        )
    return " ".join(said)


def _named(tasks: list[dict], status: str) -> list[str]:
    """The ids that ended as `status`: the task when all of it did, else its steps."""
    out: list[str] = []
    for task in tasks:
        ended = [one["id"] for one in _leaves([task]) if one["status"] == status]
        out += [task["id"]] if ended and len(ended) == len(_leaves([task])) else ended
    return out


#: How the check's title opens; what follows is what to try, in the person's own words.
_CHECKS = "A fresh agent checks: "

#: What every checker is told, whatever the one who started it wrote. See :func:`check_brief`.
_CHECKER = """---
[Added by Kith: you are the check on this work. The one who built it does not write this part.]

- Open every screen that changed, wide and narrow, and say what looks wrong on each, not only what is broken.
- Press every new or changed control and confirm the effect where it should land: the record, the server, \
the file, the other screen. A message on the screen that says it worked is not the effect.
- A control with nothing behind it is a critical finding.
- Do not press what would delete, send, pay, publish or change real data on a live system, or on one you \
cannot tell is not live. Follow that control through the code to what it calls, and report it as traced, not pressed.
- Go through what was promised, below, one verdict for each. The proof beside a line is the builder's claim: \
confirm it yourself. Say whether what is marked not done is all that is missing.
- End with what you did not check, and why."""


def check_brief(conversation_id: str, step: Any) -> str:
    """What to add to the task of the agent started on the check, or "" for any other step.

    2026-12-22: screens went live with controls that had nothing behind them. A checker's task is
    written by the one who built the work, and leaves out what the work left out. So this part is
    added here, with the list it is held against, which the agent cannot otherwise see.
    """
    tasks = current(conversation_id)
    check = next((one for one in tasks if one.get("check")), None)
    if check is None or _normal(step) != check["id"]:
        return ""
    work = [one for one in tasks if one is not check]
    promised = [f"Good means: {check['title'].removeprefix(_CHECKS)}", *_lines(work, proof=True)]
    return "\n".join([_CHECKER, "", "What was promised:", *promised])


def _with_check(tasks: list[dict], what: str) -> list[dict]:
    """The list with its fresh check set to `what`, always last; with "" it has none."""
    tasks = [one for one in tasks if not one.get("check")]
    if what:
        tasks.append(
            {
                "id": str(len(tasks) + 1),
                "title": f"{_CHECKS}{what}"[:_TEXT],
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
    finished = _work_settled(tasks)
    if finished and not _anything_done(tasks):
        return ""  # all of it waits or was dropped, so there is nothing to look at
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
    if check["status"] in SETTLED or not (finished or check["id"] in _ids(args.get("done"))):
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


def _noted(wanted: Any, word: str) -> list[tuple[str, str]]:
    """Ids with what was said about each: `["1.2"]`, `[{"id": "1.2", word: "…"}]` or `{"1.2": "…"}`.

    Every shape for every argument, because a model that has used one of them uses it for the next:
    the list of ids is what `done` was until 2026-12-23, and the map is what `assign` is.
    """
    if wanted is None:
        return []
    if isinstance(wanted, dict):
        wanted = [wanted] if "id" in wanted else [{"id": key, word: said} for key, said in wanted.items()]
    elif isinstance(wanted, (str, int, float)):
        wanted = [wanted]
    if not isinstance(wanted, list):
        raise ValueError('ids are a list, e.g. ["1.2", "2"]')
    out = []
    for one in wanted:
        one = one if isinstance(one, dict) else {"id": one}
        out.append((_normal(one.get("id")), str(one.get(word) or "").strip()[:_TEXT]))
    return out


def _ids(wanted: Any) -> list[str]:
    return [key for key, _ in _noted(wanted, "")]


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


def _start(tasks: list[dict], key: str) -> None:
    found = _find(tasks, key)
    if not found.get("steps"):
        found["status"] = DOING
        return
    # Starting a task with steps starts its first open one: the task's own status is read off its
    # steps, so setting it alone would be undone a line later.
    first = next((one for one in found["steps"] if one["status"] not in SETTLED), None)
    if first is not None:
        first["status"] = DOING
        return
    ended = [one["id"] for one in found["steps"] if one["status"] != DONE]
    if ended:
        raise ValueError(
            f'nothing in "{key}" is open; to take a step up again, start it by id: {", ".join(ended)}'
        )


def _end(tasks: list[dict], key: str, status: str, words: str) -> None:
    """End one item. On a task with steps it ends the steps still open, and leaves the others as
    they ended: ticking a task must not turn the step he could not do into one he did."""
    found = _find(tasks, key)
    steps = found.get("steps")
    if not steps:
        found["status"] = status
        still = [found]
    else:
        still = [one for one in steps if one["status"] not in SETTLED]
        if status != DONE and not still:
            raise ValueError(
                f'every step of "{key}" has ended already; name the one you mean: '
                f"{', '.join(one['id'] for one in steps)}"
            )
        for one in still:
            one["status"] = status
        if _from_steps(steps) == status:
            still = [found]  # said once, on the item he named, rather than on every step under it
    if words:
        for one in still:
            one[_WORDS[status]] = words


def _from_steps(steps: list[dict]) -> str:
    """Where a task stands, read off its steps. Done only when every one of them is."""
    states = {one["status"] for one in steps}
    if states == {DONE}:
        return DONE
    if states <= set(SETTLED):
        return NEEDS_YOU if NEEDS_YOU in states else NOT_DONE
    return DOING if states & {DOING, DONE} else TODO


def _settle(tasks: list[dict]) -> list[dict]:
    """A task with steps takes its status from them, and an item keeps only the words that belong to
    how it stands: a step started again is no longer waiting on the answer it was given."""
    for task in tasks:
        if task["steps"]:
            task["status"] = _from_steps(task["steps"])
        for one in (task, *task["steps"]):
            for status, word in _WORDS.items():
                if one["status"] != status:
                    one.pop(word, None)
    return tasks


def _copy(tasks: list[dict]) -> list[dict]:
    return json.loads(json.dumps(tasks))


# --------------------------------------------------------------------------- #
# Showing it
# --------------------------------------------------------------------------- #

_MARK = {TODO: "[ ]", DOING: "[~]", DONE: "[x]", NOT_DONE: "[-]", NEEDS_YOU: "[?]"}


def block(conversation_id: str) -> str:
    """The `[Your tasks]` block of the present state, or "" when there is no list.

    In the per-turn block rather than only in history, so a fold that summarises the call that
    set it up does not take the list with it.
    """
    tasks = current(conversation_id)
    if not tasks:
        return ""
    return "\n".join(["[Your tasks — `tasks` to tick or change them]", *_lines(tasks)])


def _lines(tasks: list[dict], *, proof: bool = False) -> list[str]:
    lines = []
    for task in tasks:
        for one, start in ((task, f"{task['id']}. {task['title']}"), *_steps_of(task)):
            indent = "" if one is task else "    "
            shown = f" — shown by: {one['proof']}" if proof and one.get("proof") else ""
            lines.append(f"{indent}{_MARK.get(one['status'], '[ ]')} {start}{_who(one)}{_why(one)}{shown}")
    return lines


def _steps_of(task: dict) -> list[tuple[dict, str]]:
    return [(step, f"{step['id']} {step['text']}") for step in task["steps"]]


def _who(item: dict) -> str:
    return f" — agent {item['agent']}" if item.get("agent") else ""


def _why(item: dict) -> str:
    """What an ending that is not done was given with. Proof is left out: this block is paid for on
    every round, and the call that finishes the list hands back the whole of it."""
    if item.get("reason"):
        return f" — not done: {item['reason']}"
    return f" — waiting on your person: {item['question']}" if item.get("question") else ""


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

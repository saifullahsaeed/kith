"""Starting agents, talking to them, stopping them, cleaning up after them.

Every session has these — the person's chat and every agent alike — because an agent is a whole
session and decides for itself whether its part of the work splits again. The strategy for when
and how to use them is not here: it is the strategy skill, in every session's system prompt, so it
can be changed without changing code. See `services/agents` for the mechanism.

Names are relative to the caller. A session can address its own agents and nobody else's: the
line of communication runs one link at a time, up and down the tree.
"""

from __future__ import annotations

from pathlib import Path

from kith.kernel import session_context
from kith.services import agents
from kith.tools import actions
from kith.tools.registry import tool

_NAMES = {
    "type": "array",
    "items": {"type": "string"},
    "description": 'Names of your agents, or ["all"] for every open one.',
}


def _here() -> str:
    return session_context.current()


#: What `agents` start says, kept whole: the old `start_agents` text, measured.
_START_TEXT = (
    "Start agents — full sessions like you, with every tool and skill you have — to work on "
    "parts of the task in parallel. Each gets its own conversation and, inside a git "
    "repository, its own worktree on a new branch from your last commit. This call then "
    "WAITS: it returns when the first of them reports or asks you something, and that report "
    "or question is right below. Handle it, then call `agents` wait for the next. Follow the "
    "agent strategy in your instructions for when to do this and how to split the work. Two uses: "
    "parts that can move at the same time, and one fresh agent to try what you built — alone or "
    "not — before you tell your person it is ready. Build a small or tightly coupled task "
    "yourself, and still have it tried."
)
_START_PARAMS = {
    "agents": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Short and unique among your agents — how you address it later.",
                },
                "task": {
                    "type": "string",
                    "description": (
                        "Everything it needs, self-contained: the goal and why, what exists "
                        "already (paths), the contract it must keep to, what it owns and must "
                        "not touch, how to check its work, and what done means. It cannot see "
                        "this conversation."
                    ),
                },
                "workspace": {
                    "type": "string",
                    "enum": ["own", "read", "shared"],
                    "description": (
                        "own (default): its own worktree and branch, which you merge. read: it "
                        "looks at your folder and can change nothing — writes are refused and "
                        "its commands run sandboxed; for research, review and verification. "
                        "shared: it works in your folder and may write there — only for files "
                        "outside version control, such as scratch notes."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": "main (default), strong, fast, or a model id.",
                },
                "step": {
                    "type": "string",
                    "description": "The id on your task list it is doing ('1.2') — linked there, "
                    "so its state shows beside that step.",
                },
            },
            "required": ["name", "task"],
        },
    },
    "folder": {
        "type": "string",
        "description": (
            "Where the work is: the project folder or repository they branch from or "
            "share. Defaults to where you are working, or with no project open, to the one "
            "you have been writing in."
        ),
    },
    "wait": {
        "type": "boolean",
        "description": (
            "Default true. false returns at once — only for work of your own that does not overlap theirs."
        ),
    },
}


def start_agents(path: Path, args: dict):
    here = _here()
    if not here:
        return {"ok": False, "error": "Agents can only be started from a conversation."}
    # None named: the ones a start refused for want of a folder, now that it has one.
    specs = [one for one in args.get("agents") or [] if isinstance(one, dict)] or agents.kept(here)
    if not specs:
        return {"ok": False, "error": "Name at least one agent and its task."}
    answer = agents.start(here, specs, folder=str(args.get("folder") or ""))
    # Waiting is the default because telling a handler to wait did not make it wait: on the first
    # real runs handlers read the code they had handed out, or ran `sleep` in a loop, while their
    # agents worked. A call that does not return until there is something to act on is the shape
    # of waiting; `wait: false` is the way out for work of its own.
    started = [one for one in answer.get("agents") or [] if "error" not in one]
    _link_steps(here, specs, started, answer)
    if started and args.get("wait", True) is not False:
        answer["waited"] = agents.wait_for(here)
    return answer


def _link_steps(here: str, specs: list[dict], started: list[dict], answer: dict) -> None:
    """Put each started agent on the task-list step it was given.

    The list rides back in the answer, because a conversation's list is read off its newest
    result that carries one (`services/task_list`) — a link made here and kept only in memory
    would be gone after a restart. A step that does not exist is said, not fatal: the agents
    are already running, and refusing now would only lose that.
    """
    from kith.services import task_list

    names = {str(one.get("name") or "").casefold() for one in started}
    links = {
        str(spec["step"]).strip(): str(spec.get("name") or "")
        for spec in specs
        if spec.get("step") and str(spec.get("name") or "").casefold() in names
    }
    if not links:
        return
    try:
        answer["tasks"] = task_list.apply(here, {"assign": links})
    except ValueError as wrong:
        answer["tasks_note"] = f"not linked on your task list: {wrong}"


def message_agents(path: Path, args: dict):
    here = _here()
    if not here:
        return {"ok": False, "error": "There are no agents outside a conversation."}
    said = [
        _say(here, str(one.get("agent") or ""), str(one.get("text") or ""))
        for one in args.get("messages") or []
        if isinstance(one, dict)
    ]
    return {"messages": said}


def _say(here: str, name: str, text: str) -> dict:
    """One message: to one of your agents, or — inside an agent — up to the one that started it.

    Up is the direction an agent reaches for. On the first real tree (2026-10-27) 17 of 148 agents
    sent an early finding with `message_agents(agent="conductor")` and every one was refused as
    "you have no open agent called 'conductor'". The note channel was there all along, as
    `reach_out` (removed 2026-12-06) — whose description said "your person", so one agent in 148
    used it. This is the channel now. Your own agent of the same name still wins.
    """
    if agents.find_child(here, name) is None and _is_my_handler(here, name):
        sent = agents.note_up(here, text)
        if not sent.get("ok"):
            return {"agent": name, "error": str(sent.get("error") or "not sent")}
        return {
            "agent": name,
            "delivered": "a note — it reaches them at their next step, and your work goes on",
        }
    return agents.message(here, name, text)


def _is_my_handler(here: str, name: str) -> bool:
    parent = str((agents.row(here) or {}).get("parent_id") or "")
    return bool(parent) and name.strip().casefold() == agents.label(agents.row(parent)).casefold()


def stop_agents(path: Path, args: dict):
    here = _here()
    if not here:
        return {"ok": False, "error": "There are no agents outside a conversation."}
    return agents.stop(here, _names(args))


def close_agents(path: Path, args: dict):
    here = _here()
    if not here:
        return {"ok": False, "error": "There are no agents outside a conversation."}
    return agents.close(here, _names(args), force=bool(args.get("force")))


def _start(path: Path, args: dict):
    """`new` is the list to start. Called `agents` while it was its own tool, and renamed when it
    joined this one: measured 2026-12-06, a model given an `agents` array of objects for `start`
    put the names it meant to close into it as objects too."""
    given = args.get("new") if args.get("new") not in (None, "", []) else args.get("agents")
    return start_agents(path, {**args, "agents": given or []})


def _names(args: dict) -> list[str]:
    """`names`, or the `agents` list of names stop and close took before `start` joined this tool
    and `agents` came to mean the agents to start."""
    given = args.get("names") or [one for one in args.get("agents") or [] if isinstance(one, str)]
    return [str(one) for one in given]


def wait_for_agents(path: Path, args: dict):
    here = _here()
    if not here:
        return {"ok": False, "error": "There are no agents outside a conversation."}
    return agents.wait_for(here, float(args.get("minutes") or 20))


_ACTIONS = {
    "start": (lambda path, args: _start(path, args), ()),
    "message": (message_agents, ("messages",)),
    "wait": (wait_for_agents, ()),
    "stop": (stop_agents, ()),
    "close": (close_agents, ()),
}
actions.MERGED.add("agents")


@tool(
    "agents",
    (
        "Agents working beside you: `start` them, then `message`, `wait` for, `stop` or `close` "
        "them.\n\n`start`: "
        + _START_TEXT
        + "\n\nThen, your running agents. `message`: steer one while it works, answer its question, "
        "or send a finished or stopped one back with more to do — it keeps what it knows. Inside an agent, "
        "message the one that started you to send a finding early. `wait`: hold your turn until "
        "one reports or asks, or `minutes` pass (default 20, max 60) — instead of reading their "
        "code meanwhile. `stop`: halt their turns; worktrees stay. `close`: when everything is "
        "merged, remove their worktrees and branches for good."
    ),
    {
        "action": actions.action(_ACTIONS, "What to do."),
        "messages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "agent": {"type": "string", "description": "The agent's name."},
                    "text": {"type": "string", "description": "What to tell it."},
                },
                "required": ["agent", "text"],
            },
            "description": "message: one entry per agent.",
        },
        "new": {**_START_PARAMS["agents"], "description": "start: the agents to start, one entry each."},
        "folder": {
            **_START_PARAMS["folder"],
            "description": "start: " + _START_PARAMS["folder"]["description"],
        },
        "wait": {**_START_PARAMS["wait"], "description": "start: " + _START_PARAMS["wait"]["description"]},
        "minutes": {"type": "number", "description": "wait: the longest to wait."},
        "names": {**_NAMES, "description": 'stop / close: names, or ["all"].'},
        "force": {
            "type": "boolean",
            "description": "close: even if working or unmerged — discards that work.",
        },
    },
    required=("action",),
)
def agents_tool(path: Path, args: dict):
    return actions.dispatch("agents", path, args, _ACTIONS)

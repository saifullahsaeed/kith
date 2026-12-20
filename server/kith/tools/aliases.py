"""Tool names Kith reaches for that do not exist.

Spelling distance cannot fix these: `run_command` and `shell` share no letters, and
`mark_task_as_doing` is not a typo for `tasks` — they are the names another
system would have used. Both entries at the top were observed in real ticks; the
rest are the obvious neighbours of the same guesses.

Kept separate from the registry so adding an alias never risks touching dispatch.

Two kinds of thing live here, and the difference is whether we can *do* the call or only
name the tool that could. `ALIASES` is a guess at what he meant — a suggestion, spent on a
round he loses. `RETIRED` is a tool that used to exist and whose job another tool now does
with arguments we can work out from these, so the call runs.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable
from dataclasses import dataclass, field

ALIASES: dict[str, str] = {
    "run_command": "shell",
    "mark_task_as_doing": "tasks",
    "run": "shell",
    "exec": "shell",
    "execute": "shell",
    "bash": "shell",
    "sh": "shell",
    "terminal": "shell",
    "run_shell": "shell",
    "set_task_status": "tasks",
    # Milestones went first, then on 2026-12-06 the whole board they sat on. Everything that
    # filed, moved, ticked or listed a board task points at the conversation's own list — a
    # suggestion, not a translation: a board task's id means nothing to a list numbered by
    # position, so there are no arguments to carry over.
    "add_milestone": "tasks",
    "update_milestone": "tasks",
    "order_milestones": "tasks",
    "unlink_milestones": "tasks",
    "mark_done": "tasks",
    "complete_task": "tasks",
    "close_task": "tasks",
    "add_task": "tasks",
    "update_task": "tasks",
    "list_tasks": "tasks",
    "plan_work": "tasks",
    "checklist": "tasks",
    "take_in_shared_tasks": "tasks",
    "add_checklist_item": "tasks",
    "check_item": "tasks",
    "view_task": "tasks",
    # Deliverables went with the board. Most of what was attached was a design, and a design is
    # laid out on a canvas now.
    "add_deliverable": "canvas",
    "google": "web_search",
    "bing": "web_search",
    "search_web": "web_search",
    "browse": "browse_page",
    "get_url": "browse_page",
    "http_get": "browse_page",
    "curl": "browse_page",
    "read_url": "browse_page",
    "read_page": "browse_page",
    "save_file": "write_file",
    "create_file": "write_file",
    "put_file": "write_file",
    "ls": "search",
    "dir": "search",
    "find_file": "search",
    "search_files": "search",
    "ripgrep": "search",
    "rg": "search",
    "remember_fact": "memory",
    "recall_memory": "memory",
}


@dataclass(frozen=True)
class Retired:
    """A tool that was merged into another one, and how to make the old call work.

    The merges were chosen so that the surviving tool can answer the retired one's question,
    which means the arguments carry over — sometimes verbatim, sometimes under a different
    name, sometimes with the thing the old tool's existence implied spelled out. All three are
    mechanical, so none of them has to cost a round.
    """

    #: The tool that does the job now.
    now: str
    #: Old argument name -> the name it goes by on `now`.
    rename: dict[str, str] = field(default_factory=dict)
    #: Arguments `now` needs that the retired tool implied by being itself — `check_remote`
    #: was `publish(direction="check")` and never had to say so.
    add: dict[str, object] = field(default_factory=dict)
    #: For a call whose new spelling depends on what it asked — `process` start is `shell` with
    #: `background`, `process` stop is `shell` with `stop`, `commit` is a git command line. Runs
    #: after `rename` and `add`, on what they produced.
    convert: Callable[[dict], dict] | None = None
    #: For a family that split two ways — `symbols` find went to `search`, `symbols` rename to
    #: `edit_files` — the tool a given call lands on, from its arguments. `now` otherwise.
    route: Callable[[dict], str] | None = None

    def lands_on(self, arguments: dict | None) -> str:
        return self.route(arguments or {}) if self.route else self.now


#: Tools that no longer exist because another tool absorbed them. Sixteen schemas were being
#: paid for on every round to offer choices that were parameters: one edit or several, a
#: one-off reminder or a repeating one, a page that renders in the browser or one that does
#: not. Removing a tool the model has reached for a thousand times is a real cost, though, and
#: it is paid in wasted rounds — so it does not have to be paid at all: every entry here is a
#: call we can complete rather than correct.
#:
#: **This is the compatibility layer, not a second registry.** Nothing is listed here that the
#: surviving tool cannot actually do, because a translation that quietly answers a different
#: question is worse than "no such tool" — it looks like it worked.
#: A name here only redirects while it is genuinely unregistered — `run_tool` checks — so an
#: entry cannot shadow a tool that still exists.
RETIRED: dict[str, Retired] = {
    "edit_file": Retired("edit_files"),
    "list_files": Retired("search", add={"action": "files"}),
    "history": Retired("shell", convert=lambda a: _git_changes({"commits": a.get("limit") or 20, **a})),
    "check_remote": Retired("shell", convert=lambda a: _git_publish({"direction": "check"})),
    "fetch_url": Retired("browse_page"),
    "set_reminder": Retired("schedule", add={"action": "set"}),
    "cancel_reminder": Retired("schedule", add={"action": "cancel", "kind": "once"}),
    "list_reminders": Retired("schedule", add={"action": "list"}),
    "outline": Retired("repo_map", rename={"path": "paths"}),
    "link_folder": Retired(
        "project", rename={"folder": "directory"}, add={"action": "update", "directory": ""}
    ),
    "diagnostics": Retired("check", add={"action": "code"}),
    "definition": Retired("search", rename={"symbol": "name"}, add={"action": "definitions"}),
    "references": Retired("search", rename={"symbol": "name"}, add={"action": "definitions"}),
    # 2026-12-06: whole families became one tool each, with an `action` (see `tools/actions.py`).
    # Every old name still runs: its arguments are the new tool's, plus the action it implied.
    "remember": Retired("memory", add={"action": "remember"}),
    "recall": Retired("memory", add={"action": "recall"}),
    "forget": Retired("memory", add={"action": "forget"}),
    "set_memory_level": Retired("memory", add={"action": "set_level"}),
    "list_schedules": Retired("schedule", add={"action": "list"}),
    "cancel_schedule": Retired("schedule", add={"action": "cancel"}),
    "create_project": Retired("project", add={"action": "create"}),
    "list_projects": Retired("project", add={"action": "list"}),
    "update_project": Retired("project", add={"action": "update"}),
    "find_symbol": Retired("search", add={"action": "definitions"}),
    "rename_symbol": Retired(
        "edit_files", convert=lambda a: _to_rename({**a, "name": a.get("name") or a.get("symbol")})
    ),
    "message_agents": Retired("agents", add={"action": "message"}),
    "wait_for_agents": Retired("agents", add={"action": "wait"}),
    "stop_agents": Retired("agents", rename={"agents": "names"}, add={"action": "stop"}),
    "close_agents": Retired("agents", rename={"agents": "names"}, add={"action": "close"}),
    "read_design_system": Retired("design", add={"action": "read"}),
    "update_design_system": Retired("design", add={"action": "update"}),
    # 2026-12-06, the second round: tools whose job another one already did. `process` was
    # `shell` with a name; the git trio were one git command each; `run_tests`/`check_code` both
    # work out the project's checker; `glob`/`grep`/`symbols` were three ways to find code;
    # `start_agents` was the first action of `agents`; the design trio served one skill.
    "process": Retired("shell", convert=lambda a: _from_process(a)),
    "start_process": Retired("shell", convert=lambda a: _from_process({**a, "action": "start"})),
    "check_process": Retired("shell", convert=lambda a: _from_process({**a, "action": "check"})),
    "stop_process": Retired("shell", convert=lambda a: _from_process({**a, "action": "stop"})),
    "changes": Retired("shell", convert=lambda a: _git_changes(a)),
    "commit": Retired("shell", convert=lambda a: _git_commit(a)),
    "publish": Retired("shell", convert=lambda a: _git_publish(a)),
    "run_tests": Retired("check", add={"action": "tests"}),
    "check_code": Retired("check", add={"action": "code"}),
    "glob": Retired("search", rename={"pattern": "patterns"}, add={"action": "files"}),
    "grep": Retired("search", add={"action": "text"}),
    "symbols": Retired(
        "search",
        convert=lambda a: _to_rename(a) if a.get("action") == "rename" else _from_symbols(a),
        route=lambda a: "edit_files" if a.get("action") == "rename" else "search",
    ),
    "start_agents": Retired("agents", add={"action": "start"}),
    "design_system": Retired("design", add={"action": "read"}),
    "find_icons": Retired("design", add={"action": "icons"}),
    # 2026-12-20: designs live on titled canvases. Every way of showing files that came before —
    # `show_board` (whose task `id` has nothing to become), `show_canvas`, and `design` show
    # (`tools/design.py` forwards that one, `design` itself being alive) — opens a temporary
    # canvas of the files it names.
    "show_board": Retired("canvas", add={"action": "open"}, convert=lambda a: show_as_canvas(a)),
    "show_canvas": Retired("canvas", add={"action": "open"}, convert=lambda a: show_as_canvas(a)),
}


def show_as_canvas(args: dict) -> dict:
    """An old show call, as `canvas` takes it: the ad-hoc form of `open`, never a saved canvas.

    The files live outside any canvas folder, so they are shown where they are; the note it was
    shown with becomes the view's title. `full` (the whole window) is dropped: a canvas opens
    beside the chat and its own button widens it.
    """
    out: dict = {"action": "open"}
    if args.get("files") is not None:
        out["files"] = args["files"]
    note = args.get("note")
    if isinstance(note, str) and note.strip():
        out["title"] = note
    return out


def _from_process(args: dict) -> dict:
    """`process` start / check / stop, as `shell` spells them."""
    action = str(args.get("action") or "check")
    out = {k: v for k, v in args.items() if k != "action"}
    if action == "start":
        out["background"] = True
    elif action == "stop":
        out = {"name": out.get("name"), "stop": True}
    else:
        out.pop("command", None)
    return out


def _from_symbols(args: dict) -> dict:
    """`symbols` find was `search` definitions; rename kept its name. `install` has no home — the
    language-server message gives the one command to run with `shell` — so it stays `install` and
    `search` answers with the actions it does have."""
    action = str(args.get("action") or "find")
    return {**args, "action": {"find": "definitions"}.get(action, action)}


def _to_rename(args: dict) -> dict:
    """A rename, as `edit_files` takes it: one object, beside no edits."""
    return {
        "rename": {
            k: args[k] for k in ("path", "name", "new_name", "near_line") if args.get(k) not in (None, "")
        }
    }


def _git_changes(args: dict) -> dict:
    where = str(args.get("path") or "").strip()
    scope = f" -- {shlex.quote(where)}" if where else ""
    if args.get("commits"):
        try:
            many = int(args["commits"])
        except (TypeError, ValueError):
            many = 20
        return {"command": f"git log -n {many} --stat{scope}"}
    return {"command": f"git status --short{scope} && git diff HEAD{scope}"}


def _git_commit(args: dict) -> dict:
    subject = " ".join(str(args.get("message") or "work").split())[:72] or "work"
    # As Kith, the way the `commit` tool always committed (`infra/workspace/git._GIT_AUTHOR`), so an
    # old call still works on a machine with no git identity and still reads as his in the log.
    who = "-c user.name=Kith -c user.email=kith@localhost"
    return {
        "command": f"git add -A && git {who} commit -q -m {shlex.quote(subject)} && git log -1 --stat --format=%s"
    }


def _git_publish(args: dict) -> dict:
    which = str(args.get("direction") or "both").strip().lower()
    return {
        "command": {
            "check": "git fetch && git status -sb",
            "in": "git pull",
            "out": "git push",
        }.get(which, "git pull && git push")
    }


#: Tools that are gone with nothing taking their job, and what to do instead. Neither of the
#: other tables fits these: there is no tool to suggest and no call to complete, but "unknown
#: tool" would leave a long conversation that used them guessing — so the answer says why.
REMOVED: dict[str, str] = {
    # 2026-12-06. Never fed a single source in its life; a project's references live in its
    # `references.md`, a page is read with `browse_page`, a file with `read_file`.
    "sources": "The sources library was removed. A project's references are in its "
    "references.md; read a page with `browse_page` and a file with `read_file`.",
    "search_sources": "",
    "read_source": "",
    # 2026-12-06. A turn that runs while they are away — a reminder, a finished background job —
    # now sends its reply to their inbox by itself, so there is nothing left to reach out with.
    "reach_out": "reach_out was removed. Say it in your reply: when they are away, your reply "
    "goes to their inbox and notifies them.",
}
REMOVED["search_sources"] = REMOVED["read_source"] = REMOVED["sources"]
# 2026-12-06. Installing a language server is one shell command, and the message that says one is
# missing names it — a tool around it was a second way to run a line.
REMOVED["install_language_support"] = (
    "install_language_support was removed. When a language server is missing, the message says "
    "the one command that installs it: run that with `shell`."
)


def suggest(name: str) -> str | None:
    """The real tool he probably meant, or None if we have no idea."""
    gone = RETIRED.get(name)
    return gone.now if gone else ALIASES.get(name)


def retired(name: str) -> Retired | None:
    """The tool that took this one's job, or None if this name was never ours."""
    return RETIRED.get(name)


def translate(gone: Retired, arguments: dict) -> dict:
    """The retired tool's arguments, as the surviving tool spells them.

    `add` is applied first so an explicit argument always wins: `history(limit=5)` must fetch
    five, not the twenty that stands in when nothing was said.
    """
    out: dict = dict(gone.add)
    for raw, value in (arguments or {}).items():
        key = str(raw)
        out[gone.rename.get(key, key)] = value
    return gone.convert(out) if gone.convert else out


def resolve(name: str, arguments: dict | None, registered: Callable[[str], bool]) -> tuple[str, dict | None]:
    """The tool a name lands on, and its arguments as that tool spells them, through every hop.

    A name can be two merges old — `find_symbol` went to `symbols`, which went to `search` — and
    the policy keyed on names has to see where it ends up, not where it stopped first.
    """
    seen: set[str] = set()
    while not registered(name) and name in RETIRED and name not in seen:
        seen.add(name)
        gone = RETIRED[name]
        name = gone.lands_on(arguments)
        arguments = translate(gone, arguments or {}) if arguments is not None else None
    return name, arguments

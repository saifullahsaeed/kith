"""One tool, several actions: the shape the tool families were merged into on 2026-12-06.

There were 48 tools, and whole families of them did one job in pieces — four for memory, three
for schedules, three for projects, three for processes, four for talking to agents. Each piece
carried its own schema on every round, and each family made the model choose between
near-duplicates before it could do anything. Merged, a family is one tool with an `action`, and
its description says the job once.

`dispatch` is the whole mechanism: pick the action's handler, check the arguments that action
needs, run it. The handlers are the old tools' functions, unchanged, so nothing about *what*
any of them does moved — and an old name still runs, translated by `aliases.RETIRED`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

Handler = Callable[[Path, dict], Any]

#: The merged tools, and which of their actions the turn loop treats specially. Read by
#: `tools.dispatched`, so a policy keyed on names (poll, write, parallel) can say "process.check"
#: rather than "process" — checking on a process is polling, starting one is not.
MERGED: set[str] = set()

#: The action a merged tool runs when the call names none. Only where one action is plainly the
#: ordinary use; everywhere else `action` is required.
DEFAULTS: dict[str, str] = {"schedule": "set"}

#: Tools with no `action` whose calls still differ in kind, and how to tell — `shell` with
#: `background` starts something, with only a `name` it looks at what that printed (a poll, to
#: the loop), with `stop` it ends it. Same policy question as an action, answered from the args.
MODES: dict[str, Callable[[dict], str]] = {}


def action(actions: dict[str, Any], what: str, default: str | None = None) -> dict:
    """The `action` parameter: an enum of the family's actions."""
    text = what if default is None else f"{what} Default: {default}."
    return {"type": "string", "enum": list(actions), "description": text}


def dispatch(
    tool: str, path: Path, args: dict, actions: dict[str, tuple[Handler, tuple[str, ...]]], default: str = ""
):
    """Run one action of a merged tool, refusing plainly when it is missing what it needs.

    Refused rather than left to the handler, which would fail on `args["content"]` with
    `KeyError: 'content'` — true, and useless to a model deciding what to send instead.
    """
    chosen = str(args.get("action") or default).strip()
    entry = actions.get(chosen)
    if entry is None:
        raise ValueError(f"`{tool}` needs an `action`: one of {', '.join(actions)}")
    handler, needs = entry
    missing = [key for key in needs if args.get(key) in (None, "", [], {})]
    if missing:
        raise ValueError(f"`{tool}` with action '{chosen}' needs {', '.join(f'`{key}`' for key in missing)}")
    return handler(path, args)

"""The conversation's own task list — see `services.task_list` for why it lives there."""

from __future__ import annotations

from pathlib import Path

from kith.services import task_list
from kith.tools.params import LIST_STR, STR
from kith.tools.registry import tool

_STEP = {
    "type": "object",
    "properties": {
        "text": {**STR, "description": "One step, as a line on a checklist."},
        "agent": {**STR, "description": "The agent doing this step, by name (optional)."},
    },
    "required": ["text"],
}


@tool(
    task_list.TOOL,
    (
        "Your task list for this conversation: tasks, each with a checklist of steps. Your person "
        "sees it pinned under the chat and watches it move. For work of more than a couple of "
        "steps, lay it out before you start and tick it as you go — it is how they follow along, "
        "and it is still in front of you after a long turn has folded. `tasks` sets the whole "
        "list (to start, or to re-plan); `start` and `done` tick by id without resending it — '2' "
        "is the second task, '2.3' its third step, and `done` on a task finishes all its steps. A "
        "task or step handed to an agent names it (`agent` on the step, or `assign` to link one "
        "later) and shows that agent's live state. Mark a step done when it is done and checked, "
        "not when it is started. Skip the list for a question or a one-step job."
    ),
    {
        "tasks": {
            "type": "array",
            "description": "The whole list, replacing what is there.",
            "items": {
                "type": "object",
                "properties": {
                    "title": {**STR, "description": "The outcome, short."},
                    "agent": {**STR, "description": "The agent doing the whole task (optional)."},
                    "steps": {"type": "array", "items": _STEP, "description": "Its checklist, in order."},
                },
                "required": ["title"],
            },
        },
        "start": {**LIST_STR, "description": "Ids you are starting now."},
        "done": {**LIST_STR, "description": "Ids that are finished."},
        "assign": {
            "type": "object",
            "description": 'Link ids to agents by name, e.g. {"1.2": "api"}; "" unlinks.',
            "additionalProperties": STR,
        },
    },
    required=(),
)
def tasks(path: Path, args: dict):
    return {"tasks": task_list.apply(task_list.in_this_turn(), args)}

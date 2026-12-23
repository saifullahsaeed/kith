"""Whether work is finished, asked in one place and answered from the record.

**Why this exists.** On 2026-12-22 three agents built a product's new admin screens: 41 edits to
screen files, and not one screen opened. All three had read the project's rule that a screen is
looked at before it is handed over, and one wrote in its report that it had not looked. The result
went live, and the person found the cramped page two minutes later. The rule was in front of them
and did nothing, which is this codebase's oldest measurement (`evals/agent_use/README.md`: words
alone 1 of 15, the same request in the result of the call that finishes the list 15 of 15).

So the checks are not instructions. Each is a function that reads what was actually done — from
`services/evidence`, the task list, the files — and answers with a :class:`Hold` or None:

* ``screens``      screens changed since anyone opened them
* ``critic``       screens nobody has judged for how they look
* ``corrections``  something the person corrected that was not written down as a rule
* ``tested``       code changed since its tests ran, before and after a deploy
* ``open_steps``   steps on the list that need nothing from the person

They are asked at three moments: when a tick would finish the task list (`services/task_list`),
when a turn is about to end (`agent_loop`, through :func:`before_ending`), and when an agent
reports (`services/agents`, through :func:`for_report`).

**One door.** `agent_loop` has been the place where every past failure left a directive of its own,
and those became the bugs. Everything here goes through one call, takes no tool away, states facts
that can be checked, and says each one once.
"""

from __future__ import annotations

import logging
from importlib import import_module

from kith.domain.finishing import Hold
from kith.kernel import session_context
from kith.services import evidence

log = logging.getLogger(__name__)

#: Asked in this order, which is the order they are said in. Each module has `hold(conversation_id)`.
CHECKS = ("screens", "critic", "corrections", "tested", "open_steps")

#: The most times one turn is sent back before it may end whatever is left. The person is waiting
#: for the answer, and a fourth round of "not yet" is the harness being wrong, not the work.
MOST_PER_TURN = 3


def holds(conversation_id: str) -> list[Hold]:
    """Everything standing between this conversation's work and saying it is done.

    A check that raises is logged and skipped: a bug in one must not stop a turn from ending.
    """
    if not conversation_id:
        return []
    found: list[Hold] = []
    for name in CHECKS:
        try:
            one = import_module(f"kith.services.{name}").hold(conversation_id)
        except Exception:
            log.exception("finishing check %s failed", name)
            continue
        if one is not None:
            found.append(one)
    return found


def blocking(conversation_id: str) -> list[Hold]:
    """The holds the last tick of a task list waits for."""
    return [one for one in holds(conversation_id) if one.blocks]


#: Where :func:`before_ending` leaves the answer for a check to read, in the turn's notes.
ANSWER = "closing_answer"


def before_ending(conversation_id: str, answer: str = "") -> str:
    """What to say to a turn that is about to end with something unfinished, or "" to let it end.

    ``answer`` is what he was about to end on. A check that needs it — one that asks whether the
    answer offers to do what he was already told to do — reads ``turn_notes()[ANSWER]``.

    Said once for each thing in a conversation, however many turns pass: a person who asks a
    question the next morning is not answered with yesterday's list. It is recorded as said here,
    so a caller that asks must deliver it.
    """
    session_context.turn_notes()[ANSWER] = answer
    due = [] if _sent_back() >= MOST_PER_TURN else holds(conversation_id)
    if due:
        held = evidence.all_of(conversation_id, "held")
        already = {(str(one.get("key")), str(one.get("about"))) for one in held}
        due = [one for one in due if (one.key, one.about) not in already]
    if not due:
        return ""
    for one in due:
        evidence.note(conversation_id, "held", {"key": one.key, "about": one.about})
    _sent_back(1)
    lines = "\n".join(f"- {one.said}" for one in due)
    return (
        "[Not finished yet. This is from the record of what you did, not from your person:]\n"
        f"{lines}\n"
        "Settle these now, then give your whole answer again: it replaces the one you just gave. If "
        "one cannot be settled, or is wrong, say so plainly in that answer, as something not done."
    )


def for_report(conversation_id: str) -> list[str]:
    """What an agent's handler is told, under its report, about what it left unsettled."""
    return [one.report for one in holds(conversation_id) if one.report]


def _sent_back(more: int = 0) -> int:
    notes = session_context.turn_notes()
    notes["finishing_sent_back"] = int(notes.get("finishing_sent_back") or 0) + more
    return notes["finishing_sent_back"]

"""Steps on the task list that need nothing from the person.

One of the checks `services/finishing` asks. 2026-12-22: told to do whatever was not done yet, he did
part of it and ended on "want me to do the rest?". Nobody was there to answer, and the work stood
still for two hours with nothing on the list waiting on the person.

So a turn that worked and leaves steps open is told which, and one whose answer offers to do what
they already said to do is told that. It never blocks a tick, and it is quiet when it cannot be sure:
while any agent is on something, after a turn that only answered a question, and wherever the words
could mean something else (`domain/carrying_on`).
"""

from __future__ import annotations

from typing import Any

from kith.domain import carrying_on
from kith.domain.finishing import Hold
from kith.kernel import session_context
from kith.services import agents, conversations, evidence, finishing, task_list

#: Most steps named in one sentence. The list itself is in front of him.
_NAMED = 6
#: How much of a sentence is quoted back.
_QUOTED = 160

#: The arguments of a `tasks` call that move the work. Laying out a list is not work: "how would you
#: do it?" is answered with one, and nothing on it is due.
_MOVES = ("start", "done", "not_done", "needs_you")


def hold(conversation_id: str) -> Hold | None:
    """The hold on this conversation, or None when there is nothing to say."""
    left = task_list.still_open(conversation_id)
    offered = carrying_on.offer(str(session_context.turn_notes().get(finishing.ANSWER) or ""))
    if not (left or offered) or _agents_at_work(conversation_id):
        return None
    record = conversations.read(conversation_id)
    if left and not _worked(conversation_id, record):
        left = []
    told, when = _last_instruction(record, agents.is_agent(conversation_id)) if offered else ("", "")
    if not carrying_on.go_ahead(told):
        offered = ""
    if not (left or offered):
        return None

    said, steps = [], ""
    if left:
        steps = "; ".join(f"{one['id']} {one['text']}" for one in left[:_NAMED])
        if len(left) > _NAMED:
            steps += f"; and {len(left) - _NAMED} more"
        said.append(
            f"Still open on your list, with nobody working on them: {steps}. Tick what is done and do the "
            "rest now. One that waits on your person (their approval, an answer, or because they asked you "
            "to stop before it) ends as `needs_you` with the question; one that will not be done ends as "
            "`not_done` with the reason."
        )
    if offered:
        said.append(
            f"Your person already said “{_short(told)}”, and your answer ends on “{_short(offered)}”. "
            "That is decided: do it now instead of offering it. If it needs their approval, or something "
            "only they know, say which."
        )
    return Hold(
        key="open_steps",
        said=" ".join(said),
        # The words of each step beside its id: ids are positions, so "1" on the next list is another
        # step. Not its status, which moves without anything being finished. An offer is about the words
        # it answers, by when they were said: with no list there is nothing else to tell two apart, and
        # it would be said once in the conversation and never again.
        about="|".join(
            [*(f"{one['id']} {one['text']}" for one in left), *([f"told {when}"] if offered else [])]
        ),
        report=f"Still open on its own list: {steps}." if left else "",
    )


def _agents_at_work(conversation_id: str) -> bool:
    """Whether any agent of this conversation is on something, linked to a step or not.

    What is left may be waiting for it, and its report starts the next turn, which is asked again.
    """
    return any(agents.busy(one) for one in agents.children(conversation_id))


def _this_turn(record: list[dict]) -> int:
    """Where the turn that is ending begins in the transcript: the marker written as it starts."""
    return next(
        (at for at in range(len(record) - 1, -1, -1) if record[at].get("type") == "turn"), len(record)
    )


def _worked(conversation_id: str, record: list[dict]) -> bool:
    """Whether the turn that is ending did some of the work, rather than answer a question beside it."""
    start = _this_turn(record)
    if start == len(record):
        return False
    opened_by = record[start - 1].get("from") if start else None
    if isinstance(opened_by, dict) and opened_by.get("kind") == "report":
        return True  # an agent's report is the work, whoever does the next of it
    asked: dict[str, dict] = {}
    for entry in record[start:]:
        if entry.get("type") == "tool_call" and entry.get("name") == task_list.TOOL:
            asked[str(entry.get("id"))] = entry.get("arguments") or {}
        elif entry.get("type") == "tool_result" and (entry.get("result") or {}).get("ok"):
            if any(asked.get(str(entry.get("id")), {}).get(one) for one in _MOVES):
                return True
    since = str(record[start].get("at") or "")
    done = evidence.all_of(conversation_id, "edit", "tests", "deploy")
    return any(str(one.get("at") or "") >= since and not one.get("by") for one in done)


def _last_instruction(record: list[dict], agent: bool) -> tuple[str, str]:
    """The person's most recent words here, and when: what they wrote, or the answer they picked to a
    question.

    Never an agent's report or a notice, which are recorded as `system`, and never a handler's
    instruction to an agent, which is recorded as `user` with who sent it.
    """
    for entry in reversed(record):
        if entry.get("type") == "message" and entry.get("role") == "user":
            sender = entry.get("from")
            if agent and (not isinstance(sender, dict) or sender.get("kind") != "person"):
                continue
            words = str(entry.get("content") or "").removeprefix("[From your person]").strip()
            return words, str(entry.get("at") or "")
        if entry.get("type") == "tool_result" and entry.get("name") == "ask" and not agent:
            if picked := _picked(entry.get("result")):
                return picked, str(entry.get("at") or "")
    return "", ""


def _picked(result: Any) -> str:
    """What they chose or wrote in answer to an `ask`, or "" when it was never answered."""
    body = result.get("result") if isinstance(result, dict) else None
    if not isinstance(body, dict) or not body.get("answered"):
        return ""
    replies = [one for one in body.get("answers") or [] if isinstance(one, dict)]
    said = [word for one in replies for word in (*(one.get("chosen") or []), one.get("text"))]
    return "\n".join(str(word) for word in said if word)


def _short(words: str) -> str:
    flat = " ".join(words.split())
    return flat if len(flat) <= _QUOTED else flat[:_QUOTED].rstrip() + "…"

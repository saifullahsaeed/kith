"""His sense of when: things set to come back to him, once or on a cadence.

There were six tools here and there are three, because a one-off and a repeating job were
never two capabilities — they are one capability with two ways of saying when. `set_reminder`
and `schedule` took the same `note` and differed only in whether the time argument named an
instant or an interval; `list_reminders` and `list_schedules` were the same query twice; and
`cancel_reminder` and `cancel_schedule` were the same delete. Three schemas of the six existed
to make the model classify its own intent before it could act on it, which is a choice it can
get wrong and a round it can lose.

The two tables stay separate — a fired reminder is finished and a fired schedule rolls forward,
and that is a real difference in what they *are*. It is just not a difference the caller has to
resolve before it can speak.
"""

from __future__ import annotations

from pathlib import Path

from kith.infra.db import repositories as repo
from kith.kernel import clock
from kith.services import reminders as reminder_service
from kith.tools import actions, paging
from kith.tools.paging import PAGE_PARAMS
from kith.tools.params import INT, STR
from kith.tools.registry import tool

#: What `kind` says, and what each one means when it fires. Named rather than inferred from
#: which table a row came out of, because the row is what the model sees and "once" is the
#: thing it needs to know before deciding whether cancelling matters.
ONCE = "once"
REPEATING = "repeating"


def _pending(path: Path) -> list[dict]:
    return [
        {**r, "kind": ONCE, "fires": clock.humanize_until(r["fire_at"]), "at": r["fire_at"]}
        for r in repo.reminders.list_reminders(path, status="pending")
    ]


def _standing(path: Path) -> list[dict]:
    return [
        {**s, "kind": REPEATING, "fires": clock.humanize_until(s["next_fire"]), "at": s["next_fire"]}
        for s in repo.schedules.list_schedules(path)
    ]


def _soonest(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda row: str(row.get("at") or ""))


def _set(path: Path, args: dict):
    """The cadence arguments decide which it is, so the caller never has to name the kind.

    Reading the arguments rather than a `kind` flag is what makes the merge free: there is no
    third state to get wrong, and a call that gives both a cadence and an instant is answered
    as a cadence rather than refused — `every_minutes` is the more specific request, and
    refusing would cost a round to learn something we can simply decide.
    """
    if args.get("every_minutes") or args.get("daily_at"):
        return {**reminder_service.schedule(path, args), "kind": REPEATING}
    return {**reminder_service.set_reminder(path, args), "kind": ONCE}


def list_schedules(path: Path, args: dict):
    """One list, because "what have I got waiting" is one question.

    Two lists meant it was asked twice or, more often, asked once and answered half — a turn
    that checked `list_reminders`, found nothing, and concluded nothing was pending while a
    daily job sat in the other table.

    **The standing jobs are never paged away, and that is what makes one list honest.** Merging
    them and paging the result reproduced the very failure the merge was for: twenty pending
    reminders fill a page of ten and every standing job is off the end, so "what have I got
    waiting" is answered without a word about the thing that fires every day. Sorting by time
    does not fix it either — a reminder an hour from now sorts ahead of tomorrow's briefing.
    The two are different in *kind*: standing jobs are a handful of long-lived commitments,
    one-off reminders are the many. So the handful is always shown and the many are paged.
    """
    standing = _soonest(_standing(path))
    paged = paging.page(_soonest(_pending(path)), args)
    items = standing + list(paged.get("items", []))
    return {**paged, "items": items, "standing": len(standing)}


def cancel_schedule(path: Path, args: dict):
    """Ids are per-table, so the same number can name two different things.

    Which is why this looks before it deletes rather than trying both: reminder 3 and schedule
    3 can both exist, and a cancel that guessed would sometimes cancel the daily briefing
    because the model meant a reminder it set an hour ago. When `kind` is given it is obeyed;
    when it is not and the id is unambiguous the answer is obvious and taken; and when it is
    ambiguous the only honest reply is to say so and ask for the kind, which costs a round
    exactly in the case where a wrong guess would cost something that cannot be got back.
    """
    wanted = int(args["id"])
    kind = str(args.get("kind") or "").strip().lower()

    if kind == ONCE:
        return {"cancelled": repo.reminders.delete_reminder(path, wanted), "kind": ONCE}
    if kind == REPEATING:
        return {"cancelled": repo.schedules.delete_schedule(path, wanted), "kind": REPEATING}

    here = {row["id"] for row in _pending(path)}
    there = {row["id"] for row in _standing(path)}
    if wanted in here and wanted in there:
        return {
            "cancelled": False,
            "error": (
                f"id {wanted} is both a one-off reminder and a standing job. Pass `kind` — "
                "'once' or 'repeating' — to say which."
            ),
        }
    if wanted in there:
        return {"cancelled": repo.schedules.delete_schedule(path, wanted), "kind": REPEATING}
    return {"cancelled": repo.reminders.delete_reminder(path, wanted), "kind": ONCE}


_ACTIONS = {
    "set": (_set, ("note",)),
    "list": (list_schedules, ()),
    "cancel": (cancel_schedule, ("id",)),
}
actions.MERGED.add("schedule")


@tool(
    "schedule",
    "Have something come back to you later. `set` (default): `in_minutes` or `at` for once, "
    "`every_minutes` or `daily_at` ('HH:MM' local) for a standing job; when it is due it "
    "surfaces to you. `list` shows what is waiting, `cancel` removes one by id. Not for waiting "
    "on a test run, build or process — those come back to you on their own.",
    {
        "action": actions.action(_ACTIONS, "What to do.", default="set"),
        "note": {**STR, "description": "set: what to remind yourself of, or to do each time."},
        "in_minutes": {"type": "number", "description": "set: once, this many minutes from now."},
        "at": {**STR, "description": "set: once, at an ISO 8601 time (local zone if no offset)."},
        "every_minutes": {**INT, "description": "set: repeating, every this many minutes."},
        "daily_at": {**STR, "description": "set: repeating, daily at this local 'HH:MM'."},
        "id": {**INT, "description": "cancel: which one."},
        "kind": {**STR, "enum": [ONCE, REPEATING], "description": "cancel: once or repeating, if you know."},
        **PAGE_PARAMS,
    },
    required=(),
)
def schedule(path: Path, args: dict):
    return actions.dispatch("schedule", path, args, _ACTIONS, default="set")

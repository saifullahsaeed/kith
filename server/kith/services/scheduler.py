"""What is due, and the chat it belongs to.

This ran inside the loop that used to run unasked, which is the only reason it looked like
part of it. It never chose work and never read a task: it asked whether a reminder or a schedule had come
due and continued the conversation that thing was set in. That question survives the loop
that used to ask it.

One timer thread, and it does exactly one thing. If you find yourself adding "and while we're
awake, also…" here, that is the loop growing back.
"""

from __future__ import annotations

import threading
import traceback
from collections.abc import Callable

from kith.engine.run import processes
from kith.infra.db import repositories as repo
from kith.kernel import clock, session_context
from kith.services import conversations, local_time
from kith.services.activity import feed
from kith.settings import AGENT_DB_PATH

#: How to wake a conversation: given its id and an opening line, run one turn in it.
#:
#: A parameter rather than an import. Continuing a conversation is the chat route's job and
#: this is a service; reaching up for it is the arrow this exists to stop. `kith/app.py`, which
#: is allowed to know about both, supplies the real one at startup.
Resume = Callable[[str, str], None]

#: How often to ask. Reminders are minute-grained at best, so this is comfortably finer than
#: anything anyone can set, and cheap: two indexed reads against SQLite.
_EVERY_SECONDS = 30.0

_thread: threading.Thread | None = None
_stop = threading.Event()

#: The two reasons a conversation gets woken, in the words the turn is opened with.
#:
#: Constants rather than strings at the call sites, because this is the first sentence of an
#: unattended turn — the one thing it has to plan against — and the difference between them is
#: the difference between "go and look at the thing you set" and "the thing you started has
#: come back". Both ask for the same shape of answer, which is why the second half is shared.
_THEN = (
    "Check on it and tell them what changed — briefly, the way you would mid-conversation, "
    "not a report — or that nothing has, if that's the honest answer."
)
DUE = f"One of your reminders just fired. {_THEN}"
FINISHED = (
    f"Something you started in the background has finished. {_THEN} If they are waiting on it, the "
    "first word is whether it is done, not done or failed."
)


def wake_finished(resume: Resume) -> list[str]:
    """Wake every conversation with a background task that has finished. Returns the ids woken.

    The sibling of `fire_due`, and deliberately shaped like it. `engine` reports *what finished*;
    deciding that a finish is worth a turn is scheduling, which is this module's job.

    It used to be the other way round — `processes` took a `resume` and called `_continue` itself,
    so the scheduler called down and the callee called back up into a private function here. That
    round trip was the last thing tying the code-intelligence packages to `services/`, and it hid a
    signature drift that a passing suite could not see, because the test patched the very function
    that changed. Both ends of that are gone: the reporting half returns a dict, and the call to
    `_continue` now sits in the same file as `_continue`.
    """
    woken: list[str] = []
    finished = processes.finished_since_last_look()
    for conversation_id, notes in finished.items():
        woken.append(conversation_id)
        # Same wrapping as `fire_due`, and it was missing here — which mattered more, because
        # this is the path that gets used. `session_context.working_in` is how `paths.base_dir`
        # finds the project a conversation is bound to; without it `current()` is "" and every
        # relative path in the woken turn falls through to `root()`. So a turn woken because a
        # build finished wrote its report into ~/Kith instead of the project, and `commit` and
        # `changes` read whichever repo happens to be at the root. Silent both ways: the file
        # is written, the commit succeeds, and neither is where anybody looks for it.
        with session_context.working_in(conversation_id), session_context.nobody_watching():
            try:
                _continue(conversation_id, notes, resume, because=FINISHED)
            except Exception:
                # One conversation failing to be told must not stop the others being told.
                traceback.print_exc()
    return woken


def fire_due(now_iso: str, resume: Resume) -> list[str]:
    """Wake every conversation with something due. Returns the ids woken, in order.

    Grouped, so two reminders due for the same chat at once become one continuation with both
    notes rather than two replies talking past each other.
    """
    reminders = repo.reminders.due_reminders(AGENT_DB_PATH, now_iso)
    schedules = repo.schedules.due_schedules(AGENT_DB_PATH, now_iso)
    if not reminders and not schedules:
        return []

    # One set from the Control Panel belongs to no chat — there was none to take it from — and
    # these used to be skipped for that reason: never fired, never retired, pending forever, while
    # the panel said it was set. Firing starts its chat instead, and the row keeps it, so a
    # standing job's later runs land in the same thread.
    for r in reminders:
        if not r.get("conversation_id"):
            r["conversation_id"] = _home(r["note"])
            repo.reminders.attach_conversation(AGENT_DB_PATH, r["id"], r["conversation_id"])
    for s in schedules:
        if not s.get("conversation_id"):
            s["conversation_id"] = _home(s["note"])
            repo.schedules.attach_conversation(AGENT_DB_PATH, s["id"], s["conversation_id"])

    by_conversation: dict[str, list[str]] = {}
    for r in reminders:
        by_conversation.setdefault(r["conversation_id"], []).append(r["note"])
    for s in schedules:
        by_conversation.setdefault(s["conversation_id"], []).append(f"(standing) {s['note']}")

    woken: list[str] = []
    for conversation_id, notes in by_conversation.items():
        woken.append(conversation_id)
        with session_context.working_in(conversation_id), session_context.nobody_watching():
            try:
                _continue(conversation_id, notes, resume, because=DUE)
            except Exception:
                # A reminder that fails to report back must not take the rest down — every
                # other conversation waiting on one still gets its turn.
                traceback.print_exc()

    # Retired regardless of whether the continuation above succeeded. One that keeps failing
    # to report back is a bug to find in the traceback just printed, not a reason to retry
    # forever.
    for r in reminders:
        repo.reminders.set_reminder_status(AGENT_DB_PATH, r["id"], "done")
        feed.publish("reminder", r["note"], conversation=r["conversation_id"])
    for s in schedules:
        nxt = local_time.next_fire_after(s.get("every_minutes"), s.get("daily_at"))
        repo.schedules.reschedule(AGENT_DB_PATH, s["id"], nxt)
        feed.publish("reminder", f"(standing) {s['note']}", conversation=s["conversation_id"])
    return woken


def _home(note: str) -> str:
    """A chat for something due that has none, named after what it is about."""
    return conversations.start(AGENT_DB_PATH, note)["id"]


def _continue(conversation_id: str, notes: list[str], resume: Resume, because: str = DUE) -> None:
    """Wake a conversation, and say truthfully why.

    The prose is this module's — it is what being woken should sound like. Running the turn is
    not, and `resume` is handed in for that: this used to import `_build_messages`, `_Recorder`
    and `_turn` out of `api/routes/chat.py`, a service reaching up into an adapter for three
    private functions, and the last upward import in the tree.

    `because` exists because there is a second caller and the line was written for the first.
    Every wake announced itself as "one of your reminders just fired", including the ones where
    a build or a test suite had finished — so the first thing the turn was told was false, and
    it is the *opening line*, which is the sentence a turn plans against. He would go looking
    for a reminder there wasn't one of. The two triggers are one sentence apart and neither is
    worth guessing at.
    """
    trigger = f"{because}\n\n" + "\n".join(f"- {note}" for note in notes)
    resume(conversation_id, trigger)


def report_back(conversation_id: str, failed: str = "") -> dict | None:
    """Put what a woken turn said where they will see it: the inbox, and a notification.

    A woken turn runs because nobody asked — a reminder came due, a build finished — so as a
    rule nobody is watching it, and its reply landed in the conversation and nowhere else. The
    only way it reached the person was `reach_out`, a tool he had to remember to call, and in
    four conversations out of hundreds he did; "remind me at nine" otherwise meant a reply
    sitting in a chat nobody opened. The reply is the message now, sent by the harness — not
    a second thing he has to think of. Removed with `reach_out` on 2026-12-06.

    A turn that ended on an error says so, because a reminder that silently failed is the same
    as one that never fired. `reachout` is the kind: the one the quietest setting still lets
    through, which is right for a thing they asked to be told.
    """
    said = _closing_words(conversation_id)
    if not said and failed:
        said = f"I was woken to check on something, and the turn ended on an error: {failed}"
    if not said:
        return None
    return repo.messages.add_message(AGENT_DB_PATH, said, link=f"/chat/{conversation_id}", kind="reachout")


def _closing_words(conversation_id: str) -> str:
    """What the last turn ended by saying — its final round, and only if it is still this turn's."""
    for message in reversed(conversations.full_messages(conversation_id)):
        role = message.get("role")
        if role == "assistant" and not message.get("tool_calls"):
            return str(message.get("content") or "").strip()
        if role in ("user", "system"):
            break
    return ""


def start(resume: Resume) -> None:
    """Begin asking. Called when the app boots, never at import.

    Import-time threads are how a test suite ends up with a loop pointed at the real
    database — see `test_the_suite_does_not_start_loops`, which guards exactly this and
    outlived the loop that first earned it.
    """
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()

    def run() -> None:
        while not _stop.wait(_EVERY_SECONDS):
            try:
                fire_due(clock.now_iso(), resume)
            except Exception:
                traceback.print_exc()
            # A background task that has finished is the same question this thread already asks —
            # something completed, and the conversation it belongs to should hear about it — so it
            # is asked here rather than on a second timer. The docstring above warns against "and
            # while we're awake, also…", and this is not that: it is due-work, in a different coat.
            try:
                wake_finished(resume)
            except Exception:
                traceback.print_exc()

    _thread = threading.Thread(target=run, name="kith-scheduler", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()

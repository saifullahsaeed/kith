"""Talking to him."""

from __future__ import annotations

import contextlib
import contextvars
import json
import threading
import time
import traceback

from flask import Response, jsonify, request

from kith import tools
from kith.api.blueprint import api
from kith.config import (
    default_config,
    merge_overrides,
    ollama_host,
)
from kith.domain import tooling
from kith.infra.db import repositories as repo
from kith.kernel import changes, clock, live_turns, session_context, stopping, turns
from kith.llm import ledger
from kith.schemas import (
    AnswerSchema,
    ChatRequestSchema,
)
from kith.services import (
    agents,
    canvas_view,
    conversations,
    finishing,
    history,
    host_costs,
    questions,
    scheduler,
    steering,
    task_list,
)
from kith.services.activity import describe_call, feed, short_args
from kith.services.agent_loop import _images_from, stream_agent, without_image
from kith.services.turn import report
from kith.services.turn import stop as turn_stop
from kith.services.turn.prompt import _build_messages, _conversation_chars, _with_attachments, framing
from kith.settings import AGENT_DB_PATH

#: Turns in flight, by conversation, so Stop has something to set.
#:
#: A turn used to be stopped by hanging up: the client aborted the fetch, the response generator
#: raised GeneratorExit, and the turn died with it. That is gone now the turn runs on its own —
#: which is the point, since it is also what killed a turn when you merely switched conversations
#: — so stopping has to be said out loud rather than inferred from a closed socket. The two
#: things were never the same intent; they only looked the same over HTTP.
#:
#: One slot per conversation, but the switch belongs to a *turn*, and a conversation outlives
#: the turn running in it. That gap is not theoretical now nothing hangs up: send a message,
#: switch away, come back and send another, and two turns share this dict. Reached through the
#: four helpers below rather than directly, because every one of them turns on the identity of
#: the event rather than on the key — see `_disarm` for the bug that reads as "Stop does
#: nothing".
#: The registry moved to `kernel/stopping.py`, and this name is kept as the alias the tests and
#: this module already reach for. It moved because a *tool* has to read it now: a sub-agent runs
#: a whole second loop inside one tool call and the parent loop emits nothing while it does, so
#: the between-events check below cannot fire and Stop did nothing for the length of an errand.
#: A tool cannot import a route, so the switch went to where `session_context` and `live_turns`
#: already live. What stays here is the decision to stop, which is the part that needs services.
_RUNNING = stopping._RUNNING
_arm = stopping.arm
_disarm = stopping.disarm
_current = stopping.current


def _stop(conversation_id: str) -> bool:
    """Ask the turn running in a conversation to stop, or drop one waiting for a slot. False if
    there was neither. The order of things is `services/turn/stop.stop`'s; see there."""
    stopped = turn_stop.stop(conversation_id)
    # And an agent parked on a question to its handler, which is the same wait by another road.
    # After the flag, like every other release.
    agents.release(conversation_id)
    # Stop on an agent's own chat ends what it left running too — the agent's handler stopping
    # it does, and the person pressing Stop there means at least as much.
    agents.end_what_it_runs(conversation_id)
    return stopped


@api.get("/chat/<conversation_id>/question")
@api.doc(
    summary="The question this conversation is waiting on, if any",
    description="Read on attaching to a turn already in flight, whose question card scrolled past before you were watching.",
)
def open_question(conversation_id: str):
    return jsonify(questions.open_question(conversation_id) or {})


@api.post("/questions/<question_id>/answer")
@api.doc(
    summary="Answer a question he is waiting on",
    description="Releases the turn. One entry per question: chosen labels, free text, or skipped.",
)
@api.input(AnswerSchema, arg_name="payload")
def answer_question(question_id: str, payload: dict):
    return jsonify({"answered": questions.answer(question_id, payload.get("answers") or [])})


@api.get("/chat/<conversation_id>/working-on")
@api.doc(
    summary="This conversation's task list, with each linked agent's state",
    description='`{"tasks": []}` when it has none. Polled, so the checklist ticks as he goes.',
)
def working_on(conversation_id: str):
    return jsonify(task_list.for_screen(conversation_id))


@api.post("/chat/<conversation_id>/fold")
@api.doc(
    summary="Fold this conversation's older turns into a brief, now",
    description="What a turn does for itself when the window gets tight, asked for on purpose.",
)
def fold_now(conversation_id: str):
    """Summarise the older half of a conversation on demand.

    The fold already exists; it just could not be *asked* for. A turn folds itself when the
    window gets tight, which means the one moment you might want it — before sending something
    long into a conversation you know is bloated — is the one moment it will not happen, and
    the fold instead lands in the middle of the turn you were waiting on.

    Reports what it removed, in the same shape the automatic one streams, so the interface can
    say the same sentence either way.
    """
    messages = conversations.full_messages(conversation_id)
    before = _conversation_chars(messages)
    # The same categorisation the meter shows, denominated in characters — `chars_per_token=1`
    # makes `_tokens` the identity, so every line is a raw character count. Characters are the
    # one unit both sides of a fold can be compared in without knowing what the provider charges
    # per token; the conversion happens once, at the end, in `_reading_after_fold`.
    #
    # Taken before the fold rather than after, because `compact` is free to hand back the list it
    # was given, and a "before" measured from the same object as the "after" would report that
    # nothing changed.
    was = ledger.take(messages, chars_per_token=1.0)
    config = default_config()
    folded, brief = history.fold(
        messages,
        config,
        conversation_id,
        ollama_host(),
        _tool_block_chars(),
        force=True,
        framing=framing(config, conversation_id),
        schemas=tools.host(AGENT_DB_PATH).schemas(),
    )
    if brief is None:
        # Two different answers, and telling them apart is the point. `fold` declines either
        # because there is barely anything here, or because everything but the recent turns is
        # already a brief — and reporting both as "not enough here to be worth folding" on a
        # conversation of six hundred thousand tokens reads as the command being broken. It was
        # not; it had nothing left to do and said so in the wrong words.
        already = bool(conversations.latest_summary(conversation_id).get("text"))
        return jsonify(
            {
                "folded": False,
                "note": (
                    "Already folded — only the recent turns are left, and those are the ones "
                    "worth keeping whole."
                    if already
                    else "There is not enough here yet to be worth folding."
                ),
            }
        )
    # Persisted, which is the entire difference between a fold and an expensive no-op.
    #
    # `history.fold` is pure but for the summariser: it hands back the folded list and the brief
    # it made, and says in its own docstring that the caller persists it. The turn path does
    # (`_build_messages`). This one did not — so `/fold` paid for a summarisation call, reported
    # how many characters it had removed, and dropped the brief on the floor. The next turn read
    # the untouched transcript, found itself under the fold threshold, and replayed the whole
    # conversation: the meter fell to 25k and came straight back to 612k on the next message,
    # which is precisely what "no effect at all" looks like from outside.
    #
    # Saving it is enough to make it stick. `compact` skips its "short and never folded" exit the
    # moment a brief exists, and reuses the stored one for as long as the turns since it fit the
    # budget — so the next turn replays the brief plus the recent tail rather than everything.
    conversations.record_summary(conversation_id, brief["through"], brief["text"], brief["mark"])
    after = _conversation_chars(folded)
    return jsonify(
        {
            "folded": True,
            "fromChars": before,
            "toChars": after,
            "reading": report.reading_after_fold(
                conversation_id, was, ledger.take(folded, chars_per_token=1.0)
            ),
        }
    )


def _ndjson(lines, turn: str = "") -> Response:
    """A streaming response: the two headers that make it stream, a first byte that makes it
    *answer*, and the name of the turn it is carrying.

    `X-Accel-Buffering` is the one that matters and the easy one to forget: behind nginx without
    it the whole turn is buffered and delivered in a single lump at the end, which is a stream
    that is not a stream. Written once so the second caller cannot be written without it.

    The opening newline is the same argument one layer down, and it was the half nobody had. A
    WSGI server writes the status line and headers on the **first chunk the body yields**, so a
    response whose generator is still blocked has not answered yet — the client's `fetch` is
    pending, a connection is held waiting for it, and nothing on screen says the stream was
    joined. `/attach` is exactly that shape: it hands back `live_turns.watch`, which yields the
    backlog and then blocks, and at the moment `live_turns.begin` announces a turn the backlog is
    empty. So rejoining — which fires on that very announcement — could not resolve before the
    turn's first token, which is after the transcript is read, the prompt is built, and any fold
    has made its own round trip to the model. Measured: against waitress, a generator silent for
    four seconds answered at four seconds, and yielding an empty string first changed nothing,
    because a WSGI server treats that as nothing written.

    `/api/events` has sent `: open` from the day it shipped and says why in its own comment. This
    is that byte, in this content type: a blank line, which `readEvents` drops along with every
    other empty line, so it cannot be mistaken for something that happened in the turn.

    The other caller does not need it — the chat POST yields its `conversation` event before
    anything else — and gets it anyway, because "the second caller cannot be written without it"
    is the whole reason this function exists.
    """

    def opened():
        # Answer first, then say whatever the turn says.
        yield "\n"
        yield from lines

    # `X-Kith-Turn` is a header rather than a first event on purpose: the client has to know
    # which turn it is taking ownership of *before* it decides what to render, and a header is
    # there the moment the response resolves. An in-band event would mean reading a line to find
    # out, which puts the answer behind the same round trip it is meant to settle — and both
    # callers already have the turn in hand, so there is nothing to look up.
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    if turn:
        headers["X-Kith-Turn"] = turn
    return Response(opened(), mimetype="application/x-ndjson", headers=headers)


@api.get("/chat/<conversation_id>/context")
@api.doc(
    summary="What is in this conversation's window, itemised",
    description="The meter's own categories, subdivided into the calls that filled them.",
)
def context_detail(conversation_id: str):
    return jsonify(report.detail(conversation_id, _tool_block_chars()))


@api.get("/chat/<conversation_id>/context/category/<key>")
@api.doc(
    summary="The literal text behind one line of the breakdown",
    description="The persona, the tool schemas, the block rewritten each turn — the text a "
    "category is made of, gathered the way the ledger counted it. Fetched when a category is "
    "opened, never streamed.",
)
def context_category(conversation_id: str, key: str):
    # The schemas and their provenance are the adapter's to know — the same reason `_tool_block_chars`
    # lives here and not in the report. Taken once so the two agree about which tools exist.
    host = tools.host(AGENT_DB_PATH)
    return jsonify(
        report.category_text(
            conversation_id,
            key,
            _tool_block_chars(),
            schemas=host.schemas(),
            mcp_names=tuple(host.mcp_names),
            plugin_names=tuple(host.plugin_names),
        )
    )


@api.get("/chat/<conversation_id>/context/message/<int:index>")
@api.doc(
    summary="One message of the prompt, whole",
    description="The text behind a row in the context screen's list.",
)
def context_message(conversation_id: str, index: int):
    return jsonify(report.one_message(conversation_id, index, _tool_block_chars()))


@api.get("/chat/live")
@api.doc(
    summary="Which conversations are working",
    description="Conversation ids with a turn running right now.",
)
def live_conversations():
    """What lets the interface say he is working, and where.

    Registered above `/chat/<conversation_id>/...` deliberately: Flask matches static rule
    segments before converters, so `live` cannot be swallowed as a conversation id — but reading
    the file top to bottom should not require knowing that.
    """
    return jsonify({"conversations": live_turns.live(), "queued": turns.queued()})


@api.post("/chat/<conversation_id>/stop")
@api.doc(
    summary="Stop the turn running in a conversation",
    description="Asks it to stop after the event it is on. Returns whether there was one.",
)
def stop_turn(conversation_id: str):
    return jsonify({"stopping": _stop(conversation_id)})


@api.post("/chat/<conversation_id>/steer")
@api.doc(
    summary="Say something to the turn already running",
    description=(
        "Delivers text into a turn in progress, at its next round boundary. Nothing already "
        "worked out is lost — this is the alternative to Stop, which throws the run away. "
        "Returns {steering: false} when no turn is running, and the caller should send the "
        'text as an ordinary message instead. `when: "after"` holds it until the turn has '
        "finished and sends it as a turn of its own; either can be changed while it waits."
    ),
)
def steer_turn(conversation_id: str):
    """Change course without killing the run.

    **Recorded when it is delivered, not when it is queued**, which is a change. It was written to
    the transcript here, on the reasoning that the conversation should read in the order it
    happened — and that reasoning survives, because delivery is a round boundary and the round
    that acts on it is the very next thing. What does not survive is the case where it is never
    delivered: a steer you take back should never have been in the record, and one the turn never
    reached should be recorded when it is finally sent, not thirty rounds earlier.

    So the queue is the only place a steer lives until something happens to it, and all three
    things that can happen to it write the record: taken by a round, sent as its own message, or
    withdrawn and gone.
    """
    body = request.get_json(silent=True) or {}
    said = str(body.get("message") or body.get("content") or "").strip()
    # The shape a chat message carries them in — see `ChatMessageSchema.attachments`.
    attached = [a for a in body.get("attachments") or [] if isinstance(a, dict)]
    if not said and not attached:
        return jsonify({"error": "nothing to say"}), 400
    when = steering.AFTER if body.get("when") == steering.AFTER else steering.NOW
    agent = agents.is_agent(conversation_id)
    if agent:
        # The person may write to any agent in the tree, not only through its conductor.
        refused = agents.refuses_person(conversation_id)
        if refused:
            return jsonify({"error": refused}), 409
    if live_turns.current(conversation_id) is None:
        # Not an error. The window asks, finds nothing running, and posts it as a new message —
        # which is the same thing the person meant, one round later.
        return jsonify({"steering": False, "reason": "no turn is running"})
    id = _steer_or_answer(conversation_id, said, attached, agent, when)
    if not id:
        # The list is full. Said, so the window can put the words back rather than lose them.
        return jsonify({"steering": False, "reason": "too many messages are already waiting"})
    return jsonify({"steering": True, "waiting": steering.waiting(conversation_id), "id": id, "when": when})


@api.get("/chat/<conversation_id>/steer")
@api.doc(
    summary="What is waiting in this conversation",
    description=(
        "`items` is everything said and not yet delivered, in the order it was said: "
        "`{id, text, attached, when}`, where `when` is `now` (the next round boundary) or `after` "
        "(a turn of its own once this one ends). `pending` and `attached` are the `now` ones "
        "alone, as words and attachment names."
    ),
)
def pending_steers(conversation_id: str):
    # `attached` beside `pending`, not inside it: `pending` is the words, and stays a list of them.
    return jsonify(
        {
            "items": steering.items(conversation_id),
            "pending": steering.pending(conversation_id),
            "attached": steering.attached(conversation_id),
        }
    )


@api.delete("/chat/<conversation_id>/steer")
@api.doc(
    summary="Take back what has not been delivered",
    description=(
        "Drops everything still waiting in this conversation. Reaches nothing a round has "
        "already taken — that is in the prompt, and the way to change your mind about it is to "
        "say so."
    ),
)
def withdraw_steers(conversation_id: str):
    withdrawn = steering.withdraw(conversation_id)
    if withdrawn:
        changes.publish("steer", conversation=conversation_id)
    return jsonify({"withdrawn": withdrawn})


@api.delete("/chat/<conversation_id>/steer/<item_id>")
@api.doc(
    summary="Take back one waiting message",
    description="Drops the one named, and leaves the rest where they are.",
)
def withdraw_steer(conversation_id: str, item_id: str):
    withdrawn = steering.withdraw(conversation_id, item_id)
    if withdrawn:
        changes.publish("steer", conversation=conversation_id)
    return jsonify({"withdrawn": withdrawn})


@api.patch("/chat/<conversation_id>/steer/<item_id>")
@api.doc(
    summary="Change when a waiting message goes",
    description=(
        '`{when: "now"}` hands it to the running turn at its next round boundary, or — when '
        'nothing is running — sends it as a turn of its own. `{when: "after"}` holds it until '
        "the running turn has finished."
    ),
)
def move_steer(conversation_id: str, item_id: str):
    """⏎ and ⌘⏎, decided again after the words have left the box.

    "Now" with nothing running is not a steer — there is no round coming to take it — so it is
    sent, the same way the end of a turn sends what nobody read. That is the case after a Stop:
    what was queued behind the turn is held rather than run on top of work he just called off,
    and this is the button that lets it go.
    """
    body = request.get_json(silent=True) or {}
    when = steering.AFTER if body.get("when") == steering.AFTER else steering.NOW
    if when == steering.NOW and live_turns.current(conversation_id) is None:
        said = steering.take_item(conversation_id, item_id)
        if not (said["content"] or said["attachments"]):
            return jsonify({"moved": False})
        _send_unread_steer(conversation_id, said["content"], said["attachments"])
        return jsonify({"moved": True, "sent": True})
    moved = steering.move(conversation_id, item_id, when)
    if moved:
        changes.publish("steer", conversation=conversation_id)
    return jsonify({"moved": moved})


@api.get("/chat/<conversation_id>/attach")
@api.doc(
    summary="Watch the turn already running in a conversation",
    description=(
        "The same stream the request that started it is reading: everything said so far, then "
        "the rest as it happens. 204 when nothing is running. Opening this does not start a "
        "turn and closing it does not stop one."
    ),
)
def attach_turn(conversation_id: str):
    """Join a turn in progress.

    A turn survives you leaving — it has run on its own thread since stopping became something
    said rather than inferred — but until now everything it said while you were away was
    unreadable, because the only reader was the request that began it. Switching conversations
    mid-answer therefore looked exactly like the turn being killed and restarted: silence, then
    the finished reply in one piece.

    Nothing here is a special case. It hands back `live_turns.watch`, which is the same call the
    original request makes; the difference between starting and attaching is only what the
    backlog contains when you arrive.
    """
    live = live_turns.current(conversation_id)
    if live is None:
        return Response(status=204)
    # Joined here, at request time, and not inside the generator handed to `_ndjson`. The response
    # answers on its own opening byte now, so nothing pulls on that generator until the client
    # reads again — and a turn that ends in the gap would have cleared its backlog with this
    # reader not yet registered. See `live_turns.read`.
    return _ndjson(live_turns.drain(live, live_turns.read(live)), turn=live.id)


def _history_for_turn(conversation_id: str, latest: dict) -> list[dict]:
    """The transcript, with whatever the newest message carries that the transcript does not.

    Two things are true at once and they used to be reconciled by addition. `conversations.record`
    writes a message's *text* and nothing else — an attachment or a refused-diagram note lives only in
    the request that carried it — and `full_messages` rebuilds every message from role and content
    alone. So the newest message arrives on disk stripped of the parts that are not words.

    Putting them back by merging, not by appending. Appending is what this did, and the message
    had already been recorded a moment earlier, so both copies went to the model: on every turn
    after the first, the person's own words were in the prompt twice, back to back. Nothing failed
    and nothing said so — it read as a longer conversation than it was, and it cost the newest
    message twice on the one part of the prompt that is never cached.

    Falls back to appending when the tail is not the message it was told about. `record` swallows
    an OSError rather than take a turn down, and a turn missing the thing it was asked is worse
    than a turn asked twice.
    """
    history = conversations.full_messages(conversation_id)
    said = str((latest or {}).get("content") or "")
    # `full_messages` renders a recorded wake as a `user` turn — the record says `system`, the
    # prompt says what the API needs. So the tail is `user` either way and only the text has to
    # match. See `conversations.full_messages`.
    #
    # Or end it: messages recorded back to back come back as one, joined by a blank line — several
    # pieces of mail that open a turn, or a wake still waiting for a slot when the person typed —
    # and the newest is the last part of that one.
    tail = str(history[-1].get("content") or "") if history else ""
    recorded = (
        bool(history)
        and history[-1].get("role") == "user"
        and (tail == said or (bool(said) and tail.endswith("\n\n" + said)))
    )
    if not recorded:
        # The fallback for a message that never reached disk. `user` regardless of what the
        # caller called it, because this is the last message of a request and a request has to
        # end in something to answer — appending the wake's own `system` role here is the shape
        # that left four woken turns in a row with no reply.
        return [*history, {**(latest or {}), "role": "user", "content": said}]
    # Everything but the two fields the transcript already round-trips.
    carried = {key: value for key, value in (latest or {}).items() if key not in ("role", "content")}
    if carried:
        history[-1] = {**history[-1], **carried}
    return history


@contextlib.contextmanager
def _watching(unattended: bool):
    """Open `nobody_watching` for a turn whose client said nobody is there, and nothing otherwise.

    A plain `if` around a `with` would mean writing the turn body twice. This is the same
    branch, once, in the only place that knows the answer.
    """
    if unattended:
        with session_context.nobody_watching():
            yield
    else:
        yield


#: One per conversation: "is a turn running here — if not, begin one" as a single step.
_STARTING: dict[str, threading.RLock] = {}
_STARTING_GUARD = threading.Lock()


def _starting(conversation_id: str) -> threading.RLock:
    """The lock every starter of a turn holds from its "nothing is running" to its `begin_turn`.

    Four things start a turn in a conversation that already exists: a typed message, something
    queued behind the last turn, mail from the agent tree, and a wake. Each asked "is one
    running?" and then began one, and none of them asked under a lock — so two could both hear
    "no". `live_turns.begin` replaces the record, which makes the loser a run nobody can see or
    stop. It was a narrow window while a handler held its turn open for its agents; it is the
    ordinary moment now that he ends his turn to wait (2026-12-18), because that is exactly when
    a queued message goes *and* when reports come in.

    Held only across things that do not themselves hand a turn to `kernel/turns`: its dispatcher
    runs `start_from_mail` under its own lock, and wanting that one while holding this is the
    deadlock. So `agents.post` — which may dispatch — is always called outside it. Re-entrant
    because the dispatcher may run a starter on the thread that asked.
    """
    with _STARTING_GUARD:
        return _STARTING.setdefault(conversation_id, threading.RLock())


def begin_turn(
    conversation_id: str,
    config,
    gather,
    opening: str = "",
    sent_from: str = "",
    unattended: bool = False,
    supervised: turns.Request | None = None,
    spoken: bool = False,
):
    """Start a turn, supervised, and return the stream to watch. **The only way one begins.**

    `supervised` is the slot a background turn holds in `kernel/turns`, handed back when the turn
    is over. None for a turn the person started, which never waits for a slot.

    There used to be two. A typed message came through here and got the whole apparatus — a
    live turn the window can follow, a stop switch, a steer queue, the session binding, the
    fold announcement, one place that closes the books however it ends. A turn Kith started
    himself — a reminder due, a background task finished — went through `continue_conversation`,
    which built the messages and drove `_turn` by hand and had none of it.

    Not a design. `continue_conversation` was written on 2026-08-14 to settle a layering
    complaint: `services/scheduler` was importing three *private* functions out of this module,
    the last upward edge in the tree. Exposing something public for it to call was right. What
    it exposed was a second copy of the turn half — written five days after `work()` had already
    been split off the request thread (2026-08-08) and the live turn had already stopped
    belonging to a connection (2026-08-09). The door it needed was open; it built another one.

    So the two paths cost you: an unattended turn could not be watched (the window has listened
    for `changes.publish("turn", ...)` since it shipped, and only `live_turns.begin` sends it —
    so the transcript grew on disk and you found out on reload), could not be stopped, and could
    not be steered — `/steer` answers "nothing is running", so typing at it started a *second*
    turn on the same conversation.

    `gather` is a callable, not a list, and that is the one piece of this that is not simply a
    move. Reading the transcript and building the prompt happen on the turn's own thread because
    building it can fold, and a fold is a model call: measured at a 1.57M-character backlog, a
    full round trip before the real request was sent. Handing this a finished list would drag
    that back onto whichever thread called — the request thread for a chat, the scheduler's one
    timer thread for a reminder.
    """
    # A turn is a loop, and the transcript keeps its shape: what he reasoned, what he said,
    # what he called and what came back, in the order it happened. Anything less and a resumed
    # conversation is a summary of itself.
    recorder = _Recorder(conversation_id)
    # Not a queue owned by this request any more — see `services/live_turns`. The turn's output
    # outlives the connection that asked for it, so leaving mid-answer and coming back attaches
    # to the same stream instead of finding a finished wall of text.
    live = live_turns.begin(conversation_id)
    # And written down, so the transcript and the stream can be recognised as the same turn.
    #
    # Here rather than inside `live_turns.begin`, which is kernel and must not reach up into a
    # service to write a file — and here rather than in `_Recorder`, which writes what the turn
    # *says*: this is written before it has said anything, and a turn that dies before its first
    # token still has to be identifiable by whoever was attached to it.
    #
    # After the user or system message that prompted it, on both paths in, which is what makes
    # the boundary right: everything before the marker is history and stays, everything the turn
    # writes after it is the turn's and can be dropped by a client already receiving it live.
    conversations.record_event(conversation_id, "turn", {"turn": live.id})

    # Held as a local for the life of this turn, not re-read from `_RUNNING` between events.
    # See `_arm`: the dict says which turn is current, and a turn asking that question about
    # itself gets the wrong answer the moment a second one starts in the same conversation.
    stop_switch = _arm(conversation_id)

    def work():
        """Advance the turn to the end, whether or not anyone is still reading.

        This used to be the body of the response generator, and that is what made the browser
        load-bearing: a generator only advances when something pulls on it, and the thing
        pulling was Flask writing to the socket. Close the tab, switch conversations, drop the
        wifi, and the turn stopped mid-step — not because anything cancelled it, but because
        nothing was left asking for the next one. Work already done survived (the recorder
        writes as it goes); the rest simply never happened.

        Now the turn runs here, on its own, and the response below is only a reader. What a
        disconnect costs you is the live view, not the turn.
        """
        failed = ""
        try:
            # Bound for the whole turn, so a tool that acts on a project records that this
            # session is the one working on it. Starting a project here and having nothing
            # know whose it was is how `conversations.project_id` stayed null from the day it
            # was added: read on every turn to pick the project memory, written by nobody.
            #
            # Entered *inside* the worker, not around it. The binding is a ContextVar, and a
            # thread does not inherit its parent's — a `with` in the request thread would leave
            # every tool call in here believing it belonged to no conversation, which is silent
            # rather than loud: files still get written, and nothing records whose turn wrote
            # them. See `copy_context` below for the other half of that.
            with (
                session_context.working_in(conversation_id),
                session_context.arriving_from(sent_from),
                session_context.spoken(spoken),
                _watching(unattended),
                # An agent works in its own worktree, and every path in the turn lands there. A
                # no-op for a chat. See `services/agents.pinned`.
                agents.pinned(conversation_id),
            ):
                # Reading the transcript and building the prompt happen *here*, not on the
                # request path, because building it can fold — and a fold is a summarisation
                # call to the model. On a long conversation it is a large one: measured on a
                # real transcript, a 1.57M-character backlog, about 390k tokens, a full
                # round-trip before the actual request was even sent.
                #
                # It also said nothing while it did it. The `compacting` event is emitted from
                # inside the turn, and the turn had not started — so the one thing that could
                # have explained the wait was structurally unable to fire. It reads as "he
                # takes ages before he answers", and every explanation you reach for first —
                # the reasoning effort, a slow provider — is wrong, because those come after.
                #
                folded: dict = {}
                # One tool layer for the whole turn, and the fold before it. A fold is sent as a
                # prefix of what this conversation last sent so it can be read from the cache,
                # and the tools block sits in front of every message on the wire — a fold built
                # with a second, separately snapshotted set of tools is a different prefix.
                tool_host = tools.host(AGENT_DB_PATH)
                messages = _build_messages(
                    gather(),
                    config,
                    conversation_id,
                    folded,
                    tool_chars=_tool_block_chars(),
                    schemas=tool_host.schemas(),
                )
                # The present-state block this turn is about to send, written down beside the
                # message that started it. The next turn replays this turn from the transcript,
                # and a block that existed only in memory is the one part of it that could never
                # be replayed — so the prompt stopped matching at the first message of this turn
                # and everything after it was re-billed. See `openai_compat.with_context`.
                _record_present(conversation_id, messages)
                if folded.get("happened"):
                    # Say so, and say how much went. The context reading the meter shows is
                    # taken *after* this, so a conversation several times over its window reads
                    # as comfortable and the fold looks gratuitous — the one number a person
                    # checks is the one number that cannot show the problem.
                    live_turns.publish(
                        live,
                        json.dumps(
                            {
                                "type": "compacting",
                                "foldedFrom": folded["fromChars"],
                                "foldedTo": folded["toChars"],
                            }
                        )
                        + "\n",
                    )

                # The switch is handed to `_turn` rather than checked out here. Checking it
                # here meant returning out of this loop with the generator suspended mid-body,
                # and an abandoned generator is not a finished one: everything after its last
                # `yield` — the turn-log row saying what the turn spent, the feed's own "done" —
                # never ran. Stopping is the one case where you most want that row.
                for line in _turn(
                    recorder,
                    messages,
                    config,
                    conversation_id,
                    opening,
                    stop_switch=stop_switch,
                    tool_host=tool_host,
                ):
                    live_turns.publish(live, line)
                    if line.startswith('{"type": "error"'):
                        failed = str(json.loads(line).get("message") or "the turn failed")
        except Exception as exc:
            # Broad on purpose: this thread is the only one running the turn, and no reader can
            # see an exception raised here — an uncaught one would leave every watcher waiting
            # for an end that never comes.
            failed = str(exc)
            live_turns.publish(live, json.dumps({"type": "error", "message": str(exc)}) + "\n")
        finally:
            _disarm(conversation_id, stop_switch)
            # What nobody got round to reading is sent, not deleted.
            #
            # This was `steering.forget` — the turn ends, anything still queued is dropped, on the
            # reasoning that it belonged to a turn now over and would land in a prompt whose
            # history no longer matched. The premise is right and the conclusion was wrong: it is
            # a thing the person typed and nobody answered, and the fix for "it would be stale in
            # that prompt" is a *new* prompt, not the bin.
            #
            # Read before `finish` and sent after it: `live_turns.begin` replaces whatever record
            # is there, so starting the next turn before this one has released its readers is the
            # race that leaves a run nobody can watch — see `continue_conversation`.
            try:
                unread = steering.take_message(conversation_id)
                if not (unread["content"] or unread["attachments"]) and not (stop_switch.is_set() or failed):
                    # Nothing said *to* this turn went unread, so the first thing queued *behind*
                    # it goes — one, in a turn of its own, and the turn it starts sends the next.
                    # Not after a Stop or a failure: "when you're done, also do the UI" does not
                    # mean "when I call this off" or "when it breaks", and starting it on top of
                    # either is Stop that did not stop. It stays in the list, where the window
                    # shows it held and offers to send it.
                    unread = steering.take_next(conversation_id)
                live_turns.finish(live)  # releases every reader, now and later
                if unread["content"] or unread["attachments"]:
                    _send_unread_steer(conversation_id, unread["content"], unread["attachments"])
                else:
                    # A turn something else started — a reminder, a finished job — is one nobody
                    # was watching, so what it ended by saying goes to their inbox. Not when they
                    # stopped it or typed into it: then they were there. Not in an agent, whose
                    # last words are a report to its handler, below.
                    if (
                        supervised is not None
                        and supervised.kind == "wake"
                        and not stop_switch.is_set()
                        and not agents.is_agent(conversation_id)
                    ):
                        try:
                            scheduler.report_back(conversation_id, failed)
                        except Exception:
                            traceback.print_exc()
                    # Mail that arrived after the last round took it, and — in an agent — the
                    # report to its handler. After `finish`, so a delivery here sees no turn
                    # running.
                    try:
                        agents.turn_ended(conversation_id, stopped=stop_switch.is_set(), failed=failed)
                    except Exception:
                        traceback.print_exc()
            finally:
                # The slot last, after the report has been posted: the handler it wakes is queued
                # by then, and freeing the slot is what lets the queue reach it.
                if supervised is not None:
                    turns.ended(supervised)

    # `copy_context().run` rather than a bare Thread target: everything else this request
    # established in ContextVars — the project, the turn's scratch notes, whether this is
    # the turn's scratch notes — has to travel with it. `turn_notes` keeps a turn to one checkpoint
    # per repo, so losing it would take the checkpoint chain with it.
    threading.Thread(
        target=contextvars.copy_context().run,
        args=(work,),
        name=f"kith-turn-{conversation_id}",
        daemon=True,
    ).start()
    return live


def continue_conversation(conversation_id: str, trigger: str) -> None:
    """Wake `conversation_id` with `trigger`: a turn started by something other than a typed message.

    The scheduler's door, and it no longer waits. It used to run the turn and drain it on the
    scheduler's one timer thread, which kept the scheduler serial at a price — a long turn held
    the timer, and nothing else was checked until it ended. The question that was deferred then,
    how many turns may run at once, has an answer now: `kernel/turns`. This queues the wake there
    and returns; the turn runs when a slot is free, through `run_queued`.

    The context is the caller's, copied now, which is what `begin_turn` used to copy when it was
    called from here directly.
    """
    turns.submit(
        turns.Request(
            conversation_id,
            lane="wake",
            kind="wake",
            text=trigger,
            context=contextvars.copy_context(),
        )
    )


def run_queued(request: turns.Request):
    """Start the background turn `request` asks for. The runner `kernel/turns` is given at boot.

    Returns the live turn, or None when there was nothing to start — the wake was steered into a
    turn already running, or the mail was taken by one.
    """
    if request.kind == "wake":
        return _wake(request.conversation_id, request.text, request)
    if request.kind == "mail":
        return start_from_mail(request.conversation_id, request)
    return None


def _wake(conversation_id: str, trigger: str, supervised: turns.Request | None = None):
    """Say `trigger` to a conversation: into the turn running there, or as a turn of its own."""
    # A turn already running here is told, rather than raced.
    #
    # Nothing checked. The scheduler called this whenever a reminder came due, so a reminder
    # firing forty seconds into a turn started a *second* turn in the same conversation, and both
    # ran at once: two threads writing `said` events into one transcript, interleaved, each
    # finishing with its own answer. From a chair that is one reply that appears to split in half
    # and then argue with itself about the same test suite. It is also the race
    # `queued-send.ts` describes — two turns sharing one live-turn slot and one stop switch, where
    # the loser is a run nobody can stop, and `live_turns.begin` replacing the record is what
    # orphans it.
    #
    # It goes as mail from Kith, not as a steer. Both land at the next round boundary; a steer is
    # the person's own queue, and everything in it is theirs — drawn in the composer as something
    # they typed and can take back, recorded as their message, and in an agent headed "From your
    # person" and passed up to its handler as "Your person wrote to me directly". Measured in
    # December: 22 of 36 notices were in the transcript as the person's words.
    #
    # `post` asks again whether a turn is running, under the conversation's lock: one that ended
    # since the check above gets the notice in a turn of its own, the way any mail does.
    with _starting(conversation_id):
        if live_turns.current(conversation_id) is None:
            # `system`, not `user`. This was recorded as a message from the person, and it is not one:
            # nobody typed "One of your reminders just fired". Three things followed from that and all
            # three were wrong. On reload the interface rendered a scheduler's prose as something you
            # said, with an edit pencil offering to change it. Every later turn replayed it to the model
            # as your words, so a harness instruction became a standing request from your person. And the
            # conversation's message count grew by one for a turn nobody started.
            #
            # It is still a turn boundary — `full_messages` and `timeline` both treat `system` the way
            # they treat `user` — which is the part the old shape was really buying.
            conversations.record(AGENT_DB_PATH, conversation_id, "system", trigger)
            return begin_turn(
                conversation_id,
                # An agent's own model, not the install's: a finished task of its own can wake it.
                _config_for(conversation_id),
                lambda: _history_for_turn(conversation_id, {"role": "system", "content": trigger}),
                trigger,
                supervised=supervised,
            )
    # Outside the lock: `post` may hand a turn to the dispatcher — see `_starting`.
    agents.post(conversation_id, "", agents.NOTICE, trigger)
    return None


def _record_present(conversation_id: str, messages: list[dict]) -> None:
    """Write the turn's present-state block to the transcript, if the prompt carries one."""
    live = next((m for m in reversed(messages) if m.get("role") == "system" and m.get("_live")), None)
    if live is not None and conversation_id:
        conversations.record_event(conversation_id, "present", {"text": str(live.get("content") or "")})


def _deliver_steer(conversation_id: str) -> str | dict:
    """Hand the running turn what is waiting, and write it down as it goes.

    The record is written here rather than when the person pressed Enter, because until a round
    takes it a steer is a thing that might still be withdrawn, or might end up being sent as its
    own message instead. Recording at the moment of delivery means the transcript says what
    actually reached him, and says it immediately before the round that acted on it.

    The `steer` change is what takes the pending line off the screen: the interface shows what is
    queued, so the queue emptying is a change to something being displayed.
    """
    steered = steering.take_message(conversation_id)
    said, attached = steered["content"], steered["attachments"]
    parts = []
    #: The words as the window shows them, when they reached an agent — which reads them headed.
    shown = ""
    if said or attached:
        recorded, extra = agents.from_person(conversation_id, _as_recorded(said, attached))
        conversations.record(AGENT_DB_PATH, conversation_id, "user", recorded, extra=extra)
        changes.publish("steer", conversation=conversation_id)
        if extra is not None:
            # The person wrote to an agent directly, and its handler should know.
            shown = _as_recorded(said, attached)
            agents.person_said(conversation_id, shown)
        if said:
            parts.append(agents.from_person(conversation_id, said)[0] if shown else said)
    # And mail from the agent tree — a handler's instruction, an agent's report or question — on
    # the same boundary, recorded by `agents.take` as it is taken.
    mail = agents.take(conversation_id)
    #: The part a fold keeps word for word: what the person said, and what an agent's handler did —
    #: the handler is that agent's person. Reports and notices are work, and may be summarised.
    asked = "\n\n".join([*parts, *(str(one["content"]) for one in mail if one["role"] == "user")])
    parts.extend(str(one["content"]) for one in mail)
    words = "\n\n".join(parts)
    mixed = {"asked": asked} if asked != words else {}
    if not attached:
        return {"content": words, "said": shown or words, **mixed} if shown or mixed else words
    # A picture goes in the way one sent with a message does: saved to his inbox, then shown to
    # him if the model can see and pointed at if it cannot. The same step, so the two cannot drift.
    return {
        "content": _with_attachments({"role": "user", "content": words, "attachments": attached})["content"],
        "said": _as_recorded(said, attached),
        **mixed,
    }


def _as_recorded(said: str, attached: list[dict]) -> str:
    """A steer's words as the transcript keeps them, naming what came with them.

    The transcript keeps text and drops bytes, so a steer that was only a picture would be
    recorded as an empty message — a blank bubble on reload, and a turn boundary with nothing in
    it that some providers refuse outright. Named the way the composer names a file it sent.
    """
    names = "\n".join(f"[attached {a.get('name') or 'attachment'}]" for a in attached)
    return f"{said}\n\n{names}".strip()


def _send_unread_steer(conversation_id: str, said: str, attached: list[dict] | None = None) -> None:
    """Send what the turn never reached, as an ordinary message in a turn of its own.

    Not carried into the old prompt — that was the right objection to keeping it, and a new turn
    is the answer to it. The message is recorded here and the turn reads it back off the
    transcript, the same path a typed message takes, because that is what it now is: something
    said that nobody answered.

    Best-effort and swallowed. This runs in the `finally` of a turn that has already released its
    readers, and a failure to start the next turn must not be raised into a thread nobody is
    watching. The text is in the transcript either way, so the worst case is that it waits for the
    next thing the person says rather than being lost.

    Something the person typed, so a turn of theirs: started at once, never queued. Not waited
    for either — it runs on its own thread like any other, and draining it here would hold the
    finishing turn's thread, and a background turn's slot with it, for the whole of the next turn.
    """
    try:
        with _starting(conversation_id):
            if live_turns.current(conversation_id) is not None:
                # A turn began here since the last one ended — an agent's report arrived in the
                # gap. Not a second turn beside it: back on the list, and that turn reads it at
                # its next step, which is still after the turn it was queued behind.
                if steering.steer(conversation_id, said, attached) or steering.steer(
                    conversation_id, said, attached, steering.AFTER
                ):
                    changes.publish("steer", conversation=conversation_id)
                    return
            shown = _as_recorded(said, attached or [])
            recorded, extra = agents.from_person(conversation_id, shown)
            conversations.record(AGENT_DB_PATH, conversation_id, "user", recorded, extra=extra)
            changes.publish("steer", conversation=conversation_id)
            if extra is not None:
                # Said to an agent its handler may have stopped meanwhile: this starts it again.
                agents.reopen(conversation_id)
                agents.person_said(conversation_id, shown)
            # The attachments ride on the request's copy and are merged onto the recorded one, the
            # path a typed message with a picture takes — see `_history_for_turn`.
            latest = {"role": "user", "content": recorded, **({"attachments": attached} if attached else {})}
            begin_turn(
                conversation_id,
                # An agent's own model, not the install's: the steer may have been said to an agent.
                _config_for(conversation_id),
                lambda: _history_for_turn(conversation_id, latest),
                recorded,
            )
    except Exception:
        traceback.print_exc()


def start_from_mail(conversation_id: str, supervised: turns.Request | None = None):
    """Start a turn in a conversation from the mail waiting for it. The agent tree's door.

    Reached through `kernel/turns`, which runs it inside the request's own context — a fresh one,
    not the caller's. The caller of `agents.deliver` is usually a tool call in another session — a
    handler starting an agent, an agent reporting — and `begin_turn` carries every ContextVar of
    whoever calls it onto the new turn's thread: the caller's worktree pin, its turn notes, its
    unattended flag. A child turn inheriting its handler's worktree would write in it.

    Looks again before starting, because time has passed since the mail was posted: a turn may
    have started here and taken the mail at a round boundary, or a handler may have stopped this
    agent while it waited for a slot. Either way there is nothing to start, and the mail that is
    left waits for whatever reads it next.
    """
    with _starting(conversation_id):
        if live_turns.current(conversation_id) is not None:
            return None
        found = agents.row(conversation_id)
        if found is None or (
            found.get("parent_id") and found.get("agent_state") in (agents.STOPPED, agents.CLOSED)
        ):
            return None
        mail = agents.take(conversation_id)
        if not mail:
            return None
        latest = mail[-1]
        return begin_turn(
            conversation_id,
            _config_for(conversation_id),
            lambda: _history_for_turn(conversation_id, latest),
            str(latest["content"]),
            supervised=supervised,
        )


def _config_for(conversation_id: str):
    """The install's config, on the model an agent was started with when it was given one."""
    found = agents.row(conversation_id) or {}
    model = agents.model_for(str(found.get("agent_model") or "")) if found.get("parent_id") else ""
    base = default_config()
    return merge_overrides(base, {"model": model}) if model else base


def _tool_block_chars() -> int:
    """How many characters the tool declarations take in a request.

    Measured here because this is an adapter and `kith.tools` is one too — the fold needs the
    number, not the registry, and taking a database path in order to go and total the schemas
    itself is what made `services/history.py` import the adapter layer.
    """
    return sum(len(json.dumps(schema)) for schema in tools.tool_schemas())


class _Recorder:
    """Writes a turn to the transcript as it happens, keeping its shape.

    Deltas are buffered and flushed as blocks rather than written per token: a line per
    token would be a hundred-thousand-line file for one afternoon, and the block is the
    unit anything reading it back wants anyway.

    A block is flushed when the channel changes — reasoning to prose, prose to a tool call —
    which is exactly how the live view decides where one part ends and the next begins. That
    is deliberate: a resumed conversation should look like the one you had, not like a
    transcript of it.
    """

    def __init__(self, conversation_id: str) -> None:
        self.conversation_id = conversation_id
        self.channel = ""
        self.buffer: list[str] = []
        self.said: list[str] = []
        #: The latest context reading, written once when the turn ends. See `saw`.
        self.context: dict = {}
        #: The FIRST reading of the turn — round 1, before this turn's own tool calls added
        #: anything. That makes it the size of everything actually *persisted* going into this
        #: turn: persona, folded brief, prose said so far, tool schemas. Round-to-round growth
        #: within a turn is real but thrown away on the next one (see `history.py`'s docstring
        #: on why tool history isn't replayed) — so `self.context` bounces with how much work a
        #: given turn happened to do, while this climbs steadily with the conversation itself
        #: and is what a meter meant to answer "how much of my history is in here" should show.
        self.baseline_context: dict = {}
        self.folded = False
        #: Rounds sent again. Rides home on the same record as `folded` — both are facts about
        #: how the turn went rather than things it said, and a reopened conversation should read
        #: the same as the live one did.
        self.retried = 0

    def saw(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "delta":
            role = "reasoning" if event.get("role") == "reasoning" else "text"
            if role != self.channel:
                self._flush()
                self.channel = role
            self.buffer.append(event.get("text") or "")
            return
        # Anything else ends whatever block was open, so ordering survives.
        self._flush()
        if kind == "context":
            # Held, not written. One of these lands every round, and each is a *reading* of the
            # window rather than something that happened — so the last one is the only one still
            # true, and forty categorised breakdowns in the transcript would all say what it
            # says. Written once in `finish`.
            if not self.baseline_context:
                self.baseline_context = event.get("context") or {}
            self.context = event.get("context") or {}
            return
        if kind == "compacting":
            # This one IS an event, and a rare one worth keeping: it means the turn ran out of
            # room and paid for a summary. A reopened conversation should show that its middle
            # is notes rather than the original steps.
            self.folded = True
            return
        if kind == "writing":
            # Live only. A tool call being written is the same call the `tool_call` event will
            # record in full a moment later, so writing it down would be the same action twice —
            # and ten times over for a large one.
            return
        if kind == "retrying":
            if not event.get("host"):  # a wait for a full host is not a round that failed
                self.retried += 1
            return
        if kind == "directive":
            # What the harness told the turn, mid-turn. Kept because it is the only record that
            # it happened at all: a directive lives in the round's own message list and nowhere
            # else, so a turn that was nudged four times looked afterwards exactly like one that
            # was not. Written as its own kind, which `conversations.full_messages` does not
            # reconstruct — so it is legible in the transcript and never replayed into a later
            # turn's prompt, which is the whole point of it being turn-local in the first place.
            #
            # Except the one marked `held`: a turn sent back to finish goes on from the answer it
            # had already given, so that answer and this are part of what every later round sent.
            conversations.record_event(
                self.conversation_id,
                "directive",
                {"text": event.get("text", ""), **({"held": True} if event.get("held") else {})},
            )
            return
        if kind in ("tool_call", "tool_result", "stats"):
            # Already scrubbed by `_turn` before it got here — see the note at the call site.
            conversations.record_event(self.conversation_id, kind, event)
            return
        if kind == "kept_reasoning":
            # The thinking behind the closing answer; `full_messages` puts it back on that answer.
            conversations.record_event(
                self.conversation_id,
                "kept_reasoning",
                {"reasoning": event.get("reasoning"), "reasoning_model": event.get("reasoning_model", "")},
            )

    def finish(self, error: str | None = None, stopped: bool = False) -> None:
        self._flush()
        # The window as it stood when the turn ended, and whether it had to fold to get there.
        # Written on the error and stopped paths too: a turn that died is exactly the one whose
        # context reading you want to look at afterwards.
        if self.context:
            conversations.record_event(
                self.conversation_id,
                "context",
                {
                    "context": self.context,
                    "baseline": self.baseline_context,
                    "folded": self.folded,
                    "retried": self.retried,
                },
            )
        if error:
            conversations.record_event(self.conversation_id, "error", {"message": error})
        if stopped:
            conversations.record_event(self.conversation_id, "stopped", {})
        # The whole reply as one message, which is what the next turn's prompt needs. Written
        # on the error and disconnect paths too: an interrupted turn is exactly the one whose
        # half-answer you want to keep.
        #
        # One paragraph for each round he said something in. Put end to end they read "…the build
        # now.The build is green.", in the search, the exports and anything else that reads the
        # message rather than the rounds. And the line a conversation is listed under is where the
        # turn ended, not the first thing said on the way there.
        said = [piece.strip() for piece in self.said]
        if said:
            conversations.record(
                AGENT_DB_PATH, self.conversation_id, "assistant", "\n\n".join(said), closing=said[-1]
            )

    def _flush(self) -> None:
        text = "".join(self.buffer)
        self.buffer = []
        if not text.strip():
            self.channel = ""
            return
        if self.channel == "reasoning":
            conversations.record_event(self.conversation_id, "reasoning", {"text": text})
        elif self.channel == "text":
            conversations.record_event(self.conversation_id, "said", {"text": text})
            self.said.append(text)
        self.channel = ""


#: What a tool-call event carries for the model's next request and the transcript, and never for
#: the window: Gemini's signature, the round's reasoning, and which model produced it.
_FOR_THE_MODEL = ("thought_signature", "reasoning", "reasoning_model")


def _readable(event: dict) -> dict:
    """One transcript line, with a picture's bytes left out of it.

    The conversation stopped carrying base64 when the image leak was fixed, and the
    transcript went on storing every byte: a six-round turn that looked at one page came to
    360KB, of which 344,943 was a single string.

    That is not a context cost — nothing re-reads it — but it is against the whole point of
    the file. The reason transcripts are plain-text JSONL rather than rows in a table is that
    you can grep them, open them in an editor, and still read them in ten years. One `grep`
    hit that prints 345,000 characters of base64 is none of those things, and it is bytes on
    disk forever for every image he ever looks at.

    Nothing is lost. The path is in the same record, the file is in his folder, and the
    interface only ever tested this field for truthiness to say "looked at it" — it never
    rendered the data URI. So the trail still says which image, when, and that he saw it.
    """
    if event.get("type") == "tool_call" and ("thought_signature" in event or "reasoning" in event):
        # Both are for the model, not the window — and the reasoning is already on the stream
        # as it happened, so repeating it on the call card would only send it twice.
        return {k: v for k, v in event.items() if k not in _FOR_THE_MODEL}
    if event.get("type") != "tool_result":
        return event
    out = {**event, "result": without_image(event.get("result"))}
    # The bytes go to a file beside the transcript instead, so the next turn can send the picture
    # again exactly as this one did. Leaving it out of the replay changed the prompt at the first
    # picture of every turn that looked at one, and the cache stopped there.
    kept = conversations.keep_pictures(_images_from(event.get("result")))
    if kept:
        out["pictures"] = kept
    return out


class _MindFeed:
    """A chat turn, on the record.

    Chat used to leave no trace anywhere except its own transcript: no line on the Mind
    feed, no row in the flight recorder. Every mode the runner has wrote both, and the one
    path where most of the real work happens wrote neither — so "what has he been doing"
    could be answered for some work and not for the afternoon you spent together — a 40k turn
    visible in one place while a 200k one left no trace at all.

    It matters more now that the Mind panel is per session. A conversation you have never
    left working would otherwise show an empty panel forever, which reads as broken rather
    than as "he has not gone off on his own here".

    Deliberately the same shapes the runner emits — `reply` as the head, `tool`, `tokens`,
    `done` — so the panel renders a turn exactly as it renders a step. A second vocabulary
    for the same events would have meant a second renderer.
    """

    def __init__(
        self, conversation_id: str, opening: str = "", stop_switch: threading.Event | None = None
    ) -> None:
        self.conversation_id = conversation_id
        self.opening = opening
        #: The turn's own stop switch, so a session past its budget can be stopped the same
        #: way a person stops one. The cap used to `rest` the session instead — tell it to
        #: stop keeping going — and there is no keeping going to stop.
        self.stop_switch = stop_switch
        # One of these per turn, so this is where the turn's spending meter starts from zero.
        # Guarded like every other feed call here: bookkeeping must never take a turn down.
        try:
            feed.new_turn(conversation_id)
        except Exception:
            pass
        self.tools: list[str] = []
        #: Names of the calls that came back a failure, one entry per failed call. Counted
        #: against `tools` this is the per-tool failure rate — the number that was missing when
        #: `edit_files` spent weeks failing 29% of the time with nothing to say so.
        self.failed: list[str] = []
        self.rounds = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.tokens_uncached = 0
        #: What he said in the last round that said anything, which is the turn's outcome. All of it
        #: put together opened with "Checking the build now." and kept that as the outcome.
        self.said = ""
        self.round_over = False
        #: The ledger's first and last readings of this turn, kept for the flight recorder.
        #:
        #: Both, because they answer different questions and the row needs to tell them apart.
        #: The first is what arrived *before* this turn did anything — persona, tool schemas,
        #: injected memory and project state — so it is the number the context-injection work
        #: moves. The last is what the turn grew to under its own tool results, which is the
        #: number the trimming work moves. `_Recorder` keeps the same pair for the transcript;
        #: this one is for the durable row, and neither is worth deriving from the other.
        self.context: dict = {}
        self.baseline_context: dict = {}
        self.error: str | None = None
        self.started = time.monotonic()
        self._publish("reply", f"you: {opening.strip()[:80]}" if opening.strip() else "you: (attachment)")

    def _publish(self, kind: str, text: str, **fields) -> None:
        try:
            feed.publish(kind, text, conversation=self.conversation_id, **fields)
        except Exception:
            # A feed line must never be the thing that takes a turn down.
            pass

    def saw(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "tool_call":
            self.tools.append(event["name"])
            self._publish(
                "tool",
                describe_call(event["name"], event.get("arguments") or {}),
                tool=event["name"],
                args=short_args(event.get("arguments") or {}),
            )
        elif kind == "delta" and event.get("role") == "text":
            if self.round_over:
                self.said, self.round_over = "", False
            self.said += event.get("text") or ""
        elif kind == "tool_result":
            # Whether it worked, which the row never used to carry. `domain.tooling.call_failed`
            # reads both levels of `run_tool`'s answer: several handlers report their own
            # failures inside a successful envelope, and those are the ones worth catching.
            if tooling.call_failed(event.get("result")):
                self.failed.append(str(event.get("name") or ""))
        elif kind == "context":
            # One lands every round. Each is a *reading* rather than something that happened,
            # so only the first and the last are kept — see the fields' own note for why both.
            reading = event.get("context") or {}
            if reading:
                if not self.baseline_context:
                    self.baseline_context = reading
                self.context = reading
        elif kind == "stats":
            stats = event.get("stats") or {}
            # What this host actually charged, added to its running bill — the number host
            # ranking reads instead of the price list. See `services/host_costs`.
            host_costs.observe(stats)
            fresh = int(stats.get("uncachedTokens") or 0)
            out = int(stats.get("responseTokens") or 0)
            # A fold is paid for and counted in the tokens, but it is not one of the turn's rounds.
            if event.get("purpose") != "fold":
                self.rounds += 1
                self.round_over = True
            self.tokens_in += int(stats.get("promptTokens") or 0)
            self.tokens_out += out
            self.tokens_uncached += fresh
            # And onto the conversation's own running totals, which is what the agent map shows
            # beside each agent. Per round rather than per turn, so a long turn's figures move
            # while you watch it.
            try:
                repo.conversations.add_usage(
                    AGENT_DB_PATH,
                    self.conversation_id,
                    tokens=int(stats.get("promptTokens") or 0) + out,
                    cost=float(stats.get("costUsd") or 0.0),
                    context=int((self.context or {}).get("used") or 0) or None,
                    model=str(stats.get("model") or ""),
                )
            except Exception:
                pass
            self._publish(
                "tokens",
                f"{fresh + out:,} tokens",
                tokens={
                    "round": self.rounds,
                    "uncached": fresh,
                    "cached": int(stats.get("cachedTokens") or 0),
                    "out": out,
                },
            )
            # Meter the session, and stop the turn if this round took it past its budget. The
            # message telling the person why is written by `charge_session`; what is left here
            # is the acting on it.
            if feed.charge_session(self.conversation_id, fresh, float(stats.get("costUsd") or 0.0)):
                if self.stop_switch is not None:
                    self.stop_switch.set()
        elif kind == "retrying":
            # The one event in a turn that is otherwise write-only. In the message it is a live
            # line that the error then replaces, so afterwards there is no evidence the retry
            # ran — and against a dead network the whole sequence is over in about six seconds,
            # because name resolution fails in hundredths rather than timing out. So "is the
            # retry working" was unanswerable from the screen while the loop was, in fact,
            # trying six times. Here it is timestamped and it stays.
            full = event.get("host")
            again = f"reconnecting — attempt {int(event.get('attempt') or 0) + 1}"
            self._publish("retrying", f"waiting for {full}, which is full" if full else again)
        elif kind == "error":
            self.error = event.get("message")
            self._publish("error", str(self.error))

    def _composition(self) -> dict | None:
        """The two readings, reduced to the only part worth keeping forever.

        Just the `lines`. `window`, `used`, `free` and `share` are either constant for the
        model or already on the row as `tokens_in`, and a row that restates them is a row that
        can disagree with itself. None when no reading arrived — a local model reports no
        window, and "no reading" must stay distinct from "the window held nothing".
        """
        if not self.baseline_context:
            return None
        return {
            "baseline": self.baseline_context.get("lines") or [],
            "final": (self.context or self.baseline_context).get("lines") or [],
        }

    def finish(self) -> None:
        self._publish("done", "turn complete")
        outcome = f"error: {self.error}" if self.error else (self.said.strip()[:280] or "answered")
        try:
            repo.conversations.add_usage(
                AGENT_DB_PATH, self.conversation_id, seconds=time.monotonic() - self.started
            )
        except Exception:
            pass
        try:
            repo.messages.add_turn_log(
                AGENT_DB_PATH,
                clock.now_iso(),
                "chat",
                self.opening.strip()[:80] or None,
                self.tools,
                self.tokens_in,
                self.tokens_out,
                round(time.monotonic() - self.started, 2),
                outcome,
                tokens_uncached=self.tokens_uncached,
                context=self._composition(),
                failed=self.failed,
            )
        except Exception:
            # Accounting. The turn already happened and the person already has the answer;
            # failing to write down what it cost must not retroactively fail it.
            pass


@api.post("/chat")
@api.input(ChatRequestSchema, arg_name="payload")
@api.doc(
    summary="Stream an agent turn",
    description=(
        "Runs the agentic loop (the model may call its memory/notes/task "
        "tools) and streams `application/x-ndjson`: one JSON object per line.\n"
        "\n"
        "**This list is the contract.** It was for a long time a partial one — it described "
        "seven of the fifteen types the loop actually yields, so a client written against it "
        "silently dropped the half that says what is happening between rounds. "
        "`tests/test_the_cli_speaks_the_documented_stream.py` now compares this text against "
        "what `services.agent_loop` emits, so the two cannot drift again.\n"
        "\n"
        "The turn itself:\n"
        '- `{"type":"conversation","id":"..."}` — first, always; a chat started without an id '
        "learns its own here\n"
        '- `{"type":"context","context":{...}}` — what is in the window at the start of the '
        "turn, itemised by category\n"
        '- `{"type":"delta","role":"reasoning"|"text","text":"..."}`\n'
        '- `{"type":"writing","name":"...","path":"...","chars":N}` — a tool call still being '
        "written, throttled; live only, never recorded\n"
        '- `{"type":"tool_call","id":"...","name":"...","arguments":{...}}`\n'
        '- `{"type":"tool_result","id":"...","name":"...","result":{...}}`\n'
        '- `{"type":"tool_output","id":"...","text":"..."}` — what a running call has printed '
        "since the last one (a shell command's output as it happens); live only, never recorded\n"
        '- `{"type":"stats","stats":{...}}` (one per model request, so several per turn — '
        "`uncachedTokens` is the prompt with cache hits removed)\n"
        '- `{"type":"error","message":"..."}`\n'
        '- `{"type":"done"}` (terminal)\n'
        "\n"
        "What is happening around it — each of these means the turn changed shape, and a "
        "client that ignores them shows a turn that appears to stall:\n"
        '- `{"type":"compacting","used":N,"window":N}` — the context is being folded\n'
        '- `{"type":"retrying","attempt":N,"message":"..."}` — the round failed and is being '
        "tried again; with `host`, that pinned host is full and is being waited for\n"
        '- `{"type":"steered","text":"..."}` — something you sent mid-turn was delivered at a '
        "round boundary\n"
        '- `{"type":"directive","text":"..."}` — the loop told itself something (a round that '
        "died, a round that came back empty)\n"
        '- `{"type":"kept_reasoning"}` — never sent: the reasoning behind the closing answer, '
        "which the route records for the next turn and does not stream"
    ),
    responses={200: "NDJSON stream of agent events"},
)
def chat(payload):
    config = merge_overrides(default_config(), payload.get("config") or {})
    client_history = payload.get("messages") or []
    agent = agents.is_agent(str(payload.get("conversationId") or "").strip())
    if agent:
        # The person may write to any agent in the tree, not only through its conductor.
        refused = agents.refuses_person(str(payload["conversationId"]).strip())
        if refused:
            return jsonify({"error": refused}), 409
        # On the model it was started with. What the window picked is for the person's own chats,
        # and switching an agent's model part-way through would also throw away its cache.
        config = _config_for(str(payload["conversationId"]).strip())

    # Which conversation this belongs to. Opened on the first message rather than when the
    # window opens, so idly launching the app does not litter the history with empties.
    #
    # Resolved *before* the prompt is built, not after: what this session is working on
    # decides which project's memory he is shown, and building the prompt first meant that
    # question was asked with no session to ask it about.
    conversation_id = str(payload.get("conversationId") or "").strip()
    latest_message = next((m for m in reversed(client_history) if m.get("role") == "user"), None)
    latest = (latest_message or {}).get("content", "") or ""
    resumed = bool(conversation_id)

    # A turn already running here is told, rather than raced — the rule `_wake` follows for a
    # reminder, applied to a message.
    #
    # The window steers on its own when it knows a turn is running. It did not know on
    # 2026-10-21: its stream had dropped when Chromium restarted its network service, so the chat
    # looked idle, and "wtf" arrived here as a new message. `live_turns.begin` replaced the running
    # turn's record and `_arm` its stop switch, so the first turn — parked in a thirty-minute
    # `wait_for_agents` — carried on unseen and unstoppable, due to wake beside the second one in
    # the same conversation. Whatever a client believes, two turns in one conversation is never
    # what was meant.
    #
    # The reply is the running turn's own stream, from its start, which is what a client that
    # thought nothing was running needs to be shown.
    # From "is one running?" to `begin_turn` in one step — see `_starting`. A new conversation has
    # no id for anything else to start a turn in.
    with _starting(conversation_id) if resumed else contextlib.nullcontext():
        running = live_turns.current(conversation_id) if resumed else None
        said = latest.strip() if isinstance(latest, str) else ""
        attached = [a for a in (latest_message or {}).get("attachments") or [] if isinstance(a, dict)]
        if (
            running is not None
            and (said or attached)
            and _steer_or_answer(conversation_id, said, attached, agent)
        ):
            joined = live_turns.read(running)

            def follow():
                yield json.dumps({"type": "conversation", "id": conversation_id}) + "\n"
                yield from live_turns.drain(running, joined)

            return _ndjson(follow(), turn=running.id)

        if not conversation_id:
            conversation_id = conversations.start(AGENT_DB_PATH, latest)["id"]
        extra = None
        if agent:
            # Idle, finished or stopped: this starts it again, the way its handler's message would,
            # and the handler is told what the person said. The agent reads it headed as theirs.
            agents.reopen(conversation_id)
            agents.person_said(conversation_id, said)
            latest, extra = agents.from_person(conversation_id, said)
            latest_message = {**(latest_message or {}), "role": "user", "content": latest}
        else:
            # An agent works where its handler put it; the project the window is showing is not its.
            _bind_to_project(conversation_id, payload.get("projectId"))
        # What he was looking at on the canvas as he sent it, when the Canvas tab was in front.
        # Kept beside his words, not in them: the transcript and the sidebar show what he wrote,
        # and the model reads it as one line ahead of them (`canvas_view`).
        view = canvas_view.parse(payload.get("canvasView"))
        canvas_view.remember(conversation_id, view)
        if view:
            extra = {**(extra or {}), "canvas": view}
        conversations.record(AGENT_DB_PATH, conversation_id, "user", latest, extra=extra)
        # The message as the model reads it. Made from the recorded words and the recorded view by
        # the one function `conversations.full_messages` replays it with, so the next turn sends
        # these same bytes and its cache holds.
        sent = canvas_view.prefixed(view, latest) if view else latest

        # What this turn is being asked, resolved on the turn's own thread rather than here — see
        # `begin_turn`. The branch is the request's business: only a chat has a client copy of the
        # history to reconcile against the one on disk.
        def gather():
            # The client's own copy is prose-only by design (it strips tool calls before
            # ever sending them), so on a resumed conversation everything in it but the
            # message just typed is ignored and the transcript rebuilds the real thing,
            # tool history included. What the typed message carries beyond its text — an
            # attachment, a refused-diagram note — is merged back onto the transcript's copy of
            # it rather than added beside it; see `_history_for_turn`. Its text is `sent`, which
            # is what the transcript's copy now reads back as.
            if resumed:
                return _history_for_turn(
                    conversation_id, {**(latest_message or {"role": "user"}), "content": sent}
                )
            if view:
                return [{**one, "content": sent} if one is latest_message else one for one in client_history]
            return client_history

        # Where the message was typed, when a terminal typed it. Informational only — see
        # `session_context.arriving_from`, which is deliberately not the variable that grants
        # access to a folder. A client saying where it is must never widen what he may touch.
        live = begin_turn(
            conversation_id,
            config,
            gather,
            latest,
            sent_from=str(payload.get("cwd") or ""),
            # Said by the client, because only the client knows. The window is a screen with a
            # person in front of it; a CLI writing into a pipe is not. See `_watching`.
            unattended=bool(payload.get("unattended")),
            # Said in a voice call, so the start of the reply is read out. Informational, like
            # `cwd`: see `session_context.spoken`.
            spoken=bool(payload.get("spoken")),
        )
    # Just the first reader, joined the same way and at the same moment `/attach` joins for one
    # arriving later — which is the point: there is no separate "resume" path to keep in step.
    # Outside `generate` because a generator does not run until something pulls on it, and the
    # turn is already running by now. See `live_turns.read`.
    reader = live_turns.read(live)

    def generate():
        # Tell the client which conversation it is in before anything else, so a chat
        # started without an id can attach itself and reload into the same place.
        yield json.dumps({"type": "conversation", "id": conversation_id}) + "\n"
        yield from live_turns.drain(live, reader)

    return _ndjson(generate(), turn=live.id)


def _steer_or_answer(
    conversation_id: str, said: str, attached: list[dict], agent: bool, when: str = steering.NOW
) -> str:
    """Put a message for a running turn where it will be read. Its id, or "" if it could not be.

    An agent parked on a question to its handler reaches no round boundary until it is answered,
    so in an agent the person's words answer that question first. Otherwise they are a steer.
    Something said for *after* the turn is never an answer: it was addressed to what comes next.
    """
    if when == steering.NOW and agent and said and agents.answer(conversation_id, said, by=agents.PERSON):
        agents.person_said(conversation_id, said, answered=True)
        return "answered"
    id = steering.steer(conversation_id, said, attached, when)
    if id:
        changes.publish("steer", conversation=conversation_id)
    return id


def _bind_to_project(conversation_id: str, project_id: int | str | None) -> None:
    """Point a brand-new conversation at the project it was started in, before its prompt is built.

    The binding used to be written by the client, over a second request, once the stream had
    reported the id — which meant the *first* turn of every chat ran unbound. That is the turn
    where somebody says what they want, and it was the one turn assembled with no project: no
    `.kith/memory.md`, no plan, no columns, and — because the fallback declines to guess between
    two open projects — the full cross-project listing in their place. He was shown three
    projects and told nothing about the one he was in, so he went and read the others. Fifty-four
    of sixty-six conversations on this machine never acquired a binding at all.

    So it is written here, on the request that creates the conversation and before
    `_build_messages` asks which project this is. The client still sends its own request for the
    case this cannot cover — picking a project part-way through a chat that already exists.

    Silent on refusal, and that is `repo.conversations.set_project`'s existing rule rather than a
    new one: a conversation is stuck with the first project it picks. A resumed conversation
    carrying a stale `projectId` therefore cannot move its own binding, which is the whole
    protection. Silent on failure too — a turn must not die because bookkeeping did.
    """
    if project_id in (None, "", 0, "0"):
        return
    try:
        conversations.set_project(AGENT_DB_PATH, conversation_id, int(project_id))
    except Exception:
        pass


def _turn(
    recorder: _Recorder,
    messages: list,
    config,
    conversation_id: str,
    opening: str = "",
    *,
    stop_switch: threading.Event | None = None,
    tool_host=None,
):
    """One turn of the loop, streamed as it happens.

    Split out from the route so the session binding can wrap it in a `with` and every tool
    call inside knows which conversation it belongs to.

    Ends itself, on every path — that is what the `finally` is for. A turn can be over five
    ways: it finished, it reported an error, it died on the way out, someone stopped it, or the
    caller gave up on the generator. Two of them each used to close the books at their own site
    and the rest closed nothing at all, which is why a stopped turn left no turn-log row and a
    feed that never said "done". One exit means the recorder and the feed are finished exactly
    once, whoever decided the turn was over.

    `stop_switch` is read between events, which is the only place a turn can be interrupted
    without abandoning a tool call half-done. `agent_loop` has no cancellation hook of its own,
    so this is as fine-grained as stopping gets, and it is enough: the wait is one tool call,
    not the rest of the turn. None means nothing can stop this one — which is the reminder
    path in `services.scheduler`, where there is no one to click anything.
    """
    watcher = _MindFeed(conversation_id, opening, stop_switch=stop_switch)
    stopped = False
    error: str | None = None
    try:
        for event in stream_agent(
            messages,
            config,
            ollama_host(),
            AGENT_DB_PATH,
            # The loop is handed what it needs from the tool layer rather than importing it.
            # `kith.tools` is an adapter like this module, and an adapter is the right place to
            # reach for another one; a service reaching down for it was the arrow pointing the
            # wrong way. Built once per turn, which is also where the language-server question
            # and the database path get answered once — both are inputs to the cached prompt
            # prefix and must not change under a turn. Handed in by `work` when it has one,
            # because the fold before the turn was built against the same host.
            tool_host if tool_host is not None else tools.host(AGENT_DB_PATH),
            conversation_id=conversation_id,
            # Anything said while this turn is running, collected at the next round boundary.
            # A callable rather than the store itself: taking new input is this module's
            # business, and a loop that imported the queue would be the loop deciding where
            # messages come from.
            steer=lambda: _deliver_steer(conversation_id),
            # Asked when the turn is about to end: what the record says is still unfinished.
            finish=lambda answer: finishing.before_ending(conversation_id, answer),
            # No round cap: a turn runs until it answers, is stopped, passes its spending
            # limit, or stalls — see `agent_loop._STALLED_ROUNDS_BEFORE_STOPPING`.
            #
            # `expect_durable` stays off, and that was learned the hard way an hour after
            # turning it on. Work that leaves nothing behind really is a failure — the
            # whole point of one is to make progress nobody asked to watch. But a
            # conversation is not that, and cannot be told apart upfront: "what have you
            # been working on" is answered by answering it. With durability demanded, he
            # replied honestly that the board was empty and then wrote
            # `session-findings-2026-07-31.md` to satisfy the rule — a file nobody wanted,
            # about nothing, because the harness insisted on an artefact.
            #
            # The distinction that matters is not which path the work came in on. It is "asked to do
            # something" versus "asked something", and the transport does not know which
            # it is carrying. So the directive above asks him to do the work, and nothing
            # forces him to manufacture evidence of having done it.
        ):
            # Scrubbed once, here, and everything downstream sees the same object. It used to
            # be applied twice to every event — once inside `_Recorder.saw` on its way to the
            # transcript and once again at the `yield` — which meant two walks of every tool
            # result and two answers to "what did this tool return" that had to agree.
            # What the model needs back on later turns, kept for the transcript only.
            if event.get("type") == "kept_reasoning":
                # The reasoning behind his answer, for the transcript and the next turn's replay.
                # The window already saw it stream; it is not a thing to show twice.
                recorder.saw(event)
                continue
            kept = {key: event[key] for key in _FOR_THE_MODEL if event.get(key)}
            event = _readable(event)
            recorder.saw({**event, **kept} if kept else event)
            watcher.saw(event)
            # Scrubbed on the way out too, not only on the way into the transcript. The model
            # has not been sent base64 since the image leak was fixed and the transcript
            # stopped storing it shortly after — but this line went on streaming the whole data
            # URI to the browser, where the generic result renderer printed it. So looking at
            # the interface showed forty thousand characters of base64 sitting in a tool result,
            # which is indistinguishable from the bug that is actually fixed, and reasonable
            # grounds to think it was back.
            #
            # It is a real cost as well as a misleading one: 44KB per image over the wire and
            # into the DOM, for a string nothing on the other side can use. The interface only
            # ever tested the field for truthiness to say "looked at it".
            yield json.dumps(event) + "\n"
            if event.get("type") == "error":
                # `error` is itself a terminator, and nothing follows it. `return` out of a
                # try/finally runs the `finally` and ends the generator, so the tail below is
                # skipped — which is the intent here and is asserted.
                error = event.get("message")
                return
            if stop_switch is not None and stop_switch.is_set():
                # `break`, not `return`, so the tail below is reached. A stopped turn used to
                # end with *neither* `done` nor `error` — the stream simply stopped, which from
                # the client's side is indistinguishable from the connection dropping. There are
                # three ways a turn ends and it now says which one it was.
                stopped = True
                break
    except Exception as exc:
        # A turn that died on the way out — the provider hung up, the socket broke — rather than
        # one that reported an error event. Named here rather than left to propagate, because
        # `finally` below closes the books either way, and with nothing set it would close them
        # as though he had simply answered. The feed is told in the shape it already understands,
        # so the row reads the same as any other failed turn.
        error = str(exc)
        watcher.saw({"type": "error", "message": error})
        raise
    finally:
        # The single exit. Reached by all four ways a turn ends — it finished, it errored,
        # someone stopped it, or the reader gave up and closed the generator — so the books are
        # closed exactly once and no path can forget to do it.
        recorder.finish(error=error, stopped=stopped)
        watcher.finish()
    # After the `finally`, so the order the client sees is unchanged: the row is written and
    # the feed is closed, and only then does the stream say it is over.
    yield json.dumps({"type": "done"}) + "\n"

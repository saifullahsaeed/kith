"""The Terminal panel: your shells, his shells, and what he left running, in one list.

Two registries behind it — `engine/run/terminals` for a shell that can be typed into and
`engine/run/processes` for a command that cannot — and one shape in front, because to the person
looking they are the same thing: something running, with output to read and a way to end it.

Your clicks are not put through the permission gate. It exists to hold *Kith* to what you allowed;
a command you pressed Run on is yours. What cannot be undone is shown to you whole first
(`permissions.second_look`), because a block in a reply can run off the edge of its box.

Output is read by position and the read waits for more (`wait`), so a keystroke's echo arrives as
soon as the shell prints it without a stream being held open for the life of the panel.
"""

from __future__ import annotations

import base64
import contextlib
import time
from collections.abc import Iterator

from flask import jsonify, request

from kith.api.blueprint import api
from kith.engine.run.processes import Background, processes
from kith.engine.run.terminals import MAX_READ, Terminal, TerminalError, blanks, runnable, terminals
from kith.infra import permissions
from kith.kernel import session_context
from kith.services import agents

#: The longest a read is held with nothing to say. Bounds how long a request outlives a panel that
#: was closed, since a waiting one cannot tell.
_HOLD = 20.0

#: The most typed in one request. A paste larger than this is a file.
_MAX_TYPED = 256_000


def _body() -> dict:
    found = request.get_json(silent=True)
    return found if isinstance(found, dict) else {}


def _number(value: object, default: int) -> int:
    try:
        return int(str(value))
    except ValueError:
        return default


def _find(session_id: str) -> Terminal | Background | None:
    return terminals.get(session_id) or processes.get(session_id)


@contextlib.contextmanager
def _in_its_folder(conversation_id: str) -> Iterator[None]:
    """Where that conversation works: its project's folder, or an agent's own copy of it."""
    with session_context.working_in(conversation_id), agents.pinned(conversation_id):
        yield


_GONE = {"error": "that terminal is not open any more"}


@api.get("/terminals")
@api.doc(
    summary="Terminals and background commands",
    description="What is open in one conversation, or everywhere when none is named.",
)
def list_terminals():
    conversation_id = str(request.args.get("conversation") or "")
    shells = terminals.of(conversation_id) if conversation_id else terminals.everything()
    running = processes.mine(conversation_id)
    everything = [one.public() for one in (*shells, *running)]
    return jsonify({"terminals": sorted(everything, key=lambda one: one["startedAt"])})


@api.post("/terminals")
@api.doc(summary="Open a terminal", description="A shell of yours, in this conversation's folder.")
def open_terminal():
    body = _body()
    conversation_id = str(body.get("conversation") or "")
    try:
        with _in_its_folder(conversation_id):
            one = terminals.open(
                conversation_id, cols=_number(body.get("cols"), 100), rows=_number(body.get("rows"), 30)
            )
    except TerminalError as exc:
        return jsonify({"error": str(exc)}), 409
    return jsonify(one.public())


@api.post("/terminals/run")
@api.doc(
    summary="Run a block from a reply",
    description=(
        "Runs it in a terminal of yours that is at an empty prompt, or a new one. Answers `ask` "
        "instead, having run nothing, for a command that cannot be undone, until it is sent again "
        "with `confirmed`. A command with a `<blank>` in it is typed and left for you to finish."
    ),
)
def run_block():
    body = _body()
    conversation_id = str(body.get("conversation") or "")
    source = str(body.get("command") or "")
    command = runnable(source)
    if not command:
        return jsonify({"error": "there is nothing in that to run"}), 400
    unfilled = blanks(command)
    risk = permissions.second_look(command)
    if risk and not unfilled and not body.get("confirmed"):
        return jsonify({"ask": risk, "command": command})
    try:
        with _in_its_folder(conversation_id):
            one = terminals.run(
                conversation_id,
                source,
                send=not unfilled,
                cols=_number(body.get("cols"), 100),
                rows=_number(body.get("rows"), 30),
            )
    except TerminalError as exc:
        return jsonify({"error": str(exc)}), 409
    return jsonify({"terminal": one.public(), "typed": bool(unfilled)})


@api.get("/terminals/<session_id>/output")
@api.doc(
    summary="What it printed",
    description=(
        "Bytes, base64, from position `from`. With `wait` the answer is held until there is "
        "something past that position, it ends, or twenty seconds pass. `cols` and `rows` are the "
        "size it was printed for, 0 for a log, and `more` says there is some straight behind it."
    ),
)
def terminal_output(session_id: str):
    one = _find(session_id)
    if one is None:
        return jsonify(_GONE), 404
    position = max(0, _number(request.args.get("from"), 0))
    # Whether it had ended is asked before reading, so "ended" is never said ahead of its last words.
    ended = not _alive(one)
    start, data, cols, rows, more = _stretch(one, position)
    if not data and not ended and request.args.get("wait"):
        _wait_for_news(one, position)
        ended = not _alive(one)
        start, data, cols, rows, more = _stretch(one, position)
    return jsonify(
        {
            "from": start,
            "to": start + len(data),
            "data": base64.b64encode(data).decode(),
            "more": more,
            "ended": ended and not more,
            "exitCode": one.public()["exitCode"],
            "cols": cols,
            "rows": rows,
        }
    )


def _stretch(one: Terminal | Background, position: int) -> tuple[int, bytes, int, int, bool]:
    if isinstance(one, Terminal):
        return one.stretch(position)
    start, data = one.since(position, MAX_READ)
    return start, data, 0, 0, len(data) == MAX_READ


def _alive(one: Terminal | Background) -> bool:
    return one.open if isinstance(one, Terminal) else one.running


def _wait_for_news(one: Terminal | Background, position: int) -> None:
    if isinstance(one, Terminal):
        one.wait_past(position, _HOLD)
        return
    # A process writes its log itself, so nothing here is told when it grows.
    deadline = time.monotonic() + _HOLD
    while time.monotonic() < deadline and one.running and not one.since(position, 1)[1]:
        time.sleep(0.2)


@api.post("/terminals/<session_id>/input")
@api.doc(summary="Type into it", description="The keys as the terminal sends them.")
def type_into(session_id: str):
    one = terminals.get(session_id)
    if one is None:
        return jsonify(_GONE), 404
    data = str(_body().get("data") or "")
    if len(data) > _MAX_TYPED:
        return jsonify({"error": "that is too much to paste into a terminal"}), 413
    try:
        terminals.typed(one, data)
    except TerminalError as exc:
        return jsonify({"error": str(exc)}), 409
    return jsonify({"ok": True})


@api.post("/terminals/<session_id>/size")
@api.doc(summary="Say how big it is drawn")
def size_terminal(session_id: str):
    one = terminals.get(session_id)
    if one is None:
        return jsonify(_GONE), 404
    body = _body()
    terminals.resize(one, _number(body.get("cols"), one.cols), _number(body.get("rows"), one.rows))
    return jsonify({"ok": True})


@api.delete("/terminals/<session_id>")
@api.doc(
    summary="Stop it, or take it off the list",
    description=(
        "Closes a terminal and what is running in it. A background command of his is stopped and "
        "stays listed, so he reads that you stopped it; a finished one is taken off the list."
    ),
)
def end_terminal(session_id: str):
    one = _find(session_id)
    if one is None:
        return jsonify({"ok": True})
    if isinstance(one, Terminal):
        terminals.close(one)
    elif one.running:
        processes.stopped_by_the_person(one)
    else:
        processes.dismiss(one)
    return jsonify({"ok": True})

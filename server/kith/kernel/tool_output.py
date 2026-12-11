"""What a tool is printing while it runs, for whoever is watching the turn.

A command's output used to arrive all at once, with its result: a build that ran for two minutes
was a spinning row and nothing else for two minutes, and the only way to know whether it was
compiling or hung was to wait. The shell already writes everything a command prints to a log
file as it prints it — that file is what lets a slow command be handed to the background instead
of killed — so the output existed the whole time. Nothing carried it.

A sink, in a context variable, for the same reason `session_context` is one: the tool that has
the output (`infra/workspace/shell`) sits below the loop that knows which call is running and
which turn to send it to (`services/agent_loop`), and the call between them is `run_command`,
whose signature tests replace. The loop opens `streaming(...)` around one call; anything under it
can `emit`; with no sink open — a script, a test, a pooled call — `emit` does nothing.

Live only, like the `writing` event: the result carries the whole output, so nothing here is
recorded.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

Sink = Callable[[str], None]

_sink: ContextVar[Sink | None] = ContextVar("kith_tool_output", default=None)


@contextmanager
def streaming(sink: Sink | None) -> Iterator[None]:
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def active() -> bool:
    """Whether anyone is listening — so a caller can skip reading what nobody would see."""
    return _sink.get() is not None


def emit(text: str) -> None:
    """Hand what was printed to whoever is watching. Never raises: a view must not stop the work."""
    sink = _sink.get()
    if sink is None or not text:
        return
    try:
        sink(text)
    except Exception:
        pass

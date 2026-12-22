"""What the loop needs from the tool layer, and nothing else.

Two callables. `kith/tools/` is an adapter — it parses arguments, delegates, and serialises,
for the model rather than for HTTP — and nothing may import an adapter, which is why
`services/agent_loop.py` doing `from kith import tools` was the last arrow pointing the wrong
way in the tree.

The loop does not need the registry. It needs to know what to offer this round and how to run
one thing, and both are answers somebody else can supply. So the caller supplies them:
`tools.host(agent_db_path)` binds the path and the language-server question once, and
`api/routes/chat.py` — an adapter, allowed to import another — hands the result down.

**Deliberately not a Protocol, a registry or a plugin point.** It is a pair of functions in a
frozen box, because that is all the loop reads. The thing it makes possible is worth naming
though: a nested turn with a *narrower* host is how a subagent gets a smaller toolset without
the loop knowing what a subagent is.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


def itself(name: str, arguments: dict | None = None) -> str:
    """The default `dispatched`: a name is its own tool. What a caller with no tool layer —
    a test, a script — gets, and what the behaviour was before the merges."""
    return name


@dataclass(frozen=True)
class ToolHost:
    """The two questions a turn asks of the tool layer."""

    #: What to declare this round. `only` narrows to a caller's set, and `mcp` is the turn's frozen server snapshot, passed
    #: rather than fetched so the tools block stays byte-identical across the turn and the
    #: prompt cache survives. See `services/mcp/manager.snapshot`.
    schemas: Callable[..., list[dict[str, Any]]]

    #: Run one call. `allow` is the set permitted in this part of the turn, and it is enforced
    #: where execution happens rather than where declarations are built — a model that names a
    #: tool it was not offered still gets refused.
    run: Callable[..., dict[str, Any]]

    #: The name of the tool a given name will actually dispatch to.
    #:
    #: Since the merges those are not always the same: a model that says `fetch_url` gets
    #: `browse_page`. Every policy the loop keys on a tool name — what may run in parallel,
    #: what is a poll rather than a stall — has to ask about the tool that runs, or one retired
    #: name de-batches every call around it. Here rather than looked up in the loop, because
    #: `kith.tools` is an adapter and `services` may not import upward.
    dispatched: Callable[..., str] = itself

    #: Which of the declared names came from an MCP server, and which he built himself.
    #:
    #: Provenance, for the ledger: once every schema is in one tools block, three costs that
    #: are worth telling apart look identical. It rides here because this is the object that
    #: knows — the alternative was the turn re-deriving both from a snapshot it also had to
    #: hold, which meant two places that could disagree about which tools exist.
    mcp_names: frozenset[str] = frozenset()
    #: The `plugin__…` names in this turn's snapshot. Its own set rather than folded into
    #: `mcp_names`, because the two answer different questions: the ledger prices them as
    #: separate lines, and a person deciding what to switch off cannot act on one number
    #: covering both.
    plugin_names: frozenset[str] = frozenset()


def many(args: dict, plural: str, singular: str) -> list[str]:
    """The values of a list-shaped argument, however they actually arrived.

    Three spellings are accepted and the reason is not politeness, it is that all three occur:

    * ``{"paths": ["a", "b"]}`` — the declared shape, what the schema asks for.
    * ``{"paths": "a"}`` — a model sending a bare string into an array parameter, which they do.
    * ``{"path": "a"}`` — the singular these tools used to take. Old tool calls are replayed
      out of the transcript on every resumed turn (`conversations.full_messages`), so the
      previous spelling has to keep working forever or reopening a week-old conversation fails
      on arguments that were valid when they were made.

    **Why plural at all.** Measured across 11,291 rounds of real work: 78-96% of every round
    that called a tool called exactly *one*, on every model tried. `persona/35-how-you-spend-a-
    round.md` was written to fix that on 2026-08-13 and did not move it — 77% single-call
    before it shipped, 88% after. Asking did not work, so the shape changed instead: batching
    is not a discipline you have to remember when the parameter is already a list.
    """
    found = args.get(plural)
    if found is None:
        found = args.get(singular)
    if found is None:
        return []
    if isinstance(found, str):
        return [found] if found.strip() else []
    if isinstance(found, list):
        return [str(one) for one in found if str(one).strip()]
    return [str(found)]


#: `app.py:120-220`, `app.py:120-`, `app.py:120` — a file, and the lines of it wanted.
_WITH_LINES = re.compile(r"(?P<file>.*[^:\s]):(?P<first>\d+)(?:[-–](?P<last>\d*))?", re.S)


def file_and_lines(path: str) -> tuple[str, int | None, int | None]:
    """A `read_file` path as ``(file, offset, limit)``: ``("app.py", 120, 101)`` for
    ``app.py:120-220``. Both are None when the path names no lines.

    In the path because that is the only place a batch has one of per file, and written the way
    `search` prints where a match is, so a place it found can be asked for as it stands. Every reader
    of a `read_file` call asks this one function what file a path names: the tool, the list of files
    touched (`services/touched`) and the check for lines already read (`services/turn/coverage`).
    """
    found = _WITH_LINES.fullmatch(path)
    if not found:
        return path, None, None
    first = max(1, int(found["first"]))
    if not found["last"]:
        return found["file"], first, None
    last = max(1, int(found["last"]))
    first, last = min(first, last), max(first, last)
    return found["file"], first, last - first + 1


def call_failed(envelope: object) -> bool:
    """Did this tool call fail? Reads `run_tool`'s answer, at both levels.

    **Two levels, and the second is the one that hides things.** `run_tool` wraps a handler's
    return as ``{"ok": True, "result": …}``, and several handlers report their own failures
    inside that rather than raising — `edit_files` answers a malformed call with
    ``{"error": "pass `edits` as a list…"}`` and `ok` stays true. Counting only the envelope
    would miss exactly the class of failure this exists to catch.

    Why it exists at all: `turn_log` recorded which tools ran and never whether they worked, so
    a tool failing every call looked identical to one that never failed. Measured by hand across
    120 transcripts, `edit_files` was failing 29% of the time — 682 of 2,392 calls — and had
    been for weeks, because answering "which of my tools are broken" meant parsing every
    transcript on disk.

    Deliberately narrow: only an ``error`` key or an explicit ``ok: False``. `run_tests` reports
    failing tests under ``errors``, and a suite with failures in it is the tool *working*.
    """
    if not isinstance(envelope, dict):
        return False
    if envelope.get("ok") is False:
        return True
    inner = envelope.get("result")
    if not isinstance(inner, dict):
        return False
    return inner.get("ok") is False or "error" in inner

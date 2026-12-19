"""What changed, in the vocabulary the write paths use.

This module used to be a second fan-out mechanism of its own — its own subscriber set, its own
queues, its own drop policy — sitting beside the activity feed's, which was the same code with a
different payload. `kernel/events` is that mechanism now, once, with the identity both were
missing. What is left here is the part that was actually about the domain: the list of things that
can change, and a one-line way for a repository to say one of them did.

**An event says what changed, never what it changed to.** Carrying the new value would mean a
payload that satisfies every consumer of every shape, versioned forever — and the fetch that
follows already exists and is already right. So: `{"kind": "task"}`, and whoever cares asks.

**And it says the kind, not the row.** Which is a deliberate stop, because the obvious next step is
wrong: `notifies` could read an id off the value a write returns, but `set_checklist_item` returns
the *checklist item*, so a "task" event would carry an id belonging to something else and the client
would refetch the wrong task with total confidence. A kind is coarse and always true. An id that is
sometimes the wrong entity is worse than no id, and the interface refetches a list either way.
"""

from __future__ import annotations

from kith.kernel import events

#: What can change. Kept as a tuple rather than free strings so a typo in a publisher is a test
#: failure rather than a widget that silently never updates — see
#: `test_every_kind_has_a_publisher_and_every_publisher_a_kind`, which asserts both directions,
#: because both fail quietly: a misspelled kind updates nothing, and a declared kind nobody
#: publishes is a subscription that can never fire.
#:
#: `steer` is the fourth: what is queued for a running turn is on screen now, greyed at the end
#: of the thread, so the queue filling, emptying or being taken back is a change to something
#: being displayed.
#:
#: `schedule` is the third of these, and the same story: the Work panel now says what is standing
#: and when it next fires, and a countdown nobody refreshes reads "due" forever the moment the
#: schedule rolls over. A standing job changing when it will next happen is a change.
#:
#: `question` and `permission` were the two that were missing, and their absence had a cost you
#: could see: with nothing to listen for, the card that asks you something polled every 1.2
#: seconds and the one asking to be allowed something polled every 2.5, forever, on the chance
#: that one had appeared. A kind each, published where the state actually moves, and both timers
#: could go — which is the difference between a push channel and a push channel the interface
#: still does not trust.
KINDS = (
    "turn",
    # A conversation's task list changed — see `services/task_list`. It meant a board task until
    # the board went on 2026-12-06; the conversation is now always the one whose list it is.
    "task",
    "project",
    "message",
    "process",
    "workspace",
    "question",
    "permission",
    "schedule",
    "steer",
    # Install, enable, disable, upgrade, uninstall. Deliberately coarse and deliberately rare:
    # it invalidates plugins, MCP servers and skills together, because a plugin can change all
    # three at once. State writes and command dispatch will get their own narrower kinds rather
    # than riding this one — publishing `plugin` on every state write would refetch the skills
    # list, which walks the folder tree, at a surface's write cadence. Those two are added with
    # their publishers and not before: the two-way coverage test fails on a kind nothing
    # publishes, which is the right way round, because a widget subscribed to a kind nobody
    # sends looks merely quiet rather than broken.
    "plugin",
    "plugin_state",
    "plugin_call",
    # Something he asked you to look at — see `services/showing`.
    "showing",
    # An agent tree moved: an agent started, reported, asked, stopped or closed, or mail was
    # delivered — see `services/agents`. The conversation is the session it happened in.
    "agents",
    # A canvas's files or index changed on disk, by whoever wrote them — see
    # `services/canvas_watch`. Says nothing of which canvas: the window is showing one or two and
    # compares versions itself, which is cheaper than a payload that has to name a file.
    "canvas",
)


def publish(kind: str, conversation: str = "") -> None:
    """Say that something changed.

    Module-level so a write path is one import and one call, and swallowing everything because
    every caller is in the middle of something that matters more than this. A save must never fail
    because nobody was listening to the note about it.
    """
    # `conversation` is always present, empty when the change is about the machine rather than
    # about one chat. A key that comes and goes is a key every reader has to guard.
    events.publish("changed", {"kind": kind, "conversation": conversation})

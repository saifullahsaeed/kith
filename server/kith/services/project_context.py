"""The part of the prompt that is about *this project*, and nothing else.

Everything else in the present-state block is about **him** — the clock, his memories, his
channel with his person, what he last did. This is the one region about the work in hand, and
until it existed there was no such region: a conversation was shown every active project, every
active task across all of them, and — if more than one project was open — no project memory at
all, because the fallback that found it gave up whenever the answer was ambiguous.

The effect was exactly what you would predict. A new chat opened *inside* a project was told
"here are three projects and ten tasks, none of them labelled" and told nothing whatsoever about
the project it was in, so it went and read the other ones. It was not wandering. It was
answering the only question the context actually asked.

So the fix is a region, not a nudge:

* **Scoped.** Memory, standing rules and references for one project, named at the top.
* **Sole owner of the subject.** When this block is present the other projects are only named.
  Two blocks describing the same thing differently is worse than either alone.

It also carried the project's board — done, in flight, waiting — until the board went on
2026-12-06. A project is a workspace now; the work in hand is the conversation's own task list,
which the present state carries separately (`services/task_list.py`).

**Cost.** It sits in the region rewritten every turn, after the cached prefix, so adding to it
never invalidates the persona — but it is paid on every round, so every list here is capped and
every cap is a constant at the top of the file rather than a number buried in a loop.
"""

from __future__ import annotations

from pathlib import Path

from kith.infra import workspace as sandbox
from kith.infra.db import repositories as repo
from kith.services import project_memory

#: How much of a project's own description reaches the prompt.
DESCRIPTION_CHARS = 600


def resolve(agent_db: Path, conversation_id: str = "") -> dict | None:
    """Which project this conversation is in, or None.

    The single answer to that question. It was inlined in `turn/prompt`, which meant the prompt's
    project region and everything else that wanted to scope itself to a project were free to
    disagree — and the two blocks describing the same board is precisely the bug this module
    exists to fix, so they must not resolve it separately.

    Asked of the session first, and of the board only as a fallback. `project_binding.adopt` is
    what writes the binding, and it refuses to move one once set, so the session's answer is the
    deliberate one and always wins.

    The fallback is "the only active project with a folder", and it is narrower than it looks: it
    fires exactly when there is no ambiguity to resolve. With two projects open it declines, and
    declining is correct — guessing which one somebody meant is how a conversation about one
    codebase ends up writing memory into another. What makes it *safe* now, and did not before,
    is that the first turn of a new chat carries its project in the request (see the
    `projectId` field on `/chat`), so a chat started inside a project is bound before this is
    ever asked.
    """
    try:
        if conversation_id:
            bound = repo.conversations.project_of(agent_db, conversation_id)
            if bound:
                found = repo.projects.get_project(agent_db, int(bound))
                if found:
                    return found
        active = [
            row
            for row in repo.projects.list_projects(agent_db)
            if row.get("status") == "active" and row.get("directory")
        ]
        return active[0] if len(active) == 1 else None
    except Exception:
        # A lookup that fails must not take down the turn. No project is a state the whole block
        # already handles — it is what an unbound conversation looks like.
        return None


def block(agent_db: Path, project: dict | None) -> str:
    """The whole project region, or "" when this conversation is not in a project.

    Empty rather than apologetic. A conversation with no project is an ordinary thing — a
    question, an errand, a decision about what to build next — and a paragraph explaining that
    it has no project would be paid for on every turn of every such conversation to say nothing.
    `memory_context` keeps its full listing in exactly that case, which is the right context for
    a chat that has not chosen yet.

    Every section at full length. The prompt does not use this — it takes `sections` and lets
    each one compete for the present-state budget on its own — but a caller that wants to show
    the region whole, like the context screen, wants exactly this.
    """
    return "\n\n".join(text for _, text in sections(agent_db, project)).strip()


def sections(agent_db: Path, project: dict | None) -> list[tuple[str, str]]:
    """The project region as ``(key, text)`` pairs, in reading order, empty ones left out.

    **Sections, not one block, and that is the whole of a fix.** The region used to reach the
    prompt as a single block that could not be trimmed, bidding for a 4,800-character budget
    that holds everything about the present. `memory.md` is deliberately uncapped, so the moment
    a project had learned anything the block outgrew the budget and was dropped *entire*.
    Measured on 2026-09-27: six of nine active projects — Vigil at 117,700 characters, Sadeef
    One at 76,335 — lost their board, their git standing and their memory together, and the only
    three that kept theirs were the ones whose `memory.md` was still the empty scaffold. The
    feature worked until it had something to say.

    Split, the cheap and decisive parts — which project, where its folder stands, what is in
    flight — can no longer be evicted by the one part that grows without bound. `memory.md` bids
    last and takes what is left; its heading says how long the file really is, so a section that
    stops early reads as the start of a file rather than the whole of one.
    """
    if not project or not project.get("id"):
        return []
    project_id = int(project["id"])
    name = str(project.get("name") or f"project #{project_id}")
    directory = str(project.get("directory") or "").strip()

    found = [("project", _head(project_id, name, project, directory))]
    if directory:
        # `project_memory.block` is the only one of these three that speaks when the folder is
        # missing, and it should be: it names the path and the fix. The other two stay quiet in
        # that case, because one broken link is one problem however many files it hid.
        #
        # No project name passed to it. The heading at the top of this region already says which
        # project this is, and "## What you already know about this project for Sadeef Capital
        # Portal Security Testing — Capital Call" is that same fact again at four times the
        # length.
        # The project's standing rules, separately from the rest of its memory, which bids last.
        # See `project_memory.standing` for what it cost them to be the leftovers.
        found.append(("project_standing", project_memory.standing(directory)))
        found.append(("project_memory", project_memory.block(directory)))
        found.append(("project_references", project_memory.references_block(directory)))
    return [(key, text.strip()) for key, text in found if text and text.strip()]


def _head(project_id: int, name: str, project: dict, directory: str) -> str:
    """Which project this is, where it lives, and how its folder sits against the remote."""
    lines = [f"# The project you are in — #{project_id} {name}"]
    description = str(project.get("description") or "").strip()
    if description:
        # Capped because nothing caps it at the other end. A description is prose he wrote once
        # and is paid for on every turn of the project's life; the tail of a long one is never
        # the part that says what the project is.
        lines.append(
            description if len(description) <= DESCRIPTION_CHARS else description[:DESCRIPTION_CHARS] + "…"
        )
    if not directory:
        lines.append(
            "It has no folder linked, so nothing you write has a home that travels with it and "
            "there is no `.kith/` to read. If this project has code somewhere, point the project at "
            "it with `project` update and a `directory` before you start."
        )
        return "\n".join(lines)

    lines.append(f"Folder: `{directory}` — relative paths land here.")
    # Local only, and it says so when it cannot be sure. See `workspace.standing`: the count is
    # of what the last fetch brought down, which is why the age of that fetch is part of the
    # same sentence rather than a detail somewhere else.
    try:
        said = sandbox.standing(directory)
    except Exception:
        said = ""
    if said:
        lines.append(said)
    return "\n".join(lines)


def named(agent_db: Path) -> str:
    """Every active project, named, for a conversation that is in none of them.

    The counterpart to `others`, and it exists because the assumption underneath the old
    unbound path turned out to be false. `memory_context.projects_block` and `work_block`
    handed an unbound chat every active project with its next step and every active task
    across all of them, on the reasoning that a chat which has not chosen a project wants the
    menu. Measured: 104 of 141 conversations on a real machine were unbound, and they are not
    pre-choice — they are questions, errands and one-off decisions that will never choose. The
    menu was being served to the overwhelming majority of conversations that had no use for it.

    So an unbound chat gets what a bound one gets about its siblings: names and a tool. He can
    still recognise that something belongs to a project, and going to look is one call.
    """
    try:
        rows = [row for row in repo.projects.list_projects(agent_db) if row.get("status") == "active"]
    except Exception:
        return ""
    if not rows:
        return ""
    shown = ", ".join(f"#{row['id']} {row['name']}" for row in rows[:6])
    rest = f", +{len(rows) - 6} more" if len(rows) > 6 else ""
    # No tool named. The line used to end "`list_projects` or `list_tasks` to look", and read as
    # an instruction: measured on 2026-09-27, unbound chats opened with one of those calls 16% of
    # the time, more than any other kind of chat — a "hey" answered with a board nobody asked
    # about. Recognising that something belongs to a project is what the names are for, and that
    # needs no call at all.
    return (
        f"[Your projects] {shown}{rest}. This conversation is not in any of them. Answer what is "
        "asked here; if it turns out to belong to one of them, say so and suggest opening a chat "
        "inside it."
    )


def others(agent_db: Path, project_id: int) -> str:
    """The one line naming the *other* active projects, or "".

    All that is left of the old `projects_block` once a conversation is in a project, and the
    shrinking is the point. That block listed every active project with its next step and, when
    a project looked finished, invited him to go and close it — every turn, in
    every conversation, whichever project it was actually about. An invitation to work on
    something else, repeated on every round, is not neutral context.

    They are still *named*, though, rather than hidden. He should be able to notice that a thing
    he is being asked about belongs to a different project — `project_binding.foreign_project`
    refuses the write and tells him to start a new conversation, and that refusal reads as
    arbitrary if he did not know the other project existed. Names and a tool, nothing more.
    """
    try:
        rows = [
            row
            for row in repo.projects.list_projects(agent_db)
            if row.get("status") == "active" and int(row["id"]) != int(project_id)
        ]
    except Exception:
        return ""
    if not rows:
        return ""
    named = ", ".join(f"#{row['id']} {row['name']}" for row in rows[:6])
    rest = f", +{len(rows) - 6} more" if len(rows) > 6 else ""
    return (
        f"[Your other projects] {named}{rest}. Not this conversation's work — a new conversation "
        "if you need to *change* one."
    )

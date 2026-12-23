"""What's 'present' in Kith's mind each turn.

Two layers reach the prompt on their own: what he keeps at the **front of his
mind** (memories he marked ``core`` — always there) and the **back of his mind**
(his most recent memories, which surface without effort). Everything else he
keeps but has to reach for, with the ``recall`` tool.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from kith.domain import present
from kith.infra.db import repositories as repo
from kith.infra.db.vectors import cosine
from kith.infra.workspace import paths
from kith.kernel import clock, session_context
from kith.services import embeddings, remembering
from kith.services.local_time import clock_line

#: How close by meaning a recall memory has to be to what is being discussed before it rides
#: along a turn unasked. Calibrated on the live database (58 memories) with nomic-embed-text:
#: the worst of ten greetings ("hey", "thanks", "yo", "good morning", …) peaked at 0.501 cosine
#: against the whole shelf, while a real question's on-subject memories sat at 0.55-0.86. A bar
#: of 0.55 therefore clears every greeting by a margin and still admits a handful of on-topic
#: memories per question (measured: 6 for a design question, 3 for a git one, 2 for the missile
#: sim). It is higher than the lexical bar (:data:`present.RELEVANT_ENOUGH` = 0.34) because
#: nomic's cosines have a high floor — unrelated pairs already score ~0.3-0.5 — so the two
#: numbers are not comparable and must not be reconciled. Not a knob: `recall` reaches anything
#: below it in one call.
EMBED_RELEVANT = 0.55

#: How short a memory can be and still be called a copy of another by its words alone. The same
#: floor `remembering._existing_twin` uses, for the same reason: below it, two different facts can
#: normalise to the same few words.
_LITERAL_FLOOR = 40


def context_block(
    path: Path,
    core_limit: int = 30,
    recent_limit: int = 8,
    project_id: int | None = None,
    about: str = "",
) -> str:
    """What he is holding in mind, scoped to the conversation and to its subject.

    `project_id` is the project the conversation is in, or None. Global memories surface either
    way; a project's own memories join them only in that project's chats; another project's are
    left for `recall`. See `repositories.memories._scope`.

    **`about` is the second scope, and it is the one that was missing.** Project scoping cannot
    help a chat that is in no project — which is most of them — and it cannot help a global
    memory at all, since a global memory is in scope everywhere by definition. So the eight
    most-recent non-core memories arrived on every turn regardless of subject, and with
    `MEMORY_LEVELS = ("core", "recall")` "non-core" is exactly "recall": the level whose own
    tool description promises it is "retrieved when you reach for it". A conversation about
    nothing opened carrying a missile simulator's physics notes.

    Now core arrives whatever the subject — that is what the level means, once :func:`_pinned` has
    taken out another project's pins and the extra copies of one fact — and a recall memory has to
    have something to do with what is being discussed. `recall` still reaches every one of them,
    which is the whole point of the split: what arrives free is small and on-topic, and the rest
    is one call away rather than a tax on every round.

    An empty `about` therefore yields core only. That is correct rather than a degradation: the
    first turn of a brand-new chat is precisely the conversation this exists to keep clean.

    **Which recall memory earns a slot is now decided by meaning, not shared words.** All memories
    are already embedded (`services/embeddings`), nomic-embed-text runs locally, and `about` is a
    few lines, so one embed call per turn — under a strict timeout, with the old lexical overlap
    kept as the fallback — buys relevance that does not flicker with phrasing. "login" now reaches
    a memory about "authentication"; it did not when the test was word overlap. See
    :func:`_relevant_recall`.

    **Core is chosen, not just fetched**, by :func:`_pinned`: a global pin that names another
    project stays with that project, and a fact saved many times rides once. Both were measured
    on 2026-12-04 — see that function.
    """
    # A pool, then the choice, then the cap — in that order. Capping first is what let copies of
    # one checkpoint take every slot ahead of the pins worth having.
    pool = repo.memories.core_with_vectors(path, max(core_limit * 4, 120), project_id)
    core = _pinned(path, pool, project_id)[:core_limit]
    # Fetched by recency and then *scored* by subject, rather than fetched by subject. Recency is
    # the cheap SQL bound that keeps this from scoring the whole table on every turn; the scoring
    # below is what decides. Widened past `recent_limit` so the choice is made over a real
    # candidate pool — taking the most recent eight and then scoring them would let one busy
    # afternoon in another project push every relevant memory out of contention. Carries each
    # candidate's vector, which is what the semantic scoring needs and `recent_memories` withholds.
    candidates = repo.memories.recent_recall_with_vectors(path, max(recent_limit * 4, 32), project_id)
    earned = _relevant_recall(candidates, about)[:recent_limit]

    if not core and not earned:
        return ""

    lines: list[str] = []
    if core:
        lines.append("At the front of your mind (always with you):")
        lines += [f"- {m['content']}" for m in core]
    if earned:
        if lines:
            lines.append("")
        lines.append("Related to what you're doing right now:")
        lines += [f"- {m['content']}" for m in earned]
    return "\n".join(lines)


def _pinned(path: Path, pool: Sequence[tuple[dict, Sequence[float]]], project_id: int | None) -> list[dict]:
    """The core memories that belong at the front of *this* conversation's mind, in pin order.

    ``pool`` is the scoped core set with vectors, most important first and then newest. Measured
    in the engine-simulator conversation on 2026-12-04: twenty-five global core rows, twenty-three
    of them the same Sadeef AI checkpoint from 2026-08-10 re-saved in different words, ahead of
    the two pins worth having — and the block opened on two of those copies in a chat about an
    engine. Two rules, and neither touches a row:

    1. **A global pin that names another project is that project's.** These rows are global only
       because they predate content scoping; `remember` today files a note under the project it
       names (:func:`remembering.scope_for`, rule 2). The same lexical, exact test is applied
       here, so an old row reads the way a new one would be filed: kept when it names this
       conversation's project or none, left for `recall` when it names only others — and, in a
       chat that is in no project, left out whenever it names one, which is the line `_scope`
       draws for filed memories. Not the embedding guess (rule 3): that costs a call per row per
       turn and can flap, and this block must read the same on every turn nothing changed.
    2. **One fact rides once.** A pin is a copy of one already kept when their stored vectors sit
       at :data:`remembering._SAME` or closer — the bar `remember` refuses a second copy at — or,
       where either has no vector, when their words match once dates and spacing are taken out.
       The first in pin order survives, so it is the most important and then the newest.

    A global fact is judged for its project once, by its first copy, and its other copies follow
    it out. Not only tidier: the name test is a regex per project per row, and running it on all
    twenty-three copies cost ~40 ms a turn on the live shelf for an answer the first one settles.
    """
    try:
        projects = repo.projects.list_projects(path)
    except Exception:
        projects = []
    kept: list[tuple[Sequence[float], str]] = []
    elsewhere: list[tuple[Sequence[float], str]] = []
    chosen: list[dict] = []
    for memory, vector in pool:
        content = str(memory.get("content") or "")
        words = remembering._normalise(content)
        if any(_same_fact(vector, words, *other) for other in kept):
            continue
        # Only a global row can be another project's by what it says; one filed under this
        # project is this project's, however much it resembles a fact that went elsewhere.
        if memory.get("project_id") is None:
            if any(_same_fact(vector, words, *other) for other in elsewhere):
                continue
            if _names_only_elsewhere(content, projects, project_id):
                elsewhere.append((vector, words))
                continue
        kept.append((vector, words))
        chosen.append(memory)
    return chosen


def _names_only_elsewhere(content: str, projects: list[dict], project_id: int | None) -> bool:
    """Whether a global memory names some project and not this conversation's one."""
    pointed = remembering._projects_pointed_at(content, projects)
    return bool(pointed) and project_id not in pointed


def _same_fact(a: Sequence[float], a_words: str, b: Sequence[float], b_words: str) -> bool:
    if a and b and cosine(a, b) >= remembering._SAME:
        return True
    return len(a_words) >= _LITERAL_FLOOR and a_words == b_words


def _relevant_recall(candidates: Sequence[tuple[dict, object]], about: str) -> list[dict]:
    """The recall memories with enough to do with ``about`` to ride along, best first.

    ``candidates`` are ``(memory, vector)`` pairs, all recall (core is fetched and added
    separately). Embedding-first: ``about`` is embedded once, under the strict timeout in
    :func:`embeddings.embed_for_injection` because this is the prompt path, and each candidate is
    scored by cosine against its stored vector, kept above :data:`EMBED_RELEVANT`.

    When no candidate is embedded, or the embed times out or Ollama is gone, the whole decision
    falls back to :func:`present.eligible_memories` — the lexical overlap that was the rule before
    this. Reusing it rather than re-deriving it is why that function is still the one definition of
    "related by words", and the fallback is why recall never silently stops working on a machine
    without embeddings, the same reason :func:`remembering._existing_twin` gives. A single
    un-embedded straggler during a backfill is scored lexically in place, ordered against the
    cosine-scored rest by how far each clears *its own* bar — so 0.55 and 0.34 are never pretended
    to be the same scale.
    """
    about = (about or "").strip()
    has_vectors = any(vector for _, vector in candidates)
    about_vec = embeddings.embed_for_injection(about) if (about and has_vectors) else None

    if about_vec is None:
        # No usable embedding for this turn — defer wholesale to the lexical selector.
        return present.eligible_memories([memory for memory, _ in candidates], about)

    scored: list[tuple[float, dict]] = []
    for memory, vector in candidates:
        if vector:
            score, bar = cosine(about_vec, vector), EMBED_RELEVANT
        else:
            score, bar = present.relevance(about, str(memory.get("content") or "")), present.RELEVANT_ENOUGH
        if score >= bar:
            scored.append((score - bar, memory))
    scored.sort(key=lambda row: -row[0])
    return [memory for _, memory in scored]


def presence_block(path: Path) -> str:
    """The '[Right now]' block injected each turn: the time, how long since he
    last acted, and any reminders waiting or newly due.

    Moved here from `domain/clock.py`, where it was the sole reason that module imported
    `kith.infra.db.repositories` at module scope — the one `domain -> infra` edge in the tree.
    It is not a time primitive. It is a system-prompt fragment that happens to open with the
    time, and it is assembled at the one call site that builds the prompt, which is what
    this module is for.
    """
    lines = ["[Right now]", clock_line()]

    # Where the message was typed, when it was typed in a terminal rather than the window.
    # Here rather than in the message itself because it has the same lifetime as the clock: it
    # is true of this turn and no other, and somebody who runs `kith send` from a different
    # folder next time must not have the old one still in the transcript as something they
    # said. See `session_context.arriving_from` for why it grants nothing.
    typed_in = session_context.sent_from_directory()
    if typed_in:
        line = f"This message was sent from a terminal, in {typed_in}."
        # Where it was typed is not where his commands run, and he took it to be. On 2026-10-28 a
        # `kith send` from a scratch repo got `git status -- README.md` run in `~/Kith`, read the
        # empty answer as "not under git", and made a backup copy before fixing a one-word typo.
        here = paths.base_dir()
        if os.path.realpath(typed_in) != os.path.realpath(here):
            line += f" Your commands still start in `{here}`, so give paths in that folder in full."
        lines.append(line)

    # Said rather than typed, in a voice call, where the window reads the start of the reply out.
    # See `session_context.spoken`.
    if session_context.said_aloud():
        lines.append(
            "He said this aloud, in a voice call: it was heard and put into words by a speech model, "
            "which can mishear or reword him, and the start of your reply is read out to him. If it "
            "asks for something destructive, or out of keeping with what he was doing, check with "
            "him before doing it. Open with what he needs to hear, in two or three plain "
            "spoken sentences with no markdown, code, paths or lists in them. Anything longer goes "
            "after that opening: it stays on screen and is not read out."
        )

    last = repo.activity.last_activity_at(path)
    since = clock.humanize_since(last)
    if since:
        lines.append(f"You last acted {since}.")

    pending = repo.reminders.list_reminders(path, status="pending")
    now = clock.now_iso()
    due = [r for r in pending if r["fire_at"] <= now]
    waiting = [r for r in pending if r["fire_at"] > now]
    if due:
        lines.append("Reminders that have come due — deal with them:")
        lines += [f"- (#{r['id']}) {r['note']}" for r in due]
    if waiting:
        nxt = waiting[0]
        extra = f" (+{len(waiting) - 1} more)" if len(waiting) > 1 else ""
        lines.append(f"Next reminder {clock.humanize_until(nxt['fire_at'])}: {nxt['note']}{extra}.")
    return "\n".join(lines)

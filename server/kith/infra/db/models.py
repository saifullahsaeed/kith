"""SQLAlchemy models for Kith's brain.

These mirror the schema that ``migrations.py`` builds — they do **not** define it.
The migration list stays the single source of truth for DDL, so there is exactly
one thing to read to know what the database looks like, and no chance of models
and migrations drifting apart. ``create_all`` is never called against a live
database; models exist to query and write, not to build.

Types follow SQLite's actual storage, quirks included: timestamps are ISO-8601
``TEXT`` (not ``DateTime``) because that is what is already stored and what the
API returns; booleans are ``INTEGER`` 0/1; ``tags`` is a JSON string; embeddings
are packed float arrays in a ``BLOB``.
"""

from __future__ import annotations

from sqlalchemy import Float, Integer, LargeBinary, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Memory(Base):
    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    importance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False, default="recall")
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    #: Which project this belongs to, or NULL for a fact that holds whatever the work is.
    #: A project's memories surface in that project's chats; a global one surfaces everywhere;
    #: anything else is reachable by `recall` rather than injected. See `v42_memory_project`.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class JournalEntry(Base):
    __tablename__ = "journal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entry: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    #: Which project this belongs to, when it belongs to one.
    #:
    #: Nullable on purpose: work outside any project is a real thing, and a NOT NULL here would
    #: mean inventing a project to hold it. Recorded at write time from the session rather than
    #: inferred later by a join — see migration v47 for what inferring it cost.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="planning")
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(Text, nullable=False, default="normal")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: The conversation working this task, while it is being worked. Set when the status
    #: becomes `working`, cleared when it leaves — see `update_task`. Null for everything
    #: started before there was anywhere to record it, and for a reminder firing unattended.
    conversation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(Text, nullable=False, default="kith")
    #: Whose. `created_by` says him-or-you; this says which him and which you, and only the
    #: pair survives `.kith/` being shared. Blank for anything filed before it existed — see
    #: `v39_task_account` on why that is not backfilled.
    account: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: What "the same task" means once `.kith/` is shared. The id above is a local handle and
    #: differs between machines by construction — see `domain/keys`.
    key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: `tasks.milestone_id` is still a column in the database and deliberately not mapped here.
    #: Milestones are gone; the column and the `milestones`/`milestone_deps` tables stay with
    #: their rows so a checkout from before the change still opens the same database.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TaskComment(Base):
    __tablename__ = "task_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(Integer, nullable=False)
    author: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class ChecklistItem(Base):
    __tablename__ = "checklist_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class Deliverable(Base):
    __tablename__ = "deliverables"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Which project this belongs to, when it belongs to one.
    #:
    #: Nullable on purpose: work outside any project is a real thing, and a NOT NULL here would
    #: mean inventing a project to hold it. Recorded at write time from the session rather than
    #: inferred later by a join — see migration v47 for what inferring it cost.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="text")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    #: Where the work actually is. None for a project that is not code — research, a
    #: shortlist — which should not be handed a pretend folder.
    directory: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)


class Reminder(Base):
    __tablename__ = "reminders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fire_at: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    #: Which chat asked to be reminded, or None for one set outside any conversation. See
    #: `kith.services.scheduler.fire_due` — this is what lets firing report
    #: back to the actual chat rather than to whichever session happened to be open.
    conversation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Which project this belongs to, when it belongs to one. See migration v47 — nullable
    #: because work outside any project is a real thing.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    #: What sort of thing this is — note, asked, stuck, delivered, reachout, or user.
    #: Decides whether it is allowed to interrupt; see kith.infra.notify.
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="note")
    sender: Mapped[str] = mapped_column(Text, nullable=False, default="kith")
    link: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Which project this message is about (resolved from its link), or NULL for a general
    #: note that belongs everywhere. See `v43_message_project`.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    #: Which project this belongs to, when it belongs to one. See migration v47 — nullable
    #: because work outside any project is a real thing.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SourceChunk(Base):
    __tablename__ = "source_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    ord: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class Schedule(Base):
    __tablename__ = "schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    every_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_fire: Mapped[str] = mapped_column(Text, nullable=False)
    last_fired: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    #: Same as `Reminder.conversation_id` — which chat this standing job reports back to.
    conversation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Which project this belongs to, when it belongs to one. See migration v47 — nullable
    #: because work outside any project is a real thing.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Conversation(Base):
    """One chat, indexed. The words are a JSONL file in the workspace, not a column."""

    __tablename__ = "conversations"

    #: A sortable timestamp plus a short suffix, so the folder reads chronologically in
    #: Finder as well as in the app. Also the transcript's filename.
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    #: OpenRouter stickiness, per conversation: its prefix is shared across its own turns
    #: and with nothing else, which is exactly the unit that wants one warm cache.
    session_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: What this session is working on. None for a conversation that is only a conversation.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Whether he takes the next step on his own when this one finishes. What roaming used
    #: to be, scoped to the session instead of to the whole machine.
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    messages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: The last thing he said here, in a line — where the conversation was left, which is
    #: what a history list is asked about. Empty until he has spoken, and for rows that
    #: predate the column (filled from the transcript the first time they are listed).
    last_said: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: The upstreams this conversation prefers, best first, comma-separated — worked out once
    #: when it started and kept, because moving hosts costs a cold prompt cache. Empty on rows
    #: older than the column and where the endpoint table could not be read.
    provider_order: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: The model `provider_order` ranks the hosts of. An order is only meaningful for the model
    #: it was worked out for; blank on rows older than the column.
    provider_model: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: Retired with the workflow system (2026-10-20) and left in the schema, unwritten.
    workflow_mode: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: The conversation that started this one, when this one is an agent. None for a chat the
    #: person opened — which is every conversation that can be a conductor. See migration v53
    #: and `services/agents`.
    parent_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What its handler calls it. Unique among a handler's open agents; how `message_agents`
    #: addresses it.
    agent_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: The lifecycle that has to survive a restart: working, waiting, done, stopped, closed.
    #: What is live this second (a turn running, a question open) is still read from memory.
    agent_state: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: The model it runs on — an alias (main, strong, fast) or an id. Blank means the install's.
    agent_model: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: Its own git worktree, where in it the work is, the branch, the commit it started from, and
    #: the folders it is a copy of (one per line: the person's checkout, then each handler's
    #: worktree down the chain). All blank for an agent that shares its handler's folder.
    agent_worktree: Mapped[str] = mapped_column(Text, nullable=False, default="")
    agent_folder: Mapped[str] = mapped_column(Text, nullable=False, default="")
    agent_branch: Mapped[str] = mapped_column(Text, nullable=False, default="")
    agent_base: Mapped[str] = mapped_column(Text, nullable=False, default="")
    agent_source: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: What it may change: blank for whatever its task needs, ``read`` for nothing — its writes are
    #: refused and its commands run in a sandbox that cannot write. See migration v55.
    agent_access: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: What this session has used, kept as running totals so the agent map can show every agent's
    #: figures without reading its transcript: tokens processed (prompt and response, every
    #: round), dollars, seconds spent in turns, the context its last round carried, and the model
    #: that round ran on. See migration v54.
    tokens_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    turn_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    context_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_used: Mapped[str] = mapped_column(Text, nullable=False, default="")


class TurnLog(Base):
    """One row per turn — the durable flight recorder.

    Named for a background loop once, and never only about it: a chat turn records its cost here
    too, which is most of what the money dashboard reads.
    """

    __tablename__ = "turn_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    focus: Mapped[str | None] = mapped_column(Text, nullable=True)
    tools: Mapped[str | None] = mapped_column(Text, nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Prompt tokens with cache hits removed. None on rows written before v20.
    tokens_uncached: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The ledger's own breakdown, as JSON: ``{"baseline": [...lines], "final": [...lines]}``.
    #: What was in the window rather than how much of it was used. None on rows written
    #: before v48, and on any turn whose model reported no window.
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Names of the tool calls in this turn that failed, one entry per failed call, as JSON.
    #: Counted against `tools` it gives a per-tool failure rate. None on rows before v49.
    failed: Mapped[str | None] = mapped_column(Text, nullable=True)


class Checkpoint(Base):
    """Bookkeeping for the UI only. The chain's own integrity lives in git, as
    ``refs/kith/checkpoint`` and each commit's own parent link — see
    ``kith.infra.workspace.checkpoints._take_checkpoint``. Losing this table would only cost the UI's
    ability to list/correlate checkpoints; git would still have every one of them."""

    __tablename__ = "checkpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_root: Mapped[str] = mapped_column(Text, nullable=False)
    sha: Mapped[str] = mapped_column(Text, nullable=False)
    tree_sha: Mapped[str] = mapped_column(Text, nullable=False)
    parent_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class PluginState(Base):
    """One key a plugin is holding, in one slot of one scope.

    One row per ``(plugin_id, scope, owner, key)`` — a write replaces rather than appends, the
    same shape `FileTouch` uses and for the same reason: the question asked of this table is
    what a plugin is holding *now*, so it stays the size of the key set rather than the write
    count.

    ``owner`` is the conversation id, the project id as text, or ``''`` for global. It is
    resolved inside `state.write()` from the ambient session context and is never passed in by
    a caller — the sealed surface knows a conversation id only because we told it, the MCP
    subprocess knows nothing at all, and a route body is whatever arrived over HTTP.

    ``bytes`` is denormalised so the per-slot cap is one ``SUM`` in the write's own transaction,
    with no JSON parsing. ``writer`` records which of the three wrote it, which is what makes a
    misbehaving surface diagnosable rather than merely noisy.
    """

    __tablename__ = "plugin_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plugin_id: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    owner: Mapped[str] = mapped_column(Text, nullable=False, default="")
    key: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    writer: Mapped[str] = mapped_column(Text, nullable=False, default="host")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    at: Mapped[str] = mapped_column(Text, nullable=False)


class FileTouch(Base):
    """One file a conversation has opened or changed, and the version of it he saw.

    Unique on ``(conversation_id, path)`` — the latest touch replaces the earlier one,
    because the question asked of this table is what state he believes a file to be in,
    not how many times he looked. ``version`` is ``size:mtime_ns`` at the moment of the
    touch, or ``''`` when the file was not there. ``extent`` is the window he saw
    (``"1-400 of 3000"``), or ``''`` when he has the whole file.
    """

    __tablename__ = "file_touches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[str] = mapped_column(Text, nullable=False, default="")
    extent: Mapped[str] = mapped_column(Text, nullable=False, default="")
    at: Mapped[str] = mapped_column(Text, nullable=False)
    #: Which project this belongs to, when it belongs to one. See migration v47 — nullable
    #: because work outside any project is a real thing.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Worker(Base):
    """One sub-agent, as a stored transcript rather than a running thing.

    There is no thread behind a row here. A worker *is* its ``scratchpad`` — the private
    message list nobody ever sees — plus the function that runs more rounds on it, which is
    what makes "resume it next turn" and "run it now" the same code path with different
    callers, and what makes a worker survive a restart for free.

    ``state`` is ``out`` while rounds are running, ``reported`` once it has said something and
    can be asked more, and ``spent`` when its copy of the repository has been taken away and
    it can only be read. A builder that has been pruned is ``spent``: its report is still
    worth having, and following it up is not, because the tree it was describing is gone.

    ``worktree`` is '' for a scout. The asymmetry is the read-only boundary showing through:
    a worker that cannot write needs nowhere private to write in.
    """

    __tablename__ = "workers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    worker_id: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    role: Mapped[str] = mapped_column(Text, nullable=False, default="scout")
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    scratchpad: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    worktree: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(Text, nullable=False, default="out")
    report: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[str] = mapped_column(Text, nullable=False)
    #: Which project this belongs to, when it belongs to one. See migration v47 — nullable
    #: because work outside any project is a real thing.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AgentMail(Base):
    """One thing said between two sessions of an agent tree. See migration v53.

    The only channel between a handler and its agents. Persisted rather than queued in memory
    because the point of an agent being a session is that it outlives the process: a report
    that arrived while Kith was restarting is a report, not a lost thread.

    ``delivered_at`` is set when the recipient's turn takes it — written into its transcript as
    a message — and not before.
    """

    __tablename__ = "agent_mail"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    to_id: Mapped[str] = mapped_column(Text, nullable=False)
    from_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: task / message (downward), report / question / note (upward).
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    delivered_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class HostCost(Base):
    """One host's running bill for one model. See `v52_what_each_host_charged`."""

    __tablename__ = "host_costs"

    model: Mapped[str] = mapped_column(Text, primary_key=True)
    #: The provider as a round names it — "DeepSeek", not the slug `deepseek`. A round carries
    #: nothing else, and the endpoint table is what maps one onto the other.
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

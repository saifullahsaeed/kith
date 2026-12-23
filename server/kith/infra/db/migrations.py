"""Schema history. Migration at index *i* upgrades version *i* to *i+1*, so
changing the schema means appending a function — never editing an old one."""

from __future__ import annotations

from pathlib import Path

from kith.infra.db.connection import apply_migrations, connect
from kith.infra.db.support import utc_now_iso


def _key_for(created_at: str, task_id: int) -> str:
    """A key for a task that predates keys, from when it was made.

    Deterministic rather than random, so re-running a migration on a copy of the database
    produces the same keys and two copies of one history do not become two histories. The id
    goes in the low bits, which is what makes them unique within the table.
    """
    from datetime import datetime

    try:
        when = int(datetime.fromisoformat(str(created_at)).timestamp() * 1000)
    except (TypeError, ValueError):
        when = 0
    return f"{when:011x}{int(task_id) & 0xFFFFFFFF:08x}"


def _migrations():
    def v1_brain(conn):
        conn.executescript(
            """
            CREATE TABLE memories (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                content    TEXT NOT NULL,
                tags       TEXT NOT NULL DEFAULT '[]',   -- JSON array of strings
                importance INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE notes (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                title      TEXT NOT NULL,
                body       TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE journal (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                entry      TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE tasks (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                goal       TEXT NOT NULL,
                status     TEXT NOT NULL DEFAULT 'open',  -- open | doing | done | dropped
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )

    def v2_custom_tools(conn):
        # Kept although the feature is gone — see `v36_no_custom_tools`, which drops this
        # table. Migrations are applied by *position*: `apply_migrations` runs everything past
        # `PRAGMA user_version` and then sets the version to the index reached. Deleting this
        # entry would renumber every migration after it, so a database at version 20 would
        # re-run migration 21 believing it was 20, and each one would fail on a table it had
        # already created. A migration list is append-only for the same reason a ledger is.
        conn.execute(
            """
            CREATE TABLE custom_tools (
                name        TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                parameters  TEXT NOT NULL DEFAULT '{}',   -- JSON schema properties
                required    TEXT NOT NULL DEFAULT '[]',    -- JSON array of names
                language    TEXT NOT NULL DEFAULT 'python',-- python | bash
                code        TEXT NOT NULL,
                created_at  TEXT NOT NULL
            )
            """
        )

    def v3_memory_levels(conn):
        # How present a memory is: 'core' = always in mind; 'recall' = kept, and
        # retrieved when reached for. (Recent memories surface on their own.)
        conn.execute("ALTER TABLE memories ADD COLUMN level TEXT NOT NULL DEFAULT 'recall'")

    def v4_memory_embeddings(conn):
        # A packed float32 vector of the memory's content, so recall can match by
        # meaning (cosine similarity) rather than shared words. NULL until embedded.
        conn.execute("ALTER TABLE memories ADD COLUMN embedding BLOB")

    def v5_reminders(conn):
        # Notes to his future self, tied to a moment. The scheduler surfaces
        # them when they come due. Times are stored UTC ISO 8601.
        conn.execute(
            """
            CREATE TABLE reminders (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                fire_at    TEXT NOT NULL,
                note       TEXT NOT NULL,
                status     TEXT NOT NULL DEFAULT 'pending',  -- pending | done | cancelled
                created_at TEXT NOT NULL
            )
            """
        )

    def v6_messages(conn):
        # Things Kith chooses to say to his person on his own — his side of the
        # conversation when no one asked. Surfaced in the UI; 'read' tracks whether
        # they've seen it.
        conn.execute(
            """
            CREATE TABLE messages (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                body       TEXT NOT NULL,
                read       INTEGER NOT NULL DEFAULT 0,  -- 0 unread, 1 read
                created_at TEXT NOT NULL
            )
            """
        )

    def v7_mood(conn):
        # His felt inner state — a single evolving row. He sets it himself; it
        # colours his tone and the room. energy is 0..100.
        conn.execute(
            """
            CREATE TABLE mood (
                id         INTEGER PRIMARY KEY CHECK (id = 1),
                label      TEXT NOT NULL DEFAULT 'settling in',
                energy     INTEGER NOT NULL DEFAULT 60,
                note       TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO mood (id, label, energy, note, updated_at) VALUES (1, 'settling in', 60, '', ?)",
            (utc_now_iso(),),
        )

    def v8_people(conn):
        # The people Kith knows — chiefly his person. He builds each profile over
        # time so he isn't re-learning the same facts about them.
        conn.execute(
            """
            CREATE TABLE people (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                name         TEXT NOT NULL UNIQUE COLLATE NOCASE,
                relationship TEXT NOT NULL DEFAULT '',
                profile      TEXT NOT NULL DEFAULT '',
                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL
            )
            """
        )

    def v9_curiosities(conn):
        # Things Kith is curious about — the seeds of a life of his own, beyond
        # whatever task is in front of him.
        conn.execute(
            """
            CREATE TABLE curiosities (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                topic      TEXT NOT NULL,
                note       TEXT NOT NULL DEFAULT '',
                status     TEXT NOT NULL DEFAULT 'open',  -- open | exploring | explored | dropped
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    def v10_self(conn):
        # Who Kith understands himself to be — a single evolving self-model he
        # shapes over time. 'identity' is a short line; 'profile' is his values,
        # views, and sense of himself, grown as he lives.
        conn.execute(
            """
            CREATE TABLE self (
                id         INTEGER PRIMARY KEY CHECK (id = 1),
                identity   TEXT NOT NULL DEFAULT '',
                profile    TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO self (id, identity, profile, updated_at) VALUES (1, '', '', ?)", (utc_now_iso(),)
        )

    def v11_sources(conn):
        # Knowledge his person feeds him — links and documents he reads and can
        # recall by meaning later. Embedded like memories.
        conn.execute(
            """
            CREATE TABLE sources (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                title      TEXT NOT NULL,
                origin     TEXT NOT NULL DEFAULT '',   -- url, or 'pasted'
                content    TEXT NOT NULL,
                created_at TEXT NOT NULL,
                embedding  BLOB
            )
            """
        )

    def v13_message_sender(conn):
        # Messages become two-way: 'kith' (his reach-outs) or 'user' (your replies).
        conn.execute("ALTER TABLE messages ADD COLUMN sender TEXT NOT NULL DEFAULT 'kith'")

    def v14_tasks_as_issues(conn):
        # Tasks grow into real issues: priority, a due date, a description / definition
        # of done, provenance, and Kanban columns.
        conn.execute("ALTER TABLE tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'")
        conn.execute("ALTER TABLE tasks ADD COLUMN due_at TEXT")
        conn.execute("ALTER TABLE tasks ADD COLUMN description TEXT NOT NULL DEFAULT ''")
        conn.execute("ALTER TABLE tasks ADD COLUMN created_by TEXT NOT NULL DEFAULT 'kith'")
        # Old vocabulary (open) -> new columns (todo). doing/done/dropped carry over.
        conn.execute("UPDATE tasks SET status = 'todo' WHERE status = 'open'")

    def v15_projects(conn):
        # Projects group tasks toward a bigger goal, with a roadmap of milestones on
        # a timeline. When a project is done he leaves its tasks alone and rests.
        conn.execute(
            """
            CREATE TABLE projects (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status      TEXT NOT NULL DEFAULT 'active',  -- active | done | paused | archived
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE milestones (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id  INTEGER NOT NULL,
                title       TEXT NOT NULL,
                target_at   TEXT,                            -- optional target, UTC ISO
                status      TEXT NOT NULL DEFAULT 'todo',    -- todo | done
                order_index INTEGER NOT NULL DEFAULT 0,
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            )
            """
        )
        conn.execute("ALTER TABLE tasks ADD COLUMN project_id INTEGER")

    def v16_task_detail(conn):
        # A task's detail: a comment thread (two-way: kith/user), a checklist of
        # sub-steps, and deliverables (the outputs the task produced).
        conn.execute(
            """
            CREATE TABLE task_comments (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id    INTEGER NOT NULL,
                author     TEXT NOT NULL,            -- 'kith' | 'user'
                body       TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE checklist_items (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id     INTEGER NOT NULL,
                text        TEXT NOT NULL,
                done        INTEGER NOT NULL DEFAULT 0,
                order_index INTEGER NOT NULL DEFAULT 0,
                created_at  TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE deliverables (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id    INTEGER NOT NULL,
                kind       TEXT NOT NULL DEFAULT 'text',  -- text | file | link
                title      TEXT NOT NULL,
                content    TEXT NOT NULL,                 -- the text, a sandbox path, or a url
                created_at TEXT NOT NULL
            )
            """
        )

    def v12_schedules(conn):
        # Standing jobs that fire on a cadence (unlike one-shot reminders) — a
        # daily briefing, a recurring check. Times stored UTC ISO.
        conn.execute(
            """
            CREATE TABLE schedules (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                note          TEXT NOT NULL,
                every_minutes INTEGER,       -- interval mode
                daily_at      TEXT,          -- 'HH:MM' local mode
                next_fire     TEXT NOT NULL,
                last_fired    TEXT,
                status        TEXT NOT NULL DEFAULT 'active',  -- active | paused
                created_at    TEXT NOT NULL
            )
            """
        )

    def v17_source_chunks(conn):
        # Real RAG: a source is split into chunks, each embedded, so long documents
        # are retrievable by the passage that matches, not just their title.
        conn.execute(
            """
            CREATE TABLE source_chunks (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                ord       INTEGER NOT NULL DEFAULT 0,
                text      TEXT NOT NULL,
                embedding BLOB
            )
            """
        )

    def v18_milestone_link_and_notify(conn):
        # Tasks can hang off a milestone (not just a project), so finishing tasks
        # can roll a milestone — and then a project — to done. Messages carry an
        # optional link so a notification can be clickable straight to its task.
        conn.execute("ALTER TABLE tasks ADD COLUMN milestone_id INTEGER")
        conn.execute("ALTER TABLE messages ADD COLUMN link TEXT")

    def v19_tick_log(conn):
        # A durable flight recorder: one row per turn, so you can judge
        # how he's doing over time (mode, what he focused on, tools used, tokens,
        # duration, outcome) even across restarts — the live Mind feed is ephemeral.
        conn.execute(
            """
            CREATE TABLE tick_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                at         TEXT NOT NULL,
                mode       TEXT NOT NULL,
                focus      TEXT,
                tools      TEXT,               -- JSON array of tool names used
                tokens_in  INTEGER NOT NULL DEFAULT 0,
                tokens_out INTEGER NOT NULL DEFAULT 0,
                seconds    REAL NOT NULL DEFAULT 0,
                outcome    TEXT
            )
            """
        )

    def v20_tick_tokens_uncached(conn):
        # tokens_in counts every token he was SHOWN, which re-counts a cached prefix on
        # every round of a tick — on a warm cache that is more than ten times the tokens
        # a provider actually had to read, so the flight recorder was reading like he
        # spends a fortune per step. This column is the honest figure. Nullable rather
        # than DEFAULT 0: rows written before this existed genuinely don't know, and 0
        # would be indistinguishable from a tick that was entirely cache hits.
        conn.execute("ALTER TABLE tick_log ADD COLUMN tokens_uncached INTEGER")

    def v21_conversations(conn):
        # Chat was ephemeral: the interface held the messages in React state and the
        # server held none, so a reload ended a conversation permanently. This indexes
        # them; the words live in append-only JSONL beside his work, because a plain-text
        # transcript outlives this program and a table does not.
        conn.execute(
            """
            CREATE TABLE conversations (
                id         TEXT PRIMARY KEY,
                title      TEXT NOT NULL,
                session_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                messages   INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute("CREATE INDEX idx_conversations_updated ON conversations (updated_at DESC)")

    def v22_milestone_graph(conn):
        # Milestones were decoration. Nothing consulted them when choosing what to work on
        # next — the runner sorted tasks by priority and the roadmap was a progress bar — so
        # a "roadmap" imposed no order on anything and there was no reason to keep one.
        #
        # Dependencies are what make them matter: a milestone whose predecessors are not
        # done is not available, and neither are its tasks. That turns the roadmap into the
        # thing that decides what happens next, which is what a roadmap is for.
        #
        # An edge table rather than a column, because this is a graph and the useful
        # questions ("what is ready", "what does this block") are joins.
        conn.execute(
            """
            CREATE TABLE milestone_deps (
                milestone_id  INTEGER NOT NULL,   -- waits for
                depends_on_id INTEGER NOT NULL,   -- this one
                PRIMARY KEY (milestone_id, depends_on_id)
            )
            """
        )
        conn.execute("CREATE INDEX idx_milestone_deps_on ON milestone_deps (depends_on_id)")
        # Where the node sits when someone has arranged the graph by hand. NULL means
        # "nobody has", which the interface lays out automatically — a stored 0,0 would be
        # indistinguishable from a deliberate top-left corner.
        conn.execute("ALTER TABLE milestones ADD COLUMN x REAL")
        conn.execute("ALTER TABLE milestones ADD COLUMN y REAL")

    def v23_message_kind(conn):
        # Everything he wrote reached you the same way: a note on a task, a question he was
        # blocked on, and "I'm stuck" all arrived as one undifferentiated stream, all of it
        # unread, all of it worth a notification. So the interesting ones were buried in the
        # routine ones, and the only way to stop being interrupted was to stop looking.
        #
        # The kind is what makes a threshold possible: keep every message as a record, and
        # let it decide which of them are allowed to interrupt you.
        conn.execute("ALTER TABLE messages ADD COLUMN kind TEXT NOT NULL DEFAULT 'note'")

    def v25_session_work(conn):
        # A conversation becomes the unit of work. Two columns carry it.
        #
        # `project_id`: what this session is working on. Project memory was being injected by
        # finding "the only active project with a folder", which is a guess that stops working
        # the moment you have two — and two at once is the whole point of sessions.
        #
        # `working`: whether he keeps going after finishing a step. This replaces roaming, and
        # the difference is that roaming was one global switch over one global board. "Should
        # he pick something up" is not one question with one answer once work belongs to
        # sessions; it is a property of each.
        conn.execute("ALTER TABLE conversations ADD COLUMN project_id INTEGER")
        conn.execute("ALTER TABLE conversations ADD COLUMN working INTEGER NOT NULL DEFAULT 0")

    def v24_project_directory(conn):
        # A project is work in a folder, and until now it was only rows. Nothing recorded
        # where the code actually was, so "which project is this" had to be inferred from
        # whatever he happened to be reading — and a project's own memory has nowhere to live
        # if the project does not know its own directory.
        #
        # Nullable, because a project that is not code (a shortlist, a piece of research) has
        # no directory and should not be given a pretend one.
        conn.execute("ALTER TABLE projects ADD COLUMN directory TEXT")

    def v26_checkpoints(conn):
        # A safety net under every file change he makes. See
        # kith.infra.workspace.checkpoints._take_checkpoint/_checkpoint_before_change — this table is
        # bookkeeping for the UI, not the source of truth for the chain itself, which lives
        # entirely in git as refs/kith/checkpoint and its own parent links.
        conn.executescript(
            """
            CREATE TABLE checkpoints (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                repo_root       TEXT NOT NULL,
                sha             TEXT NOT NULL,
                tree_sha        TEXT NOT NULL,
                parent_sha      TEXT,
                conversation_id TEXT,
                trigger         TEXT NOT NULL,
                created_at      TEXT NOT NULL
            );
            CREATE INDEX idx_checkpoints_conversation ON checkpoints (conversation_id, created_at);
            CREATE INDEX idx_checkpoints_repo ON checkpoints (repo_root, created_at DESC);
            """
        )

    def v27_reminder_conversation(conn):
        # Which chat asked to be reminded, so firing one can report back to it instead of
        # whichever session the tick's round-robin happened to be on. Nullable: a reminder set
        # outside any conversation — none exist yet, but the column has to allow for one — has
        # nothing to report back to and keeps today's tick-wide behaviour.
        conn.execute("ALTER TABLE reminders ADD COLUMN conversation_id TEXT")
        conn.execute("ALTER TABLE schedules ADD COLUMN conversation_id TEXT")

    def v28_task_planning_statuses(conn):
        # A plan-then-implement gate, the same shape 'open' -> 'todo' took in v14: old
        # vocabulary out, new columns in, existing rows carried forward rather than left
        # speaking a word the app no longer recognises.
        #
        # 'todo' meant "actionable, not started" — under the gate nothing is actionable until
        # a plan for it has been approved, so there is no direct equivalent. Existing rows are
        # grandfathered into 'planned' rather than sent back to 'planning': the gate is for
        # work entered from here on, not a retroactive plan demanded of a queue that was never
        # asked to write one. 'doing' -> 'working' is a plain rename; 'backlog', 'review',
        # 'waiting', 'done' and 'dropped' are unchanged.
        conn.execute("UPDATE tasks SET status = 'planned' WHERE status = 'todo'")
        conn.execute("UPDATE tasks SET status = 'working' WHERE status = 'doing'")

    def v29_turn_log(conn):
        # `tick_log` was never about ticks. `add_tick_log(..., mode="chat", ...)` is called
        # from the chat route, so this table is the flight recorder for *turns*: a
        # conversation's cost lives here, and it is most of what the money dashboard reads.
        # The loop it was named after is gone. The rows are not, and this is a rename rather
        # than a rebuild precisely so that stays true — no copy, nothing to get wrong.
        #
        # `conversations.working` is dropped separately, in v30, and the order is not a
        # preference. Dropping a column the SQLAlchemy model still maps breaks every query
        # against that table at once, so the column outlives the code that reads it by exactly
        # one migration.
        conn.execute("ALTER TABLE tick_log RENAME TO turn_log")

    def v30_no_roaming(conn):
        # `working` meant "this session keeps going without being asked". Nothing keeps
        # going without being asked any more, so the column is not renamed into something
        # truer — there is no truer thing for it to say. Its sibling from v25,
        # `project_id`, stays: what a session is working on is read on every turn to pick
        # the project memory.
        conn.execute("ALTER TABLE conversations DROP COLUMN working")

    def v31_file_touches(conn):
        # Which files a conversation has opened or changed, and the version of each he saw.
        # One row per (conversation, path) rather than one per touch: the question asked of
        # this table is "what is the state of what he has seen", which only the latest touch
        # answers, and a history of every read would grow without bound on a long session.
        #
        # `version` is `size:mtime_ns` as of the touch, or '' when the file was not there.
        # Staleness is not stored — it is the comparison between this and the file now, so
        # a change made outside Kith's own tools is caught without anything having written
        # a row for it.
        conn.executescript(
            """
            CREATE TABLE file_touches (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                path            TEXT NOT NULL,
                action          TEXT NOT NULL,   -- read | wrote
                version         TEXT NOT NULL DEFAULT '',
                at              TEXT NOT NULL
            );
            CREATE UNIQUE INDEX file_touches_one_per_path
                ON file_touches (conversation_id, path);
            """
        )

    def v32_file_touch_extent(conn):
        # How much of the file he actually saw. `read_file` windows to 400 lines by default,
        # so "he has read this" was true of a 3,000-line file he had seen an eighth of — and
        # the manifest went on to tell him not to open it again. '' means the whole thing:
        # a short read that finished, or a write, where he supplied every byte himself.
        conn.execute("ALTER TABLE file_touches ADD COLUMN extent TEXT NOT NULL DEFAULT ''")

    def v33_task_conversation(conn):
        # Which conversation is working a task, so a session can say what it is on.
        #
        # Stamped when a task moves to `working` and cleared when it leaves — a task is worked
        # in one place at a time, and a stale link would put someone else's work at the top of
        # your chat. Nullable and unset for every task that already exists: none of them were
        # started in a conversation that knew to record it, and inventing a link would be worse
        # than having none.
        conn.execute("ALTER TABLE tasks ADD COLUMN conversation_id TEXT")

    def v34_four_task_statuses(conn):
        # Eight statuses down to four, and the due date out with them.
        #
        # The eight were not being used. On the real board: 67 done, 4 waiting, 3 planned,
        # 3 dropped, 3 backlog, 1 working — and nothing had ever been in `review`.
        #
        # 'waiting' and 'review' both meant "someone else's turn", which is a question in chat
        # now rather than a column, so both land in `working` and he raises them. `review` is
        # deliberately not `done`: work he claimed was finished and nobody checked is not
        # finished, and closing it here would grant exactly the pass the column withheld.
        conn.execute("UPDATE tasks SET status = 'planning' WHERE status = 'backlog'")
        conn.execute("UPDATE tasks SET status = 'approved' WHERE status = 'planned'")
        conn.execute("UPDATE tasks SET status = 'working' WHERE status IN ('waiting', 'review')")
        # 77 of 81 tasks carried a due date, essentially all of them stamped by him rather than
        # asked for. A field that is always set carries no signal, and this one was read back to
        # him every turn in the task block.
        #
        # ALTER ... DROP COLUMN, not a table rebuild: the rows must not go with the column, and
        # a rebuild is the version of this that loses them. SQLite has supported it since 3.35;
        # the model mapping goes in the same change, because a dropped column the ORM still maps
        # breaks every query against the table (see v29/v30 for the same ordering trap).
        conn.execute("ALTER TABLE tasks DROP COLUMN due_at")

    def v35_conversation_last_said(conn):
        # What a conversation was left in the middle of, so the sidebar can say it.
        #
        # The index row carried the first thing the person typed and a count of the messages
        # since — so a hundred and fifty rows read "hey · 80 msg", which describes the opening
        # of a session and its volume, and nothing about what came of it. Both are facts about
        # the input to a conversation, and the question anyone actually brings to a history
        # list is about the output: what state did I leave this in.
        #
        # Empty for everything that already exists. The transcripts hold the answer, so
        # `services.conversations.recent` fills a blank one from the file the first time it
        # lists it, rather than this migration opening a hundred and fifty files while the
        # database is mid-upgrade.
        conn.execute("ALTER TABLE conversations ADD COLUMN last_said TEXT NOT NULL DEFAULT ''")

    def v36_no_custom_tools(conn):
        """Drop the table behind tools he wrote for himself.

        The feature is gone. Across 13,961 recorded tool calls `create_tool`, `list_tools` and
        `delete_tool` were used **zero times**, while their schemas — 292 tokens for
        `create_tool` alone — were sent on every round of every turn.

        Dropped rather than left empty. An unused table is a thing the next person has to work
        out the status of, and the migration is the only honest place to say it is finished.
        `IF EXISTS` because a database created after this lands never had it in the first
        place.
        """
        conn.execute("DROP TABLE IF EXISTS custom_tools")

    def v37_no_self_model(conn):
        """Drop the tables behind the identity and the mood.

        Across 14,327 recorded tool calls in 221 conversations, `set_identity` and
        `note_about_self` were used **zero** times and `set_mood` twice. `self.identity` and
        `self.profile` had been empty strings since the row was created, so the panel's
        "Who he's become" card only ever rendered its own placeholder, and `memory_context`'s
        self block returned "" on every single prompt.

        The mood was worse than unused. Two writes in three weeks, and the last one — eight days
        old — was still being injected into the live block of every request as "You feel focused
        (energy 52/100)", in the present tense, about a state from the week before. A field that
        is stale by default is not a feature that is merely quiet.

        Dropped rather than left empty, for the reason `v36_no_custom_tools` gives: an unused
        table is a thing the next person has to work out the status of.
        """
        conn.execute("DROP TABLE IF EXISTS self")
        conn.execute("DROP TABLE IF EXISTS mood")

    def v38_no_notes_or_people(conn):
        """Drop the tables behind `take_note` and `note_about`.

        Both features had a substitute already being used, which is the test that separates a
        description problem from a tool nobody needs. Measured over the recorded calls: the
        journal was written 575 times and `take_note` zero. `note_about`/`recall_person` had the
        same shape — what he learns about someone is a memory, and `remember` is where it went.
        Both tables were empty on the live database when this was written.

        Their schemas rode on every round of every turn regardless, at roughly 575 tokens a
        round for the five of them together.

        Dropped rather than left empty, for the reason `v36_no_custom_tools` gives: an unused
        table is a thing the next person has to work out the status of, and the migration is the
        only honest place to say it is finished.
        """
        conn.execute("DROP TABLE IF EXISTS notes")
        conn.execute("DROP TABLE IF EXISTS people")

    def v39_task_account(conn):
        """Whose task this is, beside whether it was his idea or yours.

        `created_by` answers "him or me", which is the whole question while there is one person
        and none of it once `.kith/` is shared through git. Both facts are wanted and neither
        replaces the other: "Kith filed this" and "Kith-belonging-to-saifullah@sadeef.com filed
        this" are different sentences, and only the second survives a second person.

        Blank for the 87 rows that predate it, and deliberately not backfilled. There is no
        honest value to write: the machine's current git identity is a guess about who was
        sitting here in August, and a guess indistinguishable from a record is worse than a gap
        that is obviously a gap.
        """
        conn.execute("ALTER TABLE tasks ADD COLUMN account TEXT NOT NULL DEFAULT ''")

    def v40_task_key(conn):
        """A name a task keeps when it leaves this machine.

        The integer id cannot be it, and not because two people might collide on 108 — because
        when the second person pulls the first one's brief their Kith writes a local row for it,
        and that row gets *their* next number. The same task has a different id on each machine
        by construction. See `domain/keys`.

        Backfilled, unlike `account`, and the difference is worth stating: an account is a claim
        about who someone was and cannot be invented afterwards, while a key is only a promise to
        be unique. Existing tasks are given one from their creation time so the folder can start
        naming them consistently instead of waiting for each to be touched again.
        """
        conn.execute("ALTER TABLE tasks ADD COLUMN key TEXT NOT NULL DEFAULT ''")
        rows = conn.execute("SELECT id, created_at FROM tasks ORDER BY id").fetchall()
        for task_id, created in rows:
            conn.execute("UPDATE tasks SET key = ? WHERE id = ?", (_key_for(created, task_id), task_id))
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS tasks_key ON tasks(key)")

    def v43_message_project(conn):
        """Which project a channel message belongs to, so a fresh chat is not handed another's.

        The same bleed as `v42_memory_project`, on the notification channel. `messages_block`
        injected the last eight messages on every turn regardless of subject, so a brand-new
        chat about anything opened with eight verbatim reach-outs from a security engagement —
        "I need an answer: the June test accounts are dead", "Finished Wave 3C". None of it the
        new chat's business, and all of it still there in the inbox where it belongs.

        A message already knows where it came from: its `link` is `/chat/<id>` or `/tasks/<id>`,
        which resolve to a project. `add_message` stamps that at write time now; this backfills
        what is already on disk by the same rule, so the column is true from the first turn after
        the upgrade rather than only for messages written afterwards. NULL stays global — a note
        with no link, or one whose target is gone, belongs everywhere, which is the old
        behaviour and the safe default.
        """
        conn.execute("ALTER TABLE messages ADD COLUMN project_id INTEGER")
        for mid, link in conn.execute("SELECT id, link FROM messages WHERE link IS NOT NULL").fetchall():
            pid = None
            if link.startswith("/chat/"):
                row = conn.execute(
                    "SELECT project_id FROM conversations WHERE id = ?", (link[len("/chat/") :],)
                ).fetchone()
                pid = row[0] if row else None
            elif link.startswith("/tasks/"):
                tid = link[len("/tasks/") :]
                if tid.isdigit():
                    row = conn.execute("SELECT project_id FROM tasks WHERE id = ?", (int(tid),)).fetchone()
                    pid = row[0] if row else None
            if pid is not None:
                conn.execute("UPDATE messages SET project_id = ? WHERE id = ?", (pid, mid))

    def v42_memory_project(conn):
        """Which project a memory belongs to, so a project's chat is not handed another's.

        Memories were global: `context_block` injected the `core` set and the eight most recent
        on every turn regardless of what the conversation was about. Measured on the live
        database in a Capital Call security chat, the entire "back of your mind" was four
        paragraphs of Odoo JSON-2 plumbing from a different project — 1,378 tokens of memory,
        none of it about the work in hand. It is the same bleed the project region fixed for the
        board, one layer over.

        NULL means global — a fact that holds whatever you are working on ("the user has two
        GitHub accounts"), injected everywhere. A memory with a project belongs to that
        project's chats and is reachable from any other by `recall`, not dumped into it.

        Not backfilled here, and for the same reason `v39_task_account` was not: the column's
        honest default is "global", which is exactly the old behaviour, so nothing regresses.
        Deciding that a specific memory is really about project #6 is a claim about its content,
        which a schema migration has no way to make and no business guessing. That classification
        is done once, by evidence, against this machine's own memories — see the remap script,
        not this migration.
        """
        conn.execute("ALTER TABLE memories ADD COLUMN project_id INTEGER")

    def v41_unbind_deleted_projects(conn):
        """Cut conversations loose from projects that no longer exist.

        `delete_project` orphaned the tasks and dropped the milestones but never touched the
        conversations, so deleting a project left its sessions pointing at a missing row. That
        is not a quiet inconsistency: the history panel groups by `project_id`, finds nothing to
        name the group with, and falls back to the number — so a deleted project came back as
        "Project #15" in the sidebar, holding the conversations it used to hold.

        The repository is fixed, which stops new ones. This clears the ones already written.
        """
        conn.execute(
            "UPDATE conversations SET project_id = NULL "
            "WHERE project_id IS NOT NULL "
            "AND project_id NOT IN (SELECT id FROM projects)"
        )

    def v44_plugin_state(conn):
        """Where a plugin keeps what it is holding.

        Keyed rather than one JSON blob per plugin: per-key revisions make a compare-and-set
        possible, a partial write does not have to read-modify-write the whole slot, and the
        slot cap is a `SUM(bytes)` with no parsing. The blob shape would need all three built
        on top of it.

        In agent.db and not config.db, which is the opposite of where the install row lives.
        `permissions._store()` is a standing order that config.db holds what the guarded party
        must not be able to rewrite; plugin state is written by plugins on purpose, so it
        belongs with the rest of what he accumulates.
        """
        conn.executescript(
            """
            CREATE TABLE plugin_state (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                plugin_id  TEXT NOT NULL,
                scope      TEXT NOT NULL,
                owner      TEXT NOT NULL DEFAULT '',
                key        TEXT NOT NULL,
                value      TEXT NOT NULL,
                bytes      INTEGER NOT NULL DEFAULT 0,
                writer     TEXT NOT NULL DEFAULT 'host',
                revision   INTEGER NOT NULL DEFAULT 1,
                at         TEXT NOT NULL
            );
            CREATE UNIQUE INDEX plugin_state_one
                ON plugin_state (plugin_id, scope, owner, key);
            CREATE INDEX plugin_state_slot
                ON plugin_state (scope, owner, plugin_id);
            """
        )

    def v45_workers(conn):
        """A worker that can be asked one more thing after it has reported.

        In the database and not in memory, which is the one decision in this table worth
        arguing. `services/errands.py` keeps what is out *right now* in memory on purpose —
        an errand is only meaningful to the turn that sent it. A worker is the other half of
        that: the turn is over, the report is read, and the follow-up ("your diff misses the
        test file") is asked in the next turn by an agent that knows exactly what it is
        asking about. Re-running a ten-round search to add one file to a patch is the cost
        this table removes.

        ``scratchpad`` is the worker's private message list as JSON — everything it read and
        every dead end, which is precisely what never enters the conversation. It is the
        expensive thing to rebuild and the whole reason a row exists.

        ``worktree`` is empty for a scout, which cannot write and needs no copy. For a
        builder it is the private checkout its edits are sitting in, and it is why a worker
        outliving its turn means a *directory* outliving its turn too — see
        `infra/workspace/worktrees.prune`.
        """
        conn.executescript(
            """
            CREATE TABLE workers (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                worker_id       TEXT NOT NULL,
                conversation_id TEXT NOT NULL DEFAULT '',
                role            TEXT NOT NULL DEFAULT 'scout',
                objective       TEXT NOT NULL,
                scratchpad      TEXT NOT NULL DEFAULT '[]',
                worktree        TEXT NOT NULL DEFAULT '',
                state           TEXT NOT NULL DEFAULT 'out',
                report          TEXT NOT NULL DEFAULT '',
                rounds          INTEGER NOT NULL DEFAULT 0,
                created_at      TEXT NOT NULL,
                at              TEXT NOT NULL
            );
            CREATE UNIQUE INDEX workers_one ON workers (worker_id);
            CREATE INDEX workers_conversation ON workers (conversation_id, state);
            """
        )

    def v46_conversation_hosts(conn):
        """The ranked hosts this conversation talks to, settled once when it starts.
        A cache lives on one upstream, so the round that changes host throws the whole prefix
        away. Measured over 1,386 recorded rounds: a round that stayed put read 94.6% of its
        prompt from cache at $0.0064, and the first round after a host change read 68.9% at
        $0.0177 — 2.75x, on a *smaller* prompt. 23% of consecutive rounds changed host.
        So the ordering is a decision to take once, at the top of a conversation, and then
        keep. Re-ranking per round would be a machine for producing exactly that 2.75x: prices
        and throughput move through the day, so a live ranking would keep finding a marginally
        better host and keep paying a cold prefix to move to it.
        Stored next to `session_id` because they are the same decision seen twice — that one
        asks OpenRouter to keep this conversation somewhere consistent, and this one says
        where. Empty for every row that predates the column, and for a conversation started
        while the endpoint table could not be read; both fall back to `sort`.
        """
        conn.execute("ALTER TABLE conversations ADD COLUMN provider_order TEXT NOT NULL DEFAULT ''")

    def v47_the_doing_layer_has_a_project(conn):
        """Scope stops being a fact about the plan and becomes a fact about the work.

        Counted on a real brain before writing this: five of twenty-one tables carried a
        project — tasks, conversations, messages, memories, milestones. Everything a task owns
        was two joins away, and everything he actually *did* had no project at all: 695 journal
        entries, 3,112 file touches, 19 workers, every reminder and every source. So a project
        grouped where work was *described* and evaporated the moment he started working, which
        is the opposite of the way round it should be — the plan is the cheap part to re-derive.

        The second half is `deliverables.project_id`, which is denormalised on purpose and is
        the whole reason this was worth a migration rather than a query. A deliverable's project
        was knowable only by joining back to its task, so anything holding a deliverable and
        nothing else could not anchor a workspace path. That is not hypothetical: the design
        board writes its arrangement next to the designs, had only a task id to go on, and had
        to block on fetching the task before it could write a file — and the thumbnail in the
        thread still passes no project at all. Carried rather than inferred, both bugs are
        unwritable.

        Every column is nullable. A journal entry made outside any project is a real thing, and
        a NOT NULL here would have meant inventing a project to hold his own curiosities.
        """
        for table in (
            "journal",
            "file_touches",
            "workers",
            "reminders",
            "sources",
            "curiosities",
            "schedules",
            "deliverables",
        ):
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN project_id INTEGER")
            except Exception:
                # A table this install never created, or a column already added by hand. Neither
                # is a reason to fail a migration that is otherwise additive.
                pass

        # Backfill the one that can be known exactly: a deliverable belongs to its task's project.
        conn.execute(
            """
            UPDATE deliverables
               SET project_id = (SELECT tasks.project_id FROM tasks WHERE tasks.id = deliverables.task_id)
             WHERE project_id IS NULL
            """
        )

        # Checkpoints are deliberately absent. They are keyed by repository root, and a
        # repository root *is* the project's folder — a project_id there would be a second,
        # weaker spelling of something already exact.

    def v48_turn_composition(conn):
        # The flight recorder has always said how *big* a turn was and never what was in it.
        # The ledger computes that breakdown every round and the chat route already holds the
        # first and last readings of every turn; they were simply dropped when it ended, so
        # "did the memory block actually shrink" had no history to answer from.
        #
        # One JSON column rather than a column per category: the ledger's categories are not a
        # schema. They have been renamed and re-split several times, and a table that needs a
        # migration every time someone adds a line to a breakdown is a table nobody adds lines
        # to. Querying still works — sqlite has json_extract, and this is read by a dashboard
        # and by hand, never in a hot path.
        #
        # Guarded, because a migration here has to survive being reapplied: an existing install
        # receives one by having its `user_version` wound back and `init` run again, which is
        # how `test_the_doing_layer_knows_its_project` exercises v47 and why v47 carries the
        # same tolerance. An additive ALTER that raises on a column it already added does not
        # just fail itself — it stops the list, and every migration behind it never runs.
        held = {row[1] for row in conn.execute("PRAGMA table_info(turn_log)")}
        if "context" not in held:
            conn.execute("ALTER TABLE turn_log ADD COLUMN context TEXT")

    def v49_turn_failures(conn):
        # The flight recorder said which tools ran and never whether they worked. `run_tool`
        # never raises — it answers with an error the model reads — so from the outside a tool
        # failing every call looked exactly like one that never failed.
        #
        # Found the expensive way: `edit_files` was failing 29% of the time, 682 of 2,392 calls
        # across 120 transcripts, and had been for weeks. Answering "which of my tools are
        # broken" required parsing every conversation file on disk, so nobody asked.
        #
        # Names, one per failed call, rather than a count: `Counter(tools)` against
        # `Counter(failed)` gives the rate per tool with no second schema to keep in step.
        held = {row[1] for row in conn.execute("PRAGMA table_info(turn_log)")}
        if "failed" not in held:
            conn.execute("ALTER TABLE turn_log ADD COLUMN failed TEXT")

    def v50_conversation_hosts_are_per_model(conn):
        # A host order is a ranking of one model's endpoints, and v46 stored it with no word of
        # which model. Switch model mid-conversation and the order kept naming the old model's
        # hosts: a conversation opened on gpt-6-luna-pro carried `openai/fast,azure/eu,...` into
        # 360 rounds of deepseek-v4.1-flash, where `provider.order` ignores names it does not
        # know, so every round fell back to unranked balancing — and 43 of them landed on an fp4
        # host that lost the thread in 33. Blank on every older row, which reads as "ranked for
        # nothing" and re-ranks once.
        held = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        if "provider_model" not in held:
            conn.execute("ALTER TABLE conversations ADD COLUMN provider_model TEXT NOT NULL DEFAULT ''")

    def v51_conversation_workflow_mode(conn):
        # Whether he may start a workflow in this chat without being asked. The `/workflow`
        # prefix opts one message in; this opts a whole session in, so a long piece of work can
        # be fanned out where it splits and done directly where it does not — instead of the
        # person guessing per message, and paying for agents on a task one turn would finish.
        held = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        if "workflow_mode" not in held:
            conn.execute("ALTER TABLE conversations ADD COLUMN workflow_mode INTEGER NOT NULL DEFAULT 0")

    def v52_what_each_host_charged(conn):
        """What each host has actually billed per model, so the ranking can read bills instead
        of predicting them from quotes.

        The quotes were wrong in the direction that costs most. Over Sep 13-27 on
        deepseek-v4.1-flash, stored orders led with Together and put DeepSeek ninth to
        thirteenth; Together billed $0.044 per million prompt tokens over 2,531 rounds and
        DeepSeek $0.009 over 5,724. Every round's cost was already being written to its
        transcript. Nothing read it back.

        Running totals, not a row per round: the one question asked of this is "what does this
        host cost per token, all told", and the per-round detail is in the transcripts, which is
        what `services.host_costs.fill` builds the first totals from.

        Every stored order is cleared, because every one of them was ranked on quotes. Blank
        reads as "never ranked" — the same way v50 re-ranked the orders it could not trust — so
        each conversation re-ranks on its next turn, once, and then keeps what it settles on.
        That costs each conversation one cold prompt on the round it moves, against paying
        Together's rate for every round after it.
        """
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS host_costs (
                model             TEXT NOT NULL,
                provider          TEXT NOT NULL,
                rounds            INTEGER NOT NULL DEFAULT 0,
                prompt_tokens     INTEGER NOT NULL DEFAULT 0,
                cached_tokens     INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd          REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (model, provider)
            )
            """
        )
        conn.execute("UPDATE conversations SET provider_order = '' WHERE provider_order != ''")

    def v53_agent_sessions(conn):
        """Agents are conversations now, linked to the one that started them.

        Every sub-agent before this lived inside one tool call of its parent, under the parent's
        conversation id, with a transcript only as a file in a run folder — so nothing about it
        survived a restart and everything keyed by conversation (the stop switch, the browser,
        the spill folder, the host pin) was shared with the parent and trampled. A row of its own
        gives it all of those, and a parent column is the whole of the tree.

        `agent_mail` is the one channel between the sessions of a tree, persisted so a report or
        a question in flight when the process dies is still there when it comes back.
        """
        held = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        for column, ddl in (
            ("parent_id", "TEXT"),
            ("agent_name", "TEXT NOT NULL DEFAULT ''"),
            ("agent_state", "TEXT NOT NULL DEFAULT ''"),
            ("agent_model", "TEXT NOT NULL DEFAULT ''"),
            ("agent_worktree", "TEXT NOT NULL DEFAULT ''"),
            ("agent_folder", "TEXT NOT NULL DEFAULT ''"),
            ("agent_branch", "TEXT NOT NULL DEFAULT ''"),
            ("agent_base", "TEXT NOT NULL DEFAULT ''"),
            ("agent_source", "TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in held:
                conn.execute(f"ALTER TABLE conversations ADD COLUMN {column} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS conversations_parent ON conversations(parent_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_mail (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                to_id        TEXT NOT NULL,
                from_id      TEXT NOT NULL DEFAULT '',
                kind         TEXT NOT NULL,
                body         TEXT NOT NULL DEFAULT '',
                created_at   TEXT NOT NULL,
                delivered_at TEXT
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS agent_mail_waiting ON agent_mail(to_id, delivered_at)")

    def v54_session_usage(conn):
        """Running totals per conversation: tokens, dollars, seconds, last context, last model.

        For the agent map, which shows each agent's figures beside its name. The rounds were
        already counted — in the transcript, round by round, and in `turn_log`, which has no
        conversation column — so a map of twenty agents would have read twenty transcripts on
        every redraw. A few numbers on the row they belong to cost one update per round.
        """
        held = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        for column, ddl in (
            ("tokens_total", "INTEGER NOT NULL DEFAULT 0"),
            ("cost_usd", "REAL NOT NULL DEFAULT 0"),
            ("turn_seconds", "REAL NOT NULL DEFAULT 0"),
            ("context_used", "INTEGER NOT NULL DEFAULT 0"),
            ("model_used", "TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in held:
                conn.execute(f"ALTER TABLE conversations ADD COLUMN {column} {ddl}")

    def v55_agent_access(conn):
        """What an agent may change: blank for anything its task needs, ``read`` for nothing.

        "Shared" only ever meant *where* an agent works, and the tool said it was "for research or
        review that changes nothing" while leaving every write tool and an unconfined shell in its
        hands. A row has to say it, because every turn the agent takes is set up from its row.
        """
        held = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        if "agent_access" not in held:
            conn.execute("ALTER TABLE conversations ADD COLUMN agent_access TEXT NOT NULL DEFAULT ''")

    def v56_evidence(conn):
        """What was edited, looked at, tested and deployed, in order.

        `file_touches` keeps one row a file, so a read after an edit replaces the edit and nothing
        could say whether a screen was opened *after* it was last changed. See `services/evidence`.
        """
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '{}',
                at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS evidence_by_conversation ON evidence (conversation_id, kind, id)"
        )

    return [
        v1_brain,
        v2_custom_tools,
        v3_memory_levels,
        v4_memory_embeddings,
        v5_reminders,
        v6_messages,
        v7_mood,
        v8_people,
        v9_curiosities,
        v10_self,
        v11_sources,
        v12_schedules,
        v13_message_sender,
        v14_tasks_as_issues,
        v15_projects,
        v16_task_detail,
        v17_source_chunks,
        v18_milestone_link_and_notify,
        v19_tick_log,
        v20_tick_tokens_uncached,
        v21_conversations,
        v22_milestone_graph,
        v23_message_kind,
        v24_project_directory,
        v25_session_work,
        v26_checkpoints,
        v27_reminder_conversation,
        v28_task_planning_statuses,
        v29_turn_log,
        v30_no_roaming,
        v31_file_touches,
        v32_file_touch_extent,
        v33_task_conversation,
        v34_four_task_statuses,
        v35_conversation_last_said,
        v36_no_custom_tools,
        v37_no_self_model,
        v38_no_notes_or_people,
        v39_task_account,
        v40_task_key,
        v41_unbind_deleted_projects,
        v42_memory_project,
        v43_message_project,
        v44_plugin_state,
        v45_workers,
        v46_conversation_hosts,
        v47_the_doing_layer_has_a_project,
        v48_turn_composition,
        v49_turn_failures,
        v50_conversation_hosts_are_per_model,
        v51_conversation_workflow_mode,
        v52_what_each_host_charged,
        v53_agent_sessions,
        v54_session_usage,
        v55_agent_access,
        v56_evidence,
    ]


def init(path: Path) -> None:
    """Create/upgrade the agent database."""
    conn = connect(path)
    try:
        apply_migrations(conn, _migrations())
    finally:
        conn.close()

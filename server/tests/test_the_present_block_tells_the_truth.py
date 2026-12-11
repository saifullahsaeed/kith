"""The per-turn present-state block says what is true now, not what was true once.

Measured on 2026-12-04 in the engine-simulator conversation, whose last block was 4,773
characters, two of its claims were false:

* **"You last acted 2 days ago."** The model had finished a turn in that same conversation two
  minutes earlier. `activity.last_activity_at` counted only notes and saved memories, and
  a turn that writes neither — nearly all of them — left no trace there. So a model that had
  just been working was told it had been away for days, and it re-oriented instead of carrying on.
  Every turn writes a `turn_log` row when it closes, whatever way it ends, so that is what the
  line reads now.

* **"At the front of your mind (always with you)"** opened on a Sadeef AI checkpoint from
  2026-08-10, twice in near-identical wording, in a conversation about an engine simulator.
  Those rows predate content scoping: they are global only because nothing filed them anywhere,
  and there were twenty-three copies of the one fact. Selection now treats a global pin that names
  another project the way `remember` would have filed it — as that project's — and lets a fact
  ride once however many times it was saved. The rows themselves are the person's data and are
  not touched.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from kith.infra.db import repositories as repo
from kith.kernel import clock
from kith.services import memory_context

# --------------------------------------------------------------------------- #
# "You last acted …"
# --------------------------------------------------------------------------- #


def _ago(**delta) -> str:
    return (clock.now_utc() - timedelta(**delta)).isoformat()


def _memory_at(db: Path, when: str) -> None:
    """A memory saved at a chosen moment — the repository always stamps 'now'."""
    made = repo.memories.add_memory(db, "an old note")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE memories SET created_at = ? WHERE id = ?", (when, made["id"]))


def _turn_finished_at(db: Path, when: str) -> None:
    repo.messages.add_turn_log(db, when, "chat", "something", [], 10, 10, 1.0, "answered")


def _acted_line(block: str) -> str:
    return next((line for line in block.splitlines() if line.startswith("You last acted")), "")


class TestWhenHeLastActed:
    def test_a_turn_that_just_finished_is_when_he_last_acted(self, db: Path):
        """The measured failure: the last note was two days old, the last turn was not."""
        _memory_at(db, _ago(days=2))
        _turn_finished_at(db, _ago(minutes=20))

        assert _acted_line(memory_context.presence_block(db)) == "You last acted 20 minutes ago."

    def test_an_old_turn_is_still_reported_as_old(self, db: Path):
        """The line is for the gap after a real absence, so the gap must survive the change."""
        _turn_finished_at(db, _ago(days=3))

        assert _acted_line(memory_context.presence_block(db)) == "You last acted 3 days ago."

    def test_the_newest_of_turns_notes_and_memories_wins(self, db: Path):
        _turn_finished_at(db, _ago(days=5))
        _memory_at(db, _ago(hours=2))

        assert _acted_line(memory_context.presence_block(db)) == "You last acted 2 hours ago."

    def test_the_person_writing_is_not_him_acting(self, db: Path):
        """A user message bumps the conversation's `updated_at` the instant it arrives, which is
        why that column cannot be the signal: it would read "moments ago" on every turn."""
        _turn_finished_at(db, _ago(days=2))
        repo.conversations.create(db, "c-1", "A chat", "s-1")
        repo.conversations.touch(db, "c-1", delta=1)

        assert _acted_line(memory_context.presence_block(db)) == "You last acted 2 days ago."

    def test_with_nothing_on_record_the_line_is_left_out(self, db: Path):
        assert _acted_line(memory_context.presence_block(db)) == ""


# --------------------------------------------------------------------------- #
# "At the front of your mind (always with you)"
# --------------------------------------------------------------------------- #

CHECKPOINT = (
    "Canonical checkpoint, 2026-08-10: Active work is Sadeef AI Task #73, the chat-orchestration "
    "refactor. Provider-completion extraction shipped in commit 82376bf."
)
CHECKPOINT_AGAIN = (
    "Canonical checkpoint 2026-08-10: Active work is Sadeef AI Task #73, the chat-orchestration "
    "refactor. Provider-completion extraction has shipped in commit 82376bf."
)
GITHUB = "The user has two GitHub accounts on this machine, one for work and one personal."
HOW_HE_WORKS = "For work with this person: execute code work directly rather than filing tasks."

#: Stored vectors stand in for nomic-embed-text, so nothing here needs Ollama.
SADEEF_VEC = [1.0, 0.0, 0.0]
SADEEF_VEC_REWORDED = [0.99, 0.12, 0.0]  # cosine ≈ 0.993 — the measured copies sat at 0.93-0.997
GITHUB_VEC = [0.0, 1.0, 0.0]
HOW_VEC = [0.0, 0.0, 1.0]


@pytest.fixture
def board(db: Path, tmp_path: Path):
    """Two projects, as on the machine where this was found, and the pins that were measured."""
    sadeef = repo.projects.add_project(db, "Sadeef AI", "", str(tmp_path / "ai-play"))
    engine = repo.projects.add_project(db, "Engine Simulator", "", str(tmp_path / "engine-sim"))
    repo.memories.add_memory(db, HOW_HE_WORKS, level="core", importance=9, embedding=HOW_VEC)
    repo.memories.add_memory(db, GITHUB, level="core", importance=9, embedding=GITHUB_VEC)
    repo.memories.add_memory(db, CHECKPOINT_AGAIN, level="core", importance=10, embedding=SADEEF_VEC_REWORDED)
    repo.memories.add_memory(db, CHECKPOINT, level="core", importance=10, embedding=SADEEF_VEC)
    return db, int(sadeef["id"]), int(engine["id"])


class TestAnotherProjectsPinStaysThere:
    def test_a_global_pin_naming_another_project_does_not_ride_here(self, board):
        db, _, engine = board

        block = memory_context.context_block(db, project_id=engine)

        assert "Sadeef AI Task #73" not in block
        assert GITHUB in block
        assert HOW_HE_WORKS in block

    def test_it_still_rides_in_the_project_it_names(self, board):
        db, sadeef, _ = board

        block = memory_context.context_block(db, project_id=sadeef)

        assert "Sadeef AI Task #73" in block

    def test_a_pin_naming_this_project_as_well_stays(self, board):
        db, _, engine = board
        both = "Engine Simulator borrows the Sadeef AI release checklist for every tag."
        repo.memories.add_memory(db, both, level="core", embedding=[0.6, 0.0, 0.8])

        assert both in memory_context.context_block(db, project_id=engine)

    def test_a_chat_in_no_project_gets_only_the_pins_that_name_none(self, board):
        """The rule `_scope` already draws for filed memories: a project's own surface in that
        project's chats and nowhere else, and an unbound chat is in none of them."""
        db, _, _ = board

        block = memory_context.context_block(db, project_id=None)

        assert "Sadeef AI Task #73" not in block
        assert GITHUB in block
        assert HOW_HE_WORKS in block

    def test_a_copy_that_leaves_the_name_out_follows_the_fact_out(self, board):
        """A fact is judged once, by its first copy. A rewording that happens not to repeat the
        project's name is the same fact about the same project, not a global one."""
        db, _, engine = board
        repo.memories.add_memory(
            db,
            "Task #73's provider-completion extraction shipped in commit 82376bf, verified.",
            level="core",
            importance=9,
            embedding=[0.98, 0.15, 0.0],
        )

        assert "82376bf" not in memory_context.context_block(db, project_id=engine)

    def test_a_pin_filed_here_is_not_hidden_by_resembling_another_project_s(self, board):
        db, _, engine = board
        repo.memories.add_memory(
            db,
            "Engine checkpoints are tagged before every solver change.",
            level="core",
            importance=8,
            project_id=engine,
            embedding=SADEEF_VEC,
        )

        assert "Engine checkpoints are tagged" in memory_context.context_block(db, project_id=engine)

    def test_a_pin_filed_under_another_project_still_stays_out(self, board):
        db, sadeef, engine = board
        repo.memories.add_memory(db, "Filed where it belongs.", level="core", project_id=sadeef)

        assert "Filed where it belongs." not in memory_context.context_block(db, project_id=engine)


class TestOneFactRidesOnce:
    def test_near_duplicates_by_meaning_ride_once(self, board):
        db, sadeef, _ = board

        block = memory_context.context_block(db, project_id=sadeef)

        assert block.count("Sadeef AI Task #73") == 1
        # The one kept is the first in the order pins already had — most important, then newest.
        assert CHECKPOINT in block

    def test_copies_with_no_vector_ride_once_when_only_the_date_differs(self, db: Path):
        """Embedding is best effort here, so the literal test `remember` uses is the fallback."""
        repo.memories.add_memory(
            db, "Deploys go out from main only, never a branch. (2026-08-09)", level="core"
        )
        repo.memories.add_memory(
            db, "Deploys go out from main only, never a branch. (2026-08-10)", level="core"
        )

        block = memory_context.context_block(db, project_id=None)

        assert block.count("Deploys go out from main only") == 1

    def test_different_facts_both_ride(self, board):
        db, _, engine = board

        block = memory_context.context_block(db, project_id=engine)

        assert GITHUB in block
        assert HOW_HE_WORKS in block

    def test_copies_cannot_crowd_out_a_real_pin(self, db: Path):
        """The live shelf: twenty-three copies of one checkpoint at importance 10, ahead of the two
        pins worth having at 9. With the cap applied before anything is collapsed, the copies take
        every slot and the real pins never reach the block."""
        for n in range(35):
            repo.memories.add_memory(
                db,
                f"Canonical working context #{n}: the release is frozen.",
                level="core",
                importance=10,
                embedding=[1.0, 0.001 * n, 0.0],
            )
        repo.memories.add_memory(db, GITHUB, level="core", importance=9, embedding=GITHUB_VEC)

        block = memory_context.context_block(db, project_id=None)

        assert GITHUB in block
        assert block.count("the release is frozen") == 1


class TestSelectionLeavesTheRowsAlone:
    def test_no_memory_is_deleted_or_changed(self, board):
        db, _, engine = board
        before = repo.memories.list_memories(db, limit=1000)

        memory_context.context_block(db, project_id=engine)
        memory_context.context_block(db, project_id=None)

        assert repo.memories.list_memories(db, limit=1000) == before

    def test_the_same_shelf_gives_the_same_text(self, board):
        """The block is rebuilt every turn; nothing in the selection may make it flicker."""
        db, _, engine = board

        first = memory_context.context_block(db, project_id=engine)
        second = memory_context.context_block(db, project_id=engine)

        assert first == second

"""A project that has learned a lot about itself keeps its board.

The project region reached the prompt as one block that could not be trimmed, bidding for a
4,800-character budget, while `.kith/memory.md` inside it is uncapped on purpose. So the moment a
project's memory outgrew the budget, the whole region was dropped: board, folder standing and
memory together. Measured on 2026-09-27, six of nine active projects had lost it, and the three
that kept it were the three whose memory file was still the empty scaffold.

Held here: the head of the region — which project, its folder and where that stands — survives a
memory file of any size, the memory file takes what room is left and says how long it really is,
and the ledger counts what was actually sent. The region carried the project's board as well
until the board went on 2026-12-06; the work in hand is the conversation's own task list now, which
is essential to the present state, so it must survive the same file.
"""

from __future__ import annotations

import pytest

from kith.infra.db import repositories as repo
from kith.llm import ledger
from kith.services import conversations, task_list
from kith.services.turn import prompt as turn_prompt


@pytest.fixture
def a_project_that_knows_a_lot(db, monkeypatch, tmp_path):
    monkeypatch.setattr(turn_prompt, "AGENT_DB_PATH", db)
    folder = tmp_path / "vigil"
    (folder / ".kith").mkdir(parents=True)
    # 112k characters, the size of the real one that was being evicted.
    lines = ["# Vigil", "", "## Working here", "- Run the tests with `make check`.", "", "## Gotchas"]
    lines += [f"- Finding {n}: the radar feed drops a frame when the queue is full." for n in range(1_700)]
    (folder / ".kith" / "memory.md").write_text("\n".join(lines))
    project = repo.projects.add_project(db, "Vigil", "A 24/7 watcher", str(folder))
    repo.projects.update_project(db, int(project["id"]), status="active")
    chat = conversations.start(db, "a chat")
    repo.conversations.set_project(db, chat["id"], int(project["id"]))
    task_list.apply(chat["id"], {"tasks": [{"title": "Wire the alert pipeline"}]})
    yield db, chat["id"]
    task_list.forget(chat["id"])


class TestTheBoardSurvives:
    def test_the_head_of_the_region_is_in_the_prompt(self, a_project_that_knows_a_lot):
        _, chat = a_project_that_knows_a_lot
        state = turn_prompt._present_state(chat, about="hey")
        assert "# The project you are in — " in state
        assert "A 24/7 watcher" in state
        assert "Folder: `" in state

    def test_the_conversation_s_task_list_is_in_the_prompt(self, a_project_that_knows_a_lot):
        _, chat = a_project_that_knows_a_lot
        state = turn_prompt._present_state(chat, about="hey")
        assert "[Your tasks" in state
        assert "Wire the alert pipeline" in state

    def test_the_memory_file_gets_what_is_left_and_the_start_of_it(self, a_project_that_knows_a_lot):
        _, chat = a_project_that_knows_a_lot
        state = turn_prompt._present_state(chat, about="hey")
        assert "Run the tests with `make check`" in state, "the start of the file is what a cold read needs"
        assert "Finding 1699" not in state
        # The budget counts blocks, not the blank lines that join them.
        assert len(state) <= turn_prompt.PRESENT_BUDGET + 20

    def test_it_says_how_long_the_file_really_is(self, a_project_that_knows_a_lot):
        _, chat = a_project_that_knows_a_lot
        state = turn_prompt._present_state(chat, about="hey")
        assert "characters — if this section ends before the file does" in state


class TestTheStandingRulesAreNeverTheLeftovers:
    def test_rules_below_a_long_opening_section_still_arrive(self, db, monkeypatch, tmp_path):
        """The real file put "Working here" under a long Origin section, so the start of the file
        that fitted was the history and not the rules."""
        monkeypatch.setattr(turn_prompt, "AGENT_DB_PATH", db)
        folder = tmp_path / "fund"
        (folder / ".kith").mkdir(parents=True)
        origin = [f"- Origin note {n}: copied from the platform on day one." for n in range(200)]
        lines = ["# Fund", "", "## Origin", *origin, "", "## Working here", "- Decimal money, never float."]
        (folder / ".kith" / "memory.md").write_text("\n".join(lines))
        project = repo.projects.add_project(db, "Fund", "Fund accounting", str(folder))
        repo.projects.update_project(db, int(project["id"]), status="active")
        chat = conversations.start(db, "a chat")
        repo.conversations.set_project(db, chat["id"], int(project["id"]))

        state = turn_prompt._present_state(chat["id"], about="hey")

        assert "Decimal money, never float." in state
        assert state.count("Decimal money, never float.") == 1

    def test_rules_as_long_as_the_whole_file_still_leave_the_head(self, db, monkeypatch, tmp_path):
        """Nothing stops a person filing everything under "Working here". The rules then take
        what is left after the head of the region, not its room."""
        monkeypatch.setattr(turn_prompt, "AGENT_DB_PATH", db)
        folder = tmp_path / "sprawl"
        (folder / ".kith").mkdir(parents=True)
        rules = [f"- Rule {n}: check the queue before the feed." for n in range(2_000)]
        (folder / ".kith" / "memory.md").write_text("\n".join(["## Working here", *rules]))
        project = repo.projects.add_project(db, "Sprawl", "Too many rules", str(folder))
        repo.projects.update_project(db, int(project["id"]), status="active")
        chat = conversations.start(db, "a chat")
        repo.conversations.set_project(db, chat["id"], int(project["id"]))

        state = turn_prompt._present_state(chat["id"], about="hey")

        assert "Too many rules" in state
        assert f"Folder: `{folder}`" in state
        assert "Rule 0: check the queue" in state
        assert "the rest is in the file" in state
        assert len(state) <= turn_prompt.PRESENT_BUDGET + 20


class TestTheMeterCountsWhatWasSent:
    def test_the_project_line_is_not_zero(self, a_project_that_knows_a_lot):
        """It used to read 0 exactly when the region had been dropped, so the one number the
        uncapped memory file relied on to be noticed said nothing was there."""
        _, chat = a_project_that_knows_a_lot
        built = turn_prompt._build_messages([{"role": "user", "content": "hey"}], _config(), chat)
        book = ledger.take(built, window=1_000_000, chars_per_token=1.0)
        live = next(m for m in built if m.get("_live"))
        assert 0 < book.of("project") <= len(live["content"])
        assert live["_project_text"] and live["_project_text"] in live["content"]


def _config():
    from kith.config import default_config

    return default_config()

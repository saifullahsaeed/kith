"""What he knows about one project, kept with that project.

Global memory answers "who is this person". It is the wrong place for "this app's tests run
with `npm test -- --run` and the store mutates before it validates" — that belongs to the
folder, travels with the folder, and dies with the folder.

The decision worth testing is that it is *injected*, not fetched. A file he has to remember
to open is a file he will not open, and that is the shape of nearly every failure this
codebase now carries a comment about: a skill naming a tool he was never given, a handoff
written at the bottom of a file whose top was all he was shown, a roadmap with no order
because ordering was a separate call he never made.
"""

from __future__ import annotations

import pytest

from kith.services import project_memory as pm


@pytest.fixture
def project(tmp_path):
    return tmp_path / "gym-tracker"


class TestTheFileItself:
    def test_it_lives_inside_the_project(self, project):
        assert pm.path_for(project) == project / ".kith" / "memory.md"

    def test_a_project_with_none_reads_as_empty(self, project):
        assert pm.read(project) == ""

    def test_ensure_creates_it_with_headings(self, project):
        made = pm.ensure(project)
        body = made.read_text()
        # Headings, not an empty file. An empty file gets whatever occurred to him first;
        # a scaffolded one gets the things the headings ask for.
        assert "## How to run it" in body
        assert "## Gotchas" in body

    def test_ensure_does_not_clobber_what_is_there(self, project):
        pm.ensure(project)
        pm.path_for(project).write_text("# Project memory\n\nnpm test -- --run\n")
        pm.ensure(project)
        assert "npm test -- --run" in pm.path_for(project).read_text()

    def test_what_he_wrote_comes_back(self, project):
        pm.ensure(project)
        pm.path_for(project).write_text("Tests: `npm test -- --run`. Not `npm test`, it watches.")
        assert "it watches" in pm.read(project)


class TestItIsNotCapped:
    """Memory is carried whole, whatever its size.

    It used to be cut to the newest 6,000 characters — right when memory was global and its
    size invisible, wrong once it became scoped to its own project and a line of its own in the
    context meter. The cap threw away the older two-thirds of a real 26k file and kept the end,
    when the start (what the project is, how it runs) is what a cold read needs. The person
    watching the meter is the limit now, not a constant.
    """

    def test_a_large_memory_comes_back_whole(self, project):
        pm.ensure(project)
        body = "\n".join(f"fact {n}" for n in range(4000))
        pm.path_for(project).write_text(body)
        out = pm.read(project)

        # Both ends — the beginning is what was being dropped, and it is the orienting half.
        assert "fact 0" in out
        assert "fact 3999" in out

    def test_nothing_is_elided(self, project):
        pm.ensure(project)
        pm.path_for(project).write_text("x" * 30_000)
        out = pm.read(project)

        assert "earlier characters are still in" not in out
        assert len(out) == 30_000


class TestTheBlockThatReachesThePrompt:
    def test_it_names_the_file_so_he_can_add_to_it(self, project):
        pm.ensure(project)
        pm.path_for(project).write_text("the API is at :8611")
        block = pm.block(project, "Gym Tracker")
        assert ".kith/memory.md" in block
        assert "the API is at :8611" in block
        assert "Gym Tracker" in block

    def test_it_asks_him_to_keep_it_true(self, project):
        pm.ensure(project)
        pm.path_for(project).write_text("something")
        # Stale project memory is worse than none: it is confidently wrong about the code.
        assert "wrong" in pm.block(project).lower()

    def test_an_empty_project_still_gets_told_to_start_one(self, project):
        # The folder has to exist for this to be the "nothing written yet" case. It did not,
        # and the assertion passed anyway — because a missing folder and an empty one gave
        # the same answer, which is the bug this test now guards the other side of.
        project.mkdir(parents=True, exist_ok=True)

        block = pm.block(project, "Gym Tracker")

        # Silence here would mean the file only ever exists if he invents the idea himself.
        assert ".kith/memory.md" in block
        assert "write" in block.lower()

    def test_a_folder_that_has_gone_is_not_the_same_as_an_empty_one(self, project):
        """They call for opposite actions, and telling them apart is the whole point.

        A real project stayed linked to a deleted folder for a day: three thousand characters
        of project memory sat unread while every tick was told there was none and invited to
        write a fresh one — which would have buried the real file for good.
        """
        block = pm.block(project, "Gym Tracker")

        assert "not there" in block
        assert "`project` update" in block, "it has to name the call that re-links it"

    def test_a_missing_folder_does_not_raise(self, tmp_path):
        # He may be pointed at a directory that has been moved or deleted. A prompt builder
        # that throws takes the whole turn down with it.
        assert pm.read(tmp_path / "gone") == ""
        assert isinstance(pm.block(tmp_path / "gone"), str)


class TestCreatingAProjectWithAFolder:
    def test_the_directory_is_recorded_and_scaffolded(self, db, tmp_path, monkeypatch):
        from kith.infra import workspace as ws
        from kith.tools import projects as tool

        monkeypatch.setattr(ws.paths.settings, "WORKSPACE_DIR", str(tmp_path), raising=False)
        made = tool.create_project(db, {"name": "Gym Tracker", "directory": "gym-tracker"})

        assert made["directory"] == str(tmp_path / "gym-tracker")
        assert (tmp_path / "gym-tracker" / ".kith" / "memory.md").is_file()
        # And he is told where it is, so the next thing he does can be to write in it.
        assert made["memory"].endswith(".kith/memory.md")

    def test_a_project_without_files_gets_no_pretend_folder(self, db):
        from kith.tools import projects as tool

        made = tool.create_project(db, {"name": "Find a UI designer"})
        # Research and shortlists are real projects with no code. Giving them a directory
        # would put an empty folder and a memory file on disk for nothing.
        assert not made.get("directory")


class TestHisRecordsAreNoLongerInsideHisWork:
    def test_internals_live_beside_the_databases(self, tmp_path, monkeypatch):
        from kith.infra import workspace as ws

        monkeypatch.setattr(ws.paths.settings, "DATA_DIR", str(tmp_path / "data"), raising=False)
        monkeypatch.setattr(ws.paths.settings, "WORKSPACE_DIR", str(tmp_path / "work"), raising=False)
        monkeypatch.setattr(ws.paths, "_migrated", False, raising=False)

        # `.kith` inside a folder means that project's memory now, so it cannot also mean the
        # transcript of every conversation he has ever had.
        assert ws.internal() == tmp_path / "data"
        assert ".kith" not in str(ws.internal())


class TestTheStandingRules:
    """ "Working here" is an instruction, so it rides with the board instead of bidding last."""

    def _write(self, project, text):
        pm.ensure(project)
        pm.path_for(project).write_text(text)

    def test_the_section_comes_out_whole_under_an_extended_heading(self, project):
        self._write(
            project,
            "# Memory\n\n## Origin\n- started from V2\n\n"
            "## Working here — the AGENTS chain IS the instruction set\n- Read AGENTS.md first.\n\n"
            "## How to run it\n- `./dev.sh`\n",
        )
        rules = pm.standing(project)
        assert rules.startswith("## Working here — the AGENTS chain IS the instruction set")
        assert "Read AGENTS.md first." in rules
        assert "dev.sh" not in rules and "started from V2" not in rules

    def test_it_is_not_sent_twice(self, project):
        self._write(
            project, "## Working here\n- Never touch migrations/.\n\n## Gotchas\n- the port is 8040\n"
        )
        assert "Never touch migrations/." not in pm.block(project)
        assert "the port is 8040" in pm.block(project)

    def test_the_scaffold_alone_has_no_rules(self, project):
        pm.ensure(project)
        assert pm.standing(project) == ""
        assert "## Working here" in pm.block(project), "the empty heading shows him where rules go"

    def test_a_file_that_is_only_rules_leaves_no_empty_memory_block(self, project):
        self._write(project, "## Working here\n- Commit when a checker passes.\n")
        assert pm.standing(project)
        assert pm.block(project) == ""

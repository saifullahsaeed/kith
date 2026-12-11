"""What Kith produces about a project lives in the project, and travels with it.

Three complaints, one shape: "he is not updating memories consistently, I have to ask him",
"all the related data and task briefs should live in the .kith folder in the project so even
if I push, another user with Kith can work on it", and git being "totally shit".

Before this, a real project's memory file referenced `work/srs-review.md` — a path that for
anyone cloning the repository pointed at nothing, because the review was sitting in
`~/Kith/work/` on one machine. And after `base_dir` was fixed it would have gone to the
project *root* instead: his screenshots beside somebody's `src/`.

The task briefs it mirrored into `.kith/tasks/` went with the board on 2026-12-06. What is left
is the folder itself: its README, its gitignore, and `work/` and `scratch/`.
"""

from __future__ import annotations

import pytest

from kith.infra import project_files


class TestTheFolderInsideAProject:
    def test_it_is_dot_kith_in_the_project(self, tmp_path):
        assert project_files.kith_dir(tmp_path) == tmp_path / ".kith"

    def test_it_explains_itself_to_a_human(self, tmp_path):
        """A committed folder nobody can explain is a folder somebody deletes."""
        project_files.ensure(tmp_path)
        readme = (tmp_path / ".kith" / "README.md").read_text()
        assert "Kith" in readme
        assert "committed on purpose" in readme.replace("\n", " ")

    def test_the_readme_is_not_rewritten_over_an_edited_one(self, tmp_path):
        project_files.ensure(tmp_path)
        (tmp_path / ".kith" / "README.md").write_text("my own words\n")
        project_files.ensure(tmp_path)
        assert (tmp_path / ".kith" / "README.md").read_text() == "my own words\n"

    def test_the_two_folders(self, tmp_path):
        for kind in (project_files.WORK, project_files.SCRATCH):
            assert project_files.folder_for(tmp_path, kind).is_dir()

    @pytest.mark.parametrize("kind", ["wherever", "tasks"])
    def test_an_unknown_folder_is_refused(self, tmp_path, kind):
        """`tasks/` held the board's briefs, and went with the board on 2026-12-06."""
        with pytest.raises(ValueError):
            project_files.folder_for(tmp_path, kind)
        assert not (tmp_path / ".kith" / "tasks").exists()

    def test_the_readme_no_longer_promises_briefs(self, tmp_path):
        project_files.ensure(tmp_path)
        assert "tasks/" not in (tmp_path / ".kith" / "README.md").read_text()

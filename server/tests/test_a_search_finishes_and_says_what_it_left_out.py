"""Searching a real project: quickly, without the copies in it, and never a false "no matches".

One project he works on has 4.5 GB of worktree copies under `.kith` and `.claude`. A search that
walks them is slow and its first sixty hits are the same line from six copies of one file. What is
left out has to be said, though, and has to be reachable: "no matches" for something that is there
sends him looking for a better pattern.
"""

from __future__ import annotations

import subprocess
import time

import pytest

from kith.infra import executables
from kith.infra import workspace as ws

REAL_RG = executables.which("rg")

EVERYWHERE = {
    "src/app.py": "needle in the source",
    ".github/workflows/ci.yml": "needle in ci",
    ".worktrees/one/src/app.py": "needle in a copy",
    ".kith/worktrees/two/src/app.py": "needle in a copy",
    ".kith/scratch/try.py": "needle in his scratch",
    ".claude/worktrees/three/src/app.py": "needle in a copy",
    "node_modules/left-pad/index.js": "needle in a dependency",
    "reports/run.txt": "needle in a report",
}


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(ws.paths.settings, "WORKSPACE_DIR", str(tmp_path), raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name, text in EVERYWHERE.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text + "\n")
    (tmp_path / ".gitignore").write_text("node_modules/\n.kith/\nreports/*\n")
    return tmp_path


@pytest.fixture(params=["rg", "grep"])
def engine(request, monkeypatch):
    if request.param == "grep":
        monkeypatch.setattr(executables, "which", lambda name: None)
    elif not REAL_RG:
        pytest.skip("ripgrep has not been fetched here")
    return request.param


class TestSearchingText:
    def test_the_project_is_searched_and_its_copies_are_not(self, project, engine):
        out = ws.grep("needle")
        assert "src/app.py:1:needle in the source" in out
        assert "ci.yml" in out, "a dotted folder of the project's own is part of the project"
        assert "a copy" not in out
        assert "a dependency" not in out

    def test_the_projects_memory_is_found_without_being_told_where(self, project, engine):
        """`.kith` holds copies of the project, and beside them the notes he keeps about it."""
        (project / ".kith/memory.md").write_text("the build runs from packages/api\n")
        assert ".kith/memory.md" in ws.grep("packages/api")

    def test_a_glob_does_not_bring_the_copies_back(self, project, engine):
        out = ws.grep("needle", glob="*.py")
        assert "in the source" in out and "a copy" not in out and "ci.yml" not in out

    @pytest.mark.parametrize(
        ("where", "says"),
        [
            (".kith/scratch", "his scratch"),
            (".kith/worktrees/two", "a copy"),
            (".claude/worktrees/three", "a copy"),
            ("node_modules/left-pad", "a dependency"),
            ("reports/run.txt", "a report"),
        ],
    )
    def test_a_place_that_is_left_out_can_be_named(self, project, engine, where, says):
        assert says in ws.grep("needle", where)

    def test_a_match_only_in_an_ignored_file_is_not_no_matches(self, project, engine):
        (project / "src/app.py").write_text("nothing\n")
        out = ws.grep("needle in a report")
        assert "reports/run.txt" in out

    def test_nothing_anywhere_says_what_was_not_looked_in(self, project, engine):
        out = ws.grep("no such words")
        assert out.startswith("No matches")
        assert "node_modules" in out and "`path`" in out

    def test_a_pattern_that_cannot_be_read_is_not_no_matches(self, project, engine):
        assert ws.grep("needle(").startswith("The search failed")

    def test_only_so_many_are_shown_and_it_says_so(self, project, engine):
        (project / "src/many.txt").write_text("needle\n" * 500)
        out = ws.grep("needle", "src/many.txt", max_matches=10)
        assert out.count("needle") == 10 and "first 10" in out

    def test_a_search_that_runs_out_of_time_keeps_what_it_found(self, project, engine, monkeypatch, tmp_path):
        slow = tmp_path / "slow-rg"
        slow.write_text("#!/bin/sh\n[ \"$1\" = once ] && exit\necho 'src/app.py:1:needle'\nsleep 30\n")
        slow.chmod(0o755)
        # macOS checks a script the first time it runs, which can outlast the half second below.
        subprocess.run([str(slow), "once"], check=True)
        monkeypatch.setattr(executables, "which", lambda name: str(slow))
        monkeypatch.setattr(ws.files, "_SEARCH_SECONDS", 0.5)
        began = time.monotonic()
        out = ws.grep("needle")
        assert time.monotonic() - began < 5
        assert "src/app.py:1:needle" in out
        assert "narrower" in out and "a server" not in out


class TestFindingFilesByName:
    def test_the_copies_are_not_listed(self, project):
        out = ws.glob("**/*.py").splitlines()[1:]
        assert sorted(line.split("/")[-2:] for line in out) == [["scratch", "try.py"], ["src", "app.py"]]

    def test_the_copies_are_not_even_walked(self, project, monkeypatch):
        """Pruned rather than filtered after: walking 4.5 GB to throw it away was the slow part."""
        seen = []
        real = ws.files.os.walk

        def walk(*args, **kwargs):
            for here, dirs, files in real(*args, **kwargs):
                seen.append(here)
                yield here, dirs, files

        monkeypatch.setattr(ws.files.os, "walk", walk)
        ws.glob("*.py")
        assert not [one for one in seen if "worktrees" in one or "node_modules" in one]

    @pytest.mark.parametrize(
        "pattern",
        ["app.py", "*.py", "**/*.py", "src/*.py", "src/**/*.py", "src/app.py", "./src/*.py", "SRC/*.py"],
    )
    def test_the_ways_he_writes_a_pattern(self, project, pattern):
        assert "src/app.py" in ws.glob(pattern)

    @pytest.mark.parametrize("pattern", ["*.ts", "app", "src"])
    def test_what_does_not_match(self, project, pattern):
        assert ws.glob(pattern).startswith("Nothing under")

    def test_a_place_that_is_left_out_can_be_named(self, project):
        assert "try.py" in ws.glob("*.py", ".kith/scratch")
        assert "try.py" in ws.glob(".kith/scratch/*.py"), "in the pattern as well as the path"

    def test_a_link_to_nothing_is_not_an_error(self, project):
        (project / "src/gone.py").symlink_to(project / "nowhere.py")
        assert "app.py" in ws.glob("*.py")

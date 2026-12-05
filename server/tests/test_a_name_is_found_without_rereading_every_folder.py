"""Finding a file he named, without listing every folder again for each name.

`/workspace/resolve` asks, as a chat opens, which of the file names in it are real files. Each
name not found where it was written walked all of his folders: on 2026-12-06 that was ~90,000
files across 18 linked roots, 175–260 ms per name. And the walk stopped at 40,000 files, so
the roots after the big ones were never searched at all.

Now each folder's listing is remembered with the folder's (inode, mtime), and a folder is
re-read only when that changed. These tests hold the two promises that makes: it is still
exact (a new file is found, a deleted one is not), and it is cheap (unchanged folders are not
read, a batch walks once, and a stopped walk carries on next time).
"""

from __future__ import annotations

import os

import pytest

from kith.infra import permissions
from kith.infra import workspace as ws
from kith.infra.workspace import WorkspaceError, paths


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """His folder and one linked project, with nothing remembered from any other test."""
    home = tmp_path / "Kith"
    project = tmp_path / "project"
    (home / "notes").mkdir(parents=True)
    (project / "src").mkdir(parents=True)
    (home / "notes" / "plan.md").write_text("the plan")
    (project / "src" / "main.py").write_text("print()")
    monkeypatch.setattr(paths, "configured_root", lambda: home)
    monkeypatch.setattr(permissions, "linked_project_roots", lambda: (project,))
    monkeypatch.setattr(paths, "_listings", {})
    return home, project


@pytest.fixture
def reads(monkeypatch):
    """Every folder read off disk, in order."""
    seen: list[str] = []
    real = os.scandir

    def counting(path=".", *args, **kwargs):
        seen.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(paths.os, "scandir", counting)
    return seen


class TestItIsStillExact:
    def test_a_file_written_after_a_search_is_found_by_the_next_one(self, workspace):
        """The case that matters most: he writes a file and names it in the same reply."""
        home, _ = workspace
        with pytest.raises(WorkspaceError):
            ws.locate("report.md")
        (home / "notes" / "report.md").write_text("new")
        assert ws.locate("report.md") == str(home / "notes" / "report.md")

    def test_a_deleted_file_is_not_found_from_memory(self, workspace):
        home, _ = workspace
        assert ws.locate("plan.md") == str(home / "notes" / "plan.md")
        (home / "notes" / "plan.md").unlink()
        with pytest.raises(WorkspaceError):
            ws.locate("plan.md")

    def test_a_new_folder_is_searched(self, workspace):
        _, project = workspace
        ws.locate("main.py")
        (project / "docs").mkdir()
        (project / "docs" / "guide.md").write_text("read me")
        assert ws.locate("guide.md") == str(project / "docs" / "guide.md")


class TestItIsCheap:
    def test_a_second_search_reads_no_folder_that_has_not_changed(self, workspace, reads):
        with pytest.raises(WorkspaceError):
            ws.locate("missing-one.md")
        assert reads, "the first search had to read the folders"
        reads.clear()
        with pytest.raises(WorkspaceError):
            ws.locate("missing-two.md")
        assert reads == []

    def test_only_the_folder_that_changed_is_read_again(self, workspace, reads):
        home, _ = workspace
        ws.locate("main.py")
        reads.clear()
        (home / "notes" / "extra.md").write_text("x")
        ws.locate("main.py")
        assert reads == [str(home / "notes")]

    def test_a_batch_reads_and_checks_each_folder_once(self, workspace, reads, monkeypatch):
        """`/workspace/resolve` asks about every name in a chat together. Four names that need
        a search used to mean four walks; now they share one, cold or warm."""
        checked: list[str] = []
        real = getattr(paths, "_listing", None)
        if real is not None:
            monkeypatch.setattr(paths, "_listing", lambda folder: checked.append(folder) or real(folder))
        with ws.one_look():
            for name in ("a.md", "b.md", "c.md", "main.py"):
                try:
                    ws.locate(name)
                except WorkspaceError:
                    pass
        assert reads, "a cold batch reads the folders once"
        assert len(reads) == len(set(reads))
        assert len(checked) == len(set(checked))

    def test_a_walk_stopped_by_the_limit_carries_on_next_time(self, workspace, monkeypatch):
        """The limit used to cut the same walk at the same place every time, so a file in a
        root past it was never found. Now only files read off disk count against it."""
        home, project = workspace
        for index in range(30):
            (home / "notes" / f"filler-{index}.md").write_text("")
        monkeypatch.setattr(paths, "_LOOKUP_LIMIT", 10)
        with pytest.raises(WorkspaceError):
            ws.locate("main.py")
        assert ws.locate("main.py") == str(project / "src" / "main.py")


class TestTheRoute:
    def test_resolve_answers_a_batch(self, workspace):
        from apiflask import APIFlask

        from kith.api.routes import api

        home, project = workspace
        app = APIFlask(__name__)
        app.register_blueprint(api, url_prefix="/api")
        reply = app.test_client().post(
            "/api/workspace/resolve", json={"paths": ["plan.md", "main.py", "nowhere.md"]}
        )
        resolved = reply.get_json()["resolved"]
        assert resolved["plan.md"]["path"] == str(home / "notes" / "plan.md")
        assert resolved["main.py"]["path"] == str(project / "src" / "main.py")
        assert resolved["nowhere.md"]["openable"] is False

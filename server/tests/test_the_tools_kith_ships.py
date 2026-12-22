"""ripgrep comes with Kith, instead of being whatever the machine happens to have.

Over two days on a Mac without it, one search of a real project took 0.48 s with ripgrep and had
not finished after 40 s with the `grep` Kith fell back to; five agents' searches hit the 60 s limit,
and all five times he typed `rg` in his own shell it was "command not found".

What is checked here: a copy he ships is found when the machine has none and never in place of one
it does have, `rg` works in the commands he runs, and the script that fetches it puts nothing on
disk that is not the pinned release.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import tarfile
from pathlib import Path

import pytest

from kith import settings
from kith.infra import executables
from kith.infra import workspace as ws

SERVER = Path(__file__).resolve().parent.parent


@pytest.fixture
def shipped(monkeypatch, tmp_path):
    """A `bin/` with one program in it that no machine has."""
    folder = tmp_path / "shipped bin"
    folder.mkdir()
    monkeypatch.setattr(settings, "BUNDLED_BIN_DIR", folder)
    executables.forget()
    _program(folder / "kith-only-tool", "from the box")
    yield folder
    executables.forget()


def _program(path: Path, says: str) -> None:
    path.write_text(f"#!/bin/sh\necho '{says}'\n")
    path.chmod(0o755)


class TestFindingIt:
    def test_it_is_found_when_the_machine_has_none(self, shipped):
        assert executables.which("kith-only-tool") == str(shipped / "kith-only-tool")

    def test_the_persons_own_copy_wins(self, shipped, monkeypatch, tmp_path):
        own = tmp_path / "own"
        own.mkdir()
        _program(own / "kith-only-tool", "theirs")
        monkeypatch.setenv("PATH", f"{own}{os.pathsep}{os.environ['PATH']}")
        executables.forget()
        assert executables.which("kith-only-tool") == str(own / "kith-only-tool")

    def test_a_checkout_that_never_fetched_it_still_works(self, monkeypatch, tmp_path):
        monkeypatch.setattr(settings, "BUNDLED_BIN_DIR", tmp_path / "nothing here")
        executables.forget()
        assert executables.which("git")
        assert str(tmp_path) not in executables.search_path()
        executables.forget()


class TestInTheCommandsHeRuns:
    def test_a_command_can_name_it(self, shipped):
        result = ws.run_command("kith-only-tool")
        assert (result.exit_code, result.output.strip()) == (0, "from the box")

    def test_it_never_hides_a_program_of_theirs(self, shipped):
        _program(shipped / "git", "the wrong git")
        assert "wrong" not in ws.run_command("git --version").output

    def test_a_terminal_of_his_can_name_it_and_the_persons_is_left_alone(self, shipped):
        from kith.engine.run import terminals

        assert terminals._environment("/bin/zsh", his=True)["PATH"].endswith(str(shipped))
        assert str(shipped) not in terminals._environment("/bin/zsh", his=False)["PATH"]

    def test_a_background_command_can_name_it(self, shipped):
        """A second door to the same shell, which builds its own environment."""
        import time

        from kith.engine.run.processes import processes

        processes.start("kith-only-tool", "uses-the-tool")
        for _ in range(50):
            if "from the box" in processes.full_output("uses-the-tool"):
                return
            time.sleep(0.1)
        raise AssertionError(processes.full_output("uses-the-tool"))


# ── the script that fetches it ────────────────────────────────────────────────


@pytest.fixture(scope="module")
def fetch_tools():
    spec = importlib.util.spec_from_file_location("fetch_tools", SERVER / "scripts" / "fetch_tools.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _release(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


class TestFetchingIt:
    @pytest.fixture
    def release(self, fetch_tools, monkeypatch):
        """A made-up release for this machine, pinned the way the real one is."""
        data = _release(
            {
                "ripgrep-x/rg": b"#!/bin/sh\necho ripgrep 1.2.3\n",
                "ripgrep-x/LICENSE-MIT": b"MIT",
                "ripgrep-x/../../escaped": b"no",
            }
        )
        monkeypatch.setattr(fetch_tools, "VERSION", "1.2.3")
        monkeypatch.setattr(fetch_tools, "target", lambda: "here")
        monkeypatch.setattr(fetch_tools, "SHA256", {"here": hashlib.sha256(data).hexdigest()})
        monkeypatch.setattr(fetch_tools, "download", lambda url: data)
        return data

    def test_the_program_and_its_licence_arrive(self, fetch_tools, release, tmp_path):
        assert fetch_tools.fetch(tmp_path / "bin")
        assert os.access(tmp_path / "bin" / "rg", os.X_OK)
        assert (tmp_path / "bin" / "ripgrep-LICENSE").read_text() == "MIT"
        assert sorted(p.name for p in tmp_path.rglob("*")) == ["bin", "rg", "ripgrep-LICENSE"]

    def test_a_download_that_is_not_the_pinned_one_is_refused(
        self, fetch_tools, release, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(fetch_tools, "download", lambda url: release + b"!")
        with pytest.raises(SystemExit, match="checksum"):
            fetch_tools.fetch(tmp_path / "bin")
        assert not (tmp_path / "bin" / "rg").exists()

    def test_it_is_not_fetched_twice(self, fetch_tools, release, monkeypatch, tmp_path):
        fetch_tools.fetch(tmp_path / "bin")
        monkeypatch.setattr(fetch_tools, "download", lambda url: pytest.fail("fetched again"))
        assert not fetch_tools.fetch(tmp_path / "bin")

    def test_an_older_one_is_replaced(self, fetch_tools, release, tmp_path):
        (tmp_path / "bin").mkdir()
        _program(tmp_path / "bin" / "rg", "ripgrep 1.0.0")
        assert fetch_tools.fetch(tmp_path / "bin")
        assert "1.2.3" in (tmp_path / "bin" / "rg").read_text()

    def test_every_machine_kith_runs_on_is_pinned(self, fetch_tools):
        assert set(fetch_tools.SHA256) >= {
            "aarch64-apple-darwin",
            "x86_64-apple-darwin",
            "x86_64-unknown-linux-musl",
            "aarch64-unknown-linux-musl",
        }
        assert fetch_tools.target() in fetch_tools.SHA256


class TestThePackagedCopy:
    def test_the_frozen_server_carries_it(self):
        """The build must stop without it: a server that starts and searches slowly is a fault
        nobody would connect to the build."""
        spec = (SERVER / "kith-server.spec").read_text()
        assert 'HERE / "bin" / "rg"' in spec
        assert "raise SystemExit" in spec.split("RIPGREP", 1)[1]

    def test_the_freeze_fetches_it_first(self):
        import json

        freeze = json.loads((SERVER.parent / "desktop" / "package.json").read_text())["scripts"]["freeze"]
        assert freeze.index("fetch_tools.py") < freeze.index("kith-server.spec")

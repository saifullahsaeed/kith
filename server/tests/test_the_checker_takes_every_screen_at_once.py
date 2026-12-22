"""Checking twelve screens is one command, and takes about as long as three.

The checker took one file, so a canvas of twelve was a shell loop: 105 of them over two days, 42
minutes, a third of all the time his tools took. The same twelve files took 22 s one after another
and 6 s four at a time, with the same results.

Handed one file it says exactly what it always did; that report is covered by
`test_check_design_reads_the_canvas`.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from kith import settings

SCRIPT = Path(settings.BUNDLED_SKILLS_DIR) / "designing-a-screen" / "scripts" / "check_design.py"

CLEAN = "system   Kith\nlayout   ok\nheight   900px at 1440\nshot     /shots/{name}-1440.png\nnext     look at it\n"
FAULTY = "system   Kith\nlayout   ok\ncontrast 1 — p 3.1:1\nshot     /shots/{name}-1440.png\n"


@pytest.fixture(scope="module")
def checker():
    spec = importlib.util.spec_from_file_location("check_design_many", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _files(tmp_path: Path, *names: str) -> list[Path]:
    made = [tmp_path / name for name in names]
    for one in made:
        one.parent.mkdir(parents=True, exist_ok=True)
        one.write_text("<p>x</p>")
    return made


def _one(path: Path, shots: Path) -> tuple[int, str]:
    faulty = "bad" in path.name
    return (1 if faulty else 0), (FAULTY if faulty else CLEAN).format(name=path.stem)


class TestTheReport:
    def test_a_clean_screen_is_one_line_with_its_pictures(self, checker, tmp_path, capsys):
        assert checker.check_all(_files(tmp_path, "a.dc.html", "b.dc.html"), _one) == 0
        lines = capsys.readouterr().out.splitlines()
        assert [line.split()[0] for line in lines[:2]] == ["ok", "ok"]
        assert "a.dc.html" in lines[0] and "/shots/a.dc-1440.png" in lines[0]

    def test_a_faulty_one_says_what_is_wrong_and_nothing_that_is_not(self, checker, tmp_path, capsys):
        files = _files(tmp_path, "a.dc.html", "bad.dc.html", "c.dc.html")
        assert checker.check_all(files, _one) == 1
        out = capsys.readouterr().out
        assert "contrast 1 — p 3.1:1" in out and "/shots/bad.dc-1440.png" in out
        assert "layout" not in out, "a row that is fine is not worth reading twelve times"
        assert "1 of 3" in out

    def test_they_are_in_the_order_they_were_given(self, checker, tmp_path, capsys):
        files = _files(tmp_path, *(f"s{n}.dc.html" for n in range(8)))

        def later_ones_finish_first(path, shots):
            time.sleep(0.02 * (8 - int(path.name[1])))
            return _one(path, shots)

        checker.check_all(files, later_ones_finish_first)
        out = capsys.readouterr().out
        assert sorted(range(8), key=lambda n: out.index(f"s{n}.dc.html")) == list(range(8))

    def test_what_is_owed_after_a_clean_run_is_still_said_once(self, checker, tmp_path, capsys):
        checker.check_all(_files(tmp_path, "a.dc.html", "b.dc.html"), _one)
        assert capsys.readouterr().out.count("which is not the same as right") == 1

    def test_one_that_breaks_the_checker_does_not_lose_the_rest(self, checker, tmp_path, capsys):
        def breaks(path, shots):
            return (1, "Traceback: no browser") if "bad" in path.name else _one(path, shots)

        assert checker.check_all(_files(tmp_path, "bad.dc.html", "b.dc.html"), breaks) == 1
        out = capsys.readouterr().out
        assert "no browser" in out and "b.dc.html" in out

    def test_what_stops_every_one_of_them_is_said_once(self, checker, tmp_path, capsys):
        """A browser that is not installed is one thing to fix, not twelve screens to."""
        files = _files(tmp_path, *(f"s{n}.dc.html" for n in range(12)))
        assert checker.check_all(files, lambda path, shots: (1, "the runtime is not built here\n")) == 1
        out = capsys.readouterr().out
        assert out.count("not built here") == 1
        assert "need fixing" not in out and "12 of 12 could not be checked" in out


class TestHowTheyRun:
    def test_several_at_once_and_never_more_than_a_few(self, checker, tmp_path):
        running, most, lock = [0], [0], threading.Lock()

        def counted(path, shots):
            with lock:
                running[0] += 1
                most[0] = max(most[0], running[0])
            time.sleep(0.05)
            with lock:
                running[0] -= 1
            return _one(path, shots)

        checker.check_all(_files(tmp_path, *(f"s{n}.html" for n in range(12))), counted)
        assert 2 <= most[0] <= checker.AT_ONCE

    def test_two_screens_of_one_name_do_not_share_a_picture(self, checker, tmp_path):
        seen = {}

        def noted(path, shots):
            seen[path] = shots
            return _one(path, shots)

        one, two, other = _files(tmp_path, "app/home.dc.html", "site/home.dc.html", "site/about.dc.html")
        checker.check_all([one, two, other], noted)
        assert seen[one] != seen[two]
        assert seen[other] == checker.SHOTS


class TestTheCommand:
    def test_a_file_that_is_not_there_is_named_before_anything_runs(self, tmp_path):
        there = _files(tmp_path, "a.html")[0]
        done = subprocess.run(
            [sys.executable, str(SCRIPT), str(there), str(tmp_path / "gone.html")],
            capture_output=True,
            text=True,
        )
        assert done.returncode != 0 and "gone.html" in done.stderr

    def test_two_real_screens(self, tmp_path):
        pytest.importorskip("playwright.sync_api")
        good, bad = _files(tmp_path, "good.html", "bad.html")
        good.write_text('<main style="padding:16px;background:#fff"><p>Hello there</p></main>')
        bad.write_text('<p style="padding:13px;color:#cccccc;background:#ffffff">Hello there</p>')
        done = subprocess.run(
            [sys.executable, str(SCRIPT), str(good), str(bad)],
            capture_output=True,
            text=True,
            timeout=60,
            env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "KITH_SCRATCH": str(tmp_path / "shots")},
        )
        if "Executable doesn't exist" in done.stdout + done.stderr:
            pytest.skip("no browser for playwright here")
        assert done.returncode == 1
        assert "bad.html" in done.stdout and "contrast" in done.stdout, done.stdout + done.stderr
        assert (tmp_path / "shots" / "good-1200.png").is_file()

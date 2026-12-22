"""`paths: ["app.py:120-220", "models.py:40-90"]` — different parts of different files, one round.

`offset` and `limit` window every file of a batch alike, so two parts of two files could not be asked
for together. Over two days he read a range and then another one 123 times, 97 of them in another
file: a round each, twelve minutes of the model's time.

The lines are said in the path, so everything that keeps track of what he has read — which files the
conversation has touched and how much of them, which lines the turn already holds, the rules of the
folder — has to see the file and not the spelling.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kith import tools
from kith.domain.tooling import file_and_lines
from kith.infra import workspace
from kith.kernel import session_context
from kith.services import touched
from kith.services.turn import coverage
from kith.tools import computer


@pytest.fixture
def root(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(workspace.paths, "configured_root", lambda: tmp_path)
    for name in ("a.py", "b.py"):
        (tmp_path / name).write_text("\n".join(f"{name} line {n} " + "x" * 20 for n in range(1, 301)))
    return tmp_path


def _lines(text: str) -> list[int]:
    return [int(one.split("\t")[0]) for one in text.splitlines() if "\t" in one]


@pytest.mark.parametrize(
    ("said", "means"),
    [
        ("a.py", ("a.py", None, None)),
        ("a.py:120-220", ("a.py", 120, 101)),
        ("a.py:120-", ("a.py", 120, None)),
        ("a.py:120", ("a.py", 120, None)),
        ("a.py:120–220", ("a.py", 120, 101)),
        ("a.py:220-120", ("a.py", 120, 101)),
        ("a.py:0-10", ("a.py", 1, 10)),
        ("/x/y z/a.py:7-7", ("/x/y z/a.py", 7, 1)),
        ("notes: 12", ("notes: 12", None, None)),
        (":12", (":12", None, None)),
        ("a.py:12-20-30", ("a.py:12-20-30", None, None)),
    ],
)
def test_how_the_lines_are_written(said, means):
    assert file_and_lines(said) == means


class TestReading:
    def test_each_file_gets_its_own_part(self, root):
        out = computer.read_file(root / "agent.db", {"paths": ["a.py:10-12", "b.py:200-201"]})
        first, second = out.split("===== b.py:200-201 =====")
        assert _lines(first) == [10, 11, 12] and _lines(second) == [200, 201]

    def test_two_parts_of_one_file(self, root):
        out = computer.read_file(root / "agent.db", {"paths": ["a.py:1-2", "a.py:290-"]})
        assert _lines(out) == [1, 2, *range(290, 301)]

    def test_the_files_own_lines_win_and_the_rest_use_the_shared_ones(self, root):
        out = computer.read_file(
            root / "agent.db", {"paths": ["a.py:10-12", "b.py"], "offset": 5, "limit": 2}
        )
        assert _lines(out) == [10, 11, 12, 5, 6]

    def test_a_file_really_called_that_is_opened(self, root):
        (root / "log:12").write_text("the real one")
        assert "the real one" in computer.read_file(root / "agent.db", {"paths": ["log:12"]})

    def test_lines_past_the_end_say_how_long_it_is(self, root):
        out = computer.read_file(root / "agent.db", {"paths": ["a.py:900-950"]})
        assert "300 lines" in out

    def test_a_part_that_stops_early_says_how_to_ask_for_more_in_a_batch(self, root):
        assert "`a.py:13-`" in computer.read_file(root / "agent.db", {"paths": ["a.py:10-12"]})


class TestWhatKeepsTrackOfIt:
    def test_the_files_are_the_ones_touched_each_with_what_was_seen_of_it(self, root, db):
        (root / "short.md").write_text("one\ntwo")
        with session_context.working_in("conv1"):
            tools.run_tool("read_file", {"paths": ["a.py:10-12", "short.md", "b.py:290-"]}, db)
        seen = {Path(row["path"]).name: row["extent"] for row in touched.seen(db, "conv1")}
        assert seen == {"a.py": "10-12 of 300", "short.md": "", "b.py": "290-300 of 300"}

    def test_lines_he_already_has_are_left_out(self, root):
        def call(paths):
            return {
                "role": "assistant",
                "tool_calls": [
                    {"function": {"name": "read_file", "arguments": json.dumps({"paths": paths})}}
                ],
            }

        def result(paths):
            return json.dumps({"ok": True, "result": computer.read_file(root / "agent.db", {"paths": paths})})

        convo = [
            call(["a.py:1-100", "b.py:1-10"]),
            {"role": "tool", "tool_name": "read_file", "content": result(["a.py:1-100", "b.py:1-10"])},
            call(["a.py:50-90"]),
        ]
        shorter = coverage.reduced(convo, "read_file", result(["a.py:50-90"]))
        assert shorter and "lines 50-90 unchanged" in shorter and "x" * 20 not in shorter

    def test_the_folders_rules_still_come_with_it(self, root, db):
        (root / "app").mkdir()
        (root / "app" / "AGENTS.md").write_text("Tabs, never spaces.")
        (root / "app" / "c.py").write_text("one\ntwo\nthree")
        with session_context.working_in("conv1"):
            assert "Tabs, never spaces." in str(tools.run_tool("read_file", {"paths": ["app/c.py:2-3"]}, db))

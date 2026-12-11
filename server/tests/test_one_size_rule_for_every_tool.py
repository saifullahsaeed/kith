"""One size rule for what every tool hands back, applied once, losing nothing.

There were four. `shell` kept 30,000 characters (10,000 if the command failed) and saved the rest;
`grep`, `git diff`, a fetched page, a glob and the rest kept the first 8,000 and threw the remainder
away, with nothing to say where it went; `read_file` paged at 400 lines. Claude Code keeps about
30,000 characters of a command and saves the rest; OpenCode keeps 2,000 lines or 50 KiB of *any*
tool and saves the rest. Measured 2026-12-04, his own `git diff` and `grep` results were being cut
at 8,000 while OpenCode, running the same model, saw them whole.

So: up to 50 KiB of text (51,200 characters) arrives whole, from any tool, success or failure.
Past that he gets the start and — unlike OpenCode, which keeps only the start — the end, where a
build's error and a test run's count are, with the whole output saved to a file he can read. It is
applied in `run_tool`, the one door every built-in, plugin and MCP result comes through, and before
the result is recorded, so the window, the transcript and a replay all hold the same thing.

Characters, not lines: what a result costs is its size, and a line count on top of it bought
nothing but a second way to be cut. `read_file` is the exception, and not a loophole — it pages
itself and says where the next page starts, so a several-file read keeps every file.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from kith.infra import workspace
from kith.infra.workspace import WorkspaceError
from kith.kernel import session_context
from kith.tools import output, registry, run_tool
from kith.tools.registry import Tool

LIMIT = output.INLINE_CHARS


def _saved_at(shown: str) -> Path:
    found = re.search(r"the whole output is in (\S+?)\]", shown)
    assert found, f"the result does not say where the rest is: {shown[-300:]!r}"
    return Path(found.group(1))


@pytest.fixture
def a_tool(monkeypatch):
    """A tool that returns — or raises — whatever the test hands it, run through `run_tool`."""

    def run(value=None, *, raises: Exception | None = None) -> dict:
        def handler(path, args):
            if raises is not None:
                raise raises
            return value

        monkeypatch.setitem(
            registry._REGISTRY, "spew", Tool("spew", "returns what it is given", {}, (), handler)
        )
        with session_context.working_in("c-size"):
            return run_tool("spew", {}, Path("."))

    return run


class TestUpToFiftyKibArrivesWhole:
    def test_from_any_tool(self, a_tool):
        text = "START" + "x" * (LIMIT - 10) + "END"

        assert a_tool(text)["result"] == text

    def test_a_failure_too(self, a_tool):
        message = "START" + "x" * 40_000 + "the real cause"

        answer = a_tool(raises=WorkspaceError(message))

        assert answer["ok"] is False
        assert "START" in answer["error"] and "the real cause" in answer["error"]
        assert "the whole output is in" not in answer["error"]


class TestPastItNothingIsLost:
    @pytest.fixture
    def long(self, a_tool):
        self.text = "START" + "\n".join(f"line {i}" for i in range(40_000)) + "\nEND"
        return a_tool(self.text)["result"]

    def test_the_start_and_the_end_both_arrive(self, long):
        assert "START" in long and long.rstrip().endswith("END")

    def test_what_arrives_is_within_the_rule(self, long):
        assert len(long) <= LIMIT

    def test_the_whole_of_it_is_in_the_file_it_names(self, long):
        assert _saved_at(long).read_text() == self.text

    def test_a_long_field_is_fitted_and_the_rest_of_the_result_kept(self, a_tool):
        answer = a_tool({"exitCode": 1, "output": "x" * 200_000 + "Error: the real cause"})

        assert answer["result"]["exitCode"] == 1
        assert "Error: the real cause" in answer["result"]["output"]
        assert len(answer["result"]["output"]) <= LIMIT

    def test_a_long_failure_keeps_its_ending(self, a_tool):
        answer = a_tool(raises=WorkspaceError("BANNER\n" + "noise\n" * 30_000 + "Error: the real cause"))

        assert "BANNER" in answer["error"] and "Error: the real cause" in answer["error"]
        assert "noise" * 1 in _saved_at(answer["error"]).read_text()


class TestWhatTheRuleLeavesAlone:
    def test_a_picture_is_the_loops_to_deliver(self, a_tool):
        """A data URI becomes an image part in the loop (`agent_loop._images_from`) and is never
        sent as text. Cutting it here would deliver half a picture."""
        picture = "data:image/png;base64," + "A" * 300_000

        assert a_tool({"path": "x.png", "image": picture})["result"]["image"] == picture

    def test_fitting_twice_changes_nothing(self, a_tool):
        """`shell` fits its own output and `run_tool` fits again; a retired name runs the new
        tool through `run_tool` twice. The bytes have to settle, or a replay would not match."""
        once = a_tool("START" + "x" * 200_000 + "END")

        with session_context.working_in("c-size"):
            assert output.fit(once, "spew") == once

    def test_several_files_read_together_all_arrive(self, never_the_real_workspace):
        """`read_file` pages each file itself and says where the next page starts. Cutting the
        joined result would hide the middle files and punish the batching that saves a round."""
        root = Path(never_the_real_workspace)
        names = []
        for i in range(4):
            name = f"part{i}.txt"
            (root / name).write_text("\n".join(f"file {i} line {n} " + "y" * 30 for n in range(300)))
            names.append(name)

        with session_context.working_in("c-size"):
            answer = run_tool("read_file", {"paths": names}, Path("."))

        text = answer["result"]
        assert len(text) > LIMIT, "the fixture has to be bigger than the rule to prove anything"
        for i in range(4):
            assert f"file {i} line 299" in text
        assert "the whole output is in" not in text


class TestTheShellIsUnderTheSameRule:
    def test_forty_five_thousand_characters_arrive_whole(self):
        out = run_tool(
            "shell", {"command": "python3 -c \"print('FIRST' + 'x' * 45000 + 'LAST')\""}, Path(".")
        )

        assert out["result"]["exitCode"] == 0
        assert "FIRST" in out["result"]["output"] and "LAST" in out["result"]["output"]
        assert "outputFile" not in out["result"]

    def test_so_does_a_failure_of_forty_thousand(self):
        script = "import sys; print('FIRST' + 'x' * 40000); sys.stderr.write('the real cause'); sys.exit(2)"
        out = run_tool("shell", {"command": f'python3 -c "{script}"'}, Path("."))

        assert out["result"]["exitCode"] == 2
        assert "FIRST" in out["result"]["output"] and "the real cause" in out["result"]["output"]
        assert "outputFile" not in out["result"]

    def test_nothing_under_the_tools_cuts_first(self):
        """The 8,000-character clip under `grep`, `git diff` and the rest is gone: a cut made
        there is made before anything could save the remainder."""
        result = workspace.run_command("python3 -c \"print('x' * 20000)\"")

        assert len(result.output.strip()) == 20_000

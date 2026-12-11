"""An aged-out tool result is spilled to a file, not thrown away.

The compactor evicts old tool results to stay in budget. Truncating them loses the tail,
so the model re-runs the tool and pays for the same output twice. Instead the full result
is written where `read_file` can reach it and the stub points at the path — the field's
"offload to disk, keep a path" pattern (Anthropic context-editing, Cursor file-backed
outputs).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from kith.infra import workspace
from kith.services import agent_loop, offload, tuning
from kith.services.turn import frozen


class TestSpillingToDisk:
    def test_a_saved_result_reads_back_whole(self, tmp_path, monkeypatch):
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))
        body = "R" * 5000

        path = offload.save("conv1", "web_search", body)

        assert Path(path).read_text() == body

    def test_the_file_lives_inside_the_workspace_so_a_read_is_never_gated(self, tmp_path, monkeypatch):
        # Outside the root every read prompts; the whole point is that this one never does.
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))

        path = Path(offload.save("conv1", "shell", "x" * 3000))

        assert str(path).startswith(str(tmp_path))


class TestHowLongASpillIsKept:
    """A week, like OpenCode's tool output — not one turn.

    It was cleared at the start of the chat's next turn, on the grounds that a past turn's tool
    results never re-enter the prompt. They do now: `conversations.full_messages` replays them,
    so "the whole output is in <path>" came back next turn pointing at a deleted file. Saved
    outputs are git-ignored (`.kith/.gitignore`), so keeping them costs only disk, and a week of
    them is pruned — across every chat, so one nobody opens again is cleaned up too.
    """

    def test_the_next_turn_starting_keeps_what_the_last_one_saved(self, tmp_path, monkeypatch):
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))
        path = Path(offload.save("conv1", "shell", "x" * 3000))

        frozen._spill_for("conv1")

        assert path.exists()

    def test_a_week_old_one_is_removed_when_any_turn_starts(self, tmp_path, monkeypatch):
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))
        mine = Path(offload.save("conv1", "shell", "old " * 1000))
        theirs = Path(offload.save("another-chat", "grep", "old too " * 1000))
        fresh = Path(offload.save("conv1", "shell", "new " * 1000))
        eight_days_ago = time.time() - 8 * 24 * 3600
        for old_one in (mine, theirs):
            os.utime(old_one, (eight_days_ago, eight_days_ago))

        frozen._spill_for("conv1")

        assert not mine.exists() and not theirs.exists()
        assert fresh.exists()


class TestTheStubPointsAtTheFile:
    def _convo(self):
        # Bodies over the 4,000-char floor for `live_tool_chars`, so the oldest is genuinely
        # pushed out of the live window rather than merely eligible.
        big = "R" * 2500
        return [
            {"role": "system", "content": "persona"},
            {"role": "tool", "tool_name": "web_search", "content": big},  # oldest — evicted
            {"role": "tool", "tool_name": "read_file", "content": big},  # newest — kept whole
        ]

    def test_an_evicted_result_names_its_offloaded_path(self):
        tuning.apply({"live_tool_chars": 4000, "keep_full_tool_results": 1, "tool_stub_chars": 100})
        convo = self._convo()
        saved: list = []

        def fake_offload(name, content):
            saved.append((name, content))
            return f"/ws/.kith/offload/{name}.txt"

        agent_loop._compact_tool_history(convo, fake_offload)

        assert saved == [("web_search", "R" * 2500)]
        assert "/ws/.kith/offload/web_search.txt" in convo[1]["content"]
        assert "read_file" in convo[1]["content"].lower()

    def test_without_an_offloader_it_still_just_trims(self):
        # Backward-compatible: the old truncate-in-place path is unchanged when nobody offloads.
        tuning.apply({"live_tool_chars": 4000, "keep_full_tool_results": 1, "tool_stub_chars": 100})
        convo = self._convo()

        agent_loop._compact_tool_history(convo)

        assert convo[1]["content"].startswith("R" * 100)
        assert "trimmed to save room" in convo[1]["content"]

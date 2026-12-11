"""Every door a large thing can walk through, and what stands in it.

Three were found the hard way in one night — a picture sent twice and never dropped, the
`content` argument of a write, and the arguments of an edit — each costing millions of
tokens before anyone looked. This is the sweep that asks the question of every tool at once,
plus the two answers that turned out to be wrong.

The bar is the one that matters: *justifiable* cost. Waste is worth removing for nothing.
A bound that costs quality has to earn it, and `fetch_url` below is the case where a bound
was in the wrong place and cost everything while saving nothing.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import kith.tools  # noqa: F401  — importing registers every tool
from kith import settings
from kith.infra import workspace as sandbox
from kith.services import skills
from kith.tools import host, output, registry, run_tool
from kith.tools.registry import Tool


def _shipped_skills() -> list[str]:
    """The skills in this checkout, read off the folder rather than through the service.

    Deliberately not `skills.installed()`: that reads live state, and this is evaluated at
    collection time when no fixture has redirected anything yet. Reading the directory that
    ships is both the honest subject and the only stable one.
    """
    place = settings.BUNDLED_SKILLS_DIR
    if not place.is_dir():
        return []
    return [
        one.name
        for one in place.iterdir()
        if one.is_dir() and not one.name.startswith(".") and (one / skills.MANIFEST).is_file()
    ]


class TestNothingReturnsWithoutABound:
    """A handler that can return arbitrary bytes cannot fill a turn.

    This was a sweep: every handler's source scanned for a cap of its own, because each tool had
    to bound itself and one that forgot could return a megabyte. Since 2026-12-04 the bound is one
    rule at the door every result comes through — `run_tool`, via `tools.output` — so it is asked
    once, of the door, and the per-tool caps the sweep looked for are gone. `read_file` is the one
    tool the rule leaves to itself, because it pages and says where the next page starts.
    """

    @pytest.fixture
    def flood(self, monkeypatch):
        monkeypatch.setitem(
            registry._REGISTRY,
            "flood",
            Tool("flood", "returns two megabytes", {}, (), lambda path, args: "x" * 2_000_000),
        )

    def test_a_tool_that_returns_too_much_comes_back_bounded(self, flood):
        answer = run_tool("flood", {}, Path("."))

        assert len(json.dumps(answer)) < output.INLINE_CHARS + 1_000

    def test_the_loop_reaches_tools_through_that_door(self, flood):
        """The tool host the loop is given — a host calling handlers directly would skip the rule."""
        answer = host(Path(".")).run("flood", {})

        assert len(json.dumps(answer)) < output.INLINE_CHARS + 1_000

    def test_a_huge_file_is_read_a_page_at_a_time(self, never_the_real_workspace):
        (Path(never_the_real_workspace) / "huge.txt").write_text("\n".join("y" * 80 for _ in range(50_000)))

        answer = run_tool("read_file", {"path": "huge.txt"}, Path("."))

        assert len(answer["result"]) < output.INLINE_CHARS
        assert "offset=" in answer["result"], "a page has to say where the next one starts"


class TestFetchingAPage:
    """The bound was in the wrong place, and it cost everything while saving nothing.

    `fetch_url` went through `run_command`, which clips output at 8,000 characters — so the
    *HTML* was cut at 8,000 bytes and only then converted to prose. On a modern page that is
    the middle of `<head>`. Measured: the Wikipedia article on prompt engineering, 470,144
    characters of markup, came back as 114 — its title and half a `<link>` tag.
    """

    def test_the_head_is_stripped_even_when_it_is_enormous(self):
        head = "<head>" + ('<link rel="dns-prefetch" href="//x">' * 400) + "</head>"
        markup = f"<html>{head}<body><p>The actual article text.</p></body></html>"
        assert len(head) > 8_000, "the fixture has to be bigger than the old clip to prove anything"

        text = sandbox.web._html_to_text(markup)

        assert "The actual article text." in text
        assert "dns-prefetch" not in text

    def test_the_prose_is_what_gets_clipped_not_the_markup(self):
        """A page of mostly markup should still yield a full budget of words."""
        body = " ".join(f"sentence number {n} of the article." for n in range(4_000))
        markup = f"<html><head>{'<meta>' * 3_000}</head><body><p>{body}</p></body></html>"

        text = sandbox.web._html_to_text(markup)

        # The old behaviour returned a few dozen characters here; then 8,000, the clip that was
        # under every command. Nothing here cuts now — the rule at `run_tool` decides.
        assert len(text) > 100_000
        assert "sentence number 1 of the article." in text

    def test_a_page_smaller_than_the_budget_arrives_whole(self):
        text = sandbox.web._html_to_text("<html><body><h1>Short</h1><p>All of it.</p></body></html>")
        assert "Short" in text and "All of it." in text
        assert "truncated" not in text

    def test_the_download_is_still_bounded(self):
        """Not context — bandwidth and parsing time. Fetching a 4GB file to throw it away is
        still a bad afternoon."""
        source = inspect.getsource(sandbox.fetch_url)
        assert "--max-filesize" in source
        assert sandbox.web._MAX_FETCH_BYTES > 0

    def test_a_commands_output_reaches_the_model_bounded(self):
        """Nothing under `shell` cuts any more — a cut down there was made before anything could
        save the rest. The one rule at `run_tool` bounds it, and saves what it leaves out."""
        answer = run_tool("shell", {"command": "printf 'x%.0s' $(seq 1 200000)"}, Path("."))

        assert len(answer["result"]["output"]) <= output.INLINE_CHARS
        assert answer["result"]["outputFile"]

    def test_a_command_is_still_permission_checked(self):
        """`_capture` holds the gate now. If the split had left it behind, every shell call
        would run unchecked and nothing would say so."""
        assert "permissions.require_command" in inspect.getsource(sandbox.shell._capture)


class TestReadingASkill:
    def test_a_normal_skill_arrives_untouched(self):
        body = "# How to do the thing\n\n" + ("A paragraph of instructions.\n\n" * 50)
        assert skills._bounded(body, skills.Path("/x/SKILL.md")) == body

    def test_an_enormous_one_is_capped_and_says_where_the_rest_is(self):
        body = "para\n\n" * 20_000
        out = skills._bounded(body, skills.Path("/x/SKILL.md"))
        assert len(out) < skills.MAX_INSTRUCTION_CHARS + 500
        assert "/x/SKILL.md" in out
        assert "more characters" in out

    def test_it_cuts_at_a_paragraph_rather_than_mid_sentence(self):
        """Half an instruction is worse than a missing one, because he would follow it."""
        body = "Do the thing carefully and completely.\n\n" * 2_000
        out = skills._bounded(body, skills.Path("/x/SKILL.md"))
        instructions = out.split("\n\n…[")[0]
        assert instructions.endswith("completely.")

    @pytest.mark.parametrize("skill", sorted(_shipped_skills()))
    def test_no_shipped_skill_is_anywhere_near_the_ceiling(self, skill):
        """If one is, the ceiling is wrong rather than the skill — the instructions are the
        whole value and this must never be trimming a real one.

        **Over what ships, not over what is installed.** This used to enumerate
        `skills.installed()`, and a `parametrize` argument is evaluated at *collection* time —
        before any fixture has redirected anything — so it read whatever was really on the
        machine. Harmless while that could only be skills someone had unzipped, and not harmless
        once a plugin contributes them: installing one in the app made this suite fail on a
        skill nobody in it had written, and pass again on uninstall.

        A plugin's own instructions are the plugin author's to keep under the ceiling, and
        `validate()` tells them at install. What this protects is that *Kith's* skills fit.
        """
        body = (settings.BUNDLED_SKILLS_DIR / skill / skills.MANIFEST).read_text(errors="replace")
        _, instructions = skills.split_frontmatter(body)
        assert len(instructions) < skills.MAX_INSTRUCTION_CHARS


class TestTheTranscriptStaysReadable:
    """The transcript is plain-text JSONL so you can grep it, open it, and read it in ten
    years. One grep hit that prints 345,000 characters of base64 is none of those.

    Not a context cost — nothing re-reads the transcript into a prompt — but a six-round turn
    that looked at one page came to 360KB, of which 344,943 was a single string, and that is
    bytes on disk forever for every image he ever opens.
    """

    def event(self) -> dict:
        return {
            "type": "tool_result",
            "id": "c1",
            "name": "read_file",
            "result": {
                "ok": True,
                "result": {
                    "path": "/w/rendered/page-1.png",
                    "bytes": 258_000,
                    "image": "data:image/png;base64," + "Q" * 344_000,
                },
            },
        }

    def test_the_bytes_do_not_reach_the_file(self):
        from kith.api.routes.chat import _readable

        line = json.dumps(_readable(self.event()))
        assert "QQQQ" not in line
        assert len(line) < 1_000

    def test_but_the_trail_still_says_which_image_and_that_he_saw_it(self):
        from kith.api.routes.chat import _readable

        kept = _readable(self.event())["result"]["result"]
        assert kept["path"] == "/w/rendered/page-1.png"
        assert kept["bytes"] == 258_000
        # The interface tests this field for truthiness to render "looked at it". Emptying it
        # would silently turn every past image read into an ordinary file read.
        assert kept["image"]

    def test_a_result_with_no_picture_is_recorded_exactly_as_it_came(self):
        from kith.api.routes.chat import _readable

        plain = {"type": "tool_result", "name": "shell", "result": {"ok": True, "result": "hello"}}
        assert _readable(plain) == plain

    def test_other_kinds_of_event_are_untouched(self):
        from kith.api.routes.chat import _readable

        for kind in ("tool_call", "stats"):
            event = {"type": kind, "name": "x", "arguments": {"a": 1}}
            assert _readable(event) == event

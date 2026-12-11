"""What a tool returned reaches the model as text, not as an escaped JSON string.

Every tool result went out as `json.dumps(result)`. A file he read arrived as one line —
`{"ok": true, "result": "   318\\t  /** Coalesce… */\\n   319\\t  private …"}` — every newline a
literal backslash-n, every quote in the code a backslash-quote. He read code that way and then
had to quote it back exactly for `edit_files`, through a layer of escaping he never wrote. OpenCode,
running the same model, sends a read as plain lines; measured 2026-12-04, his own edits on the
engine simulator were missing their text ("that exact text is not in …") while it did not.

Inside the turn nothing changes: the envelope is still JSON, because the machinery that dedupes
repeated reads, trims lines he already holds and sizes the fold reads it as JSON. It becomes text
at the wire, in `openai_compat._to_openai`, which a live round and a replayed one both pass
through — so the two stay byte-identical and the cache keeps working.
"""

from __future__ import annotations

import json

from kith.llm.openai_compat import _to_openai
from kith.llm.tool_text import as_text


def _envelope(result) -> str:
    return json.dumps({"ok": True, "result": result})


class TestWhatHeReads:
    def test_a_file_read_is_its_own_lines(self):
        code = '   318\t  /** Coalesce. */\n   319\t  const a = "x";'

        assert as_text(_envelope(code)) == code

    def test_shell_output_is_the_output_under_its_exit_code(self):
        sent = as_text(_envelope({"exitCode": 1, "output": "FAIL a.test.ts\n  expected 2"}))

        assert sent == "exitCode: 1\noutput:\nFAIL a.test.ts\n  expected 2"

    def test_a_failure_says_error_first(self):
        sent = as_text(json.dumps({"ok": False, "error": "WorkspaceError: that exact text is not in a.ts"}))

        assert sent == "Error: WorkspaceError: that exact text is not in a.ts"

    def test_nothing_in_the_text_is_escaped(self):
        sent = as_text(_envelope({"diff": '--- a.ts\n+++ a.ts\n-const a = "x";\n+const a = "y";'}))

        assert "\\n" not in sent and '\\"' not in sent
        assert '+const a = "y";' in sent

    def test_a_nested_result_keeps_every_value(self):
        sent = as_text(
            _envelope({"files": 2, "changes": [{"path": "a.ts", "lines": 3}, {"path": "b.ts", "lines": 1}]})
        )

        for piece in ("files: 2", "a.ts", "b.ts", "3", "1"):
            assert piece in sent


class TestWhatIsLeftAlone:
    def test_text_that_is_not_an_envelope_goes_as_it_is(self):
        pointer = "[identical to what `read_file` returned earlier in this turn — that result is still above]"

        assert as_text(pointer) == pointer

    def test_an_empty_result_is_never_an_empty_message(self):
        """Some providers refuse an empty tool message; the envelope it replaces was never empty."""
        assert as_text(_envelope("")) == "(no output)"

    def test_the_same_result_always_reads_the_same(self):
        """The cache depends on it: a replayed round has to be the bytes the live one sent."""
        payload = _envelope({"b": 1, "a": "two\nlines", "c": [1, 2]})

        assert as_text(payload) == as_text(payload)


class TestOnTheWire:
    def test_a_tool_message_goes_out_as_text(self):
        messages = [
            {"role": "user", "content": "read it"},
            {
                "role": "assistant",
                "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": {}}}],
            },
            {"role": "tool", "tool_name": "read_file", "content": _envelope('  1\tconst a = "x";\n  2\t}')},
        ]

        sent = _to_openai(messages)[-1]

        assert sent["role"] == "tool"
        assert sent["content"] == '  1\tconst a = "x";\n  2\t}'

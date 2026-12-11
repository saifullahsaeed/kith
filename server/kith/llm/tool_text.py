"""A tool result as the model reads it: text, not an escaped JSON string.

Inside a turn a result is `json.dumps(result)` — the envelope `{"ok": true, "result": ...}` that
the dedupe, the line-level trimming (`turn.coverage`) and the fold's sizing all read as JSON. That
is the right form for them and the wrong one for the model: a file read went out as one line with
every newline a literal backslash-n and every quote in the code a backslash-quote, and he then had
to quote that code back exactly in `edit_files`. OpenCode sends the same model plain lines.

So the envelope becomes text here, at the wire (`openai_compat._to_openai`, and the Ollama client),
and nowhere earlier. A live round and a replayed one both pass through this, and it is a pure
function of the string it is given — the same envelope always reads the same — which is what keeps
the two byte-identical and the prompt cache working.

The shape:

* a successful result is just its value — a read is its lines, a string is itself;
* a failure starts ``Error:``;
* a dict is ``key: value`` lines, with a multi-line string set on the lines after its key,
  verbatim — never indented, never escaped, because code he reads is code he may have to quote;
* lists and nested dicts indent two spaces, YAML-like, which is what models read without help.

Anything that is not JSON — the pointer that stands in for a repeated read, a stub — goes as it is.
"""

from __future__ import annotations

import json
from typing import Any

#: What an empty result reads as. An empty tool message is refused by some providers, and the
#: envelope it replaces was never empty either.
_NOTHING = "(no output)"


def as_text(content: Any) -> Any:
    """``content`` as the model should read it. Non-strings and non-JSON pass through unchanged."""
    if not isinstance(content, str):
        return content
    try:
        value = json.loads(content)
    except (TypeError, ValueError):
        return content
    text = _envelope(value)
    return text if text.strip() else _NOTHING


def _envelope(value: Any) -> str:
    if isinstance(value, dict) and "ok" in value:
        rest = {k: v for k, v in value.items() if k not in ("ok", "error")}
        if value.get("ok") is False:
            head = f"Error: {_inline(value.get('error'))}"
            return f"{head}\n{_render(rest)}" if rest else head
        if set(rest) == {"result"}:
            return _render(rest["result"])
        return _render(rest)
    return _render(value)


def _inline(value: Any) -> str:
    """A value that has to sit after a colon on one line, or start the lines after it."""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)) and value:
        return "\n" + _render(value, "  ")
    return json.dumps(value, ensure_ascii=False)


def _render(value: Any, indent: str = "") -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n".join(_entry(f"{indent}{key}:", item, indent) for key, item in value.items())
    if isinstance(value, list):
        return "\n".join(_item(item, indent) for item in value)
    return json.dumps(value, ensure_ascii=False)


def _entry(label: str, value: Any, indent: str) -> str:
    if isinstance(value, str):
        return f"{label}\n{value}" if "\n" in value else f"{label} {value}"
    if isinstance(value, (dict, list)) and value:
        return f"{label}\n{_render(value, indent + '  ')}"
    return f"{label} {json.dumps(value, ensure_ascii=False)}"


def _item(value: Any, indent: str) -> str:
    if isinstance(value, str):
        return f"{indent}-\n{value}" if "\n" in value else f"{indent}- {value}"
    if isinstance(value, dict) and value:
        # YAML's shape: the first field rides on the dash, the rest line up under it.
        body = _render(value, indent + "  ")
        return f"{indent}- {body[len(indent) + 2 :]}"
    if isinstance(value, list) and value:
        return f"{indent}-\n{_render(value, indent + '  ')}"
    return f"{indent}- {json.dumps(value, ensure_ascii=False)}"

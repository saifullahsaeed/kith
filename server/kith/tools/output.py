"""How much of a tool's result reaches him, and where the rest goes. One rule, every tool.

There were four: `shell` kept 30,000 characters (10,000 of a failure) and saved the rest; `grep`,
`git diff`, a fetched page, a glob and the rest kept the first 8,000 and threw the remainder away;
`read_file` paged at 400 lines. Claude Code keeps about 30,000 characters of a command and saves the
rest; OpenCode keeps 2,000 lines or 50 KiB of any tool and saves the rest — but only its start.

The rule here: **up to 50 KiB of text arrives whole**, from any tool, whether it worked or not.
Past that he gets its start and its end — the end is where a build's error, a test run's count and
a command's last word are — and the whole of it is saved to a file the result names, so nothing
has to be run again to see what was left out. Characters rather than lines, because what a result
costs every round after it is its size; a line count beside it bought only a second way to be cut.

Applied in `run_tool`, which every built-in, plugin and MCP result passes through, and *before*
the result is recorded: the model, the transcript and a replay all hold the same text. Fitting is
idempotent — a fitted result is under the limit and passes unchanged — so the places that fit
twice (`shell`, which also sets `outputFile`; a retired tool name re-running as its new one) cost
nothing and move no bytes.

Left alone:

* a ``data:`` URI — a picture the loop sends as an image part (`agent_loop._images_from`), never as
  text, and half a picture is no picture;
* `read_file`, which pages each file itself and ends every page with the offset of the next one.
  Cutting its joined result would hide the middle files of a several-file read — the batching that
  saves a round — where its own paging loses nothing.

Saved under the conversation's offload folder (`services.offload`): inside the workspace, so a read
never asks permission, and git-ignored by `.kith/.gitignore`.
"""

from __future__ import annotations

from typing import Any

from kith.infra.workspace import base as limits
from kith.kernel import session_context

#: 50 KiB of text: OpenCode's figure, and the most of one result that arrives as it is.
INLINE_CHARS = 51_200

#: Past it, how much of the start and of the end arrive. More end than start: the end is where
#: the outcome is. Together they leave room under `INLINE_CHARS` for the sentence between them,
#: which is what makes a fitted result fit and a second fitting a no-op.
_HEAD = 20_000
_TAIL = 30_000

#: Tools that page their own output and say where the next page starts.
_PAGES_ITSELF = frozenset({"read_file"})


def fit_text(text: str, name: str) -> tuple[str, str]:
    """``text`` as it should arrive, and the path its whole was saved to ("" if it fits)."""
    if len(text) <= INLINE_CHARS or text.startswith("data:"):
        return text, ""
    from kith.services import offload  # services sit above tools; imported where it is needed

    saved = offload.save(session_context.current(), name or "tool", text)
    where = f"the whole output is in {saved}" if saved else "the whole output could not be saved"
    return limits._head_and_tail(text, _HEAD, _TAIL, where), saved


def fit(result: Any, name: str) -> Any:
    """Every string in ``result`` fitted to the rule, everything else as it was."""
    if name in _PAGES_ITSELF:
        return result
    return _walk(result, name)


def _walk(value: Any, name: str) -> Any:
    if isinstance(value, str):
        return fit_text(value, name)[0]
    if isinstance(value, dict):
        return {key: _walk(item, name) for key, item in value.items()}
    if isinstance(value, list):
        return [_walk(item, name) for item in value]
    return value

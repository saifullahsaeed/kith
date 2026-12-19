"""Putting a file in front of them: a picture in the chat, anything else beside it.

He could make a chart, take a screenshot, write a report, and the most he could do with it was
name its path in a sentence. Pictures in a reply rendered as broken icons, and nothing could open
a file in the panel beside the chat except the person clicking one. So: one verb for "look at
this". Pictures are drawn in the chat, under his reply, where a click opens them full screen;
every other file opens in the chat's Files panel, the way a click on a path does.

The canvas (`design` show) and the browser (`browser` show) keep their own verbs: a design is laid
out on a board, and the browser is driven, not shown.

Pictures need no window: the reply draws them from this call's result whenever the chat is read.
Opening a file beside the chat does — it goes through the same host queue as `browser` show, so a
window that is not there, or not on this chat, says so instead of the tool claiming it worked.
"""

from __future__ import annotations

from pathlib import Path

from kith.kernel import session_context
from kith.tools.params import BOOL, LIST_STR
from kith.tools.registry import tool

#: Drawn in the chat. The formats a browser draws in an `<img>`.
PICTURES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp"})

#: Mirrors `browser.HOST`: who files a host effect for Kith's own surfaces.
HOST = "@kith"

#: The most files one call puts in front of them.
_MOST = 12


@tool(
    "show",
    (
        "Put files in front of them. Pictures (png, jpg, gif, webp, svg) are drawn in the chat "
        "under your reply, where a click opens them full screen; any other file — a report, a "
        "PDF, a page, code — opens beside the chat in their Files panel. Use it whenever you "
        "have made or found something they should look at: a chart you drew, a screenshot, a "
        "file you wrote for them. Naming a path in a sentence makes them go and find it; this "
        "puts it on their screen. `full: true` opens the panel across the whole window. HTML "
        "screen designs go on the canvas with `design` show instead; the browser comes "
        "forward with `browser` show."
    ),
    {
        "files": {**LIST_STR, "description": "The files, by path — relative ones are in this project."},
        "full": {
            **BOOL,
            "description": "Open the panel across the whole window rather than beside the chat.",
        },
    },
    required=("files",),
)
def show(path: Path, args: dict):
    from kith.infra.workspace import paths

    given = args.get("files") or []
    if isinstance(given, str):
        given = [given]
    pictures, beside, missing = [], [], []
    for one in [str(item) for item in given if str(item).strip()][:_MOST]:
        full = Path(paths.resolve(one))
        if not full.is_file():
            missing.append(one)
            continue
        (pictures if full.suffix.lower() in PICTURES else beside).append(str(full))
    if missing:
        # Said plainly rather than showing the rest with holes in it.
        raise ValueError(f"no such file: {', '.join(missing)}")
    if not pictures and not beside:
        raise ValueError("name at least one file")

    out: dict = {}
    if pictures:
        out["in_chat"] = pictures
    if beside:
        out.update(_open_beside(beside, bool(args.get("full"))))
    return out


def _open_beside(files: list[str], full: bool) -> dict:
    """Ask the window to open these in the chat's Files panel, and say whether it did."""
    if session_context.unattended():
        return {"not_opened": files, "why": "Nobody is here and no window is open."}
    from kith.services.plugins import calls

    answer = calls.ask(
        calls.new(
            session_context.current(),
            HOST,
            "show",
            "files",
            {"files": files, "full": full},
            timeout_ms=8_000,
            kind="host",
        )
    )
    if answer.get("ok") is False:
        return {
            "not_opened": files,
            "why": str(
                answer.get("error") or "The window did not open them — this chat may not be on screen."
            ),
        }
    return {"beside_chat": files}

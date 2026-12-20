"""Putting a file in front of them: a picture in the chat, anything else beside it.

He could make a chart, take a screenshot, write a report, and the most he could do with it was
name its path in a sentence. Pictures in a reply rendered as broken icons, and nothing could open
a file in the panel beside the chat except the person clicking one. So: one verb for "look at
this". Pictures are drawn in the chat, under his reply, where a click opens them full screen;
a page runs live on a temporary canvas beside the chat (the canvas's own ad-hoc `open`), where
the Files panel could only show its markup; every other file opens in the chat's Files panel, the
way a click on a path does.

The canvas (`canvas`) and the browser (`browser` show) keep their own verbs: a design is laid out
on a canvas, and the browser is driven, not shown.

Pictures need no window: the reply draws them from this call's result whenever the chat is read.
Opening a file beside the chat does — it goes through the same host queue as `browser` show, so a
window that is not there, or not on this chat, says so instead of the tool claiming it worked.
"""

from __future__ import annotations

from pathlib import Path

from kith.kernel import session_context
from kith.services import canvas_frames
from kith.tools.params import BOOL, LIST_STR
from kith.tools.registry import tool

#: Drawn in the chat. The formats a browser draws in an `<img>`.
PICTURES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp"})

#: Run live on a temporary canvas. `.dc.html` is one of these too.
PAGES = canvas_frames.PAGE_SUFFIXES

#: Mirrors `browser.HOST`: who files a host effect for Kith's own surfaces.
HOST = "@kith"

#: The most files one call puts in front of them.
_MOST = 12


@tool(
    "show",
    (
        "Put files in front of them. Pictures (png, jpg, gif, webp, svg) are drawn in the chat "
        "under your reply, where a click opens them full screen; any other file — a report, a "
        "PDF, code — opens beside the chat in their Files panel. Use it whenever you "
        "have made or found something they should look at: a chart you drew, a screenshot, a "
        "file you wrote for them. Naming a path in a sentence makes them go and find it; this "
        "puts it on their screen. A page (.html) opens live on a temporary canvas, saved nowhere; "
        "screens you are designing go on a `canvas` of their own instead. The browser comes "
        "forward with `browser` show."
    ),
    {
        "files": {**LIST_STR, "description": "The files, by path — relative ones are in this project."},
        "full": {
            **BOOL,
            "description": "Open the Files panel across the whole window rather than beside the chat (not pages, which open on a canvas).",
        },
    },
    required=("files",),
)
def show(path: Path, args: dict):
    from kith.infra.workspace import paths

    given = args.get("files") or []
    if isinstance(given, str):
        given = [given]
    pictures, pages, beside, missing = [], [], [], []
    for one in [str(item) for item in given if str(item).strip()][:_MOST]:
        full = Path(paths.resolve(one))
        if not full.is_file():
            missing.append(one)
            continue
        suffix = full.suffix.lower()
        (pictures if suffix in PICTURES else pages if suffix in PAGES else beside).append(str(full))
    if missing:
        # Said plainly rather than showing the rest with holes in it.
        raise ValueError(f"no such file: {', '.join(missing)}")
    if not pictures and not pages and not beside:
        raise ValueError("name at least one file")

    out: dict = {}
    if pictures:
        out["in_chat"] = pictures
    # Pages first: one the canvas refuses fails the call before anything else is opened.
    opened = [_open_on_canvas(path, pages)] if pages else []
    if beside:
        opened.append(_open_beside(beside, bool(args.get("full"))))
    for said in opened:
        missed = said.pop("not_opened", [])
        if missed:
            out["not_opened"] = [*out.get("not_opened", []), *missed]
            out.setdefault("why", said.pop("why", ""))
        out.update(said)
    return out


def _open_on_canvas(path: Path, pages: list[str]) -> dict:
    """Put pages on a temporary canvas beside the chat: `canvas` open with files, saved nowhere.

    `full` is not passed on, as an old show call's is not (`aliases.show_as_canvas`): a canvas
    opens beside the chat and its own button widens it.
    """
    from kith.tools.canvas import canvas

    opened = canvas(path, {"action": "open", "files": pages})
    if opened.get("shown"):
        return {"on_canvas": pages}
    return {"not_opened": pages, "why": str(opened.get("why") or "The canvas was not opened.")}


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

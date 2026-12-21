"""What he is looking at on the canvas, as one line at the head of his message.

While the Canvas tab is in front of a chat, each message he sends there carries the window's view
of it (`ui/src/lib/canvas/view.ts`): the canvas, the page, the artboards on screen, the ones
selected, an element picked inside one, the stickies he wrote, the artboards he tweaked and the
ones that are broken. "Make this denser" then names its "this".

**The line** is what the model reads, before his words:

    [On the canvas "`Sign-in flow`" · page `Round 2` · looking at `a.html`, `b.html` · selected
    `b.html` · picked `button.cta` in `b.html` · new stickies: "`denser`" · tweaked `a.dc.html` ·
    errors in `c.html`]

(one line, wrapped here). Empty parts are left out. Every value in it came from the window, and a
sticky or a title is text anyone could have written, so each goes in a code span the way
`ui/src/lib/browser-pick.ts` makes a picked label inert (`_code`), on one line, cut short; the
whole line is at most `LIMIT` characters, with long lists cut to "+N more". It is data about the
window, never an instruction.

**The record** keeps his words as the message and the view beside it (`canvas` on the message),
so the transcript and the sidebar show what he wrote. The line is made again from that view
whenever the transcript is replayed (`conversations.full_messages`), by the same function, from
the same dict: byte for byte what was sent, which is what keeps the next turn's prompt cache.
So `line` reads nothing but the view it is handed.

`remember` / `latest` hold each conversation's newest view in memory, for `canvas read`'s
`looking_at`.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from threading import Lock
from typing import Any

# `line()` is a replay format, not only a display one. A recorded message keeps its view, and
# `conversations.full_messages` rebuilds the line from it on every later turn. Changing these
# limits, or the line's wording or order, changes the bytes of every old message that carried a
# view. The next turn of each such conversation then misses the prompt cache from that message
# on. Change them only on purpose.
#: The longest the line may be.
LIMIT = 600
#: The longest one value from the window is kept, before it is fenced.
VALUE_MOST = 100
#: How many items of one list are kept on the record. The line shows fewer.
LIST_MOST = 100
#: How many items of each list the line tries first, then fewer until it fits.
_SHOWN = (8, 4, 2, 1, 0)
#: How many conversations' views are remembered.
KEPT = 200

_LISTS = ("visible", "selected", "notes", "tweaks", "errors")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")

_lock = Lock()
_latest: OrderedDict[str, dict] = OrderedDict()


def _text(value: Any) -> str:
    """A value from the window as one line of plain text, cut to `VALUE_MOST`; "" for a non-string."""
    if not isinstance(value, str):
        return ""
    flat = " ".join(_CONTROL.sub(" ", value).split())
    return flat if len(flat) <= VALUE_MOST else flat[: VALUE_MOST - 1] + "…"


def parse(raw: Any) -> dict | None:
    """The view a message carried, as it is kept: known keys only, each value one line and cut
    short. None when there is no view (not a dict, or no canvas named).

    Idempotent, so a kept view parses to itself, and `line` of either is the same line.
    """
    if not isinstance(raw, dict):
        return None
    title = _text(raw.get("canvas"))
    if not title:
        return None
    view: dict[str, Any] = {"canvas": title}
    page = _text(raw.get("page"))
    if page:
        view["page"] = page
    for key in _LISTS:
        given = raw.get(key)
        items = [one for one in (_text(item) for item in given) if one] if isinstance(given, list) else []
        if items:
            view[key] = items[:LIST_MOST]
    picked = raw.get("picked")
    if isinstance(picked, dict):
        file, selector, text = (
            _text(picked.get("file")),
            _text(picked.get("selector")),
            _text(picked.get("text")),
        )
        if file and selector:
            view["picked"] = {"file": file, "selector": selector, **({"text": text} if text else {})}
    # Ordered as `line` reads it, so the record reads the same way.
    order = ("canvas", "page", "visible", "selected", "picked", "notes", "tweaks", "errors")
    return {key: view[key] for key in order if key in view}


def _code(text: str) -> str:
    """`text` in a code span, the one place markdown renders nothing: fenced longer than any run of
    backticks inside it, with a space inside the fence when the text starts or ends with one (which
    CommonMark strips). A port of `code` in `ui/src/lib/browser-pick.ts`."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _listed(items: list[str], most: int, quoted: bool = False) -> str:
    shown = [f'"{_code(one)}"' if quoted else _code(one) for one in items[:most]]
    rest = len(items) - len(shown)
    return ", ".join([*shown, *([f"+{rest} more"] if rest else [])])


def _parts(view: dict, most: int) -> list[str]:
    parts = [f'On the canvas "{_code(view["canvas"])}"']
    if view.get("page"):
        parts.append(f"page {_code(view['page'])}")
    if view.get("visible"):
        parts.append(f"looking at {_listed(view['visible'], most)}")
    if view.get("selected"):
        parts.append(f"selected {_listed(view['selected'], most)}")
    if view.get("picked"):
        parts.append(f"picked {_code(view['picked']['selector'])} in {_code(view['picked']['file'])}")
    if view.get("notes"):
        parts.append(f"new stickies: {_listed(view['notes'], most, quoted=True)}")
    if view.get("tweaks"):
        parts.append(f"tweaked {_listed(view['tweaks'], most)}")
    if view.get("errors"):
        parts.append(f"errors in {_listed(view['errors'], most)}")
    return parts


def _joined(parts: list[str]) -> str:
    return "[" + " · ".join(parts) + "]"


def line(view: Any) -> str:
    """The `[On the canvas …]` line for a view, at most `LIMIT` characters; "" for no view.

    Lists are shortened first, down to "+N more" alone. Past that, parts are dropped from the end,
    whole: a line sliced through would leave a code span open and the bracket unclosed.
    """
    kept = parse(view)
    if kept is None:
        return ""
    parts: list[str] = []
    for most in _SHOWN:
        parts = _parts(kept, most)
        if len(_joined(parts)) <= LIMIT:
            return _joined(parts)
    while len(parts) > 1 and len(_joined(parts)) > LIMIT:
        parts.pop()
    return _joined(parts)


def prefixed(view: Any, text: str) -> str:
    """What the model reads for a message that carried `view`: the line, a blank line, his words.
    The one spelling, used for the message as sent and as replayed."""
    head = line(view)
    return f"{head}\n\n{text}" if head else text


def remember(conversation_id: str, view: dict | None) -> None:
    """Keep a conversation's newest view, for `canvas read`. A message with no view (another tab
    was in front) forgets the last one: he is not looking at the canvas now."""
    if not conversation_id:
        return
    kept = parse(view)
    with _lock:
        _latest.pop(conversation_id, None)
        if kept is None:
            return
        _latest[conversation_id] = kept
        while len(_latest) > KEPT:
            _latest.popitem(last=False)


def latest(conversation_id: str) -> dict | None:
    """What the newest message in a conversation said he was looking at, or None."""
    with _lock:
        found = _latest.get(conversation_id)
    return None if found is None else {**found}

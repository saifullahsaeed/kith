#!/usr/bin/env python3
"""What is wrong with this screen that looking at it will not tell you.

You can see a screenshot, and you should take one. But vision answers "does this look right",
and the half it never answers is "is this right" — a heading 3px off the grid, a grey that fails
contrast by a tenth, a card two pixels wider than the column it sits in. Those read as fine and
are not, and they are exactly the defects that survive a self-review and reach the person.

So this renders the file the way the canvas draws it and reports the measurable half:

    layout     elements positioned against the page instead of laid out
    tokens     colours written as literals instead of var(--…)
    spacing    padding/gap/margin values that are off the 4px scale
    contrast   text that does not meet 4.5:1 against what is behind it
    parts      components used from the project's inventory, and any named that do not exist
    overflow   anything wider than what contains it, or taller than a fixed frame
    viewport   vh/vw lengths, which measure a window the design is not in
    runtime    what the frame reports as an error on the canvas: what the .dc.html runtime
               refused (a bad hole, bad data-props, a failed dc-import), and any script error
               (`localStorage`, say, which a sealed frame does not have)
    frame      the size it was drawn at: its board on the canvas, or what the file declares
    height     what the screen comes to, at a narrow and a wide column
    shot       two PNGs — wide and narrow — that you can open with read_file
    next       on a clean run, the part this script cannot check: go and look

A file inside a canvas folder is drawn as its board there: the `w`×`h` in that folder's
`canvas.json`, a page (`expand: "fill"`) growing with its content and a fixed frame clipped at
its height, with the tweak values he saved; a file in the folder that is not on the canvas yet is
drawn as the canvas will place it. Its relative links (`styles.css`, a sibling `<dc-import>`)
resolve inside the canvas folder, a component runs on the same `support.js` the canvas serves,
and the page is sealed by the canvas's own policy, so what a frame may not do (storage, iframes,
forms, the network but the font CDNs' stylesheets and fonts) fails here too. The design system is the one the canvas's
project resolves to, which the `canvas` tool writes into `canvas.json`.

It writes the pictures because it already has the page open. There is no screenshot tool in
Kith: `read_file` will *show* you a PNG, but nothing on the machine produces one — the window's
own capture needs a display surface and there is none in a headless turn, which is why the
honest answer to "look at it" used to be standing up a web server and opening a browser panel.
This has a loaded headless Chromium with the design rendered in it, and was throwing that away.

Both widths, because one picture is the thing this script already tells you a single render
never shows: a row that fits at 1200 and breaks at 720 looks perfect in one screenshot. A fixed
canvas frame (a phone, a poster, an email) is only ever drawn at its own width, so it gets one.

Run it on the file before you attach it, and again after you change it:

    python3 check_design.py ~/Kith/canvases/sign-in/sign-in.dc.html

Several screens are one command, not a loop: they are drawn a few at a time, a clean one is one
line and a faulty one is only the rows that need fixing.

    python3 check_design.py ~/Kith/canvases/sign-in/*.dc.html

Exits non-zero if anything above the frame line is non-empty, so it chains with && while you
iterate; with several files, if any of them has something. Height is reported, never judged — a long page is a decision, not a defect.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from html import unescape as _unescape
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

#: Where the pictures go.
#:
#: Not beside the design, which is the obvious place and the wrong one: designs live in a project
#: or in `screens/`, both of which are committed, and a PNG per check would put a stream of
#: screenshots into somebody's history. `.kith/scratch` is what this workspace already uses for
#: things that are worth reading once.
SHOTS = Path(os.environ.get("KITH_SCRATCH") or Path.home() / "Kith" / ".kith" / "scratch" / "shots")

#: The two widths a file outside any canvas is drawn at when it declares no size: the wide one,
#: and a narrow one, where a row that fits at 1200 shows whether it breaks. 1200 because that is
#: what every screen on this machine was authored against before sizes were declared; changing
#: it would resize work nobody touched.
WIDE = 1200
NARROW = 720

#: The sizes a `data-k-frame` names on a file outside any canvas (a screen from before canvases),
#: as that file was drawn when it was made. On a canvas, sizes are `_CANVAS_PRESETS` below.
_PRESETS = {
    "desktop": (1440, 900),
    "laptop": (1280, 800),
    "tablet": (834, 1112),
    "mobile": (390, 844),
}

#: Below this a design is a phone and the narrow pass is the same render twice.
_NARROW_WORTH_DOING_ABOVE = 600


def _frame(source: str) -> tuple[int, int, str]:
    """How big the screen is, as the design declared it.

    Without this the checker rendered everything at 1200 and reported a second pass at 720 —
    which for a screen designed as a phone is a desktop render and a slightly narrower desktop
    render, neither of them the thing being designed.
    """
    hit = re.search(r"""data-k-frame\s*=\s*["']([^"']{1,40})["']""", source, re.I)
    declared = hit.group(1).strip().lower() if hit else ""
    if declared in _PRESETS:
        return (*_PRESETS[declared], declared)
    exact = re.fullmatch(r"(\d{2,4})\s*[x\u00d7]\s*(\d{2,4})", declared)
    if exact:
        width, height = int(exact.group(1)), int(exact.group(2))
        if 240 <= width <= 4000 and 240 <= height <= 4000:
            return width, height, "custom"
    return WIDE, 800, "default"


# ── The canvas: where a frame's size and saved tweaks live ──────────────────────────────────────

#: A canvas's index. A file inside a canvas folder is drawn at its board's size there, never at a
#: size it declares, because that is the frame he looks at.
_CANVAS_INDEX = "canvas.json"
#: How many folders up a canvas folder is looked for: an artboard sits at the top of its canvas,
#: or a folder or two down (`round-2/sign-in.dc.html`).
_CANVAS_DEPTH = 3
#: A board's size bounds, as `canvas_layout` keeps them.
_BOARD_MIN, _BOARD_MAX = 40, 10000

#: The sizes a component's `$preview` names, as the canvas places one: `canvas_layout.PRESETS`
#: (whose tablet is a frame, 834x1194, where `_PRESETS` above is a checker's viewport).
_CANVAS_PRESETS = {
    "desktop": (1440, 900),
    "laptop": (1280, 800),
    "tablet": (834, 1194),
    "mobile": (390, 844),
    "email": (720, 900),
}
#: What a file with no declared size gets on a canvas: a component is a screen
#: (`canvas_layout.DEFAULT_COMPONENT`), a plain `.html` a document (`DEFAULT_PLAIN`).
_COMPONENT_DEFAULT = (1440, 900)
_PLAIN_DEFAULT = (1200, 900)
#: The tallest the canvas draws a page frame (`MAX_HEIGHT` in `ui/src/lib/canvas/protocol.ts`):
#: it grows with its content up to this, and what is below is not shown.
_PAGE_MAX = 6000

#: A component, which the runtime draws; anything else is a plain page. The server's own test
#: (`canvas_frames._COMPONENT`), on the raw text, so the two never disagree about a file.
_COMPONENT = re.compile(r"<x-dc\b", re.I)


def _is_component(source: str) -> bool:
    return bool(_COMPONENT.search(source))


def _whole(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == int(value)


def _canvas_of(path: Path) -> tuple[Path, dict, str] | None:
    """The canvas folder holding `path`, its index, and `path`'s name there — or None.

    A `canvas.json` that does not read as an index is no canvas, and the search stops at it.
    """
    here = path.resolve()
    for folder in list(here.parents)[:_CANVAS_DEPTH]:
        index_file = folder / _CANVAS_INDEX
        if not index_file.is_file():
            continue
        try:
            index = json.loads(index_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(index, dict) or not isinstance(index.get("boards", {}), dict):
            return None
        return folder, index, here.relative_to(folder).as_posix()
    return None


def _declared(text: str) -> tuple[int, int] | None:
    """A size a string declares as the canvas reads one (`canvas_layout._named_size`): a preset,
    or `WIDTHxHEIGHT` within a board's bounds."""
    named = text.strip().lower()
    exact = re.fullmatch(r"(\d{2,5})\s*[x\u00d7]\s*(\d{2,5})", named)
    found = _CANVAS_PRESETS.get(named) or (exact and (int(exact.group(1)), int(exact.group(2))))
    return found if found and all(_BOARD_MIN <= n <= _BOARD_MAX for n in found) else None


def _preview(source: str) -> tuple[int, int] | None:
    """A component's `$preview` from its `data-props`, as `canvas_layout._preview_size` reads it."""
    for hit in re.finditer(r"""data-props\s*=\s*(?:'([^']*)'|"([^"]*)")""", source, re.I):
        try:
            props = json.loads(_unescape(hit.group(1) or hit.group(2) or ""))
        except ValueError:
            continue
        preview = props.get("$preview") if isinstance(props, dict) else None
        found = None
        if isinstance(preview, str):
            found = _declared(preview)
        elif isinstance(preview, dict):
            found = (preview.get("w", preview.get("width")), preview.get("h", preview.get("height")))
        elif isinstance(preview, list) and len(preview) == 2:
            found = tuple(preview)
        if found and all(_whole(n) and _BOARD_MIN <= n <= _BOARD_MAX for n in found):
            return int(found[0]), int(found[1])
    return None


def _placed(name: str, source: str) -> tuple[int, int]:
    """The size the canvas gives a file it places with no size named (`canvas_layout.size_of`):
    its `$preview`, else its `data-k-frame`, else the default for its kind, read from its name."""
    hit = re.search(r"""data-k-frame\s*=\s*["']([^"']{1,40})["']""", source, re.I)
    declared = _preview(source) or (_declared(hit.group(1)) if hit else None)
    if declared:
        return declared
    plain = name.endswith(".html") and not name.endswith(".dc.html")
    return _PLAIN_DEFAULT if plain else _COMPONENT_DEFAULT


def _frame_for(path: Path, source: str) -> dict:
    """How this file is drawn: `{w, h, name, fill, props, root, system}`.

    On a canvas, its board: the `w`×`h` and saved `props` in the folder's `canvas.json`, and
    `fill` when the board is a page (`expand: "fill"`) rather than a frame that clips at `h`. In a
    canvas folder but not on the canvas, the fixed frame it will be placed as: by the next
    `canvas` call (`name` "unplaced"), or, for one in a subfolder or taken off, by an `add`
    ("unlisted"). Off a canvas, what the file declares, drawn whole, as it always was; a
    component is sized the way `canvas add` would place it. `root` is the folder its relative
    links resolve in: the canvas folder, or the file's own. `system` is the design-system file
    the canvas recorded for its project, or None.
    """
    found = _canvas_of(path)
    root = found[0] if found else path.resolve().parent
    if found:
        _, index, rel = found
        named = index.get("system")
        system = named if isinstance(named, str) and named else None
        board = (index.get("boards") or {}).get(rel)
        if isinstance(board, dict):
            w, h = board.get("w"), board.get("h")
            if all(_whole(n) and _BOARD_MIN <= n <= _BOARD_MAX for n in (w, h)):
                props = board.get("props")
                return {
                    "w": int(w),
                    "h": int(h),
                    "name": "canvas",
                    "fill": board.get("expand") == "fill",
                    "props": dict(props) if isinstance(props, dict) else {},
                    "root": root,
                    "system": system,
                }
        w, h = _placed(path.name, source)
        # The next `canvas` call adopts a top-level page that was never taken off
        # (`canvas_layout.adopt_unlisted`); anything else waits for an `add`.
        kept_off = index.get("kept_off") if isinstance(index.get("kept_off"), list) else []
        adopted = "/" not in rel and rel.endswith(".html") and rel not in kept_off
        return {
            "w": w,
            "h": h,
            "name": "unplaced" if adopted else "unlisted",
            "fill": False,
            "props": {},
            "root": root,
            "system": system,
        }
    if _is_component(source):
        preview = _preview(source)
        if preview:
            w, h, name = *preview, "preview"
        elif re.search(r"data-k-frame\s*=", source, re.I):
            w, h, name = _frame(source)
        else:
            w, h, name = *_COMPONENT_DEFAULT, "default"
    else:
        w, h, name = _frame(source)
    return {"w": w, "h": h, "name": name, "fill": True, "props": {}, "root": root, "system": None}


def _shown(frame: dict, content: int) -> int:
    """How much of the drawing the canvas shows: a fixed frame its height, a page its content up
    to `_PAGE_MAX`."""
    return min(content, _PAGE_MAX) if frame["fill"] else frame["h"]


# ── The runtime: `support.js`, which draws a .dc.html component ─────────────────────────────────

_SUPPORT = "support.js"


def _checkout_runtime() -> Path | None:
    """`ui/dist-dc` in the checkout this script sits in (`server/skills/<skill>/scripts/`)."""
    here = Path(__file__).resolve()
    return here.parents[4] / "ui" / "dist-dc" if len(here.parents) > 4 else None


#: The third place the runtime is looked for, as `settings.DC_RUNTIME` looks: a checkout's build,
#: which is where it is under `./run dev`.
_CHECKOUT_RUNTIME = _checkout_runtime()


def _runtime() -> Path | None:
    """The folder holding the built `support.js`, found where the server finds it.

    `KITH_DC_RUNTIME`, which the app exports to every command Kith runs; then `<KITH_UI_DIST>/dc`,
    where a packaged app carries it; then the checkout's `ui/dist-dc`. None when it is not built.
    """
    named, dist = os.environ.get("KITH_DC_RUNTIME"), os.environ.get("KITH_UI_DIST")
    candidates = [
        Path(named).expanduser() if named else None,
        Path(dist).expanduser() / "dc" if dist else None,
        _CHECKOUT_RUNTIME,
    ]
    return next((one for one in candidates if one is not None and (one / _SUPPORT).is_file()), None)


def _no_runtime() -> str:
    return (
        "This is a .dc.html component, and the canvas runtime that draws it (support.js) is not "
        "built here: run `npm run build:runtime` in Kith's ui/ folder, or set KITH_DC_RUNTIME to "
        "the folder that holds support.js."
    )


def _into_head(text: str, snippet: str) -> str:
    """`snippet` as the first child of `<head>`, making a head if there is none — where and how
    `canvas_frames._into_head` puts the bridge, so the page is the one the canvas serves."""
    visible = _masked(text)
    head = re.search(r"<head\b[^>]*>", visible, re.I)
    if head:
        return text[: head.end()] + snippet + text[head.end() :]
    opened = re.search(r"<html\b[^>]*>", visible, re.I) or re.search(r"<!doctype\b[^>]*>", visible, re.I)
    at = opened.end() if opened else 0
    return text[:at] + "<head>" + snippet + "</head>" + text[at:]


def _boot(runtime: Path, props: dict) -> str:
    """The runtime inline, then his saved props handed to it before its first draw.

    `support.js` installs `window.__dc` as it runs and draws on DOMContentLoaded, so props set in
    the next script are in `this.props` from the first render — what the canvas does over the
    bridge. The file's own `<script src="./support.js">` then finds `__dc` there and does nothing.
    """
    code = (runtime / _SUPPORT).read_text(encoding="utf-8", errors="replace")
    code = re.sub(r"</(script)", r"<\\/\1", code, flags=re.I)
    given = json.dumps(props, ensure_ascii=False).replace("<", "\\u003c")
    return f"<script>{code}</script><script>window.__dc&&window.__dc.setProps({given})</script>"


#: Waits for a component to finish drawing (`__dc.ready`: its imports arrived or failed), then
#: answers with what the runtime refused.
_SETTLE = """
async () => {
  const dc = window.__dc;
  if (!dc) return ["script: the runtime never started"];
  const late = new Promise((resolve) => setTimeout(() => resolve("late"), 10000));
  const how = await Promise.race([dc.ready.then(() => "ready"), late]);
  const out = dc.errors.map((e) => e.kind + ": " + e.message);
  if (how === "late") out.push("ready: still drawing after 10s");
  return out;
}
"""

#: The origin the page is served from. Not `file://`: a frame's relative links, and the `fetch` a
#: `<dc-import>` makes, must resolve inside its folder as they do under a canvas ticket, and
#: Chromium refuses `fetch` of a `file://` URL.
_ORIGIN = "http://check.kith.invalid"
#: The one network a frame may use: stylesheets and fonts, from the common font CDNs.
#: `kith.domain.seal.FONT_HOSTS`, which this script cannot import; a test holds the two equal.
_FONT_HOSTS = (
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "cdn.jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
    "use.typekit.net",
    "p.typekit.net",
    "fonts.bunny.net",
    "rsms.me",
    "api.fontshare.com",
    "cdn.fontshare.com",
)
_WEB_KINDS = frozenset({"stylesheet", "font"})


def _canvas_policy(base: str) -> str:
    """`kith.domain.seal.canvas_policy`, which this script cannot import; a test holds the two
    equal. `sandbox allow-scripts` gives the page an opaque origin, so `localStorage`, cookies,
    an iframe and a form fail here as they fail in the canvas's frame."""
    cdns = " ".join(f"https://{host}" for host in _FONT_HOSTS)
    return "; ".join(
        (
            "default-src 'none'",
            f"script-src {base} 'unsafe-inline'",
            f"style-src {base} 'unsafe-inline' {cdns}",
            f"font-src {base} {cdns} data:",
            f"img-src {base} data: blob:",
            f"media-src {base} data: blob:",
            f"connect-src {base}",
            "frame-src 'none'",
            "form-action 'none'",
            "base-uri 'none'",
            "sandbox allow-scripts",
        )
    )


_POLICY = _canvas_policy(_ORIGIN + "/")
#: What the canvas's frame route puts on everything it serves (`_sealed`): the policy, CORS (a
#: `<dc-import>` fetch comes from the opaque origin, as `null`), and no sniffing. Not on a 404,
#: which the route answers bare.
_SEALED = {
    "Content-Security-Policy": _POLICY,
    "Access-Control-Allow-Origin": "*",
    "X-Content-Type-Options": "nosniff",
}


#: The types `nosniff` holds a stylesheet and a script to, named as the canvas's route names them;
#: anything else by its extension.
_TYPES = {
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".html": "text/html",
    ".htm": "text/html",
    ".json": "application/json",
    ".svg": "image/svg+xml",
}


def _type_of(target: Path) -> str:
    return (
        _TYPES.get(target.suffix.lower())
        or mimetypes.guess_type(target.name)[0]
        or "application/octet-stream"
    )


def _inside(root: Path, rel: str) -> Path | None:
    """The file `rel` names inside `root`, or None: no `..`, no absolute path, no dot-names."""
    parts = rel.split("/")
    if (
        not rel
        or "\\" in rel
        or "\x00" in rel
        or any(p in ("", ".", "..") or p.startswith(".") for p in parts)
    ):
        return None
    try:
        target = (root / rel).resolve(strict=True)
        target.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    return target if target.is_file() else None


def _serve(route, root: Path, rel: str, document: str, runtime: Path | None) -> None:
    """Answer one request the page makes, the way a canvas ticket would."""
    url = urlsplit(route.request.url)
    if (
        url.scheme == "https"
        and url.hostname in _FONT_HOSTS
        and getattr(route.request, "resource_type", "") in _WEB_KINDS
    ):
        route.continue_()
        return
    if f"{url.scheme}://{url.netloc}" != _ORIGIN:
        # Offline otherwise, as a frame is. A design that needs the network arrives with holes.
        if url.scheme in ("http", "https"):
            route.abort()
        else:
            route.continue_()
        return
    asked = unquote(url.path).lstrip("/")
    if asked == rel:
        route.fulfill(
            status=200, content_type="text/html; charset=utf-8", body=document, headers=dict(_SEALED)
        )
        return
    if asked.rsplit("/", 1)[-1] == _SUPPORT and runtime is not None:
        route.fulfill(
            status=200,
            content_type="text/javascript; charset=utf-8",
            path=str(runtime / _SUPPORT),
            headers=dict(_SEALED),
        )
        return
    target = _inside(root, asked)
    if target is None:
        route.fulfill(status=404, content_type="text/plain", body=f"not in {root}: {asked}")
        return
    route.fulfill(status=200, content_type=_type_of(target), path=str(target), headers=dict(_SEALED))


#: How far off the grid a value may be before it is worth saying. Four, because that is the scale
#: the dialect asks for; a 6px gap among 8s and 12s is the kind of thing nobody sees and everybody
#: feels.
STEP = 4

#: Kith's own palette, which the canvas puts in front of a plain page (`design_parts`).
#: Injected here because, run bare, every `var(--kith-…)` resolves to nothing, every colour
#: silently becomes its initial value, and a design that will look right in the app reports here
#: as black text on a transparent ground.
_TOKENS = """:root{
  --kith-bg:#1a1713; --kith-line:#25221e; --kith-text:#eae5dd; --kith-dim:#a19a92;
  --kith-accent:#f1b65a; --kith-accent-soft:#352918; --kith-second:#5dd786;
  --kith-second-soft:#1d2e1f; --kith-muted:#26221f;
}
html{background:var(--kith-bg)} body{margin:0;color:var(--kith-text)}"""

#: A literal colour in the source. Hex or an rgb()/hsl() call — the two ways a token gets
#: bypassed. Inside a `var(...)` fallback is still a literal, and still stops following the theme.
#:
#: `(?<!&)` is the whole of a bug worth remembering. An HTML numeric entity is a `#` followed
#: by digits — `&#9906;` is ⌕, `&#10003;` is ✓ — so every icon written the way HTML has always
#: written them was reported as a hardcoded colour. The design was correct, the report said it
#: was not, and the workaround it drove was to stop using entities: a real defect invented by
#: the thing that exists to find them. A hex colour is never preceded by an ampersand.
_LITERAL = re.compile(r"(?<!&)#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")

#: A line that is *defining* a token rather than bypassing one.
#:
#: This is the whole difference between a design that carries its own system and a design that
#: gave up on systems. `--brand-accent: #59C5C7` is a hex in source and is the correct, intended
#: way to declare a palette; flagging it made the only legal escape from Kith's nine into a
#: checker failure, which is the loop this script was part of causing.
_DECLARES_TOKEN = re.compile(r"--[A-Za-z0-9_-]+\s*:")

#: Where a design system is looked for, in order. A file written *for screens* outranks one
#: adapted *into* them, so `design-system.json` is tried before `brand/profile.json`.
#:
#: The same order `kith.services.design_system.NAMES` uses, so the picture this script renders
#: and the picture the canvas draws are the same design. If they disagree, one of them is
#: lying about the brand — which is why `test_three_readers_agree_on_one_system.py` feeds the
#: same fixture to this script and to the service and asserts they resolve identically.
#:
#: This script keeps its own reader rather than importing the service, and that is deliberate:
#: it is handed to the model as a path and run with whatever `python3` is on PATH, so a
#: dependency on the `kith` package would make it fail in exactly the situation it exists for.
#: The duplication is real; the test is what keeps it from drifting.
_SYSTEM_FILES = (
    ".kith/design/system.json",
    "design/system.json",
    "design-system.json",
    "brand/design-system.json",
    "brand/profile.json",
)

#: Skills hold brands too — the owner's lives in one, authored for decks long before screens.
#: `KITH_SKILLS_DIR` is how the app names that folder; the default is where a normal install puts
#: it. `KITH_DESIGN_SYSTEM` short-circuits everything for a one-off.
_SKILLS_DIR = os.environ.get("KITH_SKILLS_DIR") or ""


def _font_stack(value) -> str:
    """One font role, as a CSS value.

    This used to be `f'"{family}", {stack}'` unconditionally, which is right for exactly one
    of the two shapes a system can be written in and wrong for the other. A `brand/profile.json`
    names a bare family and a separate fallback stack, so quoting is correct. A
    `design-system.json` gives the whole stack in one string — `ui-rounded, "SF Pro Rounded",
    system-ui, sans-serif` — and wrapping *that* in quotes produces
    `"ui-rounded, "SF Pro Rounded", ..."`, which is not a font value at all.

    The damage was invisible and total. A malformed custom property makes any `font:` shorthand
    referring to it an invalid declaration, and the browser drops the *whole* declaration — so
    a 44px/600 heading came out at inherited size and weight, in the screenshot the model was
    told to judge the design by. Every screen using `var(--ds-font-*)` in a shorthand has been
    rendered with its type scale silently discarded.
    """
    if isinstance(value, dict):
        family = str(value.get("family") or "").strip()
        stack = str(value.get("stack") or "").strip()
        if not family:
            return stack
        # A bare family name needs quoting; one that already carries quotes or commas is a
        # stack somebody wrote and must be passed through as written.
        quoted = family if ('"' in family or "'" in family or "," in family) else f'"{family}"'
        return f"{quoted}, {stack}" if stack else quoted
    text = str(value or "").strip()
    if not text:
        return ""
    return text if ('"' in text or "'" in text or "," in text) else f'"{text}", system-ui, sans-serif'


def _with_tokens(source: str, system: dict | None = None) -> str:
    """The page with the palette in front of it, as the canvas serves it.

    Both palettes: Kith's nine, which every design written before systems existed refers to, and
    the resolved system's own `--ds-*`. Without the second, a correctly-branded screen renders
    with every colour at its initial value and the contrast half of this report describes a
    design nobody will ever see.
    """
    tokens = _TOKENS
    if system and system.get("colors"):
        declared = [f"--ds-{name}:{value};" for name, value in system["colors"].items()]

        # Not only the colours: a design referring to --ds-text-hero-size in a render that only
        # declared colours gets the inherited size, so the picture shows a hero at body size and
        # the report describes a screen nobody will see.
        for name, value in (system.get("radius") or {}).items():
            declared.append(f"--ds-radius-{name}:{_px(value)};")
        for role, value in (system.get("fonts") or {}).items():
            emitted = _font_stack(value)
            if emitted:
                declared.append(f"--ds-font-{role}:{emitted};")
        for role, spec in (system.get("text") or {}).items():
            if not isinstance(spec, dict):
                continue
            if spec.get("size") is not None:
                declared.append(f"--ds-text-{role}-size:{_px(spec['size'])};")
            if spec.get("weight"):
                declared.append(f"--ds-text-{role}-weight:{spec['weight']};")
            if spec.get("tracking"):
                declared.append(f"--ds-text-{role}-tracking:{spec['tracking']};")

        ground = system["colors"].get("surface") or system["colors"].get("bg")
        page = f"html{{background:{ground}}}" if ground else ""
        tokens = tokens + "\n:root{" + " ".join(declared) + "}\n" + page
    style = f"<style>{tokens}</style>"
    visible = _masked(source)
    for marker in ("<head>", "<html>", "<!doctype html>"):
        hit = re.search(re.escape(marker), visible, re.I)
        if hit:
            return source[: hit.end()] + style + source[hit.end() :]
    return style + source


#: What the parser does not read as tags: comments, and the insides of script, style and template.
#: An unclosed one runs to the end, as it does for the parser. Kept identical to
#: `kith.domain.design_parts`, which serves the same page to the canvas.
_OPAQUE = re.compile(r"<!--[\s\S]*?(?:-->|$)|<(script|style|template)\b[\s\S]*?(?:</\1\s*>|$)", re.I)


def _masked(source: str) -> str:
    """`source` with every comment, script, style and template blanked to spaces, same length.

    So the palette goes after the page's `<head>`, not after one in a leading comment (where it
    would be commented out) or in a script's string (where it would cut the script in two).
    """
    return _OPAQUE.sub(lambda m: " " * len(m.group(0)), source)


def _px(value) -> str:
    """A number is pixels; anything already carrying a unit is left alone."""
    if isinstance(value, (int, float)):
        return f"{round(value)}px"
    return str(value)


def _system(start: Path, recorded: str | None = None) -> dict:
    """The design system this screen is drawn in, or Kith's own.

    `KITH_DESIGN_SYSTEM` for a one-off; then the file its canvas recorded (`recorded`, the one the
    canvas's project resolves to: a canvas folder is nowhere near its project); then next to the
    design and upwards, because a system belongs to a project and a screen sits inside one. Both
    shapes are read: the written `design-system.json` and the brand profile that existed before
    this surface did, whose colours are bare hex and whose type scale is in points.
    """
    for named in (os.environ.get("KITH_DESIGN_SYSTEM"), recorded):
        if named and Path(named).is_file():
            found = _read_system(Path(named))
            if found:
                return found

    here = start.resolve().parent
    places = [here, *list(here.parents)[:6]]

    # Then every installed skill, for a brand that was authored for something else.
    for root in filter(None, [_SKILLS_DIR, str(Path.home() / "Kith" / ".kith" / "skills")]):
        try:
            places.extend(sorted(p for p in Path(root).iterdir() if p.is_dir()))
        except OSError:
            pass

    for folder in places:
        for name in _SYSTEM_FILES:
            found = _read_system(folder / name)
            if found:
                return found
    return {
        "name": "Kith",
        "file": "",
        "colors": {},
        "text": {},
        "radius": {},
        "fonts": {},
        "space": [4, 8, 12, 16, 24, 32, 48, 64],
        "components": {},
    }


def _read_system(candidate: Path) -> dict | None:
    """One candidate file, read — or None when it is not a system."""
    if not candidate.is_file():
        return None
    try:
        doc = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    colours = doc.get("colors") or (doc.get("tokens") or {}).get("colors")
    if not isinstance(colours, dict) or not colours:
        return None
    space = doc.get("space")
    return {
        "name": doc.get("name") or candidate.stem,
        "file": str(candidate),
        "colors": {
            str(k): (v if str(v).startswith("#") else f"#{v}")
            for k, v in colours.items()
            if re.fullmatch(r"[\w-]{1,40}", str(k))
        },
        "text": doc.get("text") or {},
        "radius": doc.get("radius") or doc.get("radii_px") or {},
        "fonts": doc.get("fonts") or (doc.get("tokens") or {}).get("fonts") or {},
        "space": [int(n) for n in space if isinstance(n, (int, float))]
        if isinstance(space, list) and space
        else [4, 8, 12, 16, 24, 32, 48, 64],
        "components": {
            **(doc.get("components") if isinstance(doc.get("components"), dict) else {}),
            **_component_files(candidate.parent / "components"),
        },
    }


def _component_files(folder: Path) -> dict:
    """The parts that are files, beside the system: `components/<name>.html`.

    The same folder `kith.services.design_system` reads, so the checker renders a `<k-use>`
    with the part the app renders it with.
    """
    out: dict = {}
    try:
        files = sorted(folder.glob("*.html"))
    except OSError:
        return out
    for one in files:
        name = one.name[: -len(".html")]
        if not re.fullmatch(r"[\w.-]{1,60}", name, re.ASCII):
            continue
        try:
            text = one.read_text(encoding="utf-8")
        except OSError:
            continue
        use, markup = _split_note(text)
        if markup:
            out[name] = {"html": markup, "use": use, "path": str(one)}
    return out


# ── <k-use>: parts a screen references ──────────────────────────────────────────────────────
#
# The twin of `kith.domain.design_parts.expand`, which expands a plain page's `<k-use>` before
# the canvas serves it. Chromium has never heard of one, so the part's markup has to be put in its
# place first. Two expansions that disagreed would be the checker measuring a different screen
# from the one the canvas shows, so `ui/src/lib/design/expand.fixture.json` holds both to the same
# output, byte for byte.

_TAG = re.compile(r"""<!--[\s\S]*?-->|<(/?)([a-zA-Z][\w:-]*)((?:"[^"]*"|'[^']*'|[^>"'])*)>""", re.ASCII)
_SELF_CLOSED = re.compile(r"""<(k-use|k-slot)\b((?:"[^"]*"|'[^']*'|[^>"'])*?)\s*/>""", re.I | re.ASCII)
_HOLE = re.compile(r"\{\{\s*([A-Za-z_][\w.-]{0,60})\s*\}\}", re.ASCII)
_NOTE = re.compile(r"^\s*<!--\s*use:\s*([\s\S]*?)-->", re.I)
_ATTR = re.compile(r"""([^\s"'=<>/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?""")
_PROP = re.compile(r"^[a-z_][\w.-]{0,60}$", re.ASCII)
_RESERVED = {"name", "style", "class", "data-k"}
_MAX_DEPTH = 8


def _open_and_close(html: str) -> str:
    return _SELF_CLOSED.sub(lambda m: f"<{m.group(1)}{m.group(2)}></{m.group(1)}>", html)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _decode(text: str) -> str:
    return (
        text.replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )


def _split_note(text: str) -> tuple[str, str]:
    match = _NOTE.match(text)
    if not match:
        return "", text.strip()
    return match.group(1).strip(), text[match.end() :].strip()


def _fill(html: str, props: dict) -> str:
    lower = {str(k).lower(): str(v) for k, v in props.items()}
    return _HOLE.sub(lambda m: _escape(lower.get(m.group(1).lower(), "")), html)


def _attributes(text: str) -> list[tuple[str, str]]:
    out = []
    for m in _ATTR.finditer(text):
        raw = (
            m.group(2)
            if m.group(2) is not None
            else m.group(3)
            if m.group(3) is not None
            else m.group(4) or ""
        )
        out.append((m.group(1).lower(), _decode(raw)))
    return out


def _props(attrs: list[tuple[str, str]]) -> dict:
    return {
        name: value
        for name, value in attrs
        if name not in _RESERVED and not name.startswith("data-k") and _PROP.match(name)
    }


def _next_use(html: str, start: int):
    opened = None
    depth = 0
    for m in _TAG.finditer(html, start):
        if m.group(0).startswith("<!--") or m.group(2).lower() != "k-use":
            continue
        if m.group(1) != "/":
            if opened is None:
                opened = m
            depth += 1
            continue
        depth -= 1
        if opened is not None and depth == 0:
            return opened.start(), opened.end(), m.start(), m.end(), opened.group(3) or ""
    if opened is not None:
        return opened.start(), opened.end(), len(html), len(html), opened.group(3) or ""
    return None


def _merge_style(base: str, extra: str) -> str:
    order: list[str] = []
    values: dict[str, str] = {}
    for text in (base, extra):
        for one in text.split(";"):
            if ":" not in one:
                continue
            prop, _, value = one.partition(":")
            prop, value = prop.strip(), value.strip()
            if not prop or not value:
                continue
            key = prop if prop.startswith("--") else prop.lower()
            if key not in values:
                order.append(key)
            values[key] = value
    return "; ".join(f"{key}: {values[key]}" for key in order)


_STYLE_AT = re.compile(r"""\s*\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_CLASS_AT = re.compile(r"""\s*\bclass\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)


def _dress_root(markup: str, style: str, classes: str, name: str) -> str:
    at = 0
    while True:
        m = _TAG.search(markup, at)
        if not m:
            return markup
        at = m.end()
        if m.group(0).startswith("<!--") or m.group(1) == "/":
            continue
        if m.group(2).lower() == "style":
            close = markup.lower().find("</style>", at)
            if close < 0:
                return markup
            at = close + 8
            continue
        attrs = m.group(3) or ""
        self_closed = attrs.rstrip().endswith("/")
        if self_closed:
            attrs = re.sub(r"\s*/\s*$", "", attrs)
        style_at = _STYLE_AT.search(attrs)
        nxt = attrs
        if style.strip():
            merged = _merge_style((style_at.group(1) or style_at.group(2) or "") if style_at else "", style)
            nxt = (
                nxt.replace(style_at.group(0), f' style="{merged}"', 1)
                if style_at
                else f'{nxt} style="{merged}"'
            )
        if classes.strip():
            class_at = _CLASS_AT.search(attrs)
            joined = " ".join(
                [(class_at.group(1) or class_at.group(2) or "") if class_at else "", classes]
            ).strip()
            current = _CLASS_AT.search(nxt)
            nxt = (
                nxt.replace(current.group(0), f' class="{joined}"', 1)
                if current
                else f'{nxt} class="{joined}"'
            )
        if not re.search(r"\bdata-k-component\s*=", nxt, re.I):
            nxt = f'{nxt} data-k-component="{name}"'
        rebuilt = f"<{m.group(2)}{nxt}{' /' if self_closed else ''}>"
        return markup[: m.start()] + rebuilt + markup[m.end() :]


def _missing(name: str, inner: str) -> str:
    return (
        f'<div data-k-missing="{_escape(name)}" style="border: 1px dashed #b42318; padding: 8px; '
        f'color: #b42318; font: 12px system-ui, sans-serif">Missing component: {_escape(name)}{inner}</div>'
    )


def _expand(html: str, parts: dict, stack: tuple[str, ...] = ()) -> str:
    """Every `<k-use>` replaced by the part it names. `parts` maps a name to its markup."""
    source = _open_and_close(html)
    out = []
    at = 0
    while True:
        hit = _next_use(source, at)
        if not hit:
            break
        start, open_end, close_start, end, attr_text = hit
        out.append(source[at:start])
        at = end
        attrs = _attributes(attr_text)
        found = dict(attrs)
        name = next((v for k, v in attrs if k == "name"), "")
        inner = _expand(source[open_end:close_start], parts, stack)
        part = parts.get(name)
        if part is None or name in stack or len(stack) >= _MAX_DEPTH:
            out.append(_missing(name or "(no name)", inner))
            continue
        markup = _fill(_split_note(part)[1], _props(attrs))
        markup = re.sub(
            r"<k-slot\b[^>]*></k-slot>",
            lambda _m, filling=inner: filling,
            _open_and_close(markup),
            flags=re.I,
        )
        markup = _dress_root(markup, found.get("style", ""), found.get("class", ""), name)
        out.append(_expand(markup, parts, (*stack, name)))
    out.append(source[at:])
    return "".join(out)


def _markup_of(components: dict) -> dict:
    """Name to markup, whichever of the two shapes a part was stored in."""
    out = {}
    for name, spec in (components or {}).items():
        html = spec if isinstance(spec, str) else str((spec or {}).get("html") or "")
        if html.strip():
            out[str(name)] = html
    return out


#: A component's `data-props` and its logic script, blanked before colours are looked for.
_LEVERS = re.compile(
    r"""data-props\s*=\s*(?:'[^']*'|"[^"]*")"""
    r"""|<script\b[^>]*\b(?:data-dc-script|type\s*=\s*["']?text/x-dc)[^>]*>[\s\S]*?(?:</script\s*>|$)""",
    re.I,
)


def _literal_colours(source: str) -> list[str]:
    """Colours written as themselves, which is how a design stops matching everything else.

    Read from the source rather than from computed style, deliberately: by the time the browser
    has resolved it, `var(--kith-accent)` and `#f1b65a` are the same string, and the difference
    between them — whether it follows a theme — is exactly what is being asked about.
    """
    found: list[str] = []
    # A component's tweak defaults and its logic are not styling: a colour lever's default is a
    # literal by nature (`"default": "#2F6B5E"`), and the Tweaks panel is where it changes.
    source = _LEVERS.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)
    for line, text in enumerate(source.splitlines(), 1):
        # A line that declares a token is defining the system, not bypassing it.
        if _DECLARES_TOKEN.search(text):
            continue
        for hit in _LITERAL.finditer(text):
            # A gradient or a shadow can legitimately need a literal; a bare colour rarely can.
            found.append(f"line {line}: {hit.group(0)}")
    return found


def _playwright():
    """Imported when a page is about to be opened, not when this module is.

    It used to be a module-level import guarded by `sys.exit`, which made the whole script
    unimportable anywhere playwright is not installed — including the test suite, whose venv
    does not have it, and which is the one place that can check this script's idea of the
    design system against the service's. A rendering dependency should not decide whether the
    pure functions above can be read.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:  # pragma: no cover - the message is the whole point
        sys.exit("playwright is not installed here: pip install playwright && playwright install chromium")
    return sync_playwright


#: Everything measured inside the page, in one pass, because a round trip per node is slow enough
#: to change how often this gets run.
_MEASURE = """
() => {
  const out = { layout: [], spacing: [], contrast: [], overflow: [] };
  const name = (el) => el.getAttribute('data-k') || el.tagName.toLowerCase();

  const channel = (c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  const luminance = (rgb) =>
    0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2]);
  const parse = (value) => {
    const m = /rgba?\\(([^)]+)\\)/.exec(value || '');
    if (!m) return null;
    const parts = m[1].split(',').map((n) => parseFloat(n));
    return parts.length >= 3 && (parts[3] === undefined || parts[3] > 0.05) ? parts : null;
  };
  // What is actually behind this text, which is the nearest ancestor that painted something.
  const ground = (el) => {
    for (let node = el; node && node !== document.documentElement; node = node.parentElement) {
      const bg = parse(getComputedStyle(node).backgroundColor);
      if (bg) return bg;
    }
    return parse(getComputedStyle(document.documentElement).backgroundColor) || GROUND;
  };

  for (const el of document.body.querySelectorAll('*')) {
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    if (!box.width && !box.height) continue;

    // Layout: placed against the page rather than laid out. You cannot see the page, so every
    // coordinate is a guess; an overlay inside a positioned box (a badge on an avatar) is fine.
    if (style.position === 'absolute') {
      const placed = el.offsetParent;
      if (!placed || placed === document.body || placed === document.documentElement) {
        out.layout.push(name(el) + ': position:absolute against the page — lay it out with flex or grid');
      }
    }

    /* Spacing: off the scale by enough to be felt rather than seen.
     *
     * Read from what he *wrote*, not from what the browser computed, and that distinction is the
     * whole check. `margin-top: auto` is a perfectly good instruction that computes to whatever
     * space was left — 309px on one of these — and reporting that as "off the 4px scale" is a
     * defect the tool invented. Computed values also carry the user-agent's own margins on
     * headings and paragraphs, which he never chose and cannot be blamed for.
     *
     * The inline declarations are the values he wrote for this one element, so checking those is
     * checking the thing he actually chose.
     *
     * `gap` is also one declaration the cascade reports as three, so it is read once. */
    const wrote = (property) => el.style.getPropertyValue(property).trim();
    const spacing = [
      ['padding-top', wrote('padding-top') || wrote('padding')],
      ['padding-left', wrote('padding-left')],
      ['margin-top', wrote('margin-top') || wrote('margin')],
      ['margin-left', wrote('margin-left')],
      ['gap', wrote('gap') || wrote('row-gap')],
    ];

    for (const [property, raw] of spacing) {
      if (!raw || raw === 'auto') continue;
      // A shorthand such as `16px 24px` is several values; every one of them counts.
      for (const piece of raw.split(/\\s+/)) {
        if (!/px$/.test(piece)) continue;
        const px = parseFloat(piece);
        if (!px || Number.isNaN(px)) continue;
        // Against the system's own scale, not a fixed four. A system with a 5px step is not
        // wrong, and telling him every value in it is wrong was the checker enforcing Kith's
        // taste on somebody else's brand.
        if (!SCALE.includes(px)) out.spacing.push(name(el) + ': ' + property + ' ' + px + 'px');
      }
    }

    // Contrast, for the nodes that actually carry text of their own.
    const own = Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.nodeValue.trim());
    if (own) {
      const fg = parse(style.color);
      const bg = ground(el);
      if (fg && bg) {
        const a = luminance(fg) + 0.05;
        const b = luminance(bg) + 0.05;
        const ratio = a > b ? a / b : b / a;
        const large = parseFloat(style.fontSize) >= 24 || (parseFloat(style.fontWeight) >= 700 && parseFloat(style.fontSize) >= 18.66);
        if (ratio < (large ? 3 : 4.5)) {
          out.contrast.push(name(el) + ': ' + ratio.toFixed(2) + ':1');
        }
      }
    }

    // Overflow: wider than what holds it, which is how a mockup lies about fitting.
    const parent = el.parentElement;
    if (parent && parent !== document.body) {
      const holder = parent.getBoundingClientRect();
      if (box.right > holder.right + 1 || box.left < holder.left - 1) {
        out.overflow.push(name(el) + ' escapes ' + name(parent));
      }
    }
  }

  out.layout = [...new Set(out.layout)];
  out.spacing = [...new Set(out.spacing)];
  out.overflow = [...new Set(out.overflow)];
  return out;
}
"""


#: How tall the design is, which is not how tall the window is.
#:
#: `body.scrollHeight` is the larger of the content and the viewport, so a short screen in a
#: 900px window reports 900 at every width — which reads as "identical at both widths" and is the
#: opposite of what it means.
_HEIGHT = """
() => {
  let bottom = 0;
  for (const el of document.body.children) {
    const box = el.getBoundingClientRect();
    if (box.bottom > bottom) bottom = box.bottom;
  }
  return Math.ceil(bottom + window.scrollY);
}
"""


#: `100vh` in a design is not the design's height — it is the height of whatever window the
#: frame happens to be in. This script renders into a 900px page and gets one answer; the canvas
#: draws a page frame at another; neither is the screen. It is the single
#: cause of a mockup that is right at the top and then a thousand pixels of nothing.
#: Symbols standing in for icons, found in the rendered text rather than the source, so a
#: glyph in a comment or a `content:` string a sheet never applies does not count.
#:
#: The ranges are where the stand-ins actually came from — Misc Technical (⌂ ⌕ ⌘), Geometric
#: Shapes (▦ ▾ ▶), Misc Symbols (☰ ★ ♧), Dingbats (✓ ✚ ✕), the arrows block and emoji. An arrow
#: only counts when it is the whole of its text: "See all →" is punctuation, a lone ↕ in a
#: table header is an icon. Box drawing is left alone; it is how people draw rules in comments.
_GLYPHS = r"""
() => {
  const icon = /[\u2300-\u23FF\u25A0-\u25FF\u2600-\u26FF\u2700-\u27BF\u2B00-\u2BFF]|[\u{1F300}-\u{1FAFF}]/u;
  const arrow = /^[\u2190-\u21FF\s]+$/;
  const found = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const parent = node.parentElement;
    if (!parent || parent.closest("style, script, svg")) continue;
    const text = node.nodeValue.trim();
    if (!text) continue;
    const hit = text.match(icon) ?? (arrow.test(text) ? [text.replace(/\s+/g, "")] : null);
    if (!hit) continue;
    const named = parent.closest("[data-k]");
    const where = named ? named.getAttribute("data-k") : parent.tagName.toLowerCase();
    found.push(`${hit[0]} (${where})`);
  }
  return found;
}
"""

_VIEWPORT = re.compile(r"\b\d[\d.]*(vh|vw|vmin|vmax|dvh|svh|lvh)\b")


def _viewport_units(source: str) -> list[str]:
    """Lengths measured against a window the design is not in."""
    found = []
    for number, line in enumerate(source.splitlines(), start=1):
        for hit in _VIEWPORT.finditer(line):
            found.append(f"line {number}: {hit.group(0)}")
    return found


def _parts(source: str, inventory: dict) -> tuple[list[str], list[str]]:
    """Which of the project's components this screen is built out of, and which it invents.

    A `data-k-component="button.primary"` says this block is an instance of a part the product
    already has. Naming one that is not in the system is the interesting case and the reason
    this is a failure rather than a note: it is either a typo, or a part somebody meant to add
    to the inventory and did not, and both end with the next screen drawing its own version.

    What this deliberately does not do is complain about a screen with no components in it at
    all. A one-off does not owe the inventory anything, and a checker that nagged about it would
    be making an aesthetic judgement, which is the one thing this script is not for.
    """
    used = sorted(
        set(re.findall(r'data-k-component\s*=\s*["\']([^"\']{1,60})["\']', source))
        | set(re.findall(r'<k-use\b[^>]*?\bname\s*=\s*["\']([^"\']{1,60})["\']', source, re.I))
    )
    unknown = [name for name in used if name not in inventory]
    return used, unknown


def _thrown(error) -> str:
    """A page error as the bridge words it: `Name: message`, the name left off a plain Error."""
    name = str(getattr(error, "name", "") or "")
    message = str(getattr(error, "message", "") or error)
    return f"{name}: {message}" if name and name != "Error" and not message.startswith(name) else message


def check(path: Path) -> int:
    written = path.read_text(encoding="utf-8", errors="replace")
    frame = _frame_for(path, written)
    wide_px, frame_h, frame_name = frame["w"], frame["h"], frame["name"]
    fixed = not frame["fill"]
    # A phone has no second, narrower pass to do — it is already the narrow one. Nor has a fixed
    # canvas frame: the canvas only ever draws it at its own width.
    narrow_px = NARROW if wide_px > _NARROW_WORTH_DOING_ABOVE and not fixed else 0
    system = _system(path, frame["system"])
    component = _is_component(written)
    if component:
        # Drawn by the runtime, as the canvas serves it: no tokens put in front of it and no
        # `<k-use>` expanded — its stylesheet carries its palette and `<dc-import>` its parts.
        runtime = _runtime()
        if runtime is None:
            sys.exit(_no_runtime())
        used_parts, unknown_parts = [], []
        source = written
        document = _into_head(written, _boot(runtime, frame["props"]))
    else:
        runtime = _runtime()
        used_parts, unknown_parts = _parts(written, system.get("components") or {})
        # Everything after this measures the screen as drawn, which is the screen with its parts
        # in it. A literal colour inside a part is the part's to fix, and is reported against it.
        source = _expand(written, _markup_of(system.get("components") or {}))
        document = _with_tokens(source, system)
    literals = _literal_colours(written)
    viewport = _viewport_units(source)
    root = frame["root"]
    rel = path.resolve().relative_to(root).as_posix()
    refused: list[str] = []
    thrown: list[str] = []

    with _playwright()() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": wide_px, "height": frame_h})
        # What the canvas's bridge reports as a script error: an uncaught throw or rejection.
        page.on("pageerror", lambda error: thrown.append(_thrown(error)))
        # Served from its folder, sealed, as a canvas ticket serves it; offline but the font CDNs' styles and fonts.
        page.context.route("**/*", lambda route: _serve(route, root, rel, document, runtime))
        page.goto(f"{_ORIGIN}/{quote(rel)}")
        if component:
            refused = page.evaluate(_SETTLE) or []
        page.wait_for_timeout(250)
        # The runtime reports a logic script's error in its own words, which include the thrown
        # message: said once, as the bridge says it.
        refused += [
            f"script: {one}" for one in dict.fromkeys(thrown) if not any(one in said for said in refused)
        ]

        scale = system.get("space") or [STEP]
        # What is behind a frame that paints no background: the canvas draws artboards on white;
        # a plain page gets the system's ground with its tokens.
        ground = "[255, 255, 255]" if component else "[26, 23, 19]"
        measure = _MEASURE.replace("SCALE", repr(scale)).replace("GROUND", ground)
        found = page.evaluate(measure)
        wide = page.evaluate(_HEIGHT)
        glyphs = sorted(set(page.evaluate(_GLYPHS)))
        shots = []
        try:
            SHOTS.mkdir(parents=True, exist_ok=True)
            wide_shot = SHOTS / f"{path.stem}-{wide_px}.png"
            # A fixed frame is clipped at its height on the canvas, so the picture is too; a page
            # stops where the canvas stops growing one.
            if fixed or wide <= _PAGE_MAX:
                page.screenshot(path=str(wide_shot), full_page=not fixed)
            else:
                clip = {"x": 0, "y": 0, "width": wide_px, "height": _shown(frame, wide)}
                page.screenshot(path=str(wide_shot), full_page=True, clip=clip)
            shots.append(wide_shot)
        except Exception:
            # A picture that could not be written is not a reason to lose the measurements.
            pass

        # A design already narrower than a phone has no second pass to do: rendering it twice
        # produces the same picture under a second name and invites looking at the wrong one.
        narrow_found = {"layout": [], "spacing": [], "contrast": [], "overflow": []}
        narrow = wide
        if narrow_px:
            page.set_viewport_size({"width": narrow_px, "height": frame_h})
            page.wait_for_timeout(200)
            narrow_found = page.evaluate(measure)
            narrow = page.evaluate(_HEIGHT)
            try:
                narrow_shot = SHOTS / f"{path.stem}-{narrow_px}.png"
                if narrow <= _PAGE_MAX:
                    page.screenshot(path=str(narrow_shot), full_page=True)
                else:
                    clip = {"x": 0, "y": 0, "width": narrow_px, "height": _shown(frame, narrow)}
                    page.screenshot(path=str(narrow_shot), full_page=True, clip=clip)
                shots.append(narrow_shot)
            except Exception:
                pass
        browser.close()

    # Overflow at the narrow width is the one that matters most and the one a single render
    # never shows: a row that fits at 1200 and breaks at 720 looks perfect in a screenshot.
    overflow = sorted(
        {*found["overflow"], *(f"{one} (at {narrow_px}px)" for one in narrow_found["overflow"] if narrow_px)}
    )
    if fixed and wide > frame_h + 1:
        # What the canvas marks on a fixed frame: the part below its height is never seen.
        overflow.append(f"the content is {wide}px tall and the frame clips it at {frame_h}px")

    def report(label: str, items: list[str], limit: int = 6) -> None:
        if not items:
            print(f"{label:<9}ok")
            return
        head = ", ".join(items[:limit])
        tail = f" … and {len(items) - limit} more" if len(items) > limit else ""
        print(f"{label:<9}{len(items)} — {head}{tail}")

    print(
        f"system   {system['name']}"
        + (f" ({system['file']})" if system["file"] else " — no system file found")
    )
    report("layout", found["layout"])
    report("tokens", literals)
    report("spacing", found["spacing"])
    report("contrast", found["contrast"])
    if unknown_parts:
        print(f"parts    {len(unknown_parts)} not in the system — {', '.join(unknown_parts)}")
    elif used_parts:
        print(f"parts    {len(used_parts)} from the system — {', '.join(used_parts)}")
    elif system.get("components") and not component:
        # The inventory exists and this screen used none of it. Said, not failed: a screen can
        # legitimately be the one that is not made of the usual parts.
        print(
            f"parts    none used; {len(system['components'])} available — {', '.join(sorted(system['components']))}"
        )
    report("overflow", overflow)
    report("viewport", viewport)
    report("runtime", refused)
    if glyphs:
        # Said with the fix, because the fix is one call: the reason these are here at all is
        # that there was nothing else to reach for.
        report("icons", glyphs)
        print("         symbols standing in for icons — get real ones with `design` icons")
    else:
        print(f"{'icons':<9}ok")
    if frame_name == "canvas":
        kind = "a page, growing with its content" if not fixed else f"a fixed frame, clipped at {frame_h}px"
        print(f"frame    canvas · {wide_px}\u00d7{frame_h} · {kind}")
    elif frame_name in ("unplaced", "unlisted"):
        when = "the next `canvas` call" if frame_name == "unplaced" else "an `add` with no size"
        print(
            f"frame    not on the canvas · {wide_px}\u00d7{frame_h} · a fixed frame, as {when} will place it "
            "(`add` it with a size or `fill: true` to choose)"
        )
    else:
        print(
            f"frame    {frame_name} · {wide_px}\u00d7{frame_h}"
            + (" (not on a canvas: `canvas` add gives it its size)" if frame_name == "default" else "")
        )
    capped = (
        f" (the canvas shows a page's first {_PAGE_MAX}px)"
        if not fixed and max(wide, narrow) > _PAGE_MAX
        else ""
    )
    if narrow_px:
        print(f"height   {wide}px at {wide_px}, {narrow}px at {narrow_px}{capped}")
    else:
        print(f"height   {wide}px at {wide_px}{capped}")
    if shots:
        # Named so they can be opened directly: `read_file` shows a PNG as a picture.
        print("shot     " + "  ".join(str(one) for one in shots))
    else:
        print("shot     none — could not write the pictures")

    failing = any(
        [
            found["layout"],
            literals,
            found["spacing"],
            found["contrast"],
            overflow,
            unknown_parts,
            viewport,
            refused,
            glyphs,
        ]
    )
    if not failing:
        # The last line of a clean run, because a clean run is the moment the mistake gets made.
        # Everything above is hygiene — on the grid, on the palette, above 4.5:1 — and none of it
        # is an opinion about whether the screen is any good. This is the only thing here with a
        # green light attached, so if it is left as the last word it becomes the goal, and what
        # gets shipped is a forgettable screen that measures perfectly. Say what is still owed.
        print(
            "next     nothing measurable is wrong, which is not the same as right. "
            "Open the shots above and name what your eye hits first, whether that is what you "
            "intended, and the one thing you will change."
        )
    return 1 if failing else 0


#: How many screens are drawn at a time. Each has a browser of its own, so this is memory as much as
#: speed: twelve files took 22 s one after another and 6 s four at a time.
AT_ONCE = 4

#: A run long past what one screen takes. The browser has hung, and the others still have answers.
_ONE_TIMEOUT = 120


def _in_its_own_process(path: Path, shots: Path) -> tuple[int, str]:
    """One file's report, from this same script run on it alone, with its pictures in `shots`."""
    try:
        done = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), str(path)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_ONE_TIMEOUT,
            env={**os.environ, "KITH_SCRATCH": str(shots)},
        )
    except subprocess.TimeoutExpired:
        return 1, f"not checked: it had not finished after {_ONE_TIMEOUT}s\n"
    return done.returncode, done.stdout + done.stderr


def check_all(paths: list[Path], one: Callable[[Path, Path], tuple[int, str]] = _in_its_own_process) -> int:
    """Check several screens, a few at a time, and say what each needs in the order given."""
    # Pictures are named for the file, so two screens called `home` need a folder each.
    names = Counter(path.stem for path in paths)
    folders = [SHOTS / path.resolve().parent.name if names[path.stem] > 1 else SHOTS for path in paths]
    faulty = 0
    stopped: dict[str, list[Path]] = {}
    with ThreadPoolExecutor(AT_ONCE) as pool:
        for path, (code, said) in zip(paths, pool.map(one, paths, folders), strict=True):
            rows = said.splitlines()
            if code == 0:
                shot = next((row[9:] for row in rows if row.startswith("shot ")), "")
                print(f"ok       {path}  {shot}".rstrip())
            elif not said.startswith("system "):
                # No report at all: nothing about the screen, and usually the same for each of them.
                stopped.setdefault(said.strip(), []).append(path)
            else:
                faulty += 1
                print(f"\n===== {path} =====")
                print("\n".join(row for row in rows if row[9:] != "ok"))
    print()
    for why, which in stopped.items():
        print(
            f"{len(which)} of {len(paths)} could not be checked ({', '.join(path.name for path in which)}):"
        )
        print(why)
    if faulty:
        print(f"{faulty} of {len(paths)} need fixing.")
    elif not stopped:
        print(f"All {len(paths)} pass.")
    if len(paths) > sum(map(len, stopped.values())):
        print(
            "next     a screen that measures clean is hygienic, which is not the same as right. "
            "Open the shots above and name what your eye hits first in each."
        )
    return 1 if faulty or stopped else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    targets = [Path(one) for one in sys.argv[1:]]
    for target in targets:
        if not target.is_file():
            sys.exit(f"no such file: {target}")
    raise SystemExit(check(targets[0]) if len(targets) == 1 else check_all(targets))

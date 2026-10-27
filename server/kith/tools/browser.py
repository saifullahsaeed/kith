"""The Browser tab: a real browser in one of Kith's panes, driven by the person and by him.

It is not `browse_page`. That reads a page in a browser nobody sees and forgets it; this is the
page the person has in front of them, with the logins they made in it, and it stays where it was
left — so a login they complete is a login his next call is on the far side of.

## One tool, not nine

It was a plugin, and a plugin's commands are separate tools: nine schemas, about 3,900 characters
on every request of every turn, whether or not the browser was touched. One tool with the act as
its first argument carries the same vocabulary for about a third of that — the argument that
made `plugin_state` one tool and folded `look` and "look at one thing" into one verb. What each act
is *for* lives in the `driving-a-browser` skill, which costs nothing until it is read.

## What the shell does and what this does

Everything that touches the page happens in the desktop app (`desktop/src/web/web-views.ts`),
reached over its loopback service. This decides which conversation's browser a call is for,
keeps a screenshot as a file rather than as bytes in the transcript, and trims each answer to
what the act says — a tool result is read on every later round of the turn, so the eleven status
fields the shell reports about every page are paid for eleven times over if they are not.

## Fewer rounds, not faster clicks

Measured over 2,514 of his calls, the browser's own work came to 30 minutes and the model rounds
between calls to over three hours. So what makes it faster is the next round not being needed:
an act that may change the page answers with `elements` — what can be clicked or typed into, each
with a ref to name it by — instead of leaving him to `read` to find out, and a `look` answers with
the picture itself instead of a path he then had to `read_file` (562 times out of 566).

The same argument, taken further: `script` puts several acts in one call as a short script (see
`domain/browser_script`), `look` takes several sizes at once, a second look at a page that has not
changed answers in a sentence instead of a picture, a list that barely changed answers with the
lines that did, a named `login` signs itself back in, and an edit to an app open in the tab says
what the page did with it (`after_edit`).
"""

from __future__ import annotations

import base64
import re
import secrets
from pathlib import Path

from kith.kernel import session_context
from kith.tools.params import INT, STR
from kith.tools.registry import tool

ACTS = (
    "open",
    "read",
    "click",
    "type",
    "press",
    "scroll",
    "look",
    "resize",
    "back",
    "wait",
    "errors",
    "save_test",
    "tabs",
    "switch",
    "close",
    "show",
    "script",
)
KEYS = ("Enter", "Tab", "Escape", "Backspace", "ArrowDown", "ArrowUp")
#: The named sizes. The desktop side holds the pixels behind them (`VIEWPORT_PRESETS`), and its
#: test holds that table against this tuple, so the two cannot offer different sizes.
PRESETS = ("reset", "phone", "phone-landscape", "tablet", "tablet-landscape", "laptop", "desktop", "square")

#: The pseudo-plugin a `show` is filed under in the host-call queue. Not a valid plugin id — ids
#: are lower-case letters, digits and hyphens — so no installed plugin can ever answer as it.
HOST = "@kith"

#: How many screenshots to keep. Oldest go first; what was just taken is what he is about to read.
MAX_SHOTS = 32
#: The most page text an answer carries. The shell cuts at the same length and says so; this is
#: the server not taking that on trust, because a tool result is re-read on every later round.
MAX_TEXT_CHARS = 8_200

#: Which fields each act's answer keeps, beyond the page's `url`, `title` and any `failure`.
#: `elements` is on the acts that can change what is on the page — see `elementsFor` in the shell.
KEEP = {
    "open": ("signed_in", "elements"),
    "read": ("text", "elements"),
    "click": ("clicked", "options", "signed_in", "elements"),
    "type": ("into",),
    "press": ("did", "signed_in", "elements"),
    "scroll": ("moved",),
    "look": (
        "shot",
        "shots",
        "image",
        "images",
        "same",
        "changed",
        "note",
        "selector",
        "options",
        "width",
        "height",
    ),
    "resize": ("width", "height", "scale"),
    "back": ("signed_in", "elements"),
    "wait": ("found", "waited", "elements"),
    "errors": (),
    "tabs": ("tabs",),
    "switch": ("tabs", "elements"),
    "close": ("tabs", "elements"),
}

#: The largest picture handed to him inline — `workspace.read_image`'s own cap, so a `look` never
#: shows what a `read_file` of the same file would refuse.
MAX_PICTURE_BYTES = 3_000_000

#: The files whose edit a page being built can show: what a dev server hot-updates or reloads on.
#: A backend file restarts a server and leaves the page as it was, so it is not waited on.
FRONTEND_SUFFIXES = (
    ".tsx",
    ".ts",
    ".jsx",
    ".js",
    ".mjs",
    ".cjs",
    ".vue",
    ".svelte",
    ".astro",
    ".css",
    ".scss",
    ".sass",
    ".less",
    ".html",
    ".htm",
    ".mdx",
)


@tool(
    "browser",
    "The Browser tab: a real browser the person also uses — you drive the same pages, their "
    "logins included. `act`: open (url), read, click (ref, text or selector), type (text; into "
    "or ref), press (key), scroll (by), wait (text, selector or url; gone), look (a screenshot "
    "you see; ref, text or selector crops), resize, back, errors, save_test, tabs, switch, "
    "close, show, script (several acts in one call). Answers carry `elements` (each with a "
    "ref, e12) and new `errors`. Read the driving-a-browser skill before a first script.",
    {
        "act": {"type": "string", "enum": list(ACTS)},
        "url": {**STR, "maxLength": 1000, "description": "open: the address."},
        "login": {
            **STR,
            "maxLength": 40,
            "description": 'open: as this login ("admin"): its own cookies, signs itself back in.',
        },
        "new_tab": {"type": "boolean", "description": "open: in a new tab, in front."},
        "private": {"type": "boolean", "description": "open: a new tab with its own empty cookies."},
        "gone": {"type": "boolean", "description": "wait: until it is no longer there."},
        "name": {**STR, "maxLength": 120, "description": "save_test: what the test checks."},
        "path": {
            **STR,
            "maxLength": 300,
            "description": "save_test: where it goes, e.g. tests/e2e/x.spec.ts.",
        },
        "tab": {**STR, "maxLength": 8, "description": 'switch, close: its id, "t2".'},
        "text": {
            **STR,
            "maxLength": 1000,
            "description": "click, look: the words on it. type: what to type.",
        },
        "selector": {**STR, "maxLength": 200, "description": "click, look: CSS, when text will not do."},
        "ref": {
            **STR,
            "maxLength": 12,
            "description": "click, type, look: a ref from `elements`.",
        },
        "into": {
            **STR,
            "maxLength": 200,
            "description": "type: the field's label, placeholder or selector; replaces what is in it.",
        },
        "key": {"type": "string", "enum": list(KEYS)},
        "by": {"type": "number", "description": "scroll: pixels, negative is up. Default 600."},
        "preset": {"type": "string", "enum": list(PRESETS)},
        "width": {**INT, "minimum": 200, "maximum": 3840},
        "height": {**INT, "minimum": 200, "maximum": 2160},
        "ratio": {**STR, "description": 'resize: "16:9", "9:16"…'},
        "sizes": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 4,
            "description": 'look: a picture per size — ["phone", "desktop"], "390x844".',
        },
        "whole": {"type": "boolean", "description": "look: all of it, even if little changed."},
        "script": {**STR, "maxLength": 4000, "description": "script: the acts, as a short program."},
    },
    required=("act",),
)
def browser(path: Path, args: dict):
    act = str(args.get("act") or "")
    if act not in ACTS:
        return {"error": f"{act or 'nothing'} is not something the browser does. It can: {', '.join(ACTS)}."}
    wanted = _arguments(act, args)
    if isinstance(wanted, str):
        return {"error": wanted}
    if act == "show":
        return _show()
    if act == "save_test":
        return _save_test(args)
    if act == "script":
        return _run(str(args.get("script") or ""))

    answer = _browse(act, wanted)
    if answer is None:
        return {"error": "No window is open, so nothing could do that. Carry on and say what you skipped."}
    if answer.get("error"):
        return {"error": str(answer["error"])}
    if isinstance(answer.get("text"), str):
        answer["text"] = answer["text"][:MAX_TEXT_CHARS]
    return _trimmed(act, answer)


def _browse(act: str, args: dict | None = None, turn: str = "") -> dict | None:
    """One act through the shell, for this conversation, saying which turn it is.

    The turn is how the shell knows what he can still see: an element list or a picture given
    earlier in *this* turn is one to say "unchanged" against, and one from an earlier turn may have
    been folded away. Outside a turn — a test, a script — every call is its own turn, which only
    ever errs towards saying things in full.
    """
    from kith.infra import renderer

    return renderer.browse(act, session_context.current(), args={**(args or {}), "turn": turn or _turn()})


def _turn() -> str:
    notes = session_context.turn_notes()
    held = notes.get("browser_turn")
    if not isinstance(held, str):
        held = secrets.token_hex(4)
        notes["browser_turn"] = held
    return held


def _run(script: str) -> dict:
    """`script`: several acts in one call. See `domain/browser_script` for what it may say."""
    from kith.domain import browser_script

    # One turn for the whole script, whatever surrounds it: its last list is said against its own.
    turn = _turn()

    def drive(act: str, args: dict) -> dict:
        answer = _browse(act, args, turn)
        if answer is None:
            return {"error": "No window is open, so nothing could do that."}
        return answer

    try:
        outcome = browser_script.run(script, drive)
    except browser_script.ScriptError as wrong:
        where = f"line {wrong.line}: " if wrong.line else ""
        return {"error": f"The script did not run — nothing was done. {where}{wrong}"}

    out: dict = {
        "ran": (
            f"stopped after {outcome.acts} act{'s' if outcome.acts != 1 else ''} in {outcome.seconds:.1f}s"
            if outcome.failure
            else f"{outcome.acts} act{'s' if outcome.acts != 1 else ''} in {outcome.seconds:.1f}s"
        ),
    }
    if outcome.failure:
        out["failure"] = outcome.failure
    if outcome.log:
        out["acts"] = "\n".join(outcome.log)
    if outcome.notes:
        out["notes"] = "\n\n".join(outcome.notes)
    # The page as it ends, against what he last saw — the one list he reads from this call.
    final = _browse("elements", None, turn) or {}
    for key in ("url", "title"):
        if final.get(key) or getattr(outcome, key):
            out[key] = final.get(key) or getattr(outcome, key)
    errors = [*outcome.errors, *[one for one in final.get("errors") or [] if one not in outcome.errors]]
    if errors:
        out["errors"] = errors
    if isinstance(final.get("elements"), str):
        out["elements"] = _sourced(final["elements"])
    if outcome.pictures:
        out.update(
            _pictures(
                [{"png": one.png, "size": one.label, "changed": one.changed} for one in outcome.pictures]
            )
        )
    return out


def after_edit(paths: list[str], since: float) -> str:
    """What the page in front did with an edit, as a sentence for the edit's own answer — or "".

    Asked only for a file a dev server would push to a page (`FRONTEND_SUFFIXES`); the shell says
    nothing unless the page is an app served from this machine and it reacted within a moment —
    see `afterEdit` in `web-views.ts` for why that is the whole test. Never raises: this is a remark
    on a write that already happened.
    """
    if not any(str(one).lower().endswith(FRONTEND_SUFFIXES) for one in paths):
        return ""
    try:
        answer = _browse("after_edit", {"since": int(since * 1000)})
    except Exception:
        return ""
    if not answer or not answer.get("reacted"):
        return ""
    took = (int(answer.get("took") or 0)) / 1000
    how = "reloaded" if answer["reacted"] == "reloaded" else "hot-updated"
    said = (
        f"The page in the browser ({_short(str(answer.get('url') or ''))}) {how} {took:.1f}s after this edit."
    )
    errors = [str(one) for one in answer.get("errors") or []]
    said += f" New errors: {'; '.join(errors)}." if errors else " No new errors."
    listed = answer.get("elements")
    if isinstance(listed, str) and listed:
        if listed.startswith("unchanged"):
            said += " Its element list is unchanged."
        else:
            said += f"\nIts elements now:\n{_sourced(listed)}"
    return said


def _short(url: str) -> str:
    return url.split("://", 1)[-1].split("?", 1)[0][:80]


def _arguments(act: str, args: dict) -> dict | str:
    """What the shell needs for this act, or the sentence saying what is missing."""
    text = str(args.get("text") or "")
    selector = str(args.get("selector") or "")
    ref = str(args.get("ref") or "").strip()
    if act == "open":
        url = str(args.get("url") or "").strip()
        if not url:
            return "open needs a url."
        login = str(args.get("login") or "").strip()
        if login and args.get("private") is True:
            return "open takes a login or private, not both — a login is its own cookies already."
        return {
            "url": url,
            "new_tab": args.get("new_tab") is True,
            "private": args.get("private") is True,
            **({"login": login} if login else {}),
        }
    if act == "switch":
        tab = str(args.get("tab") or "").strip()
        return {"tab": tab} if tab else 'switch needs the tab, by its id — "t2". `tabs` lists them.'
    if act == "close":
        return {"tab": str(args.get("tab") or "").strip()}
    if act == "script":
        return (
            {}
            if str(args.get("script") or "").strip()
            else "script needs the acts to run — see the driving-a-browser skill."
        )
    if act == "wait":
        url = str(args.get("url") or "").strip()
        if not text and not selector and not url:
            return "wait needs what to wait for: text, a selector or a url."
        return {"text": text, "selector": selector, "url": url, "gone": args.get("gone") is True}
    if act == "click":
        if not text and not selector and not ref:
            return "click needs a ref from `elements`, the text on it, or a selector."
        return {"text": text, "selector": selector, "ref": ref}
    if act == "type":
        if "text" not in args:
            return "type needs the text to type."
        return {"text": text, "into": str(args.get("into") or ""), "ref": ref}
    if act == "press":
        key = str(args.get("key") or "")
        return {"key": key} if key in KEYS else f"press needs a key: one of {', '.join(KEYS)}."
    if act == "scroll":
        by = args.get("by")
        return {"by": by if isinstance(by, int | float) else 600}
    if act == "look":
        sizes = args.get("sizes")
        if isinstance(sizes, str):
            sizes = [sizes]
        sizes = (
            [str(one).strip() for one in sizes or [] if str(one).strip()] if isinstance(sizes, list) else []
        )
        return {
            "text": text,
            "selector": selector,
            "ref": ref,
            "sizes": sizes,
            "whole": args.get("whole") is True,
        }
    if act == "resize":
        return {
            key: args[key]
            for key in ("preset", "width", "height", "ratio")
            if args.get(key) not in (None, "")
        }
    return {}


def _save_test(args: dict) -> dict:
    """Write what the tab in front has done since its last `open` as a Playwright test.

    The file goes through the same permission-checked write as `write_file`, so it lands where any
    other file he writes would and asks where any other would ask.
    """
    target = str(args.get("path") or "").strip()
    if not target:
        return {
            "error": "save_test needs a path — where the test goes in the project, e.g. tests/e2e/checkout.spec.ts."
        }
    if not target.endswith((".ts", ".js", ".mjs")):
        return {"error": f"{target} is not a test file name. Playwright tests end in .spec.ts (or .js)."}

    from kith.domain import playwright_spec
    from kith.infra import renderer
    from kith.infra import workspace as sandbox

    answer = renderer.browse("steps", session_context.current())
    if answer is None:
        return {"error": "No window is open, so there is no browser to save a test from."}
    if answer.get("error"):
        return {"error": str(answer["error"])}
    steps = [one for one in (answer.get("steps") or []) if isinstance(one, dict)]
    if len(steps) < 2:
        return {
            "error": "Nothing to save yet — `open` the page, use it, and `wait` for what should happen first."
        }

    name = str(args.get("name") or "").strip() or "a flow Kith checked"
    source, notes = playwright_spec.write(name, steps, signed_in=not answer.get("private"))
    try:
        sandbox.write_file(target, source)
    except Exception as refused:
        return {"error": f"The test was written but not saved: {refused}"}
    return {"saved": target, "steps": len(steps), **({"notes": notes} if notes else {})}


def _show() -> dict:
    """Put the Browser tab on screen, by asking the window — the layout is the renderer's to change.

    Through the same queue a plugin's host effects use, because it already knows how to refuse
    when nobody is watching and how to give up on a window that went away, and a second channel
    for "open a tab" would have to learn both again.
    """
    if session_context.unattended():
        return {"error": "Nobody is here and no window is open, so nothing could do that."}
    from kith.services.plugins import calls

    answer = calls.ask(
        calls.new(session_context.current(), HOST, "show", "browser", {}, timeout_ms=8_000, kind="host")
    )
    if answer.get("ok") is False:
        return {"error": str(answer.get("error") or "The window did not open the tab.")}
    return {"opened": True}


def _trimmed(act: str, answer: dict) -> dict:
    """The page and what the act says, with the rest of the shell's status left out.

    Which tab the answer is about is said only when there is more than one — with a single tab it
    is a field that is always the same, paid for on every call. The tab list is said by the acts
    that are about tabs, one line each, the front one marked.
    """
    out: dict = {}
    tabs = answer.get("tabs")
    if not isinstance(tabs, list):
        tabs = []
    front = str(answer.get("tab") or "")
    if len(tabs) > 1:
        out["tab"] = front
    if tabs or act in ("tabs", "close"):
        answer = {
            **answer,
            "tabs": [
                f"{one.get('id')}{' (in front)' if one.get('id') == front else ''}"
                f"{' as ' + str(one['login']) if one.get('login') else ''}: "
                f"{one.get('title') or 'untitled'} — {one.get('url') or 'blank'}"
                for one in tabs
                if isinstance(one, dict)
            ]
            or ["no tabs are open"],
        }
    if act == "look" and isinstance(answer.get("pictures"), list):
        shots = [one for one in answer["pictures"] if isinstance(one, dict)]
        if len(shots) == 1 and not shots[0].get("size"):
            # One picture, said the way one always was — the shape the chat's card reads.
            only = shots[0]
            answer = {
                **answer,
                **{key: only.get(key) for key in ("width", "height", "same", "changed") if only.get(key)},
            }
            if only.get("png"):
                answer = {**answer, **_picture(str(only["png"]))}
        else:
            answer = {**answer, **_pictures(shots)}
    elif act == "look" and isinstance(answer.get("png"), str) and answer["png"]:
        answer = {**answer, **_picture(answer["png"])}
    if isinstance(answer.get("elements"), str):
        answer = {**answer, "elements": _sourced(answer["elements"])}
    if isinstance(answer.get("options"), list):
        # A list, flattened, because return fields are primitives — and the list is the useful
        # half of a miss, the thing that saves a screenshot to find out what *is* there.
        answer = {**answer, "options": ", ".join(str(one) for one in answer["options"] if one)}
    for key in ("url", "title", *KEEP.get(act, ()), "failure", "errors"):
        value = answer.get(key)
        if value in (None, "", []):
            continue
        if key == "scale" and value == 1:
            continue
        out[key] = value
    if act == "errors" and "errors" not in out:
        out["errors"] = "none — no console errors or failed requests in this tab"
    return out


def _picture(png: str) -> dict:
    """A screenshot as he will see it: the picture itself, and the file it is kept in.

    **It used to be only the path**, on the argument that a path costs fifty tokens and the
    picture thousands, so whether to look should be his call after the answer. The record says
    the call was never in doubt: 562 of 566 screenshots were `read_file`d straight back, each one
    a whole round of the model — three to four seconds and the entire context re-sent — spent to
    get to a picture he had already decided to look at by asking for it. So the picture comes
    with the answer, through the same image channel `read_file` uses, and the path stays because
    the card in the chat shows it and a deliverable can be made of it.

    A model that cannot see pictures, or a picture too large to send, gets the path and a
    sentence saying why there is no picture with it.
    """
    from kith.config import model_capabilities

    target = _keep(png)
    out: dict = {"shot": target}
    try:
        sees = bool(model_capabilities().get("images"))
    except Exception:
        sees = False
    size = Path(target).stat().st_size
    if not sees:
        out["note"] = (
            "This model cannot see pictures, so the screenshot is only kept as a file. `read` the page."
        )
    elif size > MAX_PICTURE_BYTES:
        out["note"] = (
            f"The screenshot is {size:,} bytes, too large to show. Crop it to the part in question: "
            "look with a ref, text or selector."
        )
    else:
        out["image"] = f"data:image/png;base64,{png}"
    return out


def _pictures(shots: list[dict]) -> dict:
    """Several pictures from one call — a `look` at several sizes, or a script's looks — as the
    image channel takes them, with one line each saying which is which, in order."""
    from kith.config import model_capabilities

    try:
        sees = bool(model_capabilities().get("images"))
    except Exception:
        sees = False
    images: list[dict] = []
    lines: list[str] = []
    for index, shot in enumerate(shots, start=1):
        label = str(shot.get("size") or f"picture {index}")
        if shot.get("same"):
            lines.append(f"{label}: {shot['same']}")
            continue
        png = str(shot.get("png") or "")
        if not png:
            continue
        target = _keep(png)
        size = Path(target).stat().st_size
        note = f" — {shot['changed']}" if shot.get("changed") else ""
        if sees and size <= MAX_PICTURE_BYTES:
            images.append({"path": target, "image": f"data:image/png;base64,{png}"})
            lines.append(f"{label}: picture {len(images)} below{note} ({target})")
        else:
            why = "too large to show" if sees else "kept as a file; this model cannot see pictures"
            lines.append(f"{label}: {target} — {why}")
    out: dict = {"shots": "\n".join(lines)} if lines else {}
    if images:
        out["images"] = images
    return out


#: A source a listed element was drawn by, as the shell writes it on the end of its line.
_SOURCE = re.compile(r" @(\S+?)(:\d+)?$", re.MULTILINE)


def _sourced(listed: str) -> str:
    """The element list with each source made a path in the project — what he would open.

    The shell says what the dev server said: an absolute path on disk, or the path the module was
    served at (`/src/pages/Login.tsx`), which is relative to wherever the app's root is. Made
    relative to the project folder here, where that folder is known; left alone when it cannot be
    placed, because a path he can search for beats none.
    """
    if " @" not in listed:
        return listed
    try:
        from kith.infra import workspace

        base = Path(workspace.base_dir()).resolve()
    except Exception:
        return listed
    found: dict[str, str] = {}

    def placed(match: re.Match) -> str:
        raw, line = match.group(1), match.group(2) or ""
        if raw not in found:
            found[raw] = _placed(base, raw)
        return f" @{found[raw]}{line}"

    return _SOURCE.sub(placed, listed)


def _placed(base: Path, raw: str) -> str:
    candidate = Path(raw)
    if candidate.is_absolute() and candidate.exists():
        try:
            return str(candidate.resolve().relative_to(base))
        except ValueError:
            return raw
    tail = raw.lstrip("/")
    if not tail:
        return raw
    try:
        roots = [
            base,
            *sorted(one for one in base.iterdir() if one.is_dir() and not one.name.startswith(".")),
        ]
    except OSError:
        return raw
    for root in roots:
        if (root / tail).is_file():
            return str((root / tail).relative_to(base))
    return raw


def _keep(png: str) -> str:
    """Write a screenshot to a file of its own, and return the path. See `_picture`."""
    folder = _shots()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"browser-{secrets.token_hex(4)}.png"
    target.write_bytes(base64.b64decode(png))
    held = sorted(folder.glob("browser-*.png"), key=lambda one: one.stat().st_mtime)
    for stale in held[:-MAX_SHOTS]:
        try:
            stale.unlink()
        except OSError:
            pass
    return str(target)


def _shots() -> Path:
    """Beside Kith's own records, not in his workspace — a screenshot is not work product."""
    from kith.infra import workspace

    return workspace.internal() / "browser"

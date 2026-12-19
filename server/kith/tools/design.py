"""The design system, as something Kith can read and change rather than only obey.

Before this, a system was a file he could resolve by guessing at paths and edit by writing raw
JSON with `write_file`. Which meant in practice that he did neither: the record is a run of
screens drawn against whatever palette the renderer happened to hand him, with no idea whether
the product had an inventory of parts or a house style, because nothing ever put either in front
of him.

**Why a tool and not a line in the skill.** The same reason `delegate_subtask` went unused until
the shape changed: a capability he has to remember to look for is a capability he does not use.
`read_design_system` answers with the inventory *listed*, so composing from it is the path of
least resistance and inventing a button from raw divs is the effortful one. That ordering is the
whole mechanism — see the persona work on plural tools for the receipts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kith.services import design_system as systems
from kith.tools import actions
from kith.tools.params import BOOL, INT, LIST_STR, STR
from kith.tools.registry import tool


def _project(path: Path, args: dict) -> int | None:
    """Which project's system.

    In order: the argument, then the folder the work is actually happening in, then the
    conversation's binding.

    The middle one is there because of what the first use outside a bound conversation did.
    Drawing a screen for one product while the conversation was bound to another would have
    written that product's palette into the other project's system — the folder said one thing,
    the binding said another, and only the binding was being asked. A design belongs to the
    folder it is drawn in; the binding is a guess about which folder that is.
    """
    given = args.get("project")
    if given not in (None, ""):
        try:
            return int(given)
        except (TypeError, ValueError):
            return None

    from kith.infra import workspace as sandbox
    from kith.services import project_binding

    try:
        by_folder = systems.project_of_folder(sandbox.base_dir())
    except Exception:
        by_folder = None
    return by_folder or project_binding.bound_project(path)


def read_design_system(path: Path, args: dict):
    system = systems.resolve(_project(path, args))

    if not system.found:
        return {
            "system": "none",
            "note": (
                "There is no design system for this project yet, so screens fall back to Kith's "
                "own nine colours and a 4/8/12/16/24/32/48/64 spacing scale. If you are about to "
                "draw more than one screen for this product, write one first with "
                "`design` update — the palette, the type roles, and the conventions. That "
                "is what stops screen four from being a different product from screen one."
            ),
            "space": list(systems.DEFAULT_SPACE),
        }

    out = system.as_dict()
    # Which layer answered, in words. The path alone leaves the one question a person authoring
    # a system actually has — is this mine, or the thing I fell through to — unanswered.
    out["where"] = {
        "project": "this project's own system.",
        "workspace": "NOT this project's own — inherited from his workspace. If this product "
        "should look like itself rather than like everything else he owns, write it one.",
        "skill": "NOT this project's own — a brand installed as a skill, shared with whatever "
        "it was authored for.",
    }.get(system.scope, "")
    # Listed rather than counted. A count is something he reads past; the names and what each is
    # for are something he composes from.
    #
    # A part that is a file is listed by what a screen needs to *use* it — its props, whether it
    # takes content, the tag to write — and not by its markup. He composes with the tag; he reads
    # the file only when he is changing the part, and leaving the markup out keeps this answer
    # the same size however big the inventory grows.
    out["components"] = [_listed(part) for part in system.components.values()]
    if not system.components:
        out["components_note"] = (
            "This system has no components yet. When a part shows up on a second screen — a "
            "button, a card, a field, a table row — add it here with `design` update "
            'rather than drawing it again. Screens then write `<k-use name="…">` instead of '
            "a copy, so changing the part changes every screen."
        )
    elif any(not part.path for part in system.components.values()):
        out["components_note"] = (
            "Some parts are still inline snippets (they have `html` and no `path`). Those can only "
            "be copied, and copies drift. Re-save each one with `design` update and it "
            "becomes a file that screens reference with `<k-use>`."
        )
    if not system.conventions:
        out["conventions_note"] = (
            "Nothing is written down about how screens are built for this product. If he "
            "corrects the same thing twice — density, shadows, where the primary action goes — "
            "that is a convention, and it belongs in here so the next screen starts from it."
        )
    if system.shared:
        out["shared_note"] = (
            f"This system lives in an installed skill ({system.path}) and is shared with whatever "
            "it was authored for. Editing it here would change that too, so an update writes the "
            "project its own copy, seeded from this one."
        )
    return out


def _listed(part: systems.Component) -> dict:
    """One part, as somebody composing a screen needs it."""
    if not part.path:
        return part.as_dict()
    props = " ".join(f'{name}="…"' for name in part.props)
    tag = f'<k-use name="{part.name}"{" " + props if props else ""}>'
    return {
        "name": part.name,
        "use": part.use,
        "props": part.props,
        "slot": part.slot,
        "write": tag + ("…content…</k-use>" if part.slot else "</k-use>"),
        "path": str(part.path),
    }


def update_design_system(path: Path, args: dict):
    try:
        system = systems.save(
            _project(path, args),
            name=args.get("name"),
            colors=args.get("colors"),
            text=args.get("text"),
            radius=args.get("radius"),
            fonts=args.get("fonts"),
            space=args.get("space"),
            components=args.get("components"),
            conventions=args.get("conventions"),
            replace=bool(args.get("replace")),
        )
    except systems.SystemError as exc:
        return {"error": str(exc)}

    return {
        "wrote": str(system.path),
        "name": system.name,
        "colors": sorted(system.colors),
        "components": [
            _listed(system.components[name])
            for name in sorted(args.get("components") or {})
            if name in system.components
        ]
        or sorted(system.components),
        "conventions": bool(system.conventions),
        "note": "Screens in this project resolve this now. Re-run the design checker on anything "
        "already drawn — a screen written against the old palette may now be off the scale.",
    }


def find_icons(path: Path, args: dict) -> dict[str, Any]:
    from kith.domain.tooling import many
    from kith.services import icons

    wanted = [one.strip() for one in many(args, "names", "name") if one and one.strip()]
    if not wanted:
        return {"error": 'Say what each icon is for — names: ["home", "calendar"].'}
    if not icons.icons():
        return {"error": "The icon set is not installed — designing-a-screen/icons/lucide.json is missing."}

    try:
        size = int(args.get("size") or icons.DEFAULT_SIZE)
    except (TypeError, ValueError):
        size = icons.DEFAULT_SIZE
    size = max(8, min(size, 64))

    found = []
    for query in wanted[:40]:
        names = icons.search(query)
        if not names:
            found.append({"for": query, "icon": None, "note": "Nothing in the set — try a plainer word."})
            continue
        found.append(
            {
                "for": query,
                "icon": names[0],
                "svg": icons.markup(names[0], size),
                "alternatives": names[1:],
            }
        )
    return {
        "icons": found,
        "note": "Paste each svg where the icon goes; it takes `color` from its parent. For an "
        "alternative, ask again with its exact name.",
    }


def show_canvas(path: Path, args: dict):
    """Put the canvas in front of them.

    It took a task id until 2026-12-06, and the designs were whatever HTML deliverables that task
    carried — so showing a screen meant filing a task and attaching the file to it first. Now it
    takes the files. One board per conversation (`chat-<id>`), so the arrangement a person drags
    together stays with the conversation that made the designs; older boards stay `task-<id>`.

    Returns what is actually on the board rather than an acknowledgement: a tool that answers
    "ok" teaches him nothing, and the titles are what his next sentence needs to name.
    """
    from kith.infra.workspace import paths
    from kith.kernel import session_context
    from kith.services import project_binding, showing

    given = args.get("files") or []
    if isinstance(given, str):
        given = [given]
    designs, missing = [], []
    for one in given:
        full = Path(paths.resolve(str(one)))
        if not full.is_file() or full.suffix.lower() not in (".html", ".htm"):
            missing.append(str(one))
            continue
        designs.append({"title": full.stem.replace("-", " ").replace("_", " "), "file": str(full)})
    if missing:
        # Said plainly rather than opening a board with holes in it, which would look broken and
        # be his fault in a way he could not see.
        raise ValueError(f"not an HTML file that exists: {', '.join(missing)}")
    if not designs:
        raise ValueError("name at least one design file")

    conversation = session_context.current()
    board = f"chat-{conversation}" if conversation else "chat"
    project_id = project_binding.bound_project(path)
    full = bool(args.get("full"))
    showing.show("board", board, designs, project_id, str(args.get("note") or ""), full=full)
    where = "across their whole window" if full else "beside the chat"
    return {"shown": True, "where": where, "board": board, "project_id": project_id, "designs": designs}


_DS_ACTIONS = {
    "read": (read_design_system, ()),
    "update": (update_design_system, ()),
    "icons": (find_icons, ("names",)),
    "show": (show_canvas, ("files",)),
}
actions.MERGED.add("design")


@tool(
    "design",
    (
        "Designing screens. `show`: open the canvas beside the chat with the HTML designs you "
        "name — use it the moment you finish one, and whenever they ask to see something you "
        "made. `icons`: finished inline SVG icons for a screen, several at once by what each is "
        "for. `read` / `update`: the project's design system.\n\n`read`: this project's design system — colours, type, spacing, "
        "radii, fonts, the inventory of components, and its conventions; read it before drawing "
        "a screen, and compose from the inventory. `update`: when a value or part belongs to the "
        "product rather than one screen — a colour used three times, a card on a second screen. "
        "It merges; null removes an entry. `icons`: icons as finished inline SVG to paste where "
        'the icon goes. Ask for several at once by what each is for — ["search", '
        '"calendar", "inbox"] — and each comes back as the best match plus alternatives by '
        "name. One consistent set (Lucide), coloured by the surrounding text. Use these instead "
        "of Unicode symbols (⌂ ▦ ☰ ✚) or hand-written path data, which render in whatever font "
        "the machine has and never match each other. `show`: open the canvas beside the chat — "
        "the HTML designs you name, side by side, where they can look and compare; `full: true` "
        "takes their whole window. Use it the moment you have finished a "
        "design, and whenever they ask to see something you made: a paragraph describing four "
        "screens is not showing them four screens."
    ),
    {
        "action": actions.action(_DS_ACTIONS, "What to do."),
        "project": {
            **INT,
            "description": "read / update: which project. Leave it out for this conversation's.",
        },
        "name": {**STR, "description": "update: the system's name, usually the product's."},
        "colors": {
            "type": "object",
            "description": 'update: token -> colour, e.g. {"ink": "#1a1a1a"}; becomes var(--ds-ink).',
        },
        "text": {
            "type": "object",
            "description": 'update: type roles, e.g. {"body": {"size": 16, "weight": 400}}.',
        },
        "radius": {"type": "object", "description": 'update: named radii, e.g. {"card": 12}.'},
        "fonts": {
            "type": "object",
            "description": 'update: font roles, e.g. {"display": "Fraunces, serif"}.',
        },
        "space": {
            "type": "array",
            "items": {"type": "integer"},
            "description": "update: the spacing scale, ascending.",
        },
        "components": {
            "type": "object",
            "description": 'update: {"card.metric": {"html": "<markup>", "use": "when to reach for it"}}. '
            "Screens use one as <k-use name=…>; the designing-a-screen skill has the dialect.",
        },
        "conventions": {**STR, "description": "update: markdown, short; replaces the file whole."},
        "replace": {**BOOL, "description": "update: replace each section given instead of merging."},
        "names": {
            **LIST_STR,
            "description": 'icons: what each is for, in plain words or as an exact icon name: "search", "user plus", "chevron-down".',
        },
        "size": {
            **INT,
            "description": "icons: pixels. 16 in dense rows, 20 in buttons and nav (the default), 24 for a tab bar.",
        },
        "files": {
            **LIST_STR,
            "description": "show: the design files (.html), relative to the project or absolute.",
        },
        "note": {
            **STR,
            "description": "show: one line to read beside them — what you want their eye on. Optional.",
        },
        "full": {
            **BOOL,
            "description": "show: open the canvas across their whole window instead of beside the chat.",
        },
    },
    required=("action",),
)
def design(path: Path, args: dict):
    return actions.dispatch("design", path, args, _DS_ACTIONS)

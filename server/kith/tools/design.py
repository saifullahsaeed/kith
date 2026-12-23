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

from kith.domain.tooling import many
from kith.kernel import session_context
from kith.services import critic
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


def critique(path: Path, args: dict) -> dict[str, Any]:
    """Finished screens, judged from their pictures by someone who has not seen the work.

    An action here and not a skill, for the reason at the top of this file. What it does is in
    `services/critic`, which also asks for it before the work is called done.
    """
    return critic.critique(
        session_context.current(),
        many(args, "pictures", "picture"),
        many(args, "against", "compare"),
        str(args["asked"]),
        _project(path, args),
    )


_DS_ACTIONS = {
    "read": (read_design_system, ()),
    "update": (update_design_system, ()),
    "icons": (find_icons, ("names",)),
    "critique": (critique, ("pictures", "asked")),
}
actions.MERGED.add("design")

#: What a `design` show call (before 2026-12-20) is told it ran as.
_SHOW_NOTE = "`design` show is now `canvas` open — same job, so this ran as that."


@tool(
    "design",
    (
        "Designing screens. `read` / `update`: the project's design system. `icons`: finished "
        "inline SVG icons for a screen, several at once by what each is for. `critique`: fresh "
        "eyes on a finished screen. The screens "
        "themselves go on a `canvas`, beside the chat.\n\n`read`: this project's design system — colours, type, spacing, "
        "radii, fonts, the inventory of components, and its conventions; read it before drawing "
        "a screen, and compose from the inventory. `update`: when a value or part belongs to the "
        "product rather than one screen — a colour used three times, a card on a second screen. "
        "It merges; null removes an entry. `icons`: icons as finished inline SVG to paste where "
        'the icon goes. Ask for several at once by what each is for — ["search", '
        '"calendar", "inbox"] — and each comes back as the best match plus alternatives by '
        "name. One consistent set (Lucide), coloured by the surrounding text. Use these instead "
        "of Unicode symbols (⌂ ▦ ☰ ✚) or hand-written path data, which render in whatever font "
        "the machine has and never match each other. `critique`: somebody who has not seen the "
        "work, its code or this chat judges how screens look from `pictures` of them, an app's or "
        "a canvas's, and names at most three things: where, what is wrong, what to change, and "
        "whether it must be fixed. Use it once the screens are built and you have looked at them."
    ),
    {
        "action": actions.action(_DS_ACTIONS, "What to do."),
        "project": {
            **INT,
            "description": "read / update: which project. Leave it out for this conversation's.",
        },
        "pictures": {
            **LIST_STR,
            "description": "critique: paths of the pictures to judge, as they are now — the ones a "
            "`browser` look gave you.",
        },
        "against": {
            **LIST_STR,
            "description": "critique: pictures of finished screens of the same product, to compare "
            "with. Worth taking one: most of what is wrong with a new page is that it does not match.",
        },
        "asked": {
            **STR,
            "description": "critique: what your person asked for, in their own words, not yours.",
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
            "A plain .html screen uses one as <k-use name=…>; the designing-a-screen skill has how.",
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
    },
    required=("action",),
)
def design(path: Path, args: dict):
    if str(args.get("action") or "").strip() == "show":
        return _show_on_a_canvas(path, args)
    return actions.dispatch("design", path, args, _DS_ACTIONS)


def _show_on_a_canvas(path: Path, args: dict):
    """`design` show, which transcripts hold and the persona once taught: the files it names,
    as a temporary canvas (`aliases.show_as_canvas`).

    Forwarded here rather than by `aliases.RETIRED`, which only redirects a name nothing is
    registered under — and `design` still is, for everything in `_DS_ACTIONS`.
    """
    from kith.tools import aliases, registry

    try:
        answer = registry.require("canvas").run(path, aliases.show_as_canvas(args))
    except ValueError as refused:
        raise ValueError(f"{refused} ({_SHOW_NOTE})") from None
    if isinstance(answer, dict):
        return {**answer, "note": " ".join(filter(None, (answer.get("note"), _SHOW_NOTE)))}
    return answer

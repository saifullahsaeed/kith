"""Which files draw a screen. One answer, for everything that treats a screen differently.

Asked by the check that a changed screen was opened (`services/screens`), by the critic, and by the
design guidance that comes with the first screen file opened. Three lists would drift, and a file
that is a screen to one and not to another is a gap nobody would see.
"""

from __future__ import annotations

from pathlib import PurePath

#: Files whose change can alter what someone sees. Plain ``.js`` and ``.ts`` are left out: most of
#: them draw nothing, and a check that fires on them is one that gets argued with.
_DRAWS = frozenset({".tsx", ".jsx", ".vue", ".svelte", ".astro", ".html", ".htm"})
_STYLES = frozenset({".css", ".scss", ".sass", ".less"})

#: Folders whose files nobody opens as a screen: built output, dependencies, tests.
_NOT_SCREENS = frozenset(
    {"node_modules", "dist", "build", "coverage", "__tests__", "__mocks__", "tests", "test", "e2e", ".git"}
)

#: Name parts that mark a file as about a screen rather than one: ``Card.test.tsx``.
_MARKED = (".test.", ".spec.", ".stories.", ".d.")


def is_screen(path: str | PurePath) -> bool:
    """Whether changing this file can change what a person sees."""
    here = PurePath(path)
    if here.suffix.lower() not in _DRAWS | _STYLES:
        return False
    if any(mark in here.name.lower() for mark in _MARKED):
        return False
    return not any(part in _NOT_SCREENS for part in here.parts[:-1])


def is_style(path: str | PurePath) -> bool:
    """Whether this is a stylesheet, which no one page can be said to be the look of."""
    return is_screen(path) and PurePath(path).suffix.lower() in _STYLES


def is_artboard(path: str | PurePath) -> bool:
    """Whether this is a drawing on a canvas rather than part of a running app."""
    here = PurePath(path)
    return here.name.lower().endswith(".dc.html") or "canvases" in here.parts[:-1]

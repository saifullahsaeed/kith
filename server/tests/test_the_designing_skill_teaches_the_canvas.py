"""The designing-a-screen skill teaches the canvas there is, not the editor there was.

The editor, its inspector and its handles are gone (Task 12): a screen is an artboard on a
`canvas`, one file each, drawn live in a sealed frame by our `.dc.html` runtime. A skill that
still promised "your edits come back as a diff", told him to name parts with `data-k=` handles or
to `show_canvas` a file in `.kith/screens/`, would send him down a path that no longer exists —
and it is the first thing he reads before drawing anything.

The motivating failure (2026-12-20): a design packed boards 13–17 into one `index.html` and linked
stylesheets the old renderer dropped, and the canvas drew it as unstyled text in one frame. So
the skill must make the right shape obvious: one artboard per file, and one shared stylesheet in
the canvas folder that every artboard links.

Its length is held under what it was before this rewrite (27,409 characters, as the brief counts
it), so the rewrite cannot quietly grow what every design turn pays to read.
"""

from __future__ import annotations

import re

from kith import settings

SKILL = settings.SERVER_ROOT / "skills" / "designing-a-screen" / "SKILL.md"
LIMIT = 27_409


def _text() -> str:
    return SKILL.read_text(encoding="utf-8")


def test_it_teaches_the_canvas_tool_and_its_working_order():
    text = _text()
    assert "`canvas`" in text or "canvas(" in text
    assert re.search(r"canvas\b[^\n]{0,40}\bopen\b", text), "the skill never says to `canvas` open"
    assert re.search(r"canvas\b[^\n]{0,40}\badd\b", text), "the skill never says to `canvas` add"


def test_it_teaches_the_artboard_format():
    text = _text()
    for word in ("sc-for", "sc-if", "dc-import", "data-props", "renderVals"):
        assert word in text, f"the skill does not teach {word}"


def test_it_makes_one_artboard_per_file_and_a_shared_stylesheet_obvious():
    text = _text()
    assert re.search(r"one artboard per file", text, re.I)
    assert 'href="styles.css"' in text


def test_nothing_of_the_editor_is_left():
    text = _text()
    lowered = text.lower()
    for gone in ("inspector", "edits come back", "show_canvas", "data-k=", "the editor", ".kith/screens"):
        assert gone not in lowered, f"the skill still says {gone!r}"
    # `design` show was the old way to put a screen in front of him; `canvas` open is the way now.
    assert 'action="show"' not in text


def test_it_is_no_longer_than_it_was():
    text = _text()
    assert len(text) < LIMIT, f"{len(text)} characters"


def test_the_format_rules_are_the_ones_the_runtime_keeps():
    """Four rules a review found the skill had wrong or missing, each of which Kith acts on."""
    text = _text()
    # The canvas adds the runtime tag when a file forgot it; the skill still teaches the tag.
    assert '<script src="./support.js">' in text
    assert re.search(r"canvas adds it", text), "the skill never says the canvas adds a missing runtime tag"
    # Walking through a missing middle key is an error; only a missing last key renders empty.
    assert re.search(r"middle key[^.]{0,80}error", text), (
        "the skill never says a missing middle key is an error"
    )
    # A select's options are written out, since sc-for cannot sit in a <select>.
    assert re.search(r"<select>[^.]{0,120}<option>", text), "the skill gives no <select> alternative"
    # `$preview` sizes an add only when the file already exists; in the taught order, `size` does.
    assert re.search(r"\$preview[^.]{0,160}already", text), "the skill oversells $preview"

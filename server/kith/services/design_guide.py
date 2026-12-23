"""What makes a screen good, arriving with the first screen file opened.

On 2026-12-22 three agents edited a product's screens 41 times, and the guidance on screens was in
a skill none of them opened. The same agents did follow the folder's `AGENTS.md`, because nobody
has to open that: it comes attached to the first file under it (`services/instructions`). So this
is attached the same way, to the first file that draws a screen (`domain/screen_files`) he reads,
writes or edits in a conversation:

* the `building-a-screen` skill, as it is installed here. His person may have edited it, and one
  they deleted is not brought back;
* then the project's own design conventions, when somebody has written any. Last, because they win.

An artboard brings neither. A drawing on a canvas has the `designing-a-screen` skill, which sends
him to this text before the plan.

Everything about *how* is `instructions`' bargain, kept to the letter: once for a conversation, by
the same ledger (`touched.shown`), so either comes back when it changes and an agent, which is a
conversation of its own, is shown it whatever its handler has read; the same caps on one file and
on one result, which the two share; and never an error, because the read it hangs on has worked.
"""

from __future__ import annotations

from pathlib import Path, PurePath

from kith.domain import screen_files
from kith.infra import workspace
from kith.infra.workspace.git import project_of
from kith.kernel import session_context
from kith.services import instructions, skills, touched

#: The skill that holds the text.
SKILL = "building-a-screen"

#: Where a project keeps its design conventions, under any folder between a screen and the
#: repository's top: beside the design system, which `design` update writes to the first of these
#: or, for a project that keeps its system in the open, to the second.
CONVENTIONS = (".kith/design/conventions.md", "design/conventions.md")

#: Key in `session_context.turn_notes()`: what this turn has been shown.
_SHOWN = "design_guide_shown"

_HEAD = (
    "[You have a real screen open. This is how a screen is built here, and it comes once, with the "
    "first screen file you open; you do not need to open the skill. Where the project's own "
    "conventions are below it, they win.]"
)


def in_project(target: Path | str) -> PurePath:
    """``target`` as its own project sees it. What a file is called for is judged from inside: a
    project kept under `~/build/` or `~/testing/` is not made of built output, or of tests."""
    project = project_of(target)
    if project is None:
        return PurePath(target)
    try:
        return Path(target).resolve().relative_to(project)
    except (OSError, ValueError):
        return PurePath(target)


def is_real_screen(target: Path | str) -> bool:
    """Whether this file draws part of a running app, rather than nothing or a canvas."""
    return screen_files.is_screen(in_project(target)) and not screen_files.is_artboard(target)


def conventions(target: Path) -> Path | None:
    """The design conventions nearest to ``target``, or None when its project has none written."""
    for folder in instructions.folders(target):
        for place in CONVENTIONS:
            if (folder / place).is_file():
                return folder / place
    return None


def attach(agent_db: Path, wanted: list[str], beside: str = "") -> str:
    """The guidance for the screens among ``wanted`` that this work has not been shown, or "".

    ``beside`` is what the same result already carries, which counts towards the cap on it.
    """
    try:
        return _attach(agent_db, wanted, beside)
    except Exception:
        return ""


def _attach(agent_db: Path, wanted: list[str], beside: str) -> str:
    targets = [Path(workspace.resolve(one)) for one in wanted if str(one or "").strip()]
    screens = [one for one in targets if is_real_screen(one)]
    if not screens:
        return ""
    shown_now: set[str] = session_context.turn_notes().setdefault(_SHOWN, set())
    asked = {instructions._real(one) for one in targets}
    skill = skills.root() / SKILL / skills.MANIFEST
    if SKILL in session_context.turn_notes().get("skills_read", ()):
        # Opened by hand a moment ago, so it is above already (`tools/skills.read_skill`).
        shown_now.add(instructions._real(skill))
        touched.shown(agent_db, str(skill))

    blocks: list[str] = []
    left_out: list[Path] = []
    used = len(beside)
    for found in dict.fromkeys([skill, *filter(None, map(conventions, screens))]):
        real = instructions._real(found)
        if real in shown_now or real in asked or touched.has_seen(agent_db, str(found)):
            continue
        text, extent = instructions._clipped(_body(found))
        if not text:
            continue
        if left_out or (used and used + len(text) > instructions.RESULT_CHARS):
            left_out.append(found)
            continue
        used += len(text)
        shown_now.add(real)
        blocks.append(f"===== {instructions._named(found)} =====\n{text}")
        if extent:
            blocks[-1] += f"\n… (lines {extent} shown — read `{found}` for the rest)"
        touched.shown(agent_db, str(found), extent)

    if left_out:
        blocks.append(
            "Also here, not shown for room — read before changing how a screen looks:\n"
            + "\n".join(f"- `{one}`" for one in left_out)
        )
    return "\n\n".join([_HEAD, *blocks]) if blocks else ""


def _body(found: Path) -> str:
    """The text of one, without the frontmatter a skill opens with; "" when it is not there."""
    text = instructions._read(found)
    if text and found.name == skills.MANIFEST:
        try:
            text = skills.split_frontmatter(text)[1]
        except skills.SkillError:
            pass  # their edit broke the heading of it, which is no reason to lose the rest
    return text.strip()

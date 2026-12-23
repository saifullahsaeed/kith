"""What the person corrected about how things look, kept as a rule.

One of the checks `services/finishing` asks. A correction that is only fixed is made again: the
person says a card has no padding, that card gets some, and the next screen built on the same card
ships the same way (2026-12-22). What stops it is a line in the project's design conventions, which
come with the first screen file anyone opens there (`services/design_guide`), or a test.

**Hearing one.** :func:`heard` is given every message as it is written to the transcript
(`conversations.record`), which is the one place all of the person's go through: typed, sent while a
turn runs, held for after one, or written to an agent. Mail between agents and what the harness says
pass through it too, and are told apart by who sent them.

:func:`complaint` decides, sentence by sentence, on the person's own words only. The caption of a
picked element, quotes, code and links are taken out first. It is made to miss rather than to
invent, because a check that fires on "make sure nothing overlaps" is one that gets argued with:

* words that can only be about a layout (`no padding`, `crammed`, `misaligned`) are enough alone;
* words that can be about anything (`too small`, `inconsistent`, `looks bad`) need something on a
  screen named in the same sentence, or an element picked, or "it" when a canvas is in front of them
  or the last file changed here was a screen;
* asking for a change (`make this bigger`) counts only about a picked element;
* an instruction, a condition or a yes-or-no question is not a complaint.

It reads English, and it is patterns: a complaint put another way is not heard, and nothing is lost
by that but the reminder.

**Asking.** :func:`hold` never blocks. It asks when screens of a running app were changed after a
correction and no rule was written after it, once for each batch of corrections. Writing the rule settles them, and
the record then says where (``kept``).
"""

from __future__ import annotations

import re
from pathlib import Path

from kith.domain import screen_files
from kith.domain.finishing import Hold
from kith.engine.code.search import is_test
from kith.infra.workspace.git import project_of
from kith.infra.workspace.paths import base_dir
from kith.services import design_guide, evidence, instructions

#: The most of what they said that is kept, and the most of each that is quoted back.
_KEPT_CHARS = 300
_QUOTED_CHARS = 140
#: The most corrections quoted in one question.
_QUOTED = 3

#: Their own words past this are something pasted in, which can say "too small" on every page.
_LONGEST = 4_000


# --------------------------------------------------------------------------- #
# Hearing one
# --------------------------------------------------------------------------- #


def heard(conversation_id: str, text: str, extra: dict | None = None) -> None:
    """Note a correction, if this message from the person is one. Never raises.

    ``extra`` is what the message is recorded with: who sent it, when it was not simply typed here,
    and what they were looking at on the canvas.
    """
    try:
        extra = extra or {}
        if (extra.get("from") or {"kind": "person"}).get("kind") != "person":
            return  # an agent's handler, whose messages are recorded as its person's are
        words = complaint(text, extra.get("canvas"), lambda: _screen_changed_last(conversation_id))
        if words:
            evidence.note(conversation_id, "correction", {"words": _short(words, _KEPT_CHARS)})
    except Exception:
        return


def _screen_changed_last(conversation_id: str) -> bool:
    """Whether "it" can be a screen: the last thing changed here was one, in an app or drawn."""
    changed = evidence.last(conversation_id, "edit") or {}
    return any(screen_files.is_screen(design_guide.in_project(one)) for one in changed.get("paths") or [])


def _span(name: str) -> str:
    """A code span, fenced as `ui/src/lib/browser-pick.ts` fences what came from a page."""
    return rf"(?<!`)(?P<{name}>`+)(?!`).+?(?<!`)(?P={name})(?!`)"


#: The caption a picked element puts in the box (`noteFor` in `browser-pick.ts`): which picker, the
#: element, its size, where it is, and the words on it. What the person types follows on that line.
_CAPTION = re.compile(
    r"\[from the (?:browser|canvas)\] "
    rf"(?:a component|\d+×\d+|{_span('element')}(?: · \d+×\d+)?)"
    rf"(?: on <[^<>\s]*>| in {_span('file')})?"
    rf"(?: — {_span('label')})?"
)

#: Everything in a message that is not the person saying something: code, what they quoted from a
#: reply, the heading an agent reads their message under, the names of attachments, links.
_NOT_THEIRS = (
    re.compile(r"```.*?(?:```|\Z)", re.S),
    re.compile(r"^>.*$", re.M),
    re.compile(r"^\[(?:From your person|attached [^\n]*)\]$", re.M),
    re.compile(_span("code")),
    re.compile(r"https?://\S+"),
)

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")

#: Things on a screen, for the words that could be about anything.
_ON_SCREEN = re.compile(
    r"\b(?:pages?|screens?|cards?|rows?|columns?|tables?|buttons?|icons?|labels?|text|fonts?|"
    r"headings?|headers?|titles?|footers?|sidebars?|menus?|nav(?:bar|igation)?|tabs?|panels?|"
    r"modals?|dialogs?|pop-?ups?|forms?|fields?|inputs?|box(?:es)?|borders?|badges?|chips?|logos?|drop-?downs?|"
    r"images?|avatars?|spacing|padding|margins?|gaps?|layouts?|colou?rs?|designs?|ui|interface|"
    r"dashboards?|banners?|tooltips?|toolbars?|charts?|sections?|alignment)\b",
    re.I,
)

#: The room around things, unless it is the name of something in the code.
_SPACE = (
    r"(?:paddings?|margins?|spacing|white ?space|breathing (?:room|space)|gaps?|alignment|"
    r"space (?:between|around|inside|above|below))\b(?! (?:helper|function|token|variable|prop|class|scale))"
)
_CENTRED = r"cent(?:ered|red)"
_DISLIKE = r"\b(?:don'?t like|do not like|didn'?t like|hate)"

#: Said of a layout and of nothing else.
_LAYOUT = re.compile(
    rf"\b(?:no|not enough|zero|missing|hardly any|barely any|too much|too little|"
    rf"needs? (?:more|less|some)) (?:\w+ )?{_SPACE}"
    rf"|\bfix the (?:\w+ )?{_SPACE}"
    rf"|\b(?:{_SPACE}|(?:layout|design|styling|colou?rs?)\b)[^,;]{{0,40}}?\b(?:is|are|looks?|seems?) "
    r"(?:\w+ )?(?:missing|wrong|off|gone|uneven|bad|broken|ugly|a mess)\b"
    rf"|\b(?:mis-?|un-?)all?igned\b|\bnot (?:\w+ )?(?:all?igned|lined up|{_CENTRED})\b"
    r"|\bout of line\b|\boff[- ]cent(?:er|re)\b"
    r"|\bcram+ed\b|\bcramped\b|\bsquashed\b|\bsquished\b"
    r"|\b(?:touch(?:es|ing)?|stuck (?:to|against)|(?:right )?(?:up )?against) the (?:edge|border)s?\b"
    rf"|{_DISLIKE} (?:how|the way) .{{1,60}}\blooks?\b"
    rf"|{_DISLIKE} (?:the|this) (?:look|design|layout|spacing|colou?rs?|font)\b",
    re.I,
)

#: Said of anything, so only a complaint about a look when it is about something on a screen.
_ANYTHING = re.compile(
    r"\btoo (?:small|big|large|wide|narrow|tall|tight|close|dense|busy|dark|bright|bold|plain|empty|"
    r"crowded|cluttered)\b"
    r"|\b(?:looks?|feels?) (?:\w+ ){0,2}(?:bad|ugly|off|wrong|weird|odd|broken|awful|terrible|horrible|"
    r"cheap|messy|empty|dated|unfinished|generic|inconsistent)\b"
    r"|\b(?:doesn'?t|does not|don'?t) (?:look|feel) (?:\w+ )?(?:good|right|nice|great|designed|finished)\b"
    r"|\binconsist[ea]nt\b|\bugly\b|\bcluttered\b|\bcrowded\b|\boverlap(?:s|ping|ped)?\b"
    r"|\bcut[- ]?off\b|\bclipped\b|\boverflow(?:s|ing)?\b|\bhard to read\b|\bunreadable\b"
    r"|\b(?:doesn|don)'?t (?:line up|align)\b",
    re.I,
)

#: What is behind a screen, which has fields, tables and text of its own.
_BEHIND = re.compile(
    r"\b(?:api|endpoint|quer(?:y|ies)|database|schema|json|csv|backend|code|function|helper|tests?|"
    r"types|responses?|reply|docs?|spec)\b",
    re.I,
)

#: Asking for a different look, which is a correction only of something already there: an element
#: they picked.
_CHANGE = re.compile(
    r"\b(?:bigger|smaller|larger|wider|narrower|taller|shorter|bolder|lighter|darker|thicker|thinner|"
    rf"closer|denser|tighter|looser|{_CENTRED}|aligned)\b"
    rf"|\b(?:more|less|add|remove|reduce|increase) (?:\w+ )?"
    rf"(?:{_SPACE}|(?:space|room|borders?|shadow|contrast)\b)"
    r"|\bmove (?:it|this|that|them|the \w+) (?:\w+ )?(?:left|right|up|down|above|below|under|next to)\b",
    re.I,
)

#: Before a complaint in the same clause, these make it an instruction, a condition or a denial.
_NOT_SAID = re.compile(
    r"\b(?:make sure|ensure|check (?:that|if|for)|avoid|without|prevent|never|nothing|no|not|"
    r"don'?t|do not|isn'?t|aren'?t|shouldn'?t|if|whether|unless|in case|so that|use|"
    r"when(?! (?:i|you|we)\b))\b",
    re.I,
)

#: Where one clause ends and the next begins, so "not bad, but too small" is heard.
_CLAUSE = re.compile(r"[,;:]|\b(?:but|though|although|however|because|yet)\b", re.I)

#: A question that asks whether, or which, rather than why.
_ASKS = re.compile(
    r"^\W*(?:(?:and|so|but|ok|okay) )?(?:is|are|was|were|does|do|did|has|have|should|which|what|who|"
    r"where|how (?:much|many))\b",
    re.I,
)

#: The complaint is about "it", whatever that is.
_IT = re.compile(
    r"(?:^|\b(?:it|this|that|they|these|those|everything))"
    r"(?:'?s|'?re)?(?:\W+(?:is|are|still|all|just|really|now|so|a bit|way|much))*\W*$",
    re.I,
)


def complaint(text: str, view: dict | None = None, screen_is_it=lambda: False) -> str:
    """The sentences of ``text`` that say something looks wrong, as they were written, or "".

    ``view`` is what was in front of them on the canvas (`canvas_view`): an element picked there is
    a picked element, the stickies they wrote are their words about a drawing, and "it" is the
    drawing. With no canvas in front, ``screen_is_it`` answers whether "it" can be a screen, and is
    only asked when that is what decides.
    """
    view = view if isinstance(view, dict) else {}
    is_it = (lambda: True) if view else screen_is_it
    own, captions = _CAPTION.subn(" ", str(text or ""))
    for one in _NOT_THEIRS:
        own = one.sub(" ", own)
    picked = bool(captions or view.get("picked"))
    if len(own) > _LONGEST and not picked:
        own = ""
    wrong = [one for one in _sentences(own) if _says_wrong(one, picked, is_it)]
    for note in view.get("notes") or []:
        wrong += [one for one in _sentences(str(note)) if _says_wrong(one, False, is_it)]
    return " ".join(wrong)


def _sentences(text: str) -> list[str]:
    return [" ".join(one.split()) for one in _SENTENCE.findall(text) if one.strip()]


def _says_wrong(sentence: str, picked: bool, screen_is_it) -> bool:
    """Whether one sentence says a look is wrong. ``picked``: they pointed at what it is about."""
    if sentence.endswith("?") and _ASKS.match(sentence):
        return False
    if any(_meant(sentence, one.start()) for one in _LAYOUT.finditer(sentence)):
        return True
    for one in _ANYTHING.finditer(sentence):
        if not _meant(sentence, one.start()):
            continue
        if picked or (_ON_SCREEN.search(sentence) and not _BEHIND.search(sentence)):
            return True
        if _IT.search(sentence[: one.start()]) and screen_is_it():
            return True
    return picked and any(_meant(sentence, one.start()) for one in _CHANGE.finditer(sentence))


def _meant(sentence: str, at: int) -> bool:
    """Whether what starts ``at`` is stated, rather than ruled out by the clause before it."""
    return not _NOT_SAID.search(_CLAUSE.split(sentence[:at])[-1])


# --------------------------------------------------------------------------- #
# Asking for the rule
# --------------------------------------------------------------------------- #


def hold(conversation_id: str) -> Hold | None:
    """What they corrected, when screens were changed after it and no rule was written since.

    Screens of a running app. Correcting a drawing is what a canvas is for, and a question after
    every round of it would be one he learns to talk past, so those wait for the screen to be built:
    then they are asked about together, as what the drawing settled.
    """
    waiting = _unkept(conversation_id)
    if not waiting:
        return None
    edits = evidence.all_of(conversation_id, "edit", after=waiting[0]["id"])
    due: list[dict] = []
    screens: list[str] = []
    for one in waiting:
        since = [str(path) for edit in edits if edit["id"] > one["id"] for path in edit.get("paths") or []]
        rule = next(filter(_is_rule, since), "")
        if rule:
            kept = {"words": one["words"], "kept": rule, "of": one["id"]}
            evidence.note(conversation_id, "correction", kept)
        elif changed := [path for path in since if design_guide.is_real_screen(path)]:
            due.append(one)
            screens = changed
    if not due:
        return None

    newest = due[-1]["id"]
    asked = _asked_before(conversation_id, newest)
    fresh = [one for one in due if one["id"] > asked]
    quoted = ", ".join(f"“{_short(one['words'], _QUOTED_CHARS)}”" for one in fresh[-_QUOTED:])
    more = f", and {len(fresh) - _QUOTED} more before" if len(fresh) > _QUOTED else ""
    return Hold(
        key="corrections",
        said=(
            f"Your person corrected how this looks ({quoted}{more}), you changed "
            "screens after that, and no rule was written, so the next screen can go wrong the same "
            f"way. Add one line for it to the project's design conventions: {_the_call(screens)}. "
            "Where a test can catch it, add the test too. If it is about this screen only, say that "
            "in one sentence of your answer instead."
        ),
        about=str(newest),
    )


def _the_call(screens: list[str]) -> str:
    """The call that writes the line, ready to send.

    To the file rather than through `design` update. That is refused in a project with no design
    system, which wants a colour first and is what most real apps are; where there is one it
    replaces the whole file, so one line sent to it is every other line lost.
    """
    rules = _conventions(screens)
    if rules.is_file():
        lines = '"old": "<its last line>", "new": "<its last line, then the new one>"'
        return f'`edit_files(edits=[{{"path": "{rules}", {lines}}}])`'
    return f'`write_file(path="{rules}", content="- <the rule>")`'


def _conventions(screens: list[str]) -> Path:
    """Where the design conventions of the project these screens are in are, or would go.

    The newest screen decides, and the folder this conversation works in when none is in a project
    that is still there (an agent's copy, once it is merged). The workspace is a repository of its
    own, so what is found by walking up may be its conventions, which every product there reads:
    only one inside the project counts.
    """
    places = [base_dir() / one for one in design_guide.CONVENTIONS]
    for one in reversed(screens):
        project = project_of(one)
        if project is not None and Path(one).parent.is_dir():
            written = design_guide.conventions(Path(one))
            if written is not None and written.resolve().is_relative_to(project):
                return written
            return project / design_guide.CONVENTIONS[0]
    return next((one for one in places if one.is_file()), places[0])


def _unkept(conversation_id: str) -> list[dict]:
    """The corrections no rule has been written for, oldest first.

    Writing one down appends a second event naming the first (``of``), since the record is only ever
    added to.
    """
    said = evidence.all_of(conversation_id, "correction")
    kept = {one.get("of") for one in said if "kept" in one}
    return [one for one in said if "kept" not in one and one["id"] not in kept]


def _asked_before(conversation_id: str, newest: int) -> int:
    """The newest correction an earlier question covered. What it asked about has had its answer,
    even if that was "this screen only", so a new correction is asked about on its own."""
    held = [one for one in evidence.all_of(conversation_id, "held") if one.get("key") == "corrections"]
    covered = [int(one["about"]) for one in held if str(one.get("about") or "").isdigit()]
    return max((one for one in covered if one < newest), default=0)


def _is_rule(path: str) -> bool:
    """Whether writing this file is writing something down for next time: a test, or a file of
    rules. Not `.kith/memory.md`, which is written for every kind of reason."""
    here = design_guide.in_project(path)
    if is_test(here.as_posix()) or here.name in (*instructions.NAMES, ".cursorrules"):
        return True
    if here.suffix.lower() not in (".md", ".mdc"):
        return False
    said = here.stem.lower()
    return "rules" in said or "conventions" in said or "rules" in here.parts[:-1]


def _short(words: str, most: int) -> str:
    return words if len(words) <= most else words[: most - 1].rstrip() + "…"

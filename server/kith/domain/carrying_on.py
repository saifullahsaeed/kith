"""Told to do everything, and ending on "want me to do the rest?": the words of each, read apart.

Two questions for `services/open_steps`: did the person's message tell him to do all of it, and does
his answer end on an offer to. Both are read from words, which is guessing, so both are narrow on
purpose. A miss costs what it cost before. A wrong yes sends a finished turn back to argue, so a
question, a condition, a choice between two things, or anything that needs their approval is a no.
"""

from __future__ import annotations

import re

#: A line they quoted, or code: somebody else's words, or nobody's.
_NOT_SAID = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`|^\s*>.*$", re.DOTALL | re.MULTILINE)
_SENTENCES = re.compile(r"(?<=[.!?…])\s+|\n+")

_STOP = r"(?:don't|dont|do not|never) stop\b"
#: "stop asking" and "don't stop until I say so" hold nothing back, and read as though they do.
_GOES_ON = re.compile(rf"{_STOP}(?:\s+(?:until|till) i\b)?|\bstop (?:asking|waiting)\b")
#: The person keeping a say in it: whatever else the message tells him, he is to stop somewhere.
_KEEPS_A_SAY = re.compile(
    r"\b(?:ask|check with|show|wait for) me\b[^.\n]*\b(?:first|before|each|every)\b|\btell me (?:first|before)\b"
    r"|\bbefore you (?:do|start|touch|change|go|continue|carry|build|move)\b|\bwait (?:for|until|till)\b"
    r"|\b(?:until|till|unless) i\b|\bone at a time\b|\bstop\b|\bexcept\b|\bapart from\b"
    r"|\bbut (?:not|don't|dont|leave)\b|\bhold on\b|\bjust (?:plan|list)\b"
)

_DO = (
    r"(?:do|fix|build|finish|implement|complete|handle|apply|add|tackle"
    r"|(?:go ahead|go|carry on|continue|proceed) with)"
)
_THEM = r"(?:them|it|these|those)"
_HOW_MANY = r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten)"
_THE_LOT = (
    rf"(?:{_THEM} all|all(?: of)? (?:{_THEM}|this|that)|all (?:of )?(?:the )?{_HOW_MANY}|all|everything"
    r"|(?:all )?the rest(?: of (?:them|it|these|those|the \w+))?)"
)
_LEFT = r"(?:not (?:yet )?(?:done|built|finished)|undone|left|open|missing|remaining|unfinished|pending)"
#: What may follow "do all of them" for it still to mean all of them. Anything else narrows it:
#: "do all the tests pass", "fix it all the way to the left", "add everything to the readme".
_AND_NO_MORE = (
    r"(?=\W*(?:$|please\b|now\b|then\b|and\b|today\b|tonight\b|until\b|till\b|before you\b|without\b"
    r"|in one go\b|at once\b|in order\b|in parallel\b|one by one\b|end[- ]to[- ]end\b|that\b|which\b|you found\b"
    r"|you listed\b|on (?:the|your|this|that) (?:list|plan)\b))"
)
#: What may stand before and after "all of them" when those words are the whole of what was said.
_LEAD = r"(?:(?:yes|yep|yeah|ok|okay|sure|please|and|just|no|i want|go|do)\W+)*"
_TRAIL = r"\W*(?:please|now|then|thanks|in one go|at once)?\W*$"

_ALL_OF_IT = [
    re.compile(one)
    for one in (
        rf"\b{_DO} {_THE_LOT}\b{_AND_NO_MORE}",
        rf"^{_LEAD}all (?:of )?(?:{_THEM}|(?:the )?{_HOW_MANY})\b{_TRAIL}",
        rf"\b{_DO} (?:whatever|what|anything|everything)(?:'s| is| isn't| remains)?(?: still)? {_LEFT}\b",
        rf"^{_LEAD}(?:whatever|anything|everything)(?: that)?(?:'s| is)(?: still)? {_LEFT}\b.*\b{_DO}\b",
        rf"\b{_STOP}(?=\W*(?:$|until|till|before|and\b|now\b|please|here|there|at\b))",
        r"\b(?:carry on|keep going)\b(?=\W*(?:$|until|till|and\b|then\b|now\b|please))",
        rf"^{_LEAD}(?:continue|go on|proceed){_TRAIL}",
        r"\b(?:do|build|finish|implement|complete|take)\b.*\bend[- ]to[- ]end\b(?=\W*(?:$|and\b|now\b|please))",
    )
]
#: Said about him rather than to him, or taken back: "you did not do all of them", "if you do it all".
_NOT_AN_ORDER = re.compile(
    r"\b(?:not|never|no need|\w+n't|dont|you (?:said|would|could|can|did|have|should)|did you|do you|if"
    r"|i(?:'ll| will| can| did))\b"
)
_A_QUESTION = re.compile(r"^\W*(?:why|how|when|where|who|which|did|does|is|are|was|were|has|have)\b")


def go_ahead(words: str) -> bool:
    """Whether this message tells him to do everything there is, with nothing held back."""
    said = _plain(words)
    if not said or _KEEPS_A_SAY.search(_GOES_ON.sub(" ", said)):
        return False
    for sentence in _SENTENCES.split(said):
        if sentence.rstrip().endswith("?") or _A_QUESTION.match(sentence):
            continue
        for clause in re.split(r"[;:]\s*|(?<=\w), (?!do\b|that\b)", sentence):
            for one in _ALL_OF_IT:
                found = one.search(clause)
                if found and not _NOT_AN_ORDER.search(clause[: found.start()]):
                    return True
    return False


_OFFERS = re.compile(
    r"\bwant me to\b|\bwould you like me to\b|\blike me to\b|\bshall i\b"
    r"|\bshould i (?:go|do|start|carry|continue|build|fix|finish|take|add|also)\b"
    r"|\bsay (?:the word|so and i)\b|\bif you(?:'d)? (?:want|like),? i\b|\bnext,? i can\b"
    r"|\bi can \w+ .*\b(?:next|if you(?:'d)? (?:want|like))\b"
)
#: Offered out of politeness: to say more about what is done, or to take some of it back.
_COURTESY = re.compile(
    r"\banything\b|\b(?:explain|walk|show|tell|describe|summari[sz]e|compare|change|adjust|tweak|revert|undo)\b"
)
#: An offer that names nothing itself, so what it is about stands in the paragraph before it.
_POINTS_BACK = re.compile(
    r"\b(?:that|it|this|them|those|these|rest|remaining|others?|next (?:one|step)|the word|say so|go on|carry on"
    r"|continue|go ahead)\b"
)
#: Work he names as left, and says waits on nobody.
_STILL_TO_DO = re.compile(
    r"\bstill to do\b|\bwhat(?:'s| is) left\b|\bleft to do\b|\bnot (?:yet )?(?:done|built)\b|\bremaining\b"
)
_NEEDS_NOBODY = re.compile(
    r"\bneeds? nothing from you\b|\bnothing (?:is )?(?:needed|required) from you\b"
    r"|\b(?:doesn't|does not|don't|do not) need (?:anything from )?you\b"
)
_NOTHING_LEFT = re.compile(
    r"\b(?:nothing|none)(?: else| more)?(?: is)? (?:left|remains|remaining|still to do)\b"
)
#: What he may not do on his own word, in the forms an offer uses: "pushed" is a report, "push" is one
#: of these. Wider than it need be, because the cost of a miss here is a deploy nobody asked for.
_THEIR_CALL = re.compile(
    r"\b(?:deploy|push|merg|publish|releas|ship|delet|remov|drop|wip|eras|reset|overwrit|restart|terminat|revok"
    r"|destroy|purg|truncat|kill|uninstall|migrat|forc|clear|clean|empty|expir|disabl|revert|replac|rotat"
    r"|pay|buy|spend|purchas|subscrib|upgrad|charg|send|email|e-mail|messag|post|submit|invit|announc)"
    r"(?:e|ping|ing|ment|ion)?\b|\b(?:go|goes|going) live\b|\b(?:roll|tear|tak|shut|switch)(?:e|ing)? "
    r"(?:\w+ ){0,3}?(?:out|back|down|off|over)\b"
    r"|\$\d|\bcosts?\b|\bprod(?:uction)?\b|\bapprov\w*\b|\bpermission\b"
)
_TWO_ROADS = re.compile(r"\bor\b")


def offer(answer: str) -> str:
    """The words this answer ends on that offer to go on, or "" when it does not.

    Only its last two paragraphs: an offer above those was followed by something, and is not what the
    person is left with.
    """
    parts = [part.strip() for part in re.split(r"\n\s*\n", _NOT_SAID.sub(" ", answer or "")) if part.strip()]
    closing = parts[-2:]
    for at in range(len(closing) - 1, -1, -1):
        for sentence in reversed(_SENTENCES.split(closing[at])):
            plain = _plain(sentence)
            if not _OFFERS.search(plain):
                continue
            about = "\n".join(closing if _POINTS_BACK.search(plain) else [closing[at]])
            if _COURTESY.search(plain) or _TWO_ROADS.search(plain) or _THEIR_CALL.search(_plain(about)):
                return ""
            return sentence.strip()
    said = _plain("\n".join(closing))
    if not _NEEDS_NOBODY.search(said) or not _STILL_TO_DO.search(said):
        return ""
    if _NOTHING_LEFT.search(said) or _THEIR_CALL.search(said):
        return ""
    named = (one.strip() for part in closing for one in _SENTENCES.split(part))
    return next((one for one in named if _NEEDS_NOBODY.search(_plain(one))), "")


def _plain(words: str) -> str:
    """Lower case, straight quotes, and only what the writer said themselves."""
    return _NOT_SAID.sub(" ", words or "").replace("’", "'").lower().strip()

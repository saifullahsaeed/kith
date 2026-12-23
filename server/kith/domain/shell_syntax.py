"""The shape of a shell command: its words, its quotes, its loops. Nothing here is run.

Only the grammar. What the words come to once variables are filled in, and which programs a command
starts, is `domain/shell_reading`. Written here rather than taken from `shlex` because the commands
that matter most are the ones `shlex` cannot see into: a loop over names, a heredoc, a command inside
`$(…)`.

Never raises and always finishes. It is read in front of every command, so an unclosed quote is read
to the end of the text, and a word that makes no sense where it stands is stepped over.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_BLANK = " \t\r"
_ENDS_A_WORD = " \t\r\n;|&<>()"
_OPERATORS = (";;&", "&&", "||", ";;", ";&", "|&", "|", "&", ";", "(", ")")
_REDIRECT = re.compile(r"&>>|&>|(?:\d+)?(?:<<<|<<-|<<|<>|<&|<|>>|>&|>\||>)")
_NAME = re.compile(r"[A-Za-z_]\w*|\d|[@*#?$!-]")
_ASSIGNS = re.compile(r"([A-Za-z_]\w*)(?:\[[^\]]*\])?(\+?)=")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"'}
#: How deep `( ( ( …` is followed. Past it the text is stepped over instead of descended into.
_DEEPEST = 40


def listed(text: str) -> frozenset[str]:
    """A table of words, written as the line of words it is."""
    return frozenset(text.split())


@dataclass(frozen=True)
class Part:
    """One piece of a word: ``text``, a ``var`` (what is inside ``${…}``) or a ``sub``
    (the command inside ``$(…)``)."""

    kind: str
    value: str
    quoted: bool = False


@dataclass
class Token:
    kind: str  # "word", "op" or "redirect"
    text: str
    start: int
    end: int
    parts: list[Part] = field(default_factory=list)
    #: The words of ``NAME=(a b c)``.
    array: list[Token] | None = None
    #: For a redirect: the file, or a heredoc's tag, and then the heredoc's own text.
    target: Token | None = None
    body: list[Part] | None = None

    @property
    def bare(self) -> str:
        """The word when it is plain unquoted text, which is the only way a keyword is written."""
        if self.kind == "word" and len(self.parts) == 1 and self.parts[0].kind == "text":
            return "" if self.parts[0].quoted else self.parts[0].value
        return ""


class _Lexer:
    def __init__(self, text: str) -> None:
        self.text, self.size, self.at = text, len(text), 0
        self.tokens: list[Token] = []
        self._owed: list[Token] = []  # heredocs named on this line, whose text starts on the next

    def read(self) -> list[Token]:
        while self.at < self.size:
            before = self.at
            self._step()
            if self.at <= before:
                self.at = before + 1
        return self.tokens

    def _step(self) -> None:
        text, at = self.text, self.at
        char = text[at]
        if char in _BLANK:
            self.at += 1
        elif text.startswith("\\\n", at):
            self.at += 2
        elif char == "#":
            end = text.find("\n", at)
            self.at = self.size if end < 0 else end
        elif char == "\n":
            self._add("op", "\n", at, at + 1)
            self._heredocs()
        elif (found := _REDIRECT.match(text, at)) and text[found.end() : found.end() + 1] != "(":
            self._redirect(found.group())
        elif operator := next((one for one in _OPERATORS if text.startswith(one, at)), ""):
            self._add("op", operator, at, at + len(operator))
        else:
            self.tokens.append(self._word())

    def _add(self, kind: str, text: str, start: int, end: int) -> Token:
        token = Token(kind, text, start, end)
        self.tokens.append(token)
        self.at = end
        return token

    def _redirect(self, written: str) -> None:
        operator = written.lstrip("0123456789")
        token = self._add("redirect", operator, self.at, self.at + len(written))
        while self.at < self.size and self.text[self.at] in _BLANK:
            self.at += 1
        if self.at < self.size and self.text[self.at] not in "\n;|&<>)":
            token.target = self._word()
            token.end = self.at
        if operator in ("<<", "<<-") and token.target is not None:
            self._owed.append(token)

    def _heredocs(self) -> None:
        for token in self._owed:
            tag = "".join(one.value for one in token.target.parts) if token.target else ""
            raw = any(one.quoted for one in token.target.parts) if token.target else False
            lines: list[str] = []
            while self.at < self.size:
                end = self.text.find("\n", self.at)
                end = self.size if end < 0 else end
                line = self.text[self.at : end]
                self.at = min(self.size, end + 1)
                line = line.lstrip("\t") if token.text == "<<-" else line
                if line == tag:
                    break
                lines.append(line + "\n")
            body = "".join(lines)
            token.body = [Part("text", body, True)] if raw else quoted_parts(body)
        self._owed = []

    # ── words ─────────────────────────────────────────────────────────────────

    def _word(self) -> Token:
        start, parts = self.at, []
        token = Token("word", "", start, start, parts)
        while self.at < self.size:
            char = self.text[self.at]
            if char in "<>" and self.text[self.at + 1 : self.at + 2] == "(":
                self.at += 1
                parts.append(Part("sub", self._until_closed("(", ")")))
            elif char == "(" and _ASSIGNS.fullmatch(self.text[start : self.at]):
                inside = self._until_closed("(", ")")
                token.array = [one for one in _Lexer(inside).read() if one.kind == "word"]
                break
            elif char in _ENDS_A_WORD:
                break
            else:
                self._piece(char, parts)
        token.end, token.text = self.at, self.text[start : self.at]
        token.parts = _joined(parts)
        return token

    def _piece(self, char: str, parts: list[Part]) -> None:
        text = self.text
        if char == "\\":
            follows = text[self.at + 1 : self.at + 2]
            if follows != "\n":
                parts.append(Part("text", follows, True))
            self.at += 2
        elif char == "'":
            end = text.find("'", self.at + 1)
            end = self.size if end < 0 else end
            parts.append(Part("text", text[self.at + 1 : end], True))
            self.at = end + 1
        elif char == '"':
            self.at += 1
            self._double(parts)
        elif char in "$`":
            self._dollar(parts, quoted=False)
        else:
            end = self.at + 1
            while end < self.size and text[end] not in _ENDS_A_WORD and text[end] not in "\\'\"$`":
                end += 1
            parts.append(Part("text", text[self.at : end]))
            self.at = end

    def _double(self, parts: list[Part], closes: str = '"') -> None:
        plain: list[str] = []
        parts.append(Part("text", "", True))  # so `""` is a word, and an empty one
        while self.at < self.size:
            char = self.text[self.at]
            if char == closes:
                self.at += 1
                break
            if char == "\\" and self.at + 1 < self.size:
                follows = self.text[self.at + 1]
                plain.append("" if follows == "\n" else follows if follows in '$`"\\' else "\\" + follows)
                self.at += 2
            elif char in "$`":
                parts.append(Part("text", "".join(plain), True))
                plain = []
                self._dollar(parts, quoted=True)
            else:
                plain.append(char)
                self.at += 1
        parts.append(Part("text", "".join(plain), True))

    def _dollar(self, parts: list[Part], *, quoted: bool) -> None:
        text, at = self.text, self.at
        if text[at] == "`":
            end = text.find("`", at + 1)
            end = self.size if end < 0 else end
            parts.append(Part("sub", text[at + 1 : end], quoted))
            self.at = end + 1
        elif text.startswith("$((", at):
            self.at += 1
            parts.append(Part("var", "(" + self._until_closed("(", ")") + ")", quoted))
        elif text.startswith("$(", at):
            self.at += 1
            parts.append(Part("sub", self._until_closed("(", ")"), quoted))
        elif text.startswith("${", at):
            self.at += 1
            parts.append(Part("var", self._until_closed("{", "}"), quoted))
        elif text.startswith("$'", at) and not quoted:
            end = at + 2
            while end < self.size and text[end] != "'":
                end += 2 if text[end] == "\\" else 1
            written = text[at + 2 : end]
            parts.append(Part("text", re.sub(r"\\(.)", _escaped, written, flags=re.DOTALL), True))
            self.at = end + 1
        elif found := _NAME.match(text, at + 1):
            parts.append(Part("var", found.group(), quoted))
            self.at = found.end()
        else:
            parts.append(Part("text", "$", quoted))
            self.at += 1

    def _until_closed(self, opens: str, closes: str) -> str:
        """What is between the bracket here and the one that closes it, quotes respected. Leaves
        off after the closing one; an unclosed bracket runs to the end of the text."""
        start = self.at + 1
        deep, at, text = 0, self.at, self.text
        while at < self.size:
            char = text[at]
            if char == "\\":
                at += 2
                continue
            if char == "'":
                end = text.find("'", at + 1)
                at = self.size if end < 0 else end + 1
                continue
            if char == '"':
                at += 1
                while at < self.size and text[at] != '"':
                    at += 2 if text[at] == "\\" else 1
            elif char == opens:
                deep += 1
            elif char == closes:
                deep -= 1
                if not deep:
                    self.at = at + 1
                    return text[start:at]
            at += 1
        self.at = self.size
        return text[start:]


def _escaped(found: re.Match[str]) -> str:
    return _ESCAPES.get(found[1], found[1])


def _joined(parts: list[Part]) -> list[Part]:
    """Neighbouring pieces of the same plain text as one, so a keyword is one piece."""
    out: list[Part] = []
    for part in parts:
        if out and part.kind == "text" == out[-1].kind and part.quoted == out[-1].quoted:
            out[-1] = Part("text", out[-1].value + part.value, part.quoted)
        else:
            out.append(part)
    return out


def quoted_parts(text: str) -> list[Part]:
    """The pieces of text whose variables are filled in but whose spaces and quotes are only text:
    the inside of a heredoc, or of a default in ``${NAME:-…}``."""
    lexer, parts = _Lexer(text), []
    lexer._double(parts, closes="")
    return _joined(parts)


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


@dataclass
class Simple:
    """One program and its arguments, or only assignments."""

    assigns: list[Token] = field(default_factory=list)
    words: list[Token] = field(default_factory=list)
    redirects: list[Token] = field(default_factory=list)
    start: int = 0
    end: int = 0


@dataclass
class Step:
    """One pipeline of a list, and what stands between it and the next."""

    stages: list
    after: str = ""


@dataclass
class Group:
    """``{ … }``, ``( … )``, or the branches of an ``if``: every list in it may run."""

    lists: list[list[Step]]
    #: The condition of an ``if``: what follows it only runs on what it answered.
    asks: list[Step] = field(default_factory=list)
    redirects: list[Token] = field(default_factory=list)
    #: ``( … )``: a `cd` or a variable set inside is forgotten at the end of it.
    apart: bool = False


@dataclass
class For:
    name: str
    #: None for ``for x; do``, which goes over the arguments.
    values: list[Token] | None
    body: list[Step]
    redirects: list[Token] = field(default_factory=list)


@dataclass
class While:
    asks: list[Step]
    body: list[Step]
    redirects: list[Token] = field(default_factory=list)


@dataclass
class Case:
    word: Token | None
    arms: list[tuple[list[Token], list[Step]]]
    redirects: list[Token] = field(default_factory=list)


@dataclass
class Function:
    name: str
    body: Group
    redirects: list[Token] = field(default_factory=list)


_CLOSES = {"done", "fi", "esac", "then", "do", "else", "elif", "}"}


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens, self.at, self.deep = tokens, 0, 0

    def _peek(self, ahead: int = 0) -> Token | None:
        where = self.at + ahead
        return self.tokens[where] if where < len(self.tokens) else None

    def _is_op(self, *texts: str, ahead: int = 0) -> bool:
        token = self._peek(ahead)
        return token is not None and token.kind == "op" and token.text in texts

    def _is_word(self, *texts: str) -> bool:
        token = self._peek()
        return token is not None and bool(token.bare) and token.bare in texts

    def _take(self, *texts: str) -> bool:
        if self._is_word(*texts):
            self.at += 1
            return True
        return False

    def _past_breaks(self) -> None:
        while self._is_op("\n", ";"):
            self.at += 1

    def list(self, *until: str) -> list[Step]:
        """Commands up to one of these words, or a ``)`` or ``;;`` when those are what ends it."""
        steps: list[Step] = []
        while (token := self._peek()) is not None:
            if token.kind == "op":
                if token.text in until:
                    break
                if token.text in ("\n", ";", "&") and steps and not steps[-1].after:
                    steps[-1].after = token.text
                if token.text != "(":
                    self.at += 1
                    continue
            elif token.bare in until:
                break
            elif token.bare in _CLOSES:
                self.at += 1  # one that closes nothing open here
                continue
            before = self.at
            stages = self._pipeline()
            if self.at == before:
                self.at += 1
                continue
            step = Step(stages)
            if self._is_op("&&", "||"):
                step.after = self.tokens[self.at].text
                self.at += 1
            steps.append(step)
        return steps

    def _pipeline(self) -> list:
        stages = []
        while True:
            while self._take("!", "time"):
                pass
            stages.append(self._command())
            if not self._is_op("|", "|&"):
                return stages
            self.at += 1
            self._past_breaks()

    def _command(self):
        token = self._peek()
        self.deep += 1
        try:
            if token is None or self.deep > _DEEPEST:
                self.at += 1
                return Simple()
            node = self._compound(token)
            if node is None:
                return self._simple()
            while (extra := self._peek()) is not None and extra.kind == "redirect":
                node.redirects.append(extra)
                self.at += 1
            return node
        finally:
            self.deep -= 1

    def _compound(self, token: Token):
        if token.kind == "op":
            if token.text != "(":
                return None
            self.at += 1
            inside = self.list(")")
            self.at += 1
            return Group([inside], apart=True)
        if self._take("{"):
            inside = self.list("}")
            self._take("}")
            return Group([inside])
        if self._take("for", "select"):
            return self._for()
        if self._take("while", "until"):
            asks = self.list("do")
            return While(asks, self._do())
        if self._take("if"):
            return self._if()
        if self._take("case"):
            return self._case()
        if self._take("[["):
            while self._peek() is not None and not self._take("]]"):
                self.at += 1
            return Group([])
        named = self._take("function")
        name = self._peek()
        if name is not None and name.bare and (named or self._is_op("(", ahead=1)):
            if self._is_op("(", ahead=1) and self._is_op(")", ahead=2):
                self.at += 3
            elif named:
                self.at += 1
            else:
                return None
            self._past_breaks()
            body = self._command()
            return Function(name.bare, body if isinstance(body, Group) else Group([[Step([body])]]))
        return None

    def _do(self) -> list[Step]:
        self._take("do")
        body = self.list("done")
        self._take("done")
        return body

    def _for(self) -> For:
        name = self._peek()
        values: list[Token] | None = None
        if name is not None and name.kind == "word":
            self.at += 1
            self._past_breaks()
            if self._take("in"):
                values = []
                while (one := self._peek()) is not None and one.kind == "word":
                    values.append(one)
                    self.at += 1
        while self._peek() is not None and not self._is_word("do", "{"):
            self.at += 1  # `;`, or the `((i=0; i<3; i++))` kind
        return For(name.bare if name is not None else "", values, self._do())

    def _if(self) -> Group:
        asks = self.list("then")
        self._take("then")
        lists = [self.list("elif", "else", "fi")]
        while self._take("elif"):
            lists.append(self.list("then"))
            self._take("then")
            lists.append(self.list("elif", "else", "fi"))
        if self._take("else"):
            lists.append(self.list("fi"))
        self._take("fi")
        return Group(lists, asks)

    def _case(self) -> Case:
        word = self._peek()
        self.at += 1
        self._past_breaks()
        self._take("in")
        arms: list[tuple[list[Token], list[Step]]] = []
        while self._peek() is not None:
            self._past_breaks()
            if self._peek() is None or self._take("esac"):
                break
            patterns = []
            while (one := self._peek()) is not None and not self._is_op(")", "\n"):
                if one.kind == "word":
                    patterns.append(one)
                self.at += 1
            self.at += 1
            arms.append((patterns, self.list("esac", ";;", ";&", ";;&")))
            if self._is_op(";;", ";&", ";;&"):
                self.at += 1
        return Case(word if word is not None and word.kind == "word" else None, arms)

    def _simple(self) -> Simple:
        first = self._peek()
        node = Simple(start=first.start if first is not None else 0)
        while (token := self._peek()) is not None and token.kind != "op":
            if token.kind == "redirect":
                node.redirects.append(token)
            elif not node.words and assignment(token) is not None:
                node.assigns.append(token)
            else:
                node.words.append(token)
            node.end = token.end
            self.at += 1
        return node


def assignment(token: Token) -> tuple[str, bool, list[Part]] | None:
    """``(name, whether it adds, the pieces of the value)`` for ``NAME=…``, or None."""
    if not token.parts or token.parts[0].kind != "text" or token.parts[0].quoted:
        return None
    found = _ASSIGNS.match(token.parts[0].value)
    if found is None:
        return None
    rest = token.parts[0].value[found.end() :]
    return found.group(1), bool(found.group(2)), [Part("text", rest), *token.parts[1:]]


def parse(text: str) -> list[Step]:
    """The steps of a command, in order."""
    return _Parser(_Lexer(text).read()).list()

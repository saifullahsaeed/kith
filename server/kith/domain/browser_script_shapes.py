"""The other ways a `script` gets written, and what each one means.

A script is Python-shaped calls. Three other shapes arrive in its place, and each said plainly what
was wanted: the acts as a JSON list, the acts as command lines (`wait text="Route 53"`), and
JavaScript. The first two are turned into the script they mean, a line for a step, so nothing is
refused over its punctuation. The third is a different act, and the answer is that call written out.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection

#: One argument of a command line: `name=value`, or a value alone; quoted, or a bare word.
_TOKEN = re.compile(r"""\s*(?:(\w+)=)?("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s"'=]+)""")
#: Where one bare word can only be the argument: `press Enter`, `open localhost:5173`.
_BARE_WORD = {"press", "hold", "release", "open", "scroll", "resize", "switch", "close"}
#: What only JavaScript says. `t = document.title` is not here: that is a script reaching for the
#: page's objects, and is answered with `js("…")` in its place.
_JAVASCRIPT = re.compile(
    r"^\s*(?:const|let|var|function|async|return|await)\b|^\s*(?:document|window|location)\.|=>|[=!]==|;\s*$",
    re.MULTILINE,
)
#: The longest code said back in the corrected call; past it he has it already.
_SAID_BACK = 200


class Unclear(Exception):
    """A step that cannot be turned into a call, with its place in the list."""

    def __init__(self, line: int, message: str):
        super().__init__(message)
        self.line = line


def from_json(source: str) -> str | None:
    """`[{"act": "click", "ref": "e4"}, …]` as a script, or None when it is not that."""
    text = source.strip()
    if text[:1] not in "[{" or not text:
        return None
    try:
        steps = json.loads(text)
    except ValueError:
        return None
    steps = [steps] if isinstance(steps, dict) else steps
    if not isinstance(steps, list) or not any(isinstance(one, dict) and "act" in one for one in steps):
        return None
    lines = []
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict) or not isinstance(step.get("act"), str):
            raise Unclear(index, 'each step is an object with its act: {"act": "click", "ref": "e4"}')
        name = step["act"].strip()
        given = {key: value for key, value in step.items() if key != "act"}
        # A list has no `if` to look at the answer with: what it waits for is what it needs.
        if name == "wait" and any(given.get(key) for key in ("text", "selector", "url")):
            name = "expect"
        lines.append(_call(name, [], given, index))
    return "\n".join(lines)


def from_commands(source: str, names: Collection[str]) -> str | None:
    """`wait text="Route 53"` on each line, as calls — or None when any line is not one."""
    lines = []
    for index, line in enumerate(source.splitlines(), start=1):
        said = line.strip()
        if not said or said.startswith("#"):
            lines.append("")
            continue
        name, _, rest = said.partition(" ")
        if name not in names:
            return None
        values: list = []
        given: dict = {}
        bare = 0
        at = 0
        rest = rest.strip()
        while at < len(rest):
            token = _TOKEN.match(rest, at)
            if not token or (token.end() < len(rest) and not rest[token.end()].isspace()):
                return None
            at = token.end()
            if token[1]:
                given[token[1]] = _value(token[2])
            else:
                bare += token[2][0] not in "\"'"
                values.append(_value(token[2]))
        if bare and (bare > 1 or len(values) > 1 or name not in _BARE_WORD):
            return None
        lines.append(_call(name, values, given, index))
    return "\n".join(lines) if any(lines) else None


def javascript(source: str) -> str:
    """The call that runs this, when it is JavaScript — or "" when it is not."""
    if not _JAVASCRIPT.search(source):
        return ""
    code = source.strip()
    said = json.dumps(code, ensure_ascii=False) if len(code) <= _SAID_BACK else ""
    call = f'browser(act: "js", code: {said or "…"})'
    return (
        f'this is JavaScript, and a script is calls like click("Save"). Run it with {call}'
        f'{"" if said else " and the same code"}, or use js("…") inside a script'
    )


def _call(name: str, values: list, given: dict, line: int) -> str:
    for key in (name, *given):
        if not str(key).isidentifier():
            raise Unclear(line, f"`{key}` is not a name a script can use")
    return f"{name}({', '.join([*map(repr, values), *(f'{key}={value!r}' for key, value in given.items())])})"


def _value(token: str):
    if token[0] in "\"'":
        inside = token[1:-1]
        if token[0] == '"':
            try:
                return json.loads(token)
            except ValueError:
                return inside
        return inside.replace("\\'", "'")
    try:
        return json.loads(token)
    except ValueError:
        return token

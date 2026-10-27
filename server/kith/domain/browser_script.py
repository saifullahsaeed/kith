"""A short program of browser acts, run in one call — `browser(act: "script", script: …)`.

## Why a program and not a list of steps

Every act was a round of the model: four seconds of waiting and the whole conversation re-sent, to
type one field. A sign-in was four rounds, a check of three pages at two sizes was a dozen, and the
browser's own work in all of that was milliseconds. A list of steps in one call would save the
rounds and keep none of what made them worth having — the next step chosen on what the last one
showed. So it is a program: `if visible("Accept cookies"): click("Accept cookies")`, a loop over the
rows to check, `expect` where the outcome should appear. He writes code all day; this is code.

## Why Python's syntax, and why it is not Python

The script is parsed with `ast` and then **walked here**, node by node. Nothing is compiled, nothing
is executed by Python, and the only names that resolve are the acts below and the variables the
script set — there is no attribute access, no import, no definition of anything, no way to reach a
module or an object the script did not make. What is allowed is checked against the whole script
before the first act runs, so a mistake on line 9 is said before line 1 has opened a page.

Bounded the way a turn is: at most `MAX_ACTS` acts, `MAX_LOOP` turns of any loop, and
`MAX_SECONDS` in all. A script that hits a limit stops there and says so, with what it did.

## What it answers with

One line per act it ran, the first failure with the line it was on, whatever `note` and a bare
`read()` collected, the pictures `look` took, and — added by the tool, against what he last saw —
the page's element list as it ends. The acts in between are `quiet`: their lists are lists nobody
reads, and "unchanged" must be counted against the one he actually has.
"""

from __future__ import annotations

import ast
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

#: The shell's answer to one act — the same dict the `browser` tool gets, `error` and all.
Drive = Callable[[str, dict], dict]

MAX_SOURCE = 4_000
MAX_ACTS = 60
MAX_LOOP = 50
MAX_SECONDS = 120.0
#: Statements and loop turns evaluated, acts or not — what stops `for x in range(50)` nested
#: three deep from being a long way of doing nothing.
MAX_STEPS = 1_500
MAX_TEXT = 20_000
MAX_PICTURES = 6
#: How much of a page a bare `read()` adds to the notes.
READ_NOTE_CHARS = 3_000

_REF = re.compile(r"e\d+")
_PRESETS = {"reset", "phone", "phone-landscape", "tablet", "tablet-landscape", "laptop", "desktop", "square"}


class ScriptError(Exception):
    """A mistake in the script itself — said with its line, and before anything ran if it can be."""

    def __init__(self, line: int, message: str):
        super().__init__(message)
        self.line = line


class _Stop(Exception):
    """The script stopping where it is: an act failed, an `expect` missed, `fail` was called."""

    def __init__(self, line: int, message: str):
        super().__init__(message)
        self.line = line


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


#: What a script can call, and the keywords each takes. Positional arguments fill these in order.
FUNCTIONS: dict[str, tuple[str, ...]] = {
    "open": ("url", "new_tab", "private", "login"),
    "click": ("target", "selector"),
    "fill": ("field", "text"),
    "type": ("text",),
    "press": ("key",),
    "scroll": ("by",),
    "wait": ("text", "selector", "url", "gone", "seconds"),
    "expect": ("text", "selector", "url", "gone", "seconds"),
    "visible": ("text", "selector"),
    "read": (),
    "url": (),
    "title": (),
    "look": ("target", "selector", "sizes", "whole"),
    "resize": ("size", "width", "height"),
    "back": (),
    "reload": (),
    "note": ("*",),
    "fail": ("message",),
    "errors": (),
    "len": ("value",),
    "str": ("value",),
    "int": ("value",),
    "range": ("start", "stop"),
    "lower": ("value",),
}

_STATEMENTS = (
    ast.Expr,
    ast.Assign,
    ast.AugAssign,
    ast.If,
    ast.For,
    ast.Break,
    ast.Continue,
    ast.Pass,
    ast.Assert,
)
_EXPRESSIONS = (
    ast.Constant,
    ast.Name,
    ast.List,
    ast.Tuple,
    ast.Call,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.JoinedStr,
    ast.FormattedValue,
    ast.Subscript,
    ast.Slice,
)
_OPERATORS = (ast.Add, ast.Sub, ast.Mult, ast.Mod, ast.Not, ast.USub, ast.UAdd, ast.And, ast.Or)
_COMPARISONS = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot)

_WHY_NOT = {
    ast.While: "`while` loops are not allowed — loop with `for … in range(n)`, which always ends",
    ast.FunctionDef: "a script cannot define functions — write the steps out, or loop over the values",
    ast.Import: "a script cannot import anything",
    ast.ImportFrom: "a script cannot import anything",
    ast.Attribute: "`.` is not allowed — call the acts by name: `lower(x)`, not `x.lower()`",
    ast.Try: "`try` is not allowed — check first with `visible(...)` or `wait(...)`, which answer True or False",
    ast.With: "`with` is not allowed",
    ast.Lambda: "a script cannot define functions",
    ast.ListComp: "comprehensions are not allowed — use a `for` loop",
    ast.GeneratorExp: "comprehensions are not allowed — use a `for` loop",
    ast.DictComp: "comprehensions are not allowed — use a `for` loop",
    ast.Dict: "dictionaries are not allowed — use a list",
}


def check(source: str) -> ast.Module:
    """Parse the script and refuse anything it may not do, with the line. Runs nothing."""
    if len(source) > MAX_SOURCE:
        raise ScriptError(0, f"the script is {len(source):,} characters; the most is {MAX_SOURCE:,}")
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        raise ScriptError(exc.lineno or 0, f"it is not valid script: {exc.msg}") from None
    if not tree.body:
        raise ScriptError(0, "the script is empty")
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(
            node, ast.Module | ast.expr_context | ast.operator | ast.unaryop | ast.boolop | ast.cmpop
        ):
            if isinstance(node, ast.operator | ast.unaryop | ast.boolop) and not isinstance(node, _OPERATORS):
                raise ScriptError(line, f"the operator {type(node).__name__} is not allowed")
            if isinstance(node, ast.cmpop) and not isinstance(node, _COMPARISONS):
                raise ScriptError(line, f"the comparison {type(node).__name__} is not allowed")
            continue
        if isinstance(node, ast.keyword | ast.comprehension | ast.arg):
            continue
        if isinstance(node, _STATEMENTS):
            if isinstance(node, ast.For) and (node.orelse or not isinstance(node.target, ast.Name)):
                raise ScriptError(line, "a `for` loop takes one name and no `else`: `for row in rows:`")
            if isinstance(node, ast.Assign) and (
                len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name)
            ):
                raise ScriptError(line, "set one name at a time: `total = read()`")
            if isinstance(node, ast.AugAssign) and not isinstance(node.target, ast.Name):
                raise ScriptError(line, "`+=` works on a name: `count += 1`")
            continue
        if isinstance(node, _EXPRESSIONS):
            if isinstance(node, ast.Call):
                _check_call(node)
            if isinstance(node, ast.Constant) and not isinstance(
                node.value, str | int | float | bool | type(None)
            ):
                raise ScriptError(line, "only text, numbers, True, False and None are allowed as values")
            continue
        why = _WHY_NOT.get(type(node), f"{type(node).__name__} is not something a script can do")
        raise ScriptError(line, why)
    return tree


def _check_call(node: ast.Call) -> None:
    line = node.lineno
    if isinstance(node.func, ast.Attribute):
        raise ScriptError(line, _WHY_NOT[ast.Attribute])
    if not isinstance(node.func, ast.Name):
        raise ScriptError(line, "call the acts by name — `click(...)`, `fill(...)`")
    name = node.func.id
    if name not in FUNCTIONS:
        raise ScriptError(
            line, f"`{name}` is not something a script can call. It can call: {', '.join(FUNCTIONS)}"
        )
    takes = FUNCTIONS[name]
    if takes == ("*",):
        if node.keywords:
            raise ScriptError(line, f"`{name}` takes values, not names")
        return
    if any(isinstance(one, ast.Starred) for one in node.args):
        raise ScriptError(line, "`*` is not allowed in a call")
    if len(node.args) > len(takes):
        raise ScriptError(line, f"`{name}` takes at most {len(takes)} values: {', '.join(takes) or 'none'}")
    for keyword in node.keywords:
        if keyword.arg is None or keyword.arg not in takes:
            raise ScriptError(
                line, f"`{name}` has no `{keyword.arg}` — it takes: {', '.join(takes) or 'nothing'}"
            )


@dataclass
class Picture:
    png: str
    width: int
    height: int
    label: str = ""
    changed: str = ""


@dataclass
class Outcome:
    log: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    pictures: list[Picture] = field(default_factory=list)
    failure: str = ""
    acts: int = 0
    seconds: float = 0.0
    url: str = ""
    title: str = ""


def run(source: str, drive: Drive, *, clock: Callable[[], float] = time.monotonic) -> Outcome:
    """Check the script, then run it against `drive`. A mistake in the script is a `ScriptError`
    before anything runs; anything after that — a failed act, a missed `expect`, a limit — is the
    outcome's `failure`, with everything done up to it."""
    tree = check(source)
    walker = _Walker(source, drive, clock)
    # Where it starts, so the log can say when an act moved the page.
    walker.out.url = str(drive("tabs", {}).get("url") or "")
    try:
        walker.block(tree.body)
    except _Stop as stopped:
        walker.out.failure = f"line {stopped.line}: {stopped}" if stopped.line else str(stopped)
    except (_Break, _Continue):
        walker.out.failure = "`break` and `continue` only mean something inside a `for` loop"
    except ScriptError as wrong:
        walker.out.failure = f"line {wrong.line}: {wrong}"
    walker.out.seconds = clock() - walker.started
    return walker.out


class _Walker:
    def __init__(self, source: str, drive: Drive, clock: Callable[[], float]):
        self.source = source
        self.drive = drive
        self.clock = clock
        self.started = clock()
        self.names: dict[str, Any] = {}
        self.steps = 0
        self.out = Outcome()
        # Named one by one rather than looked up by name, so what a script can reach is exactly
        # this table — and `FUNCTIONS` is checked against it below.
        self.handlers: dict[str, Callable[..., Any]] = {
            "open": self._open,
            "click": self._click,
            "fill": self._fill,
            "type": self._type,
            "press": self._press,
            "scroll": self._scroll,
            "wait": self._wait,
            "expect": self._expect,
            "visible": self._visible,
            "read": self._read,
            "url": self._url,
            "title": self._title,
            "look": self._look,
            "resize": self._resize,
            "back": self._back,
            "reload": self._reload,
            "note": self._note,
            "fail": self._fail,
            "errors": self._errors,
            "len": self._len,
            "str": self._str,
            "int": self._int,
            "range": self._range,
            "lower": self._lower,
        }
        assert set(self.handlers) == set(FUNCTIONS), "every function a script may call has a handler"

    # ------------------------------------------------------------------ statements

    def block(self, body: list[ast.stmt]) -> None:
        for statement in body:
            self.statement(statement)

    def statement(self, node: ast.stmt) -> None:
        self._tick(node.lineno)
        if isinstance(node, ast.Expr):
            value = self.value(node.value)
            # A bare `read()` is asking to see the page — kept, since nothing else would show it.
            if isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") == "read" and value:
                self.out.notes.append(_clip(str(value), READ_NOTE_CHARS))
        elif isinstance(node, ast.Assign):
            self.names[node.targets[0].id] = self.value(node.value)  # type: ignore[union-attr]
        elif isinstance(node, ast.AugAssign):
            name = node.target.id  # type: ignore[union-attr]
            if name not in self.names:
                raise ScriptError(node.lineno, f"`{name}` is not set yet")
            self.names[name] = self._binary(node.op, self.names[name], self.value(node.value), node.lineno)
        elif isinstance(node, ast.If):
            self.block(node.body if self.value(node.test) else node.orelse)
        elif isinstance(node, ast.For):
            items = self.value(node.iter)
            if isinstance(items, str):
                raise ScriptError(node.lineno, "a `for` loop goes over a list or range(n), not over text")
            if not isinstance(items, list | tuple | range):
                raise ScriptError(node.lineno, "a `for` loop goes over a list or range(n)")
            if len(items) > MAX_LOOP:
                raise _Stop(
                    node.lineno,
                    f"a loop may go round at most {MAX_LOOP} times; this one asked for {len(items)}",
                )
            for item in items:
                self._tick(node.lineno)
                self.names[node.target.id] = item  # type: ignore[union-attr]
                try:
                    self.block(node.body)
                except _Break:
                    break
                except _Continue:
                    continue
        elif isinstance(node, ast.Assert):
            if not self.value(node.test):
                said = self.value(node.msg) if node.msg is not None else ""
                raise _Stop(node.lineno, str(said) or f"this was not true: {self._text(node.test)}")
        elif isinstance(node, ast.Break):
            raise _Break()
        elif isinstance(node, ast.Continue):
            raise _Continue()

    def _tick(self, line: int) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise _Stop(line, f"the script went past {MAX_STEPS} steps and was stopped")
        if self.clock() - self.started > MAX_SECONDS:
            raise _Stop(line, f"the script ran past {int(MAX_SECONDS)}s and was stopped")

    # ------------------------------------------------------------------ expressions

    def value(self, node: ast.expr) -> Any:
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in self.names:
                raise ScriptError(line, f"`{node.id}` is not set — set it first, or quote it if it is text")
            return self.names[node.id]
        if isinstance(node, ast.List | ast.Tuple):
            items = [self.value(one) for one in node.elts]
            return items
        if isinstance(node, ast.JoinedStr):
            return _clip("".join(str(self.value(part)) for part in node.values), MAX_TEXT)
        if isinstance(node, ast.FormattedValue):
            return self.value(node.value)
        if isinstance(node, ast.BinOp):
            return self._binary(node.op, self.value(node.left), self.value(node.right), line)
        if isinstance(node, ast.UnaryOp):
            operand = self.value(node.operand)
            if isinstance(node.op, ast.Not):
                return not operand
            if not isinstance(operand, int | float) or isinstance(operand, bool):
                raise ScriptError(line, "`-` goes in front of a number")
            return -operand if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.BoolOp):
            result: Any = None
            for one in node.values:
                result = self.value(one)
                if isinstance(node.op, ast.And) and not result:
                    return result
                if isinstance(node.op, ast.Or) and result:
                    return result
            return result
        if isinstance(node, ast.Compare):
            left = self.value(node.left)
            for op, right_node in zip(node.ops, node.comparators, strict=True):
                right = self.value(right_node)
                if not _compare(op, left, right, line):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return self.value(node.body) if self.value(node.test) else self.value(node.orelse)
        if isinstance(node, ast.Subscript):
            target = self.value(node.value)
            if not isinstance(target, str | list):
                raise ScriptError(line, "only text and lists can be indexed")
            if isinstance(node.slice, ast.Slice):
                parts = [
                    None if part is None else self.value(part)
                    for part in (node.slice.lower, node.slice.upper)
                ]
                if node.slice.step is not None:
                    raise ScriptError(line, "a slice takes a start and an end, not a step")
                return target[parts[0] : parts[1]]
            index = self.value(node.slice)
            if not isinstance(index, int) or isinstance(index, bool):
                raise ScriptError(line, "an index is a whole number")
            try:
                return target[index]
            except IndexError:
                raise ScriptError(line, f"there is nothing at [{index}] — it has {len(target)}") from None
        if isinstance(node, ast.Call):
            return self.call(node)
        raise ScriptError(line, f"{type(node).__name__} is not allowed")

    def _binary(self, op: ast.operator, left: Any, right: Any, line: int) -> Any:
        try:
            if isinstance(op, ast.Add):
                if isinstance(left, str) or isinstance(right, str):
                    if not (isinstance(left, str) and isinstance(right, str)):
                        raise ScriptError(line, "text is joined to text — wrap a number in str(...)")
                    return _clip(left + right, MAX_TEXT)
                if isinstance(left, list) and isinstance(right, list):
                    return (left + right)[: MAX_LOOP * 4]
                return left + right
            if isinstance(op, ast.Mult):
                if isinstance(left, str | list) or isinstance(right, str | list):
                    raise ScriptError(line, "`*` multiplies numbers")
                return left * right
            if isinstance(op, ast.Sub):
                return left - right
            if isinstance(op, ast.Mod):
                if isinstance(left, str):
                    raise ScriptError(line, "use an f-string to put values into text")
                return left % right
        except TypeError:
            raise ScriptError(
                line, f"those two cannot be combined that way ({type(left).__name__}, {type(right).__name__})"
            ) from None
        except ZeroDivisionError:
            raise ScriptError(line, "that divides by zero") from None
        raise ScriptError(line, "that operator is not allowed")

    def _text(self, node: ast.AST) -> str:
        return ast.get_source_segment(self.source, node) or type(node).__name__

    # ------------------------------------------------------------------ calls

    def call(self, node: ast.Call) -> Any:
        name = node.func.id  # type: ignore[union-attr]
        line = node.lineno
        values = [self.value(one) for one in node.args]
        handler = self.handlers[name]
        if FUNCTIONS[name] == ("*",):
            return handler(line, values)
        given = dict(zip(FUNCTIONS[name], values, strict=False))
        for keyword in node.keywords:
            given[str(keyword.arg)] = self.value(keyword.value)
        return handler(line, **given)

    def _act(self, line: int, act: str, args: dict, said: str) -> dict:
        """One act through the shell: counted, logged, and stopped on when it failed."""
        self.out.acts += 1
        if self.out.acts > MAX_ACTS:
            raise _Stop(line, f"a script may take at most {MAX_ACTS} acts; this one went past that")
        answer = self.drive(act, {**args, "quiet": True})
        for problem in answer.get("errors") or []:
            if isinstance(problem, str) and problem not in self.out.errors:
                self.out.errors.append(problem)
        if answer.get("error"):
            message = str(answer["error"]).split("\nWhat is there now:")[0].split(" What is there now:")[0]
            raise _Stop(line, f"{said}: {message}")
        if answer.get("failure"):
            raise _Stop(line, f"{said}: {answer['failure']}")
        was = self.out.url
        self.out.url = str(answer.get("url") or self.out.url)
        self.out.title = str(answer.get("title") or self.out.title)
        moved = f" → now at {_path(self.out.url)}" if was and self.out.url != was else ""
        self.out.log.append(f"{line}: {said}{moved}")
        return answer

    def _open(self, line, url=None, new_tab=False, private=False, login=None):
        target = _required(line, "open", "url", url)
        args = {"url": target, "new_tab": bool(new_tab), "private": bool(private)}
        if login:
            args["login"] = str(login)
        answer = self._act(line, "open", args, f"open {target}")
        if answer.get("signed_in"):
            self.out.log[-1] += f" ({answer['signed_in']})"

    def _click(self, line, target=None, selector=None):
        if not target and not selector:
            raise ScriptError(line, "click needs what to click: a ref, the words on it, or selector=")
        args = {"selector": str(selector)} if selector else _target(str(target))
        said = f"click {_quote(target or selector)}"
        answer = self._act(line, "click", args, said)
        if not answer.get("clicked"):
            options = answer.get("options") or []
            there = ", ".join(str(one) for one in options[:25]) if isinstance(options, list) else str(options)
            self.out.log.pop()
            raise _Stop(line, f"{said}: nothing on the page is that. It has: {there or 'nothing clickable'}")
        clicked = str(answer["clicked"])
        if clicked.lower() != str(target or "").lower():
            self.out.log[-1] += f" (hit {clicked})"
        if answer.get("signed_in"):
            self.out.log[-1] += f" — {answer['signed_in']}"

    def _fill(self, line, field=None, text=None):
        where = _required(line, "fill", "field", field)
        if text is None:
            raise ScriptError(line, 'fill needs the field and the text: fill("Email", "a@b.com")')
        args = {"text": str(text), **({"ref": where} if _REF.fullmatch(where) else {"into": where})}
        self._act(line, "type", args, f"fill {_quote(where)}")

    def _type(self, line, text=None):
        if text is None:
            raise ScriptError(line, "type needs the text")
        self._act(line, "type", {"text": str(text), "into": ""}, "type into the focused field")

    def _press(self, line, key=None):
        name = _required(line, "press", "key", key)
        answer = self._act(line, "press", {"key": name}, f"press {name}")
        if answer.get("signed_in"):
            self.out.log[-1] += f" — {answer['signed_in']}"

    def _scroll(self, line, by=600):
        if not isinstance(by, int | float) or isinstance(by, bool):
            raise ScriptError(line, "scroll takes how far, in pixels: scroll(600)")
        self._act(line, "scroll", {"by": by}, f"scroll {by}")

    def _waiting(self, line, act, text, selector, url, gone, seconds) -> dict:
        if not text and not selector and not url:
            raise ScriptError(line, f"{act} needs what to wait for: text, selector= or url=")
        args = {
            "text": str(text or ""),
            "selector": str(selector or ""),
            "url": str(url or ""),
            "gone": bool(gone),
        }
        if seconds is not None:
            if not isinstance(seconds, int | float) or isinstance(seconds, bool):
                raise ScriptError(line, "seconds is a number")
            args["within"] = int(max(0, min(15, seconds)) * 1000)
        what = _quote(text or selector or url)
        return self._act(line, "wait", args, f"{act} {what}{' gone' if gone else ''}")

    def _wait(self, line, text=None, selector=None, url=None, gone=False, seconds=None):
        answer = self._waiting(line, "wait", text, selector, url, gone, seconds)
        self.out.log[-1] += f" — {answer.get('waited') or ('yes' if answer.get('found') else 'no')}"
        return bool(answer.get("found"))

    def _expect(self, line, text=None, selector=None, url=None, gone=False, seconds=None):
        answer = self._waiting(line, "expect", text, selector, url, gone, seconds)
        if not answer.get("found"):
            self.out.log.pop()
            raise _Stop(
                line,
                f"expected {_quote(text or selector or url)}{' gone' if gone else ''}: {answer.get('waited') or 'it did not happen'}",
            )
        self.out.log[-1] += f" — {answer.get('waited') or 'yes'}"

    def _visible(self, line, text=None, selector=None):
        if not text and not selector:
            raise ScriptError(line, "visible needs text or selector=")
        self.out.acts += 1
        if self.out.acts > MAX_ACTS:
            raise _Stop(line, f"a script may take at most {MAX_ACTS} acts; this one went past that")
        answer = self.drive(
            "wait",
            {
                "text": str(text or ""),
                "selector": str(selector or ""),
                "url": "",
                "gone": False,
                "within": 0,
                "quiet": True,
            },
        )
        if answer.get("error"):
            raise _Stop(line, f"visible {_quote(text or selector)}: {answer['error']}")
        return bool(answer.get("found"))

    def _read(self, line):
        answer = self._act(line, "read", {}, "read")
        return _clip(str(answer.get("text") or ""), MAX_TEXT)

    def _url(self, line):
        if not self.out.url:
            self.out.url = str(self.drive("tabs", {}).get("url") or "")
        return self.out.url

    def _title(self, line):
        if not self.out.title:
            self.out.title = str(self.drive("tabs", {}).get("title") or "")
        return self.out.title

    def _look(self, line, target=None, selector=None, sizes=None, whole=False):
        args: dict = {"whole": bool(whole)}
        if selector:
            args["selector"] = str(selector)
        elif target:
            args.update(_target(str(target)))
        if sizes is not None:
            if isinstance(sizes, str):
                sizes = [sizes]
            if not isinstance(sizes, list) or not all(isinstance(one, str) for one in sizes):
                raise ScriptError(line, 'sizes is a list of sizes: ["phone", "desktop"]')
            args["sizes"] = sizes
        answer = self._act(
            line, "look", args, f"look{' at ' + _quote(target or selector) if target or selector else ''}"
        )
        shots = answer.get("pictures")
        if not isinstance(shots, list):
            shots = [answer] if answer.get("png") or answer.get("same") else []
        said: list[str] = []
        for shot in shots:
            if not isinstance(shot, dict):
                continue
            label = str(shot.get("size") or "")
            if shot.get("same"):
                said.append(f"{label + ': ' if label else ''}unchanged since the last look")
                continue
            if not shot.get("png"):
                continue
            if len(self.out.pictures) >= MAX_PICTURES:
                said.append(
                    f"{label + ': ' if label else ''}not kept — a script keeps {MAX_PICTURES} pictures"
                )
                continue
            self.out.pictures.append(
                Picture(
                    png=str(shot["png"]),
                    width=int(shot.get("width") or 0),
                    height=int(shot.get("height") or 0),
                    label=label,
                    changed=str(shot.get("changed") or ""),
                )
            )
            said.append(f"picture {len(self.out.pictures)}{' (' + label + ')' if label else ''}")
        if said:
            self.out.log[-1] += " — " + ", ".join(said)

    def _resize(self, line, size=None, width=None, height=None):
        args: dict = {}
        if size:
            named = str(size).strip().lower()
            pair = re.fullmatch(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", named)
            if pair:
                args = {"width": int(pair[1]), "height": int(pair[2])}
            elif named in _PRESETS:
                args = {"preset": named}
            else:
                raise ScriptError(
                    line, f"{size} is not a size — a preset ({', '.join(sorted(_PRESETS))}) or 390x844"
                )
        if width is not None:
            args["width"] = width
        if height is not None:
            args["height"] = height
        self._act(line, "resize", args, f"resize {size or f'{width}x{height}'}")

    def _back(self, line):
        answer = self._act(line, "back", {}, "back")
        if answer.get("signed_in"):
            self.out.log[-1] += f" — {answer['signed_in']}"

    def _reload(self, line):
        answer = self._act(line, "reload", {}, "reload")
        if answer.get("signed_in"):
            self.out.log[-1] += f" — {answer['signed_in']}"

    def _note(self, line, values):
        self.out.notes.append(_clip(" ".join(str(one) for one in values), READ_NOTE_CHARS))

    def _fail(self, line, message=None):
        raise _Stop(line, str(message or "the script called fail()"))

    def _errors(self, line):
        return list(self.out.errors)

    def _len(self, line, value=None):
        if not isinstance(value, str | list):
            raise ScriptError(line, "len takes text or a list")
        return len(value)

    def _str(self, line, value=None):
        return _clip(str(value), MAX_TEXT)

    def _int(self, line, value=None):
        try:
            return int(str(value).strip().replace(",", ""))
        except ValueError:
            raise ScriptError(line, f"{_quote(value)} is not a whole number") from None

    def _range(self, line, start=None, stop=None):
        if stop is None:
            start, stop = 0, start
        if (
            not isinstance(start, int)
            or not isinstance(stop, int)
            or isinstance(start, bool)
            or isinstance(stop, bool)
        ):
            raise ScriptError(line, "range takes whole numbers")
        return range(start, stop)

    def _lower(self, line, value=None):
        return str(value).lower()


def _compare(op: ast.cmpop, left: Any, right: Any, line: int) -> bool:
    try:
        if isinstance(op, ast.Eq):
            return left == right
        if isinstance(op, ast.NotEq):
            return left != right
        if isinstance(op, ast.Is):
            return left is right
        if isinstance(op, ast.IsNot):
            return left is not right
        if isinstance(op, ast.In | ast.NotIn):
            if not isinstance(right, str | list | tuple | range):
                raise ScriptError(line, "`in` looks inside text or a list")
            if isinstance(right, str) and not isinstance(left, str):
                raise ScriptError(line, "`in` on text looks for text")
            found = left in right
            return found if isinstance(op, ast.In) else not found
        if isinstance(op, ast.Lt):
            return left < right
        if isinstance(op, ast.LtE):
            return left <= right
        if isinstance(op, ast.Gt):
            return left > right
        if isinstance(op, ast.GtE):
            return left >= right
    except TypeError:
        raise ScriptError(
            line, f"a {type(left).__name__} and a {type(right).__name__} cannot be compared that way"
        ) from None
    raise ScriptError(line, "that comparison is not allowed")


def _required(line: int, act: str, name: str, value: Any) -> str:
    said = str(value or "").strip()
    if not said:
        raise ScriptError(line, f"{act} needs its {name}")
    return said


def _target(target: str) -> dict:
    """A ref when it looks like one — `e12` — and the words on the thing otherwise."""
    return {"ref": target} if _REF.fullmatch(target.strip()) else {"text": target}


def _quote(value: Any) -> str:
    text = str(value)
    return f'"{text[:60]}{"…" if len(text) > 60 else ""}"'


def _clip(text: str, most: int) -> str:
    return text if len(text) <= most else f"{text[:most]}… [{len(text) - most:,} more characters]"


def _path(url: str) -> str:
    match = re.match(r"^[a-z]+://[^/]+(/[^?#]*)?", url)
    return (match.group(1) or "/") if match else url

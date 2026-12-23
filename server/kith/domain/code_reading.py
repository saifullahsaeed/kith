"""The commands a piece of Python or JavaScript would run, read from its text.

For `domain/shell_reading`, which follows a heredoc, ``python3 -c`` or a script file into this. What
comes back is shell: a command the code runs is that command, and a call to a cloud account's own
library is the command line that does the same. So a deletion has one description, whichever way it
was written, and nothing downstream has to know there was any code.

**Only what would run.** A Python file is followed from its first line down, and into a function only
when something calls it: an app that holds a function deleting a bucket is not deleting one when it
starts. JavaScript has no parser here, so it is read by pattern, and a file that looks like a server
is left alone.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from dataclasses import dataclass

from kith.domain.shell_syntax import listed


@dataclass(frozen=True)
class Runs:
    """One thing the code runs: a command as text, or one already in words."""

    command: str | None = None
    words: tuple[str, ...] = ()
    source: str = ""


#: Functions whose argument is a command, by the last part of their name.
_RUNS_A_COMMAND = listed(
    "system popen run call check_call check_output Popen getoutput getstatusoutput sh shell"
)
#: Programs people wrap in a function of the same name: ``aws("s3", "rb", …)``.
_CLIS = listed("aws gcloud gsutil az kubectl docker terraform gh ssh flyctl heroku doctl psql")
_RUNS_SQL = listed("execute executescript executemany query raw text exec_driver_sql fetch")
#: The start of a call to a cloud library that removes something.
_REMOVES = re.compile(r"(?:delete|terminate|deregister|purge|batch_delete|release|schedule_key)_\w+$")
_MOST_STEPS = 3_000
_DEEPEST = 12


def python(code: str, from_file: bool = False) -> list[Runs]:
    """What this Python would run. Empty for code that does not parse and names no command."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    follower = _Python(code)
    try:
        follower.statements(tree.body, {}, 0)
    except RecursionError:
        pass
    return follower.found


class _Python:
    def __init__(self, code: str) -> None:
        self.code, self.lines = code, code.splitlines()
        self.cloud = "boto" in code
        self.found: list[Runs] = []
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self._left = _MOST_STEPS
        #: Where `sqlite3.connect` points, when that is the only database the code opens.
        self._file = ""

    def statements(self, body: Iterable[ast.stmt], names: dict, deep: int) -> None:
        for one in body:
            self._left -= 1
            if self._left <= 0 or deep > _DEEPEST:
                return
            self._statement(one, names, deep)

    def _statement(self, one: ast.stmt, names: dict, deep: int) -> None:
        if isinstance(one, ast.FunctionDef | ast.AsyncFunctionDef):
            self.functions[one.name] = one
        elif isinstance(one, ast.ClassDef):
            return
        elif isinstance(one, ast.Assign | ast.AnnAssign):
            if one.value is None:
                return
            self._look(one.value, names, deep)
            value = self._value(one.value, names)
            for target in one.targets if isinstance(one, ast.Assign) else [one.target]:
                _bind(target, value, names)
        elif isinstance(one, ast.For | ast.AsyncFor):
            self._look(one.iter, names, deep)
            for value in self._each(one.iter, one.target, names):
                _bind(one.target, value, names)
                self.statements(one.body, names, deep + 1)
        elif isinstance(one, ast.If):
            self._look(one.test, names, deep)
            self.statements(one.body, names, deep + 1)
            self.statements(one.orelse, names, deep + 1)
        elif isinstance(one, ast.With | ast.AsyncWith):
            for item in one.items:
                self._look(item.context_expr, names, deep)
                if item.optional_vars is not None:
                    _bind(item.optional_vars, self._value(item.context_expr, names), names)
            self.statements(one.body, names, deep + 1)
        elif isinstance(one, ast.Try):
            for part in (one.body, *(h.body for h in one.handlers), one.orelse, one.finalbody):
                self.statements(part, names, deep + 1)
        elif isinstance(one, ast.While):
            self.statements(one.body, names, deep + 1)
        else:
            for child in ast.iter_child_nodes(one):
                if isinstance(child, ast.expr):
                    self._look(child, names, deep)

    def _each(self, over: ast.expr, target: ast.expr, names: dict) -> list:
        value = self._value(over, names)
        if isinstance(value, list):
            return value
        named = target.id if isinstance(target, ast.Name) else "each"
        return [f"${named}"]

    def _look(self, node: ast.expr, names: dict, deep: int) -> None:
        """Every call inside one expression, the inner ones first."""
        if isinstance(node, ast.Lambda):
            return
        if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp) and len(node.generators) == 1:
            over = node.generators[0]
            self._look(over.iter, names, deep)
            for value in self._each(over.iter, over.target, names):
                inside = dict(names)
                _bind(over.target, value, inside)
                self._look(node.elt, inside, deep)
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.keyword):
                self._look(child.value, names, deep)
            elif isinstance(child, ast.expr):
                self._look(child, names, deep)
        if isinstance(node, ast.Call):
            self._left -= 1
            if self._left > 0:
                self._call(node, names, deep)

    def _call(self, node: ast.Call, names: dict, deep: int) -> None:
        name = _last_name(node.func)
        source = " ".join((ast.get_source_segment(self.code, node) or name).split())
        given = [self._value(one, names) for one in node.args]
        first = given[0] if given else None
        if isinstance(node.func, ast.Name) and name in self.functions and deep < _DEEPEST:
            self._enter(self.functions[name], node, given, names, deep)
        elif name in _RUNS_A_COMMAND and isinstance(first, list) and first:
            self.found.append(Runs(words=tuple(_text(one) for one in first), source=source))
        elif name in _RUNS_A_COMMAND and isinstance(first, str):
            self.found.append(Runs(command=first, source=source))
        elif name in _CLIS and given:
            self.found.append(Runs(words=(name, *(w for one in given for w in _words(one))), source=source))
        elif name == "rmtree" and first is not None:
            self.found.append(Runs(words=("rm", "-rf", _text(first)), source=source))
        elif name == "connect" and "sqlite" in _whole_name(node.func):
            self._file = _text(first) if first is not None else ""
        elif name in _RUNS_SQL and isinstance(first, str):
            client = ("sqlite3", self._file) if self._file else ("sql",)
            self.found.append(Runs(words=(*client, first), source=source))
        elif name == "delete" and self.cloud and isinstance(node.func, ast.Attribute):
            place = self._value(node.func.value, names)
            if isinstance(place, str) and place.startswith("s3://"):
                emptied = "objects" in source or "object_versions" in source
                words = ("aws", "s3", "rm", "--recursive", place) if emptied else ("aws", "s3", "rb", place)
                self.found.append(Runs(words=words, source=source))
        elif _REMOVES.match(name) and isinstance(node.func, ast.Attribute):
            named = [one for one in node.keywords if one.arg and one.arg[:1].isupper()]
            if named or self.cloud:
                self.found.append(Runs(words=self._as_a_command(name, node, names), source=source))

    def _as_a_command(self, name: str, node: ast.Call, names: dict) -> tuple[str, ...]:
        """``rds.delete_db_instance(DBInstanceIdentifier="x")`` as the `aws` command it is."""
        service = self._value(node.func.value, names) if isinstance(node.func, ast.Attribute) else ""
        service = service[7:] if isinstance(service, str) and service.startswith("client:") else "account"
        # On the command line `aws s3` is the short one with `rb` and `rm`; this is the other.
        words = ["aws", "s3api" if service == "s3" else service, name.replace("_", "-")]
        for one in node.keywords:
            if one.arg is None:
                words.append("$parameters")
                continue
            flag = "--" + re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "-", one.arg).lower()
            value = self._value(one.value, names)
            if value is True:
                words.append(flag)
            elif value is False:
                words.append("--no-" + flag[2:])
            else:
                words += [flag, *_words(value)]
        return tuple(words)

    def _enter(self, function, node: ast.Call, given: list, names: dict, deep: int) -> None:
        inside = {key: value for key, value in names.items() if not key.startswith("$")}
        wanted = [one.arg for one in function.args.args]
        inside.update({one: f"${one}" for one in wanted})
        inside.update(dict(zip(wanted, given, strict=False)))
        inside.update({one.arg: self._value(one.value, names) for one in node.keywords if one.arg})
        if function.args.vararg:
            inside[function.args.vararg.arg] = given[len(wanted) :]
        self.statements(function.body, inside, deep + 1)

    def _value(self, node: ast.AST, names: dict):
        """What an expression comes to: text, a list, True or False. Text with a ``$`` in it when
        some of it is only known as the code runs."""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, bool) else str(node.value)
        if isinstance(node, ast.Name):
            return names.get(node.id, f"${node.id}")
        if isinstance(node, ast.List | ast.Tuple | ast.Set):
            out = []
            for one in node.elts:
                value = self._value(one.value if isinstance(one, ast.Starred) else one, names)
                out += value if isinstance(one, ast.Starred) and isinstance(value, list) else [value]
            return out
        if isinstance(node, ast.JoinedStr):
            return "".join(
                _text(self._value(one.value if isinstance(one, ast.FormattedValue) else one, names))
                for one in node.values
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self._value(node.left, names), self._value(node.right, names)
            if isinstance(left, list) and isinstance(right, list):
                return left + right
            return _text(left) + _text(right)
        if isinstance(node, ast.Call):
            return self._answered(node, names)
        if isinstance(node, ast.Attribute):
            inner = self._value(node.value, names)
            if isinstance(inner, str) and inner.startswith("s3://"):
                return inner
        source = ast.get_source_segment(self.code, node) or "…"
        return f"$({' '.join(source.split())})"

    def _answered(self, node: ast.Call, names: dict):
        name = _last_name(node.func)
        given = [self._value(one, names) for one in node.args]
        if name == "client" and given and isinstance(given[0], str):
            return f"client:{given[0]}"
        if name == "Bucket" and given:
            return f"s3://{_text(given[0])}"
        if name in ("str", "Path", "PurePath") and given:
            return "/".join(_text(one) for one in given)
        if name == "split" and isinstance(node.func, ast.Attribute) and not given:
            text = self._value(node.func.value, names)
            if isinstance(text, str) and "$" not in text:
                return text.split()
        if isinstance(node.func, ast.Attribute):
            inner = self._value(node.func.value, names)
            if isinstance(inner, str) and inner.startswith("s3://"):
                return inner
        source = ast.get_source_segment(self.code, node) or name
        return f"$({' '.join(source.split())})"


def _bind(target: ast.expr, value, names: dict) -> None:
    if isinstance(target, ast.Name):
        names[target.id] = value
    elif isinstance(target, ast.Tuple | ast.List):
        for index, one in enumerate(target.elts):
            known = isinstance(value, list) and index < len(value)
            _bind(one, value[index] if known else f"${getattr(one, 'id', 'each')}", names)


def _text(value) -> str:
    return " ".join(_text(one) for one in value) if isinstance(value, list) else str(value)


def _words(value) -> list[str]:
    return [_text(one) for one in value] if isinstance(value, list) else [_text(value)]


def _last_name(node: ast.expr) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _whole_name(node: ast.expr) -> str:
    if isinstance(node, ast.Attribute):
        return f"{_whole_name(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else ""


# --------------------------------------------------------------------------- #

_JS_STRING = r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
_JS_RUNS = re.compile(rf"\b(?:execSync|exec|execaCommand|execaCommandSync|execaSync)\(\s*{_JS_STRING}")
_JS_SPAWNS = re.compile(
    rf"\b(?:spawnSync|spawn|execFileSync|execFile|execa)\(\s*{_JS_STRING}\s*,\s*\[([^\]]*)\]"
)
_JS_REMOVES = re.compile(rf"\brm(?:Sync|dirSync|dir)?\(\s*{_JS_STRING}\s*,\s*\{{[^}}]*recursive\s*:\s*true")
_JS_SQL = re.compile(rf"\.(?:query|execute|raw|\$executeRawUnsafe|\$executeRaw|exec)\(?\s*{_JS_STRING}")
_JS_CLOUD = re.compile(r"new\s+((?:Delete|Terminate|Purge|Deregister)\w+)Command\(\s*(?:\{([^}]*)\})?")
_JS_PAIR = re.compile(rf"(\w+)\s*:\s*(?:\[([^\]]*)\]|{_JS_STRING}|([\w.$\[\]]+))")
_JS_SERVES = re.compile(r"\.listen\(|createServer|\bserve\(|module\.exports|^export\s", re.MULTILINE)


def _js_text(groups: Iterable[str | None]) -> str:
    return next((one for one in groups if one is not None), "")


def _js_list(inside: str) -> list[str]:
    return [_js_text(one.groups()) for one in re.finditer(_JS_STRING, inside)]


def javascript(code: str, from_file: bool = False) -> list[Runs]:
    """What this JavaScript would run, as far as patterns can say."""
    if from_file and _JS_SERVES.search(code):
        return []
    found: list[Runs] = []
    for one in _JS_RUNS.finditer(code):
        found.append(Runs(command=_js_text(one.groups()), source=" ".join(one.group().split()) + ")"))
    for one in _JS_SPAWNS.finditer(code):
        words = (_js_text(one.groups()[:3]), *_js_list(one.group(4)))
        found.append(Runs(words=words, source=" ".join(one.group().split()) + ")"))
    for one in _JS_REMOVES.finditer(code):
        words = ("rm", "-rf", _js_text(one.groups()))
        found.append(Runs(words=words, source=" ".join(one.group().split()) + "})"))
    for one in _JS_SQL.finditer(code):
        found.append(Runs(words=("sql", _js_text(one.groups())), source=" ".join(one.group().split()) + ")"))
    for one in _JS_CLOUD.finditer(code):
        words = ["aws", "account", _dashed(one.group(1))]
        for pair in _JS_PAIR.finditer(one.group(2) or ""):
            listed, plain = pair.group(2), pair.groups()[2:5]
            text = _js_text(plain) or f"${pair.group(6)}"
            values = _js_list(listed) if listed is not None else [text]
            words += ["--" + _dashed(pair.group(1)), *(values or ["$ids"])]
        found.append(Runs(words=tuple(words), source=" ".join(one.group().split()) + ")"))
    return found


def _dashed(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "-", name).lower()

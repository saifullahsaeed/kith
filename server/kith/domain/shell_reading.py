"""Which programs a shell command would start, worked out from its text. Nothing is run.

One answer for the three things that need it: what a command would delete for good
(`domain/wipes`), whether it deploys (`domain/deploys`), and which tests it runs
(`domain/tests_run`). Each used to be a pattern over the raw line in the places that asked anything
at all, and a pattern over the line cannot tell ``terraform destroy`` from ``grep "terraform
destroy"``, or see that a loop over four names is four deletions.

So a loop over a literal list is gone round, a variable set in the command is filled in, and a
heredoc, ``bash -c``, ``ssh host '…'``, inline Python and one level of script file are followed into.
What only exists once the command runs — ``$(…)``, a variable nobody set — stays in the words as it
was written, with its ``$``, so whoever reads them can say "not known" instead of guessing.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase

from kith.domain import code_reading
from kith.domain.shell_syntax import (
    Case,
    For,
    Function,
    Group,
    Part,
    Simple,
    Step,
    Token,
    While,
    assignment,
    listed,
    parse,
    quoted_parts,
)

#: The text of a file, or None when there is none to read. Given by the caller: nothing here
#: touches the disk.
Files = Callable[[str], str | None]

#: The most programs one command is followed through, so a loop inside a loop inside a loop ends.
_MOST_CALLS = 3_000
#: How far a command inside a command inside a command is followed.
_DEEPEST = 8
#: The longest `{1..n}` written out.
_LONGEST_RANGE = 500


class Unknown(str):
    """Text that holds something only known when the command runs. Never split at its spaces."""


@dataclass(frozen=True)
class Call:
    """One program a command starts, as far as the text says."""

    #: The program and its arguments. What is not known keeps its ``$``.
    words: tuple[str, ...]
    #: The folder it runs in. On another machine, ``~`` until it changes folder.
    folder: str = ""
    #: The command as it was written.
    source: str = ""
    #: What is typed into it: a heredoc, ``< file``, or an `echo` piped in. None when not known.
    fed: str | None = None
    #: The machine it runs on, when that is not this one.
    host: str = ""
    #: Whether it runs inside a container, whose own files are thrown away with it.
    contained: bool = False
    #: The script file it was read from, as named in the command.
    script: str = ""
    #: ``NAME=value`` put in front of it, and what the command exported before it.
    env: dict[str, str] = field(default_factory=dict)
    #: Whether the whole command succeeding means this did.
    proves: bool = False
    #: Whether what comes after it only runs if this succeeds.
    gates: bool = False
    #: 0 for a program the command itself names, more for one found inside it.
    depth: int = 0

    @property
    def program(self) -> str:
        return self.words[0].rsplit("/", 1)[-1] if self.words else ""


def known(word: str) -> bool:
    """Whether a word is all there, or partly worked out when the command runs."""
    return "$" not in word and "`" not in word


def within(folder: str, path: str, home: str = "~") -> str:
    """``path`` as a full path, from ``folder``. One that starts with something unknown is itself."""
    path = str(path)
    if path == "~" or path.startswith("~/"):
        path = home + path[1:]
    if path.startswith(("/", "$", "`")) or not folder:
        return posixpath.normpath(path) if path.startswith("/") else path
    return posixpath.normpath(f"{folder}/{path}")


def script_of(words: Iterable[str]) -> tuple[str, list[str]]:
    """The file a shell or an interpreter was told to run, and what that file was given.

    "" when there is none: the program is on the line (``-c``), typed in (``python3 - name``,
    ``bash -s -- name``), or a module. Then what follows is only what it was given.
    """
    program, *rest = words
    program = program.rsplit("/", 1)[-1]
    shell = program in _SHELLS or program in ("source", ".")
    if program in ("deno", "bun") and rest[:1] == ["run"]:
        rest = rest[1:]
    while rest and rest[0][:1] in ("-", "+"):
        flag, rest = rest[0], rest[1:]
        if flag == "--" or (flag == "-" and shell):
            break
        # `bash -n` checks a script and runs nothing.
        if flag == "-" or re.fullmatch(
            r"-[a-z]*[cns][a-z]*" if shell else r"-[a-zA-Z]*[cemp]|--eval|--print", flag
        ):
            return "", []
        if (shell and re.fullmatch(r"[-+][a-z]*[oO]", flag)) or (not shell and flag in _BEFORE_A_SCRIPT):
            rest = rest[1:]
    return (rest[0], rest[1:]) if rest else ("", [])


def only_looks(words: Iterable[str]) -> bool:
    """Whether these arguments ask what would happen, or how to use it, and do nothing."""
    words = list(words)
    if words[-1:] in (["help"], ["--version"]):
        return True
    return any(
        one in ("--help", "--dryrun", "--what-if", "-WhatIf", "--simulate", "--just-print")
        or (one.startswith("--dry-run") and not one.endswith(("=none", "=false")))
        for one in words
    )


def read(command: str, *, folder: str = "", home: str = "~", files: Files | None = None) -> list[Call]:
    """Every program ``command`` would start, in order. See the module docstring."""
    return follow(command, folder=folder, home=home, files=files)[0]


def follow(
    command: str, *, folder: str = "", home: str = "~", files: Files | None = None
) -> tuple[list[Call], bool]:
    """`read`, and whether it stopped before the end because there was too much to follow."""
    reader = _Reader(files or (lambda path: None), home)
    reader.text(command, _Scope(folder=folder, env={"HOME": [home], "PWD": [folder], "TMPDIR": ["/tmp"]}))
    return reader.calls, reader.cut


# --------------------------------------------------------------------------- #


@dataclass
class _Scope:
    """What is true at one place in a command: its variables, its folder, whose machine it is."""

    folder: str = ""
    env: dict[str, list[str]] = field(default_factory=dict)
    exported: set[str] = field(default_factory=set)
    #: Each with the text it was written in, which is what its commands are quoted from.
    functions: dict[str, tuple[Group, str]] = field(default_factory=dict)
    #: ``$1``, ``$2``… None when nobody said what they are.
    args: list[str] | None = None
    host: str = ""
    contained: bool = False
    script: str = ""
    depth: int = 0
    stops_on_error: bool = False
    pipes_fail: bool = False
    #: Functions being followed, so one that calls itself ends.
    inside: tuple[str, ...] = ()

    def inner(self, **changes) -> _Scope:
        """A copy for something that cannot change what is out here: a subshell, a script."""
        copied = {
            "env": dict(self.env),
            "exported": set(self.exported),
            "functions": dict(self.functions),
            "depth": self.depth + 1,
        }
        return replace(self, **{**copied, **changes})


@dataclass(frozen=True)
class _Fed:
    """What reaches a program's input: the text when known, and what it came from."""

    text: str | None = None
    by: str = ""


@dataclass(frozen=True)
class _Standing:
    """Where a program stands in its command. See `Call.proves` and `Call.gates`."""

    proves: bool = True
    gates: bool = False


_NOTHING = _Fed()
_BY_ITSELF = _Standing()
_MAYBE = _Standing(proves=False)

#: Programs that run the rest of their line, and which of their own options take a value.
_WRAPPERS: dict[str, frozenset[str]] = {
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-T", "-U"}),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "-C", "-S"}),
    "nohup": frozenset(),
    "time": frozenset(),
    "nice": frozenset({"-n"}),
    "command": frozenset(),
    "builtin": frozenset(),
    "exec": frozenset({"-a"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "timeout": frozenset({"-k", "-s", "--signal", "--kill-after"}),
    "gtimeout": frozenset({"-k", "-s", "--signal", "--kill-after"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "setsid": frozenset(),
    "npx": frozenset({"-p", "--package"}),
    "bunx": frozenset(),
    "uvx": frozenset({"--from", "--with"}),
}
#: The same, spelled as two words.
_WRAPPERS_OF_TWO: dict[tuple[str, str], frozenset[str]] = {
    ("uv", "run"): frozenset({"--with", "--python", "-p", "--group", "--extra", "--directory", "--project"}),
    ("poetry", "run"): frozenset(),
    ("pipenv", "run"): frozenset(),
    ("hatch", "run"): frozenset(),
    ("pdm", "run"): frozenset(),
    ("rye", "run"): frozenset(),
    ("bundle", "exec"): frozenset(),
    ("pnpm", "exec"): frozenset(),
    ("pnpm", "dlx"): frozenset(),
    ("yarn", "dlx"): frozenset(),
    ("yarn", "exec"): frozenset(),
    ("npm", "exec"): frozenset(),
    ("mise", "exec"): frozenset(),
    ("op", "run"): frozenset({"--env-file", "--account"}),
    ("doppler", "run"): frozenset({"-p", "-c", "--project", "--config"}),
    ("aws-vault", "exec"): frozenset({"-d", "--duration"}),
}
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
_PYTHON = re.compile(r"python(\d(\.\d+)?)?$")
_JAVASCRIPT = {"node", "bun", "deno", "tsx", "ts-node"}
#: What an interpreter takes a value for, ahead of the script it runs.
_BEFORE_A_SCRIPT = listed("-X -W -r --require --import --loader --experimental-loader --config")
#: ssh's options that take a value, which would otherwise read as the machine's name.
_SSH_VALUES = frozenset("-" + one for one in "bcDEeFIiJLlmOopQRSWw")
_EXEC_VALUES = frozenset({"-e", "--env", "-u", "--user", "-w", "--workdir", "-n", "--namespace", "-c",
                          "--container", "--env-file", "--index", "-p", "--project-name", "-f", "--file",
                          "--context", "--profile", "-v", "--volume", "--name", "--entrypoint", "--publish",
                          "-l", "--label"})  # fmt: skip
#: The option each of these reads a file of statements from.
_READS_A_FILE = {
    "psql": ("-f", "--file"),
    "cockroach": ("-f", "--file"),
    "sqlcmd": ("-i",),
    "cqlsh": ("-f", "--file"),
    "kubectl": ("-f", "--filename"),
    "oc": ("-f", "--filename"),
}


class _Reader:
    def __init__(self, files: Files, home: str) -> None:
        self.files, self.home = files, home
        self.calls: list[Call] = []
        self.cut = False
        self.written: dict[str, str] = {}
        self._left = _MOST_CALLS

    # ── lists and pipelines ───────────────────────────────────────────────────

    def text(self, command: str, scope: _Scope, standing: _Standing = _BY_ITSELF, fed: _Fed = _NOTHING):
        """Follow a command given as text. What it prints, when that is known."""
        if scope.depth > _DEEPEST:
            self.cut = True
            return None
        return self._steps(parse(command), command, scope, standing, fed)

    def _steps(self, steps: list[Step], text: str, scope: _Scope, standing: _Standing, fed: _Fed = _NOTHING):
        said: list[str | None] = []
        for index, step in enumerate(steps):
            goes_on = {"&&", "\n", ";"} if scope.stops_on_error else {"&&"}
            between = [one.after for one in steps[index:-1]]
            here = _Standing(
                proves=standing.proves and all(one in goes_on for one in between),
                gates=step.after in goes_on if index < len(steps) - 1 else standing.gates,
            )
            said.append(self._pipeline(step.stages, text, scope, here, fed))
        return "".join(one or "" for one in said) if said and None not in said else None

    def _pipeline(self, stages: list, text: str, scope: _Scope, standing: _Standing, fed: _Fed):
        out: str | None = None
        for index, node in enumerate(stages):
            last = index == len(stages) - 1
            here = standing if last or scope.pipes_fail else _MAYBE
            out = self._node(node, text, scope, here, fed)
            if not last:
                fed = _Fed(out, " ".join(self._written(node, text).split()))
        return out

    @staticmethod
    def _written(node, text: str) -> str:
        return text[node.start : node.end] if isinstance(node, Simple) else ""

    def _node(self, node, text: str, scope: _Scope, standing: _Standing, fed: _Fed) -> str | None:
        if self._left <= 0:
            self.cut = True
            return None
        if isinstance(node, Simple):
            return self._simple(node, text, scope, standing, fed)
        fed = self._fed_by(node.redirects, scope, fed)
        if isinstance(node, Function):
            scope.functions[node.name] = (node.body, text)
        elif isinstance(node, Group):
            scope = replace(scope, env=dict(scope.env)) if node.apart else scope
            self._steps(node.asks, text, scope, _Standing(False, True))
            for one in node.lists:
                self._steps(one, text, scope, standing if len(node.lists) == 1 else _MAYBE, fed)
        elif isinstance(node, For):
            self._for(node, text, scope, standing)
        elif isinstance(node, While):
            self._while(node, text, scope, fed)
        elif isinstance(node, Case):
            self._case(node, text, scope, standing)
        return None

    def _for(self, node: For, text: str, scope: _Scope, standing: _Standing) -> None:
        if node.values is None:
            values = scope.args if scope.args is not None else [Unknown("$@")]
        else:
            values = [one for token in node.values for one in self.expand(token, scope)]
        inside = _Standing(standing.proves and scope.stops_on_error, scope.stops_on_error)
        for value in values:
            if self._left <= 0:
                self.cut = True
                return
            scope.env[node.name] = [value]
            self._steps(node.body, text, scope, inside)

    def _while(self, node: While, text: str, scope: _Scope, fed: _Fed) -> None:
        """``while read NAME``, once for each line when the lines are known; once for any other."""
        names: list[str] = []
        first = node.asks[0].stages[0] if node.asks and node.asks[0].stages else None
        if isinstance(first, Simple) and first.words and first.words[0].bare == "read":
            names = [one.text for one in first.words[1:] if not one.text.startswith("-")]
        else:
            self._steps(node.asks, text, scope, _Standing(False, True))
        lines = [one for one in (fed.text or "").splitlines() if one.strip()] if names else []
        for line in lines or [None]:
            if self._left <= 0:
                self.cut = True
                return
            for name, value in zip(names, _shared_out(line, names, fed), strict=False):
                scope.env[name] = [value]
            self._steps(node.body, text, scope, _MAYBE)

    def _case(self, node: Case, text: str, scope: _Scope, standing: _Standing) -> None:
        word = "".join(self.expand(node.word, scope)) if node.word is not None else "$"
        for patterns, body in node.arms:
            wanted = ["".join(self.expand(one, scope)) for one in patterns]
            if known(word) and all(known(one) for one in wanted):
                if any(fnmatchcase(word, one) for one in wanted):
                    self._steps(body, text, scope, standing)
                    return
            else:
                self._steps(body, text, scope, _MAYBE)

    # ── one command ───────────────────────────────────────────────────────────

    def _simple(self, node: Simple, text: str, scope: _Scope, standing: _Standing, fed: _Fed) -> str | None:
        fed = self._fed_by(node.redirects, scope, fed)
        words = [one for token in node.words for one in self.expand(token, scope)]
        env = {name: scope.env[name][0] for name in scope.exported if scope.env.get(name)}
        for token in node.assigns:
            found = assignment(token)
            if found is None:
                continue
            name, adds, _ = found
            values = self._assigned(token, scope)
            if words:
                env[name] = " ".join(values)
            else:
                scope.env[name] = [*scope.env.get(name, []), *values] if adds else values
        out = None
        if words:
            self._left -= 1
            source = " ".join(text[node.start : node.end].split())
            out = self._launch(words, source, scope, standing, fed, env)
        for token in node.redirects:
            if token.text in (">", ">>", ">|") and token.target is not None and out is not None:
                self._keep(token, out, scope)
                out = ""
        return out

    def _keep(self, token: Token, text: str, scope: _Scope) -> None:
        """Remember what the command itself puts in a file, for when it then runs that file."""
        where = within(scope.folder, "".join(self.expand(token.target, scope)), self.home)
        before = self.written.get(where, "") if token.text == ">>" else ""
        self.written[where] = before + text

    def _fed_by(self, redirects: list[Token], scope: _Scope, fed: _Fed) -> _Fed:
        for token in redirects:
            if token.text in ("<<", "<<-") and token.body is not None:
                fed = _Fed("".join(self._filled(token.body, scope)))
            elif token.text == "<<<" and token.target is not None:
                fed = _Fed("\n".join(self.expand(token.target, scope)) + "\n")
            elif token.text == "<" and token.target is not None:
                name = "".join(self.expand(token.target, scope))
                fed = _Fed(self._file(name, scope), name)
        return fed

    def _file(self, name: str, scope: _Scope) -> str | None:
        if scope.host or not known(name):
            return None
        where = within(scope.folder, name, self.home)
        return self.written.get(where) or self.files(where)

    def _launch(
        self,
        words: list[str],
        source: str,
        scope: _Scope,
        standing: _Standing,
        fed: _Fed = _NOTHING,
        env: dict[str, str] | None = None,
    ) -> str | None:
        """Write down one program, and follow what it runs in turn. What it prints, when known."""
        env = dict(env or {})
        words = _unwrapped(words, env)
        if not words:
            return None
        program = words[0].rsplit("/", 1)[-1]
        if program == "xargs":
            self._xargs(words, source, scope, standing, fed, env)
            return None
        if words[0] in scope.functions and words[0] not in scope.inside:
            before, scope.args = scope.args, words[1:]
            outside, scope.inside = scope.inside, (*scope.inside, words[0])
            body, written = scope.functions[words[0]]
            self._node(body, written, scope, standing, fed)
            scope.args, scope.inside = before, outside
            return None
        if _PYTHON.match(program) and (module := _module(words)):
            words, program = module, module[0]  # `python -m pytest` is pytest
        self.calls.append(
            Call(
                words=tuple(str(one) for one in words),
                folder=scope.folder,
                source=source,
                fed=self._statements(program, words, scope, fed.text),
                host=scope.host,
                contained=scope.contained,
                script=scope.script,
                env=env,
                proves=standing.proves,
                gates=standing.gates,
                depth=scope.depth,
            )
        )
        return self._inside(program, words, source, scope, standing, fed)

    def _statements(self, program: str, words: list[str], scope: _Scope, fed: str | None) -> str | None:
        """What is typed into a program, with the file of statements it was told to read."""
        for flag in _READS_A_FILE.get(program, ()):
            for name in values_of(words, flag):
                held = self._file(name, scope)
                fed = f"{fed or ''}\n{held}" if held else fed
        return fed

    def _inside(
        self, program: str, words: list[str], source: str, scope: _Scope, standing: _Standing, fed: _Fed
    ) -> str | None:
        """Whatever a program is about to run or change for the ones after it."""
        rest = words[1:]
        if program in ("echo", "printf", "cat", "pwd", "mktemp", "tee"):
            return self._printed(program, rest, scope, fed)
        if program in ("cd", "pushd"):
            scope.folder = within(
                scope.folder, next((o for o in rest if o[:1] != "-"), "~"), self._home(scope)
            )
        elif program == "set":
            _settings(rest, scope)
        elif program in ("export", "local", "readonly", "declare", "typeset"):
            for one in rest:
                name, equals, value = one.partition("=")
                if equals:
                    scope.env[name] = [_same(one, value)]
                scope.exported.add(name)
        elif program == "shift":
            gone = int(rest[0]) if rest and rest[0].isdigit() else 1
            scope.args = scope.args[gone:] if scope.args is not None else None
        elif program == "eval":
            self.text(" ".join(rest), scope, standing)
        elif program == "trap" and rest:
            self.text(rest[0], scope.inner(), _MAYBE)
        elif program in _SHELLS:
            self._shell(rest, scope, standing, fed)
        elif program in ("source", "."):
            self._script(rest, scope, standing, shell=True, same=True)
        elif program == "ssh":
            self._ssh(rest, scope, standing, fed)
        elif program in ("docker", "podman", "docker-compose", "kubectl", "oc") and "exec" in rest:
            self._container(program, rest[rest.index("exec") + 1 :], source, scope, standing, fed)
        elif "run" in rest[:4] and (program == "docker-compose" or rest[:1] == ["compose"]):
            self._container(program, rest[rest.index("run") + 1 :], source, scope, standing, fed)
        elif program == "aws" and "send-command" in rest:
            self._sent_to_servers(rest, source, scope)
        elif program == "gcloud" and "ssh" in rest and (sent := values_of(rest, "--command")):
            self.text(sent[0], self._elsewhere(scope, "the server"), standing)
        elif _PYTHON.match(program):
            self._interpreted(rest, scope, standing, fed, ("-c",), code_reading.python)
        elif program in _JAVASCRIPT:
            self._interpreted(rest, scope, standing, fed, ("-e", "--eval", "-p"), code_reading.javascript)
        elif "/" in words[0] or program.endswith((".py", ".sh", ".js")):
            self._script(words, scope, standing)
        return None

    def _home(self, scope: _Scope) -> str:
        return "~" if scope.host else self.home

    def _printed(self, program: str, rest: list[str], scope: _Scope, fed: _Fed) -> str | None:
        if program == "pwd":
            return scope.folder + "\n"
        if program == "mktemp":
            return "/tmp/mktemp.made\n"
        if program == "tee":
            for name in rest:
                if fed.text is not None and not name.startswith("-"):
                    self.written[within(scope.folder, name, self.home)] = fed.text
            return fed.text
        if program == "cat":
            held = [self._file(one, scope) for one in rest if not one.startswith("-")] or [fed.text]
            return "".join(one or "" for one in held) if None not in held else None
        if program == "printf" and rest:
            return _printf(rest[0], rest[1:])
        plain = rest
        while plain and re.fullmatch(r"-[neE]+", plain[0]):
            plain = plain[1:]
        said = " ".join(plain)
        return (said.replace("\\n", "\n") if "-e" in rest[:2] else said) + "\n"

    # ── the programs that run other programs ──────────────────────────────────

    def _shell(self, rest: list[str], scope: _Scope, standing: _Standing, fed: _Fed) -> None:
        on, typed_in = 0, False
        while on < len(rest) and rest[on][:1] in "-+" and rest[on]:
            flag = rest[on]
            typed_in = typed_in or re.fullmatch(r"-[a-z]*s[a-z]*", flag) is not None
            if flag.startswith("--"):
                on += 1
            elif "n" in flag and "c" not in flag:
                return  # `bash -n` reads a script to check it and runs nothing
            elif "c" in flag:
                inner = scope.inner(args=rest[on + 2 :])
                inner.stops_on_error = "e" in flag
                self.text(rest[on + 1] if on + 1 < len(rest) else "", inner, standing)
                return
            else:
                on += 2 if flag[-1] in "oO" else 1
        if on < len(rest) and not typed_in:
            self._script(rest[on:], scope, standing, shell=True)
        elif fed.text:  # and with `-s`, the words on the line are what it was given
            self.text(fed.text, scope.inner(stops_on_error=False, args=rest[on:]), standing)

    def _script(
        self, words: list[str], scope: _Scope, standing: _Standing, *, shell: bool = False, same: bool = False
    ) -> None:
        """A script file this command runs: one level, and not when it was only asked what it does."""
        if not words or scope.script or only_looks(words[1:]) or words[1:2] == ["-h"]:
            return
        text = self._file(words[0], scope)
        if not text or "\0" in text or waits_for_a_go_ahead(text, words[1:]):
            return
        first = text.split("\n", 1)[0]
        if not shell:
            name = words[0].lower()
            for reads, endings, runs in (
                (code_reading.python, (".py",), "python"),
                (code_reading.javascript, (".js", ".mjs", ".cjs", ".ts"), "node"),
            ):
                if name.endswith(endings) or (first.startswith("#!") and runs in first):
                    self._code(reads(text, True), scope.inner(script=words[0]), standing)
                    return
            if first.startswith("#!") and not re.search(r"\b(ba|z|da|k)?sh\b", first):
                return
        inner = scope if same else scope.inner(args=words[1:])
        before = inner.script
        inner.script = words[0]
        if first.startswith("#!") and re.search(r"\s-\w*e", first):
            inner.stops_on_error = True
        self.text(text, inner, standing)
        inner.script = before

    def _interpreted(
        self, rest: list[str], scope: _Scope, standing: _Standing, fed: _Fed, flags: tuple[str, ...], reads
    ) -> None:
        """Python or JavaScript: given on the line, typed in, or in a file."""
        if given := [one for flag in flags for one in values_of(rest, flag)]:
            self._code(reads(given[0], False), scope.inner(), standing)
            return
        named = next((one for one in rest if not one.startswith("-") or one == "-"), "-")
        if named == "-":
            self._code(reads(fed.text or "", False), scope.inner(), standing)
        elif not scope.script and known(named):
            words = rest[rest.index(named) :]
            text = self._file(named, scope)
            if text and not only_looks(words[1:]) and not waits_for_a_go_ahead(text, words[1:]):
                self._code(reads(text, True), scope.inner(script=named), standing)

    def _code(self, found: list[code_reading.Runs], scope: _Scope, standing: _Standing) -> None:
        """The programs a piece of code starts, and the deletions it asks a service for."""
        for one in found:
            if self._left <= 0:
                self.cut = True
                return
            self._left -= 1
            inner = scope.inner()
            if one.command is not None:
                self.text(one.command, inner, _MAYBE)
            elif one.words:
                self._launch([_as_known(word) for word in one.words], one.source, inner, _MAYBE)

    def _elsewhere(self, scope: _Scope, host: str) -> _Scope:
        """The same place on another machine: none of this one's folders or variables."""
        env = {"HOME": ["~"], "TMPDIR": ["/tmp"]}
        return scope.inner(
            host=host, folder="~", contained=False, env=env, functions={}, args=None, stops_on_error=False
        )

    def _ssh(self, rest: list[str], scope: _Scope, standing: _Standing, fed: _Fed) -> None:
        on = _past_options(rest, 0, _SSH_VALUES)
        if on >= len(rest):
            return
        there, said = self._elsewhere(scope, rest[on]), rest[on + 1 :]
        if said:
            self.text(" ".join(said), there, standing, fed)
        elif fed.text:
            self.text(fed.text, there, standing)

    def _container(
        self, program: str, rest: list[str], source: str, scope: _Scope, standing: _Standing, fed: _Fed
    ) -> None:
        on = _past_options(rest, 0, _EXEC_VALUES) + 1  # past the container's name
        if program in ("kubectl", "oc"):
            if "--" not in rest:
                return
            on = rest.index("--") + 1
        if on < len(rest):
            inner = scope.inner(contained=True, folder="/")
            self._launch([_as_known(one) for one in rest[on:]], source, inner, standing, fed)

    def _sent_to_servers(self, rest: list[str], source: str, scope: _Scope) -> None:
        """``aws ssm send-command``: every quoted line of its parameters is a line of shell."""
        ids = [one for one in options(rest)[1].get("--instance-ids", []) if known(one)]
        there = self._elsewhere(scope, ", ".join(ids) or "the servers it is sent to")
        for given in values_of(rest, "--parameters") + values_of(rest, "--cli-input-json"):
            text = self._file(given[7:], scope) if given.startswith("file://") else given
            lines = re.findall(r'"((?:[^"\\]|\\.)*)"', text or "") or [(text or "").partition("=")[2]]
            said = [re.sub(r"\\(.)", r"\1", one) for one in lines if one not in ("commands", "Parameters")]
            self.text("\n".join(said), there, _MAYBE)

    def _xargs(self, words, source, scope: _Scope, standing: _Standing, fed: _Fed, env) -> None:
        on, each, mark = 1, False, ""
        while on < len(words) and words[on].startswith("-"):
            flag = words[on]
            if flag in ("-n", "-L"):
                each = words[on + 1 : on + 2] == ["1"]
            if flag == "-I":
                mark = words[on + 1] if on + 1 < len(words) else "{}"
            elif flag.startswith("-I"):
                mark = flag[2:]
            on += 2 if flag in ("-n", "-L", "-P", "-I", "-s", "-d", "-E", "--max-args", "--max-procs") else 1
        runs = words[on:]
        if not runs:
            return
        given: list[str]
        if fed.text is not None:
            given = fed.text.splitlines() if mark else fed.text.split()
        else:
            given = [Unknown(f"$({fed.by or 'what comes before it'})")]
            source = f"{fed.by} | {source}" if fed.by else source  # which is where the names are
        if mark:
            for one in given:
                filled: list[str] = [_same(one, o.replace(mark, one)) for o in runs]
                self._launch(filled, source, scope, _MAYBE, env=env)
        else:
            for batch in [[one] for one in given] if each else [given]:
                self._launch([*runs, *batch], source, scope, standing, env=env)

    # ── words ─────────────────────────────────────────────────────────────────

    def _assigned(self, token: Token, scope: _Scope) -> list[str]:
        if token.array is not None:
            return [one for item in token.array for one in self.expand(item, scope)]
        found = assignment(token)
        return [_all_of(self._filled(found[2], scope))] if found is not None else []

    def _filled(self, parts: list[Part], scope: _Scope) -> list[str]:
        """Each piece as text, with nothing split."""
        return [_all_of(self._value(one, scope)[0], " ") for one in parts]

    def expand(self, token: Token | None, scope: _Scope) -> list[str]:
        """The words one written word comes to, as the shell would split them."""
        if token is None:
            return []
        if all(one.kind == "text" and not one.quoted for one in token.parts):
            return _braces("".join(one.value for one in token.parts))
        out: list[str] = []
        building: str | None = None
        for part in token.parts:
            values, several = self._value(part, scope)
            if part.kind == "text" or (part.quoted and not several):
                pieces = [_all_of(values, " ")]
            elif part.quoted:
                pieces = list(values)
            else:
                pieces = [p for one in values for p in ([one] if isinstance(one, Unknown) else one.split())]
            for index, piece in enumerate(pieces):
                if index:
                    if building is not None:
                        out.append(building)
                    building = piece
                else:
                    building = piece if building is None else _all_of([building, piece])
        if building is not None:
            out.append(building)
        return out

    def _value(self, part: Part, scope: _Scope) -> tuple[list[str], bool]:
        """What one piece of a word holds, and whether it is a list that stays separate words."""
        if part.kind == "text":
            return [part.value], False
        if part.kind == "sub":
            said = self.text(part.value, scope.inner(), _MAYBE)
            if said is not None:
                return [_as_known(said.rstrip("\n"))], False
            return [Unknown(f"$({' '.join(part.value.split())})")], False
        return self._variable(part.value, scope)

    def _variable(self, inside: str, scope: _Scope) -> tuple[list[str], bool]:
        written = Unknown(f"${inside}" if re.fullmatch(r"\w+|[@*#?$!-]", inside) else f"${{{inside}}}")
        found = re.match(r"([A-Za-z_]\w*|\d+|[@*#?$!-])(\[[^\]]*\])?", inside)
        if found is None:
            return [written], False
        name, at, rest = found.group(1), found.group(2) or "", inside[found.end() :]
        several = at in ("[@]", "[*]") or name in "@*"
        if name in "@*":
            values = scope.args
        elif name.isdigit():
            given = scope.args
            values = (
                None
                if given is None or name == "0"
                else [given[int(name) - 1]]
                if int(name) <= len(given)
                else []
            )
        else:
            values = scope.env.get(name)
        if rest[:2] in (":-", ":=") or rest[:1] in ("-", "="):
            if not values or values == [""]:
                fallback = rest[2:] if rest[0] == ":" else rest[1:]
                values = [_all_of(self._filled(quoted_parts(fallback), scope))]
        elif rest and not rest.startswith((":?", "?")):
            return [written], False
        if values is None:
            return [written], False
        if at and not several:
            index = at[1:-1]
            return (
                [values[int(index)]] if index.isdigit() and int(index) < len(values) else [written]
            ), False
        return (values, True) if several else (values[:1], False)


# --------------------------------------------------------------------------- #


def _all_of(pieces: Iterable[str], between: str = "") -> str:
    """Joined, and still marked as not known when any piece of it was."""
    pieces = list(pieces)
    text = between.join(pieces)
    return Unknown(text) if any(isinstance(one, Unknown) for one in pieces) else text


def _same(marked: str, text: str) -> str:
    return Unknown(text) if isinstance(marked, Unknown) else text


def _as_known(text: str) -> str:
    return text if known(text) else Unknown(text)


def _shared_out(line: str | None, names: list[str], fed: _Fed) -> list[str]:
    """One line across the names `read` was given, the last taking what is left."""
    if line is None:
        by = f"$({fed.by})" if fed.by else ""
        return [Unknown(by or f"${name}") for name in names]
    if not known(line):
        return [Unknown(line)] * len(names)
    return line.split(None, len(names) - 1) if len(names) > 1 else [line.strip()]


def _braces(text: str) -> list[str]:
    """``a{b,c}`` as ``ab ac``, and ``{1..3}`` as ``1 2 3``."""
    found = re.search(r"\{([^{}]*,[^{}]*|-?\d+\.\.-?\d+)\}", text)
    if found is None:
        return [text]
    inside = found.group(1)
    if "," in inside:
        choices = inside.split(",")
    else:
        low, high = (int(one) for one in inside.split(".."))
        choices = [str(one) for one in range(low, high + 1)][:_LONGEST_RANGE]
    if len(choices) > _LONGEST_RANGE:
        return [text]
    out: list[str] = []
    for one in choices:
        out += _braces(text[: found.start()] + one + text[found.end() :])
        if len(out) > _LONGEST_RANGE:
            break
    return out


def _printf(form: str, values: list[str]) -> str | None:
    form = form.replace("\\n", "\n").replace("\\t", "\t")
    slots = len(re.findall(r"%[sdq]", form))
    if not slots:
        return form
    out = []
    for at in range(0, max(1, len(values)), slots):
        batch = iter(values[at : at + slots])
        out.append(re.sub(r"%[sdq]", lambda _found, given=batch: next(given, ""), form))
    return "".join(out)


def _settings(rest: list[str], scope: _Scope) -> None:
    """``set -euo pipefail`` and its kin."""
    for index, one in enumerate(rest):
        if one.startswith("-") and "e" in one.lstrip("-") and not one.startswith("--"):
            scope.stops_on_error = True
        elif one.startswith("+") and "e" in one:
            scope.stops_on_error = False
        if one.endswith("o") and one.startswith("-") and rest[index + 1 : index + 2] == ["pipefail"]:
            scope.pipes_fail = True
        if one == "errexit":
            scope.stops_on_error = True


#: The options a script takes to go from saying what it would do to doing it.
_GO_AHEAD = r"--(?:apply|execute|confirm|really|do-it|for-real|yes|delete|destroy|go)"
_ASKS_FOR_IT = re.compile(
    rf"""add_argument\(\s*["']{_GO_AHEAD}["']|["']{_GO_AHEAD}["']\s+(?:not\s+)?in\s+sys\.argv"""
    rf"""|==?\s*["']?{_GO_AHEAD}["']?\s*\]|^\s*{_GO_AHEAD}\)""",
    re.MULTILINE,
)


def waits_for_a_go_ahead(text: str, args: list[str]) -> bool:
    """Whether a script has an option for going ahead, and was started without it.

    Printing the list first is what was asked for in the first place, so the run that prints it is
    not treated as the run that deletes."""
    return bool(_ASKS_FOR_IT.search(text)) and not any(re.match(_GO_AHEAD, one) for one in args)


def _unwrapped(words: list[str], env: dict[str, str]) -> list[str]:
    """The program itself, past `sudo`, `env`, `timeout 60`, `npx` and the like."""
    while words:
        program = words[0].rsplit("/", 1)[-1]
        takes = _WRAPPERS.get(program)
        on = 1
        if takes is None and len(words) > 1:
            takes, on = _WRAPPERS_OF_TWO.get((program, words[1])), 2
        if takes is None:
            return words
        on = _past_options(words, on, takes)
        while on < len(words) and re.match(r"[A-Za-z_]\w*=", words[on]):
            name, _, value = words[on].partition("=")
            env[name] = value
            on += 1
        if program in ("timeout", "gtimeout") or (program == "aws-vault" and "--" not in words):
            on += 1  # how long, or which account
        if program == "aws-vault" and "--" in words:
            on = words.index("--") + 1
        words = words[on:]
    return words


def _module(words: list[str]) -> list[str]:
    """What `python -u -m pytest -q` runs, as `pytest -q`. Empty when it is not given a module."""
    on = 1
    while on < len(words) and words[on].startswith("-") and words[on] not in ("-", "--", "-m"):
        on += 2 if words[on] in _BEFORE_A_SCRIPT else 1
    return words[on + 1 :] if words[on : on + 1] == ["-m"] else []


def _past_options(words: list[str], on: int, takes_a_value: frozenset[str]) -> int:
    while on < len(words) and words[on].startswith("-") and len(words[on]) > 1:
        if words[on] == "--":
            return on + 1
        on += 2 if words[on] in takes_a_value else 1
    return on


def values_of(words: list[str] | tuple[str, ...], flag: str) -> list[str]:
    """What follows each use of an option, as ``-f x``, ``--file x`` or ``--file=x``."""
    out = []
    for index, one in enumerate(words):
        if one == flag and index + 1 < len(words):
            out.append(words[index + 1])
        elif flag.startswith("--") and one.startswith(flag + "="):
            out.append(one[len(flag) + 1 :])
    return out


#: Options that never take a value, so what follows one is not its value.
_ALONE = listed(
    "--quiet -q --yes -y --force -f --all --recursive -r -R --auto-approve -auto-approve --no-wait --cascade "
    "--skip-final-snapshot --delete-automated-backups --no-delete-automated-backups --if-exists -i "
    "--no-paginate --debug --only-show-errors --async --now --linked --local"
)


def options(words: list[str] | tuple[str, ...]) -> tuple[list[str], dict[str, list[str]]]:
    """A command line as its plain words and its options, each with every value it was given."""
    plain: list[str] = []
    named: dict[str, list[str]] = {}
    current: list[str] | None = None
    for one in words:
        if one.startswith("-") and len(one) > 1 and not re.fullmatch(r"-\d+", one):
            flag, equals, value = one.partition("=")
            held = named.setdefault(flag, [])
            if equals:
                held.append(value)
            current = None if equals or flag in _ALONE else held
        elif current is not None:
            current.append(one)
        else:
            plain.append(one)
    return plain, named

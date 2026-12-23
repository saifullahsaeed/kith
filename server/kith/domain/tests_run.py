"""Which tests a command runs, how much of the project they cover, and whether they passed.

Read from the text of the command (`shell_reading`), so a run started in the shell, in the
background or by the `check` tool is judged the same way. `services/tested` keeps what this says
and asks about it around a deploy.

Told apart by what was named, because that is the difference between "the tests pass" and "the
test I just wrote passes":

* ``whole``   nothing was named, so it is everything the runner finds from its folder
* ``area``    folders were named
* ``narrow``  files, test names, or only what failed last time

Counting something as a run when it is not is the dangerous mistake, since it says the code was
tested. So a program is a runner only by a name that is one, a `check` script only when it can be
seen to run one, and a run whose result cannot be read has no result.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, replace

from kith.domain.shell_reading import Call, Files, known, only_looks, values_of, within
from kith.domain.shell_syntax import listed

PYTEST, NODE, GO, CARGO = "pytest", "npm test", "go test", "cargo test"
#: The runner of something that runs whatever the project has: `make test`, its own `check` script.
ANY = ""


@dataclass(frozen=True)
class Run:
    """One run of some tests."""

    #: As `engine/run/testing` names them, or `ANY`.
    runner: str
    scope: str
    #: The folders it covers, as full paths. For a narrow run, the folder it ran in.
    areas: tuple[str, ...]
    #: The command as it was written.
    said: str = ""
    #: Whether the whole command succeeding means these passed.
    proves: bool = False
    #: Whether what comes after it only happens if these pass.
    gates: bool = False
    #: Its place among the programs the command starts, and the script it was read from.
    at: int = 0
    script: str = ""


#: Folders that hold a project's tests, and words in their names that say what kind of test it is
#: rather than which part of the project it is for.
_TEST_FOLDERS = listed("test tests spec specs __tests__")
_KINDS = listed("unit unittests integration functional")
_SHELLS = listed("bash sh zsh dash ksh")
_CODE_FILE = re.compile(r"\.(py|[cm]?[tj]sx?|go|rs|rb|php|java|kt|swift|cs|exs?)(:\d+)*$")

#: The options of each runner that take the word after them, so that word is not a folder.
_TAKES = {
    PYTEST: listed(
        "-n -p -o -c -W -s -t --tb --maxfail --timeout --junitxml --junit-xml --rootdir --confcutdir --dist "
        "--ignore --ignore-glob --deselect --durations --cov --cov-report --basetemp --log-level "
        "--log-cli-level --numprocesses --capture --color --settings --pattern --parallel -e --session"
    ),
    NODE: listed(
        "--config -c --project --root --dir --reporter --outputFile --maxWorkers --minWorkers --pool "
        "--environment --testTimeout --retry --bail --mode --selectProjects --coverageDirectory -w --workspace "
        "--prefix -C --cwd --filter"
    ),
    GO: listed("-timeout -count -parallel -p -tags -coverprofile -bench -benchtime -cpu -ldflags -coverpkg"),
    CARGO: listed("--features --target --target-dir -j --jobs --profile --manifest-path --color -E"),
    ANY: listed("-C -f -j --file --directory --justfile"),
}
#: The options that leave only some of the tests.
_CHOOSES = {
    PYTEST: listed(
        "-k --lf --last-failed --sw --stepwise --picked --testmon --splits --group --shard-id --tag"
    ),
    NODE: listed(
        "-t --testNamePattern --testPathPattern --testPathPatterns --changed --onlyChanged -o --shard "
        "--findRelatedTests --related --lastCommit --onlyFailures --grep -g"
    ),
    GO: listed("-run -skip"),
    CARGO: listed("--test --bin --example --doc"),
    ANY: listed("-k --filter --only --changed"),
}
#: The options that list or explain the tests and run none.
_ONLY_LISTS = listed(
    "--collect-only --co --fixtures --markers --setup-plan --listTests --showConfig --version -V -list --list "
    "--no-run -h"
)

_NODE_RUNNERS = listed("vitest jest mocha ava react-scripts")
_PACKAGE_MANAGERS = listed("npm pnpm yarn bun deno")
_TASKS = listed("make gmake just task rake gradle gradlew mvn mvnw dotnet swift mix bazel rails composer")
#: `test`, `check`, `test:ci`, `test-ui`: a task's name, and what is left says which tests.
_TASK = re.compile(r"(?:run[-_:])?(?:tests?|checks?)(?:[-_:.](?P<part>[\w.:-]+))?$")
_EVERYTHING = listed("all ci run once full suite coverage cov silent quiet watch verbose no-watch nowatch")
#: A project's own script: `check`, `run_tests.sh`, `test-all`.
_CHECK_SCRIPT = re.compile(r"(?:run[-_]?)?(?:all[-_]?)?(?:tests?|checks?)(?:[-_]?(?:all|suite))?$")
_KNOWN_RUNNER = re.compile(
    r"pytest|unittest|vitest|jest|mocha|(npm|pnpm|yarn|bun)( run)?( --?\w+)* test|(cargo|go|make|swift|dotnet) test"
    r"|gradlew? test|phpunit|rspec|manage\.py test|\btox\b"
)
_NOT_THIS_PROJECT = ("/usr/", "/bin/", "/tmp/", "/private/", "/var/", "/opt/", "/sbin/")


def read(calls: list[Call], *, home: str = "~", files: Files | None = None) -> list[Run]:
    """Every run of tests among these programs, in order."""
    found: list[Run] = []
    counted: set[str] = set()
    here = ""
    for at, call in enumerate(calls):
        if not call.contained and not call.host:
            here = call.folder
        if call.host or call.script in counted or not call.words or only_looks(call.words[1:]):
            continue
        # A container holds this project under a folder of its own, so it is where it was started.
        folder = here if call.contained else call.folder
        words, script = _named(call.words)
        told = _by_name(words, folder, script=script, home=home, files=files)
        if told is None:
            continue
        if script:
            counted.add(script)  # and the runners inside it are this same run
        found.append(
            replace(told, said=call.source, proves=call.proves, gates=call.gates, at=at, script=call.script)
        )
    return found


def _named(words: tuple[str, ...]) -> tuple[list[str], str]:
    """The runner and its arguments, past what starts it; and the script, when it is a file."""
    program = words[0].rsplit("/", 1)[-1]
    rest = list(words[1:])
    if program in _SHELLS:
        while rest and rest[0].startswith("-"):
            if "c" in rest[0] or "n" in rest[0]:
                return [], ""
            rest = rest[1:]
        return (rest, rest[0]) if rest else ([], "")
    if program == "coverage" and "-m" in rest:
        return rest[rest.index("-m") + 1 :], ""
    if re.match(r"python[\d.]*$", program):
        rest = [one for index, one in enumerate(rest) if not one.startswith("-") or index]
        return (rest, rest[0]) if rest else ([], "")
    if program in _PACKAGE_MANAGERS and rest:
        after = _positionals(rest, _TAKES[NODE])
        if after and after[0] in _NODE_RUNNERS:
            return rest[rest.index(after[0]) :], ""  # `yarn vitest run`
    return list(words), words[0] if "/" in words[0] else ""


def _by_name(words: list[str], folder: str, *, script: str, home: str, files: Files | None) -> Run | None:
    if not words or any(one in _ONLY_LISTS for one in words[1:]):
        return None
    program, rest = words[0].rsplit("/", 1)[-1], words[1:]
    if program in _PACKAGE_MANAGERS or program in _TASKS:
        where = _moved(rest, folder, home, "--prefix", "-C", "--cwd", "--dir", "--directory")
        told = (_package_script if program in _PACKAGE_MANAGERS else _task)(rest, where, home)
        return told if told and not _only_checks(program, rest, where, files) else None
    stem = re.sub(r"\.(sh|bash|py|exe)$", "", program)
    if re.search(r"(^|[-_.])py\.?test([-_.]|$)", stem) and not stem.startswith("test_"):
        return _chosen(PYTEST, rest, folder, home)
    if program == "unittest":
        return _unittest([one for one in rest if one != "discover"], folder, home)
    if program == "manage.py" and rest[:1] == ["test"]:
        return _labels(rest[1:], folder)
    if program in ("tox", "nox"):
        return Run(PYTEST, "whole", (folder,))
    if program in _NODE_RUNNERS:
        if rest[:1] in (["list"], ["init"], ["bench"]):
            return None
        chosen = [one for one in rest if one not in ("run", "watch", "dev", "test")]
        return _chosen(NODE, chosen, _moved(rest, folder, home, "--root", "--dir"), home)
    if program == "go" and rest[:1] == ["test"]:
        return _go(rest[1:], folder, home)
    if program == "cargo" and (rest[:1] == ["test"] or rest[:2] == ["nextest", "run"]):
        return _cargo(rest[1 if rest[0] == "test" else 2 :], folder)
    if program in ("rspec", "phpunit", "ctest", "gotestsum"):
        return _chosen(ANY, rest, folder, home)
    return _check_script(script, rest, folder, home, files) if script else None


# ── each runner's own way of naming what to run ───────────────────────────────


def _positionals(rest: list[str], takes: frozenset[str]) -> list[str]:
    """The words that are neither an option nor what an option was given."""
    out: list[str] = []
    skip = False
    for one in rest:
        if skip:
            skip = False
        elif one.startswith("-") and len(one) > 1:
            skip = one in takes
        else:
            out.append(one)
    return out


def _moved(rest: list[str], folder: str, home: str, *flags: str) -> str:
    """The folder a runner was told to run in, when it was not the one it was started from."""
    given = [one for flag in flags for one in values_of(rest, flag)]
    return within(folder, given[0], home) if given else folder


def _chooses(runner: str, rest: list[str]) -> bool:
    if any(one.partition("=")[0] in _CHOOSES[runner] for one in rest):
        return True
    # `-m "not slow"` leaves a few out; `-m smoke` runs a few.
    return runner == PYTEST and any(not one.startswith("not ") for one in values_of(rest, "-m"))


def _chosen(runner: str, rest: list[str], folder: str, home: str) -> Run:
    """A runner given files and folders the plain way."""
    narrow = Run(runner, "narrow", (folder,))
    if _chooses(runner, rest):
        return narrow
    named = _positionals(rest, _TAKES[runner] | {"-m"})
    if not all(_is_a_folder(one, runner) for one in named):
        return narrow
    return _folders(runner, [within(folder, one, home) for one in named], folder)


def _is_a_folder(word: str, runner: str) -> bool:
    if not known(word) or "::" in word or re.search(r"[*?\[]", word) or _CODE_FILE.search(word):
        return False
    # vitest and jest look for a bare word anywhere in a file's path, which is choosing files.
    return runner != NODE or "/" in word or word in (*_TEST_FOLDERS, ".", "src", "app", "lib", "packages")


def _folders(runner: str, named: list[str], folder: str) -> Run:
    """Whole when the folder of tests itself was named, or the folder it ran in; else those areas."""
    if not named:
        return Run(runner, "whole", (folder,))
    whole = [
        posixpath.dirname(one) if posixpath.basename(one) in _TEST_FOLDERS else one if one == folder else ""
        for one in named
    ]
    if all(whole):
        return Run(runner, "whole", tuple(dict.fromkeys(whole)))
    return Run(runner, "area", tuple(dict.fromkeys(named)))


def _unittest(rest: list[str], folder: str, home: str) -> Run:
    start = values_of(rest, "-s")
    if _positionals(rest, _TAKES[PYTEST]) or "-k" in rest:
        return Run(PYTEST, "narrow", (folder,))
    return _folders(PYTEST, [within(folder, one, home) for one in start], folder)


def _labels(rest: list[str], folder: str) -> Run:
    """Django's: the apps to test, or a dotted path into one."""
    named = _positionals(rest, _TAKES[PYTEST])
    if _chooses(PYTEST, rest) or any("." in one or not known(one) for one in named):
        return Run(PYTEST, "narrow", (folder,))
    return _folders(PYTEST, [within(folder, one) for one in named], folder)


def _package_script(rest: list[str], folder: str, home: str) -> Run | None:
    """`npm test`, `pnpm run test:unit`, `yarn test -- src/chat`."""
    after = rest[rest.index("--") + 1 :] if "--" in rest else []
    plain = _positionals(rest[: rest.index("--")] if "--" in rest else rest, _TAKES[NODE])
    if plain[:1] in (["run"], ["run-script"]):
        plain = plain[1:]
    if not plain:
        return None
    task = _TASK.match("test" if plain[0] == "t" else plain[0])
    if task is None:
        return None
    run = _chosen(NODE, [*plain[1:], *after], folder, home)
    part = task["part"] or ""
    if run.scope == "whole" and part not in ("", *_EVERYTHING):
        return replace(run, scope="area", areas=(_part_of(folder, part),))
    return run


def _part_of(folder: str, part: str) -> str:
    """What `test:unit` or `test-billing` is for: all of the folder, or the part it names."""
    return folder if part in _KINDS else within(folder, part)


def _go(rest: list[str], folder: str, home: str) -> Run:
    if _chooses(GO, rest):
        return Run(GO, "narrow", (folder,))
    named = _positionals(rest, _TAKES[GO])
    if "./..." in named or "..." in named:
        return Run(GO, "whole", (folder,))
    if any(_CODE_FILE.search(one) or not known(one) for one in named):
        return Run(GO, "narrow", (folder,))
    areas = [within(folder, re.sub(r"/?\.\.\.$", "", one), home) for one in named] or [folder]
    return Run(GO, "area", tuple(areas))


def _cargo(rest: list[str], folder: str) -> Run:
    rest = rest[: rest.index("--")] if "--" in rest else rest
    crates = [*values_of(rest, "-p"), *values_of(rest, "--package")]
    if _chooses(CARGO, rest) or _positionals(rest, _TAKES[CARGO] | {"-p", "--package"}):
        return Run(CARGO, "narrow", (folder,))
    if crates:
        return Run(CARGO, "area", tuple(within(folder, one) for one in crates))
    return Run(CARGO, "whole", (folder,))


def _only_checks(program: str, rest: list[str], folder: str, files: Files | None) -> bool:
    """Whether a task called `check` runs something other than tests, as far as its file says.

    With no file to read, `make check` is the tests by convention and `npm run check` is not.
    """
    name = next((one for one in rest if one.startswith("check")), "")
    if not name or any(one.startswith("test") for one in rest):
        return False
    if program in _PACKAGE_MANAGERS:
        text = (files(f"{folder}/package.json") if files else None) or ""
        written = re.search(rf'"{re.escape(name)}"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
        return written is None or not _KNOWN_RUNNER.search(written.group(1))
    held = ("Makefile", "makefile", "justfile", "Justfile", "Taskfile.yml")
    text = next((found for one in held if files and (found := files(f"{folder}/{one}"))), "")
    recipe = re.search(rf"^\s*{re.escape(name)}\b[^\n:]*:(.*(?:\n(?:[ \t].*)?)*)", text, re.MULTILINE)
    if recipe is None:
        return False
    return not re.search(rf"\btests?\b|/check\b|{_KNOWN_RUNNER.pattern}", recipe.group(1))


def _task(rest: list[str], folder: str, home: str) -> Run | None:
    """`make test`, `just check`, `./gradlew test`. ``NAME=value`` beside it chooses among them."""
    if any(re.match(r"-[a-zA-Z]*n", one) and not one.startswith("--") for one in rest):
        return None  # `make -n` prints what it would run
    named = _positionals(rest, _TAKES[ANY])
    for index, one in enumerate(named):
        task = _TASK.match(one)
        if task is None:
            continue
        given = [more.partition("=")[2] for more in named[index + 1 :] if "=" in more]
        if any(re.search(r"\s-k\b|^-k\b|::|\.\w+$|/", more) for more in given) or _chooses(ANY, rest):
            return Run(ANY, "narrow", (folder,))
        part = task["part"] or ""
        if part in ("", *_EVERYTHING):
            return Run(ANY, "whole", (folder,))
        return Run(ANY, "area", (_part_of(folder, part),))
    return None


def _check_script(script: str, rest: list[str], folder: str, home: str, files: Files | None) -> Run | None:
    """The project's own: `./check`, `scripts/run_tests.sh server`."""
    name = posixpath.basename(script)
    stem, ending = posixpath.splitext(name)
    where = within(folder, script, home)
    if _CHECK_SCRIPT.fullmatch(stem) is None or where.startswith(_NOT_THIS_PROJECT):
        return None
    # `test.py` is a scratch file more often than a suite. `run_tests.py` is not.
    if ending not in ("", ".sh", ".bash") and not (
        ending in (".py", ".js", ".ts") and stem.startswith("run")
    ):
        return None
    text = files(where) if files else None
    if text is not None and not _KNOWN_RUNNER.search(text):
        return None
    top = re.sub(r"/(scripts?|bin|tools|dev|ci|hack)$", "", posixpath.dirname(where)) or folder
    if _chooses(ANY, rest) or any(_CODE_FILE.search(one) or not known(one) for one in rest):
        return Run(ANY, "narrow", (top,))
    named = [one for one in _positionals(rest, frozenset()) if one not in _EVERYTHING]
    return _folders(ANY, [within(top, one, home) for one in named], top)


# ── what a run covers, and how it went ────────────────────────────────────────

_WEB = listed("js jsx ts tsx mjs cjs mts cts vue svelte astro css scss sass less html htm")
_SPEAKS = {PYTEST: listed("py pyi pyx"), NODE: _WEB, GO: listed("go"), CARGO: listed("rs")}
_CODE = frozenset().union(*_SPEAKS.values()) | listed(
    "java kt kts scala rb php cs fs swift m mm c cc cpp h hpp ex exs erl clj dart lua sql graphql proto"
)
_NOT_CODE_FOLDERS = _TEST_FOLDERS | listed("e2e docs doc node_modules dist build coverage vendor __mocks__")
_A_TEST = re.compile(r"^(tests?|specs?)[_.-]|[._-](tests?|specs?|stories)\.\w+$|^conftest\.py$")


def would_notice(file: str) -> bool:
    """Whether tests are there to notice a change to this file, given as a path in its project.

    Code, that is. Not a document or a picture, not a test, and not the shell script or the YAML
    that deploys: nothing runs those but the deploy itself, and mending one and running it again
    is a single piece of work.
    """
    parts = file.split("/")
    if parts[-1].rpartition(".")[2].lower() not in _CODE or _A_TEST.search(parts[-1].lower()):
        return False
    return not any(one in _NOT_CODE_FOLDERS or one.startswith(".") for one in parts[:-1])


def speaks(runner: str, file: str) -> bool:
    """Whether a runner's own language is the one this file is in."""
    return file.rpartition(".")[2].lower() in _SPEAKS.get(runner, ())


def covers(area: str, file: str) -> bool:
    """Whether tests run for this folder are the tests of this file.

    The folder's own files, and for a folder of tests the code it is named after: ``tests/billing``
    is the tests of ``app/billing/`` and ``billing.py``. One named for a kind of test (``tests/unit``)
    is the tests of everything beside it.
    """
    if posixpath.commonpath([area, file]) == area:
        return True
    parts = area.split("/")
    at = next((index for index, one in enumerate(parts) if one in _TEST_FOLDERS), None)
    beside = "/".join(parts[: at if at is not None else -1])
    names = [one for one in parts[at + 1 :] if one not in _KINDS] if at is not None else parts[-1:]
    if not beside or posixpath.commonpath([beside, file]) != beside:
        return False
    inside = file[len(beside) :].strip("/").split("/")
    return not names or names[-1] in (*inside[:-1], posixpath.splitext(inside[-1])[0])


#: What each runner prints at the end of a run, when some of it failed and when it passed.
_FAILED = re.compile(
    r"\b[1-9]\d* (failed|errors?|failures?)\b|\b[1-9]\d* check\(s\) failed|^\s*(FAILED|ERROR)\b|^--- FAIL|^FAIL\b"
    r"|FAILED \(|test result: FAILED|\b(failures|errors): [1-9]",
    re.MULTILINE | re.IGNORECASE,
)
_PASSED = re.compile(
    r"\b[1-9]\d* (passed|passing)\b|^ok\s+\S+\s+[\d.(]|\ball (checks|tests)( have)? passed\b|^Ran [1-9]\d* tests?\b",
    re.MULTILINE | re.IGNORECASE,
)
#: pytest's line of dots, which is all it prints when a project asks it to be quiet twice.
_DOTS = re.compile(r"^([.a-zA-Z]+)\s+\[100%\]$", re.MULTILINE)


def outcome(output: str) -> bool | None:
    """Whether what was printed says the tests passed. None when it does not say."""
    dots = _DOTS.findall(output)
    if _FAILED.search(output) or any(re.search(r"[FE]", one) for one in dots):
        return False
    return True if _PASSED.search(output) or dots else None

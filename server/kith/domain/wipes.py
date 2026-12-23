"""What a command would delete with no way back, and the list of it to show first.

2026-12-22: a cloud account's old servers, its database, seven snapshots and three buckets were
deleted in three commands, after a promise to show the list first. The mode was Bypass, so nothing
asked. A rule to show the list would have been the fourth rule about it. So the list is read here,
from the command itself, and `infra/permissions` puts it in front of the person before it runs.

**A wipe is what cannot be got back**: cloud resources, databases and the volumes they live on,
snapshots, a folder outside his own, anything recursive on somebody's server. Build output, caches,
temp folders, one file, a container and a database whose name says it is a test are cleaning, and
say nothing. A question about those is one people learn to click through, and then it is no
protection from the one that mattered.

**It never claims to know more than the text says.** A name worked out as the command runs is shown
as the command that works it out, and `Wipe.unsure` says the list may not be all of it.

Pure: the caller says which folders are his and hands over the text of a script file.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from kith.domain import cloud_deletes
from kith.domain.cloud_deletes import Gone
from kith.domain.shell_reading import Call, Files, follow, known, only_looks, values_of, within
from kith.domain.shell_syntax import listed


@dataclass(frozen=True)
class Wipe:
    #: One line for each kind of thing that will go, in plain words, with every name.
    items: tuple[str, ...]
    #: Whether part of it is only worked out when the command runs.
    unsure: bool = False
    #: The script files some of it was read from, as named in the command.
    scripts: tuple[str, ...] = ()


#: Said with a list that may not be all of it.
UNSURE = "Some of this is only worked out when it runs, so there may be more than is listed."

_WITH_IT = ", with everything in it"
#: What a build, an install or a test run makes again by itself.
_MADE_AGAIN = listed(
    "node_modules dist build out target .next .nuxt .output .turbo .parcel-cache .svelte-kit .vite .cache "
    "__pycache__ .pytest_cache .ruff_cache .mypy_cache .tox .nox .venv venv coverage htmlcov .coverage "
    ".nyc_output .gradle DerivedData Pods .terraform .eggs bower_components tmp temp .tmp"
)
_ON_A_SERVER_TEMPORARY = ("/tmp", "/var/tmp", "/private/tmp", "/dev/shm", "/var/cache")
#: A name with one of these words in it is a test's own database.
_FOR_TESTS = re.compile(
    r"(?:^|[^a-z0-9])(?:tests?(?:db)?|testing|pytest|e2e|tmp|temp|scratch|ci)(?:[^a-z0-9]|$)", re.I
)
#: Something inside one of these is as replaceable as the whole of it.
_INSIDE_A_CACHE = re.compile(
    r"/(\.cache|Caches|DerivedData|node_modules|__pycache__|_npx|_cacache|\.next|\.venv|venv)(/|$)"
)
#: A path written out inside something computed. More than the slash: Python joins paths with one.
_PATH_IN_TEXT = re.compile(r"(?:^|(?<=[\s'\"=:(]))((?:~|\$HOME|\$\{HOME\})?/[^\s'\"`;|&<>()]+)")
_DISK_TOOLS = listed("wipefs dd diskutil tmutil")


def read(
    command: str,
    *,
    folder: str = "",
    home: str = "~",
    files: Files | None = None,
    ours: Callable[[str], bool] = lambda path: False,
) -> Wipe | None:
    """What ``command`` would delete for good, or None for one that wipes nothing.

    ``ours`` says whether a full path is somewhere he may delete from: his workspace, a linked
    project, a temp folder.
    """
    calls, cut = follow(command, folder=folder, home=home, files=files)
    found: list[Gone] = []
    scripts: list[str] = []
    for call in calls:
        gone = _of(call, ours, home)
        found += gone
        if gone and call.script:
            scripts.append(call.script)
    if not found:
        return None
    lines = [_said(one, home) for one in _gathered(found)]
    unsure = cut or any(one.unsure or not all(_plain(name) for name in one.names) for one in found)
    return Wipe(tuple(dict.fromkeys(lines)), unsure, tuple(dict.fromkeys(scripts)))


def _of(call: Call, ours: Callable[[str], bool], home: str) -> list[Gone]:
    if not call.words or only_looks(call.words):
        return []
    found = cloud_deletes.of(call) or cloud_deletes.over_http(call)
    if not found:
        reader = _READERS.get(call.program)
        if reader is not None:
            found = reader(call)
        elif call.program in ("rm", "find", "shred"):
            found = _files(call, ours, home)
        elif call.program in _DISK_TOOLS or call.program.startswith(("mkfs", "newfs")):
            found = _disks(call)
        else:
            found = _frameworks(call) or _statements(call, ours, home)
        if call.host:
            found = [replace(one, after=f" on `{call.host}`{one.after}") for one in found]
    return [replace(one, source=call.source) for one in found]


# ── saying it ─────────────────────────────────────────────────────────────────


def _gathered(found: list[Gone]) -> list[Gone]:
    """The same kind of thing gone the same way as one line, however many commands it took."""
    lines: dict[tuple, Gone] = {}
    for one in found:
        key = (one.verb, one.one, one.after)
        before = lines.get(key)
        if before is None:
            lines[key] = one
            continue
        names = tuple(dict.fromkeys((*before.names, *one.names)))
        # The command shown for names that cannot be known is the one that had them.
        source = one.source if all(known(n) for n in before.names) else before.source
        lines[key] = replace(before, names=names, source=source, unsure=before.unsure or one.unsure)
    return list(lines.values())


def _said(gone: Gone, home: str) -> str:
    names = [_short(one, home) for one in dict.fromkeys(gone.names)]
    sure = [one for one in names if known(one)]
    kind = f"{gone.verb} {gone.one}".strip()
    if not names:
        return f"{kind}{gone.after}"
    several = re.sub(r"\bits automatic", "their automatic", re.sub(r"\bin it\b", "in them", gone.after))
    if not sure:
        return f"{gone.verb} {gone.many}{several}. Which ones is only known when it runs: `{gone.source}`"
    more = f". And others only known when it runs: `{gone.source}`" if len(sure) < len(names) else ""
    if len(sure) == 1:
        return f"{kind} `{sure[0]}`{gone.after}{more}"
    return f"{gone.verb} {len(sure)} {gone.many}: {', '.join(sure)}{several}{more}"


def _short(path: str, home: str) -> str:
    return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path


def _plain(name: str) -> bool:
    return known(name) and not re.search(r"[*?]", name)


# ── files ─────────────────────────────────────────────────────────────────────


def _files(call: Call, ours: Callable[[str], bool], home: str) -> list[Gone]:
    """Deleting a folder, or whatever a pattern matches, somewhere that is not his."""
    if call.contained:
        return []
    if call.program == "find":
        return _found(call, ours, home)
    flags = [one for one in call.words[1:] if one.startswith("-")]
    names = [one for one in call.words[1:] if not one.startswith("-")]
    if call.program == "shred":
        return [Gone("Erase", "disk", "disks", (one,)) for one in names if _is_a_disk(one)]
    recursive = any(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*|--recursive", one) for one in flags)
    kind, after = ("folders", _WITH_IT) if recursive else ("files", "")
    gone = []
    for one in names:
        many = "*" in one or one.startswith("$(")
        if (recursive or many) and not _cleaning(one, call, ours, home):
            place = within(call.folder, one, "~" if call.host else home)
            gone.append(Gone("Delete", "", kind, (place,), after))
    return gone


def _found(call: Call, ours: Callable[[str], bool], home: str) -> list[Gone]:
    """``find … -delete``, and ``find … -exec rm``."""
    words = list(call.words[1:])
    runs = values_of(words, "-exec") + values_of(words, "-execdir") + values_of(words, "-ok")
    if "-delete" not in words and not any(one.rsplit("/", 1)[-1] == "rm" for one in runs):
        return []
    named = [one.strip("*") for flag in ("-name", "-iname", "-path") for one in values_of(words, flag)]
    if named and all(one in _MADE_AGAIN or one in (".pyc", ".DS_Store", "~", ".orig") for one in named):
        return []
    first = next((index for index, one in enumerate(words) if one[:1] in "-(!"), len(words))
    places = [one for one in words[:first] or ["."] if not _cleaning(one, call, ours, home)]
    if not places:
        return []
    shown = ", ".join(_short(within(call.folder, one, "~" if call.host else home), home) for one in places)
    return [Gone("Delete", f"what `find` matches in {shown}: `{call.source}`", "", unsure=True)]


def _cleaning(name: str, call: Call, ours: Callable[[str], bool], home: str) -> bool:
    """Whether deleting this is tidying: made again by a build, temporary, or his to delete."""
    last = name.rstrip("/*").rsplit("/", 1)[-1]
    if last in _MADE_AGAIN or last.endswith((".egg-info", ".pyc")) or _INSIDE_A_CACHE.search(name):
        return True
    place = within(call.folder, name, "~" if call.host else home)
    if call.host:
        # Somebody's server, where nothing is known to be his: only its temp folder is.
        return any(place == one or place.startswith(one + "/") for one in _ON_A_SERVER_TEMPORARY)
    if place.startswith("/") and known(place.split("*")[0]):
        return ours(place.split("*")[0].rstrip("/") or "/")
    # Worked out as it runs. What the text does say is where it looks, or the start of the path.
    literal = [one.replace("${HOME}", home).replace("$HOME", home) for one in _PATH_IN_TEXT.findall(place)]
    literal = [home + one[1:] if one.startswith("~") else one for one in literal] or (
        [place.split("$")[0].rstrip("/")] if place.startswith("/") else []
    )
    return all(ours(one.split("*")[0].rstrip("/") or "/") or _program(one) for one in literal)


def _program(path: str) -> bool:
    return path.startswith(("/usr/bin", "/bin", "/dev", "/opt/homebrew/bin", "/usr/local/bin"))


# ── databases ─────────────────────────────────────────────────────────────────

_SQL_CLIENTS = listed(
    "sql psql mysql mariadb sqlite3 duckdb sqlcmd cockroach clickhouse-client cqlsh pgcli mycli usql snowsql bq "
    "prisma wrangler turso heroku"
)
_NAMED = r"""([\w"`\[$][\w."`\]$-]*(?:\s*,\s*[\w"`\[$][\w."`\]$-]*)*)"""
_DROPS = re.compile(rf"\bDROP\s+(DATABASE|SCHEMA|TABLE)\s+(?:IF\s+EXISTS\s+)?{_NAMED}", re.I)
_EMPTIES = re.compile(rf"\bTRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?{_NAMED}", re.I)
_EVERY_ROW = re.compile(r"""\bDELETE\s+FROM\s+(?:ONLY\s+)?([\w"`\[$][\w."`\]$-]*)\s*(?:;|$)""", re.I)
_MADE_FOR_NOW = re.compile(
    r"""\bCREATE\s+TEMP(?:ORARY)?\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w."`]+)""", re.I
)
_DB_VALUES = listed(
    "-h --host -p --port -P -U --username -u --user -d --dbname -D --database -c --command -e --execute -f --file "
    "-v --set --variable -F -R -o --output -L -T --maintenance-db -a -n"
)


def _operands(words: Iterable[str], takes: frozenset[str]) -> list[str]:
    """The words that are neither an option nor the one value an option takes."""
    out, skip = [], False
    for one in words:
        if skip:
            skip = False
        elif one.startswith("-") and len(one) > 1:
            skip = one in takes
        else:
            out.append(one)
    return out


def _is_for_tests(name: str) -> bool:
    return bool(_FOR_TESTS.search(name.split("?")[0].rsplit("/", 1)[-1]))


def _database_of(call: Call) -> str:
    """The database a client was pointed at, as far as the command says."""
    words = call.words[1:]
    for flag in ("-d", "--dbname", "-D", "--database"):
        if held := values_of(words, flag):
            return held[0]
    first = next(iter(_operands(words, _DB_VALUES)), "")
    return "" if " " in first else first or call.env.get("PGDATABASE", "")


def _statements(call: Call, ours: Callable[[str], bool], home: str) -> list[Gone]:
    """``DROP`` and ``TRUNCATE``, handed to something that runs SQL."""
    if call.program.upper() in ("DROP", "TRUNCATE", "DELETE") and call.words[1:2] != ("-s",):
        text = " ".join(call.words)  # typed at a database's own prompt
    elif call.program in _SQL_CLIENTS:
        given = [re.sub(r"^--[\w-]+=", "", one) for one in call.words[1:]]
        text = "\n".join([*(one for one in given if not one.startswith("--")), call.fed or ""])
    else:
        return []
    # Comments, and then what is between quotes: a statement somebody is searching for is not one.
    text = re.sub(r"--[^\n]*|/\*.*?\*/", " ", text, flags=re.DOTALL)
    text = re.sub(r"'[^']*'", "''", text)
    if re.search(r"\bROLLBACK\b", text, re.I) and not re.search(r"\bCOMMIT\b", text, re.I):
        return []
    database = _database_of(call)
    if _is_for_tests(database):
        return []
    if call.program in ("sqlite3", "duckdb") and not call.host:
        # One file, like any other. Deleting it whole asks nothing in his own folders either.
        if database in ("", ":memory:") or _cleaning(database, call, ours, home):
            return []
    made = {_name(one) for one in _MADE_FOR_NOW.findall(text)}
    gone = []
    for found in _DROPS.finditer(text):
        kind = found.group(1).lower()
        after = ", with every table in it" if kind != "table" else ""
        gone += _named_in(found.group(2), "Delete", kind, made, after)
    # `DELETE FROM x` in a program is how a seed script starts over. Typed at a database it is
    # `TRUNCATE` by another name.
    for pattern in (_EMPTIES,) if call.program == "sql" else (_EMPTIES, _EVERY_ROW):
        for found in pattern.finditer(text):
            gone += _named_in(found.group(1), "Empty", "table", made)
    return gone


def _name(written: str) -> str:
    return written.strip().strip('"`[]').replace('"', "")


def _named_in(written: str, verb: str, kind: str, made: set[str], after: str = "") -> list[Gone]:
    names = [_name(one) for one in written.split(",")]
    kept = [one for one in names if one and one not in made and not _is_for_tests(one)]
    return [Gone(verb, kind, kind + "s", tuple(kept), after)] if kept else []


def _dropdb(call: Call) -> list[Gone]:
    names = [one for one in _operands(call.words[1:], _DB_VALUES) if not _is_for_tests(one)]
    return (
        [Gone("Delete", "database", "databases", tuple(names[:1]), ", with every table in it")]
        if names
        else []
    )


def _mysqladmin(call: Call) -> list[Gone]:
    words = _operands(call.words[1:], _DB_VALUES)
    names = [one for one in words[1:] if not _is_for_tests(one)] if words[:1] == ["drop"] else []
    return (
        [Gone("Delete", "database", "databases", tuple(names), ", with every table in it")] if names else []
    )


def _mongo(call: Call) -> list[Gone]:
    text = "\n".join([*call.words[1:], call.fed or ""])
    database = _database_of(call)
    if _is_for_tests(database) or not re.search(
        r"\bdropDatabase\(|\.drop\(|\.deleteMany\(\s*\{\s*\}\s*\)", text
    ):
        return []
    named = (database.split("?")[0].rsplit("/", 1)[-1],) if database else ()
    if "dropDatabase" in text:
        return [Gone("Delete", "database", "databases", named or ("$database",), ", with everything in it")]
    names = tuple(re.findall(r"\bdb\.(\w+)\.(?:drop|deleteMany)\(", text)) or ("$collection",)
    return [Gone("Delete", "collection", "collections", names)]


def _redis(call: Call) -> list[Gone]:
    """Emptying a cache on this machine is cleaning; on another one it may be the only copy."""
    if not any(one.lower() in ("flushall", "flushdb") for one in call.words[1:]):
        return []
    where = [one for flag in ("-h", "-u") for one in values_of(call.words, flag)]
    if not call.host and (not where or re.search(r"localhost|127\.0\.0\.1", where[0])):
        return []
    return [Gone("Empty", "Redis database", "Redis databases", tuple(where[:1]) or ())]


#: Commands that throw the project's own database away and make it again empty.
_RESETS = (
    (re.compile(r"\bprisma migrate reset\b|\bprisma db push\b.*--force-reset"), "Prisma"),
    (re.compile(r"\b(?:rails|rake) db:(?:drop|reset|purge|migrate:reset)\b"), "Rails"),
    (re.compile(r"\bmanage\.py (?:flush|reset_db|sqlflush)\b"), "Django"),
    (re.compile(r"\bartisan (?:migrate:fresh|migrate:reset|db:wipe)\b"), "Laravel"),
)


def _frameworks(call: Call) -> list[Gone]:
    if call.program not in ("prisma", "rails", "rake", "php") and not call.program.startswith("python"):
        return []
    text = " ".join((call.program, *call.words[1:]))
    if any(
        _is_for_tests(call.env.get(one, "")) for one in ("RAILS_ENV", "APP_ENV", "DATABASE_URL", "NODE_ENV")
    ):
        return []
    for pattern, tool in _RESETS:
        if pattern.search(text):
            return [
                Gone(
                    "Empty", f"the database this {tool} project is set to use", "", after=", every row of it"
                )
            ]
    return []


# ── containers, clusters, repositories, disks ─────────────────────────────────

_DOCKER_VALUES = listed(
    "--context -c -H --host -l --log-level --file -p --project-name --profile --env-file --filter -t --timeout "
    "--project-directory --ansi"
)


def _docker(call: Call) -> list[Gone]:
    words = list(call.words[1:])
    # `-f` names a file for compose and means "force" for everything else.
    composing = call.program == "docker-compose" or "compose" in words
    plain = _operands(words, _DOCKER_VALUES | {"-f"} if composing else _DOCKER_VALUES)
    if call.program == "docker-compose":
        plain = ["compose", *plain]
    if plain[:1] == ["compose"]:
        project = " ".join([*values_of(words, "-f"), *values_of(words, "--file"), *values_of(words, "-p"),
                            *values_of(words, "--project-name")])  # fmt: skip
        ends = plain[1:2] == ["down"] and ({"-v", "--volumes"} & set(words))
        if not ends or _FOR_TESTS.search(project):
            return []
        return [Gone("Delete", "this project's Docker volumes, with the data in them", "")]
    if plain[:2] in (["volume", "rm"], ["volume", "remove"]):
        names = [one for one in plain[2:] if not _is_for_tests(one)]
        after = ", with the data in it"
        return [Gone("Delete", "Docker volume", "Docker volumes", tuple(names), after)] if names else []
    if plain[:2] == ["volume", "prune"] or (plain[:2] == ["system", "prune"] and "--volumes" in words):
        return [
            Gone(
                "Delete", "every Docker volume no container is using, with the data in them", "", unsure=True
            )
        ]
    return []


_KUBE_VALUES = listed(
    "-n --namespace --context --kubeconfig --cluster --user -f --filename -l --selector -o --output --timeout "
    "--grace-period --field-selector -s --server"
)
_KUBE_KEEPS = {
    "namespace": ("namespace", "namespaces"),
    "ns": ("namespace", "namespaces"),
    "project": ("namespace", "namespaces"),
    "persistentvolumeclaim": ("disk", "disks"),
    "pvc": ("disk", "disks"),
    "persistentvolume": ("disk", "disks"),
    "pv": ("disk", "disks"),
    "customresourcedefinition": ("custom resource type", "custom resource types"),
    "crd": ("custom resource type", "custom resource types"),
}


def _kubectl(call: Call) -> list[Gone]:
    """Namespaces and the disks data is on. A pod or a deployment comes back by itself."""
    words = list(call.words[1:])
    plain = _operands(words, _KUBE_VALUES)
    if plain[:1] != ["delete"] or re.match(
        r"kind-|minikube|docker-desktop", "".join(values_of(words, "--context"))
    ):
        return []
    gone = []
    pairs = [tuple(one.split("/", 1)) for one in plain[1:] if "/" in one]
    if not pairs and len(plain) > 1:
        named = plain[2:] or ["$names"]
        pairs = [(kind, name) for kind in plain[1].split(",") for name in named]
    for kind, name in pairs:
        single = kind.lower().split(".")[0]
        said = _KUBE_KEEPS.get(single) or _KUBE_KEEPS.get(single.rstrip("s"))
        if said is not None:
            gone.append(Gone("Delete", *said, (name,), _WITH_IT))
    for kind, name in re.findall(
        r"^kind:\s*(\w+)\s*$(?:(?!^---).)*?^\s+name:\s*(\S+)", call.fed or "", re.MULTILINE | re.DOTALL
    ):
        if said := _KUBE_KEEPS.get(kind.lower()):
            gone.append(Gone("Delete", *said, (name,), _WITH_IT))
    return gone


def _gh(call: Call) -> list[Gone]:
    plain = _operands(call.words[1:], frozenset())
    if plain[:2] != ["repo", "delete"]:
        return []
    if not plain[2:]:
        return [Gone("Delete", "this folder's repository on GitHub", "", after=_WITH_IT)]
    return [Gone("Delete", "repository", "repositories", tuple(plain[2:3]), _WITH_IT)]


def _is_a_disk(path: str) -> bool:
    return bool(re.match(r"/dev/(r?disk|sd|hd|nvme|vd|xvd|mmcblk|mapper/)", path))


def _disks(call: Call) -> list[Gone]:
    words = call.words[1:]
    if call.program == "dd":
        names = [one[3:] for one in words if one.startswith("of=")]
        return [Gone("Overwrite", "disk", "disks", (one,)) for one in names if _is_a_disk(one)]
    if call.program == "tmutil":
        if not words or not words[0].lower().startswith("delete"):
            return []
        return [
            Gone("Delete", "Time Machine backup", "Time Machine backups", tuple(words[1:]) or ("$names",))
        ]
    if call.program == "diskutil":
        acts = "eraseDisk eraseVolume partitionDisk zeroDisk secureErase randomDisk deleteVolume deleteContainer eraseAPFS"
        lowered = {one.lower() for one in acts.split()}
        if not any(one.lower() in lowered for one in words[:2]):
            return []
        return [Gone("Erase", "disk", "disks", tuple(words[-1:]))]
    names = tuple(one for one in words if one.startswith("/dev/"))
    return [Gone("Erase", "disk", "disks", names)] if names else []


_READERS: dict[str, Callable[[Call], list[Gone]]] = {
    "dropdb": _dropdb,
    "mysqladmin": _mysqladmin,
    "mongosh": _mongo,
    "mongo": _mongo,
    "redis-cli": _redis,
    "docker": _docker,
    "docker-compose": _docker,
    "podman": _docker,
    "kubectl": _kubectl,
    "oc": _kubectl,
    "gh": _gh,
}

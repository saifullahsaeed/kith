"""Whether a command puts something live: a deploy, a release, a restart on a server.

Read from the text of the command (`shell_reading`). It decides nothing by itself: `services/tested`
asks about the tests when one of these is about to run, once, and then lets it.

So the two mistakes do not cost the same. One that is missed goes out unasked. One seen where there
is none stops ordinary work, and a check that does that is argued with and then ignored. A name has
to say it (``deploy.sh``, ``make release``), or the command has to be one of those that put things
in place; and looking at a deploy, building one or rehearsing one is not deploying.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass

from kith.domain.shell_reading import (
    Call,
    Files,
    known,
    only_looks,
    script_of,
    values_of,
    waits_for_a_go_ahead,
    within,
)
from kith.domain.shell_syntax import listed


@dataclass(frozen=True)
class Deploy:
    """One thing a command puts live."""

    #: As it was written.
    said: str
    #: The folder it is run for, which says whose changes go out.
    folder: str
    #: Its place among the programs the command starts, and the script it is or was read from.
    at: int = 0
    script: str = ""


#: What a script, a target or a subcommand is called when it puts something live.
_SAYS_SO = listed("deploy deploys deployment redeploy release publish ship rollout golive")
#: What else is in the name of one that only has to do with it: `release-notes`, `check-deploy`.
_ONLY_ABOUT_IT = listed(
    "status state log logs list ls show get info describe help history diff plan preview check checks validate "
    "verify lint test tests notes note changelog docs doc config configs conf template templates build builder "
    "watch monitor dry dryrun dry-run rollback undeploy destroy delete remove teardown stop version versions tag "
    "tags events inspect whoami auth login logout init setup url urls open env vars secrets report summary key "
    "keys branch prepare pre size date candidate utils helpers lib common assemble bundle compile package"
)
#: Programs that only read, edit or name a thing, whatever the thing is called.
_SHELLS = listed("bash sh zsh dash ksh source .")
_CODE = re.compile(r"(python[\d.]*|node|bun|deno|tsx|ts-node|ruby|php|perl)$")
_SCRIPT_FILE = re.compile(r"\.(sh|bash|zsh|py|rb|js|mjs|cjs|ts|pl|php)$")
_TASKS = listed(
    "make gmake just task rake fab invoke inv mage cap nox doit nx turbo gradlew mvnw composer mix"
)
_PACKAGE_MANAGERS = listed("npm pnpm yarn bun")
#: Options of the task runners that take the word after them.
_TASK_TAKES = listed("-C -f -j --file --directory --justfile --prefix --cwd --filter -c")

#: Command line tools whose own `deploy` (or `publish`, `release`) puts something live.
_DEPLOYERS = listed(
    "fly flyctl vercel netlify firebase wrangler sam cdk serverless sls sst eb kamal copilot chalice zappa modal "
    "amplify gcloud supabase skaffold render doctl railway nixpacks convex pm2 clasp surge now dokku nomad waypoint "
    "az twa gh-pages partykit encore shuttle spin fastly akamai fastlane"
)
#: And those that say it another way: the program, then the words that must follow in this order.
_IN_PLACE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("terraform", ("apply",)),
    ("tofu", ("apply",)),
    ("terragrunt", ("apply",)),
    ("terragrunt", ("run-all", "apply")),
    ("pulumi", ("up",)),
    ("railway", ("up",)),
    ("vercel", ("promote",)),
    ("skaffold", ("run",)),
    ("helm", ("upgrade",)),
    ("helm", ("install",)),
    ("helmfile", ("apply",)),
    ("helmfile", ("sync",)),
    ("argocd", ("app", "sync")),
    ("kubectl", ("apply",)),
    ("kubectl", ("replace",)),
    ("kubectl", ("rollout", "restart")),
    ("kubectl", ("set", "image")),
    ("oc", ("apply",)),
    ("oc", ("rollout", "latest")),
    ("docker", ("push",)),
    ("podman", ("push",)),
    ("docker", ("image", "push")),
    ("docker", ("compose", "push")),
    ("docker", ("stack", "deploy")),
    ("docker", ("service", "update")),
    ("aws", ("ecs", "update-service")),
    ("aws", ("lambda", "update-function-code")),
    ("aws", ("lambda", "publish-version")),
    ("aws", ("deploy", "create-deployment")),
    ("aws", ("cloudformation", "deploy")),
    ("aws", ("cloudformation", "update-stack")),
    ("aws", ("cloudformation", "create-stack")),
    ("aws", ("cloudformation", "execute-change-set")),
    ("aws", ("elasticbeanstalk", "update-environment")),
    ("aws", ("apprunner", "start-deployment")),
    ("aws", ("amplify", "start-deployment")),
    ("aws", ("amplify", "start-job")),
    ("aws", ("autoscaling", "start-instance-refresh")),
    ("gcloud", ("run", "services", "replace")),
    ("az", ("webapp", "up")),
    ("az", ("containerapp", "up")),
    ("az", ("containerapp", "update")),
    ("doctl", ("apps", "create-deployment")),
    ("heroku", ("container:release",)),
    ("heroku", ("pipelines:promote",)),
    ("eas", ("submit",)),
    ("eas", ("update",)),
    ("twine", ("upload",)),
    ("npm", ("publish",)),
    ("pnpm", ("publish",)),
    ("yarn", ("publish",)),
    ("yarn", ("npm", "publish")),
    ("bun", ("publish",)),
    ("uv", ("publish",)),
    ("poetry", ("publish",)),
    ("cargo", ("publish",)),
    ("gem", ("push",)),
    ("vsce", ("publish",)),
    ("gh", ("release", "create")),
)
_TOOLS = _DEPLOYERS | _TASKS | _PACKAGE_MANAGERS | {name for name, _ in _IN_PLACE}
#: What each takes a value for, among the options that come before the words that say what it does.
_TAKES = listed(
    "-n --namespace --context --cluster --kubeconfig -a --app --region --profile --project -p --stack-name -t "
    "--token -c --config --host -H -f --file --file-name --account --scope -S -s --stack --cwd -C --env -e"
)

#: On a server: what starts a service again, or puts a new version of something in its place.
_RESTARTS = re.compile(
    r"systemctl (--\S+ )*(restart|reload|try-restart|reload-or-restart|start|enable --now)\b"
    r"|service \S+ (restart|reload|start)\b"
    r"|supervisorctl (-\S+ \S+ )*(restart|reload|update|start)\b"
    r"|pm2 (restart|reload|start|startOrReload|startOrRestart)\b"
    r"|(docker-compose|docker compose|podman compose)( -\S+( \S+)?)* (up|restart)\b"
    r"|docker restart\b|docker run (\S+ )*(-d|--detach|-\w*d\w*) |docker service update\b"
    r"|nginx -s reload|launchctl kickstart|/etc/init\.d/\S+ (restart|reload|start)\b"
)
_INSTALLS = re.compile(
    r"(pip3?|uv pip) install\b|(npm|pnpm|yarn) (ci|install)\b|dpkg -i\b|rpm -[iU]|bundle install\b"
    r"|composer install\b"
)
#: A script on a server, by its name. The one that is sent there to install the new version.
_INSTALLER = re.compile(r"(install|update|upgrade|restart|start)(\.sh|\.py)?$")
#: A cluster or a registry that is this machine.
_THIS_MACHINE = re.compile(
    r"localhost|127\.0\.0\.1|minikube|^kind-|docker-desktop|rancher-desktop|k3d-|colima"
)
#: What a build leaves, so sending it to a bucket is putting a site up and not keeping a copy.
_BUILT = listed("dist build out public _site site www .output .next export")


def read(calls: list[Call], *, home: str = "~", files: Files | None = None) -> list[Deploy]:
    """Everything these programs put live, in order."""
    found: list[Deploy] = []
    quiet: set[str] = set()
    for at, call in enumerate(calls):
        if not call.words or call.contained or call.script in quiet:
            continue
        name, rest = _started(call)
        if name and (_only_looking(rest) or _rehearses(call, name, rest, home, files)):
            quiet.add(name)  # `infra.py status` does not run the `terraform apply` further down in it
            continue
        if only_looks(call.words[1:]):
            continue
        where = _puts_live(call, name, rest, home)
        if where is not None:
            found.append(Deploy(call.source, where, at, name or call.script))
    return found


def _started(call: Call) -> tuple[str, list[str]]:
    """The script file this call runs and what it was given, or "" when it runs none."""
    words = list(call.words)
    program = call.program
    if program in _SHELLS or _CODE.match(program):
        return script_of(words)
    if program in _TOOLS:
        return "", []  # `/usr/local/bin/terraform` is terraform, wherever it is kept
    if "/" in words[0] or _SCRIPT_FILE.search(words[0]):
        return words[0], words[1:]
    return "", []


def _only_looking(rest: list[str]) -> bool:
    """`./deploy.sh status`, `infra.py logs api`: what it was asked for first is a look."""
    first = next((one for one in rest if not one.startswith("-")), "")
    looks = _ONLY_ABOUT_IT - listed("test tests pre env build config")
    return only_looks(rest) or first.lower() in looks


def _rehearses(call: Call, name: str, rest: list[str], home: str, files: Files | None) -> bool:
    """A script that says what it would do, and does it only when told to go ahead."""
    text = files(within(call.folder, name, home)) if files and not call.host and known(name) else None
    return bool(text) and waits_for_a_go_ahead(text or "", rest)


def _puts_live(call: Call, script: str, rest: list[str], home: str) -> str | None:
    """The folder of what goes out, or None when nothing does."""
    folder, program = call.folder, call.program
    if call.host:
        line = " ".join(["/etc/init.d/x" if "/init.d/" in call.words[0] else program, *call.words[1:]])
        installs = "/" in script and _INSTALLER.match(program)
        if installs or _RESTARTS.match(line) or _INSTALLS.match(line) or _says_so(program):
            return ""  # its folder is one on the server
        return None
    if script:
        named = _says_so(posixpath.basename(script))
        plain = [one for one in rest if not one.startswith("-")]
        if named or (plain and _tells_it_to(plain[0])):
            return posixpath.dirname(within(folder, script, home)) or folder
        return None
    words = _plain(call.words[1:], _TASK_TAKES)
    if program in _TASKS:
        if any(re.match(r"-[a-zA-Z]*n[a-zA-Z]*$", one) for one in call.words[1:]):
            return None
        moved = [*values_of(call.words, "-C"), *values_of(call.words, "--directory")]
        return within(folder, moved[0], home) if moved and _any(words) else folder if _any(words) else None
    if program in _PACKAGE_MANAGERS:
        named = words[1:2] if words[:1] in (["run"], ["run-script"]) else words[:1]
        moved = [
            *values_of(call.words, "--prefix"),
            *values_of(call.words, "-C"),
            *values_of(call.words, "--cwd"),
        ]
        return (within(folder, moved[0], home) if moved else folder) if _any(named) else None
    return _by_tool(call, home) if program not in _SHELLS else None


def _by_tool(call: Call, home: str) -> str | None:
    program, folder = call.program, call.folder
    words = _plain(call.words[1:], _TAKES)
    if any(_THIS_MACHINE.search(one) for one in (*words, *values_of(call.words, "--context"))):
        return None
    given = [one.partition("=")[2] for one in call.words[1:] if one.startswith("-chdir=")]
    where = within(folder, given[0], home) if given else folder
    if program == "vercel":
        production = "--prod" in call.words or "production" in values_of(call.words, "--target")
        return where if production or words[:1] == ["promote"] else None
    if program == "netlify":
        return (
            where
            if words[:1] == ["deploy"] and {"--prod", "-p", "--prod-if-unlocked"} & {*call.words}
            else None
        )
    if program in _DEPLOYERS and any(one in ("deploy", "publish", "release") for one in words[:3]):
        return where
    if any(program == name and words[: len(after)] == list(after) for name, after in _IN_PLACE):
        return where
    if program == "kubectl" and words == ["create"]:  # `create -f k8s/`, and not `create secret`
        return where
    if program in ("deploy", "release", "ship") or (program == "ansible-playbook" and _plays(call)):
        return where
    if program == "docker" and "build" in words[:2] and "--push" in call.words:
        return where
    if (
        program == "git"
        and words[:1] == ["push"]
        and words[1:2]
        and words[1] in ("heroku", "dokku", "production")
    ):
        return where
    if program == "gh" and words[:2] == ["workflow", "run"] and any(_says_so(one) for one in words[2:3]):
        return where
    if program == "aws" and words[:1] == ["s3"] and _sends_a_site(words[1:]):
        return where
    return where if program == "rsync" and _sends_to_a_server(call.words) else None


def _plain(words: Iterable[str], takes: frozenset[str]) -> list[str]:
    """The words that are neither an option nor what an option was given."""
    out: list[str] = []
    skip = False
    for one in words:
        if skip:
            skip = False
        elif one.startswith("-") and len(one) > 1:
            skip = one in takes
        else:
            out.append(one)
    return out


def _says_so(name: str) -> bool:
    """Whether a name is one for putting something live, and not for something about it."""
    parts = [
        one.lower() for one in re.split(r"[^A-Za-z]+|(?<=[a-z])(?=[A-Z])", _SCRIPT_FILE.sub("", name)) if one
    ]
    return bool(_SAYS_SO.intersection(parts)) and not _ONLY_ABOUT_IT.intersection(parts)


def _tells_it_to(word: str) -> bool:
    """Whether the first thing a script is given tells it to: `deploy`, `deploy-prod`.

    Not a file it is to read (`page-deploy.html`), and not a name with the word somewhere in it,
    which is how a bucket kept for deploys is called.
    """
    first = re.match(r"[A-Za-z]+", word)
    return first is not None and first.group().lower() in _SAYS_SO and _any([word])


def _any(words: Iterable[str]) -> bool:
    """Whether one of these targets is called so. A file to be made is not a target of that kind."""
    return any(_says_so(one) for one in words if not re.search(r"[/=]|\.\w+$", one))


def _plays(call: Call) -> bool:
    return not {"--check", "-C", "--syntax-check", "--list-hosts", "--list-tasks", "--list-tags"} & {
        *call.words
    }


def _sends_a_site(words: list[str]) -> bool:
    if words[:1] not in (["sync"], ["cp"]) or len(words) < 3 or not words[2].startswith("s3://"):
        return False
    return posixpath.basename(words[1].rstrip("/.")) in _BUILT


def _sends_to_a_server(words: tuple[str, ...]) -> bool:
    """`rsync … dist/ host:/srv/app/`: the last word is a folder on another machine."""
    if any(re.match(r"-[a-zA-Z]*n[a-zA-Z]*$", one) for one in words[1:]):
        return False
    there = re.match(r"(?:rsync://)?[\w.@-]+:(.*)$", words[-1])
    return there is not None and not re.search(r"^/(var/)?tmp|backup", there.group(1))

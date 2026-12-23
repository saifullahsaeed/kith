"""Deleting things in somebody's cloud account, read from the command line that does it.

One reader per vendor's way of spelling it, all answering with the same :class:`Gone`, so
``aws ec2 terminate-instances``, ``doctl compute droplet delete`` and the boto3 call that means the
same say it the same way: "Terminate 2 servers: …". The nouns are the ones a person would use. An
RDS "DB instance" is a database, an EC2 instance is a server, and nobody should have to know the
vendor's word for a thing to see that it is about to go.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from kith.domain.shell_reading import Call, known, options, values_of
from kith.domain.shell_syntax import listed


@dataclass(frozen=True)
class Gone:
    """One kind of thing a command removes for good."""

    verb: str
    one: str
    many: str
    #: Which ones. Empty when ``one`` already says all there is to say.
    names: tuple[str, ...] = ()
    #: What goes with it, or how, as the end of the sentence.
    after: str = ""
    #: Whether some of what goes is only worked out when the command runs.
    unsure: bool = False
    #: The command, for when the names in it cannot be known.
    source: str = ""


_WITH_IT = ", with everything in it"

#: What the vendors call things, and what they are. The last word of the vendor's phrase decides
#: when the whole of it is not here.
_THINGS: dict[str, tuple[str, str]] = {
    "instance": ("server", "servers"),
    "droplet": ("server", "servers"),
    "vm": ("server", "servers"),
    "linode": ("server", "servers"),
    "server": ("server", "servers"),
    "machine": ("server", "servers"),
    "db instance": ("database", "databases"),
    "sql instance": ("database", "databases"),
    "relational database": ("database", "databases"),
    "database": ("database", "databases"),
    "db": ("database", "databases"),
    "d1": ("database", "databases"),
    "postgre": ("database", "databases"),
    "db cluster": ("database cluster", "database clusters"),
    "db snapshot": ("database snapshot", "database snapshots"),
    "db cluster snapshot": ("database snapshot", "database snapshots"),
    "relational database snapshot": ("database snapshot", "database snapshots"),
    "db instance automated backup": ("automatic backup", "automatic backups"),
    "instance snapshot": ("server snapshot", "server snapshots"),
    "snapshot": ("disk snapshot", "disk snapshots"),
    "disk snapshot": ("disk snapshot", "disk snapshots"),
    "volume": ("disk", "disks"),
    "disk": ("disk", "disks"),
    "address": ("fixed IP address", "fixed IP addresses"),
    "key deletion": ("encryption key", "encryption keys"),
    "log group": ("log group", "log groups"),
    "group": ("resource group", "resource groups"),
    "repository": ("repository", "repositories"),
}

#: Deregistering is in here for an image only: a load balancer's targets and a service's old
#: definitions are deregistered by every release.
_AWS = re.compile(
    r"(?:batch-)?(delete|terminate|purge|deregister(?=-image$)|release(?=-address$)|schedule(?=-key-))-([\w-]+)$"
)
#: AWS deletions of one small thing that is made and removed all day: a message off a queue, a
#: label, a single row.
_AWS_ROUTINE = listed(
    "delete-message delete-message-batch delete-tags delete-object-tagging delete-bucket-tagging "
    "delete-item delete-tag delete-public-access-block"
)
_AWS_COMMON = listed("--region --profile --output --query --endpoint-url --color --cli-input-json")
_NAMES_A_THING = re.compile(
    r"-(ids?|identifiers?|names?|arns?|url|keys?|bucket)$|^--(bucket|key|name|cluster)$"
)
_DATABASES = frozenset({"db instance", "db cluster", "relational database"})


def _thing(phrase: str) -> tuple[str, str]:
    """A person's word for what a vendor calls it, one of them and several."""
    words = " ".join(phrase.replace("-", " ").split())
    single = (
        words[:-3] + "y" if words.endswith("ies") else words[:-1] if re.search(r"[^s]s$", words) else words
    )
    if single in _THINGS:
        return _THINGS[single]
    last = single.split(" ")[-1]
    if last in _THINGS and last != "group":  # a security group is not a resource group
        return _THINGS[last]
    return single or "it", (
        single[:-1] + "ies" if single.endswith("y") else single + "s"
    ) if single else "them"


def of(call: Call) -> list[Gone]:
    """What this command deletes in a cloud account. Empty for any other command."""
    reader = _READERS.get(call.program)
    if reader is None or not call.words[1:]:
        return []
    return [replace(one, source=call.source) for one in reader(list(call.words[1:]))]


def _aws(words: list[str]) -> list[Gone]:
    plain, given = options(words)
    # An option that goes before the service (`aws --profile old ec2 …`) takes one value, and
    # `options` gives it everything up to the next one.
    for flag in _AWS_COMMON & set(given):
        plain, given[flag] = [*given[flag][1:], *plain], given[flag][:1]
    if len(plain) < 2:
        return []
    service, act = plain[0], plain[1]
    if service == "s3":
        return _s3(act, plain[2:], given)
    found = _AWS.match(act)
    if found is None or act in _AWS_ROUTINE:
        return []
    verb, thing = found.group(1), found.group(2)
    if act in ("delete-object", "delete-objects"):
        bucket = "".join(given.get("--bucket", [])[:1]) or "$bucket"
        after = f" from bucket `{bucket}`"
        if act == "delete-objects":
            return [Gone("Delete", f"the files it lists{after}", "", unsure=True)]
        return [Gone("Delete", "file", "files", tuple(given.get("--key", ["$key"])), after)]
    phrase = " ".join(thing.replace("-", " ").split())
    single = phrase[:-1] if phrase.endswith("s") and not phrase.endswith("ss") else phrase
    one, many = _thing(single)
    names = _aws_names(thing, given)
    after = ""
    if single in _DATABASES:
        last = next((v for f, v in given.items() if f.startswith("--final") and v), [])
        after = f", after a last snapshot `{last[0]}`" if last else ""
        after = ", without a last snapshot" if "--skip-final-snapshot" in given else after
        if "--no-delete-automated-backups" not in given:
            after += ", and its automatic backups"
    said = {"terminate": "Terminate", "purge": "Empty", "release": "Give up"}.get(verb, "Delete")
    return [Gone(said, one, many, tuple(names or ["$names"]), after)]


def _aws_names(thing: str, given: dict[str, list[str]]) -> list[str]:
    """The values of the option that says which ones: the one named after the thing, or else the
    first that ends the way those do."""
    single = thing.rstrip("s")
    ours = [one for one in given if one not in _AWS_COMMON and given[one]]
    named = [one for one in ours if one.startswith(f"--{single}")]
    named = named or [one for one in ours if _NAMES_A_THING.search(one)] or ours
    return given[named[0]] if named else []


def _s3(act: str, plain: list[str], given: dict[str, list[str]]) -> list[Gone]:
    places = [
        one for one in [*plain, *(v for f in given for v in given[f])] if one.startswith(("s3://", "$"))
    ]
    if act == "rb":
        return [_bucket("Delete", one, _WITH_IT if "--force" in given else "") for one in places]
    if act == "rm" and "--recursive" in given:
        chosen = "--exclude" in given or "--include" in given
        return [_emptied(one, chosen) for one in places]
    return []


def _bucket(verb: str, place: str, after: str = "") -> Gone:
    return Gone(verb, "bucket", "buckets", (re.sub(r"^\w+://", "", place).rstrip("/"),), after)


def _emptied(place: str, chosen: bool = False) -> Gone:
    """A folder of a bucket, or the whole of one, with what is in it gone."""
    if chosen:
        return Gone("Delete", f"the files its filters pick in `{place}`", "", unsure=True)
    if re.fullmatch(r"\w+://[^/]+/?\**", place):
        return _bucket("Empty", place.rstrip("*"))
    return Gone("Delete", "bucket folder", "bucket folders", (place.rstrip("/"),), _WITH_IT)


def _storage(words: list[str]) -> list[Gone]:
    """`gsutil`, `s3cmd`, `mc`, `rclone`: the bucket tools that are not `aws`."""
    # Not through `options`: `gsutil -m rm` would read the verb as the value of `-m`.
    act = next((one for one in words if one in ("rm", "rb", "del", "purge", "delete")), "")
    where = [one for one in words[words.index(act) + 1 :] if not one.startswith("-")] if act else []
    if act == "rb":
        return [_bucket("Delete", one, _WITH_IT if "--force" in words else "") for one in where]
    if act in ("purge", "delete") or (act in ("rm", "del") and {"-r", "-R", "--recursive"} & set(words)):
        return [_emptied(one) for one in where]
    return []


def _gcloud(words: list[str]) -> list[Gone]:
    plain, given = options(words)
    if plain[:1] == ["storage"] and "rm" in plain:
        return _storage(words[words.index("storage") + 1 :])
    if plain[:1] in (["config"], ["auth"]) or plain[:2] == ["storage", "objects"]:
        return []
    return _by_verb([one for one in plain if one not in ("alpha", "beta")], given, ("delete",))


def _by_verb(
    plain: list[str], given: dict[str, list[str]], verbs: tuple[str, ...], flags: tuple[str, ...] = ()
) -> list[Gone]:
    """``<kind of thing> <verb> <names>``, which is how most of them are spelled."""
    at = next((index for index, one in enumerate(plain) if one in verbs), None)
    if at is None:
        return []
    before, names = plain[:at], plain[at + 1 :]
    # What follows an option with no value is read as its value; for these it is a name.
    names = names or next((given[one] for one in flags if given.get(one)), [])
    phrase = " ".join(before[-2:]).rstrip("s") if before[-2:-1] == ["sql"] else (before or ["app"])[-1]
    one, many = _thing(phrase)
    said = "Terminate" if "terminate" in plain else "Delete"
    return [Gone(said, one, many, tuple(names or ["$names"]))]


def _vendor(verbs: str, flags: str = "", takes: str = ""):
    """A reader for a tool spelled the usual way."""

    def read(words: list[str]) -> list[Gone]:
        left = list(words)
        for flag in takes.split():  # one value each, so the names after it are still names
            while flag in left:
                at = left.index(flag)
                del left[at : at + 2]
        plain, given = options(left)
        plain = [part for one in plain[:1] for part in one.split(":")] + plain[1:]
        return _by_verb(plain, given, tuple(verbs.split()), tuple(flags.split()))

    return read


def _bq(words: list[str]) -> list[Gone]:
    plain = [one for one in words if not one.startswith("-")]
    if plain[:1] != ["rm"]:
        return []
    whole = {"-r", "-d", "--recursive", "--dataset"} & set(words)
    kind = ("dataset", "datasets") if whole else ("table", "tables")
    return [Gone("Delete", *kind, tuple(plain[1:] or ["$names"]), _WITH_IT if whole else "")]


def _heroku(words: list[str]) -> list[Gone]:
    plain, given = options(words)
    act = plain[0] if plain else ""
    app = next((given[one] for one in ("--app", "-a", "--confirm") if given.get(one)), [])
    if act == "pg:reset":
        return [Gone("Empty", "the database of app", "the databases of apps", tuple(app or ["$app"]))]
    if act in ("apps:destroy", "destroy", "apps:delete"):
        return [Gone("Delete", "app", "apps", tuple(plain[1:] or app or ["$app"]))]
    if act in ("addons:destroy", "pg:backups:delete"):
        kind = ("add-on", "add-ons") if act.startswith("addons") else ("database backup", "database backups")
        return [Gone("Delete", *kind, tuple(plain[1:] or ["$names"]))]
    return []


def _vercel(words: list[str]) -> list[Gone]:
    plain, _ = options(words)
    if plain[:1] in (["project"], ["projects"], ["blob"]):
        plain = plain[1:]
    if plain[:1] not in (["remove"], ["rm"]):
        return []  # `vercel env rm` changes a setting, `alias rm` a name
    return [Gone("Delete", "Vercel project", "Vercel projects", tuple(plain[1:] or ["$names"]))]


def _supabase(words: list[str]) -> list[Gone]:
    plain, given = options(words)
    if plain[:2] == ["db", "reset"]:
        if "--linked" in given or "--db-url" in given:
            return [Gone("Empty", "the hosted database of the linked project", "")]
        return []  # the one on this machine, made again from its migrations
    return _by_verb(plain, given, ("delete",), ("--project-ref",))


def _eksctl(words: list[str]) -> list[Gone]:
    plain, given = options(words)
    if plain[:1] != ["delete"]:
        return []
    one, many = _thing(plain[1] if len(plain) > 1 else "cluster")
    return [Gone("Delete", one, many, tuple(given.get("--name") or plain[2:] or ["$names"]))]


def _whole(tool: str, *acts: str):
    """Tools that made everything in a folder's description, and take all of it down at once."""

    def read(words: list[str]) -> list[Gone]:
        acting = [one for one in words if not one.startswith("-")]
        applied = "apply" in acting and ("-destroy" in words or "--destroy" in words)
        if not applied and not any(acting[: len(one.split())] == one.split() for one in acts):
            return []
        only = [*values_of(words, "-target"), *(one[8:] for one in words if one.startswith("-target="))]
        if only:
            return [Gone("Destroy", f"{tool} resource", f"{tool} resources", tuple(only))]
        return [Gone("Destroy", f"everything this folder's {tool} setup made", "", unsure=True)]

    return read


_READERS = {
    "aws": _aws,
    "gcloud": _gcloud,
    "bq": _bq,
    "gsutil": _storage,
    "s3cmd": _storage,
    "mc": _storage,
    "rclone": _storage,
    "az": _vendor("delete purge", "--name -n --ids --account-name --resource-group -g"),
    "doctl": _vendor("delete destroy rm del d", takes="--access-token -t --context -c --config"),
    "fly": _vendor("destroy delete", "--app -a", takes="--region -r"),
    "flyctl": _vendor("destroy delete", "--app -a", takes="--region -r"),
    "heroku": _heroku,
    "vercel": _vercel,
    "vc": _vercel,
    "supabase": _supabase,
    "hcloud": _vendor("delete"),
    "linode-cli": _vendor("delete"),
    "scw": _vendor("delete terminate"),
    "vultr-cli": _vendor("delete destroy"),
    "neon": _vendor("delete", takes="--project-id"),
    "neonctl": _vendor("delete", takes="--project-id"),
    "pscale": _vendor("delete", takes="--org"),
    "turso": _vendor("destroy"),
    "railway": _vendor("delete down"),
    "netlify": _vendor("delete"),
    "wrangler": _vendor("delete", "--name --namespace-id"),
    "eksctl": _eksctl,
    "terraform": _whole("Terraform", "destroy"),
    "tofu": _whole("OpenTofu", "destroy"),
    "terragrunt": _whole("Terragrunt", "destroy", "run-all destroy"),
    "pulumi": _whole("Pulumi", "destroy", "down"),
    "cdk": _whole("CDK", "destroy"),
    "sst": _whole("SST", "remove"),
    "serverless": _whole("Serverless", "remove"),
    "sls": _whole("Serverless", "remove"),
    "sam": _whole("SAM", "delete"),
    "eb": _whole("Elastic Beanstalk", "terminate"),
}

#: The vendors' own web addresses, for a deletion asked for over HTTP. Nobody else's: an app being
#: built is asked to delete things all day.
_VENDOR_HOSTS = re.compile(
    r"https?://(api\.(digitalocean|cloudflare|heroku|vercel|supabase|netlify|linode|machines)\.\w+|"
    r"api\.hetzner\.cloud|api\.fly\.io|management\.azure\.com|[\w-]+\.googleapis\.com)(/[^\s?]*)"
)


def over_http(call: Call) -> list[Gone]:
    """``curl -X DELETE`` to a vendor, and `gh api` deleting a whole repository."""
    words = list(call.words)
    method = [one.upper() for flag in ("-X", "--request", "--method") for one in values_of(words, flag)]
    if "DELETE" not in method and "-XDELETE" not in words:
        return []
    for one in words[1:]:
        if repository := re.fullmatch(r"(?:https://api\.github\.com)?/?repos/([^/\s]+/[^/\s]+)/?", one):
            return [Gone("Delete", "repository", "repositories", (repository.group(1),), _WITH_IT)]
        if known(one) and (found := _VENDOR_HOSTS.match(one)):
            return [Gone("Delete", "cloud resource", "cloud resources", (found.group(1) + found.group(3),))]
    return []

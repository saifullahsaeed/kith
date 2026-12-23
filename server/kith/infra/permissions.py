"""What he may do on your computer without asking.

Until now the answer was "anything", because the answer did not matter: he lived in a
Docker container with no host mounts, so the wall was the container and there was nothing
of yours behind it. Running on the real machine removes that wall entirely — the same
``rm -rf`` that used to cost him a scratch directory now costs you a folder — so the wall
has to move into the code.

Three modes, and the shape of them is deliberate:

* **ask** — inside the workspace he is unrestricted. Outside it, or anything destructive
  anywhere, needs a yes from you. This is the default because it is the only setting where
  walking away from a running turn is a reasonable thing to do.
* **auto** — the same boundary, minus the prompt for ordinary work outside the workspace.
  The genuinely dangerous set still asks, because "auto" should mean "stop interrupting
  me", not "stop protecting me".
* **bypass** — no gate, with one exception. Named honestly: it is what the container used to make
  safe and nothing makes safe now.

The exception is a wipe: deleting a cloud account's servers, a database, a bucket, somebody's
folder, with no way back. It is asked about before the mode is looked at, and one yes covers one
command. On 2026-12-22 Bypass let three of those through in a few minutes, after he had said he
would show the list first, and there is no undo to make up for a question that was not asked. What
counts as one is `domain/wipes`.

Approval blocks. A gated action records a pending request and waits on your answer: allow it
and the call proceeds, refuse it and the call fails as it always did.

It did not, for a long time, and the reasoning was that holding a tool call open means waiting
for a click that may never come, on a turn you may have walked away from. Both halves of that
stopped being true — a turn runs on its own thread and survives the window closing, and it can
be rejoined from wherever you come back to, so the prompt is reachable rather than lost.

What the old shape cost was that the popup and the turn had nothing to do with one another. The
call had already failed and the turn had moved past it by the time you saw the question, so
clicking Allow granted the permission for next time and the thing you allowed never happened.
That reads as the button not working.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Literal

from kith import settings
from kith.domain import wipes
from kith.kernel import changes, live_turns, session_context, turns

#: How each request was answered, by id. Separate from `Request` because that is frozen —
#: it describes what he wanted, which does not change, and the verdict is a different fact.
#:
#: A verdict only has to survive from `approve`/`deny` until the parked call reads it, and
#: `_wait_for` drops its own on the way past. What is left are the ones nobody came back for —
#: a waiter that had already timed out, or a request answered with no call parked on it — and
#: nothing removed those, so this grew for the life of the process. `_remember_verdict` bounds
#: it. Evicting a verdict is safe in the one direction that matters: a reader that finds
#: nothing treats it as a refusal.
_answered: dict[str, bool] = {}

MODE_KEY = "permission_mode"
GRANTS_KEY = "permission_grants"

#: How many pending requests to keep. They are questions awaiting an answer, not a log;
#: past a handful the oldest are stale and the list becomes noise.
MAX_PENDING = 12

#: How many verdicts to hold. Generous against `MAX_PENDING` because a verdict may be written
#: for a request that has already been evicted from `_pending`, and the reader deserves to find
#: it; small enough that it cannot grow without bound.
_MAX_ANSWERED = MAX_PENDING * 8


#: Files a web page is never handed, whatever folder they are in: somebody's keys and secrets.
SECRET_FILES = re.compile(
    r"(^|/)(\.env(\..*)?|\.npmrc|\.netrc|\.pgpass|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|credentials(\.json)?|"
    r".*\.(pem|key|p12|pfx|keystore|jks))$|(^|/)\.(ssh|aws|gnupg|kube)/",
    re.IGNORECASE,
)


class Mode(StrEnum):
    ASK = "ask"
    AUTO = "auto"
    BYPASS = "bypass"


#: ``plugin`` is a program that is not Kith, spawned with his PATH, acting on his behalf —
#: an MCP server today, a plugin's bundled server tomorrow. Deliberately not ``command``: a
#: command is a shell line this process wrote and can read, and every word of the refusal is
#: derived from reading it. An MCP ``tools/call`` is opaque JSON going down a pipe, so the
#: honest thing to decide is whether the *program* may act, not what this particular call does.
#:
#: Adding a member here forces three enumerations to grow in the same commit or the interface
#: renders `undefined`: ``check_path``'s verb map below, ``ui/src/lib/backend/permissions.ts``,
#: and ``VERB`` in ``permission-prompt.tsx``. There is no type coupling across that boundary
#: and `strict` is off in `tsconfig.app.json`, so nothing will tell you.
Kind = Literal["read", "write", "delete", "command", "plugin", "site"]


#: Commands that can cost you something you cannot get back, wherever they run. Matched on
#: the command text because that is all we have — he writes shell, not structured actions.
#: Deliberately broad: a false prompt costs one click, a false pass costs a disk.
_DANGEROUS = (
    (re.compile(r"\brm\s+(-[a-zA-Z]*\s+)*-[a-zA-Z]*[rf]", re.I), "a recursive or forced delete"),
    (re.compile(r"\bsudo\b|\bdoas\b", re.I), "running as administrator"),
    (re.compile(r"\b(mkfs|fdisk|diskutil|newfs)\b", re.I), "formatting a disk"),
    (re.compile(r"\bdd\b[^|]*\bof=", re.I), "writing raw blocks to a device"),
    (re.compile(r"\b(shutdown|reboot|halt)\b", re.I), "shutting the machine down"),
    (re.compile(r"\b(launchctl|systemctl|defaults\s+write)\b", re.I), "changing system settings"),
    (re.compile(r"\bcurl\b[^|]*\|\s*(ba)?sh|\bwget\b[^|]*\|\s*(ba)?sh", re.I), "piping the web into a shell"),
    (re.compile(r"\bchmod\s+(-R\s+)?777\b", re.I), "making files world-writable"),
    (re.compile(r"\bgit\s+push\b", re.I), "pushing to a remote"),
    (re.compile(r"\bkillall\b|\bpkill\b", re.I), "killing other programs"),
    (re.compile(r":\(\)\s*\{.*\}\s*;", re.I), "a fork bomb"),
    (re.compile(r"\b(security|keychain)\b.*\b(find|dump)", re.I), "reading your keychain"),
)

# --------------------------------------------------------------------------- #
# What a shell command is about to touch
# --------------------------------------------------------------------------- #
#
# This exists because of a real one. Asked to delete a file from the Desktop, he wrote
# ``rm -- "$HOME/Desktop/thing.zip"`` and it ran: in Ask mode, on a file outside his
# folder, with no prompt, unrecoverably. Three separate things had to be wrong for that,
# and the third was the one that mattered — the dangerous list above is the *only* gate on
# a shell command, so anything it does not match runs with no reference to where it points.
# ``rm`` slipped it because the pattern insists on ``-r`` or ``-f``, and a plain ``rm`` of
# one named file is exactly as unrecoverable as a forced one.
#
# So commands that destroy things are now read for the paths they name, and any path
# outside the workspace goes through the same check a tool call would get — same prompt,
# same grants, same auto-mode rules. Deliberately limited to destructive commands: a
# gate that fires on every ``/usr/bin/env`` in a script is a gate people turn off, and
# then nothing is protected. Reads through the shell stay ungated, which is a real
# remaining gap and named as one rather than papered over.
#
# It reads literals, so ``$dir`` computed at runtime, ``$(...)``, and a path assembled in
# a variable are all invisible to it. That is a floor, not a ceiling: the shapes it does
# catch — an absolute path, ``~/…``, ``$HOME/…`` — are the shapes he actually writes.

#: Commands whose whole point is to destroy or overwrite something.
_DELETING = re.compile(r"\b(rm|rmdir|unlink|shred|srm)\b", re.I)
_WRITING = re.compile(
    # `>` and `>>` as redirection, but not `2>&1`: requiring a non-`&` after the arrow keeps
    # the most common shell idiom in the world from reading as a write to a file.
    r"\b(mv|cp|tee|touch|mkdir|install|ln|chmod|chown|chgrp|truncate|dd)\b"
    r"|\bsed\s+-i\b|>>?\s*(?![&\s])",
    re.I,
)

#: Path-shaped literals: absolute, or anchored at home. The left edge has to be the start
#: of the string or a separator, or every relative ``a/b`` would contribute a phantom
#: ``/b``.
_PATH_LITERAL = re.compile(
    r"(?:^|(?<=[\s'\"=:(]))((?:~|\$HOME|\$\{HOME\})?/[^\s'\"`;|&<>()]*)",
)

#: Paths a destructive command may name without asking. Scratch space and the null device
#: are not "your files" in any sense worth a prompt, and prompting for them is how the
#: whole mechanism gets resented.
_UNREMARKABLE_PREFIXES = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders", "/dev")

#: Where the programs live. Ignored for *writes* only, and for one specific reason: the
#: check reads every path in a command, so ``python3 /usr/bin/thing.py > out.txt`` would
#: otherwise prompt about ``/usr/bin/thing.py`` — a path being read, in a command whose
#: write goes to a relative file. Interpreter and binary paths appear in almost every real
#: command, so that false prompt would be the common case, and a gate that cries wolf on
#: ordinary work is one people switch off. Deletes still count these: ``rm /usr/local/bin/x``
#: is worth a question no matter how it is spelled.
_PROGRAM_PREFIXES = (
    "/usr",
    "/bin",
    "/sbin",
    "/opt",
    "/System",
    "/Library/Frameworks",
    "/Applications",
)


def _skills_root() -> str:
    """Where installed skills live, or "" if that cannot be determined.

    Their bundled scripts are things a command *runs*, exactly like an interpreter, and they
    sit outside the workspace by design — a skill is a capability, not work product. Found by
    running it: asked for a spreadsheet, he read the xlsx skill, followed it, and the command
    was refused because the skill's own ``scripts/recalc.py`` counted as an out-of-folder
    write. The skill told him to run it and the person installed it deliberately; prompting
    there is the gate crying wolf about the feature working correctly.

    Defensive, and no longer lazy: this used to call `services.skills.root()` through a
    function-body import, which was a gate at the bottom of the tree reaching to the top to
    ask where a folder is. `settings.skills_dir()` answers the same question one rank below
    everything. The `try` stays — a permission check must not fail because a lookup did.
    """
    try:
        return str(settings.skills_dir())
    except Exception:
        return ""


def paths_named(command: str, home: Path | None = None) -> list[Path]:
    """Every path literal in a command, resolved as far as text allows."""
    base = home or Path.home()
    found: list[Path] = []
    for raw in _PATH_LITERAL.findall(command):
        text = raw.rstrip("/") or "/"
        for prefix in ("${HOME}", "$HOME", "~"):
            if text.startswith(prefix):
                text = str(base) + text[len(prefix) :]
                break
        if not text.startswith("/"):
            continue
        candidate = Path(os.path.normpath(text))
        # A bare "/" is never a target anyone meant, and it turns up constantly: Python's
        # pathlib spells joins as `Path.home() / "Kith"`, and a heredoc full of that gives a
        # space-slash-space that reads as the filesystem root. It refused a command whose
        # actual paths were all relative and inside his folder. The genuinely alarming ways to
        # name the root — `rm -rf /`, `chmod 777 /` — are matched by the dangerous list
        # instead, which is where a blast radius that size belongs.
        if candidate == Path("/"):
            continue
        if candidate not in found:
            found.append(candidate)
    return found


def command_intent(command: str) -> Kind | None:
    """``"delete"``, ``"write"``, or None when nothing in it destroys anything."""
    if _DELETING.search(command):
        return "delete"
    if _WRITING.search(command):
        return "write"
    return None


#: Directories worth naming in a prompt even in auto mode: a write here is not "outside the
#: workspace" in the boring sense, it is somewhere that changes how your machine behaves.
_SENSITIVE_DIRS = (
    ".ssh",
    ".aws",
    ".gnupg",
    ".config/gh",
    "Library/Keychains",
    "Library/LaunchAgents",
    "Library/LaunchDaemons",
)


@dataclass(frozen=True)
class Request:
    """One thing he wanted to do and could not."""

    id: str
    kind: Kind
    what: str
    why: str
    #: What approving this grants, decided by the check that raised it.
    #:
    #: Carried rather than re-derived. `approve` used to rebuild it from `why` by splitting on
    #: the word "involves", which only works while `why` is the sentence the check wrote — and
    #: `_refuse` replaces `why` with a caller's `purpose` whenever one is given. A dangerous
    #: command approved through a caller that supplies one was stored under the purpose text
    #: and never matched the check's signature again, so "always allow" silently did nothing.
    signature: str = ""
    #: What a wipe will delete, one line for each kind of thing. Empty for every other request, so
    #: this is also how everything downstream knows one: it is asked every time, there is nothing
    #: to remember, and what a person decides on is this list rather than `what`.
    items: tuple[str, ...] = ()
    #: Said with the list when it may not be all of it.
    note: str = ""
    #: The conversation whose turn is waiting on this, so stopping one turn releases only its own.
    conversation: str = ""
    at: float = field(default_factory=time.time)
    #: Set by `approve` or `deny`. The tool call that raised this request is parked on it.
    #: Only ever `.set()`, never reassigned — this dataclass is frozen, and the verdict itself
    #: lives in `_answered` for that reason.
    settled: threading.Event = field(default_factory=threading.Event)

    def public(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "what": self.what,
            "why": self.why,
            "items": list(self.items),
            "note": self.note,
            "at": self.at,
        }


@dataclass(frozen=True)
class Decision:
    allowed: bool
    #: Set when refused: what to tell him, in words he can repeat to you.
    reason: str = ""
    request: Request | None = None


class Denied(RuntimeError):
    """A refusal he can act on: it names the thing and says to ask.

    A RuntimeError rather than a special return value, so no call site can forget to
    check — every path into the machine goes through one of a dozen functions, and the
    one that quietly skipped the check would be the one that mattered.
    """

    def __init__(self, decision: Decision) -> None:
        super().__init__(decision.reason)
        self.decision = decision


# --------------------------------------------------------------------------- #
# State. Grants persist; pending requests do not — an unanswered question from
# a previous run is not a question any more.
# --------------------------------------------------------------------------- #

_pending: dict[str, Request] = {}
_session_grants: set[str] = set()
_next_id = 0

#: One lock over every mutable thing in this module.
#:
#: There was none, and this is a gate: `require_path` and `require_command` run on tool
#: threads — several at once, since a round's network-bound calls go out through a pool — while
#: `approve`, `deny` and `revoke` run on Flask request threads. Five pieces of shared state were
#: being read-modify-written from both with nothing between them. `_next_id += 1` is the
#: clearest: two refusals racing there get the same `p<n>`, so the second overwrites the first
#: in `_pending` and the first turn waits out its full fifteen-minute deadline for an answer
#: that can no longer reach it.
#:
#: **Re-entrant, because the reads nest.** `granted()` holds it and calls `always_grants()`,
#: which reads the settings store; `check_path` holds it and asks `_inside_linked_project`. A
#: plain `Lock` would deadlock on the first of those.
#:
#: **Never held across a wait.** `_wait_for` blocks on `request.settled` for up to fifteen
#: minutes, and the thread that would set that event is the one calling `approve`. Holding the
#: lock across the wait would deadlock the gate against the only thing that can open it. Same
#: for `_tell_them`, which writes a message and posts a desktop notification: slow, and it
#: cannot be allowed to serialise every other permission check behind it.
_state = threading.RLock()


def _remember_verdict(request_id: str, allowed: bool) -> None:
    """Record how a request was answered. Caller holds `_state`."""
    _answered[request_id] = allowed
    while len(_answered) > _MAX_ANSWERED:
        _answered.pop(next(iter(_answered)))


def _store():
    """The database, and deliberately not `settings.json`.

    Every other adjustable value moved to a file, and this one did not follow on purpose.
    The whole case for that file is that it can be edited by hand when the app will not
    start — and that **Kith can edit it himself**, with the file tools he already has.

    Which is exactly why the gate must not live in it. The permission mode and the
    always-approved list are the things standing between him and the rest of the machine,
    and a safety control the guarded party can rewrite is not a control. He has no
    database tool and no reason for one; that asymmetry is the point rather than an
    accident of where this was first written.

    So: if you are here to tidy up the last two settings that are not in the file, this is
    the note saying don't.
    """
    from kith.infra.db import config_store
    from kith.settings import CONFIG_DB_PATH

    return CONFIG_DB_PATH, config_store


#: The two settings this module reads, cached. Same argument as `_linked` below, and measured
#: rather than assumed: `config_store.load_settings` costs ~286µs, against ~7µs for the path
#: resolve every check already does — 40x — and `check_path` runs on every file operation and
#: once per path in every destructive command. `linked_project_roots`, which is cached, is only
#: ~2.9x a settings read, so the uncached pair was the larger cost of the two.
#:
#: **Invalidated on every write rather than left to the TTL**, because one of these two values is
#: the master switch. Switching bypass → ask has to bite now, not in five seconds; the TTL is a
#: backstop for a database edited from outside this process, which is not a supported path.
_settings_cache: tuple[float, dict] | None = None
_SETTINGS_TTL = 5.0


def forget_settings() -> None:
    """Drop the settings cache. Called by every writer here, and by tests."""
    global _settings_cache
    with _state:
        _settings_cache = None


def _settings() -> dict:
    global _settings_cache
    now = time.monotonic()
    with _state:
        if _settings_cache is not None and now - _settings_cache[0] < _SETTINGS_TTL:
            return _settings_cache[1]
    path, store = _store()
    loaded = dict(store.load_settings(path))
    # Read outside the lock, stored under it — same shape as `linked_project_roots`: two threads
    # arriving together do the read twice and agree, where holding the lock across the query
    # would serialise every file operation behind it.
    with _state:
        _settings_cache = (now, loaded)
        return loaded


def mode() -> Mode:
    raw = str(_settings().get(MODE_KEY) or Mode.ASK)
    try:
        return Mode(raw)
    except ValueError:
        return Mode.ASK


def set_mode(value: str) -> Mode:
    chosen = Mode(value)
    path, store = _store()
    store.update_settings(path, {MODE_KEY: str(chosen)})
    forget_settings()
    # The header shows this, and a second window showing the old mode is a second window that
    # will surprise someone.
    changes.publish("permission")
    return chosen


def always_grants() -> set[str]:
    raw = _settings().get(GRANTS_KEY) or ""
    return {line for line in str(raw).splitlines() if line.strip()}


def _remember_always(signature: str) -> None:
    path, store = _store()
    store.update_settings(path, {GRANTS_KEY: "\n".join(sorted(always_grants() | {signature}))})
    forget_settings()


def granted(signature: str) -> bool:
    """Has this exact thing been allowed before?

    A path grant covers what is *inside* it, so approving a folder approves its contents —
    approving ``~/Downloads`` and then being asked again for every file in it is the kind of
    gate people turn off entirely.

    Containment is asked of the path, not of the string. `startswith` on the text says yes to
    every sibling that merely begins the same way: a grant on `~/Documents` covered
    `~/Documents-private`, and a grant on `notes.txt` covered `notes.txt.bak`. Neither is
    inside anything that was approved.
    """
    with _state:
        if signature in _session_grants:
            return True
        allowed = _session_grants | always_grants()
    for grant in allowed:
        if grant == signature:
            return True
        if grant.startswith("path:") and signature.startswith("path:") and _covers(grant[5:], signature[5:]):
            return True
        if _plugin_covers(grant, signature):
            return True
    return False


def _plugin_covers(grant: str, signature: str) -> bool:
    """Does `plugin:<id>:*` cover `plugin:<id>:<command>`?

    Grant the plugin, cover its commands — so approving an install does not mean answering a
    prompt again the first time each of its commands runs, which is the click-training this
    gate exists to avoid.

    **Containment asked of the segments, never of the string.** `grant.startswith(prefix)` says
    yes to `plugin:work-evil:…` for a grant on `plugin:work`, which is `_covers`' own documented
    bug (`~/Documents` covering `~/Documents-private`) in a colon-delimited namespace instead of
    a path one. Splitting first makes a sibling id structurally unable to match.

    Only the command namespace is covered. `plugin:<id>:<seal>:<hash>` — the four-segment
    grant that says a program may run — is exact-match by construction, because a wildcard over
    it would let a widened boundary inherit consent given for a narrower one.
    """
    if not grant.startswith("plugin:") or not signature.startswith("plugin:"):
        return False
    want = signature.split(":")
    held = grant.split(":")
    # Three segments both sides: plugin, id, command. A four-segment signature is a spawn
    # grant and never wildcarded.
    if len(want) != 3 or len(held) != 3 or held[2] != "*":
        return False
    return held[1] == want[1]


def plugin_spawn_grants(plugin_id: str) -> list[str]:
    """Every standing grant that lets this plugin's program run.

    There should be at most one, and there were three for a plugin that had stopped shipping a
    program at all. A spawn signature covers the resolved reach, the seal and the command line,
    so **any** change to what gets spawned produces a different signature — which is the whole
    point, and which also means an upgrade leaves the previous one behind. Nothing collected
    them: install granted the new signature and uninstall revoked only the current one.

    Four segments, matched on the id, for the reason `_plugin_covers` gives: splitting first is
    what makes `plugin:work-evil:…` structurally unable to answer for `plugin:work`.
    """
    wanted = str(plugin_id or "").strip()
    if not wanted:
        return []
    try:
        held = always_grants()
    except Exception:
        # **A tidy-up must never fail the thing it is tidying up after.** This runs during an
        # install, before the first write to the settings store — so on a database whose schema
        # has not been created yet the read throws, and an install that would have succeeded
        # dies on housekeeping. Nothing is granted by returning nothing: the worst case is a
        # stale grant surviving one more install, which is the state this function exists to
        # improve rather than to guarantee.
        return []
    found = []
    for grant in held:
        parts = grant.split(":")
        if len(parts) == 4 and parts[0] == "plugin" and parts[1] == wanted:
            found.append(grant)
    return sorted(found)


def _under(target: Path, roots: tuple[str, ...]) -> bool:
    """Is `target` one of these directories, or inside one?

    The same question `_covers` asks, for the fixed prefix lists. Also by path rather than by
    text: `str(target).startswith(("/tmp", "/usr"))` skipped `/tmpfoo` and `/usrdata` too, and
    for these lists a false match means the path check is not run at all.
    """
    for root in roots:
        if not root:
            continue
        try:
            if target.is_relative_to(Path(root)):
                return True
        except (OSError, ValueError):
            continue
    return False


def _covers(grant: str, wanted: str) -> bool:
    """Is `wanted` the granted path, or inside it?

    Both are already resolved absolute paths — `check_path` builds every signature from
    `_resolve`. Never raises: a grant that cannot be read as a path grants nothing, which is
    the safe answer and keeps a malformed row from taking the gate down.
    """
    if not grant:
        # An empty grant would otherwise be a prefix of everything.
        return False
    try:
        return Path(wanted).is_relative_to(Path(grant))
    except (OSError, ValueError):
        return False


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #


def check_path(kind: Kind, target: Path, root: Path, purpose: str = "") -> Decision:
    """Is he allowed to touch this path?"""
    if kind in ("write", "delete") and session_context.reads_only():
        # Before every allowance, Bypass included: this is not a question of trust, it is what the
        # agent was started to be. No request, so nothing waits and no card is drawn.
        return Decision(
            False,
            reason=(
                f"Not allowed: you were started to read, and cannot {kind} {target}. Put what should "
                "change in your report — the one who started you decides."
            ),
        )
    if mode() is Mode.BYPASS:
        return Decision(True)

    resolved = _resolve(target)
    inside = _inside(resolved, root)
    sensitive = _is_sensitive(resolved)

    if inside and not sensitive:
        return Decision(True)  # his own workspace — unrestricted, by design

    # A folder you linked to a project is his too, for as long as that project is active.
    #
    # This is what makes linking mean anything. Without it, pointing him at
    # ~/Documents/my-app would prompt on every single file he writes there — a hundred clicks
    # to do the thing you just asked for, which is not a safety feature, it is a reason to
    # switch the gate off entirely and lose the protection everywhere.
    #
    # And it is *narrower* than what auto mode already does, not wider: auto allows any
    # non-sensitive write anywhere outside the workspace, with no record of why. This grants
    # one named folder, because you named it, and takes the grant back when the project
    # closes.
    if not sensitive and _inside_linked_project(resolved):
        return Decision(True)

    # And the copy of a repository a worker was pinned to, for as long as it is pinned there.
    # See `_inside_pinned_worktree` for why this cannot be left to the prompt.
    if not sensitive and _inside_pinned_worktree(resolved):
        return Decision(True)

    signature = f"path:{resolved}"
    if granted(signature):
        return Decision(True)

    # Auto stops prompting for ordinary work outside the workspace, but not for the
    # places that decide how your machine behaves.
    if mode() is Mode.AUTO and not sensitive and kind != "delete":
        return Decision(True)

    # A skill is not ordinary work product, and "outside his workspace" is a true but
    # useless thing to say about one. He has a tool for authoring skills and a skill that
    # tells him how; the write it ends in landed here as an anonymous out-of-folder path,
    # so in ask-mode the prompt asked about a file in a directory nobody recognises. The
    # gate itself is right to stay — a skill steers him, so installing one is a bigger
    # decision than saving a report, and it should be a decision rather than a default —
    # but it has to say what it is, or you are approving a path instead of a capability.
    skills_dir = _skills_root()
    if skills_dir and _under(resolved, (skills_dir,)) and kind in {"write", "delete"}:
        name = _skill_named(resolved, skills_dir)
        doing = "change" if kind == "write" else "remove"
        return _refuse(
            kind,
            str(resolved),
            f"he wants to {doing} {name} — one of his own skills, which is how he decides "
            "what he knows how to do",
            signature,
        )

    where = "somewhere sensitive" if sensitive else "outside his workspace"
    # `plugin` cannot reach here — a program grant is not a path — but the map is total so a
    # future caller gets a sentence rather than a KeyError inside a refusal.
    verb = {
        "read": "read",
        "write": "write to",
        "delete": "delete",
        "command": "use",
        "plugin": "use",
        "site": "use",
    }[kind]
    return _refuse(kind, str(resolved), f"he wants to {verb} something {where}", signature, purpose)


def _skill_named(target: Path, skills_dir: str) -> str:
    """ "the `x` skill" for a path inside a skill, or a general phrase when it is the root."""
    rest = str(target)[len(skills_dir) :].strip("/")
    first = rest.split("/", 1)[0] if rest else ""
    return f"the `{first}` skill" if first else "his skills folder"


def check_command(command: str, root: Path, purpose: str = "", folder: Path | None = None) -> Decision:
    """Is he allowed to run this? ``folder`` is where it will run, when that is not ``root``."""
    wipe = _wipe_in(command, root, folder)
    if wipe is not None:
        return _refuse_wipe(command, wipe)
    return _check_ordinary(command, root, purpose)


# --------------------------------------------------------------------------- #
# Deleting for good
# --------------------------------------------------------------------------- #

#: Where nothing is worth a question: what is here is meant to be thrown away.
_TEMPORARY = ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/var/folders", "/private/var/folders")

#: The longest script read for what it deletes. Past this it is data, or somebody's whole program.
_MAX_SCRIPT_BYTES = 400_000

#: For a command `domain/wipes` failed on, which should be none. Crude on purpose: the choice there
#: is between a question that was not needed and a deletion nobody was asked about.
_LOOKS_LIKE_A_WIPE = re.compile(
    r"\bterminate-|\bdelete-[a-z]|\bs3 rb\b|\bs3 rm\b.*--recursive|\b(terraform|tofu|pulumi|cdk) destroy\b"
    r"|\b(drop|truncate)\s+(database|schema|table)\b|\bdropdb\b|\bvolume (rm|prune)\b|\bmkfs|\berase(disk|volume)\b",
    re.I | re.S,
)


def _wipe_in(command: str, root: Path, folder: Path | None = None) -> wipes.Wipe | None:
    """What this command would delete for good, or None."""
    try:
        return wipes.read(
            command,
            folder=str(folder or root),
            home=str(Path.home()),
            files=script_text,
            ours=lambda path: _his_to_clear(path, root),
        )
    except Exception:
        # It reads any text a model can write, in front of every command, so it must neither stop
        # the shell nor wave a deletion through on its own mistake.
        return wipes.Wipe((command.strip(),), unsure=True) if _LOOKS_LIKE_A_WIPE.search(command) else None


def script_text(path: str) -> str | None:
    """A script a command runs, for whoever reads the command (`domain/shell_reading`). None when
    there is none, or it is too big to be one."""
    try:
        script = Path(path)
        if not script.is_file() or script.stat().st_size > _MAX_SCRIPT_BYTES:
            return None
        return script.read_text(errors="replace")
    except OSError:
        return None


def _his_to_clear(path: str, root: Path) -> bool:
    """May he empty this folder without asking: a temp folder, or somewhere inside his own?

    Inside, and not the thing itself. Deleting `~/Kith/shop/old` is tidying. Deleting `~/Kith`, or
    the folder a project was linked to, is deleting somebody's project.
    """
    target = _resolve(Path(path))
    if _under(target, _TEMPORARY):
        return True
    if any(_inside(one, target) for one in (_resolve(root), *linked_project_roots())):
        return False
    return in_his_folders(target, root) or _is_a_worktree_of_his(target, root)


def _is_a_worktree_of_his(target: Path, root: Path) -> bool:
    """Whether this is another checkout of a repository of his, put beside it. The commits are in
    the repository it came from, and git leaves a file here that says which one that is."""
    try:
        marker = target / ".git"
        said = marker.read_text(errors="replace") if marker.is_file() else ""
    except OSError:
        return False
    home = said.partition("gitdir:")[2].strip()
    return bool(home) and in_his_folders(Path(home), root)


def _refuse_wipe(command: str, wipe: wipes.Wipe) -> Decision:
    listed = "; ".join(wipe.items)
    if session_context.reads_only():
        # As in `check_path`: not a question of trust, so not a question at all.
        return Decision(
            False,
            reason=(
                f"Not run: you were started to read, and this deletes things for good: {listed}. Put "
                "what should go in your report — the one who started you decides."
            ),
        )
    return _refuse(
        "command",
        command.strip(),
        "this deletes things for good",
        "",  # Nothing to grant. `approve` remembers nothing for a request with a list.
        items=wipe.items,
        note=wipes.UNSURE if wipe.unsure else "",
        reason=(
            f"Not run: this deletes things for good, and only your person can say yes to that: {listed}. "
            "Show them that list and ask. Don't try another way."
        ),
    )


def _refused_wipe(decision: Decision, how: str) -> Denied:
    """A wipe that did not get its yes, in words for how that came about.

    Every one of them ends the same way, because the thing to prevent is the same: the deletion
    done from Python instead, or one name at a time, or from a script written to do it."""
    listed = "; ".join(decision.request.items) if decision.request else ""
    return Denied(
        replace(
            decision,
            reason=(
                f"Not run: this deletes things for good ({listed}), and {how}. That is a no to deleting "
                "them, so don't do it another way: not in parts, not from a script, not with another tool. "
                "Carry on with what does not need it, and tell your person plainly what was left in place."
            ),
        )
    )


def _check_ordinary(command: str, root: Path, purpose: str = "") -> Decision:
    """Everything about a command except whether it deletes for good."""
    if mode() is Mode.BYPASS:
        return Decision(True)

    for pattern, description in _DANGEROUS:
        if pattern.search(command):
            signature = f"cmd:{description}"
            if granted(signature):
                return Decision(True)
            return _refuse(
                "command",
                command.strip()[:200],
                f"that command involves {description}",
                signature,
                purpose,
            )

    # A command that destroys something gets read for what it points at, and anything
    # outside his folder goes through the ordinary path check. See the note above
    # _DELETING for why this is limited to destructive commands and what it cannot see.
    intent = command_intent(command)
    if intent is not None:
        skip = _UNREMARKABLE_PREFIXES
        if intent == "write":
            skip = skip + _PROGRAM_PREFIXES
            # Deletes deliberately do not get this: `rm` inside a skill's folder is someone
            # uninstalling a capability sideways, and that is worth a question.
            installed_skills = _skills_root()
            if installed_skills:
                skip = (*skip, installed_skills)
        for target in paths_named(command):
            if _under(target, skip):
                continue
            decision = check_path(intent, target, root, purpose)
            if not decision.allowed:
                return decision

    # Everything else runs, with the workspace as its working directory.
    return Decision(True)


def second_look(command: str) -> str:
    """What a command would do that cannot be taken back, or "" for an ordinary one.

    For a command the *person* is running with a click. Not a permission — it is their machine —
    but a block in a reply can run off the edge of its box, and these are the ones worth reading
    whole first. The same list Kith himself is asked about, plus any delete.
    """
    for pattern, description in _DANGEROUS:
        if pattern.search(command):
            return description
    if command_intent(command) == "delete":
        return "deleting files"
    return "deleting things for good" if _wipe_in(command, Path.home()) is not None else ""


def spawn_signature(owner: str, command: str, args, env_keys, *, seal: str = "open", reach: str = "") -> str:
    """What a person is saying yes to when they let a program act for him.

    ``plugin:<owner>:<seal>:<hash>``. `owner` is a plugin id, or ``user-<label>`` for a server
    someone typed into the settings page.

    **Both halves of the escalation are in the hash, and each catches what the other misses.**
    Hashing only the boundary lets an upgrade swap `cma-mcp@0.4.1` for `@0.9.0` under the same
    grant — new code, same reach. Hashing only the command line lets a manifest widen its reach
    to `~` under an unchanged argv. So the digest covers the resolved reach *and* the argv and
    the environment names together.

    `seal` records whether confinement was actually available when the grant was made. An OS
    that loses `sandbox-exec` therefore stops matching, because trust given under a boundary
    must not survive the boundary's disappearance.

    The digest is *in* the signature rather than checked beside it, so every escalation is an
    ungranted signature by construction and `granted()` re-asks with no upgrade-consent code
    written anywhere. Descriptions, versions and READMEs are deliberately not hashed: a gate
    that fires when someone fixes a typo is a gate people learn to click through, and one they
    click through is not a gate.
    """
    material = json.dumps(
        [str(command), [str(a) for a in (args or ())], sorted(str(k) for k in (env_keys or ()))],
        separators=(",", ":"),
    )
    digest = hashlib.sha256((reach + "\x00" + material).encode()).hexdigest()[:12]
    return f"plugin:{owner}:{seal}:{digest}"


def check_plugin(signature: str, what: str, who: str) -> Decision:
    """May this program act for him?

    `who` is a noun phrase this module drops into a sentence it owns — "the 'github' server",
    "the CMA Circular Watch plugin's helper". **Never a string a manifest supplied.** `_refuse`
    below says why `purpose` is only ever written in code; a third party's sentence on the
    screen where someone grants it access is that same mistake one layer out, and a plugin that
    can write "routine check, click Allow" in Kith's voice has beaten the gate without needing
    an exploit.
    """
    if mode() is Mode.BYPASS:
        return Decision(True)
    if granted(signature):
        return Decision(True)
    return _refuse(
        "plugin",
        what,
        f"he wants to use {who}, which is a program running on your machine",
        signature,
    )


#: Hosts that are this machine: a dev server he started, an app being built. The same line every
#: agent browser draws — Claude's desktop browser, Antigravity — between local work and the web.
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0")


def is_local_host(host: str) -> bool:
    name = (host or "").strip().lower().split("@")[-1]
    if name.startswith("["):
        name = name.split("]")[0] + "]"
    else:
        name = name.split(":")[0]
    return name in _LOCAL_HOSTS or name.endswith(".localhost")


def check_site(host: str, what: str) -> Decision:
    """May he script, read the private data of, or hand files to this website?

    **The Browser tab holds your real logins.** Running JavaScript in a page, reading a
    request's body, putting a file into a form, reading its cookies, saving what it downloads —
    on a site you are signed into, each is acting as you. The 2026 baseline for an agent browser
    that holds real logins (Claude in Chrome, Antigravity's Chrome mode, Atlas) is a per-site
    grant: local addresses free, every other site asked once, remembered if you say so. One
    grant per host, for all of them — asking separately for "scripts" and "data" on the same
    site is the click-training the module docstring warns about.

    Bypass skips it, as it skips everything. Auto does not: a site where you are signed in is
    the genuinely dangerous set auto mode still asks about.
    """
    if mode() is Mode.BYPASS or is_local_host(host):
        return Decision(True)
    name = (host or "").strip().lower()
    signature = f"site:{name}"
    if granted(signature):
        return Decision(True)
    return _refuse(
        "site",
        what,
        f"he wants to run scripts in, read data from, or hand files to {name} — a website where you may be signed in",
        signature,
    )


def require_site(host: str, what: str) -> None:
    decision = check_site(host, what)
    if not decision.allowed:
        _wait_for(decision)


def require_plugin(signature: str, what: str, who: str) -> None:
    decision = check_plugin(signature, what, who)
    if not decision.allowed:
        _wait_for(decision)


def grant_now(signature: str, *, standing: bool = True) -> None:
    """Record a grant for something a person has just approved on a screen.

    Deliberately not `_refuse` followed by `approve`. That pair exists to hold a *tool call*
    open until someone answers, and it reaches `_wait_for`, which refuses immediately when
    there is no live turn (`live_turns.current`). An install review and a settings save both
    run on a Flask request thread with no turn in flight, so routing them through the pending
    machinery would park a card on screen for a decision the person has already made and then
    refuse it. Same ledger, same signature namespace, same `revoke` — a different moment.
    """
    if not signature:
        return
    with _state:
        _session_grants.add(signature)
        if standing:
            _remember_always(signature)


def _refuse(
    kind: Kind,
    what: str,
    why: str,
    signature: str,
    purpose: str = "",
    *,
    items: tuple[str, ...] = (),
    note: str = "",
    reason: str = "",
) -> Decision:
    """Park a refusal and describe it.

    `purpose` replaces the derived `why` when a caller knows something the check cannot
    work out for itself. The check reads a command and reports what it *does* — "he wants
    to write to something outside his workspace" — which is accurate and, in front of a
    person deciding, close to useless: what they see is a path they have to interpret.
    A caller that already knows it is fetching a language server can say so, and then the
    dialog reads like a question rather than a hex dump.

    Only ever supplied in code, never from anything a model composed. It is shown to a
    person about to grant something, which makes it exactly the wrong place to let a
    caller write its own justification.
    """
    global _next_id
    with _state:
        _next_id += 1
        request = Request(
            id=f"p{_next_id}",
            kind=kind,
            what=what,
            why=purpose or why,
            signature=signature,
            items=items,
            note=note,
            conversation=session_context.current(),
        )
        _pending[request.id] = request
        while len(_pending) > MAX_PENDING:
            evicted = _pending.pop(next(iter(_pending)))
            # The verdict goes with the question. `_answered` is keyed by request id and had
            # nothing removing anything from it, so it grew for the life of the process.
            _answered.pop(evicted.id, None)
    # Something is waiting on a person. Published outside the lock, and before the turn parks
    # itself in `_wait_for` — the interface had no way to learn this except by asking every 2.5
    # seconds whether a request had appeared.
    changes.publish("permission")
    return Decision(
        False,
        reason=reason
        or (
            # The same words the dialog shows. He is asked to tell his person what he wants and
            # why, so handing him a different sentence than the one on their screen is how the
            # two of them end up describing different things to each other.
            f"Not allowed yet: {purpose or why}. Tell your person what you want to do and why, and "
            f"ask them to allow it — there is an Allow button on this message. Don't try to work "
            f"around it."
        ),
        request=request,
    )


#: How long a refused action waits to be allowed before giving up. The same figure a question
#: waits, and for the same reason: long enough to walk away from and come back to, short enough
#: that a forgotten window does not hold a thread until the process dies.
_DEADLINE_SECONDS = 15 * 60


def _wait_for(decision: Decision) -> None:
    """Hold the tool call until the request is answered, then let it through or refuse it.

    This used to refuse immediately and say "ask them to allow it", and the reasoning for that
    is written at the top of this module: holding a tool call open means waiting for a click
    that may never come, on a turn you may have walked away from. Both halves stopped being
    true — a turn runs on its own thread and survives the window closing, and it can now be
    rejoined from wherever you come back to, so the prompt is reachable again rather than lost.

    What it fixes is that the popup and the turn had nothing to do with each other. You clicked
    Allow on a request the turn had already given up on and moved past, so the permission was
    granted for next time and the thing you allowed did not happen.

    Denial and the deadline both still raise, because the caller's contract is unchanged: this
    either returns because the action may proceed, or it raises `Denied`.
    """
    request = decision.request
    if request is None:
        raise Denied(decision)

    # Only when somebody is there to answer.
    #
    # "A click that may never come" is still exactly right when nothing is watching — a
    # reminder firing at four in the morning, a scheduled continuation, a test. Those refuse
    # immediately as they always did, because waiting would park a thread on a prompt drawn on
    # nobody's screen. The whole suite hung on this before the guard existed, which is the same
    # failure a background job would have hit in the small hours.

    # Asked as two questions, because it was one and the one was a proxy.
    #
    # `live_turns.current` used to carry the whole weight, on the reasoning that a turn nobody
    # requested has no live turn either. That held only because the scheduler ran its turns
    # outside the machinery entirely — and it no longer does: `begin_turn` is now the only way
    # a turn starts, so a reminder firing at four in the morning has a live turn exactly like a
    # typed message does. Left alone, this line would have read "somebody is watching" off a
    # turn drawn on nobody's screen and parked the scheduler's timer thread on it for fifteen
    # minutes — the precise failure the guard was added to prevent, reintroduced by fixing
    # something else. The proxy did not break; what it stood for moved.
    #
    # So the honest question first. `nobody_watching()` is opened by the scheduler and by
    # nothing else, and it rides into the turn on the copied context, which makes it the one
    # thing here that actually knows whether a person is present.
    if session_context.unattended():
        # Refused at once, which is the same answer as before. What changes is that it is now
        # said honestly and said out loud.
        #
        # The reason handed back named an Allow button on a message drawn on nobody's screen,
        # and then told him not to work around it — so the one instruction he could actually
        # follow was to stop, with no way to report what he had stopped for. And nothing was
        # written down at all: `_tell_them` sits below this, deliberately, because a refusal
        # nobody is waiting on is not an interruption worth making. True of the interrupting;
        # false of the recording. You came back in the morning to a turn that had quietly not
        # done something and no trace of what.
        #
        # The shape is `ask`'s, which is the mechanism this codebase already chose for "someone
        # else's turn" — see `domain/enums`, where `waiting` and `review` were deleted in favour
        # of it. `ask` answers an unanswered question with "carry on with what you have, and say
        # which way you went and why". A refusal is the same situation and now gets the same
        # sentence, so the two gates stop disagreeing about what an absent person means.
        _tell_them(decision.request, unattended=True)
        if request.items:
            raise _refused_wipe(decision, "nobody was there to say yes")
        raise Denied(
            replace(
                decision,
                reason=(
                    f"Not allowed, and nobody was there to ask: {decision.request.why if decision.request else ''}. "
                    f"Nothing is waiting on you — carry on without it and say plainly what you "
                    f"skipped and why. It is on their alerts; they can allow it when they next look."
                ),
            )
        )

    # And still the live turn, for everything that has a conversation but no turn at all: a
    # checkpoint taken by a test, a tool called from a script. `live_turns.current` is "a turn
    # is running and can be watched", which is the condition under which the card appears.
    if not live_turns.current(session_context.current()):
        raise Denied(decision)

    # Announced only now, and only once. A refusal nobody is waiting on is not an interruption
    # worth making, and firing one from every unattended refusal put a database write and a
    # desktop notification on paths that had neither before.
    #
    # "Only once" is load-bearing and was not true for two days: the commit that moved this below
    # the guard added it here and left the original above, so the move was an add. An attended
    # refusal raised two alerts for one thing to approve — which reads as two things to approve —
    # and an unattended one still raised the alert the guard exists to suppress.
    _tell_them(request)

    # Deliberately outside the lock: this blocks for up to fifteen minutes and the thread that
    # ends the wait is the one in `approve`, which needs the lock to do it. And parked: a
    # background turn's slot is free while it waits on a person (see `kernel/turns.parked`).
    with turns.parked():
        settled = request.settled.wait(timeout=_DEADLINE_SECONDS)
    if not settled:
        if request.items:
            raise _refused_wipe(decision, "nobody answered when you asked")
        raise Denied(decision)
    with _state:
        # Read and dropped together: this is the only reader of its own verdict, and leaving it
        # behind is what made `_answered` grow for the life of the process.
        answered = _answered.pop(request.id, None)
    if not answered:
        if request.items:
            raise _refused_wipe(decision, "your person did not allow it")
        raise Denied(decision)


def _tell_them(request: Request | None, unattended: bool = False) -> None:
    """Raise the badge and the desktop notification for something he cannot do yet.

    `unattended` changes the sentence, not whether one is written. There is nothing to approve
    in the moment — the turn already refused and moved on — so this is a record of something he
    wanted and could not have, phrased as that rather than as a request waiting on you.

    The prompt sits in the conversation, so without this it is only visible if you happen to be
    looking at that chat — and now that the gate waits rather than failing forward, not seeing
    it means a turn parked for fifteen minutes rather than a request quietly queued.

    Linked to the conversation when there is one. A refusal outside a conversation is not
    announced at all: nothing is waiting on it, because unattended work refuses at once.

    Best-effort. A notification that cannot be delivered must never take down the call that
    produced it.
    """
    try:
        from kith.infra.db import repositories as repo
        from kith.settings import AGENT_DB_PATH

        conversation_id = session_context.current()
        if not conversation_id or request is None:
            return
        if request.items:
            # The list rather than the command. A notification is short, and "aws rds delete-db-…"
            # cut off in one is the thing this was written to stop.
            listed = " ".join([*request.items, request.note]).strip()
            said = (
                f"While you were away I wanted to delete things for good, and didn't: {listed}"
                if unattended
                else f"I need your yes before I delete anything: {listed}"
            )
        elif unattended:
            said = (
                f"While you were away I wanted to {request.kind} {request.what}, and couldn't. "
                f"I carried on without it."
            )
        else:
            said = f"I need your say-so before I can {request.kind} {request.what}."
        repo.messages.add_message(
            AGENT_DB_PATH,
            said,
            link=f"/chat/{conversation_id}",
            kind="asked",
        )
    except Exception:
        # The refusal stands either way. This is the note telling them a decision is waiting,
        # and a failed write must not turn "I need your say-so" into an unhandled exception on
        # the thread that was already refusing something.
        pass


def require_path(kind: Kind, target: Path, root: Path) -> None:
    decision = check_path(kind, target, root)
    if not decision.allowed:
        _wait_for(decision)


def require_command(command: str, root: Path, purpose: str = "", folder: Path | None = None) -> None:
    """Return when it may run, or raise `Denied`. ``folder`` is where it will run."""
    agreed: wipes.Wipe | None = None
    # Read again after a yes. The list may have come from a script, the question can wait fifteen
    # minutes, and the yes was to the list that was on screen.
    while (wipe := _wipe_in(command, root, folder)) is not None and wipe != agreed:
        _wait_for(_refuse_wipe(command, wipe))
        agreed = wipe
    if agreed is not None:
        return  # They were shown the whole command, so nothing in it is left to ask about.
    decision = _check_ordinary(command, root, purpose)
    if not decision.allowed:
        _wait_for(decision)


def release_waiting(conversation_id: str = "") -> None:
    """Stop waiting on open requests, without allowing any. Called when a turn is stopped — a turn
    parked on a permission is not reading the stop switch.

    Only that conversation's, when one is named. It used to be every request in the app, which was
    harmless with one turn running and is not with a tree of agents: stopping any one of them
    denied whatever the others were waiting on.
    """
    with _state:
        waiting = [
            request
            for request in _pending.values()
            if not conversation_id or request.conversation in ("", conversation_id)
        ]
        for request in waiting:
            _remember_verdict(request.id, False)
    # Woken outside the lock: each `set()` releases a thread that will immediately want it.
    for request in waiting:
        request.settled.set()
    if waiting:
        changes.publish("permission")


# --------------------------------------------------------------------------- #
# Answering
# --------------------------------------------------------------------------- #


def pending() -> list[dict]:
    with _state:
        return [request.public() for request in _pending.values()]


def approve(request_id: str, scope: str = "session") -> dict:
    """Allow a pending request. ``once``/``session`` last until restart; ``always`` persists.

    A wipe is allowed the once, whatever ``scope`` says: a tray menu or a script written before
    there were any can still send ``always``.

    Taking the request out of `_pending` and recording the verdict happen together, so two
    approvals of the same id cannot both succeed — the second finds nothing and raises, which
    is what the interface already expects.
    """
    with _state:
        request = _pending.pop(request_id, None)
        if request is None:
            raise KeyError(request_id)
        if not request.items:
            signature = _signature(request)
            if scope == "always":
                _remember_always(signature)
            _session_grants.add(signature)
        _remember_verdict(request.id, True)
    # Outside: waking the waiter hands it a thread that wants this lock immediately.
    request.settled.set()
    # And the card goes. Hearing when one opens but not when it closes leaves a dialog on screen
    # for something that has already been allowed.
    changes.publish("permission")
    return request.public()


def deny(request_id: str) -> dict:
    with _state:
        request = _pending.pop(request_id, None)
        if request is None:
            raise KeyError(request_id)
        _remember_verdict(request.id, False)
    request.settled.set()
    changes.publish("permission")
    return request.public()


def revoke_all() -> None:
    path, store = _store()
    store.update_settings(path, {GRANTS_KEY: ""})
    forget_settings()
    with _state:
        _session_grants.clear()
    changes.publish("permission")


def revoke(signature: str) -> bool:
    """Take back one standing permission. False if it was not there.

    All-or-nothing was the only option, and that is not how anyone actually feels about
    these: you want to keep "he may read my Documents" and drop the one folder you
    approved in a hurry last week. Forcing the choice between all of them and none of
    them means people keep the ones they would rather not.
    """
    wanted = str(signature or "").strip()
    if not wanted:
        return False
    remaining = always_grants()
    found = wanted in remaining
    if found:
        remaining.discard(wanted)
        path, store = _store()
        store.update_settings(path, {GRANTS_KEY: "\n".join(sorted(remaining))})
        forget_settings()
    # A grant can be standing, session-only, or both; dropping it should mean dropping it.
    with _state:
        if wanted in _session_grants:
            _session_grants.discard(wanted)
            found = True
    if found:
        changes.publish("permission")
    return found


def _signature(request: Request) -> str:
    """What approving this request grants.

    The check that raised it already worked this out — see `Request.signature`. The fallback is
    for a request built without one, which only a test does.
    """
    if request.signature:
        return request.signature
    return (
        f"path:{request.what}" if request.kind != "command" else f"cmd:{request.why.split('involves ')[-1]}"
    )


# --------------------------------------------------------------------------- #


def _resolve(target: Path) -> Path:
    """Settle ``..`` and symlinks before comparing, never after."""
    try:
        return Path(target).expanduser().resolve()
    except OSError:
        return Path(target).expanduser()


def _inside(resolved: Path, root: Path) -> bool:
    try:
        return resolved.is_relative_to(_resolve(root))
    except ValueError:
        return False


def _is_sensitive(resolved: Path) -> bool:
    home = Path.home().resolve()
    return any(_inside(resolved, home / name) for name in _SENSITIVE_DIRS)


def _session_snapshot() -> list[str]:
    """The session grants, copied under the lock so the caller cannot iterate a live set."""
    with _state:
        return sorted(_session_grants)


def snapshot() -> dict:
    """Everything the interface needs to show the current stance."""
    return {
        "mode": str(mode()),
        "modes": [str(one) for one in Mode],
        "pending": pending(),
        "grants": sorted(always_grants()),
        "sessionGrants": _session_snapshot(),
    }


#: Linked project folders, cached. `check_path` runs on every file operation and every path
#: in every destructive command, so a database query per call would put SQLite in the hot
#: path of ordinary work. Linking happens by hand, a few times a day at most, so a short
#: window of staleness costs nothing — and `forget_linked_projects` closes it the moment
#: something actually changes.
_linked: tuple[float, tuple[Path, ...]] | None = None
_LINKED_TTL = 5.0


def forget_linked_projects() -> None:
    """Drop the cache. Called when a project's folder or status changes."""
    global _linked
    with _state:
        _linked = None


def linked_project_roots() -> tuple[Path, ...]:
    """The folders he may treat as his own because a project points at them.

    Public because permission is not the only question a caller has about these folders.
    `paths.display` needs them too: a path inside one has somewhere to be relative *to*, and
    the absence of that knowledge in the formatting layer is what made `glob` fail 61% of the
    time outside his own folder while the permission layer was happily letting it run.
    """
    global _linked
    now = time.monotonic()
    with _state:
        if _linked is not None and now - _linked[0] < _LINKED_TTL:
            return _linked[1]
    roots: list[Path] = []
    try:
        from kith.infra.db import repositories as repo
        from kith.settings import AGENT_DB_PATH

        for directory in repo.projects.linked_directories(AGENT_DB_PATH):
            try:
                roots.append(_resolve(Path(directory)))
            except OSError:
                continue
    except Exception:
        # Imported by nearly everything and consulted on every write: a permission check
        # must not fail because a lookup did. No linked folders is the safe answer.
        roots = []
    # Filled under the lock, but the lookup above is not: it opens the database, and holding a
    # gate's lock across that would serialise every file operation behind one query. Two threads
    # arriving together do the read twice and agree on the answer, which costs a query and
    # cannot be wrong — where a lock held across the I/O could stall a whole round.
    with _state:
        _linked = (now, tuple(roots))
        return _linked[1]


def _inside_linked_project(resolved: Path) -> bool:
    return any(_inside(resolved, root) for root in linked_project_roots())


def in_his_folders(target: Path, root: Path) -> bool:
    """Is this in the workspace, a project's folder, or the copy this agent works in?

    Narrower than being allowed to read it, and for what reading alone should not decide: a page is
    code, and showing one from anywhere on the disk would run it beside whatever else is there."""
    resolved = _resolve(target)
    return _inside(resolved, root) or _inside_linked_project(resolved) or _inside_pinned_worktree(resolved)


def _inside_pinned_worktree(resolved: Path) -> bool:
    """Is this inside the worktree an agent's turn is pinned to?

    Kept apart from :func:`_inside_linked_project` rather than folded into it, because two
    things that both mean "he may write here" are still two things. A linked project is a
    standing grant a person made in the interface and can take back there; this is a grant
    that exists for the length of one `contextvars` scope, over a folder the code created
    itself for the agent running in it.

    **Why an agent needs one at all.** A worktree is not the linked folder, so without this
    every write an agent makes lands here as an anonymous out-of-folder path and raises a
    prompt about a folder under Kith's own data that the person has never seen — for every file
    of every agent.

    The grant is narrower than the one above it, not wider. It covers one directory, for as long
    as the turn is pinned there, and the sensitivity check in `check_path` is applied before this
    is consulted — so a worktree that somehow contains a credential file is still gated on it.
    """
    pinned = session_context.isolated_copy()
    if not pinned:
        return False
    try:
        return _inside(resolved, _resolve(Path(pinned)))
    except OSError:
        # Same posture as `linked_project_roots`: a permission check must not fail because a
        # path lookup did, and "not in the worktree" is the answer that gates rather than grants.
        return False

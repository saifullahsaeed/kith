"""His own folder *inside* someone's project, so the work survives being handed over.

In `infra/` because that is what it is: paths and files on a disk. It imports nothing from
kith at all — it never did — and sat in `services/` only because the first thing to need it
was a service. `infra/db/repositories/tasks.py` reaching up for it was one of the tree's
upward edges, and the whole fix was noticing which folder it belonged in.

Everything he produces about a project used to land in one of two wrong places. Before
`base_dir` was fixed it went to `~/Kith/work/` — his private scratch space, invisible to
anyone who cloned the repository, which is how a real project ended up with a memory file
whose own references (`work/srs-review.md`) pointed at nothing a second person could reach.
After that fix it went to the project *root*, which is worse in a different way: his
screenshots and review notes sitting beside somebody's `src/`.

So: `<project>/.kith/`. One folder, obviously his, that commits with the repository. Another
person's Kith clones the repo and finds the memory and the working notes already
there — which is the whole point, and is why `.kith/` is *not* in the gitignore any more.

    .kith/
      memory.md          what he knows about this project        (committed)
      references.md      what this project points at             (committed)
      README.md          what this folder is, for a human        (committed)
      work/notes.md      working files, findings, drafts         (committed)
      scratch/shot.png   screenshots and throwaways              (ignored)
      .gitignore         what must never be committed            (committed)

It also held a readable brief per board task (`tasks/`), mirrored on every change, until the
board went on 2026-12-06. Nothing writes there any more; briefs already committed are the
project's to keep or delete.
"""

from __future__ import annotations

from pathlib import Path

#: The folder inside a project that belongs to him.
KITH_DIR = ".kith"

#: What lives where. `scratch` is the only one the gitignore excludes: it is screenshots, and
#: PNGs in a git history are pure weight.
WORK = "work"
SCRATCH = "scratch"

README = """\
# .kith

This folder belongs to Kith — an AI that has been working on this project. It is committed
on purpose: clone the repository and it comes with you, so a later session (or somebody
else's Kith) can pick up where this one left off instead of starting from nothing.

- **memory.md** — what has been learned about this project. Read every time he works here,
  so it is deliberately short. Anything under "Working here" is a standing instruction.
- **references.md** — what this project points at: the brief, the spec, the standard, the
  staging URL. What he was *given*, as opposed to what he worked out. Also read every time,
  so it is a line each and not a copy of the thing.
- **work/** — working files. Findings, drafts, reviews, notes-to-self mid-job.
- **scratch/** — screenshots and throwaways. Gitignored; nothing here is meant to last.

It is all plain text and safe to read, edit or delete. Deleting `memory.md` costs the
project's accumulated knowledge, not its code.
"""


#: What must never leave the machine, written where the folder it governs can be read.
#:
#: This existed only as a sentence until now. The README above has always told the reader
#: "**scratch/** — screenshots and throwaways. Gitignored", and nothing anywhere wrote a
#: gitignore, so the promise was decoration. Checked against a real project: four scripts from
#: `.kith/scratch/` are committed. They turned out to be clean, which was luck and not design —
#: `tools/computer.py` instructs him to put scripts that touch "a system, someone's account"
#: into exactly that folder, so it is the one directory here guaranteed to meet credentials.
#:
#: A denylist, not an allowlist, and deliberately: the whole point of `.kith/` is that a second
#: person clones the repository and finds the work already there, so anything new he writes has
#: to be shared by default. An allowlist would silently drop the next kind of file somebody
#: invents, and nobody would notice until they needed it.
#:
#: The credential patterns are shape-based for the same reason `domain/secrets` is: a file
#: called `notes.md` can hold a key and a file called `config.example` usually does not, but
#: `.env` and `id_rsa` are what they say they are, and blocking them costs nothing.
GITIGNORE = """\
# Written by Kith. This folder is committed on purpose — see README.md — so this
# says what must NOT be, rather than what may.

# Throwaways. Screenshots, one-off scripts, anything run once and forgotten. He is told
# to put scripts that touch a system or an account here, so this line is load-bearing.
scratch/

# Credentials, by shape rather than by name.
*.env
.env*
*.key
*.pem
*.p12
*.pfx
id_rsa*
*credentials*
*secret*

# Transcripts, if one is ever written here. They carry whole tool results verbatim —
# measured on this machine: 143 plaintext copies of one API key across two of them.
conversations/
offload/
"""


def kith_dir(project_dir: str | Path) -> Path:
    return Path(project_dir) / KITH_DIR


def ensure(project_dir: str | Path) -> Path:
    """Make the folder and its README. Returns the folder.

    The README is for the person who finds `.kith/` in a diff and wonders what it is. A
    committed folder nobody can explain is a folder somebody deletes.
    """
    here = kith_dir(project_dir)
    here.mkdir(parents=True, exist_ok=True)
    readme = here / "README.md"
    if not readme.exists():
        readme.write_text(README)
    rules = here / ".gitignore"
    if not rules.exists():
        rules.write_text(GITIGNORE)
    return here


def neutered_by(project_dir: str | Path) -> str:
    """The rule in the project's own .gitignore that stops the one above from being read.

    Git does not descend into an ignored directory, so a root-level `.kith/` makes everything
    in `GITIGNORE` dead letter — including the line protecting `scratch/`. And the failure is
    not that nothing is committed: rules only apply to files git is not already tracking, so a
    project that added `.kith/` *after* the folder existed keeps committing all of it while
    reading as though it commits none. That is the live state of one project here — the rule is
    on line 27 and 102 files are tracked past it.

    Reported rather than repaired. The root gitignore is the person's file, deleting a line from
    it changes what their repository does, and a folder called `.kith` that edits their ignore
    rules on its own is exactly the behaviour that gets a folder called `.kith` deleted.
    """
    root = Path(project_dir) / ".gitignore"
    try:
        lines = root.read_text().splitlines()
    except OSError:
        return ""
    for line in lines:
        rule = line.split("#", 1)[0].strip().rstrip("/")
        if rule.lstrip("/") == KITH_DIR:
            return line.strip()
    return ""


def folder_for(project_dir: str | Path, kind: str) -> Path:
    """One of `work`, `scratch`, created on demand."""
    if kind not in (WORK, SCRATCH):
        raise ValueError(f"unknown kind {kind!r}")
    here = ensure(project_dir) / kind
    here.mkdir(parents=True, exist_ok=True)
    return here

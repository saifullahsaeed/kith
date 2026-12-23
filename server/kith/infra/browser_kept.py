"""What the browser keeps in a project: checks that run again by name, and pictures of a page to hold
the next one to.

Both are files in the project's own `.kith` folder, through the same permission-checked reads and
writes as any file he makes, so an agent that may only read can use them and leave none.

- **A check** is a script that passed, in `.kith/checks`, as text a person can read and change. It is
  committed with the code it is about, so whoever clones the project has it.
- **A picture** is in `.kith/scratch/baselines`, which is not committed: it is a picture of one
  machine's fonts and one display's sharpness, wrong on another. A fresh clone keeps its own the first
  time each is asked for.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

CHECKS = ".kith/checks"
PICTURES = ".kith/scratch/baselines"
#: The most checks a project's folder is read for.
MAX_CHECKS = 100

_STARTS = "# starts at "
_KEPT = "# kept "


@dataclass(frozen=True)
class Check:
    name: str
    #: The page it is run from, when the script does not open one itself.
    starts: str
    #: The script, with the lines above it left blank, so that a line said to have failed is that line
    #: of the file.
    source: str
    path: str


def slug(name: str) -> str:
    """A file's name for what somebody called it, in whatever language they called it that."""
    return re.sub(r"[\W_]+", "-", name.strip().lower()).strip("-")[:60].rstrip("-")


# --------------------------------------------------------------------------- checks


def keep_check(name: str, source: str, starts: str) -> str:
    """Write a script that passed as a check, and return where it is. Raises what the write raises."""
    from kith.infra import workspace

    path = f"{CHECKS}/{slug(name)}.check"
    called = " ".join(name.split())
    head = [f"# {called}", *([f"{_STARTS}{starts}"] if starts else []), f"{_KEPT}{date.today().isoformat()}"]
    workspace.write_file(path, "\n".join([*head, "", source.strip(), ""]))
    return path


def check(name: str) -> Check | None:
    from kith.infra import workspace

    path = f"{CHECKS}/{slug(name)}.check"
    if not slug(name) or not Path(workspace.resolve(path)).is_file():
        return None
    return _read(path)


def checks() -> list[Check]:
    from kith.infra import workspace

    folder = Path(workspace.resolve(CHECKS))
    if not folder.is_dir():
        return []
    names = sorted(one.name for one in folder.glob("*.check") if one.is_file())
    return [_read(f"{CHECKS}/{one}") for one in names[:MAX_CHECKS]]


def _read(path: str) -> Check:
    from kith.infra import workspace

    lines = workspace.read_raw(path).splitlines()
    name, starts, body = Path(path).stem, "", 0
    for line in lines[:3]:
        if line.startswith(_STARTS):
            starts = line.removeprefix(_STARTS).strip()
        elif body == 0 and line.startswith("# "):
            name = line.removeprefix("# ").strip()
        elif not line.startswith(_KEPT):
            break
        body += 1
    return Check(name, starts, "\n".join([*[""] * body, *lines[body:]]), path)


# --------------------------------------------------------------------------- pictures


def pictures(name: str) -> dict[str, str]:
    """Every picture kept under this name, by its size and the display's sharpness: "1280x800@2x"."""
    from kith.infra import permissions, workspace

    folder = Path(workspace.resolve(PICTURES))
    if not folder.is_dir():
        return {}
    permissions.require_path("read", folder, workspace.root())
    size = re.compile(re.escape(slug(name)) + r"-(\d+x\d+@[\d.]+x)\.png")
    found = {}
    for one in sorted(folder.glob("*.png")):
        named = size.fullmatch(one.name)
        if named:
            found[named[1]] = base64.b64encode(one.read_bytes()).decode()
    return found


def keep_picture(name: str, key: str, png: str) -> str:
    """Write a page's picture as the one to hold later ones to. Raises what the write raises."""
    from kith.infra import project_files, workspace

    if not re.fullmatch(r"\d+x\d+@[\d.]+x", key):
        raise ValueError(f"{key} is not a size")
    path = f"{PICTURES}/{slug(name)}-{key}.png"
    workspace.write_bytes(path, base64.b64decode(png))
    # After the write, so a folder nothing may be written to is not given a README either.
    project_files.ensure(workspace.base_dir())
    return path

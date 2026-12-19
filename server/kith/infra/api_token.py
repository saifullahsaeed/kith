"""The API token on disk: read it, or create it 0600 if there is none.

The token is the API's secret (`kith.api.auth` explains why it exists and why it persists), and
it is also the key that signs canvas frame tickets (`services.canvas_frames`), which is why the
file handling lives here rather than in `api/`: a service may not import an adapter, and a
ticket key held in a module global would not survive the module reloading. Reading the file at
call time does, and so does a server restart, because the token persists.

`auth.token` keeps the process cache; this module keeps none.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

#: Beside the databases on purpose; see `kith.api.auth`.
FILENAME = "api.token"


def read_or_create(data_dir: Path) -> str:
    """The token in `data_dir`, created on first use.

    Written with 0600 *before* anything goes in it: creating a world-readable file and then
    chmod'ing it leaves a window where the secret is readable, which is the whole thing this is
    for. An empty file is replaced rather than honoured, because an empty token would compare
    equal to an empty header.
    """
    path = Path(data_dir) / FILENAME
    if path.is_file():
        existing = path.read_text().strip()
        if existing:
            return existing
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = secrets.token_urlsafe(32)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w") as file:
        file.write(fresh)
    return fresh

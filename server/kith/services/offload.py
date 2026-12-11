"""Spilling an aged-out tool result to a file instead of throwing its tail away.

A long research turn evicts old tool results to stay inside the context window. Truncating
each to a stub is cheap but lossy: the model, needing the part that was cut, re-runs the
tool and pays for the same output a second time. Writing the whole result to a file it can
``read_file`` keeps it one round away instead of gone — the pattern the field converged on
(Anthropic's context-editing clears tool results to disk; Cursor writes long tool output to
files the agent re-reads).

**Where.** Inside the workspace, under a hidden ``.kith/offload/<conversation>``. Inside the
root a read is never gated (see ``permissions.check_path``), so the model can fetch a spilled
result without a prompt in any mode; ``.kith`` keeps it out of the file browser and out of
git. Outside the root — the databases' ``DATA_DIR`` — a read would prompt, which defeats the
point.

**Lifecycle.** Kept a week — OpenCode keeps tool output as long — and pruned when any turn starts,
across every conversation's folder, so a chat nobody opens again is cleaned up too. It used to be
cleared at the start of the chat's next turn, on the grounds that a past turn's tool results never
re-enter the prompt; they do now (`conversations.full_messages` replays them), and the path a
result names has to still be there when it does. Git never sees it: `.kith/.gitignore` lists it.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from kith.infra import workspace


def _dir(conversation_id: str) -> Path:
    """Where one conversation's spilled results live. Hidden, inside the workspace.

    ``configured_root`` rather than ``root`` so merely locating the folder — which ``prune``
    does every turn — never creates the workspace as a side effect. Only ``save`` makes
    directories, and only when there is actually something to spill.
    """
    name = conversation_id or "loose"
    return workspace.configured_root() / workspace.INTERNAL_DIR / "offload" / name


def save(conversation_id: str, name: str, content: str) -> str:
    """Write one aged-out result and return the absolute path to read it back.

    Named by a hash of its content, so re-offloading the same result is idempotent and the
    stub that points at it stays byte-stable across rounds — which matters, because a moving
    path would invalidate the prompt cache the compaction is protecting.

    Returns "" if the write fails: the caller falls back to a plain trim, which is a worse
    stub but never a broken turn.
    """
    place = _dir(conversation_id)
    digest = hashlib.sha1(content.encode("utf-8", "replace")).hexdigest()[:8]
    safe = "".join(c for c in (name or "tool") if c.isalnum() or c in "-_") or "tool"
    path = place / f"{safe}-{digest}.txt"
    try:
        place.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError:
        return ""
    return str(path)


#: How long a saved output is kept.
KEEP_SECONDS = 7 * 24 * 3600


def prune(now: float | None = None) -> None:
    """Remove every saved output older than `KEEP_SECONDS`, in every conversation's folder.

    Best-effort: never fatal to a turn. Empty folders go with their last file.
    """
    cutoff = (time.time() if now is None else now) - KEEP_SECONDS
    top = _dir("").parent
    try:
        folders = [one for one in top.iterdir() if one.is_dir()]
    except OSError:
        return
    for folder in folders:
        try:
            for saved in folder.iterdir():
                if saved.is_file() and saved.stat().st_mtime < cutoff:
                    saved.unlink()
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            continue

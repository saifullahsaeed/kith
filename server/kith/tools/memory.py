"""Memory: one tool — remember, recall, forget, and moving a memory between core and recall."""

from __future__ import annotations

from pathlib import Path

from kith.domain.enums import MEMORY_LEVELS
from kith.infra.db import repositories as repo
from kith.services import embeddings, project_binding, remembering
from kith.tools import actions
from kith.tools.params import INT, STR
from kith.tools.registry import tool


def remember(path: Path, args: dict):
    # Asked before anything is written, because every one of these is cheaper to refuse than to
    # undo: a snapshot goes stale on its own, a duplicate has to be told apart from the original
    # by hand, and a `core` memory is in every prompt until somebody notices.
    level = args.get("level") or "recall"
    content = args["content"]
    refusal = remembering.refuse(path, content, level)
    if refusal is not None:
        return refusal
    # Scoped by what the memory is *about*, not only by where the chat is bound. The binding was
    # the whole signal, so a fact settled in a quick unbound chat about one project became global
    # and joined every chat's pool — a 2,374-char design-system memory did exactly that, in every
    # prompt of every chat, until it was rescoped by hand. `scope_for` reads the content: a note
    # that names a project or points at its folder goes there even against the binding, the
    # binding stays the strong default otherwise, and the model can override outright with `scope`.
    #
    # The content is embedded once, here, and the vector is reused for both the scoping decision
    # and storage rather than embedded twice.
    vector = embeddings.embed(content)
    bound = project_binding.bound_project(path)
    scope = remembering.scope_for(path, content, bound, args.get("scope") or "", content_vector=vector)
    made = repo.memories.add_memory(
        path,
        content,
        args.get("tags"),
        args.get("importance") or 0,
        level,
        embedding=vector,
        project_id=scope.project_id,
    )
    # The result says where it went and how to move it — a silent choice the model cannot see is a
    # choice it cannot correct, which is how #95 stayed wrongly scoped in every prompt for a day.
    made["scope"] = {
        "project_id": scope.project_id,
        "note": scope.why,
        "to_change": (
            "It rides in this project's chats; any chat can still `memory` recall it. To move it: "
            "set scope='global' to keep it everywhere, or scope=<project id> to file it elsewhere."
            if scope.project_id is not None
            else "It is global — it rides in every chat. To tie it to a project, set scope=<project id>."
        ),
    }
    return made


def recall(path: Path, args: dict):
    return embeddings.recall(path, args["query"], args.get("limit") or 20)


def forget(path: Path, args: dict):
    return {"forgotten": repo.memories.delete_memory(path, args["id"])}


def set_memory_level(path: Path, args: dict):
    return repo.memories.set_memory_level(path, args["id"], args["level"])


_ACTIONS = {
    "remember": (remember, ("content",)),
    "recall": (recall, ("query",)),
    "forget": (forget, ("id",)),
    "set_level": (set_memory_level, ("id", "level")),
}
actions.MERGED.add("memory")


@tool(
    "memory",
    (
        "Your memory across conversations. `remember` keeps a fact that stays true — a "
        "preference, a decision and why, what something is for; not what is in hand (that is "
        "`tasks`) and not a narration of your day — both are refused. Level 'core' rides in every "
        "prompt; 'recall' (default) surfaces when relevant. `recall` searches it; `forget` "
        "deletes one; `set_level` moves one between core and recall."
    ),
    {
        "action": actions.action(_ACTIONS, "What to do."),
        "content": {**STR, "description": "remember: the fact."},
        "level": {**STR, "enum": list(MEMORY_LEVELS), "description": "remember / set_level: core or recall."},
        "scope": {
            **STR,
            "description": "remember: 'global', 'project', or a project id. Left out, it is decided from "
            "what the fact is about.",
        },
        "tags": {"type": "array", "items": STR, "description": "remember: optional labels."},
        "importance": {**INT, "description": "remember: 0-10."},
        "query": {**STR, "description": "recall: what to look for."},
        "limit": {**INT, "description": "recall: how many."},
        "id": {**INT, "description": "forget / set_level: the memory."},
    },
    required=("action",),
)
def memory(path: Path, args: dict):
    return actions.dispatch("memory", path, args, _ACTIONS)

"""Conversations: list them, read one, resume one, rename, remove."""

from __future__ import annotations

from flask import jsonify, request

from kith.api.blueprint import api
from kith.engine.run.terminals import terminals
from kith.infra.db import repositories as repo
from kith.services import agents, conversations
from kith.settings import AGENT_DB_PATH


@api.get("/conversations")
@api.doc(summary="Recent conversations", description="Newest first, for the history list.")
def list_conversations():
    try:
        limit = min(500, max(1, int(request.args.get("limit", 50))))
    except (TypeError, ValueError):
        limit = 50
    return jsonify(
        {
            # The person's chats. Agents are reached through the chat that started them —
            # `GET /conversations/<id>/agents` — rather than crowding this list.
            "conversations": conversations.recent(AGENT_DB_PATH, limit, chats_only=True),
            "storage": conversations.storage(),
        }
    )


@api.post("/conversations")
@api.doc(summary="Start a conversation")
def create_conversation():
    payload = request.get_json(silent=True) or {}
    return jsonify(conversations.start(AGENT_DB_PATH, str(payload.get("firstMessage") or "")))


@api.get("/conversations/search")
@api.doc(
    summary="Search everything either of you said",
    description=(
        "Across every transcript, newest first, one hit per conversation with a snippet. "
        "Only actual speech — reasoning, tool calls and token counts are in the files too "
        "and matching those would answer a question about a conversation with a stack trace."
    ),
)
def search_conversations():
    query = request.args.get("q") or ""
    try:
        limit = max(1, min(100, int(request.args.get("limit") or 40)))
    except ValueError:
        limit = 40
    return jsonify({"query": query, "hits": conversations.search(AGENT_DB_PATH, query, limit)})


@api.get("/conversations/<conversation_id>")
@api.doc(
    summary="One conversation",
    description=(
        "Its metadata, the messages in the shape /api/chat wants back, and the raw "
        "transcript entries — tool calls and token counts included, so a resumed "
        "conversation can be shown as it happened rather than as a list of paragraphs."
    ),
)
def read_conversation(conversation_id: str):
    try:
        meta = conversations.get(AGENT_DB_PATH, conversation_id)
    except KeyError:
        return jsonify({"error": f"no conversation {conversation_id}"}), 404
    # Bad numbers fall back rather than 400. There is one caller and a mistyped query string
    # should show you the conversation, not an error page in place of it.
    try:
        turns = int(request.args.get("turns", conversations.PAGE))
    except (TypeError, ValueError):
        turns = conversations.PAGE
    try:
        raw = request.args.get("before")
        before = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        before = None
    window = conversations.timeline_window(conversation_id, turns=turns, before=before)
    return jsonify(
        {
            **meta,
            # `meta["messages"]` is a *count*, and this used to overwrite it with a *list* —
            # the same key meaning two different types depending on which endpoint you
            # asked. The count was silently lost here, and a client that read it off the
            # detail got an array where the listing gives a number. The turns keep the name
            # (every caller already reads it) and the count keeps its meaning under one that
            # says what it is.
            "messageCount": meta.get("messages", 0),
            # What the interface renders: the turn's actual shape, not a paragraph of it.
            #
            # **A page of it, and the default is a page.** This shipped the whole timeline —
            # 22.83 MB on the largest real conversation, of which the interface rendered the
            # last 1.06 MB and held the rest in React state to slice locally. The window is the
            # same forty turns it always was; it just happens before the wire now.
            #
            # The default is deliberately not "everything, unless you ask": there is one caller,
            # and an endpoint whose default ships a conversation grows this back the first time
            # somebody writes a second one without reading the query string. `?turns=0` is how
            # anything that genuinely needs all of it says so.
            "timeline": window["turns"],
            "turnCount": window["total"],
            # Where this page starts in the whole, which is also what to pass as `before` to get
            # the page before it. An offset the client computes is an off-by-one waiting to
            # happen at exactly the boundary nobody looks at.
            "windowStart": window["start"],
            "hasMore": window["hasMore"],
            # `messages` and `entries` used to ride along here and both are gone.
            #
            # They were the same conversation a second and third time — `messages` the flattened
            # prose view, `entries` the entire raw transcript — and nothing read either. On a real
            # 473-turn conversation the response was 48.1 MB, of which 25.6 MB (53%) was those two
            # fields, downloaded and JSON-parsed by the browser before a single message rendered.
            # The client's own `ConversationDetail` type never even declared `entries`.
            #
            # Both are still reachable if something ever needs them: `conversations.messages()` is
            # what /api/chat is handed anyway, and the raw transcript is a file on disk. Sending
            # them by default was paying for every caller's worst case on every open.
        }
    )


@api.patch("/conversations/<conversation_id>")
@api.doc(summary="Rename a conversation")
def rename_conversation(conversation_id: str):
    payload = request.get_json(silent=True) or {}
    title = str(payload.get("title") or "").strip()
    if not title:
        return jsonify({"error": "a title is required"}), 400
    try:
        return jsonify(conversations.rename(AGENT_DB_PATH, conversation_id, title))
    except KeyError:
        return jsonify({"error": f"no conversation {conversation_id}"}), 404


@api.put("/conversations/<conversation_id>/project")
@api.doc(
    summary="What this session is working on",
    description=(
        "Bind the conversation to a project — the first time only. This is what decides "
        "which project's `.kith/memory.md` he is shown here, and which tasks he advances "
        "when this session is left working — so two sessions on two projects stay out of "
        "each other's way. Once set it holds for the rest of the conversation's life; "
        "start a new conversation for a different project rather than moving this one."
    ),
)
def set_conversation_project(conversation_id: str):
    payload = request.get_json(silent=True) or {}
    raw = payload.get("projectId")
    try:
        project_id = int(raw) if raw not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        return jsonify({"error": "projectId must be a number, or null to unbind"}), 400
    if project_id is not None and repo.projects.get_project(AGENT_DB_PATH, project_id) is None:
        return jsonify({"error": f"there is no project #{project_id}"}), 404
    try:
        return jsonify(conversations.set_project(AGENT_DB_PATH, conversation_id, project_id))
    except KeyError:
        return jsonify({"error": f"no conversation {conversation_id}"}), 404
    except conversations.ProjectLocked:
        bound = repo.conversations.project_of(AGENT_DB_PATH, conversation_id)
        return jsonify(
            {
                "error": f"this conversation is already working on project #{bound} and "
                "cannot be moved — start a new conversation for something else"
            }
        ), 409


@api.delete("/conversations/<conversation_id>")
@api.doc(
    summary="Remove a conversation from the list",
    description=(
        "The transcript file stays on disk unless `purge=true`. Tidying a sidebar and "
        "destroying the only record of an afternoon's work should not be the same click."
    ),
)
def delete_conversation(conversation_id: str):
    purge = str(request.args.get("purge", "")).lower() in ("1", "true", "yes")
    agents.forget(conversation_id)
    # A shell in a chat that is gone is one nobody can get back to.
    terminals.close_all_of(conversation_id)
    conversations.delete(AGENT_DB_PATH, conversation_id, keep_file=not purge)
    return jsonify({"ok": True, "purged": purge})

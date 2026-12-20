"""Browsing the files he has written."""

from __future__ import annotations

from pathlib import Path

from flask import jsonify, request, send_file

from kith.api.blueprint import api
from kith.infra import default_app, permissions
from kith.infra import workspace as sandbox
from kith.infra.db import repositories as repo
from kith.services import handoff, uploads, workspace_search
from kith.settings import AGENT_DB_PATH


def _anchor(path: str, project_id: str | None) -> str:
    """A relative path, anchored to a specific project's folder rather than guessed at.

    `resolve()` anchors a relative path to the *active session's* linked project — which
    a plain GET from the interface has none of, so it fell back to the global workspace
    root every time. That is invisible for anything he wrote directly into that root, and
    a flat "there's no <path>" for everything else: a task's deliverable, its plan doc,
    any relative path shown for a project with its own folder — all stored relative to the
    project that was live when he wrote them, none of it re-derivable from the path alone.

    The interface already knows which project a deliverable or a task's plan belongs to,
    so it is the one piece of context worth passing explicitly rather than assuming.
    Absolute paths and requests with no project id are returned unchanged — resolve() and
    the global root remain exactly as they were for everything else that reads through here.
    """
    if not project_id or Path(path).expanduser().is_absolute():
        return path
    folder = project_folder(project_id)
    return str(folder / path) if folder else path


def project_folder(project_id: str | int | None) -> Path | None:
    """The folder a project's relative paths live in, or None when it has none.

    Public because the canvas's ad-hoc ticket anchors an old turn's relative design paths by this
    same rule (`routes/canvas.py`), rather than by a second copy of it.
    """
    if project_id in (None, ""):
        return None
    try:
        project = repo.projects.get_project(AGENT_DB_PATH, int(project_id))
        directory = str((project or {}).get("directory") or "").strip()
        return Path(directory) if directory else None
    except Exception:
        # A path that cannot be resolved against its project is still a path. Falling through
        # to the one given is the honest answer, and better than refusing to show a file
        # because a lookup about *where* it lives went wrong.
        return None


def wanted(path: str, project_id: str | None) -> str:
    """The file the interface is actually asking for: anchored, then looked for.

    Public because the task page needs the same answer. A deliverable's path is resolved the same
    way whether it is being served, previewed, or merely measured — and the alternative was a
    second copy of the anchoring rule in `routes/tasks.py`, which is how two places come to
    disagree about where a file is.

    Two different questions, and they were run together as one. `_anchor` answers *relative to
    what* — a deliverable's path belongs to its project, not to whichever session is open.
    `locate` answers *where is it* — because the strings that reach these routes come out of
    his prose, and a name he wrote in a sentence is not a path anyone anchored anywhere.

    Only the three read-and-open routes use this. Rename, delete and folder-creation go
    through `_relative` and stay literal: searching for the file someone *meant* is a fine
    thing to do before showing it and an appalling thing to do before deleting it.
    """
    return sandbox.locate(_anchor(path, project_id))


@api.get("/workspace")
@api.doc(
    summary="Browse his workspace",
    description="One-level listing of Kith's sandbox files at ?path= (default his home).",
)
def workspace_list():
    path = request.args.get("path") or "."
    try:
        return jsonify({"path": path, "entries": sandbox.list_dir(path)})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@api.get("/workspace/file")
@api.doc(
    summary="Read a workspace file",
    description="The text content of one file in his sandbox (?path=), exactly as it is on disk.",
)
def workspace_file():
    path = request.args.get("path") or ""
    if not path:
        return jsonify({"error": "path required"}), 400
    try:
        path = wanted(path, request.args.get("projectId"))
        # read_raw, not read_file: the viewer wants the real file, not the
        # line-numbered window the model reads.
        return jsonify({"path": path, "content": sandbox.read_raw(path)})
    except Exception as exc:
        return jsonify(_refusal(exc)), 400


def _refusal(exc: Exception) -> dict[str, object]:
    """The error body, plus the matches when the failure was "several files answer to that name".

    The sentence already names them and the interface could split it back apart, but a list of
    paths reassembled from prose is a list of paths that breaks the first time one has a comma
    in it. `locate` knows them as paths; they travel as paths. See `WorkspaceError.candidates`.
    """
    body: dict[str, object] = {"error": str(exc)}
    candidates = getattr(exc, "candidates", None)
    if candidates:
        body["candidates"] = candidates
    return body


def resolution(path: str, project_id: str | None) -> dict[str, object]:
    """Whether this path names something, and what — one entry of the batch below.

    `openable` is the question the interface is really asking, and it is not "does this file
    exist": a name that matches several files is answerable too, by picking one, so it counts.
    Only a path that resolves to nothing at all is unopenable.
    """
    try:
        return {"path": wanted(path, project_id), "openable": True}
    except Exception as exc:
        candidates = getattr(exc, "candidates", None) or []
        return {"path": None, "openable": bool(candidates), "candidates": candidates}


#: How many paths one request may ask about. The whole batch shares one walk of his folders
#: (`one_look`), which costs ~25 ms once their listings are cached, so this is the line between
#: "a message's worth of mentions" and a request that ties up a worker. The interface caches
#: per path, so it is asked once either way.
_RESOLVE_LIMIT = 64


@api.post("/workspace/resolve")
@api.doc(
    summary="Which of these paths name a file",
    description=(
        "Answers {openable, path} for each path given, so the interface can tell a file "
        "mention from a string that merely looks like one *before* offering it as something "
        "to click. Body: {paths: [...], projectId?}."
    ),
)
def workspace_resolve():
    """Asked before a path in his prose is rendered as something you can click.

    The interface used to offer every path-shaped thing he wrote and find out on the click — see
    `lib/files.linkTarget`, which routes them here deliberately rather than to a browser that
    would resolve them against this origin. That trade was between two bad answers; this is the
    third one. A name that resolves to nothing is not a link, and a link that goes nowhere is
    the complaint this exists to answer.

    A batch rather than one call each because a single reply can mention a dozen files, and
    twelve round trips to draw one message is its own bug.
    """
    body = request.get_json(silent=True) or {}
    asked = body.get("paths")
    if not isinstance(asked, list):
        return jsonify({"error": "paths required"}), 400
    project_id = body.get("projectId")
    project = str(project_id) if project_id is not None else None
    seen: dict[str, object] = {}
    # One walk of his folders for the whole batch, however many of the names need a search.
    with sandbox.one_look():
        for item in asked[:_RESOLVE_LIMIT]:
            path = str(item or "").strip()
            if path and path not in seen:
                seen[path] = resolution(path, project)
    return jsonify({"resolved": seen})


@api.get("/workspace/raw")
@api.doc(
    summary="Serve a workspace file as itself",
    description=(
        "The bytes of one file at ?path=, with its own content type — so a picture or a "
        "PDF can be shown rather than decoded as text. Streamed, and answers range "
        "requests, which is how a PDF viewer reads a document."
    ),
)
def workspace_raw():
    path = request.args.get("path") or ""
    if not path:
        return jsonify({"error": "path required"}), 400
    try:
        target, kind = sandbox.media_file(wanted(path, request.args.get("projectId")))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    # conditional=True gives ETag/If-Modified-Since and Range handling for free.
    # download_name is set but as_attachment is not, so a save keeps the real name
    # while a view still renders in place.
    return send_file(target, mimetype=kind, conditional=True, download_name=target.name)


@api.post("/workspace/open")
@api.doc(
    summary="Open or reveal a file in another application",
    description=(
        "Opens the file with the machine's default application, or shows it in the file "
        "manager when {reveal: true}. Takes {path} for one of his files, or {hostPath} "
        "for an absolute path — which must be inside a folder Kith owns. Anything "
        "executable is revealed rather than run. Body: {path | hostPath, reveal?}."
    ),
)
def workspace_open():
    body = request.get_json(silent=True) or {}
    path = str(body.get("path") or "").strip()
    host_path = str(body.get("hostPath") or "").strip()
    reveal = bool(body.get("reveal"))
    if not path and not host_path:
        return jsonify({"error": "path or hostPath required"}), 400
    try:
        # One of his files, by workspace path: the common case, and the whole action in
        # a single request.
        if path:
            path = wanted(path, body.get("projectId"))
            return jsonify({"ok": True, **handoff.open_workspace_file(path, reveal=reveal).public()})
        # An absolute path — his databases, his persona folder, a transcript. Those are
        # not under his workspace, so they arrive already resolved.
        if reveal:
            handoff.reveal(Path(host_path))
        else:
            handoff.open_with_default_app(Path(host_path))
    except handoff.HandoffError as refused:
        return jsonify({"error": str(refused)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True})


@api.get("/workspace/opens-with")
@api.doc(
    summary="Which application would open this file",
    description=(
        "The name of the machine's handler for a file's type — 'Microsoft Excel', "
        "'Preview' — so a button can say what it will do. Resolved from the extension, "
        "so nothing is copied out of the sandbox to answer it. Null when unknown, or "
        "on a platform where this can't be determined."
    ),
)
def workspace_opens_with():
    name = request.args.get("path") or ""
    if not name:
        return jsonify({"error": "path required"}), 400
    return jsonify({"opensWith": default_app.for_filename(name)})


@api.post("/workspace/root")
@api.doc(
    summary="Change the folder he works in",
    description=(
        "Points him at a different folder. Nothing is moved — his existing work stays "
        "where it is. Refuses a folder broad enough to defeat the permission boundary, "
        "since he works unprompted inside whichever folder this is. Body: {path}."
    ),
)
def workspace_set_root():
    body = request.get_json(silent=True) or {}
    try:
        chosen = sandbox.set_root(str(body.get("path") or ""))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"path": str(chosen)})


@api.post("/workspace/folder")
@api.doc(
    summary="Create a folder",
    description="Makes a folder in his workspace, with any parent it needs. Body: {path}.",
)
def workspace_make_folder():
    return _mutate(lambda body: sandbox.make_dir(_relative(body.get("path"))))


@api.post("/workspace/rename")
@api.doc(
    summary="Rename or move",
    description=(
        "Renames a file or folder, or moves it elsewhere in his workspace. Refuses when "
        "something already has that name rather than replacing it. Body: {path, to}."
    ),
)
def workspace_rename():
    return _mutate(lambda body: sandbox.move(_relative(body.get("path")), _relative(body.get("to"))))


@api.put("/workspace/file")
@api.doc(
    summary="Save a workspace file",
    description=(
        "Overwrites one file in his workspace with the text given. Anchored to a project "
        "the same way reading is, so the same path reads and writes the same file — but "
        "never *searched* for, because guessing which file someone meant is fine before "
        "showing it and appalling before overwriting it. Body: {path, content, projectId?}."
    ),
)
def workspace_write():
    """The write the interface does, which is not the write he does.

    ``sandbox.write_file`` ends in ``permissions.require_path``, and a refusal there does not
    return — it *parks the thread* until somebody answers the prompt. That is right for him:
    he writes unprompted and a person deciding is the whole point of the gate. It is wrong
    here twice over. The person deciding is the one who just pressed save, so prompting them
    about their own click asks a question that has already been answered; and the thing being
    parked is an HTTP request, which would sit there until it timed out and look to the editor
    like a save that silently failed.

    So the same question is asked in the form that can be answered immediately. Inside his
    workspace or inside a folder linked to a project, ``check_path`` allows it outright and
    the write proceeds — which is every design there will ever be. Anywhere else it is a 403
    with a reason, rather than a request nobody is going to answer.
    """
    body = request.get_json(silent=True) or {}
    path = str(body.get("path") or "").strip()
    content = body.get("content")
    if not path:
        return jsonify({"error": "path required"}), 400
    if not isinstance(content, str):
        return jsonify({"error": "content must be text"}), 400

    target = Path(sandbox.resolve(_anchor(path, body.get("projectId"))))
    if not permissions.check_path("write", target, sandbox.root()).allowed:
        return jsonify({"error": "that file is outside the folders this editor can save into"}), 403

    try:
        sandbox.write_file(str(target), content)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "path": str(target)})


@api.delete("/workspace/file")
@api.doc(
    summary="Delete a file or folder",
    description=(
        "Deletes it, and everything inside if it's a folder. His home itself is refused. Body: {path}."
    ),
)
def workspace_delete():
    return _mutate(lambda body: sandbox.remove(_relative(body.get("path"))))


def _relative(raw: object) -> str:
    """A workspace-relative path, or a ValueError.

    Absolute paths and ``..`` are refused rather than repaired. An earlier version
    stripped slashes first and *then* looked for a leading one, so ``/etc/passwd``
    quietly became ``etc/passwd`` — harmless only because ``resolve()`` anchors
    relative paths at his home, which makes the guarantee an accident of another
    function rather than something this one enforces.
    """
    path = str(raw or "").strip()
    if not path:
        raise ValueError("path required")
    if path.startswith("/") or path.startswith("~"):
        raise ValueError("give a path inside his workspace, not an absolute one")
    parts = [part for part in Path(path).parts if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError("that path is outside his workspace")
    if not parts:
        # "." or "./" — his home. Deleting or renaming that is never the intent.
        raise ValueError("that's his workspace itself — pick something inside it")
    return "/".join(parts)


def _mutate(action):
    """Run one workspace change, turning any refusal into a 400 with its reason."""
    body = request.get_json(silent=True) or {}
    try:
        action(body)
    except ValueError as bad:
        return jsonify({"error": str(bad)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True})


def _flag(raw: object) -> bool:
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


@api.get("/workspace/search")
@api.doc(
    summary="Search his folder by name and by content",
    description=(
        "Files and folders whose name contains ?q=, then lines in files that contain it — "
        "case-insensitive substring, names first. Skips dependency and build folders, hidden "
        "ones unless ?hidden=1, binaries and files over 1 MB. Stops after ?limit= results "
        "(default 50) or about 1.5 seconds, and says so with `truncated`. ?path= narrows it "
        "to one folder inside his workspace."
    ),
)
def workspace_search_route():
    query = request.args.get("q") or ""
    try:
        limit = int(request.args.get("limit") or workspace_search.DEFAULT_LIMIT)
    except ValueError:
        return jsonify({"error": "limit must be a number"}), 400
    try:
        found = workspace_search.search(
            query,
            limit=limit,
            under=request.args.get("path") or ".",
            hidden=_flag(request.args.get("hidden")),
        )
    except workspace_search.SearchError as bad:
        return jsonify({"error": str(bad)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(
        {"query": query, "results": found.results, "truncated": found.truncated, "engine": found.engine}
    )


@api.post("/workspace/upload")
@api.doc(
    summary="Put a file from your machine into his folder",
    description=(
        "Multipart: the file as `file`, and `folder` — relative to his workspace, default its "
        "root. Refuses a name that is already taken with a 409 carrying the file that is there, "
        "unless `overwrite=1`. At most 200 MB per file."
    ),
)
def workspace_upload():
    """The Files screen's Upload button and its drop target, one file per request.

    One per request so each file has its own progress, its own answer and its own 409 — a batch
    would have to invent a partial-success shape for "three went in, the fourth was taken".
    """
    # Refused on the declared length before the body is parsed: werkzeug spools a multipart
    # body to disk as it reads it, so a check after `request.files` would come after the 2 GB
    # drop it exists to stop. The slack is the multipart framing around the bytes.
    declared = request.content_length
    if declared is not None and declared > uploads.MAX_UPLOAD_BYTES + 64 * 1024:
        limit = uploads.MAX_UPLOAD_BYTES // (1024 * 1024)
        return jsonify({"error": f"that file is over the {limit} MB limit for one file"}), 413
    sent = request.files.get("file")
    if sent is None:
        return jsonify({"error": "file required"}), 400
    folder = request.form.get("folder") or request.args.get("folder") or "."
    overwrite = _flag(request.form.get("overwrite") or request.args.get("overwrite"))
    try:
        saved = uploads.save(sent.stream, sent.filename, folder, overwrite=overwrite)
    except uploads.AlreadyThere as taken:
        return jsonify({"error": str(taken), "existing": taken.existing}), taken.status
    except uploads.UploadRefused as refused:
        return jsonify({"error": str(refused)}), refused.status
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, **saved})

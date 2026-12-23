"""Canvases: the list, one canvas's index and files, the window's own edits, and the frames.

Every route here carries the token like any other, except the frame route,
`GET /api/canvas/frame/<ticket>/<path>`, which is what an artboard's `<iframe src>` and
everything it then loads ask for. A frame is sandboxed without `allow-same-origin`, so its
requests carry no token and come from an opaque origin; the ticket in the URL is the whole gate
(see `services/canvas_frames.py`), and `auth.TICKET_GET_PREFIXES` is what lets it through.

The frame route answers under `canvas_policy`, whose sources name the ticket URL and never
`'self'`, so a frame can load its own files and nothing else on this origin.
"""

from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path

from flask import Response, jsonify, request, send_file

from kith import settings
from kith.api import auth
from kith.api.blueprint import api
from kith.api.routes import workspace as workspace_routes
from kith.domain import seal
from kith.infra import workspace as sandbox

# Called through the module, never `from … import`: a test reloads `canvas_frames` to stand in
# for a server restart, and a copied name would keep the old function.
from kith.services import canvas_frames, canvas_layout, canvas_links, canvas_watch, canvases

FRAME_PREFIX = "/api/canvas/frame/"

#: The window's own writes. Kith's go through the `canvas` tool.
PATCH_OPS = ("arrange", "notes", "tweak", "pages", "remove_note")

#: Set explicitly: every frame response is `nosniff`, which refuses a stylesheet or script whose
#: type is wrong, and the platform's tables do not all know fonts and the newer image types.
_TYPES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}

#: A host as it may appear in a policy: a name or an IP literal, and a port. Nothing that could
#: end a source or a directive.
_HOST = re.compile(r"(?:[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.?|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?")

MAX_ADHOC_FILES = 200


def _error(message: str, status: int):
    return jsonify({"error": message}), status


def _type(path: Path) -> str:
    return _TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _first(value: str | None) -> str:
    return (value or "").split(",")[0].strip()


def _origin() -> str | None:
    """The origin the frame sees, as `scheme://host/`, or None if the request's host is unusable.

    In dev the page comes from Vite on 8610, whose proxy rewrites `Host` to this server's
    (`changeOrigin`), so a policy built from `Host` would name 8611 and the frame's own files
    would be refused. With `xfwd` the proxy says what the browser asked for in
    `X-Forwarded-Host`, believed only when it names this machine (`auth.known_host_name`).
    """
    forwarded = _first(request.headers.get("X-Forwarded-Host"))
    if forwarded and _HOST.fullmatch(forwarded) and auth.known_host_name(forwarded):
        proto = _first(request.headers.get("X-Forwarded-Proto")).lower()
        return f"{proto if proto in ('http', 'https') else request.scheme}://{forwarded}/"
    host = request.host or ""
    if not _HOST.fullmatch(host):
        return None
    return f"{request.scheme}://{host}/"


def _sealed(response: Response, base: str, status: int | None = None) -> Response:
    response.headers["Content-Security-Policy"] = seal.canvas_policy(base)
    # Fonts and module scripts are CORS requests, and an opaque origin asks as `null`.
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if status is not None:
        response.status_code = status
    return response


def _not_found():
    response = jsonify({"error": "no such frame"})
    response.status_code = 404
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# ---------------------------------------------------------------------------------- tickets


def _listed(given: str, project: int | None) -> Path:
    """A file an ad-hoc view lists, as an absolute path.

    Old turns carry paths relative to the project they were written in (`screens/a.html`), so
    they are anchored the way the old board anchored them (`workspace.wanted`): in the project's
    folder, else the workspace root. Never above it: a `..` that climbs out is refused, judged on
    the path as written, as an absolute path is. Whatever this returns still meets every refusal
    `canvas_frames.adhoc` makes.
    """
    path = Path(given).expanduser()
    if path.is_absolute():
        return path
    base = workspace_routes.project_folder(project) or sandbox.root()
    anchored = Path(os.path.normpath(base / path))
    if not anchored.is_relative_to(os.path.normpath(base)):
        raise ValueError(f"{given} is outside {base}")
    return anchored


@api.post("/canvas/ticket")
@api.doc(
    summary="A ticket for a canvas's frames",
    description=(
        'Send `{"slug": "..."}` for a saved canvas, or `{"files": ["/abs/a.html", ...], "project"?, '
        '"title"?}` for an ad-hoc view of files outside any canvas, which also returns a synthetic '
        "`index` laying them out in one row. `base` is where the frames load from."
    ),
)
def canvas_ticket():
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    slug = payload.get("slug")
    files = payload.get("files")
    if isinstance(slug, str) and slug:
        try:
            canvases.load(slug)
        except canvases.CanvasMissing:
            return _error(f"There is no canvas {slug!r}.", 404)
        ticket = canvas_frames.ticket_for(slug)
        canvas_watch.watch(ticket)
        return jsonify({"ticket": ticket, "base": f"{FRAME_PREFIX}{ticket}/"})
    if isinstance(files, list) and files and all(isinstance(one, str) and one for one in files):
        if len(files) > MAX_ADHOC_FILES:
            return _error(f"An ad-hoc view holds at most {MAX_ADHOC_FILES} files.", 400)
        project = payload.get("project")
        project = project if isinstance(project, int) and not isinstance(project, bool) else None
        try:
            ticket = canvas_frames.adhoc([_listed(one, project) for one in files], project)
        except (ValueError, sandbox.WorkspaceError) as refused:
            return _error(str(refused), 400)
        where = canvas_frames.scope(ticket)
        if where is None:  # pragma: no cover - just written; only a vanished record gets here
            return _error("That view could not be made.", 500)
        canvas_watch.watch(ticket)
        try:
            index = canvas_frames.adhoc_index(where, str(payload.get("title") or ""))
        except canvas_layout.LayoutError as refused:
            return _error(str(refused), 400)
        return jsonify({"ticket": ticket, "base": f"{FRAME_PREFIX}{ticket}/", "index": index})
    return _error('Send {"slug": "<canvas>"} or {"files": ["/absolute/path.html", ...]}.', 400)


@api.get("/canvas/frame/<ticket>/<path:rel>", merge_slashes=False)
@api.doc(
    summary="Serve a canvas frame",
    description=(
        "What an artboard's iframe loads, and everything it then asks for. The ticket is the only "
        "gate: no token, no same-origin check. A final segment of `support.js` is the runtime. "
        "Served under a policy that names the ticket URL, never `'self'`."
    ),
)
def serve_canvas_frame(ticket: str, rel: str):
    where = canvas_frames.scope(ticket)
    if where is None:
        return _not_found()
    # A frame being loaded is a pane being looked at; a known scope costs a lock and a dict read.
    canvas_watch.watch(ticket)
    origin = _origin()
    if origin is None:
        return _error("This request's Host cannot name a frame.", 400)
    base = f"{origin}{FRAME_PREFIX.lstrip('/')}{ticket}/"

    if rel.rsplit("/", 1)[-1] == canvas_frames.SUPPORT:
        runtime = canvas_frames.runtime_file(canvas_frames.SUPPORT)
        if runtime is None:
            # Where it looked goes to the log, not to the frame: a frame is the model's HTML.
            print(f"[kith] canvas: a frame asked for {canvas_frames.SUPPORT}; none in {settings.DC_RUNTIME}")
            missing = jsonify(
                {
                    "error": f"The canvas runtime is not built (no {canvas_frames.SUPPORT}). Run `npm run build` in ui/."
                }
            )
            return _sealed(missing, base, 503)
        return _sealed(Response(runtime.read_bytes(), mimetype="text/javascript"), base)

    path = canvas_frames.within(where, rel)
    if path is None:
        return _not_found()
    if path.suffix.lower() in (".html", ".htm"):
        return _sealed(
            Response(canvas_frames.document(path, where.project, base), mimetype="text/html"), base
        )
    # Streamed, with ranges, so a video can seek; never cached, like everything here.
    return _sealed(send_file(path, mimetype=_type(path), conditional=True, max_age=0), base)


# ---------------------------------------------------------------------------------- canvases


@api.get("/canvases")
@api.doc(summary="Every canvas", description="Slug, title, artboard count and last update, newest first.")
def list_canvases():
    return jsonify(canvases.list_all())


@api.get("/canvas/<slug>")
@api.doc(
    summary="One canvas",
    description=(
        'Its index and version, `files` (`{path: "size:mtime_ns"}` for every file in the folder, '
        "which the window compares to reload only the frame that changed), and `reports`, what the "
        "window last said about each frame."
    ),
)
def read_canvas(slug: str):
    try:
        canvas = canvases.load(slug)
    except canvases.CanvasMissing:
        return _error(f"There is no canvas {slug!r}.", 404)
    # The window reads this on mount and on every `canvas` change, so it is the proof that
    # someone is still looking: without it a canvas open for ten minutes stops redrawing.
    canvas_watch.watch(canvas_frames.ticket_for(slug))
    return jsonify(
        {
            "index": canvas.index,
            "version": canvas.version,
            "files": canvas_frames.file_versions(canvas),
            "reports": canvas_frames.reports_for(slug),
        }
    )


@api.get("/canvas/<slug>/links")
@api.doc(
    summary="What leads where on a canvas",
    description=(
        "`links` is `{file: [{to, label, at?}]}`, read from the screens' own `<a href>`s; `at` is the "
        "`?state#anchor` a link opens its screen in. `flow` says only what is wrong: `broken` links, "
        "and on a page that is a flow, screens with `no_way_in` or `no_way_out`."
    ),
)
def canvas_link_map(slug: str):
    try:
        canvas = canvases.load(slug)
    except canvases.CanvasMissing:
        return _error(f"There is no canvas {slug!r}.", 404)
    return jsonify({"links": canvas_links.links_of(canvas), "flow": canvas_links.flow(canvas)})


@api.get("/canvas/<slug>/find")
@api.doc(
    summary="The screens that say something",
    description="`said` is `{file: line}`: each screen with `q` on it, and the first line that has it.",
)
def canvas_find(slug: str):
    try:
        canvas = canvases.load(slug)
    except canvases.CanvasMissing:
        return _error(f"There is no canvas {slug!r}.", 404)
    return jsonify({"said": canvas_links.said(canvas, request.args.get("q", ""))})


def _apply(index: dict, op: dict) -> dict:
    kind = op.get("op")
    if kind == "arrange":
        # A height from the window is a page frame grown to its content: the rows under it move.
        return canvas_layout.arrange(index, op.get("artboards") or [], make_room=True)
    if kind == "notes":
        # Every note the window creates or changes is his. Stamped here rather than trusted from
        # the body, because `canvas read` tells Kith which stickies he wrote by this field.
        notes = op.get("notes") or []
        mine = (
            [{**note, "by": "you"} if isinstance(note, dict) else note for note in notes]
            if isinstance(notes, list)
            else notes
        )
        return canvas_layout.notes(index, mine)
    if kind == "tweak":
        return canvas_layout.tweak(index, op.get("artboards") or [])
    if kind == "pages":
        # `do`, since `op` is what kind of edit this is.
        return canvas_layout.pages(index, str(op.get("do") or ""), op.get("page") or {})
    ids = op.get("ids")
    if ids is None:
        ids = [op["id"]] if op.get("id") is not None else []
    return canvas_layout.remove_notes(index, ids if isinstance(ids, list) else [ids])


@api.patch("/canvas/<slug>")
@api.doc(
    summary="The window's own edits",
    description=(
        '`{"version", "ops": [{"op": "arrange" | "notes" | "tweak" | "pages" | "remove_note", ...}]}`. '
        "`version` is the one the window last read. A stale one is not refused: the ops name what "
        "they change, so they are re-applied to the index as it is now, and a drag survives Kith "
        "adding artboards meanwhile. 409 with the current `{index, version}` only when the write "
        'still conflicts after a re-read. Every note a `notes` op creates or changes is stamped `by: "you"`.'
    ),
)
def edit_canvas(slug: str):
    payload = request.get_json(silent=True)
    ops = payload.get("ops") if isinstance(payload, dict) else None
    if not isinstance(ops, list) or not all(isinstance(op, dict) for op in ops):
        return _error('Send {"version": "...", "ops": [{"op": "arrange", ...}]}.', 400)
    unknown = [op.get("op") for op in ops if op.get("op") not in PATCH_OPS]
    if unknown:
        return _error(f"Unknown op {unknown[0]!r}: use {', '.join(PATCH_OPS)}.", 400)

    def change(index: dict) -> dict:
        for op in ops:
            index = _apply(index, op)
        return index

    try:
        saved = canvases.update(slug, change)
    except canvases.CanvasMissing:
        return _error(f"There is no canvas {slug!r}.", 404)
    except canvas_layout.LayoutError as refused:
        return _error(str(refused), 400)
    except canvases.CanvasConflict:
        try:
            now = canvases.load(slug)
        except canvases.CanvasMissing:
            return _error(f"There is no canvas {slug!r}.", 404)
        answer = jsonify(
            {"error": "The canvas kept changing; this is it now.", "index": now.index, "version": now.version}
        )
        return answer, 409
    return jsonify({"index": saved.index, "version": saved.version})


@api.post("/canvas/<slug>/report")
@api.doc(
    summary="What a frame did",
    description=(
        '`{"file", "file_version", "errors": [{"kind", "message"}], "overflow", "height"}`, sent '
        "when a frame finishes loading and again on every later error. Each report is the frame's "
        "whole state and replaces the last one for that file."
    ),
)
def report_frame(slug: str):
    try:
        canvases.load(slug)
    except canvases.CanvasMissing:
        return _error(f"There is no canvas {slug!r}.", 404)
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    file = canvas_frames.clean_rel(payload.get("file"))
    if file is None:
        return _error(
            'Send {"file": "<artboard file>", "file_version", "errors", "overflow", "height"}.', 400
        )
    held = canvas_frames.report(
        slug,
        file,
        str(payload.get("file_version") or ""),
        payload.get("errors") or [],
        bool(payload.get("overflow")),
        payload.get("height"),
    )
    return jsonify(held)

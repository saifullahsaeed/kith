# Design Canvas Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Kith's derived board and hand-edit editor with Claude Design's model:
standalone titled canvases that Kith controls through a `canvas` tool and fills frame by frame,
with `.dc.html` artboards run by our own runtime, tweaks, prototype play, and live sealed frames
beside the chat.

**Architecture:**
- **Server.** A canvas is a folder `<workspace>/canvases/<slug>/` holding `canvas.json`
  (Claude Design v3 shape) and its artboard files. The server owns three things:
  - the index, read and written with a version check, through `services/canvases.py`;
  - ticketed sealed frame serving, through `services/canvas_frames.py`;
  - a polling watcher that publishes a `canvas` change.
- **UI.** The UI renders a canvas as a companion surface. Every artboard is an
  `<iframe sandbox="allow-scripts">` whose document loads our runtime (`support.js`) and a
  bridge script, both built from `ui/src/dc-runtime/`.

**Tech Stack:**
- Python 3.13 + Flask (APIFlask), with pytest.
- React 19 + TypeScript, zustand, TanStack Query, with Vite and vitest.
- Preact 10.x (new dependency, runtime bundle only).

**Spec:** `docs/superpowers/specs/2026-12-09-design-canvas-design.md` (approved 2026-12-09).
Read it before any task.

## Global Constraints

**Git and the working tree**
- **Where the work happens.** All work happens in the worktree
  `/Users/saifullahsaeed/Desktop/personal/ai-fun/kith/.worktrees/design-canvas`, on branch
  `design-canvas` (made from `master` at `ab9cfe7`, Kith 0.10.1).
  - Commit each task there. End every message with the line
    `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Never commit to `master`, never push, never touch another worktree.
  - `server/.venv` and `ui/node_modules` are symlinks into the main checkout. Don't install
    into them except for Task 6's one `preact` addition (then run `npm install` in the worktree's
    `ui/`, which writes through the symlink).
- **Other writers.** Kith and other sessions edit this repo. If `git status` shows files this
  task didn't touch, leave them alone; never revert, reformat or stage them.
- **Checkpoint** = `git status --short` confirming that only this task's files changed, then a
  commit of exactly those files.

**What changed since this plan was first written (2026-12-18, `c377d9b`).** The canvas already
lives in the chat's column:
- `canvas` is in `SurfaceId`/`BOUND`.
- The body is `CanvasPanel({host})` in `ui/src/components/design/canvas-panel.tsx`. It renders
  the old `DesignBoardPage`.
- The per-chat store is `ui/src/lib/design/canvas-panel.ts`: `useCanvasPanel`,
  `useCanvasHost(host)`, with hosts keyed `chat:<id>`.
- Open with `showCanvasIn(host, board, full)` / `useShowCanvas()`; `hostForConversation(...)`
  routes an agent's design to its root chat.
- `useColumnWiden` (`ui/src/lib/column.ts`) is full width.
- A separate `show` tool (`server/kith/tools/show.py`) opens pictures in chat and other files in
  Files.
- `design` show takes `full`, and `showing.show(..., full=)` carries it.

Build on these; don't recreate them.

**The motivating failure (2026-12-20).** `~/Desktop/job/sadeef/.kith/screens/talk-next/index.html`
links `sadeef-ui.css` and `next.css` and packs boards 13–17 into one file. The canvas drew it as
unstyled text in one frame. It is Task 14's first real-window check: it must look like
`board-13.png`…`board-17.png` in that folder.

**Running checks**
- Server tests: run single test files in place:
  `cd server && .venv/bin/python -m pytest tests/<file> -q`.
  Run the full suite only in a disposable mirror of the whole repo, which leaves out
  `server/data`, `server/.venv`, `node_modules`, `ui/dist`, `desktop/out` and
  `desktop/release`, and symlinks `.venv`.
  In the mirror, ignore the known mirror-only failures: the two version tests and the
  plugin sandbox-cwd test.
- Never call `rmtree`/`unlink` on a path you have not proven is absolute and inside a folder this
  code created.
- UI checks:
  - `cd ui && npx tsc -b` (never `tsc --noEmit`, which checks nothing here);
  - `npx vitest run <path>`.
- Never pipe a test command into `tail` and trust the exit code. Redirect to a file and check
  `$?`.

**Frames, the runtime and the layout**
- Frames: `sandbox="allow-scripts"` only, **never** `allow-same-origin`.
- **No `eval` in frames.** The policy has no `'unsafe-eval'`. The runtime compiles a
  component's logic by inserting it as an inline `<script>` element, which `'unsafe-inline'`
  allows, wrapped as
  `window.__dc.define("<name>", function (DCLogic) { <code>; return Component; })`.
  Never use `new Function` or `eval`. jsdom doesn't enforce CSP, so only the real-Chromium smoke
  test (Task 8) proves this.
- **Where the runtime bundle lives.** Built to `ui/dist-dc/` (`support.js`, `bridge.js`). The
  server finds it at `settings.DC_RUNTIME`, which is the first of these that exists:
  1. `KITH_DC_RUNTIME`;
  2. `<UI_DIST>/dc`;
  3. `SERVER_ROOT.parent / "ui" / "dist-dc"`.
  The third covers `./run dev`, where `UI_DIST` is `""`. `npm run build` copies `dist-dc` into
  `dist/dc` so the packaged app carries it; check `desktop/` packaging still picks up `ui/dist`
  whole.
- **Every frame request is ticket-scoped.** The bridge is inlined into the document. `support.js`
  is served under the ticket path. No frame ever needs a token-gated route.
- Anthropic's `dc-runtime.js` / `app.js` are never copied, fetched or bundled. The runtime is
  written from the spec's §3 and the format rules quoted in the skill.
- Canvas root: `kith.infra.workspace.paths.configured_root() / "canvases"`.
- Size presets, in px:
  - `desktop` 1440×900, `laptop` 1280×800, `tablet` 834×1194, `mobile` 390×844, `email` 720×900;
  - a plain `.html` file with no declared size: 1200 wide.
- Layout: 80px between frames in a row; rows 500px apart; a 223px title band above a row's
  frames.
- Page frames (`expand: "fill"`) grow to content height, at most 6000px. Fixed frames clip at
  `h` and report overflow.
- Sticky `fill` values: gray, red, orange, green, teal, blue, purple, pink.
- Note kinds: `"title1"`, or no `kind` (a sticky).

**Tool wording**
- Tool descriptions are measured. Rerun `server/evals/tool_choice` before the work is called
  done (Task 13).

## Review Focus

1. **A path in a frame URL tries to leave the canvas folder:** `../`, `%2e%2e`, an absolute path,
   or a symlink pointing outside. Expect a 404, never a file. *Pinned in Task 3.*
2. **Kith adds artboards while he drags one.** Both changes survive, because the second writer
   re-reads on a version conflict. *Pinned in Tasks 1 and 3.*
3. **An artboard's file is deleted while it is on the canvas.** It shows a "missing" placeholder
   and `canvas read` lists it as missing. Nothing crashes. *Pinned in Tasks 2 and 9.*
4. **A frame's own script forges bridge messages:** a pick while pick mode is off, a link to
   `../../x`, a height of `1e9`, or an `https://evil/?d=<data>` link with no click. The parent
   ignores or clamps the first three. An external link never opens by itself: the canvas shows
   "Open <host>?" and waits for his click. *Pinned in Tasks 7 and 10.*
6. **A frame tries to reach the API.** In dev the Vite proxy adds the token to every `/api`
   request, so a frame's `fetch("/api/conversations")` would be answered. The server refuses
   every `/api/` request carrying `Sec-Fetch-Site: cross-site` or `Origin: null` with a 403,
   token or not, except under `/api/canvas/frame/`. *Pinned in Tasks 3 and 8.*
5. **A title with no Latin letters** ("لوحة التصميم") or one that repeats an existing title.
   It gets a stable slug (`canvas-<n>`), and a repeated title opens the existing canvas.
   *Pinned in Task 1.*

---

### Task 1: Canvas store (folders, index, slugs, current canvas)

**Files:**
- Create: `server/kith/services/canvases.py`
- Test: `server/tests/test_a_canvas_is_a_folder_of_its_own.py`

**Interfaces:**
- Produces:
  - **Canvas folder and index.**
    - `ROOT() -> Path` is `configured_root() / "canvases"`.
    - `@dataclass Canvas(slug: str, folder: Path, index: dict, version: str)`.
    - `version` is `"<size>:<mtime_ns>"` of `canvas.json`.
  - **Slugs.** `slug_of(title: str) -> str`:
    - lower case, with each run of characters outside `[a-z0-9]` becoming `-`, trimmed, at most
      60 characters;
    - empty → `"canvas"`;
    - collision with a *different* title → suffix `-2`, `-3`, …
  - **Opening and reading.**
    - `open_or_create(title: str, project: int | None = None) -> Canvas`:
      - finds an existing canvas whose `index["title"]` equals `title` (case-insensitive),
        else creates the folder and a fresh index:
        `{"v": 3, "title", "launch": {"view": "canvas"}, "pages": [], "boards": {}, "order": [], "notes": {}, "project", "created", "updated"}`.
    - `load(slug: str) -> Canvas`. Raises `CanvasMissing`.
    - `list_all() -> list[dict]`. Each entry is `{slug, title, artboards: int, updated}`, newest
      `updated` first.
  - **Saving.** `save(canvas: Canvas, index: dict) -> Canvas`:
    - writes atomically (temp file + `os.replace`) and stamps `updated`;
    - raises `CanvasConflict` if the file's version is no longer `canvas.version`.
  - **Updating.** `update(slug: str, change: Callable[[dict], dict]) -> Canvas`:
    - load, apply, save;
    - on `CanvasConflict`, re-load and re-apply once, then raise.
  - **Current canvas per conversation.**
    - `current(conversation: str) -> str | None` and `set_current(conversation: str, slug: str) -> None`.
    - Persisted in `ROOT()/.current.json`.
  - **Paths.** `safe_path(canvas: Canvas, rel: str) -> Path | None`:
    - resolves `rel` inside `canvas.folder`;
    - returns `None` for anything that escapes it, symlinks included (compare `resolve()`d
      paths).

- [ ] **Step 1: Write the failing tests.** Exact cases:
  - `test_a_title_becomes_a_folder`: `open_or_create("Client portal — client side")`. Folder name
    is `client-portal-client-side` under `ROOT()`; `canvas.json` exists with `"v": 3` and the
    title.
  - `test_the_same_title_opens_the_same_canvas`: two calls (second in different case) return the
    same slug; only one folder exists.
  - `test_a_title_with_no_latin_letters_gets_a_stable_slug`:
    - `open_or_create("لوحة التصميم")` gives slug `canvas`;
    - a second, different non-Latin title gives `canvas-2`;
    - reopening the first title gives `canvas`.
  - `test_a_stale_save_is_refused`:
    - load twice;
    - save the first;
    - saving the second raises `CanvasConflict`.
  - `test_update_retries_once_on_a_conflict`: concurrent edits from two `update` calls (simulate
    by writing the file between load and save inside the change function) both land in the final
    index.
  - `test_list_is_newest_first` and `test_current_is_per_conversation`.
  - `test_safe_path_refuses_escapes`: `"../x.html"`, `"/etc/passwd"`, and a symlink inside the
    folder pointing outside it all give `None`; `"Home.dc.html"` resolves.
- [ ] **Step 2: Run them, expect failures.**
  `cd server && .venv/bin/python -m pytest tests/test_a_canvas_is_a_folder_of_its_own.py -q`.
  Expect ImportError.
- [ ] **Step 3: Implement `services/canvases.py`** per the interfaces. `conftest.never_the_real_workspace`
  already redirects `configured_root()`; rely on it.
- [ ] **Step 4: Run the tests; expect PASS.**
- [ ] **Step 5: Checkpoint.** `git status --short` shows only the two new files.

### Task 2: Layout operations (add, arrange, remove, pages, notes, tweak, adopt)

**Files:**
- Create: `server/kith/services/canvas_layout.py`
- Test: `server/tests/test_kith_lays_out_a_canvas.py`

**Interfaces:**
- Consumes: Task 1's `Canvas` and `update`.
- Produces: pure functions on an index `dict`. Each returns the new index, and raises
  `LayoutError(str)` with a sentence a model can act on.
  - **Sizes.** `PRESETS: dict[str, tuple[int, int]]`, holding the five Global Constraints sizes.
    `size_of(size: str | dict | None, file_text: str | None) -> tuple[int, int]`:
    - a preset name or `{w,h}` wins;
    - else the file's `data-props` `$preview`;
    - else `<body data-k-frame>` (reuse the preset table from `check_design._PRESETS`);
    - else `(1440, 900)` for `.dc.html` and `(1200, 900)` for `.html`.
  - **Adding.** `add(index, artboards: list[dict], folder: Path) -> tuple[dict, list[str]]`:
    - each entry is `{file, title, size?, page?, row?, interactive?, fill?, x?, y?}`;
    - placement is at the end of `row` (a `title1` note id: same `y` as that row's frames)
      or after the page's last row;
    - placement rules: 80px gap, rows 500px apart, `title1` notes sit 223px above their row's
      frames;
    - `fill` → `expand: "fill"`; `interactive` → `is_interactive: true`;
    - the second value returned is the list of files that don't exist yet (shown as "drawing…").
  - `arrange(index, artboards)`, `remove(index, files)`, `pages(index, op: "add"|"rename"|"remove", page: dict)`.
    Removing a page that still has artboards or notes is refused.
  - **Notes.** `notes(index, notes: list[dict])`:
    - `id` is optional (minted as `n<k>`);
    - `near: file` puts a sticky 80px right of that artboard;
    - `near: row-id` puts a title 223px above that row;
    - unknown `fill` is refused.
  - **Tweaks.** `tweak(index, artboards: [{file, props}])` merges into `boards[file]["props"]`.
  - **Adopting stray files.** `adopt_unlisted(index, folder) -> tuple[dict, list[str]]`:
    - every `*.dc.html` / `*.html` in `folder` (non-recursive, skipping files under `ds/`) not
      in `boards` is appended to the current page;
    - its title comes from `<title>`, else the file stem.
  - **Reading the layout.** `summary(index, folder) -> dict`:
    - returns `{title, pages, artboards: [{file, title, x, y, w, h, page, interactive, fill, missing}], notes: [...]}`;
    - `missing` is true when the file doesn't exist. This is what every tool result returns.

- [ ] **Step 1: Write the failing tests.**
  - `test_three_artboards_fill_a_row` checks x = 0, 1520, 3040 for desktop frames, all with the
    same y.
  - `test_a_second_row_sits_below_with_room_for_its_title` checks a title note at y − 223 and a
    row gap of 500 below the tallest frame above.
  - `test_frames_never_overlap_after_mixed_sizes` uses mobile, desktop and email; no rectangles
    intersect.
  - `test_add_reports_files_not_written_yet`.
  - `test_size_comes_from_preview_then_frame_attribute_then_default`, with all four cases.
  - `test_a_page_with_artboards_cannot_be_removed`.
  - `test_a_sticky_near_an_artboard_lands_beside_it`.
  - `test_an_unknown_fill_is_refused`.
  - `test_tweak_merges_props`.
  - `test_unlisted_files_are_adopted_with_their_title`.
  - `test_summary_marks_missing_files`.
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement `canvas_layout.py`.**
- [ ] **Step 4: Run the tests; expect PASS.**
- [ ] **Step 5: Checkpoint.**

### Task 3: Sealed frame serving, tickets and canvas routes

**Files:**
- Create:
  - `server/kith/services/canvas_frames.py`
  - `server/kith/domain/design_parts.py`: the server's `<k-use>` expansion and `:root` token
    block, ported from `check_design.py`. That script stays standalone, since it is copied into
    `data/skills` and can't import `kith`. Both copies are pinned to
    `ui/src/lib/design/expand.fixture.json`.
  - `server/kith/api/routes/canvas.py`
- Modify:
  - `server/kith/domain/seal.py`: add `canvas_policy(ticket_base: str) -> str` beside `POLICY`.
  - `server/kith/settings.py`: add `DC_RUNTIME`, resolved as Global Constraints says.
  - `server/kith/api/auth.py`, two changes:
    - `/api/canvas/frame/` is a ticket-only prefix: no token, no same-origin check;
    - every other `/api/` request with `Sec-Fetch-Site: cross-site` or `Origin: null` is
      refused with 403 **before** the token is checked (Review Focus 6).
  - `server/kith/api/routes/__init__.py`: register the blueprint module.
- Test:
  - `server/tests/test_a_canvas_frame_is_sealed.py`
  - `server/tests/test_the_server_parts_match_the_fixture.py`

**Interfaces:**
- Consumes: Tasks 1–2; `auth.token(data_dir)` (the API token, used as the HMAC key).
- Produces:
  - **Tickets.** They are stateless, so they survive the server reloading.
    - `ticket_for(slug: str) -> str` is `"<slug>.<mac>"`, where `mac` is the first 32
      characters of base64url `HMAC-SHA256(token, "canvas:" + slug)`.
    - `adhoc(files: list[Path], project: int | None) -> str`:
      - writes `ROOT()/.adhoc/<id>.json` with `{files, project, created}`, where `id` is the
        first 16 hex characters of sha256 of the sorted absolute paths;
      - returns `"adhoc-<id>.<mac>"`.
    - `resolve(ticket: str, rel: str) -> Path | None`:
      - verifies the MAC with `hmac.compare_digest`.
      - For a canvas, uses `canvases.safe_path`.
      - For ad-hoc, allows two things only:
        - an exact listed file, matched by its path relative to the common parent of the
          listed files;
        - a file in a listed file's own folder (not below it) whose suffix is in
          `ASSET_SUFFIXES = {.css, .js, .png, .jpg, .jpeg, .gif, .svg, .webp, .avif, .woff, .woff2, .ttf, .otf, .json, .mp4, .webm}`.
      - Anything else, other `.html` files included, gives `None`.
  - **Documents.** `document(path: Path, project: int | None) -> bytes`. For HTML:
    1. Inline the bridge, the text of `DC_RUNTIME/bridge.js`, as the first child of `<head>`.
       Create a head if there is none.
    2. For a plain `.html` (no `<x-dc>`), add `design_parts.token_block(system)` and expand
       `<k-use>` with `design_parts.expand(html, parts)`.
    3. Return non-HTML files as their bytes.
  - **Policy.** `canvas_policy(base)`, where `base` is the absolute ticket URL
    `request.host_url + "api/canvas/frame/<ticket>/"`, must equal exactly:
    `default-src 'none'; script-src <base> 'unsafe-inline'; style-src <base> 'unsafe-inline' https://fonts.googleapis.com; font-src <base> https://fonts.gstatic.com data:; img-src <base> data: blob:; media-src <base> data: blob:; connect-src <base>; frame-src 'none'; form-action 'none'; base-uri 'none'`.
    - No `'self'`, which would cover the whole API origin. No `'unsafe-eval'`.
    - The host has to be the one the frame sees. In dev the Vite proxy rewrites `Host`
      (`changeOrigin`), so set `xfwd: true` in `vite.config.ts`'s `/api` proxy and prefer
      `X-Forwarded-Host` / `X-Forwarded-Proto` when present. Trust them only when they name a
      host `_known_host` accepts.
  - **Routes.** Every route except the frame one carries the token as usual.
    - `POST /api/canvas/ticket`:
      - body `{slug}`: returns `{ticket, base: "/api/canvas/frame/<ticket>/"}`;
      - body `{files: [...]}` (ad-hoc): also returns a synthetic `index`, one row with sizes
        from `size_of`.
    - `GET /api/canvas/frame/<ticket>/<path:rel>`:
      - headers:
        - `Content-Security-Policy: canvas_policy(base)`
        - `Access-Control-Allow-Origin: *`
        - `Cache-Control: no-store`
        - `X-Content-Type-Options: nosniff`
      - a final segment of `support.js`, at any depth, returns `DC_RUNTIME/support.js`;
      - 404 for a bad MAC, an unknown ad-hoc id or a refused path;
      - 503 with a sentence if `DC_RUNTIME` has no bundle.
    - `GET /api/canvases`: `list_all()`.
    - `GET /api/canvas/<slug>`:
      - returns `{index, version, files: {rel: "size:mtime_ns"}, reports}`;
      - `files` covers every file under the folder, and drives the per-frame reload;
      - `reports` is the frame reports below.
    - `PATCH /api/canvas/<slug>`:
      - body `{version, ops: [{op: "arrange"|"notes"|"tweak"|"remove_note", …}]}`;
      - these are the window's own writes, applied through `canvases.update`;
      - answers `409 {index, version}` on a conflict it couldn't retry.
    - `POST /api/canvas/<slug>/report`:
      - body `{file, file_version, errors: [{kind, message}], overflow: bool, height}`;
      - the window sends one each time a frame finishes loading and on every later error;
      - held in memory per slug and file in `canvas_frames.reports`.
- **Errors.** Every route answers a JSON error with the HTTP status, matching the routes in
  `plugins.py`.

- [ ] **Step 1: Write the failing tests** with the Flask test client.
  - `test_a_frame_is_served_with_the_canvas_policy`:
    - the header equals `canvas_policy(base)` and contains neither `'self'` nor `unsafe-eval`;
    - the body's `<head>` begins with the inlined bridge.
  - `test_frame_paths_cannot_leave_the_canvas`: `../x`, `%2e%2e/x`, `/etc/passwd` and an
    outward symlink all return 404.
  - `test_a_forged_or_unknown_ticket_is_404`: covers a wrong MAC, another slug's MAC, and an
    ad-hoc id with no record.
  - `test_a_ticket_survives_a_restart`: reloading `canvas_frames` gives the same ticket for the
    same slug, and it still resolves.
  - `test_an_adhoc_ticket_serves_only_its_files_and_their_assets`:
    - listed `a.html` and its sibling `style.css` are served;
    - unlisted sibling `b.html`, `.env` and a file in a subfolder all give 404.
  - `test_the_frame_route_needs_no_token_but_the_others_do`.
  - `test_a_cross_site_request_is_refused_even_with_the_token`: `GET /api/canvases` with the
    token and `Sec-Fetch-Site: cross-site` gives 403, and with `Origin: null` gives 403.
    The same headers on `/api/canvas/frame/<t>/a.html` give 200.
  - `test_support_js_is_served_at_any_depth`, with `KITH_DC_RUNTIME` pointing at a temp folder.
  - `test_the_policy_names_the_forwarded_host`: with `X-Forwarded-Host: 127.0.0.1:8610`, the
    policy's base starts with `http://127.0.0.1:8610/`.
  - `test_a_plain_html_frame_gets_tokens_and_parts`, using a project with a `system.json` and a
    `components/card.html`.
  - `test_patch_with_a_stale_version_retries_or_answers_409`.
  - `test_file_versions_change_when_a_file_is_written`.
  - `test_server_parts_match_the_fixture`, in its own file: every case in
    `expand.fixture.json` matches through `design_parts.expand`.
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement.** Also add `xfwd: true` to the `/api` proxy in `ui/vite.config.ts`.
- [ ] **Step 4: Run them, then run `tests/test_the_seal_is_stated_once.py`,
  `tests/test_a_screen_uses_parts_by_reference.py` and every `tests/test_*auth*` /
  `tests/test_*token*` file; expect PASS.** The plugin `POLICY` is unchanged.
- [ ] **Step 5: Checkpoint.**

### Task 4: Live change detection

**Files:**
- Create: `server/kith/services/canvas_watch.py`
- Modify:
  - `server/kith/kernel/changes.py`: add `"canvas"` to `KINDS`.
  - `server/kith/api/routes/canvas.py`: `ticket` starts watching that scope.
  - `ui/src/lib/backend/events.ts`: add `"canvas"` to `ChangeKind`.
  - `ui/src/lib/query-keys.ts`: add `canvas: (slug) => ["canvas", slug]` and
    `canvases: () => ["canvases"]`; `STALE_ON.canvas = [["canvas"], ["canvases"]]`.
- Test:
  - `server/tests/test_a_canvas_redraws_whoever_wrote_it.py`
  - the existing `ui/src/hooks/use-live.test.ts`, which must still pass
    (`test_every_kind_reaches_the_cache`).

**Interfaces:**
- Produces:
  - `watch(ticket: str) -> None`, which is idempotent.
    - **A canvas ticket** watches its folder recursively. It skips `.adhoc/`, dotfiles, and
      anything over 2,000 files, and logs it if so.
    - **An ad-hoc ticket** watches only its listed files, plus the `ASSET_SUFFIXES` files
      directly in their folders. Never a project tree.
  - `poll_once() -> bool`, which is true when anything changed.
  - A daemon thread calling `poll_once` every 0.5s. It publishes `changes.publish("canvas", "")`
    once per poll that saw a change.
  - Scopes not asked for in 10 minutes are dropped.
- [ ] **Step 1: Write the failing tests.**
  - `test_a_write_by_any_hand_is_noticed`: watch a tmp folder, write a file with plain
    `Path.write_text`, and `poll_once()` is True. A second call with no writes is False.
  - `test_an_idle_scope_is_forgotten`, by monkeypatching the clock.
  - `test_an_adhoc_scope_does_not_walk_the_project`: an ad-hoc ticket for `proj/screens/a.html`
    sees no change when `proj/src/x.py` is written.
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement.** Start the thread lazily on the first `watch`.
- [ ] **Step 4: Run the server test and `cd ui && npx vitest run src/hooks/use-live.test.ts`; expect PASS.**
- [ ] **Step 5: Checkpoint.**

### Task 5: The `canvas` tool and retiring `design` `show`

**Files:**
- Create: `server/kith/tools/canvas.py`
- Modify:
  - `server/kith/tools/__init__.py`: import `canvas`.
  - `server/kith/tools/design.py`: remove the `show` action and its description text and params
    (`files`, `note`).
  - `server/kith/tools/aliases.py`: `show_canvas`, `show_board` and `design` with `action:"show"`
    all become `canvas` `{action: "open", files, title: note}`. That is the **ad-hoc** form of
    `open` (below), never a saved canvas, because the files live outside any canvas folder.
  - `server/kith/services/showing.py`: allow `kind="canvas"` with `board=<slug>` or
    `board="adhoc-<id>"`.
  - `ui/src/lib/tool-legacy.ts`: map the old show calls for display.
- Test:
  - `server/tests/test_kith_controls_the_canvas.py`
  - update `server/tests/test_he_can_show_you_the_board.py` for the new translation.

**Interfaces:**
- Consumes:
  - Tasks 1–3, and `canvas_frames.adhoc` / `reports`;
  - `showing.show`;
  - `session_context.current()`;
  - `session_context.unattended() -> bool` (exists, `kernel/session_context.py:117`);
  - `agents.is_agent(cid) -> bool` (exists, `services/agents.py:83`).
- Produces the tool `canvas`, with `actions.MERGED.add("canvas")`.
  - **Actions:** `list`, `open`, `add`, `arrange`, `remove`, `pages`, `note`, `tweak`, `focus`,
    `read`. Arguments are exactly the spec §4 table's. The plural parameter names are
    `artboards`, `files` and `notes`.
  - **What every result carries:**
    - `canvas: {slug, title, folder}`;
    - `layout: summary(...)`;
    - `drawing: [files not written yet]` when there are any;
    - `adopted: [files]` when `adopt_unlisted` picked some up. It runs at the start of every
      action.
  - **`open`** calls `set_current(conversation, slug)` and
    `showing.show("canvas", slug, [], project, "")`, unless the caller is an agent or the turn is
    unattended. Then the result says `"shown": false` with a reason, and a `canvas` change still
    fires (the dot).
  - **`open` with `files`** (absolute paths, no saved canvas):
    - builds an ad-hoc view through `canvas_frames.adhoc`, then shows it the same way;
    - doesn't change the current canvas;
    - the result says it is a temporary view, and that to keep and lay out the screens he should
      `open` a titled canvas and write them there.
    - The `files` parameter's description says the same.
  - **`read`** adds:
    - `frames`: per artboard file, from `canvas_frames.reports`:
      - `{rendered, errors, overflow}`;
      - `rendered` is false when the last report's `file_version` is older than the file;
      - if the canvas isn't open in his window (no report since it was opened), one line says
        so, and that `check_design.py` renders it instead;
    - `looking_at` from `canvas_view.latest(conversation)` (Task 10; until then `None`);
    - `stickies_since`: notes with `by: "you"` changed since this conversation's last `read`;
    - `tweaked`: boards whose `props` changed by him since then.
  - **`remove`** deletes files only with `delete: true`, through `canvases.safe_path`, and only
    after a non-None check.
  - **Description.** It leads with a one-line map of the actions (the measured lesson: an action
    buried at the end gets missed), then the frame-by-frame order from spec §4.
- [ ] **Step 1: Write the failing tests.**
  - `test_open_creates_and_shows`.
  - `test_add_then_write_frame_by_frame`: add three artboards; `drawing` lists all three; write
    one file; the next `read` has `drawing` of length 2.
  - `test_an_agent_cannot_move_his_screen`: inside an agent conversation, `open` gives
    `shown False` and `showing.current()` stays None.
  - `test_old_show_calls_still_work`: run `show_canvas` through `aliases`. An ad-hoc view of
    those files is shown, and no canvas folder is created.
  - `test_read_reports_frame_errors`: post a report with an error for `A.dc.html`; `read` lists
    it. Rewrite the file; `read` says `rendered: false` until a new report arrives.
  - `test_remove_keeps_files_unless_asked`.
  - `test_stray_files_are_adopted_and_said`.
  - `test_read_reports_his_stickies_once`.
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, plus `tests/test_a_tool_description_names_only_real_tools.py` and
  `tests/test_he_can_show_you_the_board.py`; expect PASS.**
- [ ] **Step 5: Checkpoint.**

### Task 6: The `.dc.html` runtime (`support.js`)

**Files:**
- Create:
  - `ui/src/dc-runtime/template.ts`: parses the `<x-dc>` subtree into a node tree.
  - `ui/src/dc-runtime/holes.ts`: `lookup(scope, path)` and `bind(attr, scope)`.
  - `ui/src/dc-runtime/render.ts`: node tree + scope → Preact vnodes; `sc-if`, `sc-for`,
    `dc-import`.
  - `ui/src/dc-runtime/component.ts`: `DCLogic`, and `define(name, factory)`.
    - The logic is compiled by appending a `<script>` element whose text is
      `window.__dc.define(<name as JSON>, function (DCLogic) {\n<code>\n;return Component; });`.
    - This covers both the document's own script and each `<dc-import>`ed file's.
    - Never use `new Function` or `eval` (Global Constraints).
  - `ui/src/dc-runtime/props.ts`: parses `data-props` and `$preview`.
  - `ui/src/dc-runtime/support.ts`: the entry point; it boots on `DOMContentLoaded`.
  - `ui/vite.runtime.config.ts`: one IIFE library build per run.
    - Vite refuses several entries with `iife` output, so the config picks the entry from `mode`:
      `support` → `src/dc-runtime/support.ts`, `bridge` → `src/dc-runtime/bridge.ts`.
    - `outDir: "dist-dc"`, `emptyOutDir: false`, with Preact bundled.
- Modify: `ui/package.json`:
  - add `"preact"` pinned to the exact current 10.x version: run `npm view preact version`, use
    a version at least two weeks old, and pin it exactly;
  - add `"build:runtime"`, which runs
    `vite build -c vite.runtime.config.ts --mode support && vite build -c vite.runtime.config.ts --mode bridge`;
  - `"build"` runs `tsc -b && vite build && npm run build:runtime && cp -R dist-dc dist/dc`.
- Modify: `ui/.gitignore` (or the root one, wherever `dist` is ignored): add `dist-dc`.
- Test: `ui/src/dc-runtime/runtime.test.ts` (vitest, jsdom). jsdom must run inserted scripts:
  use a per-file `// @vitest-environment-options {"runScripts":"dangerously"}` or construct a
  `JSDOM` with `runScripts: "dangerously"` in the test.

**Interfaces:**
- Produces `window.__dc`:
  - `setProps(props: Record<string, unknown>)` merges into `this.props` and re-renders;
  - `ready` is a promise;
  - `errors: {kind: "hole"|"props"|"import"|"script", message}[]`.
- The bridge (Task 7) calls `setProps` on a `dc:props` message.
- `dc-import` fetches `./<name>.dc.html` relative to the document URL, parses it, and mounts it
  as a child component. It detects cycles and stops at depth 8.
- **Holes.** A hole is a dotted path, `$index`, or a literal (`true`, `false`, a number, a quoted
  string). Anything else is an error, recorded and rendered empty.
- `<helmet>` children are moved into `<head>` once.
- The template root renders into a `<div data-dc-root>` that replaces `<x-dc>`.

- [ ] **Step 1: Write the failing tests.** Each builds a document string, boots the runtime in
  jsdom, and asserts on the DOM.
  - `test_holes_fill_from_renderVals`.
  - `test_an_expression_in_a_hole_is_an_error_not_a_crash`: `{{ a + b }}` renders empty, and
    `errors[0].kind === "hole"`.
  - `test_attribute_binding_kinds`: a literal string, a raw value (via a `data-x` read back
    through the vnode), interpolation, and `class`→`className`.
  - `test_onClick_setState_rerenders`.
  - `test_sc_for_repeats_with_index` and `test_sc_if_branches`.
  - `test_dc_import_mounts_a_sibling_with_props`: mock `fetch`, kebab→camel props.
  - `test_dc_import_cycle_stops` (A imports B, B imports A): one error, no hang.
  - `test_data_props_entities_decode`: `&amp;`, `&#39;`.
  - `test_setProps_rerenders_with_tweaked_value`.
  - `test_helmet_moves_to_head`.
  - `test_a_plain_html_document_is_left_alone`: no `<x-dc>` means no-op.
- [ ] **Step 2: Run them, expect failures.**
  `cd ui && npx vitest run src/dc-runtime/runtime.test.ts`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests, then `npm run build:runtime`, and confirm that
  `dist-dc/support.js` exists and is under 60 KB.**
- [ ] **Step 5: Checkpoint.**

### Task 7: The bridge and its protocol

**Files:**
- Create:
  - `ui/src/dc-runtime/bridge.ts`: runs inside every frame.
  - `ui/src/lib/canvas/protocol.ts`: the parent side.
- Test:
  - `ui/src/dc-runtime/bridge.test.ts`
  - `ui/src/lib/canvas/protocol.test.ts`

**Interfaces:**
- **Frame → parent** (`postMessage(msg, "*")`, always `{dc: 1, …}`):
  - `{type: "size", height}`, sent on load and on resize (via ResizeObserver);
  - `{type: "error", kind, message}`, from `window.onerror`, unhandledrejection, `__dc.errors`,
    and failed `<img>`/`<link>`;
  - `{type: "link", href}`, from a click on `<a>`. Its default is prevented for relative
    `.html`/`.dc.html` targets and for `https:`; `#id` is left alone;
  - `{type: "pick", selector, text, tag, rect}`, only while pick mode is on.
- **Parent → frame:**
  - `{dc: 1, type: "props", props}` → `__dc.setProps`;
  - `{dc: 1, type: "pick", on: boolean}`, which toggles hover outlines and click-capture.
- **Validation.** `protocol.ts` exports
  `accept(event: MessageEvent, frame: HTMLIFrameElement, pickOn: boolean): BridgeMessage | null`.
  It accepts only when:
  - `event.source === frame.contentWindow`, and the shape matches;
  - for a `pick`: pick mode is on;
  - for a `link`: `href` is `https:`, or a relative path that `normalise()` keeps inside the
    canvas (no `..` escaping the root, `/` means the root);
  - for a `size`: the height is a finite number, clamped to 1..6000;
  - an accepted `https:` link is returned as `{type: "link", external: true, href}`. Callers
    never open it directly (Task 10 asks him first);
  - all text fields are cut to 200 characters.
- [ ] **Step 1: Write the failing tests.**
  - `test_a_pick_while_pick_mode_is_off_is_dropped`.
  - `test_a_link_out_of_the_canvas_is_dropped`.
  - `test_height_is_clamped`.
  - `test_a_message_from_another_window_is_dropped`.
  - `test_bridge_reports_size_and_errors` (jsdom).
  - `test_bridge_turns_relative_link_clicks_into_messages`.
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them; expect PASS. Rebuild the runtime bundle.**
- [ ] **Step 5: Checkpoint.**

### Task 8: The sealed frame works in real Chromium (smoke test)

This catches what jsdom and the Flask test client can't: the policy, the sandbox, opaque-origin
requests, and the dev proxy. Run it before building any UI on top.

**Files:**
- Create: `ui/scripts/canvas-smoke.mjs`. It uses Playwright from `ui/node_modules` and starts
  nothing itself.
- Test: the script, which exits non-zero on any failed check.

**Interfaces:**
- Consumes:
  - a running scratch server, at the URL given in `KITH_SMOKE_URL`;
  - the token, in `KITH_SMOKE_TOKEN`;
  - a canvas slug, in `KITH_SMOKE_SLUG`, seeded by the steps below.

- [ ] **Step 1: Seed.**
  - Start a scratch server on port 8741, with data and workspace under the scratchpad
    (`KITH_DATA_DIR`, `KITH_WORKSPACE`, `KITH_DC_RUNTIME=<repo>/ui/dist-dc`).
  - Create the canvas `smoke` holding three files:
    - `Card.dc.html`;
    - `Home.dc.html`: a hole, an `sc-for`, a `dc-import` of `Card`, an `onClick` that changes
      state, and a `<link>` to `./shared.css`;
    - `data.json`.
- [ ] **Step 2: Write the script.**
  - Open `about:blank` and `setContent` a parent page holding
    `<iframe sandbox="allow-scripts" src="<url>/api/canvas/frame/<ticket>/Home.dc.html">`, and
    collect `message` events.
  - Assert:
    - (a) the frame shows the hole's text, three `sc-for` rows and the Card's text;
    - (b) clicking the button changes the text;
    - (c) a `size` message arrived with a height above 0;
    - (d) no console message contains `Content Security Policy` or `Refused`;
    - (e) inside the frame, `fetch("./data.json")` resolves 200;
    - (f) `fetch("/api/canvases")` fails or answers 403, through the server **and** through the
      Vite dev server (`http://127.0.0.1:8610`) when it's running, since that's where the proxy
      adds the token;
    - (g) `getComputedStyle` shows the rule from `shared.css` applied.
- [ ] **Step 3: Run it.** Run
  `node scripts/canvas-smoke.mjs > /private/tmp/claude-501/s/706186622287/scratchpad/smoke.log 2>&1; echo $?`.
  Expect `0`. On a failure, fix the policy, auth, runtime or bridge in its own task's files and
  rerun those tasks' tests too.
- [ ] **Step 4: Stop the scratch server. Checkpoint.**

### Task 9: The canvas pane (surface, board, frames, notes, switcher)

**Files:**
- Create:
  - `ui/src/lib/canvas/api.ts`: `fetchCanvases`, `fetchCanvas(slug)`, `ticketFor(slug | files)`,
    `patchCanvas(slug, version, ops)`, `reportFrame(slug, report)`.
  - `ui/src/lib/canvas/store.ts`: zustand `useCanvas`. Its state is
    `{byHost: Record<host, {page, selected: string[], picked?: Picked, mode: "canvas"|"focus"|"play", file?: string, pickOn: boolean}>}`,
    with setters. Which canvas a host shows stays in `canvas-panel.ts`; full width stays in
    `useColumnWiden`.
  - `ui/src/lib/canvas/geometry.ts`: fit, zoom about a point, a viewport rect, and
    `nearViewport(frames, view, margin) -> Set<file>`. Ported from `design-board.tsx`'s zoom
    math.
  - `ui/src/components/canvas/canvas-pane.tsx`: the body. Chrome: title, switcher, page tabs,
    zoom %, fit, and full width (through `useColumnWiden`).
  - `ui/src/components/canvas/canvas-board.tsx`: pan/zoom; the artboards; notes; drag to move,
    which PATCHes `arrange` on release; selection (click, shift-click).
  - `ui/src/components/canvas/canvas-frame.tsx`:
    - an `<iframe sandbox="allow-scripts" src={base + file + "?v=" + version}>` at `w` CSS px,
      scaled;
    - a name strip `title · w×h` with error and overflow badges;
    - the "drawing…" placeholder for missing files;
    - a static placeholder when it isn't near the viewport.
  - `ui/src/components/canvas/canvas-notes.tsx`: `title1` notes render as one bold 72px line;
    stickies render with their fill. Double-clicking empty canvas adds a sticky (`by: "you"`).
  - `ui/src/components/canvas/canvas-switcher.tsx`: the canvas list, newest first; selecting one
    sets the conversation's slug.
- Modify (the surface, tab and column already exist, from Dec 18):
  - `ui/src/lib/design/canvas-panel.ts`: what a host holds becomes
    `{canvas: {slug: string} | {adhoc: {files: {file, title}[], title?: string}} | null, asked}`.
    - Read old stored `OpenBoard` entries (`board`, `designs`) as ad-hoc, so a restored column
      keeps its designs.
    - `showCanvasIn` / `useShowCanvas` take the new shape. Keep their names and the `full` flag.
  - `ui/src/components/design/canvas-panel.tsx`: `CanvasPanel` renders `<CanvasPane host=… />`
    in place of `DesignBoardPage`. Keep the empty state.
  - The `store.ts` below is keyed by the same `chat:<id>` host, not by conversation.
- Test:
  - `ui/src/lib/canvas/geometry.test.ts`
  - `ui/src/components/canvas/canvas-board.test.tsx`

**Behaviour pinned by tests:**
- **`canvas-board.test.tsx`:**
  - `opens_fitted_to_the_current_page`: the initial zoom shows all of the page's artboards.
  - `only_frames_near_the_view_are_live`: of 60 artboards, those outside the viewport (plus a
    margin) render a placeholder with no iframe.
  - `a_changed_file_version_reloads_only_that_frame`: rerender with one file's version changed;
    only that iframe's `src` changes.
  - `a_missing_file_shows_drawing_placeholder`.
  - `a_frame_reports_once_per_file_version`.
  - `drag_release_patches_arrange_once`.
  - `escape_leaves_full_window_but_does_not_close`.
- **`geometry.test.ts`:** zoom about the cursor keeps the point fixed; `nearViewport` with a
  margin.

- [ ] **Step 1: Write the failing tests.**
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement**, with the data flow:
  1. `useQuery(keys.canvas(slug))` gets `{index, version, files}`;
  2. a ticket is requested once per slug and pane mount;
  3. a frame's `src` version comes from `files[file]`;
  4. the bridge's `size` messages resize page frames; `error` messages fill the badges (kept in
     component state, keyed by file);
  5. each frame calls `reportFrame` once its first `size` arrives for a given file version, and
     again on each new error, debounced 300ms. That is how `canvas read` knows mid-turn whether
     a frame rendered (Task 5);
  6. no `size` within 5s of a frame loading means the badge says "didn't render", and the report
     says so.
- [ ] **Step 4: Run them; then run `npx tsc -b`; expect PASS.**
- [ ] **Step 5: Checkpoint.**

### Task 10: Focus, Play, Tweaks, pick, and view context to Kith

**Files:**
- Create:
  - `ui/src/components/canvas/play-view.tsx`: one artboard at 1:1, live.
    - **Following links.** A `link` message:
      - to a relative artboard on this canvas moves to it, and pushes the previous one onto a
        back stack;
      - to `https:` (an accepted `external` link) shows an inline "Open <host>?" bar, with the
        full URL in its title. Only his click opens it, with
        `window.open(href, "_blank", "noopener")`, which the desktop shell's
        `setWindowOpenHandler` (`desktop/src/window/window.ts:172`) hands to the system browser.
        Never open it without the click (Review Focus 4).
    - **Esc** returns to the canvas.
  - `ui/src/components/canvas/tweaks-panel.tsx`:
    - reads the selected artboard's `data-props`, fetched through the ticket and parsed with
      `ui/src/dc-runtime/props.ts`;
    - renders controls by `editor`: text, color (swatches from `options`), int, float, range,
      boolean, enum; grouped by `section`; `editor: null` is hidden;
    - on change, posts `{type: "props"}` to the frame at once and PATCHes `tweak`, debounced
      400ms.
  - `ui/src/lib/canvas/view.ts`:
    `canvasView(host): {canvas, page, visible, selected, picked?, notes, tweaks, errors} | null`.
    The adapter finds the host from the conversation it is sending in (`chat:<id>`).
- Modify:
  - `ui/src/lib/backend/adapter.ts`: the chat body gains `canvasView`, sent when
    `canvasView("chat:" + conversation.get())` isn't null and the Canvas tab is the one showing
    in that chat's column.
  - `server/kith/api/routes/chat.py` (`chat()` near line 1330, and `_history_for_turn` at line
    407):
    - read `payload.get("canvasView")` when it's a dict, and call
      `canvas_view.remember(conversation_id, view)`;
    - record the message with `conversations.record(..., content=<his text>, extra={..., "canvas": view})`,
      so the transcript and sidebar show his words only;
    - set `said` to `canvas_view.line(view) + "\n\n" + <his text>`, and use it as the
      model-facing text **in both branches of `gather()`**:
      - **first turn** (`client_history`): replace the latest user message's content with it;
      - **resumed** (`_history_for_turn`): pass it as `latest["content"]`, so the
        `tail == said` match still finds the recorded copy once `full_messages` prefixes it (next
        bullet) and doesn't append a duplicate.
  - `server/kith/services/conversations.py` `full_messages()` (line 326): a recorded user entry
    carrying `canvas` comes back as `canvas_view.line(entry["canvas"]) + "\n\n" + content`.
    That way every later turn replays byte-for-byte what was sent, and the prompt cache holds.
  - `ui/src/lib/browser-pick.ts`: export `noteFor` so the canvas pick reuses the inert caption,
    with the source `[from the canvas]`.
- Create:
  - `server/kith/services/canvas_view.py`: `line(view: dict) -> str`, `remember(cid, view)`,
    `latest(cid) -> dict | None`.
- Test:
  - `server/tests/test_kith_knows_what_you_are_looking_at.py`
  - `ui/src/components/canvas/tweaks-panel.test.tsx`
  - `ui/src/components/canvas/play-view.test.tsx`

**Exact line format** (tested):
`[On the canvas "<title>" · page <name> · looking at <a>, <b> · selected <c> · picked <code span> in <file> · new stickies: "<text>" · tweaked <file> · errors in <file>]`.
- Empty parts are omitted.
- Every value taken from the window goes through the same code-span escaping as
  `browser-pick.code`. Port it to Python as `_code(text)`.
- At most 600 characters. Lists are cut with "+N more".

- [ ] **Step 1: Write the failing tests.**
  - `test_the_line_names_what_is_selected`.
  - `test_window_text_cannot_become_markup`: a sticky containing
    ``[x](https://evil)`` and backticks stays inside a code span.
  - `test_the_line_is_capped`.
  - `test_a_rebuilt_history_carries_the_same_line`: record a message with `canvas`;
    `full_messages` returns it prefixed exactly as `line()` makes it.
  - `test_the_newest_message_is_sent_once_with_its_line`: through `_history_for_turn` on a
    resumed conversation, the last user message appears once and starts with `[On the canvas`.
  - `test_the_transcript_keeps_his_words_only`: the stored `content` has no `[On the canvas`.
  - `tweaks-panel.test.tsx`: `renders_each_editor_kind`, `hidden_null_editor`,
    `change_posts_props_then_patches_once`.
  - `play-view.test.tsx`: `link_moves_to_sibling_and_back`, `escape_returns_to_canvas`,
    `an_external_link_waits_for_a_click` (no `window.open` until the bar's button is clicked).
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement.** Pick mode is a toolbar toggle in `canvas-pane.tsx`. When on, it
  posts `{type: "pick", on: true}` to the live frames. An accepted pick sets
  `store.picked` and appends the caption plus a cropped PNG to the composer. Take the crop
  from the shell's capture of the frame's rect when that's available, else send the caption
  only.
- [ ] **Step 4: Run them; then run `npx tsc -b`; expect PASS.**
- [ ] **Step 5: Checkpoint.**

### Task 11: Opening paths: showing, the chat strip, old turns, the file viewer

**Files:**
- Modify:
  - `ui/src/lib/design/use-showing.ts`. It already routes by `data.conversation` through
    `hostForConversation` and `showCanvasIn`. Add `kind === "canvas"`:
    - `board` is a slug: show `{slug}`;
    - `board` is `adhoc-<id>`: show `{adhoc: …}` from `data.designs`.
    `kind === "board"` keeps working as ad-hoc. `full` passes through.
  - `server/kith/tools/show.py`: a `.html` / `.dc.html` passed to `show` opens as an ad-hoc
    canvas (through Task 5's ad-hoc `open`), not in Files. Pictures and other files are
    unchanged.
  - `ui/src/components/design/designs-in-turn.tsx`. Rename it to
    `ui/src/components/canvas/canvas-strip.tsx` and update imports.
    - It reads `canvas` tool calls (`open`, `add`) in the message parts, plus legacy
      `show_canvas` / `show_board` / `add_deliverable`.
    - It shows the canvas title and small live thumbnails of the artboards added or changed,
      each a mini `canvas-frame` at thumbnail scale.
    - Clicking one attaches the surface and focuses that file.
    - Legacy calls build an ad-hoc canvas through `ticketFor({files})`.
  - `ui/src/components/assistant-ui/tool-result.tsx`: drop the board-overlay import; a canvas
    tool row links to the strip's behaviour.
  - `ui/src/components/files/viewer.tsx`: `.html` and `.dc.html` render in a single sealed
    `canvas-frame` through an ad-hoc ticket.
- Test: `ui/src/components/canvas/canvas-strip.test.tsx`, ported from
  `designs-in-turn.test.tsx`. Keep its envelope-unwrap regression test.

- [ ] **Step 1: Port and extend the tests.**
  - `strip_shows_artboards_a_turn_added`.
  - `legacy_show_board_opens_adhoc_canvas`.
  - `click_attaches_canvas_surface_and_focuses_file`.
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them; then run `npx tsc -b`; expect PASS.**
- [ ] **Step 5: Checkpoint.**

### Task 12: Remove the editor and the old board

**Files:**
- Delete:
  - **Components:** `ui/src/components/design/design-page.tsx`, `design-inspector.tsx`,
    `design-layers.tsx`, `design-view.tsx`, `design-board.tsx`, `design-board-page.tsx`.
  - **Libraries:** `ui/src/lib/design/parse.ts`, `edit.ts`, `render.ts`, `compose.ts`,
    `board.ts`, `export.ts`, `reference.ts`.
  - **Rewritten, not deleted:** `ui/src/components/design/board-overlay.tsx` and
    `ui/src/lib/design/board-overlay.ts` are the no-chat fallback since Dec 18. Outside any
    chat there's no column. They now hold the Task 9 shape and render `CanvasPane` over the
    window, with Esc to close. `DesignBoardPage` and its preload go.
  - **Tests:** every test file whose subject is deleted.
  - **Keep** `ui/src/lib/design/expand.fixture.json`, even though `compose.ts` goes.
    `server/tests/test_a_screen_uses_parts_by_reference.py` and Task 3's
    `test_the_server_parts_match_the_fixture.py` read it.
  - Then delete any other file under `ui/src/lib/design/` that `npx tsc -b` and a
    `grep -r "lib/design/<name>"` show is unused. Keep `system.ts` / `use-system.ts` /
    `assets.ts` / `frame.ts` / `detect.ts` only if something still imports them.
- Modify:
  - `ui/src/components/shell/workspace.tsx`: keep `<BoardOverlay />` (now the rewritten
    fallback); remove the `DesignBoardPage` preload.
  - `ui/src/components/shell/layout/tree.ts`: `"board"` stays in `SurfaceId` only if
    `looksLikeLayout` needs it to read stored layouts. Otherwise strip it with the existing
    retired-surface rule (`withoutSurfaces`).
  - `server/kith/api/routes/workspace.py`: remove the `PUT /workspace/file` route only if
    nothing else in the UI calls it (grep first).
- Test: the whole UI suite.

- [ ] **Step 1: Delete, then run `cd ui && npx tsc -b`.** Fix every import error by deleting or
  redirecting to the Task 9–11 modules. Never re-create removed behaviour.
- [ ] **Step 2: Run `npx vitest run` in full.** Expect it green, minus the deleted tests.
- [ ] **Step 3: Run `grep -rn "board-overlay\|DesignView\|parseDesign\|materialiseIds" ui/src`.**
  Expect no hits.
- [ ] **Step 4: Checkpoint.** `git status --short` shows deletions only under `ui/src/components/design` and
  `ui/src/lib/design`, plus this task's modifications.

### Task 13: The skill, the checker and the tool text

**Files:**
- Modify:
  - `server/skills/designing-a-screen/SKILL.md`. Per spec §7:
    - **Keep:** "Decide whether it is a mockup at all", the plan, "What makes a screen look
      designed", the defaults check, states, real words, icons, tokens, flex/grid.
    - **Remove:** "Name the parts", "Where handles matter", "After they have edited it", the
      "edits come back as a diff" claims, and every mention of the editor, inspector or
      `show_canvas`.
    - **Add a section "On the canvas"**, covering:
      - the working order from spec §4;
      - row titles and a "why" sticky per row;
      - directions as an A/B/C/D row;
      - a rework as a new page;
      - one shared stylesheet in the canvas folder, linked by every artboard;
      - sizes;
      - `interactive` for linked screens.
    - **Add a section "The artboard format"**, which states the rules in our own words. Its
      content is the format rules in spec §3 plus:
      - holes are dotted lookups only, and computed values come from `renderVals()`;
      - events are camelCase whole-value attributes;
      - set `sc-for` / `sc-if` hints;
      - `dc-import` uses no self-closing and no capitalised tags;
      - tweaks are levers, not copy, and few;
      - `data-props` is single-quoted JSON with `&amp;` / `&#39;` escapes;
      - links between artboards are `<a href>` styled as the button;
      - no network except Google Fonts css2;
      - a fixed root `w`×`h` for device/poster/email, and a fluid root with `fill` for pages.
      Keep the whole skill under its current 27,409 characters.
  - `server/skills/designing-a-screen/scripts/check_design.py`:
    - for a file inside a canvas folder, take `w`, `h`, `expand` and saved `props` from that
      folder's `canvas.json`;
    - for `.dc.html`, inject `<KITH_UI_DIST>/dc/support.js` (inline) and post `props` before
      measuring;
    - plain `.html` behaves as today.
  - `server/kith/tools/canvas.py` / `design.py` descriptions: final wording.
- Test:
  - `server/tests/test_the_designing_skill_teaches_the_canvas.py`. It asserts the skill:
    - mentions `canvas` `open`/`add`, `sc-for`, `dc-import` and `data-props`;
    - doesn't contain "inspector", "edits come back", `show_canvas` or `data-k=`;
    - is under 27,409 characters.
  - `server/tests/test_check_design_reads_the_canvas.py`, a unit test of the size/props lookup
    only. No Playwright.

- [ ] **Step 1: Write the failing tests.**
- [ ] **Step 2: Run them, expect failures.**
- [ ] **Step 3: Edit the skill, the checker and the descriptions.**
- [ ] **Step 4: Run them, plus `tests/test_a_tool_description_names_only_real_tools.py`; expect PASS.**
- [ ] **Step 5: Run the tool-choice eval against the baseline.**
  - Add three cases first:
    - "draw me three sign-in screens", which expects `canvas`;
    - "show me what you made", which expects `canvas`;
    - "make the second one denser", which expects an edit after `canvas` `read`.
  - Run as `evals/tool_choice/README` says, with the same model and samples as the Dec 6
    baseline.
  - Expect the multi-step score ≥ the baseline's −1.5 points (84.8%).
  - Record the numbers in the eval's results folder.
- [ ] **Step 6: Checkpoint.**

### Task 14: Full verification in the real window

**Files:**
- Create: `/private/tmp/claude-501/s/706186622287/scratchpad/canvas_probe.py`. This is a
  Playwright harness, and nothing under the repo.

- [ ] **Step 1: Build.**
  `cd ui && npm run build`, then confirm that `dist/dc/support.js` and `dist/dc/bridge.js`
  exist.
- [ ] **Step 2: Start a scratch server and seed it.**
  - Port 8741, with data and workspace under the scratchpad
    (`KITH_DATA_DIR`, `KITH_WORKSPACE`, `KITH_UI_DIST=<repo>/ui/dist`).
  - Seed three canvases with `canvases.open_or_create`:
    - a 3-artboard `.dc.html` sign-in flow, linked and interactive, with a colour tweak, an
      `sc-for` list and a `dc-import` card;
    - "Netwatch directions", with the four netwatch `.html` screens copied in;
    - a second canvas for the same product.
- [ ] **Step 3: Drive it with Playwright** at 1728×1117. **Abort every non-GET except** the canvas
  routes under test (`/api/canvas/*` PATCH and POST); no chat sends.
  - Open the Canvas surface beside a chat.
  - Screenshot the board fitted.
  - Change the tweak and screenshot.
  - Play the first artboard, click its link, and screenshot.
  - Open netwatch's ops console full-window. Screenshot it beside a raw-Chromium render of the
    same file.
  - Write to one artboard's file from Python, and confirm only that frame's `src` changed
    within 1.5s.
  - Add a sticky, and read the index back.
  - Toggle pick, click a button, and confirm the composer caption.
  - Open an old conversation's `show_board` card, by seeding a transcript in the scratch data
    dir.
- [ ] **Step 4: Run the server suite in a disposable mirror, then `npx tsc -b` and `npx vitest run`.**
  Report the exact counts. Expect only the known mirror-only failures.
- [ ] **Step 5: Ask before the live app.** Restarting the live app (rebuilding `ui/dist` is
  already done) needs his OK. Ask; then check spec "Done means" 1, 6 and 7 against a real Kith
  turn in his window, and screenshot them.

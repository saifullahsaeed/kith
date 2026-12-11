# The design canvas: Claude Design's model, inside Kith

*2026-12-09. This replaces the hand-edit loop in `2026-09-17-design-surface-design.md`.*

## Why

He wants Kith's design work to work the way Claude Design does:

- standalone, titled canvases of live artboards;
- Kith lays each one out and fills it frame by frame, while he watches beside the chat;
- the same component format: `{{holes}}`, `<sc-for>`, `<sc-if>`, `<dc-import>`, `data-props`
  tweaks, and links between artboards that play as a prototype.

He also asked for the old editor to be retired. Three corrections he made while this was being
written are folded in. The canvas is not one per project. The `.dc.html` runtime, tweak panels,
`<sc-for>` and prototype links are in scope. "Closer to Claude Design" means its real model,
checked against his own canvases.

**What Claude Design actually is.** Read from his account on 2026-12-09:

- **Canvases are standalone, one per piece of work.** He has 13, 8 of them for Sadeef, titled
  "Client portal — client side", "Fee set-up — design ideas", "Sadeef UI Standards", and so on.
- **Each canvas owns one folder.** It holds `canvas.json`, one `.dc.html` per artboard, shared
  stylesheets that every frame links (`sadeef-ui.css`, `portal.css`), and uploads.
- **Layout.** Rows of frames: 1440×900 screens, 720-wide emails, 390×844 phones. There are 80px
  between frames, a `title1` note above each row ("1 · Getting in"), and a teal sticky at the
  row's end explaining the row's decisions.
- **Frames link to each other** (`href="Approvals.dc.html"`). Those marked `is_interactive`
  play as a prototype.

**What the review on 2026-12-09 found in Kith's current surface:**

- **No hand edits.** No editor save was found across 341 design files, whether on disk, in git
  history, or in anything Kith read back. Revisions come as one sentence ("more compact",
  "light mode").
- **Two renderers.**
  - The canvas draws through a whitelist React renderer that drops scripts, so netwatch's ops
    console shows empty.
  - Media queries run against the window.
  - The inspector reads only inline styles.
  - Kith's checker renders a different thing from what he sees.
- **Kith has no control.**
  - The board is derived from whatever was last shown.
  - Kith can't place, size, title, group or page anything.
  - Notes are unreachable: placing one fails on a focus bug, and nothing reads them.
- **Use is falling.** Opens per month went 37, 21, 6, 0. The one clean design-to-build was
  netwatch: four directions, labelled A–D, then "well build it".

## Goals

1. **Many standalone canvases.** Each one has a title, pages, artboards, title notes and
   stickies, all in its own folder. None belongs to a repo, and a product can have any number.
   Kith creates, lists, opens and edits them through a `canvas` tool.
2. **Claude Design's artboard format, run by our own runtime.**
   - The format: `.dc.html` with `<x-dc>`, `<helmet>`, `{{dotted.holes}}`, bound attributes and
     camelCase events.
   - Control and composition: `<sc-if>`, `<sc-for>`, `<dc-import>`.
   - Logic: a `class Component extends DCLogic` with `props`, `state`, `setState` and the
     React-style lifecycle.
   - `data-props` with `$preview`.
   - Plain `.html` frames still render, so the 341 existing screens open.
3. **Tweaks.** A frame's `data-props` editors show as a Tweaks panel on the canvas:
   - the editor kinds are text, color (with swatch `options`), int, float, range, boolean and
     enum, with `section` grouping;
   - changing a tweak re-renders that frame live;
   - values are saved in the canvas, and Kith can read and set them.
4. **Prototype.**
   - `<a href="Other.dc.html">` moves Play to that artboard, either in place or full-window.
   - `href="#id"` scrolls within the artboard; `https://…` opens in the system browser.
   - Artboards marked `is_interactive` get a Play button.
   - A canvas can launch focused on one artboard.
5. **Frame by frame.** Kith lays out titled empty frames first, then writes them one at a time.
   Each frame redraws on its own within about a second of its file changing, whoever changed it.
6. **What you see is the file.** Every frame is a real browser rendering at its own size:
   scripts, fonts, classes and media queries all work. Kith's checker sees the same document.
7. **Beside the chat.** The canvas opens next to the conversation, not over it. Full-window is a
   toggle.
8. **"This" works.** His next message carries what he's looking at and has selected: the
   canvas, page, visible artboards, selected artboards, an element picked inside one, and new
   stickies.
9. **The editor is gone.** That covers the layers tree, inspector, drag-to-reorder, the
   whitelist renderer, and the skill text that existed only for editability.

## Non-goals

- **No WYSIWYG editing inside frames.** That means no typing over text, no properties panel,
  and no "wrap in flex". Tweaks are the only hand control inside a frame. This is the editor he
  asked to retire.
- **No comment threads, multiple viewers, shaders, print or PDF pagination, or "send to"
  exports.**
- **No uploading pictures by drag-and-drop** this round. Picture slots render as their tinted
  boxes.

## Anti-goals: failure even if it works

- **A frame that draws differently from its file.** This is the bug being removed, and it must
  not come back in a new form.
- **A screen that doesn't visibly change.** He judges by the window.
- **A tool Kith doesn't reach for.** Its results must make the next move obvious.
- **The canvas covering the chat while Kith works.**
- **Shipping Claude Design's own code.** The runtime is written here from the format's
  documented behaviour. Anthropic's `dc-runtime.js` / `app.js` are not copied, fetched or
  bundled.

## Constraints

- **Frames stay sealed.** A frame is HTML Kith wrote, and it can carry words fetched from the
  web. It runs in an iframe with `sandbox="allow-scripts"`, never `allow-same-origin`, so it
  can't reach the API with the app's token. Precedent: plugin frames
  (`/api/plugins/frame/<ticket>`, `domain/seal.py`, `lib/seal.ts`).
- **Old work keeps opening.**
  - The 341 existing plain-HTML screens must render, including ones using `<k-use>` parts and
    `--ds-*` / `--kith-*` tokens.
  - Past `show_board` / `show_canvas` calls must still open their designs.
- **Tool wording is measured.** Any change to tool descriptions reruns
  `server/evals/tool_choice` before shipping.
- **Two writers share one worktree.** Other sessions and Kith edit this repo. Build on the
  uncommitted Dec 6 pile without touching its unrelated files, and commit only when he says.
- **Verify in the real window**, never by checking the file alone.

## Approaches

- **A. Kith-authored canvas index, plain HTML frames.** Real control and a faithful render, but
  no components, tweaks or prototype. He rejected that gap.
- **B. Keep the derived board and add commands.** Layout stays split, and there are no pages or
  titles of Kith's own.
- **C. Claude Design's model and format, with our own runtime. Picked.**
  - Standalone canvases in their own folders, with the same `canvas.json` shape.
  - `.dc.html` artboards run by a runtime written here, plus tweaks and prototype play.
  - Plain `.html` still works.
  - The cost is writing and testing a runtime. The format is fully documented, and it gives Kith
    a component model, so reuse within a canvas no longer depends on `<k-use>`.

## The design

### 1. A canvas is a folder

- **Where.** `<workspace root>/canvases/<slug>/`. That's his own workspace (`~/Kith` by
  default), outside every repo. Agents in their own worktrees therefore write straight into it,
  and their frames show live with no mapping.
- **Slug.** Lower case, from the title (`Client portal — client side` becomes
  `client-portal-client-side`). A title already in use opens that canvas.
- **Contents:**
  - **`canvas.json`**, the index, in Claude Design's v3 shape. Keys kept as they are there:
    - `title`, `pages` `[{id, name}]`, `launch` (`{"view": "canvas", "page"?}` or
      `{"view": "focused", "file"}`), and `order`.
    - `boards`, keyed by file path relative to the folder, each `{x, y, w, h, title?, page?,
      expand?: "fill", is_interactive?, props?, locked?}`.
    - `notes`, keyed by id, each `{x, y, text, kind?: "title1", w?, maxW?, fill?: gray|red|
      orange|green|teal|blue|purple|pink, page?, by?: "kith"|"you"}`. A note with no `kind` is
      a sticky.
    - **Added for Kith:** `project` (an optional Kith project id: its design system and parts
      are offered to the frames), `created`, `updated`, and `props` on a board (the saved tweak
      values).
  - **One file per artboard.** A `.dc.html` is the default for new frames; `.html` also works.
  - **Support files** under the folder: shared `.css`, images, fonts, data `.json`, linked
    relatively.
- **Current canvas.** A conversation's current canvas is the last one it opened. `canvas` calls
  act on it unless they name another.
- **Writes.**
  - Index writes are atomic (replace-on-rename).
  - A write is refused if the index changed since the writer read it. The tool re-reads and
    retries once; the UI refetches.
  - His drag writes once, on release.
- **New files are never invisible.** Suppose a new artboard file appears in a canvas folder and
  isn't in its index. It's added at the end of the current page, titled from the file's
  `<title>` or else its name. The tool result says so, so Kith can `arrange` it.
- **Old designs.** A past `show_board` / `show_canvas` call opens a temporary, unsaved canvas of
  the files it named, wherever they are. Kith can copy old screens into a real canvas with
  ordinary file tools.

### 2. A frame is a sealed page served by URL

- **Serving.** `/api/canvas/frame/<ticket>/<path>`. The ticket is unguessable, issued over an
  authenticated POST, and scoped to one canvas folder (or, for a legacy view, to the folders its
  files are in).
  - Opaque-origin subresource requests carry `Sec-Fetch-Site: cross-site` and `Origin: null`. So
    this prefix is gated by the ticket alone, not the same-origin check.
  - Responses carry `Access-Control-Allow-Origin: *` so fonts load.
  - The ticket is the only gate, so it must be unguessable. Never a stable path.
- **The frame.** `<iframe src=…>` with `sandbox="allow-scripts"`.
- **What's added when serving:**
  - **To every frame:** the bridge script (§6).
  - **Where a frame asks:** `./support.js`, our runtime, is served for any `<script
    src="./support.js">`. That's the same line Claude Design artboards carry, so one of theirs
    copied in also runs.
  - **To a plain `.html` frame:** the linked project's design-system tokens as `:root` custom
    properties (`--ds-*`, plus Kith's nine `--kith-*`), and its `<k-use>` parts expanded on the
    server, using the Python port already in `check_design.py`.
- **Content policy.**
  - Allowed: scripts from inline and the ticket, styles from inline, the ticket and
    `fonts.googleapis.com`, fonts from the ticket, `fonts.gstatic.com` and `data:`, images from
    the ticket and `data:`/`blob:`.
  - Denied: `connect-src` (except the ticket, so a frame can `fetch` its own `.json`), and
    `frame-src`, `form-action` and `base-uri`, all none.
  - `https://` links in a frame go to the system browser through the bridge. They never navigate
    the frame.
- **Size.**
  - **Width.** A frame is `w` CSS pixels wide and scaled visually, so media queries and `100vw`
    see its own width.
  - **Height, by kind of frame:**
    - **A page** (`expand: "fill"`) is fluid and grows to its content height, reported by the
      bridge, up to 6000px.
    - **A fixed artboard** (a device, a poster, an email) is clipped at `h`, and the canvas
      marks any overflow.
    - **A plain `.html` file** that doesn't say its size gets 1200 wide, as today.
- **Errors.** The bridge reports script errors, runtime errors (an unknown hole, a bad
  `data-props`, a failed `<dc-import>`) and failed asset loads. The frame shows a badge, and Kith
  sees them in `canvas read` and in view context.
- **Performance.** Only frames near the viewport are live. Others show a cached snapshot, or a
  titled placeholder if they've never been drawn. A 54-artboard canvas must pan smoothly.
- **The checker agrees.** `check_design.py` renders the same served document, runtime included,
  so its screenshots match the canvas.

### 3. The runtime (`support.js`, written here)

It implements `format.md`'s documented behaviour; that file is quoted into the skill. Built as
its own small bundle (`ui/src/dc-runtime/`, built to a file the server serves). Preact is
allowed inside it.

- **Template.** The `<x-dc>` content is the template, and `<helmet>` content is hoisted into
  `<head>`.
- **Holes.**
  - `{{ path }}` is a dotted lookup only: no expressions, plus literals `true`, `false`, numbers
    and quoted strings.
  - An unknown path renders empty and is reported.
- **Attributes.**
  - `x="literal"` is a string.
  - `x="{{ path }}"` is the raw value.
  - `x="a {{p}} b"` is interpolated.
  - `class` maps to `className` and `for` to `htmlFor`.
  - camelCase `on*` attributes bind handlers.
- **Control flow.**
  - `<sc-if value hint-placeholder-val>` branches.
  - `<sc-for list as hint-placeholder-count>` repeats, with `{{$index}}` in scope.
- **`<dc-import name=… hint-size=…>`** mounts the sibling `<name>.dc.html` as a child component.
  Its other attributes become props, kebab-case to camelCase. Imports cycle-check and stop at
  depth 8.
- **Logic.** `class Component extends DCLogic`, classic JS, with `this.props`, `state`,
  `setState`, `forceUpdate`, `componentDidMount` and `componentDidUpdate`. `renderVals()` feeds
  the template.
- **`data-props`.** Single-quoted JSON with HTML entities decoded. `$preview` gives the
  preferred size. Defaults seed only the Tweaks editor; the canvas passes saved `props` into
  `this.props`.
- **Links.**
  - A click on `<a href="X.dc.html">` (relative, or `/`-rooted at the canvas folder) is sent to
    the parent, which moves Play.
  - `#id` scrolls.
  - `https://` goes out through the bridge.

### 4. Kith's control: the `canvas` tool

The tool takes plural arguments. Every result returns the resulting layout (pages, artboards
with sizes, positions and titles, notes) rather than "ok".

| action | does |
|---|---|
| `list` | Canvases in his workspace: title, slug, artboard count, updated. |
| `open` | `title` (or `slug`): opens the canvas, creating it if new, beside the chat and makes it current. Optional `page`, `project`. |
| `add` | `artboards: [{file, title, size, page?, row?, interactive?, fill?}]`. `size` is a preset (`desktop` 1440×900, `laptop` 1280×800, `tablet` 834×1194, `mobile` 390×844, `email` 720×900) or `{w,h}`. Placed at the end of its `row` (a title note's id) or of the page: 80px between frames, rows 500px apart below a 223px title band, never overlapping. The file may not exist yet; then it shows a titled "drawing…" placeholder. |
| `arrange` | `artboards: [{file, x?, y?, w?, h?, title?, page?, interactive?, fill?}]`. |
| `remove` | `files`: takes artboards off the canvas, and deletes their files only if `delete: true`. |
| `pages` | `add` / `rename` / `remove` (a page must be empty to be removed). |
| `note` | `notes: [{id?, text, kind: "title1"\|"sticky", near?: file\|row, fill?, page?}]`. |
| `tweak` | `artboards: [{file, props: {…}}]`: sets saved tweak values. |
| `focus` | `file` or `page`: moves his view to it and fits it; `play: true` opens it in Play. |
| `read` | The layout, his stickies since Kith last read, tweak values he changed, per-artboard errors and overflow, and what he's looking at now. |

- **From an agent or an unattended turn**, `open`, `focus` and `play` only put a dot on the
  canvas. They never move his screen.
- **The `design` tool keeps** `read` / `update` for a project's design system and `icons`.
  `design` `show`, `show_canvas` and `show_board` translate through `aliases.RETIRED` to
  `canvas` `open` with an ad-hoc title, followed by `add`.
- **The skill teaches the working order**, taken from the Design type:
  1. `open` with a real title;
  2. `add` every planned artboard and the row titles, so he sees the plan as empty frames;
  3. write the shared stylesheet first;
  4. write the artboards one at a time, each rendering before the next is written;
  5. end each row with a sticky saying why.
  A whole rework goes on a new page ("Round 2"); a small tweak edits in place. Directions are a
  row titled A/B/C/D.

### 5. What he sees

- **Placement.** The canvas pane opens to the right of the chat, about two-thirds of the width,
  resizable. One button makes it full-window and back. Closing keeps its state. `Esc` leaves
  full-window, Play or focus, and never closes a canvas with work in it.
- **Chrome:** the title, a canvas switcher (the list, recent first, with a first-frame
  thumbnail), page tabs, zoom percentage, fit, Play for interactive artboards, close.
- **Opening view.** It opens fitted to the current page, so titles are readable.
- **Artboards.**
  - Each shows a name strip with its title, size, and error or overflow badges.
  - Click selects; shift-click adds to the selection. Drag moves, and the move is saved.
  - Double-click opens it full-window at 1:1, live.
  - Play runs the prototype: links move between artboards, and the strip shows where you are
    with a back control.
- **Tweaks.** A selected artboard with editable `data-props` shows a Tweaks button. The panel
  lists the controls by `section`. A change re-renders live and saves to `props`.
- **Notes.** Title notes render as one bold 72px line. Stickies are coloured cards he can add
  (double-click empty canvas), edit and move; his are marked as his.
- **Picking an element.** A pick mode highlights elements inside a live artboard. A click selects
  one and adds a caption to the composer, the way the browser's pick does (`lib/browser-pick.ts`,
  kept inert).
- **In the chat.** A turn that touched a canvas shows a strip under the reply: the canvas title,
  plus small live thumbnails of the artboards it added or changed. Clicking one opens the canvas
  focused on it.
- **The file viewer** shows `.html` and `.dc.html` through the same sealed frame and runtime.

### 6. What reaches Kith: view context, and the bridge

- **The record.** While a canvas is open, each message he sends carries:

  ```
  {canvas, page, visible: [file…], selected: [file…], picked: {file, selector, text}?,
   notes: [new or changed stickies by him], tweaks: [files whose props he changed], errors: [file…]}
  ```

  The server makes it one compact `[On the canvas] …` line at the head of his message. It's
  labelled as data from the window, never as instructions.
- **The bridge script, inside each frame.** It reports height, overflow, errors, picks (only
  while the parent's pick mode is on) and link clicks, over `postMessage`. The parent treats
  everything it reports as untrusted, since the frame's own scripts can forge messages: it
  validates the shapes and renders text inert.

### 7. What is removed

- **UI:**
  - the components `design-page.tsx`, `design-inspector.tsx`, `design-layers.tsx` and
    `design-view.tsx`;
  - the libraries `parse.ts`, `edit.ts`, `render.ts`, `compose.ts` (now on the server) and
    `board.ts`'s arrangement model;
  - the editor's PNG export;
  - their tests.
- **Rewritten:** `design-board.tsx` becomes the canvas pane, and `designs-in-turn.tsx` the chat
  strip.
- **The skill** `designing-a-screen`:
  - **Keeps** its judgement half.
  - **Drops** the editability dialect: `data-k` handles, "where handles matter", the editor
    sections, and the false "your edits come back as a diff".
  - **Gains** the canvas workflow (§4), the `.dc.html` format (holes, `sc-for` / `sc-if` /
    `dc-import`, events, tweaks as levers not copy, links), and layout conventions.
  - **Tokens, flex/grid layout and icons from the set stay.**
- **Tool text.**
  - The `design` description loses `show` and the canvas prose; `canvas` is new.
  - The eval reruns before this ships.

## Left to the builder

- How change detection works, as long as a frame redraws within about a second whoever wrote it.
- How the runtime is compiled (Preact or hand-rolled), and its internal structure.
- How snapshots for off-screen frames are made and cached.
- The bridge's message shapes.
- Which files under `lib/design/` are dead.

## Done means

All of these are seen in the real desktop window, with screenshots set side by side:

1. He asks for "the sign-in flow, three screens". A new canvas opens beside the chat with a
   titled row of three empty frames, which fill one at a time while the chat stays usable.
2. Two canvases made for the same product both appear in the switcher and in `canvas list`.
3. A `.dc.html` artboard using `{{holes}}`, `<sc-for>`, `<sc-if>`, a `<dc-import>`, an `onClick`
   state change and a colour tweak renders correctly. Changing the tweak in the panel recolours
   it live, and `canvas read` shows the value.
4. Two interactive artboards joined by a link: Play on the first, click the link, and the second
   shows.
5. Netwatch's ops console, a plain `.html` file, matches the raw file in Chromium: charts, table
   and KPIs present.
6. He selects an artboard and types "make this denser". Kith changes that file, and only that
   frame redraws.
7. He writes a sticky, and Kith's next turn sees it.
8. He picks a button inside a frame. The caption lands in the composer.
9. A past conversation's old canvas card still opens its designs.
10. The tool-choice eval is no worse than the baseline. The server suite (in a mirror),
    `tsc -b` and vitest are all green.

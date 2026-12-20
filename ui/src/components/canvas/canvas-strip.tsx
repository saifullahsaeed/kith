/**
 * The canvas in a reply: one quiet row under a turn that touched a canvas — its title, and small
 * live thumbnails of the artboards the turn added or changed.
 *
 * "Canvas" is what the person and Kith call it. The name used to belong to the ```html fence, then
 * to the derived design board; a canvas is a titled folder of artboards now (`canvas` tool), and
 * this is where a turn's work on one shows.
 *
 * ── Why this is not the tool result ─────────────────────────────────────────────────────────
 *
 * Tool calls are grouped into a chain and the chain is a closed disclosure — a turn reads
 * "3 tasks · 12 commands · 1 skill · 5 files", one line, shut. So he made eight screens, the app
 * held a live thumbnail of every one of them, and what a person saw was a sentence containing
 * the word "attached". A design is the output — the reason the turn happened — and it belongs at
 * the level of the answer, next to the prose about it, open. A tool row only links here
 * (`CanvasLinks`), opening the canvas the same way.
 *
 * ── The envelope, which this file got wrong first time ──────────────────────────────────────
 *
 * `part.result` is not what the tool returned; it is `{ok, result}` around it. Reading the outer
 * object made every field `undefined`, the guard rejected every part, and the strip rendered
 * nothing at all — for a week, with no error anywhere. `unwrap` is in `lib/tool-envelope.ts`
 * because this was the second time it happened.
 *
 * ── Why it reads the parts rather than being handed them ────────────────────────────────────
 *
 * The message already holds every call it made, with arguments and results. Anything else — an
 * adapter field, a side channel from the stream — would be a second copy of a fact the transcript
 * already carries, and would be missing on every turn that happened before it was added. Read
 * this way, a conversation from last week shows its designs too: an old `show_canvas` /
 * `show_board` / `add_deliverable` opens as a temporary canvas of the files it named.
 *
 * ── The thumbnails ──────────────────────────────────────────────────────────────────────────
 *
 * Each is the canvas's own sealed frame (`CanvasFrame`) at thumbnail scale, so a screen looks here
 * as it does on the canvas. Inert — the click is the thumbnail's, and opens the canvas on that
 * artboard — and silent: only the canvas says what its frames did. A thread holds many turns, so
 * one strip runs at most four frames and says how many more there are, and runs them only while
 * it is within about a screen of the chat's visible part; further off, they are drawn still.
 */
import { Frame } from "lucide-react";
import { useAuiState } from "@assistant-ui/react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { CanvasFrame } from "@/components/canvas/canvas-frame";
import { useShowCanvas } from "@/components/design/canvas-panel";
import { fetchConversation } from "@/lib/backend";
import { fetchCanvas, presentIn, ticketFor, type CanvasBoard, type CanvasIndex } from "@/lib/canvas/api";
import { adhocOf, canvasKey, type AdhocCanvas, type CanvasRef } from "@/lib/design/canvas-panel";
import { useConversationId } from "@/lib/conversation";
import { looksLikeADesign } from "@/lib/design/detect";
import { keys } from "@/lib/query-keys";
import { unwrap } from "@/lib/tool-envelope";
import { legacyCall } from "@/lib/tool-legacy";

/** A canvas a turn touched: what opens, what to call it, and the artboards to show. */
export interface Touched {
  canvas: CanvasRef;
  title: string;
  /** A saved canvas's artboards the turn added or changed, by their names on it. A temporary
   *  view's are its files, named as its ticket names them, so they are not listed here. */
  files: string[];
}

/** How many frames one strip runs. */
const LIVE = 4;
/** The chat's scrolling box, which the strip's distance from view is measured in. */
const THREAD = '[data-slot="aui_thread-viewport"]';
/** A thumbnail's height, and the widest one may be. */
const THUMB_H = 96;
const THUMB_W = 176;
/** Taller than this many times its width, an artboard is a long page rather than a screen. */
const TALLEST = 2.5;
const ORIGIN = { x: 0, y: 0 };
const nothing = () => {};

/**
 * The project of the conversation a message belongs to — the anchor for a design whose result
 * did not name one, so its relative path is found in the right folder.
 *
 * A cache read only: the pane has already fetched this record, and it is the whole transcript.
 */
export function useConversationProject(): number | null {
  const id = useConversationId();
  const { data } = useQuery({
    queryKey: keys.conversation(id),
    queryFn: () => fetchConversation(id),
    enabled: false,
  });
  return data?.projectId ?? null;
}

// ---------------------------------------------------------------------------------- reading

type Part = { type?: unknown; toolName?: unknown; args?: unknown; result?: unknown };
type Row = Record<string, unknown>;

/** A design an old call showed, before canvases were folders. */
interface Shown {
  file: string;
  title: string;
  /** The board it was on: `chat-<id>`, `adhoc-<id>` (a temporary view `canvas` open made), or
   *  `task-<id>` from an older show or an `add_deliverable`. */
  board: string;
  projectId: number | null;
  /** The note he showed it with — the view's title. */
  note?: string;
}

const text = (value: unknown): string => (typeof value === "string" ? value : "");

/** An artboard named by a call, as the canvas names it: an absolute path inside its folder, or the
 *  name itself. Matched against the canvas's own names, the longest that the path ends with. */
function nameOn(names: string[], given: string): string | null {
  if (names.includes(given)) return given;
  return names.filter((name) => given.endsWith(`/${name}`)).sort((a, b) => b.length - a.length)[0] ?? null;
}

/** The files a call wrote: `write_file`'s path, and each of `edit_files`' edits (a `path` beside
 *  them is the default for any edit that names none, as the server reads it). */
function writtenBy(name: string, args: Row): string[] {
  if (name === "write_file") return [text(args.path)].filter(Boolean);
  if (name !== "edit_files") return [];
  const fallback = text(args.path);
  const edits = Array.isArray(args.edits) ? (args.edits as Row[]) : [];
  return (edits.length ? edits.map((one) => text(one?.path) || fallback) : [fallback]).filter(Boolean);
}

/** `path` as a name inside a canvas's folder, or null. A call may spell the folder another way
 *  than the canvas does — macOS's `/private` in front, or relative to the workspace — so past an
 *  exact prefix, its last two parts (`canvases/<slug>`) are what is matched. */
function inFolder(folder: string, path: string): string | null {
  const base = folder.replace(/\/+$/, "");
  if (!base) return null;
  if (path.startsWith(`${base}/`)) return path.slice(base.length + 1);
  const tail = `/${base.split("/").slice(-2).join("/")}/`;
  const at = `/${path}`.lastIndexOf(tail);
  return at >= 0 ? `/${path}`.slice(at + tail.length) : null;
}

/** An old show call's designs: `show_canvas` and `show_board`, and `canvas` open with files, which
 *  reads back as `show_canvas`. */
function shownBy(args: Row, row: Row): Shown[] {
  // Today's result names its board. An older one was about a task, named by `args.id`, and its
  // board is that task's — the same name it always had.
  const taskId = Number(args.id);
  const board = text(row.board) || (args.id != null && Number.isFinite(taskId) ? `task-${taskId}` : "");
  if (!board || !Array.isArray(row.designs)) return [];
  const projectId = typeof row.project_id === "number" ? row.project_id : null;
  const note = text(args.note) || undefined;
  return row.designs.flatMap((one: unknown) => {
    const design = (one ?? {}) as Row;
    if (typeof design.file !== "string" || !looksLikeADesign("file", design.file)) return [];
    return [{ file: design.file, title: String(design.title ?? design.file), board, projectId, note }];
  });
}

/** A design attached to a task, from before tasks were removed. */
function attachedBy(row: Row): Shown[] {
  const { kind, content, task_id: taskId } = row;
  if (typeof kind !== "string" || typeof content !== "string") return [];
  if (typeof taskId !== "number" || !looksLikeADesign(kind, content)) return [];
  const projectId = typeof row.project_id === "number" ? row.project_id : null;
  return [{ file: content, title: String(row.title ?? content), board: `task-${taskId}`, projectId }];
}

/**
 * The canvases these calls touched, in the order the turn touched them.
 *
 * `every` is a tool row's question — any call naming a saved canvas links to it. The strip asks
 * about the canvases the turn put in front of him, added to or changed: `open`, `add`, `tweak`'s
 * artboards, and `write_file` / `edit_files` into the folder of a canvas a `canvas` call named in
 * the same turn. A turn that changes a canvas's files without naming it gets no strip.
 */
export function touchedBy(parts: readonly unknown[], fallback: number | null, every = false): Touched[] {
  /** Every saved canvas a call named, in the order they were first named. */
  const named = new Map<string, { title: string; folder: string; names: Set<string>; put: boolean; files: string[] }>();
  const written: string[] = [];
  const shown: Shown[] = [];
  for (const one of parts) {
    const part = (one ?? {}) as Part;
    if (part.type !== "tool-call" || typeof part.toolName !== "string") continue;
    const { value, failed } = unwrap(part.result);
    if (failed || !value || typeof value !== "object" || Array.isArray(value)) continue;
    const row = value as Row;
    const { name, args } = legacyCall(part.toolName, (part.args ?? {}) as Row);
    if (name === "show_canvas" || name === "show_board") shown.push(...shownBy(args, row));
    else if (name === "add_deliverable") shown.push(...attachedBy(row));
    else if (name === "write_file" || name === "edit_files") {
      if (typeof row.error !== "string") written.push(...writtenBy(name, args));
    } else if (name === "canvas") {
      const about = (row.canvas ?? {}) as Row;
      const slug = text(about.slug);
      const action = text(args.action).trim();
      if (!slug || row.temporary === true) continue;
      const names = Array.isArray((row.layout as Row | undefined)?.artboards)
        ? ((row.layout as Row).artboards as Row[]).map((board) => text(board?.file)).filter(Boolean)
        : [];
      // A lone object is a list of one, as the server takes it (`canvas._objects`).
      const given = Array.isArray(args.artboards) ? args.artboards : args.artboards ? [args.artboards] : [];
      const touched =
        action === "add" || action === "tweak"
          ? (given as Row[]).flatMap((board) => {
              const on = nameOn(names, text(board?.file));
              return on ? [on] : [];
            })
          : [];
      // Pages that landed in its folder unnamed, which this call put on the canvas (`_result`).
      const adopted = Array.isArray(row.adopted) ? row.adopted.filter((file): file is string => typeof file === "string") : [];
      const was = named.get(slug);
      named.set(slug, {
        title: text(about.title) || was?.title || slug,
        folder: text(about.folder) || was?.folder || "",
        names: new Set([...(was?.names ?? []), ...names]),
        put: !!was?.put || every || action === "open" || action === "add",
        files: [...(was?.files ?? []), ...touched, ...adopted],
      });
    }
  }

  // A write counts once the turn has named the canvas, before the write or after it.
  for (const path of written) {
    for (const canvas of named.values()) {
      const on = inFolder(canvas.folder, path);
      if (on && canvas.names.has(on)) canvas.files.push(on);
    }
  }
  const saved = [...named]
    .filter(([, canvas]) => canvas.put || canvas.files.length)
    .map(([slug, canvas]): Touched => ({ canvas: { slug }, title: canvas.title, files: [...new Set(canvas.files)] }));

  // Attached and then shown in the same turn is one design, not two; one view per board.
  const unique = shown.filter((one, at) => shown.findIndex((other) => other.file === one.file) === at);
  const boards = [...new Set(unique.map((one) => one.board))];
  const temporary = boards.map((board): Touched => {
    const on = unique.filter((one) => one.board === board);
    const note = on.find((one) => one.note)?.note;
    return {
      canvas: adhocOf({
        board,
        projectId: on.find((one) => one.projectId != null)?.projectId ?? fallback,
        title: note,
        designs: on.map(({ file, title }) => ({ file, title })),
      }),
      title: note || (on.length === 1 ? on[0].title : `${on.length} designs`),
      files: [],
    };
  });
  return [...saved, ...temporary];
}

// ---------------------------------------------------------------------------------- drawing

/**
 * Whether `box` is within about a screen of the chat's visible part — the one-screen margin on
 * the chat's own scrolling box, since a margin on the window's would stop at the chat's edge.
 * With no observer to ask, nothing can be said, so it is near, as it always was.
 */
function useNear(box: HTMLElement | null): boolean {
  const [near, setNear] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (!box || typeof IntersectionObserver === "undefined") return;
    // A batch holds every change since the last, oldest first: where it is now is the last.
    const observer = new IntersectionObserver((entries) => setNear(!!entries.at(-1)?.isIntersecting), {
      root: box.closest(THREAD),
      rootMargin: "100% 0px",
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, [box]);
  return near;
}

export function CanvasStrip() {
  const fallback = useConversationProject();
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const near = useNear(box);
  /* One subscription returning one string, for the reason `ActivityRun` gives: the state selector
   * compares by identity, so building an array here would be a new array every render and
   * therefore a render every render, on a thread that re-renders per streamed chunk. Stringified
   * whole, never joined by a separator: titles contain any separator, and a split that shattered
   * the JSON once took the whole conversation down to its error boundary. */
  const packed = useAuiState((state) => JSON.stringify(touchedBy(state.message.parts, fallback)));
  let touched: Touched[] = [];
  try {
    touched = JSON.parse(packed) as Touched[];
  } catch {
    touched = [];
  }
  // The same reads its thumbnails make, so an artboard taken off since holds no frame of the four.
  const slugs = touched.flatMap((one) => ("slug" in one.canvas && one.files.length ? [one.canvas.slug] : []));
  const read = useQueries({ queries: slugs.map((slug) => ({ queryKey: keys.canvas(slug), queryFn: () => fetchCanvas(slug) })) });
  if (!touched.length) return null;
  const boardsOf = new Map(slugs.map((slug, at) => [slug, read[at]?.data?.index.boards]));
  const running = (one: Touched): number => {
    if ("adhoc" in one.canvas) return one.canvas.adhoc.files.length;
    const boards = boardsOf.get(one.canvas.slug);
    // Until it is read, every artboard the turn named; then only those still on it.
    return boards ? one.files.filter((file) => boards[file]).length : one.files.length;
  };

  // Four frames between them, in the order the turn touched them.
  let left = LIVE;
  return (
    <div ref={setBox} className="mt-3 flex flex-col gap-3">
      {touched.map((one) => {
        const live = Math.min(left, running(one));
        left -= live;
        return <Strip key={canvasKey(one.canvas)} touched={one} live={live} near={near} />;
      })}
    </div>
  );
}

/** One canvas: its title, which opens it, and the thumbnails, which open it on their artboard. */
function Strip({ touched, live, near }: { touched: Touched; live: number; near: boolean }) {
  const show = useShowCanvas();
  const open = (file?: string) => show(touched.canvas, false, file ? { file } : undefined);
  const { canvas } = touched;
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <button
        type="button"
        onClick={() => open()}
        title="Open the canvas"
        className="text-muted-foreground hover:text-foreground text-ui-sm inline-flex max-w-full items-center gap-1.5 self-start transition-colors"
      >
        <Frame className="size-3.5 shrink-0" aria-hidden />
        <span className="truncate">{touched.title}</span>
      </button>
      {"slug" in canvas ? (
        touched.files.length ? (
          <SavedThumbs slug={canvas.slug} files={touched.files} live={live} near={near} onOpen={open} />
        ) : null
      ) : (
        <TemporaryThumbs adhoc={canvas.adhoc} live={live} near={near} onOpen={open} />
      )}
    </div>
  );
}

interface ThumbsOf {
  live: number;
  /** Whether the strip is near enough to view to run its frames. */
  near: boolean;
  onOpen: (file?: string) => void;
}

function SavedThumbs({ slug, files, live, near, onOpen }: ThumbsOf & { slug: string; files: string[] }) {
  const { data } = useQuery({ queryKey: keys.canvas(slug), queryFn: () => fetchCanvas(slug) });
  const { data: ticket } = useQuery({
    queryKey: keys.canvasTicket(slug),
    queryFn: () => ticketFor(slug),
    staleTime: Infinity,
    // A refusal is the same refusal the second time.
    retry: false,
    enabled: live > 0,
  });
  // A canvas that can no longer be read keeps its title, which still opens it and says why.
  if (!data) return null;
  // An artboard taken off since is not one to show.
  const on = files.filter((file) => data.index.boards[file]);
  return <Thumbs index={data.index} files={on} versions={data.files} base={ticket?.base ?? null} live={live} near={near} onOpen={onOpen} />;
}

function TemporaryThumbs({ adhoc, live, near, onOpen }: ThumbsOf & { adhoc: AdhocCanvas }) {
  const project = adhoc.project ?? null;
  const { data: ticket } = useQuery({
    queryKey: keys.canvasTicket(canvasKey({ adhoc }), project),
    queryFn: () => ticketFor({ files: adhoc.files.map((one) => one.file), project, title: adhoc.title }),
    staleTime: Infinity,
    retry: false,
    enabled: live > 0,
  });
  if (!live) return <More count={adhoc.files.length} onOpen={() => onOpen()} />;
  // The view names its pages by their path under the files' common folder: those names are what
  // its focus takes, so the thumbnails are read from it, never matched to the files by position.
  if (!ticket?.index) return null;
  return (
    <Thumbs
      index={ticket.index}
      files={ticket.index.order}
      versions={presentIn(ticket.index)}
      base={ticket.base}
      live={live}
      near={near}
      onOpen={onOpen}
    />
  );
}

function Thumbs({
  index,
  files,
  versions,
  base,
  live,
  near,
  onOpen,
}: ThumbsOf & {
  index: CanvasIndex;
  files: string[];
  /** The files' versions: a file with none is missing. */
  versions: Record<string, string>;
  base: string | null;
}) {
  const running = files.slice(0, live);
  return (
    <div className="flex flex-wrap items-end gap-2">
      {running.map((file) => (
        <Thumb
          key={file}
          file={file}
          board={index.boards[file]}
          version={versions[file]}
          base={base}
          running={near}
          onOpen={() => onOpen(file)}
        />
      ))}
      <More count={files.length - running.length} onOpen={() => onOpen()} />
    </div>
  );
}

function More({ count, onOpen }: { count: number; onOpen: () => void }) {
  if (count <= 0) return null;
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={`${count} more on the canvas`}
      className="text-muted-foreground hover:text-foreground text-ui-xs self-center px-1 tabular-nums transition-colors"
    >
      +{count}
    </button>
  );
}

function stem(file: string): string {
  const name = file.split("/").pop() ?? file;
  return name.replace(/\.dc\.html$/i, "").replace(/\.html?$/i, "");
}

/** One artboard, as the canvas draws it, small enough to sit in a row. A screen's whole frame fits
 *  the box: a phone is a narrow thumbnail, not a cropped wide one. A long page — one that grows to
 *  its content, or is drawn taller than a screen — is the row's width, cropped to its top, as the
 *  old strip had it: fitted whole, 1440×6000 was a 23px sliver, and a page is known by its top. */
function Thumb({
  file,
  board,
  version,
  base,
  running,
  onOpen,
}: {
  file: string;
  board: CanvasBoard;
  version: string | undefined;
  base: string | null;
  /** Whether its frame runs; otherwise it is drawn still, in the same box. */
  running: boolean;
  onOpen: () => void;
}) {
  const long = board.expand === "fill" || board.h > board.w * TALLEST;
  const zoom = long ? THUMB_W / board.w : Math.min(THUMB_H / board.h, THUMB_W / board.w);
  const title = board.title || stem(file);
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={title}
      title={title}
      className="relative shrink-0 overflow-hidden rounded-md shadow-sm transition-shadow hover:shadow-md"
      style={{ width: Math.round(board.w * zoom), height: Math.min(THUMB_H, Math.round(board.h * zoom)) }}
    >
      {/* A picture of the page: nothing in it can be clicked or tabbed to, and it never reports.
          Its name strip sits above the frame, outside this box. */}
      <div className="pointer-events-none" inert>
        <CanvasFrame
          file={file}
          board={board}
          zoom={zoom}
          at={ORIGIN}
          version={version}
          base={base}
          live={running}
          visible={running}
          selected={false}
          through={false}
          pickOn={false}
          epoch={0}
          onRest={nothing}
          onLink={nothing}
          onPick={nothing}
          onPointerDown={nothing}
        />
      </div>
    </button>
  );
}

/** A tool row's way onto the canvases its call touched: opened as the strip opens them. */
export function CanvasLinks({ touched }: { touched: Touched[] }) {
  const show = useShowCanvas();
  if (!touched.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {touched.map((one) => (
        <button
          key={canvasKey(one.canvas)}
          type="button"
          onClick={() => show(one.canvas, false, one.files.length ? { file: one.files[0] } : undefined)}
          title="Open the canvas"
          className="text-muted-foreground hover:text-foreground hover:bg-accent text-ui-xs inline-flex max-w-full items-center gap-1.5 rounded-md px-2 py-1 ring-1 ring-border/60 transition-colors"
        >
          <Frame className="size-3.5 shrink-0" aria-hidden />
          <span className="truncate">{one.title}</span>
        </button>
      ))}
    </div>
  );
}

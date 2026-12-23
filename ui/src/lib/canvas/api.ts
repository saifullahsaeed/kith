/**
 * The window's side of the canvas routes (`server/kith/api/routes/canvas.py`), and the shape of
 * the index they carry.
 *
 * A canvas is a folder: `canvas.json` (Claude Design's v3 shape, plus Kith's keys) and one file
 * per artboard. The window reads it whole (`fetchCanvas`), asks once for a ticket its frames load
 * under (`ticketFor`), writes back only what he does by hand (`patchCanvas`), and says what each
 * frame did (`reportFrame`), which is how Kith's `canvas read` learns mid-turn whether a frame drew.
 */

import { readDataProps, type DataProps } from "@/dc-runtime/props";

export interface CanvasPage {
  id: string;
  name: string;
}

export interface CanvasBoard {
  x: number;
  y: number;
  w: number;
  h: number;
  title?: string;
  page?: string;
  /** A page frame: it grows to its content's height, up to 6000px. */
  expand?: "fill";
  is_interactive?: boolean;
  props?: Record<string, unknown>;
  locked?: boolean;
  /** An ad-hoc view's page deleted since it was shown: drawn as its placeholder. */
  missing?: boolean;
  /** A temporary view's page that declared no size: its width is a default, and the window
   *  widens it once to its content if that is wider (up to 2560). Never on a saved canvas. */
  widens?: boolean;
}

export type StickyFill = "gray" | "red" | "orange" | "green" | "teal" | "blue" | "purple" | "pink";

export interface CanvasNote {
  x: number;
  y: number;
  text: string;
  /** A row title. Without a kind, a note is a sticky. */
  kind?: "title1";
  w?: number;
  maxW?: number;
  fill?: StickyFill;
  page?: string;
  by?: "kith" | "you";
}

export interface CanvasIndex {
  v?: number;
  title: string;
  pages: CanvasPage[];
  launch?: { view: "canvas"; page?: string } | { view: "focused"; file: string };
  boards: Record<string, CanvasBoard>;
  order: string[];
  notes: Record<string, CanvasNote>;
  project?: number | null;
  created?: string;
  updated?: string;
}

/** An ad-hoc view's pages that are still there, as a canvas's `files`, with no version to tell
 * them apart: a page deleted since it was shown has none, so it draws as missing. */
export function presentIn(index: CanvasIndex): Record<string, string> {
  return Object.fromEntries(index.order.filter((file) => !index.boards[file]?.missing).map((file) => [file, ""]));
}

/** One canvas as the window reads it. `files` is `{path: "size:mtime_ns"}` for every file in its folder. */
export interface CanvasData {
  index: CanvasIndex;
  version: string;
  files: Record<string, string>;
}

/** A row of the canvas list. */
export interface CanvasSummary {
  slug: string;
  title: string;
  artboards: number;
  updated: string;
}

/** Where a canvas's frames load from: `base + file`. An ad-hoc view also gets its laid-out index. */
export interface Ticket {
  ticket: string;
  base: string;
  index?: CanvasIndex;
}

/** Pages outside any canvas, by absolute path: a temporary view, saved nowhere. */
export interface AdhocTarget {
  files: string[];
  project?: number | null;
  title?: string;
}

export interface FrameError {
  kind: string;
  message: string;
}

/** What a frame did: its whole state, which replaces the last report for that file. */
export interface FrameReport {
  file: string;
  file_version: string;
  /** Every error since the frame loaded, not just the newest. */
  errors: FrameError[];
  overflow: boolean;
  height: number | null;
}

export interface ArrangeEntry {
  file: string;
  x?: number;
  y?: number;
  w?: number;
  h?: number;
  title?: string;
  /** Another page: with `place: "end"`, at the end of its last row. */
  page?: string;
  place?: "end";
  /** A row title's id: the end of that row. */
  row?: string;
}

export interface NoteEntry {
  id?: string;
  text?: string;
  /** A row title. With no position it opens a new row, below its page's last. */
  kind?: "title1";
  x?: number;
  y?: number;
  fill?: StickyFill;
  page?: string;
}

/** A page, named by its id; `name` for a new one or a new name. */
export interface PageEntry {
  id?: string;
  name?: string;
}

/** A link from one screen to another, as the file has it. */
export interface CanvasLink {
  /** Where it goes: a path from the canvas's root, on the canvas or not. */
  to: string;
  /** The link's words. */
  label: string;
  /** The `?state#anchor` it opens that screen in. */
  at?: string;
}

/** What leads where, and what is wrong with it: nothing, usually. */
export interface CanvasLinks {
  links: Record<string, CanvasLink[]>;
  flow: {
    broken?: { file: string; to: string }[];
    no_way_in?: string[];
    no_way_out?: string[];
  };
}

export type CanvasOp =
  | { op: "arrange"; artboards: ArrangeEntry[] }
  | { op: "pages"; do: "add" | "rename" | "remove"; page: PageEntry }
  | { op: "notes"; notes: NoteEntry[] }
  | { op: "remove_note"; ids: string[] }
  /** Merges values into an artboard's saved `props`, what its component reads as `this.props`. */
  | { op: "tweak"; artboards: { file: string; props: Record<string, unknown> }[] };

async function failure(response: Response): Promise<Error> {
  const body = (await response.json().catch(() => ({}))) as { error?: string };
  return new Error(body.error || `${response.url} returned ${response.status}`);
}

/** Every canvas, newest first. */
export async function fetchCanvases(): Promise<CanvasSummary[]> {
  const response = await fetch("/api/canvases");
  if (!response.ok) throw await failure(response);
  return (await response.json()) as CanvasSummary[];
}

export async function fetchCanvas(slug: string): Promise<CanvasData> {
  const response = await fetch(`/api/canvas/${encodeURIComponent(slug)}`);
  if (!response.ok) throw await failure(response);
  const body = (await response.json()) as CanvasData;
  return { index: body.index, version: body.version, files: body.files ?? {} };
}

/** What leads where on a canvas, read from its files. */
export async function fetchLinks(slug: string): Promise<CanvasLinks> {
  const response = await fetch(`/api/canvas/${encodeURIComponent(slug)}/links`);
  if (!response.ok) throw await failure(response);
  return (await response.json()) as CanvasLinks;
}

/** The screens with `query` on them, and the first line of each that has it. */
export async function fetchSaid(slug: string, query: string): Promise<Record<string, string>> {
  const response = await fetch(`/api/canvas/${encodeURIComponent(slug)}/find?q=${encodeURIComponent(query)}`);
  if (!response.ok) throw await failure(response);
  return ((await response.json()) as { said: Record<string, string> }).said;
}

/** A ticket for a saved canvas (its slug), or for pages outside any canvas. */
export async function ticketFor(target: string | AdhocTarget): Promise<Ticket> {
  const body =
    typeof target === "string"
      ? { slug: target }
      : { files: target.files, project: target.project ?? undefined, title: target.title ?? undefined };
  const response = await fetch("/api/canvas/ticket", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await failure(response);
  return (await response.json()) as Ticket;
}

/**
 * His edits: a drag, a sticky, a page frame's height. `version` is the one last read; the server
 * re-applies the ops to the index as it is now, so a drag survives Kith adding artboards meanwhile.
 * When the write still conflicts it answers 409 with the canvas as it is, and that is returned:
 * the edit is lost, and the window shows what is there.
 */
export async function patchCanvas(slug: string, version: string, ops: CanvasOp[]): Promise<{ index: CanvasIndex; version: string }> {
  const response = await fetch(`/api/canvas/${encodeURIComponent(slug)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version, ops }),
  });
  if (response.ok || response.status === 409) {
    const body = (await response.json()) as { index?: CanvasIndex; version?: string; error?: string };
    if (body.index && body.version) return { index: body.index, version: body.version };
  }
  throw await failure(response);
}

/** Where a frame loads an artboard from: its path under the ticket, with the file's version so a
 *  changed file is a new address, and the `?state#anchor` a link opens it in. */
export function frameSrc(base: string, file: string, version: string, state = ""): string {
  const path = file.split("/").map(encodeURIComponent).join("/");
  const [, asked = "", anchor = ""] = /^([^#]*)(#.*)?$/s.exec(state) ?? [];
  const query = [version ? `v=${encodeURIComponent(version)}` : "", asked.replace(/^\?/, "")].filter(Boolean).join("&");
  return `${base}${path}${query ? `?${query}` : ""}${anchor}`;
}

/** An artboard's `data-props`, read from the file as its frame is served (what Tweaks edits). */
export async function fetchDataProps(src: string): Promise<DataProps> {
  const response = await fetch(src);
  if (!response.ok) throw await failure(response);
  return readDataProps(await response.text());
}

export async function reportFrame(slug: string, report: FrameReport): Promise<void> {
  await fetch(`/api/canvas/${encodeURIComponent(slug)}/report`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(report),
  });
}

// ---------------------------------------------------------------------------------- the index

/** The page an artboard or note is on: its own, else the first (a page-less item predates pages). */
export function pageOfItem(index: CanvasIndex, item: { page?: string }): string | null {
  return item.page || index.pages[0]?.id || null;
}

/** The page to show: `wanted` if it exists, else the one the canvas launches on, else the first. */
export function currentPage(index: CanvasIndex, wanted: string | null | undefined): string | null {
  const ids = index.pages.map((page) => page.id);
  if (wanted && ids.includes(wanted)) return wanted;
  const launch = index.launch?.view === "canvas" ? index.launch.page : undefined;
  if (launch && ids.includes(launch)) return launch;
  return ids[0] ?? null;
}

/**
 * The canvas beside each chat: which canvas its column shows.
 *
 * The canvas used to cover the window. You asked for a design, he finished it, and the chat you
 * were talking to him in disappeared under it. Now it opens in the chat's own column, beside the
 * conversation, the way the browser and files do; the column's expand button is full screen.
 *
 * **Keyed by the chat tab** (`chat:<id>`), like the open files in `file-panel.ts`, so two chats
 * side by side each show their own canvas. The window-wide overlay store offered one chat
 * another chat's board.
 *
 * **What a column holds** is a saved canvas (`{slug}`, a folder under the workspace's
 * `canvases/`) or a temporary view of pages outside any canvas (`{adhoc}`, what an old
 * `show_board` / `show_canvas` call opens). Which page, what is selected and the mode are the
 * live view (`lib/canvas/store.ts`), not this.
 *
 * **Kept in local storage**, because the column itself is: a column restored with a Canvas tab
 * and nothing to put in it would be a tab that lost its designs. Only the last few chats', and
 * only what reopening one needs. Entries written before canvases were folders (`{board,
 * designs}`) read back as ad-hoc views of the same files.
 */
import { create } from "zustand";

import { useCanvas } from "@/lib/canvas/store";
import { canvasReplaced } from "@/lib/canvas/view";

export interface AdhocCanvas {
  /** Absolute paths, and what to call each. */
  files: { file: string; title: string }[];
  title?: string;
  /** Whose design system a plain page is drawn in. */
  project?: number | null;
  /** The board an old call named. Only the window-wide overlay reads it (its arrangement file),
   *  for a request outside any chat, until the overlay is rebuilt around the canvas. */
  board?: string;
}

export type CanvasRef = { slug: string } | { adhoc: AdhocCanvas };

/** Where to put his view when the canvas opens: a page tab, or one artboard (`play` is Play's). */
export type CanvasFocus = { page: string } | { file: string; play?: boolean };

export type CanvasHost = {
  canvas: CanvasRef | null;
  /** Bumped on every request to show the canvas, so the column switches to it even when it is
   *  already the canvas in front, and its frames report again for `canvas read`. */
  asked: number;
  /** Where the last request wanted his view, until the canvas has moved it there. */
  focus?: CanvasFocus;
};

/** A board as it was stored and shown before canvases were folders. */
export interface LegacyBoard {
  board: string;
  projectId?: number | null;
  title?: string;
  designs: { file: string; title: string }[];
}

const EMPTY: CanvasHost = { canvas: null, asked: 0 };

const KEY = "kith-canvas-panels";
/** How many chats' canvases are remembered. */
const KEPT = 24;

/** An old board as the temporary view of its files it now opens as. */
export function adhocOf(board: LegacyBoard): CanvasRef {
  return {
    adhoc: {
      files: board.designs.map(({ file, title }) => ({ file, title })),
      ...(board.title ? { title: board.title } : {}),
      project: board.projectId ?? null,
      board: board.board,
    },
  };
}

const isText = (value: unknown): value is string => typeof value === "string";

/** What a stored entry opens, whichever shape it was written in; null for anything else. */
function readOne(held: unknown): CanvasRef | null {
  if (!held || typeof held !== "object") return null;
  const one = held as Record<string, unknown>;
  if (isText(one.slug) && one.slug) return { slug: one.slug };
  const adhoc = one.adhoc as Record<string, unknown> | undefined;
  if (adhoc && Array.isArray(adhoc.files)) {
    const files = adhoc.files.filter(
      (f): f is { file: string; title: string } => !!f && isText((f as { file?: unknown }).file) && isText((f as { title?: unknown }).title),
    );
    return {
      adhoc: {
        files,
        ...(isText(adhoc.title) ? { title: adhoc.title } : {}),
        project: typeof adhoc.project === "number" ? adhoc.project : null,
      },
    };
  }
  if (isText(one.board) && Array.isArray(one.designs)) return adhocOf(one as unknown as LegacyBoard);
  return null;
}

function readStored(): Record<string, CanvasHost> {
  try {
    const held = JSON.parse(localStorage.getItem(KEY) || "{}") as Record<string, unknown>;
    const out: Record<string, CanvasHost> = {};
    for (const [host, entry] of Object.entries(held)) {
      const canvas = readOne(entry);
      if (canvas) out[host] = { canvas, asked: 0 };
    }
    return out;
  } catch {
    return {};
  }
}

function write(hosts: Record<string, CanvasHost>): void {
  try {
    const kept = Object.entries(hosts)
      .filter(([, one]) => one.canvas)
      .slice(-KEPT)
      .map(([host, one]) => [host, one.canvas]);
    localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(kept)));
  } catch {
    /* a remembered canvas is a convenience, not the work */
  }
}

type CanvasPanelState = {
  hosts: Record<string, CanvasHost>;
  /** Put a canvas in `host`'s column, and where his view should go on it. */
  show: (host: string, canvas: CanvasRef, focus?: CanvasFocus) => void;
  /** The canvas has moved his view where the request asked: forget the request. */
  takeFocus: (host: string) => void;
};

export const useCanvasPanel = create<CanvasPanelState>((set, get) => ({
  hosts: readStored(),
  show: (host, canvas, focus) => {
    const was = get().hosts[host] ?? EMPTY;
    // Another canvas: the page, selection and mode were the last one's, and so were the stickies
    // and tweaks his next message would have called new.
    if (!was.canvas || canvasKey(was.canvas) !== canvasKey(canvas)) {
      useCanvas.getState().reset(host);
      canvasReplaced(host);
    }
    // Re-inserted, so the most recently shown is last and the oldest is what `write` drops.
    const { [host]: _old, ...rest } = get().hosts;
    void _old;
    const hosts = {
      ...rest,
      [host]: { canvas, asked: was.asked + 1, ...(focus ? { focus } : {}) },
    };
    write(hosts);
    set({ hosts });
  },
  takeFocus: (host) => {
    const was = get().hosts[host];
    if (!was?.focus) return;
    const { focus: _taken, ...left } = was;
    void _taken;
    set({ hosts: { ...get().hosts, [host]: left } });
  },
}));

/** A column's canvas. A stable empty answer for a column that has none. */
export function useCanvasHost(host: string): CanvasHost {
  return useCanvasPanel((state) => state.hosts[host] ?? EMPTY);
}

/** The same canvas, whichever object it arrived in: its slug, or its ad-hoc files. */
export function canvasKey(canvas: CanvasRef): string {
  return "slug" in canvas ? `slug:${canvas.slug}` : `adhoc:${canvas.adhoc.files.map((one) => one.file).join("\n")}`;
}

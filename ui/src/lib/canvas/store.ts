/**
 * What he is doing with the canvas in each chat's column: its page, what is selected, the mode.
 *
 * Keyed by the same `chat:<id>` host as `lib/design/canvas-panel.ts`, which holds *which* canvas
 * a column shows (and is kept across a relaunch). This is the live half, held in memory: the page
 * tab, the selection, an element picked inside a frame, Play or focus, the last link a frame
 * asked to follow, and where the camera was. Full width is the column's (`lib/column.ts`), not
 * this.
 *
 * The bridge's `pick` and `link` messages land here for Play and pick (Task 10) to act on: a frame
 * never navigates, and nothing opens without his click.
 */
import { create } from "zustand";

import type { View } from "@/lib/canvas/geometry";
import { FITS, type Fit } from "@/lib/canvas/play";
import type { Rect } from "@/lib/canvas/protocol";

export type CanvasMode = "canvas" | "focus" | "play";

/** An element picked inside a frame, as its bridge described it (already checked by `accept`). */
export interface Picked {
  file: string;
  selector: string;
  text: string;
  tag: string;
  rect: Rect;
}

/** A link a frame asked to follow: a path from the canvas root, or an `https:` address. */
export interface FrameLink {
  file: string;
  href: string;
  /** The `?state#anchor` it opens that screen in. */
  at?: string;
  external?: true;
  host?: string;
}

export interface CanvasView {
  /** The page in front, by id; "" for the canvas's own first (or launch) page. */
  page: string;
  selected: string[];
  picked?: Picked;
  mode: CanvasMode;
  /** The artboard focus or Play is on. */
  file?: string;
  /** The `?state#anchor` a link opened it in. */
  at?: string;
  pickOn: boolean;
  link?: FrameLink;
}

const EMPTY: CanvasView = { page: "", selected: [], mode: "canvas", pickOn: false };

/** Where the board's camera was on a page, and whether he put it there (else it keeps fitting). */
export interface Camera {
  /** The page it was on (null: a canvas with no pages). */
  page: string | null;
  view: View;
  touched: boolean;
}

/** Where the chosen fit is kept: how he likes to look at screens, whichever canvas they are on. */
const FIT_KEY = "kith.canvas.fit";

function keptFit(): Fit {
  try {
    const kept = localStorage.getItem(FIT_KEY);
    return FITS.find((one) => one === kept) ?? "fit";
  } catch {
    return "fit";
  }
}

type CanvasState = {
  /** How Play and focus fit a screen to the window. */
  fit: Fit;
  setFit: (fit: Fit) => void;
  /** Play outlines the links. */
  hints: boolean;
  setHints: (on: boolean) => void;
  /** The list of screens is open. */
  list: boolean;
  setList: (open: boolean) => void;
  byHost: Record<string, CanvasView>;
  /** Apart from `byHost`, so a pan does not redraw everything that reads the view. Read once,
   *  when a board mounts: picking another tab takes the board away, and coming back to it should
   *  find the canvas where he left it. */
  cameras: Record<string, Camera>;
  keepCamera: (host: string, camera: Camera) => void;
  setPage: (host: string, page: string) => void;
  /** Select exactly these artboards. */
  select: (host: string, files: string[]) => void;
  /** Shift-click: add an artboard to the selection, or take it out. */
  toggle: (host: string, file: string) => void;
  setPicked: (host: string, picked: Picked | undefined) => void;
  setMode: (host: string, mode: CanvasMode, file?: string, at?: string) => void;
  setPickOn: (host: string, on: boolean) => void;
  setLink: (host: string, link: FrameLink | undefined) => void;
  /** Another canvas in this column: nothing of the last one's view applies to it. */
  reset: (host: string) => void;
};

export const useCanvas = create<CanvasState>((set) => {
  const change = (host: string, update: (view: CanvasView) => Partial<CanvasView>) =>
    set((state) => {
      const view = state.byHost[host] ?? EMPTY;
      return { byHost: { ...state.byHost, [host]: { ...view, ...update(view) } } };
    });
  return {
    fit: keptFit(),
    setFit: (fit) => {
      try {
        localStorage.setItem(FIT_KEY, fit);
      } catch {
        /* no storage: it lasts as long as the window */
      }
      set({ fit });
    },
    hints: false,
    setHints: (hints) => set({ hints }),
    list: false,
    setList: (list) => set({ list }),
    byHost: {},
    cameras: {},
    keepCamera: (host, camera) => set((state) => ({ cameras: { ...state.cameras, [host]: camera } })),
    // A new page has its own artboards: the selection was on the old one.
    setPage: (host, page) => change(host, (view) => (view.page === page ? {} : { page, selected: [] })),
    select: (host, files) => change(host, () => ({ selected: files })),
    toggle: (host, file) =>
      change(host, (view) => ({
        selected: view.selected.includes(file) ? view.selected.filter((one) => one !== file) : [...view.selected, file],
      })),
    setPicked: (host, picked) => change(host, () => ({ picked })),
    setMode: (host, mode, file, at) =>
      change(host, () => (mode === "canvas" ? { mode, file: undefined, at: undefined } : { mode, file, at: at || undefined })),
    setPickOn: (host, pickOn) => change(host, () => ({ pickOn })),
    setLink: (host, link) => change(host, () => ({ link })),
    reset: (host) =>
      set((state) => {
        const { [host]: _gone, ...rest } = state.byHost;
        const { [host]: _camera, ...cameras } = state.cameras;
        void _gone;
        void _camera;
        return { byHost: rest, cameras };
      }),
  };
});

/** A column's canvas view. A stable empty answer for a column that has none. */
export function useCanvasView(host: string): CanvasView {
  return useCanvas((state) => state.byHost[host] ?? EMPTY);
}

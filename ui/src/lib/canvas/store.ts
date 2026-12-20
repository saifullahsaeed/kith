/**
 * What he is doing with the canvas in each chat's column: its page, what is selected, the mode.
 *
 * Keyed by the same `chat:<id>` host as `lib/design/canvas-panel.ts`, which holds *which* canvas
 * a column shows (and is kept across a relaunch). This is the live half, held in memory: the page
 * tab, the selection, an element picked inside a frame, Play or focus, and the last link a frame
 * asked to follow. Full width is the column's (`lib/column.ts`), not this.
 *
 * The bridge's `pick` and `link` messages land here for Play and pick (Task 10) to act on: a frame
 * never navigates, and nothing opens without his click.
 */
import { create } from "zustand";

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
  external?: true;
  host?: string;
}

export interface CanvasView {
  /** The page tab, by id; "" for the canvas's own first (or launch) page. */
  page: string;
  selected: string[];
  picked?: Picked;
  mode: CanvasMode;
  /** The artboard focus or Play is on. */
  file?: string;
  pickOn: boolean;
  link?: FrameLink;
}

const EMPTY: CanvasView = { page: "", selected: [], mode: "canvas", pickOn: false };

type CanvasState = {
  byHost: Record<string, CanvasView>;
  setPage: (host: string, page: string) => void;
  /** Select exactly these artboards. */
  select: (host: string, files: string[]) => void;
  /** Shift-click: add an artboard to the selection, or take it out. */
  toggle: (host: string, file: string) => void;
  setPicked: (host: string, picked: Picked | undefined) => void;
  setMode: (host: string, mode: CanvasMode, file?: string) => void;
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
    byHost: {},
    // A new page has its own artboards: the selection was on the old one.
    setPage: (host, page) => change(host, (view) => (view.page === page ? {} : { page, selected: [] })),
    select: (host, files) => change(host, () => ({ selected: files })),
    toggle: (host, file) =>
      change(host, (view) => ({
        selected: view.selected.includes(file) ? view.selected.filter((one) => one !== file) : [...view.selected, file],
      })),
    setPicked: (host, picked) => change(host, () => ({ picked })),
    setMode: (host, mode, file) => change(host, () => ({ mode, file: mode === "canvas" ? undefined : file })),
    setPickOn: (host, pickOn) => change(host, () => ({ pickOn })),
    setLink: (host, link) => change(host, () => ({ link })),
    reset: (host) =>
      set((state) => {
        const { [host]: _gone, ...rest } = state.byHost;
        void _gone;
        return { byHost: rest };
      }),
  };
});

/** A column's canvas view. A stable empty answer for a column that has none. */
export function useCanvasView(host: string): CanvasView {
  return useCanvas((state) => state.byHost[host] ?? EMPTY);
}

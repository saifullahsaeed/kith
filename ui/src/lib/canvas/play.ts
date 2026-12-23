/**
 * How big a screen is played, and which screens have been.
 *
 * A fit answers one question: how much of the screen he sees. The first four draw the screen at
 * the size it was designed at and only scale the picture. The other four lay the page out again at
 * another width, which is what tells a responsive page from a drawing of one: "The window" is the
 * pane itself, so dragging the column's edge shows every width in between.
 *
 * Pure: no React, no DOM.
 */
import type { CanvasBoard } from "./api";
import type { Size } from "./geometry";

export const FITS = ["fit", "width", "height", "actual", "window", "phone", "tablet", "desktop"] as const;
export type Fit = (typeof FITS)[number];

export const FIT_LABELS: Record<Fit, string> = {
  fit: "Fit",
  width: "Fit width",
  height: "Fit height",
  actual: "100%",
  window: "Lay out to the window",
  phone: "Lay out as a phone",
  tablet: "Lay out as a tablet",
  desktop: "Lay out as a desktop",
};

/** The same sizes the canvas gives a frame by name (`canvas_layout`, `dc-runtime/props`). */
const LAID_OUT: Partial<Record<Fit, { w: number; h: number }>> = {
  phone: { w: 390, h: 844 },
  tablet: { w: 834, h: 1194 },
  desktop: { w: 1440, h: 900 },
};

/** Space kept round a played screen, in px. */
export const PLAY_PADDING = 16;
/** No fit blows a screen up past this: a 200px card at the width of a wide window is no use. */
const MOST = 4;

export interface Shown {
  zoom: number;
  w: number;
  h: number;
  /** Drawn at the size it was designed at, so what it reports is true of the design. */
  own: boolean;
}

/** How to draw `board` in `room` (the pane, before padding). */
export function shownAt(fit: Fit, board: Pick<CanvasBoard, "w" | "h" | "expand">, room: Size): Shown {
  const space = { width: Math.max(1, room.width - PLAY_PADDING * 2), height: Math.max(1, room.height - PLAY_PADDING * 2) };
  // A page frame grows down past any window: it is fitted across, and scrolled.
  const grows = board.expand === "fill";
  const measured = room.width > 0 && room.height > 0;
  if (fit === "window") {
    if (!measured) return { zoom: 1, w: board.w, h: board.h, own: true };
    return { zoom: 1, w: Math.round(room.width), h: Math.round(room.height), own: false };
  }
  const laid = LAID_OUT[fit];
  const { w, h } = laid ?? board;
  const own = !laid;
  if (!measured || fit === "actual") return { zoom: 1, w, h, own };
  const across = space.width / Math.max(1, w);
  const down = space.height / Math.max(1, h);
  if (fit === "width") return { zoom: Math.min(MOST, across), w, h, own };
  if (fit === "height") return { zoom: Math.min(MOST, down), w, h, own };
  return { zoom: Math.min(1, across, grows ? 1 : down), w, h, own };
}

/** A screen, in the state a link opened it in (`?status=rejected#history`; "" for none). */
export interface Stop {
  file: string;
  at: string;
}

/** The screens played, oldest first, and which one is on screen. */
export interface Trail {
  stops: Stop[];
  here: number;
}

const TRAIL_MOST = 200;
const same = (a: Stop | undefined, b: Stop) => !!a && a.file === b.file && a.at === b.at;

/** The trail with `next` on screen: a step along it if that is what it is, else a new end. */
export function follow(trail: Trail, next: Stop): Trail {
  if (same(trail.stops[trail.here], next)) return trail;
  const stops = [...trail.stops.slice(0, trail.here + 1), next].slice(-TRAIL_MOST);
  return { stops, here: stops.length - 1 };
}

/** The trail moved by `by`, or null when there is nothing that way. */
export function step(trail: Trail, by: number): Trail | null {
  const here = trail.here + by;
  return here >= 0 && here < trail.stops.length && by !== 0 ? { ...trail, here } : null;
}

/** `?status=rejected#history` as a link carried it, or "" for anything that is not one. */
export function stateOf(raw: unknown): string {
  if (typeof raw !== "string" || raw.length > 500) return "";
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u0020\u007f"'<>\\]/.test(raw)) return "";
  const match = /^(\?[^#]*)?(#.*)?$/.exec(raw);
  if (!match) return "";
  const query = match[1] && match[1] !== "?" ? match[1] : "";
  const anchor = match[2] && match[2] !== "#" ? match[2] : "";
  return query + anchor;
}

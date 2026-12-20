/**
 * The canvas's arithmetic: one plane of artboards, seen through a pannable, zoomable view.
 *
 * A `View` maps a board point to the surface: `screen = board × zoom + (x, y)`. Ported from the
 * old board (`components/design/design-board.tsx`), whose one hard-won rule carries over: zoom is
 * about the pointer. Zooming to the centre of the surface makes a board unusable at the moment it
 * becomes useful (twelve frames in, you point at one, zoom, and it leaves the screen); keeping
 * the board point under the cursor fixed is what makes it a canvas.
 *
 * Pure: no React, no DOM.
 */

export interface View {
  x: number;
  y: number;
  zoom: number;
}

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Point {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

/** How far the canvas zooms out and in. */
export const ZOOM_RANGE = [0.08, 8] as const;

/** Space kept around a fitted page, in surface px: room for the name strips above the frames. */
export const FIT_PADDING = 48;

export function clampZoom(zoom: number): number {
  return Math.min(ZOOM_RANGE[1], Math.max(ZOOM_RANGE[0], zoom));
}

export function toScreen(view: View, point: Point): Point {
  return { x: point.x * view.zoom + view.x, y: point.y * view.zoom + view.y };
}

export function toWorld(view: View, point: Point): Point {
  return { x: (point.x - view.x) / view.zoom, y: (point.y - view.y) / view.zoom };
}

/** `view` at `zoom` (clamped), with the board point under `at` (surface px) left where it was. */
export function zoomAbout(view: View, at: Point, zoom: number): View {
  const next = clampZoom(zoom);
  return {
    zoom: next,
    x: at.x - (at.x - view.x) * (next / view.zoom),
    y: at.y - (at.y - view.y) * (next / view.zoom),
  };
}

/** The smallest box holding every one of `boxes`, or null for none. */
export function extent(boxes: readonly Box[]): Box | null {
  if (!boxes.length) return null;
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  for (const box of boxes) {
    left = Math.min(left, box.x);
    top = Math.min(top, box.y);
    right = Math.max(right, box.x + box.w);
    bottom = Math.max(bottom, box.y + box.h);
  }
  return { x: left, y: top, w: right - left, h: bottom - top };
}

/**
 * The view that shows all of `boxes` in a surface of `size`, centred, never past 1:1: a phone
 * screen blown up to fill a wide column is a blurrier phone, not a better look at it. Null when
 * there is nothing to fit, or the surface has no size yet.
 */
export function fit(boxes: readonly Box[], size: Size, padding = FIT_PADDING): View | null {
  const bounds = extent(boxes);
  if (!bounds || size.width <= 0 || size.height <= 0) return null;
  const room = { width: Math.max(1, size.width - padding * 2), height: Math.max(1, size.height - padding * 2) };
  const zoom = Math.min(1, clampZoom(Math.min(room.width / Math.max(1, bounds.w), room.height / Math.max(1, bounds.h))));
  return {
    zoom,
    x: (size.width - bounds.w * zoom) / 2 - bounds.x * zoom,
    y: (size.height - bounds.h * zoom) / 2 - bounds.y * zoom,
  };
}

/** The part of the board a surface of `size` shows through `view`, in board units. */
export function viewport(view: View, size: Size): Box {
  const corner = toWorld(view, { x: 0, y: 0 });
  return { x: corner.x, y: corner.y, w: size.width / view.zoom, h: size.height / view.zoom };
}

/** The frames whose boxes meet `view` grown by `margin` on every side (board units). */
export function nearViewport(frames: Readonly<Record<string, Box>>, view: Box, margin: number): Set<string> {
  const left = view.x - margin;
  const top = view.y - margin;
  const right = view.x + view.w + margin;
  const bottom = view.y + view.h + margin;
  const near = new Set<string>();
  for (const [file, box] of Object.entries(frames)) {
    if (box.x < right && box.x + box.w > left && box.y < bottom && box.y + box.h > top) near.add(file);
  }
  return near;
}

/** Narrower than this on screen, a frame is a thumbnail: running its page shows nothing more. */
export const LIVE_MIN_WIDTH = 160;
/** No more pages than this run at once: each is a document over the origin's six sockets. */
export const LIVE_MOST = 12;

/**
 * The frames to run: on or near the view, wide enough on screen to read, and no more than `most`,
 * nearest the middle of the view first (a frame under the middle before one at the edge).
 */
export function liveFrames(
  frames: Readonly<Record<string, Box>>,
  view: Box,
  margin: number,
  zoom: number,
  most = LIVE_MOST,
): Set<string> {
  const cx = view.x + view.w / 2;
  const cy = view.y + view.h / 2;
  const away = (box: Box) => {
    const dx = Math.max(box.x - cx, 0, cx - (box.x + box.w));
    const dy = Math.max(box.y - cy, 0, cy - (box.y + box.h));
    return Math.hypot(dx, dy);
  };
  const ranked = [...nearViewport(frames, view, margin)]
    .filter((file) => frames[file].w * zoom >= LIVE_MIN_WIDTH)
    .map((file) => ({ file, away: away(frames[file]) }))
    .sort((a, b) => a.away - b.away);
  return new Set(ranked.slice(0, most).map((one) => one.file));
}

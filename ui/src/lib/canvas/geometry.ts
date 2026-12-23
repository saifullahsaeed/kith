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

/**
 * How far the canvas zooms out and in. Out to 2%, as Figma does, so a row of desktop screens
 * still fits the pane beside a chat.
 */
export const ZOOM_RANGE = [0.02, 8] as const;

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

/**
 * No more pages than this run at once. A whole round of screens fits (74 phone screens were
 * measured at 0.8s to draw and about 6MB each), so zoomed out he sees screens and not boxes.
 */
export const LIVE_MOST = 80;

/** No more than this load at once: each is a document over the origin's six sockets, and the
 *  rest of the window needs some of those. Sixty at once was a frozen window. */
export const LOADING_MOST = 3;

/**
 * The frames to run: on or near the view, then those already drawn (`kept`), and no more than
 * `most`, nearest the middle of the view first (a frame under the middle before one at the edge).
 * Keeping the drawn ones is what makes zooming into one screen and out again show the row at
 * once, rather than draw it all again.
 */
export function liveFrames(
  frames: Readonly<Record<string, Box>>,
  view: Box,
  margin: number,
  most = LIVE_MOST,
  kept: ReadonlySet<string> = new Set(),
): Set<string> {
  const cx = view.x + view.w / 2;
  const cy = view.y + view.h / 2;
  const away = (box: Box) => {
    const dx = Math.max(box.x - cx, 0, cx - (box.x + box.w));
    const dy = Math.max(box.y - cy, 0, cy - (box.y + box.h));
    return Math.hypot(dx, dy);
  };
  const ranked = (files: Iterable<string>) =>
    [...files]
      .map((file) => ({ file, away: away(frames[file]) }))
      .sort((a, b) => a.away - b.away)
      .map((one) => one.file);
  const near = nearViewport(frames, view, margin);
  const rest = [...kept].filter((file) => frames[file] && !near.has(file));
  return new Set([...ranked(near), ...ranked(rest)].slice(0, most));
}

/**
 * Which of the `wanted` frames (nearest first) may be on the page now: every one that has
 * `loaded`, and `most` others. One already `loading` keeps its place whatever is nearer, or a pan
 * would drop pages half loaded and start them again.
 */
export function admitted(
  wanted: readonly string[],
  loaded: ReadonlySet<string>,
  loading: ReadonlySet<string>,
  most = LOADING_MOST,
): Set<string> {
  const waiting = wanted.filter((one) => !loaded.has(one));
  const started = waiting.filter((one) => loading.has(one));
  const next = waiting.filter((one) => !loading.has(one));
  return new Set([...wanted.filter((one) => loaded.has(one)), ...[...started, ...next].slice(0, most)]);
}

/** A curve from one frame to another, and the direction it arrives in (radians), for its head. */
export interface Arrow {
  path: string;
  end: Point;
  angle: number;
}

/**
 * From the side of `from` nearest `to`, to the side of `to` nearest it. Frames side by side are
 * joined across, frames in different rows down or up, so a line never starts through the screen
 * it leaves. One further along the same row is reached from under the row: straight across would
 * run through every screen between them. It dips no lower than `under`, where the next row starts.
 */
export function arrow(from: Box, to: Box, under = Infinity): Arrow {
  const mid = (box: Box) => ({ x: box.x + box.w / 2, y: box.y + box.h / 2 });
  const a = mid(from);
  const b = mid(to);
  const gapX = Math.max(to.x - (from.x + from.w), from.x - (to.x + to.w));
  const gapY = Math.max(to.y - (from.y + from.h), from.y - (to.y + to.h));
  const n = (value: number) => Math.round(value * 10) / 10;
  if (gapY < 0 && gapX > Math.min(from.w, to.w) / 2) {
    const start = { x: a.x, y: from.y + from.h };
    const end = { x: b.x, y: to.y + to.h };
    // The curve reaches three quarters of the way to its handles.
    const dip = Math.max(start.y, end.y) + Math.min(72, under / 0.75, Math.max(14, gapX * 0.12));
    return {
      path: `M${n(start.x)} ${n(start.y)}C${n(start.x)} ${n(dip)} ${n(end.x)} ${n(dip)} ${n(end.x)} ${n(end.y)}`,
      end,
      angle: -Math.PI / 2,
    };
  }
  const across = gapX >= gapY;
  const way = across ? Math.sign(b.x - a.x) || 1 : Math.sign(b.y - a.y) || 1;
  const start = across ? { x: a.x + (way * from.w) / 2, y: a.y } : { x: a.x, y: a.y + (way * from.h) / 2 };
  const end = across ? { x: b.x - (way * to.w) / 2, y: b.y } : { x: b.x, y: b.y - (way * to.h) / 2 };
  const bend = Math.max(24, Math.hypot(end.x - start.x, end.y - start.y) * 0.35);
  const c1 = across ? { x: start.x + way * bend, y: start.y } : { x: start.x, y: start.y + way * bend };
  const c2 = across ? { x: end.x - way * bend, y: end.y } : { x: end.x, y: end.y - way * bend };
  return {
    path: `M${n(start.x)} ${n(start.y)}C${n(c1.x)} ${n(c1.y)} ${n(c2.x)} ${n(c2.y)} ${n(end.x)} ${n(end.y)}`,
    end,
    angle: across ? (way > 0 ? 0 : Math.PI) : way > 0 ? Math.PI / 2 : -Math.PI / 2,
  };
}

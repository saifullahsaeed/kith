/**
 * The canvas window's side of the bridge: what a frame may say, and what the parent says back.
 *
 * Every message from a frame is hostile until `accept` clears it. A frame runs model-written HTML
 * that may carry fetched web text, so its own scripts can post anything the bridge can: a pick
 * while pick mode is off, a link to `../../x`, a height of `1e9`. `accept` checks who sent it
 * (the frame's own window, nothing else), the shape, and the values, and hands back a fresh object
 * holding only the fields it knows, with text cut short. The caller renders those fields as text.
 *
 * Frame to parent: `{dc: 1, type: "size" | "bound" | "error" | "link" | "key" | "pick", ...}`, from `bridge.ts`.
 * Parent to frame: `{dc: 1, type: "props", props}`, `{dc: 1, type: "pick", on}`,
 * `{dc: 1, type: "play", on, hints}` and `{dc: 1, type: "mode", follow}`, through `send`
 * (`sendMode` for the last).
 *
 * Pure: no React, no DOM beyond the event and the frame it is handed.
 */

import { stateOf } from "./play";

/** The tallest a frame may report, in px: a page frame grows to its content up to this. */
export const MAX_HEIGHT = 6000;

/** The widest a frame may report, in px: a page that declared no size widens to its content up to this. */
export const MAX_WIDTH = 2560;

/** The longest any text a frame sends is kept. */
export const TEXT_MAX = 200;

/** The longest `https:` link kept. A cut link would open a different address, so a longer one is dropped. */
export const HREF_MAX = 2048;

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export type BridgeMessage =
  /** `width` is the page's scroll width: wider than the frame means it overflows sideways. */
  | { type: "size"; height: number; width?: number }
  /** A followed page found to grow with its viewport, as the bridge holds it: keep no height from it. */
  | { type: "bound" }
  | { type: "error"; kind: string; message: string }
  /** A link to a path inside the canvas (`href` from its root, `""` for the root), or an `https:` one (`external`, with the URL's normalised `href` and `host`). */
  /** `at` is the `?state#anchor` a canvas link opens its screen in. */
  | { type: "link"; href: string; at?: string; external?: true; host?: string }
  /** A key the played page did not use. */
  | { type: "key"; key: PlayKey }
  | { type: "pick"; selector: string; text: string; tag: string; rect: Rect };

const PLAY_KEYS = ["Escape", "ArrowLeft", "ArrowRight"] as const;
export type PlayKey = (typeof PLAY_KEYS)[number];

export type ParentMessage =
  | { dc: 1; type: "props"; props: Record<string, unknown> }
  | { dc: 1; type: "pick"; on: boolean }
  /** Whether the canvas sizes this frame to its `size` reports (a page frame). Off until sent. */
  | { dc: 1; type: "mode"; follow: boolean }
  /** The frame is being played: send the keys it does not use, and show its links if `hints`. */
  | { dc: 1; type: "play"; on: boolean; hints: boolean };

const isObject = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);
const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const text = (value: unknown): string | null => (typeof value === "string" ? value.slice(0, TEXT_MAX) : null);

/**
 * A path inside a canvas, from its root: `.` and `..` resolved, `/` the root (`""`), percent
 * escapes decoded, any query or fragment dropped. `null` for one that climbs out of the root, or
 * that cannot be read (a backslash, a NUL, a bad escape). Decoding comes first, so `%2e%2e` is
 * `..` here exactly as the server will read it.
 */
export function normalise(path: string): string | null {
  if (typeof path !== "string") return null;
  let decoded: string;
  try {
    decoded = decodeURIComponent(path.replace(/[?#].*$/s, ""));
  } catch {
    return null;
  }
  if (decoded.includes("\\") || decoded.includes("\0")) return null;
  const parts: string[] = [];
  for (const part of decoded.split("/")) {
    if (part === "" || part === ".") continue;
    if (part === "..") {
      // Popping an empty list is climbing out of the root.
      if (parts.length === 0) return null;
      parts.pop();
      continue;
    }
    parts.push(part);
  }
  return parts.join("/");
}

/**
 * A link a frame reported: an `https:` address (`external`), or a path that stays inside the canvas.
 * An external link carries the parsed URL's own `href` and `host`, not the text the frame sent, so
 * the question put to him ("Open <host>?") names the host the browser will actually go to.
 */
function link(href: unknown): BridgeMessage | null {
  if (typeof href !== "string" || href === "" || href.length > HREF_MAX) return null;
  if (/[\u0000-\u001f\u007f]/.test(href)) return null;
  if (/^[a-z][a-z0-9+.-]*:/i.test(href)) {
    // A space too: the address the user is asked about must be the one that opens.
    if (/\s/.test(href)) return null;
    let url: URL;
    try {
      url = new URL(href);
    } catch {
      return null;
    }
    if (url.protocol !== "https:" || !url.hostname || url.username || url.password) return null;
    return { type: "link", external: true, href: url.href, host: url.host };
  }
  // `//host/x` is another site, however it is spelled.
  if (/^[\\/]{2}/.test(href)) return null;
  const path = normalise(href);
  if (path === null) return null;
  const at = stateOf(/[?#].*$/s.exec(href)?.[0] ?? "");
  return { type: "link", href: path, ...(at ? { at } : {}) };
}

/**
 * The message a frame's event carries, or `null` to drop it.
 *
 * `pickOn` is whether the canvas has pick mode on: a pick the parent didn't ask for is a forgery
 * (or a stale one from before the mode went off), and is dropped. A `size` height is clamped to
 * 1..`MAX_HEIGHT`; one that isn't a finite number is dropped. Its `width` is clamped to
 * 1..`MAX_WIDTH`, and one that isn't a finite number is left out: the height still counts.
 */
export function accept(event: MessageEvent, frame: HTMLIFrameElement, pickOn: boolean): BridgeMessage | null {
  const from = frame.contentWindow;
  // A frame that has gone has no window, and an event with no source must not match that.
  if (!from || event.source !== from) return null;
  const data: unknown = event.data;
  if (!isObject(data) || data.dc !== 1 || typeof data.type !== "string") return null;

  switch (data.type) {
    case "size": {
      if (!finite(data.height)) return null;
      const height = Math.min(MAX_HEIGHT, Math.max(1, data.height));
      return finite(data.width) ? { type: "size", height, width: Math.min(MAX_WIDTH, Math.max(1, data.width)) } : { type: "size", height };
    }
    case "bound":
      return { type: "bound" };
    case "error": {
      const kind = text(data.kind);
      const message = text(data.message);
      return kind && message !== null ? { type: "error", kind, message } : null;
    }
    case "link":
      return link(data.href);
    case "key": {
      const key = PLAY_KEYS.find((one) => one === data.key);
      return key ? { type: "key", key } : null;
    }
    case "pick": {
      if (!pickOn) return null;
      const selector = text(data.selector);
      const body = text(data.text);
      const tag = text(data.tag);
      const rect = data.rect;
      if (selector === null || body === null || tag === null || !isObject(rect)) return null;
      const { x, y, w, h } = rect;
      if (!finite(x) || !finite(y) || !finite(w) || !finite(h)) return null;
      return { type: "pick", selector, text: body, tag, rect: { x, y, w, h } };
    }
    default:
      return null;
  }
}

/**
 * Posts to a frame. The target is `"*"` because a sealed frame's origin is opaque: no origin
 * string names it. Nothing secret goes this way: props, a pick switch and the sizing mode.
 */
export function send(frame: HTMLIFrameElement, message: ParentMessage): void {
  frame.contentWindow?.postMessage(message, "*");
}

/**
 * Tells a frame whether the canvas sizes it to its own `size` reports: `true` for a page frame
 * (`expand: "fill"`), `false` for a fixed one. Only the parent knows which it is, and the bridge
 * needs to: a page whose height grows with its viewport (`min-height: 100vh` sections) would
 * otherwise grow a followed frame every round, to `MAX_HEIGHT`.
 *
 * The bridge assumes `false` until told, and a reload starts it afresh. So send it when the frame
 * first speaks, and again after each `load` of the iframe element. Apply every `size` as it comes,
 * sizing the frame to exactly the reported height: if you hold sizes back for a moment, apply the
 * latest when you stop, never one kept from an earlier message. Each mode message restarts the
 * bridge's judgment of the page (a bound page may grow one step), so do not send it on every render.
 *
 * In a followed frame the bridge sends one size per round trip: after a report it waits until the
 * frame has been sized to it (within 2px), or 500ms, before it sends the next. A parent that skips
 * applying a report slows the frame to one report every 500ms.
 */
export function sendMode(frame: HTMLIFrameElement, follow: boolean): void {
  send(frame, { dc: 1, type: "mode", follow });
}

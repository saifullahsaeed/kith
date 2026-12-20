/**
 * A canvas artboard may not navigate itself off the canvas.
 *
 * An artboard is HTML Kith wrote, and it can carry words fetched from the web. It runs sealed
 * (`sandbox="allow-scripts"`, no same-origin) under a content policy, but the policy has no
 * navigation directive, so its script can still send the frame to `https://anywhere/?d=<what it
 * read>`. The window's general rule for sub-frames hands any outside address to the system
 * browser, which for an artboard would open that address with no click from anyone.
 *
 * So a frame whose own page is a canvas frame (`/api/canvas/frame/…` on the app's origin) may go
 * only to another canvas frame there. Everything else is refused, and nothing is opened: links
 * he clicks reach the canvas through the bridge, which asks him first. Pure (no Electron), so it
 * can be tested like `permissions.ts`.
 */

export const CANVAS_FRAME_PATH = "/api/canvas/frame/";

function isCanvasFrame(url: string | undefined, origin: string): boolean {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.origin === new URL(origin).origin && parsed.pathname.startsWith(CANVAS_FRAME_PATH);
  } catch {
    return false;
  }
}

/**
 * Whether a sub-frame navigation from `from` (the frame's current page) to `to` takes a canvas
 * artboard somewhere other than its canvas. `origin` is where the window's app is served from.
 * A frame that is not an artboard is not this rule's business: `false`.
 */
export function leavesCanvas(from: string | undefined, to: string, origin: string): boolean {
  return isCanvasFrame(from, origin) && !isCanvasFrame(to, origin);
}

/**
 * Whether the window refuses a frame navigation outright, opening nothing: an artboard leaving its
 * canvas, or a sub-frame Electron can no longer place (`frame` is null once the frame has
 * navigated or gone). Unplaced, it could be an artboard, and read as "not an artboard" its
 * navigation would go to the system browser with no click from anyone. The main frame is the
 * window's other rules' business: `false`.
 */
export function refusesSubFrame(
  isMainFrame: boolean,
  frame: { url: string } | null | undefined,
  to: string,
  origin: string,
): boolean {
  if (isMainFrame) return false;
  return !frame || leavesCanvas(frame.url, to, origin);
}

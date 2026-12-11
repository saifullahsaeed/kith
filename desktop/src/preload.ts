/**
 * The one thing the page is given, and nothing else.
 *
 * There was no preload here for a long time, and the reasoning written into `window/window.ts` was
 * sound: every security-relevant `webPreferences` default is already the safe one, and the renderer
 * only needs `fetch` to its own origin — so a preload would have been attack surface bought for
 * nothing. The "for nothing" is the part that changed. What it buys now is the event stream living
 * in the main process, which is what makes it survive a reload, authenticate properly, and stay out
 * of Chromium's six-connections-per-origin pool. See `server/events.ts`.
 *
 * The surface is one receive-only function. No `invoke`, no `send`, no way for the page to ask the
 * main process for anything — so this widens what the renderer can *hear*, not what it can *do*,
 * and it hears only events it could already have subscribed to itself over HTTP.
 *
 * `contextIsolation` and `sandbox` both stay on. A sandboxed preload still gets `contextBridge` and
 * `ipcRenderer`, which is the entire requirement.
 */

import { contextBridge, ipcRenderer } from "electron";

/** Mirrors `CHANNEL` in `server/events.ts`. The two are the whole contract. */
const CHANNEL = "kith:event";
/** Mirrors `ASK` and `STATUS` in `web/web-view-channel.ts`, which is where the reasoning for a
 *  two-way channel existing at all is written down. */
const WEB_VIEW = "kith:web-view";
const WEB_VIEW_STATUS = "kith:web-view-status";
/** Mirror `OPEN`, `CHUNK`, `END` and `CANCEL` in `server/turn-streams.ts`. */
const STREAM_OPEN = "kith:stream:open";
const STREAM_CHUNK = "kith:stream:chunk";
const STREAM_END = "kith:stream:end";
const STREAM_CANCEL = "kith:stream:cancel";
/** Mirror `CLOSE_TAB` and `NOTHING_TO_CLOSE` in `window/close-tab.ts`. */
const CLOSE_TAB = "kith:close-tab";
const NOTHING_TO_CLOSE = "kith:nothing-to-close";

/** The layout's Cmd+W, once it has said it is listening. Held here rather than in the page so
 *  that a page with no layout yet — loading, the splash — still answers: nothing closed, so the
 *  window closes. A key that does nothing at all is the one answer that is never right. */
let closeTab: (() => boolean) | null = null;
ipcRenderer.on(CLOSE_TAB, () => {
  let closed = false;
  try {
    closed = closeTab?.() === true;
  } catch {
    closed = false;
  }
  if (!closed) ipcRenderer.send(NOTHING_TO_CLOSE);
});

/** The page's callbacks for each open stream, registered before the request goes out so no chunk
 *  can arrive ahead of its listener. */
const streams = new Map<string, { chunk: (bytes: Uint8Array) => void; end: (error: string) => void }>();
let nextStream = 0;
ipcRenderer.on(STREAM_CHUNK, (_event, id: string, bytes: Uint8Array) => streams.get(id)?.chunk(bytes));
ipcRenderer.on(STREAM_END, (_event, id: string, error: string) => {
  const stream = streams.get(id);
  streams.delete(id);
  stream?.end(error);
});

contextBridge.exposeInMainWorld("kith", {
  /**
   * Listen to the app's event stream. Returns a function that stops listening.
   *
   * The page uses the presence of this function to decide it is in the desktop shell; a browser
   * tab finds nothing here and opens its own `EventSource` instead. One transport in each place,
   * chosen by what is available rather than by a flag someone has to set.
   */
  onEvent(listener: (event: { id: number; type: string; data: unknown }) => void): () => void {
    const forward = (_: unknown, event: { id: number; type: string; data: unknown }) =>
      listener(event);
    ipcRenderer.on(CHANNEL, forward);
    return () => {
      ipcRenderer.off(CHANNEL, forward);
    };
  },

  /**
   * A turn's stream — `POST /api/chat` or `/api/chat/<id>/attach` and nothing else — opened by the
   * main process, so it does not take one of the window's six connections to the server. The
   * page's `lib/backend/transport.ts` turns this back into a `Response`. See
   * `server/turn-streams.ts` for why, and for the check that refuses any other path.
   */
  stream: {
    open(
      request: { method: string; path: string; body?: string },
      onChunk: (bytes: Uint8Array) => void,
      onEnd: (error: string) => void,
    ) {
      const id = `s${++nextStream}`;
      streams.set(id, { chunk: onChunk, end: onEnd });
      const head = (
        ipcRenderer.invoke(STREAM_OPEN, id, request) as Promise<{ status: number; headers: Record<string, string> }>
      ).catch((error: unknown) => {
        streams.delete(id);
        throw error;
      });
      return { id, head };
    },
    cancel(id: string): void {
      streams.delete(id);
      ipcRenderer.send(STREAM_CANCEL, id);
    },
  },

  /**
   * Cmd+W. The handler closes the tab in front and says whether it did; `false` means there
   * was nothing to close, and the window closes instead. See `window/close-tab.ts`.
   */
  onCloseTab(handler: () => boolean): () => void {
    closeTab = handler;
    return () => {
      if (closeTab === handler) closeTab = null;
    };
  },

  /**
   * A browser pane: where it goes, and what it is showing.
   *
   * The one thing on this surface that the page can *do* rather than hear, and it exists because
   * a `WebContentsView` is composited by the main process and is invisible to CSS — so only the
   * renderer knows where the pane is and only the main process can put the view there. The verb
   * list is fixed and every call is checked against the installed plugins on the far side; see
   * `web/web-view-channel.ts`.
   *
   * Absent outside the desktop shell, which is how `browser-pane.tsx` knows to say that a
   * browser pane needs the app rather than drawing an empty rectangle.
   */
  webView: {
    ask(request: { verb: string; plugin: string; view: string; [key: string]: unknown }) {
      return ipcRenderer.invoke(WEB_VIEW, request) as Promise<Record<string, unknown>>;
    },
    onStatus(listener: (status: Record<string, unknown>) => void): () => void {
      const forward = (_: unknown, status: Record<string, unknown>) => listener(status);
      ipcRenderer.on(WEB_VIEW_STATUS, forward);
      return () => {
        ipcRenderer.off(WEB_VIEW_STATUS, forward);
      };
    },
  },
});

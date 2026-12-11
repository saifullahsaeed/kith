/**
 * `fetch` for a turn's stream — opened by the desktop shell when there is one.
 *
 * Kith's server speaks HTTP/1.1, and Chromium lets a page hold six connections to one origin over
 * it. A turn's stream is held for as long as the turn runs, so a conductor and its agents open
 * side by side used all six, and every other request the window made — opening a chat, loading
 * its history, even the reload meant to fix it — queued behind them and never left. Measured
 * 2026-12-04: the window's network process held exactly six sockets and the app was frozen.
 *
 * The event stream already lived in the main process for the same reason (`server/events.ts` in
 * the shell). This puts the two turn streams there too: `POST /api/chat` and `/attach`. The main
 * process is Node, with no such pool; it forwards the bytes over IPC and this builds an ordinary
 * `Response` from them, so every caller reads it exactly as it read `fetch`.
 *
 * In a browser tab there is no shell, and this is plain `fetch`.
 */

/** What the shell's preload offers. Mirrored in `desktop/src/preload.ts`. */
export interface StreamBridge {
  open(
    request: { method: string; path: string; body?: string },
    onChunk: (bytes: Uint8Array) => void,
    onEnd: (error: string) => void,
  ): { id: string; head: Promise<{ status: number; headers: Record<string, string> }> };
  cancel(id: string): void;
}

type Init = { method?: "GET" | "POST"; headers?: Record<string, string>; body?: string; signal?: AbortSignal };

/** Statuses a `Response` may not be given a body for. */
const NO_BODY = new Set([101, 103, 204, 205, 304]);

const aborted = () => new DOMException("The operation was aborted.", "AbortError");

export async function streamFetch(path: string, init: Init = {}): Promise<Response> {
  const bridge = window.kith?.stream;
  if (!bridge) return fetch(path, init);
  if (init.signal?.aborted) throw aborted();

  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let over = false;
  const body = new ReadableStream<Uint8Array>({
    start(started) {
      controller = started;
    },
    cancel() {
      if (over) return;
      over = true;
      bridge.cancel(opened.id);
    },
  });
  const opened = bridge.open(
    { method: init.method ?? "GET", path, ...(init.body !== undefined ? { body: init.body } : {}) },
    (bytes) => {
      if (!over) controller.enqueue(bytes);
    },
    (error) => {
      if (over) return;
      over = true;
      if (error) controller.error(new TypeError(error));
      else controller.close();
    },
  );

  // One listener for the whole life of the request: before the head it fails the call, after it
  // the body — the two things `fetch` does with an abort.
  const abort = new Promise<never>((_, reject) => {
    init.signal?.addEventListener(
      "abort",
      () => {
        if (!over) {
          over = true;
          bridge.cancel(opened.id);
          controller.error(aborted());
        }
        reject(aborted());
      },
      { once: true },
    );
  });
  abort.catch(() => {}); // settled after the race is over, or never — neither is an error

  try {
    const { status, headers } = await Promise.race([opened.head, abort]);
    return new Response(NO_BODY.has(status) ? null : body, { status, headers });
  } catch (error) {
    if (!over) {
      over = true;
      bridge.cancel(opened.id);
    }
    throw error;
  }
}

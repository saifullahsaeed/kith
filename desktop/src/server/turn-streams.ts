/**
 * A turn's stream, opened here on the window's behalf.
 *
 * The window is a Chromium page, and a page may hold six connections to one origin over HTTP/1.1
 * — which is all Kith's server speaks. A turn's stream stays open for as long as the turn runs,
 * so a conductor and its agents followed side by side used all six, and every other request the
 * window made queued behind them for good: opening a chat, loading history, the reload meant to
 * fix it. Measured 2026-12-04, twice: six sockets held by the window's network process, app
 * frozen — and six again within seconds of a clean relaunch, because the window reopened the same
 * chat with the same agents running.
 *
 * The event stream already lived here for this reason (`events.ts`). This does the same for the
 * two turn streams — `POST /api/chat` and `GET /api/chat/<id>/attach` — and nothing else: the
 * bridge forwards bytes the page could have fetched itself, and refuses every other path, so it
 * widens nothing the page can reach. Node's agent has no per-origin cap.
 */

import * as http from "node:http";

import { ipcMain, type WebContents } from "electron";

import { apiHeaders } from "./api-token";
import { BACKEND_ORIGIN } from "../config";

/** Mirrored in `preload.ts`. The four are the whole contract. */
export const OPEN = "kith:stream:open";
export const CHUNK = "kith:stream:chunk";
export const END = "kith:stream:end";
export const CANCEL = "kith:stream:cancel";

export type StreamRequest = { method: string; path: string; body?: string };

export interface StreamSink {
  head(status: number, headers: Record<string, string>): void;
  chunk(bytes: Uint8Array): void;
  /** Once, last. An error string when the stream broke or never opened. */
  end(error?: string): void;
}

/** A conversation id as the server mints them, and nothing that could climb out of the path. */
const ATTACH = /^\/api\/chat\/[A-Za-z0-9_-]+\/attach$/;

/** The only two requests the bridge will make. */
export function allowed(request: StreamRequest): boolean {
  if (request.method === "POST") return request.path === "/api/chat";
  if (request.method === "GET") return ATTACH.test(request.path);
  return false;
}

/** The response headers a caller reads; the rest stay here. */
const KEPT = ["content-type", "x-kith-turn"];

/** Open one stream and feed it to `sink`. Returns the way to stop it. */
export function openTurnStream(request: StreamRequest, sink: StreamSink, origin: string = BACKEND_ORIGIN): () => void {
  let over = false;
  const finish = (error?: string) => {
    if (over) return;
    over = true;
    sink.end(error);
  };
  const headers = apiHeaders(request.body !== undefined ? { "Content-Type": "application/json" } : {});
  const outgoing = http.request(new URL(request.path, origin), { method: request.method, headers }, (response) => {
    const kept: Record<string, string> = {};
    for (const name of KEPT) {
      const value = response.headers[name];
      if (typeof value === "string") kept[name] = value;
    }
    sink.head(response.statusCode ?? 0, kept);
    response.on("data", (part: Buffer) => {
      if (!over) sink.chunk(new Uint8Array(part));
    });
    response.on("end", () => finish());
    response.on("error", (error) => finish(String(error.message || error)));
    response.on("aborted", () => finish("the server closed the stream"));
  });
  outgoing.on("error", (error) => finish(String(error.message || error)));
  if (request.body !== undefined) outgoing.write(request.body);
  outgoing.end();
  return () => {
    if (over) return;
    over = true;
    outgoing.destroy();
  };
}

/** Streams open per window, so a reload or a closed window lets go of all of its own. */
const open = new Map<WebContents, Map<string, () => void>>();

function forget(sender: WebContents): void {
  const streams = open.get(sender);
  if (!streams) return;
  open.delete(sender);
  for (const cancel of streams.values()) cancel();
}

/** Wire the channel. Called once from `main.ts`. */
export function installTurnStreams(): void {
  ipcMain.handle(OPEN, (event, id: string, request: StreamRequest) => {
    const sender = event.sender;
    if (typeof id !== "string" || !request || !allowed(request)) {
      return Promise.reject(new Error("not a turn stream"));
    }
    let streams = open.get(sender);
    if (!streams) {
      streams = new Map();
      open.set(sender, streams);
      // A reload is a new page that knows nothing of these; a closed window cannot read them.
      sender.once("destroyed", () => forget(sender));
      sender.on("did-start-navigation", (_e, _url, isInPlace, isMainFrame) => {
        if (isMainFrame && !isInPlace) forget(sender);
      });
    }
    const mine = streams;
    return new Promise((resolve, reject) => {
      let headed = false;
      const cancel = openTurnStream(request, {
        head(status, headers) {
          headed = true;
          resolve({ status, headers });
        },
        chunk(bytes) {
          if (!sender.isDestroyed()) sender.send(CHUNK, id, bytes);
        },
        end(error) {
          mine.delete(id);
          if (!headed) reject(new Error(error || "the stream closed before it began"));
          else if (!sender.isDestroyed()) sender.send(END, id, error ?? "");
        },
      });
      mine.set(id, cancel);
    });
  });
  ipcMain.on(CANCEL, (event, id: string) => {
    const cancel = open.get(event.sender)?.get(id);
    if (!cancel) return;
    open.get(event.sender)?.delete(id);
    cancel();
  });
}

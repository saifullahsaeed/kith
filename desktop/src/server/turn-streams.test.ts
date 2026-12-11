/**
 * A turn's stream, opened from the main process on the window's behalf.
 *
 * The window may hold six connections to the server; a conductor and its agents open side by side
 * used all six and froze it (2026-12-04). Node has no such pool, so the two turn streams are
 * opened here and their bytes forwarded. Only those two: the bridge must not become a general way
 * for the page to reach the server, or anything else.
 */
import * as http from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, it } from "vitest";

import { allowed, openTurnStream, type StreamSink } from "./turn-streams";

let server: http.Server | null = null;

afterEach(async () => {
  await new Promise<void>((done) => (server ? server.close(() => done()) : done()));
  server = null;
});

function backend(handler: http.RequestListener): Promise<string> {
  server = http.createServer(handler);
  return new Promise((done) => {
    server!.listen(0, "127.0.0.1", () => done(`http://127.0.0.1:${(server!.address() as AddressInfo).port}`));
  });
}

function collect() {
  const seen = { status: 0, headers: {} as Record<string, string>, chunks: [] as string[], ended: false, error: "" };
  let finished!: () => void;
  const done = new Promise<void>((resolve) => (finished = resolve));
  const sink: StreamSink = {
    head(status, headers) {
      seen.status = status;
      seen.headers = headers;
    },
    chunk(bytes) {
      seen.chunks.push(new TextDecoder().decode(bytes));
    },
    end(error) {
      seen.ended = true;
      seen.error = error ?? "";
      finished();
    },
  };
  return { seen, sink, done };
}

describe("what it will open", () => {
  it("opens the two turn streams", () => {
    expect(allowed({ method: "POST", path: "/api/chat" })).toBe(true);
    expect(allowed({ method: "GET", path: "/api/chat/20261204-050658787-74e95d/attach" })).toBe(true);
  });

  it("opens nothing else", () => {
    expect(allowed({ method: "GET", path: "/api/chat" })).toBe(false);
    expect(allowed({ method: "POST", path: "/api/chat/x/attach" })).toBe(false);
    expect(allowed({ method: "GET", path: "/api/settings" })).toBe(false);
    expect(allowed({ method: "GET", path: "/api/chat/../settings/attach" })).toBe(false);
    expect(allowed({ method: "GET", path: "http://example.com/api/chat/x/attach" })).toBe(false);
    expect(allowed({ method: "GET", path: "/api/chat/x/attach?y=1" })).toBe(false);
  });
});

describe("carrying a stream", () => {
  it("forwards the status, the turn header and every chunk, then the end", async () => {
    const origin = await backend((req, res) => {
      res.writeHead(200, { "Content-Type": "application/x-ndjson", "X-Kith-Turn": "t-1" });
      res.write('{"type":"delta"}\n');
      setTimeout(() => res.end('{"type":"done"}\n'), 10);
    });
    const { seen, sink, done } = collect();

    openTurnStream({ method: "GET", path: "/api/chat/c1/attach" }, sink, origin);
    await done;

    expect(seen.status).toBe(200);
    expect(seen.headers["x-kith-turn"]).toBe("t-1");
    expect(seen.chunks.join("")).toBe('{"type":"delta"}\n{"type":"done"}\n');
    expect(seen.error).toBe("");
  });

  it("sends the body of a chat request as JSON", async () => {
    let received = "";
    let type = "";
    const origin = await backend((req, res) => {
      type = String(req.headers["content-type"]);
      req.on("data", (part) => (received += part));
      req.on("end", () => res.writeHead(204).end());
    });
    const { sink, done } = collect();

    openTurnStream({ method: "POST", path: "/api/chat", body: '{"messages":[]}' }, sink, origin);
    await done;

    expect(received).toBe('{"messages":[]}');
    expect(type).toBe("application/json");
  });

  it("closes the connection when cancelled", async () => {
    let closed!: () => void;
    const gone = new Promise<void>((resolve) => (closed = resolve));
    const origin = await backend((req, res) => {
      res.writeHead(200);
      res.write("x");
      req.on("close", () => closed());
    });
    const { sink } = collect();
    let started!: () => void;
    const headed = new Promise<void>((resolve) => (started = resolve));

    const cancel = openTurnStream({ method: "GET", path: "/api/chat/c1/attach" }, { ...sink, head: () => started() }, origin);
    await headed;
    cancel();

    await gone;
  });

  it("ends with an error when the server cannot be reached", async () => {
    const { seen, sink, done } = collect();

    openTurnStream({ method: "GET", path: "/api/chat/c1/attach" }, sink, "http://127.0.0.1:1");
    await done;

    expect(seen.status).toBe(0);
    expect(seen.error).not.toBe("");
  });
});

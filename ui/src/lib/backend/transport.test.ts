/**
 * A turn's stream, carried by the desktop shell instead of the window's own connection pool.
 *
 * Chromium lets a page hold six connections to one origin over HTTP/1.1, and Kith's server speaks
 * nothing else. Every running turn a pane follows is one held connection, so a conductor and four
 * agents open side by side used all six, and every other request the window made — opening a
 * chat, loading its history, a reload — queued behind them for good. That is the "whole app is
 * stuck" of 2026-12-04, measured as exactly six sockets held by the window's network process.
 *
 * In the desktop shell the stream is opened by the main process, which has no such pool, and its
 * bytes come back over IPC. The callers still get a `Response`, so nothing downstream changes.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { streamFetch } from "./transport";

type Open = (
  request: { method: string; path: string; body?: string },
  onChunk: (bytes: Uint8Array) => void,
  onEnd: (error: string) => void,
) => { id: string; head: Promise<{ status: number; headers: Record<string, string> }> };

function shell(open: Open) {
  const cancel = vi.fn();
  window.kith = { onEvent: () => () => {}, stream: { open, cancel } } as never;
  return cancel;
}

const encode = (text: string) => new TextEncoder().encode(text);

afterEach(() => {
  delete (window as { kith?: unknown }).kith;
  vi.restoreAllMocks();
});

describe("in the desktop shell", () => {
  it("hands back a Response whose body is the bytes the shell forwards", async () => {
    let push!: (bytes: Uint8Array) => void;
    let end!: (error: string) => void;
    shell((_request, onChunk, onEnd) => {
      push = onChunk;
      end = onEnd;
      return { id: "s1", head: Promise.resolve({ status: 200, headers: { "x-kith-turn": "t-9" } }) };
    });
    const fetched = vi.spyOn(globalThis, "fetch");

    const response = await streamFetch("/api/chat/c1/attach");
    push(encode('{"type":"delta"}\n'));
    push(encode('{"type":"done"}\n'));
    end("");

    expect(fetched).not.toHaveBeenCalled();
    expect(response.status).toBe(200);
    expect(response.headers.get("X-Kith-Turn")).toBe("t-9");
    expect(await response.text()).toBe('{"type":"delta"}\n{"type":"done"}\n');
  });

  it("sends the method, path and body it was given", async () => {
    const open = vi.fn<Open>(() => ({ id: "s1", head: Promise.resolve({ status: 204, headers: {} }) }));
    shell(open);

    await streamFetch("/api/chat", { method: "POST", body: '{"messages":[]}' });

    expect(open.mock.calls[0][0]).toEqual({ method: "POST", path: "/api/chat", body: '{"messages":[]}' });
  });

  it("gives a 204 no body, as fetch does", async () => {
    shell(() => ({ id: "s1", head: Promise.resolve({ status: 204, headers: {} }) }));

    const response = await streamFetch("/api/chat/c1/attach");

    expect(response.status).toBe(204);
    expect(response.body).toBeNull();
  });

  it("lets go of the stream when the reader cancels it", async () => {
    const cancel = shell(() => ({ id: "s7", head: Promise.resolve({ status: 200, headers: {} }) }));

    const response = await streamFetch("/api/chat/c1/attach");
    await response.body!.cancel();

    expect(cancel).toHaveBeenCalledWith("s7");
  });

  it("lets go of the stream when the request is aborted, and rejects like fetch", async () => {
    let resolve!: (head: { status: number; headers: Record<string, string> }) => void;
    const cancel = shell(() => ({ id: "s3", head: new Promise((done) => (resolve = done)) }));
    const controller = new AbortController();

    const pending = streamFetch("/api/chat", { method: "POST", body: "{}", signal: controller.signal });
    controller.abort();
    resolve({ status: 200, headers: {} });

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(cancel).toHaveBeenCalledWith("s3");
  });

  it("fails the body when the shell reports the stream broke", async () => {
    let end!: (error: string) => void;
    shell((_request, _onChunk, onEnd) => {
      end = onEnd;
      return { id: "s1", head: Promise.resolve({ status: 200, headers: {} }) };
    });

    const response = await streamFetch("/api/chat/c1/attach");
    end("socket hang up");

    await expect(response.text()).rejects.toThrow("socket hang up");
  });

  it("rejects when the shell could not reach the server, like a network error", async () => {
    shell(() => ({ id: "s1", head: Promise.reject(new Error("ECONNREFUSED")) }));

    await expect(streamFetch("/api/chat/c1/attach")).rejects.toThrow("ECONNREFUSED");
  });
});

describe("in a browser tab", () => {
  it("is plain fetch", async () => {
    const answer = new Response(null, { status: 204 });
    const fetched = vi.spyOn(globalThis, "fetch").mockResolvedValue(answer);

    const response = await streamFetch("/api/chat/c1/attach", { method: "GET" });

    expect(response).toBe(answer);
    expect(fetched).toHaveBeenCalledWith("/api/chat/c1/attach", { method: "GET" });
  });
});

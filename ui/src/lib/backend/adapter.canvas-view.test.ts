/**
 * What he is looking at on the canvas rides with his message, while the Canvas tab is in front.
 *
 * The server turns it into the `[On the canvas …]` line (`services/canvas_view.py`); this is the
 * window's half: what goes, when, and that what was new on one message is not new on the next.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useCanvas } from "@/lib/canvas/store";
import { canvasGone, frameErrors, lookingAt, noteWritten, showingCanvas, tweaked } from "@/lib/canvas/view";
import { useCanvasPanel } from "@/lib/design/canvas-panel";

import { createBackendAdapter } from "./adapter";

const HOST = "chat:c1";

function bodyOf(call: unknown[]): Record<string, unknown> {
  return JSON.parse(String((call[1] as RequestInit).body));
}

function streamed(): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new TextEncoder().encode('{"type":"done"}\n'));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "content-type": "application/x-ndjson" } });
}

async function send(id = "c1") {
  const adapter = createBackendAdapter({ get: () => id, set: () => {} });
  const messages = [{ role: "user" as const, content: [{ type: "text" as const, text: "make this denser" }] }];
  const running = adapter.run({
    messages,
    abortSignal: new AbortController().signal,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
  } as any) as AsyncGenerator<unknown>;
  for await (const _ of running) {
    /* the events are `stream.test.ts`'s subject */
  }
}

describe("the canvas view on a message", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(async () => streamed());
    vi.stubGlobal("fetch", fetchMock);
    useCanvas.setState({ byHost: {}, cameras: {} });
    canvasGone(HOST);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    canvasGone(HOST);
  });

  it("carries what is on screen, selected, picked and new", async () => {
    showingCanvas(HOST, "Sign-in flow", "Round 2");
    lookingAt(HOST, ["a.html", "b.html"]);
    frameErrors(HOST, "c.html", true);
    frameErrors(HOST, "a.html", false);
    const store = useCanvas.getState();
    store.select(HOST, ["b.html"]);
    store.setPicked(HOST, { file: "b.html", selector: "button.cta", text: "Continue", tag: "button", rect: { x: 1, y: 2, w: 80, h: 24 } });
    noteWritten(HOST, "make it denser");
    tweaked(HOST, "a.dc.html");
    tweaked(HOST, "a.dc.html");

    await send();

    expect(bodyOf(fetchMock.mock.calls[0]).canvasView).toEqual({
      canvas: "Sign-in flow",
      page: "Round 2",
      visible: ["a.html", "b.html"],
      selected: ["b.html"],
      picked: { file: "b.html", selector: "button.cta", text: "Continue" },
      notes: ["make it denser"],
      tweaks: ["a.dc.html"],
      errors: ["c.html"],
    });

    // The next message: the same screen, nothing new, and the pick was about the last one.
    await send();
    expect(bodyOf(fetchMock.mock.calls[1]).canvasView).toEqual({
      canvas: "Sign-in flow",
      page: "Round 2",
      visible: ["a.html", "b.html"],
      selected: ["b.html"],
      notes: [],
      tweaks: [],
      errors: ["c.html"],
    });
    expect(useCanvas.getState().byHost[HOST]?.picked).toBeUndefined();
  });

  it("is not sent when the canvas is not in front of that chat", async () => {
    showingCanvas(HOST, "Sign-in flow", "");
    noteWritten(HOST, "a sticky");
    canvasGone(HOST);

    await send();
    expect(bodyOf(fetchMock.mock.calls[0])).not.toHaveProperty("canvasView");

    // Another chat's canvas is not this chat's.
    showingCanvas("chat:other", "Pricing", "");
    await send();
    expect(bodyOf(fetchMock.mock.calls[1])).not.toHaveProperty("canvasView");
    canvasGone("chat:other");

    // A sticky written while another tab was in front is still new when it comes back.
    showingCanvas(HOST, "Sign-in flow", "");
    await send();
    expect(bodyOf(fetchMock.mock.calls[2]).canvasView).toMatchObject({ notes: ["a sticky"] });
  });

  it("forgets what was new on a canvas the column no longer shows", async () => {
    useCanvasPanel.setState({ hosts: {} });
    useCanvasPanel.getState().show(HOST, { slug: "sign-in" });
    showingCanvas(HOST, "Sign-in flow", "");
    noteWritten(HOST, "on the old canvas");
    tweaked(HOST, "a.dc.html");

    useCanvasPanel.getState().show(HOST, { slug: "pricing" });
    showingCanvas(HOST, "Pricing", "");
    await send();

    expect(bodyOf(fetchMock.mock.calls[0]).canvasView).toMatchObject({ canvas: "Pricing", notes: [], tweaks: [] });
    useCanvasPanel.setState({ hosts: {} });
  });
});

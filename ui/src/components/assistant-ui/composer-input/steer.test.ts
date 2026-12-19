/**
 * A picture said to a running turn goes with the words — and comes back if nothing took it.
 *
 * Steering took the text alone. The picture stayed in the box after its words had gone, and a
 * picture with no words was not a steer at all.
 */
import type { ComposerRuntime } from "@assistant-ui/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { steerFromComposer } from "./steer";

/** Just enough composer: text, attachments, and the four calls a steer makes. */
function composer(text: string, files: File[]) {
  const state = { text, attachments: files.map((file) => ({ file })) };
  const fake = {
    getState: () => state,
    setText: vi.fn((next: string) => {
      state.text = next;
    }),
    clearAttachments: vi.fn(async () => {
      state.attachments = [];
    }),
    addAttachment: vi.fn(async (file: File) => {
      state.attachments.push({ file });
    }),
  };
  return { fake, state, runtime: fake as unknown as ComposerRuntime };
}

/** The server, answering `{steering}` and keeping what it was sent. */
function server(steering: boolean) {
  const sent: { message: string; when?: string; attachments?: { kind: string; name: string; data: string }[] }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init?: RequestInit) => {
      sent.push(JSON.parse(String(init?.body)));
      return new Response(JSON.stringify({ steering }));
    }),
  );
  return sent;
}

const shot = () => new File([new Uint8Array([137, 80, 78, 71])], "shot.png", { type: "image/png" });

afterEach(() => vi.unstubAllGlobals());

describe("steering from the composer", () => {
  it("carries the picture with the words, and empties the box of both", async () => {
    const sent = server(true);
    const { runtime, state } = composer("it's white again", [shot()]);

    await steerFromComposer(runtime, "c-1", "it's white again");

    expect(sent[0]?.message).toBe("it's white again");
    expect(sent[0]?.attachments?.map((one) => [one.kind, one.name])).toEqual([["image", "shot.png"]]);
    expect(sent[0]?.attachments?.[0]?.data.startsWith("data:image/png;base64,")).toBe(true);
    expect(state.text).toBe("");
    expect(state.attachments).toEqual([]);
  });

  it("sends a picture with no words", async () => {
    const sent = server(true);
    const { runtime } = composer("", [shot()]);

    await steerFromComposer(runtime, "c-1", "");

    expect(sent).toHaveLength(1);
    expect(sent[0]?.attachments).toHaveLength(1);
  });

  it("⏎ is for the turn's next step and ⌘⏎ for after it — the same call, one word apart", async () => {
    const sent = server(true);
    const { runtime, state } = composer("then the docs", [shot()]);

    await steerFromComposer(runtime, "c-1", "no, the other file");
    await steerFromComposer(runtime, "c-1", "then the docs", "after");

    expect(sent.map((one) => [one.message, one.when])).toEqual([
      ["no, the other file", "now"],
      ["then the docs", "after"],
    ]);
    // Out of the box either way: what is queued lives on the server, not in this window.
    expect(state.text).toBe("");
  });

  it("puts both back when nothing took it", async () => {
    server(false);
    const file = shot();
    const { runtime, state } = composer("look", [file]);

    await steerFromComposer(runtime, "c-1", "look");

    expect(state.text).toBe("look");
    expect(state.attachments.map((one) => one.file)).toEqual([file]);
  });
});

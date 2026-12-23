/**
 * What he says in one round and what he says in the next are two paragraphs, live as well as on
 * reopening.
 *
 * Mostly a tool call sits between them and separates them. When none does — a turn that answered
 * and was sent back because something was not finished — the second answer was glued to the end of
 * the first, and came apart again when the conversation was reopened.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { createBackendAdapter } from "./adapter";

const line = (event: object) => `${JSON.stringify(event)}\n`;

type Part = { type: string; text?: string };

async function texts(events: object[]): Promise<string[]> {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const event of events) controller.enqueue(new TextEncoder().encode(line(event)));
      controller.close();
    },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(body, { status: 200, headers: { "X-Kith-Turn": "t1" } })),
  );
  const adapter = createBackendAdapter({ get: () => "c1", set: () => {} });
  const running = adapter.run({
    messages: [{ role: "user", content: [{ type: "text", text: "go" }] }],
    abortSignal: new AbortController().signal,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
  } as any) as AsyncGenerator<{ content: Part[] }>;
  let last: Part[] = [];
  for await (const update of running) last = update.content;
  return last.filter((part) => part.type === "text").map((part) => part.text ?? "");
}

const say = (text: string) => ({ type: "delta", role: "text", text });
const round = { type: "stats", stats: {} };

describe("words from two rounds", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("are two pieces, with nothing else between them", async () => {
    expect(
      await texts([
        say("Done: the page "),
        say("is built."),
        round,
        { type: "directive", text: "One screen was never opened." },
        say("Not done: one screen is cramped."),
        round,
        { type: "done" },
      ]),
    ).toEqual(["Done: the page is built.", "Not done: one screen is cramped."]);
  });

  it("are one piece within a round", async () => {
    expect(await texts([say("Done: "), say("it is live."), round, { type: "done" }])).toEqual([
      "Done: it is live.",
    ]);
  });
});

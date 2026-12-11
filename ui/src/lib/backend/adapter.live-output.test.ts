/**
 * A running command's output is drawn as it prints, and goes away when the result lands.
 *
 * The server sends `tool_output` events while a call runs (`kernel/tool_output.py`); the adapter
 * keeps the tail on the running call's part as `artifact.output`, which the row draws.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { createBackendAdapter } from "./adapter";

const line = (event: object) => `${JSON.stringify(event)}\n`;

type Part = { type: string; toolCallId?: string; artifact?: { output?: string }; result?: unknown };

function stream(chunks: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "X-Kith-Turn": "t1" } });
}

async function updates(chunks: string[]): Promise<Part[][]> {
  vi.stubGlobal("fetch", vi.fn(async () => stream(chunks)));
  const adapter = createBackendAdapter({ get: () => "c1", set: () => {} });
  const running = adapter.run({
    messages: [{ role: "user", content: [{ type: "text", text: "go" }] }],
    abortSignal: new AbortController().signal,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
  } as any) as AsyncGenerator<{ content: Part[] }>;
  const seen: Part[][] = [];
  for await (const update of running) seen.push(update.content);
  return seen;
}

const tool = (parts: Part[]) => parts.find((part) => part.type === "tool-call");

describe("a running command's output", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is on the call's part while it runs, as it arrives", async () => {
    const seen = await updates([
      line({ type: "conversation", id: "c1" }),
      line({ type: "tool_call", id: "c1", name: "shell", arguments: { command: "npm test" } }),
      line({ type: "tool_output", id: "c1", text: "RUN  v2\n" }),
      line({ type: "tool_output", id: "c1", text: " ✓ cart.test.ts\n" }),
      line({ type: "done" }),
    ]);
    // The stream's closing update repeats the last state, so read the distinct states in order.
    const outputs = [...new Set(seen.map((parts) => tool(parts)?.artifact?.output).filter(Boolean))];
    expect(outputs).toEqual(["RUN  v2\n", "RUN  v2\n ✓ cart.test.ts\n"]);
  });

  it("is dropped when the result lands — the result has all of it", async () => {
    const seen = await updates([
      line({ type: "tool_call", id: "c1", name: "shell", arguments: { command: "npm test" } }),
      line({ type: "tool_output", id: "c1", text: "RUN  v2\n" }),
      line({ type: "tool_result", id: "c1", name: "shell", result: { exitCode: 0, output: "RUN  v2\nok" } }),
      line({ type: "tool_output", id: "c1", text: "late\n" }),
      line({ type: "done" }),
    ]);
    const last = tool(seen[seen.length - 1]);
    expect(last?.result).toBeDefined();
    expect(last?.artifact).toBeUndefined();
  });

  it("keeps only the tail of a command that prints a lot", async () => {
    const big = "x".repeat(10_000) + "\n";
    const seen = await updates([
      line({ type: "tool_call", id: "c1", name: "shell", arguments: { command: "yes" } }),
      line({ type: "tool_output", id: "c1", text: big }),
      line({ type: "tool_output", id: "c1", text: big }),
      line({ type: "tool_output", id: "c1", text: "the end\n" }),
    ]);
    const output = tool(seen[seen.length - 1])?.artifact?.output ?? "";
    expect(output.length).toBeLessThanOrEqual(16_000);
    expect(output.endsWith("the end\n")).toBe(true);
  });
});

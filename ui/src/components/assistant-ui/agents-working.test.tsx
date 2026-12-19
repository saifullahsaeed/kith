/**
 * The line above the composer that says agents are still going when no turn is.
 *
 * He ends his turn when he hands over to agents, so the chat is idle while they work. Without
 * this the window would say nothing was happening.
 */
import { render, screen, waitFor } from "@/test/render";
import { afterEach, describe, expect, it, vi } from "vitest";

let running = false;
vi.mock("@assistant-ui/react", async (original) => ({
  ...(await original<typeof import("@assistant-ui/react")>()),
  useAuiState: (pick: (state: unknown) => unknown) => pick({ thread: { isRunning: running } }),
}));

import { AgentsWorking, workingLine } from "./agents-working";

const node = (name: string, over: Record<string, unknown> = {}) => ({
  id: name,
  name,
  state: "working",
  working: true,
  asking: false,
  tokens: 0,
  agents: [],
  ...over,
});

function serve(agents: unknown[]) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ self: null, agents, root: "c1", chain: [] }),
      } as Response),
    ),
  );
}

afterEach(() => {
  running = false;
  vi.unstubAllGlobals();
});

describe("the line", () => {
  it("counts everyone still going, whatever they are waiting on", () => {
    expect(workingLine({ working: 2, queued: 1, waiting: 1, asking: 0 })).toBe("4 agents working");
    expect(workingLine({ working: 1, queued: 0, waiting: 0, asking: 0 })).toBe("1 agent working");
  });

  it("is nothing when nobody is", () => {
    expect(workingLine({ working: 0, queued: 0, waiting: 0, asking: 0 })).toBe("");
  });
});

describe("above the composer", () => {
  it("says agents are working while the chat itself is idle", async () => {
    serve([node("api"), node("ui"), node("docs", { state: "done", working: false })]);
    render(<AgentsWorking conversationId="c1" />);
    expect(await screen.findByText("2 agents working")).toBeInTheDocument();
    expect(screen.getByText("he picks this up when they report")).toBeInTheDocument();
  });

  it("says nothing while a turn is running — the turn says it", async () => {
    running = true;
    serve([node("api")]);
    render(<AgentsWorking conversationId="c1" />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByText(/working/)).not.toBeInTheDocument();
  });

  it("says nothing when every agent has finished", async () => {
    serve([node("api", { state: "done", working: false })]);
    render(<AgentsWorking conversationId="c1" />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByText(/working/)).not.toBeInTheDocument();
  });
});

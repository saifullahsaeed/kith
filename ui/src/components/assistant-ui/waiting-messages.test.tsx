/**
 * The list of what you have said that nothing has taken yet.
 *
 * It replaced two things that could not see each other — rows for steers, read from the server,
 * and a card inside the composer for the one ⌘⏎ message this window was holding. These check
 * what the single list is for: the order things will happen in, what each row is called while he
 * works and when he is not, and that each row's buttons reach that row and no other.
 */
import { fireEvent, render, screen, waitFor } from "@/test/render";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Waiting } from "@/lib/commands";

let running = true;
const setText = vi.fn();
vi.mock("@assistant-ui/react", async (original) => ({
  ...(await original<typeof import("@assistant-ui/react")>()),
  useAuiState: (pick: (state: unknown) => unknown) => pick({ thread: { isRunning: running } }),
  useComposerRuntime: () => ({ getState: () => ({ text: "" }), setText }),
}));

import { arrange, WaitingMessages } from "./waiting-messages";

const steer: Waiting = { id: "a", text: "no, the other file", attached: [], when: "now" };
const first: Waiting = { id: "b", text: "then the UI side", attached: [], when: "after" };
const second: Waiting = { id: "c", text: "then the docs", attached: ["shot.png"], when: "after" };

/** A server that does what it is told, so the refetch after a change agrees with the change. */
function serve(given: Waiting[]) {
  let items = given;
  const calls: { method: string; url: string; body: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const id = String(url).split("/steer/")[1];
      if (method !== "GET") calls.push({ method, url: String(url), body: String(init?.body ?? "") });
      if (method === "DELETE") items = items.filter((one) => one.id !== id);
      if (method === "PATCH") {
        const when = (JSON.parse(String(init?.body)) as { when: Waiting["when"] }).when;
        items = items.map((one) => (one.id === id ? { ...one, when } : one));
      }
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve(method === "GET" ? { items } : { moved: true, withdrawn: true }),
      } as Response);
    }),
  );
  return calls;
}

afterEach(() => {
  running = true;
  setText.mockClear();
  vi.unstubAllGlobals();
});

describe("the order and the names", () => {
  it("steers first, then the queue in the order it was said", () => {
    const { rows } = arrange([first, steer, second], true);
    expect(rows.map((row) => [row.item.id, row.label])).toEqual([
      ["a", "Next step"],
      ["b", "After this turn"],
      ["c", "Then"],
    ]);
  });

  it("each row offers the other kind", () => {
    const { rows } = arrange([steer, first], true);
    expect(rows.map((row) => [row.action.label, row.action.to])).toEqual([
      ["After this turn", "after"],
      ["Send now", "now"],
    ]);
  });

  it("with nothing running the queue is held, and only the first is the obvious one to send", () => {
    const { rows } = arrange([first, second], false);
    expect(rows.map((row) => [row.label, row.action.label, row.action.primary])).toEqual([
      ["Held", "Send", true],
      ["Held", "Send", false],
    ]);
  });

  it("a wake line is not one of yours", () => {
    const wake: Waiting = { id: "w", text: "One of your reminders just fired.\n\n- renew it", attached: [], when: "now" };
    const { woken, rows } = arrange([wake, steer], true);
    expect(woken.map((one) => one.id)).toEqual(["w"]);
    expect(rows.map((row) => row.item.id)).toEqual(["a"]);
  });
});

describe("the list", () => {
  it("draws nothing when nothing waits", async () => {
    serve([]);
    const { container } = render(<WaitingMessages conversationId="c-1" />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("shows every waiting message, a picture by its name", async () => {
    serve([steer, first, second]);
    render(<WaitingMessages conversationId="c-1" />);
    expect(await screen.findByText("no, the other file")).toBeInTheDocument();
    expect(screen.getByText("then the UI side")).toBeInTheDocument();
    expect(screen.getByText(/shot\.png/)).toBeInTheDocument();
    expect(screen.getByText("3 waiting")).toBeInTheDocument();
  });

  it("After this turn moves that steer, and it changes on screen at once", async () => {
    const calls = serve([steer, first]);
    render(<WaitingMessages conversationId="c-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "After this turn" }));
    await waitFor(() => expect(calls).toEqual([{ method: "PATCH", url: "/api/chat/c-1/steer/a", body: '{"when":"after"}' }]));
    expect(screen.queryByText("Next step")).toBeNull();
  });

  it("Send now reaches the row it is on", async () => {
    const calls = serve([first, second]);
    render(<WaitingMessages conversationId="c-1" />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Send now" }))[1]!);
    await waitFor(() => expect(calls[0]).toEqual({ method: "PATCH", url: "/api/chat/c-1/steer/c", body: '{"when":"now"}' }));
  });

  it("taking one back leaves the others", async () => {
    const calls = serve([first, second]);
    render(<WaitingMessages conversationId="c-1" />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Take back" }))[0]!);
    await waitFor(() => expect(calls[0]).toEqual({ method: "DELETE", url: "/api/chat/c-1/steer/b", body: "" }));
  });

  it("Edit takes it back and puts the words in the box — and is not offered for a picture", async () => {
    const calls = serve([first, second]);
    render(<WaitingMessages conversationId="c-1" />);
    const edits = await screen.findAllByRole("button", { name: "Edit" });
    expect(edits).toHaveLength(1);
    fireEvent.click(edits[0]!);
    await waitFor(() => expect(setText).toHaveBeenCalledWith("then the UI side"));
    expect(calls[0]?.method).toBe("DELETE");
  });

  it("held after a stop: Send lets one go", async () => {
    running = false;
    const calls = serve([first]);
    render(<WaitingMessages conversationId="c-1" />);
    expect(await screen.findByText("Held")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(calls[0]).toEqual({ method: "PATCH", url: "/api/chat/c-1/steer/b", body: '{"when":"now"}' }));
  });
});

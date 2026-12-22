import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fireEvent, render, screen, waitFor } from "@/test/render";
import { FileHost, fileHostFor } from "@/lib/file-panel";
import { useTerminalPanel, type Session } from "@/lib/terminals";
import { TerminalPanel } from "./terminal-panel";

// xterm draws on a canvas, which jsdom has none of. What it is handed is what matters here.
vi.mock("@/components/chat/terminal-view", () => ({
  TerminalView: ({ session }: { session: Session }) => <p>screen of {session.id}</p>,
}));

const session = (over: Partial<Session>): Session => ({
  id: "t1",
  name: "zsh",
  kind: "terminal",
  by: "you",
  conversation: "c1",
  cwd: "/tmp",
  command: "",
  ran: "",
  alive: true,
  busy: false,
  startedAt: 0,
  exitCode: null,
  ...over,
});

let sessions: Session[] = [];
let ended: string[] = [];

beforeEach(() => {
  sessions = [];
  ended = [];
  useTerminalPanel.setState({ hosts: {} });
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      let body: unknown = { terminals: sessions };
      if (init?.method === "DELETE") ended.push(url.split("/").pop() ?? "");
      if (init?.method === "POST") {
        body = session({ id: "t9" });
        sessions = [...sessions, body as Session];
      }
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) } as Response);
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const panel = () =>
  render(
    <FileHost.Provider value={fileHostFor("chat:c1", () => {})}>
      <TerminalPanel conversationId="c1" />
    </FileHost.Provider>,
  );

describe("the Terminal tab", () => {
  it("opens one from empty", async () => {
    panel();
    fireEvent.click(await screen.findByRole("button", { name: "New terminal" }));
    await waitFor(() => expect(useTerminalPanel.getState().hosts["chat:c1"]?.active).toBe("t9"));
  });

  it("shows the newest until another is chosen", async () => {
    sessions = [session({ id: "t1", name: "zsh" }), session({ id: "t2", name: "zsh 2" })];
    panel();
    expect(await screen.findByText("screen of t2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "zsh" }));
    expect(await screen.findByText("screen of t1")).toBeInTheDocument();
  });

  it("closes an idle one at once, and asks about one with something running", async () => {
    sessions = [
      session({ id: "t1", name: "zsh" }),
      session({ id: "p1", name: "dev", kind: "process", by: "kith", command: "npm run dev", busy: true }),
    ];
    panel();
    fireEvent.click(await screen.findByRole("button", { name: "Close zsh" }));
    await waitFor(() => expect(ended).toEqual(["t1"]));

    fireEvent.click(screen.getByRole("button", { name: "Stop dev" }));
    expect(await screen.findByText("Stop dev?")).toBeInTheDocument();
    expect(ended).toEqual(["t1"]);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(ended).toEqual(["t1", "p1"]));
  });

  it("says how a command of his ended", async () => {
    sessions = [session({ id: "p1", name: "tests", kind: "process", by: "kith", command: "pytest", alive: false, exitCode: 2 })];
    panel();
    expect(await screen.findByText("exited 2")).toBeInTheDocument();
  });
});

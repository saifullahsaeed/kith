/**
 * Run, on a shell block in a reply.
 *
 * The part worth guarding is what happens for a command that cannot be undone: nothing may run
 * until the question is answered, and the question shows the command whole.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fireEvent, render, screen, waitFor } from "@/test/render";
import { ConversationProvider } from "@/lib/conversation";
import { FileHost, fileHostFor } from "@/lib/file-panel";
import { useTerminalPanel, type Session } from "@/lib/terminals";
import { RunBlock } from "./run-block";

const SESSION: Session = {
  id: "t1",
  name: "zsh",
  kind: "terminal",
  by: "you",
  conversation: "c1",
  cwd: "/tmp",
  command: "ls",
  ran: "ls",
  alive: true,
  busy: true,
  startedAt: 0,
  exitCode: null,
};

let sessions: Session[] = [];
let runs: { command: string; confirmed: boolean }[] = [];
let answer: (confirmed: boolean) => [number, unknown];

beforeEach(() => {
  sessions = [];
  runs = [];
  answer = () => [200, { terminal: SESSION, typed: false }];
  useTerminalPanel.setState({ hosts: {} });
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      let status = 200;
      let body: unknown = { terminals: sessions };
      if (url.endsWith("/run")) {
        const sent = JSON.parse(String(init?.body)) as { command: string; confirmed: boolean };
        runs.push(sent);
        [status, body] = answer(sent.confirmed);
      }
      return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) } as Response);
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const block = (code: string) =>
  render(
    <ConversationProvider id="c1">
      <FileHost.Provider value={fileHostFor("chat:c1", () => {})}>
        <RunBlock code={code} />
      </FileHost.Provider>
    </ConversationProvider>,
  );

const front = () => useTerminalPanel.getState().hosts["chat:c1"]?.active;

describe("Run", () => {
  it("runs the block and brings its terminal to the front", async () => {
    block("ls");
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    await waitFor(() => expect(front()).toBe("t1"));
    expect(runs).toMatchObject([{ command: "ls", confirmed: false }]);
  });

  it("asks first, showing all of it, and runs nothing when the answer is no", async () => {
    const command = "rm -rf build && echo done";
    answer = (confirmed) => (confirmed ? [200, { terminal: SESSION }] : [200, { ask: "deleting files", command }]);
    block(command);
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(await screen.findByText(command)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Run" })).toBeEnabled());
    expect(runs.some((one) => one.confirmed)).toBe(false);
    expect(front()).toBeUndefined();
  });

  it("goes to the terminal it is running in, rather than running it twice", async () => {
    sessions = [SESSION];
    block("ls");
    fireEvent.click(await screen.findByRole("button", { name: "Running" }));
    expect(front()).toBe("t1");
    expect(runs).toEqual([]);
  });

  it("says why it could not", async () => {
    answer = () => [409, { error: "eight terminals are open here already" }];
    block("ls");
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(await screen.findByText("eight terminals are open here already")).toBeInTheDocument();
  });

  it("is not offered outside a chat", () => {
    render(<RunBlock code="ls" />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});

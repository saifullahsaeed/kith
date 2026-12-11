/**
 * The conversation's task list, pinned above the composer.
 *
 * It replaced a card about the one board task a chat was working. The list is the conversation's
 * own now — tasks, each with steps, any of them handed to an agent — so these check the parts a
 * glance depends on: how far through it is, what he is on, that a long list folds instead of
 * pushing the composer down, that an agent's chip opens its conversation, and that no list draws
 * nothing at all.
 */
import { render, screen, waitFor } from "@/test/render";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent } from "@testing-library/react";

import { OpenConversation } from "@/lib/open-conversation";
import { fetchTaskList, TaskList } from "./working-on";

function serve(tasks: unknown[], live: string[] = []) {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) =>
      Promise.resolve({
        ok: true,
        json: () => Promise.resolve(String(url).includes("/api/chat/live") ? { conversations: live } : { tasks }),
      } as Response),
    ),
  );
}

const step = (id: string, text: string, status = "todo", agent?: unknown) => ({ id, text, status, agent });

const short = [
  {
    id: "1",
    title: "Read the importer",
    status: "done",
    steps: [step("1.1", "open the module", "done")],
  },
  {
    id: "2",
    title: "Fix the date parser",
    status: "doing",
    steps: [
      step("2.1", "write the failing test", "done"),
      step("2.2", "patch the parser", "doing", { name: "api", id: "agent-api", state: "working" }),
    ],
  },
];

const long = [
  {
    id: "1",
    title: "Audit the package",
    status: "doing",
    steps: ["one", "two", "three", "four", "five", "six"].map((text, i) =>
      step(`1.${i + 1}`, `step ${text}`, i === 0 ? "doing" : "todo"),
    ),
  },
];

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("reading the list", () => {
  it("reads tasks, steps and linked agents in the new shape", async () => {
    serve(short);
    const tasks = await fetchTaskList("c-1");
    expect(tasks).toHaveLength(2);
    expect(tasks[1]!.steps[1]).toEqual({
      id: "2.2",
      text: "patch the parser",
      status: "doing",
      agent: { name: "api", id: "agent-api", state: "working" },
    });
  });

  it("is empty for a conversation with no list, and for a server that says something else", async () => {
    serve([]);
    expect(await fetchTaskList("c-1")).toEqual([]);
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve(null) } as Response)));
    expect(await fetchTaskList("c-1")).toEqual([]);
  });
});

describe("the card", () => {
  it("draws nothing when there is no list", async () => {
    serve([]);
    const { container } = render(<TaskList conversationId="c-1" />);
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
    expect(container.querySelector("section")).toBeNull();
  });

  it("shows every task and its steps, and how far through it is", async () => {
    serve(short);
    render(<TaskList conversationId="c-1" />);

    expect(await screen.findByText("1 of 2 done")).toBeInTheDocument();
    expect(screen.getByText("Fix the date parser")).toBeInTheDocument();
    expect(screen.getByText("patch the parser")).toBeInTheDocument();
    // A finished task keeps its line and folds its steps away.
    expect(screen.getByText("Read the importer")).toBeInTheDocument();
    expect(screen.queryByText("open the module")).not.toBeInTheDocument();
  });

  it("marks each row todo, in progress or done", async () => {
    serve(short);
    render(<TaskList conversationId="c-1" />);

    await screen.findByText("1 of 2 done");
    expect(screen.getAllByRole("img", { name: "done" }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("img", { name: "in progress" }).length).toBeGreaterThan(0);
  });

  it("folds a long list to the line that says what he is on, and opens again", async () => {
    serve(long);
    render(<TaskList conversationId="c-1" />);

    expect(await screen.findByText(/now · step one/)).toBeInTheDocument();
    expect(screen.queryByText("step six")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show the task list" }));
    expect(await screen.findByText("step six")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide the task list" }));
    await waitFor(() => expect(screen.queryByText("step six")).not.toBeInTheDocument());
  });
});

describe("an agent beside a task", () => {
  it("shows its name and state, and opens its conversation", async () => {
    serve(short);
    const open = vi.fn();
    render(
      <OpenConversation.Provider value={open}>
        <TaskList conversationId="c-1" />
      </OpenConversation.Provider>,
    );

    const chip = await screen.findByRole("button", { name: "Open agent api, working" });
    fireEvent.click(chip);
    expect(open).toHaveBeenCalledWith("agent-api");
  });

  it("is a label, not a button, before the agent exists", async () => {
    serve([
      {
        id: "1",
        title: "Ship the release notes",
        status: "todo",
        agent: { name: "writer", id: null, state: "not_started" },
        steps: [],
      },
    ]);
    render(<TaskList conversationId="c-1" />);

    expect(await screen.findByText("writer")).toBeInTheDocument();
    expect(screen.getByText("not started")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Open agent/ })).not.toBeInTheDocument();
  });
});

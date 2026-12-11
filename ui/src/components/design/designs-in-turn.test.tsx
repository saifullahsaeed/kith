/**
 * The canvas in a reply — the place the retired ```html canvas used to occupy.
 *
 * It reads the turn's own tool calls: designs he put in front of you (`show_canvas`, or
 * `show_board` in an older transcript) and, from before tasks were removed, designs he attached
 * to one (`add_deliverable`). A reply that says "have a look" about designs made yesterday must
 * show them, and an old conversation must still show the designs it made.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DesignsInTurn } from "@/components/design/designs-in-turn";
import { useBoardOverlay } from "@/lib/design/board-overlay";
import { render, screen } from "@/test/render";

let parts: unknown[] = [];

vi.mock("@assistant-ui/react", async (original) => ({
  ...(await original<typeof import("@assistant-ui/react")>()),
  useAuiState: (select: (state: unknown) => unknown) => select({ message: { parts } }),
}));

vi.mock("@/lib/backend/brain", () => ({
  fetchWorkspaceFile: vi.fn(async () => ({ path: "", content: "" })),
  fetchDesignSystem: vi.fn(async () => null),
}));

const call = (toolName: string, args: unknown, result: unknown) => ({
  type: "tool-call",
  toolName,
  args,
  result: { ok: true, result },
});

/** Today's `show_canvas`: files in, and the board it put them on out. */
const showing = () =>
  call("show_canvas", { files: [".kith/screens/a.html", ".kith/screens/b.html"], note: "Two takes" }, {
    shown: true,
    board: "chat-c1",
    project_id: 3,
    designs: [
      { title: "A — comfortable", file: ".kith/screens/a.html" },
      { title: "B — compact", file: ".kith/screens/b.html" },
    ],
  });

/** An older one, about a task: the board is that task's. */
const shown = (name = "show_canvas") =>
  call(name, { id: 7 }, {
    shown: true,
    task: "Engagements table",
    project_id: 3,
    designs: [
      { title: "A — comfortable", file: ".kith/screens/a.html" },
      { title: "B — compact", file: ".kith/screens/b.html" },
    ],
  });

beforeEach(() => {
  parts = [];
  useBoardOverlay.getState().hide();
});

describe("the canvas in a reply", () => {
  it("is not there when the turn touched no designs", () => {
    parts = [{ type: "text", text: "morning" }];
    const { container } = render(<DesignsInTurn />);
    expect(container.firstChild).toBeNull();
  });

  it("appears for designs he showed", () => {
    parts = [showing()];
    render(<DesignsInTurn />);
    expect(screen.getByText(/Canvas · 2 designs/)).toBeInTheDocument();
    expect(screen.getByText("A — comfortable")).toBeInTheDocument();
  });

  it("appears for designs shown through `design`, the tool `show_canvas` became", () => {
    const today = showing() as { args: Record<string, unknown> };
    parts = [{ ...today, toolName: "design", args: { action: "show", ...today.args } }];
    render(<DesignsInTurn />);
    expect(screen.getByText(/Canvas · 2 designs/)).toBeInTheDocument();
    screen.getByRole("button", { name: "Open canvas" }).click();
    expect(useBoardOverlay.getState().open).toMatchObject({ board: "chat-c1", projectId: 3, title: "Two takes" });
  });

  it("still reads an older show, which was about a task", () => {
    parts = [shown()];
    render(<DesignsInTurn />);
    expect(screen.getByText(/Canvas · 2 designs/)).toBeInTheDocument();
    expect(screen.getByText("A — comfortable")).toBeInTheDocument();
  });

  it("still reads the old tool name from an older transcript", () => {
    parts = [shown("show_board")];
    render(<DesignsInTurn />);
    expect(screen.getByText(/Canvas · 2 designs/)).toBeInTheDocument();
  });

  it("counts a design attached and then shown once", () => {
    parts = [
      call("add_deliverable", { id: 7 }, {
        kind: "file",
        title: "A — comfortable",
        content: ".kith/screens/a.html",
        task_id: 7,
        project_id: 3,
      }),
      shown(),
    ];
    render(<DesignsInTurn />);
    expect(screen.getByText(/Canvas · 2 designs/)).toBeInTheDocument();
  });

  it("ignores a show that found nothing", () => {
    parts = [call("show_canvas", { id: 7 }, { shown: false, why: "no design files" })];
    const { container } = render(<DesignsInTurn />);
    expect(container.firstChild).toBeNull();
  });

  it("opens the board it names, with its designs, anchored to its project", () => {
    parts = [showing()];
    render(<DesignsInTurn />);
    screen.getByRole("button", { name: "Open canvas" }).click();
    expect(useBoardOverlay.getState().open).toMatchObject({
      board: "chat-c1",
      projectId: 3,
      title: "Two takes",
      designs: [
        { file: ".kith/screens/a.html", title: "A — comfortable" },
        { file: ".kith/screens/b.html", title: "B — compact" },
      ],
    });
  });

  it("opens an old task's canvas under that task's board", () => {
    parts = [shown()];
    render(<DesignsInTurn />);
    screen.getByRole("button", { name: "Open canvas" }).click();
    expect(useBoardOverlay.getState().open).toMatchObject({ board: "task-7", projectId: 3 });
    expect(useBoardOverlay.getState().open?.designs).toHaveLength(2);
  });

  it("opens an old attached design on its task's board", () => {
    parts = [
      call("add_deliverable", { id: 4 }, {
        kind: "file",
        title: "Sign in",
        content: "screens/sign-in.html",
        task_id: 4,
        project_id: 2,
      }),
    ];
    render(<DesignsInTurn />);
    screen.getByRole("button", { name: "Open canvas" }).click();
    expect(useBoardOverlay.getState().open).toMatchObject({
      board: "task-4",
      projectId: 2,
      designs: [{ file: "screens/sign-in.html", title: "Sign in" }],
    });
  });
});

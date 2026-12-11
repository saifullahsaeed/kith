/**
 * The board shows because it is open, not because of where you happen to be looking.
 *
 * It first shipped mounted inside `ChatPane` and gated on that pane being the focused one, which
 * turned "does the board appear" into a question about tab bookkeeping — and the answer was no
 * about half the time. Two ways it failed, both from the same mistake:
 *
 * * switching tabs *unmounts* a pane, so a board opened in one died the moment you looked at
 *   another, with the store still saying it was open;
 * * the store is global, so with two chats open the surviving pane would have drawn the other
 *   conversation's board over its own.
 *
 * A board is keyed by its own name and belongs to the window. These assert the property that
 * follows from that: what decides whether it draws is the store and nothing else — and since the
 * designs now come with the request, nothing else is asked before it does.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BoardOverlay } from "@/components/design/board-overlay";
import { useBoardOverlay } from "@/lib/design/board-overlay";
import { fetchWorkspaceFile } from "@/lib/backend/brain";
import { render, screen, waitFor } from "@/test/render";

vi.mock("@/lib/backend/brain", () => ({
  fetchWorkspaceFile: vi.fn(),
  saveWorkspaceFile: vi.fn(),
  fetchDesignSystem: vi.fn(),
  // The overlay listens for what he puts in front of you — see `use-showing`.
  fetchShowing: vi.fn(async () => null),
  takeShowing: vi.fn(async () => {}),
}));

const file = vi.mocked(fetchWorkspaceFile);

beforeEach(() => {
  file.mockReset();
  file.mockResolvedValue({ path: "", content: "" });
  useBoardOverlay.getState().hide();
});

const designs = [{ file: "screens/a.html", title: "A" }];

describe("what decides whether the board is on screen", () => {
  it("draws nothing at all until one is opened", () => {
    const { container } = render(<BoardOverlay />);
    expect(container.firstChild).toBeNull();
  });

  it("draws as soon as the store says a board is open", async () => {
    render(<BoardOverlay />);
    useBoardOverlay.getState().show({ board: "chat-c1", projectId: 3, title: "Engagements table", designs });

    expect(await screen.findByText("Engagements table")).toBeInTheDocument();
    expect(screen.getByText(/1 design ·/)).toBeInTheDocument();
  });

  it("needs no conversation, no pane and no focus", async () => {
    // The regression this file exists for. Nothing here is a chat, and the board still draws.
    render(<BoardOverlay />);
    useBoardOverlay.getState().show({ board: "task-9", projectId: null, designs: [] });

    expect(await screen.findByText("Canvas")).toBeInTheDocument();
  });

  it("goes away when it is closed, and can be opened again", async () => {
    const { container } = render(<BoardOverlay />);

    useBoardOverlay.getState().show({ board: "task-9", projectId: null, title: "Loose board", designs: [] });
    await screen.findByText("Loose board");

    useBoardOverlay.getState().hide();
    await waitFor(() => expect(container.firstChild).toBeNull());

    useBoardOverlay.getState().show({ board: "task-9", projectId: null, title: "Loose board", designs: [] });
    expect(await screen.findByText("Loose board")).toBeInTheDocument();
  });

  it("reads an old task's arrangement from the file it always had", async () => {
    // Rekeyed by name, `task-12` is still `boards/task-12.board.json`.
    render(<BoardOverlay />);
    useBoardOverlay.getState().show({ board: "task-12", projectId: 3, designs });

    await waitFor(() => expect(file).toHaveBeenCalledWith("boards/task-12.board.json", 3));
  });

  it("puts a conversation's board in its own file", async () => {
    render(<BoardOverlay />);
    useBoardOverlay.getState().show({ board: "chat-abc", projectId: 3, designs });

    await waitFor(() => expect(file).toHaveBeenCalledWith("boards/chat-abc.board.json", 3));
  });
});

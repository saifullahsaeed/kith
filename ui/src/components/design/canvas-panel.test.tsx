/**
 * The canvas opens beside the chat that asked for it, and nowhere else.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CanvasPanel, hostForConversation, showCanvasIn } from "@/components/design/canvas-panel";
import { useLayout } from "@/components/shell/layout/store";
import { useBoardOverlay } from "@/lib/design/board-overlay";
import { useColumnWiden } from "@/lib/column";
import { useCanvasPanel } from "@/lib/design/canvas-panel";
import { render, screen } from "@/test/render";

vi.mock("@/lib/backend/brain", () => ({
  fetchWorkspaceFile: vi.fn(async () => ({ path: "", content: "" })),
  saveWorkspaceFile: vi.fn(),
  fetchDesignSystem: vi.fn(),
}));

const board = { board: "chat-c1", projectId: 3, title: "Sign in", designs: [{ file: "screens/a.html", title: "A" }] };

beforeEach(() => {
  useCanvasPanel.setState({ hosts: {} });
  useBoardOverlay.getState().hide();
  localStorage.clear();
});

describe("which chat a board he shows goes to", () => {
  it("is the tab holding his conversation", () => {
    expect(hostForConversation("c1", ["c0", "c1"], {})).toBe("chat:c1");
  });

  it("is the conductor's tab when the conversation is one of its agents", () => {
    expect(hostForConversation("agent-7", ["c1"], { c1: { open: ["agent-7"] } })).toBe("chat:c1");
  });

  it("is the root chat's tab for an agent nobody opened", () => {
    // His complaint: an agent's design went nowhere (or over the whole window) — it is the
    // root chat's work, so it goes beside that chat.
    expect(hostForConversation("agent-7", ["c0", "c1"], {}, "c1")).toBe("chat:c1");
  });

  it("is nowhere when that conversation is not on screen", () => {
    // Not popped up beside a chat about something else.
    expect(hostForConversation("c9", ["c1"], { c1: { open: ["agent-7"] } })).toBe("");
    expect(hostForConversation("c9", ["c1"], {}, "c4")).toBe("");
    expect(hostForConversation("", ["c1"], {})).toBe("");
  });
});

describe("showing a board in a chat", () => {
  it("puts it in that chat's column, not over the window", () => {
    const attach = vi.spyOn(useLayout.getState(), "attach");
    useLayout.setState({ attach });
    showCanvasIn("chat:c1", board);

    expect(useCanvasPanel.getState().hosts["chat:c1"]?.board).toEqual(board);
    expect(attach).toHaveBeenCalledWith("chat:c1", { surface: "canvas", conversationId: "c1" });
    expect(useBoardOverlay.getState().open).toBeNull();
  });

  it("asks the column for the whole tab only when he did", () => {
    showCanvasIn("chat:c1", board);
    expect(useColumnWiden.getState().asks["chat:c1"] ?? 0).toBe(0);
    showCanvasIn("chat:c1", board, true);
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.asked).toBe(2);
    expect(useColumnWiden.getState().asks["chat:c1"]).toBe(1);
  });

  it("falls back to the window only outside a chat", () => {
    showCanvasIn("", board);
    expect(useBoardOverlay.getState().open).toEqual(board);
  });

  it("is remembered with the column across a relaunch", () => {
    showCanvasIn("chat:c1", board);
    expect(JSON.parse(localStorage.getItem("kith-canvas-panels") || "{}")["chat:c1"]).toEqual(board);
  });
});

describe("the Canvas panel", () => {
  it("says so when this chat has shown nothing", () => {
    render(<CanvasPanel host="chat:c1" />);
    expect(screen.getByText("Nothing on the canvas yet.")).toBeInTheDocument();
  });

  it("names the board and counts its designs", () => {
    useCanvasPanel.getState().show("chat:c1", board);
    render(<CanvasPanel host="chat:c1" />);
    expect(screen.getByText("Sign in")).toBeInTheDocument();
    expect(screen.getByText("1 design")).toBeInTheDocument();
  });
});

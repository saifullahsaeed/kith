/**
 * The canvas opens beside the chat that asked for it, and nowhere else.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CanvasPanel, hostForConversation, showCanvasIn } from "@/components/design/canvas-panel";
import { useLayout } from "@/components/shell/layout/store";
import { fetchCanvas, ticketFor } from "@/lib/canvas/api";
import { useBoardOverlay } from "@/lib/design/board-overlay";
import { useColumnWiden } from "@/lib/column";
import { adhocOf, useCanvasPanel } from "@/lib/design/canvas-panel";
import { render, screen } from "@/test/render";

vi.mock("@/lib/canvas/api", async (original) => ({
  ...(await original<typeof import("@/lib/canvas/api")>()),
  fetchCanvases: vi.fn(async () => []),
  fetchCanvas: vi.fn(),
  ticketFor: vi.fn(),
}));

const legacy = { board: "chat-c1", projectId: 3, title: "Sign in", designs: [{ file: "/w/screens/a.html", title: "A" }] };
const saved = { slug: "sign-in" };

beforeEach(() => {
  useCanvasPanel.setState({ hosts: {} });
  useColumnWiden.setState({ wide: {} });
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

describe("showing a canvas in a chat", () => {
  it("puts it in that chat's column, not over the window", () => {
    const attach = vi.spyOn(useLayout.getState(), "attach");
    useLayout.setState({ attach });
    showCanvasIn("chat:c1", saved);

    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toEqual(saved);
    expect(attach).toHaveBeenCalledWith("chat:c1", { surface: "canvas", conversationId: "c1" });
    expect(useBoardOverlay.getState().canvas).toBeNull();
  });

  it("asks the column for the whole tab only when he did", () => {
    showCanvasIn("chat:c1", saved);
    expect(useColumnWiden.getState().wide["chat:c1"] ?? false).toBe(false);
    showCanvasIn("chat:c1", saved, true);
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.asked).toBe(2);
    expect(useColumnWiden.getState().wide["chat:c1"]).toBe(true);
  });

  it("keeps where his view should go until the canvas has moved it there", () => {
    showCanvasIn("chat:c1", saved, false, { page: "p2" });
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.focus).toEqual({ page: "p2" });
    useCanvasPanel.getState().takeFocus("chat:c1");
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.focus).toBeUndefined();
  });

  it("falls back to the window only outside a chat, whatever it shows", () => {
    showCanvasIn("", saved);
    expect(useBoardOverlay.getState().canvas).toEqual(saved);
    showCanvasIn("", adhocOf(legacy));
    expect(useBoardOverlay.getState().canvas).toEqual({
      adhoc: { files: legacy.designs, title: "Sign in", project: 3 },
    });
  });

  it("is remembered with the column across a relaunch", () => {
    showCanvasIn("chat:c1", saved);
    expect(JSON.parse(localStorage.getItem("kith-canvas-panels") || "{}")["chat:c1"]).toEqual(saved);
  });

  it("reads a column remembered before canvases were folders as a view of the same pages", async () => {
    localStorage.setItem("kith-canvas-panels", JSON.stringify({ "chat:c1": legacy }));
    vi.resetModules();
    const fresh = await import("@/lib/design/canvas-panel");
    expect(fresh.useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toEqual({
      adhoc: { files: legacy.designs, title: "Sign in", project: 3 },
    });
  });
});

describe("the Canvas panel", () => {
  it("says so when this chat has shown nothing", () => {
    render(<CanvasPanel host="chat:c1" />);
    expect(screen.getByText("Nothing on the canvas yet.")).toBeInTheDocument();
  });

  it("draws the canvas this chat showed, under its title", async () => {
    vi.mocked(fetchCanvas).mockResolvedValue({
      index: { title: "Sign in", pages: [], boards: {}, order: [], notes: {} },
      version: "v1",
      files: {},
    });
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: "/api/canvas/frame/T/" });
    useCanvasPanel.getState().show("chat:c1", saved);
    render(<CanvasPanel host="chat:c1" />);
    expect(await screen.findByText("Sign in")).toBeInTheDocument();
    expect(fetchCanvas).toHaveBeenCalledWith("sign-in");
    expect(ticketFor).toHaveBeenCalledWith("sign-in");
  });

  it("draws a page deleted since the turn as missing, and the rest as they are", async () => {
    const box = { y: 0, w: 1440, h: 900 };
    vi.mocked(ticketFor).mockResolvedValue({
      ticket: "adhoc-1",
      base: "/api/canvas/frame/adhoc-1/",
      index: {
        title: "Sign in",
        pages: [],
        boards: { "a.html": { ...box, x: 0, title: "A" }, "b.html": { ...box, x: 1520, title: "B", missing: true } },
        order: ["a.html", "b.html"],
        notes: {},
      },
    });
    useCanvasPanel.getState().show("chat:c1", adhocOf({ ...legacy, designs: [...legacy.designs, { file: "/w/screens/b.html", title: "B" }] }));
    const { container } = render(<CanvasPanel host="chat:c1" />);
    await screen.findByText("Sign in");
    const frame = (file: string) => container.querySelector(`[data-file="${file}"]`);
    await vi.waitFor(() => expect(frame("b.html")).not.toBeNull());
    expect(frame("b.html")).toHaveTextContent("drawing…");
    expect(frame("a.html")).not.toHaveTextContent("drawing…");
  });
});

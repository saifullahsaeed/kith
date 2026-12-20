/**
 * The canvas over the window, for a request that comes from no chat.
 *
 * It shows because the store says so, not because of where you happen to be looking (it was
 * mounted in `ChatPane` once, and a board opened in one pane died when you looked at another).
 * What it draws is the column's own `CanvasPane`, host `""`, so these assert the window opens
 * on a saved canvas or a temporary view, that Esc closes it, and that Esc inside Play or a
 * note goes to those first.
 */
import { act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BoardOverlay } from "@/components/design/board-overlay";
import { openShownCanvas, showCanvasIn } from "@/components/design/canvas-panel";
import { fetchCanvas, ticketFor } from "@/lib/canvas/api";
import { useCanvas } from "@/lib/canvas/store";
import { useBoardOverlay } from "@/lib/design/board-overlay";
import { useCanvasPanel } from "@/lib/design/canvas-panel";
import { render, screen, waitFor } from "@/test/render";

vi.mock("@/lib/canvas/api", async (original) => ({
  ...(await original<typeof import("@/lib/canvas/api")>()),
  fetchCanvases: vi.fn(async () => []),
  fetchCanvas: vi.fn(),
  ticketFor: vi.fn(),
}));

const box = { y: 0, w: 1440, h: 900 };

beforeEach(() => {
  useBoardOverlay.getState().hide();
  useCanvasPanel.setState({ hosts: {} });
  useCanvas.setState({ byHost: {} });
  localStorage.clear();
  vi.mocked(fetchCanvas).mockResolvedValue({
    index: { title: "Sign in", pages: [], boards: {}, order: [], notes: {} },
    version: "v1",
    files: {},
  });
  vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: "/api/canvas/frame/T/" });
});

function press(key: string) {
  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  });
}

describe("what decides whether the canvas is over the window", () => {
  it("draws nothing at all until one is opened", () => {
    const { container } = render(<BoardOverlay />);
    expect(container.firstChild).toBeNull();
  });

  it("draws a saved canvas in the pane when a request outside any chat shows one, and Esc closes it", async () => {
    const { container } = render(<BoardOverlay />);
    showCanvasIn("", { slug: "sign-in" });

    expect(await screen.findByText("Sign in")).toBeInTheDocument();
    expect(fetchCanvas).toHaveBeenCalledWith("sign-in");
    expect(ticketFor).toHaveBeenCalledWith("sign-in");
    expect(screen.getByLabelText("Close the canvas")).toBeInTheDocument();

    press("Escape");
    await waitFor(() => expect(container.firstChild).toBeNull());
    expect(useBoardOverlay.getState().canvas).toBeNull();
  });

  it("closes from its button too, and can be opened again", async () => {
    const { container } = render(<BoardOverlay />);
    useBoardOverlay.getState().show({ slug: "sign-in" });
    await screen.findByText("Sign in");

    screen.getByLabelText("Close the canvas").click();
    await waitFor(() => expect(container.firstChild).toBeNull());

    useBoardOverlay.getState().show({ slug: "sign-in" });
    expect(await screen.findByText("Sign in")).toBeInTheDocument();
  });

  it("draws a temporary view of pages as the column does", async () => {
    vi.mocked(ticketFor).mockResolvedValue({
      ticket: "adhoc-1",
      base: "/api/canvas/frame/adhoc-1/",
      index: { title: "Two takes", pages: [], boards: { "a.html": { ...box, x: 0, title: "A" } }, order: ["a.html"], notes: {} },
    });
    const { container } = render(<BoardOverlay />);
    showCanvasIn("", { adhoc: { files: [{ file: "/w/screens/a.html", title: "A" }], title: "Two takes", project: 3 } });

    expect(await screen.findByText("Two takes")).toBeInTheDocument();
    await waitFor(() => expect(container.querySelector('[data-file="a.html"]')).not.toBeNull());
  });

  it("leaves Esc to Play: the first one steps back to the canvas, the next closes", async () => {
    render(<BoardOverlay />);
    showCanvasIn("", { slug: "sign-in" });
    await screen.findByText("Sign in");

    // Play is on: its own Escape handler runs first (capture) and marks the key handled.
    const leave = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        useCanvas.getState().setMode("", "canvas");
      }
    };
    useCanvas.getState().setMode("", "play", "a.html");
    window.addEventListener("keydown", leave, true);
    press("Escape");
    window.removeEventListener("keydown", leave, true);

    expect(useBoardOverlay.getState().canvas).toEqual({ slug: "sign-in" });
    expect(useCanvas.getState().byHost[""]?.mode).toBe("canvas");
    press("Escape");
    await waitFor(() => expect(useBoardOverlay.getState().canvas).toBeNull());
  });

  it("takes the keyboard from the chat it covers, so Esc closes it, and gives it back after", async () => {
    // The composer under it keeps focus otherwise, and its editor claims Escape for itself.
    const editor = document.createElement("div");
    editor.tabIndex = 0;
    editor.addEventListener("keydown", (event) => event.key === "Escape" && event.preventDefault());
    document.body.appendChild(editor);
    editor.focus();
    const { container } = render(<BoardOverlay />);
    showCanvasIn("", { slug: "sign-in" });
    await screen.findByText("Sign in");

    expect(container.contains(document.activeElement)).toBe(true);
    act(() => {
      document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    });
    await waitFor(() => expect(container.firstChild).toBeNull());
    expect(document.activeElement).toBe(editor);
    editor.remove();
  });

  it("follows the pane's own canvas switch", async () => {
    render(<BoardOverlay />);
    showCanvasIn("", { slug: "sign-in" });
    await screen.findByText("Sign in");
    useCanvasPanel.getState().show("", { slug: "checkout" });
    expect(useBoardOverlay.getState().canvas).toEqual({ slug: "checkout" });
  });

  it("is not remembered across a relaunch: the window it covered is gone", () => {
    showCanvasIn("", { slug: "sign-in" });
    expect(JSON.parse(localStorage.getItem("kith-canvas-panels") || "{}")).toEqual({});
  });
});

describe("a showing he asks for, with no chat to put it beside", () => {
  const request = { conversation: "c9", root: "c9", canvas: { slug: "sign-in" }, full: false };

  it("covers the window when no chat is open at all", () => {
    openShownCanvas(request, [], {});
    expect(useBoardOverlay.getState().canvas).toEqual({ slug: "sign-in" });
  });

  it("does not cover the window over a chat about something else", () => {
    openShownCanvas(request, ["c1"], {});
    expect(useBoardOverlay.getState().canvas).toBeNull();
    expect(useCanvasPanel.getState().hosts["chat:c9"]).toBeUndefined();
  });

  it("still goes beside its own chat when that is open", () => {
    openShownCanvas(request, ["c9"], {});
    expect(useBoardOverlay.getState().canvas).toBeNull();
    expect(useCanvasPanel.getState().hosts["chat:c9"]?.canvas).toEqual({ slug: "sign-in" });
  });
});

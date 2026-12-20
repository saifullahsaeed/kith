/**
 * Play: one artboard at 1:1, following its links, and never opening anything by itself.
 *
 * Frames are driven the way the bridge drives them: `postMessage`s from the frame's own window,
 * which the frame's listener checks (`protocol.accept`) before the store and this view see them.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PlayView } from "@/components/canvas/play-view";
import type { CanvasIndex } from "@/lib/canvas/api";
import { useCanvas } from "@/lib/canvas/store";
import { act, fireEvent, render, screen } from "@/test/render";

vi.mock("@/lib/canvas/api", async (original) => ({
  ...(await original<typeof import("@/lib/canvas/api")>()),
  reportFrame: vi.fn(async () => {}),
  patchCanvas: vi.fn(),
}));

const BASE = "/api/canvas/frame/T/";
const HOST = "chat:p1";
const INDEX: CanvasIndex = {
  title: "Sign-in flow",
  pages: [],
  boards: {
    "a.dc.html": { x: 0, y: 0, w: 390, h: 844, title: "Sign in", is_interactive: true },
    "b.dc.html": { x: 470, y: 0, w: 390, h: 844, title: "Welcome", is_interactive: true },
  },
  order: ["a.dc.html", "b.dc.html"],
  notes: {},
};
const FILES = { "a.dc.html": "1", "b.dc.html": "1" };

const shown = (container: HTMLElement) => container.querySelector<HTMLElement>("[data-file]")?.dataset.file;
const iframe = (container: HTMLElement) => container.querySelector("iframe")!;

/** What the bridge in `frame` would post. */
function post(frame: HTMLIFrameElement, data: unknown) {
  act(() => {
    window.dispatchEvent(new MessageEvent("message", { data, source: frame.contentWindow }));
  });
}

function play() {
  return render(<PlayView host={HOST} slug="sign-in-flow" index={INDEX} files={FILES} base={BASE} />);
}

beforeEach(() => {
  useCanvas.setState({ byHost: {}, cameras: {} });
  useCanvas.getState().setMode(HOST, "play", "a.dc.html");
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("play", () => {
  it("link_moves_to_sibling_and_back", () => {
    // A link clicked on the board before Play opened is not followed now.
    useCanvas.getState().setLink(HOST, { file: "a.dc.html", href: "b.dc.html" });
    const { container } = play();
    expect(shown(container)).toBe("a.dc.html");
    expect(iframe(container).getAttribute("src")).toBe(`${BASE}a.dc.html?v=1`);
    // At 1:1: the frame is its own width on screen, not scaled.
    expect(iframe(container).style.transform).toBe("scale(1)");
    expect(screen.getByRole("button", { name: "Back" })).toBeDisabled();

    post(iframe(container), { dc: 1, type: "link", href: "b.dc.html" });
    expect(useCanvas.getState().byHost[HOST]).toMatchObject({ mode: "play", file: "b.dc.html", link: undefined });
    expect(shown(container)).toBe("b.dc.html");
    expect(iframe(container).getAttribute("src")).toBe(`${BASE}b.dc.html?v=1`);

    // A page that isn't on this canvas: nowhere to go, and it says so.
    post(iframe(container), { dc: 1, type: "link", href: "elsewhere.html" });
    expect(shown(container)).toBe("b.dc.html");
    expect(screen.getByText(/elsewhere\.html isn't on this canvas/)).toBeInTheDocument();
    // A link out of the canvas folder never reaches Play at all.
    post(iframe(container), { dc: 1, type: "link", href: "../../x.html" });
    expect(shown(container)).toBe("b.dc.html");

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(useCanvas.getState().byHost[HOST]).toMatchObject({ mode: "play", file: "a.dc.html" });
    expect(shown(container)).toBe("a.dc.html");
    expect(screen.getByRole("button", { name: "Back" })).toBeDisabled();
  });

  it("focus_does_not_follow_links", () => {
    useCanvas.getState().setMode(HOST, "focus", "a.dc.html");
    const { container } = play();
    post(iframe(container), { dc: 1, type: "link", href: "b.dc.html" });
    expect(shown(container)).toBe("a.dc.html");
    expect(useCanvas.getState().byHost[HOST]).toMatchObject({ mode: "focus", file: "a.dc.html" });
  });

  it("escape_returns_to_canvas", () => {
    useCanvas.getState().keepCamera(HOST, { page: null, view: { x: 10, y: 20, zoom: 0.3 }, touched: true });
    play();

    fireEvent.keyDown(document.body, { key: "Escape" });

    expect(useCanvas.getState().byHost[HOST]).toMatchObject({ mode: "canvas", file: undefined });
    // The board's camera is where he left it.
    expect(useCanvas.getState().cameras[HOST]).toEqual({ page: null, view: { x: 10, y: 20, zoom: 0.3 }, touched: true });
  });

  it("an_external_link_waits_for_a_click", () => {
    const opened = vi.spyOn(window, "open").mockReturnValue(null);
    const { container } = play();

    post(iframe(container), { dc: 1, type: "link", href: "https://evil.example/?d=secret" });
    expect(opened).not.toHaveBeenCalled();
    const bar = screen.getByRole("status");
    expect(bar).toHaveTextContent("Open evil.example?");
    expect(bar).toHaveAttribute("title", "https://evil.example/?d=secret");
    // Still on the artboard: nothing moved.
    expect(shown(container)).toBe("a.dc.html");
    // A second link while he reads the first cannot change what Open opens.
    post(iframe(container), { dc: 1, type: "link", href: "https://other.example/?d=secret" });
    expect(screen.getByRole("status")).toHaveTextContent("Open evil.example?");
    expect(screen.getByRole("status")).toHaveAttribute("title", "https://evil.example/?d=secret");

    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(opened).toHaveBeenCalledTimes(1);
    expect(opened).toHaveBeenCalledWith("https://evil.example/?d=secret", "_blank", "noopener");
    expect(screen.queryByRole("status")).toBeNull();

    // Dismissed, it opens nothing.
    post(iframe(container), { dc: 1, type: "link", href: "https://other.example/" });
    fireEvent.click(screen.getByRole("button", { name: "Don't open it" }));
    expect(screen.queryByRole("status")).toBeNull();
    expect(opened).toHaveBeenCalledTimes(1);
  });
});

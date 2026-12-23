/**
 * Play: one artboard at 1:1, following its links, and never opening anything by itself.
 *
 * Frames are driven the way the bridge drives them: `postMessage`s from the frame's own window,
 * which the frame's listener checks (`protocol.accept`) before the store and this view see them.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PlayView } from "@/components/canvas/play-view";
import { reportFrame, type CanvasIndex } from "@/lib/canvas/api";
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
  useCanvas.setState({ byHost: {}, cameras: {}, fit: "fit", hints: false });
  localStorage.clear();
  useCanvas.getState().setMode(HOST, "play", "a.dc.html");
});

afterEach(() => {
  vi.mocked(reportFrame).mockClear();
  vi.restoreAllMocks();
});

describe("play", () => {
  it("link_moves_to_sibling_and_back", () => {
    // A link clicked on the board before Play opened is not followed now.
    useCanvas.getState().setLink(HOST, { file: "a.dc.html", href: "b.dc.html" });
    const { container } = play();
    expect(shown(container)).toBe("a.dc.html");
    expect(iframe(container).getAttribute("src")).toBe(`${BASE}a.dc.html?v=1`);
    // It was designed 390 wide and is drawn 390 wide, whatever it is scaled to.
    expect(iframe(container).style.width).toBe("390px");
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

  it("opens_a_screen_in_the_state_its_link_asks_for", () => {
    const { container } = play();
    post(iframe(container), { dc: 1, type: "link", href: "b.dc.html?status=rejected#history" });
    expect(shown(container)).toBe("b.dc.html");
    expect(iframe(container).getAttribute("src")).toBe(`${BASE}b.dc.html?v=1&status=rejected#history`);

    // The same screen in another state is a move of its own, and Back undoes one at a time.
    post(iframe(container), { dc: 1, type: "link", href: "b.dc.html?status=approved" });
    expect(iframe(container).getAttribute("src")).toBe(`${BASE}b.dc.html?v=1&status=approved`);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(iframe(container).getAttribute("src")).toBe(`${BASE}b.dc.html?v=1&status=rejected#history`);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(iframe(container).getAttribute("src")).toBe(`${BASE}a.dc.html?v=1`);
  });

  it("goes_forward_again_and_back_to_the_start", () => {
    const { container } = play();
    expect(screen.getByRole("button", { name: "Forward" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Start again" })).toBeDisabled();
    post(iframe(container), { dc: 1, type: "link", href: "b.dc.html" });
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    fireEvent.click(screen.getByRole("button", { name: "Forward" }));
    expect(shown(container)).toBe("b.dc.html");
    fireEvent.click(screen.getByRole("button", { name: "Start again" }));
    expect(shown(container)).toBe("a.dc.html");
    expect(screen.getByRole("button", { name: "Back" })).toBeDisabled();
  });

  it("steps_through_the_page_with_buttons_and_arrows_from_the_window_or_the_page", () => {
    const { container } = play();
    expect(screen.getByText("1 / 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous screen" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Next screen" }));
    expect(shown(container)).toBe("b.dc.html");
    expect(screen.getByRole("button", { name: "Next screen" })).toBeDisabled();
    fireEvent.keyDown(container.querySelector("[data-play]")!, { key: "ArrowLeft" });
    expect(shown(container)).toBe("a.dc.html");
    // A click in the page gave it the keyboard: it hands the key over.
    post(iframe(container), { dc: 1, type: "key", key: "ArrowRight" });
    expect(shown(container)).toBe("b.dc.html");
    post(iframe(container), { dc: 1, type: "key", key: "Escape" });
    expect(useCanvas.getState().byHost[HOST]).toMatchObject({ mode: "canvas", selected: ["b.dc.html"] });
  });

  it("fits_the_window_the_way_he_chooses_and_remembers_it", () => {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ width: 832, height: 632, left: 0, top: 0 } as DOMRect);
    const { container, unmount } = play();
    const scale = () => Number(/scale\((.+)\)/.exec(iframe(container).style.transform)![1]);
    expect(scale()).toBeCloseTo(600 / 844);

    const choose = (name: string) => {
      fireEvent.click(screen.getByRole("button", { name: "How it fits" }));
      fireEvent.click(screen.getByRole("option", { name }));
    };
    choose("Fit width");
    expect(scale()).toBeCloseTo(800 / 390);
    choose("100%");
    expect(scale()).toBe(1);
    choose("Lay out to the window");
    expect(iframe(container).style.width).toBe("832px");
    expect(scale()).toBe(1);
    choose("Lay out as a tablet");
    expect(iframe(container).style.width).toBe("834px");

    unmount();
    expect(localStorage.getItem("kith.canvas.fit")).toBe("tablet");
  });

  it("a_page_laid_out_at_another_size_does_not_say_what_the_design_did", () => {
    const { container } = play();
    act(() => useCanvas.getState().setFit("phone"));
    post(iframe(container), { dc: 1, type: "size", height: 2000 });
    expect(reportFrame).not.toHaveBeenCalled();
    act(() => useCanvas.getState().setFit("fit"));
    act(() => useCanvas.getState().setMode(HOST, "play", "b.dc.html"));
    post(iframe(container), { dc: 1, type: "size", height: 844 });
    expect(reportFrame).toHaveBeenCalledTimes(1);
  });

  it("a_state_a_link_asked_for_is_not_reported_as_how_the_file_draws", () => {
    const { container } = play();
    act(() => useCanvas.getState().setMode(HOST, "play", "b.dc.html", "?status=rejected"));
    post(iframe(container), { dc: 1, type: "size", height: 2000 });
    expect(reportFrame).not.toHaveBeenCalled();
    act(() => useCanvas.getState().setMode(HOST, "play", "b.dc.html", "#history"));
    post(iframe(container), { dc: 1, type: "size", height: 844 });
    expect(reportFrame).toHaveBeenCalledTimes(1);
  });

  it("keeps_the_last_screen_up_until_the_next_has_drawn", () => {
    vi.useFakeTimers();
    const { container } = play();
    post(iframe(container), { dc: 1, type: "size", height: 844 });
    const first = iframe(container);
    post(first, { dc: 1, type: "link", href: "b.dc.html" });
    // The same element, still loaded, over the one being drawn: no white in between.
    expect(first.isConnected).toBe(true);
    expect(container.querySelectorAll("iframe")).toHaveLength(2);
    expect(shown(container)).toBe("b.dc.html");
    // It is a picture now: what it says moves nothing.
    post(first, { dc: 1, type: "link", href: "a.dc.html" });
    expect(shown(container)).toBe("b.dc.html");
    post(iframe(container), { dc: 1, type: "size", height: 844 });
    expect(first.isConnected).toBe(false);

    // A page that never draws does not leave the old one standing in for it.
    post(iframe(container), { dc: 1, type: "link", href: "a.dc.html" });
    expect(container.querySelectorAll("iframe")).toHaveLength(2);
    act(() => void vi.advanceTimersByTime(1000));
    expect(container.querySelectorAll("iframe")).toHaveLength(1);
    vi.useRealTimers();
  });

  it("shows_where_the_links_are_when_asked", () => {
    const { container } = play();
    const sent = vi.spyOn(iframe(container).contentWindow!, "postMessage");
    fireEvent.load(iframe(container));
    expect(sent).toHaveBeenCalledWith({ dc: 1, type: "play", on: true, hints: false }, "*");
    fireEvent.click(screen.getByRole("button", { name: "Show the links" }));
    expect(sent).toHaveBeenCalledWith({ dc: 1, type: "play", on: true, hints: true }, "*");
  });

  it("does_not_take_the_keyboard_from_what_he_is_writing", () => {
    const box = document.createElement("textarea");
    document.body.append(box);
    box.focus();
    play();
    expect(document.activeElement).toBe(box);
    box.remove();
  });
});

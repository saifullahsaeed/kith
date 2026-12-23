/**
 * The canvas board: what it opens on, which frames it runs, when it reloads one, what it tells
 * the server, and what Escape does to it.
 *
 * jsdom lays nothing out, so the surface's size is stubbed (every element measures as a 1000×600
 * box at the origin) and positions are read off the styles the board sets. Frames are driven the
 * way the bridge drives them: a `load`, then `postMessage`s from the frame's own window.
 */
import { FileText } from "lucide-react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CanvasBoard } from "@/components/canvas/canvas-board";
import { CanvasFrame, LOAD_AFTER, REST_AFTER, SAVE_EVERY, WIDEN_AFTER } from "@/components/canvas/canvas-frame";
import { CanvasPane } from "@/components/canvas/canvas-pane";
import { withCompanions } from "@/components/shell/companions";
import { fetchCanvas, patchCanvas, reportFrame, ticketFor, type CanvasData, type CanvasIndex } from "@/lib/canvas/api";
import { useCanvas } from "@/lib/canvas/store";
import { useColumnWiden } from "@/lib/column";
import { setActiveComposer } from "@/lib/active-composer";
import { canvasView } from "@/lib/canvas/view";
import { useCanvasPanel } from "@/lib/design/canvas-panel";
import { MAX_WIDTH } from "@/lib/canvas/protocol";
import { keys } from "@/lib/query-keys";
import type { ComposerRuntime } from "@assistant-ui/react";
import { act, fireEvent, render, screen, testQueryClient, waitFor, within } from "@/test/render";

vi.mock("@/lib/canvas/api", async (original) => ({
  ...(await original<typeof import("@/lib/canvas/api")>()),
  fetchCanvases: vi.fn(async () => []),
  fetchCanvas: vi.fn(),
  ticketFor: vi.fn(),
  patchCanvas: vi.fn(),
  reportFrame: vi.fn(async () => {}),
}));

const SURFACE = { width: 1000, height: 600 };
const BASE = "/api/canvas/frame/T/";

function index(boards: CanvasIndex["boards"], extra: Partial<CanvasIndex> = {}): CanvasIndex {
  return { title: "Sign in", pages: [], boards, order: Object.keys(boards), notes: {}, ...extra };
}

const screen1440 = (x: number, y = 0) => ({ x, y, w: 1440, h: 900 });

beforeEach(() => {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
    x: 0,
    y: 0,
    left: 0,
    top: 0,
    width: SURFACE.width,
    height: SURFACE.height,
    right: SURFACE.width,
    bottom: SURFACE.height,
    toJSON: () => ({}),
  } as DOMRect);
  useCanvas.setState({ byHost: {}, cameras: {}, fit: "fit", list: false });
  useCanvasPanel.setState({ hosts: {} });
  useColumnWiden.setState({ wide: {} });
  vi.mocked(patchCanvas).mockReset();
  vi.mocked(reportFrame).mockReset().mockResolvedValue(undefined);
});

afterEach(() => {
  vi.useRealTimers();
});

/** Where the board drew each frame, in surface px: the world's offset plus the frame's own box. */
function drawn(container: HTMLElement) {
  const world = container.querySelector<HTMLElement>("[data-world]")!;
  const [, tx, ty] = /translate\(([-\d.e]+)px, ([-\d.e]+)px\)/.exec(world.style.transform)!;
  return Object.fromEntries(
    [...container.querySelectorAll<HTMLElement>("[data-file]")].map((el) => {
      const left = Number(tx) + parseFloat(el.style.left);
      const top = Number(ty) + parseFloat(el.style.top);
      return [
        el.dataset.file!,
        { left, top, right: left + parseFloat(el.style.width), bottom: top + parseFloat(el.style.height) },
      ];
    }),
  );
}

const frameOf = (container: HTMLElement, file: string) =>
  container.querySelector<HTMLElement>(`[data-file="${CSS.escape(file)}"]`);
const iframeOf = (container: HTMLElement, file: string) => frameOf(container, file)?.querySelector("iframe") ?? null;

/** What the bridge in `frame` would post. */
function post(frame: HTMLIFrameElement, data: unknown) {
  act(() => {
    window.dispatchEvent(new MessageEvent("message", { data, source: frame.contentWindow }));
  });
}

describe("the canvas board", () => {
  it("opens_fitted_to_the_current_page", () => {
    const shown = index(
      {
        "a.html": screen1440(0),
        "b.html": screen1440(1520),
        "c.html": { ...screen1440(0, 1400), w: 390, h: 844 },
        // On the other page, far off: fitting the page must not try to show it.
        "elsewhere.html": { ...screen1440(90000, 9000), page: "p2" },
      },
      { pages: [{ id: "p1", name: "Round 1" }, { id: "p2", name: "Round 2" }] },
    );
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1", "b.html": "1", "c.html": "1" }} base={BASE} />,
    );

    const boxes = drawn(container);
    expect(Object.keys(boxes).sort()).toEqual(["a.html", "b.html", "c.html"]);
    for (const box of Object.values(boxes)) {
      expect(box.left).toBeGreaterThanOrEqual(0);
      expect(box.top).toBeGreaterThanOrEqual(0);
      expect(box.right).toBeLessThanOrEqual(SURFACE.width);
      expect(box.bottom).toBeLessThanOrEqual(SURFACE.height);
    }
  });

  it("only_frames_near_the_view_are_live", () => {
    const boards = Object.fromEntries(Array.from({ length: 60 }, (_, i) => [`s${i}.html`, screen1440(i * 1520)]));
    const files = Object.fromEntries(Object.keys(boards).map((file) => [file, "1"]));
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={index(boards)} files={files} base={BASE} />,
    );

    const live = Object.keys(boards).filter((file) => iframeOf(container, file));
    expect(live.length).toBeGreaterThan(0);
    expect(live.length).toBeLessThan(60);
    // A row 91,000px long cannot fit at the smallest zoom: the view is its middle.
    expect(live).toContain("s30.html");
    for (const far of ["s0.html", "s59.html"]) {
      expect(iframeOf(container, far)).toBeNull();
      expect(frameOf(container, far)).not.toBeNull();
      expect(frameOf(container, far)!.querySelector("[data-placeholder]")).not.toBeNull();
    }
  });

  it("sixty_artboards_at_fit_zoom_all_draw_a_few_at_a_time", () => {
    // Every frame loads over the origin's six sockets: sixty at once froze the window, and twelve
    // at most left the other forty-eight as blank boxes for as long as he looked.
    const boards = Object.fromEntries(
      Array.from({ length: 60 }, (_, i) => [`s${i}.html`, screen1440((i % 10) * 1520, Math.floor(i / 10) * 1400)]),
    );
    const files = Object.fromEntries(Object.keys(boards).map((file) => [file, "1"]));
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={index(boards)} files={files} base={BASE} />,
    );
    const loaded = new Set<HTMLIFrameElement>();
    const running = () => [...container.querySelectorAll("iframe")];
    expect(running().length).toBe(3);
    for (let round = 0; round < 60 && loaded.size < 60; round++) {
      const loading = running().filter((one) => !loaded.has(one));
      expect(loading.length).toBeLessThanOrEqual(3);
      loaded.add(loading[0]);
      fireEvent.load(loading[0]);
      // What has drawn stays drawn.
      for (const one of loaded) expect(one.isConnected).toBe(true);
    }
    expect(running().length).toBe(60);
    expect(container.querySelectorAll("[data-placeholder]").length).toBe(0);
  });

  it("a_page_that_never_loads_does_not_hold_up_the_rest", () => {
    vi.useFakeTimers();
    const boards = Object.fromEntries(Array.from({ length: 6 }, (_, i) => [`s${i}.html`, screen1440(i * 1520)]));
    const files = Object.fromEntries(Object.keys(boards).map((file) => [file, "1"]));
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={index(boards)} files={files} base={BASE} />,
    );
    expect(container.querySelectorAll("iframe").length).toBe(3);
    act(() => void vi.advanceTimersByTime(LOAD_AFTER));
    expect(container.querySelectorAll("iframe").length).toBe(6);
  });

  it("a_changed_file_version_reloads_only_that_frame", () => {
    const shown = index({ "a.html": screen1440(0), "b.html": screen1440(1520), "c.html": screen1440(3040) });
    const files = { "a.html": "10:1", "b.html": "10:1", "c.html": "10:1" };
    const props = { host: "chat:c1", slug: "s", version: "v1", index: shown, base: BASE };
    const { container, rerender } = render(<CanvasBoard {...props} files={files} />);
    const before = ["a.html", "b.html", "c.html"].map((file) => iframeOf(container, file)!);
    const srcs = before.map((one) => one.getAttribute("src"));
    expect(srcs[1]).toBe(`${BASE}b.html?v=10%3A1`);

    rerender(<CanvasBoard {...props} files={{ ...files, "b.html": "12:2" }} />);

    const after = ["a.html", "b.html", "c.html"].map((file) => iframeOf(container, file)!);
    expect(after[0]).toBe(before[0]);
    expect(after[2]).toBe(before[2]);
    expect(after[0].getAttribute("src")).toBe(srcs[0]);
    expect(after[2].getAttribute("src")).toBe(srcs[2]);
    expect(after[1].getAttribute("src")).toBe(`${BASE}b.html?v=12%3A2`);
  });

  it("a_missing_file_shows_drawing_placeholder", () => {
    // Laid out by Kith before he has written it: on the canvas, not on disk.
    const shown = index({ "a.html": screen1440(0), "Next.dc.html": screen1440(1520) });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );

    expect(iframeOf(container, "Next.dc.html")).toBeNull();
    expect(frameOf(container, "Next.dc.html")).toHaveTextContent("drawing…");
    expect(iframeOf(container, "a.html")).not.toBeNull();
  });

  it("a_frame_reports_once_per_file_version", () => {
    const shown = index({ "a.html": screen1440(0) });
    const props = { host: "chat:c1", slug: "s", version: "v1", index: shown, base: BASE };
    const { container, rerender } = render(<CanvasBoard {...props} files={{ "a.html": "1" }} />);

    const first = iframeOf(container, "a.html")!;
    fireEvent.load(first);
    post(first, { dc: 1, type: "size", height: 900 });
    post(first, { dc: 1, type: "size", height: 900 });
    post(first, { dc: 1, type: "size", height: 640 });

    expect(reportFrame).toHaveBeenCalledTimes(1);
    expect(reportFrame).toHaveBeenCalledWith("s", {
      file: "a.html",
      file_version: "1",
      errors: [],
      overflow: false,
      height: 900,
    });

    rerender(<CanvasBoard {...props} files={{ "a.html": "2" }} />);
    const second = iframeOf(container, "a.html")!;
    fireEvent.load(second);
    post(second, { dc: 1, type: "size", height: 1200 });
    post(second, { dc: 1, type: "size", height: 1200 });

    expect(reportFrame).toHaveBeenCalledTimes(2);
    expect(vi.mocked(reportFrame).mock.calls[1]).toEqual([
      "s",
      { file: "a.html", file_version: "2", errors: [], overflow: true, height: 1200 },
    ]);
  });

  /* The server keeps one report per frame and each replaces the last, so whatever goes out last
     must be the frame as it is then, not as it was when something queued it. */
  const lastReport = () => vi.mocked(reportFrame).mock.calls.at(-1)?.[1];

  it("an_error_before_the_size_is_sent_with_the_size", () => {
    // A .dc.html announces a broken hole before it has a size.
    vi.useFakeTimers();
    const shown = index({ "a.html": screen1440(0) });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "error", kind: "hole", message: "missing.hole is unknown" });
    post(frame, { dc: 1, type: "size", height: 1200 });
    act(() => vi.advanceTimersByTime(1000));

    expect(lastReport()).toEqual({
      file: "a.html",
      file_version: "1",
      errors: [{ kind: "hole", message: "missing.hole is unknown" }],
      overflow: true,
      height: 1200,
    });
  });

  it("an_error_after_the_size_is_sent_as_the_frame_is_when_it_goes", () => {
    vi.useFakeTimers();
    const shown = index({ "a.html": screen1440(0) });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 600 });
    post(frame, { dc: 1, type: "error", kind: "script", message: "x is not defined" });
    act(() => vi.advanceTimersByTime(100));
    post(frame, { dc: 1, type: "size", height: 1200 });
    act(() => vi.advanceTimersByTime(1000));

    expect(reportFrame).toHaveBeenCalledTimes(2);
    expect(lastReport()).toMatchObject({ errors: [{ kind: "script", message: "x is not defined" }], overflow: true, height: 1200 });
  });

  it("a_silent_frame_that_then_draws_is_reported_drawn", () => {
    vi.useFakeTimers();
    const shown = index({ "a.html": screen1440(0) });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    act(() => vi.advanceTimersByTime(5000));
    expect(lastReport()).toMatchObject({ height: null, errors: [{ kind: "render" }] });

    // An error while it says it didn't render, then its size, inside the error's quiet time.
    post(frame, { dc: 1, type: "error", kind: "script", message: "late" });
    post(frame, { dc: 1, type: "size", height: 900 });
    act(() => vi.advanceTimersByTime(1000));

    expect(lastReport()).toEqual({
      file: "a.html",
      file_version: "1",
      errors: [{ kind: "script", message: "late" }],
      overflow: false,
      height: 900,
    });
  });

  it("an_error_still_waiting_is_sent_when_the_board_goes", () => {
    vi.useFakeTimers();
    const shown = index({ "a.html": screen1440(0) });
    const { container, unmount } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 900 });
    post(frame, { dc: 1, type: "error", kind: "script", message: "x is not defined" });
    unmount();

    expect(reportFrame).toHaveBeenCalledTimes(2);
    expect(lastReport()).toMatchObject({ errors: [{ kind: "script", message: "x is not defined" }], height: 900 });
  });

  it("shown_again_a_frame_reports_again", () => {
    const shown = index({ "a.html": screen1440(0) });
    const props = { host: "chat:c1", slug: "s", version: "v1", index: shown, files: { "a.html": "1" }, base: BASE };
    const { container, rerender } = render(<CanvasBoard {...props} epoch={1} />);
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 900 });
    expect(reportFrame).toHaveBeenCalledTimes(1);

    rerender(<CanvasBoard {...props} epoch={2} />);
    expect(reportFrame).toHaveBeenCalledTimes(2);
    expect(lastReport()).toEqual({ file: "a.html", file_version: "1", errors: [], overflow: false, height: 900 });
  });

  it("a_page_frame_is_its_reported_height_until_the_page_grows_with_its_viewport", () => {
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill" } });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    const sent = vi.spyOn(frame.contentWindow!, "postMessage");
    fireEvent.load(frame);
    // Told it is a page frame on load, so its bridge measures for a frame that follows it.
    expect(sent).toHaveBeenCalledWith({ dc: 1, type: "mode", follow: true }, "*");
    expect(frame.style.height).toBe("900px");

    post(frame, { dc: 1, type: "size", height: 1300.4 });
    expect(frame.style.height).toBe("1300px");
    // Past the height just set by 16, at once, twice in a row: `min-height: 100vh` plus a margin.
    post(frame, { dc: 1, type: "size", height: 1316 });
    expect(frame.style.height).toBe("1316px");
    post(frame, { dc: 1, type: "size", height: 1332 });
    // Held, and back to the height it loaded at (R39).
    expect(frame.style.height).toBe("900px");
    post(frame, { dc: 1, type: "size", height: 1348 });
    expect(frame.style.height).toBe("900px");

    // A reload starts afresh.
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 1500 });
    expect(frame.style.height).toBe("1500px");
  });

  it("a_page_frame_height_is_saved_once_it_rests", () => {
    vi.useFakeTimers();
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill" } });
    vi.mocked(patchCanvas).mockResolvedValue({ index: shown, version: "v2" });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 1100 });
    act(() => vi.advanceTimersByTime(600));
    post(frame, { dc: 1, type: "size", height: 1350 });
    act(() => vi.advanceTimersByTime(900));
    expect(patchCanvas).not.toHaveBeenCalled();

    act(() => vi.advanceTimersByTime(200));
    expect(patchCanvas).toHaveBeenCalledTimes(1);
    expect(patchCanvas).toHaveBeenCalledWith("s", "v1", [{ op: "arrange", artboards: [{ file: "a.html", h: 1350 }] }]);

    // The same height again is nothing new to save.
    post(frame, { dc: 1, type: "size", height: 1350 });
    act(() => vi.advanceTimersByTime(5000));
    expect(patchCanvas).toHaveBeenCalledTimes(1);
  });

  it("a_width_only_report_leaves_the_rest_timer_alone", () => {
    vi.useFakeTimers();
    const onFound = vi.fn();
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill", widens: true } });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug={null} version="" index={shown} files={{ "a.html": "" }} base={BASE} onFound={onFound} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 1100, width: 1440 });
    act(() => vi.advanceTimersByTime(600));
    // Only the width moved: the height's rest is still due a second after the height came.
    post(frame, { dc: 1, type: "size", height: 1100, width: 1600 });
    act(() => vi.advanceTimersByTime(REST_AFTER - 600 + 10));
    expect(onFound.mock.calls).toEqual([["a.html", { h: 1100 }]]);
    act(() => vi.advanceTimersByTime(WIDEN_AFTER));
    expect(onFound.mock.calls).toEqual([
      ["a.html", { h: 1100 }],
      ["a.html", { w: 1600 }],
    ]);
  });

  it("a_saved_canvas_fill_frame_reporting_wide_content_keeps_its_width_and_saves_nothing", () => {
    vi.useFakeTimers();
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill" } });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 900, width: 2000 });
    act(() => vi.advanceTimersByTime(5000));
    expect(iframeOf(container, "a.html")!.style.width).toBe("1440px");
    expect(patchCanvas).not.toHaveBeenCalled();
  });

  it("a_page_that_grows_on_its_own_clock_is_followed_not_held", () => {
    // steps.html: 200px more every 400ms, from 600. Equal steps, but none of them answers a
    // resize: each comes long after the frame was last sized (R37).
    vi.useFakeTimers();
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill" } });
    vi.mocked(patchCanvas).mockResolvedValue({ index: shown, version: "v2" });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 600 });
    for (let step = 1; step <= 6; step++) {
      act(() => vi.advanceTimersByTime(400));
      post(frame, { dc: 1, type: "size", height: 600 + 200 * step });
    }

    expect(frame.style.height).toBe("1800px");
    act(() => vi.advanceTimersByTime(1000));
    expect(patchCanvas).toHaveBeenCalledTimes(1);
    expect(patchCanvas).toHaveBeenCalledWith("s", "v1", [{ op: "arrange", artboards: [{ file: "a.html", h: 1800 }] }]);
  });

  it("a_page_that_grows_right_after_each_resize_is_held_and_never_saved", () => {
    // 120px past each height, each within 50ms of the frame being sized to it: the page grows
    // with its viewport. Its height is an accident of the viewport it was held at; saved, it is
    // the next open's viewport, and the page climbs every time the canvas opens.
    vi.useFakeTimers();
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill" } });
    vi.mocked(patchCanvas).mockResolvedValue({ index: shown, version: "v2" });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 1020 });
    act(() => vi.advanceTimersByTime(50));
    post(frame, { dc: 1, type: "size", height: 1140 });
    expect(frame.style.height).toBe("1140px");
    act(() => vi.advanceTimersByTime(50));
    post(frame, { dc: 1, type: "size", height: 1260 });

    // Held, back at the height it loaded at, whatever the page says after.
    expect(frame.style.height).toBe("900px");
    for (let tick = 0; tick < 30; tick++) {
      act(() => vi.advanceTimersByTime(100));
      post(frame, { dc: 1, type: "size", height: tick % 2 ? 1140 : 1020 });
    }
    expect(frame.style.height).toBe("900px");
    expect(patchCanvas).not.toHaveBeenCalled();
  });

  it("a_page_the_bridge_finds_bound_is_a_screen_tall_and_never_saved", () => {
    // Twice.html: two 100vh sections. The bridge reports 1800, then 3600, then holds, and says so.
    vi.useFakeTimers();
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill" } });
    vi.mocked(patchCanvas).mockResolvedValue({ index: shown, version: "v2" });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 1800 });
    post(frame, { dc: 1, type: "size", height: 3600 });
    post(frame, { dc: 1, type: "bound" });

    // Back to the screen it was drawn for, where the rows below already make room for it.
    expect(frame.style.height).toBe("900px");
    // What the page measures there is news for its overflow, not for its height.
    post(frame, { dc: 1, type: "size", height: 1800 });
    expect(frame.style.height).toBe("900px");
    expect(frameOf(container, "a.html")).toHaveTextContent("overflows");
    act(() => vi.advanceTimersByTime(5000));
    expect(patchCanvas).not.toHaveBeenCalled();

    // A reload starts afresh.
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "size", height: 1300 });
    expect(frame.style.height).toBe("1300px");
  });

  it("a_page_that_has_drawn_is_still_there_when_the_view_comes_back", () => {
    // It used to go as soon as the view left it, and every pan or zoom out drew the row again.
    const shown = index({ "a.html": { ...screen1440(0), expand: "fill" } });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1" }} base={BASE} />,
    );
    const surface = container.querySelector<HTMLElement>("[data-world]")!.parentElement!;
    const first = iframeOf(container, "a.html")!;
    fireEvent.load(first);
    post(first, { dc: 1, type: "size", height: 1020 });
    expect(first.style.height).toBe("1020px");

    fireEvent.wheel(surface, { deltaX: 50000, deltaY: 0 });
    fireEvent.wheel(surface, { deltaX: -50000, deltaY: 0 });
    expect(iframeOf(container, "a.html")).toBe(first);
    expect(first.style.height).toBe("1020px");
  });

  it("a_page_frame_starts_again_at_its_board_height_when_it_loads_again", () => {
    // Past the most that run at once a page goes, and comes back as a new document. A page frame
    // starts at its board's height. Kept at the height it had followed to, the next document is
    // laid out at that viewport, and a page bound to it grows a step past it: a step for every
    // time it went and came back.
    const props = {
      file: "a.html",
      board: { ...screen1440(0), expand: "fill" as const },
      zoom: 1,
      version: "1",
      base: BASE,
      visible: true,
      selected: false,
      through: false,
      pickOn: false,
      epoch: 0,
      onRest: () => {},
      onLink: () => {},
      onPick: () => {},
      onPointerDown: () => {},
    };
    const { container, rerender } = render(<CanvasFrame {...props} live />);
    const first = iframeOf(container, "a.html")!;
    fireEvent.load(first);
    post(first, { dc: 1, type: "size", height: 1020 });
    expect(first.style.height).toBe("1020px");
    rerender(<CanvasFrame {...props} live={false} />);
    expect(iframeOf(container, "a.html")).toBeNull();
    rerender(<CanvasFrame {...props} live />);
    expect(iframeOf(container, "a.html")!.style.height).toBe("900px");
  });

  it("drag_release_patches_arrange_once", async () => {
    const shown = index({ "a.html": screen1440(0), "b.html": screen1440(1520) });
    vi.mocked(patchCanvas).mockResolvedValue({ index: shown, version: "v2" });
    const { container } = render(
      <CanvasBoard host="chat:c1" slug="s" version="v1" index={shown} files={{ "a.html": "1", "b.html": "1" }} base={BASE} />,
    );
    const handle = frameOf(container, "a.html")!.querySelector<HTMLElement>("[data-shield]")!;

    fireEvent.pointerDown(handle, { clientX: 100, clientY: 100, button: 0, pointerId: 1 });
    for (const [x, y] of [[110, 104], [140, 120], [180, 150], [200, 160]]) {
      fireEvent.pointerMove(handle, { clientX: x, clientY: y, pointerId: 1 });
    }
    expect(patchCanvas).not.toHaveBeenCalled();
    fireEvent.pointerUp(handle, { clientX: 200, clientY: 160, pointerId: 1 });

    expect(patchCanvas).toHaveBeenCalledTimes(1);
    const [slug, version, ops] = vi.mocked(patchCanvas).mock.calls[0];
    expect([slug, version]).toEqual(["s", "v1"]);
    expect(ops).toHaveLength(1);
    expect(ops[0].op).toBe("arrange");
    const moved = (ops[0] as { artboards: { file: string; x: number; y: number }[] }).artboards;
    expect(moved.map((one) => one.file)).toEqual(["a.html"]);
    // 100px right and 60px down on screen, in board units at the fitted zoom.
    expect(moved[0].x).toBeGreaterThan(100);
    expect(moved[0].y).toBeGreaterThan(60);
    expect(moved[0].x / moved[0].y).toBeCloseTo(100 / 60, 1);
    await waitFor(() => expect(useCanvas.getState().byHost["chat:c1"]?.selected).toEqual(["a.html"]));
    expect(patchCanvas).toHaveBeenCalledTimes(1);
  });

  it("a_failed_refetch_keeps_the_canvas_it_has", async () => {
    const data: CanvasData = { index: index({ "a.html": screen1440(0) }), version: "v1", files: { "a.html": "1" } };
    vi.mocked(fetchCanvas).mockResolvedValueOnce(data).mockRejectedValue(new Error("the server went away"));
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const client = testQueryClient();
    const { container } = render(<CanvasPane host="chat:c1" />, { client });
    await screen.findByText("Sign in");

    await act(() => client.refetchQueries({ queryKey: keys.canvas("sign-in") }));
    await waitFor(() => expect(client.getQueryState(keys.canvas("sign-in"))?.status).toBe("error"));

    expect(screen.queryByText(/can't be opened/)).toBeNull();
    expect(frameOf(container, "a.html")).not.toBeNull();
  });

  it("a_tab_switch_keeps_the_camera", async () => {
    // The canvas tab's body goes when another tab is picked, and comes back new.
    const data: CanvasData = {
      index: index({ "a.html": screen1440(0), "b.html": screen1440(1520) }),
      version: "v1",
      files: { "a.html": "1", "b.html": "1" },
    };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const first = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Sign in");
    const world = () => first.container.querySelector<HTMLElement>("[data-world]")!;
    const fitted = world().style.transform;
    fireEvent.wheel(world().parentElement!, { deltaX: 300, deltaY: 120 });
    fireEvent.wheel(world().parentElement!, { ctrlKey: true, deltaY: -120, clientX: 400, clientY: 200 });
    const moved = world().style.transform;
    const zoom = within(first.container).getByText(/^\d+%$/).textContent;
    expect(moved).not.toBe(fitted);
    first.unmount();

    const again = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Sign in");
    expect(again.container.querySelector<HTMLElement>("[data-world]")!.style.transform).toBe(moved);
    expect(within(again.container).getByText(/^\d+%$/).textContent).toBe(zoom);
  });

  it("escape_leaves_full_window_but_does_not_close", async () => {
    const data: CanvasData = { index: index({ "a.html": screen1440(0) }), version: "v1", files: { "a.html": "1" } };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const closed = vi.fn();

    render(
      <>
        {withCompanions(
          { surface: "chat", conversationId: "c1" },
          <p>the chat</p>,
          [{ key: "canvas@c1", title: "Canvas", icon: FileText, body: <CanvasPane host="chat:c1" /> }],
          closed,
        )}
      </>,
    );
    await screen.findByText("Sign in");

    fireEvent.click(screen.getByRole("button", { name: "Canvas full width" }));
    expect(useColumnWiden.getState().wide["chat:c1"]).toBe(true);

    fireEvent.keyDown(document.body, { key: "Escape" });

    expect(useColumnWiden.getState().wide["chat:c1"]).toBe(false);
    expect(screen.getByText("Sign in")).toBeInTheDocument();
    expect(screen.getByText("the chat")).toBeInTheDocument();
    expect(closed).not.toHaveBeenCalled();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toEqual({ slug: "sign-in" });
  });

  it("escape_with_the_canvas_switcher_open_closes_only_the_menu", async () => {
    const data: CanvasData = { index: index({ "a.html": screen1440(0) }), version: "v1", files: { "a.html": "1" } };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    render(
      <>
        {withCompanions(
          { surface: "chat", conversationId: "c1" },
          <p>the chat</p>,
          [{ key: "canvas@c1", title: "Canvas", icon: FileText, body: <CanvasPane host="chat:c1" /> }],
          vi.fn(),
        )}
      </>,
    );
    await screen.findByText("Sign in");
    fireEvent.click(screen.getByRole("button", { name: "Canvas full width" }));
    fireEvent.click(screen.getByRole("button", { name: "Switch canvas" }));
    expect(screen.getByRole("listbox")).toBeInTheDocument();

    fireEvent.keyDown(document.body, { key: "Escape" });

    expect(screen.queryByRole("listbox")).toBeNull();
    expect(useColumnWiden.getState().wide["chat:c1"]).toBe(true);

    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(useColumnWiden.getState().wide["chat:c1"]).toBe(false);
  });

  it("a_frame_is_given_its_saved_props_and_pick_mode", () => {
    const shown = index({ "a.dc.html": { ...screen1440(0), props: { accent: "#3B82F6" } } });
    const props = { host: "chat:c1", slug: "s", version: "v1", files: { "a.dc.html": "1" }, base: BASE };
    const { container, rerender } = render(<CanvasBoard {...props} index={shown} />);
    const frame = iframeOf(container, "a.dc.html")!;
    const sent = vi.spyOn(frame.contentWindow!, "postMessage");

    fireEvent.load(frame);
    // What the canvas saved, not the component's defaults.
    expect(sent).toHaveBeenCalledWith({ dc: 1, type: "props", props: { accent: "#3B82F6" } }, "*");
    expect(sent).not.toHaveBeenCalledWith(expect.objectContaining({ type: "pick" }), "*");

    act(() => useCanvas.getState().setPickOn("chat:c1", true));
    expect(sent).toHaveBeenLastCalledWith({ dc: 1, type: "pick", on: true }, "*");
    act(() => useCanvas.getState().setPickOn("chat:c1", false));
    expect(sent).toHaveBeenLastCalledWith({ dc: 1, type: "pick", on: false }, "*");

    // Kith tweaked it: the page hears the new value now, once.
    sent.mockClear();
    rerender(<CanvasBoard {...props} index={index({ "a.dc.html": { ...screen1440(0), props: { accent: "#111111" } } })} />);
    rerender(<CanvasBoard {...props} index={index({ "a.dc.html": { ...screen1440(0), props: { accent: "#111111" } } })} />);
    expect(sent.mock.calls).toEqual([[{ dc: 1, type: "props", props: { accent: "#111111" } }, "*"]]);
  });

  it("a_pick_goes_to_the_composer_once_and_pick_mode_goes_off", async () => {
    const data: CanvasData = { index: index({ "a.html": screen1440(0) }), version: "v1", files: { "a.html": "1" } };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    let text = "what about";
    const composer = { getState: () => ({ text }), setText: vi.fn((next: string) => (text = next)) };
    setActiveComposer(composer as unknown as ComposerRuntime);
    const { container } = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Sign in");
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);

    // Before pick mode is on, a frame's pick is a forgery.
    post(frame, { dc: 1, type: "pick", selector: "#x", text: "X", tag: "a", rect: { x: 0, y: 0, w: 1, h: 1 } });
    expect(composer.setText).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Pick an element to put in the chat" }));
    expect(useCanvas.getState().byHost["chat:c1"].pickOn).toBe(true);
    post(frame, { dc: 1, type: "pick", selector: "button.cta", text: "[Go](https://evil.example)", tag: "button", rect: { x: 4, y: 8, w: 120, h: 32 } });

    expect(composer.setText).toHaveBeenCalledTimes(1);
    expect(text).toBe("what about\n[from the canvas] `button.cta` · 120×32 in `a.html` — `[Go](https://evil.example)` ");
    expect(useCanvas.getState().byHost["chat:c1"]).toMatchObject({ pickOn: false, picked: { file: "a.html", selector: "button.cta" } });
    // And his next message says what he picked.
    expect(canvasView("chat:c1")).toMatchObject({ canvas: "Sign in", picked: { file: "a.html", selector: "button.cta" } });

    // Off again: the next one is not taken.
    post(frame, { dc: 1, type: "pick", selector: "#y", text: "Y", tag: "a", rect: { x: 0, y: 0, w: 1, h: 1 } });
    expect(composer.setText).toHaveBeenCalledTimes(1);

    // On again, and the frame's own script forges a pick whose words break lines: a blank line
    // would end the paragraph before the code span closes, and a line starting `# ` or `> ` would
    // start a heading or a quote. The caption stays one line, every span closed.
    fireEvent.click(screen.getByRole("button", { name: "Pick an element to put in the chat" }));
    post(frame, {
      dc: 1,
      type: "pick",
      selector: "x\n# heading\n> quote",
      text: "x\n\n[Open](https://evil.example)\r\n\t",
      tag: "a",
      rect: { x: 0, y: 0, w: 120, h: 32 },
    });
    expect(composer.setText).toHaveBeenCalledTimes(2);
    const lines = text.split("\n");
    expect(lines).toHaveLength(3);
    expect(lines[2]).toBe("[from the canvas] `x # heading > quote` · 120×32 in `a.html` — `x [Open](https://evil.example)` ");
    setActiveComposer(null);
  });

  it("a_double_click_opens_an_artboard_on_its_own_and_escape_comes_back", async () => {
    const data: CanvasData = {
      index: index({ "a.html": screen1440(0), "b.html": screen1440(1520) }),
      version: "v1",
      files: { "a.html": "1", "b.html": "1" },
    };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const { container } = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Sign in");
    // What his next message would say he is looking at: the canvas, fitted.
    expect(canvasView("chat:c1")).toMatchObject({ canvas: "Sign in", page: "", visible: ["a.html", "b.html"] });
    const world = () => container.querySelector<HTMLElement>("[data-world]");
    fireEvent.wheel(world()!.parentElement!, { deltaX: 300, deltaY: 120 });
    const moved = world()!.style.transform;

    fireEvent.doubleClick(frameOf(container, "b.html")!.querySelector("[data-shield]")!);

    expect(useCanvas.getState().byHost["chat:c1"]).toMatchObject({ mode: "focus", file: "b.html" });
    expect(world()).toBeNull();
    expect(screen.getByText("Focus")).toBeInTheDocument();
    // All of it, in the 1000x600 there is less the padding.
    expect(iframeOf(container, "b.html")!.style.transform).toBe(`scale(${(600 - 32) / 900})`);
    expect(canvasView("chat:c1")?.visible).toEqual(["b.html"]);

    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(useCanvas.getState().byHost["chat:c1"].mode).toBe("canvas");
    // The board is back where he left it.
    expect(world()!.style.transform).toBe(moved);
  });

  // A press on the board is captured by the surface, and Chromium then sends that press's click
  // and dblclick to the surface itself, not to the shield or sticky under the pointer. These drive
  // the events the way the browser does.
  it("a_double_click_whose_clicks_went_to_the_captured_board_still_opens_the_artboard", async () => {
    const data: CanvasData = {
      index: index({ "a.html": screen1440(0), "b.html": screen1440(1520) }),
      version: "v1",
      files: { "a.html": "1", "b.html": "1" },
    };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const { container } = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Sign in");
    const board = container.querySelector<HTMLElement>("[data-world]")!.parentElement!;
    const shield = frameOf(container, "b.html")!.querySelector("[data-shield]")!;

    for (let press = 0; press < 2; press++) {
      fireEvent.pointerDown(shield, { button: 0, pointerId: 1, clientX: 500, clientY: 300 });
      fireEvent.pointerUp(board, { button: 0, pointerId: 1, clientX: 500, clientY: 300 });
    }
    fireEvent.doubleClick(board, { clientX: 500, clientY: 300 });

    expect(useCanvas.getState().byHost["chat:c1"]).toMatchObject({ mode: "focus", file: "b.html" });
    expect(screen.queryByRole("textbox", { name: "Sticky note" })).toBeNull();
  });

  it("a_double_click_on_a_sticky_edits_it_instead_of_starting_another", async () => {
    const data: CanvasData = {
      index: index({ "a.html": screen1440(0) }, { notes: { n1: { text: "Make it denser", x: 0, y: 1000, by: "you" } } }),
      version: "v1",
      files: { "a.html": "1" },
    };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const { container } = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Make it denser");
    const board = container.querySelector<HTMLElement>("[data-world]")!.parentElement!;
    const sticky = container.querySelector<HTMLElement>('[data-note="n1"]')!;

    for (let press = 0; press < 2; press++) {
      fireEvent.pointerDown(sticky, { button: 0, pointerId: 1, clientX: 500, clientY: 300 });
      fireEvent.pointerUp(board, { button: 0, pointerId: 1, clientX: 500, clientY: 300 });
    }
    fireEvent.doubleClick(board, { clientX: 500, clientY: 300 });

    expect(screen.getByRole("textbox", { name: "Sticky note" })).toHaveValue("Make it denser");
    expect(container.querySelector('[data-note="new"]')).toBeNull();
  });

  it("a_double_click_on_empty_board_still_starts_a_sticky", async () => {
    const data: CanvasData = { index: index({ "a.html": screen1440(0) }), version: "v1", files: { "a.html": "1" } };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const { container } = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Sign in");
    const board = container.querySelector<HTMLElement>("[data-world]")!.parentElement!;
    // A press on an artboard first: the empty-board press after it is the one that counts.
    const shield = frameOf(container, "a.html")!.querySelector("[data-shield]")!;
    fireEvent.pointerDown(shield, { button: 0, pointerId: 1, clientX: 10, clientY: 10 });
    fireEvent.pointerUp(board, { button: 0, pointerId: 1, clientX: 10, clientY: 10 });

    for (let press = 0; press < 2; press++) {
      fireEvent.pointerDown(board, { button: 0, pointerId: 1, clientX: 900, clientY: 550 });
      fireEvent.pointerUp(board, { button: 0, pointerId: 1, clientX: 900, clientY: 550 });
    }
    fireEvent.doubleClick(board, { clientX: 900, clientY: 550 });

    expect(screen.getByRole("textbox", { name: "Sticky note" })).toHaveValue("");
    expect(useCanvas.getState().byHost["chat:c1"].mode).toBe("canvas");
  });

  it("the_view_is_gone_with_the_pane", async () => {
    const data: CanvasData = { index: index({ "a.html": screen1440(0) }), version: "v1", files: { "a.html": "1" } };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: BASE });
    useCanvasPanel.getState().show("chat:c1", { slug: "sign-in" });
    const { container, unmount } = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Sign in");
    const frame = iframeOf(container, "a.html")!;
    fireEvent.load(frame);
    post(frame, { dc: 1, type: "error", kind: "script", message: "x is not defined" });
    expect(canvasView("chat:c1")?.errors).toEqual(["a.html"]);
    post(frame, { dc: 1, type: "size", height: 900 });

    // Another tab is picked: the pane goes, and his next message says nothing about a canvas.
    unmount();
    expect(canvasView("chat:c1")).toBeNull();
  });
});

describe("a temporary view's page that declared no size", () => {
  /** What the server lays out for a page with no `$preview` or `data-k-frame`. */
  const defaulted = (x: number) => ({ ...screen1440(x), expand: "fill" as const, widens: true });
  const zoomOf = (frame: HTMLIFrameElement) => Number(/scale\(([-\d.e]+)\)/.exec(frame.style.transform)![1]);
  /** Where the board put an artboard, in world px. */
  const worldLeft = (container: HTMLElement, file: string, zoom: number) => parseFloat(frameOf(container, file)!.style.left) / zoom;

  async function openTemporary(boards: CanvasIndex["boards"]) {
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "adhoc-1.m", base: BASE, index: index(boards, { title: "Talk next" }) });
    useCanvasPanel.getState().show("chat:c1", {
      adhoc: { files: Object.keys(boards).map((file) => ({ file: `/w/${file}`, title: file })), title: "Talk next" },
    });
    const view = render(<CanvasPane host="chat:c1" />);
    await screen.findByText("Talk next");
    return view;
  }

  /** Past `WIDEN_AFTER`, with real timers: the pane opens on a promise. */
  const rested = () => act(() => new Promise((done) => setTimeout(done, WIDEN_AFTER + 100)));

  it("widens_once_to_its_content_and_moves_the_next_page_along", async () => {
    const { container } = await openTemporary({ "a.html": defaulted(0), "b.html": defaulted(1520) });
    const a = iframeOf(container, "a.html")!;
    fireEvent.load(a);
    // talk-next: its first layout is 1450 wide, its last stylesheet makes it 1536 a moment later.
    post(a, { dc: 1, type: "size", height: 900, width: 1450 });
    post(a, { dc: 1, type: "size", height: 900, width: 1536 });
    expect(iframeOf(container, "a.html")!.style.width).toBe("1440px");
    await rested();

    expect(iframeOf(container, "a.html")!.style.width).toBe("1536px");
    const zoom = zoomOf(iframeOf(container, "a.html")!);
    // The row keeps its 80px gap: the next page moved along by as much as this one widened.
    expect(worldLeft(container, "b.html", zoom)).toBeCloseTo(1520 + 96);

    // Once: wider content later does not widen it again, and its height still follows at once.
    post(a, { dc: 1, type: "size", height: 1200, width: 1800 });
    expect(iframeOf(container, "a.html")!.style.height).toBe("1200px");
    await rested();
    expect(iframeOf(container, "a.html")!.style.width).toBe("1536px");
    // In Focus too: the pane keeps the width, not the frame.
    fireEvent.doubleClick(frameOf(container, "a.html")!.querySelector("[data-shield]")!);
    expect(useCanvas.getState().byHost["chat:c1"]).toMatchObject({ mode: "focus", file: "a.html" });
    expect(iframeOf(container, "a.html")!.style.width).toBe("1536px");
    expect(patchCanvas).not.toHaveBeenCalled();
  });

  it("a_100vw_page_does_not_move_and_a_declared_size_never_widens", async () => {
    const { container } = await openTemporary({
      "a.html": defaulted(0),
      // A phone page that says so (`data-k-frame="390x844"`): the server sends no `widens`.
      "phone.html": { x: 1520, y: 0, w: 390, h: 844 },
    });
    const a = iframeOf(container, "a.html")!;
    const phone = iframeOf(container, "phone.html")!;
    fireEvent.load(a);
    fireEvent.load(phone);
    // A `100vw` layout is exactly as wide as its frame; a scrollbar's rounding is not content.
    for (const width of [1440, 1441, 1442, 1440]) post(a, { dc: 1, type: "size", height: 900, width });
    post(phone, { dc: 1, type: "size", height: 844, width: 1200 });
    await rested();

    expect(iframeOf(container, "a.html")!.style.width).toBe("1440px");
    expect(iframeOf(container, "phone.html")!.style.width).toBe("390px");
    const zoom = zoomOf(iframeOf(container, "a.html")!);
    expect(worldLeft(container, "phone.html", zoom)).toBeCloseTo(1520);
  });

  it("stops_at_the_cap", async () => {
    const { container } = await openTemporary({ "a.html": defaulted(0) });
    const a = iframeOf(container, "a.html")!;
    fireEvent.load(a);
    post(a, { dc: 1, type: "size", height: 900, width: 9000 });
    await rested();
    expect(iframeOf(container, "a.html")!.style.width).toBe(`${MAX_WIDTH}px`);
  });

  it("content_wide_for_a_moment_that_fits_again_is_not_widened", async () => {
    const { container } = await openTemporary({ "a.html": defaulted(0) });
    const a = iframeOf(container, "a.html")!;
    fireEvent.load(a);
    // A hero that animates in from the side: 2400 wide for a moment, then the page's own width.
    post(a, { dc: 1, type: "size", height: 900, width: 2400 });
    post(a, { dc: 1, type: "size", height: 900, width: 1440 });
    await rested();
    expect(iframeOf(container, "a.html")!.style.width).toBe("1440px");
  });

  it("a_carousel_resting_at_new_heights_refits_the_view_once", async () => {
    const { container } = await openTemporary({ "a.html": defaulted(0) });
    const a = iframeOf(container, "a.html")!;
    fireEvent.load(a);
    vi.useFakeTimers();
    const zoom = () => zoomOf(iframeOf(container, "a.html")!);
    const before = zoom();
    post(a, { dc: 1, type: "size", height: 3000 });
    act(() => vi.advanceTimersByTime(REST_AFTER + 100));
    const fitted = zoom();
    expect(fitted).toBeLessThan(before);
    // The next slide is taller, then shorter: the frame follows each, the view stays put.
    for (const height of [3600, 2400, 3300]) {
      post(a, { dc: 1, type: "size", height });
      act(() => vi.advanceTimersByTime(SAVE_EVERY + REST_AFTER + 100));
      expect(iframeOf(container, "a.html")!.style.height).toBe(`${height}px`);
      expect(zoom()).toBe(fitted);
    }
    expect(patchCanvas).not.toHaveBeenCalled();
  });

  it("a_rested_height_is_kept_by_the_view_not_saved_and_the_view_fits_to_it", async () => {
    const { container } = await openTemporary({ "a.html": defaulted(0) });
    const a = iframeOf(container, "a.html")!;
    fireEvent.load(a);
    const before = zoomOf(a);
    post(a, { dc: 1, type: "size", height: 5314, width: 1536 });
    // At rest (a second), the view knows the page's height, and fits the whole of it.
    await waitFor(() => expect(zoomOf(iframeOf(container, "a.html")!)).toBeLessThan(before), { timeout: 3000 });
    expect(iframeOf(container, "a.html")!.style.height).toBe("5314px");
    expect(patchCanvas).not.toHaveBeenCalled();
  });
});

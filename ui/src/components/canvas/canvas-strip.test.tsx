/**
 * The canvas in a reply: one quiet row under a turn that touched a canvas.
 *
 * It reads the turn's own tool calls: `canvas` open and add (the canvas, and the artboards the turn
 * added), and the old ways of showing pages, which open as a temporary canvas of their files —
 * `show_canvas` (what `canvas` open with files reads back as), `show_board` in an older transcript,
 * and, from before tasks were removed, `add_deliverable`. A reply that says "have a look" about
 * designs made yesterday must show them, and an old conversation must still show the designs it
 * made.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { ToolResultBody } from "@/components/assistant-ui/tool-result";
import { CanvasStrip } from "@/components/canvas/canvas-strip";
import { useLayout } from "@/components/shell/layout/store";
import { fetchCanvas, ticketFor, type CanvasData, type CanvasIndex } from "@/lib/canvas/api";
import { useBoardOverlay } from "@/lib/design/board-overlay";
import { useCanvasPanel } from "@/lib/design/canvas-panel";
import { FileHost } from "@/lib/file-panel";
import { act, render, screen, waitFor } from "@/test/render";

let parts: unknown[] = [];

vi.mock("@assistant-ui/react", async (original) => ({
  ...(await original<typeof import("@assistant-ui/react")>()),
  useAuiState: (select: (state: unknown) => unknown) => select({ message: { parts } }),
}));

vi.mock("@/lib/canvas/api", async (original) => ({
  ...(await original<typeof import("@/lib/canvas/api")>()),
  fetchCanvas: vi.fn(),
  ticketFor: vi.fn(),
}));

/** As the server sends every tool result: `{ok, result}` around what the tool returned. */
const call = (toolName: string, args: unknown, result: unknown) => ({
  type: "tool-call",
  toolName,
  args,
  result: { ok: true, result },
});

const FOLDER = "/w/canvases/sign-in-flow";

/** A `canvas` result: the canvas, and its whole layout as it stands after the call. */
const canvasResult = (files: string[], more: Record<string, unknown> = {}) => ({
  canvas: { slug: "sign-in-flow", title: "Sign-in flow", folder: FOLDER },
  ...more,
  layout: { title: "Sign-in flow", pages: [], artboards: files.map((file) => ({ file, missing: false })), notes: [] },
});

const opened = () => call("canvas", { action: "open", title: "sign-in flow" }, canvasResult(["Old.html"], { shown: true }));
const added = (...given: string[]) =>
  call(
    "canvas",
    { action: "add", artboards: given.map((file) => ({ file })) },
    canvasResult(["Old.html", ...given.map((one) => one.replace(`${FOLDER}/`, ""))]),
  );

function index(files: string[]): CanvasIndex {
  return {
    title: "Sign-in flow",
    pages: [{ id: "p1", name: "Page 1" }],
    boards: Object.fromEntries(
      files.map((file, at) => [file, { x: at * 1520, y: 0, w: 1440, h: 900, title: file.replace(/\.(dc\.)?html$/, "") }]),
    ),
    order: files,
    notes: {},
  };
}

function saved(files: string[]): CanvasData {
  return { index: index(files), version: "v1", files: Object.fromEntries(files.map((file) => [file, "1:1"])) };
}

/** Today's `show_canvas` (and `canvas` open with files): files in, the view it made out. */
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

const BASE = "/api/canvas/frame/t1/";

function inChat(ui: ReactNode) {
  return render(<FileHost.Provider value={{ host: "chat:c1", open: vi.fn() }}>{ui}</FileHost.Provider>);
}

let attach: ReturnType<typeof vi.fn>;

beforeEach(() => {
  parts = [];
  localStorage.clear();
  useCanvasPanel.setState({ hosts: {} });
  useBoardOverlay.getState().hide();
  attach = vi.fn();
  useLayout.setState({ attach } as never);
  vi.mocked(fetchCanvas).mockReset();
  vi.mocked(ticketFor).mockReset();
  vi.mocked(fetchCanvas).mockResolvedValue(saved(["Old.html", "Home.dc.html", "Sign in.dc.html"]));
  vi.mocked(ticketFor).mockImplementation(async (target) =>
    typeof target === "string"
      ? { ticket: "t1", base: BASE }
      : { ticket: "adhoc-1", base: "/api/canvas/frame/adhoc-1/", index: index(["a.html", "b.html"]) },
  );
});

const frames = () => Array.from(document.querySelectorAll("iframe"));

describe("the canvas in a reply", () => {
  it("is not there when the turn touched no canvas", () => {
    parts = [{ type: "text", text: "morning" }];
    const { container } = render(<CanvasStrip />);
    expect(container.firstChild).toBeNull();
  });

  it("reads a call's result inside its {ok, result} envelope, and nothing from a failed one", async () => {
    // The strip once read the outside of the envelope, found every field undefined, and drew
    // nothing for a week with no error anywhere.
    parts = [opened()];
    render(<CanvasStrip />);
    expect(screen.getByRole("button", { name: "Sign-in flow" })).toBeInTheDocument();

    parts = [{ ...opened(), result: { ok: false, error: "There is no canvas 'x'." } }];
    const { container } = render(<CanvasStrip />);
    expect(container.firstChild).toBeNull();
  });

  it("strip_shows_artboards_a_turn_added", async () => {
    parts = [opened(), added("Home.dc.html", `${FOLDER}/Sign in.dc.html`)];
    inChat(<CanvasStrip />);

    // The title from the result, not the words he opened it with.
    expect(screen.getByRole("button", { name: "Sign-in flow" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Home" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    // Live: each is the canvas's own sealed frame, loading the artboard under the canvas's ticket.
    await waitFor(() => expect(frames()).toHaveLength(2));
    expect(frames().map((one) => one.getAttribute("src"))).toEqual([`${BASE}Home.dc.html?v=1%3A1`, `${BASE}Sign%20in.dc.html?v=1%3A1`]);
    expect(frames().every((one) => one.getAttribute("sandbox") === "allow-scripts")).toBe(true);
    // Only what this turn added: the artboard that was already there is not a thumbnail.
    expect(screen.queryByRole("button", { name: "Old" })).toBeNull();
    expect(ticketFor).toHaveBeenCalledWith("sign-in-flow");
  });

  it("reads an add that named one artboard as an object, not a list", async () => {
    // The server takes a lone object for the list (`canvas._objects`).
    parts = [
      opened(),
      call("canvas", { action: "add", artboards: { file: "Home.dc.html" } }, canvasResult(["Old.html", "Home.dc.html"])),
    ];
    inChat(<CanvasStrip />);
    expect(await screen.findByRole("button", { name: "Home" })).toBeInTheDocument();
  });

  it("shows an artboard the turn changed on a canvas it opened", async () => {
    parts = [opened(), call("write_file", { path: `${FOLDER}/Old.html`, content: "<p>new</p>" }, { path: `${FOLDER}/Old.html` })];
    inChat(<CanvasStrip />);

    await waitFor(() => expect(frames()).toHaveLength(1));
    expect(frames()[0].getAttribute("src")).toContain("Old.html");
  });

  it("counts a change made before the canvas call, by any spelling of its folder, and a tweak", async () => {
    const all = ["Old.html", "Home.dc.html", "Sign in.dc.html"];
    parts = [
      // macOS's /private in front of the folder, and a path relative to the workspace.
      call("edit_files", { edits: [{ path: `/private${FOLDER}/Home.dc.html`, old: "a", new: "b" }] }, { edited: 1 }),
      call("write_file", { path: "canvases/sign-in-flow/data.json", content: "{}" }, { path: "data.json" }),
      call("canvas", { action: "read", canvas: "sign-in-flow" }, canvasResult(all)),
      call("canvas", { action: "tweak", artboards: [{ file: "Sign in.dc.html", props: {} }] }, canvasResult(all)),
      // A failed write changed nothing.
      { type: "tool-call", toolName: "write_file", args: { path: `${FOLDER}/Old.html` }, result: { ok: false, error: "no" } },
    ];
    inChat(<CanvasStrip />);

    expect(screen.getByRole("button", { name: "Sign-in flow" })).toBeInTheDocument();
    await waitFor(() => expect(frames()).toHaveLength(2));
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Home" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Old" })).toBeNull();
  });

  it("is not there for a turn that changed a canvas's files with no canvas call, or only read it", () => {
    parts = [call("write_file", { path: `${FOLDER}/Old.html`, content: "x" }, { path: `${FOLDER}/Old.html` })];
    const { container, rerender } = render(<CanvasStrip />);
    expect(container.firstChild).toBeNull();

    parts = [call("canvas", { action: "read", canvas: "sign-in-flow" }, canvasResult(["Old.html"]))];
    rerender(<CanvasStrip />);
    expect(container.firstChild).toBeNull();
  });

  it("click_attaches_canvas_surface_and_focuses_file", async () => {
    parts = [opened(), added("Home.dc.html", "Sign in.dc.html")];
    inChat(<CanvasStrip />);

    (await screen.findByRole("button", { name: "Sign in" })).click();

    expect(useCanvasPanel.getState().hosts["chat:c1"]).toMatchObject({
      canvas: { slug: "sign-in-flow" },
      focus: { file: "Sign in.dc.html" },
    });
    expect(attach).toHaveBeenCalledWith("chat:c1", { surface: "canvas", conversationId: "c1" });
  });

  it("opens the canvas itself from its title, with no focus", () => {
    parts = [opened()];
    inChat(<CanvasStrip />);
    screen.getByRole("button", { name: "Sign-in flow" }).click();
    const host = useCanvasPanel.getState().hosts["chat:c1"];
    expect(host?.canvas).toEqual({ slug: "sign-in-flow" });
    expect(host?.focus).toBeUndefined();
  });

  it("runs at most four live thumbnails, then says how many more", async () => {
    const six = ["a", "b", "c", "d", "e", "f"].map((one) => `${one}.html`);
    vi.mocked(fetchCanvas).mockResolvedValue(saved(["Old.html", ...six]));
    parts = [opened(), added(...six)];
    inChat(<CanvasStrip />);

    await waitFor(() => expect(frames()).toHaveLength(4));
    const more = screen.getByRole("button", { name: "2 more on the canvas" });
    expect(more).toHaveTextContent("+2");
    more.click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toEqual({ slug: "sign-in-flow" });
  });

  it("runs no frame while the strip is far from the visible part of the chat", async () => {
    // A long thread has a strip under every design turn: only those within about a screen of
    // the visible part run their frames; the rest hold the same boxes, drawn still.
    let seen: (...near: boolean[]) => void = () => {};
    let options: IntersectionObserverInit | undefined;
    class Observer {
      constructor(callback: IntersectionObserverCallback, given?: IntersectionObserverInit) {
        options = given;
        seen = (...near) => callback(near.map((one) => ({ isIntersecting: one }) as IntersectionObserverEntry), this as never);
      }
      observe() {
        seen(false);
      }
      unobserve() {}
      disconnect() {}
      takeRecords() {
        return [];
      }
    }
    vi.stubGlobal("IntersectionObserver", Observer);
    try {
      parts = [opened(), added(`${FOLDER}/Home.dc.html`, `${FOLDER}/Sign in.dc.html`)];
      inChat(<CanvasStrip />);

      expect(await screen.findByRole("button", { name: "Home" })).toBeInTheDocument();
      await waitFor(() => expect(ticketFor).toHaveBeenCalled());
      expect(frames()).toHaveLength(0);
      expect(document.querySelectorAll("[data-placeholder]")).toHaveLength(2);
      expect(options?.rootMargin).toBe("100% 0px");

      act(() => seen(true));
      await waitFor(() => expect(frames()).toHaveLength(2));
      act(() => seen(false));
      expect(frames()).toHaveLength(0);
      // Entries come oldest first: a batch is decided by its last.
      act(() => seen(false, true));
      await waitFor(() => expect(frames()).toHaveLength(2));
      act(() => seen(true, false));
      expect(frames()).toHaveLength(0);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("draws a long page as its top, the row's width, and a phone as a narrow screen", async () => {
    const data = saved(["Old.html", "Long.html", "Page.html", "Phone.html"]);
    data.index.boards["Long.html"] = { ...data.index.boards["Long.html"], h: 6000 };
    data.index.boards["Page.html"] = { ...data.index.boards["Page.html"], expand: "fill" };
    data.index.boards["Phone.html"] = { ...data.index.boards["Phone.html"], w: 390, h: 844 };
    vi.mocked(fetchCanvas).mockResolvedValue(data);
    parts = [opened(), added(`${FOLDER}/Long.html`, `${FOLDER}/Page.html`, `${FOLDER}/Phone.html`)];
    inChat(<CanvasStrip />);

    const box = async (name: string) => {
      const { width, height } = (await screen.findByRole("button", { name })).style;
      return { width, height };
    };
    // 1440×6000 fit into 96px tall was a 23px sliver; it is the row's width, cropped to its top.
    expect(await box("Long")).toEqual({ width: "176px", height: "96px" });
    expect(await box("Page")).toEqual({ width: "176px", height: "96px" });
    expect(await box("Phone")).toEqual({ width: "44px", height: "96px" });
  });

  it("counts the pages a canvas call adopted from its folder", async () => {
    vi.mocked(fetchCanvas).mockResolvedValue(saved(["Old.html", "New.html"]));
    parts = [call("canvas", { action: "read", canvas: "sign-in-flow" }, canvasResult(["Old.html", "New.html"], { adopted: ["New.html"] }))];
    inChat(<CanvasStrip />);

    await waitFor(() => expect(frames()).toHaveLength(1));
    expect(screen.getByRole("button", { name: "New" })).toBeInTheDocument();
  });

  it("gives the frames of artboards taken off since to the next canvas", async () => {
    const other = {
      canvas: { slug: "other", title: "Other", folder: "/w/canvases/other" },
      layout: { title: "Other", pages: [], artboards: [{ file: "x.html", missing: false }], notes: [] },
    };
    vi.mocked(fetchCanvas).mockImplementation(async (slug) => (slug === "other" ? saved(["x.html"]) : saved(["Old.html", "a.html"])));
    parts = [
      added("a.html", "b.html", "c.html", "d.html"),
      call("canvas", { action: "add", artboards: [{ file: "x.html" }] }, other),
    ];
    inChat(<CanvasStrip />);

    // b, c and d were taken off the canvas since: only a and x are left to run.
    await waitFor(() => expect(frames()).toHaveLength(2));
    expect(screen.getByRole("button", { name: "x" })).toBeInTheDocument();
  });

  it("still names a canvas that can no longer be read", async () => {
    vi.mocked(fetchCanvas).mockRejectedValue(new Error("There is no canvas 'sign-in-flow'."));
    parts = [opened(), added("Home.dc.html")];
    inChat(<CanvasStrip />);
    expect(screen.getByRole("button", { name: "Sign-in flow" })).toBeInTheDocument();
    await waitFor(() => expect(fetchCanvas).toHaveBeenCalled());
    expect(frames()).toHaveLength(0);
  });

  it("legacy_show_board_opens_adhoc_canvas", async () => {
    parts = [shown("show_board")];
    inChat(<CanvasStrip />);

    // The frames load under a temporary view's ticket for those files, anchored to their project.
    await waitFor(() => expect(frames()).toHaveLength(2));
    expect(ticketFor).toHaveBeenCalledWith({
      files: [".kith/screens/a.html", ".kith/screens/b.html"],
      project: 3,
      title: undefined,
    });

    screen.getByRole("button", { name: "2 designs" }).click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toEqual({
      adhoc: {
        files: [
          { file: ".kith/screens/a.html", title: "A — comfortable" },
          { file: ".kith/screens/b.html", title: "B — compact" },
        ],
        project: 3,
        board: "task-7",
      },
    });
    expect(attach).toHaveBeenCalledWith("chat:c1", { surface: "canvas", conversationId: "c1" });

    // A thumbnail focuses its page, by the name the temporary view gives it.
    screen.getByRole("button", { name: "b" }).click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.focus).toEqual({ file: "b.html" });
  });

  it("draws a page deleted since the turn as missing, and the rest live", async () => {
    const gone = index(["a.html", "b.html"]);
    gone.boards["b.html"] = { ...gone.boards["b.html"], missing: true };
    vi.mocked(ticketFor).mockResolvedValue({ ticket: "adhoc-1", base: "/api/canvas/frame/adhoc-1/", index: gone });
    parts = [shown("show_board")];
    inChat(<CanvasStrip />);

    await waitFor(() => expect(frames()).toHaveLength(1));
    expect(frames()[0].getAttribute("src")).toContain("a.html");
    expect(screen.getByRole("button", { name: "b" })).toHaveTextContent("drawing…");
  });

  it("appears for designs shown through `design`, the tool `show_canvas` became", () => {
    const today = showing() as { args: Record<string, unknown> };
    parts = [{ ...today, toolName: "design", args: { action: "show", ...today.args } }];
    inChat(<CanvasStrip />);
    screen.getByRole("button", { name: "Two takes" }).click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toMatchObject({
      adhoc: { board: "chat-c1", project: 3, title: "Two takes" },
    });
  });

  it("appears for a temporary view `canvas` open made of files", () => {
    parts = [
      call(
        "canvas",
        { action: "open", title: "Looks", files: ["/w/a.html"] },
        {
          canvas: { slug: "adhoc-0123456789abcdef", title: "Looks", folder: "/w" },
          temporary: true,
          shown: false,
          board: "adhoc-0123456789abcdef",
          designs: [{ file: "/w/a.html", title: "A" }],
          project_id: null,
        },
      ),
    ];
    inChat(<CanvasStrip />);
    screen.getByRole("button", { name: "Looks" }).click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toMatchObject({
      adhoc: { files: [{ file: "/w/a.html", title: "A" }], title: "Looks" },
    });
  });

  it("still reads an older show, which was about a task, and the old tool name", () => {
    parts = [shown()];
    const first = inChat(<CanvasStrip />);
    expect(screen.getByRole("button", { name: "2 designs" })).toBeInTheDocument();
    first.unmount();

    parts = [shown("show_board")];
    inChat(<CanvasStrip />);
    expect(screen.getByRole("button", { name: "2 designs" })).toBeInTheDocument();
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
    inChat(<CanvasStrip />);
    expect(screen.getByRole("button", { name: "2 designs" })).toBeInTheDocument();
  });

  it("ignores a show that found nothing", () => {
    parts = [call("show_canvas", { id: 7 }, { shown: false, why: "no design files" })];
    const { container } = render(<CanvasStrip />);
    expect(container.firstChild).toBeNull();
  });

  it("opens an old attached design on its task's board, named by its title", () => {
    parts = [
      call("add_deliverable", { id: 4 }, {
        kind: "file",
        title: "Sign in",
        content: "screens/sign-in.html",
        task_id: 4,
        project_id: 2,
      }),
    ];
    inChat(<CanvasStrip />);
    screen.getByRole("button", { name: "Sign in" }).click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toEqual({
      adhoc: { files: [{ file: "screens/sign-in.html", title: "Sign in" }], project: 2, board: "task-4" },
    });
  });

  it("is what a canvas call's tool row opens too, focused on what it added", () => {
    inChat(
      <ToolResultBody
        name="canvas"
        args={{ action: "add", artboards: [{ file: "Home.dc.html" }] }}
        result={{ ok: true, result: canvasResult(["Old.html", "Home.dc.html"]) }}
      />,
    );
    screen.getByRole("button", { name: "Sign-in flow" }).click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]).toMatchObject({
      canvas: { slug: "sign-in-flow" },
      focus: { file: "Home.dc.html" },
    });
    expect(attach).toHaveBeenCalledWith("chat:c1", { surface: "canvas", conversationId: "c1" });
  });

  it("is what an old attached design's row opens: its temporary canvas, with no frame of its own", () => {
    const result = { kind: "file", title: "Sign in", content: "screens/sign-in.html", task_id: 4, project_id: 2 };
    inChat(<ToolResultBody name="add_deliverable" args={{ id: 4 }} result={{ ok: true, result }} />);
    expect(frames()).toHaveLength(0);
    screen.getByRole("button", { name: "Sign in" }).click();
    expect(useCanvasPanel.getState().hosts["chat:c1"]?.canvas).toEqual({
      adhoc: { files: [{ file: "screens/sign-in.html", title: "Sign in" }], project: 2, board: "task-4" },
    });
  });

  it("opens over the window outside any chat, as every canvas does", () => {
    parts = [showing()];
    render(<CanvasStrip />);
    screen.getByRole("button", { name: "Two takes" }).click();
    expect(useBoardOverlay.getState().open).toMatchObject({ board: "chat-c1", projectId: 3, title: "Two takes" });
  });
});

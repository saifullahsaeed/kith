/**
 * Finding a screen among two hundred, seeing what leads where, and putting screens where they
 * belong: the list beside the board, the lines from the selected screen, and the menus.
 *
 * The surface measures 1000×600, as in the board's own tests. What a menu saves is read off the
 * one call that writes: `patchCanvas`.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CanvasPane } from "@/components/canvas/canvas-pane";
import { fetchCanvas, fetchLinks, fetchSaid, patchCanvas, ticketFor, type CanvasData, type CanvasIndex, type CanvasLinks } from "@/lib/canvas/api";
import { useCanvas } from "@/lib/canvas/store";
import { useCanvasPanel } from "@/lib/design/canvas-panel";
import { fireEvent, render, screen, waitFor, within } from "@/test/render";

vi.mock("@/lib/canvas/api", async (original) => ({
  ...(await original<typeof import("@/lib/canvas/api")>()),
  fetchCanvases: vi.fn(async () => []),
  fetchCanvas: vi.fn(),
  fetchLinks: vi.fn(),
  fetchSaid: vi.fn(async () => ({})),
  ticketFor: vi.fn(),
  patchCanvas: vi.fn(),
  reportFrame: vi.fn(async () => {}),
}));

const HOST = "chat:c1";
const at = (x: number, title: string, page = "p1", y = 223) => ({ x, y, w: 390, h: 844, title, page, is_interactive: true });
const INDEX: CanvasIndex = {
  title: "Mobile",
  pages: [
    { id: "p1", name: "Round 1" },
    { id: "p2", name: "Round 2" },
  ],
  boards: {
    "inbox.dc.html": at(0, "Inbox"),
    "detail.dc.html": at(470, "Invoice"),
    "done.dc.html": at(940, "Approved"),
    "home.dc.html": at(0, "Home", "p2"),
  },
  order: ["inbox.dc.html", "detail.dc.html", "done.dc.html", "home.dc.html"],
  notes: {
    n1: { x: 0, y: 0, text: "A · Approvals", kind: "title1", page: "p1" },
    n2: { x: 0, y: 0, text: "Start", kind: "title1", page: "p2" },
  },
};
const LINKS: CanvasLinks = {
  links: {
    "inbox.dc.html": [
      { to: "detail.dc.html", label: "INV-204" },
      { to: "home.dc.html", label: "Home" },
    ],
    "detail.dc.html": [
      { to: "done.dc.html", label: "Approve", at: "?by=me" },
      { to: "gone.dc.html", label: "History" },
    ],
  },
  flow: { broken: [{ file: "detail.dc.html", to: "gone.dc.html" }], no_way_out: ["done.dc.html"] },
};

const data = (index: CanvasIndex = INDEX): CanvasData => ({
  index,
  version: "v1",
  files: Object.fromEntries(Object.keys(index.boards).map((file) => [file, "1"])),
});

beforeEach(() => {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
    x: 0, y: 0, left: 0, top: 0, width: 1000, height: 600, right: 1000, bottom: 600, toJSON: () => ({}),
  } as DOMRect);
  useCanvas.setState({ byHost: {}, cameras: {}, list: false, fit: "fit", hints: false });
  useCanvasPanel.setState({ hosts: {} });
  vi.mocked(fetchCanvas).mockResolvedValue(data());
  vi.mocked(fetchLinks).mockResolvedValue(LINKS);
  vi.mocked(ticketFor).mockResolvedValue({ ticket: "T", base: "/api/canvas/frame/T/" } as never);
  vi.mocked(patchCanvas).mockReset().mockResolvedValue({ index: INDEX, version: "v2" });
});

async function open() {
  useCanvasPanel.getState().show(HOST, { slug: "mobile" });
  const shown = render(<CanvasPane host={HOST} />);
  await waitFor(() => expect(shown.container.querySelector("[data-file]")).not.toBeNull());
  return shown;
}
const view = () => useCanvas.getState().byHost[HOST];
const frame = (container: HTMLElement, file: string) => container.querySelector<HTMLElement>(`[data-file="${CSS.escape(file)}"]`);
const list = () => screen.getByRole("complementary", { name: "Screens" });
const openList = () => fireEvent.click(screen.getByRole("button", { name: "Screens" }));
const ops = () => vi.mocked(patchCanvas).mock.calls.at(-1)?.[2];

/** Opens the list of pages from the name of the one in front. */
async function pages(front = "Round 1") {
  fireEvent.keyDown(await screen.findByRole("button", { name: `Page: ${front}` }), { key: "Enter" });
  await screen.findAllByRole("menuitemradio");
}
async function choose(...path: string[]) {
  for (const [i, name] of path.entries()) {
    const item = await screen.findByRole("menuitem", { name });
    if (i < path.length - 1) {
      fireEvent.pointerMove(item);
      fireEvent.click(item);
      fireEvent.keyDown(item, { key: "ArrowRight" });
    } else fireEvent.click(item);
  }
}
async function answer(text: string) {
  const box = await within(await screen.findByRole("dialog")).findByRole("textbox");
  fireEvent.change(box, { target: { value: text } });
  fireEvent.submit(box.closest("form")!);
}

describe("the list of screens", () => {
  it("has the pages, rows and screens in the order they read, the page in front open", async () => {
    await open();
    openList();
    expect(within(list()).getByText("A · Approvals")).toBeInTheDocument();
    expect(within(list()).getAllByRole("option").map((one) => one.textContent)).toEqual(["Inbox", "Invoice", "Approved"]);
  });

  it("goes to a screen on another page, and shows it", async () => {
    const { container } = await open();
    openList();
    fireEvent.change(within(list()).getByRole("searchbox"), { target: { value: "home" } });
    expect(within(list()).getAllByRole("option").map((one) => one.textContent)).toEqual(["Home"]);
    fireEvent.keyDown(within(list()).getByRole("searchbox"), { key: "Enter" });
    await waitFor(() => expect(frame(container, "home.dc.html")).not.toBeNull());
    expect(view()).toMatchObject({ page: "p2", selected: ["home.dc.html"] });
    // It fills the view rather than sitting somewhere in the row: 600px less the padding, over 844.
    expect(parseFloat(frame(container, "home.dc.html")!.style.height)).toBeCloseTo(600 - 96);
  });

  it("moves Play to the screen when he is playing", async () => {
    const { container } = await open();
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(view()).toMatchObject({ mode: "play", file: "inbox.dc.html" });
    openList();
    fireEvent.click(within(list()).getByRole("option", { name: "Approved" }));
    expect(view()).toMatchObject({ mode: "play", file: "done.dc.html" });
    expect(frame(container, "done.dc.html")).not.toBeNull();
  });

  it("finds a screen by what it says, and shows the line that says it", async () => {
    vi.mocked(fetchSaid).mockResolvedValue({ "detail.dc.html": "Reject the request" });
    await open();
    openList();
    fireEvent.change(within(list()).getByRole("searchbox"), { target: { value: "reject" } });
    const found = await within(list()).findByRole("option", { name: /Invoice.*Reject the request/ });
    expect(within(list()).getAllByRole("option")).toEqual([found]);
    expect(vi.mocked(fetchSaid)).toHaveBeenLastCalledWith("mobile", "reject");
    // Typed over, and not answered yet: the last answer is not this one's.
    vi.mocked(fetchSaid).mockReturnValue(new Promise(() => {}));
    fireEvent.change(within(list()).getByRole("searchbox"), { target: { value: "reject t" } });
    expect(within(list()).getAllByRole("option")).toHaveLength(1);
    fireEvent.change(within(list()).getByRole("searchbox"), { target: { value: "overtime" } });
    expect(within(list()).queryAllByRole("option")).toHaveLength(0);
  });

  it("gets out of the way once he has picked, where it covers the canvas", async () => {
    await open();
    openList();
    fireEvent.click(within(list()).getByRole("option", { name: "Invoice" }));
    expect(list()).toBeInTheDocument(); // beside the canvas it stays
    list().style.position = "absolute"; // as its container query has it in a narrow column
    fireEvent.click(within(list()).getByRole("option", { name: "Approved" }));
    expect(view()!.selected).toEqual(["done.dc.html"]);
    expect(screen.queryByRole("complementary", { name: "Screens" })).toBeNull();
  });

  it("says where the selected screen goes and what leads to it", async () => {
    await open();
    openList();
    fireEvent.click(within(list()).getByRole("option", { name: "Invoice" }));
    const out = await within(list()).findByRole("group", { name: "Goes to" });
    expect(within(out).getByRole("button", { name: /^Approved.*Approve$/ })).toBeInTheDocument();
    expect(within(out).getByText(/gone\.dc\.html/)).toBeInTheDocument();
    const back = within(list()).getByRole("group", { name: "Reached from" });
    fireEvent.click(within(back).getByRole("button", { name: /Inbox/ }));
    expect(view()!.selected).toEqual(["inbox.dc.html"]);
  });

  it("with nothing selected, says only what is wrong with the links", async () => {
    await open();
    openList();
    const wrong = await within(list()).findByRole("group", { name: "Links to fix" });
    expect(wrong).toHaveTextContent("gone.dc.html");
    expect(wrong).toHaveTextContent("Approved");
  });
});

describe("the links on the board", () => {
  it("are drawn for the one selected screen, to and from what is on this page", async () => {
    const { container } = await open();
    expect(container.querySelectorAll("[data-link]")).toHaveLength(0);
    useCanvas.getState().select(HOST, ["detail.dc.html"]);
    await waitFor(() => expect(container.querySelectorAll("[data-link=out]")).toHaveLength(1));
    expect(container.querySelectorAll("[data-link=in]")).toHaveLength(1);
    useCanvas.getState().select(HOST, ["detail.dc.html", "inbox.dc.html"]);
    await waitFor(() => expect(container.querySelectorAll("[data-link]")).toHaveLength(0));
  });
});

describe("a whole round at once", () => {
  const names = Array.from({ length: 12 }, (_, i) => `s${i}.dc.html`);
  const TALL: CanvasIndex = {
    title: "Tall",
    pages: [{ id: "p1", name: "Round 1" }],
    boards: Object.fromEntries(names.map((file, i) => [file, at(0, `Screen ${i}`, "p1", i * 1344 + 223)])),
    order: names,
    notes: { t0: { x: 0, y: 0, text: "A · Sign in", kind: "title1", page: "p1" } },
  };

  it("names the rows, not screens too small for a name", async () => {
    vi.mocked(fetchCanvas).mockResolvedValue(data(TALL));
    vi.mocked(fetchLinks).mockResolvedValue({ links: { "s0.dc.html": [{ to: "s3.dc.html", label: "Next" }] }, flow: {} });
    const { container } = await open();
    await waitFor(() => expect(screen.queryByText("Screen 3")).toBeNull());
    // The name is still there to find, over the screen.
    expect(container.querySelector('[data-file="s3.dc.html"] [data-shield]')).toHaveAttribute("title", "Screen 3");
    // 72px type at this zoom is under 4px: the row's name is held at a size he can read.
    const scale = Number(/scale\(([\d.]+)\)/.exec(container.querySelector<HTMLElement>('[data-note="t0"]')!.style.transform)![1]);
    expect(72 * scale).toBeGreaterThanOrEqual(11);

    // And where a screen leads is ringed, with no line across those names.
    useCanvas.getState().select(HOST, ["s0.dc.html"]);
    await waitFor(() => expect(container.querySelectorAll("[data-ring=out]")).toHaveLength(1));
    expect(container.querySelectorAll("[data-link]")).toHaveLength(0);
  });
});

describe("putting screens where they belong", () => {
  it("shift and drag over empty board selects what it covers", async () => {
    const { container } = await open();
    const surface = container.querySelector<HTMLElement>("[data-surface]")!;
    fireEvent.pointerDown(surface, { button: 0, shiftKey: true, clientX: 0, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(surface, { clientX: 1000, clientY: 600, pointerId: 1 });
    expect(container.querySelector("[data-marquee]")).not.toBeNull();
    fireEvent.pointerUp(surface, { clientX: 1000, clientY: 600, pointerId: 1 });
    expect(new Set(view()!.selected)).toEqual(new Set(["inbox.dc.html", "detail.dc.html", "done.dc.html"]));
    expect(container.querySelector("[data-marquee]")).toBeNull();
    expect(patchCanvas).not.toHaveBeenCalled();
  });

  it("sends the selected screens to another page, in the order they read", async () => {
    const { container } = await open();
    useCanvas.getState().select(HOST, ["done.dc.html", "inbox.dc.html"]);
    fireEvent.contextMenu(frame(container, "done.dc.html")!);
    await choose("Move to", "Round 2");
    expect(ops()).toEqual([
      {
        op: "arrange",
        artboards: [
          { file: "inbox.dc.html", page: "p2", place: "end" },
          { file: "done.dc.html", page: "p2", place: "end" },
        ],
      },
    ]);
  });

  it("a right-click on a screen outside the selection acts on that one", async () => {
    const { container } = await open();
    useCanvas.getState().select(HOST, ["done.dc.html"]);
    fireEvent.contextMenu(frame(container, "inbox.dc.html")!);
    expect(view()!.selected).toEqual(["inbox.dc.html"]);
    await choose("Rename…");
    await answer("All approvals");
    await waitFor(() => expect(ops()).toEqual([{ op: "arrange", artboards: [{ file: "inbox.dc.html", title: "All approvals" }] }]));
  });

  it("puts screens in a new row, or on a new page, that he names", async () => {
    const { container } = await open();
    fireEvent.contextMenu(frame(container, "done.dc.html")!);
    await choose("Move to", "New row…");
    await answer("B · Outcomes");
    await waitFor(() =>
      expect(ops()).toEqual([
        { op: "notes", notes: [{ id: "n3", text: "B · Outcomes", kind: "title1", page: "p1" }] },
        { op: "arrange", artboards: [{ file: "done.dc.html", row: "n3" }] },
      ]),
    );
    fireEvent.contextMenu(frame(container, "done.dc.html")!);
    await choose("Move to", "New page…");
    await answer("Parked");
    await waitFor(() =>
      expect(ops()).toEqual([
        { op: "pages", do: "add", page: { id: "p3", name: "Parked" } },
        { op: "arrange", artboards: [{ file: "done.dc.html", page: "p3", place: "end" }] },
      ]),
    );
    expect(view()!.page).not.toBe("p3"); // he sent one there, and is still working here
  });

  it("names the page in front, and lists every page with how many screens it holds", async () => {
    await open();
    await pages();
    const items = screen.getAllByRole("menuitemradio");
    expect(items.map((one) => one.textContent)).toEqual(["Round 13", "Round 21"]);
    expect(items.map((one) => one.getAttribute("aria-checked"))).toEqual(["true", "false"]);
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Round 2" }));
    await waitFor(() => expect(view()!.page).toBe("p2"));
    expect(screen.getByRole("button", { name: "Page: Round 2" })).toBeInTheDocument();
  });

  it("opens an empty page he adds", async () => {
    await open();
    await pages();
    await choose("New page…");
    await answer("Round 3");
    await waitFor(() => expect(view()!.page).toBe("p3"));
  });

  it("moves a whole row by its title", async () => {
    const { container } = await open();
    fireEvent.contextMenu(container.querySelector("[data-note=n1]")!);
    await choose("Select the row");
    expect(new Set(view()!.selected)).toEqual(new Set(["inbox.dc.html", "detail.dc.html", "done.dc.html"]));
    fireEvent.contextMenu(container.querySelector("[data-note=n1]")!);
    await choose("Move the row to", "Round 2");
    expect(ops()).toEqual([{ op: "notes", notes: [{ id: "n1", page: "p2" }] }]);
  });

  it("renames the page in front from the list of pages, and only offers to remove an empty one", async () => {
    const empty = { ...INDEX, pages: [...INDEX.pages, { id: "p3", name: "Parked" }] };
    vi.mocked(fetchCanvas).mockResolvedValue(data(empty));
    vi.mocked(patchCanvas).mockResolvedValue({ index: empty, version: "v2" });
    await open();
    await pages();
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Round 2" }));
    await pages("Round 2");
    expect(await screen.findByRole("menuitem", { name: "Remove this page" })).toHaveAttribute("data-disabled");
    await choose("Rename this page…");
    await answer("Final");
    await waitFor(() => expect(ops()).toEqual([{ op: "pages", do: "rename", page: { id: "p2", name: "Final" } }]));
    await pages("Round 2");
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Parked" }));
    await pages("Parked");
    await choose("Remove this page");
    await waitFor(() => expect(ops()).toEqual([{ op: "pages", do: "remove", page: { id: "p3" } }]));
  });
});

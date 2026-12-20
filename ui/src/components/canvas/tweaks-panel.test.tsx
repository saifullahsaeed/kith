/**
 * Tweaks: one control per declared prop, live in the frame at once, saved once.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TweaksPanel } from "@/components/canvas/tweaks-panel";
import type { DataProps } from "@/dc-runtime/props";
import { fetchDataProps, patchCanvas, type CanvasIndex } from "@/lib/canvas/api";
import { useCanvas } from "@/lib/canvas/store";
import { canvasGone, canvasView, showingCanvas } from "@/lib/canvas/view";
import { act, fireEvent, render, screen, within } from "@/test/render";

vi.mock("@/lib/canvas/api", async (original) => ({
  ...(await original<typeof import("@/lib/canvas/api")>()),
  fetchDataProps: vi.fn(),
  patchCanvas: vi.fn(),
}));

const BASE = "/api/canvas/frame/T/";
const HOST = "chat:t1";

const EVERY_KIND: DataProps = {
  preview: null,
  props: {
    headline: { editor: "text", default: "Hello", section: "Copy" },
    accent: { editor: "color", default: "#EBB65C", options: ["#EBB65C", "#3B82F6"], section: "Colour" },
    columns: { editor: "int", default: 3, section: "Layout" },
    ratio: { editor: "float", default: 1.5, section: "Layout" },
    radius: { editor: "range", default: 12, min: 0, max: 24, section: "Layout" },
    dark: { editor: "boolean", default: false, section: "Colour" },
    density: { editor: "enum", default: "cozy", options: ["compact", "cozy", "roomy"], section: "Layout" },
  },
};

function panel(frames: () => HTMLIFrameElement[] = () => [], saved?: Record<string, unknown>) {
  return render(
    <TweaksPanel
      host={HOST}
      slug="cards"
      file="card.dc.html"
      title="Card"
      version="7"
      base={BASE}
      saved={saved}
      frames={frames}
      onClose={() => {}}
    />,
  );
}

beforeEach(() => {
  useCanvas.setState({ byHost: {}, cameras: {} });
  vi.mocked(fetchDataProps).mockReset();
  vi.mocked(patchCanvas).mockReset();
});

afterEach(() => {
  vi.useRealTimers();
  canvasGone(HOST);
});

describe("tweaks", () => {
  it("renders_each_editor_kind", async () => {
    vi.mocked(fetchDataProps).mockResolvedValue(EVERY_KIND);
    // What the canvas saved wins over the default.
    panel(undefined, { columns: 4 });

    expect(await screen.findByRole("textbox", { name: "headline" })).toHaveValue("Hello");
    expect(fetchDataProps).toHaveBeenCalledWith(`${BASE}card.dc.html?v=7`);
    const swatches = within(screen.getByRole("radiogroup", { name: "accent" })).getAllByRole("radio");
    expect(swatches.map((one) => one.getAttribute("aria-label"))).toEqual(["#EBB65C", "#3B82F6"]);
    expect(swatches.map((one) => one.getAttribute("aria-checked"))).toEqual(["true", "false"]);
    expect(swatches[1].style.backgroundColor).toBe("rgb(59, 130, 246)");
    expect(screen.getByRole("spinbutton", { name: "columns" })).toHaveValue(4);
    expect(screen.getByRole("spinbutton", { name: "ratio" })).toHaveValue(1.5);
    expect(screen.getByRole("slider", { name: "radius" })).toHaveValue("12");
    expect(screen.getByRole("switch", { name: "dark" })).toHaveAttribute("aria-checked", "false");
    const density = screen.getByRole("combobox", { name: "density" });
    expect(within(density).getByRole("option", { selected: true })).toHaveTextContent("cozy");
    // Grouped by section, in the order first declared.
    expect(screen.getAllByRole("heading").map((one) => one.textContent)).toEqual(["Copy", "Colour", "Layout"]);
    expect(within(screen.getByRole("region", { name: "Colour" })).getByRole("switch", { name: "dark" })).toBeInTheDocument();
  });

  it("hidden_null_editor", async () => {
    vi.mocked(fetchDataProps).mockResolvedValue({
      preview: null,
      props: {
        secret: { editor: null, default: "kept to itself" },
        label: { editor: "text", default: "Shown" },
        // No editor: the default says which.
        tint: { default: "#112233" },
        wide: { default: true },
      },
    });
    panel();

    expect(await screen.findByRole("textbox", { name: "label" })).toHaveValue("Shown");
    expect(screen.queryByText("secret")).toBeNull();
    expect(screen.queryByDisplayValue("kept to itself")).toBeNull();
    expect(screen.getByLabelText("tint")).toHaveValue("#112233");
    expect(screen.getByRole("switch", { name: "wide" })).toHaveAttribute("aria-checked", "true");
  });

  it("change_posts_props_then_patches_once", async () => {
    vi.mocked(fetchDataProps).mockResolvedValue(EVERY_KIND);
    const saved: CanvasIndex = { title: "Cards", pages: [], boards: {}, order: [], notes: {} };
    vi.mocked(patchCanvas).mockResolvedValue({ index: saved, version: "v2" });
    const frame = document.createElement("iframe");
    document.body.appendChild(frame);
    const sent = vi.spyOn(frame.contentWindow!, "postMessage");
    showingCanvas(HOST, "Cards", "");
    panel(() => [frame]);
    const headline = await screen.findByRole("textbox", { name: "headline" });
    vi.useFakeTimers();

    fireEvent.change(headline, { target: { value: "Hi" } });
    fireEvent.change(headline, { target: { value: "Hi there" } });
    fireEvent.click(screen.getByRole("radio", { name: "#3B82F6" }));

    // Each change is in the frame at once.
    expect(sent.mock.calls).toEqual([
      [{ dc: 1, type: "props", props: { headline: "Hi" } }, "*"],
      [{ dc: 1, type: "props", props: { headline: "Hi there" } }, "*"],
      [{ dc: 1, type: "props", props: { accent: "#3B82F6" } }, "*"],
    ]);
    expect(headline).toHaveValue("Hi there");
    expect(patchCanvas).not.toHaveBeenCalled();

    act(() => vi.advanceTimersByTime(399));
    expect(patchCanvas).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(patchCanvas).toHaveBeenCalledTimes(1);
    expect(vi.mocked(patchCanvas).mock.calls[0]).toEqual([
      "cards",
      "",
      [{ op: "tweak", artboards: [{ file: "card.dc.html", props: { headline: "Hi there", accent: "#3B82F6" } }] }],
    ]);
    act(() => vi.advanceTimersByTime(5000));
    expect(patchCanvas).toHaveBeenCalledTimes(1);
    // And his next message says he tweaked it.
    expect(canvasView(HOST)?.tweaks).toEqual(["card.dc.html"]);
    frame.remove();
  });

  it("a_number_can_be_cleared_and_retyped", async () => {
    vi.mocked(fetchDataProps).mockResolvedValue(EVERY_KIND);
    vi.mocked(patchCanvas).mockResolvedValue({ index: { title: "", pages: [], boards: {}, order: [], notes: {} }, version: "v2" });
    const frame = document.createElement("iframe");
    document.body.appendChild(frame);
    const sent = vi.spyOn(frame.contentWindow!, "postMessage");
    panel(() => [frame]);
    const columns = await screen.findByRole("spinbutton", { name: "columns" });

    // Emptied on the way to another number: it stays empty, and nothing is sent for it.
    fireEvent.change(columns, { target: { value: "" } });
    expect(columns).toHaveValue(null);
    expect(sent).not.toHaveBeenCalled();
    fireEvent.change(columns, { target: { value: "5" } });
    expect(columns).toHaveValue(5);
    expect(sent).toHaveBeenLastCalledWith({ dc: 1, type: "props", props: { columns: 5 } }, "*");
    frame.remove();
  });

  it("a_change_still_waiting_is_saved_when_the_panel_goes", async () => {
    vi.mocked(fetchDataProps).mockResolvedValue(EVERY_KIND);
    vi.mocked(patchCanvas).mockResolvedValue({ index: { title: "", pages: [], boards: {}, order: [], notes: {} }, version: "v2" });
    const { unmount } = panel();
    fireEvent.click(await screen.findByRole("switch", { name: "dark" }));
    expect(patchCanvas).not.toHaveBeenCalled();

    unmount();

    expect(patchCanvas).toHaveBeenCalledTimes(1);
    expect(vi.mocked(patchCanvas).mock.calls[0][2]).toEqual([{ op: "tweak", artboards: [{ file: "card.dc.html", props: { dark: true } }] }]);
  });
});

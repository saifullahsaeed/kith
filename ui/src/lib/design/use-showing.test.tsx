/**
 * What he shows opens beside the chat that asked: a saved canvas by its slug, a temporary view of
 * pages by their files, and an old board as a temporary view. Where his view goes (`focus`) and
 * whether it takes the whole tab (`full`) come along, or the pane's focus and its re-report for
 * `canvas read` could never be reached from a real `canvas open`.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { fetchShowing, takeShowing } from "@/lib/backend/brain";
import { useShowing, type ShowRequest } from "@/lib/design/use-showing";
import { render, waitFor } from "@/test/render";

vi.mock("@/lib/backend/brain", () => ({
  fetchShowing: vi.fn(),
  takeShowing: vi.fn(async () => {}),
}));

type Shown = Awaited<ReturnType<typeof fetchShowing>>;

const base = { designs: [], projectId: null, note: "", at: "", conversation: "c1", root: "c1", full: false, focus: null };

function Probe({ open }: { open: (request: ShowRequest) => void }) {
  useShowing(open);
  return null;
}

async function opened(showing: Shown): Promise<ShowRequest> {
  vi.mocked(fetchShowing).mockResolvedValue(showing);
  const open = vi.fn();
  render(<Probe open={open} />);
  await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
  expect(takeShowing).toHaveBeenCalled();
  return open.mock.calls[0][0] as ShowRequest;
}

beforeEach(() => {
  vi.mocked(takeShowing).mockClear();
});

describe("what he shows", () => {
  it("opens a saved canvas by its slug, with where his view goes and how wide", async () => {
    const request = await opened({ ...base, kind: "canvas", board: "sign-in", full: true, focus: { file: "Home.dc.html", play: true } });
    expect(request).toEqual({
      conversation: "c1",
      root: "c1",
      full: true,
      canvas: { slug: "sign-in" },
      focus: { file: "Home.dc.html", play: true },
    });
  });

  it("opens a page focus too", async () => {
    const request = await opened({ ...base, kind: "canvas", board: "sign-in", focus: { page: "p2" } });
    expect(request.focus).toEqual({ page: "p2" });
  });

  it("opens a temporary view of the pages it names", async () => {
    const request = await opened({
      ...base,
      kind: "canvas",
      board: "adhoc-0123456789abcdef",
      projectId: 3,
      note: "Two takes",
      designs: [{ file: "/w/screens/a.html", title: "A" }],
    });
    expect(request.canvas).toEqual({
      adhoc: { files: [{ file: "/w/screens/a.html", title: "A" }], title: "Two takes", project: 3, board: "adhoc-0123456789abcdef" },
    });
    expect(request.focus).toBeUndefined();
  });

  it("opens a saved canvas whose title made an adhoc-looking slug as that canvas", async () => {
    const request = await opened({ ...base, kind: "canvas", board: "adhoc-ideas" });
    expect(request.canvas).toEqual({ slug: "adhoc-ideas" });
  });

  it("still opens an old board, as a temporary view of its designs", async () => {
    const request = await opened({
      ...base,
      kind: "board",
      board: "chat-c1",
      projectId: 2,
      note: "Sign in",
      designs: [{ file: "screens/a.html", title: "A" }],
    });
    expect(request.canvas).toEqual({
      adhoc: { files: [{ file: "screens/a.html", title: "A" }], title: "Sign in", project: 2, board: "chat-c1" },
    });
  });

  it("ignores a focus it cannot read", async () => {
    const request = await opened({ ...base, kind: "canvas", board: "sign-in", focus: { file: 7 } as never });
    expect(request.focus).toBeUndefined();
  });
});

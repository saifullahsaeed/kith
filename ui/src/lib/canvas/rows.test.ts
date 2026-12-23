import { describe, expect, it } from "vitest";

import type { CanvasIndex } from "./api";
import { outline, readingOrder, rowsOf, search, startOf } from "./rows";

const at = (x: number, y: number, more = {}) => ({ x, y, w: 390, h: 844, ...more });
const INDEX: CanvasIndex = {
  title: "Mobile",
  pages: [
    { id: "p1", name: "Round 1" },
    { id: "p2", name: "Round 2" },
  ],
  boards: {
    "later.dc.html": at(470, 223, { title: "Approve" }),
    "first.dc.html": at(0, 223, { title: "Inbox", is_interactive: true }),
    // No page of its own: the first page's, as the server reads it.
    "second-row.dc.html": at(0, 1800, { title: "Réglages" }),
    "other.dc.html": at(0, 223, { title: "Inbox", page: "p2", is_interactive: true }),
    "loose.html": at(0, -900, { page: "p2" }),
  },
  order: [],
  notes: {
    n1: { x: 0, y: 0, text: "A · Approvals", kind: "title1", page: "p1" },
    n2: { x: 0, y: 1577, text: "B · You", kind: "title1", page: "p1" },
    n3: { x: 900, y: 223, text: "why", page: "p1" },
    n4: { x: 0, y: 0, text: "A · Inbox", kind: "title1", page: "p2" },
  },
};

describe("a canvas as a list", () => {
  it("reads row by row, left to right, a title heading what is under it", () => {
    expect(rowsOf(INDEX, "p1")).toEqual([
      { id: "n1", title: "A · Approvals", files: ["first.dc.html", "later.dc.html"] },
      { id: "n2", title: "B · You", files: ["second-row.dc.html"] },
    ]);
    expect(readingOrder(INDEX, "p1")).toEqual(["first.dc.html", "later.dc.html", "second-row.dc.html"]);
  });

  it("keeps screens above the first title in a row of their own, first", () => {
    expect(rowsOf(INDEX, "p2")).toEqual([
      { id: null, title: "", files: ["loose.html"] },
      { id: "n4", title: "A · Inbox", files: ["other.dc.html"] },
    ]);
  });

  it("a canvas with no pages is one page with no name", () => {
    const one = { ...INDEX, pages: [], notes: {}, boards: { "a.html": at(0, 0) } };
    expect(outline(one)).toEqual([{ id: null, name: "", rows: [{ id: null, title: "", files: ["a.html"] }] }]);
  });

  it("finds a screen by its name, file, row or page, whatever the accents, across every page", () => {
    const files = (query: string) => search(outline(INDEX), INDEX, query).flatMap((page) => page.rows.flatMap((row) => row.files));
    expect(files("inbox")).toEqual(["first.dc.html", "other.dc.html"]);
    expect(files("inbox round 2")).toEqual(["other.dc.html"]);
    expect(files("reglages")).toEqual(["second-row.dc.html"]);
    expect(files("approvals")).toEqual(["first.dc.html", "later.dc.html"]);
    expect(files("nothing like it")).toEqual([]);
    expect(files("  ")).toHaveLength(5);
  });

  it("keeps a screen that says it, whatever it is named", () => {
    const files = search(outline(INDEX), INDEX, "inbox", { "second-row.dc.html": "Back to the inbox" }).flatMap((page) =>
      page.rows.flatMap((row) => row.files),
    );
    expect(files).toEqual(["first.dc.html", "second-row.dc.html", "other.dc.html"]);
  });

  it("starts where the canvas says it opens, else at the page's first interactive screen", () => {
    expect(startOf(INDEX, "p1")).toBe("first.dc.html");
    expect(startOf(INDEX, "p2")).toBe("other.dc.html");
    expect(startOf({ ...INDEX, launch: { view: "focused", file: "later.dc.html" } }, "p1")).toBe("later.dc.html");
    expect(startOf({ ...INDEX, launch: { view: "focused", file: "gone.html" } }, "p1")).toBe("first.dc.html");
    expect(startOf({ ...INDEX, boards: { "a.html": at(0, 0) } }, "p1")).toBeNull();
  });

  it("with screens selected, plays from the first of those", () => {
    const both = { ...INDEX, boards: { ...INDEX.boards, "later.dc.html": at(470, 223, { is_interactive: true }) } };
    expect(startOf(both, "p1", ["later.dc.html"])).toBe("later.dc.html");
    expect(startOf(both, "p1", ["later.dc.html", "first.dc.html"])).toBe("first.dc.html");
    expect(startOf({ ...INDEX, boards: { "a.html": at(0, 0) } }, "p1", ["a.html"])).toBeNull();
  });
});

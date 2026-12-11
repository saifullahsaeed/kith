import { describe, expect, it } from "vitest";

import {
  ancestorsOf,
  joinPath,
  lineTotal,
  modifiedLabel,
  parentOf,
  sortEntries,
  visibleEntries,
} from "./library";

describe("files", () => {
  const entries = [
    { name: "b.ts", type: "file", size: 10, modified: 300 },
    { name: ".git", type: "dir", size: 0, modified: 900 },
    { name: "a.ts", type: "file", size: 50, modified: 100 },
    { name: "src", type: "dir", size: 0, modified: 200 },
  ];

  it("puts folders first, then the chosen column", () => {
    expect(sortEntries(entries, "name").map((e) => e.name)).toEqual([".git", "src", "a.ts", "b.ts"]);
    expect(sortEntries(entries, "modified").map((e) => e.name)).toEqual([".git", "src", "b.ts", "a.ts"]);
    expect(sortEntries(entries, "size").map((e) => e.name)).toEqual([".git", "src", "a.ts", "b.ts"]);
  });

  it("hides dot-files unless asked, and filters by name", () => {
    expect(visibleEntries(entries, { showHidden: false, filter: "" }).map((e) => e.name)).toEqual(["b.ts", "a.ts", "src"]);
    expect(visibleEntries(entries, { showHidden: true, filter: "GI" }).map((e) => e.name)).toEqual([".git"]);
  });

  it("walks paths the way the listing API spells them", () => {
    expect(ancestorsOf("a/b/c")).toEqual(["a", "a/b", "a/b/c"]);
    expect(ancestorsOf(".")).toEqual([]);
    expect(joinPath(".", "x")).toBe("x");
    expect(joinPath("a/b", "x")).toBe("a/b/x");
    expect(parentOf("a/b")).toBe("a");
    expect(parentOf("a")).toBe(".");
  });

  it("counts lines the way an editor does", () => {
    expect(lineTotal("")).toBe(0);
    expect(lineTotal("a")).toBe(1);
    expect(lineTotal("a\nb\n")).toBe(2);
    expect(lineTotal("a\nb\n\n")).toBe(3);
  });

  it("says today and yesterday with the time, and a date after a week", () => {
    const now = new Date(2026, 8, 30, 15, 0);
    const at = (d: Date) => Math.floor(d.getTime() / 1000);
    expect(modifiedLabel(at(new Date(2026, 8, 30, 10, 36)), now)).toMatch(/^Today, /);
    expect(modifiedLabel(at(new Date(2026, 8, 29, 18, 32)), now)).toMatch(/^Yesterday, /);
    expect(modifiedLabel(at(new Date(2026, 7, 1, 9, 0)), now)).not.toMatch(/,/);
    expect(modifiedLabel(0, now)).toBe("");
  });
});

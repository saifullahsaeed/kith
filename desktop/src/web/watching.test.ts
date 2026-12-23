import { describe, expect, it } from "vitest";

import { looksLikeSelector, watchLine } from "./watching";

describe("what a watched value is said as", () => {
  it("is the value the first time, and what it was after that", () => {
    expect(watchLine("wave", undefined, 3)).toBe("wave = 3");
    expect(watchLine("wave", 3, 4)).toBe("wave = 4 (was 3)");
    expect(watchLine("wave", 4, 4)).toBe("wave = 4 (unchanged)");
    expect(watchLine("mode", "play", "over")).toBe('mode = "over" (was "play")');
  });

  it("is only the parts of an object that moved", () => {
    const before = { hp: 100, wave: 3, mode: "play", at: [1, 2] };
    expect(watchLine("state", before, { ...before, hp: 85, at: [4, 2] })).toBe("state: hp 100 → 85, at [1,2] → [4,2] (2 others the same)");
    expect(watchLine("state", before, { ...before })).toBe("state (unchanged)");
    expect(watchLine("state", { hp: 1 }, { hp: 1, boss: true })).toBe("state: boss — → true (1 other the same)");
  });

  it("is cut when it is long", () => {
    const said = watchLine("all", undefined, "x".repeat(2_000));
    expect(said.length).toBeLessThan(460);
    expect(said).toContain("…");
  });
});

describe("words that are plainly a selector", () => {
  it("are an id, a class, an attribute, or a tag with one", () => {
    for (const one of ["#btn-play", ".shop-shell", "#shop-body > .row", "button[data-mut='x']", "[data-testid=save]", "div.card", "canvas#game"]) {
      expect(looksLikeSelector(one), one).toBe(true);
    }
  });

  it("and not a button's own words", () => {
    for (const one of ["Save", "INSTALL $115", "Save changes", "3.5", "#", "Next >", "e.g. this", "Terms & conditions.", "#1 best seller", "...", "Node.js"]) {
      expect(looksLikeSelector(one), one).toBe(false);
    }
  });
});

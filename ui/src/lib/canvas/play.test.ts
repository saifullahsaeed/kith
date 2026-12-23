import { describe, expect, it } from "vitest";

import { follow, shownAt, stateOf, step, type Trail } from "./play";

const PHONE = { w: 390, h: 844 };
const PAGE = { w: 1440, h: 2400, expand: "fill" as const };
const ROOM = { width: 832, height: 632 }; // 800 × 600 inside the padding

describe("how big a screen is played", () => {
  it("fit shows all of it, and never past its own size", () => {
    expect(shownAt("fit", PHONE, ROOM).zoom).toBeCloseTo(600 / 844);
    expect(shownAt("fit", { w: 200, h: 100 }, ROOM).zoom).toBe(1);
  });

  it("fit takes a page that grows down across the window, to be scrolled", () => {
    expect(shownAt("fit", PAGE, ROOM).zoom).toBeCloseTo(800 / 1440);
  });

  it("fit width and fit height fill that way, past its own size if that is what it takes", () => {
    expect(shownAt("width", PHONE, ROOM).zoom).toBeCloseTo(800 / 390);
    expect(shownAt("height", PHONE, { width: 832, height: 1720 }).zoom).toBeCloseTo(1688 / 844);
    expect(shownAt("width", { w: 20, h: 20 }, ROOM).zoom).toBe(4);
  });

  it("100% is the designed size, whatever the window", () => {
    expect(shownAt("actual", PHONE, ROOM)).toEqual({ zoom: 1, w: 390, h: 844, own: true });
  });

  it("laying out again changes the page's width, and says it is not the design's own size", () => {
    expect(shownAt("window", PAGE, ROOM)).toEqual({ zoom: 1, w: 832, h: 632, own: false });
    const phone = shownAt("phone", PAGE, ROOM);
    expect(phone).toMatchObject({ w: 390, h: 844, own: false });
    expect(shownAt("desktop", PHONE, ROOM)).toMatchObject({ w: 1440, h: 900, own: false });
  });

  it("before the window has a size, a screen is drawn as designed", () => {
    for (const fit of ["fit", "width", "height", "window"] as const) {
      expect(shownAt(fit, PHONE, { width: 0, height: 0 })).toEqual({ zoom: 1, w: 390, h: 844, own: true });
    }
  });
});

describe("the screens played", () => {
  const start: Trail = { stops: [{ file: "a", at: "" }], here: 0 };

  it("goes back and forward along what was played, and a new screen starts from here", () => {
    let trail = follow(follow(start, { file: "b", at: "" }), { file: "c", at: "" });
    trail = step(step(trail, -1)!, -1)!;
    expect(trail.here).toBe(0);
    expect(step(trail, -1)).toBeNull();
    trail = step(trail, 1)!;
    expect(trail.stops[trail.here].file).toBe("b");
    trail = follow(trail, { file: "d", at: "" });
    expect(trail.stops.map((one) => one.file)).toEqual(["a", "b", "d"]);
    expect(step(trail, 1)).toBeNull();
  });

  it("the same screen in another state is another stop; the same one again is not", () => {
    expect(follow(start, { file: "a", at: "" })).toBe(start);
    expect(follow(start, { file: "a", at: "?status=done" }).stops).toHaveLength(2);
  });
});

describe("the state a link asks for", () => {
  it("keeps a query and an anchor, and nothing that is not one", () => {
    expect(stateOf("?status=rejected&n=2#history")).toBe("?status=rejected&n=2#history");
    expect(stateOf("#history")).toBe("#history");
    expect(stateOf("?")).toBe("");
    expect(stateOf("#")).toBe("");
    for (const bad of ["status=x", "/x?y", '?a="><script>', "?a b", "?" + "x".repeat(600), 7, undefined]) expect(stateOf(bad)).toBe("");
  });
});

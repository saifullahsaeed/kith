/**
 * The canvas's arithmetic: where a board point lands on screen, and which frames are worth
 * running. Pure, so it is pinned here rather than through a component jsdom cannot lay out.
 */
import { describe, expect, it } from "vitest";

import { admitted, arrow, fit, liveFrames, LIVE_MOST, nearViewport, toScreen, toWorld, viewport, zoomAbout, ZOOM_RANGE, type Box } from "./geometry";

describe("zoom about a point", () => {
  it("keeps the board point under the cursor where it was", () => {
    const view = { x: 120, y: -40, zoom: 0.45 };
    const cursor = { x: 310, y: 222 };
    const before = toWorld(view, cursor);

    for (const zoom of [0.1, 0.45, 1, 2.5, 8]) {
      const after = zoomAbout(view, cursor, zoom);
      expect(after.zoom).toBe(zoom);
      const back = toScreen(after, before);
      expect(back.x).toBeCloseTo(cursor.x, 9);
      expect(back.y).toBeCloseTo(cursor.y, 9);
    }
  });

  it("stays inside the zoom range", () => {
    const view = { x: 0, y: 0, zoom: 1 };
    expect(zoomAbout(view, { x: 0, y: 0 }, 1000).zoom).toBe(ZOOM_RANGE[1]);
    expect(zoomAbout(view, { x: 0, y: 0 }, 0).zoom).toBe(ZOOM_RANGE[0]);
  });
});

describe("fit", () => {
  it("puts every box inside the surface, centred", () => {
    const boxes: Box[] = [
      { x: 0, y: 0, w: 1440, h: 900 },
      { x: 1520, y: 0, w: 1440, h: 900 },
      { x: 0, y: -223, w: 600, h: 120 },
    ];
    const size = { width: 900, height: 600 };
    const view = fit(boxes, size)!;
    for (const box of boxes) {
      const a = toScreen(view, { x: box.x, y: box.y });
      const b = toScreen(view, { x: box.x + box.w, y: box.y + box.h });
      expect(a.x).toBeGreaterThanOrEqual(0);
      expect(a.y).toBeGreaterThanOrEqual(0);
      expect(b.x).toBeLessThanOrEqual(size.width);
      expect(b.y).toBeLessThanOrEqual(size.height);
    }
    // Centred: the margins on either side match.
    const left = toScreen(view, { x: 0, y: 0 }).x;
    const right = size.width - toScreen(view, { x: 2960, y: 0 }).x;
    expect(left).toBeCloseTo(right, 6);
  });

  it("fits four desktop artboards in a pane beside the chat", () => {
    // A row of four 1440-wide screens is 6000 board px; the pane beside a chat is 424 px wide.
    const boxes: Box[] = [0, 1520, 3040, 4560].map((x) => ({ x, y: 223, w: 1440, h: 900 }));
    boxes.push({ x: 0, y: 0, w: 700, h: 72 });
    const size = { width: 424, height: 989 };
    const view = fit(boxes, size)!;
    for (const box of boxes) {
      expect(toScreen(view, { x: box.x, y: box.y }).x).toBeGreaterThanOrEqual(0);
      expect(toScreen(view, { x: box.x + box.w, y: box.y }).x).toBeLessThanOrEqual(size.width);
    }
  });

  it("never blows a small board up past 1:1", () => {
    expect(fit([{ x: 0, y: 0, w: 390, h: 844 }], { width: 2000, height: 1600 })!.zoom).toBe(1);
  });

  it("has nothing to say about an empty page or a surface not laid out yet", () => {
    expect(fit([], { width: 900, height: 600 })).toBeNull();
    expect(fit([{ x: 0, y: 0, w: 10, h: 10 }], { width: 0, height: 0 })).toBeNull();
  });
});

describe("nearViewport", () => {
  const frames: Record<string, Box> = {
    in: { x: 100, y: 100, w: 200, h: 200 },
    edge: { x: 950, y: 100, w: 200, h: 200 },
    near: { x: 1080, y: 100, w: 200, h: 200 },
    far: { x: 5000, y: 100, w: 200, h: 200 },
    above: { x: 100, y: -400, w: 200, h: 200 },
  };
  const view = viewport({ x: 0, y: 0, zoom: 1 }, { width: 1000, height: 800 });

  it("is the frames that meet the view", () => {
    expect(view).toEqual({ x: 0, y: 0, w: 1000, h: 800 });
    expect(nearViewport(frames, view, 0)).toEqual(new Set(["in", "edge"]));
  });

  it("widens by the margin on every side", () => {
    expect(nearViewport(frames, view, 100)).toEqual(new Set(["in", "edge", "near"]));
    expect(nearViewport(frames, view, 250)).toEqual(new Set(["in", "edge", "near", "above"]));
  });

  it("reads the view in board units at any zoom", () => {
    const zoomed = viewport({ x: -500, y: 0, zoom: 0.5 }, { width: 1000, height: 800 });
    expect(zoomed).toEqual({ x: 1000, y: 0, w: 2000, h: 1600 });
    expect(nearViewport(frames, zoomed, 0)).toEqual(new Set(["edge", "near"]));
  });
});

describe("liveFrames", () => {
  it("is the frames near the view, however small they are on screen", () => {
    const frames: Record<string, Box> = { in: { x: 0, y: 0, w: 1000, h: 600 }, far: { x: 9000, y: 0, w: 900, h: 600 } };
    const view = viewport({ x: 0, y: 0, zoom: 0.08 }, { width: 400, height: 300 });
    expect(liveFrames(frames, view, 0)).toEqual(new Set(["in"]));
  });

  it("is at most as many as may run, nearest the middle of the view first", () => {
    // A 9×5 grid of 200px frames, all in view at zoom 1.
    const frames: Record<string, Box> = {};
    for (let row = 0; row < 5; row++)
      for (let col = 0; col < 9; col++) frames[`${col},${row}`] = { x: col * 220, y: row * 220, w: 200, h: 200 };
    const view: Box = { x: 0, y: 0, w: 1980, h: 1100 };
    const live = liveFrames(frames, view, 0, 12);
    expect(live.size).toBe(12);
    // The middle frame and its neighbours, not the corners.
    for (const file of ["4,2", "3,2", "5,2", "4,1", "4,3"]) expect(live).toContain(file);
    for (const file of ["0,0", "8,0", "0,4", "8,4"]) expect(live).not.toContain(file);
  });
});

describe("which frames run, and when each may load", () => {
  const row = (n: number) => Object.fromEntries(Array.from({ length: n }, (_, i): [string, Box] => [`s${i}`, { x: i * 100, y: 0, w: 90, h: 90 }]));

  it("keeps a page that is already drawn when the view leaves it, while there is room", () => {
    const frames = row(20);
    const near = { x: 0, y: 0, w: 200, h: 90 };
    expect(liveFrames(frames, near, 0)).toEqual(new Set(["s0", "s1"]));
    // Zoomed in on the first two after the rest had drawn: coming back finds them still there.
    expect(liveFrames(frames, near, 0, LIVE_MOST, new Set(["s9", "s15"]))).toEqual(new Set(["s0", "s1", "s9", "s15"]));
    // No room for all: what is in view first, then the nearest of the rest.
    expect([...liveFrames(frames, near, 0, 3, new Set(["s15", "s9"]))].sort()).toEqual(["s0", "s1", "s9"]);
    expect(liveFrames(frames, near, 0, 9, new Set(["gone"]))).toEqual(new Set(["s0", "s1"]));
  });

  it("loads a few at a time, and one that has started keeps its place", () => {
    const wanted = ["a", "b", "c", "d", "e"];
    expect(admitted(wanted, new Set(), new Set(), 2)).toEqual(new Set(["a", "b"]));
    // `a` has loaded: it stays, and takes no place from the next.
    expect(admitted(wanted, new Set(["a"]), new Set(["b"]), 2)).toEqual(new Set(["a", "b", "c"]));
    // He panned: `e` is nearest now, but `b` and `c` are half loaded.
    expect(admitted(["e", "d", "c", "b", "a"], new Set(["a"]), new Set(["b", "c"]), 2)).toEqual(new Set(["a", "b", "c"]));
    // One that is no longer wanted gives its place up.
    expect(admitted(["d", "e"], new Set(["a"]), new Set(["b"]), 1)).toEqual(new Set(["d"]));
  });
});

describe("the line from one screen to another", () => {
  const box = (x: number, y: number): Box => ({ x, y, w: 100, h: 200 });

  it("leaves the side that faces the other, and arrives pointing at it", () => {
    expect(arrow(box(0, 0), box(120, 0))).toMatchObject({ end: { x: 120, y: 100 }, angle: 0 });
    expect(arrow(box(120, 0), box(0, 0))).toMatchObject({ end: { x: 100, y: 100 }, angle: Math.PI });
    expect(arrow(box(0, 0), box(50, 900))).toMatchObject({ end: { x: 100, y: 900 }, angle: Math.PI / 2 });
    expect(arrow(box(0, 900), box(0, 0))).toMatchObject({ end: { x: 50, y: 200 }, angle: -Math.PI / 2 });
  });

  it("goes under the row to reach past the screen beside it, not through that screen", () => {
    const { path, end, angle } = arrow(box(0, 0), box(260, 0));
    expect(path).toMatch(/^M50 200C/); // the bottom of the one it leaves
    expect({ end, angle }).toEqual({ end: { x: 310, y: 200 }, angle: -Math.PI / 2 });
    // No lower than the room there is before the next row's title.
    const lowest = (d: string) => Math.max(...[...d.matchAll(/[\d.]+ ([\d.]+)/g)].map((one) => Number(one[1])));
    expect((lowest(arrow(box(0, 0), box(2000, 0), 30).path) - 200) * 0.75).toBeLessThanOrEqual(30);
    // Next to it, straight across the gap.
    expect(arrow(box(0, 0), box(120, 0)).path).toMatch(/^M100 100C/);
  });
});

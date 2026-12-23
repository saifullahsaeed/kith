import { describe, expect, it } from "vitest";

import { blankOut, keptAs, sameHeight, sideBySide } from "./baseline";

/** A grey picture, with one dot of white where asked. */
function grey(width: number, height: number, dot?: [number, number]): Buffer {
  const out = Buffer.alloc(width * height * 4, 0x80);
  if (dot) out.fill(255, (dot[1] * width + dot[0]) * 4, (dot[1] * width + dot[0]) * 4 + 4);
  return out;
}

describe("a picture held to the one kept", () => {
  it("leaves out the parts that were asked to be ignored, wherever they reach past the edge", () => {
    const now = grey(10, 10, [9, 9]);
    blankOut(now, 10, 10, [{ x: 8, y: 8, width: 50, height: 50 }, { x: -5, y: -5, width: 6, height: 6 }]);
    expect([...now.subarray((9 * 10 + 9) * 4, (9 * 10 + 9) * 4 + 3)]).toEqual([0, 0, 0]);
    expect([...now.subarray(0, 3)]).toEqual([0, 0, 0]);
    expect(now[(5 * 10 + 5) * 4]).toBe(0x80);
  });

  it("compares two of nearly the same height, and not two of different ones", () => {
    expect(sameHeight(400, 401)).toBe(400);
    expect(sameHeight(400, 300)).toBe(0);
  });

  it("is kept by its size and by how sharp the display is", () => {
    expect(keptAs(1280, 800, 2)).toBe("1280x800@2x");
    expect(keptAs(390, 844, 1)).toBe("390x844@1x");
    expect(keptAs(390, 844, 1.4999)).toBe("390x844@1.5x");
  });

  it("shows the part that differs in both, or both whole when most of it does", () => {
    const small = sideBySide({ x: 300, y: 200, width: 120, height: 40 }, 1280, 800);
    // With enough around it to see where on the page it is.
    expect(small.crop).toEqual({ x: 180, y: 120, width: 360, height: 200 });
    expect(small.width).toBe(360);
    expect(sideBySide({ x: 0, y: 790, width: 9, height: 10 }, 1280, 800).crop).toEqual({ x: 0, y: 695, width: 185, height: 105 });
    const most = sideBySide({ x: 0, y: 0, width: 1200, height: 700 }, 1280, 800);
    expect(most.crop).toEqual({ x: 0, y: 0, width: 1280, height: 800 });
    expect(most.width).toBe(638); // two and the gap between them are one look wide
  });
});

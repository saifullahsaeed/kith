import { describe, expect, it } from "vitest";

import { caption, sheet, type Cell } from "./filmstrip";

/** A picture of one colour, BGRA. */
const plain = (width: number, height: number, [b, g, r]: [number, number, number]): Cell["bitmap"] => {
  const out = Buffer.alloc(width * height * 4, 255);
  for (let i = 0; i < out.length; i += 4) out.set([b, g, r, 255], i);
  return out;
};
const at = (made: { bitmap: Buffer; width: number }, x: number, y: number) => [...made.bitmap.subarray((y * made.width + x) * 4, (y * made.width + x) * 4 + 3)];

describe("several moments in one picture", () => {
  it("lays the cells out in rows, each under its own caption, with the picture's pixels as they were", () => {
    const red: Cell = { bitmap: plain(40, 20, [0, 0, 255]), width: 40, height: 20, label: "0.0s" };
    const blue: Cell = { bitmap: plain(40, 20, [255, 0, 0]), width: 40, height: 20, label: "1.5s" };
    const made = sheet([red, blue, red], 2);

    expect(made.width).toBe(40 * 2 + 4);
    expect(made.height).toBe((20 + 20) * 2 + 4);
    expect(made.bitmap.length).toBe(made.width * made.height * 4);
    expect(at(made, 5, 25)).toEqual([0, 0, 255]);
    expect(at(made, 50, 25)).toEqual([255, 0, 0]);
    // The third goes on the second row, and the place beside it stays empty.
    expect(at(made, 5, 44 + 25)).toEqual([0, 0, 255]);
    expect(at(made, 50, 44 + 25)).toEqual(at(made, 42, 5));
  });

  it("writes a caption in pixels of its own, and leaves out what it has no letter for", () => {
    const said = caption("0.5s", 60);
    const lit = [...Array(60 * 20).keys()].filter((i) => said[i * 4] === 255).length;
    expect(lit).toBeGreaterThan(40);
    expect(caption("", 60).every((value, i) => i % 4 === 3 || value === said[0])).toBe(true);
    expect(() => caption("é☃", 60)).not.toThrow();
  });
});

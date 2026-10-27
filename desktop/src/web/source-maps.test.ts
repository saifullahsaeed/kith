import { describe, expect, it } from "vitest";

import { compile, decode, fetchable, mapReference } from "./source-maps";

/**
 * The last step of "which file and line drew this button": a served line, through the module's
 * source map, to the line on disk. The fetching is the main process's and is held end to end by
 * hand against a live dev server; what is held here is the arithmetic, which is where a wrong line
 * would come from.
 */

/** One VLQ field, for writing maps by hand. */
const BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
function vlq(value: number): string {
  let rest = value < 0 ? (-value << 1) | 1 : value << 1;
  let out = "";
  do {
    let digit = rest & 31;
    rest >>>= 5;
    if (rest > 0) digit |= 32;
    out += BASE64[digit];
  } while (rest > 0);
  return out;
}
const segment = (...fields: number[]) => fields.map(vlq).join("");

describe("a source map, read", () => {
  it("decodes fields that carry on from one line to the next", () => {
    // Line 1: col 0 → source 0 line 0. Line 2: col 4 → source 0, line +3 (so 3).
    expect(decode(`${segment(0, 0, 0, 0)};${segment(4, 0, 3, 0)}`)).toEqual([[[0, 0, 0, 0]], [[4, 0, 3, 0]]]);
  });

  it("answers a served line and column with the file and line on disk, the way Vite writes it", () => {
    // Vite names the source relative to the module and puts the module's real path in `file`.
    const map = {
      version: 3,
      file: "/Users/x/app/frontend/src/pages/Login.tsx",
      sources: ["Login.tsx"],
      // Served line 12 (the preamble pushed everything down) is line 3 of the file; col 6 is in it.
      mappings: `${";".repeat(11)}${segment(0, 0, 2, 0)},${segment(6, 0, 0, 4)}`,
    };
    const lookup = compile(map, "http://localhost:5173/src/pages/Login.tsx?t=1");
    expect(lookup(12, 9)).toEqual({ file: "/Users/x/app/frontend/src/pages/Login.tsx", line: 3 });
    expect(lookup(12, 1)).toEqual({ file: "/Users/x/app/frontend/src/pages/Login.tsx", line: 3 });
    expect(lookup(400, 1)).toBeNull();
  });

  it("takes the scheme and project marker off webpack's and Turbopack's names", () => {
    const at = (source: string) =>
      compile({ version: 3, sources: [source], mappings: segment(0, 0, 0, 0) }, "http://localhost:3000/_next/x.js")(1, 1);
    expect(at("webpack://_N_E/./src/app/page.tsx")?.file).toBe("src/app/page.tsx");
    expect(at("turbopack:///[project]/src/app/page.tsx")?.file).toBe("src/app/page.tsx");
    expect(at("/src/app/page.tsx")?.file).toBe("/src/app/page.tsx");
    expect(at("../lib/util.ts")?.file).toBe("/lib/util.ts");
  });

  it("reads an index map by which section the line falls in", () => {
    const part = (source: string) => ({ version: 3, sources: [source], mappings: segment(0, 0, 0, 0) });
    const lookup = compile(
      {
        version: 3,
        sections: [
          { offset: { line: 0, column: 0 }, map: part("turbopack:///[project]/src/a.tsx") },
          { offset: { line: 10, column: 0 }, map: part("turbopack:///[project]/src/b.tsx") },
        ],
      },
      "http://localhost:3000/_next/chunk.js",
    );
    expect(lookup(1, 1)?.file).toBe("src/a.tsx");
    expect(lookup(11, 1)?.file).toBe("src/b.tsx");
  });

  it("finds the map comment at the end of a module, not one a dependency left inside it", () => {
    const code = "a();\n//# sourceMappingURL=dep.js.map\nb();\n//# sourceMappingURL=data:application/json;base64,e30=";
    expect(mapReference(code)).toBe("data:application/json;base64,e30=");
  });

  it("fetches only from this machine, and never from Kith's own ports", () => {
    expect(fetchable("http://localhost:5173/src/a.tsx")).toBe(true);
    expect(fetchable("http://127.0.0.1:5191/src/a.tsx")).toBe(true);
    expect(fetchable("http://127.0.0.1:8611/api/config")).toBe(false);
    expect(fetchable("http://localhost:8610/src/a.tsx")).toBe(false);
    expect(fetchable("https://example.com/a.js")).toBe(false);
    expect(fetchable("file:///etc/passwd")).toBe(false);
  });
});

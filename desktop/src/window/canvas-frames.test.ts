import { describe, expect, it } from "vitest";

import { leavesCanvas } from "./canvas-frames";

const KITH = "http://127.0.0.1:8611";
const frame = `${KITH}/api/canvas/frame/c1.abc/Home.dc.html?v=12%3A3`;

describe("a canvas artboard stays a canvas artboard", () => {
  it("may move to another file of its canvas", () => {
    expect(leavesCanvas(frame, `${KITH}/api/canvas/frame/c1.abc/Settings.dc.html`, KITH)).toBe(false);
    expect(leavesCanvas(frame, `${KITH}/api/canvas/frame/c1.abc/sub/page.html#top`, KITH)).toBe(false);
  });

  it("is stopped going anywhere else on the web — the address can carry what the page read", () => {
    for (const to of ["https://evil.test/?d=secret", "http://example.com/", "mailto:x@y.z"]) {
      expect(leavesCanvas(frame, to, KITH)).toBe(true);
    }
  });

  it("is stopped going to the app itself, which is signed in", () => {
    for (const to of [`${KITH}/`, `${KITH}/api/conversations`, `${KITH}/api/canvas/frame/../conversations`, `${KITH}/api/canvas/framed/x`]) {
      expect(leavesCanvas(frame, to, KITH)).toBe(true);
    }
  });

  it("is stopped going to a page it could write itself, or another port", () => {
    for (const to of ["about:blank", "data:text/html,<p>x", "blob:null/1234", "javascript:alert(1)", "http://127.0.0.1:8610/api/canvas/frame/c1.abc/a.html"]) {
      expect(leavesCanvas(frame, to, KITH)).toBe(true);
    }
    expect(leavesCanvas(frame, "not a url", KITH)).toBe(true);
  });

  it("follows the window's origin when it is pointed at the dev server", () => {
    const vite = "http://127.0.0.1:8610";
    const dev = `${vite}/api/canvas/frame/c1.abc/Home.dc.html`;
    expect(leavesCanvas(dev, `${vite}/api/canvas/frame/c1.abc/Other.dc.html`, vite)).toBe(false);
    expect(leavesCanvas(dev, "https://evil.test/", vite)).toBe(true);
  });
});

describe("every other frame is left to the rules it had", () => {
  it("is not a canvas frame's business", () => {
    // A frame's first load comes from nowhere; a plugin's frame and the PDF viewer are not artboards.
    for (const from of [undefined, "", "about:blank", `${KITH}/api/plugins/frame/t1/index.html`, `${KITH}/`, "https://example.com/"]) {
      expect(leavesCanvas(from, "https://example.com/", KITH)).toBe(false);
    }
    expect(leavesCanvas("about:blank", frame, KITH)).toBe(false);
  });

  it("does not take a look-alike for a canvas frame", () => {
    expect(leavesCanvas("http://127.0.0.1:8611.evil.test/api/canvas/frame/x/a.html", "https://e.test/", KITH)).toBe(false);
  });
});

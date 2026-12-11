import { describe, expect, it } from "vitest";

import { mayGrant } from "./permissions";

const KITH = "http://127.0.0.1:8611";
const own = { origin: `${KITH}/`, isMainFrame: true };

describe("the microphone is Kith's own page's, for push to talk", () => {
  it("is granted to the main frame of Kith's own page, for audio", () => {
    expect(mayGrant("media", { ...own, mediaTypes: ["audio"] }, KITH)).toBe(true);
  });

  it("is granted however deep in the app the page is", () => {
    expect(mayGrant("media", { ...own, origin: `${KITH}/chat/abc?x=1`, mediaTypes: ["audio"] }, KITH)).toBe(true);
  });

  it("never includes the camera", () => {
    expect(mayGrant("media", { ...own, mediaTypes: ["video"] }, KITH)).toBe(false);
    expect(mayGrant("media", { ...own, mediaTypes: ["audio", "video"] }, KITH)).toBe(false);
  });

  it("is refused when the request cannot say what it wants", () => {
    expect(mayGrant("media", { ...own, mediaTypes: [] }, KITH)).toBe(false);
    expect(mayGrant("media", { ...own }, KITH)).toBe(false);
    expect(mayGrant("media", { ...own, mediaTypes: ["unknown"] }, KITH)).toBe(false);
  });

  it("is refused to a frame inside the page — agent-written HTML renders in frames", () => {
    expect(mayGrant("media", { ...own, isMainFrame: false, mediaTypes: ["audio"] }, KITH)).toBe(false);
  });

  it("is refused to any other origin, including other local ports and look-alikes", () => {
    for (const origin of [
      "http://127.0.0.1:8610/",
      "http://localhost:8611/",
      "https://127.0.0.1:8611/",
      "https://example.com/",
      "http://127.0.0.1:8611.evil.test/",
      "blob:null/1234",
      "",
      undefined,
    ]) {
      expect(mayGrant("media", { origin, isMainFrame: true, mediaTypes: ["audio"] }, KITH)).toBe(false);
    }
  });

  it("follows the window's origin when it is pointed at the dev server", () => {
    const vite = "http://127.0.0.1:8610";
    expect(mayGrant("media", { origin: `${vite}/`, isMainFrame: true, mediaTypes: ["audio"] }, vite)).toBe(true);
  });
});

describe("everything else stays as it was", () => {
  it("grants notifications", () => {
    expect(mayGrant("notifications", { origin: `${KITH}/`, isMainFrame: true }, KITH)).toBe(true);
  });

  it("refuses screen capture, geolocation, clipboard reads and the rest", () => {
    for (const permission of ["display-capture", "geolocation", "clipboard-read", "midi", "idle-detection", "openExternal"]) {
      expect(mayGrant(permission, { ...own, mediaTypes: ["audio"] }, KITH)).toBe(false);
    }
  });
});

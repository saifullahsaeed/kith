/**
 * The parent's side of the bridge: every message a frame posts is hostile until `accept` says
 * otherwise, because the frame runs model-written HTML that may carry fetched web text.
 */
import { describe, expect, it, vi } from "vitest";
import { accept, normalise, send, sendMode, MAX_HEIGHT, MAX_WIDTH, TEXT_MAX } from "./protocol";

/** A frame whose window is `window`, and an event from `from` carrying `data`. */
const window_ = {} as Window;
const frame = { contentWindow: window_ } as unknown as HTMLIFrameElement;
const event = (data: unknown, from: unknown = window_) => ({ source: from, data }) as unknown as MessageEvent;
const post = (data: unknown, pickOn = false, from: unknown = window_) => accept(event(data, from), frame, pickOn);

describe("accept", () => {
  it("test_a_message_from_another_window_is_dropped", () => {
    const msg = { dc: 1, type: "size", height: 400 };
    expect(post(msg)).toEqual({ type: "size", height: 400 });
    expect(post(msg, false, {})).toBeNull();
    expect(post(msg, false, null)).toBeNull();
    // A frame that has gone: no window to match, and a null source must not match it.
    const gone = { contentWindow: null } as unknown as HTMLIFrameElement;
    expect(accept(event(msg, null), gone, false)).toBeNull();
  });

  it("drops what is not a bridge message", () => {
    for (const data of [null, "size", 7, [], {}, { type: "size", height: 4 }, { dc: 2, type: "size", height: 4 }, { dc: 1 }, { dc: 1, type: "nope" }]) {
      expect(post(data)).toBeNull();
    }
  });

  it("test_height_is_clamped", () => {
    expect(post({ dc: 1, type: "size", height: 1e9 })).toEqual({ type: "size", height: MAX_HEIGHT });
    expect(MAX_HEIGHT).toBe(6000);
    expect(post({ dc: 1, type: "size", height: 0 })).toEqual({ type: "size", height: 1 });
    expect(post({ dc: 1, type: "size", height: -50 })).toEqual({ type: "size", height: 1 });
    expect(post({ dc: 1, type: "size", height: 812.5 })).toEqual({ type: "size", height: 812.5 });
    for (const height of [NaN, Infinity, -Infinity, "400", null, undefined, {}]) {
      expect(post({ dc: 1, type: "size", height })).toBeNull();
    }
  });

  it("a_size_carries_the_page_width_clamped_and_a_bad_width_never_costs_the_height", () => {
    expect(post({ dc: 1, type: "size", height: 900, width: 1536 })).toEqual({ type: "size", height: 900, width: 1536 });
    expect(MAX_WIDTH).toBe(2560);
    expect(post({ dc: 1, type: "size", height: 900, width: 1e9 })).toEqual({ type: "size", height: 900, width: MAX_WIDTH });
    expect(post({ dc: 1, type: "size", height: 900, width: -4 })).toEqual({ type: "size", height: 900, width: 1 });
    for (const width of [NaN, Infinity, "1536", null, {}]) {
      expect(post({ dc: 1, type: "size", height: 900, width })).toEqual({ type: "size", height: 900 });
    }
  });

  it("test_a_pick_while_pick_mode_is_off_is_dropped", () => {
    const pick = { dc: 1, type: "pick", selector: "#a", text: "Hi", tag: "button", rect: { x: 1, y: 2, w: 30, h: 40 } };
    expect(post(pick, false)).toBeNull();
    expect(post(pick, true)).toEqual({ type: "pick", selector: "#a", text: "Hi", tag: "button", rect: { x: 1, y: 2, w: 30, h: 40 } });
  });

  it("drops a pick whose parts are the wrong shape", () => {
    const ok = { dc: 1, type: "pick", selector: "#a", text: "Hi", tag: "p", rect: { x: 1, y: 2, w: 3, h: 4 } };
    expect(post({ ...ok, selector: 5 }, true)).toBeNull();
    expect(post({ ...ok, tag: undefined }, true)).toBeNull();
    expect(post({ ...ok, rect: null }, true)).toBeNull();
    expect(post({ ...ok, rect: { x: 1, y: 2, w: NaN, h: 4 } }, true)).toBeNull();
    expect(post({ ...ok, rect: { x: 1, y: 2, w: 3 } }, true)).toBeNull();
  });

  it("cuts every text field to 200 characters", () => {
    const long = "x".repeat(500);
    const pick = post({ dc: 1, type: "pick", selector: long, text: long, tag: long, rect: { x: 0, y: 0, w: 1, h: 1 } }, true);
    expect(pick).toMatchObject({ selector: "x".repeat(TEXT_MAX), text: "x".repeat(TEXT_MAX), tag: "x".repeat(TEXT_MAX) });
    expect(post({ dc: 1, type: "error", kind: "script", message: long })).toEqual({ type: "error", kind: "script", message: "x".repeat(TEXT_MAX) });
    expect(TEXT_MAX).toBe(200);
  });

  it("passes on an error, and nothing the frame added", () => {
    expect(post({ dc: 1, type: "error", kind: "hole", message: "titel is not defined", extra: "x" })).toEqual({
      type: "error",
      kind: "hole",
      message: "titel is not defined",
    });
    expect(post({ dc: 1, type: "error", kind: "hole" })).toBeNull();
    expect(post({ dc: 1, type: "error", kind: 3, message: "m" })).toBeNull();
  });

  it("passes on a page found to grow with its frame, and nothing the frame added", () => {
    expect(post({ dc: 1, type: "bound" })).toEqual({ type: "bound" });
    expect(post({ dc: 1, type: "bound", height: 9000 })).toEqual({ type: "bound" });
  });

  it("test_a_link_out_of_the_canvas_is_dropped", () => {
    for (const href of ["../../x", "../x.html", "a/../../x.html", "/../x.html", "%2e%2e/x.html", "a/%2E%2E/%2e%2e/x", "..\\x.html", "//evil.com/x.html", "javascript:alert(1)", "http://example.com/", "data:text/html,hi", "file:///etc/passwd", "mailto:a@b.c", "", 5, null]) {
      expect(post({ dc: 1, type: "link", href })).toBeNull();
    }
  });

  it("keeps a relative link inside the canvas, as a path from its root", () => {
    expect(post({ dc: 1, type: "link", href: "Home.dc.html" })).toEqual({ type: "link", href: "Home.dc.html" });
    expect(post({ dc: 1, type: "link", href: "./screens/Login.html#top" })).toEqual({ type: "link", href: "screens/Login.html", at: "#top" });
    expect(post({ dc: 1, type: "link", href: "/screens/../Home.dc.html?x=1" })).toEqual({ type: "link", href: "Home.dc.html", at: "?x=1" });
    // A state that is not one is left out, and the link still goes where it says.
    expect(post({ dc: 1, type: "link", href: 'Home.dc.html?a="><b' })).toEqual({ type: "link", href: "Home.dc.html" });
    expect(post({ dc: 1, type: "link", href: "/" })).toEqual({ type: "link", href: "" });
    expect(post({ dc: 1, type: "link", href: "My Screens/Sign in.html" })).toEqual({ type: "link", href: "My Screens/Sign in.html" });
  });

  it("takes the keys Play uses, and no other", () => {
    for (const key of ["Escape", "ArrowLeft", "ArrowRight"]) expect(post({ dc: 1, type: "key", key, more: 1 })).toEqual({ type: "key", key });
    for (const key of ["Enter", "", 7, null]) expect(post({ dc: 1, type: "key", key })).toBeNull();
  });

  it("marks an https link external, and never anything else", () => {
    expect(post({ dc: 1, type: "link", href: "https://example.com/a?b=1" })).toEqual({ type: "link", external: true, href: "https://example.com/a?b=1", host: "example.com" });
    // The browser reads `\` as `/`, so this goes to good.com, and the question must say so.
    expect(post({ dc: 1, type: "link", href: "https://good.com\\@evil.com/" })).toEqual({ type: "link", external: true, href: "https://good.com/@evil.com/", host: "good.com" });
    expect(post({ dc: 1, type: "link", href: "HTTPS://Example.COM:8443/x" })).toMatchObject({ href: "https://example.com:8443/x", host: "example.com:8443" });
    expect(post({ dc: 1, type: "link", href: "https://user:pw@evil.example/" })).toBeNull();
    expect(post({ dc: 1, type: "link", href: "https://exa mple.com/" })).toBeNull();
    expect(post({ dc: 1, type: "link", href: "https:///" })).toBeNull();
    // Cutting a URL would open a different one, so a long one is dropped instead.
    expect(post({ dc: 1, type: "link", href: `https://example.com/?d=${"x".repeat(5000)}` })).toBeNull();
  });
});

describe("normalise", () => {
  it("resolves . and .. and treats / as the root", () => {
    expect(normalise("a/./b/../c.html")).toBe("a/c.html");
    expect(normalise("/")).toBe("");
    expect(normalise("")).toBe("");
    expect(normalise("/a//b")).toBe("a/b");
    expect(normalise("a b/%C3%A9.html")).toBe("a b/é.html");
    expect(normalise("a/%2e%2E")).toBe("");
  });

  it("refuses a path that climbs out of the root, however it is spelled", () => {
    for (const path of ["..", "../a", "a/../..", "%2e%2e/a", "a\\..\\..\\b", "a\0b", "%00", "%zz"]) {
      expect(normalise(path)).toBeNull();
    }
  });
});

describe("send", () => {
  it("posts to the frame's window, for any origin because the frame has none", () => {
    const postMessage = vi.fn();
    const target = { contentWindow: { postMessage } } as unknown as HTMLIFrameElement;
    send(target, { dc: 1, type: "pick", on: true });
    expect(postMessage).toHaveBeenCalledWith({ dc: 1, type: "pick", on: true }, "*");
  });

  it("does nothing for a frame with no window", () => {
    expect(() => send({ contentWindow: null } as unknown as HTMLIFrameElement, { dc: 1, type: "pick", on: false })).not.toThrow();
  });

  it("tells a frame whether the canvas follows its size reports", () => {
    const postMessage = vi.fn();
    const target = { contentWindow: { postMessage } } as unknown as HTMLIFrameElement;
    sendMode(target, true);
    sendMode(target, false);
    expect(postMessage.mock.calls).toEqual([
      [{ dc: 1, type: "mode", follow: true }, "*"],
      [{ dc: 1, type: "mode", follow: false }, "*"],
    ]);
  });
});

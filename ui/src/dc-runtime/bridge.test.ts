/**
 * The bridge as a frame runs it: started first in `<head>`, before the page's own markup and
 * before `support.js`, on jsdom's window. `start(win, post)` takes what it posts so a test reads
 * it directly (jsdom's top-level window is its own parent, and there is no one to receive).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CAP, contentHeight, start } from "./bridge";
import { MAX_HEIGHT } from "@/lib/canvas/protocol";

type FrameWindow = Omit<Window & typeof globalThis, "ResizeObserver"> & Window & { __dc?: unknown; ResizeObserver?: unknown };
const win = (globalThis as unknown as { jsdom: { window: FrameWindow } }).jsdom.window;
const doc = win.document;

const sent: Record<string, unknown>[] = [];
const post = (message: Record<string, unknown>) => void sent.push(message);
const of = (type: string) => sent.filter((m) => m.type === type);
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

let stop: () => void;
let height = 0;
const resizers: (() => void)[] = [];
/** What the bridge's ResizeObserver is watching right now. */
const observed = new Set<Element>();

beforeEach(() => {
  sent.length = 0;
  height = 640;
  resizers.length = 0;
  observed.clear();
  delete win.__dc;
  doc.head.innerHTML = "";
  doc.body.innerHTML = "";
  Object.defineProperty(doc.documentElement, "offsetHeight", { configurable: true, get: () => height });
  win.ResizeObserver = class {
    constructor(callback: () => void) {
      resizers.push(callback);
    }
    observe(target: Element) {
      observed.add(target);
    }
    unobserve(target: Element) {
      observed.delete(target);
    }
    disconnect() {
      observed.clear();
    }
  };
});

afterEach(() => {
  stop?.();
  delete win.ResizeObserver;
  delete (doc.documentElement as { offsetHeight?: number }).offsetHeight;
  vi.useRealTimers();
});

/** A message from the parent (which, in jsdom's top-level window, is the window itself). */
function fromParent(data: unknown, source: Window | null = win.parent) {
  win.dispatchEvent(new win.MessageEvent("message", { data, source }));
}

/** Another window, which the page may post as. */
function stranger(): Window {
  const iframe = doc.createElement("iframe");
  doc.body.appendChild(iframe);
  return iframe.contentWindow!;
}

describe("the bridge's reports", () => {
  it("test_bridge_reports_size_and_errors", async () => {
    stop = start(win, post);
    // Before the page has loaded, its height is already reported, and again when it changes.
    expect(of("size")).toEqual([{ dc: 1, type: "size", height: 640 }]);
    height = 900;
    resizers.forEach((fire) => fire());
    expect(of("size").at(-1)).toEqual({ dc: 1, type: "size", height: 900 });
    // The same height twice is one message.
    const before = of("size").length;
    resizers.forEach((fire) => fire());
    expect(of("size")).toHaveLength(before);

    // A script error, and a promise nobody caught.
    win.dispatchEvent(new win.ErrorEvent("error", { message: "boom is not defined", lineno: 7 }));
    win.dispatchEvent(Object.assign(new win.Event("unhandledrejection"), { reason: new TypeError("nope") }));
    await tick();
    expect(of("error")).toHaveLength(2);
    expect(of("error")).toEqual(
      expect.arrayContaining([
        { dc: 1, type: "error", kind: "script", message: "boom is not defined (line 7)" },
        { dc: 1, type: "error", kind: "script", message: "TypeError: nope" },
      ]),
    );

    // A runtime error, announced by the runtime as `dc:error`.
    win.dispatchEvent(new win.CustomEvent("dc:error", { detail: { kind: "hole", message: "titel is not defined" } }));
    expect(of("error").at(-1)).toEqual({ dc: 1, type: "error", kind: "hole", message: "titel is not defined" });

    // A picture and a stylesheet that did not load.
    const img = doc.createElement("img");
    img.setAttribute("src", "missing.png");
    doc.body.appendChild(img);
    img.dispatchEvent(new win.Event("error"));
    const link = doc.createElement("link");
    link.setAttribute("href", "theme.css");
    doc.head.appendChild(link);
    link.dispatchEvent(new win.Event("error"));
    expect(of("error").slice(-2)).toEqual([
      { dc: 1, type: "error", kind: "asset", message: "img failed to load: missing.png" },
      { dc: 1, type: "error", kind: "asset", message: "link failed to load: theme.css" },
    ]);
  });

  it("reports one error once, and a logic error the runtime already reported not twice", async () => {
    stop = start(win, post);
    const announce = () => win.dispatchEvent(new win.CustomEvent("dc:error", { detail: { kind: "import", message: "<dc-import name=\"Card\">: 404" } }));
    announce();
    announce();
    // A syntax error in a component's logic reaches the window too, with the text the runtime then wraps.
    win.dispatchEvent(new win.ErrorEvent("error", { message: "SyntaxError: Unexpected token ')'" }));
    win.dispatchEvent(
      new win.CustomEvent("dc:error", { detail: { kind: "script", message: "Home: the component's script didn't run: SyntaxError: Unexpected token ')'" } }),
    );
    await tick();
    expect(of("error").map((m) => m.kind)).toEqual(["import", "script"]);
    // The same script error twice from the page is also one.
    for (let i = 0; i < 2; i++) win.dispatchEvent(new win.ErrorEvent("error", { message: "again" }));
    await tick();
    expect(of("error")).toHaveLength(3);
  });

  it("sweeps __dc.errors that were there when it started", () => {
    win.__dc = { errors: [{ kind: "props", message: "data-props: bad" }], setProps() {} };
    stop = start(win, post);
    expect(of("error")).toEqual([{ dc: 1, type: "error", kind: "props", message: "data-props: bad" }]);
  });
});

/** A body whose children's bottoms are `bottoms` (px from the top of the page), as a browser would lay them out. */
function page(bottoms: number[], bodyStyle = "margin: 8px") {
  doc.body.setAttribute("style", bodyStyle);
  doc.body.innerHTML = bottoms.map(() => "<div></div>").join("");
  doc.body.querySelectorAll("div").forEach((div, i) => {
    div.getBoundingClientRect = () => ({ bottom: bottoms[i] }) as DOMRect;
  });
}

describe("contentHeight", () => {
  afterEach(() => doc.body.removeAttribute("style"));

  it("measures the content, not the viewport the frame happens to have", () => {
    // `body{min-height:100vh}` in a 900px frame: the body and <html> are as tall as the viewport.
    page([300], "margin: 8px; padding-bottom: 12px; min-height: 100vh");
    doc.body.getBoundingClientRect = () => ({ bottom: 916 }) as DOMRect;
    Object.defineProperty(doc.documentElement, "offsetHeight", { configurable: true, get: () => 916 });
    Object.defineProperty(doc.body, "scrollHeight", { configurable: true, get: () => 900 });
    // The content's bottom, and the body's own bottom padding and margin.
    expect(contentHeight(win)).toBe(300 + 12 + 8);
    delete (doc.body as { scrollHeight?: number }).scrollHeight;
  });

  it("shrinks when the content does, and skips what is not in the flow", () => {
    page([500, 320]);
    expect(contentHeight(win)).toBe(500 + 8);
    page([320]);
    expect(contentHeight(win)).toBe(320 + 8);

    page([320, 9000, 9000, 9000]);
    const kids = doc.body.querySelectorAll("div");
    kids[1].setAttribute("style", "position: fixed");
    kids[2].setAttribute("style", "display: none");
    kids[3].remove();
    doc.body.insertAdjacentHTML("beforeend", "<script></script><style></style>");
    expect(contentHeight(win)).toBe(320 + 8);
    // An absolutely positioned child still counts.
    kids[1].setAttribute("style", "position: absolute");
    expect(contentHeight(win)).toBe(9000 + 8);
  });

  it("counts the page's own scroll", () => {
    page([300]);
    Object.defineProperty(win, "scrollY", { configurable: true, value: 40 });
    expect(contentHeight(win)).toBe(300 + 40 + 8);
    delete (win as { scrollY?: number }).scrollY;
  });

  it("falls back to the old measure for a body with nothing to measure", () => {
    doc.body.innerHTML = "<script></script>";
    Object.defineProperty(doc.documentElement, "offsetHeight", { configurable: true, get: () => 123.4 });
    expect(contentHeight(win)).toBe(124);
  });

  it("does not ratchet: reporting, resizing the frame to the report and reporting again settles", () => {
    stop = start(win, post);
    // A page with `body{min-height:100vh; margin:8px}`: its body, and so <html>, is the frame's height + 16.
    let frame = 400;
    page([300], "margin: 8px; min-height: 100vh");
    Object.defineProperty(doc.documentElement, "offsetHeight", { configurable: true, get: () => frame + 16 });
    const reports: number[] = [];
    for (let round = 0; round < 6; round++) {
      resizers.forEach((fire) => fire());
      const last = of("size").at(-1)!.height as number;
      reports.push(last);
      frame = last; // the canvas resizes the frame to what it was told
    }
    expect(new Set(reports).size).toBe(1);
    expect(reports[0]).toBe(300 + 8);
    // Content shrinks: the next report is smaller, and the frame follows.
    page([150], "margin: 8px; min-height: 100vh");
    resizers.forEach((fire) => fire());
    expect(of("size").at(-1)!.height).toBe(158);
  });

  // The numbers below are Chromium's own: `documentElement.scrollHeight` of each page in a frame
  // far shorter than it, measured while this was written (the canvas smoke test checks it live).
  it("counts the last child's bottom margin, collapsed with the body's as the browser lays it out", () => {
    // A page ending in a <p>: its margin is below its border box, and still the page's.
    page([300], "margin: 0");
    doc.body.querySelector("div")!.setAttribute("style", "margin-bottom: 40px");
    expect(contentHeight(win)).toBe(340);
    // Touching the body's own margin, the two collapse into the larger (8 and 40 make 40, not 48)…
    doc.body.setAttribute("style", "margin: 8px");
    expect(contentHeight(win)).toBe(340);
    doc.body.setAttribute("style", "margin: 50px");
    expect(contentHeight(win)).toBe(350);
    // …and a negative one takes away from it.
    doc.body.setAttribute("style", "margin: 8px");
    doc.body.querySelector("div")!.setAttribute("style", "margin-bottom: -10px");
    expect(contentHeight(win)).toBe(298);
    // Bottom padding sits between them: then each counts in full.
    doc.body.querySelector("div")!.setAttribute("style", "margin-bottom: 40px");
    doc.body.setAttribute("style", "margin: 8px; padding-bottom: 10px");
    expect(contentHeight(win)).toBe(300 + 40 + 10 + 8);
    // A flex body is a formatting context of its own: nothing collapses through it.
    doc.body.setAttribute("style", "margin: 8px; display: flex");
    expect(contentHeight(win)).toBe(300 + 40 + 8);
  });

  it("follows a margin out through the last children it collapses through", () => {
    // <body> › <div> › <section> › <p style="margin-bottom: 40px">, all ending at 300: the shape
    // of every .dc.html page (<body> › the runtime's root <div> › the component).
    page([300], "margin: 0");
    const outer = doc.body.querySelector("div")!;
    outer.innerHTML = `<section><p style="margin-bottom: 40px">last</p></section><script></script>`;
    for (const element of [outer.querySelector("section")!, outer.querySelector("p")!]) {
      element.getBoundingClientRect = () => ({ bottom: 300 }) as DOMRect;
    }
    expect(contentHeight(win)).toBe(340);
    // Bottom padding on the way stops it: the margin stays inside that box.
    outer.querySelector("section")!.setAttribute("style", "padding-bottom: 0.5px");
    expect(contentHeight(win)).toBe(300);
    outer.querySelector("section")!.removeAttribute("style");
    // So does a child that does not end where its parent does (a set height, trailing text).
    outer.querySelector("p")!.getBoundingClientRect = () => ({ bottom: 280 }) as DOMRect;
    expect(contentHeight(win)).toBe(300);
  });

  it("watches the body's children, so a block hidden inside a min-height:100vh body still reports", async () => {
    page([100, 500], "margin: 0; min-height: 100vh");
    stop = start(win, post);
    const [top, block] = Array.from(doc.body.querySelectorAll("div"));
    expect(observed).toContain(doc.documentElement);
    expect(observed).toContain(doc.body);
    expect(observed).toContain(top);
    expect(observed).toContain(block);
    expect(of("size").at(-1)).toEqual({ dc: 1, type: "size", height: 500 });

    // A child added later is watched too; one taken away is not, and the height is measured again
    // at once, since nothing still watched changes size when it goes.
    const added = doc.createElement("div");
    added.getBoundingClientRect = () => ({ bottom: 700 }) as DOMRect;
    doc.body.appendChild(added);
    await tick();
    expect(observed).toContain(added);
    expect(of("size").at(-1)!.height).toBe(700);
    added.remove();
    block.remove();
    await tick();
    expect(observed).not.toContain(added);
    expect(observed).not.toContain(block);
    expect(of("size").at(-1)!.height).toBe(100);
    // A script or style the page adds is not content.
    doc.body.appendChild(doc.createElement("script"));
    await tick();
    expect(Array.from(observed).some((element) => element.localName === "script")).toBe(false);
  });

  it("says nothing about its size while support.js has the template cloaked", () => {
    doc.head.innerHTML = `<style data-dc-cloak="">x-dc{display:none!important}</style>`;
    stop = start(win, post);
    resizers.forEach((fire) => fire());
    expect(of("size")).toEqual([]);
    doc.head.innerHTML = "";
    resizers.forEach((fire) => fire());
    expect(of("size")).toEqual([{ dc: 1, type: "size", height: 640 }]);
  });
});

describe("what a frame reports as the parent sizes it", () => {
  let viewport = 900;
  let original: PropertyDescriptor | undefined;
  /** Where the page's content ends at a given viewport, and where it ended when the observer last ran. */
  let bottom: (viewport: number) => number = () => 0;
  let seen: number | null = null;
  beforeEach(() => {
    viewport = 900;
    seen = null;
    original = Object.getOwnPropertyDescriptor(win, "innerHeight");
    Object.defineProperty(win, "innerHeight", { configurable: true, get: () => viewport });
  });
  afterEach(() => {
    if (original) Object.defineProperty(win, "innerHeight", original);
    else delete (win as { innerHeight?: number }).innerHeight;
  });

  /** A body whose content ends at `end(viewport)`: a page with 100vh in it, or a plain one. */
  const content = (end: (viewport: number) => number, bodyStyle = "margin: 0") => {
    page([0], bodyStyle);
    bottom = end;
    doc.body.querySelector("div")!.getBoundingClientRect = () => ({ bottom: bottom(viewport) }) as DOMRect;
  };
  const heights = () => of("size").map((m) => m.height as number);
  const mode = (follow: boolean, source?: Window) => fromParent({ dc: 1, type: "mode", follow }, source);
  /**
   * Chromium's rendering step, honestly: the ResizeObserver fires only when an element it watches
   * changed size since it last fired. A plain page's elements keep their size when only the
   * viewport moves, so it does not fire for that.
   */
  const layout = () => {
    const now = bottom(viewport);
    if (now === seen) return;
    seen = now;
    resizers.forEach((fire) => fire());
  };
  /** The frame resized: `resize` on the window, then the observer if any element changed size. */
  const resize = (to: number) => {
    viewport = to;
    win.dispatchEvent(new win.Event("resize"));
    layout();
  };
  /** The bridge starts, and the observer delivers its first observation, as it does once observing. */
  const begin = () => {
    stop = start(win, post);
    layout();
  };
  /** Another measure with nothing new: the page's `load`, an import arriving. */
  const remeasure = () => resizers.forEach((fire) => fire());
  /** The canvas following a page frame: sized to each report, and nothing else. */
  const followed = (rounds = 8) => {
    for (let round = 0; round < rounds; round++) resize(heights().at(-1)!);
  };

  it("reports every height of a frame the parent resizes and does not follow, which is the default", () => {
    // A `min-height: 100vh` screen under the body's 8px margin: the frame's height + 16. Guarded
    // as if followed, it said nothing after 900 while Chromium's scrollHeight was 1200.
    content((v) => 8 + v, "margin: 8px");
    begin();
    resize(600);
    resize(1200);
    expect(heights()).toEqual([916, 616, 1216]);
    // Turned on and off again: the same.
    mode(true);
    mode(false);
    resize(700);
    expect(heights()).toEqual([916, 616, 1216, 716]);
  });

  it("reports a followed plain page's growth at rest, though no element changed size at the follow", () => {
    // In Chromium a page that does not depend on its viewport fires no ResizeObserver when the
    // frame is sized to it, so the viewport was stale at the next measure, and 200px more content
    // read as a page bound to its viewport: [500], with 700 of content, for good.
    let extra = 0;
    content(() => 500 + extra);
    begin();
    mode(true);
    followed();
    expect(heights()).toEqual([500]);
    extra = 200;
    layout();
    followed();
    expect(heights()).toEqual([500, 700]);
    extra = 50;
    layout();
    followed();
    expect(heights()).toEqual([500, 700, 550]);
  });

  it("does not hold a page for content that grew in the same frame as one follow", () => {
    let extra = 0;
    content(() => 500 + extra);
    begin();
    mode(true);
    extra = 200; // a late image, in the frame the canvas sizes the page to 500
    resize(500);
    followed();
    expect(heights()).toEqual([500, 700]);
    extra = 300;
    layout();
    followed();
    expect(heights()).toEqual([500, 700, 800]);
  });

  it("measures an image as it lands, so images landing as the canvas follows do not read as a bound page", () => {
    // Six late images in Chromium: two landed on follows in a row in 12 runs of 100, and the
    // page was held short of its content for good. A landed image's `load` is measured at once.
    let images = 0;
    content(() => 60 + 100 * images);
    begin();
    mode(true);
    for (let i = 0; i < 3; i++) {
      const last = heights().at(-1)!;
      images++;
      doc.body.querySelector("div")!.dispatchEvent(new win.Event("load")); // does not bubble
      resize(last); // the canvas sizes the frame to the report before this image
    }
    followed();
    expect(heights()).toEqual([60, 160, 260, 360]);
  });

  it("holds a followed page that grows with its frame after two follows, at any multiple, and keeps it held", () => {
    // Two `min-height: 100vh` sections under `body{margin:0}`: twice the frame. In Chromium,
    // followed, it went 1800, 3600, 7200, 12000 and stuck at the canvas's cap. Now one step more
    // than the first report, then rest.
    let extra = 0;
    content((v) => 2 * v + extra);
    begin();
    mode(true);
    followed();
    expect(heights()).toEqual([1800, 3600]);
    // A late image, a font swap, a carousel: the content moves while the frame does not. Every one
    // is still taller than the frame, and none may start the climb again.
    for (const step of [50, -20, 400]) {
      extra = step;
      layout();
      followed();
    }
    remeasure();
    expect(heights()).toEqual([1800, 3600]);
    // Until the viewport is set to anything but our own report: then the page's height there is news.
    resize(600);
    expect(heights()).toEqual([1800, 3600, 1200 + 400]);
  });

  it("says once that a page grows with its frame, as it holds it, so the canvas keeps no height from it", () => {
    // The canvas saves a page frame's height, and the next time the canvas opens, the frame starts
    // at it: a bound page's held height was the next open's viewport, and it climbed every open.
    content((v) => 2 * v);
    begin();
    mode(true);
    followed();
    expect(heights()).toEqual([1800, 3600]);
    expect(of("bound")).toEqual([{ dc: 1, type: "bound" }]);
    followed();
    remeasure();
    expect(of("bound")).toHaveLength(1);
  });

  it("counts the canvas sizing the frame to its cap, after a report past it, as a follow", () => {
    // Four 100vh sections: 3600 at 900, then 14400, which the canvas can only follow to its cap.
    // That was no follow (the viewport was not our report), so the page was never found bound,
    // and sat at the cap on every open.
    expect(CAP).toBe(MAX_HEIGHT);
    content((v) => 4 * v);
    begin();
    mode(true);
    const capped = (rounds = 8) => {
      for (let round = 0; round < rounds; round++) resize(Math.min(CAP, heights().at(-1)!));
    };
    capped();
    expect(heights()).toEqual([3600, 14400]);
    expect(of("bound")).toEqual([{ dc: 1, type: "bound" }]);
  });

  it("does not call a page taller than the cap bound when it does not grow with its frame", () => {
    content(() => 8000);
    begin();
    mode(true);
    for (let round = 0; round < 8; round++) resize(Math.min(CAP, heights().at(-1)!));
    expect(heights()).toEqual([8000]);
    expect(of("bound")).toEqual([]);
  });

  it("does not call a page that grows on its own bound", () => {
    let images = 0;
    content(() => 60 + 100 * images);
    begin();
    mode(true);
    for (let i = 0; i < 3; i++) {
      const last = heights().at(-1)!;
      images++;
      doc.body.querySelector("div")!.dispatchEvent(new win.Event("load"));
      resize(last);
    }
    followed();
    expect(of("bound")).toEqual([]);
    // Nor a frame the canvas does not follow, whatever its page does.
    sent.length = 0;
    mode(false);
    content((v) => 2 * v);
    for (const to of [900, 1800, 3600]) resize(to);
    expect(of("bound")).toEqual([]);
  });

  it("holds a screen one viewport tall the same way, and a small shrink does not grow it", () => {
    // In Chromium, followed, this climbed 30px a round to 9930 in two and a half seconds.
    let extra = 100;
    content((v) => 8 + v + extra, "margin: 8px");
    begin();
    mode(true);
    followed();
    expect(heights()).toEqual([1016, 1132]);
    // 50px less content is still taller than the frame (the frame + 66): nothing larger is reported.
    extra = 50;
    layout();
    followed();
    expect(heights()).toEqual([1016, 1132]);
  });

  it("reports a held page's shrink, and lets go once a follow finds it fits", () => {
    // A 100vh hero over 300px: held. Then the hero is hidden, and later 200px more arrives.
    let hero = true;
    let more = 0;
    content((v) => (hero ? v : 0) + 300 + more);
    begin();
    mode(true);
    followed();
    expect(heights()).toEqual([1200, 1500]);
    hero = false;
    layout();
    followed();
    expect(heights()).toEqual([1200, 1500, 300]);
    more = 200;
    layout();
    followed();
    expect(heights()).toEqual([1200, 1500, 300, 500]);
  });

  it("starts the judgment afresh on every mode message", () => {
    content((v) => 2 * v);
    begin();
    mode(true);
    followed();
    expect(heights()).toEqual([1800, 3600]);
    // The frame sits at our report and the page is taller: that counts as one overshoot, so the
    // page is held again one step on.
    mode(true);
    followed();
    expect(heights()).toEqual([1800, 3600, 7200]);
  });

  /** A canvas that applies late: by the time it sizes the frame to a report, the page has drawn `frames` more frames. */
  const lateRound = (animate: () => void, frames = 3) => {
    const target = heights().at(-1)!;
    for (let k = 0; k < frames; k++) {
      animate();
      layout();
    }
    resize(target);
  };

  it("holds an animating bound page below the cap when the canvas applies late", () => {
    // Twice.html plus a CSS height animation. In Chromium, under a parent applying on its next
    // frame, every report was outrun by the next before the follow landed: no follow ever matched,
    // and the frame climbed to the cap, then posted about 120 sizes a second.
    let tick = 0;
    content((v) => 2 * v + ((tick * 37) % 120));
    begin();
    mode(true);
    for (let round = 0; round < 20; round++) lateRound(() => tick++);
    const settled = heights().length;
    expect(Math.max(...heights())).toBeLessThan(6000);
    expect(settled).toBeLessThanOrEqual(4);
    for (let round = 0; round < 20; round++) lateRound(() => tick++);
    expect(heights().length).toBe(settled);
  });

  it("sends an animating page's changes at most once per round trip", () => {
    // Not bound: its own animation, 0 to 119px, every frame.
    let tick = 0;
    content(() => 500 + ((tick * 37) % 120));
    begin();
    mode(true);
    const start = heights().length;
    for (let round = 0; round < 20; round++) lateRound(() => tick++);
    expect(heights().length - start).toBeGreaterThan(0);
    expect(heights().length - start).toBeLessThanOrEqual(20);
  });

  it("counts a follow that zoom rounds a pixel short as a follow", () => {
    // At some zooms the frame sized to 1800 has an innerHeight of 1799.
    Object.defineProperty(win, "innerHeight", { configurable: true, get: () => viewport - 1 });
    content((v) => 2 * (v - 1));
    begin();
    mode(true);
    followed();
    expect(heights()).toEqual([1798, 3594]);
  });

  it("sends what changed while it waited once the canvas has not followed in 500ms", () => {
    vi.useFakeTimers();
    let extra = 0;
    content(() => 500 + extra);
    begin();
    mode(true);
    extra = 100;
    layout();
    extra = 150;
    layout();
    extra = 200;
    layout();
    expect(heights()).toEqual([500, 600]);
    vi.advanceTimersByTime(500);
    expect(heights()).toEqual([500, 600, 700]);
  });

  it("takes the mode from the parent only: a page cannot switch the guard on, or off", () => {
    content((v) => 2 * v);
    begin();
    mode(true, stranger());
    followed(2);
    expect(heights()).toEqual([1800, 3600, 7200]);
  });

  describe("the page's width", () => {
    let pageWidth = 1440;
    beforeEach(() => {
      pageWidth = 1440;
      Object.defineProperty(doc.documentElement, "scrollWidth", { configurable: true, get: () => pageWidth });
    });
    afterEach(() => {
      delete (doc.documentElement as { scrollWidth?: number }).scrollWidth;
    });
    const widths = () => of("size").map((m) => m.width);

    it("rides on each size, and a width that moves is reported though the height did not", () => {
      content(() => 900);
      begin();
      expect(of("size")).toEqual([{ dc: 1, type: "size", height: 900, width: 1440 }]);
      // A stylesheet lands and lays the page out wider: same height, and still news.
      pageWidth = 1536;
      remeasure();
      expect(widths()).toEqual([1440, 1536]);
      // Narrower again is news too: the canvas widens to the latest width, not the widest (M4).
      // Within a rounding is not.
      pageWidth = 1400;
      remeasure();
      pageWidth = 1401;
      remeasure();
      expect(widths()).toEqual([1440, 1536, 1400]);
      // The same in a followed frame.
      mode(true);
      pageWidth = 1600;
      remeasure();
      expect(widths().at(-1)).toBe(1600);
    });

    it("says nothing of a width alone once the frame has been widened", () => {
      let frameWidth = 1440;
      const original = Object.getOwnPropertyDescriptor(win, "innerWidth");
      Object.defineProperty(win, "innerWidth", { configurable: true, get: () => frameWidth });
      try {
        content(() => 900);
        pageWidth = 1536;
        begin();
        expect(widths()).toEqual([1536]);
        // The canvas widens the frame to the page, which it does once.
        frameWidth = 1536;
        win.dispatchEvent(new win.Event("resize"));
        pageWidth = 1700;
        remeasure();
        expect(widths()).toEqual([1536]);
        // A height still goes, with the width it has now.
        content(() => 1200);
        remeasure();
        expect(of("size").at(-1)).toEqual({ dc: 1, type: "size", height: 1200, width: 1700 });
      } finally {
        if (original) Object.defineProperty(win, "innerWidth", original);
        else delete (win as { innerWidth?: number }).innerWidth;
      }
    });

    it("a followed page that reflows shorter as it is widened once is followed, not bound", () => {
      // The talk-next page: 1536 of content in a 1440 frame. The canvas widens the frame to 1536
      // (a `resize` with the same viewport height), the page reflows 50px shorter, and the
      // canvas follows it there.
      let end = 900;
      content(() => end);
      pageWidth = 1536;
      begin();
      mode(true);
      followed();
      expect(heights()).toEqual([900]);
      end = 850;
      win.dispatchEvent(new win.Event("resize"));
      layout();
      followed();
      expect(heights()).toEqual([900, 850]);
      expect(of("bound")).toEqual([]);
      // A 100vw page: its width is the frame's, whatever the frame's height does.
      expect(new Set(widths())).toEqual(new Set([1536]));
    });
  });
});

describe("links", () => {
  const click = (element: Element, init: MouseEventInit = {}) => {
    const event = new win.MouseEvent("click", { bubbles: true, cancelable: true, ...init });
    element.dispatchEvent(event);
    return event;
  };
  const anchor = (href: string, inner = "<span>go</span>") => {
    doc.body.innerHTML = `<a href="${href}">${inner}</a>`;
    return doc.body.querySelector("a")!;
  };

  it("test_bridge_turns_relative_link_clicks_into_messages", () => {
    stop = start(win, post);
    const a = anchor("Settings.dc.html");
    // The click lands on a child; the link is found from there.
    const event = click(a.querySelector("span")!);
    expect(event.defaultPrevented).toBe(true);
    expect(of("link")).toEqual([{ dc: 1, type: "link", href: "Settings.dc.html" }]);

    click(anchor("./screens/Login.html#top"));
    expect(of("link").at(-1)).toEqual({ dc: 1, type: "link", href: "./screens/Login.html#top" });
  });

  it("sends https links and keeps the frame from following them", () => {
    stop = start(win, post);
    const event = click(anchor("https://example.com/docs"));
    expect(event.defaultPrevented).toBe(true);
    expect(of("link")).toEqual([{ dc: 1, type: "link", href: "https://example.com/docs" }]);
  });

  it("keeps the frame still for an SVG link and an image map area, and reports them like any other", () => {
    stop = start(win, post);
    const SVG = "http://www.w3.org/2000/svg";
    doc.body.innerHTML = "";
    const svg = doc.createElementNS(SVG, "svg");
    const a = doc.createElementNS(SVG, "a");
    a.setAttribute("href", "Next.dc.html");
    const circle = doc.createElementNS(SVG, "circle");
    a.appendChild(circle);
    svg.appendChild(a);
    doc.body.appendChild(svg);
    expect(click(circle).defaultPrevented).toBe(true);
    expect(of("link")).toEqual([{ dc: 1, type: "link", href: "Next.dc.html" }]);

    // The older spelling.
    const old = doc.createElementNS(SVG, "a");
    old.setAttributeNS("http://www.w3.org/1999/xlink", "xlink:href", "https://example.com/");
    const rect = doc.createElementNS(SVG, "rect");
    old.appendChild(rect);
    svg.appendChild(old);
    expect(click(rect).defaultPrevented).toBe(true);
    expect(of("link").at(-1)).toEqual({ dc: 1, type: "link", href: "https://example.com/" });

    doc.body.innerHTML = `<map><area href="javascript:void(0)" shape="rect" coords="0,0,9,9"><area href="Map.html"></map>`;
    const areas = doc.querySelectorAll("area");
    expect(click(areas[0]).defaultPrevented).toBe(true);
    expect(click(areas[1]).defaultPrevented).toBe(true);
    expect(of("link").at(-1)).toEqual({ dc: 1, type: "link", href: "Map.html" });
    expect(of("link")).toHaveLength(3);
  });

  it("leaves a #id link to the page", () => {
    stop = start(win, post);
    const event = click(anchor("#pricing"));
    expect(event.defaultPrevented).toBe(false);
    expect(of("link")).toEqual([]);
  });

  it("keeps the frame where it is for any other link, and says nothing", () => {
    stop = start(win, post);
    for (const href of ["http://example.com/", "javascript:void(0)", "mailto:a@b.c", "photo.png"]) {
      expect(click(anchor(href)).defaultPrevented).toBe(true);
    }
    expect(of("link")).toEqual([]);
  });

  it("sends a link inside the canvas as a path from the canvas's root", () => {
    win.history.replaceState(null, "", "/api/canvas/frame/slug.abc123/screens/Login.html");
    stop = start(win, post);
    click(anchor("../Home.dc.html"));
    click(anchor("Other.html?x=1"));
    // Out of the ticket's folder, or from the origin's root: left as written, for the parent to refuse or read as the root.
    click(anchor("../../../x.html"));
    click(anchor("/Top.html"));
    expect(of("link").map((m) => m.href)).toEqual(["Home.dc.html", "screens/Other.html?x=1", "../../../x.html", "/Top.html"]);
    // The state it opens the screen in goes with it; the frame's own address does not.
    win.history.replaceState(null, "", "/api/canvas/frame/slug.abc123/Login.html?v=9");
    click(anchor("Inbox.dc.html?status=rejected&n=2#history"));
    click(anchor("Inbox.dc.html"));
    expect(of("link").slice(-2).map((m) => m.href)).toEqual(["Inbox.dc.html?status=rejected&n=2#history", "Inbox.dc.html"]);
    win.history.replaceState(null, "", "/");
  });
});

describe("while it is played", () => {
  const key = (name: string, target: Element = doc.body, init: KeyboardEventInit = {}) => {
    const event = new win.KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true, ...init });
    target.dispatchEvent(event);
    return event;
  };
  const hinted = () => !!doc.querySelector("style[data-dc-hints]");

  it("hands Escape and the arrows to Play, which a click inside the page takes the keyboard from", () => {
    stop = start(win, post);
    key("Escape");
    expect(of("key")).toEqual([]); // on the board nothing is played
    fromParent({ dc: 1, type: "play", on: true, hints: false });
    for (const name of ["Escape", "ArrowLeft", "ArrowRight", "a", "Enter"]) key(name);
    expect(of("key").map((m) => m.key)).toEqual(["Escape", "ArrowLeft", "ArrowRight"]);
  });

  it("leaves a key the page uses to the page", () => {
    doc.body.innerHTML = '<input><div id="own"></div><div contenteditable="true" id="edit"></div>';
    stop = start(win, post);
    fromParent({ dc: 1, type: "play", on: true, hints: false });
    doc.getElementById("own")!.addEventListener("keydown", (event) => event.preventDefault());
    key("ArrowLeft", doc.querySelector("input")!);
    key("ArrowLeft", doc.getElementById("edit")!);
    key("Escape", doc.getElementById("own")!);
    key("ArrowLeft", doc.body, { metaKey: true });
    expect(of("key")).toEqual([]);
    // Escape leaves Play from a field too: it does nothing there.
    key("Escape", doc.querySelector("input")!);
    expect(of("key").map((m) => m.key)).toEqual(["Escape"]);
  });

  it("outlines the links while asked to, and only then", () => {
    stop = start(win, post);
    fromParent({ dc: 1, type: "play", on: true, hints: true });
    expect(hinted()).toBe(true);
    fromParent({ dc: 1, type: "play", on: true, hints: false });
    expect(hinted()).toBe(false);
    fromParent({ dc: 1, type: "play", on: true, hints: true }, stranger());
    expect(hinted()).toBe(false);
  });

  it("does not outline a link to the screen it is on, which leads nowhere", () => {
    win.history.replaceState(null, "", "/api/canvas/frame/T/My%20tasks.dc.html?v=1");
    doc.body.innerHTML = `<a id="self" href="My tasks.dc.html">On</a><a id="state" href="My tasks.dc.html?tab=done">Done</a><a id="next" href="b.dc.html">Next</a>`;
    stop = start(win, post);
    fromParent({ dc: 1, type: "play", on: true, hints: true });
    const [, picked] = /^(.*?)\{/.exec(doc.querySelector("style[data-dc-hints]")!.textContent!)!;
    expect([...doc.querySelectorAll(picked)].map((one) => one.id)).toEqual(["state", "next"]);
    win.history.replaceState(null, "", "/");
  });

  it("shows the links for a moment when a click lands on nothing", () => {
    vi.useFakeTimers();
    doc.body.innerHTML = '<p id="words">text</p><button id="b"><span>go</span></button><a href="x.html" id="a">x</a>';
    stop = start(win, post);
    doc.getElementById("words")!.click();
    expect(hinted()).toBe(false); // not played
    fromParent({ dc: 1, type: "play", on: true, hints: false });
    doc.querySelector<HTMLElement>("#b span")!.click();
    doc.getElementById("a")!.click();
    expect(hinted()).toBe(false);
    doc.getElementById("words")!.click();
    expect(hinted()).toBe(true);
    vi.advanceTimersByTime(1000);
    expect(hinted()).toBe(false);
  });
});

describe("pick mode", () => {
  const click = (element: Element) => {
    const event = new win.MouseEvent("click", { bubbles: true, cancelable: true });
    element.dispatchEvent(event);
    return event;
  };

  it("does nothing until the parent turns it on", () => {
    stop = start(win, post);
    doc.body.innerHTML = `<button id="go">Go</button>`;
    const handler = vi.fn();
    doc.body.addEventListener("click", handler);
    click(doc.getElementById("go")!);
    expect(of("pick")).toEqual([]);
    expect(handler).toHaveBeenCalledOnce();
  });

  it("picks an element, and keeps the page's own handlers from running", () => {
    stop = start(win, post);
    doc.body.innerHTML = `<main><section><button id="go" class="x">  Sign   in\n now </button></section></main>`;
    const button = doc.getElementById("go")!;
    const handler = vi.fn();
    button.addEventListener("click", handler);
    doc.body.addEventListener("click", handler);

    fromParent({ dc: 1, type: "pick", on: true });
    const event = click(button);
    expect(event.defaultPrevented).toBe(true);
    expect(handler).not.toHaveBeenCalled();
    expect(of("pick")).toEqual([{ dc: 1, type: "pick", selector: "#go", text: "Sign in now", tag: "button", rect: { x: 0, y: 0, w: 0, h: 0 } }]);

    // Off again: clicks are the page's.
    fromParent({ dc: 1, type: "pick", on: false });
    click(button);
    expect(handler).toHaveBeenCalledTimes(2);
    expect(of("pick")).toHaveLength(1);
  });

  it("does not follow a link while picking", () => {
    stop = start(win, post);
    doc.body.innerHTML = `<a href="Other.dc.html">to other</a>`;
    fromParent({ dc: 1, type: "pick", on: true });
    expect(click(doc.querySelector("a")!).defaultPrevented).toBe(true);
    expect(of("link")).toEqual([]);
    expect(of("pick")).toHaveLength(1);
  });

  it("gives a short, stable selector: an id if there is one, else a tag path", () => {
    stop = start(win, post);
    doc.body.innerHTML = `<div id="app"><ul><li>a</li><li><b>two</b></li></ul><p>x</p></div>`;
    fromParent({ dc: 1, type: "pick", on: true });
    click(doc.querySelector("b")!);
    click(doc.querySelector("p")!);
    click(doc.body);
    expect(of("pick").map((m) => m.selector)).toEqual(["#app > ul > li:nth-of-type(2) > b", "#app > p", "body"]);

    doc.body.innerHTML = `<i><i><i><i><i><i><i><i><em>deep</em></i></i></i></i></i></i></i></i>`;
    click(doc.querySelector("em")!);
    const deep = of("pick").at(-1)!.selector as string;
    expect(deep.split(" > ").length).toBeLessThanOrEqual(6);
    expect(deep.endsWith("em")).toBe(true);
  });

  it("outlines what is under the pointer without moving anything, and puts the page's own style back", () => {
    stop = start(win, post);
    doc.body.innerHTML = `<div id="a" style="outline: 1px dotted red">a</div><div id="b">b</div>`;
    const a = doc.getElementById("a")!;
    const b = doc.getElementById("b")!;
    fromParent({ dc: 1, type: "pick", on: true });
    a.dispatchEvent(new win.MouseEvent("mouseover", { bubbles: true }));
    expect(a.style.getPropertyValue("outline")).toContain("solid");
    expect(a.style.getPropertyPriority("outline")).toBe("important");
    b.dispatchEvent(new win.MouseEvent("mouseover", { bubbles: true }));
    expect(a.style.getPropertyValue("outline")).toBe("1px dotted red");
    expect(a.style.getPropertyPriority("outline")).toBe("");
    expect(a.style.getPropertyValue("outline-offset")).toBe("");
    expect(b.style.getPropertyValue("outline")).toContain("solid");
    fromParent({ dc: 1, type: "pick", on: false });
    expect(b.hasAttribute("style") && b.getAttribute("style")).toBeFalsy();
  });

  it("ignores a pick request the page posted to itself", () => {
    stop = start(win, post);
    doc.body.innerHTML = `<button id="go">Go</button>`;
    fromParent({ dc: 1, type: "pick", on: true }, stranger());
    click(doc.getElementById("go")!);
    expect(of("pick")).toEqual([]);
  });
});

describe("props", () => {
  it("hands props to __dc.setProps", () => {
    const setProps = vi.fn();
    win.__dc = { setProps, errors: [] };
    stop = start(win, post);
    fromParent({ dc: 1, type: "props", props: { title: "Hi" } });
    expect(setProps).toHaveBeenCalledWith({ title: "Hi" });
  });

  it("keeps props that arrive before support.js has installed __dc, and applies them when it does", () => {
    vi.useFakeTimers();
    stop = start(win, post);
    fromParent({ dc: 1, type: "props", props: { title: "Hi", n: 1 } });
    fromParent({ dc: 1, type: "props", props: { n: 2 } });
    const setProps = vi.fn();
    win.__dc = { setProps, errors: [] };
    vi.advanceTimersByTime(200);
    expect(setProps).toHaveBeenCalledOnce();
    expect(setProps).toHaveBeenCalledWith({ title: "Hi", n: 2 });
    vi.advanceTimersByTime(60_000);
    expect(setProps).toHaveBeenCalledOnce();
  });

  it("drops props that are not an object, and messages that do not come from the parent", () => {
    const setProps = vi.fn();
    win.__dc = { setProps, errors: [] };
    stop = start(win, post);
    fromParent({ dc: 1, type: "props", props: "x" });
    fromParent({ dc: 1, type: "props", props: [1] });
    fromParent({ dc: 1, type: "props", props: { a: 1 } }, stranger());
    fromParent({ type: "props", props: { a: 1 } });
    expect(setProps).not.toHaveBeenCalled();
  });
});

/**
 * The bridge as a frame runs it: started first in `<head>`, before the page's own markup and
 * before `support.js`, on jsdom's window. `start(win, post)` takes what it posts so a test reads
 * it directly (jsdom's top-level window is its own parent, and there is no one to receive).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { start } from "./bridge";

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

beforeEach(() => {
  sent.length = 0;
  height = 640;
  resizers.length = 0;
  delete win.__dc;
  doc.head.innerHTML = "";
  doc.body.innerHTML = "";
  Object.defineProperty(doc.documentElement, "offsetHeight", { configurable: true, get: () => height });
  win.ResizeObserver = class {
    constructor(callback: () => void) {
      resizers.push(callback);
    }
    observe() {}
    disconnect() {}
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
    expect(of("link").map((m) => m.href)).toEqual(["Home.dc.html", "screens/Other.html", "../../../x.html", "/Top.html"]);
    win.history.replaceState(null, "", "/");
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

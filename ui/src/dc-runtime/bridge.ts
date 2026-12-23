/**
 * `bridge.js`: the script the server inlines as the first child of every frame's `<head>`. It
 * reports the frame's size, errors, picks and link clicks to the canvas over `postMessage`, and
 * hands the canvas's props and pick switch to the page. The canvas's side is `lib/canvas/protocol.ts`.
 *
 * It runs before the page's own markup, scripts and `support.js`, so it assumes nothing exists
 * yet: no `<body>`, no `window.__dc`. It listens first and looks later. The page it sits in may be
 * model-written HTML, so it stays out of the page's way (no layout change, no storage, nothing
 * global but a script's own listeners) and treats the page as untrusted: a message to the frame
 * counts only if it came from the parent window, not from the page posting to itself.
 *
 * Frame to parent, always `{dc: 1, type, ...}`:
 * - `size {height}`: the page's content height; on load, and whenever it changes. Not while
 *   `support.js` still has the template cloaked. In a followed frame (`mode`), not the growth of a
 *   page found to grow with its viewport (two follows in a row that it overshot).
 * - `bound`: that finding, once, as the page is held. The height it is held at is an accident of
 *   the viewport the follows left it at, so the canvas must not keep it: kept, it is the viewport
 *   the next open starts from, and the page climbs a step every time the canvas opens.
 * - `error {kind, message}`: a script error or unhandled rejection (`script`), a failed
 *   `<img>`/`<link>`/`<script>` (`asset`), and every error `__dc` announces (`hole`, `props`,
 *   `import`, `script`). One error is sent once, by kind and message.
 * - `link {href}`: a click on an `<a>` to an `https:` address or a relative `.html` page. Its
 *   default is prevented, as it is for every link but `#id`: the frame must never navigate.
 *   `href` is the path from the canvas root when the frame's address says where that is, else as
 *   written, with any `?state#anchor`; the parent decides what it may reach.
 * - `key {key}`: while the frame is played, Escape or an arrow the page did not use. A click in
 *   the page gives the frame the keyboard, so without this Play's keys die at the first click.
 * - `pick {selector, text, tag, rect}`: a click, only while the parent has pick mode on.
 *
 * Parent to frame: `{dc: 1, type: "props", props}` (to `__dc.setProps`, kept until `__dc` exists),
 * `{dc: 1, type: "pick", on}`, and `{dc: 1, type: "mode", follow}`: whether the canvas sizes this
 * frame to its reports (a page frame). Only the parent knows; until it says, `follow` is false.
 */

const TEXT_MAX = 200;
/** The tallest the canvas makes a frame (`MAX_HEIGHT` in `lib/canvas/protocol.ts`): a followed
 *  frame is sized to our report, or to this when the report is past it. */
export const CAP = 6000;
const MAX_ERRORS = 50;
/** How long props wait for `support.js` to install `__dc` before they are given up. */
const PROPS_WAIT_MS = 15_000;
const PROPS_POLL_MS = 50;
/** The deepest a pick's selector goes. */
const MAX_SEGMENTS = 6;
const OUTLINE = "2px solid #3b82f6";
/** What Play does with the keyboard, handed over by the frame that has it. */
const PLAY_KEYS = new Set(["Escape", "ArrowLeft", "ArrowRight"]);
/** Where the arrows move a caret, a choice or a slider. */
const EDITS = "input,textarea,select,[contenteditable],[role=slider],[role=tablist],[role=listbox],[role=menu],audio,video";
/** What a click is meant for, whether or not it leads anywhere. */
const CLICKS = "a,area,button,input,select,textarea,label,summary,video,audio,canvas,[role],[onclick],[tabindex],[contenteditable]";
/** How long a click on nothing shows the links. */
const FLASH_MS = 700;

type Frame = Window & typeof globalThis & { __dc?: { setProps?: (props: Record<string, unknown>) => void; errors?: unknown } };
type Message = Record<string, unknown> & { type: string };
type Post = (message: Record<string, unknown>) => void;

const cut = (text: string) => (text.length > TEXT_MAX ? text.slice(0, TEXT_MAX) : text);
const isObject = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

/** A thrown thing's one-line description, whatever it was. */
function describe(value: unknown): string {
  if (value && typeof value === "object" && "message" in value) {
    const { name, message } = value as Error;
    return name && name !== "Error" ? `${name}: ${message}` : String(message);
  }
  return String(value);
}

/** The element a click or hover landed on: the target, or the element holding a text node. */
function elementOf(target: EventTarget | null): Element | null {
  const node = target as Node | null;
  if (!node) return null;
  return node.nodeType === 1 ? (node as Element) : node.parentElement;
}

/** `tag`, with `:nth-of-type(n)` when its parent has more of the same tag. */
function segment(element: Element): string {
  const tag = element.localName;
  const same = Array.from(element.parentElement?.children ?? []).filter((child) => child.localName === tag);
  return same.length > 1 ? `${tag}:nth-of-type(${same.indexOf(element) + 1})` : tag;
}

/** A short selector: up to the nearest unique id, else a tag path from `<body>`, at most `MAX_SEGMENTS` deep. */
function selectorOf(element: Element, doc: Document): string {
  const parts: string[] = [];
  let node: Element | null = element;
  while (node && parts.length < MAX_SEGMENTS) {
    if (node === doc.documentElement || node === doc.body) {
      parts.push(node.localName);
      break;
    }
    if (node.id && /^[A-Za-z_][\w-]*$/.test(node.id) && doc.querySelectorAll(`#${node.id}`).length === 1) {
      parts.push(`#${node.id}`);
      break;
    }
    parts.push(segment(node));
    node = node.parentElement;
  }
  parts.reverse();
  // Over the parent's cap, keep the end: the element is what was picked.
  while (parts.length > 1 && parts.join(" > ").length > TEXT_MAX) parts.shift();
  return parts.join(" > ");
}

/**
 * Where a relative link goes, as a path from the canvas root: the frame lives at
 * `…/canvas/frame/<ticket>/<file>`, and the link is resolved against that, with the `?state#anchor`
 * it opens that page in. Anything that lands
 * outside the ticket's folder, or a frame that isn't at such an address, gives the link as
 * written, for the parent to read from the root or refuse.
 */
function fromRoot(win: Frame, href: string): string {
  try {
    const here = new URL(win.location.href);
    const base = /^(.*\/canvas\/frame\/[^/]+\/)/.exec(here.pathname)?.[1];
    const url = new URL(href, here);
    if (base && url.origin === here.origin && url.pathname.startsWith(base)) return url.pathname.slice(base.length) + url.search + url.hash;
  } catch {
    // An address nobody can parse is passed on as it was.
  }
  return href;
}

const NOT_CONTENT = new Set(["script", "style", "link", "meta", "template", "noscript", "base", "title"]);
const XLINK = "http://www.w3.org/1999/xlink";

/** How deep `marginBelow` follows a margin collapsing out through last children. */
const MARGIN_DEPTH = 8;

const px = (value: string) => parseFloat(value) || 0;

/** Two adjoining margins as CSS collapses them: the largest positive plus the most negative. */
const collapse = (a: number, b: number) => Math.max(0, a, b) + Math.min(0, a, b);

/**
 * Whether a box's last child's bottom margin comes out through the box's bottom, as CSS collapses
 * it: nothing in between (no bottom padding or border) and no formatting context of the box's own
 * (flex, grid, inline-block, a scroller, a float, an absolute box). An empty value is jsdom's
 * default, which is the plain block.
 */
function opensAtBottom(style: CSSStyleDeclaration): boolean {
  const { display, overflow, position, cssFloat } = style;
  return (
    (!display || display === "block" || display === "list-item") &&
    (!overflow || overflow === "visible" || overflow === "clip") &&
    (!position || position === "static" || position === "relative") &&
    (!cssFloat || cssFloat === "none") &&
    px(style.paddingBottom) === 0 &&
    px(style.borderBottomWidth) === 0
  );
}

/** The last child of `element` that is laid out in its flow: shown, not floated, not taken out. */
function lastInFlow(win: Frame, element: Element): { child: Element; style: CSSStyleDeclaration } | null {
  const children = element.children;
  for (let i = children.length - 1; i >= 0; i--) {
    const child = children[i];
    if (NOT_CONTENT.has(child.localName)) continue;
    const style = win.getComputedStyle(child);
    if (style.display === "none" || style.position === "absolute" || style.position === "fixed") continue;
    if (style.cssFloat && style.cssFloat !== "none") continue;
    return { child, style };
  }
  return null;
}

/**
 * The margin below `element`'s border box: its own bottom margin, collapsed with its last child's
 * when that one comes out through it. A `<div>` ending in a `<p>` carries the `<p>`'s margin below
 * itself, and a `.dc.html` page is always `<body>` › the runtime's root `<div>` › the component, so
 * reading only the body's children's own margins would come up short on nearly every page. Followed
 * only while the child's bottom really is the box's: a set height or trailing text puts space between.
 */
function marginBelow(win: Frame, element: Element, style: CSSStyleDeclaration, depth = 0): number {
  const own = px(style.marginBottom);
  if (depth >= MARGIN_DEPTH || !opensAtBottom(style)) return own;
  const last = lastInFlow(win, element);
  if (!last || Math.abs(last.child.getBoundingClientRect().bottom - element.getBoundingClientRect().bottom) > 0.5) return own;
  return collapse(own, marginBelow(win, last.child, last.style, depth + 1));
}

/**
 * The page's content height, not the viewport's. `documentElement.offsetHeight` and
 * `body.scrollHeight` never go below the frame's own height (`min-height: 100vh`, `height: 100%`,
 * quirks mode), and the canvas sizes the frame to the last report, so measuring them can only
 * grow: a frame would never shrink, and `body{min-height:100vh}` plus a margin would climb every
 * round to the cap. So: the lowest margin edge among the body's own element children (not fixed,
 * not hidden), then the body's bottom padding, border and margin. With no bottom padding or border
 * between them the last child's margin and the body's collapse into one, as the browser lays them
 * out. A body with no such child falls back to the old measure.
 */
/**
 * The page's content width: the document's scroll width, which is the viewport's own width unless
 * something reaches past it. A `100vw` or `width: 100%` layout is exactly the frame's width, so a
 * frame widened to this never widens again on its account.
 */
export function contentWidth(window_: Window): number {
  const doc = window_.document;
  return Math.ceil((doc.scrollingElement ?? doc.documentElement).scrollWidth);
}

export function contentHeight(window_: Window): number {
  const win = window_ as Frame;
  const { body, documentElement } = win.document;
  if (!body) return Math.ceil(documentElement.offsetHeight);
  const own = win.getComputedStyle(body);
  const through = opensAtBottom(own);
  let bottom = -1;
  for (const child of Array.from(body.children)) {
    if (NOT_CONTENT.has(child.localName)) continue;
    const style = win.getComputedStyle(child);
    if (style.display === "none" || style.position === "fixed") continue;
    const edge = child.getBoundingClientRect().bottom + (win.scrollY || 0);
    const below = marginBelow(win, child, style);
    bottom = Math.max(bottom, edge + (through ? collapse(below, px(own.marginBottom)) : below));
  }
  if (bottom < 0) return Math.ceil(Math.max(documentElement.offsetHeight, body.scrollHeight));
  return Math.ceil(through ? bottom : bottom + px(own.paddingBottom) + px(own.borderBottomWidth) + px(own.marginBottom));
}

/** The link element at or above `element`, HTML or SVG, and where it points. */
function linkOf(element: Element | null): { href: string } | null {
  for (let node = element; node; node = node.parentElement) {
    if (node.localName !== "a" && node.localName !== "area") continue;
    const href = node.getAttribute("href") ?? node.getAttributeNS(XLINK, "href");
    if (href !== null) return { href: href.trim() };
  }
  return null;
}

const SWALLOWED = ["mousedown", "mouseup", "pointerdown", "pointerup", "dblclick", "auxclick"];

/**
 * Starts the bridge on `win`, posting through `post` (default: to `win.parent`, any origin, since
 * a sealed frame's parent can't be named). Returns a function that stops it.
 */
export function start(window_: Window, post?: Post): () => void {
  const win = window_ as Frame;
  const doc = win.document;
  const send: Post =
    post ??
    ((message) => {
      if (win.parent && win.parent !== win) win.parent.postMessage(message, "*");
    });
  let stopped = false;
  const out = (message: Message) => {
    if (!stopped) send({ dc: 1, ...message });
  };

  const undo: (() => void)[] = [];
  const listen = (target: EventTarget, type: string, handler: (event: never) => void, capture = false) => {
    target.addEventListener(type, handler as EventListener, capture);
    undo.push(() => target.removeEventListener(type, handler as EventListener, capture));
  };

  // ---- size
  let lastHeight = -1;
  /**
   * The page's width at the last report. Reports carry it so the canvas can widen a page that
   * declared no size to its content (F2). Until the frame has been widened, a width that moved
   * by `NEAR` or more is reported too, height or not (M4): a stylesheet that lands late can widen
   * a page without making it taller, and the canvas widens to the page's latest width, so one
   * that narrows again must say so. Once the frame is wider than it started, the canvas has
   * widened it, which it does once: a width alone is no longer news.
   */
  let lastWidth = -1;
  /** The frame's own width at the first measure: a frame wider than this has been widened. */
  let startWidth = -1;
  /** A size report; a width of 0 (nothing laid out to measure) says nothing, and is left out. */
  const sized = (height: number, width: number): Message => (width > 0 ? { type: "size", height, width } : { type: "size", height });
  /** Whether the parent sizes this frame to its reports. Only it knows; false until it says. */
  let follow = false;
  /** The viewport's height at the last measure. Kept fresh by `resize`, which every resize fires. */
  let viewport = -1;
  /** The content's height at the last measure, reported or not (-1: judge the next one afresh). */
  let measured = -1;
  /**
   * In a followed frame: follows in a row (the viewport set to our last report) that found the page
   * still taller. At `BOUND` the page is bound to its viewport.
   */
  let overshoots = 0;
  /** A followed frame's report is out and the canvas has not sized the frame to it yet. */
  let awaiting = false;
  let giveUp: ReturnType<typeof setTimeout> | undefined;
  const endWait = () => {
    awaiting = false;
    if (giveUp !== undefined) clearTimeout(giveUp);
    giveUp = undefined;
  };
  /**
   * A fixed frame reports every height it measures: the parent resizing it is the page's real
   * height at that size, and its overflow. Nothing below applies to it.
   *
   * A followed frame is sized to each report, so a page that grows with its viewport
   * (`min-height: 100vh` under a margin, two 100vh sections: any multiple) would grow it every
   * round, to the canvas's cap. So in a followed frame:
   * - One report per round trip. After a report nothing more is sent until the canvas has sized
   *   the frame to it (`FOLLOW_WAIT` at most); what changes meanwhile is measured, and goes in the
   *   next report. A page that changes every frame (an animation) otherwise outruns the canvas,
   *   and no follow ever lands on the report it answers.
   * - A follow is the viewport set to our last report, within `NEAR` (zoom rounds it), or to the
   *   canvas's `CAP` when the report was past it: a page that grows with its frame is still one,
   *   though the canvas cannot follow it all the way. It is
   *   judged: an overshoot is the content still taller than the report, and taller than it was
   *   just before the viewport moved. The second half keeps what changed while we waited (an image
   *   that landed) from counting: the viewport did not do that.
   * - One overshoot can be chance (an image laid out in the same frame as the follow), so it is
   *   reported. Two follows in a row that overshoot mean the page grows with its viewport: it is
   *   held, and nothing larger is reported, whatever the content does meanwhile (a carousel, an
   *   animation), since a bound page already overflows its frame. A measure below the report is
   *   still reported. The hold ends when the viewport is set to anything but our report, when a
   *   follow finds the page fits, or on a mode message. A page that is not bound reports every
   *   change of more than `NEAR`.
   */
  const BOUND = 2;
  const NEAR = 2;
  const FOLLOW_WAIT = 500;
  const reportSize = () => {
    // While `support.js` holds the template cloaked (`support.ts` adds this style at boot and takes
    // it away once drawn), the page is an empty body: its height means nothing, and a page frame
    // sized to it would start from a sliver.
    if (doc.querySelector("style[data-dc-cloak]")) return;
    const height = contentHeight(win);
    const width = contentWidth(win);
    if (startWidth < 0) startWidth = win.innerWidth;
    const widthNews = win.innerWidth <= startWidth + NEAR && Math.abs(width - lastWidth) >= NEAR;
    const now = win.innerHeight;
    const before = measured;
    measured = height;
    if (!follow) {
      viewport = now;
      if (!(height > 0) || (height === lastHeight && !widthNews)) return;
      lastHeight = height;
      lastWidth = width;
      out(sized(height, width));
      return;
    }
    if (now !== viewport) {
      viewport = now;
      if (lastHeight > 0 && Math.abs(now - Math.min(lastHeight, CAP)) <= NEAR) {
        endWait();
        const overshot = height > lastHeight + NEAR && height > before + NEAR;
        overshoots = overshot ? overshoots + 1 : 0;
        if (overshoots === BOUND) out({ type: "bound" });
      } else overshoots = 0;
    }
    if (awaiting) return;
    if (overshoots >= BOUND && height > lastHeight) return;
    if (!(height > 0) || (Math.abs(height - lastHeight) <= NEAR && !widthNews)) return;
    lastHeight = height;
    lastWidth = width;
    out(sized(height, width));
    if (Math.abs(now - Math.min(height, CAP)) <= NEAR) return; // the frame is that size already: no round trip
    awaiting = true;
    giveUp = setTimeout(() => {
      giveUp = undefined;
      awaiting = false;
      reportSize();
    }, FOLLOW_WAIT);
  };
  /** Every mode message starts the judgment afresh, at the viewport the frame has now. */
  const setFollow = (on: boolean) => {
    endWait();
    follow = on;
    overshoots = 0;
    viewport = -1;
    measured = -1;
    reportSize();
  };
  let observer: ResizeObserver | undefined;
  let children: MutationObserver | undefined;
  let watched: HTMLElement | null = null;
  const content = (node: Node): node is Element => node.nodeType === 1 && !NOT_CONTENT.has((node as Element).localName);
  /**
   * What can change the height: `<html>`, `<body>`, and the body's own children. The two alone are
   * not enough. A page frame is sized to its content, so under `body{min-height:100vh}` the body is
   * exactly as tall as the frame, and a block hidden inside it resizes neither: no report, and the
   * frame never shrinks. A child of the body does resize. Children come and go, so the body's child
   * list is watched too: each newcomer is observed, and the height is measured again, since
   * removing one resizes nothing that is still observed.
   */
  const observe = () => {
    const { body } = doc;
    if (observer) {
      observer.observe(doc.documentElement);
      if (body) {
        observer.observe(body);
        for (const child of Array.from(body.children)) if (content(child)) observer.observe(child);
      }
    }
    if (!body || body === watched || typeof win.MutationObserver !== "function") return;
    watched = body;
    children?.disconnect();
    children = new win.MutationObserver((records) => {
      for (const record of records) {
        for (const node of Array.from(record.removedNodes)) if (content(node)) observer?.unobserve(node);
        for (const node of Array.from(record.addedNodes)) if (content(node)) observer?.observe(node);
      }
      reportSize();
    });
    children.observe(body, { childList: true });
  };
  if (typeof win.ResizeObserver === "function") observer = new win.ResizeObserver(reportSize);
  observe();
  // A resize that changes no element's size (a plain page, a `.dc.html` whose `<x-dc>` holds it
  // all) fires no ResizeObserver, but the viewport moved, and a follow is judged by it.
  listen(win, "resize", reportSize);
  // An image (or a stylesheet) that lands is measured as it lands, at the viewport the frame has
  // then, before the next frame's layout. Left to the ResizeObserver it is first seen in the same
  // frame as a follow, and reads as the page growing with its viewport. A subresource's `load`
  // does not reach the window, so this listens on the document, in capture.
  listen(doc, "load", reportSize, true);
  undo.push(() => {
    endWait();
    observer?.disconnect();
    children?.disconnect();
  });

  // ---- errors
  const seen = new Set<string>();
  /** What `__dc` has announced, so the same fault seen again by the window is not sent twice. */
  const announced: string[] = [];
  const report = (kind: string, message: string) => {
    const key = `${kind}\n${message}`;
    if (seen.has(key) || seen.size >= MAX_ERRORS) return;
    seen.add(key);
    out({ type: "error", kind: cut(kind), message: cut(message) });
  };
  const sweep = () => {
    const errors = win.__dc?.errors;
    if (!Array.isArray(errors)) return;
    for (const error of errors) {
      if (isObject(error) && typeof error.kind === "string" && typeof error.message === "string") {
        announced.push(error.message);
        report(error.kind, error.message);
      }
    }
  };

  // Capture, so a failed `<img>` (whose `error` does not bubble) is heard too.
  listen(
    win,
    "error",
    (event: ErrorEvent) => {
      const target = event.target as Element | Window | null;
      if (target && target !== win && typeof (target as Element).tagName === "string") {
        const tag = (target as Element).localName;
        if (tag !== "img" && tag !== "link" && tag !== "script") return;
        report("asset", `${tag} failed to load: ${(target as Element).getAttribute(tag === "link" ? "href" : "src") ?? ""}`);
        return;
      }
      const raw = typeof event.message === "string" ? event.message : "";
      const line = event.lineno ? ` (line ${event.lineno})` : "";
      // The runtime hears a logic script's syntax error too, and reports it in its own words,
      // which include these. It does so a moment after this event, so look again then.
      setTimeout(() => {
        if (raw && announced.some((message) => message.includes(raw))) return;
        report("script", `${raw || "Script error"}${line}`);
      }, 0);
    },
    true,
  );
  listen(win, "unhandledrejection", (event: PromiseRejectionEvent) => report("script", describe(event.reason)));
  listen(win, "dc:error", (event: CustomEvent) => {
    const { kind, message } = (event.detail ?? {}) as { kind?: unknown; message?: unknown };
    if (typeof kind !== "string" || typeof message !== "string") return;
    announced.push(message);
    report(kind, message);
  });

  // ---- links, and picks
  let picking = false;
  let hovered: Element | null = null;
  let saved: [string, string, string] | null = null;

  const unhover = () => {
    const element = hovered as HTMLElement | null;
    hovered = null;
    if (!element?.style || !saved) return;
    const [outline, priority, offset] = saved;
    saved = null;
    if (outline) element.style.setProperty("outline", outline, priority);
    else element.style.removeProperty("outline");
    if (offset) element.style.setProperty("outline-offset", offset);
    else element.style.removeProperty("outline-offset");
  };
  /** An outline paints over the page without moving anything in it. */
  const hover = (element: Element | null) => {
    if (element === hovered) return;
    unhover();
    const target = element as HTMLElement | null;
    if (!target?.style) return;
    hovered = target;
    saved = [target.style.getPropertyValue("outline"), target.style.getPropertyPriority("outline"), target.style.getPropertyValue("outline-offset")];
    target.style.setProperty("outline", OUTLINE, "important");
    target.style.setProperty("outline-offset", "-2px");
  };
  const setPicking = (on: boolean) => {
    picking = on;
    if (!on) unhover();
  };

  listen(win, "mouseover", (event: MouseEvent) => {
    if (picking) hover(elementOf(event.target));
  }, true);
  listen(win, "mouseout", (event: MouseEvent) => {
    if (picking && !event.relatedTarget) unhover();
  }, true);
  for (const type of SWALLOWED) {
    listen(win, type, (event: Event) => {
      if (!picking) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    }, true);
  }

  listen(
    win,
    "click",
    (event: MouseEvent) => {
      const element = elementOf(event.target);
      if (picking) {
        // The page's own handlers must not run: this click is a question, not an action.
        event.preventDefault();
        event.stopImmediatePropagation();
        if (!element) return;
        const rect = element.getBoundingClientRect();
        out({
          type: "pick",
          selector: selectorOf(element, doc),
          text: cut((element.textContent ?? "").replace(/\s+/g, " ").trim()),
          tag: element.localName,
          rect: { x: Math.round(rect.left), y: Math.round(rect.top), w: Math.round(rect.width), h: Math.round(rect.height) },
        });
        return;
      }
      const found = linkOf(element);
      if (!found) return;
      const { href } = found;
      // `#id` is the page's own business.
      if (href.startsWith("#")) return;
      // Anything else would navigate the frame away from the artboard, or out of it.
      event.preventDefault();
      if (/^https:/i.test(href)) return out({ type: "link", href });
      if (/^([a-z][a-z0-9+.-]*:|[\\/]{2})/i.test(href)) return;
      if (/\.html?$/i.test(href.replace(/[?#].*$/s, ""))) out({ type: "link", href: fromRoot(win, href) });
    },
    true,
  );

  // ---- while it is played
  /** Play is showing this frame: it wants the keys, and a click on nothing answered. */
  let played = false;
  let hints: HTMLStyleElement | null = null;
  let flash: ReturnType<typeof setTimeout> | undefined;
  /** Outlines every link that leads to another screen or a site, not one to the screen it is on
   *  (a tab bar's own tab): following that does nothing. An outline moves nothing. */
  const showLinks = (on: boolean) => {
    if (flash !== undefined) clearTimeout(flash);
    flash = undefined;
    if (!on) {
      hints?.remove();
      hints = null;
      return;
    }
    if (hints) return;
    hints = doc.createElement("style");
    hints.setAttribute("data-dc-hints", "");
    const own = JSON.stringify(decodeURIComponent(win.location.pathname.split("/").pop() ?? ""));
    hints.textContent = `a[href]:not([href^="#"]):not([href=""]):not([href=${own}]){outline:${OUTLINE}!important;outline-offset:-2px!important}`;
    (doc.head ?? doc.documentElement).appendChild(hints);
  };
  let hinting = false;
  const setPlayed = (on: boolean, links: boolean) => {
    played = on;
    hinting = on && links;
    showLinks(hinting);
  };
  undo.push(() => showLinks(false));
  // Bubbling, on the window: the page's own handlers have run, and may have used the key.
  listen(win, "keydown", (event: KeyboardEvent) => {
    if (!played || event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    if (!PLAY_KEYS.has(event.key)) return;
    const element = elementOf(event.target);
    if (event.key !== "Escape" && element?.closest(EDITS)) return;
    out({ type: "key", key: event.key });
  });
  // A click on something that isn't there to be clicked: show what is.
  listen(win, "click", (event: MouseEvent) => {
    if (!played || hinting || picking || event.defaultPrevented) return;
    if (elementOf(event.target)?.closest(CLICKS)) return;
    showLinks(true);
    flash = setTimeout(() => showLinks(false), FLASH_MS);
  });

  // ---- from the parent
  let queued: Record<string, unknown> | null = null;
  let poll: ReturnType<typeof setInterval> | undefined;
  const stopPolling = () => {
    if (poll !== undefined) clearInterval(poll);
    poll = undefined;
  };
  /** Gives the queued props to `__dc` if it is there yet. */
  const flush = () => {
    const api = win.__dc;
    if (!queued || typeof api?.setProps !== "function") return;
    const props = queued;
    queued = null;
    stopPolling();
    try {
      api.setProps(props);
    } catch (error) {
      report("script", describe(error));
    }
  };
  /** Props can arrive before `support.js` has installed `__dc`: they wait for it, a while. */
  const give = (props: Record<string, unknown>) => {
    queued = { ...queued, ...props };
    flush();
    if (queued && poll === undefined) {
      let waited = 0;
      poll = setInterval(() => {
        waited += PROPS_POLL_MS;
        flush();
        if (waited >= PROPS_WAIT_MS) {
          stopPolling();
          queued = null;
        }
      }, PROPS_POLL_MS);
    }
  };

  listen(win, "message", (event: MessageEvent) => {
    // Only the parent speaks to the bridge. The page can post to its own window; that isn't it.
    if (event.source !== win.parent) return;
    const data: unknown = event.data;
    if (!isObject(data) || data.dc !== 1) return;
    if (data.type === "props" && isObject(data.props)) give(data.props);
    else if (data.type === "pick" && typeof data.on === "boolean") setPicking(data.on);
    else if (data.type === "mode" && typeof data.follow === "boolean") setFollow(data.follow);
    else if (data.type === "play" && typeof data.on === "boolean") setPlayed(data.on, data.hints === true);
  });

  // ---- when
  const settle = () => {
    observe();
    sweep();
    flush();
    reportSize();
  };
  /** `#history` in the frame's address: the browser looked for it before the component drew. */
  const toAnchor = () => {
    let id = "";
    try {
      id = decodeURIComponent(win.location.hash.slice(1));
    } catch {
      return;
    }
    const drawn = (win.__dc as { ready?: Promise<void> } | undefined)?.ready;
    if (id) void Promise.resolve(drawn).then(() => !stopped && doc.getElementById(id)?.scrollIntoView?.());
  };
  if (doc.readyState === "loading") listen(doc, "DOMContentLoaded", settle);
  listen(win, "load", settle);
  listen(win, "load", toAnchor);
  sweep();
  if (doc.readyState !== "loading") reportSize();

  return () => {
    stopped = true;
    stopPolling();
    unhover();
    for (const off of undo.splice(0)) off();
  };
}

// In a frame (a window with a parent) the script just runs. In a test, or anywhere it is merely
// imported, it does nothing until `start` is called.
if (typeof window !== "undefined" && window.parent !== window) start(window);

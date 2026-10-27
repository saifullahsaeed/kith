/**
 * A real browser, in one of Kith's own panes.
 *
 * ## Why the shell draws it
 *
 * A plugin surface is a *sealed* document: `sandbox="allow-scripts"` over a CSP of
 * `default-src 'none'`, with no network of any kind. That seal is what makes it safe to run a
 * stranger's code inside Kith's window, and it is not negotiable — and it means nothing drawn in
 * a plugin's tab can ever load a web page. So the browser is not a plugin surface. It is Kith's
 * own tab, drawn by the shell. `render-service.ts` already made the argument: this app is a
 * browser, so it should not be shipping a second one. The same is true of a page you can use.
 *
 * It began as a plugin — a manifest and a skill wrapped around exactly this file — and is built
 * in now. A plugin that could not supply the one thing it was for was only ever a switch, and
 * the switch cost every request a thousand tokens of command schemas.
 *
 * ## What a WebContentsView is, and what it costs
 *
 * Electron 43 has no `BrowserView` worth using and `webviewTag` is off everywhere on purpose,
 * so this is a `WebContentsView`: real web contents composited by the main process *over* the
 * window rather than living in the page's DOM. Two consequences follow from that and both shape
 * this file:
 *
 * 1. **It does not participate in layout.** Nothing in CSS can position it. The renderer
 *    measures where the pane is and tells us, and we set the bounds to match — see `place`.
 * 2. **It paints on top of everything.** A menu, a dialog, a drag preview drawn by the page
 *    would appear *under* it. So the renderer also tells us to get out of the way, and
 *    `hide` is as load-bearing as `place` — and so that getting out of the way does not look
 *    like the page vanishing, the pane keeps a recent picture of it underneath. See `frame`.
 *
 * ## Sessions, and the reason no permission prompt appears anywhere in here
 *
 * Every view shares one partition, `BROWSER_PARTITION`. Never the person's everyday browser and
 * never Kith's own session. That boundary is the whole answer to "should the model need
 * permission to navigate this?" — it starts logged out, and anything logged into it is something
 * the person logged in themselves, in this view, on purpose (or copied across with the key button,
 * one site at a time). It holds no identity they did not put there, which makes navigating it an
 * ordinary act rather than a privileged one. A view onto their real Chrome profile would be a
 * completely different proposition and is not what this is.
 *
 * What *is* blocked is Kith's own server: a page that could reach the backend would be a page
 * reaching Kith's API from inside Kith. Other loopback addresses are deliberately allowed —
 * the first thing anyone does with this is open the app they are building on `localhost`.
 */

import { randomUUID } from "node:crypto";

import { BrowserWindow, WebContentsView, session } from "electron";

import { BROWSER_PARTITION, KITH_PORTS } from "../config";

import { getMainWindow } from "../window/window";

import {
  KEYS,
  boxOf,
  chooseOption,
  dispatchClick,
  elements,
  focusField,
  locate,
  pageText,
  picker,
  pressKey,
  scrollPage,
  seen,
  typed,
  type Elements,
  type FieldBy,
  type Focused,
  type Located,
  type Stale,
} from "./page-scripts";
import * as signIns from "./sign-ins";
import { sourcesFor } from "./source-maps";

/**
 * How long any one act may take, end to end, before it answers with what it has.
 *
 * **Under the server's own patience, and by a margin.** The Python side waits forty seconds for
 * an answer, and an act used to be able to take sixty: a thirty-second load, then up to thirty
 * more waiting for a page that never stops loading to stop. The server gave up first — and on
 * giving up it forgot the desktop app entirely, so one slow page switched off every browser
 * call, every notification and every rendered read until the app was restarted. The server no
 * longer forgets on a slow answer; this makes sure there is not a slow answer to forget on.
 */
const ACT_BUDGET_MS = 30_000;
/** How long a navigation may take before we stop waiting and report what we have. */
const LOAD_TIMEOUT_MS = 25_000;
/** The longest `settle` waits for a page to stop loading. A page that streams for ever — a
 *  chat, a live feed — never does, and is read as it stands once this runs out. */
const SETTLE_WAIT_MS = 12_000;
/** After `did-stop-loading`, a moment for late scripts to paint before a read or a shot. */
const SETTLE_MS = 450;
/** The longest a click or a key waits for the page to show what it did, when nothing navigates.
 *  It used to be the wait every time: 1.2 seconds for a navigation that, on a single-page app,
 *  never comes, then `SETTLE_MS` more — a flat 1.66s on all 368 clicks and key presses measured,
 *  whatever they did. Now it is only the cap; see `settleAfterInput`. */
const INPUT_SETTLE_MS = 1_650;
/** The least an input waits before it may be called finished — long enough for a link's
 *  navigation to have announced itself, which it does within a few milliseconds. */
const INPUT_MIN_MS = 150;
/** How long the page has to have been without a request of the input's making before it is
 *  done: the gap a `fetch` leaves between landing and the render it was for. */
const QUIET_MS = 120;
/** The cap `render-service` uses for extracted text, for the same reason: tool output has to be
 *  a predictable size, and a model reading a page does not need the eight-thousand-and-first
 *  character to know what the page says. */
const MAX_TEXT_CHARS = 8_000;
/** A bound on how many live pages the app will hold, across every conversation's tabs. Each is a
 *  renderer process, so this is memory rather than bookkeeping — twelve because a browser per
 *  conversation with a few tabs each is the ordinary shape, and six made two busy conversations
 *  evict each other. */
const MAX_VIEWS = 12;
/** How many tabs one conversation's browser holds. A cap rather than a limit anybody should meet:
 *  past this a link that would open a tab opens in the one it was clicked in. */
const MAX_TABS = 10;
/**
 * The size a view has before its pane has ever told it one.
 *
 * **Not zero, and that matters more than it looks.** A view is created by whichever comes first
 * — the pane opening, or the model calling `open` — and at zero size Chromium lays the page out
 * in a zero-pixel viewport. Everything then has an empty bounding rect, so `click` finds nothing
 * clickable and reports an empty list of options, and `capturePage` returns an empty image. Both
 * of those look exactly like a broken page rather than a browser with no window yet.
 *
 * So a view starts at a normal desktop size and hidden. Reading and clicking work whether or not
 * anybody is watching, and `place` moves it to the pane when the tab opens.
 */
const DEFAULT_BOUNDS = { x: 0, y: 0, width: 1280, height: 800 };
/**
 * Where a view sits when no pane is showing it: in the window, sized, and hidden.
 *
 * Each half of that was arrived at by getting it wrong first.
 *
 * **In the window**, because a view that is not a child of anything has no compositor: a capture
 * returns an empty image and there is nothing to lay a page out in, so `click` found no element
 * with a non-zero rectangle and reported that nothing on the page was clickable.
 *
 * **Sized**, because at zero size the page lays out in a zero-pixel viewport, with the same
 * result.
 *
 * **Hidden rather than parked off the edge.** Parking it at a negative x looked like the better
 * trick — clipped away but still composited — and `capturePage` returns an empty image for it,
 * because there is no on-screen surface to composite. Hidden but in-window still has one.
 */
/** What the renderer measured, in device-independent pixels relative to the window's content. */
export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface ViewStatus {
  /** Which conversation's browser this is. The pane checks it: status is broadcast to the
   *  window, and two conversations' panes both hear all of it. */
  owner: string;
  url: string;
  title: string;
  loading: boolean;
  canGoBack: boolean;
  canGoForward: boolean;
  /** Set when the last navigation failed, so the pane can say so rather than sitting blank. */
  failure: string;
  /** The viewport the page is being laid out at, when the model or the person has set one and
   *  it is not simply the pane. The chrome shows it, so the pane never looks broken without
   *  saying why — and the person can clear it from there in one click. */
  viewport: { width: number; height: number } | null;
  /** Which tab is in front — the one every act without a `tab` is about. Empty with none open. */
  tab: string;
  /** Every tab, in the order the strip shows them. */
  tabs: TabSummary[];
  /** How much that viewport is shrunk to fit the pane it is drawn in. 1 when it fits.
   *
   *  **The viewport used to be reported without it, and that made the answer untrue.** A
   *  viewport larger than the pane was quietly cut down to the pane, and the call still said
   *  the size it had been asked for — so `resize(preset: "desktop")` in a 700-pixel pane laid
   *  the page out at 700 pixels and reported 1920×1080. The page is now laid out at the full
   *  size and *drawn* smaller, and this is the number that says by how much. */
  scale: number;
  /** Which picture of the front tab is the latest, 0 for none. The pane fetches it with `frame`
   *  when this moves — a number here rather than the picture, because status goes out on every
   *  title change and the picture is tens of kilobytes. */
  frame: number;
}

/** A picture of a tab as the pane last painted it, and where in the pane it goes — the page's own
 *  rectangle, which is not the whole pane when a viewport letterboxes it. */
export interface Frame extends Rect {
  seq: number;
  /** A JPEG, as a data URL the pane can put straight into an `<img>`. */
  snapshot: string;
}

/** One tab, as the strip draws it and as the model is told about it. */
export interface TabSummary {
  id: string;
  title: string;
  url: string;
  loading: boolean;
  /** A tab with a cookie jar of its own — see `openTab`. */
  private: boolean;
  /** The login this tab is signed in as, with that login's own jar — "" for the browser's own. */
  login: string;
}

/**
 * Something that went wrong where the page does not show it: a console error, an uncaught
 * exception, a request that failed. Most real bugs appear here first — a form that looks
 * submitted over a `POST` that came back 500 — and a model reading only the page's text cannot
 * see any of them.
 */
interface Problem {
  seq: number;
  kind: "console" | "network";
  text: string;
  /** The same message again, counted rather than repeated. */
  count: number;
}

/**
 * One thing the model did in a tab, kept in the shape a Playwright test needs to do it again —
 * which is why a click keeps the element's role and a field keeps how it was found, not just the
 * words the model typed. `save_test` turns these into a spec. See `recordStep`.
 */
export type Step =
  | { kind: "goto"; url: string }
  | { kind: "click"; role: string; name: string; selector: string; point: string; openedTab: boolean }
  | { kind: "fill"; by: FieldBy; key: string; text: string; secret?: boolean; page?: string }
  | { kind: "select"; by: FieldBy; key: string; option: string }
  | { kind: "press"; key: string }
  | { kind: "wait"; text: string; selector: string; url: string; gone: boolean };

/** The named sizes `resize` accepts, and the reason they are named rather than invented: the
 *  model should not have to remember what a phone's width is, and a closed list is the
 *  difference between "check it at a phone size" and a call that guesses. Exported so the test
 *  can hold this table against the sizes the `browser` tool offers — the two lists drifting
 *  apart is the failure mode where the tool offers a size nobody knows. */
export const VIEWPORT_PRESETS: Record<string, { width: number; height: number }> = {
  phone: { width: 390, height: 844 },
  "phone-landscape": { width: 844, height: 390 },
  tablet: { width: 820, height: 1180 },
  "tablet-landscape": { width: 1180, height: 820 },
  laptop: { width: 1280, height: 800 },
  desktop: { width: 1920, height: 1080 },
  square: { width: 900, height: 900 },
};

/**
 * An aspect ratio, as a person writes one.
 *
 * `"16:9"`, `"9/16"`, `"4:3"`, or a bare number. The shape a page is looked at in is at least
 * as often a ratio as a pair of pixel counts — "how does this hold up at 21:9", "check it at
 * 9:16 for a phone" — and the arithmetic is the sort a model gets subtly wrong when it is
 * asked to do it in its head and then report the number it used.
 *
 * Returns `0` for anything unreadable, so the caller can say so rather than silently laying
 * the page out at a size nobody asked for.
 */
export function parseRatio(raw: string): number {
  const wanted = String(raw ?? "").trim();
  if (!wanted) return 0;
  const pair = /^(\d+(?:\.\d+)?)\s*[:/x×]\s*(\d+(?:\.\d+)?)$/i.exec(wanted);
  if (pair) {
    const across = Number(pair[1]);
    const down = Number(pair[2]);
    if (!(across > 0) || !(down > 0)) return 0;
    return across / down;
  }
  const bare = Number(wanted);
  return Number.isFinite(bare) && bare > 0 ? bare : 0;
}

/** How small or large a hand-set viewport may be. Wide enough for every real device and every
 *  pane this app is likely to have; narrow enough that a fat-fingered call cannot ask the page
 *  to lay itself out at ten pixels and read nothing back from it. */
const VIEWPORT_RANGE = { width: [200, 3840], height: [200, 2160] } as const;

/** Clamp one dimension to its range. Applied to whatever arrives — the manifest coerces, but
 *  this end also answers to the person's own chrome, and neither should trust the other. */
function clampDimension(value: number, [low, high]: readonly [number, number]): number {
  return Math.min(high, Math.max(low, Math.round(value)));
}

/** A rectangle to paint at, and how much the page inside it is shrunk to get there. */
export interface Placed extends Rect {
  /** 1 when the pane can hold the viewport; less when the page is drawn smaller than it is
   *  laid out. Never more — a page is not magnified to fill a pane it did not ask for. */
  scale: number;
}

/**
 * Where the page sits inside its pane when a viewport is set: **centred, never clipped, and
 * laid out at the size that was actually asked for.**
 *
 * The point of a viewport is that the page lays out at that exact size — media queries, JS
 * width checks, everything. A view painting past the pane's edge would cover Kith's chrome
 * beside it, which is the one thing this file must never allow, so the drawn rectangle is
 * still bounded by the pane.
 *
 * **Those two used to be in conflict and the pane won, silently.** A viewport bigger than the
 * pane was cut down to the pane, so `resize(preset: "desktop")` in a 700-pixel pane laid the
 * page out at 700 pixels — the mobile breakpoint — while the call reported 1920×1080 back.
 * Every judgement made from that was a judgement about the wrong layout, stated confidently.
 *
 * So the two are separated. The page is laid out at the full viewport (`enableDeviceEmulation`
 * carries that to Chromium) and *drawn* at a fraction of it, the way a design tool zooms out of
 * a canvas. `scale` is that fraction, it travels in the status, and the chrome shows it — so a
 * page being looked at at 58% says so instead of pretending.
 */
export function fitted(rect: Rect, viewport: { width: number; height: number } | null): Placed {
  if (!viewport) return { ...rect, scale: 1 };
  const scale = Math.min(1, rect.width / viewport.width, rect.height / viewport.height);
  // Rounded after scaling and then held inside the pane, because rounding up by a pixel on both
  // axes is how a letterboxed view ends up one pixel over Kith's chrome.
  const width = Math.min(rect.width, Math.max(1, Math.round(viewport.width * scale)));
  const height = Math.min(rect.height, Math.max(1, Math.round(viewport.height * scale)));
  return {
    x: rect.x + Math.round((rect.width - width) / 2),
    y: rect.y + Math.round((rect.height - height) / 2),
    width,
    height,
    scale,
  };
}

/**
 * Which browser is being spoken about: the conversation's.
 *
 * **One per conversation, and that is the whole reason it has a key.** There used to be one
 * browser for the entire app, so a page opened while working on one thing was the same page as
 * the one opened while working on another, and two errands running side by side fought over it —
 * one navigating away under the other mid-read. An empty owner is a turn that belongs to no
 * conversation, and gets a browser of its own.
 *
 * Cookies are *not* separated by owner — there is one partition. Two conversations are two tabs
 * of one browser profile, which is the familiar arrangement and the useful one: signing in once
 * holds for the next conversation instead of every chat starting logged out. It also means a view
 * evicted to make room loses its place on the page and not its login.
 */
export interface Target {
  owner: string;
}

/** One tab: a page, and everything its view needs to paint it where the pane is. */
interface Held {
  /** `t1`, `t2`… — what the strip keys on and what the model names a tab by. */
  id: string;
  browser: Browser;
  owner: string;
  /** Which cookie jar: the browser's own, or a private tab's throwaway one. */
  partition: string;
  private: boolean;
  /** What went wrong out of sight, newest last, bounded. */
  problems: Problem[];
  /** The last problem the model has been told about, so each one is said once. */
  reported: number;
  /** What the model has done here since its last `open` — the flow `save_test` writes out. */
  steps: Step[];
  /** When this tab was last spoken to. Only used to decide what to evict — see `MAX_VIEWS`. */
  touched: number;
  contents: WebContentsView;
  attached: boolean;
  failure: string;
  /** The viewport the page is laid out at, or null for "the whole pane". Per tab, because a
   *  phone-width check of one page is not a reason to reshape the others — and kept here rather
   *  than in the pane's renderer because it outlives the pane: a `look` with the tab shut must
   *  come back at the viewport the model asked for, not at whatever the pane was. */
  viewport: { width: number; height: number } | null;
  /** The bounds actually set last, so `place`'s hot path can skip a no-op `setBounds` even
   *  when a viewport is in play — the letterboxed rect is not the pane rect, and comparing the
   *  wrong pair would force a relayout on every scroll of the containing column. */
  bounds: Rect | null;
  /** The emulation actually in force, for the same reason `bounds` is kept: `place` runs on
   *  every scroll of the column the pane lives in, and re-asserting a device override is a
   *  relayout of the page inside it. Null means none is set. */
  emulated: Emulation | null;
  /** Whether the page has a renderer that can take a device override: set when a document is
   *  ready, cleared when the renderer dies. See `emulationFor`. */
  live: boolean;
  /** The scale the last placement asked for, kept so the override can be set again once there
   *  is a renderer to set it on. */
  scale: number;
  /** Sign-in popups this page opened and that are still open — see `watch`. Closed with it. */
  popups: Set<BrowserWindow>;
  /** When a navigation last turned out to be a file download, which this browser refuses. Lets
   *  `navigate` tell "that address is a download" from a navigation something else cut short. */
  downloaded: number;
  /** The latest picture of this tab on screen — what its pane shows while the view is out of the
   *  way. Kept after the tab leaves the screen: it is the picture to show when it comes back. */
  frame: Frame | null;
  /** The raw pixels behind `frame`, only while the tab is on screen, so an unchanged page is not
   *  encoded and sent again every second. Dropped when it rests: megabytes nobody will compare. */
  pixels: Buffer | null;
  /** When the page last stopped loading, so a settle on a page that finished long ago does not
   *  wait out a "moment for late scripts" that passed minutes back. */
  stoppedAt: number;
  /** The element list the model was last given for this tab — so an answer whose page has not
   *  changed says so in a few words instead of repeating sixty lines. */
  shownElements: string;
  /** The turn that list was given in. A list from an earlier turn may have been folded out of what
   *  the model can see, so only one from this turn is anything to say "unchanged" against. */
  shownTurn: string;
  /** The login this tab is signed in as — see `sign-ins.ts` — or "" for the browser's own jar. */
  login: string;
  /** How far into `steps` a sign-in has already been looked for, so one is kept once — and where
   *  the next one can start: a second sign-in in the same tab is its own steps, not the first
   *  one's with everything done in between. */
  signInChecked: number;
  /** Set while a kept sign-in is being replayed, so the replay is not kept all over again. */
  signingIn: boolean;
  /** When the main frame last began a navigation — how an edit's full reload is told apart. */
  navigatedAt: number;
  /** The last picture the model was given of each page and size, small, for `look` to compare
   *  the next one against. See `pictureOf`. */
  looked: Map<string, Looked>;
}

/** One picture the model has been given, kept small enough to compare cheaply. */
interface Looked {
  turn: string;
  bitmap: Buffer;
  width: number;
  height: number;
}

/**
 * One conversation's browser: its tabs, which one is in front, and where its pane is.
 *
 * **Tabs, because one page was not enough to work in.** Comparing two things meant navigating
 * away from the first; a link that opened a new tab replaced the page it was clicked on; and the
 * person could not keep their own page open while he looked something up. So a browser holds
 * several, and exactly one is in front: the one the pane paints, the one the address bar shows,
 * and the one every act without a `tab` is about. The person and the model share that — a tab
 * the person switches to is the tab his next `read` reads, which is the same rule as the page.
 */
interface Browser {
  owner: string;
  tabs: Held[];
  active: Held | null;
  /** Where the renderer last put the pane, or null when no pane is showing it. */
  rect: Rect | null;
  /** How many tabs this browser has ever made, for naming the next. Never reused, so a closed
   *  tab's id cannot come back meaning a different page. */
  made: number;
  touched: number;
  /** Told when a tab opens. A click waits on this as well as on a navigation, because a link
   *  that opens a new tab moves nothing in the tab it was clicked in. */
  opened: Set<(tab: Held) => void>;
  /** The last tab opened, and when — for the click whose tab opened before it started listening,
   *  which is the usual order: the page asks for the window before the click's own answer is
   *  back in this process. */
  lastOpened: { tab: Held; at: number } | null;
}

const browsers = new Map<string, Browser>();
const listeners = new Set<(status: ViewStatus) => void>();

/** The conversation's browser, made empty if it has none yet. */
function browserFor(at: Target): Browser {
  const found = browsers.get(at.owner);
  if (found) {
    found.touched = Date.now();
    return found;
  }
  const made: Browser = {
    owner: at.owner,
    tabs: [],
    active: null,
    rect: null,
    made: 0,
    touched: Date.now(),
    opened: new Set(),
    lastOpened: null,
  };
  browsers.set(at.owner, made);
  return made;
}

/** The tab in front, opening a blank one when there is none — for the acts that make sense on
 *  an empty browser, which are placing it and sizing it. */
function frontOf(at: Target): Held {
  const browser = browserFor(at);
  return touch(browser.active) ?? (openTab(browser, { activate: true }) as Held);
}

/** Subscribe to status changes. The shell forwards these to the renderer, which draws the
 *  chrome — the address bar, the back button's enabled state, the spinner. */
export function onViewStatus(listener: (status: ViewStatus) => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/**
 * Put a conversation's view at a rectangle, creating it if this is the first time.
 *
 * Called on mount, on every pane resize and on every scroll of whatever contains the pane. It
 * is therefore the hot path and does as little as possible: an existing view whose bounds have
 * not moved is left entirely alone, because `setBounds` on a live web view forces a relayout of
 * the page inside it and doing that sixty times a second while somebody drags a splitter is
 * visible as jank in the page, not in the frame.
 */
export function place(at: Target, rect: Rect): ViewStatus {
  const browser = browserFor(at);
  const rounded = round(rect);
  browser.rect = rounded;
  /* Nothing is opened just because a pane is showing. It used to open a blank tab here, and a
   * pane re-measures on every resize and every overlay — so closing the last tab was followed at
   * once by a new blank one nobody had asked for, and the model was told there were no tabs a
   * moment before there was one again. An empty browser is a pane with an address bar. */
  const one = touch(browser.active);
  if (!one) return statusOf(browser);
  if (!one.attached) {
    const window = getMainWindow();
    if (!window || window.isDestroyed()) return statusOf(one);
    window.contentView.addChildView(one.contents);
    one.attached = true;
  }
  if (rounded.width < 1 || rounded.height < 1) {
    hide(at);
    return statusOf(one);
  }
  for (const other of browser.tabs) if (other !== one) rest(other);
  applyBounds(one, fitted(rounded, one.viewport));
  showNow(one);
  keepWarm(one);
  return statusOf(one);
}

/**
 * Set the bounds a view paints at — the one place `setBounds` is called.
 *
 * One door rather than three: `place`, `resize` and `hide` all want the same two invariants —
 * skip the call when nothing moved, and remember what was set — and inlining them was how the
 * viewport work nearly grew a second bookkeeping half that agreed with the first only by luck.
 *
 * It now carries the emulation too, and for the same reason. The drawn rectangle and the size
 * the page is laid out at are two halves of one decision (`fitted`), and they were briefly set
 * in different places: a pane resize moved the bounds and left the page laid out at the size
 * the *old* pane had implied, which is the bug this whole change exists to remove, reintroduced
 * one layer down.
 */
function applyBounds(one: Held, next: Placed): void {
  if (!same(one.bounds, next)) {
    one.contents.setBounds({ x: next.x, y: next.y, width: next.width, height: next.height });
    one.bounds = { x: next.x, y: next.y, width: next.width, height: next.height };
  }
  applyEmulation(one, next.scale);
}

/**
 * Lay the page out at the viewport, whatever size it is drawn at.
 *
 * `enableDeviceEmulation` is the same mechanism DevTools' device mode uses: `viewSize` is the
 * viewport the page sees — media queries, `innerWidth`, every breakpoint — and `scale` is how
 * much of the pane the result is painted into. Without it, a viewport larger than the pane was
 * simply cut down to the pane and reported as though it had held.
 *
 * Failure degrades honestly rather than loudly. If Chromium refuses the override the bounds are
 * still the letterboxed rectangle, so the page lays out at the drawn size — exactly the old
 * behaviour — and the status still carries the scale, so nothing claims a size it did not get.
 */
export interface Emulation {
  width: number;
  height: number;
  scale: number;
}

/**
 * What to do about the device override, given where a tab stands. Pure, so the rule can be held
 * to account without Electron.
 *
 * **Nothing at all until the page has a renderer.** Electron's `enableDeviceEmulation` reaches for
 * the main frame's widget without checking it exists, and a tab that has not loaded anything yet —
 * or whose renderer has died — has none: the call dereferences null and takes the whole app down
 * with SIGSEGV, no exception to catch. Kith crashed this way at 18:26 and 21:12 on 2026-10-21, both
 * times in the main process on `WebContents::EnableDeviceEmulation`, and a five-line Electron script
 * reproduces it: a fresh `WebContentsView`, the call, gone. After a restart every tab is fresh, so
 * the first `resize` an agent sent was enough. A tab with no renderer keeps its viewport, and the
 * override goes on when a document is ready (`dom-ready` in `watch`).
 */
export function emulationFor(
  tab: { live: boolean; viewport: { width: number; height: number } | null; emulated: Emulation | null },
  scale: number,
): { act: "none" } | { act: "disable" } | { act: "enable"; wanted: Emulation } {
  if (!tab.live) return { act: "none" };
  const wanted = tab.viewport ? { width: tab.viewport.width, height: tab.viewport.height, scale } : null;
  const now = tab.emulated;
  if (!wanted) return now ? { act: "disable" } : { act: "none" };
  if (now && now.width === wanted.width && now.height === wanted.height && now.scale === wanted.scale) {
    return { act: "none" };
  }
  return { act: "enable", wanted };
}

function applyEmulation(one: Held, scale: number): void {
  one.scale = scale;
  const contents = one.contents.webContents;
  if (contents.isDestroyed() || contents.isCrashed()) return;
  const step = emulationFor(one, scale);
  if (step.act === "none") return;
  const wanted = step.act === "enable" ? step.wanted : null;
  one.emulated = wanted;
  try {
    if (!wanted) {
      contents.disableDeviceEmulation();
      return;
    }
    contents.enableDeviceEmulation({
      // `desktop`, not `mobile`. `mobile` additionally turns on touch emulation and the mobile
      // viewport meta handling, which is a different question from "how wide is the window" and
      // is not what anybody asking for a phone-sized viewport of their own app means.
      screenPosition: "desktop",
      screenSize: { width: wanted.width, height: wanted.height },
      viewPosition: { x: 0, y: 0 },
      // 0 means "whatever this display uses", which keeps a retina capture retina.
      deviceScaleFactor: 0,
      viewSize: { width: wanted.width, height: wanted.height },
      scale: wanted.scale,
    });
  } catch {
    /* See the note above: the bounds alone are the old behaviour, which is a page laid out
     * small rather than a page laid out wrong. Nothing to say to the caller. */
  }
}

/**
 * Lay the page out at a viewport — a size, an aspect ratio, or back to the whole pane.
 *
 * This is the model's answer to "what does this look like on a phone": the view's own bounds
 * become the viewport, so media queries, JS width checks and every breakpoint see the real
 * size — emulation rather than a picture of it. It never touches Kith's window; the page is
 * letterboxed inside the pane it already lives in (`fitted`), and with no pane showing it the
 * resting bounds take the viewport instead, so a `look` with the tab shut comes back at the
 * size that was asked for.
 *
 * `width` and `height` are independent on purpose: "make it 390 wide" with the height left
 * alone is the call a model actually wants to make half the time. A preset fills both, and
 * wins when both arrive — a named size nobody has to reconstruct beats a half-remembered
 * number.
 */
export async function resize(
  at: Target,
  asked: {
    preset?: string | undefined;
    width?: number | undefined;
    height?: number | undefined;
    ratio?: string | undefined;
  },
): Promise<{ width: number; height: number } & ViewStatus> {
  const one = frontOf(at);
  const preset = String(asked.preset ?? "");
  const ratio = parseRatio(String(asked.ratio ?? ""));
  if (asked.ratio && !ratio) {
    throw new Error(
      `${asked.ratio} is not a ratio I can read. Write one as 16:9, 9:16, 4:3 — or as a number.`,
    );
  }
  const asksForSize =
    typeof asked.width === "number" || typeof asked.height === "number" || ratio > 0;

  let viewport: { width: number; height: number } | null;
  if (preset === "reset") {
    viewport = null;
  } else if (preset || asksForSize) {
    /* The size being changed *from*, so one dimension can be given and the other left alone.
     * A preset fills both; otherwise it is whatever is in force, and failing that the resting
     * size — never the pane, which would make the same call mean different things in different
     * layouts. */
    let base = { width: DEFAULT_BOUNDS.width, height: DEFAULT_BOUNDS.height };
    if (preset) {
      const named = VIEWPORT_PRESETS[preset];
      if (!named) {
        const known = [...Object.keys(VIEWPORT_PRESETS), "reset"].join(", ");
        throw new Error(`${preset} is not a size I know. The named sizes are: ${known}.`);
      }
      base = { ...named };
    } else if (one.viewport) {
      base = { ...one.viewport };
    }

    let width = typeof asked.width === "number" ? asked.width : base.width;
    let height = typeof asked.height === "number" ? asked.height : base.height;
    /* A ratio settles the dimension that was *not* named, so "1440 wide at 16:10" and "900 tall
     * at 4:3" both say the obvious thing. Given neither, it reshapes around the width, because
     * the width is the one a layout is actually designed against. */
    if (ratio > 0) {
      if (typeof asked.height === "number" && typeof asked.width !== "number") {
        width = height * ratio;
      } else {
        height = width / ratio;
      }
    }
    viewport = {
      width: clampDimension(width, VIEWPORT_RANGE.width),
      height: clampDimension(height, VIEWPORT_RANGE.height),
    };
  } else {
    // Nothing asked for. "Resize" with no size is how a model says "put it back", and the
    // answer says so rather than leaving him to wonder whether the call did anything.
    viewport = null;
  }

  const placed = setViewport(one, viewport);
  /* The size the page is **laid out** at, and separately how much of it is on screen.
   *
   * These were one number and it was the wrong one. A viewport bigger than the pane used to be
   * cut down to the pane while this still reported what had been asked for, so a model checking
   * a desktop layout inside a narrow pane was shown the mobile one and told it was desktop.
   * The page now genuinely lays out at `width × height`; `scale` says what fraction of that is
   * being painted, which is a fact about the picture rather than about the page.
   */
  const size = viewport ?? { width: placed.width, height: placed.height };
  // `scale` rides in on the status rather than being named here — one source for it, so the
  // number the pane draws and the number the answer carries cannot drift apart.
  return { width: size.width, height: size.height, ...statusOf(one) };
}

/** Lay one tab out at a viewport, or at the pane with none, and say where it went. */
function setViewport(one: Held, viewport: { width: number; height: number } | null): Placed {
  one.viewport = viewport;
  const pane = one.browser.active === one ? one.browser.rect : null;
  const placed = pane
    ? fitted(pane, viewport)
    : viewport
      ? { x: 0, y: 0, ...viewport, scale: 1 }
      : { ...DEFAULT_BOUNDS, scale: 1 };
  applyBounds(one, placed);
  announce(one);
  return placed;
}

/** A size as `look` and a script name one: a preset, or "390x844". */
export function viewportNamed(raw: string): { width: number; height: number } {
  const said = String(raw ?? "").trim().toLowerCase();
  const preset = VIEWPORT_PRESETS[said];
  if (preset) return { ...preset };
  const pair = /^(\d{3,4})\s*[x×]\s*(\d{3,4})$/.exec(said);
  if (pair) {
    return {
      width: clampDimension(Number(pair[1]), VIEWPORT_RANGE.width),
      height: clampDimension(Number(pair[2]), VIEWPORT_RANGE.height),
    };
  }
  throw new Error(`${raw} is not a size I know. Name a preset (${Object.keys(VIEWPORT_PRESETS).join(", ")}) or write one as 390x844.`);
}

/**
 * Take a view off the screen without destroying it.
 *
 * The distinction matters. A tab you switched away from must stop painting over the tab you
 * switched to — that is what this is for — but the page must still be *there* when you come
 * back, with its scroll position, its form contents and its login intact. Destroying and
 * recreating would be a reload, and a reload is how you lose a half-filled form.
 */
export function hide(at: Target): void {
  const browser = browsers.get(at.owner);
  if (!browser) return;
  for (const one of browser.tabs) rest(one);
  browser.rect = null;
}

/**
 * The latest picture of the page in front, for the pane to keep **underneath** the live view.
 *
 * ## Why there is always a picture, not one taken when it is needed
 *
 * The view has to get out of the way of anything Kith draws over the pane — a menu, the alerts
 * panel, a dialog — because it is composited above the whole window. Getting out of the way used
 * to leave a gray rectangle, so opening any menu anywhere looked like the browser breaking. The
 * next attempt took a picture at that moment and hid the view once the picture was back, and that
 * put the hide *behind* a capture: for as long as the capture took, the panel was under the page,
 * and when the shell was one that could not take it — an older shell asked by a newer interface —
 * the panel stayed under the page for as long as it was open.
 *
 * So the order is the other way round, which is how Claude's desktop app does its preview pane: a
 * picture is kept warm while the page is on screen (`keepWarm`), the pane paints it in the hole
 * *under* the view, and hiding is then only ever `hide` — immediate, owing nothing to a capture,
 * and revealing a page that looks like the one that was there a moment ago.
 */
export function frame(at: Target): Frame | null {
  return browsers.get(at.owner)?.active?.frame ?? null;
}

/** How often a page on screen is looked at for a new picture. Measured at 3–7ms a capture and
 *  under a millisecond to see that nothing changed, which is the usual answer; a second old is
 *  recent enough for a page seen under a menu. */
const FRAME_EVERY_MS = 1_000;
/** Before the first picture of a page just put on screen, a moment for it to paint. */
const FIRST_FRAME_MS = 250;

let framing: ReturnType<typeof setInterval> | null = null;
let frameSeq = 0;
const warming = new WeakSet<Held>();
const firstFrame = new WeakSet<Held>();

/** Keep pictures coming while this tab is on screen. One timer for every browser; it stops itself
 *  when nothing is on screen, so a closed Browser tab costs nothing. */
function keepWarm(one: Held): void {
  if (!one.frame && !firstFrame.has(one)) {
    firstFrame.add(one);
    setTimeout(() => {
      firstFrame.delete(one);
      void warm(one);
    }, FIRST_FRAME_MS);
  }
  if (framing) return;
  framing = setInterval(() => {
    let showing = false;
    for (const browser of browsers.values()) {
      const front = browser.active;
      if (!front || !onScreen(front)) continue;
      showing = true;
      void warm(front);
    }
    if (!showing && framing) {
      clearInterval(framing);
      framing = null;
    }
  }, FRAME_EVERY_MS);
}

/** A new picture of a tab on screen, when the page has changed since the last one. */
async function warm(one: Held): Promise<void> {
  const contents = one.contents.webContents;
  const pane = one.browser.rect;
  const drawn = one.bounds;
  if (warming.has(one) || contents.isDestroyed() || !pane || !drawn || !onScreen(one)) return;
  const window = getMainWindow();
  if (!window || window.isDestroyed() || !window.isVisible() || window.isMinimized()) return;
  warming.add(one);
  try {
    const image = await contents.capturePage();
    // Off the screen while it was being taken: whatever came back is not what the pane showed.
    if (!onScreen(one) || image.isEmpty()) return;
    const pixels = image.toBitmap();
    if (one.frame && one.pixels?.equals(pixels)) return;
    one.pixels = pixels;
    // Two pixels per point is sharp on a retina screen; more is bytes nobody sees.
    const sized = image.getSize().width > drawn.width * 2 ? image.resize({ width: drawn.width * 2 }) : image;
    one.frame = {
      seq: (frameSeq += 1),
      snapshot: `data:image/jpeg;base64,${sized.toJPEG(80).toString("base64")}`,
      x: drawn.x - pane.x,
      y: drawn.y - pane.y,
      width: drawn.width,
      height: drawn.height,
    };
    announce(one);
  } catch {
    /* A picture missed is the previous picture kept, which is nothing anybody can see. */
  } finally {
    warming.delete(one);
  }
}

/** One tab off the screen and back to its resting rectangle, so a screenshot still works while
 *  nobody is looking — see `DEFAULT_BOUNDS`. A viewport stays set when it is one: the resting
 *  bounds carry it, so a `look` answers at the size that was asked for. */
function rest(one: Held): void {
  applyBounds(one, restingBounds(one));
  hideNow(one);
  one.pixels = null;
}

/** The rectangle a view sits at when no pane is showing it: in the window, sized, and hidden —
 *  sized to the viewport when one is set, so the next `look` is a picture of the page at the
 *  size the model asked about rather than a size nobody chose. */
function restingBounds(one: Held): Placed {
  // Scale 1: nothing is showing it, so nothing constrains it, and a `look` at a viewport nobody
  // is watching should be the page at its own size rather than at some pane's leftovers.
  return one.viewport ? { x: 0, y: 0, ...one.viewport, scale: 1 } : { ...DEFAULT_BOUNDS, scale: 1 };
}

/** Every tab belonging to one conversation. For a conversation being deleted — otherwise its
 *  browser outlives it, holding renderer processes for a chat that no longer exists. */
export function forgetOwner(owner: string): void {
  const browser = browsers.get(owner);
  if (!browser) return;
  for (const one of browser.tabs) close(one);
  browsers.delete(owner);
}

/** Every live view, for the shell to tidy on quit. */
export function forgetAll(): void {
  for (const browser of browsers.values()) for (const one of browser.tabs) close(one);
  browsers.clear();
  if (framing) clearInterval(framing);
  framing = null;
  if (stage_ && !stage_.isDestroyed()) stage_.destroy();
  stage_ = null;
}

/** Off the window and shut, with any sign-in popup it opened — a popup outliving the page that
 *  was waiting for it is a window nothing will ever answer. */
function close(one: Held): void {
  detach(one);
  for (const popup of one.popups) if (!popup.isDestroyed()) popup.close();
  one.popups.clear();
  if (!one.contents.webContents.isDestroyed()) {
    inFlight.delete(one.contents.webContents.id);
    lastRequest.delete(one.contents.webContents.id);
    lastBegan.delete(one.contents.webContents.id);
    one.contents.webContents.close();
  }
  one.looked.clear();
  // A private tab's jar goes with the last tab using it — that is what private means here.
  const shared = [...browsers.values()].some((browser) =>
    browser.tabs.some((tab) => tab !== one && tab.partition === one.partition),
  );
  if (one.private && !shared) {
    hardened.delete(one.partition);
    void session.fromPartition(one.partition).clearStorageData().catch(() => undefined);
  }
}

export function status(at: Target): ViewStatus | null {
  const browser = browsers.get(at.owner);
  return browser ? statusOf(browser) : null;
}

// --------------------------------------------------------------------------- //
// Tabs
// --------------------------------------------------------------------------- //

/**
 * A new tab, in front unless it was asked for behind — which is what a middle-click and
 * `target=_blank` with a modifier mean, and how Chromium tells us (`background-tab`).
 *
 * Returns null at `MAX_TABS`: the caller decides what that means, because it means different
 * things — a link opens in the tab it was clicked in, a `+` says the browser is full.
 */
function openTab(
  browser: Browser,
  how: { url?: string; activate: boolean; private?: boolean; partition?: string; login?: string },
): Held | null {
  if (browser.tabs.length >= MAX_TABS) return null;
  /* A private tab gets a jar of its own, in memory only, gone when the tab closes: logged out when
   * the other tabs are logged in, or signed in as a second person beside the first. A tab a link
   * opens from a private tab shares that tab's jar, because the link was clicked in that session.
   * A login's tab gets that login's jar, which persists — see `sign-ins.ts`. */
  const partition = how.private
    ? `kith-private-${randomUUID()}`
    : how.login
      ? `${LOGIN_PARTITION}${how.login}`
      : (how.partition ?? BROWSER_PARTITION);
  const one = makeTab(browser, partition);
  // After the tab it was opened from, the way a browser does, so a run of links opened from one
  // page stays beside it rather than at the far end of the strip.
  const from = browser.active ? browser.tabs.indexOf(browser.active) : -1;
  browser.tabs.splice(from >= 0 ? from + 1 : browser.tabs.length, 0, one);
  if (how.url) {
    one.steps = [{ kind: "goto", url: how.url }];
    void loadInto(one, how.url);
  }
  if (how.activate || !browser.active) bringForward(browser, one);
  else rest(one);
  browser.lastOpened = { tab: one, at: Date.now() };
  for (const told of [...browser.opened]) told(one);
  announce(browser);
  return one;
}

/** Put a tab in front: it paints in the pane, the others rest behind it. */
function bringForward(browser: Browser, one: Held): void {
  const was = browser.active;
  browser.active = one;
  touch(one);
  // A picker left running on the tab being switched away from is an overlay nobody can see.
  if (was && was !== one) void stopPicking(was);
  for (const other of browser.tabs) if (other !== one) rest(other);
  const pane = browser.rect;
  if (pane && pane.width >= 1 && pane.height >= 1) {
    applyBounds(one, fitted(pane, one.viewport));
    showNow(one);
  } else {
    rest(one);
  }
}

/** Open a tab — blank, or at an address. The `+` in the strip, and `open` with `new_tab`. */
export async function newTab(at: Target, url = "", how: { private?: boolean } = {}): Promise<ViewStatus> {
  if (url) return navigate(at, url, { newTab: true, private: how.private === true });
  const browser = browserFor(at);
  if (!openTab(browser, { activate: true, private: how.private === true })) {
    return { ...statusOf(browser), failure: tabsFull(browser) };
  }
  return statusOf(browser);
}

/** Bring a tab to the front by its id. */
export function switchTab(at: Target, id: string): ViewStatus {
  const browser = browserFor(at);
  const one = browser.tabs.find((tab) => tab.id === id);
  if (!one) throw new Error(`There is no tab ${id || "with no name"}. ${tabList(browser)}`);
  bringForward(browser, one);
  announce(browser);
  return statusOf(browser);
}

/**
 * Close a tab — the one named, or the one in front.
 *
 * The tab to its right comes forward, or failing that the one to its left, which is what every
 * browser does and so what a person expects to be looking at next. Closing the last one leaves
 * the browser empty rather than closing the pane: the pane is Kith's, not the page's.
 */
export function closeTab(at: Target, id = ""): ViewStatus {
  const browser = browserFor(at);
  const one = id ? browser.tabs.find((tab) => tab.id === id) : browser.active;
  if (!one) {
    throw new Error(id ? `There is no tab ${id}. ${tabList(browser)}` : "No tab is open, so nothing was closed.");
  }
  const at_ = browser.tabs.indexOf(one);
  browser.tabs.splice(at_, 1);
  close(one);
  if (browser.active === one) {
    const next = browser.tabs[at_] ?? browser.tabs[at_ - 1] ?? null;
    browser.active = null;
    if (next) bringForward(browser, next);
  }
  announce(browser);
  return statusOf(browser);
}

/** The tabs, as a sentence — for a refusal that should say what *is* there. */
function tabList(browser: Browser): string {
  if (!browser.tabs.length) return "No tabs are open.";
  return `The tabs are: ${browser.tabs.map((tab) => `${tab.id} (${titleOf(tab) || "untitled"})`).join(", ")}.`;
}

function tabsFull(browser: Browser): string {
  return `${browser.tabs.length} tabs are open, which is as many as one conversation's browser holds. Close one first.`;
}

function titleOf(one: Held): string {
  const contents = one.contents.webContents;
  return contents.isDestroyed() ? "" : contents.getTitle() || contents.getURL();
}

// --------------------------------------------------------------------------- //
// Driving one
// --------------------------------------------------------------------------- //

/**
 * Go somewhere, and wait until it has arrived.
 *
 * Waiting is the point. The person's own click on the address bar wants the chrome to show a
 * spinner and then a title; the *model's* call wants an answer it can act on, and "I have begun
 * navigating" is not one. So both go through here and both get a settled page — inside
 * `ACT_BUDGET_MS`, however slow the page is.
 *
 * A failed navigation resolves rather than throwing. `ERR_NAME_NOT_RESOLVED` is a fact about
 * the page, not an error in the caller — the model should be told the host does not exist, in a
 * sentence, and carry on.
 *
 * `ERR_ABORTED` is not a failure at all, usually: it is what a navigation reports when a
 * redirect or a newer navigation replaced it, and the page that replaced it is the answer. The
 * one exception is an address that turned out to be a file download, which this browser refuses
 * — that is said, because "the page did not change" would otherwise be all anybody learned.
 */
export async function navigate(
  at: Target,
  url: string,
  how: { newTab?: boolean; private?: boolean; login?: string | undefined } = {},
): Promise<ViewStatus & { signed_in?: string }> {
  const browser = browserFor(at);
  const target = normalise(url);
  if (!target) return { ...statusOf(browser), failure: `${url} is not an address I can open.` };
  const login = how.login ? signIns.loginSlug(how.login) : "";
  if (how.login && !login) {
    return { ...statusOf(browser), failure: `"${how.login}" is not a login name I can use. Name it in letters and digits — "admin", "member".` };
  }
  let one = touch(browser.active);
  if (login) {
    /* A login's tab, rather than whichever tab is in front: the one already signed in as it if
     * there is one, otherwise a new tab on its jar. Asking for "admin" in a tab signed in as
     * somebody else would otherwise quietly act as them. */
    const mine = one?.login === login ? one : browser.tabs.find((tab) => tab.login === login);
    if (mine && !how.newTab) {
      bringForward(browser, mine);
      one = mine;
    } else {
      const opened = openTab(browser, { activate: true, login });
      if (!opened) return { ...statusOf(browser), failure: tabsFull(browser) };
      one = opened;
    }
  } else if (!one || how.newTab || how.private) {
    const opened = openTab(browser, { activate: true, private: how.private === true });
    if (!opened) return { ...statusOf(browser), failure: tabsFull(browser) };
    one = opened;
  }
  // An `open` starts a flow: what `save_test` writes out is everything from here.
  one.steps = [{ kind: "goto", url: target }];
  one.signInChecked = 0;
  const started = Date.now();
  await loadInto(one, target);
  await settle(one, ACT_BUDGET_MS - (Date.now() - started));
  const signed = one.login ? await signInAs(at, one) : "";
  announce(one);
  return { ...statusOf(one), ...(signed ? { signed_in: signed } : {}) };
}

/**
 * After a login's tab has loaded: sign it in from what was kept, if its sign-in form is showing.
 *
 * The form showing is the whole test, read off the page rather than guessed from the address: a
 * site that is still signed in shows its app and the steps are not touched; one whose session ran
 * out shows the form, and the steps that worked last time are put through it — no model rounds.
 */
async function signInAs(at: Target, one: Held): Promise<string> {
  const origin = originOf(one.contents.webContents.getURL());
  const as = `as ${one.login}`;
  if (!origin) return as;
  const site = new URL(origin).host;
  const saved = signIns.savedFor(one.login, origin);
  if (!saved) return `${as}, in its own cookies. No sign-in is kept for ${site} yet — sign in once in this tab and it will be.`;
  if ("why" in saved) return `${as}, but ${saved.why}. Sign in by hand and it is kept again.`;
  const first = saved.steps.find((step) => step.kind === "fill");
  if (!first || first.kind !== "fill") return as;
  if (!(await fieldShowing(one, first.key))) return `${as} — no sign-in form here, so the kept sign-in for ${site} was not needed.`;
  const started = Date.now();
  const failed = await replaySignIn(at, one, saved.steps);
  if (failed) {
    return `${as} — the kept sign-in for ${site} did not work (${failed}). Sign in by hand; what works is kept in its place.`;
  }
  const took = ((Date.now() - started) / 1000).toFixed(1);
  return `${as} — signed in with the kept sign-in for ${site} in ${took}s.`;
}

/**
 * A login's tab that has landed on its own sign-in form some other way than `open` — a click into
 * a page whose session had run out, a reload, a key — signs itself in again the same way.
 *
 * Measured, this is the usual way it happens: the session ends while he is working in the tab, the
 * next click lands on the form, and he types the password in again from the conversation. **Except
 * after a sign-out**: a click on "Log out" that lands on the form is the outcome he asked for, and
 * signing straight back in would make a working sign-out look broken. That is said instead.
 */
async function signInAgain(at: Target, one: Held, signingOut: boolean): Promise<string> {
  if (!one.login || one.signingIn) return "";
  const origin = originOf(one.contents.webContents.getURL());
  const saved = origin ? signIns.savedFor(one.login, origin) : null;
  if (!saved || "why" in saved) return "";
  const first = saved.steps.find((step) => step.kind === "fill");
  if (!first || first.kind !== "fill" || !(await fieldShowing(one, first.key))) return "";
  if (signingOut) {
    return `signed out — the kept sign-in for ${one.login} is not used after a sign-out; open with login "${one.login}" to sign in again`;
  }
  const started = Date.now();
  const failed = await replaySignIn(at, one, saved.steps);
  if (failed) return `signed out, and the kept sign-in for ${one.login} did not work (${failed}) — sign in by hand`;
  return `signed out (the session had ended) — signed in again as ${one.login} with the kept sign-in in ${((Date.now() - started) / 1000).toFixed(1)}s`;
}

/** Put a kept sign-in through the form on the page. "" when it got past the form, else why not. */
async function replaySignIn(at: Target, one: Held, steps: signIns.ReplayStep[]): Promise<string> {
  const from = steps.findIndex((step) => step.kind === "fill");
  one.signingIn = true;
  try {
    for (const [index, step] of steps.entries()) {
      if (index < from) continue;
      if (step.kind === "fill") await type(at, step.text, step.key);
      else if (step.kind === "select") await type(at, step.option, step.key);
      else if (step.kind === "click") await click(at, step.selector ? { selector: step.selector } : { text: step.name });
      else if (step.kind === "press") await press(at, step.key);
      else if (step.kind === "wait") {
        const waited = await waitFor(at, { text: step.text, selector: step.selector, url: step.url, gone: step.gone });
        if (!waited.found) return `step ${index - from + 1}: ${waited.waited}`;
      }
    }
  } catch (error) {
    return String((error as Error).message ?? error).split("\n")[0] ?? "a step failed";
  } finally {
    one.signingIn = false;
    // Its own steps are what was kept, not a new sign-in to keep.
    one.signInChecked = one.steps.length;
  }
  const secret = [...steps].reverse().find((step) => step.kind === "fill" && step.secret);
  if (secret && secret.kind === "fill" && (await fieldShowing(one, secret.key))) {
    return "the sign-in form was still there afterwards";
  }
  return "";
}

/**
 * Keep the sign-in a login's tab just got through, if it just got through one.
 *
 * Read off the page: a password was typed since the tab's last `open` and the field it went into
 * is not on the page any more. A wrong password or a second factor leaves the field there, so
 * nothing is kept until it is genuinely gone. What is kept starts at the first field filled after
 * the last navigation and ends with the act that submitted it — the steps that get past the form,
 * not the clicks that found it.
 */
async function keepSignIn(one: Held): Promise<string> {
  if (!one.login || one.signingIn) return "";
  const steps = one.steps;
  let secret = -1;
  for (let index = steps.length - 1; index >= one.signInChecked; index -= 1) {
    const step = steps[index];
    if (step?.kind === "fill" && step.secret) {
      secret = index;
      break;
    }
  }
  if (secret < 0) return "";
  const password = steps[secret] as Extract<Step, { kind: "fill" }>;
  if (await fieldShowing(one, password.key)) return "";
  const checked = one.signInChecked;
  one.signInChecked = steps.length;
  let lastGoto = -1;
  for (let index = secret; index >= 0; index -= 1) {
    if (steps[index]?.kind === "goto") {
      lastGoto = index;
      break;
    }
  }
  const from = Math.max(lastGoto + 1, checked);
  const start = steps.findIndex((step, index) => index >= from && (step.kind === "fill" || step.kind === "select"));
  if (start < 0 || start > secret) return "";
  const flow: signIns.ReplayStep[] = [];
  for (const step of steps.slice(start)) {
    if (step.kind === "fill") flow.push({ kind: "fill", by: step.by, key: step.key, text: step.text, secret: step.secret === true });
    else if (step.kind === "select") flow.push({ kind: "select", by: step.by, key: step.key, option: step.option });
    else if (step.kind === "click") {
      if (step.point) return `signed in as ${one.login}, but one of its clicks was at a point on the screen, so it was not kept`;
      flow.push({ kind: "click", role: step.role, name: step.name, selector: step.selector });
    } else if (step.kind === "press") flow.push({ kind: "press", key: step.key });
    else if (step.kind === "wait") flow.push(step);
  }
  const first = steps[start];
  const page = (first?.kind === "fill" && first.page) || password.page || one.contents.webContents.getURL();
  const origin = originOf(page);
  if (!origin) return "";
  const why = signIns.save(one.login, origin, page, flow);
  const site = new URL(origin).host;
  return why
    ? `signed in as ${one.login}, but ${why}`
    : `kept as ${one.login}'s sign-in for ${site} — open it with login "${one.login}" and it signs itself in from now on`;
}

/** Is the field a sign-in step names on the page — found the way `type` would find it? */
async function fieldShowing(one: Held, key: string): Promise<boolean> {
  if (!key) return false;
  try {
    const found = (await one.contents.webContents.executeJavaScript(focusField(key, "", true), false)) as Focused | { there: boolean };
    return "there" in found && found.there === true;
  } catch {
    return false;
  }
}

function originOf(raw: string): string {
  try {
    const url = new URL(raw);
    return url.protocol === "http:" || url.protocol === "https:" ? url.origin : "";
  } catch {
    return "";
  }
}

/** The cookie jar the tab in front uses — where a login copied from another browser belongs. */
export function partitionOf(at: Target): string {
  return browsers.get(at.owner)?.active?.partition ?? BROWSER_PARTITION;
}

/** Load an address into one tab and record how it went. Resolves when the load has answered —
 *  arrived, failed, or run out of time — and says nothing about settling, which is the caller's. */
async function loadInto(one: Held, target: string): Promise<void> {
  const started = Date.now();
  one.failure = "";
  announce(one);
  try {
    await load(one, target);
  } catch (error) {
    if (!aborted(error)) one.failure = (error as Error).message;
    else if (one.downloaded >= started) one.failure = downloadRefused(target);
  }
  announce(one);
}

export async function back(at: Target): Promise<ViewStatus> {
  return step(at, (contents) => {
    // `navigationHistory` is the API in this Electron; `webContents.goBack` still exists but is
    // the deprecated spelling and says nothing about whether it could.
    if (contents.navigationHistory.canGoBack()) contents.navigationHistory.goBack();
  });
}

export async function forward(at: Target): Promise<ViewStatus> {
  return step(at, (contents) => {
    if (contents.navigationHistory.canGoForward()) contents.navigationHistory.goForward();
  });
}

export async function reload(at: Target): Promise<ViewStatus> {
  return step(at, (contents) => contents.reload());
}

/** What a person would read on the page. `innerText`, for the reason `render-service` gives:
 *  it respects layout, so it skips hidden nodes and keeps the line breaks that make the result
 *  legible instead of one run-on paragraph — and then what the fields hold, which `innerText`
 *  never says (`pageText`).
 *
 *  Not a user gesture. Everything that *acts* on the page is run as one, because that is what a
 *  person's hand would be; reading is not, and a gesture handed to a page for a read is a few
 *  seconds in which its own scripts may open popups and write to the clipboard. */
export async function read(at: Target): Promise<{ text: string } & ViewStatus> {
  const one = required(at);
  await settle(one);
  const text = (await one.contents.webContents.executeJavaScript(pageText(), false)) as string;
  const trimmed =
    text.length > MAX_TEXT_CHARS
      ? `${text.slice(0, MAX_TEXT_CHARS)}\n… [truncated, ${text.length} chars total]`
      : text;
  return { text: trimmed, ...statusOf(one) };
}

/**
 * Click something, by what it says.
 *
 * Two halves. First the page is asked where the thing is — by text, by selector, or taken as
 * given — and scrolled to it, the way a person scrolls before they click; then the click is
 * delivered at that point and the answer says **what it actually hit**.
 *
 * Both halves used to be able to fail without saying so. Nothing scrolled, so a button below the
 * fold was located at a point outside the viewport, the click went to nothing, and the answer
 * said it had been clicked. And the answer named the element that was *found*, not the one on
 * top of it — so a click a cookie banner took was reported as a click on "Submit".
 *
 * Dispatched inside the page rather than through the widget. `Input.dispatchMouseEvent` and
 * `sendInputEvent` both go to the render widget, and a widget that is hidden accepts them and
 * drops them — no error, no effect. And hidden is the normal state: a browser has to be
 * driveable in a turn where nobody has the tab open. The cost is honest and worth naming: these
 * events carry `isTrusted: false`. Links, buttons and forms do not care — React and every other
 * framework listen for bubbling events, which these are — but something gated specifically on a
 * user gesture may refuse.
 */
export async function click(
  at: Target,
  where: {
    text?: string | undefined;
    selector?: string | undefined;
    ref?: string | undefined;
    x?: number | undefined;
    y?: number | undefined;
  },
): Promise<{ clicked: string; options: string[]; signed_in?: string } & ViewStatus> {
  const one = required(at);
  const contents = one.contents.webContents;
  let point: { x: number; y: number };
  let described: string;
  let covered = "";
  let role = "";

  if (typeof where.x === "number" && typeof where.y === "number") {
    point = { x: where.x, y: where.y };
    described = `${where.x},${where.y}`;
  } else {
    const found = (await contents.executeJavaScript(
      locate(where.selector ?? "", where.text ?? "", where.ref ?? ""),
      false,
    )) as Located;
    if ("stale" in found) throw await staleRef(one, found);
    if ("options" in found) return { clicked: "", options: found.options, ...statusOf(one) };
    if ("invalid" in found) throw new Error(`${found.invalid} is not a CSS selector I can use.`);
    if ("unreachable" in found) {
      throw new Error(
        `"${found.unreachable}" is on the page but could not be brought into view to click — it may be inside a panel that is closed or clipped.`,
      );
    }
    point = { x: found.x, y: found.y };
    described = found.label;
    covered = found.covered;
    role = found.role;
  }

  const since = Date.now();
  const hit = (await contents.executeJavaScript(dispatchClick(point.x, point.y), true)) as string | null;
  if (hit === null) {
    throw new Error(
      `Nothing on the page is at ${point.x},${point.y}, so nothing was clicked. \`read\` the page, or click by what it says.`,
    );
  }
  const opened = await settleAfterInput(one, since);
  recordStep(one, {
    kind: "click",
    role,
    name: covered ? "" : described,
    selector: where.selector ?? "",
    point: typeof where.x === "number" ? `${where.x},${where.y}` : "",
    openedTab: opened !== null,
  });
  const kept = (await keepSignIn(one)) || (await signInAgain(at, one, /\b(log|sign)\s*-?\s*out\b/i.test(described)));
  announce(one);
  const clicked = covered
    ? `${described} — but "${covered}" was on top of it and took the click`
    : opened
      ? `${described} — it opened in a new tab, ${opened.id}${opened.browser.active === opened ? ", now in front" : ", behind this one"}`
      : described;
  return { clicked, options: [], ...statusOf(one), ...(kept ? { signed_in: kept } : {}) };
}

/**
 * Type into the focused field, or into one named by its label, placeholder or a selector.
 *
 * Three steps, and each one can say no. `focusField` finds the field and selects what is in it
 * when one was named, so the text *replaces* it; then the text goes in through the main process's
 * `insertText`, the IME path — it fires `beforeinput` the way a keyboard does, so rich editors
 * that ignore a value being set (ProseMirror, Lexical, Slate) see it, and it survives fields that
 * reformat as you go; then `typed` checks it arrived, and tries the older ways if it did not.
 *
 * It used to do none of the checking. A field named by its `<label>` was not found, the miss was
 * discarded, and the text went into whatever happened to be focused — or into nothing, for a
 * rich-text editor — and every one of those answered as a success.
 */
export async function type(
  at: Target,
  text: string,
  into = "",
  ref = "",
): Promise<{ into: string } & ViewStatus> {
  const one = required(at);
  const contents = one.contents.webContents;
  const field = (await contents.executeJavaScript(focusField(into, ref), true)) as Focused;

  if ("stale" in field) throw await staleRef(one, field);
  if ("fields" in field) {
    const list = field.fields.length ? `The fields on the page are: ${field.fields.join(", ")}.` : "The page has no fields to type into.";
    throw new Error(`Nothing on the page is a field called "${into}", so nothing was typed. ${list}`);
  }
  if ("problem" in field) {
    if (field.problem === "notfield") {
      throw new Error(`${ref} is ${field.focused}, which is not a field, so nothing was typed. Pick a textbox from the list.`);
    }
    throw new Error(
      field.problem === "frame"
        ? "What has focus is inside an embedded frame, which typing cannot reach. Name the field with `into` if it is on the page itself."
        : `${field.focused ? `What has focus is ${field.focused}, which` : "Nothing has focus, and the page"} is not a field, so nothing was typed. Name one with \`into\`, or click it first.`,
    );
  }

  if (field.kind === "select") {
    const chosen = (await contents.executeJavaScript(chooseOption(text), true)) as {
      chose: string;
      choices: string[];
    };
    if (!chosen.chose) {
      throw new Error(`${field.name} is a list, and none of its choices is "${text}". It offers: ${chosen.choices.join(", ")}.`);
    }
    recordStep(one, { kind: "select", by: field.by, key: field.key, option: chosen.chose });
  } else {
    await contents.insertText(text);
    const result = (await contents.executeJavaScript(typed(text, field.before, !!into || !!ref), true)) as {
      landed: boolean;
    };
    if (!result.landed) {
      throw new Error(`${field.name} did not take the text — the page may be rejecting input there. \`look\` at it to see why.`);
    }
    recordStep(one, { kind: "fill", by: field.by, key: field.key, text, secret: field.secret, page: contents.getURL() });
  }
  await settle(one);
  announce(one);
  return { into: field.name, ...statusOf(one) };
}

/** A key that is an instruction rather than a character. Answers with `did`, what the key
 *  actually did — see `pressKey` for why that has to be asked rather than assumed. */
export async function press(at: Target, key: string): Promise<{ did: string; signed_in?: string } & ViewStatus> {
  const one = required(at);
  const named = KEYS[key];
  if (!named) throw new Error(`${key} is not a key this can press.`);
  const since = Date.now();
  const answer = (await one.contents.webContents.executeJavaScript(pressKey(named), true)) as {
    did: string;
    on: string;
  };
  await settleAfterInput(one, since);
  recordStep(one, { kind: "press", key });
  const kept = (await keepSignIn(one)) || (await signInAgain(at, one, false));
  announce(one);
  const on = answer.on ? ` on ${answer.on}` : "";
  const did = answer.did
    ? `${answer.did}`
    : `${key} reached the page${on}, and nothing further happens for it by default there`;
  return { did, ...statusOf(one), ...(kept ? { signed_in: kept } : {}) };
}

/** Scroll the page, or the panel inside it that actually scrolls. Answers with how far it really
 *  moved, so the bottom of a page is a `0` rather than a scroll that claims to have happened. */
export async function scroll(at: Target, by: number): Promise<{ moved: number } & ViewStatus> {
  const one = required(at);
  const answer = (await one.contents.webContents.executeJavaScript(scrollPage(by), true)) as {
    moved: number;
  };
  await settle(one);
  return { moved: answer.moved, ...statusOf(one) };
}

/** How long `wait` waits before saying it did not happen. Inside `ACT_BUDGET_MS`, with room for
 *  the settle around it. */
const WAIT_MS = 15_000;
const WAIT_POLL_MS = 150;

/**
 * Wait until something is true of the page: some text is on it, an element is drawn, or the
 * address has changed to what was expected — or, with `gone`, until it is not.
 *
 * Every other act waits for the page to *settle*, which is a guess about when the page is done.
 * A page that renders its answer after a fetch settles before the answer is there, and "the order
 * went through" was then a guess too. This is the check: say what should appear, and the answer
 * is whether it did. Which also makes it the assertion `save_test` writes out.
 *
 * A miss is an answer, not an error — `found: false` with what the page said instead — because
 * "the success message never appeared" is the finding.
 */
export async function waitFor(
  at: Target,
  what: {
    text?: string | undefined;
    selector?: string | undefined;
    url?: string | undefined;
    gone?: boolean | undefined;
    /** How long to wait, up to `WAIT_MS`. Zero asks once — a script's `visible`. */
    within?: number | undefined;
  },
): Promise<{ found: boolean; waited: string } & ViewStatus> {
  const one = required(at);
  const contents = one.contents.webContents;
  const text = String(what.text ?? "").trim();
  const selector = String(what.selector ?? "").trim();
  const url = String(what.url ?? "").trim();
  const gone = what.gone === true;
  if (!text && !selector && !url) throw new Error("wait needs something to wait for: text, a selector or a url.");
  const naming = url ? `the address containing "${url}"` : selector ? `\`${selector}\`` : `"${text}"`;

  const started = Date.now();
  const check = async (): Promise<boolean> => {
    if (url) return contents.getURL().includes(url);
    try {
      const answer = (await contents.executeJavaScript(seen(text, selector), false)) as boolean | "bad";
      if (answer === "bad") throw new SelectorError();
      return answer;
    } catch (error) {
      if (error instanceof SelectorError) throw new Error(`${selector} is not a CSS selector I can use.`);
      return false; // mid-navigation: the page it asked went away; the next poll asks the new one
    }
  };
  const limit = typeof what.within === "number" ? Math.max(0, Math.min(WAIT_MS, what.within)) : WAIT_MS;
  let found = false;
  for (;;) {
    if ((await check()) !== gone) {
      found = true;
      break;
    }
    if (Date.now() - started >= limit) break;
    await delay(WAIT_POLL_MS);
  }
  const took = ((Date.now() - started) / 1000).toFixed(1);
  // A look with no wait in it (`within: 0`) is a question, not something a saved test should check.
  if (limit > 0) recordStep(one, { kind: "wait", text, selector, url, gone });
  announce(one);
  if (found) {
    const said = url ? `${naming} came up` : gone ? `${naming} went away` : `${naming} appeared`;
    return { found, waited: `${said} after ${took}s`, ...statusOf(one) };
  }
  const didnt = url ? `${naming} did not come up` : gone ? `${naming} was still there` : `${naming} did not appear`;
  const now = url ? ` — it is ${contents.getURL()}` : "";
  return { found, waited: `${didnt} within ${(limit / 1000).toFixed(limit % 1000 ? 1 : 0)}s${now}`, ...statusOf(one) };
}

class SelectorError extends Error {}

/** How long after an edit the page has to start showing it before it is taken not to concern the
 *  page. A dev server's watcher and hot update are tens of milliseconds; this is for a slow one. */
const EDIT_REACTION_MS = 900;
/** The most an edit's hot update or reload is waited for once it has begun. */
const EDIT_SETTLE_MS = 3_000;

/**
 * What an edit did to the page in front, when that page is an app served from this machine.
 *
 * **The round this saves.** 56 times he edited a file and then, by hand, reloaded the tab, read
 * it, looked at it or asked for its errors — a round or three of the model to find out whether the
 * edit took. A dev server already knows: it pushes the change to the page within milliseconds, as a
 * hot update (a request for the new module) or a full reload (a navigation). So the edit's own
 * answer waits for that, briefly, and says what came of it.
 *
 * Silent when the page did not react — an edit to a file this page does not use, a backend file,
 * a page that is not an app being built — so an edit that has nothing to do with the browser costs
 * a fraction of a second and says nothing. `since` is when the write began, in this machine's
 * clock, so a hot update that beat this call here still counts.
 */
export async function afterEdit(
  at: Target,
  since: number,
): Promise<{ reacted: "" | "reloaded" | "updated"; took: number } & Partial<ViewStatus>> {
  const one = browsers.get(at.owner)?.active;
  const contents = one?.contents.webContents;
  if (!one || !contents || contents.isDestroyed() || !servedHere(contents.getURL())) return { reacted: "", took: 0 };
  const id = contents.id;
  const reacted = (): "" | "reloaded" | "updated" =>
    one.navigatedAt >= since ? "reloaded" : (lastBegan.get(id) ?? 0) >= since ? "updated" : "";
  const deadline = Date.now() + EDIT_REACTION_MS;
  while (!reacted() && Date.now() < deadline) await delay(25);
  const how = reacted();
  if (!how) return { reacted: "", took: 0 };
  if (how === "reloaded") {
    await settle(one);
  } else {
    const cap = Date.now() + EDIT_SETTLE_MS;
    while (Date.now() < cap) {
      if (!waitingSince(one, since) && Date.now() - (lastRequest.get(id) ?? 0) >= QUIET_MS) break;
      await delay(25);
    }
  }
  await contents.executeJavaScript(NEXT_FRAME, false).catch(() => undefined);
  touch(one);
  return { reacted: how, took: Date.now() - since, ...statusOf(one) };
}

/**
 * What has gone wrong out of sight in the tab in front: every problem it is holding with `all`,
 * or only the ones the model has not been told about yet. Either way they count as told.
 */
export function problems(at: Target, all = false): string[] {
  const one = browsers.get(at.owner)?.active;
  if (!one) return [];
  const fresh = all ? one.problems : one.problems.filter((problem) => problem.seq > one.reported);
  const newest = one.problems[one.problems.length - 1];
  if (newest) one.reported = Math.max(one.reported, newest.seq);
  return fresh.map((problem) => (problem.count > 1 ? `${problem.text} (×${problem.count})` : problem.text));
}

/** The flow the tab in front has recorded since its last `open`, for `save_test`. */
export function steps(at: Target): { steps: Step[]; tab: string; private: boolean } {
  const one = required(at);
  return { steps: [...one.steps], tab: one.id, private: one.private };
}

/**
 * The front tab's element list, for the answer to an act that may have changed the page.
 *
 * **What makes the next round unnecessary.** Most `click`s were followed by a `read` and most
 * `open`s by a `read` or a `look`, to find out what was there now — a round of the model each,
 * at seconds apiece, against milliseconds for this. With the list on the answer, the next act
 * can name what it wants by ref straight away.
 *
 * Said in full only when it differs from the list the model was last given for this tab, unless
 * `always` (a `read` is asked for, so it is answered in full). An answer is re-read on every later
 * round of a turn, so sixty unchanged lines on a click that opened nothing are paid for again and
 * again; "unchanged" is the same information in five words. And when only a few lines differ —
 * a menu opened, a field filled, a row added — it is those lines (`listChanges`), because the
 * difference *is* what the act did.
 *
 * Both short forms are said only against a list given **this turn** (`turn`). A list from an
 * earlier turn may have been folded out of what the model can see, and "unchanged" against a list
 * it no longer has is no answer. A caller that names no turn is taken to be the same one, which is
 * what this did before turns were said.
 *
 * `{}` when there is no page, or the page would not answer in time — an act's answer is never
 * held up or failed for the sake of its list.
 */
export async function elementsFor(at: Target, always = false, turn = ""): Promise<{ elements?: string }> {
  const one = browsers.get(at.owner)?.active;
  if (!one || one.contents.webContents.isDestroyed()) return {};
  const got = await listOf(one);
  if (!got) return {};
  const held = !turn || one.shownTurn === turn ? one.shownElements : "";
  one.shownElements = got.text;
  one.shownTurn = turn;
  if (!got.text) return { elements: "nothing on the page to click or type into" };
  if (always || !held) return { elements: got.text };
  if (got.text === held) return { elements: "unchanged — the list you were last given for this tab still holds" };
  return { elements: listChanges(held, got.text) ?? got.text };
}

/**
 * What changed between two element lists, as the lines that differ — or null when the whole list
 * says it better.
 *
 *     changed since the last list (the rest still holds):
 *     - e7 button "Sign in"
 *     + e31 button "Log out"
 *     ~ e12 textbox "Search" = "shoes"
 *
 * Lines are matched by ref, so an element whose state or value moved is one `~` line rather than
 * a removal and an addition; headings and the "… more" counts are matched by what they are. Null
 * when nothing but the order moved, when the changes are more than half the new list — a page
 * that navigated has new refs throughout, and a diff of everything is the list with noise on it —
 * and when saying the changes would take more characters than saying the list.
 */
export function listChanges(before: string, after: string): string | null {
  const keyOf = (line: string): string => {
    const ref = /^(e\d+) /.exec(line);
    if (ref) return ref[1] as string;
    if (/^… \d+ more above$/.test(line)) return "…above";
    if (/^… \d+ more further down$/.test(line)) return "…below";
    return line;
  };
  const was = new Map(before.split("\n").map((line) => [keyOf(line), line] as const));
  const now = after.split("\n");
  const kept = new Set(now.map(keyOf));
  const gone = [...was].filter(([key]) => !kept.has(key)).map(([, line]) => `- ${line}`);
  const moved: string[] = [];
  for (const line of now) {
    const old = was.get(keyOf(line));
    if (old === undefined) moved.push(`+ ${line}`);
    else if (old !== line) moved.push(`~ ${line}`);
  }
  const changes = [...gone, ...moved];
  if (!changes.length || changes.length * 2 > now.length) return null;
  const said = `changed since the last list (the rest still holds):\n${changes.join("\n")}`;
  // Measured on small pages, a diff of a five-line list was longer than the list. Only when it
  // is the shorter way to say it.
  return said.length < after.length ? said : null;
}

/** Refs handed out so far, across every tab, so no two pages ever share one — see `REFS`. */
let refsIssued = 0;
/** How long a list may take. A DOM walk of an ordinary page is a few milliseconds; this is for
 *  the page that is mid-navigation and answers nothing. */
const LIST_MS = 1_500;

async function listOf(one: Held): Promise<Elements | null> {
  const contents = one.contents.webContents;
  /* Where each element was written, on a page served from this machine — an app being built,
   * whose source is on this disk. A site on the internet has no source here to point at. */
  const local = servedHere(contents.getURL());
  try {
    const got = (await Promise.race([
      contents.executeJavaScript(elements(refsIssued, local), false),
      delay(LIST_MS).then(() => null),
    ])) as Elements | null;
    if (!got || typeof got.text !== "string") return null;
    refsIssued = Math.max(refsIssued, Number(got.next) || 0);
    if (!local || !got.where) return got;
    const found = await sourcesFor(got.where);
    const lines = got.text.split("\n");
    for (const [index, said] of Object.entries(found)) {
      const at = Number(index);
      if (lines[at] !== undefined) lines[at] = `${lines[at]} @${said}`;
    }
    return { ...got, text: lines.join("\n") };
  } catch {
    return null;
  }
}

/** Is this page served from this machine — `localhost`, `127.0.0.1` and the like? */
function servedHere(raw: string): boolean {
  try {
    return isLoopback(new URL(raw).hostname);
  } catch {
    return false;
  }
}

/** A ref that names nothing now, said with what *is* there — the list is the useful half of the
 *  miss, the same way `click`'s options are. Counted as given, so the next answer can say
 *  "unchanged" against it. */
async function staleRef(one: Held, stale: Stale): Promise<Error> {
  const what = stale.role ? ` (${stale.role}${stale.name ? ` "${stale.name}"` : ""})` : "";
  const why =
    stale.why === "unknown"
      ? `${stale.stale} is not a ref on this page — refs belong to the page they were listed on, and this one has changed since.`
      : stale.why === "hidden"
        ? `${stale.stale}${what} is on the page but not drawn right now — in a closed menu or panel, perhaps.`
        : `${stale.stale}${what} is not on the page any more, or more than one thing now goes by its name.`;
  const now = await listOf(one);
  if (!now) return new Error(why);
  one.shownElements = now.text;
  return new Error(`${why} Nothing was done. What is there now:\n${now.text || "nothing to click or type into"}`);
}

/** At most this many steps in one recording — a flow longer than this is several tests. */
const MAX_STEPS = 200;

function recordStep(one: Held, step: Step): void {
  if (one.steps.length >= MAX_STEPS) return;
  one.steps.push(step);
}

/**
 * A PNG of the page as it stands.
 *
 * Still worth having with a live view in the pane, for the case the view cannot cover: a turn
 * running when no window is open, or a model that wants to *look* at something the person is
 * not currently watching. Returned as base64 because the caller is the Python server over
 * loopback JSON, and it writes the bytes to a file the model can read.
 */
export async function shot(
  at: Target,
  crop: (Rect & { label?: string }) | null = null,
): Promise<{ png: string; width: number; height: number } & ViewStatus> {
  const one = required(at);
  await settle(one);
  return capture(one, crop);
}

/** One picture a `look` hands back: the PNG, unless nothing changed since the last one the model
 *  was given — see `pictureOf` — and what to tell it about that. */
export interface Picture {
  png: string;
  width: number;
  height: number;
  /** The size it was taken at, when a `look` asked for several: "phone 390×844". */
  size?: string;
  /** Said instead of a picture: nothing has changed since the last one. */
  same?: string;
  /** Said with a picture of only part of the page: what changed, and where. */
  changed?: string;
}

/** The most sizes one `look` takes. Each is a picture he reads; four is a phone, a tablet, a
 *  laptop and a desktop. */
const MAX_LOOK_SIZES = 4;

/**
 * A whole-page `look`, at the tab's own size or at several.
 *
 * **Several sizes in one call** because "resize, look, resize, look, resize back" was the most
 * common run of browser calls there was — 91 resizes, nearly every one a phone and a desktop either
 * side of a look — and each step a round of the model. The tab is laid out at each size in turn,
 * pictured, and put back as it was, so the person's pane ends where it started.
 */
export async function lookAt(
  at: Target,
  how: { sizes?: string[] | undefined; turn?: string | undefined; whole?: boolean | undefined } = {},
): Promise<{ pictures: Picture[] } & ViewStatus> {
  const one = required(at);
  await settle(one);
  const sizes = (how.sizes ?? []).filter(Boolean);
  if (sizes.length > MAX_LOOK_SIZES) throw new Error(`A look takes up to ${MAX_LOOK_SIZES} sizes at once.`);
  if (!sizes.length) return { pictures: [await pictureOf(one, how)], ...statusOf(one) };
  const wanted = sizes.map((size) => ({ size, viewport: viewportNamed(size) }));
  const was = one.viewport;
  const pictures: Picture[] = [];
  try {
    for (const { size, viewport } of wanted) {
      setViewport(one, viewport);
      await laidOut(one);
      const label = VIEWPORT_PRESETS[size.trim().toLowerCase()] ? `${size.trim().toLowerCase()} ${viewport.width}×${viewport.height}` : `${viewport.width}×${viewport.height}`;
      pictures.push({ ...(await pictureOf(one, how)), size: label });
    }
  } finally {
    setViewport(one, was);
  }
  return { pictures, ...statusOf(one) };
}

/** After a change of viewport: two frames for the layout, and a moment for anything it fetched —
 *  the larger image a wider layout asks for. Bounded, because a page that polls never goes quiet. */
async function laidOut(one: Held): Promise<void> {
  const contents = one.contents.webContents;
  const since = Date.now();
  await contents.executeJavaScript(NEXT_FRAME, false).catch(() => undefined);
  while (Date.now() - since < 700) {
    if (!waitingSince(one, since) && Date.now() - Math.max(since, lastRequest.get(contents.id) ?? 0) >= QUIET_MS) break;
    await delay(25);
  }
  await contents.executeJavaScript(NEXT_FRAME, false).catch(() => undefined);
}

/** How small a picture is kept to compare the next against. Wide enough that a changed button is
 *  several pixels, narrow enough that comparing is a millisecond. */
const COMPARE_WIDTH = 320;
/** How different a pixel has to be to count — over the noise a re-rendered gradient makes. */
const PIXEL_TOLERANCE = 40;
/** A change this small is a cursor blinking in a field, not something anybody is asking about. */
const BLINK_PIXELS = 3;
/** Past this share of the page, the whole picture is sent: a crop of most of a page is the page. */
const CROP_SHARE = 0.4;
/** Pages and sizes remembered per tab. */
const MAX_LOOKED = 6;

/**
 * The whole page as a picture, compared with the last one the model was given of it.
 *
 * **Why compare.** He looks again after every edit to see whether it took, and the answer is very
 * often the picture he already has — thousands of tokens to learn nothing moved. So the last
 * picture of each page and size is kept, small, and the new one held against it. Nothing changed:
 * no picture, and a sentence saying so. A small part changed: a picture of that part, and where it
 * is. Most of it changed, or `whole` asked for it: the page.
 *
 * Only against a picture given **this turn**, for the reason `elementsFor` gives for its list: the
 * one from an earlier turn may have been set down to save room, and "unchanged" against a picture
 * he no longer has tells him nothing.
 */
async function pictureOf(one: Held, how: { turn?: string | undefined; whole?: boolean | undefined }): Promise<Picture> {
  const { image, width, height } = await grab(one, null);
  const turn = how.turn ?? "";
  const key = `${one.contents.webContents.getURL()}|${width}x${height}`;
  const small = image.resize({ width: Math.min(COMPARE_WIDTH, width) });
  const { width: w, height: h } = small.getSize();
  const bitmap = small.toBitmap();
  const before = one.looked.get(key);
  one.looked.delete(key);
  one.looked.set(key, { turn, bitmap, width: w, height: h });
  if (one.looked.size > MAX_LOOKED) {
    const oldest = one.looked.keys().next().value;
    if (oldest !== undefined) one.looked.delete(oldest);
  }
  const whole = (): Picture => ({ png: image.toPNG().toString("base64"), width, height });
  if (!turn || !before || before.turn !== turn || before.width !== w || before.height !== h) return whole();

  const box = changedBox(before.bitmap, bitmap, w, h);
  const sized = `${width}×${height}`;
  if (!box || box.pixels <= BLINK_PIXELS) {
    return {
      png: "",
      width,
      height,
      same: `nothing has changed since your last look at this page at ${sized}${box ? " but a cursor blinking" : ""}, so no picture was sent`,
    };
  }
  const share = (box.width * box.height) / (w * h);
  if (how.whole || share > CROP_SHARE) return whole();

  // Back up to the page's own pixels, with a margin of the page around it — see `padded`.
  const scale = width / w;
  const region = padded({ x: box.x * scale, y: box.y * scale, width: box.width * scale, height: box.height * scale }, DEFAULT_PAD);
  const x = Math.max(0, Math.floor(region.x));
  const y = Math.max(0, Math.floor(region.y));
  const crop = {
    x,
    y,
    width: Math.max(1, Math.min(width - x, Math.ceil(region.width))),
    height: Math.max(1, Math.min(height - y, Math.ceil(region.height))),
  };
  return {
    png: image.crop(crop).toPNG().toString("base64"),
    width: crop.width,
    height: crop.height,
    changed:
      `only part of the page changed since your last look at ${sized}: the ${crop.width}×${crop.height} at ${crop.x},${crop.y}. ` +
      "This picture is that part — the rest is as you saw it. `look` with whole: true for all of it.",
  };
}

/** The smallest box holding every pixel that differs between two pictures of the same size, in
 *  their own pixels, and how many differ — or null when none do. Both are BGRA. */
export function changedBox(
  a: Buffer,
  b: Buffer,
  width: number,
  height: number,
): { x: number; y: number; width: number; height: number; pixels: number } | null {
  let left = width;
  let top = height;
  let right = -1;
  let bottom = -1;
  let pixels = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const i = (y * width + x) * 4;
      const d =
        Math.abs((a[i] ?? 0) - (b[i] ?? 0)) +
        Math.abs((a[i + 1] ?? 0) - (b[i + 1] ?? 0)) +
        Math.abs((a[i + 2] ?? 0) - (b[i + 2] ?? 0));
      if (d <= PIXEL_TOLERANCE) continue;
      pixels += 1;
      if (x < left) left = x;
      if (x > right) right = x;
      if (y < top) top = y;
      if (y > bottom) bottom = y;
    }
  }
  if (!pixels) return null;
  return { x: left, y: top, width: right - left + 1, height: bottom - top + 1, pixels };
}

/** The capture itself, for callers that have already settled the page. `snap` settled, then
 *  found its element, and settling a second time inside the same call was another twelve
 *  seconds on the clock of an act that has to answer inside `ACT_BUDGET_MS`. */
async function capture(
  one: Held,
  crop: (Rect & { label?: string }) | null,
): Promise<{ png: string; width: number; height: number } & ViewStatus> {
  const { image, width, height } = await grab(one, crop);
  return { png: image.toPNG().toString("base64"), width, height, ...statusOf(one) };
}

/** The picture itself, at the page's own pixels, for `capture` to encode or `pictureOf` to compare. */
async function grab(
  one: Held,
  crop: (Rect & { label?: string }) | null,
): Promise<{ image: Electron.NativeImage; width: number; height: number }> {
  const contents = one.contents.webContents;

  /* A `look` exists so a turn can see a page nobody is watching, which is what makes the view's
   * resting bounds load-bearing rather than cosmetic — see `DEFAULT_BOUNDS`. */
  const box = one.contents.getBounds();
  /* **Page pixels and painted pixels are two different things now**, and a crop is given in the
   * first. The page lays out at the viewport (`applyEmulation`) and is painted at `scale` of
   * that, so an element the page says is at 1400,300 is painted at 1400×scale, 300×scale — and
   * a capture rectangle in the page's own numbers would have cut out the wrong part of it. */
  const scale = one.emulated?.scale ?? 1;
  const pageWidth = one.viewport?.width ?? box.width;
  const pageHeight = one.viewport?.height ?? box.height;

  let region: Rect | null = null;
  if (crop) {
    const left = Math.max(0, Math.min(pageWidth, crop.x));
    const top = Math.max(0, Math.min(pageHeight, crop.y));
    const right = Math.max(left, Math.min(pageWidth, crop.x + crop.width));
    const bottom = Math.max(top, Math.min(pageHeight, crop.y + crop.height));
    const x = Math.round(left * scale);
    const y = Math.round(top * scale);
    // Held inside the widget after rounding. `capturePage` answers a region that reaches past
    // its own bounds with an empty image, and a blank PNG written to a file is the failure this
    // whole path is written to avoid — the model reads it and concludes the page is empty.
    region = {
      x: Math.min(x, Math.max(0, box.width - 1)),
      y: Math.min(y, Math.max(0, box.height - 1)),
      width: Math.max(1, Math.min(box.width - x, Math.round((right - left) * scale))),
      height: Math.max(1, Math.min(box.height - y, Math.round((bottom - top) * scale))),
    };
  }

  /* `capturePage`, not `Page.captureScreenshot`.
   *
   * The debugger was the first attempt and it hangs: a screenshot command waits for a new
   * compositor frame, and a parked view produces one only when something changes. `capturePage`
   * asks the compositor for the current surface instead and answers immediately.
   */
  try {
    const take = () => (region ? contents.capturePage(region) : contents.capturePage());
    // On screen, the pane's own surface is copied. Off it, the tab is lent to the stage first.
    const image = onScreen(one) ? await take() : await onStage(one, take);
    /* Resized to the **page's** own pixels, not the widget's.
     *
     * It used to target the widget's width, which was the same number until a viewport could be
     * drawn smaller than it is laid out. It is not the same number any more: a 1920-wide page
     * painted into a 1100-pixel pane captures at 1100×dpr, and throwing that down to 1100 spends
     * the retina pixels that were the only thing making the shrunken page legible. The target is
     * what the page thinks it is — full size where the display can pay for it, and never an
     * upscale of pixels that were never there.
     */
    const target = Math.round(region ? region.width / scale : pageWidth);
    const native = image.getSize();
    if (native.width < 1 || native.height < 1) throw new Error("the page gave an empty picture");
    const sized = native.width > target ? image.resize({ width: target }) : image;
    const out = sized.getSize();
    return { image: sized, width: out.width, height: out.height };
  } catch (error) {
    /* Said, in a sentence carrying the alternative. A blank PNG written to a file is far worse
     * than a refusal: the model reads it, spends thousands of tokens on nothing, and concludes the
     * page is empty. */
    throw new Error(
      "The screenshot could not be taken — `read` gives the page's text, which works either way. " +
        `(${(error as Error).message})`,
    );
  }
}

/** Is this tab painted in a pane right now — the front tab of a browser a pane is showing? */
function onScreen(one: Held): boolean {
  const pane = one.browser.rect;
  return one.browser.active === one && !!pane && pane.width >= 1 && pane.height >= 1;
}

/**
 * Take a picture of a tab nobody is looking at.
 *
 * **A hidden view has no surface to copy**, and Chromium says so — "Current display surface not
 * available", or `UnknownVizError` once it has navigated while hidden. That made `look` the one
 * act that needed the Browser tab on screen, so checking a layout meant putting a page in front of
 * the person, or not checking it.
 *
 * So the tab is lent to a stage for the few frames a capture takes: a window of its own, shown but
 * fully transparent, ignoring the mouse, never focused. Measured at 11–50ms, with the page's state
 * untouched, whether Kith's own window is showing or not. Parking the view off the edge of Kith's
 * window does not work — nothing is composited there — and showing it *under* Kith's page is not
 * possible, because a child view always paints above the window's own contents.
 *
 * One at a time, so two captures never fight over one stage.
 */
function onStage<T>(one: Held, work: () => Promise<T>): Promise<T> {
  const run = stageQueue.then(async () => {
    const stage = stageWindow();
    const main = getMainWindow();
    const bounds = one.bounds ?? { ...DEFAULT_BOUNDS };
    stage.setBounds({ x: 0, y: 0, width: bounds.width, height: bounds.height });
    if (!stage.isVisible()) stage.showInactive();
    if (one.attached && main && !main.isDestroyed()) main.contentView.removeChildView(one.contents);
    stage.contentView.addChildView(one.contents);
    one.contents.setBounds({ x: 0, y: 0, width: bounds.width, height: bounds.height });
    showNow(one);
    try {
      await one.contents.webContents.executeJavaScript(NEXT_FRAME, false);
      return await work();
    } finally {
      hideNow(one);
      stage.contentView.removeChildView(one.contents);
      if (main && !main.isDestroyed()) {
        main.contentView.addChildView(one.contents);
        one.attached = true;
      } else {
        one.attached = false;
      }
      one.contents.setBounds({ x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height });
      // A pane may have started showing this tab while it was away; put it where the pane wants it.
      if (onScreen(one) && one.browser.rect) {
        one.bounds = null;
        applyBounds(one, fitted(one.browser.rect, one.viewport));
        showNow(one);
      }
      if (!stage.contentView.children.length) stage.hide();
    }
  });
  stageQueue = run.catch(() => undefined);
  return run;
}

let stageQueue: Promise<unknown> = Promise.resolve();
let stage_: BrowserWindow | null = null;

function stageWindow(): BrowserWindow {
  if (stage_ && !stage_.isDestroyed()) return stage_;
  stage_ = new BrowserWindow({
    show: false,
    frame: false,
    transparent: true,
    hasShadow: false,
    focusable: false,
    skipTaskbar: true,
    resizable: false,
    // A page laid out at a desktop viewport is wider than a laptop's screen, and macOS would
    // otherwise shrink the stage to fit — and the page with it.
    enableLargerThanScreen: true,
    width: DEFAULT_BOUNDS.width,
    height: DEFAULT_BOUNDS.height,
    webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false },
  });
  stage_.setIgnoreMouseEvents(true);
  stage_.setOpacity(0);
  return stage_;
}

/**
 * A picture of **one thing on the page**, found by what it says or by a selector.
 *
 * The cheap half of the pair below. A `look` is the whole page and costs a few thousand tokens
 * to read; most questions about a page are about one component of it — does this card wrap, is
 * this button the right colour, what does the header actually look like — and a picture of the
 * rest of the page is tokens spent on everything that was not asked about.
 *
 * Padded, deliberately, and the padding is not a rounding allowance. A component cropped exactly
 * to its own box is a component with no context: you cannot see that it is too close to the
 * thing above it, or that it is overlapping its neighbour, which is most of what anybody is
 * looking for. A margin of the page around it is what makes the picture answer the question.
 *
 * The failure path is `click`'s, for the same reason: a selector that matched nothing comes back
 * with the list of what is on the page rather than with nothing at all.
 */
export async function snap(
  at: Target,
  where: {
    selector?: string | undefined;
    text?: string | undefined;
    ref?: string | undefined;
    pad?: number | undefined;
  },
): Promise<
  { png: string; width: number; height: number; selector: string; label: string; options: string[] } & ViewStatus
> {
  const one = required(at);
  await settle(one);
  const pad = clampPad(where.pad);
  const contents = one.contents.webContents;
  const found = (await contents.executeJavaScript(
    boxOf(where.selector ?? "", where.text ?? "", where.ref ?? ""),
    false,
  )) as
    | { x: number; y: number; width: number; height: number; selector: string; label: string }
    | { options: string[] }
    | { invalid: string }
    | Stale;

  if ("stale" in found) throw await staleRef(one, found);
  if ("invalid" in found) throw new Error(`${found.invalid} is not a CSS selector I can use.`);
  if ("options" in found) {
    return {
      png: "",
      width: 0,
      height: 0,
      selector: "",
      label: "",
      options: found.options,
      ...statusOf(one),
    };
  }

  /* A frame first. Finding the element may have scrolled it into view, and the compositor's
   * current surface is the one from *before* the scroll until the page paints again — so a crop
   * taken at once is the right rectangle of the wrong picture. Bounded, because a view nobody is
   * looking at may never paint at all, and that case is `capture`'s to report. */
  await contents.executeJavaScript(NEXT_FRAME, false);
  const shrunk = await capture(one, padded(found, pad));
  return {
    png: shrunk.png,
    width: shrunk.width,
    height: shrunk.height,
    selector: found.selector,
    label: found.label,
    options: [],
    ...statusOf(one),
  };
}

/**
 * Hand the person an inspector, and take what they point at.
 *
 * ## Why this is a person's verb and not the model's
 *
 * `snap` above already crops to a selector, and a model has `read` to find selectors with. What
 * a model cannot do is know which of nine cards on the page is *the one you meant* — and the
 * round trips spent narrowing that down ("the third one", "no, the one below it") are the
 * expensive part of asking about a page at all. Pointing at it is one gesture and settles it.
 *
 * So this is on the fixed IPC channel the pane's own chrome uses, next to back and reload, and
 * it is not an act the `browser` tool has: the model cannot start it. A page being picked over is a
 * page somebody is looking at, with their hand on the mouse.
 *
 * ## What it injects, and why that is allowed
 *
 * An overlay drawn *inside the page* — an outline that follows the pointer and a label naming
 * what is under it. This is Kith's own script, the same door `read`, `click` and `type` already
 * go through — there is still no act that runs arbitrary script in the page. It
 * is inert: `pointer-events: none` on everything drawn, capture-phase listeners that take every
 * part of the click and stop it reaching the page, and it removes itself on the way out however
 * it ends.
 *
 * Resolves with `cancelled` on Escape, on a click outside the document, and on a minute passing
 * — a picker left running is an overlay on a page somebody has walked away from.
 */
export async function pick(
  at: Target,
  pad?: number,
): Promise<
  {
    cancelled: boolean;
    png: string;
    width: number;
    height: number;
    selector: string;
    label: string;
    tag: string;
  } & ViewStatus
> {
  const one = required(at);
  const padding = clampPad(pad);
  const empty = {
    cancelled: true,
    png: "",
    width: 0,
    height: 0,
    selector: "",
    label: "",
    tag: "",
  };

  let chosen: Picked | null = null;
  try {
    chosen = (await one.contents.webContents.executeJavaScript(picker(), true)) as Picked | null;
  } catch (error) {
    /* A navigation mid-pick destroys the world the promise was living in, and that is the
     * ordinary way for this to end badly rather than an error worth a sentence: the person
     * clicked a link instead of picking. */
    void error;
    return { ...empty, ...statusOf(one) };
  }
  if (!chosen) return { ...empty, ...statusOf(one) };

  const shrunk = await capture(one, padded(chosen, padding));
  return {
    cancelled: false,
    png: shrunk.png,
    width: shrunk.width,
    height: shrunk.height,
    selector: chosen.selector,
    label: chosen.label,
    tag: chosen.tag,
    ...statusOf(one),
  };
}

/** What the page answers with when somebody points at something. Named rather than inline
 *  because `pick` has to hold it across an await, and an inline shape on a `null`-initialised
 *  variable narrows to `null` before the assignment ever happens. */
interface Picked extends Rect {
  selector: string;
  label: string;
  tag: string;
}

/** Take the picker off the page from outside it — the pane unmounting, the tab being switched
 *  away from. Without this an overlay outlives the thing that started it, and the page is left
 *  with an outline following a pointer nobody is pointing. */
export async function unpick(at: Target): Promise<void> {
  const browser = browsers.get(at.owner);
  if (browser) await Promise.all(browser.tabs.map(stopPicking));
}

async function stopPicking(one: Held): Promise<void> {
  if (one.contents.webContents.isDestroyed()) return;
  try {
    await one.contents.webContents.executeJavaScript(
      "(() => { if (window.__kithPick) window.__kithPick.stop(null); return true; })()",
      true,
    );
  } catch {
    /* The page went away, which is the thing this was trying to achieve. */
  }
}

/** Room around a picked element, in page pixels. Bounded because a padding larger than the page
 *  is a crop of the whole page dressed up as a crop of one thing. */
const PAD_RANGE = [0, 400] as const;
const DEFAULT_PAD = 24;

function clampPad(value: number | undefined): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return DEFAULT_PAD;
  return Math.min(PAD_RANGE[1], Math.max(PAD_RANGE[0], Math.round(value)));
}

/** An element's box with room around it. Clamped at the top and left so padding never pulls the
 *  rectangle off the page, which `capturePage` answers to with an empty image. */
function padded(box: Rect, pad: number): Rect {
  const x = Math.max(0, box.x - pad);
  const y = Math.max(0, box.y - pad);
  return {
    x,
    y,
    width: box.width + (box.x - x) + pad,
    height: box.height + (box.y - y) + pad,
  };
}

// --------------------------------------------------------------------------- //
// The plumbing
// --------------------------------------------------------------------------- //

function makeTab(browser: Browser, partition: string): Held {
  makeRoom(browser);
  harden(partition);
  const contents = new WebContentsView({
    webPreferences: {
      // The browser's own session, never the person's and never Kith's. See the module comment.
      // One for every conversation: two conversations are two tabs of one profile — see
      // `Target` for why cookies deliberately do not follow the owner.
      partition,
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      nodeIntegrationInSubFrames: false,
      webviewTag: false,
      webSecurity: true,
      allowRunningInsecureContent: false,
      // A view on a tab the person is not looking at is hidden, and Chromium throttles hidden
      // contents. That is normally right and is wrong here: a page mid-login or mid-upload has
      // to keep going while they read something else.
      backgroundThrottling: false,
      spellcheck: true,
    },
  });
  browser.made += 1;
  const one: Held = {
    id: `t${browser.made}`,
    browser,
    owner: browser.owner,
    partition,
    private: partition.startsWith("kith-private-"),
    problems: [],
    reported: 0,
    steps: [],
    touched: Date.now(),
    contents,
    attached: false,
    failure: "",
    viewport: null,
    bounds: null,
    emulated: null,
    live: false,
    scale: 1,
    popups: new Set(),
    downloaded: 0,
    frame: null,
    pixels: null,
    stoppedAt: 0,
    shownElements: "",
    shownTurn: "",
    login: partition.startsWith(LOGIN_PARTITION) ? partition.slice(LOGIN_PARTITION.length) : "",
    signInChecked: 0,
    signingIn: false,
    navigatedAt: 0,
    looked: new Map(),
  };
  /* In the window from the start, sized, and hidden.
   *
   * **A view that is not a child of anything has no compositor**, and without one Chromium has
   * nowhere to raster: `Page.captureScreenshot` returns empty data and dispatched input reaches
   * no widget. Both fail silently, which is how this took three attempts to find — a click that
   * located its target and did nothing, and a screenshot that wrote a blank file.
   *
   * So attach immediately rather than on the first `place`. It is invisible until a pane asks
   * for it, and by then the page has already loaded and can be read and clicked. Which is the
   * behaviour a `look` needs anyway: a turn with no window open still gets a real picture.
   */
  const window = getMainWindow();
  if (window && !window.isDestroyed()) {
    window.contentView.addChildView(contents);
    one.attached = true;
  }
  applyBounds(one, { ...DEFAULT_BOUNDS, scale: 1 });
  hideNow(one);
  watch(one);
  return one;
}

/**
 * Close something to make room for one more live page, when the app is holding `MAX_VIEWS`.
 *
 * Least recently spoken to, not oldest opened: insertion order made the browser you had had open
 * all afternoon the cheapest thing to close. And never what is on screen while there is any other
 * choice — a pane somebody is reading does not get touched, because nothing is said to it while
 * they scroll with their own hand, so by age alone the page in front of them was the stalest
 * thing here.
 *
 * So, in order: a whole browser nobody is showing, then a tab behind the front one. Evicting
 * loses the page's place, not its login — cookies live in the partition and outlive any view.
 */
function makeRoom(making: Browser): void {
  const live = [...browsers.values()].reduce((sum, one) => sum + one.tabs.length, 0);
  if (live < MAX_VIEWS) return;
  let quiet: Browser | null = null;
  for (const one of browsers.values()) {
    if (one === making || one.rect !== null || !one.tabs.length) continue;
    if (!quiet || one.touched < quiet.touched) quiet = one;
  }
  if (quiet) {
    forgetOwner(quiet.owner);
    return;
  }
  let stale: Held | null = null;
  for (const one of browsers.values()) {
    for (const tab of one.tabs) {
      if (tab === one.active) continue;
      if (!stale || tab.touched < stale.touched) stale = tab;
    }
  }
  if (stale) closeTab({ owner: stale.owner }, stale.id);
}

/**
 * Everything a page in here may not do, set once on the partition.
 *
 * The permission handlers are the interesting ones. A page in a pane the person is looking at
 * could plausibly ask for a camera, and the answer is still no: this is a browser for reading and
 * using pages, not a device. Saying no in the handler rather than by prompting means there is no
 * dialog for a page to badger somebody into accepting.
 */
function harden(partition: string): void {
  if (hardened.has(partition)) return;
  hardened.add(partition);
  const target = session.fromPartition(partition);

  target.webRequest.onBeforeRequest({ urls: ["*://*/*"] }, (details, callback) => {
    // **Kith's own server, under any name.** A page that can reach the backend is a page reaching
    // Kith's API from inside Kith, which is the one address that must be unreachable from here —
    // see `reachesKith` for why that has to be judged by port and not by origin.
    //
    // Other loopback addresses are allowed on purpose, and this is a deliberate departure from
    // `render-service`'s blanket refusal. That one renders a URL a *model* chose, where the
    // whole risk is being talked into fetching something local; this is a browser a *person*
    // is driving, and the first thing anybody does with it is open the app they are building
    // on `localhost:5173`. Refusing that would be refusing the use case.
    const refused = reachesKith(details.url, KITH_PORTS);
    // A socket is open for as long as the page is — a dev server's hot-reload channel — so it is
    // never "in flight" in the sense of a page still waiting for an answer.
    if (!refused && details.resourceType !== "webSocket") began(details.webContentsId, details.id);
    callback({ cancel: refused });
  });

  target.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  target.setPermissionCheckHandler(() => false);
  // Downloads go nowhere. Nothing in Kith serves files a page saved, and a save dialog opening
  // over the app from a page in a tab is not something anybody asked for.
  //
  // Said, though, rather than swallowed. A link that turns out to be a file used to do nothing
  // at all — to the person clicking it and to the model opening it — which reads as a broken
  // link rather than as a browser that declines to save files.
  target.on("will-download", (event, item, source) => {
    event.preventDefault();
    const one = [...browsers.values()]
      .flatMap((browser) => browser.tabs)
      .find((view) => view.contents.webContents === source);
    if (!one) return;
    one.downloaded = Date.now();
    one.failure = downloadRefused(item.getFilename() || item.getURL());
    announce(one);
  });

  /* Requests that failed, attributed to the tab that made them. A 4xx or 5xx, or a request that
   * never got an answer at all. Not the favicon — every dev server 404s it and it is nobody's
   * bug — and not an abort, which is a navigation replacing a request, not a failure. */
  target.webRequest.onCompleted((details) => {
    ended(details.webContentsId, details.id);
    if (details.statusCode < 400 || /\/favicon\.ico(\?|$)/.test(details.url)) return;
    noteProblem(details.webContentsId, "network", `${details.method} ${shortUrl(details.url)} → ${details.statusCode}`);
  });
  target.webRequest.onErrorOccurred((details) => {
    ended(details.webContentsId, details.id);
    if (details.error === "net::ERR_ABORTED") return;
    const why = details.error === "net::ERR_BLOCKED_BY_CLIENT" ? "blocked — that is Kith's own server" : details.error;
    noteProblem(details.webContentsId, "network", `${details.method} ${shortUrl(details.url)} → ${why}`);
  });
}

/**
 * Requests each page has waiting, by web contents: request id → when it began. And when each
 * page last began or finished one. This is how an input knows the page is still answering it —
 * a click that fetched and has not rendered yet — rather than guessing with a fixed sleep.
 */
const inFlight = new Map<number, Map<number, number>>();
const lastRequest = new Map<number, number>();
/** When each page last *began* a request — what tells an edit's hot update from silence. */
const lastBegan = new Map<number, number>();
/** A request older than this is the page's own business — a long poll, a stream — and not one a
 *  click is waiting on. Also what bounds the map for a page whose requests never finish. */
const BACKGROUND_REQUEST_MS = 30_000;

function began(contentsId: number | undefined, id: number): void {
  if (contentsId === undefined) return;
  const now = Date.now();
  let held = inFlight.get(contentsId);
  if (!held) inFlight.set(contentsId, (held = new Map()));
  for (const [old, at] of held) if (now - at > BACKGROUND_REQUEST_MS) held.delete(old);
  held.set(id, now);
  lastRequest.set(contentsId, now);
  lastBegan.set(contentsId, now);
}

function ended(contentsId: number | undefined, id: number): void {
  if (contentsId === undefined) return;
  inFlight.get(contentsId)?.delete(id);
  lastRequest.set(contentsId, Date.now());
}

/** Is the page still waiting on a request it began at or after `since`? */
function waitingSince(one: Held, since: number): boolean {
  const held = inFlight.get(one.contents.webContents.id);
  if (!held) return false;
  for (const at of held.values()) if (at >= since) return true;
  return false;
}

/** Every problem any tab has had, numbered in order across the app so "since" means one thing. */
let problemSeq = 0;
const MAX_PROBLEMS = 60;

function noteProblem(contentsId: number | undefined, kind: Problem["kind"], text: string): void {
  if (contentsId === undefined) return;
  const one = [...browsers.values()]
    .flatMap((browser) => browser.tabs)
    .find((tab) => !tab.contents.webContents.isDestroyed() && tab.contents.webContents.id === contentsId);
  if (one) recordProblem(one, kind, text);
}

function recordProblem(one: Held, kind: Problem["kind"], text: string): void {
  const clipped = text.length > 300 ? `${text.slice(0, 300)}…` : text;
  problemSeq += 1;
  const last = one.problems[one.problems.length - 1];
  if (last && last.text === clipped) {
    last.count += 1;
    last.seq = problemSeq;
    return;
  }
  one.problems.push({ seq: problemSeq, kind, text: clipped, count: 1 });
  if (one.problems.length > MAX_PROBLEMS) one.problems.splice(0, one.problems.length - MAX_PROBLEMS);
}

/** An address short enough to read in a list: no query string, the host kept. */
function shortUrl(raw: string): string {
  try {
    const url = new URL(raw);
    const path = url.pathname.length > 80 ? `${url.pathname.slice(0, 80)}…` : url.pathname;
    return `${url.host}${path}`;
  } catch {
    return raw.slice(0, 100);
  }
}

/**
 * Would this address reach Kith's own server?
 *
 * **By port, on every loopback name — not by origin.** It compared origins, and origins are
 * spellings: the block was `http://127.0.0.1:8611`, and `http://localhost:8611` is a different
 * origin for the same server. That one serves Kith's whole interface with the API token written
 * into the page, so opening it loaded Kith, signed in, inside a pane the model drives — settings,
 * permission mode and all, a click away from a page that talked him into it.
 *
 * So any loopback host counts: `localhost` and its subdomains, all of `127.0.0.0/8`, `0.0.0.0`,
 * `::1` and the IPv4-mapped forms. The URL parser has already turned `2130706433` and `0x7f.1`
 * into `127.0.0.1` by the time this sees them. A *name* that resolves to loopback cannot be
 * judged here — nothing is resolved yet — and is the server's to refuse: it answers only to the
 * hosts it expects (`kith/api/auth.py`).
 */
export function reachesKith(raw: string, ports: ReadonlySet<string>): boolean {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return false;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:" && url.protocol !== "ws:" && url.protocol !== "wss:") {
    return false;
  }
  const secure = url.protocol === "https:" || url.protocol === "wss:";
  const port = url.port || (secure ? "443" : "80");
  return ports.has(port) && isLoopback(url.hostname);
}

function isLoopback(hostname: string): boolean {
  const host = hostname.toLowerCase().replace(/\.$/, "");
  if (host === "localhost" || host.endsWith(".localhost")) return true;
  if (host === "0.0.0.0" || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
  // IPv6 arrives bracketed: `[::1]`, `[::]`, and 127/8 mapped into IPv6 as `[::ffff:7fxx:xxxx]`.
  return host === "[::1]" || host === "[::]" || /^\[::ffff:7f[0-9a-f]{2}:[0-9a-f]{1,4}\]$/.test(host);
}

/** What the person and the model are told when an address is a file. */
function downloadRefused(name: string): string {
  return `${name} is a file download, and this browser does not save files.`;
}

/** A navigation something else cut short — a redirect, a newer navigation, a download. */
function aborted(error: unknown): boolean {
  const failed = error as { errno?: number; code?: string; message?: string };
  return failed?.errno === -3 || failed?.code === "ERR_ABORTED" || /ERR_ABORTED/.test(String(failed?.message ?? ""));
}

const hardened = new Set<string>();

/** Where a login's jar lives: `persist:kith-login-admin`. Persistent, like the browser's own, so a
 *  login stays signed in across restarts; one per login, so two can be signed in side by side. */
const LOGIN_PARTITION = "persist:kith-login-";

/** At most this many sign-in popups per page. Enough for a login that opens a second window for
 *  two-factor; few enough that a page cannot bury the app in windows. */
const MAX_POPUPS = 2;

/** Report a status change whenever the page does something the chrome draws. */
function watch(one: Held): void {
  const contents = one.contents.webContents;
  // Written out rather than looped: to TypeScript each event name is a separate overload, so a
  // loop over them is a call whose argument is a union no single overload accepts.
  const changed = () => announce(one);
  // Cleared before it is announced, so the status that says "arrived" does not still carry the
  // failure of the page before it.
  contents.on("did-navigate", () => {
    one.failure = "";
  });
  /* The renderer the device override lives in. A tab has none until its first document, and
   * calling `enableDeviceEmulation` before then crashes the app — see `emulationFor`. Set again on
   * every document, not only the first: a navigation can land in a new renderer process, which
   * starts without the override while `emulated` still says it is there. */
  contents.on("dom-ready", () => {
    one.live = true;
    one.emulated = null;
    applyEmulation(one, one.scale);
  });
  contents.on("render-process-gone", () => {
    one.live = false;
    one.emulated = null;
  });
  contents.on("did-start-navigation", (details) => {
    const said = details as unknown as { isMainFrame?: boolean; isSameDocument?: boolean };
    if (said.isMainFrame !== false && !said.isSameDocument) one.navigatedAt = Date.now();
  });
  contents.on("did-start-loading", changed);
  contents.on("did-stop-loading", () => {
    one.stoppedAt = Date.now();
  });
  contents.on("did-stop-loading", changed);
  contents.on("did-navigate", changed);
  contents.on("did-navigate-in-page", changed);
  contents.on("page-title-updated", changed);
  /* Console errors, uncaught exceptions included — Chromium logs those as errors, and an unhandled
   * promise rejection as "Uncaught (in promise)". Errors only: warnings are what every framework
   * prints in development, and a model told about each one stops reading the list. */
  contents.on("console-message", (event, ...legacy: unknown[]) => {
    const said = event as unknown as { level?: string | number; message?: string; sourceId?: string; lineNumber?: number };
    const level = said.level ?? legacy[0];
    if (level !== "error" && level !== 3) return;
    const message = String(said.message ?? legacy[1] ?? "");
    const source = String(said.sourceId ?? legacy[3] ?? "");
    const where = source && !source.startsWith("data:") ? ` (${shortUrl(source)}:${said.lineNumber ?? legacy[2] ?? "?"})` : "";
    recordProblem(one, "console", `${message}${where}`);
  });
  contents.on("did-fail-load", (_event, code, description, url, isMainFrame) => {
    // A subframe failing is the web being the web. Only the main frame is worth saying.
    if (!isMainFrame) return;
    // -3 is ERR_ABORTED: a redirect, a navigation that replaced this one, or a download. None of
    // them is the page failing, and saying so put a failure under a page that loaded fine.
    if (code === -3) return;
    one.failure = `${description || `error ${code}`}${url ? ` (${url})` : ""}`;
    announce(one);
  });
  /* A link that would open a new tab opens a new tab — in front for an ordinary click, behind for
   * a middle-click (`background-tab`). It used to become a navigation in this one, because there
   * was one page and no strip; that replaced the page the link was on, which is the page anybody
   * opening a link in a new tab meant to keep. Past `MAX_TABS` it still does, in this tab.
   *
   * **A scripted popup is the exception, because it is almost always a sign-in.** "Continue with
   * Google" opens a small window and waits for it to post the result back to `window.opener`.
   * Turned into a navigation, the page that was waiting is gone and the login can never finish —
   * so every sign-in built that way was impossible here. Chromium tells the two apart for us:
   * `new-window` is `window.open` with features, a link with `target=_blank` is `foreground-tab`.
   *
   * The popup is a real window over Kith, in the same partition (so what it signs into holds for
   * the page), under the same `harden` as everything else in it. The model cannot drive it; it
   * is the person's, like the login it exists for.
   */
  contents.setWindowOpenHandler(({ url, disposition }) => {
    if (disposition === "new-window" && one.popups.size < MAX_POPUPS && normalise(url)) {
      const parent = getMainWindow();
      return {
        action: "allow",
        overrideBrowserWindowOptions: {
          ...(parent && !parent.isDestroyed() ? { parent } : {}),
          width: 520,
          height: 700,
          autoHideMenuBar: true,
          webPreferences: {
            sandbox: true,
            contextIsolation: true,
            nodeIntegration: false,
            nodeIntegrationInSubFrames: false,
            webviewTag: false,
            webSecurity: true,
            allowRunningInsecureContent: false,
          },
        },
      };
    }
    const address = normalise(url);
    if (
      address &&
      !openTab(one.browser, {
        url: address,
        activate: disposition !== "background-tab",
        partition: one.partition,
      })
    ) {
      void loadInto(one, address);
    }
    return { action: "deny" };
  });
  /* The keys a person expects a browser to answer, taken before the page sees them — the page
   * has focus, so Kith's own window never hears these. New tab, close tab, next and previous. */
  contents.on("before-input-event", (event, input) => {
    if (input.type !== "keyDown") return;
    const key = input.key.toLowerCase();
    const at = ownerOf(one);
    if (input.meta && !input.shift && key === "t") {
      event.preventDefault();
      void newTab(at);
    } else if (input.meta && !input.shift && key === "w") {
      event.preventDefault();
      closeTab(at, one.id);
    } else if (input.control && key === "tab") {
      event.preventDefault();
      const tabs = one.browser.tabs;
      const next = tabs[(tabs.indexOf(one) + (input.shift ? tabs.length - 1 : 1)) % tabs.length];
      if (next && next !== one) switchTab(at, next.id);
    }
  });
  contents.on("did-create-window", (popup) => {
    one.popups.add(popup);
    popup.on("closed", () => one.popups.delete(popup));
    // A popup opening more popups is not a sign-in any more.
    popup.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  });
}

/** Tell the chrome. Always the conversation's whole browser — its front tab and its strip — because
 *  a background tab's title changing is a change to the strip even though the page in front did
 *  not move. */
function announce(from: Held | Browser): void {
  const snapshot = statusOf(from);
  for (const listener of listeners) listener(snapshot);
}

/** The browser as the chrome and the model see it: the tab in front, and the list of them. */
function statusOf(from: Held | Browser): ViewStatus {
  const browser = "tabs" in from ? from : from.browser;
  const one = browser.active;
  const tabs = browser.tabs.map(
    (tab): TabSummary => {
      const contents = tab.contents.webContents;
      return contents.isDestroyed()
        ? { id: tab.id, title: "", url: "", loading: false, private: tab.private, login: tab.login }
        : {
            id: tab.id,
            title: contents.getTitle(),
            url: contents.getURL(),
            loading: contents.isLoading(),
            private: tab.private,
            login: tab.login,
          };
    },
  );
  const blank = {
    owner: browser.owner,
    url: "",
    title: "",
    loading: false,
    canGoBack: false,
    canGoForward: false,
    failure: "",
    viewport: null,
    scale: 1,
    tab: one?.id ?? "",
    tabs,
    frame: one?.frame?.seq ?? 0,
  };
  if (!one) return blank;
  const contents = one.contents.webContents;
  if (contents.isDestroyed()) return { ...blank, failure: "this view is gone", viewport: one.viewport };
  return {
    ...blank,
    url: contents.getURL(),
    title: contents.getTitle(),
    loading: contents.isLoading(),
    canGoBack: contents.navigationHistory.canGoBack(),
    canGoForward: contents.navigationHistory.canGoForward(),
    failure: one.failure,
    viewport: one.viewport,
    scale: one.emulated?.scale ?? 1,
  };
}

/** The tab in front, for an act that needs a page. */
function required(at: Target): Held {
  const one = touch(browsers.get(at.owner)?.active ?? undefined);
  if (!one || one.contents.webContents.isDestroyed()) {
    throw new Error(
      "Nothing is open in this conversation's browser yet. `open` a page first.",
    );
  }
  one.browser.touched = Date.now();
  return one;
}

/** Mark a view as spoken to, so eviction can tell it from one nobody is using. Returns what it
 *  was given, so it can wrap a lookup rather than needing a line of its own at each one. */
function touch(one: Held | null | undefined): Held | undefined {
  if (one) one.touched = Date.now();
  return one ?? undefined;
}

/** The target a held view answers to. For the places that have the view and need its address —
 *  a popup being turned into a navigation, for one. */
function ownerOf(one: Held): Target {
  return { owner: one.owner };
}

/** Back, forward, reload — something that starts a navigation, so it waits for one to start the
 *  way a click does. `settle` straight after `goBack` saw a page that had not begun loading yet,
 *  waited its moment, and answered with the URL being left. */
async function step(
  at: Target,
  act: (contents: Electron.WebContents) => void,
): Promise<ViewStatus & { signed_in?: string }> {
  const one = required(at);
  act(one.contents.webContents);
  await settleAfterInput(one);
  const again = await signInAgain(at, one, false);
  announce(one);
  return { ...statusOf(one), ...(again ? { signed_in: again } : {}) };
}

/** Off the screen, still alive. `setVisible` is guarded because it has not always existed on
 *  `View`, and there is no bounds-based fallback: a zero rectangle would take the page's layout
 *  with it, which is the thing `DEFAULT_BOUNDS` exists to prevent. */
function hideNow(one: Held): void {
  const view = one.contents as unknown as { setVisible?: (value: boolean) => void };
  if (typeof view.setVisible === "function") view.setVisible(false);
}

/** Back on the screen, for a pane that is showing it. */
function showNow(one: Held): void {
  const view = one.contents as unknown as { setVisible?: (value: boolean) => void };
  if (typeof view.setVisible === "function") view.setVisible(true);
}

function detach(one: Held): void {
  const window = getMainWindow();
  if (one.attached && window && !window.isDestroyed()) {
    window.contentView.removeChildView(one.contents);
  }
  one.attached = false;
}

/**
 * Settle after something that *might* navigate.
 *
 * A click on a link returns before Chromium has begun loading anything, so `settle` sees a page
 * that is not loading, waits its moment and reports the old URL — and the answer says the click
 * landed on a page that has not moved, which reads as the click having missed. This gives a
 * navigation a short window to start, and then waits for it properly.
 *
 * **When nothing navigates, it waits for the page to go quiet, not for a fixed time.** It used to
 * give every input the whole 1.2-second window and then `SETTLE_MS` on top, so a click that
 * opened a menu cost the same 1.66 seconds as one that loaded a page — and a click whose `fetch`
 * took two seconds was answered before the fetch came back. Now it is done once `INPUT_MIN_MS`
 * has passed (a link's navigation has announced itself well before then), no request the input
 * set off is still waiting, and the page has had `QUIET_MS` without a new one. Never longer than
 * `INPUT_SETTLE_MS`, which is what it always took before, so a page that polls forever costs
 * what every click used to.
 */
async function settleAfterInput(one: Held, since = Date.now()): Promise<Held | null> {
  const contents = one.contents.webContents;
  /* A navigation in this tab, or a new tab — a `target=_blank` link moves nothing where it was
   * clicked, so waiting on this tab alone read "opened in a new tab" as "nothing happened". A tab
   * that opened before this started listening counts: that is the ordinary order. */
  const early = one.browser.lastOpened;
  const started = await new Promise<"here" | Held | null>((resolve) => {
    if (early && early.at >= since) return resolve(early.tab);
    if (contents.isDestroyed()) return resolve(null);
    const done = (answer: "here" | Held | null) => {
      clearTimeout(timer);
      clearInterval(poll);
      contents.off("did-start-navigation", navigating);
      one.browser.opened.delete(opened);
      resolve(answer);
    };
    const quiet = (): boolean => {
      if (contents.isDestroyed()) return true;
      const now = Date.now();
      if (now - since < INPUT_MIN_MS || waitingSince(one, since)) return false;
      return now - Math.max(since, lastRequest.get(contents.id) ?? 0) >= QUIET_MS;
    };
    const timer = setTimeout(() => done(null), INPUT_SETTLE_MS);
    const poll = setInterval(() => {
      if (quiet()) done(null);
    }, 25);
    const navigating = () => done("here");
    const opened = (tab: Held) => done(tab);
    contents.on("did-start-navigation", navigating);
    one.browser.opened.add(opened);
  });
  if (started === "here") await settle(one);
  else if (started) {
    // Its load was begun before the tab was announced, so it is either loading now or done.
    await delay(100);
    await settle(started);
  }
  return started && started !== "here" ? started : null;
}

/** Wait for the page to stop loading, then a moment more. Bounded, because a page that streams
 *  for ever — a chat, a live feed — never stops loading and must not hold a call open. `most`
 *  is what is left of the act's budget, for a caller that has already spent some of it.
 *
 *  The moment is counted from when the page *stopped*, not from now. Every `read`, `look`,
 *  `scroll` and `type` used to sleep `SETTLE_MS` on pages that had finished loading minutes
 *  earlier — 450ms of nothing on over half of all calls. */
function settle(one: Held, most = SETTLE_WAIT_MS): Promise<void> {
  const contents = one.contents.webContents;
  const wait = Math.max(0, Math.min(SETTLE_WAIT_MS, most - SETTLE_MS));
  if (!contents.isDestroyed() && !contents.isLoading()) {
    return delay(Math.max(0, SETTLE_MS - (Date.now() - one.stoppedAt)));
  }
  if (contents.isDestroyed() || wait === 0) return delay(SETTLE_MS);
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      contents.off("did-stop-loading", done);
      void delay(SETTLE_MS).then(resolve);
    };
    const timer = setTimeout(() => {
      contents.off("did-stop-loading", done);
      resolve();
    }, wait);
    contents.on("did-stop-loading", done);
  });
}

function load(one: Held, url: string): Promise<void> {
  const contents = one.contents.webContents;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error(`${url} did not finish loading in ${LOAD_TIMEOUT_MS / 1000}s — what follows is the page as it stands`)),
      LOAD_TIMEOUT_MS,
    );
    contents
      .loadURL(url)
      .then(() => resolve())
      .catch((error: Error) => reject(error))
      .finally(() => clearTimeout(timer));
  });
}

/** What a person types, turned into something loadable. A bare host means `https`, because
 *  guessing beats refusing them, and anything that is not http(s) is refused outright. */
function normalise(raw: string): string {
  const wanted = String(raw ?? "").trim();
  if (!wanted) return "";
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(wanted) ? wanted : `https://${wanted}`;
  try {
    const parsed = new URL(withScheme);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.toString() : "";
  } catch {
    return "";
  }
}

const delay = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/** Two frames, or 150ms, whichever comes first — a hidden page may paint no frames at all. */
const NEXT_FRAME =
  "new Promise((resolve) => { requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))); setTimeout(() => resolve(false), 150); })";

const round = (rect: Rect): Rect => ({
  x: Math.round(rect.x),
  y: Math.round(rect.y),
  width: Math.max(0, Math.round(rect.width)),
  height: Math.max(0, Math.round(rect.height)),
});

const same = (a: Rect | null, b: Rect): boolean =>
  !!a && a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;

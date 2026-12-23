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
import * as fs from "node:fs";
import * as path from "node:path";

import { BrowserWindow, WebContentsView, app, dialog, nativeImage, session } from "electron";

import { BROWSER_PARTITION, KITH_PORTS } from "../config";

import { MODIFIERS, cdpFor, keyDef, macCommand, parseKey, type Cdp, type DialogAnswered, type DialogOpen, type KeyDef } from "./cdp";

import { getMainWindow } from "../window/window";

import {
  holdStill,
  letMove,
  KEYS,
  a11yAudit,
  boxOf,
  chooseOption,
  dispatchClick,
  drawnBy,
  elements,
  focusField,
  keyState,
  labelRefs,
  locate,
  pageText,
  picker,
  pointLabel,
  pressKey,
  scrollPage,
  seen,
  typed,
  unlabelRefs,
  pageState,
  watchedValues,
  type Drawn,
  type Elements,
  type FieldBy,
  type Focused,
  type Located,
  type Stale,
} from "./page-scripts";
import * as signIns from "./sign-ins";
import { sourcesFor } from "./source-maps";
import { blankOut, keptAs, sameHeight, shareOf, sideBySide } from "./baseline";
import { columnsFor, sheet } from "./filmstrip";
import { looksLikeSelector, watchLine } from "./watching";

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
  /** Every page in the browser is silent — one switch for all of it, see `setBrowserMuted`. */
  muted: boolean;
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
  | { kind: "wait"; text: string; selector: string; url: string; gone: boolean }
  | { kind: "hover"; role: string; name: string; selector: string }
  | { kind: "drag"; from: string; to: string; fromSelector: string; toSelector: string }
  | { kind: "dialog"; accept: boolean; text?: string }
  | { kind: "upload"; files: string[]; into: string }
  | { kind: "js"; code: string };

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
  /** Files this tab downloaded for Kith, waiting in the holding folder. */
  downloads: Download[];
  /** A recording in progress: the folder its frames go to, and how many there are. */
  recording: { dir: string; frames: number } | null;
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
  /** What Kith asked to be kept told about on this tab, by name — see `watchValue`. */
  watches: Map<string, Watched>;
  /** Keys being held down across acts, by code, in the order they went down — see `press`. */
  keysDown: Map<string, KeyDef>;
  /** Lets them go if nothing else does. */
  keysTimer: NodeJS.Timeout | null;
}

/** One of the page's own values Kith is kept told about. */
interface Watched {
  code: string;
  /** The site it was asked for on: an expression means nothing on another one. */
  origin: string;
  /** The value as it was last said, and in which turn. Undefined until it has been. */
  said: unknown;
  turn: string;
  /** Why there was no value, as it was last said. */
  missing: string;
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
  watchWindow();
  syncShown(one);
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
  browser.rect = null;
  for (const one of browser.tabs) {
    rest(one);
    syncShown(one);
  }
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
  forgetKeys(one);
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
  for (const other of browser.tabs) syncShown(other);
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
  const contents = one.contents.webContents;
  await cdpFor(contents).whenReady(3_000);
  // The blank page a tab starts on (see `makeTab`) is not somewhere `back` should go.
  const first = contents.getURL() === "about:blank" || !contents.getURL();
  const started = Date.now();
  one.failure = "";
  announce(one);
  try {
    await load(one, target);
  } catch (error) {
    if (!aborted(error)) one.failure = (error as Error).message;
    else if (one.downloaded >= started && !one.downloads.length) one.failure = downloadRefused(target);
  }
  if (first && !contents.isDestroyed() && contents.getURL() !== "about:blank") {
    try {
      contents.navigationHistory.clear();
    } catch {
      /* an older Electron: one extra step back, to a blank page */
    }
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
/** Where an act is aimed: a ref, the words on it, a selector, or a point. */
export interface Where {
  text?: string | undefined;
  selector?: string | undefined;
  ref?: string | undefined;
  x?: number | undefined;
  y?: number | undefined;
}

type Aimed =
  /** `selector`: the one that found it, the caller's own or the words taken as one. */
  | { point: { x: number; y: number }; described: string; covered: string; role: string; selector: string }
  | { options: string[] };

/** Find what an act is aimed at and scroll it into view, the way a person scrolls before they
 *  click — or say, in a sentence the model can act on, why it cannot be reached. */
async function aim(one: Held, where: Where, anything = false): Promise<Aimed> {
  if (typeof where.x === "number" && typeof where.y === "number") {
    return { point: { x: where.x, y: where.y }, described: `${where.x},${where.y}`, covered: "", role: "", selector: "" };
  }
  const { found, selector } = await byWordsOrSelector<Located>(one, where, (css, text, ref) => locate(css, text, ref, anything));
  if ("stale" in found) throw await staleRef(one, found);
  if ("options" in found) return { options: found.options };
  if ("invalid" in found) throw new Error(`${found.invalid} is not a CSS selector I can use.`);
  if ("unreachable" in found) {
    throw new Error(
      `"${found.unreachable}" is on the page but could not be brought into view to reach — it may be inside a panel that is closed or clipped.`,
    );
  }
  return { point: { x: found.x, y: found.y }, described: found.label, covered: found.covered, role: found.role, selector };
}

/**
 * Run a finder with what an act was aimed at, and — when no words on the page match — with those
 * words as the selector they plainly are.
 *
 * `click("#btn-play")` is how the author of a page names a button on it. It was looked for as text,
 * missed, and answered with the list of what is there, a round away from the same click with
 * `selector=`. The words still go first: a channel really can be called "#general".
 */
async function byWordsOrSelector<T>(
  one: Held,
  where: { text?: string | undefined; selector?: string | undefined; ref?: string | undefined },
  finder: (selector: string, text: string, ref: string) => string,
): Promise<{ found: T; selector: string }> {
  const run = (css: string, text: string, ref: string) => one.contents.webContents.executeJavaScript(finder(css, text, ref), false) as Promise<T>;
  const missed = (answer: T) => !!answer && typeof answer === "object" && ("options" in answer || "invalid" in answer);
  const found = await run(where.selector ?? "", where.text ?? "", where.ref ?? "");
  const words = (where.text ?? "").trim();
  if (where.selector || where.ref || !missed(found) || !looksLikeSelector(words)) return { found, selector: where.selector ?? "" };
  const again = await run(words, "", "");
  return missed(again) ? { found, selector: "" } : { found: again, selector: words };
}

/** Nothing matched what an act was aimed at: say what was asked for and what is there. */
function notFound(where: Where, options: string[]): Error {
  const asked = where.text ? `"${where.text}"` : where.selector || where.ref || "that";
  const there = options.length ? ` What can be pointed at includes: ${options.slice(0, 15).join(", ")}.` : "";
  return new Error(`Nothing on the page is ${asked}.${there}`);
}

/** The tab's DevTools session, or null when it cannot be had — then the old in-page way is used. */
async function liveSession(one: Held): Promise<Cdp | null> {
  const session = cdpFor(one.contents.webContents);
  return session.attached || (await session.start()) ? session : null;
}

async function needSession(one: Held): Promise<Cdp> {
  const session = await liveSession(one);
  if (!session) throw new Error("This page's DevTools session could not be opened, so that cannot be done here.");
  if (session.dialog) throw new Error(dialogSentence(session.dialog));
  return session;
}

/**
 * Run input with the tab painted somewhere — on screen if it is, else lent to the stage.
 *
 * Trusted input reaches a hidden tab, but a tab that has navigated while hidden has no surface,
 * and its first event then waits about four seconds before it is delivered (probed, Electron 43:
 * `mouseMoved` 4,124ms on a hidden view after a load; 0–1ms on the same view shown). The stage
 * is what `look` already uses to give such a tab a surface, so input borrows it the same way.
 */
function withSurface<T>(one: Held, work: () => Promise<T>): Promise<T> {
  return onScreen(one) ? work() : onStage(one, work);
}

/**
 * A point in the page's own CSS pixels, as the protocol's input wants it: in the pane's.
 *
 * A page laid out wider than its pane is painted at `scale`, and `Input.dispatchMouseEvent`
 * takes the widget's coordinates — so a desktop-width page in a 500px pane took a click aimed at
 * 44,19 at 168,72 (×3.84, exactly 1/scale). Everything the page tells us is in its own pixels.
 */
function widgetPoint(one: Held, point: { x: number; y: number }): { x: number; y: number } {
  const scale = one.emulated?.scale ?? 1;
  return scale === 1 ? point : { x: point.x * scale, y: point.y * scale };
}

const BUTTONS = { left: 1, right: 2, middle: 4 } as const;

/** A real click: move, press, release — `count` times for a double click. Trusted events, so the
 *  browser does what a person's click makes it do, user activation included. */
async function mouseClick(
  session: Cdp,
  point: { x: number; y: number },
  button: keyof typeof BUTTONS = "left",
  count = 1,
  modifiers = 0,
): Promise<"done" | "dialog"> {
  const { x, y } = point;
  if ((await session.input("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none", buttons: 0, modifiers })) === "dialog") return "dialog";
  for (let n = 1; n <= count; n += 1) {
    const at = { x, y, button, clickCount: n, modifiers };
    if ((await session.input("Input.dispatchMouseEvent", { type: "mousePressed", ...at, buttons: BUTTONS[button] })) === "dialog") return "dialog";
    if ((await session.input("Input.dispatchMouseEvent", { type: "mouseReleased", ...at, buttons: 0 })) === "dialog") return "dialog";
  }
  return "done";
}

/** What a dialog the page opened means for the model, and what to do about it. */
export function dialogSentence(dialog: DialogOpen): string {
  const quoted = dialog.message ? ` ("${dialog.message}")` : "";
  return `A ${dialog.type} dialog${quoted} is open on screen for the person — they answer it in the window, and the page can do nothing else until they do.`;
}

/** The dialog open in this conversation's front tab, if any. */
export function dialogOf(at: Target): DialogOpen | null {
  const one = browsers.get(at.owner)?.active;
  if (!one || one.contents.webContents.isDestroyed()) return null;
  return cdpFor(one.contents.webContents).dialog;
}

export async function click(
  at: Target,
  where: Where & { button?: "left" | "right" | "middle" | undefined; count?: number | undefined },
): Promise<{ clicked: string; options: string[]; signed_in?: string; dialog?: string } & ViewStatus> {
  const one = required(at);
  const contents = one.contents.webContents;
  const aimed = await aim(one, where);
  if ("options" in aimed) return { clicked: "", options: aimed.options, ...statusOf(one) };
  let { point, described, covered, role, selector } = aimed;
  const button = where.button ?? "left";
  const count = Math.max(1, Math.min(3, Math.round(where.count ?? 1)));

  const since = Date.now();
  const session = await liveSession(one);
  if (session?.dialog) throw new Error(dialogSentence(session.dialog));
  let hit: string | null = null;
  let outcome: "done" | "dialog" = "done";
  if (session) {
    outcome = await withSurface(one, async () => {
      const moved = widgetPoint(one, point);
      if ((await session.input("Input.dispatchMouseEvent", { type: "mouseMoved", ...moved, button: "none", buttons: 0 })) === "dialog") return "dialog";
      /* Aimed again once the pointer is there, the way Playwright re-checks a target is still
       * where it was: moving the mouse can move the page — leaving something that opened a menu
       * on hover closes it, and what was below the menu jumps back up. Measured in the harness: a
       * click aimed while a hover menu was open went in 18px below the field it was aimed at. */
      if (typeof where.x !== "number") {
        const again = await aim(one, where);
        if (!("options" in again)) ({ point, described, covered, role, selector } = again);
      }
      hit = (await contents.executeJavaScript(pointLabel(point.x, point.y), true)) as string | null;
      return hit === null ? "done" : mouseClick(session, widgetPoint(one, point), button, count, modifiersDown(one));
    });
  } else {
    hit = (await contents.executeJavaScript(dispatchClick(point.x, point.y), true)) as string | null;
  }
  if (hit === null) {
    throw new Error(
      `Nothing on the page is at ${point.x},${point.y}, so nothing was clicked. \`read\` the page, or click by what it says.`,
    );
  }
  const kind = count === 2 ? "double-clicked " : count === 3 ? "triple-clicked " : button === "right" ? "right-clicked " : "";
  const record = (openedTab: boolean) =>
    recordStep(one, {
      kind: "click",
      role,
      name: covered ? "" : described,
      selector,
      point: typeof where.x === "number" ? `${where.x},${where.y}` : "",
      openedTab,
    });
  if (outcome === "dialog" && session?.dialog) {
    record(false);
    announce(one);
    return { clicked: `${kind}${described}`, options: [], dialog: dialogSentence(session.dialog), ...statusOf(one) };
  }
  const opened = await settleAfterInput(one, since);
  record(opened !== null);
  const kept = (await keepSignIn(one)) || (await signInAgain(at, one, /\b(log|sign)\s*-?\s*out\b/i.test(described)));
  announce(one);
  const clicked = covered
    ? `${kind}${described} — but "${covered}" was on top of it and took the click`
    : opened
      ? `${kind}${described} — it opened in a new tab, ${opened.id}${opened.browser.active === opened ? ", now in front" : ", behind this one"}`
      : `${kind}${described}`;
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
  slowly = false,
): Promise<{ into: string } & ViewStatus> {
  const one = required(at);
  const blocking = cdpFor(one.contents.webContents).dialog;
  if (blocking) throw new Error(dialogSentence(blocking));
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
    // `slowly`: a key at a time, for fields that act on each keystroke — search-as-you-type,
    // masked inputs, autocompletes — which a whole string arriving at once can skip past.
    const session = slowly ? await liveSession(one) : null;
    if (session) {
      await withSurface(one, async () => {
        for (const ch of text) {
          const def = ch === "\n" ? keyDef("Enter") : keyDef(ch, ch !== ch.toLowerCase());
          await keyPress(session, def ?? { key: ch, code: "", keyCode: 0, text: ch }, 0);
        }
      });
    } else {
      await contents.insertText(text);
    }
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

/** The longest a key may be held down: a game's "drive forward for two seconds", not a stuck key. */
const MAX_HOLD_MS = 10_000;

/**
 * Press a key — any key, with modifiers ("Control+A", "Shift+Tab", "ArrowLeft", "a", "F5"), and
 * optionally held for `hold` ms (games read key state between keydown and keyup).
 *
 * Through the DevTools protocol, so it is a real key: the browser carries out its own default —
 * Tab moves focus, Enter submits, Backspace deletes, arrows move a caret or a select — and the
 * answer says what changed, measured either side, instead of what was done by hand. Without a
 * session it falls back to the old dispatched key, which knows only six keys.
 */
export async function press(
  at: Target,
  key: string,
  hold = 0,
  phase: "" | "down" | "up" = "",
): Promise<{ did: string; signed_in?: string; dialog?: string } & ViewStatus> {
  const one = required(at);
  const session = await liveSession(one);
  if (!session && phase) throw new Error("This page's DevTools session could not be opened, so a key cannot be held on it.");
  if (!session) return pressDispatched(at, one, key);
  if (session.dialog) throw new Error(dialogSentence(session.dialog));
  if (phase === "up") return { did: await letGo(one, session, key), ...statusOf(one) };
  const parsed = parseKey(key);
  if ("problem" in parsed) throw new Error(`${parsed.problem}.`);
  if (phase === "down") return { did: await holdDown(one, session, key, [...parsed.others, parsed.def]), ...statusOf(one) };
  const contents = one.contents.webContents;
  const before = (await contents.executeJavaScript(keyState(), true)) as KeyState;
  const since = Date.now();
  const outcome = await withSurface(one, () => keyPress(session, parsed.def, parsed.modifiers | modifiersDown(one), hold, parsed.others));
  recordStep(one, { kind: "press", key });
  if (outcome === "dialog" && session.dialog) {
    announce(one);
    return { did: `${key} opened a dialog`, dialog: dialogSentence(session.dialog), ...statusOf(one) };
  }
  await settleAfterInput(one, since);
  const after = (await contents.executeJavaScript(keyState(), true).catch(() => null)) as KeyState | null;
  const kept = (await keepSignIn(one)) || (await signInAgain(at, one, false));
  announce(one);
  return { did: keyEffect(key, before, after, hold), ...statusOf(one), ...(kept ? { signed_in: kept } : {}) };
}

interface KeyState {
  focus: string;
  value: string;
  caret: number;
  url: string;
  scroll: number;
  checked: boolean | null;
  selected: string | null;
}

/** Down, held if asked (with the auto-repeats a held key makes), and up — with `others` down
 *  before it and up after it, the way fingers do "w+Space". */
async function keyPress(session: Cdp, def: KeyDef, modifiers: number, hold = 0, others: KeyDef[] = []): Promise<"done" | "dialog"> {
  for (const other of others) if ((await keyDown(session, other, modifiers)) === "dialog") return "dialog";
  if ((await keyDown(session, def, modifiers)) === "dialog") return "dialog";
  const until = Date.now() + Math.max(0, Math.min(MAX_HOLD_MS, hold));
  while (Date.now() < until) {
    await new Promise((resolve) => setTimeout(resolve, 50));
    if ((await keyDown(session, def, modifiers, true)) === "dialog") return "dialog";
  }
  for (const one of [def, ...[...others].reverse()]) if ((await keyUp(session, one, modifiers)) === "dialog") return "dialog";
  return "done";
}

function keyDown(session: Cdp, def: KeyDef, modifiers: number, autoRepeat = false): Promise<"done" | "dialog"> {
  // Control and Meta chords type nothing; everything else types its character.
  const text = modifiers & (2 | 4) ? undefined : def.text;
  const commands = macCommand(def, modifiers);
  return session.input("Input.dispatchKeyEvent", {
    key: def.key,
    code: def.code,
    windowsVirtualKeyCode: def.keyCode,
    modifiers,
    type: text ? "keyDown" : "rawKeyDown",
    ...(text ? { text, unmodifiedText: text } : {}),
    ...(commands.length ? { commands } : {}),
    ...(autoRepeat ? { autoRepeat: true } : {}),
  });
}

function keyUp(session: Cdp, def: KeyDef, modifiers: number): Promise<"done" | "dialog"> {
  return session.input("Input.dispatchKeyEvent", { key: def.key, code: def.code, windowsVirtualKeyCode: def.keyCode, modifiers, type: "keyUp" });
}

/** The longest a key stays down when nobody lets it go: a script that died, a call never made. */
const MAX_KEPT_DOWN_MS = 30_000;

/**
 * Put a key down and leave it down, across whatever acts come next — steering while firing,
 * shift-clicking a range. `letGo` ends it; so do leaving the page, closing the tab and
 * `MAX_KEPT_DOWN_MS`, because a key stuck down is a page behaving strangely for no visible reason.
 */
async function holdDown(one: Held, session: Cdp, key: string, defs: KeyDef[]): Promise<string> {
  await withSurface(one, async () => {
    for (const def of defs) {
      if (one.keysDown.has(def.code)) continue;
      one.keysDown.set(def.code, def);
      if ((await keyDown(session, def, modifiersDown(one))) === "dialog") return;
    }
  });
  if (one.keysTimer) clearTimeout(one.keysTimer);
  one.keysTimer = setTimeout(() => void letGo(one, session, "").catch(() => undefined), MAX_KEPT_DOWN_MS);
  return `${key} is down, and stays down until it is let go (${MAX_KEPT_DOWN_MS / 1000}s at most)`;
}

/** Let go of one held key, or of all of them when none is named. */
async function letGo(one: Held, session: Cdp, key: string): Promise<string> {
  const parsed = key ? parseKey(key) : null;
  if (parsed && "problem" in parsed) throw new Error(`${parsed.problem}.`);
  const codes = parsed ? [...parsed.others, parsed.def].map((def) => def.code) : [...one.keysDown.keys()];
  const going = codes.map((code) => one.keysDown.get(code)).filter((def): def is KeyDef => !!def);
  if (!going.length) return key ? `${key} was not being held` : "no key was being held";
  await withSurface(one, async () => {
    for (const def of going) {
      one.keysDown.delete(def.code);
      await keyUp(session, def, modifiersDown(one));
    }
  });
  if (!one.keysDown.size) forgetKeys(one);
  return `let go of ${going.map((def) => (def.key === " " ? "Space" : def.key)).join(", ")}`;
}

function forgetKeys(one: Held): void {
  one.keysDown.clear();
  if (one.keysTimer) clearTimeout(one.keysTimer);
  one.keysTimer = null;
}

/** The modifier bits of the keys being held — Shift down makes the next click a shift-click. */
function modifiersDown(one: Held): number {
  let bits = 0;
  for (const def of one.keysDown.values()) bits |= MODIFIERS[def.key.toLowerCase()] ?? 0;
  return bits;
}

/** What a key did, from the page either side of it. */
function keyEffect(key: string, before: KeyState, after: KeyState | null, hold: number): string {
  const held = hold > 0 ? ` (held ${(Math.min(hold, MAX_HOLD_MS) / 1000).toFixed(1)}s)` : "";
  if (!after) return `${key}${held} was pressed and the page went on to something new`;
  if (after.url !== before.url) return `${key}${held} went to ${after.url}`;
  const said: string[] = [];
  if (after.focus !== before.focus) said.push(after.focus ? `moved focus to ${after.focus}` : `took focus off ${before.focus}`);
  else if (after.selected !== null && after.selected !== before.selected) said.push(`chose ${after.selected}`);
  else if (after.checked !== null && after.checked !== before.checked) said.push(`${after.checked ? "checked" : "unchecked"} ${after.focus}`);
  else if (after.value !== before.value) {
    said.push(after.value.length < before.value.length ? `deleted in ${after.focus || "the field"}` : `changed ${after.focus || "the field"} to "${after.value.slice(-80)}"`);
  } else if (after.caret !== before.caret && after.caret >= 0) said.push(`moved the caret in ${after.focus || "the field"}`);
  if (after.scroll !== before.scroll) said.push(`scrolled ${after.scroll > before.scroll ? "down" : "up"} ${Math.abs(after.scroll - before.scroll)}px`);
  if (said.length) return `${key}${held}: ${said.join(", ")}`;
  const on = after.focus ? ` on ${after.focus}` : "";
  return `${key}${held} reached the page${on}; nothing it shows in a field, focus, address or scroll changed (a page drawing on a canvas may still have reacted — \`look\` to see)`;
}

/** The old way, for a tab without a DevTools session: a dispatched key, defaults done by hand. */
async function pressDispatched(at: Target, one: Held, key: string): Promise<{ did: string; signed_in?: string } & ViewStatus> {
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

/** Move the pointer onto something and leave it there: menus that open on hover, tooltips, hover
 *  styles. A real `mouseMoved`, so `:hover` applies — a dispatched `mouseover` never set it. */
export async function hover(at: Target, where: Where): Promise<{ hovered: string; dialog?: string } & ViewStatus> {
  const one = required(at);
  const aimed = await aim(one, where, true);
  if ("options" in aimed) throw notFound(where, aimed.options);
  const session = await needSession(one);
  const since = Date.now();
  const { x, y } = widgetPoint(one, aimed.point);
  const outcome = await withSurface(one, () => session.input("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none", buttons: 0 }));
  if (outcome === "dialog" && session.dialog) return { hovered: aimed.described, dialog: dialogSentence(session.dialog), ...statusOf(one) };
  /* Back from the stage, a page can lose its pointer — the view changing windows reads to it as the
   * mouse leaving, depending on where the real cursor happens to be — and a hover menu closes before
   * the next act reaches it (1 run in 3 of the harness). So the tab is told again where the pointer
   * is, straight to it: it has painted on the stage, so this does not wait on a first frame. */
  if (!onScreen(one)) {
    await Promise.race([session.input("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none", buttons: 0 }), delay(800)]);
  }
  recordStep(one, { kind: "hover", role: aimed.role, name: aimed.covered ? "" : aimed.described, selector: aimed.selector });
  await settleAfterInput(one, since);
  announce(one);
  return { hovered: aimed.described, ...statusOf(one) };
}

/**
 * Drag one thing onto another (or by an offset): press, move in steps, release — real mouse
 * events, which pointer-based drag libraries (dnd-kit, sortable lists, sliders, canvases) follow.
 * A native HTML5 drag (`draggable`) is caught with `Input.setInterceptDrags` and dropped with
 * `Input.dispatchDragEvent`, the way Playwright does it, because a real OS drag session cannot
 * run in a view nobody is holding a mouse over.
 */
export async function drag(
  at: Target,
  from: Where,
  to: Where & { by_x?: number | undefined; by_y?: number | undefined },
): Promise<{ dragged: string; dialog?: string } & ViewStatus> {
  const one = required(at);
  const start = await aim(one, from, true);
  if ("options" in start) throw notFound(from, start.options);
  let end: { point: { x: number; y: number }; described: string; selector?: string };
  if (typeof to.by_x === "number" || typeof to.by_y === "number") {
    end = {
      point: { x: start.point.x + (to.by_x ?? 0), y: start.point.y + (to.by_y ?? 0) },
      described: `${to.by_x ?? 0},${to.by_y ?? 0} along`,
    };
  } else {
    const aimed = await aim(one, to, true);
    if ("options" in aimed) throw notFound(to, aimed.options);
    end = aimed;
  }
  const session = await needSession(one);
  const since = Date.now();
  const a = widgetPoint(one, start.point);
  const b = widgetPoint(one, end.point);
  await session.send("Input.setInterceptDrags", { enabled: true }).catch(() => undefined);
  let intercepted: Record<string, unknown> | null = null;
  const caught = session.next("Input.dragIntercepted", 2_000).then((params) => {
    intercepted = params;
  });
  const mouse = (type: string, x: number, y: number, buttons: number) =>
    session.input("Input.dispatchMouseEvent", { type, x, y, button: type === "mouseMoved" ? (buttons ? "left" : "none") : "left", buttons, clickCount: 1, modifiers: modifiersDown(one) });
  try {
    await withSurface(one, async () => {
    if ((await mouse("mouseMoved", a.x, a.y, 0)) === "dialog") throw new Error("dialog");
    await mouse("mousePressed", a.x, a.y, 1);
    const steps = 10;
    for (let n = 1; n <= steps; n += 1) {
      await mouse("mouseMoved", a.x + ((b.x - a.x) * n) / steps, a.y + ((b.y - a.y) * n) / steps, 1);
      await new Promise((resolve) => setTimeout(resolve, 16));
    }
    await Promise.race([caught, new Promise((resolve) => setTimeout(resolve, 200))]);
    const data = (intercepted as Record<string, unknown> | null)?.data;
    if (data) {
      for (const type of ["dragEnter", "dragOver", "drop"]) {
        await session.send("Input.dispatchDragEvent", { type, x: b.x, y: b.y, data, modifiers: 0 });
      }
    }
    await mouse("mouseReleased", b.x, b.y, 0);
    });
  } catch (error) {
    if (!session.dialog) throw error;
  } finally {
    await session.send("Input.setInterceptDrags", { enabled: false }).catch(() => undefined);
  }
  recordStep(one, { kind: "drag", from: start.described, to: end.described, fromSelector: start.selector, toSelector: end.selector ?? "" });
  const dragged = `${start.described} onto ${end.described}${(intercepted as Record<string, unknown> | null)?.data ? " (a native drag and drop)" : ""}`;
  if (session.dialog) return { dragged, dialog: dialogSentence(session.dialog), ...statusOf(one) };
  await settleAfterInput(one, since);
  announce(one);
  return { dragged, ...statusOf(one) };
}

/**
 * What the protocol says when it gave up on some JavaScript, in words that say which way.
 *
 * A loop that never ends is stopped after ten seconds and reported as "Internal error"; a promise
 * that never settles as "Runtime.evaluate took more than 15s". Neither says what to change.
 */
export function whyStopped(said: string): string {
  if (/^Internal error\b/.test(said)) return "The script was stopped after 10 seconds without finishing — a loop that never ends? Do less at a time.";
  if (/^Runtime\.\w+ took more than/.test(said)) {
    return "What the script was waiting for had not happened after 15 seconds, so it was left there. Start it, return at once, and `wait` for what it does.";
  }
  return said;
}

/** The most of a script's value an answer carries. */
const MAX_VALUE_CHARS = 8_000;

/**
 * Run JavaScript in the page and answer with its value — the escape hatch every agent browser
 * has (`browser_evaluate`, `evaluate_script`, `javascript_tool`), and the one Kith's models kept
 * reaching for: 20 of 39 refused scripts were JavaScript.
 *
 * `code` is an expression or statements, top-level `await` allowed (REPL mode, as in DevTools'
 * console, with `$`, `$$` and friends); with a `ref`, `code` is a function and is called with
 * that element. It runs with a user gesture, so `play()`, `requestFullscreen()` and the like are
 * allowed, and is stopped after ten seconds.
 */
export async function evaluate(
  at: Target,
  code: string,
  ref = "",
): Promise<{ value: string; dialog?: string } & ViewStatus> {
  const one = required(at);
  const session = await needSession(one);
  const element = ref
    ? `(() => { const held = window.__kithRefs; const known = held && held.refs.get(${JSON.stringify(ref)}); const el = known && known.el.deref(); if (!el) throw new Error(${JSON.stringify(`${ref} is not an element on this page any more — list the elements again`)}); return el; })()`
    : "";
  const since = Date.now();
  type Remote = { type?: string; subtype?: string; value?: unknown; description?: string; unserializableValue?: string; objectId?: string };
  type Ran = { result?: Remote; exceptionDetails?: { text?: string; exception?: { description?: string } } };
  const attempt = (expression: string) =>
    session.orDialog(
      session.send<Ran>(
        "Runtime.evaluate",
        { expression, awaitPromise: true, returnByValue: false, objectGroup: "kith-js", replMode: true, userGesture: true, includeCommandLineAPI: true, timeout: 10_000 },
        15_000,
      ),
    ).catch((error: Error) => {
      throw new Error(whyStopped(error.message));
    });
  let ran = await attempt(ref ? `(${code})(${element})` : code);
  /* `return x` at the top is how a function body is written, and the console's REPL refuses it —
   * the second-commonest way a model wrote `js` in its first real use. Run as one, then. */
  if (ran !== "dialog" && !ref && /Illegal return statement/.test(ran.exceptionDetails?.exception?.description ?? ran.exceptionDetails?.text ?? "")) {
    ran = await attempt(`(async () => {\n${code}\n})()`);
  }
  if (ran === "dialog") return { value: "", dialog: dialogSentence(session.dialog as DialogOpen), ...statusOf(one) };
  /* An object comes back as a handle, then by value. A promise the code *returned* — an async
   * IIFE, the usual shape — is awaited first: the REPL awaits only its own wrapper, so returning
   * one used to answer `{}`. */
  if (!ran.exceptionDetails && ran.result?.objectId) {
    const handle = ran.result;
    const settled =
      handle.subtype === "promise"
        ? await session
            .orDialog(session.send<Ran>("Runtime.awaitPromise", { promiseObjectId: handle.objectId, returnByValue: true }, 15_000))
            .catch((error: Error) => {
              throw new Error(whyStopped(error.message));
            })
        : handle.subtype === "node"
          ? ({ result: { type: "string", value: handle.description ?? "a node" } } as Ran)
          : await session
              .send<Ran>("Runtime.callFunctionOn", { objectId: handle.objectId, functionDeclaration: "function () { return this; }", returnByValue: true })
              .catch((): Ran => ({ result: { type: "string", value: handle.description ?? "" } }));
    if (settled === "dialog") return { value: "", dialog: dialogSentence(session.dialog as DialogOpen), ...statusOf(one) };
    ran = settled;
  }
  void session.send("Runtime.releaseObjectGroup", { objectGroup: "kith-js" }).catch(() => undefined);
  if (ran.exceptionDetails) {
    const said = ran.exceptionDetails.exception?.description?.split("\n")[0] ?? ran.exceptionDetails.text ?? "it threw";
    throw new Error(whyStopped(said) === said ? `The script threw: ${said}` : whyStopped(said));
  }
  const result = ran.result ?? {};
  let value: string;
  if (result.type === "undefined") value = "undefined";
  else if (result.unserializableValue) value = result.unserializableValue;
  else if (result.value !== undefined) value = typeof result.value === "string" ? JSON.stringify(result.value) : JSON.stringify(result.value, null, 1);
  else value = result.description ?? String(result.type ?? "");
  if (value.length > MAX_VALUE_CHARS) value = `${value.slice(0, MAX_VALUE_CHARS)}… (${value.length} chars; return less)`;
  recordStep(one, { kind: "js", code: code.slice(0, 500) });
  await settleAfterInput(one, since);
  announce(one);
  return { value, ...statusOf(one) };
}

/** As many values as one tab keeps him told about: each is a line on every answer. */
const MAX_WATCHES = 8;
/** How long the page is given to say all of them, on every answer. */
const WATCH_MS = 400;

/**
 * Keep him told about a value of the page: from now on every answer about this tab carries it, or
 * what moved in it — see `watching.ts` for why. Refused when it is not JavaScript, or does not come
 * back; a value that is not there *yet* is kept, since a game makes its boss when the wave starts.
 */
export async function watchValue(at: Target, name: string, code: string): Promise<{ watching: string } & ViewStatus> {
  const one = required(at);
  const called = name.trim().slice(0, 40);
  if (!called || !code.trim()) throw new Error('Watching a value needs a name for it and the JavaScript that reads it: "wave", "GAME.wave".');
  if (!one.watches.has(called) && one.watches.size >= MAX_WATCHES) {
    throw new Error(`${MAX_WATCHES} values are being watched here already (${[...one.watches.keys()].join(", ")}). Stop one first, or watch an object that holds several.`);
  }
  const got = await askWatched(one, [{ name: called, code }]);
  if (!got) throw new Error(`${called} did not come back within ${WATCH_MS / 1000}s, so it is not being watched.`);
  if (got[called]?.syntax) throw new Error(`${called} is not JavaScript the page can read: SyntaxError: ${got[called]?.problem}`);
  one.watches.set(called, { code, origin: originOf(one.contents.webContents.getURL()), said: undefined, turn: "", missing: "" });
  return { watching: [...one.watches.keys()].join(", "), ...statusOf(one) };
}

/** Stop one, or all of them. */
export function unwatch(at: Target, name = ""): { watching: string } & ViewStatus {
  const one = required(at);
  if (name) one.watches.delete(name.trim());
  else one.watches.clear();
  return { watching: [...one.watches.keys()].join(", ") || "nothing", ...statusOf(one) };
}

/** How many values the tab in front is watched for. */
export function watching(at: Target): number {
  return browsers.get(at.owner)?.active?.watches.size ?? 0;
}

/**
 * The watched values as they stand, a line each — or, with `moved`, only those that changed since
 * they were last said: what a script's log wants of each act.
 *
 * Said against what was said **this turn**, as the element list is (`elementsFor`). And never a
 * reason for an act to fail or to wait: a page that does not answer is said to be that.
 */
export async function watchedNow(at: Target, turn = "", moved = false): Promise<string> {
  const one = browsers.get(at.owner)?.active;
  if (!one?.watches.size || one.contents.webContents.isDestroyed()) return "";
  const origin = originOf(one.contents.webContents.getURL());
  const here = [...one.watches].filter(([, held]) => held.origin === origin);
  if (!here.length) return "";
  const got = await askWatched(one, here.map(([name, held]) => ({ name, code: held.code })));
  if (!got) return moved ? "" : `${here.map(([name]) => name).join(", ")}: could not be read in time`;
  const lines: string[] = [];
  for (const [name, held] of here) {
    const now = got[name];
    if (!now) continue;
    const known = !turn || held.turn === turn;
    if (now.problem !== undefined) {
      // Once: the page he has gone on to has no such value, and will not have it on the next answer.
      if (!(known && held.missing === now.problem)) lines.push(`${name}: not there now — ${now.problem}`);
      Object.assign(held, { said: undefined, missing: now.problem, turn });
      continue;
    }
    const before = known ? held.said : undefined;
    const same = before !== undefined && JSON.stringify(before) === JSON.stringify(now.value);
    if (!(same && moved)) lines.push(watchLine(name, before, now.value));
    Object.assign(held, { said: now.value, missing: "", turn });
  }
  return lines.join("\n");
}

type Answered = Record<string, { value?: unknown; problem?: string; syntax?: boolean }>;

async function askWatched(one: Held, asked: { name: string; code: string }[]): Promise<Answered | null> {
  const session = await liveSession(one);
  if (!session || session.dialog) return null;
  const ran = await session
    .send<{ result?: { value?: unknown } }>(
      "Runtime.evaluate",
      { expression: watchedValues(asked), returnByValue: true, timeout: WATCH_MS },
      WATCH_MS + 600,
    )
    .catch(() => null);
  // As text, not as an object: the protocol hands an object's keys back in alphabetical order, and
  // the order the page's author gave them is the one worth reading.
  return typeof ran?.result?.value === "string" ? (JSON.parse(ran.result.value) as Answered) : null;
}

/**
 * How the next dialog the page opens is answered: OK or Cancel, and a prompt's text.
 *
 * Armed, not answered after the fact. A dialog Kith causes is answered inside the page the moment
 * it opens (see `DIALOG_SHIM`), so the answer has to be there first — `dialog(accept: true)`, then
 * the click that asks. One that already went by without an armed answer was answered Cancel, and
 * the answer of the act that caused it said so.
 *
 * A dialog open on screen for the person — they clicked something in the pane — is theirs. It is
 * not answered from here: the protocol could close the page's side of it, but the box on their
 * screen would stay up, answering nothing.
 */
export async function answerDialog(at: Target, accept: boolean, text?: string): Promise<{ answered: string } & ViewStatus> {
  const one = required(at);
  const session = await liveSession(one);
  if (!session) throw new Error("This page's DevTools session could not be opened, so its dialogs cannot be answered from here.");
  const open = session.dialog;
  if (open) {
    throw new Error(
      `A ${open.type} dialog ("${open.message}") is open on screen for the person — they answer it in the window. Ask them to, or wait.`,
    );
  }
  await session.arm(accept, text);
  recordStep(one, { kind: "dialog", accept, ...(typeof text === "string" ? { text } : {}) });
  const how = accept ? (typeof text === "string" ? `OK, with "${text}"` : "OK") : "Cancel";
  return { answered: `the next dialog the page opens will be answered ${how}`, ...statusOf(one) };
}

/** Dialogs answered in this conversation's front tab since the last answer said so, as sentences. */
export function takeDialogs(at: Target): string[] {
  const one = browsers.get(at.owner)?.active;
  if (!one || one.contents.webContents.isDestroyed()) return [];
  return cdpFor(one.contents.webContents).takeAnswered().map(dialogSaid);
}

function dialogSaid(dialog: DialogAnswered): string {
  const asked = `${dialog.type}("${dialog.message}")`;
  if (dialog.type === "alert") return `the page showed ${asked}, dismissed with OK`;
  const how = dialog.accept ? (dialog.type === "prompt" ? `OK with "${dialog.text}"` : "OK") : "Cancel";
  const next = dialog.armed ? " as you armed it" : ` — to answer ${dialog.accept ? "Cancel" : "OK"}, call dialog(accept: ${!dialog.accept}) before the act that opens it`;
  return `the page asked ${asked}, answered ${how}${next}`;
}

/** Kith is acting on this conversation's front tab now (or has stopped): a dialog that opens while
 *  he is is his, even on a tab the person can see. */
export async function driving(at: Target, on: boolean): Promise<void> {
  const one = browsers.get(at.owner)?.active;
  if (!one || one.contents.webContents.isDestroyed()) return;
  const session = cdpFor(one.contents.webContents);
  if (session.attached) await session.setDriving(on);
}

/** Tell a tab's dialog wrapper whether the person can see it. */
function syncShown(one: Held | null | undefined): void {
  if (!one || one.contents.webContents.isDestroyed()) return;
  cdpFor(one.contents.webContents).setShown(onScreen(one));
}

let watchingWindow = false;

/** The window going away or coming back changes what every front tab is: seen or not. */
function watchWindow(): void {
  const window = getMainWindow();
  if (watchingWindow || !window || window.isDestroyed()) return;
  watchingWindow = true;
  const all = () => {
    for (const browser of browsers.values()) syncShown(browser.active);
  };
  for (const event of ["show", "hide", "minimize", "restore"] as const) window.on(event as "show", all);
  window.once("closed", () => {
    watchingWindow = false;
  });
}

/** Find a file input — by ref, selector, its label, or the only one there is — or the button that
 *  opens one. Evaluated for an object handle, not a value: the element itself is what is needed. */
function fileTarget(where: Where & { into?: string | undefined }): string {
  const ref = JSON.stringify(where.ref ?? "");
  const selector = JSON.stringify(where.selector ?? "");
  const named = JSON.stringify((where.into || where.text || "").trim().toLowerCase());
  return `(() => {
    const ref = ${ref}, selector = ${selector}, named = ${named};
    if (ref) { const held = window.__kithRefs; const known = held && held.refs.get(ref); const el = known && known.el.deref(); if (el) return el; throw new Error(ref + " is not an element on this page any more"); }
    if (selector) { const el = document.querySelector(selector); if (el) return el; throw new Error("nothing matches " + selector); }
    const inputs = [...document.querySelectorAll("input[type=file]")];
    const words = (el) => [el.getAttribute("aria-label"), el.name, el.id, ...(el.labels ? [...el.labels].map((l) => l.innerText) : [])].filter(Boolean).join(" ").toLowerCase();
    if (named) {
      const input = inputs.find((el) => words(el).includes(named));
      if (input) return input;
      const opener = [...document.querySelectorAll("button, label, [role=button], a")].find((el) => (el.innerText || el.getAttribute("aria-label") || "").toLowerCase().includes(named));
      if (opener) return opener.control || opener;
      const css = ${JSON.stringify(looksLikeSelector(where.into || where.text || "") ? (where.into || where.text || "").trim() : "")};
      const bySelector = css ? document.querySelector(css) : null;
      if (bySelector) return bySelector;
      throw new Error("nothing called " + JSON.stringify(named) + " takes a file here");
    }
    if (inputs.length === 1) return inputs[0];
    throw new Error(inputs.length ? "there are " + inputs.length + " file inputs — name one" : "there is no file input on the page — name the button that opens a file picker");
  })()`;
}

/**
 * Put files into a file input — directly when the element is an `<input type=file>` (hidden ones
 * included, which is most of them), or by clicking the button that opens the picker with the
 * picker intercepted, so no system dialog ever opens. The paths are checked by the server, which
 * knows what Kith may read; this only says whether each one exists.
 */
export async function upload(
  at: Target,
  where: Where & { into?: string | undefined },
  files: string[],
): Promise<{ uploaded: string; dialog?: string } & ViewStatus> {
  const one = required(at);
  if (!files.length) throw new Error("upload needs the files to put in.");
  for (const file of files) if (!fs.existsSync(file)) throw new Error(`${file} does not exist.`);
  const session = await needSession(one);
  const found = await session.send<{ result?: { objectId?: string; description?: string }; exceptionDetails?: { exception?: { description?: string }; text?: string } }>(
    "Runtime.evaluate",
    { expression: fileTarget(where), returnByValue: false },
  );
  if (found.exceptionDetails || !found.result?.objectId) {
    const said = found.exceptionDetails?.exception?.description?.split("\n")[0]?.replace(/^Error: /, "") ?? "no file input was found";
    throw new Error(`Nothing was uploaded: ${said}.`);
  }
  const objectId = found.result.objectId;
  const isInput = await session.send<{ result?: { value?: boolean } }>("Runtime.callFunctionOn", {
    objectId,
    functionDeclaration: "function () { return this instanceof HTMLInputElement && this.type === 'file'; }",
    returnByValue: true,
  });
  const since = Date.now();
  let into = "the file input";
  if (isInput.result?.value) {
    await session.send("DOM.setFileInputFiles", { files, objectId });
  } else {
    const box = await session.send<{ result?: { value?: { x: number; y: number; label: string } } }>("Runtime.callFunctionOn", {
      objectId,
      functionDeclaration:
        "function () { this.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' }); const r = this.getBoundingClientRect(); return { x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2), label: (this.innerText || this.getAttribute('aria-label') || this.tagName).trim().slice(0, 60) }; }",
      returnByValue: true,
    });
    const point = box.result?.value;
    if (!point) throw new Error("Nothing was uploaded: the button could not be found on screen.");
    into = point.label;
    await session.send("Page.setInterceptFileChooserDialog", { enabled: true });
    try {
      const chooser = session.next("Page.fileChooserOpened", 3_000);
      await withSurface(one, () => mouseClick(session, widgetPoint(one, point)));
      const opened = await chooser;
      if (!opened?.backendNodeId) throw new Error(`Nothing was uploaded: "${point.label}" did not open a file picker. Name the file input, or the button that opens one.`);
      await session.send("DOM.setFileInputFiles", { files, backendNodeId: opened.backendNodeId });
    } finally {
      await session.send("Page.setInterceptFileChooserDialog", { enabled: false }).catch(() => undefined);
    }
  }
  recordStep(one, { kind: "upload", files: files.map((file) => path.basename(file)), into });
  await settleAfterInput(one, since);
  announce(one);
  return { uploaded: `${files.map((file) => path.basename(file)).join(", ")} into ${into}`, ...statusOf(one) };
}

/** Network conditions, as Chrome's DevTools presets give them. Bytes a second; latency in ms. */
const NETWORKS: Record<string, { offline: boolean; latency: number; downloadThroughput: number; uploadThroughput: number }> = {
  none: { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 },
  offline: { offline: true, latency: 0, downloadThroughput: -1, uploadThroughput: -1 },
  "slow-3g": { offline: false, latency: 2_000, downloadThroughput: 50_000, uploadThroughput: 50_000 },
  "fast-3g": { offline: false, latency: 563, downloadThroughput: 180_000, uploadThroughput: 84_375 },
};

interface Emulating {
  scheme: string;
  motion: boolean;
  network: string;
  cpu: number;
  /** "lat,lng" or "", and the language and time zone the page is told, or "". */
  geo: string;
  locale: string;
  timezone: string;
}

const NOTHING: Emulating = { scheme: "", motion: false, network: "none", cpu: 1, geo: "", locale: "", timezone: "" };
const emulating = new WeakMap<Held, Emulating>();
/** Tabs whose location is emulated: the one case the session's permission handler says yes to
 *  geolocation, because the position it would give away is the made-up one. */
const placed = new Set<number>();

/**
 * Emulate what the person's machine might be like: dark or light mode, reduced motion, a slow or
 * missing network, a slow CPU. Per tab, kept across navigations, until changed or reset.
 */
export async function emulate(
  at: Target,
  wanted: {
    color_scheme?: string | undefined;
    reduced_motion?: boolean | undefined;
    network?: string | undefined;
    cpu?: number | undefined;
    reset?: boolean | undefined;
    geolocation?: string | undefined;
    locale?: string | undefined;
    timezone?: string | undefined;
  },
): Promise<{ emulating: string } & ViewStatus> {
  const one = required(at);
  const session = await needSession(one);
  const now: Emulating = wanted.reset ? { ...NOTHING } : { ...NOTHING, ...(emulating.get(one) ?? {}) };
  if (wanted.geolocation !== undefined) {
    const raw = wanted.geolocation.trim();
    if (raw && raw !== "none") {
      const parts = raw.split(/[,\s]+/).map(Number);
      if (parts.length < 2 || parts.some((n) => Number.isNaN(n)) || Math.abs(parts[0] as number) > 90 || Math.abs(parts[1] as number) > 180) {
        throw new Error('geolocation is "latitude,longitude" — "51.5072,-0.1276" — or "none".');
      }
    }
    now.geo = raw === "none" ? "" : raw;
  }
  if (wanted.locale !== undefined) now.locale = wanted.locale === "none" ? "" : wanted.locale.trim();
  if (wanted.timezone !== undefined) now.timezone = wanted.timezone === "none" ? "" : wanted.timezone.trim();
  if (wanted.color_scheme !== undefined) {
    if (!["dark", "light", "none", ""].includes(wanted.color_scheme)) throw new Error("color_scheme is dark, light or none.");
    now.scheme = wanted.color_scheme === "none" ? "" : wanted.color_scheme;
  }
  if (wanted.reduced_motion !== undefined) now.motion = wanted.reduced_motion;
  if (wanted.network !== undefined) {
    if (!NETWORKS[wanted.network]) throw new Error(`network is one of ${Object.keys(NETWORKS).join(", ")}.`);
    now.network = wanted.network;
  }
  if (wanted.cpu !== undefined) now.cpu = Math.max(1, Math.min(20, Math.round(wanted.cpu)));
  await session.send("Emulation.setEmulatedMedia", {
    features: [
      { name: "prefers-color-scheme", value: now.scheme },
      { name: "prefers-reduced-motion", value: now.motion ? "reduce" : "" },
    ],
  });
  await session.send("Network.emulateNetworkConditions", NETWORKS[now.network] as unknown as Record<string, unknown>);
  await session.send("Emulation.setCPUThrottlingRate", { rate: now.cpu });
  const id = one.contents.webContents.id;
  if (now.geo) {
    const [latitude, longitude, accuracy] = now.geo.split(/[,\s]+/).map(Number);
    await session.send("Emulation.setGeolocationOverride", { latitude, longitude, accuracy: accuracy || 50 });
    placed.add(id);
  } else {
    await session.send("Emulation.clearGeolocationOverride").catch(() => undefined);
    placed.delete(id);
  }
  try {
    await session.send("Emulation.setTimezoneOverride", { timezoneId: now.timezone });
  } catch {
    throw new Error(`${now.timezone} is not a time zone — use an IANA name like "Asia/Tokyo".`);
  }
  await session.send("Emulation.setLocaleOverride", now.locale ? { locale: now.locale } : {}).catch(() => {
    throw new Error(`${now.locale} is not a locale — use one like "fr-FR".`);
  });
  // The language a site reads off the request, not only the one `Intl` formats with. Only while a
  // locale is emulated: an override without metadata empties `navigator.userAgentData`, the client
  // hints a site may read — so it is set for a language and cleared (an empty agent) without one.
  const before = emulating.get(one)?.locale ?? "";
  if (now.locale) {
    await session.send("Emulation.setUserAgentOverride", { userAgent: one.contents.webContents.getUserAgent(), acceptLanguage: now.locale });
  } else if (before) {
    await session.send("Emulation.setUserAgentOverride", { userAgent: "" }).catch(() => undefined);
  }
  emulating.set(one, now);
  const said = [
    now.scheme ? `${now.scheme} color scheme` : "",
    now.motion ? "reduced motion" : "",
    now.network !== "none" ? `${now.network} network` : "",
    now.cpu > 1 ? `a CPU ${now.cpu}x slower` : "",
    now.geo ? `located at ${now.geo}` : "",
    now.locale ? `language ${now.locale}` : "",
    now.timezone ? `time zone ${now.timezone}` : "",
  ].filter(Boolean);
  await settle(one);
  announce(one);
  return { emulating: said.length ? said.join(", ") : "nothing — the page sees this machine as it is", ...statusOf(one) };
}

const consoleSaid = new WeakMap<Held, number>();

/** The console: every level, newest last — what was logged since the last time this was asked,
 *  or all that is kept with `all`. `errors` is the short version that rides on every answer. */
export function consoleOf(at: Target, how: { all?: boolean | undefined; level?: string | undefined } = {}): { console: string } & ViewStatus {
  const one = required(at);
  const session = cdpFor(one.contents.webContents);
  const since = how.all ? 0 : (consoleSaid.get(one) ?? 0);
  const now = Date.now();
  const wanted = (how.level ?? "").toLowerCase();
  const lines = session.consoleLog
    .filter((entry) => entry.at > since && (!wanted || entry.level === wanted || (wanted === "error" && entry.level === "exception")))
    .slice(-80)
    .map((entry) => `[${entry.level}] ${entry.text}${entry.where ? ` — ${entry.where}` : ""} (${Math.round((now - entry.at) / 1000)}s ago)`);
  consoleSaid.set(one, now);
  return { console: lines.length ? lines.join("\n") : how.all ? "nothing has been logged" : "nothing new has been logged since you last asked", ...statusOf(one) };
}

const QUIET_TYPES = new Set(["Image", "Font", "Stylesheet", "Media", "Manifest", "Other", "Ping", "CSPViolationReport", "Preflight", "Prefetch", "SignedExchange"]);

/** Requests the page made, newest last: the API calls, documents and scripts by default, every
 *  request with `all`, those whose address contains `filter`. Each has a ref (`r12`) to ask
 *  `network` for its headers and body. */
export function networkOf(at: Target, how: { all?: boolean | undefined; filter?: string | undefined } = {}): { requests: string } & ViewStatus {
  const one = required(at);
  const session = cdpFor(one.contents.webContents);
  const filter = (how.filter ?? "").toLowerCase();
  const lines = [...session.requests.values()]
    .filter((entry) => (how.all || filter || entry.failed || entry.status >= 400 || !QUIET_TYPES.has(entry.type)) && (!filter || entry.url.toLowerCase().includes(filter)))
    .slice(-60)
    .map((entry) => {
      const status = entry.failed ? `FAILED ${entry.failed}` : entry.status ? String(entry.status) : "pending";
      const size = entry.bytes ? ` ${entry.bytes > 1024 ? `${(entry.bytes / 1024).toFixed(1)}kB` : `${entry.bytes}B`}` : "";
      return `${entry.ref} ${entry.method} ${status} ${entry.type.toLowerCase()} ${shortUrl(entry.url)}${size}${entry.ms ? ` ${entry.ms}ms` : ""}`;
    });
  return { requests: lines.length ? lines.join("\n") : "no requests match", ...statusOf(one) };
}

const MAX_BODY_CHARS = 20_000;

/** One request in full: headers (logins hidden), what was sent, and the response body. */
export async function requestOf(at: Target, ref: string): Promise<{ request: string } & ViewStatus> {
  const one = required(at);
  // Not `needSession`: reading a body does not run in the page, so an open dialog is no reason not to.
  const session = await liveSession(one);
  if (!session) throw new Error("This page's DevTools session could not be opened, so its requests are not held.");
  const entry = [...session.requests.values()].find((candidate) => candidate.ref === ref);
  if (!entry) throw new Error(`${ref} is not a request this tab has kept — \`network\` lists the ones it has.`);
  let body = "";
  if (!entry.failed && entry.status) {
    try {
      const got = await session.send<{ body: string; base64Encoded: boolean }>("Network.getResponseBody", { requestId: entry.id });
      body = got.base64Encoded ? `(binary, ${Math.round((got.body.length * 3) / 4)} bytes)` : got.body;
    } catch {
      body = "(the body is no longer held — the page has moved on, or it was a redirect)";
    }
  }
  if (body.length > MAX_BODY_CHARS) body = `${body.slice(0, MAX_BODY_CHARS)}… (${body.length} chars)`;
  const headers = (all: Record<string, string>) => Object.entries(all).map(([name, value]) => `  ${name}: ${value}`).join("\n");
  const said = [
    `${entry.method} ${entry.url}`,
    `status: ${entry.failed ? `failed — ${entry.failed}` : entry.status} ${entry.mime}${entry.ms ? `, ${entry.ms}ms` : ""}`,
    `request headers:\n${headers(entry.requestHeaders)}`,
    entry.postData ? `sent:\n${entry.postData}` : "",
    `response headers:\n${headers(entry.responseHeaders)}`,
    body ? `body:\n${body}` : "",
  ].filter(Boolean);
  return { request: said.join("\n"), ...statusOf(one) };
}

/** The page as a PDF, the way printing it would come out. */
export async function pdf(at: Target): Promise<{ pdf: string; bytes: number } & ViewStatus> {
  const one = required(at);
  const blocking = cdpFor(one.contents.webContents).dialog;
  if (blocking) throw new Error(dialogSentence(blocking));
  await settle(one);
  const data = await one.contents.webContents.printToPDF({ printBackground: true });
  return { pdf: data.toString("base64"), bytes: data.length, ...statusOf(one) };
}

/**
 * The WebMCP tools the page in front offers — `list` (no `name`), or call one with its input.
 * A tool answers the MCP way (`{ content: [{ type: "text", text }] }`) or with any value; either is
 * said back as it came.
 */
export async function webmcp(at: Target, name = "", input: unknown = {}): Promise<{ tools: string } & ViewStatus> {
  const one = required(at);
  const session = await needSession(one);
  if (!name) {
    const listed = await session.send<{ result?: { value?: { name: string; description: string; schema: string }[] } }>("Runtime.evaluate", {
      expression: `[...(window.__kithTools || new Map()).values()].map((t) => ({ name: t.name, description: String(t.description || "").slice(0, 300), schema: t.inputSchema ? JSON.stringify(t.inputSchema).slice(0, 400) : "" }))`,
      returnByValue: true,
    });
    const tools = listed.result?.value ?? [];
    return {
      tools: tools.length
        ? tools.map((t) => `${t.name} — ${t.description}${t.schema ? `\n  input: ${t.schema}` : ""}`).join("\n")
        : "this page offers no WebMCP tools",
      ...statusOf(one),
    };
  }
  const since = Date.now();
  const ran = await session.orDialog(
    session.send<{ result?: { value?: unknown; type?: string }; exceptionDetails?: { exception?: { description?: string }; text?: string } }>(
      "Runtime.evaluate",
      {
        expression: `(async () => { const tool = (window.__kithTools || new Map()).get(${JSON.stringify(name)}); if (!tool) throw new Error(${JSON.stringify(`the page offers no tool called ${name}`)}); const client = { requestUserInteraction: async (callback) => callback() }; return await tool.execute(${JSON.stringify(input ?? {})}, client); })()`,
        awaitPromise: true,
        returnByValue: true,
        userGesture: true,
        timeout: 30_000,
      },
      35_000,
    ),
  );
  if (ran === "dialog") return { tools: "", ...statusOf(one) };
  if (ran.exceptionDetails) throw new Error(`${name} failed: ${ran.exceptionDetails.exception?.description?.split("\n")[0] ?? ran.exceptionDetails.text}`);
  const value = ran.result?.value;
  const content = (value as { content?: { type?: string; text?: string }[] } | undefined)?.content;
  const said = Array.isArray(content) ? content.map((part) => (part.type === "text" ? part.text : JSON.stringify(part))).join("\n") : JSON.stringify(value ?? null, null, 1);
  await settleAfterInput(one, since);
  announce(one);
  return { tools: `${name} answered:\n${(said ?? "").slice(0, MAX_VALUE_CHARS)}`, ...statusOf(one) };
}

/** The most frames one recording keeps — a long flow, not a film. */
const MAX_FRAMES = 150;

/**
 * Record what happens in the tab: `start`, then a frame after every act, each with a caption of
 * what was done drawn along its bottom, until `stop` hands back the folder of frames — which the
 * server turns into a GIF or an MP4 in his folder.
 *
 * Frames after each act rather than a screencast: a tab nobody is looking at paints nothing to
 * stream, and most of his browsing happens in one. A frame per step is also what a reviewer wants
 * from proof that a flow works — each step, said, in order — rather than seconds of waiting.
 */
export async function record(at: Target, action: string): Promise<{ recording: string; dir?: string; frames?: number } & ViewStatus> {
  const one = required(at);
  if (action === "start") {
    const root = path.join(app.getPath("userData"), "browser-recordings");
    prune(root);
    const dir = path.join(root, `${safeFileName(one.owner || "browser")}-${randomUUID().slice(0, 8)}`);
    fs.mkdirSync(dir, { recursive: true });
    one.recording = { dir, frames: 0 };
    await recordFrame(at, "start");
    return { recording: "recording — a frame after every act until `record` stop", ...statusOf(one) };
  }
  if (action === "stop") {
    const was = one.recording;
    if (!was) throw new Error("Nothing is being recorded — `record` start first.");
    await recordFrame(at, "end");
    one.recording = null;
    return { recording: `${was.frames} frames`, dir: was.dir, frames: was.frames, ...statusOf(one) };
  }
  throw new Error("record's action is start or stop.");
}

/** One frame of a recording in progress, with `caption` along its bottom. Never fails the act. */
export async function recordFrame(at: Target, caption: string): Promise<void> {
  const one = browsers.get(at.owner)?.active;
  const recording = one?.recording;
  if (!one || !recording || recording.frames >= MAX_FRAMES || one.contents.webContents.isDestroyed()) return;
  if (cdpFor(one.contents.webContents).dialog) return;
  const contents = one.contents.webContents;
  try {
    await contents.executeJavaScript(
      `(() => { document.getElementById("__kith-caption")?.remove(); const bar = document.createElement("div"); bar.id = "__kith-caption"; bar.textContent = ${JSON.stringify(caption.slice(0, 140))}; bar.setAttribute("style", "position:fixed;left:0;right:0;bottom:0;z-index:2147483647;pointer-events:none;font:600 15px/1.4 -apple-system,system-ui,sans-serif;color:#fff;background:rgba(17,17,17,.82);padding:8px 14px;"); document.documentElement.append(bar); })()`,
      false,
    );
    await delay(60);
    const { image } = await grab(one, null);
    recording.frames += 1;
    fs.writeFileSync(path.join(recording.dir, `frame-${String(recording.frames).padStart(4, "0")}.png`), image.toPNG());
  } catch {
    /* a frame missed is a frame missed; the act it follows already happened */
  } finally {
    await contents.executeJavaScript(`document.getElementById("__kith-caption")?.remove()`, false).catch(() => undefined);
  }
}

/** Google's thresholds: good up to the first, poor past the second. */
const VITALS: Record<string, [number, number, string]> = {
  lcp: [2500, 4000, "ms"],
  fcp: [1800, 3000, "ms"],
  cls: [0.1, 0.25, ""],
  tbt: [200, 600, "ms"],
  ttfb: [800, 1800, "ms"],
};

function rated(name: string, value: number): string {
  const [good, poor, unit] = VITALS[name] ?? [0, 0, ""];
  const said = unit === "ms" ? `${Math.round(value)}ms` : value.toFixed(3);
  return `${name.toUpperCase()} ${said} ${value <= good ? "good" : value <= poor ? "needs work" : "poor"}`;
}

/**
 * How fast the page in front loads and how much it does: a fresh load (`reload`, the default),
 * then Web Vitals (LCP and what it was, FCP, CLS, TBT from long tasks, TTFB), navigation timing,
 * the heaviest and slowest resources, and Chrome's own counters (script, layout and style time,
 * heap, DOM nodes). Under whatever `emulate` set — a slow CPU and network are how most people
 * meet the page. The summary Chrome DevTools for agents gives rather than a trace file: "LCP was
 * 3.2s, the hero image" is what gets acted on.
 */
export async function perf(at: Target, how: { reload?: boolean | undefined } = {}): Promise<{ perf: string } & ViewStatus> {
  const one = required(at);
  const session = await needSession(one);
  const contents = one.contents.webContents;
  // Painted while it loads: a hidden tab paints nothing, so it would report no LCP or FCP at all.
  await withSurface(one, async () => {
    // Reloaded through the protocol, not `loadURL`: the browser's own navigation is not under the
    // DevTools network emulation, so a "slow 3G" load measured an 8ms TTFB (his first real review).
    if (how.reload !== false) {
      const loaded = session.next("Page.loadEventFired", 60_000);
      await session.send("Page.reload", { ignoreCache: true });
      await loaded;
    }
    await settle(one);
    // LCP is final once the page has been quiet a moment; long tasks after load still count.
    await delay(1_500);
  });
  const page = (await contents.executeJavaScript(
    `(() => {
      const p = window.__kithPerf || { longTasks: [], cls: 0, lcp: 0, lcpWhat: "" };
      const nav = performance.getEntriesByType("navigation")[0] || {};
      const fcp = (performance.getEntriesByName("first-contentful-paint")[0] || {}).startTime || 0;
      const res = performance.getEntriesByType("resource").map((r) => ({ name: r.name, type: r.initiatorType, bytes: r.transferSize || r.encodedBodySize || 0, ms: Math.round(r.duration) }));
      return { p, fcp, ttfb: nav.responseStart || 0, dcl: nav.domContentLoadedEventEnd || 0, load: nav.loadEventEnd || 0, docBytes: nav.transferSize || 0, res, nodes: document.getElementsByTagName("*").length };
    })()`,
    true,
  )) as {
    p: { longTasks: [number, number][]; cls: number; lcp: number; lcpWhat: string };
    fcp: number;
    ttfb: number;
    dcl: number;
    load: number;
    docBytes: number;
    res: { name: string; type: string; bytes: number; ms: number }[];
    nodes: number;
  };
  const metrics = await session.send<{ metrics: { name: string; value: number }[] }>("Performance.getMetrics").catch(() => ({ metrics: [] }));
  const metric = (name: string) => metrics.metrics.find((one) => one.name === name)?.value ?? 0;
  const tbt = page.p.longTasks.reduce((sum, [, ms]) => sum + Math.max(0, ms - 50), 0);
  const totalBytes = page.docBytes + page.res.reduce((sum, r) => sum + r.bytes, 0);
  const heaviest = [...page.res].sort((a, b) => b.bytes - a.bytes).slice(0, 5).filter((r) => r.bytes > 0);
  const slowest = [...page.res].sort((a, b) => b.ms - a.ms).slice(0, 3).filter((r) => r.ms > 200);
  const settings = emulating.get(one);
  const under = settings && (settings.network !== "none" || settings.cpu > 1) ? ` (under ${[settings.network !== "none" ? settings.network : "", settings.cpu > 1 ? `CPU ${settings.cpu}x slower` : ""].filter(Boolean).join(", ")})` : "";
  const lines = [
    `Web Vitals${under}: ${[
      page.p.lcp ? rated("lcp", page.p.lcp) + (page.p.lcpWhat ? ` (${page.p.lcpWhat})` : "") : "LCP not reported",
      page.fcp ? rated("fcp", page.fcp) : "",
      rated("cls", page.p.cls),
      rated("tbt", tbt),
      page.ttfb ? rated("ttfb", page.ttfb) + (settings && settings.network !== "none" ? " (the first byte is not slowed by the emulation; everything after it is)" : "") : "",
    ].filter(Boolean).join(" · ")}`,
    `load: DOMContentLoaded ${Math.round(page.dcl)}ms, load ${Math.round(page.load)}ms; ${page.res.length + 1} request${page.res.length ? "s" : ""}, ${sizeOf(totalBytes)} transferred`,
    `main thread: ${page.p.longTasks.length} long task${page.p.longTasks.length === 1 ? "" : "s"}${page.p.longTasks.length ? `, longest ${Math.max(...page.p.longTasks.map(([, ms]) => ms))}ms` : ""}; script ${Math.round(metric("ScriptDuration") * 1000)}ms, layout ${Math.round(metric("LayoutDuration") * 1000)}ms, style ${Math.round(metric("RecalcStyleDuration") * 1000)}ms`,
    `memory: JS heap ${sizeOf(metric("JSHeapUsedSize"))}, ${page.nodes} DOM elements`,
    ...(heaviest.length ? [`heaviest: ${heaviest.map((r) => `${shortUrl(r.name)} ${sizeOf(r.bytes)}`).join(", ")}`] : []),
    ...(slowest.length ? [`slowest: ${slowest.map((r) => `${shortUrl(r.name)} ${r.ms}ms`).join(", ")}`] : []),
  ];
  announce(one);
  return { perf: lines.join("\n"), ...statusOf(one) };
}

/** The accessibility of the page in front — see `a11yAudit`. Grouped by rule, most first. */
export async function audit(at: Target): Promise<{ audit: string } & ViewStatus> {
  const one = required(at);
  const blocking = cdpFor(one.contents.webContents).dialog;
  if (blocking) throw new Error(dialogSentence(blocking));
  await settle(one);
  await listOf(one); // refs for what is found, so a fix can be clicked to
  const got = (await one.contents.webContents.executeJavaScript(a11yAudit(), true)) as {
    issues: { rule: string; what: string; said: string }[];
    total: number;
    checkedText: number;
  };
  if (!got.total) return { audit: `no problems found (${got.checkedText} pieces of text checked for contrast). Not checked here: keyboard traps, focus order, motion, captions — try Tab through it.`, ...statusOf(one) };
  const counts = new Map<string, number>();
  for (const issue of got.issues) counts.set(issue.rule, (counts.get(issue.rule) ?? 0) + 1);
  const summary = [...counts].sort((a, b) => b[1] - a[1]).map(([rule, n]) => `${rule} ${n}`).join(", ");
  const lines = got.issues.slice(0, 40).map((issue) => `[${issue.rule}] ${issue.what}: ${issue.said}`);
  const more = got.total > lines.length ? `\n… ${got.total - lines.length} more` : "";
  return { audit: `${got.total} problems — ${summary}\n${lines.join("\n")}${more}`, ...statusOf(one) };
}

/**
 * Fake the answers to requests whose address matches — an error, an empty list, a slow server —
 * or `list` the ones in force, or `clear` one (`id`) or all. Per tab, until cleared.
 */
export async function mockOf(
  at: Target,
  how: { action?: string | undefined; url?: string | undefined; status?: number | undefined; text?: string | undefined; delay?: number | undefined; id?: string | undefined },
): Promise<{ mocks: string } & ViewStatus> {
  const one = required(at);
  const session = await needSession(one);
  const action = how.action || (how.url ? "add" : "list");
  const line = (m: { id: string; pattern: string; status: number; delay: number; hits: number; body: string }) =>
    `${m.id} ${m.pattern} → ${m.status === 0 ? "fails" : m.status}${m.body ? ` (${m.body.length} chars)` : ""}${m.delay ? ` after ${m.delay}ms` : ""} — hit ${m.hits}×`;
  if (action === "add") {
    const pattern = (how.url ?? "").trim();
    if (!pattern) throw new Error('mock needs url: the address, or a part of it — "/api/orders".');
    const status = how.status ?? 200;
    if (status !== 0 && (status < 100 || status > 599)) throw new Error("status is an HTTP status, 100–599, or 0 to fail the request.");
    const made = await session.mock(pattern, status, how.text ?? "", how.delay ?? 0);
    return { mocks: `${line(made)} — reload or act to see the page use it`, ...statusOf(one) };
  }
  if (action === "clear") {
    const gone = await session.unmock(how.id ?? "");
    return { mocks: `cleared ${gone} — requests go to the real server again`, ...statusOf(one) };
  }
  return { mocks: session.mocks.length ? session.mocks.map(line).join("\n") : "no requests are mocked", ...statusOf(one) };
}

/** Does a cookie for `domain` belong to a page on `host` — the host itself or a parent of it? */
function belongsTo(host: string, domain: string): boolean {
  const bare = domain.replace(/^\./, "").toLowerCase();
  const name = host.toLowerCase();
  return !!bare && (name === bare || name.endsWith(`.${bare}`));
}

/** A storage key or cookie name whose value is somebody's login — shown by size, never by value. */
const SECRET_NAME = /sess|auth|token|jwt|sid\b|csrf|xsrf|key|secret|pass|login|credential|bearer/i;

function shown(name: string, value: string, all: boolean): string {
  if (!all && SECRET_NAME.test(name)) return `[hidden, ${value.length} chars]`;
  return value.length > 120 ? `${JSON.stringify(value.slice(0, 120))}… (${value.length} chars)` : JSON.stringify(value);
}

interface StorageState {
  cookies: { name: string; value: string; domain: string; path: string; expires: number; httpOnly: boolean; secure: boolean; sameSite: string }[];
  origins: { origin: string; localStorage: { name: string; value: string }[] }[];
}

/**
 * The page's cookies and storage — read, set, cleared, saved and restored.
 *
 * `list` says what is there: cookies for this address (with `httpOnly`, which a page's own
 * script cannot see) and the origin's `localStorage` and `sessionStorage`, values that look like
 * logins shown only by their size. `set` puts one value in, `clear` empties them all for this
 * site — a clean signed-out state — and `save` / `load` are Playwright's `storageState`, so a
 * signed-in state can be kept as a file and given back, or handed to a test.
 */
export async function storageOf(
  at: Target,
  how: { action: string; name?: string | undefined; text?: string | undefined; area?: string | undefined; all?: boolean | undefined; state?: string | undefined },
): Promise<{ storage: string; state?: string } & ViewStatus> {
  const one = required(at);
  const contents = one.contents.webContents;
  const blocking = cdpFor(contents).dialog;
  if (blocking) throw new Error(dialogSentence(blocking));
  const url = contents.getURL();
  if (!/^https?:/.test(url)) throw new Error("Open a page first — storage belongs to a site.");
  const origin = new URL(url).origin;
  const jar = session.fromPartition(one.partition).cookies;
  const local = async (code: string) => contents.executeJavaScript(code, true);

  switch (how.action || "list") {
    case "list": {
      const cookies = await jar.get({ url });
      const areas = (await local(`(() => { const read = (s) => { const out = []; for (let i = 0; i < s.length; i++) { const k = s.key(i); out.push([k, s.getItem(k) || ""]); } return out; }; return { local: read(localStorage), session: read(sessionStorage) }; })()`)) as { local: [string, string][]; session: [string, string][] };
      const all = how.all === true;
      const lines = [
        `cookies for ${new URL(url).host}: ${cookies.length || "none"}`,
        ...cookies.map((c) => `  ${c.name} = ${shown(c.name, c.value, all)}${c.httpOnly ? " httpOnly" : ""}${c.secure ? " secure" : ""}${c.session ? " (until the browser closes)" : c.expirationDate ? ` (expires ${new Date(c.expirationDate * 1000).toISOString().slice(0, 10)})` : ""}`),
        `localStorage: ${areas.local.length || "empty"}`,
        ...areas.local.map(([k, v]) => `  ${k} = ${shown(k, v, all)}`),
        `sessionStorage: ${areas.session.length || "empty"}`,
        ...areas.session.map(([k, v]) => `  ${k} = ${shown(k, v, all)}`),
      ];
      return { storage: lines.join("\n"), ...statusOf(one) };
    }
    case "set": {
      const name = (how.name ?? "").trim();
      if (!name) throw new Error("storage set needs a name, and text for its value.");
      const area = how.area || "local";
      if (area === "cookie") await jar.set({ url, name, value: how.text ?? "", path: "/" });
      else if (area === "local" || area === "session") await local(`${area}Storage.setItem(${JSON.stringify(name)}, ${JSON.stringify(how.text ?? "")})`);
      else throw new Error("area is local, session or cookie.");
      return { storage: `set ${area} ${name}`, ...statusOf(one) };
    }
    case "clear": {
      await session.fromPartition(one.partition).clearStorageData({ origin, storages: ["cookies", "localstorage", "indexdb", "cachestorage", "serviceworkers"] });
      for (const cookie of await jar.get({ url })) await jar.remove(url, cookie.name);
      await local("try { sessionStorage.clear(); localStorage.clear(); } catch (_) {}");
      return { storage: `cleared the cookies and storage of ${origin} — reload to see the page signed out`, ...statusOf(one) };
    }
    case "save": {
      const host = new URL(url).hostname;
      // This site's cookies and its parent domains' — `.example.com` for `app.example.com` — and no
      // other site's: a suffix match on the text gave `mybank.com` the cookies of `bank.com`.
      const cookies = (await jar.get({})).filter((c) => belongsTo(host, c.domain ?? ""));
      const items = (await local(`(() => { const out = []; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); out.push({ name: k, value: localStorage.getItem(k) || "" }); } return out; })()`)) as { name: string; value: string }[];
      const state: StorageState = {
        cookies: cookies.map((c) => ({
          name: c.name,
          value: c.value,
          domain: c.domain ?? host,
          path: c.path ?? "/",
          expires: c.expirationDate ?? -1,
          httpOnly: !!c.httpOnly,
          secure: !!c.secure,
          sameSite: c.sameSite === "strict" ? "Strict" : c.sameSite === "no_restriction" ? "None" : "Lax",
        })),
        origins: [{ origin, localStorage: items }],
      };
      return { storage: `${state.cookies.length} cookies and ${items.length} localStorage items of ${origin}`, state: JSON.stringify(state, null, 1), ...statusOf(one) };
    }
    case "load": {
      let state: StorageState;
      try {
        state = JSON.parse(how.state ?? "") as StorageState;
      } catch {
        throw new Error("That file is not a saved storage state.");
      }
      let cookies = 0;
      const here = new URL(url).hostname;
      const others = (state.cookies ?? []).filter((c) => !belongsTo(here, c.domain));
      // Only this site's: a state file is restored onto the site the tab is on, which is the one the
      // person was asked about — not every domain somebody put in the file.
      for (const c of (state.cookies ?? []).filter((c) => belongsTo(here, c.domain))) {
        const domain = c.domain.replace(/^\./, "");
        await jar.set({
          url: `${c.secure ? "https" : "http"}://${domain}${c.path || "/"}`,
          name: c.name,
          value: c.value,
          domain: c.domain,
          path: c.path || "/",
          secure: c.secure,
          httpOnly: c.httpOnly,
          ...(c.expires > 0 ? { expirationDate: c.expires } : {}),
          sameSite: c.sameSite === "Strict" ? "strict" : c.sameSite === "None" ? "no_restriction" : "lax",
        });
        cookies += 1;
      }
      const stored = (state.origins ?? []).find((entry) => entry.origin === origin);
      if (stored) await local(`(${JSON.stringify(stored.localStorage)}).forEach((item) => localStorage.setItem(item.name, item.value))`);
      const elsewhere = [...new Set([...(state.origins ?? []).filter((entry) => entry.origin !== origin).map((entry) => entry.origin), ...others.map((c) => c.domain)])];
      return {
        storage: `restored ${cookies} cookies${stored ? ` and ${stored.localStorage.length} localStorage items` : ""}${elsewhere.length ? `; not restored here: ${elsewhere.join(", ")} — open each and load again` : ""} — reload to use them`,
        ...statusOf(one),
      };
    }
    default:
      throw new Error("storage's action is list, set, clear, save or load.");
  }
}

/** The tallest whole-page picture taken; past it, the picture is cut and says so. */
const MAX_FULL_HEIGHT = 8_000;

/** A picture of the whole page, top to bottom, not just what fits the viewport. */
export async function lookWhole(at: Target): Promise<{ pictures: Picture[] } & ViewStatus> {
  const one = required(at);
  await settle(one);
  const session = await needSession(one);
  const take = async () => {
    const metrics = await session.send<{ cssContentSize?: { width: number; height: number }; contentSize?: { width: number; height: number } }>("Page.getLayoutMetrics");
    const size = metrics.cssContentSize ?? metrics.contentSize ?? { width: 1280, height: 800 };
    const width = Math.ceil(size.width);
    const full = Math.ceil(size.height);
    const height = Math.min(full, MAX_FULL_HEIGHT);
    const shot = await session.send<{ data: string }>(
      "Page.captureScreenshot",
      { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width, height, scale: 1 } },
      20_000,
    );
    return { png: shot.data, width, height, full };
  };
  const got = onScreen(one) ? await take().catch(() => onStage(one, take)) : await onStage(one, take);
  const picture: Picture = { png: got.png, width: got.width, height: got.height, ...(await drawnIn(one, { down: got.height })) };
  if (got.full > got.height) picture.note = `the page is ${got.full}px tall; this picture stops at ${got.height}px`;
  return { pictures: [picture], ...statusOf(one) };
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
  // Words that are plainly a selector are looked for both ways, and are gone when both are.
  const either = !selector && looksLikeSelector(text);
  let bySelector = false;
  const check = async (): Promise<boolean> => {
    if (url) return contents.getURL().includes(url);
    try {
      const answer = (await contents.executeJavaScript(seen(text, selector), false)) as boolean | "bad";
      if (answer === "bad") throw new SelectorError();
      if (answer || !either) return answer;
      const drawn = (await contents.executeJavaScript(seen("", text), false)) === true;
      bySelector ||= drawn;
      return drawn;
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
  if (limit > 0) recordStep(one, { kind: "wait", text: bySelector ? "" : text, selector: bySelector ? text : selector, url, gone });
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
    if (local && got.drawn) {
      const state = await stateOf(one);
      if (state) got.text += `\npage state: ${state}`;
    }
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

/** The objects a page that draws itself keeps, by name — see `pageState`. Only for an app served
 *  from this machine: on a website it would be a list of somebody's analytics. */
async function stateOf(one: Held): Promise<string> {
  const session = await liveSession(one);
  if (!session || session.dialog) return "";
  try {
    const { names } = await session.send<{ names?: string[] }>("Runtime.globalLexicalScopeNames", {}, 500);
    const ran = await session.send<{ result?: { value?: unknown } }>(
      "Runtime.evaluate",
      { expression: pageState(names ?? []), returnByValue: true, timeout: WATCH_MS },
      WATCH_MS + 600,
    );
    return typeof ran.result?.value === "string" ? ran.result.value : "";
  } catch {
    return "";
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
  /** Anything else the picture needs said about it — a whole page cut at its tallest. */
  note?: string;
  /** Against a picture that was kept: this is the one to keep, it is the same, or it differs — see
   *  `lookAgainst`. */
  baseline?: "kept" | "same" | "different";
  /** What to keep it under: the size it is of and how sharp the display was. */
  key?: string;
  /** The files that drew what is in it, on a page served from this machine — see `drawnIn`. */
  drawn_by?: string[];
  /** Some of it was drawn by code the page could not name. */
  unnamed?: true;
}

/** How long the files are waited for. The first look at a bundled app fetches the bundle's map. */
const DRAWN_WAIT_MS = 2_500;

/**
 * The files that drew what a picture shows, to go with the picture.
 *
 * The server keeps them, and asks before a turn ends whether every screen that was changed has been
 * seen since. So it is asked at the moment of the picture, of what is in it, and says when there is
 * more than it could name: a screen left out of this for good would be asked about for ever.
 */
async function drawnIn(one: Held, area: Parameters<typeof drawnBy>[0]): Promise<Pick<Picture, "drawn_by" | "unnamed">> {
  const contents = one.contents.webContents;
  if (!servedHere(contents.getURL())) return {};
  try {
    const got = (await Promise.race([
      contents.executeJavaScript(drawnBy(area), false),
      delay(LIST_MS).then(() => null),
    ])) as Drawn | null;
    if (!got) return { unnamed: true };
    const found = await sourcesFor(Object.fromEntries(got.places.entries()), DRAWN_WAIT_MS);
    const files = [...new Set(Object.values(found).map((file) => file.replace(/:\d+$/, "")))];
    // A server in a container names a chunk that is not on this disk.
    const unnamed = got.unnamed || got.places.some((one, index) => "url" in one && one.url.startsWith("file:") && !found[index]);
    return { ...(files.length ? { drawn_by: files } : {}), ...(unnamed ? { unnamed: true as const } : {}) };
  } catch {
    return {};
  }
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
  how: { sizes?: string[] | undefined; turn?: string | undefined; whole?: boolean | undefined; labels?: boolean | undefined } = {},
): Promise<{ pictures: Picture[] } & ViewStatus> {
  const one = required(at);
  await settle(one);
  if (how.labels) return labelledLook(one);
  const sizes = (how.sizes ?? []).filter(Boolean);
  if (sizes.length > MAX_LOOK_SIZES) throw new Error(`A look takes up to ${MAX_LOOK_SIZES} sizes at once.`);
  if (!sizes.length) return { pictures: [{ ...(await pictureOf(one, how)), ...(await drawnIn(one, "view")) }], ...statusOf(one) };
  const wanted = sizes.map((size) => ({ size, viewport: viewportNamed(size) }));
  const was = one.viewport;
  const pictures: Picture[] = [];
  try {
    for (const { size, viewport } of wanted) {
      setViewport(one, viewport);
      await laidOut(one);
      const label = VIEWPORT_PRESETS[size.trim().toLowerCase()] ? `${size.trim().toLowerCase()} ${viewport.width}×${viewport.height}` : `${viewport.width}×${viewport.height}`;
      pictures.push({ ...(await pictureOf(one, how)), size: label, ...(await drawnIn(one, "view")) });
    }
  } finally {
    setViewport(one, was);
  }
  return { pictures, ...statusOf(one) };
}

/** The widest a sheet of moments is made: about one look's worth of picture, however many it holds. */
const SHEET_WIDTH = 1_280;
const MAX_MOMENTS = 12;
const MAX_FILM_MS = 10_000;

/**
 * Several moments of the page in one picture, captioned with when each was taken.
 *
 * A single picture cannot show whether something moves, or how; finding out took a pause and a look,
 * several times over. Taken evenly across `over` milliseconds, of the page or of one thing on it. When
 * nothing moved it says so and gives one ordinary picture, since twelve of the same are none better.
 */
export async function lookOver(
  at: Target,
  where: { selector?: string | undefined; text?: string | undefined; ref?: string | undefined; pad?: number | undefined },
  how: { frames: number; over: number },
): Promise<{ pictures: Picture[]; columns: number; cell: { width: number; height: number }; options?: string[] } & ViewStatus> {
  const one = required(at);
  await settle(one);
  const none = { columns: 0, cell: { width: 0, height: 0 } };
  let crop: Rect | null = null;
  let area: Rect | "view" = "view";
  if (where.selector || where.text || where.ref) {
    const { found } = await byWordsOrSelector<Rect | { options: string[] } | { invalid: string } | Stale>(one, where, boxOf);
    if ("stale" in found) throw await staleRef(one, found);
    if ("invalid" in found) throw new Error(`${found.invalid} is not a CSS selector I can use.`);
    if ("options" in found) return { pictures: [], ...none, options: found.options, ...statusOf(one) };
    await one.contents.webContents.executeJavaScript(NEXT_FRAME, false);
    crop = padded(found, clampPad(where.pad));
    area = found;
  }
  const count = Math.max(2, Math.min(MAX_MOMENTS, Math.round(how.frames)));
  const over = Math.max(100, Math.min(MAX_FILM_MS, how.over));
  const started = Date.now();
  const taken: { image: Electron.NativeImage; at: number }[] = [];
  for (let n = 0; n < count; n += 1) {
    const due = started + (over * n) / (count - 1);
    if (Date.now() < due) await delay(due - Date.now());
    const { image } = await grab(one, crop);
    taken.push({ image, at: Date.now() - started });
  }
  const drawn = await drawnIn(one, area);
  const first = taken[0]!.image;
  const size = first.getSize();
  const columns = columnsFor(count, size.width, size.height);
  const cellWidth = Math.min(size.width, Math.floor((SHEET_WIDTH - (columns - 1) * 4) / columns));
  const digits = over < 1_000 ? 2 : 1;
  const cells = taken.map(({ image, at: when }) => {
    const small = image.resize({ width: cellWidth });
    return { bitmap: small.toBitmap(), ...small.getSize(), label: `${(when / 1000).toFixed(digits)}s` };
  });
  const cell = { width: cells[0]!.width, height: cells[0]!.height };
  const span = `${(taken[count - 1]!.at / 1000).toFixed(digits)}s`;
  const moved = cells
    .slice(1)
    .map((now, n) => (now.width === cells[n]!.width && now.height === cells[n]!.height ? changedBox(cells[n]!.bitmap, now.bitmap, now.width, now.height) : null))
    .filter((box) => !!box && box.pixels > BLINK_PIXELS) as Rect[];
  if (!moved.length) {
    const note = `nothing moved in ${span}, so this is one picture of it`;
    return { pictures: [{ png: first.toPNG().toString("base64"), ...size, note, ...drawn }], columns: 1, cell: size, ...statusOf(one) };
  }
  const made = sheet(cells, columns);
  const png = nativeImage.createFromBitmap(made.bitmap, { width: made.width, height: made.height }).toPNG().toString("base64");
  // Where on the page it moves, in the page's own pixels — which is what the next look can crop to.
  const scale = size.width / cell.width;
  const left = Math.min(...moved.map((box) => box.x)) * scale + (crop ? Math.max(0, crop.x) : 0);
  const top = Math.min(...moved.map((box) => box.y)) * scale + (crop ? Math.max(0, crop.y) : 0);
  const right = Math.max(...moved.map((box) => box.x + box.width)) * scale + (crop ? Math.max(0, crop.x) : 0);
  const bottom = Math.max(...moved.map((box) => box.y + box.height)) * scale + (crop ? Math.max(0, crop.y) : 0);
  const note =
    `${count} moments over ${span}, left to right${count > columns ? " and then down" : ""}, each under its time. ` +
    `Moving: the ${Math.round(right - left)}×${Math.round(bottom - top)} at ${Math.round(left)},${Math.round(top)} of the page`;
  return { pictures: [{ png, width: made.width, height: made.height, note, ...drawn }], columns, cell, ...statusOf(one) };
}

/** The size a kept picture is taken at when nobody names one: what a tab in no pane has. */
const KEPT_AT = { width: DEFAULT_BOUNDS.width, height: DEFAULT_BOUNDS.height };

/**
 * The page held to a picture kept of it, at one size or several.
 *
 * `against` is what was kept, by size — "1280x800" — and a size with nothing kept answers with the
 * picture to keep. The size is always a fixed one: a tab's own is whatever its pane happens to be,
 * and a page laid out at another width differs everywhere.
 *
 * Held still while it is taken, or nothing with a spinner on it would ever be the same twice.
 */
export async function lookAgainst(
  at: Target,
  how: { against: Record<string, string>; sizes?: string[] | undefined; ignore?: string[] | undefined; update?: boolean | undefined },
): Promise<{ pictures: Picture[] } & ViewStatus> {
  const one = required(at);
  await settle(one);
  const contents = one.contents.webContents;
  const sizes = (how.sizes ?? []).filter(Boolean);
  if (sizes.length > MAX_LOOK_SIZES) throw new Error(`A look takes up to ${MAX_LOOK_SIZES} sizes at once.`);
  const was = one.viewport;
  const wanted = sizes.length ? sizes.map((size) => ({ size, viewport: viewportNamed(size) })) : [{ size: "", viewport: was ?? KEPT_AT }];
  const pictures: Picture[] = [];
  const caret = await contents.insertCSS("* { caret-color: transparent !important; }", { cssOrigin: "user" }).catch(() => "");
  try {
    for (const { size, viewport } of wanted) {
      if (one.viewport?.width !== viewport.width || one.viewport.height !== viewport.height) {
        setViewport(one, viewport);
        await laidOut(one);
      }
      const { boxes, missing, invalid } = (await contents.executeJavaScript(holdStill(how.ignore ?? []), false)) as {
        boxes: Rect[];
        missing: string[];
        invalid: string;
      };
      if (invalid) throw new Error(`${invalid} is not a CSS selector I can use.`);
      const { image, sharpness } = await atItsOwnSize(one, viewport);
      const key = keptAs(viewport.width, viewport.height, sharpness);
      const kept = how.update ? "" : (how.against[key] ?? "");
      const picture: Picture = {
        ...(kept ? heldTo(image, kept, viewport, boxes) : toKeep(image, viewport)),
        key,
        ...(await drawnIn(one, "view")),
      };
      if (picture.baseline === "kept") {
        const elsewhere = Object.keys(how.against).some((one) => one.startsWith(`${viewport.width}x${viewport.height}@`));
        picture.note = how.update
          ? "kept in place of the last one"
          : elsewhere
            ? "the one kept before is from a display of another sharpness, so this one is kept beside it and nothing was compared"
            : "none was kept at this size before, so nothing was compared; later looks are held to this one";
      }
      if (missing.length) picture.note = [picture.note, `nothing on the page is ${missing.join(" or ")}, so nothing was ignored for it`].filter(Boolean).join("; ");
      pictures.push({ ...picture, ...(size ? { size: `${VIEWPORT_PRESETS[size.trim().toLowerCase()] ? `${size.trim().toLowerCase()} ` : ""}${viewport.width}×${viewport.height}` } : {}) });
    }
  } finally {
    await contents.executeJavaScript(letMove(), false).catch(() => undefined);
    if (caret) await contents.removeInsertedCSS(caret).catch(() => undefined);
    if (one.viewport !== was) setViewport(one, was);
  }
  return { pictures, ...statusOf(one) };
}

/**
 * The page at its own size, whatever size its pane draws it at — always from the stage.
 *
 * A pane narrower than the page draws it smaller, and enlarged again the edge of every letter is
 * somewhere else: held to the picture of the same page behind the window, one digit's change was
 * lost in it. Taken the same way each time, two pictures of an unchanged page are the same dots.
 */
async function atItsOwnSize(one: Held, viewport: { width: number; height: number }): Promise<{ image: Electron.NativeImage; sharpness: number }> {
  const taken = await onStage(one, () => one.contents.webContents.capturePage(), viewport);
  const { width } = taken.getSize();
  if (width < 1) throw new Error("The page gave an empty picture.");
  return { image: width === viewport.width ? taken : taken.resize({ width: viewport.width }), sharpness: width / viewport.width };
}

function toKeep(image: Electron.NativeImage, viewport: { width: number; height: number }): Picture {
  return { png: image.toPNG().toString("base64"), ...viewport, baseline: "kept" };
}

function heldTo(image: Electron.NativeImage, png: string, viewport: { width: number; height: number }, ignored: Rect[]): Picture {
  const before = nativeImage.createFromBuffer(Buffer.from(png, "base64"));
  if (before.isEmpty()) return { png: "", ...viewport, baseline: "different", note: "the picture that was kept cannot be read" };
  const [then, now] = [before, image].map((one) => {
    const page = one.getSize().width === viewport.width ? one : one.resize({ width: viewport.width });
    const size = page.getSize();
    const bitmap = page.toBitmap();
    blankOut(bitmap, size.width, size.height, ignored);
    return { ...size, bitmap };
  }) as [{ width: number; height: number; bitmap: Buffer }, { width: number; height: number; bitmap: Buffer }];
  const height = then.width === now.width ? sameHeight(then.height, now.height) : 0;
  if (!height) {
    const was = before.getSize();
    return { png: "", ...viewport, baseline: "different", note: `the picture that was kept is ${was.width}×${was.height}, not this size` };
  }
  const box = changedBox(then.bitmap, now.bitmap, now.width, height);
  if (!box || box.pixels <= BLINK_PIXELS) return { png: "", ...viewport, baseline: "same", same: "the same as the picture kept of it" };
  const shown = sideBySide(box, viewport.width, viewport.height);
  const cells = [
    { label: "before", image: before },
    { label: "now", image },
  ].map(({ label, image: full }) => {
    const size = full.getSize();
    const page = size.width === viewport.width ? full : full.resize({ width: viewport.width, height: viewport.height });
    const small = page.crop(shown.crop).resize({ width: shown.width });
    return { label, bitmap: small.toBitmap(), ...small.getSize() };
  });
  const made = sheet(cells, 2);
  return {
    png: nativeImage.createFromBitmap(made.bitmap, { width: made.width, height: made.height }).toPNG().toString("base64"),
    width: made.width,
    height: made.height,
    baseline: "different",
    note:
      `${shareOf(box.pixels, now.width, height)} of it differs, all of it in the ${box.width}×${box.height} ` +
      `at ${box.x},${box.y}: as it was kept, and now`,
  };
}

/** A picture with every listed element's ref drawn on it — always whole, never "unchanged",
 *  because the marks are the point of it. The list is refreshed first, so the marks are this
 *  page's and match the `elements` the answer carries. */
async function labelledLook(one: Held): Promise<{ pictures: Picture[] } & ViewStatus> {
  const contents = one.contents.webContents;
  await listOf(one);
  const drawn = Number(await contents.executeJavaScript(labelRefs(), false)) || 0;
  try {
    // Not a frame wait: a hidden tab paints no frames until `grab` lends it to the stage, which
    // waits for one itself. A tab on screen paints within a frame of this.
    await delay(60);
    const { image, width, height } = await grab(one, null);
    return {
      pictures: [
        { png: image.toPNG().toString("base64"), width, height, note: `${drawn} elements marked with their refs`, ...(await drawnIn(one, "view")) },
      ],
      ...statusOf(one),
    };
  } finally {
    await contents.executeJavaScript(unlabelRefs(), false).catch(() => undefined);
  }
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
    // On screen, the pane's own surface is copied. Off it, the tab is lent to the stage first —
    // and a copy that fails on screen is tried once more there, because "on screen" is the app's
    // belief about the pane and the window can be away in ways it is not told about.
    const image = onScreen(one) ? await take().catch(() => onStage(one, take)) : await onStage(one, take);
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

/**
 * Is this tab painted in a pane right now — the front tab of a browser a pane is showing, in a
 * window that is itself on screen?
 *
 * **The window half is what most failed pictures were.** Closing Kith's window hides it and
 * leaves its layout as it was, so the pane still had a rectangle and this said yes. A view in a
 * hidden or minimized window that has navigated since has no surface to copy, and `capturePage`
 * fails with `UnknownVizError` (reproduced, Electron 43: navigate after `hide()` or `minimize()`
 * → UnknownVizError, and `Page.captureScreenshot` hangs; the same view lent to the stage → fine).
 * 61 of 65 failed `look`s from Oct 28 to Dec 7 had a good one within a minute in the same chat,
 * and most were at four in the morning — Kith working with his window closed.
 */
function onScreen(one: Held): boolean {
  const window = getMainWindow();
  const showing = !!window && !window.isDestroyed() && window.isVisible() && !window.isMinimized();
  return showing && paneShows(one);
}

/** Does a pane show this tab — whether or not the window that pane is in is on screen? What a
 *  view lent to the stage goes back to: hidden behind a closed window, but shown in its pane, so
 *  it is there when the window comes back without waiting for the pane to measure again. */
function paneShows(one: Held): boolean {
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
function onStage<T>(one: Held, work: () => Promise<T>, ownSize?: { width: number; height: number }): Promise<T> {
  const run = stageQueue.then(async () => {
    const stage = stageWindow();
    const main = getMainWindow();
    if (ownSize) applyEmulation(one, 1); // not the size its pane draws it at — see `atItsOwnSize`
    const back = one.bounds ?? { ...DEFAULT_BOUNDS };
    const bounds = ownSize ? { x: 0, y: 0, ...ownSize } : back;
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
      one.contents.setBounds({ x: back.x, y: back.y, width: back.width, height: back.height });
      // A pane may have started showing this tab while it was away; put it where the pane wants it.
      if (paneShows(one) && one.browser.rect) {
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

// --------------------------------------------------------------------------- //
// Sound
// --------------------------------------------------------------------------- //

/**
 * One switch that silences the whole browser — every tab, private or not, every sign-in popup —
 * and stays as it was set across restarts.
 *
 * His agents open game prototypes and video pages while you watch a film or take a call; a page
 * that starts playing in a tab nobody is looking at is noise with no way to find its source. It is
 * a person's setting: the `browser` tool has no act that reads or changes it, so the model cannot
 * unmute what you muted. Kept in the main process, beside `window-state.json`, because the main
 * process is what makes the pages and has to know before the first one is made.
 */
let muted_: boolean | null = null;

/** Read on first use, not at import: `userData` is not settled until `main.ts` has run. */
function muted(): boolean {
  if (muted_ === null) muted_ = readMuted();
  return muted_;
}

function soundFile(): string {
  return path.join(app.getPath("userData"), "browser-sound.json");
}

function readMuted(): boolean {
  try {
    return (JSON.parse(fs.readFileSync(soundFile(), "utf8")) as { muted?: unknown }).muted === true;
  } catch {
    return false; // no file yet: sound on, as a browser is
  }
}

export function isBrowserMuted(): boolean {
  return muted();
}

export function setBrowserMuted(value: boolean): boolean {
  muted_ = value;
  try {
    fs.writeFileSync(soundFile(), JSON.stringify({ muted: value }));
  } catch {
    // Unwritable profile: the switch still holds until the app quits.
  }
  for (const browser of browsers.values()) {
    for (const one of browser.tabs) {
      if (!one.contents.webContents.isDestroyed()) one.contents.webContents.setAudioMuted(value);
      for (const popup of one.popups) if (!popup.isDestroyed()) popup.webContents.setAudioMuted(value);
    }
    announce(browser);
  }
  return value;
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
  /* On every desktop, so showing it never moves you. A macOS window belongs to the Space it was
   * first shown on, and ordering one in on a Space you are not looking at makes the Dock switch to
   * it ("ordered on non-visible space") — taking you to whatever app lives there. That was Kith
   * "jumping to the last app": an agent's `look` at a tab nobody had on screen, nine times in six
   * hours on Dec 18, always to the desktop the stage happened to be born on. Full-screen too, for a
   * film playing full screen. `skipTransformProcessType`, or Electron hides the Dock icon to get it. */
  stage_.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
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
  { png: string; width: number; height: number; selector: string; label: string; options: string[] } & Pick<Picture, "drawn_by" | "unnamed"> & ViewStatus
> {
  const one = required(at);
  await settle(one);
  const pad = clampPad(where.pad);
  const contents = one.contents.webContents;
  const { found } = await byWordsOrSelector<
    | { x: number; y: number; width: number; height: number; selector: string; label: string }
    | { options: string[] }
    | { invalid: string }
    | Stale
  >(one, where, boxOf);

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
    ...(await drawnIn(one, found)),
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
  contents.webContents.setAudioMuted(muted());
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
    downloads: [],
    recording: null,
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
    watches: new Map(),
    keysDown: new Map(),
    keysTimer: null,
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
  // Before the first page, so a dialog, a console line or a request from its very first moment
  // is seen — a dialog the session was not watching for blocks the page with nothing to answer it.
  // A tab has no target to turn the domains on in until something loads, so it loads a blank page
  // first; `loadInto` waits for the session before the real page, which then starts with the
  // dialog, perf and WebMCP wrappers already in it (without this a fast local page beat them).
  void cdpFor(contents.webContents).start();
  void contents.webContents.loadURL("about:blank").catch(() => undefined);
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

  // Nothing a page asks for is granted — except a location that `emulate` made up for that tab.
  target.setPermissionRequestHandler((contents, permission, callback) =>
    callback(permission === "geolocation" && !!contents && placed.has(contents.id)),
  );
  target.setPermissionCheckHandler((contents, permission) => permission === "geolocation" && !!contents && placed.has(contents.id));
  // Downloads go nowhere. Nothing in Kith serves files a page saved, and a save dialog opening
  // over the app from a page in a tab is not something anybody asked for.
  //
  // Said, though, rather than swallowed. A link that turns out to be a file used to do nothing
  // at all — to the person clicking it and to the model opening it — which reads as a broken
  // link rather than as a browser that declines to save files.
  /* Downloads. A file the *person* asks for — the tab is on screen and Kith is not acting on it —
   * gets the ordinary save dialog. One that comes of Kith's acting, or of a tab nobody can see,
   * is saved without a dialog into a holding folder in the app's data, listed on his next answer,
   * and put into his folder only when he keeps it (`downloads` with a path) — which the server
   * gates like any write, and like any other act on a website you are signed into.
   *
   * Executables and installers are refused either way for him: the 2026 baseline every agent
   * browser holds (Antigravity, Atlas), and the one download that is an action rather than a file. */
  target.on("will-download", (event, item, source) => {
    const one = [...browsers.values()]
      .flatMap((browser) => browser.tabs)
      .find((view) => view.contents.webContents === source);
    if (!one) {
      event.preventDefault();
      return;
    }
    one.downloaded = Date.now();
    if (cdpFor(one.contents.webContents).personsTurn) return; // theirs: Electron's own save dialog
    const name = safeFileName(item.getFilename() || "download");
    if (EXECUTABLE.test(name)) {
      event.preventDefault();
      one.failure = `${name} is a program or an installer, and this browser does not download those for Kith.`;
      announce(one);
      return;
    }
    const held: Download = {
      id: `d${(downloadSeq += 1)}`,
      name,
      url: item.getURL(),
      page: one.contents.webContents.getURL(),
      bytes: item.getTotalBytes(),
      state: "downloading",
      path: holdingPath(one.owner, name),
      told: false,
    };
    item.setSavePath(held.path);
    one.downloads.push(held);
    item.on("updated", () => {
      held.bytes = Math.max(held.bytes, item.getReceivedBytes());
    });
    item.once("done", (_done, state) => {
      held.state = state === "completed" ? "done" : state;
      held.bytes = item.getReceivedBytes();
      announce(one);
    });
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
  return `${name} is a file download — see \`downloads\`.`;
}

/** A file the page gave Kith, held until he keeps it. */
export interface Download {
  id: string;
  name: string;
  url: string;
  /** The page it came from: what a `blob:` or `data:` download — most "Export" buttons — is
   *  judged by, having no host of its own. */
  page: string;
  bytes: number;
  state: "downloading" | "done" | "cancelled" | "interrupted";
  path: string;
  /** Said on an answer already, so it is said once. */
  told: boolean;
}

let downloadSeq = 0;

/** Programs and installers: never downloaded for him. Archives and documents are. */
const EXECUTABLE = /\.(dmg|pkg|mpkg|app|exe|msi|msix|com|scr|bat|cmd|command|tool|ps1|vbs|jar|apk|aab|ipa|deb|rpm|run|bin|workflow|scpt|terminal)$/i;

function safeFileName(name: string): string {
  return name.replace(/[/\\:\0]/g, "_").replace(/^\.+/, "").slice(0, 180) || "download";
}

/** Holding folders older than this are cleared when a new file arrives: kept, a download is in his
 *  folder already; not kept in a week, it was not wanted. */
const HOLD_DAYS = 7;

function prune(root: string): void {
  try {
    const cutoff = Date.now() - HOLD_DAYS * 86_400_000;
    for (const entry of fs.readdirSync(root, { withFileTypes: true })) {
      const where = path.join(root, entry.name);
      if (fs.statSync(where).mtimeMs < cutoff) fs.rmSync(where, { recursive: true, force: true });
    }
  } catch {
    /* tidying; never in the way of the file that arrived */
  }
}

/** Where a download waits: the app's data, one folder per conversation, never his folder. */
function holdingPath(owner: string, name: string): string {
  const root = path.join(app.getPath("userData"), "browser-downloads");
  prune(root);
  const dir = path.join(root, safeFileName(owner || "browser"));
  fs.mkdirSync(dir, { recursive: true });
  return path.join(dir, `${randomUUID().slice(0, 8)}-${name}`);
}

function sizeOf(bytes: number): string {
  return bytes >= 1_048_576 ? `${(bytes / 1_048_576).toFixed(1)}MB` : bytes >= 1024 ? `${(bytes / 1024).toFixed(1)}kB` : `${bytes}B`;
}

function downloadLine(held: Download): string {
  const from = shortUrl(held.url);
  return `${held.id} ${held.name} ${sizeOf(held.bytes)} ${held.state === "done" ? "" : `(${held.state}) `}from ${from}`.replace(/\s+/g, " ").trim();
}

/** Downloads in this conversation's tabs not yet said on an answer — said once each. */
export function newDownloads(at: Target): string[] {
  const browser = browsers.get(at.owner);
  if (!browser) return [];
  const fresh = browser.tabs.flatMap((one) => one.downloads).filter((held) => !held.told && held.state !== "downloading");
  for (const held of fresh) held.told = true;
  return fresh.map(downloadLine);
}

/** Every download this conversation's browser holds, or one of them in full. */
export function downloadsOf(at: Target, id = ""): { downloads: string } | { download: Download } {
  const browser = browsers.get(at.owner);
  const all = browser ? browser.tabs.flatMap((one) => one.downloads) : [];
  if (id) {
    const found = all.find((held) => held.id === id);
    if (!found) throw new Error(`${id} is not a download here — \`downloads\` lists them.`);
    return { download: found };
  }
  for (const held of all) held.told = true;
  return { downloads: all.length ? all.map(downloadLine).join("\n") : "nothing has been downloaded in this conversation's browser" };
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
    forgetKeys(one); // the page they were held on is gone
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
  /* "You have unsaved changes" — a page's beforeunload. Electron's default is to cancel the
   * navigation *silently*, and real input gives a page the user activation it needs to arm one, so
   * every `open` away from an editor Kith had typed in quietly went nowhere (reproduced in the
   * harness). When Kith is the one leaving, he leaves, and the answer says what the page asked;
   * when the person is, they get the question every browser asks. */
  contents.on("will-prevent-unload", (event) => {
    if (!cdpFor(contents).personsTurn) {
      event.preventDefault();
      recordProblem(one, "console", "the page warned about unsaved changes when it was left; it was left anyway");
      return;
    }
    const window = getMainWindow();
    const options = {
      type: "question" as const,
      buttons: ["Leave", "Stay"],
      defaultId: 1,
      cancelId: 1,
      message: "Leave this page?",
      detail: "Changes you made on it may not be saved.",
    };
    const choice = window && !window.isDestroyed() ? dialog.showMessageBoxSync(window, options) : dialog.showMessageBoxSync(options);
    if (choice === 0) event.preventDefault();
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
    popup.webContents.setAudioMuted(muted());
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
    muted: muted(),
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

/**
 * The Chrome DevTools Protocol session each browser tab is driven through.
 *
 * ## Why this exists
 *
 * Every agent browser in use drives its pages over CDP — Playwright, Chrome DevTools for agents,
 * Claude in Chrome (`chrome.debugger`), and Claude's own desktop browser, which is the same kind of
 * embedded `WebContentsView` this is (`webContents.debugger` and an allow-list of `Input.*`,
 * `Page.*`, `Network.*`, `Runtime.*` methods, read out of its app bundle on 2026-12-07). Kith drove
 * its tabs from inside the page instead: `executeJavaScript` and dispatched DOM events. Those
 * events are `isTrusted: false`, so the browser does nothing a real person's input would make it
 * do — no hover state, no native drag, no key's own default, no user activation for sound,
 * fullscreen, popups or file pickers — and there was no way to see a dialog, a request's body or
 * the console at all.
 *
 * The page-side scripts stay for what they are good at: finding things by what they say, the
 * element list with refs, sign-ins. What *happens* to the page — input, dialogs, evaluation,
 * emulation, uploads, captures — goes through here.
 *
 * ## Facts it rests on (probed, Electron 43, 2026-12-07)
 *
 * - `Input.dispatchMouseEvent` / `Input.dispatchKeyEvent` reach a view that is hidden, in a hidden
 *   window, and one that navigated while hidden, and arrive `isTrusted: true`. (The comment that
 *   said hidden widgets drop them predates this Electron.)
 * - A dialog opened by the page blocks the page's main thread: every `executeJavaScript` after it
 *   hangs until it is answered. With `Page.enable` on *before* it opens, `Page.javascriptDialogOpening`
 *   says so, `Page.handleJavaScriptDialog` answers it, and no window appears.
 * - `Page.captureScreenshot` hangs on a view with no surface (hidden and navigated, or in a hidden
 *   window). Captures go through the same stage the rest of `look` does.
 */

import type { WebContents } from "electron";

export interface DialogOpen {
  type: string;
  message: string;
  defaultPrompt: string;
  at: number;
}

export interface ConsoleEntry {
  level: string;
  text: string;
  where: string;
  at: number;
}

/** A made-up answer for requests whose address matches `pattern` — see `Cdp.mock`. */
export interface Mock {
  id: string;
  /** A Fetch URL pattern: `*` for any run of characters, `?` for one. */
  pattern: string;
  status: number;
  body: string;
  /** Hold the answer this long first: a slow server, to see a loading state. */
  delay: number;
  hits: number;
}

export interface RequestEntry {
  /** CDP's request id — what `requestDetail` is asked by. */
  id: string;
  /** A short number the model can name a request by: `r12`. */
  ref: string;
  method: string;
  url: string;
  type: string;
  status: number;
  mime: string;
  failed: string;
  bytes: number;
  started: number;
  ms: number;
  requestHeaders: Record<string, string>;
  responseHeaders: Record<string, string>;
  postData: string;
}

/**
 * How a page's `alert` / `confirm` / `prompt` are answered — in the page, without a box on screen,
 * whenever the dialog is Kith's to answer.
 *
 * **Why not `Page.handleJavaScriptDialog`.** Electron's own dialog handler shows a native box for
 * every page dialog — over Kith's window even for a tab nobody can see — and when the protocol
 * answers the dialog that box is left on screen, orphaned (probed 2026-12-07: a 410×248 window
 * stayed up after `handleJavaScriptDialog`). Claude's desktop browser sets `disableDialogs` and
 * reports what happened instead; that would also take dialogs away from the person, who uses this
 * browser too. So the three functions are wrapped before any page script runs:
 *
 * - a dialog is **Kith's** when he armed an answer (`dialog` act), when it opens during one of his
 *   acts, or when the tab is not on screen: answered here — his armed answer, else OK for an alert,
 *   Cancel for a confirm, nothing for a prompt — and reported through a binding;
 * - otherwise it is the **person's** — they are looking at the tab and did something — and the
 *   real dialog opens, as it always did.
 */
export const DIALOG_SHIM = `(() => {
  if (window.__kithDialogs) return;
  const state = { shown: false, driving: false, armed: null };
  Object.defineProperty(window, "__kithDialogs", { value: state });
  const real = { alert: window.alert, confirm: window.confirm, prompt: window.prompt };
  const report = (info) => { try { window.__kithDialog(JSON.stringify(info)); } catch (_) {} };
  const wrap = (type) => {
    const fn = function (message, fallback) {
      let s = state;
      try { if (window.top !== window && window.top.__kithDialogs) s = window.top.__kithDialogs; } catch (_) {}
      if (!s.armed && !s.driving && s.shown) return real[type].apply(this, arguments);
      const armed = s.armed;
      s.armed = null;
      const accept = armed ? !!armed.accept : type === "alert";
      const text = armed && typeof armed.text === "string" ? armed.text : String(fallback ?? "");
      report({ type, message: String(message ?? "").slice(0, 500), accept, text: type === "prompt" && accept ? text : "", armed: !!armed });
      return type === "alert" ? undefined : type === "confirm" ? accept : accept ? text : null;
    };
    Object.defineProperty(fn, "name", { value: type });
    return fn;
  };
  window.alert = wrap("alert");
  window.confirm = wrap("confirm");
  window.prompt = wrap("prompt");
})()`;

/**
 * What a page's load cost, gathered from its first moment: long tasks and layout shifts have no
 * buffer to read back later, so an observer has to be there before they happen. A few observers
 * and an array — nothing a page would notice — read by the `perf` act.
 */
export const PERF_COLLECTOR = `(() => {
  if (window.__kithPerf) return;
  const perf = { longTasks: [], cls: 0, lcp: 0, lcpWhat: "" };
  Object.defineProperty(window, "__kithPerf", { value: perf });
  const watch = (type, take) => { try { new PerformanceObserver((list) => list.getEntries().forEach(take)).observe({ type, buffered: true }); } catch (_) {} };
  watch("longtask", (e) => { if (perf.longTasks.length < 500) perf.longTasks.push([Math.round(e.startTime), Math.round(e.duration)]); });
  watch("layout-shift", (e) => { if (!e.hadRecentInput) perf.cls += e.value; });
  watch("largest-contentful-paint", (e) => {
    perf.lcp = Math.round(e.startTime);
    const el = e.element;
    perf.lcpWhat = el ? (el.tagName.toLowerCase() + (el.id ? "#" + el.id : "") + (el.currentSrc || el.src ? " " + String(el.currentSrc || el.src).split("/").pop().slice(0, 60) : el.innerText ? ' "' + el.innerText.trim().slice(0, 40) + '"' : "")) : "";
  });
})()`;

/**
 * WebMCP: tools a page offers agents (`document.modelContext.registerTool`, Chrome's origin trial
 * from M149; `navigator.modelContext` before it, deprecated in 150). Provided here from a page's
 * first moment — wrapping the browser's own when it has one — so that every tool a page registers
 * is known to Kith, listed by the `webmcp` act and callable by it. A page written for WebMCP works
 * in Kith's browser whether or not this Chromium ships it.
 */
export const WEBMCP_SHIM = `(() => {
  if (window.__kithTools) return;
  const tools = new Map();
  Object.defineProperty(window, "__kithTools", { value: tools });
  const keep = (tool, options) => {
    if (!tool || typeof tool.name !== "string" || typeof tool.execute !== "function") throw new TypeError("registerTool needs a name and an execute function");
    tools.set(tool.name, tool);
    const signal = options && options.signal;
    if (signal) signal.addEventListener("abort", () => { if (tools.get(tool.name) === tool) tools.delete(tool.name); });
  };
  const wrap = (native) => {
    const context = {
      registerTool(tool, options) { keep(tool, options); try { return native && native.registerTool ? native.registerTool(tool, options) : undefined; } catch (_) { return undefined; } },
      unregisterTool(name) { tools.delete(typeof name === "string" ? name : name && name.name); try { native && native.unregisterTool && native.unregisterTool(name); } catch (_) {} },
      provideContext(ctx) { tools.clear(); for (const tool of (ctx && ctx.tools) || []) keep(tool); },
      clearContext() { tools.clear(); },
    };
    return context;
  };
  try {
    const nativeDoc = Object.getOwnPropertyDescriptor(Document.prototype, "modelContext");
    Object.defineProperty(Document.prototype, "modelContext", {
      configurable: true,
      get() {
        if (!this.__kithModelContext) this.__kithModelContext = wrap(nativeDoc && nativeDoc.get ? nativeDoc.get.call(this) : null);
        return this.__kithModelContext;
      },
    });
  } catch (_) {}
  try {
    const nativeNav = navigator.modelContext;
    const context = wrap(nativeNav);
    Object.defineProperty(navigator, "modelContext", { configurable: true, get: () => context });
  } catch (_) {}
})()`;

export interface DialogAnswered {
  type: string;
  message: string;
  accept: boolean;
  text: string;
  armed: boolean;
}

const MAX_CONSOLE = 200;
const MAX_REQUESTS = 300;
const SEND_MS = 8_000;

/** One tab's protocol session, attached for as long as the tab lives. */
export class Cdp {
  dialog: DialogOpen | null = null;
  /** Answers made up for requests, newest first wins. */
  readonly mocks: Mock[] = [];
  private mockSeq = 0;
  /** Dialogs answered in the page since the last act's answer said so. */
  answered: DialogAnswered[] = [];
  /** What the page's dialog wrapper is told, kept to tell each new document. */
  private flags = { shown: false, driving: false, armed: null as { accept: boolean; text?: string } | null };
  readonly consoleLog: ConsoleEntry[] = [];
  readonly requests = new Map<string, RequestEntry>();
  private requestSeq = 0;
  private dialogWaiters = new Set<(dialog: DialogOpen) => void>();
  private eventWaiters = new Set<{ method: string; resolve: (params: Record<string, unknown>) => void }>();
  attached = false;

  constructor(private readonly contents: WebContents) {}

  /** Resolves once the domains are on; what `send` waits on (briefly) before driving the page. */
  private ready: Promise<boolean> | null = null;
  private listening = false;

  /** Attach and turn on what is watched from the first moment: dialogs, console, network. */
  async start(): Promise<boolean> {
    if (this.attached && this.ready) return this.ready;
    const debug = this.contents.debugger;
    try {
      if (!debug.isAttached()) debug.attach("1.3");
    } catch {
      return false;
    }
    this.attached = true;
    if (!this.listening) {
      this.listening = true;
      debug.on("detach", () => {
        this.attached = false;
        this.ready = null;
      });
      debug.on("message", (_event, method: string, params: Record<string, unknown>) => this.onEvent(method, params));
    }
    this.ready = this.enable();
    return this.ready;
  }

  /**
   * Turn the domains on — once there is a page to turn them on in.
   *
   * **A tab attached before its first load has no target yet**, and every command then fails with
   * "No target available" (probed 2026-12-07: a fresh `WebContentsView`, attached, `Page.enable`
   * → "target closed while handling command"). `makeTab` attaches before the first navigation on
   * purpose — the dialog wrapper must be registered before the first document exists — so this
   * waits for that navigation to start and tries again, which is still before the document.
   */
  private async enable(): Promise<boolean> {
    for (let attempt = 0; attempt < 4; attempt += 1) {
      try {
        await Promise.all([
          this.sendNow("Page.enable"),
          this.sendNow("Runtime.enable"),
          this.sendNow("Network.enable", { maxTotalBufferSize: 20_000_000, maxResourceBufferSize: 5_000_000 }),
          // A tab nobody is looking at is still the page being used: without this
          // `document.hasFocus()` is false and pages that only listen for keys while focused —
          // games, editors — ignore them.
          this.sendNow("Emulation.setFocusEmulationEnabled", { enabled: true }),
          this.sendNow("Runtime.addBinding", { name: "__kithDialog" }),
          this.sendNow("Page.addScriptToEvaluateOnNewDocument", { source: DIALOG_SHIM }),
          this.sendNow("Page.addScriptToEvaluateOnNewDocument", { source: PERF_COLLECTOR }),
          this.sendNow("Page.addScriptToEvaluateOnNewDocument", { source: WEBMCP_SHIM }),
          this.sendNow("Performance.enable"),
        ]);
        // And the document already there, if there is one.
        for (const expression of [DIALOG_SHIM, PERF_COLLECTOR, WEBMCP_SHIM]) {
          await this.sendNow("Runtime.evaluate", { expression }).catch(() => undefined);
        }
        await this.pushFlags();
        return true;
      } catch {
        if (this.contents.isDestroyed()) return false;
        await this.navigationStarts(10_000);
      }
    }
    return false;
  }

  /** Until the domains are on — the page-start scripts registered — or `ms` pass. What a first
   *  load waits on, so the page it loads is one the wrappers were there before. */
  whenReady(ms: number): Promise<unknown> {
    return Promise.race([this.ready ?? Promise.resolve(false), new Promise((resolve) => setTimeout(resolve, ms))]);
  }

  /** Until the tab starts loading something, or `ms` pass. */
  private navigationStarts(ms: number): Promise<void> {
    return new Promise((resolve) => {
      const done = () => {
        clearTimeout(timer);
        this.contents.removeListener("did-start-navigation", done);
        resolve();
      };
      const timer = setTimeout(done, ms);
      this.contents.once("did-start-navigation", done);
    });
  }

  /** A command, without first waiting for the domains — what `enable` itself sends. */
  private async sendNow<T = Record<string, unknown>>(method: string, params: Record<string, unknown> = {}, ms = SEND_MS): Promise<T> {
    let timer: NodeJS.Timeout | undefined;
    try {
      return (await Promise.race([
        this.contents.debugger.sendCommand(method, params) as Promise<T>,
        new Promise<never>((_, reject) => {
          timer = setTimeout(() => reject(new Error(`${method} took more than ${ms / 1000}s`)), ms);
        }),
      ])) as T;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async send<T = Record<string, unknown>>(method: string, params: Record<string, unknown> = {}, ms = SEND_MS): Promise<T> {
    if (!this.attached && !(await this.start())) throw new Error("the page's DevTools session could not be opened");
    // The domains are normally long on by now; this only waits on a tab used the moment it opened.
    if (this.ready) await Promise.race([this.ready, new Promise((resolve) => setTimeout(resolve, 3_000))]);
    return this.sendNow<T>(method, params, ms);
  }

  /**
   * Send input, and come back early if it opened a dialog.
   *
   * The mouse-up that runs a `confirm()` handler is answered only once the dialog is — so an
   * awaited click on "Delete" would sit until the 40-second limit, which is what two of the
   * recorded browser failures were. Racing the dialog lets the act answer "it opened a confirm".
   */
  async input(method: string, params: Record<string, unknown>): Promise<"done" | "dialog"> {
    if (this.dialog) return "dialog";
    const sent = await this.orDialog(this.send(method, params));
    return sent === "dialog" ? "dialog" : "done";
  }

  /** Whatever `work` resolves to — or "dialog", as soon as the page opens one while it runs. */
  orDialog<T>(work: Promise<T>): Promise<T | "dialog"> {
    if (this.dialog) {
      work.catch(() => undefined);
      return Promise.resolve("dialog");
    }
    let waiter: ((dialog: DialogOpen) => void) | undefined;
    const opened = new Promise<"dialog">((resolve) => {
      waiter = () => resolve("dialog");
      this.dialogWaiters.add(waiter);
    });
    // Answered once the dialog is, which may be never from here: nothing must wait on it.
    work.catch(() => undefined);
    return Promise.race([work, opened]).finally(() => {
      if (waiter) this.dialogWaiters.delete(waiter);
    });
  }

  /** Whether what happens on the page now is the person's doing — a pane shows the tab and Kith
   *  is not acting on it. Read by downloads, which go to the person's save dialog only then. */
  get personsTurn(): boolean {
    return this.flags.shown && !this.flags.driving;
  }

  /** Whether a pane shows this tab. A dialog on a tab nobody can see is never the person's. */
  setShown(shown: boolean): void {
    if (this.flags.shown === shown) return;
    this.flags.shown = shown;
    void this.pushFlags();
  }

  /** Kith is acting on the tab: a dialog that opens now is his to answer. */
  async setDriving(driving: boolean): Promise<void> {
    this.flags.driving = driving;
    await this.pushFlags();
  }

  /** How the next dialog is answered, until one is. */
  async arm(accept: boolean, text?: string): Promise<void> {
    this.flags.armed = { accept, ...(typeof text === "string" ? { text } : {}) };
    await this.pushFlags();
  }

  /** The dialogs answered in the page since this was last asked. */
  takeAnswered(): DialogAnswered[] {
    const out = this.answered;
    this.answered = [];
    return out;
  }

  private async pushFlags(): Promise<void> {
    if (!this.attached) return;
    const { shown, driving, armed } = this.flags;
    const expression = `(() => { const s = window.__kithDialogs; if (s) { s.shown = ${shown}; s.driving = ${driving}; s.armed = ${JSON.stringify(armed)}; } })()`;
    await this.sendNow("Runtime.evaluate", { expression }, 3_000).catch(() => undefined);
  }

  /**
   * Answer requests matching `pattern` with a made-up response — or, with `status` 0, fail them.
   *
   * Through the Fetch domain, so the page cannot tell: an error state, an empty list, a slow API,
   * a 500 from a server that is working fine. Only the patterns mocked are paused; everything else
   * goes through untouched.
   */
  async mock(pattern: string, status: number, body: string, delay: number): Promise<Mock> {
    const glob = /[*?]/.test(pattern) ? pattern : `*${pattern}*`;
    this.mockSeq += 1;
    const made: Mock = { id: `m${this.mockSeq}`, pattern: glob, status, body, delay: Math.max(0, Math.min(30_000, delay)), hits: 0 };
    this.mocks.unshift(made);
    await this.syncMocks();
    return made;
  }

  async unmock(id = ""): Promise<number> {
    const before = this.mocks.length;
    if (id) this.mocks.splice(0, this.mocks.length, ...this.mocks.filter((one) => one.id !== id));
    else this.mocks.splice(0, this.mocks.length);
    await this.syncMocks();
    return before - this.mocks.length;
  }

  private async syncMocks(): Promise<void> {
    if (!this.mocks.length) {
      await this.send("Fetch.disable").catch(() => undefined);
      return;
    }
    await this.send("Fetch.enable", { patterns: this.mocks.map((one) => ({ urlPattern: one.pattern, requestStage: "Request" })) });
  }

  private async answerPaused(params: Record<string, unknown>): Promise<void> {
    const requestId = String(params.requestId ?? "");
    const url = String((params.request as { url?: string } | undefined)?.url ?? "");
    const match = this.mocks.find((one) => globMatches(one.pattern, url));
    try {
      if (!match) {
        await this.sendNow("Fetch.continueRequest", { requestId });
        return;
      }
      match.hits += 1;
      if (match.delay) await new Promise((resolve) => setTimeout(resolve, match.delay));
      if (match.status === 0) {
        await this.sendNow("Fetch.failRequest", { requestId, errorReason: "Failed" });
        return;
      }
      const json = (() => {
        try {
          JSON.parse(match.body);
          return true;
        } catch {
          return false;
        }
      })();
      await this.sendNow("Fetch.fulfillRequest", {
        requestId,
        responseCode: match.status,
        responseHeaders: [
          { name: "Content-Type", value: json ? "application/json" : "text/plain; charset=utf-8" },
          { name: "Access-Control-Allow-Origin", value: "*" },
          { name: "X-Mocked-By", value: "Kith" },
        ],
        body: Buffer.from(match.body, "utf8").toString("base64"),
      });
    } catch {
      /* the page went away with the request paused; nothing is waiting on it */
    }
  }

  /** Wait for one protocol event, or give up after `ms`. */
  next(method: string, ms: number): Promise<Record<string, unknown> | null> {
    return new Promise((resolve) => {
      const waiter = { method, resolve: (params: Record<string, unknown>) => resolve(params) };
      this.eventWaiters.add(waiter);
      setTimeout(() => {
        if (this.eventWaiters.delete(waiter)) resolve(null);
      }, ms);
    });
  }

  private onEvent(method: string, params: Record<string, unknown>): void {
    for (const waiter of [...this.eventWaiters]) {
      if (waiter.method === method) {
        this.eventWaiters.delete(waiter);
        waiter.resolve(params);
      }
    }
    switch (method) {
      case "Page.javascriptDialogOpening": {
        this.dialog = {
          type: String(params.type ?? "alert"),
          message: String(params.message ?? "").slice(0, 500),
          defaultPrompt: String(params.defaultPrompt ?? ""),
          at: Date.now(),
        };
        for (const waiter of this.dialogWaiters) waiter(this.dialog);
        this.dialogWaiters.clear();
        return;
      }
      case "Page.javascriptDialogClosed":
        this.dialog = null;
        return;
      case "Page.frameNavigated": {
        const frame = params.frame as { parentId?: string } | undefined;
        if (frame && !frame.parentId) {
          this.dialog = null;
          // A new document starts with the wrapper's defaults; tell it where things stand.
          void this.pushFlags();
        }
        return;
      }
      case "Fetch.requestPaused":
        void this.answerPaused(params);
        return;
      case "Runtime.bindingCalled": {
        if (params.name !== "__kithDialog") return;
        try {
          const said = JSON.parse(String(params.payload ?? "{}")) as DialogAnswered;
          if (said.armed) this.flags.armed = null;
          this.answered.push(said);
          if (this.answered.length > 20) this.answered.shift();
        } catch {
          /* a page calling the binding itself is not a dialog */
        }
        return;
      }
      case "Runtime.consoleAPICalled": {
        const args = (params.args as { value?: unknown; description?: string; type?: string }[] | undefined) ?? [];
        const text = args
          .map((one) => (one.value !== undefined ? (typeof one.value === "string" ? one.value : JSON.stringify(one.value)) : (one.description ?? one.type ?? "")))
          .join(" ");
        const frame = ((params.stackTrace as { callFrames?: { url?: string; lineNumber?: number }[] } | undefined)?.callFrames ?? [])[0];
        this.log(String(params.type ?? "log"), text, frame ? `${shortUrl(frame.url ?? "")}:${(frame.lineNumber ?? 0) + 1}` : "");
        return;
      }
      case "Runtime.exceptionThrown": {
        const details = params.exceptionDetails as { text?: string; exception?: { description?: string }; url?: string; lineNumber?: number } | undefined;
        const text = details?.exception?.description?.split("\n")[0] ?? details?.text ?? "uncaught exception";
        this.log("exception", text, details?.url ? `${shortUrl(details.url)}:${(details.lineNumber ?? 0) + 1}` : "");
        return;
      }
      case "Network.requestWillBeSent": {
        const request = params.request as { method?: string; url?: string; headers?: Record<string, string>; postData?: string } | undefined;
        const id = String(params.requestId ?? "");
        if (!id || !request?.url || request.url.startsWith("data:")) return;
        this.requestSeq += 1;
        this.requests.set(id, {
          id,
          ref: `r${this.requestSeq}`,
          method: request.method ?? "GET",
          url: request.url,
          type: String(params.type ?? ""),
          status: 0,
          mime: "",
          failed: "",
          bytes: 0,
          started: Date.now(),
          ms: 0,
          requestHeaders: redacted(request.headers ?? {}),
          responseHeaders: {},
          postData: maskSecrets(request.postData ?? "").slice(0, 4_000),
        });
        if (this.requests.size > MAX_REQUESTS) {
          const oldest = this.requests.keys().next().value;
          if (oldest !== undefined) this.requests.delete(oldest);
        }
        return;
      }
      case "Network.responseReceived": {
        const known = this.requests.get(String(params.requestId ?? ""));
        const response = params.response as { status?: number; mimeType?: string; headers?: Record<string, string> } | undefined;
        if (!known || !response) return;
        known.status = response.status ?? 0;
        known.mime = response.mimeType ?? "";
        known.responseHeaders = redacted(response.headers ?? {});
        return;
      }
      case "Network.loadingFinished": {
        const known = this.requests.get(String(params.requestId ?? ""));
        if (!known) return;
        known.bytes = Number(params.encodedDataLength ?? 0);
        known.ms = Date.now() - known.started;
        return;
      }
      case "Network.loadingFailed": {
        const known = this.requests.get(String(params.requestId ?? ""));
        if (!known) return;
        known.failed = String(params.errorText ?? "failed");
        known.ms = Date.now() - known.started;
        return;
      }
    }
  }

  private log(level: string, text: string, where: string): void {
    // Electron's own development warning about the page's CSP: about Kith's dev build, not the page.
    if (text.includes("Electron Security Warning")) return;
    this.consoleLog.push({ level, text: text.slice(0, 1_000), where, at: Date.now() });
    if (this.consoleLog.length > MAX_CONSOLE) this.consoleLog.splice(0, this.consoleLog.length - MAX_CONSOLE);
  }
}

/** Does a Fetch-style pattern (`*` any run, `?` one character) match the whole address? */
export function globMatches(pattern: string, url: string): boolean {
  const source = pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp(`^${source}$`).test(url);
}

const sessions = new WeakMap<WebContents, Cdp>();

/** The tab's session, started on first use. */
export function cdpFor(contents: WebContents): Cdp {
  let held = sessions.get(contents);
  if (!held) {
    held = new Cdp(contents);
    sessions.set(contents, held);
  }
  return held;
}

/** Field names whose values are somebody's secret: a sign-in form's password, a card, a code. */
const SECRET_FIELD = /pass|pwd|secret|token|otp|mfa|2fa|pin\b|cvc|cvv|card|ssn|api[-_]?key|auth|credential/i;

/**
 * A request body with its secrets hidden. A sign-in POST carries the password — including the one
 * a named login replays from its sealed store, which the model is never given — and `network` would
 * otherwise print it. Form-encoded and JSON bodies have the values of secret-named fields replaced;
 * a body that cannot be read as either but names one is withheld whole.
 */
export function maskSecrets(body: string): string {
  if (!body) return body;
  const trimmed = body.trim();
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      const hide = (value: unknown): unknown => {
        if (Array.isArray(value)) return value.map(hide);
        if (value && typeof value === "object") {
          return Object.fromEntries(Object.entries(value as Record<string, unknown>).map(([key, inner]) => [key, SECRET_FIELD.test(key) ? "[hidden]" : hide(inner)]));
        }
        return value;
      };
      return JSON.stringify(hide(JSON.parse(trimmed)));
    } catch {
      /* not JSON after all */
    }
  }
  if (/^[^=&\s]+=[^&]*(&[^=&\s]+=[^&]*)*$/.test(trimmed)) {
    return trimmed
      .split("&")
      .map((pair) => {
        const [key, ...rest] = pair.split("=");
        let name = key ?? "";
        try {
          name = decodeURIComponent(name.replace(/\+/g, " "));
        } catch {
          /* keep it as written */
        }
        return SECRET_FIELD.test(name) ? `${key}=[hidden]` : [key, ...rest].join("=");
      })
      .join("&");
  }
  return SECRET_FIELD.test(body) ? "(withheld — it may carry a password or another secret)" : body;
}

/** Header values that are somebody's login, never handed to the model. */
const SECRET_HEADERS = /^(cookie|set-cookie|authorization|proxy-authorization|x-api-key|x-auth-token|x-csrf-token|x-xsrf-token)$/i;

function redacted(headers: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [name, value] of Object.entries(headers)) out[name] = SECRET_HEADERS.test(name) ? "[hidden]" : String(value).slice(0, 300);
  return out;
}

function shortUrl(raw: string): string {
  try {
    const url = new URL(raw);
    return `${url.host}${url.pathname}`.slice(0, 80);
  } catch {
    return raw.slice(0, 80);
  }
}

// ---------------------------------------------------------------------------------------------
// Keys

export interface KeyDef {
  key: string;
  code: string;
  keyCode: number;
  text?: string;
}

const NAMED: Record<string, KeyDef> = {
  enter: { key: "Enter", code: "Enter", keyCode: 13, text: "\r" },
  tab: { key: "Tab", code: "Tab", keyCode: 9 },
  escape: { key: "Escape", code: "Escape", keyCode: 27 },
  esc: { key: "Escape", code: "Escape", keyCode: 27 },
  backspace: { key: "Backspace", code: "Backspace", keyCode: 8 },
  delete: { key: "Delete", code: "Delete", keyCode: 46 },
  space: { key: " ", code: "Space", keyCode: 32, text: " " },
  arrowup: { key: "ArrowUp", code: "ArrowUp", keyCode: 38 },
  arrowdown: { key: "ArrowDown", code: "ArrowDown", keyCode: 40 },
  arrowleft: { key: "ArrowLeft", code: "ArrowLeft", keyCode: 37 },
  arrowright: { key: "ArrowRight", code: "ArrowRight", keyCode: 39 },
  up: { key: "ArrowUp", code: "ArrowUp", keyCode: 38 },
  down: { key: "ArrowDown", code: "ArrowDown", keyCode: 40 },
  left: { key: "ArrowLeft", code: "ArrowLeft", keyCode: 37 },
  right: { key: "ArrowRight", code: "ArrowRight", keyCode: 39 },
  home: { key: "Home", code: "Home", keyCode: 36 },
  end: { key: "End", code: "End", keyCode: 35 },
  pageup: { key: "PageUp", code: "PageUp", keyCode: 33 },
  pagedown: { key: "PageDown", code: "PageDown", keyCode: 34 },
  insert: { key: "Insert", code: "Insert", keyCode: 45 },
  // On their own, for a game's boost or a page that watches a modifier being held.
  shift: { key: "Shift", code: "ShiftLeft", keyCode: 16 },
  control: { key: "Control", code: "ControlLeft", keyCode: 17 },
  ctrl: { key: "Control", code: "ControlLeft", keyCode: 17 },
  alt: { key: "Alt", code: "AltLeft", keyCode: 18 },
  option: { key: "Alt", code: "AltLeft", keyCode: 18 },
  meta: { key: "Meta", code: "MetaLeft", keyCode: 91 },
  cmd: { key: "Meta", code: "MetaLeft", keyCode: 91 },
};
for (let n = 1; n <= 12; n += 1) NAMED[`f${n}`] = { key: `F${n}`, code: `F${n}`, keyCode: 111 + n };

const PUNCTUATION: Record<string, [string, number]> = {
  "-": ["Minus", 189], "=": ["Equal", 187], "[": ["BracketLeft", 219], "]": ["BracketRight", 221],
  "\\": ["Backslash", 220], ";": ["Semicolon", 186], "'": ["Quote", 222], ",": ["Comma", 188],
  ".": ["Period", 190], "/": ["Slash", 191], "`": ["Backquote", 192],
};

/** Modifier bits, as `Input.dispatchKeyEvent` wants them. */
export const MODIFIERS: Record<string, number> = {
  alt: 1, option: 1, control: 2, ctrl: 2, meta: 4, cmd: 4, command: 4, shift: 8,
};

/**
 * "Control+Shift+K" → the key and the modifier bits, or why it is not one.
 *
 * "w+Space" → the space bar with `w` held under it (`others`): running and jumping at once is how a
 * game is played, and two presses one after the other are not that.
 */
export function parseKey(raw: string): { def: KeyDef; others: KeyDef[]; modifiers: number; label: string } | { problem: string } {
  const parts = raw === " " ? ["Space"] : raw === "+" ? ["+"] : raw.split("+").map((one) => one.trim()).filter(Boolean);
  if (!parts.length) return { problem: "press needs a key" };
  // "+" itself, as the last part of "Shift++".
  if (raw.endsWith("++")) parts.push("+");
  let modifiers = 0;
  const last = parts.pop() as string;
  const held: string[] = [];
  for (const part of parts) {
    const bit = MODIFIERS[part.toLowerCase()];
    if (bit) modifiers |= bit;
    else if (keyDef(part)) held.push(part);
    else return { problem: `${part} is not a modifier — use Control, Alt, Shift or Meta` };
  }
  const shift = (modifiers & 8) !== 0;
  const def = keyDef(last, shift);
  if (!def) return { problem: `${last} is not a key this can press` };
  return { def, others: held.map((one) => keyDef(one, shift) as KeyDef), modifiers, label: raw };
}

export function keyDef(name: string, shift = false): KeyDef | null {
  const named = NAMED[name.toLowerCase()];
  if (named) return named;
  if (name.length !== 1) return null;
  const lower = name.toLowerCase();
  if (lower >= "a" && lower <= "z") {
    const text = shift ? lower.toUpperCase() : name;
    return { key: text, code: `Key${lower.toUpperCase()}`, keyCode: lower.toUpperCase().charCodeAt(0), text };
  }
  if (name >= "0" && name <= "9") return { key: name, code: `Digit${name}`, keyCode: name.charCodeAt(0), text: name };
  const punct = PUNCTUATION[name];
  if (punct) return { key: name, code: punct[0], keyCode: punct[1], text: name };
  // Anything else printable goes in as text, the way an IME would.
  return { key: name, code: "", keyCode: 0, text: name };
}

/** The editing command macOS Chromium wants alongside Meta+letter, which it will not infer. */
export function macCommand(def: KeyDef, modifiers: number): string[] {
  if (process.platform !== "darwin" || (modifiers & 4) === 0) return [];
  const shift = (modifiers & 8) !== 0;
  switch (def.code) {
    case "KeyA": return ["selectAll"];
    case "KeyC": return ["copy"];
    case "KeyX": return ["cut"];
    case "KeyV": return ["paste"];
    case "KeyZ": return [shift ? "redo" : "undo"];
    default: return [];
  }
}

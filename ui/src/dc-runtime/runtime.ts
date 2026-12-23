/**
 * The runtime of one frame: `window.__dc`, and drawing the document's `<x-dc>` component.
 *
 * `install(win)` creates `window.__dc` (once); `start(win)` draws (once). `support.ts` calls both
 * when the document is ready. Nothing here runs on import: every function takes the frame's
 * window, because the window a component's compiled logic runs in is the one whose `__dc` it
 * calls (and in tests that is jsdom's, not the test's global).
 *
 * `window.__dc`:
 * - `setProps(props)` merges into the root component's `this.props` and redraws. Calls that come
 *   before the first draw are kept for it.
 * - `ready` resolves once the first draw is done and every `<dc-import>` it started has arrived
 *   or failed. It always resolves: an import that takes longer than `IMPORT_TIMEOUT_MS` fails.
 * - `errors`: `{kind: "hole"|"props"|"import"|"script", message}`, each distinct one once, at most
 *   `MAX_ERRORS`. Each is also announced as a `dc:error` event on the window, for the bridge.
 * - `define(name, factory)`: what the compiled logic calls (see `component.ts`).
 */
import { h, render } from "preact";
import { DCLogic, Registry, ScriptError, describe, type Factory, type LogicClass, type Props } from "./component";
import { PropsError, parseDataProps, propsFromAddress, type PropSpec } from "./props";
import { DCHost, identity, type Ctx, type Def, type ErrorKind, type Runtime } from "./render";
import { dataPropsOf, findComponent, hoistHelmets, parseTemplate, type ComponentParts } from "./template";

export interface DCError {
  kind: ErrorKind;
  message: string;
}

export interface DCApi {
  setProps(props: Record<string, unknown>): void;
  ready: Promise<void>;
  errors: DCError[];
  define(name: string, factory: Factory): void;
}

export const MAX_ERRORS = 50;

/** How long a `<dc-import>` may take to arrive before it is given up as an `import` error. */
export const IMPORT_TIMEOUT_MS = 8000;

type Win = Window & typeof globalThis & { __dc?: DCApi };

interface Frame {
  win: Win;
  api: DCApi;
  registry: Registry;
  started: boolean;
  rootProps: Props;
  redraw?: () => void;
  seen: Set<string>;
  cache: Map<string, Promise<Def>>;
  done: Map<string, Def>;
  pending: Set<Promise<unknown>>;
  resolveReady: () => void;
}

const frames = new WeakMap<DCApi, Frame>();

/** `window.__dc`, created the first time. */
export function install(window: Window): DCApi {
  const win = window as Win;
  if (win.__dc) return win.__dc;
  const registry = new Registry(win);
  let resolveReady!: () => void;
  const ready = new Promise<void>((resolve) => (resolveReady = resolve));
  const frame = {} as Frame;
  const api: DCApi = {
    errors: [],
    ready,
    define: registry.define,
    setProps(props) {
      if (!props || typeof props !== "object") return;
      frame.rootProps = { ...frame.rootProps, ...props };
      frame.redraw?.();
    },
  };
  Object.assign(frame, {
    win,
    api,
    registry,
    started: false,
    rootProps: {},
    seen: new Set(),
    cache: new Map(),
    done: new Map(),
    pending: new Set(),
    resolveReady,
  } satisfies Frame);
  frames.set(api, frame);
  win.__dc = api;
  return api;
}

function report(frame: Frame, kind: ErrorKind, message: string) {
  const key = `${kind}\n${message}`;
  if (frame.seen.has(key) || frame.api.errors.length >= MAX_ERRORS) return;
  frame.seen.add(key);
  const error = { kind, message: message.slice(0, 500) };
  frame.api.errors.push(error);
  try {
    frame.win.dispatchEvent(new frame.win.CustomEvent("dc:error", { detail: error }));
  } catch {
    // An event nobody can construct is not worth losing the record over.
  }
}

/** The file's name without `.dc.html`, for messages and the compiled script's name. */
function stem(url: string): string {
  const file = decodeURIComponent(new URL(url).pathname.split("/").pop() ?? "");
  return file.replace(/\.dc\.html$/i, "").replace(/\.html?$/i, "") || "Component";
}

/** The logic class a component document carries, or `DCLogic` itself (reported) when it has none that works. */
function logicOf(frame: Frame, name: string, parts: ComponentParts): LogicClass {
  const code = parts.script?.text ?? "";
  if (!code.trim()) return DCLogic;
  try {
    return frame.registry.compile(name, code);
  } catch (error) {
    report(frame, "script", error instanceof ScriptError ? error.message : `${name}: ${describe(error)}`);
    return DCLogic;
  }
}

/** The props a component declares, reporting `data-props` that don't parse. */
function declaredProps(frame: Frame, name: string, parts: ComponentParts, root: boolean): Record<string, PropSpec> {
  try {
    return parseDataProps(dataPropsOf(parts)).props;
  } catch (error) {
    const message = error instanceof PropsError ? error.message : describe(error);
    report(frame, "props", root ? message : `${name}.dc.html: ${message}`);
    return {};
  }
}

async function fetchDef(frame: Frame, url: string, name: string): Promise<Def> {
  const { win } = frame;
  const file = `${name}.dc.html`;
  const shown = `<dc-import name="${name}">`;
  if (typeof win.fetch !== "function") throw new Error(`${shown}: this frame can't fetch ${file}`);
  const controller = typeof win.AbortController === "function" ? new win.AbortController() : undefined;

  const arrive = async () => {
    let response: Response;
    try {
      // `no-cache` revalidates, so an edited sibling shows when the frame reloads.
      response = await win.fetch(url, { cache: "no-cache", signal: controller?.signal });
    } catch (error) {
      throw new Error(`${shown}: ${file} couldn't be fetched (${describe(error)})`);
    }
    if (!response.ok) throw new Error(`${shown}: ${file} answered ${response.status}`);
    return response.text();
  };
  // A fetch (or its body) that never ends would hold `ready` forever. The timer is the frame's,
  // and it rejects on its own, since a fetch may not heed the abort.
  let timer: number | undefined;
  const late = new Promise<never>((_, reject) => {
    timer = win.setTimeout(() => {
      controller?.abort();
      reject(new Error(`${shown}: ${file} didn't arrive within ${IMPORT_TIMEOUT_MS / 1000}s`));
    }, IMPORT_TIMEOUT_MS);
  });
  const arriving = arrive();
  arriving.catch(() => {}); // Lost the race to the timer: its rejection is already reported.
  let text: string;
  try {
    text = await Promise.race([arriving, late]);
  } finally {
    win.clearTimeout(timer);
  }
  const doc = new win.DOMParser().parseFromString(text, "text/html");
  const parts = findComponent(doc);
  if (!parts) throw new Error(`${shown}: ${file} has no <x-dc> template`);
  hoistHelmets(parts.root, win.document.head);
  const declared = Object.keys(declaredProps(frame, name, parts, false));
  return { name, url, nodes: parseTemplate(parts.root), Logic: logicOf(frame, name, parts), declared };
}

function runtimeOf(frame: Frame): Runtime {
  return {
    loaded: (url) => frame.done.get(url),
    load(url, name) {
      let loading = frame.cache.get(url);
      if (!loading) {
        loading = fetchDef(frame, url, name).then(
          (def) => {
            frame.done.set(url, def);
            return def;
          },
          (error: unknown) => {
            report(frame, "import", describe(error));
            throw error;
          },
        );
        frame.cache.set(url, loading);
        const settled = loading.catch(() => {});
        frame.pending.add(settled);
        void settled.then(() => frame.pending.delete(settled));
      }
      return loading;
    },
  };
}

/** Waits for the draw to finish: Preact's batched renders, and every import they start. */
async function settle(frame: Frame) {
  const tick = () => new Promise<void>((resolve) => frame.win.setTimeout(resolve, 0));
  for (let round = 0; round < 64; round++) {
    await tick();
    if (!frame.pending.size) return;
    await Promise.allSettled([...frame.pending]);
  }
}

/** Draws the document's `<x-dc>` component in place of it. A page with none is left alone. */
export function start(window: Window): DCApi {
  const api = install(window);
  const frame = frames.get(api);
  if (!frame || frame.started) return api;
  frame.started = true;
  const { win } = frame;
  const doc = win.document;

  try {
    const parts = findComponent(doc);
    if (!parts) return api;
    const url = identity(doc.baseURI || win.location.href);
    const name = stem(url);

    hoistHelmets(parts.root, doc.head);
    const specs = declaredProps(frame, name, parts, true);
    const declared = Object.keys(specs);
    const def: Def = { name, url, nodes: parseTemplate(parts.root), Logic: logicOf(frame, name, parts), declared };
    // Over anything the canvas saved for it: the link that opened this page asked for this state.
    const asked = propsFromAddress(win.location.search, specs);

    const mount = doc.createElement("div");
    mount.setAttribute("data-dc-root", "");
    parts.root.replaceWith(mount);

    const ctx: Ctx = {
      rt: runtimeOf(frame),
      chain: [url],
      base: url,
      report: (kind, message) => report(frame, kind, message),
    };
    frame.redraw = () => {
      try {
        render(h(DCHost, { def, props: { ...frame.rootProps, ...asked }, ctx }), mount);
      } catch (error) {
        report(frame, "script", `${name}: ${describe(error)}`);
      }
    };
    frame.redraw();
  } catch (error) {
    report(frame, "script", describe(error));
  } finally {
    void settle(frame).finally(frame.resolveReady);
  }
  return api;
}

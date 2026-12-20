/**
 * A component's logic: `class Component extends DCLogic`, classic JS, and how it is compiled.
 *
 * **Compiling without eval.** A frame's content policy has `'unsafe-inline'` but no
 * `'unsafe-eval'`, so `eval` and `new Function` are refused. The code is wrapped as
 *
 *     window.__dc.define("<name>", function (DCLogic) {
 *     <code>
 *     ;return Component; });
 *
 * and appended as an inline `<script>`, which the policy allows and which runs synchronously on
 * insertion. `define` keeps the factory; `compile` calls it with `DCLogic` and gets the class.
 * A script that does not parse never calls `define`, and its error event says why.
 */

export type Props = Record<string, unknown>;
export type State = Record<string, unknown>;

/** What the renderer gives a logic instance so `setState` and `forceUpdate` redraw it. */
export interface Host {
  refresh(callback?: () => void): void;
}

/** Each live logic instance's host. Not a field on the instance, so the component can't trip on it. */
export const hostOf = new WeakMap<object, Host>();

type Update = State | ((state: State, props: Props) => State | null | undefined) | null | undefined;

export class DCLogic {
  props: Props;
  state: State;

  constructor(props?: Props) {
    this.props = props ?? {};
    this.state = {};
  }

  /** Merges into `this.state` now (classic JS reads it straight back) and redraws, batched. */
  setState(update: Update, callback?: () => void): void {
    const next = typeof update === "function" ? update(this.state, this.props) : update;
    if (next && typeof next === "object") this.state = { ...this.state, ...next };
    const host = hostOf.get(this);
    if (host) host.refresh(callback);
    else callback?.();
  }

  forceUpdate(callback?: () => void): void {
    const host = hostOf.get(this);
    if (host) host.refresh(callback);
    else callback?.();
  }

  /** The values the template's holes read, over `this.props` and `this.state`. */
  renderVals(): Record<string, unknown> {
    return {};
  }

  componentDidMount(): void {}

  componentDidUpdate(_prevProps: Props, _prevState: State): void {}

  componentWillUnmount(): void {}
}

export type LogicClass = new (props: Props) => DCLogic;
export type Factory = (Base: typeof DCLogic) => unknown;

export class ScriptError extends Error {}

/** The exact text of the script element that compiles `code` as the component `name`. */
export function wrap(name: string, code: string): string {
  return `window.__dc.define(${JSON.stringify(name)}, function (DCLogic) {\n${code}\n;return Component; });`;
}

type Win = Window & typeof globalThis;

/** Compiles component logic by script insertion. One per frame; `define` is what `__dc` exposes. */
export class Registry {
  private readonly win: Win;
  private readonly factories = new Map<string, Factory>();

  constructor(win: Window) {
    this.win = win as Win;
  }

  /** Called by the inserted script. */
  readonly define = (name: string, factory: Factory): void => {
    if (typeof name === "string" && typeof factory === "function") this.factories.set(name, factory);
  };

  /** The `Component` class `code` defines. Throws `ScriptError`, worded for the file's author. */
  compile(name: string, code: string): LogicClass {
    const doc = this.win.document;
    const script = doc.createElement("script");
    script.text = wrap(name, code);
    let thrown: string | undefined;
    // An inline script that throws reports it on the window, synchronously, while it is inserted.
    // Recorded here, so it is handled: the frame's errors carry it.
    const listen = (event: ErrorEvent) => {
      thrown ??= event.message;
      event.preventDefault();
    };
    this.factories.delete(name);
    this.win.addEventListener("error", listen);
    try {
      (doc.head ?? doc.documentElement).appendChild(script);
    } finally {
      this.win.removeEventListener("error", listen);
      script.remove();
    }
    const factory = this.factories.get(name);
    this.factories.delete(name);
    if (!factory) throw new ScriptError(`${name}: the component's script didn't run${thrown ? `: ${thrown}` : ""}`);

    let made: unknown;
    try {
      made = factory(DCLogic);
    } catch (error) {
      throw new ScriptError(`${name}: ${describe(error)}. The script must define class Component extends DCLogic.`);
    }
    if (typeof made !== "function") throw new ScriptError(`${name}: Component isn't a class. Define class Component extends DCLogic.`);
    return made as LogicClass;
  }
}

/** An error's one-line description, whatever was thrown. */
export function describe(error: unknown): string {
  if (error instanceof Error || (error && typeof error === "object" && "message" in error)) {
    const { name, message } = error as Error;
    return name && name !== "Error" ? `${name}: ${message}` : String(message);
  }
  return String(error);
}

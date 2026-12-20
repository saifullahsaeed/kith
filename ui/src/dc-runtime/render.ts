/**
 * The template tree plus a scope, as Preact vnodes; and the two Preact components that hold a
 * component's logic (`DCHost`) and load a `<dc-import>` (`DCImport`).
 *
 * **Scope.** A hole reads, in order: an `sc-for` variable and `$index`, then `renderVals()`, then
 * `this.state`, then `this.props`, then the component's own members (so `onClick="{{toggle}}"`
 * finds a `toggle()` method, bound to the component).
 *
 * **Attributes.** `class` becomes `className` and `for` becomes `htmlFor`. An `on*` attribute
 * (`onClick`, which HTML spells `onclick`) binds a handler: its value must be a hole that names a
 * function, and events mean what they mean in React (as preact/compat has them): `onChange` on a
 * text field or `<textarea>` fires as he types (`input`), and `onDoubleClick` is `dblclick`.
 * A literal boolean attribute (`<button disabled>`) keeps its HTML meaning. A literal `value` or
 * `checked` on an `<input>`, and a literal `value` on a `<textarea>` or `<select>`, is where it
 * starts, not where it is held: Preact re-applies `value`/`checked` on every redraw, which would
 * undo what he typed, ticked or picked. A hole-bound one stays controlled.
 */
import { Component, Fragment, h, type ComponentChild, type ComponentChildren, type VNode } from "preact";
import { DCLogic, describe, hostOf, type LogicClass, type Props, type State } from "./component";
import { SELF, bind, hasHole, interpolate, type Scope } from "./holes";
import type { TNode, Attr } from "./template";

export type ErrorKind = "hole" | "props" | "import" | "script";

/** A component, ready to draw: its template and its logic class. */
export interface Def {
  /** For messages: `Home`, `Card`. */
  name: string;
  /** Where it was loaded from, without query or hash: the identity imports cycle-check on. */
  url: string;
  nodes: TNode[];
  Logic: LogicClass;
  /** The props its `data-props` declares: known to the template by name even before they have a value. */
  declared: string[];
}

/** What the renderer needs from the frame's runtime. */
export interface Runtime {
  /** A loaded import, if it has already arrived. */
  loaded(url: string): Def | undefined;
  /** Loads an import once per URL; a failure is reported by the runtime, once. */
  load(url: string, name: string): Promise<Def>;
}

export interface Ctx {
  rt: Runtime;
  /** The documents above this one, root first: a `<dc-import>` of any of them is a cycle. */
  chain: string[];
  /** The URL relative imports resolve against: the importing document's. */
  base: string;
  report(kind: ErrorKind, message: string): void;
}

/** Imports nest at most this deep. */
export const MAX_DEPTH = 8;

const PROP_NAMES: Record<string, string> = { class: "className", for: "htmlFor" };

/**
 * Boolean attributes that are also DOM properties: Preact sets the property, and a literal
 * `disabled=""` would set it to `""`, which is false. Written literally, they mean true.
 */
const BOOLEAN = new Set([
  "allowfullscreen",
  "async",
  "autofocus",
  "autoplay",
  "checked",
  "controls",
  "default",
  "defer",
  "disabled",
  "hidden",
  "inert",
  "loop",
  "multiple",
  "muted",
  "open",
  "required",
  "reversed",
  "selected",
]);

const IMPORT_NAME = /^[A-Za-z0-9_][\w.-]*$/;

/** The identity of a document URL: no query (a frame is loaded with `?v=`), no hash. */
export function identity(url: string): string {
  const parsed = new URL(url);
  parsed.search = "";
  parsed.hash = "";
  return parsed.href;
}

const fileOf = (url: string) => decodeURIComponent(new URL(url).pathname.split("/").pop() || url);

const camel = (name: string) => name.replace(/-([a-z0-9])/g, (_, c: string) => c.toUpperCase());

/**
 * Literal attributes that are a field's starting state, under the name that leaves it his. A
 * `<select>` has no `defaultValue`: `toVNodes` turns it into its matching option's `selected`.
 */
const DEFAULTS: Record<string, Record<string, string>> = {
  input: { value: "defaultValue", checked: "defaultChecked" },
  textarea: { value: "defaultValue" },
  select: { value: "defaultValue" },
};

/** Inputs whose `onChange` is the DOM's `change` in React too; every other one fires as he types. */
const CHANGE_INPUTS = /^(checkbox|radio|file)$/i;

/** React's names for events the DOM spells differently (HTML has already lowercased them). */
const EVENT_NAMES: Record<string, string> = { ondoubleclick: "ondblclick" };

type Handler = (...args: unknown[]) => unknown;

/** The DOM event prop a template's `on*` attribute binds, on this element. */
function eventProp(name: string, tag: string, type: unknown): string {
  if (name === "onchange" && (tag === "textarea" || (tag === "input" && !CHANGE_INPUTS.test(String(type ?? ""))))) {
    return "oninput";
  }
  return EVENT_NAMES[name] ?? name;
}

function elementProps(tag: string, attrs: Attr[], scope: Scope, ctx: Ctx): Record<string, unknown> {
  const holeReport = (message: string) => ctx.report("hole", message);
  const props: Record<string, unknown> = {};
  const typeAttr = tag === "input" ? attrs.find((a) => a.name === "type") : undefined;
  const type = typeAttr ? bind(typeAttr.value, scope, () => {}) : undefined;
  for (const { name, value } of attrs) {
    if (name === "ref") continue; // Preact would call or assign to it.
    if (name.length > 2 && name.startsWith("on")) {
      if (!hasHole(value)) {
        holeReport(`${name}="${value}": a handler is a hole naming a function, like ${name}="{{toggle}}"`);
        continue;
      }
      const handler = bind(value, scope, holeReport);
      if (typeof handler === "function") {
        const prop = eventProp(name, tag, type);
        const before = props[prop] as Handler | undefined;
        // `onChange` and `onInput` on one text field both land on `input`: run both.
        props[prop] = before
          ? (...args: unknown[]) => {
              before(...args);
              return (handler as Handler)(...args);
            }
          : handler;
      } else if (handler !== undefined && handler !== null) {
        holeReport(`${name}="${value}" is a ${typeof handler}, not a function`);
      }
      continue;
    }
    const literal = !hasHole(value);
    const bound = BOOLEAN.has(name) && literal ? true : bind(value, scope, holeReport);
    const prop = (literal && DEFAULTS[tag]?.[name]) || PROP_NAMES[name] || name;
    props[prop] = bound;
  }
  return props;
}

const childList = (children: unknown): unknown[] => (Array.isArray(children) ? children : [children]);

/** An option's value as the DOM reads it: its `value`, else its text, whitespace collapsed. */
function optionValue(option: VNode<Record<string, unknown>>): string {
  if (option.props.value !== undefined && option.props.value !== null) return String(option.props.value);
  const text = childList(option.props.children)
    .map((c) => (typeof c === "string" || typeof c === "number" ? String(c) : ""))
    .join("");
  return text.replace(/\s+/g, " ").trim();
}

/** Marks the first option (in groups and loops too) whose value is `value` as `selected`. */
function selectOption(children: unknown[], value: string): boolean {
  for (const child of children) {
    if (!child || typeof child !== "object" || !("props" in child)) continue;
    const vnode = child as VNode<Record<string, unknown>>;
    if (vnode.type === "option") {
      if (optionValue(vnode) === value) {
        vnode.props.selected = true;
        return true;
      }
    } else if ((vnode.type === "optgroup" || vnode.type === Fragment) && selectOption(childList(vnode.props.children), value)) {
      return true;
    }
  }
  return false;
}

function renderFor(node: Extract<TNode, { t: "for" }>, scope: Scope, ctx: Ctx): ComponentChild[] {
  const list = bind(node.list, scope, (m) => ctx.report("hole", m));
  if (list === undefined || list === null || list === false) return [];
  if (!Array.isArray(list)) {
    ctx.report("hole", `<sc-for list="${node.list}">: that is a ${typeof list}, not a list`);
    return [];
  }
  return list.map((item, index) => {
    const inner = Object.create(scope) as Scope;
    inner[node.as] = item;
    inner.$index = index;
    return h(Fragment, { key: index }, ...toVNodes(node.children, inner, ctx));
  });
}

function renderImport(node: Extract<TNode, { t: "import" }>, scope: Scope, ctx: Ctx): ComponentChild {
  const shown = `<dc-import name="${node.name}">`;
  // A self-closed `<dc-import … />` swallows what follows it as children; draw them after it.
  const after = toVNodes(node.children, scope, ctx);
  const left = () => h(Fragment, null, ...after);
  const named = bind(node.name, scope, (m) => ctx.report("hole", m));
  const name = typeof named === "string" ? named.trim().replace(/\.dc\.html$/i, "") : "";
  if (!IMPORT_NAME.test(name)) {
    ctx.report("import", `${shown}: name a sibling component file, like name="Card" for Card.dc.html`);
    return left();
  }
  let url: string;
  try {
    url = identity(new URL(`./${name}.dc.html`, ctx.base).href);
  } catch {
    ctx.report("import", `${shown}: this document's address (${ctx.base}) has no folder to find ${name}.dc.html in`);
    return left();
  }
  if (ctx.chain.includes(url)) {
    const path = [...ctx.chain.slice(ctx.chain.indexOf(url)), url].map(fileOf).join(" → ");
    ctx.report("import", `${shown}: imports cycle back on themselves (${path}), so this one is left out`);
    return left();
  }
  if (ctx.chain.length > MAX_DEPTH) {
    ctx.report("import", `${shown}: imports nest more than ${MAX_DEPTH} deep, so this one is left out`);
    return left();
  }
  const props: Props = {};
  for (const { name: attr, value } of node.attrs) props[camel(attr)] = bind(value, scope, (m) => ctx.report("hole", m));
  // Keyed by file, so an import whose name changes is a new component, not the old one re-propped.
  return h(Fragment, null, h(DCImport, { key: url, url, name, props, ctx }), ...after);
}

/**
 * The vnodes for `nodes` in `scope`. Never throws on the template's account: it reports.
 *
 * Every `sc-if`, `sc-for` and `dc-import` fills exactly one slot among its siblings (a Fragment,
 * or `null` for a false `sc-if`), so one toggling never moves the ones after it: Preact keeps
 * their DOM and their components' state.
 */
export function toVNodes(nodes: TNode[], scope: Scope, ctx: Ctx): ComponentChild[] {
  const out: ComponentChild[] = [];
  for (const node of nodes) {
    switch (node.t) {
      case "text":
        out.push(interpolate(node.text, scope, (m) => ctx.report("hole", m)));
        break;
      case "el": {
        const props = elementProps(node.tag, node.attrs, scope, ctx);
        const children = toVNodes(node.children, scope, ctx);
        if (node.tag === "select" && "defaultValue" in props) {
          // Selected once, as an option attribute would be: Preact sets `selected` only when it changes.
          selectOption(children, String(props.defaultValue));
          delete props.defaultValue;
        }
        out.push(h(node.tag, props, ...children));
        break;
      }
      case "if":
        out.push(bind(node.value, scope, (m) => ctx.report("hole", m)) ? h(Fragment, null, ...toVNodes(node.children, scope, ctx)) : null);
        break;
      case "for":
        out.push(h(Fragment, null, ...renderFor(node, scope, ctx)));
        break;
      case "import":
        out.push(renderImport(node, scope, ctx));
        break;
    }
  }
  return out;
}

// ------------------------------------------------------------------------------- components

interface ImportProps {
  url: string;
  name: string;
  props: Props;
  ctx: Ctx;
}

/** A `<dc-import>`: nothing until its file arrives, then its component. */
class DCImport extends Component<ImportProps, { def?: Def }> {
  private alive = true;

  constructor(props: ImportProps) {
    super(props);
    const def = props.ctx.rt.loaded(props.url);
    this.state = def ? { def } : {};
  }

  componentDidMount() {
    if (this.state.def) return;
    this.props.ctx.rt.load(this.props.url, this.props.name).then(
      (def) => {
        if (this.alive) this.setState({ def });
      },
      () => {}, // Reported by the runtime, once per file.
    );
  }

  componentWillUnmount() {
    this.alive = false;
  }

  render() {
    const { def } = this.state;
    if (!def) return null;
    const { ctx, url, props } = this.props;
    return h(DCHost, { def, props, ctx: { ...ctx, chain: [...ctx.chain, url], base: url } });
  }
}

export interface HostProps {
  def: Def;
  props: Props;
  ctx: Ctx;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** One component instance: its logic object, drawn through its template. */
export class DCHost extends Component<HostProps> {
  private readonly logic: DCLogic;
  private seen: Props;
  private committed: { props: Props; state: State } = { props: {}, state: {} };

  constructor(props: HostProps) {
    super(props);
    this.seen = props.props;
    this.logic = this.create();
    hostOf.set(this.logic, { refresh: (callback) => this.forceUpdate(callback) });
  }

  private create(): DCLogic {
    const { def, props, ctx } = this.props;
    let logic: DCLogic;
    try {
      logic = new def.Logic(props);
    } catch (error) {
      ctx.report("script", `${def.name}: the constructor threw ${describe(error)}`);
      logic = new DCLogic(props);
    }
    logic.props = props;
    if (!isRecord(logic.state)) logic.state = {};
    return logic;
  }

  private call(what: string, run: () => void) {
    try {
      run();
    } catch (error) {
      this.props.ctx.report("script", `${this.props.def.name}: ${what} threw ${describe(error)}`);
    }
  }

  componentDidMount() {
    this.committed = { props: this.logic.props, state: this.logic.state };
    this.call("componentDidMount()", () => this.logic.componentDidMount?.());
  }

  componentDidUpdate() {
    const prev = this.committed;
    this.committed = { props: this.logic.props, state: this.logic.state };
    this.call("componentDidUpdate()", () => this.logic.componentDidUpdate?.(prev.props, prev.state));
  }

  componentWillUnmount() {
    hostOf.delete(this.logic);
    this.call("componentWillUnmount()", () => this.logic.componentWillUnmount?.());
  }

  render(): ComponentChildren {
    const { def, props, ctx } = this.props;
    const logic = this.logic;
    if (props !== this.seen) {
      this.seen = props;
      logic.props = props;
    }
    let vals: unknown = {};
    this.call("renderVals()", () => {
      vals = typeof logic.renderVals === "function" ? logic.renderVals() : {};
    });
    const scope = Object.create(null) as Scope;
    for (const key of def.declared) scope[key] = undefined;
    Object.assign(scope, logic.props, logic.state, isRecord(vals) ? vals : {});
    scope[SELF] = logic;
    return h(Fragment, null, ...toVNodes(def.nodes, scope, ctx));
  }
}


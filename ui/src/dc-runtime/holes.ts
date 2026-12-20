/**
 * Holes: the `{{ … }}` in a template's text and attribute values.
 *
 * A hole holds a dotted path (`user.name`, `rows.0.title`, `$index`) or a literal: `true`,
 * `false`, a number, or a quoted string. Nothing else: no operators, no calls. Anything computed
 * comes from the component's `renderVals()`. A hole that is neither is an error, reported and
 * rendered empty, never thrown at the page.
 *
 * What counts as "unknown". A path whose first name is in no scope (renderVals, props, state,
 * an `sc-for` variable, the component's own members) is unknown and reported. So is a path that
 * walks through `null`/`undefined` (`a.b.c` with `a.b` missing). A missing last key on a real
 * object is not: `<sc-if value="{{row.open}}">` over rows where only some have `open` is how
 * these files are written, and reporting every such row would bury the real mistakes.
 */

/** Where a hole looks names up: plain keys, then (by this key) the component instance. */
export type Scope = Record<string | symbol, unknown>;

/** The component instance behind a scope: its methods and `props`/`state` are found by name. */
export const SELF: unique symbol = Symbol("dc.self");

export type Report = (message: string) => void;

export class HoleError extends Error {}

const HOLE = /\{\{([\s\S]*?)\}\}/g;
const PATH = /^[A-Za-z_$][\w$]*(?:\.(?:[A-Za-z_$][\w$]*|\d+))*$/;
const NUMBER = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/;
const QUOTED = /^(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")$/;
/** Names a path may not walk through: they reach the language, not the component's data. */
const BLOCKED = new Set(["__proto__", "prototype", "constructor"]);

type Expr = { literal: unknown } | { path: string[] } | { invalid: true };

/** A text split at its holes: `strings` around `holes`, so `strings.length === holes.length + 1`. */
interface Split {
  strings: string[];
  holes: string[];
}

// Templates are re-rendered on every state change, from the same few hundred strings.
const splits = new Map<string, Split>();
const exprs = new Map<string, Expr>();

function split(text: string): Split {
  let found = splits.get(text);
  if (!found) {
    const strings: string[] = [];
    const holes: string[] = [];
    let last = 0;
    for (const match of text.matchAll(HOLE)) {
      strings.push(text.slice(last, match.index));
      holes.push(match[1]);
      last = match.index + match[0].length;
    }
    strings.push(text.slice(last));
    found = { strings, holes };
    splits.set(text, found);
  }
  return found;
}

function parse(source: string): Expr {
  let found = exprs.get(source);
  if (!found) {
    const s = source.trim();
    const quoted = QUOTED.exec(s);
    if (s === "true") found = { literal: true };
    else if (s === "false") found = { literal: false };
    else if (NUMBER.test(s)) found = { literal: Number(s) };
    else if (quoted) found = { literal: (quoted[1] ?? quoted[2]).replace(/\\(.)/g, "$1") };
    else if (PATH.test(s)) found = { path: s.split(".") };
    else found = { invalid: true };
    exprs.set(source, found);
  }
  return found;
}

/** Whether a text or attribute value has any hole in it. */
export function hasHole(text: string): boolean {
  return split(text).holes.length > 0;
}

/** The value at a dotted `path` in `scope`. Throws `HoleError` when the path is unknown. */
export function lookup(scope: Scope, path: string | string[]): unknown {
  const keys = typeof path === "string" ? path.split(".") : path;
  const shown = keys.join(".");
  const head = keys[0];
  if (BLOCKED.has(head)) throw new HoleError(`{{${shown}}}: "${head}" can't be looked up in a template`);

  let value: unknown;
  if (head in scope) {
    value = scope[head];
  } else {
    const self = scope[SELF] as Record<string, unknown> | undefined;
    if (self && head in self && !(head in Object.prototype)) {
      value = self[head];
      if (typeof value === "function") value = (value as (...args: unknown[]) => unknown).bind(self);
    } else {
      throw new HoleError(`{{${shown}}}: nothing is called "${head}" here (not in renderVals(), props or state)`);
    }
  }

  for (let i = 1; i < keys.length; i++) {
    const key = keys[i];
    if (BLOCKED.has(key)) throw new HoleError(`{{${shown}}}: "${key}" can't be looked up in a template`);
    if (value === null || value === undefined) {
      throw new HoleError(`{{${shown}}}: ${keys.slice(0, i).join(".")} is ${value}`);
    }
    value = (value as Record<string, unknown>)[key];
  }
  return value;
}

/** One hole's value: a literal, or a lookup. Throws `HoleError` for anything else. */
export function evaluate(source: string, scope: Scope): unknown {
  const expr = parse(source);
  if ("literal" in expr) return expr.literal;
  if ("path" in expr) return lookup(scope, expr.path);
  throw new HoleError(
    `{{${source.trim()}}}: a hole holds a dotted name (user.name), true, false, a number or a quoted ` +
      `string. Compute anything else in renderVals().`,
  );
}

function safely(source: string, scope: Scope, report: Report): unknown {
  try {
    return evaluate(source, scope);
  } catch (error) {
    report(error instanceof HoleError ? error.message : `{{${source.trim()}}}: ${String(error)}`);
    return undefined;
  }
}

/** How a value reads in text: nothing for null, undefined and booleans, as in JSX. */
export function stringify(value: unknown): string {
  return value === null || value === undefined || typeof value === "boolean" ? "" : String(value);
}

/** A text with its holes filled in. Always a string. */
export function interpolate(text: string, scope: Scope, report: Report): string {
  const { strings, holes } = split(text);
  if (!holes.length) return text;
  let out = strings[0];
  for (let i = 0; i < holes.length; i++) out += stringify(safely(holes[i], scope, report)) + strings[i + 1];
  return out;
}

/**
 * An attribute's value:
 * - `x="literal"` is the string;
 * - `x="{{ path }}"` (one hole and nothing else) is the raw value, whatever its type;
 * - `x="a {{p}} b"` is the string with its holes filled in.
 */
export function bind(attr: string, scope: Scope, report: Report): unknown {
  const { strings, holes } = split(attr);
  if (!holes.length) return attr;
  if (holes.length === 1 && !strings[0].trim() && !strings[1].trim()) return safely(holes[0], scope, report);
  return interpolate(attr, scope, report);
}

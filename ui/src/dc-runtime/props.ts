/**
 * `data-props`: what a component declares it can be tweaked by, and how big it wants to be drawn.
 *
 * It is single-quoted JSON on the component's logic script (or on `<x-dc>`), with `&amp;` and
 * `&#39;` standing for `&` and `'`:
 *
 *     <script type="text/x-dc" data-dc-script
 *       data-props='{"accent": {"editor": "color", "default": "#EBB65C", "section": "Colour"},
 *                    "$preview": {"width": 390, "height": 844}}'>
 *
 * - Each key is a prop. Its value is the editor's description (`editor`, `default`, `section`,
 *   `options`, …), or a bare value, which is read as `{default: value}`.
 * - Keys starting with `$` are not props. `$preview` is the preferred size, in the shapes the
 *   server's `canvas_layout._preview_size` accepts: a preset name, `"WIDTHxHEIGHT"`,
 *   `{width, height}` / `{w, h}`, or `[w, h]`.
 * - Defaults seed only the Tweaks editor. The runtime never puts them in `this.props`: a
 *   component's props are what the canvas saved for it (spec §3).
 *
 * Entities are decoded exactly once. An attribute read from a parsed DOM is already decoded, so
 * `parseDataProps` takes it as it is; `readDataProps` takes a file's text and lets the HTML parser
 * do the decoding.
 */

export interface PropSpec {
  default?: unknown;
  editor?: string | null;
  section?: string;
  options?: unknown;
  [key: string]: unknown;
}

export interface Size {
  w: number;
  h: number;
}

export interface DataProps {
  preview: Size | null;
  props: Record<string, PropSpec>;
}

export class PropsError extends Error {}

/** Mirrors `server/kith/services/canvas_layout.py`'s presets and limits. */
export const PRESETS: Readonly<Record<string, Size>> = {
  desktop: { w: 1440, h: 900 },
  laptop: { w: 1280, h: 800 },
  tablet: { w: 834, h: 1194 },
  mobile: { w: 390, h: 844 },
  email: { w: 720, h: 900 },
};
const SIZE_MIN = 40;
const SIZE_MAX = 10000;

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function size(w: unknown, h: unknown): Size | null {
  const ok = (n: unknown): n is number => typeof n === "number" && Number.isInteger(n) && n >= SIZE_MIN && n <= SIZE_MAX;
  return ok(w) && ok(h) ? { w, h } : null;
}

/** A `$preview` value as a size, or null when it is not one. */
export function previewOf(value: unknown): Size | null {
  if (typeof value === "string") {
    const named = value.trim().toLowerCase();
    if (named in PRESETS) return { ...PRESETS[named] };
    const exact = /^(\d{2,5})\s*[x\u00d7]\s*(\d{2,5})$/.exec(named);
    return exact ? size(Number(exact[1]), Number(exact[2])) : null;
  }
  if (Array.isArray(value)) return value.length === 2 ? size(value[0], value[1]) : null;
  if (isRecord(value)) return size(value.w ?? value.width, value.h ?? value.height);
  return null;
}

/** A `data-props` attribute value, already entity-decoded. Throws `PropsError` when it is not JSON. */
export function parseDataProps(json: string | null | undefined): DataProps {
  const out: DataProps = { preview: null, props: {} };
  if (!json || !json.trim()) return out;
  let parsed: unknown;
  try {
    parsed = JSON.parse(json);
  } catch (error) {
    throw new PropsError(`data-props isn't valid JSON (${(error as Error).message}). It is single-quoted JSON, with &#39; for '.`);
  }
  if (!isRecord(parsed)) throw new PropsError("data-props must be a JSON object of props.");
  for (const [key, value] of Object.entries(parsed)) {
    if (key === "$preview") out.preview = previewOf(value);
    else if (!key.startsWith("$")) out.props[key] = isRecord(value) ? { ...value } : { default: value };
  }
  return out;
}

/**
 * The `data-props` of a component file, from its text (what the Tweaks panel fetches). The
 * logic script's attribute wins, then `<x-dc>`'s, then the first element carrying one.
 */
export function readDataProps(source: string, parser: DOMParser = new DOMParser()): DataProps {
  const doc = parser.parseFromString(source, "text/html");
  const holder =
    doc.querySelector("script[data-dc-script][data-props], script[type='text/x-dc'][data-props]") ??
    doc.querySelector("x-dc[data-props]") ??
    doc.querySelector("[data-props]");
  return parseDataProps(holder?.getAttribute("data-props"));
}

/** Each prop's default, for seeding the Tweaks editor. */
export function defaultsOf(declared: DataProps): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, spec] of Object.entries(declared.props)) if ("default" in spec) out[key] = spec.default;
  return out;
}

/** One value from an address, as the kind its prop is; `undefined` when it cannot be that. */
function valueFor(text: string, spec: PropSpec): unknown {
  const { options, editor, default: preset } = spec;
  if (Array.isArray(options) && editor !== "color") {
    // An option is a value, or `{value, label}`.
    const values = options.map((one) => (isRecord(one) && "value" in one ? one.value : one));
    return values.find((one) => String(one) === text);
  }
  if (editor === "boolean" || typeof preset === "boolean") {
    if (text === "" || text === "true" || text === "1") return true;
    return text === "false" || text === "0" ? false : undefined;
  }
  if (editor === "int" || editor === "float" || editor === "range" || typeof preset === "number") {
    const number = Number(text);
    return text.trim() && Number.isFinite(number) ? number : undefined;
  }
  return text;
}

/**
 * The state a link opened this page in: `Detail.dc.html?status=rejected` gives the declared prop
 * `status` that value, as the kind it was declared. Only declared props: the address also carries
 * the file's version (`v`), and a typo in a link should show as the page's own default.
 */
export function propsFromAddress(search: string, declared: Record<string, PropSpec>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  let asked: URLSearchParams;
  try {
    asked = new URLSearchParams(search);
  } catch {
    return out;
  }
  for (const [key, spec] of Object.entries(declared)) {
    const given = asked.getAll(key);
    // The canvas's own `v` comes first, so a page with a prop of that name still gets a link's.
    if (!given.length || (key === "v" && given.length < 2)) continue;
    const value = valueFor(given[given.length - 1], spec);
    if (value !== undefined) out[key] = value;
  }
  return out;
}

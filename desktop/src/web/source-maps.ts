/**
 * Which file and line on disk drew an element — the last step of what `page-scripts`' `SOURCES`
 * starts.
 *
 * The page can say "this button was written at line 212 of `/src/pages/Orders.tsx` as served",
 * and that line is not the file's: the dev server has stripped the types, turned JSX into calls and
 * put a hot-reload preamble on top. The served module carries a source map that undoes all of it,
 * so the module is fetched, its map read, and the served line looked up — once per module version
 * (Vite's `?t=` changes on every edit, which is exactly when the old answer stops being true).
 *
 * **In the main process, not the page.** A fetch from the page is the page's network activity:
 * it would hold a click's settle open, and a map that 404s would be reported to the model as the
 * app's own failed request. From here it is neither. It is also why the addresses are checked: a
 * stack frame is text the page wrote, so only this machine's dev servers are fetched from, and
 * never Kith's own ports.
 *
 * Best-effort throughout. No map, a map in a shape this does not read, a fetch that is slow — each
 * is an element listed without its source, never a list held up or failed.
 */

import { readFile, stat } from "node:fs/promises";
import { fileURLToPath } from "node:url";

import { KITH_PORTS } from "../config";

import type { RawSource } from "./page-scripts";

/** One module's map, ready to answer: served line and column (1-based) → file and line. */
type Lookup = (line: number, col: number) => { file: string; line: number } | null;

const FETCH_MS = 800;
/** The largest module or map read. A dev bundle of a whole framework can be tens of megabytes,
 *  and a map that size is not where an app's own button was written. */
const MAX_BYTES = 12 * 1024 * 1024;
/** Module versions remembered. Each edit is a new `?t=`, so this is a few sessions of editing. */
const MAX_HELD = 200;

const held = new Map<string, Promise<Lookup | null>>();

/**
 * Each listed element's source, as `path:line` (or a bare path when only the file is known),
 * keyed by its line in the list. Whatever is not answered within `budget` is left out.
 */
export async function sourcesFor(
  raw: Record<number, RawSource>,
  budget = 900,
): Promise<Record<number, string>> {
  const out: Record<number, string> = {};
  const jobs = Object.entries(raw).map(async ([index, where]) => {
    const said = await place(where).catch(() => "");
    if (said) out[Number(index)] = said;
  });
  await Promise.race([Promise.all(jobs), new Promise((resolve) => setTimeout(resolve, budget))]);
  return { ...out };
}

async function place(where: RawSource): Promise<string> {
  if ("file" in where) {
    const file = cleanPath(where.file, "");
    if (!file || file.includes("node_modules/")) return "";
    return where.line ? `${file}:${where.line}` : file;
  }
  if (where.url.startsWith("file:")) {
    const hit = (await chunkLookup(where.url))?.(where.line, where.col);
    return hit && !hit.file.includes("node_modules/") ? `${hit.file}:${hit.line}` : "";
  }
  if (!fetchable(where.url)) return "";
  const lookup = await lookupFor(where.url);
  const hit = lookup?.(where.line, where.col);
  if (hit) return hit.file.includes("node_modules/") ? "" : `${hit.file}:${hit.line}`;
  // No map, or the line is not in it: the file is still worth saying, the line is not — the
  // served line is the wrong number for anybody opening the file.
  const path = cleanPath(new URL(where.url).pathname, "");
  return path && !path.includes("node_modules/") && !path.startsWith("/@") ? path : "";
}

/** Only this machine's servers, and never Kith's own. */
export function fetchable(raw: string): boolean {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return false;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return false;
  const host = url.hostname.toLowerCase();
  const loopback = host === "localhost" || host.endsWith(".localhost") || /^127\./.test(host) || host === "[::1]";
  const port = url.port || (url.protocol === "https:" ? "443" : "80");
  return loopback && !KITH_PORTS.has(port);
}

/**
 * The map of a chunk a Next server drew from, read from beside it on this disk.
 *
 * A server component is on the page with no address to fetch it from: its stack names the compiled
 * chunk where the server has it. The page wrote that too, so nothing is read but a `.js.map` inside
 * a `.next` folder, and nothing of it is kept but the names of its sources. A chunk keeps its name
 * from one build to the next, so it is remembered by when it was written.
 */
async function chunkLookup(url: string): Promise<Lookup | null> {
  const file = `${fileURLToPath(url)}.map`;
  if (!/[\\/]\.next[\\/].*\.js\.map$/.test(file)) return null;
  const { mtimeMs, size } = await stat(file);
  if (size > MAX_BYTES) return null;
  return lookupFor(`${url}?${mtimeMs}`, async () => compile(JSON.parse(await readFile(file, "utf8")) as RawMap, url));
}

function lookupFor(url: string, read = () => load(url)): Promise<Lookup | null> {
  const known = held.get(url);
  if (known) return known;
  const made = read().catch(() => null);
  held.set(url, made);
  if (held.size > MAX_HELD) {
    const oldest = held.keys().next().value;
    if (oldest !== undefined) held.delete(oldest);
  }
  return made;
}

async function load(url: string): Promise<Lookup | null> {
  const code = await get(url);
  const ref = mapReference(code);
  if (!ref) return null;
  let text: string;
  if (ref.startsWith("data:")) {
    const comma = ref.indexOf(",");
    const meta = ref.slice(5, comma);
    const body = ref.slice(comma + 1);
    text = meta.includes("base64") ? Buffer.from(body, "base64").toString("utf8") : decodeURIComponent(body);
  } else {
    const mapUrl = new URL(ref, url).toString();
    if (!fetchable(mapUrl)) return null;
    text = await get(mapUrl);
  }
  return compile(JSON.parse(text) as RawMap, url);
}

async function get(url: string): Promise<string> {
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), FETCH_MS);
  try {
    const response = await fetch(url, { signal: stop.signal, redirect: "error" });
    if (!response.ok) throw new Error(`${response.status}`);
    const text = await response.text();
    if (text.length > MAX_BYTES) throw new Error("too large");
    return text;
  } finally {
    clearTimeout(timer);
  }
}

/** The last `sourceMappingURL` comment in a module — the last, because a bundle can carry its
 *  dependencies' own comments inside it and only the one at the end is about the file itself. */
export function mapReference(code: string): string {
  const found = [...code.matchAll(/\/\/[#@] sourceMappingURL=(\S+)/g)];
  return found.length ? (found[found.length - 1]?.[1] ?? "") : "";
}

interface RawMap {
  version?: number;
  file?: string;
  sourceRoot?: string;
  sources?: (string | null)[];
  mappings?: string;
  sections?: { offset: { line: number; column: number }; map: RawMap }[];
}

/**
 * A map, compiled to a lookup. Index maps (`sections`, which Turbopack writes) are a list of
 * ordinary maps at offsets, so they are compiled the same way and chosen between by position.
 */
export function compile(map: RawMap, moduleUrl: string): Lookup {
  if (Array.isArray(map.sections)) {
    const parts = map.sections.map((section) => ({
      line: section.offset.line,
      column: section.offset.column,
      lookup: compile(section.map, moduleUrl),
    }));
    return (line, col) => {
      const at = line - 1;
      let chosen: (typeof parts)[number] | undefined;
      for (const part of parts) {
        if (part.line < at || (part.line === at && part.column <= col - 1)) chosen = part;
        else break;
      }
      if (!chosen) return null;
      return chosen.lookup(line - chosen.line, chosen.line === at ? col - chosen.column : col);
    };
  }

  const files = (map.sources ?? []).map((one) => (one ? sourceFile(map, one, moduleUrl) : ""));
  const rows = decode(map.mappings ?? "");
  return (line, col) => {
    const row = rows[line - 1];
    if (!row) return null;
    let best: Segment | undefined;
    for (const segment of row) {
      if ((segment[0] ?? 0) <= col - 1) best = segment;
      else break;
    }
    best ??= row[0];
    if (!best || best.length < 4) return null;
    const file = files[best[1] as number];
    return file ? { file, line: (best[2] as number) + 1 } : null;
  };
}

/** [generated column, source, original line, original column], as numbers. */
type Segment = number[];

const BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
const DIGIT = new Map([...BASE64].map((char, index) => [char, index]));

/** The `mappings` string, decoded. Every field but the generated column carries on from the
 *  segment before it across lines, so the whole thing is decoded in order — once per module. */
export function decode(mappings: string): Segment[][] {
  const rows: Segment[][] = [];
  let source = 0;
  let line = 0;
  let column = 0;
  let name = 0;
  for (const text of mappings.split(";")) {
    const row: Segment[] = [];
    let generated = 0;
    for (const piece of text.split(",")) {
      if (!piece) continue;
      const fields = vlq(piece);
      if (!fields.length) continue;
      generated += fields[0] as number;
      if (fields.length >= 4) {
        source += fields[1] as number;
        line += fields[2] as number;
        column += fields[3] as number;
        if (fields.length >= 5) name += fields[4] as number;
        row.push([generated, source, line, column]);
      } else {
        row.push([generated]);
      }
    }
    rows.push(row);
  }
  return rows;
}

function vlq(piece: string): number[] {
  const out: number[] = [];
  let value = 0;
  let shift = 0;
  for (const char of piece) {
    const digit = DIGIT.get(char);
    if (digit === undefined) return [];
    value += (digit & 31) << shift;
    if (digit & 32) {
      shift += 5;
      continue;
    }
    out.push(value & 1 ? -(value >>> 1) : value >>> 1);
    value = 0;
    shift = 0;
  }
  return out;
}

/**
 * A map's name for a source, as a path somebody could open.
 *
 * Vite names it relative to the module and puts the module's real path in `file`, so that is what
 * it is resolved against; webpack and Turbopack prefix a scheme and a project marker, which are
 * taken off; anything else that is relative is relative to the module's address.
 */
function sourceFile(map: RawMap, source: string, moduleUrl: string): string {
  const root = map.sourceRoot ? map.sourceRoot.replace(/\/?$/, "/") : "";
  const named = root + source;
  const stripped = named
    .replace(/^webpack:\/\/[^/]*\//, "")
    .replace(/^turbopack:\/\/\/?(\[project\]\/)?/, "")
    .replace(/^\[project\]\//, "")
    .replace(/^file:\/\//, "");
  if (stripped !== named) return cleanPath(stripped, "");
  if (/^https?:\/\//.test(named)) return cleanPath(new URL(named).pathname, "");
  if (named.startsWith("/")) return cleanPath(named, "");
  if (map.file && map.file.startsWith("/")) {
    const folder = map.file.slice(0, map.file.lastIndexOf("/") + 1);
    return cleanPath(new URL(named, `file://${folder}`).pathname, "");
  }
  try {
    return cleanPath(new URL(named, moduleUrl).pathname, "");
  } catch {
    return "";
  }
}

function cleanPath(raw: string, fallback: string): string {
  let path = String(raw ?? "").split("?")[0] ?? "";
  try {
    path = decodeURIComponent(path);
  } catch {
    /* kept as it was */
  }
  path = path.replace(/^\.\//, "").replace(/^\/@fs\//, "/");
  return path || fallback;
}

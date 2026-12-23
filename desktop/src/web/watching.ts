/**
 * Values of the page Kith asked to be kept told about, and how a change in one is said.
 *
 * **Why.** A game, a chart or a WebGL scene draws itself: nothing in it is an element, so the list
 * every act answers with is empty and the page may as well be a photograph. In the two days before
 * this was written he tested two games he was building with 53 `js` calls and 169 more inside
 * scripts, nearly all of them the same question again — the wave, the health, where the player is.
 * Asked once by name, the page's own state comes back on every answer after that, and what an act
 * did to it is on the act's own line.
 *
 * Pure. `web-views.ts` holds the expressions and runs them.
 */

const MAX_SAID = 400;
const MAX_WAS = 80;
/** A value this short is said even when it has not moved: "lives = 3" beats having to remember. */
const SHORT = 40;

const say = (value: unknown, most: number): string => {
  const text = value === undefined ? "undefined" : (JSON.stringify(value) ?? String(value));
  return text.length > most ? `${text.slice(0, most)}…` : text;
};

const isPlain = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);

/** One watched value, against the last time it was said: the value, or only what moved in it. */
export function watchLine(name: string, before: unknown, now: unknown): string {
  if (before === undefined) return `${name} = ${say(now, MAX_SAID)}`;
  const [was, is] = [JSON.stringify(before), JSON.stringify(now)];
  if (isPlain(before) && isPlain(now)) {
    if (was === is) return `${name} (unchanged)`;
    const keys = [...new Set([...Object.keys(before), ...Object.keys(now)])];
    const moved = keys.filter((key) => JSON.stringify(before[key]) !== JSON.stringify(now[key]));
    const part = (from: Record<string, unknown>, key: string) => (key in from ? say(from[key], MAX_WAS) : "—");
    const said = moved.map((key) => `${key} ${part(before, key)} → ${part(now, key)}`).join(", ");
    const still = keys.length - moved.length;
    const rest = still ? ` (${still} other${still === 1 ? "" : "s"} the same)` : "";
    return `${name}: ${said.length > MAX_SAID ? `${said.slice(0, MAX_SAID)}…` : said}${rest}`;
  }
  if (was === is) return (is ?? "").length <= SHORT ? `${name} = ${say(now, SHORT)} (unchanged)` : `${name} (unchanged)`;
  return `${name} = ${say(now, MAX_SAID)} (was ${say(before, MAX_WAS)})`;
}

/** Tags a selector may start with. A closed list, because "Node.js" is words on a button and
 *  `button.js` is not. */
const TAGS =
  "a|article|aside|body|button|canvas|details|dialog|div|fieldset|figure|footer|form|h[1-6]|header|iframe|img|input|label|li|main|nav|ol|option|p|section|select|span|summary|svg|table|tbody|td|textarea|th|thead|tr|ul|video";
const SELECTOR = new RegExp(`^(?:(?:${TAGS})?(?:[#.][A-Za-z_][\\w-]*|\\[[A-Za-z][\\w-]*(?:[~|^$*]?=[^\\]]+)?\\]))+(?:\\s*[>+~\\s]\\s*[\\w#.:\\[\\]="'()*-]+)*$`);

/**
 * Is this plainly a CSS selector rather than words on the page?
 *
 * `click("#btn-play")` is how a page's author names a thing, and it was looked for as text and
 * missed. Words are still tried first — a channel really can be called "#general" — so this only
 * decides whether a miss is worth asking a second way.
 */
export function looksLikeSelector(text: string): boolean {
  const said = text.trim();
  return said.length > 1 && said.length <= 200 && SELECTOR.test(said);
}

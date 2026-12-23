/**
 * The scripts a browser pane runs **inside the page** — finding things, clicking them, typing
 * into them, pointing at them.
 *
 * Out of `web-views.ts` for one reason: that file is Electron end to end, and these are the part
 * that can be held to account in a real page without it. `page-scripts.dom.test.ts` loads each
 * of them into Chromium and checks what they *do*; before that, the only test of them was that
 * they parsed, and five of them reported success while doing nothing — a click below the fold,
 * a field named by its label, a rich-text editor, a Tab key, a selector that matched the wrong
 * card. Every one of those looked fine to a parser.
 *
 * ## The rule every script here follows
 *
 * **Say what happened, including when nothing did.** A script that returns `true` after an
 * action that never landed is the worst failure this browser has, because the model reads the
 * answer, believes it, and builds the next five calls on a page that did not move. So each one
 * answers with what it found, what it hit, or why it could not.
 *
 * Page text reaches these only through `JSON.stringify`, never by interpolation, so a selector
 * or a label cannot become code in Kith's own injected script.
 */

/** Everything a person would call clickable, and the order `locate` looks through it in. */
const CLICKABLE =
  "a, button, input, select, textarea, summary, label, [role=button], [role=link], [role=tab], " +
  "[role=menuitem], [role=option], [role=checkbox], [role=radio], [role=switch], [onclick], [tabindex]";

/**
 * The part every finder needs: is it on the page, and bring it where a pointer can reach it.
 *
 * `intoView` is the fix for the worst of the silent failures. `elementFromPoint` answers `null`
 * for a point outside the viewport, so a button below the fold was located, "clicked" at a
 * coordinate nothing occupied, and reported as clicked. A person scrolls before they click;
 * this does the same, and only when the element is not already fully in view, so a click on
 * something already on screen does not move the page under the person watching it.
 *
 * `behavior: "instant"` rather than `"auto"`, because `auto` honours a page's
 * `scroll-behavior: smooth` — and a rectangle measured mid-animation is the wrong rectangle.
 */
const FIND = `
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    };
    const squash = (s) => String(s || "").replace(/\\s+/g, " ").trim();
    const intoView = (el) => {
      const r = el.getBoundingClientRect();
      if (r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth) return;
      el.scrollIntoView({ block: r.height > innerHeight ? "start" : "center", inline: "nearest", behavior: "instant" });
    };
    const query = (css) => {
      try {
        return { el: css ? document.querySelector(css) : null, bad: false };
      } catch (_) {
        return { el: null, bad: true };
      }
    };
`;

/**
 * A selector you can hand back, for `snap` and `pick`.
 *
 * Built by walking up from the element and stopping the moment the chain is **unique in the
 * document**, rather than by climbing a fixed number of levels. A chain that is not unique is
 * worse than no selector at all: it looks specific, `document.querySelector` answers with the
 * first thing that matches it, and the next call acts on some other card on the same page.
 *
 * **A `data-testid` is a part, not a stopping point.** It used to end the walk the moment one
 * was found, and a list of nine cards each marked `data-testid="card"` gave all nine the same
 * selector — which resolved to the first. Picking one card among nine is the whole reason the
 * crosshair exists. An `id` still ends the walk, but only once it is checked to be unique, and
 * both are written through `CSS.escape` so an id that starts with a digit or carries a quote is
 * still a selector.
 */
const SELECTOR_FOR = `
    const selectorFor = (el) => {
      if (!el || !el.tagName) return "";
      const unique = (css) => {
        try {
          return document.querySelectorAll(css).length === 1;
        } catch (_) {
          return false;
        }
      };
      const parts = [];
      let node = el;
      let climbed = 0;
      while (node && node.nodeType === 1 && node !== document.documentElement && climbed < 8) {
        if (node.id && unique("#" + CSS.escape(node.id))) {
          parts.unshift("#" + CSS.escape(node.id));
          break;
        }
        const attr = node.hasAttribute("data-testid") ? "data-testid" : node.hasAttribute("data-test-id") ? "data-test-id" : "";
        let part = node.tagName.toLowerCase();
        if (attr) part += "[" + attr + '="' + CSS.escape(node.getAttribute(attr) || "") + '"]';
        const parent = node.parentElement;
        if (parent) {
          const twins = [...parent.children].filter((one) => one.matches(part));
          if (twins.length > 1) {
            const sameTag = [...parent.children].filter((one) => one.tagName === node.tagName);
            part += ":nth-of-type(" + (sameTag.indexOf(node) + 1) + ")";
          }
        }
        parts.unshift(part);
        // Stop as soon as it identifies one thing. Climbing further only makes it longer and
        // more brittle, and a shorter selector is one a person can read.
        if (unique(parts.join(" > "))) break;
        node = parent;
        climbed += 1;
      }
      return parts.join(" > ");
    };
    const labelFor = (el) =>
      ((el.innerText || el.value || el.getAttribute("aria-label") || el.getAttribute("alt") || el.title || "")
        .replace(/\\s+/g, " ")
        .trim()
        .slice(0, 120));
`;

/**
 * The page's things-to-act-on, each with a **ref** — `e7` — that a later act can name instead of
 * describing the thing again. Needs `FIND` in the same scope.
 *
 * **Why refs.** Measured on 2,514 of his browser calls, the browser itself was 30 minutes of
 * work and the rounds around it were over three hours: `open` then `read` to see what is there,
 * `click` then `read` to see what it did, `look` to find a button. A list of what can be acted
 * on, carried on the answers that change the page, makes those second rounds unnecessary — and a
 * ref is a name that cannot match the wrong card, which a phrase can.
 *
 * **Refs are never reused.** The main process passes the highest ref it has ever handed out
 * (`base`), and every new one counts up from there. A ref from a page that has since navigated
 * away is then *unknown* on the new page, which is an error the model can read — where a counter
 * restarting at `e1` per document would let `e5` from the old page quietly click whatever is
 * fifth on the new one.
 *
 * **The same element keeps its ref** across lists on the same document (a `WeakMap`, so a ref
 * holds nothing alive). When the element itself is gone — a framework re-rendered the list — a
 * ref falls back to the one element that has the same role and the same name, and only when
 * exactly one does. Two candidates is a guess, and a guess is a click on the wrong row.
 *
 * Lives on the page's own `window` under a non-enumerable key, the way `__kithPick` does, so it
 * dies with the document — which is exactly the lifetime a ref should have.
 */
const REFS = `
    const refShown = (el) => {
      if (!visible(el)) return false;
      if (el.closest("[aria-hidden=true], [inert]")) return false;
      const style = getComputedStyle(el);
      return style.visibility !== "hidden" && style.visibility !== "collapse";
    };
    const refKind = (el) => {
      const said = (el.getAttribute("role") || "").trim().split(/\\s+/)[0];
      if (said && said !== "presentation" && said !== "none") return said;
      const tag = el.tagName;
      if (tag === "A") return el.hasAttribute("href") ? "link" : "clickable";
      if (tag === "BUTTON" || tag === "SUMMARY") return "button";
      if (tag === "SELECT") return el.multiple ? "listbox" : "combobox";
      if (tag === "TEXTAREA") return "textbox";
      if (tag === "INPUT") {
        return { button: "button", submit: "button", reset: "button", image: "button", file: "button", color: "button",
          checkbox: "checkbox", radio: "radio", range: "slider", search: "searchbox" }[el.type] || "textbox";
      }
      if (el.isContentEditable) return "textbox";
      return "clickable";
    };
    const refName = (el) => {
      const field = el.matches("input, textarea, select");
      const by = el.getAttribute("aria-labelledby");
      const named = by ? by.split(/\\s+/).map((id) => (document.getElementById(id) || {}).innerText || "").join(" ") : "";
      const labels = field && el.labels && el.labels.length ? [...el.labels].map((one) => one.innerText).join(" ") : "";
      const pressable = el.tagName === "INPUT" && ["button", "submit", "reset"].includes(el.type) ? el.value : "";
      const pictured = el.querySelector ? el.querySelector("img[alt], [aria-label]") : null;
      return squash(
        el.getAttribute("aria-label") || named || labels || pressable || (field || el.isContentEditable ? "" : el.innerText) ||
          el.getAttribute("placeholder") || el.getAttribute("aria-placeholder") || el.getAttribute("data-placeholder") ||
          el.title || (pictured && (pictured.getAttribute("alt") || pictured.getAttribute("aria-label"))) ||
          (el.getAttribute("name") || ""),
      ).replace(/[\\s:*]+$/, "").slice(0, 60);
    };
    const refRegistry = () => {
      let held = window.__kithRefs;
      if (!held) {
        held = { of: new WeakMap(), refs: new Map(), next: 0 };
        Object.defineProperty(window, "__kithRefs", { value: held, configurable: true });
      }
      return held;
    };
    const REF_POINTER_SCAN = 4000;
    /* Everything a person could act on, in document order: the elements that are clickable or
     * fillable by what they are, and — because a React \`onClick\` on a \`<div>\` leaves no trace in
     * the markup — the outermost element drawn with a pointer cursor. Inner pieces of something
     * already listed are left out (the icon inside a button is the button), but never a real
     * control: the Delete button inside a clickable card is its own thing. */
    const refSemantic = (el) => el.matches("a[href], button, input, select, textarea, summary, [contenteditable], [role]");
    const refCandidates = () => {
      const wanted = ${JSON.stringify(`${CLICKABLE}, [contenteditable]`)};
      const marked = new Set(
        [...document.querySelectorAll(wanted)].filter((el) => {
          if (el.tagName === "LABEL" && el.control) return false;
          if (el.isContentEditable && el.parentElement && el.parentElement.isContentEditable) return false;
          const plain = !el.matches("a, button, input, select, textarea, summary, [role], [onclick], [contenteditable]");
          if (plain && el.tabIndex < 0) return false;
          if (el.tagName === "INPUT" && el.type === "hidden") return false;
          return true;
        }),
      );
      let scanned = 0;
      for (const el of document.body ? document.body.querySelectorAll("*") : []) {
        if (++scanned > REF_POINTER_SCAN) break;
        if (marked.has(el) || !el.parentElement) continue;
        if (getComputedStyle(el).cursor !== "pointer" || getComputedStyle(el.parentElement).cursor === "pointer") continue;
        if (el.closest(wanted)) continue;
        marked.add(el);
      }
      const out = [];
      for (const el of marked) {
        if (!refShown(el)) continue;
        let up = el.parentElement;
        let inner = false;
        while (up) {
          if (marked.has(up) && up.tagName !== "LABEL") { inner = true; break; }
          up = up.parentElement;
        }
        if (inner && !refSemantic(el)) continue;
        out.push(el);
      }
      return out.sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    };
    /* The element a ref names, or why there is none. */
    const fromRef = (ref) => {
      const held = window.__kithRefs;
      const known = held && held.refs.get(ref);
      if (!known) return { el: null, why: "unknown" };
      const el = known.el.deref();
      if (el && el.isConnected && refShown(el)) return { el };
      const same = refCandidates().filter((one) => refKind(one) === known.role && refName(one) === known.name);
      if (same.length === 1) {
        held.of.set(same[0], ref);
        known.el = new WeakRef(same[0]);
        return { el: same[0] };
      }
      return { el: null, why: el && el.isConnected ? "hidden" : "gone", role: known.role, name: known.name };
    };
`;

/** At most this many things in one list. A page with four hundred links is not read link by
 *  link; the ones on screen and nearest to it are what the next act is about. */
const MAX_ELEMENTS = 60;
/** Headings ride in the list for orientation — which "Edit" is under "Billing" — and are capped
 *  separately so a long article's headings do not crowd out the buttons. */
const MAX_HEADINGS = 12;
/** How long `drawnBy` may go through a page, in milliseconds, and how many places it hands back. A
 *  page of ten thousand elements takes a few dozen. */
const DRAWN_MS = 500;
const MAX_DRAWN = 400;
/** How much of the view a canvas covers before it is listed: a game, not an icon. */
const CANVAS_SHARE = 0.2;

/** Where the code that drew one element is, as far as the page can say — see `elements`. */
export type RawSource =
  | { url: string; line: number; col: number }
  | { file: string; line?: number };

/** What `elements` answers with. `next` is the highest ref handed out, for the next `base`.
 *  `where` is asked for only on a page served from this machine: line index → raw source. */
export interface Elements {
  text: string;
  next: number;
  count: number;
  where?: Record<number, RawSource>;
  /** The page draws a good part of itself on a canvas, so the list is not all there is of it. */
  drawn?: boolean;
}

/**
 * Which file and line drew an element, read off what the framework leaves on it in a development
 * build. The page cannot finish the job — a React 19 stack names the *served* module and its line,
 * which a source map turns into the file and line on disk — so it hands back the raw location and
 * `source-maps.ts` does the rest in the main process, where its fetches are not the page's
 * network activity.
 *
 * React keeps the place an element was written in `_debugSource` up to 18 and in `_debugStack`
 * from 19; an element a library drew is followed up its owners to the first one written in the
 * app's own code. Vue says the component's file, Svelte the file and line.
 *
 * **The place it was used, when the place it was drawn is everybody's.** Measured on a real app,
 * every button on the page came back as `button.tsx:243` — true, that is where the design system's
 * `Button` draws its `<button>`, and useless for "the Sign in button is broken". So each element
 * keeps the chain of places up its owners — drawn here, used there, that used there — and an element
 * whose first place it shares with another listed element is said by the next place up instead:
 * where `<Button>Sign in</Button>` was written, which is where its words and its handler are.
 */
const SOURCES = `
    const IGNORED_FRAME = /node_modules|react-stack|jsxDEV|jsx-dev-runtime|jsx_dev_runtime|\\.vite\\/deps|<anonymous>|chunk-[A-Z0-9]{8}\\.js/;
    const userFrame = (stack) => {
      for (const line of String(stack).split("\\n").slice(1)) {
        if (IGNORED_FRAME.test(line)) continue;
        /* Turbopack serves a module that was edited by itself, with its path in the address. */
        const hot = /\\?id=%(?:25)?5Bproject%(?:25)?5D\\/([^\\s?+]+)\\+/.exec(line);
        if (hot) return { file: decodeURIComponent(decodeURIComponent(hot[1])) };
        const m = /(https?:\\/\\/[^\\s()]+?):(\\d+):(\\d+)\\)?\\s*$/.exec(line);
        if (m) return { url: m[1], line: Number(m[2]), col: Number(m[3]) };
        /* webpack evaluates each module under its own name, so the file is said and the line is not. */
        const packed = /webpack-internal:\\/\\/\\/(?:\\([^)]*\\)\\/)?\\.\\/([^\\s():?]+)/.exec(line);
        if (packed) return { file: packed[1] };
        /* A server component's frame is the chunk on the server's disk, which is this one. */
        const server = /about:\\/\\/React\\/[^/]+\\/(file:\\/\\/\\/[^\\s?]+)(?:\\?[^:\\s]*)?:(\\d+):(\\d+)\\)?\\s*$/.exec(line);
        if (server) return { url: server[1], line: Number(server[2]), col: Number(server[3]) };
      }
      return null;
    };
    const sourcesOf = (el) => {
      const chain = [];
      try {
        const key = Object.keys(el).find((one) => one.startsWith("__reactFiber$"));
        let fiber = key ? el[key] : null;
        for (let hops = 0; fiber && hops < 12 && chain.length < 3; hops += 1) {
          const said = fiber._debugSource;
          const stack = fiber._debugStack && fiber._debugStack.stack;
          const place =
            said && said.fileName && !/node_modules/.test(said.fileName)
              ? { file: String(said.fileName), line: Number(said.lineNumber) || undefined }
              : stack
                ? userFrame(stack)
                : null;
          if (place) chain.push(place);
          fiber = fiber._debugOwner || null;
        }
        if (chain.length) return chain;
        const svelte = el.__svelte_meta && el.__svelte_meta.loc;
        if (svelte && svelte.file) return [{ file: String(svelte.file), line: Number(svelte.line) || undefined }];
        let up = el;
        for (let hops = 0; up && hops < 6; hops += 1, up = up.parentElement) {
          const vue = up.__vueParentComponent;
          const file = vue && vue.type && vue.type.__file;
          if (file) return [{ file: String(file) }];
        }
      } catch (_) {
        /* a framework's internals are not a contract; no source is an answer */
      }
      return chain;
    };
    /* Each element's place: the first one up its chain that no other listed element shares at
     * that depth. When every depth is shared — the Edit button on each of nine cards — the depth
     * shared least, nearest first: where the card draws its button, not where the list draws
     * the cards. */
    const placesFor = (chains) => {
      const keyOf = (one) => (one.url ? one.url.split("?")[0] + ":" + one.line + ":" + one.col : one.file + ":" + (one.line || ""));
      const counts = [new Map(), new Map(), new Map()];
      for (const chain of chains.values()) {
        chain.forEach((one, depth) => counts[depth].set(keyOf(one), (counts[depth].get(keyOf(one)) || 0) + 1));
      }
      const out = {};
      for (const [index, chain] of chains) {
        let pick = chain[0];
        let least = Infinity;
        for (let depth = 0; depth < chain.length; depth += 1) {
          const count = counts[depth].get(keyOf(chain[depth])) || 0;
          if (count < least) {
            least = count;
            pick = chain[depth];
          }
          if (count === 1) break;
        }
        out[index] = pick;
      }
      return out;
    };
`;

/**
 * The list itself: one line per thing, in the order the page has them.
 *
 *     # Sign in
 *     e4 textbox "Work email" = "saif@example.com"
 *     e5 textbox "Password" = "••••"
 *     e6 checkbox "Remember me" [checked]
 *     e7 button "Sign in"
 *
 * Kept to what the next act needs — what it is, what it is called, what state it is in — because
 * this rides on answers that are re-read on every later round of a turn. When there are more
 * than `MAX_ELEMENTS`, the ones on screen and nearest to it are kept and the rest counted, so a
 * long page still says what is in front of the person rather than what is at the top of the
 * document.
 */
export function elements(base: number, sources = false): string {
  return `(() => {
    ${FIND}
    ${REFS}
    ${sources ? SOURCES : "const sourcesOf = () => []; const placesFor = () => ({});"}
    const chains = new Map();
    const held = refRegistry();
    held.next = Math.max(held.next, ${Number(base) || 0});
    const quoted = (value) => JSON.stringify(String(value));
    const candidates = refCandidates();
    const view = Math.max(1, innerWidth * innerHeight);
    /* A canvas is one element however much is on it: a game, a chart, a scene. Listed when it is a
     * good part of the page, so it can be clicked, dragged and pictured by a ref like anything else. */
    const canvases = [...document.querySelectorAll("canvas")]
      .filter((el) => refShown(el) && (el.getBoundingClientRect().width * el.getBoundingClientRect().height) / view >= ${CANVAS_SHARE})
      .slice(0, 4);
    const found = [...candidates.filter((el) => !canvases.includes(el)), ...canvases].map((el) => ({ el, heading: false }));
    const headings = [...document.querySelectorAll("h1, h2, h3")].filter(refShown).slice(0, ${MAX_HEADINGS});
    const all = [...found, ...headings.map((el) => ({ el, heading: true }))].sort((a, b) =>
      a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1,
    );
    const distance = (el) => {
      const r = el.getBoundingClientRect();
      return r.bottom < 0 ? -r.bottom : r.top > innerHeight ? r.top - innerHeight : 0;
    };
    let kept = all;
    let above = 0;
    let below = 0;
    if (found.length > ${MAX_ELEMENTS}) {
      const chosen = new Set(
        found
          .map((one) => ({ one, far: distance(one.el) }))
          .sort((a, b) => a.far - b.far)
          .slice(0, ${MAX_ELEMENTS})
          .map((pair) => pair.one),
      );
      for (const one of found) {
        if (chosen.has(one)) continue;
        if (one.el.getBoundingClientRect().bottom < 0) above += 1;
        else below += 1;
      }
      kept = all.filter((one) => one.heading || chosen.has(one));
    }
    const lines = [];
    for (const { el, heading } of kept) {
      if (heading) {
        const said = squash(el.innerText).slice(0, 80);
        if (said) lines.push("#".repeat(Number(el.tagName[1])) + " " + said);
        continue;
      }
      const drawing = el.tagName === "CANVAS";
      const role = drawing ? "canvas" : refKind(el);
      const name = drawing ? el.getAttribute("aria-label") || el.title || (el.id ? "#" + el.id : "") : refName(el);
      let ref = held.of.get(el);
      if (!ref) {
        held.next += 1;
        ref = "e" + held.next;
        held.of.set(el, ref);
      }
      held.refs.set(ref, { el: new WeakRef(el), role, name });
      let line = ref + " " + role + (name ? " " + quoted(name) : "");
      if (el.tagName === "SELECT") {
        const chosen = el.selectedOptions && el.selectedOptions[0];
        if (chosen && chosen.text.trim()) line += " = " + quoted(chosen.text.trim().slice(0, 40));
      } else if (role === "textbox" || role === "searchbox") {
        const value = el.isContentEditable ? el.innerText : el.value;
        if (value) line += " = " + quoted(el.type === "password" ? "••••" : squash(value).slice(0, 40));
      }
      if (drawing) {
        const r = el.getBoundingClientRect();
        line += " " + Math.round(r.width) + "×" + Math.round(r.height) + ", drawn by the page";
      }
      const states = [];
      if (el.checked === true || el.getAttribute("aria-checked") === "true") states.push("checked");
      if (el.disabled === true || el.getAttribute("aria-disabled") === "true") states.push("disabled");
      if (el.getAttribute("aria-expanded") === "true") states.push("expanded");
      if (el.getAttribute("aria-expanded") === "false") states.push("collapsed");
      if (el.getAttribute("aria-selected") === "true") states.push("selected");
      const current = el.getAttribute("aria-current");
      if (current && current !== "false") states.push("current");
      if (states.length) line += " [" + states.join(", ") + "]";
      const chain = sourcesOf(el);
      if (chain.length) chains.set(lines.length, chain);
      lines.push(line);
    }
    /* Refs the page no longer has, forgotten — but not all at once: a ref the model is holding
     * may still be resolved by role and name, so only the oldest go once there are many. */
    if (held.refs.size > 2000) {
      for (const key of [...held.refs.keys()].slice(0, held.refs.size - 2000)) held.refs.delete(key);
    }
    const placed = placesFor(chains);
    const where = {};
    for (const [index, place] of Object.entries(placed)) where[Number(index) + (above ? 1 : 0)] = place;
    if (above) lines.unshift("… " + above + " more above");
    if (below) lines.push("… " + below + " more further down");
    const out = { text: lines.join("\\n"), next: held.next, count: found.length };
    if (Object.keys(where).length) out.where = where;
    if (canvases.length) out.drawn = true;
    return out;
  })()`;
}

/** What drew the part of a page that is in a picture. `unnamed` when some of it was drawn by code
 *  the page has no name for: a server's, or more of it than there was time to ask. */
export interface Drawn {
  places: RawSource[];
  unnamed: boolean;
}

/**
 * Every file that drew something in a picture — for the record of which screens were looked at.
 *
 * **Not the sources in the element list.** That list is what can be clicked, each said by the one
 * place most worth opening, and a screen with nothing to click on it is in no line of it. Whoever
 * asks this wants the opposite: not where to look, but everything that was seen. So it is every
 * element with a box in the picture, and for each one everything it is inside: the page, the layout
 * round the page, the provider round that.
 *
 * And only what is in the picture. A closed dialog that is kept in the document, a section below the
 * fold: their files were loaded and nobody has seen what they draw. A picture of the whole page is
 * `down` to where it ends, counted from the top of the page and not from what is scrolled into view.
 */
export function drawnBy(area: "view" | { down: number } | { x: number; y: number; width: number; height: number }): string {
  return `(() => {
    ${SOURCES}
    const asked = ${JSON.stringify(area)};
    const area = asked === "view" ? { x: 0, y: 0, width: innerWidth, height: innerHeight }
      : asked.down ? { x: -scrollX, y: -scrollY, width: Infinity, height: asked.down } : asked;
    const inPicture = (el) => {
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) return false;
      if (r.right <= area.x || r.bottom <= area.y || r.left >= area.x + area.width || r.top >= area.y + area.height) return false;
      return el.checkVisibility({ opacityProperty: true, visibilityProperty: true });
    };
    const places = new Map();
    let unnamed = false;
    const add = (place) => {
      if (/node_modules/.test(place.file || place.url)) return;
      /* A module served by itself is one file whatever the line; a bundle is a file for each. */
      const url = (place.url || "").split("?")[0];
      const key = place.file || (/\\.(tsx?|jsx|vue|svelte|astro|mdx)$/.test(url) ? url : url + ":" + place.line + ":" + place.col);
      if (!places.has(key)) places.set(key, place.file ? { file: String(place.file) } : place);
    };
    const met = new Set();
    const upFrom = (one, up, placeOf) => {
      for (; one && !met.has(one); one = up(one)) {
        met.add(one);
        const place = placeOf(one);
        if (place) add(place);
      }
    };
    const ofFiber = (fiber) => {
      const said = fiber._debugSource;
      if (said && said.fileName) return { file: said.fileName };
      const stack = fiber._debugStack && fiber._debugStack.stack;
      const place = stack ? userFrame(stack) : null;
      if (stack && !place && stack.split("\\n").some((line) => /(about|rsc):\\/\\/React\\//.test(line) && !IGNORED_FRAME.test(line))) unnamed = true;
      return place;
    };
    const started = performance.now();
    for (const el of document.body ? document.body.querySelectorAll("*") : []) {
      if (performance.now() - started > ${DRAWN_MS}) {
        unnamed = true;
        break;
      }
      if (!inPicture(el)) continue;
      try {
        const key = Object.keys(el).find((one) => one.startsWith("__reactFiber$"));
        if (key) upFrom(el[key], (one) => one.return, ofFiber);
        upFrom(el.__vueParentComponent, (one) => one.parent, (one) => one.type && one.type.__file && { file: one.type.__file });
        const svelte = el.__svelte_meta;
        if (svelte && svelte.loc && svelte.loc.file) add({ file: svelte.loc.file });
        upFrom(svelte && svelte.parent, (one) => one.parent, (one) => one.file && { file: one.file });
        const astro = el.getAttribute("data-astro-source-file");
        if (astro) add({ file: astro });
      } catch (_) {
        /* a framework's internals are not a contract; the next element may still say */
      }
    }
    /* Vite says which stylesheet each of its style tags is. */
    for (const el of document.querySelectorAll("style[data-vite-dev-id]")) add({ file: el.getAttribute("data-vite-dev-id").split("?")[0] });
    return { places: [...places.values()].slice(0, ${MAX_DRAWN}), unnamed: unnamed || places.size > ${MAX_DRAWN} };
  })()`;
}

/**
 * What a person would read on the page, **with what the fields hold**.
 *
 * `innerText` leaves out every input's value — it is not text in the document, it is state — so a
 * `read` of a settings form said "Display name  Save" and never the name, and he clicked about to
 * get an element list just to see what a field held. The fields that hold something are said after
 * the text, by the name a person would use, a password as dots.
 */
export function pageText(): string {
  return `(() => {
    ${FIND}
    ${REFS}
    const text = document.body ? document.body.innerText : "";
    const fields = [];
    for (const el of document.querySelectorAll("input, textarea, select")) {
      if (fields.length >= 20) break;
      if (!refShown(el) || (el.type || "") === "hidden") continue;
      let value = "";
      if (el.tagName === "SELECT") value = (el.selectedOptions[0] && el.selectedOptions[0].text) || "";
      else if (el.type === "checkbox" || el.type === "radio") value = el.checked ? "checked" : "";
      else value = el.value || "";
      if (!value.trim()) continue;
      const name = refName(el) || el.tagName.toLowerCase();
      fields.push(name + " = " + JSON.stringify(el.type === "password" ? "••••" : squash(value).slice(0, 80)));
    }
    return fields.length ? text + "\\n\\n[fields] " + fields.join("; ") : text;
  })()`;
}

/**
 * The state a page that draws itself keeps, by name — `GAME {playing, wave, player, start()}`.
 *
 * What a canvas shows is not in the document, but the objects it is drawn from are usually one name
 * away, and the first calls of every test of a game went on finding that name out. `lexical` is the
 * names the page's scripts declared with `const`, `let` or `class`, which are not properties of the
 * window and which only the DevTools protocol can list.
 *
 * The page's own only: what the browser puts on a window is an accessor or a native function, and
 * what a bundler or a framework does starts with an underscore, a dollar or its own name.
 */
export function pageState(lexical: readonly string[]): string {
  return `(() => {
    const native = (value) => typeof value === "function" && /\\{\\s*\\[native code\\]\\s*\\}\\s*$/.test(Function.prototype.toString.call(value));
    const own = (name) => !/^(_|\\$|webpack|chrome$|parcelRequire|(alert|confirm|prompt|print)$)/.test(name);
    const found = [];
    const add = (name, value) => {
      if (!own(name) || native(value) || found.some((one) => one.name === name)) return;
      let said = name;
      let rank = 1;
      if (typeof value === "function") {
        said = /^class\\b/.test(Function.prototype.toString.call(value)) ? name : name + "()";
        rank = 2;
      } else if (value && typeof value === "object" && !Array.isArray(value) && !(value instanceof Node)) {
        const keys = Object.keys(value).filter((key) => !key.startsWith("_"));
        if (!keys.length) return;
        rank = 0;
        said += " {" + keys.slice(0, 12).map((key) => { try { return typeof value[key] === "function" ? key + "()" : key; } catch (_) { return key; } }).join(", ") + (keys.length > 12 ? ", …" : "") + "}";
      }
      found.push({ name, said, rank });
    };
    for (const name of Object.keys(window)) {
      const it = Object.getOwnPropertyDescriptor(window, name);
      if (it && "value" in it) add(name, it.value);
    }
    for (const name of ${JSON.stringify(lexical.filter((name) => /^[A-Za-z][\w$]*$/.test(name)).slice(0, 60))}) {
      try { add(name, (0, eval)(name)); } catch (_) { /* declared and not reached yet */ }
    }
    found.sort((a, b) => a.rank - b.rank);
    let out = "";
    for (const one of found) {
      const next = out ? out + ", " + one.said : one.said;
      if (next.length > 320) return out + ", …";
      out = next;
    }
    return out;
  })()`;
}

/**
 * The values of some expressions, each cut down to what is worth saying: three levels deep, a few
 * items of a list, numbers to three figures — a position to fifteen decimals changes on every
 * answer and says nothing. A scene that holds itself, or a thousand meshes, comes back in a line.
 */
export function watchedValues(asked: readonly { name: string; code: string }[]): string {
  return `(() => {
    const plain = (value, depth, inside) => {
      if (value === undefined || value === null) return null;
      if (typeof value === "number") return Number.isFinite(value) ? (Math.abs(value) >= 1 ? Math.round(value * 1000) / 1000 : Number(value.toPrecision(3))) : String(value);
      if (typeof value === "string") return value.length > 160 ? value.slice(0, 160) + "…" : value;
      if (typeof value === "boolean") return value;
      if (typeof value !== "object") return String(value).slice(0, 60);
      if (value instanceof Node) return "<" + String(value.nodeName).toLowerCase() + (value.id ? "#" + value.id : "") + ">";
      if (inside.includes(value)) return "(itself)";
      const within = [...inside, value];
      if (value instanceof Map) return plain(Object.fromEntries(value), depth, within);
      const list = Array.isArray(value) || ArrayBuffer.isView(value) || value instanceof Set ? [...(value.length > 5000 ? Array.prototype.slice.call(value, 0, 5000) : value)] : null;
      if (depth >= 3) return list ? "[" + list.length + "]" : "{…}";
      if (list) {
        const kept = list.slice(0, 8).map((one) => plain(one, depth + 1, within));
        return list.length > 8 ? [...kept, "… " + (list.length - 8) + " more"] : kept;
      }
      const out = {};
      let left = 16;
      let more = 0;
      for (const key of Object.keys(value)) {
        let held;
        try { held = value[key]; } catch (_) { continue; }
        if (typeof held === "function") continue;
        if (left-- <= 0) { more += 1; continue; }
        out[key] = plain(held, depth + 1, within);
      }
      if (more) out["…"] = more + " more";
      return out;
    };
    const out = {};
    for (const { name, code } of ${JSON.stringify(asked)}) {
      try { out[name] = { value: plain((0, eval)(code), 0, []) }; }
      catch (error) { out[name] = { problem: String((error && error.message) || error).slice(0, 160), syntax: error instanceof SyntaxError }; }
    }
    return JSON.stringify(out);
  })()`;
}

/** What `locate` answers with. */
export type Located =
  | { x: number; y: number; label: string; covered: string; role: string }
  | { options: string[] }
  | { unreachable: string }
  | { invalid: string }
  | Stale;

/** A ref that names nothing on the page now: from a page navigated away from (`unknown`), or an
 *  element that went (`gone`) or is not drawn (`hidden`) with no single stand-in for it. */
export interface Stale {
  stale: string;
  why: "unknown" | "gone" | "hidden";
  role?: string;
  name?: string;
}

/**
 * Where to click, found by what it says or by a selector — and scrolled to first.
 *
 * The failure path is the useful half: a model that cannot find "Sign in" gets the list of what
 * *is* clickable and can pick, rather than taking a screenshot to find out and spending a few
 * thousand tokens to read it.
 *
 * Two things it now says that it did not. `covered` names whatever is actually on top at the
 * point — a cookie banner, a sticky header — because that is what the click will hit, and an
 * answer that says "clicked Submit" when the banner took it is the same lie as a click that
 * never landed. And a loose match prefers the **shortest** label that contains the words, so
 * `click(text: "Sign in")` finds the button and not the card that happens to mention it.
 */
export function locate(selector: string, text: string, ref = "", anything = false): string {
  const wanted = JSON.stringify(text.toLowerCase());
  const css = JSON.stringify(selector);
  const named = JSON.stringify(ref);
  return `(() => {
    ${FIND}
    ${ref ? REFS : ""}
    const label = (el) =>
      squash(el.innerText || el.value || el.getAttribute("aria-label") || el.name || el.placeholder || el.title).slice(0, 60);
    /* The role a test would find it by — \`getByRole("button", { name })\` survives a restyle that a
     * CSS path does not. Only the roles worth naming; anything else is found by its text. */
    const roleOf = (el) => {
      const said = el.getAttribute("role");
      if (said) return said;
      if (el.tagName === "A" && el.hasAttribute("href")) return "link";
      if (el.tagName === "BUTTON" || el.tagName === "SUMMARY") return "button";
      if (el.tagName === "INPUT") {
        return { button: "button", submit: "button", reset: "button", checkbox: "checkbox", radio: "radio" }[el.type] || "";
      }
      return "";
    };
    const point = (el) => {
      intoView(el);
      const r = el.getBoundingClientRect();
      const left = Math.max(0, r.left);
      const right = Math.min(innerWidth, r.right);
      const top = Math.max(0, r.top);
      const bottom = Math.min(innerHeight, r.bottom);
      if (right <= left || bottom <= top) return null;
      const x = Math.round((left + right) / 2);
      const y = Math.round((top + bottom) / 2);
      const hit = document.elementFromPoint(x, y);
      const mine =
        hit &&
        (hit === el || el.contains(hit) || hit.control === el || (el.labels && [...el.labels].includes(hit)));
      return { x, y, covered: hit && !mine ? label(hit) || hit.tagName.toLowerCase() : "" };
    };
    if (${named}) {
      const got = fromRef(${named});
      if (!got.el) return { stale: ${named}, why: got.why, role: got.role, name: got.name };
      const at = point(got.el);
      return at ? { ...at, label: label(got.el) || ${named}, role: roleOf(got.el) } : { unreachable: label(got.el) || ${named} };
    }
    const asked = query(${css});
    if (asked.bad) return { invalid: ${css} };
    const clickable = [...document.querySelectorAll(${JSON.stringify(CLICKABLE)})].filter(visible);
    let el = asked.el && visible(asked.el) ? asked.el : null;
    if (!el && ${wanted}) {
      el =
        clickable.find((one) => label(one).toLowerCase() === ${wanted}) ||
        clickable
          .filter((one) => label(one).toLowerCase().includes(${wanted}))
          .sort((a, b) => label(a).length - label(b).length)[0] ||
        null;
    }
    /* Hover and drag aim at things that are not controls — a card, a row, a tooltip's anchor — so
     * they may take any visible element whose own words match, the innermost one. */
    if (!el && ${wanted} && ${anything ? "true" : "false"}) {
      const own = (one) => [...one.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" ");
      const all = [...document.body.querySelectorAll("*")].filter(visible);
      el =
        all.find((one) => squash(own(one)).toLowerCase() === ${wanted}) ||
        all.filter((one) => squash(one.innerText).toLowerCase() === ${wanted}).pop() ||
        all.filter((one) => squash(one.innerText).toLowerCase().includes(${wanted})).pop() ||
        null;
    }
    if (el) {
      const at = point(el);
      return at ? { ...at, label: label(el) || ${css}, role: roleOf(el) } : { unreachable: label(el) || ${css} };
    }
    return { options: clickable.map(label).filter(Boolean).slice(0, 25) };
  })()`;
}

/**
 * Where a named thing *is*, as a rectangle, scrolled into view first. `locate` answers with a
 * point to click; a picture needs the whole box, and the two disagreeing about which element they
 * found would be the worst kind of bug here — a crop of one component and a click on another.
 *
 * The scroll is the fix for a crop below the fold: its rectangle was clamped to the bottom edge
 * of the viewport, and the "picture of the component" was a one-pixel strip.
 */
export function boxOf(selector: string, text: string, ref = ""): string {
  const wanted = JSON.stringify(text.toLowerCase());
  const css = JSON.stringify(selector);
  const named = JSON.stringify(ref);
  return `(() => {
    ${FIND}
    ${SELECTOR_FOR}
    ${ref ? REFS : ""}
    const box = (el) => {
      intoView(el);
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return null;
      return {
        x: Math.round(r.left),
        y: Math.round(r.top),
        width: Math.round(r.width),
        height: Math.round(r.height),
      };
    };
    if (${named}) {
      const got = fromRef(${named});
      if (!got.el) return { stale: ${named}, why: got.why, role: got.role, name: got.name };
      const at = box(got.el);
      if (at) return { ...at, selector: selectorFor(got.el), label: labelFor(got.el) };
      return { stale: ${named}, why: "hidden" };
    }
    const asked = query(${css});
    if (asked.bad) return { invalid: ${css} };
    if (asked.el && visible(asked.el)) {
      const at = box(asked.el);
      if (at) return { ...at, selector: ${css}, label: labelFor(asked.el) };
    }
    const named = [
      ...document.querySelectorAll(
        ${JSON.stringify(`${CLICKABLE}, [data-testid], [data-test-id], section, article, header, footer, nav, main, form, table, figure`)},
      ),
    ].filter(visible);
    if (${wanted}) {
      const el =
        named.find((one) => labelFor(one).toLowerCase() === ${wanted}) ||
        named
          .filter((one) => labelFor(one).toLowerCase().includes(${wanted}))
          .sort((a, b) => labelFor(a).length - labelFor(b).length)[0];
      const at = el && box(el);
      if (at) return { ...at, selector: selectorFor(el), label: labelFor(el) };
    }
    return { options: named.map(labelFor).filter(Boolean).slice(0, 25) };
  })()`;
}

/**
 * A click, delivered where the page will see it. Answers with what it actually hit, or `null`
 * when nothing was at the point — which the caller must treat as a miss, not as a click.
 *
 * `elementFromPoint` rather than the element the finder located, because what is *on top* at
 * that coordinate is what a person's click would hit — an overlay, a consent banner, a label
 * wrapping the input. Clicking the thing underneath would be a click no person could have made.
 *
 * The full sequence, in order, with `bubbles` throughout: pointer events first for anything
 * listening to those, then mouse, then `click`. Focus moves the way a real click moves it — to
 * the nearest focusable thing, or off whatever had it — so the next `type` goes where the click
 * went rather than into a field that was focused three calls ago.
 */
export function dispatchClick(x: number, y: number): string {
  const at = `${Number(x) || 0}, ${Number(y) || 0}`;
  return `(() => {
    const el = document.elementFromPoint(${at});
    if (!el) return null;
    const point = { bubbles: true, cancelable: true, composed: true, clientX: ${Number(x) || 0}, clientY: ${Number(y) || 0}, button: 0, view: window };
    const pointer = { ...point, pointerId: 1, pointerType: "mouse", isPrimary: true };
    el.dispatchEvent(new PointerEvent("pointerdown", { ...pointer, buttons: 1 }));
    el.dispatchEvent(new MouseEvent("mousedown", { ...point, buttons: 1, detail: 1 }));
    const focusable = el.closest("a[href], button, input, select, textarea, summary, [tabindex], [contenteditable]");
    if (focusable && typeof focusable.focus === "function") focusable.focus();
    else if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
    el.dispatchEvent(new PointerEvent("pointerup", { ...pointer, buttons: 0 }));
    el.dispatchEvent(new MouseEvent("mouseup", { ...point, buttons: 0, detail: 1 }));
    el.dispatchEvent(new MouseEvent("click", { ...point, buttons: 0, detail: 1 }));
    return (el.innerText || el.getAttribute("aria-label") || el.value || "").replace(/\\s+/g, " ").trim().slice(0, 60) || el.tagName.toLowerCase();
  })()`;
}

/** What `focusField` answers with. `before` is the field's content before anything is typed, so
 *  the caller can tell a keystroke that landed from one that did not. */
/** How a test would find the same field again — see `focusField`. */
export type FieldBy = "label" | "placeholder" | "title" | "selector" | "focused";

export type Focused =
  | { name: string; kind: "text" | "select" | "rich"; before: string; by: FieldBy; key: string; secret: boolean }
  | { fields: string[] }
  | { problem: "frame" | "unfocused" | "notfield"; focused: string }
  | Stale;

/**
 * Find a field and put the caret in it, ready for text.
 *
 * **With `into`**, the field is found by the name a person would use for it — its `<label>`,
 * `aria-label`, `aria-labelledby`, placeholder, `name` or id — or by a selector, and whatever is
 * in it is selected so the text replaces it. Replace rather than append because that is what
 * "type X into Y" means, and because a call that is retried after a timeout must not leave the
 * text in the field twice.
 *
 * The label is the one that matters. `type(into: "Work email")` is the skill's own example and
 * it did not work: the finder read placeholders and `aria-label` but never the `<label for>` that
 * a plainly written form actually has, found nothing, and the text went into whatever happened
 * to be focused — with the answer reporting success.
 *
 * **Without `into`**, it is the focused element, with the caret where it is: a paste.
 *
 * **With `onlyLook`**, nothing is focused or selected: it answers `{ there: true }` when the
 * field would be found, which is how a kept sign-in asks whether its form is on the page.
 *
 * **With `ref`**, the field is the one the element list named, and it is replaced the same way.
 * A saved test still finds it by its label when it has one — the ref is this page's name for it,
 * not a name a test run tomorrow could use.
 *
 * Nothing is typed here. The text goes in from the main process through `insertText` — the IME
 * path, which fires `beforeinput` the way a keyboard does and which rich editors (ProseMirror,
 * Lexical, Slate) are built on — and `typed` then checks it landed.
 */
export function focusField(into: string, ref = "", onlyLook = false): string {
  const wanted = JSON.stringify(into.replace(/\s+/g, " ").trim().toLowerCase());
  const css = JSON.stringify(into);
  const named = JSON.stringify(ref);
  return `(() => {
    ${FIND}
    ${ref ? `${SELECTOR_FOR}${REFS}` : ""}
    const TEXTLESS = ["button", "submit", "reset", "checkbox", "radio", "file", "image", "hidden", "range", "color"];
    const editable = (el) =>
      !!el &&
      (el.isContentEditable ||
        el instanceof HTMLTextAreaElement ||
        el instanceof HTMLSelectElement ||
        (el instanceof HTMLInputElement && !TEXTLESS.includes(el.type))) &&
      !el.disabled &&
      !el.readOnly;
    /* Every name a field goes by, and how a Playwright test would find it by that name — so a
     * field Kith typed into by its label is one a saved test finds by its label, not by a CSS path
     * that the next restyle breaks. */
    const attr = (name, value) => "[" + name + '="' + CSS.escape(value) + '"]';
    const sourcesOf = (el) => {
      const out = [];
      const add = (name, by, key) => {
        // "Email *" and "Email:" are what a form says; "Email" is what anybody asking means.
        const clean = squash(name).replace(/[\\s:*]+$/, "");
        if (clean) out.push({ name: clean, by, key: key === undefined ? clean : key });
      };
      if (el.labels) for (const one of el.labels) add(one.innerText, "label");
      add(el.getAttribute("aria-label"), "label");
      const by = el.getAttribute("aria-labelledby");
      if (by) for (const id of by.split(/\\s+/)) add(document.getElementById(id)?.innerText, "label");
      add(el.getAttribute("placeholder"), "placeholder");
      for (const name of ["aria-placeholder", "data-placeholder", "name"]) {
        const value = el.getAttribute(name);
        if (value) add(value, "selector", attr(name, value));
      }
      add(el.title, "title");
      if (el.id) add(el.id, "selector", "#" + CSS.escape(el.id));
      return out;
    };
    const namesOf = (el) => sourcesOf(el).map((one) => one.name);
    const describe = (el) => namesOf(el)[0] || el.tagName.toLowerCase();

    let el = null;
    let how = { by: "focused", key: "" };
    if (${named}) {
      const got = fromRef(${named});
      if (!got.el) return { stale: ${named}, why: got.why, role: got.role, name: got.name };
      const hit = got.el;
      el = editable(hit)
        ? hit
        : editable(hit.control)
          ? hit.control
          : [...hit.querySelectorAll("input, textarea, select, [contenteditable]")].find(editable) || null;
      if (!el) return { problem: "notfield", focused: describe(hit) };
      const source = sourcesOf(el)[0];
      how = source ? { by: source.by, key: source.key } : { by: "selector", key: selectorFor(el) };
    } else if (${css}) {
      const asked = query(${css});
      const hit = asked.el;
      if (hit) {
        el = editable(hit)
          ? hit
          : editable(hit.control)
            ? hit.control
            : [...hit.querySelectorAll("input, textarea, select, [contenteditable]")].find(editable) || null;
        if (el) how = { by: "selector", key: ${css} };
      }
      if (!el) {
        const fields = [...document.querySelectorAll("input, textarea, select, [contenteditable]")].filter(
          (one) => editable(one) && visible(one) && !(one.parentElement && one.parentElement.isContentEditable),
        );
        const named = fields.map((one) => ({ one, sources: sourcesOf(one) }));
        const lower = (source) => source.name.toLowerCase();
        let source = null;
        let found = null;
        for (const exact of [true, false]) {
          for (const field of named) {
            source = field.sources.find((one) => (exact ? lower(one) === ${wanted} : lower(one).includes(${wanted})));
            if (source) {
              found = field;
              break;
            }
          }
          if (found) break;
        }
        if (!found || !source) return { fields: fields.map(describe).slice(0, 25) };
        el = found.one;
        how = { by: source.by, key: source.key };
      }
    } else {
      el = document.activeElement;
      if (el && el.tagName === "IFRAME") return { problem: "frame", focused: "" };
      if (!editable(el)) {
        return { problem: "unfocused", focused: el && el !== document.body ? describe(el) : "" };
      }
    }

    // Asked only whether it is there — a sign-in checking for its form — so nothing is touched.
    if (${onlyLook ? "true" : "false"}) return { there: true };
    // The editing host, not a paragraph inside it: selecting "all of it" means all of the editor.
    while (el.isContentEditable && el.parentElement && el.parentElement.isContentEditable) el = el.parentElement;
    intoView(el);
    el.focus({ preventScroll: true });
    const selection = getSelection();
    if (${css} || ${named}) {
      if (typeof el.select === "function") el.select();
      else if (el.isContentEditable) {
        const range = document.createRange();
        range.selectNodeContents(el);
        selection.removeAllRanges();
        selection.addRange(range);
      }
    } else if (el.isContentEditable && !(selection.rangeCount && el.contains(selection.anchorNode))) {
      const range = document.createRange();
      range.selectNodeContents(el);
      range.collapse(false);
      selection.removeAllRanges();
      selection.addRange(range);
    }
    const kind = el instanceof HTMLSelectElement ? "select" : el.isContentEditable ? "rich" : "text";
    const secret = el instanceof HTMLInputElement && el.type === "password";
    return { name: describe(el), kind, before: el.isContentEditable ? el.innerText : el.value, secret, ...how };
  })()`;
}

/**
 * After `insertText`: did anything arrive, and if not, put it there another way.
 *
 * The fallbacks are for a field `insertText` did not reach — an input the page swapped out on
 * focus, say. `execCommand("insertText")` first, because it still fires `input` with the right
 * `inputType`; the prototype's own `value` setter last, because that is the one React's value
 * tracking hooks into, where a plain `el.value =` would be reverted on the next render.
 *
 * `change` is dispatched for an input or a textarea because a real one fires it on blur, and a
 * good deal of validation listens for nothing else.
 */
export function typed(text: string, before: string, replace: boolean): string {
  const value = JSON.stringify(text);
  const was = JSON.stringify(before);
  return `(async () => {
    const el = document.activeElement;
    if (!el) return { landed: false, now: "" };
    const read = () => (el.isContentEditable ? el.innerText : el.value);
    // Unchanged is a miss — unless the field was being replaced with exactly what it held, which
    // is a success that looks like one. Typing it again there would leave it in the field twice.
    const arrived = () => !${value} || read() !== ${was} || (${replace} && read() === ${value});
    /* Waited for, briefly. \`insertText\` travels to the page on the input channel and this
     * script on another, and nothing orders the two: a check that ran first would see an empty
     * field, type the text again by the fallback, and then watch the first copy arrive. */
    for (let tries = 0; tries < 20 && !arrived(); tries += 1) {
      await new Promise((resolve) => setTimeout(resolve, 20));
    }
    let landed = arrived();
    if (!landed) {
      document.execCommand("insertText", false, ${value});
      landed = read() !== ${was};
    }
    if (!landed && (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)) {
      const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      const next = ${replace ? value : `${was} + ${value}`};
      if (setter) setter.call(el, next);
      else el.value = next;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      landed = read() !== ${was};
    }
    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
    return { landed, now: String(read()).slice(0, 200) };
  })()`;
}

/**
 * Choose an option in the focused `<select>`, by what it says or by its value.
 *
 * A select is a field somebody "types into" as far as the model is concerned — "put Canada in
 * Country" — and `insertText` does nothing to one. So it is chosen instead, through the
 * prototype's setter for the same React reason `typed` gives, and announced with `input` and
 * `change` the way a real choice is.
 */
export function chooseOption(text: string): string {
  const wanted = JSON.stringify(text.replace(/\s+/g, " ").trim().toLowerCase());
  return `(() => {
    const el = document.activeElement;
    if (!(el instanceof HTMLSelectElement)) return { chose: "", choices: [] };
    const options = [...el.options];
    const said = (one) => one.text.replace(/\\s+/g, " ").trim().toLowerCase();
    const pick =
      options.find((one) => said(one) === ${wanted} || one.value.toLowerCase() === ${wanted}) ||
      options.find((one) => said(one).includes(${wanted}));
    if (!pick) return { chose: "", choices: options.map((one) => one.text.trim()).slice(0, 40) };
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")?.set;
    if (setter) setter.call(el, pick.value);
    else el.value = pick.value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return { chose: pick.text.trim(), choices: [] };
  })()`;
}

/**
 * Is it on the page yet? For `wait`: text anywhere a person would read it, or an element a
 * selector finds that is actually drawn. Answers `"bad"` for a selector that does not parse, so
 * the caller can say so once rather than waiting out its whole timeout on a typo.
 */
export function seen(text: string, selector: string): string {
  const wanted = JSON.stringify(text.replace(/\s+/g, " ").trim().toLowerCase());
  const css = JSON.stringify(selector);
  return `(() => {
    if (${css}) {
      let el;
      try {
        el = document.querySelector(${css});
      } catch (_) {
        return "bad";
      }
      if (!el) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden";
    }
    const page = (document.body ? document.body.innerText : "").replace(/\\s+/g, " ").toLowerCase();
    return page.includes(${wanted});
  })()`;
}

/**
 * The keys a page may be sent, and what each one actually is.
 *
 * A closed table rather than a passthrough, because a page that checks `event.key` against a
 * name somebody guessed is a form that will not submit. These are the keys that *mean*
 * something; text goes through `type`.
 */
export const KEYS: Record<string, { key: string; code: string; keyCode: number }> = {
  Enter: { key: "Enter", code: "Enter", keyCode: 13 },
  Tab: { key: "Tab", code: "Tab", keyCode: 9 },
  Escape: { key: "Escape", code: "Escape", keyCode: 27 },
  Backspace: { key: "Backspace", code: "Backspace", keyCode: 8 },
  ArrowDown: { key: "ArrowDown", code: "ArrowDown", keyCode: 40 },
  ArrowUp: { key: "ArrowUp", code: "ArrowUp", keyCode: 38 },
};

/**
 * A key that means something — dispatched, and then **its default carried out**.
 *
 * A dispatched `KeyboardEvent` is `isTrusted: false`, and the browser performs no default action
 * for an untrusted key: Tab does not move focus, Backspace deletes nothing, Enter on a focused
 * button does not press it. The page's own handlers do see the event, so anything a page does
 * for itself still happens — but everything the *browser* would have done did not, and the
 * answer said the key had been pressed. So each default is done here explicitly, and only when
 * the page did not `preventDefault` it: a page that handles Enter itself has already done what it
 * meant to, and submitting on top of that would send the form twice.
 *
 * Rich editors get a `beforeinput` first, the event they are built to listen for, and the edit is
 * only made here if they did not take it.
 *
 * Answers with `did` — a few words on what happened — so the model can tell "focused Password"
 * from a key that reached the page and changed nothing.
 */
export function pressKey(named: { key: string; code: string; keyCode: number }): string {
  const key = JSON.stringify(named.key);
  const code = JSON.stringify(named.code);
  return `(() => {
    const el = document.activeElement || document.body;
    const describe = (one) =>
      (one.labels && one.labels[0] && one.labels[0].innerText.trim()) ||
      one.getAttribute("aria-label") ||
      one.getAttribute("placeholder") ||
      (one.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 40) ||
      one.tagName.toLowerCase();
    const shape = { key: ${key}, code: ${code}, keyCode: ${named.keyCode}, which: ${named.keyCode}, bubbles: true, cancelable: true, composed: true };
    const proceed = el.dispatchEvent(new KeyboardEvent("keydown", shape));
    if (proceed && ${key} === "Enter") el.dispatchEvent(new KeyboardEvent("keypress", { ...shape, charCode: 13 }));
    const textual = el instanceof HTMLTextAreaElement || (el instanceof HTMLInputElement && !["button", "submit", "reset", "checkbox", "radio", "file", "image", "hidden", "range", "color"].includes(el.type));
    const rich = el.isContentEditable;
    const edit = (inputType, command, argument) => {
      if (rich && !el.dispatchEvent(new InputEvent("beforeinput", { inputType, bubbles: true, cancelable: true, composed: true }))) return true;
      return document.execCommand(command, false, argument);
    };
    let did = "";
    if (!proceed) {
      did = "the page handled it";
    } else if (${key} === "Enter") {
      if (rich) did = edit("insertParagraph", "insertParagraph") ? "started a new line" : "";
      else if (el instanceof HTMLTextAreaElement) did = edit("insertLineBreak", "insertText", "\\n") ? "started a new line" : "";
      else if (textual && el.form) {
        el.form.requestSubmit();
        did = "submitted the form";
      } else if (el.matches("button, a[href], summary, [role=button], [role=link], input[type=submit], input[type=button], input[type=reset], input[type=image]")) {
        el.click();
        did = "pressed " + describe(el);
      }
    } else if (${key} === "Tab") {
      const tabbable = [...document.querySelectorAll("a[href], area[href], button, input, select, textarea, iframe, summary, [tabindex], [contenteditable]")].filter((one) => {
        if (one.tabIndex < 0 || one.disabled || (one instanceof HTMLInputElement && one.type === "hidden")) return false;
        const r = one.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && getComputedStyle(one).visibility !== "hidden";
      });
      // Positive tabindex first, in its own order; then everything else in document order.
      const ordered = [
        ...tabbable.filter((one) => one.tabIndex > 0).sort((a, b) => a.tabIndex - b.tabIndex),
        ...tabbable.filter((one) => one.tabIndex === 0),
      ];
      let at = ordered.indexOf(el);
      if (at < 0) at = ordered.findIndex((one) => el.compareDocumentPosition(one) & Node.DOCUMENT_POSITION_FOLLOWING) - 1;
      const next = ordered[at + 1] || ordered[0];
      if (next && next !== el) {
        next.focus();
        did = "moved focus to " + describe(next) + (ordered[at + 1] ? "" : " (back at the top)");
      }
    } else if (${key} === "Backspace") {
      if (textual || rich) did = edit("deleteContentBackward", "delete") ? "deleted" : "";
    } else if (${key} === "ArrowDown" || ${key} === "ArrowUp") {
      const step = ${key} === "ArrowDown" ? 1 : -1;
      if (el instanceof HTMLSelectElement) {
        const index = Math.max(0, Math.min(el.options.length - 1, el.selectedIndex + step));
        if (index !== el.selectedIndex) {
          el.selectedIndex = index;
          el.dispatchEvent(new Event("input", { bubbles: true }));
          el.dispatchEvent(new Event("change", { bubbles: true }));
          did = "chose " + el.options[index].text.trim();
        }
      } else if (rich) {
        getSelection().modify("move", step > 0 ? "forward" : "backward", "line");
        did = "moved the caret";
      } else if (!textual) {
        const before = scrollY;
        window.scrollBy({ top: 40 * step, behavior: "instant" });
        if (scrollY !== before) did = "scrolled";
      }
    }
    el.dispatchEvent(new KeyboardEvent("keyup", shape));
    return { did, on: el === document.body ? "" : describe(el) };
  })()`;
}

/**
 * What is under a point, as a click's answer names it — or null when nothing is.
 *
 * The half of `dispatchClick` that does not click: with input going through the DevTools
 * protocol as real, trusted events, the page is asked only what is there, so the answer can still
 * say what the click actually hit rather than what was aimed at.
 */
export function pointLabel(x: number, y: number): string {
  const at = `${Number(x) || 0}, ${Number(y) || 0}`;
  return `(() => {
    const el = document.elementFromPoint(${at});
    if (!el) return null;
    return (el.innerText || el.getAttribute("aria-label") || el.value || "").replace(/\\s+/g, " ").trim().slice(0, 60) || el.tagName.toLowerCase();
  })()`;
}

/**
 * The page's state as a key press can change it: what has focus, what is in it, where the caret
 * is, the address and the scroll. Taken either side of a trusted key so the answer can say what
 * the key did — the browser carries out a real key's default itself now, so there is nothing to
 * report from doing it by hand.
 */
export function keyState(): string {
  return `(() => {
    const el = document.activeElement || document.body;
    const describe = (one) =>
      (one.labels && one.labels[0] && one.labels[0].innerText.trim()) ||
      one.getAttribute("aria-label") ||
      one.getAttribute("placeholder") ||
      (one.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 40) ||
      one.tagName.toLowerCase();
    let value = "";
    if ("value" in el && typeof el.value === "string") value = el.value;
    else if (el.isContentEditable) value = el.innerText;
    let caret = -1;
    try { caret = typeof el.selectionStart === "number" ? el.selectionStart : -1; } catch {}
    return {
      focus: el === document.body ? "" : describe(el),
      value: value.slice(0, 2000),
      caret,
      url: location.href,
      scroll: Math.round(scrollY),
      checked: "checked" in el ? !!el.checked : null,
      selected: el instanceof HTMLSelectElement ? (el.options[el.selectedIndex] || {}).text || "" : null,
    };
  })()`;
}

/**
 * Draw each listed element's ref on the page, for one picture: a box round it and its `e12` at
 * its corner — the "set-of-marks" picture vision models are best at naming things in. Drawn in a
 * layer of its own that takes no clicks, removed by `unlabelRefs` straight after the capture.
 */
export function labelRefs(): string {
  return `(() => {
    const held = window.__kithRefs;
    if (!held) return 0;
    document.getElementById("__kith-labels")?.remove();
    const layer = document.createElement("div");
    layer.id = "__kith-labels";
    layer.setAttribute("style", "position:fixed;inset:0;z-index:2147483647;pointer-events:none;");
    let drawn = 0;
    for (const [ref, known] of held.refs) {
      const el = known.el.deref();
      if (!el || !el.isConnected) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) continue;
      const box = document.createElement("div");
      box.setAttribute("style", "position:fixed;box-sizing:border-box;border:2px solid #ff2d55;border-radius:3px;left:" + r.left + "px;top:" + r.top + "px;width:" + r.width + "px;height:" + r.height + "px;");
      const tag = document.createElement("div");
      tag.textContent = ref;
      tag.setAttribute("style", "position:fixed;left:" + Math.max(0, r.left) + "px;top:" + Math.max(0, r.top - 14) + "px;font:bold 11px/14px -apple-system,system-ui,sans-serif;color:#fff;background:#ff2d55;padding:0 3px;border-radius:3px;");
      layer.append(box, tag);
      drawn += 1;
    }
    document.documentElement.append(layer);
    return drawn;
  })()`;
}

export function unlabelRefs(): string {
  return `document.getElementById("__kith-labels")?.remove()`;
}

/**
 * An accessibility check of the page as it stands: the WCAG 2.2 AA failures that matter most and
 * can be decided from the page itself — names, contrast, structure, target size. Not axe (that is
 * a download); the same rules for the cases they share, each issue naming the element by its ref
 * when the element list gave it one, so the fix can be clicked to.
 */
export function a11yAudit(): string {
  return `(() => {
    const held = window.__kithRefs;
    const refOf = (el) => (held && held.of.get(el)) || "";
    const squash = (s) => String(s || "").replace(/\\s+/g, " ").trim();
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      if (r.width === 0 && r.height === 0) return false;
      const cs = getComputedStyle(el);
      return cs.visibility !== "hidden" && cs.display !== "none" && Number(cs.opacity) > 0.01;
    };
    const nameOf = (el) => {
      const by = el.getAttribute("aria-labelledby");
      if (by) { const t = by.split(/\\s+/).map((id) => document.getElementById(id)).filter(Boolean).map((n) => n.innerText).join(" "); if (squash(t)) return squash(t); }
      if (squash(el.getAttribute("aria-label"))) return squash(el.getAttribute("aria-label"));
      if (el.labels && el.labels.length) { const t = [...el.labels].map((l) => l.innerText).join(" "); if (squash(t)) return squash(t); }
      if (el.tagName === "IMG" || el.tagName === "AREA" || (el.tagName === "INPUT" && el.type === "image")) return squash(el.getAttribute("alt"));
      if (el.tagName === "INPUT" && ["submit", "button", "reset"].includes(el.type)) return squash(el.value);
      const inner = squash(el.innerText) || squash([...el.querySelectorAll("img[alt], svg title")].map((n) => n.getAttribute ? (n.getAttribute("alt") || n.textContent) : n.textContent).join(" "));
      return inner || squash(el.getAttribute("title"));
    };
    const describe = (el) => {
      const ref = refOf(el);
      const tag = el.tagName.toLowerCase();
      const text = squash(el.innerText || el.getAttribute("aria-label") || el.getAttribute("alt") || el.getAttribute("placeholder") || el.getAttribute("name") || el.id || "").slice(0, 40);
      return (ref ? ref + " " : "") + tag + (text ? ' "' + text + '"' : el.className && typeof el.className === "string" ? "." + el.className.split(/\\s+/)[0] : "");
    };
    const issues = [];
    const add = (rule, el, said) => issues.push({ rule, what: el ? describe(el) : "the page", said });

    // The page itself.
    if (!squash(document.documentElement.getAttribute("lang"))) add("lang", null, "<html> has no lang, so screen readers guess the language");
    if (!squash(document.title)) add("title", null, "the page has no <title>");
    if (!document.querySelector("main, [role=main]")) add("landmark", null, "no <main> landmark to skip to");
    let last = 0;
    for (const h of document.querySelectorAll("h1, h2, h3, h4, h5, h6")) {
      if (!visible(h)) continue;
      const level = Number(h.tagName[1]);
      if (last && level > last + 1) add("headings", h, "h" + last + " is followed by h" + level + " — a level skipped");
      last = level;
    }
    const ids = new Map();
    for (const el of document.querySelectorAll("[id]")) ids.set(el.id, (ids.get(el.id) || 0) + 1);
    for (const [id, n] of ids) if (n > 1 && id) add("duplicate-id", null, 'id "' + id + '" is used ' + n + " times");

    // Things with no name.
    for (const img of document.querySelectorAll("img")) {
      if (!visible(img) || img.getAttribute("role") === "presentation" || img.getAttribute("aria-hidden") === "true") continue;
      if (!img.hasAttribute("alt")) add("image-alt", img, "an image with no alt text (alt=\\"\\" if it is decoration)");
    }
    const controls = document.querySelectorAll("button, a[href], [role=button], [role=link], input:not([type=hidden]), select, textarea, [role=checkbox], [role=switch], [role=tab], [role=menuitem]");
    const small = [];
    for (const el of controls) {
      if (!visible(el)) continue;
      const name = nameOf(el);
      const field = /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) && !["submit", "button", "reset", "image"].includes(el.type);
      if (!name) {
        if (field && squash(el.getAttribute("placeholder"))) add("label", el, "a field labelled only by its placeholder, which disappears as you type");
        else add(field ? "label" : "name", el, field ? "a field with no label" : "a control with no accessible name — a screen reader says only its role");
      }
      if (el.getAttribute("aria-hidden") === "true" || el.closest("[aria-hidden=true]")) add("aria-hidden", el, "focusable but hidden from screen readers");
      if (el.tabIndex > 0) add("tabindex", el, "tabindex=" + el.tabIndex + " jumps the tab order");
      const r = el.getBoundingClientRect();
      if (!field && el.tagName !== "A" && (r.width < 24 || r.height < 24) && r.width > 0) small.push([el, r]);
    }
    // WCAG 2.5.8: under 24×24px fails only when a 24px circle centred on it reaches another target —
    // a slim button with room around it passes.
    const targets = [...controls].filter(visible).map((el) => [el, el.getBoundingClientRect()]);
    for (const [el, r] of small) {
      const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      const crowded = targets.some(([other, o]) => {
        if (other === el || other.contains(el) || el.contains(other)) return false;
        const dx = Math.max(o.left - cx, 0, cx - o.right), dy = Math.max(o.top - cy, 0, cy - o.bottom);
        return Math.hypot(dx, dy) < 12;
      });
      if (crowded) add("target-size", el, Math.round(r.width) + "×" + Math.round(r.height) + "px and crowded — under 24×24px with another target within reach");
    }

    // Contrast of text against what is actually behind it.
    const rgba = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null; const p = m[1].split(/[,\\s/]+/).filter(Boolean).map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
    const lum = ({ r, g, b }) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
    const behind = (el) => {
      let layers = [];
      for (let n = el; n; n = n.parentElement) {
        const cs = getComputedStyle(n);
        if (cs.backgroundImage && cs.backgroundImage !== "none") return null; // a picture or gradient: cannot be judged here
        const c = rgba(cs.backgroundColor);
        if (c && c.a > 0) { layers.push(c); if (c.a >= 1) break; }
      }
      let base = { r: 255, g: 255, b: 255 };
      for (const c of layers.reverse()) base = { r: c.r * c.a + base.r * (1 - c.a), g: c.g * c.a + base.g * (1 - c.a), b: c.b * c.a + base.b * (1 - c.a) };
      return base;
    };
    const seenText = new Set();
    let checked = 0;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node && checked < 600; node = walker.nextNode()) {
      const el = node.parentElement;
      if (!el || seenText.has(el) || !squash(node.textContent) || !visible(el)) continue;
      seenText.add(el);
      checked += 1;
      const cs = getComputedStyle(el);
      const fg = rgba(cs.color);
      const bg = behind(el);
      if (!fg || !bg) continue;
      const fore = { r: fg.r * fg.a + bg.r * (1 - fg.a), g: fg.g * fg.a + bg.g * (1 - fg.a), b: fg.b * fg.a + bg.b * (1 - fg.a) };
      const [hi, lo] = [lum(fore), lum(bg)].sort((a, b) => b - a);
      const ratio = (hi + 0.05) / (lo + 0.05);
      const size = parseFloat(cs.fontSize);
      const large = size >= 24 || (size >= 18.66 && Number(cs.fontWeight) >= 700);
      const needs = large ? 3 : 4.5;
      if (ratio < needs) add("contrast", el, ratio.toFixed(2) + ":1, needs " + needs + ":1");
    }
    return { issues: issues.slice(0, 200), total: issues.length, checkedText: checked };
  })()`;
}

/**
 * Scroll whatever actually scrolls.
 *
 * `window.scrollBy` alone did nothing on the pages people most want scrolled: an app whose
 * document is exactly the height of the window and whose content scrolls in a panel inside it
 * — a mail client, a dashboard, a chat. So the window is used when the document is taller than
 * the viewport, and otherwise the scrollable element under the middle of the viewport, and
 * failing that the largest one on the page.
 *
 * Answers with how far it actually moved, so reaching the bottom is a `0` rather than a scroll
 * that claims to have happened.
 */
export function scrollPage(by: number): string {
  const distance = Number(by) || 0;
  return `(() => {
    const scrolls = (el) =>
      el.scrollHeight > el.clientHeight + 1 && /(auto|scroll|overlay)/.test(getComputedStyle(el).overflowY);
    const root = document.scrollingElement || document.documentElement;
    // Taller than the window *and* allowed to scroll: an app shell sets \`overflow: hidden\` on the
    // body precisely so that the panel inside it is the thing that scrolls.
    const shut = /hidden|clip/.test(getComputedStyle(document.body).overflowY + getComputedStyle(root).overflowY);
    if (root.scrollHeight > innerHeight + 1 && !shut) {
      const before = scrollY;
      window.scrollBy({ top: ${distance}, behavior: "instant" });
      return { moved: Math.round(scrollY - before), where: "page" };
    }
    let el = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
    while (el && !scrolls(el)) el = el.parentElement;
    if (!el) {
      let area = 0;
      for (const one of document.querySelectorAll("body *")) {
        if (one.scrollHeight <= one.clientHeight + 1 || !scrolls(one)) continue;
        const r = one.getBoundingClientRect();
        if (r.width * r.height > area) {
          area = r.width * r.height;
          el = one;
        }
      }
    }
    if (!el) return { moved: 0, where: "" };
    const before = el.scrollTop;
    el.scrollBy({ top: ${distance}, behavior: "instant" });
    const where = (el.getAttribute("aria-label") || el.id || el.tagName.toLowerCase());
    return { moved: Math.round(el.scrollTop - before), where };
  })()`;
}

/**
 * The inspector, as a script the page runs.
 *
 * Everything drawn is `pointer-events: none` and `position: fixed`, so it never changes what is
 * under the pointer and never contributes to the page's own layout — an overlay that reflows the
 * thing you are trying to measure would be the one unforgivable version of this.
 *
 * **Every half of a click is swallowed, not just the click.** Picking the "Delete account"
 * button must never also press it, and the capture used to stop only `click` — so anything that
 * acts on `pointerdown` or `mousedown` (a menu trigger, a drag handle, half the custom buttons on
 * the web) went off while it was being pointed at. Frames get `pointer-events: none` for the
 * same reason: a click over an iframe lands in the iframe's own document, where no listener of
 * this one can stop it, so the frame is made transparent to the pointer and its container is
 * what gets picked.
 *
 * `window.__kithPick` is the handle the outside world has on it: starting a second pick stops
 * the first, and `unpick` uses it when the pane goes away. A picker with no way to be stopped
 * from outside is an outline following the pointer on a page nobody is picking from.
 */
export function picker(): string {
  return `(() => {
    ${SELECTOR_FOR}
    if (window.__kithPick) window.__kithPick.stop(null);
    return new Promise((resolve) => {
      const chrome = [];
      const make = (css) => {
        const el = document.createElement("div");
        el.style.cssText = "position:fixed;z-index:2147483647;pointer-events:none;" + css;
        document.documentElement.appendChild(el);
        chrome.push(el);
        return el;
      };
      const frames = document.createElement("style");
      frames.textContent = "iframe, embed, object { pointer-events: none !important; }";
      document.documentElement.appendChild(frames);
      chrome.push(frames);
      const outline = make(
        "border:2px solid #4c8dff;background:rgba(76,141,255,0.13);border-radius:3px;box-shadow:0 0 0 1px rgba(0,0,0,0.28);left:0;top:0;width:0;height:0",
      );
      const tip = make(
        "font:11px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;background:#11161f;color:#e9eef7;padding:2px 7px;border-radius:5px;white-space:nowrap;max-width:70vw;overflow:hidden;text-overflow:ellipsis;left:0;top:0;opacity:0",
      );
      const hint = make(
        "left:50%;bottom:18px;transform:translateX(-50%);font:12px/1.6 system-ui,-apple-system,sans-serif;background:#11161f;color:#e9eef7;padding:6px 13px;border-radius:999px;opacity:.95",
      );
      hint.textContent = "Click a component to send it to the chat  ·  Esc to cancel";

      let at = null;
      const draw = (el) => {
        at = el;
        if (!el || !el.getBoundingClientRect) { outline.style.width = "0"; tip.style.opacity = "0"; return; }
        const r = el.getBoundingClientRect();
        outline.style.left = r.left + "px";
        outline.style.top = r.top + "px";
        outline.style.width = Math.max(0, r.width - 4) + "px";
        outline.style.height = Math.max(0, r.height - 4) + "px";
        tip.textContent = (selectorFor(el) || el.tagName.toLowerCase()) +
          "  " + Math.round(r.width) + "×" + Math.round(r.height);
        tip.style.opacity = "1";
        // Above the element, or below it when it is against the top of the window.
        tip.style.left = Math.max(4, Math.min(r.left, window.innerWidth - 240)) + "px";
        tip.style.top = (r.top > 24 ? r.top - 22 : Math.min(r.bottom + 6, window.innerHeight - 24)) + "px";
      };

      /* What is under the pointer — counting frames, which the pointer can no longer see. A frame
       * under the point is the answer unless something drawn over it is: its own container
       * containing it is not "over" it. */
      const under = (x, y) => {
        const hit = document.elementFromPoint(x, y);
        const frames = [...document.querySelectorAll("iframe, embed, object")].filter((one) => {
          const r = one.getBoundingClientRect();
          return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
        });
        const frame = frames[frames.length - 1];
        return frame && (!hit || hit.contains(frame)) ? frame : hit;
      };

      let last = { x: -1, y: -1 };
      const onMove = (event) => {
        last = { x: event.clientX, y: event.clientY };
        draw(under(event.clientX, event.clientY));
      };
      const onScroll = () => {
        if (last.x >= 0) draw(under(last.x, last.y));
      };
      const onKey = (event) => {
        if (event.key === "Escape") { event.preventDefault(); stop(null); }
      };
      // Three ways, in the capture phase, on every event a click is made of.
      const swallow = (event) => {
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
      };
      const SWALLOWED = ["pointerdown", "mousedown", "pointerup", "mouseup", "auxclick", "dblclick", "contextmenu"];
      const onClick = (event) => {
        swallow(event);
        const el = at || under(event.clientX, event.clientY);
        if (!el || !el.getBoundingClientRect) return stop(null);
        const r = el.getBoundingClientRect();
        stop({
          x: Math.round(r.left),
          y: Math.round(r.top),
          width: Math.round(r.width),
          height: Math.round(r.height),
          selector: selectorFor(el),
          label: labelFor(el),
          tag: el.tagName.toLowerCase(),
        });
      };

      let done = false;
      function stop(answer) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        window.removeEventListener("mousemove", onMove, true);
        window.removeEventListener("scroll", onScroll, true);
        window.removeEventListener("keydown", onKey, true);
        window.removeEventListener("click", onClick, true);
        for (const type of SWALLOWED) window.removeEventListener(type, swallow, true);
        for (const el of chrome) el.remove();
        if (window.__kithPick && window.__kithPick.stop === stop) delete window.__kithPick;
        /* The outline has to be off the page before the capture is taken, and removing an
         * element does not repaint before this promise's continuation runs in the main process.
         * One frame is the difference between a picture of a component and a picture of a blue
         * rectangle.
         *
         * The timer beside it is not belt and braces. A hidden view produces no frames at all,
         * so if the tab is switched away from mid-pick the callbacks never run — and the promise
         * this resolves is one the main process is awaiting, which would hang the call for ever
         * rather than answering "cancelled". */
        let settled = false;
        const answered = () => {
          if (settled) return;
          settled = true;
          resolve(answer);
        };
        requestAnimationFrame(() => requestAnimationFrame(answered));
        setTimeout(answered, 120);
      }

      // A picker nobody finishes is an overlay on a page somebody walked away from.
      const timer = setTimeout(() => stop(null), 60000);
      window.__kithPick = { stop };
      window.addEventListener("mousemove", onMove, true);
      window.addEventListener("scroll", onScroll, true);
      window.addEventListener("keydown", onKey, true);
      window.addEventListener("click", onClick, true);
      for (const type of SWALLOWED) window.addEventListener(type, swallow, true);
    });
  })()`;
}

/**
 * Hold the page still for a picture that is compared with another: what ends is put just before its end,
 * what goes round for ever at its start. Answers with where the ignored parts are, once it is still.
 */
export function holdStill(ignore: readonly string[]): string {
  return `(() => {
    const held = (globalThis[Symbol.for("kith.still")] ||= []);
    for (const one of document.getAnimations()) {
      try {
        if (one.playState !== "running" && !held.some(([known]) => known === one)) continue;
        const { endTime } = one.effect.getComputedTiming();
        if (!held.some(([known]) => known === one)) held.push([one, one.currentTime]);
        // Paused a hair before its end, not at it: there the page is told that it ended, and acts on it.
        one.pause();
        one.currentTime = endTime === Infinity ? 0 : Math.max(0, endTime - 0.01);
      } catch {}
    }
    const boxes = [], missing = [];
    for (const selector of ${JSON.stringify(ignore)}) {
      let found;
      try { found = document.querySelectorAll(selector); } catch { return { boxes, missing, invalid: selector }; }
      if (!found.length) missing.push(selector);
      for (const one of found) {
        const at = one.getBoundingClientRect();
        if (at.width && at.height) boxes.push({ x: at.x, y: at.y, width: at.width, height: at.height });
      }
    }
    return { boxes, missing, invalid: "" };
  })()`;
}

/** Everything `holdStill` stopped, going again from where it was. */
export function letMove(): string {
  return `(() => {
    const key = Symbol.for("kith.still");
    for (const [one, at] of globalThis[key] || []) {
      try { one.currentTime = at; one.play(); } catch {}
    }
    delete globalThis[key];
  })()`;
}

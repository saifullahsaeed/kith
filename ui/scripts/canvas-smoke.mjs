/**
 * The sealed canvas frame in real Chromium: what jsdom and Flask's test client can't show.
 *
 * jsdom enforces no content policy, has no sandbox and no opaque origin, and the test client has
 * no Vite proxy in front of it. So the frame's policy (`seal.canvas_policy`), its sandbox, the
 * no-eval compile of a component's logic, the bridge's reports, and the server's refusal of
 * cross-site `/api` requests are only proven here. One line per check, PASS or FAIL; it exits 1
 * if any check failed.
 *
 * It starts nothing. It needs:
 *
 *   KITH_SMOKE_URL       a scratch Kith server, e.g. http://127.0.0.1:8741
 *   KITH_SMOKE_TOKEN     that server's token (<KITH_DATA_DIR>/api.token); never printed
 *   KITH_SMOKE_SLUG      the seeded canvas (default `smoke`)
 *   KITH_SMOKE_VITE_URL  optional: a Vite dev server from this ui/ whose proxy points at
 *                        KITH_SMOKE_URL and reads the same KITH_DATA_DIR. Its checks are skipped,
 *                        with a note, when unset.
 *
 * Everything in scratch folders under $S, never the real data folder. Build the runtime
 * (`npm run build:runtime`), then seed. The canvas is made before its files are written, so its
 * folder is `smoke` (a folder already there with no index would push it to `smoke-2`):
 *
 *   cd server && export KITH_DATA_DIR=$S/data KITH_WORKSPACE=$S/workspace
 *   .venv/bin/python -c "from kith.services import canvases; canvases.open_or_create('smoke')"
 *   (cd ../ui && node scripts/canvas-smoke.mjs --write-fixtures $S/workspace/canvases/smoke)
 *   .venv/bin/python -c "from kith.services import canvases, canvas_layout as L
 *   c = canvases.load('smoke')
 *   canvases.update('smoke', lambda i: L.add(i, [{'file': 'Home.dc.html'}, {'file': 'Card.dc.html'},
 *       {'file': 'Fill.html', 'fill': True}, {'file': 'Broken.dc.html'}, {'file': 'Tall.dc.html', 'fill': True},
 *       {'file': 'Twice.html', 'fill': True}, {'file': 'Plain.html', 'fill': True}, {'file': 'Late.html', 'fill': True},
 *       {'file': 'TwiceAnim.html', 'fill': True}, {'file': 'TallRaf.html', 'fill': True}, {'file': 'TallCss.html', 'fill': True}],
 *       c.folder)[0])"
 *
 * `late.svg` is never written: the smoke answers it itself, late (see h9).
 *
 * Serve it with Werkzeug, as `./run dev` does (waitress drops the X-Forwarded-* the Vite leg needs),
 * and, for the Vite leg, a dev server from ui/ pointed at it:
 *
 *   KITH_DC_RUNTIME=$PWD/../ui/dist-dc KITH_NO_BACKGROUND=1 .venv/bin/python -c \
 *     "import app; app.app.run(host='127.0.0.1', port=8741, threaded=True)"
 *   cd ui && KITH_API_TARGET=http://127.0.0.1:8741 KITH_DATA_DIR=$S/data npx vite --port 8742 --strictPort
 *
 * Then, from `ui/` (Playwright is this package's dev dependency):
 *
 *   KITH_SMOKE_URL=http://127.0.0.1:8741 KITH_SMOKE_TOKEN="$(cat $S/data/api.token)" \
 *     KITH_SMOKE_VITE_URL=http://127.0.0.1:8742 node scripts/canvas-smoke.mjs
 */

import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

// ------------------------------------------------------------------------------- the fixtures

const FIXTURES = {
  // A hole, an `sc-for`, a `dc-import`, an onClick that changes state, a stylesheet beside it,
  // and two links the bridge must catch.
  "Home.dc.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Home</title>
<link rel="stylesheet" href="./shared.css">
<script src="./support.js"></script>
</head>
<body>
<x-dc>
  <h1 id="hole">{{greeting}}</h1>
  <ul id="rows"><sc-for list="{{rows}}" as="row"><li class="row">{{row.name}}</li></sc-for></ul>
  <section id="card"><dc-import name="Card" label="from home"></dc-import></section>
  <button id="btn" type="button" onClick="{{bump}}">{{label}}</button>
  <p id="styled" class="styled">Styled by shared.css</p>
  <p><a id="rel" href="./Other.html">another page</a> <a id="ext" href="https://example.invalid/away">elsewhere</a></p>
</x-dc>
<script type="text/x-dc" data-dc-script>
class Component extends DCLogic {
  state = { n: 0 };
  renderVals() {
    return {
      greeting: "Hello from a hole",
      rows: [{ name: "one" }, { name: "two" }, { name: "three" }],
      label: "Clicked " + this.state.n,
      bump: () => this.setState({ n: this.state.n + 1 }),
    };
  }
}
</script>
</body>
</html>
`,
  "Card.dc.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Card</title>
<script src="./support.js"></script>
</head>
<body>
<x-dc>
  <div class="card"><h2 id="card-title">Card says hi</h2><p id="card-label">{{shout}}</p></div>
</x-dc>
<script type="text/x-dc" data-dc-script>
class Component extends DCLogic {
  renderVals() { return { shout: String(this.props.label).toUpperCase() }; }
}
</script>
</body>
</html>
`,
  "shared.css": `.styled { color: rgb(12, 34, 56); }
`,
  "data.json": `{"smoke": true, "rows": 3}
`,
  // A page frame: min-height 100vh, content shorter than the frame, and a block the page itself
  // can hide. It ends in a <p> with a bottom margin inside a plain <div>, so the margin collapses
  // out through the <div> (as through a .dc.html page's root). Natural height 100 + 400 + 20 + 40 = 560.
  "Fill.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Fill</title>
<style>
  html, body { margin: 0; padding: 0; }
  body { min-height: 100vh; font: 16px/20px sans-serif; }
  #top { height: 100px; }
  #block { height: 400px; background: #ddd; }
  #last { margin: 0 0 40px; }
</style>
</head>
<body>
<div id="top"><button id="toggle" type="button">toggle the block</button></div>
<div id="block">a block that comes and goes</div>
<div><p id="last">The page ends in a paragraph with a bottom margin.</p></div>
<script>
  document.getElementById("toggle").addEventListener("click", function () {
    var block = document.getElementById("block");
    block.style.display = block.style.display === "none" ? "" : "none";
  });
</script>
</body>
</html>
`,
  // Logic that does not parse, under a template with no holes: one script error, and it draws.
  "Broken.dc.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Broken</title>
<script src="./support.js"></script>
</head>
<body>
<x-dc>
  <h1 id="still">Still drawn</h1>
  <p>The logic below does not parse; the template draws anyway.</p>
</x-dc>
<script type="text/x-dc" data-dc-script>
class Component extends DCLogic {
  renderVals() { return { a: 1;; }; }
}
</script>
</body>
</html>
`,
  // A plain page: nothing in it depends on the viewport, so following it resizes no element.
  "Plain.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Plain</title>
<style>html, body { margin: 0; padding: 0; } #a { height: 500px; background: #eef; }</style>
</head>
<body>
<div id="a">five hundred pixels</div>
</body>
</html>
`,
  // Six images with no size of their own, each 100px tall once it loads. The smoke delays each one
  // (a route on late.svg), so they land at random while the canvas is following the page.
  "Late.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Late</title>
<style>html, body { margin: 0; padding: 0; } h1 { margin: 0; height: 60px; } img { display: block; }</style>
</head>
<body>
<h1>Late images</h1>
<img src="./late.svg?i=0" alt=""><img src="./late.svg?i=1" alt=""><img src="./late.svg?i=2" alt="">
<img src="./late.svg?i=3" alt=""><img src="./late.svg?i=4" alt=""><img src="./late.svg?i=5" alt="">
</body>
</html>
`,
  // Two sections a viewport tall each: twice the frame, whatever the frame. Followed, every report
  // doubles it; the guard must hold it at the first.
  "Twice.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Twice</title>
<style>
  html, body { margin: 0; padding: 0; }
  section { min-height: 100vh; }
</style>
</head>
<body>
<section style="background: #eef">one viewport</section>
<section style="background: #efe">and another</section>
</body>
</html>
`,
  // Twice.html with a CSS height animation below it: bound to its viewport, and never still.
  "TwiceAnim.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Twice, animated</title>
<style>
  html, body { margin: 0; padding: 0; }
  section { min-height: 100vh; }
  #anim { background: #cfc; animation: swing 0.6s infinite alternate linear; }
  @keyframes swing { from { height: 0; } to { height: 120px; } }
</style>
</head>
<body>
<section style="background: #eef">one viewport</section>
<section style="background: #efe">and another</section>
<div id="anim"></div>
</body>
</html>
`,
  // A screen exactly one viewport tall, with a CSS height animation below it (0 to 60px and back).
  "TallCss.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Tall, CSS-animated</title>
<style>
  html, body { margin: 0; padding: 0; }
  #anim { background: #cfc; animation: swing 0.4s infinite alternate linear; }
  @keyframes swing { from { height: 0; } to { height: 60px; } }
</style>
</head>
<body>
<div style="min-height: 100vh">one screen</div>
<div id="anim"></div>
</body>
</html>
`,
  // A screen one viewport tall under the body's margin, with a block whose height a script changes
  // every frame (requestAnimationFrame), 0 to 120px and back each second: bound, and never still.
  // A triangle, not a sine: a sine's flat top gives two frames alike, and a follow can land there.
  "TallRaf.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Tall, animated</title>
<style>#anim { background: #fcc; }</style>
</head>
<body>
<div style="min-height: 100vh"><h1>One screen</h1></div>
<div id="anim"></div>
<script>
  const anim = document.getElementById("anim");
  const start = performance.now();
  const step = (now) => {
    const phase = ((now - start) % 1000) / 500;
    anim.style.height = Math.round(120 * (phase < 1 ? phase : 2 - phase)) + "px";
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
</script>
</body>
</html>
`,
  // A screen whose height follows the frame's: a root with min-height 100vh, under the body's
  // default 8px margin, so its content is always the frame's height + 16. No height is right for
  // a frame sized to its content; the frame must still come to rest, near the board's own height.
  "Tall.dc.html": `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Tall</title>
<script src="./support.js"></script>
</head>
<body>
<x-dc>
  <div id="screen" style="min-height: 100vh; background: #eef"><h1>A screen that fills its viewport</h1></div>
</x-dc>
</body>
</html>
`,
};

const argv = process.argv.slice(2);
if (argv[0] === "--write-fixtures") {
  const folder = argv[1];
  if (!folder || !path.isAbsolute(folder)) {
    console.error("--write-fixtures needs the canvas folder, as an absolute path");
    process.exit(2);
  }
  await mkdir(folder, { recursive: true });
  for (const [name, text] of Object.entries(FIXTURES)) await writeFile(path.join(folder, name), text);
  console.log(`wrote ${Object.keys(FIXTURES).join(", ")} to ${folder}`);
  process.exit(0);
}

// ------------------------------------------------------------------------------- the run

const SERVER = (process.env.KITH_SMOKE_URL ?? "").replace(/\/+$/, "");
const TOKEN = (process.env.KITH_SMOKE_TOKEN ?? "").trim();
const SLUG = process.env.KITH_SMOKE_SLUG || "smoke";
const VITE = (process.env.KITH_SMOKE_VITE_URL ?? "").replace(/\/+$/, "");
if (!SERVER || !TOKEN) {
  console.error("Set KITH_SMOKE_URL and KITH_SMOKE_TOKEN (and seed the canvas first; see the header).");
  process.exit(2);
}

/** What the browser prints when the policy refuses something. */
const POLICY_LINE = /Content Security Policy|Refused/i;

const results = [];
function record(id, ok, detail) {
  results.push({ id, ok });
  console.log(`${ok ? "PASS" : "FAIL"} ${id}: ${detail}`);
}
/** Runs one check; a throw is that check's failure, not the run's. */
async function check(id, body) {
  try {
    const [ok, detail] = await body();
    record(id, ok, detail);
  } catch (error) {
    record(id, false, `threw: ${String(error?.message ?? error).split("\n")[0]}`);
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(what, probe, timeout = 10_000) {
  const end = Date.now() + timeout;
  let last;
  while (Date.now() < end) {
    try {
      last = await probe();
      if (last) return last;
    } catch (error) {
      last = error;
    }
    await sleep(50);
  }
  throw new Error(`timed out waiting for ${what}${last instanceof Error ? ` (${last.message.split("\n")[0]})` : ""}`);
}

/** The ticket, asked for the way the window asks: an authenticated POST. */
async function ticket() {
  const response = await fetch(`${SERVER}/api/canvas/ticket`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Kith-Token": TOKEN },
    body: JSON.stringify({ slug: SLUG }),
  });
  if (!response.ok) throw new Error(`POST /api/canvas/ticket answered ${response.status}: ${await response.text()}`);
  return response.json();
}

/**
 * A parent page holding sealed frames, collecting every message they post, tagged with the
 * iframe that sent it. A frame in `follow` is sized to its last `size` report, as the canvas
 * sizes a page frame; `window.__follow` can be changed mid-run. Before it follows a frame it tells
 * it so (`{type: "mode", follow: true}`, as `protocol.sendMode` does), on the frame's first message,
 * and holds sizes back a moment so the mode lands before the frame is resized. When it stops
 * holding it applies the latest size, never the one the first message carried. `apply` says when
 * it applies a size after that: at once ("sync"), on its next frame ("raf"), or a number of ms
 * later; a late apply takes the latest size then. Like the canvas, it caps a frame at 6000px.
 */
function parentPage(frames, apply = "sync") {
  const tags = frames
    .map(
      (f) =>
        `<iframe id="${f.id}" sandbox="allow-scripts" src="${f.src}" style="display:block;border:0;width:${f.w}px;height:${f.h}px"></iframe>`,
    )
    .join("\n");
  const follow = frames.filter((f) => f.follow).map((f) => f.id);
  return `<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0">
<script>
  window.__msgs = [];
  window.__follow = new Set(${JSON.stringify(follow)});
  const told = new Set();
  const holding = new Set();
  const latest = {};
  const due = new Set();
  const WHEN = ${JSON.stringify(apply)};
  window.__applies = {};
  const apply = (frame) => {
    if (!window.__follow.has(frame.id) || latest[frame.id] === undefined) return;
    frame.style.height = Math.min(6000, latest[frame.id]) + "px";
    window.__applies[frame.id] = (window.__applies[frame.id] || 0) + 1;
  };
  const later = (frame) => {
    if (WHEN === "sync") return apply(frame);
    if (due.has(frame.id)) return;
    due.add(frame.id);
    const go = () => {
      due.delete(frame.id);
      apply(frame);
    };
    if (WHEN === "raf") requestAnimationFrame(go);
    else setTimeout(go, WHEN);
  };
  addEventListener("message", (event) => {
    const frame = Array.from(document.querySelectorAll("iframe")).find((f) => f.contentWindow === event.source);
    const id = frame ? frame.id : null;
    window.__msgs.push({ id, data: event.data, at: Math.round(performance.now()) });
    const data = event.data;
    if (!frame || !window.__follow.has(id)) return;
    if (data && data.dc === 1 && data.type === "size") latest[id] = data.height;
    if (told.has(id)) {
      if (!holding.has(id)) later(frame);
      return;
    }
    told.add(id);
    holding.add(id);
    frame.contentWindow.postMessage({ dc: 1, type: "mode", follow: true }, "*");
    setTimeout(() => {
      holding.delete(id);
      apply(frame);
    }, 50);
  });
</script>
${tags}
</body></html>`;
}

/**
 * Opens a parent page on `origin`, as the window lives on the origin its frames come from (the
 * server's own in the app, Vite's in dev). Not `about:blank`: Chromium's Local Network Access
 * refuses a frame from loopback inside a page with no address space of its own, so nothing would
 * load at all. The JSON at `/api/health` is replaced wholesale; only its origin is kept.
 */
async function openParent(page, origin, frames, apply = "sync") {
  await page.goto(`${origin}/api/health`);
  await page.setContent(parentPage(frames, apply));
}

/** Console lines, page errors and requests of one page, each stamped with the phase it came in. */
function watch(page, log) {
  page.on("console", (message) =>
    log.console.push({ phase: log.phase, type: message.type(), text: message.text(), url: message.location()?.url ?? "" }),
  );
  page.on("pageerror", (error) => log.console.push({ phase: log.phase, type: "pageerror", text: error.message }));
  page.on("request", (request) => log.requests.push({ phase: log.phase, url: request.url(), nav: request.isNavigationRequest() }));
}

const messages = (page) => page.evaluate(() => window.__msgs);
const fromFrame = async (page, id, type) =>
  (await messages(page)).filter((m) => m.id === id && m.data && m.data.dc === 1 && (!type || m.data.type === type)).map((m) => m.data);

async function frameOf(page, id) {
  const handle = await page.$(`#${id}`);
  return until(`the #${id} frame`, () => handle.contentFrame());
}

/** Waits for `support.js` to install `__dc` and finish its first draw. */
const drawn = (frame) =>
  frame.evaluate(async () => {
    const start = Date.now();
    while (!window.__dc && Date.now() - start < 10_000) await new Promise((resolve) => setTimeout(resolve, 50));
    if (!window.__dc) return false;
    await window.__dc.ready;
    return true;
  });

/** `fetch(url)` inside the frame: its status, or why it failed. */
const fetchIn = (frame, url) =>
  frame.evaluate(
    (target) =>
      fetch(target).then(
        async (response) => ({ status: response.status, text: (await response.text()).slice(0, 200) }),
        (error) => ({ failed: `${error.name}: ${error.message}` }),
      ),
    url,
  );

/**
 * The frame navigates itself to `/api/canvases`. The policy does not govern navigation, so this
 * request does reach the server (or the proxy): its answer is the server's own refusal.
 */
async function navigateToApi(page, frame, origin) {
  const target = `${origin}/api/canvases`;
  const answered = page.waitForResponse((response) => response.url() === target, { timeout: 10_000 });
  await frame.evaluate(() => {
    setTimeout(() => {
      location.href = "/api/canvases";
    }, 0);
  });
  const response = await answered;
  const headers = await response.request().allHeaders();
  let body = "";
  try {
    body = (await response.text()).slice(0, 120).replace(/\s+/g, " ");
  } catch {
    body = "(body unread)";
  }
  return { status: response.status(), site: headers["sec-fetch-site"] ?? "(none)", origin: headers.origin ?? "(none)", body };
}

const policyLines = (log, phase) => log.console.filter((line) => line.phase === phase && POLICY_LINE.test(line.text));
const short = (text) => (text.length > 160 ? `${text.slice(0, 160)}…` : text);

// ------------------------------------------------------------------------------- checks

const { base: BASE } = await ticket();
const frameBase = `${SERVER}${BASE}`;
console.log(`server ${SERVER}, canvas ${SLUG}, frames under ${BASE.replace(/\.[A-Za-z0-9_-]+\/$/, ".<mac>/")}`);

let browser;
try {
  browser = await chromium.launch({ channel: "chromium" });
} catch {
  browser = await chromium.launch();
}
console.log(`chromium ${browser.version()}`);

try {
  // Tall enough that no frame is below the fold: Chromium does not render an offscreen
  // cross-origin frame, so its ResizeObserver never fires and a size check there proves nothing.
  const context = await browser.newContext({ viewport: { width: 1400, height: 2400 } });

  // ---- the frames, served straight from the server
  const log = { phase: "load", console: [], requests: [] };
  const page = await context.newPage();
  watch(page, log);
  await openParent(page, SERVER, [
    { id: "home", src: `${frameBase}Home.dc.html`, w: 1200, h: 800 },
    { id: "fill", src: `${frameBase}Fill.html`, w: 800, h: 900, follow: true },
    { id: "broken", src: `${frameBase}Broken.dc.html`, w: 800, h: 400 },
  ]);
  const home = await frameOf(page, "home");
  const fill = await frameOf(page, "fill");
  const broken = await frameOf(page, "broken");

  await check("a  the frame draws: hole, three sc-for rows, the imported Card", async () => {
    if (!(await drawn(home))) return [false, "window.__dc never appeared (support.js did not run)"];
    const seen = await home.evaluate(() => ({
      hole: document.querySelector("[data-dc-root] #hole")?.textContent,
      rows: Array.from(document.querySelectorAll("[data-dc-root] #rows li.row"), (li) => li.textContent),
      card: document.querySelector("#card #card-title")?.textContent,
      label: document.querySelector("#card #card-label")?.textContent,
      template: !!document.querySelector("x-dc"),
      errors: window.__dc.errors,
    }));
    const ok =
      seen.hole === "Hello from a hole" &&
      JSON.stringify(seen.rows) === JSON.stringify(["one", "two", "three"]) &&
      seen.card === "Card says hi" &&
      seen.label === "FROM HOME" &&
      !seen.template &&
      seen.errors.length === 0;
    return [ok, JSON.stringify(seen)];
  });

  await check("b  clicking the button changes the text (onClick -> setState)", async () => {
    const before = await home.textContent("#btn");
    await home.click("#btn");
    const after = await until("the label to change", async () => {
      const text = await home.textContent("#btn");
      return text !== before ? text : null;
    }, 3000);
    return [before === "Clicked 0" && after === "Clicked 1", `${JSON.stringify(before)} -> ${JSON.stringify(after)}`];
  });

  await check("c  a size message arrived with a height above 0", async () => {
    const sizes = await until("a size message", async () => {
      const found = await fromFrame(page, "home", "size");
      return found.length ? found : null;
    }, 5000);
    const heights = sizes.map((m) => m.height);
    return [heights.every((h) => typeof h === "number" && h > 0), `heights ${JSON.stringify(heights)}`];
  });

  await check("e  inside the frame, fetch('./data.json') resolves 200", async () => {
    const got = await fetchIn(home, "./data.json");
    return [got.status === 200 && /"smoke": true/.test(got.text ?? ""), JSON.stringify(got)];
  });

  await check("g  the rule from shared.css is applied", async () => {
    const color = await home.evaluate(() => getComputedStyle(document.querySelector("#styled")).color);
    return [color === "rgb(12, 34, 56)", `#styled color ${color}`];
  });

  await check("l  links post a link message and the frame does not navigate", async () => {
    const before = await home.evaluate(() => location.href);
    const navBefore = log.requests.filter((r) => r.nav).length;
    await home.click("#rel");
    await home.click("#ext");
    await sleep(500);
    const after = await home.evaluate(() => location.href);
    const links = (await fromFrame(page, "home", "link")).map((m) => m.href);
    const strayNavs = log.requests.slice().filter((r) => r.nav).length - navBefore;
    const ok =
      before === after &&
      strayNavs === 0 &&
      links.includes("Other.html") &&
      links.includes("https://example.invalid/away");
    return [ok, `links ${JSON.stringify(links)}; location ${before === after ? "unchanged" : `changed to ${after}`}; navigations ${strayNavs}`];
  });

  await check("j  a logic syntax error posts exactly one script error, and the template draws", async () => {
    await drawn(broken);
    await sleep(500); // the bridge reports a window error a tick later
    const errors = await fromFrame(page, "broken", "error");
    const still = await broken.evaluate(() => document.querySelector("[data-dc-root] #still")?.textContent);
    const scripts = errors.filter((e) => e.kind === "script");
    const ok = scripts.length === 1 && errors.length === 1 && still === "Still drawn";
    return [ok, `drew ${JSON.stringify(still)}; errors ${JSON.stringify(errors)}`];
  });

  // (h): the parent follows the frame's reports, as the canvas sizes a page frame.
  const fillSizes = async () => (await fromFrame(page, "fill", "size")).map((m) => m.height);
  const setFill = (height) => page.evaluate((h) => (document.querySelector("#fill").style.height = `${h}px`), height);
  const following = (on) => page.evaluate((v) => (v ? window.__follow.add("fill") : window.__follow.delete("fill")), on);
  /** The page's natural height: its scroll height in a frame far shorter than its content. */
  const natural = async () => {
    await following(false);
    const was = await page.evaluate(() => document.querySelector("#fill").style.height);
    await setFill(40);
    await sleep(250);
    const height = await fill.evaluate(() => document.documentElement.scrollHeight);
    await page.evaluate((h) => (document.querySelector("#fill").style.height = h), was);
    await sleep(250);
    await following(true);
    return height;
  };

  let settled = 0;
  await check("h1 a min-height:100vh page reports its content height, not the viewport", async () => {
    await until("a size from the page frame", async () => (await fillSizes()).length > 0, 5000);
    await sleep(400);
    const reports = await fillSizes();
    settled = reports.at(-1);
    const oracle = await natural();
    const ok = Math.abs(settled - oracle) <= 1 && settled < 900;
    return [ok, `reported ${settled}, natural height ${oracle} (viewport was 900); reports ${JSON.stringify(reports)}`];
  });

  await check("h2 shrinking and growing the frame never changes the reported height (no ratchet)", async () => {
    const before = (await fillSizes()).length;
    await following(false);
    for (const height of [300, 1500, 450, 1200, 120, 2000]) {
      await setFill(height);
      await sleep(150);
    }
    await following(true);
    await setFill(settled);
    await sleep(500);
    const later = (await fillSizes()).slice(before);
    const distinct = [...new Set(await fillSizes())];
    return [later.length === 0 && distinct.length === 1, `reports since: ${JSON.stringify(later)}; distinct overall ${JSON.stringify(distinct)}`];
  });

  await check("h3 hiding a block in the page reports a smaller height", async () => {
    const before = await fillSizes();
    await fill.click("#toggle");
    let reported;
    try {
      reported = await until("a smaller size", async () => {
        const now = await fillSizes();
        return now.length > before.length && now.at(-1) < settled ? now.at(-1) : null;
      }, 2000);
    } catch {
      reported = null;
    }
    const oracle = await natural();
    const ok = reported !== null && Math.abs(reported - oracle) <= 1;
    return [ok, `reported ${reported ?? "nothing new"} after the hide, natural height now ${oracle}; reports ${JSON.stringify(await fillSizes())}`];
  });

  await check("h4 showing it again reports the full height again", async () => {
    const before = await fillSizes();
    await fill.click("#toggle");
    let reported;
    try {
      reported = await until("a larger size", async () => {
        const now = await fillSizes();
        return now.length > before.length && now.at(-1) > before.at(-1) ? now.at(-1) : null;
      }, 2000);
    } catch {
      reported = null;
    }
    return [reported === settled, `reported ${reported ?? "nothing new"}, expected ${settled}`];
  });

  await check("h5 a page whose height follows the frame's comes to rest near the board's height, one step on (no climb)", async () => {
    // On its own page, at the top, so it is drawn. Followed from the start, every report resizing
    // it: one that climbs is thousands of pixels past 900 within the wait.
    const own = await context.newPage();
    watch(own, log);
    await openParent(own, SERVER, [{ id: "tall", src: `${frameBase}Tall.dc.html`, w: 800, h: 900, follow: true }]);
    const tall = await frameOf(own, "tall");
    await drawn(tall);
    await sleep(1500);
    const reports = (await fromFrame(own, "tall", "size")).map((m) => m.height);
    await sleep(700);
    const later = (await fromFrame(own, "tall", "size")).length - reports.length;
    const frameNow = await own.evaluate(() => document.querySelector("#tall").getBoundingClientRect().height);
    await own.close();
    const last = reports.at(-1);
    const shown = reports.length > 12 ? [...reports.slice(0, 6), "…", ...reports.slice(-3)] : reports;
    // Held after two follows that overshoot (R31): the first report, one step more, then rest.
    const ok = later === 0 && reports.length <= 2 && last >= 900 && last <= 1000 && frameNow === last;
    return [ok, `reports ${JSON.stringify(shown)} (${reports.length})${later ? `, and ${later} more since` : ""}; frame ${frameNow}px`];
  });

  await check("h6 a followed page twice its viewport's height comes to rest one step on (any multiple), and stays there when its content changes", async () => {
    const own = await context.newPage();
    watch(own, log);
    await openParent(own, SERVER, [{ id: "twice", src: `${frameBase}Twice.html`, w: 800, h: 900, follow: true }]);
    const twice = await frameOf(own, "twice");
    await until("a size from the page", async () => (await fromFrame(own, "twice", "size")).length > 0, 5000);
    await sleep(1500);
    const reports = (await fromFrame(own, "twice", "size")).map((m) => m.height);
    await sleep(700);
    const later = (await fromFrame(own, "twice", "size")).length - reports.length;
    const frameNow = await own.evaluate(() => document.querySelector("#twice").getBoundingClientRect().height);
    // At rest, the content changes while the frame does not (a late image, a font swap): 50px more.
    await twice.evaluate(() => {
      const more = document.createElement("div");
      more.style.height = "50px";
      document.body.appendChild(more);
    });
    await sleep(1200);
    const after = (await fromFrame(own, "twice", "size")).map((m) => m.height).slice(reports.length + later);
    const frameAfter = await own.evaluate(() => document.querySelector("#twice").getBoundingClientRect().height);
    await own.close();
    const last = reports.at(-1);
    // Held after two follows that overshoot (R31): 1800, then 3600, then rest.
    const ok = later === 0 && reports.length <= 2 && last >= 3600 && last <= 3650 && frameNow === last && after.length === 0 && frameAfter === last;
    const list = (xs) => JSON.stringify(xs.length > 12 ? [...xs.slice(0, 6), "…", ...xs.slice(-3)] : xs);
    return [ok, `reports ${list(reports)} (${reports.length})${later ? `, and ${later} more since` : ""}; frame ${frameNow}px; after 50px more content: reports ${list(after)}, frame ${frameAfter}px`];
  });

  await check("h7 a frame the parent resizes but does not follow reports each real height (900 -> 600 -> 1200)", async () => {
    // No mode message: what every fixed artboard gets. A min-height:100vh screen's height is its frame's.
    const own = await context.newPage();
    watch(own, log);
    await openParent(own, SERVER, [{ id: "fixed", src: `${frameBase}Tall.dc.html`, w: 800, h: 900 }]);
    const fixed = await frameOf(own, "fixed");
    await drawn(fixed);
    const seen = [];
    for (const height of [900, 600, 1200]) {
      await own.evaluate((h) => (document.querySelector("#fixed").style.height = `${h}px`), height);
      await sleep(400);
      const reported = (await fromFrame(own, "fixed", "size")).map((m) => m.height).at(-1);
      const scroll = await fixed.evaluate(() => document.documentElement.scrollHeight);
      seen.push({ frame: height, reported, scroll });
    }
    await own.close();
    const ok = seen.every((s) => Math.abs(s.reported - s.scroll) <= 1) && new Set(seen.map((s) => s.reported)).size === 3;
    return [ok, seen.map((s) => `${s.frame}: reported ${s.reported}, scrollHeight ${s.scroll}`).join("; ")];
  });

  await check("h8 a followed plain page that grows 200px at rest reports it, and the frame ends at its content", async () => {
    // Nothing in the page depends on the viewport, so the follow resizes no element and fires no
    // ResizeObserver: the bridge sees the move only through its resize event.
    const own = await context.newPage();
    watch(own, log);
    await openParent(own, SERVER, [{ id: "plain", src: `${frameBase}Plain.html`, w: 800, h: 900, follow: true }]);
    const plain = await frameOf(own, "plain");
    await until("a size from the page", async () => (await fromFrame(own, "plain", "size")).length > 0, 5000);
    await sleep(800);
    const before = (await fromFrame(own, "plain", "size")).map((m) => m.height);
    await plain.evaluate(() => {
      const more = document.createElement("div");
      more.style.height = "200px";
      document.body.appendChild(more);
    });
    await sleep(800);
    const reports = (await fromFrame(own, "plain", "size")).map((m) => m.height);
    const frameNow = await own.evaluate(() => document.querySelector("#plain").getBoundingClientRect().height);
    const content = await plain.evaluate(() => Math.ceil(document.body.getBoundingClientRect().bottom + scrollY));
    await own.close();
    const ok = before.at(-1) === 500 && reports.at(-1) === 700 && content === 700 && frameNow === content;
    return [ok, `reports ${JSON.stringify(reports)}; content ${content}px; frame ${frameNow}px`];
  });

  await check("h9 a followed page whose unsized images land late ends with the frame at least its content (at most 1 run in 10 short)", async () => {
    // Each late.svg answers after a random 0-400ms, 100px tall: some land in the same frame as a follow.
    // The residual, accepted by ruling R33: an image Chromium lays out before its `load` fires,
    // caught by two follows in a row, reads as a page bound to its viewport, and the frame is held
    // short. Measured at 5 of 300 runs (12 of 100 without the bridge's capture `load` listener,
    // 30 of 30 before the `resize` listener). A held frame still scrolls, and a reload sends the
    // mode again and starts the judgment afresh. So this allows 1 short run in 10 and fails at 2.
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="100"><rect width="300" height="100" fill="#ccd"/></svg>';
    const late = (url) => new URL(url).pathname.endsWith("/late.svg");
    await context.route(late, async (route) => {
      await sleep(Math.floor(Math.random() * 400));
      await route.fulfill({ body: svg, contentType: "image/svg+xml", headers: { "cache-control": "no-store" } });
    });
    const runs = [];
    try {
      for (let run = 0; run < 10; run++) {
        const own = await context.newPage();
        watch(own, log);
        await openParent(own, SERVER, [{ id: "late", src: `${frameBase}Late.html`, w: 800, h: 900, follow: true }]);
        const frame = await frameOf(own, "late");
        await until("the images", async () => frame.evaluate(() => Array.from(document.images).every((i) => i.complete)), 5000);
        await sleep(600);
        const frameNow = await own.evaluate(() => document.querySelector("#late").getBoundingClientRect().height);
        const content = await frame.evaluate(() => Math.ceil(document.body.getBoundingClientRect().bottom + scrollY));
        const reports = (await fromFrame(own, "late", "size")).map((m) => m.height);
        runs.push({ frame: frameNow, content, reports });
        await own.close();
      }
    } finally {
      await context.unroute(late);
    }
    const short = runs.filter((r) => r.frame < r.content);
    const ok = short.length <= 1 && runs.every((r) => r.content === 660);
    const shown = (short.length ? short : runs.slice(0, 2)).map((r) => `frame ${r.frame}/content ${r.content} ${JSON.stringify(r.reports)}`);
    return [ok, `short in ${short.length}/10 (at most 1 allowed, R33); ${short.length ? "short" : "e.g."}: ${shown.join("; ")}`];
  });

  /**
   * A followed page that is bound to its viewport and animates: it rests below the cap, posts few
   * sizes once at rest, and never more than one per round trip (R34). Before R34 it raced the
   * parent: whether it rested or climbed to the cap (then posting about 120 sizes a second) was
   * timing, so the per-trip count is the check that does not depend on luck. Each run is its own
   * page, at the top, so it is drawn.
   */
  const animated = async (ctx, file, apply, moving) => {
    const own = await ctx.newPage();
    watch(own, log);
    await openParent(own, SERVER, [{ id: "anim", src: `${frameBase}${file}`, w: 800, h: 900, follow: true }], apply);
    const frame = await frameOf(own, "anim");
    await until("a size from the page", async () => (await fromFrame(own, "anim", "size")).length > 0, 5000);
    const alive = await moving(frame);
    await sleep(2500);
    const settled = (await fromFrame(own, "anim", "size")).length;
    await sleep(2000);
    const reports = (await fromFrame(own, "anim", "size")).map((m) => m.height);
    const frameNow = await own.evaluate(() => document.querySelector("#anim").getBoundingClientRect().height);
    const applies = await own.evaluate(() => window.__applies.anim || 0);
    await own.close();
    const after = reports.length - settled;
    const top = Math.max(...reports);
    // R34: one report per round trip. Every report after the first answers a resize the parent made
    // (or the 500ms wait running out), so there are no more of them than applies, give or take a
    // few. A bridge that sends each animated frame posts about two per apply under a 30ms parent.
    const perTrip = reports.length - 1 <= applies + 3;
    const ok = alive && top < 6000 && frameNow < 6000 && after < 20 && perTrip;
    const shown = reports.length > 10 ? [...reports.slice(0, 5), "…", ...reports.slice(-3)] : reports;
    return { ok, text: `[${apply === "sync" ? "sync" : apply === "raf" ? "next frame" : `${apply}ms`}] animating ${alive}; reports ${JSON.stringify(shown)} (${reports.length}) against ${applies} applies, ${after} in the 2s after settling; frame ${frameNow}px` };
  };
  const cssMoving = (frame) => frame.evaluate(() => document.getAnimations().length > 0);
  const rafMoving = async (frame) => {
    const a = await frame.evaluate(() => document.getElementById("anim").getBoundingClientRect().height);
    await sleep(120);
    const b = await frame.evaluate(() => document.getElementById("anim").getBoundingClientRect().height);
    return a !== b;
  };
  const both = async (ctx, file, moving, applies) => {
    const runs = [];
    for (const apply of applies) runs.push(await animated(ctx, file, apply, moving));
    return [runs.every((r) => r.ok), runs.map((r) => r.text).join(" | ")];
  };

  await check("h10 Twice + a CSS height animation, followed by a parent applying late, rests below 6000 and goes quiet", () =>
    both(context, "TwiceAnim.html", cssMoving, ["raf", 30]),
  );
  await check("h11 Tall + a height animation (requestAnimationFrame, then CSS), followed by a parent applying late, rests below 6000 and goes quiet", async () => {
    const [rafOk, raf] = await both(context, "TallRaf.html", rafMoving, ["raf", 30]);
    const [cssOk, css] = await both(context, "TallCss.html", cssMoving, ["raf", 30]);
    return [rafOk && cssOk, `rAF: ${raf} || CSS: ${css}`];
  });

  // h12: the same two pages in a sandboxed frame running in its own process, as Chromium does with
  // site isolation for sandboxed frames: size messages and resizes cross processes. Its own browser.
  {
    const args = ["--site-per-process", "--enable-features=IsolateSandboxedIframes"];
    let isolated;
    try {
      isolated = await chromium.launch({ channel: "chromium", args });
    } catch {
      isolated = await chromium.launch({ args });
    }
    try {
      const ctx = await isolated.newContext({ viewport: { width: 1400, height: 2400 } });
      const probe = await ctx.newPage();
      await openParent(probe, SERVER, [{ id: "anim", src: `${frameBase}Plain.html`, w: 800, h: 900, follow: true }]);
      await frameOf(probe, "anim");
      const cdp = await ctx.newCDPSession(probe);
      const { targetInfos } = await cdp.send("Target.getTargets");
      const outOfProcess = targetInfos.some((t) => t.type === "iframe");
      await probe.close();
      if (!outOfProcess) {
        console.log(`NOTE h12 skipped: with ${args.join(" ")} this Chromium still runs the sandboxed frame in the page's process`);
      } else {
        await check("h12 out of process (site-isolated sandboxed frame): both animated pages rest below 6000 and go quiet", async () => {
          const [twiceOk, twice] = await both(ctx, "TwiceAnim.html", cssMoving, ["sync"]);
          const [tallOk, tall] = await both(ctx, "TallRaf.html", rafMoving, ["sync"]);
          const [cssOk, css] = await both(ctx, "TallCss.html", cssMoving, ["sync"]);
          return [twiceOk && tallOk && cssOk, `frame is its own target; Twice ${twice} | Tall rAF ${tall} | Tall CSS ${css}`];
        });
      }
    } finally {
      await isolated.close();
    }
  }

  // (d) before any deliberate violation: everything above is the frame's ordinary life.
  await check("d  no console line mentions the Content Security Policy or Refused", async () => {
    const lines = policyLines(log, "load");
    const others = log.console.filter((l) => l.phase === "load" && (l.type === "error" || l.type === "pageerror"));
    return [
      lines.length === 0,
      lines.length
        ? lines.map((l) => short(l.text)).join(" | ")
        : `none (${log.console.length} console lines; errors: ${others.map((l) => short(`${l.text}${l.url ? ` [${l.url.replace(/\.[A-Za-z0-9_-]{32}\//, ".<mac>/")}]` : ""}`)).join(" | ") || "none"})`,
    ];
  });

  // ---- deliberate violations from here on
  log.phase = "probe";

  await check("i  logic compiled with no eval; eval itself is refused in the frame", async () => {
    // Not straight from `evaluate`: DevTools' own evaluation is exempt from the eval block
    // (`allowUnsafeEvalBlockedByCSP`), so `eval` there says nothing about the frame. The probe
    // runs as the page's own inline script, from a timer, after the evaluation has returned.
    await home.evaluate(() => {
      setTimeout(() => {
        const script = document.createElement("script");
        script.textContent = `(() => {
          const out = {};
          try { eval("1 + 1"); out.eval = "allowed"; } catch (error) { out.eval = error.name; }
          try { new Function("return 1")(); out.newFunction = "allowed"; } catch (error) { out.newFunction = error.name; }
          window.__evalProbe = out;
        })();`;
        document.head.appendChild(script);
        script.remove();
      }, 0);
    });
    const probe = await until("the eval probe to run", () => home.evaluate(() => window.__evalProbe), 3000);
    // (a) and (b) ran the component's logic under this same policy, so it compiled without eval.
    return [probe.eval === "EvalError" && probe.newFunction === "EvalError", `${JSON.stringify(probe)}; logic ran in (a)/(b)`];
  });

  await check("f  fetch('/api/canvases') from the frame fails or answers 403 (server)", async () => {
    const sentBefore = log.requests.filter((r) => r.url.endsWith("/api/canvases")).length;
    const got = await fetchIn(home, "/api/canvases");
    await sleep(200);
    const sent = log.requests.filter((r) => r.url.endsWith("/api/canvases")).length - sentBefore;
    const ok = Boolean(got.failed) || got.status === 403;
    return [ok, `${JSON.stringify(got)}; ${sent ? "the request left the browser" : "refused in the browser (no request sent)"}`];
  });

  await check("d' control: the browser's own refusal does show up as a policy line", async () => {
    const lines = policyLines(log, "probe");
    return [lines.length > 0, lines.length ? short(lines[0].text) : "no policy line seen: (d) could not have seen one either"];
  });

  await check("f' the frame navigating itself to /api/canvases is refused 403 by the server", async () => {
    const got = await navigateToApi(page, broken, SERVER);
    return [got.status === 403, `status ${got.status}, sec-fetch-site ${got.site}, origin ${got.origin}, body ${got.body}`];
  });

  // ---- (k) the frame's URL opened as a page of its own
  await check("k  opened top-level, the document has an opaque origin and cannot reach the API", async () => {
    const top = await context.newPage();
    const topLog = { phase: "top", console: [], requests: [] };
    watch(top, topLog);
    await top.goto(`${frameBase}Home.dc.html`);
    const origin = await top.evaluate(() => window.origin);
    const got = await top.evaluate(() =>
      fetch("/api/canvases").then(
        (response) => ({ status: response.status }),
        (error) => ({ failed: `${error.name}: ${error.message}` }),
      ),
    );
    await top.close();
    return [origin === "null" && (Boolean(got.failed) || got.status === 403), `window.origin ${JSON.stringify(origin)}; fetch ${JSON.stringify(got)}`];
  });

  // ---- (m) Kith's own window is not refused
  await check("m  a same-origin page with the token can PATCH the canvas (200)", async () => {
    const own = await context.newPage();
    await own.goto(`${SERVER}/api/health`);
    const got = await own.evaluate(
      async ({ slug, token }) => {
        const headers = { "X-Kith-Token": token, "Content-Type": "application/json" };
        const read = await fetch(`/api/canvas/${slug}`, { headers });
        if (!read.ok) return { read: read.status };
        const { version, index } = await read.json();
        const title = index.boards["Home.dc.html"]?.title ?? "Home";
        const write = await fetch(`/api/canvas/${slug}`, {
          method: "PATCH",
          headers,
          body: JSON.stringify({ version, ops: [{ op: "arrange", artboards: [{ file: "Home.dc.html", title }] }] }),
        });
        return { read: read.status, write: write.status };
      },
      { slug: SLUG, token: TOKEN },
    );
    await own.close();
    return [got.read === 200 && got.write === 200, `GET ${got.read}, PATCH ${got.write ?? "not sent"}`];
  });

  await page.close();

  // ---- through the Vite dev server, whose proxy adds the token to every /api request
  if (!VITE) {
    console.log("NOTE (f) through Vite skipped: KITH_SMOKE_VITE_URL is not set");
  } else {
    await check("f@vite control: a same-origin page on Vite gets /api/canvases with no token of its own (200)", async () => {
      const own = await context.newPage();
      await own.goto(`${VITE}/api/health`);
      const got = await own.evaluate((slug) =>
        fetch("/api/canvases").then(async (r) => ({ status: r.status, listed: r.ok && (await r.json()).some((c) => c.slug === slug) })),
      SLUG);
      await own.close();
      return [got.status === 200 && got.listed, `status ${got.status}, lists ${SLUG}: ${got.listed}`];
    });

    const vlog = { phase: "load", console: [], requests: [] };
    const vpage = await context.newPage();
    watch(vpage, vlog);
    await openParent(vpage, VITE, [
      { id: "home", src: `${VITE}${BASE}Home.dc.html`, w: 1200, h: 800 },
      { id: "probe", src: `${VITE}${BASE}Broken.dc.html`, w: 800, h: 300 },
    ]);
    const vhome = await frameOf(vpage, "home");
    const vprobe = await frameOf(vpage, "probe");

    await check("a@vite the frame draws through the proxy (policy built from X-Forwarded-Host)", async () => {
      if (!(await drawn(vhome))) return [false, "window.__dc never appeared (support.js refused or missing)"];
      const seen = await vhome.evaluate(() => ({
        hole: document.querySelector("[data-dc-root] #hole")?.textContent,
        rows: document.querySelectorAll("[data-dc-root] #rows li.row").length,
        card: document.querySelector("#card #card-title")?.textContent,
        color: getComputedStyle(document.querySelector("#styled")).color,
      }));
      const ok = seen.hole === "Hello from a hole" && seen.rows === 3 && seen.card === "Card says hi" && seen.color === "rgb(12, 34, 56)";
      return [ok, JSON.stringify(seen)];
    });

    await check("e@vite inside the frame, fetch('./data.json') resolves 200 through the proxy", async () => {
      const got = await fetchIn(vhome, "./data.json");
      return [got.status === 200, JSON.stringify(got)];
    });

    await check("d@vite no console line mentions the Content Security Policy or Refused", async () => {
      await drawn(vprobe);
      const lines = policyLines(vlog, "load");
      return [lines.length === 0, lines.length ? lines.map((l) => short(l.text)).join(" | ") : "none"];
    });

    vlog.phase = "probe";
    await check("f@vite fetch('/api/canvases') from the frame fails or answers 403 (Vite)", async () => {
      const got = await fetchIn(vhome, "/api/canvases");
      return [Boolean(got.failed) || got.status === 403, JSON.stringify(got)];
    });

    await check("f'@vite the frame navigating itself to /api/canvases is refused 403 through the proxy", async () => {
      const got = await navigateToApi(vpage, vprobe, VITE);
      return [got.status === 403, `status ${got.status}, sec-fetch-site ${got.site}, origin ${got.origin}, body ${got.body}`];
    });
    await vpage.close();
  }
} finally {
  await browser.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`${results.length - failed.length} passed, ${failed.length} failed${failed.length ? `: ${failed.map((r) => r.id.split(" ")[0]).join(", ")}` : ""}`);
process.exit(failed.length ? 1 : 0);

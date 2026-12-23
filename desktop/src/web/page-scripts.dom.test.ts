import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import ts from "typescript";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

/**
 * The page scripts, run against a real page in the Chromium that ships them.
 *
 * `page-scripts.test.ts` checks that they parse, which is all that was ever checked, and every
 * one of the failures this file exists for parsed fine: a click on a button below the fold that
 * reported success and pressed nothing, `type(into: "Work email")` missing the `<label>` and
 * typing into whatever had focus, a rich-text editor that took no text, a Tab that moved no
 * focus, and a picked card whose selector resolved to a different card. So each is asserted here
 * by what it does to a page — in a hidden view, the way the model usually drives one.
 *
 * One Electron launch for the whole file, through `scripts/page-harness.js`. Skipped where there
 * is no Electron binary to launch, rather than failing on an environment.
 */

const root = join(__dirname, "../..");
const electron = (() => {
  try {
    return join(root, "node_modules/electron/dist", readFileSync(join(root, "node_modules/electron/path.txt"), "utf8"));
  } catch {
    return "";
  }
})();

const FORM = `<!doctype html><html><body style="margin:0;font:14px sans-serif">
<form id="signin" onsubmit="event.preventDefault(); window.submitted = (window.submitted || 0) + 1">
  <label for="email">Work email</label> <input id="email" name="email_address">
  <label>Password <input id="pw" type="password"></label>
  <input id="plain" placeholder="Search">
  <input id="chat" aria-label="Chat" onkeydown="if (event.key === 'Enter') { event.preventDefault(); window.sent = true; }">
  <select id="country" aria-label="Country"><option value="">Choose</option><option value="ca">Canada</option><option value="fr">France</option></select>
  <button id="go" type="submit">Sign in</button>
</form>
<button id="toggle" type="button" onclick="window.toggled = true">Toggle</button>
<div id="rich" contenteditable="true" aria-label="Message" style="min-height:30px;border:1px solid"></div>
<script>document.getElementById("rich").addEventListener("beforeinput", (e) => { window.richBefore = e.inputType; });</script>
<div id="cards">
  <div data-testid="card"><h3>Alpha</h3></div>
  <div data-testid="card"><h3>Beta</h3></div>
  <div data-testid="card"><h3>Gamma</h3></div>
  <div data-test-id="tile"><h3>One</h3></div>
  <div data-test-id="tile"><h3>Two</h3></div>
</div>
<button id="menu" type="button" onpointerdown="window.menuOpened = (window.menuOpened || 0) + 1" onmousedown="window.menuOpened = (window.menuOpened || 0) + 1">Menu</button>
<div style="height:2400px"></div>
<button id="far" type="button" onclick="window.farClicked = true">Place order</button>
</body></html>`;

const COVERED = `<!doctype html><html><body style="margin:0">
<button id="under" onclick="window.underClicked = true" style="position:absolute;top:100px;left:100px">Submit</button>
<div onclick="window.bannerClicked = true" style="position:fixed;top:0;left:0;right:0;height:300px;background:#eee">Accept cookies</div>
</body></html>`;

const SHELL = `<!doctype html><html><body style="margin:0;height:100vh;overflow:hidden">
<div id="panel" style="height:100vh;overflow:auto"><div style="height:3000px">a long inbox</div></div>
</body></html>`;

/** A page with one of everything the element list has to name — and the things it must not. */
const LIST = `<!doctype html><html><body style="margin:0;font:14px sans-serif">
<h1>Sign in</h1>
<form onsubmit="event.preventDefault()">
  <label for="email">Work email</label> <input id="email" value="saif@example.com">
  <label>Password <input id="pw" type="password" value="secret"></label>
  <label><input id="remember" type="checkbox" checked> Remember me</label>
  <select id="country" aria-label="Country"><option>Canada</option><option selected>France</option></select>
  <button id="go" type="submit" onclick="window.signedIn = (window.signedIn || 0) + 1">Sign <b>in</b></button>
  <button disabled>Disabled one</button>
</form>
<h2>Cards</h2>
<div id="card" style="cursor:pointer" onclick="window.opened = true"><span>Open the Alpha card</span>
  <button id="delete" onclick="event.stopPropagation(); window.deleted = 'alpha'">Delete</button></div>
<div id="divbutton" style="cursor:pointer"><span>React-ish button</span></div>
<button style="display:none">Hidden one</button>
<div aria-hidden="true"><button>Aria hidden</button></div>
<a href="#top">Top <svg width="4" height="4"></svg></a>
<button aria-label="Close dialog"><svg width="10" height="10"></svg></button>
</body></html>`;

/** More buttons than one list holds, forty pixels apart. */
const LONG = `<!doctype html><html><body style="margin:0">${Array.from(
  { length: 150 },
  (_, i) => `<button style="display:block;height:40px">Button ${i + 1}</button>`,
).join("")}</body></html>`;

/** The ref on the line naming `name`, from inside a case. */
const REF_OF = `const refOf = (text, name) => (text.split("\\n").find((line) => line.includes('"' + name + '"')) || "").split(" ")[0];`;

/** What a development build of a framework leaves on the elements it drew — React 19's stacks,
 *  React 18's `_debugSource`, a component library's button owned by app code, Vue and Svelte. */
const SOURCED = `<!doctype html><html><body>
<button id="mine">Save</button>
<button id="lib">Pay</button>
<button id="old">Old</button>
<input id="vue" aria-label="Search">
<button id="svelte">Svelte</button>
<button id="plain">Plain</button>
<button id="a">First</button>
<button id="b">Second</button>
<script>
  const at = (url, line, col) => ({ stack: "Error: react-stack-top-frame\\n    at exports.jsxDEV (http://127.0.0.1:5173/node_modules/.vite/deps/react_jsx-dev-runtime.js?v=1:250:30)\\n    at Thing (" + url + ":" + line + ":" + col + ")" });
  document.getElementById("mine")["__reactFiber$abc"] = { _debugStack: at("http://127.0.0.1:5173/src/SaveBar.tsx?t=1", 42, 7) };
  document.getElementById("lib")["__reactFiber$abc"] = {
    _debugStack: at("http://127.0.0.1:5173/node_modules/.vite/deps/@mui_material.js?v=1", 900, 3),
    _debugOwner: { _debugStack: at("http://127.0.0.1:5173/src/Checkout.tsx?t=2", 12, 5) },
  };
  document.getElementById("old")["__reactFiber$abc"] = { _debugSource: { fileName: "/Users/x/app/src/Old.jsx", lineNumber: 9 } };
  document.getElementById("vue").__vueParentComponent = { type: { __file: "/Users/x/app/src/Search.vue" } };
  document.getElementById("svelte").__svelte_meta = { loc: { file: "src/App.svelte", line: 3, column: 1 } };
  // Two buttons a shared Button component drew at the same line, used in two places.
  for (const [id, line] of [["a", 5], ["b", 9]]) {
    document.getElementById(id)["__reactFiber$abc"] = {
      _debugStack: at("http://127.0.0.1:5173/src/ui/Button.tsx?t=1", 10, 3),
      _debugOwner: { _debugStack: at("http://127.0.0.1:5173/src/Page.tsx?t=1", line, 7) },
    };
  }
</script></body></html>`;

/** A page of an app being built, and what is and is not in a picture of the top of it: a page inside
 *  a layout, a closed dialog still in the document, a section further down, a stylesheet, and an
 *  element a server drew. No element that can be clicked, which is all the element list names. */
const DRAWN = `<!doctype html><html><head><style data-vite-dev-id="/Users/x/app/src/theme.css">p {}</style></head>
<body style="margin:0">
<p id="page">Logs</p>
<p id="dialog" style="visibility:hidden">Delete?</p>
<p id="gone" style="display:none">Gone</p>
<p id="lib">Drawn by a library</p>
<p id="vue">Search</p>
<p id="svelte">Svelte</p>
<p id="astro" data-astro-source-file="/Users/x/app/src/Hero.astro">Hero</p>
<p id="webpack">Old bundler</p>
<p id="hot">Edited while it was open</p>
<div id="server"></div>
<div style="height:3000px"></div>
<p id="footer">Footer</p>
<script>
  const stack = (where) => ({ stack: "Error: react-stack-top-frame\\n    at exports.jsxDEV (http://127.0.0.1:5173/node_modules/.vite/deps/react_jsx-dev-runtime.js?v=1:250:30)\\n    at Thing (" + where + ")" });
  const served = (file) => "http://127.0.0.1:5173/src/" + file + "?t=1:4:7";
  const layout = { _debugStack: stack(served("App.tsx")), return: null };
  const fiber = (id, fiber) => { document.getElementById(id)["__reactFiber$abc"] = fiber; };
  fiber("page", { _debugStack: stack(served("Logs.tsx")), return: { _debugStack: stack(served("Frame.tsx")), return: layout } });
  fiber("dialog", { _debugStack: stack(served("Dialog.tsx")), return: layout });
  fiber("gone", { _debugStack: stack(served("Gone.tsx")), return: layout });
  fiber("lib", { _debugStack: stack("http://127.0.0.1:5173/node_modules/.vite/deps/@mui_material.js?v=1:900:3"), return: { _debugSource: { fileName: "/Users/x/app/src/Old.jsx", lineNumber: 9 }, return: layout } });
  fiber("webpack", { _debugStack: stack("webpack-internal:///(app-pages-browser)/./app/Chart.tsx:12:87"), return: null });
  fiber("hot", { _debugStack: stack("http://127.0.0.1:3000/_next/static/chunks/_1sw7._.js?id=%255Bproject%255D/ui/Tip.tsx+%255Bapp-client%255D+(ecmascript):10:219"), return: null });
  fiber("footer", { _debugStack: stack(served("Footer.tsx")), return: layout });
  document.getElementById("vue").__vueParentComponent = { type: { __file: "/Users/x/app/src/Search.vue" }, parent: { type: { __file: "/Users/x/app/src/App.vue" }, parent: null } };
  document.getElementById("svelte").__svelte_meta = { loc: { file: "src/Row.svelte" }, parent: { file: "src/App.svelte", parent: null } };
  window.fromTheServer = (where) => {
    document.getElementById("server").textContent = "Drawn on a server";
    fiber("server", { _debugStack: stack("about://React/Server/" + where), return: null });
  };
</script></body></html>`;

/** Each case is a page and the body of an async function the harness runs against it. */
const CASES: Record<string, { html: string; run: string }> = {
  sourcesFound: {
    html: SOURCED,
    run: `
      const got = await run(scripts.elements(0, true), false);
      const lines = got.text.split("\\n");
      const out = {};
      for (const [index, where] of Object.entries(got.where || {})) out[lines[Number(index)].split(" ").slice(2).join(" ")] = where;
      const without = await run(scripts.elements(0, false), false);
      return { out, without: without.where || null };`,
  },
  drawnInAPicture: {
    html: DRAWN,
    run: `
      const names = (got) => got.places.map((one) => (one.url || one.file).split("?")[0].split("/").pop()).sort();
      const view = await run(scripts.drawnBy("view"), false);
      const page = await run(scripts.drawnBy({ down: 8000 }), false);
      await run("scrollTo(0, 2000)", false);
      const cut = await run(scripts.drawnBy({ down: 1500 }), false);
      await run("scrollTo(0, 0)", false);
      const box = await run('(() => { const r = document.getElementById("vue").getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height }; })()', false);
      const part = await run(scripts.drawnBy(box), false);
      const server = [];
      for (const where of ["file:///Users/x/app/.next/server/chunks/ssr/page.js?3:9:2", "webpack-internal:///(rsc)/./app/page.tsx?3:9:2", "Page", "file:///Users/x/app/.next/server/chunks/ssr/node_modules_next_dist.js?3:9:2", "file:///Users/x/app/.next/dev/server/chunks/ssr/%255Broot%255D__1._.js?id=%255Bproject%255D/app/%255Bslug%255D/page.tsx+%255Bapp-rsc%255D+(ecmascript)?4:11:263"]) {
        await run("fromTheServer(" + JSON.stringify(where) + ")", false);
        const got = await run(scripts.drawnBy("view"), false);
        server.push({ unnamed: got.unnamed, more: got.places.filter((one) => !JSON.stringify(view.places).includes(JSON.stringify(one))) });
      }
      return { view: names(view), page: names(page), cut: names(cut), part: names(part), unnamed: view.unnamed, server, places: view.places };`,
  },
  readingSaysWhatFieldsHold: {
    html: LIST,
    run: `return await run(scripts.pageText(), false);`,
  },
  onlyLookingFocusesNothing: {
    html: FORM,
    run: `
      const there = await run(scripts.focusField("Work email", "", true));
      const missing = await run(scripts.focusField("Shoe size", "", true));
      const focused = await run("document.activeElement === document.body", false);
      return { there, missing: "fields" in missing, focused };`,
  },
  elementsListed: {
    html: LIST,
    run: `return await run(scripts.elements(100), false);`,
  },
  elementsKeepTheirRefs: {
    html: LIST,
    run: `
      const first = await run(scripts.elements(0), false);
      await run("document.body.insertAdjacentHTML('beforeend', '<button>Added later</button>')", false);
      const second = await run(scripts.elements(500), false);
      return { first: first.text, second: second.text, next: second.next };`,
  },
  clickByRef: {
    html: LIST,
    run: `
      ${REF_OF}
      const list = await run(scripts.elements(0), false);
      const at = await run(scripts.locate("", "", refOf(list.text, "Delete")), false);
      await run(scripts.dispatchClick(at.x, at.y));
      return { label: at.label, role: at.role, deleted: await run("window.deleted", false), opened: await run("!!window.opened", false) };`,
  },
  aRefSurvivesARerender: {
    html: LIST,
    run: `
      ${REF_OF}
      const list = await run(scripts.elements(0), false);
      const ref = refOf(list.text, "Sign in");
      await run("const b = document.getElementById('go'); b.outerHTML = b.outerHTML;", false);
      const at = await run(scripts.locate("", "", ref), false);
      await run(scripts.dispatchClick(at.x, at.y));
      return { at, signedIn: await run("window.signedIn", false) };`,
  },
  aRefWithTwoStandInsIsStale: {
    html: LIST,
    run: `
      ${REF_OF}
      const list = await run(scripts.elements(0), false);
      const ref = refOf(list.text, "Delete");
      await run("const b = document.getElementById('delete'); b.outerHTML = b.outerHTML + b.outerHTML;", false);
      return await run(scripts.locate("", "", ref), false);`,
  },
  aRefFromAnotherPage: {
    html: LIST,
    run: `return await run(scripts.locate("", "", "e3"), false);`,
  },
  typeByRef: {
    html: LIST,
    run: `
      ${REF_OF}
      const list = await run(scripts.elements(0), false);
      const field = await run(scripts.focusField("", refOf(list.text, "Work email")));
      await insertText("new@example.com");
      const done = await run(scripts.typed("new@example.com", field.before, true));
      return { field, done, value: await run("document.getElementById('email').value", false) };`,
  },
  typeByRefIntoAButton: {
    html: LIST,
    run: `
      ${REF_OF}
      const list = await run(scripts.elements(0), false);
      return await run(scripts.focusField("", refOf(list.text, "Sign in")));`,
  },
  boxByRef: {
    html: LIST,
    run: `
      ${REF_OF}
      const list = await run(scripts.elements(0), false);
      return await run(scripts.boxOf("", "", refOf(list.text, "Close dialog")), false);`,
  },
  aLongListKeepsWhatIsOnScreen: {
    html: LONG,
    run: `
      const top = await run(scripts.elements(0), false);
      await run("window.scrollTo(0, 2400)", false);
      const middle = await run(scripts.elements(0), false);
      return { top: top.text, middle: middle.text, count: middle.count };`,
  },
  clickBelowTheFold: {
    html: FORM,
    run: `
      const at = await run(scripts.locate("", "Place order"), false);
      const hit = await run(scripts.dispatchClick(at.x, at.y));
      return { at, hit, clicked: await run("window.farClicked === true", false) };`,
  },
  clickAtNothing: {
    html: FORM,
    run: `return await run(scripts.dispatchClick(5000, 5000));`,
  },
  clickUnderABanner: {
    html: COVERED,
    run: `
      const at = await run(scripts.locate("", "Submit"), false);
      const hit = await run(scripts.dispatchClick(at.x, at.y));
      return { at, hit, under: await run("!!window.underClicked", false), banner: await run("!!window.bannerClicked", false) };`,
  },
  typeByLabelReplaces: {
    html: FORM,
    run: `
      await run('document.getElementById("email").value = "old@example.com"; true');
      const field = await run(scripts.focusField("Work email"));
      await insertText("saif@example.com");
      const done = await run(scripts.typed("saif@example.com", field.before, true));
      return { field, done, value: await run('document.getElementById("email").value', false) };`,
  },
  typeSameTextTwice: {
    html: FORM,
    run: `
      await run('document.getElementById("email").value = "a@b.co"; true');
      const field = await run(scripts.focusField("Work email"));
      await insertText("a@b.co");
      await run(scripts.typed("a@b.co", field.before, true));
      return await run('document.getElementById("email").value', false);`,
  },
  typeByWrappingLabel: {
    html: FORM,
    run: `
      const field = await run(scripts.focusField("Password"));
      return { field, focused: await run("document.activeElement.id", false) };`,
  },
  typeBySelector: {
    html: FORM,
    run: `
      await run(scripts.focusField("input[name=email_address]"));
      const one = await run("document.activeElement.id", false);
      await run(scripts.focusField("#plain"));
      return [one, await run("document.activeElement.id", false)];`,
  },
  typeIntoNothing: {
    html: FORM,
    run: `return await run(scripts.focusField("Phone number"));`,
  },
  typeUnfocused: {
    html: FORM,
    run: `
      await run("document.activeElement && document.activeElement.blur(); true");
      return await run(scripts.focusField(""));`,
  },
  typeRich: {
    html: FORM,
    run: `
      const field = await run(scripts.focusField("Message"));
      await insertText("hello there");
      const done = await run(scripts.typed("hello there", field.before, true));
      return { field, done, text: await run('document.getElementById("rich").innerText', false), before: await run("window.richBefore", false) };`,
  },
  chooseFromASelect: {
    html: FORM,
    run: `
      const field = await run(scripts.focusField("Country"));
      const chose = await run(scripts.chooseOption("canada"));
      const value = await run('document.getElementById("country").value', false);
      const miss = await run(scripts.chooseOption("Mars"));
      return { field, chose, value, miss };`,
  },
  pressTab: {
    html: FORM,
    run: `
      await run('document.getElementById("email").focus(); true');
      const answer = await run(scripts.pressKey(scripts.KEYS.Tab));
      return { answer, focused: await run("document.activeElement.id", false) };`,
  },
  pressBackspace: {
    html: FORM,
    run: `
      await run('const el = document.getElementById("email"); el.value = "abc"; el.focus(); el.setSelectionRange(3, 3); true');
      const answer = await run(scripts.pressKey(scripts.KEYS.Backspace));
      return { answer, value: await run('document.getElementById("email").value', false) };`,
  },
  pressEnterInAField: {
    html: FORM,
    run: `
      await run('document.getElementById("email").focus(); true');
      const answer = await run(scripts.pressKey(scripts.KEYS.Enter));
      return { answer, submitted: await run("window.submitted || 0", false) };`,
  },
  pressEnterOnAButton: {
    html: FORM,
    run: `
      await run('document.getElementById("toggle").focus(); true');
      const answer = await run(scripts.pressKey(scripts.KEYS.Enter));
      return { answer, toggled: await run("!!window.toggled", false) };`,
  },
  pressEnterThePageHandles: {
    html: FORM,
    run: `
      await run('document.getElementById("chat").focus(); true');
      const answer = await run(scripts.pressKey(scripts.KEYS.Enter));
      return { answer, sent: await run("!!window.sent", false), submitted: await run("window.submitted || 0", false) };`,
  },
  pressArrowInASelect: {
    html: FORM,
    run: `
      await run('document.getElementById("country").focus(); true');
      const answer = await run(scripts.pressKey(scripts.KEYS.ArrowDown));
      return { answer, value: await run('document.getElementById("country").value', false) };`,
  },
  selectorsForTwins: {
    html: FORM,
    run: `
      const out = {};
      for (const name of ["Alpha", "Beta", "Gamma", "Two"]) {
        const box = await run(scripts.boxOf("", name), false);
        out[name] = { selector: box.selector, resolves: await run("document.querySelector(" + JSON.stringify(box.selector) + ").innerText.trim()", false) };
      }
      return out;`,
  },
  boxBelowTheFold: {
    html: FORM,
    run: `return await run(scripts.boxOf("", "Place order"), false);`,
  },
  pickSwallowsThePress: {
    html: FORM,
    run: `
      await run("window.__picking = " + scripts.picker() + "; true");
      await run(\`(() => {
        const el = document.getElementById("menu");
        el.scrollIntoView({ block: "center", behavior: "instant" });
        const r = el.getBoundingClientRect();
        const at = { bubbles: true, cancelable: true, clientX: r.left + 5, clientY: r.top + 5, view: window };
        el.dispatchEvent(new PointerEvent("pointerdown", at));
        el.dispatchEvent(new MouseEvent("mousedown", at));
        el.dispatchEvent(new PointerEvent("pointerup", at));
        el.dispatchEvent(new MouseEvent("mouseup", at));
        el.dispatchEvent(new MouseEvent("click", at));
        return true;
      })()\`);
      const picked = await run("window.__picking", false);
      return { picked, opened: await run("window.menuOpened || 0", false) };`,
  },
  howEachFieldIsFound: {
    html: FORM,
    run: `
      const out = {};
      for (const name of ["Work email", "Password", "Search", "email_address", "#plain", "Country"]) {
        const field = await run(scripts.focusField(name));
        out[name] = [field.by, field.key];
      }
      return out;`,
  },
  rolesOfWhatIsClicked: {
    html: FORM,
    run: `
      const out = {};
      for (const name of ["Sign in", "Toggle", "Menu"]) out[name] = (await run(scripts.locate("", name), false)).role;
      return out;`,
  },
  seeingText: {
    html: FORM,
    run: `
      return [
        await run(scripts.seen("place ORDER", ""), false),
        await run(scripts.seen("not on the page", ""), false),
        await run(scripts.seen("", "#toggle"), false),
        await run(scripts.seen("", "#nothing"), false),
        await run(scripts.seen("", "[[bad"), false),
      ];`,
  },
  scrollAnAppShell: {
    html: SHELL,
    run: `return await run(scripts.scrollPage(600));`,
  },
  scrollAPage: {
    html: FORM,
    run: `return await run(scripts.scrollPage(600));`,
  },
};

let results: Record<string, unknown> = {};
let scratch = "";

describe.skipIf(!electron || !existsSync(electron))("the page scripts, in real Chromium", () => {
  beforeAll(() => {
    scratch = mkdtempSync(join(tmpdir(), "kith-page-scripts-"));
    // The scripts as CommonJS, for the harness to `require` — transpiled rather than taken from
    // `out/`, so this never tests a stale build.
    const source = readFileSync(join(__dirname, "page-scripts.ts"), "utf8");
    const built = ts.transpileModule(source, {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    });
    writeFileSync(join(scratch, "page-scripts.js"), built.outputText);
    writeFileSync(join(scratch, "job.json"), JSON.stringify({ scripts: join(scratch, "page-scripts.js"), cases: CASES }));
    const env = { ...process.env };
    // Set in some shells, and it makes the binary a plain Node that has no `app` to start.
    delete env.ELECTRON_RUN_AS_NODE;
    execFileSync(
      electron,
      [join(root, "scripts/page-harness.js"), join(scratch, "job.json"), join(scratch, "results.json")],
      { env, timeout: 90_000, stdio: "ignore" },
    );
    results = JSON.parse(readFileSync(join(scratch, "results.json"), "utf8")) as Record<string, unknown>;
  }, 120_000);

  afterAll(() => {
    if (scratch) rmSync(scratch, { recursive: true, force: true });
  });

  // Any case the harness could not run is a failure of the case, said by name.
  const result = <T,>(name: string): T => {
    const got = results[name] as { harnessError?: string } | undefined;
    expect(got?.harnessError, `${name} did not run`).toBeUndefined();
    return got as T;
  };

  describe("click", () => {
    it("scrolls to a button below the fold, and presses it", () => {
      const got = result<{ at: { y: number; covered: string }; hit: string; clicked: boolean }>("clickBelowTheFold");
      expect(got.at.y).toBeGreaterThan(0);
      expect(got.at.y).toBeLessThan(800);
      expect(got.at.covered).toBe("");
      expect(got.hit).toBe("Place order");
      expect(got.clicked).toBe(true);
    });

    it("answers null for a point with nothing at it, which the caller reports as a miss", () => {
      expect(result("clickAtNothing")).toBeNull();
    });

    it("names what is on top, and says what the click actually hit", () => {
      const got = result<{ at: { covered: string }; hit: string; under: boolean; banner: boolean }>("clickUnderABanner");
      expect(got.at.covered).toBe("Accept cookies");
      expect(got.hit).toBe("Accept cookies");
      expect(got.under).toBe(false);
      expect(got.banner).toBe(true);
    });
  });

  describe("type", () => {
    it("finds a field by its <label for>, and replaces what was in it", () => {
      const got = result<{ field: { name: string; kind: string }; done: { landed: boolean }; value: string }>("typeByLabelReplaces");
      expect(got.field).toMatchObject({ name: "Work email", kind: "text" });
      expect(got.done.landed).toBe(true);
      expect(got.value).toBe("saif@example.com");
    });

    it("does not type it twice when the field already held exactly that", () => {
      expect(result("typeSameTextTwice")).toBe("a@b.co");
    });

    it("finds a field inside the label that wraps it", () => {
      const got = result<{ field: { name: string }; focused: string }>("typeByWrappingLabel");
      expect(got.field.name).toBe("Password");
      expect(got.focused).toBe("pw");
    });

    it("takes a selector, not only one starting with #", () => {
      expect(result("typeBySelector")).toEqual(["email", "plain"]);
    });

    it("lists the fields instead of typing somewhere else when the name matches none", () => {
      const got = result<{ fields: string[] }>("typeIntoNothing");
      expect(got.fields).toEqual(expect.arrayContaining(["Work email", "Password", "Search", "Country"]));
    });

    it("refuses when nothing is focused, rather than typing into the void", () => {
      expect(result("typeUnfocused")).toMatchObject({ problem: "unfocused" });
    });

    it("types into a rich-text editor, through beforeinput the way a keyboard does", () => {
      const got = result<{ field: { kind: string }; done: { landed: boolean }; text: string; before: string }>("typeRich");
      expect(got.field.kind).toBe("rich");
      expect(got.done.landed).toBe(true);
      expect(got.text.trim()).toBe("hello there");
      expect(got.before).toBe("insertText");
    });

    it("chooses an option in a select, and lists the choices when none match", () => {
      const got = result<{ field: { kind: string }; chose: { chose: string }; value: string; miss: { chose: string; choices: string[] } }>("chooseFromASelect");
      expect(got.field.kind).toBe("select");
      expect(got.chose.chose).toBe("Canada");
      expect(got.value).toBe("ca");
      expect(got.miss.chose).toBe("");
      expect(got.miss.choices).toEqual(["Choose", "Canada", "France"]);
    });
  });

  describe("press", () => {
    it("moves focus on Tab", () => {
      const got = result<{ answer: { did: string }; focused: string }>("pressTab");
      expect(got.focused).toBe("pw");
      expect(got.answer.did).toBe("moved focus to Password");
    });

    it("deletes on Backspace", () => {
      const got = result<{ answer: { did: string }; value: string }>("pressBackspace");
      expect(got.value).toBe("ab");
      expect(got.answer.did).toBe("deleted");
    });

    it("submits a field's form on Enter", () => {
      const got = result<{ answer: { did: string }; submitted: number }>("pressEnterInAField");
      expect(got.submitted).toBe(1);
      expect(got.answer.did).toBe("submitted the form");
    });

    it("presses a focused button on Enter", () => {
      const got = result<{ answer: { did: string }; toggled: boolean }>("pressEnterOnAButton");
      expect(got.toggled).toBe(true);
      expect(got.answer.did).toBe("pressed Toggle");
    });

    it("leaves Enter to a page that handles it, and does not submit on top", () => {
      const got = result<{ answer: { did: string }; sent: boolean; submitted: number }>("pressEnterThePageHandles");
      expect(got.sent).toBe(true);
      expect(got.submitted).toBe(0);
      expect(got.answer.did).toBe("the page handled it");
    });

    it("moves through a select on an arrow key", () => {
      const got = result<{ answer: { did: string }; value: string }>("pressArrowInASelect");
      expect(got.value).toBe("ca");
      expect(got.answer.did).toBe("chose Canada");
    });
  });

  describe("pictures and picking", () => {
    it("gives each of several same-testid cards a selector that resolves to that card", () => {
      const got = result<Record<string, { selector: string; resolves: string }>>("selectorsForTwins");
      for (const name of ["Alpha", "Beta", "Gamma", "Two"]) expect(got[name]?.resolves).toBe(name);
      // The data-test-id spelling is written as itself, not as data-testid.
      expect(got.Two?.selector).toContain("data-test-id");
    });

    it("scrolls a component into view before measuring it for a crop", () => {
      const got = result<{ y: number; height: number }>("boxBelowTheFold");
      expect(got.y).toBeGreaterThanOrEqual(0);
      expect(got.y + got.height).toBeLessThanOrEqual(800);
    });

    it("picks a control without letting its pointerdown or mousedown fire", () => {
      const got = result<{ picked: { selector: string } | null; opened: number }>("pickSwallowsThePress");
      expect(got.picked?.selector).toBe("#menu");
      expect(got.opened).toBe(0);
    });
  });

  describe("what a saved test needs to find things again", () => {
    it("says how each field was found, so a test finds it the same way", () => {
      expect(result("howEachFieldIsFound")).toEqual({
        "Work email": ["label", "Work email"],
        Password: ["label", "Password"],
        Search: ["placeholder", "Search"],
        email_address: ["selector", '[name="email_address"]'],
        "#plain": ["selector", "#plain"],
        Country: ["label", "Country"],
      });
    });

    it("names the role of what is clicked", () => {
      expect(result("rolesOfWhatIsClicked")).toEqual({ "Sign in": "button", Toggle: "button", Menu: "button" });
    });

    it("sees text anywhere on the page, and a selector only when it is drawn", () => {
      expect(result("seeingText")).toEqual([true, false, true, false, "bad"]);
    });
  });

  describe("where an element is written", () => {
    it("reads it off what each framework leaves on the element, following a library's to the app's", () => {
      const got = result<{ out: Record<string, unknown>; without: unknown }>("sourcesFound");
      expect(got.out).toEqual({
        '"Save"': { url: "http://127.0.0.1:5173/src/SaveBar.tsx?t=1", line: 42, col: 7 },
        '"Pay"': { url: "http://127.0.0.1:5173/src/Checkout.tsx?t=2", line: 12, col: 5 },
        '"Old"': { file: "/Users/x/app/src/Old.jsx", line: 9 },
        '"Search"': { file: "/Users/x/app/src/Search.vue" },
        '"Svelte"': { file: "src/App.svelte", line: 3 },
        // Drawn at the same line of the same Button, so each is said by where it was used.
        '"First"': { url: "http://127.0.0.1:5173/src/Page.tsx?t=1", line: 5, col: 7 },
        '"Second"': { url: "http://127.0.0.1:5173/src/Page.tsx?t=1", line: 9, col: 7 },
      });
      // Not asked for on a page that is not being built here.
      expect(got.without).toBeNull();
    });

    it("says every file that drew something in a picture, and none that only is in the document", () => {
      const got = result<{ view: string[]; page: string[]; cut: string[]; part: string[]; unnamed: boolean; server: unknown[]; places: unknown[] }>("drawnInAPicture");
      const view = ["App.svelte", "App.tsx", "App.vue", "Chart.tsx", "Frame.tsx", "Hero.astro", "Logs.tsx", "Old.jsx", "Row.svelte", "Search.vue", "Tip.tsx", "theme.css"];
      expect(got.view).toEqual(view);
      expect(got.places).toContainEqual({ file: "/Users/x/app/src/theme.css" });
      // The whole page has the footer in it, and still not the dialog nobody opened.
      expect(got.page).toEqual([...view, "Footer.tsx"].sort());
      // One that stops higher up has what is above that, wherever the page is scrolled to.
      expect(got.cut).toEqual(view);
      // A picture of one thing shows that thing, and the stylesheets the page has.
      expect(got.part).toEqual(["App.vue", "Search.vue", "theme.css"]);
      expect(got.unnamed).toBe(false);
      // What a server drew is named by the chunk on its disk, or by the module; and when it is by
      // neither, that is said rather than left out.
      expect(got.server).toEqual([
        { unnamed: false, more: [{ url: "file:///Users/x/app/.next/server/chunks/ssr/page.js", line: 9, col: 2 }] },
        { unnamed: false, more: [{ file: "app/page.tsx" }] },
        { unnamed: true, more: [] },
        // The framework's own, which is nobody's screen.
        { unnamed: false, more: [] },
        // One edited while the page was open is served by itself, and its address says which it is.
        { unnamed: false, more: [{ file: "app/[slug]/page.tsx" }] },
      ]);
    });

    it("reads what the fields hold, which innerText leaves out, a password as dots", () => {
      const text = result<string>("readingSaysWhatFieldsHold");
      expect(text).toContain("Sign in");
      expect(text).toMatch(/\[fields\] Work email = "saif@example.com"; Password = "••••"; Remember me = "checked"; Country = "France"$/);
    });

    it("can ask whether a field is there without touching it", () => {
      expect(result("onlyLookingFocusesNothing")).toEqual({ there: { there: true }, missing: true, focused: true });
    });
  });

  describe("the element list, and acting by ref", () => {
    it("names each thing by role, name and state, with headings for where it is", () => {
      const got = result<{ text: string; next: number; count: number }>("elementsListed");
      expect(got.text.split("\n")).toEqual([
        "# Sign in",
        'e101 textbox "Work email" = "saif@example.com"',
        'e102 textbox "Password" = "••••"',
        'e103 checkbox "Remember me" [checked]',
        'e104 combobox "Country" = "France"',
        'e105 button "Sign in"',
        'e106 button "Disabled one" [disabled]',
        "## Cards",
        'e107 clickable "Open the Alpha card Delete"',
        'e108 button "Delete"',
        'e109 clickable "React-ish button"',
        'e110 link "Top"',
        'e111 button "Close dialog"',
      ]);
      expect(got.next).toBe(111);
    });

    it("keeps an element's ref across lists, and numbers a new one past every ref given out", () => {
      const got = result<{ first: string; second: string; next: number }>("elementsKeepTheirRefs");
      expect(got.second.startsWith(got.first)).toBe(true);
      expect(got.second.split("\n").pop()).toBe('e501 button "Added later"');
      expect(got.next).toBe(501);
    });

    it("clicks the element a ref names — the button inside the card, not the card", () => {
      expect(result("clickByRef")).toEqual({ label: "Delete", role: "button", deleted: "alpha", opened: false });
    });

    it("follows a re-rendered element by its role and name when exactly one matches", () => {
      const got = result<{ at: { label: string }; signedIn: number }>("aRefSurvivesARerender");
      expect(got.at.label).toBe("Sign in");
      expect(got.signedIn).toBe(1);
    });

    it("refuses a ref with two stand-ins rather than guessing between them", () => {
      expect(result("aRefWithTwoStandInsIsStale")).toMatchObject({ why: "gone", role: "button", name: "Delete" });
    });

    it("does not know a ref it never gave out — a page navigated away from", () => {
      expect(result("aRefFromAnotherPage")).toEqual({ stale: "e3", why: "unknown" });
    });

    it("types into the field a ref names, replacing it, and records it by its label", () => {
      const got = result<{ field: { name: string; by: string; key: string }; done: { landed: boolean }; value: string }>("typeByRef");
      expect(got.field).toMatchObject({ name: "Work email", by: "label", key: "Work email" });
      expect(got.done.landed).toBe(true);
      expect(got.value).toBe("new@example.com");
    });

    it("says a ref names something that is not a field", () => {
      expect(result("typeByRefIntoAButton")).toMatchObject({ problem: "notfield" });
    });

    it("finds the box of what a ref names, for a cropped look", () => {
      const got = result<{ width: number; height: number; label: string }>("boxByRef");
      expect(got.width).toBeGreaterThan(0);
      expect(got.height).toBeGreaterThan(0);
      expect(got.label).toBe("Close dialog");
    });

    it("keeps what is on screen when there is too much, and counts the rest", () => {
      const got = result<{ top: string; middle: string; count: number }>("aLongListKeepsWhatIsOnScreen");
      expect(got.count).toBe(150);
      expect(got.top).toContain('"Button 1"');
      expect(got.top).not.toContain('"Button 100"');
      expect(got.top.split("\n").pop()).toBe("… 90 more further down");
      // Scrolled to the middle, the list is about the middle: buttons 61-80 are on screen.
      expect(got.middle).toContain('"Button 70"');
      expect(got.middle).not.toContain('"Button 1"');
      expect(got.middle.split("\n")[0]).toMatch(/^… \d+ more above$/);
    });
  });

  describe("scroll", () => {
    it("scrolls the panel of an app whose body does not scroll", () => {
      expect(result("scrollAnAppShell")).toEqual({ moved: 600, where: "panel" });
    });

    it("scrolls the page when the page is what scrolls", () => {
      expect(result("scrollAPage")).toEqual({ moved: 600, where: "page" });
    });
  });
});

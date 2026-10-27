/**
 * Runs the real `web-views.ts` — tabs, placement, the window-open handler — in Electron, for
 * `src/web/web-views.dom.test.ts`.
 *
 *     electron scripts/views-harness.js <job.json> <results.json>
 *
 * The job names a folder holding a CommonJS build of `src/` (the test transpiles it) and a set of
 * cases. The one thing swapped out is `window/window`, the app's main window: here it is a hidden
 * window of the harness's own, because the real one loads Kith's interface from the server.
 *
 * Pages come from a small HTTP server on a loopback port Kith does not use — the browser refuses
 * anything that is not http(s), and refuses Kith's own ports, which is the point of it.
 *
 * Each case is the body of an async function run here with:
 *
 *   views        the built `web/web-views` module
 *   page(path)   the address of one of the fixture pages below
 *   wait(ms)
 *   window       the stand-in main window, hidden until a case shows it
 *   nativeImage  Electron's, for looking inside a picture a case was given
 *   session      Electron's, for a case that has to empty a jar (a session that ran out)
 *   userData     this run's app data folder, where the sign-ins file lands
 *   fs           node's, to read what was written there
 */

const { app, BrowserWindow, nativeImage, session } = require("electron");
const fs = require("node:fs");
const http = require("node:http");
const Module = require("node:module");
const os = require("node:os");
const path = require("node:path");

const [jobFile, resultsFile] = process.argv.slice(-2);
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "kith-views-harness-"));
app.setPath("userData", scratch);

const PAGES = {
  "/": `<!doctype html><title>One</title><body>
    <a href="/two" target="_blank">Two</a>
    <a href="/three">Three</a>
    </body>`,
  "/two": "<!doctype html><title>Two</title><body>the second page</body>",
  "/three": "<!doctype html><title>Three</title><body>the third page</body>",
  // Something wrong out of sight: a console error, an uncaught exception, a 500 and a 404.
  "/broken": `<!doctype html><title>Broken</title><body>looks fine
    <script>
      console.error("the cart did not load");
      setTimeout(() => { null.total; }, 10);
      fetch("/api/orders", { method: "POST" });
      fetch("/missing.json");
    </script></body>`,
  // An answer that arrives after the page has settled.
  "/slow": `<!doctype html><title>Slow</title><body><p id="out">working…</p>
    <script>setTimeout(() => { document.getElementById("out").textContent = "Order placed"; }, 2500);</script></body>`,
  // A cookie, and a page that says which cookies it can see.
  "/login": `<!doctype html><title>Login</title><body><script>document.cookie = "session=abc; path=/";</script>signed in</body>`,
  "/whoami": `<!doctype html><title>Who</title><body><p id="c"></p><script>document.getElementById("c").textContent = document.cookie || "nobody";</script></body>`,
  // A form, to record a flow from.
  "/form": `<!doctype html><title>Form</title><body>
    <label for="email">Work email</label><input id="email">
    <button onclick="document.getElementById('done').hidden = false">Send</button>
    <p id="done" hidden>Thanks, we got it</p></body>`,
  // A page drawn in one colour, to tell a real picture from a blank one.
  "/red": '<!doctype html><title>Red</title><body style="margin:0;background:#ff0000;height:100vh"></body>',
  // A click that changes the page and asks nothing of the network, and one that waits on a fetch.
  "/toggle": `<!doctype html><title>Toggle</title><body>
    <button onclick="document.getElementById('state').textContent = 'open'">Toggle</button>
    <p id="state">shut</p></body>`,
  "/fetching": `<!doctype html><title>Fetching</title><body>
    <button onclick="fetch('/api/slow').then((r) => r.text()).then((t) => { document.getElementById('out').textContent = t; })">Save</button>
    <p id="out">not yet</p></body>`,
  "/api/slow": "Saved",
  // A sign-in that leads somewhere, and the page behind it that sends you back when signed out.
  "/signin": `<!doctype html><title>Sign in</title><body><h1>Welcome back</h1>
    <label for="email">Work email</label><input id="email">
    <label for="pw">Password</label><input id="pw" type="password">
    <button onclick="if (document.getElementById('pw').value === 'pw') { document.cookie = 'who=admin; path=/'; location.href = '/app'; } else { document.getElementById('no').hidden = false; }">Sign in</button>
    <p id="no" hidden>Wrong password</p></body>`,
  "/app": `<!doctype html><title>App</title><body><script>
    if (!document.cookie.includes("who=")) location.replace("/signin");
    </script><h1>Dashboard</h1><a href="/app">Refresh</a>
    <button onclick="document.cookie = 'who=; path=/; max-age=0'; location.href = '/signin'">Log out</button></body>`,
  // A page that asks for something a while after it loads — a dev server's hot update, as far as
  // the browser can tell — and one that reloads itself once, the way a full reload does.
  "/hot": `<!doctype html><title>Hot</title><body><p id="v">one</p><button>Old</button><script>
    setTimeout(() => fetch("/api/slow").then(() => {
      document.getElementById("v").textContent = "two";
      const b = document.createElement("button"); b.textContent = "New"; document.body.appendChild(b);
    }), 700);
    </script></body>`,
  "/reloads": `<!doctype html><title>Reloads</title><body><script>
    if (!sessionStorage.getItem("r")) setTimeout(() => { sessionStorage.setItem("r", "1"); location.reload(); }, 700);
    </script>steady</body>`,
  // A page with enough on it that a one-line change is worth saying as a change.
  "/many": `<!doctype html><title>Many</title><body><label for="note">Note</label><input id="note">
    ${["Inbox", "Drafts", "Sent", "Archive", "Spam", "Trash", "Labels", "Settings", "Help", "Feedback"].map((name) => `<button>${name}</button>`).join("")}</body>`,
  // A white page with a blue box, which a button turns green — a change to one part of it.
  "/swatch": `<!doctype html><title>Swatch</title><body style="margin:0;background:#fff">
    <button style="position:absolute;left:10px;top:10px" onclick="document.getElementById('box').style.background = '#0a0'; this.blur()">Mark</button>
    <div id="box" style="position:absolute;left:600px;top:300px;width:60px;height:60px;background:#00f"></div></body>`,
};
const STATUS = { "/api/orders": 500 };
/** Answers that take their time, in milliseconds — a server a click has to wait for. */
const DELAY = { "/api/slow": 600 };

app.whenReady().then(async () => {
  if (app.dock) app.dock.hide();
  const job = JSON.parse(fs.readFileSync(jobFile, "utf8"));

  const server = http.createServer((request, response) => {
    const where = (request.url || "/").split("?")[0];
    const body = PAGES[where];
    setTimeout(() => {
      response.writeHead(STATUS[where] ?? (body ? 200 : 404), { "Content-Type": "text/html; charset=utf-8" });
      response.end(body || "not here");
    }, DELAY[where] ?? 0);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;

  const window = new BrowserWindow({ show: false, width: 1280, height: 800 });
  // Real paths on both sides: a module's resolved filename is the realpath, and macOS's temp
  // folder is a symlink (`/var` → `/private/var`), so a plain join never matches it.
  const stub = fs.realpathSync(path.join(job.dir, "window", "window.js"));
  const resolve = Module._resolveFilename;
  Module._resolveFilename = function (request, parent, ...rest) {
    const found = resolve.call(this, request, parent, ...rest);
    return found === stub ? path.join(scratch, "window-stub.js") : found;
  };
  fs.writeFileSync(path.join(scratch, "window-stub.js"), "exports.getMainWindow = () => global.__harnessWindow;");
  global.__harnessWindow = window;

  const views = require(path.join(job.dir, "web", "web-views.js"));
  const helpers = {
    views,
    page: (where) => `${origin}${where}`,
    wait: (ms) => new Promise((done) => setTimeout(done, ms)),
    window,
    nativeImage,
    session,
    userData: scratch,
    fs,
  };

  const results = {};
  for (const [name, body] of Object.entries(job.cases)) {
    try {
      const run = new Function(
        "helpers",
        `return (async ({ views, page, wait, window, nativeImage, session, userData, fs }) => { ${body} })(helpers);`,
      );
      results[name] = await run(helpers);
    } catch (error) {
      results[name] = { harnessError: String((error && error.message) || error) };
    }
    views.forgetAll();
  }
  fs.writeFileSync(resultsFile, JSON.stringify(results));
  server.close();
  window.destroy();
  fs.rmSync(scratch, { recursive: true, force: true });
  app.exit(0);
});
